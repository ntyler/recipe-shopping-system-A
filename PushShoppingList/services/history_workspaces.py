"""Explicit reversible domains. Read/write through the same workspace services as the original edit."""
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from flask import current_app, g, request, session

from . import workspace_history as journal
from .file_lock_service import workspace_write_lock

ROUTES = {
    "pantry": {
        "pantry_bp.reconcile_pantry": "Reconcile pantry",
        "handoff_bp.manage": "Add shared purchases to pantry",
        "pantry_bp.add_pantry_item_route": "Add pantry item",
        "pantry_bp.update_pantry_item_route": "Edit pantry item",
        "pantry_bp.add_pantry_storage_location_route": "Add storage location",
        "pantry_bp.update_pantry_storage_location_route": "Edit storage location",
        "pantry_bp.delete_pantry_storage_locations_route": "Remove storage locations",
        "pantry_bp.update_pantry_item_lifecycle_route": "Adjust pantry item",
        "pantry_bp.move_selected_pantry_items_route": "Move pantry items",
    },
    "family": {
        "main_bp.update_meal_plan_members_bulk_route": "Edit family members",
        "main_bp.update_meal_plan_groups_bulk_route": "Edit family groups",
    },
    "planner": {
        "main_bp.add_meal_plan_entry_route": "Add meal",
        "main_bp.delete_meal_plan_entry_route": "Edit meal",
        "main_bp.update_meal_plan_ingredient_options_route": "Change meal ingredients",
        "main_bp.add_meal_prep_batch_route": "Add meal prep",
        "main_bp.add_meal_prep_batches_route": "Add meal plan",
        "main_bp.saved_meal_plan_route": "Edit meal plan",
        "main_bp.delete_meal_prep_batch_route": "Edit meal prep",
        "main_bp.update_meal_prep_step_route": "Change prep step",
    },
    "cookbooks": {
        "main_bp.create_cookbook_route": "Create cookbook",
        "main_bp.rename_cookbook_route": "Rename cookbook",
        "main_bp.reorder_cookbooks_route": "Reorder cookbooks",
        "main_bp.move_cookbook_recipes_route": "Move recipes",
        "main_bp.remove_cookbook_recipe_route": "Remove recipe from cookbook",
        "main_bp.remove_selected_cookbook_recipes_route": "Remove selected recipes",
        "main_bp.reorder_cookbook_menu_section_route": "Reorder sections",
    },
    "stores": {
        "store_bp.stores_enabled": "Change enabled stores",
        "store_bp.stores_bulk_enabled": "Change selected stores",
        "store_bp.save_store_settings_route": "Change enabled stores",
    },
    "shopping": {
        "product_bp.shopping_workspace": "Edit list",
        "product_bp.shopping_estimates": "Update quantities",
        "main_bp.meal_plan_shopping_list_item_route": "Check item",
        "main_bp.save_item_qty_route": "Change quantity",
        "store_bp.save_item_store_route": "Assign store",
    },
    "restaurants": {"main_bp.master_data_restaurant_sources_api": "Edit restaurant"},
    "menus": {"menu_bp.menu_edit_route": "Edit menu"},
    "preferences": {"account_bp.interface_preferences": "Change preferences"},
}

AREAS = set(ROUTES) | {"recipe", "favorites", "classifications", "equipment", "profiles"}

# Only editor input fields are reversible. Never re-submit a PDF, generated
# media, source ownership, timestamps or server paths from a previous save.
RECIPE_FIELDS = {
    "recipe_title", "display_name", "description", "servings", "quantity", "level", "prep_time", "cook_time",
    "total_time", "inactive_time", "equipment", "ingredients", "instructions",
    "rating", "recipe_notes", "reflection_notes", "nutrition", "cuisine_tags",
    "dietary_preferences",
}


def recipe_before(url, data):
    from .recipe_edit_service import load_editable_recipe
    if not journal._owner() or not request.headers.get("X-Edit-Receipt"):
        return None
    if data.get("preview_images"):
        g.history_skipped = True
        return None
    try:
        return load_editable_recipe(url, read_only_source=True).get("recipe")
    except Exception:
        current_app.logger.exception("Recipe history snapshot unavailable")
        g.history_skipped = True
        return None


def recipe_saved(url, before, result):
    if not before or not result.get("ok"):
        return
    try:
        _capture_recipe(url, before, result)
    except Exception:
        current_app.logger.exception("Recipe history unavailable after save")
        g.history_skipped = True


def _capture_recipe(url, before, result):
    after = result["recipe"]
    if after.get("source_url") != url or not after.get("recipe_id"):
        g.history_skipped = True
        return
    submitted = request.get_json()["recipe"]
    # The response is composed before SQL links are refreshed. Compare against
    # the same projection the next editor request will see, and ignore link
    # backfills on rows that were submitted unchanged.
    keys = [k for k in RECIPE_FIELDS if k in submitted and before.get(k) != submitted[k]]
    if "ingredients" in keys and before.get("ingredients") != after.get("ingredients"):
        from .recipe_edit_service import load_editable_recipe
        after = load_editable_recipe(url, read_only_source=True)["recipe"]
    fields = {k: [before.get(k), after.get(k)] for k in keys if before.get(k) != after.get(k)}
    if not fields:
        return
    name = after.get("recipe_title") or after.get("display_name") or "Recipe"
    label = "Save " + name
    if len(fields) == 1:
        field, values = next(iter(fields.items()))
        label = "Change " + field.replace("_", " ")
        if field in {"servings", "rating", "level", "recipe_title"}:
            label += f" from {values[0]} to {values[1]}"
    journal.record("recipe", url, "Recipe · " + name, label,
                   {"fields": fields, "recipe_id": after["recipe_id"]})


def restore_recipe(url, payload, direction):
    from .recipe_edit_service import load_editable_recipe, save_editable_recipe
    current = load_editable_recipe(url, read_only_source=True)["recipe"]
    index = int(direction == "undo")
    if current.get("recipe_id") != payload["recipe_id"] or any(
            k not in RECIPE_FIELDS or current.get(k) != values[index]
            for k, values in payload["fields"].items()):
        raise journal.Conflict("This recipe changed elsewhere. Reload it before trying again.")
    patch = {k: values[1-index] for k, values in payload["fields"].items()}
    # Recipe save normalizes servings and multiplier even for a partial
    # request, and always synchronizes the display name to the library.
    for field in ("servings", "quantity", "display_name"):
        patch.setdefault(field, current.get(field))
    patch["scaling"] = dict(current.get("scaling") or {}, selected_multiplier=1,
                            base_multiplier=1, base_servings=patch["servings"])
    result = save_editable_recipe(url, dict(patch, recipe_id=current["recipe_id"], regenerate_pdf=False),
                                  require_existing=True, expected_revision=current["edit_revision"])
    if not result.get("ok"):
        raise journal.Conflict(result.get("message") or "Could not restore this recipe.")
    return {"recipe": result["recipe"]}


def ingredient_saved(url, recipe, index, original, submitted):
    """Use the individual row already loaded for the write, including shopping corrections."""
    if request.endpoint == "main_bp.history_api" or not request.headers.get("X-Edit-Receipt"):
        return
    try:
        if not original or not recipe.get("recipe_id"):
            g.history_skipped = True
            return
        from .ingredient_unit_service import normalize_ingredient_unit_fields
        updated = recipe["ingredients"][index]
        # Legacy rows can use aliases and omit base values. A normal save
        # canonicalizes these, so compare both sides in that same form.
        original = normalize_ingredient_unit_fields(deepcopy(original), log_unrecognized=False)
        original["base_quantity"] = original.get("base_quantity") or original.get("quantity", "")
        original["base_unit"] = original.get("base_unit") or original.get("unit", "")
        keys = {"ingredient", "preparation", "notes", "size", "purchasable_item", "store_section",
                "substitutions", "quantity", "quantity_text", "base_quantity", "unit", "base_unit"}
        fields = {k: [original.get(k, ""), updated.get(k, "")] for k in keys.intersection(submitted)
                  if original.get(k, "") != updated.get(k, "")}
        if not fields:
            return
        name = updated.get("ingredient") or "ingredient"
        journal.record("recipe", url, "Recipe · " + (recipe.get("recipe_title") or "Untitled"),
                       "Edit " + name, {"ingredient_index": index, "fields": fields,
                       "recipe_id": recipe["recipe_id"], "name": name,
                       "row_id": updated.get("recipe_ingredient_id") or updated.get("row_id") or updated.get("id")})
    except Exception:
        current_app.logger.exception("Could not record ingredient edit")
        g.history_skipped = True


def restore_ingredient(url, payload, direction):
    from . import recipe_edit_service as editor
    current = editor.load_recipe_output(url) or {}
    index = payload["ingredient_index"]
    expected = int(direction == "undo")
    rows = current.get("ingredients") or []
    row = rows[index] if index < len(rows) else {}
    fields = payload["fields"]
    if (current.get("recipe_id") != payload["recipe_id"] or not isinstance(row, dict)
            or (row.get("recipe_ingredient_id") or row.get("row_id") or row.get("id")) != payload["row_id"]
            or row.get("ingredient") != fields.get("ingredient", [payload["name"]] * 2)[expected]
            or any(row.get(k, "") != v[expected] for k, v in fields.items())):
        raise journal.Conflict("The original ingredient changed. Reload and check the recipe.")
    patch = {k: v[1-expected] for k, v in fields.items()}
    for key in ("quantity", "unit"):
        if key in patch:
            patch.setdefault("base_" + key, patch[key])
    if "unit" in patch:
        patch.update(unit_raw=patch["unit"], unit_id="")
    if "quantity" in patch:
        patch.update(recipe_qty=patch["quantity"])
    result = editor.save_editable_recipe_ingredient(
        url, patch, ingredient_ref={"index": index, "ingredient": row["ingredient"]},
        recipe_id=current["recipe_id"], expected_revision=editor.recipe_edit_revision(current))
    if not result.get("ok"):
        raise journal.Conflict(result.get("message") or "Could not restore this ingredient.")
    return {"recipe": editor.load_editable_recipe(url, read_only_source=True)["recipe"]}


TITLES = {"pantry": "Pantry", "planner": "Meal Planner", "family": "Family Members", "cookbooks": "Cookbooks",
          "stores": "Stores", "shopping": "Current shopping list", "preferences": "Settings",
          "menus": "Menu", "restaurants": "Restaurant source"}


def eligible(area):
    if request.endpoint == "handoff_bp.manage":
        body = request.get_json(silent=True)
        return isinstance(body, dict) and body.get("action") == "confirm"
    if request.endpoint == "main_bp.add_meal_prep_batches_route":
        body = request.get_json(silent=True)
        if isinstance(body, dict) and body.get("library_action") == "review":
            return False
    if request.endpoint == "pantry_bp.reconcile_pantry":
        body = request.get_json(silent=True)
        return isinstance(body, dict) and body.get("action") != "review"
    if area in ("restaurants", "shopping"):
        data = request.get_json(silent=True)
        action = data.get("action") if isinstance(data, dict) else None
        if area == "restaurants":
            return action == "edit"
        if request.endpoint == "product_bp.shopping_workspace":
            return action in ("quantity", "edit", "selection_apply", "price_apply", "repair_apply")
        if request.endpoint == "product_bp.shopping_estimates":
            return action in ("apply", "review_sources")
    return True


@contextmanager
def lock(area, restoring=False):
    with ExitStack() as stack:
        if area == "shopping":
            from . import shopping_list_service as shopping, meal_plan_shopping_service as plans
            stack.enter_context(shopping.SHOPPING_LIST_LOCK)
            stack.enter_context(plans.SHOPPING_PLAN_LOCK)
        elif area in ("planner", "family"):
            from .meal_plan_service import MEAL_PLAN_LOCK
            if not restoring and request.endpoint in (
                "main_bp.delete_meal_plan_entry_route", "main_bp.delete_meal_prep_batch_route",
                "main_bp.update_meal_plan_ingredient_options_route", "main_bp.saved_meal_plan_route"
            ):
                stack.enter_context(lock("shopping"))
            if not restoring and request.endpoint == "main_bp.add_meal_prep_batches_route":
                body = request.get_json(silent=True)
                if isinstance(body, dict) and body.get("library_action") and body.get("cart"):
                    stack.enter_context(lock("shopping"))
            stack.enter_context(MEAL_PLAN_LOCK)
        elif area == "cookbooks":
            from .cookbook_service import COOKBOOKS_LOCK
            stack.enter_context(COOKBOOKS_LOCK)
        elif area == "stores":
            from .store_settings_service import STORE_SETTINGS_LOCK
            stack.enter_context(STORE_SETTINGS_LOCK)
        elif area == "menus" or area == "restaurants" and restoring:
            from .menu_store_service import MENU_STORE_LOCK
            if area == "restaurants":
                stack.enter_context(workspace_write_lock("restaurant-sources"))
            stack.enter_context(MENU_STORE_LOCK)
        elif area == "recipe":
            stack.enter_context(workspace_write_lock("recipe-editor"))
        yield


def read_shopping():
    """Preserve the stored document exactly for multi-file edits and rollback."""
    from . import shopping_list_service as shopping, meal_plan_shopping_service as plans, item_state_service
    return {"items": shopping.load_items(), "plans": _project(plans.load_shopping_plans()),
            "state": item_state_service.load_item_state()}


def read(area):
    if area == "family":
        from .meal_plan_service import load_meal_plan
        fields = ("id", "group_ids", "default_portion", "archived")
        plan = load_meal_plan(members_only=True)
        return {"members": [{k: row[k] for k in fields} for row in plan["members"]],
                "groups": plan["groups"]}
    if area == "pantry":
        from .pantry_service import load_pantry_inventory
        return load_pantry_inventory()
    if area == "planner":
        from .meal_plan_service import load_meal_plan
        return load_meal_plan()
    if area == "cookbooks":
        from .cookbook_service import load_cookbooks
        return load_cookbooks()
    if area == "stores":
        from .store_settings_service import load_store_settings
        return {"enabled": load_store_settings(include_credentials=False)["enabled_stores"]}
    if area == "shopping":
        snapshot = read_shopping()
        # A first edit creates this shared map. Record only the edited list's
        # entry so edits to a different list can subsequently be made safely.
        snapshot["plans"].setdefault("quantity_decisions", {})
        return snapshot
    if area in ("menus", "restaurants"):
        from .menu_store_service import load_menu_store
        return load_menu_store()
    if area == "preferences":
        from . import interface_preferences_service as prefs
        from .user_account_service import find_user_by_id
        return prefs._read(find_user_by_id(g.authenticated_user_id).get("interface_preferences"))
    raise journal.Conflict("Workspace unavailable.")


def _save_shopping(previous, updated):
    from . import shopping_list_service as shopping, meal_plan_shopping_service as plans, item_state_service
    stores = (("items", lambda value: shopping.save_items(value, preserve_plan_contributions=True)),
              ("plans", lambda value: plans._save(_unproject(value))), ("state", item_state_service.save_item_state))
    if "recipe_index" in previous:
        from .recipe_ingredient_service import save_recipe_ingredients
        stores += (("recipe_index", save_recipe_ingredients),)
    done = []
    try:
        for name, save in stores:
            if previous[name] != updated[name]:
                save(updated[name])
                done.append((name, save))
    except Exception:
        for name, save in reversed(done):
            save(previous[name])
        raise


def _save(area, previous, updated):
    if area == "family":
        from .meal_plan_service import (FamilyEditConflict, update_meal_plan_members_bulk,
                                        set_meal_plan_groups_archived)
        # Replay through the same validation, including group availability and archive status.
        changes = list(_changes(_project(previous), _project(updated)))
        try:
            if changes[0][0][0] == "groups":
                names = {g["id"]: g["name"] for g in previous["groups"]}
                set_meal_plan_groups_archived(changes[0][2][0], [
                    {"id": path[2], "name": names[path[2]]} for path, *_ in changes
                ])
                return {}
            update_meal_plan_members_bulk(changes[0][0][-1], [
                {"id": path[2], "expected": old[0], "value": new[0]} for path, old, new in changes
            ])
            return {}
        except (FamilyEditConflict, ValueError) as exc:
            raise journal.Conflict(str(exc)) from exc
    if area == "pantry":
        from .pantry_service import save_pantry_inventory
        # Keep the inventory's revision for the service's compare-and-swap.
        save_pantry_inventory(updated)
    elif area == "planner":
        from .meal_plan_service import save_meal_plan
        save_meal_plan(updated)
    elif area == "cookbooks":
        from .cookbook_service import save_cookbooks
        save_cookbooks(updated)
    elif area == "stores":
        from . import store_settings_service as stores
        if set(updated["enabled"]) - stores.load_store_settings(include_credentials=False)["stores"].keys():
            raise journal.Conflict("A store is no longer available.")
        stores.save_enabled_stores(updated["enabled"])
    elif area == "shopping":
        _save_shopping(previous, updated)
    elif area in ("menus", "restaurants"):
        from .menu_store_service import save_menu_store
        save_menu_store(updated)
    elif area == "preferences":
        from . import interface_preferences_service as prefs
        changes = {k: updated[k] for k in prefs.DEFAULTS if previous[k] != updated[k]}
        result, status = prefs.save(dict(revision=previous["revision"], changes=changes),
                                    session.get("preferences_csrf"))
        if status != 200:
            raise journal.Conflict(result["error"])
        return result
    else:
        raise journal.Conflict("Workspace unavailable.")
    return {}


def _indexed(value):
    return (isinstance(value, list) and all(isinstance(item, dict) and isinstance(item.get("id"), str)
            and item["id"] for item in value) and len({item["id"] for item in value}) == len(value))


def _project(value):
    # Lists of records become maps so that changing one batch does not store
    # or replace another batch. Preserve order independently of record values.
    projected = {}
    for key, items in value.items():
        if _indexed(items):
            projected[key] = {"order": [row["id"] for row in items],
                              "rows": {row["id"]: row for row in items}}
        else:
            projected[key] = items
    return projected


def _unproject(projected, previous=None):
    # Retain subclasses carrying optimistic concurrency metadata, e.g. pantry.
    updated = deepcopy(previous) if previous is not None else {}
    updated.clear()
    for field, value in projected.items():
        if isinstance(value, dict) and set(value) == {"order", "rows"}:
            if set(value["order"]) != value["rows"].keys():
                raise journal.Conflict("The order changed. Review the current items.")
            value = [value["rows"][uid] for uid in value["order"]]
        updated[field] = value
    return updated


def _changes(a, b, path=()):
    # A one-element list denotes a present value. An empty list denotes absence.
    for key in a.keys() | b.keys():
        old, new = a.get(key), b.get(key)
        if key in a and key in b:
            if old == new:
                continue
            if isinstance(old, dict) and isinstance(new, dict):
                yield from _changes(old, new, (*path, key))
                continue
        yield [(*path, key), [old] if key in a else [], [new] if key in b else []]


def _apply(current, changes, undo):
    result = deepcopy(current)
    for path, old, new in changes:
        expected, target = (new, old) if undo else (old, new)
        obj = result
        for key in path[:-1]:
            obj = obj.get(key) if isinstance(obj, dict) else None
        key = path[-1]
        if not isinstance(obj, dict) or ([obj[key]] if key in obj else []) != expected:
            raise journal.Conflict("This record changed elsewhere. Refresh and review it before retrying.")
        if target:
            obj[key] = target[0]
        else:
            del obj[key]
    return result


def capture(area, label, before, after, args):
    if area == "planner" and getattr(g, "recovered_library_cart", False):
        # The original process exited before it could journal the old plan.
        # Reversing only the request receipt would leave every meal in place.
        g.history_skipped = True
        return
    left, right = _project(before), _project(after)
    delta = list(_changes(left, right))
    if area == "preferences":
        # Resuming the assistant is navigation, so it should never displace a user's undo.
        from .interface_preferences_service import ASSISTANT_VIEW
        delta = [d for d in delta if d[0][0] != "revision" and d[0][0] not in ASSISTANT_VIEW]
    if not delta or all(change[0][-1] == "updated_at" for change in delta):
        return
    if any("logo" in key and ("path" in key or "file" in key) for path, *_ in delta for key in path):
        g.history_skipped = True
        return
    key, title = "", TITLES[area]
    body = request.get_json(silent=True) or {}
    if area == "pantry" and request.endpoint == "pantry_bp.reconcile_pantry":
        label = getattr(g, "pantry_change_label", label)
    changed = [(p[0], p[2]) for p, *_ in delta if len(p) >= 3 and p[1] == "rows"]
    rows = {uid: right[k]["rows"].get(uid) or left[k]["rows"][uid] for k, uid in changed}
    if area == "pantry" and request.endpoint == "pantry_bp.move_selected_pantry_items_route":
        from .pantry_service import storage_location_label
        destination = storage_location_label(request.form.get("storage_location"))
        label = f"Move {len(rows)} item{'s' if len(rows) != 1 else ''} to {destination}"
    if area == "shopping":
        key = args.get("list_id") or body.get("list") or "current"
        # Navigation, store and delivery selection belong to the current view.
        delta = [d for d in delta if d[0][:2] != ("plans", "workspace")]
        if not delta:
            return
        title = after["plans"]["lists"]["rows"].get(key, {}).get("name") or title
        if body.get("clear"):
            label = "Clear shopping list"
        elif body.get("section_moves"):
            label = "Reorganize by Store Section"
        elif body.get("freehand") is True:
            count = len(body.get("changes", [])) + len(body.get("additions", [])) + int(bool(body.get("manual_order")))
            label = f"Edit shopping list — {count} change{'s' if count != 1 else ''}"
        elif body.get("additions") and not body.get("changes"):
            additions = body["additions"]
            label = "Add " + (str(additions[0].get("name")) if len(additions)==1 else f"{len(additions)} items")
        if body.get("action") in ("selection_apply", "price_apply", "repair_apply", "review_sources"):
            label = g.shopping_selection_label
        if body.get("action") == "quantity":
            label = "Adjust package quantity"
        if "checked" in body:
            label = "Check item" if body["checked"] else "Uncheck item"
    elif area in ("menus", "restaurants", "cookbooks"):
        key = args.get("menu_id") or args.get("cookbook_id") or body.get("id") or request.form.get("cookbook_id")
        key = key or (next(iter(rows)) if len(rows) == 1 else "")
        row = rows.get(key, {})
        name = row.get("name") or row.get("restaurant_name") or row.get("menu_title")
        if name:
            title = ("Cookbook" if area == "cookbooks" else title) + " · " + name
    if request.method == "DELETE":
        label = label.replace("Edit ", "Remove ")
    if len(rows) == 1:
        row = next(iter(rows.values()))
        name = row.get("name") or row.get("ingredient_name") or row.get("recipe_name") or row.get("restaurant_name") or row.get("menu_title")
        if name:
            label += " · " + str(name)
    elif args.get("store_key") or request.form.get("item_key"):
        label += " · " + (args.get("store_key") or request.form["item_key"])
    for path, old, new in delta:
        if path[-1] in ("quantity", "manual_qty", "planned_servings", "name", "date", "language") and old and new:
            label += f" ({old[0]} → {new[0]})"
            break
    store_batch = request.endpoint == "store_bp.stores_bulk_enabled"
    if area == "family" and request.endpoint == "main_bp.update_meal_plan_groups_bulk_route":
        verb = "Archive" if body["archived"] else "Restore"
        label = f"{verb} {len(rows)} family group{'s' if len(rows) != 1 else ''}"
    elif area == "family":
        verb = {"group_ids": "Update groups for", "default_portion": "Adjust portions for",
                "archived": "Archive" if all(row["archived"] for row in rows.values()) else "Restore"}[body["field"]]
        label = f"{verb} {len(rows)} family member{'s' if len(rows) != 1 else ''}"
    if store_batch:
        count = len(set(before["enabled"]) ^ set(after["enabled"]))
        verb = "Enable" if body["enabled"] else "Disable"
        label = f"{verb} {count} store{'s' if count != 1 else ''}"
    bulk = (store_batch or len(rows) > 1 or "selected" in label.lower() or bool(body.get("clear"))
            or len(body.get("changes") or []) + len(body.get("additions") or []) > 1)
    change = {"changes": delta}
    if area == "planner" and body.get("library_action") == "save":
        count = len(body["batches"])
        label = f"Plan {count} recipe{'s' if count != 1 else ''}"
    if area == "planner" and getattr(g, "library_cart_changes", None):
        label += " and update cart"
        change["cart"] = g.library_cart_changes
    journal.record(area, str(key), title, label, change, bulk=bulk)


def restore(area, key, payload, direction):
    if area == "profiles":
        from .personal_profile_selection import restore_batch
        return restore_batch(payload, direction)
    if area == "pantry" and "restock" in payload:
        from .pantry_selection import restore as restore_selection
        return restore_selection(payload, direction == "undo")
    if area == "equipment":
        from . import equipment_selection
        return equipment_selection.restore(payload, direction)
    if area == "classifications":
        from . import ingredient_classifications
        return ingredient_classifications.restore(payload, direction)
    if area == "favorites":
        from . import recipe_edit_service as editor
        with editor._RECIPE_OUTPUT_WRITE_LOCK:
            url = payload["url"]
            recipe = editor.load_recipe_output(url)
            expected = payload["favorite"] if direction == "undo" else not payload["favorite"]
            if (not recipe or recipe.get("recipe_id") != payload["recipe_id"]
                    or bool(recipe.get("favorite")) != expected):
                raise journal.Conflict("Favorite changed elsewhere. Refresh before retrying.")
            recipe["favorite"] = not expected
            source = recipe.get("source_url") or url
            editor.save_recipe_output(source, recipe)
            return {"urls": list(dict.fromkeys([url, source])), "favorite": not expected}
    if "operation" in payload:
        from .recipe_preview_history_service import reverse_shopping_action
        from .recipe_preview_service import RecipePreviewError
        try:
            return reverse_shopping_action(dict(direction=direction, operation_id=payload["operation"]))
        except RecipePreviewError as exc:
            raise journal.Conflict(str(exc)) from exc
    if area == "planner" and ("planner_shopping" in payload or "cooking" in payload):
        from .meal_plan_selection import restore as restore_selection
        return restore_selection(payload, direction == "undo")
    if area == "planner" and "cart" in payload:
        from .recipe_library_plan import restore_combined
        return restore_combined(payload, direction == "undo")
    if area == "shopping" and (payload.get("recipe_cart_edit") or payload.get("recipe_removal")):
        from .recipe_ingredient_service import load_recipe_ingredients
        from .recipe_url_service import url_file_lock
        with lock("shopping"), url_file_lock:
            current = dict(read_shopping(), recipe_index=load_recipe_ingredients())
            _save_shopping(current, _apply(current, payload["changes"], direction == "undo"))
            return {}
    with lock(area, restoring=True):
        if area == "recipe":
            if "ingredient_index" in payload:
                return restore_ingredient(key, payload, direction)
            return restore_recipe(key, payload, direction)
        current = read(area)
        result = _apply(_project(current), payload["changes"], direction == "undo")
        return _save(area, current, _unproject(result, current))
