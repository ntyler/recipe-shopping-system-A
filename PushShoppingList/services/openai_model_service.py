import hashlib
import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PushShoppingList.services import master_data_url_service
from PushShoppingList.services import openai_model_health as health
from PushShoppingList.services import storage_service
from PushShoppingList.services.file_lock_service import workspace_write_lock


PACKAGE_DIR = Path(__file__).resolve().parent.parent
MODEL_OVERRIDES_FILE = Path(
    os.getenv("SHOPPING_APP_OPENAI_MODEL_OVERRIDES_FILE", PACKAGE_DIR / "openai_model_overrides.json")
)
MODEL_LIST_CACHE_FILE = Path(
    os.getenv("SHOPPING_APP_OPENAI_MODEL_LIST_CACHE_FILE", PACKAGE_DIR / "openai_model_list_cache.json")
)
MODEL_RECOMMENDATION_CACHE_FILE = Path(
    os.getenv(
        "SHOPPING_APP_OPENAI_MODEL_RECOMMENDATION_CACHE_FILE",
        PACKAGE_DIR / "openai_model_recommendation_cache.json",
    )
)
LOCAL_ENV_FILE = Path(os.getenv("SHOPPING_APP_LOCAL_ENV_FILE", PACKAGE_DIR.parent / "local_env.bat"))
MODEL_LIST_CACHE_TTL_SECONDS = 60 * 60
LOCAL_ENV_MODEL_BLOCK_BEGIN = "rem BEGIN Chat GPT Models admin panel selections"
LOCAL_ENV_MODEL_BLOCK_END = "rem END Chat GPT Models admin panel selections"
BAT_SET_ENV_RE = re.compile(r'^\s*set\s+"?([A-Za-z_][A-Za-z0-9_]*)=', re.IGNORECASE)
BAT_IF_NOT_DEFINED_SET_ENV_RE = re.compile(
    r'^\s*if\s+not\s+defined\s+([A-Za-z_][A-Za-z0-9_]*)\s+set\s+"?([A-Za-z_][A-Za-z0-9_]*)=',
    re.IGNORECASE,
)
_APPLIED_MODEL_OVERRIDES_SIGNATURE = None


OPENAI_MODEL_SETTINGS = (
    {
        "env_var": "OPENAI_MENU_MODEL",
        "workload": "complex",
        "feature": "Import Recipe URLs (Menu)",
        "default_model": "gpt-5.5",
        "description": "Recipe URL imports and menu-driven text/document recipe extraction.",
    },
    {
        "env_var": "OPENAI_MENU_MODEL",
        "workload": "complex",
        "feature": "Import Doc / Photo (Menu)",
        "default_model": "gpt-5.5",
        "description": "Uploaded documents and non-vision menu import extraction.",
    },
    {
        "env_var": "OPENAI_MENU_CLEANUP_MODEL",
        "workload": "focused",
        "feature": "Menu Cleanup / Equipment",
        "default_model": "gpt-4o-mini",
        "description": "One-call menu item normalization plus likely equipment prediction before lightweight menu stubs are saved.",
    },
    {
        "env_var": "OPENAI_MENU_RECIPE_MODEL",
        "workload": "complex",
        "feature": "Menu Recipe Generation (Full)",
        "default_model": "gpt-5.5",
        "description": "Full background enrichment that turns imported menu item stubs into detailed AI-inferred recipes.",
    },
    {
        "env_var": "OPENAI_MENU_FAST_RECIPE_MODEL",
        "feature": "Menu Recipe Generation (Fast)",
        "default_model": "gpt-4o-mini",
        "description": "Fast background enrichment model for smaller menu-item recipe batches.",
    },
    {
        "env_var": "OPENAI_MENU_FAILED_ITEM_MODEL",
        "feature": "Failed Menu Item Retry",
        "default_model": "gpt-5.4-mini",
        "description": "Targeted retry model used only for menu items that fail the normal menu recipe inference pass.",
    },
    {
        "env_var": "OPENAI_VISION_MODEL",
        "workload": "complex",
        "capability": "vision",
        "feature": "Image Vision",
        "default_model": "gpt-5.5",
        "description": "Read Text, Describe Recipe, and Generate Recipe From Image for image uploads.",
    },
    {
        "env_var": "OPENAI_RECIPE_MODEL",
        "feature": "Recipe Helpers",
        "default_model": "gpt-4o-mini",
        "description": "General recipe helper fallback used outside the menu and vision import paths.",
    },
    {
        "env_var": "OPENAI_COOKBOOK_ITEM_MODEL",
        "feature": "Cookbook Item Details",
        "default_model": "gpt-5.5-mini",
        "description": "Fill missing cookbook/menu-item recipe details such as ingredients, equipment, instructions, servings, and time estimates.",
    },
    {
        "env_var": "OPENAI_RECIPE_CATEGORY_MODEL",
        "workload": "focused",
        "feature": "Recipe Categories",
        "default_model": "gpt-4o-mini",
        "description": "Cookbook/category suggestions for imported and edited recipes.",
    },
    {
        "env_var": "OPENAI_NUTRITION_MODEL",
        "feature": "Nutrition",
        "default_model": "gpt-4o-mini",
        "description": "Per-serving and recipe nutrition estimates.",
    },
    {
        "env_var": "OPENAI_RECIPE_NOTE_MODEL",
        "feature": "Recipe Notes",
        "default_model": "gpt-4o-mini",
        "description": "Recipe reflection and note helpers.",
    },
    {
        "env_var": "OPENAI_PRODUCT_ANALYSIS_MODEL",
        "feature": "Product Analysis",
        "default_model": "gpt-4o-mini",
        "description": "Store product matching and selection analysis.",
    },
    {
        "env_var": "OPENAI_INGREDIENT_REVIEW_MODEL",
        "feature": "Ingredient Review",
        "default_model": "gpt-4o-mini",
        "description": "Ingredient cleanup and ambiguity review.",
    },
    {
        "env_var": "OPENAI_INGREDIENT_STORE_SECTION_MODEL",
        "workload": "focused",
        "feature": "Ingredient Store-Section Review",
        "default_model": "gpt-4o-mini",
        "fallback_env_vars": ("OPENAI_INGREDIENT_REVIEW_MODEL", "OPENAI_RECIPE_MODEL"),
        "description": "Independent AI second opinions for unconfirmed Misc ingredient store sections.",
    },
    {
        "env_var": "OPENAI_FOOD_RULES_MODEL",
        "feature": "Food Rules",
        "default_model": "gpt-4o-mini",
        "description": "Food restriction and rule checks.",
    },
    {
        "env_var": "OPENAI_HEALTH_REFERENCE_MODEL",
        "feature": "Health Condition Reference Review",
        "description": "Review public health references and suggest evidence-backed updates for administrators.",
        "default_model": "gpt-5.4-mini",
    },
    {
        "env_var": "OPENAI_DIETARY_PROFILE_MODEL",
        "feature": "Dietary Profile Organization",
        "description": "Group food rules into dietary profiles for review before saving.",
        "default_model": "gpt-5.4-mini",
        "fallback_env_vars": ("OPENAI_FOOD_RULES_MODEL", "OPENAI_RECIPE_MODEL"),
    },
    {
        "env_var": "OPENAI_FOOD_REVIEW_MODEL",
        "feature": "Food Alternatives",
        "default_model": "gpt-4o-mini",
        "description": "Alternative suggestions for food review.",
    },
    {
        "env_var": "OPENAI_ADDRESS_MODEL",
        "workload": "focused",
        "feature": "Home Address",
        "default_model": "gpt-4o-mini",
        "description": "Address completion when local parsing needs help.",
    },
    {
        "env_var": "OPENAI_PING_TEXT_MODEL",
        "workload": "focused",
        "capability": "text",
        "feature": "OpenAI Ping",
        "default_model": "gpt-4o-mini",
        "description": "Debug ping route used to verify basic text-model connectivity.",
    },
    {
        "env_var": "OPENAI_TRANSCRIPTION_MODEL",
        "capability": "audio",
        "feature": "Audio Transcription",
        "default_model": "whisper-1",
        "description": "Audio transcription for social video recipe imports.",
    },
    {
        "env_var": "OPENAI_STEP_IMAGE_MODEL",
        "capability": "image",
        "feature": "Recipe Step Images",
        "default_model": "gpt-image-1",
        "description": "Illustrations for steps, ingredients and equipment.",
    },
    {
        "env_var": "OPENAI_RECIPE_TITLE_IMAGE_MODEL",
        "capability": "image",
        "feature": "Recipe Title Images",
        "default_model": "gpt-image-1",
        "fallback_env_vars": ("OPENAI_STEP_IMAGE_MODEL",),
        "description": "OpenAI image generation for recipe title and gallery artwork.",
    },
    {
        "env_var": "OPENAI_PANTRY_IMAGE_MODEL",
        "capability": "image",
        "feature": "Pantry Item Images",
        "default_model": "gpt-image-1",
        "fallback_env_vars": ("OPENAI_STEP_IMAGE_MODEL",),
        "description": "OpenAI image generation for pantry inventory items.",
    },
    {
        "env_var": "OPENAI_ASSISTANT_MODEL",
        "workload": "focused",
        "feature": "AI Assistant",
        "default_model": "gpt-4o-mini",
        "description": "Answer workspace questions, interpret photos and prepare changes for review.",
    },
    {
        "env_var": "OPENAI_SUPPORT_MODEL",
        "workload": "focused",
        "feature": "Customer Support",
        "default_model": "gpt-4o-mini",
        "description": "Write support replies from the customer-visible ticket conversation and identify requests that need staff.",
    },
)

OPENAI_MODEL_USAGE_BY_ENV = {
    "OPENAI_ASSISTANT_MODEL": {
        "kind": "settings", "icon": "AI", "title": "AI Assistant",
        "detail": "Tools", "href": "/#aiAssistant",
        "surfaces": ("Workspace questions", "Action previews", "Meal planning"),
    },
    "OPENAI_SUPPORT_MODEL": {
        "kind": "settings", "icon": "AI", "title": "Feedback & Support",
        "detail": "Customer support assistant", "href": "/#settingsFeedbackPanel",
        "surfaces": ("Ticket replies", "Escalation"),
    },
    "OPENAI_MENU_MODEL": {
        "kind": "import",
        "icon": "URL",
        "title": "Import workspace",
        "detail": "Recipe URLs and menu documents",
        "href": "/#importPage",
        "surfaces": ("Recipe URL", "Menu document"),
    },
    "OPENAI_MENU_CLEANUP_MODEL": {
        "kind": "menu",
        "icon": "FIX",
        "title": "Menu imports",
        "detail": "Cleanup and equipment prediction",
        "href": "/#menusPage",
        "surfaces": ("Menu cleanup", "Equipment"),
    },
    "OPENAI_MENU_RECIPE_MODEL": {
        "kind": "menu",
        "icon": "FULL",
        "title": "Menus",
        "detail": "Full recipe generation jobs",
        "href": "/#menusPage",
        "surfaces": ("Menu item", "Full generation"),
    },
    "OPENAI_MENU_FAST_RECIPE_MODEL": {
        "kind": "menu",
        "icon": "FAST",
        "title": "Menus",
        "detail": "Fast recipe generation batches",
        "href": "/#menusPage",
        "surfaces": ("Menu item", "Fast generation"),
    },
    "OPENAI_MENU_FAILED_ITEM_MODEL": {
        "kind": "menu",
        "icon": "TRY",
        "title": "Menu job recovery",
        "detail": "Retries failed menu items",
        "href": "/#menusPage",
        "surfaces": ("Failed items", "Retry"),
    },
    "OPENAI_VISION_MODEL": {
        "kind": "media",
        "icon": "IMG",
        "title": "Import from image",
        "detail": "Reads and describes uploaded photos",
        "href": "/#generateImagePage",
        "surfaces": ("Photo upload", "Vision"),
    },
    "OPENAI_RECIPE_MODEL": {
        "kind": "recipe",
        "icon": "HELP",
        "title": "Recipe helpers",
        "detail": "Recipe discovery and general recipe AI fallback",
        "href": "/#recipesPage",
        "surfaces": ("Recipes", "Discover with AI", "Editor helpers"),
    },
    "OPENAI_COOKBOOK_ITEM_MODEL": {
        "kind": "recipe",
        "icon": "BOOK",
        "title": "Cookbooks",
        "detail": "Fills missing recipe details",
        "href": "/#cookbooksPage",
        "surfaces": ("Cookbook item", "Fill details"),
    },
    "OPENAI_RECIPE_CATEGORY_MODEL": {
        "kind": "recipe",
        "icon": "TAG",
        "title": "Recipe categories",
        "detail": "Suggests cookbook organization",
        "href": "/#cookbooksPage",
        "surfaces": ("Categories", "Cookbooks"),
    },
    "OPENAI_NUTRITION_MODEL": {
        "kind": "recipe",
        "icon": "NUTR",
        "title": "Recipe editor",
        "detail": "Nutrition tab estimates",
        "href": "/#recipesPage",
        "surfaces": ("Nutrition", "Per serving"),
    },
    "OPENAI_RECIPE_NOTE_MODEL": {
        "kind": "recipe",
        "icon": "NOTE",
        "title": "Recipe editor",
        "detail": "Notes and reflection helpers",
        "href": "/#recipesPage",
        "surfaces": ("Notes", "Recipe editor"),
    },
    "OPENAI_PRODUCT_ANALYSIS_MODEL": {
        "kind": "shopping",
        "icon": "SHOP",
        "title": "Compare Prices",
        "detail": "Product matching and selection",
        "href": "/#priceComparisonPage",
        "surfaces": ("Store products", "Comparison"),
    },
    "OPENAI_INGREDIENT_REVIEW_MODEL": {
        "kind": "data",
        "icon": "DATA",
        "title": "Ingredient",
        "detail": "Cleanup, duplicates, and AI review",
        "href": "/admin/master-data/ingredients",
        "surfaces": ("Ingredients", "AI review"),
    },
    "OPENAI_INGREDIENT_STORE_SECTION_MODEL": {
        "kind": "data",
        "icon": "AIS",
        "title": "Ingredient Store Sections",
        "detail": "AI second opinions for unconfirmed Misc items",
        "href": "/admin/master-data/ingredients",
        "surfaces": ("Store sections", "AI second opinion"),
    },
    "OPENAI_FOOD_RULES_MODEL": {
        "kind": "settings",
        "icon": "RULE",
        "title": "Rules & Automation",
        "detail": "Food restriction checks",
        "href": "/#settingsRulesAutomationPanel",
        "surfaces": ("Food rules", "Restrictions"),
    },
    "OPENAI_HEALTH_REFERENCE_MODEL": {
        "kind": "settings",
        "icon": "REF",
        "title": "Health Conditions Master Library",
        "detail": "Reference checks and suggested changes",
        "href": "/admin/master-data/health-conditions",
        "surfaces": ("References", "AI review"),
    },
    "OPENAI_DIETARY_PROFILE_MODEL": {
        "kind": "settings",
        "icon": "RULE",
        "title": "Settings → Rules & Automation",
        "detail": "Food Restriction Rules → Organize Rules with AI",
        "href": "/#rulesCard",
        "surfaces": ("Dietary profiles", "Food rules"),
    },
    "OPENAI_FOOD_REVIEW_MODEL": {
        "kind": "recipe",
        "icon": "SWAP",
        "title": "Recipe alternatives",
        "detail": "Food-review substitutions",
        "href": "/#recipesPage",
        "surfaces": ("Alternatives", "Ingredients"),
    },
    "OPENAI_ADDRESS_MODEL": {
        "kind": "settings",
        "icon": "MAP",
        "title": "Location settings",
        "detail": "Home-address completion",
        "href": "/#settingsLocationPanel",
        "surfaces": ("Home address", "Location"),
    },
    "OPENAI_PING_TEXT_MODEL": {
        "kind": "settings",
        "icon": "PING",
        "title": "AI connection test",
        "detail": "Basic text-model diagnostics",
        "href": "/#userAccountSection",
        "surfaces": ("Diagnostics", "Connection"),
    },
    "OPENAI_TRANSCRIPTION_MODEL": {
        "kind": "media",
        "icon": "AUDIO",
        "title": "Import workspace",
        "detail": "Social-video audio transcription",
        "href": "/#importPage",
        "surfaces": ("Social video", "Transcription"),
    },
    "OPENAI_STEP_IMAGE_MODEL": {
        "kind": "media",
        "icon": "STEP",
        "title": "Recipe instructions",
        "detail": "Generates step illustrations",
        "href": "/#recipesPage",
        "surfaces": ("Instructions", "Step images"),
    },
    "OPENAI_RECIPE_TITLE_IMAGE_MODEL": {
        "kind": "media",
        "icon": "TITLE",
        "title": "Recipe editor",
        "detail": "Generates title and gallery artwork",
        "href": "/#recipesPage",
        "surfaces": ("Title image", "Recipe gallery"),
    },
    "OPENAI_PANTRY_IMAGE_MODEL": {
        "kind": "media",
        "icon": "PAN",
        "title": "Pantry",
        "detail": "Generates pantry item images",
        "href": "/#pantryPage",
        "surfaces": ("Pantry items", "Inventory images"),
    },
}


def openai_model_usage(env_var):
    usage = OPENAI_MODEL_USAGE_BY_ENV.get(env_var) or {
        "kind": "settings",
        "icon": "AI",
        "title": "AI Pantry",
        "detail": "OpenAI-powered application feature",
        "href": "/#userAccountSection",
        "surfaces": ("AI feature",),
    }
    rendered_usage = {
        **usage,
        "surfaces": list(usage.get("surfaces") or []),
    }
    if rendered_usage.get("href") == "/admin/master-data/ingredients":
        rendered_usage["href"] = master_data_url_service.build_master_data_url(
            "ingredients",
            viewer_user_id=storage_service.active_user_id(),
        )
    return rendered_usage

# Legacy cookbook inference reads this mapping when no model is configured.
# Admin previews never write the file or use it for strategy recommendations.
DEFAULT_RECOMMENDED_MODEL_BY_ENV = {
    setting["env_var"]: {
        "image": health.IMAGE, "audio": health.AUDIO,
    }.get(health.profile(setting), health.FULL if setting["env_var"] in {
        "OPENAI_MENU_MODEL", "OPENAI_MENU_RECIPE_MODEL", "OPENAI_VISION_MODEL"
    } else health.MINI)
    for setting in OPENAI_MODEL_SETTINGS
}
DEFAULT_VISIBLE_MODEL_PREFIXES = (
    "gpt-",
    "o",
    "gpt-image-",
    "gpt-audio-",
    "gpt-realtime-",
)
DEFAULT_EXCLUDED_MODEL_PREFIXES = (
    "text-embedding-",
    "whisper-",
    "tts-",
    "omni-moderation-",
    "davinci-",
    "babbage-",
)
DEFAULT_EXCLUDED_MODEL_MARKERS = (
    "deprecated",
    "legacy",
)

MODEL_GROUPS = (
    ("GPT-6 Models", lambda model: model.startswith("gpt-6")),
    ("GPT-5 Models", lambda model: model.startswith("gpt-5")),
    ("GPT-4 Models", lambda model: model.startswith("gpt-4")),
    ("Reasoning Models", lambda model: re.match(r"^o\d", model) is not None),
    ("Image Models", lambda model: model.startswith("gpt-image-")),
    ("Audio Models", lambda model: model.startswith(("gpt-audio-", "gpt-realtime-")) or model in {"gpt-audio", "gpt-realtime"}),
)


def unique_model_settings():
    seen = set()
    settings = []
    for setting in OPENAI_MODEL_SETTINGS:
        env_var = setting["env_var"]
        if env_var in seen:
            continue
        seen.add(env_var)
        settings.append(setting)
    return settings


def supports_custom_temperature(model):
    normalized_model = str(model or "").strip().lower()
    return not normalized_model.startswith(("gpt-5", "gpt-6"))


def normalize_model_name(value):
    value = str(value or "").strip()
    if not value:
        return ""

    if not re.match(r"^[A-Za-z0-9._:/-]+$", value):
        return ""

    return value[:120]


def utc_timestamp():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def format_model_cache_timestamp(value):
    value = str(value or "").strip()
    if not value:
        return "Never"

    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except Exception:
        return value

    return parsed.strftime("%b %-d, %Y %-I:%M %p UTC") if os.name != "nt" else parsed.strftime("%b %#d, %Y %#I:%M %p UTC")


def load_openai_model_cache():
    if not MODEL_LIST_CACHE_FILE.exists():
        return {}

    try:
        payload = json.loads(MODEL_LIST_CACHE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}

    if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
        return {}
    if not all(isinstance(name, str) and name == normalize_model_name(name) for name in payload["models"]):
        return {}
    if "shutdown_dates" in payload and not isinstance(payload["shutdown_dates"], dict):
        payload.pop("shutdown_dates")
    return payload


def save_openai_model_cache(models, shutdown_dates=None):
    clean_models = sorted({
        normalize_model_name(model)
        for model in (models or [])
        if normalize_model_name(model)
    }, key=str.lower)
    payload = {
        "models": clean_models,
        "shutdown_dates": shutdown_dates or {},
        "last_refreshed": utc_timestamp(),
        "total_count": len(clean_models),
    }
    MODEL_LIST_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    MODEL_LIST_CACHE_FILE.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return payload


def load_openai_model_recommendation_cache():
    if not MODEL_RECOMMENDATION_CACHE_FILE.exists():
        return {}

    try:
        payload = json.loads(MODEL_RECOMMENDATION_CACHE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}

    return payload if isinstance(payload, dict) else {}


def openai_model_recommendations():
    cache_payload = load_openai_model_recommendation_cache()
    if cache_payload.get("version") != 2:
        cache_payload = {}
    cached_mappings = cache_payload.get("mappings", {}) if isinstance(cache_payload.get("mappings"), dict) else {}
    mappings = {
        **DEFAULT_RECOMMENDED_MODEL_BY_ENV,
        **{
            env_var: normalize_model_name(model)
            for env_var, model in cached_mappings.items()
            if normalize_model_name(model)
        },
    }

    if cache_payload.get("last_refreshed"):
        last_refreshed = cache_payload.get("last_refreshed", "")
        source = "Cached"
    else:
        try:
            last_refreshed = datetime.fromtimestamp(Path(__file__).stat().st_mtime, timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        except Exception:
            last_refreshed = ""
        source = "Bundled"

    return {
        "mappings": mappings,
        "source": source,
        "last_refreshed": last_refreshed,
        "last_refreshed_display": format_model_cache_timestamp(last_refreshed) if last_refreshed else "Never",
        "total_count": len([
            env_var
            for env_var in {setting["env_var"] for setting in unique_model_settings()}
            if normalize_model_name(mappings.get(env_var))
        ]),
    }


def openai_model_cache_is_fresh(cache_payload):
    last_refreshed = str((cache_payload or {}).get("last_refreshed") or "").strip()
    if not last_refreshed:
        return False

    try:
        refreshed = datetime.fromisoformat(last_refreshed.replace("Z", "+00:00")).timestamp()
    except Exception:
        return False

    return time.time() - refreshed < MODEL_LIST_CACHE_TTL_SECONDS


def fetch_openai_models_from_api():
    """One list request. A missing lifecycle field is distinct from explicit null."""
    if not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError("Missing API credentials")
    from openai import OpenAI

    models, shutdowns = set(), {}
    for record in OpenAI(timeout=12, max_retries=0).models.list().data:
        name = normalize_model_name(record.id)
        if not name:
            continue
        models.add(name)
        fields = record.model_dump(exclude_unset=True)
        if "shutdown_date" in fields:
            value = fields["shutdown_date"]
            shutdowns[name] = None if value is None else str(value)
    if not models:
        raise ValueError("Empty model list")
    return sorted(models), shutdowns


def openai_model_list(force_refresh=False, *, cache_only=False):
    cache = load_openai_model_cache()
    warning = ""
    source = "Cached"
    needs_refresh = (not cache.get("models") or "shutdown_dates" not in cache
                     or not openai_model_cache_is_fresh(cache))
    # Rendering the shell or following an admin link must never contact the provider.
    if cache_only and needs_refresh:
        warning = "Model health needs verification. Select Check Model Health to refresh the saved list."
    elif not cache_only and (force_refresh or needs_refresh):
        try:
            names, dates = fetch_openai_models_from_api()
            cache = save_openai_model_cache(names, dates)
            source = "Live API"
        except Exception as exc:
            detail = health.provider_error(exc)[0] if os.getenv("OPENAI_API_KEY") else "API key is missing."
            warning = f"Model check failed. {detail} Previous results retained. Access is unverified."
    refreshed = cache.get("last_refreshed", "")
    return {
        "models": cache.get("models", []),
        "shutdown_dates": cache.get("shutdown_dates", {}),
        "source": source, "warning": warning,
        "last_refreshed": refreshed,
        "last_refreshed_display": format_model_cache_timestamp(refreshed) if refreshed else "Never",
        "total_count": len(cache.get("models", [])),
    }


def model_visible_by_default(model):
    normalized = normalize_model_name(model).lower()
    if not normalized:
        return False
    if normalized.startswith(DEFAULT_EXCLUDED_MODEL_PREFIXES):
        return False
    if any(marker in normalized for marker in DEFAULT_EXCLUDED_MODEL_MARKERS):
        return False
    return normalized.startswith(DEFAULT_VISIBLE_MODEL_PREFIXES)


def group_openai_models(models):
    grouped = []
    used = set()
    clean_models = sorted({
        normalize_model_name(model)
        for model in (models or [])
        if normalize_model_name(model)
    }, key=str.lower)

    for label, matcher in MODEL_GROUPS:
        items = [model for model in clean_models if matcher(model.lower())]
        if items:
            grouped.append({"label": label, "models": items})
            used.update(items)

    other = [model for model in clean_models if model not in used]
    if other:
        grouped.append({"label": "Other Models", "models": other})

    return grouped


def model_choices_for_row(model_list, selected_model, show_advanced_models=False):
    all_models = [
        normalize_model_name(model)
        for model in (model_list or [])
        if normalize_model_name(model)
    ]
    visible_models = all_models if show_advanced_models else [
        model for model in all_models if model_visible_by_default(model)
    ]
    selected_model = normalize_model_name(selected_model)
    selected_available = bool(selected_model and selected_model in all_models)

    if selected_model and selected_model not in visible_models:
        visible_models = [selected_model, *visible_models]

    return {
        "groups": group_openai_models(visible_models),
        "selected_available": selected_available,
    }


def model_configuration(strict=False):
    """One snapshot for primary assignments and their optional adaptive fallbacks."""
    try:
        data = json.loads(MODEL_OVERRIDES_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("models"), dict):
            raise ValueError("Invalid model configuration")
        models = clean_openai_model_mapping(data["models"])
        routes = data.get("adaptive", {})
        if not isinstance(routes, dict):
            raise ValueError("Invalid adaptive routing")
        if any(key not in models or key not in health.ADAPTIVE_FEATURES or not isinstance(value, str)
               or not value.strip() for key, value in routes.items()):
            raise ValueError("Invalid adaptive model pair")
        return models, routes
    except FileNotFoundError:
        return {}, {}
    except (OSError, ValueError):
        if strict:
            raise
        return {}, {}


def load_openai_model_overrides():
    return model_configuration()[0]


def openai_model_overrides_signature():
    try:
        stat = MODEL_OVERRIDES_FILE.stat()
    except OSError:
        return (str(MODEL_OVERRIDES_FILE), None, None)

    return (str(MODEL_OVERRIDES_FILE), stat.st_mtime_ns, stat.st_size)


def sync_openai_model_environment_from_overrides(force=False, clear_missing=False):
    global _APPLIED_MODEL_OVERRIDES_SIGNATURE

    signature = openai_model_overrides_signature()
    if not force and signature == _APPLIED_MODEL_OVERRIDES_SIGNATURE:
        return False

    apply_openai_model_environment(
        load_openai_model_overrides(),
        clear_missing=clear_missing,
    )
    _APPLIED_MODEL_OVERRIDES_SIGNATURE = signature
    return True


def _atomic_replace(path, contents):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp_path = Path(temp.name)
        try:
            temp.write(contents)
            temp.flush()
            os.fsync(temp.fileno())
        except Exception:
            temp.close()
            temp_path.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)


def save_openai_model_overrides(overrides, adaptive=None):
    data = {"models": overrides}
    if adaptive:
        data["adaptive"] = adaptive
    _atomic_replace(MODEL_OVERRIDES_FILE, (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode())


def batch_set_line_env_var(line):
    line = str(line or "")
    match = BAT_IF_NOT_DEFINED_SET_ENV_RE.match(line)
    if match:
        return match.group(2)

    match = BAT_SET_ENV_RE.match(line)
    if match:
        return match.group(1)

    return ""


def clean_openai_model_mapping(models):
    allowed = {setting["env_var"] for setting in unique_model_settings()}
    return {
        env_var: model
        for env_var, model in (
            (str(key or "").strip(), normalize_model_name(value))
            for key, value in (models or {}).items()
        )
        if env_var in allowed and model
    }


def openai_model_env_lines(models):
    clean_models = clean_openai_model_mapping(models)
    lines = [
        LOCAL_ENV_MODEL_BLOCK_BEGIN,
    ]
    for setting in unique_model_settings():
        env_var = setting["env_var"]
        model = clean_models.get(env_var, "")
        if model:
            lines.append(f"set {env_var}={model}")
    lines.append(LOCAL_ENV_MODEL_BLOCK_END)
    return lines


def save_openai_model_local_env(models):
    clean_models = clean_openai_model_mapping(models)
    allowed_env_vars = set(clean_models)
    existing_lines = []
    if LOCAL_ENV_FILE.exists():
        existing_lines = LOCAL_ENV_FILE.read_text(encoding="utf-8").splitlines()

    kept_lines = []
    skipping_model_block = False
    for line in existing_lines:
        stripped = line.strip()
        if stripped == LOCAL_ENV_MODEL_BLOCK_BEGIN:
            skipping_model_block = True
            continue
        if stripped == LOCAL_ENV_MODEL_BLOCK_END:
            skipping_model_block = False
            continue
        if skipping_model_block:
            continue
        if batch_set_line_env_var(line) in allowed_env_vars:
            continue
        kept_lines.append(line)

    if not kept_lines:
        kept_lines = ["@echo off"]

    while kept_lines and not kept_lines[-1].strip():
        kept_lines.pop()

    if clean_models:
        kept_lines.extend(["", *openai_model_env_lines(clean_models)])

    LOCAL_ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
    _atomic_replace(LOCAL_ENV_FILE, (os.linesep.join(kept_lines) + os.linesep).encode())


def apply_openai_model_environment(models, clear_missing=True):
    clean_models = clean_openai_model_mapping(models)
    for setting in unique_model_settings():
        env_var = setting["env_var"]
        model = clean_models.get(env_var, "")
        if model:
            os.environ[env_var] = model
        elif clear_missing:
            os.environ.pop(env_var, None)

    refresh_openai_model_runtime_bindings()


def refresh_openai_model_runtime_bindings():
    recipe_model = os.getenv("OPENAI_RECIPE_MODEL", default_model_for_env("OPENAI_RECIPE_MODEL"))
    ping_text_model = os.getenv("OPENAI_PING_TEXT_MODEL", default_model_for_env("OPENAI_PING_TEXT_MODEL"))
    product_model = os.getenv("OPENAI_PRODUCT_ANALYSIS_MODEL", recipe_model)
    food_rules_model = os.getenv("OPENAI_FOOD_RULES_MODEL", recipe_model)
    food_review_model = os.getenv("OPENAI_FOOD_REVIEW_MODEL", recipe_model)
    ingredient_review_model = os.getenv("OPENAI_INGREDIENT_REVIEW_MODEL", recipe_model)
    ingredient_store_section_model = os.getenv(
        "OPENAI_INGREDIENT_STORE_SECTION_MODEL",
        ingredient_review_model,
    )

    module_updates = {
        "PushShoppingList.services.recipe_extract_service": {
            "MODEL": recipe_model,
            "OPENAI_PING_TEXT_MODEL": ping_text_model,
        },
        "PushShoppingList.routes.recipe_routes": {
            "MODEL": recipe_model,
            "OPENAI_PING_TEXT_MODEL": ping_text_model,
        },
        "PushShoppingList.routes.job_routes": {"MODEL": recipe_model},
        "PushShoppingList.services.recipe_edit_service": {"MODEL": recipe_model},
        "PushShoppingList.services.product_selection_service": {"PRODUCT_ANALYSIS_MODEL": product_model},
        "PushShoppingList.services.food_rules_service": {"MODEL": food_rules_model},
        "PushShoppingList.services.food_review_alternative_service": {"MODEL": food_review_model},
        "PushShoppingList.services.ingredient_text_review_service": {"MODEL": ingredient_review_model},
        "PushShoppingList.services.ingredient_duplicate_review_service": {
            "MODEL": ingredient_review_model,
            "SECOND_OPINION_MODEL": ingredient_review_model,
        },
        "PushShoppingList.services.ingredient_store_section_review_service": {
            "MODEL": ingredient_store_section_model,
        },
    }
    for module_name, updates in module_updates.items():
        module = sys.modules.get(module_name)
        if not module:
            continue
        for name, value in updates.items():
            setattr(module, name, value)


def apply_openai_model_overrides():
    sync_openai_model_environment_from_overrides(force=True, clear_missing=False)


def default_model_for_env(env_var):
    for setting in unique_model_settings():
        if setting["env_var"] == env_var:
            return setting["default_model"]
    return "gpt-4o-mini"


def model_value_for_env(env_var, default_model=None):
    sync_openai_model_environment_from_overrides()
    env_var = str(env_var or "").strip()
    default_model = str(default_model or default_model_for_env(env_var)).strip() or "gpt-4o-mini"
    setting = next(
        (candidate for candidate in unique_model_settings() if candidate["env_var"] == env_var),
        {},
    )
    model, source = _read_model(env_var, default_model, setting, load_openai_model_overrides())
    if source == "admin override" and os.getenv(env_var) != model:
        os.environ[env_var] = model
        refresh_openai_model_runtime_bindings()
    return model, source


def _read_model(env_var, default_model, setting, overrides):
    """Resolve saved and inherited assignments without touching runtime bindings."""
    if overrides.get(env_var):
        return overrides[env_var], "admin override"
    env_model = str(os.getenv(env_var, "")).strip()
    if env_model:
        return env_model, "environment"

    for fallback_env_var in setting.get("fallback_env_vars", ()):
        fallback_model = overrides.get(fallback_env_var) or str(os.getenv(fallback_env_var, "")).strip()
        if fallback_model:
            return fallback_model, f"fallback: {fallback_env_var}"

    return default_model, "default"


def adaptive_metrics(user):
    from PushShoppingList.services.adaptive_menu_service import performance
    return performance(user.get("user_id")) if user.get("user_id") else {}


def chatgpt_models_dashboard_for_user(user, show_advanced_models=False, force_refresh=False,
                                      strategy=health.DEFAULT_STRATEGY, *, cache_only=False):
    from PushShoppingList.services.user_account_service import is_admin_user

    if not is_admin_user(user):
        return {"is_admin": False, "rows": [], "messages": [], "errors": []}
    if strategy not in health.STRATEGIES:
        raise ValueError("Unknown recommendation strategy.")
    overrides, routes = model_configuration()
    model_list = openai_model_list(force_refresh=force_refresh, cache_only=cache_only)
    available_models = model_list.get("models", [])
    profiles = {}
    all_names = set(available_models) | set(routes.values())
    settings = unique_model_settings()
    resolved = {setting["env_var"]: _read_model(setting["env_var"], setting["default_model"], setting, overrides)
                for setting in settings}
    all_names.update(model for model, _ in resolved.values())
    # Share only the model catalog cache. Generate all previews from one
    # health snapshot for instant switching, without stale mapping files.
    plans = {name: {} for name in health.STRATEGIES}
    now = datetime.now(timezone.utc)
    valid_until = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    if model_list["last_refreshed"] and not model_list["warning"]:
        refreshed = datetime.fromisoformat(model_list["last_refreshed"].replace("Z", "+00:00"))
        valid_until = min(valid_until, refreshed.astimezone(timezone.utc) + timedelta(seconds=MODEL_LIST_CACHE_TTL_SECONDS))
    rows = []
    for setting in settings:
        feature_names = [
            row["feature"]
            for row in OPENAI_MODEL_SETTINGS
            if row["env_var"] == setting["env_var"]
        ]
        descriptions = [
            row["description"]
            for row in OPENAI_MODEL_SETTINGS
            if row["env_var"] == setting["env_var"]
        ]
        env = setting["env_var"]
        model, source = resolved[env]
        kind = health.profile(setting)
        if kind not in profiles:
            profiles[kind] = {
                name: {**health.assess(name, kind, model_list, now.date()),
                       "temperature": supports_custom_temperature(name)}
                for name in sorted(all_names)
            }
        checks = profiles[kind]
        current = checks[model]
        for name, plan in plans.items():
            candidate, reason = health.recommendation(setting, name, checks, model)
            plan[env] = {"model": candidate, "reason": reason}
        adaptive_choices = {}
        if env in health.ADAPTIVE_FEATURES:
            adaptive_choices = health.adaptive_choices(checks)
            plans[health.ADAPTIVE][env] = health.adaptive_proposal(adaptive_choices)
        proposed = plans[strategy][env]
        choices = model_choices_for_row(
            [name for name in available_models if checks[name]["selectable"]
             and (show_advanced_models or not checks[name]["advanced"])],
            model, show_advanced_models=True,
        )
        rows.append({
            **setting,
            "feature": " / ".join(feature_names),
            "description": " ".join(descriptions),
            "model": model,
            "profile": kind,
            "can_adapt": env in health.ADAPTIVE_FEATURES,
            "adaptive_choices": adaptive_choices,
            "fallback": routes.get(env, ""),
            "health": current,
            "model_groups": choices["groups"],
            "model_choices": [name for group in choices["groups"] for name in group["models"]],
            "selected_available": model in available_models,
            "unavailable_warning": "" if current["status"] == "Supported" else current["reason"],
            "proposed_model": proposed["model"],
            "proposed_model_reason": proposed["reason"],
            "source": source,
            "is_override": setting["env_var"] in overrides,
            "supports_temperature": supports_custom_temperature(model),
            "usage": openai_model_usage(setting["env_var"]),
        })

    messages = []
    if model_list.get("warning"):
        messages.append({"category": "warning", "text": model_list["warning"]})

    return {
        "is_admin": True,
        "rows": rows,
        "health_profiles": profiles,
        "statuses": health.STATUSES,
        "errors": [],
        "messages": messages,
        "override_file": str(MODEL_OVERRIDES_FILE),
        "available_models_count": int(model_list.get("total_count") or 0),
        "last_refreshed": model_list.get("last_refreshed", ""),
        "last_refreshed_display": model_list.get("last_refreshed_display", "Never"),
        "model_list_source": model_list.get("source", "Cached"),
        "strategies": health.STRATEGIES,
        "adaptive_metrics": adaptive_metrics(user),
        "strategy": strategy,
        "plans": plans,
        "preference_key": hashlib.sha256(str(user.get("user_id") or user.get("email", "")).encode()).hexdigest()[:24],
        "valid_until": valid_until.isoformat(),
        "recommendations_checked": format_model_cache_timestamp(now.isoformat()),
        "unverified": bool(model_list["warning"]),
        "show_advanced_models": bool(show_advanced_models),
    }


def update_openai_model_settings_for_admin(user, form):
    from PushShoppingList.services.user_account_service import is_admin_user

    if not is_admin_user(user):
        return {"ok": False, "errors": ["Admin access is required."]}
    if form.get("strategy", health.DEFAULT_STRATEGY) not in health.STRATEGIES:
        return {"ok": False, "errors": ["Unknown recommendation strategy."]}
    if form.get("action") not in (None, "", "save"):
        return {"ok": False, "errors": ["Review your selections and use Save Models."]}

    if any(key.startswith("adaptive_") and key[9:] not in health.ADAPTIVE_FEATURES for key in form):
        return {"ok": False, "errors": ["Unknown adaptive feature."]}
    catalog = openai_model_list()
    try:
        with workspace_write_lock("model-settings", timeout_seconds=5, lock_root=MODEL_OVERRIDES_FILE.parent):
            return _save_model_form(form, catalog)
    except (ValueError, OSError):
        return {"ok": False, "errors": ["Could not safely update model settings. Reload and try again."]}


def _save_model_form(form, catalog):
    before, routes = model_configuration(strict=True)
    changes = {}
    errors = []
    next_routes = routes.copy()
    for setting in unique_model_settings():
        env = setting["env_var"]
        key = f"model_{env}"
        route_key = "adaptive_" + env
        if key not in form:
            if route_key in form:
                errors.append("A primary model is required.")
            continue
        raw = str(form[key]).strip()
        saved = _read_model(env, setting["default_model"], setting, before)[0]
        # Unchanged invalid assignments may be fixed incrementally. Never turn
        # a displayed fallback, environment value or default into an override.
        previous = routes.get(env, "")
        fallback = str(form.get(route_key, previous)).strip()
        if ((previous or route_key in form) and
                (form.get("original_fallback_" + env) != previous or form.get("original_" + env) != saved)):
            errors.append("Menu routing changed in another session. Reload before saving.")
            continue
        if raw == saved and previous == fallback:
            continue
        if form.get("original_" + env, saved) != saved:
            errors.append(f"{setting['feature']} changed in another session. Reload before saving.")
            continue
        if not raw or normalize_model_name(raw) != raw:
            errors.append(f"{setting['feature']} requires a valid model ID.")
            continue
        check = health.assess(raw, health.profile(setting), catalog)
        if not check["selectable"] or (form.get("proposed_" + env) == "1" and check["status"] != "Supported"):
            errors.append(f"{setting['feature']} — {check['status']}. {check['reason']}")
            continue
        if fallback:
            checks = {name: health.assess(name, health.profile(setting), catalog) for name in (raw, fallback)}
            if route_key not in form or fallback not in health.adaptive_choices(checks).get(raw, []):
                errors.append("Choose a supported menu primary and a distinct, higher-capability fallback.")
                continue
            next_routes[env] = fallback
        else:
            next_routes.pop(env, None)
        changes[env] = raw

    if errors:
        return {"ok": False, "errors": errors}
    if changes:
        next_overrides = {**before, **changes}
        previous_env = LOCAL_ENV_FILE.read_bytes() if LOCAL_ENV_FILE.exists() else None
        save_openai_model_local_env(next_overrides)
        try:
            save_openai_model_overrides(next_overrides, next_routes)
        except OSError:
            if previous_env is None:
                LOCAL_ENV_FILE.unlink(missing_ok=True)
            else:
                _atomic_replace(LOCAL_ENV_FILE, previous_env)
            raise
        sync_openai_model_environment_from_overrides(force=True)
    return {"ok": True, "errors": []}
