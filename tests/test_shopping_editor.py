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


def test_create_named_shopping_list(shop):
    client = shop.client
    original = client.get(CART).json
    for name in ["  ", "wEEKly ", "Current shopping list", "x" * 101, None]:
        post(client, original, 400, action="create_list", name=name)
    created = post(client, original, action="create_list", name="  Weekend groceries  ")
    uid = created["active"]
    assert uid not in {row["id"] for row in original["lists"]}
    assert created["rows"] == []
    assert created["lists"] == original["lists"] + [dict(id=uid, name="Weekend groceries")]
    post(client, original, 409, action="create_list", name="Stale")
    post(client, created, 400, action="create_list", name="weekend groceries")
    post(client, created, additions=[dict(name="lemons")])
    saved = client.get(CART).json
    assert saved["active"] == uid
    assert [row["name"] for row in saved["rows"]] == ["lemons"]
    reopened = post(client, saved, action="preferences", list=original["active"])
    assert [row["name"] for row in reopened["rows"]] == [row["name"] for row in original["rows"]]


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


def test_create_shopping_list_browser(shop):
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_create_list.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value)), timeout=300)
    assert result == {"ok": True}


def test_shopping_editor_browser(shop):
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_editor.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value)))
    assert result == {"ok": True}


def test_freehand_browser(shop):
    c = shop.client
    state = c.get(CART).json
    seed = post(c, state, action="preview_items",
                text="=== Produce ===\n1 cup fresh lemon juice\n5 lemons\n2 avocados\n4 tomatoes\n"
                     "=== Dairy ===\n1 gallon buttermilk\n12 eggs\nGreek yogurt\n"
                     "=== Household ===\nDish soap\nPaper towels")
    post(c, state, additions=seed["entries"]+[dict(name="Coffee", notes="Decaf")])
    cookie = c.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_freehand.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value), url=URL))
    assert result == {"ok": True}


def test_freehand_all_items_browser(shop):
    c = shop.client
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        produce = ["Fresh lemon juice", "Garlic", "Green onions", "Roma tomatoes"]
        pantry = [f"Pantry staple {i}" for i in range(169)]
        shopping.save_items(["=== Produce ===", *produce, "=== Dairy ===", "Whole milk", "Cheddar",
                             "=== Pantry ===", "Chicken broth", *pantry, "Imported spice"])
        lines = [dict(id=name, name=name, quantity=qty) for name, qty in zip(
            produce+["Whole milk", "Cheddar"]+pantry,
            ["1 cup", "1 bulb", "1 bunch", "4 each", "1 gallon", "8 oz"]+["1 oz"]*len(pantry))]
        sources = [dict(id="meal:lunch", recipe_name="Roasted potatoes", recipe_url="https://example.com/roast",
                        servings=4, items=lines),
                   dict(id="meal:dinner", recipe_name="Garden soup", recipe_url="https://example.com/soup",
                        servings=2, items=[dict(id="Garlic", name="Garlic", quantity="1 bulb")])]
        doc = plans.load_shopping_plans()
        doc["lists"].append(dict(id="current", name="Current shopping list", checked={}, contributions=sources))
        plans._save(doc)
    state = c.get(CART).json
    offer = next(o for o in state["offers"] if not o["disabled"])
    state = post(c, state, action="quantity", offer=offer["id"], quantity=2)
    manual = [dict(name="Lemons", amount="5", section="Produce"), dict(name="Avocados", amount="2", section="Produce"),
              dict(name="Greek yogurt", section="Dairy"), dict(name="Dish soap", section="Household"),
              dict(name="Paper towels", section="Household")]
    manual.extend(dict(name=f"Household supply {i}", section="Household") for i in range(39))
    state = post(c, state, additions=manual+[
        dict(name="Decaf coffee", notes="Whole beans", section="Pantry"),
        dict(name="Sponges", section="Household"), dict(name="Cloths", amount="1", section="Household"),
        dict(name="Napkins", amount="2", section="Household"),
        dict(name="Napkins", amount="1", mode="combine")])
    cloths = next(r for r in state["rows"] if r["name"] == "Cloths")
    state = post(c, state, changes=[change(cloths, "total", entry="3 each")])
    assert len(state["rows"]) == 226

    def snapshot(rows):
        return {row.get("id") or row["name"]: row for row in rows}

    before = snapshot(state["rows"])
    garlic = before["Garlic"]
    for payload in (dict(changes=[change(garlic, "remove")]), dict(changes=[change(garlic, "total", entry="4 each")]),
                    dict(changes=[change(garlic, "manual_remove", source="meal:lunch")]),
                    dict(changes=[dict(id=offer["id"], kind="package", quantity=4)]),
                    dict(clear=True, confirm="current"), dict(additions=[dict(name="Garlic", mode="combine")]),
                    dict(manual_order=["Garlic"]), dict(additions=[dict(name="Decaf coffee", mode="combine")])):
        post(c, state, 400, freehand=True, **payload)
    assert c.get(CART).json["revision"] == state["revision"]
    cookie = c.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_freehand_all.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value), url=URL,
                             names=[row["name"] for row in state["rows"]]))
    assert result == {"ok": True}
    after = snapshot(c.get(CART).json["rows"])
    assert after["Lemons"]["sources"][0]["addition"]["amount"] == "8"
    assert after["Lemons"]["quantity_id"] == before["Lemons"]["quantity_id"]
    assert "Fresh basil" in after and "Paper towels" not in after
    assert all(after[name] == row for name, row in before.items() if name not in ("Lemons", "Paper towels"))


def test_freehand_parser(shop):
    c = shop.client
    state = c.get(CART).json
    entries = post(c, state, action="preview_items",
                   text="\n=== Produce ===\n  1½ cups  juice\n.5 kg potatoes\n5 lemons\n7UP\n2% milk\n"
                        "=== produce ===\nGreek yogurt\n=== bad\n0 apples\n1/0 pears\n")["entries"]
    assert [e["line"] for e in entries] == [3, 4, 5, 6, 7, 9, 10, 11, 12]
    assert [e["amount"] for e in entries[:3]] == ["1 1/2", ".5", "5"]
    assert [e["name"] for e in entries[3:6]] == ["7UP", "2% milk", "Greek yogurt"]
    assert all(e.get("error") for e in entries[6:])
    assert all(e["section"] == "Produce" and "error" not in e for e in entries[:6])
    assert c.get(CART).json["revision"] == state["revision"]


@pytest.mark.parametrize("list_id", ["current", "second"])
def test_freehand_transaction(shop, list_id):
    c = shop.client
    with c.session_transaction() as auth:
        auth.update(user_id="user-a", admin_csrf="test")
    state = post(c, c.get(CART).json, action="preferences", list=list_id)
    state = post(c, state, additions=[dict(name=n, section="Produce", amount="1") for n in
                                     ("Lemons", "Pink garlic", "Tomatoes", "Pears", "Apples")] +
                 [dict(name="Oat beverage", notes="Organic")])
    rows = {r["name"]: r for r in state["rows"]}
    def source(name):
        return rows[name]["sources"][0]["addition"]["source"]

    post(c, state, 400, changes=[change(rows["Oat beverage"], "manual_remove", source=source("Oat beverage"))])
    post(c, state, 400, changes=[change(rows["Pink garlic"], "manual_remove", source=source("Lemons"))])
    post(c, state, 400, manual_order=["Oat beverage"])
    edits = [
        change(rows["Lemons"], "manual", source=source("Lemons"),
               item=dict(name="Lemons", amount="5", section="Produce")),
        change(rows["Tomatoes"], "manual", source=source("Tomatoes"),
               item=dict(name="Tomatoes", amount="2", section="Pantry")),
        change(rows["Pears"], "manual_remove", source=source("Pears"))]
    post(c, state, 400, changes=edits, additions=[dict(name="Lemons")])
    assert c.get(CART).json["rows"] == state["rows"]
    result = post(c, state, changes=edits, additions=[dict(name="Soap")], freehand=True,
                  manual_order=["Pink garlic", "Apples", "Lemons"])
    updated = {r["name"]: r for r in result["rows"]}
    assert [n for n in updated if n in {"Pink garlic", "Apples", "Lemons"}] == ["Pink garlic", "Apples", "Lemons"]
    assert updated["Oat beverage"] == rows["Oat beverage"] and "Pears" not in updated and "Soap" in updated
    assert updated["Tomatoes"]["section"] == "Pantry"
    assert updated["Lemons"]["quantity_id"] == rows["Lemons"]["quantity_id"]
    assert updated["Lemons"]["sources"][0]["addition"]["source"] == source("Lemons")
    assert updated["Lemons"]["sources"][0]["addition"]["amount"] == "5"
    post(c, state, 409, changes=edits)
    endpoint = "/api/edit-history?area=shopping"
    headers = {"X-Viewer-User-Id": "user-a", "X-CSRF-Token": "test"}
    for direction, expected in (("undo", state), ("redo", result)):
        history = c.get(endpoint+"&record="+list_id, headers=headers).json
        entry = history[direction][0]
        assert entry["label"] == "Edit shopping list — 5 changes"
        assert c.post(endpoint, headers=headers, json=dict(record=list_id, id=entry["id"],
                                                          direction=direction)).status_code == 200
        assert c.get(CART).json["rows"] == expected["rows"]


def test_freehand_rejects_protected_changes(shop):
    c = shop.client
    state = post(c, c.get(CART).json, action="preferences", list="second")
    state = post(c, state, additions=[dict(name="Lemons", amount="2")])
    fruit = state["rows"][0]
    source = fruit["sources"][0]["addition"]["source"]
    post(c, state, 400, freehand=True, changes=[change(fruit, "manual_remove", source=source)])
    state = post(c, state, changes=[change(fruit, "total", entry="4 each")])
    post(c, state, 400, freehand=True, changes=[change(state["rows"][0], "manual_remove", source=source)])
    post(c, state, 400, freehand=True, additions=[dict(name="Lemon", amount="1", mode="combine")])
    state = post(c, state, changes=[change(state["rows"][0], "restore")])
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        plans.set_shopping_plan_item_checked("second", fruit["ids"][0], True)
    state = c.get(CART).json
    assert state["rows"][0]["checked"]
    post(c, state, 400, freehand=True, changes=[change(state["rows"][0], "manual_remove", source=source)])
    post(c, state, 400, freehand=True, additions=[dict(name="Lemons", amount="1", mode="combine")])
    assert c.get(CART).json["rows"] == state["rows"]
    linked = post(c, state, action="preferences", list="large")
    post(c, linked, 400, freehand=True, changes=[change(linked["rows"][0], "manual_remove", source=source)])
    assert c.get(CART).json["rows"] == linked["rows"]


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
