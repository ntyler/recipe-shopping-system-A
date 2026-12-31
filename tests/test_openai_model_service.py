import json
from datetime import date
import os
import re
import sys
from pathlib import Path

import pytest
from flask import Flask
from flask import session

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PushShoppingList.services import openai_model_health as health
from PushShoppingList.services import openai_model_service as models
from PushShoppingList.services import ingredient_store_section_review_service as store_section_review
from PushShoppingList.services import user_account_service


ADMIN_USER = {"email": "admin@example.com"}
EXPECTED_OPENAI_MODEL_ENV_VARS = {
    "OPENAI_MENU_MODEL",
    "OPENAI_MENU_CLEANUP_MODEL",
    "OPENAI_MENU_RECIPE_MODEL",
    "OPENAI_MENU_FAST_RECIPE_MODEL",
    "OPENAI_MENU_FAILED_ITEM_MODEL",
    "OPENAI_VISION_MODEL",
    "OPENAI_RECIPE_MODEL",
    "OPENAI_COOKBOOK_ITEM_MODEL",
    "OPENAI_RECIPE_CATEGORY_MODEL",
    "OPENAI_NUTRITION_MODEL",
    "OPENAI_RECIPE_NOTE_MODEL",
    "OPENAI_PRODUCT_ANALYSIS_MODEL",
    "OPENAI_INGREDIENT_REVIEW_MODEL",
    "OPENAI_INGREDIENT_STORE_SECTION_MODEL",
    "OPENAI_FOOD_RULES_MODEL",
    "OPENAI_HEALTH_REFERENCE_MODEL",
    "OPENAI_DIETARY_PROFILE_MODEL",
    "OPENAI_FOOD_REVIEW_MODEL",
    "OPENAI_ADDRESS_MODEL",
    "OPENAI_PING_TEXT_MODEL",
    "OPENAI_TRANSCRIPTION_MODEL",
    "OPENAI_STEP_IMAGE_MODEL",
    "OPENAI_RECIPE_TITLE_IMAGE_MODEL",
    "OPENAI_PANTRY_IMAGE_MODEL",
    "OPENAI_SUPPORT_MODEL",
    "OPENAI_ASSISTANT_MODEL",
}


def configure_model_files(monkeypatch, tmp_path, available_models):
    monkeypatch.setattr(models, "MODEL_OVERRIDES_FILE", tmp_path / "openai_model_overrides.json")
    monkeypatch.setattr(models, "MODEL_LIST_CACHE_FILE", tmp_path / "openai_model_list_cache.json")
    monkeypatch.setattr(models, "LOCAL_ENV_FILE", tmp_path / "local_env.bat")
    monkeypatch.setattr(
        models,
        "MODEL_RECOMMENDATION_CACHE_FILE",
        tmp_path / "openai_model_recommendation_cache.json",
    )
    models.save_openai_model_cache(available_models, dict.fromkeys(available_models))
    for setting in models.unique_model_settings():
        monkeypatch.delenv(setting["env_var"], raising=False)


def form_with_default_models():
    return {
        f"model_{setting['env_var']}": setting["default_model"]
        for setting in models.unique_model_settings()
    }


def test_dashboard_always_includes_proposed_model_and_reason(monkeypatch, tmp_path):
    configure_model_files(
        monkeypatch,
        tmp_path,
        ["gpt-5.5", "gpt-5.4-mini", "gpt-4o-mini"],
    )

    dashboard = models.chatgpt_models_dashboard_for_user(ADMIN_USER)
    rows = {row["env_var"]: row for row in dashboard["rows"]}

    assert rows["OPENAI_MENU_MODEL"]["model"] == "gpt-5.5"
    assert rows["OPENAI_MENU_MODEL"]["proposed_model"] == "gpt-5.5"
    assert "supported fit" in rows["OPENAI_MENU_MODEL"]["proposed_model_reason"]
    assert rows["OPENAI_RECIPE_MODEL"]["model"] == "gpt-4o-mini"
    assert rows["OPENAI_RECIPE_MODEL"]["proposed_model"] == "gpt-5.4-mini"
    assert "Lower-cost" in rows["OPENAI_RECIPE_MODEL"]["proposed_model_reason"]
    assert dashboard["strategy"] == "recommended"
    assert dashboard["recommendations_checked"]


def test_dashboard_includes_all_openai_model_environment_variables(monkeypatch, tmp_path):
    configure_model_files(
        monkeypatch,
        tmp_path,
        ["gpt-5.5", "gpt-5.4-mini", "gpt-4o-mini", "whisper-1", "gpt-image-1"],
    )

    dashboard = models.chatgpt_models_dashboard_for_user(ADMIN_USER)
    row_env_vars = {row["env_var"] for row in dashboard["rows"]}

    assert row_env_vars == EXPECTED_OPENAI_MODEL_ENV_VARS
    assert set(models.DEFAULT_RECOMMENDED_MODEL_BY_ENV) == EXPECTED_OPENAI_MODEL_ENV_VARS
    assert set(models.OPENAI_MODEL_USAGE_BY_ENV) == EXPECTED_OPENAI_MODEL_ENV_VARS
    assert set(dashboard["plans"]) == {"lowest_viable", "recommended", "highest_viable", "smart_adaptive"}
    for plan in dashboard["plans"].values():
        assert set(plan) == EXPECTED_OPENAI_MODEL_ENV_VARS
        assert all(item["reason"] for item in plan.values())

    rows = {row["env_var"]: row for row in dashboard["rows"]}
    assert rows["OPENAI_MENU_MODEL"]["usage"] == {
        "kind": "import",
        "icon": "URL",
        "title": "Import workspace",
        "detail": "Recipe URLs and menu documents",
        "href": "/#importPage",
        "surfaces": ["Recipe URL", "Menu document"],
    }
    assert rows["OPENAI_INGREDIENT_REVIEW_MODEL"]["usage"]["title"] == "Ingredient"
    assert rows["OPENAI_INGREDIENT_REVIEW_MODEL"]["usage"]["href"] == "/admin/master-data/ingredients"
    assert rows["OPENAI_INGREDIENT_STORE_SECTION_MODEL"]["usage"]["title"] == "Ingredient Store Sections"
    assert rows["OPENAI_INGREDIENT_STORE_SECTION_MODEL"]["usage"]["href"] == "/admin/master-data/ingredients"
    assert rows["OPENAI_RECIPE_TITLE_IMAGE_MODEL"]["usage"]["title"] == "Recipe editor"
    assert rows["OPENAI_PANTRY_IMAGE_MODEL"]["usage"]["href"] == "/#pantryPage"
    assert rows["OPENAI_SUPPORT_MODEL"]["usage"]["href"] == "/#settingsFeedbackPanel"
    assert rows["OPENAI_ASSISTANT_MODEL"]["usage"]["href"] == "/#aiAssistant"
    assert all(row["usage"]["title"] for row in dashboard["rows"])
    assert all(row["usage"]["href"] for row in dashboard["rows"])


def test_openai_usage_master_data_links_include_the_authenticated_viewer(monkeypatch, tmp_path):
    monkeypatch.setattr(user_account_service, "USERS_FILE", tmp_path / "users.json")
    user_account_service.save_users({
        "users": [{
            "user_id": "viewer-user",
            "email": "viewer@example.com",
            "username": "viewer",
            "account_status": "active",
        }],
    })
    app = Flask(__name__)
    app.secret_key = "deterministic-request-context-test-key"

    with app.test_request_context("/"):
        session["user_id"] = "viewer-user"
        usage = models.openai_model_usage("OPENAI_INGREDIENT_REVIEW_MODEL")

    assert usage["href"] == "/admin/master-data/ingredients"


def test_dashboard_registry_covers_model_variables_referenced_by_the_application(monkeypatch, tmp_path):
    configure_model_files(monkeypatch, tmp_path, ["gpt-5.5", "gpt-image-1"])
    referenced_env_vars = set()
    pattern = re.compile(r"\bOPENAI_[A-Z0-9_]+_MODEL\b")
    model_service_path = ROOT / "PushShoppingList" / "services" / "openai_model_service.py"
    for path in (ROOT / "PushShoppingList").rglob("*.py"):
        if path == model_service_path:
            continue
        referenced_env_vars.update(pattern.findall(path.read_text(encoding="utf-8")))
    referenced_env_vars.discard("OPENAI_UNSUPPORTED_MODEL")

    dashboard = models.chatgpt_models_dashboard_for_user(ADMIN_USER)
    registered_env_vars = {row["env_var"] for row in dashboard["rows"]}

    assert referenced_env_vars <= registered_env_vars


def test_use_proposed_model_cannot_bypass_explicit_save(monkeypatch, tmp_path):
    configure_model_files(
        monkeypatch,
        tmp_path,
        ["gpt-5.5", "gpt-5.4-mini", "gpt-4o-mini"],
    )
    form = form_with_default_models()
    form["model_OPENAI_RECIPE_MODEL"] = "gpt-4o-mini"
    form["action"] = "use_proposed:OPENAI_RECIPE_MODEL"

    result = models.update_openai_model_settings_for_admin(ADMIN_USER, form)

    assert not result["ok"]
    assert not models.MODEL_OVERRIDES_FILE.exists()
    assert not models.LOCAL_ENV_FILE.exists()
    assert "OPENAI_RECIPE_MODEL" not in os.environ


def test_save_models_updates_environment_and_local_env_file(monkeypatch, tmp_path):
    configure_model_files(
        monkeypatch,
        tmp_path,
        ["gpt-5.5", "gpt-5.4-mini", "gpt-5.4-nano", "gpt-4o-mini", "gpt-image-2.6-flare", "gpt-transcribe"],
    )
    models.LOCAL_ENV_FILE.write_text(
        "\n".join([
            "@echo off",
            "",
            "rem Existing local setting",
            "set SHOPPING_APP_SMTP_HOST=smtp.gmail.com",
            "if not defined OPENAI_MENU_MODEL set OPENAI_MENU_MODEL=old-menu-model",
            "set OPENAI_RECIPE_MODEL=old-recipe-model",
        ])
        + "\n",
        encoding="utf-8",
    )
    form = {"action": "save"}
    form["model_OPENAI_MENU_MODEL"] = "gpt-5.4-mini"
    form["model_OPENAI_RECIPE_MODEL"] = "gpt-5.4-nano"
    form["model_OPENAI_MENU_CLEANUP_MODEL"] = "gpt-5.4-nano"
    form["model_OPENAI_TRANSCRIPTION_MODEL"] = "gpt-transcribe"
    form["model_OPENAI_STEP_IMAGE_MODEL"] = "gpt-image-2.6-flare"
    form["model_OPENAI_INGREDIENT_STORE_SECTION_MODEL"] = "gpt-5.4-mini"
    original_store_section_model = store_section_review.MODEL
    monkeypatch.setattr(store_section_review, "MODEL", original_store_section_model)

    result = models.update_openai_model_settings_for_admin(ADMIN_USER, form)

    assert result == {"ok": True, "errors": []}
    assert os.environ["OPENAI_MENU_MODEL"] == "gpt-5.4-mini"
    assert os.environ["OPENAI_RECIPE_MODEL"] == "gpt-5.4-nano"
    assert os.environ["OPENAI_MENU_CLEANUP_MODEL"] == "gpt-5.4-nano"
    assert os.environ["OPENAI_TRANSCRIPTION_MODEL"] == "gpt-transcribe"
    assert os.environ["OPENAI_STEP_IMAGE_MODEL"] == "gpt-image-2.6-flare"
    assert os.environ["OPENAI_INGREDIENT_STORE_SECTION_MODEL"] == "gpt-5.4-mini"
    assert "OPENAI_RECIPE_TITLE_IMAGE_MODEL" not in os.environ
    assert "OPENAI_PANTRY_IMAGE_MODEL" not in os.environ
    assert store_section_review.MODEL == "gpt-5.4-mini"
    local_env = models.LOCAL_ENV_FILE.read_text(encoding="utf-8")
    assert "set SHOPPING_APP_SMTP_HOST=smtp.gmail.com" in local_env
    assert "old-menu-model" not in local_env
    assert "old-recipe-model" not in local_env
    assert "set OPENAI_MENU_MODEL=gpt-5.4-mini" in local_env
    assert "set OPENAI_RECIPE_MODEL=gpt-5.4-nano" in local_env
    assert "set OPENAI_MENU_CLEANUP_MODEL=gpt-5.4-nano" in local_env
    assert "set OPENAI_TRANSCRIPTION_MODEL=gpt-transcribe" in local_env
    assert "set OPENAI_STEP_IMAGE_MODEL=gpt-image-2.6-flare" in local_env
    assert "set OPENAI_INGREDIENT_STORE_SECTION_MODEL=gpt-5.4-mini" in local_env
    assert "OPENAI_RECIPE_TITLE_IMAGE_MODEL" not in local_env
    assert "OPENAI_PANTRY_IMAGE_MODEL" not in local_env
    assert local_env.count("OPENAI_MENU_MODEL") == 1

    dashboard = models.chatgpt_models_dashboard_for_user(ADMIN_USER)
    rows = {row["env_var"]: row for row in dashboard["rows"]}
    assert rows["OPENAI_MENU_MODEL"]["model"] == "gpt-5.4-mini"
    assert rows["OPENAI_MENU_MODEL"]["source"] == "admin override"
    assert rows["OPENAI_RECIPE_TITLE_IMAGE_MODEL"]["model"] == "gpt-image-2.6-flare"
    assert rows["OPENAI_RECIPE_TITLE_IMAGE_MODEL"]["source"] == "fallback: OPENAI_STEP_IMAGE_MODEL"
    assert rows["OPENAI_PANTRY_IMAGE_MODEL"]["model"] == "gpt-image-2.6-flare"
    assert rows["OPENAI_PANTRY_IMAGE_MODEL"]["source"] == "fallback: OPENAI_STEP_IMAGE_MODEL"


def test_feature_specific_model_row_reports_its_active_fallback(monkeypatch, tmp_path):
    configure_model_files(monkeypatch, tmp_path, ["gpt-5.5", "gpt-4o-mini"])
    monkeypatch.setenv("OPENAI_RECIPE_MODEL", "gpt-5.5")

    model, source = models.model_value_for_env(
        "OPENAI_INGREDIENT_STORE_SECTION_MODEL",
        "gpt-4o-mini",
    )

    assert model == "gpt-5.5"
    assert source == "fallback: OPENAI_RECIPE_MODEL"

    dashboard = models.chatgpt_models_dashboard_for_user(ADMIN_USER)
    rows = {row["env_var"]: row for row in dashboard["rows"]}
    assert rows["OPENAI_INGREDIENT_STORE_SECTION_MODEL"]["model"] == "gpt-5.5"
    assert rows["OPENAI_INGREDIENT_STORE_SECTION_MODEL"]["source"] == "fallback: OPENAI_RECIPE_MODEL"


def test_model_value_syncs_changed_override_file_without_restart(monkeypatch, tmp_path):
    configure_model_files(
        monkeypatch,
        tmp_path,
        ["gpt-5.5", "gpt-5.4-mini", "gpt-4o-mini"],
    )

    model, source = models.model_value_for_env("OPENAI_MENU_MODEL", "gpt-5.5")

    assert model == "gpt-5.5"
    assert source == "default"
    assert "OPENAI_MENU_MODEL" not in os.environ

    models.MODEL_OVERRIDES_FILE.write_text(
        json.dumps({"models": {"OPENAI_MENU_MODEL": "gpt-4o-mini"}}),
        encoding="utf-8",
    )

    model, source = models.model_value_for_env("OPENAI_MENU_MODEL", "gpt-5.5")
    dashboard = models.chatgpt_models_dashboard_for_user(ADMIN_USER)
    rows = {row["env_var"]: row for row in dashboard["rows"]}

    assert model == "gpt-4o-mini"
    assert source == "admin override"
    assert os.environ["OPENAI_MENU_MODEL"] == "gpt-4o-mini"
    assert rows["OPENAI_MENU_MODEL"]["model"] == "gpt-4o-mini"
    assert rows["OPENAI_MENU_MODEL"]["source"] == "admin override"


def test_strategy_previews_use_one_catalog_without_writing_models(monkeypatch, tmp_path):
    names = [health.FOCUSED, health.MINI, health.FULL, health.FLAGSHIP, health.IMAGE,
             health.DETAIL_IMAGE, health.AUDIO, "unreviewed", "gpt-image-1-mini"]
    configure_model_files(monkeypatch, tmp_path, names)
    monkeypatch.setenv("OPENAI_STEP_IMAGE_MODEL", "gpt-image-1-mini")
    monkeypatch.setattr(models, "fetch_openai_models_from_api", lambda: pytest.fail("Unexpected lookup"))
    models.MODEL_RECOMMENDATION_CACHE_FILE.write_text("{}", encoding="utf-8")
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    dashboard = models.chatgpt_models_dashboard_for_user(ADMIN_USER, strategy="lowest_viable")
    plans = dashboard["plans"]
    for row in dashboard["rows"]:
        env = row["env_var"]
        assert row["proposed_model"] == plans["lowest_viable"][env]["model"]
        for plan in plans.values():
            model = plan[env]["model"]
            assert dashboard["health_profiles"][row["profile"]][model]["status"] == "Supported"

    def picks(key):
        return [plans[s]["OPENAI_" + key]["model"] for s in ("lowest_viable", "recommended", "highest_viable")]

    assert picks("RECIPE_MODEL") == [health.FOCUSED, health.MINI, health.FLAGSHIP]
    assert picks("MENU_MODEL") == [health.MINI, health.FULL, health.FLAGSHIP]
    assert picks("TRANSCRIPTION_MODEL") == [health.AUDIO] * 3
    for key in ("STEP_IMAGE_MODEL", "RECIPE_TITLE_IMAGE_MODEL", "PANTRY_IMAGE_MODEL"):
        assert picks(key) == [health.IMAGE, health.IMAGE, health.DETAIL_IMAGE]
    assert all(not models.supports_custom_temperature(name) for name in (health.FOCUSED, health.FLAGSHIP))
    assert os.environ["OPENAI_STEP_IMAGE_MODEL"] == "gpt-image-1-mini"
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before


def test_strategies_never_use_ineligible_models_and_revalidate_on_save(monkeypatch, tmp_path):
    names = [health.FOCUSED, health.IMAGE, health.DETAIL_IMAGE, "unreviewed"]
    configure_model_files(monkeypatch, tmp_path, names)
    monkeypatch.setenv("OPENAI_STEP_IMAGE_MODEL", "gpt-image-1-mini")
    with pytest.raises(ValueError, match="strategy"):
        models.chatgpt_models_dashboard_for_user(ADMIN_USER, strategy="invalid")
    form = {"action": "save", "strategy": "invalid", "model_OPENAI_STEP_IMAGE_MODEL": health.IMAGE,
            "proposed_OPENAI_STEP_IMAGE_MODEL": "1"}
    assert not models.update_openai_model_settings_for_admin(ADMIN_USER, form)["ok"]
    models.save_openai_model_cache(names, {**dict.fromkeys(names), health.IMAGE: "2099-01-01"})
    form["strategy"] = "recommended"
    assert not models.update_openai_model_settings_for_admin(ADMIN_USER, form)["ok"]
    for plan in models.chatgpt_models_dashboard_for_user(ADMIN_USER)["plans"].values():
        assert plan["OPENAI_STEP_IMAGE_MODEL"]["model"] == health.DETAIL_IMAGE
        assert not plan["OPENAI_MENU_MODEL"]["model"]
        assert not plan["OPENAI_TRANSCRIPTION_MODEL"]["model"]
    assert not models.MODEL_OVERRIDES_FILE.exists()
    assert not models.LOCAL_ENV_FILE.exists()


def test_unavailable_active_model_stays_visible_with_warning(monkeypatch, tmp_path):
    configure_model_files(monkeypatch, tmp_path, ["gpt-5.5", "gpt-5.4-mini"])
    monkeypatch.setenv("OPENAI_MENU_MODEL", "gpt-4-0613")

    dashboard = models.chatgpt_models_dashboard_for_user(ADMIN_USER)
    menu_row = next(row for row in dashboard["rows"] if row["env_var"] == "OPENAI_MENU_MODEL")

    assert menu_row["model"] == "gpt-4-0613"
    assert menu_row["selected_available"] is False
    assert menu_row["health"]["status"] == "Retired"
    assert "Shut down" in menu_row["unavailable_warning"]
    assert menu_row["proposed_model"] == "gpt-5.5"
    assert "gpt-4-0613" in menu_row["model_choices"]


def test_lifecycle_uses_exact_ids_dates_and_feature_capabilities():
    model = health.IMAGE
    today = date(2026, 12, 17)
    catalog = {"models": [model, "new", "gpt-4o-mini", "gpt-4o-mini-other"],
               "shutdown_dates": {model: None, "new": None, "gpt-4o-mini-other": None}}
    assert health.assess(model, "image", catalog, today)["status"] == "Supported"
    assert health.assess(model, "audio", catalog, today)["status"] == "Incompatible"
    assert health.assess("new", "structured", catalog, today)["status"] == "Unverified"
    assert health.assess("gpt-4o-mini-other", "text", catalog, today)["status"] == "Unverified"
    assert health.assess("gpt-4o-mini", "text", catalog, today)["status"] == "Deprecated"
    assert health.assess("gpt-image-1-mini", "image", catalog, today)["status"] == "Retired"
    assert health.assess("gpt-image-2.5-flare", "image", catalog, today)["status"] == "Unavailable"
    catalog["shutdown_dates"][model] = "2026-12-18"
    assert health.assess(model, "image", catalog, today)["days"] == 1
    assert health.assess(model, "image", catalog, date(2026, 12, 18))["status"] == "Retired"
    del catalog["shutdown_dates"][model]
    assert health.assess(model, "image", catalog, today)["status"] == "Unverified"


def test_proposals_skip_retired_stale_and_incompatible_models(monkeypatch, tmp_path):
    names = ["gpt-image-2.5-flare", health.IMAGE, health.AUDIO, health.MINI]
    configure_model_files(monkeypatch, tmp_path, names)
    models.MODEL_RECOMMENDATION_CACHE_FILE.write_text(json.dumps({
        "mappings": {"OPENAI_STEP_IMAGE_MODEL": "gpt-image-1"}
    }), encoding="utf-8")
    monkeypatch.setenv("OPENAI_STEP_IMAGE_MODEL", "gpt-image-1-mini")
    dashboard = models.chatgpt_models_dashboard_for_user(ADMIN_USER)
    images = [r for r in dashboard["rows"] if r["profile"] == "image"]
    assert len(images) == 3
    assert all(r["proposed_model"] == health.IMAGE and r["health"]["status"] == "Retired" for r in images)
    assert all(health.AUDIO not in r["model_choices"] for r in images)
    models.save_openai_model_cache(names, {**dict.fromkeys(names), health.IMAGE: "2020-01-01"})
    rows = models.chatgpt_models_dashboard_for_user(ADMIN_USER)["rows"]
    assert all(r["proposed_model"] == "gpt-image-2.5-flare" for r in rows if r["profile"] == "image")
    models.save_openai_model_cache([health.AUDIO], {health.AUDIO: None})
    rows = models.chatgpt_models_dashboard_for_user(ADMIN_USER)["rows"]
    assert not any(r["proposed_model"] for r in rows if r["profile"] == "image")
    assert not models.MODEL_OVERRIDES_FILE.exists()


def test_failed_check_keeps_last_good_cache_without_exposing_provider_errors(monkeypatch, tmp_path):
    configure_model_files(monkeypatch, tmp_path, [health.IMAGE])
    before = models.MODEL_LIST_CACHE_FILE.read_bytes()
    monkeypatch.setenv("OPENAI_API_KEY", "secret")
    monkeypatch.setenv("OPENAI_STEP_IMAGE_MODEL", health.IMAGE)

    def offline():
        raise ConnectionError("secret")

    monkeypatch.setattr(models, "fetch_openai_models_from_api", offline)
    dashboard = models.chatgpt_models_dashboard_for_user(ADMIN_USER, force_refresh=True)
    assert "secret" not in str(dashboard)
    assert "unverified" in dashboard["messages"][0]["text"]
    assert all(r["health"]["status"] == "Unverified" for r in dashboard["rows"] if r["profile"] == "image")
    assert models.MODEL_LIST_CACHE_FILE.read_bytes() == before


def test_reject_unsafe_or_stale_changes_before_writing(monkeypatch, tmp_path):
    configure_model_files(monkeypatch, tmp_path, [health.IMAGE, health.AUDIO, "unreviewed", health.MINI])
    form = {"action": "save", "model_OPENAI_RECIPE_MODEL": health.MINI}
    for invalid in ("gpt-image-1-mini", health.AUDIO, "unreviewed", "absent", "bad&model"):
        form["model_OPENAI_STEP_IMAGE_MODEL"] = invalid
        assert not models.update_openai_model_settings_for_admin(ADMIN_USER, form)["ok"]
    form.update(model_OPENAI_STEP_IMAGE_MODEL=health.IMAGE, original_OPENAI_STEP_IMAGE_MODEL="other")
    assert not models.update_openai_model_settings_for_admin(ADMIN_USER, form)["ok"]
    assert not models.MODEL_OVERRIDES_FILE.exists()
    assert not models.LOCAL_ENV_FILE.exists()


def test_nonadmin_cannot_trigger_lookup_or_save(monkeypatch, tmp_path):
    configure_model_files(monkeypatch, tmp_path, [health.IMAGE])
    monkeypatch.setattr(models, "fetch_openai_models_from_api", lambda: pytest.fail("Non-admin API lookup"))
    user = {"email": "nonadmin@example.com"}
    assert not models.chatgpt_models_dashboard_for_user(user, force_refresh=True)["rows"]
    assert not models.update_openai_model_settings_for_admin(user, {"model_OPENAI_STEP_IMAGE_MODEL": health.IMAGE})["ok"]
    assert not models.MODEL_OVERRIDES_FILE.exists()


def test_retired_image_is_blocked_before_provider_call(monkeypatch, tmp_path):
    from PushShoppingList.services.openai_throttle_service import throttled_image_generation
    configure_model_files(monkeypatch, tmp_path, [health.IMAGE])
    with pytest.raises(health.RetiredModelError, match="AI Model Management"):
        throttled_image_generation(None, {"model": "gpt-image-1-mini"})


def test_transcription_model_accepts_json_response(monkeypatch, tmp_path):
    from PushShoppingList.services import recipe_extract_service as extract
    configure_model_files(monkeypatch, tmp_path, [health.AUDIO])
    monkeypatch.setenv("OPENAI_TRANSCRIPTION_MODEL", health.AUDIO)
    monkeypatch.setattr(extract, "get_openai_client", lambda: object())
    monkeypatch.setattr(extract, "record_openai_usage", lambda *args, **kwargs: None)

    def transcribe(client, payload, **kwargs):
        assert payload["model"] == health.AUDIO
        assert payload["response_format"] == "json"
        return {"text": "Bake the bread."}

    monkeypatch.setattr(extract, "throttled_audio_transcription", transcribe)
    audio = tmp_path / "clip.mp3"
    audio.write_bytes(b"test")
    assert extract.send_audio_transcription_to_openai(audio) == "Bake the bread."
