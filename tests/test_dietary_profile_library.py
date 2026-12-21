"""Master data and Food Restriction Rules share one private profile list."""
import json
import os
from pathlib import Path
from uuid import uuid4

from test_food_profiles import client, draft, save, add_profile, add_rule
from test_ingredient_image_lightbox import run_browser
from test_personal_profiles import change
from test_rules_editor import rules_app
from test_store_permissions import sign_in

URL = "/admin/master-data/dietary-profiles"


def library(client):
    result = client.get(URL)
    assert result.status_code == 200 and "no-store" in result.headers["Cache-Control"]
    return json.loads(result.get_data(as_text=True).split('id="dietaryLibraryData">')[1].split('</script>')[0])


def test_list_and_picker_share_records(client):
    original = draft(client)
    data = library(client)
    rid = data["rules"][0]["id"]
    create = dict(action="create", revision=data["revision"], name=" Organic ", enabled=True,
                  kind="Dietary preference", rule_ids=[rid])
    result = client.post(URL, json=create)
    assert result.status_code == 200
    data = result.json["library"]
    assert data == library(client)
    assert client.post(URL, json=create).status_code == 409
    create["revision"] = data["revision"]
    assert client.post(URL, json=dict(create, name="organic")).status_code == 400
    assert client.post(URL, json=dict(create, name="Invalid", rule_ids=[uuid4().hex])).status_code == 400
    assert client.post(URL, json=dict(create, name="Food allergy")).status_code == 400
    pid = data["profiles"][0]["id"]
    updated = dict(action="update", id=pid, revision=data["revision"], name="Whole foods",
                   enabled=False, kind="Nutritional goal", food_rules={}, rows={})
    assert client.post(URL, json=updated).status_code == 200
    saved = draft(client)
    assert saved["food_rules"] == original["food_rules"]
    item, = saved["dietary"]["profiles"]
    assert (item["id"], item["name"], item["rule_ids"], item["enabled"]) == (pid, "Whole foods", [rid], False)
    assert client.get(URL + "?user_id=user-b").status_code == 403
    sign_in(client, "user-b")
    assert library(client)["profiles"] == []


def test_profile_rule_impact_and_removal(client):
    data = draft(client)
    rid = add_rule(data, "avoid")
    profile = add_profile(data, rid)
    data["approvals"] = {"consent": [profile["id"]], "eligibility": [rid]}
    assert save(client, data).status_code == 200
    member = change(client, "create", name="Sam")["people"][-1]["id"]
    change(client, "assign", owner="me", rules=[rid], people=["*"])
    before = library(client)
    update = dict(profile, enabled=False, revision=before["revision"], action="update")
    result = client.post(URL, json=update)
    assert result.status_code == 409
    check, = result.json["checks"]
    assert check["action"] == "Deactivate" and check["id"] == rid and "Sam" in check["people"]
    assert library(client) == before
    assert client.post(URL, json=dict(update, confirmed=[rid])).status_code == 200
    remove = dict(action="remove", revision=library(client)["revision"], id=profile["id"])
    assert client.post(URL, json=remove).status_code == 400
    assert client.post(URL, json=dict(remove, confirm_remove=True)).status_code == 200
    assert not library(client)["profiles"]
    row = next(r for r in library(client)["rules"] if r["id"] == rid)
    assert row["paused"] and row["independent"]
    assert draft(client)["food_rules"] == data["food_rules"]
    change(client, "select", people=[member])
    assert library(client)["rules"] == []


def test_private_person_selection(client):
    pid = change(client, "create", name="Sam")["people"][-1]["id"]
    old = library(client)
    change(client, "select", people=[pid])
    create = dict(action="create", name="Baking", kind="Other", enabled=True, revision=old["revision"])
    assert client.post(URL, json=create).status_code == 409
    create["revision"] = library(client)["revision"]
    assert client.post(URL, json=create).status_code == 200
    change(client, "select", people=["me", pid])
    combined = client.get(URL).data
    assert b"Choose one person" in combined and b"Baking" not in combined
    assert client.post(URL, json=create).status_code == 409
    change(client, "select", people=["me"])
    assert not library(client)["profiles"]
    change(client, "select", people=[pid])
    assert library(client)["profiles"][0]["name"] == "Baking"


def test_library_browser(rules_app):
    script = Path(__file__).with_name("browser") / "dietary_profile_library.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {"screens": os.getenv("RULES_QA")})
    assert result["errors"] == []
