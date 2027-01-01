"""Phone alerts for final automatic summary email failures use the account's existing topic."""
from datetime import timedelta
import smtplib

import pytest
import requests

from PushShoppingList.services import custom_push_history as history, email_service as mail
from PushShoppingList.services import spending_summaries as monitor, user_account_service as accounts
from test_custom_failure_alerts import isolated_inbox
from test_custom_push_resend import rejected
from test_custom_push_retries import provider, scheduled
from test_multiple_spending import FIRST, URL, change, client, command, migration, rules_app, signed_in
from test_summary_email_alerts import alerts
from test_summary_email_history import page
from test_summary_email_resend import failed_email, reject, resend
from test_summary_email_retries import configure, unavailable
from test_summary_failure_email import TEST_EMAIL, enable, outbox

KEY = "summary_email_failure_push"


def opt_in(client, value=True):
    response = client.post(URL, json={"preferences": {KEY: value}})
    assert response.status_code == 200
    assert response.json["user"]["notification_preferences"][KEY] is value


def test_opt_in_is_private_and_never_backfills_existing_failures(client, rules_app, monkeypatch, outbox):
    assert client.get(URL).json["user"]["notification_preferences"][KEY] is False
    configure(client, 0, 5)
    first, _, calls = failed_email(client, rules_app, monkeypatch)
    with history._store("user-a") as db:
        db.execute("DROP TABLE email_failure_pushes")
        db.execute("PRAGMA user_version = 6")
    opt_in(client)
    assert signed_in(rules_app).get(URL).json["user"]["notification_preferences"][KEY] is True
    assert signed_in(rules_app, "user-b").post(URL, json={"preferences": {KEY: False}}).status_code == 403
    assert client.post(URL, json={"preferences": {KEY: "yes"}}).status_code == 400
    migration._validate_account_record(accounts.find_user_by_id("user-a"))
    monitor.run_due(rules_app, FIRST + timedelta(hours=1))
    assert len(calls) == 1 and alerts(client)[0]["email_id"] == first["id"]


def test_one_private_phone_alert_after_last_retry_without_opening_app(client, rules_app, monkeypatch, unavailable):
    enable(client)
    opt_in(client)
    configure(client, 2, 10)
    change(client, scheduled("March café", 0))
    calls = provider(monkeypatch, rejected())
    for minute in (0, 9, 10, 19):
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
        assert len(calls) == 1
    for minute in (20, 20, 21, 120):
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
    original, phone = calls
    assert original[0] == phone[0] and len(unavailable) == 3
    assert phone[1]["headers"]["Title"] == "AI Pantry | Summary email failed"
    body = phone[1]["data"].decode()
    assert "March café" in body and "3 attempts" in body and "SMTP 554" in body and "Email history" in body
    for private in ("user-a@example.com", "private server response", "pantry.example.test", "ntfy.sh", "$"):
        assert private not in body
    assert len(alerts(client)) == 1 and len(page(client)["items"]) == 3
    assert client.post(TEST_EMAIL, json={}).status_code == 502
    assert resend(client, {"id": alerts(client)[0]["email_id"]}).status_code == 502
    monitor.run_due(rules_app, FIRST + timedelta(hours=3))
    assert len(calls) == 2


def test_queued_failure_survives_monitor_restart_and_can_only_be_claimed_once(
        client, rules_app, monkeypatch, outbox):
    enable(client)
    opt_in(client)
    configure(client, 0, 5)
    change(client, scheduled("Weekly shop", 0))
    calls = provider(monkeypatch, rejected())
    with monkeypatch.context() as patch:
        patch.setattr(mail, "_send_smtp", reject)
        patch.setattr(monitor, "_send_email_failure_pushes", lambda *args: None)
        monitor.run_due(rules_app, FIRST)
    assert len(calls) == 1
    pending, = history.due_email_failure_pushes("user-a", FIRST)
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    assert len(calls) == 2 and len(page(client)["items"]) == 1
    assert not history.claim_email_failure_push("user-a", pending)


def test_recovered_and_uncertain_emails_do_not_push(client, rules_app, monkeypatch, outbox):
    opt_in(client)
    configure(client, 1, 5)
    _, _, calls = failed_email(client, rules_app, monkeypatch)
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    assert len(outbox) == len(calls) == 1

    def disconnected(config, message):
        raise smtplib.SMTPServerDisconnected("unconfirmed")

    monkeypatch.setattr(mail, "_send_smtp", disconnected)
    calls = provider(monkeypatch, rejected())
    for minute in (0, 5, 20):
        monitor.run_due(rules_app, FIRST + timedelta(days=3, minutes=minute))
    assert page(client)["items"][0]["status"] == "unknown" and len(calls) == 1


@pytest.mark.parametrize("failure,expected", [
    (requests.ReadTimeout(), 2), (rejected(), 4), (requests.ConnectTimeout(), 4),
])
def test_phone_outage_is_bounded_and_never_restarts_mail(
        client, rules_app, monkeypatch, unavailable, failure, expected):
    enable(client)
    opt_in(client)
    configure(client, 0, 5)
    change(client, scheduled("Daily", 0))
    calls = provider(monkeypatch, rejected(), failure, rejected(), rejected())
    for minute in (0, 4):
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
        assert len(calls) == 2
    assert "1 attempt." in calls[1][1]["data"].decode()
    for minute in (5, 19):
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
        assert len(calls) == min(3, expected)
    for minute in (20, 20, 60):
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
    assert len(calls) == expected and len(unavailable) == len(alerts(client)) == 1


@pytest.mark.parametrize("action", ["opt_out", "disable_push", "pause", "resend", "delete", "recover"])
def test_recheck_pending_alert_before_retry(client, rules_app, monkeypatch, outbox, action):
    enable(client)
    opt_in(client)
    configure(client, 0, 5)
    summary, = change(client, scheduled("Shopping", 0))
    calls = provider(monkeypatch, rejected(), rejected())
    with monkeypatch.context() as patch:
        patch.setattr(mail, "_send_smtp", reject)
        monitor.run_due(rules_app, FIRST)
    assert len(calls) == 2
    if action == "resend":
        assert resend(client, page(client)["items"][0]).status_code == 200
    elif action == "delete":
        change(client, command("delete", summary))
    elif action != "recover":
        for state in (False, True):
            key = KEY if action == "opt_out" else "all_notifications"
            update = {"enabled": state} if action == "disable_push" else {"preferences": {key: state}}
            assert client.post(URL, json=update).status_code == 200
    for minute in (5, 25):
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
    if action == "recover":
        assert len(calls) == 3 and calls[1] == calls[2]
    else:
        assert len(calls) == 2
