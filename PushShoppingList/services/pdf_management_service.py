"""Server-selected PDF operations. No paths or object keys accepted from the UI."""
import hashlib
import json
import tempfile
from pathlib import Path
from urllib.parse import unquote
from zipfile import ZipFile, ZIP_STORED

from flask import current_app
from itsdangerous import BadSignature, URLSafeTimedSerializer
from werkzeug.utils import secure_filename

from PushShoppingList.services import cloudflare_pdf_admin_service as admin
from PushShoppingList.services import cloudflare_r2_storage as r2
from PushShoppingList.services import durable_document_runtime_service as durable
from PushShoppingList.services import pdf_duplicate_service as duplicates
from PushShoppingList.services import pdf_health_service as health
from PushShoppingList.services import pdf_repair_service as repairs
from PushShoppingList.services import pdf_share_service as shares
from PushShoppingList.services import pdf_trash_service as trash
from PushShoppingList.services import recipe_edit_service as edit
from PushShoppingList.services import storage_service as storage
from PushShoppingList.services.pdf_trash_service import Conflict

ACTIONS = {"trash", "trash_cloud", "restore", "delete", "remove_local", "remove_cloud"}


def documents(user, state, *, trashed=False):
    items = {}
    for pdf in shares.list_available_pdfs(user):
        key = health.identity(user, pdf)
        if (key in state["trash"]) == trashed:
            items[key] = pdf
    if trashed:
        for key, entry in state["trash"].items():
            if key in items or entry["cloud"]:
                continue
            # A missing standalone local file can still be restored from its
            # private snapshot. Never infer an external destination from Trash.
            pdf = {"pdf_filename": entry["filename"], "recipe_url": entry["recipe"],
                   "info": {"pdf_kind": entry["kind"]}, "storage": entry["storage"],
                   "title": entry["title"], "local_available": False, "size": 0,
                   "r2_public_url": "", "r2_object_key": "", "r2_uploaded_at": ""}
            if key == health.identity(user, pdf):
                items[key] = pdf
    return items


def listing(user, state, items, history):
    return {"trash": trash.rows(state), "duplicates": duplicates.snapshot(user, items, state, history)}


def links_for(user, pdf):
    workspace = health.scope(pdf) == "workspace"
    links = [link for link in shares.load_share_links(include_tokens=True)["links"]
             if shares.workspace_link(link) == workspace and Path(link["pdf_filename"]) == Path(pdf["pdf_filename"])]
    if not workspace and not shares.legacy_allowed(user, links):
        raise Conflict("This document is no longer available.")
    return [link for link in links if shares.share_owned_by(link, user) and shares.is_share_active(link)]


def local_path(user, pdf):
    path = health.local_path(user, pdf)
    if not path or path.name != pdf["pdf_filename"] or path.parent.is_symlink():
        raise Conflict("The document location could not be verified.")
    return path


def local_facts(path):
    if not path.exists():
        return None
    if not path.is_file() or path.is_symlink() or path.stat().st_size > health.MAX_BYTES:
        raise Conflict("This file cannot be safely backed up within the 50 MB limit.")
    return {"hash": r2.pdf_file_sha256(path), "modified": path.stat().st_mtime_ns, "bytes": path.stat().st_size}


def remote_facts(pdf, optional=False):
    if not pdf["r2_object_key"] and not pdf["r2_public_url"]:
        return None
    key = repairs.canonical_key(pdf)
    unknown = {"unknown": True, "target": health.digest(pdf["r2_object_key"], pdf["r2_public_url"])}
    if (not key or health.scope(pdf) != "workspace" or
            pdf["r2_public_url"] != health.public_destination(key) or
            pdf["info"].get("bucket") and pdf["info"]["bucket"] != r2.config_values()["bucket_name"]):
        if optional:
            return unknown
        raise Conflict("Cloudflare ownership or the public destination could not be verified.")
    head = r2.head_pdf_object(key)
    if not head.get("ok") or (head.get("exists") and not head.get("etag")):
        if optional:
            return unknown
        raise Conflict("Cloudflare is unavailable. Check again before continuing.")
    return {"target": unknown["target"], "exists": head["exists"], "etag": head.get("etag"),
            "bytes": head.get("size_bytes", 0)}


def cloud_bytes(pdf, remote):
    if not remote or not remote.get("exists") or remote["bytes"] > health.MAX_BYTES:
        raise Conflict("A readable Cloudflare copy within the 50 MB limit is required.")
    if remote["bytes"] == 0:
        return b""
    blob = repairs.read_cloud(repairs.canonical_key(pdf), remote)
    if len(blob) != remote["bytes"]:
        raise Conflict("The cloud transfer was incomplete.")
    return blob


def without_asset(record, kind, *, remove_local, remove_cloud):
    result = dict(record)
    generated = kind == health.GENERATED
    if generated and isinstance(result.get("pdf_generation"), dict):
        generation = dict(result["pdf_generation"])
        if remove_local:
            generation.pop("generated_pdf_path", None)
        if remove_cloud:
            generation.pop("generated_cloudflare_pdf_path", None)
        result["pdf_generation"] = generation
    prefix = edit.pdf_metadata_field_prefix(kind)
    names = [prefix + "_path", "generated_pdf_path" if generated else "source_pdf_path"]
    if not generated:
        names.append("pdf_path")
    meta = dict(result.get("pdf") or {})
    current = dict(meta.get(kind) or {})
    short = "generated" if generated else "source"
    if remove_local:
        for name in names:
            result.pop(name, None)
        current.pop("local_path", None)
        if not generated:
            meta.pop("local_path", None)
        result[short + "_pdf_local_available"] = False
        result[prefix + "_local_available"] = False
    if remove_cloud:
        for name in (prefix + "_url", prefix + "_uploaded_at", prefix + "_object_key",
                     prefix + "_status", short + "_cloudflare_pdf_url", short + "_cloudflare_pdf_path"):
            result.pop(name, None)
        if not generated:
            result.pop("cloudflare_pdf_url", None)
        for name in ("r2_object_key", "r2_public_url", "cloudflare_r2", "uploaded_at", "etag",
                     "sha256", "verified_at", "cloud_status", "size_bytes", "validation"):
            current.pop(name, None)
            if not generated:
                meta.pop(name, None)
    if current:
        meta[kind] = current
    else:
        meta.pop(kind, None)
    result["pdf"] = meta
    return result


def ensure_independent(user, pdf, *, cloud, local):
    """Confirm no second recipe, menu or workspace relies on the selected artifact."""
    key = repairs.canonical_key(pdf) if cloud else ""
    lookup = admin.known_object_key_lookup([key]) if key else {}
    own = storage.user_data_root(user["user_id"])
    target = local_path(user, pdf)
    expected = Path(edit.recipe_output_json_path(pdf["recipe_url"], output_folder=edit.OUTPUT_FOLDER)).resolve() if pdf["recipe_url"] else None
    if expected and (health.scope(pdf) != "workspace" or edit.recipe_pdf_path(
            pdf["recipe_url"], health.kind(pdf)).name != target.name):
        raise Conflict("The recipe and PDF location do not match.")

    def check(data, same_owner, current):
        if current:
            data = without_asset(data, health.kind(pdf), remove_local=local, remove_cloud=cloud)
        if key and key in admin.pdf_object_keys_from_value(data, known_lookup=lookup):
            raise Conflict("Another record references this Cloudflare object.")
        if local:
            raw = unquote(json.dumps(data, ensure_ascii=False)).replace("\\\\", "/").casefold()
            if target.as_posix().casefold() in raw or (same_owner and (
                    '"/' + target.name.casefold() + '"' in raw or
                    '"' + target.name.casefold() + '"' in raw or
                    '/pdfs/view/' + target.name.casefold() in raw or
                    '/data/pdf/' + target.name.casefold() in raw)):
                raise Conflict("Another record references this local PDF.")

    roots = [storage.PACKAGE_DIR]
    for base in (storage.USER_DATA_DIR, storage.GUEST_DATA_DIR):
        if base.is_dir():
            roots.extend(p for p in base.iterdir() if p.is_dir())
    legacy = admin.LEGACY_EXTRACTOR_DIR / "data"
    candidates = [(path, health.scope(pdf) == "legacy")
                  for directory in (legacy, legacy / "output") for path in directory.glob("*.json")]
    candidates.extend((path, root == own) for root in roots for path in admin.reference_json_paths_for_root(root))
    link_file = shares.pdf_share_links_file().resolve()
    for path, same_owner in candidates:
        if path.is_symlink():
            raise Conflict("A storage reference could not be verified.")
        if path.resolve() == link_file:
            continue  # Active share tokens are checked and revoked separately.
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        check(data, same_owner, path.resolve() == expected and isinstance(data, dict)
              and data.get("source_url") == pdf["recipe_url"])
    if durable.durable_backend_mode() not in ("json", "shadow"):
        api, db, status = durable._schema_path_and_status()
        if not status.get("available"):
            raise Conflict("Database reference checks are unavailable.")
        with api.existing_application_read_connection(db) as conn:
            for owner, domain, name, raw in conn.execute(
                "SELECT workspace_id,domain,source_name,document_json FROM durable_documents "
                "WHERE domain IN ('recipes','menus')"
            ):
                data = json.loads(raw)
                same = owner == user["user_id"]
                current = same and domain == "recipes" and name == edit.RECIPE_OUTPUT_SOURCE_KEY and (
                    isinstance(data, dict) and data.get("source_url") == pdf["recipe_url"])
                check(data, same, current)


def facts_for(user, pdf, action, entry, pending=None):
    path = local_path(user, pdf)
    local = local_facts(path)
    remote = remote_facts(pdf, optional=action in ("trash", "restore"))
    links = links_for(user, pdf)
    facts = {"local": local, "cloud": remote, "revision": pdf["info"].get("revision"),
             "links": sorted(health.digest(r["token"], r["expires_at"]) for r in links)}
    if pending and action in ("trash", "trash_cloud") and not (remote and remote.get("exists")):
        # The delete may have succeeded even if the connection dropped before
        # the final HEAD. Require fresh confirmation and the original backup.
        if action != "trash_cloud" or not remote or remote["target"] != pending["target"]:
            raise Conflict("A cloud deletion is pending. Retry Delete Cloud Copy & Move to Trash first.")
        trash.verified_backup(user, health.identity(user, pdf), pending, "cloud")
        facts["resume_cloud_trash"] = pending["backups"]["cloud"]
    if entry:
        old = entry["facts"]
        # A failed cloud upload may leave an already restored local file with a
        # new mtime. Allow retry only when its bytes match the recovery copy.
        recovery = entry["backups"].get("local")
        if entry.get("cloud_deleted") and not recovery:
            recovery = entry["backups"]["cloud"]
        restored = action == "restore" and local and local["hash"] == recovery
        if not restored and local != old["local"] and (local or "local" not in entry["backups"]):
            raise Conflict("A newer or changed local file was found. No file will be overwritten.")
        if entry.get("cloud_deleted"):
            # A metadata write can fail after a successful R2 deletion. Only
            # allow clearing the original, confirmed-missing target on retry.
            if remote and (remote.get("exists") is not False or remote["target"] != old["cloud"]["target"]):
                raise Conflict("The cloud destination changed after deletion. Review the new copy first.")
        elif remote != old["cloud"]:
            # Only restore a missing object at its original approved destination.
            # A replacement or unverified object must never be overwritten.
            if not (remote and remote.get("exists") is False and "cloud" in entry["backups"]
                    and old["cloud"].get("exists") and remote["target"] == old["cloud"]["target"]):
                raise Conflict("Cloudflare changed since removal. Check the stored copy first.")
            if action == "restore":
                ensure_independent(user, pdf, cloud=True, local=False)
                backup = trash.verified_backup(user, health.identity(user, pdf), entry, "cloud")
                validation = health.extract.validate_generated_recipe_pdf(
                    backup, health.recipe(pdf), require_recipe_evidence=True)
                if not validation["ok"]:
                    raise Conflict("Cannot safely republish this recovery copy. Check the saved recipe.")
                facts["restore_cloud"] = True
        for location in entry["backups"]:
            trash.verified_backup(user, health.identity(user, pdf), entry, location)
    if action in ("remove_cloud", "remove_local", "delete", "trash_cloud"):
        if action == "trash_cloud":
            if not remote or not (remote.get("exists") or facts.get("resume_cloud_trash")):
                raise Conflict("No Cloudflare copy was found. Use Move to Trash instead.")
            if not health.recipe(pdf):
                raise Conflict("The recipe for this Cloudflare copy could not be verified.")
        if action == "remove_local":
            if links:
                raise Conflict("Revoke active AI Pantry links before removing their local copy.")
            if not local or not remote or not remote.get("exists"):
                raise Conflict("A verified local and cloud pair is required.")
            checked = health.check(user, pdf)["checks"]
            if any(checked.get(k, {}).get("status") != "healthy" for k in ("cloud", "public")):
                raise Conflict("The Cloudflare object and public URL must both be healthy.")
            if checked["cloud"]["sha256"] != local["hash"] or checked["public"]["sha256"] != local["hash"]:
                raise Conflict("The copies differ. Compare them before removing the local PDF.")
        if action == "remove_cloud":
            if not local or not remote or not remote.get("exists") or health.inspect_file(
                    path, pdf, health.recipe(pdf))["status"] != "healthy":
                raise Conflict("A healthy local PDF and verified Cloudflare object are required.")
        if remote and remote.get("exists") and remote["bytes"] > health.MAX_BYTES:
            raise Conflict("The Cloudflare object exceeds the 50 MB recovery limit.")
        ensure_independent(user, pdf, cloud=bool(remote and action != "remove_local"),
                            local=action != "remove_cloud" and (action != "trash_cloud" or not local))
    return facts


def signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="pdf-management-v1")


def approval(user, action, key, facts, entry):
    return health.digest(user["user_id"], action, key, facts, entry)


def preview(user, state, action, key, pdf):
    entry = state["trash"].get(key)
    facts = facts_for(user, pdf, action, entry, state.get("pending_cloud_trash", {}).get(key))
    return {"id": key, "title": trash.title(state, key, pdf), "kind": health.kind(pdf),
            "local": bool(facts["local"]), "cloud": bool((facts["cloud"] or {}).get("exists")),
            "public": bool(pdf["r2_public_url"]), "links": len(facts["links"]),
            "unknown": bool((facts["cloud"] or {}).get("unknown")),
            "restore_cloud": facts.get("restore_cloud", False),
            "cloud_deleted": bool(entry and entry.get("cloud_deleted")),
            "resume_cloud_trash": bool(facts.get("resume_cloud_trash")),
            "size": (facts["local"] or facts["cloud"] or {}).get("bytes", 0),
            "approval": signer().dumps(approval(user, action, key, facts, entry))}


def remove_cloud(pdf, remote):
    key = repairs.canonical_key(pdf)
    result = r2.delete_pdf_object(key, expected_etag=remote["etag"])
    if not result.get("ok"):
        raise Conflict("Cloudflare did not confirm the conditional deletion. Recheck before retrying.")
    head = r2.head_pdf_object(key)
    if not head.get("ok") or head.get("exists") is not False:
        raise Conflict("The cloud deletion could not be verified. The recovery copy is retained.")


def save_after_cloud_deletion(pdf, path, *, local):
    """Detach just this PDF's public destination, preserving the other PDF kind."""
    saved = health.recipe(pdf)
    if not saved:
        raise Conflict("Recipe metadata could not be verified.")
    kind = health.kind(pdf)
    current = edit.normalize_recipe_pdf_storage_metadata(saved, kind)
    if (current["object_key"], current["public_url"]) != (pdf["r2_object_key"], pdf["r2_public_url"]):
        raise Conflict("The recipe's Cloudflare destination changed.")
    updated = without_asset(saved, kind, remove_local=not local, remove_cloud=True)
    if kind == health.GENERATED:
        updated["generated_pdf_private"] = True
    if local:
        short = "generated" if kind == health.GENERATED else "source"
        updated[short + "_pdf_path"] = str(path)
        updated[short + "_pdf_local_available"] = True
        updated[edit.pdf_metadata_field_prefix(kind) + "_local_available"] = True
    edit.save_recipe_output(pdf["recipe_url"], updated)


def apply(user, state, action, key, pdf, token):
    entry = state["trash"].get(key)
    facts = facts_for(user, pdf, action, entry, state.get("pending_cloud_trash", {}).get(key))
    try:
        if signer().loads(token, max_age=600) != approval(user, action, key, facts, entry):
            raise BadSignature("Changed")
    except BadSignature:
        raise Conflict("The preview expired or a dependency changed. Preview again.")
    local, remote = facts["local"], facts["cloud"]
    path = local_path(user, pdf)

    if action in ("trash", "trash_cloud"):
        copies = {}
        if local:
            copies["local"] = path.read_bytes()
            if hashlib.sha256(copies["local"]).hexdigest() != local["hash"]:
                raise Conflict("The PDF changed. Check again.")
        if remote and remote.get("exists"):
            copies["cloud"] = cloud_bytes(pdf, remote)
        if not copies and remote and remote.get("unknown"):
            raise Conflict("No recovery copy could be verified. Check Cloudflare first.")
        staged = trash.prepare(user, state, key, pdf, facts, copies)
        if action == "trash_cloud":
            if not facts.get("resume_cloud_trash"):
                state.setdefault("pending_cloud_trash", {})[key] = {
                    "target": remote["target"], "backups": staged["backups"],
                }
                trash.record(user, state, action, key, "pending")
            if local_facts(path) != local:
                raise Conflict("The local file changed. Preview again.")
            if remote_facts(pdf) != remote:
                raise Conflict("The Cloudflare copy changed. Preview again.")
            if facts.get("resume_cloud_trash"):
                staged["backups"]["cloud"] = facts["resume_cloud_trash"]
            else:
                remove_cloud(pdf, remote)
            staged.update(cloud=False, cloud_deleted=True)
        state.get("pending_cloud_trash", {}).pop(key, None)
        state["trash"][key] = staged
        trash.record(user, state, action, key)
        if action == "trash_cloud":
            try:
                save_after_cloud_deletion(pdf, path, local=bool(local))
            except Exception as exc:
                raise Conflict("Cloud copy deleted and PDF moved to Trash, but the saved cloud link could not be cleared. "
                               "Review the recipe before restoring.") from exc
        return
    if action == "restore":
        recovery = "cloud" if entry.get("cloud_deleted") and "local" not in entry["backups"] else "local"
        if not local and recovery in entry["backups"]:
            source = trash.verified_backup(user, key, entry, recovery)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as out:
                out.write(source.read_bytes())
            if r2.pdf_file_sha256(path) != entry["backups"][recovery]:
                raise Conflict("Restored PDF validation failed. The recovery copy is retained.")
        if entry.get("cloud_deleted") and (recovery == "cloud" or remote):
            save_after_cloud_deletion(pdf, path, local=True)
        if facts.get("restore_cloud"):
            source = trash.verified_backup(user, key, entry, "cloud")
            repairs.upload(user, pdf, {"status": "missing"}, source, health.recipe(pdf), path)
        trash.finish(user, state, key, action)
        return

    saved = health.recipe(pdf) if pdf["recipe_url"] else None
    if pdf["recipe_url"] and not saved:
        raise Conflict("Recipe metadata could not be verified.")
    cloud = action != "remove_local"
    disk = action != "remove_cloud"
    if remote and remote.get("exists") and cloud:
        if action == "remove_cloud":
            repairs.backup(user, pdf, "cloud.pdf", cloud_bytes(pdf, remote))
        remove_cloud(pdf, remote)
    if action == "delete":
        for link in links_for(user, pdf):
            if health.digest(link["token"], link["expires_at"]) not in facts["links"]:
                raise Conflict("A new link was created. Preview again.")
            if not shares.revoke_share_token(link["token"]).get("ok"):
                raise Conflict("Could not revoke an active link. The recovery copy is retained.")
    if local and disk:
        if local_facts(path) != local:
            raise Conflict("The local file changed. Preview again.")
        path.unlink()
    if saved:
        # Re-read before persisting so an update to the other PDF kind made
        # during the storage operation is preserved.
        latest = health.recipe(pdf)
        if not latest:
            raise Conflict("Recipe metadata changed. Check storage and retry.")
        updated = without_asset(latest, health.kind(pdf), remove_local=disk, remove_cloud=cloud)
        if health.kind(pdf) == health.GENERATED and cloud:
            updated["generated_pdf_private"] = True
            if action == "delete":
                updated["generated_pdf_detached"] = True
        edit.save_recipe_output(pdf["recipe_url"], updated)
    if action == "delete":
        trash.finish(user, state, key, action)
    else:
        trash.record(user, state, action, key)


def download(user, items):
    archive = tempfile.SpooledTemporaryFile(max_size=4 * 1024 * 1024)
    total = 0
    try:
        with ZipFile(archive, "w", ZIP_STORED) as output:
            for index, pdf in enumerate(items, 1):
                path = local_path(user, pdf)
                if path.exists() and local_facts(path):
                    blob = path.read_bytes()
                else:
                    blob = cloud_bytes(pdf, remote_facts(pdf))
                total += len(blob)
                if total > 200 * 1024 * 1024 or not blob.startswith(b"%PDF-"):
                    raise Conflict("Select readable PDFs totaling up to 200 MB.")
                name = secure_filename(Path(pdf["pdf_filename"]).stem)[:115] or "recipe"
                output.writestr(f"{index:03d}-{name}.pdf", blob)
        archive.seek(0)
        return archive
    except Exception:
        archive.close()
        raise
