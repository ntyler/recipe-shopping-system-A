"""Two closed weeks, month-to-date pace and alternate-week delivery."""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from flask import session

from PushShoppingList.services import biweekly_spending as recap, grocery_budgets, pantry_service as pantry
from PushShoppingList.services import spending_summaries as schedules, user_account_service as accounts
from test_notification_settings_sync import rules_app, signed_in


def purchase(day, amount, store="Market", category="Produce", currency="USD", **flags):
    return dict(date=day, amount=amount, store=store, storeKey=store.lower(), currency=currency,
                items=[dict(amount=amount, category=category)], **flags)


def report(day, rows, limit, missing=()):
    return recap.summary(dict(rows=rows, missing=missing),
                         [dict(month=day[:7], currency="USD", overall=limit)], date.fromisoformat(day))


def test_adjacent_windows_rank_recent_purchases_and_budget_includes_today():
    message = report("2028-03-04", [
        purchase("2028-02-04", 99999), purchase("2028-02-05", 10000), purchase("2028-02-18", 15000),
        purchase("2028-02-19", 8000, "Fresh Market"), purchase("2028-02-23", 5000, "ALDI", "Dairy"),
        purchase("2028-02-28", 3000, "Kroger", "Frozen"), purchase("2028-02-29", 1000, "Costco", "Bakery"),
        purchase("2028-03-01", 2000, "ALDI", "Frozen"), purchase("2028-03-03", 1200, "fresh market"),
        purchase("2028-03-04", 800), purchase("2028-03-05", 99999),
    ], 40000)
    assert "Feb 19 – Mar 3 · $202.00 spent" in message
    assert "$48.00 (19.2%) less than Feb 5–18 ($250.00)" in message
    assert "March · $40.00 of $400.00 spent · $360.00 left" in message
    assert "On track · projected $310.00" in message
    assert "Top stores\n1. Fresh Market $92.00\n2. ALDI $70.00\n3. Kroger $30.00" in message
    assert "Top categories\n1. Produce $92.00\n2. Dairy $50.00\n3. Frozen $50.00" in message
    assert "Bakery" not in message and "Costco" not in message


def test_independent_coverage_and_currencies():
    today = "2027-01-05"
    rows = [purchase("2026-12-10", 0), purchase("2027-01-01", 4000),
            purchase("2027-01-02", 999, "Metro", "Dairy", "CAD")]
    text = report(today, rows, 10000, missing=[dict(date=today, currency="USD")])
    assert "$40.00 more than Dec 8–21 ($0.00)" in text and "Pace unavailable" in text
    assert "Metro CA$9.99" in text and "No monthly grocery budget" in text
    rows[0]["partial"] = True
    text = report(today, rows, 10000)
    assert "Comparison unavailable" in text and "Off track · projected $248.00" in text
    assert "$40.00 over" in report(today, rows, 0)
    assert "On track" not in report(today, [], 10000)
    assert "No priced purchases recorded" in report(today, [], None)


def test_earlier_in_month_spending_counts_toward_pace_only():
    rows = [purchase("2028-05-01", 6000), purchase("2028-05-25", 4200)]
    text = report("2028-05-31", rows, 10000)
    assert "$42.00 spent" in text and "No priced purchases recorded in May 3–16" in text
    assert "$102.00 of $100.00 spent · $2.00 over" in text


def test_anchor_survives_new_year_clock_change_and_schedule_edits():
    first = datetime(2026, 12, 28, 14, tzinfo=timezone.utc)
    options = dict(recap.DEFAULT, timezone="America/New_York")
    schedule = schedules.make_schedule(recap, options, {}, first - timedelta(minutes=1))
    assert schedule["starts_on"] == "2026-12-28"
    assert schedules.valid_record(recap, schedule)
    assert not schedules.valid_record(recap, dict(schedule, weekday=1))
    user = dict(user_id="user-a", notifications_enabled=True, notification_topic="test",
                notification_preferences={"biweekly_spending": True}, biweekly_spending_schedule=schedule)
    assert schedules.due(recap, user, first - timedelta(minutes=1)) is None
    assert schedules.due(recap, user, first) == first.date()
    assert schedules.due(recap, user, first + timedelta(hours=23)) == first.date()
    assert schedules.due(recap, user, first + timedelta(days=1)) is None
    assert schedules.due(recap, user, first + timedelta(days=7)) is None
    assert schedules.due(recap, user, first + timedelta(days=14)) == date(2027, 1, 11)
    schedule["last_sent"] = schedule["starts_on"]
    edited = schedules.make_schedule(recap, dict(options, hour=11), schedule, first + timedelta(days=2))
    assert edited["starts_on"] == "2027-01-11"
    assert edited["last_sent"] == "2026-12-28"
    # March 22 follows the spring clock change. 9 AM in New York is now 13 UTC.
    march = datetime(2027, 3, 22, 13, tzinfo=timezone.utc)
    assert schedules.due(recap, user, march - timedelta(minutes=1)) is None
    assert schedules.due(recap, user, march) == march.date()


def test_private_preview_retry_skip_week_and_opt_out(rules_app, monkeypatch):
    from PushShoppingList.routes import account_routes

    first = datetime(2032, 3, 8, 9, tzinfo=timezone.utc)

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
        grocery_budgets.save(dict(month="2032-03", currency="USD", overall=15000, categories={}), first.date())
        receipts = [("2032-02-22", "100"), ("2032-02-29", "80"), ("2032-03-07", "40"), ("2032-03-08", "10")]
        pantry.save_receipt_history({"receipts": [
            dict(receipt_id=f"r{i}", store_name="Market", purchase_date=day, currency_code="USD",
                 receipt_total=amount, status="added", added_count=1)
            for i, (day, amount) in enumerate(receipts)]})
        pantry.save_pantry_inventory({"items": [dict(
            id="lot", ingredient_name="Apples", store_section="PRODUCE", currency="USD", quantity=1,
            source="receipt", source_receipt_id="r2", purchase_price="40", purchase_quantity=1)]})

    sent = []

    def publish(url, **params):
        sent.append((url, params["headers"]["Title"], params["data"].decode()))
        if len(sent) == 1:
            raise TimeoutError
        return SimpleNamespace(raise_for_status=lambda: None)

    monkeypatch.setattr(accounts.requests, "post", publish)
    initial = client.get(url).json["user"]
    assert not initial["notification_preferences"]["biweekly_spending"]
    preview = client.get(url + "&biweekly_preview=UTC")
    assert preview.status_code == 200 and preview.cache_control.no_store
    assert signed_in(rules_app, "user-b").get(url + "&biweekly_preview=UTC").status_code == 403
    assert client.get(url + "&biweekly_preview=invalid-zone").status_code == 400
    for invalid in ({"weekday": True}, {"weekday": 7}, {"hour": 24}, {"starts_on": "2032-03-01"}):
        payload = {"biweekly_spending_schedule": dict(recap.DEFAULT, **invalid)}
        assert client.post(url, json=payload).status_code == 400
    assert not sent and client.get(url).json["user"] == initial
    text = preview.json["message"]
    assert "Feb 23 – Mar 7 · $120.00 spent" in text and "$20.00 (20%) more than Feb 9–22" in text
    assert "Market $120.00" in text and "Produce $40.00" in text
    assert "$100.00 left" in text and "Off track · projected $193.75" in text
    assert client.post(url, json=dict(enabled=True, preferences={"biweekly_spending": True},
                                      biweekly_spending_schedule=recap.DEFAULT)).status_code == 200
    topic = client.get(url).json["user"]["notification_topic"]
    schedules.run_due(rules_app, first)
    assert not accounts.find_user_by_id("user-a")["biweekly_spending_schedule"]["last_sent"]
    schedules.run_due(rules_app, first + timedelta(minutes=5))
    schedules.run_due(rules_app, first + timedelta(minutes=10))
    schedules.run_due(rules_app, first + timedelta(days=7))
    assert sent == [("https://ntfy.sh/" + topic, recap.TITLE, text)] * 2
    schedules.run_due(rules_app, first + timedelta(days=14))
    assert len(sent) == 3 and "Mar 8–21" in sent[-1][2]
    accounts.update_notification_settings("user-a", preferences={"biweekly_spending": False})
    schedules.run_due(rules_app, first + timedelta(days=28))
    assert len(sent) == 3
