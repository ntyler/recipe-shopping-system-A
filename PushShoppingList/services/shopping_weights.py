"""Ingredient-specific shopping weights. Only the physical unit conversions are exact."""
from fractions import Fraction

from .purchase_mapping_service import normalize_item_key as key
from .recipe_ingredient_totals import _UNITS
from .recipe_quantity_service import format_fraction

# US kitchen measures and avoirdupois weights in ml and g. Share these with pantry
# allocation so that an ounce of mass is never treated as a fluid ounce.
BASE = {0: ("volume", Fraction("4.92892159375")), 1: ("mass", Fraction("28.349523125")),
        2: ("mass", 1), 3: ("volume", 1)}


def measure(unit):
    family, ratio = _UNITS.get(unit, (unit, 1))
    dimension, scale = BASE.get(family, (family, 1))
    return dimension, Fraction(ratio * scale)


CUP_ML = measure("cup")[1]
BAKING = dict(label="King Arthur Baking", url="https://www.kingarthurbaking.com/learn/ingredient-weight-chart")
MILK = dict(label="USDA", url="https://www.ars.usda.gov/ARSUserFiles/80400530/pdf/portion.pdf#page=232")
OIL = dict(label="USDA", url="https://www.ars.usda.gov/ARSUserFiles/80400530/pdf/8586/csfii85_4days_codebook.pdf#page=717")
WATER = dict(label="USGS", url="https://www.usgs.gov/water-science-school/science/water-density")

BUTTER = {"butter", "salted butter", "unsalted butter"}
BROWN = {"brown sugar", "light brown sugar", "dark brown sugar"}
POWDERED = {"powdered sugar", "confectioners sugar", "confectioners' sugar"}
# Exact ingredient names only. The cited chart includes some smaller portions.
# Keep those multipliers visible so the basis for each US cup can be audited.
GRAMS_PER_CUP = {
    **dict.fromkeys(BUTTER, 2 * 113),
    "all-purpose flour": 120, "all purpose flour": 120, "bread flour": 120,
    "whole wheat flour": 113, "almond flour": 96, "oat flour": 92,
    "coconut flour": 128, "pastry flour": 106, "self-rising flour": 113,
    "cornstarch": 4 * 28, "unsweetened cocoa powder": 2 * 42,
    "granulated sugar": 198, "white granulated sugar": 198, "granulated white sugar": 198,
    **dict.fromkeys(POWDERED, 113), **dict.fromkeys(BROWN, 213),
    "packed brown sugar": 213, "coconut sugar": 2 * 77,
    "baking powder": 48 * 4, "baking soda": 96 * 3, "table salt": 16 * 18,
    "honey": 16 * 21, "maple syrup": 2 * 156, "molasses": 4 * 85,
    "peanut butter": 2 * 135, "almond butter": 4 * 68,
    "chocolate chips": 170, "mini chocolate chips": 177, "white chocolate chips": 170,
    "old-fashioned oats": 89, "quick-cooking oats": 89,
    "ricotta cheese": 227, "mascarpone cheese": 227, "cottage cheese": 2 * 113,
    "grated parmesan": 2 * 50, "grated parmesan cheese": 2 * 50,
    "grated cheddar cheese": 113, "grated mozzarella cheese": 113,
    "whole milk": 244, "2% milk": 244, "1% milk": 244,
    "olive oil": 216, "extra virgin olive oil": 216, "extra-virgin olive oil": 216,
    "sesame oil": 16 * Fraction("13.6"),
    "water": CUP_ML,  # approximately 1 g/ml, only for liquid water
}
REFERENCES = {
    "whole milk": MILK, "2% milk": MILK, "1% milk": MILK,
    "olive oil": OIL, "extra virgin olive oil": OIL, "extra-virgin olive oil": OIL,
    "water": WATER,
    "sesame oil": dict(label="USDA", url="https://www.nal.usda.gov/sites/default/files/page-files/Total_Fat.pdf#page=4"),
}


def _compatible(name, prep, dimension):
    if name in BROWN and dimension == "volume":
        return prep == "packed"
    if prep in ("", "divided"):
        return True
    if name in BUTTER:
        return prep in ("softened", "melted", "cold", "chilled", "room temperature", "at room temperature") or (
            name == "unsalted butter" and prep == "unsalted")
    if name in POWDERED:
        return prep == "unsifted"
    return name in BROWN and prep == "packed"


def compatible_source(name, source, dimension):
    """A weight only applies to the same ingredient in a documented form."""
    if any(source.get(k) and key(source[k]) != name
           for k in ("ingredient", "purchasable_item", "purchase_group")):
        return False
    if any(source.get(k) for k in ("size", "package_size", "variant", "purchase", "missing", "form",
                                    "unit_review_required", "inferred", "manual", "amount_unspecified")):
        return False
    return _compatible(name, key(source.get("preparation")).rstrip("."), dimension)


def mixed_weight(name, parts):
    """Return volume in US cups and existing mass in grams, or decline the entire row."""
    if name not in GRAMS_PER_CUP:
        return None
    cups = grams = Fraction()
    for source, amount, unit in parts:
        dimension, scale = measure(unit)
        if not compatible_source(name, source, dimension):
            return None
        if dimension == "volume":
            cups += amount * scale / CUP_ML
        elif dimension == "mass":
            grams += amount * scale
        else:
            return None
    if grams and cups:
        return cups, grams
    return None


def number(value):
    # Round only for display and editable suggestions. Do not show a small
    # positive requirement as zero or return an unparseable scientific notation.
    rounded = f"{float(value):.2f}".rstrip("0").rstrip(".")
    return rounded if rounded != "0" else format_fraction(value)


def estimate(name, parts):
    amounts = mixed_weight(name, parts)
    if not amounts:
        return None
    cups, grams = amounts
    rate = GRAMS_PER_CUP[name]
    total = cups * rate + grams
    if not 0 < total <= 1_000_000:
        return None
    qualifier = " packed" if name in BROWN else " unsifted" if name in POWDERED else ""
    if name == "water":
        explanation = (f"{number(cups * CUP_ML)} ml at about 1 g per ml + {number(grams)} g already weighed.")
    elif cups.denominator <= 64:
        # A tablespoon is 1/16 cup. Showing 0.06 cup would imply the wrong sum.
        volume = f"{format_fraction(cups)} US cup{'s' if cups > 1 else ''}{qualifier}"
        explanation = (f"{volume} × {number(rate)} g per cup + {number(grams)} g already weighed. "
                       "Cup weights can vary.")
    else:
        explanation = (f"At {number(rate)} g per{qualifier} US cup, the measured volume adds about "
                       f"{number(cups * rate)} g to the {number(grams)} g already weighed.")
    return dict(status="estimated", method="ingredient_weight", display=f"≈ {number(total)} g",
                measurement=dict(amount=str(total), unit="gram"), entry=f"{number(total)} gram",
                grams_per_cup=str(rate), explanation=explanation, references=[REFERENCES.get(name, BAKING).copy()])
