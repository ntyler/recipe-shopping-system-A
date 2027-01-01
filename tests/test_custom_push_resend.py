"""Manual resends are account-bound, preserve the exact push, and never change the recurrence."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import sqlite3
from types import SimpleNamespace

import pytest
import requests

from PushShoppingList.services import custom_push_history as history
from PushShoppingList.services import spending_summaries as monitor, user_account_service as accounts
from test_custom_push_history import HISTORY
from test_multiple_spending import (
    FIELD, FIRST, URL, change, client, command, create, draft, pushes, rules_app, signed_in,
)

RESEND = "/account/notifications/custom-history/resend?viewer_user_id=user-a"


def rejected():
    return requests.HTTPError("private ntfy URL", response=SimpleNamespace(status_code=429))


def failure(client, row):
    with pytest.raises(requests.HTTPError):
        with history.attempt("user-a", row["id"], "test", "AI Pantry | Market", "May 5 · $20.00\nMilk $3"):
            raise rejected()
    item = client.get(HISTORY + row["id"]).json["items"][0]
    return dict(summary_id=row["id"], attempt_id=item["id"])


def test_original_snapshot_after_edit_and_pause(client, pushes):
    row, = change(client, create("Market"))
    body = failure(client, row)
    edited, = change(client, command("update", row, name="New name", schedule=draft(include=["pace"])))
    paused, = change(client, command("pause", edited))
    response = client.post(RESEND, json=body)
    assert response.status_code == 200 and response.cache_control.private and response.cache_control.no_store
    user = client.get(URL).json["user"]
    assert user[FIELD] == [paused]
    assert pushes == [("https://ntfy.sh/" + user["notification_topic"], {
        "data": "May 5 · $20.00\nMilk $3".encode(), "timeout": 5,
        "headers": {"Title": "AI Pantry | Market", "Tags": accounts.SPENDING_PUSH_TAGS}})]
    latest, original = client.get(HISTORY + row["id"] + "&kind=test").json["items"]
    assert latest["id"] == response.json["attempt_id"]
    assert latest["resend_of"] == original["id"] == body["attempt_id"]
    assert latest["status"] == original["resend_status"] == "accepted"
    assert latest["message"] == original["message"]
    assert original["http_code"] == 429 and original["status"] == "failed"
    assert client.post(RESEND, json=body).status_code == 409
    assert client.post(RESEND, json=dict(body, attempt_id=latest["id"])).status_code == 409
    assert len(pushes) == 1


def test_resend_rejects_wrong_account_summary_payload_and_disabled_push(client, rules_app, pushes):
    row, = change(client, create("Market"))
    _, other = change(client, create("Dinner"))
    body = failure(client, row)
    stranger = signed_in(rules_app, "user-b")
    assert stranger.post(RESEND, json=body).status_code == 403
    assert stranger.post(RESEND.replace("user-a", "user-b"), json=body).status_code == 404
    assert rules_app.test_client().post(RESEND, headers={"Accept": "application/json"}, json=body).status_code in (401, 403)
    assert client.post(RESEND, json=dict(body, summary_id=other["id"])).status_code == 404
    for malformed in [{}, dict(body, topic="x"), dict(body, message="injected"), dict(body, attempt_id=True),
                      dict(body, attempt_id=-1), dict(body, attempt_id=2**63), dict(body, attempt_id="1")]:
        assert client.post(RESEND, json=malformed).status_code == 400
    accounts.update_notification_settings("user-a", enabled=False)
    assert client.post(RESEND, json=body).status_code == 409
    assert len(client.get(HISTORY + row["id"]).json["items"]) == 1
    change(client, command("delete", row))
    assert client.post(RESEND, json=body).status_code == 404
    assert not pushes


def test_resend_failure_creates_a_new_retryable_attempt_but_timeout_does_not(client, monkeypatch):
    row, = change(client, create("Market"))
    body = failure(client, row)
    failures = iter([rejected(), requests.Timeout("private ntfy URL")])

    def publish(*args):
        raise next(failures)

    monkeypatch.setattr(accounts, "_publish_push", publish)
    for expected in ["failed", "unknown"]:
        response = client.post(RESEND, json=body)
        assert response.status_code == 502 and "private ntfy URL" not in response.text
        assert client.post(RESEND, json=body).status_code == 409
        item = client.get(HISTORY + row["id"]).json["items"][0]
        assert item["resend_of"] == body["attempt_id"] and item["status"] == expected
        body["attempt_id"] = item["id"]
    assert client.post(RESEND, json=body).status_code == 409
    assert len(client.get(HISTORY + row["id"]).json["items"]) == 3


@pytest.mark.parametrize("automatic_first", [False, True])
def test_resend_and_automatic_retry_cannot_both_deliver_the_same_occurrence(
        client, rules_app, monkeypatch, automatic_first):
    row, = change(client, create("Market"))
    attempts = []

    def publish(topic, title, message, tags, *args):
        attempts.append((topic, title, message, tags))
        if len(attempts) == 1:
            raise rejected()

    monkeypatch.setattr(accounts, "_publish_push", publish)
    monitor.run_due(rules_app, FIRST)
    url = HISTORY + row["id"] + "&kind=scheduled"
    failed, = client.get(url).json["items"]
    if automatic_first:
        monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    result = client.post(RESEND, json=dict(summary_id=row["id"], attempt_id=failed["id"]))
    assert result.status_code == (409 if automatic_first else 200)
    monitor.run_due(rules_app, FIRST + timedelta(minutes=10))
    assert len(attempts) == 2 and attempts[0] == attempts[1]
    latest, original = client.get(url).json["items"]
    assert latest["status"] == "accepted" and original["recovered"]
    assert client.get(URL).json["user"][FIELD][0]["schedule"]["last_sent"] == "2032-03-01"
    monitor.run_due(rules_app, FIRST + timedelta(days=3))
    assert len(attempts) == 3


def test_resend_of_old_revision_does_not_consume_new_schedule(client, rules_app, monkeypatch, pushes):
    row, = change(client, create("Market"))
    with monkeypatch.context() as patch:
        def fail(*args):
            raise rejected()
        patch.setattr(accounts, "_publish_push", fail)
        monitor.run_due(rules_app, FIRST)
    failed, = client.get(HISTORY + row["id"]).json["items"]
    edited, = change(client, command("update", row, name="New", schedule=draft(include=["total"])))
    assert client.post(RESEND, json=dict(summary_id=row["id"], attempt_id=failed["id"])).status_code == 200
    assert client.get(URL).json["user"][FIELD] == [edited]
    monitor.run_due(rules_app, FIRST)
    assert [data["headers"]["Title"] for _, data in pushes] == ["AI Pantry | Market", "AI Pantry | New"]


def test_existing_database_upgrades_and_concurrent_claims_only_create_one_child(client):
    row, = change(client, create("Upgrade"))
    path = history.user_data_root("user-a") / "custom-push-history.sqlite3"
    db = sqlite3.connect(path)
    try:
        db.execute("""CREATE TABLE attempts (id INTEGER PRIMARY KEY AUTOINCREMENT, summary_id TEXT NOT NULL,
            attempted_at TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL, message TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'unknown', http_code INTEGER)""")
        db.execute("INSERT INTO attempts VALUES (1, ?, ?, 'test', 'Title', 'Snapshot', 'failed', 429)",
                   (row["id"], FIRST.isoformat()))
        db.commit()
    finally:
        db.close()

    def claim(_):
        try:
            return history.claim_resend("user-a", row["id"], 1)[0]
        except history.AlreadyHandled:
            return None

    with ThreadPoolExecutor(2) as executor:
        assert sorted(executor.map(claim, range(2)), key=bool) == [None, 2]
    latest, original = client.get(HISTORY + row["id"]).json["items"]
    assert latest["message"] == original["message"] == "Snapshot"
    assert latest["status"] == "unknown" and latest["resend_of"] == 1


def test_no_push_when_history_claim_is_unavailable(client, monkeypatch, pushes):
    row, = change(client, create("Offline"))
    body = failure(client, row)

    def unavailable(*args):
        raise sqlite3.OperationalError("no write access")

    monkeypatch.setattr(history, "_store", unavailable)
    assert client.post(RESEND, json=body).status_code == 503
    assert not pushes
