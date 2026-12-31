"""Batch editing changes existing household records, never a scheduled meal."""
import json
from pathlib import Path

import pytest

from PushShoppingList.services import meal_plan_service as service
from test_family_members import scoped_client, sign_in, isolated_plan, family_batch
from test_ingredient_image_lightbox import run_browser
from test_rules_editor import rules_app
from test_store_permissions import sign_in as login
from test_workspace_history import client, entries, move

API = "/api/meal-plan/members"
BATCH = API + "/bulk"


def change(member, field, value):
    return dict(id=member["id"], expected=member[field], value=value)


def test_batch_undo_and_conflicts(client):
    members = client.post(BATCH, json={"members": [{"name": "One"}, {"name": "Two"}]}).json["members"]
    body = dict(field="default_portion", changes=[change(m, "default_portion", 1.25) for m in members])
    result = client.patch(BATCH, json=body)
    assert result.status_code == 200, result.json
    assert len(entries(client, "family")["undo"]) == 1
    assert client.patch(BATCH, json=body).status_code == 200
    assert len(entries(client, "family")["undo"]) == 1
    endpoint = API + "/" + members[0]["id"]
    assert client.patch(endpoint, json={"first_name": "New"}).status_code == 200
    move(client, "family")
    current = client.get(API).json["members"]
    assert [m["default_portion"] for m in current] == [1, 1]
    assert current[0]["first_name"] == "New"
    move(client, "family", "redo")
    assert client.patch(endpoint, json={"default_portion": 3}).status_code == 200
    move(client, "family", status=409)
    assert [m["default_portion"] for m in client.get(API).json["members"]] == [3, 1.25]
    assert client.patch(BATCH, json=body).status_code == 409


def test_batch_groups_and_archive_history(client):
    group = client.post("/api/meal-plan/groups", json={"name": "Lunch"}).json["group"]
    members = client.post(BATCH, json={"members": [{"name": "One"}, {"name": "Two"}]}).json["members"]
    for field, value in [("group_ids", [group["id"]]), ("archived", True)]:
        response = client.patch(BATCH, json=dict(field=field, changes=[change(m, field, value) for m in members]))
        assert response.status_code == 200
    assert not client.get(API).json["members"]
    move(client, "family")
    assert all(m["group_ids"] == [group["id"]] for m in client.get(API).json["members"])
    move(client, "family")
    assert all(m["group_ids"] == [] for m in client.get(API).json["members"])
    client.patch("/api/meal-plan/groups/" + group["id"], json={"archived": True})
    move(client, "family", "redo", status=409)


def test_batch_scope(scoped_client):
    c = scoped_client
    assert c.patch(BATCH, json={}).status_code == 403
    sign_in(c, "one")
    foreign = c.post(API, json={"name": "First"}).json["member"]
    foreign_group = c.post("/api/meal-plan/groups", json={"name": "Elsewhere"}).json["group"]
    for user, guest in [("two", False), ("demo", True)]:
        sign_in(c, user, guest)
        local = c.post(API, json={"name": "Local"}).json["member"]
        changes = [change(local, "archived", True)]
        body = dict(field="archived", changes=changes)
        assert c.patch(BATCH+"?viewer_user_id=one", json=body).status_code == 403
        for invalid in [changes * 2, changes + [change(foreign, "archived", True)]]:
            assert c.patch(BATCH, json=dict(body, changes=invalid)).status_code == 400
        assert c.patch(BATCH, json=dict(field="group_ids", changes=[
            change(local, "group_ids", [foreign_group["id"]])])).status_code == 400
        assert c.get(API).json["members"] == [local]
        assert c.patch(BATCH, json=body).status_code == 200
        assert c.get(API).json["members"] == []


def test_batch_is_atomic(isolated_plan, monkeypatch):
    members = service.add_meal_plan_members_bulk([{"name": "One"}, {"name": "Two"}])
    family_batch(members[0])
    before = service.load_meal_plan()
    assert before["meals"][0]["member_portions"]
    calls = []
    save = service.save_meal_plan

    def record(data):
        calls.append(data)
        return save(data)

    monkeypatch.setattr(service, "save_meal_plan", record)
    for field, invalid in [("archived", 1), ("group_ids", ["foreign"]), ("default_portion", -1),
                           ("default_portion", True), ("default_portion", "NaN"), ("name", "Rename")]:
        with pytest.raises(ValueError):
            service.update_meal_plan_members_bulk(field, [change(members[0], field, members[0][field]),
                                                          change(members[1], field, invalid)])
    assert not calls
    service.update_meal_plan_members_bulk("default_portion", [change(m, "default_portion", .5) for m in members])
    assert len(calls) == 1
    service.update_meal_plan_members_bulk("archived", [change(m, "archived", True) for m in members])
    assert len(calls) == 2
    assert service.load_meal_plan()["meals"] == before["meals"]


def test_preserve_archived_groups_and_reject_mixed_archive_actions(isolated_plan):
    group_id = service.add_meal_plan_group("Past group")["id"]
    current = service.add_meal_plan_group("Current group")["id"]
    a, b = service.add_meal_plan_members_bulk([{"name": "A"}, {"name": "B"}], group_ids=[group_id])
    service.update_meal_plan_group(group_id, archived=True)
    with pytest.raises(service.FamilyEditConflict):
        service.update_meal_plan_members_bulk("group_ids", [
            change(a, "group_ids", [group_id, current]), change(b, "group_ids", [current])])
    assert service.load_meal_plan()["members"][0]["group_ids"] == [group_id]
    service.update_meal_plan_members_bulk("group_ids", [change(a, "group_ids", [group_id, current])])
    b = service.update_meal_plan_member(b["id"], archived=True)
    with pytest.raises(ValueError):
        service.update_meal_plan_members_bulk("archived", [change(a, "archived", True), change(b, "archived", False)])
    with pytest.raises(service.FamilyEditConflict):
        service.update_meal_plan_members_bulk("default_portion", [change(b, "default_portion", 2)])
    assert [m["archived"] for m in service.load_meal_plan()["members"]] == [False, True]


def test_family_selection_browser(rules_app):
    c = rules_app.test_client()
    login(c, "user-a")
    group = c.post("/api/meal-plan/groups", json={"name": "Weekdays"}).json["group"]
    c.post("/api/meal-plan/groups", json={"name": "Sunday dinner"})
    people = [{"name": n} for n in ("Alex", "Jamie", "Morgan", "Pat", "Riley", "Taylor", "Kai", "Lee",
                                    "Finley", "Jordan", "Sam", "Jody", "Chris")]
    people[1]["default_portion"] = .5
    members = c.post(BATCH, json={"members": people}).json["members"]
    assert c.patch(API + "/" + members[0]["id"], json={"group_ids": [group["id"]]}).status_code == 200
    assert c.patch(API + "/" + members[-1]["id"], json={"archived": True}).status_code == 200
    cookie = c.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "family_selection.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    }, timeout=300)
    assert result["errors"] == []
    saved = {m["name"]: m for m in c.get(API + "?include_archived=true").json["members"]}
    assert len(saved) == 13
    assert saved["Alex"]["default_portion"] == 1.5
    assert saved["Jamie"]["default_portion"] == 1.75
    assert saved["Alex"]["group_ids"] == [group["id"]]
    assert not saved["Jamie"]["group_ids"]
    assert saved["Chris"]["archived"]
    assert not saved["Alex"]["archived"]
