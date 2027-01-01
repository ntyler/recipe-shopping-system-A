"""Daily, local-date comparisons, today's rankings and the current grocery budget."""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from flask import session

from PushShoppingList.services import daily_spending as daily, grocery_budgets, pantry_service as pantry
from PushShoppingList.services import spending_summaries as schedules, user_account_service as accounts
from test_notification_settings_sync import rules_app, signed_in


def purchase(day, amount, store="Market", category="Produce", currency="USD", **flags):
    return dict(date=day, amount=amount, store=store, storeKey=store.lower(), currency=currency,
                items=[dict(amount=amount, category=category)], **flags)


def report(day, rows, limit, missing=()):
    return daily.summary(dict(rows=rows, missing=missing),
                         [dict(month=day[:7], currency="USD", overall=limit)], date.fromisoformat(day))


def test_rank_today_only_and_project_using_all_month_to_date_purchases():
    day = "2028-02-15"
    text = report(day, [
        purchase("2028-01-31", 90000), purchase("2028-02-01", 10000, "Earlier", "Dairy"),
        purchase("2028-02-14", 6000, "Yesterday's Store", "Candy"),
        purchase(day, 2000, "Fresh Market", "Produce"), purchase(day, 1200, "ALDI", "Frozen"),
        purchase(day, 800, "Shop", "Bakery"), purchase(day, 500, "fresh market", "Frozen"),
        purchase(day, 300, "Outlet", "Unallocated"), purchase("2028-02-16", 150000, "Future"),
    ], 50000)
    assert "Today, Feb 15 · $48.00 spent so far" in text
    assert "$12.00 (20%) less than yesterday ($60.00)" in text
    assert "February · $208.00 of $500.00 spent · $292.00 left" in text
    assert "On track · projected $402.13 by month end" in text
    assert "Top stores\n1. Fresh Market $25.00\n2. ALDI $12.00\n3. Shop $8.00" in text
    assert "Top categories\n1. Produce $20.00\n2. Frozen $17.00\n3. Bakery $8.00" in text
    assert all(x not in text for x in ("Outlet", "Unallocated", "Candy", "Earlier", "Yesterday's Store", "Future"))


def test_missing_and_zero_prices_are_distinct_and_currencies_stay_separate():
    day = "2027-01-01"
    rows = [purchase("2026-12-31", 0), purchase(day, 1000), purchase(day, 1250, "Metro", "Dairy", "CAD")]
    text = report(day, rows, 40000)
    assert "$10.00 more than yesterday ($0.00)" in text
    assert "Metro CA$12.50" in text and "No priced purchases recorded yesterday" in text
    assert "No monthly grocery budget set" in text and "On track · projected $310.00" in text
    assert "$10.00 over" in report(day, rows, 0)
    last_year_missing = report(day, rows, 40000, [dict(date="2026-12-31", currency="USD")])
    assert "Comparison unavailable" in last_year_missing and "On track" in last_year_missing
    partial = report(day, [rows[0], dict(rows[1], partial=True)], 40000)
    assert "recorded so far" in partial and "Comparison unavailable" in partial
    assert "Pace unavailable" in partial and "On track" not in partial


def test_no_receipts_today_does_not_claim_savings_or_rank_yesterday():
    text = report("2027-04-30", [purchase("2027-04-29", 1000)], 1000)
    assert "No priced purchases recorded" in text and "Yesterday · $10.00 recorded" in text
    assert "Within budget" in text and "less than" not in text and "Top stores" not in text
    assert "Pace unavailable" in report("2027-05-01", [], 5000)
    assert "No monthly grocery budget" in report("2027-05-01", [], None)


def scheduled_user(record):
    return dict(user_id="user-a", notifications_enabled=True, notification_topic="test",
                notification_preferences={"daily_spending": True}, daily_spending_schedule=record)


def test_local_evening_retries_end_at_midnight_and_edits_do_not_duplicate():
    first = datetime(2027, 1, 1, 1, tzinfo=timezone.utc)  # December 31 at 8 PM in New York
    options = dict(daily.DEFAULT, timezone="America/New_York")
    record = schedules.make_schedule(daily, options, {}, first - timedelta(minutes=1))
    assert record["starts_on"] == "2026-12-31"
    assert schedules.make_schedule(daily, options, {}, first)["starts_on"] == "2027-01-01"
    assert schedules.valid_record(daily, record)
    user = scheduled_user(record)
    assert schedules.due(daily, user, first - timedelta(seconds=1)) is None
    assert schedules.due(daily, user, first) == date(2026, 12, 31)
    assert schedules.due(daily, user, first + timedelta(hours=3, minutes=59)) == date(2026, 12, 31)
    assert schedules.due(daily, user, first + timedelta(hours=4)) is None
    record["last_sent"] = "2026-12-31"
    changed = schedules.make_schedule(daily, dict(options, hour=21), record, first)
    assert schedules.due(daily, scheduled_user(changed), first + timedelta(hours=1)) is None
    assert schedules.due(daily, scheduled_user(changed), first + timedelta(hours=25)) == date(2027, 1, 1)


def test_missing_and_repeated_local_hours_deliver_once():
    zone = "America/New_York"
    before = datetime(2026, 3, 8, 6, 59, tzinfo=timezone.utc)
    spring = schedules.make_schedule(daily, dict(hour=2, timezone=zone), {}, before)
    assert schedules.due(daily, scheduled_user(spring), before) is None
    assert schedules.due(daily, scheduled_user(spring), before + timedelta(minutes=1)) == date(2026, 3, 8)
    first = datetime(2026, 11, 1, 5, tzinfo=timezone.utc)
    fall = schedules.make_schedule(daily, dict(hour=1, timezone=zone), {}, first - timedelta(minutes=1))
    assert schedules.due(daily, scheduled_user(fall), first) == date(2026, 11, 1)
    fall["last_sent"] = "2026-11-01"
    assert schedules.due(daily, scheduled_user(fall), first + timedelta(hours=1)) is None


def test_preview_and_background_push_use_same_local_day_and_retry_safely(rules_app, monkeypatch):
    from PushShoppingList.routes import account_routes

    first = datetime(2032, 3, 2, 1, tzinfo=timezone.utc)  # March 1 in New York

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return (first - timedelta(minutes=1)).astimezone(tz)

    monkeypatch.setattr(account_routes, "datetime", Clock)
    monkeypatch.setattr(accounts, "datetime", Clock)
    client = signed_in(rules_app)
    url = "/account/notifications?viewer_user_id=user-a"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        grocery_budgets.save(dict(month="2032-03", currency="USD", overall=60000, categories={}), first.date())
        receipts = [("2032-02-29", "20"), ("2032-03-01", "25"), ("2032-03-02", "500")]
        pantry.save_receipt_history({"receipts": [
            dict(receipt_id=f"r{i}", store_name="Market", purchase_date=day, currency_code="USD",
                 receipt_total=amount, status="added", added_count=1)
            for i, (day, amount) in enumerate(receipts)]})
        pantry.save_pantry_inventory({"items": [dict(
            id="lot", ingredient_name="Apples", store_section="PRODUCE", currency="USD", quantity=1,
            source="receipt", source_receipt_id="r1", purchase_price="25", purchase_quantity=1)]})

    sent = []

    def publish(url, **params):
        sent.append((url, params["headers"]["Title"], params["data"].decode()))
        if len(sent) == 1:
            raise TimeoutError
        return SimpleNamespace(raise_for_status=lambda: None)

    monkeypatch.setattr(accounts.requests, "post", publish)
    initial = client.get(url).json["user"]
    assert not initial["notification_preferences"]["daily_spending"]
    preview = client.get(url + "&daily_preview=America/New_York")
    assert preview.status_code == 200 and preview.cache_control.no_store
    assert signed_in(rules_app, "user-b").get(url + "&daily_preview=UTC").status_code == 403
    assert client.get(url + "&daily_preview=bad-zone").status_code == 400
    for invalid in ({"weekday": 1}, {"hour": False}, {"hour": 24}, {"last_sent": ""}):
        payload = {"daily_spending_schedule": dict(daily.DEFAULT, **invalid)}
        assert client.post(url, json=payload).status_code == 400
    assert not sent and client.get(url).json["user"] == initial
    text = preview.json["message"]
    assert "Today, Mar 1 · $25.00 spent so far" in text and "$5.00 (25%) more than yesterday" in text
    assert "Market $25.00" in text and "Produce $25.00" in text
    assert "$575.00 left" in text and "Off track · projected $775.00" in text

    settings = dict(enabled=True, preferences={"daily_spending": True},
                    daily_spending_schedule=dict(daily.DEFAULT, timezone="America/New_York"))
    assert client.post(url, json=settings).status_code == 200
    topic = client.get(url).json["user"]["notification_topic"]
    schedules.run_due(rules_app, first)
    assert not accounts.find_user_by_id("user-a")["daily_spending_schedule"]["last_sent"]
    schedules.run_due(rules_app, first + timedelta(minutes=5))
    schedules.run_due(rules_app, first + timedelta(minutes=10))
    assert sent == [("https://ntfy.sh/" + topic, daily.TITLE, text)] * 2
    schedules.run_due(rules_app, first + timedelta(days=1))
    assert len(sent) == 3 and "Today, Mar 2 · $500.00 spent so far" in sent[-1][2]
    accounts.update_notification_settings("user-a", preferences={"daily_spending": False})
    schedules.run_due(rules_app, first + timedelta(days=2))
    assert len(sent) == 3
