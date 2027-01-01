"""A signed-in account owns alert choices. Browser permission stays on each device."""
import json
from pathlib import Path

from PushShoppingList.services import email_service as mail, user_account_service as accounts
from test_ingredient_image_lightbox import run_browser
from test_rules_editor import rules_app


def signed_in(app, user="user-a"):
    client = app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = user
    return client


def test_notification_changes_are_partial_and_account_scoped(rules_app):
    desktop, phone = signed_in(rules_app), signed_in(rules_app)
    url = "/account/notifications?viewer_user_id=user-a"
    accounts.update_notification_settings(
        "user-a", enabled=True, browser_subscription={"endpoint": "https://push.invalid/private"}
    )
    code = desktop.get(url + "&phone_code=1")
    assert code.status_code == 200 and code.mimetype == "image/png"
    assert code.cache_control.private and code.cache_control.no_store
    assert code.data.startswith(b"\x89PNG")
    assert signed_in(rules_app, "user-b").get(url + "&phone_code=1").status_code == 403
    first = phone.get(url)
    assert first.status_code == 200
    assert first.cache_control.private and first.cache_control.no_store
    assert "email" not in first.json["user"]
    assert b"push.invalid" not in first.data
    assert desktop.post(url, json={"preferences": {"recipe_import_complete": False}}).status_code == 200
    assert phone.post(url, json={"preferences": {"shopping_list_updated": False}}).status_code == 200
    assert desktop.post(url, json={"enabled": False}).status_code == 200
    for bad in [{"enabled": "false"}, {"preferences": {"security_alerts": 1}},
                {"preferences": {"unknown": True}}, {"preferences": []}]:
        assert phone.post(url, json=bad).status_code == 400
    assert desktop.get(url + "&phone_code=1").status_code == 409
    current = phone.get(url).json["user"]
    assert current["notifications_enabled"] is False
    assert current["notification_preferences"] == {
        **accounts.DEFAULT_NOTIFICATION_PREFERENCES, "recipe_import_complete": False, "shopping_list_updated": False,
    }
    assert current["browser_push_connected"] is True
    other = signed_in(rules_app, "user-b")
    assert other.get(url).status_code == 403
    assert other.post(url, json={"enabled": True}).status_code == 403
    assert other.get("/account/notifications?viewer_user_id=user-b").json["user"][
        "notification_preferences"
    ] == accounts.DEFAULT_NOTIFICATION_PREFERENCES
    guest = rules_app.test_client()
    guest.get("/guest/start")
    assert guest.get(url, headers={"Accept": "application/json"}).status_code in (401, 403)


def test_keep_reminder_time_is_validated_and_account_scoped(rules_app):
    first, second = signed_in(rules_app), signed_in(rules_app)
    url = "/account/notifications?viewer_user_id=user-a"
    key = "pantry_keep_reminder_hours"
    assert first.get(url).json["user"][key] == 24
    for hours in (1, 6, 12, 24, 48, 72, 168, 336):
        assert first.post(url, json={key: hours}).json["user"][key] == hours
    for invalid in (None, False, True, 0, -1, 25, 720, "6", 1.0, [], {}):
        assert first.post(url, json={key: invalid}).status_code == 400
    saved = second.post(url, json={"preferences": {"pantry_keep_history": True}}).json["user"]
    assert saved[key] == 336 and second.get(url).json["user"][key] == 336
    other = signed_in(rules_app, "user-b")
    assert other.post(url, json={key: 1}).status_code == 403
    assert other.get("/account/notifications?viewer_user_id=user-b").json["user"][key] == 24


def test_global_pause_keeps_individual_choices_and_schedules(rules_app):
    first, second = signed_in(rules_app), signed_in(rules_app)
    url = "/account/notifications?viewer_user_id=user-a"
    settings = first.post(url, json={
        "enabled": True, "preferences": {"pantry_keep_history": True, "weekly_spending": True},
        "weekly_spending_schedule": {"weekday": 6, "hour": 17, "timezone": "America/New_York"},
    }).json["user"]
    schedule = settings["weekly_spending_schedule"]
    assert schedule and first.post(url, json={"preferences": {"all_notifications": False}}).status_code == 200
    assert second.get("/api/notifications").json["notifications_paused"]
    assert not signed_in(rules_app, "user-b").get("/api/notifications").json["notifications_paused"]
    paused = second.get(url).json["user"]
    assert paused["notification_preferences"]["pantry_keep_history"] and paused["notifications_enabled"]
    assert not accounts.notification_preference_enabled(paused, "weekly_spending")
    resumed = second.post(url, json={"preferences": {"all_notifications": True}}).json["user"]
    assert resumed["weekly_spending_schedule"] == schedule
    assert accounts.notification_preference_enabled(resumed, "weekly_spending")
    assert accounts.notification_preference_enabled(resumed, "pantry_keep_history")


def test_notification_sync_between_browsers(rules_app, monkeypatch, firebase_web_config_stub):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setattr(accounts, "WEB_PUSH_PUBLIC_KEY", "AQID")
    monkeypatch.setattr(accounts, "generate_ntfy_topic", lambda: "shopping-user-sample-only-notifications-qa")
    # Render the real sample email but never connect to a mail server in browser tests.
    emails = []
    monkeypatch.setattr(mail, "smtp_config", lambda: dict(
        host="smtp.invalid", username="", from_email="alerts@example.test", from_name="AI Pantry"))
    monkeypatch.setattr(mail, "_send_smtp", lambda config, message: emails.append(message))

    # Exercise the real custom-test route and history without contacting ntfy.
    attempts = []
    phone_samples = []

    def publish(*args):
        if args[3] == "warning":
            phone_samples.append(args)
            return
        attempts.append(args)
        if len(attempts) == 3:
            raise RuntimeError("Simulated rejection")

    monkeypatch.setattr(accounts, "_publish_push", publish)
    accounts.update_notification_settings("user-a", enabled=True)
    cookie = signed_in(rules_app).get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    scenario = Path(__file__).with_name("browser") / "notification_settings_sync.cjs"
    report = run_browser(rules_app, f"require({json.dumps(str(scenario.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert report["errors"] == []
    assert len(attempts) == 4 and attempts[2] == attempts[3]
    (topic, title, message, tags), = phone_samples
    assert topic == "shopping-user-sample-only-notifications-qa"
    assert report["pushSample"] == {"title": title, "message": message}
    email, followup = emails
    assert report["sample"] == {"subject": str(email["Subject"]), "body": email.get_content()}
    assert report["followupSample"] == {"subject": str(followup["Subject"]), "body": followup.get_content()}
