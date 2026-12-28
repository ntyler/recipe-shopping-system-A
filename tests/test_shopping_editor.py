"""Integration coverage for the shared shopping drawer's list-scoped drafts."""
import json
from pathlib import Path

import pytest
from flask import session

from test_shopping_workspace import API, shop, packages, kitchen, studio, wheat_recipe, rules_app, reviewed, recipe_client, URL, run_browser
from PushShoppingList.services import shopping_list_service as shopping, meal_plan_shopping_service as plans
from PushShoppingList.services import recipe_ingredient_service, recipe_url_service

CART = API + "&view=cart"


def post(c, ws, status=200, **body):
    payload = dict(action="edit", list=ws["active"], revision=ws["revision"])
    payload.update(body)
    res = c.post(CART, headers={"X-CSRF-Token": ws["csrf"]}, json=payload)
    assert res.status_code == status, res.get_data(as_text=True)[:300]
    return res.json


def change(row, kind, **kwargs):
    return dict(id=row["quantity_id"], version=row["quantity_version"], kind=kind, **kwargs)


def test_list_history_keeps_other_list_edits_and_selection(shop):
    client = shop.client
    with client.session_transaction() as auth:
        auth.update(user_id="user-a", admin_csrf="test")
    headers = {"X-Viewer-User-Id": "user-a", "X-CSRF-Token": "test"}
    endpoint = "/api/edit-history?area=shopping"
    state = client.get(CART).json
    current = post(client, state, additions=[dict(name="oranges")])
    second = post(client, current, action="preferences", list="second")
    post(client, second, additions=[dict(name="coffee")])
    for direction in ("undo", "redo"):
        history = client.get(endpoint+"&record=current", headers=headers).json
        entry = history[direction][0]
        assert entry["label"] == "Add oranges"
        result = client.post(endpoint, headers=headers,
                             json=dict(record="current", id=entry["id"], direction=direction))
        assert result.status_code == 200, result.data
        other = client.get(CART).json
        assert other["active"] == "second"
        assert [row["name"] for row in other["rows"]] == ["coffee"]
        with shop.app.test_request_context("/"):
            session["user_id"] = "user-a"
            assert ("oranges" in shopping.load_items()) == (direction == "redo")


def test_preview_and_commit(shop):
    c = shop.client
    before = c.get(CART).json
    preview = post(c, before, action="preview_items",
                   text="=== PRODUCE ===\n2 lemons\n1½ cups lemon juice\nHand soap\n0 garlic\n")
    entries = preview["entries"]
    assert entries[0]["quantity"] == "2 each"
    assert entries[1]["quantity"] == "1 1/2 cup"
    assert entries[2]["quantity"] == ""
    assert entries[3]["error"]
    assert c.get(CART).json["revision"] == before["revision"]
    post(c, before, 400, additions=entries)
    after = post(c, before, additions=entries[:3])
    assert len(after["rows"]) == 4
    lemons = after["rows"][1]
    assert lemons["section"] == "PRODUCE"
    assert lemons["primary"]["status"] == "exact"
    assert lemons["sources"][0]["kind"] == "manual"
    post(c, before, 409, additions=[dict(name="stale")])
    post(c, after, 400, additions=[dict(name="lemons", amount="1")])
    combined = post(c, after, additions=[dict(name="lemons", amount="1", mode="combine", notes="Extra"),
                                         dict(name="lemons", mode="separate")])
    assert len(combined["rows"]) == 5
    row = combined["rows"][1]
    assert row["primary"]["display"].startswith("3")
    source = row["sources"][1]["addition"]
    assert source["notes"] == "Extra"
    back = post(c, combined, changes=[change(row, "remove_additions", sources=[source["source"]])])
    assert back["rows"][1]["primary"] == lemons["primary"]
    assert c.get(CART).json["rows"] == back["rows"]


def test_scope_and_restore(shop):
    c = shop.client
    current = c.get(CART).json
    saved = post(c, current, action="preferences", list="large")
    row = saved["rows"][0]
    adjusted = post(c, saved, changes=[change(row, "total", entry="4 oz")])
    result = adjusted["rows"][0]
    assert result["sources"] == row["sources"]
    assert result["calculated"] == row["primary"]
    assert result["primary"]["status"] == "manual"
    post(c, adjusted, 409, changes=[change(row, "remove")])
    restored = post(c, adjusted, changes=[change(result, "restore")])
    assert restored["rows"][0] == row
    after = post(c, restored, changes=[change(row, "remove")], additions=[dict(name="Cookies", amount="3")])
    assert len(after["rows"]) == 150
    assert after["rows"][0]["sources"][0]["kind"] == "manual"
    post(c, after, 400, list="current", clear=True, confirm="current")
    post(c, after, 400, clear=True)
    empty = post(c, after, clear=True, confirm="large")
    assert empty["rows"] == []
    assert post(c, empty, action="preferences", list="current")["rows"] == current["rows"]


def test_protect_library_and_rollback(shop, monkeypatch):
    c = shop.client
    before = c.get(CART).json
    assert c.post(CART, json={"action": "edit"}).status_code == 403
    assert c.post("/clear").status_code == c.post("/save").status_code == 410
    for addition in [dict(name="Fake\n=== PRODUCE ==="), dict(name="A", unit="bogus", amount="1"),
                     dict(name="B", amount="-2"), dict(name="C", amount="1/0")]:
        post(c, before, 400, additions=[addition])
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipes = recipe_ingredient_service.load_recipe_ingredients()
        plans_before = plans.load_shopping_plans()
        with monkeypatch.context() as m:
            m.setattr(plans, "_save", lambda doc: (_ for _ in ()).throw(OSError()))
            from PushShoppingList.services.shopping_workspace import workspace
            with pytest.raises(OSError):
                workspace(dict(action="edit", list="current", revision=before["revision"],
                               additions=[dict(name="Limes")]))
        assert shopping.load_items() == ["Onion"]
    cleared = post(c, before, clear=True, confirm="current")
    assert not cleared["rows"]
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert recipe_ingredient_service.load_recipe_ingredients() == recipes
        assert URL in str(recipe_url_service.load_recipe_urls())
        assert plans.load_shopping_plans()["lists"][:2] == plans_before["lists"]


def test_shopping_editor_browser(shop):
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_editor.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value)))
    assert result == {"ok": True}


def test_packages_and_manual_demand_stay_separate(shop):
    c = shop.client
    initial = c.get(CART).json
    offer = next(o for o in initial["offers"] if not o["disabled"])
    added = post(c, initial, action="quantity", offer=offer["id"], quantity=2)
    cart = post(c, added, changes=[dict(kind="package", id=offer["id"], quantity=3)],
                additions=[dict(name="Paper towels", amount="1")])
    assert cart["rows"][0]["quantity"] == 3
    post(c, cart, 400, changes=[dict(kind="package", id=offer["id"], quantity=-1)])
    cleaned = post(c, cart, changes=[dict(kind="remove", id=offer["id"])])
    assert [r["name"] for r in cleaned["rows"]] == ["Onion", "Paper towels"]
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipe_ingredient_service.remove_unused_ingredients_from_shopping_list(["Paper towels"], {})
        assert "Paper towels" in shopping.load_items()
    assert c.get(CART).json["rows"] == cleaned["rows"]


def test_saved_plan_can_combine_and_detach_manual_item(shop):
    c = shop.client
    saved = post(c, c.get(CART).json, action="preferences", list="large")
    first = saved["rows"][0]
    result = post(c, saved, additions=[dict(name=first["name"], amount="2", unit="oz", mode="combine")])
    row = result["rows"][0]
    assert row["primary"]["display"] == "3 oz"
    assert [s["kind"] for s in row["sources"]] == ["meal_plan", "manual"]
    source = row["sources"][1]["addition"]["source"]
    detached = post(c, result, changes=[change(row, "remove_additions", sources=[source])])
    assert detached["rows"] == saved["rows"]
