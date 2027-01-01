"""Missing recipe links on legacy and freshly populated shopping lists."""
import json
from pathlib import Path

from flask import session

from test_shopping_workspace import (
    shop, packages, kitchen, studio, wheat_recipe, rules_app, reviewed, recipe_client,
    API, URL, shopping, ingredients, plans, editor, run_browser,
)
from PushShoppingList.services import recipe_url_service as urls, shopping_workspace as workspace
from PushShoppingList.services import shopping_provenance as provenance


def setup_list(shop):
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = editor.load_recipe_output(URL)
        recipe = dict(saved, recipe_title="Lemon chicken", servings="4", ingredients=[
            dict(ingredient="lemon juice", quantity="1/4", unit="cup", preparation="fresh", recipe_ingredient_id="juice"),
            dict(ingredient="salt", quantity="1", unit="tsp", recipe_ingredient_id="salt"),
        ])
        editor.save_recipe_output(URL, recipe)
        other = "https://example.com/salad"
        records = {URL:dict(name="Lemon chicken", url=URL, ingredients=["lemon juice", "salt"],
                            shopping_preview_recipe=recipe),
                   other:dict(name="Salad", url=other, shopping_active=False, shopping_uses=1,
                              ingredients=["lettuce"])}
        urls.save_recipe_urls([URL, other])
        ingredients.save_recipe_ingredients(records)
        shopping.save_items(["=== PRODUCE ===", "lemon", "fresh lemon juice", "lemon juice",
                             "lettuce", "basil", "salt", "soap"])
        manual = dict(id="independent", added_by_user=True, recipe_name="Added by you", recipe_url="", servings=1,
                      items=[dict(id="soap", name="soap", section="Other", quantity="", amount="", unit="", notes="")])
        plans._save(dict(lists=[dict(id="current", name="My Shopping List", checked={}, contributions=[manual])]))
    headers = {"X-CSRF-Token": shop.client.get(API).json["csrf"]}
    def post(action="repair_index", **data):
        return shop.client.post(API, json={"action":action, "list":"current", **data}, headers=headers)
    return post


def test_repair_only_unknowns_and_preserve_sources(shop):
    post = setup_list(shop)
    original = post().json
    assert original["ok"], original
    rows = {r["name"]: r for r in original["rows_to_review"]}
    assert set(rows) == {"lemon", "fresh lemon juice", "lettuce", "basil"}
    assert rows["lettuce"]["removed"] == ["Salad"]
    assert rows["lemon"]["related"][0]["name"] == "lemon juice"
    groups = {g["name"]:g for g in post("selection_index").json["groups"]}
    assert groups["lemon"]["parts"][0]["missing"] and not groups["lemon"]["parts"][0]["manual"]
    assert groups["soap"]["parts"][0]["manual"]
    choices = {rows["lemon"]["id"]:dict(action="keep"),
               rows["lettuce"]["id"]:dict(action="remove"),
               rows["fresh lemon juice"]["id"]:dict(action="remove"),
               rows["basil"]["id"]:dict(action="link", url=URL, quantity="3 each")}
    args = dict(version=original["version"], choices=choices)
    saved = post("repair_apply", **args)
    assert saved.status_code == 200, saved.json
    assert post("repair_apply", **args).status_code == 409
    assert post().json["rows_to_review"] == []
    marker = json.loads(saved.headers["X-Edit-History"])[2]
    for direction in ("undo", "redo"):
        result = shop.client.post("/api/edit-history?area=shopping",
            headers={"X-Viewer-User-Id":"user-a", "X-CSRF-Token":original["csrf"]},
            json=dict(record="current", direction=direction, id=marker))
        assert result.status_code == 200, result.data
        assert len(post().json["rows_to_review"]) == (4 if direction == "undo" else 0)
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert shopping.load_items() == ["=== PRODUCE ===", "lemon", "lemon juice", "basil", "salt", "soap"]
        assert len(editor.load_recipe_output(URL)["ingredients"]) == 2
        groups = list(workspace.current_rows(shopping.load_items(), []))
        workspace.include_current_amounts(groups)
        by_name = {g["name"]:g for g in groups}
        assert by_name["lemon"]["sources"][0]["addition"]["standalone"]
        assert by_name["soap"]["sources"][0]["addition"]["source"] == "independent"
        assert by_name["basil"]["sources"][0]["url"] == URL
        assert by_name["basil"]["amount"] == "3"
        assert len(by_name["lemon juice"]["sources"]) == 1


def test_repair_rechecks_membership_scope_and_atomicity(shop):
    post = setup_list(shop)
    review = post().json
    rows = review["rows_to_review"]
    def apply(choices, **extra):
        return post("repair_apply", version=review["version"], choices=choices, **extra)
    assert apply({"bogus":dict(action="keep")}).status_code == 400
    assert apply({rows[0]["id"]:dict(action="remove"), rows[1]["id"]:dict(
        action="link", url="https://example.com/salad", quantity="2 each")}).status_code == 400
    assert post().json["rows_to_review"] == rows
    assert shop.client.post(API, json={"action":"repair_index","list":"current"}).status_code == 403
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.add_items(["new item"])
    assert apply({rows[0]["id"]:dict(action="remove")}).status_code == 409


def test_saved_shopping_name_survives_edit_and_missing_output(shop):
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        item = dict(ingredient="cilantro", recipe_ingredient_id="leaf", quantity="2", unit="tsp")
        source = provenance.capture(dict(recipe_id="r", recipe_title="Soup", servings="2"), [item])
        record = dict(name="Soup", url=URL, shopping_active=True, ingredients=["cilantro"], quantity=2,
                      shopping_source=source)
        shopping.save_items(["cilantro"])
        def project():
            rows = list(workspace.current_rows(shopping.load_items(), []))
            workspace.include_current_amounts(rows, projection=dict(records={URL:record}, urls=[URL]))
            return rows[0]
        record["shopping_preview_recipe"] = dict(recipe_title="Soup", ingredients=[
            dict(item, ingredient="coriander leaves", quantity="3")])
        restored = project()
        assert restored["primary"]["display"] == "6 tsp"
        assert restored["sources"][0]["ingredient"] == "coriander leaves"
        assert restored["sources"][0]["recovered"]
        assert restored["sources"][0]["url"] == URL
        record["shopping_preview_recipe"]["ingredients"][0]["recipe_ingredient_id"] = "unrelated"
        assert project()["sources"][0]["missing"]
        del record["shopping_preview_recipe"]
        import unittest.mock as mock
        with mock.patch("PushShoppingList.services.product_selection_service.load_saved_recipe_outputs", return_value={}):
            assert project()["amount"] == "4 tsp"
            record.pop("shopping_source")
            record["ingredient_details"] = [dict(normalized_name="cilantro", quantity="1", unit="tsp")]
            assert project()["amount"] == "2 tsp"
            record.pop("ingredient_details")
            name_only = project()
            assert name_only["sources"][0]["url"] == URL
            assert not name_only["totals"]
            assert name_only["primary"]["status"] == "review"
            record["shopping_active"] = False
            assert project()["sources"][0]["missing"]


def test_explicit_buy_as_name_is_recovered_only_once(shop):
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        fish = dict(ingredient="red snapper", purchasable_item="whole red snapper",
                    quantity="2", unit="each", recipe_ingredient_id="fish")
        recipe = dict(recipe_title="Fish dinner", ingredients=[fish], servings="4")
        record = dict(name="Fish dinner", url=URL, shopping_active=True,
                      ingredients=["whole red snapper"], shopping_preview_recipe=recipe)
        def project(names):
            rows = list(workspace.current_rows(names, []))
            workspace.include_current_amounts(rows, projection=dict(records={URL:record}, urls=[URL]))
            return rows
        linked, = project(["whole red snapper"])
        assert linked["sources"][0]["recovered"] == "Shopping name"
        assert linked["primary"]["display"] == "2"
        exact, duplicate = project(["red snapper", "whole red snapper"])
        assert exact["primary"]["display"] == "2"
        assert duplicate["sources"][0]["missing"] and not duplicate["totals"]
        record["shopping_active"] = False
        assert project(["whole red snapper"])[0]["sources"][0]["missing"]


def test_recipe_cleanup_protects_independent_and_planned_rows(shop):
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items(["lemon", "soap", "basil", "salt"])
        plans._save(dict(lists=[dict(id="current", checked={}, contributions=[
            dict(id="plan", recipe_url=URL, recipe_name="Dinner", items=[dict(name="salt", quantity="1 tsp")]),
            dict(id="manual", added_by_user=True, items=[dict(name="soap", quantity="")])])]))
        ingredients.remove_unused_ingredients_from_shopping_list(
            ["lemons", "soap", "basil", "salt"], {"other":dict(ingredients=["basil"])})
        assert shopping.load_items() == ["soap", "basil", "salt"]


def test_keep_standalone_preserves_approved_total_once(shop):
    from PushShoppingList.services import shopping_estimates as estimates
    post = setup_list(shop)
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        row = next(r for r in estimates._rows("current", plans.load_shopping_plans()).values() if r["name"] == "lemon")
        estimates._apply("user-a", "current", [dict(kind="manual", entry="3 each", id=row["quantity_id"],
                                                    version=row["quantity_version"])])
    review = post().json
    entry = next(r for r in review["rows_to_review"] if r["name"] == "lemon")
    assert entry["approved"] == "3"
    response = post("repair_apply", version=review["version"], choices={entry["id"]:dict(action="keep")})
    assert response.status_code == 200, response.json
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        kept = estimates._rows("current", plans.load_shopping_plans())[row["quantity_id"]]
        assert kept["primary"]["status"] == "manual" and kept["primary"]["display"] == "3"
        assert not kept["sources"][0]["quantity"]


def test_repair_browser(shop):
    setup_list(shop)
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_workspace.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value), totals="repair"))
    assert result == {"errors":[]}
