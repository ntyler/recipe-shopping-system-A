"""Shopping guidance derived from the current list, never additional demand."""
from collections import defaultdict
from fractions import Fraction
import re
import unicodedata

from . import shopping_totals as totals
from .recipe_quantity_service import format_fraction, parse_quantity_fraction
from .shopping_estimate_evidence import RICE, RICE_SOURCE, RICE_YIELD, _rice_state


def _cups(n):
    number = totals._compact(format_fraction(n)) if n.denominator <= 12 else f"{float(n):.2f}".rstrip("0").rstrip(".")
    return f"{number} cup{'s' if n > 1 else ''}"


def _volume(pair):
    if not pair:
        return None
    family, scale = totals._UNITS.get(pair[1], (None, None))
    if family == 0:
        return pair[0] * scale / 48


def _dry_amount(row):
    """Return dry cups still needed, or decline an ambiguous conversion."""
    primary, balance = row.get("primary", {}), row.get("pantry", {})
    status = primary.get("status")
    if (status not in ("exact", "manual", "accepted") or not balance.get("amount")
            or primary.get("mode") == "separate" or not row.get("sources")):
        return None
    required, remaining = (_volume((parse_quantity_fraction(balance[field]), balance["unit"]))
                           for field in ("required", "amount"))
    if required is None or remaining is None:
        return None
    cooked = dry = Fraction()
    name = totals.key(row["name"])
    for src in row["sources"]:
        if (not src.get("url") or any(src.get(k) for k in ("plan_ref", "optional", "size", "variant",
                "purchase", "package_size", "missing", "note", "addition"))):
            return None
        ingredient = totals.key(src.get("ingredient") or name)
        if ingredient.removeprefix("cooked ") != name.removeprefix("cooked "):
            return None
        prep = totals.key(src.get("preparation"))
        if re.search(r"\b(ready|instant|pouch|frozen|leftover|precooked|pre-cooked|microwave)\b", prep):
            return None
        cups = _volume(totals._parse(src.get("requirement") or src.get("quantity") or "", ingredient))
        if not cups:
            return None
        state = _rice_state(f"{name} {ingredient} {prep}")
        if state == "cooked":
            cooked += cups
        elif state == "dry" or not prep:
            dry += cups
        else:
            return None
    if status == "exact":
        if cooked and (dry or not primary.get("rice_purchase")):
            return None
        return (remaining / RICE_YIELD, "cooked") if cooked else (remaining, "dry")
    # An approved mixed total can already include converted cooked cups.
    # Only use it as dry when the source math agrees (allow decimal rounding).
    if abs(required - (dry + cooked / RICE_YIELD)) <= Fraction(1, 100):
        return remaining, "approved dry"
    return None


def _plain(text):
    return "".join(c for c in unicodedata.normalize("NFD", totals.key(text)) if not unicodedata.combining(c))


def side_overlaps(rows):
    """Match separate batches against selected recipe lines, never title similarity alone."""
    names, ingredients, amounts, used_by = {}, defaultdict(set), defaultdict(dict), defaultdict(set)
    incomplete, with_sides = set(), set()
    for row in rows:
        for src in row.get("sources", ()):
            url = src.get("url")
            if not url or not src.get("label") or src.get("plan_ref") or src.get("optional"):
                continue
            names[url] = src["label"]
            food = _plain(src.get("ingredient") or row["name"])
            # Store the shopping identity for a glass vs pitcher comparison
            # (e.g. "clove" and "cloves"), retaining actual foods for ratios.
            ingredients[url].add(totals.identity(row["name"]))
            prep = _plain(src.get("preparation"))
            if food.removeprefix("cooked ") in RICE:
                if _rice_state(f"{food} {prep}") == "cooked":
                    used_by["rice"].add(url)
                    with_sides.add(url)
            else:
                used_by[food.removeprefix("cooked ")].add(url)
                if food.startswith("cooked "):
                    with_sides.add(url)
            if food in {"salt", "water", "vegetable oil", "olive oil", "black pepper"}:
                continue
            pair = totals._parse(src.get("requirement") or src.get("quantity") or "", food)
            if not pair:
                incomplete.add(url)
            else:
                family, ratio = totals._UNITS.get(pair[1], (pair[1] or "each", 1))
                signature = (food, family, prep)
                amounts[url][signature] = amounts[url].get(signature, 0) + pair[0] * ratio

    result = []
    for url, title in names.items():
        base = _plain(title)
        matches = used_by.get(base, set()) - {url}
        reason = "Also called for as an ingredient"
        # A small standalone sauce can be repeated inside a larger dish.
        # Require at least three distinct ingredients in the same proportions.
        parts = amounts[url]
        if (not matches and url not in incomplete and url not in with_sides
                and len({k[0] for k in parts}) >= 3 and len(ingredients[url]) <= 7):
            matches = {other for other, dish in amounts.items()
                       if len(ingredients[other]) > len(ingredients[url]) and parts.keys() <= dish.keys()
                       and len({dish[k] / v for k, v in parts.items()}) == 1}
            reason = "Same ingredient proportions"
        if base.endswith("(glass)"):
            matches = {other for other, label in names.items()
                       if _plain(label) == base.removesuffix("(glass)") + "(pitcher)"
                       and ingredients[other] == ingredients[url]}
            reason = "Both serving sizes are on the list"
        if matches:
            result.append(dict(recipe=title, reason=reason,
                               dishes=sorted((names[k] for k in matches), key=str.casefold)))
    return sorted(result, key=lambda item: item["recipe"].casefold())


def annotate(rows):
    """Attach the list summary once, on a row shared by both shopping views."""
    rice_rows = []
    for row in rows:
        row.pop("shopping_guidance", None)
        if totals.key(row.get("name")).removeprefix("cooked ") in RICE and row.get("sources"):
            rice_rows.append(row)
    guidance = {}
    if len(rice_rows) > 1:
        parts = [_dry_amount(row) for row in rice_rows]
        if all(parts):
            total = sum(value for value, _ in parts)
            guidance["rice"] = dict(dry=_cups(total), dry_cups=str(total), yield_ratio=RICE_YIELD,
                                    references=[RICE_SOURCE], lines=[
                dict(name=row["name"], basis=state, dry=_cups(value))
                for row, (value, state) in zip(rice_rows, parts)])
    overlaps = side_overlaps(rows)
    if overlaps:
        guidance["overlaps"] = overlaps
    if guidance:
        next(r for r in rows if r.get("sources"))["shopping_guidance"] = guidance
