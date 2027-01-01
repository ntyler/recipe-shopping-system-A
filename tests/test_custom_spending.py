"""Custom spending schedules, private previews and selective push content."""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from flask import session

from PushShoppingList.services import custom_spending as custom, grocery_budgets, pantry_service as pantry
from PushShoppingList.services import spending_summaries as schedules, user_account_service as accounts
from test_notification_settings_sync import rules_app, signed_in


def user(record):
    return dict(user_id="user-a", notifications_enabled=True, notification_topic="test",
                notification_preferences={"custom_spending": True}, custom_spending_schedule=record)


def test_every_three_weeks_keeps_local_hour_and_anchor_across_dst_and_edits():
    options = dict(custom.DEFAULT, interval=3, weekday=6, timezone="America/New_York")
    first = datetime(2026, 3, 1, 14, tzinfo=timezone.utc)
    record = schedules.make_schedule(custom, options, {}, first - timedelta(minutes=1))
    assert schedules.due(custom, user(record), first) == date(2026, 3, 1)
    record["last_sent"] = "2026-03-01"
    assert schedules.due(custom, user(record), first) is None
    assert schedules.due(custom, user(record), first + timedelta(days=7)) is None
    edited = dict(options, hour=10, include=["stores"])
    revision = schedules.make_schedule(custom, edited, record, first + timedelta(days=3))
    assert revision["starts_on"] == "2026-03-22"
    assert schedules.due(custom, user(revision), first + timedelta(days=21, minutes=-1)) is None
    assert schedules.due(custom, user(revision), first + timedelta(days=21)) == date(2026, 3, 22)
    assert schedules.due(custom, user(revision), first + timedelta(days=22)) is None


def test_month_ends_clamp_without_drifting_or_skipping_the_first_delivery():
    every_month = dict(custom.DEFAULT, unit="months", monthday=31)
    now = datetime(2028, 1, 31, 9, tzinfo=timezone.utc)
    record = schedules.make_schedule(custom, every_month, {}, now)
    assert record["starts_on"] == "2028-02-29"
    assert schedules.valid_record(custom, record)
    assert not schedules.valid_record(custom, dict(record, starts_on="2028-02-28"))
    assert schedules.due(custom, user(record), now.replace(month=2, day=29)) == date(2028, 2, 29)
    assert schedules.due(custom, user(record), now.replace(month=3, day=29)) is None
    assert schedules.due(custom, user(record), now.replace(month=3)) == date(2028, 3, 31)
    options = dict(every_month, interval=4, monthday=15)
    changed = schedules.make_schedule(custom, options, record, now)
    assert changed["starts_on"] == "2028-02-15"
    assert custom.next_date(options, date(2028, 2, 16), changed) == date(2028, 6, 15)


@pytest.mark.parametrize("kind, end, prior_start, prior_end", [
    ("last_month", "2028-02-29", "2028-01-01", "2028-01-31"),
    ("last_quarter", "2027-12-31", "2027-07-01", "2027-09-30"),
    ("last_half", "2027-12-31", "2027-01-01", "2027-06-30"),
    ("last_year", "2027-12-31", "2026-01-01", "2026-12-31"),
    ("month_to_date", "2028-03-31", "2028-02-01", "2028-02-29"),
    ("week_to_date", "2028-03-31", "2028-03-20", "2028-03-24"),
    ("year_to_date", "2028-03-31", "2027-01-01", "2027-03-31"),
])
def test_calendar_comparisons(kind, end, prior_start, prior_end):
    bounds, prior = custom.ranges(dict(custom.DEFAULT, period=dict(kind=kind)), date(2028, 3, 31))
    assert bounds[1].isoformat() == end
    assert prior == (date.fromisoformat(prior_start), date.fromisoformat(prior_end))


def test_rolling_fixed_and_year_ago_ranges():
    day = date(2028, 3, 1)
    options = dict(custom.DEFAULT, period=dict(kind="rolling", days=2))
    assert custom.ranges(options, day) == (
        (date(2028, 2, 28), date(2028, 2, 29)), (date(2028, 2, 26), date(2028, 2, 27)))
    fixed = dict(kind="dates", start="2028-02-01", end="2028-02-29")
    assert custom.ranges(dict(options, compare=fixed), day)[1] == (date(2028, 2, 1), date(2028, 2, 29))
    leap = dict(options, period=fixed, compare=dict(kind="year_ago"))
    assert custom.ranges(leap, day)[1] == (date(2027, 2, 1), date(2027, 2, 28))


def purchase(day, amount, store="Market", category="Produce", currency="USD", **flags):
    return dict(date=day, month=day[:7], amount=amount, store=store, storeKey=store.lower(), currency=currency,
                items=[dict(amount=amount, category=category)], **flags)


def test_sections_can_be_selected_independently():
    today = date(2028, 3, 15)
    rows = [purchase("2028-03-15", 3000), purchase("2028-03-14", 2000, "Prior", "Dairy")]
    plans = [dict(month="2028-03", currency="USD", overall=15000)]

    def only(field):
        options = dict(custom.DEFAULT, period=dict(kind="today"), include=[field])
        return custom.summary(dict(rows=rows, missing=[]), plans, today, options)

    assert only("total") == "Mar 15, 2028 · $30.00 spent"
    assert only("change") == "Mar 15, 2028\n$10.00 (50%) more than Mar 14, 2028"
    assert only("stores") == "Mar 15, 2028\nTop stores\n1. Market $30.00"
    assert only("categories") == "Mar 15, 2028\nTop categories\n1. Produce $30.00"
    assert only("budget") == "March · $50.00 of $150.00 spent · $100.00 left"
    assert only("pace") == "March · On track · projected $103.33 by month end"
    assert only("history") == "Mar 15, 2028\nNo full months in this period."


def test_history_excludes_partial_calendar_months_and_unconfirmed_totals():
    period = dict(kind="dates", start="2027-12-15", end="2028-04-12")
    options = dict(custom.DEFAULT, period=period, include=["history"])
    rows = [purchase(day, amount) for day, amount in [
        ("2027-12-16", 2000), ("2028-01-20", 1000), ("2028-02-20", 1500), ("2028-03-20", 100)]]
    plans = [dict(month=r["month"], currency="USD", overall=1000) for r in rows]
    data = dict(rows=rows, missing=[dict(date="2028-03-03", currency="USD")])
    text = custom.summary(data, plans, date(2028, 4, 20), options)
    assert "Within budget 1 of 2 months (50%) · 1 over" in text
    assert "1 budgeted month excluded" in text


def test_unknown_spending_is_not_savings_and_currencies_stay_separate():
    rows = [purchase("2028-03-01", 1000), purchase("2028-03-02", 500, partial=True),
            purchase("2028-03-02", 300, currency="EUR")]
    options = dict(custom.DEFAULT, period=dict(kind="today"), include=["total", "change"])
    text = custom.summary(dict(rows=rows, missing=[]), [], date(2028, 3, 2), options)
    assert "EUR · " in text and "USD · " in text and "$5.00 recorded" in text
    assert "Comparison unavailable" in text and "less than" not in text and "$8.00" not in text


def test_private_preview_and_background_delivery_use_same_selection(rules_app, monkeypatch):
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
    assert not initial["notification_preferences"]["custom_spending"]
    draft = dict(custom.DEFAULT, timezone="America/New_York", unit="days", interval=3, hour=20,
                 period=dict(kind="today"), compare=dict(kind="yesterday"))
    preview_url = "/account/notifications/custom-preview?viewer_user_id=user-a"
    preview = client.post(preview_url, json=draft)
    assert preview.status_code == 200 and preview.cache_control.no_store and preview.cache_control.private
    assert preview.json["next_on"] == "2032-03-01"
    assert signed_in(rules_app, "user-b").post(preview_url, json=draft).status_code == 403
    for invalid in [
        dict(weekday=7), dict(hour=False), dict(timezone="bad-zone"), dict(starts_on="2032-03-01"),
        dict(unit=[]), dict(interval=0), dict(interval=True), dict(unit="weeks", interval=53),
        dict(monthday=32), dict(include=[]), dict(include=["stores", "stores"]), dict(include=[{}]),
        dict(include=["name"]), dict(period={"kind":"previous"}), dict(period={"kind":"rolling", "days":366}),
        dict(compare={"kind":"dates", "start":"2032-01-02", "end":"2032-01-01"}),
        dict(compare={"kind":"dates", "start":"2032-01-02", "end":"2032-03-02"}),
        dict(period={"kind":"dates", "start":"2032-03-01", "end":"2032-03-02"}),
    ]:
        selection = dict(draft, **invalid)
        assert client.post(preview_url, json=selection).status_code == 400
        assert client.post(url, json={"custom_spending_schedule":selection}).status_code == 400
    assert not sent and client.get(url).json["user"] == initial
    text = preview.json["message"]
    assert "Mar 1, 2032 · $25.00 spent" in text and "$5.00 (25%) more than Feb 29, 2032" in text
    assert "Market $25.00" in text and "Produce $25.00" in text
    assert "$575.00 left" in text and "Off track · projected $775.00" in text
    settings = dict(enabled=True, preferences={"custom_spending": True}, custom_spending_schedule=draft)
    assert client.post(url, json=settings).status_code == 200
    current = client.get(url).json["user"]
    assert current["custom_spending_schedule"]["interval"] == 3
    assert not current["notification_preferences"]["daily_spending"]
    schedules.run_due(rules_app, first)
    assert not accounts.find_user_by_id("user-a")["custom_spending_schedule"]["last_sent"]
    schedules.run_due(rules_app, first + timedelta(minutes=5))
    schedules.run_due(rules_app, first + timedelta(minutes=10))
    schedules.run_due(rules_app, first + timedelta(days=1))
    assert sent == [("https://ntfy.sh/" + current["notification_topic"], custom.TITLE, text)] * 2
    schedules.run_due(rules_app, first + timedelta(days=3))
    assert len(sent) == 3 and "Mar 4, 2032" in sent[-1][2]
    accounts.update_notification_settings("user-a", preferences={"custom_spending": False})
    schedules.run_due(rules_app, first + timedelta(days=6))
    assert len(sent) == 3
