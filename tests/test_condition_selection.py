"""Condition selection stages private context only, even when rules are shared."""
import json
from pathlib import Path

from test_food_profiles import add_profile, add_rule, client, draft, save
from test_health_conditions import condition
from test_ingredient_image_lightbox import run_browser
from test_personal_profiles import change
from test_rules_editor import rules_app


def seed(client):
    doc = draft(client)
    rid = add_rule(doc)
    organic = doc["dietary"]["rows"]["require"][0]["id"]
    add_profile(doc, rid, "Weekend", "Other")["enabled"] = False
    a, b, c = [condition(organic, name) for name in ("First example", "Second example", "Older example")]
    a["links"].append(dict(a["links"][0], rule_id=rid))
    c.update(archived=True, links=[])
    doc["dietary"]["conditions"] = [a, b, c]
    doc["approvals"] = {"conditions": [row["id"] for row in (a, b, c)]}
    response = save(client, doc)
    assert response.status_code == 200, response.json
    return dict(rid=rid, organic=organic, a=a["id"], b=b["id"], c=c["id"])


def assert_conditions(after, expected):
    actual = after["dietary"]["conditions"]
    assert len(actual) == len(expected)
    for saved, original in zip(actual, expected):
        assert saved == dict(original, updated_at=saved["updated_at"])


def test_condition_change_is_atomic(client):
    ids = seed(client)
    before = draft(client)
    doc = draft(client)
    a, b, c = doc["dietary"]["conditions"]
    b["links"].append(dict(rule_id=ids["rid"], source="manual", confirmed=True, reason="", reference=""))
    a["archived"], c["archived"] = True, False
    assert save(client, doc).status_code == 400
    assert draft(client) == before
    doc["approvals"] = {"conditions": [b["id"]]}
    assert save(client, doc).status_code == 200
    assert save(client, doc).status_code == 409
    after = draft(client)
    assert_conditions(after, [a, b, c])
    assert after["food_rules"] == before["food_rules"]
    for key in ("profiles", "rows"):
        assert after["dietary"][key] == before["dietary"][key]


def test_condition_review_is_scoped_to_one_member(client):
    seed(client)
    pid = change(client, "create", name="Example member")["people"][-1]["id"]
    change(client, "select", people=["*"])
    response = client.get("/sections/rules", query_string={"viewer_user_id": "user-a", "edit_person": pid})
    assert response.status_code == 200
    data = json.loads(response.get_data(as_text=True).split('id="rulesEditorData">')[1].split("</script>")[0])
    assert data["edit_person_name"] == "Example member"
    assert not data["dietary"].get("conditions")
    assert not draft(client)["dietary"].get("conditions")


def test_condition_selection_browser(rules_app, client):
    ids = seed(client)
    before = draft(client)
    script = Path(__file__).with_name("browser") / "condition_selection.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", ids, timeout=300)
    assert result["errors"] == []
    after = draft(client)
    assert before["food_rules"] == after["food_rules"]
    for key in ("profiles", "rows"):
        assert before["dietary"][key] == after["dietary"][key]
    a, b, c = before["dietary"]["conditions"]
    b["links"].append(dict(rule_id=ids["rid"], source="manual", confirmed=True, reason="", reference=""))
    assert_conditions(after, [a, b, c])
