"""Choosing a saved restaurant menu is independent of cookbook and recipe ownership."""
import json
from pathlib import Path

import pytest
from flask import session

from PushShoppingList.services import cookbook_service as books, menu_store_service as menus
from test_cookbook_restaurant_picker import library
from test_ingredient_image_lightbox import run_browser
from test_mobile_cookbooks import cookbook_client, rules_app


VIEWER = "?viewer_user_id=user-a"
ENDPOINT = "/api/cookbooks/bread/restaurant-menu"
DETAIL = "/sections/cookbooks?view=cards&id=bread"


@pytest.fixture
def menu_client(library, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        store = menus.load_menu_store()
        store["menus"][0]["menu_title"] = "Dinner"
        store["menus"].append(dict(id="brunch", menu_title="Weekend brunch", restaurant_id="garden"))
        store["sections"].append(dict(id="bakery", menu_id="brunch", section_name="From the bakery"))
        store["items"].extend([
            dict(id="toast", menu_id="brunch", menu_section_id="bakery", item_name="French toast",
                 menu_price="$9", menu_order_url="javascript:void(0)", recipe_url="https://example.com/unrelated"),
            dict(id="roll", menu_id="brunch", menu_section_id="bakery", item_name="Challah roll",
                 recipe_url="https://example.com/dish2"),
        ])
        store["pdf_logs"].append(dict(id="wine", pdf_title="Wine list", cloudflare_pdf_url="https://example.com/wine.pdf"))
        menus.save_menu_store(store)
    return library


def test_menu_link_switches_sources_without_reassigning_recipes(menu_client, rules_app):
    client = menu_client
    endpoint = ENDPOINT + VIEWER
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        original = books.load_cookbooks()
        store = menus.load_menu_store()
    info = client.get(endpoint)
    assert info.cache_control.no_store and not info.json["menu"]
    choices = info.json["choices"]
    snapshot = next(item for item in choices if item["id"].startswith("snapshot:"))
    assert snapshot["count"] == 2
    assert {item["name"] for item in choices} >= {"Weekend brunch", "Dinner", "Wine list (PDF)"}
    result = client.put(endpoint, json=dict(menu_id="menu:brunch", previous_id=None)).json
    assert result["menuName"] == "Weekend brunch" and result["menu"]
    library = client.get("/sections/cookbooks?view=library").json["books"]
    card = next(book for book in library if book["id"] == "bread")
    assert card["menuName"] == "Weekend brunch" and card["linkedId"] == "garden"
    detail = client.get(DETAIL).json
    assert detail["links"] == [dict(name="Weekend brunch", url="/menus/brunch")]
    assert detail["sections"] == ["From the bakery"]
    dishes = {dish["name"]: dish for dish in detail["menuRows"]}
    assert not dishes["French toast"]["url"] and not dishes["French toast"]["orderUrl"]
    assert dishes["Challah roll"]["url"] == detail["cards"][0]["url"]
    assert client.put(endpoint, json=dict(menu_id=snapshot["id"], previous_id="menu:brunch")).json["menu"]
    detail = client.get(DETAIL).json
    assert len(detail["menuRows"]) == 2 and not detail["links"]
    assert all(not row["url"] for row in detail["menuRows"])
    assert client.put(endpoint, json=dict(menu_id="pdf:wine", previous_id=snapshot["id"])).json["menu"]
    detail = client.get(DETAIL).json
    assert detail["links"][0]["url"] == "https://example.com/wine.pdf" and not detail["menuRows"]
    assert not client.delete(endpoint, json=dict(previous_id="pdf:wine")).json["menu"]
    assert not client.get(DETAIL).json["book"]["menu"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        books.find_cookbook(original, "bread")["menu_link"] = ""
        assert books.load_cookbooks() == original
        assert menus.load_menu_store() == store


def test_clear_and_restore_original_links(menu_client):
    client = menu_client
    endpoint = ENDPOINT.replace("bread", "supper") + VIEWER
    detail = DETAIL.replace("bread", "supper")
    assert client.get(endpoint).json["menuId"] == "menu:dinner"
    assert not client.delete(endpoint, json=dict(previous_id=None)).json["menu"]
    cleared = client.get(detail).json
    assert not cleared["book"]["menu"] and not cleared["links"]
    assert client.put(endpoint, json=dict(previous_id="", restore=True)).json["menuName"] == "Dinner"
    assert client.get(detail).json["links"][0]["url"] == "/menus/dinner"


def test_menu_picker_rejects_stale_unknown_system_and_wrong_viewer(menu_client, rules_app):
    client = menu_client
    change = dict(menu_id="menu:brunch", previous_id=None)
    assert client.get(ENDPOINT).status_code == 403
    assert client.put(ENDPOINT + "?viewer_user_id=user-b", json=change).status_code == 403
    assert client.put(ENDPOINT.replace("bread", "unclassified") + VIEWER, json=change).status_code == 409
    assert client.put(ENDPOINT + VIEWER, json=dict(menu_id="menu:unknown", previous_id=None)).status_code == 409
    assert client.put(ENDPOINT + VIEWER, json=dict(menu_id="menu:brunch")).status_code == 400
    assert client.put(ENDPOINT + VIEWER, json=change).status_code == 200
    assert client.delete(ENDPOINT + VIEWER, json=dict(previous_id=None)).status_code == 409
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        store = menus.load_menu_store()
        store["menus"] = [m for m in store["menus"] if m["id"] != "brunch"]
        menus.save_menu_store(store)
    assert not client.get(DETAIL).json["book"]["menu"]


def test_card_menu_picker_in_browser(menu_client, rules_app):
    cookie = menu_client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "cookbook_menu_picker.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []
