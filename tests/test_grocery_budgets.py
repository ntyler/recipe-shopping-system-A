"""Account-scoped grocery budgets use the same integer hundredths as recorded spending."""
import json
from pathlib import Path

from flask import session

from test_shopping_workspace import (
    API, shop, packages, kitchen, studio, wheat_recipe, reviewed, recipe_client, rules_app, run_browser,
)
from test_purchase_history_selection import HEAD, post
from PushShoppingList.services import pantry_service as pantry


def test_monthly_budget_storage(shop):
    c = shop.client
    with c.session_transaction() as auth:
        auth.update(user_id="user-a", admin_csrf="test")
    request = dict(action="purchase_budget", month="2026-07", currency="USD", overall=35000,
                   categories={"Produce": 6400, "Beverages": 0})
    before = c.get(API + "&view=history").json
    assert before["budgets"]["plans"] == []
    assert c.post(API, json=request).status_code == 403
    assert c.post(API.replace("user-a", "user-b"), headers=HEAD, json=request).status_code == 403
    for invalid in (
        dict(month="2026-13"), dict(currency="BAD"), dict(overall=True), dict(overall=-1), dict(overall=1.2),
        dict(categories={"Produce": -1}), dict(categories={"Produce": "10"}), dict(categories=[]),
        dict(categories={"Fake": 100}), dict(currency="JPY", overall=199),
    ):
        post(c, dict(request, **invalid), 400)
    saved, = post(c, request).json["budgets"]["plans"]
    assert saved["categories"] == request["categories"] and saved["overall"] == 35000
    post(c, dict(request, month="2026-08", overall=None))
    post(c, dict(request, currency="CAD", overall=0))
    post(c, dict(request, currency="", overall=2000))
    post(c, dict(request, overall=200), 409)
    updated = dict(request, budget_version=saved["version"], categories={}, overall=1000)
    plans = post(c, updated).json["budgets"]["plans"]
    assert len(plans) == 4
    changed = next(p for p in plans if p["currency"] == "USD" and p["month"] == "2026-07")
    assert changed["overall"] == 1000 and not changed["categories"]
    post(c, updated, 409)
    post(c, dict(updated, budget_version=changed["version"], overall=None))
    after = c.get(API + "&view=history").json
    assert len(after["budgets"]["plans"]) == 3
    assert before["history"] == after["history"]
    with c.session_transaction() as auth:
        auth.update(user_id="user-b")
    assert c.get(API + "&view=history").status_code == 403
    assert c.get(API.replace("user-a", "user-b") + "&view=history").json["budgets"]["plans"] == []


def test_purchase_budgets_browser(shop):
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        entries = [
            ("2026-06-18", "Meijer", "Milk", "DAIRY & EGGS", "6.50", "USD"),
            ("2026-06-12", "Kroger", "Apples", "PRODUCE", "4.05", "USD"),
            ("2026-06-05", "Kroger", "Milk", "DAIRY & EGGS", "12.00", "CAD"),
        ]
        records, items = [], []
        for i, (date, store, name, section, price, currency) in enumerate(entries):
            rid = f"budget{i}"
            records.append(dict(receipt_id=rid, store_name=store, purchase_date=date, currency_code=currency,
                                receipt_total=price, status="added", added_count=1))
            items.append(dict(id=f"item{i}", store=store, ingredient_name=name, store_section=section, quantity=1,
                              source="receipt", source_receipt_id=rid, purchase_quantity=1, purchase_price=price,
                              currency=currency))
        pantry.save_receipt_history({"receipts": records})
        pantry.save_pantry_inventory({"items": items})
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "purchase_budgets.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value)))
    assert result == {"errors": []}
