"""Convert a saved nutrition reference to one serving and one unscaled recipe."""
import re
from decimal import Decimal


_COUNT = re.compile(r"(?:serves\s+)?(\d+(?:\.\d+)?)\s*(?:servings?|portions?|people)?", re.I)
_WEIGHT = re.compile(r"(\d+(?:\.\d+)?)\s*(g|grams?|kg|kilograms?)", re.I)
_NAMED_PORTION = re.compile(r"per (?:1 )?(slice|bowl|glass|cookie|piece|muffin|sandwich|cup)")
_PER_SERVING = {"per serving", "per portion", "per 1 serving", "per 1 portion",
                "1 serving", "one serving", "one portion", "1 portion"}
PORTION_WEIGHTS = ("serving_weight_g", "serving_size_g", "serving_weight", "serving_size")
RECIPE_WEIGHTS = ("total_weight_g", "recipe_weight_g", "total_weight", "recipe_weight")


def serving_count(value):
    match = _COUNT.fullmatch(str(value or "").strip())
    return (Decimal(match[1]) or None) if match else None


def _grams(value):
    match = _WEIGHT.fullmatch(str(value or "").strip())
    if match:
        return Decimal(match[1]) * (1000 if match[2].lower().startswith("k") else 1) or None


def _weight(recipe, keys):
    nutrition = recipe.get("nutrition")
    for source in (recipe, nutrition if isinstance(nutrition, dict) else {}):
        for key in keys:
            value = str(source.get(key) or "").strip()
            weight = _grams(value + " g" if key.endswith("_g") else value)
            if weight:
                return weight


def _basis_label(basis):
    label = " ".join(str(basis or "").lower().replace("_", " ").split())
    return label.removeprefix("estimated ").removesuffix(" (estimated)")


def is_portion_basis(basis):
    """A menu estimate can refer to a single named portion without a batch yield."""
    label = _basis_label(basis)
    return label in _PER_SERVING or bool(_NAMED_PORTION.fullmatch(label))


def nutrition_factors(recipe, basis, base_servings):
    """Return the source mode and available display factors. Absent means unknown."""
    count = serving_count(base_servings)
    label = _basis_label(basis)
    if label in _PER_SERVING:
        return "per_serving", {"per_serving": Decimal(1), **({"whole_recipe": count} if count else {})}
    if re.fullmatch(r"(?:per |for (?:the )?)?(?:whole|full|entire|total) recipe", label):
        return "whole_recipe", {"whole_recipe": Decimal(1), **({"per_serving": 1 / count} if count else {})}

    # A named portion can only be matched to a yield expressed in that unit.
    unit = _NAMED_PORTION.fullmatch(label)
    if unit:
        plural = unit[1] + ("es" if unit[1].endswith(("s", "ch")) else "s")
        match = re.fullmatch(rf"(\d+(?:\.\d+)?)\s+(?:{unit[1]}|{plural})", str(base_servings).strip(), re.I)
        if match and Decimal(match[1]) > 0:
            return "per_serving", {"per_serving": Decimal(1), "whole_recipe": Decimal(match[1])}

    reference = _grams(label.removeprefix("per "))
    if not reference:
        return None, {}
    portion = _weight(recipe, PORTION_WEIGHTS)
    whole = _weight(recipe, RECIPE_WEIGHTS)
    if not whole:
        whole = _grams(base_servings)
    if portion and whole and count and portion * count != whole:
        return None, {}
    if count and (portion or whole):
        portion = portion or whole / count
        whole = whole or portion * count
    factors = {}
    if portion:
        factors["per_serving"] = portion / reference
    if whole:
        factors["whole_recipe"] = whole / reference
    return ("per_weight" if factors else None), factors
