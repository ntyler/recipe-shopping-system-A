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
        bread["recipes"][0].update(menu_section="Breakfast", menu_price="$3.50",
                                   menu_order_url="https://example.com/order")
        books.find_cookbook(catalog, "unclassified")["recipes"].append({
            "name": "Corn Spoon Bread", "url": "https://example.com/corn",
            "menu_section": "Miscellaneous", "section_name": "Miscellaneous",
            "source_type": "structured_data", "menu_item_name": "Corn Spoon Bread",
        })
        catalog["cookbooks"] = [b for b in catalog["cookbooks"] if not b["id"].startswith("set")]
        books.save_cookbooks(catalog)
    return cookbook_client


def test_unclassified_rejects_links_and_keeps_individual_sources(library, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        catalog = books.load_cookbooks()
        book = books.find_cookbook(catalog, "unclassified")
        book.update(restaurant_id="garden", auto_assign_restaurant=False)
        book["recipes"][0].update(restaurant_id="garden", menu_id="dinner")
        books.save_cookbooks(catalog)
        saved = books.find_cookbook(books.load_cookbooks(), "unclassified")
        assert "restaurant_id" not in saved and "auto_assign_restaurant" not in saved
        assert saved["recipes"][0]["restaurant_id"] == "garden"

    cards = library.get("/sections/cookbooks?view=library").json["books"]
    card = next(b for b in cards if b["id"] == "unclassified")
    assert card["system"] and card["count"] == 1
    assert not any(card[k] for k in ("restaurantId", "linkedId", "restaurantName", "linkedRecipeCount",
                                     "autoAssignRestaurant", "menu"))
    detail = library.get("/sections/cookbooks?view=cards&id=unclassified").json
    assert not detail["book"]["menu"] and not detail["links"] and not detail["restaurant"]
    assert not detail["banner"]["restaurantUrl"] and not detail["banner"]["applyRestaurantUrl"]
    path = "/api/cookbooks/unclassified/restaurant"
    viewer = "?viewer_user_id=user-a"
    assert library.get(path + viewer + "&view=choices").json["choices"] == []
    assert library.get(path + viewer + "&view=import").json["system"]
    apply = path + "/recipes" + viewer + "&id=garden"
    for response in [
        library.put(path + viewer, json=dict(previous_id="", restaurant_id="garden")),
        library.patch(path + viewer, json=dict(previous_id="garden", auto_assign=True)),
        library.get(apply + "&view=manage"),
        library.post(apply, json=dict(confirmed=True, revision="old")),
        library.patch(apply, json=dict(confirmed=True, revision="old", selected=["one"])),
    ]:
        assert response.status_code == 409 and "Unclassified" in response.json["error"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert books.find_cookbook(books.load_cookbooks(), "unclassified") == saved


def test_reserved_name_cannot_be_used_to_link_a_cookbook(library, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        catalog = books.load_cookbooks()
        catalog["cookbooks"] = [b for b in catalog["cookbooks"] if b["id"] != "unclassified"]
        books.save_cookbooks(catalog)
        with pytest.raises(ValueError, match="Unclassified"):
            books.create_cookbook(" UNCLASSIFIED ", restaurant_id="garden")
        with pytest.raises(ValueError, match="Unclassified"):
            books.rename_cookbook("bread", "Unclassified")


def test_only_a_linked_menu_enables_menu_mode(library, rules_app):
    def check_menu(expected, section):
        cards = library.get("/sections/cookbooks?view=library").json["books"]
        assert next(b for b in cards if b["id"] == "bread")["menu"] is expected
        detail = library.get("/sections/cookbooks?view=cards&id=bread").json
        assert detail["book"]["menu"] is expected
        assert detail["cards"][0]["section"] == section
        stream = library.get("/sections/cookbooks?view=cards&id=bread", headers={"Accept": "application/x-ndjson"})
        assert json.loads(stream.data.splitlines()[0])["book"]["menu"] is expected

    check_menu(False, "Breakfast")
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        catalog = books.load_cookbooks()
        # A dish copied from another cookbook retains its metadata, not its menu link.
        books.find_cookbook(catalog, "bread")["recipes"][0].update(
            menu_section="Miscellaneous", restaurant_id="garden", menu_id="dinner",
            menu_item_id="roll", source_type="menu_item_inferred")
        books.save_cookbooks(catalog)
    check_menu(False, "Miscellaneous")
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        store = menus.load_menu_store()
        store["menus"].append(dict(id="brunch", cookbook_id="bread", restaurant_id="garden"))
        menus.save_menu_store(store)
    check_menu(True, "Miscellaneous")
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        store["menus"].pop()
        menus.save_menu_store(store)
    check_menu(False, "Miscellaneous")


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
