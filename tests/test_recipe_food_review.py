import json
from pathlib import Path

import pytest
from flask import session

from PushShoppingList.services import recipe_edit_service as edit, recipe_food_review as review
from test_ingredient_image_lightbox import run_browser
from test_mobile_recipes import recipe_client
from test_rules_editor import data_dir, rules_app

URL = "https://example.com/dish0"


@pytest.fixture
def reviewed(rules_app, recipe_client, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    # The general save fixture uses a single flat output directory. Use actual
    # account-scoped paths under its temporary user-data root for this check.
    from PushShoppingList.services import recipe_extract_service, storage_service
    output = storage_service.scoped_extractor_data_path("output")
    monkeypatch.setattr(edit, "OUTPUT_FOLDER", output)
    monkeypatch.setattr(recipe_extract_service, "OUTPUT_FOLDER", output)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        output.mkdir(parents=True, exist_ok=True)
        edit.save_recipe_output(URL, {
            "source_url": URL, "recipe_title": "Chilcano",
            "ingredients": [
                {"ingredient": "cilantro", "quantity": "1", "unit": "cup", "preparation": "chopped"},
                {"ingredient": "fish broth OR water", "original_text": "2 cups fish broth OR water",
                 "quantity": "2", "unit": "cup"},
                {"ingredient": "citric acid", "original_text": "1 tsp citric acid", "quantity": "1", "unit": "tsp"},
            ],
            "instructions": ["Combine the ingredients and simmer."],
        })
    return recipe_client


def test_shopping_attributes_do_not_demote_uncertain_dietary_findings():
    def assess(*terms, category="require"):
        return review.inspect_item({"ingredient": "ginger"}, {
            category: [{"label": "My custom rule", "terms": list(terms)}]})
    for attribute in ["organic", "locally sourced", "Fair Trade", "certified organic"]:
        row = assess(attribute)
        assert row["status"] == "clear" and row["checks"][0]["shopping"]
    for terms in [("gluten-free",), ("sodium < 200 mg per serving",), ("organic", "peanut-free")]:
        assert assess(*terms)["status"] == "review"
    assert assess("ginger", category="avoid")["status"] == "conflict"
    assert assess("ginger", category="review")["status"] == "review"
    from PushShoppingList.services.product_food_checks import evaluate_product
    rules = {"require": [{"label": "Grower certification", "terms": ["organic"]}]}
    assert not evaluate_product({"ingredients": ["ginger"]}, rules)["ok"]
    assert evaluate_product({"ingredients": ["ginger"], "certifications": ["Organic"]}, rules)["ok"]


def test_food_review_counts_ingredients_not_rule_matches():
    rules = {"avoid": [{"label": "No milk", "terms": ["milk"]}],
             "review": [{"label": "Check brand", "terms": ["milk"]}]}
    result = review.summary({"ingredients": ["milk OR water", "milk", "milk"]}, rules)
    assert result["count"] == result["conflicts"] == 3
    assert all(reason in result["marker"] for reason in ("No milk", "Check brand", "Pick one option"))


def test_review_checks_scoped_draft_and_rejects_conflicting_suggestions(reviewed, monkeypatch):
    result = reviewed.post("/api/recipe_preview", json={"url": URL, "include_food_review": True}).get_json()
    groups = result["food_review"]["groups"]
    assert [next(iter(g.values()))[0]["status"] for g in groups] == ["clear", "review", "conflict"]
    assert "food_review" not in result["recipe"]
    html = reviewed.get("/sections/current-recipes").get_data(as_text=True)
    cards = json.loads(html.split("data-library-index>", 1)[1].split("</script>", 1)[0])
    assert cards[0]["review"] == 2 and cards[0]["conflicts"] == 1
    url = "/api/recipe_preview/food-review"
    payload = {"url": URL, "item": {"ingredient": "citric acid"}}
    monkeypatch.setattr(review, "ai_names", lambda name: ["citric acid", "sodium nitrate", "lemon juice", "Lemon Juice"])
    assert not reviewed.post(url, json=payload).json["alternatives"]
    result = reviewed.post(url, json={**payload, "ai": True}).json
    assert [a["name"] for a in result["alternatives"]] == ["lemon juice"]
    assert result["alternatives"][0]["verify"] == ["Certified organic"]
    other = reviewed.application.test_client()
    with other.session_transaction() as s:
        s["user_id"] = "user-b"
    assert other.post(url, json=payload).status_code == 404


def test_quick_food_review_browser(rules_app, reviewed, monkeypatch):
    monkeypatch.setattr(review, "ai_names", lambda name: ["lemon juice", "sodium nitrate"])
    cookie = reviewed.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "recipe_food_review.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = edit.load_recipe_output(URL)
        assert [item["ingredient"] for item in saved["ingredients"]] == ["cilantro", "water", "lemon juice"]
        assert not review.summary(saved, review.profile_context()[1])["needs_review"]


def test_switching_profiles_rechecks_the_same_draft(reviewed):
    from test_personal_profiles import change
    member = change(reviewed, "create", name="Avery")["people"][-1]["id"]
    change(reviewed, "select", people=[member])
    payload = {"url": URL, "include_food_review": True}

    def last_row():
        response = reviewed.post("/api/recipe_preview", json=payload).json["food_review"]
        return next(iter(response["groups"][-1].values()))[0]

    assert last_row()["status"] == "clear"
    change(reviewed, "select", people=[member, "me"])
    assert last_row()["status"] == "conflict"
    assert last_row()["issues"][0]["profiles"] == "My Profile"


def test_review_ai_is_opt_in_and_receives_no_private_context(reviewed, monkeypatch):
    from types import SimpleNamespace
    from PushShoppingList.services import food_review_alternative_service as provider, recipe_discovery
    calls = []

    def completion(client, payload, **kwargs):
        calls.append(payload["messages"][-1]["content"])
        answer = {"alternatives": [{"ingredient": "citric acid"}, {"ingredient": "chives"}]}
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(answer)))])

    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    monkeypatch.setattr(provider, "throttled_chat_completion", completion)
    monkeypatch.setattr(provider, "get_openai_client", lambda: None)
    monkeypatch.setattr(provider, "record_openai_usage", lambda *a, **kw: None)
    monkeypatch.setattr(recipe_discovery, "check_allowance", lambda: None)
    payload = {"url": URL, "item": {"ingredient": "parsley", "notes": "Private information"}}
    path = "/api/recipe_preview/food-review"
    assert not reviewed.post(path, json=payload).json["alternatives"]
    assert not calls
    payload["ai"] = True
    response = reviewed.post(path, json=payload).json
    assert len(calls) == 1 and "parsley" in calls[0]
    for private in ("My Profile", "Private information", "Certified organic", "No citric acid", URL):
        assert private not in calls[0]
    assert "citric acid" not in [option["name"] for option in response["alternatives"]]
    monkeypatch.delenv("OPENAI_API_KEY")
    fallback = reviewed.post(path, json=payload).json
    assert fallback["message"] and len(calls) == 1


@pytest.mark.parametrize("scenario", ["keep", "split", "legacy", "last-flag"])
def test_choice_decision_browser(rules_app, reviewed, monkeypatch, scenario, tmp_path):
    from PushShoppingList.services.ingredient_option_service import ingredient_requirements
    # These scenarios exercise clearing the last flag. The general browser
    # scenario below separately covers the fixture's organic label requirement.
    path = data_dir(tmp_path) / "food_rules.json"
    rules = json.loads(path.read_text())
    path.write_text(json.dumps({**rules, "require": []}))
    monkeypatch.setattr(review, "ai_names", lambda name: ["lemon juice", "citric acid"])
    if scenario == "last-flag":
        with rules_app.test_request_context("/"):
            session["user_id"] = "user-a"
            recipe = edit.load_recipe_output(URL)
            recipe["ingredients"].pop()  # Leave the choice as the only review issue.
            edit.save_recipe_output(URL, recipe)
    if scenario == "legacy":
        with rules_app.test_request_context("/"):
            session["user_id"] = "user-a"
            recipe = edit.load_recipe_output(URL)
            recipe["ingredients"][1] = {
                "ingredient": "Cooking liquid", "source_text": "Cooking liquid",
                "requirement_label": "Cooking liquid", "original_text": "2 cups fish broth OR water",
                "recipe_ingredient_id": "liquid", "default_option_id": "water",
                "substitutions": [
                    dict(ingredient="fish broth", alternative_id="broth", option_type="original", quantity="2", unit="cup"),
                    dict(ingredient="water", alternative_id="water", option_type="recipe_choice", quantity="2", unit="cup"),
                ],
            }
            edit.save_recipe_output(URL, recipe)
    cookie = reviewed.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "recipe_food_review.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value, "scenario": scenario,
    })
    assert result["errors"] == []
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = edit.load_recipe_output(URL)
        item = saved["ingredients"][1]
        assert item["original_text"] == "2 cups fish broth OR water"
        assert review.summary(saved, review.profile_context()[1])["count"] == 1
        if scenario == "last-flag":
            assert item["ingredient"] == "fish broth OR water"  # Apply only changes the draft.
            return
        if scenario == "keep":
            assert item["ingredient"] == "fish broth OR water"
            assert item["food_review"]["status"] == "reviewed"
            return
        if scenario == "legacy":
            assert item["source_text"] == "Cooking liquid"
            assert item["requirement_label"] == "Soup base for 2"
            assert item["choice_label_mode"] == "custom"
            assert item["recipe_ingredient_id"] == "liquid"
            assert item["default_option_id"] == "water"
        else:
            assert item["source_text"] == item["original_text"]
            assert item["requirement_label"] == "2 cups fish broth or water"
            assert item["choice_label_mode"] == "auto"
        group = ingredient_requirements(saved)[1]
        assert len(group["options"]) == 2
        assert [o["items"][0]["ingredient"] for o in group["options"]] == ["fish broth", "water"]
        assert group["options"][1]["id"] == group["default_option_id"]
        assert "Certified organic" not in json.dumps(item)
    result = reviewed.post("/api/recipe_preview", json={"url": URL, "options": {"scale": 2}}).get_json()
    assert [r["ingredient"] for r in result["recipe"]["ingredients"]] == ["cilantro", "water", "citric acid"]
    assert float(result["recipe"]["ingredients"][1]["quantity"]) == 4


def test_reminders_split_retry_and_two_tabs_browser(rules_app, reviewed, tmp_path):
    path = data_dir(tmp_path) / "food_rules.json"
    path.write_text(json.dumps({
        "require": [{"label": "Must be organic", "terms": ["organic"]}],
        "avoid": [{"label": "No gluten", "terms": ["gluten"]}],
    }))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipe = edit.load_recipe_output(URL)
        recipe["ingredients"] = [
            {"ingredient": "fish fillets", "quantity": "2", "unit": "piece"},
            {"ingredient": "scallions", "quantity": "1/4", "unit": "cup"},
            {"ingredient": "ginger", "quantity": "1", "unit": "inch"},
            recipe["ingredients"][0], recipe["ingredients"][1],
        ]
        edit.save_recipe_output(URL, recipe)
    cookie = reviewed.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "recipe_food_review.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value, "scenario": "reminders",
    })
    assert result["errors"] == []


def test_quick_review_row_alignment_browser(rules_app, reviewed, tmp_path):
    (data_dir(tmp_path) / "food_rules.json").write_text(json.dumps({
        "avoid": [{"label": "No gluten", "terms": [
            "gluten", "stone ground whole wheat flour for country style bread with seeds and grains",
        ]}],
    }))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipe = edit.load_recipe_output(URL)
        recipe["ingredients"] = [
            {"ingredient": "fish fillets", "quantity": "2", "unit": "piece", "preparation": "such as cod or sea bass"},
            {"ingredient": "scallions", "quantity": "1/4", "unit": "cup", "preparation": "chopped"},
            {"ingredient": "ginger", "quantity": "1", "unit": "inch", "preparation": "peeled and minced"},
            recipe["ingredients"][0],
            {"ingredient": "fish broth + gluten or water", "recipe_ingredient_id": "liquid",
             "requirement_label": "2 cups fish broth + 1 cup gluten or 2 cups water + 1 cup olive oil",
             "choice_label_mode": "auto", "default_option_id": "water", "substitutions": [
                 dict(ingredient="fish broth", alternative_id="broth", option_type="recipe_choice",
                      alternative_label="Fish broth", quantity="2", unit="cup", optional=False),
                 dict(ingredient="gluten", alternative_id="broth", option_type="recipe_choice",
                      alternative_label="Fish broth", quantity="1", unit="cup", optional=False),
                 dict(ingredient="water", alternative_id="water", option_type="original",
                      alternative_label="Water", quantity="2", unit="cup", optional=False),
                 dict(ingredient="olive oil", alternative_id="water", option_type="original",
                      alternative_label="Water", quantity="1", unit="cup", optional=False),
             ]},
        ]
        edit.save_recipe_output(URL, recipe)
        before = edit.load_recipe_output(URL)
    cookie = reviewed.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "recipe_food_review.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value, "scenario": "alignment",
    })
    assert result["errors"] == []
    assert result["warnings"] == []
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert edit.load_recipe_output(URL) == before


def test_combined_review_uses_selected_contributors_browser(rules_app, reviewed, tmp_path):
    (data_dir(tmp_path) / "food_rules.json").write_text(json.dumps({
        "avoid": [{"label": "No gluten", "terms": ["gluten"]}],
        "review": [{"label": "Check paprika", "terms": ["paprika"]}],
    }))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipe = edit.load_recipe_output(URL)
        recipe["ingredients"] = []
        for key, names in [("first", ["water", "gluten", "paprika"]), ("second", ["water", "gluten"])]:
            recipe["ingredients"].append({
                "ingredient": " or ".join(names), "recipe_ingredient_id": key,
                "requirement_label": key, "default_option_id": "water",
                "substitutions": [
                    dict(ingredient=name, alternative_id=name, alternative_label=name,
                         option_type="original" if name == "water" else "recipe_choice",
                         quantity="1", unit="cup", optional=False) for name in names
                ],
            })
        edit.save_recipe_output(URL, recipe)
        before = edit.load_recipe_output(URL)

    cookie = reviewed.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "recipe_food_review.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value, "scenario": "totals",
    })
    assert result["errors"] == []
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert edit.load_recipe_output(URL) == before


def test_recipe_profile_recheck_and_alternatives_browser(rules_app, reviewed, monkeypatch, tmp_path):
    from test_personal_profiles import change

    # Two matching rules on a single ingredient must count only once.
    path = data_dir(tmp_path) / "food_rules.json"
    path.write_text(json.dumps({"avoid": [
        {"label": "No gluten", "terms": ["gluten"]},
        {"label": "Avoid wheat products", "terms": ["gluten", "wheat"]},
    ]}))
    change(reviewed, "create", name="Alex")
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipe = edit.load_recipe_output(URL)
        recipe["ingredients"] = [
            {"ingredient": "fish fillets", "quantity": "2", "unit": "piece"},
            {"ingredient": "scallions", "quantity": "1/4", "unit": "cup"},
            {"ingredient": "2 cups fish broth or water + gluten",
             "recipe_ingredient_id": "liquid", "requirement_label": "Cooking liquid",
             "default_option_id": "broth", "substitutions": [
                 dict(ingredient="fish broth", alternative_id="broth", option_type="original",
                      alternative_label="Fish broth", quantity="2", unit="cup"),
                 dict(ingredient="water", alternative_id="mix", option_type="recipe_choice",
                      alternative_label="Water + gluten", quantity="2", unit="cup"),
                 dict(ingredient="gluten", alternative_id="mix", option_type="recipe_choice",
                      alternative_label="Water + gluten", quantity="2", unit="cup"),
             ]},
        ]
        edit.save_recipe_output(URL, recipe)
        before = edit.load_recipe_output(URL)

    calls = []

    def suggest(name):
        calls.append(name)
        return ["wheat flour", "cornstarch"]

    monkeypatch.setattr(review, "ai_names", suggest)
    cookie = reviewed.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "recipe_food_review.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value, "scenario": "profiles",
    })
    assert result["errors"] == []
    assert result["warnings"] == []
    assert calls == ["gluten"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert edit.load_recipe_output(URL) == before


def test_authored_choices_retain_conflicts_and_independent_master_matches(reviewed, monkeypatch):
    monkeypatch.setattr(edit, "recipe_edit_ingredient_master_lookup", lambda options: {
        "by_normalized_name": {"water": {"id": 321, "name": "Water"}}})
    item = {"ingredient": "citric acid OR water", "ingredient_id": 999, "quantity": "2", "unit": "cup",
            "notes": "For the sauce", "preparation": "chilled"}
    response = reviewed.post("/api/recipe_preview/food-review", json={"url": URL, "item": item}).json
    first, second = response["row"]["choice"]["options"]
    assert first["assessment"]["status"] == "conflict" and "ingredient_id" not in first
    assert second["assessment"]["status"] == "clear" and second["ingredient_id"] == 321
    assert all(option["notes"] == "For the sauce" and option["preparation"] == "chilled"
               and option["quantity"] == "2" and option["unit"] == "cup" for option in (first, second))
    assert response["alternatives"] == []
    assert not edit.sanitize_ingredients([{"ingredient": "water"}], [item])[0]["ingredient_id"]
