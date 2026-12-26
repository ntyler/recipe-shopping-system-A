"""Read-only totals for the selected, already scaled rows of a recipe preview."""

import re
from fractions import Fraction

from PushShoppingList.services.ingredient_duplicate_review_service import singular_token
from PushShoppingList.services.ingredient_unit_service import canonical_unit, display_unit, normalize_fraction_text
from PushShoppingList.services.purchase_mapping_service import normalize_item_key
from PushShoppingList.services.recipe_quantity_service import format_fraction, parse_quantity_fraction


# Shopping product estimates use rounded metric equivalents. Use exact kitchen
# ratios within each system so a sum of teaspoons never gains a rounding error.
_MEASURES = (
    {"teaspoon": 1, "tablespoon": 3, "fluid ounce": 6, "cup": 48, "pint": 96, "quart": 192, "gallon": 768},
    {"ounce": 1, "pound": 16},
    {"gram": 1, "kilogram": 1000},
    {"milliliter": 1, "liter": 1000},
)
_UNITS = {unit: (family, ratio) for family, units in enumerate(_MEASURES) for unit, ratio in units.items()}
_ALIASES = {"scallion": "green onion", "garbanzo bean": "chickpea", "confectioners sugar": "powdered sugar"}
_FORMS = re.compile(r"\b(?:fresh|frozen|dried|canned|cream-style|salted|unsalted|ground|whole|raw|cooked)\b")


def _identity(row):
    # Preserve modifiers and product forms. A buy-as suggestion is not an identity.
    name = normalize_item_key(row.get("ingredient"))
    prefix, space, word = name.rpartition(" ")
    if word.isascii() and word.isalpha():
        name = prefix + space + singular_token(word)
    forms = tuple(sorted(_FORMS.findall(normalize_item_key(row.get("preparation")))))
    size = normalize_item_key(row.get("package_size") or row.get("size"))
    return _ALIASES.get(name, name), forms, size


def _count_name(name, quantity, unit=""):
    """Inflect simple counts only. Leave product labels and mass measures alone."""
    if unit == "each" and " " in name:
        prefix, _, noun = name.rpartition(" ")
        return prefix + " " + _count_name(noun, quantity)
    if unit and unit != "each":
        return name
    if quantity is None or quantity <= 1 or not name.isascii() or not name.isalpha() or name.lower().endswith("s"):
        return name
    if re.search(r"[^aeiou]y$", name, re.I):
        return name[:-1] + "ies"
    return name + ("es" if name.lower().endswith(("ch", "sh", "x", "z", "tomato", "potato")) else "s")


def _display_measure(unit, total, multiple):
    # Retain the recipe's unit unless a larger unit makes an exact whole amount.
    if unit in _UNITS:
        family, ratio = _UNITS[unit]
        if multiple and total:
            for larger, factor in reversed(_MEASURES[family].items()):
                if factor > ratio and larger != "fluid ounce" and total % factor == 0:
                    return larger, factor
        return unit, ratio
    return unit, 1


def _optional(row):
    # Explicit ingredient sections take precedence over legacy optional flags,
    # just as they do in the editor and the detailed preview.
    if row.get("ingredient_type_key"):
        return row["ingredient_type_key"] == "optional"
    return normalize_item_key(row.get("optional")) in {"true", "yes", "on", "1"}


def _format_unit(unit, amount):
    if unit == "each":
        return ""
    return unit if not unit or amount <= 1 else display_unit(unit, format_fraction(amount))


def _amount(amount, unit):
    return f"{format_fraction(amount)} {_format_unit(unit, amount)}".strip()


def combined_ingredients(rows):
    """Keep first occurrence order and refer back to the original task rows by index."""
    groups = {}
    for index, row in enumerate(rows):
        raw_unit = normalize_item_key(row.get("unit"))
        unit = (canonical_unit(raw_unit) or {}).get("name", raw_unit) if raw_unit else ""
        family, ratio = _UNITS.get(unit, (unit, 1))
        try:
            quantity = parse_quantity_fraction(normalize_fraction_text(row.get("quantity")))
        except (ValueError, ZeroDivisionError):
            quantity = None
        # A missing, ranged or descriptive amount is its own row, never a zero.
        key = (_identity(row), family) if quantity is not None and row.get("ingredient") else index
        group = groups.setdefault(key, {"unit": unit, "sources": [], "amounts": {}, "labels": {}})
        name = row["ingredient"]
        optional = _optional(row)
        group["sources"].append({"index": index, "optional": optional,
                                 "ingredient": _count_name(name, quantity, unit)})
        if quantity is not None:
            amounts = group["amounts"]
            kind = "optional" if optional else "required"
            amounts[kind] = amounts.get(kind, 0) + quantity * ratio
        label = row.get("buy_as_label")
        if label:
            group["labels"].setdefault(normalize_item_key(label), label)

    result = []
    for group in groups.values():
        sources = group["sources"]
        first = rows[sources[0]["index"]]
        amounts = group["amounts"]
        item = {"sources": sources, "ingredient": first["ingredient"],
                "quantity": first.get("quantity"), "unit": first.get("unit"),
                "buy_as_label": " / ".join(group["labels"].values()),
                "optional": "required" not in amounts if amounts else sources[0]["optional"]}
        if amounts:
            total = sum(amounts.values(), Fraction())
            unit, ratio = _display_measure(group["unit"], total, len(sources) > 1)
            amount = total / ratio
            item.update(quantity=format_fraction(amount), unit=_format_unit(unit, amount))
            item["ingredient"] = _count_name(item["ingredient"], amount, unit)
            if len(amounts) == 2:
                item.update(required_amount=_amount(amounts["required"] / ratio, unit),
                            optional_amount=_amount(amounts["optional"] / ratio, unit))
        result.append(item)
    return result
