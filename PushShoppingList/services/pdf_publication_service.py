"""Publish a saved generated recipe, independently of source PDFs and app links."""
import json
import shutil
import tempfile
from pathlib import Path

from flask import current_app
from itsdangerous import BadSignature, URLSafeTimedSerializer

from PushShoppingList.services import cloudflare_r2_storage as r2
from PushShoppingList.services import pdf_health_service as health
from PushShoppingList.services import pdf_management_service as library
from PushShoppingList.services import pdf_repair_service as repairs
from PushShoppingList.services import pdf_share_service as shares
from PushShoppingList.services import pdf_trash_service as trash
from PushShoppingList.services import recipe_edit_service as edit
from PushShoppingList.services import recipe_extract_service as extract
from PushShoppingList.services import storage_service as storage
from PushShoppingList.services.durable_document_runtime_service import atomic_write_json
from PushShoppingList.services.file_lock_service import workspace_write_lock

GENERATED = health.GENERATED
Conflict = trash.Conflict
LAYOUT = 6


def journal(user, pdf):
    return trash.root(user) / "publication" / (health.identity(user, pdf) + ".json")


def record(user, pdf):
    path = journal(user, pdf)
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {"status": "failed"}


def current_revision(entry, info):
    if entry.get("layout") != LAYOUT or not entry.get("revision"):
        return False
    # Saving a cookbook category does not change the recipe edit stamp.
    return bool(entry.get("content_revision") and entry["content_revision"] == info.get("content_revision"))


def cloud_state(user, pdf, result):
    """Read-only projection. Opening the library never probes or writes R2."""
    if pdf["info"].get("private"):
        return "private"
    entry = record(user, pdf)
    if entry.get("status") in ("pending", "failed"):
        return entry["status"]
    if not pdf["r2_object_key"] and not pdf["r2_public_url"]:
        return "local"
    checks = result.get("checks", {})
    cloud = checks.get("cloud", {})
    public = checks.get("public", {})
    if cloud.get("status") == "missing" or public.get("status") == "missing":
        return "missing"
    if any(c.get("status") in ("invalid", "corrupted", "broken", "denied") for c in (cloud, public)):
        return "failed"
    if entry.get("revision") and not current_revision(entry, pdf["info"]):
        return "outdated"
    if cloud.get("status") == public.get("status") == "healthy" and cloud.get("sha256"):
        if any(c and c.get("sha256") != cloud["sha256"] for c in (public, checks.get("local"))):
            return "outdated"
        if health.kind(pdf) == GENERATED and not entry.get("revision"):
            return "review"
        return "synced"
    return "unchecked"


def preference(user, key, private):
    with workspace_write_lock("pdf-publication", timeout_seconds=2), edit._RECIPE_OUTPUT_WRITE_LOCK:
        pdf = library.documents(user, trash.load(user)).get(key)
        if (not pdf or health.kind(pdf) != GENERATED or health.scope(pdf) != "workspace"
                or not pdf["local_available"] or pdf["r2_object_key"] or pdf["r2_public_url"]
                or storage.active_user_id() != user["user_id"]):
            raise Conflict("Only local generated recipes can change this setting.")
        saved = health.recipe(pdf)
        if not saved or saved.get("generated_pdf_detached"):
            raise Conflict("The saved recipe is unavailable.")
        edit.save_recipe_output(pdf["recipe_url"], {**saved, "generated_pdf_private": private})
        atomic_write_json(journal(user, pdf), {"status": "local"})


def verified_result(user, url, *, key="", allow_outdated=False):
    """Resolve one generated document using only local, previously verified evidence.

    Reading a recipe must never enumerate the library, publish a file or contact R2.
    """
    if not url or not user.get("user_id") or storage.active_user_id() != user["user_id"]:
        return None
    try:
        path = edit.recipe_pdf_path(url, GENERATED)
        pdf = {"recipe_url": url, "storage": "workspace", "info": {"pdf_kind": GENERATED},
               "pdf_filename": path.name}
        identity = health.identity(user, pdf)
        if (key and key != identity) or path.is_symlink() or path.parent.is_symlink():
            return None
        attempt = entry = record(user, pdf)
        if allow_outdated and attempt.get("status") in ("failed", "pending"):
            entry = attempt.get("last_verified") or {}
        if entry.get("status") != "synced":
            return None
        state = trash.load(user)
        if identity in state["trash"] or identity in state.get("pending_cloud_trash", {}):
            return None
        saved = health.recipe(pdf)
        if not saved or saved.get("generated_pdf_detached") or saved.get("generated_pdf_private"):
            return None
        info = pdf["info"]
        info["revision"] = edit.recipe_pdf_revision(saved)
        info["content_revision"] = edit.generated_pdf_content_revision(saved)
        current = current_revision(entry, info)
        if not current and not allow_outdated:
            return None
        meta = edit.normalize_recipe_pdf_storage_metadata(saved, GENERATED)
        pdf.update(r2_object_key=meta["object_key"], r2_public_url=meta["public_url"])
        pdf["info"].update(meta)
        digest = entry.get("sha256")
        checks = health.history(user)["documents"].get(identity, {}).get("checks", {})
        if (not digest or meta.get("sha256") != digest or repairs.generated_reference_conflict(saved, pdf)
                or any(checks.get(name, {}).get("sha256") != digest or checks[name].get("status") != "healthy"
                       for name in ("cloud", "public"))):
            return None
        if meta["public_url"] and meta["public_url"] == health.public_destination(repairs.canonical_key(pdf)):
            result = edit.recipe_pdf_cloudflare_result(url, meta, True, pdf_path=path, pdf_kind=GENERATED)
            if allow_outdated:
                result.update(outdated=not current, publication=entry, attempt=attempt.get("status"))
            return result
    except (Conflict, OSError, ValueError, KeyError, TypeError):
        pass  # An unavailable PDF must not prevent viewing the recipe.
    return None


def verified_preview_link(user, url):
    return (verified_result(user, url) or {}).get("public_url", "")


def preview_status(user, url, saved):
    """Compare this recipe with the last verified publication without any network calls."""
    from PushShoppingList.services import recipe_pdf_settings as settings
    if (not url or user.get("user_id") != storage.active_user_id() or saved.get("source_url") != url
            or saved.get("generated_pdf_private") or saved.get("generated_pdf_detached")):
        return {}
    result = verified_result(user, url, allow_outdated=True)
    if not result:
        pdf = {"recipe_url":url, "storage":"workspace", "info":{"pdf_kind":GENERATED},
               "pdf_filename":edit.recipe_pdf_path(url, GENERATED).name}
        attempt = record(user, pdf)
        failed = attempt.get("status") == "failed" or bool(edit.normalize_recipe_pdf_storage_metadata(saved, GENERATED)["public_url"])
        return {"status":"failed" if failed else "missing"}
    entry = result["publication"]
    reasons = []
    if entry.get("layout") != LAYOUT:
        reasons.append("PDF layout updated")
    elif result["outdated"]:
        old = entry.get("fields", {})
        reasons = [name + (" updated" if name == "Combined ingredient layout" else " changed")
                   for name, digest in settings.print_fields(saved).items()
                   if old.get(name) != digest] or ["Recipe changed"]
    return {"public_url": result["public_url"], "published_settings": entry.get("settings"),
            "status": "failed" if result["attempt"] == "failed" else "outdated" if reasons else "current",
            "reasons": reasons}


def existing_link(user, url):
    """Legacy GETs may read an existing verified copy but never start a publication."""
    cached = verified_result(user, url, allow_outdated=True)
    if cached:
        cached.pop("publication", None)
        return cached
    return {"ok": False, "success": False, "error": "Use Update PDF to publish the saved recipe."}


def source(user, url, state, items, *, allow_archive=False):
    if not url or user["user_id"] != storage.active_user_id():
        raise Conflict("Open a saved recipe in your own workspace first.")
    saved = edit.load_recipe_output_metadata(url) or {}
    if saved.get("source_url") != url or saved.get("generated_pdf_detached"):
        raise Conflict("The saved recipe or generated document is unavailable.")
    path = Path(edit.recipe_pdf_path(url, GENERATED))
    candidates = [p for p in items.values() if p["recipe_url"] == url and health.kind(p) == GENERATED]
    metadata = edit.normalize_recipe_pdf_storage_metadata(saved, GENERATED)
    pdf = candidates[0] if candidates else {
        "recipe_url": url, "pdf_filename": path.name, "storage": "workspace",
        "info": {"pdf_kind": GENERATED, "revision": edit.recipe_pdf_revision(saved),
                 "content_revision": edit.generated_pdf_content_revision(saved)},
        "r2_object_key": "", "r2_public_url": "", "r2_uploaded_at": "",
        "local_available": False, "size": 0, "active_share": None,
        "title": saved.get("recipe_title") or saved.get("title") or "Recipe",
    }
    key = health.identity(user, pdf)
    if key in state["trash"] or key in state.get("pending_cloud_trash", {}):
        raise Conflict("Restore this PDF from Trash before publishing it.")
    if (len(candidates) > 1 or health.scope(pdf) != "workspace" or library.local_path(user, pdf) != path.resolve()
            or path.is_symlink() or path.exists() != pdf["local_available"]
            or metadata.get("object_key", "") != pdf["r2_object_key"]
            or metadata.get("public_url", "") != pdf["r2_public_url"]
            or pdf["info"].get("revision") != edit.recipe_pdf_revision(saved)):
        raise Conflict("Could not identify one matching workspace PDF. Review its recipe and storage.")
    if saved.get("generated_pdf_private"):
        raise Conflict("This PDF was kept private. Change its sharing preference before publishing.")
    conflict = repairs.generated_reference_conflict(saved, pdf)
    if conflict:
        raise Conflict(conflict)
    evidence = extract._recipe_pdf_expected_evidence(saved)
    if not evidence["title"] or not evidence["ingredients"] or not evidence["instructions"]:
        # A prior menu export can outlive its structured recipe. Only an
        # explicit open may publish that exact file. Never render a stub.
        if not (allow_archive and saved.get("recipe_status") == "stub" and pdf["local_available"]):
            raise Conflict("Save a recipe title, ingredients and instructions before publishing a PDF.")
        archive = health.inspect_file(path, pdf, saved)
        if not archive.get("menu_archive"):
            raise Conflict("This saved recipe is incomplete and its existing PDF could not be verified. Review the recipe before sharing.")
        pdf["archive_sha256"] = archive["sha256"]
    if pdf["r2_object_key"] or pdf["r2_public_url"]:
        target = repairs.canonical_key(pdf)
        if not target or pdf["r2_public_url"] != health.public_destination(target):
            raise Conflict("The saved Cloudflare destination needs review.")
    return pdf, saved, path


def signature(user, pdf):
    return health.digest(health.identity(user, pdf), health.version(pdf), LAYOUT,
                         pdf["info"].get("content_revision"), pdf.get("archive_sha256"))


def signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="recipe-publication-v1")


def proposal(user, pdf):
    return {"id": health.identity(user, pdf), "title": pdf["title"],
            "existing_export": bool(pdf.get("archive_sha256")),
            "new_public": not bool(pdf["r2_public_url"]), "approval": signer().dumps(signature(user, pdf))}


def check_approval(user, pdf, approval):
    try:
        if not approval or signer().loads(approval, max_age=900) != signature(user, pdf):
            raise BadSignature("Changed")
    except BadSignature:
        raise Conflict("The publication preview expired or changed. Review it again.")


def scan_outdated(user, items, state, history):
    """Read local publication evidence only. Never approve creating a public link here."""
    counts = dict(checked=0, current=0, outdated=0, review=0, private=0, unpublished=0,
                  missing=0, invalid=0, new_public=0)
    selected, review = [], []
    for pdf in items.values():
        if health.kind(pdf) != GENERATED:
            continue
        if pdf["info"].get("private"):
            counts["private"] += 1
            continue
        if not pdf["r2_public_url"] and not pdf["r2_object_key"]:
            counts["unpublished"] += 1
            continue
        counts["checked"] += 1
        entry = record(user, pdf)
        status = cloud_state(user, pdf, health.saved_result(history, user, pdf))
        reason = ""
        if not (pdf["r2_public_url"] and pdf["r2_object_key"]) or health.scope(pdf) != "workspace":
            reason = "Check the saved public link."
        elif status == "pending":
            reason = "Publication in progress."
        elif not entry.get("revision") and not (entry.get("last_verified") or {}).get("revision"):
            reason = "No verified print version. Check the recipe before updating."
        elif status == "missing":
            reason = "Check Cloud Storage for a missing copy."
        elif status == "failed" and entry.get("status") != "failed":
            reason = "Check Cloud Storage before replacing this copy."
        elif status != "outdated" and entry.get("status") == "synced" and current_revision(entry, pdf["info"]):
            counts["current"] += 1
            continue
        else:
            try:
                candidate, saved, _ = source(user, pdf["recipe_url"], state, items)
                if candidate != pdf:
                    raise Conflict("Ambiguous document")
                from . import recipe_pdf_settings
                if recipe_pdf_settings.FIELD in saved and not recipe_pdf_settings.saved_settings(saved):
                    raise Conflict("Review print preferences.")
            except (Conflict, ValueError, OSError):
                reason = "Check the recipe, sharing settings and document identity."
        if reason:
            counts["review"] += 1
            review.append({"title": pdf["title"], "reason": reason})
            continue
        counts["outdated"] += 1
        reason = ("Previous update failed" if entry.get("status") == "failed" else
                  "Older PDF layout" if entry.get("layout") != LAYOUT else "Printed details changed")
        selected.append({**proposal(user, pdf), "reason": reason})
    return {"items": selected, "review": review, "counts": counts}


def plan(user, mode):
    state = trash.load(user)
    items = library.documents(user, state)
    history = health.history(user)
    if mode == "outdated":
        return scan_outdated(user, items, state, history)
    counts = dict(missing=0, outdated=0, invalid=0, review=0, private=0, new_public=0)
    selected = []
    for pdf in items.values():
        if health.kind(pdf) != GENERATED:
            continue
        if pdf["info"].get("private"):
            counts["private"] += 1
            continue
        result = health.saved_result(history, user, pdf)
        status = cloud_state(user, pdf, result)
        if status == "synced":
            continue
        try:
            candidate, saved, path = source(user, pdf["recipe_url"], state, items)
            if candidate != pdf:
                raise Conflict("Ambiguous PDF")
        except (Conflict, ValueError, OSError):
            counts["review"] += 1
            continue
        if pdf["local_available"] and health.inspect_file(path, pdf, saved)["status"] != "healthy":
            counts["invalid"] += 1
            continue
        if status in ("local", "missing") or (status == "failed" and not pdf["r2_public_url"]):
            group = "missing"
        elif status == "outdated":
            counts["outdated"] += 1
            continue
        else:
            counts["review"] += 1
            continue
        counts[group] += 1
        if group == mode:
            selected.append(proposal(user, pdf))
            counts["new_public"] += int(selected[-1]["new_public"])
    return {"items": selected, "counts": counts}


def _fresh(user, pdf, saved):
    key = health.identity(user, pdf)
    state = trash.load(user)
    current = edit.load_recipe_output_metadata(pdf["recipe_url"]) or {}
    if (key in state["trash"] or key in state.get("pending_cloud_trash", {})
            or current.get("generated_pdf_private") or current.get("generated_pdf_detached")
            or edit.recipe_pdf_revision(current) != edit.recipe_pdf_revision(saved)
            or edit.generated_pdf_content_revision(current) != pdf["info"].get("content_revision")
            or edit.normalize_recipe_pdf_storage_metadata(current, GENERATED)
            != edit.normalize_recipe_pdf_storage_metadata(saved, GENERATED)):
        raise Conflict("This recipe changed. Review the saved recipe and try again.")


def stage_local(user, pdf, saved, path, entry, *, force=False):
    local = health.inspect_file(path, pdf, saved)
    if pdf.get("archive_sha256"):
        if not local.get("menu_archive") or local["sha256"] != pdf["archive_sha256"]:
            raise Conflict("The menu PDF changed. Reopen it before publishing.")
        return local, None
    if (not force and current_revision(entry, pdf["info"]) and local["status"] == "healthy"
            and local["sha256"] == entry.get("sha256")):
        return local, None
    before = library.local_facts(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".publish-") as folder:
        stage = Path(folder) / "generated.pdf"
        repairs.render(pdf, saved, stage)
        check = health.inspect_file(stage, pdf, saved)
        if check["status"] != "healthy":
            raise Conflict("The new PDF failed recipe validation. The previous copies were preserved.")
        _fresh(user, pdf, saved)
        if library.local_facts(path) != before:
            raise Conflict("The local file changed. Review the document before retrying.")
        backup = repairs.backup(user, pdf, "local.pdf", path.read_bytes()) if before else None
        extract.finalize_validated_recipe_pdf(stage, path)
    return check, backup


def _restore_verified_local(path, backup, pending):
    """Only roll back our own replacement when the prior publication is still trusted."""
    prior = (pending.get("last_verified") or {}).get("sha256")
    staged = pending.get("sha256")
    if not (backup and prior and staged and staged != prior):
        return
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".restore-") as folder:
        candidate = Path(folder) / "previous.pdf"
        shutil.copyfile(backup, candidate)
        if (not path.is_symlink() and r2.pdf_file_sha256(candidate) == prior
                and r2.pdf_file_sha256(path) == staged):
            extract.finalize_validated_recipe_pdf(candidate, path)


def record_verified(user, pdf, result, *, expected=None):
    """Only store a new print fingerprint once all three copies agree."""
    from PushShoppingList.services import recipe_pdf_settings as settings
    checks = result["checks"]
    digest = expected or checks.get("local", {}).get("sha256")
    if not digest or any(
        checks.get(name, {}).get("status") != "healthy" or checks[name].get("sha256") != digest
        for name in ("local", "cloud", "public")
    ):
        raise Conflict("The stored copies changed during verification. Check cloud storage and retry.")
    saved = health.recipe(pdf)
    if not saved or edit.generated_pdf_content_revision(saved) != pdf["info"].get("content_revision"):
        raise Conflict("The saved recipe changed during verification. Try Update PDF again.")
    atomic_write_json(journal(user, pdf), {
        "status": "synced", "layout": LAYOUT, "revision": pdf["info"]["revision"],
        "fields": settings.print_fields(saved), "settings": settings.effective_settings(saved),
        "content_revision": pdf["info"].get("content_revision"),
        "sha256": digest, "verified": shares.now_iso(),
    })


def publish(user, pdf, saved, path, *, force=False, guard=None):
    entry = record(user, pdf)
    registered = bool(pdf["r2_object_key"])
    target = pdf["r2_object_key"] or repairs.publication_key(user, pdf)
    public = health.public_destination(target)
    remote = {**pdf, "r2_object_key": target, "r2_public_url": public}
    pending = {"status": "pending", "started": shares.now_iso(), "layout": LAYOUT}
    previous = entry if entry.get("status") == "synced" else entry.get("last_verified")
    if previous:
        pending["last_verified"] = previous
    log = journal(user, pdf)
    library.ensure_independent(user, remote, local=True, cloud=True)
    atomic_write_json(log, pending)
    backup = None
    try:
        local, backup = stage_local(user, pdf, saved, path, entry, force=force)
        pending.update(revision=edit.recipe_pdf_revision(saved), sha256=local["sha256"],
                       content_revision=pdf["info"].get("content_revision"))
        atomic_write_json(log, pending)
        if not public or not r2.has_required_r2_config():
            raise Conflict("Cloudflare is not configured. The verified local PDF is available.")
        _fresh(user, pdf, saved)
        if repairs.shared_elsewhere(target, user):
            raise Conflict("Another workspace references this cloud file. Review the destination.")
        cloud = health.cloud_check(remote, saved, {"local": local}, {})
        if previous and (cloud["status"] == "missing" or
                         (cloud.get("sha256") and cloud["sha256"] != previous.get("sha256"))):
            pending.pop("last_verified", None)
            atomic_write_json(log, pending)
        if cloud["status"] == "denied":
            raise Conflict("Cloudflare denied access. Your local PDF is available. Check storage permissions and retry.")
        if cloud["status"] not in (*repairs.REPLACEABLE, "healthy") or (
                cloud["status"] != "missing" and not cloud.get("etag")):
            raise Conflict("Cloudflare could not be verified. Your local PDF is available. Try again.")
        cached = cloud["status"] == "healthy" and cloud.get("sha256") == local["sha256"]
        if pdf.get("archive_sha256") and not cached and (registered or cloud["status"] != "missing"):
            raise Conflict("The existing cloud PDF needs review. The menu export was not uploaded.")
        if not registered and cloud["status"] != "missing" and not cached:
            raise Conflict("A different cloud file already exists at this destination. Review it first.")
        _fresh(user, pdf, saved)
        if guard:
            guard(saved)
        if cached:
            repairs.verify_public(remote, saved, local["sha256"])
            meta = edit.normalize_recipe_pdf_storage_metadata(saved, GENERATED)
            if not registered or meta.get("sha256") != local["sha256"] or meta.get("etag") != cloud["etag"]:
                validation = extract.validate_generated_recipe_pdf(
                    path, saved, require_recipe_evidence=True, allow_menu_archive=bool(pdf.get("archive_sha256")),
                )
                if not validation["ok"] or validation["sha256"] != local["sha256"]:
                    raise Conflict("The local PDF changed during verification. Reopen it before publishing.")
                repairs.save_remote(remote, path, {"object_key": target, "public_url": public,
                    "verified": True, "etag": cloud["etag"], "sha256": local["sha256"],
                    "size_bytes": local["size"], "uploaded_at": pdf["r2_uploaded_at"], "validation": validation},
                    expected_recipe=saved)
        else:
            with tempfile.TemporaryDirectory(dir=path.parent, prefix=".upload-") as folder:
                stage = Path(folder) / "generated.pdf"
                shutil.copyfile(path, stage)
                if r2.pdf_file_sha256(stage) != local["sha256"]:
                    raise Conflict("The generated file changed before upload. Try again.")
                # Once a write starts the previous URL may point to unverified
                # bytes. Restore its evidence only if R2 still has the old ETag.
                pending.pop("last_verified", None)
                atomic_write_json(log, pending)
                try:
                    result = repairs.upload(user, remote, cloud, stage, saved, path)
                except repairs.RepairStopped:
                    if previous and cloud.get("etag") and cloud.get("sha256") == previous.get("sha256"):
                        head = r2.head_pdf_object(target)
                        if head.get("ok") and head.get("etag") == cloud["etag"]:
                            pending["last_verified"] = previous
                    raise
                cloud = dict(local, etag=result["etag"])
        fresh = library.documents(user, trash.load(user)).get(health.identity(user, pdf))
        if not fresh or fresh["r2_public_url"] != public:
            raise Conflict("The library could not confirm the new link. Refresh and try again.")
        if (fresh["info"]["revision"] != edit.recipe_pdf_revision(saved)
                or fresh["info"].get("content_revision") != pdf["info"].get("content_revision")):
            raise Conflict("The recipe changed during publication. Review the recipe and try Update PDF again.")
        checks = health.check(user, fresh, {"checks": {"cloud": cloud,
                              "public": dict(local, message="Public PDF verified.")}}, reuse=True)
        health.remember(health.history(user), user, fresh, checks)
        latest = edit.load_recipe_output_metadata(pdf["recipe_url"]) or {}
        if (latest.get("generated_pdf_private") or latest.get("generated_pdf_detached")
                or edit.recipe_pdf_revision(latest) != edit.recipe_pdf_revision(saved)):
            raise Conflict("Recipe changed during publication. Review the recipe and retry.")
        if edit.generated_pdf_content_revision(latest) != pdf["info"].get("content_revision"):
            raise Conflict("The printed recipe changed during publication. Review the recipe and retry.")
        record_verified(user, fresh, checks, expected=local["sha256"])
        return edit.recipe_pdf_cloudflare_result(pdf["recipe_url"], fresh["info"], cached,
                                                 pdf_path=path, pdf_kind=GENERATED)
    except Exception as exc:
        message = str(exc) if isinstance(exc, (Conflict, repairs.RepairStopped)) else (
            "Could not verify publication. Check Recipe PDFs and retry.")
        try:
            _restore_verified_local(path, backup, pending)
        except OSError:
            message += " Review the local copy in Recipe PDFs. The backup was retained."
        atomic_write_json(log, {**pending, "status": "failed", "message": message})
        raise


def save_settings(user, url, settings):
    """Commit only print preferences, preserving recipe edits and all PDF references."""
    from PushShoppingList.services import recipe_pdf_settings

    with workspace_write_lock("recipe-editor"), edit._RECIPE_OUTPUT_WRITE_LOCK:
        state = trash.load(user)
        _, saved, _ = source(user, url, state, library.documents(user, state))
        profile = recipe_pdf_settings.validate_save(saved, edit.load_recipe_output(url), settings)
        if profile != saved.get(recipe_pdf_settings.FIELD):
            edit.save_recipe_output(url, {**saved, recipe_pdf_settings.FIELD: profile})


def execute(user, *, url="", key="", approval="", review=False, interactive=False, force=False, verify=False,
            settings=None, guard=None):
    """Perform an explicit publication, creation, or library operation."""
    with workspace_write_lock("pdf-publication", timeout_seconds=300 if guard else 2):
        if guard:
            guard(edit.load_recipe_output_metadata(url) or {})
        if settings is not None:
            save_settings(user, url, settings)
        # A save, worker or another tab may have finished since the initial lookup.
        reuse = not (approval or review or force or verify)
        if reuse and url:
            cached = verified_result(user, url, key=key)
            if cached:
                return {**cached, "reused": True}
        state = trash.load(user)
        items = library.documents(user, state)
        if key and not url:
            url = (items.get(key) or {}).get("recipe_url", "")
            if reuse:
                cached = verified_result(user, url, key=key)
                if cached:
                    return {**cached, "reused": True}
        pdf, saved, path = source(user, url, state, items, allow_archive=interactive)
        if guard:
            guard(saved)
        if key and health.identity(user, pdf) != key:
            raise Conflict("The generated document changed. Refresh your library.")
        if review:
            if pdf["r2_public_url"]:
                raise Conflict("This PDF already has a public link. Refresh the library.")
            return {"confirmation": proposal(user, pdf)}
        if approval:
            check_approval(user, pdf, approval)
        return publish(user, pdf, saved, path, force=force, guard=guard)


def background(url, *, force=False):
    """Compatibility response for the editor, menu and cookbook workers."""
    try:
        return execute({"user_id": storage.active_user_id()}, url=url, force=force)
    except (Conflict, repairs.RepairStopped) as exc:
        message = str(exc)
    except Exception:
        message = "PDF publication failed. Review the saved recipe and retry in Recipe PDFs."
    return {"ok": False, "success": False, "error": message, "code": "publication_failed",
            "pdf_available": False, "cloud_status": "failed", "pdf_kind": GENERATED}
