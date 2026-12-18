"""UI checks run in a temporary, signed-in workspace with no provider calls."""
import os
from pathlib import Path
from uuid import uuid4

import pytest

from test_food_profiles import add_profile, add_rule, client, draft, save
from test_ingredient_image_lightbox import run_browser
from test_rules_editor import rules_app


def test_editable_food_table(rules_app, client):
    doc = draft(client)
    rid = doc["dietary"]["rows"]["avoid"][0]["id"]
    shared = add_profile(doc, rid, "Additives", "Dietary preference")
    private = add_profile(doc, add_rule(doc), "Private label checks", "Medical condition")
    doc["approvals"] = {"consent": [private["id"]]}
    assert save(client, doc).status_code == 200
    scenario = Path(__file__).with_name("browser") / "dietary_dashboard.cjs"
    result = run_browser(rules_app, scenario.read_text(encoding="utf-8"),
                         {"tableCase": rid, "screens": os.getenv("RULES_QA")})
    assert result == {"errors": [], "writes": ["/api/food_rules", "/api/food_rules"]}
    saved = draft(client)
    required = saved["dietary"]["rows"]["require"]
    index = next(i for i, row in enumerate(required) if row["id"] == rid)
    assert saved["food_rules"]["require"][index] == dict(label="Check acidity", terms=["citric acid", "e330"])
    assert saved["food_rules"]["avoid"] == doc["food_rules"]["avoid"][1:]
    assert required[index] == dict(id=rid, independent=False, origin="legacy")
    assert {p["id"] for p in saved["dietary"]["profiles"] if rid in p["rule_ids"]} == {shared["id"], private["id"]}


@pytest.mark.parametrize("size", [0, 500])
def test_dashboard_size(rules_app, client, size):
    doc = draft(client)
    for key in doc["food_rules"]:
        doc["food_rules"][key] = []
        doc["dietary"]["rows"][key] = []
    for i in range(size):
        doc["food_rules"]["avoid"].append(dict(label=f"Rule {i}", terms=[f"item {i}"]))
        doc["dietary"]["rows"]["avoid"].append(dict(id=uuid4().hex, independent=True, origin="manual"))
    assert save(client, doc).status_code == 200
    scenario = Path(__file__).with_name("browser") / "dietary_dashboard.cjs"
    result = run_browser(rules_app, scenario.read_text(encoding="utf-8"), {"size": size})
    assert result == {"errors": [], "writes": []}


def test_dietary_dashboard(rules_app, client):
    doc = draft(client)
    meta = doc["dietary"]
    rows = meta["rows"]

    def rule(key, label, *terms, independent=False):
        rid = uuid4().hex
        doc["food_rules"][key].append(dict(label=label, terms=list(terms)))
        rows[key].append(dict(id=rid, independent=independent, origin="manual"))
        return rid

    def group(name, ids, enabled=True):
        meta["profiles"].append(dict(id=uuid4().hex, name=name, rule_ids=ids, enabled=enabled,
                                     kind="Dietary preference"))

    group("Organic", [rows["require"][0]["id"]])
    for item in rows["avoid"][1:]:
        item["independent"] = False
    additives = [item["id"] for item in rows["avoid"]]
    for ingredient in ["BHA", "BHT", "potassium bromate", "propyl paraben", "titanium dioxide"]:
        additives.append(rule("avoid", "No "+ingredient, ingredient.lower()))
    group("Preservatives & Additives", additives)
    group("Sweeteners", [rule("avoid", "No corn syrup or derivatives of corn syrup",
                              "corn syrup", "high fructose corn syrup", "hfcs", "corn syrup solids",
                              "glucose syrup", "fructose syrup"),
                         rule("avoid", "No sweeteners", "stevia", "aspartame")])
    group("Ingredient Preferences", [rule("avoid", "No red dye", "red 40"),
                                     rule("avoid", "No MSG", "msg"), rule("prefer", "Whole grains", "whole grain")])
    rule("avoid", "No chocolate liquor", "chocolate liquor", independent=True)
    gluten = rule("review", "Check gluten-free label", "gluten-free")
    group("Label Checks", [gluten, rule("review", "Review concentrated sources", "kelp", "dulse")])
    group("Gluten-Free", [gluten])
    group("Plant-Based", [rule("prefer", "Plant-based label", "plant-based"), additives[0]], enabled=False)
    assert save(client, doc).status_code == 200
    scenario = Path(__file__).with_name("browser") / "dietary_dashboard.cjs"
    result = run_browser(rules_app, scenario.read_text(encoding="utf-8"), {"screens": os.getenv("RULES_QA")})
    assert result["errors"] == []
    assert result["writes"] == ["/api/food_rules", "/api/food_rules"]
