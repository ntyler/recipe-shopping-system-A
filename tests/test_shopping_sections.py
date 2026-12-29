"""Shopping placement changes are list edits, never recipe or catalog edits."""
import json
from pathlib import Path

import pytest
from flask import session

from test_shopping_editor import (shop, packages, kitchen, studio, wheat_recipe, rules_app, reviewed,
                                  recipe_client, URL, run_browser, CART, post, change, shopping, plans)
from PushShoppingList.services import shopping_sections as sections


def seed(shop, count=3, selected="current"):
    names = ["red wine vinegar", "olive oil", "lemon"] + [f"Supply {i}" for i in range(count-3)]
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        doc = plans.load_shopping_plans()
        if selected == "current":
            shopping.save_items(["=== MISC ===", *names])
            doc["lists"].append(dict(id=selected, name="Current shopping list", checked={}, contributions=[]))
        record = next(r for r in doc["lists"] if r["id"] == selected)
        record["contributions"].append(dict(
            id="meal:lunch", recipe_name="Garden salad", recipe_url=URL, servings=4,
            items=[dict(id=n, name=n, section="MISC", quantity="1 tbsp") for n in names]))
        plans._save(doc)
    client = shop.client
    state = client.get(CART).json
    return state if selected == "current" else post(client, state, action="preferences", list=selected)


def test_automatic_placement_and_extras(shop):
    c = shop.client
    state = seed(shop)
    entries = post(c, state, action="preview_items",
                   text="6 tbsp red wine vinegar\nPaper widget\n=== Picnic ===\nolive oil")["entries"]
    first, unknown, custom = entries
    assert first["section"] == "OILS & VINEGARS" and first["placement"] == "automatic"
    assert unknown["section"] == "MISC" and unknown["suggestion"]["confidence"] == 0
    assert custom["section"] == "Picnic" and custom["placement"] == "manual"
    assert c.get(CART).json["revision"] == state["revision"]
    post(c, state, 409, additions=[dict(first, section="MISC", mode="separate")])
    post(c, state, 400, freehand=True, additions=[dict(first, mode="combine")])
    result = post(c, state, freehand=True, additions=[
        dict(first, mode="separate"), dict(custom, mode="separate"), dict(name="balsamic vinegar")])
    rows = {r["name"]: r for r in result["rows"]}
    assert rows["red wine vinegar"] == state["rows"][0]
    assert not rows["red wine vinegar"].get("manual_added")
    extra = rows["red wine vinegar (extra)"]
    assert extra["display_name"] == "red wine vinegar" and extra["manual_added"]
    assert extra["section"] == rows["balsamic vinegar"]["section"] == "OILS & VINEGARS"
    assert rows["olive oil (extra)"]["section"] == "Picnic"
    assert rows["olive oil (extra)"]["section_confirmed"]
    assert extra["primary"]["display"] == "6 tbsp"
    assert c.get(CART).json["rows"] == result["rows"]


@pytest.mark.parametrize("selected", ["current", "second"])
def test_move_review_preserves_sources_history_and_quantities(shop, selected):
    c = shop.client
    with c.session_transaction() as auth:
        auth.update(user_id="user-a", admin_csrf="test")
    state = seed(shop, selected=selected)
    state = post(c, state, changes=[change(state["rows"][0], "total", entry="5 tbsp")],
                 additions=[dict(name="white vinegar", section="Picnic")])
    review = post(c, state, action="review_sections")
    assert review["confirmed"] == 1
    assert c.get(CART).json["revision"] == state["revision"]
    moves = [dict(id=m["id"], section=m["section"], suggested=m["section"]) for m in review["moves"]
             if m["name"] in ("olive oil", "red wine vinegar") and m["selected"]]
    assert len(moves) == 2
    post(c, state, 400, section_moves=moves + [moves[0]])
    post(c, state, 400, section_moves=[moves[0], dict(moves[1], section="Bogus")])
    assert c.get(CART).json["rows"] == state["rows"]
    result = post(c, state, section_moves=moves)
    post(c, state, 409, section_moves=moves)
    before = {r["quantity_id"]: r for r in state["rows"]}
    for row in result["rows"]:
        old = before[row["quantity_id"]]
        assert row == (dict(old, section="OILS & VINEGARS", section_confirmed=True)
                       if row["name"] in ("olive oil", "red wine vinegar") else old)
    assert not any(m["id"] in {r["id"] for r in moves}
                   for m in post(c, result, action="review_sections")["moves"])
    headers = {"X-Viewer-User-Id": "user-a", "X-CSRF-Token": "test"}
    endpoint = "/api/edit-history?area=shopping"
    for direction, expected in (("undo", state), ("redo", result)):
        history = c.get(endpoint+"&record="+selected, headers=headers).json
        entry = history[direction][0]
        assert entry["label"] == "Reorganize by Store Section"
        assert c.post(endpoint, headers=headers, json=dict(record=selected, id=entry["id"],
                                                          direction=direction)).status_code == 200
        assert c.get(CART).json["rows"] == expected["rows"]


def test_confirmed_alias_and_local_override(shop, monkeypatch):
    c = shop.client
    state = c.get(CART).json
    monkeypatch.setattr(sections.master, "ingredient_master_records_for_items", lambda batch: {
        "by_normalized_name": {"red wine vinegar": dict(store_section_user_confirmed=True, store_section="PRODUCE")}})
    result = post(c, state, action="preview_items", name="Red wine vinegar")
    assert result["suggestion"]["source"] == "master"
    assert result["suggestion"]["section"] == "PRODUCE"
    saved = post(c, state, additions=[dict(name="Red wine vinegar", placement="manual", section="MISC")])
    assert saved["rows"][-1]["section"] == "MISC"
    assert saved["rows"][-1]["section_confirmed"]


def test_shopping_names_and_quantity_independence(shop):
    c = shop.client
    state = c.get(CART).json
    cases = {
        "red wine vinegar": "OILS & VINEGARS", "rice vinegar": "OILS & VINEGARS",
        "avocado oil": "OILS & VINEGARS", "milk": "DAIRY & EGGS", "garlic powder": "SPICES & SEASONINGS",
        "broccoli foil": "MISC", "strawberries": "PRODUCE", "toilet paper": "HOUSEHOLD",
        "frozen blueberries": "FROZEN", "eggs": "DAIRY & EGGS", "chicken broth": "CANNED",
    }
    preview = post(c, state, action="preview_items", text="\n".join(cases))
    assert {e["name"]: e["section"] for e in preview["entries"]} == cases
    saved = post(c, state, additions=[dict(name=name, section="MISC") if name == "red wine vinegar"
                                      else dict(name=name) for name in cases])
    assert {r["name"]: r["section"] for r in saved["rows"] if r.get("manual_added")} == cases
    milk = next(r for r in saved["rows"] if r["name"] == "milk")
    assert milk["manual_added"] and any(source.get("url") for source in milk["sources"])
    assert any(source.get("addition") for source in milk["sources"])
    vinegar = next(r for r in saved["rows"] if r["name"] == "rice vinegar")
    manual = vinegar["sources"][0]["addition"]
    moved = post(c, saved, changes=[change(vinegar, "manual", source=manual["source"],
                                          item=dict(manual, section="Picnic"))])
    vinegar = next(r for r in moved["rows"] if r["name"] == "rice vinegar")
    assert vinegar["section_confirmed"] and vinegar["section"] == "Picnic"
    assert vinegar["sources"][0]["addition"]["source"] == manual["source"]
    assert "rice vinegar" not in [m["name"] for m in post(c, moved, action="review_sections")["moves"]]


def test_reorganize_individual_moves_preserve_packages_and_unselected_items(shop):
    c = shop.client
    state = seed(shop)
    offer = next(o for o in state["offers"] if not o["disabled"])
    state = post(c, state, action="quantity", offer=offer["id"], quantity=2)
    review = post(c, state, action="review_sections")
    assert review["skipped"] == 1
    move = next(m for m in review["moves"] if m["name"] == "lemon")
    result = post(c, state, section_moves=[dict(id=move["id"], suggested=move["section"], section="HOUSEHOLD")])
    assert [r for r in state["rows"] if r["name"] != "lemon"] == [
        r for r in result["rows"] if r["name"] != "lemon"]
    assert next(r for r in result["rows"] if r["name"] == "lemon")["section"] == "HOUSEHOLD"
    assert post(c, result, action="quantity", offer=offer["id"], quantity=1)["rows"][0]["quantity"] == 1


def test_sections_browser(shop):
    state = seed(shop, 226)
    assert len(state["rows"]) == 226
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "shopping_sections.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value), url=URL))
    assert result == {"ok": True}
