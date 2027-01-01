"""Regression coverage for saved recipes drifting away from their shopping lines."""
from copy import deepcopy

import pytest
from flask import Flask

from PushShoppingList.services import (
    meal_plan_shopping_service as plans, recipe_edit_service as editor,
    recipe_ingredient_service as ingredients, shopping_list_service as shopping,
    shopping_workspace as workspace, item_state_service, product_selection_service as products,
)

URL = "https://example.com/dinner"


@pytest.fixture
def cart(tmp_path, monkeypatch):
    monkeypatch.setattr(ingredients, "RECIPE_INGREDIENTS_FILE", tmp_path / "index.json")
    monkeypatch.setattr(ingredients, "current_public_user", lambda: None)
    monkeypatch.setattr(shopping, "SHOPPING_LIST_FILE", tmp_path / "shopping.txt")
    monkeypatch.setattr(shopping, "SHOPPING_LIST_SELECTIONS_FILE", tmp_path / "choices.json")
    monkeypatch.setattr(plans, "SHOPPING_PLAN_FILE", tmp_path / "plans.json")
    monkeypatch.setattr(item_state_service, "load_item_state", lambda: {})
    monkeypatch.setattr(plans, "load_item_state", lambda: {})
    monkeypatch.setattr(products, "load_item_state", lambda: {})
    with Flask(__name__).test_request_context("/"):
        monkeypatch.setattr(ingredients, "sync_recipe_master_records", lambda *args, **kwargs: None)
        monkeypatch.setattr(editor.recipe_ingredient_requirement_service,
                            "recipe_data_with_sql_requirements", lambda url, data: data)
        plans._save(dict(lists=[dict(id="current", name="Cart", checked={}, contributions=[])]))
        shopping.save_items(["garlic cloves", "onion", "salt", "soap"])
        ingredients.save_recipe_ingredients({
            URL: dict(url=URL, shopping_active=True, quantity=2, ingredients=["garlic cloves", "onion", "salt"]),
            "other": dict(ingredients=["onion"]),
            "inactive": dict(shopping_active=False, ingredients=["garlic cloves"]),
        })
        return_recipe = dict(recipe_title='Dinner', source_url=URL, servings="4", ingredients=[
            dict(ingredient="garlic", quantity="3", unit="clove", recipe_ingredient_id="garlic"),
            dict(ingredient="salt", quantity="1", unit="tsp", recipe_ingredient_id="salt"),
        ])
        yield return_recipe


def test_save_replaces_indexed_names_and_refreshes_quantities(cart, monkeypatch):
    monkeypatch.setattr(products, "load_saved_recipe_outputs", lambda keys: {URL: cart})
    monkeypatch.setattr(products, "shopping_ingredients_by_recipe", lambda keys: {})
    def amounts():
        rows = list(workspace.current_rows(shopping.load_items(), []))
        workspace.include_current_amounts(rows, projection=dict(records=ingredients.load_recipe_ingredients(), urls=[URL]))
        return {r["name"]: r for r in rows}
    editor.update_recipe_ingredient_record(URL, 2, cart, sync_master=False)
    assert shopping.load_items() == ["onion", "salt", "soap", "garlic"]
    assert amounts()["garlic"]["primary"]["display"] == "6 cloves"
    cart["ingredients"][0].update(quantity="5")
    editor.update_recipe_ingredient_record(URL, 2, cart, sync_master=False)
    assert amounts()["garlic"]["primary"]["display"] == "10 cloves"
    assert len(amounts()["garlic"]["sources"]) == 1
    assert shopping.load_items() == ["onion", "salt", "soap", "garlic"]


def test_recipe_save_keeps_manual_total_for_moved_ingredient_only(cart, monkeypatch):
    from PushShoppingList.services import shopping_estimates as estimates
    monkeypatch.setattr(products, "load_saved_recipe_outputs", lambda keys: {URL: cart})
    monkeypatch.setattr(products, "shopping_ingredients_by_recipe", lambda keys: {})
    monkeypatch.setattr(products, "recipe_url_rows", lambda: [dict(url=URL, quantity=2)])
    monkeypatch.setattr(products, "load_recipe_ingredients", ingredients.load_recipe_ingredients)

    def salt():
        rows = estimates.handle("shopper", dict(list="current", action="review"))["rows"]
        return next(row for row in rows if row["name"] == "salt")

    cart["ingredients"][1].update(quantity="", unit="")
    editor.update_recipe_ingredient_record(URL, 2, cart, sync_master=False)
    before = salt()
    assert before["primary"]["status"] in estimates.UNRESOLVED
    change = dict(id=before["quantity_id"], version=before["quantity_version"],
                  kind="manual", entry="5 tsp")
    estimates.handle("shopper", dict(list="current", action="apply", changes=[change]))
    approved = salt()
    assert approved["primary"]["display"] == "5 tsp"
    cart["ingredients"].pop(0)
    editor.update_recipe_ingredient_record(URL, 2, cart, sync_master=False)
    moved = salt()
    assert moved["primary"] == approved["primary"]
    assert moved["calculated"] == before["primary"]
    assert moved["quantity_version"] != approved["quantity_version"]
    with pytest.raises(workspace.Changed):
        estimates.handle("shopper", dict(list="current", action="apply", changes=[
            dict(change, version=approved["quantity_version"])]))

    cart["ingredients"][0].update(quantity="2", unit="tsp")
    editor.update_recipe_ingredient_record(URL, 2, cart, sync_master=False)
    recalculated = salt()
    assert recalculated["primary"]["display"] == "4 tsp"
    assert "calculated" not in recalculated


def test_batch_reimport_protects_manual_and_shared_rows_and_respects_exclusions(cart):
    manual = dict(id="m", added_by_user=True, recipe_name="Added by you", recipe_url="",
                  items=[dict(id="s", name="salt", quantity="3 tsp")])
    doc = dict(lists=[dict(id="current", name="Cart", checked={}, contributions=[manual],
                           shopping_source_edits={"skip":dict(recipe=URL, member="garlic", removed=True)})])
    plans._save(doc)
    cart["ingredients"][1] = dict(ingredient="lemon juice", quantity="1", unit="cup")
    ingredients.save_ingredients_for_recipes([
        dict(url=URL, ingredients=["unresolved"], recipe_metadata=dict(raw=cart)),
        dict(url="other", ingredients=["garlic cloves"]),
        dict(url="inactive", ingredients=["cheese"]),
        dict(url="new", ingredients=["crackers"]),
    ])
    assert shopping.load_items() == ["garlic cloves", "salt", "soap", "lemon juice"]
    record = ingredients.load_recipe_ingredients()[URL]
    assert record["scaled_ingredients"]["lemon juice"]["quantity"] == "2"
    assert plans.load_shopping_plans() == doc
    ingredients.save_ingredients_for_recipe(URL, ["limes"], {})
    assert shopping.load_items() == ["garlic cloves", "salt", "soap", "lime"]
    assert ingredients.load_recipe_ingredients()[URL]["scaled_ingredients"] == {}


def test_cleared_list_and_partial_selection_are_not_repopulated(cart):
    records = ingredients.load_recipe_ingredients()
    records[URL].update(ingredients=["garlic cloves"], shopping_preview_recipe=dict(
        shopping_subset=True, ingredients=[dict(ingredient="garlic cloves", recipe_ingredient_id="garlic")]))
    ingredients.save_recipe_ingredients(records)
    shopping.save_items(["garlic cloves", "soap"])
    editor.update_recipe_ingredient_record(URL, 2, cart, sync_master=False)
    assert shopping.load_items() == ["soap", "garlic"]
    assert ingredients.load_recipe_ingredients()[URL]["ingredients"] == ["garlic"]
    shopping.save_items([])
    cart["ingredients"][0]["ingredient"] = "pepper"
    editor.update_recipe_ingredient_record(URL, 2, cart, sync_master=False)
    assert shopping.load_items() == []


def test_failed_index_write_restores_list(cart, monkeypatch):
    before = shopping.load_items(), deepcopy(ingredients.load_recipe_ingredients())
    def fail(records):
        raise OSError("disk full")
    monkeypatch.setattr(editor, "save_recipe_ingredients", fail)
    with pytest.raises(OSError, match="disk full"):
        editor.update_recipe_ingredient_record(URL, 2, cart, sync_master=False)
    assert (shopping.load_items(), ingredients.load_recipe_ingredients()) == before


def test_plan_only_recipe_recomputes_six_servings_and_preserves_saved_copy(cart):
    from PushShoppingList.services.recipe_shopping_sync import refresh_planned
    ingredients.save_recipe_ingredients({URL: dict(shopping_active=False, ingredients=["garlic"])})
    def schedule(name, amount):
        meal = dict(id="lunch", recipe_url=URL, recipe_name="Dinner", date="2026-09-25",
                    ingredient_base_servings=4, planned_servings=6,
                    ingredients=[dict(ingredient=name, quantity=amount, unit="cup")])
        return dict(meals=[meal], batches=[])
    before, after = schedule("flour", "1"), schedule("milk", "2")
    meal = before["meals"][0]
    source = plans._source_requirements("meal", meal, [meal], {}, recipes={})
    current = dict(id="current", contributions=[source], owned_item_keys=["flour"])
    saved = dict(id="archive", contributions=[deepcopy(source)])
    shopping.save_items(["flour", "soap"], preserve_plan_contributions=True)
    plans._save(dict(lists=[current, saved]))
    refresh_planned(URL, before, after)
    result, archive = plans.load_shopping_plans()["lists"]
    assert shopping.load_items() == ["soap", "milk"]
    assert result["contributions"][0]["items"][0]["quantity"] == "3 cup"
    assert archive == saved


def test_recipe_cannot_take_ownership_of_plain_item(cart):
    cart["ingredients"].append(dict(ingredient="soap", quantity="1", unit="each"))
    editor.update_recipe_ingredient_record(URL, 2, cart, sync_master=False)
    cart["ingredients"].pop()
    editor.update_recipe_ingredient_record(URL, 2, cart, sync_master=False)
    assert "soap" in shopping.load_items()


def test_quick_edit_writes_requirements_before_recalculating_and_signals_ui(cart, monkeypatch):
    from flask import current_app
    from PushShoppingList.services import recipe_quantity_service as quantities
    saved = {}
    def save(url, recipe, previous_recipe_data):
        assert url == URL and previous_recipe_data["ingredients"][0]["quantity"] == "3"
        saved.update(recipe)
        return recipe
    monkeypatch.setattr(editor, "load_recipe_output", lambda url: cart)
    monkeypatch.setattr(editor, "load_recipe_output_metadata", lambda url: saved)
    monkeypatch.setattr(editor, "save_recipe_output_with_requirements", save)
    monkeypatch.setattr(editor, "sync_meal_recipe_ingredients", lambda *args: 0)
    monkeypatch.setattr(quantities, "recipe_data_with_sql_requirements", lambda url, recipe: recipe)
    result = quantities.update_recipe_ingredient_quantity(URL, "garlic", "4", "clove")
    assert result["scaled"]["ingredients"]["garlic"]["quantity"] == "8"
    assert saved["ingredients"][0]["base_quantity"] == "4"
    assert ingredients.load_recipe_ingredients()[URL]["shopping_source"]["ingredients"][0]["quantity"] == "4"
    response = current_app.process_response(current_app.response_class())
    assert response.headers["X-Recipe-Shopping-Changed"] == "1"


def test_real_editor_save_and_quantity_route_use_same_recipe_and_cart(tmp_path, monkeypatch):
    from test_recipe_save_backend import configure_recipe_save_storage, editable_payload, recipe_route_client, seed_recipe
    from PushShoppingList.services import recipe_quantity_service as quantities
    callbacks = {name: getattr(editor, name) for name in (
        "load_recipe_ingredients", "update_recipe_ingredient_record", "update_recipe_quantity",
        "sync_saved_recipe_with_shopping_list", "save_recipe_url_quantity",
    )}
    folder = configure_recipe_save_storage(monkeypatch, tmp_path)
    for name, callback in callbacks.items():
        monkeypatch.setattr(editor, name, callback)
    monkeypatch.setattr(quantities, "OUTPUT_FOLDER", folder)
    seed_recipe(URL, ingredients=[dict(ingredient="water", quantity="1", unit="cup")])
    client = recipe_route_client()
    with client:
        client.get("/api/recipe", query_string={"url": URL})
        shopping.save_items(["water", "soap"])
        ingredients.save_recipe_ingredients({URL: dict(url=URL, quantity=2, shopping_active=True, ingredients=["water"])})
        payload = editable_payload(URL)
        del payload["quantity"]
        response = client.post("/api/recipe", json=dict(original_url=URL, recipe=payload))
        assert response.status_code == 200 and response.json["ok"]
        assert response.headers.get("X-Recipe-Shopping-Changed") == "1", response.json.get("warnings")
        assert shopping.load_items() == ["soap", "broth"]
        assert ingredients.load_recipe_ingredients()[URL]["scaled_ingredients"]["broth"]["quantity"] == "4"
        result = client.post("/api/recipe_ingredient_quantity",
                             json=dict(url=URL, ingredient="broth", quantity="3", unit="cup"))
        assert result.status_code == 200 and result.json["ok"]
        assert result.json["scaled"]["ingredients"]["broth"]["quantity"] == "6"
        rows = list(workspace.current_rows(shopping.load_items(), []))
        workspace.include_current_amounts(rows, projection=dict(records=ingredients.load_recipe_ingredients(), urls=[URL]))
        broth = next(r for r in rows if r["name"] == "broth")
        assert len(broth["sources"]) == 1 and broth["primary"]["display"] == "6 cups"
