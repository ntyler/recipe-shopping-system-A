"""Per-account interface preferences and Settings navigation."""
import json
import os
from pathlib import Path

from PushShoppingList.services import account_runtime_storage_service as runtime
from PushShoppingList.services import interface_preferences_service as prefs
from PushShoppingList.services import user_account_service as accounts
from test_account_runtime_storage_service import migrate_accounts, account_record
from test_ingredient_image_lightbox import run_browser
from test_rules_editor import rules_app

URL = "/account/preferences"


def signed_in(app, user="user-a"):
    client = app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = user
    return client


def save(client, config, **changes):
    return client.post(URL, json={"revision": config["preferences"]["revision"], "changes": changes},
                       headers={"X-CSRF-Token": config["csrf"]})


def test_account_preferences_isolation_and_concurrent_writes(rules_app):
    first = signed_in(rules_app)
    other = signed_in(rules_app, "user-b")
    empty = first.get(URL)
    assert "no-store" in empty.headers["Cache-Control"]
    config = empty.json
    assert config["preferences"]["bindings"]["search"] == "Mod+K"
    assert save(other, config, enabled=False).status_code == 403
    assert save(first, config, date="YYYY-MM-DD", enabled=False).status_code == 200
    assert save(first, config, time="12").status_code == 409
    assert signed_in(rules_app).get(URL).json["preferences"]["date"] == "YYYY-MM-DD"
    assert other.get(URL).json["preferences"] == config["preferences"]
    with first.session_transaction() as session:
        session["user_id"] = "user-b"
    assert save(first, config, enabled=False).status_code == 403
    client = rules_app.test_client()
    assert client.get(URL, headers={"Accept": "application/json"}).status_code == 401
    with client.session_transaction() as session:
        session["verification_user_id"] = "user-a"
    assert save(client, config, enabled=False).status_code == 403


def test_reject_invalid_and_conflicting_preferences(rules_app):
    client = signed_in(rules_app)
    config = client.get(URL).json
    for changes in ({"bindings": {"search": "Mod+W"}}, {"bindings": {"home": "Mod+K"}},
                    {"bindings": {"home": "K"}}, {"bindings": {"unknown": ""}},
                    {"enabled": 1}, {"language": "es"}, {"numbers": []}, {"date": "invalid"},
                    {"user_id": "user-b"}, {"time": True}):
        assert save(client, config, **changes).status_code == 400
    assert client.get(URL).json == config


def test_guest_preferences_and_admin_visibility(rules_app, monkeypatch):
    monkeypatch.setattr(accounts, "ADMIN_EMAIL", "user-a@example.com")
    monkeypatch.setattr(accounts, "SUPPORT_ADMIN_EMAILS", {"user-a@example.com"})
    client = rules_app.test_client()
    client.get("/guest/start")
    config = client.get(URL).json
    assert config["guest"]
    assert save(client, config, time="24").status_code == 200
    assert client.get(URL).json["preferences"]["time"] == "24"
    other = rules_app.test_client()
    other.get("/guest/start")
    assert other.get(URL).json["preferences"]["time"] == "system"
    for browser, admin in [(client, False), (signed_in(rules_app, "user-b"), False), (signed_in(rules_app), True)]:
        html = browser.get("/").get_data(as_text=True)
        assert ('id="settingsScreenPreviewPanel"' in html) == admin
        assert ('id="screenSettingsCard"' in html) == admin
        assert 'id="settingsKeyboardShortcutsPanel"' in html
        assert 'id="settingsLanguagePanel"' in html
        assert "Open Display Settings" not in html


def test_interface_preferences_in_encrypted_profile(rules_app, tmp_path, monkeypatch):
    record = account_record()
    record["interface_preferences"] = {**prefs.DEFAULTS, "revision": 1, "date": "DD/MM/YYYY"}
    source, _ = migrate_accounts(monkeypatch, tmp_path, [record])
    before = source.read_bytes()
    monkeypatch.setenv(runtime.ACCOUNT_BACKEND_ENV, "db_only")
    client = signed_in(rules_app, record["user_id"])
    config = client.get(URL).json
    assert config["preferences"]["date"] == "DD/MM/YYYY"
    assert save(client, config, bindings={"home": "Alt+H"}).status_code == 200
    stored = accounts.load_users()["users"][0]
    assert stored["interface_preferences"]["bindings"]["home"] == "Alt+H"
    assert stored["two_factor"] == record["two_factor"]
    assert source.read_bytes() == before


def test_browser_preferences(rules_app, monkeypatch):
    monkeypatch.setattr(accounts, "ADMIN_EMAIL", "user-a@example.com")
    monkeypatch.setattr(accounts, "SUPPORT_ADMIN_EMAILS", {"user-a@example.com"})
    client = signed_in(rules_app)
    cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    scenario = Path(__file__).with_name("browser") / "interface_preferences.cjs"
    report = run_browser(rules_app, f"require({json.dumps(str(scenario.resolve()))})", {
        "name": cookie.key, "value": cookie.value, "screens": os.getenv("SETTINGS_CONTACT_QA"),
    })
    assert report["errors"] == []
