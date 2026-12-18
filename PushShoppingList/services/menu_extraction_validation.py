"""Side-effect-free checks on the exact data consumed by the importers."""
import json
import re
from dataclasses import dataclass

REASONS = {
    "truncated": "The response ended early.",
    "json": "The response was not a JSON object.",
    "sections": "Menu sections are missing or malformed.",
    "empty": "No usable menu items were found.",
    "section": "A section name or its item list is invalid.",
    "item": "An item is missing a readable name.",
    "relationship": "An item references a different section.",
    "order": "A display order is invalid.",
    "duplicate": "An identical item is repeated in one section.",
    "price": "An item has an invalid price.",
    "price_mismatch": "A price differs from the source menu.",
    "description": "A description is malformed.",
    "missing": "Clearly priced menu lines are missing from the result.",
    "recipe": "A requested recipe lacks usable ingredients or instructions.",
    "optional": "Some optional prices or descriptions were absent.",
    "refusal": "The provider declined the request.",
}


@dataclass(frozen=True)
class Validation:
    outcome: str
    codes: tuple = ()

    @property
    def accepted(self):
        return self.outcome in {"passed", "warnings"}

    @property
    def explanation(self):
        return " ".join(REASONS[key] for key in self.codes)


def _text(value):
    return " ".join(value.split()).casefold() if isinstance(value, str) else ""


def _valid_recipe(recipe):
    if not isinstance(recipe, dict):
        return False
    for field, key in (("ingredients", "ingredient"), ("instructions", "instruction")):
        rows = recipe.get(field)
        if not isinstance(rows, list) or not rows:
            return False
        for row in rows:
            value = row
            if isinstance(row, dict):
                value = row.get(key)
                if field == "ingredients":
                    value = value or row.get("parsed_name") or row.get("original_text")
            if not _text(value):
                return False
    return True


def _valid_price(price):
    if isinstance(price, (int, float)) and not isinstance(price, bool):
        return 0 <= price < 1e9
    text = _text(price)
    # Accept local currencies, size-dependent prices and market-price labels.
    return bool(text in {"mp", "m.p.", "market price", "seasonal", "free", "ask", "varies"}
                or (len(text) <= 160 and re.search(r"\d", text)
                    and not re.match(r"^[^\d]*[-−]", text)))


def _valid_order(row):
    for field in ("display_order", "index"):
        value = row.get(field)
        if value not in (None, "") and (isinstance(value, bool) or not re.fullmatch(r"\d{1,8}", str(value))):
            return False
    return True


def _source_prices(source):
    # Only check simple, explicitly priced lines. Ignore ambiguous variants.
    lines = {}
    for match in re.finditer(r"(?m)^[ \t]*([^0-9\n$€£]{2,75}?)[ \t]+[$€£][ \t]?(\d+(?:[.,]\d{1,2})?)[ \t]*$", source):
        name = _text(match[1].rstrip(" .…"))
        if name and name not in {"total", "subtotal", "tax", "delivery", "service fee", "tip"}:
            lines.setdefault(name, set()).add(float(match[2].replace(",", ".")))
    return lines


def _invalid_constant(_):
    raise ValueError("Non-finite JSON number")


def validate(text, profile, *, source="", finish="", refused=False):
    if refused or finish == "content_filter":
        return Validation("review", ("refusal",))
    if finish == "length":
        return Validation("retry", ("truncated",))
    try:
        data = json.loads(text, parse_constant=_invalid_constant)
    except (ValueError, TypeError, RecursionError):
        data = None
    if not isinstance(data, dict):
        return Validation("retry", ("json",))
    if profile == "recipe":
        return Validation("passed") if _valid_recipe(data) else Validation("retry", ("recipe",))

    recipes = profile == "menu_recipes"
    sections = (data.get("sections") or data.get("menu_sections") if profile == "facts"
                else data.get("menu_sections") or data.get("sections"))
    if not isinstance(sections, list) or not sections:
        return Validation("retry", ("sections",))
    errors, names, seen = set(), set(), set()
    source_prices = _source_prices(source)
    optional = False
    if recipes and data.get("recipes"):
        # The importer also consumes this secondary collection. Never save unchecked entries.
        errors.add("recipe")
    for section in sections:
        if not isinstance(section, dict):
            errors.add("section")
            continue
        section_name = _text(section.get("section_name") or section.get("name") or section.get("title"))
        items = section.get("items")
        if not items and "menu_items" in section:
            items = section["menu_items"]
        if not section_name or not isinstance(items, list):
            errors.add("section")
            continue
        if not _valid_order(section):
            errors.add("order")
        if section.get("section_description") is not None and not isinstance(section["section_description"], str):
            errors.add("description")
        for item in items:
            if not isinstance(item, dict):
                errors.add("item")
                continue
            name = _text(item.get("item_name") or item.get("name") or item.get("title"))
            if not name or name in {"null", "n/a", "undefined"}:
                errors.add("item")
                continue
            names.add(name)
            linked = item.get("section_name") or item.get("menu_section")
            if linked and _text(linked) != section_name:
                errors.add("relationship")
            if not _valid_order(item):
                errors.add("order")
            price = item.get("menu_price")
            if price in (None, ""):
                price = item.get("price")
            description = item.get("menu_description")
            if description in (None, ""):
                description = item.get("description")
            if price not in (None, "") and not _valid_price(price):
                errors.add("price")
            elif not recipes and len(source_prices.get(name, ())) == 1:
                amount = re.fullmatch(r"[$€£]?\s*(\d+(?:[.,]\d{1,2})?)", str(price).strip())
                if price in (None, "") or (amount and float(amount[1].replace(",", ".")) not in source_prices[name]):
                    errors.add("price_mismatch")
            if description is not None and not isinstance(description, str):
                errors.add("description")
            if not recipes and (price in (None, "") or not description):
                optional = True
            identity = (section_name, name, str(price), _text(description))
            if identity in seen:
                errors.add("duplicate")
            seen.add(identity)
            if recipes and not _valid_recipe(item.get("recipe", item)):
                errors.add("recipe")
    if not names:
        errors.add("empty")
    elif len(source_prices) >= 2 and source_prices.keys() - names:
        errors.add("missing")
    if errors:
        return Validation("retry", tuple(sorted(errors)))
    return Validation("warnings", ("optional",)) if optional else Validation("passed")
