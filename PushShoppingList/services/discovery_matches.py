"""Local recipe assessment shared by the saved collection and private AI drafts."""
import re

from . import food_rules_service, ingredient_option_service, pantry_service as pantry

# Suggestions only. Recipe-specific alternatives take precedence. Never apply
# a swap to a saved recipe, a shopping list, or a strict availability check.
SWAPS = {
    "lemon juice": ("lime juice",), "lime juice": ("lemon juice",),
    "parsley": ("cilantro", "chives"), "cilantro": ("parsley",),
    "sour cream": ("plain greek yogurt",), "plain greek yogurt": ("sour cream",),
    "vegetable broth": ("vegetable stock",), "chicken broth": ("chicken stock", "vegetable broth"),
    "green onion": ("chives",), "chives": ("green onion",),
    "canola oil": ("vegetable oil",), "vegetable oil": ("canola oil",),
}


def _name(item):
    return str(item.get("ingredient") or item.get("name") or "").strip()


def _key(item):
    return item.get("normalized_name") or pantry.normalize_ingredient_name(item.get("ingredient_name"))


def _rules(items, rules):
    result = food_rules_service.product_matches_food_rules({"ingredients": items}, rules)
    return result["blocked_by"], result["review"] + result["insufficient"] + result["missing_required"]


def _alternatives(item):
    if any(item.get(k) for k in ingredient_option_service.SUBSTITUTION_FIELDS):
        for group in ingredient_option_service.grouped_substitution_rows(item):
            # Do not present one component of a multi-ingredient replacement as a complete swap.
            if len(group["rows"]) == 1:
                yield group["rows"][0]
    for name in SWAPS.get(_name(item).casefold(), ()):
        yield {"ingredient": name}


def selected_for_matching(ingredients):
    """Use authored defaults for matching. Preserve old free-form swap suggestions."""
    items, choices = [], []
    for item in ingredients:
        item = item if isinstance(item, dict) else {"ingredient": item}
        if ingredient_option_service.substitution_rows(item):
            requirement = ingredient_option_service.ingredient_requirement(item)
            options = requirement["options"]
            selected = ingredient_option_service.selected_option(requirement, item.get("selected_option_id"))
            if len(options) > 1 and (requirement["default_option_id"] or item.get("selected_option_id")):
                items.extend(selected["items"])
                choices.append((selected["items"], [o["items"] for o in options if o is not selected]))
                continue
        items.append(item)
    return items, choices


class RecipeMatches:
    def __init__(self, inventory, rules, options):
        self.options = options
        self.rules = rules
        self.stock = pantry.pantry_stock(inventory)
        self.products = {}
        for item in inventory:
            self.products.setdefault(_key(item), []).append(dict(
                item, ingredient=item["ingredient_name"],
                purchasable_item=item.get("product_name") or item.get("purchasable_item")))
        self.soon = {_key(item): item["ingredient_name"]
                     for item in pantry.pantry_use_soon_items_for_view(len(inventory), inventory) if _key(item)}

    def summary(self):
        return {"pantry_count": len(self.stock), "soon_count": len(self.soon),
                "soon_items": list(self.soon.values())[:5]}

    def pantry_replacement(self, item):
        # A suggestion names an ingredient, not a specific batch. Check both the
        # authored component and every product that could fulfill the suggestion.
        products = self.products.get(pantry.normalize_ingredient_name(_name(item)))
        if not products:
            return item
        return {"ingredient": products[0]["ingredient"], "components": [item, *products]}

    def substitutions(self, items, missing, grouped=()):
        suggestions = []
        for item in items:
            name = _name(item)
            if name not in missing or id(item) in grouped:
                continue
            for swap in _alternatives(item):
                if pantry.normalize_ingredient_name(_name(swap)) not in self.products:
                    continue
                replacement = self.pantry_replacement(swap)
                actual = _name(replacement)
                if not actual or actual.casefold() == name.casefold():
                    continue
                if any(term in actual.casefold() for term in _terms(self.options.get("exclude"))):
                    continue
                # Check the replacement and the revised ingredient list, even
                # when the user has disabled rule-based result ordering.
                conflicts, review = _rules([replacement], self.rules)
                revised = [replacement if other is item else other for other in items]
                blocked, warnings = _rules(revised, self.rules)
                if not conflicts and not blocked and not review and not warnings:
                    suggestions.append({"instead_of": name, "use": actual})
                    break
        return suggestions

    def choice_swaps(self, items, choices, missing):
        # Only suggest complete bundles, reserving stock for the rest of the
        # recipe first. Never change the saved choice or strict availability.
        for selected, alternatives in choices:
            if not any(_name(i) in missing for i in selected):
                continue
            other = [i for i in items if not any(i is s for s in selected)]
            for option in alternatives:
                required = [i for i in option if not i.get("optional")]
                if not required or not ingredient_filters_match(option, {"exclude": self.options.get("exclude")}):
                    continue
                revised = other + option
                if any(_rules(other + [self.pantry_replacement(i) for i in option], self.rules)):
                    continue
                rows = [dict(i, name=_name(i)) for i in revised if not i.get("optional")]
                match = pantry.match_recipe_to_pantry({"sections": [{"items": rows}]}, [], stock=self.stock)
                have = {i["name"] for i in match["matched_ingredients"]}
                uncertain = {i["name"] for i in match["matched_ingredients"] if i.get("name_only")}
                lack = {i["name"] for i in match["missing_ingredients"]}
                if {_name(i) for i in required} <= have - lack - uncertain:
                    yield {"instead_of": " + ".join(map(_name, selected)), "use": " + ".join(map(_name, required))}
                    break

    def assess(self, ingredients):
        selected, choices = selected_for_matching(ingredients)
        items = [item for item in selected if _name(item)]
        required = [dict(item, name=_name(item)) for item in items if not item.get("optional")]
        match = pantry.match_recipe_to_pantry({"sections": [{"items": required}]}, [], stock=self.stock)
        have = match["matched_ingredients"]
        lack = match["missing_ingredients"]
        missing = [item["name"] for item in lack]
        swaps = []
        if self.options.get("substitutions"):
            swaps = list(self.choice_swaps(items, choices, missing))
            grouped = {id(i) for selected_items, _ in choices for i in selected_items}
            swaps.extend(self.substitutions(items, missing, grouped))
        result = food_rules_service.product_matches_food_rules({"ingredients": items}, self.rules)
        review = result["review"] + result["insufficient"] + result["missing_required"]
        if not required:
            review.append("ingredient list unavailable")
        elif any(not item.get("quantity") for item in required):
            review.append("unspecified quantities")
        return {
            "matched": len(have), "total": len(required), "percentage": match["match_percentage"] if required else None,
            "available": [item["name"] for item in have], "missing": missing,
            "short": [item["name"] for item in lack if item.get("short")],
            "name_only": [item["name"] for item in have if item.get("name_only")],
            "soon": list(dict.fromkeys(self.soon[i["pantry_key"]] for i in have + lack
                                       if i.get("pantry_key") in self.soon)),
            "swaps": swaps,
            "conflicts": result["blocked_by"], "review": review, "preferred": len(result["preferred"]),
            "checked": any(self.rules.values()),
        }

    def accepts(self, card):
        opts = self.options
        if opts.get("only") and (not card["total"] or card["missing"]):
            return False
        if opts.get("soon_only") and not card["soon"]:
            return False
        if opts.get("missing_only") and not card["missing"]:
            return False
        return True

    def rank(self, card):
        opts = self.options
        diet = (bool(card["conflicts"]),) if opts.get("rules") else ()
        priority = (-len(card["soon"]),) if opts.get("soon") else ()
        missing = (len(card["missing"]),) if opts.get("fewest") else ()
        coverage = (-card["percentage"], -card["matched"]) if opts.get("pantry") and card["total"] else ()
        preference = (bool(card["review"]), -card["preferred"]) if opts.get("rules") else ()
        return diet + (not card["total"],) + priority + missing + coverage + preference


def _terms(value):
    return [term.strip().casefold() for term in re.split("[,;]", value or "") if term.strip()]


def ingredient_filters_match(items, options):
    if not options.get("ingredients") and not options.get("exclude"):
        return True
    items, _ = selected_for_matching(items)
    names = [_name(item).casefold() for item in items]

    def matches(term):
        return any(re.search(r"(?<!\w)" + re.escape(term) + r"s?(?!\w)", name) for name in names)
    return (all(matches(term) for term in _terms(options.get("ingredients")))
            and not any(matches(term) for term in _terms(options.get("exclude"))))
