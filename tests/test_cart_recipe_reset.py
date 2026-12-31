from flask import session

from PushShoppingList.services import meal_plan_shopping_service as plans, shopping_list_service as shopping
from test_cart_recipe_ingredients import (OTHER, URL, WORKSPACE, amounts, change, edit, index, ingredient,
                                          library, recipe_client, reverse, reviewed, rules_app, set_servings)


def reset(client, url, *, view=None, status=200, selected="current"):
    view = view or index(client)
    body = dict(action="recipe_ingredient", operation="reset", list=selected, url=url,
                version=view["recipe_servings"][url]["version"])
    response = client.post(WORKSPACE, json=body, headers={"X-CSRF-Token": view["csrf"]})
    assert response.status_code == status, response.json
    return response


def test_reset_one_recipe_keeps_current_servings_shared_amounts_and_history(rules_app, library):
    change(library, dict(url=URL, action="add"), dict(url=OTHER, action="add"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        original = edit.load_recipe_output(URL)
    ingredient(library, OTHER, "potato", "quantity", value="3")
    ingredient(library, URL, "potato", "quantity", value="1")
    ingredient(library, URL, "crema", "remove")
    ingredient(library, URL, "milk", "add", value="1/2 cup")
    ingredient(library, URL, "cilantro", "add", value="1/4 cup")
    view = index(library)
    set_servings(library, URL, 6)
    before = amounts(library)
    reset(library, URL, view=view, status=409)
    reset(library, URL, selected="weekend", status=400)
    assert amounts(library) == before
    saved = reset(library, URL)
    restored = {"potato": "9", "crema": "1 1/2 cups", "milk": "1 cup"}
    assert amounts(library) == restored
    assert index(library)["recipe_servings"][URL]["servings"] == 6
    reverse(library, saved)
    assert amounts(library) == before
    reverse(library, saved, "redo")
    assert amounts(library) == restored
    assert "already" in reset(library, URL).json["message"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert edit.load_recipe_output(URL) == original


def test_reset_after_replacing_all_native_ingredients_keeps_serving_changes(rules_app, library):
    change(library, dict(url=URL, action="add"))
    ingredient(library, URL, "mint", "add", value="1/2 cup")
    ingredient(library, URL, "potato", "remove")
    ingredient(library, URL, "crema", "remove")
    set_servings(library, URL, 8)
    assert amounts(library) == {"mint": "1 cup"}
    reset(library, URL)
    assert amounts(library) == {"potato": "8", "crema": "2 cups"}
    assert index(library)["recipe_servings"][URL]["servings"] == 8


def test_reset_meals_from_saved_view_keeps_manual_entries_and_separate_meal_amounts(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["potato", "garlic", "onion"])
        first = dict(id="meal:first", recipe_url=URL, recipe_name="Soup", servings=2, items=[
            dict(id="potato", name="potato", quantity="3", quantity_parts=[
                dict(ingredient="potato", value="3", unit="", quantity="3", preparation="sliced")])])
        second = dict(id="meal:second", recipe_url=URL, recipe_name="Soup", servings=2,
                      items=[dict(id="garlic", name="garlic", quantity="1 clove")])
        manual = dict(id="extra", recipe_url="", recipe_name="Added by you", added_by_user=True,
                      items=[dict(id="potato", name="potato", quantity="2")])
        weekend = dict(id="weekend", name="Weekend", contributions=[first], checked={})
        plans._save(dict(workspace=dict(list="weekend"), lists=[
            dict(id="current", name="Current", checked={}, contributions=[first, second, manual]), weekend]))
    ingredient(library, URL, "potato", "quantity", value="1")
    ingredient(library, URL, "garlic", "remove")
    ingredient(library, URL, "onion", "add", value="3")
    view = index(library)
    assert view["recipe_servings"][URL]["servings"] == 4
    set_servings(library, URL, 8, version=view["recipe_servings"][URL]["version"])
    reset(library, URL)
    assert library.get(WORKSPACE).json["active"] == "weekend"
    assert index(library)["recipe_servings"][URL]["servings"] == 8
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        current, saved = plans.load_shopping_plans()["lists"]
        sources = {c["id"]: c for c in current["contributions"]}
        assert set(sources) == {"meal:first", "meal:second", "extra"}
        potato = sources["meal:first"]["items"][0]
        assert potato["quantity"] == "6" and potato["quantity_parts"][0]["preparation"] == "sliced"
        assert sources["meal:second"]["items"][0]["quantity"] == "2 cloves"
        assert saved == weekend and sources["extra"] == manual
        assert "onion" in shopping.load_items()
        assert "recipe_originals" not in current


def test_reset_with_unknown_yield_keeps_multiplier_and_restores_replaced_amount(rules_app, library):
    url = "https://example.com/dish3"
    change(library, dict(url=url, action="add"))
    ingredient(library, url, "potato", "remove")
    ingredient(library, url, "potato", "add", value="1")
    set_servings(library, url, 1.5, field="scale")
    reset(library, url)
    assert amounts(library)["potato"] == "6"
    assert index(library)["recipe_servings"][url]["scale"] == 1.5


def test_reset_direct_and_planned_parts_of_same_recipe_at_combined_servings(rules_app, library):
    change(library, dict(url=URL, action="add"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        meal = dict(id="meal:one", recipe_url=URL, recipe_name="Soup", servings=2, items=[
            dict(id="potato", name="potato", quantity="2")])
        plans._save(dict(lists=[dict(id="current", name="Current", checked={}, contributions=[meal])]))
    ingredient(library, URL, "potato", "remove")
    assert index(library)["recipe_servings"][URL]["servings"] == 6
    set_servings(library, URL, 9)
    reset(library, URL)
    assert amounts(library) == {"potato": "9", "crema": "1 1/2 cups"}
    assert index(library)["recipe_servings"][URL]["servings"] == 9


def test_reset_unedited_recipe_does_not_create_a_history_step(rules_app, library):
    change(library, dict(url=URL, action="add"))
    original = amounts(library)
    response = reset(library, URL)
    assert "already" in response.json["message"]
    assert "X-Edit-History" not in response.headers
    assert amounts(library) == original
