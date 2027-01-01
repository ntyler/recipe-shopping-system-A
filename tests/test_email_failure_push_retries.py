"""Independent retry policy for phone alerts about failed summary emails."""
from datetime import timedelta
from types import SimpleNamespace

import pytest
import requests

from PushShoppingList.services import account_data_migration_service as migration
from PushShoppingList.services import spending_summaries as monitor, user_account_service as accounts
from test_custom_failure_alerts import isolated_inbox
from test_custom_push_resend import rejected
from test_custom_push_retries import provider
from test_email_failure_push_history import page, start
from test_email_failure_push_resend import failed_alert, resend
from test_multiple_spending import FIRST, URL, client, rules_app, signed_in
from test_summary_email_history import page as emails
from test_summary_email_retries import unavailable
from test_summary_failure_email import outbox

KEY = "summary_email_failure_push_retry"


def configure(client, count, minutes):
    policy = {"count": count, "minutes": minutes}
    response = client.post(URL, json={KEY: policy})
    assert response.status_code == 200 and response.json["user"][KEY] == policy


def test_settings_are_independent_and_account_scoped(client, rules_app):
    default = {"count": 2, "minutes": "increasing"}
    assert client.get(URL).json["user"][KEY] == default
    start(client)
    before = client.get(URL).json["user"]
    configure(client, 5, 120)
    saved = signed_in(rules_app).get(URL).json["user"]
    assert saved[KEY] == {"count": 5, "minutes": 120}
    for field in ("summary_failure_email_retry", "notification_preferences", "custom_spending_summaries"):
        assert saved[field] == before[field]
    migration._validate_account_record(accounts.find_user_by_id("user-a"))
    other = signed_in(rules_app, "user-b")
    assert other.post(URL, json={KEY: default}).status_code == 403
    assert other.get(URL.replace("user-a", "user-b")).json["user"][KEY] == default


def test_invalid_policy_rejects_whole_settings_change(client):
    configure(client, 1, 10)
    valid = {"count": 1, "minutes": 10}
    invalid = [None, [], {}, {"count": 3}, {"minutes": 5}, {**valid, "unknown": 1}]
    invalid += [{**valid, "count": n} for n in (-1, 6, True, 1.0, "1", None)]
    invalid += [{**valid, "minutes": m} for m in (0, 3, 121, True, "10", 10.0, None, [])]
    user = accounts.find_user_by_id("user-a")
    for policy in invalid:
        response = client.post(URL, json={KEY: policy, "preferences": {"summary_email_failure_push": True}})
        assert response.status_code == 400
        with pytest.raises(migration._AccountShapeError):
            migration._validate_account_record({**user, KEY: policy})
    saved = client.get(URL).json["user"]
    assert saved[KEY] == valid and not saved["notification_preferences"]["summary_email_failure_push"]


@pytest.mark.parametrize("count,minutes,expected", [
    (0, 10, [0]),
    (1, 120, [0, 120]),
    (3, 30, [0, 30, 60, 90]),
    (5, 5, [0, 5, 10, 15, 20, 25]),
    (5, "increasing", [0, 5, 20, 80, 200, 440]),
])
def test_persisted_retry_limit_and_waits(client, rules_app, monkeypatch, unavailable, count, minutes, expected):
    start(client)
    configure(client, count, minutes)
    calls = provider(monkeypatch, *[rejected() for _ in range(10)])
    for index, minute in enumerate(expected):
        if index:
            monitor.run_due(rules_app, FIRST + timedelta(minutes=minute - 1))
            assert len(calls) == index + 1
        for _ in range(2):
            monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
        assert len(calls) == index + 2
        next_due = (FIRST + timedelta(minutes=expected[index + 1])).isoformat() if index < count else None
        assert page(client)["items"][0]["next_retry_at"] == next_due
    monitor.run_due(rules_app, FIRST + timedelta(hours=12))
    assert len(calls) == count + 2 and all(call == calls[1] for call in calls[1:])
    assert [row["retry_number"] for row in page(client)["items"]] == list(range(count, -1, -1))
    assert len(unavailable) == len(emails(client)["items"]) == 1


def test_edits_retime_from_last_attempt_without_replaying_finished_alerts(client, rules_app, monkeypatch, unavailable):
    start(client)
    calls = provider(monkeypatch, rejected(), rejected(), rejected(), rejected())
    monitor.run_due(rules_app, FIRST)
    configure(client, 4, 30)
    assert page(client)["items"][0]["next_retry_at"] == (FIRST + timedelta(minutes=30)).isoformat()
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    assert len(calls) == 2
    monitor.run_due(rules_app, FIRST + timedelta(minutes=30))
    configure(client, 2, 10)
    assert page(client)["items"][0]["next_retry_at"] == (FIRST + timedelta(minutes=40)).isoformat()
    monitor.run_due(rules_app, FIRST + timedelta(minutes=39))
    assert len(calls) == 3
    monitor.run_due(rules_app, FIRST + timedelta(minutes=40))
    configure(client, 5, 5)
    monitor.run_due(rules_app, FIRST + timedelta(hours=2))
    assert len(calls) == 4 and not any(item["next_retry_at"] for item in page(client)["items"])


def test_off_cancels_pending_but_manual_resend_still_works(client, rules_app, monkeypatch, outbox):
    row, _, calls = failed_alert(client, rules_app, monkeypatch)
    configure(client, 0, "increasing")
    configure(client, 5, 10)
    monitor.run_due(rules_app, FIRST + timedelta(hours=2))
    assert len(calls) == 2 and not page(client)["items"][0]["next_retry_at"]
    assert resend(client, row).status_code == 200 and calls[1] == calls[2]


@pytest.mark.parametrize("failure", [
    requests.ReadTimeout("private"), requests.HTTPError(response=SimpleNamespace(status_code=403)),
])
def test_nonretryable_push_stops_even_at_maximum(client, rules_app, monkeypatch, unavailable, failure):
    start(client)
    configure(client, 5, 5)
    calls = provider(monkeypatch, rejected(), failure)
    for minute in (0, 5, 60):
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
    assert len(calls) == 2 and page(client)["items"][0]["next_retry_at"] is None


def test_policy_saved_during_automatic_and_manual_sends_is_honored(client, rules_app, monkeypatch, unavailable):
    start(client)
    calls = provider(monkeypatch, rejected(), rejected(), rejected())
    send = accounts._publish_push

    def edit_during_send(*args):
        if args[3] == "warning":
            policy = {"count": 3, "minutes": 30} if len(calls) == 1 else {"count": 0, "minutes": 5}
            assert accounts.update_notification_settings("user-a", **{KEY: policy})["ok"]
        send(*args)

    monkeypatch.setattr(accounts, "_publish_push", edit_during_send)
    monitor.run_due(rules_app, FIRST)
    row, = page(client)["items"]
    assert row["next_retry_at"] == (FIRST + timedelta(minutes=30)).isoformat()
    assert resend(client, row).status_code == 502
    assert not page(client)["items"][0]["next_retry_at"]
    monitor.run_due(rules_app, FIRST + timedelta(hours=2))
    assert len(calls) == 3
