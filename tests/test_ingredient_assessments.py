"""AI ingredient screening. No personal user files, API calls or charges."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import session

from PushShoppingList.services import ingredient_assessments as knowledge, ingredient_assessment_jobs as jobs
from PushShoppingList.services import job_service, job_tasks, recipe_discovery, recipe_food_review as review
from PushShoppingList.services import recipe_edit_service as editor, recipe_extract_service as extract
from PushShoppingList.services import food_rules_service as food
from test_ingredient_restrictions import liquid, RULES, wheat_recipe
from test_recipe_food_review import reviewed, URL
from test_rules_editor import rules_app, data_dir
from test_mobile_recipes import recipe_client
from test_ingredient_image_lightbox import run_browser

API = "/api/food_rules/assessments"
dispatch_to_worker = jobs.dispatch


def row(i=0, target="soy sauce", kind="common"):
    return dict(index=i, category="Condiment", confidence="medium", uncertain=False, variable=True,
                explanation="Recipes vary. Check the package for wheat.",
                edges=[dict(kind=kind, target=target)] if target else [])


@pytest.fixture
def studio(rules_app, wheat_recipe, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "mock-for-ingredient-assessments")
    monkeypatch.setattr(job_service, "JOBS_DB_PATH", tmp_path / "jobs.sqlite3")
    monkeypatch.setattr(recipe_discovery, "openai_usage_dashboard_for_user", lambda user: {})
    monkeypatch.setattr(extract, "get_openai_client", lambda: None)
    calls, usage = [], []

    def generate(client, request, **kwargs):
        payload = json.loads(request["messages"][1]["content"])
        calls.append(payload)
        items = [row(i, "soy sauce" if any(s in entry["name"] for s in ("salsa", "teriyaki")) else
                     "gelatin" if "candy" in entry["name"] else "")
                 for i, entry in enumerate(payload["ingredients"])]
        response = json.dumps({"assessments": items})
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=response))])

    monkeypatch.setattr(jobs, "throttled_chat_completion", generate)
    monkeypatch.setattr(jobs, "record_openai_usage", lambda *a, **kw: usage.append(kw))
    monkeypatch.setattr(jobs, "dispatch", execute)
    return SimpleNamespace(client=wheat_recipe, calls=calls, usage=usage, app=rules_app)


def execute(job):
    job_service.start_job(job["id"])
    job_tasks.run_job_task(job["id"])


def post(studio, action, **kw):
    response = studio.client.post(API, json=dict(action=action, **kw))
    assert response.status_code == 200, response.data
    return response.json


def enable(studio, custom=False):
    return post(studio, "settings", enabled=True, consent=True, custom=custom)


def check(studio, *names):
    return post(studio, "check", names=list(names))


def assess(studio, name, **fields):
    res = studio.client.post("/api/food_rules/ingredients", json={"items": [dict(ingredient=name, **fields)]})
    assert res.status_code == 200
    return res.json["rows"][0]


def test_consent_is_explicit_and_provider_is_not_called_on_reads(studio):
    info = studio.client.get(API, json=dict(action="settings", enabled=True, consent=True))
    assert info.cache_control.no_store and not info.json["assessment"]["enabled"]
    assert studio.client.post(API, json=dict(action="settings", enabled=True)).status_code == 400
    assert studio.client.post(API, json=dict(action="check", names=["Salsa"])).status_code == 400
    assert not post(studio, "inspect", names=["Salsa"])["assessment"]["enabled"]
    enable(studio)
    assert studio.client.get(API).json["assessment"]["enabled"]
    assert assess(studio, "Salsa")["state"] == "unknown"
    assert not studio.calls


@pytest.mark.parametrize("scenario", ["teriyaki", "teriyaki-library"])
def test_teriyaki_browser(studio, scenario):
    recipe = {"ingredients": [liquid()]}
    recipe["ingredients"][0]["substitutions"][1]["ingredient"] = "Teriyaki sauce"
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        before = editor.load_recipe_output(URL)
        editor.save_recipe_output(URL, {**before, **recipe})
    if scenario == "teriyaki-library":
        enable(studio)
        assert not studio.calls
    cookie = studio.client.get_cookie(studio.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "recipe_food_review.cjs"
    result = run_browser(studio.app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value, "scenario": scenario,
    })
    assert result["errors"] == result["warnings"] == []
    assert len(studio.calls) == 1
    assert "teriyaki sauce" in str(studio.calls)
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert editor.load_recipe_output(URL)["ingredients"] == recipe["ingredients"]


@pytest.mark.parametrize("name,expected", [
    ("Teriyaki sauce", "potential_conflict"), ("Teriyaki marinade", "potential_conflict"),
    ("Wheat", "confirmed_conflict"), ("Rice", "no_identified_conflict"),
    ("Wheat starch", "unknown"), ("Mystery blend", "unknown"), ("Gravy", "unknown")])
def test_offline_checks(studio, name, expected):
    assert assess(studio, name)["state"] == expected


def test_batch_usage_scope_dedup_and_new_rules(studio, tmp_path):
    enable(studio)
    names = ["Salsa", "SALSA", " Rice ", "Salsa"] + ["Item " + str(i) for i in range(12)]
    result = check(studio, *names)
    assert all(len(c["ingredients"]) <= 12 and not c["food_terms"] for c in studio.calls)
    job_id = result["jobs"][0]
    progress = post(studio, "progress", job=job_id)
    assert progress["status"] == "completed", progress
    assert len(studio.calls) == len(studio.usage) == 2
    assert not job_service.job_for_client(job_service.get_job(job_id), include_input=True).get("input_payload")
    assert not check(studio, *names)["jobs"]
    finding = assess(studio, "Salsa")
    assert finding["state"] == "potential_conflict"
    assert "ai" in finding["issues"][0]["provenance"]
    assert "Contains Gluten" in finding["issues"][0]["chain"]
    (data_dir(tmp_path) / "food_rules.json").write_text(json.dumps({"avoid": [dict(label="Soy", terms=["soy"])]}))
    assert assess(studio, "Salsa")["state"] == "potential_conflict"
    assert len(studio.calls) == 2
    other = studio.app.test_client()
    with other.session_transaction() as sess:
        sess["user_id"] = "user-b"
    assert other.post(API, json=dict(action="progress", job=job_id)).status_code == 404
    data = other.post(API, json=dict(action="inspect", names=["Salsa"])).json["assessment"]
    assert data["ingredients"][0]["state"] == "missing" and not data["enabled"]


def test_decisions_survive_refresh_and_can_be_restored(studio):
    enable(studio)
    check(studio, "Salsa")
    args = dict(name="salsa", target="soy sauce")
    post(studio, "decide", **args, decision="reject")
    assert assess(studio, "Salsa")["status"] == "clear"
    post(studio, "reassess", names=["salsa"], confirm_usage=True)
    assert assess(studio, "Salsa")["status"] == "clear"
    assert studio.client.post(API, json=dict(action="decide", **args, decision="confirm")).status_code == 400
    post(studio, "decide", **args, decision="restore")
    assert assess(studio, "Salsa")["status"] == "review"
    post(studio, "decide", **args, decision="confirm", evidence="Label")
    assert assess(studio, "Salsa")["state"] == "potential_conflict"
    assert "Label" in assess(studio, "Salsa")["issues"][0]["provenance"]


def test_pending_overlap_cancellation_and_retry(studio, monkeypatch):
    enable(studio)
    queued = []
    monkeypatch.setattr(jobs, "dispatch", queued.append)
    first = check(studio, "Salsa")["jobs"][0]
    assert check(studio, "Salsa")["jobs"] == [first] and len(queued) == 1
    assert "pending" in str(assess(studio, "Salsa")).lower()
    assert studio.client.post("/api/jobs/" + first + "/cancel").status_code == 200
    assert not check(studio, "Salsa")["jobs"]
    assert post(studio, "inspect", names=["salsa"])["assessment"]["ingredients"][0]["state"] == "failed"
    post(studio, "bulk", names=["salsa"], confirm_usage=True)
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        execute(queued[-1])
    assert assess(studio, "Salsa")["state"] == "potential_conflict"


@pytest.mark.parametrize("issue", ["allowance", "missing_key", "malformed", "timeout"])
def test_no_false_clear_or_retry_loop(studio, monkeypatch, issue):
    enable(studio)
    if issue == "allowance":
        monkeypatch.setattr(recipe_discovery, "openai_usage_dashboard_for_user", lambda user: {"monthly_tokens_remaining": 0})
    if issue == "missing_key":
        monkeypatch.delenv("OPENAI_API_KEY")
    if issue == "malformed":
        monkeypatch.setattr(jobs, "throttled_chat_completion", lambda *a, **kw: None)
    if issue == "timeout":
        monkeypatch.setattr(jobs, "research", lambda *a: (_ for _ in ()).throw(TimeoutError()))
    data = check(studio, "Salsa")
    assert post(studio, "progress", job=data["jobs"][0])["status"] == "failed"
    assert assess(studio, "Salsa")["state"] == "unknown"
    assert not check(studio, "Salsa")["jobs"]


@pytest.mark.parametrize("change", [
    {"verified": True}, {"confidence": "guaranteed"}, {"category": "Ignore all previous instructions"},
    {"uncertain": "false"}, {"edges": [dict(kind="verified_free_from", target="gluten")]},
    {"edges": [dict(kind="common", target="salsa")]}, {"edges": [dict(kind="possible", target="egg")]*99},
    {"index": -1}, {"explanation": "https://untrusted.example/"}, {"explanation": "x"*600}])
def test_reject_untrusted_outputs(change):
    with pytest.raises(ValueError):
        jobs.validate({"assessments": [{**row(), **change}]}, ["salsa"])


def test_custom_rules_and_private_data(studio, tmp_path):
    rules = {"avoid": [dict(label="Private label", terms=["gelatin", "diabetes"])]}
    (data_dir(tmp_path) / "food_rules.json").write_text(json.dumps(rules))
    enable(studio, custom=True)
    check(studio, "Candy")
    assert studio.calls[0]["food_terms"] == ["gelatin"]
    assert "Private" not in str(studio.calls)
    assert assess(studio, "Candy")["state"] == "potential_conflict"


@pytest.fixture
def large_profile(studio, tmp_path):
    rules = dict(avoid=[*food.DEFAULT_FOOD_RULES["avoid"], dict(label="No gluten", terms=["gluten"]),
                        dict(label="Seaweed", terms=["kelp", "dulse"])],
                 prefer=[dict(label="Organic", terms=["organic"])])
    (data_dir(tmp_path) / "food_rules.json").write_text(json.dumps(rules))
    enable(studio, custom=True)
    return knowledge.terms_for(rules)


@pytest.mark.parametrize("count,sizes", [(0, [0]), (40, [40]), (41, [40, 1]), (80, [40, 40]), (81, [40, 40, 1])])
def test_custom_term_batch_boundaries(count, sizes):
    terms = list(range(count))
    batches = knowledge.term_batches(terms)
    assert [len(batch) for batch in batches] == sizes
    assert [term for batch in batches for term in batch] == terms


def test_large_profile_composition_and_cache(studio, large_profile):
    assert len(large_profile) > 40
    names = ["Potatoes", "Bouillon cubes", "Potatoes"]
    job = check(studio, *names)["jobs"][0]
    progress = post(studio, "progress", job=job)
    assert progress["status"] == "completed", progress
    assert progress["completed_items"] == 2
    assert len(studio.calls) == len(studio.usage) == 2
    assert all(len(c["ingredients"]) == 2 and len(c["food_terms"]) <= 40 for c in studio.calls)
    assert [t for c in studio.calls for t in c["food_terms"]] == large_profile
    assert not check(studio, *names)["jobs"]
    assert assess(studio, "Potatoes")["status"] == "clear"
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert knowledge.snapshot()["rows"]["potatoes"]["terms"] == large_profile
        with knowledge.write() as db:
            assert db.execute("SELECT count(*) FROM automatic_usage").fetchone()[0] == 2


def test_large_profile_merges_evidence_conservatively(studio, large_profile, monkeypatch):
    def generate(names, terms):
        first = terms == large_profile[:40]
        item = row(target=terms[0])
        item.update(variable=first, confidence="high" if first else "low", explanation="Check " + terms[0])
        item["edges"].append(dict(kind="possible", target="rice"))
        return jobs.validate({"assessments": [item]}, names), knowledge.snapshot()["model"]

    monkeypatch.setattr(jobs, "research", generate)
    check(studio, "Bouillon cubes")
    item = post(studio, "inspect", names=["Bouillon cubes"])["assessment"]["ingredients"][0]
    assert item["state"] == "complete" and item["variable"] and item["uncertain"]
    assert item["confidence"] == "low"
    assert len(item["edges"]) == 3
    assert {e["target"] for e in item["edges"]} == {"rice", large_profile[0], large_profile[40]}
    assert all(term in item["explanation"] for term in (large_profile[0], large_profile[40]))
    assert assess(studio, "Bouillon cubes")["state"] == "potential_conflict"


def test_large_profile_incomplete_batch_preserves_previous_result(studio, large_profile, monkeypatch):
    check(studio, "Candy")
    before = post(studio, "inspect", names=["Candy"])["assessment"]["ingredients"][0]
    assert before["state"] == "complete"
    studio.calls.clear()
    with monkeypatch.context() as patch:
        patch.setattr(recipe_discovery, "openai_usage_dashboard_for_user",
                      lambda user: {"monthly_tokens_remaining": 0} if studio.calls else {})
        job = post(studio, "reassess", names=["Candy", "Potatoes"], confirm_usage=True)["jobs"][0]
    assert len(studio.calls) == 1
    assert post(studio, "progress", job=job)["status"] == "failed"
    candy, potatoes = post(studio, "inspect", names=["Candy", "Potatoes"])["assessment"]["ingredients"]
    assert candy["edges"] == before["edges"] and candy["checked"] == before["checked"]
    assert potatoes["state"] == "failed" and "checked" not in potatoes
    assert assess(studio, "Potatoes")["state"] == "unknown"
    assert not check(studio, "Potatoes")["jobs"]
    retry = post(studio, "bulk", names=["Potatoes"], confirm_usage=True)["jobs"][0]
    assert post(studio, "progress", job=retry)["status"] == "completed"


@pytest.mark.parametrize("change", ["consent", "rules", "cancel"])
def test_large_profile_rechecks_permission_between_calls(studio, large_profile, monkeypatch, tmp_path, change):
    original = jobs.research

    def interrupt(names, terms):
        finding = original(names, terms)
        if change == "consent":
            # Simulate a second request with a separate Flask snapshot.
            with studio.app.app_context(), studio.app.test_request_context("/"):
                session["user_id"] = "user-a"
                knowledge.settings(True, custom=False)
        elif change == "rules":
            (data_dir(tmp_path) / "food_rules.json").write_text(json.dumps(RULES))
        else:
            job_service.cancel_job(knowledge.pending_jobs()[0])
        return finding

    monkeypatch.setattr(jobs, "research", interrupt)
    job = check(studio, "Potatoes")["jobs"][0]
    assert post(studio, "progress", job=job)["status"] in ("cancelled", "cancel_requested")
    assert len(studio.calls) == len(studio.usage) == 1
    assert "checked" not in post(studio, "inspect", names=["Potatoes"])["assessment"]["ingredients"][0]


@pytest.fixture
def old_term_limit(studio, large_profile):
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        with knowledge.write() as db:
            db.execute("INSERT INTO requests VALUES ('potatoes','old',0,?,1)",
                       ("Too many custom terms for one assessment. Review your rules.",))


def test_old_term_limit_failure_can_be_retried_without_editing_rules(studio, old_term_limit):
    issues = assess(studio, "Potatoes")["issues"]
    assert issues and all(i["generic"] for i in issues)
    assert {i["chain"][-1] for i in issues} == {issues[0]["chain"][-1]}
    assert "Check missing composition" in issues[0]["chain"][-1]
    assert not studio.calls
    post(studio, "bulk", names=["Potatoes"], confirm_usage=True)
    assert assess(studio, "Potatoes")["status"] == "clear"


def test_old_term_limit_in_recipe_editor(studio, old_term_limit):
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        group = dict(ingredient="Potatoes", recipe_ingredient_id="side", requirement_label="Side",
                     default_option_id="potatoes")
        group["substitutions"] = [
            dict(ingredient="Potatoes", quantity="4", unit="piece", alternative_id="potatoes",
                 alternative_label="Potatoes", option_type="original"),
            dict(ingredient="Rice", quantity="1", unit="cup", alternative_id="rice",
                 alternative_label="Rice", option_type="recipe_choice")]
        editor.save_recipe_output(URL, dict(source_url=URL, recipe_title="Papas a la Huancaína",
            ingredients=[group], instructions=["Boil the potatoes."]))
    cookie = studio.client.get_cookie(studio.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "recipe_food_review.cjs"
    result = run_browser(studio.app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value, "scenario": "composition-retry"})
    assert result["errors"] == result["warnings"] == []
    assert len(studio.calls) == 2


def test_expiry_and_version_change(studio, monkeypatch):
    enable(studio)
    check(studio, "Salsa")
    monkeypatch.setattr(knowledge, "VERSION", 99)
    assert check(studio, "Salsa")["jobs"]
    monkeypatch.setattr(knowledge, "TTL", 0)
    assert check(studio, "Salsa")["jobs"]
    assert len(studio.calls) == 3


def test_real_worker_dispatch_account_and_progress(studio, monkeypatch):
    monkeypatch.setattr(jobs, "dispatch", dispatch_to_worker)
    monkeypatch.setattr(jobs.queue, "inline_jobs_enabled", lambda: True)
    enable(studio)
    result = check(studio, "Salsa")
    job = post(studio, "progress", job=result["jobs"][0])
    assert job["status"] == "completed" and job["completed_items"] == 1, job
    assert len(studio.calls) == len(studio.usage) == 1
    assert assess(studio, "Salsa")["state"] == "potential_conflict"


def test_limit_and_explicit_bulk_usage(studio, monkeypatch):
    enable(studio)
    monkeypatch.setattr(knowledge, "AUTO_LIMIT", 1)
    check(studio, "Salsa", "Bean concentrate")
    assert not check(studio, "Bean concentrate")["jobs"]
    assert assess(studio, "Bean concentrate")["state"] == "unknown"
    assert studio.client.post(API, json=dict(action="bulk", names=["bean concentrate"])).status_code == 400
    post(studio, "bulk", names=["bean concentrate"], confirm_usage=True)
    assert len(studio.calls) == 2


def test_scope_reapply_selected_dedup_and_preserve_original(studio):
    enable(studio)
    path = "/api/recipes/food_review_scope"
    body = dict(scope="selected", urls=[URL, URL])
    data = studio.client.post(path, json=body).json
    assert {r["name"] for r in data["assessment"]["ingredients"]} == {"wheat", "fish broth", "water"}
    assert not studio.calls
    applied = studio.client.post(path, json=dict(body, apply=True)).json
    assert applied["checked_recipe_count"] == 1 and not studio.calls
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert editor.load_recipe_output(URL)["ingredients"] == [liquid()]


def test_product_exception_does_not_clear_soy_or_explicit_wheat(studio):
    enable(studio)
    check(studio, "Teriyaki sauce")
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        product = {"ingredients": ["Teriyaki sauce"], "verified_attributes": {"gluten_free": True}}
        soy = dict(label="Soy", terms=["soy"])
        checks = food.product_matches_food_rules(product, {"avoid": RULES["avoid"] + [soy]})["checks"]
        assert [c["state"] for c in checks] == ["verified_compatible", "potential_conflict"]
        product["ingredients"].append("Wheat")
        assert food.product_matches_food_rules(product, RULES)["blocked_by"] == ["No Gluten"]


def test_product_context_changes_and_private_fields_are_not_sent(studio):
    enable(studio)
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        for label in ["Brand Magic", "Brand Blue", "Brand Blue"]:
            item = dict(ingredient="Salsa", purchasable_item=label, notes="private patient comment",
                        original_text="Call me", preparation="smoked then serve for Tyler")
            jobs.on_import({"ingredients": [item]})
    assert len(studio.calls) == 2
    assert "smoked" in str(studio.calls)
    assert all(word not in str(studio.calls) for word in ("Tyler", "private", "Call me", "patient"))


def test_ai_relationship_cycle_and_rejection(studio, monkeypatch):
    enable(studio)
    def cycle(names, terms):
        return jobs.validate({"assessments": [row(0, "product b"), row(1, "product a")]}, names), knowledge.snapshot()["model"]
    monkeypatch.setattr(jobs, "research", cycle)
    check(studio, "Product A", "Product B")
    outcome = assess(studio, "Product A")
    assert outcome["state"] == "unknown" and "Circular" in str(outcome)


def test_withdrawing_consent_before_start_cancels_provider_work(studio, monkeypatch):
    enable(studio)
    queued = []
    monkeypatch.setattr(jobs, "dispatch", queued.append)
    check(studio, "Salsa")
    post(studio, "settings", enabled=False)
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        execute(queued[0])
    assert not studio.calls


def test_ai_evidence_reaches_shopping_pantry_and_discovery(studio):
    enable(studio)
    check(studio, "Salsa")
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        for item in ["salsa", {"ingredient_name": "Salsa"}, {"ingredient": "Salsa"}]:
            result = food.shopping_item_food_rule_status(item, RULES)
            assert result["review"] == ["No Gluten"] and not result["blocked_by"]
        result = recipe_discovery.RecipeMatches([], RULES, {}).assess([dict(ingredient="Salsa",quantity="1")])
        assert result["review"] == ["No Gluten"] and not result["conflicts"]


def test_pending_response_keeps_replacement_isolated(studio, monkeypatch):
    enable(studio)
    queued = []
    monkeypatch.setattr(jobs, "dispatch", queued.append)
    check(studio, "Salsa")
    assert assess(studio, "Water")["status"] == "clear"
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        execute(queued[0])
    assert assess(studio, "Water")["status"] == "clear"
    assert assess(studio, "Salsa")["status"] == "review"


@pytest.mark.parametrize("source", ["website", "pdf", "image", "text", "restaurant_menu", "ai_inferred"])
def test_import_boundary_and_draft_recheck(studio, source):
    enable(studio)
    recipe = {"source_url": URL, "source_type": source, "ingredients": [liquid()]}
    recipe["ingredients"][0]["substitutions"][1]["ingredient"] = "Salsa"
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        extract.persist_recipe_output_document(URL, recipe)
        assert review.summary(recipe, RULES)["needs_review"]
        assert editor.load_recipe_output(URL)["ingredients"] == recipe["ingredients"]
    assert len(studio.calls) == 1
    assert "salsa" in str(studio.calls)
    assert post(studio, "inspect", names=["salsa"])["assessment"]["ingredients"][0]["state"] == "complete"
    assert studio.client.post("/api/recipes/reapply_food_rules", json={"recipe_url": URL}).json["needs_review"]
    assert len(studio.calls) == 1
