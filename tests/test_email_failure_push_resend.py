"""Manual phone resends replay only the latest failed email alert."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
import os
from pathlib import Path
from threading import Event

import requests

from PushShoppingList.services import custom_push_history as history, email_service as mail
from PushShoppingList.services import spending_summaries as monitor, user_account_service as accounts
from test_custom_failure_alerts import isolated_inbox
from test_custom_push_resend import rejected
from test_custom_push_retries import provider
from test_email_failure_push_history import page, start
from test_ingredient_image_lightbox import run_browser
from test_multiple_spending import FIRST, URL, change, client, command, draft, rules_app, signed_in
from test_summary_email_failure_push import TEST_PHONE, opt_in
from test_summary_email_history import page as emails
from test_summary_email_resend import reject, resend as resend_email
from test_summary_failure_email import outbox

RESEND = "/account/notifications/summary-failure-email/push-history/resend?viewer_user_id=user-a"


def failed_alert(client, app, monkeypatch, *outcomes):
    summary = start(client)
    calls = provider(monkeypatch, rejected(), rejected(), *outcomes)
    with monkeypatch.context() as patch:
        patch.setattr(mail, "_send_smtp", reject)
        monitor.run_due(app, FIRST)
    row, = page(client)["items"]
    assert row["status"] == "failed" and row["next_retry_at"]
    return row, summary, calls


def resend(client, row):
    return client.post(RESEND, json={"attempt_id": row["id"]}, headers={"Accept": "application/json"})


def test_original_snapshot_survives_rename_and_success_cancels_queued_retry(client, rules_app, monkeypatch, outbox):
    row, summary, calls = failed_alert(client, rules_app, monkeypatch)
    # Move the renamed summary outside this test's delivery window.
    renamed, = change(client, command("update", summary, name="New name", schedule=draft(hour=18)))
    before = emails(client)
    response = resend(client, row)
    assert response.status_code == 200 and response.cache_control.private and response.cache_control.no_store
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    latest, original = page(client)["items"]
    assert original["resend_status"] == "accepted" and not original["next_retry_at"]
    assert latest["status"] == "accepted" and latest["resend_of"] == row["id"]
    assert latest["id"] == response.json["attempt_id"] and latest["summary_name"] == row["summary_name"]
    assert resend(client, latest).status_code == resend(client, original).status_code == 409
    assert len(calls) == 3 and calls[1] == calls[2] and not outbox and emails(client) == before
    assert client.get(URL).json["user"]["custom_spending_summaries"] == [renamed]


def test_rejection_preserves_deadline_and_unknown_stops_further_attempts(client, rules_app, monkeypatch, outbox):
    row, _, calls = failed_alert(client, rules_app, monkeypatch, rejected(), requests.ReadTimeout("private"))
    assert resend(client, row).status_code == 502
    failed, original = page(client)["items"]
    assert failed["status"] == "failed" and failed["next_retry_at"] == row["next_retry_at"]
    assert original["resend_status"] == "failed" and not original["next_retry_at"]
    assert resend(client, row).status_code == 409
    uncertain = resend(client, failed)
    assert uncertain.status_code == 502 and "private" not in str(uncertain.json)
    latest, previous, _ = page(client)["items"]
    assert latest["status"] == previous["resend_status"] == "unknown"
    assert resend(client, latest).status_code == resend(client, previous).status_code == 409
    monitor.run_due(rules_app, FIRST + timedelta(minutes=30))
    assert len(calls) == 4 and calls[1] == calls[2] == calls[3] and not outbox


def test_automatic_retry_and_recovered_email_supersede_old_pushes(client, rules_app, monkeypatch, outbox):
    row, _, calls = failed_alert(client, rules_app, monkeypatch, rejected())
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    latest, original = page(client)["items"]
    assert original["superseded"] and resend(client, row).status_code == 409
    assert resend_email(client, emails(client)["items"][0]).status_code == 200
    assert resend(client, latest).status_code == 409 and len(calls) == 3


def test_resend_is_private_and_requires_enabled_push_and_unchanged_recipient(client, rules_app, monkeypatch, outbox):
    row, summary, calls = failed_alert(client, rules_app, monkeypatch)
    target = {"attempt_id": row["id"]}
    assert client.get(RESEND).status_code == 405
    assert client.post(RESEND.split("?")[0], json=target).status_code == 403
    assert client.post(RESEND, json=target, headers={"Origin": "https://other.example.test"}).status_code == 403
    other = signed_in(rules_app, "user-b")
    accounts.update_notification_settings("user-b", enabled=True)
    assert resend(other, row).status_code == 403
    assert other.post(RESEND.replace("user-a", "user-b"), json=target).status_code == 404
    for data in ([], {}, {"attempt_id": True}, {"attempt_id": 0}, {"attempt_id": 2**63},
                 {**target, "message": "edited"}, {**target, "topic": "other"}):
        assert client.post(RESEND, json=data).status_code == 400
    accounts.update_notification_settings("user-a", enabled=False)
    assert resend(client, row).status_code == 409
    accounts.update_notification_settings("user-a", enabled=True)
    with history._store("user-a") as db:
        db.execute("UPDATE email_attempts SET recipient='old@example.test'")
    assert page(client)["items"][0]["email_outdated"] and resend(client, row).status_code == 409
    change(client, command("delete", summary))
    assert resend(client, row).status_code == 404 and len(calls) == 2


def test_concurrent_click_and_worker_cannot_duplicate_resend(client, rules_app, monkeypatch, outbox):
    row, _, calls = failed_alert(client, rules_app, monkeypatch)
    original = accounts._publish_push
    started, release = Event(), Event()

    def delayed(*args):
        started.set()
        assert release.wait(45)
        original(*args)

    monkeypatch.setattr(accounts, "_publish_push", delayed)
    other = signed_in(rules_app)
    with ThreadPoolExecutor(1) as pool:
        response = pool.submit(resend, other, row)
        try:
            assert started.wait(30)
            assert resend(client, row).status_code == 409
            monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
        finally:
            release.set()
        assert response.result().status_code == 200
    assert len(calls) == 3 and len(page(client)["items"]) == 2


def test_failed_test_resend_observes_cooldown_and_never_enables_alerts(client, monkeypatch):
    calls = provider(monkeypatch, rejected())
    assert client.post(TEST_PHONE, json={}).status_code == 502
    row, = page(client)["items"]
    wait = resend(client, row)
    assert wait.status_code == 429 and int(wait.headers["Retry-After"]) > 0
    os.utime(history.user_data_root("user-a") / ".locks" / "summary-email-push-test.last", (1, 1))
    assert resend(client, row).status_code == 200
    assert len(calls) == 2 and calls[0] == calls[1]
    assert page(client, "&source=test")["items"][0]["resend_of"] == row["id"]
    assert not client.get(URL).json["user"]["notification_preferences"]["summary_email_failure_push"]


def test_old_history_preserves_failed_payload_when_upgraded(client, rules_app, monkeypatch, outbox):
    row, _, calls = failed_alert(client, rules_app, monkeypatch)
    with history._store("user-a") as db:
        db.execute("DROP INDEX one_email_push_resend")
        db.execute("ALTER TABLE email_push_attempts DROP COLUMN resend_of")
        db.execute("PRAGMA user_version = 8")
    opt_in(client, False)
    assert resend(client, row).status_code == 200
    assert len(calls) == 3 and calls[1] == calls[2]
    assert not client.get(URL).json["user"]["notification_preferences"]["summary_email_failure_push"]


def test_resend_from_filtered_phone_history(client, rules_app, monkeypatch, firebase_web_config_stub, outbox):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    row, _, calls = failed_alert(client, rules_app, monkeypatch)
    cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    scenario = Path(__file__).with_name("browser") / "email_failure_push_resend.cjs"
    report = run_browser(rules_app, f"require({json.dumps(str(scenario.resolve()))})", {
        "name": cookie.key, "value": cookie.value, "attemptId": row["id"],
    })
    assert not report["errors"]
    assert len(calls) == 3 and calls[1] == calls[2] and not outbox
    assert len(page(client)["items"]) == 2 and len(emails(client)["items"]) == 1
