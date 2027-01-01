"""Read-only guidance for the shopping list. No recipe or unit registry edits."""
import re
from fractions import Fraction

from . import shopping_totals as totals
from .ingredient_count_service import classify
from .ingredient_unit_service import SIZE_VALUES, canonical_unit
from .recipe_quantity_service import format_fraction


def label_issue(name):
    label = " ".join(name.lower().split())
    if canonical_unit(label):
        return "This looks like a unit. Enter the ingredient name or remove the stray line."
    if label in SIZE_VALUES or label in {"boneless", "skinless", "chopped", "diced", "minced", "sliced", "fresh"}:
        return "This describes a product. Identify the ingredient or remove this stray line."
    if "or" in label.split():
        return "This line lists alternatives. Choose which ingredient to buy before estimating."
    return ""


def _unit(source, name):
    ingredient = source.get("ingredient") or name
    key = " ".join(ingredient.lower().split())
    if totals.identity(ingredient) != totals.identity(name):
        if not (name.lower() == "whole red snapper" and key == "red snapper"
                and "whole" in (source.get("preparation") or "").lower()):
            return ""
    if source.get("variant") or source.get("package_size"):
        return ""
    if re.fullmatch(r"scallions?", key):
        return "stalk"
    if key in ("bay leaf", "bay leaves"):
        return "leaf"
    if key in ("chorizo", "peruvian chorizo") and "casing" in (source.get("preparation") or "").lower():
        return "link"
    if name.lower() == "whole red snapper" and key in ("red snapper", "whole red snapper"):
        return "each"
    if key in {"chicken thigh", "chicken thighs"} and (source.get("preparation") or "").lower() in {
            "boneless, cut in pieces", "boneless, cut into pieces"}:
        return "each"
    if re.fullmatch(r"(?:(?:ripe|green|black) )?(?:olives?|plantains?|hen thighs?)", key):
        return "each"
    return "each" if classify(source) == "safe" else ""


def count_hint(row):
    """Infer shopping units only when every original number can be preserved."""
    sources = row["sources"]
    if not sources or row.get("missing_demand"):
        return None
    amount, unit, missing = Fraction(), "", False
    for src in sources:
        note = src.get("note")
        if note and note != "Unit unspecified":
            return None
        pair = totals._parse(src.get("requirement", src["quantity"]), row["name"])
        if not pair:
            return None
        number, measure = pair
        if not measure:
            missing = True
            measure = _unit(src, row["name"])
        if measure not in {"each", "stalk", "leaf", "link"} or (unit and unit != measure):
            return None
        unit = measure
        amount += number
    if not missing or amount > 1000000 or not canonical_unit(unit):
        return None
    display = totals._format(unit, amount, [unit]) + (" each" if unit == "each" else "")
    return dict(kind="count", unit=unit, entry=f"{format_fraction(amount)} {unit}", display=display,
                reason=f"Counted as {unit}. All original amounts are preserved. Check the unit before accepting.")


def guidance(row, list_id):
    name = row["name"]
    problem = label_issue(name)
    if problem:
        src = row["sources"]
        editable = (list_id == "current" and len(src) == 1 and src[0].get("missing")
                    and not src[0].get("url") and not src[0].get("kind") and not row.get("members"))
        options = re.split(r"\s+or\s+", name, flags=re.I)
        return dict(kind="cleanup", reason=problem, can_replace=bool(editable),
                    alternatives=options if 1 < len(options) <= 4 else [])
    if row.get("combined_quantity"):
        return dict(kind="combine", reason="All measurements are known. Check the forms and sizes before combining.")
    if row.get("combination") and not row.get("qualification") and any(
            re.search(r"\b(?:cooked|uncooked|(?:before|after) cooking)\b", line, re.I) for line in row["totals"]):
        return dict(kind="separate", reason="Check cooked and dry amounts separately. Their yields can differ.")
    if row.get("qualification"):
        return count_hint(row)
    return None
