"""Account history for the final email after a spending summary's phone alert fails."""
from datetime import datetime, timedelta
import smtplib
import sqlite3

import pytest

from PushShoppingList.services import custom_push_history as history, email_service as mail
from PushShoppingList.services import spending_summaries as monitor
from test_custom_failure_alerts import isolated_inbox
from test_email_failure_push_fallback import KEY, pending
from test_email_failure_push_history import page as pushes
from test_multiple_spending import FIRST, URL, change, client, command, draft, rules_app, signed_in
from test_phone_failure_email_sample import TEST
from test_summary_email_history import page as emails
from test_summary_failure_email import outbox

HISTORY = "/account/notifications/summary-phone-failure-email/history?viewer_user_id=user-a"


def page(client, query=""):
    response = client.get(HISTORY + query)
    assert response.status_code == 200 and response.cache_control.private and response.cache_control.no_store
    return response.json


def test_snapshot_preserves_sent_copy_through_rename_and_opt_out(client, rules_app, monkeypatch, outbox):
    _, summary, calls = pending(client, rules_app, monkeypatch)
    assert page(client)["items"] == []
    monitor.run_due(rules_app, FIRST)
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    sent, = outbox
    row, = page(client, "&source=" + summary["id"])["items"]
    assert row["summary_name"] == summary["name"] and row["summary_id"] == summary["id"]
    assert row["recipient"] == str(sent["To"]) == "user-a@example.com"
    assert row["subject"] == str(sent["Subject"]) and row["body"] == sent.get_content()
    assert row["status"] == "accepted" and not row["reason"]
    start, end = (datetime.fromisoformat(row[key]) for key in ("attempted_at", "completed_at"))
    assert start.tzinfo and end.tzinfo and start <= end
    assert len(calls) == 2 and len(emails(client)["items"]) == len(pushes(client)["items"]) == 1

    sample = client.post(TEST, json={}).json["preview"]
    test, = page(client, "&source=test")["items"]
    assert test["summary_id"] is None
    assert {"subject": test["subject"], "body": test["body"]} == sample
    renamed, = change(client, command("update", summary, name="New name", schedule=draft()))
    assert client.post(URL, json={"preferences": {KEY: False}}).status_code == 200
    assert page(client, "&source=automatic&status=accepted")["items"] == [row]
    assert page(client)["items"] == [test, row]
    change(client, command("delete", renamed))
    assert page(client)["items"] == [test]


@pytest.mark.parametrize("error,status,reason", [
    (smtplib.SMTPDataError(554, b"private details"), "failed", "SMTP 554"),
    (smtplib.SMTPServerDisconnected("private details"), "unknown", "connection ended"),
])
@pytest.mark.parametrize("test", [False, True])
def test_failed_and_uncertain_attempts_are_private_and_never_replayed(
        client, rules_app, monkeypatch, outbox, error, status, reason, test):
    if not test:
        pending(client, rules_app, monkeypatch)

    def reject(config, message):
        outbox.append(message)
        raise error

    monkeypatch.setattr(mail, "_send_smtp", reject)
    if test:
        assert client.post(TEST, json={"to": "other@example.test"}).status_code == 400
        assert client.post(TEST, json={}).status_code == 502
        assert client.post(TEST, json={}).status_code == 429
    monitor.run_due(rules_app, FIRST)
    monitor.run_due(rules_app, FIRST + timedelta(hours=2))
    sent, = outbox
    row, = page(client)["items"]
    assert row["body"] == sent.get_content() and row["status"] == status
    assert bool(row["summary_id"]) != test and row["completed_at"]
    assert reason in row["reason"] and "private details" not in str(row)
    assert page(client, "&status=" + status)["items"] == [row]
    assert not page(client, "&status=accepted")["items"]


@pytest.mark.parametrize("previous", ["accepted", "failed", "unknown", "cancelled"])
def test_earlier_outcomes_do_not_invent_message_or_time(client, rules_app, monkeypatch, outbox, previous):
    item, _, calls = pending(client, rules_app, monkeypatch)
    with history._store("user-a") as db:
        db.execute("DROP TABLE phone_failure_emails")
        db.execute("UPDATE email_push_attempts SET fallback_status = ? WHERE id = ?", (previous, item["id"]))
        db.execute("PRAGMA user_version = 11")
    rows = page(client)["items"]
    if previous == "cancelled":
        assert rows == []
    else:
        old, = rows
        assert old["status"] == previous and old["summary_name"] == item["summary_name"]
        assert all(old[key] is None for key in ("attempted_at", "completed_at", "subject", "body"))
    monitor.run_due(rules_app, FIRST)
    assert not outbox and len(calls) == 2 and page(client)["items"] == rows


def test_private_history_requires_matching_account_and_valid_filters(client, rules_app, outbox):
    assert client.post(TEST, json={}).status_code == 200
    other = signed_in(rules_app, "user-b")
    assert other.get(HISTORY).status_code == 403
    assert other.get(HISTORY.replace("user-a", "user-b")).json["items"] == []
    assert rules_app.test_client().get(HISTORY, headers={"Accept": "application/json"}).status_code in (401, 403)
    assert client.get(HISTORY.split("?")[0]).status_code == 403
    assert client.get(HISTORY + "&viewer_user_id=user-b").status_code == 403
    assert client.get(HISTORY + "&source=missing").status_code == 404
    for query in ("&status=delivered", "&before=0", "&before=-2", "&before=9999999999999999999"):
        assert client.get(HISTORY + query).status_code == 400
    assert len(outbox) == 1


def test_cursor_stays_stable_and_interrupted_send_is_unconfirmed(client):
    for i in range(history.PAGE_SIZE + 1):
        row = history.start_phone_failure_email("user-a", None, "Test", "a@example.com", "Subject", str(i))
        history.finish_phone_failure_email("user-a", None, row, "accepted", "")
    first = page(client)
    assert len(first["items"]) == history.PAGE_SIZE
    history.start_phone_failure_email("user-a", None, "Test", "a@example.com", "Subject", "New")
    latest, = page(client, "&status=unknown")["items"]
    assert latest["body"] == "New" and latest["attempted_at"] and latest["completed_at"] is None
    last = page(client, "&before=" + str(first["next_before"]))
    assert last["next_before"] is None and [item["body"] for item in last["items"]] == ["0"]


def test_unavailable_history_does_not_block_test_or_leak_details(client, monkeypatch, outbox):
    with history._store("user-a"):
        pass

    def unavailable(uid):
        raise sqlite3.OperationalError("private path")

    monkeypatch.setattr(history, "_store", unavailable)
    assert client.post(TEST, json={}).status_code == 200 and len(outbox) == 1
    response = client.get(HISTORY)
    assert response.status_code == 503 and "private path" not in str(response.json)
