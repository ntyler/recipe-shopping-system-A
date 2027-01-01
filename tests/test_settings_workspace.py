"""Navigation between Settings categories reuses the account forms in the app shell."""
import json
import os
from pathlib import Path

import pytest

from PushShoppingList.services import feedback_service as feedback
from PushShoppingList.services import user_account_service as accounts
from test_ingredient_image_lightbox import run_browser
from test_rules_editor import rules_app


def test_settings_navigation(rules_app, tmp_path, monkeypatch):
    monkeypatch.setattr(feedback, "FEEDBACK_FILE", tmp_path / "feedback.json")
    client = rules_app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = "user-a"
    cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    scenario = Path(__file__).with_name("browser") / "settings_workspace.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(scenario.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []


def test_notification_and_feedback_settings(rules_app, tmp_path, monkeypatch, firebase_web_config_stub):
    """Keep storage and delivery isolated while exercising the signed-in Settings shell."""
    monkeypatch.setenv("OPENAI_API_KEY", "")  # The rules fixture only stubs food suggestions.
    monkeypatch.setattr(feedback, "FEEDBACK_FILE", tmp_path / "feedback.json")
    monkeypatch.setattr(feedback, "FEEDBACK_UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(accounts, "ADMIN_EMAIL", "user-a@example.com")
    monkeypatch.setattr(accounts, "SUPPORT_ADMIN_EMAILS", {"user-a@example.com"})
    monkeypatch.setattr(feedback, "queue_support_notification", lambda *args: None)
    monkeypatch.setattr(accounts, "WEB_PUSH_PUBLIC_KEY", "AQID")
    monkeypatch.setattr(accounts, "generate_ntfy_topic", lambda: "settings-test-only")
    accounts.update_notification_settings("user-a", enabled=True)
    cookies = {}
    for user in ("user-a", "user-b"):
        client = rules_app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = user
        cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
        cookies[user] = {"name": cookie.key, "value": cookie.value}
        if user == "user-a":
            client.post("/feedback/submit", data={
                "feedback_type": "Feature Request", "subject": "Filter recipes by cooking time",
                "description": "A 30-minute filter would help when planning weekday meals.",
            })

    # The second user cannot change a ticket in the admin queue.
    original = feedback.FEEDBACK_FILE.read_bytes()
    client.post("/feedback/FB-1001/admin", data={"status": "Resolved"})
    assert feedback.FEEDBACK_FILE.read_bytes() == original
    guest = rules_app.test_client()
    guest.get("/guest/start")
    response = guest.get("/")
    assert response.status_code == 200
    guest_page = response.get_data(as_text=True)
    assert 'id="notificationBell"' not in guest_page
    assert guest.get("/api/notifications").status_code == 401
    assert 'id="feedbackForm"' not in guest_page
    assert 'id="adminFeedbackTitle"' not in guest_page
    assert 'id="accountPushNotificationsPanel"' not in guest_page

    scenario = Path(__file__).with_name("browser") / "settings_contact.cjs"
    screens = os.getenv("SETTINGS_CONTACT_QA")
    report = run_browser(rules_app, f"require({json.dumps(str(scenario.resolve()))})", {
        "cookies": cookies, "screens": screens,
    }, timeout=360 if screens else 180)
    assert report["errors"] == []
    assert report["flashes"] == 0
    tickets = feedback.load_feedback_payload()["feedback"]
    assert len(tickets) == 2
    submitted = next(item for item in tickets if item["user"]["user_id"] == "user-b")
    assert submitted["subject"] == "Shopping list quantities"
    assert len(submitted["attachments"]) == 2


@pytest.mark.parametrize("same_account", [False, True], ids=["separate", "dual-role"])
def test_notification_bell_and_center(rules_app, tmp_path, monkeypatch, same_account):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setattr(feedback, "FEEDBACK_FILE", tmp_path / "feedback.json")
    monkeypatch.setattr(feedback, "FEEDBACK_UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(accounts, "ADMIN_EMAIL", "user-a@example.com")
    monkeypatch.setattr(accounts, "SUPPORT_ADMIN_EMAILS", {"user-a@example.com"})
    monkeypatch.setattr(feedback, "queue_support_notification", lambda *args: None)
    cookies = {}
    for user in ("user-a", "user-b"):
        client = rules_app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = user
        cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
        cookies[user] = {"name": cookie.key, "value": cookie.value}
    if not same_account:
        for subject in ["Shopping list quantities", "Filter recipes by cooking time"]:
            assert feedback.create_feedback(accounts.find_user_by_id("user-b"), {
                "feedback_type": "Feature Request", "subject": subject,
                "description": "It would help when planning weekday meals.",
            }, {})["ok"]
    scenario = Path(__file__).with_name("browser") / "notification_inbox.cjs"
    report = run_browser(rules_app, f"require({json.dumps(str(scenario.resolve()))})", {
        "cookies": cookies, "sameAccount": same_account, "screens": os.getenv("SETTINGS_CONTACT_QA"),
    })
    assert report["errors"] == []
    assert all(n["read_at"] for item in feedback.load_feedback_payload()["feedback"]
               for n in item["notifications"])
