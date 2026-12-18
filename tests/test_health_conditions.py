"""Private health context must never control eligibility or leak into product-facing data."""
import os
from pathlib import Path
from uuid import uuid4

import pytest

from test_food_profiles import add_profile, add_rule, client, draft, save
from test_ingredient_image_lightbox import run_browser
from test_rules_editor import rules_app
from test_store_permissions import sign_in


def condition(rid, name="Private thyroid notes"):
    link = dict(rule_id=rid, reason="Discuss at next visit", reference="thyroid", source="manual", confirmed=True)
    return dict(id=uuid4().hex, name=name, kind="Medical condition", archived=False,
                links=[link], description="My private context")


def test_links_are_inert_private_and_scoped(client):
    doc = draft(client)
    rid = add_rule(doc)
    p = add_profile(doc, rid, "Seaweed", "General ingredient restriction")
    p["enabled"] = False
    assert save(client, doc).status_code == 200
    doc = draft(client)
    original = client.get("/api/food_rules").json
    a, b = condition(rid), condition(rid, "Personal checks")
    a["intake"] = "intake must never be saved"
    a["links"].append(dict(a["links"][0], rule_id=doc["dietary"]["rows"]["avoid"][0]["id"]))
    doc["dietary"]["conditions"] = [a, b]
    assert save(client, doc).status_code == 400
    doc["approvals"] = {"conditions": [a["id"]]}
    assert save(client, doc).status_code == 400
    doc["approvals"]["conditions"].append(b["id"])
    response = save(client, doc)
    assert response.status_code == 200 and response.json["food_rules"] == original["food_rules"]
    assert save(client, doc).status_code == 409
    current = draft(client)
    assert len(current["dietary"]["conditions"][0]["links"]) == 2
    assert "intake" not in str(current)
    assert current["food_rules"] == doc["food_rules"]
    for path in ("/", "/api/food_rules", "/api/products"):
        response = client.get(path)
        for text in (a["id"], a["name"], a["description"], "Discuss at next visit"):
            assert text.encode() not in response.data
    # Older editors can still change unrelated fields without stripping health links.
    current["dietary"].pop("conditions")
    assert save(client, current).status_code == 200
    assert len(draft(client)["dietary"]["conditions"]) == 2
    assert save(client, {"food_rules": {"require": [], "avoid": []}}).status_code == 409
    sign_in(client, "user-b")
    assert not draft(client)["dietary"].get("conditions")
    assert save(client, current).status_code == 409


@pytest.mark.parametrize("change", ["dangling", "unconfirmed", "foreign_url", "duplicate", "duplicate_name", "bad_kind"])
def test_invalid_condition_is_atomic(client, change):
    doc = draft(client)
    c = condition(doc["dietary"]["rows"]["require"][0]["id"])
    doc["dietary"]["conditions"] = [c]
    doc["approvals"] = {"conditions": [c["id"]]}
    link = c["links"][0]
    if change == "dangling":
        link["rule_id"] = uuid4().hex
    elif change == "unconfirmed":
        link["confirmed"] = False
    elif change == "foreign_url":
        link["reference"] = "https://untrusted.example"
    elif change == "duplicate":
        c["links"].append(link)
    elif change == "duplicate_name":
        other = condition(link["rule_id"], "  PRIVATE thyroid Notes ")
        doc["dietary"]["conditions"].append(other)
        doc["approvals"]["conditions"].append(other["id"])
    else:
        c["kind"] = "diagnosis"
    assert save(client, doc).status_code == 400
    assert not draft(client)["dietary"].get("conditions")


def test_eligibility_protected_only_when_rule_changes(client):
    doc = draft(client)
    rid = doc["dietary"]["rows"]["require"][0]["id"]
    c = condition(rid)
    doc["dietary"]["conditions"] = [c]
    doc["approvals"] = {"conditions": [c["id"]]}
    assert save(client, doc).status_code == 200
    doc = draft(client)
    doc["food_rules"]["require"][0]["terms"] = ["certified organic"]
    response = save(client, doc)
    assert response.status_code == 409 and response.json["checks"][0]["id"] == rid
    doc["approvals"] = {"eligibility": [rid]}
    assert save(client, doc).status_code == 200
    doc = draft(client)
    doc["dietary"]["conditions"] = []
    assert save(client, doc).json["food_rules"] == doc["food_rules"]


def test_health_dashboard(rules_app, client):
    doc = draft(client)
    rid = add_rule(doc)
    doc["food_rules"]["review"][0] = dict(label="Review concentrated iodine sources", terms=["kelp", "dulse"])
    doc["dietary"]["rows"]["review"][0]["independent"] = True
    add_profile(doc, rid, "Seaweed", "General ingredient restriction")
    add_profile(doc, doc["dietary"]["rows"]["require"][0]["id"], "Organic", "Dietary preference")
    p = add_profile(doc, doc["dietary"]["rows"]["avoid"][0]["id"], "Preservatives & Additives", "Dietary preference")
    p["rule_ids"] = [r["id"] for r in doc["dietary"]["rows"]["avoid"]]
    assert save(client, doc).status_code == 200
    script = Path(__file__).with_name("browser") / "health_conditions.cjs"
    result = run_browser(rules_app, script.read_text(encoding="utf8"), {"screens": os.getenv("RULES_QA"), "rid": rid})
    assert result["errors"] == []
    saved = draft(client)
    assert saved["food_rules"] == doc["food_rules"]
    assert len(saved["dietary"]["profiles"]) == 3
    assert len(saved["dietary"]["conditions"]) == 2
    assert saved["dietary"]["conditions"][0]["links"][0]["rule_id"] == rid
