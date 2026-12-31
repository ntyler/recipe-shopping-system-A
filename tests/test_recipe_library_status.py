"""Upcoming meals are independent of cart contributions and the cached recipe index."""
import json
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest
from flask import session

from PushShoppingList.services import meal_plan_service as plans, pantry_service as pantry
from PushShoppingList.services import recipe_library_plan as service
from PushShoppingList.services import recipe_edit_service as editor, recipe_quantity_service as quantities
from test_ingredient_image_lightbox import run_browser
from test_recipe_library_cart import CART, change
from test_recipe_library_index import cards
from test_recipe_library_plan import (
    ENDPOINT, OTHER, URL, dish, draft, library, recipe_client, review, reviewed, rules_app, save,
)


def entry(url, day, slot="dinner", **extra):
    return dict(recipe_url=url, recipe_name="Same name", date=day, meal_type=slot, planned_servings=4, **extra)


def upcoming(client, url=URL):
    response = client.post("/api/meal-plan/recipes", json=dict(urls=[url], library=True, active_only=True))
    assert response.status_code == 200 and response.cache_control.no_store
    return response.json["recipes"][0]["scheduled"]


def test_occurrences_calendar_boundaries_and_cache(rules_app, library):
    library.set_cookie("ai_pantry_local_date", "2035-01-07")  # Sunday
    assert not library.get(CART).json["meal_plans"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        plans.add_meal(entry(URL, "2035-01-06"))
        plans.add_meal(entry(URL, "2035-01-07", "snack"))
        plans.add_meal(entry(URL, "2035-01-07", "dinner"))
        plans.add_meal(entry(URL + "/", "2035-01-07", "lunch", prep_notes="private note"))
        plans.add_meal(entry(URL, "2035-01-14"))
        plans.add_meal(entry(OTHER, "2035-01-15"))
    response = library.get(CART)
    assert response.cache_control.no_store and "private note" not in response.text
    summary = response.json["meal_plans"]
    assert summary[URL] == dict(occurrence_count=4, this_week=True, next_week=True,
                                next_occurrence=dict(date="2035-01-07", meal_type="lunch"))
    assert not summary[OTHER]["this_week"] and not summary[OTHER]["next_week"]
    assert [m["meal_type"] for m in upcoming(library)] == ["lunch", "dinner", "snack", "dinner"]
    for path in ["/recipes", "/sections/current-recipes"]:
        page = {c["url"]: c for c in cards(library.get(path))}
        assert page[URL]["meal_plan"] == summary[URL]
        assert not page[URL]["cart"]["planned"]
    library.set_cookie("ai_pantry_local_date", "2035-01-08")
    monday = library.get(CART).json["meal_plans"]
    assert monday[URL]["occurrence_count"] == 1 and monday[URL]["this_week"]
    assert monday[OTHER]["next_week"]
    assert library.get(CART + "?viewer_user_id=user-b").status_code == 403
    guest = rules_app.test_client()
    guest.get("/guest/start")
    assert not guest.get(CART).json["meal_plans"]
    assert guest.post("/api/meal-plan/recipes", json=dict(urls=[URL], library=True, active_only=True)).json["recipes"] == []
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-b"
        assert not service.membership([URL], date(2035, 1, 7))


def test_remove_single_occurrence_cart_and_history(rules_app, library):
    library.set_cookie("ai_pantry_local_date", "2035-01-01")
    with library.session_transaction() as state:
        state["admin_csrf"] = "test-token"
    change(library, dict(url=OTHER, action="add"))
    first = dish()
    first["allocations"].extend(dish(date="2035-01-07")["allocations"])
    body = draft(first)
    review(library, body)
    save(library, body)
    status = library.get(CART).json
    assert list(status["meal_plans"]) == [URL]
    assert status["recipes"][OTHER]["direct"] and status["recipes"][URL]["planned"]
    meal, second = upcoming(library)
    assert meal["batch_count"] == 2 and meal["batch_servings"] == 8 and meal["in_cart"]
    path = "/api/meal-plan/" + meal["id"]
    assert library.delete(path, headers={"If-Match": '"stale"'}).status_code == 409
    assert len(upcoming(library)) == 2
    response = library.delete(path, headers={"If-Match": '"' + meal["revision"] + '"'})
    assert response.status_code == 200
    assert [m["id"] for m in upcoming(library)] == [second["id"]]
    assert library.get(CART).json["recipes"] == status["recipes"]
    area, record, uid = json.loads(response.headers["X-Edit-History"])
    assert area == "planner"
    for direction, expected in [("undo", 2), ("redo", 1)]:
        response = library.post("/api/edit-history?area=planner",
                                headers={"X-CSRF-Token": "test-token", "X-Viewer-User-Id": "user-a"},
                                json=dict(record=record, id=uid, direction=direction))
        assert response.status_code == 200
        assert library.get(CART).json["meal_plans"][URL]["occurrence_count"] == expected
    assert library.delete("/api/meal-plan/" + second["id"]).status_code == 200
    final = library.get(CART).json
    assert not final["meal_plans"] and final["recipes"] == status["recipes"]


def test_completed_batch_and_standalone_are_history_only(rules_app, library):
    library.set_cookie("ai_pantry_local_date", "2035-01-01")
    first = dish()
    first["allocations"].extend(dish(date="2035-01-07")["allocations"])
    body = draft(first, shop=False)
    review(library, body)
    save(library, body)
    meal = upcoming(library)[0]
    edit = draft(dict(dish(servings=6), adjust_id=meal["id"], revision=meal["revision"]), shop=False, uid="b")
    edit["active_only"] = True
    review(library, edit)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        other = plans.add_meal(entry(OTHER, "2035-01-05"))
        completed = {"meal:" + other["id"]: "done", "batch:" + meal["batch_id"]: "done"}
        pantry.save_pantry_inventory(dict(items=[], reconciliation={"completed": completed}))
    assert not library.get(CART).json["meal_plans"]
    assert not upcoming(library) and not upcoming(library, OTHER)
    assert library.post(ENDPOINT, json=edit).status_code == 409
    assert library.delete("/api/meal-plan/" + meal["id"],
                          headers={"If-Match": '"' + meal["revision"] + '"'}).status_code == 409
    assert len(library.post("/api/meal-plan/recipes", json=dict(urls=[URL], library=True))
               .json["recipes"][0]["scheduled"]) == 2


def test_large_collection_reads_plan_and_inventory_once(monkeypatch):
    urls = [f"https://example.com/{i}" for i in range(3000)]
    meals = [dict(entry(url, "2035-01-02"), id=str(i)) for i, url in enumerate(urls)]
    read = Mock(return_value={"meals": meals})
    inventory = Mock(return_value={"items": []})
    monkeypatch.setattr(plans, "load_meal_plan", read)
    monkeypatch.setattr(pantry, "load_pantry_inventory", inventory)
    assert len(service.membership(urls, date(2035, 1, 1))) == len(urls)
    read.assert_called_once()
    inventory.assert_called_once()


@pytest.fixture
def scheduled_library(rules_app, library):
    today = date(2035, 1, 2)
    library.set_cookie("ai_pantry_local_date", today.isoformat())
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        alex = plans.add_meal_plan_member("Alex")
        recipe = quantities.load_saved_recipe_output(URL)
        editor.save_recipe_output(URL, dict(recipe, cover_image={"url": "/fixture-cover/0"}))
        plans.add_meal(entry(URL, today.isoformat(), "breakfast", prep_notes="Pack extra sauce"))
        plans.add_meal(entry(URL, (today + timedelta(days=1)).isoformat(), "lunch", portion_mode="family",
                             member_portions=[dict(member_id=alex["id"], name_snapshot="Alex", servings=4)]))
    body = draft(dish(OTHER, 6, today.isoformat()))
    review(library, body)
    save(library, body)
    change(library, dict(url="https://example.com/dish2", action="add"))
    return library


def test_home_status_is_batched_private_and_matches_library(scheduled_library, rules_app, monkeypatch):
    from PushShoppingList.routes import main_routes

    client = scheduled_library
    full = client.get(CART).json
    recent = client.get(CART + "?view=recent")
    assert recent.cache_control.private and recent.cache_control.no_store
    assert len(recent.json["recipes"]) == 4
    assert recent.json["recipes"] == {f"https://example.com/dish{i}": full["recipes"][f"https://example.com/dish{i}"]
                                     for i in range(4)}
    read_plan = Mock(wraps=plans.load_meal_plan)
    monkeypatch.setattr(main_routes, "load_meal_plan", read_plan)
    monkeypatch.setattr(plans, "load_meal_plan", read_plan)
    home = json.loads(client.get("/").text.split("data-recent-index>", 1)[1].split("</script>", 1)[0])
    read_plan.assert_called_once()
    for card in home:
        assert card["cart"] == recent.json["recipes"][card["url"]]
        assert card["meal_plan"] == recent.json["meal_plans"].get(card["url"])
        assert "ingredients" not in card and card["has_ingredients"]
    other = rules_app.test_client()
    with other.session_transaction() as s:
        s["user_id"] = "user-b"
    assert other.get(CART + "?view=recent").json == dict(ok=True, recipes={}, meal_plans={})


@pytest.mark.parametrize("scenario", ["recipe_library_status", "home_recipe_actions", "home_recipe_selection"])
def test_schedule_browser(rules_app, scheduled_library, scenario):
    library = scheduled_library
    cookie = library.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / (scenario + ".cjs")
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []

