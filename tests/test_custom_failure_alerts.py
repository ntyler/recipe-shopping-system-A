"""The notification bell surfaces unresolved, exhausted custom deliveries only."""
from datetime import timedelta
import json
from pathlib import Path
import sqlite3

import pytest
import requests

from PushShoppingList.services import custom_push_history as history, spending_summaries as monitor
from PushShoppingList.services import email_service, feedback_service, user_account_service as accounts
from test_ingredient_image_lightbox import run_browser
from test_custom_push_history import HISTORY
from test_custom_push_resend import RESEND, rejected
from test_custom_push_retries import provider, scheduled
from test_multiple_spending import FIRST, TEST_PUSH, change, client, command, rules_app, signed_in
from test_notification_inbox import inbox, mark, save_preferences

FILTER = "&topic=spending_summary_failures"


@pytest.fixture(autouse=True)
def isolated_inbox(monkeypatch, tmp_path):
    monkeypatch.setattr(feedback_service, "FEEDBACK_FILE", tmp_path / "feedback.json")


def alerts(client):
    return inbox(client, FILTER)["items"]


def test_one_failure_alert_after_last_retry_only_then_resend_recovers(client, rules_app, monkeypatch):
    row, = change(client, scheduled("Friday groceries", 2, 15))
    calls = provider(monkeypatch, rejected(), rejected(), rejected())
    for minute in [0, 15, 29]:
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
        assert not alerts(client)
    for minute in [30, 35, 60]:
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
    assert len(calls) == 3
    data = inbox(client, FILTER)
    alert, = data["items"]
    assert alert["id"] in data["unread_ids"] and alert["unread"] and alert["can_resend"]
    assert alert["title"] == "Friday groceries" and alert["summary_id"] == row["id"]
    assert alert["reference"] == "Failed after 2 retries"
    assert "too many requests" in alert["subject"] and "HTTP 429" in alert["subject"]
    assert alert in data["drawer"] and alert in data["recent"]
    assert alerts(client) == [alert]
    latest = client.get(HISTORY + row["id"]).json["items"][0]
    assert alert["attempt_id"] == latest["id"] and alert["subject"] == latest["failure_reason"]
    assert "private ntfy URL" not in str(data) and latest["message"] not in str(data)
    assert calls[0][0] not in str(data)
    other = signed_in(rules_app, "user-b")
    assert not alerts(other)
    assert mark(other, inbox(other), [alert["id"]]).status_code == 404
    assert mark(client, data, [alert["id"]]).status_code == 200
    assert not alerts(client)[0]["unread"]
    target = dict(summary_id=alert["summary_id"], attempt_id=alert["attempt_id"])
    assert client.post(RESEND, json=target).status_code == 200
    assert not alerts(client) and len(calls) == 4 and calls[0] == calls[-1]
    assert client.post(RESEND, json=target).status_code == 409
    assert client.get(HISTORY + row["id"]).json["items"][0]["status"] == "accepted"


def test_off_manual_rejection_and_unconfirmed_resend_do_not_duplicate_alert(client, rules_app, monkeypatch):
    change(client, scheduled("Market", 0))
    calls = provider(monkeypatch, rejected(), rejected(), requests.Timeout("private"))
    monitor.run_due(rules_app, FIRST)
    original, = alerts(client)
    assert "retries off" in original["reference"]
    for uncertain in (False, True):
        previous, = alerts(client)
        target = dict(summary_id=previous["summary_id"], attempt_id=previous["attempt_id"])
        assert client.post(RESEND, json=target).status_code == 502
        current, = alerts(client)
        assert original["id"] == current["id"] and current["attempt_id"] != previous["attempt_id"]
        assert current["can_resend"] is not uncertain
        assert ("unconfirmed" if uncertain else "Manual resend failed") in current["subject"]
    assert len(calls) == 3


def test_no_alert_for_tests_success_uncertainty_or_paused_retries(client, rules_app, monkeypatch):
    row, = change(client, scheduled("No repeat", 0))
    _, recovered = change(client, scheduled("Recovered", 1, 5))
    _, _, paused = change(client, scheduled("Stopped", 2, 5))
    provider(monkeypatch, rejected(), requests.Timeout(), rejected(), rejected())
    assert client.post(TEST_PUSH, json=dict(id=row["id"], revision=row["revision"])).status_code == 502
    monitor.run_due(rules_app, FIRST)
    change(client, command("pause", paused))
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    assert client.get(HISTORY + recovered["id"]).json["items"][0]["status"] == "accepted"
    assert not alerts(client)


def test_alert_settings_disabled_push_deletion_and_unavailable_storage(client, rules_app, monkeypatch):
    row, = change(client, scheduled("Evening", 0))
    provider(monkeypatch, rejected())
    monitor.run_due(rules_app, FIRST)
    assert save_preferences(client, spending_summary_failures=False).json["ok"]
    assert not alerts(client)
    assert save_preferences(client, spending_summary_failures=True).json["ok"]
    accounts.update_notification_settings("user-a", enabled=False)
    alert, = alerts(client)
    assert not alert["can_resend"] and "Enable push" in alert["subject"]
    with monkeypatch.context() as patch:
        def unavailable(uid):
            raise sqlite3.OperationalError("busy")
        patch.setattr(history, "exhausted_deliveries", unavailable)
        assert not alerts(client)
    change(client, command("delete", row))
    assert not alerts(client)


def test_alert_opens_older_attempt_and_resends_once(client, rules_app, monkeypatch, firebase_web_config_stub):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    # Record a real failure while mail is offline, then restore a local capture for the resend.
    emails = []
    monkeypatch.setattr(email_service, "_send_smtp", lambda config, message: emails.append(message))
    monkeypatch.setattr(email_service, "smtp_config", lambda: {"host": ""})
    accounts.update_notification_settings("user-a", preferences={"summary_failure_email": True})
    row, = change(client, scheduled("Evening check-in", 1, 5))
    calls = provider(monkeypatch, rejected(), rejected())
    monitor.run_due(rules_app, FIRST)
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    failed, = history.email_page("user-a")["items"]
    assert failed["status"] == "failed" and not emails
    monkeypatch.setattr(email_service, "smtp_config", lambda: dict(
        host="smtp.invalid", username="", from_email="alerts@example.test", from_name="AI Pantry"))
    for _ in range(history.PAGE_SIZE + 1):
        with history.attempt("user-a", row["id"], "test", "Preview", "Newer test"):
            pass
    cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    scenario = Path(__file__).with_name("browser") / "custom_failure_alert.cjs"
    report = run_browser(rules_app, f"require({json.dumps(str(scenario.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert report["errors"] == []
    email, = emails
    assert str(email["Subject"]) == failed["subject"] and email.get_content() == failed["body"]
    assert len(calls) == 3 and calls[0] == calls[-1]
    assert not alerts(client)
