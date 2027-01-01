from PushShoppingList.routes import receipt_storage_routes

from flask import Blueprint
from flask import jsonify
from PushShoppingList.services import pantry_cleanup
from PushShoppingList.services.pantry_service import InventoryConflict
from flask import redirect
from flask import request
from flask import session
from flask import url_for

from PushShoppingList.services.pantry_service import DEFAULT_CONFIDENCE_BY_SOURCE
from PushShoppingList.services.pantry_service import add_pantry_storage_location
from PushShoppingList.services.pantry_service import add_or_increment_pantry_item
from PushShoppingList.services.pantry_service import apply_pantry_item_name_suggestion
from PushShoppingList.services.pantry_service import clean_storage_location
from PushShoppingList.services.pantry_service import delete_pantry_item
from PushShoppingList.services.pantry_service import delete_pantry_items
from PushShoppingList.services.pantry_service import move_pantry_items
from PushShoppingList.services.pantry_service import generate_pantry_item_image
from PushShoppingList.services import pantry_receipts, purchase_receipts, receipt_photos, receipt_continuation
from PushShoppingList.services.pantry_service import load_receipt_history
from PushShoppingList.services.file_lock_service import workspace_write_lock
from PushShoppingList.services.pantry_service import load_pantry_inventory, save_pantry_inventory, stage_pantry_item
from PushShoppingList.services.pantry_service import receipt_review, receipt_history_record, receipt_candidate_lifecycle_dates
from PushShoppingList.services.pantry_service import pantry_name_suggestion
from PushShoppingList.services.pantry_service import receipt_candidate_display_storage_location
from PushShoppingList.services.pantry_service import remove_pantry_storage_locations
from PushShoppingList.services.pantry_service import rename_pantry_storage_location
from PushShoppingList.services.pantry_service import save_receipt_upload
from PushShoppingList.services.pantry_service import save_pantry_item_image_upload
from PushShoppingList.services.pantry_service import storage_location_label
from PushShoppingList.services.pantry_service import update_pantry_item
from PushShoppingList.services.pantry_service import update_pantry_item_lifecycle_action
from PushShoppingList.services.pantry_service import update_receipt_history_status
from PushShoppingList.services.openai_usage_service import openai_usage_dashboard_for_user
from PushShoppingList.services.shopping_list_service import add_items
from PushShoppingList.services.user_account_service import current_user


pantry_bp = Blueprint("pantry_bp", __name__)


@pantry_bp.post("/api/shopping/pantry")
def reconcile_pantry():
    from PushShoppingList.services import pantry_transactions, user_management_service
    from PushShoppingList.services.storage_service import active_user_id
    uid = active_user_id()
    if not uid or request.headers.get("X-Viewer-User-Id") != uid or not user_management_service.valid_token(
            request.headers.get("X-CSRF-Token")):
        return jsonify(ok=False, error="Refresh to verify your account."), 403
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(ok=False, error="Choose a pantry operation."), 400
    try:
        return jsonify(ok=True, **pantry_transactions.execute(body)), 200, {"Cache-Control": "private, no-store"}
    except InventoryConflict:
        raise
    except ValueError as exc:
        return jsonify(ok=False, error=str(exc)), 400


@pantry_bp.errorhandler(InventoryConflict)
def inventory_conflict(error):
    return jsonify(ok=False, error=str(error)), 409


@pantry_bp.post("/pantry/selection")
def pantry_selection_route():
    from PushShoppingList.services import pantry_selection, user_management_service, storage_service
    from PushShoppingList.services.shopping_workspace import Changed
    owner = storage_service.active_user_id()
    if not owner or request.headers.get("X-Viewer-User-Id") != owner or not user_management_service.valid_token(
            request.headers.get("X-CSRF-Token")):
        return jsonify(ok=False, error="Refresh to verify your account."), 403
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(ok=False, error="Choose a pantry action."), 400
    try:
        result = pantry_selection.execute(body, pantry_local_day())
        return jsonify(ok=True, **result), 200, {"Cache-Control": "private, no-store"}
    except (InventoryConflict, Changed) as exc:
        return inventory_conflict(exc)
    except ValueError as exc:
        return jsonify(ok=False, error=str(exc)), 400


@pantry_bp.post("/pantry/cleanup")
def cleanup_pantry():
    try:
        return jsonify(pantry_cleanup.apply(request.get_json(silent=True)))
    except InventoryConflict as exc:
        return inventory_conflict(exc)
    except PermissionError:
        return jsonify(ok=False, error="You cannot change this pantry."), 403
    except ValueError as exc:
        return jsonify(ok=False, error=str(exc)), 400


def pantry_message(category, text):
    session["pantry_messages"] = [{"category": category, "text": text}]


@pantry_bp.after_request
def pantry_workspace_result(response):
    """Keep standard form redirects, but let the workspace update in place."""
    if request.endpoint in ("pantry_bp.upload_receipt_route", "pantry_bp.add_receipt_candidates_route"):
        response.headers["Cache-Control"] = "private, no-store"
    if (request.method == "POST" and request.headers.get("X-Pantry-Workspace") == "1"
            and response.status_code == 302 and session.get("pantry_messages")):
        message = session.pop("pantry_messages")[-1]
        return jsonify(ok=message["category"] != "error", message=message["text"])
    return response


def pantry_local_day():
    from PushShoppingList.routes.main_routes import request_local_calendar_date
    return request_local_calendar_date()


def with_openai_usage_dashboard(result):
    if not isinstance(result, dict):
        return result

    return {
        **result,
        "openai_usage_dashboard": openai_usage_dashboard_for_user(current_user()),
    }


def selected_storage_location(choice, custom_value=""):
    if str(choice or "") == "__custom__":
        return clean_storage_location(custom_value)
    return clean_storage_location(choice)


@pantry_bp.route("/pantry/items/add", methods=["POST"])
def add_pantry_item_route():
    ingredient_name = str(request.form.get("ingredient_name") or "").strip()

    if not ingredient_name:
        pantry_message("error", "Ingredient name is required.")
        return redirect(url_for("main_bp.index", _anchor="aiPantryAddItems"))

    scanned = request.form.get("from_label") == "1"
    fields = {}
    batches = None
    source = "manual"
    if "date_batches" in request.form and not scanned:
        return jsonify(ok=False, error="Scan a product before splitting dates."), 400
    if scanned:
        from PushShoppingList.services import pantry_label, storage_service
        uid = storage_service.active_user_id()
        if not uid or request.form.get("viewer") != uid:
            return jsonify(ok=False, error="Refresh to verify your account."), 403
        try:
            fields = pantry_label.reviewed_fields(request.form)
            if "date_batches" in request.form:
                batches = pantry_label.reviewed_batches(request.form)
        except ValueError as error:
            return jsonify(ok=False, error=str(error)), 400
        source = "photo" if request.form.get("analyzed") == "1" else "barcode" if fields.get("barcode") else "manual"

    item = {
        **fields,
        "ingredient_name": ingredient_name,
        "product_name": request.form.get("product_name", ""),
        "store": request.form.get("store", ""),
        "category": request.form.get("category", ""),
        "quantity": request.form.get("quantity") or 1,
        "unit": request.form.get("unit", ""),
        "store_section": request.form.get("store_section", ""),
        "source": source,
        "confidence": DEFAULT_CONFIDENCE_BY_SOURCE[source],
        "notes": request.form.get("notes", ""),
        "purchased_date": request.form.get("purchased_date", ""),
        "opened_date": request.form.get("opened_date", ""),
        "expiration_date": request.form.get("expiration_date", ""),
        "freeze_by_date": request.form.get("freeze_by_date", ""),
        "frozen_date": request.form.get("frozen_date", ""),
        "storage_location": request.form.get("storage_location", ""),
        "status": request.form.get("status", ""),
    }
    today = pantry_local_day()
    if batches:
        # Stage all dates in one snapshot so a conflict cannot leave a partial add.
        inventory = load_pantry_inventory()
        for batch in batches:
            stage_pantry_item(inventory, {**item, **batch}, reference_date=today, merge_existing=False)
        save_pantry_inventory(inventory)
        action = "added"
    else:
        result = add_or_increment_pantry_item(item, reference_date=today, merge_existing=not scanned)
        action = "added" if result.get("created") else "updated"
    pantry_message("success", f"{ingredient_name} {action} in pantry.")
    return redirect(url_for("main_bp.index", _anchor="aiPantryInventory"))


@pantry_bp.route("/pantry/items/<item_id>/update", methods=["POST"])
def update_pantry_item_route(item_id):
    updates = {
        "quantity": request.form.get("quantity"),
        "unit": request.form.get("unit"),
        "store_section": request.form.get("store_section"),
        "notes": request.form.get("notes"),
        "purchased_date": request.form.get("purchased_date"),
        "opened_date": request.form.get("opened_date"),
        "expiration_date": request.form.get("expiration_date"),
        "freeze_by_date": request.form.get("freeze_by_date"),
        "frozen_date": request.form.get("frozen_date"),
        "storage_location": request.form.get("storage_location"),
        "status": request.form.get("status"),
    }
    for field in ("ingredient_name", "product_name", "category"):
        if field in request.form:
            updates[field] = request.form.get(field)

    revision = request.headers.get("X-Pantry-Revision") if request.headers.get("X-Pantry-Workspace") == "1" else None
    result = update_pantry_item(item_id, updates, expected_revision=revision)
    if revision and result.get("ok"):
        from PushShoppingList.routes.main_routes import pantry_cards
        from PushShoppingList.services.pantry_selection import low_stock
        today = pantry_local_day()
        card, = pantry_cards({"items": [result["item"]]}, today)
        response = jsonify(ok=True, message="Pantry item updated.", card=card, today=today.isoformat(),
                           low_stock=low_stock(result["inventory"], today), revision=result["revision"],
                           position=result["position"], locations=result["locations"])
        response.cache_control.no_store = True
        return response
    pantry_message("success" if result.get("ok") else "error", "Pantry item updated." if result.get("ok") else result.get("error", "Unable to update pantry item."))
    anchor = f"pantryItem-{item_id}" if result.get("ok") else "aiPantryInventory"
    return redirect(url_for("main_bp.index", _anchor=anchor))


@pantry_bp.route("/pantry/locations/add", methods=["POST"])
def add_pantry_storage_location_route():
    result = add_pantry_storage_location(request.form.get("storage_location", ""))
    if result.get("ok") and result.get("created"):
        pantry_message("success", f"Added pantry location {result.get('label')}.")
    elif result.get("ok"):
        pantry_message("success", f"Pantry location {result.get('label')} already exists.")
    else:
        pantry_message("error", result.get("error", "Unable to add pantry location."))
    return redirect(url_for("main_bp.index", _anchor="aiPantryLocations"))


@pantry_bp.route("/pantry/locations/delete", methods=["POST"])
def delete_pantry_storage_locations_route():
    result = remove_pantry_storage_locations(request.form.getlist("storage_location"))
    deleted_count = int(result.get("deleted_count") or 0)

    if result.get("ok") and deleted_count:
        location_label = "location" if deleted_count == 1 else "locations"
        pantry_message("success", f"Removed {deleted_count} pantry {location_label}.")
    else:
        pantry_message("error", result.get("error", "Unable to remove pantry locations."))

    return redirect(url_for("main_bp.index", _anchor="aiPantryLocations"))


@pantry_bp.route("/pantry/locations/update", methods=["POST"])
def update_pantry_storage_location_route():
    result = rename_pantry_storage_location(
        request.form.get("old_storage_location", ""),
        request.form.get("storage_location", ""),
    )

    if result.get("ok") and result.get("changed"):
        pantry_message("success", f"Updated pantry location to {result.get('label')}.")
    elif result.get("ok"):
        pantry_message("success", f"Pantry location {result.get('label')} is unchanged.")
    else:
        pantry_message("error", result.get("error", "Unable to update pantry location."))

    return redirect(url_for("main_bp.index", _anchor="aiPantryLocations"))


@pantry_bp.route("/pantry/items/<item_id>/lifecycle", methods=["POST"])
def update_pantry_item_lifecycle_route(item_id):
    result = update_pantry_item_lifecycle_action(
        item_id,
        request.form.get("action", ""),
        reference_date=pantry_local_day(),
    )
    pantry_message(
        "success" if result.get("ok") else "error",
        "Pantry item updated." if result.get("ok") else result.get("error", "Unable to update pantry item."),
    )
    return redirect(url_for("main_bp.index", _anchor="aiPantryUseSoon"))


@pantry_bp.route("/pantry/items/move_selected", methods=["POST"])
def move_selected_pantry_items_route():
    result = move_pantry_items(request.form.getlist("pantry_item_id"), request.form.get("storage_location"),
                               revision=request.headers.get("X-Pantry-Revision"))
    return jsonify(**result, message="Pantry location updated." if result["ok"] else result["error"])


@pantry_bp.route("/pantry/items/delete_selected", methods=["POST"])
def delete_selected_pantry_items_route():
    item_ids = request.form.getlist("pantry_item_id") or request.form.getlist("item_id")
    result = delete_pantry_items(item_ids)
    deleted_count = int(result.get("deleted_count") or 0)

    if not item_ids:
        pantry_message("error", "Select at least one pantry item to move to Trash.")
    elif deleted_count:
        item_label = "item" if deleted_count == 1 else "items"
        pantry_message("success", f"Moved {deleted_count} pantry {item_label} to Trash.")
    else:
        pantry_message("error", result.get("error") or "No matching pantry items were found.")

    return redirect(url_for("main_bp.index", _anchor="aiPantryInventory"))


@pantry_bp.route("/pantry/items/<item_id>/delete", methods=["POST"])
def delete_pantry_item_route(item_id):
    result = delete_pantry_item(item_id)
    pantry_message("success" if result.get("ok") else "error", "Pantry item moved to Trash." if result.get("ok") else result["error"])
    return redirect(url_for("main_bp.index", _anchor="aiPantryInventory"))


@pantry_bp.route("/api/pantry_item_image/generate", methods=["POST"])
def generate_pantry_item_image_route():
    data = request.get_json(silent=True) or {}
    item_id = str(data.get("item_id") or data.get("pantry_item_id") or "").strip()
    result = generate_pantry_item_image(item_id)
    status = 200 if result.get("ok") else 400

    return jsonify(with_openai_usage_dashboard(result)), status


@pantry_bp.route("/api/pantry_item_image", methods=["POST"])
def pantry_item_image_upload_route():
    item_id = str(
        request.form.get("item_id")
        or request.form.get("pantry_item_id")
        or ""
    ).strip()
    uploaded_file = (
        request.files.get("image")
        or request.files.get("pantry_image")
        or request.files.get("item_image")
    )
    result = save_pantry_item_image_upload(item_id, uploaded_file)
    status = 200 if result.get("ok") else 400

    return jsonify(result), status


@pantry_bp.route("/api/pantry_item_name", methods=["POST"])
def pantry_item_name_route():
    data = request.get_json(silent=True) or {}
    item_id = str(data.get("item_id") or data.get("pantry_item_id") or "").strip()
    suggested_name = str(data.get("suggested_name") or data.get("product_name") or "").strip()
    result = apply_pantry_item_name_suggestion(item_id, suggested_name=suggested_name)
    status = 200 if result.get("ok") else 400

    return jsonify(result), status


@pantry_bp.route("/pantry/move_bought_items", methods=["POST"])
def move_bought_items_to_pantry_route():
    data = request.get_json(silent=True) or {}
    items = data.get("items") if isinstance(data.get("items"), list) else request.form.getlist("items")
    added = []

    for item in items:
        if isinstance(item, dict):
            item_name = str(item.get("name") or item.get("ingredient_name") or "").strip()
            quantity = item.get("quantity") or 1
            location = item.get("storage_location", "")
        else:
            item_name = str(item or "").strip()
            quantity = 1
            location = ""

        if not item_name:
            continue

        result = add_or_increment_pantry_item({
            "ingredient_name": item_name,
            "quantity": quantity,
            "source": "shopping_list",
            "confidence": DEFAULT_CONFIDENCE_BY_SOURCE["shopping_list"],
            "purchased_date": data.get("purchased_date", ""),
            "storage_location": location,
        }, reference_date=pantry_local_day())
        added.append(result["item"].get("ingredient_name") or item_name)

    if not added:
        return jsonify({
            "ok": False,
            "error": "Check at least one shopping list item before moving it to the pantry.",
        }), 400

    message = f"Moved {len(added)} item{'s' if len(added) != 1 else ''} to pantry: {', '.join(added[:6])}"
    if len(added) > 6:
        message += f", and {len(added) - 6} more"

    return jsonify({
        "ok": True,
        "message": message,
        "items": added,
    })


def receipt_error(message):
    if request.headers.get("X-Pantry-Workspace") == "1":
        return jsonify(ok=False, error=message), 400
    pantry_message("error", message)
    return redirect(url_for("main_bp.index", _anchor="aiPantryUploadReceipt"))


@pantry_bp.route("/pantry/receipt/upload", methods=["POST"])
def upload_receipt_route():
    if (request.content_length or 0) > pantry_receipts.BATCH_LIMIT + 512 * 1024:
        return receipt_error("Choose receipt photos totaling up to 40 MB.")
    uploads = [file for file in request.files.getlist("receipt_file") if file.filename]
    pasted = request.form.get("receipt_text", "")
    token = request.form.get("review_confirmation", "")
    photo_choice = request.form.get("photo_choice", "")
    workspace = request.headers.get("X-Pantry-Workspace") == "1"
    resumed = False
    try:
        if photo_choice and len(uploads) != 1 and not (uploads and photo_choice.startswith("extend-")):
            raise ValueError("Choose one photo to continue this receipt.")
        if len(uploads) > 1:
            if pasted.strip():
                return receipt_error("Remove the pasted text to process multiple photos.")
            result = receipt_photos.save(uploads, review_token=token, photo_choice=photo_choice)
        else:
            result = save_receipt_upload(uploads[0] if uploads else None, pasted, review_token=token,
                                         photo_choice=photo_choice)
    except purchase_receipts.UploadMatch as match:
        if not match.review_id:
            duplicate = match.duplicate
            if workspace:
                return jsonify(ok=False, duplicate=duplicate, error=duplicate["warning"], message=duplicate["warning"]), 409
            session["receipt_match"] = {k: duplicate[k] for k in ("purchase", "confirmation", "warning")}
            return redirect(url_for("main_bp.index", _anchor="aiPantryUploadReceipt"))
        record = receipt_history_record(match.review_id)
        if not record or record.get("status") != "pending":
            return receipt_error("This receipt has already been reviewed. Check Receipt History.")
        result = dict(receipt_id=match.review_id, candidates=record.get("pending_candidates"), record=record)
        resumed = True
    except ValueError as exc:
        return receipt_error(str(exc))
    if not result["candidates"]:
        return receipt_error("No purchases detected. Paste the receipt text or try a clearer image.")
    # Keep large reviews in the scoped receipt document rather than the session cookie.
    session.pop("receipt_match", None)
    # The workspace requests a repeat editor by explicit ID. Never carry a
    # repeat decision into a later visit or a second tab via the session.
    if not (workspace and result["record"].get("repeat_review")):
        session["pantry_receipt_review"] = {"receipt_id": result["receipt_id"]}
    message = ("Resuming your existing receipt review." if resumed else
               "Review the detected purchases before adding them to your pantry.")
    if workspace:
        duplicate = (None if result["record"].get("continuation") else
                     purchase_receipts.duplicate_import(result["record"]))
        return jsonify(ok=True, receipt_id=result["receipt_id"], duplicate=duplicate, resumed=resumed,
                       reviewing_repeat=bool(token and duplicate), message=message)
    pantry_message("success", message)
    return redirect(url_for("main_bp.index", _anchor="aiPantryReceiptReview"))


@pantry_bp.route("/pantry/receipts/<receipt_id>/file")
def view_pantry_receipt_file_route(receipt_id):
    return receipt_storage_routes.view(receipt_id)


@pantry_bp.route("/api/pantry/receipt-storage", methods=["GET", "POST"])
def receipt_storage_route():
    return receipt_storage_routes.manage()


@pantry_bp.route("/pantry/receipt/add", methods=["POST"])
def add_receipt_candidates_route():
    # Check pending status and insert lots once even on simultaneous submissions.
    with pantry_receipts.HISTORY_LOCK, workspace_write_lock("receipt-history", timeout_seconds=8):
        return commit_receipt()


def commit_receipt():
    history = load_receipt_history()
    receipt_continuation.recover(history)
    reference = session.get("pantry_receipt_review", {})
    requested = request.form.get("receipt_id")
    if requested and requested != reference.get("receipt_id"):
        reference = {"receipt_id": requested}
    review = receipt_review(reference, check_duplicate=False)
    if not review:
        return receipt_error("This review is no longer available. Check your receipt history.")
    candidates = review.get("candidates") if isinstance(review.get("candidates"), list) else []
    action = request.form.get("action", "selected")

    if action == "cancel":
        update_receipt_history_status(review.get("receipt_id", ""), "cancelled", 0)
        session.pop("pantry_receipt_review", None)
        pantry_message("success", "Receipt review cancelled.")
        return redirect(url_for("main_bp.index", _anchor="aiPantryUploadReceipt"))

    photos = review.get("photo_review")
    if photos:
        if request.form.get("photo_revision", "initial") != photos["revision"]:
            return receipt_error("The photo review changed. Reopen this receipt before adding items.")
        if action == "resolve_photos":
            try:
                receipt_photos.resolve(review["receipt_id"], request.form.getlist("omit_line"))
            except ValueError as exc:
                return receipt_error(str(exc))
            if request.headers.get("X-Pantry-Workspace") == "1":
                return jsonify(ok=True, receipt_id=review["receipt_id"], message="Review the combined items.")
            session["pantry_receipt_review"] = {"receipt_id": review["receipt_id"]}
            return redirect(url_for("main_bp.index", _anchor="aiPantryReceiptReview"))
        if photos["checks"]:
            return receipt_error("Check the photo overlaps before adding items.")
    if action == "all":
        selected_indexes = set(range(len(candidates)))
    else:
        selected_indexes = {
            int(value)
            for value in request.form.getlist("candidate_index")
            if str(value).isdigit()
        }

    if not selected_indexes.intersection(range(len(candidates))):
        return receipt_error("Select at least one receipt item.")
    try:
        metadata = pantry_receipts.corrections(request.form) if "store_name" in request.form else {}
    except ValueError as exc:
        return receipt_error(str(exc))

    inventory = load_pantry_inventory()
    part = next(r for r in history["receipts"] if r["receipt_id"] == review["receipt_id"])
    source_id, offset = review["receipt_id"], 0
    if part.get("continuation"):
        try:
            source_id, offset, metadata = receipt_continuation.prepare(
                history, part, inventory, metadata, selected_indexes)
        except ValueError as exc:
            return receipt_error(str(exc))
        duplicate = None
    else:
        duplicate = purchase_receipts.duplicate_import(
            part, records=history["receipts"], inventory=inventory, corrections=metadata)
    if duplicate and (request.form.get("duplicate_confirmation") != duplicate["confirmation"]
                      or request.form.get("confirm_repeat") != "yes"):
        message = duplicate["warning"]
        if request.headers.get("X-Pantry-Workspace") == "1":
            return jsonify(ok=False, duplicate=duplicate, error=message), 409
        session["pantry_receipt_review"] = {"receipt_id": review["receipt_id"]}
        pantry_message("error", message)
        return redirect(url_for("main_bp.index", _anchor="aiPantryReceiptReview"))

    added = []
    for index, candidate in enumerate(candidates):
        if index not in selected_indexes:
            continue

        lifecycle_dates = {
            "purchased_date": request.form.get(f"candidate_{index}_purchased_date") or candidate.get("purchased_date", ""),
            "opened_date": request.form.get(f"candidate_{index}_opened_date") or candidate.get("opened_date", ""),
            "expiration_date": request.form.get(f"candidate_{index}_expiration_date") or candidate.get("expiration_date", ""),
            "freeze_by_date": request.form.get(f"candidate_{index}_freeze_by_date") or candidate.get("freeze_by_date", ""),
            "frozen_date": request.form.get(f"candidate_{index}_frozen_date") or candidate.get("frozen_date", ""),
        }
        if metadata and metadata["purchase_date"] != review.get("purchased_date", ""):
            # Keep manual item overrides when the receipt-wide date changes.
            original = candidate.get("purchased_date", "")
            if lifecycle_dates["purchased_date"] in (original, metadata["purchase_date"]):
                lifecycle_dates["purchased_date"] = metadata["purchase_date"]
                suggested = receipt_candidate_lifecycle_dates(
                    candidate.get("product_name"), candidate.get("normalized_name"), metadata["purchase_date"])
                for field in ("expiration_date", "freeze_by_date"):
                    if lifecycle_dates[field] == candidate.get(field, ""):
                        lifecycle_dates[field] = suggested.get(field, "")
        storage_field = f"candidate_{index}_storage_location"
        if storage_field in request.form:
            storage_location = selected_storage_location(
                request.form.get(storage_field, ""),
                request.form.get(f"{storage_field}_custom", ""),
            )
        else:
            storage_location = receipt_candidate_display_storage_location({**candidate, **lifecycle_dates})
        use_suggested_name = str(request.form.get(f"candidate_{index}_use_suggested_name") or "").lower() in {"1", "true", "yes", "on"}
        name_suggestion = pantry_name_suggestion(
            candidate.get("product_name", ""),
            candidate.get("normalized_name", ""),
        )
        product_name = candidate.get("product_name", "")
        ingredient_name = candidate.get("normalized_name") or product_name
        if use_suggested_name:
            suggested_product_name = (
                request.form.get(f"candidate_{index}_suggested_product_name")
                or name_suggestion.get("suggested_name")
                or ""
            ).strip()
            if suggested_product_name:
                product_name = suggested_product_name
                ingredient_name = suggested_product_name
        receipt_details = [f"Qty {candidate.get('quantity') or 1}"]
        if candidate.get("unit_price_label"):
            receipt_details.append(f"Each {candidate.get('unit_price_label')}")
        if candidate.get("line_total_label"):
            receipt_details.append(f"Total {candidate.get('line_total_label')}")
        if storage_location:
            receipt_details.append(f"Storage {storage_location_label(storage_location)}")
        for label, field in (
            ("Bought", "purchased_date"),
            ("Opened", "opened_date"),
            ("Use by", "expiration_date"),
            ("Freeze by", "freeze_by_date"),
            ("Frozen on", "frozen_date"),
        ):
            if lifecycle_dates.get(field):
                receipt_details.append(f"{label} {lifecycle_dates[field]}")
        if use_suggested_name and product_name != candidate.get("product_name", ""):
            receipt_details.append(f"Name corrected from {candidate.get('product_name', '')} to {product_name}")
        receipt_note = " | ".join(
            part
            for part in [
                candidate.get("raw_line", ""),
                f"Receipt details: {', '.join(receipt_details)}",
            ]
            if part
        )

        from PushShoppingList.services.shopping_workspace import key
        result = stage_pantry_item(inventory, {
            "ingredient_name": ingredient_name,
            "product_name": product_name,
            "receipt_line_key": key(source_id, offset+index),
            "quantity": candidate.get("quantity") or 1,
            "source": "receipt",
            "purchase_price": candidate.get("line_total"),
            "purchase_quantity": candidate.get("quantity") or 1,
            "purchase_unit": "",
            "currency": (metadata or review["metadata"]).get("currency_code") or "",
            "store": (metadata or review["metadata"]).get("store_name") or "",
            "confidence": candidate.get("confidence", DEFAULT_CONFIDENCE_BY_SOURCE["receipt"]),
            "notes": receipt_note,
            "storage_location": storage_location,
            "source_receipt_id": source_id,
            "source_receipt_line": candidate.get("raw_line", ""),
            **lifecycle_dates,
        }, reference_date=pantry_local_day(), merge_existing=False)
        if not result.get("already_recorded"):
            added.append(result["item"].get("ingredient_name") or candidate.get("product_name", "Item"))

    if added:
        save_pantry_inventory(inventory)
    if part.get("continuation"):
        receipt_continuation.finish(history, part)
    else:
        update_receipt_history_status(review["receipt_id"], "added", len(added), metadata)
    session.pop("pantry_receipt_review", None)
    noun = "item" if len(added) == 1 else "items"
    pantry_message("success", f"Added {len(added)} {noun} to pantry.")
    return redirect(url_for("main_bp.index", _anchor="aiPantryInventory"))


@pantry_bp.route("/pantry/add_missing", methods=["POST"])
def add_missing_ingredients_route():
    missing_items = [
        str(item or "").strip()
        for item in request.form.getlist("missing_items")
        if str(item or "").strip()
    ]

    add_items(missing_items)
    pantry_message(
        "success" if missing_items else "error",
        f"Added {len(missing_items)} missing ingredient(s) to the shopping list." if missing_items else "No missing ingredients were selected.",
    )
    return redirect(url_for("main_bp.index", _anchor="sectionView"))


@pantry_bp.route("/pantry/coming-soon")
def pantry_coming_soon_route():
    pantry_message("success", "Coming soon.")
    return redirect(url_for("main_bp.index", _anchor="aiPantrySection"))
