"""Private menu exports. The workspace's PDFs outlive menus and their editable logs."""
from contextlib import ExitStack
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
from uuid import uuid4

from flask import url_for

from . import cloudflare_r2_storage as r2, cookbook_service as books, menu_pdf_service as pdf
from . import storage_service as storage
from .file_lock_service import workspace_write_lock
from .menu_store_service import MENU_STORE_LOCK, load_menu_store, menu_store_file, save_menu_store
from .menu_thumbnail_service import discard_preview


def _cloud_key(row):
    key = row.get("cloudflare_pdf_path")
    if key:
        try:
            return r2.validate_object_key(key, allowed_prefixes=(r2.MENU_PDF_OBJECT_PREFIX,))
        except r2.CloudflareR2StorageError:
            pass
    return ""


def _metadata(store, logs):
    """One entry per physical file. Older versions of the exporter reused filenames."""
    menus = {menu["id"]: menu for menu in store["menus"] if menu.get("id")}
    restaurants = {row["id"]: row for row in store["restaurants"] if row.get("id")}
    entries = {row["filename"]: row for row in store["pdf_exports"] if row.get("filename")}
    for log in logs:
        key = _cloud_key(log)
        name = Path(log.get("local_pdf_path") or key).name
        if not name.lower().endswith(".pdf") or name.startswith("."):
            continue
        if log.get("status") == "failed" and not (key or log.get("page_count")):
            continue
        previous = entries.get(name, {})
        stamp = log.get("generated_at") or log.get("created_at") or ""
        # A later local reprint of a legacy file may have no upload of its own.
        # Retain the earlier upload reference so it is checked before deletion.
        if previous.get("generated_at", "") > stamp:
            if key and not _cloud_key(previous):
                entries[name] = dict(previous, cloudflare_pdf_path=key)
            continue
        menu_id = log.get("menu_id")
        menu = menus.get(menu_id, {})
        restaurant = restaurants.get(menu.get("restaurant_id") or log.get("restaurant_id"), {})
        entries[name] = dict(
            filename=name, menu_id=menu_id, title=log.get("pdf_title") or menu.get("menu_title"),
            version=log.get("version_name") or menu.get("version_name") or "",
            restaurant=restaurant.get("restaurant_name") or "", book=menu.get("cookbook_name") or "",
            generated_at=stamp, size=log.get("file_size_bytes"), cloudflare_pdf_path=key or _cloud_key(previous),
        )
    return entries


def retain_exports(store, logs):
    # Save only display metadata and the optional remote reference in the same
    # transaction as removal. No copies of the original menu or PDF are needed.
    if logs:
        store["pdf_exports"] = list(_metadata(store, logs).values())


def _export_id(root, filename):
    return sha256(str(root / filename).encode()).hexdigest()[:32]


def _revision(token, info, stat):
    # A legacy filename can be reused while the confirmation dialog is open.
    local = (stat.st_ino, stat.st_mtime_ns, stat.st_size) if stat else None
    return sha256(json.dumps([token, info, local], sort_keys=True).encode()).hexdigest()[:24]


def _local_files(root, wanted=None):
    # Never use a log's absolute path or a request path to open a file.
    if not root.is_dir() or root.is_symlink():
        return
    for path in root.iterdir():
        if path.name.startswith(".") or path.suffix.lower() != ".pdf":
            continue
        token = _export_id(root, path.name)
        if wanted is not None and wanted != token:
            continue
        try:
            if path.is_symlink() or not path.is_file() or path.resolve().parent != root.resolve():
                continue
            stat = path.stat()
            with path.open("rb") as stream:
                if stream.read(5) != b"%PDF-":
                    continue
            yield token, path, stat
        except OSError:
            continue


def _fallback_title(filename):
    stem = re.sub(r"(?i)(?:_(?:rev|export)_[a-f0-9]{12,32})?_menu$", "", Path(filename).stem)
    return stem.replace("_", " ").strip() or "Menu PDF"


def _timestamp(row, stat):
    try:
        return int(datetime.fromisoformat(row.get("generated_at") or "").timestamp() * 1000)
    except (ValueError, OverflowError, OSError):
        return int(stat.st_mtime * 1000) if stat else 0


def exported_pdfs():
    root = Path(pdf.MENU_PDF_DIR)
    viewer = storage.active_user_id()
    store = load_menu_store()
    metadata = _metadata(store, store["pdf_logs"])
    menus = {menu.get("id") for menu in store["menus"]}
    rows = []

    def append(token, name, info, stat=None):
        mid = info.get("menu_id")
        href = url_for("menu_bp.exported_pdf", export_id=token)
        rows.append(dict(
            id=token, name=info.get("title") or _fallback_title(name),
            versionName=info.get("version", ""), restaurant=info.get("restaurant", ""),
            book=info.get("book", ""), created=_timestamp(info, stat),
            size=stat.st_size if stat else info.get("size"), linked=bool(mid and mid in menus),
            href=href, download=url_for("menu_bp.exported_pdf", export_id=token, download=1),
            preview=url_for("menu_bp.exported_pdf_preview", export_id=token),
            delete=url_for("menu_bp.delete_exported_pdf", export_id=token, viewer_user_id=viewer) if viewer else "",
            revision=_revision(token, info, stat), filename=name, uploaded=bool(_cloud_key(info)),
        ))

    for token, path, stat in _local_files(root):
        append(token, path.name, metadata.pop(path.name, {}), stat)
    for name, info in metadata.items():
        if _cloud_key(info):
            append(_export_id(root, name), name, info)
    return sorted(rows, key=lambda row: row["created"], reverse=True)


def find_export(token):
    """Return a single-file proof for the existing viewer, never a live Studio design."""
    root = Path(pdf.MENU_PDF_DIR)
    for _, path, stat in _local_files(root, token):
        log = dict(id=token, local_pdf_path=str(path), updated_at=stat.st_mtime_ns,
                   file_size_bytes=stat.st_size)
        break
    else:
        store = load_menu_store()
        info = next((row for name, row in _metadata(store, store["pdf_logs"]).items()
                     if _export_id(root, name) == token and _cloud_key(row)), None)
        if not info:
            return None
        log = dict(id=token, cloudflare_pdf_path=_cloud_key(info), updated_at=info["generated_at"])
    return {"menu": {"id": "export:" + token}, "pdf_logs": [log]}


def _shared_cloud_copy(key, remaining):
    """Legacy menu uploads can share an R2 key across accounts."""
    from . import cloudflare_pdf_admin_service as admin, durable_document_runtime_service as durable

    lookup = admin.known_object_key_lookup([key])

    def references(data):
        return key in admin.pdf_object_keys_from_value(data, known_lookup=lookup)

    if references(remaining):
        return True
    current = menu_store_file().resolve()
    roots = [storage.PACKAGE_DIR]
    for base in (storage.USER_DATA_DIR, storage.GUEST_DATA_DIR):
        if base.is_dir():
            roots.extend(p for p in base.iterdir() if p.is_dir())
    for root in roots:
        for path in admin.reference_json_paths_for_root(root):
            if path.resolve() == current:
                continue
            if path.is_symlink():
                raise ValueError("Couldn’t verify all references to the uploaded PDF.")
            raw = path.read_text(encoding="utf-8-sig")
            if references(json.loads(raw)):
                return True
    if durable.durable_backend_mode() not in ("json", "shadow"):
        api, db, status = durable._schema_path_and_status()
        if not status.get("available"):
            raise ValueError("Couldn’t verify all references to the uploaded PDF.")
        with api.existing_application_read_connection(db) as conn:
            for owner, domain, doc, raw in conn.execute(
                "SELECT workspace_id,domain,document_key,document_json FROM durable_documents "
                "WHERE domain IN ('recipes','menus')"
            ):
                if owner == storage.active_user_id() and domain == "menus" and doc == "store":
                    continue
                if references(json.loads(raw)):
                    return True
    return False


def _cloud_version(key, name, path):
    if key != r2.object_key_for_pdf(name, object_prefix=r2.MENU_PDF_OBJECT_PREFIX):
        raise ValueError("The upload doesn’t match this PDF. Refresh the library and try again.")
    head = r2.head_pdf_object(key)
    if not head.get("ok") or (head.get("exists") and not head.get("etag")):
        raise ValueError("Couldn’t verify the uploaded PDF. Try again later.")
    if not head.get("exists"):
        return None
    if path and head.get("sha256") and r2.pdf_file_sha256(path) != head["sha256"]:
        raise ValueError("The uploaded copy differs from this PDF. Refresh the library and try again.")
    return head["etag"]


def delete_export(token, revision):
    """Delete exactly one physical export and all aliases, preserving its menu."""
    with workspace_write_lock("restaurant-sources"), MENU_STORE_LOCK, books.COOKBOOKS_LOCK:
        root = Path(pdf.MENU_PDF_DIR)
        store = load_menu_store()
        metadata = _metadata(store, store["pdf_logs"])
        local = next(_local_files(root, token), None)
        if local:
            _, path, stat = local
            name = path.name
        else:
            name = next((n for n, row in metadata.items() if _export_id(root, n) == token and _cloud_key(row)), None)
            if not name:
                raise LookupError("This PDF is no longer available. Refresh the library.")
            path = stat = None
            if Path(name).name != name or (root / name).exists() or (root / name).is_symlink():
                raise ValueError("Couldn’t verify the local PDF. Refresh the library and try again.")
        info = metadata.get(name, {})
        if _revision(token, info, stat) != revision:
            raise ValueError("This PDF changed. Refresh the library before deleting it.")

        logs = [log for log in store["pdf_logs"] if Path(log.get("local_pdf_path") or _cloud_key(log)).name == name]
        archived = [row for row in store["pdf_exports"] if row.get("filename") == name]
        remaining = dict(store, pdf_logs=[row for row in store["pdf_logs"] if row not in logs],
                         pdf_exports=[row for row in store["pdf_exports"] if row not in archived])
        keys = {_cloud_key(row) for row in logs + archived if row.get("cloudflare_pdf_path")}
        if "" in keys or (keys and keys != {_cloud_key(info)}):
            raise ValueError("The upload records don’t match this PDF. Refresh the library and try again.")
        key = _cloud_key(info)
        shared = bool(key and _shared_cloud_copy(key, remaining))
        etag = _cloud_version(key, name, path) if key and not shared else None

        # Keep a cookbook pointing at the source menu when its chosen PDF disappears.
        selections = {"pdf:" + log["id"]: log.get("menu_id") for log in logs if log.get("id")}
        menu_ids = {row["id"] for row in store["menus"] if row.get("id")}
        with ExitStack() as rollback:
            if path:
                staged = path.with_name("." + uuid4().hex + ".deleting")
                path.rename(staged)
                rollback.callback(staged.rename, path)
                if staged.is_symlink() or _revision(token, info, staged.stat()) != revision:
                    raise ValueError("This PDF changed. Refresh the library before deleting it.")
            if selections:
                catalog = books.load_cookbooks()
                updated = []
                for book in catalog["cookbooks"]:
                    if book.get("menu_link") in selections:
                        book = dict(book)
                        mid = selections[book.pop("menu_link")]
                        if mid in menu_ids:
                            book["menu_link"] = "menu:" + mid
                    updated.append(book)
                if updated != catalog["cookbooks"]:
                    books.save_cookbooks(dict(catalog, cookbooks=updated))
                    rollback.callback(books.save_cookbooks, catalog)
            if logs or archived:
                save_menu_store(remaining)
                rollback.callback(save_menu_store, store)
            if etag and not r2.delete_pdf_object(key, expected_etag=etag).get("ok"):
                raise ValueError("Couldn’t confirm deletion of the uploaded PDF. Refresh and try again.")
            if path:
                staged.unlink()
            rollback.pop_all()
    discard_preview("export:" + token)
    for mid in set(selections.values()) & menu_ids:
        discard_preview(mid)
    return shared
