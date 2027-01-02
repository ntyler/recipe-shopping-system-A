"""The final phone-alert email retries independently of all preceding notifications."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import smtplib

import pytest

from PushShoppingList.services import account_data_migration_service as migration
from PushShoppingList.services import custom_push_history as history, email_service as mail
from PushShoppingList.services import spending_summaries as monitor, user_account_service as accounts
from test_custom_failure_alerts import isolated_inbox
from test_email_failure_push_fallback import KEY as ENABLE, pending
from test_email_failure_push_history import page as pushes
from test_email_failure_push_resend import resend as resend_push
from test_multiple_spending import FIRST, URL, change, client, command, draft, rules_app, signed_in
from test_phone_failure_email_history import page
from test_phone_failure_email_resend import failed_email, resend
from test_phone_failure_email_sample import TEST
from test_summary_email_history import page as emails
from test_summary_email_resend import reject, resend as resend_original
from test_summary_email_retries import unavailable
from test_summary_failure_email import outbox

KEY = "summary_phone_failure_email_retry"


def configure(client, count, minutes):
    policy = {"count": count, "minutes": minutes}
    result = client.post(URL, json={KEY: policy})
    assert result.status_code == 200 and result.json["user"][KEY] == policy


def at(minutes):
    return FIRST + timedelta(minutes=minutes)


def test_policy_is_independent_persistent_and_private(client, rules_app):
    before = client.get(URL).json["user"]
    assert before[KEY] == {"count": 0, "minutes": "increasing"}
    configure(client, 4, 120)
    saved = signed_in(rules_app).get(URL).json["user"]
    assert saved == {**before, KEY: {"count": 4, "minutes": 120}}
    migration._validate_account_record(accounts.find_user_by_id("user-a"))
    other = signed_in(rules_app, "user-b")
    assert other.post(URL, json={KEY: before[KEY]}).status_code == 403
    assert other.get(URL.replace("user-a", "user-b")).json["user"][KEY] == before[KEY]


def test_invalid_policy_rejects_entire_edit_and_migration(client):
    configure(client, 1, 10)
    user = accounts.find_user_by_id("user-a")
    valid = user[KEY]
    invalid = [None, [], {}, {"count": 1}, {"minutes": 10}, {**valid, "extra": 1}]
    invalid += [{**valid, "count": n} for n in (-1, 6, True, 1.0, "1", None)]
    invalid += [{**valid, "minutes": n} for n in (0, 4, 121, True, 5.0, "10", None, [])]
    for policy in invalid:
        assert client.post(URL, json={KEY: policy, "preferences": {ENABLE: True}}).status_code == 400
        with pytest.raises(migration._AccountShapeError):
            migration._validate_account_record({**user, KEY: policy})
    saved = client.get(URL).json["user"]
    assert saved[KEY] == valid and not saved["notification_preferences"][ENABLE]


@pytest.mark.parametrize("count,minutes,expected", [
    (0, 5, [0]),
    (1, 120, [0, 120]),
    (3, 30, [0, 30, 60, 90]),
    (5, 5, [0, 5, 10, 15, 20, 25]),
    (5, "increasing", [0, 5, 20, 80, 200, 440]),
])
def test_limit_timing_history_and_no_new_pushes(client, rules_app, monkeypatch, unavailable, count, minutes, expected):
    configure(client, count, minutes)
    _, summary, calls = pending(client, rules_app, monkeypatch)
    for number, minute in enumerate(expected):
        if number:
            monitor.run_due(rules_app, at(minute - 1))
            assert len(unavailable) == number
        for _ in range(2):
            monitor.run_due(rules_app, at(minute))
        assert len(unavailable) == number + 1
        rows = page(client, "&source=" + summary["id"])["items"]
        assert [row["retry_number"] for row in rows] == list(range(number, -1, -1))
        assert rows[0]["next_retry_at"] == (at(expected[number + 1]).isoformat() if number < count else None)
        assert all(row["retried"] and not row["next_retry_at"] for row in rows[1:])
        assert all(row["status"] == "failed" and not row["resend_of"] for row in rows)
    configure(client, 5, 5)
    monitor.run_due(rules_app, at(720))
    assert len(calls) == 2 and len(unavailable) == count + 1
    assert len(pushes(client)["items"]) == len(emails(client)["items"]) == 1
    assert all(msg.get_content() == rows[-1]["body"] for msg in unavailable)


def test_edits_retime_without_resetting_and_off_does_not_revive_work(client, rules_app, monkeypatch, outbox):
    configure(client, 3, "increasing")
    first, _, _ = failed_email(client, rules_app, monkeypatch)
    configure(client, 4, 30)
    assert page(client)["items"][0]["next_retry_at"] == at(30).isoformat()
    monitor.run_due(rules_app, at(29))
    assert not outbox
    with monkeypatch.context() as patch:
        patch.setattr(mail, "_send_smtp", reject)
        monitor.run_due(rules_app, at(30))
    configure(client, 2, 10)
    latest, older = page(client)["items"]
    assert latest["next_retry_at"] == at(40).isoformat() and not older["next_retry_at"]
    assert resend(client, first).status_code == 409
    configure(client, 0, 15)
    configure(client, 4, 10)
    monitor.run_due(rules_app, at(120))
    assert not outbox and not page(client)["items"][0]["next_retry_at"]
    assert resend(client, latest).status_code == 200 and len(outbox) == 1


def test_retry_reuses_verified_snapshot_once_across_workers(client, rules_app, monkeypatch, outbox):
    configure(client, 3, 10)
    original, summary, calls = failed_email(client, rules_app, monkeypatch)
    change(client, command("update", summary, name="Renamed", schedule=draft(hour=18)))
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda _: monitor.run_due(rules_app, at(10)), range(2)))
    monitor.run_due(rules_app, at(60))
    sent, = outbox
    latest, older = page(client)["items"]
    assert latest["status"] == "accepted" and latest["retry_number"] == 1 and not latest["next_retry_at"]
    assert str(sent["To"]) == original["recipient"] and str(sent["Subject"]) == original["subject"]
    assert sent.get_content() == original["body"] and latest["summary_name"] == original["summary_name"]
    assert len(calls) == 2 and resend(client, older).status_code == 409


@pytest.mark.parametrize("action", [ENABLE, "summary_email_failure_push", "summary_failure_email",
                                    "all_notifications", "address", "unverified", "deleted", "email", "phone"])
def test_cancelled_or_obsolete_alert_is_not_retried(client, rules_app, monkeypatch, outbox, action):
    configure(client, 3, 5)
    _, summary, _ = failed_email(client, rules_app, monkeypatch)
    if action == "address":
        payload = accounts.load_users()
        accounts.find_user_by_id_in_payload(payload, "user-a")["email"] = "new@example.test"
        accounts.save_users(payload)
    elif action == "unverified":
        monkeypatch.setattr(accounts, "account_email_verified", lambda user: False)
    elif action == "deleted":
        change(client, command("delete", summary))
    elif action == "phone":
        assert resend_push(client, pushes(client)["items"][0]).status_code == 200
    elif action == "email":
        assert resend_original(client, emails(client)["items"][0]).status_code == 200
        outbox.clear()
    else:
        for enabled in (False, True):
            assert client.post(URL, json={"preferences": {action: enabled}}).status_code == 200
    monitor.run_due(rules_app, at(5))
    monitor.run_due(rules_app, at(60))
    assert not outbox


def test_test_email_and_unconfirmed_automatic_result_do_not_retry(client, rules_app, monkeypatch, outbox):
    configure(client, 5, 5)
    pending(client, rules_app, monkeypatch)
    with monkeypatch.context() as patch:
        patch.setattr(mail, "_send_smtp", reject)
        assert client.post(TEST, json={}).status_code == 502

    def disconnect(config, message):
        outbox.append(message)
        raise smtplib.SMTPServerDisconnected("private")

    monkeypatch.setattr(mail, "_send_smtp", disconnect)
    monitor.run_due(rules_app, FIRST)
    monitor.run_due(rules_app, at(60))
    automatic, test = page(client)["items"]
    assert automatic["status"] == "unknown" and test["status"] == "failed"
    assert not automatic["next_retry_at"] and not test["next_retry_at"] and len(outbox) == 1


@pytest.mark.parametrize("outcome", ["accepted", "failed", "unknown"])
def test_manual_resend_honors_policy_edits_without_consuming_retry(client, rules_app, monkeypatch, outbox, outcome):
    configure(client, 3, 5)
    failed, _, _ = failed_email(client, rules_app, monkeypatch)

    def send(config, message):
        assert accounts.update_notification_settings("user-a", **{KEY: {"count": 1, "minutes": 30}})["ok"]
        if outcome == "failed":
            reject(config, message)
        if outcome == "unknown":
            raise smtplib.SMTPServerDisconnected()

    with monkeypatch.context() as patch:
        patch.setattr(mail, "_send_smtp", send)
        result = resend(client, failed)
        assert result.status_code == (200 if outcome == "accepted" else 502)
    manual, prior = page(client)["items"]
    assert not prior["next_retry_at"] and manual["resend_of"] == prior["id"]
    assert manual["next_retry_at"] == (at(30).isoformat() if outcome == "failed" else None)
    monitor.run_due(rules_app, at(29))
    assert not outbox
    monitor.run_due(rules_app, at(30))
    monitor.run_due(rules_app, at(90))
    assert len(outbox) == int(outcome == "failed")


def test_change_during_smtp_and_stale_claim_are_safe(client, rules_app, monkeypatch, outbox):
    configure(client, 2, 10)
    pending(client, rules_app, monkeypatch)

    def reject_after_edit(config, message):
        assert accounts.update_notification_settings("user-a", **{KEY: {"count": 2, "minutes": 15}})["ok"]
        reject(config, message)

    with monkeypatch.context() as patch:
        patch.setattr(mail, "_send_smtp", reject_after_edit)
        monitor.run_due(rules_app, FIRST)
    item, = history.due_phone_failure_email_retries("user-a", at(15))
    configure(client, 3, 30)
    assert not accounts.reserve_phone_failure_email_retry("user-a", item)
    item, = history.due_phone_failure_email_retries("user-a", at(30))
    assert accounts.reserve_phone_failure_email_retry("user-a", item)
    monitor.run_due(rules_app, at(90))
    latest, prior = page(client)["items"]
    assert latest["status"] == "unknown" and prior["retried"] and not outbox


def test_upgrade_does_not_schedule_past_failures(client, rules_app, monkeypatch, outbox):
    failed, _, _ = failed_email(client, rules_app, monkeypatch)
    with history._store("user-a") as db:
        db.execute("DROP INDEX due_phone_failure_emails")
        db.execute("ALTER TABLE phone_failure_emails DROP COLUMN retry_at")
        db.execute("ALTER TABLE phone_failure_emails DROP COLUMN retry_number")
        db.execute("PRAGMA user_version = 13")
    configure(client, 2, 5)
    monitor.run_due(rules_app, at(60))
    assert not outbox and page(client)["items"] == [failed]
