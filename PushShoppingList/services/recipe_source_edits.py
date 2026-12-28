"""Recipe-local changes submitted with Save Recipe. Never accept client storage paths."""

import base64
import io
import re
import uuid
from contextlib import contextmanager
from urllib.parse import urlsplit

from PushShoppingList.services import menu_store_service


LINKS = {
    "document_source_url": "Source URL",
    "source_menu_url": "Source Menu URL",
    "menu_item_url": "Menu Item URL",
}
PDF_KINDS = {"source": "webpage_backup", "generated": "generated_recipe"}
MAX_SOURCE_BYTES = 10 * 1024 * 1024


def validate_link(value, label):
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a URL.")
    value = value.strip()
    if not value:
        return ""
    try:
        parsed = urlsplit(value)
        valid = (parsed.scheme in ("http", "https") and parsed.hostname
                 and not parsed.username and parsed.password is None
                 and parsed.port != 0 and not re.search(r"[\s\\\x00-\x1f]", value))
    except ValueError:
        valid = False
    if not valid:
        raise ValueError(f"{label} must be a valid HTTP or HTTPS URL.")
    return value


def pdf_name(value):
    name = value.strip() if isinstance(value, str) else ""
    stem = re.sub(r"(?i)\.pdf$", "", name).strip()
    if (not stem or stem.startswith(".") or stem.endswith(".")
            or len(stem) > 120 or len(stem.encode("utf-8")) > 240
            or re.search(r'[<>:"/\\|?*\x00-\x1f\x7f]', stem)
            or re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", stem)):
        raise ValueError("Enter a valid PDF filename without a folder path.")
    return stem + ".pdf"


def decode_source_pdf(encoded):
    from PyPDF2 import PdfReader

    if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_SOURCE_BYTES + 2) // 3):
        raise ValueError("Choose a PDF up to 10 MB.")
    try:
        data = base64.b64decode(encoded, validate=True)
        if len(data) > MAX_SOURCE_BYTES or not data.startswith(b"%PDF-"):
            raise ValueError
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted or not len(reader.pages):
            raise ValueError
    except Exception as exc:
        raise ValueError("Choose a readable, unencrypted PDF with at least one page.") from exc
    return data


def prepare(edits):
    if not isinstance(edits, dict) or set(edits) - {*LINKS, *PDF_KINDS, "association"}:
        raise ValueError("Invalid source changes.")
    result = {key: validate_link(edits[key], label) for key, label in LINKS.items() if key in edits}
    if "association" in edits:
        selected = edits["association"]
        if not isinstance(selected, dict) or "restaurant_id" not in selected:
            raise ValueError("Choose a restaurant or remove the association.")
        restaurant_id = selected["restaurant_id"]
        menu_id = selected.get("menu_id", "")
        if not isinstance(restaurant_id, str) or not isinstance(menu_id, str):
            raise ValueError("Invalid restaurant or menu.")
        if restaurant_id or menu_id:
            store = menu_store_service.load_menu_store()
            restaurant = menu_store_service.restaurant_for(store, restaurant_id)
            menu = menu_store_service.find_menu(store, menu_id) if menu_id else None
            if not restaurant or restaurant.get("archived_at") or (
                menu_id and (not menu or menu.get("restaurant_id") != restaurant_id)
            ):
                raise ValueError("This restaurant or menu is no longer available.")
        result["association"] = {"restaurant_id": restaurant_id, "menu_id": menu_id}
    for kind in PDF_KINDS:
        if kind not in edits:
            continue
        change = edits[kind]
        if not isinstance(change, dict):
            raise ValueError("Invalid PDF changes.")
        if change == {"remove": True}:
            result[kind] = {"remove": True}
        elif set(change) == {"name"} or (kind == "source" and set(change) == {"name", "replacement"}):
            result[kind] = {"name": pdf_name(change["name"])}
            if "replacement" in change:
                result[kind]["replacement"] = decode_source_pdf(change["replacement"])
        else:
            raise ValueError("Invalid PDF changes.")
    return result


def clear_pdf(recipe, kind):
    storage = PDF_KINDS[kind]
    for suffix in ("path", "url", "object_key", "uploaded_at"):
        recipe.pop(f"{storage}_pdf_{suffix}", None)
    for suffix in ("pdf_path", "cloudflare_pdf_url", "cloudflare_pdf_path", "pdf_name"):
        recipe.pop(f"{kind}_{suffix}", None)
    pdf = dict(recipe.get("pdf") or {}) if isinstance(recipe.get("pdf"), dict) else {}
    pdf.pop(storage, None)
    if kind == "source":
        for key in ("pdf_path", "cloudflare_pdf_url", "source_upload_id"):
            recipe.pop(key, None)
        # Older recipes store the source backup at the root of the PDF metadata.
        pdf = {k: v for k, v in pdf.items() if k == PDF_KINDS["generated"]}
    recipe["pdf"] = pdf


def uploaded_path(recipe, archive):
    token = recipe.get("source_upload_id")
    if isinstance(token, str) and re.fullmatch("[0-9a-f]{32}", token):
        return archive.with_name(f"source-{token}.pdf")
    return None


@contextmanager
def save_documents(recipe, edits, archive):
    """Detach references without deleting shared files. Roll back a new upload on failure."""
    created = None
    try:
        for kind in PDF_KINDS:
            if kind not in edits:
                continue
            change = edits[kind]
            if change.get("remove"):
                clear_pdf(recipe, kind)
                recipe[f"{kind}_pdf_detached"] = True
                continue
            if "replacement" in change:
                clear_pdf(recipe, kind)
                recipe.pop("source_pdf_detached", None)
                recipe["source_upload_id"] = uuid.uuid4().hex
                path = uploaded_path(recipe, archive)
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as output:
                    created = path
                    output.write(change["replacement"])
                for field in ("source_pdf_path", "webpage_backup_pdf_path", "pdf_path"):
                    recipe[field] = str(path)
            recipe[f"{kind}_pdf_name"] = change["name"]
        yield created
    except Exception:
        if created:
            created.unlink(missing_ok=True)
        raise
