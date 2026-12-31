"""Account-scoped dialog preferences and temporary drafts, separate from the shopping list."""
import json
import logging
import os
import re
import threading
from time import time
from uuid import uuid4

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
    return durable.load_json_document(legacy, **_DOCUMENT)


def _save(document, recipe):
    now = time()
    for section in ("drafts", "cursors", "scrolls"):
        if section in document:
            document[section] = {k: v for k, v in document[section].items() if v["expires"] > now}
    durable.save_json_document(
        document, lambda value: durable.atomic_write_json(_FILE, value),
        db_preferred_create_if_legacy_missing=lambda: not _FILE.exists(), **_DOCUMENT)
    channel = _channel(recipe)
    with _waiters_lock:
        for event, target in _waiters.items():
            if channel == target:
                event.set()


def _recipe(url):
    if not isinstance(url, str) or not url.strip() or len(url) > 8192:
        raise ValueError("Choose a recipe.")
    return key("cart-preferences", normalize_recipe_url_key(url))


def preview_id(urls):
    # Identify the selected recipes, not their order, servings, or current
    # actions. A skipped recipe still belongs to the open preview.
    members = sorted({_recipe(url) for url in urls})
    if len(members) < 2 or len(members) != len(urls):
        raise ValueError("Choose distinct recipes for a combined preview.")
    return key("combined-recipes", members)


def _scope(url, preview_id):
    if preview_id is None:
        return _recipe(url)
    if url is not None or not _identifier(preview_id):
        raise ValueError("Choose one recipe or combined preview.")
    # Never accept a client-supplied identifier as a single-recipe storage key.
    return key("cart-preview-preferences", preview_id)


def read(url=None, *, preview_id=None):
    recipe = _scope(url, preview_id)
    return _load().get("recipes", {}).get(recipe, {})


def _draft(document, recipe):
    draft = document.get("drafts", {}).get(recipe)
    if draft and draft["expires"] > time():
        return draft
    return None


def _position(document, recipe, section, draft=None):
    value = document.get(section, {}).get(recipe)
    if value and value["expires"] > time() and value.get("draft_id") == (draft or {}).get("id"):
        return value
    return None


def _editor_state(document, recipe):
    draft = _draft(document, recipe)
    return dict(draft=draft, cursor=_position(document, recipe, "cursors", draft),
                scroll=_position(document, recipe, "scrolls", draft))


def _display_state(document, recipe, preview_id):
    state = dict(reset_preferences=document.get("recipes", {}).get(recipe, {}))
    if preview_id is not None:
        scroll = _position(document, recipe, "scrolls")
        if scroll:
            state["scroll"] = scroll
    return state


def read_dialog(url=None, *, preview_id=None):
    recipe = _scope(url, preview_id)
    document = _load()
    state = _display_state(document, recipe, preview_id)
    if preview_id is None:
        state.update(_editor_state(document, recipe))
    return state


def _channel(recipe):
    return durable.active_workspace_identity()[0], recipe


def notify_cart_change():
    """Wake open recipes for this shopper, including recipes with shared totals."""
    workspace = durable.active_workspace_identity()[0]
    with _waiters_lock:
        for event, (owner, _) in _waiters.items():
            if owner == workspace:
                event.set()


def watch(url, previous, *, cart_revision=None, preview_id=None):
    """Wake on a local commit, periodically rechecking storage across processes."""
    recipe = _scope(url, preview_id)
    if preview_id is not None and cart_revision:
        raise ValueError("Combined previews do not share draft cart changes.")
    channel = _channel(recipe)

    def snapshot():
        document = _load()
        state = _display_state(document, recipe, preview_id)
        if cart_revision:
            state["cart_revision"] = cart_revision()
            state.update(_editor_state(document, recipe))
        return state, key(channel, state)

    event = threading.Event()
    with _waiters_lock:
        waiting = bool(previous) and len(_waiters) < _MAX_WAITERS
        if waiting:
            _waiters[event] = channel
    try:
        # Register before reading so a commit between read and wait isn't lost.
        value, version = snapshot()
        if waiting and previous.contains(version) and event.wait(timeout=2):
            value, version = snapshot()
        return value, version
    finally:
        if waiting:
            with _waiters_lock:
                _waiters.pop(event, None)


def _validate(changes):
    if not isinstance(changes, dict) or not changes or set(changes) - {"expanded", "selected", "open_rows"}:
        raise ValueError("Choose a cart display preference.")
    expanded = changes.get("expanded", [])
    if (not isinstance(expanded, list) or len(expanded) > len(_GROUPS)
            or any(group not in _GROUPS for group in expanded) or len(set(expanded)) != len(expanded)):
        raise ValueError("Invalid ingredient groups.")
    rows = changes.get("open_rows", [])
    if (not isinstance(rows, list) or len(rows) > 1024 or not all(_identifier(row) for row in rows)
            or len(set(rows)) != len(rows)):
        raise ValueError("Invalid expanded ingredients.")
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
    if field in ("expanded", "open_rows"):
        opened = (set(saved) - (set(before) - set(after))) | (set(after) - set(before))
        if field == "open_rows":
            return sorted(opened)
        return [group for group in _GROUPS if group in opened]
    selected, old, new = dict(saved), dict(before), dict(after)
    for item in old.keys() - new.keys():
        if selected.get(item) == old[item]:
            del selected[item]
    selected.update((item, kind) for item, kind in new.items() if old.get(item) != kind)
    return [[item, kind] for item, kind in selected.items()]


def update(body):
    if (not isinstance(body, dict) or set(body) - {"url", "preview_id", "changes", "defaults", "base", "scroll"}
            or ("url" in body) == ("preview_id" in body)):
        raise ValueError("Invalid cart preferences.")
    preview_id = body.get("preview_id")
    recipe = _scope(body.get("url"), preview_id)
    if "scroll" in body:
        if preview_id is None or body["scroll"] is None:
            raise ValueError("Choose a combined preview and scroll position.")
        _validate_scroll(body["scroll"], preview=True)
    changes, defaults = body.get("changes", {}), body.get("defaults", {})
    base = body.get("base", {})
    for field in ("changes", "defaults", "base"):
        if field in body:
            _validate(body[field])
            if "preview_id" in body and (field == "defaults" or set(body[field]) != {"open_rows"}):
                raise ValueError("Combined previews only share expanded ingredients and scroll position.")
    if set(base) - set(changes):
        raise ValueError("Invalid cart preference baseline.")
    if not changes and not defaults and "scroll" not in body:
        raise ValueError("Choose a cart display preference.")
    with workspace_write_lock("recipe-cart-preferences"):
        document = _load()
        recipes = document.setdefault("recipes", {})
        previous = recipes.get(recipe, {})
        # Browser-only preferences can fill missing fields, never overwrite
        # a choice (including an explicit clear) already made on another device.
        merged = {**defaults, **previous, **changes}
        for field, before in base.items():
            if field in previous and previous[field] != before:
                merged[field] = _merge_toggles(field, previous[field], before, changes[field])
        if merged != previous:
            _validate(merged)
            recipes[recipe] = merged
            # A remembered caret must not reopen a deliberately folded row.
            cursor = document.get("cursors", {}).get(recipe)
            if "open_rows" in changes and cursor and cursor["field"] == "total":
                closed = set(previous.get("open_rows", [])) - set(merged["open_rows"])
                if cursor["item"] in closed:
                    del document["cursors"][recipe]
        scrolled = "scroll" in body and _store_position(
            document, recipe, "scroll", body, None, False, int(time()) + 86400)
        if merged != previous or scrolled:
            _save(document, recipe)
        return _display_state(document, recipe, preview_id)


def _identifier(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[0-9a-f]{32}", value))


def _amount(value):
    return type(value) in (int, float) and 0 < value <= 1000


def _text(value, limit=60):
    return isinstance(value, str) and len(value) <= limit


def _total(edit):
    return (isinstance(edit, dict) and set(edit) == {"id", "version", "entry"}
            and _identifier(edit["id"]) and _identifier(edit["version"]) and _text(edit["entry"]))


def _valid_edit(edit):
    if not isinstance(edit, dict):
        return False
    operation = edit.get("operation")
    if operation == "reset":
        return set(edit) == {"operation"}
    if operation == "reset_ingredient":
        return set(edit) == {"operation", "change"} and _identifier(edit["change"])
    if operation == "add":
        return (not set(edit) - {"operation", "name", "value", "scale"}
                and _text(edit.get("name"), 140) and _text(edit.get("value"))
                and ("scale" not in edit or _amount(edit["scale"])))
    if operation == "remove":
        return (not set(edit) - {"operation", "id", "version", "name", "previous"}
                and _identifier(edit.get("id")) and _identifier(edit.get("version"))
                and _text(edit.get("name"), 512)
                and (edit.get("previous") is None or _total(edit["previous"])))
    return _total(edit)


def _validate_draft(state):
    # Store only editable values. Review tokens, totals and row HTML are never
    # transferred between sessions. Each recipient requests its own preview.
    if (not isinstance(state, dict) or set(state) != {"action", "quantity", "edits", "field"}
            or state["action"] not in ("skip", "adjust", "another", "add", "remove")
            or not _amount(state["quantity"]) or not isinstance(state["edits"], list)
            or len(state["edits"]) > 512 or not all(_valid_edit(edit) for edit in state["edits"])
            or len(json.dumps(state)) > 60000):
        raise ValueError("Invalid cart draft.")
    field = state["field"]
    if field is None:
        return
    if not isinstance(field, dict) or not _text(field.get("value")):
        raise ValueError("Invalid draft field.")
    if field.get("kind") == "add" and set(field) == {"kind", "name", "value"} and _text(field["name"], 140):
        return
    if (field.get("kind") == "servings" and set(field) == {"kind", "value"}
            and re.fullmatch(r"(?:[0-9]+[.,]?[0-9]*|[.,][0-9]+)", field["value"])):
        return
    if (field.get("kind") == "total" and set(field) == {"kind", "name", "value", "id"}
            and _identifier(field["id"]) and _text(field["name"], 512)):
        return
    raise ValueError("Invalid draft field.")


def _validate_cursor(cursor):
    if cursor is None:
        return
    if not isinstance(cursor, dict):
        raise ValueError("Invalid cursor.")
    fields = {"field", "start", "end", "direction"}
    if cursor.get("field") == "total":
        fields.add("item")
        if not _identifier(cursor.get("item")):
            raise ValueError("Invalid quantity row.")
    if (set(cursor) != fields or cursor["field"] not in ("ingredient", "amount", "total", "servings")
            or cursor["direction"] not in ("none", "forward", "backward")
            or type(cursor["start"]) is not int or type(cursor["end"]) is not int
            or not 0 <= cursor["start"] <= cursor["end"] <= (140 if cursor["field"] == "ingredient" else 60)):
        raise ValueError("Invalid cursor.")


def _validate_scroll(scroll, *, preview=False):
    if scroll is None:
        return
    if (not isinstance(scroll, dict) or set(scroll) not in ({"top", "max"}, {"top", "max", "anchor", "offset"})
            or type(scroll["top"]) is not int or type(scroll["max"]) is not int
            or not 0 <= scroll["top"] <= scroll["max"] <= 33_554_432 or not scroll["max"]):
        raise ValueError("Invalid dialog scroll position.")
    if "anchor" in scroll:
        anchors = (r"line:[0-9a-f]{32}|recipe:[0-9]{1,6}|check|buy|covered|overview" if preview else
                   r"(?:line|option):[0-9a-f]{32}|check|buy|covered|added|removed|changed|overview|form")
        if (type(scroll["offset"]) is not int or not 0 <= scroll["offset"] <= scroll["top"]
                or not isinstance(scroll["anchor"], str)
                or not re.fullmatch(anchors, scroll["anchor"])):
            raise ValueError("Invalid dialog scroll anchor.")


def _store_position(document, recipe, field, body, draft, changed, expires):
    # Each movement has an independent version. Scrolling must not refocus an
    # input or invalidate the draft ID used to validate a save.
    positions = document.setdefault(field + "s", {})
    previous = positions.get(recipe)
    if body.get(field) is None:
        if changed or field in body:
            return positions.pop(recipe, None) is not None
        return False
    position = dict(body[field])
    if "basis" in body:
        position.update(basis=body["basis"], draft_id=(draft or {}).get("id"))
    if previous and previous["expires"] > time() and all(previous.get(k) == v for k, v in position.items()):
        return False
    position.update(id=uuid4().hex, expires=(draft or {}).get("expires", expires))
    positions[recipe] = position
    return True


def update_draft(body):
    from .recipe_library_cart import cart_revision

    updates = {"state", "cursor", "scroll"}
    if (not isinstance(body, dict) or set(body) - updates != {"url", "basis", "cart_revision", "previous"}
            or updates.isdisjoint(body)
            or not _identifier(body["basis"]) or not _identifier(body["cart_revision"])
            or (body["previous"] is not None and not _identifier(body["previous"]))):
        raise ValueError("Invalid draft request.")
    recipe = _recipe(body["url"])
    state = body.get("state")
    _validate_cursor(body.get("cursor"))
    _validate_scroll(body.get("scroll"))
    if state is not None:
        _validate_draft(state)
    with workspace_write_lock("recipe-cart-preferences"):
        document = _load()
        drafts = document.setdefault("drafts", {})
        prior = _draft(document, recipe)
        if prior and prior["basis"] != body["basis"]:
            prior = None
        # Delayed edits must never overwrite another device's newer draft.
        if any(body.get(k) is not None for k in updates) and body["cart_revision"] != cart_revision():
            return dict(outdated=True)
        changed = "state" in body and (prior or {}).get("state") != state
        if (prior or {}).get("id") != body["previous"]:
            # A late position may be discarded silently. Only a competing
            # change to the draft needs the user's conflict resolution UI.
            if changed:
                return dict(conflict=True, **_editor_state(document, recipe))
            return dict(draft=prior)
        expires = int(time()) + 86400
        draft = prior
        if changed:
            if state is None:
                drafts.pop(recipe, None)
                draft = None
            else:
                draft = dict(id=uuid4().hex, basis=body["basis"], state=state, expires=expires)
                drafts[recipe] = draft
        cursor_changed = _store_position(document, recipe, "cursor", body, draft, changed, expires)
        scroll_changed = _store_position(document, recipe, "scroll", body, draft, changed, expires)
        if changed or cursor_changed or scroll_changed:
            _save(document, recipe)
        return dict(draft=draft, cursor=document["cursors"].get(recipe), scroll=document["scrolls"].get(recipe))


def apply_draft(body):
    """Check for a last-moment edit before applying the normal reviewed cart."""
    from . import recipe_library_cart
    from .recipe_preview_service import RecipePreviewError

    rows = body.get("recipes")
    if (not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict)
            or not _identifier(body["draft_id"])):
        raise RecipePreviewError("Invalid shared draft.")
    try:
        recipe = _recipe(rows[0].get("url"))
    except ValueError as exc:
        raise RecipePreviewError(str(exc)) from exc
    with workspace_write_lock("recipe-cart-preferences"):
        document = _load()
        draft = _draft(document, recipe)
        if not draft or draft["id"] != body["draft_id"]:
            raise RecipePreviewError("The draft changed on another device. Review the latest changes.", 409)
        result = recipe_library_cart.review(body, commit=True)
        del document["drafts"][recipe]
        document.get("cursors", {}).pop(recipe, None)
        document.get("scrolls", {}).pop(recipe, None)
        try:
            _save(document, recipe)
        except (OSError, RuntimeError, ValueError):
            # The shopping transaction already succeeded. The old draft no
            # longer matches the saved cart and must not trigger a second save.
            logging.exception("Could not clear the applied recipe draft")
        return result
