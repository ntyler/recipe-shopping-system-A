"""End-to-end label matching and read-only, account-scoped allergen discovery."""
import json

import pytest

from PushShoppingList.services import condition_allergen_scan as scan, condition_ingredients as ingredients
from PushShoppingList.services import condition_library as library, condition_restrictions as foods
from PushShoppingList.services.food_rules_service import shopping_item_food_rule_status
from PushShoppingList.services.product_food_checks import evaluate_product
from test_health_reference_reviews import admin, rules_app


def rules(key, category="avoid"):
    return {category: [{"label": key, "terms": [key]}]}


@pytest.mark.parametrize("key,words", [
    ("milk", ["cheddar cheese", "whey protein", "Greek Yogurt", "butter", "casein", "evaporated milk"]),
    ("soy", ["tofu", "edamame", "soybeans"]), ("sesame", ["tahini", "sesame oil"]),
    ("tree nut", ["almonds", "cashew", "pignoli", "filberts", "tree nuts", "almond milk"]),
    ("fish", ["salmon", "tuna", "sea bass fillets"]), ("egg", ["Fresh egg whites", "ovalbumin"]),
    ("shellfish", ["shrimp", "calamari rings", "mussels"]), ("crustacean shellfish", ["prawns", "crab"]),
    ("wheat", ["semolina", "farro"]), ("peanut", ["creamy peanut sauce"]),
])
def test_ingredient_and_product_use_same_expansion(key, words):
    for text in words:
        result = evaluate_product({"ingredients": text}, rules(key))
        assert result["blocked_by"] == [key] and result["checks"][0]["outcome"] == "blocked"
        assert shopping_item_food_rule_status(text, rules(key))["blocked_by"] == [key]


@pytest.mark.parametrize("key,text", [
    ("milk", "almond milk"), ("milk", "potato milk"), ("milk", "coconut milk"), ("milk", "oat milk"),
    ("milk", "peanut butter"), ("milk", "hazelnut butter"), ("bean", "coffee beans"), ("milk", "cocoa butter"), ("milk", "butter beans"),
    ("milk", "cream of tartar"), ("milk", "vegan cheese"), ("egg", "eggplant"),
    ("egg", "egg-free"), ("soy", "free from soy"), ("tree nuts", "peanuts"),
    ("fish", "shellfish"), ("oyster", "oyster mushrooms"), ("cashew", "tree nuts"),
    ("salmon", "tuna"), ("crustacean shellfish", "clams"), ("wheat", "rice flour"),
])
def test_avoid_false_exclusions(key, text):
    assert evaluate_product({"ingredients": text}, rules(key))["checks"][0]["outcome"] == "no_match"
    assert not shopping_item_food_rule_status(text, rules(key))["needs_review"]


@pytest.mark.parametrize("key,text", [
    ("milk", "dark chocolate"), ("egg", "mayonnaise"), ("wheat", "soy sauce"),
    ("tree nut", "pesto"), ("sesame", "hummus"),
])
def test_possible_ingredients_are_flagged_for_review(key, text):
    for result in [evaluate_product({"ingredients": text}, rules(key)), shopping_item_food_rule_status(text, rules(key))]:
        assert result["review"] == [key] and result["needs_review"] and not result["blocked_by"]


def test_precautionary_statements_still_exclude_an_explicit_allergen():
    assert not evaluate_product({"allergen_statement": "May contain peanuts"}, rules("peanut"))["ok"]
    assert not shopping_item_food_rule_status("May contain whey", rules("milk"))["ok"]


def test_other_evidence_and_literal_requirements():
    result = evaluate_product(dict(ingredients="almond milk, dark chocolate", allergens="Contains milk"), rules("milk"))
    assert result["blocked_by"] == ["milk"] and not result["review"]
    assert evaluate_product(dict(ingredients="almond milk, whey"), rules("milk"))["blocked_by"] == ["milk"]
    assert evaluate_product(dict(ingredients="tofu"), rules("soy", "require"))["missing_required"] == ["soy"]
    assert evaluate_product(dict(ingredients="tofu"), rules("soy", "review"))["review"] == ["soy"]
    assert evaluate_product(dict(name="almond milk"), rules("milk"))["insufficient"] == ["milk"]


def inventory(*names):
    return {i: dict(id=i, name=name, aliases=[], canonical="", section="", form="")
            for i, name in enumerate(names, 1)}


def test_no_thirty_item_cutoff_or_automatic_approval():
    items = inventory("milk", "almond milk", *[f"butter {i}" for i in range(32)])
    results = ingredients.suggest(dict(name="milk", terms=["milk"]), items)
    assert len(results) == 33 and all(m["id"] != 2 for m in results)
    assert all(m["kind"] == ingredients.SUGGESTED for m in results if m["id"] != 1)


def test_local_scan_is_fresh_and_read_only(admin, monkeypatch):
    items = inventory("Cheddar cheese", "tahini", "milk", "Corn", "Almond Milk")
    monkeypatch.setattr(ingredients, "index", lambda actor: items if actor == "user-a" else {})
    before = library._read(with_food=True)
    url = "/api/master-data/health-conditions/restrictions"
    reply = admin.post(url, json=dict(action="allergen_scan"))
    assert reply.status_code == 200 and reply.cache_control.no_store
    data = reply.json
    assert data["total"] == 5
    milk = next(g for g in data["groups"] if g["name"] == "Milk Allergy")
    assert [i["name"] for i in milk["hits"]] == ["Cheddar cheese", "milk"]
    assert any(g["name"] == "Corn Allergy" and g["hits"] for g in data["missing"])
    assert foods.handle(dict(action="allergen_scan"), "other")["total"] == 0
    items[8] = dict(items[1], id=8, name="butter")
    assert foods.handle(dict(action="allergen_scan"), "user-a")["total"] == 6
    assert library._read(with_food=True) == before


def test_custom_allergy_names_and_aliases_are_included():
    rows = {"other": dict(name="Dragon Fruit Allergy", aliases=["Pitaya allergy"], kind="Food allergy",
                          id="other", active=True, references=[])}
    items = inventory("dragon fruit", "fruit salad", "pitaya puree")
    items[2]["aliases"] = ["pitaya"]
    group, = scan.scan(rows, {}, items)["groups"]
    assert group["name"] == "Dragon Fruit Allergy"
    assert [hit["possible"] for hit in group["hits"]] == [False, True, False]


def test_ai_cost_consent_private_inventory_and_citation_binding(admin, monkeypatch):
    items = inventory("private fruit", "dragon fruit salad")
    public = {"S1": dict(text="Dragon fruit allergy occurs.", source="https://medlineplus.gov/example.html", pid="P002")}
    monkeypatch.setattr(scan, "_evidence", lambda active: public)
    monkeypatch.setattr(ingredients, "index", lambda actor: items)
    monkeypatch.setattr(scan.ai, "model", lambda: "test-model")
    monkeypatch.setattr(scan.ai, "estimate", lambda *args: .02)
    calls = []

    def provider(data, schema, model, actor, reserve, **kwargs):
        calls.append(data)
        reserve(data)
        assert data == {"passages": {"S1": public["S1"]["text"]}}
        assert "private" not in json.dumps(data)
        return dict(findings=[
            dict(passage="S1", food="dragon fruit", parent=""),
            dict(passage="S1", food="rice", parent=""),
            dict(passage="S1", food="fruit", parent="mango"),
            dict(passage="S2", food="Dragon", parent=""),
            dict(passage="S1", food="Dragon fruit", parent="")])

    monkeypatch.setattr(scan.ai, "_request", provider)
    preview = foods.handle(dict(action="allergen_preview"), "user-a")
    payload = dict(action="allergen_review", token=preview["token"])
    assert preview["cost"] == .02 and not calls
    with pytest.raises(library.StaleLibrary):
        foods.handle(payload, "user-a")
    payload["confirmed"] = True
    with pytest.raises(library.StaleLibrary):
        foods.handle(payload, "other")
    before = library._read(with_food=True)
    result = foods.handle(payload, "user-a")
    assert len(calls) == len(result["findings"]) == 1
    assert result["findings"][0]["hits"] == [dict(name="dragon fruit salad", ingredient=2)]
    assert result["findings"][0]["source"] == public["S1"]["source"]
    assert library._read(with_food=True) == before
    public["S1"]["text"] += " Updated."
    with pytest.raises(library.StaleLibrary):
        foods.handle(payload, "user-a")
    assert len(calls) == 1

