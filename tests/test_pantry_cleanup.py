"""Cleanup tests use temporary workspaces and clocks. No live stock or receipts."""
from datetime import timedelta

import pytest
from flask import session

from PushShoppingList.services import item_state_service as states
from PushShoppingList.services import pantry_cleanup as cleanup, pantry_service as pantry
from PushShoppingList.services import shopping_list_service as shopping
from test_pantry_workspace import inventory, rules_app, run_pantry_browser, VIEW


def view(client):
    return client.get(VIEW + "items").get_json()


def post(client, action="remove", status=200, **payload):
    payload.setdefault("revision", view(client)["revision"])
    response = client.post("/pantry/cleanup", json={"action": action, **payload})
    assert response.status_code == status, response.data
    return response.get_json()


def remove(client, key="lime", quantity=1, kind="waste", **kwargs):
    return post(client, kind=kind, items=[{"id": key, "quantity": quantity}], **kwargs)


def test_partial_receipt_stock_restore_and_reporting(inventory):
    stock = pantry.load_pantry_inventory("user-a")
    lime = next(i for i in stock["items"] if i["id"] == "lime")
    lime.update(purchase_price=3.99, purchase_quantity=2, purchase_unit="pcs", currency="USD",
                barcode="12345", batch_id="batch", source_receipt_id="receipt-x", source="receipt")
    pantry.save_pantry_inventory(stock, "user-a")
    before = view(inventory)
    result = remove(inventory, reason="Spoiled", notes="Half of batch")
    data = view(inventory)
    assert len(data["items"]) == 3
    entry, = data["trash"]
    assert entry["quantity"] == 1 and entry["waste_value"] == 2
    assert entry["reason"] == "Spoiled" and entry["source_receipt_id"] == "receipt-x"
    assert "private note" not in str(data)
    remove(inventory, revision=before["revision"], status=409)
    post(inventory, "restore", ids=[entry["id"]])
    stock = pantry.load_pantry_inventory("user-a")
    restored = next(i for i in stock["items"] if i["id"] == "lime")
    assert restored["quantity"] == 2 and restored["barcode"] == "12345"
    assert restored["expiration_date"] == lime["expiration_date"] and restored["notes"] == "private note"
    event = stock["cleanup"]["events"][entry["id"]]
    assert event["waste_quantity"] == 0 and event["restored_at"] and event["waste_value"] is None
    assert not stock["cleanup"]["recovery"]
    post(inventory, "restore", ids=[entry["id"]], status=409)
    post(inventory, "undo", operation=result["operation"], status=409)


def test_usage_undo_and_retention(inventory, monkeypatch):
    start = cleanup._now()
    monkeypatch.setattr(cleanup, "_now", lambda: start)
    used = remove(inventory, "milk", kind="used")
    assert len(view(inventory)["items"]) == 2 and not view(inventory)["trash"]
    post(inventory, "undo", operation=used["operation"])
    assert len(view(inventory)["items"]) == 3
    result = remove(inventory, "milk", kind="used")
    remove(inventory, "oil", kind="correction", reason="Duplicate entry")
    remove(inventory, quantity=2)
    assert not view(inventory)["items"] and len(view(inventory)["trash"]) == 2
    monkeypatch.setattr(cleanup, "_now", lambda: start + timedelta(seconds=10))
    post(inventory, "undo", operation=result["operation"], status=400)
    assert len(pantry.load_pantry_inventory("user-a")["cleanup"]["recovery"]) == 2
    monkeypatch.setattr(cleanup, "_now", lambda: start + timedelta(days=30))
    cleanup.maintain(user_id="user-a")
    data = view(inventory)
    assert not data["items"] and not data["trash"]
    events = pantry.load_pantry_inventory("user-a")["cleanup"]["events"].values()
    assert len(events) == 4 and sum(e["waste_quantity"] for e in events) == 2
    assert all(e["waste_value"] is None for e in events)
    assert view(inventory)["revision"] == data["revision"]


def test_invalid_bulk_is_atomic(inventory):
    original = view(inventory)
    milk = {"id":"milk","quantity":1}
    for row in [milk, {"id":"unknown","quantity":1}, {"id":"oil","quantity":0},
                *({"id":"lime","quantity":value} for value in [-1,3,0.5,"NaN","Infinity",True,None])]:
        post(inventory, items=[milk,row], kind="waste", status=409 if row["id"] == "unknown" else 400)
    remove(inventory, reason="Duplicate entry", status=400)
    assert view(inventory)["revision"] == original["revision"]
    remove(inventory, key="oil", quantity=0.2)
    remove(inventory, key="oil", quantity=0.1)
    assert next(i for i in view(inventory)["items"] if i["id"] == "oil")["quantity"] == 0.7


def test_isolation_purge_and_stale_writes(rules_app, inventory):
    stale = pantry.load_pantry_inventory("user-a")
    remove(inventory, quantity=2)
    with pytest.raises(pantry.InventoryConflict):
        pantry.save_pantry_inventory(stale, "user-a")
    entry, = view(inventory)["trash"]
    guest = rules_app.test_client()
    guest.get("/guest/start")
    denied = guest.post("/pantry/cleanup", json={"action":"restore", "ids":[entry["id"]],
                                                "revision":view(inventory)["revision"]})
    assert denied.status_code in (401, 403)
    other = rules_app.test_client()
    with other.session_transaction() as auth:
        auth["user_id"] = "user-b"
    assert view(other)["trash"] == []
    post(other, "restore", ids=[entry["id"]], status=409)
    post(inventory, "purge", ids=[entry["id"]], status=400)
    post(inventory, "purge", ids=[entry["id"],"missing"], confirm=True, status=409)
    post(inventory, "purge", ids=[entry["id"]], confirm=True)
    ledger = pantry.load_pantry_inventory("user-a")["cleanup"]
    assert not ledger["recovery"] and ledger["events"][entry["id"]]["waste_quantity"] == 2
    assert len(view(inventory)["items"]) == 2


def test_restore_missing_location_separate_batches(inventory):
    pantry.add_pantry_storage_location("Shed", user_id="user-a")
    pantry.update_pantry_item("oil", {"storage_location":"Shed"}, user_id="user-a")
    remove(inventory, "oil")
    pantry.remove_pantry_storage_locations(["Shed"], user_id="user-a")
    pantry.add_or_increment_pantry_item({"ingredient_name":"Olive oil","quantity":5,"storage_location":"pantry"},
                                       user_id="user-a")
    entry, = view(inventory)["trash"]
    assert entry["needs_location"]
    key = entry["id"]
    post(inventory, "restore", ids=[key], status=400)
    post(inventory, "restore", ids=[key], locations={key:"pantry"})
    assert sorted(i["quantity"] for i in view(inventory)["items"] if i["ingredient_name"] == "Olive oil") == [1,5]


def test_shopping_replacement_and_undo(rules_app, inventory):
    rows = [{"id":"lime","quantity":1,"replace":True,"replacement_quantity":3},
            {"id":"milk","quantity":1,"replace":True}]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["Milk"])
        states.save_item_state({"milk":{"manual_qty":"2 cartons"}})
    result = post(inventory, items=rows, kind="waste")
    assert result["shopping_changed"] and result["warnings"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        lines = shopping.load_items()
        assert len(lines) == 2
        key = lines[-1].lower()
        assert states.load_item_state()[key]["manual_qty"] == "3 pcs"
    post(inventory, "undo", operation=result["operation"])
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert shopping.load_items() == ["Milk"]
        assert states.load_item_state() == {"milk":{"manual_qty":"2 cartons"}}
    again = post(inventory, items=rows, kind="waste")
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        states.save_item_manual_qty(key, "4 pcs")
    post(inventory, "undo", operation=again["operation"])
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert len(shopping.load_items()) == 2
        assert states.load_item_state()[key]["manual_qty"] == "4 pcs"


def test_replacement_rolls_back_on_inventory_conflict(rules_app, inventory, monkeypatch):
    def fail(*args, **kwargs):
        raise pantry.InventoryConflict("Conflict")

    monkeypatch.setattr(pantry,"save_pantry_inventory",fail)
    post(inventory, kind="waste", items=[{"id":"oil","quantity":1,"replace":True}], status=409)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert not shopping.load_items() and not states.load_item_state()
    assert len(view(inventory)["items"]) == 3


def test_receipt_price_and_retained_receipt(inventory):
    headers = {"X-Pantry-Workspace": "1"}
    receipt = "Welcome to Meijer #432\n07/04/2026\n4148302201     WHOLE MILK         5.29  F\nTOTAL $5.29"
    key = inventory.post("/pantry/receipt/upload", headers=headers, data={"receipt_text": receipt}).get_json()["receipt_id"]
    form = {"receipt_id": key, "action": "all", "store_name": "Meijer", "purchase_date": "2026-07-04",
            "receipt_total": "5.29", "currency_code": "CAD"}
    assert inventory.post("/pantry/receipt/add", headers=headers, data=form).get_json()["ok"]
    item, = [i for i in view(inventory)["items"] if i["source_receipt_id"] == key]
    remove(inventory, key=item["id"])
    entry, = view(inventory)["trash"]
    assert entry["currency"] == "CAD" and entry["waste_value"] == 5.29
    post(inventory, "purge", ids=[entry["id"]], confirm=True)
    assert inventory.get(f"/pantry/receipts/{key}/file").text == receipt


def test_food_rule_and_legacy_removals(inventory):
    pantry.update_pantry_item("milk", {"product_name":"With citric acid"}, user_id="user-a")
    response = post(inventory, kind="waste", items=[{"id":"milk","quantity":1,"replace":True}])
    assert response["warnings"] and not response["shopping_changed"]
    assert pantry.update_pantry_item_lifecycle_action("oil", "mark_used", user_id="user-a")["ok"]
    assert pantry.delete_pantry_item("lime", user_id="user-a")["ok"]
    assert not view(inventory)["items"]
    assert sorted(e["kind"] for e in view(inventory)["trash"]) == ["correction","waste"]


def test_bulk_restore_and_undo_once(inventory):
    rows = [{"id":"lime","quantity":1},{"id":"milk","quantity":1}]
    result = post(inventory, items=rows, kind="waste")
    post(inventory, "undo", operation=result["operation"])
    post(inventory, "undo", operation=result["operation"], status=409)
    assert not view(inventory)["trash"]
    post(inventory, items=rows, kind="correction")
    ids = [entry["id"] for entry in view(inventory)["trash"]]
    post(inventory, "restore", ids=ids)
    assert {i["id"]:i["quantity"] for i in view(inventory)["items"]} == {"lime":2,"milk":1,"oil":1}


def test_pantry_cleanup_in_browser(rules_app, inventory):
    run_pantry_browser(rules_app, inventory, "cleanup")
