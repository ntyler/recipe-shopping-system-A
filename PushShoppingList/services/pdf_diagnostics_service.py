"""Read-only generated PDF inventory. Do not probe remote URLs or refresh caches here."""
from collections import defaultdict
from urllib.parse import urlsplit

from PushShoppingList.services import pdf_health_service as health
from PushShoppingList.services import pdf_management_service as library
from PushShoppingList.services import pdf_publication_service as publication
from PushShoppingList.services import pdf_repair_service as repairs
from PushShoppingList.services import pdf_trash_service as trash
from PushShoppingList.services import recipe_edit_service as edit
from PushShoppingList.services import storage_service as storage


def _site(url):
    try:
        source = urlsplit(url)
        return (source.hostname or "") if source.scheme in ("https", "http") else ""
    except ValueError:
        return ""


def _failure_message(entry):
    detail = entry.get("message") if entry.get("status") == "failed" else ""
    return detail or "Cloud synchronization or verification previously failed."


def _inspect(user, pdf, saved, history):
    issues = {}
    if not saved or health.scope(pdf) != "workspace":
        issues["metadata"] = "This generated PDF has no unique saved recipe in this workspace."
    elif not saved.get("ingredients") or not saved.get("instructions"):
        issues["review"] = "Review the saved ingredients and instructions before regenerating."

    # Inspect only authorized library files. Paths embedded in legacy recipe data
    # may be obsolete or refer to a different machine.
    local = {}
    if pdf["local_available"]:
        local = health.safely(lambda: health.inspect_file(library.local_path(user, pdf), pdf, saved))
        if local["status"] != "healthy":
            issue = {"invalid": "invalid", "corrupted": "invalid", "missing": "missing"}.get(local["status"], "review")
            issues[issue] = local["message"]
    elif pdf.get("local_expected") or not pdf["r2_public_url"]:
        issues["missing"] = "The expected local generated PDF is missing."

    registered = bool(pdf["r2_object_key"] or pdf["r2_public_url"])
    conflict = repairs.generated_reference_conflict(saved, pdf) if saved else ""
    if conflict:
        issues["metadata"] = conflict
    if registered:
        key = repairs.canonical_key(pdf)
        if not key or not pdf["r2_public_url"] or health.public_destination(key) != pdf["r2_public_url"]:
            issues["metadata"] = "Review the Cloudflare key and public link for this recipe."
        if pdf["info"].get("private"):
            issues["metadata"] = "A document marked private still has Cloudflare details."

    result = health.saved_result(history, user, pdf)
    status = publication.cloud_state(user, pdf, result)
    entry = publication.record(user, pdf)
    if status == "failed":
        issues["failed"] = _failure_message(entry)
    elif status == "missing":
        issues["missing"] = "The last storage check found a missing cloud copy or public link."
    elif status in ("unchecked", "review", "pending"):
        issues.setdefault("review", "Cloud verification is incomplete. Run Check Cloud Storage.")
    if status == "outdated" or (entry.get("revision") and (
            entry["revision"] != pdf["info"].get("revision") or entry.get("layout") != publication.LAYOUT)):
        issues["outdated"] = "The saved recipe, PDF layout or stored copies have changed."
    if local.get("status") == "healthy" and entry.get("sha256") and local["sha256"] != entry["sha256"]:
        issues["outdated"] = "The local PDF differs from the last published version."
    for target in ("cloud", "public"):
        if result.get("checks", {}).get(target, {}).get("status") in ("invalid", "corrupted"):
            issues.setdefault("invalid", "The last storage check found invalid PDF content online.")
    return issues


def report(user):
    """Return only scoped display details. One document may have several findings."""
    owner = user.get("user_id")
    if not owner or owner != storage.active_user_id() or owner != storage.safe_user_id(owner):
        raise trash.Conflict("Open your signed-in recipe workspace to run diagnostics.")
    counts = dict(missing=0, invalid=0, outdated=0, failed=0, metadata=0, review=0)
    output = {"scanned": 0, "counts": counts, "items": []}
    if not (storage.USER_DATA_DIR / owner / "recipe-extractor").is_dir():
        return output

    def add(title, url, key, issues):
        output["scanned"] += 1
        if not issues:
            return
        for issue in issues:
            counts[issue] += 1
        output["items"].append({"title": str(title or "Untitled recipe"), "site": _site(url), "id": key,
                                "issues": list(issues), "reasons": list(issues.values())})

    state = trash.load(user)
    history = health.history(user)
    excluded = {entry.get("recipe") for entries in (state["trash"], state.get("pending_cloud_trash", {}))
                for entry in entries.values() if entry.get("kind") == health.GENERATED and entry.get("recipe")}
    records = defaultdict(list)
    for saved in edit._pdf_records(include_local=True):
        if not isinstance(saved, dict):
            continue
        url = edit.recipe_output_identity_url(saved)
        if saved.get("generated_pdf_detached"):
            excluded.add(url)
        elif url:
            records[url].append(saved)
        else:
            add(saved.get("recipe_title"), "", "", {"metadata": "The saved recipe has no source identity."})

    seen = set()
    for key, pdf in library.documents(user, state).items():
        url = pdf["recipe_url"]
        if health.kind(pdf) != health.GENERATED or url in excluded:
            continue
        seen.add(url)
        matches = records.get(url, [])
        saved = matches[0] if len(matches) == 1 else {}
        issues = _inspect(user, pdf, saved, history)
        add(trash.title(state, key, pdf), url, key, issues)

    # A saved recipe with no file or cloud metadata has no library row.
    for url, matches in records.items():
        if url in seen or url in excluded:
            continue
        saved = matches[0]
        issues = {"missing": "This recipe has no generated PDF in the library."}
        path = edit.recipe_pdf_path(url, health.GENERATED)
        identity = {"storage": "workspace", "recipe_url": url, "pdf_filename": path.name, "info": {"pdf_kind": health.GENERATED}}
        entry = publication.record(user, identity)
        if entry.get("status") == "failed":
            issues["failed"] = _failure_message(entry)
        if len(matches) != 1:
            issues["metadata"] = "Several saved recipes have this identity."
        elif path.exists() or path.is_symlink():
            issues["metadata"] = "A file exists but its recipe association needs review."
        elif edit.normalize_recipe_pdf_storage_metadata(saved, health.GENERATED)["public_url"]:
            issues["metadata"] = "A saved public link has no matching generated PDF record."
        if not saved.get("ingredients") or not saved.get("instructions"):
            issues["review"] = "Review the saved ingredients and instructions before generating."
        add(saved.get("recipe_title") or saved.get("title"), url, "", issues)

    output["items"].sort(key=lambda row: (row["title"].casefold(), row["site"], row["id"]))
    return output
