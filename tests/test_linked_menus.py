"""One menu library, with independent, per-cookbook associations."""
import json
from pathlib import Path

from flask import session

from PushShoppingList.services import cookbook_service as books, menu_store_service as menus
from test_cookbook_menu_picker import menu_client
from test_cookbook_restaurant_picker import library
from test_ingredient_image_lightbox import run_browser
from test_mobile_cookbooks import cookbook_client, rules_app


def endpoint(book="supper"):
    return f"/api/cookbooks/{book}/linked-menus?viewer_user_id=user-a"


def linked(client, book="supper"):
    response = client.get(endpoint(book))
    assert response.cache_control.private and response.cache_control.no_store
    cards = response.json["menus"]
    detail = client.get("/sections/cookbooks?view=cards&id=" + book).json
    assert detail["book"]["linkedMenuCount"] == len(cards)
    return {card["id"]: card for card in cards}


def test_link_unlink_and_relink_do_not_move_or_copy_menus(menu_client, rules_app):
    client = menu_client
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        original = menus.load_menu_store()
        recipes = books.find_cookbook(books.load_cookbooks(), "supper")["recipes"]
    assert set(linked(client)) == {"menu:dinner"}
    available = client.get(endpoint() + "&view=available").json["menus"]
    assert {row["id"] for row in available} == {"menu:brunch", "cookbook:bread"}
    for key in ("menu:brunch", "cookbook:bread", "menu:brunch"):
        assert client.put(endpoint(), json={"menu_id": key}).status_code == 200
    assert set(linked(client)) == {"menu:dinner", "menu:brunch", "cookbook:bread"}
    assert client.put(endpoint("bread"), json={"menu_id": "menu:brunch"}).status_code == 200
    assert linked(client)["menu:brunch"]["href"] == linked(client, "bread")["menu:brunch"]["href"]
    assert set(linked(client)["menu:brunch"]["books"]) == {"Breads", "Supper Club"}
    for key in ("menu:brunch", "menu:dinner", "cookbook:bread"):
        assert client.delete(endpoint(), json={"menu_id": key}).status_code == 200
    assert not linked(client)
    assert set(linked(client, "bread")) == {"menu:brunch", "cookbook:bread"}
    assert client.get("/sections/cookbooks?view=cards&id=supper").json["book"]["menuId"] == "menu:dinner"
    assert len(client.get("/api/menu-library").json["menus"]) == 3
    assert client.put(endpoint(), json={"menu_id": "menu:dinner"}).status_code == 200
    assert linked(client)["menu:dinner"]["name"] == "Dinner"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert menus.load_menu_store() == original
        assert books.find_cookbook(books.load_cookbooks(), "supper")["recipes"] == recipes


def test_restaurant_choice_and_large_cookbook_count(menu_client, rules_app):
    client = menu_client
    path = "/api/cookbooks/supper/restaurant-menu?viewer_user_id=user-a"
    assert client.put(path, json=dict(menu_id="menu:brunch", previous_id=None)).status_code == 200
    assert set(linked(client)) == {"menu:dinner", "menu:brunch"}
    assert client.delete(endpoint(), json={"menu_id": "menu:brunch"}).status_code == 200
    assert client.get(path).json["menuId"] == "menu:brunch"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        catalog = books.load_cookbooks()
        books.find_cookbook(catalog, "supper")["recipes"].extend(
            dict(url=f"https://example.com/extra{i}", name=f"Extra {i}") for i in range(50)
        )
        books.save_cookbooks(catalog)
    stream = client.get("/sections/cookbooks?view=cards&id=supper", headers={"Accept": "application/x-ndjson"})
    assert stream.mimetype == "application/x-ndjson"
    header = json.loads(stream.data.splitlines()[0])
    assert header["book"]["linkedMenuCount"] == 1
    assert header["book"]["menuName"] == "Weekend brunch"


def test_studio_saves_are_automatic_and_edits_are_shared(menu_client):
    client = menu_client
    path = "/cookbooks/supper/menu-builder/studio/"
    headers = {"X-Requested-With": "fetch"}
    draft = client.post(path + "original", json={}, headers=headers).json["draft"]
    draft["title"] = "Late supper"
    saved = client.post(path + "save", json={"draft": draft}, headers=headers).json
    key = "menu:" + saved["id"]
    assert key in linked(client)
    assert client.put(endpoint("bread"), json={"menu_id": key}).status_code == 200
    draft["title"] = "Early supper"
    assert client.post(path + "save", json=dict(saved, draft=draft), headers=headers).status_code == 200
    card = linked(client)[key]
    assert "Early supper" in card["name"]
    assert linked(client, "bread")[key] == card
    assert card in client.get("/api/menu-library").json["menus"]


def test_linked_menus_are_viewer_scoped_and_ignore_missing_sources(menu_client, rules_app):
    client = menu_client
    assert client.get(endpoint().split("?")[0]).status_code == 403
    assert client.get(endpoint("missing")).status_code == 404
    assert client.get(endpoint("unclassified")).status_code == 409
    assert client.put(endpoint(), json={"menu_id": []}).status_code == 400
    change = {"menu_id": "menu:brunch"}
    assert client.put(endpoint().replace("user-a", "user-b"), json=change).status_code == 403
    assert client.put(endpoint(), json=change).status_code == 200
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        store = menus.load_menu_store()
        store["menus"] = [m for m in store["menus"] if m["id"] != "brunch"]
        menus.save_menu_store(store)
    assert set(linked(client)) == {"menu:dinner"}
    assert client.put(endpoint(), json=change).status_code == 409


def test_linked_menus_in_browser(menu_client, rules_app):
    cookie = menu_client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "linked_menus.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    }, timeout=300)
    assert result["errors"] == []
