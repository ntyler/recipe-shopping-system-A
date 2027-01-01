"""A move has one source, one destination and a separate opt-in for both recipes."""
import json
from pathlib import Path

from flask import session
import pytest

from test_shopping_unlink import (
    URL, _target, editor, ingredients, kitchen, linked, packages, plans, recipe_client,
    reviewed, rules_app, run_browser, shop, shopping, studio, urls, wheat_recipe,
)

DEST = "https://example.com/dressing"


@pytest.fixture
def pair(linked):
    with linked.app.test_request_context("/"):
        session["user_id"] = "user-a"
        records = ingredients.load_recipe_ingredients()
        records[URL].pop("shopping_preview_recipe", None)
        records[DEST] = dict(name="Garden dressing", url=DEST, ingredients=["salt"], quantity=2)
        original = editor.load_recipe_output(URL)
        editor.save_recipe_output(DEST, dict(original, source_url=DEST, recipe_id="dressing",
            recipe_title="Garden dressing", ingredients=[dict(original["ingredients"][1], quantity="1/2")]))
        urls.save_recipe_urls([URL, DEST])
        ingredients.save_recipe_ingredients(records)
    return linked


def _move(pair, *, both=False):
    target = _target(pair, "lemon juice")
    data = pair.post("recipe_unlink_preview", operation="move", **target).json
    assert data["ok"] and data["quantity"] == "1/4 cup", data
    dest, = data["destinations"]
    assert dest["url"] == DEST and dest["scale"] == 2 and not dest["duplicate"], dest
    request = dict(target, destination=DEST, token=data["token"])
    if both:
        recipe = data["recipe"]
        request.update(update_recipes=True, recipe_revision=recipe["revision"], ref=recipe["options"][0]["ref"])
        preview = pair.post("recipe_unlink_preview", operation="move", **request).json
        assert preview["ok"] and preview["amount"] == "1/8" and preview["unit"] == "cup", preview
        request.update(confirmation=preview["confirmation"])
    return request


def _assert_move(pair, both):
    with pair.app.test_request_context("/"):
        session["user_id"] = "user-a"
        src = editor.load_recipe_output(URL)["ingredients"]
        dst = editor.load_recipe_output(DEST)["ingredients"]
        if both:
            assert [r["ingredient"] for r in src] == ["salt"]
            assert [r["ingredient"] for r in dst] == ["salt", "lemon juice"]
            assert dst[-1]["preparation"] == "fresh" and dst[-1]["quantity"] == "1/8"
            assert dst[-1]["unit"] == "cup"
        else:
            assert [r["ingredient"] for r in src] == ["lemon juice", "salt"]
            assert [r["ingredient"] for r in dst] == ["salt"]
        assert shopping.load_items().count("lemon juice") == 1
    groups = {g["name"]:g["parts"] for g in pair.post("selection_index").json["groups"]}
    moved, = groups["lemon juice"]
    assert (moved["url"], moved["quantity"]) == (DEST, "1/4 cup")
    if both:
        assert not moved.get("recipe_extra"), moved
    assert sorted(p["url"] for p in groups["salt"]) == sorted([URL, DEST])


def test_move_shopping_only_and_undo(pair):
    request = _move(pair)
    for url in (URL, "https://example.com/outside"):
        assert pair.post("recipe_unlink", operation="move", **dict(request, destination=url)).status_code == 400
    salt = _target(pair, "salt")
    data = pair.post("recipe_unlink_preview", operation="move", **salt).json
    assert data["destinations"][0]["duplicate"]
    assert pair.post("recipe_unlink", operation="move", **salt, token=data["token"], destination=DEST).status_code == 400
    response = pair.post("recipe_unlink", operation="move", **request)
    assert response.status_code == 200, response.json
    _assert_move(pair, False)
    marker = json.loads(response.headers["X-Edit-History"])[2]
    undone = pair.client.post("/api/edit-history?area=shopping",
        headers={"X-Viewer-User-Id":"user-a", "X-CSRF-Token":data["csrf"]},
        json=dict(record="current", direction="undo", id=marker))
    assert undone.status_code == 200, undone.json
    assert _target(pair, "lemon juice")["url"] == URL


def test_move_both_and_reject_stale(pair):
    request = _move(pair, both=True)
    for field in ("token", "recipe_revision", "confirmation", "ref"):
        assert pair.post("recipe_unlink", operation="move", **{**request, field:"stale"}).status_code == 409
    result = pair.post("recipe_unlink", operation="move", **request)
    assert result.status_code == 200 and not result.json["warnings"], result.json
    _assert_move(pair, True)
    assert pair.post("recipe_unlink", operation="move", **request).status_code == 409


def test_move_compensates_second_save_failure(pair, monkeypatch):
    request = _move(pair, both=True)
    write = editor.save_recipe_output_with_requirements
    events = []
    def interrupted(url, *args, **kwargs):
        events.append(url)
        if url == URL:
            raise ValueError("Cannot save the source")
        return write(url, *args, **kwargs)
    monkeypatch.setattr(editor, "save_recipe_output_with_requirements", interrupted)
    assert pair.post("recipe_unlink", operation="move", **request).status_code == 400
    assert events == [DEST, URL, DEST]
    assert _target(pair, "lemon juice")["url"] == URL
    with pair.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert len(editor.load_recipe_output(URL)["ingredients"]) == 2
        assert [i["ingredient"] for i in editor.load_recipe_output(DEST)["ingredients"]] == ["salt"]


def test_move_saved_list_keeps_quantity_and_checked_state(pair):
    with pair.app.test_request_context("/"):
        session["user_id"] = "user-a"
        doc = plans.load_shopping_plans()
        from_meal = dict(id="meal:a", recipe_url=URL, recipe_name="Lemon chicken", servings=1,
                         items=[dict(id="juice", name="lemon juice", quantity="2 tsp")])
        to_meal = dict(id="meal:b", recipe_url=DEST, recipe_name="Garden dressing", servings=1,
                       items=[dict(id="salt", name="salt", quantity="1 tsp")])
        doc["lists"].append(dict(id="weekly", name="Weekly", contributions=[from_meal, to_meal], checked={"juice":True}))
        plans._save(doc)
    def group():
        data = pair.post("selection_index", list="weekly").json
        return next(g for g in data["groups"] if g["name"] == "lemon juice")
    request = dict(list="weekly", ingredient=group()["key"], member="lemon juice",
                   url=URL, plan="meal:a", kind="meal_plan")
    preview = pair.post("recipe_unlink_preview", operation="move", **request).json
    result = pair.post("recipe_unlink", operation="move", **request, destination=DEST, token=preview["token"])
    assert result.status_code == 200, result.json
    moved, = group()["parts"]
    assert moved["checked"] and moved["quantity"] == "2 tsp" and moved["url"] == DEST
    assert _target(pair, "lemon juice")["url"] == URL


def test_move_rechecks_destination_before_saving(pair):
    request = _move(pair, both=True)
    with pair.app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = editor.load_recipe_output(DEST)
        saved["_editor_version"] = "someone-else-saved"
        editor.save_recipe_output(DEST, saved)
    assert pair.post("recipe_unlink", operation="move", **request).status_code == 409
    assert _target(pair, "lemon juice")["url"] == URL


def test_move_preserves_shopping_override_and_new_recipe_amount(pair):
    data = pair.post("selection_index").json
    part, = next(g["parts"] for g in data["groups"] if g["name"] == "lemon juice")
    change = dict(version=data["version"], operation="quantity", ids=[part["id"]],
                  options=dict(mode="individual", values={part["id"]:"3 tbsp"}, display_units=True))
    token = pair.post("selection_review", **change).json["token"]
    assert pair.post("selection_apply", **change, token=token).status_code == 200
    target = _target(pair, "lemon juice")
    data = pair.post("recipe_unlink_preview", operation="move", **target).json
    line, = data["recipe"]["options"]
    move = dict(target, destination=DEST, token=data["token"], update_recipes=True,
                ref=line["ref"], recipe_revision=data["recipe"]["revision"])
    preview = pair.post("recipe_unlink_preview", operation="move", **move).json
    assert preview["amount"] == "1 1/2" and preview["unit"] == "tablespoon", preview
    result = pair.post("recipe_unlink", operation="move", **move, confirmation=preview["confirmation"])
    assert result.status_code == 200 and not result.json["warnings"], result.json
    parts = next(g["parts"] for g in pair.post("selection_index").json["groups"] if g["name"] == "lemon juice")
    assert len(parts) == 1 and parts[0]["url"] == DEST and parts[0]["quantity"].startswith("3 ")
    with pair.app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = editor.load_recipe_output(DEST)["ingredients"][-1]
        assert saved["quantity"] == "1 1/2" and saved["unit"] == "tablespoon"


def test_move_browser(pair):
    cookie = pair.client.get_cookie(pair.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_workspace.cjs"
    result = run_browser(pair.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value), totals="move"))
    assert result == {"errors":[]}
    _assert_move(pair, True)
