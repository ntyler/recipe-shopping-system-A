"""Guest-only rollout. Defaults to read-only inventory. Never switches storage or purges."""
from __future__ import annotations

import argparse
from contextlib import closing
from dataclasses import dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PushShoppingList.services import application_data_service as app_data
from PushShoppingList.services import artifact_ownership_service as artifacts
from PushShoppingList.services import data_migration_inventory_service as inventory
from PushShoppingList.services import durable_data_migration_service as documents
from PushShoppingList.services import guest_file_cleanup_service as files
from PushShoppingList.services import guest_purge_service as purge
from PushShoppingList.services import guest_session_migration_service as migration
from PushShoppingList.services import guest_session_service as guests
from PushShoppingList.services import job_service


APPROVALS = {
    "backup": "BACK UP GUEST STORAGE",
    "schema": app_data.SCHEMA_INSTALL_APPROVAL_PHRASE,
    "sessions": migration.APPLY_APPROVAL_PHRASE,
    "documents": documents.APPLY_APPROVAL_PHRASE,
    "artifacts": artifacts.APPLY_APPROVAL_PHRASE,
}


class RolloutError(RuntimeError):
    """Only stable, non-sensitive codes may be returned to the operator."""


@dataclass(frozen=True)
class Sources:
    database: Path
    jobs: Path
    registry: Path
    root: Path

    @classmethod
    def configured(cls):
        return cls(guests.guest_session_db_path(), Path(job_service.JOBS_DB_PATH),
                   guests.GUEST_SESSIONS_FILE, guests.GUEST_DATA_DIR)


def _sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _fingerprint(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _snapshot(source, destination):
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        with closing(sqlite3.connect(str(destination))) as backup:
            db.backup(backup)
            if backup.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise RolloutError("backup_integrity_failed")


def _tree(root):
    return files._workspace_inventory(root, include_manifest=True)


def _backup(paths, directory, review):
    if any(directory == base or base in directory.parents for base in (ROOT, paths.root.resolve())):
        raise RolloutError("choose_private_backup_outside_application")
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name, source in (("application.sqlite3", paths.database), ("jobs.sqlite3", paths.jobs)):
        if source.is_file():
            _snapshot(source, directory / name)
    shutil.copy2(paths.registry, directory / "registry.json")
    if paths.root.exists():
        shutil.copytree(paths.root, directory / "workspaces", symlinks=True)
    record = {"review": review, "files": {f.name: _sha(f) for f in directory.iterdir() if f.is_file()},
              "workspaces": _tree(directory / "workspaces")}
    (directory / "manifest.json").write_text(json.dumps(record, sort_keys=True), encoding="utf-8")


def _verify_backup(paths, directory, review):
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    required = ["registry.json", "application.sqlite3"]
    if paths.jobs.is_file():
        required.append("jobs.sqlite3")
    if (manifest["review"] != review
            or any(_sha(directory / name) != manifest["files"].get(name) for name in required)
            or _sha(paths.registry) != manifest["files"]["registry.json"]
            or _tree(directory / "workspaces") != manifest["workspaces"]
            or _tree(paths.root) != manifest["workspaces"]):
        raise RolloutError("backup_or_source_changed")


def _inspect(paths):
    if any(path.is_symlink() or files._is_reparse_point(path) for path in vars(paths).values()):
        raise RolloutError("unsafe_storage_path")
    if paths.jobs.resolve() == paths.database.resolve():
        raise RolloutError("overlapping_database_paths")
    schema = app_data.application_schema_status(paths.database)
    source = migration.preview_guest_session_migration(paths.registry)
    if not source.ready:
        raise RolloutError("invalid_guest_registry")
    tree = _tree(paths.root)
    sources = inventory.build_default_migration_inventory(environment={
        **os.environ, "SHOPPING_APP_GUEST_SESSIONS_FILE": str(paths.registry),
        "SHOPPING_APP_GUEST_DATA_DIR": str(paths.root),
    })
    if any(issue.blocking and "guest" in issue.code for issue in sources.issues):
        raise RolloutError("invalid_guest_inventory")
    rows = json.loads(paths.registry.read_text(encoding="utf-8-sig"))["guest_sessions"]
    known = {row["id"] for row in rows}
    aliases = {row["session_id"].casefold() for row in rows if row["id"] != row["session_id"]}
    recipe = purge._recipe_guest_owner_ids(paths.database)
    jobs = purge._job_guest_owner_ids(paths.jobs)
    owned = recipe | jobs
    verified = known | owned
    folded = {name.casefold() for name in verified}
    if len(folded) != len(verified) or folded & aliases:
        raise RolloutError("ambiguous_guest_identity")
    # Never create ownership evidence from an unidentified directory.
    selected = tuple(w for w in sources.config.workspaces
                     if w.workspace_type == "guest" and w.subject_id in verified)
    if any(w.root.name != w.subject_id for w in selected) or len({w.root.resolve() for w in selected}) != len(selected):
        raise RolloutError("ambiguous_guest_workspace")
    config = replace(sources.config, global_sources={}, workspaces=selected)
    doc = documents.preview_durable_data(config)
    art = artifacts.preview_default_artifact_ownership(replace(sources, config=config))
    blocked = any(e.status in ("blocked", "invalid") for e in doc.entries) or bool(art.counts["blocked"])
    coverage = migration.database_coverage_status(paths.database) if schema["available"] else None
    covered = bool(coverage and coverage["status"] == "covered"
                   and coverage["source_sha256"] == source.source_sha256)
    # Do not put raw IDs, paths, contents or credentials in reports.
    review = _fingerprint([source.source_sha256, tree, doc.config_sha256, doc.catalog_sha256,
                           art.manifest_sha256, sorted(recipe), sorted(jobs), str(paths.database.resolve()),
                           str(paths.jobs.resolve()), str(paths.registry.resolve())])
    report = {
        "mode": guests.guest_session_backend_mode(), "review": review,
        "schema_compatible": schema["compatible"], "schema_installed": schema["available"],
        "missing_tables": len(schema["missing_tables"]), "coverage_verified": covered,
        "sessions": source.session_count, "active": source.active_unexpired_count,
        "expired": source.expired_count, "unmatched_owners": len(owned - known),
        "unmatched_recipe_owners": len(recipe - known), "unmatched_job_owners": len(jobs - known),
        "unverified_directories": len([w for w in sources.config.workspaces
                                       if w.workspace_type == "guest" and w.subject_id not in verified]),
        "documents": doc.counts_by_status, "artifacts": art.counts, "workspace_files": tree["file_count"],
        "other_inventory_issues": [issue.to_dict() for issue in sources.issues if "guest" not in issue.code],
        "source_checks_passed": bool(schema["compatible"] and not blocked),
    }
    return report, source, config, doc, art


def _verify_documents(paths, doc):
    with app_data.existing_application_read_connection(paths.database) as connection:
        for entry in doc.entries:
            if entry.status != "ready":
                continue
            stored = app_data.get_durable_document(
                entry.workspace_id, entry.domain, entry.document_key, connection=connection
            )
            coverage = app_data.get_source_coverage(
                entry.workspace_id, entry.domain, entry.entry_id, connection=connection
            )
            if (not stored or not coverage or coverage["status"] != "covered"
                    or stored["source_sha256"] != entry.source_sha256
                    or coverage["source_sha256"] != entry.source_sha256):
                raise RolloutError("guest_document_coverage_incomplete")


def _verify_artifacts(paths, art):
    with app_data.existing_application_read_connection(paths.database) as connection:
        for item in art.candidates:
            if item.state != "ready":
                continue
            found = connection.execute(
                "SELECT * FROM artifacts WHERE storage_backend=? AND storage_key=?",
                (item.storage_backend, item.storage_key),
            ).fetchone()
            if not found or (found["exclusive_owner"] and (
                found["workspace_id"] != item.workspace_id or not item.exclusive_owner
            )):
                raise RolloutError("artifact_ownership_incomplete")


def run(paths, stage="preview", *, backup_dir=None, review="", approval="", writers_stopped=False):
    report, source, config, doc, art = _inspect(paths)
    if stage == "preview":
        return report
    if stage not in APPROVALS and stage != "verify":
        raise RolloutError("unknown_stage")
    if stage != "verify":
        if not writers_stopped or not backup_dir or approval != APPROVALS[stage]:
            raise RolloutError("approval_or_backup_required")
        if report["mode"] not in ("json", "legacy", "shadow"):
            raise RolloutError("already_using_database")
        if not review or report["review"] != review:
            raise RolloutError("stale_review")
        directory = Path(backup_dir).resolve()
        if stage == "backup":
            _backup(paths, directory, review)
        _verify_backup(paths, directory, review)
        if stage == "backup":
            return {"stage": stage, "backup_verified": True}
    if not report["source_checks_passed"]:
        raise RolloutError("resolve_source_issues")
    if stage == "schema":
        app_data.install_application_schema(paths.database, authorized=True, approval=approval, dry_run=False)
        return {"stage": stage, "schema_installed": app_data.application_schema_available(paths.database)}
    if not report["schema_installed"]:
        raise RolloutError("install_schema_first")
    if stage == "sessions":
        result = migration.apply_guest_session_migration(
            source, source_path=paths.registry, db_path=paths.database, approval=approval,
            backup_callback=lambda *_: directory / "registry.json",
        )
        if (source.active_unexpired_sha256 != result.active_unexpired_sha256
                or source.session_count != result.session_count):
            raise RolloutError("verify_session_migration")
        return {"stage": stage, "inserted": result.inserted_sessions, "verified": result.session_count,
                "no_op": result.no_op}
    if not report["coverage_verified"]:
        raise RolloutError("migrate_guest_sessions_first")
    migration.verify_guest_session_migration(source, source_path=paths.registry, db_path=paths.database)
    if stage == "documents":
        result = documents.apply_durable_data(
            doc, config, documents.application_data_service_adapter(paths.database),
            approval=approval, source_keys=documents.safe_source_keys(doc)
        )
        _verify_documents(paths, doc)
        return {"stage": stage, "verified": result.attempted_documents}
    _verify_documents(paths, doc)
    if stage == "artifacts":
        result = artifacts.apply_artifact_ownership(art, db_path=paths.database, approval=approval, authorized=True)
        _verify_artifacts(paths, art)
        return {"stage": stage, "verified": result.validated}
    _verify_artifacts(paths, art)
    # Validate before cutover. Never enable a runtime flag from this process.
    preview = purge.preview_expired_guest_purge_batch(
        db_path=paths.database, jobs_db_path=paths.jobs, guest_base_dir=paths.root,
    )
    if not preview["ok"]:
        raise RolloutError("cleanup_preview_failed")
    return {**report, "stage": stage, "groups": preview["groups"], "review_count": preview["review_count"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=["preview", *APPROVALS, "verify"], default="preview")
    parser.add_argument("--backup-dir", type=Path)
    parser.add_argument("--review", default="")
    parser.add_argument("--approval", default="")
    parser.add_argument("--writers-stopped", action="store_true")
    try:
        result = run(Sources.configured(), **vars(parser.parse_args()))
    except Exception as exc:
        print(json.dumps({"error": str(exc) if isinstance(exc, RolloutError) else type(exc).__name__}))
        return 1
    print(json.dumps(result, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
