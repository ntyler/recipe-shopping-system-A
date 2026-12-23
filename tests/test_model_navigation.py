"""Admin links, cached health, and deep linking with an isolated model catalog."""
import os
from pathlib import Path

import pytest
from flask import redirect, session

from PushShoppingList.app import create_app
from PushShoppingList.services import openai_model_service as models, user_account_service as accounts
from test_guest_demo_access import configure_guest_demo_paths
from test_ingredient_image_lightbox import run_browser
from test_openai_model_service import configure_model_files
from test_recipe_save_backend import RECIPE_SAVE_TEST_USER_ID, configure_recipe_save_storage


@pytest.fixture
def nav_app(monkeypatch, tmp_path):
    configure_guest_demo_paths(monkeypatch, tmp_path)
    monkeypatch.setenv("SHOPPING_APP_GUEST_SESSION_BACKEND", "json")
    (tmp_path / "guest_sessions.json").write_text(
        '{"guest_sessions":[{"id":"expired-demo","expires_at":"2020-01-01T00:00:00Z","is_active":false}]}',
        encoding="utf-8",
    )
    monkeypatch.setattr("PushShoppingList.services.guest_session_service.GUEST_SESSION_DB_PATH", tmp_path / "guest.sqlite3")
    monkeypatch.setattr("PushShoppingList.services.admin_support_service.ADMIN_SUPPORT_AUDIT_FILE", tmp_path / "audit.json")
    monkeypatch.setattr("PushShoppingList.services.feedback_service.FEEDBACK_FILE", tmp_path / "feedback.json")
    configure_recipe_save_storage(monkeypatch, tmp_path)
    configure_model_files(monkeypatch, tmp_path, [
        "gpt-5.5", "gpt-5.4-mini", "gpt-4o-mini", "gpt-image-2.6-flare", "gpt-image-2.5-flare",
        "gpt-transcribe", "whisper-1", "gpt-6-luna", "gpt-6.3-astra", "gpt-image-2.6-sunburst",
    ])
    monkeypatch.setenv("OPENAI_STEP_IMAGE_MODEL", "gpt-image-1-mini")
    monkeypatch.setattr(accounts, "ADMIN_EMAIL", "alex@example.com")
    accounts.save_users({"users": [{
        "user_id": RECIPE_SAVE_TEST_USER_ID, "email": "alex@example.com", "username": "alex@example.com",
        "first_name": "Alex", "last_name": "Morgan", "account_status": "active",
    }]})
    calls = []

    def forbid_provider():
        calls.append("provider")
        raise AssertionError("Navigation cannot refresh the provider catalog")

    monkeypatch.setattr(models, "fetch_openai_models_from_api", forbid_provider)
    app = create_app({"TESTING": True})

    @app.get("/start-nav-test")
    def start():
        session["user_id"] = RECIPE_SAVE_TEST_USER_ID
        return redirect("/#settingsWorkspaceSection")

    yield app
    assert not calls


@pytest.mark.parametrize("identity", ["anonymous", "guest", "standard", "admin"])
def test_model_access(nav_app, monkeypatch, identity):
    client = nav_app.test_client()
    if identity == "guest":
        client.get("/guest/start")
    elif identity in ("admin", "standard"):
        if identity == "standard":
            monkeypatch.setattr(accounts, "ADMIN_EMAIL", "different@example.com")
        with client.session_transaction() as state:
            state["user_id"] = RECIPE_SAVE_TEST_USER_ID

    response = client.get("/?account_panel=chatgpt_models")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    admin = identity == "admin"
    assert html.count("data-model-nav") == (3 if admin else 0)
    assert html.count('id="chatGptModelsSection"') == int(admin)
    assert ('id="appProfileMenuAdminLabel"' in html) == admin
    assert ('data-settings-section="admin-support"' in html) == admin
    assert ('data-settings-panel="admin-support"' in html) == admin
    assert ('data-lazy-section="admin-support"' in html) == admin
    assert ("data-model-health" in html) == admin
    if not admin:
        assert client.get("/sections/admin-support").status_code == (401 if identity == "anonymous" else 204)
        assert client.get("/sections/user-devices", headers={"Accept":"application/json"}).status_code == (401 if identity == "anonymous" else 403)
        assert "OPENAI_STEP_IMAGE_MODEL" not in html
        denied = client.post("/admin/chatgpt-models", data={"action": "check_health"})
        assert denied.status_code in {302, 401, 403}


def test_missing_and_expired_cache_never_fetch_on_navigation(nav_app, monkeypatch):
    client = nav_app.test_client()
    monkeypatch.setattr(models, "openai_model_cache_is_fresh", lambda _: False)
    assert 'data-unverified="1"' in client.get("/start-nav-test", follow_redirects=True).get_data(as_text=True)
    monkeypatch.setattr(models, "load_openai_model_cache", lambda: {})
    assert 'data-unverified="1"' in client.get("/?account_panel=chatgpt_models").get_data(as_text=True)


def test_model_navigation(nav_app, monkeypatch):
    monkeypatch.setattr("PushShoppingList.routes.main_routes.device_status_summary", lambda: [{
        "device_label": "Test browser", "device_id": "fixture",
        "device_filter_key": "fixture", "activity_key": "active", "activity_label": "Recently active",
        "timestamp_label": "Today", "last_active_label": "Today", "minutes_inactive": 0, "minutes_hidden": 0,
    }])
    monkeypatch.setattr("PushShoppingList.routes.pdf_routes.scan_unlinked_cloudflare_pdfs", lambda: {
        "ok": True, "unlinked_pdf_count": 1, "total_cloudflare_pdfs": 4,
        "unlinked_pdfs": [{"filename": "fixture.pdf", "object_key": "recipe-pdfs/fixture.pdf"}],
    })
    scenario = Path(__file__).with_name("browser") / "model_navigation.cjs"
    report = run_browser(nav_app, scenario.read_text(encoding="utf-8"), {"screens": os.getenv("MODEL_QA")})
    assert report["errors"] == []
    assert report["writes"] == []
