"""Full results and quick search share the current account's saved-recipe state."""
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from flask import session

from PushShoppingList.services import global_search_service as search, recipe_edit_service as editor
from PushShoppingList.services import recipe_ingredient_service as ingredients
from PushShoppingList.services import recipe_library_cart as cart, recipe_library_plan as plan
from PushShoppingList.services import recipe_url_service as urls, shopping_list_service as shopping
from test_cookbook_membership import URLS, collection, library, recipe_client, reviewed, rules_app, scheduled_library
from test_ingredient_image_lightbox import run_browser
from test_ingredient_options import buttermilk_requirement
from test_recipe_library_cart import change

API = "/api/search/membership?viewer_user_id="
RESULTS = "/search?viewer_user_id=user-a"
EXTRA = "manual://recipes/extra"


@pytest.fixture
def results(collection, rules_app, monkeypatch):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        for link in URLS[:4]:
            recipe = editor.load_recipe_output_metadata(link)
            editor.save_recipe_output(link, dict(recipe, favorite=True))
        editor.save_recipe_output(EXTRA, dict(source_url=EXTRA, recipe_title="Brunch pancakes",
                                             servings="4", ingredients=[buttermilk_requirement()],
                                             instructions=["Mix the batter."], source_type="ai_generated"))
        urls.add_recipe_urls([EXTRA])
        urls.save_recipe_url_name(EXTRA, "Brunch pancakes")
        shopping.save_recipe_option_selections(EXTRA, {"ingredient-buttermilk": "milk-lemon"})
        shopping.add_items(["lemon juice"])
    # These isolated recipes don't include image files. Exercise both the app
    # thumbnail and fallback icon paths without using live recipe images.
    monkeypatch.setattr(search, "cover_image_url", lambda link:
                        "/static/images/ai-pantry-home-hero.png" if link == URLS[0] else "")
    search.clear_global_search_cache()
    yield collection
    search.clear_global_search_cache()


def test_saved_search_results_scope_and_batch(results, rules_app, monkeypatch):
    links = [*URLS, URLS[2] + "/", EXTRA, "https://example.com/stub", "unknown", "http://["]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        urls.save_recipe_urls([*URLS[:4], EXTRA])  # Leave two older recipes in cookbooks only.
    for viewer in ("user-b", "user-a&viewer_user_id=user-a", ""):
        assert results.post(API + viewer, json={"urls": links}).status_code == 403
    for bad in (None, [None], [""], "url", URLS * 5):
        assert results.post(API + "user-a", json={"urls": bad}).status_code == 400
    other = rules_app.test_client()
    assert other.post(API, json={"urls": links}).status_code in (401, 403)
    other.get("/guest/start")
    assert not any(other.post(API, json={"urls": links}).json["recipes"].values())
    with other.session_transaction() as s:
        s.clear()
        s["user_id"] = "user-b"
    assert not any(other.post(API + "user-b", json={"urls": links}).json["recipes"].values())
    carts, plans = Mock(wraps=cart.status), Mock(wraps=plan.membership)
    monkeypatch.setattr(cart, "status", carts)
    monkeypatch.setattr(plan, "membership", plans)
    response = results.post(API + "user-a", json={"urls": links})
    assert response.cache_control.private and response.cache_control.no_store
    assert all(word not in response.text for word in ("Pack extra sauce", "Alex", "buttermilk"))
    states = response.json["recipes"]
    assert states[URLS[2] + "/"] == states[URLS[2]]
    assert all(states[link] is None for link in links[-3:])
    assert states[EXTRA]["has_choices"] and states[URLS[3]]["cart"]["quantity"] == 1.5
    assert [bool(states[link]["meal_plan"]) for link in URLS] == [True, True, False, False, False, False]
    assert states[URLS[0]]["meal_plan"]["occurrence_count"] == 2
    assert states[URLS[1]]["cart"]["planned"] and not states[URLS[1]]["cart"]["direct"]
    assert states[URLS[2]]["cart"]["direct"] and not states[URLS[2]]["cart"]["planned"]
    carts.assert_called_once()
    plans.assert_called_once()
    assert len(carts.call_args.args[0]) == 7


def test_search_projection_and_dynamic_status_are_independent(results, rules_app):
    path = "/api/global-search?viewer_user_id=user-a&q=supper"
    before = results.get(path).json
    assert {g["key"] for g in before["groups"]} >= {"recipes", "cookbooks"}
    assert "meal_plan" not in str(before)
    for query in ("&q=supper", "&q=supper&type=recipes", "&favorites=1"):
        page = results.get(RESULTS + query)
        assert page.status_code == 200 and page.cache_control.no_store
        for link in URLS[:4]:
            assert page.text.count(f'data-search-membership="{link}"') == 1
        assert page.text.count('id="searchCart"') == 1
    assert 'data-search-membership=' not in results.get(RESULTS + "&q=supper&type=cookbooks").text
    change(results, dict(url=EXTRA, action="add", quantity=1))
    assert results.post(API + "user-a", json={"urls": [EXTRA]}).json["recipes"][EXTRA]["cart"]["direct"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert "buttermilk" not in shopping.load_items()
        assert shopping.load_recipe_option_selections(EXTRA) == {"ingredient-buttermilk": "milk-lemon"}
    change(results, dict(url=EXTRA, action="remove"))
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert "lemon juice" in shopping.load_items()
    results.set_cookie("ai_pantry_local_date", "2035-01-04")
    assert results.post(API + "user-a", json={"urls": [URLS[0]]}).json["recipes"][URLS[0]]["meal_plan"] is None


def test_search_excludes_unavailable_recipes(results, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        flags = [dict(owner_user_id="user-b"), dict(archived_at="2030-01-01"), dict(deleted_at="2030-01-01"),
                 dict(recipe_status="stub"), dict(needs_ai_recipe=True), dict(source_type="menu_item_stub")]
        for url, fields in zip(URLS, flags):
            editor.save_recipe_output(url, dict(editor.load_recipe_output_metadata(url), **fields))
    assert not any(results.post(API + "user-a", json={"urls": URLS}).json["recipes"].values())


def test_ingredient_match_uses_recipe_identity_and_respects_guest_scope(results, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        index = ingredients.load_recipe_ingredients()
        index[EXTRA] = dict(url=EXTRA, name="Brunch pancakes", ingredients=["buttermilk"])
        ingredients.save_recipe_ingredients(index)
    page = results.get(RESULTS + "&q=buttermilk&type=recipes")
    assert f'data-search-membership="{EXTRA}"' in page.text
    guest = rules_app.test_client()
    guest.get("/guest/start")
    assert EXTRA not in guest.get("/search?q=buttermilk").text
    assert guest.post(API, json={"urls": [EXTRA]}).json["recipes"][EXTRA] is None


def test_recent_imported_recipes_keep_full_identity(results, rules_app):
    prefix = "https://example.com/lunch?location=" + "a" * 210 + "&menu_item="
    links = [prefix + suffix for suffix in ("1", "2")]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        urls.add_recipe_urls(links)
        for link in links:
            editor.save_recipe_output(link, dict(source_url="https://example.com/lunch", recipe_record_url=link,
                                                 recipe_title="Garden salad", ingredients=[{"ingredient": "lettuce"}]))
    change(results, dict(url=links[1], action="add"))
    for link in links:
        saved = results.post("/api/global-search/recent?viewer_user_id=user-a", json={"group": "recipes", "id": link})
        assert saved.status_code == 200 and saved.json["result"]["id"] == link
    recent = results.get("/api/global-search?viewer_user_id=user-a").json["groups"][0]["results"]
    assert [row["id"] for row in recent] == links[::-1]
    states = results.post(API + "user-a", json={"urls": links}).json["recipes"]
    assert not states[links[0]]["cart"]["direct"] and states[links[1]]["cart"]["direct"]


def test_search_actions(results, rules_app):
    cookie = results.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "search_membership.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []


def selection_session(client):
    assert client.get(RESULTS + "&q=supper").status_code == 200
    with client.session_transaction() as state:
        return state["search_selection"]["id"]


@pytest.fixture
def orchard(results, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        links = [f"https://example.com/orchard/{i}" for i in range(54)]
        urls.add_recipe_urls(links)
        for i, url in enumerate(links):
            title = f"Orchard pie {i}"
            urls.save_recipe_url_name(url, title)
            editor.save_recipe_output(url, dict(source_url=url, recipe_title=title, favorite=i < 2))
        search.clear_global_search_cache()
    return links


def test_search_selection_all_matches(results, orchard):
    links = orchard
    endpoint = "/api/search/matching-recipes?viewer_user_id=user-a&q=orchard"
    token = selection_session(results)
    headers = {"X-Search-Session": token}
    assert results.get(endpoint).status_code == 403
    assert results.get(endpoint.replace("user-a", "user-b"), headers=headers).status_code == 403
    assert results.get(RESULTS + "&q=orchard").text.count("data-search-membership=") == 50
    response = results.get(endpoint, headers=headers)
    assert response.cache_control.no_store
    assert {item["url"] for item in response.json["recipes"]} == set(links)
    assert all(set(item) == {"url", "name"} for item in response.json["recipes"])
    assert results.get(endpoint + "&type=cookbooks", headers=headers).json["recipes"] == []
    favorites = results.get(endpoint + "&favorites=1", headers=headers).json["recipes"]
    assert {item["url"] for item in favorites} == set(links[:2])


def test_search_selection_move_and_revalidation(results, rules_app):
    from PushShoppingList.services import cookbook_service as books
    token = selection_session(results)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = books.load_cookbooks()
        saved["cookbooks"].append(dict(id="archive", name="Archive", recipes=[dict(url=URLS[0], name="Other copy")]))
        books.save_cookbooks(saved)
    body = dict(search_session=token, move=True, urls=[URLS[0], URLS[1]])
    states = results.post(API+"user-a", json=body).json["recipes"]
    assert {book["id"] for book in states[URLS[0]]["sources"]} == {"archive","supper"}
    post = "/api/cookbooks/move_recipes"
    form = dict(search_session=token, viewer_user_id="user-a", search_source=["supper","supper"],
                recipe_urls=body["urls"], cookbook_id="soups")
    assert results.post(post, data=dict(form, search_session="unknown")).status_code == 403
    assert results.post(post, data=dict(form, search_source=["missing","supper"])).status_code == 400
    assert not results.post(post, data=dict(form, cookbook_id="supper",overwrite_existing="1")).json["ok"]
    assert results.post(post, data=form).json["ok"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        updated = books.load_cookbooks()
        assert books.find_cookbook(updated, "archive")["recipes"][0]["name"] == "Other copy"
        assert books.find_cookbook(updated, "soups")["recipes"][1]["menu_price"] == "$10.50"
        assert not set(URLS[:2]).intersection(row["url"] for row in books.find_cookbook(updated, "supper")["recipes"])
        editor.save_recipe_output(URLS[1],dict(editor.load_recipe_output_metadata(URLS[1]), archived_at="2030-01-01"))
    cart_data = dict(search_session=token, recipes=[dict(url=url, action="add") for url in URLS[:2]])
    assert results.post("/api/recipe-library/cart/apply?viewer_user_id=user-a", json=cart_data).status_code == 409
    plan_data = dict(search_session=token, library_action="save", batches=[dict(recipe_url=URLS[1])])
    assert results.post("/api/meal-plan/batches/bulk?viewer_user_id=user-a", json=plan_data).status_code == 400
    with results.session_transaction() as state:
        state.clear()
        state["user_id"] = "user-a"
    assert token != selection_session(results)
    assert results.post(API+"user-a", json=body).status_code == 403


def test_search_selection(results, rules_app, orchard):
    cookie = results.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "search_selection.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []
