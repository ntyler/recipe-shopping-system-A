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
                "notes": "personal recipe notes",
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
    monkeypatch.setattr(routes, "load_menu_store", lambda: {"menus": [
        {"id": "dinner", "cookbook_id": "supper", "menu_title": "Dinner"},
        {"id": "dessert", "cookbook_id": "other", "menu_title": "Dessert"},
    ]})
    monkeypatch.setattr(routes, "menu_pdf_logs_for_cookbook", lambda book_id: [
        {"id": "first", "menu_id": "dinner", "local_pdf_path": "/private/menu.pdf"},
        {"id": "second", "menu_id": "dinner", "cloudflare_pdf_url": "https://example.com/supper.pdf"},
    ] if book_id == "supper" else [])
    response = cookbook_client.get("/sections/cookbooks?view=cards&id=supper")
    assert b"/private/" not in response.data
    assert [link["url"] for link in response.get_json()["links"]] == [
        "/menus/dinner", "/menus/dinner/pdf/first", "https://example.com/supper.pdf",
    ]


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
