"""Review and apply count units to saved recipes, separately from shopping overrides."""
from collections import defaultdict
from copy import deepcopy
import logging
import uuid

from flask import current_app
from itsdangerous import BadData, URLSafeTimedSerializer

from . import ingredient_count_service as counts
from . import recipe_edit_service as editor
from . import recipe_quantity_service as scaling
from . import shopping_workspace as workspace
from .ingredient_option_service import resolve_ingredient_requirements
from .recipe_ingredient_service import ingredient_detail_records, load_recipe_ingredients, save_recipe_ingredients
from .recipe_url_service import load_recipe_urls
from .shopping_list_service import SHOPPING_LIST_LOCK

LOGGER = logging.getLogger(__name__)


def _signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="recipe-count-review-v1")


def _scope(rows):
    if rows is None:
        # Include saved recipes even if they have no current shopping entries.
        urls = list(load_recipe_urls())
        urls.extend(r["source_url"] for r in editor.recipe_output_index().values()
                    if isinstance(r, dict) and r.get("source_url"))
        return {editor.normalize_recipe_url_key(url): (url, None) for url in urls if url}
    result = {}
    for row in rows.values():
        for source in row.get("sources", []):
            ref = source.get("editor")
            url = source.get("url")
            if not url or not ref or source.get("kind") in {"manual", "meal_plan"} or source.get("snapshot"):
                continue
            _, refs = result.setdefault(editor.normalize_recipe_url_key(url), (url, set()))
            refs.add((ref["requirement"], ref["option"], ref["component"]))
    return result


def _load(url):
    data = editor.load_recipe_output_metadata(url)
    if not data:
        return None
    # Never edit from a fallback projection when authoritative rows cannot load.
    return editor.recipe_ingredient_requirement_service.recipe_data_with_sql_requirements(url, data)


def _title(recipe):
    return recipe.get("recipe_title") or recipe.get("display_name") or "Untitled recipe"


def _item_id(url, revision, index, ref, item):
    return workspace.key(url, revision, index, ref, item.get("ingredient"), item.get("quantity"),
                         item.get("base_quantity"), item.get("preparation"))


def _review(scope, context):
    items, eligible, unavailable = [], {}, 0
    for url, refs in scope.values():
        try:
            recipe = _load(url)
            if not recipe:
                unavailable += 1
                continue
            revision = editor.recipe_edit_revision(recipe)
            for i, (ref, _, item) in enumerate(counts.occurrences(recipe)):
                if refs is not None and ref not in refs:
                    continue
                kind = counts.classify(item)
                if not kind:
                    continue
                identifier = _item_id(url, revision, i, ref, item)
                if kind == "safe":
                    eligible[identifier] = url
                items.append(dict(id=identifier, kind=kind, recipe=_title(recipe), url=url,
                                  ingredient_id=item.get("ingredient_id") or item.get("master_ingredient_id"),
                                  name=item.get("ingredient") or item.get("name") or "Ingredient",
                                  amount=item.get("quantity") or item.get("base_quantity") or item.get("recipe_qty"),
                                  unit=item.get("unit") or item.get("base_unit") or item.get("unit_raw"),
                                  preparation=item.get("preparation")))
        except Exception:
            LOGGER.exception("Skipped an unreadable recipe during count review")
            unavailable += 1
    return dict(items=items, unavailable=unavailable,
                token=_signer().dumps(["apply", context, eligible]) if eligible else None)


def _sync(updated):
    # Update only existing shopping projections. Never add an inactive recipe,
    # replace a shopping preview, adjust a multiplier or request AI scaling.
    with SHOPPING_LIST_LOCK:
        data = load_recipe_ingredients()
        changed = False
        for url, recipe in updated.items():
            record = data.get(editor.normalize_recipe_url_key(url))
            if not record or isinstance(record.get("shopping_preview_recipe"), dict):
                continue
            scale = scaling.effective_recipe_quantity(record.get("quantity") or 1, recipe, record)
            selected = scaling.load_recipe_option_selections(url)
            scaled = scaling.calculate_scaled_values_locally(recipe, scale, selected)
            resolved = resolve_ingredient_requirements(recipe, selected)["items"]
            record.update(scaled_ingredients=scaled["ingredients"], scaled_servings=scaled["servings"],
                          scaling_model=scaling.RECIPE_SCALING_MODEL,
                          ingredient_details=ingredient_detail_records(ingredients=resolved))
            changed = True
        if changed:
            save_recipe_ingredients(data)


def _write_recipe(url, refs, selected, undo):
    with editor._RECIPE_OUTPUT_WRITE_LOCK:
        recipe = _load(url)
        if not recipe:
            raise workspace.Changed("Recipe unavailable.")
        revision = editor.recipe_edit_revision(recipe)
        draft = deepcopy(recipe)
        before = []
        if undo and undo["revision"] != revision:
            raise workspace.Changed("This recipe has changed since the bulk edit.")
        restore = {i: (name, old) for i, name, old in undo["before"]} if undo else {}
        for i, (ref, row, item) in enumerate(counts.occurrences(draft)):
            if undo:
                if i not in restore:
                    continue
                name, old = restore[i]
                if item.get("ingredient") != name or item.get("unit") != "each":
                    raise workspace.Changed("This ingredient has changed.")
                for key in counts.UNIT_FIELDS:
                    row.pop(key, None)
                row.update(old)
                before.append(i)
            else:
                if refs is not None and ref not in refs:
                    continue
                if _item_id(url, revision, i, ref, item) not in selected or counts.classify(item) != "safe":
                    continue
                old = {k: row[k] for k in counts.UNIT_FIELDS if k in row}
                before.append([i, item.get("ingredient"), old])
                counts.set_each(row)
        if not before or len(before) != (len(restore) if undo else len(selected)):
            raise workspace.Changed("The recipe changed. Check the new quantities.")
        draft["_editor_version"] = uuid.uuid4().hex
        draft["updated_at"] = editor.now_iso()
        saved = editor.save_recipe_output_with_requirements(url, draft, previous_recipe_data=recipe)
        return saved, dict(revision=editor.recipe_edit_revision(saved), before=before)


def handle(viewer, body, rows):
    scope_name = body.get("scope")
    if scope_name not in ("list", "library"):
        raise ValueError("Choose your shopping list or recipe library.")
    context = [viewer, body["list"], scope_name]
    action = body["action"]
    scope = _scope(rows)
    if action == "unit_review":
        return _review(scope, context)
    undo = action == "unit_undo"
    try:
        operation, owner, payload = _signer().loads(str(body.get("token") or ""), max_age=86400 if undo else 1800)
    except BadData as exc:
        raise workspace.Changed("The correction session expired. Review missing units again.") from exc
    if owner != context or operation != ("undo" if undo else "apply"):
        raise workspace.Changed("These corrections belong to a different review.")
    targets = defaultdict(set)
    if undo:
        targets = dict.fromkeys(payload)
    else:
        selected = body.get("selected")
        if not isinstance(selected, list) or not selected or any(
                not isinstance(key, str) or key not in payload for key in selected):
            raise ValueError("Select only reviewed countable ingredients.")
        for key in selected:
            targets[payload[key]].add(key)
    updated, failed, undo_data = {}, [], {}
    count = 0
    for url, selected in targets.items():
        try:
            entry = scope.get(editor.normalize_recipe_url_key(url))
            if not entry:
                raise workspace.Changed("This recipe is no longer available here.")
            saved, change = _write_recipe(url, entry[1], selected, payload[url] if undo else None)
            updated[url] = saved
            count += len(change["before"])
            if not undo:
                undo_data[url] = change
        except workspace.Changed:
            failed.append(url)
        except Exception:
            LOGGER.exception("Could not update count units for a recipe")
            failed.append(url)
    warning = ""
    if updated:
        try:
            _sync(updated)
        except Exception:
            LOGGER.exception("Saved count units but failed to refresh shopping metadata")
            warning = "Recipe updates saved. Shopping quantities could not be refreshed."
    if undo:
        undo_data = {url: payload[url] for url in failed}
    return dict(count=count, changed=list(updated), failed=failed, warning=warning,
                undo=_signer().dumps(["undo", context, undo_data]) if undo_data else None)

