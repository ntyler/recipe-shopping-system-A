"""Recipe Preview uses the same private, current membership as Recipes."""
import json
from pathlib import Path

import pytest
from flask import session

from PushShoppingList.services import recipe_edit_service as editor, recipe_quantity_service as quantities
from test_ingredient_image_lightbox import run_browser
from test_recipe_library_cart import CART, change
from test_recipe_library_plan import (
    OTHER, URL, dish, draft, library, recipe_client, review, reviewed, rules_app, save,
)


def membership(client, url=URL):
    response = client.get("/api/meal-plan", query_string=dict(recipe_url=url, membership=1))
    assert response.status_code == 200 and response.cache_control.no_store
    data = response.json
    cards = client.get(CART).json
    assert data["cart"] == cards["recipes"][url]
    assert data["meal_plan"] == cards["meal_plans"].get(url)
    return data["cart"], data["meal_plan"]


def test_active_membership_and_contributions(rules_app, library):
    library.set_cookie("ai_pantry_local_date", "2035-01-02")
    cart, plan = membership(library)
    assert not cart["direct"] and not cart["planned"] and not plan
    change(library, dict(url=URL, action="add", quantity=2))
    cart, plan = membership(library)
    assert cart["direct"] and cart["quantity"] == 2 and not plan
    body = draft(dish(OTHER), shop=False)
    review(library, body)
    save(library, body)
    cart, plan = membership(library, OTHER)
    assert not cart["direct"] and not cart["planned"] and plan["occurrence_count"] == 1
    body = draft(dish(), uid="b")
    review(library, body)
    save(library, body)
    cart, plan = membership(library)
    assert cart["direct"] and cart["planned"] and plan["next_occurrence"]["date"] == "2035-01-05"
    alias = library.get("/api/meal-plan", query_string=dict(recipe_url=URL + "/", membership=1)).json
    assert alias["cart"] == cart and alias["meal_plan"] == plan
    lookup = library.post("/api/meal-plan/recipes", json=dict(urls=[URL + "/"], library=True, active_only=True))
    assert lookup.json["recipes"][0]["url"] == URL
    assert len(lookup.json["recipes"][0]["scheduled"]) == 1
    details = library.get(CART, query_string=dict(recipe_url=URL))
    assert details.cache_control.no_store and details.json["cart"] == cart
    crema = next(line for line in details.json["lines"] if line["name"] == "crema")
    assert {s["planned"] for s in crema["sources"]} == {True, False}, crema
    assert "3" in crema["need"]
    change(library, dict(url=URL, action="remove"))
    cart, plan = membership(library)
    assert not cart["direct"] and cart["planned"] and plan
    protected = library.get(CART, query_string=dict(recipe_url=URL)).json["lines"]
    assert protected and all(s["planned"] for line in protected for s in line["sources"])
    rejected = library.post(CART + "/review", json={"recipes": [dict(url=URL, action="remove")]})
    assert rejected.status_code == 409
    library.set_cookie("ai_pantry_local_date", "2035-01-06")
    cart, plan = membership(library)
    assert cart["planned"] and not plan


def test_private_membership(rules_app, library):
    change(library, dict(url=URL, action="add"))
    guest = rules_app.test_client()
    query = dict(recipe_url=URL, membership=1)
    for path in (CART, "/api/meal-plan"):
        assert guest.get(path, query_string=query).status_code in (401, 403)
        assert library.get(path, query_string=dict(query, viewer_user_id="user-b")).status_code == 403
    assert library.post("/api/meal-plan/batches?viewer_user_id=user-b", json=dish()).status_code == 403
    guest.get("/guest/start")
    assert not guest.get(CART, query_string=query).json["lines"]
    assert not guest.get("/api/meal-plan", query_string=query).json["cart"]["direct"]
    result = library.get("/api/meal-plan", query_string=dict(recipe_url=URL)).json
    assert "meal_plan" not in result and "cart" not in result


def test_preview_can_schedule_a_saved_cookbook_recipe_by_its_source_link(rules_app, library):
    from PushShoppingList.services import recipe_url_service as urls

    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        urls.remove_recipe_url(URL)
    library.set_cookie("ai_pantry_local_date", "2035-01-02")
    response = library.post("/api/meal-plan/batches", json=dish(URL + "/"))
    assert response.status_code == 201, response.json
    assert response.json["meals"][0]["recipe_url"] == URL
    cart, plan = membership(library)
    assert plan["occurrence_count"] == 1 and not cart["direct"] and not cart["planned"]
    unknown = library.post("/api/meal-plan/batches", json=dish("https://example.com/unlisted"))
    assert unknown.status_code == 400


@pytest.mark.parametrize("adding", [True, False], ids=["add", "manage"])
def test_preview_membership_browser(rules_app, library, adding):
    library.set_cookie("ai_pantry_local_date", "2035-01-02")
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        recipe = quantities.load_saved_recipe_output(URL)
        editor.save_recipe_output(URL, dict(recipe, cover_image={"url": "/fixture-cover/0"}))
    if not adding:
        change(library, dict(url=URL, action="add", quantity=2))
        body = draft(dish(date="2035-01-02"), shop=False)
        review(library, body)
        save(library, body)
    cookie = library.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "recipe_preview_membership.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value, "adding": adding,
    })
    assert result["errors"] == []
