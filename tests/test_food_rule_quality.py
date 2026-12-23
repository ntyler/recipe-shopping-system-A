"""Local rule advice and single-rule previews, including an unsaved recipe in a second tab."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from flask import session

from PushShoppingList.services import recipe_edit_service as edit
from test_ingredient_image_lightbox import run_browser
from test_mobile_recipes import recipe_client
from test_recipe_food_review import URL, reviewed
from test_rules_editor import data_dir, rules_app, sign_in


def test_local_rule_quality_checks():
    node = shutil.which("node")
    if not node:
        pytest.skip("Install Node to run local rule checks")
    scripts = Path(__file__).resolve().parents[1] / "PushShoppingList" / "static" / "js"
    source = "\n".join((scripts / f).read_text(encoding="utf8")
                       for f in ["dietary-conflicts.js", "rule-quality.js"])
    checks = r"""
    const assert = require("node:assert/strict");
    const row = (key,label,terms,extra={}) => ({key,label,terms,id:label,active:true,...extra});
    const check = r => ruleQuality.inspect([r]).get(r.id) || [];
    for (const [term,base] of [["GLUTEN‑FREE","gluten"],["Free from dairy","dairy"],
        ["Dairy free","dairy"],["sugar-free","sugar"],["nut-free","nut"],
        ["preservative-free","preservative"],["no preservatives","preservatives"],["without MSG","msg"]]) {
        const rule = row("avoid",term,[term]);
        const notes = check(rule);
        assert.deepEqual(notes[0].fix,{term,base});
        assert.deepEqual(rule.terms,[term]);
        assert.equal(check(row("require",term,[term])).length,0);
        assert.equal(check(row("avoid",term,[base])).length,0);
    }
    for (const term of ["no added sugar","dairy or gluten-free","non-dairy"])
        assert.equal(check(row("avoid",term,[term]))[0].fix,null);
    assert.equal(check(row("avoid","Avoid sugar-free",["sugar-free"])).length,0);
    assert.equal(check(row("prefer","Must be organic",["organic"])).length,0);
    assert.equal(check(row("require","Non-GMO",["non-gmo"])).length,0);
    assert.equal(check(row("require","Must be organic",["non-organic"]))[0].fix.base,"organic");
    assert.equal(check(row("avoid","Must be organic",["organic"]))[0].level,"warning");
    assert.equal(check(row("avoid","Rule",[]))[0].level,"warning");
    assert.equal(check(row("avoid","Rule",["free"]))[0].level,"hint");
    assert.equal(check(row("avoid","Rule",["salt"],{active:false,independent:false}))[0].level,"warning");

    const required=row("require","Organic",["organic","local"]);
    const organic=row("avoid","Exclude organic",["organic"]);
    const local=row("avoid","Exclude local",["local"]);
    const duplicates=ruleQuality.inspect([organic,{...organic,id:"copy",terms:["Organic"]}]);
    assert.equal(duplicates.get("copy")[0].title,"Duplicate rule");
    const overlaps=ruleQuality.inspect([local,{...local,id:"more",terms:["local","other"]}]);
    assert.equal(overlaps.get("more")[0].title,"Overlapping terms");
    const all=ruleQuality.inspect([required,organic,local]);
    assert.equal(all.size,3);
    assert([...all.values()].every(notes=>notes[0].level==="conflict"));
    assert(!ruleQuality.inspect([required,organic,{...local,active:false,paused:true}]).size);
    """
    result = subprocess.run([node], input=source + "\n" + checks, encoding="utf8", capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr


def test_food_rule_sample(rules_app, tmp_path):
    client = rules_app.test_client()
    sign_in(client, "user-a")
    saved = data_dir(tmp_path) / "food_rules.json"
    original = saved.read_bytes()
    url = "/api/food_rules/test"
    for key, term, sample, expected in [
        ("avoid", "gluten-free", "gluten", "no_match"),
        ("avoid", "gluten-free", "gluten-free flour", "blocked"),
        ("avoid", "gluten", "gluten", "blocked"),
        ("avoid", "gluten", "1 cup wheat gluten", "blocked"),
        ("avoid", "gluten", "gluten-free bread", "no_match"),
        ("avoid", "gluten", "GLUTEN FREE flour", "no_match"),
        ("avoid", "gluten", "organic carrots", "no_match"),
        ("avoid", "gluten", "gluten-free bread, wheat gluten", "blocked"),
        ("require", "organic", "non-organic", "missing"),
        ("require", "gluten-free", "gluten-free flour", "required"),
        ("prefer", "organic", "organic carrots", "preferred"),
        ("review", "citric acid", "citric acid", "review"),
    ]:
        response = client.post(url, json={"key": key, "terms": [term], "text": sample})
        assert response.status_code == 200
        assert response.cache_control.no_store
        assert response.json["outcome"] == expected, (term, sample, response.json)
    for bad in ({"terms": []}, {"terms": [""]}, {"terms": [42]}, {"terms": "x"},
                {"key": "deny"}, {"key": []}, {"text": "a" * 2001}):
        assert client.post(url, json={"key": "avoid", "terms": ["gluten"], "text": "flour", **bad}).status_code == 400
    assert original == saved.read_bytes()


def test_food_rule_quality_browser(rules_app, reviewed, tmp_path):
    path = data_dir(tmp_path) / "food_rules.json"
    path.write_text(json.dumps({
        "prefer": [{"label": "Must be organic", "terms": ["organic"]}],
        "avoid": [{"label": "Gluten-free", "terms": ["gluten-free"]}],
    }))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipe = edit.load_recipe_output(URL)
        recipe["ingredients"] = [
            {"ingredient": "fish fillets", "quantity": "2", "unit": "piece"},
            {"ingredient": "scallions", "quantity": "1/4", "unit": "cup"},
            {"ingredient": "ginger", "quantity": "1", "unit": "inch"},
            recipe["ingredients"][0], recipe["ingredients"][1],
        ]
        edit.save_recipe_output(URL, recipe)
        before = edit.load_recipe_output(URL)
    cookie = reviewed.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "rule_quality.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert edit.load_recipe_output(URL) == before
