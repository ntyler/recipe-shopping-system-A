"""Account-private email history for custom spending alert attempts."""
from datetime import datetime, timedelta
import smtplib
import sqlite3

from PushShoppingList.services import custom_push_history as history, email_service as mail
from PushShoppingList.services import spending_summaries as monitor
from test_custom_failure_alerts import isolated_inbox
from test_custom_push_resend import rejected
from test_custom_push_retries import provider, scheduled
from test_multiple_spending import FIRST, change, client, command, draft, rules_app, signed_in
from test_summary_failure_email import TEST_EMAIL, enable, outbox

EMAILS = "/account/notifications/summary-failure-email/history?viewer_user_id=user-a"


def page(client, params=""):
    response = client.get(EMAILS + params)
    assert response.status_code == 200 and response.cache_control.private and response.cache_control.no_store
    return response.json


def test_email_snapshots_survive_rename_and_opt_out_then_follow_summary_deletion(
        client, rules_app, monkeypatch, outbox):
    assert not page(client)["items"]
    row, = change(client, scheduled("Friday groceries", 1, 5))
    enable(client)
    provider(monkeypatch, rejected(), rejected())
    monitor.run_due(rules_app, FIRST)
    assert not page(client)["items"]
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    automatic, = page(client)["items"]
    assert automatic["status"] == "accepted" and automatic["retry_number"] == 0
    assert automatic["summary_id"] == row["id"] and automatic["summary_name"] == row["name"]
    assert automatic["recipient"] == "user-a@example.com"
    assert automatic["body"] == outbox[0].get_content()
    assert automatic["subject"] == str(outbox[0]["Subject"])
    assert "HTTP 429" in automatic["body"] and "private ntfy" not in str(automatic)
    start, end = [datetime.fromisoformat(automatic[key]) for key in ("attempted_at", "completed_at")]
    assert start.tzinfo and end.tzinfo and end >= start
    test = client.post(TEST_EMAIL, json={}).json["preview"]
    sample, = page(client, "&source=test")["items"]
    assert sample["summary_id"] is None and sample["body"] == test["body"] and sample["subject"] == test["subject"]
    assert page(client)["items"] == [sample, automatic]
    assert client.post(TEST_EMAIL, json={}).status_code == 429
    changed, = change(client, command("update", row, name="New name", schedule=draft()))
    enable(client, False)
    assert page(client, "&source=automatic")["items"] == [automatic]
    assert page(client, "&source=" + row["id"])["items"] == [automatic]
    assert len(outbox) == 2
    change(client, command("delete", changed))
    assert page(client)["items"] == [sample]


def test_rejection_uncertain_send_and_success_keep_separate_safe_results(
        client, rules_app, monkeypatch, outbox):
    enable(client)
    change(client, scheduled("Produce", 0))
    pushes = provider(monkeypatch, rejected())
    errors = iter([smtplib.SMTPDataError(554, b"private server details"),
                   smtplib.SMTPServerDisconnected("private timeout")])

    def publish(config, message):
        outbox.append(message)
        error = next(errors, None)
        if error:
            raise error

    monkeypatch.setattr(mail, "_send_smtp", publish)
    for minute in (0, 4, 5, 20, 80):
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
    items = page(client)["items"]
    assert len(pushes) == 1 and len(outbox) == len(items) == 3
    assert [(r["status"], r["retry_number"]) for r in items] == [("accepted", 2), ("unknown", 1), ("failed", 0)]
    assert "554" in items[2]["reason"] and "connection" in items[1]["reason"]
    assert "private" not in str(items) and "secret" not in str(items)
    for item, email in zip(items, reversed(outbox)):
        assert item["body"] == email.get_content()
        assert page(client, "&status=" + item["status"])["items"] == [item]


def test_test_email_failure_is_visible_and_invalid_requests_do_not_log_attempts(client, monkeypatch, outbox):
    assert client.post(TEST_EMAIL, json={"to": "someone@example.test"}).status_code == 400
    assert not page(client)["items"]

    def rejected_address(config, message):
        raise smtplib.SMTPRecipientsRefused({"private": (550, "hidden diagnostics")})

    monkeypatch.setattr(mail, "_send_smtp", rejected_address)
    assert client.post(TEST_EMAIL, json={}).status_code == 502
    item, = page(client, "&source=test&status=failed")["items"]
    assert "recipient address" in item["reason"] and "hidden diagnostics" not in str(item)
    assert item["subject"].startswith("[Test]") and "HTTP 503" in item["body"]


def test_email_history_authentication_scope_and_input_validation(client, rules_app, outbox):
    assert client.post(TEST_EMAIL, json={}).status_code == 200
    user_b = signed_in(rules_app, "user-b")
    assert user_b.get(EMAILS).status_code == 403
    assert user_b.get(EMAILS.replace("user-a", "user-b")).json["items"] == []
    assert client.get(EMAILS.split("?")[0]).status_code == 403
    assert rules_app.test_client().get(EMAILS, headers={"Accept": "application/json"}).status_code in (401, 403)
    assert client.get(EMAILS + "&viewer_user_id=user-b").status_code == 403
    for query in ("&before=0", "&before=-1", "&before=9999999999999999999", "&status=delivered"):
        assert client.get(EMAILS + query).status_code == 400
    assert client.get(EMAILS + "&source=missing").status_code == 404


def test_older_emails_have_a_stable_cursor_across_new_sends(client, outbox):
    for i in range(history.PAGE_SIZE + 1):
        assert mail.send_summary_failure_email(
            {"user_id":"user-a", "email":"user-a@example.com"}, name=f"Example {i}", failed_at="today",
            retries=0, reason="Sample", summary_id=None, attempt_id=None, test=True)["ok"]
    first = page(client)
    assert len(first["items"]) == history.PAGE_SIZE
    assert client.post(TEST_EMAIL, json={}).status_code == 200
    last = page(client, "&before=" + str(first["next_before"]))
    assert last["next_before"] is None and len(last["items"]) == 1
    assert last["items"][0]["summary_name"] == "Example 0"


def test_version_three_log_upgrades_without_fabricating_old_mail(client, outbox):
    with history._store("user-a") as db:
        db.execute("DROP TABLE email_attempts")
        db.execute("PRAGMA user_version = 3")
        db.execute("""INSERT INTO attempts(summary_id, attempted_at, kind, title, message, email_tries)
                      VALUES ('example', ?, 'scheduled', 'Title', 'Old notification', 2)""", (FIRST.isoformat(),))
    assert page(client)["items"] == []
    assert client.post(TEST_EMAIL, json={}).status_code == 200
    assert len(page(client)["items"]) == 1
    assert history.page("user-a", "example")["items"][0]["message"] == "Old notification"


def test_storage_outage_does_not_retry_or_prevent_email(client, monkeypatch, outbox):
    def unavailable(uid):
        raise sqlite3.OperationalError("private log path")

    with history._store("user-a"):
        pass
    monkeypatch.setattr(history, "_store", unavailable)
    assert client.post(TEST_EMAIL, json={}).status_code == 200
    assert len(outbox) == 1
    response = client.get(EMAILS)
    assert response.status_code == 503 and "private log path" not in str(response.json)
