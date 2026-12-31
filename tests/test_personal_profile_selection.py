"""Use temporary account data, including for browser and edit-history checks."""
from pathlib import Path
import os

from test_food_profiles import client
from test_rules_editor import rules_app
from test_personal_profiles import URL, read, change
from test_ingredient_image_lightbox import run_browser
from PushShoppingList.services import personal_profiles


def people(client):
    return [change(client, "create", name=name)["people"][-1]["id"] for name in ("Alex", "Jamie", "Sam")]


def review(client, operation, ids, **options):
    state = read(client)
    body = dict(action="batch", revision=state["revision"], operation=operation, people=ids, **options)
    res = client.post(URL, json=body)
    assert res.status_code == 200, res.data
    assert state == read(client)
    return dict(body, confirm=res.json["preview"])


def apply(client, operation, ids, **options):
    body = review(client, operation, ids, **options)
    res = client.post(URL, json=body)
    assert res.status_code == 200, res.data
    return body["confirm"]


def test_selection_pins_archive_and_rollback(client, monkeypatch):
    a, b, c = people(client)
    apply(client, "pin", [a, c], list="current")
    apply(client, "select", [a, b])
    before = read(client)
    assert before["selected"] == [a, b] and before["lists"]["current"] == [a, c]
    body = review(client, "archive", ["me", a, b])
    assert "Protected" in str(body["confirm"]["skipped"])
    assert "Current shopping list" in str(body["confirm"]["details"])
    with monkeypatch.context() as m:
        def fail(*args):
            raise OSError("Unavailable")
        m.setattr(personal_profiles, "atomic_write_json", fail)
        assert client.post(URL, json=body).status_code == 503
    assert before == read(client)
    assert client.post(URL, json=body).status_code == 200
    state = read(client)
    assert state["selected"] == ["me"] and state["lists"] == before["lists"]
    assert [p["id"] for p in state["people"] if p["archived"]] == [a, b]
    assert apply(client, "select", [a, b, c])["targets"] == [c]
    assert apply(client, "restore", [a, b, c, "me"])["targets"] == [a, b]
    assert read(client)["selected"] == [c]
    assert read(client)["people"] == before["people"]


def test_additive_sharing_copy_and_exclusions(client):
    a, b, c = people(client)
    x, y, z = [r["id"] for r in read(client)["records"] if r["category"] == "avoid"]
    change(client, "assign", owner="me", rules=[x], people=["me", a])
    change(client, "assign", owner="me", rules=[y], people=["*"])
    for pid in (b, c):
        change(client, "select", people=[pid])
        change(client, "remove", owner="me", rules=[y], people=[pid])
    result = apply(client, "share", ["me", a, b], owner="me", rules=[x, y])
    assert result["targets"] == [b] and len(result["skipped"]) == 3
    state = read(client)
    records = {r["id"]: r for r in state["records"]}
    assert records[x]["recipients"] == ["me", a, b]
    assert records[y]["everyone"] and records[y]["excluded"] == [c]
    assert state["selected"] == [c]
    apply(client, "copy", ["me", a, b], owner="me", rules=[x, z])
    copied = [r for r in read(client)["records"] if r["owner"] != "me"]
    assert {r["owner"] for r in copied} == {a, b} and len(copied) == 2
    assert all(r["id"] != z and r["terms"] == records[z]["terms"] for r in copied)
    assert not review(client, "copy", [a, b], owner="me", rules=[z])["confirm"]["changed"]


def test_reject_foreign_stale_or_modified_requests(client):
    a, b, c = people(client)
    before = read(client)
    base = dict(action="batch", operation="archive", revision=before["revision"])
    for ids in ([], ["*"], ["me"], [a, a], [a, "foreign"], [None]):
        assert client.post(URL, json=dict(base, people=ids)).status_code == 400
    body = review(client, "archive", [a, b])
    assert client.post(URL, json=dict(body, people=[a, c])).status_code == 409
    assert client.post(URL + "?viewer_user_id=user-b", json=body).status_code == 403
    rid = before["records"][0]["id"]
    assert client.post(URL, json=dict(base, operation="share", people=[b], owner=c, rules=[rid])).status_code == 400
    assert read(client) == before
    change(client, "archive", id=c)
    assert client.post(URL, json=body).status_code == 409


def test_scoped_history(client):
    with client.session_transaction() as session:
        session["admin_csrf"] = "profile-token"
    headers = {"X-Viewer-User-Id": "user-a", "X-CSRF-Token": "profile-token"}
    url = "/api/edit-history?area=profiles"
    a, b, c = people(client)
    initial = read(client)
    x, y = [r["id"] for r in initial["records"][:2]]
    apply(client, "select", [a, b])
    apply(client, "share", [a, b], owner="me", rules=[x])
    apply(client, "copy", [a, b], owner="me", rules=[y])
    apply(client, "pin", [a, b], list="current")
    apply(client, "archive", [a, b])
    end = read(client)
    def move(direction, status=200):
        data = client.get(url, headers=headers).json
        response = client.post(url, json=dict(record="", id=data[direction][0]["id"], direction=direction),
                               headers=headers)
        assert response.status_code == status, response.data
    assert len(client.get(url, headers=headers).json["undo"]) == 5
    for direction, expected in [("undo", initial), ("redo", end)]:
        for _ in range(5):
            move(direction)
        actual = read(client)
        assert all(actual[k] == expected[k] for k in expected if k != "revision")
    change(client, "select", people=[c])
    move("undo", 409)
    assert read(client)["selected"] == [c]


def test_bulk_rule_privacy_and_owner_scope(client):
    from test_food_profiles import draft
    a, b, c = people(client)
    source = draft(client)
    rid = source["dietary"]["rows"]["avoid"][0]["id"]
    note = "My private reason"
    source["dietary"]["rule_notes"] = {rid: note}
    source["approvals"] = {"rule_notes": True}
    assert client.post("/api/food_rules", json=source).status_code == 200
    assert note not in str(apply(client, "copy", [a, b], owner="me", rules=[rid]))
    change(client, "select", people=[a])
    recipient = draft(client)
    assert not recipient["dietary"].get("rule_notes")
    assert not recipient["dietary"].get("profiles")
    copied = recipient["dietary"]["rows"]["avoid"][0]["id"]
    assert copied != rid
    change(client, "select", people=["*"])
    assert apply(client, "share", [b, c], owner=a, rules=[copied])["targets"] == [c]
    assert read(client)["selected"] == ["*"]
    assert apply(client, "archive", [a, b])["targets"] == [a, b]
    assert read(client)["selected"] == ["*"]
    change(client, "select", people=["me"])
    assert draft(client)["dietary"]["rule_notes"] == {rid: note}


def test_profile_selection_browser(client, rules_app):
    names = ["Alex", "Jamie", "Sam", "Lee", "Morgan", "Blair", "James", "Anna", "Gabe", "Pat", "Erin"]
    res = client.post("/api/meal-plan/members/bulk", json={"members": [{"name": name} for name in names]})
    assert res.status_code == 201, res.data
    change(client, "archive", id=read(client)["people"][-1]["id"])
    script = Path(__file__).with_name("browser") / "personal_profile_selection.cjs"
    result = run_browser(rules_app, script.read_text(encoding="utf-8"), {"screens": os.getenv("PROFILE_QA")})
    assert result["errors"] == []
    state = read(client)
    assert state["selected"] == ["me"]
    assert state["lists"]["current"] == [p["id"] for p in state["people"][1:3]]
    assert not any(p["archived"] for p in state["people"][:3])
