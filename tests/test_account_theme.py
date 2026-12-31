"""Browser regression for the signed-in Profile and its account controls."""
import os
from pathlib import Path

from flask import redirect, session

from PushShoppingList.app import create_app
from PushShoppingList.services import openai_model_service as models
from PushShoppingList.services import openai_usage_service as usage
from PushShoppingList.services import user_account_service as accounts
from test_ingredient_image_lightbox import run_browser
from test_openai_model_service import configure_model_files
from test_recipe_save_backend import RECIPE_SAVE_TEST_USER_ID, configure_recipe_save_storage


def test_profile_theme(monkeypatch, tmp_path, firebase_web_config_stub):
    configure_recipe_save_storage(monkeypatch, tmp_path)
    configure_model_files(monkeypatch, tmp_path, ["gpt-5.4-mini", "gpt-5.5"])
    monkeypatch.setattr(models, "fetch_openai_models_from_api", lambda: ([], {}))
    monkeypatch.setattr(accounts, "ADMIN_EMAIL", "alex@example.com")
    accounts.save_users({"users": [{
        "user_id": RECIPE_SAVE_TEST_USER_ID, "email": "alex@example.com", "username": "alex@example.com",
        "first_name": "Alex", "last_name": "Morgan", "account_status": "active",
        "auth_provider": "firebase", "firebase_email_verified": True,
        "created_at": "2026-07-01T22:53:00+00:00", "firebase_last_login_at": "2026-12-16T23:55:00+00:00",
    }]})
    app = create_app({"TESTING": True})

    @app.get("/profile-test")
    def start():
        session["user_id"] = RECIPE_SAVE_TEST_USER_ID
        return redirect("/#userAccountSection")

    client = app.test_client()
    with client.session_transaction() as signed_in:
        signed_in["user_id"] = RECIPE_SAVE_TEST_USER_ID
    empty_profile = client.get("/").get_data(as_text=True)
    assert empty_profile.count('style="--share: 0%"') == 4

    for feature in ("recipe-text-extraction", "recipe-file-extraction", "product-page-analysis", "pantry-scan"):
        usage.record_openai_usage(
            {"usage": {"prompt_tokens": 1500, "completion_tokens": 450, "total_tokens": 1950}},
            feature, model="test-model", user_id=RECIPE_SAVE_TEST_USER_ID,
        )

    scenario = Path(__file__).with_name("browser") / "account_theme.cjs"
    report = run_browser(app, scenario.read_text(encoding="utf-8"), {"screens": os.getenv("PROFILE_QA")})
    assert report["errors"] == []
