"""Real isolated inventory, shopping projection and history integration."""
from datetime import date, timedelta
import json
import pytest
from flask import session

from test_pantry_workspace import inventory, rules_app, VIEW, run_pantry_browser
from test_shopping_purchases import (
    shop,
    kitchen,
    packages,
    studio,
    wheat_recipe,
    reviewed,
    recipe_client,
    post,
    CART,
    recipe_list,
)
from PushShoppingList.services import pantry_service as pantry

URL = "/pantry/selection"
HEAD = {"X-Viewer-User-Id": "user-a", "X-CSRF-Token": "test"}


def prepare(c):
    with c.session_transaction() as auth:
        auth.update(user_id="user-a", admin_csrf="test")
    return c.get(VIEW + "items").json


def call(c, data, status=200):
    resp = c.post(URL, json=data, headers=HEAD)
    assert resp.status_code == status, resp.data
    return resp


def review(c, ids, action, **options):
    data = dict(ids=ids, revision=prepare(c)["revision"], action=action, options=options, stage="review")
    resp = call(c, data)
    return dict(data, token=resp.json["token"], stage="apply")


def apply(c, data):
    resp = call(c, data)
    return json.loads(resp.headers["X-Edit-History"])[2]


def reverse(c, uid, direction):
    resp = c.post(
        "/api/edit-history?area=pantry", headers=HEAD, json=dict(record="", direction=direction, id=uid)
    )
    assert resp.status_code == 200, resp.data


def lots(c):
    return {r["id"]: r for r in c.get(VIEW + "items").json["items"]}


def test_quantity_history_stale_and_guard(inventory):
    c = inventory
    ids = ["lime", "milk"]
    data = review(c, ids, "quantity", mode="multiply", value="2")
    assert c.post(URL, json=data).status_code == 403
    assert c.post(URL, json=data, headers=dict(HEAD, **{"X-Viewer-User-Id": "other"})).status_code == 403
    call(c, dict(data, ids=["missing"]), 409)
    call(c, dict(data, ids=["lime", "lime"]), 400)
    call(c, dict(data, ids=["lime"]), 409)
    call(c, dict(data, stage="review", options=dict(mode="set", value="2 kg")), 400)
    call(c, dict(data, stage="review", options=dict(mode="decrease", value="2")), 400)
    token = apply(c, data)
    assert lots(c)["lime"]["quantity"] == 4
    call(c, data, 409)
    reverse(c, token, "undo")
    assert lots(c)["lime"]["quantity"] == 2
    reverse(c, token, "redo")
    assert lots(c)["milk"]["quantity"] == 2


def test_dates_and_status(inventory):
    c = inventory
    today = prepare(c)["today"]
    apply(c, review(c, ["lime", "oil"], "expiration", mode="set", value=today))
    apply(c, review(c, ["lime", "oil"], "expiration", mode="extend", value="4"))
    target = (date.fromisoformat(today) + timedelta(days=4)).isoformat()
    assert lots(c)["lime"]["expiration_date"] == target
    apply(c, review(c, ["lime", "oil"], "opened", value=today))
    apply(c, review(c, ["lime", "oil"], "frozen", value=today, location="freezer"))
    lime = lots(c)["lime"]
    assert lime["expiration_date"] == target and lime["status"] == "frozen"
    assert lime["storage_location"] == "freezer"
    apply(c, review(c, ["lime"], "expiration", mode="clear"))
    assert not lots(c)["lime"]["expiration_date"]


def suggest(c, ids):
    return call(c, dict(ids=ids, revision=prepare(c)["revision"], action="cart", stage="suggest")).json[
        "lines"
    ]


def test_restock_target_and_history(shop):
    c = shop.client
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        pantry.save_pantry_inventory(
            {
                "items": [
                    dict(id=str(i), ingredient_name="Eggs", unit="each", quantity=1, storage_location=loc)
                    for i, loc in enumerate(["fridge", "counter"])
                ]
            }
        )
    ids = ["0", "1"]
    (line,) = suggest(c, ids)
    assert line["have"] == "2" and not line["suggestion"]
    data = review(c, ids, "cart", values={line["id"]: dict(target="12", amount="4")})
    token = apply(c, data)
    call(c, data, 409)
    (line,) = suggest(c, ids)
    assert line["cart"] == "4" and line["suggestion"] == "6", line
    assert set(prepare(c)["low_stock"]) == set(ids)
    row = next(r for r in c.get(CART).json["rows"] if r["name"].lower() in ("egg", "eggs"))
    assert row["sources"][0]["label"] == "Pantry restocking"
    reverse(c, token, "undo")
    assert not prepare(c)["low_stock"]
    assert not any(r["name"].lower() in ("egg", "eggs") for r in c.get(CART).json["rows"])
    reverse(c, token, "redo")
    assert suggest(c, ids)[0]["suggestion"] == "6"
    apply(c, review(c, ids, "cart"))
    assert suggest(c, ids)[0]["suggestion"] == "0"
    assert sum(l["quantity"] for l in lots(c).values()) == 2


def test_recipe_and_restock(shop):
    c = shop.client
    recipe_list(shop)
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        pantry.save_pantry_inventory(
            {
                "items": [
                    dict(
                        id="v",
                        ingredient_name="red wine vinegar",
                        unit="tbsp",
                        quantity=2,
                        source_receipt_id="receipt-1",
                        purchase_price="1.80",
                    )
                ]
            }
        )
    (line,) = suggest(c, ["v"])
    assert line["free"] == "0 tbsp" and line["cart"] == "4 tbsp", line
    apply(c, review(c, ["v"], "cart", values={line["id"]: dict(target="6")}))
    (row,) = c.get(CART).json["rows"]
    assert row["primary"]["display"] == "12 tbsp" and len(row["sources"]) == 2
    assert c.get(CART).json["balances"][0]["buy"] == "10 tbsp"
    assert suggest(c, ["v"])[0]["suggestion"] == "0"
    apply(c, review(c, ["v"], "quantity", mode="increase", value="1 1/2 tsp"))
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        (lot,) = pantry.load_pantry_inventory()["items"]
        assert (
            lot["quantity"] == 2.5
            and lot["source_receipt_id"] == "receipt-1"
            and lot["purchase_price"] == "1.80"
        )


def test_manual_cart_stock_and_rollback(shop, monkeypatch):
    c = shop.client
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        pantry.save_pantry_inventory(
            {
                "items": [
                    dict(id="eggs", ingredient_name="Eggs", unit="each", quantity=2),
                    dict(
                        id="old",
                        ingredient_name="Eggs",
                        unit="each",
                        quantity=8,
                        expiration_date="2020-01-01",
                    ),
                ]
            }
        )
    ids = ["eggs"]
    (line,) = suggest(c, ids)
    assert line["have"] == "2"
    draft = review(c, ids, "cart", values={line["id"]: dict(target="12")})
    original = c.get(CART).json["rows"]
    with monkeypatch.context() as patch:

        def reject(*args, **kwargs):
            raise pantry.InventoryConflict("Newer stock")

        patch.setattr(pantry, "save_pantry_inventory", reject)
        call(c, draft, 409)
    assert c.get(CART).json["rows"] == original
    assert not prepare(c)["low_stock"]
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        pantry.save_pantry_inventory(
            {"items": [dict(id="eggs", ingredient_name="Eggs", unit="each", quantity=2)]}
        )
    (line,) = suggest(c, ids)
    draft = review(c, ids, "cart", values={line["id"]: dict(target="12")})
    post(c, c.get(CART).json, additions=[dict(name="Eggs", unit="each", amount="4")])
    call(c, draft, 409)
    (line,) = suggest(c, ids)
    assert line["free"] == "2" and line["cart"] == "2", line
    apply(c, review(c, ids, "cart", values={line["id"]: dict(target="12")}))
    (line,) = suggest(c, ids)
    assert line["cart"] == "10" and line["suggestion"] == "0", line
    apply(c, review(c, ids, "cart", values={line["id"]: dict(target="")}))
    assert not prepare(c)["low_stock"]


def test_individual_entries_and_mixed_results(inventory):
    c = inventory
    ids = ["lime", "milk"]
    values = {"lime": "4", "milk": "3"}
    draft = review(c, ids, "quantity", mode="individual", values=values)
    call(
        c,
        dict(draft, stage="review", options=dict(mode="individual", values={"lime": "8", "milk": "-1"})),
        400,
    )
    assert lots(c)["lime"]["quantity"] == 2
    token = apply(c, draft)
    assert lots(c)["milk"]["quantity"] == 3 and lots(c)["lime"]["quantity"] == 4
    reverse(c, token, "undo")
    assert lots(c)["lime"]["quantity"] == 2


def test_reservations_are_not_free_stock(shop):
    from test_shopping_editor import URL as recipe
    from PushShoppingList.services import meal_plan_service as meals

    c = shop.client
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        meals.save_meal_plan(
            dict(
                meals=[
                    dict(
                        id="later",
                        recipe_url=recipe,
                        recipe_name="Omelet",
                        date="2099-01-01",
                        meal_type="breakfast",
                        planned_servings=4,
                        ingredient_base_servings=4,
                        ingredients=[dict(ingredient="eggs", quantity="4", unit="each")],
                    )
                ]
            )
        )
        pantry.save_pantry_inventory(
            {"items": [dict(id="eggs", ingredient_name="Eggs", unit="each", quantity=6)]}
        )
    (line,) = suggest(c, ["eggs"])
    assert line["free"] == "2" and line["have"] == "6", line
    apply(c, review(c, ["eggs"], "cart", values={line["id"]: dict(target="12")}))
    (line,) = suggest(c, ["eggs"])
    assert line["cart"] == "10" and line["suggestion"] == "0", line
    assert lots(c)["eggs"]["quantity"] == 6


def test_batch_browser(rules_app, inventory):
    run_pantry_browser(rules_app, inventory, "batch")
