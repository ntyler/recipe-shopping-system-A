"""Publish recipe index changes and their current cart lines together.

Only recipe writes use this path. Restoring history, moving a shopping line
and saving an arbitrary index snapshot must not re-add a recipe to the cart.
"""
from . import recipe_ingredient_service as ingredients, shopping_list_service as shopping
from .ingredient_option_service import shopping_item_name
from .recipe_extract_service import normalize_ingredient_for_shopping_list as normalize
from .shopping_totals import identity


def _keys(names):
    return {ingredients.ingredient_key(n) for name in names for n in (name, normalize(name)) if n}


def _active(record):
    return record.get("shopping_active", bool(record.get("ingredients")))


def prepare(record, prior, recipe, components, selections):
    """Refresh the fallback rows and the scaled cache from the SAME selection."""
    from . import recipe_quantity_service as quantities
    from .shopping_provenance import capture

    preview = prior.get("shopping_preview_recipe") or {}
    if preview.get("shopping_subset"):
        # An explicit "add selected" is a filter. Follow a renamed component
        # by its stable row id but never expand this into the entire recipe.
        ids = {i["recipe_ingredient_id"] for i in preview["ingredients"] if i.get("recipe_ingredient_id")}
        names = _keys(prior["ingredients"])
        components = [item for item in components if item.get("recipe_ingredient_id") in ids
                      or ingredients.ingredient_key(normalize(shopping_item_name(item))) in names]
        recipe = {**preview, **{k: recipe[k] for k in ("recipe_title", "scaling", "servings") if k in recipe},
                  "ingredients": components}
        record["shopping_preview_recipe"] = recipe
        selections = {}
    record["ingredients"] = [shopping_item_name(i) for i in components if shopping_item_name(i)]
    record["shopping_source"] = capture(recipe, components)
    record["ingredient_details"] = ingredients.ingredient_detail_records(recipe_metadata={"ingredients": components})
    scaled = quantities.calculate_scaled_values_locally(recipe, record["quantity"], selections)
    record.update(scaled_ingredients=scaled["ingredients"], scaled_servings=scaled["servings"],
                  scaling_model=quantities.RECIPE_SCALING_MODEL)


def prepare_import(record, prior, metadata):
    # Extractors usually return a list of names plus the structured recipe
    # under raw. A names-only refresh must invalidate the old amount cache.
    if not _active(prior):
        return
    from .ingredient_option_service import resolve_ingredient_requirements
    raw = metadata.get("raw") or {}
    recipe = raw if isinstance(raw, dict) and raw.get("ingredients") else metadata
    rows = recipe.get("ingredients")
    record.update(scaled_ingredients={}, scaled_servings=None)
    if isinstance(rows, list) and rows and all(isinstance(i, dict) for i in rows):
        choices = shopping.load_recipe_option_selections(record["url"])
        resolved = resolve_ingredient_requirements(recipe, choices, for_shopping=True)
        prepare(record, prior, recipe, resolved["items"], resolved["selected_options"])


def _optional_lines(record):
    parts = (record.get("shopping_source") or {}).get("ingredients", [])
    return [(identity(shopping_item_name(i)), i.get("recipe_ingredient_id")) for i in parts if i.get("optional")]


def exclusions(records, current):
    """A skipped garnish cannot suppress another use or a newly required ingredient."""
    excluded, skipped = set(), {}
    for edit in current.get("shopping_source_edits", {}).values():
        if not edit.get("removed") or not edit.get("recipe") or not edit.get("member"):
            continue
        pair = edit["recipe"], identity(edit["member"])
        if edit.get("optional_requirement"):
            skipped.setdefault(pair, set()).add(edit["optional_requirement"])
        else:
            excluded.add(pair)
    for (recipe, member), ids in skipped.items():
        parts = (records.get(recipe, {}).get("shopping_source") or {}).get("ingredients", [])
        matching = [p for p in parts if identity(shopping_item_name(p)) == member]
        if matching and all(p.get("optional") and p.get("recipe_ingredient_id") in ids for p in matching):
            excluded.add((recipe, member))
    return excluded


def reconcile(items, records, previous, current, state, *, retired=(), incoming=()):
    """Apply one delta across the entire batch so shared ingredients survive."""
    present = {ingredients.ingredient_key(n) for n in items if not shopping.is_section_header(n)}
    removed, additions = _keys(retired), list(incoming)
    dependencies = _keys(n for prior in {**records, **previous}.values() if _active(prior)
                         for n in prior.get("ingredients", []))
    standalone = present - dependencies
    excluded = exclusions(records, current)
    restored = exclusions(previous, current) - excluded
    for key, prior in previous.items():
        record = records[key]
        if not _active(prior) or not _active(record):
            continue
        old = _keys(prior.get("ingredients", []))
        if old and not old.intersection(present):
            # The cart can be cleared without deleting library metadata.
            continue
        # Retain ownership of plain shopping lines that predate a recipe
        # starting to use them. A later rename must not delete these.
        keep = (standalone | set(prior.get("shopping_keep", []))) & _keys(record["ingredients"])
        if keep or "shopping_keep" in record:
            record["shopping_keep"] = sorted(keep)
        removed.update(old)
        for name in ingredients.unique_ingredients(record.get("ingredients", [])):
            pair = key, identity(name)
            if (ingredients.ingredient_key(name) not in old or pair in restored) and pair not in excluded:
                additions.append(name)

    protected = _keys(i["name"] for source in current.get("contributions", []) for i in source["items"])
    protected.update(_keys(n for prior in previous.values() for n in prior.get("shopping_keep", [])))
    protected.update(_keys(n for n, s in state.items() if isinstance(s, dict) and s.get("manual_qty")))
    for key, record in records.items():
        if _active(record):
            protected.update(_keys(record.get("shopping_keep", [])))
            protected.update(_keys(n for n in record.get("ingredients", []) if (key, identity(n)) not in excluded))
    obsolete = (removed - protected) & present
    updated = [n for n in items if shopping.is_section_header(n) or ingredients.ingredient_key(n) not in obsolete]
    if obsolete:
        updated = ingredients.remove_empty_sections(updated)
    remaining = present - obsolete
    incoming = [n for n in ingredients.unique_ingredients(additions) if ingredients.ingredient_key(n) not in remaining]
    # Unsectioned rows belong before the first header, never in the last
    # unrelated aisle. The workspace assigns their actual store sections.
    position = next((i for i, n in enumerate(updated) if shopping.is_section_header(n)), len(updated))
    updated[position:position] = incoming
    return updated


def notify():
    """Signal successful recipe writes to the open cart, including amount-only changes."""
    from flask import after_this_request, g, has_request_context
    if has_request_context() and not getattr(g, "recipe_shopping_changed", False):
        g.recipe_shopping_changed = True

        @after_this_request
        def changed(response):
            response.headers["X-Recipe-Shopping-Changed"] = "1"
            return response


def publish(records, changes, save_index):
    """Caller holds SHOPPING_LIST_LOCK. Keep old ownership until both writes succeed."""
    from . import meal_plan_shopping_service as plans
    from .item_state_service import load_item_state

    previous = {k: records.get(k, {}) for k in changes}
    updated = {**records, **changes}
    if not any(_active(prior) for prior in previous.values()):
        save_index(updated)
        return
    if all(prior.get("ingredients") == changes[k]["ingredients"]
           and _optional_lines(prior) == _optional_lines(changes[k]) for k, prior in previous.items()):
        save_index(updated)
        notify()
        return
    with plans.SHOPPING_PLAN_LOCK:
        current = next((r for r in plans.load_shopping_plans()["lists"] if r["id"] == "current"), {})
        items = shopping.load_items()
        result = reconcile(items, updated, previous, current, load_item_state())
        if items == result:
            save_index(updated)
            notify()
            return
        try:
            shopping.save_items(result, preserve_plan_contributions=True)
            save_index(updated)
        except Exception:
            shopping.save_items(items, preserve_plan_contributions=True)
            raise
    notify()


def refresh_planned(recipe_key, before, after):
    """Refresh scheduled sources on the current list, preserving the shopping selection."""
    from . import meal_plan_shopping_service as plans
    from .recipe_url_service import normalize_recipe_url_key
    from .purchase_mapping_service import purchase_mapping_for_item
    from .item_state_service import load_item_state

    with shopping.SHOPPING_LIST_LOCK, plans.SHOPPING_PLAN_LOCK:
        doc = plans.load_shopping_plans()
        current = next((r for r in doc["lists"] if r["id"] == "current"), {})
        sources = [s for s in current.get("contributions", []) if s.get("kind") in ("meal", "batch")
                   and normalize_recipe_url_key(s.get("recipe_url")) == recipe_key and s.get("meal_ids")]
        if not sources:
            return
        state = load_item_state()
        def purchase(name):
            return purchase_mapping_for_item(name, state)["purchase_group_key"]

        def rebuild(source, plan):
            _, selected, _ = plans._selection({"meal_ids": source["meal_ids"]}, plan)
            if len(selected) != 1:
                return None
            rebuilt = plans._source_requirements(*selected[0], state, recipes={})
            if rebuilt["id"] != source["id"] or rebuilt["meal_ids"] != source["meal_ids"]:
                return None
            return rebuilt

        old, added = [], []
        originals = current.get("recipe_originals", {}).get(recipe_key, {}).get("meals", {})
        for source in sources:
            # Preserve a deliberately customized shopping copy or a selection
            # whose schedule or servings have since changed independently.
            if source["id"] in originals or any(row.get("original_quantity_parts") for row in source["items"]):
                continue
            try:
                previous = rebuild(source, before)
                updated = rebuild(source, after)
            except ValueError:
                # A removed meal, unresolved option or unknown yield needs review.
                continue
            if not previous or not updated or updated["servings"] != source["servings"]:
                continue
            excluded = {i["id"] for i in previous["items"]} - {i["id"] for i in source["items"]}
            old.extend(i["name"] for i in source["items"])
            source["items"] = [i for i in updated["items"] if i["id"] not in excluded]
            added.extend(i["name"] for i in source["items"])
        if not old:
            return
        items = shopping.load_items()
        owned = set(current.get("owned_item_keys", []))
        direct = ingredients.load_recipe_ingredients()
        removed = [n for n in old if purchase(n) in owned]
        # Reuse the normal ownership checks against the refreshed ledger.
        refreshed = reconcile(items, direct, {}, current, state, retired=removed, incoming=added)
        owned.update(purchase(n) for n in refreshed if n not in items and not shopping.is_section_header(n))
        owned.intersection_update(purchase(n) for n in refreshed if not shopping.is_section_header(n))
        current["owned_item_keys"] = sorted(owned)
        try:
            if refreshed != items:
                shopping.save_items(refreshed, preserve_plan_contributions=True)
            plans._save(doc)
        except Exception:
            if refreshed != items:
                shopping.save_items(items, preserve_plan_contributions=True)
            raise
        notify()
