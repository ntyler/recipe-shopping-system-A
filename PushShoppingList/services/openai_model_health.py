"""Model compatibility for the request formats used by AI Pantry.

A listing proves access, not endpoint support. Only admit exact IDs and snapshots
reviewed against https://developers.openai.com/api/docs/models and the Images,
Chat Completions (including vision/JSON) and file transcription API references.
"""

from datetime import date, datetime, timezone

IMAGE = "gpt-image-2.6-flare"
AUDIO = "gpt-transcribe"
MINI = "gpt-5.4-mini"
FULL = "gpt-5.5"

# Exact retirement notices for missing models and older SDKs. Reviewed 2026-12-17.
# https://developers.openai.com/api/docs/deprecations
RETIREMENTS = {
    model: deadline
    for deadline, names in {
        "2026-10-23": "gpt-image-1 gpt-4 gpt-4-0613",
        "2026-12-01": "gpt-image-1-mini gpt-image-1.5 gpt-image-1.5-2025-12-16 chatgpt-image-latest",
        "2027-01-14": ("gpt-4o gpt-4o-2024-08-06 gpt-4o-2024-11-20 gpt-4o-mini gpt-4o-mini-2024-07-18 "
                       "gpt-4.1 gpt-4.1-2025-04-14 gpt-4.1-mini gpt-4.1-mini-2025-04-14"),
        "2027-01-20": "gpt-4o-mini-transcribe-2025-03-20",
        "2027-02-10": "gpt-image-2 gpt-image-2-2026-04-21",
        "2027-02-26": "whisper-1 gpt-4o-transcribe gpt-4o-mini-transcribe gpt-4o-mini-transcribe-2025-12-15",
        "2027-04-01": "gpt-5.4-nano gpt-5.4-nano-2026-03-17 gpt-5.1 gpt-5.1-2025-11-13",
    }.items()
    for model in names.split()
}

# These chat models accept the app's structured outputs and image inputs.
# Adding a new family requires checking request parameters, not just its prefix.
SNAPSHOTS = {
    "gpt-4o": ("2024-08-06", "2024-11-20"), "gpt-4o-mini": ("2024-07-18",),
    "gpt-4.1": ("2025-04-14",), "gpt-4.1-mini": ("2025-04-14",),
    "gpt-5.1": ("2025-11-13",), "gpt-5.2": ("2025-12-11",),
    "gpt-5.4": ("2026-03-05",), MINI: ("2026-03-17",), "gpt-5.4-nano": ("2026-03-17",),
    FULL: ("2026-04-23",), "gpt-image-2": ("2026-04-21",),
    "gpt-image-2.5-flare": ("2026-09-08",), "gpt-image-2.5-sunburst": ("2026-09-08",),
    "gpt-4o-mini-transcribe": ("2025-03-20", "2025-12-15"),
}
BASE_MODELS = {f"{name}-{stamp}": name for name, dates in SNAPSHOTS.items() for stamp in dates}
IMAGES = (IMAGE, "gpt-image-2.6-sunburst", "gpt-image-2.5-flare", "gpt-image-2.5-sunburst", "gpt-image-2")
TRANSCRIPTION = (AUDIO, "whisper-1", "gpt-4o-transcribe", "gpt-4o-mini-transcribe")
CHAT = (MINI, FULL, "gpt-5.4", "gpt-5.2", "gpt-5.1", "gpt-5.4-nano", "gpt-4o-mini",
        "gpt-4o", "gpt-4.1", "gpt-4.1-mini")
COMPATIBLE = {"image": IMAGES, "audio": TRANSCRIPTION, "vision": CHAT, "structured": CHAT, "text": CHAT}
PURPOSE = {"image": "image generation", "audio": "file transcription", "vision": "image input",
           "structured": "structured extraction", "text": "text generation"}
STATUSES = ("Supported", "Deprecated", "Retired", "Unavailable", "Incompatible", "Unverified")


def profile(setting):
    return setting.get("capability", "structured")


def shutdown(model, catalog):
    dates = catalog.get("shutdown_dates", {})
    value = dates.get(model) or RETIREMENTS.get(model)
    if not value:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def assess(model, kind, catalog, today=None):
    today = today or datetime.now(timezone.utc).date()
    deadline = shutdown(model, catalog)
    days = (deadline - today).days if deadline else None
    base = BASE_MODELS.get(model, model)
    compatible = base in COMPATIBLE[kind]
    available = model in catalog["models"]
    if days is not None and days <= 0:
        status, reason = "Retired", f"Shut down {deadline.isoformat()}. Choose a replacement."
    elif not compatible and any(base in group for group in COMPATIBLE.values()):
        status, reason = "Incompatible", f"This model does not support {PURPOSE[kind]}."
    elif catalog.get("warning") or not catalog["models"]:
        status, reason = "Unverified", "Could not verify access. Check model health again."
    elif not available:
        status, reason = "Unavailable", "Absent from this account’s model list."
    elif not compatible:
        status, reason = "Unverified", f"Support for {PURPOSE[kind]} is unverified."
    elif deadline:
        status, reason = "Deprecated", f"Shuts down {deadline.isoformat()} · {days} days left"
    elif catalog.get("shutdown_dates", {}).get(model, "missing") is not None:
        status, reason = "Unverified", "Shutdown information is missing or invalid."
    else:
        status, reason = "Supported", "Available with no announced shutdown."
    return {"status": status, "reason": reason, "advanced": model in BASE_MODELS,
            "selectable": status in ("Supported", "Deprecated"),
            "shutdown": deadline.isoformat() if deadline else "", "days": days}


def recommendation(kind, preferred, checks):
    candidates = [preferred, *COMPATIBLE[kind], *sorted(BASE_MODELS)]
    for model in candidates:
        if checks.get(model, {}).get("status") != "Supported":
            continue
        base = BASE_MODELS.get(model, model)
        if base == IMAGE:
            reason = "Fast image previews with the Images API."
        elif base == MINI:
            reason = f"Lower-cost alternative to GPT-5.5 for {PURPOSE[kind]}."
        elif base == FULL:
            reason = f"Full-size model for {PURPOSE[kind]}. Costs more than GPT-5.4 mini."
        else:
            reason = f"Available for {PURPOSE[kind]} with no scheduled retirement."
        return model, reason
    return "", f"No verified replacement for {PURPOSE[kind]}."


class RetiredModelError(ValueError):
    """Local refusal before an irreversible provider request."""


def check_retirement(model):
    from PushShoppingList.services.openai_model_service import load_openai_model_cache

    deadline = shutdown(model, load_openai_model_cache())
    if deadline and deadline <= datetime.now(timezone.utc).date():
        raise RetiredModelError("The configured model has retired. Choose a replacement in Chat GPT Models.")


def model_configuration_error(error):
    return (isinstance(error, RetiredModelError) or getattr(error, "code", "") == "model_not_found"
            or getattr(error, "param", "") == "model" or getattr(error, "status_code", None) == 404)


def provider_error(error):
    """Return safe advice without passing through request bodies or credentials."""
    if isinstance(error, RetiredModelError):
        return str(error), 422
    status = getattr(error, "status_code", None)
    code = getattr(error, "code", "")
    if code in ("insufficient_quota", "billing_hard_limit_reached"):
        return "AI allowance exhausted. Check Usage & Billing.", 429
    if status == 401:
        return "Provider authentication failed. Ask an administrator to check the API key.", 503
    if status == 403:
        return "The project does not have access to this model. Check project permissions.", 403
    if status == 429:
        return "Provider rate limit reached. Wait before trying again.", 429
    if model_configuration_error(error):
        return "The configured model is unavailable or unsupported. Check Chat GPT Models.", 422
    if status in (400, 422):
        return "The provider rejected the request. Check the model and request settings.", 422
    if isinstance(error, TimeoutError) or type(error).__name__ == "APITimeoutError":
        return "The provider request timed out. Please retry.", 504
    if isinstance(error, ConnectionError) or type(error).__name__ == "APIConnectionError":
        return "Could not connect to the provider. Check the network and retry.", 503
    return "The provider is unavailable. Please try again later.", 503
