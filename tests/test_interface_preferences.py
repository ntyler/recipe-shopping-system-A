"""Per-account interface preferences and Settings navigation."""
import json
import os
from pathlib import Path

from bs4 import BeautifulSoup

from PushShoppingList.services import account_runtime_storage_service as runtime
from PushShoppingList.services import feedback_service as tickets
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


def test_first_visit_to_streamed_recipe_editor_can_save_preferences(rules_app):
    client = signed_in(rules_app)
    page = client.get("/recipe/edit", query_string={"viewer_user_id": "user-a", "url": "https://example.com/dish0"})
    assert page.status_code == 200
    config = json.loads(BeautifulSoup(page.data, "html.parser").select_one("#interfacePreferences").string)
    assert save(client, config, hide_ai_inferred_recipe_badges=False).status_code == 200
    assert client.get(URL).json["preferences"]["hide_ai_inferred_recipe_badges"] is False


def test_recipe_badges_sync_between_sessions_for_one_account(rules_app):
    laptop = signed_in(rules_app)
    phone = signed_in(rules_app)
    other = signed_in(rules_app, "user-b")
    initial = laptop.get(URL).json
    stale = phone.get(URL).json
    assert initial["preferences"]["hide_ai_inferred_recipe_badges"] is True
    assert initial["import_local_badges"]
    assert save(laptop, initial, hide_ai_inferred_recipe_badges=False).status_code == 200
    assert save(phone, stale, hide_ai_inferred_recipe_badges=True).status_code == 409
    synced = phone.get(URL).json
    assert synced["preferences"]["hide_ai_inferred_recipe_badges"] is False
    assert not synced["import_local_badges"]
    assert other.get(URL).json["preferences"]["hide_ai_inferred_recipe_badges"] is True
    assert save(phone, synced, time="24").status_code == 200
    latest = laptop.get(URL).json
    assert latest["preferences"]["hide_ai_inferred_recipe_badges"] is False
    assert save(laptop, latest, hide_ai_inferred_recipe_badges=True).status_code == 200
    assert phone.get(URL).json["preferences"]["hide_ai_inferred_recipe_badges"] is True


def test_appearance_syncs_for_one_account_before_first_paint(rules_app):
    laptop = signed_in(rules_app)
    phone = signed_in(rules_app)
    other = signed_in(rules_app, "user-b")
    config = laptop.get(URL).json
    assert config["preferences"]["appearance"] == "system"
    assert config["import_local_appearance"]
    assert save(laptop, config, appearance="dark", hide_ai_inferred_recipe_badges=False).status_code == 200
    mobile = phone.get(URL).json
    assert not mobile["import_local_appearance"]
    assert mobile["preferences"]["appearance"] == "dark"
    html = phone.get("/").get_data(as_text=True)
    assert html.index('data-account-appearance="dark"') < html.index("initializeSharedAppearance") < html.index("css/app.css")
    assert other.get(URL).json["preferences"]["appearance"] == "system"
    assert save(phone, mobile, appearance="light").status_code == 200
    synced = laptop.get(URL).json
    assert synced["preferences"]["appearance"] == "light"
    assert synced["preferences"]["hide_ai_inferred_recipe_badges"] is False
    assert save(laptop, synced, appearance="system").status_code == 200
    assert 'data-account-appearance="system"' in phone.get("/").get_data(as_text=True)


def test_assistant_view_syncs_without_undoing_or_overwriting_other_preferences(rules_app):
    desktop = signed_in(rules_app)
    phone = signed_in(rules_app)
    other = signed_in(rules_app, "user-b")
    original = desktop.get(URL).json
    stale = phone.get(URL).json
    assert {k: original["preferences"][k] for k in prefs.ASSISTANT_VIEW} == prefs.ASSISTANT_VIEW
    chat = "a123456789abcdefghij-_"
    saved = save(desktop, original, assistant_open=True, assistant_chat=chat)
    assert saved.status_code == 200
    assert "X-Edit-History" not in saved.headers
    assert save(phone, stale, assistant_open=False).status_code == 409
    latest = phone.get(URL).json
    assert latest["preferences"]["assistant_open"] is True
    assert latest["preferences"]["assistant_chat"] == chat
    assert save(phone, latest, assistant_open=False).status_code == 200
    closed = desktop.get(URL).json
    assert closed["preferences"]["assistant_open"] is False
    assert closed["preferences"]["assistant_chat"] == chat
    for invalid in ({"assistant_open": 1}, {"assistant_open": "false"}, {"assistant_open": None},
                    {"assistant_chat": []}, {"assistant_chat": "not a conversation"}, {"assistant_chat": None}):
        assert save(desktop, closed, **invalid).status_code == 400
    assert save(desktop, closed, assistant_chat="", time="24").status_code == 200
    latest = phone.get(URL).json
    assert latest["preferences"]["assistant_chat"] == ""
    assert latest["preferences"]["time"] == "24"
    assert other.get(URL).json["preferences"] == original["preferences"]


def test_shortcuts_sync_between_sessions_and_stay_private(rules_app):
    first = signed_in(rules_app)
    second = signed_in(rules_app)
    other = signed_in(rules_app, "user-b")
    initial = first.get(URL).json
    stale = second.get(URL).json
    custom = {**prefs.BINDINGS, "home": "Alt+H", "search": ""}
    assert save(first, initial, enabled=False, bindings=custom).status_code == 200
    assert save(second, stale, bindings=prefs.BINDINGS).status_code == 409
    synced = second.get(URL).json
    assert synced["preferences"]["enabled"] is False
    assert synced["preferences"]["bindings"] == custom
    assert other.get(URL).json["preferences"] == initial["preferences"]
    assert save(second, synced, enabled=True).status_code == 200
    latest = first.get(URL).json
    assert latest["preferences"]["enabled"] is True
    assert latest["preferences"]["bindings"] == custom
    assert save(first, latest, bindings=prefs.BINDINGS).status_code == 200
    assert second.get(URL).json["preferences"]["bindings"] == prefs.BINDINGS


def test_language_formats_sync_across_sessions_for_one_account(rules_app):
    desktop = signed_in(rules_app)
    phone = signed_in(rules_app)
    other = signed_in(rules_app, "user-b")
    initial = desktop.get(URL).json
    stale = phone.get(URL).json
    choices = {"language": "en-US", "numbers": "language", "date": "DD/MM/YYYY", "time": "24"}
    assert save(desktop, initial, **choices).status_code == 200
    assert save(phone, stale, date="MM/DD/YYYY").status_code == 409
    synced = phone.get(URL).json
    assert {key: synced["preferences"][key] for key in choices} == choices
    assert other.get(URL).json["preferences"] == initial["preferences"]
    assert save(phone, synced, time="12").status_code == 200
    latest = desktop.get(URL).json
    assert {key: latest["preferences"][key] for key in choices} == {**choices, "time": "12"}
    defaults = {key: "system" for key in choices}
    assert save(desktop, latest, **defaults).status_code == 200
    fresh = signed_in(rules_app).get(URL).json
    assert {key: fresh["preferences"][key] for key in choices} == defaults


def test_job_filters_sync_without_replacing_unrelated_preferences(rules_app):
    desktop, phone = signed_in(rules_app), signed_in(rules_app)
    other = signed_in(rules_app, "user-b")
    original = desktop.get(URL).json
    stale = phone.get(URL).json
    fields = dict(job_activity_active_only=True, job_activity_items="failed",
                  job_activity_date_from="2026-12-02", job_activity_date_to="2026-12-30")
    assert save(desktop, original, appearance="dark", **fields).status_code == 200
    assert save(phone, stale, job_activity_items="passed").status_code == 409
    current = phone.get(URL).json
    assert {k: current["preferences"][k] for k in fields} == fields
    assert save(phone, current, job_activity_date_from="", job_activity_date_to="").status_code == 200
    stored = desktop.get(URL).json["preferences"]
    assert stored["job_activity_date_from"] == stored["job_activity_date_to"] == ""
    assert stored["job_activity_active_only"] and stored["job_activity_items"] == "failed"
    assert stored["appearance"] == "dark"
    separate = other.get(URL).json["preferences"]
    assert {k: separate[k] for k in fields} == prefs.JOB_FILTERS


def test_ticket_preferences_sync_by_account_and_queue(rules_app, monkeypatch, tmp_path):
    monkeypatch.setattr(accounts, "ADMIN_EMAIL", "user-a@example.com")
    monkeypatch.setattr(accounts, "SUPPORT_ADMIN_EMAILS", {"user-a@example.com"})
    monkeypatch.setattr(tickets, "FEEDBACK_FILE", tmp_path / "feedback.json")
    desktop, phone = signed_in(rules_app), signed_in(rules_app)
    other = signed_in(rules_app, "user-b")
    initial = desktop.get(URL).json
    assert initial["preferences"]["feedback_admin_ai_expanded"] is False
    assert initial["preferences"]["feedback_admin_tab"] == "mine"
    fields = dict(feedback_mine_scope="closed", feedback_mine_status="Resolved", feedback_mine_sort="asc",
                  feedback_mine_category=tickets.FEEDBACK_TYPES[0], feedback_mine_priority="High",
                  feedback_newest_first=False, feedback_admin_agent="user-a", feedback_admin_routing="waiting",
                  feedback_admin_ai_expanded=True, feedback_admin_tab="admin")
    assert save(desktop, initial, **fields).status_code == 200
    synced = phone.get(URL).json
    assert {k: synced["preferences"][k] for k in fields} == fields
    assert synced["preferences"]["feedback_admin_scope"] == "open"
    assert save(phone, synced, feedback_admin_routing="", job_activity_items="failed").status_code == 200
    updated = desktop.get(URL).json
    assert updated["preferences"]["feedback_admin_ai_expanded"] is True
    assert updated["preferences"]["feedback_admin_tab"] == "admin"
    assert updated["preferences"]["feedback_admin_routing"] == ""
    assert updated["preferences"]["feedback_mine_status"] == "Resolved"
    for invalid in ({"feedback_admin_tab": "new"}, {"feedback_admin_tab": None}, {"feedback_admin_tab": ["mine"]},
                    {"feedback_admin_ai_expanded": 1}, {"feedback_admin_ai_expanded": "false"},
                    {"feedback_admin_agent": "user-b"}, {"feedback_admin_routing": "ai-resolved"},
                    {"feedback_admin_status": "Submitted", "feedback_admin_routing": "human"}):
        assert save(desktop, updated, **invalid).status_code == 400
    separate = other.get(URL).json
    assert {k: separate["preferences"][k] for k in prefs.TICKET_FILTERS} == prefs.TICKET_FILTERS
    assert save(other, separate, feedback_admin_sort="asc").status_code == 403
    assert save(other, separate, feedback_admin_ai_expanded=True).status_code == 403
    assert save(other, separate, feedback_admin_tab="admin").status_code == 403
    assert save(other, separate, feedback_mine_sort="asc").status_code == 200
    assert save(desktop, updated, feedback_admin_tab="mine").status_code == 200
    assert phone.get(URL).json["preferences"]["feedback_admin_tab"] == "mine"

    endpoint = "/feedback/assistant/settings?viewer_user_id="
    assert other.get(endpoint + "user-b").status_code == 403
    assert desktop.get(endpoint + "user-b").status_code == 403
    response = phone.get(endpoint + "user-a")
    assert response.json == {"viewer": "user-a", "settings": tickets.agent.settings({})}
    assert response.cache_control.private and response.cache_control.no_store


def test_maintenance_view_is_private_and_requires_current_admin_access(rules_app, monkeypatch):
    monkeypatch.setattr(accounts, "ADMIN_EMAIL", "user-a@example.com")
    monkeypatch.setattr(accounts, "SUPPORT_ADMIN_EMAILS", {"user-b@example.com"})
    desktop, phone = signed_in(rules_app), signed_in(rules_app)
    other = signed_in(rules_app, "user-b")
    initial = desktop.get(URL).json
    assert initial["preferences"]["maintenance_tool"] == "overview"
    for invalid in ({"maintenance_tool": "delete"}, {"maintenance_tool": None}, {"maintenance_tool": []},
                    {"maintenance_tool": "pdf", "maintenance_keys": ["file.pdf"]}, {"maintenance_approval": "test"}):
        assert save(desktop, initial, **invalid).status_code == 400
    assert save(desktop, initial, maintenance_tool="pdf", management_all_sort="name").status_code == 200
    synced = phone.get(URL).json
    assert synced["preferences"]["maintenance_tool"] == "pdf"
    assert save(phone, synced, maintenance_tool="log").status_code == 200
    latest = desktop.get(URL).json
    assert latest["preferences"]["maintenance_tool"] == "log"
    assert latest["preferences"]["management_all_sort"] == "name"
    separate = other.get(URL).json
    assert separate["preferences"]["maintenance_tool"] == "overview"
    assert save(other, separate, maintenance_tool="images").status_code == 200
    monkeypatch.setattr(accounts, "SUPPORT_ADMIN_EMAILS", set())
    assert save(other, other.get(URL).json, maintenance_tool="guests").status_code == 403
    assert save(desktop, latest, maintenance_tool="overview").status_code == 200
    assert "maintenance_tool" not in accounts.find_user_by_id("user-a")["interface_preferences"]


def test_reject_invalid_and_conflicting_preferences(rules_app):
    client = signed_in(rules_app)
    config = client.get(URL).json
    for changes in ({"bindings": {"search": "Mod+W"}}, {"bindings": {"home": "Mod+K"}},
                    {"bindings": {"home": "K"}}, {"bindings": {"unknown": ""}},
                    {"enabled": 1}, {"language": "es"}, {"numbers": []}, {"date": "invalid"},
                    {"feedback_mine_status": "Closed"}, {"feedback_mine_sort": "up"},
                    {"feedback_mine_scope": "any"}, {"feedback_mine_category": []},
                    {"feedback_mine_priority": "urgent"}, {"feedback_newest_first": 1},
                    {"feedback_mine_search": "private search"},
                    {"job_activity_active_only": "false"}, {"job_activity_items": "running"},
                    {"job_activity_date_from": "2026-02-29"}, {"job_activity_date_to": []},
                    {"job_activity_date_from": "2026-03-01", "job_activity_date_to": "2026-02-20"},
                    {"appearance": "auto"}, {"appearance": True}, {"appearance": None}, {"appearance": []},
                    {"hide_ai_inferred_recipe_badges": 1}, {"hide_ai_inferred_recipe_badges": "false"},
                    {"hide_ai_inferred_recipe_badges": None}, {"user_id": "user-b"}, {"time": True}):
        assert save(client, config, **changes).status_code == 400
    assert client.get(URL).json == config


def test_guest_preferences_and_admin_visibility(rules_app, monkeypatch):
    monkeypatch.setattr(accounts, "ADMIN_EMAIL", "user-a@example.com")
    monkeypatch.setattr(accounts, "SUPPORT_ADMIN_EMAILS", {"user-a@example.com"})
    client = rules_app.test_client()
    client.get("/guest/start")
    config = client.get(URL).json
    assert config["guest"]
    assert save(client, config, assistant_open=True).status_code == 403
    assert save(client, config, feedback_newest_first=False).status_code == 403
    assert save(client, config, management_all_sort="name").status_code == 403
    assert save(client, config, maintenance_tool="pdf").status_code == 403
    assert not config["import_local_badges"]
    assert not config["import_local_appearance"]
    assert save(client, config, time="24", hide_ai_inferred_recipe_badges=False,
                job_activity_items="failed").status_code == 200
    assert client.get(URL).json["preferences"]["job_activity_items"] == "failed"
    assert client.get(URL).json["preferences"]["time"] == "24"
    assert client.get(URL).json["preferences"]["hide_ai_inferred_recipe_badges"] is False
    other = rules_app.test_client()
    other.get("/guest/start")
    assert other.get(URL).json["preferences"]["time"] == "system"
    assert other.get(URL).json["preferences"]["job_activity_items"] == "all"
    assert other.get(URL).json["preferences"]["hide_ai_inferred_recipe_badges"] is True
    for browser, admin in [(client, False), (signed_in(rules_app, "user-b"), False), (signed_in(rules_app), True)]:
        html = browser.get("/").get_data(as_text=True)
        assert ('id="settingsScreenPreviewPanel"' in html) == admin
        assert ('id="screenSettingsCard"' in html) == admin
        assert 'id="settingsKeyboardShortcutsPanel"' in html
        assert 'id="settingsLanguagePanel"' in html
        assert "Open Display Settings" not in html


def test_interface_preferences_in_encrypted_profile(rules_app, tmp_path, monkeypatch):
    record = account_record()
    monkeypatch.setattr(accounts, "ADMIN_EMAIL", record["email"].lower())
    record["interface_preferences"] = {**prefs.DEFAULTS, "revision": 1, "date": "DD/MM/YYYY"}
    del record["interface_preferences"]["hide_ai_inferred_recipe_badges"]  # Pre-sync record
    del record["interface_preferences"]["appearance"]
    for key in prefs.JOB_FILTERS.keys() | prefs.TICKET_FILTERS.keys() | prefs.ADMIN_DEFAULTS.keys() | prefs.ASSISTANT_VIEW.keys():
        del record["interface_preferences"][key]
    source, _ = migrate_accounts(monkeypatch, tmp_path, [record])
    before = source.read_bytes()
    monkeypatch.setenv(runtime.ACCOUNT_BACKEND_ENV, "db_only")
    client = signed_in(rules_app, record["user_id"])
    config = client.get(URL).json
    assert config["preferences"]["date"] == "DD/MM/YYYY"
    assert {k: config["preferences"][k] for k in prefs.JOB_FILTERS} == prefs.JOB_FILTERS
    assert {k: config["preferences"][k] for k in prefs.TICKET_FILTERS} == prefs.TICKET_FILTERS
    assert {k: config["preferences"][k] for k in prefs.MANAGEMENT_FILTERS} == prefs.MANAGEMENT_FILTERS
    assert config["preferences"]["maintenance_tool"] == "overview"
    assert config["preferences"]["hide_ai_inferred_recipe_badges"] is True
    assert config["import_local_badges"]
    assert config["import_local_appearance"]
    assert save(client, config, bindings={"home": "Alt+H"}, hide_ai_inferred_recipe_badges=False,
                appearance="dark", job_activity_items="passed", feedback_mine_sort="asc",
                management_devices_size="50", maintenance_tool="guests", assistant_open=False,
                assistant_chat="").status_code == 200
    stored = accounts.load_users()["users"][0]
    assert stored["interface_preferences"]["assistant_open"] is False
    assert stored["interface_preferences"]["assistant_chat"] == ""
    assert stored["interface_preferences"]["bindings"]["home"] == "Alt+H"
    assert stored["interface_preferences"]["hide_ai_inferred_recipe_badges"] is False
    assert stored["interface_preferences"]["appearance"] == "dark"
    assert stored["interface_preferences"]["job_activity_items"] == "passed"
    assert stored["interface_preferences"]["feedback_mine_sort"] == "asc"
    assert stored["interface_preferences"]["management_devices_size"] == "50"
    assert stored["interface_preferences"]["maintenance_tool"] == "guests"
    assert stored["interface_preferences"]["date"] == "DD/MM/YYYY"
    assert stored["two_factor"] == record["two_factor"]
    assert source.read_bytes() == before


def run_preference_sync(rules_app, script):
    client = signed_in(rules_app)
    cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    scenario = Path(__file__).with_name("browser") / script
    report = run_browser(rules_app, f"require({json.dumps(str(scenario.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert report["errors"] == []


def test_browser_appearance_sync(rules_app):
    run_preference_sync(rules_app, "appearance_sync.cjs")


def test_browser_shortcut_sync(rules_app):
    run_preference_sync(rules_app, "shortcut_sync.cjs")


def test_browser_language_sync(rules_app):
    run_preference_sync(rules_app, "language_sync.cjs")


def test_browser_job_activity_sync(rules_app):
    run_preference_sync(rules_app, "job_activity_sync.cjs")


def test_browser_feedback_sync(rules_app, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setattr(tickets, "FEEDBACK_FILE", tmp_path / "feedback.json")
    monkeypatch.setattr(tickets, "queue_support_notification", lambda *args: None)
    monkeypatch.setattr(accounts, "ADMIN_EMAIL", "user-a@example.com")
    monkeypatch.setattr(accounts, "SUPPORT_ADMIN_EMAILS", {"user-a@example.com"})
    tickets.save_feedback_payload({"feedback": [{
        "feedback_id": "FB-1001", "user": {"user_id": "user-a", "display_name": "Tester"},
        "feedback_type": "Recipe Issue", "subject": "Recipe imports", "description": "I need help with imports.",
        "status": "In Progress", "priority": "Normal", "admin_notes": "Which import method are you using?",
        "created_at": "2026-02-01T10:00:00Z", "updated_at": "2026-02-02T10:00:00Z",
    }]})
    run_preference_sync(rules_app, "feedback_sync.cjs")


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
