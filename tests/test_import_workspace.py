"""Check personal import history and the mobile import workspace without contacting AI providers."""
import json
from pathlib import Path

import pytest
from flask import session

from PushShoppingList.services import job_service as jobs
from PushShoppingList.services import menu_store_service as menus
from PushShoppingList.services import recipe_edit_service as recipes
from PushShoppingList.services import user_account_service as accounts
from test_ingredient_image_lightbox import run_browser
from test_mobile_recipes import recipe_client, rules_app
from test_store_permissions import create_user


@pytest.fixture
def imports(monkeypatch, tmp_path, recipe_client, rules_app):
    monkeypatch.setattr(jobs, "JOBS_DB_PATH", tmp_path / "jobs.sqlite3")
    accounts.save_users({"users": [
        {**create_user("user-a", "user-a@example.com"), "admin_access_enabled": True},
        create_user("user-b", "user-b@example.com"),
    ]})

    def add(kind, data, user="user-a"):
        return jobs.create_job(kind, input_payload=data, user_id=user, total_items=1)["id"]

    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        for i, metadata in enumerate([{"ai_inferred": True}, {}, {"source_type": "menu_item_inferred"}]):
            url = "https://example.com/dish" + str(i)
            if metadata:
                recipes.save_recipe_output(url, {**recipes.load_recipe_output(url), **metadata})
            jobs.complete_job(add("recipe-import", {"urls": [url]}), {"successful_urls": [url]})
    jobs.fail_job(add("doc-photo-import", {"filename": "menu.pdf"}), "The PDF could not be read.")
    jobs.complete_job(add("recipe-import", {"urls": ["https://example.com/deleted"]}),
                      {"successful_urls": ["https://example.com/deleted"]})
    jobs.complete_job(add("doc-photo-import", {"filename": "soup.jpg", "source_path": "hidden/file"}),
                      {"source_url": "https://example.com/dish0"})
    for _ in range(6):
        jobs.complete_job(add("create-recipe-pdf", {}))
    jobs.complete_job(add("doc-photo-import", {"filename": "secret.pdf"}, "user-b"))
    return recipe_client


def test_personal_import_history(imports, rules_app):
    response = imports.get("/api/imports/recent?scope=all")
    rows = response.get_json()["imports"]
    assert response.cache_control.no_store
    assert len(rows) == 5
    assert rows[0]["recipe_url"] == "https://example.com/dish0"
    assert {row["recipe_url"]: row["ai_inferred"] for row in rows if row.get("recipe_url")} == {
        "https://example.com/dish0": True,
        "https://example.com/dish1": False,
        "https://example.com/dish2": True,
    }
    assert not any(row.get("ai_inferred") for row in rows if not row.get("recipe_url"))
    assert rows[1]["status"] == "completed_recipe_deleted" and not rows[1].get("recipe_url")
    assert rows[2]["status"] == "failed" and not rows[2]["can_retry"]
    assert b"secret.pdf" not in response.data and b"hidden/file" not in response.data
    assert b"input_payload" not in response.data
    guest = rules_app.test_client()
    guest.get("/guest/start")
    assert guest.get("/api/imports/recent").get_json()["imports"] == []
    assert b'id="menuUrlsTextarea"' not in guest.get("/").data
    other = rules_app.test_client()
    with other.session_transaction() as session:
        session["user_id"] = "user-b"
    assert [row["title"] for row in other.get("/api/imports/recent").get_json()["imports"]] == ["secret.pdf"]
    assert b'id="menuUrlsTextarea"' not in other.get("/").data


def test_menu_and_scan_history(imports):
    def upload(mode, result):
        job = jobs.create_job("doc-photo-import", user_id="user-a",
                              input_payload={"import_mode": mode, "filename": "scan.jpg"})
        jobs.complete_job(job["id"], result)

    upload("menu_extract", {"created_count": 12, "menu_extract": True})
    upload("recipe", {"read_text_only": True, "source_url": "uploaded://scan.jpg"})
    retry = jobs.create_job("menu-generate-recipes", user_id="user-a")
    jobs.fail_job(retry["id"], "Could not finish")
    rows = imports.get("/api/imports/recent").get_json()["imports"]
    assert rows[0]["can_retry"]
    assert rows[1]["status"] == "needs_review" and not rows[1].get("recipe_url")
    assert rows[2]["count_text"] == "12 menu items extracted"


def test_import_workspace_in_browser(imports, rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        menus.save_menu_store({"restaurants": [
            {"id": "pisco", "restaurant_name": "Pisco Mar", "restaurant_website_url": "https://www.example.com"},
        ]})
    cookie = imports.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "import_workspace.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []
