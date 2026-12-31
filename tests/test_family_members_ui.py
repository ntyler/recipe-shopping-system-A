"""Exercise member dialogs against an isolated planner and real browser controls."""

import json
from pathlib import Path

import pytest

from PushShoppingList.routes import main_routes
from test_ingredient_image_lightbox import run_browser
from test_rules_editor import rules_app
from test_store_permissions import sign_in


def test_family_members_cross_device_sync(rules_app):
    client = rules_app.test_client()
    sign_in(client, "user-a")
    cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "family_sync.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []
    saved = client.get("/api/meal-plan/members?include_archived=true").json
    assert len(saved["members"]) == 1
    member = saved["members"][0]
    assert member["name"] == "Maxwell" and member["default_portion"] == 2
    assert member["archived"] and member["group_ids"] == [saved["groups"][0]["id"]]


@pytest.mark.parametrize("scenario", ["empty", "filters", "editing", "bulk_groups"])
def test_family_dialogs(rules_app, scenario, monkeypatch):
    client = rules_app.test_client()
    sign_in(client, "user-a")
    if scenario != "empty":
        household = client.post("/api/meal-plan/groups", json={"name": "Household"}).json["group"]
        client.post("/api/meal-plan/groups", json={"name": "Weekends"})
        alex = client.post("/api/meal-plan/members", json={
            "name": "Alex", "first_name": "Alexandra", "last_name": "Smith",
            "default_portion": 1.5, "group_ids": [household["id"]],
        }).json["member"]
        if scenario == "editing":
            with monkeypatch.context() as patch:
                patch.setattr(main_routes, "recipe_url_rows", lambda: [
                    {"url": "recipe://soup", "name": "Soup", "default_servings": 12},
                ])
                patch.setattr(main_routes, "load_recipe_output", lambda url: {"ingredients": [{"name": "carrot"}]})
                assert client.post("/api/meal-plan/batches", json={
                    "recipe_url": "recipe://soup", "portion_mode": "family", "allocations": [
                        {"date": "2026-09-28", "meal_type": "dinner",
                         "member_portions": [{"member_id": alex["id"], "servings": 2.5}]},
                    ],
                }).status_code == 201
        client.post("/api/meal-plan/members", json={"name": '<Sam & "friends">'})
        old = client.post("/api/meal-plan/members", json={"name": "Former member"}).json["member"]
        client.patch("/api/meal-plan/members/" + old["id"], json={"archived": True})
    script = Path(__file__).with_name("browser") / "family_dialogs.cjs"
    cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "scenario": scenario,
        "cookie": {"name": cookie.key, "value": cookie.value},
    })
    assert result["errors"] == []
    data = client.get("/api/meal-plan/members?include_archived=true").json
    members = {member["name"]: member for member in data["members"]}
    if scenario == "editing":
        assert len(members) == 3
        assert members["Lex"]["meal_count"] == 1
        assert members["Lex"]["default_portion"] == 0.5
        assert members["Lex"]["first_name"] == "Alexandra"
        assert members["Lex"]["group_ids"] == [data["groups"][1]["id"]]
    if scenario == "bulk_groups":
        assert len(members) == 5
        assert data["groups"][0]["name"] == "Family"
        assert not data["groups"][0]["archived"]
        for name in ("Taylor", "Ari"):
            assert set(members[name]["group_ids"]) == {group["id"] for group in data["groups"]}
