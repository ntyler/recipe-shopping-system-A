"""Regression cases for dietary evidence, scoped corrections and report consistency."""
import json
import time
from pathlib import Path

import pytest
from flask import session

from PushShoppingList.services import (
    food_answers,
    food_profiles_service as profiles,
    food_rules_service as food,
    ingredient_assessments as knowledge,
    personal_profiles,
    product_food_checks as products,
    recipe_food_review as review,
    rule_analysis,
)
from test_ingredient_assessments import studio, enable, post, check, API
from test_ingredient_restrictions import wheat_recipe
from test_ingredient_image_lightbox import run_browser
from test_recipe_food_review import reviewed, URL
from test_mobile_recipes import recipe_client
from test_rules_editor import rules_app, data_dir


def rule(term):
    return {"label": term, "terms": [term]}


GLUTEN = {"avoid": [rule("gluten")]}


def test_nested_sources_are_prepared_once_without_sharing_decisions(monkeypatch):
    relationships = products.relationships
    original = relationships.prepare_source
    calls = []

    def prepare(value):
        calls.append(value)
        return original(value)

    monkeypatch.setattr(relationships, "prepare_source", prepare)
    first = {"ingredient": "sauce", "ingredients": ["wheat"]}
    second = {"ingredient": "sauce", "ingredients": ["milk"]}
    item = {"ingredient": "dish", "components": [first, second]}
    sources = {}
    for term in ("wheat", "milk"):
        hit = relationships.assess(item, term, products.term_matches, sources=sources)
        assert hit.state == "confirmed_conflict"
        assert term in " ".join(hit.chain).lower()
    assert calls.count("wheat") == calls.count("milk") == 1
    assert calls.count(first) == calls.count(second) == 1


@pytest.mark.parametrize(
    "text,term,state",
    [
        ("Serve separately from wheat", "gluten", "no_identified_conflict"),
        ("Serve with or without wheat crackers", "gluten", "potential_conflict"),
        ("Substitute rice flour for wheat flour", "gluten", "no_identified_conflict"),
        ("Substitute wheat flour for rice flour", "gluten", "potential_conflict"),
        ("Contains wheat", "gluten", "confirmed_conflict"),
        ("Ingredients: wheat", "gluten", "confirmed_conflict"),
        ("Contains wheat, optional cheese", "gluten", "confirmed_conflict"),
        ("Contains wheat, may contain milk", "gluten", "confirmed_conflict"),
        ("Contains wheat, manufactured in a facility that processes soy", "gluten", "confirmed_conflict"),
        ("Contains wheat, may contain milk", "milk", "potential_conflict"),
        ("May contain wheat", "gluten", "potential_conflict"),
        ("Manufactured in a facility that processes wheat", "gluten", "cross_contact"),
        ("Wheat-free", "gluten", "no_identified_conflict"),
        ("Gluten-free", "gluten", "no_identified_conflict"),
        ("No added sugar", "sugar", "no_identified_conflict"),
        ("Prepared without dairy", "milk", "no_identified_conflict"),
        ("Optional cheese topping", "milk", "potential_conflict"),
        ("May contain citric acid", "citric acid", "potential_conflict"),
        ("Serve separately from wheat. Contains wheat.", "gluten", "confirmed_conflict"),
    ],
)
@pytest.mark.parametrize("field", ["notes", "preparation"])
def test_prose_is_not_an_ingredient_list(text, term, state, field):
    row = review.inspect_item({"ingredient": "Rice", field: text}, {"avoid": [rule(term)]})
    assert row["state"] == state


def test_actual_components_prevail_and_notes_do_not_satisfy_requirements():
    assert (
        review.inspect_item(dict(ingredient="Rice", components=["Wheat"], notes="gluten free"), GLUTEN)[
            "status"
        ]
        == "conflict"
    )
    r = products.evaluate_product(
        {"ingredients": [dict(ingredient="Rice", notes="Serve with organic cheese")]},
        {"require": [rule("organic")], "prefer": [rule("cheese")]},
    )
    assert r["missing_required"] == ["organic"] and not r["preferred"]


@pytest.mark.parametrize(
    "text,expected",
    [
        ("may contain wheat", "potential_conflict"),
        ("manufactured in a facility that processes wheat", "cross_contact"),
        ("wheat", "confirmed_conflict"),
        ("wheat starch", "verified_compatible"),
    ],
)
def test_product_exceptions_retain_explicit_warnings(text, expected):
    result = products.evaluate_product({"ingredients": [text], "verified_attributes": ["gluten free"]}, GLUTEN)
    hit = result["checks"][0]
    assert hit["state"] == expected
    if expected in ("potential_conflict", "cross_contact"):
        assert result["needs_review"] and "verified" in str(hit["chain"]).lower()
    if expected == "confirmed_conflict":
        assert result["blocked_by"] and "verified" in str(hit["chain"]).lower()


def test_warning_takes_precedence_over_generic_estimates():
    for generic in ("oats", "teriyaki sauce"):
        result = products.evaluate_product(
            {"ingredients": [generic, "may contain wheat"], "verified_attributes": ["gluten free"]}, GLUTEN
        )
        assert result["needs_review"] and "wheat" in str(result["checks"][0]["chain"]).lower()


def test_review_presence_and_rule_contradictions_are_distinct():
    row = review.inspect_item({"ingredient": "Wheat"}, {"review": [rule("gluten")]})
    hit = row["issues"][0]
    assert row["status"] == "review" and hit["outcome"] == "review"
    assert hit["state"] == "review" and hit["presence"] == "confirmed"
    rules = {"require": [rule("soy")], "avoid": [rule("soy")]}
    result = review.inspect_item({"ingredient": "Rice"}, rules)
    assert result["state"] != "confirmed_conflict"
    assert result["configuration_conflicts"] and all(i["outcome"] != "blocked" for i in result["issues"])
    summary = review.summary({"ingredients": ["Rice", "Water"]}, rules)
    assert summary["conflicts"] == 0 and len(summary["configuration_conflicts"]) == 1


def test_combined_attribution_and_report(studio, monkeypatch):
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        monkeypatch.setattr(
            personal_profiles.family,
            "list_meal_plan_members",
            lambda **kw: [dict(id="b", name="Second", archived=False)],
        )
        house = personal_profiles.Household(GLUTEN)
        second = house.document("b")
        second["require"].append(rule("gluten"))
        second["_dietary"]["rows"]["require"].append(dict(id="r", independent=True, origin="manual"))
        for ids, expected in [(["me"], True), (["b"], False), (["me", "b"], True), (["*"], True)]:
            house.selection = ids
            assert (
                bool(products.evaluate_product({"ingredients": ["wheat"]}, house.effective())["blocked_by"])
                == expected
            )
        house.selection = ["me", "b"]
        def review_household(data, *, include_counts):
            assert include_counts is False
            return house

        monkeypatch.setattr(review, "Household", review_household)
        result = review.preview([dict(options=[dict(id="o", items=[dict(ingredient="wheat")])])])
        matrix = result["assessment"]["matrix"]
        assert matrix["total"] == 2
        assert "Second" in str(matrix["configuration_conflicts"]) and "My Profile" in str(
            matrix["configuration_conflicts"]
        )
        assert (
            next(c for c in matrix["rows"][0]["checks"] if c["category"] == "avoid")["profiles"] == "My Profile"
        )


def test_compound_decisions_and_answer_evidence_are_scoped(studio):
    enable(studio)
    check(studio, "Salsa")
    first = dict(ingredient="Salsa", upc="100001", components=["tomato"])
    others = [dict(first, upc="100002"), dict(first, components=["peppers"]), dict(first, brand="Another")]
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        info = knowledge.report([first, *others], GLUTEN)
        assert len({food_answers.identity(x) for x in [first, *others]}) == 4
        rows = [r for r in info["ingredients"] if r["name"] == "salsa"]
        assert len({r["decision_scope"] for r in rows}) == 3
        scope = rows[0]["decision_scope"]
    post(
        studio,
        "decide",
        name="salsa",
        target="soy sauce",
        decision="confirm",
        evidence="Label",
        decision_scope=scope,
    )
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"

        def confirmed(item):
            return any(edge["verified"] for edge in knowledge.evidence(item, "soy sauce")[0])

        assert confirmed(first)
        assert not any(confirmed(item) for item in others + ["Salsa"])
        assert not confirmed(dict(first, formulation_version="v2"))
    assert not any("100001" in str(call) for call in studio.calls)


def test_saved_editor_and_preview_keep_the_same_product_scope(studio):
    from PushShoppingList.services import recipe_edit_service as editor

    item = dict(ingredient="Salsa", brand="Example", upc="100001", components=["tomato"], formulation_version="v2")
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = editor.sanitize_ingredients([item])[0]
        loaded = editor.normalize_edit_ingredients([saved], recipe_url=URL)[0]
        for row in (saved, loaded):
            assert all(row.get(k) == value for k, value in item.items())
        editor.save_recipe_output(URL, dict(source_url=URL, recipe_title="Salsa", ingredients=[saved]))
        scope = knowledge.decision_scope(loaded)
        changed = editor.sanitize_ingredients([{"ingredient": "Rice"}], [saved])[0]
        assert not knowledge.decision_scope(changed)
    preview = studio.client.post("/api/recipe_preview", json=dict(url=URL, include_food_review=True)).json
    rows = preview["food_review"]["assessment"]["ingredients"]
    assert any(row["decision_scope"] == scope for row in rows)


def test_legacy_decision_does_not_identify_a_product(studio):
    enable(studio)
    check(studio, "Salsa")
    post(studio, "decide", name="salsa", target="soy sauce", decision="confirm", evidence="Label")
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert knowledge.evidence("Salsa", "soy sauce")[0][0]["verified"]
        assert not knowledge.evidence(dict(ingredient="Salsa", barcode="888888"), "soy sauce")[0][0]["verified"]
        rules = dict(avoid=[rule("soy sauce")])
        for product in [
            dict(product_name="Salsa", upc="888888"),
            dict(ingredients=["Salsa"], sku="abc"),
            dict(name="Salsa", ingredients=["tomato", "onion"]),
        ]:
            assert not products.evaluate_product(product, rules)["blocked_by"]


def test_draft_context_shared_without_saving(studio, tmp_path):
    (data_dir(tmp_path) / "food_rules.json").write_text(json.dumps(GLUTEN))
    item = dict(ingredient="Rice")
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        with knowledge.write() as db:
            db.execute(
                "INSERT INTO rule_analysis VALUES (?,?,?,?,?,?,?)",
                (
                    "rice",
                    "fried, thai",
                    rule_analysis.key("avoid", rule("gluten")),
                    json.dumps(dict(finding="potential_conflict", reason="Batter", verify="Check preparation")),
                    knowledge.model_value_for_env(knowledge.MODEL)[0],
                    rule_analysis.VERSION,
                    int(time.time()),
                ),
            )
    client = studio.client
    context = dict(cuisine_tags=["Thai"], cooking_method="Fried")
    full = client.post("/api/food_rules/ingredients", json=dict(items=[item], url=URL, culinary=context)).json
    quick = client.post(
        "/api/recipe_preview/food-review", json=dict(components=[item], url=URL, culinary=context)
    ).json
    for report in (full, quick):
        assert report["assessment"]["context"] == "fried, thai"
        assert report["rows"][0]["state"] == "potential_conflict"
    assert (
        client.post("/api/food_rules/ingredients", json=dict(items=[item], url=URL)).json["assessment"][
            "context"
        ]
        != "fried, thai"
    )
    assert not studio.calls


@pytest.mark.parametrize(
    "raw",
    ["{", "null", "[]", '{"avoid":"bad"}', '{"avoid":[{}]}', '{"_dietary":{}}', '{"_household":{"version":1}}'],
)
def test_damaged_configuration_stops_reads_and_inference(studio, tmp_path, raw):
    enable(studio)
    path = data_dir(tmp_path) / "food_rules.json"
    path.write_text(raw)
    for method, url, data in [
        ("GET", "/api/food_rules", None),
        ("POST", "/api/food_rules/ingredients", dict(items=[])),
        ("POST", API, dict(action="analyze", confirm_usage=True, names=["Salsa"])),
    ]:
        response = studio.client.open(url, method=method, json=data)
        assert response.status_code == 503 and "unavailable" in response.json["error"].lower()
    assert path.read_text() == raw and not studio.calls


def test_missing_previously_initialized_document_and_empty_rules(tmp_path, monkeypatch):
    path = tmp_path / "food_rules.json"
    monkeypatch.setattr(food, "FOOD_RULES_FILE", path)
    assert food.load_food_rules() == food.DEFAULT_FOOD_RULES
    path.write_text('{"avoid":[],"require":[]}')
    assert not any(food.load_food_rules().values())
    path.with_name("food_rules.before-personal-profiles.json").write_text("{}")
    path.unlink()
    for load in (food.load_food_rules, profiles.read_document):
        with pytest.raises(profiles.ProfileError, match="unavailable"):
            load()


def test_first_save_failure_does_not_mark_workspace_initialized(tmp_path, monkeypatch):
    from contextlib import nullcontext

    path = tmp_path / "food_rules.json"
    monkeypatch.setattr(food, "FOOD_RULES_FILE", path)
    monkeypatch.setattr(profiles, "workspace_write_lock", lambda *a, **kw: nullcontext())

    def unavailable(*args):
        raise OSError("Disk full")

    with monkeypatch.context() as patch:
        patch.setattr(profiles, "atomic_write_json", unavailable)
        with pytest.raises(OSError):
            profiles.save_settings(GLUTEN)
    assert food.load_food_rules() == food.DEFAULT_FOOD_RULES
    profiles.save_settings(GLUTEN)
    path.unlink()
    with pytest.raises(profiles.RulesUnavailable):
        food.load_food_rules()


def test_missing_household_selection_does_not_switch_to_owner(studio, tmp_path):
    path = data_dir(tmp_path) / "food_rules.json"
    household = dict(version=1, selection=["missing"], members={}, details={}, shares={}, lists={})
    path.write_text(json.dumps(dict(**GLUTEN, _household=household)))
    response = studio.client.get("/api/food_rules")
    assert response.status_code == 503


def test_corruption_stops_decisions_but_allows_revoking_consent(studio, tmp_path):
    enable(studio)
    check(studio, "Salsa")
    path = data_dir(tmp_path) / "food_rules.json"
    original = path.read_text()
    path.write_text("{")
    response = studio.client.post(
        API, json=dict(action="decide", name="salsa", target="soy sauce", decision="confirm", evidence="Label")
    )
    assert response.status_code == 503
    assert studio.client.post(API, json=dict(action="settings", enabled=False)).status_code == 200
    path.write_text(original)
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert not knowledge.snapshot()["enabled"]
        assert not knowledge.decisions_for("Salsa", knowledge.snapshot())


def test_all_17_rules_are_accounted_for(studio, tmp_path):
    rules = dict(
        avoid=[*food.DEFAULT_FOOD_RULES["avoid"], rule("gluten"), rule("soy")], prefer=[rule("organic")]
    )
    (data_dir(tmp_path) / "food_rules.json").write_text(json.dumps(rules))
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        result = review.preview([dict(options=[dict(id="o", items=[dict(ingredient="Bouillon cubes")])])])
        matrix = result["assessment"]["matrix"]
        assert matrix["rules"] == matrix["total"] == 17
        assert len(result["groups"][0]["o"][0]["concerns"]) == 16


def test_review_integrity_browser(studio, tmp_path):
    from PushShoppingList.services import recipe_edit_service as editor

    rules = dict(avoid=[rule("soy")], require=[rule("soy")], review=[rule("gluten")])
    (data_dir(tmp_path) / "food_rules.json").write_text(json.dumps(rules))
    with studio.app.test_request_context("/"):
        session["user_id"] = "user-a"
        editor.save_recipe_output(
            URL,
            dict(
                source_url=URL,
                recipe_title="Wheat pilaf",
                ingredients=[dict(ingredient="Wheat", quantity="1", unit="cup")],
                instructions=["Combine."],
            ),
        )
    cookie = studio.client.get_cookie(studio.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "recipe_food_review.cjs"
    result = run_browser(
        studio.app,
        f"require({json.dumps(str(script.resolve()))})",
        {"name": cookie.key, "value": cookie.value, "scenario": "review-integrity"},
    )
    assert not result["errors"] and not result["warnings"] and not studio.calls
