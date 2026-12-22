"""Workspace library metadata and recoverable logical Trash, separate from recipe data."""
import hashlib
import json
import re
from datetime import timedelta
from uuid import uuid4

from PushShoppingList.services import pdf_health_service as health
from PushShoppingList.services import pdf_share_service as shares
from PushShoppingList.services import storage_service as storage
from PushShoppingList.services.durable_document_runtime_service import atomic_write_json

RETENTION = timedelta(days=30)


class Conflict(Exception):
    """Safe, user-facing explanation for skipping an operation."""


def root(user):
    return storage.user_data_root(user["user_id"]) / "pdf-library"


def load(user):
    path = root(user) / "management.json"
    if not path.exists():
        return {"trash": {}, "names": {}, "reviews": {}, "audit": []}
    state = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(state.get("trash"), dict):
        raise Conflict("PDF library records need attention. No files were changed.")
    return state


def record(user, state, action, key, outcome="completed", detail=""):
    state["audit"].append({"action": action, "id": key, "at": shares.now_iso(),
                           "result": outcome, "detail": detail})
    atomic_write_json(root(user) / "management.json", state)


def title(state, key, pdf):
    return state["names"].get(key) or pdf["title"]


def rename(user, state, key, value):
    if (not isinstance(value, str) or not 1 <= len(value.strip()) <= 150
            or re.search(r"[\x00-\x1f\x7f]", value)):
        raise Conflict("Enter a display title of 1–150 characters.")
    state["names"][key] = value.strip()
    record(user, state, "rename", key)


def rows(state):
    now = shares.utc_now()
    return [{**{field: entry.get(field) for field in (
        "title", "filename", "kind", "recipe", "size", "removed", "expires", "local", "cloud", "sharing", "cloud_deleted",
    )}, "id": key, "days": max(0, (shares.parse_iso_datetime(entry["expires"]) - now + timedelta(days=1, seconds=-1)).days)}
        for key, entry in state["trash"].items()]


def backup_path(user, key, location):
    if not re.fullmatch("[0-9a-f]{64}", key) or location not in ("local", "cloud"):
        raise Conflict("Invalid backup identifier.")
    return root(user) / "trash" / (key + "-" + location + ".pdf")


def backup(user, key, location, data):
    path = backup_path(user, key, location)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        try:
            with path.open("xb") as stream:
                stream.write(data)
        except Exception:
            path.unlink(missing_ok=True)
            raise
    digest = hashlib.sha256(data).hexdigest()
    if health.r2.pdf_file_sha256(path) != digest:
        raise Conflict("The recovery copy could not be verified.")
    return digest


def verified_backup(user, key, entry, location):
    path = backup_path(user, key, location)
    if not path.is_file() or path.is_symlink() or health.r2.pdf_file_sha256(path) != entry["backups"][location]:
        raise Conflict("The recovery copy could not be verified. Check storage before retrying.")
    return path


def prepare(user, state, key, pdf, facts, copies):
    """Verify private recovery copies before any destructive storage operation."""
    now = shares.utc_now()
    backups = {}
    pending = state.get("pending_cloud_trash", {}).get(key)
    for location, content in copies.items():
        # A failed conditional delete may be followed by a new version. Keep
        # the earlier snapshot in recovery rather than blocking the new one.
        if pending and location in pending["backups"] and (
                pending["backups"][location] != hashlib.sha256(content).hexdigest()):
            prior = verified_backup(user, key, pending, location)
            recovery = root(user) / "recovery" / key
            recovery.mkdir(parents=True, exist_ok=True)
            prior.rename(recovery / (uuid4().hex + "-" + location + ".pdf"))
        backups[location] = backup(user, key, location, content)
    return {
        "title": title(state, key, pdf), "filename": pdf["pdf_filename"], "kind": health.kind(pdf),
        "recipe": pdf["recipe_url"], "size": pdf["size"], "removed": shares.iso_from_datetime(now),
        "expires": shares.iso_from_datetime(now + RETENTION), "storage": health.scope(pdf),
        "local": pdf["local_available"], "cloud": bool(pdf["r2_object_key"] or pdf["r2_public_url"]),
        "sharing": bool(facts["links"] or pdf["r2_public_url"]), "facts": facts, "backups": backups,
    }


def finish(user, state, key, action):
    entry = state["trash"].pop(key)
    if action == "delete":
        state["names"].pop(key, None)
    record(user, state, action, key)
    for location in entry["backups"]:
        path = backup_path(user, key, location)
        try:
            path.unlink(missing_ok=True)
        except OSError:
            record(user, state, action, key, "partial", "Recovery file cleanup pending.")
