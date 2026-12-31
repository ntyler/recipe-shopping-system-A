"""Restore one recipe's shopping amounts without editing the recipe or its schedule."""
from collections import defaultdict
from copy import deepcopy

from . import recipe_ingredient_service as ingredients, recipe_url_service as urls
from . import shopping_sections as sections, shopping_totals as totals, shopping_workspace as shop
from .shopping_editor import _insert
from .shopping_recipe_servings import _scale_meal


def _original_item(item):
    """Recover the structured amounts retained by older quantity edits."""
    if not item.get("original_quantity_parts"):
        return item
    item = deepcopy(item)
    item["quantity_parts"] = item.pop("original_quantity_parts")
    item["amount_unspecified"] = any(not p.get("quantity") and not p.get("value") for p in item["quantity_parts"])
    _scale_meal(dict(items=[item]), 1, False)
    return item


def _amount_key(name, text):
    parsed = totals._parse(text, name)
    if parsed:
        return str(parsed[0]), parsed[1] or "each"
    return totals.key(text), ""


def change_index(rows, inputs, record, scales, *, records=None, recipe_key=None):
    """Compare recipe sources at the selected yield, never combined shopping totals."""
    from .shopping_selection import _direct_key
    edits = record.get("shopping_source_edits", {})
    backups = record.get("recipe_originals", {})
    linked = [c for c in record.get("contributions", []) if c.get("recipe_url") and not c.get("added_by_user")]
    dirty = set(backups)
    dirty.update(edit["recipe"] for edit in edits.values() if edit.get("recipe"))
    dirty.update(urls.normalize_recipe_url_key(c["recipe_url"]) for c in linked
                 if c.get("recipe_extra") or any(i.get("original_quantity_parts") for i in c["items"]))
    if not dirty and not edits:
        return {}

    live, previous = defaultdict(list), defaultdict(list)
    additions = set()
    names, labels, active = {}, {}, {}
    for row in rows:
        for s in inputs.get(id(row), []):
            if not s.get("url") or s.get("manual") or s.get("addition"):
                continue
            key = urls.normalize_recipe_url_key(s["url"])
            active[key] = s["url"]
            if edits and not s.get("meal_plan_source_id") and _direct_key(row, s) in edits:
                dirty.add(key)
            target = key, totals.identity(s.get("item_key") or row["name"])
            if s.get("recipe_extra"):
                additions.add(target)
            names[target] = row["name"]
            labels[target] = row.get("display_name") or row["name"]
            live[target].append(s.get("quantity") or "")
    dirty.intersection_update(active)
    if recipe_key is not None:
        dirty.intersection_update({recipe_key})
    if not dirty:
        return {}

    # A removed item may no longer have a physical shopping line. Recover its
    # name from the exclusion or meal snapshot before projecting original amounts.
    for edit in edits.values():
        if edit.get("recipe") in dirty:
            names.setdefault((edit["recipe"], totals.identity(edit["member"])), edit.get("name") or edit["member"])
    meals = {c["id"]: c for c in linked if not c.get("recipe_extra")
             and urls.normalize_recipe_url_key(c["recipe_url"]) in dirty}
    for key in dirty:
        meals.update(backups.get(key, {}).get("meals", {}))
    for meal in meals.values():
        key = urls.normalize_recipe_url_key(meal["recipe_url"])
        for item in meal["items"]:
            target = key, totals.identity(item["name"])
            names.setdefault(target, item["name"])
            previous[target].append(_original_item(item)["quantity"])

    # One read for all affected direct recipes, including lines absent from
    # the cart. Use the same choice resolution and scaling as shopping itself.
    direct = dirty.intersection(scales)
    if direct:
        from .product_selection_service import load_item_quantity_context
        projection = dict(records=ingredients.load_recipe_ingredients() if records is None else records,
                          urls=[active[k] for k in sorted(direct)])
        document = dict(lists=[dict(id="current", contributions=list(meals.values()))])
        requested = [name for (key, _), name in names.items() if key in direct]
        for group in load_item_quantity_context(requested, for_shopping=True, projection=projection,
                                                plan_document=document).values():
            for s in group["sources"]:
                if s.get("meal_plan_source_id") or s.get("manual"):
                    continue
                target = urls.normalize_recipe_url_key(s.get("url")), totals.identity(s["item_key"])
                if target in names:
                    previous[target].append(s.get("quantity") or "")

    changes = defaultdict(list)
    for target, name in names.items():
        key, member = target
        if key not in dirty:
            continue
        before, now = previous[target], live[target]
        if not before and target not in additions:
            continue
        if sorted(_amount_key(name, v) for v in before) == sorted(_amount_key(name, v) for v in now):
            continue
        status = "removed" if not now else "changed" if before else "added"
        changes[key].append(dict(id=shop.key("recipe-change", key, member), member=member,
                                 name=labels.get(target, name), status=status,
                                 original=" + ".join(v or "Amount unspecified" for v in before)))
    return changes


def remember(record, key, scope, prior):
    """Direct amounts regenerate. Planned amounts are edited in place, so retain their source."""
    origins = {p["origin"] for p in scope if p.get("origin") and not p.get("recipe_extra")}
    direct = next((p["url"] for p in scope if not p.get("origin")), None)
    if not origins and not direct:
        return
    original = record.setdefault("recipe_originals", {}).setdefault(key, {})
    if direct:
        original.update(direct=direct, explicit=bool(prior.get("shopping_uses")))
    if origins:
        meals = original.setdefault("meals", {})
        for source in record["contributions"]:
            if source["id"] in origins and source["id"] not in meals:
                meals[source["id"]] = deepcopy(source)


def forget(record, key):
    original = record.get("recipe_originals", {}).pop(key, {})
    if not record.get("recipe_originals"):
        record.pop("recipe_originals", None)
    return original


def _direct_names(url, prior):
    if prior.get("ingredients"):
        return prior["ingredients"]
    # Older URL-only cart entries have no ingredient index.
    from .ingredient_option_service import resolve_ingredient_requirements, shopping_item_name
    from .recipe_edit_service import load_recipe_output, saved_recipe_shopping_selections
    snapshot = prior.get("shopping_preview_recipe")
    recipe = snapshot or load_recipe_output(url)
    if not recipe:
        raise shop.Changed("The original recipe is unavailable. Reopen your shopping list.")
    choices = {} if snapshot else saved_recipe_shopping_selections(recipe)
    resolved = resolve_ingredient_requirements(recipe, choices)
    return ingredients.unique_ingredients(shopping_item_name(i) for i in resolved["items"])


def _restore_lines(record, after, direct, meals):
    """Insert only missing native lines. Leave shared lines and their placements alone."""
    items = after["items"]
    present = {totals.identity(n) for n in items if not ingredients.is_section_header(n)}
    missing = {}
    for name in direct:
        if totals.identity(name) not in present:
            missing[totals.identity(name)] = name
    owned = set(record.get("owned_item_keys", []))
    for meal in meals:
        for item in meal["items"]:
            name = item["name"]
            identity = totals.identity(name)
            if identity in present:
                continue
            missing.setdefault(identity, name)
            if "owned_item_keys" in record:
                owned.add(totals.purchase_mapping_for_item(name, after["state"])["purchase_group_key"])
    if "owned_item_keys" in record:
        record["owned_item_keys"] = sorted(owned)
    if missing:
        suggestions = sections.classify(missing.values())
        for name in missing.values():
            _insert(items, dict(name=name, section=suggestions[name]["section"]))


def selection(body, changes):
    """Resolve a reset against the versioned recipe snapshot, never client-supplied members."""
    if body["operation"] == "reset":
        return None  # Full recipe, including changes without a recoverable baseline.
    if body["operation"] == "reset_selected":
        ids = body.get("changes")
        if (not isinstance(ids, list) or not ids or not all(isinstance(uid, str) and uid for uid in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError("Select one or more ingredients to reset.")
        requested = set(ids)
        selected = {c["member"]: c for c in changes if c["id"] in requested}
        if len(selected) != len(requested):
            raise shop.Changed("The selected ingredients changed. Review the recipe and try again.")
        return selected
    if body["operation"] == "reset_category":
        category = body.get("category")
        if category not in ("added", "removed", "changed"):
            raise ValueError("Choose added, removed or changed ingredients.")
        selected = [c for c in changes if c["status"] == category]
    else:
        selected = [c for c in changes if c["id"] == body.get("change")]
    if not selected:
        raise shop.Changed("These ingredients changed. Review the recipe and try again.")
    return {c["member"]: c for c in selected}


def restore_selected(record, after, key, matched, prior, selected):
    """Restore the selected ingredients together across all contributing sources."""
    edits = record.get("shopping_source_edits", {})
    for p in matched:
        if not p.get("origin") and totals.identity(p["member"]) in selected:
            edits.pop(p["id"], None)
    for uid, edit in list(edits.items()):
        if edit.get("recipe") == key and totals.identity(edit["member"]) in selected:
            del edits[uid]
    members = {member for member, change in selected.items() if change["status"] != "added"}
    if not members:
        return  # The caller removed shopping-only sources through normal list cleanup.

    original = record.get("recipe_originals", {}).get(key, {})
    current = {c["id"]: c for c in record["contributions"] if not c.get("recipe_extra")
               and not c.get("added_by_user") and urls.normalize_recipe_url_key(c.get("recipe_url")) == key}
    restored = []
    for uid, meal in {**current, **original.get("meals", {})}.items():
        wanted = [_original_item(i) for i in meal["items"] if totals.identity(i["name"]) in members]
        if not wanted:
            continue
        if uid not in current:
            current[uid] = dict(meal, items=[])
            record["contributions"].append(current[uid])
        # Use independent copies. The original stays available for future
        # changes and must not be scaled twice on the next servings edit.
        order = {i["id"]: n for n, i in enumerate(meal["items"])}
        items = current[uid]["items"]
        items[:] = [i for i in items if totals.identity(i["name"]) not in members] + deepcopy(wanted)
        items.sort(key=lambda i: order.get(i["id"], len(order)))
        restored.append(dict(items=wanted))

    direct = next((p["url"] for p in matched if not p.get("origin")), original.get("direct"))
    names = [n for n in _direct_names(direct, prior) if totals.identity(n) in members] if direct else []
    found = {totals.identity(n) for n in names}
    found.update(totals.identity(i["name"]) for meal in restored for i in meal["items"])
    names.extend(c["name"] for member, c in selected.items() if member in members and member not in found)
    _restore_lines(record, after, names, restored)


def restore(record, after, key, matched, prior):
    """Discard just this recipe's overrides and restore its scaled meal snapshots."""
    original = forget(record, key)
    saved = original.get("meals", {})
    direct = next((p["url"] for p in matched if not p.get("origin")), original.get("direct"))
    edits = record.get("shopping_source_edits", {})
    direct_ids = {p["id"] for p in matched if not p.get("origin")}
    for uid, edit in list(edits.items()):
        if uid in direct_ids or edit.get("recipe") == key:
            del edits[uid]
    meals = []
    for i, source in enumerate(record["contributions"]):
        if source.get("added_by_user") or urls.normalize_recipe_url_key(source.get("recipe_url")) != key:
            continue
        meal = saved.pop(source["id"], source)
        record["contributions"][i] = meal
        meals.append(meal)
    # The last ingredient removed from one of several linked meals also
    # removed its empty contribution. Reinstate it with the same source ID.
    record["contributions"].extend(saved.values())
    meals.extend(saved.values())
    for meal in meals:
        meal["items"] = [_original_item(item) for item in meal["items"]]

    # Older carts may have only shopping-only additions left for a direct recipe.
    if not direct and not meals and prior.get("shopping_active", True):
        direct = matched[0]["url"]
    names = _direct_names(direct, prior) if direct else []
    if not names and not meals:
        raise shop.Changed("This recipe has no original shopping ingredients available.")
    _restore_lines(record, after, names, meals)
