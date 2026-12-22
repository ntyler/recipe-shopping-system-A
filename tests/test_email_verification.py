"""No live provider credentials, SMTP delivery or account data in these tests."""
import json
import os
from pathlib import Path

import pytest

from PushShoppingList.routes import account_routes, main_routes
from PushShoppingList.services import admin_support_service as support
from PushShoppingList.services import email_verification_service as verification
from PushShoppingList.services import guest_session_service as guests
from PushShoppingList.services import user_account_service as accounts
from test_ingredient_image_lightbox import run_browser
from test_public_auth_page import seeded_app

LOGIN = "/auth/firebase-login"
ACTION = "/auth/verification"
DIRECTORY = "/account/user-management"
ADDRESS = "sample@example.test"


@pytest.fixture
def app(monkeypatch, tmp_path):
    app = seeded_app(monkeypatch, tmp_path)
    app.outbox = []
    monkeypatch.setattr(support, "ADMIN_SUPPORT_AUDIT_FILE", tmp_path / "audit.json")
    monkeypatch.setattr(accounts, "ADMIN_EMAIL", "cook@example.com")
    monkeypatch.setattr(main_routes, "firebase_web_config", lambda: {
        "appId": "test", "apiKey": "test", "authDomain": "example.test", "projectId": "test",
    })
    monkeypatch.setattr(verification.mail, "password_reset_email_configured", lambda: False)
    monkeypatch.setattr(verification.mail, "send_account_verification_email",
                        lambda user, url: app.outbox.append((user["email"], url)) or {"ok": True})
    monkeypatch.setattr(verification, "_admin_link", lambda user: "https://example.test/action")
    monkeypatch.setenv("SHOPPING_APP_ACCOUNT_LINK_BASE_URL", "https://example.test")

    def provider(url, **kwargs):
        assert url.endswith("accounts:sendOobCode") and not kwargs["allow_redirects"]
        app.outbox.append(kwargs["json"])
        return type("Delivery", (), {"status_code": 200})

    monkeypatch.setattr(verification.requests, "post", provider)

    def verify(token):
        if token not in ("initial", "confirmed", "other", "corrected", "google", "collision"):
            return {"ok": False, "errors": ["Please sign in again."]}
        return {"ok": True, "firebase_user": {
            "uid": token if token in ("other", "collision", "google") else "sample",
            "email": {"corrected": "changed@example.test", "collision": "cook@example.com"}.get(token, ADDRESS),
            "email_verified": token != "initial",
            "firebase": {"sign_in_provider": "google.com" if token == "google" else "password"},
        }}
    monkeypatch.setattr(account_routes, "firebase_user_from_id_token", verify)
    return app


def register(client):
    result = client.post(LOGIN, json={
        "interactive": True, "registration": True, "idToken": "initial",
        "email_verified": True, "profile": {"email": "cook@example.com", "admin": True, "email_verified": True},
    })
    assert result.json == {"success": True, "requires_verification": True}
    with client.session_transaction() as state:
        assert not state.get("user_id") and not state.get("pending_2fa_user_id")
        return state["verification_user_id"], {"X-CSRF-Token": state["verification_csrf"]}


def update(uid, **updates):
    payload = accounts.load_users()
    next(row for row in payload["users"] if row["user_id"] == uid).update(updates)
    accounts.save_users(payload)


def test_pending_registration_and_activation(app, tmp_path):
    client = app.test_client()
    uid, csrf = register(client)
    row = accounts.find_user_by_id(uid)
    assert row["account_status"] == accounts.PENDING_EMAIL and not row["email_verified_at"]
    assert row["email"] == ADDRESS and not accounts.is_admin_user(row)
    assert row["created_at"] and row["verification_requested_at"]
    assert not (tmp_path / "users" / uid).exists()
    assert app.outbox == [{"idToken": "initial", "requestType": "VERIFY_EMAIL", "email": ADDRESS}]
    assert client.get("/auth/session").json["user"] is None
    html = client.get("/").get_data(as_text=True)
    assert "Check your email" in html and ADDRESS in html and "data-app-layout" not in html
    for path in ("/sections/account", DIRECTORY, "/search?q=rice"):
        assert client.get(path, headers={"Accept": "application/json"}).status_code == 403
    assert client.post(LOGIN, json={"idToken": "confirmed"}).status_code == 403
    assert client.post(LOGIN, json={"idToken": "other"}, headers=csrf).status_code == 403
    assert client.post(LOGIN, json={"idToken": "corrected"}, headers=csrf).status_code == 403
    assert client.post(LOGIN, json={"idToken": "initial"}, headers=csrf).json["requires_verification"]
    assert client.post(LOGIN, json={"idToken": "confirmed"}, headers=csrf).json["user"]["email_verified"]
    activated = accounts.find_user_by_id(uid)
    assert activated["account_status"] == "active" and activated["email_verified_at"]
    assert (tmp_path / "users" / uid).is_dir()
    assert client.post(LOGIN, json={"idToken": "confirmed"}).status_code == 200
    assert accounts.find_user_by_id(uid)["email_verified_at"] == activated["email_verified_at"]
    assert len(accounts.load_users()["users"]) == 2
    assert client.post(ACTION, headers=csrf, json={"action": "resend"}).status_code == 403


def test_resend_correction_and_privacy(app):
    client = app.test_client()
    uid, csrf = register(client)
    payload = {"action": "resend", "idToken": "initial"}
    assert client.post(ACTION, json=payload).status_code == 403
    assert client.post(ACTION, json=payload, headers={**csrf, "Origin": "https://foreign.test"}).status_code == 403
    assert client.post(ACTION, headers=csrf, json=payload).status_code == 429
    assert client.post(ACTION, headers=csrf, json={**payload, "idToken": "other"}).status_code == 403
    update(uid, verification_requested_at="")
    assert client.post(ACTION, headers=csrf, json=payload).json["success"]
    update(uid, verification_requested_at="")
    change = {**payload, "action": "change", "email": "changed@example.test"}
    assert client.post(ACTION, headers=csrf, json=change).json["success"]
    assert app.outbox[-1]["requestType"] == "VERIFY_AND_CHANGE_EMAIL"
    assert accounts.find_user_by_id(uid)["email"] == ADDRESS
    assert client.post(LOGIN, headers=csrf, json={"idToken": "corrected"}).json["user"]["email"] == change["email"]
    assert "exists" not in (client.get("/auth/account-exists?email=other@example.test").json or {})


def test_failure_restore_and_second_factor(app, monkeypatch):
    def fail(*_):
        raise RuntimeError("SECRET")
    monkeypatch.setattr(verification, "_firebase_send", fail)
    client = app.test_client()
    uid, csrf = register(client)
    html = client.get("/").get_data(as_text=True)
    assert "couldn" in html and "SECRET" not in html
    update(uid, verification_requested_at="")
    response = client.post(ACTION, headers=csrf, json={
        "action": "change", "email": "changed@example.test", "idToken": "initial",
    })
    assert not response.json["success"] and response.json["retry_after"] == 60
    assert not accounts.find_user_by_id(uid).get("verification_change_email")
    update(uid, two_factor={"enabled": True, "secret": "TEST"})
    other = app.test_client()
    assert other.post(LOGIN, json={"idToken": "initial"}).json["requires_verification"]
    assert other.post(LOGIN, json={"idToken": "expired"}).status_code == 401
    assert client.post(LOGIN, headers=csrf, json={"idToken": "confirmed"}).json["requires_2fa"]
    session = client.get("/auth/session").json
    assert session["pending_2fa"] and not session["authenticated"] and not session["requires_verification"]


def test_verified_provider_collision_inactive_and_legacy(app):
    client = app.test_client()
    assert client.post(LOGIN, json={"idToken": "collision"}).status_code == 400
    assert client.post(LOGIN, json={"idToken": "google"}).json["user"]["email_verified"]
    assert not app.outbox
    update("public-auth-user", firebase_email_verified=False, email_verified_at="2026-01-01T00:00:00Z")
    with client.session_transaction() as state:
        state["user_id"] = "public-auth-user"
    assert client.get("/auth/session").json["requires_verification"]
    assert not accounts.is_admin_user(accounts.find_user_by_id("public-auth-user"))
    uid = accounts.load_users()["users"][-1]["user_id"]
    update(uid, account_status="inactive")
    assert app.test_client().post(LOGIN, json={"idToken": "google"}).status_code == 400


def test_one_time_guest_import(app, tmp_path):
    client = app.test_client()
    client.get("/guest/start")
    with client.session_transaction() as state:
        guest = tmp_path / "guests" / state["guest_session_id"]
    guest.mkdir(parents=True, exist_ok=True)
    (guest / "shopping_list.txt").write_text("rice")
    (guest / "unrelated.txt").write_text("unrelated")
    uid, csrf = register(client)
    dest = tmp_path / "users" / uid
    assert not dest.exists()
    assert not client.get("/auth/session").json["authenticated"]
    assert client.post(LOGIN, json={"idToken": "confirmed"}, headers=csrf).status_code == 200
    assert (dest / "shopping_list.txt").read_text() == "rice" and not (dest / "unrelated.txt").exists()
    assert not guests.guest_session_can_accept_writes(guest.name)
    (guest / "shopping_list.txt").write_text("beans")
    client.post(LOGIN, json={"idToken": "confirmed"})
    assert (dest / "shopping_list.txt").read_text() == "rice"


def test_pending_sign_out_revokes_the_challenge_and_sign_in_does_not_resend(app):
    client = app.test_client()
    uid, headers = register(client)
    name = app.config["SESSION_COOKIE_NAME"]
    old_cookie = client.get_cookie(name).value
    assert client.post("/auth/logout").json["authenticated"] is False
    client.set_cookie(name, old_cookie)
    assert client.post(ACTION, headers=headers, json={"action": "resend", "idToken": "initial"}).status_code == 403
    assert not client.get("/auth/session").json["requires_verification"]
    fresh = app.test_client()
    assert fresh.post(LOGIN, json={"idToken": "initial", "interactive": True}).json["requires_verification"]
    with fresh.session_transaction() as state:
        assert state["verification_user_id"] == uid
    assert len(app.outbox) == 1


def test_admin_resend_is_limited_and_audited(app, monkeypatch):
    uid, _ = register(app.test_client())
    client = app.test_client()
    with client.session_transaction() as state:
        state["user_id"] = "public-auth-user"
    directory = client.get(DIRECTORY).json
    assert next(u for u in directory["users"] if u["id"] == uid)["state"] == "pending"
    body = {"id": uid, "action": "resend", "reason": "Requested by user"}
    csrf = {"X-CSRF-Token": directory["csrf"]}
    assert client.post(DIRECTORY, json=body).status_code == 403
    assert client.post(DIRECTORY, headers=csrf, json=body).status_code == 400
    monkeypatch.setattr(verification.mail, "password_reset_email_configured", lambda: True)
    update(uid, verification_requested_at="")
    assert client.post(DIRECTORY, headers=csrf, json=body).status_code == 200
    assert client.post(DIRECTORY, headers=csrf, json=body).status_code == 400
    assert client.get(DIRECTORY).json["events"][0]["action"] == "Verification requested"
    assert accounts.find_user_by_id(uid)["account_status"] == accounts.PENDING_EMAIL
    assert client.post(DIRECTORY, headers=csrf, json={**body, "action": "grant"}).status_code == 400


def test_local_code_expiry_and_replay(app):
    client = app.test_client()
    data = dict(username="new", email=ADDRESS, password="sample-secret", confirm_password="sample-secret")
    client.post("/account/create", data=data)
    with client.session_transaction() as state:
        uid = state["verification_user_id"]
        csrf = {"X-CSRF-Token": state["verification_csrf"]}
        assert "account_verification_link" not in state
    token = app.outbox[-1][1].split("#")[1]
    assert token not in client.get("/").get_data(as_text=True)
    verification_record = accounts.find_user_by_id(uid)["account_verification"]
    verification_record["expires_at"] = "2000-01-01T00:00:00Z"
    update(uid, account_verification=verification_record, verification_requested_at="")
    client.post("/account/verify", data={"token": token})
    assert not client.get("/auth/session").json["authenticated"]
    client.post(ACTION, json={"action": "resend"}, headers=csrf)
    token = app.outbox[-1][1].split("#")[1]
    client.post("/account/verify", data={"token": token})
    assert client.get("/auth/session").json["authenticated"]
    other = app.test_client()
    other.post("/account/verify", data={"token": token})
    assert not other.get("/auth/session").json["authenticated"]


def test_verification_browser(app):
    path = Path(__file__).parent / "browser" / "email_verification.cjs"
    result = run_browser(app, f"require({json.dumps(str(path.resolve()))})",
                         {"screens": os.getenv("SETTINGS_CONTACT_QA")})
    assert result["checks"] == 16
    assert len(app.outbox) == 1
