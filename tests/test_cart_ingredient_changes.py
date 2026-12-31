from flask import session

from PushShoppingList.services import meal_plan_shopping_service as plans, shopping_list_service as shopping
from test_cart_recipe_reset import (OTHER, URL, WORKSPACE, amounts, change, edit, index, ingredient,
                                    library, recipe_client, reset, reverse, reviewed, rules_app, set_servings)


def changes(view, url=URL):
    return {c["name"]: (c["status"], c["original"]) for c in view["recipe_servings"][url]["changes"]}


def reset_one(client, name, *, url=URL, view=None, status=200, token=None, selected="current"):
    view = view or index(client)
    info = view["recipe_servings"][url]
    token = token or next(c["id"] for c in info["changes"] if c["name"] == name)
    body = dict(action="recipe_ingredient", operation="reset_ingredient", list=selected,
                url=url, change=token, version=info["version"])
    response = client.post(WORKSPACE, json=body, headers={"X-CSRF-Token": view["csrf"]})
    assert response.status_code == status, response.json
    return response


def test_individual_changes_at_selected_yield_keep_other_edits_and_shared_amounts(rules_app, library):
    change(library, dict(url=URL, action="add"), dict(url=OTHER, action="add"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        original = edit.load_recipe_output(URL)
    set_servings(library, URL, 8)
    assert not changes(index(library))
    ingredient(library, URL, "crema", "remove")
    ingredient(library, URL, "milk", "add", value="1/2 cup")
    ingredient(library, URL, "potato", "quantity", value="3")
    ingredient(library, OTHER, "potato", "quantity", value="6")
    view = index(library)
    assert {n: v[0] for n, v in changes(view).items()} == {"milk": "added", "crema": "removed", "potato": "changed"}
    assert changes(view)["crema"][1] == "2 cups"
    assert changes(view)["potato"][1].startswith("8")
    cart = library.get(WORKSPACE).json
    assert changes(cart) == changes(view)
    assert amounts(library) == {"potato": "9", "milk": "1 1/2 cups"}
    reset_one(library, "milk", view=view, selected="weekend", status=400)
    reset_one(library, "milk", view=view, url=OTHER, token=view["recipe_servings"][URL]["changes"][0]["id"], status=409)
    saved = reset_one(library, "crema", view=view)
    assert amounts(library) == {"potato": "9", "milk": "1 1/2 cups", "crema": "2 cups"}
    reset_one(library, "milk", view=view, status=409)
    assert set(changes(index(library))) == {"milk", "potato"}
    reverse(library, saved)
    assert changes(index(library)) == changes(view)
    reverse(library, saved, "redo")
    set_servings(library, URL, 4)
    assert changes(index(library))["potato"][1].startswith("4")
    reset_one(library, "potato")
    assert amounts(library) == {"potato": "10", "milk": "1 1/4 cups", "crema": "1 cup"}
    reset_one(library, "milk")
    assert amounts(library)["milk"] == "1 cup"
    assert not changes(index(library))
    assert list(changes(index(library), OTHER)) == ["potato"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert edit.load_recipe_output(URL) == original


def test_plan_reset_one_missing_component_preserves_other_meals_and_saved_view(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["potato", "garlic", "onion"])
        first = dict(id="meal:first", recipe_url=URL, recipe_name="Soup", servings=2, items=[
            dict(id="potato", name="potato", quantity="3", quantity_parts=[
                dict(ingredient="potato", value="3", unit="", quantity="3", preparation="sliced")]),
            dict(id="garlic", name="garlic", quantity="1 clove")])
        second = dict(id="meal:second", recipe_url=URL, recipe_name="Soup", servings=2,
                      items=[dict(id="garlic", name="garlic", quantity="2 cloves")])
        weekend = dict(id="weekend", name="Weekend", contributions=[first], checked={})
        plans._save(dict(workspace=dict(list="weekend"), lists=[
            dict(id="current", name="Current", checked={}, contributions=[first, second]), weekend]))
    ingredient(library, URL, "garlic", "remove")
    ingredient(library, URL, "potato", "quantity", value="1")
    ingredient(library, URL, "onion", "add", value="2")
    view = index(library)
    set_servings(library, URL, 8, version=view["recipe_servings"][URL]["version"])
    assert changes(index(library)) == {"garlic": ("removed", "2 cloves + 4 cloves"),
                                       "potato": ("changed", "6"), "onion": ("added", "")}
    reset_one(library, "garlic")
    assert set(changes(index(library))) == {"potato", "onion"}
    view = index(library)
    set_servings(library, URL, 4, version=view["recipe_servings"][URL]["version"])
    reset_one(library, "onion")
    reset_one(library, "potato")
    assert not changes(index(library))
    assert library.get(WORKSPACE).json["active"] == "weekend"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        current, saved = plans.load_shopping_plans()["lists"]
        assert saved == weekend
        assert "onion" in shopping.load_items()
        a, b = current["contributions"]
        assert [i["quantity"] for i in a["items"]] == ["3", "1 clove"]
        assert a["items"][0]["quantity_parts"][0]["preparation"] == "sliced"
        assert b["items"][0]["quantity"] == "2 cloves"


def test_readded_original_is_changed_and_editing_back_clears_badge(rules_app, library):
    change(library, dict(url=URL, action="add"))
    ingredient(library, URL, "potato", "remove")
    ingredient(library, URL, "potato", "add", value="2")
    assert changes(index(library))["potato"][0] == "changed"
    ingredient(library, URL, "crema", "quantity", value="2 cups")
    reset_one(library, "potato")
    assert amounts(library) == {"potato": "4", "crema": "2 cups"}
    ingredient(library, URL, "crema", "quantity", value="1 cup")
    assert not changes(index(library))


def test_mixed_direct_and_meal_restore_only_the_missing_ingredient(rules_app, library):
    change(library, dict(url=URL, action="add"), dict(url=OTHER, action="add"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        meal = dict(id="meal:one", recipe_url=URL, recipe_name="Soup", servings=2,
                    items=[dict(id="potato", name="potato", quantity="2")])
        plans._save(dict(lists=[dict(id="current", name="Current", checked={}, contributions=[meal])]))
    ingredient(library, URL, "crema", "quantity", value="2 cups")
    ingredient(library, URL, "potato", "remove")
    set_servings(library, URL, 9)
    assert changes(index(library))["potato"][0] == "removed"
    reset_one(library, "potato")
    assert amounts(library) == {"potato": "13", "crema": "3 cups", "milk": "1 cup"}
    assert changes(index(library)) == {"crema": ("changed", "1 1/2 cups")}
    reset(library, URL)
    assert amounts(library)["crema"] == "1 1/2 cups"


def test_undoing_last_addition_leaves_a_clean_recipe_for_next_time(rules_app, library):
    change(library, dict(url=URL, action="add"))
    ingredient(library, URL, "mint", "add", value="1 cup")
    ingredient(library, URL, "potato", "remove")
    ingredient(library, URL, "crema", "remove")
    receipt = reset_one(library, "mint")
    assert not amounts(library)
    reverse(library, receipt)
    assert set(changes(index(library))) == {"mint", "potato", "crema"}
    reverse(library, receipt, "redo")
    change(library, dict(url=URL, action="add"))
    assert amounts(library) == {"potato": "4", "crema": "1 cup"}
    assert not changes(index(library))
