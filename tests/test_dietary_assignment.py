"""Profile proposals are private to the review, including unsaved assignments."""
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from PushShoppingList.services import dietary_preferences as diet
from test_food_profiles import add_profile, add_rule, client, draft, save
from test_ingredient_image_lightbox import run_browser
from test_rules_editor import rules_app
from test_store_permissions import sign_in

TOPIC = dict(words=["whole", "grains"], kind="Dietary preference", purpose="composition", confidence="high")


def suggestion(index=0, hint=TOPIC):
    return dict(index=index, category="prefer", label="Prefer oats", terms=["oats"], profile=hint)


def test_local_profile_matching():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required to run the profile matcher")
    scripts = Path(__file__).resolve().parents[1] / "PushShoppingList/static/js"
    source = "\n".join((scripts / name).read_text(encoding="utf8")
                       for name in ("dietary-conflicts.js", "dietary-profile-match.js"))
    checks = """
        const assert = require("node:assert/strict");
        function match(text,names,terms=[],owners=[],hint) {
            const profiles = names.map((name,i)=>({id:"p"+i,name}));
            const review = owners.map(i=>({terms,owners:[profiles[i]]}));
            return recommendDietaryProfile({
                entry:{text}, context:{medical:text.startsWith("Hashimoto")}, profiles, rules:{review},
                item:{category:"review",label:text,terms,profile_hint:hint},
                health:(_,name)=>name.startsWith("Hashimoto")
            });
        }
        assert.equal(match("Check kelp",["Hashimoto's Disease"],["kelp"],[0]).type,"independent");
        assert.equal(match("Check kelp",["My Preferences","Seaweed"],["kelp"],[1]).name,"Seaweed");
        assert.equal(match("Check kelp",["Shop A","Shop B"],["kelp"],[1,0]).type,"independent");
        assert.equal(match("Hashimotos",["Hashimoto's thyroiditis"]).name,"Hashimoto's thyroiditis");
        const hint = {name:"Whole Grains",confidence:"medium"};
        assert.equal(match("Review oats",["Whole Grains"],["oats"],[],hint).name,"Whole Grains");
        assert.equal(match("Prefer organic",["Organic Lifestyle"]).name,"Organic Lifestyle");
        assert.equal(match("Non-organic",["Organic Lifestyle"]).type,"independent");
        assert.equal(match("Low sodium",["Reduced Salt"]).name,"Reduced Salt");
        assert.equal(match("Gluten-free",[]).name,"Gluten-Free");
        assert.equal(match("No corn syrup",["Sweeteners and sugars"]).name,"Sweeteners and sugars");
        assert.equal(match("Check nitrates",["Preservatives Additives Ingredients"]).type,"existing");
        assert.equal(match("Check cyan",[]).type,"independent");
    """
    result = subprocess.run([node], input=source + "\n" + checks, encoding="utf8", capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("bad", [None, 42, {**TOPIC, "words": ["diabetes"]}, {**TOPIC, "id": "another-account"},
                                 {**TOPIC, "kind": "Medical condition"}, {**TOPIC, "purpose": ["composition"]},
                                 {**TOPIC, "confidence": "unknown"}, {**TOPIC, "words": [None]}])
def test_invalid_hint_does_not_discard_rule(bad, monkeypatch):
    monkeypatch.setattr(diet, "request_food_rule_json", lambda *_: {"suggestions": [suggestion(hint=bad)]})
    result, status = diet.preview_dietary_rules({"requests": [{"text": "Prefer oats"}], "consent": True})
    assert status == 200
    assert result["suggestions"][0]["label"] == "Prefer oats"
    assert "profile_hint" not in result["suggestions"][0]


def test_one_batch_without_diagnosis_or_profile_catalog(monkeypatch, client):
    doc = draft(client)
    private = add_profile(doc, add_rule(doc), "Private health group")
    doc["approvals"] = {"consent": [private["id"]]}
    assert save(client, doc).status_code == 200
    calls = []

    def generate(messages):
        calls.append(messages)
        return {"suggestions": [suggestion(0), suggestion(1)]}

    monkeypatch.setattr(diet, "request_food_rule_json", generate)
    response = client.post("/api/food_rules/suggest", json=dict(consent=True,
        requests=[dict(text="Prefer oats"), dict(text="Diabetes", answer="Check oats")]))
    assert response.status_code == 200 and response.cache_control.no_store
    assert len(calls) == 1
    assert all(token not in str(calls) for token in ["Diabetes", private["name"], private["id"]])
    first, second = response.json["suggestions"]
    assert first["profile_hint"]["name"] == "Whole Grains"
    assert second["category"] == "review" and "profile_hint" not in second
    sign_in(client, "user-b")
    assert private["id"] not in json.dumps(draft(client))


def test_mixed_request_preserves_guidance_when_provider_fails(monkeypatch):
    def fail(*_):
        raise TimeoutError("private text")

    monkeypatch.setattr(diet, "request_food_rule_json", fail)
    result, status = diet.preview_dietary_rules(dict(consent=True, requests=[
        dict(text="Hashimoto's"), dict(text="Prefer oats")]))
    assert status == 200 and result["warning"] and "private text" not in str(result)
    assert [s["terms"] for s in result["suggestions"]] == [["kelp", "dulse"]]


def test_assignment_workflow(rules_app, client, monkeypatch):
    doc = draft(client)
    rid = add_rule(doc)
    doc["food_rules"]["review"][0] = dict(label="Review concentrated iodine sources", terms=["dulse","kelp"])
    seaweed = add_profile(doc, rid, "Seaweed", "General ingredient restriction")
    doc["dietary"]["rows"]["review"][0]["independent"] = True
    sweet = add_profile(doc, doc["dietary"]["rows"]["avoid"][0]["id"], "Sweeteners & Sugars", "Dietary preference")
    paused = add_profile(doc, doc["dietary"]["rows"]["avoid"][1]["id"], "Paused", "Dietary preference")
    paused["enabled"] = False
    assert save(client, doc).status_code == 200
    calls = []

    def generate(messages):
        calls.append(messages)
        prompt = json.loads(messages[-1]["content"])[0]["instruction"]
        if prompt == "Prefer oats":
            return {"suggestions":[suggestion()]}
        if prompt == "Gluten-free":
            return {"suggestions":[dict(index=0,category="require",label="Gluten-free",terms=["gluten-free"])]}
        return {"suggestions":[dict(index=0,category="avoid",label="No corn syrup",terms=["corn syrup","hfcs"])]}

    monkeypatch.setattr(diet, "request_food_rule_json", generate)
    script = Path(__file__).with_name("browser") / "dietary_assignment.cjs"
    report = run_browser(rules_app, script.read_text(encoding="utf8"),
        dict(screens=os.getenv("RULES_QA"), rid=rid, sweet=sweet["id"], seaweed=seaweed["id"], paused=paused["id"]))
    assert report["errors"] == []
    assert len(calls) == 6
    for value in (sweet["id"], sweet["name"], "Seaweed", "Hashimoto", "Paused"):
        assert value not in str(calls)
    saved = draft(client)
    assert saved["food_rules"]["review"] == doc["food_rules"]["review"]
    assert saved["dietary"]["rows"]["review"] == doc["dietary"]["rows"]["review"]
    owners = [p["name"] for p in saved["dietary"]["profiles"] if rid in p["rule_ids"]]
    assert owners == ["Seaweed","Hashimoto’s Disease"]
    assert "Hashimoto" not in str(saved["food_rules"])
    new_rule = saved["dietary"]["rows"]["avoid"][-1]
    assert not new_rule["independent"]
    assert [p["name"] for p in saved["dietary"]["profiles"] if new_rule["id"] in p["rule_ids"]] == [
        sweet["name"], paused["name"]]
