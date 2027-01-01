"""Recipe use and purchase yields for the shopping quantity review.

Use the cart's scaled amounts once. Raw recipe data stays inside the account.
Only named culinary actions and numeric servings can accompany an AI request.
"""
import re
from collections import Counter
from fractions import Fraction
from math import ceil

from flask import has_request_context

from . import shopping_estimate_evidence as evidence, shopping_totals as totals
from .shopping_workspace import key as fingerprint
from .shopping_estimate_sources import ActiveIngredients


_ACTIONS = {
    "coating": r"dust|dredge|coat|breading",
    "finishing": r"garnish|finish|scatter|sprinkle|top with",
    "blending": r"blend|puree|purée",
    "simmering": r"simmer|boil|infuse",
    "frying": r"fry|sauté|saute|stir-fry",
    "baking": r"batter|dough|bake|whisk|sift",
    "greasing": r"grease|greasing",
    "seasoning": r"season|to taste",
    "chopping": r"chop|dice|mince|grate",
}
ACTIONS = {k: re.compile(r"\b(?:" + v + r")\b") for k, v in _ACTIONS.items()}
ONION = dict(label="National Onion Association", url="https://www.onions-usa.org/tips-onion-myths-faqs/faqs/")
HERBS = dict(label="America’s Test Kitchen", url="https://www.americastestkitchen.com/articles/3362-our-handy-guide-to-herb-yields")
GINGER = dict(label="Ginger yield", url="https://www.howmuchisin.com/produce_converters/ginger")
MILK = dict(label="Eagle Brand", url="https://www.eaglebrand.com/product/sweetened-condensed-milk/")


def _steps(recipe):
    for step in recipe.get("instructions") or []:
        if isinstance(step, dict):
            step = step.get("instruction") or step.get("text")
        if isinstance(step, str):
            yield from re.split(r"[.!?;\n]", step.lower())


def _usage(name, source, recipe, record):
    """Reduce only relevant sentences to a fixed vocabulary, never free text."""
    ingredient = totals.identity(source.get("ingredient") or name)
    pattern = re.compile(r"(?<!\w)" + re.escape(ingredient) + r"(?:es|s)?(?!\w)")
    lines = [line for line in _steps(recipe) if pattern.search(line)]
    uses = sorted(k for k, action in ACTIONS.items() if any(action.search(line) for line in lines))
    parts = recipe.get("ingredients") or []
    listed = any(isinstance(i, dict) and pattern.search(totals.key(i.get("ingredient"))) for i in parts)
    result = dict(uses=uses, missing=bool(source.get("note")))
    servings = evidence._number(record.get("scaled_servings"))
    if servings and 0 < servings <= 10000:
        result["servings"] = float(servings)
    if listed or lines:
        result["mentioned"] = True
    elif len(parts) >= 3 and any(_steps(recipe)):
        result["mentioned"] = False
    return result


class Review:
    """One batch lookup for both local conversions and contextual model input."""

    def __init__(self, pending):
        keys = {evidence._key(s) for r in pending.values() for s in r["sources"]} - {""}
        self.saved, self.metadata = {}, {}
        if keys and has_request_context():
            self.saved = evidence.recipes.load_saved_recipe_outputs(keys)
            self.metadata = evidence.recipes.load_recipe_ingredients()
        self.context = {}
        active = ActiveIngredients(self.saved, self.metadata)
        checks = {item: [active.check(totals.identity(s.get("ingredient") or row["name"]), s, evidence._key(s))
                         for s in row["sources"]] for item, row in pending.items()}
        self.conflicts = {i for i, states in checks.items() if any(c.active is False for c in states)}
        eligible = {i: r for i, r in pending.items() if i not in self.conflicts}
        self.offers = evidence.proposals(eligible, originals=self.saved, metadata=self.metadata, checks=checks)
        for item, row in eligible.items():
            if item in self.offers or (row.get("review_hint") or {}).get("kind") == "cleanup":
                continue
            name = totals.identity(row["name"])
            uses = []
            for source, check in zip(row["sources"], checks[item]):
                key = evidence._key(source)
                recipe, record = self.saved.get(key), self.metadata.get(key)
                if recipe and record and record.get("shopping_active") is not False:
                    usage = _usage(name, source, recipe, record)
                    if check.active:
                        usage["mentioned"] = True
                    uses.append(usage)
                else:
                    uses.append(None)
            if any(uses):
                self.context[item] = [u for u in uses if u]
            offer = _purchase(name, row, uses, checks[item])
            if offer:
                self.offers[item] = offer
        for item, offer in self.offers.items():
            if offer.get("confidence_reason") and any(c.inferred for c in checks[item]):
                offer["confidence_reason"] += " Some saved recipe amounts were originally inferred."

    def model_context(self, item):
        # Never imply that a truncated sample covers every missing recipe.
        uses = self.context.get(item, [])
        return sorted(uses, key=lambda u: not u["missing"])[:16]

    def version(self, item):
        return fingerprint(self.context.get(item, []))


def _offer(amount, unit, reason, reference=None, confidence="medium"):
    result = evidence._offer(amount, unit, "purchase", reason, [reference] if reference else [])
    if result:
        result["confidence"] = confidence
    return result


def _onions(row, units, checks):
    # A chopped volume is a produce yield. Never convert powder, flakes or cooked onions.
    if set(units) != {"each", 0}:
        return None
    for source in row["sources"]:
        pair = totals._parse(source.get("requirement") or source["quantity"], "onion")
        prep = totals.key(source.get("preparation"))
        if not pair:
            return None
        if pair[1] in ("", "each"):
            if prep not in {"", "whole", "medium", "chopped", "finely chopped", "diced",
                            "finely diced", "quartered", "sliced", "halved", "minced"}:
                return None
        elif prep not in {"chopped", "finely chopped"}:
            return None
    count, cups = units["each"], units[0] / 48
    need = count + cups
    buy = ceil(need)
    required = (f"{evidence._format(count)} onion{'s' if count != 1 else ''} + "
                f"{evidence._format(cups)} cup{'s' if cups != 1 else ''} chopped")
    selected = [s.get("label") for s, c in zip(row["sources"], checks) if c.option and s.get("label")]
    detail = f"Includes the selected option in {selected[0]}. " if len(selected) == 1 else ""
    detail += "Allow 1 medium onion per cup chopped."
    if need != buy:
        detail += f" Round {evidence._format(need)} up to {buy} whole onions."
    verified = bool(checks) and all(c.measured for c in checks)
    offer = _offer(buy, "each", detail, ONION, confidence="medium" if verified else "low")
    if offer:
        offer.update(display=f"≈ {buy} medium onion{'s' if buy != 1 else ''}", requirement=required,
                     confidence_reason=("All amounts match. Onion size and chopped yield vary." if verified else
                                        "Some amounts are unverified and onion size affects the yield."))
    return offer


def _purchase(name, row, uses, checks):
    sources = row["sources"]
    if not sources or row.get("missing_demand"):
        return None
    if (name in {"bouillon cube", "bouillon cubes", "stock cube", "stock cubes"}
            and len(sources) == 1 and sources[0].get("addition") and not sources[0].get("url")
            and not sources[0].get("quantity") and not row.get("totals")):
        offer = _offer(1, "package", "Optional pantry purchase. No linked recipe specifies cubes. "
                       "Check for broth or stock already on the list before buying.", confidence="low")
        return dict(offer, unlinked=True)
    # Counts plus a specified weight can stay separate even in a saved plan
    # with no live recipe. Never substitute live instructions for plan snapshots.
    counted = name in {"potato", "potatoes"}
    if not counted and not all(uses):
        return None
    units, forms = Counter(), set()
    labeled_cans = True
    absent = []
    for source, use in zip(sources, uses):
        if (any(source.get(k) for k in ("variant", "purchase", "package_size", "size", "missing"))
                or totals.identity(source.get("ingredient") or name) != name):
            return None
        raw = source.get("requirement", source["quantity"])
        if use and use.get("mentioned") is False:
            absent.append(source)
            continue
        if source.get("note"):
            return None
        pair = totals._parse(raw, name)
        if not pair:
            return None
        amount, unit = pair
        if not unit and not totals._countable(name):
            return None
        prep = totals.key(source.get("preparation"))
        labeled_cans &= prep == ("14 oz" if unit == "can" else "")
        family, scale = totals._UNITS.get(unit, (unit or "each", 1))
        units[family] += amount * scale
        forms.add(prep)
    if len(absent) == 1 and units:
        return _discrepancy(name, row, absent[0], units)
    if absent or (not counted and any(u.get("mentioned") is not True for u in uses)):
        return None
    # US volume in teaspoons, metric mass in grams. Preserve package qualifiers.
    if name == "onion":
        return _onions(row, units, checks)
    if name == "all-purpose flour" and set(units) == {0, 2} and forms == {""}:
        cups = units[0] / 48
        rate = evidence.GRAMS_PER_CUP[name]
        return _offer(cups * rate + units[2], "gram",
                      f"Allow {rate} g per cup for {evidence._format(cups)} cups, plus "
                      f"{evidence._format(units[2])} g already weighed. Cup weights vary.",
                      evidence.WEIGHT_SOURCE)
    if name == "sweetened condensed milk" and set(units) == {0, "can"}:
        if not labeled_cans:
            return None
        # A 14 oz can weighs about 396 g. The product label gives 39 g per 2 tbsp.
        extra = units[0] / 6 * 39
        return _offer(ceil(units["can"] + extra / 396), "can",
                      f"Use 14 oz cans. The measured portion adds about {evidence._format(extra)} g "
                      "at 39 g per 2 tbsp. Round up to whole cans.", MILK)
    if name == "cilantro" and set(units) == {0} and forms <= {"", "chopped", "finely chopped"}:
        if not all(s.get("preparation") or "chopping" in u["uses"] for s, u in zip(sources, uses)):
            return None
        cups = units[0] / 48
        return _offer(ceil(cups), "bunch", f"Allow about 1 cup chopped per 3 oz bunch for "
                      f"{evidence._format(cups)} cups. Bunch sizes vary. Keep tender stems for blending.", HERBS)
    if name in {"ginger", "fresh ginger"} and set(units) == {0} and forms <= {
            "grated, fresh", "thinly sliced, fresh", "fresh, grated", "grated", "thinly sliced"}:
        return _offer(ceil(units[0] / 12), "ounce", "Allow roughly 4 tbsp per ounce of fresh root, "
                      "rounded up for trimming. Measure grated and sliced portions separately.", GINGER)
    if counted and set(units) == {"each", 1} and forms <= {
            "", "small", "medium", "medium, waxy", "large", "diced", "starchy"}:
        return dict(status="accepted", method="purchase", confidence="high", entry="",
                    display=f"{evidence._format(units['each'])} potatoes + "
                            f"{evidence._format(units[1] / 16)} lb",
                    explanation="Keep count and weight separate. Buy the counted sizes plus the "
                                "additional weight, using the varieties shown in the recipe details.")


def _discrepancy(name, row, source, units):
    """An absent ingredient may be an intentional addition. Require individual review."""
    label = source.get("label") or "One linked recipe"
    if not source["quantity"] and source.get("note") == "Amount unspecified" and len(row["totals"]) == 1:
        pair = totals._parse(row["totals"][0].partition(" · ")[0], name)
        if pair and pair[1]:
            return _offer(*pair, f"The main ingredients and directions for {label} omit this item. "
                          "Only the other amounts are included. Check any selected options or additions.",
                          confidence="low")
    if (name == "onion" and set(units) == {"each"} and not source.get("note")
            and source.get("preparation") == "chopped"):
        pair = totals._parse(source["quantity"], name)
        if pair and pair[1] == "cup":
            with_extra = ceil(units["each"] + pair[0])
            return _offer(ceil(units["each"]), "each", f"The main ingredients and directions for {label} omit onion. "
                          f"To include the extra chopped amount on the list, buy {with_extra} medium onions "
                          "in total, allowing about a cup per onion.", confidence="low")
