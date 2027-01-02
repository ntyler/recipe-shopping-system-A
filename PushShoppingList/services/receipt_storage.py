"""Lifecycle of private receipt originals. Keep purchase evidence independent of files."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from threading import Thread
import time
import uuid

from werkzeug.utils import secure_filename

from . import pantry_receipts, pantry_service as pantry, purchase_receipts, storage_service
from . import receipt_cloud_files as cloud
from . import private_receipt_r2 as r2
from .file_lock_service import workspace_write_lock
from .private_receipt_r2 import StorageError

DEFAULTS = {"mode": "local", "days": 0, "pending_hours": 24}
DAYS = (0, 30, 90, 365)
PENDING_HOURS = (1, 6, 12, 24, 48, 72, 168)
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
    limit = pantry_receipts.BATCH_LIMIT if record.get("photo_pdf") else pantry_receipts.FILE_LIMIT
    if not file or file.stat().st_size > limit:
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


def _local_names(history):
    return {Path(part["stored_path"]).name.casefold()
            for row in history["receipts"] for part in _parts(row) if part.get("stored_path")}


def _remove(history, rid, copies):
    in_use = _local_names(history) if copies.get("paths") else set()
    for name in copies.get("paths", []):
        if Path(name).name.casefold() in in_use:
            continue
        file = pantry.receipt_file_for_record({"stored_path": name})
        if file:
            file.unlink(missing_ok=True)
    if copies.get("cloud_id"):
        # Recheck live references on every retry, including after a server restart.
        unused = cloud.unreferenced(history, rid, copies)
        if unused:
            vault = r2.Vault(_owner(), copies["cloud_id"])
            for key in unused:
                vault.delete(*key)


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
                  "photos", "cloud_id", "cloud_parts", "original_bytes", "photo_pdf", "pdf_pending"):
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
    _queue_pdf(record)
    pantry.save_receipt_history(history)
    finish_cleanup(history, record)
    _try_pdf(history, record)


def _needs_pdf(record):
    """Identify approved images by their stored type, not by a PDF's retained photo hashes."""
    if (location(record) != "cloud" or record.get("status") not in ("added", "completed", "saved", "committed")
            or record.get("discard_after_review") or record.get("original_removed")):
        return False
    if len(_parts(record)) > 1:
        # An extension may consist of our previous PDF and one or more images.
        return bool((record.get("checkout") or {}).get("photo_digests"))
    return not record.get("photo_pdf") and Path(filename(record, 1)).suffix.lower() in pantry_receipts.IMAGE_FORMATS


def _queue_pdf(record):
    if _needs_pdf(record):
        record["pdf_pending"] = True
    else:
        record.pop("pdf_pending", None)


def _try_pdf(history, record):
    """Publish a verified replacement before scheduling deletion of unshared originals."""
    if not record.get("pdf_pending") or record.get("remove_copies") or location(record) != "cloud":
        return
    try:
        from . import receipt_pdf
        vault = r2.Vault(_owner(), record["cloud_id"])
        facts = record.get("checkout") or {}
        expected = facts.get("photo_digests")
        if not expected:
            # Older single-file receipts predate photo sets. Verify the original
            # against its saved fingerprint when available. Publish any missing
            # evidence only when the PDF has passed verification.
            original = read_original(record)
            expected = [facts.get("file_digest") or cloud.parts(record)[0].get("digest")
                        or sha256(original).hexdigest()]
            files = [original]
        else:
            files = (read_original(record, n) for n in range(1, len(_parts(record)) + 1))
        data, manifest = receipt_pdf.build(files, record.get("photo_pdf"), expected)
        parts, writes = cloud.plan(history, vault, uuid.uuid4().hex, [data])
    except Exception:
        # Image decoders, the PDF renderer and the vault can fail independently.
        # Keep the original source references and the persisted retry request.
        return
    old = _copies(record)
    if writes:
        record["remove_copies"] = cloud.removal(vault.identity, writes)
        pantry.save_receipt_history(history)
        try:
            for address, content in writes.items():
                vault.write(*address, content)  # Includes authenticated read-back and byte comparison.
        except StorageError:
            finish_cleanup(history, record)
            return
    record.update(photo_pdf=manifest, original_filename="Receipt.pdf", cloud_parts=parts,
                  original_bytes=len(data), remove_copies=old)
    if not facts.get("photo_digests"):
        record["checkout"] = dict(facts, file_digest=expected[0], photo_digests=expected)
    record.pop("photos", None)
    record.pop("pdf_pending", None)
    # An earlier download is still a duplicate even after the next extension.
    record.setdefault("receipt_pdf_digests", []).append(manifest["digest"])
    pantry.save_receipt_history(history)
    finish_cleanup(history, record)


def save_approved(history, record):
    """Commit the purchase first. A conversion retry never touches Pantry."""
    _queue_pdf(record)
    pantry.save_receipt_history(history)
    try:
        finish_cleanup(history, record)
        _try_pdf(history, record)
    except StorageError:
        pass  # Persisted cleanup and conversion requests are retried by the monitor.


def _attach_photos(draft, record, combined, prepend):
    """Transfer references, keeping the old originals and only storing the new part."""
    first, second = (record, draft) if prepend else (draft, record)
    photos = []
    for source in (first, second):
        if source.get("photos"):
            offset = len(photos)
            for photo in source["photos"]:
                if "upload_number" in photo:
                    photo = dict(photo, upload_number=offset + photo["upload_number"])
                photos.append(photo)
        else:
            part = {"filename": filename(source, 1)}
            if source.get("stored_path"):
                part["stored_path"] = source["stored_path"]
            photos.append(part)
    if record.get("cloud_id"):
        combined.update(cloud_parts=cloud.parts(first) + cloud.parts(second),
                        original_bytes=size(draft) + size(record))
    else:
        combined["stored_path"] = photos[0]["stored_path"]
    record.update(combined, photos=photos)


def check_transfer(history, parent, part, digests):
    """Verify the storage plan before crediting any new stock."""
    for row in (parent, part):
        finish_cleanup(history, row)
    if (location(parent) and location(part) and not part.get("discard_after_review")
            and (location(parent) != location(part) or parent.get("cloud_id") != part.get("cloud_id"))):
        raise StorageError("Move both originals to the same storage location before continuing.")
    if location(part) and not part.get("discard_after_review"):
        if len(_parts(part)) != len(digests):
            raise StorageError(MISSING)
        for n, digest in enumerate(digests, 1):
            try:
                if sha256(read_original(part, n)).hexdigest() != digest:
                    raise StorageError("The new receipt photo changed. Cancel this review and upload it again.")
            except OSError:
                raise StorageError(MISSING) from None


def transfer_photos(parent, part, prepend):
    """Move only logical references. Keep the purchase ID and all old physical objects."""
    if not location(part):
        return
    if part.get("discard_after_review"):
        parent["remove_copies"] = _copies(part)
        return
    original = dict(part)
    if location(parent):
        _attach_photos(parent, original, {}, prepend)
        original["original_filename"] = f'{len(original["photos"])} receipt photos'
    for field in ("original_filename", "photos", "stored_path", "cloud_id", "cloud_parts", "original_bytes"):
        if field in original:
            parent[field] = original[field]
    parent.pop("original_removed", None)


def append(history, record, *, join=None):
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
        # A process stop between PUT and saving the review must not orphan staged
        # files or encrypted objects. Never include reused objects in rollback.
        pending = dict(receipt_id=record["receipt_id"], status="failed", created_at=record["created_at"],
                       remove_copies={**old, **rollback})
        history["receipts"].append(pending)
        pantry.save_receipt_history(history)
        try:
            _cloud_copy(record, vault, parts, writes)
        except Exception:
            try:
                finish_cleanup(history, pending)
            except StorageError:
                pass  # The persisted cleanup job will retry.
            raise
        history["receipts"].pop()
        record["remove_copies"] = old
    if join:
        draft, combined, prepend = join
        _attach_photos(draft, record, combined, prepend)
        # Publish the new ID and retire the old one in one save. A stale editor
        # cannot commit the original rows, even after the user closes the browser.
        history["receipts"].remove(draft)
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


def finalize(history, record, *, credited=False):
    record.pop("duplicate_review", None)
    record.pop("repeat_review", None)
    discard_after_review = record.pop("discard_after_review", False)
    if record["status"] == "cancelled" or discard_after_review:
        if location(record):
            _preserve_evidence(record)
            _forget(record)
        if record["status"] == "cancelled" and not record.get("added_count") and not credited:
            record.pop("checkout", None)
    save_approved(history, record)


def _deadline(record, lifetime):
    try:
        created = datetime.fromisoformat(record["created_at"].replace("Z", "+00:00"))
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        return created.astimezone(timezone.utc) + lifetime
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return None


def review_deadline(record, hours=DEFAULTS["pending_hours"]):
    if record.get("status") != "pending":
        return None
    return _deadline(record, timedelta(hours=hours))


def review_expired(record, hours=DEFAULTS["pending_hours"], now=None):
    deadline = review_deadline(record, hours)
    return deadline is not None and deadline <= (now or datetime.now(timezone.utc))


def expired(record, days, now, pending_hours=DEFAULTS["pending_hours"]):
    if record.get("status") == "pending":
        return review_expired(record, pending_hours, now)
    deadline = _deadline(record, timedelta(days=days)) if days and location(record) else None
    return deadline is not None and deadline <= now


def _expire_review(history, record, now, credited):
    # Shopping reconciliation can already have credited a line before the
    # receipt editor closed. Keep its evidence without creating another purchase.
    if credited:
        _preserve_evidence(record)
    record.update(status="cancelled", review_expired=True, last_updated=now.isoformat())
    record.setdefault("added_count", 0)
    for field in ("pending_candidates", "photo_rows", "photo_checks", "photo_revision",
                  "photo_skips", "review_photo_count"):
        record.pop(field, None)
    finalize(history, record, credited=credited)


def _cleanup_staging(history, now, hours):
    """Only sweep app-marked uploads interrupted before a history record was saved."""
    root = Path(pantry.PANTRY_RECEIPT_UPLOAD_DIR)
    if not root.is_dir() or root.is_symlink():
        return
    cutoff = (now - timedelta(hours=hours)).timestamp()
    for marker in root.glob(".upload-*"):
        match = re.fullmatch(r"\.upload-([0-9a-f]{32})", marker.name)
        if not match or marker.is_symlink() or not marker.is_file():
            continue
        try:
            if marker.stat().st_mtime > cutoff:
                continue
            rid = match[1]
            if not any(r["receipt_id"] == rid for r in history["receipts"]):
                in_use = _local_names(history)
                for path in root.glob(rid + "_*"):
                    if (path.name.casefold() not in in_use and not path.is_symlink()
                            and path.is_file() and path.suffix.lower() in pantry_receipts.EXTENSIONS):
                        path.unlink(missing_ok=True)
            marker.unlink(missing_ok=True)
        except OSError:
            continue  # A locked file leaves its marker in place for the next sweep.


def cleanup_due(history, now=None):
    from . import receipt_continuation
    receipt_continuation.recover(history)
    now = now or datetime.now(timezone.utc)
    settings = preferences(history)
    credits = None
    for record in history["receipts"]:
        try:
            if review_expired(record, settings["pending_hours"], now):
                if credits is None:
                    credits = pantry.load_pantry_inventory().get("reconciliation", {}).get("receipts", {})
                credited = bool(purchase_receipts.credited_operations(record, credits))
                _expire_review(history, record, now, credited)
                continue
            finish_cleanup(history, record)
            if expired(record, settings["days"], now, settings["pending_hours"]):
                discard(history, record)
            elif record.get("pdf_pending") or (len(_parts(record)) == 1 and _needs_pdf(record)):
                # Migrate completed single images on the normal account-scoped
                # sweep. Expired originals and unfinished reviews never enter it.
                if not record.get("pdf_pending"):
                    _queue_pdf(record)
                    pantry.save_receipt_history(history)
                _try_pdf(history, record)
        except StorageError:
            continue
    _cleanup_staging(history, now, settings["pending_hours"])


def revision(history):
    return sha256(json.dumps([_owner(), preferences(history), history["receipts"]],
                             sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def overview(history):
    rows = []
    settings = preferences(history)
    cloud_bytes, cloud_originals, shared = cloud.usage(history["receipts"])
    for rec in history["receipts"]:
        where = location(rec)
        if not where and not rec.get("remove_copies"):
            continue
        view = pantry.receipt_summary(rec)
        deadline = review_deadline(rec, settings["pending_hours"])
        rows.append(dict(id=rec["receipt_id"], store=view.get("store_name") or "Receipt",
                         created=rec.get("created_at", ""), date=view.get("purchase_date"),
                         status=rec.get("status"), photos=view["photo_count"], location=where,
                         bytes=size(rec) if where else 0, cleanup=bool(rec.get("remove_copies") or rec.get("pdf_pending")),
                         pdf_pending=bool(rec.get("pdf_pending")),
                         pdf_pages=(rec.get("photo_pdf") or {}).get("pages") if not rec.get("photos") else None,
                         shared=rec["receipt_id"] in shared, review_expires_at=deadline.isoformat() if deadline else None))
    return dict(settings=settings, cloud_ready=bool(r2.config()), cloud_bytes=cloud_bytes,
                cloud_originals=cloud_originals, revision=revision(history),
                records=sorted(rows, key=lambda r: r["created"], reverse=True))


def change(history, body):
    from . import receipt_continuation
    receipt_continuation.recover(history)
    if body.get("revision") != revision(history):
        raise StorageError("Receipt storage changed. Refresh and review your selection.")
    action = body.get("action")
    if action == "settings":
        mode, days = body.get("mode"), body.get("days")
        previous = preferences(history)
        hours = body.get("pending_hours", previous["pending_hours"])
        if type(hours) is not int or hours not in PENDING_HOURS:
            raise StorageError("Choose a valid time limit for unfinished imports.")
        if mode not in ("local", "cloud", "history") or type(days) is not int or days not in DAYS:
            raise StorageError("Choose a valid storage option and retention period.")
        if mode == "cloud" and not r2.config():
            raise StorageError(r2.ERROR)
        shorter = hours < previous["pending_hours"] and any(
            r.get("status") == "pending" for r in history["receipts"])
        if (shorter or (days and days != previous["days"])) and body.get("confirm") != "retention":
            raise StorageError("Confirm the retention period for existing and new originals.")
        # A longer timeout must not bring an already expired review back to life.
        if hours > previous["pending_hours"]:
            cleanup_due(history)
        history["receipt_storage"] = {"mode": mode, "days": days, "pending_hours": hours}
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
        if review_expired(record, preferences(history)["pending_hours"]):
            raise StorageError("This review has expired. Refresh receipt storage.")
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
            time.sleep(300)
    Thread(target=loop, name="receipt-retention", daemon=True).start()
