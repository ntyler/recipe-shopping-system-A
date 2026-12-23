"""Discovery uses isolated workspace files, the real job database schema and a stub provider."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from PushShoppingList.services import recipe_discovery as discovery, job_service, job_queue_service
from test_ingredient_image_lightbox import run_browser
from test_mobile_recipes import recipe_client, rules_app

BASE = "/api/recipe-discovery"


@pytest.fixture
def studio(recipe_client, monkeypatch, tmp_path):
    calls, usage = [], []
    # The editor test fixture stubs metadata writes. Exercise the actual title index.
    monkeypatch.setattr(discovery.recipe_edit_service, "save_recipe_url_name", discovery.recipe_url_service.save_recipe_url_name)
    monkeypatch.setattr(job_service, "JOBS_DB_PATH", tmp_path / "jobs.sqlite3")
    monkeypatch.setattr(job_queue_service, "redis_url_configured", lambda: False)
    monkeypatch.setattr(job_queue_service, "app_is_production", lambda: False)
    monkeypatch.setattr(job_queue_service, "thread_fallback_enabled", lambda: False)
    monkeypatch.setattr(job_queue_service, "inline_jobs_enabled", lambda: False)
    monkeypatch.setattr(discovery, "openai_usage_dashboard_for_user", lambda user: {})
    monkeypatch.setattr(discovery, "get_openai_client", lambda: None)
    monkeypatch.setattr(discovery, "record_openai_usage", lambda *a, **k: usage.append(a[1]))
    monkeypatch.setattr(discovery, "available_pantry", lambda: [{"ingredient_name": "organic potato"}])

    def generate(_, payload, **kwargs):
        data = json.loads(payload["messages"][-1]["content"])
        calls.append(data)
        sample = {"title": "Papas doradas", "cuisine": "Peruvian", "category": "Dinner",
                  "prep_minutes": 5, "cook_minutes": 15, "estimated_kcal": 240, "servings": 2,
                  "reason": "A quick skillet dinner.", "description": "Crisp potatoes and herbs.",
                  "source": "https://invented.invalid", "ingredients": [
                      {"ingredient": name, "quantity": "1", "unit": "cup"} for name in ("organic potato", "parsley")]}
        result = {"ideas": [dict(sample, title="Potato dip", ingredients=[{"ingredient": "citric acid"}]),
                            sample, dict(sample, title="Papas Dóradas"), dict(sample, title="Papas a la Huancaina")]}
        if data.get("previous_titles"):
            result["ideas"].append(dict(sample, title="Green rice"))
        if "ingredients" in data and isinstance(data["ingredients"], list):
            result = {"steps": ["Slice the potatoes.", "Cook in a skillet and add parsley."]}
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(result)))])

    monkeypatch.setattr(discovery, "throttled_chat_completion", generate)
    return SimpleNamespace(client=recipe_client, calls=calls, usage=usage)


def submit(client, **data):
    response = client.post(BASE, json=dict(consent=True, **data))
    assert response.status_code == 200, response.data
    result = response.get_json()
    if result.get("local"):
        result = client.post(BASE + "/" + result["job"], json={"action": "run"}).get_json()
    assert result["status"] == "completed", result
    return result


def test_review_first(studio, rules_app):
    client = studio.client
    assert client.get(BASE).get_json()["scope"] == "My Profile"
    assert client.post(BASE, json={"query": "Peruvian"}).status_code == 400
    search = submit(client, query="Peruvian")
    assert search == submit(client, query="Peruvian")
    assert studio.calls == [{"request": "Peruvian"}]
    assert len(studio.usage) == 1
    good, conflict = search["ideas"]
    assert good["title"] == "Papas doradas" and good["missing"] == ["parsley"]
    assert "No citric acid" in conflict["conflicts"] and "source" not in good
    assert "steps" not in good and not good["conflicts"]
    more = submit(client, query="Peruvian", more=search["job"])
    assert [i["title"] for i in more["ideas"]] == ["Green rice"]
    detail = submit(client, action="preview", job=search["job"], index=good["index"])
    assert len(detail["ideas"][0]["preview"]["instructions"]) == 2
    endpoint = BASE + "/" + detail["job"]
    other = rules_app.test_client()
    with other.session_transaction() as session:
        session["user_id"] = "user-b"
    assert other.get(endpoint).status_code == 404
    assert other.post(endpoint, json={"action": "save"}).status_code == 404
    cards = "/sections/current-recipes?view=cards"
    assert len(client.get(cards).get_json()["cards"]) == 14
    assert client.post(endpoint, json={"action": "shopping"}).get_json()["added"] == 1
    result = client.post(endpoint, json={"action": "save", "new_book": "Weekend"}).get_json()
    assert result["existing"] is False
    after = client.get(cards).get_json()["cards"]
    assert any(c["name"] == good["title"] for c in after), [(c["name"], c["url"]) for c in after]
    assert client.post(endpoint, json={"action": "save"}).get_json()["existing"]
    saved = client.get(cards).get_json()["cards"]
    assert len(saved) == 15
    assert next(c for c in saved if c["url"] == result["url"])["book"] == "Weekend"


def test_limits_and_privacy(studio, monkeypatch):
    client = studio.client
    result = submit(client, query="Favorites", pantry=True, favorites=True)
    assert studio.calls[0]["prioritize_pantry"] == ["organic potato"]
    assert studio.calls[0]["inspired_by_favorites"] == ["Papas a la Huancaína"]
    public = job_service.job_for_client(job_service.get_job(result["job"]), include_input=True)
    assert "potato" not in json.dumps(public)
    monkeypatch.setattr(discovery, "openai_usage_dashboard_for_user", lambda user: {"monthly_tokens_remaining": 0})
    assert client.post(BASE, json={"query": "Mexican", "consent": True}).status_code == 429
    assert len(studio.calls) == 1



def test_discovery_browser(studio, rules_app):
    seed_discovery_recipe(rules_app)
    cookie = studio.client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "recipe_discovery.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []



def test_cancel_retry_and_invalid_output(studio, monkeypatch):
    client = studio.client
    args = {"consent": True, "query": "soup"}
    queued = client.post(BASE, json=args).get_json()
    assert queued["job"] == client.post(BASE, json=args).get_json()["job"]
    assert client.post(BASE, json=dict(args, query="pizza")).status_code == 409
    assert client.post("/api/jobs/" + queued["job"] + "/cancel", json={}).status_code == 200
    result = client.post(BASE + "/" + queued["job"], json={"action": "run"}).get_json()
    assert result["status"] == "cancelled" and not studio.calls
    with monkeypatch.context() as patch:
        patch.setattr(discovery, "throttled_chat_completion", lambda *a, **k: None)
        job = client.post(BASE, json=args).get_json()
        response = client.post(BASE + "/" + job["job"], json={"action": "run"}).get_json()
        assert response["status"] == "failed" and "Retry" in response["error"]
    assert submit(client, query="soup")["ideas"]
    monkeypatch.delenv("OPENAI_API_KEY")
    assert client.post(BASE, json=dict(args, query="dessert")).status_code == 503


def test_worker_dispatch_and_rechecks(studio, monkeypatch):
    from PushShoppingList.routes import recipe_routes
    from PushShoppingList.services import job_tasks

    def enqueue(job_id, queue_name_override=""):
        job_service.start_job(job_id)
        job_tasks.run_job_task(job_id)
        return {"ok": True}

    monkeypatch.setattr(job_queue_service, "redis_url_configured", lambda: True)
    monkeypatch.setattr(recipe_routes, "enqueue_job", enqueue)
    result = submit(studio.client, query="household meals", household=True, exclude_saved=False)
    assert result["scope"] == "Entire Household"
    assert any(item["saved_url"] for item in result["ideas"])
    assert studio.calls == [{"request": "household meals"}]
    assert result["ideas"][0]["matched"] == 1
    monkeypatch.setattr(discovery, "available_pantry", lambda: [])
    assert studio.client.get(BASE + "/" + result["job"]).get_json()["ideas"][0]["matched"] == 0
    assert len(studio.calls) == 1


def test_local_search_fields_are_limited():
    from PushShoppingList.routes.main_routes import recipe_search_terms

    terms = recipe_search_terms(
        {"cooking_method": "Roasted", "description": "Crisp", "tags": ["summer"],
         "ingredients": [{"ingredient": "potato", "notes": "PRIVATE"}], "recipe_notes": "PRIVATE"},
        {"restaurant_name": "Pisco"}, {"ingredients": ["parsley"]}, {"section_name": "Sides"})
    assert set(terms.split()) == {"Roasted", "Crisp", "summer", "potato", "Pisco", "parsley", "Sides"}


def seed_discovery_recipe(app):
    from flask import session
    with app.test_request_context("/"):
        session["user_id"] = "user-a"
        url = "https://example.com/dish0"
        discovery.recipe_edit_service.save_recipe_output(url, {
            "source_url": url, "recipe_title": "Papas a la Huancaína", "favorite": True,
            "prep_time": "10 min", "cook_time": "15 min", "servings": "4", "cuisine": "Peruvian",
            "nutrition": {"calories": "350 kcal", "serving_basis": "per serving"},
            "ingredients": [{"ingredient": "organic potato", "quantity": "2", "unit": "cup"},
                            {"ingredient": "parsley", "quantity": "1", "unit": "tbsp"},
                            {"ingredient": "salt", "optional": True}],
            "notes": "private diary",
        })
    return url


def test_local_pantry_filters_and_scoped_shopping(studio, rules_app, monkeypatch):
    url = seed_discovery_recipe(rules_app)
    inventory = [dict(ingredient_name="organic potato", quantity=2, unit="cups", lifecycle_status={"urgency": "soon"})]
    monkeypatch.setattr(discovery, "available_pantry", lambda: inventory)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    args = dict(action="local", pantry=True, soon_only=True, household=True, exclude_saved=True,
                minutes=30, calories=350, servings=4, ingredients="potato", cuisine="Peruvian")
    response = studio.client.post(BASE, json=args)
    assert response.status_code == 200 and response.cache_control.no_store
    assert b"private diary" not in response.data
    data = response.get_json()
    assert data["scope"] == "Entire Household" and data["soon_count"] == 1
    card, = data["ideas"]
    assert card["is_saved"] and card["saved_url"] == url
    assert card["matched"] == 1 and card["percentage"] == 50 and card["total"] == 2
    assert card["soon"] == ["organic potato"] and card["missing"] == ["parsley"]
    assert card["total_minutes"] == 25 and card["estimated_kcal"] == 350
    for extra in ({"only": True}, {"exclude": "parsley"}, {"minutes": 24}, {"calories": 349}, {"servings": 5}):
        assert studio.client.post(BASE, json={**args, **extra}).get_json()["ideas"] == []
    shop = dict(action="shopping_saved", url=url, missing=["untrusted"])
    other = rules_app.test_client()
    with other.session_transaction() as session:
        session["user_id"] = "user-b"
    assert other.post(BASE, json=shop).status_code == 404
    inventory.append(dict(ingredient_name="parsley", quantity=2, unit="tbsp"))
    assert studio.client.post(BASE, json=shop).get_json()["added"] == 0
    inventory.pop()
    assert studio.client.post(BASE, json=shop).get_json()["added"] == 1
    assert studio.client.post(BASE, json=shop).get_json()["added"] == 0
    assert not studio.calls and not studio.usage


def test_matching_shortages_repeated_units_and_safe_swaps():
    inventory = [dict(ingredient_name="rice", quantity="0.5", unit="kg"),
                 dict(ingredient_name="cilantro", quantity=2, unit="cup")]
    items = [{"ingredient": "rice", "quantity": "300", "unit": "g"}] * 2
    matcher = discovery.RecipeMatches(inventory, {}, {"only": True, "substitutions": True})
    match = matcher.assess(items)
    assert match["short"] == ["rice"] and match["matched"] == 1
    assert not matcher.accepts(match) and not matcher.accepts(matcher.assess([]))
    assert matcher.accepts(matcher.assess(items[:1]))
    assert matcher.assess([dict(items[0], unit="cup")])["name_only"] == ["rice"]
    parsley = [{"ingredient": "parsley", "quantity": "1", "unit": "cup"}]
    suggestion = matcher.assess(parsley)
    assert suggestion["missing"] == ["parsley"] and not matcher.accepts(suggestion)
    assert suggestion["swaps"] == [{"instead_of": "parsley", "use": "cilantro"}]
    blocked = {"avoid": [{"terms": ["cilantro"], "label": "Avoid cilantro"}]}
    assert not discovery.RecipeMatches(inventory, blocked, {"substitutions": True, "rules": False}).assess(parsley)["swaps"]


def test_availability_excludes_unusable_and_historical_items(rules_app, monkeypatch):
    from datetime import date
    from PushShoppingList.routes import main_routes
    monkeypatch.setattr(main_routes, "request_local_calendar_date", lambda: date(2026, 6, 20))
    items = [dict(ingredient_name="rice", quantity=2, expiration_date="2026-06-21"),
             dict(ingredient_name="milk", quantity=1, expiration_date="2026-06-19"),
             dict(ingredient_name="eggs", quantity=0),
             dict(ingredient_name="lime", quantity=1, status="used"),
             dict(ingredient_name="beef", quantity=1, status="trashed")]
    monkeypatch.setattr(discovery.pantry_service, "load_pantry_inventory", lambda: {"items": items, "cleanup": items})
    assert [i["ingredient_name"] for i in discovery.available_pantry()] == ["rice"]


def test_soon_and_only_ai_use_explicit_names_and_recheck(studio, monkeypatch):
    inventory = [dict(ingredient_name="organic potato", notes="private", quantity="1", unit="cup",
                      lifecycle_status={"urgency": "urgent"}), dict(ingredient_name="salt")]
    monkeypatch.setattr(discovery, "available_pantry", lambda: inventory)
    data = submit(studio.client, soon_only=True)
    assert studio.calls == [{"request": "Suggest recipes matching these filters.", "use_soon": ["organic potato"]}]
    assert [row["title"] for row in data["ideas"]] == ["Papas doradas"]
    assert not submit(studio.client, only=True)["ideas"]
    assert studio.calls[-1]["only_use_pantry"] is True
    inventory.clear()
    assert studio.client.post(BASE, json=dict(consent=True, soon=True)).status_code == 400
    assert not studio.client.post(BASE, json=dict(action="local", soon_only=True)).get_json()["soon_count"]
    assert len(studio.calls) == 2


def test_use_soon_and_fewest_priorities_are_independent():
    inventory = [dict(ingredient_name="potato", lifecycle_status={"urgency": "soon"}),
                 dict(ingredient_name="salt"), dict(ingredient_name="carrot")]
    matcher = discovery.RecipeMatches(inventory, {}, {"pantry": True})

    def assess(*names):
        return matcher.assess([{"ingredient": name} for name in names])

    complete = assess("carrot", "salt")
    soon = assess("potato", "carrot", "eggs", "onion")
    fewer = assess("salt", "flour")
    unknown = assess()
    assert min([soon, complete, unknown], key=matcher.rank) == complete
    matcher.options["soon"] = True
    assert min([complete, soon, unknown], key=matcher.rank) == soon
    matcher.options = {"fewest": True, "missing_only": True}
    assert not matcher.accepts(complete) and not matcher.accepts(unknown)
    assert min([soon, fewer, unknown], key=matcher.rank) == fewer
    assert unknown["percentage"] is None


def test_saved_swaps_honor_exclusions_and_grouped_replacements():
    matcher = discovery.RecipeMatches([dict(ingredient_name="oats"), dict(ingredient_name="rye")], {},
                                      {"substitutions": True})
    items = [{"ingredient": "flour", "substitutions": [{"components": ["rye", "water"]}, "oats"]}]
    assert matcher.assess(items)["swaps"] == [{"instead_of": "flour", "use": "oats"}]
    matcher.options["exclude"] = "oats"
    assert matcher.assess(items)["swaps"] == []
