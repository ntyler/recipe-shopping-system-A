"""Reviewed expiry cleanup for a JSON registry and pre-migration recipe database.

The expired registry entries are the retry record. Commit verified recipe cleanup,
then remove the exact guest directories, and only then atomically remove sessions.
A failed or interrupted batch leaves session identities available for a new review.
"""
from collections import Counter
from contextlib import ExitStack, closing
import hashlib
from pathlib import Path
import sqlite3

from . import application_data_service as application
from . import guest_file_cleanup_service as files
from . import guest_purge_service as purge
from . import guest_recipe_cleanup_service as recipes
from . import guest_session_service as sessions
from . import storage_service, user_account_service


def _failure(code):
    return {"ok": False, "applied": False, "code": code}


def _connect(stack, path, dry_run):
    mode = "ro" if dry_run else "rw"
    connection = stack.enter_context(closing(sqlite3.connect(
        path.resolve().as_uri() + "?mode=" + mode, uri=True, timeout=10,
    )))
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("BEGIN" if dry_run else "BEGIN IMMEDIATE")
    return connection


def _linked(path):
    return path.is_symlink() or files._is_reparse_point(path)


def _review(payload, now, database, jobs, root):
    records = payload["guest_sessions"]
    if any(not isinstance(record, dict) for record in records):
        return _failure("guest_storage_unavailable")
    # A duplicate, historical alias or filesystem-normalized collision must not
    # let an expired record authorize deletion of another guest's files.
    keys = Counter()
    for row in records:
        keys.update({storage_service.safe_user_id(row.get(field)).casefold() for field in ("id", "session_id")})
    registered = {str(row.get("user_id") or "").casefold()
                  for row in user_account_service.load_users().get("users", [])}
    recipe_owners = purge._recipe_guest_owner_ids(database)
    job_owners = purge._job_guest_owner_ids(jobs)
    protected = skipped = rows = file_count = size = 0
    targets = []
    for record in records:
        expires = sessions.parse_iso_datetime(record.get("expires_at"))
        if expires and expires > now:
            protected += 1
            continue
        key = record.get("id")
        created = sessions.parse_iso_datetime(record.get("created_at"))
        if (not expires or (record.get("created_at") and (not created or created > expires))
                or not isinstance(key, str) or not key or storage_service.safe_user_id(key) != key
                or keys[key.casefold()] != 1 or record.get("session_id", key) != key
                or key.casefold() in registered or ("guest:" + key.casefold()) in registered
                or record.get("user_id") or record.get("account_id") or record.get("temporary_data_json")
                or record.get("lifecycle_state") not in (None, "", "active", "inactive", "expired")
                or key in job_owners or _linked(root / key)):
            skipped += 1
            continue
        workspace = files.preview_guest_workspace_cleanup(key, base_dir=root, include_manifest=True)
        if not workspace["ok"] or workspace["workspace_relative_path"] != key:
            skipped += 1
            continue
        recipe = None
        if key in recipe_owners:
            recipe = recipes.preview_guest_recipe_cleanup(key, db_path=database)
            if not recipe["ok"]:
                if recipe.get("code") == "cross_owner_reference":
                    skipped += 1
                    continue
                return _failure("candidate_preview_failed")
            rows += recipe["total_rows"]
        targets.append((record, workspace, recipe["rows_sha256"] if recipe else None))
        file_count += workspace["file_count"]
        size += workspace["size_bytes"]

    counts = dict(recipe_rows=rows, application_rows=0, jobs=0, artifact_records=0,
                  workspace_files=file_count, workspace_bytes=size, external_files=0,
                  external_bytes=0, remote_files=0, shared_files=0, files=file_count, local_bytes=size)
    scope = ["json-expired-v1", str(sessions.GUEST_SESSIONS_FILE.resolve()), str(root.resolve()),
             str(database.resolve()), str(jobs.resolve()), targets]
    return {
        "ok": True, "dry_run": True, "applied": False, "category": "expired",
        "scope_sha256": hashlib.sha256(purge._canonical_json(scope).encode()).hexdigest(),
        "counts": counts, "protected_count": protected, "review_count": skipped,
        "eligible_count": len(targets), "targets": targets, "file_cleanup": True,
        "groups": {"expired": {"eligible_count": len(targets), "counts": counts}},
    }


def _apply(payload, targets, connection, root, deleted, failure_injector):
    # The registry lock and database write reservations span the final review.
    # Expired IDs cannot accept writes. Never remove an ID before its dependents.
    recipe_rows = 0
    for record, _, recipe_digest in targets:
        if recipe_digest:
            result = recipes.delete_guest_recipe_data_with_connection(
                connection, record["id"], failure_injector=failure_injector,
            )
            recipe_rows += result["total_rows"]
    connection.commit()
    deleted["recipe_rows_deleted"] = recipe_rows
    for record, reviewed, _ in targets:
        key = record["id"]
        if reviewed != files.preview_guest_workspace_cleanup(key, base_dir=root, include_manifest=True):
            raise sessions.GuestSessionStorageError("Workspace changed.")
        if reviewed["exists"]:
            result = files.delete_guest_workspace(key, base_dir=root, failure_injector=failure_injector)
            if not result.get("applied"):
                raise sessions.GuestSessionStorageError("Workspace cleanup incomplete.")
            deleted["files_deleted"] += result["file_count"]
            deleted["local_bytes_deleted"] += result["size_bytes"]
    removed = {record["id"] for record, _, _ in targets}
    retained = [row for row in payload["guest_sessions"]
                if not isinstance(row.get("id"), str) or row["id"] not in removed]
    sessions._save_json_guest_sessions_unlocked({**payload, "guest_sessions": retained})


def purge_expired_sessions(*, category, dry_run, authorized, approval, expected_scope,
                           db_path, recipe_db_path, jobs_db_path, guest_base_dir, at_time,
                           failure_injector=None):
    if category != "expired" or sessions.guest_session_backend_mode() not in ("json", "legacy"):
        return _failure("guest_storage_file")
    if not dry_run and (not authorized or approval != purge.BATCH_APPROVALS["expired"]):
        raise purge.GuestPurgeApprovalError("Explicit confirmation required.")
    database = Path(db_path)
    jobs = purge._resolved_jobs_path(jobs_db_path)
    root = files.guest_workspace_base(guest_base_dir)
    if database.resolve() != purge._resolved_recipe_path(recipe_db_path, db_path).resolve():
        return _failure("non_atomic_database_layout")
    guest_root = root.resolve()
    account_root = storage_service.USER_DATA_DIR.resolve()
    protected_paths = (database, jobs, sessions.GUEST_SESSIONS_FILE, user_account_service.USERS_FILE)
    if (any(_linked(path) for path in (root, *protected_paths))
            or guest_root != sessions.GUEST_DATA_DIR.resolve() or guest_root != storage_service.GUEST_DATA_DIR.resolve()
            or guest_root == account_root or guest_root in account_root.parents or account_root in guest_root.parents
            or any(guest_root in path.resolve().parents for path in protected_paths)
            or (root.exists() and not root.is_dir()) or jobs.resolve() == database.resolve()):
        return _failure("guest_storage_unavailable")
    with ExitStack() as stack:
        if not dry_run:
            stack.enter_context(sessions._guest_registry_write_lock())
        payload = sessions.load_guest_sessions()
        connection = _connect(stack, database, dry_run)
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        # A partial migration or a shadow copy needs the database workflow.
        if tables & application.REQUIRED_APPLICATION_TABLES:
            return _failure("guest_storage_file")
        if not tables.intersection(recipes.OWNER_SCOPED_TABLES):
            return _failure("recipe_manifest_drift")
        if jobs.exists() and not dry_run:
            _connect(stack, jobs, dry_run)
        preview = _review(payload, sessions.normalize_utc_datetime(at_time), database, jobs, root)
        targets = preview.pop("targets", [])
        if not preview["ok"] or dry_run:
            return preview
        if not targets or expected_scope != preview["scope_sha256"]:
            return _failure("scope_changed")
        deleted = dict(recipe_rows_deleted=0, files_deleted=0, local_bytes_deleted=0)
        outcome = dict(dry_run=False, applied=True, category="expired", processed_count=len(targets),
                       deleted_counts=deleted,
                       protected_count=preview["protected_count"], review_count=preview["review_count"])
        try:
            _apply(payload, targets, connection, root, deleted, failure_injector)
        except Exception:
            # Some data might already have been removed. Never claim a rollback.
            return dict(outcome, ok=False, code="json_cleanup_interrupted", failure_count=len(targets),
                        deleted_count=0)
        return dict(outcome, ok=True, deleted_count=len(targets))
