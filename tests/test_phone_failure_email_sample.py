"""Send a sample of the final phone-failure email without real delivery activity."""
from datetime import timedelta
import os
import smtplib

import pytest

from PushShoppingList.services import custom_push_history as history, email_service as mail
from PushShoppingList.services import spending_summaries as monitor, user_account_service as accounts
from test_custom_failure_alerts import isolated_inbox
from test_custom_push_resend import rejected
from test_custom_push_retries import provider
from test_email_failure_push_alerts import alerts
from test_email_failure_push_fallback import enable
from test_email_failure_push_history import page as pushes
from test_email_failure_push_resend import failed_alert
from test_email_failure_push_retries import configure
from test_multiple_spending import FIRST, client, rules_app, signed_in
from test_summary_email_failure_push import TEST_PHONE
from test_summary_email_history import page as emails
from test_summary_failure_email import TEST_EMAIL, outbox

TEST = "/account/notifications/summary-phone-failure-email/test?viewer_user_id=user-a"


@pytest.mark.parametrize("count, expected", [
    (0, "Automatic retries were off"), (1, "1 automatic retry"), (5, "5 automatic retries")
])
def test_exact_sent_copy_with_delivery_off_and_no_fake_history(
        client, rules_app, monkeypatch, outbox, count, expected):
    configure(client, count, 15)
    calls = provider(monkeypatch)
    accounts.update_notification_settings("user-a", enabled=False, preferences={"all_notifications": False})
    before = accounts.find_user_by_id("user-a")
    response = client.post(TEST, json={})
    assert response.status_code == 200 and response.cache_control.private and response.cache_control.no_store
    sent, = outbox
    assert str(sent["To"]) == "user-a@example.com" and not sent["Cc"] and not sent["Bcc"]
    assert response.json["preview"] == {"subject": str(sent["Subject"]), "body": sent.get_content()}
    assert str(sent["Subject"]).startswith("[Test] AI Pantry | Phone alert failed")
    body = sent.get_content()
    assert "No phone alert failed" in body and "Evening check-in" in body
    assert expected in body and "HTTP 503" in body and "Resend push" in body
    assert "https://pantry.example.test/#settingsNotificationsPanel" in body
    assert "summary_history" not in body and "summary_email_push" not in body
    assert accounts.find_user_by_id("user-a") == before
    assert not calls and not pushes(client)["items"] and not emails(client)["items"]
    assert not history.pending_phone_failure_emails("user-a") and not alerts(client)


def test_sample_cooldown_does_not_delay_real_alert_or_expose_real_notification(client, rules_app, monkeypatch, outbox):
    enable(client)
    configure(client, 1, 5)
    _, _, calls = failed_alert(client, rules_app, monkeypatch, rejected())
    before = pushes(client)["items"]
    assert client.post(TEST, json={}).status_code == 200
    assert pushes(client)["items"] == before
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    sample, live = outbox
    assert len(calls) == 3 and len(alerts(client)) == 1
    assert str(sample["Subject"]) == "[Test] " + str(live["Subject"])
    assert "Saturday market" not in sample.get_content()
    assert "Saturday market" in live.get_content() and "summary_email_push=" in live.get_content()
    assert "sample alert" not in live.get_content()


def test_only_verified_owner_can_request_fixed_content(client, rules_app, monkeypatch, outbox):
    assert client.get(TEST).status_code == 405
    assert client.post(TEST.split("?")[0], json={}).status_code == 403
    assert signed_in(rules_app, "user-b").post(TEST, json={}).status_code == 403
    assert client.post(TEST, json={}, headers={"Origin":"https://other.example.test"}).status_code == 403
    guest = rules_app.test_client()
    assert guest.post(TEST, json={}, headers={"Accept":"application/json"}).status_code in (401, 403)
    for body in ([], {"to":"another@example.test"}, {"subject":"Override"}, {"body":"Override"}, {"id":1}):
        assert client.post(TEST, json=body).status_code == 400
    assert client.post(TEST, data="{}").status_code == 400
    monkeypatch.setattr(accounts, "account_email_verified", lambda user: False)
    assert client.post(TEST, json={}, headers={"Accept":"application/json"}).status_code in (401, 403)
    assert not outbox


def test_independent_cooldown_across_tabs_accounts_and_other_samples(client, rules_app, monkeypatch, outbox):
    calls = provider(monkeypatch)
    assert client.post(TEST_EMAIL, json={}).status_code == 200
    assert client.post(TEST_PHONE, json={}).status_code == 200
    assert client.post(TEST, json={}).status_code == 200
    limited = signed_in(rules_app).post(TEST, json={})
    assert limited.status_code == 429 and int(limited.headers["Retry-After"]) == limited.json["retry_after"]
    assert 0 < limited.json["retry_after"] <= 60 and len(outbox) == 2
    other = signed_in(rules_app, "user-b")
    assert other.post(TEST.replace("user-a", "user-b"), json={}).status_code == 200
    assert str(outbox[-1]["To"]) == "user-b@example.com"
    os.utime(history.user_data_root("user-a") / ".locks" / "summary-phone-failure-email-test.last", (1, 1))
    assert client.post(TEST, json={}).status_code == 200
    assert len(calls) == 1 and len(outbox) == 4


@pytest.mark.parametrize("error,expected", [
    (smtplib.SMTPDataError(554, b"private"), "SMTP 554"),
    (smtplib.SMTPServerDisconnected("private"), "Check your inbox"),
])
def test_rejection_and_ambiguous_result_are_safe_and_never_retried(
        client, rules_app, monkeypatch, outbox, error, expected):
    enable(client)
    calls = provider(monkeypatch)
    with monkeypatch.context() as patch:
        patch.setattr(mail, "password_reset_email_configured", lambda: False)
        assert client.post(TEST, json={}).status_code == 503

    def unavailable(config, message):
        outbox.append(message)
        raise error

    monkeypatch.setattr(mail, "_send_smtp", unavailable)
    response = client.post(TEST, json={})
    assert response.status_code == 502 and expected in response.json["errors"][0]
    assert "private" not in str(response.json) and "preview" not in response.json
    assert client.post(TEST, json={}).status_code == 429
    monitor.run_due(rules_app, FIRST + timedelta(hours=2))
    assert len(outbox) == 1 and not calls and not alerts(client)
    assert not emails(client)["items"] and not pushes(client)["items"]
