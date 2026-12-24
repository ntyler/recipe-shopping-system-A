"""The library sends a base projection. The preview converts the same saved rows."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from PushShoppingList.routes import recipe_routes
from PushShoppingList.services import nutrition_tracking_service as tracking
from PushShoppingList.services import recipe_edit_service as editor
from PushShoppingList.services import recipe_preview_service as preview
from test_recipe_save_backend import configure_recipe_save_storage, editable_payload, recipe_route_client, seed_recipe


@pytest.mark.parametrize("basis,servings,amount,weights,single,total", [
    ("per serving", "4 servings", "659 kcal", {}, 659, 2636),
    ("whole recipe", "4", "2,636 kcal", {}, 659, 2636),
    ("full recipe", "2.5 portions", "500 calories", {}, 200, 500),
    ("per portion", "2 people", "329.5 kcal", {}, 329.5, 659),
    ("per serving (estimated)", "Serves 4", "2.5 kcal", {}, 2.5, 10),
    ("whole_recipe", "3", "100 kcal", {}, 100/3, 100),
    ("per serving", "4–6", "240 kcal", {}, 240, None),
    ("per serving", None, 0, {}, 0, None),
    ("whole recipe", "", 1200, {}, None, 1200),
    ("per 100 g", "4", "220 kcal", {}, None, None),
    ("per 100g", "4", "220 kcal", {"serving_weight_g": 125}, 275, 1100),
    ("per 100 grams", "5", "250 kcal", {"total_weight_g": 800}, 400, 2000),
    ("per 50 g", "", "125 kcal", {"serving_weight": "200 g"}, 500, None),
    ("per 100 g", "1 kg", "85 kcal", {}, None, 850),
    ("per 100 g", "2", "85 kcal", {"serving_weight_g": 100, "total_weight_g": 900}, None, None),
    ("per slice", "8 slices", "90 kcal", {}, 90, 720),
    ("per slice", "1 loaf", "90 kcal", {}, None, None),
    ("", "4", "123 kcal", {}, None, None),
    ("unknown", "6", "325 kcal", {}, None, None),
])
def test_matching_projection(basis, servings, amount, weights, single, total):
    recipe = dict(servings=servings, nutrition={"calories":amount, "serving_basis":basis}, **weights)
    original = deepcopy(recipe)
    card = preview.library_energy(recipe)
    assert card["kcal_per_serving"] == single
    assert card["kcal_at_base"] == total
    for scale in [0.5, 1, 7/6, 1.75, 2, 10/3]:
        for mode, source in [("whole_recipe", total), ("per_serving", single)]:
            rows, _, displayed, modes, *_ = preview.preview_nutrition(recipe, scale, mode)
            if source is None:
                assert mode not in modes
                continue
            assert displayed == mode
            calories = float(rows[0]["value"].split()[0].replace(",", ""))
            assert calories == pytest.approx(source * (scale if mode == "whole_recipe" else 1))
    assert recipe == original


@pytest.mark.parametrize("invalid", [None, "", False, "NaN", "Infinity", "-3 kcal", "1,2 kcal", "?", "0/0"])
def test_no_invented_calories(invalid):
    result = preview.library_energy({"nutrition":{"serving_basis":"per serving","calories":invalid},"servings":"4"})
    assert not result["energy"] and result["calories"] is None
    assert not result.get("kcal_at_base")


def test_original_amount_survives_unknown_basis_and_legacy_scale_applied_once():
    recipe = {"servings":"8", "scaling":{"base_servings":"4", "selected_multiplier":2},
              "nutrition":[{"name":"energy","value":"100 kcal"}]}
    original = preview.library_energy(recipe)
    assert original["energy"] == "100 kcal" and original["serving_basis"] == ""
    assert original["kcal_per_serving"] is None and original["kcal_at_base"] is None
    recipe["nutrition_serving_basis"] = "per serving"
    assert preview.library_energy(recipe)["kcal_at_base"] == 400
    assert preview.preview_nutrition(recipe, 2, "whole_recipe")[0][0]["value"] == "800 kcal"
    recipe["nutrition"] = {"calories":"180 kJ"}
    assert preview.library_energy(recipe)["energy"] == "180 kJ"
    assert preview.library_energy(recipe)["calories"] is None


def test_meal_snapshot_requires_an_explicit_basis_and_converts_weight():
    recipe = {"url":"https://example.test/stew", "name":"Stew", "servings":"4",
              "nutrition":{"calories":"200 kcal"}}
    with pytest.raises(tracking.NutritionValidationError):
        tracking.build_recipe_nutrition_snapshot(recipe, 2)
    recipe["nutrition"]["serving_basis"] = "per 100 g"
    with pytest.raises(tracking.NutritionValidationError):
        tracking.build_recipe_nutrition_snapshot(recipe, 2)
    recipe["serving_weight_g"] = 125
    assert tracking.build_recipe_nutrition_snapshot(recipe, 2)["nutrition"]["calories"] == 500


def test_estimate_uses_original_quantities_and_known_weight():
    recipe = {"servings": "8", "scaling": {"base_servings": "4", "selected_multiplier": 2},
              "ingredients": [{"ingredient": "rice", "quantity": "2", "unit": "cup", "base_quantity": "1"}],
              "nutrition": {"total_weight_g": 800}, "nutrition_serving_basis": "per 100 g"}
    basis = editor.recipe_nutrition_serving_basis(recipe["nutrition"], recipe["nutrition_serving_basis"])
    prompt = editor.build_nutrition_estimate_prompt(recipe, basis)
    source = json.loads(prompt.split("Recipe JSON:\n", 1)[1])
    assert source["serving_basis"] == "per 100 g"
    assert source["servings"] == "4" and source["total_weight_g"] == "800"
    assert source["ingredients"][0]["quantity"] == "1"


@pytest.mark.parametrize("basis", ["whole recipe", "per 100 g", "unknown", ""])
def test_menu_estimate_does_not_copy_unconverted_amount_into_per_serving(basis):
    rows = [{"key": "serving_basis", "value": basis}, {"key": "calories", "value": "425 kcal"}]
    inference = recipe_routes._menu_nutrition_inference_from_rows(rows, model="test")
    assert inference["calories"] == "425 kcal"
    assert inference["calories_per_serving"] is None
    assert not editor.editable_restaurant_usage_calories({"nutrition": inference})


@pytest.mark.parametrize("existing", [{"calories": 0}, {"energy": "425 kcal"}, [{"name": "energy", "value": 0}]])
def test_menu_import_keeps_existing_energy_with_no_basis(monkeypatch, existing):
    def unexpected_estimate(*args, **kwargs):
        pytest.fail("Existing energy triggered a new estimate")
    monkeypatch.setattr(recipe_routes, "estimate_recipe_nutrition", unexpected_estimate)
    result = recipe_routes.ensure_menu_recipe_serving_basis_estimate("https://example.test/tea", {
        "raw": {"nutrition": existing},
    })
    assert result["already_complete"]


def test_estimate_prompt_has_no_sample_answers_and_persists_origin(monkeypatch, tmp_path):
    configure_recipe_save_storage(monkeypatch, tmp_path)
    url = "https://example.test/stew"
    seed_recipe(url, nutrition_inference={"status":"not_generated"})
    payload = editable_payload(url, nutrition=[])
    client = recipe_route_client()
    monkeypatch.setenv("OPENAI_API_KEY", "fixture")
    monkeypatch.setattr(editor, "get_openai_client", lambda: None)
    monkeypatch.setattr(editor, "record_openai_usage", lambda *a, **kw: None)
    monkeypatch.setattr(editor, "job_model_value_for_env", lambda *_: ("test-nutrition", "fixture"))
    replies = iter(["175 kcal", "", "NaN kcal"])
    def mock_completion(client, request, **kwargs):
        prompt = request["messages"][1]["content"]
        assert "659" not in prompt and "329.5" not in prompt and "57 g" not in prompt
        schema = json.loads(prompt.split("estimates.\n",1)[1].split("\n\nRules:",1)[0])
        assert schema == {"nutrition":dict.fromkeys(editor.NUTRITION_ESTIMATE_FIELDS, "")}
        assert "broth" in prompt and "exactly once" in prompt
        content = json.dumps({"nutrition":{"calories":next(replies),"protein":"6 g"}})
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])
    monkeypatch.setattr(editor, "throttled_chat_completion", mock_completion)
    estimate = editor.estimate_recipe_nutrition(payload)
    assert estimate["ok"]
    payload["nutrition"] = estimate["nutrition"]
    payload["nutrition_inference"] = recipe_routes._menu_nutrition_inference_from_rows(
        estimate["nutrition"], model=estimate["model"])
    response = client.post("/api/recipe", json={"original_url":url, "recipe":payload})
    assert response.status_code == 200, response.get_json()
    saved = editor.load_recipe_output(url)
    assert saved["nutrition"]["calories"] == "175 kcal"
    assert saved["nutrition_inference"]["status"] == "generated"
    assert saved["nutrition_inference"]["model"] == "test-nutrition"
    for _ in range(2):
        assert not editor.estimate_recipe_nutrition(payload)["ok"]


def test_uploaded_calorie_value_without_basis_does_not_acquire_one(monkeypatch, tmp_path):
    configure_recipe_save_storage(monkeypatch, tmp_path)
    url = "uploaded://fixture/recipe"
    seed_recipe(url)
    payload = editable_payload(url)
    client = recipe_route_client()
    response = client.post("/api/recipe", json={"original_url":url, "recipe":payload})
    assert response.status_code == 200
    nutrition = editor.load_recipe_output(url)["nutrition"]
    assert nutrition["calories"] == "120 kcal" and not nutrition.get("serving_basis")
