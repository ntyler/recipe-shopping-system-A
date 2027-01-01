"""Calendar-quarter comparisons, account preferences and local-time push delivery."""
from datetime import date, datetime, timedelta, timezone

import pytest
from flask import session

from PushShoppingList.services import grocery_budgets, pantry_service as pantry, quarterly_spending as quarterly
from PushShoppingList.services import spending_summaries as schedules, user_account_service as accounts
from test_notification_settings_sync import rules_app, signed_in


def row(month, amount, store="Market", code="USD", **items):
    return dict(month=month, amount=amount, store=store, storeKey=" ".join(store.lower().split()),
                currency=code, items=[dict(category=k, amount=v) for k, v in items.items()])


def budget(month, limit, code="USD"):
    return dict(month=month, overall=limit, currency=code, categories={"Produce": 200})


def test_completed_quarter_ranks_and_budget_frequency_across_new_year():
    rows = [
        row("2027-09", 120000), row("2027-10", 5000), row("2027-12", 20000),
        row("2028-01", 4000, "Local Market", Produce=3500, Bakery=500),
        row("2028-01", 1000, "Corner Shop", Unallocated=1000),
        row("2028-02", 8000, "ALDI", Dairy=4000, Produce=4000),
        row("2028-03", 5000, "local  market", Frozen=3500, Uncategorized=1500),
        row("2028-03", 2000, "Kroger", Frozen=1000, Bakery=1000),
        row("2028-04", 90000, "Current", Snacks=90000),
    ]
    plans = [budget("2027-12", 20000), budget("2028-01", 5000), budget("2028-02", 6500),
             budget("2028-03", 7500), budget("2028-04", 12000)]
    data = dict(rows=rows, missing=[dict(month="2028-04", currency="")])
    result = quarterly.summary(data, plans, date(2028, 6, 30))
    assert quarterly.summary(data, plans, date(2028, 4, 1)) == result
    assert "Q1 2028 · $200.00 spent" in result
    assert "$50.00 (20%) less than Q4 2027 ($250.00)" in result
    assert "Within budget 2 of 3 months (67%) · 1 over" in result
    assert "Top stores\n1. Local Market $90.00\n2. ALDI $80.00\n3. Kroger $20.00" in result
    assert "Top categories\n1. Produce $75.00\n2. Frozen $45.00\n3. Dairy $40.00" in result
    assert all(name not in result for name in ("Corner Shop", "Unallocated", "Uncategorized", "Bakery", "Current"))


def test_partial_spending_and_currencies_have_separate_budget_results():
    rows = [row("2026-06", 3000), dict(row("2026-07", 3000), partial=True), row("2026-08", 2100),
            row("2026-09", 4200, "Metro", "CAD", Dairy=4200)]
    plans = [budget("2026-07", 4000), budget("2026-08", 2000), budget("2026-09", None),
             budget("2026-09", 4200, "CAD")]
    data = dict(rows=rows, missing=[dict(month="2026-08", currency="USD")])
    message = quarterly.summary(data, plans, date(2026, 10, 1))
    assert "USD · Q3 2026 · $51.00 recorded" in message and "Comparison unavailable" in message
    assert "Within budget 0 of 1 month (0%)" in message and "1 budgeted month excluded" in message
    assert "CAD · Q3 2026 · CA$42.00 spent" in message and "Within budget 1 of 1 month (100%)" in message
    assert "No priced purchases recorded in Q2 2026" in message
    assert "Metro CA$42.00" in message and "Dairy CA$42.00" in message


@pytest.mark.parametrize("month,utc_hour,following", [
    (1, 16, "2028-04-01"), (4, 15, "2028-07-01"), (7, 15, "2028-10-01"), (10, 15, "2029-01-01"),
])
def test_quarter_boundaries_local_time_and_catchup(month, utc_hour, following):
    when = datetime(2028, month, 1, utc_hour, tzinfo=timezone.utc)
    options = dict(quarterly.DEFAULT, timezone="America/New_York")
    previous = when - timedelta(days=25)
    schedule = schedules.make_schedule(quarterly, options, {}, previous)
    assert schedule["starts_on"] == when.date().isoformat()
    assert schedules.make_schedule(quarterly, options, {}, when)["starts_on"] == following
    assert schedules.make_schedule(quarterly, options, {}, when - timedelta(minutes=1)) == schedule
    assert schedules.valid_record(quarterly, schedule)
    for key in ("starts_on", "last_sent"):
        for invalid in ("2028-03-01", "2028-04-02"):
            assert not schedules.valid_record(quarterly, {**schedule, key: invalid})
    user = dict(user_id="user-a", notifications_enabled=True, notification_topic="test",
                notification_preferences={"quarterly_spending": True}, quarterly_spending_schedule=schedule)
    assert schedules.due(quarterly, user, when - timedelta(seconds=1)) is None
    assert schedules.due(quarterly, user, when) == when.date()
    assert schedules.due(quarterly, user, when + timedelta(days=6)) == when.date()
    assert schedules.due(quarterly, user, when + timedelta(days=7)) is None
    assert schedules.due(quarterly, user, when.replace(month=month + 1)) is None
    schedule["last_sent"] = schedule["starts_on"]
    assert schedules.due(quarterly, user, when + timedelta(hours=1)) is None


def test_private_preview_and_schedule_validation(rules_app, monkeypatch):
    client = signed_in(rules_app)
    url = "/account/notifications?viewer_user_id=user-a"
    outgoing = []
    monkeypatch.setattr(accounts.requests, "post", lambda *a, **kw: outgoing.append(a))
    initial = client.get(url).json["user"]
    assert not initial["notification_preferences"]["quarterly_spending"]
    assert initial["quarterly_spending_schedule"] is None
    preview = client.get(url + "&quarterly_preview=America/New_York")
    assert preview.status_code == 200 and preview.cache_control.no_store
    assert preview.json["title"] == quarterly.TITLE and "No priced purchases recorded" in preview.json["message"]
    assert client.get(url + "&quarterly_preview=bad-zone").status_code == 400
    assert signed_in(rules_app, "user-b").get(url + "&quarterly_preview=UTC").status_code == 403
    assert client.get(url).json["user"] == initial
    for bad in ({"hour": 24}, {"timezone": "../UTC"}, {"last_sent": ""}, {"weekday": 6}):
        payload = {"quarterly_spending_schedule": dict(quarterly.DEFAULT, **bad)}
        assert client.post(url, json=payload).status_code == 400
    assert not outgoing


def test_push_uses_closed_quarter_and_retries_without_repeating(rules_app, monkeypatch):
    uid = "user-a"
    now = datetime(2032, 1, 1, 11, tzinfo=timezone.utc)
    connected = accounts.update_notification_settings(uid, enabled=True, preferences={"quarterly_spending": True})
    topic = connected["user"]["notification_topic"]
    with rules_app.test_request_context("/"):
        session["user_id"] = uid
        grocery_budgets.save(dict(month="2031-12", currency="USD", overall=9000, categories={}, alert_at=0), now.date())
        purchases = [("2031-09-30", "100"), ("2031-10-01", "30"), ("2031-12-31", "90"), ("2032-01-01", "70")]
        pantry.save_receipt_history({"receipts": [
            dict(receipt_id=f"r{i}", store_name="Test Market", purchase_date=day, currency_code="USD",
                 receipt_total=amount, status="added", added_count=1)
            for i, (day, amount) in enumerate(purchases)]})
        pantry.save_pantry_inventory({"items": [dict(
            id="lot", ingredient_name="Apples", store_section="PRODUCE", currency="USD", quantity=1,
            source="receipt", source_receipt_id="r2", purchase_price="90", purchase_quantity=1)]})
    sent = []

    def publish(url, **params):
        sent.append((url, params["headers"]["Title"], params["data"].decode()))
        if len(sent) == 1:
            raise TimeoutError
        return type("Response", (), {"raise_for_status": lambda self: None})()

    monkeypatch.setattr(accounts.requests, "post", publish)
    schedules.run_due(rules_app, now)
    assert not accounts.find_user_by_id(uid)["quarterly_spending_schedule"]["last_sent"]
    schedules.run_due(rules_app, now + timedelta(minutes=5))
    schedules.run_due(rules_app, now + timedelta(days=1))
    assert len(sent) == 2 and sent[0] == sent[1]
    url, title, body = sent[0]
    assert url == "https://ntfy.sh/" + topic and title == quarterly.TITLE
    assert "Q4 2031 · $120.00 spent" in body and "$20.00 (20%) more than Q3 2031" in body
    assert "Test Market $120.00" in body and "Produce $90.00" in body
    assert "Within budget 1 of 1 month (100%)" in body
    assert accounts.find_user_by_id(uid)["quarterly_spending_schedule"]["last_sent"] == "2032-01-01"
    accounts.update_notification_settings(uid, preferences={"quarterly_spending": False})
    schedules.run_due(rules_app, now.replace(month=4))
    assert len(sent) == 2
