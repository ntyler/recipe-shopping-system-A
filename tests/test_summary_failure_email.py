"""Exercise background summary failure emails without real SMTP, ntfy or browser sessions."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import smtplib

import pytest
import requests

from PushShoppingList.services import account_data_migration_service as migration
from PushShoppingList.services import custom_push_history as history, email_service as mail
from PushShoppingList.services import spending_summaries as monitor, user_account_service as accounts
from test_custom_failure_alerts import alerts, isolated_inbox
from test_custom_push_history import HISTORY
from test_custom_push_resend import RESEND, rejected
from test_custom_push_retries import provider, scheduled
from test_multiple_spending import FIRST, TEST_PUSH, URL, change, client, rules_app, signed_in
from test_notification_inbox import save_preferences


@pytest.fixture
def outbox(monkeypatch):
    messages = []
    monkeypatch.setenv("SHOPPING_APP_ACCOUNT_LINK_BASE_URL", "https://pantry.example.test/")
    monkeypatch.setattr(mail, "smtp_config", lambda: dict(
        host="smtp.invalid", port=587, username="test", password="secret",
        from_name="AI Pantry", from_email="alerts@example.test", use_tls=True, use_ssl=False,
    ))
    monkeypatch.setattr(mail, "_send_smtp", lambda config, message: messages.append(message))
    return messages


def enable(client, value=True):
    result = client.post(URL, json={"preferences": {"summary_failure_email": value}})
    assert result.status_code == 200
    assert result.json["user"]["notification_preferences"]["summary_failure_email"] is value


def test_email_is_opt_in_and_never_backfills_existing_failures(client, rules_app, monkeypatch, outbox):
    assert client.get(URL).json["user"]["notification_preferences"]["summary_failure_email"] is False
    change(client, scheduled("Before", 0))
    provider(monkeypatch, rejected())
    monitor.run_due(rules_app, FIRST)
    assert len(alerts(client)) == 1 and not outbox
    enable(client)
    migration._validate_account_record(accounts.find_user_by_id("user-a"))
    assert client.post(URL, json={"preferences": {"summary_failure_email": "yes"}}).status_code == 400
    assert signed_in(rules_app, "user-b").post(URL, json={"preferences": {"summary_failure_email": False}}).status_code == 403
    monitor.run_due(rules_app, FIRST + timedelta(minutes=10))
    assert not outbox


def test_one_verified_account_email_per_exhausted_occurrence_even_when_inbox_muted(
        client, rules_app, monkeypatch, outbox):
    row, = change(client, scheduled("Market & dinner", 2, 15))
    enable(client)
    assert save_preferences(client, spending_summary_failures=False).json["ok"]
    calls = provider(monkeypatch, *[rejected() for _ in range(6)])
    for minute in (0, 15, 29):
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
        assert not outbox
    for minute in (30, 30, 45, 90):
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
    assert len(calls) == 3 and not alerts(client)
    sent, = outbox
    assert str(sent["To"]) == "user-a@example.com" and sent["Cc"] is None and sent["Bcc"] is None
    body = sent.get_content()
    attempt = client.get(HISTORY + row["id"]).json["items"][0]
    assert "Market & dinner" in body and "2 automatic retries" in body and "HTTP 429" in body
    assert "Resend" in body and "UTC" in body
    assert (f"https://pantry.example.test/?summary_history={row['id']}&summary_attempt={attempt['id']}"
            "#settingsNotificationsPanel") in body
    assert all(secret not in body for secret in ("private ntfy URL", calls[0][0], attempt["message"], "secret"))
    for minute in (0, 15, 30):
        monitor.run_due(rules_app, FIRST + timedelta(days=3, minutes=minute))
    assert len(calls) == 6 and len(outbox) == 2


def test_offline_push_vs_unconfirmed_test_and_recovered_deliveries(client, rules_app, monkeypatch, outbox):
    enable(client)
    offline, = change(client, scheduled("Offline", 1, 5))
    change(client, scheduled("Unconfirmed", 0))
    change(client, scheduled("Recovered", 1, 5))
    provider(monkeypatch, rejected(), requests.ConnectTimeout("hidden"), requests.ReadTimeout(),
             rejected(), ConnectionRefusedError("hidden"), None)
    assert client.post(TEST_PUSH, json=dict(id=offline["id"], revision=offline["revision"])).status_code == 502
    monitor.run_due(rules_app, FIRST)
    assert not outbox
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    email, = outbox
    body = email.get_content()
    assert "Offline" in body and "1 automatic retry" in body and "could not connect" in body
    assert "hidden" not in body and "could not connect" in alerts(client)[0]["subject"]


def test_email_retries_independently_without_republishing_and_concurrent_workers_claim_once(
        client, rules_app, monkeypatch, outbox, caplog):
    enable(client)
    change(client, scheduled("Offline", 0))
    calls = provider(monkeypatch, rejected())
    with monkeypatch.context() as patch:
        def unavailable(config, message):
            raise smtplib.SMTPException("sensitive SMTP detail")
        patch.setattr(mail, "_send_smtp", unavailable)
        monitor.run_due(rules_app, FIRST)
    assert "sensitive SMTP detail" not in caplog.text
    accounts.update_notification_settings("user-a", enabled=False)
    monitor.run_due(rules_app, FIRST + timedelta(minutes=4))
    assert not outbox
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda _: monitor.run_due(rules_app, FIRST + timedelta(minutes=5)), range(2)))
    monitor.run_due(rules_app, FIRST + timedelta(hours=2))
    email, = outbox
    assert "Automatic retries were off" in email.get_content()
    assert len(calls) == 1


@pytest.mark.parametrize("cancel", ["pause", "opt_out", "resent", "unverified"])
def test_pending_email_rechecks_permission_and_recovery(client, rules_app, monkeypatch, outbox, cancel):
    enable(client)
    change(client, scheduled("Late", 0))
    provider(monkeypatch, rejected())
    with monkeypatch.context() as patch:
        patch.setattr(mail, "password_reset_email_configured", lambda: False)
        monitor.run_due(rules_app, FIRST)
    alert, = alerts(client)
    if cancel == "resent":
        target = dict(summary_id=alert["summary_id"], attempt_id=alert["attempt_id"])
        assert client.post(RESEND, json=target).status_code == 200
    elif cancel == "pause":
        for state in (False, True):
            assert client.post(URL, json={"preferences": {"all_notifications": state}}).status_code == 200
    elif cancel == "opt_out":
        enable(client, False)
        enable(client)
    else:
        monkeypatch.setattr(accounts, "account_email_verified", lambda user: False)
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    assert not outbox


def test_mail_outage_has_bounded_retries_and_no_new_push_attempts(client, rules_app, monkeypatch, outbox):
    enable(client)
    change(client, scheduled("Store run", 0))
    pushes = provider(monkeypatch, rejected())

    def offline(config, message):
        outbox.append(message)
        raise smtplib.SMTPServerDisconnected()

    monkeypatch.setattr(mail, "_send_smtp", offline)
    for minute, expected in ((0, 1), (4, 1), (5, 2), (19, 2), (20, 3), (79, 3), (80, 4), (240, 4)):
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
        assert len(outbox) == expected
    assert len(pushes) == 1 and len(alerts(client)) == 1


def test_email_has_manual_instructions_without_a_trusted_site(client, rules_app, monkeypatch, outbox):
    enable(client)
    change(client, scheduled("Fallback", 0))
    monkeypatch.setenv("SHOPPING_APP_ACCOUNT_LINK_BASE_URL", "http://localhost:5083")
    provider(monkeypatch, rejected())
    monitor.run_due(rules_app, FIRST)
    email, = outbox
    body = email.get_content()
    assert "localhost" not in body and "summary_history" not in body
    assert "Settings → Notifications → Custom spending summaries" in body and "Resend" in body


TEST_EMAIL = "/account/notifications/summary-failure-email/test?viewer_user_id=user-a"


def test_preview_matches_real_email_template_without_creating_a_push_or_enabling_delivery(
        client, rules_app, monkeypatch, outbox):
    pushes = provider(monkeypatch)
    accounts.update_notification_settings("user-a", enabled=False, preferences={"all_notifications": False})
    before = accounts.find_user_by_id("user-a")
    assert not accounts.summary_failure_email_enabled(before)
    result = client.post(TEST_EMAIL, json={})
    assert result.status_code == 200 and result.cache_control.private and result.cache_control.no_store
    email, = outbox
    assert str(email["To"]) == "user-a@example.com" and email["Cc"] is None and email["Bcc"] is None
    assert result.json["preview"] == {"subject": str(email["Subject"]), "body": email.get_content()}
    body = email.get_content()
    assert str(email["Subject"]).startswith("[Test] ") and "No push failed" in body
    assert "3 automatic retries" in body and "HTTP 503" in body
    assert "https://pantry.example.test/#settingsNotificationsPanel" in body
    assert "summary_attempt" not in body and "summary_history" not in body
    assert not pushes and not history.exhausted_deliveries("user-a")
    assert before == accounts.find_user_by_id("user-a")
    # A genuine failure still gets a real link and the unmodified live subject.
    accounts.update_notification_settings("user-a", enabled=True, preferences={"all_notifications": True})
    enable(client)
    change(client, scheduled("Actual", 0))
    provider(monkeypatch, rejected())
    monitor.run_due(rules_app, FIRST)
    _, live = outbox
    assert str(email["Subject"]) == "[Test] " + str(live["Subject"])
    assert "sample alert" not in live.get_content() and "summary_attempt=" in live.get_content()


def test_email_test_rejects_unverified_cross_account_and_custom_messages(client, rules_app, monkeypatch, outbox):
    assert client.get(TEST_EMAIL).status_code == 405
    assert client.post(TEST_EMAIL.split("?")[0], json={}).status_code == 403
    assert signed_in(rules_app, "user-b").post(TEST_EMAIL, json={}).status_code == 403
    assert client.post(TEST_EMAIL, json={}, headers={"Origin": "https://another.example.test"}).status_code == 403
    assert rules_app.test_client().post(TEST_EMAIL, json={}, headers={"Accept": "application/json"}).status_code in (401, 403)
    for payload in [{"email": "other@example.test"}, {"subject": "Fake"}, {"name": "Override"}, []]:
        assert client.post(TEST_EMAIL, json=payload).status_code == 400
    assert client.post(TEST_EMAIL, data="{}").status_code == 400
    monkeypatch.setattr(accounts, "account_email_verified", lambda user: False)
    denied = client.post(TEST_EMAIL, json={}, headers={"Accept": "application/json"})
    assert denied.status_code in (401, 403) and denied.is_json
    assert not outbox


def test_email_cooldown_is_per_account_and_does_not_touch_push_history(client, rules_app, outbox):
    import os

    row, = change(client, scheduled("Untouched", 1))
    enable(client)
    before = client.get(HISTORY + row["id"]).json
    assert client.post(TEST_EMAIL, json={}).status_code == 200
    limited = signed_in(rules_app).post(TEST_EMAIL, json={})
    assert limited.status_code == 429 and int(limited.headers["Retry-After"]) == limited.json["retry_after"]
    assert 0 < limited.json["retry_after"] <= 60 and len(outbox) == 1
    other = signed_in(rules_app, "user-b")
    assert other.post(TEST_EMAIL.replace("user-a", "user-b"), json={}).status_code == 200
    assert str(outbox[-1]["To"]) == "user-b@example.com"
    stamp = history.user_data_root("user-a") / ".locks" / "summary-email-test.last"
    os.utime(stamp, (1, 1))
    assert client.post(TEST_EMAIL, json={}).status_code == 200
    assert len(outbox) == 3 and client.get(HISTORY + row["id"]).json == before
    assert not alerts(client)


def test_manual_email_configuration_and_smtp_failures_are_safe(client, monkeypatch, outbox):
    with monkeypatch.context() as patch:
        patch.setattr(mail, "password_reset_email_configured", lambda: False)
        response = client.post(TEST_EMAIL, json={})
        assert response.status_code == 503 and "configured" in response.json["errors"][0]

    def offline(config, message):
        raise smtplib.SMTPException("private smtp credentials")

    monkeypatch.setattr(mail, "_send_smtp", offline)
    response = client.post(TEST_EMAIL, json={})
    assert response.status_code == 502 and response.json["success"] is False
    assert "private smtp" not in str(response.json) and "preview" not in response.json
    assert not outbox
