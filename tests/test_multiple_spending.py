"""Independent named recaps, legacy adoption and per-recipient delivery state."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from PushShoppingList.services import account_data_migration_service as migration
from PushShoppingList.services import custom_schedules, custom_spending as custom
from PushShoppingList.services import spending_summaries as monitor, user_account_service as accounts
from test_notification_settings_sync import rules_app, signed_in

FIRST = datetime(2032, 3, 1, 14, tzinfo=timezone.utc)
URL = "/account/notifications?viewer_user_id=user-a"
PREVIEW = "/account/notifications/custom-preview?viewer_user_id=user-a&summary_id="
FIELD = custom_schedules.FIELD


def draft(**changes):
    return {**custom.DEFAULT, "hour": 14, "unit": "days", "interval": 3, **changes}


def create(name, **changes):
    return dict(action="create", name=name, schedule=draft(**changes))


def command(action, row, **changes):
    return dict(action=action, id=row["id"], revision=row["revision"], **changes)


@pytest.fixture
def client(rules_app, monkeypatch):
    from PushShoppingList.routes import account_routes

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return (FIRST - timedelta(minutes=1)).astimezone(tz)

    monkeypatch.setattr(accounts, "datetime", Clock)
    monkeypatch.setattr(account_routes, "datetime", Clock)
    accounts.update_notification_settings("user-a", enabled=True)
    return signed_in(rules_app)


def change(client, action):
    response = client.post(URL, json={"custom_summary": action})
    assert response.status_code == 200, response.json.get("errors")
    return response.json["user"][FIELD]


def test_saved_summary_becomes_first_item_without_losing_its_anchor_or_last_send(client):
    old = accounts.update_notification_settings(
        "user-a", preferences={"custom_spending": True}, custom_schedule=draft())
    original = old["user"]["custom_spending_schedule"]
    accounts.record_notification_sent("user-a", summary_sent=("custom_spending", "2032-03-01"))
    accounts.update_notification_settings("user-a", preferences={"custom_spending": False})
    before = client.get(URL).json["user"][FIELD]
    assert before[0]["schedule"] == dict(original, last_sent="2032-03-01")
    assert not before[0]["enabled"]
    assert FIELD not in accounts.find_user_by_id("user-a")
    first, second = change(client, create("Weekly", unit="weeks", weekday=1))
    assert first == before[0] and second["enabled"]
    assert "custom_spending_schedule" not in accounts.find_user_by_id("user-a")
    response = client.post(PREVIEW + first["id"], json=draft())
    assert response.json["next_on"] == "2032-03-04"
    assert client.post(PREVIEW + "new", json=draft()).json["next_on"] == "2032-03-01"
    assert client.post(URL, json={"custom_spending_schedule": draft()}).status_code == 409
    assert change(client, command("delete", first)) == [second]
    assert change(client, command("delete", second)) == []
    assert not client.get(URL).json["user"]["notification_preferences"]["custom_spending"]
    assert not custom_schedules.entries(accounts.find_user_by_id("user-a"))


def test_edits_are_scoped_and_do_not_resume_a_paused_summary(client, rules_app):
    first, = change(client, create("Groceries", include=["budget"]))
    _, other = change(client, create("Shopping", include=["stores"]))
    paused, preserved = change(client, command("pause", first))
    assert not paused["enabled"] and preserved == other
    assert client.post(URL, json={"custom_summary": command("delete", first)}).status_code == 409
    settings = draft(unit="months", interval=1, monthday=31, period=dict(kind="last_month"),
                     compare=dict(kind="year_ago"), include=["total", "change"])
    changed, preserved = change(client, command("update", paused, name="Month end", schedule=settings))
    assert not changed["enabled"] and changed["schedule"]["starts_on"] == "2032-03-31"
    assert changed["schedule"]["compare"] == {"kind": "year_ago"} and preserved == other
    assert client.post(PREVIEW + "missing", json=settings).status_code == 409
    url = URL + "&custom_preview=UTC&summary_id="
    assert client.get(url + "missing").status_code == 404
    assert client.get(url + changed["id"]).json["title"] == "AI Pantry | Month end"
    assert client.get(url + other["id"]).json["title"] == "AI Pantry | Shopping"
    stranger = signed_in(rules_app, "user-b")
    deletion = {"custom_summary": command("delete", changed)}
    assert stranger.post(URL, json=deletion).status_code == 403
    assert stranger.post("/account/notifications?viewer_user_id=user-b", json=deletion).status_code == 409
    assert stranger.post(PREVIEW + changed["id"], json=draft()).status_code == 403
    resumed, preserved = change(client, command("resume", changed))
    assert resumed["enabled"] and preserved == other
    assert client.get(URL).json["user"][FIELD] == [resumed, other]


def test_validation_rejects_ambiguous_or_untrusted_fields_without_writing(client):
    first, = change(client, create("Market"))
    invalid = [None, [], {}, create(""), create("market"), create(" " * 3), create("x" * 61),
               create("Bad\nheader"), create("Plan", include=[]), create("Plan", interval=0),
               dict(create("Plan"), id=first["id"]), dict(create("Plan"), enabled=True),
               dict(create("Plan"), schedule=dict(draft(), last_sent="2032-01-01")),
               dict(command("pause", first), schedule={}), {"action": "erase"}]
    for action in invalid:
        assert client.post(URL, json={"custom_summary": action}).status_code == 400
    assert client.get(URL).json["user"][FIELD] == [first]
    record = {"user_id": "user-a", FIELD: [first]}
    migration._validate_account_record(record)
    assert migration._split_account_record(record)[0][FIELD] == [first]
    for key, value in [("id", "bogus"), ("revision", True), ("enabled", 1), ("schedule", {})]:
        bad = deepcopy(first)
        bad[key] = value
        assert not custom_schedules.valid_collection([bad])
    assert not custom_schedules.valid_collection([first, first])


def test_same_hour_deliveries_retry_and_advance_independently(client, rules_app, monkeypatch):
    a, = change(client, create("Market trips", include=["stores"]))
    _, b = change(client, create("Weekly", unit="weeks", weekday=0, interval=1, include=["categories"]))
    sent = []

    def publish(url, **params):
        sent.append((params["headers"]["Title"], params["data"].decode()))
        if len(sent) == 1:
            raise TimeoutError
        return SimpleNamespace(raise_for_status=lambda: None)

    monkeypatch.setattr(accounts.requests, "post", publish)
    monkeypatch.setattr(custom, "build", lambda day, config: config["include"][0])
    monitor.run_due(rules_app, FIRST)
    rows = client.get(URL).json["user"][FIELD]
    assert [r["schedule"]["last_sent"] for r in rows] == ["", "2032-03-01"]
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    monitor.run_due(rules_app, FIRST + timedelta(minutes=10))
    assert sent == [("AI Pantry | Market trips", "stores"), ("AI Pantry | Weekly", "categories"),
                    ("AI Pantry | Market trips", "stores")]
    paused, other = change(client, command("pause", a))
    assert paused["schedule"]["last_sent"] == other["schedule"]["last_sent"] == "2032-03-01"
    monitor.run_due(rules_app, FIRST + timedelta(days=3))
    assert len(sent) == 3
    monitor.run_due(rules_app, FIRST + timedelta(days=7))
    assert len(sent) == 4 and sent[-1] == sent[1]
    accounts.update_notification_settings("user-a", enabled=False)
    monitor.run_due(rules_app, FIRST + timedelta(days=14))
    assert len(sent) == 4
    rows = accounts.update_notification_settings("user-a", enabled=True)["user"][FIELD]
    assert not rows[0]["enabled"] and rows[1]["enabled"]
    assert rows[1]["id"] == b["id"]


def test_deletion_during_build_cancels_only_that_delivery(client, rules_app, monkeypatch):
    first, = change(client, create("Old", include=["stores"]))
    _, other = change(client, create("Café", include=["total"]))
    sent = []

    def build(day, schedule):
        if schedule["include"] == ["stores"]:
            accounts.update_notification_settings("user-a", custom_summary=command("delete", first))
        return "Spending"

    def publish(url, **params):
        sent.append(params["data"].decode())
        return SimpleNamespace(raise_for_status=lambda: None)

    monkeypatch.setattr(custom, "build", build)
    monkeypatch.setattr(accounts.requests, "post", publish)
    monitor.run_due(rules_app, FIRST)
    assert sent == ["Café\nSpending"]
    survivor, = client.get(URL).json["user"][FIELD]
    assert survivor["id"] == other["id"] and survivor["schedule"]["last_sent"] == "2032-03-01"


TEST_PUSH = "/account/notifications/custom-test?viewer_user_id=user-a"


@pytest.fixture
def pushes(monkeypatch):
    sent = []

    def publish(url, **params):
        sent.append((url, params))
        return SimpleNamespace(raise_for_status=lambda: None)

    monkeypatch.setattr(accounts.requests, "post", publish)
    return sent


def test_draft_and_saved_tests_match_the_real_delivery_without_consuming_it(client, rules_app, monkeypatch, pushes):
    # The same instant falls on March 2 in the summary's time zone.
    options = draft(timezone="Pacific/Kiritimati", hour=4, interval=1, include=["stores"],
                    period={"kind": "today"})
    item = dict(name="Grocery check", schedule=options)
    monkeypatch.setattr(custom, "build", lambda day, schedule: f"{day} {schedule['include'][0]}")
    before = client.get(URL).json["user"]
    result = client.post(TEST_PUSH, json=item)
    assert result.status_code == 200 and result.json["success"]
    assert result.cache_control.no_store and result.json["last_test_notification_label"]
    user = client.get(URL).json["user"]
    assert user[FIELD] == [] and user["notification_preferences"] == before["notification_preferences"]
    assert pushes == [("https://ntfy.sh/" + user["notification_topic"], {
        "headers": {"Tags": "shopping_cart", "Title": "AI Pantry | Grocery check"},
        "data": b"2032-03-02 stores", "timeout": 5})]

    row, = change(client, dict(action="create", **item))
    target = dict(id=row["id"], revision=row["revision"])
    assert client.post(TEST_PUSH, json=target).status_code == 200
    assert client.get(URL).json["user"][FIELD] == [row]
    monitor.run_due(rules_app, FIRST)
    monitor.run_due(rules_app, FIRST + timedelta(minutes=5))
    assert len(pushes) == 3 and pushes[0] == pushes[1] == pushes[2]
    assert client.get(URL).json["user"][FIELD][0]["schedule"]["last_sent"] == "2032-03-02"


def test_paused_and_edited_tests_are_independent_and_use_the_selected_fields(client, pushes):
    first, = change(client, create("Unrelated", include=["total"]))
    _, second = change(client, create("Market", include=["stores"]))
    _, paused = change(client, command("pause", second))
    accounts.update_notification_settings("user-a", preferences={"all_notifications": False})
    before = client.get(URL).json["user"]
    target = dict(id=paused["id"], revision=paused["revision"])
    assert client.post(TEST_PUSH, json=target).status_code == 200
    assert pushes[-1][1]["headers"]["Title"] == "AI Pantry | Market"
    assert b"No store breakdown available" in pushes[-1][1]["data"]
    edited = dict(target, name="Café", schedule=draft(include=["categories"]))
    assert client.post(TEST_PUSH, json=edited).status_code == 200
    assert pushes[-1][1]["headers"]["Title"] == custom.TITLE
    assert pushes[-1][1]["data"].decode().startswith("Café\n")
    assert b"No category breakdown available" in pushes[-1][1]["data"]
    after = client.get(URL).json["user"]
    assert after[FIELD] == before[FIELD] == [first, paused]
    assert after["notification_preferences"] == before["notification_preferences"]
    assert not after[FIELD][-1]["enabled"] and not after["notification_preferences"]["all_notifications"]


def test_manual_push_rejects_stale_cross_account_or_forged_settings(client, rules_app, pushes):
    row, = change(client, create("Budget"))
    target = dict(id=row["id"], revision=row["revision"])
    stranger = signed_in(rules_app, "user-b")
    accounts.update_notification_settings("user-b", enabled=True)
    assert stranger.post(TEST_PUSH, json=target).status_code == 403
    assert stranger.post(TEST_PUSH.replace("user-a", "user-b"), json=target).status_code == 409
    assert rules_app.test_client().post(TEST_PUSH, json=target, headers={"Accept":"application/json"}).status_code in (401, 403)
    for invalid in [{}, dict(target, message="arbitrary"), dict(name="Bad\nName", schedule=draft()),
                    dict(name="Trial", schedule=draft(hour=24)), dict(name="Trial", schedule=draft(include=[])),
                    dict(name="Trial", schedule=draft(), topic="someone-else"), dict(name="Trial", schedule=row["schedule"])]:
        assert client.post(TEST_PUSH, json=invalid).status_code == 400
    changed, = change(client, command("pause", row))
    assert client.post(TEST_PUSH, json=target).status_code == 409
    change(client, command("delete", changed))
    assert client.post(TEST_PUSH, json=dict(target, revision=changed["revision"])).status_code == 409
    accounts.update_notification_settings("user-a", enabled=False)
    assert client.post(TEST_PUSH, json=dict(name="Trial", schedule=draft())).status_code == 409
    assert not pushes


def test_manual_push_rechecks_edits_and_handles_provider_failure(client, monkeypatch, pushes):
    row, = change(client, create("Delivery"))
    target = dict(id=row["id"], revision=row["revision"])

    def modify(day, schedule):
        accounts.update_notification_settings("user-a", custom_summary=command("pause", row))
        return "Outdated"

    monkeypatch.setattr(custom, "build", modify)
    assert client.post(TEST_PUSH, json=target).status_code == 409
    assert not pushes

    def timeout(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(custom, "build", lambda day, schedule: "Sample")
    monkeypatch.setattr(accounts.requests, "post", timeout)
    before = client.get(URL).json["user"]
    failed = client.post(TEST_PUSH, json={"name": "Draft", "schedule": draft()})
    assert failed.status_code == 502 and not failed.json["success"]
    assert client.get(URL).json["user"] == before
