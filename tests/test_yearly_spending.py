"""Calendar-year push summaries, budget frequency and account-local delivery."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from flask import session

from PushShoppingList.services import grocery_budgets, pantry_service as pantry, yearly_spending as yearly
from PushShoppingList.services import spending_summaries as schedules, user_account_service as accounts
from test_notification_settings_sync import rules_app, signed_in


def row(month, total, store="Market", code="USD", **items):
    return dict(month=month, amount=total, currency=code, store=store, storeKey=" ".join(store.split()).lower(),
                items=[dict(category=k, amount=v) for k, v in items.items()])


def budget(month, limit, code="USD"):
    return dict(month=month, overall=limit, currency=code, categories={"Produce": 300})


def recap(rows, plans=(), missing=()):
    return yearly.summary(dict(rows=rows, missing=missing), plans, date(2027, 1, 1))


def test_two_completed_calendar_years_and_rankings():
    message = recap([
        row("2024-12", 99999), row("2025-01", 10000), row("2025-12", 40000),
        row("2026-01", 12000, "Fresh Market", Produce=8000, Bakery=4000),
        row("2026-02", 12000, "ALDI", Dairy=7000, Frozen=5000),
        row("2026-04", 5000, "Kroger", Frozen=5000),
        row("2026-05", 1000, "Costco", Unallocated=1000),
        row("2026-07", 4000, "Store not recorded", Uncategorized=5000, Adjustments=-1000),
        row("2026-12", 6000, "fresh  MARKET", Produce=6000),
        row("2027-01", 123456, "Next Year", Seafood=123456),
    ])
    assert "2026 · $400.00 spent" in message
    assert "$100.00 (20%) less than 2025 ($500.00)" in message
    assert "Top stores\n1. Fresh Market $180.00\n2. ALDI $120.00\n3. Kroger $50.00" in message
    assert "Top categories\n1. Produce $140.00\n2. Frozen $100.00\n3. Dairy $70.00" in message
    assert all(x not in message for x in ("Costco", "Bakery", "Unallocated", "Uncategorized", "Adjustments",
                                          "Seafood", "Next Year", "Store not recorded"))
    assert "No overall monthly budgets" in message


def test_count_only_months_with_a_known_overall_result():
    plans = [budget(f"2026-{month:02d}", 1000) for month in range(1, 6)]
    plans.extend([budget("2026-06", None), budget("2026-07", 0), budget("2025-12", 2000)])
    message = recap([
        row("2026-01", 1000), row("2026-02", 500), row("2026-02", 501),
        dict(row("2026-03", 1001), partial=True), row("2026-04", 500),
        row("2026-06", 900), row("2026-07", 0), row("2026-08", 123),
    ], plans, [dict(month="2026-04", currency="")])
    assert "Within budget 2 of 4 months (50%) · 2 over" in message
    assert "2 budgeted months excluded" in message
    assert "Some prices are missing" in message
    full = recap([row(f"2026-{i:02d}", 500 if i <= 9 else 1200) for i in range(1, 13)],
                 [budget(f"2026-{i:02d}", 1000) for i in range(1, 13)])
    assert "Within budget 9 of 12 months (75%) · 3 over" in full
    assert "No months with enough data" in recap([], plans)


def test_separate_currency_and_safe_comparisons():
    current = row("2026-12", 4500)
    assert "$45.00 more than 2025 ($0.00)" in recap([row("2025-01", 0), current])
    assert "Same as 2025" in recap([row("2025-01", 4500), current])
    assert "No priced purchases recorded in 2025" in recap([current])
    assert "Comparison unavailable" in recap([row("2025-01", 1000)])
    message = recap([row("2025-01", 4000), current, row("2026-12", 999, "Metro", "CAD", Bakery=999)],
                    [budget("2026-12", 5000), budget("2026-12", 900, "CAD")])
    assert "$5.00 (12.5%) more than 2025 ($40.00)" in message
    assert "Metro CA$9.99" in message and "Bakery CA$9.99" in message
    assert "Within budget 1 of 1 month (100%)" in message and "Within budget 0 of 1 month (0%)" in message
    for rows in ([row("2025-01", 4000), dict(current, partial=True)],
                 [dict(row("2025-01", 4000), partial=True), current]):
        message = recap(rows)
        assert "Comparison unavailable" in message and "more than" not in message


def test_january_first_in_saved_timezone_and_january_catch_up():
    first = datetime(2027, 1, 1, 15, tzinfo=timezone.utc)
    options = dict(yearly.DEFAULT, timezone="America/New_York")
    schedule = schedules.make_schedule(yearly, options, {}, first - timedelta(days=1))
    assert schedule["starts_on"] == "2027-01-01"
    assert schedules.make_schedule(yearly, options, {}, first)["starts_on"] == "2028-01-01"
    assert schedules.valid_record(yearly, schedule)
    for key in ("starts_on", "last_sent"):
        assert not schedules.valid_record(yearly, {**schedule, key: "2027-02-01"})
    user = dict(user_id="user-a", notifications_enabled=True, notification_topic="test-topic",
                notification_preferences={"yearly_spending": True}, yearly_spending_schedule=schedule)
    assert schedules.due(yearly, user, first - timedelta(seconds=1)) is None
    assert schedules.due(yearly, user, first) == date(2027, 1, 1)
    assert schedules.due(yearly, user, first + timedelta(days=30)) == date(2027, 1, 1)
    assert schedules.due(yearly, user, first + timedelta(days=31)) is None
    schedule["last_sent"] = "2027-01-01"
    assert schedules.due(yearly, user, first + timedelta(hours=9)) is None
    assert schedules.due(yearly, user, first.replace(year=2028)) == date(2028, 1, 1)


def test_preview_is_private_and_preferences_are_independent(rules_app, monkeypatch):
    client = signed_in(rules_app)
    url = "/account/notifications?viewer_user_id=user-a"
    outgoing = []
    monkeypatch.setattr(accounts.requests, "post", lambda *a, **kw: outgoing.append(a))
    assert client.get(url).json["user"]["notification_preferences"]["yearly_spending"] is False
    preview = client.get(url + "&yearly_preview=UTC")
    assert preview.status_code == 200 and preview.cache_control.no_store
    assert "No priced purchases recorded" in preview.json["message"] and not outgoing
    assert signed_in(rules_app, "user-b").get(url + "&yearly_preview=UTC").status_code == 403
    for bad in ({"hour": 24}, {"hour": False}, {"timezone": "../UTC"}, {"last_sent": ""}, {"weekday": 6}):
        assert client.post(url, json={"yearly_spending_schedule": dict(yearly.DEFAULT, **bad)}).status_code == 400
    settings = {"preferences": {"yearly_spending": True}, "enabled": True,
                "yearly_spending_schedule": dict(yearly.DEFAULT, timezone="America/Denver")}
    assert client.post(url, json=settings).status_code == 200
    schedule = client.get(url).json["user"]["yearly_spending_schedule"]
    assert schedules.valid_record(yearly, schedule)
    assert client.post(url, json={"preferences": {"weekly_spending": True}}).status_code == 200
    assert client.get(url).json["user"]["yearly_spending_schedule"] == schedule
    assert not outgoing


def test_delivery_retries_a_failed_push_without_sending_duplicates(rules_app, monkeypatch):
    uid = "user-a"
    now = datetime(2032, 1, 1, 10, tzinfo=timezone.utc)
    connected = accounts.update_notification_settings(uid, enabled=True, preferences={"yearly_spending": True})
    topic = connected["user"]["notification_topic"]
    with rules_app.test_request_context("/"):
        session["user_id"] = uid
        grocery_budgets.save(dict(month="2031-12", currency="USD", overall=10000, categories={}, alert_at=0), now.date())
        pantry.save_receipt_history({"receipts": [
            dict(receipt_id=f"r{i}", store_name="Test Market", purchase_date=day, currency_code="USD",
                 receipt_total=amount, status="added", added_count=1)
            for i, (day, amount) in enumerate([("2030-01-06", "110"), ("2031-12-29", "99"), ("2032-01-01", "50")])]})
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
    assert not accounts.find_user_by_id(uid)["yearly_spending_schedule"]["last_sent"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        for job in [pool.submit(schedules.run_due, rules_app, now + timedelta(days=2)) for _ in range(2)]:
            job.result(timeout=20)
    assert len(sent) == 2 and sent[0] == sent[1]
    url, title, body = sent[0]
    assert url == "https://ntfy.sh/" + topic and title == yearly.TITLE
    assert "2031 · $99.00 spent" in body and "$11.00 (10%) less than 2030" in body
    assert "Produce $99.00" in body and "Within budget 1 of 1 month (100%)" in body
    assert "Test Market $99.00" in body and "Apples" not in body
    assert accounts.find_user_by_id(uid)["yearly_spending_schedule"]["last_sent"] == "2032-01-01"
    accounts.update_notification_settings(uid, preferences={"yearly_spending": False})
    schedules.run_due(rules_app, now.replace(year=2033))
    assert len(sent) == 2


def test_all_summaries_due_together_and_account_round_trip(monkeypatch, tmp_path):
    from test_account_runtime_storage_service import account_record, migrate_accounts, runtime
    from PushShoppingList.services import weekly_spending

    profile = account_record()
    migrate_accounts(monkeypatch, tmp_path, [profile])
    monkeypatch.setenv(runtime.ACCOUNT_BACKEND_ENV, "db_only")
    uid = profile["user_id"]
    first = datetime(2032, 1, 1, 10, tzinfo=timezone.utc)
    # Anchor the biweekly schedule to this test date, independently of the real calendar.
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return (first - timedelta(days=1)).astimezone(tz)

    monkeypatch.setattr(accounts, "datetime", Clock)
    defaults = dict(weekly_spending.DEFAULT, weekday=first.weekday(), hour=10)
    result = accounts.update_notification_settings(
        uid, enabled=True, preferences={report.PREFERENCE: True for report in schedules.REPORTS},
        custom_schedule=dict(schedules.custom_spending.DEFAULT, unit="days", hour=10),
        daily_schedule=dict(schedules.daily_spending.DEFAULT, hour=10),
        weekly_schedule=defaults, biweekly_schedule=defaults, yearly_schedule=yearly.DEFAULT,
        quarterly_schedule=dict(schedules.quarterly_spending.DEFAULT, hour=10),
        semiannual_schedule=dict(schedules.semiannual_spending.DEFAULT, hour=10))
    assert result["ok"]
    stored = accounts.find_user_by_id(uid)
    assert schedules.due(yearly, stored, first) == first.date()
    assert schedules.due(schedules.custom_spending, stored, first) == first.date()
    assert schedules.due(schedules.daily_spending, stored, first) == first.date()
    assert schedules.due(weekly_spending, stored, first) == first.date()
    assert schedules.due(schedules.biweekly_spending, stored, first) == first.date()
    assert schedules.due(schedules.monthly_spending, stored, first) == first.date()
    assert schedules.due(schedules.quarterly_spending, stored, first) == first.date()
    assert schedules.due(schedules.semiannual_spending, stored, first) == first.date()
    accounts.record_notification_sent(uid, summary_sent=("yearly_spending", first.date().isoformat()))
    stored = accounts.find_user_by_id(uid)
    assert schedules.due(yearly, stored, first) is None
    assert schedules.due(schedules.custom_spending, stored, first) == first.date()
    assert schedules.due(schedules.daily_spending, stored, first) == first.date()
    assert schedules.due(weekly_spending, stored, first) == first.date()
    assert schedules.due(schedules.biweekly_spending, stored, first) == first.date()
    assert schedules.due(schedules.monthly_spending, stored, first) == first.date()
    assert schedules.due(schedules.quarterly_spending, stored, first) == first.date()
    assert schedules.due(schedules.semiannual_spending, stored, first) == first.date()
    assert stored["yearly_spending_schedule"]["last_sent"] == "2032-01-01"


def test_edited_schedule_cancels_pending_yearly_delivery(rules_app, monkeypatch):
    uid = "user-a"
    now = datetime(2032, 1, 1, 10, tzinfo=timezone.utc)
    accounts.update_notification_settings(uid, enabled=True, preferences={"yearly_spending": True})
    outgoing = []
    monkeypatch.setattr(accounts.requests, "post", lambda *args, **kwargs: outgoing.append(args))

    def reschedule(day):
        accounts.update_notification_settings(uid, yearly_schedule=dict(yearly.DEFAULT, hour=12))
        return "private summary"

    monkeypatch.setattr(yearly, "build", reschedule)
    schedules.run_due(rules_app, now)
    assert not outgoing
    assert accounts.find_user_by_id(uid)["yearly_spending_schedule"]["hour"] == 12
