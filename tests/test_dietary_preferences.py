import json
from types import SimpleNamespace

import pytest

from PushShoppingList.services import dietary_preferences as diet
from PushShoppingList.services import food_rules_service as food
from PushShoppingList.services import product_selection_service as selection
from test_product_selection_service import candidate
from test_rules_editor import rules_app, data_dir
from test_store_permissions import sign_in


def rule(*terms):
    return {"label": terms[0], "terms": list(terms)}


def preview(**request):
    return diet.preview_dietary_rules({"consent": True, "requests": [request]})


def test_condition_without_guidance_makes_no_model_call(monkeypatch):
    monkeypatch.setattr(diet, "request_food_rule_json", lambda *_: pytest.fail("sent diagnosis"))
    result, status = preview(text="Hashimoto's disease", kind="Other", target="require")
    assert status == 200 and not result["used_ai"]
    assert result["entries"][0]["source"] == diet.HASHIMOTO
    assert [s["category"] for s in result["suggestions"]] == ["review"]
    assert result["suggestions"][0]["terms"] == ["kelp", "dulse"]
    for condition in ["High blood pressure", "Diabetes", "Celiac disease"]:
        result, _ = preview(text=condition)
        assert result["entries"][0]["medical"] and not result["suggestions"]


@pytest.mark.parametrize("text,kind", [
    ("Peanut allergy", "Food allergy"), ("Lactose intolerance", "Food intolerance"),
    ("Halal only", "Religious or ethical preference"), ("Avoid artificial preservatives", "General ingredient restriction"),
    ("Low sodium", "Nutritional goal"), ("Mediterranean diet", "Dietary preference"), ("custom", "Other")
])
def test_detects_type(text, kind):
    assert diet.classify(text) == kind


def test_health_request_only_uses_food_instruction_and_logs_usage(rules_app, monkeypatch, tmp_path, caplog):
    calls, usage = [], []

    def mock(_, payload, **kwargs):
        calls.append(payload)
        row = {"index": 0, "category": "avoid", "label": "Check for nuts", "terms": ["walnuts"]}
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({"suggestions":[row]})))])

    monkeypatch.setattr(food, "throttled_chat_completion", mock)
    monkeypatch.setattr(food, "record_openai_usage", lambda *args, **kwargs: usage.append((args[1], kwargs)))
    client = rules_app.test_client()
    sign_in(client, "user-a")
    before = client.get("/api/food_rules").json["food_rules"]
    data = {"requests": [{"text": "High blood pressure", "answer": "Watch for walnuts"}]}
    for consent in (False, "true", 1):
        assert client.post("/api/food_rules/suggest", json={**data, "consent": consent}).status_code == 400
    assert calls == []
    response = client.post("/api/food_rules/suggest", json={**data, "consent": True})
    assert response.status_code == 200 and response.cache_control.no_store
    assert len(calls) == 1 and calls[0]["store"] is False
    assert "walnuts" in str(calls) and "High blood pressure" not in str(calls) + str(usage) + caplog.text
    assert usage == [("food-rules", {"model": food.MODEL})]
    suggested = response.json["suggestions"][0]
    assert suggested["category"] == "review"
    assert client.get("/api/food_rules").json["food_rules"] == before
    changes = {**before, "review": [suggested], "prefer": [rule("local")]}
    assert client.post("/api/food_rules", json={"food_rules": changes, **data}).status_code == 200
    saved = client.get("/api/food_rules").json["food_rules"]
    assert saved["review"] == [{"label":"Check for walnuts", "terms":["walnuts"]}]
    assert saved["prefer"] == [rule("local")]
    raw = (data_dir(tmp_path) / "food_rules.json").read_text()
    assert "pressure" not in raw and "answer" not in raw and "limits" not in raw
    # Older clients that know only two categories cannot accidentally erase preferences.
    client.post("/api/food_rules", json={"require": [], "avoid": []})
    assert client.get("/api/food_rules").json["food_rules"]["review"] == saved["review"]
    sign_in(client, "user-b")
    assert client.get("/api/food_rules").json["food_rules"] == before


@pytest.mark.parametrize("invalid", [None, {}, {"suggestions":"bad"}, {"suggestions":[None]},
    {"suggestions":[{"index":0,"category":"avoid","label":"Bad","terms":["sodium > 100 mg/serving"]}]},
    {"suggestions":[{"index":0,"category":"require","label":"Bad","terms":["Hashimoto's"]}]},
    {"suggestions":[{"index":0,"category":"prefer","label":"Bad","terms":["milk"],"url":"https://fake.example"}]}])
def test_invalid_response_fails_closed(invalid, monkeypatch):
    monkeypatch.setattr(diet, "request_food_rule_json", lambda *_: invalid)
    result, status = preview(text="Check for peanuts")
    assert status == 422 and not result["ok"] and "suggestions" not in result


def test_provider_failure_is_sanitized(monkeypatch):
    def reject(*args):
        raise TimeoutError("Sensitive text")

    monkeypatch.setattr(diet, "request_food_rule_json", reject)
    result, status = preview(text="Avoid dyes")
    assert status == 504 and "Sensitive" not in str(result)


def test_label_evidence_and_missing_information():
    rules = food.normalize_food_rules({"require":[rule("organic")], "avoid":[rule("peanut","peanuts")],
                                       "review":[rule("kelp")], "prefer":[rule("local")]})
    example = {"name":"Peanut-free soup", "ingredients":["beans","kelp"], "certifications":["Organic"],
               "verified_attributes":{"local":True}}
    match = food.product_matches_food_rules(example, rules)
    assert match["ok"] and match["needs_review"] and match["review"] == ["kelp"] and match["preferred"] == ["local"]
    assert match["checks"][2]["source"] == "Ingredients"
    assert not food.product_matches_food_rules({**example, "allergens":"Contains peanuts"}, rules)["ok"]
    assert not food.product_matches_food_rules({**example, "allergen_statement":"May contain peanut"}, rules)["ok"]
    missing = food.product_matches_food_rules({"name":"Non-organic soup"}, rules)
    assert missing["missing_required"] == ["organic"] and "peanut" in missing["insufficient"]
    assert food.term_matches("Contains peanuts", "peanut")
    assert not food.term_matches("Peanut-free", "peanut")
    assert food.term_matches("Gluten-free bread", "gluten free")
    assert not food.term_matches("Gluten-free bread", "gluten")
    assert not food.term_matches("free from peanuts", "peanuts")


def test_mass_comparisons_require_serving_basis():
    rules = {"review":[rule("sodium > 140 mg/serving")]}
    evaluate = lambda facts: food.product_matches_food_rules({"nutrition":facts}, rules)
    assert evaluate({"sodium":"500 mg"})["insufficient"]
    assert evaluate({"basis":"per 100g", "serving_size":"1 cup", "sodium":"500 mg"})["insufficient"]
    assert evaluate({"per_serving":{"sodium":"unknown"}})["insufficient"]
    assert evaluate({"per_serving":{"sodium":{"amount":0.15, "unit":"g"}}})["review"]
    exactly = evaluate({"servingSize":"2 tbsp","sodiumContent":"140 mg"})
    assert not exactly["review"] and not exactly["insufficient"]


def test_soft_ranking_and_hard_rule_priority(monkeypatch):
    rules = {"require":[rule("organic")],"avoid":[rule("dye")],"review":[rule("kelp")],"prefer":[rule("local")]}
    monkeypatch.setattr(food, "load_food_rules", lambda: rules)
    def scored(ingredients):
        item = candidate("Organic Pepperoni")
        item["ingredients_text"] = ingredients
        item["food_rule_status"] = selection.deterministic_candidate_food_rule_status(item)
        score, _, _, viable = selection.score_candidate("pepperoni", item)
        return score, viable, item
    base, viable, _ = scored("meat")
    assert viable
    assert scored("meat, kelp")[:2] == (base, True)
    preferred, viable, _ = scored("local meat, kelp")
    assert viable and preferred > base
    _, viable, item = scored("local meat, dye")
    assert not viable
    item["viable"] = viable
    selection.apply_store_product_ranking_selection([item], {"status":"done","best_product_id":item["id"]})
    assert not item["viable"]

def test_medical_instruction_does_not_accept_unrelated_suggestions(monkeypatch):
    def unrelated(_):
        return {"suggestions":[{"index":0, "label":"No dairy", "terms":["dairy"], "category":"avoid"}]}
    monkeypatch.setattr(diet, "request_food_rule_json", unrelated)
    result, status = preview(text="Hashimoto's disease", answer="Check for kelp")
    assert not result["ok"] and status == 422


def test_product_ranking_sees_late_store_evidence_and_excludes_blocked(monkeypatch):
    rules = food.normalize_food_rules({"avoid":[rule("peanut")], "prefer":[rule("local")], "review":[rule("kelp")]})
    monkeypatch.setattr(selection, "load_food_rules", lambda: rules)
    rows = [candidate("Organic Pepperoni") for _ in range(3)]
    for i, row in enumerate(rows):
        row["id"] = str(i)
        row["food_rule_status"] = food.product_matches_food_rules(row, rules)
    rows[1].update(selection.product_label_fields({"ingredientStatement":"beef, kelp", "verifiedAttributes":{"local": True}}))
    rows[2].update(selection.product_label_fields({"allergenStatement":"Contains peanuts","verifiedAttributes":{"local":True}}))
    ranked = selection.rank_product_candidates("pepperoni", rows)
    assert ranked[0]["id"] == "1" and ranked[0]["food_rule_status"]["review"] == ["kelp"]
    assert ranked[0]["viable"] and not rows[2]["viable"]
