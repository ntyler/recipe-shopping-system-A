import json
import os
from pathlib import Path

import pytest

from PushShoppingList.services import admin_support_service as support
from PushShoppingList.services import feedback_service as feedback
from PushShoppingList.services import user_account_service as accounts
from test_ingredient_image_lightbox import run_browser
from test_interface_preferences import run_preference_sync, save
from test_rules_editor import rules_app


URL = "/account/user-management"


@pytest.fixture
def directory(rules_app, tmp_path, monkeypatch):
    monkeypatch.setattr(feedback, "FEEDBACK_FILE", tmp_path / "feedback.json")
    monkeypatch.setattr(feedback, "FEEDBACK_UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(feedback, "queue_support_notification", lambda *args: None)
    monkeypatch.setattr(support, "ADMIN_SUPPORT_AUDIT_FILE", tmp_path / "audit.json")
    monkeypatch.setattr(support, "USER_DATA_DIR", tmp_path / "user_data")
    monkeypatch.setattr("PushShoppingList.services.device_status_service.device_status_summary", lambda **_: [
        {"device_label": "Edge on Windows", "activity_label": "Recently active", "user_id": "user-b",
         "timestamp": "2026-07-20T10:00:00Z", "last_active_at": "2026-07-20T10:00:00Z", "user_agent": "private-agent"},
        {"device_label": "private-device", "user_id": "user-a"},
    ])
    notices = []
    monkeypatch.setattr(support, "send_admin_support_access_email", lambda target, *_: notices.append(target["user_id"]))
    monkeypatch.setattr(accounts, "ADMIN_EMAIL", "user-a@example.com")
    monkeypatch.setattr(accounts, "BUILT_IN_ADMIN_EMAILS", {"second@example.com"})
    monkeypatch.setattr(accounts, "SUPPORT_ADMIN_EMAILS", {"configured@example.com", "both@example.com"})
    names = [
        ("user-a", "Morgan Reed"), ("configured", "Jamie Chen"), ("granted", "Avery Wells"),
        ("user-b", "Taylor Brooks"), ("inactive", "Riley Price"), ("both", "Jordan Park"),
        ("second", "Alex Diaz"), ("ella", "Ella Stone"), ("robin", "Robin Lund"),
        ("jay", "Jay Rhodes"), ("blocked", "Cameron Hall"), ("demo", "Guest Demo")
    ]
    users = []
    for i, (uid, name) in enumerate(names):
        first, last = name.split()
        users.append({
            "user_id": uid, "email": uid + "@example.com", "username": uid,
            "first_name": first, "last_name": last,
            "created_at": "2026-04-01T10:00:00Z", "auth_provider": "local",
            "last_login_at": "" if i > 8 else f"2026-07-{22-i:02d}T15:25:00Z",
            "two_factor": {"enabled": i in (0, 2, 6), "secret": "private-secret"},
            "password_hash": "private-password", "phone": "private-phone",
            "account_status": "pending_email_verification" if uid == "inactive" else "inactive" if uid == "blocked" else "active",
            "is_guest_demo": uid == "demo", "admin_access_enabled": uid in {"both", "granted", "blocked"},
        })
    next(user for user in users if user["user_id"] == "user-b")["membership"] = {
        "plan_id": "plus", "status": "active", "private": "private-billing",
    }
    accounts.save_users({"users": users})
    feedback.save_feedback_payload({"feedback": [
        {"feedback_id": "FB-1001", "subject": "Import issue", "user": {"user_id": "user-b"},
         "assigned_to": "granted", "status": "Submitted", "created_at": "2026-07-21T10:00:00Z"},
        {"feedback_id": "FB-1002", "subject": "Shopping list", "user": {"user_id": "user-b"},
         "assigned_to": "granted", "status": "Resolved", "created_at": "2026-07-22T10:00:00Z"},
        {"feedback_id": "FB-1003", "subject": "Meal planner", "user": {"user_id": "ella"},
         "assigned_to": "configured", "status": "Submitted", "created_at": "2026-07-20T10:00:00Z"},
    ]})
    return notices


def signed_in(app, uid):
    client = app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = uid
    return client


def post(client, token, action, uid, reason="Support rotation"):
    return client.post(URL, headers={"X-CSRF-Token": token}, json={"action": action, "id": uid, "reason": reason})


def test_directory_preferences_are_personal_and_admin_only(rules_app, directory):
    url = "/account/preferences"
    desktop = signed_in(rules_app, "user-a")
    phone = signed_in(rules_app, "user-a")
    other = signed_in(rules_app, "granted")
    ordinary = signed_in(rules_app, "user-b")
    initial = desktop.get(url).json
    stale = phone.get(url).json
    filters = dict(management_all_sort="name", management_admins_sources="Granted Admin",
                   management_all_mfa="false", management_events_from="2026-01-01",
                   management_support_through="2026-12-31", management_devices_size="10",
                   management_devices_guest="expired")
    assert save(desktop, initial, **filters).status_code == 200
    assert save(phone, stale, management_all_verified="true").status_code == 409
    synced = phone.get(url).json
    assert {k: synced["preferences"][k] for k in filters} == filters
    assert other.get(url).json["preferences"]["management_all_sort"] == "login"
    assert save(other, other.get(url).json, management_all_sort="status").status_code == 200
    assert save(ordinary, ordinary.get(url).json, management_all_sort="name").status_code == 403
    for invalid in ({"management_admins_sources": "User"}, {"management_all_mfa": True},
                    {"management_all_sort": []}, {"management_events_action": "unknown"},
                    {"management_events_actor": "user-a@example.com"}, {"management_devices_account": "guest:abc"},
                    {"management_devices_size": "1000"}, {"management_devices_type": "registered"},
                    {"management_events_through": "2025-12-31"}, {"management_support_from": "2026-02-29"},
                    {"management_devices_last_active_at_until": "yesterday"},
                    {"management_all_search": "private"}, {"management_support_reason": "private"}):
        assert save(phone, synced, **invalid).status_code == 400
    assert desktop.get(url).json["preferences"] == synced["preferences"]
    assert not support.load_audit_entries() and not directory
    # Recheck the current role on every save, even from an already open page.
    before = other.get(url).json
    payload = accounts.load_users()
    next(u for u in payload["users"] if u["user_id"] == "granted")["admin_access_enabled"] = False
    accounts.save_users(payload)
    assert save(other, before, management_all_sort="created").status_code == 403


def test_permissions_and_history(rules_app, directory):
    owner = signed_in(rules_app, "user-a")
    response = owner.get(URL)
    assert "no-store" in response.headers["Cache-Control"]
    token = response.json["csrf"]
    assert "private-" not in response.get_data(as_text=True)
    rows = {user["id"]: user for user in response.json["users"]}
    assert len(rows) == 11 and "demo" not in rows
    assert rows["granted"]["assigned"] == 1
    assert rows["user-b"]["submitted"] == 2 and rows["user-b"]["pending"] == 1
    assert rows["both"]["sources"] == ["Configured Admin", "Granted Admin"]
    assert rows["user-a"]["me"] and rows["second"]["action"] == ""
    assert "blocked" not in feedback.support_agents()
    guest = rules_app.test_client()
    assert guest.get(URL, headers={"Accept": "application/json"}).status_code == 401
    guest.get("/guest/start")
    assert guest.get(URL, headers={"Accept": "application/json"}).status_code == 403
    # An inactive account loses its authenticated session on the first request.
    for uid, expected in (("blocked", 401), ("user-b", 403), ("inactive", 403)):
        client = signed_in(rules_app, uid)
        assert client.get(URL).status_code == expected
        assert post(client, token, "review", "ella").status_code == expected
    assert owner.post("/account/admin-access", data={"target_user_id": "user-b", "admin_access_action": "grant"}).status_code == 403
    assert owner.post("/account/admin-support", data={"target_user_id": "user-b", "support_reason": "review"}).status_code == 403
    assert post(owner, "", "grant", "user-b").status_code == 403
    for uid in ("user-a", "second", "configured", "inactive", "demo", "missing", "granted"):
        assert post(owner, token, "grant", uid).status_code == 400
    for uid in ("user-a", "second", "configured", "user-b"):
        assert post(owner, token, "revoke", uid).status_code == 400
    assert post(owner, token, "grant", "user-b", "  ").status_code == 400
    assert post(owner, token, "review", "user-b", "").status_code == 400
    assert not support.load_audit_entries()
    assert post(owner, token, "grant", "user-b").status_code == 200
    assert "user-b" in feedback.support_agents()
    for uid in ("configured", "granted", "user-b"):
        client = signed_in(rules_app, uid)
        data = client.get(URL).json
        assert not data["owner"] and not data["events"]
        assert all(not row["action"] and "grantor" not in row for row in data["users"])
        assert post(client, data["csrf"], "grant", "ella").status_code == 403
        assert post(client, data["csrf"], "revoke", "granted").status_code == 403
    # Use a different support admin here. The last loop iteration is the account holder.
    reviewer = signed_in(rules_app, "configured")
    detail = post(reviewer, reviewer.get(URL).json["csrf"], "review", "user-b", "Check email verification")
    assert len(detail.json["history"]) == 1
    assert detail.json["membership"]["label"] == "Plus Plan"
    assert detail.json["usage"]["requests"] == 0
    assert [d["device_label"] for d in detail.json["devices"]] == ["Edge on Windows"]
    assert "devices" not in rows["user-b"] and "membership" not in rows["user-b"]
    assert "private-" not in detail.get_data(as_text=True)
    assert directory == ["user-b"]
    assert post(owner, token, "revoke", "user-b").status_code == 200
    assert client.get(URL).status_code == 403
    assert post(client, data["csrf"], "review", "ella").status_code == 403
    assert post(owner, token, "revoke", "both").status_code == 200
    assert "both" in feedback.support_agents() and "user-b" not in feedback.support_agents()
    assert post(owner, token, "revoke", "granted").status_code == 200
    assert feedback.load_feedback_payload()["feedback"][0]["assigned_to"] == "granted"
    events = owner.get(URL).json["events"]
    assert [e["action"] for e in events] == ["Admin revoked"] * 3 + ["Account reviewed", "Admin granted"]
    assert events[1]["after"] == ["Configured Admin"]
    assert events[-1]["before"] == ["User"] and events[-1]["reason"] == "Support rotation"


@pytest.mark.parametrize("uid", ["user-a", "configured", "granted"])
def test_self_access_has_no_side_effects(rules_app, directory, uid):
    client = signed_in(rules_app, uid)
    user = accounts.find_user_by_id(uid)
    support.record_support_access(user, user, "Historical self-review")
    entries = support.load_audit_entries()
    initial = client.get(URL).json
    token = initial["csrf"]
    headers = {"X-CSRF-Token": token}
    request = {"action": "review", "id": uid}
    assert client.post(URL, json=request).status_code == 403
    assert client.post(URL, json=request, headers={**headers, "Origin": "https://other.invalid"}).status_code == 403
    for payload in (request, {**request, "reason": "Old client still supplies a reason"}):
        response = client.post(URL, json=payload, headers=headers)
        assert response.status_code == 200 and response.cache_control.no_store
        assert response.json["account"]["user_id"] == uid
        assert [e["reason"] for e in response.json["history"]] == ["Historical self-review"]
        assert response.json["history"][0]["target_id"] == uid
        assert "private-secret" not in response.get_data(as_text=True)
        assert "private-password" not in response.get_data(as_text=True)
    legacy = client.post("/account/admin-support", data={"target_user_id": uid, "csrf_token": token})
    assert legacy.status_code == 302
    assert client.get(URL).json["previous"]["user_id"] == uid
    assert support.load_audit_entries() == entries
    assert not directory


def test_forged_self_review_and_missing_reasons_are_rejected(rules_app, directory):
    client = signed_in(rules_app, "user-a")
    token = client.get(URL).json["csrf"]
    for invalid in (None, " ", [], "x" * 301):
        response = client.post(URL, json={"action": "review", "id": "user-b", "me": True,
            "self": True, "actor": "user-b", "reason": invalid}, headers={"X-CSRF-Token": token})
        assert response.status_code == 400 and "account" not in response.json
    for action in ("review", "grant", "revoke", "resend", "grant_testing", "revoke_testing"):
        assert client.post(URL, json={"action": action, "id": "user-b", "self_review": True},
                           headers={"X-CSRF-Token": token}).status_code == 400
    client.post("/account/admin-support", data={"target_user_id": "user-b", "csrf_token": token})
    assert "previous" not in client.get(URL).json
    assert not directory and not support.load_audit_entries()


def test_history_scope_and_plan_switches(rules_app, directory):
    client = signed_in(rules_app, "user-a")
    token = client.get(URL).json["csrf"]
    admin = accounts.find_user_by_id("user-a")
    user = accounts.find_user_by_id("granted")
    # An old address may now be held by someone else.
    support.record_support_access(admin, dict(user, email=admin["email"]), "Different account")
    support.record_support_access(admin, dict(admin, email="former@example.com"), "Earlier review")
    assert [n["reason"] for n in support.support_access_notices_for_user(admin)] == ["Earlier review"]
    assert post(client, token, "grant_testing", "granted").status_code == 200
    path = "/account/plan-testing"
    response = client.post(path, headers={"X-CSRF-Token": token},
                           json={"plan": "free", "mode": "100"})
    assert response.status_code == 200
    before = response.json["dashboard"]["plan_testing"]
    events = post(client, token, "review", "user-a", "").json["history"]
    assert [e["target_id"] for e in events] == ["user-a", "user-a"]
    assert events[0]["action"] == "Testing plan changed" and events[0]["before"] == ["Admin Unlimited"]
    assert events[0]["after"] == ["Free (100% simulated)"] and not events[0]["reason"]
    assert events[1]["reason"] == "Earlier review"
    assert client.get(path).json["dashboard"]["plan_testing"] == before
    secondary = signed_in(rules_app, "granted")
    secondary_token = secondary.get(URL).json["csrf"]
    visible = post(secondary, secondary_token, "review", "granted", "").json["history"]
    assert [e["reason"] for e in visible] == ["Different account"]
    assert not visible[0]["before"] and not visible[0]["after"]
    assert not directory


def test_review_preserves_older_activity_and_email_only_notices(rules_app, directory):
    client = signed_in(rules_app, "user-a")
    admin = accounts.find_user_by_id("user-a")
    legacy = {"action": support.AUDIT_ACTION, "target_email": admin["email"], "reason": "Legacy review"}
    previous = [dict(legacy, audit_id=str(i)) for i in range(500)]
    support.save_audit_entries(previous)
    response = post(client, client.get(URL).json["csrf"], "review", "user-b", "Review membership")
    assert response.status_code == 200
    assert support.load_audit_entries()[:-1] == previous
    assert support.support_access_notices_for_user(admin)[0]["reason"] == "Legacy review"
    assert [e["reason"] for e in response.json["history"]] == ["Review membership"]
    assert directory == ["user-b"]


def test_review_uses_only_target_monthly_totals(rules_app, directory):
    owner = signed_in(rules_app, "user-a")
    token = owner.get(URL).json["csrf"]
    target = support.USER_DATA_DIR / "user-b"
    target.mkdir(parents=True, exist_ok=True)
    ledger = target / "openai_usage.json"
    original = json.dumps({"records": [
        {"feature": "pantry-photo", "metadata": {"source": "private-location"}},
        {"feature": "pantry-photo", "month": "2001-01"},
    ]})
    ledger.write_text(original)
    response = post(owner, token, "review", "user-b")
    assert response.json["usage"]["scans"] == 1
    assert response.json["usage"]["requests"] == 1
    assert "private-location" not in response.get_data(as_text=True)
    assert ledger.read_text() == original
    assert not (support.USER_DATA_DIR / "ella").exists()
    empty = post(owner, token, "review", "ella")
    assert empty.json["membership"] is None and empty.json["usage"]["requests"] == 0
    assert not (support.USER_DATA_DIR / "ella").exists()
    assert directory == ["user-b", "ella"]


def test_audit_write_failure(rules_app, directory, monkeypatch):
    def fail(*args):
        raise OSError("unavailable")
    monkeypatch.setattr(support, "save_audit_entries", fail)
    with pytest.raises(OSError):
        support.update_account_admin_access(accounts.find_user_by_id("user-a"), "user-b", True, "New staff")
    assert not accounts.is_admin_user(accounts.find_user_by_id("user-b"))


def test_directory_handles_unavailable_tickets(rules_app, directory):
    feedback.FEEDBACK_FILE.write_text("{", encoding="utf-8")
    data = signed_in(rules_app, "user-a").get(URL).json
    assert all(row["assigned"] is None and row["submitted"] is None for row in data["users"])
    assert data["events"] == []


def test_legacy_support_and_admin_link(rules_app, directory):
    owner = signed_in(rules_app, "user-a")
    page = owner.get("/sections/admin-support").get_data(as_text=True)
    with owner.session_transaction() as session:
        csrf = session["admin_csrf"]
    assert 'data-token="' + csrf + '"' in page
    assert "settingsUserManagementPanel" in page
    assert 'name="admin_access_action"' not in page
    assert owner.post("/account/admin-support", data={
        "target_user_id": "user-b", "support_reason": "Review ticket", "csrf_token": csrf,
    }).status_code == 302
    assert owner.get(URL).json["previous"]["user_id"] == "user-b"
    assert "previous" not in owner.get(URL).json
    assert directory == ["user-b"]


def test_directory_sync_browser(rules_app, directory, monkeypatch):
    owner = accounts.find_user_by_id("user-a")
    support.record_support_access(owner, owner, "Existing review")
    monkeypatch.setattr("PushShoppingList.routes.main_routes.device_status_summary", lambda: [
        {"device_id": f"device-{uid}", "device_label": label, "user_id": uid,
         "account_type": "registered", "device_filter_key": f"account:{uid}", "device_filter_label": label,
         "account_display_name": label, "activity_key": "active", "activity_label": "Recently active",
         "first_seen_at": "2026-03-02T10:00:00Z", "last_active_at": "2026-12-01T10:00:00Z"}
        for uid, label in (("user-a", "Morgan Reed"), ("user-b", "Taylor Brooks"))
    ])
    run_preference_sync(rules_app, "user_management_sync.cjs")
    assert len(support.load_audit_entries()) == 1 and not directory


def test_activity_drawer_browser(rules_app, directory):
    owner = accounts.find_user_by_id("user-a")
    for index in range(12):
        support.record_support_access(owner, owner, f"Historical review {index + 1}")
    support.record_support_access(owner, dict(accounts.find_user_by_id("ella"), email=owner["email"]),
                                  "Different account with the same email")
    cookies = {}
    for uid in ("user-a", "configured"):
        client = signed_in(rules_app, uid)
        cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
        cookies[uid] = {"name": cookie.key, "value": cookie.value}
    scenario = Path(__file__).with_name("browser") / "account_activity.cjs"
    report = run_browser(rules_app, f"require({json.dumps(str(scenario.resolve()))})", {
        "cookies": cookies, "screens": os.getenv("SETTINGS_CONTACT_QA"),
    })
    assert report["errors"] == []
    assert directory == ["user-b"]
    assert len(support.load_audit_entries()) == 14


def test_directory_browser(rules_app, directory):
    cookies = {}
    for uid in ("user-a", "configured", "user-b"):
        client = signed_in(rules_app, uid)
        cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
        cookies[uid] = {"name": cookie.key, "value": cookie.value}
    scenario = Path(__file__).with_name("browser") / "user_management.cjs"
    report = run_browser(rules_app, f"require({json.dumps(str(scenario.resolve()))})", {
        "cookies": cookies, "screens": os.getenv("SETTINGS_CONTACT_QA"),
    })
    assert report["errors"] == []
    assert report["flashes"] == 0
    assert directory == ["user-b"] * 3
    assert not accounts.is_admin_user(accounts.find_user_by_id("user-b"))
