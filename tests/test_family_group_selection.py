"""Group selection shares the directory, planner lock and history with member edits."""
import json
from pathlib import Path

import pytest

from PushShoppingList.services import meal_plan_service as service
from test_family_members import scoped_client, sign_in, isolated_plan, family_batch
from test_ingredient_image_lightbox import run_browser
from test_rules_editor import rules_app
from test_store_permissions import sign_in as login
from test_workspace_history import client, entries, move

GROUPS = "/api/meal-plan/groups"
MEMBERS = "/api/meal-plan/members"
BATCH = GROUPS + "/bulk"


def review(groups):
    return [{"id": g["id"], "name": g["name"]} for g in groups]


def create_group(c, name):
    return c.post(GROUPS, json={"name": name}).json["group"]


def test_group_batch_history(client):
    groups = [create_group(client, name) for name in ("Lunch", "Dinner")]
    member = client.post(MEMBERS, json={"name": "Pat", "group_ids": [groups[1]["id"]]}).json["member"]
    body = dict(archived=True, changes=review(groups))
    assert client.patch(BATCH, json=body).status_code == 200
    assert client.get(GROUPS).json["groups"] == []
    assert len(entries(client, "family")["undo"]) == 1
    assert client.patch(GROUPS + "/" + groups[0]["id"], json={"name": "Weekend"}).status_code == 200
    move(client, "family")
    assert [g["name"] for g in client.get(GROUPS).json["groups"]] == ["Weekend", "Dinner"]
    move(client, "family", "redo")
    assert not client.get(GROUPS).json["groups"]
    assert client.get(MEMBERS).json["members"] == [member]
    assert client.patch(GROUPS + "/" + groups[1]["id"], json={"archived": False}).status_code == 200
    move(client, "family", status=409)
    assert client.get(GROUPS).json["groups"] == [groups[1]]


def test_groups_scope_and_stale_review(scoped_client):
    c = scoped_client
    assert c.patch(BATCH, json={}).status_code == 403
    sign_in(c, "one")
    foreign = create_group(c, "Foreign")
    for user, guest in [("two", False), ("demo", True)]:
        sign_in(c, user, guest)
        groups = [create_group(c, name) for name in ("One", "Two")]
        body = dict(archived=True, changes=review(groups))
        assert c.patch(BATCH + "?viewer_user_id=one", json=body).status_code == 403
        for invalid in [[], review([groups[0], foreign]), review(groups * 2), [groups[0]], [None]]:
            assert c.patch(BATCH, json=dict(body, changes=invalid)).status_code == 400
        assert c.patch(BATCH, json=dict(body, archived=1)).status_code == 400
        assert c.get(GROUPS).json["groups"] == groups
        assert c.patch(GROUPS + "/" + groups[1]["id"], json={"name": "Updated"}).status_code == 200
        assert c.patch(BATCH, json=body).status_code == 409
        groups[1]["name"] = "Updated"
        assert c.get(GROUPS).json["groups"] == groups
        body["changes"] = review(groups)
        assert c.patch(BATCH, json=body).status_code == 200
        assert c.patch(BATCH, json=dict(body, archived=False)).status_code == 200
        assert c.get(GROUPS).json["groups"] == groups


def test_group_membership_review_never_changes_unreviewed_or_stale_groups(client):
    a, b = (create_group(client, name) for name in ("First", "Second"))
    people = client.post(MEMBERS + "/bulk", json={"members": [{"name": "Alex"}, {"name": "Jamie"}]}).json["members"]
    body = dict(field="group_ids", reviewed_groups=review([a]), changes=[
        dict(id=m["id"], expected=[], value=[a["id"], b["id"]]) for m in people])
    assert client.patch(MEMBERS + "/bulk", json=body).status_code == 400
    body["reviewed_groups"] = review([a, b])
    assert client.patch(GROUPS + "/" + b["id"], json={"name": "Renamed"}).status_code == 200
    assert client.patch(MEMBERS + "/bulk", json=body).status_code == 409
    body["reviewed_groups"][1]["name"] = "Renamed"
    assert client.patch(GROUPS + "/" + a["id"], json={"archived": True}).status_code == 200
    assert client.patch(MEMBERS + "/bulk", json=body).status_code == 409
    assert client.get(MEMBERS).json["members"] == people
    assert not entries(client, "family")["undo"]


def test_groups_atomic_and_meals_unchanged(isolated_plan, monkeypatch):
    groups = [service.add_meal_plan_group(name) for name in ("Lunch", "Dinner", "Snacks")]
    member = service.add_meal_plan_members_bulk([{"name": "Alex"}], group_ids=[g["id"] for g in groups])[0]
    family_batch(member)
    service.update_meal_plan_group(groups[-1]["id"], archived=True)
    before = service.load_meal_plan()
    assert before["meals"][0]["member_portions"]
    calls = []
    save = service.save_meal_plan

    def record(plan):
        calls.append(plan)
        return save(plan)

    monkeypatch.setattr(service, "save_meal_plan", record)
    with pytest.raises(service.FamilyEditConflict):
        service.set_meal_plan_groups_archived(True, review(groups))
    assert not calls
    service.set_meal_plan_groups_archived(True, review(groups[:2]))
    assert len(calls) == 1
    assert service.load_meal_plan() == dict(before, groups=[dict(g, archived=True) for g in groups])
    service.set_meal_plan_groups_archived(False, review(groups[:2]))
    assert len(calls) == 2
    assert service.load_meal_plan() == before


def test_family_group_selection_browser(rules_app):
    c = rules_app.test_client()
    login(c, "user-a")
    groups = [create_group(c, name) for name in (
        "Weekday Dinners", "Weekend Breakfasts", "Family Gatherings", "After School", "Teen Meals",
        "Sunday Supper", "Picnic", "Kids", "Snacks", "Quick Lunches", "Office Lunches", "Holiday Meals")]
    ids = [g["id"] for g in groups]
    for name, selected in [("Alex", ids[:4]), ("Jamie", [ids[0], ids[3]]), ("Morgan", []), ("Sam", ids[:1])]:
        member = c.post(MEMBERS, json={"name": name, "group_ids": selected}).json["member"]
        if name == "Sam":
            assert c.patch(MEMBERS + "/" + member["id"], json={"archived": True}).status_code == 200
    assert c.patch(GROUPS + "/" + ids[-1], json={"archived": True}).status_code == 200
    cookie = c.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "family_group_selection.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    }, timeout=300)
    assert result["errors"] == []
    saved = c.get(MEMBERS + "?include_archived=true").json
    assert [m["group_ids"] for m in saved["members"]] == [ids[:4], [ids[3]], ids[:3], ids[:1]]
    assert [g["id"] for g in saved["groups"] if g["archived"]] == ids[-1:]
