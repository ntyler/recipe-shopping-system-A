"""Conservative count inference shared by imports and explicit library cleanup."""
from copy import deepcopy
from fractions import Fraction
import re

from .ingredient_option_service import (
    SUBSTITUTION_FIELDS, grouped_substitution_rows, original_option_id, requirement_id,
)
from .ingredient_unit_service import canonical_unit, normalize_fraction_text


# Only unambiguous individual groceries. Never classify by the last word alone
# (e.g. "can of tomatoes") or by a shopping alias (lemon juice vs. lemon).
_COUNT = re.compile(
    r"(?:(?:fresh|ripe|whole|large|medium|small|extra large|organic|raw) )*"
    r"(?:(?:(?:red|yellow|white|sweet|green|spring) )?onions?|eggs?|"
    r"(?:(?:roma|plum|cherry|grape) )?tomato(?:es)?|(?:sweet |russet |yellow |red )?potato(?:es)?|"
    r"lemons?|limes?|oranges?|apples?|pears?|bananas?|peaches|peach|avocados?|"
    r"carrots?|cucumbers?|zucchini|eggplants?|radishes|radish|shallots?|scallions?|"
    r"(?:red |green |yellow |orange )?bell peppers?|jalapeños?|jalapenos?|"
    r"tortillas?|bagels?|chicken breasts?|chicken thighs?|fish fillets?)"
)
_MEASURE = re.compile(
    r"\b(?:cups?|c|tbsps?|tsps?|tablespoons?|teaspoons?|g|kg|grams?|kilograms?|"
    r"ml|l|(?:milli)?lit(?:er|re)s?|oz|ounces?|lbs?|pounds?|pints?|quarts?|gallons?|"
    r"cans?|jars?|bottles?|bags?|packages?|cartons?|boxes|box|packs?|pkgs?|"
    r"bunch(?:es)?|heads?|cloves?|slices?|pieces?|stalks?|sprigs?|pinch(?:es)?|"
    r"to taste|as needed|as desired|for garnish|or more|divided between)\b", re.I
)
UNIT_FIELDS = ("unit", "base_unit", "unit_id", "unit_raw", "unit_custom",
               "unit_review_value", "unit_review_required")


def _text(value):
    return " ".join(str(value or "").strip().lower().split())


def _positive(value):
    value = normalize_fraction_text(str(value or "")).strip()
    if not re.fullmatch(r"(?:\d+ )?\d+/\d+|\d+(?:\.\d+)?", value):
        return False
    try:
        return sum(Fraction(part) for part in value.split()) > 0
    except (ValueError, ZeroDivisionError):
        return False


def classify(item):
    """Return a review bucket, or None when the row already has a unit."""
    unit = _text(item.get("unit"))
    base = _text(item.get("base_unit"))
    if unit or base:
        # Preserve valid and custom units. A malformed measurement goes to
        # manual conflict review even if the ingredient happens to be countable.
        words = (unit or base).split()
        if len(words) == 2 and not canonical_unit(unit or base):
            left, right = map(canonical_unit, words)
            if left and right and left["name"] != right["name"]:
                return "conflict"
        return None
    if any(_text(item.get(k)) for k in ("unit_raw", "raw_unit", "unit_review_value", "unit_id")):
        return "review"
    if item.get("unit_custom") or item.get("unit_review_required") or item.get("package_size"):
        return "review"
    name = _text(item.get("ingredient") or item.get("name"))
    if not _COUNT.fullmatch(name):
        return "review"
    amounts = [item.get(k) for k in ("quantity", "base_quantity", "recipe_qty")
               if item.get(k) not in (None, "")]
    if not amounts or not all(_positive(v) for v in amounts):
        return "review"
    evidence = " ".join(_text(item.get(k)) for k in
                        ("original_text", "original_recipe_text", "quantity_text", "preparation"))
    if _MEASURE.search(evidence) or re.search(r"\d\s*(?:-|–|to)\s*\d", evidence):
        return "review"
    existing = canonical_unit("each")
    if existing and (_text(existing["name"]) != "each" or existing["category"] != "count_package"):
        return "review"
    return "safe"


def set_each(row):
    # An existing workspace may use its own unit registry.
    unit = canonical_unit("each")
    row.update(unit="each", unit_raw="each", base_unit="each",
               unit_id=unit["id"] if unit and unit["name"].lower() == "each" else "",
               unit_review_value="", unit_review_required=False, unit_custom=not bool(unit))


def occurrences(recipe):
    """Map resolved option identifiers to the actual source dictionaries.

    Grouping copies and sorts legacy components. Carry their source positions
    through that operation on a scratch copy, leaving the stored shape alone.
    """
    for i, parent in enumerate(recipe.get("ingredients") or []):
        if not isinstance(parent, dict):
            continue
        rid = requirement_id(parent, i)
        locations = []
        tagged = deepcopy(parent)
        for key in SUBSTITUTION_FIELDS:
            alternatives = parent.get(key)
            if not isinstance(alternatives, list):
                continue
            for j, alt in enumerate(alternatives):
                if not isinstance(alt, dict):
                    continue
                nested = next((k for k in ("ingredients", "components", "replacements")
                               if isinstance(alt.get(k), list) and alt[k]), None)
                for n, part in enumerate(alt[nested] if nested else [alt]):
                    if not isinstance(part, dict):
                        continue
                    copy = tagged[key][j]
                    if nested:
                        copy = copy[nested][n]
                    copy["_count_slot"] = len(locations)
                    locations.append(part)
        groups = grouped_substitution_rows(tagged, i) if locations else []
        if not any(g["option_type"] == "original" for g in groups):
            yield (rid, original_option_id(parent, i), 0), parent, parent
        for group in groups:
            for n, item in enumerate(group["rows"]):
                slot = item.get("_count_slot")
                if isinstance(slot, int) and 0 <= slot < len(locations):
                    yield (rid, group["id"], n), locations[slot], item


def normalize_import_counts(recipe):
    for _, row, effective in occurrences(recipe):
        if classify(effective) == "safe":
            set_each(row)

