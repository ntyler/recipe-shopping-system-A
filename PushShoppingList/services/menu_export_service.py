"""Private menu exports. The workspace's PDFs outlive menus and their editable logs."""
from contextlib import ExitStack
from datetime import datetime
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import unicodedata
from uuid import uuid4

from flask import url_for

from . import cloudflare_r2_storage as r2, cookbook_service as books, menu_pdf_service as pdf
from . import storage_service as storage
from .file_lock_service import workspace_write_lock
from .menu_store_service import MENU_STORE_LOCK, load_menu_store, menu_store_file, save_menu_store, utc_now_iso
from .menu_thumbnail_service import MAX_PDF_BYTES, discard_preview


MAX_MERGE_BYTES = 200 * 1024 * 1024


class ExportConflict(ValueError):
    """A name is taken or a selected file has changed."""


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
        if previous.get("custom_name"):
            entries[name]["custom_name"] = previous["custom_name"]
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
        if wanted is not None and token not in wanted:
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


def _available_exports(root, metadata, wanted=None):
    local = set()
    for token, path, stat in _local_files(root, wanted):
        local.add(path.name)
        yield token, path.name, metadata.get(path.name, {}), stat
    for name, info in metadata.items():
        if name not in local and _cloud_key(info):
            token = _export_id(root, name)
            if wanted is None or token in wanted:
                yield token, name, info, None


def _download_name(name, info):
    return info["custom_name"] + ".pdf" if info.get("custom_name") else name


def _export_row(token, name, info, stat, viewer, menus):
    mid = info.get("menu_id")
    return dict(
        id=token, name=info.get("custom_name") or info.get("title") or _fallback_title(name),
        versionName=info.get("version", ""), restaurant=info.get("restaurant", ""),
        book=info.get("book", ""), created=_timestamp(info, stat),
        size=stat.st_size if stat else info.get("size"), linked=bool(mid and mid in menus),
        href=url_for("menu_bp.exported_pdf", export_id=token),
        download=url_for("menu_bp.exported_pdf", export_id=token, download=1),
        preview=url_for("menu_bp.exported_pdf_preview", export_id=token),
        rename=url_for("menu_bp.rename_exported_pdf", export_id=token, viewer_user_id=viewer) if viewer else "",
        delete=url_for("menu_bp.delete_exported_pdf", export_id=token, viewer_user_id=viewer) if viewer else "",
        revision=_revision(token, info, stat), filename=_download_name(name, info), uploaded=bool(_cloud_key(info)),
    )


def exported_pdfs():
    root = Path(pdf.MENU_PDF_DIR)
    viewer = storage.active_user_id()
    store = load_menu_store()
    menus = {menu.get("id") for menu in store["menus"]}
    metadata = _metadata(store, store["pdf_logs"])
    rows = [_export_row(*entry, viewer, menus) for entry in _available_exports(root, metadata)]
    return sorted(rows, key=lambda row: row["created"], reverse=True)


def _pdf_title(value):
    title = unicodedata.normalize("NFC", value.strip()) if isinstance(value, str) else ""
    title = re.sub(r"(?i)(?:\.pdf)+$", "", title).strip()
    if not title or title.startswith(".") or title.endswith("."):
        raise ValueError("Enter a PDF name that doesn't start or end with a period.")
    if (len(title) > 100 or re.search(r'[\\/:*?"<>|\x00-\x1f\ud800-\udfff]', title)
            or len(title.encode("utf-8")) > 240
            or re.match(r"(?i)^(con|prn|aux|nul|com[1-9]|lpt[1-9])\s*(?:\.|$)", title)):
        raise ValueError("Use a valid filename of up to 100 characters without path separators or reserved characters.")
    return title


def _check_pdf_name(root, metadata, filename, *, current=None):
    if root.is_symlink():
        raise ExportConflict("Couldn’t verify the PDF storage folder.")
    name_key = filename.casefold()

    def conflicts(name):
        return unicodedata.normalize("NFC", name).casefold() == name_key

    if (any(name != current and (conflicts(name) or conflicts(_download_name(name, info)))
            for name, info in metadata.items())
            or (root.is_dir() and any(path.name != current and conflicts(path.name) for path in root.iterdir()))):
        raise ExportConflict("A PDF with that name already exists. Choose a different name.")


def rename_export(token, revision, name):
    """Keep physical filenames, cloud keys and the menu's own history stable."""
    title = _pdf_title(name)
    with workspace_write_lock("restaurant-sources"), MENU_STORE_LOCK:
        root = Path(pdf.MENU_PDF_DIR)
        store = load_menu_store()
        metadata = _metadata(store, store["pdf_logs"])
        entry = next(_available_exports(root, metadata, {token}), None)
        if not entry:
            raise LookupError("This PDF is no longer available. Refresh the library.")
        _, filename, info, stat = entry
        if _revision(token, info, stat) != revision:
            raise ExportConflict("This PDF changed. Refresh the library before renaming it.")
        _check_pdf_name(root, metadata, title + ".pdf", current=filename)
        # Linked PDFs get their description from live logs until the menu is removed.
        exports = store["pdf_exports"]
        for record in exports:
            if record.get("filename") == filename:
                record["custom_name"] = title
                break
        else:
            exports.append(dict(filename=filename, custom_name=title))
        menus = {menu.get("id") for menu in store["menus"]}
        updated = dict(info, filename=filename, custom_name=title)
        row = _export_row(token, filename, updated, stat, storage.active_user_id(), menus)
        save_menu_store(store)
        return row


def _merge_sources(root, store, filename, revisions):
    metadata = _metadata(store, store["pdf_logs"])
    _check_pdf_name(root, metadata, filename)
    found = {}
    for token, name, info, stat in _available_exports(root, metadata, revisions):
        if _revision(token, info, stat) != revisions[token]:
            raise ExportConflict("A selected PDF changed. Refresh the library and select again.")
        found[token] = (name, info, stat)
    if len(found) != len(revisions):
        raise ExportConflict("A selected PDF is no longer available. Refresh the library and select again.")
    return [found[token] for token in revisions]


def _merge_document(root, sources, title):
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter()
    writer.add_metadata({"/Title": title})
    remaining = MAX_MERGE_BYTES
    for name, info, stat in sources:
        if stat:
            if stat.st_size > remaining:
                raise ValueError("Select up to 200 MB of PDFs per merge.")
            path = root / name
            if path.is_symlink() or path.resolve().parent != root.resolve():
                raise ExportConflict("A selected PDF changed. Refresh the library and select again.")
            with path.open("rb") as source:
                opened = os.fstat(source.fileno())
                if not os.path.samestat(stat, opened) or opened.st_size != stat.st_size:
                    raise ExportConflict("A selected PDF changed. Refresh the library and select again.")
                content = source.read(stat.st_size + 1)
        else:
            result = r2.read_pdf_object_bytes(_cloud_key(info), max_bytes=min(MAX_PDF_BYTES, remaining) + 1)
            content = result.get("bytes") if result.get("ok") else None
        if not content or not content.startswith(b"%PDF-"):
            raise ValueError(f"Couldn’t read “{name}”. Check the original PDF and try again.")
        remaining -= len(content)
        if remaining < 0:
            raise ValueError("Select up to 200 MB of PDFs per merge.")
        try:
            reader = PdfReader(BytesIO(content))
            if reader.is_encrypted or not reader.pages:
                raise ValueError("No readable pages")
            for page in reader.pages:
                writer.add_page(page)
        except Exception as exc:
            raise ValueError(f"Couldn’t merge “{name}”. It may be damaged or password-protected.") from exc
    return writer


def save_merged_export(name, sources):
    """Merge only the signed-in workspace's existing PDFs, in the requested order."""
    title = _pdf_title(name)
    filename = title + ".pdf"
    revisions = {}
    if not isinstance(sources, list) or len(sources) < 2:
        raise ValueError("Select at least two PDFs.")
    for source in sources:
        if (not isinstance(source, dict) or not isinstance(source.get("id"), str)
                or not isinstance(source.get("revision"), str) or source["id"] in revisions):
            raise ValueError("Select distinct PDFs from the library.")
        revisions[source["id"]] = source["revision"]
    root = pdf.menu_pdf_storage_dir()
    inputs = _merge_sources(root, load_menu_store(), filename, revisions)
    document = _merge_document(root, inputs, title)
    # Do the costly work outside the write lock. Hidden temporary files are
    # excluded from the library even if the write is interrupted.
    with ExitStack() as cleanup:
        with NamedTemporaryFile(dir=root, prefix=".", suffix=".merging", delete=False) as stream:
            staged = Path(stream.name)
            cleanup.callback(staged.unlink, missing_ok=True)
            document.write(stream)
        with workspace_write_lock("restaurant-sources"), MENU_STORE_LOCK:
            store = load_menu_store()
            _merge_sources(root, store, filename, revisions)
            target = root / filename
            # Publish atomically without replacing a file created by another request.
            try:
                os.link(staged, target)
            except FileExistsError as exc:
                raise ExportConflict("A PDF with that name already exists. Choose a different name.") from exc
            try:
                stat = target.stat()
                info = dict(filename=filename, title=title, size=stat.st_size, generated_at=utc_now_iso())
                row = _export_row(_export_id(root, filename), filename, info, stat, storage.active_user_id(), set())
                save_menu_store(dict(store, pdf_exports=[*store["pdf_exports"], info]))
            except Exception:
                target.unlink(missing_ok=True)
                raise
    return row, len(document.pages)


def find_export(token, *, include_name=False):
    """Return a single-file proof for the existing viewer, never a live Studio design."""
    root = Path(pdf.MENU_PDF_DIR)
    for _, path, stat in _local_files(root, {token}):
        log = dict(id=token, local_pdf_path=str(path), updated_at=stat.st_mtime_ns,
                   file_size_bytes=stat.st_size)
        if include_name:
            info = next((row for row in load_menu_store()["pdf_exports"] if row.get("filename") == path.name), {})
            log["download_name"] = _download_name(path.name, info)
        break
    else:
        store = load_menu_store()
        info = next((row for name, row in _metadata(store, store["pdf_logs"]).items()
                     if _export_id(root, name) == token and _cloud_key(row)), None)
        if not info:
            return None
        log = dict(id=token, cloudflare_pdf_path=_cloud_key(info), updated_at=info["generated_at"])
        if include_name:
            log["download_name"] = _download_name(info["filename"], info)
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
        local = next(_local_files(root, {token}), None)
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
