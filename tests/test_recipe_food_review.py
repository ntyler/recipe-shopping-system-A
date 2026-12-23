import json
from pathlib import Path

import pytest
from flask import session

from PushShoppingList.services import recipe_edit_service as edit, recipe_food_review as review
from test_ingredient_image_lightbox import run_browser
from test_mobile_recipes import recipe_client
from test_rules_editor import rules_app

URL = "https://example.com/dish0"


@pytest.fixture
def reviewed(rules_app, recipe_client, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    # The general save fixture uses a single flat output directory. Use actual
    # account-scoped paths under its temporary user-data root for this check.
    from PushShoppingList.services import recipe_extract_service, storage_service
    output = storage_service.scoped_extractor_data_path("output")
    monkeypatch.setattr(edit, "OUTPUT_FOLDER", output)
    monkeypatch.setattr(recipe_extract_service, "OUTPUT_FOLDER", output)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        output.mkdir(parents=True, exist_ok=True)
        edit.save_recipe_output(URL, {
            "source_url": URL, "recipe_title": "Chilcano",
            "ingredients": [
                {"ingredient": "cilantro", "quantity": "1", "unit": "cup", "preparation": "chopped"},
                {"ingredient": "fish broth OR water", "original_text": "2 cups fish broth OR water",
                 "quantity": "2", "unit": "cup"},
                {"ingredient": "citric acid", "original_text": "1 tsp citric acid", "quantity": "1", "unit": "tsp"},
            ],
            "instructions": ["Combine the ingredients and simmer."],
        })
    return recipe_client


def test_food_review_counts_ingredients_not_rule_matches():
    rules = {"avoid": [{"label": "No milk", "terms": ["milk"]}],
             "review": [{"label": "Check brand", "terms": ["milk"]}]}
    result = review.summary({"ingredients": ["milk OR water", "milk", "milk"]}, rules)
    assert result["count"] == result["conflicts"] == 3
    assert all(reason in result["marker"] for reason in ("No milk", "Check brand", "Pick one option"))


def test_review_checks_scoped_draft_and_rejects_conflicting_suggestions(reviewed, monkeypatch):
    result = reviewed.post("/api/recipe_preview", json={"url": URL, "include_food_review": True}).get_json()
    groups = result["food_review"]["groups"]
    assert [next(iter(g.values()))[0]["status"] for g in groups] == ["clear", "review", "conflict"]
    assert "food_review" not in result["recipe"]
    html = reviewed.get("/sections/current-recipes").get_data(as_text=True)
    cards = json.loads(html.split("data-library-index>", 1)[1].split("</script>", 1)[0])
    assert cards[0]["review"] == 2 and cards[0]["conflicts"] == 1
    url = "/api/recipe_preview/food-review"
    payload = {"url": URL, "item": {"ingredient": "citric acid"}}
    monkeypatch.setattr(review, "ai_names", lambda name: ["citric acid", "sodium nitrate", "lemon juice", "Lemon Juice"])
    assert not reviewed.post(url, json=payload).json["alternatives"]
    result = reviewed.post(url, json={**payload, "ai": True}).json
    assert [a["name"] for a in result["alternatives"]] == ["lemon juice"]
    assert result["alternatives"][0]["verify"] == ["Certified organic"]
    other = reviewed.application.test_client()
    with other.session_transaction() as s:
        s["user_id"] = "user-b"
    assert other.post(url, json=payload).status_code == 404


def test_quick_food_review_browser(rules_app, reviewed, monkeypatch):
    monkeypatch.setattr(review, "ai_names", lambda name: ["lemon juice", "sodium nitrate"])
    cookie = reviewed.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "recipe_food_review.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = edit.load_recipe_output(URL)
        assert [item["ingredient"] for item in saved["ingredients"]] == ["cilantro", "water", "lemon juice"]
        assert not review.summary(saved, review.profile_context()[1])["needs_review"]


def test_switching_profiles_rechecks_the_same_draft(reviewed):
    from test_personal_profiles import change
    member = change(reviewed, "create", name="Avery")["people"][-1]["id"]
    change(reviewed, "select", people=[member])
    payload = {"url": URL, "include_food_review": True}

    def last_row():
        response = reviewed.post("/api/recipe_preview", json=payload).json["food_review"]
        return next(iter(response["groups"][-1].values()))[0]

    assert last_row()["status"] == "clear"
    change(reviewed, "select", people=[member, "me"])
    assert last_row()["status"] == "conflict"
    assert last_row()["issues"][0]["profiles"] == "My Profile"


def test_review_ai_is_opt_in_and_receives_no_private_context(reviewed, monkeypatch):
    from types import SimpleNamespace
    from PushShoppingList.services import food_review_alternative_service as provider, recipe_discovery
    calls = []

    def completion(client, payload, **kwargs):
        calls.append(payload["messages"][-1]["content"])
        answer = {"alternatives": [{"ingredient": "citric acid"}, {"ingredient": "chives"}]}
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(answer)))])

    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    monkeypatch.setattr(provider, "throttled_chat_completion", completion)
    monkeypatch.setattr(provider, "get_openai_client", lambda: None)
    monkeypatch.setattr(provider, "record_openai_usage", lambda *a, **kw: None)
    monkeypatch.setattr(recipe_discovery, "check_allowance", lambda: None)
    payload = {"url": URL, "item": {"ingredient": "parsley", "notes": "Private information"}}
    path = "/api/recipe_preview/food-review"
    assert reviewed.post(path, json=payload).json["alternatives"]
    assert not calls
    payload["ai"] = True
    response = reviewed.post(path, json=payload).json
    assert len(calls) == 1 and "parsley" in calls[0]
    for private in ("My Profile", "Private information", "Certified organic", "No citric acid", URL):
        assert private not in calls[0]
    assert "citric acid" not in [option["name"] for option in response["alternatives"]]
    monkeypatch.delenv("OPENAI_API_KEY")
    fallback = reviewed.post(path, json=payload).json
    assert fallback["message"] and fallback["alternatives"] and len(calls) == 1
