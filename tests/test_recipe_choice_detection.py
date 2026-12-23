from copy import deepcopy

import pytest

from PushShoppingList.services import recipe_choice_detection, recipe_food_review
from PushShoppingList.services.discovery_matches import RecipeMatches, ingredient_filters_match


@pytest.mark.parametrize(("text", "expected"), [
    ("2 cups fish broth OR water", [("fish broth", "2", "cups"), ("water", "2", "cups")]),
    ("2 cups fresh or frozen corn", [("fresh corn", "2", "cups"), ("frozen corn", "2", "cups")]),
    ("1 tablespoon fresh basil or 1 teaspoon dried basil",
     [("fresh basil", "1", "tablespoon"), ("dried basil", "1", "teaspoon")]),
    ("1/2 cup milk, water, or cream", [("milk", "1/2", "cup"), ("water", "1/2", "cup"), ("cream", "1/2", "cup")]),
    ("1 tbsp oil or 2 tbsp butter or ghee", [("oil", "1", "tbsp"), ("butter", "2", "tbsp"), ("ghee", "", "")]),
    ("1 cup chicken or vegetable broth", [("chicken broth", "1", "cup"), ("vegetable broth", "1", "cup")]),
    ("lemon or lime juice", [("lemon juice", "", ""), ("lime juice", "", "")]),
    ("flour or corn tortillas", [("flour tortilla", "", ""), ("corn tortilla", "", "")]),
    ("parsley AND/OR basil", [("parsley", "", ""), ("basil", "", "")]),
])
def test_detect_authored_options(text, expected):
    row = {"ingredient": text}
    result = recipe_choice_detection.choice_review(row)
    assert result["flexible"] == ("AND/OR" in text)
    assert [(i["ingredient"], i["quantity"], i["unit"]) for i in result["options"]] == expected
    assert result["check_amounts"] == any(not q for _, q, _ in expected)
    assert row == {"ingredient": text}


@pytest.mark.parametrize("value", [
    "chopped or sliced", "onion, finely chopped or sliced", "onion (chopped or sliced)",
    "fish such as cod or sea bass", "salt and pepper", "orange", "oil or oil",
    "milk and cream or water", "fish broth or", "salt or to taste", "corn, peas, carrots",
])
def test_no_offer_for_ambiguous_or_non_choice_text(value):
    assert not recipe_choice_detection.choice_review({"ingredient": value, "notes": "salt or pepper"})


def test_kept_wording_is_specific_and_never_bypasses_dietary_rules():
    item = {"ingredient": "milk or water", "food_review": {
        "kind": "ingredient_choice", "status": "reviewed", "original_ingredient": "milk or water"}}
    assert recipe_food_review.inspect_item(item, {})["status"] == "clear"
    rules = {"avoid": [{"label": "Avoid milk", "terms": ["milk"]}]}
    row = recipe_food_review.inspect_item(item, rules)
    assert row["status"] == "conflict" and "choice" not in row
    item["ingredient"] = "milk or broth"
    assert recipe_food_review.inspect_item(item, rules)["choice"]


def test_recipe_choices_use_one_default_and_only_offer_complete_pantry_swaps():
    ingredient = {"ingredient": "Cooking liquid", "default_option_id": "water",
                  "original_text": "fish broth OR water", "substitutions": [
                      dict(ingredient="fish broth", alternative_id="broth", option_type="original", quantity="2", unit="cup"),
                      dict(ingredient="water", alternative_id="water", option_type="recipe_choice", quantity="2", unit="cup"),
                  ]}
    original = deepcopy(ingredient)
    rules = {"avoid": [{"label": "No fish", "terms": ["fish"]}]}
    assert recipe_food_review.summary({"ingredients": [ingredient]}, rules)["count"] == 0
    library = recipe_food_review.summary({"ingredients": [ingredient]}, rules, include_alternatives=True)
    assert library["count"] == library["alternative_conflicts"] == 1 and library["conflicts"] == 0
    assert ingredient_filters_match([ingredient], {"ingredients": "water", "exclude": "fish"})
    stock = [dict(ingredient_name="fish broth", quantity="2", unit="cup")]
    matcher = RecipeMatches(stock, {}, {"substitutions": True, "only": True})
    result = matcher.assess([ingredient])
    assert result["missing"] == ["water"] and not matcher.accepts(result)
    assert result["swaps"] == [{"instead_of": "water", "use": "fish broth"}]
    assert not matcher.assess([ingredient, dict(ingredient="fish broth", quantity="1", unit="cup")])["swaps"]
    assert not RecipeMatches(stock, rules, {"substitutions": True}).assess([ingredient])["swaps"]
    assert ingredient == original
    ingredient["default_option_id"] = "broth"
    assert matcher.assess([ingredient])["available"] == ["fish broth"]
    assert recipe_food_review.summary({"ingredients": [ingredient]}, rules)["conflicts"] == 1


def test_distinct_source_amounts_require_matching_option_names():
    item = dict(ingredient="fresh basil or dried basil", original_text="1 tablespoon fresh basil or 1 teaspoon dried basil",
                quantity="1", unit="tablespoon")
    result = recipe_choice_detection.choice_review(item)
    assert result["options"][1]["unit"] == "teaspoon"
    item["ingredient"] = "fresh basil or parsley"
    assert recipe_choice_detection.choice_review(item)["options"][1]["unit"] == "tablespoon"
