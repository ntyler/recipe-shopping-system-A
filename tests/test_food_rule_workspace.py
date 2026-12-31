"""Synthetic preview regression. All persistence uses the temporary rules_app."""
import json
from pathlib import Path
import shutil
import subprocess
import time

import pytest
from flask import session

from PushShoppingList.services import assessment_matrix as engine, recipe_edit_service as edit
from PushShoppingList.services import ingredient_assessments as knowledge, rule_analysis as analysis, food_profiles_service
from test_ingredient_image_lightbox import run_browser
from test_mobile_recipes import recipe_client
from test_recipe_food_review import reviewed, URL
from test_rules_editor import data_dir, rules_app

INGREDIENTS = [
    ("8", "medium", "potatoes"), ("2", "cups", "crema"), ("4", "cups", "chicken broth"),
    ("2", "cups", "bouillon cubes"), ("2", "medium", "yellow onions"),
    ("", "", "Inca pepper"), ("4", "tablespoons", "olive oil"), ("2", "teaspoons", "cumin"),
    ("", "", "Salt"), ("2", "cups", "crema de huancaina sauce")]
AVOID = {
    "No gluten": "gluten",
    "No BHA": "bha,butylated hydroxyanisole", "No BHT": "bht,butylated hydroxytoluene",
    "No chocolate liquor": "chocolate liquor", "No citric acid": "citric acid",
    "No corn syrup or derivatives of corn syrup": "corn syrup,high fructose corn syrup,hfcs,corn syrup solids,glucose syrup,fructose syrup",
    "No hydrogenated oils": "hydrogenated oil,hydrogenated oils,partially hydrogenated",
    "No MSG": "msg,monosodium glutamate", "No nitrates": "nitrate,nitrates,sodium nitrate,potassium nitrate",
    "No nitrites": "nitrite,nitrites,sodium nitrite,potassium nitrite",
    "No potassium bromate": "potassium bromate", "No propyl paraben": "propyl paraben,propylparaben",
    "No red dye": "red dye,red 40,red #40,fd&c red,allura red",
    "No sweeteners": "aspartame,sucralose,saccharin,acesulfame potassium,acesulfame k,neotame,advantame,stevia,erythritol,xylitol,sorbitol,maltitol,monk fruit",
    "No titanium dioxide": "titanium dioxide", "Review concentrated iodine sources": "kelp,dulse"}


@pytest.fixture
def reference(tmp_path, reviewed, rules_app):
    rules = dict(avoid=[dict(label=k, terms=v.split(",")) for k, v in AVOID.items()],
                 prefer=[dict(label="Must be organic", terms=["organic"])], require=[], review=[])
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        _, meta = food_profiles_service.unpack_document(rules)
        for group, indices in {"Grains":[0], "Additives":[1,2,4,8,9,10,11,14], "Colors":[3,12],
                               "Sweeteners":[5,13], "Oils":[6], "Flavorings":[7], "Seaweed":[15],
                               "Sourcing":[]}.items():
            ids = [meta["rows"]["avoid"][i]["id"] for i in indices] or [meta["rows"]["prefer"][0]["id"]]
            meta["profiles"].append(dict(id=ids[0], name=group, kind="custom", enabled=True, rule_ids=ids))
        rules["_dietary"] = meta
        (data_dir(tmp_path) / "food_rules.json").write_text(json.dumps(rules), encoding="utf-8")
        items = [dict(ingredient=n, quantity=q, unit=u) for q, u, n in INGREDIENTS]
        items[0]["notes"] = "Waxy potatoes are recommended for creaminess."
        items[1].update(ingredient_statement="Cream", may_contain="Citric acid, wheat")
        items[5]["preparation"] = items[8]["preparation"] = "to taste"
        edit.save_recipe_output(URL, dict(source_url=URL, recipe_title="Papas a la Huancaína",
            ingredients=items, cuisine="Peruvian", equipment=["Blender", "Large pot", "Medium saucepan"],
            instructions=["Peel and cut the potatoes into chunks.", "Boil the potatoes until tender.",
                          "Blend the sauce until smooth.", "Serve the potatoes with the sauce."]))
    return reviewed


def preview(client, items=None):
    payload = dict(url=URL, include_food_review=True)
    if items:
        payload["recipe"] = {"ingredients": items}
    response = client.post("/api/recipe_preview", json=payload)
    assert response.status_code == 200
    return response.json["food_review"]["assessment"]["matrix"]


def test_same_name_product_decisions_match_only_their_composition(reference):
    products = [dict(ingredient="sample blend", sku=sku) for sku in ("alpha", "beta", "alpha")]
    result = reference.post("/api/recipe_preview", json=dict(url=URL, include_food_review=True,
                            recipe={"ingredients": products}))
    assert result.status_code == 200
    report = result.json["food_review"]["assessment"]
    rows = report["matrix"]["rows"]
    assert [row["decision_scope"] for row in rows] == [knowledge.decision_scope(item) for item in products]
    assert rows[0]["decision_scope"] != rows[1]["decision_scope"]
    for row in rows:
        assert sum(i["name"] == row["normalized"] and i["decision_scope"] == row["decision_scope"]
                   for i in report["ingredients"]) == 1


def test_reference_matrix(reference):
    matrix = preview(reference)
    assert matrix["summary"]["ingredients"] == 10 and matrix["rules"] == 17
    assert len({c["group"] for c in matrix["columns"]}) == 8
    pairs = {(r["id"], c["rule_id"]) for r in matrix["rows"] for c in r["checks"]}
    assert len(pairs) == matrix["total"] == matrix["summary"]["states"]["completed"] == 170
    assert all(c["explanation"] for r in matrix["rows"] for c in r["checks"])
    assert matrix["summary"]["statuses"]["preference_unverified"] == 10
    assert matrix["summary"]["affected"] < matrix["summary"]["statuses"]["possible_conflict"]
    assert matrix["rows"][0]["checks"][0]["status"] == "no_evident_conflict"
    crema = matrix["rows"][1]["checks"]
    assert {c["label"] for c in crema if c["status"] == "possible_conflict"} == {"No citric acid", "No gluten"}
    assert sum(c["status"] == "no_evident_conflict" for c in crema) == 14
    assert matrix["rows"][3]["checks"][7]["status"] == "possible_conflict"
    assert matrix["rows"][9]["checks"][0]["status"] == "possible_conflict"
    print("Synthetic summary", matrix["summary"])


@pytest.mark.parametrize("name,term,result", [
    ("wheat flour", "gluten", "confirmed_conflict"), ("harina de trigo", "gluten", "confirmed_conflict"),
    ("tahini", "sesame", "confirmed_conflict"), ("msg", "monosodium glutamate", "confirmed_conflict"),
    ("butylated hydroxyanisole", "bha", "confirmed_conflict"), ("bht", "butylated hydroxytoluene", "confirmed_conflict"),
    ("HFCS", "high fructose corn syrup", "confirmed_conflict"), ("citric acid", "citric acid", "confirmed_conflict"),
    ("corn syrup solids", "corn syrup", "confirmed_conflict"), ("gluten-free", "gluten", "no_evident_conflict"),
    ("no added MSG", "msg", "no_evident_conflict"), ("non-hydrogenated oil", "hydrogenated oil", "no_evident_conflict"),
    ("corn starch", "corn syrup", "no_evident_conflict"), ("corn", "corn syrup", "no_evident_conflict"),
    ("red pepper", "red dye", "no_evident_conflict"), ("potassium", "potassium bromate", "no_evident_conflict"),
    ("salt", "sodium nitrate", "no_evident_conflict"), ("sea salt", "kelp", "no_evident_conflict"),
    ("sugar", "stevia", "no_evident_conflict"), ("naturally occurring glutamate", "msg", "no_evident_conflict"),
    ("citrus fruit", "citric acid", "no_evident_conflict"), ("organic potato", "organic", "preference_met"),
    ("non-organic potato", "organic", "preference_not_met"), ("potato", "organic", "preference_unverified")])
def test_semantics(name, term, result):
    rule = dict(label="Same", terms=[term])
    item = {"ingredient": name}
    rules = {"prefer" if term == "organic" else "avoid": [rule]}
    cell = engine.products.evaluate_product({"ingredients": [item]}, rules)["checks"][0]
    status, reason, *_ = engine._verdict(item, rule, dict(cell, ai={}), name)
    assert status == result
    if status == "preference_unverified":
        assert reason == "Organic status was not provided."


def test_linked_changes_cycle_scope_and_labels(reference, monkeypatch):
    recipes = {"a": {"ingredients": [dict(ingredient="crackers", linked_recipe_url="b")]},
               "b": {"ingredients": [dict(ingredient="wheat flour")]}}
    monkeypatch.setattr(engine, "_load_saved", recipes.get)
    items = [dict(ingredient="mixture", linked_recipe_url="a"),
             dict(ingredient="mixture", linked_recipe_url="missing"),
             dict(ingredient="powder", may_contain="wheat"),
             dict(ingredient="seasoning", ingredient_statement="contains MSG"),
             dict(ingredient="powder", selected_product={"allergen_statement": "contains wheat",
                                                         "is_organic": True})]
    def cells():
        return [r["checks"] for r in preview(reference, items)["rows"]]
    first, other, caution, declared, selected = cells()
    assert first[0]["status"] == "confirmed_conflict" and "crackers" in first[0]["explanation"]
    assert other[0]["status"] == "insufficient_information"
    assert caution[0]["status"] == "possible_conflict" and declared[7]["status"] == "confirmed_conflict"
    assert selected[0]["status"] == "confirmed_conflict" and selected[-1]["status"] == "preference_met"
    recipes["b"]["ingredients"] = [dict(ingredient="mixture", linked_recipe_url="a")]
    assert cells()[0][0]["status"] == "insufficient_information"


@pytest.mark.parametrize("size,nrules", [(10, 17), (50, 30), (100, 50)])
def test_scale_incremental_and_duplicate_names(size, nrules, monkeypatch):
    from types import SimpleNamespace
    data = dict(user="fixture", enabled=False, custom=False, model="offline")
    monkeypatch.setattr(knowledge, "snapshot", lambda: data)
    household = SimpleNamespace(selection=["sample"], names=lambda _: "sample", docs={})
    items = [dict(requirement_id=str(i), options=[dict(id="A", items=[dict(ingredient="item "+str(i))])])
             for i in range(size)]
    rules = {"avoid": [dict(terms=["term "+str(i)], label="Repeated", people=[]) for i in range(nrules)]}
    original = engine.products.evaluate_product
    calls = []
    def count(*args):
        calls.append(1)
        return original(*args)
    monkeypatch.setattr(engine.products, "evaluate_product", count)
    def run():
        return analysis.matrix(items, rules, household, {}, recipe_id="test")
    engine._CACHE.clear()
    start = time.perf_counter()
    result = run()
    assert result["total"] == len(calls) == size*nrules
    print("Cold local checks", len(calls), round(time.perf_counter()-start, 3))
    calls.clear()
    rules["avoid"].append(dict(terms=["new term"], label="Repeated", people=[]))
    run()
    assert len(calls) == size
    rules["avoid"].pop()
    calls.clear()
    items[0]["options"][0]["items"][0]["ingredient"] = "edited"
    run()
    assert len(calls) == nrules
    items[0]["options"][0]["items"][0]["ingredient"] = "item 1"
    assert len({r["id"] for r in run()["rows"]}) == size


def test_failed_processing_keeps_local_evidence_and_exact_totals(reference, monkeypatch):
    original = knowledge.snapshot
    def failed(**kwargs):
        data = original(**kwargs)
        data["custom"] = True
        data["enabled"] = False
        key = analysis.key("avoid", {"terms": ["gluten"]})
        for name in ("potatoes", "crema", "chicken broth"):
            data["pair_jobs"][name, "peruvian", key] = ("failed", "synthetic")
        return data
    monkeypatch.setattr(knowledge, "snapshot", failed)
    matrix = preview(reference)
    assert matrix["summary"]["states"] == {"completed": 167, "retry_required": 3}
    assert matrix["summary"]["affected"] == 3
    assert matrix["rows"][0]["checks"][0]["status"] == "no_evident_conflict"


def test_changed_assignments_and_active_terms(reference, tmp_path):
    path = data_dir(tmp_path) / "food_rules.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    row = doc["_dietary"]["rows"]["avoid"][0]
    row["paused"] = True
    path.write_text(json.dumps(doc))
    assert preview(reference)["summary"]["total"] == 160
    row.update(paused=False, independent=False)
    doc["_dietary"]["profiles"][0]["enabled"] = False
    path.write_text(json.dumps(doc))
    assert preview(reference)["rules"] == 16
    doc["_dietary"]["profiles"][0]["enabled"] = True
    doc["avoid"][0].update(label="Changed label", terms=["potatoes"])
    path.write_text(json.dumps(doc))
    current = preview(reference)
    assert current["rules"] == 17 and current["columns"][0]["label"] == "Changed label"
    assert current["rows"][0]["checks"][0]["status"] == "confirmed_conflict"
    doc["avoid"][1] = doc["avoid"][0].copy()
    path.write_text(json.dumps(doc))
    duplicate = preview(reference)
    assert duplicate["summary"]["total"] == 170
    a, b = duplicate["columns"][:2]
    assert a["id"] != b["id"] and a["key"] == b["key"]
    assert duplicate["rows"][0]["checks"][1]["status"] == "confirmed_conflict"


def test_ingredient_summary_from_assessed_rows():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed to run the assessment summary helper")
    module = Path(__file__).resolve().parents[1] / "PushShoppingList/static/js/food-rule-workspace.js"
    assertions = r"""
    import assert from 'node:assert/strict';
    const cell = (status,label,category='avoid') => ({status,label,category,processing:'completed'});
    const confirmed = label => cell('confirmed_conflict',label);
    const possible = label => cell('possible_conflict',label);
    const clear = cell('no_evident_conflict','No milk');
    const unknown = cell('insufficient_information','No soy');
    const preference = cell('preference_unverified','Organic','prefer');
    const summarize = (checks,extra={},options={}) => ingredientSummary({checks,...extra},{rules:checks.length,...options});

    assert.deepEqual(summarize([confirmed('No Milk')]),
        {status:'confirmed_conflict',text:'Confirmed conflict with your milk restriction.'});
    assert.match(summarize([confirmed('No milk'),confirmed('No MSG')]).text,/Confirmed conflicts.*milk and MSG restrictions/);
    assert.match(summarize([possible('no Gluten')]).text,/Possible conflict with your gluten restriction/);
    assert.deepEqual(summarize([preference,possible('no Gluten'),possible('No citric acid'),clear]),{
        status:'possible_conflict',
        text:'Possible conflicts with your citric acid and gluten restrictions. Check the product label to verify.'
    });
    assert.equal(summarize([possible('No gluten'),unknown,confirmed('Avoid dairy')]).text,
        'Confirmed conflict with your dairy restriction. Possible conflict with your gluten restriction.');
    assert.match(summarize([unknown,preference]).text,/More information.*soy/);
    assert.match(summarize([preference]).text,/Unable to verify.*Organic/);
    assert.match(summarize([{...preference,status:'preference_not_met'}]).text,/does not meet.*Organic/);
    assert.match(summarize([clear]).text,/No conflicts identified/);
    assert.equal(summarize([]).status,'not_applicable');
    assert.equal(summarize([cell('not_applicable','Ignored')]).status,'not_applicable');
    assert.equal(summarize([clear],{},{configuration_conflicts:['Different rules']}).status,'insufficient_information');

    // Processing is independent of the locally assessed status.
    for (const [processing, status] of [['pending','pending'],['processing','pending'],['failed','failed'],
        ['retry_required','failed'],[undefined,'insufficient_information']]) {
        assert.equal(summarize([{...clear,processing}]).status,status);
        const warning = summarize([{...confirmed('No soy'),processing}]);
        assert.equal(warning.status,'confirmed_conflict');
        assert.match(warning.text,/soy.*(pending|completed|incomplete)/);
    }
    for (const state of ['failed','pending','unavailable','stale','missing'])
        assert.notEqual(summarize([clear],{composition_state:state}).status,'no_evident_conflict');
    for (const checks of [[clear],[],[null],[{}],[cell('old_status','legacy')],[cell('failed')]])
        assert.notEqual(summarize(checks,{},{rules:2}).status,'no_evident_conflict');
    assert.equal(ingredientSummary().status,'insufficient_information');
    assert.equal(ingredientSummary({checks:42},{rules:1}).status,'insufficient_information');
    assert.equal(summarize([cell('pending')]).status,'pending');
    assert.equal(summarize([cell('failed')]).status,'failed');
    assert.equal(summarize([cell('unknown')]).status,'insufficient_information');

    // Preserve rule meaning, including missing requirements and custom labels.
    const required = cell('confirmed_conflict','Certified organic only','require');
    assert.equal(summarize([required]).text,'Confirmed conflict with your “Certified organic only” rule.');
    assert.match(summarize([possible('No dairy unless fermented')]).text,/“No dairy unless fermented”/);
    assert.match(summarize([{...possible(),potential:['gluten']}]).text,/gluten/);
    assert.doesNotMatch(summarize([{...possible(),rule_id:'private-id',potential:42}]).text,/private-id|undefined/);
    assert.equal(summarize([possible('no Gluten'),possible('  No   gluten ')]).text,
                 summarize([possible('No gluten')]).text);
    assert.equal(summarize([possible('Avoid milk'),confirmed('No dairy')],{},
        {columns:[{key:'same'},{key:'same'}]}).text,'Confirmed conflict with your dairy restriction.');
    const many = ['soy','milk','wheat','gluten','corn','eggs'].map(s=>possible('No '+s));
    assert.match(summarize(many).text,/3 additional food rules\. Review the findings below\./);
    const mixed = summarize([...many,confirmed('No peanuts'),confirmed('No MSG'),confirmed('No dairy')]);
    assert.match(mixed.text,/^Confirmed conflicts.*1 additional food rule\. Possible conflicts.*5 additional food rules\.$/);
    // A reviewed label can replace the original assessment in either direction.
    assert.equal(summarize([{...clear,original_status:'possible_conflict'}]).status,'no_evident_conflict');
    assert.equal(summarize([{...possible('No wheat'),original_status:'confirmed_conflict'}]).status,'possible_conflict');

    const sources = [
        {checks:[{...possible('No gluten'),rule_id:'grain',potential:['wheat','barley']},
                 {...possible('No milk'),rule_id:'milk'}]},
        {checks:[{...confirmed('No gluten'),rule_id:'grain',matched_terms:[' Wheat ']},
                 {...possible('Avoid dairy'),rule_id:'milk'}, {...possible('Review barley'),potential:['BARLEY']}]}
    ];
    const warnings = warningLines(sources);
    assert.deepEqual(warnings.map(line=>line.text),['Conflict · Wheat','Verify · barley, No milk']);
    assert.equal(warnings[0].source,sources[1]);
    assert.deepEqual(warningLines([{checks:[clear,unknown,preference]}]),[]);
    assert.deepEqual(warningLines([{checks:[{...clear,original_status:'confirmed_conflict'}]}]),[]);
    """
    result = subprocess.run([node, "--input-type=module"], input=module.read_text(encoding="utf8") + "\n" + assertions,
                            capture_output=True, encoding="utf8", timeout=10)
    assert result.returncode == 0, result.stderr


def test_inline_warnings_browser(reference, rules_app):
    # One combined quantity, two different formulations and overlapping evidence.
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipe = edit.load_recipe_output(URL)
        recipe["ingredients"][2].update(quantity="2", ingredient_statement="Water, salt",
                                         may_contain="Wheat, citric acid")
        recipe["ingredients"].append(dict(ingredient="chicken broth", quantity="2", unit="cups",
                                          ingredient_statement="Water, wheat",
                                          may_contain="Monosodium glutamate, citric acid"))
        edit.save_recipe_output(URL, recipe)
        before = edit.load_recipe_output(URL)

    cookie = reference.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "food_rule_workspace.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"name": cookie.key, "value": cookie.value, "inlineWarnings": True})
    assert not result["errors"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert edit.load_recipe_output(URL) == before


def test_food_rule_recipe_badge_preference(reference, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        edit.save_recipe_output(URL, dict(edit.load_recipe_output(URL), ai_inferred=True))
    cookie = reference.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "food_rule_workspace.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"name": cookie.key, "value": cookie.value, "badges": True})
    assert not result["errors"]


def test_workspace_browser(reference, rules_app):
    cookie = reference.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "food_rule_workspace.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"name": cookie.key, "value": cookie.value})
    assert result["views"] == 8
    assert not result["errors"]
