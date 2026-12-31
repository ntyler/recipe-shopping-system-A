import json
from datetime import datetime, timezone
from pathlib import Path
from flask import session

from PushShoppingList.services import recipe_ingredient_service as ingredients
from PushShoppingList.services import recipe_edit_service as edit
from PushShoppingList.services import meal_plan_shopping_service as plans
from PushShoppingList.services import pantry_service as pantry
from PushShoppingList.services import recipe_url_service as urls
from PushShoppingList.services import shopping_list_service as shopping
from PushShoppingList.services import shopping_workspace
from PushShoppingList.services.recipe_preview_history_service import reverse_shopping_action
from test_recipe_library_servings import library, recipe_client, reviewed, rules_app, URL
from test_ingredient_image_lightbox import run_browser
from test_recipe_library_index import cards as library_cards


CART = "/api/recipe-library/cart"
OTHER = "https://example.com/dish1"


def change(client, *recipes):
    payload = dict(recipes=recipes)
    response = client.post(CART + "/review", json=payload)
    assert response.status_code == 200, response.get_json()
    payload["token"] = response.get_json()["token"]
    saved = client.post(CART + "/apply", json=payload)
    assert saved.status_code == 200, saved.get_json()
    return saved.get_json()


def test_cart_review_add_adjust_remove_and_history(rules_app, library):
    requests = [dict(url=URL, action="add", quantity=2), dict(url=OTHER, action="add")]
    response = library.post(CART + "/review", json=dict(recipes=requests))
    assert response.status_code == 200, response.get_json()
    review = response.get_json()
    assert review["added"] == 3
    assert {line["name"] for line in review["lines"]} == {"potato", "crema", "milk"}
    assert next(line for line in review["lines"] if line["name"] == "potato")["need"].startswith("12")
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert not shopping.load_items()
        original = edit.load_recipe_output_metadata(URL)
    added = change(library, *requests)
    assert library.post(CART + "/apply", json=dict(recipes=requests, token=review["token"])).status_code == 409
    assert library.get(CART).get_json()["recipes"][URL]["direct"]
    adjusted = change(library, dict(url=URL, action="adjust", quantity=0.5))
    assert adjusted["changes"][0]["servings"] == "2 servings"
    removed = change(library, dict(url=URL, action="remove"))
    assert not library.get(CART).get_json()["recipes"][URL]["direct"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert set(shopping.load_items()) == {"potato", "milk"}
        assert URL in urls.load_recipe_urls()
        assert edit.load_recipe_output_metadata(URL) == original
        for operation in [removed, adjusted, added]:
            reverse_shopping_action(dict(operation_id=operation["operation_id"], direction="undo"))
        assert shopping.load_items() == []
        reverse_shopping_action(dict(operation_id=added["operation_id"], direction="redo"))
        assert set(shopping.load_items()) == {"potato", "milk", "crema"}


def test_plain_manual_line_survives_removing_two_overlapping_recipes(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["potato", "crema (extra)"])
    change(library, dict(url=URL, action="add"))
    change(library, dict(url=OTHER, action="add"))
    change(library, dict(url=URL, action="remove"))
    change(library, dict(url=OTHER, action="remove"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert shopping.load_items() == ["potato", "crema (extra)"]


def test_cleared_recipe_does_not_return_with_a_shared_ingredient(rules_app, library):
    change(library, dict(url=URL, action="add"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items([])
    projection = change(library, dict(url=OTHER, action="add"))
    assert next(line for line in projection["lines"] if line["name"] == "potato")["need"] == "4"
    assert not library.get(CART).get_json()["recipes"][URL]["direct"]


def test_cart_scope_and_stale_review(rules_app, library):
    request = dict(recipes=[dict(url=URL, action="add")])
    review = library.post(CART + "/review", json=request).get_json()
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.add_items(["bread"])
    assert library.post(CART + "/apply", json=dict(request, token=review["token"])).status_code == 409
    with library.session_transaction() as user:
        user["user_id"] = "user-b"
    assert library.post(CART + "/review", json=request).status_code == 404
    assert not library.get(CART).get_json()["recipes"]


def test_direct_remove_keeps_manual_and_planned_contributions(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["potato", "crema"])
        manual = dict(id="by-hand", recipe_url="", recipe_name="Added by you", added_by_user=True,
                      items=[dict(id="extra", name="crema", quantity="1 cup")])
        meal = dict(id="dinner", recipe_url=URL, recipe_name="Papas", servings=1,
                    items=[dict(id="planned", name="potato", quantity="2")])
        document = dict(lists=[dict(id="current", name="Current", checked={}, contributions=[manual, meal])])
        plans._save(document)
    status = library.get(CART).get_json()["recipes"][URL]
    assert status["planned"] and not status["direct"]
    projection = change(library, dict(url=URL, action="add"))
    assert {line["name"]:line["need"] for line in projection["lines"]} == {"potato":"6", "crema":"2 cups"}
    potato = next(line for line in projection["lines"] if line["name"] == "potato")
    assert {s["planned"] for s in potato["sources"]} == {True, False}
    crema = next(line for line in projection["lines"] if line["name"] == "crema")
    assert [s["quantity"] for s in crema["sources"]] == ["1 cup"]
    change(library, dict(url=URL, action="remove"))
    status = library.get(CART).get_json()["recipes"][URL]
    assert status["planned"] and not status["direct"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert shopping.load_items() == ["potato", "crema"]
        assert plans.load_shopping_plans() == document


def test_library_includes_older_cookbook_entries_without_registration(rules_app, library):
    from PushShoppingList.services.openai_usage_service import record_app_activity
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        urls.remove_recipe_url(URL)
        event = record_app_activity("recipe-import", metadata={"recipeUrl": URL})
    collection = library_cards(library.get("/recipes"))
    assert len(collection) == 14
    assert next(card for card in collection if card["url"] == URL)["imported"] == event["createdAt"]
    cards = library.get("/sections/current-recipes?view=cards").get_json()["cards"]
    assert len(cards) == 14
    assert next(card for card in cards if card["url"] == URL)["book"] == "Pisco Mar"
    order = library.post("/api/recipe_urls/reorder", json={"urls": [URL, OTHER]}).get_json()["urls"]
    assert order[0] == URL
    assert not library.get(CART).get_json()["recipes"][URL]["direct"]
    change(library, dict(url=URL, action="add"))
    assert library.get(CART).get_json()["recipes"][URL]["direct"]


def test_library_cart_browser(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        data = ingredients.load_recipe_ingredients()
        data[urls.normalize_recipe_url_key(OTHER)]["library_imported_at"] = datetime.now(timezone.utc).isoformat()
        ingredients.save_recipe_ingredients(data)
        # Exercise uncertain units, covered stock and ordinary purchases in one dialog.
        url = "https://example.com/dish5"
        urls.save_recipe_url_name(url, "Vuelve a la Vida")
        edit.save_recipe_output(url, dict(edit.load_recipe_output_metadata(url),
            recipe_title="Vuelve a la Vida", display_name="Vuelve a la Vida", servings="8 servings",
            cover_image={"url": "/static/images/ai-pantry-home-hero.png"},
            ingredients=[
                dict(ingredient="Onion", quantity="1/4", unit="cup"),
                dict(ingredient="Shrimp", quantity="4", unit="ounce"),
                dict(ingredient="Calamari rings", quantity="4", unit="ounce"),
                dict(ingredient="Lemon juice", quantity="1", unit="cup"),
                dict(ingredient="Fresh orange juice", quantity="2", unit="cup"),
                dict(ingredient="Salt", quantity="1", unit="teaspoon"),
            ]))
        pantry.save_pantry_inventory(dict(items=[
            pantry.normalize_pantry_item(dict(ingredient_name=name, quantity=2, unit=unit))
            for name, unit in [("onion","each"), ("shrimp","cup"), ("calamari rings","each"), ("salt","tablespoon")]
        ]))
    cookie = library.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "recipe_library_cart.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []


def test_inline_quantity_review_apply_and_history(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        # The recipe needs cups, while the pantry counts packages.
        pantry.save_pantry_inventory(dict(items=[
            pantry.normalize_pantry_item(dict(ingredient_name="crema", quantity=2, unit="each"))
        ]))
        original = edit.load_recipe_output_metadata(URL)
    recipe = dict(url=URL, action="add")
    preview = library.post(CART + "/review", json=dict(recipes=[recipe])).json
    row = next(line for line in preview["lines"] if line["name"] == "crema")
    assert row["edit"]["value"] == "1 cup"
    headers = {"X-CSRF-Token": preview["quantity_csrf"]}
    change_total = dict(id=row["edit"]["id"], version=row["edit"]["version"], entry="1 1/2 cups")
    body = dict(recipes=[recipe], quantity_changes=[change_total])
    assert library.post(CART + "/review", json=body).status_code == 403
    proposed = library.post(CART + "/review", json=body, headers=headers).json
    assert next(line for line in proposed["lines"] if line["name"] == "crema")["buy"] == "1½ cups"
    assert not library.get(CART, query_string=dict(recipe_url=URL)).json["lines"]
    saved = library.post(CART + "/apply", json=dict(body, token=proposed["token"]), headers=headers).json
    assert saved["ok"]
    details = library.get(CART, query_string=dict(recipe_url=URL)).json
    crema = next(line for line in details["lines"] if line["name"] == "crema")
    assert crema["buy"] == "1½ cups" and crema["edit"]["confirmed"]
    assert crema["sources"][0]["quantity"] == "1 cup"
    body["recipes"] = [dict(url=URL, action="quantities")]
    assert library.post(CART + "/review", json=body, headers=headers).status_code == 409
    change_total.update(version=crema["edit"]["version"], entry="0 cups")
    assert library.post(CART + "/review", json=body, headers=headers).status_code == 400
    change_total.update(entry="2 cups")
    preview = library.post(CART + "/review", json=body, headers=headers).json
    changed = library.post(CART + "/apply", json=dict(body, token=preview["token"]), headers=headers).json

    def total():
        return plans.load_shopping_plans()["quantity_decisions"]["current"][change_total["id"]]["primary"]["display"]

    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert total() == "2 cups"
        assert edit.load_recipe_output_metadata(URL) == original
        reverse_shopping_action(dict(operation_id=changed["operation_id"], direction="undo"))
        assert total() == "1½ cups"
        reverse_shopping_action(dict(operation_id=saved["operation_id"], direction="undo"))
        assert not shopping.load_items()
        assert not plans.load_shopping_plans()["quantity_decisions"]["current"]
        reverse_shopping_action(dict(operation_id=saved["operation_id"], direction="redo"))
        assert total() == "1½ cups"


def test_inline_missing_total_uses_matching_stock_and_updates_list(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        edit.save_recipe_output(URL, dict(edit.load_recipe_output_metadata(URL),
                                         ingredients=[dict(ingredient="milk")]))
        pantry.save_pantry_inventory(dict(items=[
            pantry.normalize_pantry_item(dict(ingredient_name="milk", quantity=1, unit="cup"))
        ]))
    change(library, dict(url=URL, action="add"))
    details = library.get(CART, query_string=dict(recipe_url=URL)).json
    milk, = details["lines"]
    assert not milk["buy"] and milk["edit"]["value"] == ""
    headers = {"X-CSRF-Token": details["quantity_csrf"]}
    change_total = dict(id=milk["edit"]["id"], version=milk["edit"]["version"], entry="3 cups")
    body = dict(recipes=[dict(url=URL, action="quantities")], quantity_changes=[change_total])
    proposal = library.post(CART + "/review", json=body, headers=headers).json
    assert proposal["lines"][0]["buy"] == "2 cups"
    saved = library.post(CART + "/apply", json=dict(body, token=proposal["token"]), headers=headers)
    assert saved.status_code == 200, saved.json
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        row, = shopping_workspace.full_list_rows(shopping.load_items(), {})
        assert row["primary"]["display"] == "3 cups"
        assert row["pantry"]["buy"] == "2 cups"
        assert row["pantry"]["have"] == "1 cup"


def test_inline_edits_move_purchases_and_covered_items_together(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        edit.save_recipe_output(URL, dict(edit.load_recipe_output_metadata(URL), ingredients=[
            dict(ingredient="milk", quantity="3", unit="cup"),
            dict(ingredient="butter", quantity="4", unit="ounce"),
        ]))
        pantry.save_pantry_inventory(dict(items=[
            pantry.normalize_pantry_item(dict(ingredient_name="milk", quantity=1, unit="cup")),
            pantry.normalize_pantry_item(dict(ingredient_name="butter", quantity=6, unit="ounce")),
        ]))
    change(library, dict(url=URL, action="add"))

    def details():
        return library.get(CART, query_string=dict(recipe_url=URL)).json

    def lines(data):
        return {row["name"]: row for row in data["lines"]}

    original = details()
    rows = lines(original)
    assert rows["milk"]["buy"] == "2 cups" and rows["milk"]["edit"]["value"] == "3 cups"
    assert rows["butter"]["covered"] and rows["butter"]["edit"]["value"] == "4 oz"
    headers = {"X-CSRF-Token": original["quantity_csrf"]}
    edits = [dict(id=row["edit"]["id"], version=row["edit"]["version"], entry=entry)
             for row, entry in [(rows["milk"], "1 cup"), (rows["butter"], "8 oz")]]
    body = dict(recipes=[dict(url=URL, action="quantities")], quantity_changes=edits)
    proposal = library.post(CART + "/review", json=body, headers=headers).json
    assert lines(proposal)["milk"]["covered"] and lines(proposal)["butter"]["buy"] == "2 oz"
    assert lines(details()) == rows
    saved = library.post(CART + "/apply", json=dict(body, token=proposal["token"]), headers=headers).json
    updated = lines(details())
    assert updated["milk"]["covered"] and updated["butter"]["buy"] == "2 oz"
    assert updated["milk"]["sources"] == rows["milk"]["sources"]
    assert updated["butter"]["sources"] == rows["butter"]["sources"]
    assert library.post(CART + "/review", json=body, headers=headers).status_code == 409
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        reverse_shopping_action(dict(operation_id=saved["operation_id"], direction="undo"))
    assert lines(details()) == rows


def test_inline_shared_total_keeps_meal_plan_contributions(rules_app, library):
    contributions = [
        dict(id="dinner", recipe_url=URL, recipe_name="Papas", servings=1,
             items=[dict(id="planned", name="potato", quantity="2")]),
        dict(id="lunch", recipe_url=OTHER, recipe_name="Lunch", servings=1,
             items=[dict(id="second", name="potato", quantity="3")]),
    ]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["potato"])
        plans._save(dict(lists=[dict(id="current", name="Current", checked={}, contributions=contributions)]))
        pantry.save_pantry_inventory(dict(items=[
            pantry.normalize_pantry_item(dict(ingredient_name="potato", quantity=1, unit="cup"))
        ]))
    details = library.get(CART, query_string=dict(recipe_url=URL)).json
    potato, = details["lines"]
    assert potato["sources"] == [dict(planned=True, quantity="2")]
    assert potato["edit"]["shared"] and potato["edit"]["value"].startswith("5")
    headers = {"X-CSRF-Token": details["quantity_csrf"]}
    total = dict(id=potato["edit"]["id"], version=potato["edit"]["version"], entry=potato["edit"]["value"])
    body = dict(recipes=[dict(url=URL, action="quantities")], quantity_changes=[total])
    proposal = library.post(CART + "/review", json=body, headers=headers).json
    assert proposal["lines"][0]["buy"].startswith("5")
    saved = library.post(CART + "/apply", json=dict(body, token=proposal["token"]), headers=headers)
    assert saved.status_code == 200, saved.json
    for url in (URL, OTHER):
        details = library.get(CART, query_string=dict(recipe_url=url)).json
        assert details["cart"]["planned"] and not details["cart"]["direct"]
        assert details["lines"][0]["edit"]["confirmed"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert plans.load_shopping_plans()["lists"][0]["contributions"] == contributions


def test_inline_ingredient_changes_staged_shared_scaled_and_reversible(rules_app, library):
    change(library, dict(url=URL, action="add"), dict(url=OTHER, action="add"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        original = edit.load_recipe_output(URL)

    def cart(url=URL):
        return library.get(CART, query_string=dict(recipe_url=url)).json

    def items(url=URL):
        return {row["name"]: row["need"] for row in cart(url)["lines"]}

    initial = cart()
    headers = {"X-CSRF-Token": initial["quantity_csrf"]}
    potato = next(row["edit"] for row in initial["lines"] if row["name"] == "potato")
    changes = [dict(operation="remove", id=potato["id"], version=potato["version"]),
               dict(operation="add", name="mint", value="1/2 cup"),
               dict(operation="add", name="milk", value="2 cups")]
    body = dict(recipes=[dict(url=URL, action="quantities")], ingredient_changes=changes)
    assert library.post(CART + "/review", json=body).status_code == 403
    result = library.post(CART + "/review", json=body, headers=headers)
    assert result.status_code == 200, result.json
    assert len(result.json["added_ingredients"]) == 2
    assert items() == {"potato": "8", "crema": "1 cup"}
    assert items(OTHER) == {"potato": "8", "milk": "1 cup"}
    saved = library.post(CART + "/apply", json=dict(body, token=result.json["token"]), headers=headers)
    assert saved.status_code == 200, saved.json
    assert items() == {"mint": "½ cup", "milk": "3 cups", "crema": "1 cup"}
    assert items(OTHER) == {"potato": "4", "milk": "3 cups"}
    assert library.post(CART + "/review", json=body, headers=headers).status_code in (400, 409)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        reverse_shopping_action(dict(operation_id=saved.json["operation_id"], direction="undo"))
    assert items() == {"potato": "8", "crema": "1 cup"}
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        reverse_shopping_action(dict(operation_id=saved.json["operation_id"], direction="redo"))
    change(library, dict(url=URL, action="adjust", quantity=2))
    assert items() == {"mint": "1 cup", "milk": "5 cups", "crema": "2 cups"}
    change(library, dict(url=URL, action="remove"))
    assert items(OTHER) == {"potato": "4", "milk": "1 cup"}
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert "mint" not in shopping.load_items()
        assert edit.load_recipe_output(URL) == original


def test_ingredient_changes_on_first_add_keep_saved_recipe_and_confirmations(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        original = edit.load_recipe_output(URL)
    recipe = dict(url=URL, action="add", quantity=2)
    preview = library.post(CART + "/review", json=dict(recipes=[recipe])).json
    headers = {"X-CSRF-Token": preview["quantity_csrf"]}
    rows = {row["name"]: row["edit"] for row in preview["lines"]}
    remove = dict(operation="remove", id=rows["crema"]["id"], version=rows["crema"]["version"])
    add = dict(operation="add", name="mint", value="1/2 cup")
    body = dict(recipes=[recipe], ingredient_changes=[remove, add])
    for invalid in [dict(add, name="potatoes"), dict(add, value="0"), dict(add, name="=== BAD ===")]:
        assert library.post(CART + "/review", json=dict(body, ingredient_changes=[invalid]), headers=headers).status_code == 400
    assert library.post(CART + "/review", json=dict(body, ingredient_changes=[dict(remove, version="old")]),
                        headers=headers).status_code == 409
    proposal = library.post(CART + "/review", json=body, headers=headers)
    assert proposal.status_code == 200, proposal.json
    added = next(row["edit"] for row in proposal.json["lines"] if row["name"] == "mint")
    body["quantity_changes"] = [dict(id=added["id"], version=added["version"], entry="1 cup")]
    proposal = library.post(CART + "/review", json=body, headers=headers)
    assert proposal.status_code == 200, proposal.json
    assert not library.get(CART, query_string=dict(recipe_url=URL)).json["lines"]
    result = library.post(CART + "/apply", json=dict(body, token=proposal.json["token"]), headers=headers)
    assert result.status_code == 200, result.json
    details = library.get(CART, query_string=dict(recipe_url=URL)).json
    assert {row["name"]: row["need"] for row in details["lines"]} == {"potato": "8", "mint": "1 cup"}
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert edit.load_recipe_output(URL) == original
        reverse_shopping_action(dict(operation_id=result.json["operation_id"], direction="undo"))
        assert not shopping.load_items()
        reverse_shopping_action(dict(operation_id=result.json["operation_id"], direction="redo"))
        assert "mint" in shopping.load_items()
        assert "crema" not in shopping.load_items()


def test_ingredient_changes_current_plan_only_and_last_ingredient(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["potato"])
        meal = dict(id="meal:first", recipe_url=URL, recipe_name="Soup", servings=2,
                    items=[dict(id="potato", name="potato", quantity="2")])
        weekend = dict(id="weekend", name="Weekend", contributions=[meal], checked={})
        plans._save(dict(workspace=dict(list="weekend"), lists=[
            dict(id="current", name="Current", checked={}, contributions=[meal]), weekend]))

    def replace(additions):
        details = library.get(CART, query_string=dict(recipe_url=URL)).json
        assert details["cart"]["planned"] and not details["cart"]["direct"]
        item = details["lines"][0]["edit"]
        headers = {"X-CSRF-Token": details["quantity_csrf"]}
        changes = [dict(operation="remove", id=item["id"], version=item["version"]), *additions]
        body = dict(recipes=[dict(url=URL, action="quantities")], ingredient_changes=changes)
        preview = library.post(CART + "/review", json=body, headers=headers)
        assert preview.status_code == 200, preview.json
        saved = library.post(CART + "/apply", json=dict(body, token=preview.json["token"]), headers=headers)
        assert saved.status_code == 200, saved.json
        return saved.json["operation_id"]

    operation = replace([dict(operation="add", name="mint", value="1 cup")])
    last = replace([])
    assert not library.get(CART, query_string=dict(recipe_url=URL)).json["lines"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert not shopping.load_items()
        assert plans.load_shopping_plans()["lists"][1] == weekend
        for op in (last, operation):
            reverse_shopping_action(dict(operation_id=op, direction="undo"))
        assert shopping.load_items() == ["potato"]
        assert plans.load_shopping_plans()["lists"][0]["contributions"] == [meal]
