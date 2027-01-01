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
from . import shopping_weights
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
        if identity(purchase) != identity(default) and identity(purchase) != original:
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


def source_lines(name, sources):
    """Return displayed line order with private native and component indexes."""
    seen = set()
    for index, raw in enumerate(sources):
        for component, source in enumerate(_originals([raw])):
            ref = source.get("ref") or source.get("meal_plan_source_id")
            if ref:
                token = (ref, key(source.get("item_key") or name))
                if token in seen:
                    continue
                seen.add(token)
            yield index, component, source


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


def _shopping_measure(family, amount, units):
    # Keep the original subtotals. Break large US measures into exact,
    # convenient shopping amounts without changing the ingredient type.
    if family == 1 and amount >= 16:
        whole, remainder = divmod(amount, 16)
        return f"{whole} lb" + (" + " + _compact(format_fraction(remainder)) + " oz" if remainder else "")
    if family == 0 and amount >= 96:
        cups, teaspoons = divmod(amount, 48)
        if teaspoons % 6 == 0:
            return _compact(_format("cup", amount / 48, ["cup"]))
        spoons, rest = divmod(teaspoons, 3)
        parts = [f"{cups} cups"]
        if spoons:
            parts.append(f"{spoons} tbsp")
        if rest:
            parts.append(_compact(format_fraction(rest)) + " tsp")
        return " + ".join(parts)
    return _compact(_format(family, amount, units))


# Only normalize preparation instructions for the shopping total. The original
# buckets remain the basis for source review and any saved shopping decisions.
_CUT = re.compile(
    r"(?:(?:finely|roughly|coarsely|thinly|thickly) )?"
    r"(?:crushed|grated|shredded|quartered|halved|wedged|cubed|slivered|crumbled|peeled|seeded"
    r"|broken into (?:short )?(?:pieces|lengths))"
    r"|(?:cut (?:in|into) )?(?:(?:thin|thick|small|large|bite-sized|\d+(?:\.\d+)?-inch) )?"
    r"(?:wedges|strips|cubes|pieces|chunks|slices)"
)
_PORTIONS = re.compile(r"(?:(?:one|two|three|four|\d+) )?(?:even )?(?:portions|cutlets|steaks)")
_PACKAGED = {"can", "bottle", "package", "bag", "jar", "box"}


def _shopping_form(product, family, form):
    """Keep unrecognized qualifiers. Even simple cuts can change a cup's contents."""
    if family in (0, 3):
        if product.endswith(" oil") or product == "oil":
            if form in ("for frying", "for shallow frying", "for deep frying"):
                return ""
        if product.endswith(" juice") and form == "fresh":
            return ""
        if product.endswith((" stock", " broth")) and form == "cooked and chilled":
            return ""
        if product.startswith("cooked ") and form in ("refrigerated", "chilled and refrigerated"):
            return ""
        return form
    if family not in (1, 2, "each", "clove"):
        return form
    if family in (1, 2):
        if _PORTIONS.fullmatch(form):
            return ""
        form = form.replace("broken cobs and kernels", "broken cob and kernels")
    if product.startswith("ripe ") and form == "yellow with many black patches, ripe":
        return "ripe"
    keep = []
    for part in re.split(r",\s*| and ", form):
        if _HOME_ACTION.fullmatch(part) or _CUT.fullmatch(part):
            continue
        if product == "egg" and family == "each" and part in ("hard-boiled", "beaten", "large"):
            continue
        keep.append(part)
    return ", ".join(keep)


def _consolidated(product, totals, details):
    """Read fully specified, compatible subtotals once, without estimating yields."""
    if any(s.get("missing") or s.get("variant") for s in details):
        return None
    # Package counts alone remain separate when their sizes differ.
    if all(family in _PACKAGED for _, family, _ in totals):
        return None
    forms, amounts, units = set(), {}, []
    packages = False
    for (attrs, family, prep), (amount, group) in totals.items():
        original, size, package, opaque, purchase = attrs
        if family in _PACKAGED:
            # Old recipe imports sometimes stored the net contents as preparation.
            labels = [s for s in (size, package, opaque, prep) if s]
            if len(labels) != 1:
                return None
            pair = _parse(labels[0], product)
            if not pair or pair[1] not in _UNITS:
                return None
            count, unit = pair
            family, factor = _UNITS[unit]
            amount *= count * factor
            group = [unit]
            size = package = opaque = prep = ""
            packages = True
        form = _shopping_form(product, family, ", ".join(filter(None, (opaque, prep))))
        forms.add((original, size, package, form, purchase))
        if len(forms) > 1:
            return None
        amounts[family] = amounts.get(family, 0) + amount
        units.extend(group)
    if len(amounts) == 1:
        family, amount = next(iter(amounts.items()))
        display = _shopping_measure(family, amount, units)
        base = _BASE_UNITS.get(family, family)
        explanation = ("Includes the labeled contents of each package." if packages else
                       "Combined recipe amounts. See the original requirements below.")
    elif set(amounts) in ({0, 3}, {1, 2}):
        # Use the same exact conversion as pantry allocation. Round only the label.
        from .pantry_balance import label
        amount = sum(n * shopping_weights.BASE[f][1] for f, n in amounts.items())
        base, large = ("gram", "kilogram") if 2 in amounts else ("milliliter", "liter")
        display = label(amount / 1000, large) if amount >= 1000 else label(amount, base)
        explanation = "US and metric amounts converted before rounding the display."
    else:
        return None
    return dict(status="exact", display=display, explanation=explanation,
                measurement=dict(amount=str(amount), unit=base))


def _requirements_key(name, sources, product):
    """Identify actual cart requirements independently of recipe row positions."""
    from .recipe_url_service import normalize_recipe_url_key
    from .shopping_workspace import key as fingerprint
    from .shopping_yields import YIELDS

    requirements = []
    for _, _, source in source_lines(name, sources):
        # Preserve plan, manual, and shopping-copy identities. For live recipes
        # the positional ref locates an editor, not a different purchase.
        part = {k: v for k, v in source.items() if k not in ("editor", "recovered")}
        if part.get("url") and not any(part.get(k) for k in (
                "meal_plan_source_id", "manual", "addition", "recipe_extra", "snapshot")):
            url = normalize_recipe_url_key(part["url"])
            ref = part.get("ref")
            if (isinstance(ref, (tuple, list)) and len(ref) == 2 and ref[0] == url
                    and isinstance(ref[1], int)):
                part.pop("ref")
            part.pop("label", None)
            part["url"] = url
            if "value" in part:
                pair = _parse(part["value"], name, part.get("unit") or "")
                if pair:
                    # Compare the exact scaled amount, not a rounded display.
                    part["value"], part["unit"] = str(pair[0]), pair[1]
                    part.pop("quantity", None)
        requirements.append(fingerprint(part))
    # A multiset keeps duplicate requirements and their source URLs, ingredient
    # choices, sizes, preparation, purchase forms and serving multipliers.
    return fingerprint("requirements-v1", name, sorted(requirements), YIELDS.get(product))


def summarize(name, sources, *, buckets=None):
    """Combine only compatible measurements and retain every contributing line."""
    details, parsed = [], []
    sources = list(sources)
    partial = any(s.get("amount_unspecified") for s in sources)
    product = identity(name)
    weight_parts = [] if product in shopping_weights.GRAMS_PER_CUP else None
    for _, _, source in source_lines(name, sources):
        raw = str(source.get("quantity") or "").strip()
        if not raw and "value" in source:
            raw = f"{source.get('value') or ''} {source.get('unit') or ''}".strip()
        detail = dict(label=source.get("label") or "Unknown source", quantity=raw,
                      ingredient=source.get("ingredient") or name, url=source.get("url") or "")
        if source.get("optional"):
            detail["optional"] = True
        if source.get("missing"):
            detail["missing"] = True
        if source.get("recovered"):
            detail["recovered"] = source["recovered"]
        origin = source.get("meal_plan_source_id") or source.get("ref")
        if isinstance(origin, tuple):
            origin = origin[0]
        if isinstance(origin, str) and origin.startswith(("meal:", "batch:")):
            detail["plan_ref"] = origin
            if source.get("buy_full"):
                detail["buy_full"] = True
        if source.get("addition"):
            detail.update(kind="manual", addition=source["addition"])
        elif source.get("manual"):
            detail["kind"] = "manual"
        elif source.get("recipe_extra"):
            detail["kind"] = "recipe_extra"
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
            if weight_parts is not None:
                weight_parts.append((source, amount, unit))
        partial |= "note" in detail

    totals = {}
    has_measure = any(unit and unit != "each" for _, unit, *_ in parsed)
    for amount, unit, attributes, prep, detail in parsed:
        if not unit:
            if has_measure or not _countable(detail["ingredient"]):
                partial = True
                detail["note"] = "Unit unspecified"
                from .ingredient_count_service import classify
                if classify(detail) == "safe":
                    detail["suggested_unit"] = "each"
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

    if buckets is not None:
        buckets.extend(totals)
    lines = []
    for (attributes, family, prep), (amount, units) in totals.items():
        variant = ", ".join(filter(None, (*attributes, prep)))
        value = _format(family, amount, units)
        lines.append(f"{value} · {variant}" if variant else value)
    primary = _primary(product, totals, partial)
    result = dict(totals=lines, sources=details, primary=primary)
    if buckets is None and any(s.get("url") and not s.get("meal_plan_source_id") for s in sources):
        result["quantity_requirements"] = _requirements_key(name, sources, product)
    if len(totals) > 1 and primary["status"] == "review":
        result["combination"] = _combination_reason(totals)
        # Different forms require consent. Only offer an exact conversion
        # within one unit family, and never hide an unknown remainder.
        families = {family for _, family, _ in totals}
        if not partial and len(families) == 1 and not any(
                re.search(r"\b(?:cooked|uncooked|(?:before|after) cooking)\b", s, re.I) for s in lines):
            family = next(iter(families))
            amount = sum(n for n, _ in totals.values())
            units = [unit for _, group in totals.values() for unit in group]
            result["combined_quantity"] = _shopping_measure(family, amount, units)
    if primary["status"] in ("partial", "review"):
        if any(s.get("amount_unspecified") for s in sources):
            result["missing_demand"] = True
        # Bind approvals to the original scaled requirements and private source
        # identities. A name and a rounded display string aren't sufficient.
        from .shopping_workspace import key as fingerprint
        from .shopping_yields import YIELDS
        # Navigation metadata is not a change to a shopper's previous approval.
        basis = [{k: v for k, v in s.items() if k not in ("editor", "snapshot", "recovered", "missing")} for s in sources]
        result["quantity_basis"] = fingerprint(name, basis, lines, YIELDS.get(product))
        if not partial and len(totals) > 1:
            combined = _consolidated(product, totals, details)
            if not combined and weight_parts:
                # Use the scaled source values before any rounding. Keep the original
                # subtotals and approval fingerprint independent of the estimate.
                combined = shopping_weights.estimate(product, weight_parts)
            if combined:
                result["primary"] = combined
                result["amount"] = combined["display"]
    if len(lines) == 1:
        result["amount"] = lines[0]
    if partial or not lines:
        result["qualification"] = "Plus an unspecified amount" if lines else "Amount unspecified"
    if product.endswith("rice") and result["primary"]["status"] == "exact":
        from .shopping_estimate_evidence import rice_purchase
        hint = rice_purchase(name, details)
        if hint:
            result["primary"]["rice_purchase"] = hint
    return result


def recipe_images(components):
    """Keep contributing ingredient pictures in source order, independent of quantities."""
    return list(dict.fromkeys(
        url.strip() for item in components or [] if isinstance(item, dict)
        for url in (item.get("ingredient_image_url"), item.get("image_url"))
        if isinstance(url, str) and url.strip().startswith(("/", "https://"))
    ))


def component_master_ids(components):
    return sorted({str(item.get("ingredient_id") or item.get("master_ingredient_id"))
                   for item in components or [] if isinstance(item, dict)
                   and (item.get("ingredient_id") or item.get("master_ingredient_id"))})


def saved_groups(items, contributions, *, include_amounts=True, inputs=None):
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
        group["mixed"] = not group["checked"] and any(m.get("checked") or m.get("mixed") for m in members)
        if not include_amounts:
            rows.append(group)
            continue
        sources = []
        master_ids = set()
        images = []
        for member in members:
            for source in member["sources"]:
                entry = entries.get((source["id"], member["id"]), {})
                master_ids.update(component_master_ids(entry.get("components")))
                images.extend(recipe_images(entry.get("components")))
                sources.append(dict(ref=source["id"], label=source["recipe_name"], url=source["recipe_url"],
                                    ingredient=member["name"], item_key=member["id"], quantity=source["quantity"],
                                    parts=entry.get("quantity_parts"),
                                    amount_unspecified=source.get("amount_unspecified")))
                if source["id"] in additions:
                    sources[-1]["addition"] = additions[source["id"]]
        if master_ids:
            group["master_ids"] = sorted(master_ids)
        if images:
            group["recipe_images"] = list(dict.fromkeys(images))
        if inputs is not None:
            inputs[id(group)] = sources
        group.update(summarize(group["name"], sources))
        for detail in group["sources"]:
            detail.setdefault("kind", "meal_plan")
        rows.append(group)
    return rows


def _purchase_sources(row, sources):
    """Rebase only the generated manual key. Keep raw measurements and source IDs."""
    for source in sources:
        if row.get("extra_number") and source.get("addition"):
            source = dict(source, ingredient=row["display_name"])
            for field in ("purchasable_item", "purchase_group"):
                if source.get(field) == row["name"]:
                    source[field] = row["display_name"]
        yield source


def format_additions(rows):
    """Format after versioning so abbreviations don't invalidate approvals."""
    for row in rows:
        for detail in row.get("sources", []):
            item = detail.get("addition")
            if item and item.get("amount") and item.get("unit"):
                if item.get("restock_key"):
                    detail["label"] = "Purchase History" if item.get("purchase_lines") else "Pantry restocking"
                amount = _compact(str(item["amount"]))
                unit = _SHORT.get(item["unit"]) or display_unit(item["unit"], item["amount"])
                detail["display_quantity"] = f"{amount} {unit}".strip()


_COUNT_ALIASES = {
    "green onion": ("green onions", "stalk"), "scallion": ("green onions", "stalk"),
    "scallions": ("green onions", "stalk"), "ripe plantain": ("ripe plantains", "each"),
    "ripe plantains": ("ripe plantains", "each"),
}


# A generic recipe line can share a purchase with the more specific product.
# Only apply these choices to the shopping projection, never to recipe identity.
_PURCHASE_FORMS = {
    ("large egg", "each"): (("egg", "eggs", "large egg", "large eggs"),
                            {"large", "beaten", "hard boiled", "hard boiled and quartered",
                             "hard boiled and peeled", "hard boiled and halved"}),
    ("black olives", "each"): (("olive", "olives", "black olive", "black olives"),
                               {"pitted", "pitted and halved", "halved", "sliced"}),
    ("corn kernels", "cup"): (("corn", "corn kernel", "corn kernels"), {"fresh"}),
    ("granulated sugar", "cup"): (("sugar", "granulated sugar"), {"granulated", "divided"}),
    ("whole milk", "cup"): (("milk", "whole milk"), {"whole", "divided", "divided whole", "whole divided"}),
    ("ground cumin", "tablespoon"): (("cumin", "ground cumin"), {"ground"}),
}
_PURCHASE_ALIASES = {name: alias for alias, (names, _) in _PURCHASE_FORMS.items() for name in names}


def purchase_alias(name):
    return _PURCHASE_ALIASES.get(key(name)) or _COUNT_ALIASES.get(identity(name))


def _alias_amount(row, alias):
    """Validate every contribution before allowing a shared shopping product."""
    _, unit = alias
    amount = Fraction()
    for src in row.get("sources", []):
        if any(src.get(k) for k in ("size", "package_size", "variant", "note", "purchase", "optional")):
            return None
        ingredient = key(src.get("ingredient") or row["name"])
        prep = key(src.get("preparation"))
        pair = _parse(src.get("requirement") or src.get("quantity") or "", ingredient)
        if not pair or pair[0] <= 0:
            return None
        if alias in _PURCHASE_FORMS:
            # A plan's live demand is keyed by its original product. Never
            # change that key, or reinterpret an explicit manual addition.
            if (not src.get("url") or src.get("plan_ref") or src.get("addition") or
                    purchase_alias(ingredient) != alias or src.get("missing")):
                return None
            form = " ".join(re.findall(r"[^\W_]+", prep.replace("-", " ")))
            if form and form not in _PURCHASE_FORMS[alias][1]:
                return None
            if unit != "each":
                family, scale = _UNITS.get(pair[1], (None, None))
                if family != 0:
                    return None
                amount += pair[0] * scale / _UNITS[unit][1]
                continue
            if pair[1] not in ("", "each") or pair[0].denominator != 1:
                return None
            amount += pair[0]
            continue
        if unit == "each":
            if ingredient not in ("plantain", "plantains", "ripe plantain", "ripe plantains"):
                return None
            if _shopping_form("ripe plantain", "each", prep) not in ("", "ripe"):
                return None
        elif purchase_alias(ingredient) != alias or _shopping_form("green onion", "each", prep):
            return None
        if pair[1] not in ("", "each", unit):
            return None
        amount += pair[0]
    return amount or None


def _alias_totals(combined, entries, alias):
    _, unit = alias
    amount = sum(_alias_amount(r, alias) for _, r, _ in entries)
    shown = _compact(_format(unit, amount, [unit]))
    explanation = "Combined matching produce counts. Each recipe is counted once per ingredient."
    if alias in _PURCHASE_FORMS:
        labels = " + ".join(f"{r['primary']['display']} {r['name']}" for _, r, _ in entries)
        explanation = f"{labels}. Assumes {alias[0]} can cover both uses. Original recipe amounts are unchanged."
    combined.update(amount=shown, totals=[shown], sources=[],
                    primary=dict(status="exact", display=shown, measurement=dict(amount=str(amount), unit=unit),
                                 explanation=explanation))
    for _, row, _ in entries:
        for i, source in enumerate(row["sources"]):
            detail = dict(source)
            if row.get("quantity_id"):
                detail["native_target"] = dict(id=row["quantity_id"], version=row["quantity_version"], source=i)
            combined["sources"].append(detail)


def purchase_groups(rows, inputs=None, state=None):
    """Sparse read-only summaries. Positions refer to the untouched editor rows.

    The lightweight index can group known duplicates before measurements load.
    On hydration use the same exact conversion buckets as ordinary totals.
    """
    targets = {identity(r["display_name"]) for r in rows if r.get("extra_number")}
    aliases = [purchase_alias(r["name"]) for r in rows]
    repeated = {a for a in set(aliases) if a and aliases.count(a) > 1}
    if not targets and not repeated:
        return []
    candidates = {}
    state = state or {}
    for i, row in enumerate(rows):
        if row.get("id") or row.get("calculated"):
            continue
        name = row.get("display_name") or row["name"]
        product = identity(name)
        alias = aliases[i] if aliases[i] in repeated and product not in targets else None
        if product not in targets and not alias:
            continue
        native = state.get(key(row["name"])) or {}
        mapping = purchase_mapping_for_item(name, {key(name): native})
        purchase = identity(mapping["purchase_group"])
        # Never pool a different store, product, package, or explicit shopping variant.
        choices = tuple(key(native.get(k) or row.get(k)) for k in
                        ("store", "brand", "variant", "size", "package_size", "sku"))
        if alias and (purchase_alias(purchase) != alias or row.get("manual_added") or row.get("extra_number")):
            continue
        if alias in _PURCHASE_FORMS and (row.get("ids") or any(choices[1:])):
            continue
        sources, buckets = [], []
        if inputs is not None:
            # Keep incomplete, estimated and approved rows on their native
            # correction controls. A read-only sum has no editable quantity ID.
            if row.get("primary", {}).get("status") != "exact":
                continue
            if alias and not _alias_amount(row, alias):
                continue
            sources = list(_purchase_sources(row, inputs[id(row)]))
            if not alias:
                summarize(name, sources, buckets=buckets)
                if len(buckets) != 1:
                    continue
        group = (alias, choices) if alias else (None, product, purchase, choices, tuple(buckets))
        candidates.setdefault(group, []).append((i, row, sources))

    result = []
    for group, entries in candidates.items():
        alias = group[0]
        if len(entries) < 2 or not (alias or any(row.get("extra_number") for _, row, _ in entries)):
            continue
        # Prefer the linked ingredient's spelling, section and product link.
        entries.sort(key=lambda e: bool(e[1].get("extra_number")))
        _, base, _ = entries[0]
        section = base.get("section", "")
        entries = [(i, r, src) for i, r, src in entries if r is base or not section
                   or not r.get("section_confirmed") or key(r.get("section")) == key(section)]
        if len(entries) < 2:
            continue
        name = base.get("display_name") or base["name"]
        combined = dict(name=alias[0] if alias else name, positions=[i for i, _, _ in entries])
        if not alias:
            combined["manual_added"] = True
        if base.get("preferred_store_label"):
            combined.update(store=base["store"], preferred_store_label=base["preferred_store_label"])
        if any(not r.get("manual_added") for _, r, _ in entries):
            combined["has_linked"] = True
        if section or any(r.get("section") for _, r, _ in entries):
            combined["section"] = section or next(r["section"] for _, r, _ in entries if r.get("section"))
        if base.get("ids"):
            combined["ids"] = [uid for _, r, _ in entries for uid in r["ids"]]
            combined["checked"] = all(r.get("checked") for _, r, _ in entries)
            combined["mixed"] = not combined["checked"] and any(
                r.get("checked") or r.get("mixed") for _, r, _ in entries)
        else:
            combined["members"] = [n for _, r, _ in entries for n in r.get("members", [r["name"]])]
            combined["member_labels"] = {r["name"]: r["display_name"] for _, r, _ in entries if r.get("extra_number")}
            combined["manual_members"] = [n for _, r, _ in entries if r.get("manual_added")
                                          for n in r.get("manual_members", [r["name"]])]
        if inputs is not None:
            if alias:
                _alias_totals(combined, entries, alias)
            else:
                sources = [s for _, _, src in entries for s in src]
                combined.update(summarize(name, sources))
            # Display-only purchase groups bypass the normal approval projection.
            combined.pop("quantity_requirements", None)
            if base.get("ids"):
                for detail in combined["sources"]:
                    detail.setdefault("kind", "meal_plan")
            for field in ("master_ids", "recipe_images"):
                values = list(dict.fromkeys(v for _, r, _ in entries for v in r.get(field, [])))
                if values:
                    combined[field] = values
        result.append(combined)
    format_additions(result)
    return result


def purchase_rows(rows, inputs=None, state=None):
    """Full-list projection. Each original checkbox occurs exactly once."""
    merges = purchase_groups(rows, inputs, state)
    by_position = {row["positions"][0]: row for row in merges}
    hidden = {i for row in merges for i in row["positions"][1:]}
    return [by_position.get(i, row) for i, row in enumerate(rows) if i not in hidden]

