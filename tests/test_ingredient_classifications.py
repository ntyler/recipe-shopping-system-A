"""Regression coverage for reviewed section and name corrections. Uses a private SQLite file."""
import json
from pathlib import Path
import sqlite3

import pytest
from flask import session

from test_shopping_editor import (shop, packages, kitchen, studio, wheat_recipe, rules_app, reviewed,
                                  recipe_client, URL, run_browser, CART, post, shopping, plans)
from PushShoppingList.services import recipe_master_data_service as master, recipe_extract_service as parser
from PushShoppingList.services import shopping_sections as sections
from test_recipe_master_data_service import configure_master_db

API = "/api/master-data/ingredients/classifications"
HEADERS = {"X-Viewer-User-Id": "user-a", "X-CSRF-Token": "test"}


@pytest.mark.parametrize("line, food, prep", [
    ("2 boneless, skinless chicken breasts", "boneless, skinless chicken breasts", None),
    ("fresh, ripe tomatoes", "fresh, ripe tomatoes", None),
    ("chicken breast, sliced into thin strips", "chicken breast", "sliced into thin strips"),
    ("red onion, finely chopped", "red onion", "finely chopped"),
    ("lemon-lime soda, chilled", "lemon-lime soda", "chilled"),
])
def test_preparation(line, food, prep):
    row = parser.parse_structured_ingredient_line(line)
    assert (row["ingredient"], row["preparation"]) == (food, prep)


def test_shared_products(tmp_path, monkeypatch):
    configure_master_db(monkeypatch, tmp_path)
    groups = {
        "BEVERAGES": ["lemon-lime soda", "orange soda", "apple juice", "sparkling water"],
        "MEAT & SEAFOOD": ["boneless, skinless chicken breasts", "chicken thigh"],
        "CANNED": ["chicken broth"], "SAUCES & CONDIMENTS": ["tomato sauce"],
        "OILS & VINEGARS": ["avocado oil", "rice vinegar", "red wine vinegar"],
        "SPICES & SEASONINGS": ["onion powder", "garlic powder"],
        "PRODUCE": ["fresh strawberries", "fresh garlic"], "FROZEN": ["frozen strawberries"],
        "BAKING": ["baking soda"], "MISC": ["foil", "cup", "boneless"],
    }
    expected = {n: k for k, names in groups.items() for n in names}
    assert {n: parser.classify_store_section(n) for n in expected} == expected
    assert {n: v["section"] for n, v in sections.classify(expected).items()} == expected


@pytest.fixture
def classified(shop, monkeypatch, tmp_path):
    path = configure_master_db(monkeypatch, tmp_path)
    with shop.client.session_transaction() as auth:
        auth.update(user_id="user-a", admin_csrf="test")
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        master.sync_recipe_master_records(URL, user_id="user-a", recipe_data={"ingredients": [
            dict(ingredient=n, buy_as=n, quantity=2, unit="tbsp") for n in ("boneless", "lemon-lime soda", "skinless", "cup")]})
        with sqlite3.connect(path) as db:
            db.execute("""UPDATE ingredients SET store_section_user_confirmed=0, store_section_source='legacy',
                store_section=CASE name WHEN 'boneless' THEN 'MEAT & SEAFOOD'
                  WHEN 'lemon-lime soda' THEN 'PRODUCE' ELSE 'MISC' END""")
            for table in ("recipe_ingredients", "recipe_ingredient_option_items"):
                db.execute(f"""UPDATE {table} SET original_recipe_text='boneless, skinless chicken breasts',
                    store_section='MISC', store_section_user_confirmed=0, store_section_source='legacy'
                    WHERE ingredient_id=(SELECT id FROM ingredients WHERE name='boneless')""")
        shopping.save_items(["=== MISC ===", "boneless", "=== PRODUCE ===", "lemon-lime soda"])
        plans._save(dict(lists=[dict(id="second", name="Weekly", checked={"soda": True}, contributions=[
            dict(id="linked", recipe_name="Dinner", recipe_url=URL, servings=2,
                 items=[dict(id="soda", name="lemon-lime soda", quantity="1 bottle")])])]))
    return shop, path


def request(c, action, status=200, **body):
    res = c.post(API, headers=HEADERS, json=dict(action=action, **body))
    assert res.status_code == status, res.get_data(as_text=True)[:500]
    return res.json


def test_review_preserves_identity_and_history(classified):
    shop, path = classified
    c = shop.client
    initial = path.read_bytes()
    before = c.get(CART).json
    assert next(r for r in before["rows"] if r["name"] == "boneless")["section"] == "MEAT & SEAFOOD"
    assert c.post(API, json=dict(action="preview")).status_code == 403
    preview = request(c, "preview")
    assert path.read_bytes() == initial
    issues = {i["name"]: i for i in preview["issues"]}
    assert issues["boneless"]["proposed_name"] == "boneless, skinless chicken breasts"
    assert not issues["skinless"]["proposed_name"]
    assert issues["lemon-lime soda"]["section"] == "BEVERAGES"
    assert {r["id"] for r in issues["lemon-lime soda"]["lists"]} == {"second", "current"}
    changes = [dict(id=issues[n]["id"], section=issues[n]["section"], rename=n=="boneless")
               for n in ("boneless", "lemon-lime soda")]
    request(c, "apply", 400, revision=preview["revision"], changes=changes+[changes[0]])
    assert path.read_bytes() == initial
    request(c, "apply", revision=preview["revision"], changes=changes)
    request(c, "apply", 409, revision=preview["revision"], changes=changes)
    after = c.get(CART).json
    rows = {r["name"]: r for r in after["rows"]}
    assert rows["lemon-lime soda"]["section"] == "BEVERAGES"
    assert rows["boneless"]["display_name"] == "boneless, skinless chicken breasts"
    assert rows["boneless"]["primary"] == next(r["primary"] for r in before["rows"] if r["name"] == "boneless")
    assert rows["boneless"]["sources"] == next(r["sources"] for r in before["rows"] if r["name"] == "boneless")
    assert {r["quantity_id"] for r in before["rows"]} == {r["quantity_id"] for r in after["rows"]}
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = plans.shopping_plan_detail("second", include_groups=True)
        assert saved["groups"][0]["section"] == "BEVERAGES" and saved["groups"][0]["checked"]
    endpoint = "/api/edit-history?area=classifications"
    for direction, expected in (("undo", before), ("redo", after)):
        history = c.get(endpoint+"&record=ingredients", headers=HEADERS).json
        entry = history[direction][0]
        assert c.post(endpoint, headers=HEADERS, json=dict(record="ingredients", id=entry["id"],
                                                          direction=direction)).status_code == 200
        assert c.get(CART).json["rows"] == expected["rows"]


def test_item_modes(classified):
    shop, path = classified
    c = shop.client
    uid = next(r for r in c.get(CART).json["rows"] if r["name"] == "lemon-lime soda")["quantity_id"]
    for mode, expected in (("override", "BAKING"), ("master", "PRODUCE"), ("automatic", "BEVERAGES"),
                           ("master", "PRODUCE"), ("update", "BEVERAGES")):
        item = request(c, "item", item=uid, list="current")
        request(c, "place", revision=item["revision"], item=uid, list="current",
                mode=mode, section="BEVERAGES" if mode=="update" else "BAKING")
        assert next(r for r in c.get(CART).json["rows"] if r["quantity_id"]==uid)["section"] == expected


def test_protected_assignments_aliases_and_scoping(classified):
    shop, path = classified
    c = shop.client
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        custom = master.create_ingredient_store_section("Special orders", "basket", user_id="user-a")
        assert custom["ok"]
        master.sync_recipe_master_records(URL, user_id="user-b", recipe_data={"ingredients": [
            dict(ingredient="boneless", store_section="BAKING"), dict(ingredient="tablespoons")]})
    with sqlite3.connect(path) as db:
        db.execute("""UPDATE ingredients SET store_section='SPECIAL ORDERS', store_section_user_confirmed=1
                      WHERE user_id='user-a' AND name='lemon-lime soda'""")
        db.execute("""UPDATE recipe_ingredients SET store_section='BAKING', store_section_user_confirmed=1,
                      store_section_source='recipe_override' WHERE user_id='user-a' AND buy_as='lemon-lime soda'""")
    state = c.get(CART).json
    soda = next(r for r in state["rows"] if r["name"] == "lemon-lime soda")
    assert soda["section"] == "BAKING"
    assert post(c, state, action="preview_items", name="lemon-lime soda")["suggestion"]["section"] == "SPECIAL ORDERS"
    assert not any(m["name"] == "lemon-lime soda" for m in post(c, state, action="review_sections")["moves"])
    first = request(c, "item", list="current", item=soda["quantity_id"])
    request(c, "place", list="current", item=soda["quantity_id"], revision=first["revision"],
            mode="override", section="HOUSEHOLD")
    assert next(r for r in c.get(CART).json["rows"] if r["name"] == "lemon-lime soda")["section"] == "HOUSEHOLD"
    review = request(c, "preview")
    assert review["counts"]["scanned"] == 4 and review["counts"]["protected"] == 1
    assert not any(i["name"] == "tablespoons" for i in review["issues"])
    assert c.post(API, headers={**HEADERS, "X-Viewer-User-Id": "user-b"}, json={"action":"preview"}).status_code == 403


def test_duplicate_and_ambiguous_renames_do_not_merge(classified):
    shop, path = classified
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        master.sync_recipe_master_records("https://example.com/poultry", user_id="user-a",
            recipe_data={"ingredients":[dict(ingredient="boneless, skinless chicken breasts")]})
    preview = request(shop.client, "preview")
    issue = next(i for i in preview["issues"] if i["name"]=="boneless")
    assert issue["duplicate"]
    request(shop.client, "apply", 400, revision=preview["revision"],
            changes=[dict(id=issue["id"], section=issue["section"], rename=True)])
    with sqlite3.connect(path) as db:
        db.execute("UPDATE recipe_ingredients SET original_recipe_text='boneless, pork chops' WHERE ingredient_id=?",
                   (issue["id"],))
    preview = request(shop.client, "preview")
    assert not next(i for i in preview["issues"] if i["name"]=="boneless")["proposed_name"]


def test_review_rejects_stale_edit_and_history_conflict(classified):
    shop, path = classified
    c = shop.client
    preview = request(c, "preview")
    issue = next(i for i in preview["issues"] if i["name"]=="lemon-lime soda")
    edits = [dict(id=issue["id"], section="BEVERAGES")]
    with sqlite3.connect(path) as db:
        db.execute("UPDATE ingredients SET store_section='MISC' WHERE id=?", (issue["id"],))
    request(c, "apply", 409, revision=preview["revision"], changes=edits)
    updated = request(c, "preview")
    assert next(i for i in updated["issues"] if i["id"]==issue["id"])["high"]
    request(c, "apply", revision=updated["revision"], changes=edits)
    endpoint = "/api/edit-history?area=classifications"
    entry = c.get(endpoint+"&record=ingredients", headers=HEADERS).json["undo"][0]
    with sqlite3.connect(path) as db:
        db.execute("UPDATE ingredients SET store_section='PRODUCE' WHERE id=?", (issue["id"],))
    assert c.post(endpoint, headers=HEADERS, json=dict(record="ingredients", id=entry["id"],
                                                     direction="undo")).status_code == 409
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT store_section FROM ingredients WHERE id=?", (issue["id"],)).fetchone()[0] == "PRODUCE"


def test_classification_browser(classified):
    shop, _ = classified
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "ingredient_classifications.cjs"
    assert run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                       dict(cookie=dict(name=cookie.key, value=cookie.value), url=URL)) == {"ok": True}
