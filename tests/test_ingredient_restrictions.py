"""End-to-end checks for ingredient evidence, saved choices and live recipe drafts."""
import json
from pathlib import Path

import pytest
from flask import session

from PushShoppingList.services import recipe_food_review as review, recipe_edit_service as edit
from PushShoppingList.services import recipe_discovery as discovery, recipe_master_data_service as master
from PushShoppingList.services.food_rules_service import shopping_item_food_rule_status
from PushShoppingList.services.product_food_checks import evaluate_product
from test_ingredient_inline_editor import editor_app, save_payload
from test_recipe_master_data_routes import sign_in
from test_ingredient_image_lightbox import run_browser
from test_mobile_recipes import recipe_client
from test_recipe_food_review import reviewed, URL
from test_rules_editor import data_dir, rules_app


RULE = {"label": "No Gluten", "terms": ["gluten"]}
RULES = {"avoid": [RULE]}


@pytest.mark.parametrize("name", ["Wheat", "WHEAT", "  wheat   flour ", "All‑purpose wheat flour",
                                   "Barley", "Rye", "Semolina", "durum", "Soy sauce containing wheat"])
def test_gluten_inheritance(name):
    row = review.inspect_item({"ingredient": name}, RULES)
    assert row["status"] == "conflict" and row["state"] == "confirmed_conflict"
    assert row["issues"][0]["chain"][-1] == "Contains Gluten"
    assert shopping_item_food_rule_status(name, RULES)["blocked_by"] == ["No Gluten"]


@pytest.mark.parametrize("name", ["Rice", "Corn", "Buckwheat", "buckwheat flour", "corn flour",
                                   "Gluten-free bread", "Certified gluten‑free oats", "gluten free flour"])
def test_no_false_gluten_match(name):
    row = review.inspect_item({"ingredient": name}, RULES)
    assert row["status"] == "clear" and row["state"] == "no_identified_conflict"


@pytest.mark.parametrize("name,state", [("Conventional oats", "cross_contact"), ("Oat flour", "cross_contact"),
                                        ("Soy sauce", "potential_conflict"), ("Wheat starch", "unknown"),
                                        ("May contain wheat", "potential_conflict"), ("Mystery blend", "unknown")])
def test_review_is_not_confirmed_or_verified(name, state):
    row = review.inspect_item({"ingredient": name}, RULES)
    assert row["status"] == "review" and row["state"] == state
    assert shopping_item_food_rule_status(name, RULES)["review"] == ["No Gluten"]


def test_product_exceptions_and_rule_types():
    product = {"ingredients": ["Wheat starch"], "verified_attributes": {"gluten_free": True}}
    check = evaluate_product(product, RULES)["checks"][0]
    assert check["outcome"] == "no_match" and check["state"] == "verified_compatible"
    assert evaluate_product({**product, "ingredients": ["Wheat flour"]}, RULES)["blocked_by"]
    assert evaluate_product(product, {"avoid": [dict(label="No wheat", terms=["wheat"])]})["blocked_by"]
    item = {"ingredient": "Wheat"}
    assert review.inspect_item(item, {"review": [RULE]})["status"] == "review"
    assert review.inspect_item(item, {"prefer": [RULE]})["status"] == "clear"
    assert review.inspect_item(item, {"require": [dict(label="GF", terms=["gluten-free"])]})["status"] == "review"
    assert review.inspect_item({"ingredient": "whey"}, {"avoid": [dict(label="No milk", terms=["milk"])]})["status"] == "conflict"


def test_subingredients_and_repeated_paths():
    item = dict(ingredient="Meatballs", sub_ingredients=[
        dict(ingredient="Breadcrumbs", ingredients=["Wheat Flour", "Wheat"]), "Barley"])
    row = review.inspect_item(item, RULES)
    assert row["status"] == "conflict"
    chain = " → ".join(row["issues"][0]["chain"])
    assert "Meatballs → Contains → Breadcrumbs → Contains → Wheat Flour → Derived from Wheat → Contains Gluten" == chain
    result = review.summary({"ingredients": [item]}, {"avoid": [RULE, dict(label="Avoid wheat", terms=["wheat"])]})
    assert result["count"] == result["conflicts"] == 1
    assert discovery.RecipeMatches([], RULES, {}).assess([item])["conflicts"] == ["No Gluten"]


def test_scoped_corrections_aliases_processing_and_cycles(editor_app):
    names = ["Wheat", "Crumb mix", "Brand A bites", "Brand B bites", "Extract", "Sample", "One", "Two"]
    master.sync_recipe_master_records("https://example.com/food", user_id="user-a",
        recipe_data={"ingredients": [{"ingredient": name} for name in names]})
    client = editor_app.test_client()
    sign_in(client, "user-a")

    def record(name):
        return master.master_record_for_name("ingredients", "user-a", name)

    def save(name, kind=None, target=None, **kwargs):
        row = record(name)
        path = f"/admin/master-data/ingredients/{row['id']}"
        edge = dict(kind=kind, target=target, evidence="Package label", verified=True, **kwargs)
        data = {"food_relationships": [edge]} if kind else {"aliases": ["Blé tendre"]}
        response = client.post(path, json=save_payload(row, **data))
        assert response.status_code == 200, response.data
        return response.json["result"]

    def assess(name, **kw):
        with editor_app.test_request_context("/"):
            session["user_id"] = "user-a"
            return review.inspect_item(dict(ingredient=name, **kw), RULES)

    save("Wheat")
    assert assess(" BLÉ   tendre ")["status"] == "conflict"
    assert assess("Grain", ingredient_id=record("Wheat")["id"])["status"] == "conflict"
    save("Crumb mix", "contains", "Blé tendre")
    save("Brand A bites", "contains", "Crumb mix")
    assert assess("Brand A bites")["status"] == "conflict"
    save("Brand B bites", "verified_free_from", "gluten")
    assert assess("Brand B bites")["state"] == "verified_compatible"
    assert assess("Brand A bites")["status"] == "conflict"
    save("Extract", "derived_from", "Wheat")
    assert assess("Extract")["status"] == "review"
    save("Extract", "derived_from", "Wheat", retains=True)
    assert assess("Extract")["status"] == "conflict"
    result = save("Sample", "contains", "Wheat", source="ai")
    assert not result["food_relationships"][0]["verified"]
    assert assess("Sample")["status"] == "review"
    save("One", "contains", "Two")
    save("Two", "contains", "One")
    assert assess("One")["state"] == "unknown"
    with editor_app.test_request_context("/"):
        session["user_id"] = "user-b"
        assert review.inspect_item({"ingredient": "Blé tendre"}, RULES)["status"] == "clear"


def liquid(default="broth"):
    return dict(ingredient="Cooking liquid", recipe_ingredient_id="liquid",
                requirement_label="Cooking liquid", default_option_id=default, substitutions=[
                    dict(ingredient=name, quantity=qty, unit="cup", alternative_id=key,
                         alternative_label=label, option_type="original" if key == "broth" else "recipe_choice")
                    for key, label, name, qty in [
                        ("broth", "Fish broth", "Fish broth", "2"), ("broth", "Fish broth", "Wheat", "1"),
                        ("water", "Water", "Water", "2")]])


@pytest.fixture
def wheat_recipe(rules_app, reviewed, tmp_path):
    path = data_dir(tmp_path) / "food_rules.json"
    path.write_text(json.dumps(RULES))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipe = edit.load_recipe_output(URL)
        recipe["ingredients"] = [liquid()]
        edit.save_recipe_output(URL, recipe)
    return reviewed


def test_wheat_browser(rules_app, wheat_recipe):
    master.sync_recipe_master_records("https://example.com/catalog-source", user_id="user-a",
                                      recipe_data={"ingredients": [{"ingredient": "Fish broth"}]})
    cookie = wheat_recipe.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "recipe_food_review.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value, "scenario": "wheat",
    })
    assert result["errors"] == result["warnings"] == []
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert edit.load_recipe_output(URL)["ingredients"] == [liquid()]


def test_composition_saved_and_reviewed_by_full_editor(wheat_recipe):
    item = dict(ingredient="Bouillon", sub_ingredients=["Semolina"])
    saved = edit.sanitize_ingredients([item])[0]
    assert saved["sub_ingredients"] == ["Semolina"]
    response = wheat_recipe.post("/api/food_rules/ingredients", json={"items": [saved, {"ingredient": "Rice"}]})
    assert [r["status"] for r in response.json["rows"]] == ["conflict", "clear"]
    assert not edit.sanitize_ingredients([{"ingredient": "Rice"}], [saved])[0].get("sub_ingredients")


def test_nested_bundle_inside_an_option():
    group = liquid()
    for default in ("water", "broth"):
        component = {**liquid(default), "ingredient": "Stock choice", "alternative_id": "broth", "option_type": "original"}
        group["substitutions"][1] = component
        counts = review.summary({"ingredients": [group]}, RULES, include_alternatives=True)
        assert counts["count"] == 1
        assert counts["conflicts"] == (default == "broth")
        assert counts["alternative_conflicts"] == (default == "water")


def test_selected_default_and_unselected_components(wheat_recipe):
    for default, selected in [("broth", None), ("broth", "water"), ("water", "broth"), ("water", None)]:
        recipe = {"ingredients": [liquid(default)]}
        selections = {"liquid": selected} if selected else {}
        data = wheat_recipe.post("/api/recipe_preview", json=dict(url=URL, recipe=recipe,
            ingredient_option_selections=selections, include_food_review=True)).json
        assert data["recipe"]["ingredient_groups"][0]["selected_option_id"] == (selected or default)
        rows = data["food_review"]["groups"][0]
        assert rows["broth"][1]["location"] == "Cooking liquid → Fish broth → Wheat"
        assert rows["broth"][1]["status"] == "conflict" and rows["water"][0]["status"] == "clear"
        summary = review.summary(dict(recipe, ingredient_option_selections=selections), RULES, include_alternatives=True)
        assert summary["count"] == 1
        assert summary["conflicts"] == int((selected or default) == "broth")
        assert summary["alternative_conflicts"] == int((selected or default) == "water")


def test_nested_choices_and_discovery():
    for default in ("water", "broth"):
        dish = dict(ingredient="Stock", sub_ingredients=[liquid(default)])
        result = review.summary({"ingredients": [dish]}, RULES, include_alternatives=True)
        assert result["count"] == 1
        assert result["conflicts"] == (default == "broth")
        assert result["alternative_conflicts"] == (default == "water")
        matcher = discovery.RecipeMatches([], RULES, {})
        for item in (liquid(default), dish):
            assert bool(matcher.assess([item])["conflicts"]) == (default == "broth")


def test_projected_groups_respect_selections_and_ignore_heading_text(wheat_recipe):
    from PushShoppingList.services.ingredient_option_service import ingredient_requirement
    group = ingredient_requirement(liquid())
    group.update(selected_option_id="water", requirement_label="Wheat stock or water")
    assert not evaluate_product({"ingredients": [group]}, RULES)["blocked_by"]
    assert review.summary({"ingredient_groups": [group]}, RULES, include_alternatives=True)["alternative_conflicts"] == 1
    group.update(selected_option_id="broth")
    assert evaluate_product({"ingredients": [group]}, RULES)["blocked_by"] == ["No Gluten"]
    bad = {"ingredient": "Mix", "ingredient_groups": [{"options": ["invalid"]}]}
    assert wheat_recipe.post("/api/food_rules/ingredients", json={"items": [bad]}).status_code == 400


def test_ai_compound_keeps_nested_names_and_discards_assurances():
    idea = discovery.clean_idea({"title": "Stew", "ingredients": [
        {"ingredient": "Stock", "components": [{"ingredient": "Cube", "ingredient_id": 12,
         "verified_attributes": {"gluten_free": True}, "ingredients": ["Wheat Flour"]}]}]})
    assert "verified_attributes" not in str(idea) and "ingredient_id" not in str(idea)
    assert discovery.RecipeMatches([], RULES, {}).assess(idea["ingredients"])["conflicts"] == ["No Gluten"]
    assert review.summary(idea, RULES)["conflicts"] == 1


def test_substitution_checks_both_authored_and_pantry_composition():
    product = dict(ingredient_name="Stock", quantity="2", unit="cup")
    option = dict(ingredient="Stock", quantity="1", unit="cup")

    def swaps(products, swap):
        matcher = discovery.RecipeMatches(products, RULES, {"substitutions": True})
        return matcher.assess([dict(ingredient="Broth", substitutions=[swap])])["swaps"]

    assert swaps([product], option) == [{"instead_of": "Broth", "use": "Stock"}]
    assert not swaps([product], dict(option, sub_ingredients=["Wheat"]))
    assert not swaps([dict(product, ingredients=["Wheat"]), product], option)
    assert not swaps([dict(product, product_name="Wheat stock")], option)


def test_ai_replacement_is_screened_before_suggestion(wheat_recipe, rules_app, monkeypatch):
    monkeypatch.setattr(review, "ai_names", lambda name: [
        {"ingredient": "Stock", "sub_ingredients": ["Wheat"]}, {"ingredient": "Water"}])
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        result = review.suggestions({"ingredient": "Wheat"}, ai=True)
        assert [option["name"] for option in result["alternatives"]] == ["Water"]


def test_unsaved_rules_paused_and_profiles(wheat_recipe, tmp_path):
    from test_personal_profiles import change
    from PushShoppingList.services.food_profiles_service import unpack_document
    path = data_dir(tmp_path) / "food_rules.json"
    rules, meta = unpack_document(RULES)
    row = meta["rows"]["avoid"][0]
    row["independent"] = False
    meta["profiles"] = [dict(id="1"*32, name="Gluten", kind="Allergy", enabled=True, rule_ids=[row["id"]])]

    def set_active(active):
        row["paused"] = not active
        path.write_text(json.dumps(dict(rules, _dietary=meta)))

    def check(name):
        result = wheat_recipe.post("/api/recipe_preview", json={"url": URL, "include_food_review": True,
            "recipe": {"ingredients": [{"ingredient": name}]}}).json["food_review"]
        return next(iter(result["groups"][0].values()))[0]["status"]

    set_active(True)
    assert [check(n) for n in ("Water", "Wheat", "Water")] == ["clear", "conflict", "clear"]
    set_active(False)
    assert check("Wheat") == "clear"
    set_active(True)
    assert check("Wheat") == "conflict"
    other = change(wheat_recipe, "create", name="Alex")["people"][-1]["id"]
    change(wheat_recipe, "select", people=[other])
    assert check("Wheat") == "clear"
    change(wheat_recipe, "select", people=["me"])
    assert check("Wheat") == "conflict"


def test_ai_drafts_deterministically_checked(rules_app, wheat_recipe, monkeypatch):
    idea = discovery.clean_idea({"title": "Loaf", "ingredients": [{"ingredient": "Semolina", "quantity": "1"}]})
    monkeypatch.setattr(discovery, "saved_titles", lambda: {})
    monkeypatch.setattr(discovery, "available_pantry", lambda: [])
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        job = {"input_payload": {"action": "search", "options": discovery.search_options({})},
               "result_payload": {"ideas": [idea]}}
        card = discovery.project(job)["ideas"][0]
        assert card["conflicts"] == ["No Gluten"]
        assert review.summary(idea, RULES)["conflicts"] == 1


def test_pantry_and_planned_meal_shopping_preserve_composition(monkeypatch):
    from PushShoppingList.services import meal_plan_shopping_service as plans
    item = dict(ingredient_name="Sauce packet", product_name="Seasoning", ingredients=["Wheat"])
    assert shopping_item_food_rule_status(item, RULES)["blocked_by"] == ["No Gluten"]
    monkeypatch.setattr(plans.food, "load_food_rules", lambda **kw: RULES)
    source = dict(id="meal", recipe_name="Dinner", recipe_url=URL, servings=1,
                  items=[dict(id="packet", name="Seasoning", quantity="1", components=[
                      {"ingredient": "Seasoning", "sub_ingredients": ["Semolina"]}])])
    plan = plans._list_detail(dict(id="list", name="Shop", contributions=[source]))
    assert "No Gluten" in plan["items"][0]["rule_warning"]
    assert "components" not in plan["items"][0]
    source["items"][0]["components"] = [{"ingredient": "Seasoning", "sub_ingredients": ["Rice"]}]
    plan = plans._list_detail(dict(id="list", name="Shop", contributions=[source]))
    assert "rule_warning" not in plan["items"][0]
