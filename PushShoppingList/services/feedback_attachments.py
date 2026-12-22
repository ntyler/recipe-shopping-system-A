"""Validation and private file storage shared by feedback submissions and replies."""
import hashlib
import logging
import re
import uuid
from contextlib import ExitStack
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from PIL import Image

MAX_FILES = 10
MAX_BYTES = 10 * 1024 * 1024
MAX_TOTAL = 50 * 1024 * 1024
IMAGE_FORMATS = {
    "png": "PNG", "jpg": "JPEG", "jpeg": "JPEG", "webp": "WEBP", "gif": "GIF",
    "heic": "HEIF", "heif": "HEIF",
}
MIME_TYPES = {
    "png": ("image/png", "image/x-png"),
    "jpg": ("image/jpeg", "image/jpg", "image/pjpeg"),
    "webp": ("image/webp",),
    "gif": ("image/gif",),
    "heic": ("image/heic", "image/heif", "image/heic-sequence", "image/heif-sequence"),
    "pdf": ("application/pdf",),
    "txt": ("text/plain",),
    "md": ("text/markdown", "text/plain", "text/x-markdown"),
    "csv": ("text/csv", "application/vnd.ms-excel", "text/plain", "application/csv"),
    "doc": ("application/msword",),
    "xls": ("application/vnd.ms-excel",),
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document",),
    "xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",),
}
MIME_TYPES["jpeg"] = MIME_TYPES["jpg"]
MIME_TYPES["heif"] = MIME_TYPES["heic"]
PACKAGE = Path(__file__).resolve().parent.parent
LEGACY_ROOT = PACKAGE / "static" / "uploads" / "feedback"
DEFAULT_ROOT = PACKAGE / "private" / "feedback"
log = logging.getLogger(__name__)


def private_root(configured):
    root = Path(configured).resolve()
    static = (PACKAGE / "static").resolve()
    if root == static or static in root.parents:
        root = DEFAULT_ROOT.resolve()
        if root == static or static in root.parents:
            raise ValueError("Feedback uploads require private storage.")
    return root


def attachment_path(root, ticket, stored_path):
    """Resolve both historical static-relative paths and new ticket-relative paths."""
    path = str(stored_path).replace("\\", "/")
    legacy = path.startswith(("uploads/feedback/", "/static/uploads/feedback/"))
    if legacy:
        path = path.split("uploads/feedback/", 1)[1]
    if not path.startswith(ticket + "/") or path.count("/") != 1 or ":" in path:
        return None
    roots = (root, LEGACY_ROOT) if legacy else (private_root(root),)
    for base in roots:
        candidate = (base / path).resolve()
        if candidate.parent == base.resolve() / ticket and candidate.is_file():
            return candidate
    return None


def open_image(stream, ext):
    if ext in ("heic", "heif"):
        import pillow_heif
        pillow_heif.register_heif_opener()
    image = Image.open(stream, formats=[IMAGE_FORMATS[ext]])
    if image.width * image.height > 50_000_000:
        image.close()
        raise ValueError("Image is too large to preview.")
    return image


def preview(path, thumbnail=False):
    """Serve a re-encoded preview, including for older, unverified uploads."""
    with open_image(path, path.suffix[1:].lower()) as image:
        from PIL import ImageOps
        image.thumbnail((240, 240) if thumbnail else (2400, 2400))
        result = BytesIO()
        ImageOps.exif_transpose(image).convert("RGBA").save(result, "PNG")
        result.seek(0)
        return result


def valid_content(data, ext):
    if ext in IMAGE_FORMATS:
        with open_image(BytesIO(data), ext) as image:
            image.verify()
        with open_image(BytesIO(data), ext) as image:
            image.load()
        return True
    if ext == "pdf":
        from PyPDF2 import PdfReader
        if not data.startswith(b"%PDF-") or not data.rstrip().endswith(b"%%EOF"):
            return False
        if re.search(rb"/(?:JavaScript|JS|Launch|EmbeddedFile)\b", data):
            return False
        reader = PdfReader(BytesIO(data), strict=True)
        return not reader.is_encrypted and "/Pages" in reader.trailer["/Root"]
    if ext in ("docx", "xlsx"):
        from defusedxml import ElementTree
        expected, schema, tag = (
            ("word/document.xml", "wordprocessingml", "document") if ext == "docx"
            else ("xl/workbook.xml", "spreadsheetml", "workbook")
        )
        content_type = MIME_TYPES[ext][0] + ".main+xml"
        with ZipFile(BytesIO(data)) as archive:
            entries = archive.infolist()
            if (len(entries) > 4096 or sum(info.file_size for info in entries) > 64 * 1024 * 1024
                    or any(info.filename.lower().endswith(("vbaproject.bin", ".exe", ".js", ".vbs", ".bat"))
                           or "/activex/" in info.filename.lower() for info in entries)):
                return False
            types = ElementTree.fromstring(archive.read("[Content_Types].xml"))
            if not any(item.get("PartName") == "/" + expected and
                       item.get("ContentType") == content_type for item in types):
                return False
            with archive.open(expected) as doc:
                _, root = next(ElementTree.iterparse(doc, events=("start",)))
                return root.tag in {
                    "{http://schemas.openxmlformats.org/" + schema + "/2006/main}" + tag,
                    "{http://purl.oclc.org/ooxml/" + schema + "/main}" + tag,
                }
    if ext in ("doc", "xls"):
        import olefile
        with olefile.OleFileIO(BytesIO(data)) as document:
            streams = ("WordDocument",) if ext == "doc" else ("Workbook", "Book")
            if any(part.upper() in {"VBA", "MACROS", "_VBA_PROJECT_CUR", "OBJECTPOOL"}
                   for parts in document.listdir() for part in parts):
                return False
            # Word file information block or an Excel BIFF beginning-of-file record.
            headers = (b"\xec\xa5",) if ext == "doc" else (b"\x09\x08", b"\x09\x04", b"\x09\x02")
            return any(document.exists(name) and document.openstream(name).read(2) in headers
                       for name in streams)
    # TXT, Markdown and CSV are plain text. Never serve them inline as markup.
    text = data.decode("utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
    return not re.search(r"[\x00-\x08\x0e-\x1f]|<\s*(?:script|html|svg|iframe)\b", text, re.I) and not re.match(
        r"\s*(?:#!|@echo\s+off|<\?php|%PDF-|MZ|powershell(?:\.exe)?\s)", text, re.I
    )


def validate(files, *, file_errors=None):
    """Check all multipart fields as one batch, including the old screenshot input."""
    uploads = [(field, upload) for field, upload in files.items(multi=True)
               if upload.filename] if files else []
    if len(uploads) > MAX_FILES:
        return [], ["Attach up to 10 files at a time."]
    total = 0
    seen = {}
    accepted = []
    errors = []
    for index, (field, upload) in enumerate(uploads):
        name = re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", "", upload.filename.replace("\\", "/").split("/")[-1]).strip()
        # Keep messages for non-JS clients. Index by selection order for the
        # picker because different attachments can share the same filename.
        def reject(reason):
            errors.append(f"{name[:255] or 'File'} — {reason}")
            if file_errors is not None:
                file_errors[index] = reason

        ext = Path(name).suffix[1:].lower()
        if field not in ("screenshot", "attachment", "admin_attachment") or ext not in MIME_TYPES or len(name) > 255:
            reject("Unsupported filename or format.")
            continue
        if field == "screenshot" and ext not in IMAGE_FORMATS:
            reject("Choose an image for the screenshot.")
            continue
        if upload.mimetype not in ("", "application/octet-stream", *MIME_TYPES[ext]):
            reject("File type does not match its extension.")
            continue
        data = upload.stream.read(MAX_BYTES + 1)
        if not data or len(data) > MAX_BYTES:
            reject("This file exceeds 10 MB." if data else "No data received. Choose the file again.")
            continue
        total += len(data)
        if total > MAX_TOTAL:
            reject("Attachments exceed 50 MB combined.")
            break
        digest = hashlib.sha256(data).digest()
        if digest in seen:
            reject(f"This is a duplicate of {seen[digest]}.")
            continue
        try:
            valid = valid_content(data, ext)
        except Exception:
            # Image, PDF and Office parsers each raise different errors for malformed data.
            valid = False
        if not valid:
            reject(f"Invalid or unsupported {ext.upper()} content. Choose another file.")
            continue
        seen[digest] = name
        # Werkzeug already spools large files. Reuse that stream instead of
        # retaining a second copy of the entire batch in memory.
        upload.stream.seek(0)
        accepted.append((name, ext, len(data), upload))
    return accepted, errors


def save_batch(root, ticket, files, actor, timestamp, destination, commit):
    """Only publish a complete batch. Roll back new files if any write or commit fails."""
    try:
        file_errors = {}
        accepted, errors = validate(files, file_errors=file_errors)
        if errors:
            return {"ok": False, "errors": errors, "file_errors": file_errors}
        base = private_root(root)
        folder = base / ticket
        with ExitStack() as rollback:
            if accepted:
                folder.mkdir(mode=0o700, parents=True, exist_ok=True)
                if folder.resolve().parent != base:
                    raise ValueError("Invalid upload folder")
            for name, ext, size, upload in accepted:
                attachment_id = uuid.uuid4().hex
                filename = f"{attachment_id}.{ext}"
                path = folder / filename
                with path.open("xb") as output:
                    rollback.callback(path.unlink, missing_ok=True)
                    upload.save(output)
                destination.append({
                    "attachment_id": attachment_id, "original_name": name,
                    "path": f"{ticket}/{filename}", "size": size,
                    "uploaded_at": timestamp, "uploaded_by": actor,
                    "attachment_type": "support" if actor == "admin" else (
                        "screenshot" if ext in IMAGE_FORMATS else "file"
                    ),
                })
            commit()
            rollback.pop_all()
    except Exception:
        log.exception("Could not save feedback %s", ticket)
        return {"ok": False, "errors": ["Could not save feedback. Please try again."]}
    return {"ok": True}
