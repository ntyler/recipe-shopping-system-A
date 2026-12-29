"""Read-only shopping projections. Never use a displayed total as an edit target."""
import re
from fractions import Fraction

from .ingredient_unit_service import (SIZE_VALUES, UNICODE_FRACTION_REPLACEMENTS, canonical_unit,
                                      display_unit, normalize_fraction_text)
from .purchase_mapping_service import normalize_item_key as key, purchase_mapping_for_item
from .recipe_extract_service import singularize_shopping_ingredient
from .recipe_ingredient_totals import _MEASURES, _UNITS
from .recipe_quantity_service import format_fraction, parse_quantity_fraction
from .shopping_list_service import is_section_header
from .shopping_yields import estimate, same_product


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
_GLYPHS = {v: k for k, v in UNICODE_FRACTION_REPLACEMENTS.items()}
_BASE_UNITS = {family: unit for unit, (family, ratio) in _UNITS.items() if ratio == 1}
_HOME_ACTION = re.compile(
    r"(?:(?:finely|roughly|coarsely|thinly|thickly) )?"
    r"(?:minced|chopped|diced|sliced(?: into (?:thin )?rings)?|juiced|zested|strained|chilled)"
)


def _compact(value):
    match = re.match(r"^(?:(\d+) )?(\d+/\d+)\b", value)
    if match and match[2] in _GLYPHS:
        return (match[1] or "") + _GLYPHS[match[2]] + value[match.end():]
    return value


def _attributes(source, detail, product):
    """Keep product attributes distinct even on older rows with just 'variant'."""
    for field in ("size", "package_size", "preparation", "variant"):
        if source.get(field):
            detail[field] = str(source[field]).strip()
    prep = key(detail.get("preparation") or detail.get("variant")).rstrip(".")
    opaque = key(detail.get("variant")) if detail.get("preparation") else ""
    if prep and not all(_HOME_ACTION.fullmatch(s) for s in re.split(r",\s*| and ", prep)):
        # A purchased form or an ambiguous legacy label is never a yield hint.
        opaque = ", ".join(filter(None, (opaque, prep)))
        prep = ""
    if prep == "chilled":
        prep = ""
    original = identity(detail["ingredient"])
    purchase = source.get("purchasable_item") or source.get("purchase_group")
    if purchase and not same_product(identity(purchase), product):
        # Standard buy-as hints (e.g. lemons for juice) don't change the
        # measured ingredient. An explicit change in purchase form can.
        default = purchase_mapping_for_item(product)["purchasable_item"]
        if identity(purchase) != identity(default):
            detail["purchase"] = purchase
    attributes = ("" if same_product(original, product) else original,
                  key(detail.get("size")), key(detail.get("package_size")), opaque, key(detail.get("purchase")))
    return attributes, prep


def _primary(product, totals, partial):
    if len(totals) == 1:
        (_, family, _), (amount, units) = next(iter(totals.items()))
        value = _compact(_format(family, amount, units))
        if partial:
            return dict(status="partial", display=value,
                        explanation="Incomplete quantity. Only the known amounts are included.")
        return dict(status="exact", display=value)
    if totals and not partial and not any(any(attrs) for attrs, _, _ in totals):
        requirements = [(_BASE_UNITS.get(family, family), prep, amount)
                        for (_, family, prep), (amount, _) in totals.items()]
        suggestion = estimate(product, requirements)
        if suggestion:
            return suggestion
    reason = ("These amounts or product forms cannot be combined reliably." if totals
              else "No usable quantity. Check the amount and unit for each source.")
    if partial and totals:
        reason += " Some amounts are also incomplete."
    return dict(status="review", display="Set quantity", explanation=reason)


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
        ref = source.get("ref") or source.get("meal_plan_source_id")
        for index, part in enumerate(source["parts"]):
            # Do not copy an aggregate amount into an individual part.
            yield {**source, "quantity": "", "amount_unspecified": False, **part,
                   "ref": (ref, index) if ref else None}


def _invalid_measure(part, unit_label):
    """Only flag a conflict when two distinct units are actually present."""
    if not part:
        return "Amount unspecified"
    match = _NUMBER.fullmatch(normalize_fraction_text(part).strip())
    if match:
        words = (match[2] + " " + unit_label).split()
        if len(words) == 2:
            left, right = map(canonical_unit, words)
            if left and right and left["name"] != right["name"]:
                return "Conflicting units"
    return "Check amount or unit"


def _combination_reason(totals):
    families = {family for _, family, _ in totals}
    if len(families) > 1:
        units = list(dict.fromkeys(units[0] for _, units in totals.values()))
        if len(units) == 2:
            return "Mixed units · " + " and ".join("each" if u == "each" else display_unit(u, 2) for u in units)
        return "Mixed units"
    if len({attrs for attrs, _, _ in totals}) > 1:
        return "Different product forms or sizes"
    return "Different preparations"


def summarize(name, sources):
    """Combine only compatible measurements and retain every contributing line."""
    details, parsed, seen = [], [], set()
    sources = list(sources)
    partial = any(s.get("amount_unspecified") for s in sources)
    product = identity(name)
    for source in _originals(sources):
        ref = source.get("ref") or source.get("meal_plan_source_id")
        if ref:
            token = (ref, key(source.get("item_key") or name))
            if token in seen:
                continue
            seen.add(token)
        raw = str(source.get("quantity") or "").strip()
        if not raw and "value" in source:
            raw = f"{source.get('value') or ''} {source.get('unit') or ''}".strip()
        detail = dict(label=source.get("label") or "Unknown source", quantity=raw,
                      ingredient=source.get("ingredient") or name, url=source.get("url") or "")
        if source.get("addition"):
            detail.update(kind="manual", addition=source["addition"])
        elif source.get("manual"):
            detail["kind"] = "manual"
        elif source.get("meal_plan_source_id"):
            detail["kind"] = "meal_plan"
        elif source.get("editor"):
            detail["editor"] = source["editor"]
        elif source.get("snapshot"):
            detail["snapshot"] = True
        details.append(detail)
        attributes, prep = _attributes(source, detail, product)
        if source.get("amount_unspecified"):
            detail["note"] = "Amount partly unspecified" if raw else "Amount unspecified"
        if "value" in source:
            parts = [(source["value"], source.get("unit") or "")]
            exact = f"{source.get('value') or ''} {source.get('unit') or ''}".strip()
            if exact != raw:
                detail["requirement"] = exact
        else:
            # Legacy manual and plan records can already contain a sum.
            parts = [(part, "") for part in re.split(r"\s+\+\s+", raw)]
        for part, unit_label in parts:
            pair = _parse(part, name, unit_label)
            if not pair:
                detail["note"] = _invalid_measure(part, unit_label)
                continue
            amount, unit = pair
            if unit in ("", "each"):
                # An explicitly named portion is a count of that portion.
                portion = re.search(r"\b(slice|clove)s?$", key(detail["ingredient"]))
                if portion:
                    unit = portion[1]
            parsed.append((amount, unit, attributes, prep, detail))
        partial |= "note" in detail

    totals = {}
    has_measure = any(unit and unit != "each" for _, unit, *_ in parsed)
    for amount, unit, attributes, prep, detail in parsed:
        if not unit:
            if has_measure or not _countable(detail["ingredient"]):
                partial = True
                detail["note"] = "Unit unspecified"
                continue
            unit = "each"
        family, ratio = _UNITS.get(unit, (unit, 1))
        # Cutting changes volume per piece. It doesn't change how many
        # whole items, cloves or grams the shopper needs.
        if unit in ("each", "clove", "gram", "kilogram", "ounce", "pound") or unit in SIZE_VALUES:
            prep = ""
        elif prep == "finely minced":
            prep = "minced"
        bucket = totals.setdefault((attributes, family, prep), [Fraction(), []])
        bucket[0] += amount * ratio
        bucket[1].append(unit)

    lines = []
    for (attributes, family, prep), (amount, units) in totals.items():
        variant = ", ".join(filter(None, (*attributes, prep)))
        value = _format(family, amount, units)
        lines.append(f"{value} · {variant}" if variant else value)
    primary = _primary(product, totals, partial)
    result = dict(totals=lines, sources=details, primary=primary)
    if len(totals) > 1 and primary["status"] == "review":
        result["combination"] = _combination_reason(totals)
    if primary["status"] in ("partial", "review"):
        if any(s.get("amount_unspecified") for s in sources):
            result["missing_demand"] = True
        # Bind approvals to the original scaled requirements and private source
        # identities. A name and a rounded display string aren't sufficient.
        from .shopping_workspace import key as fingerprint
        from .shopping_yields import YIELDS
        # Navigation metadata is not a change to a shopper's previous approval.
        basis = [{k: v for k, v in s.items() if k not in ("editor", "snapshot")} for s in sources]
        result["quantity_basis"] = fingerprint(name, basis, lines, YIELDS.get(product))
    if len(lines) == 1:
        result["amount"] = lines[0]
    if partial or not lines:
        result["qualification"] = "Plus an unspecified amount" if lines else "Amount unspecified"
    return result


def component_master_ids(components):
    return sorted({str(item.get("ingredient_id") or item.get("master_ingredient_id"))
                   for item in components or [] if isinstance(item, dict)
                   and (item.get("ingredient_id") or item.get("master_ingredient_id"))})


def saved_groups(items, contributions, *, include_amounts=True):
    """Project saved plan items without replacing their individual checkboxes."""
    rows = []
    entries = {(source["id"], row["id"]): row
               for source in contributions for row in source.get("items", [])} if include_amounts else {}
    additions = {c["id"]: dict(r, source=c["id"]) for c in contributions
                 if c.get("added_by_user") for r in c["items"]}
    # The plan aggregate is alphabetical. Honor manual contribution order
    # within a section without moving recipe or mixed rows out of their slots.
    rank = {c["id"]: i for i, c in enumerate(contributions)
            if c.get("added_by_user") and c.get("manual_order")}
    positions = {}
    items = list(items)
    for i, item in enumerate(items):
        sources = item.get("sources", [])
        if len(sources) == 1 and sources[0]["id"] in rank:
            positions.setdefault(item.get("section", "").casefold(), []).append(i)
    for indices in positions.values():
        ordered = sorted((items[i] for i in indices), key=lambda item: rank[item["sources"][0]["id"]])
        for i, item in zip(indices, ordered):
            items[i] = item
    for group in groups(items):
        members = group.pop("members")
        group["ids"] = [m["id"] for m in members]
        group["checked"] = all(m.get("checked") for m in members)
        group["mixed"] = not group["checked"] and any(m.get("checked") for m in members)
        if not include_amounts:
            rows.append(group)
            continue
        sources = []
        master_ids = set()
        for member in members:
            for source in member["sources"]:
                entry = entries.get((source["id"], member["id"]), {})
                master_ids.update(component_master_ids(entry.get("components")))
                sources.append(dict(ref=source["id"], label=source["recipe_name"], url=source["recipe_url"],
                                    ingredient=member["name"], item_key=member["id"], quantity=source["quantity"],
                                    parts=entry.get("quantity_parts"),
                                    amount_unspecified=source.get("amount_unspecified")))
                if source["id"] in additions:
                    sources[-1]["addition"] = additions[source["id"]]
        if master_ids:
            group["master_ids"] = sorted(master_ids)
        group.update(summarize(group["name"], sources))
        for detail in group["sources"]:
            detail.setdefault("kind", "meal_plan")
        rows.append(group)
    return rows

