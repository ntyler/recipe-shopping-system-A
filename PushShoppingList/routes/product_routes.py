from flask import Blueprint
from flask import jsonify
from flask import redirect
from flask import request

from PushShoppingList.services.food_rules_service import annotate_product_food_rules
from PushShoppingList.services.food_rules_service import load_food_rules
from PushShoppingList.services.food_rules_service import shopping_rules
from PushShoppingList.services.dietary_preferences import preview_dietary_rules
from PushShoppingList.services.dietary_organizer import organize_rules
from PushShoppingList.services.food_profiles_service import save_settings, ProfileError, RulesUnavailable
from PushShoppingList.services.home_address_service import load_home_address
from PushShoppingList.services.home_address_service import save_home_address
from PushShoppingList.services.product_selection_service import clear_product_choices
from PushShoppingList.services.product_selection_service import grab_best_products
from PushShoppingList.services.product_selection_service import load_product_progress
from PushShoppingList.services.product_selection_service import normalize_item_key
from PushShoppingList.services.product_selection_service import product_choice_for_item
from PushShoppingList.services.product_selection_service import product_choices_by_item
from PushShoppingList.services.product_selection_service import product_prompt_for_item
from PushShoppingList.services.product_selection_service import select_product_choice
from PushShoppingList.services.openai_usage_service import openai_usage_dashboard_for_user
from PushShoppingList.services.rules_display_service import save_home_store_rule_text
from PushShoppingList.services.rules_display_service import save_rules_display_section
from PushShoppingList.services.store_settings_service import save_enabled_stores
from PushShoppingList.services.user_account_service import current_user
from PushShoppingList.scripts.aldi import run_test_grab_aldi
from PushShoppingList.scripts.test_grab_aldi_eggs import select_test_grab_product
from PushShoppingList.scripts.test_grab_aldi_eggs import test_grab_choice_from_result
from PushShoppingList.scripts.test_grab_aldi_eggs import test_grab_products

product_bp = Blueprint("product_bp", __name__)


@product_bp.route("/api/shopping/workspace", methods=["GET", "POST"])
def shopping_workspace():
    from PushShoppingList.services import shopping_workspace as shopping, user_management_service as management
    from PushShoppingList.services.storage_service import active_user_id
    uid = active_user_id()
    if not uid or request.args.get("viewer_user_id") != uid:
        return jsonify(ok=False, error="Please reopen your account."), 403
    body = None
    if request.method == "POST":
        if not management.valid_token(request.headers.get("X-CSRF-Token")):
            return jsonify(ok=False, error="Refresh this page before trying again."), 403
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify(ok=False, error="Invalid shopping action."), 400
    try:
        view = request.args.get("view") if body is None else ""
        if body and body.get("action") in ("price_index", "price_review", "price_apply", "price_refresh"):
            from PushShoppingList.services import price_comparison
            data = price_comparison.execute(body, uid)
        elif body and body.get("action") == "purchase_history":
            from PushShoppingList.services import purchase_history
            from PushShoppingList.routes.pantry_routes import pantry_local_day
            data = purchase_history.execute(body, uid, pantry_local_day())
        elif body and body.get("action") in ("recipe_unlink_preview", "recipe_unlink"):
            from PushShoppingList.services.shopping_unlink import execute
            data = execute(body, uid)
        elif body and body.get("action") in ("recipe_link_preview", "recipe_link_add"):
            from PushShoppingList.services.shopping_link_repair import recipe_link
            data = recipe_link(body, uid)
        elif body and body.get("action") in ("selection_index", "selection_review", "selection_apply",
                                              "repair_index", "repair_apply"):
            from PushShoppingList.services.shopping_selection import execute
            data = execute(body, uid)
        elif body and body.get("action") in ("recipe_remove_review", "recipe_remove_apply", "recipe_servings",
                                             "recipe_ingredient"):
            from PushShoppingList.services.shopping_selection import edit_recipe
            data = edit_recipe(body, uid)
        elif body and body.get("action") == "preview_items":
            # Stateless parsing only. Commit rechecks list, revision and duplicates.
            from PushShoppingList.services.shopping_editor import preview_items
            data = preview_items(body)
        elif view == "addresses" or body and body.get("action") == "address":
            from PushShoppingList.services import home_address_service as addresses
            if body:
                if not isinstance(body.get("id"), str) or not addresses.use_saved_home_address(body["id"]):
                    return jsonify(ok=False, error="This saved address is unavailable."), 404
            data = dict(home_address=addresses.load_home_address(), home_address_history=addresses.load_home_address_history())
        elif view == "history" or body and body.get("action") == "purchase_budget":
            from PushShoppingList.services import grocery_budgets, purchase_history, purchase_spending
            from PushShoppingList.routes.pantry_routes import pantry_local_day
            today = pantry_local_day()
            if body:
                data = dict(budgets=grocery_budgets.save(body, today))
            else:
                groups = purchase_history.for_display()
                data = dict(history=groups, budgets=grocery_budgets.snapshot(today),
                            spending=purchase_spending.records(groups))
        elif body and body.get("action") == "purchase_receipt_link":
            from PushShoppingList.services import purchase_history
            data = purchase_history.set_receipt_link(body)
        elif view == "recipes":
            data = dict(recipes=shopping.recipes())
        else:
            cart = request.args.get("view") == "cart"
            comparison = {} if cart else None
            data = shopping.workspace(body, include_amounts=cart, comparison=comparison)
            # Only the open drawer needs recipe quantities. Resolve them outside
            # the workspace locks and keep routine header refreshes inexpensive.
            if cart and data.get("active") == "current":
                shopping.hydrate_cart(data)
            elif cart:
                from PushShoppingList.services.shopping_recipe_integrity import saved_checks
                active = data["active"]
                warnings = saved_checks([comparison["lists"][active]]).get(active)
                if warnings:
                    data["recipe_checks"] = warnings
            if cart and data.get("rows"):
                from PushShoppingList.services.pantry_balance import reconcile, cart_rows
                display_rows = cart_rows(data)
                reconcile(display_rows, data["active"])
                from PushShoppingList.services.price_comparison import attach_picks
                attach_picks(data, display_rows, comparison)
                data["balances"] = [row.pop("pantry") for row in display_rows]
    except shopping.Changed as error:
        return jsonify(ok=False, error=str(error)), 409
    except ValueError as error:
        return jsonify(ok=False, error=str(error)), 400
    return jsonify(ok=True, csrf=management.csrf_token(), viewer=uid, **data), 200, {"Cache-Control": "private, no-store"}


@product_bp.post("/api/shopping/estimates")
def shopping_estimates():
    from PushShoppingList.services import shopping_estimates as estimates, user_management_service as management
    from PushShoppingList.services.storage_service import active_user_id
    from PushShoppingList.services.meal_plan_shopping_service import ShoppingPlanError
    from PushShoppingList.services.shopping_workspace import Changed
    uid = active_user_id()
    if not uid or request.args.get("viewer_user_id") != uid or not management.valid_token(request.headers.get("X-CSRF-Token")):
        return jsonify(ok=False, error="Refresh the page to check your account."), 403
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(ok=False, error="Invalid shopping action."), 400
    try:
        data = estimates.handle(uid, body)
    except estimates.InvalidQuantity as error:
        return jsonify(ok=False, error=str(error), quantity_id=error.quantity_id), 400
    except Changed as error:
        return jsonify(ok=False, error=str(error)), 409
    except ShoppingPlanError as error:
        return jsonify(ok=False, error=str(error)), error.status
    except ValueError as error:
        return jsonify(ok=False, error=str(error)), 400
    return jsonify(ok=True, viewer=uid, list=body["list"], **data), 200, {"Cache-Control": "private, no-store"}


@product_bp.route("/api/personal-profiles", methods=["GET", "POST"])
def personal_profiles():
    from PushShoppingList.services import personal_profiles as people
    from PushShoppingList.services.storage_service import active_user_id
    from PushShoppingList.services.meal_plan_shopping_service import list_shopping_plans
    if not active_user_id() or request.args.get("viewer_user_id", active_user_id()) != active_user_id():
        return jsonify(ok=False, error="Sign in to manage personal profiles."), 403
    try:
        if request.method == "POST":
            from PushShoppingList.services import ingredient_assessment_jobs as assessments
            before = assessments.active_keys()
            result = people.handle(request.get_json(silent=True))
            if result.get("saved"):
                assessments.on_rules_changed(before)
        elif request.args.get("lists"):
            result = {"plans": list_shopping_plans()}
        else:
            workspace = people.Household(people.profiles.read_document())
            result = workspace.snapshot()
            if request.args.get("header"):
                result = {key: result[key] for key in ("revision", "people", "selected", "single", "lists")}
    except ValueError as error:
        return jsonify(ok=False, error=str(error)), getattr(error, "status", 400)
    except (OSError, TimeoutError):
        return jsonify(ok=False, error="Profile storage is unavailable. Reload before trying again."), 503
    response = jsonify(ok=True, **result)
    response.headers["Cache-Control"] = "private, no-store"
    return response


def with_openai_usage_dashboard(result):
    if not isinstance(result, dict):
        return result

    return {
        **result,
        "openai_usage_dashboard": openai_usage_dashboard_for_user(current_user()),
    }


@product_bp.route("/api/products")
def api_products():
    products = []
    annotated_products = [
        annotate_product_food_rules(product)
        for product in products
    ]

    return jsonify({
        "food_rules": shopping_rules(),
        "products": annotated_products,
    })


@product_bp.route("/api/food_rules")
def api_food_rules_route():
    return jsonify({
        "ok": True,
        "food_rules": load_food_rules(),
    })


@product_bp.route("/api/food_rules", methods=["POST"])
def api_save_food_rules_route():
    data = request.get_json(silent=True) or {}
    incoming = data.get("food_rules", data) if isinstance(data, dict) else None
    if not isinstance(incoming, dict) or not all(isinstance(incoming.get(key), list) for key in ("require", "avoid")):
        return jsonify(ok=False, error="Invalid food rules."), 400
    # Product-facing rules contain only label and terms. Profile metadata is validated separately.
    for section in ("require", "avoid", "review", "prefer"):
        rows = incoming.get(section, [])
        if not isinstance(rows, list):
            return jsonify(ok=False, error="Invalid rule category."), 400
        for row in rows:
            if (not isinstance(row, dict) or not isinstance(row.get("label"), str)
                    or not row["label"].strip() or not isinstance(row.get("terms"), list)
                    or not row["terms"] or not all(isinstance(t, str) and t.strip() for t in row["terms"])):
                return jsonify(ok=False, error="Complete each label and its matching terms."), 400
    edit_person = data.get("edit_person")
    if "edit_person" in data:
        from PushShoppingList.services.storage_service import active_user_id
        if not active_user_id() or data.get("viewer_user_id") != active_user_id():
            return jsonify(ok=False, error="Reload this account before editing rules."), 403
        if not isinstance(edit_person, str) or not edit_person:
            return jsonify(ok=False, error="Choose an active person from your family."), 400
    try:
        from PushShoppingList.services import ingredient_assessment_jobs as assessments
        before = assessments.active_keys()
        rules = save_settings(incoming, data.get("dietary"), data.get("approvals"), edit_person=edit_person)
        assessments.on_rules_changed(before)
    except ProfileError as error:
        return jsonify(ok=False, error=str(error), checks=error.checks), error.status
    except OSError:
        return jsonify(ok=False, error="Couldn’t save the rules. Your draft is still available."), 503

    return jsonify({
        "ok": True,
        "food_rules": rules,
    })


@product_bp.post("/api/food_rules/ingredients")
def check_draft_ingredients():
    """Batch the full editor's unsaved components, including new recipes with no URL."""
    from PushShoppingList.services.recipe_food_review import check_components
    data = request.get_json(silent=True)
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list) or len(items) > 1000 or not all(isinstance(i, dict) for i in items):
        return jsonify(ok=False, error="Choose up to 1000 ingredients."), 400
    try:
        from PushShoppingList.services import food_answers
        with food_answers.for_url(data.get("url"), draft=data.get("draft"), culinary=data.get("culinary")):
            response = jsonify(ok=True, **check_components(items))
    except RulesUnavailable:
        raise
    except (ValueError, TypeError, RecursionError):
        return jsonify(ok=False, error="Check ingredient names and nested choices."), 400
    response.cache_control.no_store = True
    return response


@product_bp.post("/api/food_rules/test")
def test_food_rule_preview():
    """Evaluate a single draft rule against sample text without loading or saving a profile."""
    from PushShoppingList.services.product_food_checks import CATEGORIES, evaluate_product

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(ok=False, error="Enter a rule and sample text."), 400
    key, terms, text = data.get("key"), data.get("terms"), data.get("text")
    if (key not in CATEGORIES or not isinstance(text, str) or not 1 <= len(text.strip()) <= 2000
            or not isinstance(terms, list) or not 1 <= len(terms) <= 100
            or any(not isinstance(t, str) or not 1 <= len(t.strip()) <= 160 for t in terms)):
        return jsonify(ok=False, error="Check the rule type, matching terms and sample length."), 400
    rule = {"label": "Sample", "terms": [t.strip() for t in terms]}
    result = evaluate_product({"ingredients": [text.strip()]}, {key: [rule]})
    check = result["checks"][0]
    response = jsonify(ok=True, outcome=check["outcome"], term=check["term"], source=check["source"])
    response.cache_control.no_store = True
    return response


@product_bp.route("/api/food_rules/organize", methods=["POST"])
def api_organize_food_rules():
    try:
        result, status = organize_rules(request.get_json(silent=True))
    except ProfileError as error:
        result, status = {"ok": False, "error": str(error)}, error.status
    except OSError:
        result, status = {"ok": False, "error": "Could not read your dietary settings. Try again."}, 503
    if result.get("used_ai"):
        result = with_openai_usage_dashboard(result)
    response = jsonify(result)
    response.headers["Cache-Control"] = "no-store"
    return response, status


@product_bp.route("/api/food_rules/suggest", methods=["POST"])
def api_suggest_food_rules_route():
    data = request.get_json(silent=True) or {}
    result, status = preview_dietary_rules(data)
    if result.get("used_ai"):
        result = with_openai_usage_dashboard(result)
    response = jsonify(result)
    response.headers["Cache-Control"] = "no-store"
    return response, status


@product_bp.route("/api/rules_display/home_stores", methods=["POST"])
def api_save_home_store_rules_route():
    data = request.get_json(silent=True) or {}
    if (not isinstance(data, dict) or not isinstance(data.get("address"), dict)
            or not isinstance(data.get("enabled_stores"), list)
            or not all(isinstance(key, str) for key in data["enabled_stores"])):
        return jsonify(ok=False, error="Provide the home address and enabled stores."), 400
    address = data["address"]
    enabled_stores = data["enabled_stores"]
    saved_address = save_home_address({
        "address_label": load_home_address()["label"],
        "address_street": address.get("street", ""),
        "address_apartment": address.get("apartment", ""),
        "address_city": address.get("city", ""),
        "address_county": address.get("county", ""),
        "address_state": address.get("state", ""),
        "address_zip": address.get("zip", ""),
        "address_country": address.get("country", ""),
    })
    store_settings = save_enabled_stores(enabled_stores)
    section = save_home_store_rule_text(data.get("rows", []))

    return jsonify({
        "ok": True,
        "home_address": saved_address,
        "enabled_stores": store_settings["enabled_stores"],
        "section": section,
    })


@product_bp.route("/api/rules_display/<section_key>", methods=["POST"])
def api_save_rules_display_section_route(section_key):
    data = request.get_json(silent=True) or {}
    result = save_rules_display_section(section_key, data.get("rows", []))
    status = 200 if result.get("ok") else 400

    return jsonify(result), status


@product_bp.route("/preview_grab_best_products", methods=["POST"])
def preview_grab_best_products_route():
    result = grab_best_products(job_id=request.form.get("job_id"))

    if wants_json_response():
        return jsonify(with_openai_usage_dashboard(result))

    return redirect("/")


@product_bp.route("/api/grab_best_products", methods=["POST"])
def api_grab_best_products_route():
    data = request.get_json(silent=True) or {}
    items = data.get("items") if isinstance(data.get("items"), list) else None
    result = grab_best_products(items=items, job_id=data.get("job_id"))

    return jsonify(with_openai_usage_dashboard(result))


@product_bp.route("/test_grab_products", methods=["POST"])
def test_grab_products_route():
    result = test_grab_products(
        job_id=request.form.get("job_id"),
        ingredient=request.form.get("ingredient") or request.form.get("search_term"),
    )

    if wants_json_response():
        return jsonify(with_openai_usage_dashboard(result))

    return redirect("/")


@product_bp.route("/api/test_grab_products", methods=["POST"])
def api_test_grab_products_route():
    data = request.get_json(silent=True) or {}
    result = test_grab_products(
        job_id=data.get("job_id"),
        ingredient=data.get("ingredient") or data.get("search_term"),
    )

    return jsonify(with_openai_usage_dashboard(result))


@product_bp.route("/test-grab-aldi", methods=["POST"])
def test_grab_aldi_route():
    data = request.get_json(silent=True) or {}
    ingredient = str(data.get("ingredient", "") or "").strip()

    if not ingredient:
        return jsonify({
            "ok": False,
            "error": "Ingredient is required.",
            "errors": ["Ingredient is required."],
        }), 400

    result = run_test_grab_aldi(
        home_address=load_home_address(),
        search_term=ingredient,
        job_id=data.get("job_id"),
    )

    return jsonify(with_openai_usage_dashboard(result))


@product_bp.route("/api/test_grab_result")
def api_test_grab_result_route():
    choice = test_grab_choice_from_result()
    has_result = bool(
        choice.get("selected_product")
        or choice.get("candidates")
        or choice.get("skip_reasons")
    )
    status = 200 if has_result else 404

    return jsonify({
        "ok": has_result,
        "choice": choice,
        "error": "" if has_result else "No Test Grab result is available yet.",
    }), status


@product_bp.route("/api/test_grab_result/select", methods=["POST"])
def api_select_test_grab_result_route():
    data = request.get_json(silent=True) or {}
    result = select_test_grab_product(data.get("product_id", ""))
    status = 200 if result.get("ok") else 404

    return jsonify(result), status


@product_bp.route("/api/product_progress")
def api_product_progress_route():
    progress = load_product_progress()
    job_id = request.args.get("job_id")

    if job_id and progress.get("job_id") != job_id:
        return jsonify({
            "active": False,
            "job_id": job_id,
            "status": "idle",
            "summary": "Waiting for product search to start.",
            "total": 0,
            "completed": 0,
            "percent": 0,
            "downloads": [],
        })

    return jsonify(progress)


@product_bp.route("/find_products", methods=["POST"])
def find_products_route():
    item = str(request.form.get("item", "") or "").strip()

    if not item:
        if wants_json_response():
            return jsonify({
                "ok": False,
                "error": "No ingredient was provided.",
            }), 400

        return redirect("/")

    result = grab_best_products(items=[item], job_id=request.form.get("job_id"))

    if wants_json_response():
        return jsonify(with_openai_usage_dashboard(result))

    return redirect("/")


@product_bp.route("/clear_product_picks", methods=["POST"])
def clear_product_picks_route():
    clear_product_choices()

    if wants_json_response():
        return jsonify({"ok": True})

    return redirect("/")


@product_bp.route("/api/product_choices")
def api_product_choices_route():
    return jsonify({
        "ok": True,
        "items": product_choices_by_item(),
    })


@product_bp.route("/api/product_choice")
def api_product_choice_route():
    item_key = normalize_item_key(request.args.get("item_key", ""))
    store_key = str(request.args.get("store_key", "") or "").strip()
    choice = product_choice_for_item(item_key, store_key=store_key)

    if not choice:
        return jsonify({
            "ok": False,
            "error": "No product choices are saved for that ingredient.",
            "item_key": item_key,
        }), 404

    return jsonify({
        "ok": True,
        "item_key": item_key,
        "choice": choice,
    })


@product_bp.route("/api/product_prompt")
def api_product_prompt_route():
    item_key = normalize_item_key(request.args.get("item_key", ""))
    store_key = str(request.args.get("store_key", "") or "").strip()
    product_id = str(request.args.get("product_id", "") or "").strip()
    prompt_kind = str(request.args.get("prompt_kind", "") or "").strip()
    result = product_prompt_for_item(
        item_key,
        store_key=store_key,
        product_id=product_id,
        prompt_kind=prompt_kind,
    )
    status = 200 if result.get("ok") else 404

    return jsonify(result), status


@product_bp.route("/api/product_choice/select", methods=["POST"])
def api_select_product_choice_route():
    data = request.get_json(silent=True) or {}
    result = select_product_choice(
        data.get("item_key", ""),
        data.get("product_id", ""),
        data.get("store_key", ""),
    )
    status = 200 if result.get("ok") else 404

    return jsonify(result), status


def wants_json_response():
    return (
        request.headers.get("X-Requested-With") == "fetch"
        or request.form.get("ajax") == "1"
    )
