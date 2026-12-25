"""Synthetic preview regression. All persistence uses the temporary rules_app."""
import json
from pathlib import Path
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


def test_workspace_browser(reference, rules_app):
    cookie = reference.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "food_rule_workspace.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"name": cookie.key, "value": cookie.value})
    assert result["views"] == 8
    assert not result["errors"]
