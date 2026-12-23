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
LAYOUT = 1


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
    if entry.get("revision") and (entry["revision"] != pdf["info"].get("revision") or entry.get("layout") != LAYOUT):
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
        atomic_write_json(journal(user, pdf), {"status": "local", "auto": False})


def verified_preview_link(user, url):
    """Show only the last verified generated link for this exact saved recipe.

    Reading a recipe must never enumerate the library, publish a file or contact R2.
    """
    if not url or not user.get("user_id") or storage.active_user_id() != user["user_id"]:
        return ""
    try:
        pdf = {"recipe_url": url, "storage": "workspace", "info": {"pdf_kind": GENERATED},
               "pdf_filename": edit.recipe_pdf_path(url, GENERATED).name}
        entry = record(user, pdf)
        if entry.get("status") != "synced" or entry.get("layout") != LAYOUT:
            return ""
        key = health.identity(user, pdf)
        state = trash.load(user)
        if key in state["trash"] or key in state.get("pending_cloud_trash", {}):
            return ""
        saved = health.recipe(pdf)
        if (not saved or saved.get("generated_pdf_detached") or saved.get("generated_pdf_private")
                or edit.recipe_pdf_revision(saved) != entry.get("revision")):
            return ""
        meta = edit.normalize_recipe_pdf_storage_metadata(saved, GENERATED)
        pdf.update(r2_object_key=meta["object_key"], r2_public_url=meta["public_url"])
        pdf["info"].update(meta)
        digest = entry.get("sha256")
        checks = health.history(user)["documents"].get(key, {}).get("checks", {})
        if (not digest or meta.get("sha256") != digest or repairs.generated_reference_conflict(saved, pdf)
                or any(checks.get(name, {}).get("sha256") != digest or checks[name].get("status") != "healthy"
                       for name in ("cloud", "public"))):
            return ""
        if meta["public_url"] == health.public_destination(repairs.canonical_key(pdf)):
            return meta["public_url"]
    except (Conflict, OSError, ValueError, KeyError, TypeError):
        pass  # An unavailable PDF must not prevent viewing the recipe.
    return ""


def existing_link(user, url):
    """Legacy GETs may read an existing verified copy but never start a publication."""
    try:
        state = trash.load(user)
        pdf, saved, _ = source(user, url, state, library.documents(user, state))
        if pdf["r2_public_url"]:
            result = health.check(user, pdf)
            if cloud_state(user, pdf, result) == "synced":
                return edit.recipe_pdf_cloudflare_result(url, pdf["info"], True, pdf_kind=GENERATED)
    except (Conflict, ValueError, OSError):
        pass
    return {"ok": False, "success": False, "error": "Use Open PDF to verify and publish the saved recipe."}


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
        "info": {"pdf_kind": GENERATED, "revision": edit.recipe_pdf_revision(saved)},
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
    return health.digest(health.identity(user, pdf), health.version(pdf), LAYOUT, pdf.get("archive_sha256"))


def signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="recipe-publication-v1")


def proposal(user, pdf):
    return {"id": health.identity(user, pdf), "title": pdf["title"],
            "existing_export": bool(pdf.get("archive_sha256")),
            "new_public": not bool(pdf["r2_public_url"]), "approval": signer().dumps(signature(user, pdf))}


def plan(user, mode):
    state = trash.load(user)
    items = library.documents(user, state)
    history = health.history(user)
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
            group = "outdated"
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
            or edit.normalize_recipe_pdf_storage_metadata(current, GENERATED)
            != edit.normalize_recipe_pdf_storage_metadata(saved, GENERATED)):
        raise Conflict("This recipe changed. Review the saved recipe and try again.")


def stage_local(user, pdf, saved, path, entry, *, force=False):
    local = health.inspect_file(path, pdf, saved)
    if pdf.get("archive_sha256"):
        if not local.get("menu_archive") or local["sha256"] != pdf["archive_sha256"]:
            raise Conflict("The menu PDF changed. Reopen it before publishing.")
        return local
    if (not force and entry.get("revision") == edit.recipe_pdf_revision(saved)
            and entry.get("layout") == LAYOUT and local["status"] == "healthy"
            and local["sha256"] == entry.get("sha256")):
        return local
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
        if before:
            repairs.backup(user, pdf, "local.pdf", path.read_bytes())
        extract.finalize_validated_recipe_pdf(stage, path)
    return check


def record_verified(user, pdf, result, *, expected=None):
    """Both Open PDF and an approved repair must verify the same three copies."""
    checks = result["checks"]
    digest = expected or checks.get("local", {}).get("sha256")
    if not digest or any(
        checks.get(name, {}).get("status") != "healthy" or checks[name].get("sha256") != digest
        for name in ("local", "cloud", "public")
    ):
        raise Conflict("The stored copies changed during verification. Check cloud storage and retry.")
    atomic_write_json(journal(user, pdf), {
        "status": "synced", "layout": LAYOUT, "revision": pdf["info"]["revision"],
        "sha256": digest, "verified": shares.now_iso(),
    })


def publish(user, pdf, saved, path, *, local_only=False, force=False):
    entry = record(user, pdf)
    registered = bool(pdf["r2_object_key"])
    target = pdf["r2_object_key"] or repairs.publication_key(user, pdf)
    public = health.public_destination(target)
    remote = {**pdf, "r2_object_key": target, "r2_public_url": public}
    pending = {"status": "pending", "started": shares.now_iso(), "layout": LAYOUT}
    pending["auto"] = not pdf["local_available"] or bool(entry.get("auto"))
    log = journal(user, pdf)
    library.ensure_independent(user, remote, local=True, cloud=not local_only)
    atomic_write_json(log, pending)
    try:
        local = stage_local(user, pdf, saved, path, entry, force=force)
        pending.update(revision=edit.recipe_pdf_revision(saved), sha256=local["sha256"])
        if local_only:
            pending["status"] = "local"
            atomic_write_json(log, pending)
            return {"ok": True, "success": True, "pdf_available": True, "pdf_local_available": True,
                    "pdf_kind": GENERATED, "pdf_path": str(path), "generated_pdf_path": str(path),
                    "url": pdf["recipe_url"], "public_url": "", "cloud_status": "local"}
        if not public or not r2.has_required_r2_config():
            raise Conflict("Cloudflare is not configured. The verified local PDF is available.")
        atomic_write_json(log, pending)
        _fresh(user, pdf, saved)
        if repairs.shared_elsewhere(target, user):
            raise Conflict("Another workspace references this cloud file. Review the destination.")
        cloud = health.cloud_check(remote, saved, {"local": local}, {})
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
                result = repairs.upload(user, remote, cloud, stage, saved, path)
                cloud = dict(local, etag=result["etag"])
        fresh = library.documents(user, trash.load(user)).get(health.identity(user, pdf))
        if not fresh or fresh["r2_public_url"] != public:
            raise Conflict("The library could not confirm the new link. Refresh and try again.")
        checks = health.check(user, fresh, {"checks": {"cloud": cloud,
                              "public": dict(local, message="Public PDF verified.")}}, reuse=True)
        health.remember(health.history(user), user, fresh, checks)
        record_verified(user, fresh, checks, expected=local["sha256"])
        return edit.recipe_pdf_cloudflare_result(pdf["recipe_url"], fresh["info"], cached,
                                                 pdf_path=path, pdf_kind=GENERATED)
    except Exception as exc:
        message = str(exc) if isinstance(exc, (Conflict, repairs.RepairStopped)) else (
            "Could not verify publication. Check Recipe PDFs and retry.")
        atomic_write_json(log, {**pending, "status": "failed", "message": message})
        raise


def execute(user, *, url="", key="", approval="", local_only=False, interactive=False, force=False):
    with workspace_write_lock("pdf-publication", timeout_seconds=2):
        state = trash.load(user)
        items = library.documents(user, state)
        if key and not url:
            url = (items.get(key) or {}).get("recipe_url", "")
        pdf, saved, path = source(user, url, state, items, allow_archive=interactive)
        if key and health.identity(user, pdf) != key:
            raise Conflict("The generated document changed. Refresh your library.")
        if approval:
            try:
                if signer().loads(approval, max_age=900) != signature(user, pdf):
                    raise BadSignature("Changed")
            except BadSignature:
                raise Conflict("The publication preview expired or changed. Review it again.")
        elif not local_only and not pdf["r2_public_url"]:
            if interactive:
                return {"confirmation": proposal(user, pdf)}
            if pdf["local_available"] and not record(user, pdf).get("auto"):
                raise Conflict("This PDF is local only. Confirm permanent sharing in Recipe PDFs.")
        return publish(user, pdf, saved, path, local_only=local_only, force=force)


def background(url, *, local_only=False, force=False):
    """Compatibility response for the editor, menu and cookbook workers."""
    try:
        return execute({"user_id": storage.active_user_id()}, url=url, local_only=local_only, force=force)
    except (Conflict, repairs.RepairStopped) as exc:
        message = str(exc)
    except Exception:
        message = "PDF publication failed. Review the saved recipe and retry in Recipe PDFs."
    return {"ok": False, "success": False, "error": message, "code": "publication_failed",
            "pdf_available": False, "cloud_status": "failed", "pdf_kind": GENERATED}
