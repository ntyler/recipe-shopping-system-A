"""Slow storage must not hold up a second request or authorize publication of new edits."""
import time
from threading import Event

import pytest
from flask import session

from PushShoppingList.services import job_service as jobs, pdf_publication_jobs as worker
from PushShoppingList.services import recipe_pdf_settings as settings, notification_service as notices
from PushShoppingList.services.recipe_preview_service import preview_options
from test_pdf_health import (URL, LIBRARY, BAD, GOOD, damaged, isolate, library, rules_app,
                             r2, edit, mock_cloud, repairs)
from test_recipe_pdf_library import signed_in


@pytest.fixture(autouse=True)
def isolated_jobs(monkeypatch, tmp_path, rules_app):
    monkeypatch.setattr(notices.tickets, "FEEDBACK_FILE", tmp_path / "feedback.json")
    monkeypatch.setattr(notices, "SHOPPING_READS", tmp_path / "read.json")
    monkeypatch.setattr(jobs, "JOBS_DB_PATH", tmp_path / "jobs.sqlite3")
    monkeypatch.setattr(worker.queue, "redis_url_configured", lambda: False)
    monkeypatch.setattr(r2, "has_required_r2_config", lambda: True)
    monkeypatch.setattr("PushShoppingList.app.create_app", lambda: rules_app)


def submission(client, app, url=URL):
    with app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = edit.load_recipe_output_metadata(url)
        revision = edit.recipe_edit_revision(saved)
        profile = settings.revision(saved)
    headers = {"Prefer": "respond-async", "X-Viewer-User-Id": "user-a",
               "X-CSRF-Token": client.get(LIBRARY).json["csrf"], "X-Recipe-Revision": revision}
    return headers, dict(url=url, settings=dict(revision=profile, options=preview_options(settings.DEFAULTS),
                                                ingredient_option_selections={}, approved=[]))


def start(client, headers, body):
    res = client.post("/pdfs/publication/settings", headers=headers, json=body)
    assert res.status_code == 202, res.json
    assert "public_url" not in res.json
    return res.json["job"]["id"]


def wait(client, headers, job_id):
    for _ in range(120):
        res = client.post("/pdfs/publication/jobs", headers=headers, json=[job_id])
        assert res.status_code == 200, res.json
        job = res.json["jobs"][0]
        if job["status"] not in jobs.ACTIVE_JOB_STATUSES:
            return job
        time.sleep(.1)
    pytest.fail(str(jobs.get_job(job_id)))


def test_delayed_upload_deduplicates_and_isolates(damaged, library, rules_app, monkeypatch):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    entered, release = Event(), Event()
    real = repairs.upload

    def delay(*args, **kwargs):
        entered.set()
        assert release.wait(15)
        return real(*args, **kwargs)

    monkeypatch.setattr(repairs, "upload", delay)
    headers, body = submission(library, rules_app)
    try:
        job_id = start(library, headers, body)
        assert entered.wait(7), jobs.get_job(job_id)
        assert start(library, headers, body) == job_id
        other = signed_in(rules_app, "user-b")
        path = "/pdfs/publication/jobs"
        assert other.post(path, json=[job_id], headers=headers).status_code == 403
        own = {"X-Viewer-User-Id": "user-b", "X-CSRF-Token": other.get("/pdfs/publication/session").json["csrf"]}
        assert other.post(path, json=[job_id], headers=own).json["jobs"] == []
        assert library.post(path, headers=headers, json=[job_id]).json["jobs"][0]["status"] == "running"
        assert library.post("/pdfs/publication/settings", json=body).status_code == 403
    finally:
        release.set()
    result = wait(library, headers, job_id)
    assert result["status"] == "completed", result
    assert result["publication"]["status"] == "current" and cloud["uploads"] == 1
    assert damaged.read_bytes() == GOOD
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        user = {"user_id": "user-a"}
        rows = [item for item in notices.inbox(user)["drawer"] if item["category"] == "pdf"]
        assert len(rows) == 1 and rows[0]["unread"]
        assert notices.acknowledge(user, [rows[0]["id"]])


def test_restart_and_edit_before_dispatch(damaged, library, rules_app, monkeypatch):
    pending = []
    with monkeypatch.context() as delay:
        delay.setattr(worker._POOL, "submit", lambda fn, job: pending.append(job))
        headers, body = submission(library, rules_app)
        job_id = start(library, headers, body)
        assert len(pending) == 1
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        edit.save_recipe_output(URL, {**edit.load_recipe_output_metadata(URL), "recipe_title": "Newer edit"})
    worker.resume_local()
    result = wait(library, headers, job_id)
    assert result["status"] == "failed" and "changed" in result["error"]
    assert damaged.read_bytes() == BAD
    # Simulate a process disappearing after a second job started.
    with monkeypatch.context() as delay:
        delay.setattr(worker._POOL, "submit", lambda *args: None)
        headers, body = submission(library, rules_app)
        job_id = start(library, headers, body)
        jobs.start_job(job_id)
    worker.resume_local()
    assert "restarted" in wait(library, headers, job_id)["error"]


def test_failed_verification_and_retry_respect_mute(damaged, library, rules_app, monkeypatch):
    from test_pdf_health import public_stub
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    public_stub(monkeypatch, 200, lambda: BAD)
    headers, body = submission(library, rules_app)
    failed = wait(library, headers, start(library, headers, body))
    assert failed["status"] == "failed" and "public link" in failed["error"]
    assert not failed["publication"].get("public_url")
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert notices.update_preferences({"user_id":"user-a"}, {"recipe_pdfs":False})
    public_stub(monkeypatch, 200, lambda: GOOD)
    headers, body = submission(library, rules_app)
    retry = wait(library, headers, start(library, headers, body))
    assert not retry["notify"] and retry["status"] == "completed" and cloud["uploads"] == 1
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        pdfs = [e for e in notices.inbox({"user_id":"user-a"})["drawer"] if e["category"] == "pdf"]
        assert len(pdfs) == 1 and pdfs[0]["job"] == failed["id"] and not pdfs[0]["ready"]


def test_queue_two_recipes_and_expire_lost_worker(damaged, library, rules_app, monkeypatch):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        other = "https://kitchen.example.com/recipes/second"
        edit.save_recipe_output(other, {"source_url": other, "recipe_title":"Second",
                                        "ingredients":["2 lemons"], "instructions":["Slice lemons"]})
    pending = []
    with monkeypatch.context() as paused:
        paused.setattr(worker._POOL, "submit", lambda fn, job: pending.append(job))
        headers, body = submission(library, rules_app)
        first = start(library, headers, body)
        more, data = submission(library, rules_app, other)
        second = start(library, more, data)
    assert first != second and len(pending) == 2
    rows = library.post("/pdfs/publication/jobs", headers=headers, json=[first,second]).json["jobs"]
    assert {row["url"] for row in rows} == {URL, other}
    assert all(row["status"] == "queued" for row in rows)
    jobs.start_job(first)
    jobs.update_job(first, started_at="2020-01-01T00:00:00Z")
    assert "timed out" in wait(library, headers, first)["error"]
    assert jobs.get_job(second)["status"] == "queued"
    jobs.complete_job(first, {"reused": False})
    assert jobs.get_job(first)["status"] == "failed"


def test_explicit_upload_failure_and_retry(damaged, library, rules_app, monkeypatch):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    headers, body = submission(library, rules_app)
    with monkeypatch.context() as fail:
        fail.setattr(r2, "upload_pdf", lambda *a, **kw: {"ok":False, "error":"sensitive-sdk-error"})
        result = wait(library, headers, start(library, headers, body))
        assert result["status"] == "failed" and "sensitive-sdk-error" not in str(result)
        assert cloud["data"] == BAD
    headers, body = submission(library, rules_app)
    success = wait(library, headers, start(library, headers, body))
    assert success["status"] == "completed" and cloud["uploads"] == 1


def test_edit_during_cloud_backup_keeps_prior_document(damaged, library, rules_app, monkeypatch):
    cloud = mock_cloud(rules_app, damaged, monkeypatch, BAD)
    entered, release = Event(), Event()
    backup = repairs.backup

    def slow_backup(user, pdf, name, blob):
        backup(user, pdf, name, blob)
        if name == "cloud.pdf":
            entered.set()
            assert release.wait(15)

    monkeypatch.setattr(repairs, "backup", slow_backup)
    headers, body = submission(library, rules_app)
    try:
        job_id = start(library, headers, body)
        assert entered.wait(10), jobs.get_job(job_id)
        with rules_app.test_request_context("/"):
            session["user_id"] = "user-a"
            saved = edit.load_recipe_output_metadata(URL)
            edit.save_recipe_output(URL, {**saved, "recipe_title": "Newer recipe title"})
    finally:
        release.set()
    result = wait(library, headers, job_id)
    assert result["status"] == "failed" and "changed" in result["error"]
    assert cloud["uploads"] == 0 and cloud["data"] == BAD


def test_unavailable_queue_preserves_recipe_and_inbox(damaged, library, rules_app, monkeypatch, tmp_path):
    headers, body = submission(library, rules_app)
    broken = tmp_path / "unavailable.db"
    broken.write_bytes(b"Invalid SQLite test file")
    monkeypatch.setattr(jobs, "JOBS_DB_PATH", broken)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert worker.active_for("user-a", URL) is None
        assert not any(e["category"] == "pdf" for e in notices.inbox({"user_id": "user-a"})["drawer"])
    response = library.post("/pdfs/publication/settings", headers=headers, json=body)
    assert response.status_code == 500 and "SQLite" not in response.text
    assert damaged.read_bytes() == BAD


def test_configured_queue_uses_media_worker(damaged, library, rules_app, monkeypatch):
    queued = Event()

    def enqueue(job_id):
        assert jobs.get_job(job_id)["queue_name"] == worker.queue.QUEUE_AI_PANTRY_MEDIA
        queued.set()
        return {"ok": True}

    monkeypatch.setattr(worker.queue, "redis_url_configured", lambda: True)
    monkeypatch.setattr(worker.queue, "enqueue_job", enqueue)
    headers, body = submission(library, rules_app)
    job_id = start(library, headers, body)
    assert queued.wait(5)
    assert jobs.get_job(job_id)["status"] == "queued"
    assert damaged.read_bytes() == BAD
