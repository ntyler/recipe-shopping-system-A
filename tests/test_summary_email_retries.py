"""Retry timing for automatic failure emails is independent of push delivery."""
from datetime import timedelta
import smtplib

import pytest

from PushShoppingList.services import account_data_migration_service as migration
from PushShoppingList.services import email_service as mail
from PushShoppingList.services import spending_summaries as monitor, user_account_service as accounts
from test_custom_failure_alerts import isolated_inbox
from test_custom_push_resend import rejected
from test_custom_push_retries import provider, scheduled
from test_multiple_spending import FIRST, URL, change, client, rules_app, signed_in
from test_summary_email_history import page
from test_summary_email_resend import resend
from test_summary_failure_email import TEST_EMAIL, enable, outbox

KEY = "summary_failure_email_retry"


def configure(client, count, minutes):
    policy = {"count": count, "minutes": minutes}
    result = client.post(URL, json={KEY: policy})
    assert result.status_code == 200
    assert result.json["user"][KEY] == policy


@pytest.fixture
def unavailable(monkeypatch, outbox):
    def reject(config, message):
        outbox.append(message)
        raise smtplib.SMTPDataError(554, b"private server response")

    monkeypatch.setattr(mail, "_send_smtp", reject)
    return outbox


def test_email_retry_settings_are_private_persistent_and_independent_of_push(client, rules_app, outbox):
    default = {"count": 3, "minutes": "increasing"}
    assert client.get(URL).json["user"][KEY] == default
    before, = change(client, scheduled("Daily", 1, 5))
    configure(client, 5, 120)
    other_browser = signed_in(rules_app)
    enable(other_browser)
    current = other_browser.get(URL).json["user"]
    assert current[KEY] == {"count": 5, "minutes": 120}
    assert current["custom_spending_summaries"] == [before]
    user = accounts.find_user_by_id("user-a")
    migration._validate_account_record(user)
    other = signed_in(rules_app, "user-b")
    assert other.post(URL, json={KEY: default}).status_code == 403
    assert other.get(URL.replace("user-a", "user-b")).json["user"][KEY] == default
    assert not outbox


def test_email_retry_policy_rejects_bad_types_and_partial_writes(client, rules_app):
    configure(client, 1, 10)
    valid = {"count": 1, "minutes": 10}
    invalid = [None, [], {}, {"count": 3}, {"minutes": 5}, {**valid, "extra": 1}]
    invalid.extend({**valid, "count": value} for value in (-1, 6, True, 1.0, "1", None))
    invalid.extend({**valid, "minutes": value} for value in (0, 6, 121, "10", True, 10.0, [], None))
    user = accounts.find_user_by_id("user-a")
    for item in invalid:
        response = client.post(URL, json={KEY: item, "preferences": {"summary_failure_email": True}})
        assert response.status_code == 400
        with pytest.raises(migration._AccountShapeError):
            migration._validate_account_record({**user, KEY: item})
    saved = client.get(URL).json["user"]
    assert saved[KEY] == valid and not saved["notification_preferences"]["summary_failure_email"]


@pytest.mark.parametrize("count,minutes,expected", [
    (0, 15, [0]),
    (1, 120, [0, 120]),
    (2, 30, [0, 30, 60]),
    (5, 5, [0, 5, 10, 15, 20, 25]),
    (5, "increasing", [0, 5, 20, 80, 200, 440]),
])
def test_limits_and_spacing_survive_repeated_polling(
        client, rules_app, monkeypatch, unavailable, count, minutes, expected):
    configure(client, count, minutes)
    enable(client)
    change(client, scheduled("Groceries", 0))
    pushes = provider(monkeypatch, rejected())
    for number, minute in enumerate(expected):
        if minute:
            monitor.run_due(rules_app, FIRST + timedelta(minutes=minute - 1))
            assert len(unavailable) == number
        for _ in range(2):
            monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
        assert len(unavailable) == number + 1
    monitor.run_due(rules_app, FIRST + timedelta(hours=12))
    assert len(pushes) == 1 and len(unavailable) == count + 1
    items = page(client)["items"]
    assert [item["retry_number"] for item in items] == list(range(count, -1, -1))
    assert all(item["status"] == "failed" for item in items)


def test_pending_retries_recalculate_from_previous_attempt_without_restarting(
        client, rules_app, monkeypatch, unavailable):
    enable(client)
    change(client, scheduled("Dinner", 0))
    provider(monkeypatch, rejected())
    monitor.run_due(rules_app, FIRST)
    first, = page(client)["items"]
    assert first["next_retry_at"] == (FIRST + timedelta(minutes=5)).isoformat()
    configure(client, 3, 30)
    assert page(client)["items"] == [{**first, "next_retry_at": (FIRST + timedelta(minutes=30)).isoformat()}]
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    assert len(unavailable) == 1
    monitor.run_due(rules_app, FIRST + timedelta(minutes=30))
    configure(client, 2, 10)
    latest, older = page(client)["items"]
    assert latest["next_retry_at"] == (FIRST + timedelta(minutes=40)).isoformat()
    assert older["next_retry_at"] is None
    monitor.run_due(rules_app, FIRST + timedelta(minutes=39))
    assert len(unavailable) == 2
    monitor.run_due(rules_app, FIRST + timedelta(minutes=40))
    assert len(unavailable) == 3
    assert all(item["next_retry_at"] is None for item in page(client)["items"])
    configure(client, 5, 5)
    monitor.run_due(rules_app, FIRST + timedelta(hours=2))
    assert len(unavailable) == 3


def test_turning_off_cancels_pending_retries_but_manual_resend_still_works(
        client, rules_app, monkeypatch, outbox):
    enable(client)
    change(client, scheduled("Market", 0))
    provider(monkeypatch, rejected())
    with monkeypatch.context() as patch:
        patch.setattr(mail, "password_reset_email_configured", lambda: False)
        monitor.run_due(rules_app, FIRST)
    failed, = page(client)["items"]
    configure(client, 0, 5)
    configure(client, 3, 5)
    monitor.run_due(rules_app, FIRST + timedelta(minutes=10))
    assert not outbox
    assert resend(client, failed).status_code == 200
    assert len(outbox) == 1


def test_email_retry_stops_on_success_and_does_not_repeat_tests(client, rules_app, monkeypatch, outbox):
    configure(client, 4, 15)
    enable(client)
    change(client, scheduled("Lunch", 1, 5))
    pushes = provider(monkeypatch, rejected(), rejected())
    def reject(config, message):
        raise ConnectionRefusedError()

    with monkeypatch.context() as patch:
        patch.setattr(mail, "_send_smtp", reject)
        assert client.post(TEST_EMAIL, json={}).status_code == 502
        monitor.run_due(rules_app, FIRST)
        monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    for minute in (19, 20, 35, 65):
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
        assert len(outbox) == int(minute >= 20)
    assert len(pushes) == 2 and len(page(client, "&source=test")["items"]) == 1
    assert len(page(client, "&source=automatic")["items"]) == 2
