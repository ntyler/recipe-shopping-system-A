"""In-app alerts cover exhausted automatic emails independently of the original push."""
from datetime import timedelta
import json
from pathlib import Path
import smtplib
import sqlite3

from PushShoppingList.services import custom_push_history as history, email_service as mail
from PushShoppingList.services import spending_summaries as monitor, user_account_service as accounts
from test_custom_failure_alerts import alerts as push_alerts, isolated_inbox
from test_custom_push_resend import rejected
from test_custom_push_retries import provider
from test_ingredient_image_lightbox import run_browser
from test_multiple_spending import FIRST, change, client, command, draft, rules_app, signed_in
from test_notification_inbox import inbox, mark, save_preferences
from test_summary_email_history import page
from test_summary_email_resend import failed_email, reject, resend
from test_summary_email_retries import configure
from test_summary_failure_email import TEST_EMAIL, outbox

FILTER = "&topic=summary_email_failures"


def alerts(client):
    return inbox(client, FILTER)["items"]


def test_only_final_failure_appears_and_acceptance_clears_it(client, rules_app, monkeypatch, outbox):
    configure(client, 2, 10)
    first, summary, pushes = failed_email(client, rules_app, monkeypatch)
    assert not alerts(client)
    with monkeypatch.context() as patch:
        patch.setattr(mail, "_send_smtp", reject)
        for minute in (10, 19):
            monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
            assert not alerts(client)
        for minute in (20, 20, 40):
            monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
    data = inbox(client, FILTER)
    alert, = data["items"]
    assert alert in data["drawer"] and alert in data["recent"]
    assert alert["unread"] and alert["id"] in data["unread_ids"] and alert["can_resend"]
    assert alert["title"] == first["summary_name"] and alert["summary_id"] == summary["id"]
    assert "2 retries" in alert["reference"] and "SMTP 554" in alert["subject"]
    assert alert["email_id"] == page(client)["items"][0]["id"]
    for private in (first["recipient"], first["body"], "private server response", "pantry.example.test"):
        assert private not in str(data)
    assert not alerts(signed_in(rules_app, "user-b"))
    assert mark(client, data, [alert["id"]]).status_code == 200
    assert not alerts(client)[0]["unread"]
    assert resend(client, first).status_code == 409
    assert resend(client, {"id": alert["email_id"]}).status_code == 200
    assert not alerts(client) and len(push_alerts(client)) == len(pushes) == len(outbox) == 1
    assert outbox[0].get_content() == first["body"]


def test_failed_manual_resend_updates_one_alert_without_resetting_read_state(client, rules_app, monkeypatch, outbox):
    configure(client, 0, 15)
    failed, _, _ = failed_email(client, rules_app, monkeypatch)
    original, = alerts(client)
    assert "retries off" in original["reference"]
    assert mark(client, inbox(client), [original["id"]]).status_code == 200

    def denied(config, message):
        raise smtplib.SMTPDataError(550, b"hidden reply")

    def lost(config, message):
        raise smtplib.SMTPServerDisconnected("hidden timeout")

    monkeypatch.setattr(mail, "_send_smtp", denied)
    assert resend(client, failed).status_code == 502
    updated, = alerts(client)
    assert updated["id"] == original["id"] and not updated["unread"]
    assert updated["email_id"] != failed["id"] and updated["can_resend"]
    assert "550" in updated["subject"] and "hidden" not in updated["subject"]
    monkeypatch.setattr(mail, "_send_smtp", lost)
    assert resend(client, {"id": updated["email_id"]}).status_code == 502
    uncertain, = alerts(client)
    assert not uncertain["can_resend"] and "unconfirmed" in uncertain["subject"]
    assert uncertain["id"] == original["id"] and "hidden" not in str(uncertain)


def test_automatic_recovery_and_unconfirmed_delivery_do_not_report_a_failure(client, rules_app, monkeypatch, outbox):
    configure(client, 1, 5)
    failed_email(client, rules_app, monkeypatch)
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    assert len(outbox) == 1 and not alerts(client)

    def lost(config, message):
        raise smtplib.SMTPServerDisconnected("private details")

    provider(monkeypatch, rejected())
    monkeypatch.setattr(mail, "_send_smtp", lost)
    for minute in (0, 5):
        monitor.run_due(rules_app, FIRST + timedelta(days=3, minutes=minute))
    assert page(client)["items"][0]["status"] == "unknown"
    assert not alerts(client)


def test_cancelled_retries_and_failed_samples_do_not_raise_alerts(client, rules_app, monkeypatch, outbox):
    failed_email(client, rules_app, monkeypatch)
    configure(client, 0, 5)
    monkeypatch.setattr(mail, "_send_smtp", reject)
    assert client.post(TEST_EMAIL, json={}).status_code == 502
    monitor.run_due(rules_app, FIRST + timedelta(minutes=10))
    assert not alerts(client) and len(page(client)["items"]) == 2


def test_email_alert_gates_privacy_rename_and_deletion(client, rules_app, monkeypatch, outbox):
    configure(client, 0, 5)
    failed, summary, _ = failed_email(client, rules_app, monkeypatch)
    assert save_preferences(client, spending_summary_failures=False).json["ok"]
    assert not push_alerts(client) and len(alerts(client)) == 1
    assert save_preferences(client, summary_email_failures=False).json["ok"]
    assert not alerts(client)
    assert save_preferences(client, summary_email_failures=True).json["ok"]
    accounts.update_notification_settings("user-a", preferences={"all_notifications": False})
    assert not alerts(client)
    accounts.update_notification_settings("user-a", preferences={"all_notifications": True})
    renamed, = change(client, command("update", summary, name="Renamed", schedule=draft()))
    assert alerts(client)[0]["title"] == failed["summary_name"]
    with history._store("user-a") as db:
        db.execute("UPDATE email_attempts SET recipient='another@example.test'")
    alert, = alerts(client)
    assert not alert["can_resend"] and "another@example.test" not in str(alert)
    change(client, command("delete", renamed))
    assert not alerts(client)


def test_unavailable_email_history_does_not_break_other_inbox_topics(client, rules_app, monkeypatch, outbox):
    failed_email(client, rules_app, monkeypatch)

    def unavailable(*args):
        raise sqlite3.OperationalError("private database path")

    monkeypatch.setattr(history, "exhausted_emails", unavailable)
    assert len(push_alerts(client)) == 1 and not alerts(client)


def test_open_exact_email_then_resend_once_from_bell(
        client, rules_app, monkeypatch, firebase_web_config_stub, outbox):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    configure(client, 0, 5)
    failed, _, pushes = failed_email(client, rules_app, monkeypatch)
    cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    scenario = Path(__file__).with_name("browser") / "custom_failure_alert.cjs"
    report = run_browser(rules_app, f"require({json.dumps(str(scenario.resolve()))})", {
        "name": cookie.key, "value": cookie.value, "emailId": failed["id"],
    })
    assert not report["errors"]
    email, = outbox
    assert str(email["Subject"]) == failed["subject"] and email.get_content() == failed["body"]
    assert len(pushes) == 1 and not alerts(client) and len(push_alerts(client)) == 1
