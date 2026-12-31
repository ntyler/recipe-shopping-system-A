"""Phone cookbook library, details, menu and management entry points."""
import json
from pathlib import Path

import pytest
from flask import session as flask_session

from PushShoppingList.routes import main_routes as routes
from PushShoppingList.services import cookbook_service
from PushShoppingList.services import recipe_edit_service as edit
from PushShoppingList.services import recipe_url_service as urls
from test_ingredient_image_lightbox import run_browser
from test_rules_editor import rules_app


@pytest.fixture
def cookbook_client(rules_app):
    client = rules_app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = "user-a"
    with rules_app.test_request_context("/"):
        flask_session["user_id"] = "user-a"
        rows = []
        for i, name in enumerate(["Papas a la Huancaína", "Roast chicken", "Challah"]):
            url = f"https://example.com/dish{i}"
            urls.save_recipe_url_name(url, name)
            edit.save_recipe_output(url, {
                "source_url": url, "recipe_title": name, "favorite": i == 0,
                "notes": "personal recipe notes", "ai_inferred": i == 0,
            })
            rows.append({"url": url, "name": name})
        urls.save_recipe_urls([row["url"] for row in rows])
        rows[0].update(menu_section="Starters", menu_price="$12.50",
                       menu_order_url="https://example.com/order")
        rows[1].update(menu_section="Mains", menu_order_url="javascript:void(0)")
        cookbook_service.save_cookbooks({"cookbooks": [
            {"id": "supper", "name": "Supper Club", "recipes": rows[:2]},
            {"id": "bread", "name": "Breads", "recipes": rows[2:]},
            *[{"id": f"set{i}", "name": f"Collection {i}", "recipes": []} for i in range(10)],
            {"id": "unclassified", "name": "Unclassified", "recipes": []},
        ]})
    return client


def test_mobile_cookbooks_load_one_collection_at_a_time(cookbook_client, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Browsing the library should not build the full cookbook editor")

    monkeypatch.setattr(routes, "cookbooks_context", unexpected)
    monkeypatch.setattr(routes, "recipe_view_rows", unexpected)
    library = cookbook_client.get("/sections/cookbooks?view=library")
    assert library.cache_control.no_store
    books = library.get_json()["books"]
    assert books[0]["name"] == "Supper Club" and books[0]["count"] == 2 and books[0]["menu"]
    assert "Challah" in books[1]["titles"] and not books[1]["menu"]
    assert next(b for b in books if b["id"] == "unclassified")["system"]
    assert b"example.com" not in library.data
    response = cookbook_client.get("/sections/cookbooks?view=cards&id=supper")
    assert response.cache_control.no_store and b"personal recipe notes" not in response.data
    first, second = response.get_json()["cards"]
    assert first["favorite"] and first["section"] == "Starters" and first["price"] == "$12.50"
    assert first["orderUrl"] == "https://example.com/order"
    assert second["orderUrl"] == ""
    choices = cookbook_client.get("/sections/cookbooks?view=choices&id=supper").get_json()["choices"]
    assert [row["name"] for row in choices] == ["Challah"]


def test_mobile_cookbooks_link_only_the_selected_restaurant_and_its_pdfs(cookbook_client, monkeypatch):
    store = {"menus": [
        {"id": "dinner", "cookbook_id": "supper", "menu_title": "Dinner", "restaurant_id": "club"},
        {"id": "dessert", "cookbook_id": "other", "menu_title": "Dessert"},
    ], "restaurants": [{
        "id": "club", "restaurant_name": "Club Kitchen", "cuisine_tags": ["Peruvian"],
        "restaurant_website_url": "https://example.com/club", "phone": "private",
        "ordering_links": [{"url": "https://example.com/order", "provider": "doordash"},
                           {"url": "javascript:alert(1)"}, {"url": "https://example.com/old", "active": False}],
    }]}
    monkeypatch.setattr(routes, "load_menu_store", lambda: store)
    monkeypatch.setattr(routes, "menu_pdf_logs_for_cookbook", lambda book_id: [
        {"id": "first", "menu_id": "dinner", "local_pdf_path": "/private/menu.pdf"},
        {"id": "second", "menu_id": "dinner", "cloudflare_pdf_url": "https://example.com/supper.pdf"},
    ] if book_id == "supper" else [])
    response = cookbook_client.get("/sections/cookbooks?view=cards&id=supper")
    assert b"/private/" not in response.data
    assert [link["url"] for link in response.get_json()["links"]] == [
        "/menus/dinner", "/menus/dinner/pdf/first", "https://example.com/supper.pdf",
    ]
    assert response.get_json()["restaurant"] == {
        "name": "Club Kitchen", "cuisines": ["Peruvian"],
        "links": [{"name": "Website", "url": "https://example.com/club"},
                  {"name": "DoorDash", "url": "https://example.com/order"}],
    }
    store["menus"].append({"id": "second", "cookbook_id": "supper", "restaurant_id": "other"})
    assert not cookbook_client.get("/sections/cookbooks?view=cards&id=supper").get_json()["restaurant"]


def test_cookbook_library_does_not_cross_workspaces(cookbook_client, rules_app):
    other = rules_app.test_client()
    with other.session_transaction() as session:
        session["user_id"] = "user-b"
    guest = rules_app.test_client()
    guest.get("/guest/start")
    for client in (other, guest):
        assert b"Supper Club" not in client.get("/sections/cookbooks?view=library").data
        for view in ("cards", "choices"):
            assert client.get(f"/sections/cookbooks?view={view}&id=supper").status_code == 404


def test_mobile_cookbook_flows(cookbook_client, rules_app):
    cookie = cookbook_client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "mobile_cookbooks.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []


def test_imported_menu_header_uses_the_restaurant_not_the_first_dish(cookbook_client, rules_app, monkeypatch):
    with rules_app.test_request_context("/"):
        flask_session["user_id"] = "user-a"
        catalog = cookbook_service.load_cookbooks()
        dish = catalog["cookbooks"][0]["recipes"][0]
        dish["menu_mega_snapshot_id"] = "imported"
        cookbook_service.save_cookbooks(catalog)
        edit.save_recipe_output(dish["url"], {
            "source_url": dish["url"], "source_menu_url": "https://example.com/menu",
            "restaurant_name": "Imported name", "cuisine_tags": ["Dish only"],
            "restaurant_website_url": "javascript:alert(1)",
        })
    store = {"restaurants": []}
    monkeypatch.setattr(routes, "load_menu_store", lambda: store)
    endpoint = "/sections/cookbooks?view=cards&id=supper"
    assert cookbook_client.get(endpoint).get_json()["restaurant"] == {
        "name": "Imported name", "cuisines": [], "links": [],
    }
    store["restaurants"].append({"source_menu_url": "https://example.com/menu",
                                 "restaurant_name": "Updated name", "cuisine_tags": ["Peruvian"]})
    first = cookbook_client.get(endpoint, headers={"Accept": "application/x-ndjson"}).data.splitlines()[0]
    assert json.loads(first)["restaurant"] == {"name": "Updated name", "cuisines": ["Peruvian"], "links": []}


def test_cookbook_stream_is_ordered_private_and_complete(cookbook_client, rules_app):
    """The first usable rows arrive before the remainder. Browsing stays read-only."""
    with rules_app.test_request_context("/"):
        flask_session["user_id"] = "user-a"
        data = cookbook_service.load_cookbooks()
        rows = data["cookbooks"][0]["recipes"]
        rows.extend({"url": f"https://example.com/new{i}", "name": f"New {i}"}
                    for i in range(115))
        cookbook_service.save_cookbooks(data)
        before = cookbook_service.load_cookbooks()

    page = cookbook_client.get("/cookbooks")
    assert page.status_code == 200 and page.cache_control.private and page.cache_control.no_store
    assert b"cookbook-collection.js" in page.data and b'id="mobileCookbooks"' in page.data
    endpoint = "/sections/cookbooks?view=cards&id=supper"
    headers = {"Accept": "application/x-ndjson"}
    result = cookbook_client.get(endpoint, headers=headers)
    assert result.mimetype == "application/x-ndjson"
    assert result.cache_control.private and result.cache_control.no_store
    body = result.data
    assert b"personal recipe notes" not in body
    first, *remaining = map(json.loads, body.splitlines())
    assert len(first["cards"]) == 16
    assert first["book"]["count"] == 117
    cards = first["cards"] + [entry for group in remaining for entry in group]
    assert [card["url"] for card in cards] == [item["url"] for item in rows]
    assert cards == cookbook_client.get(endpoint).get_json()["cards"]
    other = rules_app.test_client()
    with other.session_transaction() as session:
        session["user_id"] = "user-b"
    assert other.get(endpoint, headers=headers).status_code == 404
    with rules_app.test_request_context("/"):
        flask_session["user_id"] = "user-a"
        assert before == cookbook_service.load_cookbooks()


def test_indexed_menu_precedence_matches_original():
    items = [
        dict(id="a", item_name="Same name", cookbook_id="other", url="https://example.com/a"),
        dict(id="b", item_name="Same name", cookbook_id="supper", url="https://example.com/b"),
        dict(id="c", item_name="Same name", cookbook_id="supper", url="https://example.com/c"),
    ]
    store = {"items": items}
    indexed = cookbook_service.indexed_menu_store(store)
    for row in (dict(name="Same name"), dict(name="Same name", menu_item_id="c"),
                dict(name="Same name", source_url=items[2]["url"], menu_order_url=items[0]["url"]),
                dict(name="Missing")):
        expected = cookbook_service.menu_store_item_for_recipe(row, store, "supper")
        assert cookbook_service.menu_store_item_for_recipe(row, indexed, "supper") == expected
