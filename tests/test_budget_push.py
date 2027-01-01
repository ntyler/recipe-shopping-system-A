"""Budget push is a server-side consequence of saved spending, even without a bell poll."""
from concurrent.futures import ThreadPoolExecutor

import pytest
from flask import session

from test_grocery_budgets import (
    shop, packages, kitchen, studio, wheat_recipe, reviewed, recipe_client, rules_app,
)
from test_purchase_history_selection import HEAD, post
from PushShoppingList.services import budget_push, pantry_service as pantry, user_account_service as accounts


@pytest.fixture
def phone(shop, monkeypatch):
    c = shop.client
    with c.session_transaction() as auth:
        auth.update(user_id="user-a", admin_csrf="test")
    c.set_cookie("ai_pantry_local_date", "2026-06-30")
    queued, messages = [], []

    def enqueue(fn, *args):
        queued.append((fn, args))

    def publish(url, **params):
        messages.append((url, params["headers"], params["data"].decode()))
        return type("Response", (), {"raise_for_status": lambda self: None})()

    monkeypatch.setattr(accounts.requests, "post", publish)
    monkeypatch.setattr(budget_push._POOL, "submit", enqueue)
    settings = accounts.update_notification_settings("user-a", enabled=True)
    assert not settings["user"]["notification_preferences"]["budget_alerts"]

    def save(total, price, day="2026-06-18", user="user-a"):
        with shop.app.test_request_context("/", headers={"Cookie": "ai_pantry_local_date=2026-06-30"}):
            session["user_id"] = user
            pantry.save_receipt_history({"receipts": [dict(
                receipt_id="one", store_name="Test Market", purchase_date=day, currency_code="USD",
                receipt_total=total, status="added", added_count=1)]})
            pantry.save_pantry_inventory({"items": [dict(
                id="item", ingredient_name="Apples", store_section="PRODUCE", currency="USD", quantity=1,
                source="receipt", source_receipt_id="one", purchase_price=price, purchase_quantity=1)]})

    def opt_in(enabled=True):
        assert c.post("/account/notifications?viewer_user_id=user-a",
                      json={"preferences": {"budget_alerts": enabled}}).status_code == 200

    def run():
        assert len(queued) == 1
        fn, args = queued.pop()
        fn(*args)

    budget = dict(action="purchase_budget", month="2026-06", currency="USD", overall=1000, categories={"Produce": 500})
    return c, budget, save, opt_in, run, queued, messages, settings["user"]["notification_topic"]


def test_push_follows_spending_without_browser(phone):
    c, budget, save, opt_in, run, queued, messages, topic = phone
    plan, = post(c, budget).json["budgets"]["plans"]
    save("8.00", "4.00")
    assert not queued and not messages
    opt_in()
    save("7.99", "3.99")
    run()
    assert not messages
    save("8.00", "4.00")
    run()
    url, headers, text = messages[0]
    assert url == "https://ntfy.sh/" + topic
    assert "Budget alert" in headers["Title"]
    assert "Groceries near" in text and "1 category near" in text
    assert not any(s in text for s in ["$", "Produce", "Apples", "user-a", "Test Market", topic])
    save("9.50", "4.95")
    run()
    assert len(messages) == 1
    save("10.00", "5.01")
    run()
    assert "Groceries at the limit" in messages[-1][2] and "1 category over" in messages[-1][2]
    save("10.01", "5.21")
    run()
    assert len(messages) == 3 and "Groceries over" in messages[-1][2] and "category" not in messages[-1][2]
    save("8.01", "4.15")
    run()
    save("10.01", "5.21")
    run()
    post(c, dict(budget, budget_version=plan["version"]))
    run()
    c.get("/api/notifications")
    assert len(messages) == 3 and not queued


def test_budget_push_honors_mutes_and_workspace(phone):
    c, budget, save, opt_in, run, queued, messages, _ = phone
    opt_in()
    plan, = post(c, budget).json["budgets"]["plans"]
    run()
    save("12.00", "6.00", user="user-b")
    assert not queued
    save("12.00", "6.00", day="2026-05-18")
    run()
    save("12.00", "6.00")
    opt_in(False)
    run()
    opt_in()
    save("12.00", "6.00")
    accounts.update_notification_settings("user-a", enabled=False)
    run()
    accounts.update_notification_settings("user-a", enabled=True)
    assert c.post("/api/notifications/preferences", json={"preferences":{"budget_alerts": False}},
                  headers=HEAD).status_code == 200
    save("12.00", "6.00")
    run()
    assert not messages
    assert c.post("/api/notifications/preferences", json={"preferences":{"budget_alerts": True}},
                  headers=HEAD).status_code == 200
    post(c, dict(budget, month="2026-07", alert_at=0))
    assert not queued
    plan, _ = post(c, dict(budget, budget_version=plan["version"], alert_at=0)).json["budgets"]["plans"]
    run()
    assert not messages
    post(c, dict(budget, budget_version=plan["version"], alert_at=80))
    run()
    assert len(messages) == 1


def test_budget_push_retries_once_and_serializes_workers(phone, monkeypatch):
    c, budget, save, opt_in, run, queued, messages, _ = phone
    opt_in()
    post(c, budget)
    run()
    save("9.00", "3.10")
    retries = []
    publish = accounts.requests.post

    class Retry:
        def __init__(self, delay, callback, args):
            self.fire = lambda: callback(*args)
            assert delay > 0

        def start(self):
            retries.append(self.fire)

    def failed(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(budget_push, "Timer", Retry)
    monkeypatch.setattr(accounts.requests, "post", failed)
    run()
    assert not messages and len(retries) == 1
    monkeypatch.setattr(accounts.requests, "post", publish)
    retries.pop()()
    fn, args = queued.pop()
    with ThreadPoolExecutor(max_workers=2) as pool:
        for task in [pool.submit(fn, *args) for _ in range(2)]:
            task.result(timeout=15)
    assert len(messages) == 1 and not retries


def test_receipt_commit_dispatches_after_close(phone, monkeypatch):
    """No inbox, background browser, or refresh is needed to send a phone alert."""
    from test_pantry_receipts import UPLOAD, COMMIT, HEADERS, TEXT

    c, budget, _, opt_in, _, queued, messages, _ = phone
    post(c, budget)
    saved = c.post(UPLOAD, headers=HEADERS, data={"receipt_text": TEXT}).get_json()
    assert saved["ok"] and not queued
    opt_in()
    with ThreadPoolExecutor(max_workers=1) as pool:
        monkeypatch.setattr(budget_push, "_POOL", pool)
        result = c.post(COMMIT, headers=HEADERS, data={
            "receipt_id": saved["receipt_id"], "action": "all", "store_name": "ALDI",
            "purchase_date": "2026-06-28", "receipt_total": "9.25", "currency_code": "USD",
        })
        assert result.get_json()["ok"]
    assert len(messages) == 1 and "Groceries near" in messages[0][2]
