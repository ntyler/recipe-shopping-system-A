"""Read-only inspection of authorized recipe PDFs. Only the diagnostic cache is written."""
import hashlib
import json
import tempfile
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

import requests

from PushShoppingList.services import cloudflare_r2_storage as r2
from PushShoppingList.services import pdf_share_service as shares
from PushShoppingList.services import recipe_edit_service as edit
from PushShoppingList.services import recipe_extract_service as extract
from PushShoppingList.services import storage_service as storage
from PushShoppingList.services.durable_document_runtime_service import atomic_write_json

MAX_BYTES = 50 * 1024 * 1024
VERSION = "1/" + extract.PDF_VALIDATION_VERSION
BAD = ("invalid", "corrupted", "missing", "denied", "broken")
PRIORITY = (*BAD, "temporary", "unverified", "healthy")
GENERATED = extract.PDF_KIND_GENERATED_RECIPE
SOURCE = extract.PDF_KIND_WEBPAGE_BACKUP


def digest(*values):
    return hashlib.sha256(json.dumps(values, default=str, sort_keys=True).encode()).hexdigest()


def scope(pdf):
    return pdf.get("scope") or pdf["storage"]


def kind(pdf):
    return pdf["info"].get("pdf_kind") or (
        GENERATED if pdf["pdf_filename"].lower().endswith("_generated_recipe.pdf") else SOURCE
    )


def identity(user, pdf):
    return digest(user["user_id"], scope(pdf), pdf["recipe_url"], kind(pdf), pdf["pdf_filename"])


def recipe_group(pdf):
    """Identify a saved recipe independently of PDF names and menu positions."""
    recipe_id = pdf["info"].get("recipe_id")
    if recipe_id:
        return digest("recipe", recipe_id)
    # The full URL can identify a dish through its query or fragment.
    if pdf["recipe_url"]:
        return digest("source", pdf["recipe_url"])
    return None


def version(pdf):
    info = pdf["info"]
    link = pdf.get("active_share") or pdf.get("last_link") or {}
    return digest(VERSION, info.get("revision"), pdf.get("mtime"), pdf["size"], pdf["local_available"], pdf.get("local_expected"),
                  pdf["r2_object_key"], pdf["r2_public_url"], pdf["r2_uploaded_at"], info.get("etag"),
                  info.get("sha256"), r2.config_values()["public_base_url"],
                  link.get("token"), link.get("revoked"), link.get("expires_at"), link.get("allow_download"),
                  bool(pdf.get("active_share")))


def cache_path(user):
    return storage.user_data_root(user["user_id"]) / "pdf-health" / "history.json"


def history(user):
    try:
        data = json.loads(cache_path(user).read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("documents"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"documents": {}}


def saved_result(data, user, pdf):
    previous = data["documents"].get(identity(user, pdf), {})
    if previous.get("version") == version(pdf):
        return previous
    return {k: previous[k] for k in ("last_success", "repair", "history") if k in previous}


def remember(data, user, pdf, result, repair=None):
    key = identity(user, pdf)
    previous = data["documents"].get(key, {})
    result.update(version=version(pdf), type=kind(pdf), validation_version=VERSION,
                  checked=shares.now_iso(), repair=repair or previous.get("repair"))
    result["last_success"] = result["checked"] if result["status"] == "healthy" else previous.get("last_success")
    log = {"checked": result["checked"], "status": result["status"]}
    if repair:
        log["repair"] = repair["outcome"]
    result["history"] = [log, *previous.get("history", [])[:9]]
    data["documents"][key] = result
    atomic_write_json(cache_path(user), data)
    return result


def local_path(user, pdf):
    name = pdf["pdf_filename"]
    root = shares.pdf_storage_dir() if scope(pdf) == "legacy" else shares.workspace_pdf_dir(user["user_id"])
    if not root or (root / name).is_symlink():
        return None
    return shares.safe_resolve_pdf_path(name, workspace_user_id=None if scope(pdf) == "legacy" else user["user_id"])


def object_key(pdf):
    """Accept only the configured recipe namespace. Never fetch an input URL directly."""
    key = pdf["r2_object_key"]
    base = r2.config_values()["public_base_url"].rstrip("/")
    url = pdf["r2_public_url"]
    if not key and base and url.startswith(base + "/"):
        key = unquote(url[len(base) + 1:])
    try:
        if not key or "\\" in key or "%" in key or any(p in ("", ".", "..") for p in key.split("/")):
            return ""
        return r2.validate_object_key(key, allowed_prefixes=(r2.PDF_OBJECT_PREFIX,))
    except r2.CloudflareR2StorageError:
        return ""


def public_destination(key):
    if not key or not r2.config_values()["public_base_url"]:
        return ""
    url = r2.get_public_url_for_object_key(key)
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        return ""
    return url


def recipe(pdf):
    if not pdf["recipe_url"]:
        return {}
    saved = edit.load_recipe_output_metadata(pdf["recipe_url"]) or {}
    if saved.get("source_url") != pdf["recipe_url"]:
        return {}
    if pdf["info"].get("revision") and edit.recipe_pdf_revision(saved, kind(pdf)) != pdf["info"]["revision"]:
        raise ValueError("Recipe changed since the library was loaded.")
    return saved


def verdict(status, message, **facts):
    return {"status": status, "message": message, **facts}


def inspect_file(path, pdf, saved):
    """Share the export validator. Never send extracted text or paths to the client."""
    if not path or not path.is_file():
        return verdict("missing", "The file is missing.")
    size = path.stat().st_size
    if size > MAX_BYTES:
        return verdict("unverified", "The file exceeds the 50 MB check limit.", size=size)
    with path.open("rb") as stream:
        header = stream.read(32)
    if not header.startswith(b"%PDF-"):
        if header.lstrip().startswith(b"<"):
            return verdict("invalid", "A webpage was returned instead of a PDF.", size=size)
        return verdict("corrupted", "The file is empty or has no PDF header.", size=size)
    generated = kind(pdf) == GENERATED
    report = extract.validate_generated_recipe_pdf(
        path, expected_recipe=saved if generated else None, require_recipe_evidence=generated,
        allow_menu_archive=generated,
    )
    facts = dict(size=size, pages=report["page_count"], sha256=report["sha256"])
    if report["browser_error"]:
        return verdict("invalid", "This PDF contains a saved browser error page.",
                       code=report["browser_error_code"] or "BROWSER_ERROR", **facts)
    if not report["page_count"] or any("structure or text extraction" in e for e in report["errors"]):
        return verdict("corrupted", "The PDF could not be read or has no pages.", **facts)
    if not report["text_length"]:
        return verdict("unverified", "No text was detected. Review this scanned or image-based PDF.", **facts)
    if report.get("menu_archive"):
        return verdict("healthy", "Existing menu PDF verified against its saved source.", menu_archive=True, **facts)
    if generated:
        evidence = extract._recipe_pdf_expected_evidence(saved)
        if not evidence["title"] or not evidence["ingredients"] or not evidence["instructions"]:
            return verdict("unverified", "Insufficient saved recipe details to verify the contents.", **facts)
        matched = set(report["matched_evidence"])
        if (report["missing_evidence"] or not matched.intersection(evidence["ingredients"])
                or not matched.intersection(evidence["instructions"])):
            return verdict("invalid", "The PDF does not match the saved recipe.", **facts)
    if not report["ok"]:
        return verdict("corrupted", "The PDF did not pass document validation.", **facts)
    return verdict("healthy", "Recipe content verified." if generated else "Original document is readable.", **facts)


def inspect_bytes(blob, pdf, saved, known=()):
    fingerprint = hashlib.sha256(blob).hexdigest()
    for check in known:
        if check.get("sha256") == fingerprint:
            return {k: v for k, v in check.items() if k not in ("etag", "http")}
    with tempfile.TemporaryDirectory(prefix="pdf-check-") as folder:
        path = Path(folder) / "check.pdf"
        path.write_bytes(blob)
        return inspect_file(path, pdf, saved)


def remote_failure(data):
    if data.get("code") == "access_denied":
        return verdict("denied", "Cloudflare denied access to the object.")
    if data.get("code") == "not_found" or data.get("ok") and data.get("exists") is False:
        return verdict("missing", "The Cloudflare object was not found.")
    if data.get("code") == "missing_env":
        return verdict("unverified", "Cloudflare storage is not configured.")
    return verdict("temporary", "Cloudflare could not be checked. Try again later.")


def cloud_check(pdf, saved, checks, previous):
    key = object_key(pdf)
    if not key:
        return verdict("unverified", "No approved Cloudflare object was identified.")
    head = r2.head_pdf_object(key)
    if not head.get("ok") or not head.get("exists"):
        return remote_failure(head)
    if head.get("size_bytes", 0) > MAX_BYTES:
        return verdict("unverified", "The Cloudflare copy exceeds the 50 MB check limit.")
    etag = head.get("etag")
    if head.get("size_bytes") == 0:
        # A range request on an empty object fails even with a valid key.
        return verdict("corrupted", "The Cloudflare PDF is empty.", size=0,
                       etag=etag, sha256=hashlib.sha256(b"").hexdigest())
    if etag and previous.get("etag") == etag and previous.get("status") == "healthy":
        return previous
    response = r2.read_pdf_object_bytes(key, MAX_BYTES + 1, expected_etag=etag)
    if not response.get("ok"):
        return remote_failure(response)
    blob = response["bytes"]
    if len(blob) > MAX_BYTES or head.get("size_bytes", len(blob)) != len(blob):
        return verdict("temporary", "The Cloudflare copy changed or the transfer was incomplete.")
    return dict(inspect_bytes(blob, pdf, saved, checks.values()), etag=etag)


def public_check(pdf, saved, checks):
    destination = public_destination(object_key(pdf))
    if not destination:
        return verdict("unverified", "No approved public storage destination is configured.")
    if pdf["r2_public_url"] != destination:
        return verdict("broken", "The saved URL differs from the configured public link.")
    # No session cookies, implicit netrc credentials, proxy credentials or redirects.
    with requests.Session() as client:
        client.trust_env = False
        client.headers["Cache-Control"] = "no-cache"
        deadline = time.monotonic() + 18
        with client.get(destination, timeout=(4, 8), stream=True, allow_redirects=False) as response:
            code = response.status_code
            if code in (404, 410):
                return verdict("missing", "The public link did not return a file.", http=code)
            if code in (401, 403):
                return verdict("denied", "The public link requires permission.", http=code)
            if code in (408, 429) or code >= 500:
                return verdict("temporary", "The public link is temporarily unavailable.", http=code)
            if code != 200:
                return verdict("broken", "The public link returned an unexpected response.", http=code)
            length = response.headers.get("Content-Length", "")
            if length.isdigit() and int(length) > MAX_BYTES:
                return verdict("unverified", "The public copy exceeds the 50 MB check limit.", http=code)
            blob = bytearray()
            for chunk in response.iter_content(65536):
                if len(blob) + len(chunk) > MAX_BYTES:
                    return verdict("unverified", "The public copy exceeds the 50 MB check limit.", http=code)
                if time.monotonic() > deadline:
                    raise requests.Timeout()
                blob.extend(chunk)
            if length.isdigit() and not response.headers.get("Content-Encoding") and int(length) != len(blob):
                return verdict("temporary", "The public transfer was incomplete. Try again later.", http=code)
            return dict(inspect_bytes(blob, pdf, saved, checks.values()), http=code)


def safely(operation):
    try:
        return operation()
    except PermissionError:
        return verdict("denied", "Permission to read this file was denied.")
    except Exception:
        return verdict("temporary", "This destination could not be checked. Try again later.")


def check(user, pdf, previous=None, *, reuse=False):
    saved = recipe(pdf)
    checks = {}
    cached = (previous or {}).get("checks", {})
    if pdf["local_available"] or pdf.get("local_expected"):
        local = cached.get("local", {})
        checks["local"] = local if reuse and local.get("sha256") else safely(
            lambda: inspect_file(local_path(user, pdf), pdf, saved))
    if pdf["r2_object_key"] or pdf["r2_public_url"]:
        checks["cloud"] = safely(lambda: cloud_check(pdf, saved, checks, cached.get("cloud", {})))
    if pdf["r2_public_url"]:
        marker = cached.get("cloud", {}).get("etag")
        public = cached.get("public", {})
        if (reuse and marker and marker == checks["cloud"].get("etag") and public.get("status") == "healthy"
                and public.get("sha256") == checks["cloud"].get("sha256")):
            checks["public"] = public
        else:
            checks["public"] = safely(lambda: public_check(pdf, saved, checks))
    link = pdf.get("active_share") or pdf.get("last_link")
    if link:
        if link.get("revoked") or shares.is_share_expired(link):
            # A deliberately disabled link is not a failed document.
            state = "revoked" if link.get("revoked") else "expired"
            checks["app"] = verdict(state, "This link is no longer active.")
        else:
            def inspect_link():
                resolved = shares.resolve_share_token(link["token"])
                if not resolved["ok"] or resolved["pdf_path"] != local_path(user, pdf):
                    return verdict("broken", "The app link no longer resolves to this document.")
                local = checks["local"]
                if local["status"] != "healthy":
                    return verdict(local["status"], "This app link depends on the local PDF.")
                return verdict("healthy", "App link verified. Downloads " +
                               ("enabled." if resolved["record"]["allow_download"] else "disabled."))
            checks["app"] = safely(inspect_link)
    ordered = [result for state in PRIORITY for result in checks.values() if result["status"] == state]
    primary = ordered[0] if ordered else verdict("unverified", "No copy could be checked.")
    return {"status": primary["status"], "message": primary["message"], "checks": checks}
