"""Private menu covers and paginated proofs. Viewing a menu never records an export."""
import base64
from collections import OrderedDict
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import json
import logging
import math
from pathlib import Path
from threading import BoundedSemaphore, Lock, Thread
from time import monotonic

from . import cloudflare_r2_storage as r2, menu_pdf_service as pdf
from .durable_document_runtime_service import atomic_write_json
from .file_lock_service import WorkspaceLockTimeout, process_lock
from .pdf_rendering import PDFIUM_LOCK
from .storage_service import scoped_extractor_data_path


CACHE = scoped_extractor_data_path("menu-previews")
MAX_PDF_BYTES = 64 * 1024 * 1024
MAX_EDGE = 1500
_browsers = BoundedSemaphore(2)
_log = logging.getLogger(__name__)
_documents = OrderedDict()
_documents_lock = Lock()
STRIP_SIZE = 8


def renderer_stamp():
    """A renderer change should also refresh previews of older saved designs."""
    try:
        static = Path(__file__).resolve().parents[1] / "static"
        return [(static / asset).stat().st_mtime_ns for asset in (
            "js/menu-paper.js", "css/menu-paper.css", "images/studio/sprig.webp")]
    except OSError:
        # Missing artwork should still allow the library to show a previous PDF.
        return []


def preview_version(menu, logs, *, stamp=None):
    """Studio saves issue a new revision even when two saves share a timestamp."""
    if menu.get("studio"):
        if stamp is None:
            stamp = renderer_stamp()
        identity = ("studio-print", menu.get("revision") or menu.get("updated_at"), stamp)
    else:
        identity = [(row.get("id"), row.get("updated_at"), row.get("generated_at"), row.get("file_size_bytes"))
                    for row in logs if row.get("local_pdf_path") or row.get("cloudflare_pdf_path")]
        if not identity:
            return ""
    return sha256(json.dumps(identity).encode()).hexdigest()[:24]


def _studio_proof(detail):
    # Only an export with this exact Studio revision can stand in for a fresh print.
    if detail["menu"].get("revision"):
        filename = pdf.menu_pdf_filename(detail)
        for log in detail["pdf_logs"]:
            local = log.get("local_pdf_path")
            matches = log.get("menu_revision") == detail["menu"]["revision"]
            if local and (matches or Path(local).name == filename) and log.get("status") != "failed":
                try:
                    content = _pdf_bytes({"local_pdf_path": local})
                    if content and content.startswith(b"%PDF-") and b"%%EOF" in content[-1024:]:
                        return content, None
                except OSError:
                    pass

    from .recipe_extract_service import create_headless_chrome_driver

    html, options = pdf.studio_print_document(detail)
    # Use the same layout, fonts, artwork and pagination as Studio, without writing a print file.
    with _browsers:
        driver = create_headless_chrome_driver(prefer_undetected=False, page_load_strategy="normal")
        try:
            driver.set_page_load_timeout(20)
            driver.set_script_timeout(20)
            driver.get("data:text/html;base64," + base64.b64encode(html.encode()).decode())
            options["prepare_document"](driver)
            # Measure the actual paginated sheets, including compact and scaled layouts.
            # These coordinates are private viewer data and never enter the printed PDF.
            layout = driver.execute_script("""
                const positions = [];
                document.querySelectorAll(".mp-page").forEach((page, i) => {
                    const p = page.getBoundingClientRect();
                    function box(el) {
                        if (!el) return null;
                        const b = el.getBoundingClientRect();
                        return [(b.left-p.left)/p.width, (b.top-p.top)/p.height,
                            b.width/p.width, b.height/p.height].map(v => +v.toFixed(5));
                    }
                    for (const dish of page.querySelectorAll(".mp-dish")) {
                        const intro = dish.parentElement.previousElementSibling;
                        positions[+dish.dataset.index] = {page:i+1, row:box(dish),
                            section:box(intro?.matches(".mp-intro") ? intro : null),
                            name:box(dish.querySelector(".mp-dish-name")),
                            price:box(dish.querySelector(".mp-price")),
                            description:box(dish.querySelector(".mp-desc"))};
                    }
                });
                return positions;
            """)
            result = driver.execute_cdp_cmd("Page.printToPDF", options["print_options"])
            return base64.b64decode(result["data"]), layout
        finally:
            driver.quit()


def _studio_page(detail):
    version = preview_version(detail["menu"], detail["pdf_logs"])
    content = _proof(detail, version, "")
    images, pages = _pdf_images(content)
    return images[0], pages


def _pdf_bytes(log):
    if log.get("local_pdf_path"):
        path = Path(log["local_pdf_path"]).resolve()
        if path.is_relative_to(Path(pdf.MENU_PDF_DIR).resolve()) and path.is_file() and path.stat().st_size <= MAX_PDF_BYTES:
            return path.read_bytes()
    key = log.get("cloudflare_pdf_path") or ""
    if key.startswith(r2.MENU_PDF_OBJECT_PREFIX):
        result = r2.read_pdf_object_bytes(key, max_bytes=MAX_PDF_BYTES + 1)
        if result.get("ok") and len(result["bytes"]) <= MAX_PDF_BYTES:
            return result["bytes"]
    return None


def _pdf_images(content, start=1, *, strip=False, edge=MAX_EDGE):
    import pypdfium2 as pdfium

    with PDFIUM_LOCK, closing(pdfium.PdfDocument(content)) as document:
        pages = len(document)
        if not 1 <= start <= pages:
            raise IndexError("Page outside this menu.")
        images = []
        for idx in range(start - 1, min(pages, start - 1 + (STRIP_SIZE if strip else 1))):
            with closing(document[idx]) as page:
                size = page.get_size()
                if not all(math.isfinite(n) and n > 0 for n in size):
                    raise ValueError("Invalid page dimensions.")
                with closing(page.render(scale=min(5, edge / max(size)))) as bitmap:
                    images.append(bitmap.to_pil().copy())
    result = []
    for image in images:
        output = BytesIO()
        image.save(output, "WEBP", quality=78 if strip else 91)
        result.append("data:image/webp;base64," + base64.b64encode(output.getvalue()).decode("ascii"))
    return result, pages


def _export_id(log):
    return sha256(json.dumps(log, sort_keys=True).encode()).hexdigest()[:24]


def _render(detail):
    if detail["menu"].get("studio"):
        try:
            return (*_studio_page(detail), "studio", "")
        except Exception as exc:
            _log.warning("Studio preview unavailable (%s)", type(exc).__name__)
    # get_menu orders the history newest first. Skip missing, corrupt or failed exports.
    for log in detail["pdf_logs"]:
        if log.get("status") == "failed" and not log.get("page_count"):
            continue
        try:
            content = _proof(detail, preview_version(detail["menu"], detail["pdf_logs"]), _export_id(log))
            if content:
                images, pages = _pdf_images(content)
                return images[0], pages, "pdf", _export_id(log)
        except Exception as exc:
            _log.warning("PDF preview unavailable (%s)", type(exc).__name__)
    return None


def _cache_path(menu_id):
    return Path(CACHE) / (sha256(menu_id.encode()).hexdigest() + ".json")


def discard_preview(menu_id):
    # Resolve the workspace while the request is active. A renderer can still be
    # producing pages after the user closes the preview and deletes the menu.
    path = _cache_path(menu_id)

    def remove(timeout):
        try:
            with process_lock(path.with_suffix(".lock"), timeout_seconds=timeout):
                path.unlink(missing_ok=True)
                with _documents_lock:
                    _documents.pop(path, None)
        except WorkspaceLockTimeout:
            if not timeout:
                raise
            _log.warning("Timed out removing an obsolete menu preview.")
        except OSError:
            _log.warning("Could not remove an obsolete menu preview.")

    try:
        remove(0)
    except WorkspaceLockTimeout:
        Thread(target=remove, args=(60,), name="menu-preview-cleanup", daemon=True).start()


def first_page(detail):
    menu = detail["menu"]
    version = preview_version(menu, detail["pdf_logs"])
    if not version:
        return None
    # One replaceable entry per menu, isolated by the active workspace. Serialize cold reads.
    path = _cache_path(detail.get("preview_cache_id") or menu["id"])
    with process_lock(path.with_suffix(".lock"), timeout_seconds=60):
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
            if (cached.get("version") == version and cached.get("image") and cached.get("pages")
                    and (cached.get("source") == "studio" or cached.get("document"))):
                return cached
        except (OSError, ValueError, AttributeError):
            pass
        rendered = _render(detail)
        if not rendered:
            return None
        image, pages, source, document = rendered
        result = dict(version=version, source=source, pages=pages, image=image, document=document)
        # A transient Studio failure must not pin an older export over a newly saved design.
        if source == "studio" or not menu.get("studio"):
            try:
                atomic_write_json(path, result)
            except OSError:
                _log.warning("Could not cache the menu preview.")
        return result


def _proof(detail, version, document):
    """Called under this menu's file lock. Share one print across the thumbnail and viewer."""
    path = _cache_path(detail.get("preview_cache_id") or detail["menu"]["id"])
    log = None
    if document:
        log = next((row for row in detail["pdf_logs"] if _export_id(row) == document), None)
        if not log:
            raise LookupError("The selected export changed.")
    elif not detail["menu"].get("studio"):
        raise LookupError("Missing menu design.")

    key = (version, document)
    with _documents_lock:
        previous = _documents.pop(path, None)
        if previous and previous[0] == key and previous[1] > monotonic():
            _documents[path] = previous
            return previous[2]
    content, layout = (_pdf_bytes(log), None) if log else _studio_proof(detail)
    if not content:
        raise LookupError("Menu unavailable.")
    with _documents_lock:
        _documents[path] = (key, monotonic() + 600, content, layout)
        while len(_documents) > 8 or sum(len(v[2]) for v in _documents.values()) > MAX_PDF_BYTES:
            _documents.popitem(last=False)
    return content


def preview_document(detail, version, document):
    if not version or version != preview_version(detail["menu"], detail["pdf_logs"]):
        raise LookupError("Menu changed.")
    path = _cache_path(detail.get("preview_cache_id") or detail["menu"]["id"])
    with process_lock(path.with_suffix(".lock"), timeout_seconds=60):
        content = _proof(detail, version, document)
        with _documents_lock:
            record = _documents.get(path)
            layout = record[3] if record and record[2] is content else None
    return content, layout


def preview_pages(detail, version, document, page, *, strip=False):
    content, _ = preview_document(detail, version, document)
    images, pages = _pdf_images(content, page, strip=strip, edge=160 if strip else 2000)
    return dict(page=page, pages=pages, images=images)
