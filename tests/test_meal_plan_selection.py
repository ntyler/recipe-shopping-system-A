"""Occurrence selection uses temporary account data and the real planner, pantry and cart."""
import json
from pathlib import Path

import pytest
from flask import session

from PushShoppingList.services import meal_plan_service as plans, pantry_service as pantry
from PushShoppingList.services import meal_plan_shopping_service as shopping
from PushShoppingList.services import recipe_edit_service as editor
from test_recipe_library_servings import library, reviewed, recipe_client, rules_app, URL
from test_ingredient_image_lightbox import run_browser

API = "/api/meal-plan/selection"
OTHER = "https://example.com/dish1"


@pytest.fixture
def planner(library, rules_app):
    with library.session_transaction() as state:
        state["admin_csrf"] = "test-token"
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        rows = [dict(id=uid, recipe_url=url, recipe_name=title, date="2035-01-0"+str(index+1),
                     meal_type="dinner", planned_servings=amount, ingredient_base_servings=1,
                     ingredients=[dict(ingredient="rice", quantity="1", unit="cup")])
                for index, (uid, url, title, amount) in enumerate([
                    ("a", URL, "Chicken and rice", 2), ("b", OTHER, "Rice salad", 3),
                    ("c", URL, "Chicken and rice", 2), ("d", URL, "Chicken and rice", 1)])]
        for row in rows[2:]:
            row.update(batch_id="batch", plan_id="plan")
        plans.save_meal_plan(dict(meals=rows, batches=[
            dict(id="batch", recipe_name="Chicken and rice", recipe_url=URL, batch_servings=4, plan_id="plan",
                 prep_steps=[dict(id="task", date="2035-01-02", instruction="Wash rice", completed=True)])],
            plans=[dict(id="plan", created_at="2026")]))
        pantry.save_pantry_inventory(dict(items=[
            pantry.normalize_pantry_item(dict(ingredient_name="rice", quantity=2, unit="cup"))]))
    return library


def submit(client, ids, action, **options):
    body = dict(meal_ids=list(ids), action=action, options=options, stage="review")
    review = client.post(API, json=body)
    assert review.status_code == 200, review.data
    assert "blocked" not in review.json, review.json
    body.update(stage="apply", review_token=review.json["review_token"])
    result = client.post(API, json=body)
    assert result.status_code == 200, result.data
    assert client.post(API, json=body).status_code in (400, 409)
    return review.json, json.loads(result.headers["X-Edit-History"])[2]


def reverse(client, uid, direction="undo"):
    result = client.post("/api/edit-history?area=planner",
                         headers={"X-CSRF-Token":"test-token", "X-Viewer-User-Id":"user-a"},
                         json=dict(direction=direction, record="", id=uid))
    assert result.status_code == 200, result.data


def test_shift_copy_remove(planner, rules_app):
    shift = dict(date="2035-01-08", meal_type="lunch")
    _, move = submit(planner, "a", "move", values={"a":shift})
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert plans.load_meal_plan()["meals"][0]["date"] == shift["date"]
    reverse(planner, move)
    reverse(planner, move, "redo")
    _, copy = submit(
        planner, "cd", "copy", values={"c":dict(shift, meal_type="dinner"), "d":dict(shift, date="2035-01-09")})
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        doc = plans.load_meal_plan()
        assert len(doc["meals"]) == 6 and len(doc["plans"]) == 2
        assert doc["batches"][0]["prep_steps"][0]["completed"]
        assert not doc["batches"][1]["prep_steps"][0]["completed"]
        assert doc["meals"][4]["batch_id"] != "batch"
    reverse(planner, copy)
    _, remove = submit(planner, "ac", "remove")
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        doc = plans.load_meal_plan()
        assert [m["id"] for m in doc["meals"]] == ["b", "d"]
        assert doc["batches"][0]["batch_servings"] == 2
    reverse(planner, remove)


def test_shop_and_resize(planner, rules_app):
    preview, uid = submit(planner, "ab", "cart", pantry=True)
    line = preview["lines"][0]
    assert "5" in line["need"] and "3" in line["buy"], line
    reverse(planner, uid)
    reverse(planner, uid, "redo")
    resized, uid = submit(planner, "ab", "adjust", values={"a":4, "b":2})
    assert len(resized["cart_changes"]) == 2
    reverse(planner, uid)
    reverse(planner, uid, "redo")
    preview, uid = submit(planner, "cd", "cart", pantry=False)
    assert preview["batches"] == 1
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert len(shopping.load_shopping_plans()["lists"][0]["contributions"]) == 3
        assert pantry.load_pantry_inventory()["items"][0]["quantity"] == 2


def test_single_meal_and_batch_changes_follow_current_cart_and_undo(planner, rules_app):
    submit(planner, "abcd", "cart", pantry=False)

    def amounts():
        with rules_app.test_request_context("/"):
            session["user_id"] = "user-a"
            current = next(l for l in shopping.load_shopping_plans()["lists"] if l["id"] == "current")
            return {c["id"]:c["items"][0]["quantity"] for c in current["contributions"] if c.get("kind")}

    old = amounts()
    result = planner.patch("/api/meal-plan/a", json={"planned_servings": 5})
    assert result.status_code == 200, result.data
    assert amounts()["meal:a"].startswith("5 ")
    reverse(planner, json.loads(result.headers["X-Edit-History"])[2])
    assert amounts() == old
    for path, ref in (("b", "meal:b"), ("batches/batch", "batch:batch")):
        result = planner.delete("/api/meal-plan/" + path)
        assert result.status_code == 200, result.data
        assert amounts() == {k:v for k,v in old.items() if k != ref}
        reverse(planner, json.loads(result.headers["X-Edit-History"])[2])
        assert amounts() == old


def test_cook_and_reverse(planner, rules_app):
    data, uid = submit(planner, "ab", "cook", servings={"meal:a":1})
    assert len(data["cooking"]) == 2
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert pantry.load_pantry_inventory()["items"][0]["quantity"] == 0
    reverse(planner, uid)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert pantry.load_pantry_inventory()["items"][0]["quantity"] == 2
    reverse(planner, uid, "redo")
    batch, uid = submit(planner, "cd", "cook")
    assert len(batch["cooking"]) == 1
    assert planner.post(API,json=dict(stage="review",action="cook",meal_ids=["d"])).json["blocked"]


def test_guards(planner):
    body = dict(stage="review", action="remove", meal_ids=["a", "b"])
    for ids in ([], ["a", "a"], ["not-mine"]):
        assert planner.post(API, json=dict(body,meal_ids=ids)).status_code in (400,409)
    assert planner.post(API+"?viewer_user_id=user-b",json=body).status_code == 403
    review = planner.post(API,json=body)
    assert planner.post(API,json=dict(body,stage="apply",review_token="bad")).status_code == 409
    assert planner.post(API,json=dict(body,action="adjust",options=dict(values={"a":0,"b":1}))).status_code == 400
    submit(planner, "a", "adjust", values={"a":5})
    assert planner.post(API,json=dict(body,stage="apply",review_token=review.json["review_token"])).status_code == 409


def test_inferred_badges_for_prep_outside_meal_week_and_undated_batches(planner, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipe = editor.load_recipe_output_metadata(URL)
        editor.save_recipe_output(URL, dict(recipe, source_type="menu_item_inferred"))
        plan = plans.load_meal_plan()
        plan["batches"][0]["prep_steps"][0]["date"] = "2034-12-31"
        plans.save_meal_plan(plan)
    week = planner.get("/api/meal-plan/calendar?meal_week=2034-12-31")
    assert week.data.count(b'class="planner-inferred"') == 1
    prep = planner.get("/api/planning/week?view=prep&week_start=2034-12-25").get_json()
    assert prep["prep_steps_by_day"]["2034-12-31"][0]["ai_inferred"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        plan["batches"][0]["prep_steps"] = []
        plans.save_meal_plan(plan)
    prep = planner.get("/api/planning/week?view=prep&week_start=2035-01-01").get_json()
    assert prep["unscheduled_prep_batches"][0]["ai_inferred"]


def test_create_meal_plan_card(planner, rules_app):
    cookie = planner.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "planner_create.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"name": cookie.key, "value": cookie.value}, timeout=300)
    assert result["errors"] == []


def test_browser(planner, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        editor.save_recipe_output(URL, dict(editor.load_recipe_output_metadata(URL), ai_inferred=True))
    cookie = planner.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "planner_selection.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})",
                         {"name": cookie.key, "value": cookie.value})
    assert result["errors"] == []


def test_family_portions_and_partial_copy(planner, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        plan = plans.load_meal_plan()
        plan["members"] = [dict(id="one", name="First"), dict(id="two", name="Second")]
        plan["meals"][2].update(portion_mode="family", member_portions=[
            dict(member_id="one", name_snapshot="First", servings=0.5),
            dict(member_id="two", name_snapshot="Second", servings=1.5)])
        plans.save_meal_plan(plan)
    data, _ = submit(planner, "c", "adjust", values={"c":4})
    assert data["changes"][0]["after"]["people"] == [
        dict(name="First", servings=1), dict(name="Second", servings=3)]
    assert any("2035-01-04" in line for line in data["warnings"])
    submit(planner, "c", "copy", values={"c":dict(date="2035-01-10", meal_type="lunch")})
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        doc = plans.load_meal_plan()
        assert doc["meals"][-1]["member_portions"] == doc["meals"][2]["member_portions"]
        assert doc["batches"][0]["batch_servings"] == 6
        assert doc["batches"][1]["batch_servings"] == 4
        assert doc["batches"][1]["prep_steps"][0]["date"] == "2035-01-09"
        assert doc["meals"][3]["planned_servings"] == 1


def test_remove_preserves_manual_and_unrelated_contributions(planner, rules_app):
    from PushShoppingList.services import shopping_list_service
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        manual = dict(id="by-hand", recipe_url="", recipe_name="Added by you", added_by_user=True,
                      items=[dict(id="extra", name="rice", quantity="1 cup")])
        shopping_list_service.save_items(["rice"])
        shopping._save(dict(lists=[dict(id="current", name="Current", checked={}, contributions=[manual])]))
    submit(planner, "abc", "cart", pantry=False)
    submit(planner, "ac", "remove")
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        contributions = {c["id"]:c for c in shopping.load_shopping_plans()["lists"][0]["contributions"]}
        assert set(contributions) == {"by-hand", "meal:b", "batch:batch"}
        assert contributions["by-hand"] == manual
        assert contributions["batch:batch"]["items"][0]["quantity"].startswith("2")
        assert contributions["meal:b"]["items"][0]["quantity"].startswith("3")
        assert shopping_list_service.load_items() == ["rice"]


def test_collision_and_cooking_override(planner, rules_app):
    move = dict(stage="review", action="move", meal_ids=["a"],
                options={"values":{"a":dict(date="2035-01-03", meal_type="dinner")}})
    assert planner.post(API, json=move).status_code == 400
    review = planner.post(API, json=dict(stage="review", action="cook", meal_ids=["a","b"])).json
    keys = [item["lines"][0]["key"] for item in review["cooking"]]
    assert keys[0] != keys[1]
    submit(planner, "ab", "cook", amounts={keys[0]:"1/2", keys[1]:""})
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        inventory = pantry.load_pantry_inventory()
        assert float(inventory["items"][0]["quantity"]) == 1.5
        assert set(inventory["reconciliation"]["completed"]) == {"meal:a", "meal:b"}


def test_no_op_and_stale_inventory(planner, rules_app):
    for action, value in [("adjust",2), ("move",dict(date="2035-01-01",meal_type="dinner"))]:
        response = planner.post(API, json=dict(stage="review", action=action, meal_ids=["a"],
                                               options=dict(values={"a":value})))
        assert response.json["blocked"] == "No changes needed."
    body = dict(stage="review", action="cook", meal_ids=["a", "b"])
    preview = planner.post(API, json=body)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        stock = pantry.load_pantry_inventory()
        stock["items"][0]["quantity"] = 3
        pantry.save_pantry_inventory(stock)
    changed = planner.post(API, json=dict(body, stage="apply", review_token=preview.json["review_token"]))
    assert changed.status_code == 409
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        stock = pantry.load_pantry_inventory()
        assert stock["items"][0]["quantity"] == 3
        assert not stock.get("reconciliation", {}).get("completed")
