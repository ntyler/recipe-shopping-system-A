"""Detach one shopping contribution, with a separate explicit recipe deletion."""
import json
from pathlib import Path

from flask import session
import pytest

from test_shopping_link_repair import (
    API, URL, editor, ingredients, kitchen, packages, plans, recipe_client, reviewed,
    rules_app, run_browser, setup_list, shop, shopping, studio, urls, wheat_recipe,
)


def _target(shop, name, url=URL):
    cart = shop.client.get(API + "&view=cart").json
    row = next(r for r in cart["rows"] if r["name"] == name)
    source = next(s for s in row["sources"] if s.get("url") == url)
    group = next(g for g in shop.post("selection_index").json["groups"] if g["name"] == name)
    return dict(ingredient=group["key"], member=source["ingredient"], url=url,
                kind=source.get("kind", ""), plan=source.get("plan_ref"), editor=source.get("editor"))


@pytest.fixture
def linked(shop, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    shop.post = setup_list(shop)
    return shop


def test_unlink_with_saved_removal_and_stale_confirmation(linked, monkeypatch):
    post = linked.post
    target = _target(linked, "lemon juice")
    review = post("recipe_unlink_preview", **target).json
    assert review["ok"] and review["quantity"] == "1/4 cup", review
    recipe = review["recipe"]
    edit = dict(target, token=review["token"], recipe_revision=recipe["revision"],
                ref=recipe["options"][0]["ref"], remove_recipe_ingredient=True)
    assert post("recipe_unlink", **dict(edit, recipe_revision="stale")).status_code == 409
    assert post("recipe_unlink", **dict(edit, ref={})).status_code == 409
    assert post("recipe_unlink", **dict(edit, token="stale")).status_code == 409
    with monkeypatch.context() as patch:
        def fail(*args, **kwargs):
            raise ValueError("Cannot write the recipe")
        patch.setattr(editor, "save_recipe_output_with_requirements", fail)
        assert post("recipe_unlink", **edit).status_code == 400
    assert _target(linked, "lemon juice") == target
    result = post("recipe_unlink", **edit)
    assert result.status_code == 200 and not result.json["warnings"], result.json
    assert post("recipe_unlink", **edit).status_code == 409
    with linked.app.test_request_context("/"):
        session["user_id"] = "user-a"
        salt, = editor.load_recipe_output(URL)["ingredients"]
        assert salt["ingredient"] == "salt" and salt["quantity"] == "1"
        assert shopping.load_items().count("lemon juice") == 1
    part, = next(g for g in post("selection_index").json["groups"] if g["name"] == "lemon juice")["parts"]
    assert part["manual"] and not part["url"] and part["quantity"] == "1/4 cup"
    last = post("recipe_unlink_preview", **_target(linked, "salt")).json
    assert "reason" in last["recipe"]


def test_unlink_extra_and_meal_preserves_other_sources(linked):
    post = linked.post
    data = post().json
    basil = next(r for r in data["rows_to_review"] if r["name"] == "basil")
    assert post("repair_apply", version=data["version"],
                choices={basil["id"]:dict(action="link", url=URL, quantity="3 each")}).status_code == 200
    target = _target(linked, "basil")
    review = post("recipe_unlink_preview", **target).json
    assert "reason" in review["recipe"]
    result = post("recipe_unlink", **target, token=review["token"])
    assert result.status_code == 200, result.json
    with linked.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert len(editor.load_recipe_output(URL)["ingredients"]) == 2
        doc = plans.load_shopping_plans()
        record = next(r for r in doc["lists"] if r["id"] == "current")
        for day, qty in [("monday","1 cup"),("tuesday","2 cups")]:
            record["contributions"].append(dict(id="meal:"+day, recipe_url=URL, recipe_name="Lemon chicken",
                servings=2, items=[dict(id="stock", name="stock", quantity=qty)]))
        plans._save(doc)
        shopping.save_items([*shopping.load_items(), "stock"], preserve_plan_contributions=True)
    target = dict(_target(linked, "stock"), plan="meal:tuesday")
    review = post("recipe_unlink_preview", **target).json
    assert review["quantity"] == "2 cups", review
    assert post("recipe_unlink", **target, token=review["token"]).status_code == 200
    groups = {g["name"]:g["parts"] for g in post("selection_index").json["groups"]}
    assert [(p["url"], p["quantity"]) for p in groups["basil"]] == [("", "3 each")]
    assert sorted((p["url"], p["quantity"]) for p in groups["stock"]) == [("", "2 cups"), (URL, "1 cup")]


def test_unlink_saved_list_isolated(linked):
    with linked.app.test_request_context("/"):
        session["user_id"] = "user-a"
        doc = plans.load_shopping_plans()
        entry = dict(id="juice", name="lemon juice", quantity="2 tsp")
        meal = dict(id="meal:saved", recipe_name="Lemon chicken", recipe_url=URL, servings=1, items=[entry])
        doc["lists"].append(dict(id="weekly", name="Weekly", contributions=[meal], checked={"juice":True}))
        plans._save(doc)
    group, = linked.post("selection_index", list="weekly").json["groups"]
    req = dict(list="weekly", url=URL, ingredient=group["key"], member="lemon juice", kind="meal_plan", plan="meal:saved")
    preview = linked.post("recipe_unlink_preview", **req).json
    assert preview["ok"], preview
    assert linked.post("recipe_unlink", token=preview["token"], **req).status_code == 200
    group, = linked.post("selection_index", list="weekly").json["groups"]
    part, = group["parts"]
    assert part["manual"] and part["checked"] and part["quantity"] == "2 tsp"
    assert _target(linked, "lemon juice")["url"] == URL


def test_unlink_preserves_manual_total_and_supports_undo(linked):
    from PushShoppingList.services import shopping_estimates as estimates
    with linked.app.test_request_context("/"):
        session["user_id"] = "user-a"
        rows = estimates._rows("current", plans.load_shopping_plans())
        item = next(row for row in rows.values() if row["name"] == "lemon juice")
        estimates._apply("user-a", "current", [dict(kind="manual", entry="3 tbsp", id=item["quantity_id"],
                                                    version=item["quantity_version"])])
    target = _target(linked, "lemon juice")
    preview = linked.post("recipe_unlink_preview", **target).json
    response = linked.post("recipe_unlink", **target, token=preview["token"])
    assert response.status_code == 200, response.json
    with linked.app.test_request_context("/"):
        session["user_id"] = "user-a"
        row = estimates._rows("current", plans.load_shopping_plans())[item["quantity_id"]]
        assert row["primary"]["entry"] == "3 tbsp"
        assert row["sources"][0]["addition"]["detached"]
    marker = json.loads(response.headers["X-Edit-History"])[2]
    undone = linked.client.post("/api/edit-history?area=shopping",
        headers={"X-Viewer-User-Id":"user-a", "X-CSRF-Token":preview["csrf"]},
        json=dict(record="current", direction="undo", id=marker))
    assert undone.status_code == 200, undone.json
    assert _target(linked, "lemon juice") == target


def test_unlink_browser(linked):
    other = "https://example.com/dressing"
    with linked.app.test_request_context("/"):
        session["user_id"] = "user-a"
        records = ingredients.load_recipe_ingredients()
        records[URL].pop("shopping_preview_recipe", None)
        records[other] = dict(name="Garden dressing", url=other, ingredients=["lemon juice"], quantity=1)
        original = editor.load_recipe_output(URL)
        editor.save_recipe_output(other, dict(original, source_url=other, recipe_id="dressing",
            recipe_title="Garden dressing", ingredients=[dict(original["ingredients"][0], quantity="1/2")]))
        urls.save_recipe_urls([URL, other])
        ingredients.save_recipe_ingredients(records)
    cookie = linked.client.get_cookie(linked.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_workspace.cjs"
    result = run_browser(linked.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value), totals="unlink"))
    assert result == {"errors":[]}
    with linked.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert [i["ingredient"] for i in editor.load_recipe_output(URL)["ingredients"]] == ["salt"]
        assert editor.load_recipe_output(other)["ingredients"][0]["quantity"] == "1/2"
    parts = next(g for g in linked.post("selection_index").json["groups"] if g["name"] == "lemon juice")["parts"]
    assert sorted((p["url"],p["quantity"]) for p in parts) == [("", "1/4 cup"), (other,"1/2 cup")]

