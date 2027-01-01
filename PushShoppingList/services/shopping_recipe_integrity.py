"""Read-only checks of recipe contributions. Never replace a shopper's snapshot."""
from collections import Counter, defaultdict
from fractions import Fraction

from . import ingredient_option_service as options, recipe_quantity_service as recipes
from . import shopping_totals as totals
from .ingredient_unit_service import normalize_fraction_text, unit_registry_payload
from .shopping_projection_cache import ProjectionCache
from .recipe_url_service import normalize_recipe_url_key as recipe_key


# Reuse only identical, account-scoped calculations. Live recipes, selections
# and snapshot contents are always re-read before consulting the cache.
_checks = ProjectionCache(2 * 1024 * 1024)


def _compare(scope, recipe, parts, selections, scale, *, complete):
    return _checks.compute(scope, [recipe, parts, selections, str(scale), complete],
                           lambda: compare(recipe, parts, selections, scale, complete=complete))


def _amount(name, value, unit):
    raw = f"{value or ''} {unit or ''}".strip()
    parsed = totals._parse(raw, name)
    if not parsed:
        return totals.key(raw)
    quantity, unit = parsed
    family, scale = totals._UNITS.get(unit, (unit or "each", 1))
    return quantity * scale, family


def _line(item, recipe=None, scale=1):
    name = totals.identity(options.ingredient_name(item))
    if recipe is not None:
        qty = recipes.recipe_base_ingredient_quantity(item, recipe)
        value = recipes.scale_quantity(normalize_fraction_text(str(qty or "")), scale)
        unit = recipes.recipe_base_ingredient_unit(item, recipe)
    elif "value" in item:
        value, unit = item["value"], item.get("unit")
    else:
        value, unit = item.get("quantity"), ""
    amount = _amount(name, value, unit)
    form = totals.key(item.get("preparation") or "")
    if isinstance(amount, tuple):
        # Use the same purchased form as the totals. A cut can change the
        # contents of a cup, while slicing a whole onion preserves its count.
        form = totals._shopping_form(name, amount[1], form)
    return name, amount, totals.key(item.get("size")), totals.key(item.get("package_size")), form


def _scale(source, recipe):
    """Compare at the captured servings, independent of today's cart multiplier."""
    try:
        base = recipes.parse_quantity_fraction(str(recipes.recipe_base_servings(recipe) or ""))
        servings = recipes.parse_quantity_fraction(str(source.get("servings") or ""))
        if base and servings and base > 0 and servings > 0:
            return servings / base
        factor = Fraction(str(source.get("shopping_scale") or ""))
        if factor > 0:
            return factor
    except (ValueError, ZeroDivisionError):
        pass
    return None


def _differences(expected, actual):
    # A multiset preserves repeated ingredients, even when two amounts are equal.
    missing = Counter(k[0] for k in (expected - actual).elements())
    extra = Counter(k[0] for k in (actual - expected).elements())
    changed = missing & extra
    for label, foods in (("Different amount or preparation", changed),
                         ("Only in recipe", missing - changed), ("Extra on list", extra - changed)):
        if foods:
            yield label + " · " + ", ".join(
                f"{name} × {count}" if count > 1 else name for name, count in sorted(foods.items()))


def compare(recipe, parts, selections, scale, *, complete):
    """Validate against the original's chosen components, not purchase-group labels."""
    groups = options.ingredient_requirements(recipe)
    if not groups:
        return ["Recipe ingredients unavailable for comparison."]
    expected, actual, notes = Counter(), Counter(), []
    by_id = {g["id"]: g for g in groups}
    present = set()
    chosen = dict(selections)
    for part in parts:
        actual[_line(part)] += 1
        ref = part.get("editor") or {}
        ids = list(part.get("choice") or []) + [None] * 4
        req = ref.get("requirement") or ids[1] or ids[0]
        option = ref.get("option") or ids[2] or ids[3]
        if req:
            present.add(req)
            if req not in by_id:
                notes.append("An ingredient is no longer linked to the same recipe requirement.")
            if option:
                if chosen.setdefault(req, option) != option:
                    notes.append("The shopping list and recipe use different options.")
    for group in groups:
        key = group["id"]
        # Planner snapshots may deliberately exclude ingredients. Validate
        # captured choices without asserting that every recipe row was ordered.
        if not complete and key not in present:
            continue
        selected = chosen.get(key) or group["default_option_id"]
        if not selected and not group["selection_required"] and group["options"]:
            selected = group["options"][0]["id"]
        option = next((o for o in group["options"] if o["id"] == selected), None)
        if not option:
            notes.append(f"Check the selected option for {group['label']}.")
            continue
        warning = options.choice_component_warning([group], {key: selected})
        if warning:
            notes.append(warning)
        for item in option["items"]:
            if item.get("optional") and key not in present and key not in selections:
                continue
            expected[_line(item, recipe, scale)] += 1
    return list(dict.fromkeys(notes + list(_differences(expected, actual))))


def _entry(name, notes):
    return {"recipe": name or "Recipe", "details": notes}


def _snapshot_parts(source):
    for item in source.get("items", []):
        parts = item.get("quantity_parts") or []
        components = item.get("components") or []
        for i, part in enumerate(parts):
            # Older snapshots kept the full preparation on the component and
            # only the purchasing qualifier on the quantity. Never borrow it
            # across an ambiguous mapping or replace a measured amount.
            if len(parts) == len(components) and not part.get("preparation"):
                component = components[i]
                if totals.identity(options.ingredient_name(component)) == totals.identity(options.ingredient_name(part)):
                    part = dict(part, preparation=component.get("preparation"))
            yield part


def saved_checks(records, *, originals=None):
    """One account-local lookup for all saved lists. No writes or remote requests."""
    linked = [(r["id"], source) for r in records if r["id"] != "current"
              for source in r.get("contributions", []) if source.get("recipe_url")
              and not source.get("added_by_user")]
    if not linked:
        return {}
    if originals is None:
        originals = recipes.load_saved_recipe_outputs({recipe_key(s["recipe_url"]) for _, s in linked})
    scope = _checks.scope(unit_registry_payload())
    issues = defaultdict(list)
    for list_id, source in linked:
        key = recipe_key(source["recipe_url"])
        original = originals.get(key)
        parts = list(_snapshot_parts(source))
        if not original:
            notes = ["The linked recipe is unavailable. Check the saved amounts."]
        elif not parts or any(not i.get("quantity_parts") for i in source.get("items", [])):
            notes = ["This copy lacks ingredient details. Check the saved amounts."]
        else:
            scale = _scale(source, original)
            if not scale:
                notes = ["Check the recipe yield and saved servings."]
            else:
                complete = bool(source.get("direct_snapshot") and source.get("shopping_scale"))
                notes = _compare(scope, original, parts, {}, scale, complete=complete)
        if notes:
            issues[list_id].append(_entry(source.get("recipe_name"), notes))
    return dict(issues)


def current_checks(inputs, originals, selections, scales):
    """Use the exact cart inputs and the original recipes already read for this request."""
    grouped = defaultdict(list)
    for sources in inputs.values():
        for part in sources:
            if part.get("editor") and part.get("url") and not part.get("meal_plan_source_id"):
                grouped[recipe_key(part["url"])].append(part)
    scope = _checks.scope(unit_registry_payload())
    issues = []
    for key, parts in grouped.items():
        original = originals.get(key)
        if not original:
            continue
        scale = scales.get(key, (None, None))[1] or 1
        notes = _compare(scope, original, parts, selections.get(key, {}), scale, complete=True)
        if notes:
            issues.append(_entry(parts[0].get("label"), notes))
    return issues
