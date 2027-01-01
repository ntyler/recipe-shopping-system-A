"""Private push history for custom spending summary email failures."""
from datetime import datetime, timedelta
import sqlite3

import pytest
import requests

from PushShoppingList.services import custom_push_history as history, email_service as mail
from PushShoppingList.services import spending_summaries as monitor
from test_custom_failure_alerts import isolated_inbox
from test_custom_push_resend import rejected
from test_custom_push_retries import provider, scheduled
from test_multiple_spending import FIRST, change, client, command, draft, rules_app, signed_in
from test_summary_email_failure_push import TEST_PHONE, opt_in
from test_summary_email_history import page as email_page
from test_summary_email_resend import reject, resend
from test_summary_email_retries import configure, unavailable
from test_summary_failure_email import enable, outbox

PUSHES = "/account/notifications/summary-failure-email/push-history?viewer_user_id=user-a"


def page(client, params=""):
    response = client.get(PUSHES + params)
    assert response.status_code == 200 and response.cache_control.private and response.cache_control.no_store
    return response.json


def start(client):
    enable(client)
    opt_in(client)
    configure(client, 0, 5)
    summary, = change(client, scheduled("Saturday market", 0))
    return summary


def test_snapshot_of_each_alert_retry_and_test_survives_rename_and_opt_out(
        client, rules_app, monkeypatch, unavailable):
    summary = start(client)
    calls = provider(monkeypatch, rejected(), rejected(), requests.ConnectTimeout("private"), None)
    monitor.run_due(rules_app, FIRST)
    first, = page(client)["items"]
    assert first["status"] == "failed" and "HTTP 429" in first["reason"]
    assert datetime.fromisoformat(first["next_retry_at"]) == FIRST + timedelta(minutes=5)
    for minute in (5, 5, 20, 40):
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
    rows = page(client, "&source=" + summary["id"])["items"]
    assert [row["retry_number"] for row in rows] == [2, 1, 0]
    assert len(calls) == 4 and len(unavailable) == 1
    assert [row["status"] for row in rows] == ["accepted", "failed", "failed"]
    assert "connect" in rows[1]["reason"]
    for row, (_, sent) in zip(reversed(rows), calls[1:]):
        assert row["title"] == sent["headers"]["Title"] and row["message"] == sent["data"].decode()
        assert row["summary_name"] == summary["name"] and row["summary_id"] == summary["id"]
        assert not row["next_retry_at"]
        start_time, end_time = [datetime.fromisoformat(row[k]) for k in ("attempted_at", "completed_at")]
        assert start_time.tzinfo and end_time.tzinfo and end_time >= start_time
    for sensitive in ("user-a@", "recipient", "private", "ntfy.sh/", "pantry.example.test", "shopping-user-"):
        assert sensitive not in str(rows)
    assert page(client, "&status=failed")["items"] == rows[1:]
    assert page(client, "&status=accepted")["items"] == rows[:1]
    sample = client.post(TEST_PHONE, json={}).json["preview"]
    test, = page(client, "&source=test")["items"]
    assert test["summary_id"] is None and test["title"] == sample["title"] and test["message"] == sample["message"]
    renamed, = change(client, command("update", summary, name="New name", schedule=draft()))
    opt_in(client, False)
    assert page(client, "&source=automatic")["items"] == rows
    assert page(client)["items"] == [test, *rows]
    change(client, command("delete", renamed))
    assert page(client)["items"] == [test]


@pytest.mark.parametrize("error,expected", [(rejected(), "failed"), (requests.ReadTimeout("private"), "unknown")])
def test_failed_or_uncertain_test_is_recorded_but_throttled_and_invalid_requests_are_not(
        client, rules_app, monkeypatch, error, expected):
    calls = provider(monkeypatch, error)
    assert client.post(TEST_PHONE, json={"topic": "other"}).status_code == 400
    assert client.post(TEST_PHONE, json={}).status_code == 502
    assert client.post(TEST_PHONE, json={}).status_code == 429
    item, = page(client, "&status=" + expected)["items"]
    assert item["reason"] and "private" not in str(item)
    assert item["message"] == calls[0][1]["data"].decode() and item["title"].startswith("[Test]")
    assert not item["next_retry_at"] and not email_page(client)["items"] and len(calls) == 1


def test_manual_email_resend_cancels_retry_but_retains_phone_attempt(client, rules_app, monkeypatch, outbox):
    start(client)
    calls = provider(monkeypatch, rejected(), rejected())
    with monkeypatch.context() as patch:
        patch.setattr(mail, "_send_smtp", reject)
        monitor.run_due(rules_app, FIRST)
    row, = page(client)["items"]
    assert row["next_retry_at"]
    assert resend(client, email_page(client)["items"][0]).status_code == 200
    monitor.run_due(rules_app, FIRST + timedelta(minutes=10))
    assert page(client)["items"] == [dict(row, next_retry_at=None, email_outdated=True)] and len(calls) == 2


def test_history_requires_matching_account_and_valid_filters(client, rules_app, monkeypatch):
    calls = provider(monkeypatch)
    assert client.post(TEST_PHONE, json={}).status_code == 200
    assert client.get(PUSHES.split("?")[0]).status_code == 403
    assert signed_in(rules_app, "user-b").get(PUSHES).status_code == 403
    assert signed_in(rules_app, "user-b").get(PUSHES.replace("user-a", "user-b")).json["items"] == []
    assert rules_app.test_client().get(PUSHES, headers={"Accept": "application/json"}).status_code in (401, 403)
    assert client.get(PUSHES + "&source=missing").status_code == 404
    for params in ("&status=other", "&before=-1", "&before=abc", "&before=999999999999999999999"):
        assert client.get(PUSHES + params).status_code == 400
    assert len(calls) == 1


def test_upgrade_never_backfills_and_older_pages_stay_stable(client):
    with history._store("user-a") as db:
        db.execute("DROP TABLE email_push_attempts")
        db.execute("PRAGMA user_version = 7")
    assert not page(client)["items"]
    for i in range(history.PAGE_SIZE + 1):
        with history.email_push_attempt("user-a", "Sample", "Title", str(i)):
            pass
    first = page(client)
    assert len(first["items"]) == history.PAGE_SIZE
    with history.email_push_attempt("user-a", "Sample", "New", "Latest"):
        latest, = page(client, "&status=unknown")["items"]
        assert latest["completed_at"] is None
    last = page(client, "&before=" + str(first["next_before"]))
    assert last["next_before"] is None and [i["message"] for i in last["items"]] == ["0"]


def test_storage_outage_does_not_block_or_duplicate_a_push(client, monkeypatch):
    calls = provider(monkeypatch)
    with history._store("user-a"):
        pass

    def offline(uid):
        raise sqlite3.OperationalError("private path")

    monkeypatch.setattr(history, "_store", offline)
    assert client.post(TEST_PHONE, json={}).status_code == 200 and len(calls) == 1
    result = client.get(PUSHES)
    assert result.status_code == 503 and "private" not in str(result.json)
