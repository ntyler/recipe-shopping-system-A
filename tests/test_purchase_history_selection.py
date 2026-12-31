"""Purchase History actions run against real, isolated shopping and pantry stores."""
import json
from pathlib import Path
import pytest
from flask import session
from test_shopping_workspace import (
    API,
    shop,
    packages,
    kitchen,
    studio,
    wheat_recipe,
    reviewed,
    recipe_client,
    rules_app,
    run_browser,
)
from PushShoppingList.services import (
    shopping_trip_service as trips,
    pantry_service as pantry,
)
from PushShoppingList.services import pantry_selection as refill

HEAD = {"X-CSRF-Token": "test", "X-Viewer-User-Id": "user-a"}


@pytest.fixture
def purchases(shop):
    c = shop.client
    with c.session_transaction() as auth:
        auth.update(user_id="user-a", admin_csrf="test")
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        trips._save(
            {
                "trips": [
                    dict(
                        id="1",
                        date="2026-12-20",
                        store_label="Market",
                        list_name="Weekly groceries",
                        status="completed",
                        purchases=[
                            dict(name="Eggs", id="eggs", quantity=12, unit="each"),
                            dict(name="Milk", id="milk", quantity=2, unit="cup"),
                            dict(name="Rice", id="rice", quantity=2, size="5 lb"),
                            dict(
                                name="Chicken broth",
                                id="stock",
                                quantity=1,
                                size="48 fl oz",
                                code="036000291452",
                            ),
                            dict(name="Lemons", id="lemons", quantity=4, unit="each"),
                            dict(name="Coffee", id="unknown"),
                        ],
                    ),
                    dict(
                        id="2",
                        date="2026-12-19",
                        store_label="Grocer",
                        list_name="Weekend",
                        status="completed",
                        purchases=[dict(name="Eggs", id="eggs", quantity=6, unit="each")],
                    ),
                ]
            }
        )
        pantry.save_pantry_inventory(
            dict(
                items=[
                    dict(id="e", ingredient_name="Eggs", quantity=4, unit="each"),
                    dict(id="m", ingredient_name="Milk", quantity=16, unit="fl oz"),
                    dict(id="r", ingredient_name="Rice", quantity=7, unit="lb"),
                    dict(
                        id="e-old",
                        ingredient_name="Eggs",
                        quantity=8,
                        unit="each",
                        expiration_date="2000-01-01",
                    ),
                ]
            )
        )
    return shop


def groups(c):
    return c.get(API + "&view=history").json["history"]


def post(c, body, code=200):
    r = c.post(API, json=body, headers=HEAD)
    assert r.status_code == code, r.data
    return r


def review(c, mode, *lines):
    payload = dict(action="purchase_history", mode=mode, stage="review", ids=[s["uid"] for s in lines])
    r = post(c, payload).json
    return r["lines"], dict(payload, stage="apply", token=r["token"])


def history(c, resp, action):
    area, key, uid = json.loads(resp.headers["X-Edit-History"])
    r = c.post(
        "/api/edit-history?area=" + area, json=dict(direction=action, id=uid, record=key), headers=HEAD
    )
    assert r.status_code == 200, r.data


def lot(row, **kwargs):
    return {
        **{k: row[k] for k in ("uid", "amount", "unit", "date", "name", "location", "expiration")},
        **kwargs,
    }


def test_rebuy(purchases):
    c = purchases.client
    original = groups(c)
    first, second = original[:2]
    assert first["lines"][0]["uid"] != second["lines"][0]["uid"]
    rows, apply = review(c, "cart", *first["lines"], *second["lines"])
    eggs, milk, rice, broth, lemons, unknown, duplicate = rows
    assert eggs["suggestion"] == "8" and eggs["free"] == "4", eggs
    assert milk["status"] == "covered", milk
    assert rice["suggestion"] == "5", rice
    assert unknown["status"] == duplicate["status"] == "verify"
    apply["entries"] = [dict(uid=s["uid"], amount=s["suggestion"], unit=s["unit"]) for s in (eggs, rice)]
    assert c.post(API, json=apply).status_code == 403
    assert c.post(API.replace("user-a", "user-b"), json=apply, headers=HEAD).status_code == 403
    post(c, dict(apply, entries=[apply["entries"][0]] * 2), 400)
    post(c, dict(apply, ids=["forged"]), 409)
    saved = post(c, apply)
    post(c, apply, 409)
    assert groups(c) == original
    result, _ = review(c, "cart", first["lines"][0])
    assert result[0]["status"] == "cart", result
    cart = c.get(API + "&view=cart").json
    assert any(s["label"] == "Purchase History" for r in cart["rows"] for s in r.get("sources", []))
    history(c, saved, "undo")
    assert len(c.get(API + "&view=cart").json["rows"]) == 1
    history(c, saved, "redo")
    assert len(c.get(API + "&view=cart").json["rows"]) == 3
    with purchases.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert len(pantry.load_pantry_inventory()["items"]) == 4


def test_import_and_history(purchases):
    c = purchases.client
    original = groups(c)
    egg, lemon = original[0]["lines"][::4]
    (e, l), apply = review(c, "pantry", egg, lemon)
    assert e["status"] == "duplicate" and l["status"] == "ready"
    post(c, dict(apply, entries=[lot(l), lot(e)]), 400)
    post(c, dict(apply, entries=[lot(l, amount="-1")]), 400)
    apply["entries"] = [lot(l, amount="1"), lot(e, confirm=True)]
    saved = post(c, apply)
    post(c, apply, 409)
    assert groups(c) == original
    (e, l), again = review(c, "pantry", egg, lemon)
    assert e["status"] == "imported" and l["status"] == "partial" and l["amount"] == "3"
    post(c, dict(again, entries=[lot(e)]), 400)
    history(c, saved, "undo")
    assert review(c, "pantry", lemon)[0][0]["status"] == "ready"
    history(c, saved, "redo")
    with purchases.app.test_request_context("/"):
        session["user_id"] = "user-a"
        data = pantry.load_pantry_inventory()
        data["items"] = []
        pantry.save_pantry_inventory(data)
    assert review(c, "pantry", egg)[0][0]["status"] == "imported"


def test_receipt_survives_consumption(purchases):
    c = purchases.client
    with purchases.app.test_request_context("/"):
        session["user_id"] = "user-a"
        pantry.add_or_increment_pantry_item(
            dict(
                ingredient_name="Apples",
                source="receipt",
                source_receipt_id="receipt1",
                receipt_line_key="a",
                purchase_quantity=3,
                purchase_unit="each",
                purchase_price="2.50",
                quantity=3,
            ),
            merge_existing=False,
        )
        stock = pantry.load_pantry_inventory()
        stock["items"] = []
        pantry.save_pantry_inventory(stock)
    receipt = groups(c)[-1]
    (apple,) = receipt["lines"]
    assert apple["amount"] == "3" and apple["purchase_price"] == "2.50"
    (row,), apply = review(c, "pantry", apple)
    assert row["status"] == "imported"
    post(c, dict(apply, entries=[lot(row)]), 400)
    post(c, dict(apply, entries=[lot(row, confirm=True)]))
    assert groups(c)[-1] == receipt


@pytest.fixture
def receipt_history(purchases):
    with purchases.app.test_request_context("/"):
        session["user_id"] = "user-a"
        pantry.append_receipt_history(dict(receipt_id="same", store_name="Market", purchase_date="2026-12-20",
                                           status="added", pasted_text="Same day receipt", currency_code="USD",
                                           receipt_total="17.35"))
        pantry.append_receipt_history(dict(receipt_id="nov", store_name="Market", purchase_date="2026-11-30",
                                           status="added", pasted_text="November purchase"))
    return purchases


def test_purchase_page_and_receipt_links(receipt_history):
    c = receipt_history.client
    response = c.get("/purchase-history")
    assert response.status_code == 200 and response.cache_control.no_store
    assert b'id="purchaseHistoryPage"' in response.data
    trip, other = groups(c)[:2]
    receipt = next(group for group in groups(c) if group.get("text") == "Same day receipt")
    assert receipt["matches"] == [trip["group"]]
    request = dict(action="purchase_receipt_link", receipt=receipt["group"], purchase=trip["group"], link=True)
    post(c, dict(request, purchase=other["group"]), 409)
    assert c.post(API, json=request).status_code == 403
    assert post(c, request).json["linked_to"] == trip["group"]
    post(c, request, 409)
    assert groups(c)[0]["lines"] == trip["lines"]
    assert post(c, dict(request, link=False)).json["linked_to"] == ""
    assert next(g for g in groups(c) if g.get("text") == "Same day receipt") == receipt
    with c.session_transaction() as auth:
        auth.clear()
    assert c.get("/purchase-history").status_code in (302, 303)


def test_history_browser(receipt_history):
    purchases = receipt_history
    cookie = purchases.client.get_cookie(purchases.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "purchase_history.cjs"
    result = run_browser(
        purchases.app,
        f"require({json.dumps(str(script.resolve()))})",
        dict(cookie=dict(name=cookie.key, value=cookie.value)),
    )
    assert result["errors"] == []


def test_saved_target_and_stale_review(purchases):
    c = purchases.client
    egg, *_, coffee = groups(c)[0]["lines"]
    (row,), before = review(c, "cart", egg)
    assert not row["saved"]
    with purchases.app.test_request_context("/"):
        session["user_id"] = "user-a"
        stock = pantry.load_pantry_inventory()
        stock["restock_targets"] = {refill._stock_key(stock["items"][0]): "6"}
        pantry.save_pantry_inventory(stock)
    request = dict(uid=egg["uid"], amount="12", unit="each")
    post(c, dict(before, entries=[request]), 409)
    (row, unknown), apply = review(c, "cart", egg, coffee)
    assert row["saved"] and row["target"] == "6" and row["suggestion"] == "2"
    assert unknown["warning"] and not unknown["suggestion"]
    manual = dict(uid=coffee["uid"], amount="1/2", unit="lb")
    post(c, dict(apply, entries=[request, manual]), 400)
    post(c, dict(apply, token="tampered", entries=[request]), 409)
    assert len(c.get(API + "&view=cart").json["rows"]) == 1
    post(c, dict(apply, entries=[request, dict(manual, confirm=True)]))
    row = review(c, "cart", egg)[0][0]
    assert row["cart"] == "12" and row["status"] == "cart"


def test_pantry_validation_and_batch_details(purchases):
    c = purchases.client
    lines = groups(c)[0]["lines"][3:5]
    (broth, lemon), apply = review(c, "pantry", *lines)
    assert broth["status"] == lemon["status"] == "ready"
    frozen = lot(broth, status="frozen", status_date=broth["date"], location="freezer")
    for bad in (
        dict(expiration="1999-12-31"),
        dict(status="frozen", location="pantry"),
        dict(unit="??"),
        dict(amount="1/2"),
        dict(location="unknown-test-location"),
    ):
        post(c, dict(apply, entries=[frozen, lot(lemon, **bad)]), 400)
    post(c, dict(apply, entries=[frozen, lot(lemon)]))
    with purchases.app.test_request_context("/"):
        session["user_id"] = "user-a"
        broth, lemon = pantry.load_pantry_inventory()["items"][-2:]
        assert broth["barcode"] == "036000291452"
        assert broth["status"] == "frozen" and broth["frozen_date"] == frozen["date"]
        assert broth["store"] == "Market" and broth["history_origin"] == frozen["uid"]
        assert lemon["quantity"] == 4 and lemon["unit"] == "each"
