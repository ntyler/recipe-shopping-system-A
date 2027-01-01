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


def test_synced_purchase_form_is_a_saved_link_after_reload(shop):
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        fish = dict(ingredient="red snapper", purchasable_item="whole red snapper",
                    quantity="2", unit="each", recipe_ingredient_id="fish", ingredient_id="71")
        recipe = dict(recipe_title="Fish dinner", ingredients=[fish], servings="4")
        record = dict(name="Fish dinner", url=URL, shopping_active=True,
                      ingredients=["whole red snapper"], shopping_preview_recipe=recipe,
                      shopping_source=provenance.capture(recipe, [fish]))
        ingredients.save_recipe_ingredients({URL:record})
        for _ in range(2):
            records = ingredients.load_recipe_ingredients()
            rows = list(workspace.current_rows(["whole red snapper"], []))
            workspace.include_current_amounts(rows, projection=dict(records=records, urls=[URL]))
            source, = rows[0]["sources"]
            assert source["url"] == URL and source["ingredient"] == "red snapper"
            assert not source.get("recovered")
            assert rows[0]["primary"]["display"] == "2"


def test_saved_link_requires_one_matching_selected_row():
    milk = dict(ingredient="milk", purchasable_item="whole milk", ingredient_id="1",
                recipe_ingredient_id="milk-row", option_id="a", quantity="1")
    def resolve(*saved):
        meta = dict(ingredients=["whole milk"], shopping_source=provenance.capture({}, saved))
        names = {"milk", "whole milk"}
        return provenance.resolver(meta, names, names)(milk)
    assert resolve(dict(milk, quantity="3")) == ("whole milk", False)
    for stale in (dict(milk, option_id="b"), dict(milk, ingredient_id="2"),
                  dict(milk, purchasable_item="skim milk"), dict(milk, ingredient="cream")):
        assert resolve(stale) == ("whole milk", True)
    assert resolve(milk, milk) == ("whole milk", True)


def test_shared_ingredient_with_a_different_purchase_form_is_counted_once(shop):
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        other = "https://example.com/cake"
        def record(url, item):
            ingredient = dict(ingredient="milk", purchasable_item=item, quantity="1", unit="cup")
            return dict(url=url, name="Recipe", ingredients=[item], shopping_active=True,
                        shopping_preview_recipe=dict(ingredients=[ingredient], servings="2"))
        records = {URL:record(URL,"whole milk"), other:record(other,"milk")}
        rows = list(workspace.current_rows(["milk","whole milk"], []))
        workspace.include_current_amounts(rows, projection=dict(records=records, urls=list(records)))
        assert [[s.get("url") for s in r["sources"]] for r in rows] == [[other], [URL]]
        assert all(r["primary"]["display"]=="1 cup" for r in rows)


def test_counts_need_explicit_recipe_evidence():
    pepper = dict(ingredient="red bell pepper", quantity="1", original_text="1 red bell pepper, diced")
    assert provenance.counted_line(pepper)
    assert not provenance.counted_line(dict(pepper, original_text="1 cup red bell pepper, diced"))
    assert not provenance.counted_line(dict(pepper, unit_review_required=True))
    assert not provenance.counted_line(dict(pepper, original_text="1 onion"))
    assert not provenance.counted_line(dict(ingredient="salt", quantity="1", original_text="1 salt"))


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


def test_link_unknown_measure_later_and_preserve_an_existing_amount(shop):
    post = setup_list(shop)
    workspace_index = post("selection_index").json
    basil = next(g for g in workspace_index["groups"] if g["name"] == "basil")["parts"][0]["id"]
    change = dict(version=workspace_index["version"], operation="quantity", ids=[basil],
                  options=dict(mode="individual", values={basil:"3 tsp"}, display_units=True))
    token = post("selection_review", **change).json["token"]
    assert post("selection_apply", token=token, **change).status_code == 200
    data = post().json
    rows = {r["name"]: r for r in data["rows_to_review"]}
    assert rows["basil"]["quantity"] == "3 teaspoons"
    choices = {rows["lettuce"]["id"]:dict(action="link", url=URL, quantity=""),
               basil:dict(action="link", url=URL)}
    saved = post("repair_apply", version=data["version"], choices=choices)
    assert saved.status_code == 200, saved.json
    refreshed = {g["name"]: g["parts"] for g in post("selection_index").json["groups"]}
    assert refreshed["lettuce"][0]["url"] == refreshed["basil"][0]["url"] == URL
    assert refreshed["lettuce"][0]["quantity"] == ""
    assert refreshed["basil"][0]["quantity"] == "3 teaspoons"
    assert len(refreshed["lettuce"]) == len(refreshed["basil"]) == 1
    assert {r["name"] for r in post().json["rows_to_review"]} == {"lemon", "fresh lemon juice"}


def test_add_to_recipe_from_link_validates_both_targets(shop, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    post = setup_list(shop)
    review = post().json
    rows = {r["name"]:r for r in review["rows_to_review"]}
    request = dict(id=rows["basil"]["id"], version=review["version"], url=URL)
    assert post("recipe_link_preview", **dict(request, id=rows["fresh lemon juice"]["id"])).status_code == 400
    assert post("recipe_link_preview", **dict(request, url="https://example.com/salad")).status_code == 409
    preview = post("recipe_link_preview", **request)
    assert preview.status_code == 200, preview.json
    edit = dict(request, revision=preview.json["revision"], quantity="1 1/2", unit="tbsp")
    for invalid in [dict(unit=""), dict(unit="made-up"), dict(quantity="0"), dict(quantity="1/0")]:
        assert post("recipe_link_add", **dict(edit, **invalid)).status_code == 400
    assert post("recipe_link_add", **dict(edit, revision="stale")).status_code == 409
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert len(editor.load_recipe_output(URL)["ingredients"]) == 2
    saved = post("recipe_link_add", **edit)
    assert saved.status_code == 200 and saved.json.get("saved") and not saved.json.get("link_error"), saved.json
    assert post("recipe_link_add", **edit).status_code == 409
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        first, salt, basil = editor.load_recipe_output(URL)["ingredients"]
        assert first["preparation"] == "fresh" and salt["quantity"] == "1"
        assert (basil["ingredient"], basil["quantity"], basil["unit"]) == ("basil", "1 1/2", "tablespoon")
        assert shopping.load_items().count("basil") == 1
    index = post("selection_index").json
    part, = next(g for g in index["groups"] if g["name"] == "basil")["parts"]
    assert part["url"] == URL and not part.get("missing")


def test_link_planned_recipe_uses_separate_base_amount(shop, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    post = setup_list(shop)
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        records = ingredients.load_recipe_ingredients()
        records[URL]["shopping_active"] = False
        ingredients.save_recipe_ingredients(records)
        saved = plans.load_shopping_plans()
        planned = dict(id="meal:chicken", recipe_name="Lemon chicken", recipe_url=URL, servings=2,
                       items=[dict(id="salt", name="salt", quantity="1 tsp")])
        next(r for r in saved["lists"] if r["id"] == "current")["contributions"].append(planned)
        plans._save(saved)
    review = post().json
    basil = next(r for r in review["rows_to_review"] if r["name"] == "basil")
    request = dict(id=basil["id"], version=review["version"], url=URL)
    preview = post("recipe_link_preview", **request).json
    assert preview["planned"], preview
    edit = dict(request, revision=preview["revision"], quantity="1/4", unit="cup")
    assert post("recipe_link_add", **edit).status_code == 400
    added = post("recipe_link_add", **edit, amount="1/2")
    assert added.status_code == 200 and not added.json.get("link_error"), added.json
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        ingredient = editor.load_recipe_output(URL)["ingredients"][-1]
        assert (ingredient["ingredient"], ingredient["quantity"], ingredient["unit"]) == ("basil","1/2","cup")
    source, = next(g for g in post("selection_index").json["groups"] if g["name"] == "basil")["parts"]
    assert source["url"] == URL and source["quantity"] == "1/4 cup"


def test_link_and_add_browser(shop, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    post = setup_list(shop)
    other = "https://example.com/dressing"
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        records = ingredients.load_recipe_ingredients()
        records[URL]["quantity"] = 2
        records[URL].pop("shopping_preview_recipe", None)
        records[other] = dict(name="Garden dressing", url=other, ingredients=["salt"], quantity=1)
        editor.save_recipe_output(other, dict(editor.load_recipe_output(URL), source_url=other, recipe_id="dressing",
                                              recipe_title="Garden dressing"))
        urls.save_recipe_urls([URL,other])
        ingredients.save_recipe_ingredients(records)
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_workspace.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value), totals="link_and_add"))
    assert result == {"errors":[]}
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = editor.load_recipe_output(URL)["ingredients"]
        assert len(saved) == 3 and len(editor.load_recipe_output(other)["ingredients"]) == 2
        assert (saved[-1]["ingredient"], saved[-1]["quantity"], saved[-1]["unit"]) == ("basil","2","tablespoon")
    part, = next(g for g in post("selection_index").json["groups"] if g["name"] == "basil")["parts"]
    assert part["url"] == URL and not part.get("recipe_extra")


def test_direct_link_browser(shop, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    post = setup_list(shop)
    from PushShoppingList.services import shopping_estimates as estimates
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping.save_items([*shopping.load_items(), "carrot", "carrots"])
        row = next(r for r in estimates._rows("current", plans.load_shopping_plans()).values() if r["name"] == "basil")
        estimates._apply("user-a", "current", [dict(kind="manual", entry="3 tsp", id=row["quantity_id"],
                                                     version=row["quantity_version"])])
    review = post().json
    by_name = {r["name"]:r for r in review["rows_to_review"]}
    assert by_name["carrot"]["group"] == by_name["carrots"]["group"]
    assert by_name["basil"]["quantity"] == "3 tsp"
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_workspace.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value), totals="direct_link"))
    assert result == {"errors":[]}
    remaining = {r["name"] for r in post().json["rows_to_review"]}
    assert "carrot" in remaining and not remaining.intersection({"carrots", "basil"})
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert len(editor.load_recipe_output(URL)["ingredients"]) == 2


def _write_history(shop, items):
    from PushShoppingList.services.shopping_origin_history import ORIGINS
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        path = Path(ORIGINS)
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(json.dumps(dict(version=1, items=items)), encoding="utf8")
        return path


def test_earlier_recipes_are_references_only(shop):
    post = setup_list(shop)
    prior = post().json
    current = urls.normalize_recipe_url_key(URL)
    ref = dict(recipe=current)
    path = _write_history(shop, {
        "lemon": [ref, ref, dict(recipe="https://example.com/salad"), dict(recipe="https://other.invalid/")],
        "salt": [ref], "soap": [ref], "basil": [dict(recipe="https://example.com/salad")],
    })
    review = post().json
    previous = {r["name"]:r["previous_recipes"] for r in review["rows_to_review"] if r["previous_recipes"]}
    assert previous == {"lemon":[dict(url=URL, label="Lemon chicken")]}
    assert prior["version"] != review["version"]
    assert prior["recovered"] == review["recovered"]
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        rows = list(workspace.current_rows(shopping.load_items(), [], {}))
        inputs = {}
        workspace.include_current_amounts(rows, inputs=inputs)
        by_name = {r["name"]:r for r in rows}
        lemon = by_name["lemon"]
        assert lemon["sources"][0]["previous_recipes"] == previous["lemon"]
        assert not lemon["sources"][0]["url"] and not lemon["sources"][0]["quantity"]
        assert not any("previous_recipes" in s for r in rows for s in inputs[id(r)])
        for name in ("salt", "soap"):
            assert not any("previous_recipes" in s for s in by_name[name]["sources"])
    uid = next(r["id"] for r in review["rows_to_review"] if r["name"] == "lemon")
    path.write_text("{", encoding="utf8")
    assert post("repair_apply", version=review["version"], choices={uid:dict(action="remove")}).status_code == 409
    assert post().json["rows_to_review"] == prior["rows_to_review"]


def test_repair_browser(shop):
    setup_list(shop)
    _write_history(shop, {"lemon":[dict(recipe=urls.normalize_recipe_url_key(URL))]})
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_workspace.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value), totals="repair"))
    assert result == {"errors":[]}
