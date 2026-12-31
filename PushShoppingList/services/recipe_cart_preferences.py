"""Account-scoped display preferences, independent of shopping state and its undo history."""
import json
import os
import re
import threading

from . import durable_document_runtime_service as durable
from . import storage_service as storage
from .file_lock_service import workspace_write_lock
from .recipe_url_service import normalize_recipe_url_key
from .shopping_workspace import key


_FILE = storage.scoped_package_path("recipe_cart_preferences.json")
_DOCUMENT = dict(domain="shopping", document_key="cart_preferences",
                 source_key="recipe_cart_preferences", source_ref="recipe_cart_preferences.json")
_GROUPS = ("added", "removed", "changed")
# Leave most Waitress workers free for normal requests, including the write
# that wakes a listener. Other clients can still do conditional reads.
_MAX_WAITERS = max(0, int(os.getenv("SHOPPING_APP_WAITRESS_THREADS", "8")) // 2 - 1)
_waiters = {}
_waiters_lock = threading.Lock()


def _load():
    def legacy():
        if not _FILE.exists():
            return {}
        return json.loads(_FILE.read_text(encoding="utf-8-sig"))

    if durable.durable_backend_mode() == "db_only":
        workspace_id, _, _ = durable.active_workspace_identity()
        if durable.database_document_state(workspace_id=workspace_id, **_DOCUMENT) == "absent":
            return {}
    return durable.load_json_document(legacy, **_DOCUMENT).get("recipes", {})


def _recipe(url):
    if not isinstance(url, str) or not url.strip() or len(url) > 8192:
        raise ValueError("Choose a recipe.")
    return key("cart-preferences", normalize_recipe_url_key(url))


def read(url):
    recipe = _recipe(url)
    return _load().get(recipe, {})


def _channel(recipe):
    return durable.active_workspace_identity()[0], recipe


def watch(url, previous):
    """Wake on a local commit, periodically rechecking storage across processes."""
    recipe = _recipe(url)
    channel = _channel(recipe)
    event = threading.Event()
    with _waiters_lock:
        waiting = bool(previous) and len(_waiters) < _MAX_WAITERS
        if waiting:
            _waiters[event] = channel
    try:
        # Register before reading so a commit between read and wait isn't lost.
        value = _load().get(recipe, {})
        version = key(channel, value)
        if waiting and previous.contains(version) and event.wait(timeout=2):
            value = _load().get(recipe, {})
            version = key(channel, value)
        return value, version
    finally:
        if waiting:
            with _waiters_lock:
                _waiters.pop(event, None)


def _validate(changes):
    if not isinstance(changes, dict) or not changes or set(changes) - {"expanded", "selected"}:
        raise ValueError("Choose a cart display preference.")
    expanded = changes.get("expanded", [])
    if (not isinstance(expanded, list) or len(expanded) > len(_GROUPS)
            or any(group not in _GROUPS for group in expanded) or len(set(expanded)) != len(expanded)):
        raise ValueError("Invalid ingredient groups.")
    selected = changes.get("selected", [])
    if (not isinstance(selected, list) or len(selected) > 1024
            or any(not isinstance(pair, list) or len(pair) != 2 or pair[1] not in _GROUPS
                   or not isinstance(pair[0], str) or not re.fullmatch(r"[0-9a-f]{32}", pair[0])
                   for pair in selected)
            or len(dict(selected)) != len(selected)):
        raise ValueError("Invalid ingredient selections.")


def _merge_toggles(field, saved, before, after):
    # Two devices may check different ingredients before either sees the
    # other's write. Only change entries actually toggled by this client.
    if field == "expanded":
        opened = (set(saved) - (set(before) - set(after))) | (set(after) - set(before))
        return [group for group in _GROUPS if group in opened]
    selected, old, new = dict(saved), dict(before), dict(after)
    for item in old.keys() - new.keys():
        if selected.get(item) == old[item]:
            del selected[item]
    selected.update((item, kind) for item, kind in new.items() if old.get(item) != kind)
    return [[item, kind] for item, kind in selected.items()]


def update(body):
    if not isinstance(body, dict) or set(body) - {"url", "changes", "defaults", "base"}:
        raise ValueError("Invalid cart preferences.")
    recipe = _recipe(body.get("url"))
    changes, defaults = body.get("changes", {}), body.get("defaults", {})
    base = body.get("base", {})
    for field in ("changes", "defaults", "base"):
        if field in body:
            _validate(body[field])
    if set(base) - set(changes):
        raise ValueError("Invalid cart preference baseline.")
    if not changes and not defaults:
        raise ValueError("Choose a cart display preference.")
    with workspace_write_lock("recipe-cart-preferences"):
        recipes = _load()
        previous = recipes.get(recipe, {})
        # Browser-only preferences can fill missing fields, never overwrite
        # a choice (including an explicit clear) already made on another device.
        merged = {**defaults, **previous, **changes}
        for field, before in base.items():
            if field in previous and previous[field] != before:
                merged[field] = _merge_toggles(field, previous[field], before, changes[field])
        _validate(merged)
        if merged != previous:
            recipes[recipe] = merged
            durable.save_json_document(
                {"recipes": recipes}, lambda value: durable.atomic_write_json(_FILE, value),
                db_preferred_create_if_legacy_missing=lambda: not _FILE.exists(), **_DOCUMENT)
            channel = _channel(recipe)
            with _waiters_lock:
                for event, target in _waiters.items():
                    if channel == target:
                        event.set()
        return merged
