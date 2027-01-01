"""Private first-page previews. Previewing a design never exports or publishes a PDF."""
import base64
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import json
import logging
import math
from pathlib import Path
from threading import BoundedSemaphore

from . import cloudflare_r2_storage as r2, menu_pdf_service as pdf
from .durable_document_runtime_service import atomic_write_json
from .file_lock_service import process_lock
from .pdf_rendering import PDFIUM_LOCK
from .storage_service import scoped_extractor_data_path


CACHE = scoped_extractor_data_path("menu-previews")
MAX_PDF_BYTES = 64 * 1024 * 1024
MAX_EDGE = 1500
_browsers = BoundedSemaphore(2)
_log = logging.getLogger(__name__)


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
        identity = ("studio", menu.get("revision") or menu.get("updated_at"), stamp)
    else:
        identity = [(row.get("id"), row.get("updated_at"), row.get("generated_at"), row.get("file_size_bytes"))
                    for row in logs if row.get("local_pdf_path") or row.get("cloudflare_pdf_path")]
        if not identity:
            return ""
    return sha256(json.dumps(identity).encode()).hexdigest()[:24]


def _studio_page(detail):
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
            pages, width, height = driver.execute_script("""
                const pages = document.querySelectorAll('.mp-page');
                return [pages.length, pages[0].offsetWidth, pages[0].offsetHeight];
            """)
            shot = driver.execute_cdp_cmd("Page.captureScreenshot", {
                "format": "webp", "quality": 91, "captureBeyondViewport": True,
                "clip": dict(x=0, y=0, width=width, height=height, scale=MAX_EDGE / max(width, height)),
            })
            return shot["data"], pages
        finally:
            driver.quit()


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


def _pdf_page(content):
    import pypdfium2 as pdfium

    with PDFIUM_LOCK, closing(pdfium.PdfDocument(content)) as document:
        with closing(document[0]) as page:
            size = page.get_size()
            if not all(math.isfinite(n) and n > 0 for n in size):
                raise ValueError("Invalid page dimensions.")
            with closing(page.render(scale=min(4, MAX_EDGE / max(size)))) as bitmap:
                image = bitmap.to_pil().copy()
            pages = len(document)
    output = BytesIO()
    image.save(output, "WEBP", quality=91)
    return base64.b64encode(output.getvalue()).decode("ascii"), pages


def _render(detail):
    if detail["menu"].get("studio"):
        try:
            return (*_studio_page(detail), "studio")
        except Exception as exc:
            _log.warning("Studio preview unavailable (%s)", type(exc).__name__)
    # get_menu orders the history newest first. Skip missing, corrupt or failed exports.
    for log in detail["pdf_logs"]:
        if log.get("status") == "failed" and not log.get("page_count"):
            continue
        try:
            content = _pdf_bytes(log)
            if content:
                return (*_pdf_page(content), "pdf")
        except Exception as exc:
            _log.warning("PDF preview unavailable (%s)", type(exc).__name__)
    return None


def _cache_path(menu_id):
    return Path(CACHE) / (sha256(menu_id.encode()).hexdigest() + ".json")


def discard_preview(menu_id):
    path = _cache_path(menu_id)
    try:
        with process_lock(path.with_suffix(".lock"), timeout_seconds=60):
            path.unlink(missing_ok=True)
    except OSError:
        _log.warning("Could not remove an obsolete menu preview.")


def first_page(detail):
    menu = detail["menu"]
    version = preview_version(menu, detail["pdf_logs"])
    if not version:
        return None
    # One replaceable entry per menu, isolated by the active workspace. Serialize cold reads.
    path = _cache_path(menu["id"])
    with process_lock(path.with_suffix(".lock"), timeout_seconds=60):
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
            if cached.get("version") == version and cached.get("image") and cached.get("pages"):
                return cached
        except (OSError, ValueError, AttributeError):
            pass
        rendered = _render(detail)
        if not rendered:
            return None
        data, pages, source = rendered
        result = dict(version=version, source=source, pages=pages, image="data:image/webp;base64," + data)
        # A transient Studio failure must not pin an older export over a newly saved design.
        if source == "studio" or not menu.get("studio"):
            try:
                atomic_write_json(path, result)
            except OSError:
                _log.warning("Could not cache the menu preview.")
        return result
