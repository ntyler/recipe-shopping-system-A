"""Shopping suggestions based on the current user's saved recipe evidence.

Calculations here are read-only. Never rewrite a recipe or infer a change to its
serving count. Only a suggestion and a short explanation leave this module.
"""
import re
from fractions import Fraction
from math import ceil

from flask import has_request_context

from . import recipe_quantity_service as recipes
from . import shopping_totals as totals
from .ingredient_option_service import ingredient_requirement
from .recipe_url_service import normalize_recipe_url_key
from .shopping_weights import BAKING as WEIGHT_SOURCE, BUTTER, GRAMS_PER_CUP, measure, mixed_weight

RICE = {"rice", "white rice", "long-grain rice", "long-grain white rice",
        "long grain rice", "long grain white rice"}
RICE_YIELD = 3
# These can also be checked against a saved recipe during an explicit review.
WEIGHTS = BUTTER | {"granulated sugar", "white granulated sugar", "granulated white sugar", "honey"}
RICE_SOURCE = dict(label="Nebraska Extension",
                   url="https://food.unl.edu/article/nutrition-education-program-nep/all-about-cooking-rice/")


def _key(source):
    if source.get("kind") or source.get("snapshot") or not source.get("url"):
        return ""
    return normalize_recipe_url_key(source["url"])


def _number(value):
    # Accept an explicit serving label but never read the first number of
    # a range or assume a count of cookies is the number of diners.
    text = str(value or "").strip().lower()
    text = re.sub(r"^serves\s+|\s+servings?$", "", text)
    try:
        return recipes.parse_quantity_fraction(text)
    except (ValueError, ZeroDivisionError):
        return None


def _match(name, ingredients, *, allow_options=False):
    # Match a single actual ingredient, never a substring such as peanut butter.
    aliases = {name}
    if name == "unsalted butter":
        aliases.add("butter")
    matches = [i for i in ingredients if isinstance(i, dict)
               and totals.identity(i.get("ingredient") or "") in aliases]
    if len(matches) != 1:
        return None
    item = matches[0]
    if any(item.get(k) for k in ("optional", "alternatives", "package_size", "unit_review_required")):
        return None
    if not item.get("substitutions") or allow_options:
        return item


def _butter_option(item, key):
    # An empty unsalted-butter substitute may borrow the original amount as
    # a rough estimate. Never transfer an amount between unrelated components.
    if totals.identity(item["ingredient"]) != "butter":
        return False
    requirement = ingredient_requirement(item)
    choices = recipes.load_recipe_option_selections(key)
    selected = choices.get(requirement["id"], requirement["default_option_id"])
    option = next((o for o in requirement["options"] if o["id"] == selected), None)
    if not option or option["option_type"] == "original":
        return False
    matches = [i for i in option["items"] if totals.identity(i.get("ingredient") or "") == "unsalted butter"]
    if len(matches) != 1:
        return False
    # Some imports flag every alternative component as optional. Only use
    # such a component when the shopper actually selected this option.
    if matches[0].get("optional") and choices.get(requirement["id"]) != option["id"]:
        return False
    return not any(matches[0].get(k) for k in (
        "quantity", "base_quantity", "unit", "base_unit", "unit_review_required", "package_size"))


def _original(name, source, originals, metadata):
    """Use a unique saved amount only when the serving basis is verifiable."""
    key = _key(source)
    saved, current = originals.get(key), metadata.get(key)
    if not saved or not current or current.get("shopping_active") is False:
        return None
    item = _match(name, saved.get("ingredients") or [], allow_options=name == "unsalted butter")
    if not item or (item.get("substitutions") and not _butter_option(item, key)):
        return None
    base = _number(recipes.recipe_base_servings(saved))
    served = _number(current.get("scaled_servings"))
    current_base = _number(current.get("base_servings"))
    if not base or not served or base != current_base:
        return None
    qty = recipes.recipe_base_ingredient_quantity(item, saved)
    unit = recipes.recipe_base_ingredient_unit(item, saved)
    pair = totals._parse(f"{qty or ''} {unit or ''}", name)
    if not pair or not pair[1]:
        return None
    return (pair[0] * served / base, pair[1]), totals.identity(item["ingredient"]) != name


def _rice_state(preparation):
    preparation = preparation.lower()
    words = set(re.findall(r"[a-z]+", preparation))
    dry = bool(words & {"uncooked", "raw", "dry"})
    if re.search(r"\b(?:before cooking|to be cooked|not cooked|parboiled|instant|partially cooked)\b", preparation):
        return None
    cooked = "cooked" in words or bool(re.search(r"\b(?:measured )?after cooking\b", preparation))
    if dry == cooked:
        return None
    return "dry" if dry else "cooked"


def rice_purchase(name, details):
    """Offer a dry alternative to an exact cooked volume, keeping pantry demand intact."""
    product = totals.key(name)
    variety = product.removeprefix("cooked ")
    if variety not in RICE or not details:
        return None
    cups = Fraction()
    for source in details:
        if not source.get("url") or any(source.get(k) for k in (
                "missing", "note", "addition", "variant", "size", "package_size", "purchase")):
            return None
        ingredient = totals.key(source.get("ingredient") or name)
        if ingredient.removeprefix("cooked ") != variety:
            return None
        prep = source.get("preparation") or ""
        if re.search(r"\b(?:ready|instant|pouch|frozen|leftover|precooked|pre-cooked|microwave)\b", prep, re.I):
            return None
        if _rice_state(f"{product} {ingredient} {prep}") != "cooked":
            return None
        pair = totals._parse(source.get("requirement") or source["quantity"], name)
        if not pair or pair[0] <= 0:
            return None
        family, scale = totals._UNITS.get(pair[1], (None, None))
        if family != 0:
            return None
        cups += pair[0] * scale / 48
    dry = cups / RICE_YIELD
    def label(value):
        return f"{_format(value)} cup{'s' if value > 1 else ''}"
    return dict(cooked=label(cups), dry=label(dry), dry_cups=str(dry),
                explanation=f"For {label(cups)} cooked rice, start with about {label(dry)} dry. "
                            f"Use one amount only. Yield varies by variety (about {RICE_YIELD} cups cooked per cup dry).",
                references=[RICE_SOURCE])


# Require a rice-specific instruction. A simmer elsewhere in the dish is
# insufficient evidence. Ignore "rice vinegar", "rice flour" and similar terms.
_ADD_RICE = re.compile(r"\b(?:add|stir in|pour in)\b[^.;\n]{0,55}?\brice\b"
                       r"(?!\s+(?:flour|vinegar|wine|noodles?|milk|starch|paper)\b)")
_COOK = re.compile(r"^[\s,]*(?:and |then )?(?:simmer|cook|boil)\b(?: for)?\s+"
                   r"(\d{1,2})(?:\s*(?:[-–—]|to)\s*\d{1,2})?\s*(?:minutes?|mins?)\b")


def _instruction_state(name, recipe):
    item = _match(name, recipe.get("ingredients") or [])
    if not item:
        return None
    states = set()
    explicit = _rice_state(str(item.get("preparation") or ""))
    if explicit:
        states.add(explicit)
    for step in recipe.get("instructions") or []:
        if isinstance(step, dict):
            step = step.get("instruction") or step.get("text")
        if not isinstance(step, str):
            continue
        text = " ".join(step.lower().split())
        for match in _ADD_RICE.finditer(text):
            form = re.search(r"\b(cooked|uncooked|dry|raw)\s+(?:white\s+)?rice$", match.group())
            if form:
                states.add(_rice_state(form[1]))
                continue
            timing = _COOK.match(text[match.end():])
            if timing and 10 <= int(timing[1]) <= 60:
                states.add("dry")
    return states.pop() if len(states) == 1 else None


def _format(amount):
    if amount.denominator in (1, 2, 3, 4, 8):
        return totals._compact(recipes.format_fraction(amount))
    return f"{float(amount):.2f}".rstrip("0").rstrip(".")


def _offer(amount, unit, method, explanation, references=(), *, dry=False, rough=False):
    if not 0 < amount <= 1_000_000:
        return None
    number = recipes.format_fraction(amount) if amount.denominator in (1, 2, 3, 4, 8) else _format(amount)
    entry = f"{number} {unit}"
    if not totals._parse(entry, ""):
        return None
    label = totals._format(unit, amount, [unit]).replace(recipes.format_fraction(amount), _format(amount), 1)
    if unit == "each":
        label += " each"
    if dry:
        label += " dry"
    return dict(status="accepted", method=method, display="≈ " + label, entry=entry,
                confidence="low" if rough else "medium", explanation=explanation, references=list(references))


def _rice(name, parts, originals):
    dry = cooked = Fraction()
    inferred = []
    for source, amount, unit in parts:
        family, scale = totals._UNITS.get(unit, (None, None))
        if family != 0:
            return None
        cups = amount * scale / 48
        prep = source.get("preparation") or ""
        state = _rice_state(prep)
        if not state and not prep:
            state = _instruction_state(name, originals.get(_key(source), {}))
            if state:
                inferred.append(f"The directions for {source.get('label') or 'this recipe'} suggest "
                                f"{_format(cups)} cup{'s' if cups > 1 else ''} of {state} rice.")
        if state == "dry":
            dry += cups
        elif state == "cooked":
            cooked += cups
        else:
            return None
    notes = inferred[:2]
    if cooked:
        notes.append(f"{_format(cooked)} cups cooked ÷ {RICE_YIELD} + {_format(dry)} cup{'s' if dry > 1 else ''} dry. "
                     "Yield varies by rice variety.")
    else:
        notes.append("Combined the dry measurements only.")
    return _offer(dry + cooked / RICE_YIELD, "cup", "rice", " ".join(notes),
                  [RICE_SOURCE] if cooked else [], dry=True)


def _peppers(parts):
    # A shopping allowance for a small amount of mince, not a fixed pepper size.
    count = tsp = Fraction()
    for source, amount, unit in parts:
        prep = (source.get("preparation") or "").lower()
        family, scale = totals._UNITS.get(unit, (None, None))
        if unit in ("each", "piece", "") and re.fullmatch(
                r"(?:(?:seeded|deseeded)(?: and |, ))?(?:whole|sliced|slivered|diced|chopped)?", prep):
            count += amount
        elif family == 0 and prep in ("minced", "finely minced"):
            tsp += amount * scale
        else:
            return None
    if count and 0 < tsp <= 3:
        portion = "1 tbsp" if tsp == 3 else f"{_format(tsp)} tsp"
        return _offer(ceil(count) + 1, "each", "produce",
                      f"Allow one extra pepper for {portion} minced in addition to "
                      f"{_format(count)} counted peppers. Pepper sizes vary.")


def _weight_offer(name, parts, checks, recovered, rough):
    """Combine only compatible measurements for an identified ingredient."""
    amounts = mixed_weight(name, parts)
    if not amounts:
        return None
    cups, grams = amounts
    rate = GRAMS_PER_CUP[name]
    total = grams + cups * rate
    verified = bool(checks) and all(c.measured for c in checks)
    option = any(c.option for c in checks)
    if rough:
        confidence, why = "low", "A substitution uses an assumed amount. Confirm it before buying."
    elif recovered or not verified:
        confidence, why = "medium", "Some amounts could not be verified against the active recipe choices."
    elif name not in BUTTER:
        confidence, why = "medium", "The recipe amounts match. Cup weights can vary with measuring technique."
    else:
        confidence, why = "high", ("All amounts match the active recipes" +
                                  (", including the selected substitution" if option else "") +
                                  ". The conversion uses the standard butter weight.")
    volume = f"{_format(cups)} cup{'s' if cups != 1 else ''}"
    calculation = f"{volume} × {rate} g per cup + {_format(grams)} g."
    offer = _offer(total, "gram", "recipe", " ".join([*recovered, calculation]), [WEIGHT_SOURCE])
    if offer:
        offer.update(confidence=confidence, confidence_reason=why,
                     requirement=f"{volume} + {_format(grams)} g")
        if name in BUTTER:
            # Size packages by labeled weight, not the rounded kitchen cup conversion.
            sticks = ceil(total / (4 * measure("ounce")[1]))
            offer["purchase"] = f"{sticks} × 4 oz stick{'s' if sticks != 1 else ''} ({4 * sticks} oz)"
    return offer


def _suggest(row, originals, metadata, checks):
    name = totals.identity(row["name"])
    if not row.get("sources") or row.get("missing_demand"):
        return None
    parts, recovered, rough = [], [], False
    for source in row["sources"]:
        if (any(source.get(k) for k in ("variant", "purchase", "package_size", "size", "missing"))
                or totals.identity(source.get("ingredient") or row["name"]) != name):
            return None
        raw = source.get("requirement", source.get("quantity"))
        if source.get("note") == "Amount unspecified" and not raw:
            key = _key(source)
            if not key or sum(_key(s) == key for s in row["sources"]) != 1:
                return None
            original = _original(name, source, originals, metadata)
            if not original:
                return None
            pair, substitute = original
            rough |= substitute
            amount = totals._compact(totals._format(pair[1], pair[0], [pair[1]]))
            label = source.get("label") or "saved recipe"
            if substitute:
                recovered.append(f"Assumed {amount} from the original butter in {label}. "
                                 "Confirm this amount for the selected unsalted butter substitution.")
            else:
                recovered.append(f"Recovered {amount} from {label} for the selected servings.")
        elif source.get("note"):
            return None
        else:
            pair = totals._parse(raw, name)
            if not pair:
                return None
        parts.append((source, *pair))
    if name in RICE:
        return _rice(name, parts, originals)
    if name.endswith(" pepper"):
        return _peppers(parts)
    if name in WEIGHTS:
        offer = _weight_offer(name, parts, checks, recovered, rough)
        if offer or not recovered:
            return offer
    if recovered:
        # Non-butter recovery requires compatible units and preparation.
        unit = parts[0][2]
        family, ratio = totals._UNITS.get(unit, (unit, 1))
        total = Fraction()
        for source, amount, measure in parts:
            other, scale = totals._UNITS.get(measure, (measure, 1))
            if other != family or source.get("preparation"):
                return None
            total += amount * scale / ratio
        return _offer(total, unit, "recipe", " ".join(recovered), rough=rough)
    return None


def proposals(pending, *, originals=None, metadata=None, checks=None):
    """Batch local lookups. Never send raw recipe text, labels, or URLs to AI."""
    selected, keys = {}, set()
    for item, row in pending.items():
        name = totals.identity(row["name"])
        if (row.get("review_hint") or {}).get("kind") in {"cleanup", "combine", "count"}:
            continue
        missing = any(s.get("note") == "Amount unspecified" and _key(s) for s in row["sources"])
        if not missing and name not in RICE and name not in WEIGHTS and not name.endswith(" pepper"):
            continue
        selected[item] = row
        keys.update(_key(s) for s in row["sources"] if s.get("note") == "Amount unspecified"
                    or name in RICE and not s.get("preparation"))
    keys.discard("")
    if originals is None:
        originals = metadata = {}
        if keys and has_request_context():
            originals = recipes.load_saved_recipe_outputs(keys)
            metadata = recipes.load_recipe_ingredients()
    result = {}
    for item, row in selected.items():
        offer = _suggest(row, originals, metadata, (checks or {}).get(item, ()))
        if offer:
            result[item] = offer
    return result
