"""Exercise the mobile recipe collection through the normal workspace and APIs."""
import json
from pathlib import Path

import pytest
from flask import session as flask_session

from PushShoppingList.services import cookbook_service
from PushShoppingList.services import recipe_edit_service as edit
from PushShoppingList.services import recipe_url_service as urls
from test_ingredient_image_lightbox import run_browser
from test_rules_editor import rules_app


@pytest.fixture
def recipe_client(rules_app):
    client = rules_app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = "user-a"

    # Keep URL membership user-scoped. Exercise the real saved output and favorites.
    with rules_app.test_request_context("/"):
        flask_session["user_id"] = "user-a"
        collection = []
        for i in range(14):
            url = f"https://example.com/dish{i}"
            collection.append(url)
            name = "Papas a la Huancaína" if i == 0 else f"Recipe {i}"
            urls.save_recipe_url_name(url, name)
            edit.save_recipe_output(url, {
                "source_url": url, "recipe_title": name, "favorite": i == 0,
                "rating": 5 if i == 12 else 2, "cuisine": "Peruvian" if not i else "",
                "meal_type": "Appetizer" if i % 2 == 0 else "Dinner",
                "cook_time": "1 hr 15 min" if i == 0 else ("20 min" if i == 12 else ""),
                "nutrition": {"calories": "350 kcal"} if i == 12 else {},
                "dietary_profiles": ["Example"] if i == 12 else [],
                "notes": "omitted from cards",
            })
        urls.save_recipe_urls(collection)
        cookbook_service.save_cookbooks({"cookbooks": [{
            "id": "test", "name": "pisco-mar",
            "recipes": [{"url": url, "name": urls.recipe_url_display_name(url)} for url in collection],
        }]})
    return client


def test_recipe_cards_are_scoped_and_include_the_full_collection(recipe_client, rules_app):
    url = "/sections/current-recipes?view=cards"
    response = recipe_client.get(url)
    assert response.cache_control.no_store
    cards = response.get_json()["cards"]
    assert len(cards) == 14
    assert cards[0]["book"] == "Pisco Mar"
    assert cards[0]["minutes"] == 75 and cards[0]["calories"] is None
    assert cards[0]["favorite"] and cards[0]["profiles"] == []
    assert cards[12]["calories"] == 350 and cards[12]["profiles"] == ["Example"]
    assert b"omitted from cards" not in response.data
    other = rules_app.test_client()
    with other.session_transaction() as session:
        session["user_id"] = "user-b"
    assert other.get(url).get_json() == {"cards": []}
    guest = rules_app.test_client()
    guest.get("/guest/start")
    assert guest.get(url).get_json() == {"cards": []}


def test_mobile_recipes_navigation_and_filters(rules_app, recipe_client):
    cookie = recipe_client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "mobile_recipes.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []
