"""Closed-month totals, account-local delivery and independent push preferences."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from flask import session

from PushShoppingList.services import grocery_budgets, monthly_spending as monthly, pantry_service as pantry
from PushShoppingList.services import spending_summaries as schedules, user_account_service as accounts
from test_notification_settings_sync import rules_app, signed_in


def row(month, total, code="USD", **items):
    return dict(month=month, amount=total, currency=code,
                items=[dict(category=k, amount=v) for k, v in items.items()])


def recap(rows, limit=50000, missing=()):
    plans = [dict(month="2026-12", currency="USD", overall=limit, categories={"Produce": 13000}),
             dict(month="2027-01", currency="USD", overall=100)]
    return monthly.summary(dict(rows=rows, missing=missing), plans, date(2027, 1, 3))


def test_calendar_comparison_and_ranked_categories():
    message = recap([
        row("2026-10", 70000), row("2026-11", 50000),
        row("2026-12", 25000, Produce=8000, Bakery=3000, Dairy=7500, Frozen=6500),
        row("2026-12", 15000, Produce=6000, Unallocated=10000, Adjustments=-1000),
        row("2027-01", 123456, Produce=123456),
    ])
    assert "December 2026 · $400.00 spent" in message
    assert "$100.00 (20%) less than November ($500.00)" in message
    assert "$100.00 under your $500.00 budget" in message
    assert "1. Produce $140.00\n2. Dairy $75.00\n3. Frozen $65.00" in message
    assert "Category limits · Produce $10.00 over" in message
    assert all(word not in message for word in ("Unallocated", "Adjustments", "Bakery", "January"))
    assert monthly.periods(date(2028, 3, 1)) == (date(2028, 2, 29), date(2028, 1, 31))


def test_exact_limits_zero_baseline_and_currency_isolation():
    usd = row("2026-12", 4500)
    assert "Exactly on budget" in recap([usd], 4500)
    assert "No priced purchases recorded in November" in recap([usd])
    assert "$45.00 more than November ($0.00)" in recap([row("2026-11", 0), usd])
    assert "Same as November" in recap([row("2026-11", 4500), usd])
    assert "$45.00 over your $0.00 budget" in recap([usd], 0)
    assert "No overall grocery budget" in recap([usd], None)
    assert "Within all category limits" in recap([row("2026-12", 1000, Produce=1000)], None)
    assert "cannot be fully checked" in recap([row("2026-12", 1000, Unallocated=1000)], None)
    text = recap([row("2026-11", 4000), usd, row("2026-12", 999, "CAD", Bakery=999)])
    assert "$5.00 (12.5%) more than November ($40.00)" in text
    assert "CA$9.99 spent" in text and "Bakery CA$9.99" in text
    assert "No category breakdown available" in text


def test_incomplete_receipts_do_not_claim_savings():
    rows = [row("2026-11", 6500), dict(row("2026-12", 4900), partial=True)]
    text = recap(rows)
    assert "Some prices are missing" in text
    assert "Budget status uncertain" in text and "Comparison unavailable" in text
    assert "under your" not in text and "%" not in text
    assert "At least $1.00 over" in recap(rows, 4800)
    rows[1]["partial"] = False
    text = recap(rows, missing=[dict(month="2026-11", currency="")])
    assert "Comparison unavailable" in text and "$451.00 under" in text


def test_first_day_local_time_and_catch_up_window():
    first = datetime(2027, 1, 1, 14, tzinfo=timezone.utc)
    options = dict(monthly.DEFAULT, timezone="America/New_York")
    schedule = schedules.make_schedule(monthly, options, {}, first - timedelta(minutes=1))
    assert schedule["starts_on"] == "2027-01-01"
    assert schedules.make_schedule(monthly, options, {}, first)["starts_on"] == "2027-02-01"
    user = dict(user_id="user-a", notifications_enabled=True, notification_topic="test-topic",
                notification_preferences={"monthly_spending": True}, monthly_spending_schedule=schedule)
    assert schedules.due(monthly, user, first - timedelta(seconds=1)) is None
    assert schedules.due(monthly, user, first) == date(2027, 1, 1)
    assert schedules.due(monthly, user, first + timedelta(days=6)) == date(2027, 1, 1)
    assert schedules.due(monthly, user, first + timedelta(days=7)) is None
    schedule["last_sent"] = "2027-01-01"
    assert schedules.due(monthly, user, first + timedelta(hours=9)) is None


def test_preview_is_private_and_preferences_are_independent(rules_app, monkeypatch):
    client = signed_in(rules_app)
    url = "/account/notifications?viewer_user_id=user-a"
    outgoing = []
    monkeypatch.setattr(accounts.requests, "post", lambda *a, **kw: outgoing.append(a))
    assert client.get(url).json["user"]["notification_preferences"]["monthly_spending"] is False
    preview = client.get(url + "&monthly_preview=UTC")
    assert preview.status_code == 200 and preview.cache_control.no_store
    assert "No priced purchases recorded" in preview.json["message"] and not outgoing
    assert signed_in(rules_app, "user-b").get(url + "&monthly_preview=UTC").status_code == 403
    for bad in ({"hour": 24}, {"hour": False}, {"timezone": "../UTC"}, {"last_sent": ""}, {"weekday": 6}):
        assert client.post(url, json={"monthly_spending_schedule": dict(monthly.DEFAULT, **bad)}).status_code == 400
    settings = {"preferences": {"monthly_spending": True}, "enabled": True,
                "monthly_spending_schedule": dict(monthly.DEFAULT, timezone="America/Denver")}
    assert client.post(url, json=settings).status_code == 200
    schedule = client.get(url).json["user"]["monthly_spending_schedule"]
    assert schedules.valid_record(monthly, schedule)
    assert client.post(url, json={"preferences":{"weekly_spending":True}}).status_code == 200
    assert client.get(url).json["user"]["monthly_spending_schedule"] == schedule
    assert not outgoing


def test_monthly_delivery_uses_closed_month_and_retries_once(rules_app, monkeypatch):
    uid = "user-a"
    now = datetime(2032, 3, 1, 9, tzinfo=timezone.utc)
    connected = accounts.update_notification_settings(uid, enabled=True, preferences={"monthly_spending": True})
    topic = connected["user"]["notification_topic"]
    with rules_app.test_request_context("/"):
        session["user_id"] = uid
        grocery_budgets.save(dict(month="2032-02", currency="USD", overall=10000, categories={}, alert_at=0), now.date())
        pantry.save_receipt_history({"receipts": [
            dict(receipt_id=f"r{i}", store_name="Test Market", purchase_date=day, currency_code="USD",
                 receipt_total=amount, status="added", added_count=1)
            for i, (day, amount) in enumerate([("2032-01-06", "110"), ("2032-02-29", "99"), ("2032-03-01", "50")])]})
        pantry.save_pantry_inventory({"items": [dict(
            id="lot", ingredient_name="Apples", store_section="PRODUCE", currency="USD", quantity=1,
            source="receipt", source_receipt_id="r1", purchase_price="99", purchase_quantity=1)]})
    sent = []

    def publish(url, **params):
        sent.append((url, params["headers"]["Title"], params["data"].decode()))
        if len(sent) == 1:
            raise TimeoutError
        return type("Response", (), {"raise_for_status": lambda self: None})()

    monkeypatch.setattr(accounts.requests, "post", publish)
    schedules.run_due(rules_app, now)
    assert not accounts.find_user_by_id(uid)["monthly_spending_schedule"]["last_sent"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        for job in [pool.submit(schedules.run_due, rules_app, now + timedelta(days=2)) for _ in range(2)]:
            job.result(timeout=20)
    assert len(sent) == 2 and sent[0] == sent[1]
    url, title, body = sent[0]
    assert url == "https://ntfy.sh/" + topic and title == monthly.TITLE
    assert "February 2032 · $99.00 spent" in body and "$11.00 (10%) less than January" in body
    assert "Produce $99.00" in body and "$1.00 under" in body
    assert "Test Market" not in body and "Apples" not in body
    assert accounts.find_user_by_id(uid)["monthly_spending_schedule"]["last_sent"] == "2032-03-01"
    accounts.update_notification_settings(uid, preferences={"monthly_spending": False})
    schedules.run_due(rules_app, now.replace(month=4))
    assert len(sent) == 2


def test_both_summaries_due_together_and_account_round_trip(monkeypatch, tmp_path):
    from test_account_runtime_storage_service import account_record, migrate_accounts, runtime
    from PushShoppingList.services import weekly_spending

    profile = account_record()
    migrate_accounts(monkeypatch, tmp_path, [profile])
    monkeypatch.setenv(runtime.ACCOUNT_BACKEND_ENV, "db_only")
    uid = profile["user_id"]
    first = datetime(2032, 3, 1, 9, tzinfo=timezone.utc)
    defaults = dict(weekly_spending.DEFAULT, weekday=first.weekday(), hour=9)
    result = accounts.update_notification_settings(
        uid, enabled=True, preferences={"monthly_spending": True, "weekly_spending": True},
        weekly_schedule=defaults, monthly_schedule=monthly.DEFAULT)
    assert result["ok"]
    stored = accounts.find_user_by_id(uid)
    assert schedules.due(monthly, stored, first) == first.date()
    assert schedules.due(weekly_spending, stored, first) == first.date()
    accounts.record_notification_sent(uid, summary_sent=("monthly_spending", first.date().isoformat()))
    stored = accounts.find_user_by_id(uid)
    assert schedules.due(monthly, stored, first) is None
    assert schedules.due(weekly_spending, stored, first) == first.date()
    assert stored["monthly_spending_schedule"]["last_sent"] == "2032-03-01"


def test_edited_schedule_cancels_pending_monthly_delivery(rules_app, monkeypatch):
    uid = "user-a"
    now = datetime(2032, 3, 1, 9, tzinfo=timezone.utc)
    accounts.update_notification_settings(uid, enabled=True, preferences={"monthly_spending": True})
    outgoing = []
    monkeypatch.setattr(accounts.requests, "post", lambda *args, **kwargs: outgoing.append(args))

    def reschedule(day):
        accounts.update_notification_settings(uid, monthly_schedule=dict(monthly.DEFAULT, hour=12))
        return "private summary"

    monkeypatch.setattr(monthly, "build", reschedule)
    schedules.run_due(rules_app, now)
    assert not outgoing
    assert accounts.find_user_by_id(uid)["monthly_spending_schedule"]["hour"] == 12
