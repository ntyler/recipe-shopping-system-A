"""Sessions lists account logins, never notification registrations or other users."""
import json
from pathlib import Path
from types import SimpleNamespace

from PushShoppingList.services import device_session_service as devices
from test_ingredient_image_lightbox import run_browser
from test_rules_editor import rules_app
from test_sign_out_navigation import auth_app
from test_store_permissions import sign_in


def test_logins_follow_sign_in_and_sign_out(auth_app):
    desktop, phone = auth_app.test_client(), auth_app.test_client()
    desktop.environ_base["HTTP_USER_AGENT"] = "Mozilla/5.0 (Windows NT 10.0) Chrome/120.0"
    phone.environ_base["HTTP_USER_AGENT"] = "Mozilla/5.0 (iPhone) Version/17.0 Mobile Safari/604.1"
    url = "/api/account/sessions?viewer_user_id=public-auth-user"
    for client in (desktop, phone):
        assert client.post("/auth/firebase-login", json={"idToken": "remembered"}).status_code == 200
    result = desktop.get(url)
    assert result.cache_control.private and result.cache_control.no_store
    assert set(result.json) == {"user_id", "email", "sessions", "last_sign_in_at"}
    sessions = result.json["sessions"]
    assert len(sessions) == 2
    assert all(set(row) == {"current", "device", "first_seen", "last_seen"} for row in sessions)
    assert {row["device"]: row["current"] for row in sessions} == {
        "Chrome on Windows": True, "Safari on iPhone": False,
    }
    assert {row["device"]: row["current"] for row in phone.get(url).json["sessions"]} == {
        "Chrome on Windows": False, "Safari on iPhone": True,
    }
    # Renewals and additional tabs share a single login.
    assert desktop.post("/auth/firebase-login", json={"idToken": "remembered"}).status_code == 200
    assert len(desktop.get(url).json["sessions"]) == 2
    assert phone.post("/auth/logout", json={}).json["authenticated"] is False
    assert phone.get(url).status_code == 401
    remaining = desktop.get(url).json["sessions"]
    assert len(remaining) == 1 and remaining[0]["current"]


def test_session_list_excludes_other_accounts_guests_and_expired_logins(rules_app, monkeypatch):
    now = devices.time.time()
    monkeypatch.setattr(devices, "time", SimpleNamespace(time=lambda: now))
    first, second, other, guest = [rules_app.test_client() for _ in range(4)]
    url = "/api/account/sessions?viewer_user_id=user-a"
    for client, owner in ((first, "user-a"), (second, "user-a"), (other, "user-b")):
        sign_in(client, owner)
        assert client.get("/auth/session").json["authenticated"]
    assert other.get(url).status_code == 403
    assert first.get(url + "&viewer_user_id=user-b").status_code == 403
    assert first.get("/api/account/sessions").status_code == 403
    guest.get("/guest/start")
    assert guest.get(url).status_code in (401, 403)
    assert len(first.get(url).json["sessions"]) == 2
    assert len(other.get("/api/account/sessions?viewer_user_id=user-b").json["sessions"]) == 1
    now += rules_app.permanent_session_lifetime.total_seconds() - 600
    previous = first.get(url).json["sessions"]
    now += 601
    latest = first.get(url).json["sessions"]
    assert len(latest) == 1 and latest[0]["current"]
    assert latest[0]["first_seen"] == previous[0]["first_seen"]
    assert latest[0]["last_seen"] > previous[0]["last_seen"]


def test_browser_sessions_sync(rules_app, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    cookies = []
    for _ in range(2):
        client = rules_app.test_client()
        sign_in(client, "user-a")
        cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
        cookies.append({"name": cookie.key, "value": cookie.value})
    scenario = Path(__file__).with_name("browser") / "session_settings_sync.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(scenario.resolve()))})", cookies)
    assert result["errors"] == []
