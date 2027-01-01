"""Lifecycle of private receipt originals. Keep purchase evidence independent of files."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from threading import Thread
import time
import uuid

from werkzeug.utils import secure_filename

from . import pantry_receipts, pantry_service as pantry, purchase_receipts, storage_service
from . import receipt_cloud_files as cloud
from . import private_receipt_r2 as r2
from .file_lock_service import workspace_write_lock
from .private_receipt_r2 import StorageError

DEFAULTS = {"mode": "local", "days": 0}
DAYS = (0, 30, 90, 365)
MISSING = "The receipt original is unavailable. Refresh and try again."


@contextmanager
def locked_history():
    with pantry_receipts.HISTORY_LOCK, workspace_write_lock("receipt-history", timeout_seconds=10):
        yield pantry.load_receipt_history()


def preferences(history):
    return {**DEFAULTS, **history.get("receipt_storage", {})}


def _owner():
    return storage_service.active_user_id()


def location(record):
    if record.get("cloud_id"):
        return "cloud"
    if record.get("stored_path") or record.get("pasted_text"):
        return "local"
    return ""


def _parts(record):
    return record.get("photos") or [record]


def filename(record, number):
    part = _parts(record)[number-1]
    name = part.get("filename") or record.get("original_filename") or pantry.pantry_receipt_file_label(part)
    name = secure_filename(name)
    suffix = Path(name).suffix.lower()
    if suffix not in pantry_receipts.EXTENSIONS:
        suffix = Path(part.get("stored_path", "")).suffix.lower()
        return "Receipt" + (suffix if suffix in pantry_receipts.EXTENSIONS else ".txt")
    return name


def size(record):
    if record.get("cloud_id"):
        return int(record["original_bytes"])
    if record.get("pasted_text") and not record.get("stored_path"):
        return len(record["pasted_text"].encode())
    return sum(path.stat().st_size for part in _parts(record)
               if (path := pantry.receipt_file_for_record(part)))


def read_original(record, number=1):
    if not location(record) or not 1 <= number <= len(_parts(record)):
        raise FileNotFoundError
    if record.get("cloud_id"):
        part = cloud.parts(record)[number-1]
        return r2.Vault(_owner(), record["cloud_id"]).read(*cloud.address(part))
    if record.get("pasted_text") and not record.get("stored_path"):
        return record["pasted_text"].encode()
    file = pantry.receipt_file_for_record(_parts(record)[number-1])
    if not file or file.stat().st_size > pantry_receipts.FILE_LIMIT:
        raise FileNotFoundError
    return file.read_bytes()


def _preserve_evidence(record):
    # Legacy records may rely on the PDF for both duplicate matching and purchase details.
    if record.get("status") in ("cancelled", "failed") and not record.get("added_count"):
        return
    if "store_name" not in record or "purchase_date" not in record:
        summary = pantry.receipt_summary(record)
        for key in ("store_name", "store_id", "purchase_date", "receipt_total", "currency_code"):
            if summary.get(key):
                record.setdefault(key, summary[key])
    facts = purchase_receipts._import_evidence(record)
    if facts:
        record["checkout"] = facts


def _copies(record):
    if record.get("cloud_id"):
        return cloud.removal(record["cloud_id"], cloud.references(record))
    return {"paths": [part["stored_path"] for part in _parts(record) if part.get("stored_path")]}


def _remove(history, rid, copies):
    if copies.get("cloud_id"):
        # Recheck live references on every retry, including after a server restart.
        unused = cloud.unreferenced(history, rid, copies)
        if unused:
            vault = r2.Vault(_owner(), copies["cloud_id"])
            for key in unused:
                vault.delete(*key)
    for name in copies.get("paths", []):
        file = pantry.receipt_file_for_record({"stored_path": name})
        if file:
            file.unlink(missing_ok=True)


def finish_cleanup(history, record):
    """A persisted cleanup intent survives interrupted moves and temporary R2 outages."""
    if not record.get("remove_copies"):
        return
    try:
        _remove(history, record["receipt_id"], record["remove_copies"])
    except (OSError, StorageError):
        raise StorageError("File cleanup is pending. Restore storage access and retry cleanup.") from None
    record.pop("remove_copies")
    pantry.save_receipt_history(history)


def _forget(record):
    record["remove_copies"] = {**record.get("remove_copies", {}), **_copies(record)}
    record["original_removed"] = True
    if record.get("photo_rows"):
        record["review_photo_count"] = len(record["photos"])
    for field in ("stored_path", "original_filename", "pasted_text", "text_excerpt",
                  "photos", "cloud_id", "cloud_parts", "original_bytes"):
        record.pop(field, None)


def discard(history, record):
    finish_cleanup(history, record)
    if not location(record):
        raise StorageError(MISSING)
    _preserve_evidence(record)
    _forget(record)
    pantry.save_receipt_history(history)
    finish_cleanup(history, record)


def _plan_cloud(history, record, vault):
    contents = (read_original(record, n) for n in range(1, len(_parts(record))+1))
    return cloud.plan(history, vault, record["receipt_id"], contents)


def _cloud_copy(record, vault, parts, writes):
    for (rid, number), data in writes.items():
        vault.write(rid, number, data)
    # Keep type information for authenticated downloads. Never publish the object name.
    if not record.get("photos"):
        record["original_filename"] = filename(record, 1)
    for part in _parts(record):
        part.pop("stored_path", None)
    for field in ("stored_path", "pasted_text", "text_excerpt"):
        record.pop(field, None)
    record.update(cloud_id=vault.identity, cloud_parts=parts,
                  original_bytes=sum(part["size"] for part in parts))


def _local_copy(record, paths):
    root = Path(pantry.PANTRY_RECEIPT_UPLOAD_DIR)
    root.mkdir(parents=True, exist_ok=True)
    for n, name in enumerate(paths, 1):
        data = read_original(record, n)
        path = root / Path(name).name
        with path.open("xb") as file:
            file.write(data)
        if path.read_bytes() != data:
            raise StorageError("Could not verify the local copy.")
    for part, name in zip(_parts(record), paths):
        part["stored_path"] = name
    record["stored_path"] = paths[0]
    record.pop("cloud_id")
    record.pop("cloud_parts", None)
    record.pop("original_bytes")


def move(history, record, target):
    if target not in ("cloud", "local") or not location(record) or location(record) == target:
        raise StorageError("Choose a different storage location.")
    finish_cleanup(history, record)
    _preserve_evidence(record)
    original = _copies(record)
    if target == "cloud":
        vault = r2.Vault(_owner())
        parts, writes = _plan_cloud(history, record, vault)
        rollback = cloud.removal(vault.identity, writes)
    else:
        rollback = {"paths": [f"pantry_receipts/{uuid.uuid4().hex}{Path(filename(record, n)).suffix}"
                              for n in range(1, len(_parts(record))+1)]}
    # Until every part is verified, the source is authoritative and the new copy is disposable.
    record["remove_copies"] = rollback
    pantry.save_receipt_history(history)
    try:
        if target == "cloud":
            _cloud_copy(record, vault, parts, writes)
        else:
            _local_copy(record, rollback["paths"])
    except (StorageError, OSError):
        finish_cleanup(history, record)
        raise StorageError("Move failed. The original is still in its previous location.") from None
    record["remove_copies"] = original
    pantry.save_receipt_history(history)
    finish_cleanup(history, record)


def append(history, record):
    """Run inside the existing receipt write lock, after parsing but before acknowledging an upload."""
    mode = preferences(history)["mode"]
    record.pop("text_excerpt", None)
    if mode == "history":
        record["discard_after_review"] = True
    if record.get("status") == "failed":
        _forget(record)
        record.pop("checkout", None)
    elif mode == "cloud":
        # Staging is local only during recognition and verification. Never fall back to local
        # storage if the user selected cloud and the upload failed.
        vault = r2.Vault(_owner())
        old = _copies(record)
        parts, writes = _plan_cloud(history, record, vault)
        rollback = cloud.removal(vault.identity, writes)
        if record.get("status") == "pending" and (
                not writes or purchase_receipts.duplicate_import(record, records=history["receipts"])):
            record["duplicate_review"] = True
        try:
            _cloud_copy(record, vault, parts, writes)
        except Exception:
            try:
                _remove(history, record["receipt_id"], rollback)
            except StorageError:
                history["receipts"].append(dict(receipt_id=record["receipt_id"], status="failed",
                                                created_at=pantry.now_iso(), remove_copies=rollback))
                pantry.save_receipt_history(history)
            raise
        record["remove_copies"] = old
    history["receipts"].append(record)
    try:
        pantry.save_receipt_history(history)
    except Exception:
        if record.get("cloud_id"):
            history["receipts"].pop()
            _remove(history, record["receipt_id"], rollback)
        raise
    try:
        finish_cleanup(history, record)
    except StorageError:
        pass  # Already committed. The monitor will retry without duplicating the purchase.


def finalize(history, record):
    record.pop("duplicate_review", None)
    discard_after_review = record.pop("discard_after_review", False)
    if record["status"] == "added" and record.get("cloud_id"):
        # The second tab can finish first. An earlier, still-open review of the
        # same files is now redundant even if it initially created the objects.
        saved = cloud.references(record)
        for other in history["receipts"]:
            if (other.get("status") == "pending" and other.get("cloud_id") == record["cloud_id"]
                    and cloud.references(other) == saved):
                other["duplicate_review"] = True
    if record["status"] == "cancelled" or discard_after_review:
        if location(record):
            _preserve_evidence(record)
            _forget(record)
        if record["status"] == "cancelled" and not record.get("added_count"):
            record.pop("checkout", None)
    pantry.save_receipt_history(history)
    try:
        finish_cleanup(history, record)
    except StorageError:
        pass  # The inventory change is committed. Report queued cleanup in Settings.


def _past_age(record, days, now):
    try:
        created = datetime.fromisoformat(record["created_at"].replace("Z", "+00:00"))
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        return created + timedelta(days=days) <= now
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def duplicate_review_expired(record, now=None):
    return (record.get("status") == "pending" and not record.get("added_count") and bool(record.get("duplicate_review"))
            and _past_age(record, 1, now or datetime.now(timezone.utc)))


def expired(record, days, now):
    return duplicate_review_expired(record, now) or bool(
        days and location(record) and _past_age(record, days, now))


def cleanup_due(history, now=None):
    now = now or datetime.now(timezone.utc)
    days = preferences(history)["days"]
    for record in history["receipts"]:
        try:
            finish_cleanup(history, record)
            if duplicate_review_expired(record, now):
                record.update(status="cancelled", last_updated=now.isoformat(), added_count=0)
                for field in ("pending_candidates", "photo_rows", "photo_checks", "photo_revision", "photo_skips"):
                    record.pop(field, None)
                finalize(history, record)
            elif expired(record, days, now):
                discard(history, record)
        except StorageError:
            continue


def revision(history):
    return sha256(json.dumps([_owner(), preferences(history), history["receipts"]],
                             sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def overview(history):
    rows = []
    cloud_bytes, cloud_originals, shared = cloud.usage(history["receipts"])
    for rec in history["receipts"]:
        where = location(rec)
        if not where and not rec.get("remove_copies"):
            continue
        view = pantry.receipt_summary(rec)
        rows.append(dict(id=rec["receipt_id"], store=view.get("store_name") or "Receipt",
                         created=rec.get("created_at", ""), date=view.get("purchase_date"),
                         status=rec.get("status"), photos=view["photo_count"], location=where,
                         bytes=size(rec) if where else 0, cleanup=bool(rec.get("remove_copies")),
                         shared=rec["receipt_id"] in shared, duplicate_review=bool(rec.get("duplicate_review"))))
    return dict(settings=preferences(history), cloud_ready=bool(r2.config()), cloud_bytes=cloud_bytes,
                cloud_originals=cloud_originals, revision=revision(history),
                records=sorted(rows, key=lambda r: r["created"], reverse=True))


def change(history, body):
    if body.get("revision") != revision(history):
        raise StorageError("Receipt storage changed. Refresh and review your selection.")
    action = body.get("action")
    if action == "settings":
        mode, days = body.get("mode"), body.get("days")
        if mode not in ("local", "cloud", "history") or type(days) is not int or days not in DAYS:
            raise StorageError("Choose a valid storage option and retention period.")
        if mode == "cloud" and not r2.config():
            raise StorageError(r2.ERROR)
        if days and days != preferences(history)["days"] and body.get("confirm") != "retention":
            raise StorageError("Confirm the retention period for existing and new originals.")
        history["receipt_storage"] = {"mode": mode, "days": days}
        pantry.save_receipt_history(history)
        cleanup_due(history)
        return
    if action == "retry":
        cleanup_due(history)
        return
    record = next((r for r in history["receipts"] if r["receipt_id"] == body.get("id")), None)
    if not record or body.get("confirm") != action:
        raise StorageError("Confirm the selected receipt operation.")
    if action == "delete":
        discard(history, record)
    elif action == "move":
        move(history, record, body.get("target"))
    else:
        raise StorageError("Unknown receipt action.")


def purge_account(app, uid):
    """Called after verifying the deletion token and before deleting the account identity."""
    from .budget_push import account_context

    with account_context(app, uid) as user:
        if not user or _owner() != uid:
            raise StorageError("Could not verify ownership of private receipt storage.")
        with locked_history() as history:
            by_identity = {}
            for record in history["receipts"]:
                for copies in (_copies(record), record.get("remove_copies") or {}):
                    if copies.get("cloud_id"):
                        keys = cloud.removal_keys(record["receipt_id"], copies)
                        by_identity.setdefault(copies["cloud_id"], set()).update(keys)
            for identity, keys in by_identity.items():
                vault = r2.Vault(uid, identity)
                for key in keys:
                    vault.delete(*key)


def run_due(app):
    from .budget_push import account_context
    from . import user_account_service as accounts
    for user in accounts.load_users().get("users", []):
        try:
            # Avoid creating directories for accounts that never used Pantry.
            uid = storage_service.safe_user_id(user["user_id"])
            if not uid or not (storage_service.USER_DATA_DIR / uid).is_dir():
                continue
            with account_context(app, user["user_id"]) as viewer:
                if viewer:
                    with locked_history() as history:
                        cleanup_due(history)
        except Exception:
            app.logger.warning("Receipt cleanup deferred for one workspace.")


def start_monitor(app):
    def loop():
        while True:
            try:
                run_due(app)
            except Exception:
                app.logger.warning("Receipt cleanup deferred.")
            time.sleep(3600)
    Thread(target=loop, name="receipt-retention", daemon=True).start()
