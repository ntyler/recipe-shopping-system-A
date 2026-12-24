"""Exercise the real queue, shared evaluator and isolated temporary accounts. No live AI."""
import json
from pathlib import Path
from types import SimpleNamespace

from flask import session
import pytest

from PushShoppingList.services import ingredient_assessment_jobs as jobs, ingredient_assessments as knowledge
from PushShoppingList.services import rule_analysis, rule_analysis_jobs as worker
from PushShoppingList.services import recipe_edit_service as editor, recipe_food_review, food_rules_service
from test_ingredient_assessments import studio, post, enable, row, API, execute
from test_ingredient_restrictions import wheat_recipe
from test_recipe_food_review import reviewed, URL
from test_rules_editor import rules_app, data_dir
from test_mobile_recipes import recipe_client
from test_ingredient_image_lightbox import run_browser


@pytest.fixture
def matrix(studio, monkeypatch, tmp_path):
    def generate(client, request, **kwargs):
        data = json.loads(request["messages"][1]["content"])
        studio.calls.append(data)
        checks = []
        for item in data["ingredients"]:
            for rule in data["rules"]:
                concern = "bouillon" in item["name"] and "citric acid" in rule["terms"]
                checks.append(dict(ingredient=item["index"], rule=rule["index"],
                                   finding="potential_conflict" if concern else "no_indication",
                                   reason="Some bouillon may use citric acid as an acidifier." if concern else "",
                                   verify="Check the label." if concern else ""))
        result = dict(checks=checks)
        if data["composition"]:
            result["assessments"] = [dict(row(item["index"], ""), category="Food",
                variable="potatoes" not in item["name"], explanation="Formulation depends on preparation.")
                for item in data["ingredients"]]
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(result)))])
    monkeypatch.setattr(jobs, "throttled_chat_completion", generate)
    studio.path = data_dir(tmp_path) / "food_rules.json"
    studio.rules = dict(avoid=[dict(label="No citric acid", terms=["citric acid"]),
                               dict(label="No gluten", terms=["gluten"])],
                        prefer=[dict(label="Prefer organic", terms=["organic"])], require=[], review=[])
    studio.path.write_text(json.dumps(studio.rules))
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        editor.save_recipe_output(URL, dict(source_url=URL, recipe_title="Papas a la Huancaína",
            cuisine="Peruvian", ingredients=[dict(ingredient=name, quantity="1", unit="cup")
            for name in ["Bouillon cubes", "Crema de huancaína sauce", "Potatoes"]], instructions=["Combine."]))
    return studio


def preview(studio):
    result = studio.client.post("/api/recipe_preview", json=dict(url=URL, include_food_review=True))
    return result.json["food_review"]


def run(studio, force=False, context=None, names=None):
    report = preview(studio)["assessment"]
    return post(studio, "refresh_rules" if force else "analyze", confirm_usage=True,
                context=context if context is not None else report["context"],
                names=names or [r["name"] for r in report["ingredients"]])


def test_local_warnings_and_no_silent_billing(matrix):
    for _ in range(2):
        report = preview(matrix)
        assert report["assessment"]["matrix"]["total"] == 9
        assert report["assessment"]["matrix"]["counts"] == {"off": 3, "local_only": 6}
        for group in report["groups"][:2]:
            item = next(iter(group.values()))[0]
            assert all(issue["generic"] for issue in item["issues"])
        matrix.rules["avoid"].reverse()
        matrix.path.write_text(json.dumps(matrix.rules))
    assert matrix.client.post(API, json=dict(action="analyze", confirm_usage=True, names=["sauce"])).status_code == 400
    enable(matrix)
    preview(matrix)
    assert matrix.client.post(API, json=dict(action="refresh_rules", names=["sauce"])).status_code == 400
    assert not matrix.calls


def test_context_incremental_analysis_and_coverage(matrix):
    enable(matrix, custom=True)
    completed = run(matrix)
    assert post(matrix,"progress",job=completed["jobs"][0])["status"] == "completed"
    assert len(matrix.calls) == len(matrix.usage) == 1
    assert matrix.usage[0]["metadata"]["source_kind"] == "food-rule-analysis"
    assert matrix.calls[0]["culinary_context"] == "peruvian"
    assert "No citric acid" not in str(matrix.calls)
    report = preview(matrix)
    assert report["assessment"]["matrix"]["counts"] == {"assessed": 9}
    item = next(iter(report["groups"][0].values()))[0]
    assert item["state"] == "potential_conflict"
    assert item["issues"][0]["provenance"].startswith("ai")
    assert not run(matrix)["jobs"]
    matrix.rules["avoid"].reverse()
    matrix.rules["avoid"][0]["label"] = "Renamed"
    matrix.path.write_text(json.dumps(matrix.rules))
    assert not run(matrix)["jobs"]
    matrix.rules["avoid"].append(dict(label="One new rule", terms=["soy"]))
    matrix.path.write_text(json.dumps(matrix.rules))
    assert run(matrix)["jobs"]
    assert len(matrix.calls) == 2 and len(matrix.calls[-1]["rules"]) == 1
    assert not matrix.calls[-1]["composition"]
    assert run(matrix, names=["New sauce"])["jobs"]
    assert len(matrix.calls[-1]["ingredients"]) == 1
    assert run(matrix, context="grilled Tyler private medical notes")["jobs"]
    assert matrix.calls[-1]["culinary_context"] == "grilled"
    assert run(matrix,force=True)["jobs"]
    assert len(matrix.calls) == 5
    other = matrix.app.test_client()
    with other.session_transaction() as s:
        s["user_id"] = "user-b"
    assert other.post(API, json=dict(action="progress",job=completed["jobs"][0])).status_code == 404


def test_restricted_terms_and_provider_failure(matrix, monkeypatch):
    enable(matrix)
    run(matrix)
    assert preview(matrix)["assessment"]["matrix"]["counts"] == {"assessed":3,"local_only":6}
    assert "citric acid" not in str(matrix.calls)
    enable(matrix, custom=True)
    monkeypatch.setattr(worker, "research", lambda *args: (_ for _ in ()).throw(TimeoutError()))
    job = run(matrix)["jobs"][0]
    assert post(matrix, "progress", job=job)["status"] == "failed"
    assert preview(matrix)["assessment"]["matrix"]["counts"] == {"failed":6, "assessed":3}
    assert not rule_analysis.specifications({"avoid":[dict(terms=["diabetes","citric acid"])]},True)


def test_automatic_preferences_claims_and_consent(matrix, monkeypatch):
    queued = []
    monkeypatch.setattr(jobs, "dispatch", queued.append)
    post(matrix, "settings", enabled=True, consent=True, custom=True,
         options=dict(analyze=True, daily=1, added=False))
    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipe = editor.load_recipe_output(URL)
        jobs.on_import(recipe, dict(recipe, ingredients=[]))
        jobs.on_import(recipe, dict(recipe, ingredients=list(reversed(recipe["ingredients"]))))
        assert not queued
        jobs.on_import(recipe)
        jobs.on_import(recipe)
        assert len(queued) == 1 and len(queued[0]["input_payload"]["ingredients"]) == 1
    assert preview(matrix)["assessment"]["matrix"]["counts"]["pending"] == 3
    post(matrix, "settings", enabled=False)
    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        execute(queued[0])
    assert not matrix.calls


@pytest.mark.parametrize("bad", [dict(ingredient=-1),dict(rule=True),dict(finding="verified"),
    dict(reason="guaranteed safe"),dict(reason=""),dict(verify="https://invalid.com"),dict(extra=1)])
def test_bad_model_output(bad):
    cell = dict(ingredient=0,rule=0,finding="verify",reason="Check for a binder.",verify="Check the label.")
    with pytest.raises(ValueError):
        worker.validate({"checks":[dict(cell,**bad)]}, ["x"],["y"],False)
    with pytest.raises(ValueError):
        worker.validate({"checks":[cell,cell]}, ["x"],["y","z"],False)
    with pytest.raises(ValueError):
        worker.validate({"checks":[]}, ["x"],["y"],False)


def test_original_profile_volume_and_changed_inputs(matrix):
    rules = dict(avoid=[*food_rules_service.DEFAULT_FOOD_RULES["avoid"],
                        dict(label="No gluten",terms=["gluten"]),dict(label="No soy",terms=["soy"])],
                 prefer=[dict(label="Organic",terms=["organic"])])
    matrix.path.write_text(json.dumps(rules))
    enable(matrix, custom=True)
    ingredients = ["Bouillon cubes", "Chicken broth", "Crema de huancaína sauce", "Citric acid",
                   "Wheat flour", "Soy sauce", "Teriyaki sauce", "Worcestershire sauce", "Malt extract",
                   "Modified food starch"]
    assert run(matrix, names=ingredients + ingredients)["jobs"]
    assert sum(len(c["ingredients"])*len(c["rules"]) for c in matrix.calls) == 170
    assert all(len(c["ingredients"]) <= knowledge.BATCH for c in matrix.calls)
    assert len(matrix.calls) < len(ingredients)
    assert not run(matrix,names=ingredients[::-1])["jobs"]
    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        with rule_analysis.using("peruvian"):
            for name in ["Wheat flour","Citric acid"]:
                assert recipe_food_review.inspect_item({"ingredient":name},rules)["status"] == "conflict"
            nested = dict(ingredient="Soup", components=[dict(ingredient="Bouillon cubes")])
            assert recipe_food_review.inspect_item(nested,rules)["state"] == "potential_conflict"
    before = len(matrix.calls)
    run(matrix, names=ingredients + ["Seasoning blends","Natural flavors","Oats","Rice","Potatoes",
                                    "Olive oil","Salt"])
    assert sum(len(c["ingredients"]) for c in matrix.calls[before:]) == 7


def test_partial_batch_and_incremental_retry(matrix, monkeypatch):
    enable(matrix,custom=True)
    original = worker.research
    monkeypatch.setattr(worker,"PAIR_LIMIT",2)
    def interrupted(*args):
        if matrix.calls:
            raise TimeoutError()
        return original(*args)
    monkeypatch.setattr(worker,"research",interrupted)
    job = run(matrix,names=["Bouillon cubes"])["jobs"][0]
    assert post(matrix,"progress",job=job)["status"] == "failed"
    assert preview(matrix)["assessment"]["matrix"]["counts"] == {"assessed":2, "failed":1, "missing":6}
    monkeypatch.setattr(worker,"research",original)
    run(matrix,names=["Bouillon cubes"])
    assert len(matrix.calls[-1]["rules"]) == 1
    assert preview(matrix)["assessment"]["matrix"]["counts"] == {"assessed":3, "missing":6}


def test_rule_change_opt_in_and_removal(matrix):
    post(matrix,"settings",enabled=True,consent=True,custom=True,options=dict(rules=True,analyze=True))
    run(matrix)
    matrix.rules["avoid"].append(dict(label="No soy",terms=["soy"]))
    assert matrix.client.post("/api/food_rules",json=matrix.rules).status_code == 200
    assert len(matrix.calls) == 2
    assert matrix.calls[-1]["rules"] == [dict(index=0,category="avoid",terms=["soy"])]
    matrix.rules["avoid"].pop()
    assert matrix.client.post("/api/food_rules",json=matrix.rules).status_code == 200
    assert len(matrix.calls) == 2


def test_generic_ai_uncertainty_is_not_a_specific_conflict():
    cell = dict(ingredient=0, rule=0, finding="potential_conflict", reason="Formulation varies.",
                verify="Check the ingredient label.")
    pairs, _ = worker.validate({"checks":[cell]}, ["sauce"], ["rule"], False)
    assert pairs["sauce", "rule"]["finding"] == "unknown"


def test_saved_deltas_and_product_identity(matrix):
    post(matrix, "settings", enabled=True, consent=True, custom=True,
         options=dict(analyze=True, imports=False, added=True, changed=True))
    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipe = editor.load_recipe_output(URL)
        recipe["ingredients"].reverse()
        recipe["ingredients"][0]["quantity"] = "5"
        editor.save_recipe_output(URL, recipe)
        assert not matrix.calls
        sauce = dict(ingredient="Chili sauce", brand="Bay Kitchen")
        recipe["ingredients"].append(sauce)
        editor.save_recipe_output(URL, recipe)
        assert len(matrix.calls) == 1
        assert matrix.calls[-1]["ingredients"] == [dict(index=0, name="chili sauce · bay kitchen")]
        sauce["brand"] = "Pine Kitchen"
        editor.save_recipe_output(URL, recipe)
        assert len(matrix.calls) == 2
        assert matrix.calls[-1]["ingredients"] == [dict(index=0, name="chili sauce · pine kitchen")]
        editor.save_recipe_output(URL, recipe)
        assert len(matrix.calls) == 2


def test_expiry_policy_and_numeric_terms(matrix, monkeypatch):
    post(matrix, "settings", enabled=True, consent=True, custom=True, options=dict(analyze=True, stale=False))
    run(matrix)
    monkeypatch.setattr(knowledge, "TTL", 0)
    assert preview(matrix)["assessment"]["matrix"]["counts"] == {"stale": 9}
    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        jobs.on_import(editor.load_recipe_output(URL))
        assert len(matrix.calls) == 1
    assert run(matrix)["jobs"]
    quantitative = dict(avoid=[dict(terms=["sodium 500mg"]), dict(terms=["fat > 10g per serving"])])
    assert not rule_analysis.specifications(quantitative, True)
    assert not knowledge.terms_for(quantitative)


def test_food_matrix_browser(matrix):
    enable(matrix, custom=True)
    cookie = matrix.client.get_cookie(matrix.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "recipe_food_review.cjs"
    result = run_browser(matrix.app, f"require({json.dumps(str(script.resolve()))})", {
        "name":cookie.key, "value":cookie.value, "scenario":"matrix"})
    assert not result["errors"] and not result["warnings"]
    assert len(matrix.calls) == 2
