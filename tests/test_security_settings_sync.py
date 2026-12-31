"""Cross-session updates in Settings > Security, using temporary accounts only."""
import json
from pathlib import Path

from werkzeug.security import generate_password_hash

from PushShoppingList.services import user_account_service as accounts
from PushShoppingList.services.two_factor_service import totp_code
from test_ingredient_image_lightbox import run_browser
from test_rules_editor import rules_app
from test_store_permissions import sign_in


STATUS = "/api/account/security?viewer_user_id=user-a"


def test_security_status_is_private_and_setup_is_session_specific(rules_app, monkeypatch):
    monkeypatch.setattr(accounts, "generate_backup_codes", lambda: ["SAMPLE-ONLY"])
    first, second, other = [rules_app.test_client() for _ in range(3)]
    sign_in(first, "user-a")
    sign_in(second, "user-a")
    sign_in(other, "user-b")
    assert other.get(STATUS).status_code == 403
    assert other.post("/account/2fa/start", data={"security_viewer_id": "user-a"}).status_code == 403
    assert second.get(STATUS + "&viewer_user_id=user-b").status_code == 403
    guest = rules_app.test_client()
    guest.get("/guest/start")
    assert guest.get(STATUS, headers={"Accept": "application/json"}).status_code in (401, 403)

    assert first.post("/account/2fa/start").status_code == 302
    secret = accounts.find_user_by_id("user-a")["two_factor_setup"]["secret"]
    assert first.get(STATUS).json["setup_in_this_session"]
    pending = second.get(STATUS)
    assert pending.cache_control.private and pending.cache_control.no_store
    assert set(pending.json) == {
        "user_id", "auth_provider", "email", "email_verified", "two_factor_enabled",
        "two_factor_setup_pending", "setup_in_this_session", "two_factor_backup_codes_remaining",
    }
    assert pending.json["two_factor_setup_pending"] and not pending.json["setup_in_this_session"]
    assert secret not in pending.get_data(as_text=True)
    assert secret not in second.get("/").get_data(as_text=True)
    assert secret in first.get("/").get_data(as_text=True)
    second.post("/account/2fa/start")
    assert accounts.find_user_by_id("user-a")["two_factor_setup"]["secret"] == secret
    second.post("/account/2fa/enable", data={"code": totp_code(secret)})
    assert not first.get(STATUS).json["two_factor_enabled"]
    first.post("/account/2fa/enable", data={"code": totp_code(secret)})
    enabled = second.get(STATUS)
    assert enabled.json["two_factor_enabled"]
    assert not enabled.json["two_factor_setup_pending"]
    assert enabled.json["two_factor_backup_codes_remaining"] == 1
    assert set(enabled.json) == set(pending.json)
    assert "SAMPLE-ONLY" not in second.get("/").get_data(as_text=True)
    assert "SAMPLE-ONLY" in first.get("/").get_data(as_text=True)
    assert not other.get("/api/account/security?viewer_user_id=user-b").json["two_factor_enabled"]


def test_security_settings_sync_between_browsers(rules_app, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setattr(accounts, "verify_totp_code", lambda secret, code: code == "123456")
    monkeypatch.setattr(accounts, "generate_backup_codes", lambda: ["SAMPLE-ONLY", "OTHER-FAKE"])
    data = accounts.load_users()
    accounts.find_user_by_id_in_payload(data, "user-a")["password_hash"] = generate_password_hash("test-password")
    accounts.save_users(data)
    client = rules_app.test_client()
    sign_in(client, "user-a")
    cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    scenario = Path(__file__).with_name("browser") / "security_settings_sync.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(scenario.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    }, timeout=300)
    assert result["errors"] == []
