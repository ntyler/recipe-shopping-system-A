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


def test_purchase_budgets_browser(shop, monkeypatch):
    import datetime
    from PushShoppingList.routes import main_routes
    monkeypatch.setattr(main_routes, "request_local_calendar_date", lambda: datetime.date(2026, 6, 30))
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


def test_grocery_alerts_follow_live_spending(shop):
    """One current alert per limit. Reading a warning must not hide an overage."""
    c = shop.client
    c.set_cookie("ai_pantry_local_date", "2026-06-30")
    with c.session_transaction() as auth:
        auth.update(user_id="user-a", admin_csrf="test")
    request = dict(action="purchase_budget", month="2026-06", currency="USD", overall=1000,
                   categories={"Produce": 500, "Beverages": 0})
    for invalid in (True, -1, 95, "80", None):
        post(c, dict(request, alert_at=invalid), 400)
    saved, = post(c, request).json["budgets"]["plans"]
    assert saved["alert_at"] == 80
    request["budget_version"] = saved["version"]
    post(c, dict(request, month="2026-05", budget_version=None, overall=1))

    def receipts(total, apples):
        records, items = [], []
        for rid, day, currency, cost, paid in (
            ("june", "2026-06-12", "USD", total, apples),
            ("other", "2026-06-13", "CAD", "100", "100"),
            ("may", "2026-05-10", "USD", "100", "100"),
        ):
            records.append(dict(receipt_id=rid, store_name="Market", purchase_date=day, currency_code=currency,
                                receipt_total=cost, status="added", added_count=1))
            items.append(dict(id=rid, ingredient_name="Apples", quantity=1, store_section="PRODUCE", currency=currency,
                              source="receipt", source_receipt_id=rid, purchase_price=paid, purchase_quantity=1))
        with shop.app.test_request_context("/"):
            session["user_id"] = "user-a"
            pantry.save_receipt_history({"receipts": records})
            pantry.save_pantry_inventory({"items": items})

    def alerts():
        response = c.get("/api/notifications?limit=20&topic=budget_alerts")
        assert response.status_code == 200, response.data
        events = response.json["items"]
        assert len(events) == len({e["budget"] for e in events})
        return {e["budget"]: e for e in events}

    receipts("7.99", "3.99")
    assert not alerts()
    receipts("8.00", "4.00")
    first = alerts()
    assert set(first) == {"All groceries", "Produce"}
    assert all(e["unread"] and e["level"] == "near" for e in first.values())
    assert "$2.00 left" in first["All groceries"]["subject"] and "$1.00 left" in first["Produce"]["subject"]
    assert c.post("/api/notifications", json={"ids": [e["id"] for e in first.values()]}, headers=HEAD).status_code == 200
    receipts("8.70", "4.95")
    assert all(not e["unread"] for e in alerts().values())
    receipts("10.00", "5.25")
    current = alerts()
    assert current["All groceries"]["level"] == "reached" and current["Produce"]["level"] == "over"
    assert all(e["unread"] and e["id"] != first[k]["id"] for k, e in current.items())
    receipts("10.01", "5.25")
    assert "$0.01 over" in alerts()["All groceries"]["subject"]

    def mute(enabled):
        result = c.post("/api/notifications/preferences", json={"preferences": {"budget_alerts": enabled}}, headers=HEAD)
        assert result.status_code == 200

    mute(False)
    assert not alerts()
    mute(True)
    assert len(alerts()) == 2
    c.set_cookie("ai_pantry_local_date", "2026-07-01")
    assert not alerts()
    c.set_cookie("ai_pantry_local_date", "2026-06-30")
    receipts("8.00", "4.50")
    for threshold, names in [(90, {"Produce"}), (100, set()), (0, set())]:
        after = post(c, dict(request, alert_at=threshold)).json["budgets"]["plans"]
        request["budget_version"] = next(p["version"] for p in after if p["month"] == "2026-06")
        assert set(alerts()) == names
    receipts("13.00", "6.00")
    assert not alerts()
    post(c, dict(request, alert_at=80, overall=0, categories={}))
    assert alerts()["All groceries"]["level"] == "over"
    with c.session_transaction() as auth:
        auth.update(user_id="user-b")
    assert not alerts()
