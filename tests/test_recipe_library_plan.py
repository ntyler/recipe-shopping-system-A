"""Recipe selection, schedule review and cart changes in a temporary workspace."""
import json
from pathlib import Path

import pytest
from flask import session

from PushShoppingList.services import meal_plan_service as plans, meal_plan_shopping_service as shopping
from PushShoppingList.services import shopping_list_service as cart
from PushShoppingList.services import pantry_service as pantry
from test_recipe_library_cart import change
from test_recipe_library_servings import library, reviewed, recipe_client, rules_app, URL
from test_ingredient_image_lightbox import run_browser

ENDPOINT = "/api/meal-plan/batches/bulk"
OTHER = "https://example.com/dish1"


def dish(url=URL, servings=4, date="2035-01-05"):
    return dict(recipe_url=url, allocations=[dict(date=date, meal_type="dinner", planned_servings=servings)])


def draft(*rows, shop=True, uid="a"):
    return dict(batches=list(rows), request_id=uid*32, cart=shop, pantry=shop, library_action="review")


def review(client, body):
    result = client.post(ENDPOINT, json=body)
    assert result.status_code == 200, result.data
    body.update(library_action="save", review_token=result.json["review_token"])
    return result.json


def save(client, body):
    response = client.post(ENDPOINT, json=body)
    assert response.status_code == 201, response.data
    return response


def schedule(client, url=URL):
    return client.get("/api/meal-plan", query_string=dict(recipe_url=url)).json["meals"]


def test_together_retry_and_history(library):
    with library.session_transaction() as state:
        state["admin_csrf"] = "test-token"
    body = draft(dish(), dish(OTHER, 6))
    data = review(library, body)
    assert not schedule(library)
    assert len(data["lines"]) == 3, data
    assert "8" in next(row["need"] for row in data["lines"] if row["name"] == "potato"), data["lines"]
    saved = save(library, body)
    area, record, uid = json.loads(saved.headers["X-Edit-History"])
    assert area == "planner"
    assert library.post(ENDPOINT, json=body).json["repeated"]
    assert len(schedule(library)) == len(schedule(library, OTHER)) == 1
    assert library.post(ENDPOINT, json=draft(dish(), uid="b")).status_code == 400
    for direction in ["undo", "redo"]:
        response = library.post("/api/edit-history?area=planner",
                                headers={"X-CSRF-Token": "test-token", "X-Viewer-User-Id": "user-a"},
                                json=dict(record=record, id=uid, direction=direction))
        assert response.status_code == 200, response.data
        assert len(schedule(library)) == (direction == "redo")
        status = library.get("/api/recipe-library/cart").json
        assert bool(status["recipes"][URL]["planned"]) == (direction == "redo")


def test_separate_and_adjust(library):
    body = draft(dish(), dish(OTHER, 2, "2035-01-06"), shop=False)
    assert not review(library, body)["lines"]
    save(library, body)
    assert schedule(library, OTHER)[0]["date"] == "2035-01-06"
    assert not library.get("/api/recipe-library/cart").json["recipes"][URL]["planned"]
    meta = library.post("/api/meal-plan/recipes", json=dict(urls=[URL], library=True)).json["recipes"][0]
    meal = meta["scheduled"][0]
    update = dict(dish(servings=7), adjust_id=meal["id"], revision=meal["revision"])
    body = draft(update, shop=False, uid="b")
    review(library, body)
    save(library, body)
    assert [m["planned_servings"] for m in schedule(library)] == [7]
    assert library.post(ENDPOINT, json=draft(update, uid="c")).status_code == 409


def test_partial_failure_and_stale_review(library, monkeypatch):
    assert library.post(ENDPOINT, json=draft(dish(), dish(OTHER, 0))).status_code == 400
    body = draft(dish())
    review(library, body)
    assert library.post(ENDPOINT, json={**body, "pantry": False}).status_code == 409
    with monkeypatch.context() as patch:
        def fail(*args):
            raise OSError("simulated disk failure")
        patch.setattr(shopping, "_save", fail)
        assert library.post(ENDPOINT, json=body).status_code == 503
    assert not schedule(library)
    save(library, body)
    assert len(schedule(library)) == 1


def test_library_plan_browser(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        plans.add_meal_plan_member("Alex")
        plans.add_meal_plan_member("Sam")
    cookie = library.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "recipe_library_plan.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []


@pytest.mark.parametrize("use_pantry", [True, False])
def test_pantry_once_and_plan_only_sources(rules_app, library, use_pantry):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        lot = pantry.normalize_pantry_item(dict(ingredient_name="potato", quantity=5, unit="each"))
        pantry.save_pantry_inventory(dict(items=[lot]))
        stock = pantry.load_pantry_inventory()
    body = dict(draft(dish(), dish(OTHER, 6)), pantry=use_pantry)
    lines = review(library, body)["lines"]
    potatoes = next(line for line in lines if line["name"] == "potato")
    assert potatoes["buy"] == ("3" if use_pantry else "8"), potatoes
    save(library, body)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert pantry.load_pantry_inventory() == stock
        from PushShoppingList.services import recipe_library_plan as service
        final = service._rows(service.history.read("shopping"), plans.load_meal_plan())
        assert next(row["pantry"]["buy"] for row in final if row["name"] == "potato") == potatoes["buy"]


def test_preserves_manual_direct_and_adjusted_sources(rules_app, library):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        cart.save_items(["crema"])
        manual = dict(id="by-hand", recipe_url="", recipe_name="Added by you", added_by_user=True,
                      items=[dict(id="extra", name="crema", quantity="1 cup")])
        shopping._save(dict(lists=[dict(id="current", name="Current", checked={}, contributions=[manual])]))
    change(library, dict(url=URL, action="add"))
    body = draft(dish())
    lines = review(library, body)["lines"]
    assert {line["name"]: line["need"] for line in lines} == {"potato":"8", "crema":"3 cups"}, lines
    save(library, body)
    meal = library.post("/api/meal-plan/recipes", json=dict(urls=[URL], library=True)).json["recipes"][0]["scheduled"][0]
    body = draft(dict(dish(servings=8), adjust_id=meal["id"], revision=meal["revision"]), uid="b")
    lines = review(library, body)["lines"]
    assert {line["name"]: line["need"] for line in lines} == {"potato":"12", "crema":"4 cups"}, lines
    save(library, body)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        sources = shopping.load_shopping_plans()["lists"][0]["contributions"]
        assert manual in sources and len(sources) == 2
    status = library.get("/api/recipe-library/cart").json["recipes"][URL]
    assert status["planned"] and status["direct"]


@pytest.mark.parametrize("store, writer", [(cart, "save_items"), (shopping, "_save")])
def test_interrupted_cart_retry_never_schedules_twice(library, monkeypatch, store, writer):
    body = draft(dish(), dish(OTHER))
    review(library, body)
    # Simulate a process exiting at either write in the cart transaction.
    with monkeypatch.context() as patch:
        def interrupted(*args, **kwargs):
            raise SystemExit
        patch.setattr(store, writer, interrupted)
        with pytest.raises(SystemExit):
            library.post(ENDPOINT, json=body)
    assert len(schedule(library)) == 1
    assert library.post(ENDPOINT, json=body).json["repeated"]
    assert len(schedule(library)) == len(schedule(library, OTHER)) == 1
    assert library.get("/api/recipe-library/cart").json["recipes"][URL]["planned"]


def test_multiple_dates_same_batch_and_stale_cart(rules_app, library):
    first = dish()
    first["allocations"].extend([dict(date="2035-01-06", meal_type="lunch", planned_servings=2),
                                 dict(date="2035-01-06", meal_type="dinner", planned_servings=3)])
    body = draft(first, dish(OTHER, 6))
    lines = review(library, body)["lines"]
    potato = next(row for row in lines if row["name"] == "potato")
    assert potato["need"] == "13" and len(potato["sources"]) == 2
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        cart.save_items(["apples"])
    assert library.post(ENDPOINT, json=body).status_code == 409
    assert not schedule(library)
    body["library_action"] = "review"
    review(library, body)
    save(library, body)
    assert len(schedule(library)) == 3

