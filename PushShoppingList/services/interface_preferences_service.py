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
# Unset allows a one-time import. False and an empty chat are deliberate selections.
ASSISTANT_VIEW = {"assistant_open": None, "assistant_chat": None}
TICKET_FILTERS = {
    f"feedback_{view}_{name}": value
    for view in ("mine", "admin")
    for name, value in {"scope": "open", "sort": "desc", "status": "", "priority": "", "category": ""}.items()
}
# None keeps the queue's initial routing choice. An empty string explicitly selects All tickets.
TICKET_FILTERS.update(feedback_admin_tab="mine", feedback_admin_agent="", feedback_admin_routing=None,
                      feedback_admin_ai_expanded=False, feedback_newest_first=True)
# Each view keeps its own filters. The first option is the default.
MANAGEMENT_CHOICES = {
    f"management_{view}_{field}": options
    for view in ("all", "admins")
    for field, options in {
        "sort": ("login", "name", "sources", "status", "created"),
        "sources": ("", "Main Admin", "Configured Admin", "Granted Admin") + (("User",) if view == "all" else ()),
        "state": ("", "active", "pending", "inactive"),
        "verified": ("", "true", "false"),
        "mfa": ("", "true", "false"),
    }.items()
}
MANAGEMENT_CHOICES.update({
    "management_events_action": ("", "Admin granted", "Admin revoked", "Testing plan changed",
                                 "Plan testing granted", "Plan testing revoked", "Account reviewed",
                                 "Verification requested", "Guest cleanup"),
    "management_devices_sort": ("active_desc", "active_asc", "first_desc", "first_asc", "account", "device", "status"),
    "management_devices_size": ("25", "10", "50", "100"),
    "management_devices_only": ("", "1"),
    "management_devices_type": ("", "registered", "guest", "unlinked"),
    "management_devices_activity": ("", "active", "inactive", "unknown"),
    "management_devices_guest": ("", "all", "active", "expired"),
})
MANAGEMENT_DATES = (
    ("management_events_from", "management_events_through"),
    ("management_support_from", "management_support_through"),
    ("management_devices_first_seen_at_from", "management_devices_first_seen_at_until"),
    ("management_devices_last_active_at_from", "management_devices_last_active_at_until"),
)
MANAGEMENT_REFS = ("management_events_actor", "management_support_actor", "management_devices_account")
MANAGEMENT_FILTERS = {key: options[0] for key, options in MANAGEMENT_CHOICES.items()}
MANAGEMENT_FILTERS.update({key: "" for pair in MANAGEMENT_DATES for key in pair})
MANAGEMENT_FILTERS.update(dict.fromkeys(MANAGEMENT_REFS, ""))
MAINTENANCE_TOOLS = ("overview", "pdf", "images", "guests", "log")
ADMIN_DEFAULTS = {**MANAGEMENT_FILTERS, "maintenance_tool": "overview"}
DEFAULTS = {"enabled": True, "bindings": BINDINGS, "language": "system",
            "date": "system", "time": "system", "numbers": "system",
            "hide_ai_inferred_recipe_badges": True, "appearance": "system", "import_progress": "background",
            **JOB_FILTERS, **TICKET_FILTERS, **ADMIN_DEFAULTS, **ASSISTANT_VIEW}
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


def valid_date_range(start, end):
    for value in (start, end):
        if not isinstance(value, str):
            return False
        try:
            if value and date.fromisoformat(value).isoformat() != value:
                return False
        except ValueError:
            return False
    return not start or not end or start <= end


def valid_job_filters(data):
    return (type(data.get("job_activity_active_only", False)) is bool
            and data.get("job_activity_items", "all") in ("all", "passed", "failed")
            and valid_date_range(data.get("job_activity_date_from", ""), data.get("job_activity_date_to", "")))


def valid_management_filters(data):
    for key, options in MANAGEMENT_CHOICES.items():
        if key in data and data[key] not in options:
            return False
    for key in MANAGEMENT_REFS:
        value = data.get(key, "")
        if not isinstance(value, str) or (value and not re.fullmatch(r"[0-9a-f]{32}", value)):
            return False
    return (not (data.get("management_devices_type") and data.get("management_devices_guest"))
            and all(valid_date_range(data.get(start, ""), data.get(end, "")) for start, end in MANAGEMENT_DATES))


def valid_ticket_filters(data):
    from PushShoppingList.services import feedback_service as tickets

    agent = data.get("feedback_admin_agent", "")
    routing = data.get("feedback_admin_routing")
    if (not isinstance(agent, str) or len(agent) > 256
            or data.get("feedback_admin_tab", "mine") not in ("mine", "admin")
            or routing not in (None, "", "human", "ai", "waiting", "ai-resolved")
            or type(data.get("feedback_admin_ai_expanded", False)) is not bool
            or type(data.get("feedback_newest_first", True)) is not bool):
        return False
    for view in ("mine", "admin"):
        prefix = f"feedback_{view}_"
        scope = data.get(prefix + "scope", "open")
        status = data.get(prefix + "status", "")
        if (scope not in ("open", "closed")
                or data.get(prefix + "sort", "desc") not in ("asc", "desc")
                or status not in ("", *tickets.FEEDBACK_STATUSES)
                or data.get(prefix + "priority", "") not in ("", *tickets.FEEDBACK_PRIORITIES)
                or data.get(prefix + "category", "") not in ("", *tickets.FEEDBACK_TYPES)):
            return False
        if status and (status in ("Resolved", "Closed")) != (scope == "closed"):
            return False
        if view == "admin" and routing and (status or (routing == "ai-resolved") != (scope == "closed")):
            return False
    return True


def valid_assistant_view(data):
    opened = data.get("assistant_open")
    chat = data.get("assistant_chat")
    # Only store a reference. The assistant resolves it within the account and active shopping profile.
    if opened is not None and type(opened) is not bool:
        return False
    return chat is None or (isinstance(chat, str) and (not chat or re.fullmatch(r"[A-Za-z0-9_-]{22}", chat) is not None))


def valid_record(data):
    # Older records can predate the display preferences and filters.
    fields = DEFAULTS.keys() | {"revision"}
    required = (fields - {"hide_ai_inferred_recipe_badges", "appearance", "import_progress"}
                - JOB_FILTERS.keys() - TICKET_FILTERS.keys() - ADMIN_DEFAULTS.keys() - ASSISTANT_VIEW.keys())
    if (not isinstance(data, dict) or not required <= data.keys() <= fields
            or not valid_assistant_view(data)
            or not valid_job_filters(data) or not valid_ticket_filters(data) or not valid_management_filters(data)
            or data.get("maintenance_tool", "overview") not in MAINTENANCE_TOOLS
            or type(data.get("hide_ai_inferred_recipe_badges", True)) is not bool
            or data.get("appearance", "system") not in ("system", "light", "dark")
            or data.get("import_progress", "background") not in ("background", "watch", "ask")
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
    if assistant_keys := changes.keys() & ASSISTANT_VIEW.keys():
        if not user:
            return {"error": "Sign in to save your assistant view."}, 403
        if any(changes[k] is None for k in assistant_keys) or not valid_assistant_view(changes):
            return {"error": "Choose a valid assistant view."}, 400
    if not valid_job_filters(updated):
        return {"error": "Check the job filters. The From date must be on or before the To date."}, 400
    if changes.keys() & ADMIN_DEFAULTS.keys():
        from PushShoppingList.services.admin_support_service import active_admin

        if not active_admin(user):
            return {"error": "Administrator access is required to save these preferences."}, 403
        if updated["maintenance_tool"] not in MAINTENANCE_TOOLS:
            return {"error": "Choose a valid System Maintenance view."}, 400
        if not valid_management_filters(updated):
            return {"error": "Check the directory filters. Each From date must be on or before its Through date."}, 400
    if changes.keys() & TICKET_FILTERS.keys():
        from PushShoppingList.services import feedback_service as tickets

        if not user or (any(key.startswith("feedback_admin_") for key in changes)
                        and not tickets.is_feedback_admin(user)):
            return {"error": "You don't have access to these ticket settings."}, 403
        agent = changes.get("feedback_admin_agent", "")
        if not valid_ticket_filters(updated) or (agent not in ("", "none") and agent not in tickets.support_agents()):
            return {"error": "Check your ticket filters and try again."}, 400
    if not valid_record(updated):
        return {"error": "Check your preferences for invalid or duplicate shortcuts."}, 400
    # Keep unused administrator preferences out of guest cookies and unrelated account records.
    stored = {k: v for k, v in updated.items() if (k not in ADMIN_DEFAULTS or v != ADMIN_DEFAULTS[k])
              and (k not in ASSISTANT_VIEW or v is not None)}
    if user is None:
        session["guest_preferences"] = stored
    else:
        user["interface_preferences"] = stored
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
