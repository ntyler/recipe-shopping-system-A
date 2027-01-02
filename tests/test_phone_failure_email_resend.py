"""Resend just the saved email about a failed custom summary phone alert."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
import os
from pathlib import Path
import smtplib
import sqlite3
from threading import Event

import pytest

from PushShoppingList.services import custom_push_history as history, email_service as mail
from PushShoppingList.services import spending_summaries as monitor, user_account_service as accounts
from test_custom_failure_alerts import isolated_inbox
from test_email_failure_push_fallback import KEY, pending
from test_email_failure_push_history import page as pushes
from test_email_failure_push_resend import resend as resend_push
from test_ingredient_image_lightbox import run_browser
from test_multiple_spending import FIRST, URL, change, client, command, draft, rules_app, signed_in
from test_phone_failure_email_history import page
from test_phone_failure_email_sample import TEST
from test_summary_email_history import page as emails
from test_summary_email_resend import reject, resend as resend_original
from test_summary_failure_email import outbox

RESEND = "/account/notifications/summary-phone-failure-email/resend?viewer_user_id=user-a"


def failed_email(client, app, monkeypatch):
    _, summary, calls = pending(client, app, monkeypatch)
    with monkeypatch.context() as patch:
        patch.setattr(mail, "_send_smtp", reject)
        monitor.run_due(app, FIRST)
    failed, = page(client)["items"]
    assert failed["status"] == "failed" and "SMTP 554" in failed["reason"]
    return failed, summary, calls


def resend(client, item):
    return client.post(RESEND, json={"email_id": item["id"]}, headers={"Accept": "application/json"})


def test_exact_copy_after_rename_and_opt_out_does_not_restart_delivery(client, rules_app, monkeypatch, outbox):
    failed, summary, calls = failed_email(client, rules_app, monkeypatch)
    renamed, = change(client, command("update", summary, name="New name", schedule=draft(hour=18)))
    assert client.post(URL, json={"preferences": {KEY: False}}).status_code == 200
    before = pushes(client), emails(client)
    response = resend(client, failed)
    assert response.status_code == 200 and response.cache_control.private and response.cache_control.no_store
    sent, = outbox
    assert str(sent["To"]) == failed["recipient"] and not sent["Bcc"] and not sent["Cc"]
    assert str(sent["Subject"]) == failed["subject"] and sent.get_content() == failed["body"]
    latest, original = page(client, "&source=" + summary["id"])["items"]
    assert latest["id"] == response.json["email_id"] and latest["resend_of"] == failed["id"]
    assert latest["summary_name"] == summary["name"] and latest["status"] == "accepted"
    assert original == dict(failed, resend_status="accepted")
    assert page(client, "&status=failed")["items"] == [original]
    assert resend(client, original).status_code == resend(client, latest).status_code == 409
    monitor.run_due(rules_app, FIRST + timedelta(minutes=30))
    assert len(calls) == 2 and len(outbox) == 1 and before == (pushes(client), emails(client))
    assert not client.get(URL).json["user"]["notification_preferences"][KEY]
    change(client, command("delete", renamed))
    assert not page(client)["items"] and resend(client, latest).status_code == 404


def test_only_latest_failure_can_be_retried_and_lost_reply_stops_replay(client, rules_app, monkeypatch, outbox):
    failed, summary, calls = failed_email(client, rules_app, monkeypatch)
    with monkeypatch.context() as patch:
        patch.setattr(mail, "_send_smtp", reject)
        denied = resend(client, failed)
        assert denied.status_code == 502 and "554" in str(denied.json) and "private" not in str(denied.json)
    second, original = page(client)["items"]
    assert second["status"] == original["resend_status"] == "failed"
    assert resend(client, original).status_code == 409

    def disconnect(config, message):
        raise smtplib.SMTPServerDisconnected("private details")

    monkeypatch.setattr(mail, "_send_smtp", disconnect)
    uncertain = resend(client, second)
    assert uncertain.status_code == 502 and "Check your inbox" in str(uncertain.json)
    third, second, original = page(client, "&source=" + summary["id"])["items"]
    assert third["resend_of"] == second["id"] and third["status"] == second["resend_status"] == "unknown"
    assert third["body"] == original["body"] and "private" not in str(third)
    assert resend(client, third).status_code == resend(client, second).status_code == 409
    monitor.run_due(rules_app, FIRST + timedelta(hours=2))
    assert len(calls) == 2 and len(page(client)["items"]) == 3 and not outbox


@pytest.mark.parametrize("recovered", ["email", "push"])
def test_newer_parent_attempt_makes_old_email_obsolete(client, rules_app, monkeypatch, outbox, recovered):
    failed, _, _ = failed_email(client, rules_app, monkeypatch)
    if recovered == "email":
        assert resend_original(client, emails(client)["items"][0]).status_code == 200
    else:
        assert resend_push(client, pushes(client)["items"][0]).status_code == 200
    outbox.clear()
    assert page(client)["items"][0]["superseded"]
    assert resend(client, failed).status_code == 409 and not outbox


def test_resend_rechecks_owner_address_and_message(client, rules_app, monkeypatch, outbox):
    failed, _, _ = failed_email(client, rules_app, monkeypatch)
    payload = {"email_id": failed["id"]}
    assert client.get(RESEND).status_code == 405
    assert client.post(RESEND.split("?")[0], json=payload).status_code == 403
    assert client.post(RESEND, json=payload, headers={"Origin": "https://other.example.test"}).status_code == 403
    assert resend(rules_app.test_client(), failed).status_code in (401, 403)
    other = signed_in(rules_app, "user-b")
    assert resend(other, failed).status_code == 403
    assert other.post(RESEND.replace("user-a", "user-b"), json=payload).status_code == 404
    for data in ([], {}, {"email_id": True}, {"email_id": -1}, {"email_id": 2**63},
                 {**payload, "to": "other@example.test"}, {**payload, "body": "edit"}, {**payload, "subject": "edit"}):
        assert client.post(RESEND, json=data).status_code == 400
    with monkeypatch.context() as patch:
        patch.setattr(accounts, "account_email_verified", lambda user: False)
        assert resend(signed_in(rules_app), failed).status_code in (401, 403)
    with history._store("user-a") as db:
        db.execute("UPDATE phone_failure_emails SET recipient='old@example.test'")
    assert page(client)["items"][0]["recipient_changed"] and resend(client, failed).status_code == 409
    with history._store("user-a") as db:
        db.execute("UPDATE phone_failure_emails SET recipient=?, body=NULL, subject=NULL", (failed["recipient"],))
    assert resend(client, failed).status_code == 409 and not outbox


def test_duplicate_click_and_worker_cannot_repeat_an_inflight_resend(client, rules_app, monkeypatch, outbox):
    failed, _, calls = failed_email(client, rules_app, monkeypatch)
    started, release = Event(), Event()

    def slow_send(config, message):
        started.set()
        assert release.wait(15)
        outbox.append(message)

    monkeypatch.setattr(mail, "_send_smtp", slow_send)
    other = signed_in(rules_app)
    with ThreadPoolExecutor(1) as pool:
        task = pool.submit(resend, other, failed)
        try:
            assert started.wait(8)
            latest, original = page(client)["items"]
            assert latest["status"] == original["resend_status"] == "unknown"
            assert resend(client, failed).status_code == 409
            monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
        finally:
            release.set()
        assert task.result().status_code == 200
    assert len(outbox) == 1 and len(calls) == 2


def test_failed_sample_uses_its_own_cooldown_and_stays_a_test(client, monkeypatch, outbox):
    with monkeypatch.context() as patch:
        patch.setattr(mail, "_send_smtp", reject)
        assert client.post(TEST, json={}).status_code == 502
    failed, = page(client, "&source=test")["items"]
    limited = resend(client, failed)
    assert limited.status_code == 429 and int(limited.headers["Retry-After"]) == limited.json["retry_after"]
    os.utime(history.user_data_root("user-a") / ".locks" / "summary-phone-failure-email-test.last", (1, 1))
    assert resend(client, failed).status_code == 200
    latest, original = page(client, "&source=test")["items"]
    assert latest["resend_of"] == original["id"] and not page(client, "&source=automatic")["items"]
    assert str(outbox[0]["Subject"]).startswith("[Test]") and outbox[0].get_content() == failed["body"]
    assert client.post(TEST, json={}).status_code == 429 and len(outbox) == 1


def test_upgrade_and_unavailable_storage_are_safe(client, rules_app, monkeypatch, outbox):
    failed, _, _ = failed_email(client, rules_app, monkeypatch)
    with history._store("user-a") as db:
        db.execute("DROP INDEX one_phone_email_resend")
        db.execute("DROP INDEX phone_emails_by_original")
        db.execute("ALTER TABLE phone_failure_emails DROP COLUMN resend_of")
        db.execute("ALTER TABLE phone_failure_emails DROP COLUMN original_id")
        db.execute("PRAGMA user_version = 12")

    def offline(*args):
        raise sqlite3.OperationalError("private path")

    with monkeypatch.context() as patch:
        patch.setattr(history, "claim_phone_failure_email_resend", offline)
        error = resend(client, failed)
        assert error.status_code == 503 and "private" not in str(error.json)
    with monkeypatch.context() as patch:
        patch.setattr(mail, "password_reset_email_configured", lambda: False)
        assert resend(client, failed).status_code == 503
    assert not outbox and page(client)["items"] == [failed]
    assert resend(client, failed).status_code == 200 and outbox[0].get_content() == failed["body"]


def test_resend_from_filtered_email_history(client, rules_app, monkeypatch, firebase_web_config_stub, outbox):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    failed, _, calls = failed_email(client, rules_app, monkeypatch)
    cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    scenario = Path(__file__).with_name("browser") / "email_failure_push_resend.cjs"
    report = run_browser(rules_app, f"require({json.dumps(str(scenario.resolve()))})", {
        "name": cookie.key, "value": cookie.value, "emailId": failed["id"],
    })
    assert not report["errors"] and len(calls) == 2
    sent, = outbox
    assert sent.get_content() == failed["body"] and str(sent["Subject"]) == failed["subject"]
    assert len(page(client)["items"]) == 2
