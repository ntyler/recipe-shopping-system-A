"""Local weekly cutoffs, spending coverage and scheduled pushes without a browser."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from flask import session

from PushShoppingList.services import grocery_budgets, pantry_service as pantry, spending_summaries as schedules
from PushShoppingList.services import user_account_service as accounts, weekly_spending as weekly
from test_notification_settings_sync import signed_in, rules_app


def row(day, cents, currency="USD", **extra):
    return dict(date=day, amount=cents, currency=currency, **extra)


def report(day, rows, limit, missing=()):
    plans = [dict(month=day[:7], overall=limit, currency="USD")]
    return weekly.summary(dict(rows=rows, missing=missing), plans, date.fromisoformat(day))


def test_week_and_month_are_distinct_and_exclude_future_receipts():
    text = report("2028-03-03", [
        row("2028-02-25", 20000), row("2028-02-26", 8001), row("2028-02-29", 999),
        row("2028-03-01", 101), row("2028-03-03", 233), row("2028-03-04", 29000),
    ], 10000)
    assert "Feb 26 – Mar 3 · $93.34 spent" in text
    assert "March · $3.34 of $100.00 spent · $96.66 left" in text
    assert "On track" in text and "projected $34.51" in text
    text = report("2028-02-10", [row("2028-02-03", 1000), row("2028-02-04", 3500)], 10000)
    assert "Feb 4 – Feb 10 · $35.00 spent" in text and "$55.00 left" in text
    assert "Off track" in text and "projected $130.50" in text


def test_missing_limits_incomplete_data_and_zero_budgets():
    today = "2026-04-15"
    assert "No monthly grocery budget" in report(today, [row(today, 123)], None)
    assert "At the limit" in report(today, [], 0)
    assert "$0.01 over" in report(today, [row(today, 1)], 0)
    assert "$0.00 spent" in report(today, [], 123)
    assert "Within budget" in report("2026-04-30", [row(today, 123)], 123)
    assert "Pace unavailable" in report(today, [row(today, 100, partial=True)], 3000)
    incomplete = report(today, [], 1000, [dict(date=today, currency="")])
    assert "On track" not in incomplete and "missing" in incomplete
    text = report(today, [row(today, 1000), row(today, 450, "CAD")], 2000)
    assert "CA$4.50" in text and "$10.00 left" in text and "No monthly grocery budget" in text


def scheduled_user(hour, start):
    return dict(user_id="user-a", notification_topic="sample", notifications_enabled=True,
                notification_preferences={"weekly_spending": True}, weekly_spending_schedule={
                    "weekday": 6, "hour": hour, "timezone": "America/New_York",
                    "starts_on": start, "last_sent": ""})


def test_skipped_and_repeated_hours_and_start_dates():
    skipped = scheduled_user(2, "2026-03-08")
    now = datetime(2026, 3, 8, 7, tzinfo=timezone.utc)
    assert schedules.due(weekly, skipped, now - timedelta(minutes=1)) is None
    assert schedules.due(weekly, skipped, now) == date(2026, 3, 8)
    repeated = scheduled_user(1, "2026-11-01")
    first = datetime(2026, 11, 1, 5, tzinfo=timezone.utc)
    assert schedules.due(weekly, repeated, first) == date(2026, 11, 1)
    repeated["weekly_spending_schedule"]["last_sent"] = "2026-11-01"
    assert schedules.due(weekly, repeated, first + timedelta(hours=1)) is None
    schedule = schedules.make_schedule(weekly, weekly.DEFAULT, {}, datetime(2026, 11, 1, 19, tzinfo=timezone.utc))
    assert schedule["starts_on"] == "2026-11-08"
    assert schedules.valid_record(weekly, schedule)


def test_preview_and_saved_schedule_stay_private(rules_app, monkeypatch):
    c = signed_in(rules_app)
    url = "/account/notifications?viewer_user_id=user-a"
    requests = []
    monkeypatch.setattr(accounts.requests, "post", lambda *a, **kw: requests.append(a))
    preview = c.get(url + "&weekly_preview=UTC")
    assert preview.status_code == 200 and preview.cache_control.no_store
    assert "No monthly grocery budget" in preview.json["message"]
    assert c.get(url + "&weekly_preview=Unknown").status_code == 400
    assert signed_in(rules_app, "user-b").get(url + "&weekly_preview=UTC").status_code == 403
    assert not c.get(url).json["user"]["notification_preferences"]["weekly_spending"]
    options = dict(weekly.DEFAULT, timezone="America/Chicago")
    for invalid in [dict(hour=24), dict(weekday=-1), dict(weekday=True), dict(timezone="../UTC"), dict(last_sent="")]:
        assert c.post(url, json={"weekly_spending_schedule": dict(options, **invalid)}).status_code == 400
    assert c.post(url, json={"preferences": {"weekly_spending": True}, "weekly_spending_schedule": options,
                             "enabled": True}).status_code == 200
    original = c.get(url).json["user"]["weekly_spending_schedule"]
    assert not requests and schedules.options(weekly, original) == options
    c.post(url, json={"preferences": {"budget_alerts": False}})
    assert c.get(url).json["user"]["weekly_spending_schedule"] == original


def test_scheduled_delivery_retry_and_deduplication(rules_app, monkeypatch):
    sent = []
    user = "user-a"
    now = datetime(2032, 2, 15, 23, 0, tzinfo=timezone.utc)
    assert now.weekday() == 6
    options = dict(weekly.DEFAULT, timezone="America/New_York")
    result = accounts.update_notification_settings(user, enabled=True, preferences={"weekly_spending": True},
                                                  weekly_schedule=options)
    topic = result["user"]["notification_topic"]
    with rules_app.test_request_context("/"):
        session["user_id"] = user
        grocery_budgets.save(dict(month="2032-02", currency="USD", overall=40000, categories={}, alert_at=0), now.date())
        pantry.save_receipt_history({"receipts": [
            dict(receipt_id=f"week{i}", store_name="Test Market", purchase_date=day, currency_code="USD",
                 receipt_total=amount, status="added", added_count=1)
            for i, (day, amount) in enumerate([("2032-02-03", "50.10"), ("2032-02-14", "100.00")])]})

    class Response:
        def raise_for_status(self):
            pass

    def publish(url, **kwargs):
        sent.append((url, kwargs["data"].decode()))
        if len(sent) == 1:
            raise TimeoutError
        return Response()

    monkeypatch.setattr(accounts.requests, "post", publish)
    schedules.run_due(rules_app, now - timedelta(minutes=1))
    assert not sent
    schedules.run_due(rules_app, now)
    assert not accounts.find_user_by_id(user)["weekly_spending_schedule"]["last_sent"]
    # Simulate two processes catching up after the server was offline overnight.
    with ThreadPoolExecutor(max_workers=2) as pool:
        for future in [pool.submit(schedules.run_due, rules_app, now + timedelta(hours=10)) for _ in range(2)]:
            future.result(timeout=20)
    assert len(sent) == 2 and sent[0] == sent[1]
    url, text = sent[-1]
    assert url == "https://ntfy.sh/" + topic
    assert "$100.00 spent" in text and "$150.10 of $400.00" in text and "$249.90 left" in text
    assert "On track" in text and "Test Market" not in text
    assert accounts.find_user_by_id(user)["weekly_spending_schedule"]["last_sent"] == "2032-02-15"
    schedules.run_due(rules_app, now + timedelta(hours=11))
    schedules.run_due(rules_app, now + timedelta(days=9))
    assert len(sent) == 2
    schedules.run_due(rules_app, now + timedelta(days=14))
    assert len(sent) == 3
    accounts.update_notification_settings(user, enabled=False)
    schedules.run_due(rules_app, now + timedelta(days=21))
    assert len(sent) == 3


def test_schedule_survives_account_database_round_trip(monkeypatch, tmp_path):
    from test_account_runtime_storage_service import account_record, migrate_accounts, runtime

    profile = account_record()
    migrate_accounts(monkeypatch, tmp_path, [profile])
    monkeypatch.setenv(runtime.ACCOUNT_BACKEND_ENV, "db_only")
    uid = profile["user_id"]
    settings = accounts.update_notification_settings(
        uid, enabled=True, preferences={"weekly_spending": True, "budget_alerts": True},
        weekly_schedule=dict(weekly.DEFAULT, timezone="America/Chicago"))
    assert settings["ok"]
    stored = accounts.find_user_by_id(uid)
    assert stored["notification_preferences"]["weekly_spending"]
    schedule = stored["weekly_spending_schedule"]
    assert schedules.valid_record(weekly, schedule) and schedule["timezone"] == "America/Chicago"
    accounts.record_notification_sent(uid, summary_sent=("weekly_spending", schedule["starts_on"]))
    assert accounts.find_user_by_id(uid)["weekly_spending_schedule"]["last_sent"] == schedule["starts_on"]


def test_weekly_summary_can_be_turned_off_between_checks(rules_app, monkeypatch):
    user = "user-a"
    now = datetime(2032, 2, 15, 18, tzinfo=timezone.utc)
    accounts.update_notification_settings(user, enabled=True, preferences={"weekly_spending": True})
    calls = []
    monkeypatch.setattr(accounts.requests, "post", lambda *args, **kwargs: calls.append(args))

    def disable(day):
        accounts.update_notification_settings(user, preferences={"weekly_spending": False})
        return "private amounts"

    monkeypatch.setattr(weekly, "build", disable)
    schedules.run_due(rules_app, now)
    assert not calls
    assert not accounts.find_user_by_id(user)["notification_preferences"]["weekly_spending"]
