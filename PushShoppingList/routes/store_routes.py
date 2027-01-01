from flask import Blueprint
from flask import abort
from flask import jsonify
from flask import redirect
from flask import request
from flask import Response

from PushShoppingList.services.guest_session_service import is_guest_session
from PushShoppingList.services.home_store_location_service import select_nearby_store_location
from PushShoppingList.services.item_state_service import reset_item_stores
from PushShoppingList.services.item_state_service import save_item_store
from PushShoppingList.services.request_security_service import validate_authenticated_viewer
from PushShoppingList.services.store_directory_service import store_branches, store_catalog, store_location_summary
from PushShoppingList.services import store_logo_service as logos
from PushShoppingList.services.store_settings_service import add_store
from PushShoppingList.services.store_settings_service import clean_store_settings
from PushShoppingList.services.store_settings_service import delete_logo_history
from PushShoppingList.services.store_settings_service import delete_store
from PushShoppingList.services.store_settings_service import load_store_settings
from PushShoppingList.services.store_settings_service import save_enabled_stores
from PushShoppingList.services.store_settings_service import set_selected_stores, set_store_enabled
from PushShoppingList.services.store_directory_service import store_selection_info
from PushShoppingList.services.user_management_service import csrf_token, valid_token
from PushShoppingList.services.store_settings_service import update_store
from PushShoppingList.services.store_settings_service import update_store_credentials
from PushShoppingList.services.user_account_service import current_public_user
from PushShoppingList.services.user_account_service import is_admin_user

store_bp = Blueprint("store_bp", __name__)


def _directory_response(**fields):
    response = jsonify(fields)
    response.cache_control.private = True
    response.cache_control.no_store = True
    return response


def _store_save_response(settings):
    if not wants_json_response():
        return redirect("/#store-options")
    if request.form.get("view") == "directory":
        return _directory_response(ok=True, **store_catalog(settings))
    return jsonify(ok=True, **logos.logo_catalog(settings["stores"]), **clean_store_settings(settings))


def _check_viewer():
    validate_authenticated_viewer()
    if not (current_public_user() or is_guest_session()):
        abort(401)


@store_bp.get("/api/stores/catalog")
def stores_catalog():
    _check_viewer()
    return _directory_response(**store_catalog())


@store_bp.get("/api/stores/logos")
def store_logos():
    _check_viewer()
    settings = load_store_settings(include_credentials=False)
    return _directory_response(**logos.logo_catalog(settings["stores"]))


@store_bp.get("/api/stores/logos/<ref>/original", defaults={"original": True})
@store_bp.get("/api/stores/logos/<ref>")
def store_logo(ref, original=False):
    _check_viewer()
    if original and not current_user_can_manage_stores():
        abort(403)
    stores = load_store_settings(include_credentials=False)["stores"]
    try:
        png = logos.read_original(stores, ref) if original else logos.read_logo(stores, ref)
    except KeyError:
        abort(404)
    except (OSError, ValueError):
        png = None
    return _logo_response(png)


@store_bp.get("/api/stores/<store_key>/logo-history")
@store_bp.get("/api/stores/<store_key>/logo-history/<version_id>")
def store_logo_history(store_key, version_id=None):
    _check_viewer()
    if not current_user_can_manage_stores():
        abort(403)
    store = load_store_settings(include_credentials=False)["stores"].get(store_key)
    if not store:
        abort(404)
    if version_id is None:
        return _directory_response(versions=logos.history_entries(store), csrf=csrf_token())
    version = logos.history_entry(store, version_id)
    if not version:
        abort(404)
    try:
        return _logo_response(logos.history_image(version))
    except (KeyError, OSError, ValueError):
        abort(404)


@store_bp.delete("/api/stores/<store_key>/logo-history")
@store_bp.delete("/api/stores/<store_key>/logo-history/<version_id>")
def delete_store_logo_history(store_key, version_id=None):
    _check_viewer()
    if not current_user_can_manage_stores() or not valid_token(request.headers.get("X-CSRF-Token")):
        abort(403)
    version_ids = None
    if version_id is None:
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get("version_ids"), list) or not body["version_ids"]:
            abort(400)
        version_ids = body["version_ids"]
    try:
        versions = delete_logo_history(store_key, version_id=version_id, version_ids=version_ids)
    except KeyError:
        abort(404)
    except ValueError as error:
        return jsonify(error=str(error)), 409
    return _directory_response(versions=versions)


def _logo_response(png):
    response = Response(png, mimetype="image/png", status=200 if png else 204)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.cache_control.private = True
    response.cache_control.no_store = True
    return response


@store_bp.get("/api/stores/locations")
def stores_locations():
    _check_viewer()
    return _directory_response(**store_location_summary())


@store_bp.get("/api/stores/locations/<store_key>")
def stores_branches(store_key):
    _check_viewer()
    if store_key not in load_store_settings(include_credentials=False)["stores"]:
        abort(404)
    return _directory_response(**store_branches(store_key))


@store_bp.get("/api/stores/selection-info")
def stores_selection_info():
    _check_viewer()
    return _directory_response(**store_selection_info())


@store_bp.post("/api/stores/bulk-enabled")
def stores_bulk_enabled():
    _check_viewer()
    if not valid_token(request.headers.get("X-CSRF-Token")):
        abort(403)
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        abort(400)
    try:
        enabled = set_selected_stores(body.get("keys"), body.get("enabled"), body.get("previously_enabled"))
    except ValueError:
        abort(400)
    if enabled is None:
        return _directory_response(ok=False, error="Stores changed. Review the selection again."), 409
    return _directory_response(ok=True, enabled=enabled)


@store_bp.post("/api/stores/<store_key>/enabled")
def stores_enabled(store_key):
    _check_viewer()
    value = request.form.get("enabled")
    if value not in ("0", "1"):
        abort(400)
    enabled = set_store_enabled(store_key, value == "1")
    if enabled is None:
        abort(404)
    return _directory_response(key=store_key, enabled=enabled)


@store_bp.route("/api/stores")
def api_stores():
    settings = load_store_settings()

    return jsonify({
        "stores": list(settings["stores"].keys()),
        "enabled_stores": settings["enabled_stores"],
    })


@store_bp.route("/save_store_settings", methods=["POST"])
def save_store_settings_route():
    settings = save_enabled_stores(request.form.getlist("enabled_stores"))

    if wants_json_response():
        return jsonify({
            "ok": True,
            "enabled_stores": settings["enabled_stores"],
        })

    return redirect("/#store-options")


@store_bp.route("/add_store", methods=["POST"])
def add_store_route():
    validate_authenticated_viewer()
    if not current_user_can_manage_stores():
        return forbidden_store_response("Only the administrator can add stores.")

    label = str(request.form.get("store_label", "") or "").strip()

    if not label:
        if wants_json_response():
            return jsonify({
                "ok": False,
                "error": "Store name is required.",
            }), 400

        return redirect("/#store-options")

    try:
        edit = logos.prepare_edit(request.files, request.form)
        if edit.base:
            raise ValueError("Select a logo for the new store.")
        settings = add_store(request.form, logo_edit=edit)
    except ValueError as error:
        return jsonify(ok=False, error=str(error)), 400
    return _store_save_response(settings)


@store_bp.route("/update_store/<store_key>", methods=["POST"])
def update_store_route(store_key):
    validate_authenticated_viewer()
    user = current_public_user()

    if user and is_admin_user(user):
        try:
            edit = logos.prepare_edit(request.files, request.form)
            settings = update_store(store_key, request.form, logo_edit=edit)
        except ValueError as error:
            return jsonify(ok=False, error=str(error)), 400
    else:
        if (request.files.get("store_logo") or request.files.get("store_logo_original")
                or any(field in request.form for field in ("reset_logo", "remove_logo_background",
                                                           "restore_logo", "logo_position", "logo_base", "logo_history_id"))):
            return forbidden_store_response("Only the administrator can change store logos.")
        settings = update_store_credentials(store_key, request.form)
    return _store_save_response(settings)


@store_bp.route("/delete_store/<store_key>", methods=["POST"])
def delete_store_route(store_key):
    validate_authenticated_viewer()
    if not current_user_can_manage_stores():
        return forbidden_store_response("Only the administrator can remove stores.")

    settings = delete_store(store_key)

    return _store_save_response(settings)


@store_bp.route("/reset_stores", methods=["POST"])
def reset_stores_route():
    reset_item_stores()

    if wants_json_response():
        return jsonify({
            "ok": True,
        })

    return redirect("/")


@store_bp.route("/select_nearby_store_location/<store_key>", methods=["POST"])
def select_nearby_store_location_route(store_key):
    validate_authenticated_viewer()
    result = select_nearby_store_location(store_key, request.form.get("nearby_index"))

    if wants_json_response():
        status = 200 if result.get("ok") else 400
        return jsonify(result), status

    return redirect("/#storeOptionsSection")


@store_bp.route("/save_item_store", methods=["POST"])
def save_item_store_route():
    item_key = str(request.form.get("item_key", "") or "").strip()
    store_key = str(request.form.get("store_key", "") or "").strip()

    if item_key:
        save_item_store(item_key, store_key)

    if wants_json_response():
        return jsonify({
            "ok": True,
        })

    return redirect("/")


def wants_json_response():
    return (
        request.headers.get("X-Requested-With") == "fetch"
        or request.form.get("ajax") == "1"
    )


def current_user_can_manage_stores():
    return is_admin_user(current_public_user())


def forbidden_store_response(error):
    if wants_json_response():
        return jsonify({
            "ok": False,
            "error": error,
        }), 403

    return redirect("/#store-options")
