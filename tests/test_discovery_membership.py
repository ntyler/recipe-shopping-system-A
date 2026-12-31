"""Discover uses the saved library's calendar, ingredient ledger and cart history."""
import json
from pathlib import Path

from flask import session

from PushShoppingList.services import pantry_service as pantry, shopping_list_service as shopping
from PushShoppingList.services import recipe_edit_service as editor
from test_cookbook_membership import URLS, collection, library, recipe_client, reviewed, rules_app, scheduled_library
from test_ingredient_image_lightbox import run_browser
from test_ingredient_options import buttermilk_requirement
from test_recipe_discovery import studio, submit, BASE
from test_recipe_library_cart import CART, URL, change, reverse_shopping_action


def test_discover_membership_lookup(collection):
    api = "/api/discovery/membership?viewer_user_id="
    data = {"urls": URLS}
    assert collection.post(api + "user-b", json=data).status_code == 403
    assert collection.post(api + "user-a", json={"urls": URLS * 5}).status_code == 400
    response = collection.post(api + "user-a", json=data)
    assert response.cache_control.no_store
    states = response.json["recipes"]
    for i, url in enumerate(URLS):
        assert states[url]["cart"]["direct"] == (i == 2)
        assert states[url]["cart"]["planned"] == (i == 1)
        assert bool(states[url]["meal_plan"]) == (i < 2)
    recheck = collection.post(BASE, json=dict(action="local", only_urls=[URLS[1], "https://example.com/unknown"]))
    assert [idea["saved_url"] for idea in recheck.json["ideas"]] == [URLS[1]]
    assert collection.post(BASE, json=dict(action="local", only_urls="bad")).status_code == 400


def test_discovery_choices_scale_and_history(library, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        lots = [pantry.normalize_pantry_item(dict(ingredient_name=n, quantity=v, unit=u))
                for n, v, u in (("potato", 9, "each"), ("crema", 8, "tablespoon"))]
        pantry.save_pantry_inventory(dict(items=lots))
        original = editor.load_recipe_output_metadata(URL)
    add = dict(url=URL, action="add", quantity=2, ingredient_mode="auto")
    added = change(library, add)
    assert added["ingredient_mode"] == "missing", added
    assert added["selected_items"] == ["crema"], added
    assert len(added["lines"]) == 1
    line = added["lines"][0]
    assert line["need"] == "2 cups" and line["buy"] == "1½ cups", line
    # Discovery must still assess the whole recipe when just crema is in the cart.
    saved = library.post(BASE, json=dict(action="local", only_urls=[URL])).json["ideas"][0]
    assert saved["total"] == 2
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert shopping.load_items() == ["crema"]
        assert editor.load_recipe_output_metadata(URL) == original
        assert float(pantry.load_pantry_inventory()["items"][0]["quantity"]) == 9
        reverse_shopping_action(dict(operation_id=added["operation_id"], direction="undo"))
        assert not shopping.load_items()
        reverse_shopping_action(dict(operation_id=added["operation_id"], direction="redo"))
        assert shopping.load_items() == ["crema"]
    change(library, dict(url=URL, action="adjust", quantity=3))
    assert len(library.get(CART, query_string=dict(recipe_url=URL)).json["lines"]) == 1
    change(library, dict(url=URL, action="remove"))
    selected = dict(add, ingredient_mode="selected", selected_items=["potato"])
    assert library.post(CART + "/review", json=dict(recipes=[dict(selected, selected_items=["other"])])).status_code == 409
    assert change(library, selected)["added"] == 1
    change(library, dict(url=URL, action="remove"))
    assert change(library, dict(add, ingredient_mode="all"))["added"] == 2


def test_discovery_empty_selection_and_stale_pantry(library, rules_app):
    add = dict(url=URL, action="add", ingredient_mode="missing")
    body = dict(recipes=[add])
    token = library.post(CART + "/review", json=body).json["token"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        pantry.save_pantry_inventory(dict(items=[
            pantry.normalize_pantry_item(dict(ingredient_name="potato", quantity=5, unit="each")),
            pantry.normalize_pantry_item(dict(ingredient_name="crema", quantity=2, unit="cup"))
        ]))
    assert library.post(CART + "/apply", json=dict(body, token=token)).status_code == 409
    assert library.post(CART + "/review", json=body).json["selected_items"] == []
    assert not library.get(CART).json["recipes"][URL]["direct"]


def test_discovery_bundle_and_uncertain_amounts(library, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        raw = editor.load_recipe_output_metadata(URL)
        editor.save_recipe_output(URL, dict(raw, ingredients=[buttermilk_requirement(), {"ingredient": "salt"}]))
        shopping.save_recipe_option_selections(URL, {"ingredient-buttermilk": "milk-lemon"})
        pantry.save_pantry_inventory(dict(items=[
            pantry.normalize_pantry_item(dict(ingredient_name="milk", quantity=1, unit="cup"))
        ]))
    add = dict(url=URL, action="add", ingredient_mode="auto")
    response = library.post(CART + "/review", json=dict(recipes=[add])).json
    assert response["ingredient_mode"] == "all"
    options = {row["key"]: row for row in response["options"]}
    assert options["salt"]["check"] and options["milk"]["enough"]
    result = change(library, dict(add, ingredient_mode="missing"))
    assert result["selected_items"] == ["lemon juice", "salt"]
    assert {row["name"] for row in result["lines"]} == {"Lemon juice", "salt"}
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert shopping.load_recipe_option_selections(URL) == {"ingredient-buttermilk": "milk-lemon"}


def test_repeated_save_uses_saved_identity_and_matches_show_real_ingredients(studio, rules_app):
    from PushShoppingList.services import recipe_url_service as urls
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        editor.save_recipe_output(URL, dict(source_url=URL, recipe_title="Papas a la Huancaína",
                                            ingredients=[dict(ingredient="fresh mint", quantity="2")]))
    client = studio.client
    search = submit(client, query="potato", exclude_saved=False)
    saved = next(item for item in search["ideas"] if item.get("is_saved"))
    assert saved["saved_url"] == URL and saved["missing"] == ["fresh mint"]
    idea = next(item for item in search["ideas"] if item["title"] == "Papas doradas")
    detail = submit(client, action="preview", job=search["job"], index=idea["index"])
    endpoint = BASE + "/" + detail["job"]
    # Another saved dish can acquire this title between preview and confirmation.
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        urls.save_recipe_url_name(URL, idea["title"])
    created = client.post(endpoint, json=dict(action="save")).json
    assert not created["existing"] and created["url"] != URL
    assert client.post(endpoint, json=dict(action="save")).json == dict(existing=True, url=created["url"])
    assert client.get(endpoint).json["ideas"][0]["saved_url"] == created["url"]
    assert len(studio.calls) == 2


def test_discovery_actions_browser(collection, studio, rules_app, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "offline-stub")
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        pantry.save_pantry_inventory(dict(items=[
            pantry.normalize_pantry_item(dict(ingredient_name="organic potato", quantity=2, unit="cup")),
            pantry.normalize_pantry_item(dict(ingredient_name="parsley", quantity=4, unit="tablespoon"))
        ]))
    cookie = collection.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "discovery_membership.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []
    assert len(studio.calls) == 2  # one search and one preview


def test_copy_inherits_link_without_moving_original(collection, rules_app):
    from PushShoppingList.services import cookbook_service as books, menu_store_service as menus

    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        menus.save_menu_store({"restaurants": [dict(id="harbor", restaurant_name="Harbor Cafe")]})
        catalog = books.load_cookbooks()
        books.find_cookbook(catalog, "soups")["restaurant_id"] = "harbor"
        original = books.find_cookbook(catalog, "supper")["recipes"]
        books.save_cookbooks(catalog)
    body = dict(action="copy", urls=list(URLS[:2]), book="soups")
    assert collection.post(BASE, json=body).json["added"] == 2
    assert collection.post(BASE, json=body).json["added"] == 0
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        catalog = books.load_cookbooks()
        assert books.find_cookbook(catalog, "supper")["recipes"] == original
        added = books.find_cookbook(catalog, "soups")["recipes"][-2:]
        assert [row["restaurant_id"] for row in added] == ["harbor", "harbor"]
        assert added[1]["menu_price"] == "$11.50"
        assert all(editor.load_recipe_output_metadata(row["url"])["restaurant_id"] == "harbor" for row in added)


def test_discovery_copy_and_owner_checks(collection, rules_app):
    from PushShoppingList.services import cookbook_service as books
    links = list(URLS[:2])
    body = dict(action="copy", urls=links, book="soups")
    assert collection.post(BASE, json=body, headers={"X-Discovery-Owner":"user-b"}).status_code == 403
    assert collection.post(BASE, json=dict(body, urls=["missing"])).status_code == 400
    assert collection.post(BASE, json=dict(body, urls=links*2)).status_code == 400
    assert collection.post(BASE, json=body).json["added"] == 2
    assert collection.post(BASE, json=body).json["added"] == 0
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = books.load_cookbooks()
        for name in ("supper", "soups"):
            rows = books.find_cookbook(saved, name)["recipes"]
            assert [row["url"] for row in rows if row["url"] in links] == links
            assert next(row for row in rows if row["url"] == links[1])["menu_price"] == "$11.50"
    assert collection.post(BASE, json=dict(body, book="", new_book="My picks")).json["added"] == 2
    assert collection.post("/api/recipe_favorite", json=dict(url=links[0], favorite=True,
                                                             discovery_owner="user-b")).status_code == 403
    for url, data in [
        ("/api/recipe-library/cart/apply", dict(recipes=[dict(url=links[0], action="add")])),
        ("/api/meal-plan/batches/bulk", dict(library_action="save", batches=[dict(recipe_url=links[0])])),
    ]:
        assert collection.post(url+"?viewer_user_id=user-a", json=dict(data,discovery_owner="user-b")).status_code == 403


def test_discovery_selection(collection, studio, rules_app, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "offline-stub")
    cookie = collection.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "discovery_selection.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []
    assert len([call for call in studio.calls if isinstance(call.get("ingredients"), list)]) == 3
