"""Per-summary automatic retries use the original scheduled push and a durable limit."""
from datetime import datetime, timedelta
from types import SimpleNamespace

import requests

from PushShoppingList.services import custom_schedules, custom_spending, spending_summaries as monitor
from PushShoppingList.services import user_account_service as accounts
from test_custom_push_history import HISTORY
from test_custom_push_resend import RESEND, rejected
from test_multiple_spending import (
    FIELD, FIRST, TEST_PUSH, URL, change, client, command, create, draft, migration, rules_app,
)


def policy(count=2, minutes=15):
    return {"count": count, "minutes": minutes}


def scheduled(name, count=2, minutes=15, **options):
    return dict(create(name, **options), retry=policy(count, minutes))


def provider(monkeypatch, *outcomes):
    calls = []
    failures = iter(outcomes)

    def post(url, **data):
        calls.append((url, data))
        failure = next(failures, None)
        if failure:
            raise failure
        return SimpleNamespace(raise_for_status=lambda: None)

    monkeypatch.setattr(accounts.requests, "post", post)
    return calls


def test_policy_validation_and_older_clients(client):
    row, = change(client, scheduled("Dinner", 5, 120))
    for invalid in [None, {}, True, policy(True), policy(-1), policy(6), policy(1.0), policy(2, 0),
                    policy(2, 6), policy(2, 121), policy(2, "10"), dict(policy(), extra=True)]:
        cmd = dict(create("Bad"), retry=invalid)
        assert client.post(URL, json={"custom_summary": cmd}).status_code == 400
        assert not custom_schedules.valid_collection([dict(row, retry=invalid)])
    assert client.get(URL).json["user"][FIELD] == [row]
    renamed, = change(client, command("update", row, name="New name", schedule=draft()))
    assert renamed["retry"] == policy(5, 120)
    paused, = change(client, command("pause", renamed))
    resumed, = change(client, command("resume", paused))
    assert resumed["retry"] == renamed["retry"]
    migration._validate_account_record({"user_id": "user-a", FIELD: [resumed]})
    updated, = change(client, command("update", resumed, name="New name", schedule=draft(), retry=policy(0)))
    assert updated["retry"] == policy(0)


def test_exact_limit_wait_snapshot_and_next_occurrence(client, rules_app, monkeypatch):
    row, = change(client, scheduled("Evening"))
    calls = provider(monkeypatch, rejected(), rejected(), rejected())
    builds = []

    def build(day, config):
        builds.append(day)
        return f"Original totals for {day} · version {len(builds)}"

    monkeypatch.setattr(custom_spending, "build", build)
    url = HISTORY + row["id"]
    for minute, total in [(0, 1), (5, 1), (14, 1), (15, 2), (15, 2), (29, 2), (30, 3), (45, 3), (130, 3)]:
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
        assert len(calls) == total
        rows = client.get(url).json["items"]
        if total < 3:
            assert datetime.fromisoformat(rows[0]["retry_at"]) == FIRST + timedelta(minutes=15 * total)
        assert all("retry_at" not in past for past in rows[1:])
    assert [record["retry_number"] for record in rows] == [2, 1, 0]
    assert all(record["retry_limit"] == 2 and "retry_at" not in record for record in rows)
    assert rows[1]["retried"] and not rows[0]["retried"]
    assert len(builds) == 1 and calls == [calls[0]] * 3
    assert client.get(URL).json["user"][FIELD][0]["schedule"]["last_sent"] == ""
    monitor.run_due(rules_app, FIRST + timedelta(days=3))
    assert len(calls) == 4 and len(builds) == 2 and calls[-1] != calls[0]
    assert client.get(url).json["items"][0]["retry_number"] == 0


def test_independent_delays_off_and_success_stop(client, rules_app, monkeypatch):
    change(client, scheduled("Fast", 1, 5))
    change(client, scheduled("Slow", 3, 30))
    change(client, scheduled("Off", 0))
    calls = provider(monkeypatch, rejected(), rejected(), rejected())
    for minute in [0, 5, 10, 25, 30, 35, 60]:
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
    assert [data["headers"]["Title"].split(" | ")[1] for _, data in calls] == [
        "Fast", "Slow", "Off", "Fast", "Slow"]
    assert [row["schedule"]["last_sent"] for row in client.get(URL).json["user"][FIELD]] == [
        "2032-03-01", "2032-03-01", ""]


def test_cross_midnight_retries_only_recorded_sends(client, rules_app, monkeypatch):
    row, = change(client, scheduled("Late", 2, 120, hour=23, interval=1))
    calls = provider(monkeypatch, rejected())
    start = FIRST.replace(hour=23)
    monitor.run_due(rules_app, start)
    monitor.run_due(rules_app, start + timedelta(minutes=119))
    assert len(calls) == 1
    monitor.run_due(rules_app, start + timedelta(hours=2))
    assert len(calls) == 2 and calls[0] == calls[1]
    assert client.get(URL).json["user"][FIELD][0]["schedule"]["last_sent"] == "2032-03-01"
    monitor.run_due(rules_app, start + timedelta(days=2, hours=1))
    assert len(calls) == 2  # No backfill for an occurrence with no initial attempt.
    monitor.run_due(rules_app, start + timedelta(days=3))
    assert len(calls) == 3
    assert client.get(HISTORY + row["id"]).json["items"][1]["retry_number"] == 1


def test_manual_resend_and_schedule_changes_cancel_an_outstanding_retry(client, rules_app, monkeypatch):
    change(client, scheduled("Manual"))
    change(client, scheduled("Paused"))
    change(client, scheduled("Edited"))
    manual, paused, edited, deleted = change(client, scheduled("Deleted"))
    calls = provider(monkeypatch, *[rejected() for _ in range(4)])
    monitor.run_due(rules_app, FIRST)
    url = HISTORY + manual["id"]
    failed, = client.get(url).json["items"]
    assert "retry_at" in failed
    assert client.post(RESEND, json={"summary_id": manual["id"], "attempt_id": failed["id"]}).status_code == 200
    assert all("retry_at" not in item for item in client.get(url).json["items"])
    change(client, command("pause", paused))
    assert "retry_at" not in client.get(HISTORY + paused["id"]).json["items"][0]
    change(client, command("update", edited, name="New", schedule=draft(hour=19), retry=policy(0)))
    change(client, command("delete", deleted))
    monitor.run_due(rules_app, FIRST + timedelta(minutes=15))
    assert len(calls) == 5 and calls[0] == calls[-1]


def test_no_automatic_retries_for_manual_tests_or_uncertain_results(client, rules_app, monkeypatch):
    row, = change(client, scheduled("Market"))
    calls = provider(monkeypatch, rejected(), requests.Timeout())
    result = client.post(TEST_PUSH, json={"id":row["id"], "revision":row["revision"]})
    assert result.status_code == 502
    for minute in [0, 5, 15, 30]:
        monitor.run_due(rules_app, FIRST + timedelta(minutes=minute))
    assert len(calls) == 2
    records = client.get(HISTORY + row["id"]).json["items"]
    assert [(r["kind"], r["status"]) for r in records] == [("scheduled", "unknown"), ("test", "failed")]
    assert not any("retry_at" in r for r in records)


def test_expired_attempt_no_longer_advertises_a_pending_retry(client, rules_app, monkeypatch):
    from PushShoppingList.services import custom_push_history as history

    row, = change(client, scheduled("Expiry"))
    calls = provider(monkeypatch, rejected())
    monitor.run_due(rules_app, FIRST)

    class AfterWindow(datetime):
        @classmethod
        def now(cls, tz=None):
            return (FIRST + timedelta(days=1)).astimezone(tz)

    monkeypatch.setattr(history, "datetime", AfterWindow)
    monitor.run_due(rules_app, FIRST + timedelta(days=1))
    item, = client.get(HISTORY + row["id"]).json["items"]
    assert "retry_at" not in item and item["status"] == "failed"
    assert len(calls) == 1
