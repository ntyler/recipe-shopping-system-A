"""Independent shopping arithmetic. These results are read-only and never signed."""
from collections import Counter, defaultdict
from fractions import Fraction
from math import ceil
import re

from . import shopping_estimate_evidence as evidence
from . import shopping_recipe_analysis as analysis
from . import shopping_review_rules as rules
from . import shopping_ginger_yields as ginger
from . import shopping_totals as totals
from . import shopping_weights as weights


def number(n):
    if n.denominator <= 12:
        return totals._compact(totals.format_fraction(n))
    return f"{float(n):.4f}".rstrip("0").rstrip(".") or str(n)


def _amount(source):
    return source.get("requirement") or source.get("quantity") or ""


def _read(row, count_unit=None):
    parts = []
    for src in row["sources"]:
        if any(src.get(k) for k in ("missing", "unit_review_required", "variant")):
            return []
        if src.get("note") and not (count_unit and src["note"] == "Unit unspecified"):
            return []
        parsed = totals._parse(_amount(src), row["name"])
        if not parsed or parsed[0] <= 0:
            return []
        parts.append((src, parsed[0], parsed[1] or count_unit or "each"))
    return parts


def _form(src):
    return totals.key(src.get("preparation") or src.get("_review_form"))


def _rice_parts(name, parts):
    rice = Counter()
    variety = name.removeprefix("cooked ")
    for src, qty, unit in parts:
        ingredient = totals.key(src.get("ingredient") or name)
        prep = _form(src)
        state = evidence._rice_state(f"{name} {ingredient} {prep}")
        family, ratio = totals._UNITS.get(unit, (None, None))
        if (family != 0 or ingredient.removeprefix("cooked ") != variety or not state
                or re.search(r"\b(ready|instant|leftover|precooked|pre-cooked|pouch|frozen|microwave)\b", prep)):
            return None
        rice[state] += qty * ratio / 48
    return rice


def _cup_total(parts):
    if all(totals._UNITS.get(unit, (None,))[0] == 0 for _, _, unit in parts):
        return sum(qty * totals._UNITS[unit][1] for _, qty, unit in parts) / 48


def _infer(rows):
    # Consult current recipe directions only for missing forms. Do not forward any
    # free text, titles or identifiers, or use current recipes for plan snapshots.
    missing = [(totals.key(r["name"]), s) for r in rows
               if totals.key(r["name"]) in evidence.RICE | {"cilantro"}
               for s in r["sources"] if not s.get("preparation") and evidence._key(s)]
    if not missing:
        return
    saved = evidence.recipes.load_saved_recipe_outputs({evidence._key(s) for _, s in missing})
    for name, src in missing:
        recipe = saved.get(evidence._key(src)) or {}
        if name in evidence.RICE:
            state = evidence._instruction_state(name, recipe)
            if state:
                src["_review_form"] = state
        elif any(re.search(r"\bchop(?:ped)?\b.{0,36}\bcilantro\b|\bcilantro\b.{0,24}\bchop(?:ped)?\b", line)
                 for line in analysis._steps(recipe)):
            src["_review_form"] = "chopped"


def annotate(rows, purchases, state, current):
    """Share purchase guidance across review batches, keeping all native sources."""
    if current:
        _infer(rows)
    for purchase in purchases:
        members = [rows[p] for p in purchase["positions"]]
        if not any(r.get("quantity_group") for r in members):
            labels = " + ".join(f"{r['primary']['display']} {r['name']}" for r in members)
            for r in members:
                r["_shared"] = f"{labels} → {purchase['primary']['display']} {purchase['name']} together."

    groups = defaultdict(list)
    for row in rows:
        name = totals.key(row["name"])
        variety = name.removeprefix("cooked ")
        if variety not in evidence.RICE and name not in {"cilantro", "cilantro leaves"}:
            continue
        selected = state.get(name) or {}
        parts = _read(row)
        if (not parts or row.get("quantity_group") or row.get("extra_number")
                or any(row.get(k) or selected.get(k) for k in ("brand", "variant", "size", "package_size", "sku"))
                or any(s.get(k) for s, _, _ in parts for k in (
                    "purchase", "addition", "size", "package_size", "plan_ref", "optional"))
                or any(not s.get("url") for s, _, _ in parts)):
            continue
        store = totals.key(selected.get("store") or row.get("store"))
        if variety in evidence.RICE:
            rice = _rice_parts(name, parts)
            if rice:
                groups[(variety, store)].append((row, rice))
        elif (name == "cilantro" and all(_form(s) in {"chopped", "finely chopped"} for s, _, _ in parts)
              or name == "cilantro leaves" and all(_form(s) in {"", "fresh"} for s, _, _ in parts)):
            cups = _cup_total(parts)
            if cups:
                groups[("cilantro", store)].append((row, Counter({"leaves" if "leaves" in name else "chopped": cups})))
    for (product, _), entries in groups.items():
        if len(entries) < 2:
            continue
        amounts = sum((v for _, v in entries), Counter())
        if product == "cilantro":
            if not amounts["leaves"] or not amounts["chopped"]:
                continue
            message = (f"Cilantro for all recipes · {number(amounts['chopped'])} cups chopped plus "
                       f"{number(amounts['leaves'])} cups leaves. Allow extra leaves beyond the chopped portion.")
        else:
            cooked, dry = amounts["cooked"], amounts["dry"]
            total = dry + cooked / evidence.RICE_YIELD
            total_label = number(total) if total.denominator <= 12 else weights.number(total)
            message = (f"Across {len(entries)} {product} entries · {number(cooked)} cups cooked"
                       + (f" + {number(dry)} cup{'s' if dry > 1 else ''} dry" if dry else "")
                       + f" ≈ {total_label} cups dry in total at {evidence.RICE_YIELD}∶1. Count once if cooking from dry.")
        for row, _ in entries:
            row["_shared"] = message


def _target(name, target):
    # Use the quantity the shopper actually sees, including mixed measures.
    result = []
    for line in target["display"].lstrip("≈ ").split(" + "):
        raw = line.partition(" · ")[0].removesuffix(" dry")
        parsed = totals._parse(raw, name)
        if not parsed:
            return []
        result.append((raw, parsed[0], parsed[1] or "each"))
    return result


def _sum(lines):
    amounts = Counter()
    for _, qty, unit in lines:
        dimension, factor = weights.measure(unit)
        amounts[dimension] += qty * factor
    return amounts


def _precision(text, unit):
    # Only decimals supply a rounding interval. Do not treat integer or fractional
    # measures as approximate, or allow tolerance to grow with the list length.
    decimal = re.match(r"^\d*\.(\d{2,6})\b", text)
    if decimal:
        return weights.measure(unit)[1] / (2 * 10 ** len(decimal[1]))
    return Fraction()


def _decimal(value):
    """Compact model input only. All decisions use the unrounded fractions."""
    return f"{float(value):.8f}".rstrip("0").rstrip(".")


def _comparison(expected, target, unit, **extra):
    return dict(expected=_decimal(expected), target=_decimal(target), unit=unit, **extra)


def _normal_unit(dimension, parts):
    # A US source and a metric source of the same dimension share a metric base.
    families = {totals._UNITS.get(u, (None,))[0] for _, _, u in parts}
    if dimension == "mass":
        return "gram" if 2 in families else "ounce"
    if dimension == "volume":
        return "milliliter" if 3 in families else "teaspoon"
    return dimension


def _normalized(amounts, parts):
    values = {}
    for dimension, value in sorted(amounts.items()):
        unit = _normal_unit(dimension, parts)
        values[totals._SHORT.get(unit, unit)] = _decimal(value / weights.measure(unit)[1])
    return values


def _by_unit(parts):
    amounts = Counter()
    for _, amount, unit in parts:
        amounts[unit] += amount
    return {totals._SHORT.get(u, u): _decimal(n) for u, n in amounts.items()}


def _result(kind, reason, rule=""):
    return dict(kind=kind, reason=reason, rule=rule)


def _purchase(offer, wanted, rule):
    amount = totals._parse(offer["entry"], "")
    if not amount:
        return None
    matched = _sum([("", *amount)]) == wanted
    kind = "purchase" if matched else "conversion"
    result = _result(kind, offer["explanation"], rule)
    qty, unit = amount
    dimension, scale = weights.measure(unit or "each")
    if set(wanted) == {dimension}:
        result["comparison"] = _comparison(qty, wanted[dimension] / scale, unit or "each")
    return result


def _special(name, parts, wanted, target):
    if any(s.get("purchase") or s.get("size") or totals.identity(s.get("ingredient") or name) != name
           for s, _, _ in parts):
        return None
    if name == "sweetened condensed milk":
        cans = teaspoons = Fraction()
        for src, amount, unit in parts:
            family, ratio = totals._UNITS.get(unit, (None, None))
            label = totals.key(src.get("package_size") or src.get("preparation"))
            if unit == "can" and re.fullmatch(r"14\s*oz", label):
                cans += amount
            elif family == 0 and not label:
                teaspoons += amount * ratio
            else:
                return None
        if cans and teaspoons:
            return _purchase(analysis.condensed_purchase(cans, teaspoons), wanted,
                             "14 oz can = about 396 g. 2 tbsp = 39 g. Round up once to whole cans.")
    if any(s.get("package_size") for s, _, _ in parts):
        return None
    if name == "cilantro" and "bunch" in wanted and all(
            _form(s) in {"chopped", "finely chopped"} for s, _, _ in parts):
        cups = _cup_total(parts)
        if cups:
            return _purchase(analysis.cilantro_purchase(cups), wanted, "Assume 1 cup chopped per 3 oz bunch.")
    if name in {"ginger", "fresh ginger"} and set(wanted) == {"mass"}:
        estimate = ginger.estimate(parts)
        if estimate:
            result = estimate.check(wanted["mass"])
            result["comparison"] = _comparison(ceil(estimate.high), wanted["mass"] / ginger.GRAMS_PER_OUNCE, "oz",
                                               minimum=_decimal(estimate.low), maximum=str(estimate.shopping_limit))
            return result
        if any(weights.measure(unit)[0] == "volume" for _, _, unit in parts):
            return _result("conversion", "Confirm how the fresh ginger is prepared before estimating root weight.")
    if name.endswith(" pepper"):
        offer = evidence._peppers(parts)
        if offer:
            return _purchase(offer, wanted, "Allow one extra fresh pepper for up to 1 tbsp minced.")
    if name in evidence.RICE:
        rice = _rice_parts(name, parts)
        if rice and rice["cooked"] and (rice["dry"] or target["display"].endswith(" dry")):
            cooked, dry = rice["cooked"], rice["dry"]
            expected = dry + cooked / evidence.RICE_YIELD
            match = (set(wanted) == {"volume"} and
                     abs(expected - wanted["volume"] / weights.CUP_ML) <= Fraction(1, 200))
            result = _result("purchase" if match else "conversion",
                             f"{number(cooked)} cups cooked ÷ {evidence.RICE_YIELD} + {number(dry)} cup dry "
                             f"≈ {number(expected)} cups dry. Yield varies by variety.",
                             f"Target is dry. Use {evidence.RICE_YIELD} cups cooked per cup dry.")
            if set(wanted) == {"volume"}:
                result["comparison"] = _comparison(expected, wanted["volume"] / weights.CUP_ML,
                                                   "cup dry", tolerance="0.005")
                result["subtotals"] = dict(cooked_cups=_decimal(cooked), dry_cups=_decimal(dry),
                                           cooked_per_dry=evidence.RICE_YIELD,
                                           converted_dry_cups=_decimal(cooked / evidence.RICE_YIELD))
            return result
        if not rice and any(evidence._rice_state(_form(s)) == "cooked" for s, _, _ in parts):
            return _result("conversion", "Confirm the rice state before combining cooked and unspecified cups.")
    return None


def _labeled_packages(parts, wanted):
    # Only expand an explicit label into a requested physical dimension.
    converted = []
    for src, qty, unit in parts:
        if unit in totals._PACKAGED and unit not in wanted:
            label = totals._parse(src.get("package_size") or src.get("preparation") or "", "")
            if not label or weights.measure(label[1])[0] not in {"volume", "mass"}:
                return None
            qty, unit = qty * label[0], label[1]
        converted.append((src, qty, unit))
    return converted


def calculate(row, target):
    """Re-sum the sources once. Never substitute the saved or projected subtotal."""
    name = totals.identity(row["name"])
    sources = row["sources"]
    if sources and all((s.get("addition") or {}).get("standalone") and not s.get("url") for s in sources):
        return _result("standalone", "Added separately. No recipe sets this quantity. Keep the amount you want.",
                       "Standalone shopping choice. No recipe total to verify.")
    # Only the same validated count rule used to propose the unit may fill it here.
    count = rules.count_hint(row) if target.get("method") == "count" else None
    parts = _read(row, count["unit"] if count else None)
    lines = _target(name, target)
    if not parts or not lines or row.get("missing_demand"):
        return None
    result = _compare(name, parts, lines, target)
    if result is not None:
        if count:
            result["rule"] = f"Count as {count['unit']}. Verify each original amount without changing it."
        summary = result.setdefault("subtotals", {})
        if "cooked_cups" not in summary and "root_oz" not in summary:
            summary["by_unit"] = _by_unit(parts)
    return result


def _compare(name, parts, lines, target):
    wanted = _sum(lines)
    result = _special(name, parts, wanted, target)
    if result:
        return result
    converted = _labeled_packages(parts, wanted)
    if not converted:
        return None
    actual = _sum(converted)
    basis = ""
    extra = {}
    if converted != parts:
        extra["unpacked"] = _by_unit(converted)
    weighted = weights.mixed_weight(name, parts)
    if weighted and set(wanted) == {"mass"}:
        cups, grams = weighted
        rate = weights.GRAMS_PER_CUP[name]
        actual = {"mass": cups * rate + grams}
        extra.update(cups=_decimal(cups), grams_per_cup=_decimal(rate), weighed_g=_decimal(grams),
                     converted_g=_decimal(cups * rate))
        basis = f"{number(cups)} cups × {number(rate)} g/cup + {number(grams)} g = {number(actual['mass'])} g."
    if set(actual) != set(wanted):
        return None
    units = converted + lines
    if len(actual) != 1:
        # Mixed count/weight purchase offers keep both terms in their display.
        purchase = target.get("method") == "purchase" and set(actual) == {"each", "mass"}
        if actual == wanted and (target.get("mode") == "separate" or purchase):
            values = _normalized(actual, units)
            label = " + ".join(f"{v} {k}" for k, v in values.items())
            return dict(_result("exact", "Count and weight agree independently. Keep the listed sizes and forms separate."),
                        comparison=dict(expected=label, target=label, unit="separate"), subtotals=dict(separate=values))
        return None
    dimension, value = next(iter(actual.items()))
    _, _, unit = lines[0]
    if len(lines) > 1:
        unit = {"volume": "teaspoon", "mass": "ounce"}.get(dimension, unit)
    factor = weights.measure(unit)[1]
    shown = number(value / factor)
    label = totals._SHORT.get(unit) or (totals.display_unit(unit, shown) if value > factor and unit != "each" else unit)
    math = basis or (f"One source calls for {shown} {label}." if len(parts) == 1
                     else f"{len(parts)} sources total {shown} {label}.")
    raw = wanted[dimension]
    canonical = "gram" if basis else _normal_unit(dimension, units)
    scale = weights.measure(canonical)[1]
    unit_name = totals._SHORT.get(canonical, canonical)
    if name.removeprefix("cooked ") in evidence.RICE and dimension == "volume":
        rice = _rice_parts(name, parts)
        if rice:
            extra.update(dry_cups=_decimal(rice["dry"]), cooked_cups=_decimal(rice["cooked"]))
            scale, unit_name = weights.CUP_ML, "cup dry"
            if rice["cooked"]:
                # The source and display are both cooked here. Mixed-state purchases are handled above.
                extra.update(cooked_per_dry=evidence.RICE_YIELD,
                             converted_dry_cups=_decimal(rice["cooked"] / evidence.RICE_YIELD))
                scale *= evidence.RICE_YIELD
    delta = abs(value - raw)
    tolerance = Fraction()
    if dimension in {"volume", "mass"}:
        def precision_in_base(src, u):
            step = _precision(_amount(src), u)
            if basis and weights.measure(u)[0] == "volume":
                return step * weights.GRAMS_PER_CUP[name] / weights.CUP_ML
            return step
        precision = max([precision_in_base(s, u) for s, _, u in converted] +
                        [_precision(text, u) for text, _, u in lines])
        tolerance = min(precision, value / 100)
    comparison = _comparison(value / scale, raw / scale, unit_name)
    if tolerance and delta:
        comparison.update(tolerance=_decimal(tolerance / scale), delta=_decimal(delta / scale))

    def finish(kind, reason, rule=""):
        return dict(_result(kind, reason, rule), comparison=comparison, subtotals=extra)

    if delta == 0:
        return finish("exact", math)
    if dimension == "each" and value.denominator != 1 and raw == ceil(value):
        extra["unrounded_count"] = _decimal(value)
        comparison["expected"] = str(ceil(value))
        return finish("purchase", f"{number(value)} needed. Round up once to {ceil(value)} whole items.",
                      "Round up the combined count once.")
    if delta <= tolerance:
        return finish("rounding", math + " The difference fits the displayed decimal precision.",
                      "Allow half a unit of the last decimal place, at most 1%.")
    if weighted:
        return finish("conversion", math + " Check the assumed cup weight.")
    if any(s.get("optional") for s, _, _ in parts):
        return finish("unsure", math + " Check whether the optional amounts are needed.")
    return finish("difference", math + " This differs from the shopping total.")


def reconcile(answer, local, *, problem=None):
    """Retain the provider's verdict for inspection, even if its arithmetic fails."""
    if problem:
        return dict(kind="unsure", reason=problem, model=answer)
    if not local:
        if answer.get("conflict") or answer["kind"] == "difference":
            return dict(kind="unsure", reason="Compare the source units and forms. The AI difference could not "
                        "be confirmed independently.", model=answer)
        return dict(answer, model=answer)
    kind = local["kind"]
    concerns = {"missing": "Check whether an ingredient amount is missing.",
                "duplicate": "Check for duplicate ingredient sources.",
                "incompatible": "Check these ingredient forms or package sizes.",
                "unusual": "Check whether this quantity suits the recipes."}
    if (answer["kind"] == "unsure" and answer.get("issue") in concerns
            and not answer.get("conflict") and kind in ("exact", "purchase", "rounding")):
        return dict(kind="unsure", reason=local["reason"] + " " + concerns[answer["issue"]], model=answer)
    if kind == "exact":
        kind = "verified" if answer["kind"] == "verified" and not answer.get("conflict") else "calculated"
    return dict(kind=kind, reason=local["reason"], model=answer)
