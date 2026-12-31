from flask import session

from PushShoppingList.services import meal_plan_shopping_service as plans, shopping_list_service as shopping
from test_cart_recipe_removal import (OTHER, URL, WORKSPACE, amounts, change, edit, library, recipe_client,
                                      remove, reverse, reviewed, rules_app)
from test_cart_recipe_servings import set_servings


def index(client):
    csrf = client.get(WORKSPACE).json["csrf"]
    return client.post(WORKSPACE, json=dict(action="selection_index", list="current"),
                       headers={"X-CSRF-Token": csrf}).json


def ingredient(client, url, name, operation, *, view=None, status=200, **options):
    view = view or index(client)
    body = dict(action="recipe_ingredient", operation=operation, list="current", url=url,
                version=view["recipe_servings"][url]["version"])
    if operation == "add":
        body["name"] = name
    else:
        body["ingredient"] = next(g["key"] for g in view["groups"] if g["name"] == name)
    result = client.post(WORKSPACE, json={**body, **options}, headers={"X-CSRF-Token": view["csrf"]})
    assert result.status_code == status, result.json
    return result


def test_add_shopping_ingredients_share_scale_edit_and_undo(rules_app, library):
    change(library, dict(url=URL, action="add"), dict(url=OTHER, action="add"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        original = edit.load_recipe_output(URL)
    added = ingredient(library, URL, "Milk", "add", value="1/2 cup")
    assert amounts(library)["milk"] == "1 1/2 cups"
    reverse(library, added)
    assert amounts(library)["milk"] == "1 cup"
    reverse(library, added, "redo")
    ingredient(library, URL, "cilantro", "add", value="1/4 cup")
    assert index(library)["recipe_servings"][URL]["servings"] == 4
    assert amounts(library)["cilantro"] == "1/4 cup"
    set_servings(library, URL, 8)
    assert amounts(library) == {"potato": "12", "crema": "2 cups", "milk": "2 cups", "cilantro": "1/2 cup"}
    ingredient(library, URL, "milk", "quantity", value="2 cups")
    assert amounts(library)["milk"] == "3 cups"
    ingredient(library, URL, "milk", "remove")
    assert amounts(library)["milk"] == "1 cup"
    remove(library, URL, remove(library, URL).json["token"])
    assert amounts(library) == {"potato": "4", "milk": "1 cup"}
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert edit.load_recipe_output(URL) == original


def test_add_to_planned_recipe_from_saved_view_preserves_plain_line_and_meal(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["potato", "garlic"])
        meal = dict(id="meal:first", recipe_url=URL, recipe_name="Soup", servings=2,
                    items=[dict(id="potato", name="potato", quantity="2")])
        weekend = dict(id="weekend", name="Weekend", contributions=[meal], checked={})
        plans._save(dict(workspace=dict(list="weekend"), lists=[
            dict(id="current", name="Current", checked={}, contributions=[meal]), weekend]))
    ingredient(library, URL, "garlic", "add", value="2 cloves")
    view = index(library)
    assert view["recipe_servings"][URL]["servings"] == 2
    part, = next(g["parts"] for g in view["groups"] if g["name"] == "garlic")
    assert part["url"] == URL and part["quantity"] == "2 cloves" and part["label"] == "Soup"
    ingredient(library, URL, "garlic", "remove")
    assert library.get(WORKSPACE).json["active"] == "weekend"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        current, saved = plans.load_shopping_plans()["lists"]
        assert current["contributions"] == [meal] and saved == weekend
        assert shopping.load_items() == ["potato", "garlic"]


def test_add_ingredient_rejects_duplicates_invalid_values_and_stale_forms(rules_app, library):
    change(library, dict(url=URL, action="add"))
    view = index(library)
    for name, value in [("Potatoes", "1"), ("", "1"), ("=== ITEM ===", "1"), ("mint", "0"), ("mint", "1 xyz")]:
        ingredient(library, URL, name, "add", value=value, view=view, status=400)
    ingredient(library, URL, "mint", "add", value="1", view=view, list="weekend", status=400)
    ingredient(library, URL, "potato", "remove", view=view)
    ingredient(library, URL, "mint", "add", value="1", view=view, status=409)
    ingredient(library, URL, "potato", "add", value="3")
    assert amounts(library) == {"potato": "3", "crema": "1 cup"}
    ingredient(library, URL, "crema", "remove")
    set_servings(library, URL, 8)
    assert amounts(library) == {"potato": "6"}


def test_add_replaces_an_omitted_shopping_line_without_double_counting(rules_app, library):
    change(library, dict(url=URL, action="add"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["potato"])
    assert amounts(library) == {"potato": "4"}
    ingredient(library, URL, "crema", "add", value="1/3 cup")
    assert amounts(library) == {"potato": "4", "crema": "1/3 cup"}


def test_cart_only_ingredient_edit_and_removal_with_scaling_and_undo(rules_app, library):
    change(library, dict(url=URL, action="add"), dict(url=OTHER, action="add"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        original = edit.load_recipe_output(URL)
    assert amounts(library)["potato"] == "8"
    saved = ingredient(library, URL, "potato", "quantity", value="2")
    assert amounts(library)["potato"] == "6"
    reverse(library, saved)
    assert amounts(library)["potato"] == "8"
    reverse(library, saved, "redo")
    set_servings(library, URL, 8)
    assert amounts(library)["potato"] == "8"
    deleted = ingredient(library, URL, "potato", "remove")
    assert amounts(library) == {"potato": "4", "crema": "2 cups", "milk": "1 cup"}
    reverse(library, deleted)
    assert amounts(library)["potato"] == "8"
    reverse(library, deleted, "redo")
    ingredient(library, URL, "crema", "remove")
    assert URL not in index(library)["recipe_servings"]
    assert amounts(library) == {"potato": "4", "milk": "1 cup"}
    change(library, dict(url=URL, action="add"))
    assert amounts(library)["potato"] == "8"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert edit.load_recipe_output(URL) == original


def test_exclusion_survives_other_recipe_adding_the_ingredient(rules_app, library):
    change(library, dict(url=URL, action="add"))
    ingredient(library, URL, "potato", "remove")
    assert amounts(library) == {"crema": "1 cup"}
    change(library, dict(url=OTHER, action="add"))
    assert amounts(library)["potato"] == "4"
    remove(library, URL, remove(library, URL).json["token"])
    change(library, dict(url=URL, action="add"))
    assert amounts(library)["potato"] == "8"


def test_unmeasured_manual_item_survives_ingredient_removal(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["potato"])
    change(library, dict(url=URL, action="add"))
    ingredient(library, URL, "potato", "remove")
    assert "potato" in amounts(library) and not amounts(library)["potato"]
    assert amounts(library)["crema"] == "1 cup"


def test_removing_one_ingredient_clears_both_direct_and_planned_shares(rules_app, library):
    change(library, dict(url=URL, action="add"), dict(url=OTHER, action="add"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        meal = dict(id="meal:first", recipe_url=URL, recipe_name="Soup", servings=1,
                    items=[dict(id="potato", name="potato", quantity="1")])
        plans._save(dict(lists=[dict(id="current", name="Current", contributions=[meal], checked={})]))
    before = amounts(library)
    assert before["potato"] == "9"
    deleted = ingredient(library, URL, "potato", "remove")
    assert amounts(library) == {"potato": "4", "crema": "1 cup", "milk": "1 cup"}
    reverse(library, deleted)
    assert amounts(library) == before


def test_individual_meals_and_manual_extras_stay_separate_in_saved_view(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["potato", "garlic"])
        meal = dict(id="meal:one", recipe_url=URL, recipe_name="Soup", servings=2, items=[
            dict(id="potato", name="potato", quantity="3", quantity_parts=[
                dict(ingredient="potato", value="3", unit="", quantity="3")]),
            dict(id="garlic", name="garlic", quantity="1 clove")])
        manual = dict(id="extra", recipe_url="", recipe_name="Added by you", added_by_user=True,
                      items=[dict(id="potato", name="potato", quantity="2")])
        weekend = dict(id="weekend", name="Weekend", contributions=[meal], checked={})
        plans._save(dict(workspace=dict(list="weekend"), lists=[
            dict(id="current", name="Current", checked={}, contributions=[meal, dict(meal, id="meal:two"), manual]),
            weekend]))
    view = index(library)
    group = next(g for g in view["groups"] if g["name"] == "potato")
    first, _, extra = group["parts"]
    ingredient(library, URL, "potato", "quantity", view=view, values={extra["id"]: "6"}, status=400)
    ingredient(library, URL, "potato", "quantity", view=view, values={first["id"]: "1 1/2"})
    group = next(g for g in index(library)["groups"] if g["name"] == "potato")
    assert [p["quantity"] for p in group["parts"]] == ["1 1/2", "3", "2"]
    ingredient(library, URL, "potato", "remove")
    group = next(g for g in index(library)["groups"] if g["name"] == "potato")
    assert group["parts"] == [extra]
    assert library.get(WORKSPACE).json["active"] == "weekend"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        current, saved = plans.load_shopping_plans()["lists"]
        assert saved == weekend
        assert current["contributions"][-1] == manual
        assert all(c["items"] == [meal["items"][1]] for c in current["contributions"][:2])


def test_rejects_invalid_quantities_wrong_recipe_and_stale_ingredient_edits(rules_app, library):
    change(library, dict(url=URL, action="add"), dict(url=OTHER, action="add"))
    view = index(library)
    for value in ["", "0", "-2 cups", "a lot", "3 madeupunits"]:
        ingredient(library, URL, "crema", "quantity", view=view, value=value, status=400)
    ingredient(library, URL, "milk", "remove", view=view, status=409)
    ingredient(library, URL, "crema", "remove", view=view, list="weekend", status=400)
    ingredient(library, URL, "crema", "quantity", view=view, value="1 1/2 cups")
    ingredient(library, URL, "crema", "remove", view=view, status=409)
    assert amounts(library)["crema"] == "1 1/2 cups"
