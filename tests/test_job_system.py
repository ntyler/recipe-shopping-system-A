import json
import threading
from contextlib import nullcontext
from datetime import timedelta
from pathlib import Path

import pytest

from PushShoppingList.app import create_app
from PushShoppingList.routes import job_routes
from PushShoppingList.routes import recipe_routes
from PushShoppingList.services import cookbook_service
from PushShoppingList.services import cookbook_item_inference_service
from PushShoppingList.services import guest_session_service
from PushShoppingList.services import job_queue_service
from PushShoppingList.services import job_service
from PushShoppingList.services import job_tasks
from PushShoppingList.services import openai_model_service
from PushShoppingList.services import recipe_edit_service
from PushShoppingList.services import recipe_ingredient_service
from PushShoppingList.services import recipe_extract_service
from PushShoppingList.services import recipe_url_service
from PushShoppingList.services import storage_service
from PushShoppingList.services import user_account_service


ROOT = Path(__file__).resolve().parents[1]


def configure_job_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(job_service, "JOBS_DB_PATH", tmp_path / "jobs.sqlite3")
    monkeypatch.setattr(storage_service, "USER_DATA_DIR", tmp_path / "users")
    monkeypatch.setattr(storage_service, "GUEST_DATA_DIR", tmp_path / "guests")
    monkeypatch.setattr(user_account_service, "USERS_FILE", tmp_path / "users.json")
    user_account_service.save_users({
        "users": [
            {
                "user_id": user_id,
                "username": user_id,
                "email": f"{user_id}@example.com",
                "account_status": "active",
                "admin_access_enabled": user_id == "viewing-admin",
            }
            for user_id in ("owner", "other", "viewing-admin", "result-owner")
        ],
    })
    monkeypatch.setattr(guest_session_service, "GUEST_DATA_DIR", tmp_path / "guests")
    output_folder = tmp_path / "extractor" / "output"
    output_folder.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(recipe_extract_service, "OUTPUT_FOLDER", output_folder)
    monkeypatch.setattr(recipe_edit_service, "OUTPUT_FOLDER", output_folder)
    monkeypatch.setattr(recipe_ingredient_service, "OUTPUT_FOLDER", output_folder)
    monkeypatch.setattr(recipe_ingredient_service, "RECIPE_INGREDIENTS_FILE", tmp_path / "extractor" / "recipe_ingredients.json")
    monkeypatch.setattr(recipe_url_service, "RECIPE_INGREDIENTS_FILE", tmp_path / "extractor" / "recipe_urls.json")


def successful_menu_serving_basis(recipe_url, result):
    recipe_json = dict(result or {})
    recipe_json["nutrition"] = [
        {"key": "serving_basis", "value": "per serving"},
        {"key": "calories", "value": "100 kcal"},
    ]
    recipe_json["nutrition_inference"] = {"status": "generated"}
    return {
        "ok": True,
        "recipe_url": recipe_url,
        "recipe_json": recipe_json,
        "nutrition": recipe_json["nutrition"],
    }


def test_job_routes_create_and_scope_jobs_to_owner(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    monkeypatch.setattr(
        job_routes,
        "enqueue_job",
        lambda job_id, **kwargs: {"ok": True, "mode": "test", "job_id": job_id, **kwargs},
    )
    app = create_app()
    app.config.update(TESTING=True)

    with app.test_client() as client:
        with client.session_transaction() as session:
            session["user_id"] = "owner"

        response = client.post(
            "/api/jobs/recipe-import",
            json={"urls": ["https://example.com/recipe"]},
            headers={"X-Requested-With": "fetch"},
        )
        data = response.get_json()

        assert response.status_code == 202
        assert data["job_id"]
        assert data["job"]["job_type"] == "recipe-import"
        assert data["job"]["status"] == "queued"
        assert data["job"]["queue_name"] == "ai-pantry-recipe"
        assert data["job"]["model_env_var"] == "OPENAI_RECIPE_MODEL"
        assert data["job"]["source_items"][0]["label"] == "https://example.com/recipe"

        status = client.get(
            f"/api/jobs/{data['job_id']}",
            headers={"X-Requested-With": "fetch"},
        )
        assert status.status_code == 200
        assert status.get_json()["job"]["user_id"] == "owner"

        with client.session_transaction() as session:
            session["user_id"] = "other"

        hidden = client.get(
            f"/api/jobs/{data['job_id']}",
            headers={"X-Requested-With": "fetch"},
        )
        assert hidden.status_code == 404


def test_recent_job_route_marks_missing_recipe_result_for_its_owner(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    deleted_url = "https://example.com/corn-spoon-bread"
    available_url = "https://example.com/still-available"
    job = job_service.create_job(
        "recipe-import",
        input_payload={"urls": [deleted_url, available_url]},
        user_id="owner",
        total_items=2,
    )
    job_service.complete_job(
        job["id"],
        result_payload={
            "recipe_urls": [deleted_url, available_url],
            "links": [
                {
                    "label": "Corn Spoon Bread",
                    "url": f"/recipe/edit?url={deleted_url}",
                    "recipe_url": deleted_url,
                },
                {
                    "label": "Still available",
                    "url": f"/recipe/edit?url={available_url}",
                    "recipe_url": available_url,
                },
            ],
        },
    )
    urls_file = storage_service.user_data_root("owner") / "urls.txt"
    urls_file.write_text(f"{available_url}\n", encoding="utf-8")

    app = create_app()
    app.config.update(TESTING=True)
    with app.test_client() as client:
        with client.session_transaction() as session:
            session["user_id"] = "owner"
        response = client.get(
            "/api/jobs/recent",
            headers={"X-Requested-With": "fetch"},
        )

    assert response.status_code == 200
    returned_job = response.get_json()["jobs"][0]
    assert returned_job["status"] == "completed"
    assert returned_job["result_payload"]["deleted_recipe_urls"] == [deleted_url]
    assert returned_job["result_payload"]["links"][0]["recipe_deleted"] is True
    assert returned_job["result_payload"]["links"][1]["recipe_deleted"] is False


def test_job_queue_debug_route_returns_readiness(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    monkeypatch.setattr(
        job_routes,
        "redis_queue_readiness",
        lambda check_connection=True: {
            "mode": "redis/rq",
            "redis_package_installed": True,
            "rq_package_installed": True,
            "redis_url_configured": True,
            "redis_connection_succeeded": True,
            "menu_queue": "ai-pantry-menu",
        },
    )
    app = create_app()
    app.config.update(TESTING=True)

    with app.test_client() as client:
        with client.session_transaction() as session:
            session["user_id"] = "viewing-admin"

        response = client.get(
            "/api/debug/job-queue",
            headers={"X-Requested-With": "fetch"},
        )
        data = response.get_json()

    assert response.status_code == 200
    assert data["ok"] is True
    assert data["job_queue"]["mode"] == "redis/rq"
    assert data["job_queue"]["menu_queue"] == "ai-pantry-menu"


def test_clear_recent_jobs_removes_finished_and_stopping_owner_jobs_only(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    app = create_app()
    app.config.update(TESTING=True)

    completed = job_service.create_job(
        "recipe-import",
        input_payload={"urls": ["https://example.com/completed"]},
        user_id="owner",
        total_items=1,
    )
    failed = job_service.create_job(
        "menu-import",
        input_payload={"urls": ["https://example.com/failed"]},
        user_id="owner",
        total_items=1,
    )
    running = job_service.create_job(
        "menu-generate-recipes",
        input_payload={"recipe_urls": ["https://example.com/running"]},
        user_id="owner",
        total_items=1,
    )
    stopping = job_service.create_job(
        "menu-generate-recipes",
        input_payload={"recipe_urls": ["https://example.com/stopping"]},
        user_id="owner",
        total_items=1,
    )
    other = job_service.create_job(
        "recipe-import",
        input_payload={"urls": ["https://example.com/other"]},
        user_id="other",
        total_items=1,
    )

    job_service.complete_job(completed["id"])
    job_service.fail_job(failed["id"], "Nope")
    job_service.update_job(running["id"], status="running", started_at=job_service.now_iso())
    job_service.update_job(stopping["id"], status="running", started_at=job_service.now_iso())
    job_service.cancel_job(stopping["id"])
    job_service.complete_job(other["id"])

    with app.test_client() as client:
        with client.session_transaction() as session:
            session["user_id"] = "owner"

        response = client.delete(
            "/api/jobs/recent",
            headers={"X-Requested-With": "fetch"},
        )

    data = response.get_json()

    assert response.status_code == 200
    assert data["ok"] is True
    assert data["deleted_count"] == 3
    assert [job["id"] for job in data["jobs"]] == [running["id"]]
    assert job_service.get_job(completed["id"]) is None
    assert job_service.get_job(failed["id"]) is None
    assert job_service.get_job(stopping["id"]) is None
    assert job_service.get_job(running["id"]) is not None
    assert job_service.get_job(other["id"]) is not None


def test_missing_job_row_counts_as_cancelled_for_worker_checks(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    job = job_service.create_job(
        "menu-generate-recipes",
        input_payload={"recipe_urls": ["https://example.com/stopping"]},
        user_id="owner",
        total_items=1,
    )
    job_service.update_job(job["id"], status="running", started_at=job_service.now_iso())
    job_service.cancel_job(job["id"])

    assert job_service.clear_recent_jobs(user_id="owner") == 1
    assert job_service.get_job(job["id"]) is None
    assert job_service.job_cancelled(job["id"]) is True


def test_job_for_client_shows_safe_sources_and_model_metadata(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    upload_path = tmp_path / "secret" / "staged-menu.pdf"
    upload_path.parent.mkdir(parents=True)
    upload_path.write_text("demo")

    job = job_service.create_job(
        "doc-photo-import",
        input_payload={
            "source_path": str(upload_path),
            "filename": "menu.pdf",
            "model_used": "gpt-5.5",
            "model_source": "env:OPENAI_MENU_MODEL",
            "model_env_var": "OPENAI_MENU_MODEL",
        },
        user_id="owner",
        total_items=1,
        queue_name="ai-pantry-menu",
    )
    job = job_service.update_job(
        job["id"],
        worker_id="DESKTOP-IN7S09S:73720",
        rq_job_id="rq-123",
    )

    payload = job_service.job_for_client(job)

    assert payload["model_used"] == "gpt-5.5"
    assert payload["model_source"] == "env:OPENAI_MENU_MODEL"
    assert payload["model_env_var"] == "OPENAI_MENU_MODEL"
    assert payload["model_env_var_used"] == "OPENAI_MENU_MODEL"
    assert payload["queue_name"] == "ai-pantry-menu"
    assert payload["worker_id"] == "DESKTOP-IN7S09S:73720"
    assert payload["rq_job_id"] == "rq-123"
    assert payload["source_items"] == [
        {
            "type": "file",
            "label": "menu.pdf",
            "detail": "",
        }
    ]
    assert "input_payload" not in payload
    assert str(upload_path) not in str(payload)


def test_job_for_client_marks_deleted_recipe_results_without_rewriting_completed_job():
    deleted_url = "https://example.com/corn-spoon-bread/"
    available_url = "https://example.com/still-available"
    job = {
        "id": "completed-import",
        "job_type": "recipe-import",
        "status": "completed",
        "current_step": "Completed",
        "progress_percent": 100,
        "completed_items": 2,
        "result_payload": {
            "recipe_urls": [deleted_url, available_url],
            "links": [
                {
                    "label": "Corn Spoon Bread",
                    "url": "/recipe/edit?url=https%3A%2F%2Fexample.com%2Fcorn-spoon-bread%2F",
                    "recipe_url": deleted_url,
                },
                {
                    "label": "Still available",
                    "url": "/recipe/edit?url=https%3A%2F%2Fexample.com%2Fstill-available",
                    "recipe_url": available_url,
                },
            ],
        },
    }

    payload = job_service.job_for_client(
        job,
        existing_recipe_urls=[f"{available_url}/"],
    )

    assert payload["status"] == "completed"
    assert payload["current_step"] == "Completed"
    assert payload["result_payload"]["recipe_result_count"] == 2
    assert payload["result_payload"]["available_recipe_result_count"] == 1
    assert payload["result_payload"]["deleted_recipe_count"] == 1
    assert payload["result_payload"]["deleted_recipe_urls"] == [deleted_url]
    assert payload["result_payload"]["links"][0]["recipe_deleted"] is True
    assert payload["result_payload"]["links"][1]["recipe_deleted"] is False
    assert "deleted_recipe_urls" not in job["result_payload"]


def test_pdf_cleanup_marks_completed_job_result_without_reordering_history(
    monkeypatch,
    tmp_path,
):
    configure_job_paths(monkeypatch, tmp_path)
    recipe_url = "https://example.com/corn-spoon-bread"
    job = job_service.create_job(
        "create-recipe-pdf",
        input_payload={"recipe_url": recipe_url},
        user_id="owner",
        total_items=1,
    )
    job = job_service.complete_job(
        job["id"],
        result_payload={
            "url": recipe_url,
            "links": [{
                "label": "Open PDF",
                "url": "https://public.example.com/corn-spoon-bread.pdf",
            }],
        },
    )
    original_updated_at = job["updated_at"]

    updated_count = job_service.mark_recipe_pdf_result_cleanup(
        recipe_url,
        {"ok": True},
        user_id="owner",
    )
    updated = job_service.get_job(job["id"])

    assert updated_count == 1
    assert updated["status"] == "completed"
    assert updated["updated_at"] == original_updated_at
    assert updated["result_payload"]["pdf_result_status"] == "deleted_with_recipe"
    assert updated["result_payload"]["pdf_deleted_with_recipe"] is True
    assert updated["result_payload"]["links"][0]["pdf_result_status"] == "deleted_with_recipe"
    assert updated["result_payload"]["links"][0]["pdf_deleted_with_recipe"] is True


@pytest.mark.parametrize(
    ("payload_extra", "expected_kwargs"),
    [
        ({"overwrite_r2": True}, {"overwrite_r2": True}),
        ({"upload_to_cloudflare": True}, {}),
        ({}, {}),
    ],
)
def test_create_recipe_pdf_job_forwards_explicit_overwrite_and_preserves_default(
    monkeypatch,
    tmp_path,
    payload_extra,
    expected_kwargs,
):
    configure_job_paths(monkeypatch, tmp_path)
    recipe_url = "https://example.com/corn-spoon-bread"
    payload = {"url": recipe_url, **payload_extra}
    job = job_service.create_job(
        "create-recipe-pdf",
        input_payload=payload,
        user_id="owner",
        total_items=1,
    )
    calls = []

    def fake_create_recipe_pdf_from_url(url, **kwargs):
        calls.append((url, kwargs))
        return {
            "ok": True,
            "generated_cloudflare_pdf_url": "https://cdn.example.com/corn-spoon-bread.pdf",
        }

    monkeypatch.setattr(recipe_routes, "create_recipe_pdf_from_url", fake_create_recipe_pdf_from_url)
    monkeypatch.setattr(recipe_routes, "upload_recipe_pdf_to_cloudflare",
                        lambda *a, **kw: pytest.fail("The creation step already published the PDF"))
    monkeypatch.setattr(job_tasks, "workspace_write_lock", lambda _name: nullcontext())

    finished = job_tasks.run_create_recipe_pdf_job(job["id"], payload)

    assert finished["status"] == "completed"
    assert finished["result_payload"]["ok"] is True
    assert calls == [(recipe_url, expected_kwargs)]
    assert finished["result_payload"]["links"] == [
        {"label": "Open PDF", "url": "https://cdn.example.com/corn-spoon-bread.pdf"}]


def test_menu_job_counts_published_recipes_without_uploading_again(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    urls = ["https://example.com/menu/a", "https://example.com/menu/b"]
    calls = []

    def generate(url):
        calls.append(url)
        return {"ok": True, "public_url": url + ".pdf"}

    monkeypatch.setattr(recipe_edit_service, "generate_editable_recipe_pdf_file", generate)
    monkeypatch.setattr(recipe_edit_service, "upload_recipe_pdf_to_cloudflare",
                        lambda *a, **kw: pytest.fail("The menu PDF was already published"))
    monkeypatch.setattr(job_tasks, "workspace_write_lock", lambda _name: nullcontext())
    monkeypatch.setattr(job_tasks, "cookbook_recipe_display_name", lambda url: url)
    job = job_service.create_job("menu-deferred-heavy-tasks", user_id="owner", total_items=2,
                                 input_payload={"recipe_urls": urls, "run_generated_pdfs": True,
                                                "run_nutrition": False, "run_categories": False})
    finished = job_tasks.run_menu_deferred_enrichment_job(job["id"], job["input_payload"])
    assert finished["status"] == "completed"
    assert calls == urls
    result = finished["result_payload"]
    assert result["pdf_uploads_completed"] == result["pdfs_created"] == 2


def test_create_recipe_pdf_helper_forwards_explicit_r2_overwrite(monkeypatch):
    recipe_url = "https://example.com/corn-spoon-bread"
    calls = []

    def fake_create_editable_recipe_pdf(url, **kwargs):
        calls.append((url, kwargs))
        return {"ok": True}

    monkeypatch.setattr(recipe_routes, "create_editable_recipe_pdf", fake_create_editable_recipe_pdf)
    monkeypatch.setattr(recipe_routes, "load_editable_recipe", lambda _url: {})

    result = recipe_routes.create_recipe_pdf_from_url(recipe_url, overwrite_r2=True)

    assert result["ok"] is True
    assert calls == [(recipe_url, {"overwrite_r2": True})]


def test_job_for_client_includes_duration_details():
    job = {
        "id": "job-duration",
        "user_id": "owner",
        "guest_session_id": "",
        "job_type": "menu-deferred-heavy-tasks",
        "status": "completed",
        "current_step": "Completed",
        "progress_percent": 100,
        "total_items": 236,
        "completed_items": 234,
        "failed_items": 2,
        "input_payload": {},
        "result_payload": {},
        "error_message": "",
        "warning_messages": [],
        "created_at": "2026-06-19T12:00:00Z",
        "started_at": "2026-06-19T12:01:10Z",
        "updated_at": "2026-06-19T12:06:40Z",
        "completed_at": "2026-06-19T12:06:40Z",
        "finished_at": "2026-06-19T12:06:40Z",
        "expires_at": "",
        "queue_name": "",
        "rq_job_id": "",
        "attempts": 0,
        "retry_of": "",
        "worker_id": "",
    }

    payload = job_service.job_for_client(job)

    assert payload["duration_seconds"] == 400
    assert payload["elapsed_seconds"] == 400
    assert payload["runtime_seconds"] == 330
    assert payload["queue_wait_seconds"] == 70


def test_import_workflow_percent_is_weighted_and_monotonic():
    assert [
        job_tasks.import_workflow_percent(0, 1, stage)
        for stage in (5, 12, 22, 58, 72, 82, 92, 95)
    ] == [5, 12, 22, 58, 72, 82, 92, 95]

    multi_recipe_updates = []
    for index in range(3):
        multi_recipe_updates.extend(
            job_tasks.import_workflow_percent(index, 3, stage)
            for stage in (5, 12, 22, 58, 72, 82, 92, 95)
        )

    assert multi_recipe_updates == sorted(multi_recipe_updates)
    assert multi_recipe_updates[-1] == 95
    assert all(0 <= percent < 100 for percent in multi_recipe_updates)


def test_import_progress_payload_is_server_authored_and_never_moves_backward(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    job = job_service.create_job(
        "recipe-import",
        input_payload={"urls": ["https://example.com/recipe"]},
        user_id="owner",
        total_items=1,
    )
    job_service.update_job(job["id"], status="running", progress_percent=42)

    job_tasks.update_import_job_progress(
        job["id"],
        processed_items=0,
        total_source_items=1,
        item_stage_percent=12,
        current_stage="downloading",
        stage_label="Downloading source",
        current_step="Downloading webpage HTML",
        completed_items=0,
        total_items=1,
    )
    payload = job_service.job_for_client(job_service.get_job(job["id"]))

    assert payload["percent_complete"] == 42
    assert payload["progress_percent"] == 42
    assert payload["current_stage"] == "downloading"
    assert payload["stage_label"] == "Downloading source"
    assert payload["completed_items"] == 0
    assert payload["total_items"] == 1

    job_service.cancel_job(job["id"])
    job_service.cancel_job(job["id"])
    cancelled = job_service.job_for_client(job_service.get_job(job["id"]))
    assert cancelled["status"] == "cancelled"
    assert cancelled["percent_complete"] == 42


def test_menu_generate_job_sources_link_to_recipe_item_editor(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    recipe_url = "https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902&menu_item=spring-roll"

    job = job_service.create_job(
        "menu-generate-recipes",
        input_payload={
            "recipe_urls": [recipe_url],
            "source_job_id": "job-source-123",
        },
        user_id="owner",
        total_items=1,
    )

    payload = job_service.job_for_client(job)

    assert payload["source_job_id"] == "job-source-123"
    assert "input_payload" not in payload
    assert payload["source_items"] == [
        {
            "type": "recipe",
            "label": "Spring Roll",
            "detail": "menu item",
            "url": "/recipe/edit?viewer_user_id=owner&url=https%3A%2F%2Fwww.velasiancuisine.com%2Frs%2Fmenu_home.action%3FresInput%3DRES4902%26menu_item%3Dspring-roll",
            "recipe_url": recipe_url,
        }
    ]


def test_recipe_result_links_use_persisted_job_owner_without_request_context(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    recipe_url = "https://example.com/soup?servings=4&style=hot"
    job = job_service.create_job(
        "recipe-import",
        input_payload={"urls": [recipe_url]},
        user_id="result-owner",
        total_items=1,
    )

    links = job_tasks.recipe_links([recipe_url], job_id=job["id"])

    assert links == [{
        "label": recipe_url,
        "url": (
            "/recipe/edit?viewer_user_id=result-owner&"
            "url=https%3A%2F%2Fexample.com%2Fsoup%3Fservings%3D4%26style%3Dhot"
        ),
        "recipe_url": recipe_url,
    }]


def test_guest_job_source_links_do_not_inherit_viewing_admin_scope(monkeypatch, tmp_path):
    from flask import session

    configure_job_paths(monkeypatch, tmp_path)
    recipe_url = "https://example.com/guest-soup"
    job = job_service.create_job(
        "menu-generate-recipes",
        input_payload={"recipe_urls": [recipe_url]},
        guest_session_id="guest-owner",
        total_items=1,
    )
    app = create_app()

    with app.test_request_context("/"):
        session["user_id"] = "viewing-admin"
        payload = job_service.job_for_client(job)

    assert payload["source_items"][0]["url"] == (
        "/recipe/edit?url=https%3A%2F%2Fexample.com%2Fguest-soup"
    )


def test_menu_generate_route_returns_trigger_item_source_link(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    monkeypatch.setattr(openai_model_service, "MODEL_OVERRIDES_FILE", tmp_path / "openai_model_overrides.json")
    monkeypatch.delenv("OPENAI_MENU_RECIPE_MODEL", raising=False)
    monkeypatch.delenv("OPENAI_MENU_FAST_RECIPE_MODEL", raising=False)
    recipe_url = "https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902&menu_item=spring-roll"
    monkeypatch.setattr(
        job_routes,
        "enqueue_job",
        lambda job_id, **kwargs: {"ok": True, "mode": "test", "job_id": job_id, **kwargs},
    )
    app = create_app()
    app.config.update(TESTING=True)

    with app.test_client() as client:
        with client.session_transaction() as session:
            session["user_id"] = "owner"

        response = client.post(
            "/api/jobs/menu-generate-recipes",
            json={"recipe_urls": [recipe_url]},
            headers={"X-Requested-With": "fetch"},
        )
        data = response.get_json()

    assert response.status_code == 202
    assert data["job"]["job_type"] == "menu-generate-recipes"
    assert data["job"]["model_used"] == "gpt-4o-mini"
    assert data["job"]["model_source"] == "default:OPENAI_MENU_FAST_RECIPE_MODEL"
    assert data["job"]["model_env_var"] == "OPENAI_MENU_FAST_RECIPE_MODEL"
    assert data["job"]["source_items"][0]["detail"] == "menu item"
    assert data["job"]["source_items"][0]["url"].startswith(
        "/recipe/edit?viewer_user_id=owner&url="
    )
    assert data["job"]["source_items"][0]["recipe_url"] == recipe_url


def test_menu_generate_ollama_route_sets_provider_metadata(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    monkeypatch.setattr(openai_model_service, "MODEL_OVERRIDES_FILE", tmp_path / "openai_model_overrides.json")
    monkeypatch.setenv("OLLAMA_FULL_RECIPE_MODEL", "qwen-test:14b")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://localhost:11434")
    recipe_url = "https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902&menu_item=spring-roll"
    monkeypatch.setattr(
        job_routes,
        "enqueue_job",
        lambda job_id, **kwargs: {"ok": True, "mode": "test", "job_id": job_id, **kwargs},
    )
    app = create_app()
    app.config.update(TESTING=True)

    with app.test_client() as client:
        with client.session_transaction() as session:
            session["user_id"] = "owner"

        response = client.post(
            "/api/jobs/menu-generate-recipes-ollama",
            json={"recipe_urls": [recipe_url], "menu_enrichment_mode": "fast"},
            headers={"X-Requested-With": "fetch"},
        )
        data = response.get_json()

    job = job_service.get_job(data["job_id"])
    payload = job["input_payload"]

    assert response.status_code == 202
    assert data["job"]["job_type"] == "menu-generate-recipes"
    assert data["job"]["model_used"] == "qwen-test:14b"
    assert data["job"]["model_source"] == "ollama_only"
    assert data["job"]["model_env_var"] == "OLLAMA_FULL_RECIPE_MODEL"
    assert payload["menu_enrichment_mode"] == "full"
    assert payload["ai_provider"] == "ollama_only"
    assert payload["provider"] == "ollama_only"
    assert payload["provider_label"] == "Ollama only"
    assert payload["ollama_support"] is True
    assert payload["ollama_model"] == "qwen-test:14b"
    assert payload["ollama_base_url"] == "http://localhost:11434"
    assert payload["ollama_batch_size_env_var"] == "OLLAMA_FULL_RECIPE_BATCH_SIZE"
    assert payload["ollama_workers_env_var"] == "OLLAMA_FULL_RECIPE_WORKERS"
    assert payload["recipe_urls"] == [recipe_url]


def test_cancelled_menu_generate_job_resume_queues_only_remaining_urls(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    recipe_urls = [
        "https://example.com/menu?menu_item=spring-roll",
        "https://example.com/menu?menu_item=crab-wonton",
        "https://example.com/menu?menu_item=shrimp-shumai",
    ]
    enqueued = {}
    monkeypatch.setattr(
        job_routes,
        "enqueue_job",
        lambda job_id, **kwargs: enqueued.update({"job_id": job_id, **kwargs}) or {
            "ok": True,
            "mode": "test",
            "job_id": job_id,
            **kwargs,
        },
    )
    recipe_edit_service.save_recipe_output(
        recipe_urls[1],
        {
            "source_url": recipe_urls[1],
            "recipe_status": "generated",
            "needs_ai_recipe": False,
            "recipe_inference": {"status": "generated"},
        },
    )
    job = job_service.create_job(
        "menu-generate-recipes",
        input_payload={
            "recipe_urls": recipe_urls,
            "menu_enrichment_mode": "fast",
            "force_reprocess": True,
            "source_job_id": "basic-import-job",
            "recipe_names": {
                recipe_urls[0]: "Spring Roll",
                recipe_urls[1]: "Crab Wonton",
                recipe_urls[2]: "Shrimp Shumai",
            },
        },
        user_id="owner",
        total_items=3,
        queue_name="ai-pantry-menu",
    )
    job_service.update_job(
        job["id"],
        status="cancelled",
        result_payload={
            "generated_recipe_urls": [recipe_urls[0]],
            "resume_remaining_count": 2,
        },
        completed_items=1,
        finished_at=job_service.now_iso(),
        completed_at=job_service.now_iso(),
    )
    app = create_app()
    app.config.update(TESTING=True)

    with app.test_client() as client:
        with client.session_transaction() as session:
            session["user_id"] = "owner"
        response = client.post(
            f"/api/jobs/{job['id']}/resume",
            headers={"X-Requested-With": "fetch"},
        )
        data = response.get_json()

    resumed = job_service.get_job(data["job_id"])

    assert response.status_code == 202
    assert data["remaining_count"] == 1
    assert enqueued["job_id"] == data["job_id"]
    assert enqueued["queue_name_override"] == "ai-pantry-menu"
    assert resumed["retry_of"] == job["id"]
    assert resumed["total_items"] == 1
    assert resumed["input_payload"]["recipe_urls"] == [recipe_urls[2]]
    assert resumed["input_payload"]["force_reprocess"] is False
    assert resumed["input_payload"]["resume_of_job_id"] == job["id"]
    assert resumed["input_payload"]["source_job_id"] == "basic-import-job"
    assert resumed["input_payload"]["recipe_names"] == {recipe_urls[2]: "Shrimp Shumai"}
    assert data["job"]["source_items"][0]["recipe_url"] == recipe_urls[2]


def test_cancel_requested_menu_generate_job_resume_waits_for_worker_stop(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    monkeypatch.setattr(
        job_routes,
        "enqueue_job",
        lambda *args, **kwargs: pytest.fail("cancel_requested jobs should not queue a continuation"),
    )
    job = job_service.create_job(
        "menu-generate-recipes",
        input_payload={"recipe_urls": ["https://example.com/menu?menu_item=spring-roll"]},
        user_id="owner",
        total_items=1,
    )
    job_service.update_job(job["id"], status="running", started_at=job_service.now_iso())
    job_service.cancel_job(job["id"])
    app = create_app()
    app.config.update(TESTING=True)

    with app.test_client() as client:
        with client.session_transaction() as session:
            session["user_id"] = "owner"
        response = client.post(
            f"/api/jobs/{job['id']}/resume",
            headers={"X-Requested-With": "fetch"},
        )
        data = response.get_json()

    assert response.status_code == 409
    assert data["ok"] is False
    assert "worker to stop" in data["error"]


def test_menu_generate_job_runs_decide_all_categories_after_generation(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    recipe_url = "https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902&menu_item=crab-wonton"
    stub = {
        "source_url": recipe_url,
        "recipe_title": "Crab Wonton",
        "display_name": "Crab Wonton",
        "needs_ai_recipe": True,
        "recipe_status": "stub",
        "cookbook_id": "cb1",
        "cookbook_name": "Dinner",
    }
    category_calls = []
    events = []

    monkeypatch.setattr(recipe_routes, "load_editable_recipe", lambda url: {"recipe": stub})
    monkeypatch.setattr(
        recipe_extract_service,
        "menu_batch_item_from_stub",
        lambda url, loaded_stub, index: {
            "menu_item_id": "item-1",
            "item_name": "Crab Wonton",
            "menu_section": "Appetizers",
        },
    )
    monkeypatch.setattr(
        recipe_extract_service,
        "infer_menu_item_recipe_batch",
        lambda batch, user_id=None: {
            "ok": True,
            "items": {"item-1": {"predicted_ingredients": ["cream cheese"]}},
            "model": "gpt-test",
            "model_source": "test",
        },
    )
    monkeypatch.setattr(
        recipe_extract_service,
        "apply_menu_batch_inference_to_stub",
        lambda url, loaded_stub, menu_item, inference, model="", model_source="": {
            "ok": True,
            "source_url": url,
            "display_name": "Crab Wonton",
            "recipe_title": "Crab Wonton",
            "ingredients": [{"ingredient": "cream cheese"}],
            "instructions": [{"instruction": "Fill and fry."}],
            "cookbook_id": loaded_stub.get("cookbook_id"),
            "cookbook_name": loaded_stub.get("cookbook_name"),
        },
    )
    monkeypatch.setattr(recipe_routes, "add_items", lambda ingredients: None)
    monkeypatch.setattr(recipe_routes, "save_ingredients_for_recipe", lambda url, ingredients, result: None)
    monkeypatch.setattr(recipe_routes, "save_recipe_url_name", lambda url, name: None)
    monkeypatch.setattr("PushShoppingList.services.recipe_ingredient_service.save_ingredients_for_recipes", lambda records: None)
    monkeypatch.setattr("PushShoppingList.services.recipe_url_service.save_recipe_url_names", lambda records: None)
    monkeypatch.setattr(recipe_routes, "record_recipe_import_activity", lambda *args, **kwargs: None)
    monkeypatch.setattr(recipe_extract_service, "menu_inference_batches", lambda entries: [entries])
    monkeypatch.setattr(cookbook_service, "cookbook_recipe_assignment_for_url", lambda url: {
        "cookbook_id": "cb1",
        "cookbook_name": "Dinner",
    })
    monkeypatch.setattr("PushShoppingList.services.recipe_url_service.add_recipe_urls", lambda urls: None)
    monkeypatch.setattr("PushShoppingList.scripts.sort_ingredients.main", lambda: None)
    monkeypatch.setattr(
        recipe_routes,
        "ensure_menu_recipe_serving_basis_estimate",
        lambda url, result: events.append(("nutrition", url)) or successful_menu_serving_basis(url, result),
    )

    def fake_category_routine(url, result, assignment, trigger_source=""):
        events.append(("categories", url, result.get("nutrition")))
        category_calls.append({
            "url": url,
            "title": result.get("recipe_title"),
            "assignment": assignment,
            "trigger_source": trigger_source,
        })
        return {"ok": True, "status": "updated", "categories": {"meal_type": "Dinner"}}

    monkeypatch.setattr(recipe_routes, "apply_imported_recipe_category_routine", fake_category_routine)

    job = job_service.create_job(
        "menu-generate-recipes",
        input_payload={
            "recipe_urls": [recipe_url],
            "menu_enrichment_mode": "full",
            "run_deferred_heavy_tasks": False,
        },
        user_id="owner",
        total_items=1,
    )

    finished = job_tasks.run_menu_generate_recipes_job(job["id"], job["input_payload"])

    assert finished["status"] == "completed"
    assert events == [
        ("nutrition", recipe_url),
        ("categories", recipe_url, [
            {"key": "serving_basis", "value": "per serving"},
            {"key": "calories", "value": "100 kcal"},
        ]),
    ]
    assert category_calls == [{
        "url": recipe_url,
        "title": "Crab Wonton",
        "assignment": {"cookbook_id": "cb1", "cookbook_name": "Dinner"},
        "trigger_source": "menu_generate:all",
    }]
    assert finished["result_payload"]["nutrition_completed"] == 1
    assert finished["result_payload"]["category_success_count"] == 1
    assert finished["result_payload"]["category_statuses"][0]["recipe_url"] == recipe_url


def test_menu_generate_job_finishes_all_nutrition_before_categories(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    recipe_urls = [
        "https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902&menu_item=spring-roll",
        "https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902&menu_item=pad-thai",
    ]
    stubs = {
        recipe_urls[0]: {
            "source_url": recipe_urls[0],
            "recipe_title": "Spring Roll",
            "display_name": "Spring Roll",
            "needs_ai_recipe": True,
            "recipe_status": "stub",
            "menu_item_id": "item-1",
            "cookbook_id": "cb1",
            "cookbook_name": "Dinner",
        },
        recipe_urls[1]: {
            "source_url": recipe_urls[1],
            "recipe_title": "Pad Thai",
            "display_name": "Pad Thai",
            "needs_ai_recipe": True,
            "recipe_status": "stub",
            "menu_item_id": "item-2",
            "cookbook_id": "cb1",
            "cookbook_name": "Dinner",
        },
    }
    events = []
    ingredient_save_batches = []

    monkeypatch.setattr(recipe_routes, "load_editable_recipe", lambda url: {"recipe": stubs[url]})
    monkeypatch.setattr(
        recipe_extract_service,
        "menu_batch_item_from_stub",
        lambda url, loaded_stub, index: {
            "menu_item_id": loaded_stub["menu_item_id"],
            "item_name": loaded_stub["recipe_title"],
            "menu_section": "Entrees",
        },
    )
    monkeypatch.setattr(recipe_extract_service, "menu_inference_batches", lambda entries: [entries])
    monkeypatch.setattr(
        recipe_extract_service,
        "infer_menu_item_recipe_batch",
        lambda batch, user_id=None: {
            "ok": True,
            "items": {
                "item-1": {"predicted_ingredients": ["wrapper"]},
                "item-2": {"predicted_ingredients": ["noodles"]},
            },
            "model": "gpt-test",
            "model_source": "test",
        },
    )
    monkeypatch.setattr(
        recipe_extract_service,
        "apply_menu_batch_inference_to_stub",
        lambda url, loaded_stub, menu_item, inference, model="", model_source="": {
            "ok": True,
            "source_url": url,
            "display_name": loaded_stub["display_name"],
            "recipe_title": loaded_stub["recipe_title"],
            "ingredients": [{"ingredient": "test ingredient"}],
            "instructions": [{"instruction": "Cook."}],
            "cookbook_id": loaded_stub.get("cookbook_id"),
            "cookbook_name": loaded_stub.get("cookbook_name"),
        },
    )
    monkeypatch.setattr(recipe_routes, "add_items", lambda ingredients: None)
    monkeypatch.setattr(recipe_routes, "save_ingredients_for_recipe", lambda url, ingredients, result: None)
    monkeypatch.setattr(recipe_routes, "save_recipe_url_name", lambda url, name: None)
    monkeypatch.setattr(
        "PushShoppingList.services.recipe_ingredient_service.save_ingredients_for_recipes",
        lambda records: ingredient_save_batches.append([record["url"] for record in records]),
    )
    monkeypatch.setattr("PushShoppingList.services.recipe_url_service.save_recipe_url_names", lambda records: None)
    monkeypatch.setattr(recipe_routes, "record_recipe_import_activity", lambda *args, **kwargs: None)
    monkeypatch.setattr(cookbook_service, "cookbook_recipe_assignment_for_url", lambda url: {
        "cookbook_id": "cb1",
        "cookbook_name": "Dinner",
    })
    monkeypatch.setattr("PushShoppingList.services.recipe_url_service.add_recipe_urls", lambda urls: None)
    monkeypatch.setattr("PushShoppingList.scripts.sort_ingredients.main", lambda: None)

    def fake_serving_basis(url, result):
        events.append(("nutrition", url))
        return successful_menu_serving_basis(url, result)

    def fake_category(url, result, assignment, trigger_source=""):
        events.append(("categories", url))
        return {"ok": True, "status": "updated"}

    monkeypatch.setattr(recipe_routes, "ensure_menu_recipe_serving_basis_estimate", fake_serving_basis)
    monkeypatch.setattr(recipe_routes, "apply_imported_recipe_category_routine", fake_category)

    job = job_service.create_job(
        "menu-generate-recipes",
        input_payload={
            "recipe_urls": recipe_urls,
            "menu_enrichment_mode": "full",
            "run_deferred_heavy_tasks": False,
        },
        user_id="owner",
        total_items=2,
    )

    finished = job_tasks.run_menu_generate_recipes_job(job["id"], job["input_payload"])

    assert finished["status"] == "completed"
    nutrition_event_indexes = [index for index, event in enumerate(events) if event[0] == "nutrition"]
    category_event_indexes = [index for index, event in enumerate(events) if event[0] == "categories"]
    assert sorted(event[1] for event in events if event[0] == "nutrition") == sorted(recipe_urls)
    assert sorted(event[1] for event in events if event[0] == "categories") == sorted(recipe_urls)
    assert max(nutrition_event_indexes) < min(category_event_indexes)
    assert finished["result_payload"]["nutrition_completed"] == 2
    assert finished["result_payload"]["category_success_count"] == 2
    assert ingredient_save_batches == [recipe_urls]


def test_large_menu_generate_defers_enrichment_after_prediction_save(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    monkeypatch.setenv("MENU_INLINE_ENRICHMENT_MAX_ITEMS", "1")
    recipe_urls = [
        "https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902&menu_item=spring-roll",
        "https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902&menu_item=pad-thai",
    ]
    stubs = {
        recipe_urls[0]: {
            "source_url": recipe_urls[0],
            "recipe_title": "Spring Roll",
            "display_name": "Spring Roll",
            "needs_ai_recipe": True,
            "recipe_status": "stub",
            "menu_item_id": "item-1",
            "cookbook_id": "cb1",
            "cookbook_name": "Dinner",
        },
        recipe_urls[1]: {
            "source_url": recipe_urls[1],
            "recipe_title": "Pad Thai",
            "display_name": "Pad Thai",
            "needs_ai_recipe": True,
            "recipe_status": "stub",
            "menu_item_id": "item-2",
            "cookbook_id": "cb1",
            "cookbook_name": "Dinner",
        },
    }
    enqueued = []

    monkeypatch.setattr(recipe_routes, "load_editable_recipe", lambda url: {"recipe": stubs[url]})
    monkeypatch.setattr(
        recipe_extract_service,
        "menu_batch_item_from_stub",
        lambda url, loaded_stub, index: {
            "menu_item_id": loaded_stub["menu_item_id"],
            "item_name": loaded_stub["recipe_title"],
            "menu_section": "Entrees",
        },
    )
    monkeypatch.setattr(recipe_extract_service, "menu_inference_batches", lambda entries: [entries])
    monkeypatch.setattr(
        recipe_extract_service,
        "infer_menu_item_recipe_batch",
        lambda batch, user_id=None: {
            "ok": True,
            "items": {
                "item-1": {"predicted_ingredients": ["wrapper"]},
                "item-2": {"predicted_ingredients": ["noodles"]},
            },
            "model": "gpt-test",
            "model_source": "test",
        },
    )
    monkeypatch.setattr(
        recipe_extract_service,
        "apply_menu_batch_inference_to_stub",
        lambda url, loaded_stub, menu_item, inference, model="", model_source="": {
            "ok": True,
            "source_url": url,
            "display_name": loaded_stub["display_name"],
            "recipe_title": loaded_stub["recipe_title"],
            "ingredients": [{"ingredient": "test ingredient"}],
            "instructions": [{"instruction": "Cook."}],
            "cookbook_id": loaded_stub.get("cookbook_id"),
            "cookbook_name": loaded_stub.get("cookbook_name"),
        },
    )
    monkeypatch.setattr(recipe_routes, "add_items", lambda ingredients: None)
    monkeypatch.setattr(recipe_routes, "save_ingredients_for_recipe", lambda url, ingredients, result: None)
    monkeypatch.setattr(recipe_routes, "save_recipe_url_name", lambda url, name: None)
    monkeypatch.setattr("PushShoppingList.services.recipe_ingredient_service.save_ingredients_for_recipes", lambda records: None)
    monkeypatch.setattr("PushShoppingList.services.recipe_url_service.save_recipe_url_names", lambda records: None)
    monkeypatch.setattr(recipe_routes, "record_recipe_import_activity", lambda *args, **kwargs: None)
    monkeypatch.setattr("PushShoppingList.services.recipe_url_service.add_recipe_urls", lambda urls: None)
    monkeypatch.setattr("PushShoppingList.scripts.sort_ingredients.main", lambda: None)
    monkeypatch.setattr(
        recipe_routes,
        "ensure_menu_recipe_serving_basis_estimate",
        lambda *args, **kwargs: pytest.fail("large menu enrichment should not run inline"),
    )
    monkeypatch.setattr(
        recipe_routes,
        "apply_imported_recipe_category_routine",
        lambda *args, **kwargs: pytest.fail("large menu categories should not run inline"),
    )

    def fake_enqueue_followup(job_type, payload, total_items=0):
        enqueued.append({
            "job_type": job_type,
            "payload": payload,
            "total_items": total_items,
        })
        return {"queued": True, "job_id": "enrichment-job", "queue": {"mode": "test"}}

    monkeypatch.setattr(job_tasks, "enqueue_followup_job", fake_enqueue_followup)

    job = job_service.create_job(
        "menu-generate-recipes",
        input_payload={
            "recipe_urls": recipe_urls,
            "menu_enrichment_mode": "full",
            "run_deferred_heavy_tasks": True,
        },
        user_id="owner",
        total_items=2,
    )

    finished = job_tasks.run_menu_generate_recipes_job(job["id"], job["input_payload"])

    assert finished["status"] == "completed"
    assert finished["result_payload"]["enrichment_deferred"] is True
    assert finished["result_payload"]["deferred_heavy_tasks_job_id"] == "enrichment-job"
    assert enqueued == [{
        "job_type": "menu-deferred-heavy-tasks",
        "payload": {
            "recipe_urls": recipe_urls,
            "force_reprocess": False,
            "source_job_id": job["id"],
            "context": "menu-batch-generation",
            "run_categories": True,
            "run_generated_pdfs": False,
        },
        "total_items": 2,
    }]


def test_menu_deferred_enrichment_runs_all_nutrition_before_categories(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    monkeypatch.setenv("MENU_NUTRITION_WORKERS", "2")
    monkeypatch.setenv("MENU_CATEGORY_WORKERS", "2")
    recipe_urls = [
        "https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902&menu_item=spring-roll",
        "https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902&menu_item=pad-thai",
    ]
    recipes = {
        recipe_urls[0]: {"source_url": recipe_urls[0], "recipe_title": "Spring Roll"},
        recipe_urls[1]: {"source_url": recipe_urls[1], "recipe_title": "Pad Thai"},
    }
    events = []

    monkeypatch.setattr(
        recipe_routes,
        "ensure_menu_recipe_serving_basis_estimate",
        lambda url, result: events.append(("nutrition", url)) or successful_menu_serving_basis(url, result),
    )
    monkeypatch.setattr(recipe_routes, "load_editable_recipe", lambda url: {"recipe": recipes[url]})
    monkeypatch.setattr(cookbook_service, "cookbook_recipe_assignment_for_url", lambda url: {
        "cookbook_id": "cb1",
        "cookbook_name": "Dinner",
    })
    monkeypatch.setattr(recipe_routes, "record_recipe_import_activity", lambda *args, **kwargs: None)
    monkeypatch.setattr(recipe_extract_service, "mark_menu_recipe_import_failure", lambda *args, **kwargs: None)

    def fake_category(url, recipe, assignment, trigger_source=""):
        events.append(("categories", url))
        return {"ok": True, "status": "updated", "categories": {"meal_type": "Dinner"}}

    monkeypatch.setattr(recipe_routes, "apply_imported_recipe_category_routine", fake_category)

    job = job_service.create_job(
        "menu-deferred-heavy-tasks",
        input_payload={
            "recipe_urls": recipe_urls,
            "run_generated_pdfs": False,
        },
        user_id="owner",
        total_items=2,
    )

    finished = job_tasks.run_menu_deferred_enrichment_job(job["id"], job["input_payload"])

    assert finished["status"] == "completed"
    nutrition_event_indexes = [index for index, event in enumerate(events) if event[0] == "nutrition"]
    category_event_indexes = [index for index, event in enumerate(events) if event[0] == "categories"]
    assert sorted(event[1] for event in events if event[0] == "nutrition") == sorted(recipe_urls)
    assert sorted(event[1] for event in events if event[0] == "categories") == sorted(recipe_urls)
    assert max(nutrition_event_indexes) < min(category_event_indexes)
    assert finished["result_payload"]["nutrition_completed"] == 2
    assert finished["result_payload"]["categories_completed"] == 2
    assert finished["result_payload"]["pdfs_completed"] == 0


def test_menu_deferred_enrichment_treats_existing_categories_as_skipped(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    recipe_url = "https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902&menu_item=papa-huancaina"
    recipe = {
        "source_url": recipe_url,
        "recipe_title": "Papa a la Huancaina",
        "ingredients": [{"ingredient": "potato"}],
    }
    activity_records = []

    monkeypatch.setattr(cookbook_service, "COOKBOOKS_FILE", tmp_path / "cookbooks.json")
    cookbook_service.create_cookbook("Pisco Mar")
    cookbook_service.move_recipes_to_cookbook(
        "pisco-mar",
        [recipe_url],
        [{"name": "Papa a la Huancaina", "url": recipe_url}],
    )
    cookbook_service.update_cookbook_recipe_categories(
        "pisco-mar",
        recipe_url,
        {
            "meal_type": "🍽️ Appetizer / Snack",
            "cuisine": "🇵🇪 Peruvian",
        },
    )

    monkeypatch.setattr(recipe_routes, "load_editable_recipe", lambda url: {"recipe": recipe})
    monkeypatch.setattr(recipe_routes, "record_recipe_import_activity", lambda *args, **kwargs: activity_records.append(args))
    monkeypatch.setattr(recipe_extract_service, "mark_menu_recipe_import_failure", lambda *args, **kwargs: None)

    def fail_if_called(*args, **kwargs):
        raise AssertionError("existing saved categories should skip before ChatGPT category decisions")

    monkeypatch.setattr(recipe_routes, "decide_recipe_categories_with_chatgpt", fail_if_called)

    job = job_service.create_job(
        "menu-deferred-heavy-tasks",
        input_payload={
            "recipe_urls": [recipe_url],
            "run_nutrition": False,
            "run_generated_pdfs": False,
        },
        user_id="owner",
        total_items=1,
    )

    finished = job_tasks.run_menu_deferred_enrichment_job(job["id"], job["input_payload"])

    assert finished["status"] == "completed"
    assert finished["result_payload"]["categories_completed"] == 1
    assert finished["result_payload"]["categories_failed"] == 0
    assert finished["result_payload"]["failed_items"] == 0
    assert finished["result_payload"]["failed_recipe_items"] == []
    assert finished["result_payload"]["category_statuses"][0]["status"] == "skipped_existing_categories"
    assert finished["warning_messages"] == []
    assert activity_records


def test_menu_deferred_enrichment_failure_uses_menu_item_name(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    recipe_url = "https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902&menu_item=menu-item-251-Drinks"
    error = "Add at least one ingredient before estimating nutrition."
    saved_failures = []

    monkeypatch.setattr(
        recipe_routes,
        "ensure_menu_recipe_serving_basis_estimate",
        lambda url, result: {"ok": False, "recipe_url": url, "error": error},
    )
    monkeypatch.setattr(
        recipe_extract_service,
        "mark_menu_recipe_import_failure",
        lambda *args, **kwargs: saved_failures.append(args),
    )

    job = job_service.create_job(
        "menu-deferred-heavy-tasks",
        input_payload={
            "recipe_urls": [recipe_url],
            "run_categories": False,
            "run_generated_pdfs": False,
        },
        user_id="owner",
        total_items=1,
    )

    finished = job_tasks.run_menu_deferred_enrichment_job(job["id"], job["input_payload"])

    assert finished["status"] == "failed"
    assert finished["result_payload"]["failed_recipe_items"] == [{
        "recipe_url": recipe_url,
        "recipe_name": "Drinks",
        "stage": "Nutrition",
        "error": error,
    }]
    assert finished["result_payload"]["nutrition_statuses"][0]["recipe_name"] == "Drinks"
    assert any(f"Drinks ({recipe_url}): {error}" == warning for warning in finished["warning_messages"])
    assert saved_failures[0] == (recipe_url, "Drinks", "Nutrition", error)


def test_menu_generate_job_keeps_partial_batch_predictions(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    recipe_urls = [
        "https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902&menu_item=spring-roll",
        "https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902&menu_item=crab-wonton",
    ]
    stubs = {
        recipe_urls[0]: {
            "source_url": recipe_urls[0],
            "recipe_title": "Spring Roll",
            "display_name": "Spring Roll",
            "needs_ai_recipe": True,
            "recipe_status": "stub",
            "menu_item_id": "item-1",
            "cookbook_id": "cb1",
            "cookbook_name": "Dinner",
        },
        recipe_urls[1]: {
            "source_url": recipe_urls[1],
            "recipe_title": "Crab Wonton",
            "display_name": "Crab Wonton",
            "needs_ai_recipe": True,
            "recipe_status": "stub",
            "menu_item_id": "item-2",
            "cookbook_id": "cb1",
            "cookbook_name": "Dinner",
        },
    }
    saved_urls = []

    monkeypatch.setattr(recipe_routes, "load_editable_recipe", lambda url: {"recipe": stubs[url]})
    monkeypatch.setattr(
        recipe_extract_service,
        "menu_batch_item_from_stub",
        lambda url, loaded_stub, index: {
            "menu_item_id": loaded_stub["menu_item_id"],
            "item_name": loaded_stub["recipe_title"],
            "menu_section": "Appetizers",
        },
    )
    monkeypatch.setattr(
        recipe_extract_service,
        "infer_menu_item_recipe_batch",
        lambda batch, user_id=None: {
            "ok": False,
            "items": {"item-1": {"predicted_ingredients": ["rice paper"]}},
            "failures": {"item-2": {"error": "Vision AI request timed out."}},
            "error_message": "Vision AI request timed out.",
            "model": "gpt-test",
            "model_source": "test",
        },
    )
    monkeypatch.setattr(
        recipe_extract_service,
        "apply_menu_batch_inference_to_stub",
        lambda url, loaded_stub, menu_item, inference, model="", model_source="": {
            "ok": True,
            "source_url": url,
            "display_name": loaded_stub["display_name"],
            "recipe_title": loaded_stub["recipe_title"],
            "ingredients": [{"ingredient": "rice paper"}],
            "instructions": [{"instruction": "Roll and serve."}],
            "cookbook_id": loaded_stub.get("cookbook_id"),
            "cookbook_name": loaded_stub.get("cookbook_name"),
        },
    )
    monkeypatch.setattr(recipe_routes, "add_items", lambda ingredients: None)
    monkeypatch.setattr(recipe_routes, "save_ingredients_for_recipe", lambda url, ingredients, result: saved_urls.append(url))
    monkeypatch.setattr(recipe_routes, "save_recipe_url_name", lambda url, name: None)
    monkeypatch.setattr(
        "PushShoppingList.services.recipe_ingredient_service.save_ingredients_for_recipes",
        lambda records: saved_urls.extend(record["url"] for record in records),
    )
    monkeypatch.setattr("PushShoppingList.services.recipe_url_service.save_recipe_url_names", lambda records: None)
    monkeypatch.setattr(recipe_routes, "record_recipe_import_activity", lambda *args, **kwargs: None)
    monkeypatch.setattr(recipe_extract_service, "menu_inference_batches", lambda entries: [entries])
    monkeypatch.setattr(cookbook_service, "cookbook_recipe_assignment_for_url", lambda url: {
        "cookbook_id": "cb1",
        "cookbook_name": "Dinner",
    })
    monkeypatch.setattr("PushShoppingList.services.recipe_url_service.add_recipe_urls", lambda urls: None)
    monkeypatch.setattr("PushShoppingList.scripts.sort_ingredients.main", lambda: None)
    monkeypatch.setattr(
        recipe_routes,
        "apply_imported_recipe_category_routine",
        lambda url, result, assignment, trigger_source="": {"ok": True, "status": "updated"},
    )
    monkeypatch.setattr(
        recipe_routes,
        "ensure_menu_recipe_serving_basis_estimate",
        successful_menu_serving_basis,
    )

    job = job_service.create_job(
        "menu-generate-recipes",
        input_payload={
            "recipe_urls": recipe_urls,
            "run_deferred_heavy_tasks": False,
        },
        user_id="owner",
        total_items=2,
    )

    finished = job_tasks.run_menu_generate_recipes_job(job["id"], job["input_payload"])

    assert finished["status"] == "completed"
    assert saved_urls == [recipe_urls[0]]
    assert finished["result_payload"]["created_count"] == 1
    assert finished["result_payload"]["failed_count"] == 1
    assert finished["result_payload"]["generated_recipe_urls"] == [recipe_urls[0]]
    assert finished["result_payload"]["retry_failed_recipe_urls"] == [recipe_urls[1]]
    assert finished["result_payload"]["failed_recipe_items"] == [{
        "recipe_url": recipe_urls[1],
        "recipe_name": "Crab Wonton",
        "stage": "Recipe generation",
        "error": "Vision AI request timed out.",
    }]
    assert any("keeping 1 predicted recipe" in warning for warning in finished["warning_messages"])
    assert any("Vision AI request timed out." in warning for warning in finished["warning_messages"])
    assert any("Crab Wonton" in warning for warning in finished["warning_messages"])
    failed_recipe_path = recipe_extract_service.OUTPUT_FOLDER / f"{recipe_extract_service.safe_filename(recipe_urls[1])}.json"
    failed_recipe_json = json.loads(failed_recipe_path.read_text(encoding="utf-8"))
    assert failed_recipe_json["menu_import_failed"] is True
    assert failed_recipe_json["menu_import_failure_stage"] == "Recipe generation"
    assert failed_recipe_json["menu_import_failure_error"] == "Vision AI request timed out."
    assert failed_recipe_json["menu_import_failures"][0]["recipe_name"] == "Crab Wonton"


def test_menu_generate_job_predicts_batches_in_parallel(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    monkeypatch.setenv("MENU_ITEM_BATCH_INFERENCE_WORKERS", "2")
    recipe_urls = [
        "https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902&menu_item=spring-roll",
        "https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902&menu_item=pad-thai",
    ]
    stubs = {
        recipe_urls[0]: {
            "source_url": recipe_urls[0],
            "recipe_title": "Spring Roll",
            "display_name": "Spring Roll",
            "needs_ai_recipe": True,
            "recipe_status": "stub",
            "menu_item_id": "item-1",
            "cookbook_id": "cb1",
            "cookbook_name": "Dinner",
        },
        recipe_urls[1]: {
            "source_url": recipe_urls[1],
            "recipe_title": "Pad Thai",
            "display_name": "Pad Thai",
            "needs_ai_recipe": True,
            "recipe_status": "stub",
            "menu_item_id": "item-2",
            "cookbook_id": "cb1",
            "cookbook_name": "Dinner",
        },
    }
    started_item_ids = []
    started_lock = threading.Lock()
    both_started = threading.Event()
    saved_urls = []

    monkeypatch.setattr(recipe_routes, "load_editable_recipe", lambda url: {"recipe": stubs[url]})
    monkeypatch.setattr(
        recipe_extract_service,
        "menu_batch_item_from_stub",
        lambda url, loaded_stub, index: {
            "menu_item_id": loaded_stub["menu_item_id"],
            "item_name": loaded_stub["recipe_title"],
            "menu_section": "Entrees",
        },
    )
    monkeypatch.setattr(recipe_extract_service, "menu_inference_batches", lambda entries: [[entry] for entry in entries])

    def fake_infer_batch(batch, user_id=None):
        item_id = batch[0]["menu_item"]["menu_item_id"]
        with started_lock:
            started_item_ids.append(item_id)
            if len(started_item_ids) == 2:
                both_started.set()
        assert both_started.wait(2), "menu prediction batches did not overlap"
        return {
            "ok": True,
            "items": {item_id: {"predicted_ingredients": [{"ingredient": item_id}]}},
            "failures": {},
            "model": "gpt-test",
            "model_source": "test",
        }

    monkeypatch.setattr(recipe_extract_service, "infer_menu_item_recipe_batch", fake_infer_batch)
    monkeypatch.setattr(
        recipe_extract_service,
        "apply_menu_batch_inference_to_stub",
        lambda url, loaded_stub, menu_item, inference, model="", model_source="": {
            "ok": True,
            "source_url": url,
            "display_name": loaded_stub["display_name"],
            "recipe_title": loaded_stub["recipe_title"],
            "ingredients": [{"ingredient": "test ingredient"}],
            "instructions": [{"instruction": "Cook."}],
            "cookbook_id": loaded_stub.get("cookbook_id"),
            "cookbook_name": loaded_stub.get("cookbook_name"),
        },
    )
    monkeypatch.setattr(recipe_routes, "add_items", lambda ingredients: None)
    monkeypatch.setattr(recipe_routes, "save_ingredients_for_recipe", lambda url, ingredients, result: saved_urls.append(url))
    monkeypatch.setattr(recipe_routes, "save_recipe_url_name", lambda url, name: None)
    monkeypatch.setattr(
        "PushShoppingList.services.recipe_ingredient_service.save_ingredients_for_recipes",
        lambda records: saved_urls.extend(record["url"] for record in records),
    )
    monkeypatch.setattr("PushShoppingList.services.recipe_url_service.save_recipe_url_names", lambda records: None)
    monkeypatch.setattr(recipe_routes, "record_recipe_import_activity", lambda *args, **kwargs: None)
    monkeypatch.setattr(cookbook_service, "cookbook_recipe_assignment_for_url", lambda url: {
        "cookbook_id": "cb1",
        "cookbook_name": "Dinner",
    })
    monkeypatch.setattr("PushShoppingList.services.recipe_url_service.add_recipe_urls", lambda urls: None)
    monkeypatch.setattr("PushShoppingList.scripts.sort_ingredients.main", lambda: None)
    monkeypatch.setattr(
        recipe_routes,
        "apply_imported_recipe_category_routine",
        lambda url, result, assignment, trigger_source="": {"ok": True, "status": "updated"},
    )
    monkeypatch.setattr(
        recipe_routes,
        "ensure_menu_recipe_serving_basis_estimate",
        successful_menu_serving_basis,
    )

    job = job_service.create_job(
        "menu-generate-recipes",
        input_payload={
            "recipe_urls": recipe_urls,
            "run_deferred_heavy_tasks": False,
        },
        user_id="owner",
        total_items=2,
    )

    finished = job_tasks.run_menu_generate_recipes_job(job["id"], job["input_payload"])

    assert finished["status"] == "completed"
    assert started_item_ids == ["item-1", "item-2"]
    assert saved_urls == recipe_urls
    assert finished["result_payload"]["batch_workers"] == 2


def test_menu_generate_ollama_job_uses_local_batch_defaults(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    monkeypatch.delenv("OLLAMA_FULL_RECIPE_MODEL", raising=False)
    monkeypatch.delenv("OLLAMA_FULL_RECIPE_BATCH_SIZE", raising=False)
    monkeypatch.delenv("OLLAMA_FULL_RECIPE_WORKERS", raising=False)
    monkeypatch.delenv("OLLAMA_FULL_RECIPE_PROVIDER", raising=False)
    monkeypatch.setenv("MENU_RECIPE_FULL_BATCH_SIZE", "8")
    monkeypatch.setenv("MENU_ITEM_BATCH_INFERENCE_WORKERS", "8")
    monkeypatch.setattr(
        "PushShoppingList.services.ollama_service.ollama_readiness",
        lambda base_url="", timeout_seconds=3: {
            "ok": True,
            "base_url": "http://localhost:11434",
            "models": ["qwen2.5:7b"],
            "model_available": True,
        },
    )
    recipe_urls = [
        "https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902&menu_item=spring-roll",
        "https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902&menu_item=pad-thai",
    ]
    stubs = {
        recipe_urls[0]: {
            "source_url": recipe_urls[0],
            "recipe_title": "Spring Roll",
            "display_name": "Spring Roll",
            "needs_ai_recipe": True,
            "recipe_status": "stub",
            "menu_item_id": "item-1",
            "cookbook_id": "cb1",
            "cookbook_name": "Dinner",
        },
        recipe_urls[1]: {
            "source_url": recipe_urls[1],
            "recipe_title": "Pad Thai",
            "display_name": "Pad Thai",
            "needs_ai_recipe": True,
            "recipe_status": "stub",
            "menu_item_id": "item-2",
            "cookbook_id": "cb1",
            "cookbook_name": "Dinner",
        },
    }
    batch_kwargs = []
    batch_lengths = []
    providers = []
    started_item_ids = []
    started_lock = threading.Lock()
    both_started = threading.Event()
    saved_urls = []

    monkeypatch.setattr(recipe_routes, "load_editable_recipe", lambda url: {"recipe": stubs[url]})
    monkeypatch.setattr(
        recipe_extract_service,
        "menu_batch_item_from_stub",
        lambda url, loaded_stub, index: {
            "menu_item_id": loaded_stub["menu_item_id"],
            "item_name": loaded_stub["recipe_title"],
            "menu_section": "Entrees",
        },
    )

    def fake_menu_inference_batches(entries, **kwargs):
        batch_kwargs.append(kwargs)
        return [[entry] for entry in entries]

    def fake_ollama_batch(batch, user_id=None, model_resolution=None, openai_infer_batch=None, provider=None, cancellation_check=None):
        del user_id, model_resolution, openai_infer_batch, cancellation_check
        batch_lengths.append(len(batch))
        providers.append(provider)
        item_id = batch[0]["menu_item"]["menu_item_id"]
        with started_lock:
            started_item_ids.append(item_id)
            if len(started_item_ids) == 2:
                both_started.set()
        assert both_started.wait(2), "Ollama item generation requests did not overlap"
        return {
            "ok": True,
            "items": {
                item_id: {
                    "predicted_ingredients": [{"ingredient": item_id}],
                    "predicted_equipment": [{"name": "skillet"}],
                    "predicted_instructions": [
                        {"instruction": "Prep."},
                        {"instruction": "Cook."},
                        {"instruction": "Season."},
                        {"instruction": "Serve."},
                    ],
                    "provider": "ollama",
                    "ollama_model": "qwen2.5:7b",
                },
            },
            "failures": {},
            "model": "qwen2.5:7b",
            "model_source": provider,
            "provider_summary": {
                "ollama_success_count": 1,
                "openai_fallback_count": 0,
                "openai_fallback_success_count": 0,
                "ollama_failed_count": 0,
                "ollama_low_confidence_count": 0,
                "ollama_json_invalid_count": 0,
            },
        }

    monkeypatch.setattr(recipe_extract_service, "menu_inference_batches", fake_menu_inference_batches)
    monkeypatch.setattr(
        "PushShoppingList.services.ollama_service.infer_menu_item_recipe_batch_with_ollama_support",
        fake_ollama_batch,
    )
    monkeypatch.setattr(recipe_routes, "add_items", lambda ingredients: None)
    monkeypatch.setattr(recipe_routes, "save_ingredients_for_recipe", lambda url, ingredients, result: saved_urls.append(url))
    monkeypatch.setattr(recipe_routes, "save_recipe_url_name", lambda url, name: None)
    monkeypatch.setattr(
        "PushShoppingList.services.recipe_ingredient_service.save_ingredients_for_recipes",
        lambda records: saved_urls.extend(record["url"] for record in records),
    )
    monkeypatch.setattr("PushShoppingList.services.recipe_url_service.save_recipe_url_names", lambda records: None)
    monkeypatch.setattr(recipe_routes, "record_recipe_import_activity", lambda *args, **kwargs: None)
    monkeypatch.setattr(cookbook_service, "cookbook_recipe_assignment_for_url", lambda url: {
        "cookbook_id": "cb1",
        "cookbook_name": "Dinner",
    })
    monkeypatch.setattr("PushShoppingList.services.recipe_url_service.add_recipe_urls", lambda urls: None)
    monkeypatch.setattr("PushShoppingList.scripts.sort_ingredients.main", lambda: None)
    monkeypatch.setattr(
        recipe_routes,
        "apply_imported_recipe_category_routine",
        lambda url, result, assignment, trigger_source="": {"ok": True, "status": "updated"},
    )
    monkeypatch.setattr(
        recipe_routes,
        "ensure_menu_recipe_serving_basis_estimate",
        successful_menu_serving_basis,
    )

    input_recipe_urls = recipe_urls + [recipe_urls[0]]
    job = job_service.create_job(
        "menu-generate-recipes",
        input_payload={
            "recipe_urls": input_recipe_urls,
            "menu_enrichment_mode": "full",
            "ollama_support": True,
            "run_deferred_heavy_tasks": False,
        },
        user_id="owner",
        total_items=len(input_recipe_urls),
    )

    finished = job_tasks.run_menu_generate_recipes_job(job["id"], job["input_payload"])

    assert finished["status"] == "completed"
    assert batch_kwargs == [{"min_items": 1, "max_items": 1, "target_chars": 100000}]
    assert batch_lengths == [1, 1]
    assert providers == ["ollama_only", "ollama_only"]
    assert set(started_item_ids) == {"item-1", "item-2"}
    assert saved_urls == recipe_urls
    assert finished["result_payload"]["model_used"] == "qwen2.5:7b"
    assert finished["result_payload"]["model_source"] == "ollama_only"
    assert finished["result_payload"]["provider_label"] == "Ollama only"
    assert finished["result_payload"]["recipe_batch_size"] == 1
    assert finished["result_payload"]["batch_workers"] == 2
    assert finished["result_payload"]["openai_fallback_count"] == 0
    assert finished["result_payload"]["openai_fallback_summary"] == "OpenAI fallback count: 0"
    assert finished["result_payload"]["batch_rate_limited_processor"] is False
    assert finished["result_payload"]["completed_items"] == 2
    assert finished["result_payload"]["saving_items"] == 2


def test_menu_generate_ollama_job_fails_fast_when_ollama_is_offline(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)

    monkeypatch.setattr(
        "PushShoppingList.services.ollama_service.ollama_readiness",
        lambda base_url="", timeout_seconds=3: {
            "ok": False,
            "base_url": "http://localhost:11434",
            "error_code": "OLLAMA_CONNECTION_FAILED",
            "error": "Ollama is not reachable at http://localhost:11434. Start Ollama or change OLLAMA_BASE_URL.",
            "technical_message": "connection refused",
        },
    )
    monkeypatch.setattr(
        recipe_routes,
        "load_editable_recipe",
        lambda url: (_ for _ in ()).throw(AssertionError("Ollama readiness should run before loading stubs")),
    )

    job = job_service.create_job(
        "menu-generate-recipes",
        input_payload={
            "recipe_urls": [
                "https://example.com/menu?menu_item=1",
                "https://example.com/menu?menu_item=2",
            ],
            "menu_enrichment_mode": "full",
            "ollama_support": True,
        },
        user_id="owner",
        total_items=2,
    )

    finished = job_tasks.run_menu_generate_recipes_job(job["id"], job["input_payload"])

    assert finished["status"] == "failed"
    assert "Ollama is not reachable at http://localhost:11434" in finished["error_message"]
    assert finished["result_payload"]["ollama_ready"] is False
    assert finished["result_payload"]["ollama_error_code"] == "OLLAMA_CONNECTION_FAILED"
    assert finished["result_payload"]["failed_items"] == 0
    assert finished["result_payload"]["completed_items"] == 0


def test_menu_recipe_batch_dispatch_limiter_waits_for_request_capacity():
    current_time = [0.0]
    sleep_calls = []

    def fake_sleep(seconds):
        sleep_calls.append(seconds)
        current_time[0] += seconds

    limiter = job_tasks.MenuRecipeBatchDispatchLimiter(
        max_requests_per_minute=1,
        max_tokens_per_minute=0,
        clock=lambda: current_time[0],
        sleep_func=fake_sleep,
        window_seconds=1.0,
    )

    assert limiter.acquire_or_sleep(estimated_tokens=100, can_sleep=False) is True
    assert limiter.acquire_or_sleep(estimated_tokens=100, can_sleep=False) is False
    assert limiter.acquire_or_sleep(estimated_tokens=100, can_sleep=True) is True

    assert sleep_calls
    assert sum(sleep_calls) >= 1.0
    assert limiter.summary_payload()["batch_dispatch_wait_seconds"] >= 1.0
    assert limiter.summary_payload()["batch_dispatch_wait_events"] == 1


def test_menu_recipe_batch_dispatch_limiter_waits_for_token_capacity():
    current_time = [0.0]
    sleep_calls = []

    def fake_sleep(seconds):
        sleep_calls.append(seconds)
        current_time[0] += seconds

    limiter = job_tasks.MenuRecipeBatchDispatchLimiter(
        max_requests_per_minute=0,
        max_tokens_per_minute=100,
        clock=lambda: current_time[0],
        sleep_func=fake_sleep,
        window_seconds=1.0,
    )

    assert limiter.acquire_or_sleep(estimated_tokens=80, can_sleep=False) is True
    assert limiter.acquire_or_sleep(estimated_tokens=30, can_sleep=False) is False
    assert limiter.acquire_or_sleep(estimated_tokens=30, can_sleep=True) is True

    assert sleep_calls
    assert limiter.summary_payload()["batch_dispatch_wait_events"] == 1


def test_menu_generate_job_bulk_saves_predicted_recipes_with_throttled_progress(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    monkeypatch.setenv("MENU_SAVE_PROGRESS_EVERY", "10")
    recipe_urls = [
        f"https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902&menu_item=item-{index}"
        for index in range(12)
    ]
    stubs = {
        url: {
            "source_url": url,
            "recipe_title": f"Menu Item {index + 1}",
            "display_name": f"Menu Item {index + 1}",
            "needs_ai_recipe": True,
            "recipe_status": "stub",
            "menu_item_id": f"item-{index}",
            "cookbook_id": "cb1",
            "cookbook_name": "Dinner",
        }
        for index, url in enumerate(recipe_urls)
    }
    progress_updates = []
    saved_url_batches = []
    real_update_progress = job_tasks.update_job_progress

    def recording_update_progress(*args, **kwargs):
        progress_updates.append(kwargs)
        return real_update_progress(*args, **kwargs)

    monkeypatch.setattr(job_tasks, "update_job_progress", recording_update_progress)
    monkeypatch.setattr(recipe_routes, "load_editable_recipe", lambda url: {"recipe": stubs[url]})
    monkeypatch.setattr(
        recipe_extract_service,
        "menu_batch_item_from_stub",
        lambda url, loaded_stub, index: {
            "menu_item_id": loaded_stub["menu_item_id"],
            "item_name": loaded_stub["recipe_title"],
            "menu_section": "Entrees",
        },
    )
    monkeypatch.setattr(recipe_extract_service, "menu_inference_batches", lambda entries: [entries])
    monkeypatch.setattr(
        recipe_extract_service,
        "infer_menu_item_recipe_batch",
        lambda batch, user_id=None: {
            "ok": True,
            "items": {
                entry["menu_item"]["menu_item_id"]: {
                    "predicted_ingredients": [f"ingredient {index + 1}"],
                    "predicted_instructions": ["Cook and serve."],
                }
                for index, entry in enumerate(batch)
            },
            "model": "gpt-test",
            "model_source": "test",
        },
    )
    monkeypatch.setattr(recipe_routes, "add_items", lambda ingredients: None)
    monkeypatch.setattr(
        "PushShoppingList.services.recipe_ingredient_service.save_ingredients_for_recipes",
        lambda records: saved_url_batches.append([record["url"] for record in records]),
    )
    monkeypatch.setattr("PushShoppingList.services.recipe_url_service.save_recipe_url_names", lambda records: None)
    monkeypatch.setattr("PushShoppingList.services.recipe_url_service.add_recipe_urls", lambda urls: None)
    monkeypatch.setattr("PushShoppingList.scripts.sort_ingredients.main", lambda: None)
    monkeypatch.setattr(recipe_routes, "record_recipe_import_activity", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        cookbook_service,
        "cookbook_recipe_assignment_for_url",
        lambda url: {"cookbook_id": "cb1", "cookbook_name": "Dinner"},
    )
    monkeypatch.setattr(recipe_routes, "ensure_menu_recipe_serving_basis_estimate", successful_menu_serving_basis)
    monkeypatch.setattr(
        recipe_routes,
        "apply_imported_recipe_category_routine",
        lambda url, result, assignment, trigger_source="": {"ok": True, "status": "updated"},
    )

    job = job_service.create_job(
        "menu-generate-recipes",
        input_payload={
            "recipe_urls": recipe_urls,
            "menu_enrichment_mode": "full",
            "run_deferred_heavy_tasks": False,
        },
        user_id="owner",
        total_items=len(recipe_urls),
    )

    finished = job_tasks.run_menu_generate_recipes_job(job["id"], job["input_payload"])

    save_updates = [
        update for update in progress_updates
        if (update.get("result_payload") or {}).get("stage") == "Saving predicted recipes"
    ]
    nutrition_updates = [
        update for update in progress_updates
        if (update.get("result_payload") or {}).get("stage") == "Estimating per serving basis"
    ]
    category_updates = [
        update for update in progress_updates
        if (update.get("result_payload") or {}).get("stage") == "Generating categories"
    ]
    assert finished["status"] == "completed"
    assert finished["result_payload"]["created_count"] == len(recipe_urls)
    assert saved_url_batches == [recipe_urls]
    assert len(save_updates) < len(recipe_urls)
    assert save_updates[-1]["result_payload"]["save_progress_every"] == 10
    assert len(nutrition_updates) < len(recipe_urls)
    assert len(category_updates) < len(recipe_urls)
    assert nutrition_updates[-1]["result_payload"]["followup_progress_every"] == 10
    assert category_updates[-1]["result_payload"]["followup_progress_every"] == 10


def test_menu_generate_fast_mode_batches_256_items_by_6_and_skips_heavy_work(monkeypatch, tmp_path, capsys):
    configure_job_paths(monkeypatch, tmp_path)
    monkeypatch.setattr(recipe_edit_service, "OUTPUT_FOLDER", recipe_extract_service.OUTPUT_FOLDER)
    monkeypatch.delenv("MENU_RECIPE_FAST_BATCH_SIZE", raising=False)
    monkeypatch.delenv("MENU_RECIPE_FAST_BATCH_TARGET_CHARS", raising=False)
    monkeypatch.setenv("MENU_ITEM_BATCH_INFERENCE_WORKERS", "1")
    monkeypatch.setattr(recipe_extract_service, "model_snapshot_for_env", lambda env_var: None)
    monkeypatch.setattr(
        recipe_extract_service,
        "model_value_for_env",
        lambda env_var, default_model=None: (default_model, "default"),
    )
    recipe_urls = [
        f"https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902&menu_item=item-{index}"
        for index in range(256)
    ]
    stubs = {
        url: {
            "source_url": url,
            "recipe_title": f"Menu Item {index}",
            "display_name": f"Menu Item {index}",
            "needs_ai_recipe": True,
            "recipe_status": "stub",
            "menu_item_id": f"item-{index}",
            "cookbook_id": "cb1",
            "cookbook_name": "Dinner",
        }
        for index, url in enumerate(recipe_urls)
    }
    batch_lengths = []
    allow_fallback_values = []
    model_values = []

    for url, stub in stubs.items():
        recipe_extract_service.save_extracted_recipe_json(url, stub)

    monkeypatch.setattr(
        recipe_routes,
        "load_editable_recipe",
        lambda url: pytest.fail("fast mode should read raw menu stubs without editor/PDF hydration"),
    )
    monkeypatch.setattr(
        recipe_extract_service,
        "menu_batch_item_from_stub",
        lambda url, loaded_stub, index: {
            "menu_item_id": loaded_stub["menu_item_id"],
            "item_name": loaded_stub["recipe_title"],
            "menu_section": "Entrees",
            "recipe_url": url,
        },
    )

    def fake_infer_batch(batch, user_id=None, model_resolution=None, allow_fallback=True, cancellation_check=None):
        batch_lengths.append(len(batch))
        allow_fallback_values.append(allow_fallback)
        model_values.append(getattr(model_resolution, "model", ""))
        return {
            "ok": True,
            "items": {
                entry["menu_item"]["menu_item_id"]: {
                    "predicted_ingredients": [{"ingredient": "test ingredient"}],
                    "predicted_instructions": [{"instruction": "Cook briefly."}],
                    "predicted_equipment": [{"name": "Skillet"}],
                    "servings": 2,
                    "prep_time": "10 min",
                    "cook_time": "10 min",
                    "total_time": "20 min",
                    "difficulty_level": "easy",
                    "confidence": 0.7,
                }
                for entry in batch
            },
            "failures": {},
            "model": "gpt-test",
            "model_source": "test",
        }

    monkeypatch.setattr(recipe_extract_service, "infer_menu_item_recipe_batch", fake_infer_batch)
    monkeypatch.setattr(
        recipe_extract_service,
        "save_menu_batch_inference_results",
        lambda results: [
            {
                "ok": True,
                "recipe_url": result.get("recipe_url"),
                "recipe_name": result.get("recipe_title"),
                "json_path": "skipped-in-test",
                "result": result,
            }
            for result in results
        ],
    )
    monkeypatch.setattr(recipe_routes, "add_items", lambda ingredients: None)
    monkeypatch.setattr("PushShoppingList.services.recipe_ingredient_service.save_ingredients_for_recipes", lambda records: None)
    monkeypatch.setattr("PushShoppingList.services.recipe_url_service.save_recipe_url_names", lambda records: None)
    monkeypatch.setattr("PushShoppingList.services.recipe_url_service.add_recipe_urls", lambda urls: None)
    monkeypatch.setattr("PushShoppingList.scripts.sort_ingredients.main", lambda: None)
    monkeypatch.setattr(recipe_routes, "record_recipe_import_activity", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        recipe_routes,
        "ensure_menu_recipe_serving_basis_estimate",
        lambda *args, **kwargs: pytest.fail("fast mode should not generate nutrition"),
    )
    monkeypatch.setattr(
        recipe_routes,
        "apply_imported_recipe_category_routine",
        lambda *args, **kwargs: pytest.fail("fast mode should not generate categories"),
    )

    job = job_service.create_job(
        "menu-generate-recipes",
        input_payload={"recipe_urls": recipe_urls},
        user_id="owner",
        total_items=len(recipe_urls),
    )

    finished = job_tasks.run_menu_generate_recipes_job(job["id"], job["input_payload"])
    output = capsys.readouterr().out

    assert finished["status"] == "completed"
    assert batch_lengths == ([6] * 42) + [4]
    assert allow_fallback_values == [False] * 43
    assert model_values == ["gpt-4o-mini"] * 43
    assert finished["result_payload"]["menu_enrichment_mode"] == "fast"
    assert finished["result_payload"]["recipe_batch_size"] == 6
    assert finished["result_payload"]["batch_rate_limited_processor"] is True
    assert "batch_dispatch_wait_seconds" in finished["result_payload"]
    assert finished["result_payload"]["model_used"] == "gpt-4o-mini"
    assert finished["result_payload"]["model_env_var"] == "OPENAI_MENU_FAST_RECIPE_MODEL"
    assert finished["result_payload"]["nutrition_completed"] == 0
    assert finished["result_payload"]["category_success_count"] == 0
    assert finished["result_payload"]["pdfs_completed"] == 0
    assert finished["result_payload"]["enrichment_deferred"] is False
    assert "[Menu Enrichment] job_id=" in output
    assert "stage=load_menu_stubs" in output
    assert "stage=prepare_ai_input_batches" in output
    assert "stage=openai_batch" in output
    assert "stage=validate_item_id_mapping" in output
    assert "stage=write_recipe_json" in output
    assert "stage=update_indexes" in output
    assert "stage=complete" in output


def test_menu_import_does_not_auto_queue_recipe_generation_by_default(monkeypatch, tmp_path, capsys):
    configure_job_paths(monkeypatch, tmp_path)
    monkeypatch.delenv("IMPORT_MENU_URL_AUTO_ENRICH", raising=False)
    menu_url = "https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902"
    recipe_urls = [
        f"{menu_url}&menu_item=menu-item-1-Spring_Roll",
        f"{menu_url}&menu_item=menu-item-2-Crab_Wonton_5",
    ]
    job = job_service.create_job(
        "menu-import",
        input_payload={"urls": [menu_url], "extraction_mode": "menu_extract"},
        user_id="owner",
        total_items=1,
        queue_name="ai-pantry-menu",
    )
    job_service.update_job(job["id"], status="running", started_at=job_service.now_iso())
    observed_source_statuses = []
    extract_calls = []

    def fake_extract_menu_stubs(*args, **kwargs):
        extract_calls.append(kwargs)
        return {"ok": True}

    monkeypatch.setattr(recipe_routes, "extract_menu_stubs_from_url", fake_extract_menu_stubs)
    monkeypatch.setattr(
        recipe_routes,
        "commit_menu_import_result",
        lambda *args, **kwargs: {
            "ok": True,
            "created_urls": recipe_urls,
            "stubs_created": len(recipe_urls),
            "item_records_unpacked": len(recipe_urls),
            "menu_items_found": len(recipe_urls),
            "menu_sections_found": 1,
            "menu_source_url": menu_url,
            "menu_source_pdf_status": "ready",
            "menu_source_pdf_path": "velasiancuisine_com_rs_menu_home_action_resInput_RES4902.pdf",
            "menu_source_cloudflare_pdf_url": "https://cdn.example/menu.pdf",
        },
    )
    monkeypatch.setattr("PushShoppingList.scripts.sort_ingredients.main", lambda: None)

    def fake_enqueue_followup(job_type, payload, total_items=0):
        observed_source_statuses.append((job_type, payload, total_items))
        pytest.fail("Import Menu URL should not auto-queue recipe generation by default")

    monkeypatch.setattr(job_tasks, "enqueue_followup_job", fake_enqueue_followup)

    finished = job_tasks.run_import_urls_job(job["id"], job["input_payload"], menu_extract=True)
    output = capsys.readouterr().out

    assert observed_source_statuses == []
    assert finished["status"] == "completed"
    assert finished["current_step"] == "Import complete"
    assert extract_calls[0]["create_source_pdf"] is False
    assert finished["result_payload"]["auto_enrich"] is False
    assert finished["result_payload"]["recipe_inference_job_id"] == ""
    assert finished["result_payload"]["background_enrichment_status"] == "not_started"
    assert "manual enrichment later" in finished["result_payload"]["summary_message"]
    assert "[Import Menu URL] stage=start" in output
    assert "[Import Menu URL] stage=save_basic_items" in output
    assert "[Import Menu URL] stage=complete" in output


def test_menu_import_auto_enrich_env_queues_recipe_generation_after_source_completed(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    monkeypatch.setenv("IMPORT_MENU_URL_AUTO_ENRICH", "true")
    menu_url = "https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902"
    recipe_urls = [
        f"{menu_url}&menu_item=menu-item-1-Spring_Roll",
        f"{menu_url}&menu_item=menu-item-2-Crab_Wonton_5",
    ]
    job = job_service.create_job(
        "menu-import",
        input_payload={"urls": [menu_url], "extraction_mode": "menu_extract"},
        user_id="owner",
        total_items=1,
        queue_name="ai-pantry-menu",
    )
    job_service.update_job(job["id"], status="running", started_at=job_service.now_iso())
    observed_source_statuses = []
    extract_calls = []

    def fake_extract_menu_stubs(*args, **kwargs):
        extract_calls.append(kwargs)
        return {"ok": True}

    monkeypatch.setattr(recipe_routes, "extract_menu_stubs_from_url", fake_extract_menu_stubs)
    monkeypatch.setattr(
        recipe_routes,
        "commit_menu_import_result",
        lambda *args, **kwargs: {
            "ok": True,
            "created_urls": recipe_urls,
            "stubs_created": len(recipe_urls),
            "item_records_unpacked": len(recipe_urls),
            "menu_items_found": len(recipe_urls),
            "menu_sections_found": 1,
            "menu_source_url": menu_url,
        },
    )
    monkeypatch.setattr("PushShoppingList.scripts.sort_ingredients.main", lambda: None)

    def fake_enqueue_followup(job_type, payload, total_items=0):
        observed_source_statuses.append(job_service.get_job(payload["source_job_id"])["status"])
        return {"queued": True, "job_id": "followup-job", "queue": {"mode": "test"}}

    monkeypatch.setattr(job_tasks, "enqueue_followup_job", fake_enqueue_followup)

    finished = job_tasks.run_import_urls_job(job["id"], job["input_payload"], menu_extract=True)

    assert observed_source_statuses == ["completed"]
    assert finished["status"] == "completed"
    assert extract_calls[0]["create_source_pdf"] is False
    assert finished["result_payload"]["auto_enrich"] is True
    assert finished["result_payload"]["recipe_inference_job_id"] == "followup-job"
    assert finished["result_payload"]["recipe_inference_job"]["queued"] is True
    assert finished["result_payload"]["background_enrichment_status"] == "queued"
    assert "queued for background enrichment" in finished["result_payload"]["summary_message"]


def test_menu_deferred_heavy_task_route_uses_recipe_item_sources(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    recipe_url = "https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902&menu_item=spring-roll"
    monkeypatch.setattr(
        job_routes,
        "enqueue_job",
        lambda job_id, **kwargs: {"ok": True, "mode": "test", "job_id": job_id, **kwargs},
    )
    app = create_app()
    app.config.update(TESTING=True)

    with app.test_client() as client:
        with client.session_transaction() as session:
            session["user_id"] = "owner"

        response = client.post(
            "/api/jobs/menu-deferred-heavy-tasks",
            json={"recipe_urls": [recipe_url]},
            headers={"X-Requested-With": "fetch"},
        )
        data = response.get_json()

    assert response.status_code == 202
    assert data["job"]["job_type"] == "menu-deferred-heavy-tasks"
    assert data["job"]["queue_name"] == "ai-pantry-light"
    assert data["job"]["model_env_var"] == "OPENAI_NUTRITION_MODEL"
    assert data["job"]["source_items"][0]["label"] == "Spring Roll"
    assert data["job"]["source_items"][0]["detail"] == "menu item"
    assert data["job"]["source_items"][0]["recipe_url"] == recipe_url


def test_cookbook_infer_missing_details_route_queues_full_routine(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    recipe_url = "menu-item://dinner/spring-roll"
    monkeypatch.setattr(
        job_routes,
        "enqueue_job",
        lambda job_id, **kwargs: {"ok": True, "mode": "test", "job_id": job_id, **kwargs},
    )
    monkeypatch.setattr(
        cookbook_item_inference_service,
        "recipe_context_from_cookbook",
        lambda cookbook_id: {
            "id": cookbook_id,
            "name": "Dinner",
            "recipes": [{"url": recipe_url, "name": "Spring Roll"}],
        },
    )
    monkeypatch.setattr(
        cookbook_item_inference_service,
        "resolve_cookbook_item_model",
        lambda: ("gpt-cookbook-test", "test"),
    )
    app = create_app()
    app.config.update(TESTING=True)

    with app.test_client() as client:
        with client.session_transaction() as session:
            session["user_id"] = "owner"

        response = client.post(
            "/api/jobs/cookbook-infer-missing-details",
            json={"cookbook_id": "dinner", "overwrite_ai_fields": True},
            headers={"X-Requested-With": "fetch"},
        )
        data = response.get_json()

    assert response.status_code == 202
    assert data["job"]["job_type"] == "cookbook-infer-missing-details"
    assert data["job"]["queue_name"] == "ai-pantry-light"
    assert data["job"]["model_env_var"] == "OPENAI_COOKBOOK_ITEM_MODEL"
    assert data["job"]["source_items"][0]["label"] == "Spring Roll"
    assert data["job"]["source_items"][0]["detail"] == "menu item"
    assert data["job"]["source_items"][0]["recipe_url"] == recipe_url


def test_cookbook_infer_missing_details_job_runs_estimate_and_decide_all(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    recipe_urls = ["menu-item://dinner/spring-roll", "menu-item://dinner/crab-wonton"]
    events = []

    monkeypatch.setattr(
        cookbook_item_inference_service,
        "recipe_context_from_cookbook",
        lambda cookbook_id: {
            "id": cookbook_id,
            "name": "Dinner",
            "recipes": [{"url": url, "name": url.rsplit("/", 1)[-1]} for url in recipe_urls],
        },
    )
    monkeypatch.setattr(
        cookbook_item_inference_service,
        "resolve_cookbook_item_model",
        lambda: ("gpt-cookbook-test", "test"),
    )
    progress_updates = []
    real_update_progress = job_tasks.update_job_progress

    def recording_update_progress(*args, **kwargs):
        progress_updates.append(kwargs)
        return real_update_progress(*args, **kwargs)

    monkeypatch.setattr(job_tasks, "update_job_progress", recording_update_progress)

    def fake_infer(cookbook_id, **kwargs):
        events.append(("infer", cookbook_id, kwargs.get("overwrite_ai_fields"), kwargs.get("preview_only")))
        progress_callback = kwargs.get("progress_callback")
        assert callable(progress_callback)
        progress_callback({
            "phase": "details",
            "event": "started",
            "recipe_url": recipe_urls[0],
            "recipe_name": "spring-roll",
            "index": 1,
            "total": 2,
        })
        return {
            "ok": True,
            "cookbook_id": cookbook_id,
            "cookbook_name": "Dinner",
            "total_found": 2,
            "updated": 2,
            "skipped": 0,
            "failed": 0,
            "results": [],
        }

    monkeypatch.setattr(cookbook_item_inference_service, "infer_missing_details_for_cookbook", fake_infer)
    monkeypatch.setattr(
        recipe_routes,
        "load_editable_recipe",
        lambda url: {"recipe": {"source_url": url, "recipe_title": url.rsplit("/", 1)[-1], "ingredients": [{"ingredient": "wrapper"}]}},
    )
    monkeypatch.setattr(recipe_routes, "_has_per_serving_estimate", lambda nutrition: False)

    def fake_estimate(recipe):
        events.append(("estimate", recipe["source_url"]))
        return {"ok": True, "nutrition": [{"key": "calories", "value": "100"}]}

    monkeypatch.setattr(recipe_routes, "estimate_recipe_nutrition", fake_estimate)
    monkeypatch.setattr(recipe_routes, "_menu_nutrition_inference_from_rows", lambda rows, model="": {"model": model})
    monkeypatch.setattr(recipe_routes, "save_editable_recipe", lambda url, recipe: {"ok": True})
    monkeypatch.setattr(
        cookbook_service,
        "cookbook_recipe_assignment_for_url",
        lambda url: {"cookbook_id": "dinner", "cookbook_name": "Dinner"},
    )

    def fake_category(url, recipe, assignment, trigger_source=""):
        events.append(("decide_all", url, trigger_source, assignment["cookbook_id"]))
        return {"ok": True, "categories": {"meal_type": "Dinner"}}

    monkeypatch.setattr(recipe_routes, "apply_imported_recipe_category_routine", fake_category)

    job = job_service.create_job(
        "cookbook-infer-missing-details",
        input_payload={"cookbook_id": "dinner", "overwrite_ai_fields": True},
        user_id="owner",
        total_items=2,
    )

    finished = job_tasks.run_cookbook_infer_missing_details_job(job["id"], job["input_payload"])

    assert finished["status"] == "completed"
    assert events == [
        ("infer", "dinner", True, False),
        ("estimate", recipe_urls[0]),
        ("estimate", recipe_urls[1]),
        ("decide_all", recipe_urls[0], "cookbook_infer:all", "dinner"),
        ("decide_all", recipe_urls[1], "cookbook_infer:all", "dinner"),
    ]
    assert finished["result_payload"]["nutrition_completed"] == 2
    assert finished["result_payload"]["categories_completed"] == 2
    detail_payloads = [
        update.get("result_payload", {})
        for update in progress_updates
        if isinstance(update.get("result_payload"), dict)
    ]
    assert any(
        payload.get("current_recipe_stage") == "details"
        and "spring-roll" in payload.get("current_recipe_detail", "")
        for payload in detail_payloads
    )
    assert any(
        payload.get("current_recipe_stage") == "nutrition"
        and "crab-wonton" in payload.get("current_recipe_detail", "")
        for payload in detail_payloads
    )
    assert any(
        payload.get("current_recipe_stage") == "categories"
        and "crab-wonton" in payload.get("current_recipe_detail", "")
        for payload in detail_payloads
    )


def test_cancelled_job_cannot_be_revived_by_worker_updates(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    job = job_service.create_job(
        "menu-import",
        input_payload={"urls": ["https://example.com/menu"]},
        user_id="owner",
        total_items=1,
    )

    cancelled = job_service.cancel_job(job["id"])
    assert cancelled["status"] == "cancelled"

    progress = job_service.update_job_progress(
        job["id"],
        current_step="Inferring recipes with gpt-5.5 via OPENAI_MENU_MODEL (1/266)",
        progress_percent=35,
        completed_items=1,
        total_items=266,
    )
    completed = job_service.complete_job(job["id"], result_payload={"ok": True})
    failed = job_service.fail_job(job["id"], "Should not overwrite cancellation.")

    assert progress["status"] == "cancelled"
    assert completed["status"] == "cancelled"
    assert failed["status"] == "cancelled"
    assert job_service.get_job(job["id"])["current_step"] == "Cancelled"


def test_running_job_cancel_is_request_until_worker_confirms(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    job = job_service.create_job(
        "menu-generate-recipes",
        input_payload={"recipe_urls": ["https://example.com/menu?menu_item=1"]},
        user_id="owner",
        total_items=1,
    )
    job_service.update_job(job["id"], status="running", started_at=job_service.now_iso())

    requested = job_service.cancel_job(job["id"])
    progress = job_service.update_job_progress(
        job["id"],
        current_step="This should not overwrite cancel requested.",
        progress_percent=75,
    )
    confirmed = job_service.cancel_job(job["id"], "Cancelled")

    assert requested["status"] == "cancel_requested"
    assert requested["current_step"] == "Cancel requested..."
    assert progress["status"] == "cancel_requested"
    assert progress["current_step"] == "Cancel requested..."
    assert confirmed["status"] == "cancelled"
    assert confirmed["current_step"] == "Cancelled"


def test_cancel_requested_job_duration_freezes_at_cancel_request():
    details = job_service.job_duration_details(
        {
            "status": "cancel_requested",
            "created_at": "2026-06-20T00:00:00+00:00",
            "started_at": "2026-06-20T00:01:00+00:00",
            "updated_at": "2026-06-20T00:05:00+00:00",
        },
        reference_time=job_service.parse_iso_datetime("2026-06-20T00:30:00+00:00"),
    )

    assert details["duration_seconds"] is None
    assert details["elapsed_seconds"] == 300
    assert details["runtime_seconds"] == 240
    assert details["queue_wait_seconds"] == 60


def test_menu_generate_cancel_checkpoint_confirms_cancelled(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    job = job_service.create_job(
        "menu-generate-recipes",
        input_payload={"recipe_urls": ["https://example.com/menu?menu_item=1"]},
        user_id="owner",
        total_items=1,
    )
    job_service.update_job(job["id"], status="running", started_at=job_service.now_iso())
    job_service.cancel_job(job["id"])

    with pytest.raises(job_tasks.JobCancelled):
        job_tasks.raise_if_job_cancelled(
            job["id"],
            task="menu_enrichment",
            stage="save_predicted_recipe_loop",
            batch="1/1",
        )

    refreshed = job_service.get_job(job["id"])
    assert refreshed["status"] == "cancelled"
    assert refreshed["current_step"] == "Cancelled"
    assert refreshed["finished_at"]


def test_menu_generate_cancel_uses_non_waiting_batch_executor_shutdown():
    source = (ROOT / "PushShoppingList/services/job_tasks.py").read_text(encoding="utf-8")
    start = source.index('thread_name_prefix="menu-recipe-batch"')
    end = source.index('raise_if_menu_enrichment_cancelled(batch_stage("after_openai_batches"))')
    batch_executor_block = source[start:end]

    assert "executor.shutdown(wait=False, cancel_futures=True)" in batch_executor_block
    assert "with ThreadPoolExecutor(" not in batch_executor_block


def test_cancelled_menu_generate_job_does_not_start_openai(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    recipe_url = "https://example.com/menu?menu_item=pad-thai"
    job = job_service.create_job(
        "menu-generate-recipes",
        input_payload={"recipe_urls": [recipe_url]},
        user_id="owner",
        total_items=1,
    )
    job_service.cancel_job(job["id"])

    monkeypatch.setattr(
        recipe_extract_service,
        "infer_menu_item_recipe_batch",
        lambda *args, **kwargs: pytest.fail("cancelled jobs should not call OpenAI"),
    )

    finished = job_tasks.run_job_task(job["id"])

    assert finished["status"] == "cancelled"


def test_menu_generate_cancel_before_deferred_followup_does_not_enqueue(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    recipe_url = "https://www.velasiancuisine.com/rs/menu_home.action?resInput=RES4902&menu_item=pad-thai"
    stub = {
        "source_url": recipe_url,
        "recipe_title": "Pad Thai",
        "display_name": "Pad Thai",
        "needs_ai_recipe": True,
        "recipe_status": "stub",
        "menu_item_id": "pad-thai",
        "cookbook_id": "cb1",
        "cookbook_name": "Dinner",
    }
    enqueued = []

    monkeypatch.setattr(recipe_routes, "load_editable_recipe", lambda url: {"recipe": stub})
    monkeypatch.setattr(
        recipe_extract_service,
        "menu_batch_item_from_stub",
        lambda url, loaded_stub, index: {
            "menu_item_id": loaded_stub["menu_item_id"],
            "item_name": loaded_stub["recipe_title"],
            "menu_section": "Entrees",
            "recipe_url": url,
        },
    )
    monkeypatch.setattr(
        recipe_extract_service,
        "infer_menu_item_recipe_batch",
        lambda batch, **kwargs: {
            "ok": True,
            "items": {
                "pad-thai": {
                    "predicted_ingredients": [{"ingredient": "rice noodles"}],
                    "predicted_instructions": [{"instruction": "Stir fry."}],
                    "predicted_equipment": [{"name": "Wok"}],
                    "servings": 2,
                    "prep_time": "10 min",
                    "cook_time": "10 min",
                    "total_time": "20 min",
                    "difficulty_level": "easy",
                    "confidence": 0.8,
                }
            },
            "failures": {},
            "model": "gpt-test",
            "model_source": "test",
        },
    )
    monkeypatch.setattr(
        recipe_extract_service,
        "save_menu_batch_inference_results",
        lambda results, cancellation_check=None: [
            {
                "ok": True,
                "recipe_url": result.get("recipe_url"),
                "recipe_name": result.get("recipe_title"),
                "json_path": "skipped-in-test",
                "result": result,
            }
            for result in results
        ],
    )
    monkeypatch.setattr(recipe_routes, "add_items", lambda ingredients: None)
    monkeypatch.setattr("PushShoppingList.services.recipe_ingredient_service.save_ingredients_for_recipes", lambda records: None)
    monkeypatch.setattr("PushShoppingList.services.recipe_url_service.save_recipe_url_names", lambda records: None)
    monkeypatch.setattr("PushShoppingList.services.recipe_url_service.add_recipe_urls", lambda urls: None)
    monkeypatch.setattr("PushShoppingList.scripts.sort_ingredients.main", lambda: None)
    monkeypatch.setattr(recipe_routes, "record_recipe_import_activity", lambda *args, **kwargs: None)
    monkeypatch.setattr(job_tasks, "enqueue_followup_job", lambda *args, **kwargs: enqueued.append((args, kwargs)))

    def cancel_before_defer(payload, total):
        job_service.cancel_job(active_job["id"])
        return True

    monkeypatch.setattr(job_tasks, "menu_deferred_enrichment_enabled", cancel_before_defer)
    active_job = job_service.create_job(
        "menu-generate-recipes",
        input_payload={
            "recipe_urls": [recipe_url],
            "menu_enrichment_mode": "full",
            "defer_enrichment": True,
        },
        user_id="owner",
        total_items=1,
    )

    finished = job_tasks.run_job_task(active_job["id"])

    assert finished["status"] == "cancelled"
    assert enqueued == []


def test_menu_item_inference_bubbles_job_cancellation(monkeypatch, tmp_path):
    class JobCancelled(Exception):
        pass

    monkeypatch.setattr(recipe_extract_service, "RAW_FOLDER", tmp_path)

    def cancellation_check():
        raise JobCancelled()

    with pytest.raises(JobCancelled):
        recipe_extract_service.build_menu_extract_result_from_items(
            "https://example.com/menu",
            [
                {
                    "section_name": "Entrees",
                    "items": [{"item_name": "Test Noodles", "menu_section": "Entrees"}],
                }
            ],
            cancellation_check=cancellation_check,
        )


def test_legacy_partial_guest_cleanup_fails_closed(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    guest_root = tmp_path / "guests" / "guest-1"
    guest_root.mkdir(parents=True)
    job = job_service.create_job(
        "menu-import",
        input_payload={"urls": ["https://example.com/menu"]},
        guest_session_id="guest-1",
        total_items=1,
    )

    assert job_service.get_job(job["id"])

    with pytest.raises(guest_session_service.GuestSessionStorageError):
        guest_session_service.delete_guest_temporary_data("guest-1")

    assert job_service.get_job(job["id"]) is not None
    assert guest_root.exists()


def test_queue_routing_by_job_type_and_payload():
    assert job_queue_service.queue_name_for_job("menu-import", {}) == "ai-pantry-menu"
    assert job_queue_service.queue_name_for_job("recipe-import", {}) == "ai-pantry-recipe"
    assert job_queue_service.queue_name_for_job("product-matching", {}) == "ai-pantry-product"
    assert job_queue_service.queue_name_for_job("recipe-category-decision", {}) == "ai-pantry-light"
    assert job_queue_service.queue_name_for_job("menu-deferred-heavy-tasks", {}) == "ai-pantry-light"
    assert job_service.job_limit_key("menu-deferred-heavy-tasks", {}) == "menu-heavy"
    assert job_queue_service.queue_name_for_job(
        "doc-photo-import",
        {"import_mode": "menu_extract"},
    ) == "ai-pantry-menu"
    assert job_queue_service.queue_name_for_job(
        "doc-photo-import",
        {"upload_mode": "image"},
    ) == "ai-pantry-media"


def test_job_queue_readiness_reports_missing_redis_dependency(monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("JOB_QUEUE_THREAD_FALLBACK", "1")
    monkeypatch.setattr(
        job_queue_service,
        "_package_installed",
        lambda module_name: False if module_name == "redis" else True,
    )

    readiness = job_queue_service.redis_queue_readiness(check_connection=True)

    assert readiness["redis_package_installed"] is False
    assert readiness["rq_package_installed"] is True
    assert readiness["redis_url_configured"] is False
    assert readiness["redis_connection_succeeded"] is False
    assert readiness["reason"] == "missing_redis_package"
    assert readiness["mode"] == "local/thread"


def test_menu_import_enqueues_to_rq_menu_queue_when_redis_ready(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    monkeypatch.delenv("JOB_QUEUE_MODE", raising=False)
    monkeypatch.setenv("REDIS_URL", "redis://example.test:6379/0")
    enqueued = {}

    class FakeQueue:
        def __init__(self, name, connection):
            enqueued["queue_name"] = name
            enqueued["connection"] = connection

        def enqueue(self, import_path, job_id, **kwargs):
            enqueued["import_path"] = import_path
            enqueued["job_id"] = job_id
            enqueued["kwargs"] = kwargs
            return type("FakeRQJob", (), {"id": "rq-job-1"})()

    monkeypatch.setattr(
        job_queue_service,
        "redis_queue_connection",
        lambda: ("redis-connection", FakeQueue),
    )

    job = job_service.create_job(
        "menu-import",
        input_payload={"urls": ["https://example.com/menu"]},
        user_id="owner",
    )

    result = job_queue_service.enqueue_job(job["id"])
    saved = job_service.get_job(job["id"])

    assert result["ok"] is True
    assert result["mode"] == "rq"
    assert result["queue_name"] == "ai-pantry-menu"
    assert result["rq_job_id"] == "rq-job-1"
    assert enqueued["queue_name"] == "ai-pantry-menu"
    assert enqueued["import_path"] == "PushShoppingList.workers.job_worker.run_job"
    assert enqueued["job_id"] == job["id"]
    assert saved["rq_job_id"] == "rq-job-1"


def test_thread_fallback_disabled_fails_job_when_redis_unavailable(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    monkeypatch.setenv("JOB_QUEUE_THREAD_FALLBACK", "0")
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")

    job = job_service.create_job(
        "recipe-import",
        input_payload={"urls": ["https://example.com/recipe"]},
        user_id="owner",
        queue_name="ai-pantry-recipe",
    )

    result = job_queue_service.enqueue_job(job["id"])
    failed = job_service.get_job(job["id"])

    assert result["ok"] is False
    assert result["queue_name"] == "ai-pantry-recipe"
    assert "Job queue is unavailable" in result["error"]
    assert failed["status"] == "failed"
    assert failed["current_step"] == "Queue unavailable"


def test_queued_limit_blocks_sixth_user_job(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    for index in range(5):
        job_service.create_job(
            "recipe-import",
            input_payload={"urls": [f"https://example.com/recipe-{index}"]},
            user_id="owner",
            queue_name="ai-pantry-recipe",
        )

    status = job_service.queued_limit_status(
        user_id="owner",
        job_type="recipe-import",
        input_payload={"urls": ["https://example.com/recipe-6"]},
    )

    assert status["ok"] is False
    assert status["limit"] == 5
    assert status["queued_count"] == 5


def test_worker_start_defers_when_user_active_limit_is_reached(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    running = job_service.create_job(
        "menu-import",
        input_payload={"urls": ["https://example.com/menu-a"], "extraction_mode": "menu_extract"},
        user_id="owner",
        queue_name="ai-pantry-menu",
    )
    job_service.update_job(running["id"], status="running", started_at=job_service.now_iso())
    queued = job_service.create_job(
        "menu-import",
        input_payload={"urls": ["https://example.com/menu-b"], "extraction_mode": "menu_extract"},
        user_id="owner",
        queue_name="ai-pantry-menu",
    )

    result = job_service.try_start_job(
        queued["id"],
        queue_name="ai-pantry-menu",
        model_used="gpt-5.5",
        model_source="env:OPENAI_MENU_MODEL",
        model_env_var_used="OPENAI_MENU_MODEL",
        worker_id="test-worker",
    )
    deferred = job_service.get_job(queued["id"])

    assert result["deferred"] is True
    assert result["started"] is False
    assert deferred["status"] == "queued"
    assert "Queued behind your active menu import" in deferred["current_step"]
    assert deferred["attempts"] == 1


def test_menu_generate_waits_for_source_menu_import_then_starts(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    source = job_service.create_job(
        "menu-import",
        input_payload={"urls": ["https://example.com/menu"], "extraction_mode": "menu_extract"},
        user_id="owner",
        queue_name="ai-pantry-menu",
    )
    job_service.update_job(source["id"], status="running", started_at=job_service.now_iso())
    queued = job_service.create_job(
        "menu-generate-recipes",
        input_payload={
            "recipe_urls": ["https://example.com/menu?menu_item=spring-roll"],
            "source_job_id": source["id"],
        },
        user_id="owner",
        queue_name="ai-pantry-menu",
    )

    waiting = job_service.try_start_job(queued["id"], queue_name="ai-pantry-menu")

    assert waiting["deferred"] is True
    assert waiting["defer_reason"] == "waiting_for_menu_import"
    assert waiting["source_job_id"] == source["id"]
    assert waiting["source_job_status"] == "running"

    job_service.complete_job(source["id"], result_payload={"ok": True})
    started = job_service.try_start_job(queued["id"], queue_name="ai-pantry-menu")

    assert started["started"] is True
    assert job_service.get_job(queued["id"])["status"] == "running"


def test_try_start_job_reports_running_lock_details(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    blockers = []
    for index in range(3):
        blocker = job_service.create_job(
            "menu-generate-recipes",
            input_payload={"recipe_urls": [f"https://example.com/menu?menu_item={index}"]},
            user_id="owner",
            queue_name="ai-pantry-menu",
        )
        job_service.update_job(blocker["id"], status="running", started_at=job_service.now_iso())
        blockers.append(blocker)
    queued = job_service.create_job(
        "menu-generate-recipes",
        input_payload={"recipe_urls": ["https://example.com/menu?menu_item=new"]},
        user_id="owner",
        queue_name="ai-pantry-menu",
    )

    result = job_service.try_start_job(queued["id"], queue_name="ai-pantry-menu")

    assert result["deferred"] is True
    assert result["defer_reason"] == "running_lock"
    assert result["lock_name"] == "menu-ai"
    assert result["lock_owner_job_id"] == blockers[0]["id"]
    assert isinstance(result["lock_age_seconds"], int)
    assert result["lock_stale"] is False


def test_try_start_job_cleans_stale_running_lock(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    blockers = []
    for index in range(3):
        blocker = job_service.create_job(
            "menu-generate-recipes",
            input_payload={"recipe_urls": [f"https://example.com/menu?menu_item={index}"]},
            user_id="owner",
            queue_name="ai-pantry-menu",
        )
        job_service.update_job(
            blocker["id"],
            status="running",
            started_at=job_service.now_iso(),
            completed_at=job_service.now_iso(),
        )
        blockers.append(blocker)
    queued = job_service.create_job(
        "menu-generate-recipes",
        input_payload={"recipe_urls": ["https://example.com/menu?menu_item=new"]},
        user_id="owner",
        queue_name="ai-pantry-menu",
    )

    result = job_service.try_start_job(queued["id"], queue_name="ai-pantry-menu")

    assert result["started"] is True
    assert job_service.get_job(queued["id"])["status"] == "running"
    assert job_service.get_job(blockers[0]["id"])["status"] == "failed"
    assert "Stale job lock cleared" in job_service.get_job(blockers[0]["id"])["current_step"]


def test_try_start_job_cleans_idle_menu_ai_lock_after_menu_timeout(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    monkeypatch.setenv("MENU_AI_LOCK_STALE_MINUTES", "1")
    real_now_iso = job_service.now_iso
    old_iso = (job_service.utc_now() - timedelta(minutes=2)).isoformat() + "Z"
    blockers = []

    monkeypatch.setattr(job_service, "now_iso", lambda: old_iso)
    for index in range(3):
        blocker = job_service.create_job(
            "menu-generate-recipes",
            input_payload={"recipe_urls": [f"https://example.com/menu?menu_item={index}"]},
            user_id="owner",
            queue_name="ai-pantry-menu",
        )
        job_service.update_job(
            blocker["id"],
            status="running",
            started_at=old_iso,
            worker_id="test-worker",
        )
        blockers.append(blocker)
    monkeypatch.setattr(job_service, "now_iso", real_now_iso)

    queued = job_service.create_job(
        "menu-generate-recipes",
        input_payload={"recipe_urls": ["https://example.com/menu?menu_item=new"]},
        user_id="owner",
        queue_name="ai-pantry-menu",
    )

    result = job_service.try_start_job(queued["id"], queue_name="ai-pantry-menu")

    assert result["started"] is True
    assert job_service.get_job(queued["id"])["status"] == "running"
    assert all(job_service.get_job(blocker["id"])["status"] == "failed" for blocker in blockers)


def test_menu_generate_defer_limit_exceeded(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    monkeypatch.setenv("MENU_GENERATE_RECIPES_MAX_DEFER_ATTEMPTS", "1")
    source = job_service.create_job(
        "menu-import",
        input_payload={"urls": ["https://example.com/menu"], "extraction_mode": "menu_extract"},
        user_id="owner",
        queue_name="ai-pantry-menu",
    )
    job_service.update_job(source["id"], status="running", started_at=job_service.now_iso())
    queued = job_service.create_job(
        "menu-generate-recipes",
        input_payload={
            "recipe_urls": ["https://example.com/menu?menu_item=spring-roll"],
            "source_job_id": source["id"],
        },
        user_id="owner",
        queue_name="ai-pantry-menu",
    )

    first = job_service.try_start_job(queued["id"], queue_name="ai-pantry-menu")
    second = job_service.try_start_job(queued["id"], queue_name="ai-pantry-menu")

    assert first["deferred"] is True
    assert second["ok"] is False
    assert second["defer_limit_exceeded"] is True
    assert second["defer_reason"] == "waiting_for_menu_import"
    assert "max_defer_attempts=1" in second["error"]


def test_enqueue_without_redis_uses_single_local_thread(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("JOB_QUEUE_THREAD_FALLBACK", "1")
    monkeypatch.setattr(
        job_queue_service,
        "redis_queue_connection",
        lambda: (_ for _ in ()).throw(AssertionError("Redis should not be contacted without REDIS_URL")),
    )
    monkeypatch.setattr(job_queue_service, "_ACTIVE_THREAD_JOB_IDS", set())
    monkeypatch.setattr(job_queue_service, "_REDIS_NOT_CONFIGURED_LOGGED", False)
    started_threads = []

    class FakeThread:
        def __init__(self, target, args=(), name="", daemon=False):
            self.target = target
            self.args = args
            self.name = name
            self.daemon = daemon

        def start(self):
            started_threads.append(self.name)

    monkeypatch.setattr(job_queue_service.threading, "Thread", FakeThread)
    job = job_service.create_job(
        "menu-generate-recipes",
        input_payload={"recipe_urls": ["https://example.com/menu?menu_item=spring-roll"]},
        user_id="owner",
        queue_name="ai-pantry-menu",
    )

    first = job_queue_service.enqueue_job(job["id"])
    second = job_queue_service.enqueue_job(job["id"])

    assert first["ok"] is True
    assert first["mode"] == "thread"
    assert first["reason"] == "redis_not_configured"
    assert second["ok"] is True
    assert second["already_running"] is True
    assert started_threads == [f"job-worker-{job['id'][:8]}"]


def test_worker_start_records_queue_model_and_worker(monkeypatch, tmp_path):
    configure_job_paths(monkeypatch, tmp_path)
    job = job_service.create_job(
        "recipe-import",
        input_payload={"urls": ["https://example.com/recipe"]},
        user_id="owner",
        queue_name="ai-pantry-recipe",
    )

    result = job_service.try_start_job(
        job["id"],
        queue_name="ai-pantry-recipe",
        model_used="gpt-5.5-mini",
        model_source="env:OPENAI_RECIPE_MODEL",
        model_env_var_used="OPENAI_RECIPE_MODEL",
        worker_id="test-worker",
    )
    started = job_service.job_for_client(job_service.get_job(job["id"]))

    assert result["started"] is True
    assert started["status"] == "running"
    assert started["queue_name"] == "ai-pantry-recipe"
    assert started["model_used"] == "gpt-5.5-mini"
    assert started["model_env_var_used"] == "OPENAI_RECIPE_MODEL"
    assert started["worker_id"] == "test-worker"
    assert started["retry_count"] == 1
