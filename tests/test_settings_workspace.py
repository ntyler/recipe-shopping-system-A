"""Navigation between Settings categories reuses the account forms in the app shell."""
import json
from pathlib import Path

from test_ingredient_image_lightbox import run_browser
from test_rules_editor import rules_app


def test_settings_navigation(rules_app):
    client = rules_app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = "user-a"
    cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    scenario = Path(__file__).with_name("browser") / "settings_workspace.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(scenario.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []
