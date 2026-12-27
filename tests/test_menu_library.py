"""Exercise the authenticated library, full selection and cookbook-backed views."""
import json
from pathlib import Path

import pytest
from flask import session

from PushShoppingList.services import cookbook_service, menu_store_service as menus
from test_rules_editor import rules_app
from test_ingredient_image_lightbox import run_browser


@pytest.fixture
def menu_client(rules_app):
    client = rules_app.test_client()
    with client.session_transaction() as current:
        current["user_id"] = "user-a"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        cookbook_service.save_cookbooks({"cookbooks": [
            {"id": "dinner", "name": "Dinner", "recipes": [
                {"name": "Spiced carrots", "url": "https://example.com/carrots",
                 "menu_price": "$3.50", "menu_section": "Starters", "menu_item_id": "carrots"},
            ]},
            {"id": "other", "name": "Other", "recipes": [
                {"name": "Water", "url": "https://example.com/water", "menu_section": "Miscellaneous"},
            ]},
        ]})
        menus.save_menu_store({
            "restaurants": [dict(id="cafe", restaurant_name="Test Cafe")],
            "menus": [dict(id="lunch", menu_title="Summer Lunch", restaurant_id="cafe",
                           source_type="imported_menu", private_note="private menu notes")],
            "sections": [dict(menu_id="lunch", id=f"s{i}", display_order=i, section_name=f"Section {i}")
                         for i in range(3)],
            "items": [dict(menu_id="lunch", id=f"i{i}", display_order=i, menu_section_id=f"s{i // 40}",
                           item_name=f"Dish {i}", menu_price="$4.50", menu_description="Check description",
                           menu_order_url="javascript:void(0)") for i in reversed(range(120))],
            "pdf_logs": [dict(id="l1", menu_id="lunch", local_pdf_path="private/local/path",
                              cloudflare_pdf_url="javascript:void(0)", pdf_title="Lunch PDF")],
        })
    return client


def test_menu_library_scoped_summaries_and_no_implicit_import(menu_client, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        before = menus.load_menu_store()
    response = menu_client.get("/api/menu-library")
    assert response.cache_control.private and response.cache_control.no_store
    assert b"private menu notes" not in response.data and b"Check description" not in response.data
    lunch, dinner = response.get_json()["menus"]
    assert lunch["count"] == 120 and lunch["pdfs"] == 1
    assert "Dish 119" in lunch["items"]
    assert dinner["fromBook"] and dinner["count"] == 1
    assert b"Spiced carrots" in menu_client.get(dinner["href"]).data
    assert b"javascript:void" not in menu_client.get(lunch["href"]).data
    assert b"Check description" not in menu_client.get(lunch["edit"]).data
    logs = menu_client.get("/api/menu-history?menu_id=lunch")
    assert logs.get_json()["logs"][0]["pdf_title"] == "Lunch PDF"
    assert b"private/local/path" not in logs.data and b"javascript:void" not in logs.data
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert before == menus.load_menu_store()
        before["menus"][0]["cookbook_id"] = "dinner"
        menus.save_menu_store(before)
    assert len(menu_client.get("/api/menu-library").get_json()["menus"]) == 1
    other = rules_app.test_client()
    with other.session_transaction() as current:
        current["user_id"] = "user-b"
    guest = rules_app.test_client()
    guest.get("/guest/start")
    for client in (other, guest):
        assert b"Summer Lunch" not in client.get("/api/menu-library").data
        for path in (lunch["href"], dinner["href"], "/api/menu-history?menu_id=lunch"):
            assert client.get(path).status_code == 404


def test_menu_library_in_browser(menu_client, rules_app):
    cookie = menu_client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "menu_library.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []
