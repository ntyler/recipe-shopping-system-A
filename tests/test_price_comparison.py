"""Real shopping projections with local fixtures only."""
import json
from datetime import datetime, timezone, timedelta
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
    products,
    pantry,
)
from test_purchase_history_selection import post, history
from PushShoppingList.services import price_comparison as pc


@pytest.fixture
def prices(shop, monkeypatch):
    c = shop.client
    with c.session_transaction() as auth:
        auth.update(user_id="user-a", admin_csrf="test")
    labels = ["Market", "Grocer", "Corner Shop", "Harvest", "Co-op", "Orchard"]
    stores = {label.lower(): dict(label=label) for label in labels}
    monkeypatch.setattr(
        pc.shop, "load_store_settings", lambda **kw: dict(stores=stores, enabled_stores=list(stores))
    )
    monkeypatch.setattr(pc.food, "load_food_rules", lambda **kw: {})
    names = [
        "Rice",
        "Pasta",
        "Sugar",
        "Flour",
        "Oats",
        "Salt",
        "Butter",
        "Cumin",
        "Walnuts",
        "Peanuts",
        "Cornmeal",
        "Cocoa",
    ]
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        items = {}
        for i, name in enumerate(names):
            offers = []
            for j, (store, cost, size) in enumerate(
                [("market", 3.50, "1 lb"), ("grocer", 5.50, "32 oz"), ("orchard", 2, "8 oz")]
            ):
                if i > 7 or i == 6 and j == 1:
                    continue
                age = 9 if i == 4 and j == 0 else j
                offers.append(
                    dict(
                        id=name + store,
                        product_name=name,
                        brand="Valley",
                        package_size=size,
                        store_key=store,
                        store_name=store.title(),
                        currency="USD",
                        price=f"{cost+i*0.1:.2f}",
                        store_address="Main Street",
                        available=i != 5,
                        updated_at=(datetime.now(timezone.utc) - timedelta(days=age)).isoformat(),
                    )
                )
            if offers:
                items[name.lower()] = dict(
                    selected_product=offers[0], candidates=offers, manual_override=i == 3
                )
        products.save_product_choices(dict(items=items))
        pantry.save_pantry_inventory(
            dict(
                items=[
                    dict(id="p", ingredient_name="Pasta", quantity=1, unit="lb"),
                    dict(id="s", ingredient_name="Sugar", quantity=2, unit="lb"),
                ]
            )
        )
    rev = c.get(API + "&view=cart").json["revision"]
    post(
        c,
        dict(
            action="edit",
            list="current",
            revision=rev,
            additions=[dict(name=n, amount="20", unit="oz") for n in names],
        ),
    )
    return shop


def index(client):
    return post(client, dict(action="price_index")).json


def test_compare(prices):
    c = prices.client
    data = index(c)
    assert len(data["stores"]) == 6 and len(data["items"]) > 8
    rows = {r["name"]: r for r in data["items"]}
    rice = rows["Rice"]
    offer = rice["offers"][0]
    assert (
        offer["store"] == "grocer"
        and offer["total"] == 550
        and not offer["disabled"]
        and not offer["warnings"]
    ), rice
    assert rows["Pasta"]["offers"][0]["store"] == "orchard", rows["Pasta"]
    assert rows["Sugar"]["covered"]
    assert rows["Oats"]["offers"][-1]["disabled"] == "Outdated price"
    assert all(o["disabled"] for o in rows["Salt"]["offers"])
    assert not rows["Cocoa"]["offers"]
    entries = [dict(key=rows[k]["key"], offer=rows[k]["offers"][0]["id"], count=1) for k in ("Rice", "Pasta")]
    body = dict(action="price_review", list=data["active"], entries=entries, version=data["version"])
    post(c, dict(body, entries=entries * 2), 400)
    review = post(c, body).json
    assert review["total"] == 760
    apply = dict(body, action="price_apply", token=review["token"])
    post(c, dict(apply, entries=entries[:1]), 409)
    response = post(c, apply)
    cart = c.get(API + "&view=cart").json
    picked = [p for p in cart["balances"] if "pick" in p]
    assert sum(p["pick"]["total"] for p in picked) == 760
    assert len(cart["rows"]) == 13
    post(c, apply, 409)
    for direction in ("undo", "redo"):
        history(c, response, direction)
        r = next(x for x in index(c)["items"] if x["name"] == "Rice")
        assert (r["current"] == offer["id"]) == (direction == "redo"), r


def test_confirm(prices):
    c = prices.client
    data = index(c)
    row = next(r for r in data["items"] if r["name"] == "Flour")
    entry = dict(key=row["key"], offer=row["offers"][0]["id"], count=1)
    body = dict(action="price_review", list=data["active"], entries=[entry], version=data["version"])
    post(c, body, 400)
    entry["confirm"] = True
    review = post(c, body).json
    with prices.app.test_request_context("/"):
        session["user_id"] = "user-a"
        products.save_product_choices({"items": {}})
    post(c, dict(body, action="price_apply", token=review["token"]), 409)


def test_browser(prices):
    cookie = prices.client.get_cookie(prices.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "price_comparison.cjs"
    result = run_browser(
        prices.app,
        f"require({json.dumps(str(script.resolve()))})",
        dict(cookie=dict(name=cookie.key, value=cookie.value)),
    )
    assert result["errors"] == []


def test_refresh_prices(prices, monkeypatch):
    c = prices.client
    data = index(c)
    row = next(r for r in data["items"] if r["name"] == "Flour")
    body = dict(action="price_refresh", list=data["active"], version=data["version"], keys=[row["key"]])
    calls = []

    def lookup(items, *, comparison_only):
        assert comparison_only
        calls.append(items)
        entry = products.load_product_choices()["items"]["flour"]
        offer = dict(entry["candidates"][1], price="1.59")
        return dict(results=[dict(item_key="flour", candidates=[offer])])

    monkeypatch.setattr(products, "grab_best_products", lookup)
    post(c, body, 400)
    assert not calls
    post(c, dict(body, confirm=True))
    latest = next(r for r in index(c)["items"] if r["key"] == row["key"])
    assert latest["current"] == row["current"] and latest["manual"]
    assert latest["offers"][0]["cents"] == 159
    assert calls == [["Flour"]]


def test_safe_quantities():
    assert pc.capacity("2 x 16 oz", "2", "Rice") == pc.capacity("32 oz", "", "Rice")
    assert pc.capacity("2 x 16 oz", "3", "Rice") is None
    assert pc.capacity("12 ct", "", "Eggs") == (12, "each")
    now = datetime.now(timezone.utc)
    sale = dict(sale_price="3.00", sale_end=(now + timedelta(days=1)).isoformat())
    assert pc._price(dict(cents=500), sale, now) == (300, True)
    assert pc._price(dict(cents=500), dict(sale, coupon_required=True), now) == (500, False)
    assert pc._price(dict(cents=500), sale, now + timedelta(days=1)) == (500, False)


def test_saved_list(prices):
    c = prices.client
    rev = c.get(API + "&view=cart").json["revision"]
    post(c, dict(action="preferences", list="second", revision=rev))
    rev = c.get(API + "&view=cart").json["revision"]
    post(
        c,
        dict(
            action="edit", list="second", revision=rev, additions=[dict(name="Rice", amount="20", unit="oz")]
        ),
    )
    data = index(c)
    assert data["active"] == "second"
    row = data["items"][0]
    entry = dict(key=row["key"], offer=row["offers"][0]["id"], count=1)
    body = dict(action="price_review", list=data["active"], entries=[entry], version=data["version"])
    post(c, dict(body, list="current"), 409)
    post(c, dict(body, entries=[dict(entry, count=0)]), 400)
    post(c, dict(body, entries=[dict(entry, offer="foreign")]), 400)
    post(c, dict(body, action="price_apply", token=post(c, body).json["token"]))
    assert c.get(API + "&view=cart").json["balances"][0]["pick"]["total"] == 550


def test_changed_price_and_checkout(prices):
    from PushShoppingList.services import pantry_transactions

    c = prices.client
    data = index(c)
    row = next(r for r in data["items"] if r["name"] == "Rice")
    entry = dict(key=row["key"], offer=row["offers"][0]["id"], count=2)
    body = dict(action="price_review", list=data["active"], entries=[entry], version=data["version"])
    assert c.post(API, json=body).status_code == 403
    post(c, dict(body, action="price_apply", token=post(c, body).json["token"]))
    with prices.app.test_request_context("/"):
        session["user_id"] = "user-a"
        review = pantry_transactions.review(
            {"list": "current", "selected": [row["key"]]}, pantry.load_pantry_inventory()
        )
        line = review["lines"][0]
        assert line["store"] == "grocer" and line["packages"] == 2 and line["per_package"] == "32"
        choices = products.load_product_choices()
        choices["items"]["rice"]["candidates"][1]["price"] = "8.00"
        products.save_product_choices(choices)
    assert not any(r.get("pick") for r in c.get(API + "&view=cart").json["balances"])


def test_conflicts_and_units(prices, monkeypatch):
    c = prices.client
    with prices.app.test_request_context("/"):
        session["user_id"] = "user-a"
        choices = products.load_product_choices()
        choices["items"]["rice"]["candidates"][1]["package_size"] = "32 fl oz"
        products.save_product_choices(choices)
    monkeypatch.setattr(
        pc.food, "annotate_product_food_rules", lambda raw, rules: dict(food_rule_status=dict(ok=False))
    )
    row = next(r for r in index(c)["items"] if r["name"] == "Rice")
    assert {v["disabled"] for v in row["offers"]} == {"Food rule conflict", "Check unit"}
