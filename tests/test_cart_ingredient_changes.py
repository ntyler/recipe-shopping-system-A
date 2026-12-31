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


def reset_category(client, category, *, view=None, status=200, selected="current"):
    view = view or index(client)
    body = dict(action="recipe_ingredient", operation="reset_category", category=category,
                list=selected, url=URL, version=view["recipe_servings"][URL]["version"])
    response = client.post(WORKSPACE, json=body, headers={"X-CSRF-Token": view["csrf"]})
    assert response.status_code == status, response.json
    return response


def reset_selected(client, view, ids, *, status=200, selected="current"):
    body = dict(action="recipe_ingredient", operation="reset_selected", changes=ids,
                list=selected, url=URL, version=view["recipe_servings"][URL]["version"])
    result = client.post(WORKSPACE, json=body, headers={"X-CSRF-Token": view["csrf"]})
    assert result.status_code == status, result.json
    return result


def selected_recipe(view, url, *names):
    info = view["recipe_servings"][url]
    ids = {c["name"]: c["id"] for c in info["changes"]}
    return dict(url=url, version=info["version"], changes=[ids[name] for name in names])


def reset_across_recipes(client, view, recipes, *, status=200, selected="current", operation="reset_selections",
                         category=None):
    body = dict(action="recipe_ingredient", operation=operation, list=selected, recipes=recipes)
    if category is not None:
        body["category"] = category
    result = client.post(WORKSPACE, json=body, headers={"X-CSRF-Token": view["csrf"]})
    assert result.status_code == status, result.json
    return result


def test_reset_change_category_across_recipes_preserves_other_edits_and_undo(library):
    change(library, dict(url=URL, action="add"), dict(url=OTHER, action="add"))
    set_servings(library, URL, 8)
    ingredient(library, URL, "potato", "quantity", value="1")
    ingredient(library, OTHER, "potato", "quantity", value="3")
    for url, removed, added in [(URL, "crema", "1 cup"), (OTHER, "milk", "2 cups")]:
        ingredient(library, url, removed, "remove")
        ingredient(library, url, "mint", "add", value=added)
    before = amounts(library)
    assert before == {"potato": "4", "mint": "3 cups"}
    view = index(library)
    operation = "reset_change_category"
    added = [selected_recipe(view, url, "mint") for url in (URL, OTHER)]
    reset_across_recipes(library, view, added, operation=operation, status=400)
    reset_across_recipes(library, view, added, operation=operation, category="all", status=400)
    reset_across_recipes(library, view, added, operation=operation, category="removed", status=409)
    reset_across_recipes(library, view, added[:1], operation=operation, category="added", status=409)
    reset_across_recipes(library, view, added, operation=operation, category="added", selected="weekend", status=400)
    assert amounts(library) == before
    for category, names, expected in [
        ("added", ("mint", "mint"), {"potato": "4"}),
        ("removed", ("crema", "milk"), {**before, "crema": "2 cups", "milk": "1 cup"}),
        ("changed", ("potato", "potato"), {**before, "potato": "12"}),
    ]:
        review = index(library)
        recipes = [selected_recipe(review, URL, names[0]), selected_recipe(review, OTHER, names[1])]
        receipt = reset_across_recipes(library, review, recipes, operation=operation, category=category)
        assert f"2 {category} ingredients across 2 recipes" in receipt.json["message"]
        assert amounts(library) == expected
        after = index(library)
        assert after["recipe_servings"][URL]["servings"] == 8
        for url in (URL, OTHER):
            assert changes(after, url) == {k: v for k, v in changes(view, url).items() if v[0] != category}
        reverse(library, receipt)
        assert amounts(library) == before
        undone = index(library)
        for url in (URL, OTHER):
            assert changes(undone, url) == changes(view, url)


def test_reset_all_changes_requires_a_complete_review_and_undoes_together(rules_app, library):
    change(library, dict(url=URL, action="add"), dict(url=OTHER, action="add"))
    set_servings(library, URL, 8)
    original = amounts(library)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = edit.load_recipe_output(URL)
    ingredient(library, URL, "potato", "quantity", value="1")
    ingredient(library, URL, "crema", "remove")
    ingredient(library, URL, "milk", "add", value="1/2 cup")
    first_review = index(library)
    first = selected_recipe(first_review, URL, "potato", "crema", "milk")
    # The second recipe had no changes when the user opened the review.
    ingredient(library, OTHER, "potato", "quantity", value="2")
    view = index(library)
    before = amounts(library)
    second = selected_recipe(view, OTHER, "potato")
    operation = "reset_all_changes"
    reset_across_recipes(library, first_review, [first], operation=operation, status=409)
    reset_across_recipes(library, view, [selected_recipe(view, URL, "milk"), second], operation=operation, status=409)
    assert amounts(library) == before
    receipt = reset_across_recipes(library, view, [first, second], operation=operation)
    assert "4 ingredient changes across 2 recipes" in receipt.json["message"]
    assert amounts(library) == original
    restored = index(library)
    assert restored["recipe_servings"][URL]["servings"] == 8
    assert not changes(restored) and not changes(restored, OTHER)
    reverse(library, receipt)
    assert amounts(library) == before
    undone = index(library)
    for url in (URL, OTHER):
        assert changes(undone, url) == changes(view, url)
    reverse(library, receipt, "redo")
    assert amounts(library) == original
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert edit.load_recipe_output(URL) == saved


def test_reset_across_recipes_validates_all_selections_and_undoes_together(rules_app, library):
    change(library, dict(url=URL, action="add"), dict(url=OTHER, action="add"))
    set_servings(library, URL, 8)
    ingredient(library, URL, "potato", "quantity", value="1")
    ingredient(library, URL, "crema", "quantity", value="3 cups")
    ingredient(library, OTHER, "potato", "quantity", value="3")
    ingredient(library, OTHER, "milk", "remove")
    ingredient(library, URL, "mint", "add", value="1 cup")
    ingredient(library, OTHER, "mint", "add", value="2 cups")
    view = index(library)
    before = amounts(library)
    first = selected_recipe(view, URL, "potato", "mint")
    second = selected_recipe(view, OTHER, "milk", "mint")
    reset_across_recipes(library, view, [], status=400)
    reset_across_recipes(library, view, [first, first], status=400)
    reset_across_recipes(library, view, [first, second], selected="weekend", status=400)
    reset_across_recipes(library, view, [first, dict(second, version="stale")], status=409)
    reset_across_recipes(library, view, [first, dict(second, changes=first["changes"])], status=409)
    assert amounts(library) == before
    assert changes(index(library)) == changes(view)
    receipt = reset_across_recipes(library, view, [first, second])
    assert "4 selected ingredients across 2 recipes" in receipt.json["message"]
    expected = {"potato": "11", "crema": "3 cups", "milk": "1 cup"}
    assert amounts(library) == expected
    after = index(library)
    assert set(changes(after)) == {"crema"}
    assert set(changes(after, OTHER)) == {"potato"}
    assert after["recipe_servings"][URL]["servings"] == 8
    reverse(library, receipt)
    assert amounts(library) == before
    for url in (URL, OTHER):
        assert changes(index(library), url) == changes(view, url)
    reverse(library, receipt, "redo")
    assert amounts(library) == expected


def test_reset_across_recipes_removes_last_additions_and_restores_membership(library):
    change(library, dict(url=URL, action="add"), dict(url=OTHER, action="add"))
    for url, item in [(URL, "crema"), (OTHER, "milk")]:
        ingredient(library, url, "mint", "add", value="1 cup")
        ingredient(library, url, "potato", "remove")
        ingredient(library, url, item, "remove")
    view = index(library)
    receipt = reset_across_recipes(library, view, [selected_recipe(view, url, "mint") for url in (URL, OTHER)])
    assert not amounts(library)
    assert not index(library)["recipe_servings"]
    reverse(library, receipt)
    assert amounts(library) == {"mint": "2 cups"}
    restored = index(library)
    for url in (URL, OTHER):
        assert changes(restored, url) == changes(view, url)
    reverse(library, receipt, "redo")
    assert not amounts(library)


def test_reset_selection_mixes_changes_and_rejects_partial_or_stale_requests(rules_app, library):
    change(library, dict(url=URL, action="add"), dict(url=OTHER, action="add"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        original = edit.load_recipe_output(URL)
    set_servings(library, URL, 8)
    ingredient(library, OTHER, "potato", "quantity", value="3")
    ingredient(library, URL, "potato", "quantity", value="1")
    ingredient(library, URL, "crema", "remove")
    ingredient(library, URL, "milk", "add", value="1/2 cup")
    ingredient(library, URL, "mint", "add", value="1 cup")
    view = index(library)
    before = amounts(library)
    ids = {c["name"]: c["id"] for c in view["recipe_servings"][URL]["changes"]}
    other_id = view["recipe_servings"][OTHER]["changes"][0]["id"]
    for invalid in ([], ids["milk"], [ids["milk"], ids["milk"]], [None]):
        reset_selected(library, view, invalid, status=400)
    reset_selected(library, view, [ids["milk"], other_id], status=409)
    reset_selected(library, view, [ids["milk"]], selected="weekend", status=400)
    assert amounts(library) == before
    assert changes(index(library)) == changes(view)
    saved = reset_selected(library, view, [ids["potato"], ids["crema"], ids["milk"]])
    reset_selected(library, view, [ids["mint"]], status=409)
    after = index(library)
    assert changes(after) == {"mint": ("added", "")}
    assert changes(after, OTHER) == changes(view, OTHER)
    assert after["recipe_servings"][URL]["servings"] == 8
    restored = {"potato": "11", "crema": "2 cups", "milk": "1 cup", "mint": "1 cup"}
    assert amounts(library) == restored
    reverse(library, saved)
    assert amounts(library) == before
    assert changes(index(library)) == changes(view)
    reverse(library, saved, "redo")
    assert amounts(library) == restored
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert edit.load_recipe_output(URL) == original


def test_reset_selected_meal_items_preserves_unselected_changes_in_same_category(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["potato", "onion", "garlic"])
        meal = dict(id="meal:first", recipe_url=URL, recipe_name="Soup", servings=4, items=[
            dict(id="potato", name="potato", quantity="3"),
            dict(id="onion", name="onion", quantity="1"),
            dict(id="garlic", name="garlic", quantity="2 cloves")])
        plans._save(dict(lists=[dict(id="current", name="Current", checked={}, contributions=[meal])]))
    ingredient(library, URL, "onion", "remove")
    ingredient(library, URL, "potato", "quantity", value="1")
    ingredient(library, URL, "garlic", "quantity", value="3 cloves")
    set_servings(library, URL, 8, version=index(library)["recipe_servings"][URL]["version"])
    view = index(library)
    ids = [c["id"] for c in view["recipe_servings"][URL]["changes"] if c["name"] != "garlic"]
    reset_selected(library, view, ids)
    assert changes(index(library)) == {"garlic": ("changed", "4 cloves")}
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        current, = plans.load_shopping_plans()["lists"]
        assert [i["quantity"] for i in current["contributions"][0]["items"]] == ["6", "2", "6 cloves"]
    reset_one(library, "garlic")
    assert not changes(index(library))


def test_category_reset_keeps_other_changes_and_has_one_undo(rules_app, library):
    change(library, dict(url=URL, action="add"), dict(url=OTHER, action="add"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        original = edit.load_recipe_output(URL)
    ingredient(library, OTHER, "potato", "quantity", value="3")
    set_servings(library, URL, 8)
    ingredient(library, URL, "potato", "remove")
    ingredient(library, URL, "potato", "add", value="2")
    ingredient(library, URL, "crema", "quantity", value="1 cup")
    ingredient(library, URL, "milk", "add", value="1/2 cup")
    ingredient(library, URL, "mint", "add", value="1 cup")
    view = index(library)
    before = amounts(library)
    assert before == {"potato": "5", "crema": "1 cup", "milk": "1 1/2 cups", "mint": "1 cup"}
    reset_category(library, "all", view=view, status=400)
    reset_category(library, "changed", view=view, selected="weekend", status=400)
    reset_category(library, "removed", view=view, status=409)
    assert amounts(library) == before
    saved = reset_category(library, "changed", view=view)
    reset_category(library, "added", view=view, status=409)
    restored = {"potato": "11", "crema": "2 cups", "milk": "1 1/2 cups", "mint": "1 cup"}
    assert amounts(library) == restored
    assert changes(index(library)) == {"milk": ("added", ""), "mint": ("added", "")}
    reverse(library, saved)
    assert amounts(library) == before
    assert changes(index(library)) == changes(view)
    reverse(library, saved, "redo")
    assert amounts(library) == restored
    reset_category(library, "added")
    assert amounts(library) == {"potato": "11", "crema": "2 cups", "milk": "1 cup"}
    final = index(library)
    assert not changes(final) and list(changes(final, OTHER)) == ["potato"]
    assert final["recipe_servings"][URL]["servings"] == 8
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert edit.load_recipe_output(URL) == original


def test_category_restores_scaled_removed_meal_items_without_touching_other_edits(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["potato", "onion", "garlic"])
        first = dict(id="meal:first", recipe_url=URL, recipe_name="Soup", servings=2, items=[
            dict(id="potato", name="potato", quantity="3"),
            dict(id="onion", name="onion", quantity="1")])
        second = dict(id="meal:second", recipe_url=URL, recipe_name="Soup", servings=2,
                      items=[dict(id="garlic", name="garlic", quantity="2 cloves")])
        weekend = dict(id="weekend", name="Weekend", contributions=[first], checked={})
        plans._save(dict(workspace=dict(list="weekend"), lists=[
            dict(id="current", name="Current", checked={}, contributions=[first, second]), weekend]))
    ingredient(library, URL, "onion", "remove")
    ingredient(library, URL, "garlic", "remove")
    ingredient(library, URL, "potato", "quantity", value="1")
    ingredient(library, URL, "mint", "add", value="1 cup")
    set_servings(library, URL, 8, version=index(library)["recipe_servings"][URL]["version"])
    saved = reset_category(library, "removed")
    assert changes(index(library)) == {"potato": ("changed", "6"), "mint": ("added", "")}
    assert library.get(WORKSPACE).json["active"] == "weekend"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        current, other = plans.load_shopping_plans()["lists"]
        assert other == weekend
        assert {i["name"]: i["quantity"] for c in current["contributions"] for i in c["items"]} == {
            "potato": "2", "onion": "2", "garlic": "4 cloves", "mint": "2 cups"}
    reverse(library, saved)
    assert set(changes(index(library))) == {"potato", "mint", "onion", "garlic"}
    reset_category(library, "added")
    assert set(changes(index(library))) == {"potato", "onion", "garlic"}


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


def test_reset_added_when_only_additions_remain_can_be_undone(library):
    change(library, dict(url=URL, action="add"), dict(url=OTHER, action="add"))
    ingredient(library, URL, "mint", "add", value="1 cup")
    ingredient(library, URL, "milk", "add", value="1 cup")
    ingredient(library, URL, "potato", "remove")
    ingredient(library, URL, "crema", "remove")
    view = index(library)
    saved = reset_category(library, "added", view=view)
    assert URL not in index(library)["recipe_servings"]
    assert amounts(library) == {"potato": "4", "milk": "1 cup"}
    reverse(library, saved)
    assert changes(index(library)) == changes(view)
    assert amounts(library) == {"potato": "4", "milk": "2 cups", "mint": "1 cup"}
