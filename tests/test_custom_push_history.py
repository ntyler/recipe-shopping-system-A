"""Custom history records actual attempts, separately from schedule state."""
from datetime import datetime, timedelta
import sqlite3
from types import SimpleNamespace

import requests

from PushShoppingList.services import custom_push_history as history
from PushShoppingList.services import spending_summaries as monitor, user_account_service as accounts
from test_multiple_spending import (
    FIELD, FIRST, PREVIEW, TEST_PUSH, URL, change, client, command, create, draft, pushes, rules_app, signed_in,
)

HISTORY = "/account/notifications/custom-history?viewer_user_id=user-a&summary_id="


def test_saved_and_scheduled_messages_are_immutable_and_private(client, rules_app, pushes):
    first, = change(client, create("Market", include=["stores"]))
    url = HISTORY + first["id"]
    assert client.post(PREVIEW + first["id"], json=draft()).status_code == 200
    assert client.get(url).json["items"] == []
    target = dict(id=first["id"], revision=first["revision"])
    assert client.post(TEST_PUSH, json=target).status_code == 200
    monitor.run_due(rules_app, FIRST)
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    updated, = change(client, command("update", first, name="New name", schedule=draft(include=["categories"])))
    _, other = change(client, create("Other"))
    assert client.post(TEST_PUSH, json=target).status_code == 409
    result = client.get(url)
    assert result.cache_control.private and result.cache_control.no_store
    scheduled, manual = result.json["items"]
    assert [scheduled["kind"], manual["kind"]] == ["scheduled", "test"]
    assert len(pushes) == 2
    for item, (_, push) in zip([manual, scheduled], pushes):
        assert datetime.fromisoformat(item["attempted_at"]).utcoffset() == timedelta()
        assert item["title"] == push["headers"]["Title"] == "AI Pantry | Market"
        assert item["message"] == push["data"].decode()
        assert item["status"] == "accepted"
    assert client.get(url + "&kind=test").json["items"] == [manual]
    assert client.get(url + "&kind=scheduled").json["items"] == [scheduled]
    assert client.get(HISTORY + other["id"]).json["items"] == []
    assert scheduled["message"] not in client.get(URL).text
    assert client.get(URL).json["user"]["notification_topic"] not in result.text
    stranger = signed_in(rules_app, "user-b")
    assert stranger.get(url).status_code == 403
    assert stranger.get(url.replace("user-a", "user-b")).status_code == 404
    assert rules_app.test_client().get(url, headers={"Accept": "application/json"}).status_code in (401, 403)
    change(client, command("delete", updated))
    assert client.get(url).status_code == 404
    assert history.page("user-a", first["id"])["items"] == []


def test_failed_and_uncertain_attempts_do_not_consume_the_send(client, rules_app, monkeypatch):
    row, = change(client, create("Delivery"))
    url = HISTORY + row["id"]
    responses = iter([requests.HTTPError("private_topic", response=SimpleNamespace(status_code=429)),
                      requests.Timeout("private_topic"), None])

    def publish(*args, **kwargs):
        failure = next(responses)
        if failure:
            raise failure
        return SimpleNamespace(raise_for_status=lambda: None)

    monkeypatch.setattr(accounts.requests, "post", publish)
    for minutes in [0, 5, 10, 15]:
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minutes))
    response = client.get(url)
    assert "private_topic" not in response.text
    assert [(i["status"], i["http_code"]) for i in response.json["items"]] == [
        ("accepted", None), ("unknown", None), ("failed", 429)]
    assert client.get(URL).json["user"][FIELD][0]["schedule"]["last_sent"] == "2032-03-01"


def test_draft_tests_follow_only_the_saved_draft(client, pushes):
    key = "0" * 32
    for token in (key, "1" * 32):
        assert client.post(TEST_PUSH, json=dict(name="Draft", schedule=draft(), draft_key=token)).status_code == 200
    assert not client.get(URL).json["user"][FIELD]
    assert client.get(HISTORY + "draft:" + key).status_code == 404
    assert client.post(TEST_PUSH, json=dict(name="Draft", schedule=draft(), draft_key="invalid")).status_code == 400
    saved, = change(client, dict(create("Saved"), draft_key=key))
    paused, = change(client, command("pause", saved))
    assert client.post(TEST_PUSH, json=dict(id=paused["id"], revision=paused["revision"])).status_code == 200
    result = client.get(HISTORY + saved["id"]).json
    assert [row["title"] for row in result["items"]] == ["AI Pantry | Saved", "AI Pantry | Draft"]
    assert all(row["kind"] == "test" for row in result["items"])
    assert key not in client.get(URL).text


def test_paging_stays_stable_during_new_sends_and_is_account_scoped(client):
    row, = change(client, create("Pages"))
    url = HISTORY + row["id"]
    with history.attempt("user-b", row["id"], "test", "Private", "Another account"):
        pass
    for i in range(history.PAGE_SIZE + 1):
        with history.attempt("user-a", row["id"], "test", "Title", str(i)):
            pass
    page = client.get(url).json
    assert len(page["items"]) == history.PAGE_SIZE
    with history.attempt("user-a", row["id"], "test", "Title", "new"):
        pass
    older = client.get(url + "&before=" + str(page["next_before"])).json
    assert older["next_before"] is None
    assert [x["message"] for x in older["items"]] == ["0"]
    for bad in ["before=-1", "before=9223372036854775808", "before=abc", "kind=x"]:
        assert client.get(url + "&" + bad).status_code == 400


def test_log_failure_cannot_duplicate_a_push(client, rules_app, pushes, monkeypatch):
    row, = change(client, create("Delivery"))

    def unavailable(*args):
        raise sqlite3.OperationalError("disk unavailable")

    monkeypatch.setattr(history, "_store", unavailable)
    monitor.run_due(rules_app, FIRST)
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    assert len(pushes) == 1
    assert client.get(HISTORY + row["id"]).status_code == 503


def test_legacy_history_survives_migration_and_disabled_push(client, pushes):
    result = accounts.update_notification_settings(
        "user-a", preferences={"custom_spending": True}, custom_schedule=draft())
    legacy, = result["user"][FIELD]
    assert legacy["id"] == "original"
    assert client.post(TEST_PUSH, json={"id": "original", "revision": 1}).status_code == 200
    original, new = change(client, create("Another summary"))
    assert original == legacy
    accounts.update_notification_settings("user-a", enabled=False)
    assert client.post(TEST_PUSH, json={"id": "original", "revision": 1}).status_code == 409
    saved, = client.get(HISTORY + "original").json["items"]
    assert saved["message"] == pushes[0][1]["data"].decode()
    assert client.get(HISTORY + new["id"]).json["items"] == []


def test_failed_test_records_only_the_payload_and_provider_status(client, monkeypatch):
    row, = change(client, create("Test failure"))

    def reject(*args, **kwargs):
        raise requests.HTTPError("secret subscription", response=SimpleNamespace(status_code=403))

    monkeypatch.setattr(accounts.requests, "post", reject)
    assert client.post(TEST_PUSH, json=dict(id=row["id"], revision=row["revision"])).status_code == 502
    result = client.get(HISTORY + row["id"])
    item, = result.json["items"]
    assert (item["kind"], item["status"], item["http_code"]) == ("test", "failed", 403)
    assert item["title"] == "AI Pantry | Test failure" and item["message"]
    assert "secret subscription" not in result.text
    assert client.get(URL).json["user"][FIELD] == [row]
