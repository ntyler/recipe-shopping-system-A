from flask import session

from PushShoppingList.services import meal_plan_shopping_service as plans, shopping_list_service as shopping
from PushShoppingList.services.recipe_edit_service import (
    load_recipe_ingredients, save_recipe_url_quantity, sync_saved_recipe_with_shopping_list,
    update_recipe_ingredient_record, update_recipe_quantity,
)
from test_recipe_save_backend import editable_payload
from test_cart_recipe_removal import (CART, OTHER, URL, WORKSPACE, amounts, change, edit, library, recipe_client,
                                      remove, reverse, reviewed, rules_app)


def set_servings(client, url, target, *, version=None, selected="current", field="servings", status=200):
    cart = client.get(WORKSPACE).json
    if version is None:
        version = cart["recipe_servings"][url]["version"]
    body = dict(action="recipe_servings", url=url, list=selected, version=version)
    body[field] = target
    result = client.post(WORKSPACE, json=body, headers={"X-CSRF-Token": cart["csrf"]})
    assert result.status_code == status, result.json
    return result


def test_servings_rescale_only_the_selected_recipe_and_support_history(rules_app, library):
    change(library, dict(url=URL, action="add", quantity=2), dict(url=OTHER, action="add"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        original = edit.load_recipe_output(URL)
    initial = amounts(library)
    info = library.get(WORKSPACE).json["recipe_servings"]
    assert info[URL]["servings"] == 8 and info[OTHER]["servings"] == 6
    saved = set_servings(library, URL, 3)
    updated = amounts(library)
    assert updated["potato"] == "7" and updated["milk"] == "1 cup"
    assert library.get(CART).json["recipes"][URL]["quantity"] == 0.75
    assert library.get(WORKSPACE).json["recipe_servings"][URL]["servings"] == 3
    set_servings(library, URL, 9, version=info[URL]["version"], status=409)
    reverse(library, saved)
    assert amounts(library) == initial
    reverse(library, saved, "redo")
    assert amounts(library) == updated
    set_servings(library, URL, 4)
    assert amounts(library)["potato"] == "8"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert edit.load_recipe_output(URL) == original


def test_mixed_cart_and_multiple_planned_servings_preserve_manual_and_saved_sources(rules_app, library):
    change(library, dict(url=URL, action="add"), dict(url=OTHER, action="add"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        meal = dict(id="meal:one", recipe_url=URL, recipe_name="Soup", servings=2, items=[
            dict(id="potato", name="potato", quantity="2", quantity_parts=[
                dict(ingredient="potato", value="2", unit="", quantity="2", preparation="sliced")]),
            dict(id="crema", name="crema", quantity="1/2 cup")])
        manual = dict(id="extra", recipe_url="", recipe_name="Added by you", added_by_user=True,
                      items=[dict(id="potato", name="potato", quantity="3")])
        other = dict(id="weekend", name="Weekend", contributions=[meal], checked={})
        plans._save(dict(lists=[dict(id="current", name="Current", checked={}, contributions=[
            meal, dict(meal, id="meal:two"), manual]), other]))
    assert library.get(WORKSPACE).json["recipe_servings"][URL]["servings"] == 8
    assert amounts(library)["potato"] == "15"
    saved = set_servings(library, URL, 4)
    assert amounts(library) == {"potato": "11", "crema": "1 cup", "milk": "1 cup"}
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        current, weekend = plans.load_shopping_plans()["lists"]
        first, second, extra = current["contributions"]
        assert first["servings"] == second["servings"] == 1
        assert first["items"][0]["quantity_parts"][0]["value"] == "1"
        assert first["items"][0]["quantity_parts"][0]["preparation"] == "sliced"
        assert extra == manual and weekend == other
    reverse(library, saved)
    assert amounts(library)["potato"] == "15"
    assert library.get(WORKSPACE).json["recipe_servings"][URL]["servings"] == 8


def test_plan_only_servings_from_saved_view_and_exact_fractions(rules_app, library):
    url = "https://example.com/planned"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["flour", "salt"])
        meal = dict(id="meal:first", recipe_url=url, recipe_name="Bread", servings=3, items=[
            dict(id="flour", name="flour", quantity="1 cup"),
            dict(id="salt", name="salt", quantity="to taste", amount_unspecified=True)])
        plans._save(dict(workspace=dict(list="weekend"), lists=[
            dict(id="current", name="Current", checked={}, contributions=[meal]),
            dict(id="weekend", name="Weekend", checked={}, contributions=[])]))
    for servings, expected in [(1, "1/3 cup"), (4.5, "1 1/2 cups"), (3, "1 cup")]:
        index = library.post(WORKSPACE, json=dict(action="selection_index", list="current"),
                             headers={"X-CSRF-Token": library.get(WORKSPACE).json["csrf"]}).json
        set_servings(library, url, servings, version=index["recipe_servings"][url]["version"])
        assert library.get(WORKSPACE).json["active"] == "weekend"
        with rules_app.test_request_context("/"):
            session["user_id"] = "user-a"
            entry = plans.load_shopping_plans()["lists"][0]["contributions"][0]
            assert entry["servings"] == servings
            assert entry["items"][0]["quantity"] == expected
            assert entry["items"][1] == meal["items"][1]


def test_invalid_or_missing_servings_cannot_overwrite_quantities(rules_app, library):
    change(library, dict(url=URL, action="add"))
    before = amounts(library)
    for invalid in [None, 0, -2, True, "Infinity", "NaN", "not a number", 5000]:
        set_servings(library, URL, invalid, status=400)
    set_servings(library, URL, 3, selected="weekend", status=400)
    assert amounts(library) == before
    version = library.get(WORKSPACE).json["recipe_servings"][URL]["version"]
    remove(library, URL, remove(library, URL).json["token"])
    set_servings(library, URL, 2, version=version, status=409)
    assert not amounts(library)


def test_unconfirmed_yield_uses_scale_without_inventing_servings(rules_app, library):
    url = "https://example.com/dish3"
    change(library, dict(url=url, action="add"))
    assert library.get(WORKSPACE).json["recipe_servings"][url]["servings"] is None
    set_servings(library, url, 2, field="scale")
    assert amounts(library)["potato"] == "8"
    assert library.get(WORKSPACE).json["recipe_servings"][url]["scale"] == 2


def test_preview_keeps_its_own_quantities_and_does_not_readd_removed_lines(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        draft = edit.load_recipe_output(URL)
        draft["ingredients"][0]["quantity"] = "6"
    result = library.post("/api/recipe_preview/shopping-list", json={
        "url": URL, "recipe": draft, "options": {"scale": 2}})
    assert result.status_code == 200, result.json
    assert amounts(library)["potato"] == "12"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["potato"])
    set_servings(library, URL, 2)
    assert amounts(library) == {"potato": "3"}
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert edit.load_recipe_output(URL)["ingredients"][0]["quantity"] == "4"


def test_cart_follows_saved_edit_then_servings_then_removal(rules_app, library, monkeypatch):
    # Restore the editor callbacks stubbed by the shared recipe-save fixture.
    for callback in (load_recipe_ingredients, save_recipe_url_quantity, sync_saved_recipe_with_shopping_list,
                     update_recipe_ingredient_record, update_recipe_quantity):
        monkeypatch.setattr(edit, callback.__name__, callback)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["soap"])
    change(library, dict(url=URL, action="add"), dict(url=OTHER, action="add"))

    def check_cart(expected):
        rows = library.get(WORKSPACE).json["rows"]
        assert len(rows) == len(expected) + 1
        assert sum(row["name"] == "soap" for row in rows) == 1
        assert {row["name"]: row["amount"] for row in rows if row["name"] != "soap"} == expected

    check_cart({"potato": "8", "crema": "1 cup", "milk": "1 cup"})
    payload = editable_payload(URL, ingredients=[
        dict(ingredient="potatoes", quantity="3", unit="piece"),
        dict(ingredient="carrots", quantity="2", unit="piece"),
    ])
    del payload["quantity"]
    saved = library.post("/api/recipe", json=dict(original_url=URL, recipe=payload))
    assert saved.status_code == 200 and saved.json["ok"], saved.json
    assert saved.headers.get("X-Recipe-Shopping-Changed") == "1", saved.json.get("warnings")
    check_cart({"potato": "7", "carrot": "2", "milk": "1 cup"})
    set_servings(library, URL, 8)
    check_cart({"potato": "10", "carrot": "4", "milk": "1 cup"})
    review = remove(library, URL)
    remove(library, URL, review.json["token"])
    check_cart({"potato": "4", "milk": "1 cup"})
    assert URL not in library.get(WORKSPACE).json["recipe_servings"]
    recipe = library.get("/api/recipe", query_string={"url": URL}).json["recipe"]
    assert recipe["ingredients"][0]["quantity"] == "3"
    assert recipe["servings"] == "4"


def test_mixed_butter_recalculates_on_recipe_edit_servings_and_removal(rules_app, library, monkeypatch):
    for callback in (load_recipe_ingredients, save_recipe_url_quantity, sync_saved_recipe_with_shopping_list,
                     update_recipe_ingredient_record, update_recipe_quantity):
        monkeypatch.setattr(edit, callback.__name__, callback)
    name = "unsalted butter"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        for url, amount, unit in [(URL, "1/2", "cup"), (OTHER, "175", "gram")]:
            recipe = edit.load_recipe_output(url)
            edit.save_recipe_output(url, dict(recipe, ingredients=[
                dict(ingredient=name, quantity=amount, unit=unit, preparation="softened")]))
    change(library, dict(url=URL, action="add"), dict(url=OTHER, action="add"))

    def check(expected, count=2):
        butter, = library.get(WORKSPACE).json["rows"]
        assert butter["name"] == name and len(butter["sources"]) == count
        assert butter["primary"]["display"] == expected
        # The compact workspace returns the requirement. The full list also applies pantry stock.
        from PushShoppingList.services.shopping_workspace import full_list_rows
        with rules_app.test_request_context("/"):
            session["user_id"] = "user-a"
            full, = full_list_rows(shopping.load_items(), {})
            assert full["pantry"]["buy"] == expected

    check("≈ 288 g")
    payload = editable_payload(URL, ingredients=[dict(ingredient=name, quantity="1", unit="cup")])
    del payload["quantity"]
    result = library.post("/api/recipe", json=dict(original_url=URL, recipe=payload))
    assert result.status_code == 200 and result.json["ok"], result.json
    check("≈ 401 g")
    set_servings(library, URL, 8)
    check("≈ 627 g")
    removed = remove(library, URL, remove(library, URL).json["token"])
    check("175 g", 1)
    reverse(library, removed)
    check("≈ 627 g")
