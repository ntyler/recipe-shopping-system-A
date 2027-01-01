"""Changing a card's target yield uses the existing shopping multiplier."""
import json
from pathlib import Path

import pytest
from flask import session

from PushShoppingList.services import recipe_edit_service as edit, recipe_quantity_service as quantities
from PushShoppingList.services import shopping_list_service as shopping
from PushShoppingList.services.product_selection_service import load_item_quantity_context
from test_ingredient_image_lightbox import run_browser
from test_mobile_recipes import recipe_client
from test_recipe_food_review import reviewed, URL
from test_rules_editor import rules_app


@pytest.fixture
def library(rules_app, reviewed, monkeypatch):
    monkeypatch.setattr(quantities, "OUTPUT_FOLDER", edit.OUTPUT_FOLDER)
    # The shared save fixture stubs this read. Use the real temporary account's
    # quantity index for both the recipe page and the collection.
    monkeypatch.setattr(edit, "load_recipe_ingredients", quantities.load_recipe_ingredients)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        nutrition = [
            ("4 servings", "659 kcal", "per serving"), ("6", "1,800 kcal", "whole recipe"),
            ("3 portions", "329.5 kcal", "per portion"), ("4–6", "200 kcal", "per 100 g"),
            ("", "425 kcal", "whole recipe"), ("2.5", "340 kcal", ""),
        ]
        for index, (servings, calories, basis) in enumerate(nutrition):
            url = f"https://example.com/dish{index}"
            edit.save_recipe_output(url, {
                "source_url": url, "recipe_title": "Papas a la Huancaína" if not index else f"Recipe {index}",
                "servings": servings, "description": "Tender potatoes with a creamy yellow pepper sauce.",
                "cook_time": "30 min", "meal_type": "Appetizer",
                "ingredients": [{"ingredient": "potatoes", "quantity": "4", "unit": "piece"},
                                {"ingredient": "crema" if not index else "milk", "quantity": "1", "unit": "cup"}],
                "instructions": ["Boil the potatoes and serve with the sauce."],
                "nutrition": {"calories": calories, "serving_basis": basis},
            })
    return reviewed


def scale(client, quantity, url=URL):
    return client.post("/api/recipe_quantity", json={
        "url": url, "quantity": quantity, "source": "recipe_library",
    })


def test_card_scale_preserves_base_and_only_updates_existing_shopping_quantities(rules_app, library, monkeypatch):
    monkeypatch.setattr(quantities, "calculate_scaled_recipe_values", lambda *_: pytest.fail("Expected local math"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        original = edit.load_recipe_output_metadata(URL)
        before = shopping.load_items()
    result = scale(library, 7 / 4).get_json()
    assert result["servings"] == "7 servings"
    assert result["ingredients"]["crema"]["quantity"] == "1 3/4"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert shopping.load_items() == before
    recipe = library.get("/api/recipe", query_string={"url": URL}).get_json()["recipe"]
    assert recipe["quantity"] == 1.75
    assert recipe["servings"] == "4 servings"
    added = library.post("/api/recipe_preview/shopping-list", json={
        "url": URL, "options": {"scale": recipe["quantity"]},
    }).get_json()
    assert added["ok"] and added["servings"] == "7 servings"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        items = shopping.load_items()
        assert load_item_quantity_context(items)["crema"]["display"].startswith("1 3/4 ")
    for multiplier, count in [(2, "2"), ("1/2x", "1/2"), (1, "1")]:
        assert scale(library, multiplier).get_json()["ingredients"]["crema"]["quantity"] == count
        with rules_app.test_request_context("/"):
            session["user_id"] = "user-a"
            assert shopping.load_items() == items
            assert load_item_quantity_context(items)["crema"]["display"].startswith(count + " ")
            assert edit.load_recipe_output_metadata(URL) == original


def test_invalid_card_edits_never_reset_saved_quantity(rules_app, library):
    assert scale(library, 1.75).status_code == 200
    for invalid in [None, False, True, 0, -1, "", "bad", "1/0", "NaN", "Infinity", 1001, {}, []]:
        assert scale(library, invalid).status_code == 400
    assert scale(library, 1, "").status_code == 400
    assert library.get("/api/recipe", query_string={"url": URL}).get_json()["recipe"]["quantity"] == 1.75
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-b"
        assert URL not in quantities.load_recipe_ingredients()


def test_library_reset_on_legacy_materialized_recipe(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        edit.save_recipe_output(URL, {
            "source_url": URL, "recipe_title": "Legacy", "servings": "8",
            "scaling": {"base_servings": "4", "selected_multiplier": 2},
            "ingredients": [{"ingredient": "potatoes", "quantity": "8", "base_quantity": "4"}],
        })
    assert scale(library, 1).get_json()["ingredients"]["potatoes"]["quantity"] == "4"
    recipe = library.get("/api/recipe", query_string={"url": URL}).get_json()["recipe"]
    assert recipe["quantity"] == 1 and recipe["servings"] == "4"


def test_library_servings_browser(rules_app, library):
    added = library.post("/api/recipe_preview/shopping-list", json={"url": URL, "options": {"scale": 1}})
    assert added.status_code == 200 and added.json["ok"]
    cookie = library.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "recipe_servings.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []
