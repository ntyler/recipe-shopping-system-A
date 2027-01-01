"""The inbox tracks one unresolved notification per exhausted failed-email phone alert."""
from datetime import timedelta
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest
import requests

from PushShoppingList.services import custom_push_history as history
from PushShoppingList.services import spending_summaries as monitor, user_account_service as accounts
from test_custom_failure_alerts import alerts as summary_alerts, isolated_inbox
from test_custom_push_resend import rejected
from test_custom_push_retries import provider
from test_email_failure_push_history import page, start
from test_email_failure_push_resend import failed_alert, resend
from test_email_failure_push_retries import configure
from test_ingredient_image_lightbox import run_browser
from test_multiple_spending import FIRST, change, client, command, draft, rules_app, signed_in
from test_notification_inbox import inbox, mark, save_preferences
from test_summary_email_alerts import alerts as email_alerts
from test_summary_email_failure_push import TEST_PHONE, opt_in
from test_summary_email_history import page as emails
from test_summary_email_resend import resend as resend_email
from test_summary_email_retries import unavailable
from test_summary_failure_email import outbox

FILTER = "&topic=summary_email_push_failures"


def alerts(client):
    return inbox(client, FILTER)["items"]


def test_only_final_push_fails_into_inbox_then_replays_exact_push(client, rules_app, monkeypatch, outbox):
    configure(client, 2, 10)
    first, summary, calls = failed_alert(client, rules_app, monkeypatch, rejected(), rejected())
    for minute in (0, 10, 19):
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
        assert not alerts(client)
    for minute in (20, 20, 40):
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
    snapshot = inbox(client, FILTER)
    notice, = snapshot["items"]
    assert notice in snapshot["drawer"] and notice in snapshot["recent"]
    assert notice["unread"] and notice["id"] in snapshot["unread_ids"] and notice["can_resend"]
    assert notice["title"] == first["summary_name"] and notice["summary_id"] == summary["id"]
    assert "2 retries" in notice["reference"] and "HTTP 429" in notice["subject"]
    assert notice["attempt_id"] == page(client)["items"][0]["id"]
    saved_email, = emails(client)["items"]
    for private in (first["message"], saved_email["recipient"], saved_email["body"], "private", "ntfy.sh/"):
        assert private not in str(snapshot)
    assert not alerts(signed_in(rules_app, "user-b"))
    assert mark(client, snapshot, [notice["id"]]).status_code == 200
    assert not alerts(client)[0]["unread"]
    assert resend(client, first).status_code == 409
    assert resend(client, {"id": notice["attempt_id"]}).status_code == 200
    assert not alerts(client) and len(summary_alerts(client)) == len(email_alerts(client)) == 1
    assert len(calls) == 5 and calls[1] == calls[-1] and not outbox
    assert emails(client)["items"] == [saved_email]


def test_two_occurrences_of_one_summary_can_be_resolved_separately(client, rules_app, monkeypatch, unavailable):
    start(client)
    configure(client, 0, 5)
    calls = provider(monkeypatch, rejected(), rejected(), rejected(), rejected())
    monitor.run_due(rules_app, FIRST)
    earlier, = alerts(client)
    configure(client, 1, 10)
    monitor.run_due(rules_app, FIRST + timedelta(days=3))
    assert alerts(client) == [earlier]
    monitor.run_due(rules_app, FIRST + timedelta(days=3, minutes=10))
    assert len(calls) == 5 and alerts(client) == [earlier]

    # One more failed delivery creates a distinct alert, even with the same summary name.
    configure(client, 0, 5)
    provider(monkeypatch, rejected(), rejected())
    monitor.run_due(rules_app, FIRST + timedelta(days=6))
    later, original = alerts(client)
    assert original == earlier and later["summary_id"] == earlier["summary_id"]
    assert later["id"] != earlier["id"] and later["attempt_id"] != earlier["attempt_id"]
    assert resend(client, {"id": earlier["attempt_id"]}).status_code == 200
    assert alerts(client) == [later]


def test_manual_failure_updates_same_read_notice_and_ambiguous_resend_blocks_replay(
        client, rules_app, monkeypatch, unavailable):
    start(client)
    configure(client, 0, 5)
    calls = provider(monkeypatch, rejected(), rejected(), requests.ConnectTimeout("private"),
                     requests.ReadTimeout("private"))
    monitor.run_due(rules_app, FIRST)
    original, = alerts(client)
    assert "retries off" in original["reference"]
    assert mark(client, inbox(client), [original["id"]]).status_code == 200
    assert resend(client, {"id": original["attempt_id"]}).status_code == 502
    updated, = alerts(client)
    assert updated["id"] == original["id"] and not updated["unread"]
    assert updated["attempt_id"] != original["attempt_id"] and updated["can_resend"]
    assert "connect" in updated["subject"] and "private" not in str(updated)
    assert resend(client, {"id": updated["attempt_id"]}).status_code == 502
    uncertain, = alerts(client)
    assert uncertain["id"] == original["id"] and not uncertain["can_resend"]
    assert "unconfirmed" in uncertain["subject"] and "private" not in str(uncertain)
    assert resend(client, {"id": uncertain["attempt_id"]}).status_code == 409
    assert len(calls) == 4 and len(unavailable) == 1


@pytest.mark.parametrize("outcome", ["accepted", "cancelled", "disabled", "unconfirmed"])
def test_recovery_cancellation_and_uncertainty_are_not_failures(client, rules_app, monkeypatch, outbox, outcome):
    configure(client, 1, 5)
    last = requests.ReadTimeout("private") if outcome == "unconfirmed" else None
    failed_alert(client, rules_app, monkeypatch, last)
    if outcome == "cancelled":
        configure(client, 0, 5)
    elif outcome == "disabled":
        opt_in(client, False)
    monitor.run_due(rules_app, FIRST + timedelta(minutes=10))
    assert not alerts(client)
    provider(monkeypatch, rejected())
    assert client.post(TEST_PHONE, json={}).status_code == 502
    assert not alerts(client)


def test_permanent_rejection_and_recovered_email(client, rules_app, monkeypatch, outbox):
    configure(client, 5, 5)
    denied = requests.HTTPError("private", response=SimpleNamespace(status_code=403))
    failed_alert(client, rules_app, monkeypatch, denied)
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    alert, = alerts(client)
    assert "1 retry" in alert["reference"] and "HTTP 403" in alert["subject"]
    assert resend_email(client, emails(client)["items"][0]).status_code == 200
    assert not alerts(client) and resend(client, {"id": alert["attempt_id"]}).status_code == 409


def test_alert_scope_mutes_and_disconnected_push(client, rules_app, monkeypatch, unavailable):
    summary = start(client)
    configure(client, 0, 5)
    provider(monkeypatch, rejected(), rejected())
    monitor.run_due(rules_app, FIRST)
    assert save_preferences(client, summary_email_push_failures=False).json["ok"]
    assert not alerts(client) and len(email_alerts(client)) == len(summary_alerts(client)) == 1
    assert save_preferences(client, summary_email_push_failures=True, summary_email_failures=False).json["ok"]
    assert len(alerts(client)) == 1 and not email_alerts(client)
    accounts.update_notification_settings("user-a", preferences={"all_notifications": False})
    assert not alerts(client)
    accounts.update_notification_settings("user-a", preferences={"all_notifications": True})
    renamed, = change(client, command("update", summary, name="New name", schedule=draft(hour=18)))
    assert alerts(client)[0]["title"] == summary["name"]
    accounts.update_notification_settings("user-a", enabled=False)
    notice, = alerts(client)
    assert not notice["can_resend"] and "Enable push" in notice["subject"]
    with history._store("user-a") as db:
        db.execute("UPDATE email_attempts SET recipient='another@example.test'")
    notice, = alerts(client)
    assert not notice["can_resend"] and "address" in notice["subject"] and "another@example.test" not in str(notice)
    change(client, command("delete", renamed))
    assert not alerts(client)


def test_upgrading_old_failures_does_not_create_new_inbox_alerts(client, rules_app, monkeypatch, outbox):
    failed_alert(client, rules_app, monkeypatch)
    configure(client, 0, 5)
    with history._store("user-a") as db:
        db.execute("DROP INDEX exhausted_email_pushes")
        db.execute("ALTER TABLE email_push_attempts DROP COLUMN retry_limit")
        db.execute("PRAGMA user_version = 9")
    assert not alerts(client) and page(client)["items"][0]["status"] == "failed"

    def offline(*args):
        raise sqlite3.OperationalError("private path")

    monkeypatch.setattr(history, "exhausted_email_pushes", offline)
    assert not alerts(client) and len(email_alerts(client)) == len(summary_alerts(client)) == 1


def test_open_exact_phone_alert_and_resend_once_from_bell(
        client, rules_app, monkeypatch, firebase_web_config_stub, outbox):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    _, _, calls = failed_alert(client, rules_app, monkeypatch, rejected(), rejected())
    for minute in (5, 20):
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
    phone_id = page(client)["items"][0]["id"]
    cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    scenario = Path(__file__).with_name("browser") / "custom_failure_alert.cjs"
    report = run_browser(rules_app, f"require({json.dumps(str(scenario.resolve()))})", {
        "name": cookie.key, "value": cookie.value, "phoneId": phone_id,
    })
    assert not report["errors"]
    assert not alerts(client) and len(email_alerts(client)) == len(summary_alerts(client)) == 1
    assert len(calls) == 5 and calls[-1] == calls[1] and not outbox
