from copy import deepcopy

import pytest

from PushShoppingList.app import create_app
from PushShoppingList.services import recipe_edit_service, recipe_ingredient_service, recipe_url_service
from PushShoppingList.services import item_state_service, shopping_list_service, storage_service
from PushShoppingList.services import recipe_preview_history_service as history
from test_ingredient_choice_shopping_scaling import choice_recipe
from test_recipe_save_backend import RECIPE_SAVE_TEST_USER_ID, configure_recipe_save_storage, seed_recipe


URL = "https://example.test/history"
SHOP = "/api/recipe_preview/shopping-list"


@pytest.fixture
def client(tmp_path, monkeypatch):
    configure_recipe_save_storage(monkeypatch, tmp_path)
    seed_recipe(URL, recipe_title="Bread", servings="4 servings", ingredients=[
        {"ingredient": "sugar", "quantity": "1", "unit": "cup"},
        {"ingredient": "corn", "quantity": "2", "unit": "cup"},
    ])
    app = create_app({"TESTING": True})
    with app.test_client() as client:
        with client.session_transaction() as session:
            session["user_id"] = RECIPE_SAVE_TEST_USER_ID
        yield client


def add(client, scale=2):
    response = client.post(SHOP, json={"url":URL,"options":{"scale":scale},"with_history":True})
    assert response.status_code == 200, response.json
    return response.json


def move(client, action, direction="undo"):
    return client.post(SHOP+"/history", json={"direction":direction,"operation_id":action["operation_id"]})


def test_scoped_add_and_merged_quantities(client):
    client.get("/")
    shopping_list_service.save_items(["sugar", "coffee"])
    item_state_service.save_item_manual_qty("sugar", "12")
    first = add(client)
    assert first["added"] == ["corn"]
    assert first["list_count"] == 3
    before = deepcopy(recipe_ingredient_service.load_recipe_ingredients())
    second = add(client, 3)
    assert "operation_id" not in add(client, 3)
    shopping_list_service.add_items(["tea"])
    assert move(client, second).status_code == 200
    assert recipe_ingredient_service.load_recipe_ingredients() == before
    assert move(client, first).status_code == 200
    assert shopping_list_service.load_items() == ["sugar","coffee","tea"]
    assert recipe_url_service.read_recipe_urls() == []
    assert item_state_service.load_item_state()["sugar"]["manual_qty"] == "12"
    assert move(client, first, "redo").status_code == 200
    assert move(client, first, "redo").status_code == 200
    assert shopping_list_service.load_items().count("corn") == 1
    assert move(client, second, "redo").status_code == 200
    assert recipe_ingredient_service.load_recipe_ingredients()[URL]["quantity"] == 3


def test_shopping_conflicts_and_ownership(client, monkeypatch, tmp_path):
    first = add(client)
    second = add(client, 4)
    assert move(client, first).status_code == 409
    assert recipe_ingredient_service.load_recipe_ingredients()[URL]["quantity"] == 4
    with monkeypatch.context() as context:
        context.setattr(storage_service, "workspace_data_root", lambda:tmp_path/"other")
        assert move(client, second).status_code == 404
    assert move(client, second).status_code == 200
    shopping_list_service.save_items(["sugar"])
    assert move(client, first).status_code == 409
    assert shopping_list_service.load_items() == ["sugar"]


def test_another_recipe_and_manual_line_survive_undo(client):
    first = add(client)
    records = recipe_ingredient_service.load_recipe_ingredients()
    records["other"] = {"ingredients":["sugar"]}
    recipe_ingredient_service.save_recipe_ingredients(records)
    item_state_service.save_item_manual_qty("corn","3")
    assert move(client, first).status_code == 200
    assert set(shopping_list_service.load_items()) == {"sugar","corn"}
    assert recipe_ingredient_service.load_recipe_ingredients() == {"other":{"ingredients":["sugar"]}}
    assert move(client, first, "redo").status_code == 200
    assert len(shopping_list_service.load_items()) == 2


def test_receipt_write_failure_rolls_back(client, monkeypatch):
    first = add(client)
    before = history.load_shopping_state()
    write = history.documents.atomic_write_json
    def fail(path, *args, **kwargs):
        if str(path).endswith("shopping_preview_history.json"):
            raise OSError("disk failure")
        return write(path,*args,**kwargs)
    with monkeypatch.context() as context:
        context.setattr(history.documents,"atomic_write_json",fail)
        assert move(client, first).status_code == 503
    assert history.load_shopping_state() == before
    assert move(client, first).status_code == 200


def test_replay_restores_the_original_bundle_scale_and_list_order(client):
    recipe = choice_recipe()
    recipe["source_url"] = URL
    payload = {"url": URL, "recipe": recipe, "with_history": True, "options": {"scale": 2}}
    first = client.post(SHOP, json=payload).get_json()
    assert first["ok"]
    before = history.load_shopping_state()
    assert "cumin" in before["items"]
    payload["ingredient_option_selections"] = {"requirement-corn": "corn-only", "requirement-butter": "butter-only"}
    payload["options"]["scale"] = 3
    second = client.post(SHOP, json=payload).get_json()
    assert second["ok"]
    after = history.load_shopping_state()
    assert "cumin" not in after["items"] and "butter" in after["items"]
    assert after["records"][URL]["quantity"] == 3
    assert move(client, second).status_code == 200
    assert history.load_shopping_state() == before
    assert move(client, second, "redo").status_code == 200
    assert history.load_shopping_state() == after
    assert recipe_edit_service.load_recipe_output(URL)["recipe_title"] == "Bread"


def test_protect_existing_lines_and_new_planner_contributions(client, monkeypatch):
    client.get("/")
    shopping_list_service.save_items(["Sugar", "coffee"])
    first = add(client)
    assert first["added"] == ["corn"]
    monkeypatch.setattr(
        history, "current_shopping_quantity_sources",
        lambda items, *, document=None: {"corn": [{"amount": 2}]},
    )
    assert move(client, first).status_code == 200
    assert shopping_list_service.load_items() == ["Sugar", "coffee", "corn"]
    assert move(client, first, "redo").status_code == 200
    assert shopping_list_service.load_items() == ["Sugar", "coffee", "corn"]


def test_expired_receipt_does_not_mutate_the_list(client, monkeypatch):
    first = add(client)
    before = history.load_shopping_state()
    now = history.time()
    monkeypatch.setattr(history, "time", lambda: now + history.RECEIPT_LIFETIME + 1)
    assert move(client, first).status_code == 404
    assert history.load_shopping_state() == before


def test_persisted_preferences_compare_expected_value(client):
    def change(field, old, new):
        endpoint = "/api/recipe_favorite" if field == "favorite" else "/api/recipe_preview/rating"
        return client.post(endpoint,json={"url":URL,"expected":old,field:new})
    for field, first, second in [("favorite", False, True),("rating",0,4)]:
        assert change(field, first, second).status_code == 200
        assert change(field, first, first).status_code == 409
        assert recipe_edit_service.load_recipe_output(URL)[field] == second
        assert change(field, second, first).status_code == 200
        assert recipe_edit_service.load_recipe_output(URL)[field] == first
    assert change("rating",0,9).status_code == 400
