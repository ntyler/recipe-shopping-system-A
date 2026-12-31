"""Personal import outcomes, using an isolated account and deterministic menu source."""
import json
from pathlib import Path
from threading import Thread

from flask import copy_current_request_context, session
import pytest

from PushShoppingList.routes import job_routes
from PushShoppingList.services import cookbook_service as books, feedback_service, job_service as jobs
from PushShoppingList.services import job_tasks, menu_store_service as menus, recipe_extract_service as extract
from test_import_workspace import imports, recipe_client, rules_app
from test_ingredient_image_lightbox import run_browser


VEL = "https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902"
BOOK = "vel-asian-cuisine"


@pytest.fixture
def vel_import(imports, rules_app, tmp_path, monkeypatch):
    monkeypatch.setattr(feedback_service, "FEEDBACK_FILE", tmp_path / "feedback.json")
    monkeypatch.setenv("OPENAI_MENU_CLEANUP_ENABLED", "0")
    monkeypatch.setenv("IMPORT_MENU_URL_AUTO_ENRICH", "0")
    monkeypatch.setenv("IMPORT_MENU_URL_CREATE_SOURCE_PDF", "0")
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        menus.save_menu_store({"restaurants": [dict(id="vel", restaurant_name="Vel Asian Cuisine",
            restaurant_website_url="https://www.velasiancuisine.com/", city="Indianapolis", state="IN")]})
        books.create_cookbook("Vel-Asian-Cuisine", restaurant_id="vel")

    def source(url, **kwargs):
        if "fail" in url:
            return {"ok": False, "error": "Menu unavailable"}
        return dict(ok=True, sections=[dict(section_name="Soups", items=[
            dict(item_name="Miso Soup", menu_item_id="MIT123", price="$4.00", menu_id="MEN123"),
            dict(item_name="Seafood Pho", menu_item_id="MIT456", price="$12.00", menu_id="MEN123")])])

    def enqueue(job_id, **kwargs):
        job = jobs.start_job(job_id)
        job_tasks.run_menu_import_job(job_id, job["input_payload"])
        return {"ok": True, "mode": "inline"}

    monkeypatch.setattr(extract, "extract_menu_sections_from_url", source)
    monkeypatch.setattr(job_routes, "enqueue_job", enqueue)
    return imports


def submit(client, urls, origin="cookbook"):
    response = client.post("/api/jobs/menu-import", json=dict(urls=urls, cookbook_id=BOOK,
        cookbook_name="Vel-Asian-Cuisine", import_origin=origin), headers={"X-Requested-With": "fetch"})
    assert response.status_code == 202, response.get_data(as_text=True)[:300]
    return response.json["job"]


def test_import_outcomes_and_personal_inbox(vel_import, rules_app):
    client = vel_import
    job = submit(client, [VEL])
    summary = job["import_summary"]
    assert summary["outcome"] == "success" and summary["saved"] == 2, job["error_message"]
    assert summary["origin"] == "cookbook" and summary["cookbook_id"] == BOOK
    assert "2 linked" in summary["description"]
    inbox = client.get("/api/notifications?limit=10&topic=imports").json
    notice, = inbox["items"]
    assert notice["job"] == job["id"] and notice["unread"] and notice["cookbook_id"] == BOOK
    assert notice["subject"] == summary["description"]
    assert client.post("/api/notifications", json={"ids": [notice["id"]]},
                       headers={"X-CSRF-Token": inbox["csrf"]}).status_code == 200
    assert not client.get("/api/notifications?limit=10&topic=imports").json["items"][0]["unread"]
    other = rules_app.test_client()
    with other.session_transaction() as account:
        account["user_id"] = "user-b"
    assert not other.get("/api/notifications?limit=10&topic=imports").json["items"]
    duplicate = submit(client, [VEL])["import_summary"]
    assert duplicate["outcome"] == "duplicates" and duplicate["saved"] == 0 and duplicate["duplicates"] == 2
    failed = submit(client, ["https://example.com/fail"])
    assert failed["import_summary"]["outcome"] == "failed" and "Menu unavailable" in failed["error_message"]


def test_partial_import_retries_only_failed_source(vel_import):
    bad = "https://example.com/fail"
    job = submit(vel_import, [bad, VEL], origin="menus")
    assert job["import_summary"]["outcome"] == "partial"
    assert job["import_summary"]["saved"] == 2
    response = vel_import.post("/api/jobs/" + job["id"] + "/retry", headers={"X-Requested-With": "fetch"})
    assert response.status_code == 202, response.get_data(as_text=True)[:300]
    retry = jobs.get_job(response.json["job_id"])
    assert retry["input_payload"]["urls"] == [bad] and retry["total_items"] == 1
    assert retry["input_payload"]["import_origin"] == "menus"
    retry = jobs.create_job("menu-import", user_id="user-a", input_payload=retry["input_payload"])
    jobs.start_job(retry["id"])
    jobs.update_job_progress(retry["id"], completed_items=1)
    jobs.cancel_job(retry["id"])
    cancelled = jobs.job_for_client(jobs.cancel_job(retry["id"]))["import_summary"]
    assert cancelled["outcome"] == "cancelled" and cancelled["saved"] == 1


@pytest.mark.parametrize("scenario", ["foreground", "hidden", "reload", "menus", "import"])
def test_vel_import_in_browser(vel_import, rules_app, scenario, monkeypatch):
    # As in the local worker, the POST returns before the import is complete.
    worker_threads = []
    run = job_routes.enqueue_job

    def enqueue(job_id, **kwargs):
        @copy_current_request_context
        def process():
            run(job_id)

        worker = Thread(target=process)
        worker_threads.append(worker)
        worker.start()
        return {"ok": True, "mode": "background"}

    monkeypatch.setattr(job_routes, "enqueue_job", enqueue)
    cookie = vel_import.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "import_completion.cjs"
    try:
        result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
            "cookie": {"name": cookie.key, "value": cookie.value}, "scenario": scenario, "url": VEL,
        })
    finally:
        for worker in worker_threads:
            worker.join(timeout=30)
    assert result["errors"] == []
