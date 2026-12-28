import json
import secrets
from threading import Event, Lock, RLock

import click
from flask import current_app, g, session, stream_with_context
from PushShoppingList.services import pdf_duplicate_service as duplicates
from PushShoppingList.services import pdf_management_service as library
from PushShoppingList.services import pdf_publication_service as publication
from PushShoppingList.services import pdf_publication_jobs as pdf_jobs
from PushShoppingList.services.file_lock_service import workspace_write_lock
from PushShoppingList.services import pdf_trash_service as trash
from PushShoppingList.services import pdf_health_service as health
from PushShoppingList.services import pdf_repair_service as repairs
from PushShoppingList.services import pdf_share_service as shares
from PushShoppingList.services import admin_support_service as support
from PushShoppingList.services import user_management_service as management

from flask import Blueprint
from flask import Response
from flask import abort
from flask import jsonify
from flask import redirect
from flask import request
from flask import send_file
from flask import url_for

from PushShoppingList.services.pdf_share_service import create_pdf_share_link
from PushShoppingList.services.pdf_share_service import DEFAULT_SHARE_DAYS
from PushShoppingList.services.pdf_share_service import find_share_record
from PushShoppingList.services.pdf_share_service import managed_pdf_path
from PushShoppingList.services.pdf_share_service import share_owned_by
from PushShoppingList.services.pdf_share_service import record_share_access
from PushShoppingList.services.pdf_share_service import resolve_share_token
from PushShoppingList.services.pdf_share_service import revoke_share_token
from PushShoppingList.services.cloudflare_pdf_admin_service import scan_unlinked_cloudflare_pdfs
from PushShoppingList.services.cloudflare_pdf_admin_service import delete_unlinked_cloudflare_pdfs
from PushShoppingList.services.recipe_edit_service import recipe_pdf_kind_for_filename
from PushShoppingList.services.recipe_edit_service import recipe_url_for_pdf_filename
from PushShoppingList.services.recipe_edit_service import upload_local_pdf_path_to_cloudflare
from PushShoppingList.services.user_account_service import current_public_user
from PushShoppingList.services.user_account_service import is_admin_user


pdf_bp = Blueprint("pdf_bp", __name__)


_share_lock = RLock()


def require_pdf_account(wants_json=False):
    user = current_public_user()

    if user:
        return user

    if wants_json:
        return jsonify({
            "ok": False,
            "success": False,
            "error": "Sign in to manage PDF share links.",
        }), 401

    return redirect(url_for("main_bp.index", _anchor="userAccountSection"))


def require_pdf_admin():
    user = current_public_user()

    if not user:
        return jsonify({
            "ok": False,
            "success": False,
            "error": "Sign in to manage PDF storage.",
        }), 401

    if not support.active_admin(user):
        return jsonify({
            "ok": False,
            "success": False,
            "error": "Admin access is required.",
        }), 403

    return user


def pdf_share_url(token):
    return url_for("pdf_bp.share_pdf_route", token=token, _external=True)


_jobs = {}
_job_lock = Lock()


def health_documents(user):
    return library.documents(user, trash.load(user))


def process_document(user, pdf, history, approval, single, scanning=False):
    previous = health.saved_result(history, user, pdf)
    approved_content = pdf["info"].get("content_revision")
    repair = None
    if approval is not None:
        repair = {"at": shares.now_iso(), "outcome": "failed"}
        try:
            with workspace_write_lock("pdf-publication", timeout_seconds=2):
                current = health_documents(user).get(health.identity(user, pdf))
                if (not current or health.version(current) != health.version(pdf)
                        or current["info"].get("content_revision") != approved_content):
                    raise repairs.RepairStopped("The document changed. Check it again before repairing.")
                repairs.apply(user, current, previous, approval)
            repair.update(outcome="successful", message="Replacement verified.")
        except repairs.PartialRepair as exc:
            repair.update(outcome="partial", message=str(exc))
        except (repairs.RepairStopped, trash.Conflict) as exc:
            repair["message"] = str(exc)
        except Exception:
            repair["message"] = "Repair stopped. Recheck the affected copies before retrying."
        # Re-read the actual destinations, including partial failures.
        g.pop("_recipe_edit_output_index", None)
        pdf = health_documents(user).get(health.identity(user, pdf), pdf)
    try:
        result = health.check(user, pdf, previous if not single and not repair else None, reuse=scanning)
        result["steps"] = repairs.operations(pdf, result)
    except Exception:
        result = dict(health.verdict("temporary", "Unable to complete this check. Try again."), checks={})
    if repair and result["status"] != "healthy" and repair["outcome"] == "successful":
        repair.update(outcome="partial", message="Replacement saved. Some destinations still need review.")
    if (repair and repair["outcome"] == "successful" and health.kind(pdf) == health.GENERATED
            and pdf["r2_public_url"] and pdf["local_available"]):
        # Only a byte-for-byte verified repair may clear a failed publication.
        try:
            with workspace_write_lock("pdf-publication", timeout_seconds=2):
                current = health_documents(user).get(health.identity(user, pdf))
                if (not current or health.version(current) != health.version(pdf)
                        or current["info"].get("content_revision") != approved_content):
                    raise trash.Conflict("The document changed. Check the stored copies again.")
                # A repair may have simply copied old bytes. It cannot upgrade
                # a past layout or approve new settings without rendering them.
                entry = publication.record(user, current)
                if ("regenerate" in previous.get("steps", []) or
                        (publication.current_revision(entry, current["info"])
                         and entry.get("sha256") == result["checks"]["local"].get("sha256"))):
                    publication.record_verified(user, current, result)
        except (trash.Conflict, TimeoutError):
            repair.update(outcome="partial", message="Replacement saved. Check cloud storage again.")
    return health.remember(history, user, pdf, result, repair)


def job_stream(user, documents, history, approvals, all_files, job):
    def line(**fields):
        return json.dumps(fields) + "\n"

    yield line(event="start", job=job[0], total=len(documents))
    done = 0
    scanning = job[2] == "duplicates"
    profiles = {}
    for key, pdf in documents.items():
        if job[1].is_set():
            break
        yield line(event="checking", id=key)
        if job[1].is_set():
            break
        try:
            result = health.saved_result(history, user, pdf) if scanning else {}
            if not result.get("checks") or pdf["r2_object_key"] or pdf["r2_public_url"]:
                result = process_document(user, pdf, history, approvals.get(key), not all_files, scanning)
            if scanning:
                profiles[key] = duplicates.profile(pdf, result)
        except Exception:
            result = dict(health.verdict("temporary", "Could not save this check. Check the document again."),
                          checks={})
        done += 1
        yield line(event="result", id=key, health=result, done=done,
                   cloud_state=publication.cloud_state(user, pdf, result))
    completed = done == len(documents)
    if scanning:
        state = trash.load(user)
        if completed:
            state.update(scanned=shares.now_iso(), profiles=profiles)
        trash.record(user, state, "duplicates", "", "completed" if completed else "cancelled", str(done))
    if completed and all_files and not scanning:
        history["last_scan"] = shares.now_iso()
        health.atomic_write_json(health.cache_path(user), history)
    yield line(event="finish", cancelled=not completed, last_scan=history.get("last_scan"))


@pdf_bp.post("/pdfs/health")
def pdf_health_route():
    from PushShoppingList.routes.account_routes import same_origin

    user = require_pdf_admin()
    if not isinstance(user, dict):
        return user
    payload = request.get_json(silent=True)
    if not same_origin() or not management.valid_token(request.headers.get("X-CSRF-Token")):
        return jsonify(error="Reopen Recipe PDFs to refresh your session."), 403
    if not isinstance(payload, dict):
        return jsonify(error="Expected a PDF health request."), 400
    action = payload.get("action")
    owner = user["user_id"]
    if action == "cancel":
        with _job_lock:
            job = _jobs.get(owner)
            if job and job[0] == payload.get("job") and job[2] in ("scan", "duplicates"):
                job[1].set()
        return jsonify(ok=True)
    if action not in ("scan", "preview", "repair", "duplicates"):
        return jsonify(error="Unknown PDF action."), 400

    all_files = action == "duplicates" or action == "scan" and "ids" not in payload
    ids = payload.get("ids")
    if not all_files and (not isinstance(ids, list) or not ids or not all(isinstance(k, str) for k in ids)):
        return jsonify(error="Select at least one document."), 400
    approvals = payload.get("approvals", {}) if action == "repair" else {}
    if action == "repair" and (payload.get("confirm") is not True or not isinstance(approvals, dict)
                               or any(not isinstance(approvals.get(k), str) for k in ids)):
        return jsonify(error="Preview and confirm each repair first."), 400
    documents = health_documents(user)
    if not all_files:
        if not set(ids).issubset(documents):
            return jsonify(error="A selected document is no longer available."), 404
        documents = {key: documents[key] for key in ids}
    history = health.history(user)
    if action == "preview":
        plans = []
        for pdf in documents.values():
            plan = repairs.preview(user, pdf, health.saved_result(history, user, pdf))
            if plan:
                plans.append(plan)
        return jsonify(plans=plans, skipped=len(documents) - len(plans))

    job = (secrets.token_urlsafe(16), Event(), action)
    with _job_lock:
        if owner in _jobs:
            return jsonify(error="A PDF check or repair is already running."), 409
        _jobs[owner] = job

    def release():
        with _job_lock:
            if _jobs.get(owner) is job:
                _jobs.pop(owner)

    def stream():
        try:
            yield from job_stream(user, documents, history, approvals, all_files, job)
        finally:
            release()

    response = Response(stream_with_context(stream()), mimetype="application/x-ndjson",
                        headers={"X-Accel-Buffering": "no", "Cache-Control": "private, no-store"})
    response.call_on_close(release)
    return response


def _library_action(user, payload):
    state = trash.load(user)
    action, operation = payload.get("action"), payload.get("operation")
    if not isinstance(operation, str) and operation is not None:
        raise trash.Conflict("Unknown action.")
    items = library.documents(user, state, trashed=operation in ("restore", "delete"))
    if action == "review":
        groups = duplicates.snapshot(user, items, state, health.history(user))["groups"]
        group = next((g for g in groups if g["id"] == payload.get("group")), None)
        choice = payload.get("choice")
        if not group or choice not in ("keep", "dismiss", "reviewed", "undo", "protect", "unprotect"):
            raise trash.Conflict("The comparison changed. Scan again.")
        if choice == "protect":
            if payload.get("id") not in group["ids"]:
                raise trash.Conflict("Choose a PDF in this comparison.")
            state.setdefault("keepers", {})[group["id"]] = payload["id"]
        elif choice == "unprotect":
            state.get("keepers", {}).pop(group["id"], None)
        elif choice == "undo":
            state["reviews"].pop(group["id"], None)
        else:
            state["reviews"][group["id"]] = choice
        trash.record(user, state, "review", group["id"], detail=choice)
        return jsonify(ok=True)

    ids = payload.get("ids")
    if (not isinstance(ids, list) or not 1 <= len(ids) <= 200 or
            not all(isinstance(k, str) for k in ids) or len(set(ids)) != len(ids)):
        raise trash.Conflict("Select 1–200 distinct PDFs.")
    if not set(ids).issubset(items):
        return jsonify(error="A selected PDF is no longer available. Reload the library."), 404
    if action == "rename" and len(ids) == 1 and operation is None:
        trash.rename(user, state, ids[0], payload.get("title"))
        return jsonify(ok=True)
    if action == "download" and operation is None:
        stream = library.download(user, [items[k] for k in ids])
        response = send_file(stream, as_attachment=True, download_name="recipe-pdfs.zip", mimetype="application/zip")
        response.cache_control.no_store = True
        response.call_on_close(stream.close)
        return response

    if operation not in library.ACTIONS or action not in ("preview", "apply"):
        raise trash.Conflict("Unknown PDF action.")
    approvals = payload.get("approvals")
    if action == "apply" and (payload.get("confirm") is not True or not isinstance(approvals, dict)
                              or any(not isinstance(approvals.get(k), str) for k in ids)):
        raise trash.Conflict("Preview and confirm every selected document first.")

    protected = set()
    if operation in ("trash", "trash_cloud"):
        for group in duplicates.snapshot(user, items, state, health.history(user))["groups"]:
            if group["keep"] and (group["protected"] or len(ids) > 1):
                protected.add(group["keep"])
            if set(group["ids"]).issubset(ids):
                protected.add(group["keep"] or group["ids"][0])
    plans, results = [], []
    for key in ids:
        pdf = items[key]
        outcome = {"id": key, "title": trash.title(state, key, pdf)}
        try:
            if key in protected:
                raise trash.Conflict("This copy is protected. Review your choice in Compare PDFs.")
            if action == "preview":
                plans.append(library.preview(user, state, operation, key, pdf))
                continue
            library.apply(user, state, operation, key, pdf, approvals[key])
            outcome.update(status="completed")
        except (trash.Conflict, repairs.RepairStopped) as exc:
            outcome.update(status="skipped" if action == "preview" else "failed", message=str(exc))
        except Exception:
            outcome.update(status="failed", message="Could not verify or complete this operation. Check storage and retry.")
        if action == "apply" and outcome["status"] != "completed":
            trash.record(user, state, operation, key, outcome["status"], outcome["message"])
        results.append(outcome)
    return jsonify(plans=plans, results=results)


@pdf_bp.post("/pdfs/management")
def manage_pdfs():
    from PushShoppingList.routes.account_routes import same_origin

    user = require_pdf_admin()
    if not isinstance(user, dict):
        return user
    if not same_origin() or not management.valid_token(request.headers.get("X-CSRF-Token")):
        return jsonify(error="Reopen Recipe PDFs to refresh your session."), 403
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Expected a PDF management request."), 400
    owner = user["user_id"]
    with _job_lock:
        if owner in _jobs:
            return jsonify(error="A PDF operation is already running."), 409
        _jobs[owner] = ("", Event(), "management")
    try:
        with _share_lock, workspace_write_lock("pdf-publication", timeout_seconds=2):
            return _library_action(user, payload)
    except (trash.Conflict, repairs.RepairStopped) as exc:
        return jsonify(error=str(exc)), 409
    except Exception:
        return jsonify(error="Could not complete the request. Check storage and refresh the library."), 500
    finally:
        with _job_lock:
            _jobs.pop(owner, None)


@pdf_bp.get("/pdfs/diagnostics")
def pdf_diagnostics():
    from PushShoppingList.services import pdf_diagnostics_service as diagnostics

    user = require_pdf_admin()
    if not isinstance(user, dict):
        return user
    try:
        return jsonify(diagnostics.report(user)), 200, {"Cache-Control": "private, no-store"}
    except trash.Conflict as exc:
        return jsonify(error=str(exc)), 409
    except (OSError, ValueError):
        return jsonify(error="Could not inspect the saved PDFs. Check storage and retry."), 500


@pdf_bp.get("/pdfs/publication/session")
def publication_session():
    user = require_pdf_account(wants_json=True)
    if not isinstance(user, dict):
        return user
    return jsonify(csrf=management.csrf_token(), viewer_user_id=user["user_id"]), 200, {"Cache-Control": "private, no-store"}


@pdf_bp.post("/pdfs/publication/jobs")
def publication_status():
    from PushShoppingList.routes.account_routes import same_origin
    user = require_pdf_account(wants_json=True)
    if not isinstance(user, dict):
        return user
    if (not same_origin() or not management.valid_token(request.headers.get("X-CSRF-Token"))
            or request.headers.get("X-Viewer-User-Id") != user["user_id"]):
        return jsonify(error="Refresh your recipe to continue."), 403
    ids = request.get_json(silent=True)
    if (not isinstance(ids, list) or not 0 < len(ids) <= 20
            or not all(isinstance(value, str) and 0 < len(value) <= 64 for value in ids)):
        return jsonify(error="Select PDF jobs to check."), 400
    return jsonify(ok=True, viewer=user["user_id"], jobs=pdf_jobs.inspect(user, set(ids))), 200, {
        "Cache-Control": "private, no-store"}


@pdf_bp.post("/pdfs/publication/link", defaults={"lookup": True})
@pdf_bp.post("/pdfs/publication/settings", defaults={"save_settings": True})
@pdf_bp.post("/pdfs/publication")
def publish_pdf(lookup=False, save_settings=False):
    from PushShoppingList.routes.account_routes import same_origin
    from PushShoppingList.services.recipe_preview_service import RecipePreviewError

    user = require_pdf_account(wants_json=True)
    if not isinstance(user, dict):
        return user
    if not same_origin() or not management.valid_token(request.headers.get("X-CSRF-Token")):
        return jsonify(error="Refresh your recipe to continue."), 403
    if request.headers.get("X-Viewer-User-Id", user["user_id"]) != user["user_id"]:
        return jsonify(error="Account changed. Reload the recipe."), 403
    payload = request.get_json(silent=True)
    settings = None
    if save_settings:
        if request.headers.get("X-Viewer-User-Id") != user["user_id"]:
            return jsonify(error="Account changed. Reload the recipe."), 403
        if (not isinstance(payload, dict) or set(payload) != {"url", "settings"}
                or not isinstance(payload["settings"], dict)):
            return jsonify(error="Select a saved recipe and PDF settings."), 400
        settings = payload.pop("settings")
    if not isinstance(payload, dict) or set(payload) - {"url", "id", "approval", "plan", "preference", "action"} or not all(
            isinstance(value, str) for value in payload.values()):
        return jsonify(error="Use a saved recipe or a library document."), 400
    if lookup:
        # POST keeps recipe URLs out of request logs. A miss never starts a job.
        if not payload.get("url") or set(payload) - {"url", "id"} or ("id" in payload and not payload["id"]):
            return jsonify(error="Select a saved recipe."), 400
        cached = publication.verified_result(user, payload["url"], key=payload.get("id", ""), allow_outdated=True)
        return jsonify(ok=True, reused=bool(cached), public_url=cached["public_url"] if cached else "",
                       **({"outdated":True} if cached and cached["outdated"] else {})), 200, {
            "Cache-Control": "private, no-store"
        }
    if "action" in payload and (payload["action"] not in ("review", "verify") or set(payload) != {"action", "id"}):
        return jsonify(error="Select one document to review."), 400
    if "plan" in payload and (not is_admin_user(user) or payload["plan"] not in ("missing", "outdated")):
        return jsonify(error="This library operation is unavailable."), 403
    owner = user["user_id"]
    background = request.headers.get("Prefer") == "respond-async"
    reviewed = background and set(payload) == {"id", "approval"} and is_admin_user(user)
    if background:
        if request.headers.get("X-Viewer-User-Id") != owner:
            return jsonify(error="Account changed. Reload the recipe."), 403
        if not reviewed and (set(payload) != {"url"} or not payload["url"]):
            return jsonify(error="Select one saved recipe."), 400
    else:
        with _job_lock:
            if owner in _jobs:
                return jsonify(error="A PDF operation is already running. Please retry shortly."), 409
            _jobs[owner] = ("", Event(), "publication")
    try:
        if background:
            if reviewed:
                job, _ = pdf_jobs.submit_reviewed(user, payload["id"], payload["approval"])
                return jsonify(ok=True, viewer=owner, job=job), 202, {"Cache-Control": "private, no-store"}
            from PushShoppingList.services import recipe_pdf_settings
            job, saved = pdf_jobs.submit(user, payload["url"], settings, request.headers.get("X-Recipe-Revision"),
                                        request.headers.get("X-PDF-Settings-Revision"),
                                        force=request.headers.get("X-PDF-Regenerate") == "1")
            return jsonify(ok=True, viewer=owner, job=job, settings=recipe_pdf_settings.saved_settings(saved),
                           settings_revision=recipe_pdf_settings.revision(saved)), 202, {
                               "Cache-Control": "private, no-store"}
        if "plan" in payload:
            return jsonify(publication.plan(user, payload["plan"]))
        if "preference" in payload:
            if payload["preference"] not in ("private", "manual"):
                return jsonify(error="Unknown publication setting."), 400
            publication.preference(user, payload.get("id"), payload["preference"] == "private")
            return jsonify(ok=True)
        result = publication.execute(user, url=payload.get("url", ""), key=payload.get("id", ""),
                                     settings=settings,
                                     approval=payload.get("approval", ""), interactive=True,
                                     review=payload.get("action") == "review", verify=payload.get("action") == "verify")
        if "confirmation" in result:
            return jsonify(result)
        return jsonify(ok=True, cached=result["cached"], reused=result.get("reused", False), public_url=result["public_url"])
    except RecipePreviewError as exc:
        return jsonify(error=str(exc)), exc.status
    except (trash.Conflict, repairs.RepairStopped) as exc:
        return jsonify(error=str(exc)), 409
    except TimeoutError:
        return jsonify(error="Another PDF is being saved. Please retry shortly."), 409
    except Exception:
        current_app.logger.exception("Generated recipe publication failed")
        return jsonify(error="Could not verify publication. Check Recipe PDFs and retry."), 500
    finally:
        if not background:
            with _job_lock:
                _jobs.pop(owner, None)


@pdf_bp.cli.command("cleanup-trash")
@click.option("--user-id", required=True)
@click.option("--apply", is_flag=True, help="Permanently delete eligible expired PDFs. Default is dry run.")
def cleanup_pdf_trash(user_id, apply):
    """Optional maintenance command. Never runs on startup or page load."""
    with current_app.test_request_context("/"):
        session["user_id"] = user_id
        user = require_pdf_admin()
        if not isinstance(user, dict) or user["user_id"] != user_id:
            raise click.ClickException("An existing PDF administrator is required.")
        state = trash.load(user)
        items = library.documents(user, state, trashed=True)
        for key, entry in list(state["trash"].items()):
            expired = shares.parse_iso_datetime(entry["expires"])
            if not expired or expired > shares.utc_now():
                continue
            try:
                plan = library.preview(user, state, "delete", key, items[key])
                if plan["links"] or plan["public"] or not entry["backups"]:
                    raise trash.Conflict("Manual review required.")
                if apply:
                    library.apply(user, state, "delete", key, items[key], plan["approval"])
                click.echo(key[:12] + (" deleted" if apply else " eligible"))
            except Exception:
                if apply:
                    trash.record(user, state, "cleanup", key, "skipped", "Manual review required.")
                click.echo(key[:12] + " skipped")

@pdf_bp.route("/pdfs")
def pdfs_route():
    return redirect(url_for("main_bp.index", _anchor="recipePdfs"))


@pdf_bp.route("/pdfs/view/<path:pdf_filename>")
def view_pdf_route(pdf_filename):
    account_response = require_pdf_account()

    if not isinstance(account_response, dict):
        return account_response

    pdf_path = managed_pdf_path(pdf_filename, account_response, request.args.get("storage", "legacy"))

    if not pdf_path or not pdf_path.is_file():
        abort(404)

    return send_file(
        pdf_path,
        mimetype="application/pdf",
        as_attachment=request.args.get("download") == "1",
        download_name=pdf_path.name,
        max_age=0,
    )


@pdf_bp.route("/pdfs/share", methods=["POST"])
def create_pdf_share_route():
    account_response = require_pdf_account(wants_json=True)

    if not isinstance(account_response, dict):
        return account_response

    payload = request.get_json(silent=True) or {}
    pdf_filename = str(payload.get("pdf_filename") or request.form.get("pdf_filename") or "").strip()
    days = payload.get("expires_days", DEFAULT_SHARE_DAYS)
    allow_download = payload.get("allow_download", True)
    if type(days) is not int or days not in (1, 7, 30) or not isinstance(allow_download, bool):
        return jsonify(ok=False, error="Choose a valid expiration and download setting."), 400

    with _share_lock:
        result = create_pdf_share_link(
            pdf_filename, current_user=account_response, expires_days=days, allow_download=allow_download,
            storage=payload.get("storage") or "legacy",
        )

    if not result.get("ok"):
        return jsonify({
            "ok": False,
            "success": False,
            "error": result.get("error", "Unable to create PDF share link."),
        }), 400

    record = result["record"]
    return jsonify({
        "ok": True,
        "success": True,
        "created": bool(result.get("created")),
        "share_url": pdf_share_url(record["token"]),
        "created_at": record.get("created_at"),
        "expires_at": record.get("expires_at"),
        "allow_download": bool(record.get("allow_download", True)),
        "token": record["token"],
    })


@pdf_bp.route("/pdfs/share/revoke", methods=["POST"])
def revoke_pdf_share_route():
    account_response = require_pdf_account(wants_json=True)

    if not isinstance(account_response, dict):
        return account_response

    payload = request.get_json(silent=True) or {}
    token = str(payload.get("token") or request.form.get("token") or "").strip()
    with _share_lock:
        record = find_share_record(token)
        if not record or not share_owned_by(record, account_response):
            return jsonify(ok=False, error="Share link was not found."), 404
        result = revoke_share_token(token)

    if not result.get("ok"):
        return jsonify({
            "ok": False,
            "success": False,
            "error": result.get("error", "Unable to revoke PDF share link."),
        }), 404

    return jsonify({
        "ok": True,
        "success": True,
    })


@pdf_bp.route("/pdfs/cloudflare_upload", methods=["POST"])
def upload_pdf_to_cloudflare_route():
    account_response = require_pdf_account(wants_json=True)

    if not isinstance(account_response, dict):
        return account_response

    payload = request.get_json(silent=True) or {}
    pdf_filename = str(payload.get("pdf_filename") or request.form.get("pdf_filename") or "").strip()
    pdf_path = managed_pdf_path(pdf_filename, account_response, payload.get("storage", "legacy"))

    if not pdf_path or not pdf_path.is_file():
        return jsonify({
            "ok": False,
            "success": False,
            "error": "PDF file was not found.",
        }), 400

    recipe_url = recipe_url_for_pdf_filename(pdf_path.name)
    pdf_kind = recipe_pdf_kind_for_filename(pdf_path.name)
    if pdf_kind == health.GENERATED:
        return jsonify(ok=False, error="Use Manage Sharing to publish the saved generated recipe."), 409
    # App links and the library's Download action still depend on the local file.
    result = upload_local_pdf_path_to_cloudflare(pdf_path, url=recipe_url, pdf_kind=pdf_kind, keep_local=True)
    if result.get("remote_uploaded") and not result.get("ok"):
        return jsonify(ok=False, success=False, error=(
            "Cloudflare received this PDF, but its link could not be saved. "
            "The PDF may be public. Check storage before retrying."
        )), 502
    if not result.get("ok") or not result.get("pdf_public_url"):
        return jsonify(ok=False, success=False, error="Could not publish this PDF. Check its storage settings."), 400
    return jsonify(ok=True, success=True, pdf_public_url=result["pdf_public_url"],
                   uploaded_at=result.get("uploaded_at", ""),
                   pdf_object_key=result.get("pdf_object_key", ""))


def cloudflare_unlinked_pdf_scan_response():
    account_response = require_pdf_admin()

    if not isinstance(account_response, dict):
        return account_response

    result = scan_unlinked_cloudflare_pdfs()
    if management.valid_token(request.headers.get("X-CSRF-Token")):
        support.record_maintenance(account_response, "scan_unlinked_pdfs", result)
    return jsonify(result), 200 if result.get("ok") else 400


def selected_cloudflare_pdf_object_keys_from_request():
    payload = request.get_json(silent=True) or {}
    object_keys = (
        payload.get("object_keys")
        or payload.get("pdf_object_keys")
        or payload.get("object_key")
    )

    if object_keys is None:
        object_keys = (
            request.form.getlist("object_keys")
            or request.form.getlist("pdf_object_keys")
            or request.form.get("object_key")
        )

    return object_keys


def cloudflare_unlinked_pdf_delete_response():
    account_response = require_pdf_admin()

    if not isinstance(account_response, dict):
        return account_response

    if not management.valid_token(request.headers.get("X-CSRF-Token")):
        return jsonify(ok=False, error="Refresh System Maintenance before deleting PDFs."), 403
    result = delete_unlinked_cloudflare_pdfs(selected_cloudflare_pdf_object_keys_from_request())
    support.record_maintenance(account_response, "delete_unlinked_pdfs", result)
    return jsonify(result), 200 if result.get("ok") else 400


@pdf_bp.route("/pdfs/cloudflare_unlinked", methods=["GET"])
def cloudflare_unlinked_pdfs_route():
    return cloudflare_unlinked_pdf_scan_response()


@pdf_bp.route("/pdfs/cloudflare_unlinked/delete", methods=["POST"])
def delete_cloudflare_unlinked_pdfs_route():
    return cloudflare_unlinked_pdf_delete_response()


@pdf_bp.route("/pdfs/cloudflare_orphans", methods=["GET"])
def cloudflare_orphan_pdfs_route():
    return cloudflare_unlinked_pdf_scan_response()


@pdf_bp.route("/pdfs/cloudflare_orphans/delete", methods=["POST"])
def delete_cloudflare_orphan_pdfs_route():
    return cloudflare_unlinked_pdf_delete_response()


@pdf_bp.route("/share/pdf/<token>")
def share_pdf_route(token):
    result = resolve_share_token(token)

    if not result.get("ok"):
        return Response(result.get("error", "PDF share link is not available."), status=result.get("status", 404))

    with _share_lock:
        record_share_access(token)
    record = result["record"]

    return send_file(
        result["pdf_path"],
        mimetype="application/pdf",
        as_attachment=False,
        download_name=record.get("original_filename") or record.get("pdf_filename"),
        max_age=0,
    )


@pdf_bp.route("/share/pdf/<token>/download")
def download_shared_pdf_route(token):
    result = resolve_share_token(token)

    if not result.get("ok"):
        return Response(result.get("error", "PDF share link is not available."), status=result.get("status", 404))

    record = result["record"]
    if not record.get("allow_download", True):
        return Response("PDF download is not enabled for this share link.", status=403)

    with _share_lock:
        record_share_access(token)
    return send_file(
        result["pdf_path"],
        mimetype="application/pdf",
        as_attachment=True,
        download_name=record.get("original_filename") or record.get("pdf_filename"),
        max_age=0,
    )
