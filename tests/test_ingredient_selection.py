"""Bulk ingredient changes, using only the isolated shopping and recipe fixtures."""
import json
from pathlib import Path
import sqlite3

import pytest
from flask import session
from test_ingredient_classifications import (
    API, HEADERS, classified, shop, packages, kitchen, studio, wheat_recipe, rules_app,
    reviewed, recipe_client, request, run_browser, CART, plans,
)


def selection(c, operation, status=200, **body):
    payload = {"owner": "user-a", "scope": "mine", "operation": operation, **body}
    return request(c, "selection", status, **payload)


def registry(path):
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        return {r["name"]: dict(r) for r in db.execute("SELECT * FROM ingredients WHERE user_id='user-a'")}


def test_selection_tools(classified):
    shop, path = classified
    c = shop.client
    rows = registry(path)
    soda = rows["lemon-lime soda"]["id"]
    names = list(r["id"] for r in rows.values())
    assert c.post(API, json={"action":"selection","operation":"choices"}).status_code == 403
    selection(c, "choices", 400, scope="all")
    selection(c, "choices", 400, owner="user-b")
    for ids in ([], [True], [soda, soda], [str(soda)]):
        selection(c, "usage", 400, ids=ids)
    with sqlite3.connect(path) as db:
        foreign = db.execute("UPDATE ingredients SET user_id='user-b' WHERE name='cup' RETURNING id").fetchone()[0]
    selection(c, "review", 409, ids=[soda, foreign], mode="automatic")
    selection(c, "usage", 409, ids=[foreign])
    before = path.read_bytes()
    result = selection(c, "choices", search="soda")
    assert result["filtered"] == [soda]
    assert set(result["all"]) == set(names)-{foreign}
    assert result["bySection"]["PRODUCE"] == [soda]
    assert foreign not in result["groups"]["misc"]
    uses = selection(c, "usage", ids=result["all"])["usage"]
    assert len(uses) == 1 and len(uses[0]["items"]) == 3 and "href" in uses[0]
    assert selection(c, "duplicates", ids=result["all"])["local"]
    assert before == path.read_bytes()


def test_alias_usage_and_duplicate_review_are_read_only(classified):
    shop, path = classified
    c = shop.client
    rows = registry(path)
    soda = rows["lemon-lime soda"]["id"]
    cup = rows["cup"]["id"]
    with sqlite3.connect(path) as db:
        db.execute("""INSERT INTO ingredient_aliases
            (user_id, ingredient_id, alias_name, normalized_alias, created_at, updated_at)
            VALUES ('user-a',?,'Lemon pop','lemon pop','','')""", (soda,))
        db.execute("UPDATE recipe_ingredients SET buy_as='Lemon pop' WHERE ingredient_id=?", (cup,))
        db.execute("""UPDATE ingredients SET name='lemon-lime sodas', normalized_name='lemon-lime sodas'
                      WHERE id=?""", (cup,))
    before = path.read_bytes()
    assert selection(c, "choices", search="Lemon pop")["filtered"] == [soda]
    usage = selection(c, "usage", ids=[soda])["usage"]
    assert len(usage) == 1 and usage[0]["items"][0]["roles"] == ["Buy As","Ingredient"]
    pairs = selection(c, "duplicates", ids=[soda,cup])["pairs"]
    assert len(pairs) == 1 and {pairs[0]["left_id"],pairs[0]["right_id"]} == {soda,cup}
    assert before == path.read_bytes()


def test_bulk_rechecks_rows_before_applying_and_undoing(classified):
    shop, path = classified
    c = shop.client
    ids = [r["id"] for r in registry(path).values()]
    body = dict(ids=ids, mode="manual", section="FROZEN")
    preview = selection(c, "review", **body)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE ingredients SET store_section_user_confirmed=1 WHERE id=?", (ids[-1],))
    before = registry(path)
    selection(c, "apply", 409, revision=preview["revision"], approved=ids, **body)
    assert registry(path) == before
    preview = selection(c, "review", **body)
    selection(c, "apply", revision=preview["revision"], approved=ids, replaceConfirmed=True, **body)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE ingredients SET sort_order=99 WHERE sort_order=0 AND store_section='FROZEN'")
    reordered = registry(path)
    api = "/api/edit-history?area=classifications"
    entry = c.get(api+"&record=ingredients", headers=HEADERS).json["undo"][0]
    response = c.post(api, headers=HEADERS, json=dict(record="ingredients", id=entry["id"], direction="undo"))
    assert response.status_code == 409 and registry(path) == reordered


@pytest.mark.parametrize("mode", ["manual", "automatic"])
def test_review_and_history(classified, mode):
    shop, path = classified
    c = shop.client
    with sqlite3.connect(path) as db:
        db.execute("UPDATE ingredients SET store_section='MISC' WHERE name='lemon-lime soda'")
        db.execute("UPDATE ingredients SET store_section_user_confirmed=1 WHERE name='cup'")
        db.execute("""UPDATE recipe_ingredients SET store_section='BAKING', store_section_source='recipe_override'
                      WHERE ingredient_id=(SELECT id FROM ingredients WHERE name='lemon-lime soda')""")
    before = registry(path)
    soda, cup = (before[name]["id"] for name in ("lemon-lime soda","cup"))
    data = dict(ids=[soda, cup], mode=mode)
    if mode == "manual":
        selection(c, "review", 400, section="UNKNOWN", **data)
        data["section"] = "BEVERAGES"
    preview = selection(c, "review", **data)
    assert before == registry(path)
    by_id = {r["id"]: r for r in preview["rows"]}
    assert by_id[soda]["checked"] and by_id[soda]["section"] == "BEVERAGES"
    assert by_id[soda]["protected"] and not by_id[cup]["checked"]
    assert by_id[cup]["eligible"] == (mode == "manual")
    assert "second" in by_id[soda]["lists"]
    data["revision"] = preview["revision"]
    selection(c, "apply", 400 if mode == "manual" else 409, approved=[soda, cup], **data)
    selection(c, "apply", 409, approved=[soda], **{**data, "revision":"old"})
    assert before == registry(path)
    approved = [soda, cup] if mode == "manual" else [soda]
    result = selection(c, "apply", approved=approved, replaceConfirmed=True, **data)
    assert result["count"] == len(approved)
    after = registry(path)
    assert after["lemon-lime soda"]["store_section_user_confirmed"] == (mode == "manual")
    assert after["lemon-lime soda"]["store_section"] == "BEVERAGES"
    assert after["cup"]["store_section"] == ("BEVERAGES" if mode=="manual" else "MISC")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT store_section FROM recipe_ingredients WHERE ingredient_id=?", (soda,)).fetchone()[0] == "BAKING"
    # The current list has an explicit recipe override. The weekly list follows the master.
    assert next(r for r in c.get(CART).json["rows"] if r["name"]=="lemon-lime soda")["section"] == "BAKING"
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = plans.shopping_plan_detail("second", include_groups=True)
        assert saved["groups"][0]["section"] == "BEVERAGES" and saved["groups"][0]["checked"]
    selection(c, "apply", 409, approved=approved, **data)
    api = "/api/edit-history?area=classifications"
    history = c.get(api+"&record=ingredients", headers=HEADERS).json["undo"]
    assert len(history) == 1 and history[0]["bulk"]
    for direction, expected in [("undo", before), ("redo", after)]:
        response = c.post(api, headers=HEADERS, json=dict(record="ingredients", id=history[0]["id"], direction=direction))
        assert response.status_code == 200, response.json
        assert registry(path) == expected


def test_selection_browser(classified):
    shop, path = classified
    # Use meaningful example names for the section change.
    with sqlite3.connect(path) as db:
        for old, new in [("cup","sparkling water"), ("skinless","orange soda")]:
            db.execute("UPDATE ingredients SET name=?, normalized_name=? WHERE name=?", (new,new,old))
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "ingredient_selection.cjs"
    assert run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                       dict(cookie=dict(name=cookie.key, value=cookie.value)), timeout=280) == {"ok": True}
