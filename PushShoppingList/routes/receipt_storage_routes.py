"""Private, account-scoped delivery and management for receipt originals."""
from datetime import datetime, timezone
from io import BytesIO
import mimetypes
from zipfile import ZipFile

from flask import abort, jsonify, make_response, render_template, request, send_file

from PushShoppingList.services import pantry_receipts, pantry_service, pdf_rendering, receipt_storage, storage_service
from PushShoppingList.services.file_lock_service import WorkspaceLockTimeout
from PushShoppingList.services.user_management_service import csrf_token, valid_token


def _private(response):
    response.headers.update({"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
                             "Referrer-Policy": "no-referrer", "Cross-Origin-Resource-Policy": "same-origin",
                             "Content-Security-Policy": "frame-ancestors 'self'; object-src 'none'; base-uri 'none'"})
    return response


def manage():
    if not storage_service.active_user_id() or storage_service.active_guest_session_id():
        abort(403)
    if request.method == "POST":
        if not valid_token(request.headers.get("X-CSRF-Token")):
            abort(403)
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            abort(400)
    try:
        with receipt_storage.locked_history() as history:
            if request.method == "POST":
                receipt_storage.change(history, body)
            else:
                receipt_storage.cleanup_due(history)
            state = receipt_storage.overview(history)
        return _private(jsonify(**state, csrf=csrf_token()))
    except receipt_storage.StorageError as exc:
        return _private(jsonify(error=str(exc))), 409
    except (OSError, WorkspaceLockTimeout):
        return _private(jsonify(error="Receipt storage is busy or unavailable. Please retry.")), 503


def _download(record, index, attachment):
    photos = record.get("photos") or []
    # Storage follows receipt order. Links to the original files keep their
    # upload numbers even when the products were recognized in reverse order.
    order = sorted(range(1, len(photos)+1), key=lambda i: photos[i-1].get("upload_number", i))
    if photos and index is None:
        if not attachment:
            return make_response(render_template("pantry_receipt_photos.html", receipt_id=record["receipt_id"],
                                                 count=len(photos), store=record.get("store_name"),
                                                 date=record.get("purchase_date")))
        buffer = BytesIO()
        with ZipFile(buffer, "w") as archive:
            for number, i in enumerate(order, 1):
                archive.writestr(f"{number:02d}-" + receipt_storage.filename(record, i),
                                 receipt_storage.read_original(record, i))
        buffer.seek(0)
        mime, name = "application/zip", "Receipt-photos.zip"
    else:
        if index is not None:
            index = request.args.get("photo", type=int)
            if not index or not 1 <= index <= len(photos):
                abort(404)
            index = order[index-1]
        index = index or 1
        name = receipt_storage.filename(record, index)
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        if mime in ("text/csv", "text/plain"):
            mime = "text/plain"
        buffer = BytesIO(receipt_storage.read_original(record, index))
    return send_file(buffer, mimetype=mime, as_attachment=attachment, download_name=name,
                     conditional=True, etag=False, max_age=0)


def _preview(record, kind):
    # Serve only the requested preview. Do not put product names or receipt text in URLs.
    data = receipt_storage.read_original(record)
    try:
        if data.startswith(b"%PDF-"):
            if kind == "lines":
                manifest = record.get("photo_pdf")
                if manifest:
                    # Camera PDFs have no embedded text. Keep purchase-line navigation
                    # working with the same local OCR as an individual receipt image.
                    pages = [pantry_receipts.image_layout(pdf_rendering.page_png(data, n).getvalue())
                             for n in range(1, manifest["pages"] + 1)]
                    return jsonify(pages=pages)
                return jsonify(pages=pdf_rendering.text_layout(data, pantry_receipts.TEXT_LIMIT))
            page = request.args.get("page", 0, type=int)
            return send_file(pdf_rendering.page_png(data, page), mimetype="image/png", etag=False)
        if kind == "lines":
            pages = [pantry_receipts.image_layout(data)]
            for number in range(2, len(record.get("photos") or []) + 1):
                pages.append(pantry_receipts.image_layout(receipt_storage.read_original(record, number)))
            return jsonify(pages=pages)
    except (ImportError, ValueError, OverflowError, RuntimeError, OSError):
        if kind == "lines":
            return jsonify(pages=[])
    abort(404)


def view(receipt_id):
    # Resolve the ID in the active account or isolated guest workspace on every request.
    if not (storage_service.active_user_id() or storage_service.active_guest_session_id()):
        abort(404)
    history = pantry_service.load_receipt_history()
    record = next((r for r in history["receipts"] if r["receipt_id"] == receipt_id), None)
    if not record or not receipt_storage.location(record):
        abort(404)
    settings = receipt_storage.preferences(history)
    if receipt_storage.expired(record, settings["days"], datetime.now(timezone.utc), settings["pending_hours"]):
        abort(404)
    try:
        if request.args.get("preview") in ("lines", "page"):
            return _private(_preview(record, request.args["preview"]))
        return _private(_download(record, request.args.get("photo"), request.args.get("download") == "1"))
    except FileNotFoundError:
        abort(404)
    except (OSError, receipt_storage.StorageError):
        return _private(jsonify(error="The receipt cannot be retrieved right now.")), 503
