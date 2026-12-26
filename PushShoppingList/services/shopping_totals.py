"""Read-only shopping projections. Never use a displayed total as an edit target."""
import re
from fractions import Fraction

from .ingredient_unit_service import SIZE_VALUES, canonical_unit, display_unit, normalize_fraction_text
from .purchase_mapping_service import normalize_item_key as key, purchase_mapping_for_item
from .recipe_extract_service import singularize_shopping_ingredient
from .recipe_ingredient_totals import _MEASURES, _UNITS
from .recipe_quantity_service import format_fraction, parse_quantity_fraction
from .shopping_list_service import is_section_header


def identity(name):
    # Only verified inflections, on the final word. Keep size, variety and form.
    prefix, space, last = key(name).rpartition(" ")
    return prefix + space + singularize_shopping_ingredient(last)


def _countable(name):
    return any(identity(name + suffix) == identity(name) for suffix in ("s", "es")) or identity(name) != key(name)


def groups(rows, state=None):
    """Group confirmed aliases in first-occurrence order, retaining native edit IDs."""
    result = {}
    for row in rows:
        name = row["name"]
        if not name or is_section_header(name):
            continue
        mapping = purchase_mapping_for_item(name, state)
        group_key = identity(name), identity(mapping["purchase_group"])
        if group_key not in result:
            result[group_key] = dict(name=name, members=[])
            if row.get("section"):
                result[group_key]["section"] = row["section"]
        group = result[group_key]
        group["members"].append(row)
        if identity(name) != key(name):
            group["name"] = name
    return list(result.values())


def current_groups(items, state):
    section = ""
    rows = {}
    for name in items:
        if is_section_header(name):
            section = name.strip("= ").strip()
        else:
            # Current-list changes are keyed by normalized name, even if a
            # duplicate line has also been pasted in another department.
            rows.setdefault(key(name), dict(name=name, section=section))
    result = groups(rows.values(), state)
    for group in result:
        group["members"] = [member["name"] for member in group["members"]]
    return result


_NUMBER = re.compile(r"^(\d+\s+\d+/\d+|\d+/\d+|\d+(?:\.\d+)?|\.\d+)\s*([^\d/]*?)$")
_COUNT = {"each", "ea", "whole", "piece", "pieces", "pcs", "pc"}
_SHORT = {"teaspoon": "tsp", "tablespoon": "tbsp", "fluid ounce": "fl oz",
          "gram": "g", "kilogram": "kg", "milliliter": "ml", "liter": "L",
          "pound": "lb", "ounce": "oz"}


def _unit(text, name):
    text = key(text).rstrip(".")
    if not text:
        return ""
    if text in _COUNT or identity(text) == identity(name) or (
            text.startswith("whole ") and identity(text[6:]) == identity(name)):
        return "each"
    if text in SIZE_VALUES:
        return text
    if text.startswith("us "):
        text = text[3:]
    elif text.startswith(key(name) + " "):
        text = text[len(key(name)) + 1:]
    canonical = canonical_unit(text)
    if canonical:
        return canonical["name"]
    # A legacy entry may repeat the same unit, e.g. "10g gram".
    words = text.split()
    if len(words) == 2:
        left, right = map(canonical_unit, words)
        if left and right and left["name"] == right["name"]:
            return left["name"]
    return None


def _parse(text, name, unit_label=""):
    match = _NUMBER.fullmatch(normalize_fraction_text(text).strip())
    if not match:
        return None
    number, label = match.groups()
    try:
        amount = parse_quantity_fraction(("0" if number.startswith(".") else "") + number)
    except (ValueError, ZeroDivisionError):
        return None
    unit = _unit(f"{label} {unit_label}", name)
    if not amount or unit is None or unit in ("to taste", "as needed"):
        return None
    return amount, unit


def _format(family, amount, units):
    unit = units[0]
    if isinstance(family, int):
        ratios = _MEASURES[family]
        # Prefer an exact, readable measure in the source system. In particular
        # 1 3/4 cups + 1 tbsp is easier to read as 14 1/2 fl oz.
        if len(set(units)) > 1:
            choices = [(u, amount / k) for u, k in ratios.items() if amount >= k
                       and (u != "fluid ounce" or "fluid ounce" in units or amount >= ratios["cup"])]
            if choices:
                unit = min(reversed(choices), key=lambda pair: (
                    pair[1].denominator > 4, pair[1] > 24, pair[1].denominator))[0]
        amount /= ratios[unit]
    number = format_fraction(amount)
    if unit == "each":
        return number
    label = _SHORT.get(unit) or (display_unit(unit, number) if amount > 1 else unit)
    return f"{number} {label}"


def _originals(sources):
    """A planned meal can contain multiple requirements for one purchase group."""
    for source in sources:
        if not source.get("parts"):
            yield source
            continue
        for index, part in enumerate(source["parts"]):
            ref = source.get("ref") or source.get("meal_plan_source_id")
            yield dict(source, **part, ref=(ref, index), amount_unspecified=False)


def summarize(name, sources):
    """Combine only compatible measurements and retain every contributing line."""
    details, parsed, seen = [], [], set()
    partial = False
    for source in _originals(sources):
        ref = source.get("ref") or source.get("meal_plan_source_id")
        if ref:
            token = (ref, key(source.get("item_key") or name))
            if token in seen:
                continue
            seen.add(token)
        raw = str(source.get("quantity") or "").strip()
        detail = dict(label=source.get("label") or "Unknown source", quantity=raw,
                      ingredient=source.get("ingredient") or name, url=source.get("url") or "")
        details.append(detail)
        if source.get("amount_unspecified"):
            detail["note"] = "Amount partly unspecified" if raw else "Amount unspecified"
        if "value" in source:
            parts = [(source["value"], source.get("unit") or "")]
        else:
            # Legacy manual and plan records can already contain a sum.
            parts = [(part, "") for part in re.split(r"\s+\+\s+", raw)]
        for part, unit_label in parts:
            pair = _parse(part, name, unit_label)
            if not pair:
                detail["note"] = "Check amount or unit" if part else "Amount unspecified"
                continue
            variant = source.get("variant", "")
            if identity(detail["ingredient"]) != identity(name):
                variant = ", ".join(filter(None, [detail["ingredient"], variant]))
            parsed.append((*pair, variant, detail))
        partial |= "note" in detail

    totals = {}
    has_measure = any(unit and unit != "each" for _, unit, _, _ in parsed)
    for amount, unit, variant, detail in parsed:
        if not unit:
            if has_measure or not _countable(detail["ingredient"]):
                partial = True
                detail["note"] = "Unit unspecified"
                continue
            unit = "each"
        family, ratio = _UNITS.get(unit, (unit, 1))
        bucket = totals.setdefault((variant, family), [Fraction(), []])
        bucket[0] += amount * ratio
        bucket[1].append(unit)

    lines = []
    for (variant, family), (amount, units) in totals.items():
        value = _format(family, amount, units)
        lines.append(f"{value} · {variant}" if variant else value)
    result = dict(totals=lines, sources=details)
    if lines:
        result["amount"] = lines[0]
    if partial or not lines:
        result["qualification"] = "Plus an unspecified amount" if lines else "Amount unspecified"
    return result


def saved_groups(items, contributions, *, include_amounts=True):
    """Project saved plan items without replacing their individual checkboxes."""
    rows = []
    parts = {(source["id"], row["id"]): row.get("quantity_parts")
             for source in contributions for row in source.get("items", [])} if include_amounts else {}
    for group in groups(items):
        members = group.pop("members")
        group["ids"] = [m["id"] for m in members]
        group["checked"] = all(m.get("checked") for m in members)
        group["mixed"] = not group["checked"] and any(m.get("checked") for m in members)
        if not include_amounts:
            rows.append(group)
            continue
        sources = []
        for member in members:
            for source in member["sources"]:
                sources.append(dict(ref=source["id"], label=source["recipe_name"], url=source["recipe_url"],
                                    ingredient=member["name"], item_key=member["id"], quantity=source["quantity"],
                                    parts=parts.get((source["id"], member["id"])),
                                    amount_unspecified=source.get("amount_unspecified")))
        group.update(summarize(group["name"], sources))
        rows.append(group)
    return rows

