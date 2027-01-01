import json
from datetime import date, timedelta
from pathlib import Path

import pytest
from flask import session

from PushShoppingList.routes import main_routes
from PushShoppingList.services import pantry_service as pantry, recipe_edit_service, recipe_url_service
from test_ingredient_image_lightbox import run_browser
from test_rules_editor import rules_app


VIEW = "/sections/pantry?view="


@pytest.fixture
def inventory(rules_app):
    client = rules_app.test_client()
    with client.session_transaction() as auth:
        auth["user_id"] = "user-a"
    today = date.today()
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        pantry.save_pantry_inventory({"items": [
            dict(id="lime", ingredient_name="Limes", quantity=2, unit="pcs", storage_location="fridge",
                 expiration_date=(today + timedelta(days=1)).isoformat(), notes="private note"),
            dict(id="milk", ingredient_name="Milk", quantity=1, storage_location="fridge",
                 expiration_date=(today - timedelta(days=1)).isoformat()),
            dict(id="oil", ingredient_name="Olive oil", quantity=1, storage_location="pantry"),
        ]})
    return client


def test_dates_distinguish_freeze_reminders_and_expiration():
    def urgency(**values):
        return pantry.pantry_item_lifecycle_status(values, date(2026, 5, 3))["urgency"]

    assert urgency(freeze_by_date="2026-05-01") == "soon"
    assert urgency(freeze_by_date="2026-05-01", expiration_date="2026-05-04") == "soon"
    assert urgency(freeze_by_date="2026-05-01", expiration_date="2026-05-02") == "expired"
    assert urgency(expiration_date="2026-05-03") == "urgent"
    assert urgency(expiration_date="2026-05-02", status="used") == "done"
    assert urgency(expiration_date="2026-05-02", frozen_date="2026-05-01", status="frozen") == "safe"


def test_inventory_is_scoped_and_loads_details_on_demand(rules_app, inventory, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Inventory should not build recipe matches or load receipt history")

    monkeypatch.setattr(main_routes, "recipe_view_rows", unexpected)
    monkeypatch.setattr(main_routes, "receipt_history_for_view", unexpected)
    response = inventory.get(VIEW + "workspace")
    assert response.cache_control.no_store
    assert b"Limes" in response.data and b"private note" not in response.data
    assert inventory.get(VIEW + "item&id=lime").get_json()["item"]["notes"] == "private note"
    local_day = (date.today() + timedelta(days=2)).isoformat()
    inventory.set_cookie("ai_pantry_local_date", local_day)
    data = inventory.get(VIEW + "items").get_json()
    assert data["today"] == local_day
    assert next(i for i in data["items"] if i["id"] == "lime")["lifecycle_status"]["urgency"] == "expired"
    other = rules_app.test_client()
    with other.session_transaction() as auth:
        auth["user_id"] = "user-b"
    assert other.get(VIEW + "items").get_json()["items"] == []
    assert other.get(VIEW + "item&id=lime").status_code == 404
    guest = rules_app.test_client()
    guest.get("/guest/start")
    assert b"private note" not in guest.get(VIEW + "item&id=lime").data


def test_use_soon_matches_recipe_sections_and_excludes_expired_items(inventory, monkeypatch):
    monkeypatch.setattr(main_routes, "recipe_view_rows", lambda *args, **kwargs: [
        {"name": "Lime pie", "sections": {"PRODUCE": [{"name": "Limes"}], "DAIRY": [{"name": "Milk"}]}},
        {"name": "No ingredients yet", "sections": {}},
        {"name": "Pudding", "sections": {"DAIRY": [{"name": "Milk"}]}},
    ])
    response = inventory.get(VIEW + "soon")
    assert b"Lime pie" in response.data and b"50% match" in response.data
    assert b"Pudding" not in response.data and b"No ingredients yet" not in response.data
    assert b'name="missing_items" value="Milk"' in response.data


def test_purchases_respect_selected_location_and_past_use_by(inventory):
    result = inventory.post("/pantry/move_bought_items", json={"items": [
        {"name": "Limes", "quantity": 3, "storage_location": "counter"},
        {"name": "Milk", "quantity": 2, "storage_location": "fridge"},
        {"name": "Olive oil", "quantity": 2, "storage_location": "pantry"},
    ]})
    assert result.get_json()["ok"]
    items = inventory.get(VIEW + "items").get_json()["items"]
    assert len(items) == 5
    assert next(i for i in items if i["id"] == "oil")["quantity"] == 3
    assert next(i for i in items if i["id"] == "lime")["quantity"] == 2
    assert any(i["storage_location"] == "counter" and i["quantity"] == 3 for i in items)
    assert next(i for i in items if i["id"] == "milk")["quantity"] == 1


def test_bulk_move_prevents_partial_changes(inventory):
    def move(*ids):
        return inventory.post("/pantry/items/move_selected", data={
            "storage_location": "counter", "pantry_item_id": list(ids)
        }).get_json()

    assert not move("lime", "unknown")["ok"]
    assert inventory.get(VIEW + "item&id=lime").get_json()["item"]["storage_location"] == "fridge"
    assert move("lime", "oil")["count"] == 2
    items = inventory.get(VIEW + "items").get_json()["items"]
    assert {i["id"] for i in items if i["storage_location"] == "counter"} == {"lime", "oil"}


def test_bulk_remove_rejects_stale_selection(inventory):
    result = inventory.post("/pantry/items/delete_selected", data={
        "pantry_item_id": ["milk", "unknown"],
    }, headers={"X-Pantry-Workspace": "1"}).get_json()
    assert not result["ok"]
    assert "inventory changed" in result["message"]
    assert {i["id"] for i in inventory.get(VIEW + "items").get_json()["items"]} == {"lime", "milk", "oil"}


def run_pantry_browser(rules_app, inventory, scenario):
    cookie = inventory.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "pantry_workspace.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "cookie": {"name": cookie.key, "value": cookie.value}, "scenario": scenario,
    })
    assert result["errors"] == []


def test_pantry_bulk_selection(rules_app, inventory):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        pantry.save_pantry_inventory({"items": [
            dict(id=str(i), ingredient_name=f"Item {i:02}", quantity=1,
                 storage_location="fridge" if i % 2 else "pantry",
                 expiration_date=(date.today() + timedelta(days=[1, -1, 20][i % 3])).isoformat())
            for i in range(1, 13)
        ]})
    run_pantry_browser(rules_app, inventory, "selection")
    items = inventory.get(VIEW + "items").get_json()["items"]
    assert {i["id"] for i in items} == {str(i) for i in range(1, 13)} - {"1", "2"}
    assert {i["id"] for i in items if i["storage_location"] == "counter"} == {"3", "4"}


def test_add_first_pantry_item_from_grid(rules_app, inventory):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        pantry.save_pantry_inventory({"items": []})
    run_pantry_browser(rules_app, inventory, "add")
    items = inventory.get(VIEW + "items").get_json()["items"]
    assert [(item["ingredient_name"], item["quantity"]) for item in items] == [("Pears", 4)]


def test_pantry_navigation_and_editing(rules_app, inventory):
    run_pantry_browser(rules_app, inventory, "navigation")
    lime = inventory.get(VIEW + "item&id=lime").get_json()["item"]
    assert lime["quantity"] == 5
    assert lime["notes"] == "private note"


def test_pantry_recipe_badge_preference(rules_app, inventory):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        urls = []
        for title, metadata in [
            ("Lime pie", {"ai_inferred": True}),
            ("Lime tart", {"source_type": "menu_item_inferred"}),
            ("Limeade", {}),
        ]:
            url = f"https://example.com/lime-{len(urls)}"
            urls.append(url)
            recipe_url_service.save_recipe_url_name(url, title)
            recipe_edit_service.save_recipe_output(url, {
                "source_url": url, "recipe_title": title, "ingredients": [{"ingredient": "Limes"}],
                **metadata,
            })
        recipe_url_service.save_recipe_urls(urls)
    run_pantry_browser(rules_app, inventory, "badges")
