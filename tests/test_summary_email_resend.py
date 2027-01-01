"""Manual resends use the original email and never republish the push."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import os
import smtplib
from threading import Event

from PushShoppingList.services import custom_push_history as history, email_service as mail
from PushShoppingList.services import spending_summaries as monitor, user_account_service as accounts
from test_custom_failure_alerts import isolated_inbox
from test_custom_push_resend import rejected
from test_custom_push_retries import provider, scheduled
from test_multiple_spending import FIRST, change, client, command, draft, rules_app, signed_in
from test_summary_email_history import page
from test_summary_failure_email import TEST_EMAIL, enable, outbox

RESEND = "/account/notifications/summary-failure-email/resend?viewer_user_id=user-a"


def reject(config, message):
    raise smtplib.SMTPDataError(554, b"private server response")


def failed_email(client, rules_app, monkeypatch):
    enable(client)
    summary, = change(client, scheduled("Weekly shop", 0))
    pushes = provider(monkeypatch, rejected())
    with monkeypatch.context() as patch:
        patch.setattr(mail, "_send_smtp", reject)
        monitor.run_due(rules_app, FIRST)
    failed, = page(client)["items"]
    assert failed["status"] == "failed"
    return failed, summary, pushes


def resend(client, item):
    return client.post(RESEND, json={"email_id": item["id"]}, headers={"Accept": "application/json"})


def test_resend_preserves_original_and_cancels_only_its_own_pending_email(client, rules_app, monkeypatch, outbox):
    enable(client)
    first, = change(client, scheduled("Weekly shop", 0))
    change(client, scheduled("Dinner", 0))
    pushes = provider(monkeypatch, rejected(), rejected())
    with monkeypatch.context() as patch:
        patch.setattr(mail, "_send_smtp", reject)
        monitor.run_due(rules_app, FIRST)
    failed, = page(client, "&source=" + first["id"])["items"]
    change(client, command("update", first, name="A new name", schedule=draft(hour=18)))
    response = resend(client, failed)
    assert response.status_code == 200 and response.cache_control.no_store
    sent, = outbox
    assert str(sent["To"]) == failed["recipient"] and not sent["Bcc"] and not sent["Cc"]
    assert str(sent["Subject"]) == failed["subject"] and sent.get_content() == failed["body"]
    manual, original = page(client, "&source=" + first["id"])["items"]
    assert manual["id"] == response.json["email_id"] and manual["resend_of"] == original["id"]
    assert manual["status"] == original["resend_status"] == "accepted"
    assert original["status"] == "failed" and manual["summary_name"] == "Weekly shop"
    assert resend(client, original).status_code == resend(client, manual).status_code == 409
    assert len(pushes) == 2
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    assert len(outbox) == len(pushes) == 2 and "Dinner" in outbox[-1].get_content()


def test_repeat_failure_is_a_new_attempt_and_an_uncertain_send_cannot_be_replayed(
        client, rules_app, monkeypatch, outbox):
    failed, _, pushes = failed_email(client, rules_app, monkeypatch)
    with monkeypatch.context() as patch:
        patch.setattr(mail, "_send_smtp", reject)
        denied = resend(client, failed)
        assert denied.status_code == 502 and "554" in str(denied.json) and "private" not in str(denied.json)
    second, original = page(client)["items"]
    assert second["status"] == original["resend_status"] == "failed"
    assert resend(client, original).status_code == 409

    def interrupted(config, message):
        raise smtplib.SMTPServerDisconnected("private details")

    monkeypatch.setattr(mail, "_send_smtp", interrupted)
    assert resend(client, second).status_code == 502
    third = page(client)["items"][0]
    assert third["status"] == "unknown" and third["resend_of"] == second["id"]
    assert resend(client, third).status_code == 409
    assert len(pushes) == 1 and not outbox


def test_scheduled_retry_supersedes_older_email_even_when_filtering_failures(client, rules_app, monkeypatch, outbox):
    failed, _, _ = failed_email(client, rules_app, monkeypatch)
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    old, = page(client, "&status=failed")["items"]
    assert old["superseded"] and not old["resend_status"]
    assert resend(client, failed).status_code == 409 and len(outbox) == 1


def test_manual_email_and_worker_cannot_send_the_same_alert_concurrently(client, rules_app, monkeypatch, outbox):
    failed, _, _ = failed_email(client, rules_app, monkeypatch)
    started, release = Event(), Event()

    def slow_send(config, message):
        started.set()
        assert release.wait(15)
        outbox.append(message)

    monkeypatch.setattr(mail, "_send_smtp", slow_send)
    other = signed_in(rules_app)
    with ThreadPoolExecutor(1) as pool:
        request = pool.submit(resend, other, failed)
        try:
            assert started.wait(8)
            assert resend(client, failed).status_code == 409
            monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
        finally:
            release.set()
        assert request.result().status_code == 200
    monitor.run_due(rules_app, FIRST + timedelta(minutes=20))
    assert len(outbox) == 1 and len(page(client)["items"]) == 2


def test_resend_enforces_account_origin_and_recipient_and_rejects_message_edits(
        client, rules_app, monkeypatch, outbox):
    failed, summary, _ = failed_email(client, rules_app, monkeypatch)
    target = {"email_id": failed["id"]}
    assert client.get(RESEND).status_code == 405
    assert client.post(RESEND.split("?")[0], json=target).status_code == 403
    assert client.post(RESEND, json=target, headers={"Origin": "https://another.example.test"}).status_code == 403
    other = signed_in(rules_app, "user-b")
    assert other.post(RESEND, json=target).status_code == 403
    assert other.post(RESEND.replace("user-a", "user-b"), json=target).status_code == 404
    for data in ([], {}, {"email_id": True}, {"email_id": -1}, {"email_id": 2**63},
                 {**target, "to": "bad@example.test"}, {**target, "body": "another email"}):
        assert client.post(RESEND, json=data).status_code == 400
    unverified = signed_in(rules_app)
    with monkeypatch.context() as patch:
        patch.setattr(accounts, "account_email_verified", lambda user: False)
        assert resend(unverified, failed).status_code in (401, 403)
    with history._store("user-a") as db:
        db.execute("UPDATE email_attempts SET recipient='old@example.test'")
    assert page(client)["items"][0]["recipient_changed"]
    assert resend(client, failed).status_code == 409
    change(client, command("delete", summary))
    assert resend(client, failed).status_code == 404 and not outbox


def test_resend_does_not_enable_alerts_or_require_an_active_schedule(client, rules_app, monkeypatch, outbox):
    failed, _, _ = failed_email(client, rules_app, monkeypatch)
    enable(client, False)
    with monkeypatch.context() as patch:
        patch.setattr(mail, "password_reset_email_configured", lambda: False)
        assert resend(client, failed).status_code == 503
    with monkeypatch.context() as patch:
        patch.setattr(history, "start_email", lambda *args, **kwargs: None)
        assert resend(client, failed).status_code == 503
    assert failed["next_retry_at"]
    assert not outbox and page(client)["items"] == [{**failed, "next_retry_at": None}]
    assert resend(client, failed).status_code == 200 and len(outbox) == 1
    assert not accounts.summary_failure_email_enabled(accounts.find_user_by_id("user-a"))


def test_failed_sample_can_be_resent_after_existing_test_cooldown(client, monkeypatch, outbox):
    with monkeypatch.context() as patch:
        patch.setattr(mail, "_send_smtp", reject)
        assert client.post(TEST_EMAIL, json={}).status_code == 502
    failed, = page(client, "&source=test")["items"]
    limited = resend(client, failed)
    assert limited.status_code == 429 and limited.json["retry_after"] > 0
    os.utime(history.user_data_root("user-a") / ".locks" / "summary-email-test.last", (1, 1))
    assert resend(client, failed).status_code == 200
    manual, original = page(client, "&source=test")["items"]
    assert manual["resend_of"] == original["id"]
    assert not page(client, "&source=automatic")["items"]
    assert outbox[0].get_content() == failed["body"] and len(outbox) == 1


def test_upgrade_keeps_existing_failed_emails_resendable(client, rules_app, monkeypatch, outbox):
    failed, _, _ = failed_email(client, rules_app, monkeypatch)
    with history._store("user-a") as db:
        db.execute("DROP INDEX exhausted_emails")
        db.execute("ALTER TABLE email_attempts DROP COLUMN retry_limit")
        db.execute("DROP INDEX one_email_resend")
        db.execute("ALTER TABLE email_attempts DROP COLUMN resend_of")
        db.execute("PRAGMA user_version = 4")
    assert resend(client, failed).status_code == 200
    assert len(outbox) == 1 and outbox[0].get_content() == failed["body"]
