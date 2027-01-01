"""Half-year grocery comparisons, delivery dates and private previews."""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from flask import session

from PushShoppingList.services import grocery_budgets, pantry_service as pantry, semiannual_spending as semiannual
from PushShoppingList.services import spending_summaries as schedules, user_account_service as accounts
from test_notification_settings_sync import rules_app, signed_in


def purchase(month, amount, store, category, currency="USD", **flags):
    return dict(month=month, currency=currency, amount=amount, store=store, storeKey=store.lower(),
                items=[dict(amount=amount, category=category)], **flags)


def budget(month, amount, currency="USD"):
    return dict(month=month, currency=currency, overall=amount, categories={})


def test_july_through_december_ranks_only_the_completed_half():
    data = dict(rows=[
        purchase("2025-12", 90000, "Older", "Drinks"),
        purchase("2026-01", 15000, "Old", "Bakery"),
        purchase("2026-06", 25000, "Old", "Dairy"),
        purchase("2026-07", 8000, "Market", "Produce"),
        purchase("2026-08", 5000, "ALDI", "Meat"),
        purchase("2026-09", 3000, "Kroger", "Frozen"),
        purchase("2026-10", 1000, "Costco", "Cereal"),
        purchase("2026-11", 7000, "market", "Meat"),
        purchase("2026-12", 6000, "ALDI", "Produce"),
        purchase("2027-01", 90000, "New", "Snacks"),
    ], missing=[])
    plans = [budget(f"2026-{month:02d}", 6000) for month in range(6, 13)]
    result = semiannual.summary(data, plans, date(2027, 1, 1))
    assert result == semiannual.summary(data, plans, date(2027, 6, 30))
    assert "Jul–Dec 2026 · $300.00 spent" in result
    assert "$100.00 (25%) less than Jan–Jun 2026 ($400.00)" in result
    assert "Within budget 4 of 6 months (67%) · 2 over" in result
    assert "Top stores\n1. Market $150.00\n2. ALDI $110.00\n3. Kroger $30.00" in result
    assert "Top categories\n1. Produce $140.00\n2. Meat $120.00\n3. Frozen $30.00" in result
    assert all(x not in result for x in ("Costco", "Cereal", "New", "Old", "Dairy"))


def test_unpriced_and_unbudgeted_months_do_not_count_as_savings():
    data = dict(rows=[
        purchase("2027-12", 10000, "Market", "Bakery"),
        purchase("2028-01", 500, "Market", "Dairy", partial=True),
        purchase("2028-02", 500, "Market", "Dairy"),
        purchase("2028-03", 1000, "Market", "Meat"),
        purchase("2028-04", 500, "Metro", "Bakery", currency="CAD"),
    ], missing=[dict(month="2028-03", currency="USD")])
    plans = [budget("2028-01", 500), budget("2028-02", None), budget("2028-03", 900),
             budget("2028-04", 500, "CAD"), budget("2028-06", 500)]
    text = semiannual.summary(data, plans, date(2028, 7, 1))
    assert "USD · Jan–Jun 2028 · $20.00 recorded" in text and "Comparison unavailable" in text
    assert "Within budget 0 of 1 month" in text and "2 budgeted months excluded" in text
    assert "CAD · Jan–Jun 2028 · CA$5.00 spent" in text and "Within budget 1 of 1 month" in text
    assert "No priced purchases recorded in Jul–Dec 2027" in text


@pytest.mark.parametrize("month,hour,next_start", [(1, 17, "2028-07-01"), (7, 16, "2029-01-01")])
def test_local_noon_january_and_july_only(month, hour, next_start):
    now = datetime(2028, month, 1, hour, tzinfo=timezone.utc)
    options = dict(semiannual.DEFAULT, timezone="America/New_York")
    record = schedules.make_schedule(semiannual, options, {}, now - timedelta(days=40))
    assert record["starts_on"] == now.date().isoformat()
    assert schedules.make_schedule(semiannual, options, {}, now)["starts_on"] == next_start
    assert schedules.valid_record(semiannual, record)
    for field in ("starts_on", "last_sent"):
        assert not schedules.valid_record(semiannual, {**record, field: "2028-04-01"})
    user = dict(user_id="user-a", notifications_enabled=True, notification_topic="test",
                notification_preferences={"semiannual_spending": True}, semiannual_spending_schedule=record)
    assert schedules.due(semiannual, user, now - timedelta(minutes=1)) is None
    assert schedules.due(semiannual, user, now) == now.date()
    assert schedules.due(semiannual, user, now + timedelta(days=6)) == now.date()
    assert schedules.due(semiannual, user, now + timedelta(days=7)) is None
    assert schedules.due(semiannual, user, now.replace(month=month + 3)) is None


def test_july_push_matches_preview_and_retries_once(rules_app, monkeypatch):
    from PushShoppingList.routes import account_routes

    now = datetime(2032, 7, 1, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(account_routes, "datetime", SimpleNamespace(now=lambda zone: now.astimezone(zone)))
    client = signed_in(rules_app)
    url = "/account/notifications?viewer_user_id=user-a"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        grocery_budgets.save(budget("2032-02", 7000), now.date())
        receipts = [("2031-07-01", "40"), ("2031-12-31", "60"), ("2032-01-01", "20"),
                    ("2032-02-29", "70"), ("2032-06-30", "30"), ("2032-07-01", "500")]
        pantry.save_receipt_history({"receipts": [
            dict(receipt_id=f"r{i}", store_name="Market", purchase_date=day, currency_code="USD",
                 receipt_total=amount, status="added", added_count=1)
            for i, (day, amount) in enumerate(receipts)]})
        pantry.save_pantry_inventory({"items": [dict(
            id="lot", ingredient_name="Apples", store_section="PRODUCE", currency="USD", quantity=1,
            source="receipt", source_receipt_id="r2", purchase_price="20", purchase_quantity=1)]})

    sent = []

    def publish(url, **params):
        sent.append((url, params["headers"]["Title"], params["data"].decode()))
        if len(sent) == 1:
            raise TimeoutError
        return SimpleNamespace(raise_for_status=lambda: None)

    monkeypatch.setattr(accounts.requests, "post", publish)
    initial = client.get(url).json["user"]
    assert not initial["notification_preferences"]["semiannual_spending"]
    preview = client.get(url + "&semiannual_preview=UTC")
    assert preview.status_code == 200 and preview.cache_control.no_store
    assert signed_in(rules_app, "user-b").get(url + "&semiannual_preview=UTC").status_code == 403
    assert client.get(url + "&semiannual_preview=invalid-zone").status_code == 400
    assert not sent and client.get(url).json["user"] == initial
    text = preview.json["message"]
    assert "Jan–Jun 2032 · $120.00 spent" in text and "$20.00 (20%) more than Jul–Dec 2031" in text
    assert "Market $120.00" in text and "Produce $20.00" in text and "Within budget 1 of 1 month" in text

    enabled = client.post(url, json=dict(enabled=True, preferences={"semiannual_spending": True},
                                         semiannual_spending_schedule=semiannual.DEFAULT))
    assert enabled.status_code == 200
    topic = client.get(url).json["user"]["notification_topic"]
    schedules.run_due(rules_app, now)
    assert not accounts.find_user_by_id("user-a")["semiannual_spending_schedule"]["last_sent"]
    schedules.run_due(rules_app, now + timedelta(minutes=5))
    schedules.run_due(rules_app, now + timedelta(days=1))
    assert sent == [("https://ntfy.sh/" + topic, semiannual.TITLE, text)] * 2
    assert accounts.find_user_by_id("user-a")["semiannual_spending_schedule"]["last_sent"] == "2032-07-01"
    accounts.update_notification_settings("user-a", preferences={"semiannual_spending": False})
    schedules.run_due(rules_app, now.replace(year=2033, month=1))
    assert len(sent) == 2
