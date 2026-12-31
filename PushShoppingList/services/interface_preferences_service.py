"""Interface preferences belong to the current account or temporary guest session."""
import re
import secrets
from datetime import date

from flask import g, session

from PushShoppingList.services import user_account_service as accounts
from PushShoppingList.services.account_runtime_storage_service import AccountRuntimeConflictError

# Only publish languages with complete interface resources.
LANGUAGES = {"en-US": "English (United States)"}
DATE_FORMATS = ("system", "MM/DD/YYYY", "DD/MM/YYYY", "YYYY-MM-DD")
TIME_FORMATS = ("system", "12", "24")
# Commands reference existing shell links. Keep their destinations out of user data.
COMMANDS = {
    "General": {
        "search": ("Search AI Pantry", "Mod+K"),
        "shortcuts": ("Open keyboard shortcuts", "Shift+?"),
    },
    "Navigation": {
        "home": ("Home", "", "appPageHeader"),
        "recipes": ("Recipes", "", "recipesPage"),
        "menus": ("Menus", "", "menusPage"),
        "cookbooks": ("Cookbooks", "", "cookbooksCard"),
        "lists": ("Shopping Lists", "", "shoppingViewsSection"),
        "pantry": ("Pantry", "", "aiPantrySection"),
        "planner": ("Meal Planner", "", "mealPlannerPage"),
        "settings": ("Settings", "", "settingsWorkspaceSection"),
    },
    "Actions": {
        "import": ("Import a recipe", "", "importPage"),
        "newRecipe": ("Create a recipe", ""),
        "addItem": ("Add a pantry item", ""),
    },
}
BINDINGS = {key: spec[1] for group in COMMANDS.values() for key, spec in group.items()}
JOB_FILTERS = {"job_activity_active_only": False, "job_activity_items": "all",
               "job_activity_date_from": "", "job_activity_date_to": ""}
DEFAULTS = {"enabled": True, "bindings": BINDINGS, "language": "system",
            "date": "system", "time": "system", "numbers": "system",
            "hide_ai_inferred_recipe_badges": True, "appearance": "system", **JOB_FILTERS}
# Mod is Ctrl on Windows/Linux and Command on macOS. Avoid browser, editing,
# and system shortcuts, including switching tabs and closing a window.
RESERVED = {
    "Mod": "0123456789ABCDFGHJLNOPQRSTUVWXZY",
    "Mod+Shift": "ABCDGHIJMNOPQRTVWZ",
    "Alt": "DFE",
    "Alt+Shift": "",
    "Mod+Alt": "ILQ",
    "Mod+Alt+Shift": "",
}


def valid_binding(value):
    if not isinstance(value, str):
        return False
    if value in ("", "Shift+?"):
        return True
    modifiers, _, key = value.rpartition("+")
    return (modifiers in RESERVED and re.fullmatch(r"[A-Z0-9]", key) is not None
            and key not in RESERVED[modifiers])


def valid_job_filters(data):
    start = data.get("job_activity_date_from", "")
    end = data.get("job_activity_date_to", "")
    for value in (start, end):
        if not isinstance(value, str):
            return False
        try:
            if value and date.fromisoformat(value).isoformat() != value:
                return False
        except ValueError:
            return False
    return (type(data.get("job_activity_active_only", False)) is bool
            and data.get("job_activity_items", "all") in ("all", "passed", "failed")
            and (not start or not end or start <= end))


def valid_record(data):
    # Older records can predate the display preferences and job filters.
    fields = DEFAULTS.keys() | {"revision"}
    required = fields - {"hide_ai_inferred_recipe_badges", "appearance"} - JOB_FILTERS.keys()
    if (not isinstance(data, dict) or not required <= data.keys() <= fields
            or not valid_job_filters(data)
            or type(data.get("hide_ai_inferred_recipe_badges", True)) is not bool
            or data.get("appearance", "system") not in ("system", "light", "dark")
            or type(data["revision"]) is not int or data["revision"] < 1
            or type(data["enabled"]) is not bool or data["date"] not in DATE_FORMATS
            or data["time"] not in TIME_FORMATS
            or data["language"] not in ("system", *LANGUAGES)
            or data["numbers"] not in ("system", "language")):
        return False
    bindings = data["bindings"]
    if (not isinstance(bindings, dict) or set(bindings) - BINDINGS.keys()
            or not all(map(valid_binding, bindings.values()))):
        return False
    used = [key for key in {**BINDINGS, **bindings}.values() if key]
    return len(used) == len(set(used))


def _owner():
    if getattr(g, "authenticated_user_id", ""):
        return "account:" + g.authenticated_user_id
    if getattr(g, "authenticated_guest_session_id", ""):
        return "guest:" + g.authenticated_guest_session_id
    return ""


def _read(stored):
    if not g.authenticated_user_id:
        stored = session.get("guest_preferences") if session.get("preferences_owner") == _owner() else None
    if not valid_record(stored):
        return {**DEFAULTS, "revision": 0}
    return {**DEFAULTS, **stored, "bindings": {**BINDINGS, **stored["bindings"]}}


def bootstrap():
    owner = _owner()
    if not owner:
        return None
    if session.get("preferences_owner") != owner or not session.get("preferences_csrf"):
        session.pop("guest_preferences", None)
        session["preferences_owner"] = owner
        session["preferences_csrf"] = secrets.token_urlsafe(32)
    stored = g.interface_preferences if isinstance(g.interface_preferences, dict) else {}
    return {
        "csrf": session["preferences_csrf"], "guest": not bool(g.authenticated_user_id),
        "preferences": _read(g.interface_preferences),
        "languages": list(LANGUAGES),
        "import_local_badges": bool(g.authenticated_user_id) and "hide_ai_inferred_recipe_badges" not in stored,
        "import_local_appearance": bool(g.authenticated_user_id) and "appearance" not in stored,
        "commands": [(group, list(actions.items())) for group, actions in COMMANDS.items()],
        "defaults": DEFAULTS, "reserved": RESERVED,
    }


def _update(user, patch):
    current = _read((user or {}).get("interface_preferences"))
    changes = patch["changes"]
    if patch["revision"] != current["revision"]:
        return {"error": "Preferences changed in another window. Reload before saving."}, 409
    updated = {**current, **changes, "revision": current["revision"] + 1}
    if not valid_job_filters(updated):
        return {"error": "Check the job filters. The From date must be on or before the To date."}, 400
    if not valid_record(updated):
        return {"error": "Check your preferences for invalid or duplicate shortcuts."}, 400
    if user is None:
        session["guest_preferences"] = updated
    else:
        user["interface_preferences"] = updated
        user["updated_at"] = accounts.now_iso()
    return {"preferences": updated}, 200


def save(patch, token):
    if (not _owner() or session.get("preferences_owner") != _owner() or not token
            or not secrets.compare_digest(token.encode(), session.get("preferences_csrf", "").encode())):
        return {"error": "Your session changed. Reload before saving."}, 403
    if (not isinstance(patch, dict) or set(patch) != {"revision", "changes"}
            or type(patch["revision"]) is not int or not isinstance(patch["changes"], dict)
            or not patch["changes"] or set(patch["changes"]) - DEFAULTS.keys()):
        return {"error": "Invalid preferences."}, 400
    if not g.authenticated_user_id:
        return _update(None, patch)
    try:
        with accounts._users_registry_write_lock():
            payload = accounts.load_users()
            user = accounts.find_user_by_id_in_payload(payload, g.authenticated_user_id)
            if not accounts.account_can_sign_in(user):
                return {"error": "Sign in again to save preferences."}, 401
            result, status = _update(user, patch)
            if status == 200:
                accounts.save_users(payload)
            return result, status
    except (accounts.AccountRegistryConflictError, AccountRuntimeConflictError):
        return {"error": "Account changed. Reload before saving."}, 409
