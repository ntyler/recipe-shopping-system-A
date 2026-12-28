"""Preview and apply only the approved operations on a checked PDF."""
import hashlib
import shutil
import tempfile
from pathlib import Path, PureWindowsPath
from threading import BoundedSemaphore
from uuid import uuid4

from bs4 import BeautifulSoup
from flask import current_app
from itsdangerous import BadSignature, URLSafeTimedSerializer

from PushShoppingList.services import cloudflare_pdf_admin_service as admin
from PushShoppingList.services import cloudflare_r2_storage as r2
from PushShoppingList.services import pdf_health_service as health
from PushShoppingList.services import pdf_share_service as shares
from PushShoppingList.services import recipe_edit_service as edit
from PushShoppingList.services import recipe_extract_service as extract
from PushShoppingList.services import storage_service as storage

_RENDER = BoundedSemaphore(1)
REPLACEABLE = ("corrupted", "missing", "invalid")
LABELS = {
    "restore": "Restore the local PDF from the verified Cloudflare copy",
    "regenerate": "Regenerate from the saved recipe",
    "recapture": "Reprint the original from the saved webpage",
    "local": "Replace the local PDF",
    "upload": "Repair the public Cloudflare copy at the existing key",
    "relink": "Update the saved public URL to the verified Cloudflare link",
}


class RepairStopped(Exception):
    """Contains only a safe user-facing message."""


class PartialRepair(RepairStopped):
    """One destination was updated before another failed."""


def archive(pdf):
    path = Path(extract.RAW_FOLDER) / (extract.safe_filename(pdf["recipe_url"]) + "_PAGE_HTML.html")
    if path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= health.MAX_BYTES:
        return path


def publication_key(user, pdf):
    return r2.PDF_OBJECT_PREFIX + health.identity(user, pdf) + "/" + pdf["pdf_filename"]


def generated_reference_conflict(saved, pdf):
    """Explain conflicting aliases even when the preferred value looks valid."""
    def child(record, name):
        return record[name] if isinstance(record.get(name), dict) else {}

    generation = child(saved, "pdf_generation")
    metadata = child(child(saved, "pdf"), health.GENERATED)
    r2 = child(metadata, "cloudflare_r2")
    keys = (saved.get("generated_recipe_pdf_object_key"), metadata.get("r2_object_key"), r2.get("object_key"))
    links = (saved.get("generated_cloudflare_pdf_url"), saved.get("generated_cloudflare_pdf_path"),
             saved.get("generated_recipe_pdf_url"), metadata.get("r2_public_url"), r2.get("public_url"),
             generation.get("generated_cloudflare_pdf_path"))
    paths = (saved.get("generated_pdf_path"), saved.get("generated_recipe_pdf_path"), metadata.get("local_path"),
             generation.get("generated_pdf_path"))
    name = edit.recipe_pdf_path(pdf["recipe_url"], health.GENERATED).name
    original = edit.normalize_recipe_pdf_storage_metadata(saved, health.SOURCE)
    source_paths = (saved.get("source_pdf_path"), saved.get("webpage_backup_pdf_path"),
                    saved.get("pdf_path"), original["local_path"])
    if (any(PureWindowsPath(str(path)).name.casefold() == name.casefold() for path in source_paths if path)
            or (original["object_key"] and original["object_key"] == pdf["r2_object_key"])
            or (original["public_url"] and original["public_url"] == pdf["r2_public_url"])):
        return "The original and generated PDF point to the same file. Review both links before replacing it."
    if (edit.recipe_output_identity_url(saved) != pdf["recipe_url"] or name != pdf["pdf_filename"]
            or any(PureWindowsPath(str(path)).name != name for path in paths if path)
            or any(str(value).strip() != pdf["r2_object_key"] for value in keys if value)
            or any(str(value).strip() != pdf["r2_public_url"] for value in links if value)):
        return "The generated PDF has conflicting storage details. Review its links before publishing."
    return ""


def canonical_key(pdf):
    bucket = pdf["info"].get("bucket")
    if bucket and bucket != r2.config_values()["bucket_name"]:
        return ""
    key = health.object_key(pdf)
    # Never infer permission to overwrite from a public URL alone.
    if key and key == pdf["r2_object_key"] and pdf["recipe_url"]:
        expected = edit.stable_recipe_pdf_r2_object_key(pdf["recipe_url"], health.kind(pdf))
        if key == expected:
            return key
        owner = storage.active_user_id()
        if owner and health.kind(pdf) == health.GENERATED and key == publication_key({"user_id": owner}, pdf):
            return key
    return ""


def shared_elsewhere(key, user):
    roots = (storage.USER_DATA_DIR, storage.GUEST_DATA_DIR)
    paths = []
    for base in roots:
        if not base.is_dir():
            continue
        for root in base.iterdir():
            if root.is_dir() and root != storage.USER_DATA_DIR / user["user_id"]:
                paths.extend(admin.reference_json_paths_for_root(root))
    return bool(admin.referenced_pdf_object_keys(paths, known_object_keys=[key]).get(key))


def operations(pdf, result):
    checks = result.get("checks", {})
    local, cloud, public = [checks.get(key, {}) for key in ("local", "cloud", "public")]
    fix_local = local.get("status") in REPLACEABLE
    fix_cloud = (cloud.get("status") in REPLACEABLE and pdf["r2_public_url"]
                 and (cloud["status"] == "missing" or cloud.get("etag")))
    if health.scope(pdf) != "workspace" or not pdf["recipe_url"]:
        return []
    if not fix_local and not fix_cloud and public.get("status") != "broken":
        return []
    if health.kind(pdf) == health.GENERATED:
        saved = health.recipe(pdf)
        # Only a direct open or sharing action can publish an archived menu export.
        if fix_cloud and local.get("menu_archive"):
            return []
        if (not saved or saved.get("generated_pdf_detached") or generated_reference_conflict(saved, pdf)
                or saved.get("generated_pdf_private") and (pdf["r2_object_key"] or pdf["r2_public_url"])):
            return []
    key = canonical_key(pdf)
    canonical = health.public_destination(key)
    fix_cloud = bool(fix_cloud and canonical and canonical == pdf["r2_public_url"])
    if not fix_local and not fix_cloud:
        if (cloud.get("status") == "healthy" and public.get("status") == "broken"
                and canonical and canonical != pdf["r2_public_url"]):
            return ["relink"]
        return []
    steps = []
    if local.get("status") != "healthy":
        if cloud.get("status") == "healthy" and key and cloud.get("etag"):
            steps.append("restore")
        elif health.kind(pdf) == health.GENERATED:
            evidence = extract._recipe_pdf_expected_evidence(saved)
            if not evidence["title"] or not evidence["ingredients"] or not evidence["instructions"]:
                return []
            steps.append("regenerate")
        elif archive(pdf):
            steps.append("recapture")
        else:
            return []
    if fix_local:
        steps.append("local")
    if fix_cloud:
        steps.append("upload")
    return steps


def signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="recipe-pdf-repair-v1")


def consent(user, pdf, result, steps):
    snapshot = archive(pdf) if "recapture" in steps else None
    snapshot_hash = hashlib.sha256(snapshot.read_bytes()).hexdigest() if snapshot else ""
    return health.digest(health.identity(user, pdf), health.version(pdf), pdf["info"].get("content_revision"),
                         result["checked"], snapshot_hash,
                         result["checks"], steps, result.get("repair"))


def preview(user, pdf, result):
    steps = operations(pdf, result)
    if not steps:
        return None
    if set(steps) & {"upload", "restore", "relink"} and shared_elsewhere(canonical_key(pdf), user):
        return None
    return {
        "id": health.identity(user, pdf), "title": pdf["title"], "kind": health.kind(pdf),
        "steps": [LABELS[step] for step in steps], "issue": result["message"],
        "app_link": bool(pdf["active_share"] and "local" in steps),
        "public": "upload" in steps or "relink" in steps,
        "cloud": bool(pdf["r2_object_key"] or pdf["r2_public_url"]),
        "approval": signer().dumps(consent(user, pdf, result, steps)),
    }


def render(pdf, data, destination):
    if health.kind(pdf) == health.GENERATED:
        from PushShoppingList.services.recipe_preview_service import render_saved_recipe_pdf
        with _RENDER:
            return render_saved_recipe_pdf(pdf["recipe_url"], data, destination)
    else:
        source = archive(pdf)
        if not source:
            raise RepairStopped("The saved original webpage is unavailable.")
        document = source.read_text(encoding="utf-8")
        options = {}
    # Print a server-selected snapshot offline. Do not follow arbitrary web
    # addresses, run page scripts or substitute a recipe for a source page.
    soup = BeautifulSoup(extract.sanitize_html_for_pdf_source(document), "html.parser")
    for tag in soup(["meta", "base", "object", "embed", "iframe", "link", "script", "frame"]):
        tag.decompose()
    policy = """<meta charset="utf-8"><meta http-equiv="Content-Security-Policy"
                 content="default-src 'none'; img-src data:; style-src 'unsafe-inline'">"""
    with _RENDER:
        extract.write_recipe_page_pdf(pdf["recipe_url"], policy + str(soup), None, destination, **options)


def read_cloud(key, check):
    response = r2.read_pdf_object_bytes(key, health.MAX_BYTES + 1, expected_etag=check["etag"])
    blob = response.get("bytes", b"")
    if not response.get("ok") or len(blob) > health.MAX_BYTES or (
        check.get("sha256") and hashlib.sha256(blob).hexdigest() != check["sha256"]
    ):
        raise RepairStopped("The Cloudflare copy could not be verified. Check again.")
    return blob


def backup(user, pdf, name, blob):
    root = health.cache_path(user).parent / "recovery" / health.identity(user, pdf)
    root.mkdir(parents=True, exist_ok=True)
    path = root / (uuid4().hex + "-" + name)
    with path.open("xb") as stream:
        stream.write(blob)
    return path


def _check_saved_recipe(pdf, expected_recipe):
    latest = edit.load_recipe_output_metadata(pdf["recipe_url"]) or {}
    kind = health.kind(pdf)
    if (edit.recipe_pdf_revision(latest) != edit.recipe_pdf_revision(expected_recipe)
            or (kind == health.GENERATED and pdf["info"].get("content_revision")
                and edit.generated_pdf_content_revision(latest) != pdf["info"]["content_revision"])
            or latest.get("generated_pdf_detached") or latest.get("generated_pdf_private")
            or edit.normalize_recipe_pdf_storage_metadata(latest, kind)
            != edit.normalize_recipe_pdf_storage_metadata(expected_recipe, kind)):
        raise RepairStopped("The saved recipe changed during publication. Check it before retrying.")


def save_remote(pdf, path, metadata, *, expected_recipe=None):
    with edit._RECIPE_OUTPUT_WRITE_LOCK:
        if expected_recipe is not None:
            _check_saved_recipe(pdf, expected_recipe)
        result = edit.save_recipe_pdf_storage_metadata(
            pdf["recipe_url"], metadata, path, health.kind(pdf),
        )
    if not result.get("ok"):
        raise RepairStopped("The cloud file was verified but its link could not be saved. Check storage.")


def upload(user, pdf, original, stage, data, path):
    key = canonical_key(pdf)
    if not key or not pdf["r2_public_url"] or pdf["r2_public_url"] != health.public_destination(key):
        raise RepairStopped("The approved cloud destination changed. Review the PDF again.")
    overwrite = original["status"] != "missing"
    # Existing objects require semantic evidence, including when a saved
    # source page is being restored. Never bypass the uploader's validation.
    validation = extract.validate_generated_recipe_pdf(
        stage, data, require_recipe_evidence=True, allow_menu_archive=bool(pdf.get("archive_sha256")),
    )
    if not validation["ok"] or (pdf.get("archive_sha256") and validation["sha256"] != pdf["archive_sha256"]):
        raise RepairStopped("The replacement could not be matched to the recipe. Cloudflare was unchanged.")
    if overwrite:
        previous = b"" if original.get("size") == 0 else read_cloud(key, original)
        backup(user, pdf, "cloud.pdf", previous)
    # Reading and backing up the old object can take seconds. Recheck before
    # writing, then check again in save_remote without locking out recipe edits.
    if health.kind(pdf) == health.GENERATED:
        _check_saved_recipe(pdf, data)
    result = r2.upload_pdf(stage, object_key=key, overwrite=overwrite, expected_etag=original.get("etag"),
                           validated=True, validation=validation)
    if not result.get("ok") or not result.get("verified") or not result.get("etag"):
        # Only show safe, actionable messages. SDK details may contain credentials or private paths.
        reasons = {
            "conditional_upload_unsupported": "The server needs an updated Cloudflare client to safely upload PDFs.",
            "upload_denied": "Cloudflare denied write access. Check the server's R2 permissions.",
            "overwrite_precondition_failed": "The cloud PDF changed. Check Cloud Storage before retrying.",
            "duplicate_object": "A cloud PDF already exists at this link. Check Cloud Storage before retrying.",
            "upload_verification_failed": "Cloudflare accepted the upload but verification failed. Check Cloud Storage.",
            "upload_outcome_unknown": "Cloudflare did not confirm the upload. Check Cloud Storage before retrying.",
        }
        raise RepairStopped(reasons.get(result.get("code"),
                                        "Cloudflare write or verification failed. Check the cloud copy before retrying."))
    read_cloud(key, {"etag": result["etag"], "sha256": validation["sha256"]})
    if health.kind(pdf) == health.GENERATED:
        verify_public(pdf, data, validation["sha256"])
    save_remote(pdf, path, {**result, "object_key": key, "public_url": health.public_destination(key),
                            "sha256": validation["sha256"], "validation": validation},
                expected_recipe=data if health.kind(pdf) == health.GENERATED else None)
    return result


def verify_public(pdf, saved, expected):
    for _ in range(2):
        check = health.safely(lambda: health.public_check(pdf, saved, {}))
        if check["status"] == "healthy" and check.get("sha256") == expected:
            return check
        if check["status"] in ("denied", "broken"):
            break
    raise RepairStopped("The public link does not yet return the verified PDF. Try again later.")


def apply(user, pdf, result, approval):
    steps = operations(pdf, result)
    try:
        if not steps or signer().loads(approval, max_age=600) != consent(user, pdf, result, steps):
            raise BadSignature("Stale")
    except BadSignature:
        raise RepairStopped("This preview expired or the file changed. Check it again.")
    if health.kind(pdf) == health.GENERATED:
        from PushShoppingList.services import pdf_management_service as library
        library.ensure_independent(user, pdf, cloud="upload" in steps, local="local" in steps)
    path = health.local_path(user, pdf)
    if not path or path.name != pdf["pdf_filename"] or path.name != edit.recipe_pdf_path(
        pdf["recipe_url"], health.kind(pdf)
    ).name:
        raise RepairStopped("The document could not be matched to a unique workspace file.")
    checks = result["checks"]
    cloud = checks.get("cloud", {})
    key = canonical_key(pdf)
    if set(steps) & {"upload", "restore", "relink"} and shared_elsewhere(key, user):
        raise RepairStopped("This Cloudflare copy cannot be safely replaced.")
    saved = health.recipe(pdf)
    if not saved:
        raise RepairStopped("This saved recipe is unavailable. Check the document again.")
    if "relink" in steps:
        head = r2.head_pdf_object(key)
        public = health.public_check({**pdf, "r2_public_url": health.public_destination(key)}, saved, {})
        if (not head.get("exists") or head.get("etag") != cloud.get("etag")
                or public["status"] != "healthy" or public.get("sha256") != cloud.get("sha256")):
            raise RepairStopped("The replacement public link could not be verified.")
        save_remote(pdf, path, head)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".repair-") as folder:
        stage = Path(folder) / "replacement.pdf"
        if "restore" in steps:
            stage.write_bytes(read_cloud(key, cloud))
        elif "regenerate" in steps or "recapture" in steps:
            render(pdf, saved, stage)
        else:
            shutil.copyfile(path, stage)
            if hashlib.sha256(stage.read_bytes()).hexdigest() != checks["local"].get("sha256"):
                raise RepairStopped("The local copy changed. Check it again.")
        check = health.inspect_file(stage, pdf, saved)
        if check["status"] != "healthy":
            raise RepairStopped("Replacement validation failed. The original was preserved.")
        if "regenerate" in steps and pdf["info"].get("content_revision"):
            latest = health.recipe(pdf)
            if not latest or edit.generated_pdf_content_revision(latest) != pdf["info"]["content_revision"]:
                raise RepairStopped("Printed details changed. Check the document again.")
        if "local" in steps:
            local = checks["local"]
            if local["status"] == "missing":
                if path.exists():
                    raise RepairStopped("A local copy appeared since the check. Review it first.")
            else:
                if path.stat().st_mtime_ns != pdf.get("mtime") or path.stat().st_size > health.MAX_BYTES:
                    raise RepairStopped("The local PDF changed. Check it again.")
                before = path.read_bytes()
                if local.get("sha256") and hashlib.sha256(before).hexdigest() != local["sha256"]:
                    raise RepairStopped("The local PDF changed. Check it again.")
                backup(user, pdf, "local.pdf", before)
            staged_copy = Path(folder) / "local.pdf"
            shutil.copyfile(stage, staged_copy)
            extract.finalize_validated_recipe_pdf(staged_copy, path)
        if "upload" in steps:
            try:
                upload(user, pdf, cloud, stage, saved, path)
            except Exception as exc:
                if "local" in steps:
                    raise PartialRepair("The local PDF was repaired. Check the Cloudflare copy before retrying.") from exc
                raise
