"""Restaurant rows, explicit order dates and workspace isolation."""
import json
from pathlib import Path

import pytest
from flask import session

from PushShoppingList.routes import main_routes as routes
from PushShoppingList.services import cookbook_service as books
from PushShoppingList.services import recipe_edit_service as editor
from PushShoppingList.services.menu_recommendations import menu_picks
from test_ingredient_image_lightbox import run_browser
from test_mobile_cookbooks import cookbook_client
from test_rules_editor import rules_app


DETAIL = "/sections/cookbooks?view=cards&id=supper"


@pytest.fixture
def menu(cookbook_client, rules_app, monkeypatch):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        payload = books.load_cookbooks()
        book = books.find_cookbook(payload, "supper")
        for i in range(10):
            name = f"Dish {i}"
            url = f"https://example.com/menu/{i}"
            book["recipes"].append({"name": name, "url": url, "menu_section": f"Course {i % 4}",
                                    "menu_price": "$8.00", "menu_order_url": "https://example.com/order"})
            editor.save_recipe_output(url, {
                "source_url": url, "recipe_title": name, "rating": [5, 1, 4][i] if i < 3 else 0,
                "ingredients": [{"ingredient": "peanuts" if i == 0 else "tomato"}],
            })
        books.save_cookbooks(payload)
    monkeypatch.setattr(routes, "load_food_rules", lambda: {
        "avoid": [{"label": "Private rule", "terms": ["peanut"]}],
    })
    return cookbook_client


def test_menu_picks_are_local_and_filter_feedback(menu):
    detail = menu.get(DETAIL).json
    banner = detail["banner"]
    assert not banner["orders"]
    response = menu.get(banner["picksUrl"])
    assert response.cache_control.no_store
    picks = response.json["picks"]
    assert len(picks) == 6
    assert picks[0] == {"url": detail["cards"][0]["url"], "reason": "Your favorite"}
    assert picks[1]["url"].endswith("/menu/2") and "4/5" in picks[1]["reason"]
    assert not any(row["url"].endswith(("/menu/0", "/menu/1")) for row in picks)
    assert len({row["url"] for row in picks}) == len(picks)
    assert b"Private rule" not in response.data and b"ingredients" not in response.data
    assert not menu.get(DETAIL).json["banner"]["orders"]


def test_orders_require_a_member_and_survive_cover_changes(menu, rules_app):
    detail = menu.get(DETAIL).json
    banner = detail["banner"]
    endpoint = banner["ordersUrl"]
    url = detail["cards"][0]["url"]
    record = {"url": url, "date": "2025-01-03"}
    assert menu.put(endpoint, json=dict(record, date="9999-12-31")).status_code == 400
    assert menu.put(endpoint, json=dict(record, date="2025-02-29")).status_code == 400
    assert menu.put(endpoint, json=dict(record, url="https://example.com/dish2")).status_code == 404
    assert menu.put(endpoint.replace("user-a", "user-b"), json=record).status_code == 403
    assert menu.put(endpoint, json=record).json["orders"] == {url: record["date"]}
    assert url not in {row["url"] for row in menu.get(banner["picksUrl"]).json["picks"]}
    menu.patch(banner["url"], json={"favorite": True})
    assert menu.get(DETAIL).json["banner"]["orders"] == {url: record["date"]}
    assert not menu.get(DETAIL.replace("supper", "bread")).json["banner"]["orders"]
    other = rules_app.test_client()
    with other.session_transaction() as s:
        s["user_id"] = "user-b"
    assert other.delete(endpoint, json=record).status_code == 403
    assert other.get(banner["picksUrl"]).status_code == 403
    assert menu.put(endpoint, json=dict(record, date="2025-02-01")).json["orders"] == {url: "2025-02-01"}
    assert menu.delete(endpoint, json={"url": url}).json["orders"] == {}
    assert menu.get(DETAIL).json["cards"] == detail["cards"]


def test_picks_sample_sections_and_follow_confirmed_orders():
    rows = [{"url": str(i), "menu_section": name} for i, name in
            enumerate(["Soup", "Soup", "Rice", "Seafood", "Rice", "Starters", "Rice", "Soup"])]
    book = {"recipes": rows}
    assert [p["url"] for p in menu_picks(book, {}.get, {})] == ["0", "2", "3", "5"]
    book["menu_orders"] = {"2": "2025-01-01"}
    assert menu_picks(book, {}.get, {})[0] == {"url": "4", "reason": "More from Rice"}
    assert not books.normalize_cookbooks_payload({"cookbooks": [
        {"id": "empty", "name": "Empty", "recipes": [], "menu_orders": book["menu_orders"]}
    ]})["cookbooks"][0].get("menu_orders")


def test_menu_recommendation_controls(menu, rules_app):
    cookie = menu.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "menu_recommendations.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert not result["errors"]
    assert not menu.get(DETAIL).json["banner"]["orders"]
