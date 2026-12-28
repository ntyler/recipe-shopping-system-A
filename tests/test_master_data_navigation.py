"""Settings, full search and the shared library switcher use the same access rules."""
import json
import os
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

from PushShoppingList.services import user_account_service as accounts
from test_ingredient_image_lightbox import run_browser
from test_master_data_canonical_urls import seed_workspace_records
from test_rules_editor import rules_app
from test_store_permissions import sign_in


@pytest.mark.parametrize("role", ["admin", "user", "guest"])
def test_master_navigation_discovery(rules_app, monkeypatch, role):
    monkeypatch.setattr(accounts, "ADMIN_EMAIL", "user-a@example.com")
    client = rules_app.test_client()
    if role == "guest":
        client.get("/guest/start")
    else:
        sign_in(client, "user-a" if role == "admin" else "user-b")
    home = BeautifulSoup(client.get("/").data, "html.parser")
    link = home.select_one(".settings-category-list a[data-master-entry]")
    assert link["href"] == "/admin/master-data/ingredients"
    assert not home.select("[data-app-sidebar] [data-master-entry]")
    assert bool(home.select_one("#masterDataShortcuts")["data-owner"]) == (role != "guest")
    assert ("Health Conditions" in home.select_one("#masterDataHelp").text) == (role == "admin")
    shortcuts = json.loads(home.select_one("#masterDataShortcuts").string)
    assert (shortcuts[-1]["key"] == "health_conditions") == (role == "admin")
    assert len(shortcuts) == {"admin": 10, "user": 9, "guest": 8}[role]
    for query, expected in [
        ("restaurant sources", "restaurant-sources"), ("measurement units", "units"), ("ingredient management", "ingredients"),
        ("core tables", "ingredients"), ("reference data", "ingredients"),
        ("health conditions", "health-conditions" if role == "admin" else None),
        ("dietary profiles", "dietary-profiles" if role != "guest" else None),
    ]:
        results = client.get("/search", query_string={"q": query}, follow_redirects=True)
        soup = BeautifulSoup(results.data, "html.parser")
        hrefs = [a["href"] for a in soup.select('.global-search-result-row[href^="/admin/master-data/"]')]
        assert hrefs == ([f"/admin/master-data/{expected}"] if expected else [])
    assert client.get("/admin/master-data/health-conditions").status_code == (200 if role == "admin" else 403)
    assert client.get("/admin/master-data/dietary-profiles").status_code == (403 if role == "guest" else 200)


def test_master_navigation_browser(rules_app, monkeypatch):
    monkeypatch.setattr(accounts, "ADMIN_EMAIL", "user-a@example.com")
    seed_workspace_records()
    client = rules_app.test_client()
    sign_in(client, "user-b")
    cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "master_navigation.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "screens": os.getenv("RULES_QA"),
        "userB": {"name": cookie.key, "value": cookie.value, "domain": "127.0.0.1", "path": "/"},
    })
    assert result["errors"] == []
