"""Move one shopping amount, with a separately reviewed pair of recipe edits."""
from copy import deepcopy
from fractions import Fraction
from uuid import uuid4

from . import recipe_edit_service as editor, shopping_totals as totals, shopping_workspace as shop
from .recipe_url_service import normalize_recipe_url_key as recipe_key
from .shopping_link_repair import _check_duplicate
from .shopping_recipe_correction import _change


def destinations(snapshot, part, name):
    source = recipe_key(part["url"])
    recipes = {}
    for group in snapshot["groups"]:
        for p in group["parts"]:
            if p["manual"] or not p.get("url") or recipe_key(p["url"]) == source:
                continue
            info = snapshot["recipe_servings"].get(p["url"], {})
            dest = recipes.setdefault(recipe_key(p["url"]), dict(
                url=p["url"], label=p["label"].removeprefix("Meal plan: "),
                servings=info.get("servings"), scale=info.get("scale", 1),
                duplicate=False, planned=False))
            if totals.identity(p["member"]) == totals.identity(name):
                dest["duplicate"] = True
            if p.get("origin") and not p.get("recipe_extra"):
                dest["planned"] = True
                dest.setdefault("origin", p["origin"])
    return sorted(recipes.values(), key=lambda r: r["label"].casefold())


def protect_meals(record, snapshot, source, destination):
    """Keep scheduled servings from regenerating additional copies on recipe sync."""
    from .shopping_recipe_reset import remember
    if record["id"] == "current":
        for url in (source, destination):
            meals = [p for g in snapshot["groups"] for p in g["parts"]
                     if p.get("origin") and p.get("url") and recipe_key(p["url"]) == recipe_key(url)]
            remember(record, recipe_key(url), meals, {})


def attach(record, part, name, row, item, target):
    """Reuse the original shopping line. Do not add servings or a standalone copy."""
    if record["id"] == "current":
        key = recipe_key(target["url"])
        uid = shop.key("recipe-extra", key)
        dest = next((c for c in record["contributions"] if c["id"] == uid), None)
        if not dest:
            dest = dict(id=uid, recipe_extra=True, recipe_url=target["url"],
                        recipe_name=target["label"], items=[], servings=target["servings"],
                        shopping_scale=target["scale"])
            record["contributions"].append(dest)
        entry = dict(id=shop.key("recipe-item", key, totals.identity(name)), name=name,
                     quantity=part["quantity"], section=(item or {}).get("section") or row.get("section") or "MISC")
        for field in ("quantity_parts", "notes", "amount_unspecified"):
            if item and field in item:
                entry[field] = item[field]
        if not entry["quantity"]:
            entry["amount_unspecified"] = True
    else:
        dest = next(c for c in record["contributions"] if c["id"] == target["origin"])
        entry = item
    if any(i["id"] == entry["id"] or totals.identity(i["name"]) == totals.identity(name) for i in dest["items"]):
        raise ValueError("This recipe already includes that ingredient.")
    dest["items"].append(entry)
    checks = record.get("source_checks", {})
    if part["id"] in checks:
        checks[shop.key("contribution", dest["id"], entry["id"])] = checks.pop(part["id"])


def prepare(part, name, target, line, revision):
    """Build the exact pair shown in the preview, exclusively from server data."""
    src, dst = part["url"], target["url"]
    original, destination = editor.load_recipe_output(src), editor.load_recipe_output(dst)
    if not original or editor.recipe_edit_revision(original) != revision:
        raise shop.Changed("The original recipe changed. Reopen the item.")
    if not destination or not isinstance(destination.get("ingredients"), list):
        raise ValueError("The destination recipe is unavailable. You can still move the shopping item.")
    if recipe_key(original.get("source_url") or src) == recipe_key(destination.get("source_url") or dst):
        raise ValueError("Choose a different saved recipe.")
    _check_duplicate(destination, line["name"])
    if name != line["name"]:
        _check_duplicate(destination, name)
    ingredient = deepcopy(original["ingredients"][line["parent"]])
    for field in ("recipe_ingredient_id", "recipeIngredientId", "ingredient_requirement_id",
                  "ingredientRequirementId", "row_id", "id", "requirement_id", "option_id"):
        ingredient.pop(field, None)
    amount, unit = line["amount"], line["unit"]
    pair = totals._parse(part["quantity"], name)
    # A planned meal has no single batch multiplier. For snapshots keep the
    # saved line intact and show both amounts separately before confirmation.
    scaled = bool(pair and not target["planned"])
    if scaled:
        amount = totals.format_fraction(pair[0] / Fraction(str(target["scale"])))
        unit = pair[1] or "each"
        ingredient.update(_change(ingredient, line, dict(amount=amount, unit=unit, preparation=line["preparation"])))
        ingredient.pop("original_text", None)
    changed = [deepcopy(destination), deepcopy(original)]
    changed[0]["ingredients"].append(ingredient)
    del changed[1]["ingredients"][line["parent"]]
    confirmation = shop.key(src, dst, line, revision, editor.recipe_edit_revision(destination),
                            original["ingredients"], destination["ingredients"], amount, unit)
    return dict(urls=[dst, src], originals=[destination, original], changed=changed,
                preview=dict(confirmation=confirmation, amount=amount, unit=unit, scaled=scaled))


def save_both(change):
    """Caller holds the editor and shopping locks. Publish derived data only after both saves."""
    index = editor.load_recipe_ingredients()
    writes = []
    for url, old, new in zip(change["urls"], change["originals"], change["changed"]):
        quantity = editor.normalize_recipe_quantity(index.get(recipe_key(url), {}).get("quantity", 1))
        previous = editor.resolved_recipe_shopping_item_names(old)
        new.update(updated_at=editor.now_iso(), _editor_version=uuid4().hex)
        writes.append((url, old, new, quantity, previous))
    saved = []
    try:
        for url, old, new, _, _ in writes:
            saved.append(editor.save_recipe_output_with_requirements(url, new, previous_recipe_data=old))
    except Exception:
        # The editor compensates the failed write. Restore the first recipe
        # too, before the caller restores the original shopping document.
        if saved:
            url, old = writes[0][:2]
            editor.save_recipe_output_with_requirements(url, old, previous_recipe_data=saved[0])
        raise
    warnings = []
    for (url, _, _, quantity, previous), recipe in zip(writes, saved):
        warnings.extend(editor._sync_ingredient_change(url, quantity, recipe, previous))
    return warnings


def use_saved_amount(part, target, row, name):
    """Let future edits follow the saved line when it supplies the exact moved amount.

    Shopping subsets and frozen snapshots may omit the new ingredient. Test
    the regenerated list in memory before dropping the shopping-only copy.
    """
    from . import history_workspaces as history, shopping_selection as selection
    from .shopping_estimates import _rows, decision
    before = history.read_shopping()
    doc = history._unproject(deepcopy(before["plans"]))
    record = next(r for r in doc["lists"] if r["id"] == "current")
    key, identity = recipe_key(target["url"]), totals.identity(name)
    uid, item_id = shop.key("recipe-extra", key), shop.key("recipe-item", key, identity)
    extra = next(c for c in record["contributions"] if c["id"] == uid)
    extra["items"] = [i for i in extra["items"] if i["id"] != item_id]
    if not extra["items"]:
        record["contributions"].remove(extra)
    edits = record["shopping_source_edits"]
    edits.pop(selection._excluded_item(key, name), None)
    edits.pop(selection._excluded_item(recipe_key(part["url"]), part["member"]), None)
    inputs = {}
    qid = row.get("quantity_id")
    updated = _rows("current", doc, only=qid, inputs=inputs).get(qid)
    if not updated:
        return
    sources = [p for p in selection._parts(updated, inputs[id(updated)], record)
               if p.get("url") and totals.identity(p["member"]) == identity]
    matches = [p for p in sources if recipe_key(p["url"]) == key]
    if len(matches) != 1 or any(recipe_key(p["url"]) == recipe_key(part["url"]) for p in sources):
        return
    quantity = matches[0]["quantity"]
    if quantity != part["quantity"]:
        expected = totals._parse(part["quantity"], name)
        if not expected or totals._parse(quantity, name) != expected:
            return
    checks = record.get("source_checks", {})
    old_id = shop.key("contribution", uid, item_id)
    if old_id in checks:
        checks[matches[0]["id"]] = checks.pop(old_id)
    if row.get("calculated"):
        decisions = doc["quantity_decisions"]["current"]
        decisions[qid] = decision(updated, decisions[qid]["primary"])
    history._save_shopping(before, dict(before, plans=history._project(doc)))
