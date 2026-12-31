"""Restaurant selection in the cookbook library and the create / rename sheet."""
import json
from pathlib import Path

import pytest
from flask import session

from PushShoppingList.services import cookbook_service as books, menu_store_service as menus
from PushShoppingList.services.cookbook_banner_service import menu_site_suggestions
from test_ingredient_image_lightbox import run_browser
from test_mobile_cookbooks import cookbook_client, rules_app


@pytest.fixture
def library(cookbook_client, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        menus.save_menu_store({
            "restaurants": [
                {"id": "garden", "restaurant_name": "Garden Café", "city": "Boston"},
                {"id": "harbor", "restaurant_name": "Harbor Bistro", "city": "Milwaukee"},
                {"id": "old", "restaurant_name": "Former Cafe", "archived_at": "2026"},
            ],
            "menus": [{"id": "dinner", "cookbook_id": "supper", "restaurant_id": "garden"}],
        })
        catalog = books.load_cookbooks()
        bread = books.find_cookbook(catalog, "bread")
        bread["restaurant_id"] = "garden"
        catalog["cookbooks"] = [b for b in catalog["cookbooks"] if not b["id"].startswith("set")]
        books.save_cookbooks(catalog)
    return cookbook_client


def test_card_restaurants_and_form_updates(library):
    def cards():
        return {b["id"]: b for b in library.get("/sections/cookbooks?view=library").json["books"]}

    viewer = "?viewer_user_id=user-a"
    choices = "/api/cookbooks/restaurant-options" + viewer + "&view=choices"
    assert library.get(choices.replace("user-a", "user-b")).status_code == 403
    assert [r["id"] for r in library.get(choices).json["choices"]] == ["garden", "harbor"]
    index = cards()
    assert index["supper"]["restaurantName"] == index["bread"]["restaurantName"] == "Garden Café"
    assert index["supper"]["restaurantId"] == "garden" and not index["supper"]["linkedId"]
    assert not index["unclassified"]["restaurantName"]
    create = "/api/cookbooks" + viewer
    assert library.post(create, data=dict(name="Lunch", restaurant_id="old")).status_code == 400
    assert library.post(create, data=dict(name="Lunch", restaurant_id="garden")).json["ok"]
    assert cards()["lunch"]["linkedId"] == "garden"
    rename = "/api/cookbooks/lunch/rename" + viewer
    change = dict(name="Brunch", previous_id="", restaurant_id="harbor")
    assert library.post(rename, data=change).status_code == 400
    assert cards()["lunch"]["name"] == "Lunch"
    change["previous_id"] = "garden"
    assert library.post(rename.replace("user-a", "user-b"), data=change).status_code == 403
    assert library.post(rename, data=change).json["ok"]
    assert cards()["lunch"]["restaurantName"] == "Harbor Bistro"
    assert library.post(rename, data=dict(name="Brunch", restaurant_id="", previous_id="harbor")).json["ok"]
    assert not cards()["lunch"]["restaurantName"] and cards()["bread"]["linkedId"] == "garden"


def test_menu_site_suggestions_skip_shared_and_archived_sites():
    assert menu_site_suggestions({"restaurants": [
        dict(id="north", restaurant_name="North", restaurant_website_url="https://www.example.org/north"),
        dict(id="south", restaurant_name="South", source_menu_url="https://example.org/south"),
        dict(id="old", restaurant_name="Old", source_menu_url="https://old.example", archived_at="2025"),
        dict(id="bad", restaurant_name="Broken", source_menu_url="http://["),
    ], "menus": [dict(restaurant_id="north", source_url="https://north.example/menu?order=5")]}) == {
        "north.example": dict(id="north", name="North")
    }


def test_cookbook_restaurant_picker_browser(library, rules_app):
    cookie = library.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "cookbook_restaurants.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []
