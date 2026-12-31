"""Reversible changes to a single recipe's shopping contribution."""

import json
import logging
import uuid
from copy import deepcopy
from time import time

from PushShoppingList.services import durable_document_runtime_service as documents
from PushShoppingList.services import meal_plan_shopping_service as plans
from PushShoppingList.services import recipe_ingredient_service as ingredients
from PushShoppingList.services import recipe_url_service as urls
from PushShoppingList.services import shopping_list_service as shopping
from PushShoppingList.services import storage_service
from PushShoppingList.services.item_state_service import load_item_state
from PushShoppingList.services.meal_plan_shopping_service import current_shopping_quantity_sources
from PushShoppingList.services.purchase_mapping_service import purchase_mapping_for_item
from PushShoppingList.services.recipe_extract_service import normalize_ingredient_for_shopping_list
from PushShoppingList.services.recipe_preview_service import RecipePreviewError

RECEIPT_LIMIT = 100
RECEIPT_LIFETIME = 24 * 60 * 60


def _journal():
    # Resolve on every request, never from an owner supplied by the client.
    if not (storage_service.active_user_id() or storage_service.active_guest_session_id()):
        raise RecipePreviewError("Sign in to update this shopping list.", 401)
    path = storage_service.workspace_data_root() / "shopping_preview_history.json"
    try:
        stored = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        now = time()
        return path, {key: entry for key, entry in stored.items() if entry["expires"] > now}
    except (OSError, ValueError, KeyError, AttributeError, TypeError) as error:
        raise RecipePreviewError("Could not read shopping list history. Please retry.", 503) from error


def load_shopping_state(records=None):
    return {
        "records": ingredients.load_recipe_ingredients() if records is None else records,
        "choices": shopping.load_recipe_selections()["recipes"],
        "urls": urls.read_recipe_urls(),
        "items": shopping.load_items(),
    }


def _slice(state, key):
    return {
        "record": state["records"].get(key),
        "choices": {url: value for url, value in state["choices"].items()
                    if urls.normalize_recipe_url_key(url) == key},
        "url": next((url for url in state["urls"] if urls.normalize_recipe_url_key(url) == key), None),
    }


def _save_quantities(changes):
    """Apply only the affected decisions, including removals during undo/rollback."""
    document = plans.load_shopping_plans()
    current = document.setdefault("quantity_decisions", {}).setdefault("current", {})
    for item, decision in changes.items():
        if decision is None:
            current.pop(item, None)
        else:
            current[item] = decision
    plans._save(document)


def _save_cart_plan(current):
    """Replace only the current list, preserving other saved lists and preferences."""
    document = plans.load_shopping_plans()
    lists = document["lists"]
    for i, record in enumerate(lists):
        if record["id"] == "current":
            if current is None:
                lists.pop(i)
            else:
                lists[i] = current
            break
    else:
        if current is not None:
            lists.append(current)
    plans._save(document)


def _save(before, after, path, journal):
    # The existing stores have different backends. Compensate completed writes
    # under the same lock if a later write (including the receipt) fails.
    stores = [
        ("records", ingredients.save_recipe_ingredients),
        ("choices", lambda value: shopping.save_recipe_selections({"recipes": value})),
        ("urls", urls.write_recipe_urls),
        ("items", lambda value: shopping.save_items(value, preserve_plan_contributions=True)),
    ]
    if "cart_plan" in after:
        stores.append(("cart_plan", _save_cart_plan))
    if "quantity_decisions" in after:
        stores.append(("quantity_decisions", _save_quantities))
    written = []
    try:
        for name, write in stores:
            if before[name] != after[name]:
                written.append((write, before[name]))
                write(after[name])
        documents.atomic_write_json(path, journal)
    except Exception as error:
        incomplete = False
        for write, original in reversed(written):
            try:
                write(original)
            except Exception:
                incomplete = True
                logging.exception("Failed to restore shopping data during rollback")
        if incomplete:
            raise RecipePreviewError("Could not restore every item. Refresh and check your shopping list.", 503) from error
        raise RecipePreviewError("Could not update the shopping list. Please retry.", 503) from error


def _item_keys(names):
    return {ingredients.ingredient_key(normalize_ingredient_for_shopping_list(name)) for name in names}


def _dependencies(records, key, items, *, document=None):
    # Never delete lines another recipe, meal plan or manual quantity still needs.
    from .shopping_totals import identity
    current = next((r for r in (document or {}).get("lists", []) if r["id"] == "current"), {})
    excluded = {(edit["recipe"], identity(edit["member"])) for edit in current.get("shopping_source_edits", {}).values()
                if edit.get("recipe") and edit.get("removed")}
    needed = _item_keys(name for other, record in records.items() if other != key and record.get("shopping_active", True)
                        for name in record.get("ingredients", []) if not excluded or (other, identity(name)) not in excluded)
    state = load_item_state()
    plans = current_shopping_quantity_sources(items, document=document)
    for item in items:
        mapping = purchase_mapping_for_item(item, state)
        keys = (mapping["item_key"], mapping["purchase_group_key"])
        if any(k in plans or state.get(k, {}).get("manual_qty") for k in keys):
            needed.add(ingredients.ingredient_key(item))
    return needed


def _count(items):
    return sum(not ingredients.is_section_header(item) for item in items)


def add_with_history(url, record, options, before):
    """Caller holds SHOPPING_LIST_LOCK and url_file_lock."""
    path, journal = _journal()
    key = urls.normalize_recipe_url_key(url)
    previous = _slice(before, key)
    after = deepcopy(before)
    after["records"][key] = record
    for old in previous["choices"]:
        del after["choices"][old]
    after["choices"][url] = options
    if not previous["url"]:
        after["urls"].append(url)

    needed = _dependencies(before["records"], key, before["items"])
    needed.update(_item_keys(record["ingredients"]))
    prior = previous["record"] or {}
    old = _item_keys(prior.get("ingredients", [])) if prior.get("shopping_active", True) else set()
    obsolete = old - needed
    removed = [[i, name] for i, name in enumerate(before["items"])
               if ingredients.ingredient_key(name) in obsolete and not ingredients.is_section_header(name)]
    removed_indexes = {i for i, _ in removed}
    after["items"] = [item for i, item in enumerate(before["items"]) if i not in removed_indexes]
    added = []
    existing = {ingredients.ingredient_key(item) for item in after["items"]}
    for item in record["ingredients"]:
        name = normalize_ingredient_for_shopping_list(item)
        if name and ingredients.ingredient_key(name) not in existing:
            existing.add(ingredients.ingredient_key(name))
            added.append([len(after["items"]), name])
            after["items"].append(name)

    # Saving the index normally normalizes fractions. Compare the same shape on replay.
    ingredients.normalize_recipe_fraction_fields(record)
    result = {"added": [name for _, name in added], "list_count": _count(after["items"])}
    if before == after:
        return result
    operation = uuid.uuid4().hex
    journal[operation] = {
        "key": key, "expires": time() + RECEIPT_LIFETIME, "applied": True,
        "before": previous, "after": _slice(after, key),
        "added": added, "removed": removed, "url_index": len(before["urls"]),
    }
    _save(before, after, path, dict(list(journal.items())[-RECEIPT_LIMIT:]))
    return {**result, "operation_id": operation}


def reverse_shopping_action(payload):
    from PushShoppingList.services.recipe_edit_service import load_recipe_output

    operation = payload.get("operation_id")
    direction = payload.get("direction")
    if direction not in ("undo", "redo") or not isinstance(operation, str):
        raise RecipePreviewError("Invalid shopping list action.")
    undo = direction == "undo"
    conflict = "This shopping list changed elsewhere. Review it before retrying."
    with shopping.SHOPPING_LIST_LOCK, urls.url_file_lock:
        path, journal = _journal()
        entry = journal.get(operation)
        if not entry:
            raise RecipePreviewError("This shopping list action is unavailable or has expired.", 404)
        if entry.get("batch"):
            from .recipe_library_cart import reverse_batch
            with plans.SHOPPING_PLAN_LOCK:
                return reverse_batch(path, journal, entry, undo)
        key = entry["key"]
        url = entry["after"]["record"]["url"]
        if not load_recipe_output(url):
            raise RecipePreviewError("This recipe is no longer available.", 404)
        current = load_shopping_state()
        source, target = (entry["after"], entry["before"]) if undo else (entry["before"], entry["after"])
        if entry["applied"] != undo:
            # A response may have been lost after commit. Repeating a direction is safe.
            if _slice(current, key) != target:
                raise RecipePreviewError(conflict, 409)
            return {"ok": True, "list_count": _count(current["items"])}
        if _slice(current, key) != source:
            raise RecipePreviewError(conflict, 409)

        after = deepcopy(current)
        if target["record"] is None:
            after["records"].pop(key, None)
        else:
            after["records"][key] = target["record"]
        for old in source["choices"]:
            del after["choices"][old]
        after["choices"].update(target["choices"])
        if source["url"] != target["url"]:
            if source["url"]:
                after["urls"].remove(source["url"])
            if target["url"]:
                after["urls"].insert(entry["url_index"], target["url"])

        remove, insert = ("added", "removed") if undo else ("removed", "added")
        needed = _dependencies(current["records"], key, current["items"])
        items = after["items"]
        for pair in list(entry[remove]):
            _, name = pair
            item_key = ingredients.ingredient_key(name)
            if [item for item in items if ingredients.ingredient_key(item) == item_key] != [name]:
                raise RecipePreviewError(conflict, 409)
            if item_key in needed:
                # Relinquish this line permanently to the new contributor.
                entry[remove].remove(pair)
            else:
                items.remove(name)
        for index, name in entry[insert]:
            if any(ingredients.ingredient_key(item) == ingredients.ingredient_key(name) for item in items):
                raise RecipePreviewError(conflict, 409)
            items.insert(index, name)
        entry["applied"] = not undo
        _save(current, after, path, journal)
        return {"ok": True, "list_count": _count(items)}
