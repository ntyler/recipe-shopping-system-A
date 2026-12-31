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

