import json
import os
import sqlite3
import time
from pathlib import Path

import pytest
from flask import redirect, session

from PushShoppingList.app import create_app
from PushShoppingList.services import admin_support_service as support
from PushShoppingList.services import application_data_service as data
from PushShoppingList.services import guest_purge_service as purge
from PushShoppingList.services import guest_session_service as guests
from PushShoppingList.services import job_service, user_account_service as accounts
from scripts import guest_storage_rollout as rollout
from test_admin_support_service import admin_user, configure_admin_support, target_user
from test_ingredient_image_lightbox import run_browser


PREVIEW = "/account/admin-support/preview-guest-cleanup"
APPLY = "/account/admin-support/delete-expired-guest-demos"


def setup_sources(tmp_path, monkeypatch, expired=1, active=1, orphans=1):
    configure_admin_support(monkeypatch, tmp_path)
    monkeypatch.setenv("SHOPPING_APP_USERS_FILE", str(accounts.USERS_FILE))
    monkeypatch.setenv("SHOPPING_APP_USER_DATA_DIR", str(tmp_path / "accounts"))
    accounts.save_users({"users": [admin_user(), target_user()]})
    paths = rollout.Sources.configured()
    assert all(tmp_path in path.parents for path in vars(paths).values())
    records = []
    for index in range(expired + active):
        live = index >= expired
        key = f"demo-{index}"
        records.append({
            "id": key, "session_id": key, "is_active": live,
            "created_at": "2020-01-01T00:00:00Z", "used_at": "2020-01-01T00:00:00Z",
            "expires_at": "2099-01-02T00:00:00Z" if live else "2020-01-02T00:00:00Z",
            "temporary_data_json": {}, "lifecycle_state": "active" if live else "inactive",
        })
    guests.save_guest_sessions({"guest_sessions": records})
    for name in ("demo-0", f"demo-{expired}", "unknown"):
        folder = paths.root / name
        folder.mkdir(parents=True)
        (folder / "note.txt").write_text("keep", encoding="utf-8")
    (paths.root / "demo-0" / "cookbooks.json").write_text('{"cookbooks":[]}', encoding="utf-8")
    root = paths.root / "demo-0" / "recipe-extractor" / "data"
    (root / "uploads").mkdir(parents=True)
    (root / "uploads" / "dish.png").write_bytes(b"test")
    (root / "output").mkdir()
    (root / "output" / "dish.json").write_text(
        '{"id":"soup","title":"Soup","cover_image":{"path":"data/uploads/dish.png"}}', encoding="utf-8")
    with sqlite3.connect(paths.database) as db:
        db.execute("CREATE TABLE ingredients(id INTEGER PRIMARY KEY, user_id TEXT, name TEXT)")
        owners = ["registered", "guest:demo-0", f"guest:demo-{expired}"]
        owners += [f"guest:orphan-{n}" for n in range(orphans)]
        db.executemany("INSERT INTO ingredients(user_id,name) VALUES (?, 'test')", [(k,) for k in owners])
    with sqlite3.connect(paths.jobs) as db:
        db.row_factory = sqlite3.Row
        job_service.ensure_jobs_schema(db)
    return paths


def apply_stage(paths, stage, review):
    return rollout.run(paths, stage, review=review, writers_stopped=True,
                       approval=rollout.APPROVALS[stage], backup_dir=paths.registry.parent / "backup")


def rehearse(paths, unknown=1):
    before = rollout.run(paths)
    assert before["source_checks_passed"] and not before["schema_installed"]
    assert not (paths.registry.parent / "backup").exists()
    assert before["unverified_directories"] == unknown
    for stage in rollout.APPROVALS:
        apply_stage(paths, stage, before["review"])
    return rollout.run(paths, "verify")


def test_rollout_and_isolated_restore(tmp_path, monkeypatch):
    paths = setup_sources(tmp_path, monkeypatch)
    source = paths.registry.read_bytes()
    with pytest.raises(rollout.RolloutError, match="approval"):
        rollout.run(paths, "schema")
    report = rehearse(paths)
    assert report["coverage_verified"] and report["review_count"] == 1
    assert report["artifacts"]["ready"] == 1
    assert report["groups"]["expired"]["eligible_count"] == 1
    assert report["groups"]["orphaned"]["eligible_count"] == 1
    assert apply_stage(paths, "sessions", report["review"])["no_op"]
    for stage in ("schema", "documents", "artifacts"):
        apply_stage(paths, stage, report["review"])
    assert len(data.list_guest_sessions(db_path=paths.database)) == 2
    assert source == paths.registry.read_bytes()
    for mode in ("shadow", "db_preferred", "db_only"):
        monkeypatch.setenv(guests.GUEST_SESSION_BACKEND_ENV, mode)
        assert {r["id"] for r in guests.load_guest_sessions()["guest_sessions"]} == {"demo-0", "demo-1"}
    monkeypatch.setenv(guests.GUEST_SESSION_BACKEND_ENV, "json")
    backup = tmp_path / "backup"
    restored = tmp_path / "restored.sqlite3"
    rollout._snapshot(backup / "application.sqlite3", restored)
    assert not data.application_schema_available(restored)
    with sqlite3.connect(restored) as db:
        assert db.execute("SELECT count(*) FROM ingredients").fetchone()[0] == 4
    assert source == (backup / "registry.json").read_bytes()
    (backup / "registry.json").write_text("{}", encoding="utf-8")
    with pytest.raises(rollout.RolloutError, match="backup"):
        apply_stage(paths, "schema", report["review"])


def test_verify_rejects_changed_session_with_same_counts(tmp_path, monkeypatch):
    paths = setup_sources(tmp_path, monkeypatch)
    rehearse(paths)
    with sqlite3.connect(paths.database) as db:
        db.execute("UPDATE guest_sessions SET session_id='different' WHERE id='demo-1'")
    with pytest.raises(rollout.migration.GuestSessionMigrationIntegrityError):
        rollout.run(paths, "verify")


def test_source_change_requires_fresh_review(tmp_path, monkeypatch):
    paths = setup_sources(tmp_path, monkeypatch)
    report = rollout.run(paths)
    apply_stage(paths, "backup", report["review"])
    (paths.root / "demo-0" / "note.txt").write_text("edit", encoding="utf-8")
    with pytest.raises(rollout.RolloutError, match="stale_review"):
        apply_stage(paths, "schema", report["review"])
    assert not data.application_schema_available(paths.database)


def test_file_storage_scan_only(tmp_path, monkeypatch):
    setup_sources(tmp_path, monkeypatch)
    client = create_app({"TESTING": True}).test_client()
    with client.session_transaction() as state:
        state["user_id"] = "admin"
        state["admin_csrf"] = "token"
    page = client.get("/sections/admin-support").get_data(as_text=True)
    assert "Setup required" in page and "data-guest-scan" in page and "data-guest-preview>" not in page
    reply = client.post(PREVIEW, data={"category": "scan", "csrf_token": "token"})
    assert reply.json["inventory"] == {"estimate": True, "unmatched": 1, "excluded": 1}
    reply = client.post(PREVIEW, data={"category": "expired", "csrf_token": "token"})
    assert reply.status_code == 409 and "token" not in reply.json
    assert not support.load_audit_entries()


def test_ambiguous_identity_and_folder_only_never_eligible(tmp_path, monkeypatch):
    paths = setup_sources(tmp_path, monkeypatch)
    rows = json.loads(paths.registry.read_text(encoding="utf-8"))
    rows["guest_sessions"][1]["session_id"] = "old-key"
    guests.save_guest_sessions(rows)
    rehearse(paths)
    with sqlite3.connect(paths.database) as db:
        db.execute("INSERT INTO ingredients(user_id,name) VALUES ('guest:old-key', 'test')")
    with pytest.raises(rollout.RolloutError, match="ambiguous_guest_identity"):
        rollout.run(paths)
    args = dict(db_path=paths.database, jobs_db_path=paths.jobs, guest_base_dir=paths.root)
    assert purge.preview_guest_purge("old-key", **args)["code"] == "ambiguous_guest_identity"
    assert not purge.preview_guest_purge("unknown", **args)["eligible"]
    batch = purge.preview_expired_guest_purge_batch(category="orphaned", **args)
    assert batch["eligible_ids"] == ["orphan-0"]
    assert batch["review_count"] == 2


def test_installation_scale_dry_run(tmp_path, monkeypatch):
    paths = setup_sources(tmp_path, monkeypatch, 178, 44, 159)
    for name in ("other-1", "other-2"):
        (paths.root / name).mkdir()
    result = rehearse(paths, unknown=3)
    assert result["review_count"] == 3
    assert result["sessions"] == 222 and result["active"] == 44
    assert result["groups"]["expired"]["eligible_count"] == 178
    assert result["groups"]["orphaned"]["eligible_count"] == 159
    assert result["groups"]["retry"]["eligible_count"] == 0


@pytest.fixture
def ready_app(tmp_path, monkeypatch):
    paths = setup_sources(tmp_path, monkeypatch)
    rehearse(paths)
    monkeypatch.setenv(guests.GUEST_SESSION_BACKEND_ENV, "db_only")
    app = create_app({"TESTING": True})

    @app.get("/start-guests")
    def start_guests():
        session["user_id"] = "admin"
        return redirect("/#adminSupportSection")

    return app


def test_admin_review_and_scope(ready_app, monkeypatch):
    client = ready_app.test_client()
    with client.session_transaction() as state:
        state["user_id"] = "customer"
        state["admin_csrf"] = "token"
    form = {"category": "expired", "csrf_token": "token"}
    assert client.post(PREVIEW, data=form).status_code == 403
    with client.session_transaction() as state:
        state["user_id"] = "admin"
    assert client.post(PREVIEW).status_code == 403
    page = client.get("/sections/admin-support").get_data(as_text=True)
    assert "Preview Orphaned Data" in page and "Preview Cleanup" in page
    assert "demo-0" not in page
    reply = client.post(PREVIEW, data=form)
    assert reply.json["count"] == 1 and "demo-0" not in reply.text
    assert reply.json["counts"]["files"] == 4
    form.update(review=reply.json["token"], approval=purge.BATCH_APPROVALS["expired"])
    assert client.post(APPLY, data={**form, "approval": "wrong"}).status_code == 400
    assert client.post(APPLY, data={**form, "category": "orphaned"}).status_code == 409
    assert client.post(APPLY, data={**form, "review": "bad"}).status_code == 409
    paths = rollout.Sources.configured()
    assert client.post(APPLY, data={**form, "csrf_token": "wrong"}).status_code == 403
    assert client.post(APPLY, data={**form, "review": ""}).status_code == 409
    with monkeypatch.context() as clock:
        clock.setattr("itsdangerous.timed.TimestampSigner.get_timestamp", lambda self: int(time.time()) + 601)
        assert client.post(APPLY, data=form).status_code == 409
    headers = {"Accept": "application/json"}
    with sqlite3.connect(paths.database) as db:
        db.execute("UPDATE ingredients SET name='edit' WHERE user_id='guest:demo-0'")
    stale = client.post(APPLY, data=form, headers=headers)
    assert stale.status_code == 409 and "scope changed" in stale.json["error"]
    form["review"] = client.post(PREVIEW, data=form).json["token"]
    note = paths.root / "demo-0" / "note.txt"
    note.write_text("edit", encoding="utf-8")
    stale = client.post(APPLY, data=form, headers=headers)
    assert stale.status_code == 409 and "scope changed" in stale.json["error"]
    assert note.exists() and not support.load_audit_entries()
    for key in ("expired", "orphaned"):
        form["category"] = key
        response = client.post(PREVIEW, data=form)
        assert response.json["count"] == 1
        form.update(review=response.json["token"], approval=purge.BATCH_APPROVALS[key])
        assert client.post(APPLY, data=form, headers=headers).status_code == 200
        assert client.post(APPLY, data=form, headers=headers).status_code == 409
        with sqlite3.connect(paths.database) as db:
            owners = {row[0] for row in db.execute("SELECT user_id FROM ingredients")}
        assert ("guest:orphan-0" in owners) == (key == "expired")
    assert owners == {"registered", "guest:demo-1"}
    assert not note.exists()
    assert (paths.root / "demo-1" / "note.txt").exists() and (paths.root / "unknown" / "note.txt").exists()
    audit = support.load_audit_entries()
    assert [row["category"] for row in audit] == ["expired", "orphaned"]
    assert audit[0]["files_deleted"] == 4 and audit[0]["local_bytes_deleted"] > 0
    assert audit[1]["recipe_rows_deleted"] == 1


def test_guest_cleanup_browser(ready_app):
    script = Path(__file__).with_name("browser") / "guest_cleanup.cjs"
    report = run_browser(ready_app, script.read_text(encoding="utf-8"), {"screens": os.getenv("MODEL_QA")})
    assert report["errors"] == []
