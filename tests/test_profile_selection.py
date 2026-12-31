"""Dietary profile batches use the same isolated, single-person draft as Food Rules."""
import json
from pathlib import Path
from uuid import uuid4

from test_dietary_profile_library import URL, library
from test_food_profiles import add_profile, add_rule, client, draft, save
from test_health_conditions import condition
from test_ingredient_image_lightbox import run_browser
from test_rules_editor import rules_app


def seed(client):
    doc = draft(client)
    rid = add_rule(doc, "avoid")
    organic = doc["dietary"]["rows"]["require"][0]["id"]
    first = add_profile(doc, rid, "Everyday choices", "Dietary preference")
    first["rule_ids"].append(organic)
    second = add_profile(doc, rid, "Family dinners", "Dietary preference")
    inactive = add_profile(doc, organic, "Weekend", "Other")
    inactive["enabled"] = False
    context = condition(organic)
    doc["dietary"]["conditions"] = [context]
    doc["approvals"] = {"eligibility": [rid], "conditions": [context["id"]]}
    response = save(client, doc)
    assert response.status_code == 200, response.json
    return rid, organic, first["id"], second["id"], inactive["id"]


def test_atomic_profile_changes(client):
    rid, organic, a, b, c = seed(client)
    before = draft(client)
    initial = library(client)
    disable = dict(action="deactivate", ids=[a, b])
    unlink = dict(action="assign", ids=[a, b], mode="remove", rule_ids=[rid])
    remove = dict(action="remove", ids=[a, c])
    body = dict(action="batch", revision=initial["revision"], confirmed=[rid])

    def post(*ops, **opts):
        return client.post(URL, json=dict(body, operations=list(ops), **opts))

    assert post(disable, confirmed=[]).status_code == 409
    assert post(disable, dict(unlink, rule_ids=[uuid4().hex])).status_code == 400
    assert post(disable, dict(unlink, ids=[a, uuid4().hex])).status_code == 400
    assert post(disable, unlink).status_code == 400
    unlink["confirmed_orphans"] = [rid]
    assert post(disable, unlink, remove).status_code == 400
    assert library(client) == initial
    remove["confirm_remove"] = True
    result = post(disable, unlink, remove)
    assert result.status_code == 200, result.json
    assert post(disable).status_code == 409
    latest = draft(client)
    assert latest["food_rules"] == before["food_rules"]
    assert latest["dietary"]["conditions"] == before["dietary"]["conditions"]
    profile, = latest["dietary"]["profiles"]
    assert profile["id"] == b and not profile["enabled"] and not profile["rule_ids"]
    rows = {row["id"]: row for row in result.json["library"]["rules"]}
    assert rows[rid]["independent"] and rows[rid]["paused"]
    assert rows[organic]["independent"] and not rows[organic]["paused"]


def test_batch_consent_and_mixed_assignments(client):
    doc = draft(client)
    a = doc["dietary"]["rows"]["require"][0]["id"]
    b = doc["dietary"]["rows"]["avoid"][0]["id"]
    p = add_profile(doc, a)["id"]
    q = add_profile(doc, b, "Weekend", "Other")["id"]
    doc["approvals"] = {"consent": [p]}
    assert save(client, doc).status_code == 200
    body = dict(action="batch", revision=library(client)["revision"], operations=[
        dict(action="assign", mode="replace", ids=[p, q], rule_ids=[b], preserve=[a])])
    assert client.post(URL, json=body).status_code == 400
    result = client.post(URL, json=dict(body, consent=[p]))
    assert result.status_code == 200, result.json
    assert [item["rule_ids"] for item in result.json["library"]["profiles"]] == [[a, b], [b]]


def test_profile_selection_browser(rules_app, client):
    rid, organic, a, b, c = seed(client)
    before = draft(client)
    script = Path(__file__).with_name("browser") / "profile_selection.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         dict(rid=rid, organic=organic, a=a, b=b, c=c), timeout=300)
    assert result["errors"] == []
    after = draft(client)
    assert before["food_rules"] == after["food_rules"]
    assert before["dietary"]["conditions"] == after["dietary"]["conditions"]
    assert all(p["enabled"] for p in after["dietary"]["profiles"])
