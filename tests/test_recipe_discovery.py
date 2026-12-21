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
