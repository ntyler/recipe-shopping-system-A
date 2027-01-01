"""Validate linked shopping ingredients against the option in use, once per batch."""
from fractions import Fraction
from typing import NamedTuple

from . import recipe_quantity_service as recipes, shopping_list_service as shopping
from . import shopping_totals as totals
from .ingredient_option_service import choice_component_warning, ingredient_requirements
from .recipe_url_service import normalize_recipe_url_key


class Check(NamedTuple):
    # None means a snapshot or legacy amount with no verifiable live selection.
    active: bool | None = None
    measured: bool = False
    option: bool = False
    inferred: bool = False
    size: str = ""
    warning: str = ""


def _scale(recipe, record):
    base = str(recipes.recipe_base_servings(recipe) or "").strip()
    current = str(record.get("base_servings") or "").strip()
    target = str(record.get("scaled_servings") or "").strip()
    if base and base == current == target:
        # An unchanged yield like "20 cookies" does not require numeric parsing.
        return Fraction(1)
    try:
        original, saved, served = map(recipes.parse_quantity_fraction, (base, current, target))
    except (ValueError, ZeroDivisionError):
        return None
    if original and original == saved and served:
        return served / original


def _measure(pair):
    if pair:
        qty, unit = pair
        family, scale = totals._UNITS.get(unit, (unit or "each", 1))
        return qty * scale, family


class ActiveIngredients:
    def __init__(self, originals, metadata):
        self.originals = originals
        self.metadata = metadata
        self.choices = None
        self.components = {}
        self.warnings = {}

    def _index(self, key):
        if self.choices is None:
            self.choices = {normalize_recipe_url_key(url): choices
                            for url, choices in shopping.load_recipe_selections()["recipes"].items()
                            if isinstance(choices, dict)}
        choices = self.choices.get(key, {})
        index = {}
        for req in ingredient_requirements(self.originals[key]):
            selected = choices.get(req["id"], req["default_option_id"])
            if not selected and not req["selection_required"] and req["options"]:
                selected = req["options"][0]["id"]
            for option in req["options"]:
                if option["id"] != selected:
                    continue
                if len(option["items"]) > 1:
                    problem = choice_component_warning([req], {req["id"]: selected})
                    if problem:
                        self.warnings[key, req["id"], selected] = problem
                for position, item in enumerate(option["items"]):
                    ref = (req["id"], selected, position)
                    # Never count the original heading as well as its selected bundle.
                    custom = option["option_type"] != "original" or len(option["items"]) > 1
                    explicit = choices.get(req["id"]) == selected
                    if ref in index or (item.get("optional") and not explicit):
                        index[ref] = None
                    else:
                        index[ref] = (item, custom)
        return index

    def check(self, name, source, key):
        ref = source.get("editor")
        record = self.metadata.get(key)
        if not key or not ref or not record or key not in self.originals or record.get("shopping_active") is False:
            return Check()
        if key not in self.components:
            self.components[key] = self._index(key)
        target = self.components[key].get((ref.get("requirement"), ref.get("option"), ref.get("component")))
        if not target:
            return Check(False)
        problem = self.warnings.get((key, ref.get("requirement"), ref.get("option")))
        if problem:
            return Check(True, warning=problem)
        item, custom = target
        if totals.identity(item.get("ingredient") or "") != name:
            return Check(False)
        recipe = self.originals[key]
        qty = recipes.recipe_base_ingredient_quantity(item, recipe)
        unit = recipes.recipe_base_ingredient_unit(item, recipe)
        original = _measure(totals._parse(f"{qty or ''} {unit or ''}", name))
        listed = _measure(totals._parse(source.get("requirement") or source.get("quantity") or "", name))
        scale = _scale(recipe, record)
        if not original or not scale or not listed or any(item.get(k) for k in (
                "unit_review_required", "package_size", "is_choice_container")):
            return Check(True, False, custom)
        if (original[0] * scale, original[1]) != listed:
            # An intentional list override is still useful, but is not a verified recipe amount.
            return Check(True, False, custom)
        # "inferred" describes how a recipe was authored. A saved measured
        # amount can be verified for shopping without certifying the recipe.
        return Check(True, True, custom, bool(item.get("inferred")), totals.key(item.get("size") or ""))
