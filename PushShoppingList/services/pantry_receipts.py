"""Validation, local text recognition and display metadata for pantry receipts."""
from contextlib import contextmanager, suppress
from datetime import date
from decimal import Decimal
from io import BytesIO
import os
from pathlib import Path
import re
import shutil
import subprocess
from threading import RLock
import unicodedata

from PIL import Image, ImageOps
from werkzeug.utils import secure_filename

from PushShoppingList.services.store_settings_service import load_store_settings

FILE_LIMIT = 10 * 1024 * 1024
PHOTO_LIMIT = 8
BATCH_LIMIT = 40 * 1024 * 1024
TEXT_LIMIT = 100000
HISTORY_LOCK = RLock()
IMAGE_FORMATS = {
    ".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP", ".gif": "GIF",
    ".bmp": "BMP", ".tiff": "TIFF", ".tif": "TIFF", ".heif": "HEIF", ".heic": "HEIF", ".avif": "AVIF",
}
EXTENSIONS = (*IMAGE_FORMATS, ".pdf", ".txt", ".csv")
CURRENCIES = ("USD", "CAD", "EUR", "GBP", "AUD", "NZD", "MXN", "INR", "JPY", "CHF")
SYMBOLS = {"€": "EUR", "£": "GBP", "₹": "INR"}
TOTAL = re.compile(
    r"^(?:grand\s+total|total(?:\s+(?:due|amount|sale))?|amount\s+due|balance\s+due)"
    r"[\s:=*-]*(?P<before>[A-Z]{3})?\s*(?P<symbol>[$€£₹])?\s*"
    r"(?P<amount>(?:\d{1,3}(?:,\d{3})+|\d{1,9})(?:[.,]\d{2})?)\s*(?P<after>[A-Z]{3})?$",
    re.I,
)
ALIASES = {"walmart": ("wal mart", "walmart supercenter", "wal mart supercenter"),
           "costco": ("costco wholesale",), "aldi": ("aldi foods",), "kroger": ("kroger marketplace",)}


@contextmanager
def stage_upload(directory, rid):
    """Mark only our own in-progress files so a server crash during OCR is recoverable."""
    marker = None
    paths = []

    def stage(name, data):
        nonlocal marker
        if marker is None:
            directory.mkdir(parents=True, exist_ok=True)
            marker = directory / f".upload-{rid}"
            marker.touch(exist_ok=False)
        path = directory / f"{rid}_{Path(name).name}"
        with path.open("xb") as stream:
            paths.append(path)
            stream.write(data)
        return path

    try:
        yield stage
    except Exception:
        for path in paths:
            with suppress(OSError):
                path.unlink(missing_ok=True)
        if marker and not any(path.exists() for path in paths):
            with suppress(OSError):
                marker.unlink(missing_ok=True)
        raise
    else:
        if marker:
            with suppress(OSError):
                marker.unlink(missing_ok=True)


def clean_upload(upload):
    filename = secure_filename(upload.filename)
    suffix = Path(filename).suffix.lower()
    if suffix not in EXTENSIONS:
        raise ValueError("Choose a supported receipt image, PDF, TXT or CSV file.")
    data = upload.stream.read(FILE_LIMIT + 1)
    if not data:
        raise ValueError("This file is empty. Choose another file.")
    if len(data) > FILE_LIMIT:
        raise ValueError("Choose a receipt smaller than 10 MB.")
    if suffix in IMAGE_FORMATS:
        try:
            if suffix in (".heif", ".heic", ".avif"):
                import pillow_heif
                pillow_heif.register_heif_opener()
            with Image.open(BytesIO(data)) as image:
                if image.format != IMAGE_FORMATS[suffix] or image.width * image.height > 40000000:
                    raise ValueError
                image.load()
        except (ImportError, OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
            raise ValueError("The image is damaged, too large, or doesn’t match its file type.") from exc
    elif suffix == ".pdf":
        if not data.startswith(b"%PDF-") or b"%%EOF" not in data[-1024:]:
            raise ValueError("Choose a valid PDF document.")
    elif b"\0" in data or not data.strip():
        raise ValueError("Choose a readable TXT or CSV file.")
    else:
        try:
            data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError("Save the text or CSV as UTF-8 and try again.") from exc
    return filename[-160:], data


def image_text(path, *, positions=False):
    """Use the local Tesseract installation only. Manual entry remains available."""
    binary = shutil.which("tesseract")
    if not binary and os.name == "nt":
        binary = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tesseract-OCR" / "tesseract.exe"
        if not binary.is_file():
            return ""
    if not binary:
        return ""
    try:
        with Image.open(path) as image:
            if image.width * image.height > 40000000:
                return ""
            image.thumbnail((2600, 4000))
            pixels = BytesIO()
            ImageOps.exif_transpose(image).convert("L").save(pixels, "PNG")
        result = subprocess.run(
            [str(binary), "stdin", "stdout", "--psm", "6", *(["tsv"] if positions else [])], input=pixels.getvalue(),
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=25, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return result.stdout.decode("utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return ""


def image_layout(data):
    """Read line positions from the same oriented pixels used for receipt import."""
    lines = {}
    height = 0
    for row in image_text(BytesIO(data), positions=True).splitlines()[1:]:
        fields = row.split("\t", 11)
        if len(fields) != 12:
            continue
        if fields[0] == "1":
            height = int(fields[9])
        elif fields[0] == "5" and height and fields[11].strip():
            top = int(fields[7]) / height
            bottom = top + int(fields[9]) / height
            line = lines.setdefault(tuple(fields[1:5]), dict(text="", top=top, bottom=bottom))
            line["text"] = (line["text"] + " " + fields[11]).strip()
            line["top"] = min(line["top"], top)
            line["bottom"] = max(line["bottom"], bottom)
    return list(lines.values())


def normalized(label):
    value = unicodedata.normalize("NFKC", label).casefold()
    return " ".join(re.findall(r"[^\W_]+", value))


def stores():
    # Never include store URLs, credentials or other account settings in the view.
    return {key: str(store.get("label") or key).strip()
            for key, store in load_store_settings()["stores"].items()}


def merchant(lines, catalog):
    names = {normalized(label): key for key, label in catalog.items() if label}
    for key in catalog:
        for alias in ALIASES.get(key, ()):
            names.setdefault(alias, key)
    for line in lines[:8]:
        if re.search(r"[$£€]|\d[.,]\d{2}\b", line):
            continue
        header = re.sub(r"^(?:welcome to|store:|merchant:)\s*", "", line, flags=re.I)
        header = re.split(r"\s+(?:[-–|]\s+|(?:store\s*)?(?:no\.?\s*)?#?\s*\d+\b)|#\d+", header, maxsplit=1, flags=re.I)[0]
        label = normalized(header)
        # In the all-caps savings heading OCR can confuse I with T, L or 1.
        if re.fullmatch(r"me[itl1]jer savings", label):
            label = "meijer"
        if label in names:
            return names[label], catalog[names[label]]
        if re.match(r"^(?:merchant|store):", line, re.I) and label:
            return "", header[:100]
    return "", ""


def metadata(text, purchase_date, catalog=None):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    key, label = merchant(lines, stores() if catalog is None else catalog)
    result = {"store_id": key, "store_name": label, "purchase_date": purchase_date}
    for line in reversed(lines):
        match = TOTAL.fullmatch(line)
        if not match:
            continue
        amount = match["amount"]
        amount = amount.replace(",", ".") if re.search(r",\d{2}$", amount) else amount.replace(",", "")
        code = (match["before"] or match["after"] or SYMBOLS.get(match["symbol"], "")).upper()
        # A bare dollar sign does not distinguish USD, CAD and other currencies.
        result.update(receipt_total=str(Decimal(amount)), currency_code=code if code in CURRENCIES else "")
        break
    return result


def corrections(form):
    name = form.get("store_name", "").strip()
    if len(name) > 100 or any(ord(char) < 32 for char in name):
        raise ValueError("Enter a store name up to 100 characters.")
    purchased = form.get("purchase_date", "")
    if purchased:
        try:
            purchased = date.fromisoformat(purchased).isoformat()
        except ValueError as exc:
            raise ValueError("Enter a valid purchase date.") from exc
    amount = form.get("receipt_total", "").strip()
    code = form.get("currency_code", "")
    if amount and not re.fullmatch(r"\d{1,9}(?:\.\d{1,2})?", amount):
        raise ValueError("Enter a nonnegative total with up to two decimal places.")
    if code and code not in CURRENCIES:
        raise ValueError("Choose a supported currency.")
    catalog = stores()
    key = next((key for key, label in catalog.items() if name and normalized(label) == normalized(name)), "")
    return {"store_id": key, "store_name": catalog.get(key, name), "purchase_date": purchased,
            "receipt_total": amount, "currency_code": code}


def summary(record):
    """Allowlist only the fields needed to browse an owned receipt."""
    fields = ("receipt_id", "status", "created_at", "store_id", "store_name", "purchase_date",
              "receipt_total", "currency_code", "candidate_count", "total_item_count", "added_count")
    view = {field: record.get(field) for field in fields}
    stored = Path(str(record.get("stored_path") or "")).name
    view["filename"] = record.get("original_filename") or stored.removeprefix(str(record["receipt_id"]) + "_")
    view["photo_count"] = len(record.get("photos") or [])
    view["has_file"] = bool(stored or record.get("cloud_id"))
    view["has_text"] = bool(record.get("pasted_text"))
    view["can_resume"] = bool(record.get("pending_candidates") and record.get("status") == "pending")
    if record.get("continuation_review_id"):
        view["continuation_review_id"] = record["continuation_review_id"]
    view["review_expires_at"] = record.get("review_expires_at")
    view["review_expired"] = bool(record.get("review_expired"))
    if record.get("other_uploads"):
        view["other_uploads"] = record["other_uploads"]
    return view
