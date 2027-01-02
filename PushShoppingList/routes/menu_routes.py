import os
from io import BytesIO
from pathlib import Path

from flask import Blueprint
from flask import abort
from flask import current_app
from flask import flash
from flask import jsonify
from flask import redirect
from flask import render_template
from flask import request
from flask import send_file
from flask import url_for

from PushShoppingList.routes.recipe_routes import ensure_menu_recipe_serving_basis_estimate
from PushShoppingList.routes.recipe_routes import require_admin_for_menu_import
from PushShoppingList.routes.recipe_routes import require_account_for_import
from PushShoppingList.routes.recipe_routes import selected_import_cookbook_from_form
from PushShoppingList.routes.recipe_routes import selected_import_cookbook_from_json
from PushShoppingList.routes.recipe_routes import with_openai_usage_dashboard
from PushShoppingList.services import menu_studio_service as studio, menu_studio_sources, menu_brand_service, menu_identity
from PushShoppingList.services.cookbook_service import load_cookbooks
from PushShoppingList.services.cookbook_service import resolve_cookbook_destination
from PushShoppingList.services.extraction_progress_service import load_progress
from PushShoppingList.services.guest_session_service import is_guest_session
from PushShoppingList.services.menu_builder_service import cookbook_builder_form_defaults
from PushShoppingList.services.menu_builder_service import create_menu_from_cookbook
from PushShoppingList.services.menu_builder_service import generate_custom_menu
from PushShoppingList.services.menu_builder_service import order_menu_by_cookbook_menu_section
from PushShoppingList.services.menu_import_service import extract_menu_facts_from_upload
from PushShoppingList.services.menu_import_service import extract_menu_facts_from_url
from PushShoppingList.services.menu_pdf_service import export_upload_menu_pdf
from PushShoppingList.services.menu_pdf_service import generate_menu_pdf
from PushShoppingList.services.menu_pdf_service import upload_menu_pdf
from PushShoppingList.services.menu_export_service import (
    ExportConflict, delete_export, export_library, find_export, rename_export, rename_exports, save_merged_export,
    rename_history, restore_export_names,
)
from PushShoppingList.services import cloudflare_r2_storage as r2
from PushShoppingList.services.menu_library_service import (
    cookbook_menu_detail, delete_saved_menu, external_url, item_projection, library_projection, menu_recipe_links,
)
from PushShoppingList.services.menu_store_service import find_menu, load_menu_store, pdf_logs_for_menu, restaurant_for
from PushShoppingList.services.menu_store_service import delete_menu_pdf_log
from PushShoppingList.services.menu_store_service import get_menu
from PushShoppingList.services.menu_builder_service import prepared_cookbook_for_menu_builder
from PushShoppingList.services.menu_store_service import menu_pdf_logs_for_cookbook
from PushShoppingList.services.menu_store_service import selected_items_as_sections
from PushShoppingList.services.menu_store_service import update_menu_fields
from PushShoppingList.services.menu_thumbnail_service import MAX_PDF_BYTES, first_page, preview_pages
from PushShoppingList.services.menu_store_service import rename_menu_version
from PushShoppingList.services.storage_service import active_user_id
from PushShoppingList.services.menu_store_service import upsert_menu_from_facts
from PushShoppingList.services.user_account_service import current_public_user


menu_bp = Blueprint("menu_bp", __name__)


def static_asset_version(filename):
    try:
        return int(os.path.getmtime(os.path.join(current_app.static_folder, filename)))
    except OSError:
        return 1


def wants_json_response():
    return (
        request.headers.get("X-Requested-With") == "fetch"
        or request.accept_mimetypes.best == "application/json"
        or request.path.startswith("/api/")
    )


def menu_template_context(**extra):
    return {
        "current_user": current_public_user(),
        "is_guest_demo": is_guest_session(),
        "app_css_version": static_asset_version("css/app.css"),
        "menu_builder_css_version": static_asset_version("css/menu_builder.css"),
        "app_js_version": static_asset_version("js/app.js"),
        **extra,
    }


def selected_cookbook_from_menu(menu_detail):
    menu = (menu_detail or {}).get("menu", {})
    cookbook_id = menu.get("cookbook_id", "")
    cookbook_name = menu.get("cookbook_name", "")
    return resolve_cookbook_destination(cookbook_id, cookbook_name, create_missing=bool(cookbook_name))


def first_menu_url_from_form():
    direct = str(request.form.get("menu_url") or "").strip()
    if direct:
        return direct

    recipe_urls = str(request.form.get("recipe_urls") or "").strip()
    for line in recipe_urls.splitlines():
        line = line.strip()
        if line:
            return line
    return ""


def schedule_proposals(menu_detail):
    from PushShoppingList.services.cookbook_service import cookbook_card_catalog, find_cookbook
    from PushShoppingList.services.menu_service_hours import proposals
    menu = menu_detail.get("menu") or {}
    if not menu.get("id"):
        return []
    book = find_cookbook(cookbook_card_catalog(), menu["cookbook_id"]) if menu.get("cookbook_id") else None
    assigned = restaurant_for(load_menu_store(), book["restaurant_id"]) if book and book.get("restaurant_id") else None
    return proposals(menu, menu_detail.get("sections", []), menu_detail.get("restaurant"), book or {}, assigned)


def render_menu_preview(menu_detail, fact_result=None, validation_message="", status_code=200):
    return render_template(
        "menus/menu_preview.html",
        **menu_template_context(
            menu_detail=menu_detail,
            service_proposals=schedule_proposals(menu_detail or {}),
            fact_result=fact_result or {},
            validation_message=validation_message,
        ),
    ), status_code


def cookbook_builder_options_from_form(cookbook):
    defaults = cookbook_builder_form_defaults(cookbook)
    return {
        **defaults,
        "menu_title": request.form.get("menu_title", defaults["menu_title"]),
        "menu_subtitle": request.form.get("menu_subtitle", defaults["menu_subtitle"]),
        "restaurant_name": request.form.get("restaurant_name", defaults["restaurant_name"]),
        "cuisine_type": request.form.get("cuisine_type", ""),
        "theme": request.form.get("theme", defaults["theme"]),
        "price_style": request.form.get("price_style", defaults["price_style"]),
        "category_mode": request.form.get("category_mode", defaults["category_mode"]),
        "source_content": request.form.get("source_content", defaults["source_content"]),
        "include_descriptions": request.form.get("include_descriptions") == "1",
        "include_prices": request.form.get("include_prices") == "1",
        "include_dietary_tags": request.form.get("include_dietary_tags") == "1",
        "include_images": request.form.get("include_images") == "1",
        "include_ai_generated_descriptions": request.form.get("include_ai_generated_descriptions") == "1",
        "include_ai_generated_prices": request.form.get("include_ai_generated_prices") == "1",
        "exclude_sparse_recipe_info": request.form.get("exclude_sparse_recipe_info") == "1",
        "is_public": request.form.get("is_public") == "1",
    }


def render_cookbook_menu_builder(cookbook_id="", error="", status_code=200):
    books = load_cookbooks().get("cookbooks", [])
    book = next((b for b in books if b.get("id") == cookbook_id), {})
    if cookbook_id and not book:
        abort(404)
    recipes = studio.catalog(book)
    recent = []
    opened = None
    if book:
        payload = load_menu_store()
        recent = sorted((row for row in payload["menus"] if row.get("cookbook_id") == cookbook_id),
                        key=lambda row: row.get("updated_at") or "", reverse=True)
        mid = request.args.get("menu")
        if mid:
            detail = get_menu(mid, payload=payload)
            menu = detail.get("menu", {})
            if menu.get("cookbook_id") != cookbook_id or not menu.get("studio"):
                abort(404)
            opened = dict(id=mid, revision=menu.get("revision"), draft=studio.saved_draft(detail))
    assets = ["css/menu-studio.css", "css/menu-paper.css", "js/menu-studio.js", "js/menu-paper.js"]
    return private_menu_response((render_template(
        "menus/cookbook_menu_builder.html",
        **menu_template_context(
            error=error, book=book, cookbooks=books, recent=recent, display_name=studio.book_name(book),
            originals=sum(row["original"] for row in recipes.values()),
            studio_data=dict(recipes=studio.editor_catalog(recipes), opened=opened, viewer=active_user_id(),
                             reference=menu_brand_service.suggested_url(book)),
            versions={name: static_asset_version(name) for name in assets},
        )), status_code))


@menu_bp.post("/cookbooks/<cookbook_id>/menu-builder/studio/<action>")
def studio_action(cookbook_id, action):
    auth = require_account_for_import(wants_json=True)
    if auth:
        return auth
    if request.headers.get("X-Requested-With") != "fetch":
        abort(403)
    if action in ("import", "brand", "artwork"):
        admin = require_admin_for_menu_import(wants_json=True)
        if admin:
            return admin
        if (request.content_length or 0) > menu_studio_sources.LIMIT + 65536:
            return jsonify(error="Choose files totaling at most 20 MB."), 413
    book = resolve_cookbook_destination(cookbook_id, "", create_missing=False)
    if not book:
        return jsonify(error="Cookbook not found."), 404
    recipes = studio.catalog(book)
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify(error="Invalid menu request."), 400
    if action not in ("save", "original", "import", "generate", "suggest", "brand", "artwork"):
        abort(404)
    try:
        if action == "suggest":
            return private_menu_response(jsonify(brief=studio.suggest_experience(book, recipes, data)))
        if action == "save":
            return private_menu_response(jsonify(studio.save(book, recipes, data)))
        if action == "artwork":
            upload = request.files.get("artwork")
            raw = upload.read(menu_studio_sources.LIMIT + 1) if upload else b""
            if raw.startswith(b"%PDF-") or len(raw) > menu_studio_sources.LIMIT:
                raise ValueError("Use a PNG, WebP or JPEG under 20 MB.")
            image = menu_identity.image_data(raw, banner=request.form.get("role") == "banner")
            if not image:
                raise ValueError("Unable to read this image. Use a PNG, WebP or JPEG.")
            return private_menu_response(jsonify(image=image))
        if action == "brand":
            design = menu_studio_sources.read_reference(request.form.get("url", "").strip(),
                [f for f in request.files.getlist("photos") if f.filename], design_only=True)
            return private_menu_response(jsonify(brand=design["brand"], model=design.get("model")))
        if action == "original":
            draft = studio.from_cookbook(book, recipes)
        elif action == "import":
            draft = menu_studio_sources.reconstruct(
                book, recipes, request.form.get("url", "").strip(),
                [f for f in request.files.getlist("photos") if f.filename],
            )
        else:
            draft = studio.compose(book, recipes, data)
        return private_menu_response(jsonify(draft=draft))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except Exception as exc:
        current_app.logger.warning("Menu studio %s failed (%s)", action, type(exc).__name__)
        if action == "save":
            return jsonify(error="Could not save this menu. Your edits are still open. Please retry."), 500
        if action == "suggest":
            return jsonify(error="Could not suggest a dining experience. Please try again or write your own."), 502
        return jsonify(error="The menu could not be generated. Check AI model access and try again."), 502


@menu_bp.route("/menu-import/preview", methods=["POST"])
def menu_import_preview_route():
    account_response = require_account_for_import(wants_json=wants_json_response())
    if account_response:
        return account_response
    admin_response = require_admin_for_menu_import(wants_json=wants_json_response())
    if admin_response:
        return admin_response

    cookbook = selected_import_cookbook_from_form(request.form)
    uploaded_file = request.files.get("menu_media") or request.files.get("recipe_media")
    menu_url = first_menu_url_from_form()

    try:
        if uploaded_file and uploaded_file.filename:
            fact_result = extract_menu_facts_from_upload(uploaded_file)
        elif menu_url:
            fact_result = extract_menu_facts_from_url(menu_url)
        else:
            fact_result = {
                "ok": False,
                "success": False,
                "error": "Choose a menu URL or upload a menu file.",
            }
    except Exception as exc:
        fact_result = {
            "ok": False,
            "success": False,
            "error": str(exc) or "Unable to extract menu facts.",
        }

    if not fact_result.get("ok"):
        if wants_json_response():
            return jsonify(with_openai_usage_dashboard(fact_result)), 400
        return render_template(
            "menus/menu_preview.html",
            **menu_template_context(
                menu_detail={},
                fact_result=fact_result,
                validation_message=fact_result.get("error", "Unable to extract menu facts."),
            ),
        ), 400

    menu_detail = upsert_menu_from_facts(
        {
            **fact_result,
            "source_type": "imported_menu",
            "menu_source_type": "imported_menu",
        },
        cookbook_id=(cookbook or {}).get("id", ""),
        cookbook_name=(cookbook or {}).get("name", ""),
    )

    if wants_json_response():
        return jsonify(with_openai_usage_dashboard({
            "ok": True,
            "success": True,
            "menu_id": menu_detail.get("menu", {}).get("id", ""),
            "preview_url": url_for("menu_bp.menu_import_preview_get_route", menu_id=menu_detail.get("menu", {}).get("id", "")),
            "schedule_suggestions": schedule_proposals(menu_detail),
            "schedule_review_url": url_for("menu_bp.menus_page", detectMenu="menu:"+menu_detail["menu"]["id"],
                                           scheduleBook=menu_detail["menu"].get("cookbook_id", "")),
            "menu": menu_detail,
            "fact_result": fact_result,
        }))

    return render_menu_preview(menu_detail, fact_result=fact_result)


@menu_bp.route("/menu-import/preview/<menu_id>", methods=["GET"])
def menu_import_preview_get_route(menu_id):
    account_response = require_account_for_import(wants_json=False)
    if account_response:
        return account_response

    menu_detail = get_menu(menu_id)
    if not menu_detail:
        abort(404)

    return render_menu_preview(menu_detail)


@menu_bp.route("/menu-import/generate", methods=["POST"])
def menu_import_generate_route():
    account_response = require_account_for_import(wants_json=wants_json_response())
    if account_response:
        return account_response
    admin_response = require_admin_for_menu_import(wants_json=wants_json_response())
    if admin_response:
        return admin_response

    data = request.get_json(silent=True) if request.is_json else None
    data = data if isinstance(data, dict) else {}
    menu_id = str(data.get("menu_id") or request.form.get("menu_id") or "").strip()
    item_ids = data.get("menu_item_ids") if isinstance(data.get("menu_item_ids"), list) else request.form.getlist("menu_item_ids")
    item_ids = [str(item_id).strip() for item_id in item_ids if str(item_id).strip()]
    menu_detail = get_menu(menu_id)

    if not menu_detail:
        return jsonify({"ok": False, "error": "Menu was not found."}), 404

    if not item_ids:
        if wants_json_response():
            return jsonify({"ok": False, "error": "Select at least one menu item."}), 400
        return render_menu_preview(
            menu_detail,
            validation_message="Select at least one menu item.",
            status_code=400,
        )

    sections = selected_items_as_sections(menu_id, item_ids, detail=menu_detail)
    if not sections:
        if wants_json_response():
            return jsonify({"ok": False, "error": "Selected menu items were not found."}), 400
        return render_menu_preview(
            menu_detail,
            validation_message="Selected menu items were not found.",
            status_code=400,
        )

    menu = menu_detail.get("menu", {})
    from PushShoppingList.routes.job_routes import create_and_enqueue
    cookbook = selected_cookbook_from_menu(menu_detail) or {}
    response, status = create_and_enqueue("menu-import", {
        "urls": [menu.get("source_url") or f"menu://{menu_id}"],
        "selected_menu_id": menu_id, "menu_item_ids": item_ids,
        "extraction_mode": "menu_extract", "import_origin": "menus",
        "cookbook_id": cookbook.get("id", ""), "cookbook_name": cookbook.get("name", ""),
        "auto_generate_recipes": True,
    }, total_items=sum(len(section["items"]) for section in sections))
    if wants_json_response():
        return response, status
    if status != 202:
        return render_menu_preview(menu_detail, validation_message=response.get_json().get("error")
                                   or "Could not start the menu import.", status_code=status)
    flash("Menu import started. Follow progress in the notification bell.")
    return redirect("/#importPage")


@menu_bp.route("/menu-import/status/<job_id>", methods=["GET"])
def menu_import_status_route(job_id):
    progress = load_progress()
    if not progress or str(progress.get("job_id") or "") != str(job_id or ""):
        return jsonify({
            "ok": False,
            "error": "Import status not found.",
        }), 404

    return jsonify({
        "ok": True,
        "job_id": str(progress.get("job_id") or ""),
        "progress": progress,
    })


@menu_bp.route("/menu-import/recipe/<recipe_id>/estimate", methods=["POST"])
def menu_import_recipe_estimate_route(recipe_id):
    account_response = require_account_for_import(wants_json=True)
    if account_response:
        return account_response

    data = request.get_json(silent=True) or {}
    recipe_url = str(data.get("recipe_url") or data.get("url") or request.form.get("recipe_url") or "").strip()
    if not recipe_url:
        return jsonify({"ok": False, "error": "Recipe URL is required.", "recipe_id": recipe_id}), 400

    result = ensure_menu_recipe_serving_basis_estimate(recipe_url, {})
    status = 200 if result.get("ok") else 400
    return jsonify(with_openai_usage_dashboard(result)), status


@menu_bp.route("/cookbooks/menu-builder", methods=["GET"])
def selected_cookbook_menu_builder_route():
    account_response = require_account_for_import(wants_json=False)
    if account_response:
        return account_response

    cookbook_id = str(request.args.get("cookbook_id") or "").strip()
    if not cookbook_id:
        return render_cookbook_menu_builder()
    return redirect(url_for("menu_bp.cookbook_menu_builder_route", cookbook_id=cookbook_id))


@menu_bp.route("/cookbooks/<cookbook_id>/menu-builder", methods=["GET"])
def cookbook_menu_builder_route(cookbook_id):
    account_response = require_account_for_import(wants_json=False)
    if account_response:
        return account_response
    return render_cookbook_menu_builder(cookbook_id)


@menu_bp.route("/cookbooks/<cookbook_id>/menu-builder/create", methods=["POST"])
def create_cookbook_menu_builder_route(cookbook_id):
    account_response = require_account_for_import(wants_json=wants_json_response())
    if account_response:
        return account_response

    cookbook = resolve_cookbook_destination(cookbook_id, "", create_missing=False)
    if not cookbook:
        abort(404)

    cookbook = prepared_cookbook_for_menu_builder(cookbook)
    options = cookbook_builder_options_from_form(cookbook)
    selected_recipe_urls = request.form.getlist("recipe_urls")
    selected_category_names = request.form.getlist("category_names")

    try:
        result = create_menu_from_cookbook(
            cookbook,
            options=options,
            selected_recipe_urls=selected_recipe_urls,
            selected_category_names=selected_category_names,
        )
    except Exception as exc:
        if wants_json_response():
            return jsonify({"ok": False, "success": False, "error": str(exc)}), 400
        return render_cookbook_menu_builder(
            cookbook_id,
            error=str(exc),
            status_code=400,
        )

    if wants_json_response():
        return jsonify(result)

    return redirect(url_for("menu_bp.menu_view_route", menu_id=result.get("menu_id", "")))


@menu_bp.route("/menus/custom-builder", methods=["GET", "POST"])
def custom_menu_builder_route():
    account_response = require_account_for_import(wants_json=wants_json_response())
    if account_response:
        return account_response

    if request.method == "GET":
        return redirect(url_for("menu_bp.selected_cookbook_menu_builder_route",
                                cookbook_id=request.args.get("cookbook_id")))

    cookbook = selected_import_cookbook_from_form(request.form)
    options = {
        "restaurant_name": request.form.get("restaurant_name", ""),
        "cuisine_type": request.form.get("cuisine_type", ""),
        "theme": request.form.get("theme", ""),
        "price_level": request.form.get("price_level", "casual"),
        "section_count": request.form.get("section_count", "4"),
        "items_per_section": request.form.get("items_per_section", "6"),
        "include_descriptions": request.form.get("include_descriptions") == "1",
        "include_prices": request.form.get("include_prices") == "1",
        "include_dietary_tags": request.form.get("include_dietary_tags") == "1",
        "include_spicy_indicators": request.form.get("include_spicy_indicators") == "1",
        "notes": request.form.get("notes", ""),
    }

    try:
        result = generate_custom_menu(
            options,
            cookbook_id=(cookbook or {}).get("id", ""),
            cookbook_name=(cookbook or {}).get("name", ""),
        )
    except Exception as exc:
        if wants_json_response():
            return jsonify({"ok": False, "success": False, "error": str(exc)}), 400
        return render_cookbook_menu_builder((cookbook or {}).get("id", ""), error=str(exc), status_code=400)

    if wants_json_response():
        return jsonify(with_openai_usage_dashboard(result))

    return redirect(url_for("menu_bp.menu_view_route", menu_id=result.get("menu_id", "")))


def private_menu_response(content):
    response = current_app.make_response(content)
    response.cache_control.private = True
    response.cache_control.no_store = True
    return response


@menu_bp.get("/menus")
def menus_page():
    account_response = require_account_for_import(wants_json=False)
    if account_response:
        return account_response
    return private_menu_response(render_template("menus/library.html", **menu_template_context()))


@menu_bp.route("/api/menu-monitor", methods=["GET","POST"])
def menu_monitor():
    from PushShoppingList.services import menu_monitor_service, menu_version_service
    viewer = active_user_id()
    if not viewer or request.args.getlist("viewer_user_id") != [viewer]:
        return private_menu_response((jsonify(error="Sign in again to monitor menus."),403))
    if request.method == "POST":
        if not request.is_json or request.headers.get("X-Requested-With") != "fetch":
            return private_menu_response((jsonify(error="Reopen the menu library."),403))
        data = request.get_json(silent=True)
    else:
        data = dict(key=request.args.get("key"))
    try:
        return private_menu_response(jsonify(menu_monitor_service.manage(data)))
    except menu_version_service.Changed as exc:
        return private_menu_response((jsonify(error=str(exc)),409))
    except LookupError:
        return private_menu_response((jsonify(error="Menu unavailable. Refresh the library."),404))
    except ValueError as exc:
        return private_menu_response((jsonify(error=str(exc)),400))
    except (OSError, TimeoutError):
        return private_menu_response((jsonify(error="Could not save the check. Refresh and try again."),503))


@menu_bp.get("/api/menu-library")
def menu_library_route():
    account_response = require_account_for_import(wants_json=True)
    if account_response:
        return account_response
    return private_menu_response(jsonify(menus=library_projection()))


@menu_bp.get("/menus/exported-pdfs")
def exported_pdfs_page():
    auth = require_account_for_import(wants_json=False)
    if auth:
        return auth
    viewer = active_user_id()
    save_url = url_for("menu_bp.save_merged_pdf", viewer_user_id=viewer) if viewer else None
    rename_url = url_for("menu_bp.rename_exported_pdf", viewer_user_id=viewer) if viewer else None
    history_url = url_for("menu_bp.pdf_rename_history", viewer_user_id=viewer) if viewer else None
    return private_menu_response(render_template(
        "menus/exports.html", **menu_template_context(save_merge_url=save_url, rename_exports_url=rename_url,
                                                       rename_history_url=history_url)))


@menu_bp.get("/api/menu-exports")
def menu_exports():
    auth = require_account_for_import(wants_json=True)
    if auth:
        return auth
    return private_menu_response(jsonify(export_library()))


@menu_bp.post("/api/menu-exports")
def save_merged_pdf():
    auth = require_account_for_import(wants_json=True)
    if auth:
        return auth
    viewer = active_user_id()
    if not viewer or request.args.getlist("viewer_user_id") != [viewer]:
        abort(403)
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Enter a name and select at least two PDFs."), 400
    try:
        row, pages = save_merged_export(data.get("name"), data.get("sources"))
    except ExportConflict as exc:
        return private_menu_response((jsonify(error=str(exc)), 409))
    except ValueError as exc:
        return private_menu_response((jsonify(error=str(exc)), 400))
    except Exception:
        current_app.logger.exception("Could not save a merged menu PDF")
        return private_menu_response((jsonify(error="Couldn’t save the merged PDF. Please try again."), 503))
    return private_menu_response((jsonify(ok=True, export=row, pages=pages), 201))


@menu_bp.patch("/api/menu-exports")
@menu_bp.patch("/api/menu-exports/<export_id>")
def rename_exported_pdf(export_id=None):
    auth = require_account_for_import(wants_json=True)
    if auth:
        return auth
    viewer = active_user_id()
    if not viewer or request.args.getlist("viewer_user_id") != [viewer]:
        abort(403)
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or (export_id and not isinstance(data.get("revision"), str)):
        return private_menu_response((jsonify(error="Choose the PDFs you want to rename."), 400))
    try:
        if export_id is None:
            result = rename_exports(data.get("name"), data.get("sources"), data.get("start", 1))
            return private_menu_response(jsonify(ok=True, **result))
        result = rename_export(export_id, data["revision"], data.get("name"))
    except LookupError as exc:
        return private_menu_response((jsonify(error=str(exc)), 404))
    except ExportConflict as exc:
        return private_menu_response((jsonify(error=str(exc)), 409))
    except ValueError as exc:
        return private_menu_response((jsonify(error=str(exc)), 400))
    except Exception:
        current_app.logger.exception("Could not rename menu PDFs")
        return private_menu_response((jsonify(error="Couldn’t save the new names. Please try again."), 503))
    return private_menu_response(jsonify(ok=True, **result))


@menu_bp.get("/api/menu-exports/rename-history")
def pdf_rename_history():
    auth = require_account_for_import(wants_json=True)
    if auth:
        return auth
    viewer = active_user_id()
    if not viewer or request.args.getlist("viewer_user_id") != [viewer]:
        abort(403)
    return private_menu_response(jsonify(rename_history()))


@menu_bp.post("/api/menu-exports/<any(undo,redo):action>-rename")
def restore_pdf_names(action):
    auth = require_account_for_import(wants_json=True)
    if auth:
        return auth
    viewer = active_user_id()
    if not viewer or request.args.getlist("viewer_user_id") != [viewer]:
        abort(403)
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("id"), str) or not data["id"]:
        return private_menu_response((jsonify(error=f"Choose the bulk rename to {action}."), 400))
    try:
        result = restore_export_names(data["id"], action, data.get("through"))
    except (ExportConflict, LookupError) as exc:
        return private_menu_response((jsonify(error=str(exc)), 409))
    except Exception:
        current_app.logger.exception("Could not %s the last bulk PDF rename", action)
        return private_menu_response((jsonify(error="Couldn’t restore the PDF names. Please try again."), 503))
    return private_menu_response(jsonify(ok=True, **result))


@menu_bp.delete("/api/menu-exports/<export_id>")
def delete_exported_pdf(export_id):
    auth = require_account_for_import(wants_json=True)
    if auth:
        return auth
    viewer = active_user_id()
    if not viewer or request.args.getlist("viewer_user_id") != [viewer]:
        abort(403)
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.get("confirmed") is not True or not isinstance(data.get("revision"), str):
        return jsonify(error="Confirm the PDF you want to delete."), 400
    try:
        result = delete_export(export_id, data["revision"])
    except LookupError as exc:
        return jsonify(error=str(exc)), 404
    except ValueError as exc:
        return jsonify(error=str(exc)), 409
    except Exception:
        current_app.logger.exception("Could not delete a menu PDF")
        return jsonify(error="Couldn’t delete the PDF. Close any open copies and try again."), 503
    return private_menu_response(jsonify(ok=True, **result))


@menu_bp.get("/menus/exported-pdfs/<export_id>")
def exported_pdf(export_id):
    auth = require_account_for_import(wants_json=False)
    if auth:
        return auth
    detail = find_export(export_id, include_name=True)
    if not detail:
        abort(404)
    log = detail["pdf_logs"][0]
    if log.get("local_pdf_path"):
        source = Path(log["local_pdf_path"])
    else:
        key = log["cloudflare_pdf_path"]
        result = r2.read_pdf_object_bytes(key, max_bytes=MAX_PDF_BYTES + 1)
        data = result.get("bytes", b"")
        if not result.get("ok") or not data.startswith(b"%PDF-") or len(data) > MAX_PDF_BYTES:
            abort(404)
        source = BytesIO(data)
    response = send_file(source, mimetype="application/pdf", download_name=log["download_name"],
                         as_attachment=request.args.get("download") == "1", max_age=0)
    response.headers["X-Content-Type-Options"] = "nosniff"
    return private_menu_response(response)


@menu_bp.get("/api/menu-exports/<export_id>/thumbnail")
def exported_pdf_preview(export_id):
    auth = require_account_for_import(wants_json=True)
    if auth:
        return auth
    return menu_preview_response(find_export(export_id))


@menu_bp.get("/api/menus/<menu_id>/thumbnail")
def menu_thumbnail(menu_id):
    auth = require_account_for_import(wants_json=True)
    if auth:
        return auth
    return menu_preview_response(get_menu(menu_id))


def menu_preview_response(detail):
    if not detail:
        abort(404)
    if "page" in request.args:
        page = request.args.get("page", type=int)
        if not page or page < 1:
            abort(400)
        try:
            result = preview_pages(detail, request.args.get("v"), request.args.get("document", ""),
                                   page, strip=request.args.get("strip") == "1")
        except IndexError:
            abort(404)
        except LookupError:
            return private_menu_response((jsonify(error="Menu changed. Reopen the preview."), 409))
        except Exception:
            current_app.logger.exception("Unable to prepare a menu page")
            return private_menu_response((jsonify(error="Could not load this page."), 503))
        return private_menu_response(jsonify(result))
    try:
        preview = first_page(detail)
    except OSError:
        preview = None
    return private_menu_response(jsonify(preview=preview))


@menu_bp.get("/api/menus/<menu_id>/compare")
def menu_comparison(menu_id):
    from PushShoppingList.services.menu_comparison_service import compare
    from PushShoppingList.services.menu_version_service import resolve

    auth = require_account_for_import(wants_json=True)
    if auth:
        return auth
    store = load_menu_store()
    left = resolve(store, menu_id)
    right = resolve(store, request.args.get("other", ""))
    if not left or not right:
        abort(404)
    if left["menu"]["id"] == right["menu"]["id"]:
        abort(400)
    try:
        result = compare(left, right, (request.args.get("v"), request.args.get("other_v")),
                         (request.args.get("document", ""), request.args.get("other_document", "")))
    except LookupError:
        return private_menu_response((jsonify(error="Menu changed. Reopen the preview."), 409))
    except Exception:
        current_app.logger.exception("Could not compare menu versions")
        return private_menu_response((jsonify(error="Could not compare these menus."), 503))
    result["immutable"] = [bool(d["menu"].get("history_owner")) for d in (left, right)]
    result["merge"] = url_for("menu_bp.menu_merge", menu_id=menu_id, viewer_user_id=active_user_id())
    return private_menu_response(jsonify(result))


@menu_bp.get("/api/menus/<menu_id>/versions/<key>/preview")
def revision_preview(menu_id, key):
    from PushShoppingList.services.menu_version_service import resolve

    auth = require_account_for_import(wants_json=True)
    if auth:
        return auth
    detail = resolve(load_menu_store(), key, menu_id)
    if not detail or detail["menu"].get("history_owner") != menu_id:
        abort(404)
    if request.args.get("draft") == "1":
        draft = studio.saved_draft(detail) if detail["menu"].get("studio") else None
        return private_menu_response(jsonify(draft=draft))
    return menu_preview_response(detail)


@menu_bp.route("/api/menus/<menu_id>/versions", methods=["GET", "POST"])
def menu_versions(menu_id):
    from PushShoppingList.services import menu_version_service as versions

    auth = require_account_for_import(wants_json=True)
    if auth:
        return auth
    if request.args.getlist("viewer_user_id") != [active_user_id()]:
        abort(403)
    try:
        if request.method == "POST":
            if request.headers.get("X-Requested-With") != "fetch":
                abort(403)
            data = request.get_json(silent=True)
            if not isinstance(data, dict) or not isinstance(data.get("key"), str):
                abort(400)
            result = versions.update(menu_id, data)
        elif request.args.get("key"):
            result = versions.dishes(menu_id, request.args["key"], request.args.get("dish", type=int))
        else:
            result = versions.timeline(menu_id)
        return private_menu_response(jsonify(result))
    except versions.Changed as exc:
        return private_menu_response((jsonify(error=str(exc)), 409))
    except LookupError:
        return private_menu_response((jsonify(error="This menu or revision is unavailable."), 404))
    except ValueError as exc:
        return private_menu_response((jsonify(error=str(exc)), 400))


@menu_bp.post("/api/menus/<menu_id>/merge")
def menu_merge(menu_id):
    from PushShoppingList.services.menu_merge_service import StaleComparison, merge

    auth = require_account_for_import(wants_json=True)
    if auth:
        return auth
    if request.args.getlist("viewer_user_id") != [active_user_id()] or request.headers.get("X-Requested-With") != "fetch":
        abort(403)
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("other"), str):
        abort(400)
    try:
        result = merge(menu_id, data)
        book = result.pop("cookbook")
        result["studio"] = url_for("menu_bp.cookbook_menu_builder_route", cookbook_id=book, menu=result.get("id"))
        if result.get("backup"):
            result["backupUrl"] = url_for("menu_bp.cookbook_menu_builder_route",
                                          cookbook_id=book, menu=result["backup"])
        return private_menu_response(jsonify(result))
    except (StaleComparison, LookupError) as exc:
        return private_menu_response((jsonify(error=str(exc)), 409))
    except ValueError as exc:
        return private_menu_response((jsonify(error=str(exc)), 400))
    except Exception:
        current_app.logger.exception("Could not merge menu versions")
        return private_menu_response((jsonify(error="Could not finish the merge. Check the library before retrying."), 500))


@menu_bp.patch("/api/menus/<menu_id>/version-name")
def menu_version_name(menu_id):
    auth = require_account_for_import(wants_json=True)
    if auth:
        return auth
    if request.args.getlist("viewer_user_id") != [active_user_id()]:
        abort(403)
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("name"), str) or len(data["name"]) > 80:
        return jsonify(error="Enter a version name of up to 80 characters."), 400
    if not rename_menu_version(menu_id, data["name"]):
        abort(404)
    return private_menu_response(jsonify(ok=True))


@menu_bp.delete("/api/menus/<menu_id>")
def delete_menu_route(menu_id):
    auth = require_account_for_import(wants_json=True)
    if auth:
        return auth
    viewer = active_user_id()
    if not viewer or request.args.getlist("viewer_user_id") != [viewer]:
        abort(403)
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.get("confirmed") is not True or not isinstance(data.get("revision"), str):
        return jsonify(error="Confirm the menu you want to delete."), 400
    try:
        delete_saved_menu(menu_id, data["revision"])
    except LookupError as exc:
        return jsonify(error=str(exc)), 404
    except ValueError as exc:
        return jsonify(error=str(exc)), 409
    return private_menu_response(jsonify(ok=True))


@menu_bp.get("/api/menu-history")
def menu_history_route():
    account_response = require_account_for_import(wants_json=True)
    if account_response:
        return account_response
    menu_id = request.args.get("menu_id")
    if menu_id:
        payload = load_menu_store()
        if not find_menu(payload, menu_id):
            abort(404)
        logs = pdf_logs_for_menu(payload, menu_id)
    else:
        logs = menu_pdf_logs_for_cookbook(request.args.get("cookbook_id", ""))
    user = current_public_user() or {}
    rows = []
    for log in logs:
        mid, lid = log.get("menu_id"), log.get("id")
        if not mid or not lid:
            continue
        actions = {action: url_for(f"menu_bp.{action}_menu_pdf_log_route", menu_id=mid, log_id=lid)
                   for action in ("regenerate", "reupload", "delete")}
        if log.get("local_pdf_path"):
            actions["view"] = url_for("menu_bp.view_menu_pdf_route", menu_id=mid, log_id=lid)
        rows.append({
            **{k: log.get(k) for k in ("generated_at", "menu_title", "restaurant_name", "source_type",
                                      "pdf_title", "status", "file_size_bytes", "page_count",
                                      "generated_by_model", "cloudflare_pdf_path")},
            "local": log.get("local_pdf_path") if user.get("is_admin") else "",
            "cloud": external_url(log.get("cloudflare_pdf_url")),
            "menu": url_for("menu_bp.menu_view_route", menu_id=mid), "actions": actions,
        })
    return private_menu_response(jsonify(logs=rows))


def render_menu_browser(detail, *, from_book=False):
    if not detail:
        abort(404)
    if request.args.get("view") == "recipe-links":
        viewer = (current_public_user() or {}).get("user_id") or ""
        if request.args.getlist("viewer_user_id") != [viewer]:
            abort(403)
        return private_menu_response(jsonify(links=menu_recipe_links(detail)))
    return private_menu_response(render_template(
        "menus/menu_view.html",
        **menu_template_context(menu_detail=detail, sections=item_projection(detail), from_book=from_book),
    ))


@menu_bp.get("/menus/from-cookbook/<cookbook_id>")
def cookbook_dishes_route(cookbook_id):
    account_response = require_account_for_import(wants_json=False)
    if account_response:
        return account_response
    return render_menu_browser(cookbook_menu_detail(cookbook_id), from_book=True)


@menu_bp.route("/menus/<menu_id>", methods=["GET"])
def menu_view_route(menu_id):
    account_response = require_account_for_import(wants_json=False)
    if account_response:
        return account_response

    return render_menu_browser(get_menu(menu_id))


@menu_bp.route("/menus/<menu_id>/order-by-menu-section", methods=["POST"])
def menu_order_by_menu_section_route(menu_id):
    account_response = require_account_for_import(wants_json=wants_json_response())
    if account_response:
        return account_response

    menu_detail = get_menu(menu_id)
    if not menu_detail:
        abort(404)

    cookbook = selected_cookbook_from_menu(menu_detail)
    if not cookbook or not cookbook.get("recipes"):
        message = "This menu needs a cookbook with saved recipes before it can be ordered by menu section."
        if wants_json_response():
            return jsonify({"ok": False, "success": False, "error": message}), 400
        flash(message, "error")
        return redirect(url_for("menu_bp.menu_view_route", menu_id=menu_id))

    try:
        updated = order_menu_by_cookbook_menu_section(menu_detail, cookbook)
    except ValueError as exc:
        if wants_json_response():
            return jsonify({"ok": False, "success": False, "error": str(exc)}), 400
        flash(str(exc), "error")
        return redirect(url_for("menu_bp.menu_view_route", menu_id=menu_id))

    if wants_json_response():
        return jsonify({"ok": True, "success": True, "menu": updated})

    flash("Menu ordered by saved menu sections.", "success")
    return redirect(url_for("menu_bp.menu_view_route", menu_id=menu_id))


@menu_bp.route("/menus/<menu_id>/edit", methods=["GET", "POST"])
def menu_edit_route(menu_id):
    account_response = require_account_for_import(wants_json=wants_json_response())
    if account_response:
        return account_response

    payload = load_menu_store()
    menu = find_menu(payload, menu_id)
    if not menu:
        abort(404)

    if menu.get("studio"):
        return redirect(url_for("menu_bp.cookbook_menu_builder_route", cookbook_id=menu["cookbook_id"], menu=menu_id))
    if request.method == "GET":
        menu_detail = {"menu": menu, "restaurant": restaurant_for(payload, menu.get("restaurant_id"))}
        return render_template(
            "menus/menu_edit.html",
            **menu_template_context(menu_detail=menu_detail, error=""),
        )

    updated = update_menu_fields(
        menu_id,
        {
            "menu_title": request.form.get("menu_title", ""),
            "menu_subtitle": request.form.get("menu_subtitle", ""),
            "menu_description": request.form.get("menu_description", ""),
            "menu_theme": request.form.get("menu_theme", ""),
            "menu_style": request.form.get("menu_style", ""),
            "is_public": request.form.get("is_public") == "1",
        },
        {
            "restaurant_name": request.form.get("restaurant_name", ""),
            "restaurant_website_url": request.form.get("restaurant_website_url", ""),
            "phone": request.form.get("phone", ""),
            "full_address": request.form.get("full_address", ""),
            "hours_text": request.form.get("hours_text", ""),
            "current_status": request.form.get("current_status", ""),
            "rewards_text": request.form.get("rewards_text", ""),
        },
    )

    if wants_json_response():
        return jsonify({"ok": True, "success": True, "menu": updated})

    return redirect(url_for("menu_bp.menu_view_route", menu_id=menu_id))


def menu_pdf_route_response(result, menu_id):
    if wants_json_response():
        status = 200 if result.get("ok") else 400
        return jsonify(result), status
    if result.get("ok"):
        flash("Menu PDF updated.", "success")
    else:
        flash(result.get("error") or "Unable to update menu PDF.", "error")
    return redirect(url_for("menu_bp.menu_view_route", menu_id=menu_id))


@menu_bp.route("/menus/<menu_id>/export-pdf", methods=["POST"])
def export_menu_pdf_route(menu_id):
    account_response = require_account_for_import(wants_json=wants_json_response())
    if account_response:
        return account_response
    return menu_pdf_route_response(generate_menu_pdf(menu_id), menu_id)


@menu_bp.route("/menus/<menu_id>/upload-pdf", methods=["POST"])
def upload_menu_pdf_route(menu_id):
    account_response = require_account_for_import(wants_json=wants_json_response())
    if account_response:
        return account_response
    return menu_pdf_route_response(upload_menu_pdf(menu_id, log_id=request.form.get("pdf_log_id", "")), menu_id)


@menu_bp.route("/menus/<menu_id>/export-upload-pdf", methods=["POST"])
def export_upload_menu_pdf_route(menu_id):
    account_response = require_account_for_import(wants_json=wants_json_response())
    if account_response:
        return account_response
    return menu_pdf_route_response(export_upload_menu_pdf(menu_id), menu_id)


@menu_bp.route("/menus/<menu_id>/pdf/<log_id>", methods=["GET"])
def view_menu_pdf_route(menu_id, log_id):
    account_response = require_account_for_import(wants_json=False)
    if account_response:
        return account_response

    menu_detail = get_menu(menu_id)
    log = next((row for row in menu_detail.get("pdf_logs", []) if row.get("id") == log_id), None)
    if not log:
        abort(404)
    pdf_path = Path(str(log.get("local_pdf_path") or ""))
    if not pdf_path.exists():
        abort(404)
    return send_file(
        pdf_path,
        mimetype="application/pdf",
        as_attachment=False,
        download_name=pdf_path.name,
        max_age=0,
    )


@menu_bp.route("/menus/<menu_id>/pdf-log/<log_id>/delete", methods=["POST"])
def delete_menu_pdf_log_route(menu_id, log_id):
    account_response = require_account_for_import(wants_json=wants_json_response())
    if account_response:
        return account_response

    deleted = delete_menu_pdf_log(log_id)
    if wants_json_response():
        return jsonify({"ok": deleted, "success": deleted})
    return redirect(url_for("menu_bp.menu_view_route", menu_id=menu_id))


@menu_bp.route("/menus/<menu_id>/pdf-log/<log_id>/regenerate", methods=["POST"])
def regenerate_menu_pdf_log_route(menu_id, log_id):
    account_response = require_account_for_import(wants_json=wants_json_response())
    if account_response:
        return account_response
    return menu_pdf_route_response(generate_menu_pdf(menu_id), menu_id)


@menu_bp.route("/menus/<menu_id>/pdf-log/<log_id>/reupload", methods=["POST"])
def reupload_menu_pdf_log_route(menu_id, log_id):
    account_response = require_account_for_import(wants_json=wants_json_response())
    if account_response:
        return account_response
    return menu_pdf_route_response(upload_menu_pdf(menu_id, log_id=log_id), menu_id)


@menu_bp.route("/cookbooks/<cookbook_id>/menu-pdf-log", methods=["GET"])
def cookbook_menu_pdf_log_route(cookbook_id):
    account_response = require_account_for_import(wants_json=False)
    if account_response:
        return account_response
    return render_template(
        "menus/cookbook_menu_pdf_log_page.html",
        **menu_template_context(
            cookbook_id=cookbook_id,
        ),
    )
