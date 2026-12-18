"""Opt-in routing. Only validated data reaches the existing import commit path."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
import time
from uuid import uuid4

from PushShoppingList.services import openai_model_health as health
from PushShoppingList.services import openai_model_service as models
from PushShoppingList.services import openai_usage_service as usage
from PushShoppingList.services import storage_service
from PushShoppingList.services.menu_extraction_validation import validate, REASONS

KEY = "OPENAI_MENU_MODEL"
ACTIVITY = "adaptive-menu-extraction"
_hooks = ContextVar("menu_import_hooks", default=(None, None))


_accepted = ContextVar("adaptive_result", default=None)
_recipe = ContextVar("full_recipe_extraction", default=False)


def is_recipe_request():
    return _recipe.get()


def recipe_call(sender, *args):
    """Scope validation to full recipes, excluding title-only and audit prompts."""
    token = _recipe.set(True)
    try:
        return sender(*args)
    finally:
        _recipe.reset(token)


def track_extraction(importer):
    @wraps(importer)
    def wrapped(*args, **kwargs):
        token = _accepted.set("")
        try:
            result = importer(*args, **kwargs)
            if _accepted.get() and isinstance(result, dict):
                result.update(model=_accepted.get(), model_used=_accepted.get(), model_source="Smart Adaptive")
            return result
        finally:
            _accepted.reset(token)
    return wrapped


def accepted_model():
    return _accepted.get()


class ExtractionError(RuntimeError):
    """Safe to display. Contains no provider payloads."""


@dataclass(frozen=True)
class Result:
    text: str
    model: str
    fallback_used: bool


@contextmanager
def job_hooks(progress=None, cancelled=None):
    token = _hooks.set((progress, cancelled))
    try:
        yield
    finally:
        _hooks.reset(token)


def _notify(message):
    progress, cancelled = _hooks.get()
    if cancelled:
        cancelled()
    if progress:
        progress(message)


def _check_allowance(user_id):
    if not user_id:
        raise ExtractionError("Sign in to use adaptive imports.")
    dashboard = usage.openai_usage_dashboard_for_user({"user_id": user_id})
    if any(dashboard.get(key) is not None and dashboard[key] <= 0
           for key in ("monthly_tokens_remaining", "monthly_budget_remaining")):
        raise ExtractionError("Your AI allowance is exhausted. Check Usage & Billing.")


def _review_draft(user_id, operation, candidates):
    """Private unverified drafts are kept separate from usage and diagnostics."""
    from PushShoppingList.services.durable_document_runtime_service import atomic_write_json
    folder = storage_service.user_data_root(user_id) / "adaptive_review"
    folder.mkdir(parents=True, exist_ok=True)
    atomic_write_json(folder / (operation + ".json"), {"unverified_extractions": candidates})
    for old in sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[20:]:
        old.unlink(missing_ok=True)
    return True


def _available(primary, fallback):
    catalog = models.openai_model_list()
    checks = {name: health.assess(name, "structured", catalog) for name in (primary, fallback)}
    pairs = health.adaptive_choices(checks)
    if primary not in pairs:
        raise ExtractionError("The primary menu model cannot be verified. Check AI Model Management.")
    return fallback in pairs[primary]


def _configuration():
    try:
        return models.model_configuration(strict=True)
    except (OSError, ValueError):
        raise ExtractionError("Could not read menu model settings. Check AI Model Management.") from None


def complete(client, payload, action, profile, send, *, kind="menu", source=""):
    """Return None for a fixed route. Never retry an API exception or replay a save."""
    assignments, routes = _configuration()
    fallback = routes.get(KEY)
    if not fallback:
        return None
    primary = assignments[KEY]
    if payload["model"] != primary:
        raise ExtractionError("Menu settings changed since this import started. Restart the import.")
    if profile in ("facts", "menu_recipes") and not source:
        content = payload["messages"][-1]["content"]
        if isinstance(content, str):
            source = content.partition("\nVisible menu text:\n")[2]
    operation = uuid4().hex
    user_id = storage_service.active_user_id()
    started = time.monotonic()
    attempts, candidates = [], []
    report = {"operation": operation, "feature": KEY, "action": action, "primary": primary,
              "fallback": fallback, "attempts": attempts, "outcome": "failed", "accepted": None}
    validation = None
    try:
        for index, model in enumerate((primary, fallback)):
            _notify("Retrying with a more capable model…" if index else "Extracting import details…")
            _check_allowance(user_id)
            fallback_ready = _available(primary, fallback)
            if index:
                current, policy = _configuration()
                if not fallback_ready or current.get(KEY) != primary or policy.get(KEY) != fallback:
                    report["blocked"] = "fallback_unavailable"
                    break
                instructions = ("Check against the original source. Correct these problems: "
                                + validation.explanation + " Follow the original JSON schema. Never invent source facts.")
                payload = {**payload, "model": model,
                           "messages": [*payload["messages"], {"role": "user", "content": instructions}]}
                if not models.supports_custom_temperature(model):
                    payload.pop("temperature", None)
            role = "fallback" if index else "primary"
            attempt = {"model": model, "role": role, "validation": "not_run", "cost": None}
            attempts.append(attempt)
            call_start = time.monotonic()
            try:
                response = send(client(), payload, action_name=action, model=model, kind=kind)
            except Exception as exc:
                attempt["failure"] = type(exc).__name__
                raise ExtractionError(health.provider_error(exc)[0]) from None
            finally:
                attempt["milliseconds"] = round((time.monotonic() - call_start) * 1000)
            record = usage.record_openai_usage(response, action, model=model, user_id=user_id,
                                               metadata={"adaptiveOperation": operation, "attempt": role})
            if record:
                attempt.update(inputTokens=record["promptTokens"], outputTokens=record["completionTokens"],
                               cachedTokens=record["metadata"].get("cachedTokens"),
                               cost=record["metadata"].get("standardCostUsd"))
            _notify("Validating extracted items…")
            choices = getattr(response, "choices", None)
            choice = choices[0] if choices else None
            message = getattr(choice, "message", None)
            text = getattr(message, "content", "") or ""
            validation = validate(text, profile, source=source, finish=getattr(choice, "finish_reason", ""),
                                  refused=bool(getattr(message, "refusal", None)))
            attempt.update(validation=validation.outcome, reasons=list(validation.codes))
            if validation.accepted:
                report.update(outcome="accepted", accepted=model)
                if _accepted.get() is not None:
                    _accepted.set(model)
                _notify("Extraction completed.")
                return Result(text, model, bool(index))
            if validation.outcome == "review":
                break
            if text:
                candidates.append({"model": model, "issues": validation.explanation, "unverifiedText": text})
            if index:
                break
            report["fallbackReason"] = list(validation.codes)
            if not fallback_ready:
                report["blocked"] = "fallback_unavailable"
                break
            _notify("Additional verification needed…")
        report["outcome"] = "review"
        _notify("Some items require review.")
        raise ExtractionError("Extraction requires review. " + validation.explanation +
                              (" No verified fallback available." if report.get("blocked") else ""))
    finally:
        if candidates and report["outcome"] != "accepted":
            report["outcome"] = "review"
            try:
                report["draft"] = _review_draft(user_id, operation, candidates)
            except OSError:
                report["draft"] = False
        report["milliseconds"] = round((time.monotonic() - started) * 1000)
        report["cost"] = (round(sum(a["cost"] for a in attempts), 6)
                          if attempts and all(a["cost"] is not None for a in attempts) else None)
        if user_id and attempts:
            # App activity has no billable tokens. API usage was recorded once per response.
            usage.record_app_activity(ACTIVITY, report, user_id=user_id)


def performance(user_id):
    records = usage.load_openai_usage_payload(usage.openai_usage_file_for_user(user_id), user_id=user_id)["records"]
    operations = [dict(record["metadata"], timestamp=record["createdAt"]) for record in records
                  if record.get("feature") == ACTIVITY and record.get("recordType") == usage.APP_ACTIVITY_RECORD_TYPE
                  and record.get("metadata", {}).get("operation")]
    count = len(operations)
    if not count:
        return {}
    retries = [op for op in operations if len(op["attempts"]) == 2]
    total = sum(op["cost"] for op in operations) if all(op.get("cost") is not None for op in operations) else None
    folder = storage_service.user_data_root(user_id) / "adaptive_review"
    for op in operations:
        op["draft"] = op.get("draft") and (folder / (op["operation"] + ".json")).is_file()
        for attempt in op["attempts"]:
            attempt["explanation"] = " ".join(REASONS.get(code, "") for code in attempt.get("reasons", []))
    return {
        "stats": {
            "Requests": count,
            "Primary success": f'{sum(op["accepted"] == op["primary"] for op in operations)/count:.1%}',
            "Fallback usage": f"{len(retries)/count:.1%}",
            "Fallback recovery": f'{sum(bool(op["accepted"]) for op in retries)/len(retries):.1%}' if retries else "—",
            "Manual review": f'{sum(op["outcome"] == "review" for op in operations)/count:.1%}',
            "Average time": f'{sum(op["milliseconds"] for op in operations)/count/1000:.2f} s',
            "Average estimated cost": "$%.6f" % (total/count) if total is not None else "—",
            "Total estimated cost": "$%.6f" % total if total is not None else "—",
        },
        "recent": list(reversed(operations[-10:])),
        "drafts": [op for op in reversed(operations) if op["draft"]],
        "priced": total is not None,
    }
