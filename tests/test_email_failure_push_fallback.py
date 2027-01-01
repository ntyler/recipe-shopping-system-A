"""Final email about a failed custom summary phone alert, isolated from the delivery chain."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import smtplib
from types import SimpleNamespace

import pytest
import requests

from PushShoppingList.services import account_data_migration_service as migration
from PushShoppingList.services import custom_push_history as history, email_service as mail
from PushShoppingList.services import spending_summaries as monitor, user_account_service as accounts
from test_custom_failure_alerts import isolated_inbox
from test_custom_push_resend import rejected
from test_custom_push_retries import provider
from test_email_failure_push_alerts import alerts
from test_email_failure_push_history import page, start
from test_email_failure_push_resend import failed_alert, resend
from test_email_failure_push_retries import configure
from test_multiple_spending import FIRST, URL, change, client, command, rules_app, signed_in
from test_notification_inbox import save_preferences
from test_summary_email_failure_push import TEST_PHONE
from test_summary_email_history import page as emails
from test_summary_email_resend import reject, resend as resend_email
from test_summary_email_retries import configure as configure_email
from test_summary_failure_email import outbox

KEY = "summary_phone_failure_email"


def enable(client):
    response = client.post(URL, json={"preferences": {KEY: True}})
    assert response.status_code == 200 and response.json["user"]["notification_preferences"][KEY] is True


def pending(client, app, monkeypatch):
    enable(client)
    configure(client, 0, 5)
    summary = start(client)
    calls = provider(monkeypatch, rejected(), rejected())
    with monkeypatch.context() as patch:
        patch.setattr(mail, "_send_smtp", reject)
        patch.setattr(monitor, "_send_phone_failure_emails", lambda *args: None)
        monitor.run_due(app, FIRST)
    item, = history.pending_phone_failure_emails("user-a")
    return item, summary, calls


def test_account_opt_in_no_old_alerts_or_recipient_overrides(client, rules_app, monkeypatch, outbox):
    assert not client.get(URL).json["user"]["notification_preferences"][KEY]
    configure(client, 1, 5)
    failed_alert(client, rules_app, monkeypatch, rejected())
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    assert len(alerts(client)) == 1 and not outbox
    with history._store("user-a") as db:
        db.execute("DROP INDEX pending_phone_failure_emails")
        db.execute("ALTER TABLE email_push_attempts DROP COLUMN fallback_status")
        db.execute("PRAGMA user_version = 10")
    enable(client)
    other = signed_in(rules_app, "user-b")
    assert other.post(URL, json={"preferences": {KEY: True}}).status_code == 403
    assert not other.get(URL.replace("user-a", "user-b")).json["user"]["notification_preferences"][KEY]
    for value in ("yes", 1, {"to": "other@example.test"}):
        assert client.post(URL, json={"preferences": {KEY: value}}).status_code == 400
    migration._validate_account_record(accounts.find_user_by_id("user-a"))
    monitor.run_due(rules_app, FIRST + timedelta(hours=2))
    assert not outbox and len(alerts(client)) == 1


def test_closed_app_sends_one_private_email_after_final_retry(client, rules_app, monkeypatch, outbox):
    enable(client)
    summary = start(client)
    configure_email(client, 1, 5)
    configure(client, 2, 10)
    assert save_preferences(client, summary_email_push_failures=False).json["ok"]
    calls = provider(monkeypatch, *[rejected() for _ in range(4)])
    with monkeypatch.context() as patch:
        patch.setattr(mail, "_send_smtp", reject)
        for minute in (0, 5):
            monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
    assert len(calls) == len(emails(client)["items"]) == 2
    for minute in (14, 15, 24):
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
        assert not outbox
    for minute in (25, 25, 60, 180):
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
    sent, = outbox
    assert str(sent["To"]) == "user-a@example.com" and not sent["Cc"] and not sent["Bcc"]
    assert "Phone alert failed" in str(sent["Subject"])
    body = sent.get_content()
    latest = page(client)["items"][0]
    assert "Saturday market" in body and "2 automatic retries" in body and "HTTP 429" in body
    assert "UTC" in body and "Resend push" in body
    assert (f"https://pantry.example.test/?summary_history={summary['id']}&summary_email_push={latest['id']}"
            "#settingsNotificationsPanel") in body
    for secret in ("private", "SMTP 554", calls[0][0], latest["message"], "secret", "$"):
        assert secret not in body
    assert len(calls) == 4 and len(emails(client)["items"]) == 2 and not alerts(client)


def test_restart_and_two_workers_claim_once_without_replaying_a_manual_failure(
        client, rules_app, monkeypatch, outbox):
    item, _, calls = pending(client, rules_app, monkeypatch)
    monkeypatch.setenv("SHOPPING_APP_ACCOUNT_LINK_BASE_URL", "http://localhost:5083/")
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda _: monitor.run_due(rules_app, FIRST), range(2)))
    sent, = outbox
    assert "Automatic retries were off" in sent.get_content()
    assert "Push history" in sent.get_content() and "localhost" not in sent.get_content()
    assert not history.claim_phone_failure_email("user-a", item["id"], eligible=True)
    assert len(calls) == 2 and len(alerts(client)) == 1
    provider(monkeypatch, rejected())
    assert resend(client, item).status_code == 502
    monitor.run_due(rules_app, FIRST + timedelta(hours=3))
    assert len(outbox) == len(alerts(client)) == 1


@pytest.mark.parametrize("action", [
    KEY, "all_notifications", "summary_failure_email", "summary_email_failure_push",
    "address", "unverified", "resend", "email", "deleted",
])
def test_recheck_queued_email_before_delivery(client, rules_app, monkeypatch, outbox, action):
    item, summary, _ = pending(client, rules_app, monkeypatch)
    if action == "address":
        payload = accounts.load_users()
        accounts.find_user_by_id_in_payload(payload, "user-a")["email"] = "changed@example.test"
        accounts.save_users(payload)
    elif action == "unverified":
        monkeypatch.setattr(accounts, "account_email_verified", lambda user: False)
    elif action == "resend":
        assert resend(client, item).status_code == 200
    elif action == "email":
        assert resend_email(client, emails(client)["items"][0]).status_code == 200
        assert len(outbox) == 1
        outbox.clear()
    elif action == "deleted":
        change(client, command("delete", summary))
    else:
        for state in (False, True):
            assert client.post(URL, json={"preferences": {action: state}}).status_code == 200
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    assert not outbox


@pytest.mark.parametrize("error", [None, requests.ReadTimeout("private")])
def test_recovered_unknown_and_test_push_do_not_send_email(client, rules_app, monkeypatch, outbox, error):
    enable(client)
    configure(client, 1, 5)
    failed_alert(client, rules_app, monkeypatch, error)
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    provider(monkeypatch, rejected())
    assert client.post(TEST_PHONE, json={}).status_code == 502
    monitor.run_due(rules_app, FIRST + timedelta(hours=2))
    assert not outbox


@pytest.mark.parametrize("error,status", [
    (smtplib.SMTPDataError(554, b"private response"), "failed"),
    (smtplib.SMTPServerDisconnected("private response"), "unknown"),
])
def test_mail_failure_never_starts_another_chain(client, rules_app, monkeypatch, outbox, caplog, error, status):
    item, _, calls = pending(client, rules_app, monkeypatch)

    def unavailable(config, message):
        outbox.append(message)
        raise error

    monkeypatch.setattr(mail, "_send_smtp", unavailable)
    for minute in (5, 5, 10, 30, 120, 360):
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
    assert len(calls) == 2 and len(outbox) == len(alerts(client)) == 1
    assert len(emails(client)["items"]) == len(page(client)["items"]) == 1
    assert "private response" not in caplog.text
    with history._store("user-a") as db:
        assert db.execute("SELECT fallback_status FROM email_push_attempts WHERE id = ?", (item["id"],)).fetchone()[0] == status


def test_permanent_rejection_reports_actual_retry_count(client, rules_app, monkeypatch, outbox):
    enable(client)
    denied = requests.HTTPError("private", response=SimpleNamespace(status_code=403))
    failed_alert(client, rules_app, monkeypatch, denied)
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    message, = outbox
    assert "1 automatic retry" in message.get_content() and "HTTP 403" in message.get_content()
