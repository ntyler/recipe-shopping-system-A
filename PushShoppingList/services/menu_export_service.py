"""Read-only menu exports. The workspace's PDFs outlive menus and their editable logs."""
from datetime import datetime
from hashlib import sha256
from pathlib import Path
import re

from flask import url_for

from . import cloudflare_r2_storage as r2, menu_pdf_service as pdf
from .menu_store_service import load_menu_store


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
        if previous.get("generated_at", "") > stamp:
            continue
        menu_id = log.get("menu_id")
        menu = menus.get(menu_id, {})
        restaurant = restaurants.get(menu.get("restaurant_id") or log.get("restaurant_id"), {})
        entries[name] = dict(
            filename=name, menu_id=menu_id, title=log.get("pdf_title") or menu.get("menu_title"),
            version=log.get("version_name") or menu.get("version_name") or "",
            restaurant=restaurant.get("restaurant_name") or "", book=menu.get("cookbook_name") or "",
            generated_at=stamp, size=log.get("file_size_bytes"), cloudflare_pdf_path=key,
        )
    return entries


def retain_exports(store, logs):
    # Save only display metadata and the optional remote reference in the same
    # transaction as removal. No copies of the original menu or PDF are needed.
    if logs:
        store["pdf_exports"] = list(_metadata(store, logs).values())


def _export_id(root, filename):
    return sha256(str(root / filename).encode()).hexdigest()[:32]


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
