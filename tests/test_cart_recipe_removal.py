import json

import pytest
from flask import session

from PushShoppingList.services import meal_plan_shopping_service as plans, shopping_list_service as shopping
from PushShoppingList.services import recipe_ingredient_service as ingredients, shopping_selection
from test_recipe_library_cart import CART, OTHER, URL, change, edit, library, recipe_client, reviewed, rules_app

WORKSPACE = "/api/shopping/workspace?viewer_user_id=user-a&view=cart"


def remove(client, url, token=None, *, status=200, selected="current"):
    action = "recipe_remove_review" if token is None else "recipe_remove_apply"
    response = client.post(WORKSPACE, json=dict(action=action, url=url, list=selected, token=token),
                           headers={"X-CSRF-Token": client.get(WORKSPACE).json["csrf"]})
    assert response.status_code == status, response.json
    return response


def amounts(client):
    return {row["name"]: row.get("amount") for row in client.get(WORKSPACE).json["rows"]}


def reverse(client, saved, direction="undo"):
    receipt = json.loads(saved.headers["X-Edit-History"])[2]
    result = client.post("/api/edit-history?area=shopping", json=dict(id=receipt, record="current", direction=direction),
                         headers={"X-Viewer-User-Id": "user-a", "X-CSRF-Token": client.get(WORKSPACE).json["csrf"]})
    assert result.status_code == 200, result.json


def test_remove_recalculates_shared_quantities_and_supports_undo(rules_app, library):
    change(library, dict(url=URL, action="add", quantity=2), dict(url=OTHER, action="add"))
    initial = amounts(library)
    assert initial["potato"] == "12"
    review = remove(library, URL).json
    assert review["removed"] == ["crema"] and review["shared"] == ["potato"]
    assert amounts(library) == initial
    saved = remove(library, URL, review["token"])
    final = amounts(library)
    assert final == {"potato": "4", "milk": "1 cup"}
    assert not library.get(CART).json["recipes"][URL]["direct"]
    for direction, expected in [("undo", initial), ("redo", final)]:
        reverse(library, saved, direction)
        assert amounts(library) == expected
    change(library, dict(url=URL, action="add", quantity=2))
    assert amounts(library) == initial


def test_remove_direct_and_meal_sources_keeps_manual_items_and_saved_list(rules_app, library):
    change(library, dict(url=URL, action="add"), dict(url=OTHER, action="add"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        original = edit.load_recipe_output(URL)
        meal = dict(id="meal:one", recipe_url=URL, recipe_name="Papas", servings=1,
                    items=[dict(id="potato", name="potato", quantity="2")])
        manual = dict(id="extra", recipe_url="", recipe_name="Added by you", added_by_user=True,
                      items=[dict(id="crema", name="crema", quantity="3 cups")])
        saved = dict(id="second", name="Weekend", checked={}, contributions=[meal])
        plans._save(dict(lists=[dict(id="current", name="Current", checked={}, contributions=[
            meal, dict(meal, id="meal:two"), manual]), saved]))
    assert amounts(library)["potato"] == "12"
    remove(library, URL, remove(library, URL).json["token"])
    assert amounts(library) == {"potato": "4", "crema": "3 cups", "milk": "1 cup"}
    status = library.get(CART).json["recipes"][URL]
    assert not status["direct"] and not status["planned"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        current, other = plans.load_shopping_plans()["lists"]
        assert other == saved and current["contributions"] == [manual]
        assert edit.load_recipe_output(URL) == original


def test_remove_planned_recipe_from_saved_view_protects_preexisting_item(rules_app, library):
    meal_url = "https://example.com/planned"
    meal = dict(id="meal:first", recipe_url=meal_url, recipe_name="Soup", servings=1, items=[
        dict(id="potato", name="potato", quantity="3"),
        dict(id="garlic", name="garlic", quantity="1 clove"),
        dict(id="onion", name="onion", quantity="1")])
    remaining = dict(id="meal:second", recipe_url="https://example.com/other", recipe_name="Stew", servings=1,
                     items=[dict(id="potato", name="potato", quantity="4")])
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["potato", "garlic", "onion"])
        plans._save(dict(workspace=dict(list="weekend"), lists=[
            dict(id="current", name="Current", checked={}, owned_item_keys=["potato", "onion"],
                 contributions=[meal, remaining]),
            dict(id="weekend", name="Weekend", checked={}, contributions=[])]))
    review = remove(library, meal_url).json
    assert review["removed"] == ["onion"] and set(review["shared"]) == {"garlic", "potato"}
    saved = remove(library, meal_url, review["token"])
    assert library.get(WORKSPACE).json["active"] == "weekend"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert shopping.load_items() == ["potato", "garlic"]
        assert plans.load_shopping_plans()["lists"][0]["contributions"] == [remaining]
    reverse(library, saved)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert shopping.load_items() == ["potato", "garlic", "onion"]
        assert plans.load_shopping_plans()["lists"][0]["contributions"] == [meal, remaining]


def test_last_planned_recipe_removes_line_first_added_by_direct_recipe(rules_app, library):
    change(library, dict(url=URL, action="add"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        meal = dict(id="meal:one", recipe_url=OTHER, recipe_name="Stew", servings=1,
                    items=[dict(id="potato", name="potato", quantity="2")])
        plans._save(dict(lists=[dict(id="current", name="Current", checked={}, owned_item_keys=[],
                                     contributions=[meal])]))
    remove(library, URL, remove(library, URL).json["token"])
    assert amounts(library) == {"potato": "2"}
    remove(library, OTHER, remove(library, OTHER).json["token"])
    assert amounts(library) == {}


def test_removal_with_only_shared_lines_changes_amount_and_can_be_undone(rules_app, library):
    change(library, dict(url=URL, action="add"), dict(url=OTHER, action="add"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["potato"])
    assert amounts(library) == {"potato": "8"}
    review = remove(library, URL).json
    assert review["removed"] == [] and review["shared"] == ["potato"]
    saved = remove(library, URL, review["token"])
    assert amounts(library) == {"potato": "4"}
    reverse(library, saved)
    assert amounts(library) == {"potato": "8"}


def test_index_write_failure_rolls_back_items_and_meal_sources(rules_app, library, monkeypatch):
    change(library, dict(url=URL, action="add"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        meal = dict(id="meal:one", recipe_url=URL, recipe_name="Soup", servings=1,
                    items=[dict(id="potato", name="potato", quantity="2")])
        plans._save(dict(lists=[dict(id="current", name="Current", checked={}, contributions=[meal])]))
        before = shopping.load_items(), plans.load_shopping_plans()
        body = dict(action="recipe_remove_review", list="current", url=URL)
        token = shopping_selection.remove_recipe(body, "user-a")["token"]

        def fail_save(data):
            raise OSError("Cannot save recipe index")

        monkeypatch.setattr(ingredients, "save_recipe_ingredients", fail_save)
        with pytest.raises(OSError, match="Cannot save recipe index"):
            shopping_selection.remove_recipe(dict(body, action="recipe_remove_apply", token=token), "user-a")
        assert (shopping.load_items(), plans.load_shopping_plans()) == before


def test_removal_rejects_stale_review_and_noncurrent_lists(rules_app, library):
    change(library, dict(url=URL, action="add"))
    remove(library, OTHER, status=409)
    remove(library, URL, status=400, selected="second")
    token = remove(library, URL).json["token"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.add_items(["bread"])
    before = amounts(library)
    remove(library, URL, token, status=409)
    assert amounts(library) == before
