"""Use isolated household data for the personal editor and Settings selection flows."""
import json
from pathlib import Path

from test_food_profiles import add_profile, add_rule, client, draft, save
from test_health_conditions import condition
from test_ingredient_image_lightbox import run_browser
from test_personal_profiles import change
from test_rules_editor import rules_app


def test_select_food_rules(rules_app, client):
    doc = draft(client)
    rid = add_rule(doc)
    disabled = add_profile(doc, rid, "Label checks", "Dietary preference")
    disabled["enabled"] = False
    organic = doc["dietary"]["rows"]["require"][0]["id"]
    profile = add_profile(doc, organic, "Groceries", "Dietary preference")
    add_profile(doc, organic, "Produce", "Dietary preference")
    context = condition(organic)
    doc["dietary"]["conditions"] = [context]
    doc["approvals"] = {"conditions": [context["id"]]}
    response = save(client, doc)
    assert response.status_code == 200, response.json
    doc = draft(client)
    script = Path(__file__).with_name("browser") / "rule_selection.cjs"
    result = run_browser(
        rules_app,
        f"require({json.dumps(str(script.resolve()))})",
        {"kelp": rid, "organic": organic, "profile": profile["id"]},
    )
    assert result["errors"] == []
    saved = draft(client)
    assert saved["food_rules"] == doc["food_rules"]
    assert saved["dietary"]["profiles"] == doc["dietary"]["profiles"]
    assert saved["dietary"]["conditions"] == doc["dietary"]["conditions"]
    assert saved["dietary"]["rows"]["require"][0]["paused"]
    assert all(row.get("paused") for row in saved["dietary"]["rows"]["avoid"])
    assert not saved["dietary"]["rows"]["review"][0].get("paused")


def test_personal_editor_shows_only_owned_rule_recipients(client):
    alex = change(client, "create", name="Alex")["people"][-1]["id"]
    rid = draft(client)["dietary"]["rows"]["avoid"][0]["id"]
    change(client, "assign", owner="me", rules=[rid], people=["*"])

    def audience(person):
        response = client.get("/sections/rules?viewer_user_id=user-a&edit_person=" + person)
        assert response.status_code == 200
        payload = response.get_data(as_text=True).split('id="rulesEditorData">')[1].split("</script>")[0]
        return json.loads(payload)["shared_with"]

    assert "Alex" in audience("me")[rid]
    assert audience(alex) == {}
