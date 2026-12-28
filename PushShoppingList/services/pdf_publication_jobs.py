"""Durable, owner-scoped shared PDF jobs. Never put a recipe draft or a token in the queue."""
import hashlib
import json
import sqlite3
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import job_service as jobs, job_queue_service as queue
from . import pdf_publication_service as publication, recipe_pdf_settings as settings
from . import recipe_edit_service as edit, storage_service as storage
from .file_lock_service import process_lock, workspace_write_lock
from .user_account_service import current_public_user

TYPE = "publish-recipe-pdf"
LOCAL = "local-publication"
_POOL = ThreadPoolExecutor(max_workers=3, thread_name_prefix="shared-pdf")
ACTIVE = jobs.ACTIVE_JOB_STATUSES
CHANGED = "The recipe or its PDF settings changed. Review the recipe and retry."


def _digest(*values):
    return hashlib.sha256(json.dumps(values, sort_keys=True, default=str).encode()).hexdigest()


def snapshot(saved):
    if not saved.get("source_url"):
        raise publication.Conflict(CHANGED)
    return _digest(edit.recipe_pdf_revision(saved), edit.recipe_edit_revision(saved),
                   edit.generated_pdf_content_revision(saved),
                   edit.normalize_recipe_pdf_storage_metadata(saved, publication.GENERATED),
                   str(edit.recipe_pdf_path(saved["source_url"], publication.GENERATED).name),
                   publication.LAYOUT)


def _recent(uid, *, active=False):
    if not uid or not Path(jobs.JOBS_DB_PATH).exists():
        return []
    # Recipe and inbox reads must not wait for a worker's write transaction or run DDL.
    uri = Path(jobs.JOBS_DB_PATH).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=0.1)) as db:
        db.row_factory = sqlite3.Row
        query = ("SELECT * FROM jobs WHERE user_id=? AND job_type=? AND guest_session_id IS NULL "
                 "AND expires_at>? ")
        if active:
            query += "AND status IN ('queued','running','cancel_requested') "
        rows = db.execute(query + "ORDER BY created_at DESC, rowid DESC LIMIT 100",
                          (uid, TYPE, jobs.now_iso())).fetchall()
    return [jobs.row_to_job(row) for row in rows]


def recent(uid, *, active=False):
    try:
        return _recent(uid, active=active)
    except (OSError, sqlite3.Error):
        # The job list is optional for reading a recipe or other notifications.
        return []


def _local(job_id, uid):
    # Across processes and restarts only one local worker can own this workspace.
    from PushShoppingList.workers.job_worker import run_job
    root = Path(jobs.JOBS_DB_PATH).parent / ".pdf-workers"
    with process_lock(root / _digest(uid), timeout_seconds=900):
        job = jobs.get_job(job_id)
        if not job or job["status"] not in ACTIVE:
            return
        if job["status"] == "queued":
            run_job(job_id)
        elif job["status"] == "cancel_requested":
            jobs.cancel_job(job_id)
        else:
            # A worker died during a potentially irreversible upload. Never replay it blindly.
            jobs.fail_job(job_id, "The server restarted during publication. Check the PDF and retry.")


def _dispatch(job):
    try:
        if job["queue_name"] == LOCAL:
            _local(job["id"], job["user_id"])
        else:
            queue.enqueue_job(job["id"])
    except Exception:
        jobs.fail_job(job["id"], "The PDF worker is unavailable. Please retry.")


def resume_local():
    """Called only at web server startup, never on construction of a worker Flask app."""
    if queue.app_is_production() or not Path(jobs.JOBS_DB_PATH).exists():
        return
    with jobs.jobs_connection() as db:
        rows = db.execute("SELECT * FROM jobs WHERE job_type=? AND queue_name=? "
                          "AND status IN ('queued','running','cancel_requested') AND expires_at>? "
                          "ORDER BY created_at", (TYPE, LOCAL, jobs.now_iso())).fetchall()
    for row in rows:
        _POOL.submit(_dispatch, jobs.row_to_job(row))


def _check(row):
    if row["status"] in ACTIVE and jobs.job_row_age_seconds(row) > 900:
        # A lost worker or an unavailable queue must not leave the button disabled indefinitely.
        with jobs.jobs_connection() as db:
            now = jobs.now_iso()
            db.execute("UPDATE jobs SET status='failed',error_message=?,completed_at=?,finished_at=?,updated_at=? "
                       "WHERE id=? AND updated_at=? AND status IN ('queued','running','cancel_requested')",
                       ("PDF update timed out. Check the document and retry.", now, now, now,
                        row["id"], row["updated_at"]))
        return jobs.get_job(row["id"]) or row
    return row


def _summary(job):
    data = job["input_payload"]
    return dict(id=job["id"], status=job["status"], url=data["url"], title=data["title"],
                notify=data["notify"], created=job["created_at"])


def active_for(uid, url):
    for row in recent(uid, active=True):
        if row["input_payload"]["url"] == url:
            job = _check(row)
            if job["status"] in ACTIVE:
                return _summary(job)
    return None


def submit_reviewed(user, key, approval):
    """Validate the library selection before queueing, without persisting its token."""
    state = publication.trash.load(user)
    items = publication.library.documents(user, state)
    row = items.get(key)
    if not row or not row.get("r2_public_url") or not row.get("r2_object_key"):
        raise publication.Conflict("Select a previously published PDF.")
    pdf, saved, _ = publication.source(user, row["recipe_url"], state, items)
    if row != pdf:
        raise publication.Conflict(CHANGED)
    publication.check_approval(user, pdf, approval)
    if edit.generated_pdf_content_revision(saved) != pdf["info"].get("content_revision"):
        raise publication.Conflict(CHANGED)
    return submit(user, row["recipe_url"], None, edit.recipe_edit_revision(saved), settings.revision(saved),
                  force=True, reviewed=snapshot(saved))


def submit(user, url, options, revision, profile_revision, *, force=False, reviewed=None):
    from . import feedback_service
    uid = user["user_id"]
    if not url or uid != storage.active_user_id() or not revision:
        raise publication.Conflict("Reload the saved recipe to update its PDF.")
    request_key = _digest(url, revision, profile_revision, options, force)
    # Serialize just the compare-and-submit step. No rendering, R2, or queue I/O here.
    with process_lock(storage.workspace_data_root() / ".locks" / "pdf-submit", timeout_seconds=2):
        # Submission must fail closed if we cannot rule out a duplicate.
        active = [job for row in _recent(uid, active=True) if (job := _check(row))["status"] in ACTIVE]
        saved = edit.load_recipe_output_metadata(url) or {}
        if (saved.get("source_url") != url or saved.get("generated_pdf_private")
                or saved.get("generated_pdf_detached") or edit.recipe_edit_revision(saved) != revision
                or (reviewed and snapshot(saved) != reviewed)):
            raise publication.Conflict(CHANGED)
        for job in active:
            data = job["input_payload"]
            if data["url"] == url:
                if data["key"] == request_key and data["snapshot"] == snapshot(saved):
                    return _summary(job), saved
                raise publication.Conflict("Another version of this PDF is updating. Retry after it finishes.")
        if len(active) >= jobs.queued_limit_per_owner_type() + 1:
            raise publication.Conflict("Several PDFs are queued. Let one finish before starting another.")
        with workspace_write_lock("recipe-editor", timeout_seconds=2), edit._RECIPE_OUTPUT_WRITE_LOCK:
            current = edit.load_recipe_output_metadata(url) or {}
            if current != saved or (options is None and profile_revision != settings.revision(saved)):
                raise publication.Conflict(CHANGED)
            if options is not None:
                profile = settings.validate_save(saved, edit.load_recipe_output(url), options)
                if profile != saved.get(settings.FIELD):
                    edit.save_recipe_output(url, {**saved, settings.FIELD: profile})
                    saved = edit.load_recipe_output_metadata(url)
        try:
            muted = feedback_service.load_feedback_payload().get("notification_mutes", {}).get(uid, [])
        except feedback_service.FeedbackUnavailable:
            # Honor a possible opt-out even if preferences are temporarily unavailable.
            muted = ["recipe_pdfs"]
        payload = dict(url=url, key=request_key, snapshot=reviewed or snapshot(saved), force=force,
                       title=str(saved.get("recipe_title") or saved.get("title") or "Recipe")[:160],
                       notify="recipe_pdfs" not in muted)
        local = not queue.app_is_production() and not queue.redis_url_configured()
        job = jobs.create_job(TYPE, payload, user_id=uid, total_items=1,
                              queue_name=LOCAL if local else queue.queue_name_for_job(TYPE, payload))
    _POOL.submit(_dispatch, job)
    return _summary(job), saved


def run(job_id, payload):
    job = jobs.get_job(job_id)
    user = current_public_user()
    if not user or job["user_id"] != user["user_id"] or storage.active_user_id() != job["user_id"]:
        return jobs.fail_job(job_id, "The recipe account is unavailable.")

    def guard(saved):
        current = jobs.get_job(job_id)
        if not current or _check(current)["status"] != "running" or snapshot(saved) != payload["snapshot"]:
            raise publication.Conflict(CHANGED)

    try:
        jobs.update_job_progress(job_id, current_step="Updating shared PDF", progress_percent=20)
        result = publication.execute(user, url=payload["url"], interactive=True,
                                     force=payload["force"], guard=guard)
        if not result.get("public_url") or not publication.verified_preview_link(user, payload["url"]):
            raise publication.Conflict(CHANGED)
        return jobs.complete_job(job_id, {"reused": result.get("reused", False)}, "Shared PDF verified")
    except (publication.Conflict, publication.repairs.RepairStopped) as exc:
        return jobs.fail_job(job_id, str(exc))
    except Exception:
        return jobs.fail_job(job_id, "Could not verify publication. Check Recipe PDFs and retry.")


def inspect(user, ids):
    uid = user["user_id"]
    results = []
    for job_id in ids:
        job = jobs.get_job(job_id)
        if not job or job["job_type"] != TYPE or job["user_id"] != uid or uid != storage.active_user_id():
            continue
        job = _check(job)
        summary = _summary(job)
        if job["status"] not in ACTIVE:
            url = summary["url"]
            saved = edit.load_recipe_output_metadata(url) or {}
            info = publication.preview_status(user, url, saved)
            if info:
                info.update(settings=settings.saved_settings(saved), settings_revision=settings.revision(saved),
                            edit_revision=edit.recipe_edit_revision(saved))
            summary.update(publication=info, error=job["error_message"], reused=job["result_payload"].get("reused", False))
            if job["status"] == "completed" and info.get("status") != "current":
                summary.update(status="outdated", error=CHANGED)
        results.append(summary)
    return results
