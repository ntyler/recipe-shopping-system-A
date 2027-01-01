"""Whole-onion purchases from counts plus raw chopped volume. No AI or writes."""
import re
from fractions import Fraction as F
from math import ceil
from typing import NamedTuple

from flask import has_request_context, session

from . import shopping_estimate_evidence as evidence, shopping_totals as totals


class Yield(NamedTuple):
    # Cups per bulb. Bounds are planning scenarios, not statistical intervals.
    typical: F
    low: F
    high: F

    def quantities(self, count, cups):
        # Use the same fractional bulb for both requirements. Round only once.
        return tuple(ceil(count + cups / rate) for rate in (self.typical, self.high, self.low))


# Chopped yields, not cooked, dried, or peeled weights. Size names overlap
# between stores. Use the culinary examples below as scenarios, not grades.
SIZES = {
    "small": Yield(F(1, 2), F(1, 4), F(1, 2)),
    "medium": Yield(F(1), F(1, 2), F(1)),
    "large": Yield(F(3, 2), F(1), F(3, 2)),
    "jumbo": Yield(F(2), F(3, 2), F(5, 2)),
}
REFERENCES = (
    dict(label="Onion Association", url="https://www.onions-usa.org/tips-onion-myths-faqs/faqs/"),
    dict(label="MSU Extension", url="https://www.canr.msu.edu/uploads/resources/pdfs/hni24_onions.pdf#page=1"),
    dict(label="Size guide", url="https://culinaryjourneysllc.com/cooking-tips/page/5/"),
    dict(label="Jumbo example", url="https://www.youtube.com/watch?v=uFswIBYaYWc"),
)
_OUNCES = {"oz": F(1), "lb": F(16), "g": F(1_600_000, 45_359_237), "kg": F(1_600_000_000, 45_359_237)}
_WEIGHT = re.compile(r"(\d{1,4}(?:\.\d{1,4})?)(?:\s*[-–]\s*(\d{1,4}(?:\.\d{1,4})?))?"
                     r"\s*(oz|lb|g|kg)\.?(?:\s*(each|ea|per onion))?")
_PRODUCT = re.compile(r"(?:(?:fresh|organic|whole|raw|yellow|white)\s+)*(?:(small|medium|large|jumbo) )?onion(s)?")


def _by_weight(low, high):
    # MSU: 2–2½ cups chopped per raw lb. Include its individual-bulb
    # observations when the weight overlaps a small or medium example.
    upper = high * F(5, 32)
    lower = low / 8
    if low <= 3 <= high:
        lower, upper = min(lower, F(1, 3)), max(upper, F(1, 2))
    if low <= 5 and high >= 4:
        lower, upper = min(lower, F(1, 2)), max(upper, F(2, 3))
    return Yield((low + high) / 16, lower, upper)


def _weight(product, plural):
    size = str(product.get("size") or product.get("package_size") or "").strip().lower()
    match = _WEIGHT.fullmatch(size)
    if not match:
        return None
    first, last, unit, each = match.groups()
    count = str(product.get("package_count") or "").strip()
    if count and not re.fullmatch(r"[1-9]\d?", count):
        return None
    # An uncounted bag, a per-pound price, or an unspecified quantity of
    # onions is not an individual weight. Only divide explicit counted packs.
    if not each and not count and (plural or unit in ("lb", "kg")):
        return None
    divisor = 1 if each else int(count or 1)
    low, high = (F(v) * _OUNCES[unit] / divisor for v in (first, last or first))
    if not 2 <= low <= high <= 24:
        return None
    label = first + ("–" + last if last else "") + " " + unit
    if divisor > 1:
        label = f"{label} for {divisor} onions ({float(low):.1f} oz average)"
    else:
        label += " each"
    return _by_weight(low, high), label, divisor > 1


def _selected_product(name):
    """Only an explicit, still selectable match for this item and store."""
    from . import product_selection_service as products
    key = products.normalize_item_key(name)
    choice = products.shopping_price_choices([key]).get(key) or {}
    product = choice.get("selected_product") or {}
    if not isinstance(product, dict) or not product.get("id") or (
            product["id"] != choice.get("selected_product_id")
            or not (choice.get("manual_override") or choice.get("selected_by_user"))
            or product.get("rejected") or product.get("viable") is False or product.get("variant")
            or product.get("ranking_status") == "rejected"
            or product.get("available") is False or product.get("in_stock") is False
            or str(product.get("availability")).lower() in {"unavailable", "out of stock", "sold out"}):
        return None
    store = product.get("store_key")
    current = products.load_item_state().get(key, {}).get("store")
    if not store or any(s and s != store for s in (current, choice.get("manual_override_store_key"))):
        return None
    title = totals.key(product.get("product_name") or "")
    size = totals.key(products.product_size(product) or "")
    if size and title.endswith(size):
        title = title[:-len(size)].rstrip(" ,-")
    match = _PRODUCT.fullmatch(title)
    if not match:
        return None
    named = match[1] or (size if size in SIZES else "")
    return named, _weight(product, match[2])


def _recipe_size(sources, checks):
    sizes = set()
    for source, check in zip(sources, checks):
        pair = totals._parse(source.get("requirement") or source["quantity"], "onion")
        if not pair:
            return None
        unit = pair[1]
        prep = totals.key(source.get("preparation") or "")
        qualifier, _, rest = prep.partition(" ")
        qualifier = qualifier.rstrip(",")
        if qualifier in SIZES:
            sizes.add(qualifier)
            prep = rest
        sizes.update(filter(None, (totals.key(source.get("size") or ""), check.size)))
        if unit in SIZES:
            sizes.add(unit)
        if unit in ("", "each") or unit in SIZES:
            if prep not in {"", "whole", "chopped", "finely chopped", "diced", "finely diced",
                            "quartered", "sliced", "halved", "minced"}:
                return None
        elif prep not in {"chopped", "finely chopped"}:
            return None
    if len(sizes) > 1 or sizes - SIZES.keys():
        return None
    return next(iter(sizes), "")


def _count_range(low, high):
    return str(low) if low == high else f"{low}–{high}"


def suggest(row, units, checks, *, current=False):
    if set(units) not in ({"each"}, {"each", 0}) or not checks or len(checks) != len(row["sources"]):
        return None
    requested = _recipe_size(row["sources"], checks)
    if requested is None:
        return None
    count = units["each"]
    verified = sum(c.measured for c in checks)
    matched = verified == len(checks)
    reason = f"{verified} of {len(checks)} amounts match the active recipes."
    options = [s.get("label") for s, c in zip(row["sources"], checks) if c.option and s.get("label")]
    if len(options) == 1:
        reason += f" Includes the selected option in {options[0]}."
    fmt = evidence._format
    if 0 not in units:
        # A formerly mixed purchase may now only have counts. Recheck the
        # current components without carrying a removed chopped amount forward.
        if not matched:
            return None
        buy = ceil(count)
        size = requested + " " if requested else ""
        required = f"{fmt(count)} {size}onion{'s' if count != 1 else ''}"
        display = f"{buy} {size}onion{'s' if buy != 1 else ''}"
        explanation = (f"Round {fmt(count)} up once to buy {display}." if count != buy
                       else f"The recipes already total {display}.")
        offer = evidence._offer(buy, "each", "purchase", explanation)
        if offer:
            offer.update(display=display, requirement=required, recipe_confidence="high",
                         recipe_reason=reason, confidence="high", count_range=[buy, buy],
                         confidence_reason="All amounts are counts. Onion size and chopped yield do not affect the total.")
        return offer

    selected = None
    if current and has_request_context() and session.get("user_id"):
        selected = _selected_product(row["name"])
    named, weight = selected or ("", None)
    if named and requested and named != requested:
        return None
    size = requested or named or "medium"
    profile = SIZES[size]
    average = False
    if weight:
        profile, description, average = weight
        if (requested or named) and (profile.high < SIZES[size].low or profile.low > SIZES[size].high):
            return None
        basis = f"Selected product · {description}."
        size = requested or named
    elif named:
        basis = f"Selected product · {named} onions."
    elif requested:
        basis = f"Recipes specify {requested} onions."
    else:
        basis = "Assuming medium onions."

    cups = units[0] / 48
    buy, minimum, maximum = profile.quantities(count, cups)
    stable = minimum == maximum
    level = "low" if not matched else "high" if stable and not average else "medium"
    need = count + cups / profile.typical
    required = (f"{fmt(count)} onion{'s' if count != 1 else ''} + "
                f"{fmt(cups)} cup{'s' if cups != 1 else ''} chopped")
    explain = f"{basis} At {fmt(profile.typical)} cup{'s' if profile.typical != 1 else ''} chopped per onion"
    explain += f", you need {fmt(need)}" + (f", rounded up to {buy}." if need != buy else ".")
    offer = evidence._offer(buy, "each", "purchase", explain, REFERENCES)
    if not offer:
        return None
    margin = (buy - count) * profile.low - cups
    if stable:
        why = f"The full yield range rounds to {buy}."
        if margin > 0:
            why += f" Even at the lower yield, about {fmt(margin)} cup extra remains."
    else:
        why = f"Depending on chopped yield, you may need {_count_range(minimum, maximum)} onions."
    if average:
        why += " A package average cannot verify individual sizes."
    if not matched:
        why += " Check the unmatched recipe amounts."
    offer.update(display="≈ " + " ".join(filter(None, (str(buy), size, "onions" if buy != 1 else "onion"))),
                 requirement=required, recipe_confidence="high" if matched else "low", recipe_reason=reason,
                 confidence=level, confidence_reason=why,
                 yield_range=f"{fmt(profile.low)}–{fmt(profile.high)} cup{'s' if profile.high > 1 else ''} chopped per onion",
                 count_range=[minimum, maximum])
    if not requested and not named and not weight:
        comparisons = []
        for label, scenario in SIZES.items():
            _, lo, hi = scenario.quantities(count, cups)
            comparisons.append(dict(size=label.capitalize(), count=_count_range(lo, hi),
                                    cups=f"{fmt(scenario.low)}–{fmt(scenario.high)}"))
        offer["sizes"] = comparisons
        _, lo, hi = _by_weight(F(7), F(8)).quantities(count, cups)
        if matched and lo == hi and not stable:
            offer["weight_tip"] = f"At 7–8 oz each, {lo} onions cover the full estimated yield range."
    return offer
