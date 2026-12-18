"""All provider traffic is replaced by local responses."""
import json
from io import BytesIO
from types import SimpleNamespace as NS

import pytest
from werkzeug.datastructures import FileStorage

from PushShoppingList.services import adaptive_menu_service as adaptive
from PushShoppingList.services import menu_import_service as menu
from PushShoppingList.services import recipe_extract_service as recipes
from PushShoppingList.services import openai_model_service as models
from PushShoppingList.services import openai_model_health as health
from PushShoppingList.services import openai_usage_service as usage
from PushShoppingList.services.menu_extraction_validation import validate
from test_openai_model_service import ADMIN_USER, configure_model_files

USER = "adaptive-admin"
NAMES = [health.MINI, health.FULL, health.FOCUSED, health.FLAGSHIP, health.IMAGE, "gpt-4o-mini"]
SIMPLE = {"sections": [{"section_name": "Salads", "items": [{"item_name": "Caesar"}]}]}
RECIPE = {"ingredients": [{"ingredient": "lime"}], "instructions": [{"instruction": "Squeeze lime."}]}
DOCUMENT = {"menu_sections": [{"section_name": "Drinks", "items": [{"item_name": "Juice", "recipe": RECIPE}]}]}
MULTILINGUAL = {"sections": [
    {"section_name": "Entrées", "items": [
        {"item_name": "咖喱", "menu_price": "S ¥450 / L ¥600", "menu_description": "野菜"},
        {"item_name": "Ceviche", "price": "€12,50", "description": "Pêche du jour"}]},
    {"section_name": "Desserts", "items": [{"item_name": "Crème brûlée", "menu_price": "€9"}]},
]}


def response(data, finish="stop"):
    return NS(usage=NS(prompt_tokens=1000, completion_tokens=200, prompt_tokens_details=NS(cached_tokens=400)),
              choices=[NS(message=NS(content=data if isinstance(data, str) else json.dumps(data)), finish_reason=finish)])


def save(primary=health.MINI, fallback=health.FULL, original=health.MINI, previous=""):
    return models.update_openai_model_settings_for_admin(ADMIN_USER, {
        "action": "save", "strategy": health.ADAPTIVE, "model_OPENAI_MENU_MODEL": primary,
        "original_OPENAI_MENU_MODEL": original, "original_fallback_OPENAI_MENU_MODEL": previous,
        "adaptive_OPENAI_MENU_MODEL": fallback,
    })


@pytest.fixture
def setup(monkeypatch, tmp_path):
    configure_model_files(monkeypatch, tmp_path, NAMES)
    monkeypatch.setenv("OPENAI_MENU_MODEL", health.MINI)
    monkeypatch.setenv("OPENAI_API_KEY", "mock-only")
    for name in ("MONTHLY_TOKEN_LIMIT", "MONTHLY_BUDGET_USD", "MODEL_RATES_JSON", "FEATURE_COSTS_JSON",
                 "INPUT_COST_PER_1M_TOKENS", "OUTPUT_COST_PER_1M_TOKENS"):
        monkeypatch.delenv("SHOPPING_APP_OPENAI_" + name, raising=False)
    monkeypatch.setattr(adaptive.storage_service, "USER_DATA_DIR", tmp_path / "users")
    monkeypatch.setattr(adaptive.storage_service, "active_user_id", lambda: USER)
    monkeypatch.setattr(models, "fetch_openai_models_from_api", lambda: pytest.fail("network"))
    monkeypatch.setattr(models, "refresh_openai_model_runtime_bindings", lambda: None)
    monkeypatch.setattr(recipes, "resolve_menu_model", lambda: health.MINI)
    monkeypatch.setattr(menu, "resolve_menu_model", lambda: health.MINI)
    monkeypatch.setattr(menu, "resolve_menu_model_source", lambda: "test")
    monkeypatch.setattr(recipes, "resolve_openai_model",
                        lambda *a, **kw: NS(model=health.MINI, source="test", purpose="menu"))
    calls, replies = [], []

    def send(client, payload, **kwargs):
        calls.append(payload)
        assert replies, "unexpected extra attempt"
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    for module in (menu, recipes):
        monkeypatch.setattr(module, "throttled_chat_completion", send)
        monkeypatch.setattr(module, "get_openai_client", object)
    return calls, replies


def test_previews_do_not_activate_or_write_and_settings_survive_reload(setup):
    dashboard = models.chatgpt_models_dashboard_for_user(ADMIN_USER, strategy=health.ADAPTIVE)
    plan = dashboard["plans"][health.ADAPTIVE]
    assert plan[adaptive.KEY]["model"] == health.MINI
    assert plan[adaptive.KEY]["fallback"] == health.FULL
    for key, item in plan.items():
        if key != adaptive.KEY:
            assert item == dashboard["plans"]["recommended"][key]
    assert not models.MODEL_OVERRIDES_FILE.exists()
    assert save()["ok"]
    assert json.loads(models.MODEL_OVERRIDES_FILE.read_text()) == {
        "models": {adaptive.KEY: health.MINI}, "adaptive": {adaptive.KEY: health.FULL}}
    assert models.model_value_for_env(adaptive.KEY)[0] == health.MINI
    assert not save(fallback=health.FLAGSHIP)["ok"]  # stale admin
    assert save(fallback="", previous=health.FULL)["ok"]
    assert models.model_configuration() == ({adaptive.KEY: health.MINI}, {})
    assert not setup[0]


@pytest.mark.parametrize("bad", [health.MINI, "gpt-4o-mini", "gpt-image-1-mini", health.IMAGE, "unknown", health.FOCUSED])
def test_invalid_fallback_rejected_before_any_write(setup, bad):
    assert not save(fallback=bad)["ok"]
    assert not models.MODEL_OVERRIDES_FILE.exists()
    assert not models.LOCAL_ENV_FILE.exists()


def test_atomic_rollback(setup, monkeypatch):
    models.LOCAL_ENV_FILE.write_bytes(b"original")
    def fail(*args):
        raise OSError("test")
    monkeypatch.setattr(models, "save_openai_model_overrides", fail)
    assert not save()["ok"]
    assert models.LOCAL_ENV_FILE.read_bytes() == b"original"
    assert not models.MODEL_OVERRIDES_FILE.exists()


@pytest.mark.parametrize("data", [SIMPLE, MULTILINGUAL])
def test_valid_menus_pass_once(setup, data):
    calls, replies = setup
    assert save()["ok"]
    replies.append(response(data))
    text = menu.send_menu_fact_prompt_to_openai("test")
    assert json.loads(text) == data
    assert len(calls) == 1
    stats = adaptive.performance(USER)
    assert stats["stats"]["Primary success"] == "100.0%"
    assert stats["stats"]["Fallback recovery"] == "—"
    assert adaptive.performance("other") == {}


@pytest.mark.parametrize("data,code", [
    ("incomplete", "json"), ({"sections": []}, "sections"),
    ({"sections": [{"section_name": "Soup", "items": []}]}, "empty"),
    ({"sections": [{"section_name": "Soup", "items": [{"item_name": "Pho"}]*2}]}, "duplicate"),
    ({"sections": [{"section_name": "Soup", "items": [{"item_name": "Pho", "price": -1}]}]}, "price"),
    ({"sections": [{"section_name": "Soup", "items": [{"item_name": "Pho", "description": []}]}]}, "description"),
    ({"sections": [{"section_name": "Soup", "items": [{"item_name": "Pho", "section_name": "Tea"}]}]}, "relationship"),
])
def test_validation_reasons(data, code):
    result = validate(json.dumps(data), "facts")
    assert result.outcome == "retry" and code in result.codes and result.explanation


def test_source_coverage_and_recipe_schemas():
    assert set(validate(json.dumps(SIMPLE), "facts", source="Caesar $4\nSoup $6").codes) == {"missing", "price_mismatch"}
    assert validate(json.dumps(DOCUMENT), "menu_recipes").accepted
    assert validate(json.dumps(SIMPLE), "menu_recipes").codes == ("recipe",)
    assert validate(json.dumps(RECIPE), "recipe").accepted
    assert validate(json.dumps(SIMPLE), "facts", finish="length").codes == ("truncated",)


def test_retry_preserves_file_and_usage_is_counted_once(setup, tmp_path):
    calls, replies = setup
    assert save()["ok"]
    replies.extend([response("not-json"), response(DOCUMENT)])
    path = tmp_path / "example.pdf"
    path.write_bytes(b"test-private-source")
    progress = []
    with adaptive.job_hooks(progress.append):
        text = recipes.send_menu_file_prompt_to_openai("Read menu", path, "application/pdf", path.name)
    assert json.loads(text) == DOCUMENT
    assert [call["model"] for call in calls] == [health.MINI, health.FULL]
    assert calls[0]["messages"] == calls[1]["messages"][:-1]
    assert "JSON object" in calls[1]["messages"][-1]["content"]
    assert "temperature" not in calls[1]
    assert any("Retrying" in message for message in progress)
    stats = adaptive.performance(USER)
    assert stats["stats"]["Fallback recovery"] == "100.0%"
    op = stats["recent"][0]
    assert op["accepted"] == health.FULL and op["outcome"] == "accepted"
    assert [a["cachedTokens"] for a in op["attempts"]] == [400, 400]
    assert op["cost"] == pytest.approx(.00138 + .0092)
    records = usage.load_openai_usage_payload(usage.openai_usage_file_for_user(USER), user_id=USER)["records"]
    assert len(records) == 3
    assert sum(r["totalTokens"] for r in records) == 2400
    assert "file_data" not in json.dumps(records) and "not-json" not in json.dumps(records)


def test_failed_validation_never_commits_and_preserves_private_drafts(setup, monkeypatch, tmp_path):
    calls, replies = setup
    assert save()["ok"]
    monkeypatch.setattr(recipes, "UPLOAD_FOLDER", tmp_path)
    monkeypatch.setattr(recipes, "RAW_FOLDER", tmp_path)
    monkeypatch.setattr(recipes, "save_extracted_recipe_json", lambda *a: pytest.fail("invalid save"))
    replies.extend([response(SIMPLE), response(SIMPLE)])
    result = recipes.extract_menu_recipes_from_upload(FileStorage(stream=BytesIO(b"Salads\nCaesar"), filename="menu.txt"))
    assert not result["ok"] and len(calls) == 2
    assert "requires review" in str(result)
    stats = adaptive.performance(USER)
    assert stats["stats"]["Manual review"] == "100.0%"
    assert len(stats["drafts"]) == 1
    assert len(list((tmp_path / "users" / USER / "adaptive_review").glob("*.json"))) == 1


@pytest.mark.parametrize("status", [400, 401, 403, 429, 500])
def test_provider_errors_never_escalate(setup, status):
    calls, replies = setup
    assert save()["ok"]
    error = RuntimeError("private request content")
    error.status_code = status
    replies.append(error)
    with pytest.raises(adaptive.ExtractionError) as caught:
        menu.send_menu_fact_prompt_to_openai("Secret")
    assert "private" not in str(caught.value)
    assert len(calls) == 1


def test_allowance_rechecked_and_cancellation_honored(setup, monkeypatch):
    calls, replies = setup
    assert save()["ok"]
    replies.append(response("bad"))
    monkeypatch.setenv("SHOPPING_APP_OPENAI_MONTHLY_TOKEN_LIMIT", "1200")
    with pytest.raises(adaptive.ExtractionError, match="allowance"):
        menu.send_menu_fact_prompt_to_openai("test")
    assert len(calls) == 1
    monkeypatch.delenv("SHOPPING_APP_OPENAI_MONTHLY_TOKEN_LIMIT")
    replies.append(response("bad"))
    def check():
        if len(calls) == 2:
            raise RuntimeError("cancelled")
    with adaptive.job_hooks(cancelled=check), pytest.raises(RuntimeError, match="cancelled"):
        menu.send_menu_fact_prompt_to_openai("test")
    assert len(calls) == 2


def test_unverified_fallback_never_called(setup):
    calls, replies = setup
    assert save()["ok"]
    models.save_openai_model_cache(NAMES, {**dict.fromkeys(NAMES), health.FULL: "2099-01-01"})
    pair = models.chatgpt_models_dashboard_for_user(ADMIN_USER)["plans"][health.ADAPTIVE][adaptive.KEY]
    assert not pair["fallback"]
    replies.append(response("broken"))
    with pytest.raises(adaptive.ExtractionError, match="No verified fallback"):
        menu.send_menu_fact_prompt_to_openai("test")
    assert len(calls) == 1


def test_fixed_route_and_title_only_prompts_unchanged(setup):
    calls, replies = setup
    replies.extend([response("old behavior"), response({"title": "Example"})])
    assert menu.send_menu_fact_prompt_to_openai("fixed") == "old behavior"
    assert save()["ok"]
    assert json.loads(recipes.send_prompt_to_openai("Title only")) == {"title": "Example"}
    assert len(calls) == 2
    assert adaptive.performance(USER) == {}


def test_review_draft_is_private_and_costs_render(setup, tmp_path, monkeypatch):
    from PushShoppingList.app import create_app
    from PushShoppingList.services import user_account_service
    from test_recipe_save_backend import configure_recipe_save_storage, RECIPE_SAVE_TEST_USER_ID

    configure_recipe_save_storage(monkeypatch, tmp_path)
    assert save()["ok"]
    monkeypatch.setattr(user_account_service, "ADMIN_EMAIL", "recipe-save@example.com")
    monkeypatch.setattr(adaptive.storage_service, "active_user_id", lambda: RECIPE_SAVE_TEST_USER_ID)
    setup[1].extend([response("bad-private-output"), response("invalid-fallback")])
    with pytest.raises(adaptive.ExtractionError):
        menu.send_menu_fact_prompt_to_openai("test")
    operation = adaptive.performance(RECIPE_SAVE_TEST_USER_ID)["drafts"][0]["operation"]
    url = "/admin/chatgpt-models/review/" + operation
    client = create_app({"TESTING": True}).test_client()
    assert client.get(url).status_code in (302, 403)
    with client.session_transaction() as current:
        current["user_id"] = RECIPE_SAVE_TEST_USER_ID
    with monkeypatch.context() as other:
        other.setattr(user_account_service, "ADMIN_EMAIL", "someone-else@example.com")
        assert client.get(url).status_code == 403
    panel = client.get("/?account_panel=chatgpt_models").get_data(as_text=True)
    assert url in panel and "$0.010580" in panel and "bad-private-output" not in panel
    with client.get(url) as draft:
        assert "attachment" in draft.headers["Content-Disposition"]
        assert "no-store" in draft.headers["Cache-Control"]
        assert "bad-private-output" in draft.get_data(as_text=True)
    assert client.get(url + ".json").status_code == 404
    assert client.get("/admin/chatgpt-models/review/" + "0"*32).status_code == 404


def test_photo_adaptive_does_not_trigger_another_vision_retry(setup, monkeypatch, tmp_path):
    calls, replies = setup
    assert save()["ok"]
    image = tmp_path / "test.jpg"
    image.write_bytes(b"mock-image")
    monkeypatch.setattr(recipes, "normalize_image_bytes_for_openai", lambda *a, **kw: (b"sample", "image/jpeg", {}))
    monkeypatch.setattr(recipes, "openai_vision_client", object)
    replies.extend([response("bad"), response(MULTILINGUAL)])
    result = recipes.call_openai_vision_image(image, "Read", "menu-image-fact-extraction", health.MINI, {})
    assert result.ok and result.fallback_used and result.model_used == health.FULL
    assert calls[0]["messages"] == calls[1]["messages"][:-1]
    replies.extend([response("bad"), response("bad")])
    with pytest.raises(adaptive.ExtractionError):
        recipes.call_openai_vision_image(image, "Read", "menu-url-image-section-extraction", health.MINI, {})
    assert len(calls) == 4


def test_url_import_uses_the_validated_result_and_correct_model(setup, monkeypatch):
    calls, replies = setup
    assert save()["ok"]
    monkeypatch.setenv("DISABLE_BROWSER_RECIPE_FETCH", "1")
    monkeypatch.setattr(menu, "fetch_menu_page_html", lambda url: "<p>Caesar</p>")
    monkeypatch.setattr(menu, "fetch_cartana_menu_payload", lambda *args: ({}, {}))
    monkeypatch.setattr(menu, "extract_structured_menu_items_from_html", lambda *args: ([], ""))
    replies.extend([response({"sections": []}), response(SIMPLE)])
    result = menu.extract_menu_facts_from_url("https://example.invalid/menu")
    assert result["ok"] and result["model_used"] == health.FULL
    assert len(calls) == 2 and result["sections"][0]["items"][0]["item_name"] == "Caesar"
    assert adaptive.accepted_model() is None


def test_retries_inconsistent_prices_without_inventing_missing_prices(setup):
    calls, replies = setup
    assert save()["ok"]
    replies.extend([response({"sections": [{"section_name": "Lunch", "items": [
        {"item_name": "Burrito", "menu_price": "$18"}]}]}),
        response({"sections": [{"section_name": "Lunch", "items": [
            {"item_name": "Burrito", "menu_price": 8}]}]})])
    prompt = menu.build_menu_fact_extraction_prompt("cafe", "Lunch\nBurrito $8.00")
    assert json.loads(menu.send_menu_fact_prompt_to_openai(prompt))["sections"][0]["items"][0]["menu_price"] == 8
    assert len(calls) == 2
    assert adaptive.performance(USER)["recent"][0]["fallbackReason"] == ["price_mismatch"]


def test_unknown_usage_and_refusals(setup):
    calls, replies = setup
    assert save()["ok"]
    missing = response(SIMPLE)
    missing.usage = None
    denied = response("")
    denied.choices[0].message.refusal = "private"
    replies.extend([missing, denied])
    menu.send_menu_fact_prompt_to_openai("test")
    assert not adaptive.performance(USER)["priced"]
    with pytest.raises(adaptive.ExtractionError, match="declined"):
        menu.send_menu_fact_prompt_to_openai("test")
    assert len(calls) == 2
    assert not adaptive.performance(USER)["drafts"]


def test_corrupted_policy_fails_before_provider_call(setup):
    assert save()["ok"]
    models.MODEL_OVERRIDES_FILE.write_text("{")
    with pytest.raises(adaptive.ExtractionError, match="settings"):
        menu.send_menu_fact_prompt_to_openai("test")
    assert not setup[0]


def test_model_cost_is_separate_from_account_pricing(setup, monkeypatch):
    monkeypatch.setenv("SHOPPING_APP_OPENAI_INPUT_COST_PER_1M_TOKENS", "1")
    monkeypatch.setenv("SHOPPING_APP_OPENAI_OUTPUT_COST_PER_1M_TOKENS", "10")
    assert save()["ok"]
    setup[1].append(response(SIMPLE))
    menu.send_menu_fact_prompt_to_openai("test")
    assert adaptive.performance(USER)["recent"][0]["cost"] == pytest.approx(.00138)
    records = usage.load_openai_usage_payload(usage.openai_usage_file_for_user(USER), user_id=USER)["records"]
    assert sum(row["estimatedCostUsd"] or 0 for row in records) == pytest.approx(.003)
