"""Preview and apply a cookbook's restaurant to the recipes in that cookbook."""

from hashlib import sha256
from html import unescape
import json
from pathlib import Path

from . import cookbook_service as books, menu_store_service as menus, recipe_edit_service as edit
from .file_lock_service import workspace_write_lock
from .menu_library_service import cookbook_restaurant_source, restaurant_details


class AssignmentError(ValueError):
    pass


def _outputs(rows):
    """Resolve the same dish identities as the editor, without normalizing stored ingredients."""
    folder = Path(edit.OUTPUT_FOLDER)
    files = edit.durable_runtime.durable_backend_mode() in {"json", "shadow"}
    legacy = None
    for row in rows:
        url = row["url"]
        key = books.recipe_key(url)
        path = edit.recipe_output_json_path(url, output_folder=folder)
        if not files:
            yield row, path, edit.load_recipe_output_metadata(url)
            continue
        if path.is_symlink():
            raise AssignmentError("A recipe file could not be verified.")
        if path.is_file():
            try:
                raw = json.loads(path.read_bytes())
            except ValueError as exc:
                raise AssignmentError("A recipe file could not be read. No changes were made.") from exc
            if not isinstance(raw, dict):
                raise AssignmentError("A recipe file has an invalid format.")
            if edit.recipe_output_identity_key(raw, fallback_url=url) == key:
                yield row, path, raw
                continue

        # Older imports can have a nonstandard filename or several dishes sharing a menu URL.
        if legacy is None:
            legacy = {}
            for record in edit.editable_restaurant_usage_recipe_records(distinct=False, links_only=True):
                identity = edit.recipe_output_identity_key(record["data"])
                legacy.setdefault(identity, []).append(record)
        matches = legacy.get(key, [])
        if len(matches) > 1 or (matches and matches[0]["path"].is_symlink()):
            raise AssignmentError("A recipe has conflicting saved copies. Review its source before applying.")
        if matches:
            yield row, matches[0]["path"], matches[0]["data"]
        else:
            # A menu stub may exist only in the cookbook. Never invent a recipe output for it.
            yield row, None, None


def _save_changes(catalog, changes):
    written = []
    try:
        for path, url, original, updated in changes:
            edit.save_recipe_output_to_path(path, updated, url=url, identity_only=True)
            written.append((path, url, original))
        return books.save_cookbooks(catalog)
    except Exception as exc:
        failed = 0
        for path, url, original in reversed(written):
            try:
                edit.save_recipe_output_to_path(path, original, url=url, identity_only=True)
            except Exception:
                failed += 1
        if failed:
            raise AssignmentError("Some recipes could not be restored. Check their restaurant links.") from exc
        raise AssignmentError("Couldn’t save the restaurant links. No changes were kept.") from exc


def _recipe_change(raw, restaurant_id, store):
    """Keep independent dish links, but don't let the editor modify another restaurant's menu."""
    if raw is None:
        return None, set()
    metadata = edit.recipe_menu_source_metadata(raw)
    links = edit.linked_recipe_menu_records(dict(raw, explicit_restaurant_association=True), payload=store)
    foreign = {links[key].get("restaurant_id") for key in ("menu", "item", "section")} - {None, "", restaurant_id}
    nested = isinstance(raw.get("source_metadata"), dict)
    if (not foreign and raw.get("restaurant_id") == restaurant_id
            and (not nested or metadata.get("restaurant_id") == restaurant_id)):
        return None, foreign
    updated = dict(raw, restaurant_id=restaurant_id, explicit_restaurant_association=True)
    if nested:
        updated["source_metadata"] = dict(metadata, restaurant_id=restaurant_id)
    if foreign:
        item = links["item"]
        for key in ("menu_order_url", "menu_price", "menu_description", "menu_section"):
            if item.get(key) and not edit.recipe_menu_relation_value(raw, key):
                updated[key] = item[key]
        for record in (updated, edit.recipe_menu_source_metadata(updated)):
            for key in ("menu_id", "menu_item_id", "menu_section_id"):
                record.pop(key, None)
    return updated, foreign


def save_linked_additions(catalog, restaurant_id, rows):
    """Apply a saved cookbook link only to new members, using the bulk action's write and rollback path."""
    # Cookbook mutations already hold COOKBOOKS_LOCK. Read the menu snapshot without
    # taking MENU_STORE_LOCK here, since a directory merge acquires those in reverse.
    store = menus.load_menu_store()
    source = menus.restaurant_for(store, restaurant_id)
    if not source or source.get("archived_at") or source.get("merged_into"):
        return books.save_cookbooks(catalog)
    with edit._RECIPE_OUTPUT_WRITE_LOCK:
        changes = []
        for row, path, raw in _outputs(rows):
            row["restaurant_id"] = restaurant_id
            updated, _ = _recipe_change(raw, restaurant_id, store)
            if updated is not None:
                changes.append((path, row["url"], raw, updated))
        return _save_changes(catalog, changes)


def restaurant_assignment(cookbook_id, restaurant_id, *, revision=None, selected=None):
    """Recompute the preview under the write locks before accepting a confirmation."""
    pending = set(selected) if selected is not None else None
    if pending is not None and (not revision or not pending or len(pending) != len(selected)):
        raise AssignmentError("Review the selected recipes before applying.")
    with workspace_write_lock("recipe-editor"), workspace_write_lock("restaurant-sources"), \
            menus.MENU_STORE_LOCK, books.COOKBOOKS_LOCK, edit._RECIPE_OUTPUT_WRITE_LOCK:
        catalog = books.load_cookbooks()
        book = books.find_cookbook(catalog, cookbook_id)
        if not book:
            raise LookupError("Cookbook not found.")
        store = menus.load_menu_store()
        source = cookbook_restaurant_source(book, store)
        if not restaurant_id or source.get("id") != restaurant_id or source.get("merged_into"):
            raise AssignmentError("Check the cookbook’s restaurant link and try again.")
        others = {books.recipe_key(row["url"]) for other in catalog["cookbooks"] if other is not book
                  for row in other["recipes"]}
        summary = dict(total=len(book["recipes"]), assign=0, replace=0, sync=0, unchanged=0,
                       shared=0, entriesOnly=0)
        unlinked = []
        restaurant_names = {r["id"]: r.get("restaurant_name") for r in store.get("restaurants", []) if r.get("id")}
        menu_index = None
        changes = []
        snapshot = [book["id"], book.get("restaurant_id"), source]
        for row, path, raw in _outputs(book["recipes"]):
            url = row["url"]
            metadata = edit.recipe_menu_source_metadata(raw)
            ids = (row.get("restaurant_id"), (raw or {}).get("restaurant_id"), metadata.get("restaurant_id"))
            updated, foreign = _recipe_change(raw, restaurant_id, store)
            existing = {rid for rid in ids if rid} | foreign
            shared = updated is not None and books.recipe_key(url) in others
            saved = raw or {}
            name = saved.get("recipe_title") or row["name"]
            # Match the menu cards without writing inferred menu metadata into the cookbook.
            record = row
            if not row.get("menu_section"):
                if menu_index is None:
                    menu_index = books.indexed_menu_store(store)
                record = books.apply_menu_store_metadata_to_recipe(row.copy(), menu_index, book["id"])
            section = (record.get("menu_section") or saved.get("menu_section")
                       or record.get("section_name") or saved.get("section_name")
                       or books.category_choice_label("meal_type", record.get("meal_type")))
            section = " ".join(unescape(str(section or "")).split())
            snapshot.append((url, name, section, ids, sorted(foreign), raw is not None, updated is not None, shared))
            if raw is None:
                summary["entriesOnly"] += 1
            if updated is None and ids[0] == restaurant_id:
                summary["unchanged"] += 1
                continue
            other_ids = existing - {restaurant_id}
            reason = "replace" if other_ids else "sync" if restaurant_id in existing else "assign"
            summary[reason] += 1
            if shared:
                summary["shared"] += 1
            # Identify a saved dish independently of its display name, sort order and active search.
            dish_id = sha256(url.encode()).hexdigest()
            if revision is None:
                dish = dict(id=dish_id, name=name, reason=reason, section=section,
                            shared=shared, entryOnly=raw is None)
                if len(other_ids) == 1:
                    other_name = restaurant_names.get(next(iter(other_ids)))
                    if other_name:
                        dish["restaurant"] = other_name
                unlinked.append(dish)
                continue
            if pending is not None:
                if dish_id not in pending:
                    continue
                pending.remove(dish_id)
            row["restaurant_id"] = restaurant_id
            if updated is not None:
                changes.append((path, url, raw, updated))

        token = sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
        if revision is not None:
            if revision != token or not summary["total"] or pending:
                raise AssignmentError("The cookbook or its recipe links changed. Review the changes again.")
            if selected is not None:
                # An inferred menu match is not permission to change the whole cookbook's link.
                _save_changes(catalog, changes)
                return dict(applied=len(selected))
            if book.get("restaurant_id") != restaurant_id or summary["unchanged"] < summary["total"]:
                book["restaurant_id"] = restaurant_id
                _save_changes(catalog, changes)
        return dict(summary=summary, unlinked=unlinked, revision=token, restaurant=restaurant_details(source),
                    restaurantId=restaurant_id, linkedId=book.get("restaurant_id", ""),
                    autoAssignRestaurant=book.get("auto_assign_restaurant", True))
