"""Cross-surface regressions. All accounts, labels and provider responses are synthetic."""
import json
from pathlib import Path
from datetime import date
from uuid import uuid4

import pytest
from flask import session

from PushShoppingList.routes import main_routes
from PushShoppingList.services import (
    food_answers, food_rules_service as food, ingredient_assessments as knowledge,
    ingredient_assessment_jobs as jobs, meal_plan_service as plans,
    meal_plan_shopping_service as shopping, pantry_service as pantry,
    personal_profiles, recipe_edit_service as editor, recipe_food_review as review,
    rule_analysis, rule_analysis_jobs as worker,
)
from test_food_profiles import draft
from test_ingredient_assessments import API, check, enable, large_profile, post, studio
from test_ingredient_restrictions import wheat_recipe
from test_mobile_recipes import recipe_client
from test_personal_profiles import change
from test_recipe_food_review import URL, reviewed
from test_rule_analysis import matrix, preview, run
from test_rules_editor import data_dir, rules_app


def rule(term):
    return dict(label="Check " + term, terms=[term])


def saved(studio, items, **fields):
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipe = dict(source_url=URL, recipe_title="Test dish", servings="2", ingredients=items,
                      instructions=["Mix."], **fields)
        editor.save_recipe_output(URL, recipe)
        return recipe


def discover(studio, **options):
    response = studio.client.post("/api/recipe-discovery", json=dict(action="local", **options))
    assert response.status_code == 200
    assert b"_food_scope" not in response.data and b"Private reference" not in response.data
    return next(row for row in response.json["ideas"] if row["saved_url"] == URL)


def test_saved_context_and_repeated_navigation(matrix):
    saved(matrix, [dict(ingredient="Bouillon cubes", quantity="1")], cooking_method="Grilled", cuisine_tags=["Thai"])
    enable(matrix, custom=True)
    run(matrix, context="grilled, thai", names=["Bouillon cubes"])
    for _ in range(2):
        checked = preview(matrix)["assessment"]["matrix"]
        assert checked["context"] == "grilled, thai"
        assert checked["rows"][0]["checks"][0]["state"] == "potential_conflict"
        from PushShoppingList.services import recipe_discovery
        with matrix.app.test_request_context("/"):
            session["user_id"] = "user-a"
            card = main_routes.mobile_recipe_cards(discovery=True, only_url=URL)[0]
            matcher = type("Context", (), {"assess": lambda self, items: rule_analysis.CONTEXT.get()})()
            assert recipe_discovery._food_match(matcher, card) == checked["context"]
        assert "No citric acid" in discover(matrix)["review"]
    assert len(matrix.calls) == 1


def test_source_answer_in_saved_discovery_only(matrix, monkeypatch):
    item = dict(ingredient="Rice", quantity="1")
    recipe = saved(matrix, [item], restaurant_id="Private reference")
    original = knowledge.snapshot

    def snapshot(**kwargs):
        data = original(**kwargs)
        record = dict(date=date.today().isoformat(), facts=[dict(kind="contains", value="gluten")])
        return dict(data, answers={(food_answers.source_key(recipe, URL), food_answers.identity(item)): [record]})

    monkeypatch.setattr(knowledge, "snapshot", snapshot)
    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert review.summary(recipe, matrix.rules)["conflicts"] == 1
        assert not food.shopping_item_food_rule_status(item, matrix.rules)["blocked_by"]
    assert "No gluten" in discover(matrix)["conflicts"]
    assert not matrix.calls


def contribution(item, monkeypatch, *, other=None):
    recipe = dict(ingredients=[item], servings="2")
    monkeypatch.setattr(shopping, "load_saved_recipe_output", lambda url: recipe)
    record = dict(id="prep", recipe_url=URL, recipe_name="Test", batch_servings=2)
    meals = [dict(id=str(i), date="2026-05-01", planned_servings=1, member_portions=[dict(member_id=pid)],
                  **plans.meal_ingredient_snapshot(recipe, [value]))
             for i, (pid, value) in enumerate([("me", item), ("second", other or item)])]
    return shopping._source_requirements("batch", record, meals, {})


def test_product_decision_through_planner_and_named_list(studio, tmp_path, monkeypatch):
    rules = dict(avoid=[rule("soy sauce")])
    (data_dir(tmp_path) / "food_rules.json").write_text(json.dumps(rules))
    enable(studio)
    check(studio, "Salsa")
    item = dict(ingredient="Salsa", upc="100001", formulation_version="v1", quantity="2")
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        scope = knowledge.decision_scope(item)
    post(studio, "decide", name="salsa", target="soy sauce", decision="confirm", evidence="Label",
         decision_scope=scope)
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        for product, matched in [(item, True), (dict(item, upc="100002"), False),
                                 (dict(item, formulation_version="v2"), False)]:
            source = contribution(product, monkeypatch)
            component = source["items"][0]["components"][0]
            assert knowledge.decision_scope(component) == knowledge.decision_scope(product)
            assert bool(food.shopping_item_food_rule_status(component, rules)["blocked_by"]) == matched
            named = shopping._list_detail(dict(id="trip", name="Trip", contributions=[source]))
            assert "100001" not in json.dumps(named)
            if matched:
                assert "Check soy sauce" in named["items"][0]["rule_warning"]
    assert len(studio.calls) == 1


def test_prep_batch_recipients_keep_their_own_choices(matrix, monkeypatch):
    monkeypatch.setattr(personal_profiles.family, "list_meal_plan_members",
                        lambda **kw: [dict(id="second", name="Sam", archived=False)])
    owner = dict(avoid=[rule("gluten")])
    house = personal_profiles.Household(owner)
    matrix.path.write_text(json.dumps(dict(owner, _household=house.state)))
    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        wheat, rice = dict(ingredient="Wheat"), dict(ingredient="Rice")
        assert not shopping._review_people([contribution(rice, monkeypatch, other=wheat)])
        assert any("My Profile" in w and "gluten" in w for w in
                   shopping._review_people([contribution(wheat, monkeypatch, other=rice)]))


@pytest.mark.parametrize("field", ["upc", "gtin", "sku", "formulation_version", "brand", "formulation"])
def test_pantry_normalization_retains_product_identity(field):
    product = {field: "1234", "ingredient_name": "Salsa"}
    assert pantry.normalize_pantry_item(product).get(field) == "1234"


@pytest.mark.parametrize("second", [dict(upc="200"), dict(barcode="22"), dict(formulation_version="B"), {}])
def test_pantry_increment_never_inherits_another_product(monkeypatch, second):
    existing = pantry.normalize_pantry_item(dict(ingredient_name="Salsa", upc="100", formulation_version="A"))
    inventory = dict(items=[existing])
    monkeypatch.setattr(pantry, "load_pantry_inventory", lambda **kw: inventory)
    monkeypatch.setattr(pantry, "save_pantry_inventory", lambda *a, **kw: None)
    result = pantry.add_or_increment_pantry_item(dict(ingredient_name="Salsa", **second))
    assert result["created"] and len(inventory["items"]) == 2


def test_rejecting_one_term_does_not_hide_a_different_concern(matrix, monkeypatch):
    matrix.path.write_text(json.dumps(dict(avoid=[dict(label="Acid or soy", terms=["citric acid", "soy"])])))
    enable(matrix, custom=True)
    run(matrix)
    monkeypatch.setattr(knowledge, "decisions_for", lambda item, data: {"soy": {"action": "reject"}})
    cell = preview(matrix)["assessment"]["matrix"]["rows"][0]["checks"][0]
    assert cell.get("state") == "potential_conflict"
    assert cell["ai"].get("finding") == "potential_conflict"


def estimate(studio, names, operation="analyze", **fields):
    return post(studio, "preflight", operation=operation, names=names, **fields)["estimate"]


def test_preflight_is_read_only_and_matches_real_plan(matrix, monkeypatch):
    enable(matrix, custom=True)
    queue = []
    monkeypatch.setattr(jobs, "dispatch", queue.append)
    names = ["blend " + str(i) for i in range(25)]
    matrix.path.write_text(json.dumps(dict(avoid=[rule("spice " + str(i)) for i in range(25)])))
    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        path = knowledge._path()
    before = path.read_bytes()
    report = estimate(matrix, names + names[:1])
    assert before == path.read_bytes() and not matrix.calls and not queue
    assert report["provider_requests"] == 18 and report["ingredients"] == 25
    assert report["eligible_pairs"] == report["missing_pairs"] == report["total_pairs"] == 625
    assert report["input_tokens"] > 0 and report["output_limit"] > 0
    run(matrix, names=names, context="")
    waiting = estimate(matrix, names)
    assert waiting["provider_requests"] == 0 and waiting["pending_pairs"] == 625
    from test_food_assessment_efficiency import work
    work(matrix, queue)
    assert len(matrix.calls) == report["provider_requests"]
    warm = estimate(matrix, names)
    assert warm["provider_requests"] == 0 and warm["reused_pairs"] == 625
    assert estimate(matrix, names, "refresh_rules")["provider_requests"] == 18


def test_preflight_composition_matches_worker(studio, large_profile):
    report = estimate(studio, ["salsa", "rice"], "bulk")
    assert report["provider_requests"] == 2 and not studio.calls
    post(studio, "bulk", names=["salsa", "rice"], confirm_usage=True)
    assert len(studio.calls) == 2
    assert not estimate(studio, ["salsa"], "bulk")["provider_requests"]


def test_preflight_long_rule_resumes_partial_work(matrix, monkeypatch):
    enable(matrix, custom=True)
    terms = ["spice " + str(i) for i in range(57)]
    matrix.path.write_text(json.dumps(dict(avoid=[dict(label="Long", terms=terms)])))
    original = worker.research

    def fail_second(*args):
        if len(matrix.calls) == 1:
            raise ValueError("test interruption")
        return original(*args)

    assert estimate(matrix, ["Broth"])["provider_requests"] == 3
    monkeypatch.setattr(worker, "research", fail_second)
    run(matrix, names=["Broth"], context="")
    monkeypatch.setattr(worker, "research", original)
    assert estimate(matrix, ["Broth"])["provider_requests"] == 2
    run(matrix, names=["Broth"], context="")
    assert len(matrix.calls) == 3


def test_household_changes_across_saved_recipe_editor_discovery_and_pinned_list(matrix):
    client = matrix.client
    item = dict(ingredient="Wheat", quantity="1")
    saved(matrix, [item])
    pid = change(client, "create", name="Sam")["people"][-1]["id"]
    change(client, "list", list="current", people=[pid])
    change(client, "select", people=[pid])
    assert not preview(matrix)["has_active_rules"]
    assert not discover(matrix)["conflicts"]
    assert "No gluten" in discover(matrix, household=True)["conflicts"]
    personal = draft(client)
    personal["food_rules"]["require"].append(rule("gluten"))
    personal["dietary"]["rows"]["require"].append(dict(id=uuid4().hex, independent=True, origin="manual"))
    assert client.post("/api/food_rules", json=personal).status_code == 200
    for people in (["me", pid], ["*"], ["me"]):
        change(client, "select", people=people)
        report = preview(matrix)
        row = client.post("/api/food_rules/ingredients", json=dict(items=[item], url=URL)).json["rows"][0]
        assert row["status"] == "conflict" and "My Profile" in row["issues"][0]["profiles"]
        assert "No gluten" in discover(matrix)["conflicts"]
        assert bool(report["configuration_conflicts"]) == (people != ["me"])
        if people != ["me"]:
            assert "Sam" in str(report["configuration_conflicts"])
        with matrix.app.test_request_context("/"):
            session["user_id"] = "user-a"
            assert not food.shopping_item_food_rule_status("Wheat")["blocked_by"]
            assert food.shopping_item_food_rule_status("Wheat", food.load_food_rules())["blocked_by"]
    assert not matrix.calls


def test_saved_selection_used_in_discovery_and_meal_snapshot(matrix):
    from test_ingredient_restrictions import liquid
    from PushShoppingList.services import ingredient_option_service as options

    for choice in ("water", "broth"):
        recipe = saved(matrix, [liquid()], ingredient_option_selections={"liquid": choice})
        with matrix.app.test_request_context("/"):
            session["user_id"] = "user-a"
            selected = options.resolve_ingredient_requirements(recipe, recipe["ingredient_option_selections"])
            snapshot = plans.meal_ingredient_snapshot(recipe, selected["items"])
            assert bool(review.summary(snapshot, matrix.rules)["conflicts"]) == (choice == "broth")
            assert bool(review.summary(recipe, matrix.rules)["conflicts"]) == (choice == "broth")
        assert ("No gluten" in discover(matrix)["conflicts"]) == (choice == "broth")
    assert not matrix.calls


def test_meal_components_reach_current_shopping_list_without_exposing_them(matrix, monkeypatch):
    item = dict(ingredient="Blend", components=["wheat"], upc="100001")
    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        source = contribution(item, monkeypatch)
        name = source["items"][0]["name"]
        monkeypatch.setattr(shopping, "load_shopping_plans",
                            lambda: dict(lists=[dict(id="current", contributions=[source])]))
        monkeypatch.setattr(main_routes, "load_items", lambda: [name])
        monkeypatch.setattr(main_routes, "recipe_url_rows", lambda: [])
        monkeypatch.setattr(main_routes, "product_choices_by_item", lambda: {})
        monkeypatch.setattr(main_routes, "build_store_view", lambda *args: [])
        monkeypatch.setattr(main_routes, "recipe_rows_context",
                            lambda **kw: {"recipe_view_rows": [], "food_rules": matrix.rules})
        context = main_routes.shopping_views_context()
        assert "100001" not in json.dumps(context["recipe_item_quantity_sources"])
        assert "No gluten" in context["food_rule_status"](name)["blocked_by"]


def test_full_rule_set_and_uncertainty_across_surfaces(matrix):
    rules = dict(avoid=[*food.DEFAULT_FOOD_RULES["avoid"], rule("gluten"), rule("soy")],
                 prefer=[rule("organic")])
    matrix.path.write_text(json.dumps(rules))
    item = dict(ingredient="Bouillon cubes", quantity="1", composition_status="unknown")
    saved(matrix, [item])
    report = preview(matrix)["assessment"]["matrix"]
    assert report["total"] == report["rules"] == 17
    assert report["unresolved"] >= 16
    editor_rows = matrix.client.post("/api/food_rules/ingredients", json=dict(items=[item])).json["rows"]
    assert editor_rows[0]["status"] == "review"
    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert len(food.product_matches_food_rules({"ingredients": [item]}, rules)["checks"]) == 17
        assert len(food.shopping_item_food_rule_status(item, rules)["review"]) == 16
    assert set(discover(matrix)["review"]) >= {r["label"] for r in rules["avoid"]}
    assert not matrix.calls


def test_account_and_authority_boundaries_for_preflight(matrix):
    enable(matrix, custom=True)
    report = preview(matrix)["assessment"]
    run(matrix)
    assert estimate(matrix, ["Bouillon cubes"], context="peruvian")["current_pairs"] == 3
    other = matrix.app.test_client()
    with other.session_transaction() as auth:
        auth["user_id"] = "user-b"
    body = dict(action="preflight", operation="analyze", names=["Bouillon cubes"], context="peruvian")
    assert other.post(API, json=body).status_code in (400, 401, 403)
    assert other.post(API, json=dict(action="settings", enabled=True, consent=True)).status_code == 200
    assert other.post(API, json=body).json["estimate"]["current_pairs"] == 0
    matrix.rules["avoid"].append(rule("soy"))
    matrix.path.write_text(json.dumps(matrix.rules))
    assert matrix.client.post(API, json=dict(body, scope_token=report["scope_token"])).status_code == 409
    delta = estimate(matrix, body["names"], context="peruvian")
    assert delta["missing_pairs"] == delta["queued_pairs"] == 1 and delta["reused_pairs"] == 3
    assert len(matrix.calls) == 1


def test_interrupted_work_obsolete_on_redelivery(matrix, monkeypatch):
    from test_food_assessment_efficiency import work
    enable(matrix, custom=True)
    queue = []
    monkeypatch.setattr(jobs, "dispatch", queue.append)
    run(matrix)
    work(matrix, queue)
    matrix.rules["avoid"].append(rule("soy"))
    matrix.path.write_text(json.dumps(matrix.rules))
    run(matrix)
    matrix.rules["avoid"].pop()
    matrix.path.write_text(json.dumps(matrix.rules))
    work(matrix, queue[-1:])
    assert len(matrix.calls) == 1
    assert preview(matrix)["assessment"]["matrix"]["counts"] == {"assessed": 9}
    assert not run(matrix)["jobs"]


def test_preflight_pricing_uses_configuration_only(matrix, monkeypatch):
    enable(matrix, custom=True)
    assert estimate(matrix, ["Salsa"])["cost_at_output_limit_usd"] is None
    monkeypatch.setenv("SHOPPING_APP_OPENAI_INPUT_COST_PER_1M_TOKENS", "1")
    monkeypatch.setenv("SHOPPING_APP_OPENAI_OUTPUT_COST_PER_1M_TOKENS", "2")
    result = estimate(matrix, ["Salsa"])
    expected = (result["input_tokens"] + result["output_limit"] * 2) / 1_000_000
    assert result["cost_at_output_limit_usd"] == pytest.approx(expected)
    assert not matrix.calls and not matrix.usage


def test_pantry_recipient_sync_browser(matrix):
    from test_ingredient_image_lightbox import run_browser
    change(matrix.client, "create", name="Sam")
    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        pantry.save_pantry_inventory({"items": [dict(id="grain", ingredient_name="Wheat", quantity=1)]})
    cookie = matrix.client.get_cookie(matrix.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "recipe_food_review.cjs"
    result = run_browser(matrix.app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value, "scenario": "recipient-sync"})
    assert not result["errors"] and not result["warnings"] and not matrix.calls


def test_stored_barcode_label_and_review_agree(matrix):
    client = matrix.client
    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        pantry.save_pantry_inventory({"items": [
            dict(id="jar", upc="7654321", ingredient_name="Salsa", product_name="Red salsa",
                 ingredients_text="tomato, wheat", quantity=1)
        ]})
    profile = client.get("/api/personal-profiles").json
    response = client.post("/api/personal-profiles", json=dict(
        action="label", revision=profile["revision"], barcode="7654321"))
    assert response.json["has_label"]
    assert response.json["checks"][0]["blocked_by"] == ["No gluten"]
    result = client.get("/sections/pantry?view=food-rules")
    assert result.cache_control.no_store and "No gluten" in result.json["markers"]["jar"]
    assert not matrix.calls


def test_rule_recheck_updates_shopping_groups_and_keeps_product_fields_private(matrix, monkeypatch):
    source = dict(ingredient="Grain mix", components=["Wheat"], upc="100001")
    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        data = contribution(source, monkeypatch)
        name = data["items"][0]["name"]
    monkeypatch.setattr(main_routes, "load_items", lambda: [name])
    monkeypatch.setattr(shopping, "load_shopping_plans", lambda: dict(lists=[dict(id="current", contributions=[data])]))
    response = matrix.client.get("/sections/recipe-view?view=food-rules")
    assert response.is_json and response.cache_control.no_store
    assert "No gluten" in response.json["markers"][name.lower()]
    assert b"100001" not in response.data and not matrix.calls


def test_repeated_meal_resolution_is_local_to_one_review(matrix, monkeypatch):
    counts = [0, 0]
    effective, metadata = personal_profiles.Household.effective, editor.load_recipe_output_metadata

    def count(*args, **kwargs):
        counts[0] += 1
        return effective(*args, **kwargs)

    def lookup(*args, **kwargs):
        counts[1] += 1
        return metadata(*args, **kwargs)

    monkeypatch.setattr(personal_profiles.Household, "effective", count)
    monkeypatch.setattr(editor, "load_recipe_output_metadata", lookup)
    with matrix.app.test_request_context("/"):
        session["user_id"] = "user-a"
        rows = [dict(recipe_url=URL, recipe_name="Test", items=[dict(name="Wheat", components=["Wheat"])])
                for _ in range(50)]
        assert len(shopping._review_people(rows)) == 1
        assert counts == [1, 1]
        matrix.path.write_text(json.dumps(dict(avoid=[rule("soy")])))
        assert not shopping._review_people(rows)
        assert counts == [2, 2]
    assert not matrix.calls


def test_older_enabled_account_can_preview_without_migrating(studio):
    import sqlite3

    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        path = knowledge._path()
        assert not path.exists()
        with sqlite3.connect(path) as db:
            db.executescript("""
                CREATE TABLE settings(id INTEGER PRIMARY KEY, enabled INTEGER, custom INTEGER);
                INSERT INTO settings VALUES(1, 1, 0);
                CREATE TABLE requests(name TEXT PRIMARY KEY, job TEXT, started INTEGER, error TEXT, automatic INTEGER);
                CREATE TABLE automatic_usage(started INTEGER);
                CREATE TABLE assessments(name TEXT PRIMARY KEY, body TEXT, model TEXT, version INTEGER, checked INTEGER);
                CREATE TABLE decisions(name TEXT, target TEXT, action TEXT, evidence TEXT, changed INTEGER);
            """)
        db.close()
    before = path.read_bytes()
    assert estimate(studio, ["salsa"], "bulk")["provider_requests"] == 1
    assert estimate(studio, ["salsa"])["provider_requests"] == 1
    assert before == path.read_bytes() and not studio.calls
