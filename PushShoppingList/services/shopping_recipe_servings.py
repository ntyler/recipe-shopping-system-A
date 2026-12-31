"""Scale a recipe's current shopping demand without changing saved meals or recipes."""
from collections import defaultdict
from fractions import Fraction
import math
import re

from . import meal_plan_shopping_service as plans, recipe_quantity_service as quantities
from . import recipe_url_service as urls, shopping_workspace as shop
from .ingredient_unit_service import display_unit, normalize_fraction_text
from .meal_plan_service import normalize_positive_servings


def serving_index(inputs, record, scales, changes=None):
    """Count a direct addition once and each linked meal once, across all ingredients."""
    groups = defaultdict(list)
    for sources in inputs.values():
        for source in sources:
            if source.get("url") and not source.get("manual") and not source.get("addition"):
                groups[urls.normalize_recipe_url_key(source["url"])].append(source)
    meals = {c["id"]: c for c in record.get("contributions", [])}
    result = {}
    for key, sources in groups.items():
        original = record.get("recipe_originals", {}).get(key, {})
        # Removing a meal's last ingredient must not reduce the selected yield
        # while the same recipe still has other items in this cart.
        saved = original.get("meals", {})
        # Shopping-only ingredients share the recipe's servings. Their own
        # count is needed only if all the original ingredients were removed.
        origins = {s.get("meal_plan_source_id") for s in sources if not s.get("recipe_extra")}
        origins.update(saved)
        if original.get("direct") and key in scales:
            origins.add(None)
        if not origins:
            origins = {sources[0]["meal_plan_source_id"]}
        direct = None in origins
        origins.discard(None)
        base, scale = scales.get(key, (None, 1)) if direct else (None, None)
        portions = [meals.get(origin, saved.get(origin, {})).get("servings") for origin in sorted(origins)]
        # Old recipe baselines can fill gaps in a meal snapshot. Only an
        # explicit cart addition represents extra servings alongside that meal.
        if direct and (not origins or original.get("explicit") or any(s.get("direct") for s in sources)):
            portions.append(base * scale if base else None)
        try:
            count = float(f"{math.fsum(normalize_positive_servings(n) for n in portions):.12g}")
        except (ValueError, OverflowError):
            count = None
        # When the recipe has no single numeric yield, offer the same multiplier
        # as the recipe library rather than guessing a serving size.
        multiplier = scale if direct else meals.get(min(origins), saved.get(min(origins), {})).get("shopping_scale", 1)
        differences = (changes or {}).get(key, [])
        version = shop.key(key, base, scale, portions, sources, multiplier, original, differences)
        info = dict(servings=count, scale=multiplier, version=version, changes=differences)
        for source in sources:
            result[source["url"]] = info
    return result


_NUMBER = r"(?:\d+\s+\d+/\d+|\d+/\d+|\d+(?:\.\d+)?)"
_MEASURE = re.compile(rf"^({_NUMBER}(?:\s*(?:-|to)\s*{_NUMBER})?)\s*([^\d/]*)$")


def _scale_text(text, factor):
    """Older plan rows and list-only corrections may have no structured parts."""
    values = []
    for part in str(text or "").split(" + "):
        match = _MEASURE.fullmatch(normalize_fraction_text(part).strip())
        if match:
            amount = quantities.scale_quantity(match[1], factor)
            number = quantities.parse_quantity_fraction(amount)
            unit = display_unit(match[2], "1" if number and number < 1 else amount)
            part = f"{amount} {unit}".strip()
        values.append(part)
    return " + ".join(values)


def _scale_meal(meal, factor, unknown_yield):
    portions = urls.normalize_recipe_quantity(meal.get("servings"), default=None)
    if portions:
        meal["servings"] = float(Fraction(str(portions)) * factor)
    if unknown_yield:
        meal["shopping_scale"] = float(Fraction(str(meal.get("shopping_scale", 1))) * factor)
    for item in meal["items"]:
        parts = item.get("quantity_parts")
        if not parts:
            item["quantity"] = _scale_text(item["quantity"], factor)
            continue
        values = []
        for part in parts:
            if "value" in part:
                value = quantities.scale_quantity(normalize_fraction_text(part["value"]), factor)
                part["value"] = value
                part["quantity"] = quantities.format_quantity_display(value, part.get("unit"))
            else:
                part["quantity"] = _scale_text(part.get("quantity"), factor)
            values.append(part["quantity"])
        item["quantity"] = plans._quantity_sum(values)


def rescale(body, info, matched, record, prior):
    """Stage only this recipe's contributions. The caller commits them together."""
    if not info or body.get("version") != info["version"]:
        raise shop.Changed("This recipe changed. Check the current servings and try again.")
    unknown_yield = info["servings"] is None
    field = "scale" if unknown_yield else "servings"
    target = normalize_positive_servings(body.get(field), field.capitalize())
    factor = Fraction(str(target)) / Fraction(str(info[field]))
    if factor == 1:
        raise ValueError("Choose a different amount.")
    if factor > 1000 or (unknown_yield and target > 1000):
        raise ValueError("Choose a smaller recipe scale (up to 1000×).")
    origins = {p.get("origin") for p in matched}
    key = urls.normalize_recipe_url_key(matched[0]["url"])
    original = record.get("recipe_originals", {}).get(key, {})
    for meal in original.get("meals", {}).values():
        _scale_meal(meal, factor, unknown_yield)
    for meal in record["contributions"]:
        if meal["id"] in origins:
            _scale_meal(meal, factor, unknown_yield)
    url = next((p["url"] for p in matched if not p.get("origin")), original.get("direct"))
    if not url:
        return None

    from .recipe_edit_service import load_recipe_output, saved_recipe_shopping_selections
    snapshot = prior.get("shopping_preview_recipe")
    recipe = snapshot or load_recipe_output(url)
    if not recipe:
        raise shop.Changed("The original recipe is unavailable. Reopen your shopping list.")
    scale = float(Fraction(str(info["scale"])) * factor)
    if not 0 < scale <= 1000:
        raise ValueError("Choose a recipe scale above zero and at most 1000×.")
    choices = {} if snapshot else saved_recipe_shopping_selections(recipe)
    scaled = quantities.calculate_scaled_values_locally(recipe, scale, choices)
    for part in matched:
        edit = record.get("shopping_source_edits", {}).get(part["id"])
        if edit and edit.get("quantity"):
            edit["quantity"] = _scale_text(edit["quantity"], factor)
    return dict(prior, url=url, quantity=scale, scaled_servings=scaled["servings"],
                scaled_ingredients=scaled["ingredients"], scaling_model=quantities.RECIPE_SCALING_MODEL)
