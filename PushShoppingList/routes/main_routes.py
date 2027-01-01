import html
import json
import os
import re
import uuid
from itertools import islice
from collections import Counter
from copy import deepcopy
from datetime import date
from datetime import datetime
from datetime import timezone
from fractions import Fraction
from urllib.parse import parse_qsl
from urllib.parse import quote
from urllib.parse import urlparse

import requests
from openai import OpenAI
from flask import Blueprint
from flask import abort
from flask import current_app
from flask import g
from flask import jsonify
from flask import has_request_context
from flask import redirect
from flask import make_response
from flask import request
from flask import render_template
from flask import session
from flask import stream_with_context
from flask import url_for

from PushShoppingList.scripts.sort_ingredients import main as sort_ingredients
from PushShoppingList.services import image_variant_service
from PushShoppingList.services import recipe_master_data_service as recipe_master_data
from PushShoppingList.services import equipment_registry_service as equipment_registry
from PushShoppingList.services import recipe_master_image_service as recipe_master_images
from PushShoppingList.services import recipe_equipment_requirement_service as recipe_equipment_requirements
from PushShoppingList.services import master_data_url_service
from PushShoppingList.services.master_data_navigation import PAGE_ENDPOINTS as MASTER_DATA_PAGE_ENDPOINTS
from PushShoppingList.services import ingredient_store_section_review_service as ingredient_store_section_reviews
from PushShoppingList.services import ingredient_duplicate_review_service as ingredient_duplicate_reviews
from PushShoppingList.services import ingredient_type_service as ingredient_types
from PushShoppingList.services import cuisine_category_service as cuisine_categories
from PushShoppingList.services import unit_suggestion_service as unit_suggestions
from PushShoppingList.services import ingredient_editor_service as ingredient_editor
from PushShoppingList.services import master_image_preview_service as master_image_preview
from PushShoppingList.services import ingredient_deletion_service as ingredient_deletion
from PushShoppingList.services import dietary_profile_library
from PushShoppingList.services.dietary_preferences import HEALTH, KINDS as DIETARY_KINDS
from PushShoppingList.services.food_profiles_service import ProfileError
from PushShoppingList.services.food_profiles_service import editor_context as food_editor_context
from PushShoppingList.services.food_rules_service import load_food_rules
from PushShoppingList.services.food_rules_service import shopping_item_food_rule_status
from PushShoppingList.services.food_rules_service import shopping_rules
from PushShoppingList.services.feedback_service import feedback_dashboard_for_user
from PushShoppingList.services.guest_session_service import GuestSessionStorageError, is_guest_session
from PushShoppingList.services import cookbook_banner_service as cookbook_banners
from PushShoppingList.services.cookbook_restaurant_service import AssignmentError, linked_recipe_count, restaurant_assignment
from PushShoppingList.services.cookbook_service import cookbook_view, cookbook_card_catalog, cookbook_cover_path, indexed_menu_store
from PushShoppingList.services.cookbook_service import apply_menu_store_metadata_to_recipe
from PushShoppingList.services.cookbook_service import category_choice_label
from PushShoppingList.services.cookbook_service import merged_cookbook_menu_section_choices
from PushShoppingList.services.cookbook_service import duration_minutes
from PushShoppingList.services.cookbook_service import create_cookbook
from PushShoppingList.services.cookbook_service import find_cookbook
from PushShoppingList.services.cookbook_service import set_menu_order_date
from PushShoppingList.services.menu_recommendations import menu_picks
from PushShoppingList.services.cookbook_service import find_or_create_cookbook
from PushShoppingList.services.cookbook_service import is_unclassified_cookbook
from PushShoppingList.services.cookbook_service import load_cookbooks
from PushShoppingList.services.cookbook_service import cookbook_recipes_for_urls
from PushShoppingList.services.cookbook_service import cookbook_recipe_index
from PushShoppingList.services.cookbook_service import CookbookCategoryOverwriteConflict
from PushShoppingList.services.cookbook_service import CookbookRecipeConflict
from PushShoppingList.services.cookbook_service import delete_cookbook
from PushShoppingList.services.cookbook_service import delete_cookbook_and_purge_recipe_urls
from PushShoppingList.services.cookbook_service import ensure_unclassified_cookbook_for_recipes
from PushShoppingList.services.cookbook_service import move_recipes_to_cookbook
from PushShoppingList.services.cookbook_service import prepare_cookbook_menu_view
from PushShoppingList.services.cookbook_service import purge_cookbook_recipe_urls
from PushShoppingList.services.cookbook_service import purge_selected_cookbook_recipe_urls
from PushShoppingList.services.cookbook_service import purge_unclassified_cookbook_recipe_urls
from PushShoppingList.services.cookbook_service import recipe_ingredients_for_record
from PushShoppingList.services.cookbook_service import recipe_cookbook_assignments
from PushShoppingList.services.cookbook_service import remove_recipe_from_cookbook
from PushShoppingList.services.cookbook_service import remove_recipes_from_cookbook
from PushShoppingList.services.cookbook_service import rename_cookbook
from PushShoppingList.services.cookbook_service import reorder_cookbooks
from PushShoppingList.services.cookbook_service import reorder_cookbook_menu_section
from PushShoppingList.services.cookbook_service import update_cookbook_recipe_categories
from PushShoppingList.services.cookbook_item_inference_service import infer_missing_details_for_cookbook
from PushShoppingList.services.home_address_service import MAX_HOME_ADDRESS_HISTORY
from PushShoppingList.services.home_address_service import address_from_form
from PushShoppingList.services.home_address_service import load_home_address
from PushShoppingList.services.home_address_service import load_home_address_history
from PushShoppingList.services.home_address_service import save_home_address
from PushShoppingList.services.home_address_service import delete_home_address_history_entry
from PushShoppingList.services.home_address_service import update_home_address_history_label
from PushShoppingList.services.home_address_service import update_home_address_history_entry
from PushShoppingList.services.home_address_service import use_saved_home_address
from PushShoppingList.services.home_store_location_service import DEFAULT_STORE_SEARCH_RADIUS_MILES
from PushShoppingList.services.home_store_location_service import format_store_search_radius
from PushShoppingList.services.home_store_location_service import load_nearest_store_results
from PushShoppingList.services.home_store_location_service import resolve_nearest_stores_for_home_address
from PushShoppingList.services.recipe_choice_detection import choice_review as recipe_ingredient_choice_review
from PushShoppingList.services.ingredient_text_review_service import fallback_ingredient_text_review
from PushShoppingList.services.ingredient_text_review_service import normalize_ingredient_text_review
from PushShoppingList.services.ingredient_option_service import IngredientOptionSelectionRequired
from PushShoppingList.services.ingredient_option_service import ingredient_requirements
from PushShoppingList.services.ingredient_option_service import public_requirement
from PushShoppingList.services.ingredient_option_service import resolve_ingredient_requirements
from PushShoppingList.services.ingredient_option_service import shopping_item_name
from PushShoppingList.services.ingredient_unit_service import unit_registry_payload
from PushShoppingList.services.ingredient_unit_service import canonical_unit
from PushShoppingList.services.ingredient_unit_service import display_unit
from PushShoppingList.services.image_variant_service import cover_image_variant_payload as build_cover_image_variant_payload
from PushShoppingList.services.image_variant_service import image_cache_version, remote_cover_card_path
from PushShoppingList.services.image_variant_service import local_static_image_variants
from PushShoppingList.services.item_state_service import load_item_state
from PushShoppingList.services.item_state_service import save_item_manual_qty
from PushShoppingList.services.item_state_service import save_item_purchase_mapping
from PushShoppingList.services.pantry_service import pantry_items_for_view
from PushShoppingList.services.pantry_service import separate_pantry_batch
from PushShoppingList.services import pantry_cleanup
from PushShoppingList.services.pantry_service import find_pantry_item, load_pantry_inventory
from PushShoppingList.services.pantry_service import pantry_item_source_receipt, match_recipe_to_pantry
from PushShoppingList.services.pantry_service import pantry_recipe_matches_for_view
from PushShoppingList.services.pantry_service import pantry_storage_location_options_for_view
from PushShoppingList.services.pantry_service import pantry_store_sections_for_view
from PushShoppingList.services.pantry_service import pantry_use_soon_items_for_view
from PushShoppingList.services import pantry_receipts
from PushShoppingList.services.pantry_service import receipt_review
from PushShoppingList.services.pantry_service import receipt_summary
from PushShoppingList.services.pantry_service import receipt_history_for_view
from PushShoppingList.services import pdf_health_service as pdf_health
from PushShoppingList.services import pdf_management_service as pdf_management
from PushShoppingList.services import pdf_trash_service as pdf_trash
from PushShoppingList.services.purchase_mapping_service import purchase_mapping_for_item
from PushShoppingList.services.purchase_mapping_service import purchase_mapping_for_recipe_ingredient
from PushShoppingList.services.purchase_mapping_service import purchase_mapping_lookup_for_items
from PushShoppingList.services.recipe_url_service import recipe_url_rows
from PushShoppingList.services.recipe_url_service import recipe_url_type
from PushShoppingList.services.recipe_url_service import recipe_edit_page_url
from PushShoppingList.services.recipe_url_service import canonicalize_private_recipe_url
from PushShoppingList.services.recipe_url_service import recipe_archive_pdf_url
from PushShoppingList.services.recipe_url_service import recipe_cover_image_url
from PushShoppingList.services.recipe_url_service import add_recipe_urls
from PushShoppingList.services.recipe_url_service import remove_recipe_url
from PushShoppingList.services.recipe_url_service import save_recipe_url_name
from PushShoppingList.services.recipe_url_service import save_recipe_url_quantity
from PushShoppingList.services.recipe_url_service import normalize_recipe_url_key
from PushShoppingList.services.recipe_url_service import normalize_recipe_quantity
from PushShoppingList.services.recipe_ingredient_service import load_recipe_ingredients
from PushShoppingList.services.recipe_ingredient_service import remove_recipe_and_unused_ingredients
from PushShoppingList.services.recipe_ingredient_service import save_ingredients_for_recipe
from PushShoppingList.services.recipe_ingredient_service import update_saved_recipe_purchase_mapping
from PushShoppingList.services.recipe_quantity_service import effective_recipe_quantity
from PushShoppingList.services.recipe_quantity_service import ingredient_key
from PushShoppingList.services.recipe_quantity_service import recipe_base_ingredient_quantity
from PushShoppingList.services.recipe_quantity_service import recipe_base_ingredient_unit
from PushShoppingList.services.recipe_quantity_service import recipe_base_servings
from PushShoppingList.services.recipe_preview_service import library_energy
from PushShoppingList.services.recipe_quantity_service import scaled_recipe_metadata_matches
from PushShoppingList.services.recipe_extract_service import OUTPUT_FOLDER
from PushShoppingList.services.recipe_extract_service import STORE_SECTION_ORDER
from PushShoppingList.services import recipe_source_edits
from PushShoppingList.services.recipe_extract_service import recipe_pdf_path
from PushShoppingList.services.recipe_extract_service import recipe_archive_pdf_exists
from PushShoppingList.services.recipe_extract_service import recipe_archive_pdf_path
from PushShoppingList.services.recipe_extract_service import recipe_cover_image_file_path
from PushShoppingList.services.recipe_extract_service import normalize_recipe_note_sections
from PushShoppingList.services.recipe_extract_service import recipe_scaling_from_data
from PushShoppingList.services.recipe_extract_service import scaling_multiplier_label
from PushShoppingList.services.recipe_extract_service import supports_custom_temperature
from PushShoppingList.services.recipe_edit_service import is_shareable_pdf_public_url
from PushShoppingList.services.recipe_edit_service import PDF_KIND_GENERATED_RECIPE
from PushShoppingList.services.recipe_edit_service import PDF_KIND_WEBPAGE_BACKUP
from PushShoppingList.services.recipe_edit_service import normalize_recipe_pdf_storage_metadata
from PushShoppingList.services.recipe_edit_service import load_recipe_output
from PushShoppingList.services.recipe_edit_service import load_recipe_output_metadata, recipe_is_ai_inferred, recipe_metadata_reader
from PushShoppingList.services.recipe_edit_service import save_recipe_output
from PushShoppingList.services.recipe_edit_service import delete_generated_recipe_pdf_for_recipe_deletion
from PushShoppingList.services.recipe_relationships import discard_purged
from PushShoppingList.services.product_selection_service import product_choices_by_item
from PushShoppingList.services.product_selection_service import store_price_cells_for_item
from PushShoppingList.services.rules_display_service import load_rules_display
from PushShoppingList.services.shopping_list_service import load_items
from PushShoppingList.services.shopping_list_service import add_items
from PushShoppingList.services.shopping_list_service import save_recipe_option_selections
from PushShoppingList.services.store_directory_service import store_catalog
from PushShoppingList.services.store_settings_service import clean_store_settings
from PushShoppingList.services.store_settings_service import load_store_settings
from PushShoppingList.services.firebase_auth_service import firebase_web_config
from PushShoppingList.services.openai_model_service import chatgpt_models_dashboard_for_user
from PushShoppingList.services.openai_model_health import DEFAULT_STRATEGY, STRATEGIES
from PushShoppingList.services.openai_model_service import update_openai_model_settings_for_admin
from PushShoppingList.services.openai_throttle_service import throttled_chat_completion
from PushShoppingList.services.openai_usage_service import openai_usage_dashboard_for_user
from PushShoppingList.services.subscription_service import plan_catalog
from PushShoppingList.services.openai_usage_service import record_openai_usage
from PushShoppingList.services.menu_library_service import (
    cookbook_restaurant_index, cookbook_restaurant_source, cookbook_thumbnail, menu_selection_scope, restaurant_details,
    library_projection, linked_menu_count, set_menu_link,
)
from PushShoppingList.services import menu_mega_json_service
from PushShoppingList.services.cookbook_menu_service import MenuCatalog, menu_pdf_url, menu_selection
from PushShoppingList.services.menu_store_service import menu_pdf_logs_by_cookbook
from PushShoppingList.services.menu_store_service import load_menu_store, menu_pdf_logs_for_cookbook
from PushShoppingList.services.menu_store_service import menus_by_cookbook
from PushShoppingList.services.meal_plan_service import add_meal
from PushShoppingList.services.meal_plan_service import add_meal_prep_batch
from PushShoppingList.services.meal_plan_service import add_meal_prep_batches
from PushShoppingList.services.meal_plan_service import add_meal_plan_member
from PushShoppingList.services.meal_plan_service import add_meal_plan_members_bulk
from PushShoppingList.services.meal_plan_service import update_meal_plan_members_bulk
from PushShoppingList.services.meal_plan_service import add_meal_plan_group
from PushShoppingList.services.meal_plan_service import delete_meal
from PushShoppingList.services.meal_plan_service import delete_meal_prep_batch
from PushShoppingList.services.meal_plan_service import load_meal_plan
from PushShoppingList.services.meal_plan_service import list_meal_plan_members
from PushShoppingList.services.meal_plan_service import list_meal_plan_groups
from PushShoppingList.services.meal_plan_service import meal_plan_member_summary
from PushShoppingList.services.meal_plan_service import meal_prep_batch_summary
from PushShoppingList.services.meal_plan_service import saved_meal_plan_detail
from PushShoppingList.services.meal_plan_service import update_saved_meal_plan
from PushShoppingList.services.meal_plan_service import meal_prep_batch_detail
from PushShoppingList.services.meal_plan_service import meal_plan_entry_detail
from PushShoppingList.services.meal_plan_service import update_meal
from PushShoppingList.services.meal_plan_service import update_meal_prep_batch
from PushShoppingList.services.meal_plan_service import meal_plan_yield_label
from PushShoppingList.services.meal_plan_service import meal_plan_home_preview
from PushShoppingList.services.meal_plan_service import meal_plan_for_week
from PushShoppingList.services.meal_plan_service import normalize_planned_servings
from PushShoppingList.services.meal_plan_service import planned_servings_from_yield
from PushShoppingList.services.meal_plan_service import update_meal_ingredient_option_selections
from PushShoppingList.services.meal_plan_service import meal_ingredient_snapshot
from PushShoppingList.services.meal_plan_service import update_meal_prep_step
from PushShoppingList.services.meal_plan_service import FamilyEditConflict
from PushShoppingList.services.meal_plan_service import update_meal_plan_member
from PushShoppingList.services.meal_plan_service import update_meal_plan_group
from PushShoppingList.services.meal_plan_service import set_meal_plan_groups_archived
from PushShoppingList.services.global_search_service import global_search
from PushShoppingList.services.global_search_service import ACTUAL_RECORD_GROUPS
from PushShoppingList.services.global_search_service import DEFAULT_RESULT_LIMIT
from PushShoppingList.services.global_search_service import GROUP_LABELS
from PushShoppingList.services.global_search_service import MAX_RESULT_LIMIT
from PushShoppingList.services.global_search_service import recent_global_search
from PushShoppingList.services.global_search_service import record_recent_global_search_result
from PushShoppingList.services.global_search_service import valid_recent_id
from PushShoppingList.services.request_security_service import build_canonical_url
from PushShoppingList.services.request_security_service import validate_authenticated_viewer
from PushShoppingList.services.job_service import job_for_client
from PushShoppingList.services.job_service import job_recipe_result_urls
from PushShoppingList.services.job_service import recent_jobs
from PushShoppingList.services.job_service import retryable_job_type
from PushShoppingList.services.recipe_url_service import load_recipe_urls_for_owner
from PushShoppingList.services.legal_content import legal_document as get_legal_document
from PushShoppingList.services.storage_service import active_guest_session_id
from PushShoppingList.services.storage_service import active_user_id
from PushShoppingList.services.user_account_service import SUPPORT_ADMIN_EMAILS
from PushShoppingList.services.user_account_service import SUPPORT_EMAIL
from PushShoppingList.services.user_account_service import current_public_user
from PushShoppingList.services.user_account_service import is_admin_user
from PushShoppingList.services import condition_library, condition_restrictions, condition_choices, condition_auto_links, condition_research
from PushShoppingList.services import health_reference_reviews as reference_reviews
from PushShoppingList.services import health_reference_jobs as reference_jobs
from PushShoppingList.services import health_reference_discovery as reference_discovery
from PushShoppingList.services import health_reference_policy as reference_policy
from PushShoppingList.services.user_account_service import load_users
from PushShoppingList.services.user_account_service import public_two_factor_recovery_user
from PushShoppingList.services.user_account_service import user_display_name
from PushShoppingList.services import admin_support_service as admin_support
from PushShoppingList.services import device_status_service as device_status
from PushShoppingList.services.guest_session_service import guest_session_is_valid
from PushShoppingList.services import ingredient_links
from PushShoppingList.services.user_management_service import csrf_token as admin_csrf_token, filter_reference, valid_token
from PushShoppingList.services.admin_support_service import support_access_notices_for_user
from PushShoppingList.services.device_status_service import device_status_summary
from PushShoppingList.services.device_status_service import record_device_status_event

main_bp = Blueprint("main_bp", __name__)

from PushShoppingList.services.workspace_history import history_api
main_bp.add_url_rule("/api/edit-history", view_func=history_api, methods=["GET", "POST"])
address_openai_client = None
APP_LOCAL_DATE_COOKIE = "ai_pantry_local_date"
RECIPE_VIEW_PAGE_SIZE = 8
LEGAL_PAGE_ENDPOINTS = {
    "terms": "main_bp.terms_route",
    "privacy": "main_bp.privacy_route",
}
MASTER_DATA_PAGE_CONFIG = {
    "ingredients": {
        "title": "Ingredient",
        "empty_label": "ingredients",
        "list_func": recipe_master_data.list_ingredients,
        "count_func": recipe_master_data.count_ingredients,
    },
    "equipment": {
        "title": "Equipment",
        "empty_label": "equipment",
        "list_func": recipe_master_data.list_equipment,
        "count_func": recipe_master_data.count_equipment,
    },
}


def validate_master_data_viewer_scope():
    """Validate an optional viewer query value against the Flask session."""

    if hasattr(g, "master_data_viewer_user_id"):
        return g.master_data_viewer_user_id
    viewer_values = request.args.getlist("viewer_user_id")
    if len(viewer_values) > 1:
        abort(400)
    session_viewer_user_id = active_user_id()
    supplied_viewer_user_id = str(viewer_values[0]) if viewer_values else ""
    if supplied_viewer_user_id.strip() and (
        (
            session_viewer_user_id
            and supplied_viewer_user_id != session_viewer_user_id
        )
        or (is_guest_session() and not session_viewer_user_id)
    ):
        abort(403)

    g.master_data_viewer_user_id = session_viewer_user_id
    return session_viewer_user_id


@main_bp.before_request
def validate_optional_master_data_viewer_parameter():
    """Reject supplied viewer values that conflict with the signed session.

    Master-data URLs derive the viewer from the session. Legacy URLs may still
    supply the value, but it is never trusted and is removed canonically.
    """

    if not (
        request.path == "/admin/master-data"
        or request.path.startswith("/admin/master-data/")
        or request.path == "/api/master-data"
        or request.path.startswith("/api/master-data/")
    ):
        return None

    validate_master_data_viewer_scope()
    return None


def request_local_calendar_date():
    """Return the browser's local calendar date, with a host-local fallback."""
    if has_request_context():
        try:
            return date.fromisoformat(request.cookies.get(APP_LOCAL_DATE_COOKIE, ""))
        except (TypeError, ValueError):
            pass
    return date.today()


def static_asset_version(filename):
    try:
        return int(os.path.getmtime(os.path.join(current_app.static_folder, filename)))
    except OSError:
        return 1


def lightweight_cookbook_view():
    view = cookbook_view([])

    for cookbook in view.get("cookbooks", []):
        cookbook["recipe_count"] = len(cookbook.get("recipes", []))
        cookbook["recipes"] = []
        cookbook["menu_sections"] = {}

    view["recipes"] = []
    return view


def rules_asset_versions():
    return {
        "editor_utils_js_version": static_asset_version("js/editor-utils.js"),
        "rules_editor_css_version": static_asset_version("css/rules-editor.css"),
        "edit_history_js_version": static_asset_version("js/edit-history.js"),
        "dietary_conflicts_js_version": static_asset_version("js/dietary-conflicts.js"),
        "dietary_guide_js_version": static_asset_version("js/dietary-guide.js"),
        "dietary_profiles_js_version": static_asset_version("js/dietary-profiles.js"),
        "dietary_profile_match_js_version": static_asset_version("js/dietary-profile-match.js"),
        "dietary_organizer_js_version": static_asset_version("js/dietary-organizer.js"),
        "dietary_organizer_css_version": static_asset_version("css/dietary-organizer.css"),
        "dietary_dashboard_js_version": static_asset_version("js/dietary-dashboard.js"),
        "rule_quality_js_version": static_asset_version("js/rule-quality.js"),
        "rule_workspace_js_version": static_asset_version("js/rule-workspace.js"),
        "rule_workspace_css_version": static_asset_version("css/rule-workspace.css"),
        "dietary_table_js_version": static_asset_version("js/dietary-table.js"),
        "dietary_draft_js_version": static_asset_version("js/dietary-draft.js"),
        "dietary_dashboard_css_version": static_asset_version("css/dietary-dashboard.css"),
        "health_conditions_js_version": static_asset_version("js/health-conditions.js"),
        "condition_choices_js_version": static_asset_version("js/condition-choices.js"),
        "condition_links_js_version": static_asset_version("js/condition-links.js"),
        "condition_insights_js_version": static_asset_version("js/condition-insights.js"),
        "condition_research_js_version": static_asset_version("js/condition-research.js"),
        "condition_picker_js_version": static_asset_version("js/condition-picker.js"),
        "health_conditions_css_version": static_asset_version("css/health-conditions.css"),
        "rules_editor_js_version": static_asset_version("js/rules-editor.js"),
    }


def shared_page_context(active_public_user=None):
    active_public_user = active_public_user or current_public_user()
    admin_support_history = support_access_notices_for_user(active_public_user, limit=None)
    admin_support_notices = admin_support_history[:2]
    openai_usage_dashboard = openai_usage_dashboard_for_user(active_public_user)
    chatgpt_force_refresh = bool(session.pop("chatgpt_model_force_refresh", False))
    chatgpt_show_advanced = bool(session.get("chatgpt_model_show_advanced", False))
    chatgpt_models_dashboard = chatgpt_models_dashboard_for_user(
        active_public_user,
        show_advanced_models=chatgpt_show_advanced,
        force_refresh=chatgpt_force_refresh,
        cache_only=not chatgpt_force_refresh,
    )
    chatgpt_models_dashboard["messages"] = [
        *session.pop("chatgpt_model_messages", []),
        *chatgpt_models_dashboard.get("messages", []),
    ]

    two_factor_recovery_token = request.args.get("two_factor_recovery_token", "")

    return {
        "message": "",
        "feedback_dashboard": feedback_dashboard_for_user(active_public_user, summary_only=True),
        "openai_usage_dashboard": openai_usage_dashboard,
        "subscription_catalog": plan_catalog(),
        "chatgpt_models_dashboard": chatgpt_models_dashboard,
        "model_panel_css_version": static_asset_version("css/model-health.css"),
        "model_panel_js_version": static_asset_version("js/openai-models.js"),
        "feedback_messages": session.pop("feedback_messages", []),
        "admin_support_dashboard": {"is_admin": admin_support.active_admin(active_public_user)},
        "admin_support_notices": admin_support_notices,
        "admin_support_history": admin_support_history,
        "password_reset_token": request.args.get("reset_token", ""),
        "two_factor_recovery_token": two_factor_recovery_token,
        "two_factor_recovery_user": public_two_factor_recovery_user(two_factor_recovery_token),
        "account_delete_token": request.args.get("account_delete_token", ""),
        "app_css_version": static_asset_version("css/app.css"),
        "menu_builder_css_version": static_asset_version("css/menu_builder.css"),
        "app_js_version": static_asset_version("js/app.js"),
        **rules_asset_versions(),
        "firebase_auth_js_version": static_asset_version("js/firebase-auth.js"),
        "firebase_web_config": firebase_web_config(),
        "support_public_config": {
            "supportEmail": SUPPORT_EMAIL,
            "supportAdminEmails": list(SUPPORT_ADMIN_EMAILS) if is_admin_user(active_public_user) else [],
        },
        "performance_diagnostics_enabled": (
            current_app.debug
            or os.getenv("SHOPPING_PERFORMANCE_DIAGNOSTICS", "").strip().lower()
            in {"1", "true", "yes", "on"}
        ),
    }


def public_auth_page_context():
    """Return only the data needed by the signed-out authentication page."""
    two_factor_recovery_token = request.args.get("two_factor_recovery_token", "")

    return {
        "app_public_auth": True,
        "password_reset_token": request.args.get("reset_token", ""),
        "two_factor_recovery_token": two_factor_recovery_token,
        "two_factor_recovery_user": public_two_factor_recovery_user(two_factor_recovery_token),
        "account_delete_token": request.args.get("account_delete_token", ""),
        "app_css_version": static_asset_version("css/app.css"),
        "app_js_version": static_asset_version("js/app.js"),
        "public_auth_js_version": static_asset_version("js/public-auth.js"),
        "verification_css_version": static_asset_version("css/verify-email.css"),
        "verification_js_version": static_asset_version("js/verify-email.js"),
        "firebase_auth_js_version": static_asset_version("js/firebase-auth.js"),
        "firebase_web_config": firebase_web_config(),
        "support_email": SUPPORT_EMAIL,
        "support_public_config": {
            "supportEmail": SUPPORT_EMAIL,
            "supportAdminEmails": [],
        },
    }


def legal_page_context(slug):
    """Return shared context for a public legal document."""
    document = get_legal_document(slug)
    endpoint = LEGAL_PAGE_ENDPOINTS[slug]

    return {
        "app_public_auth": True,
        "app_css_version": static_asset_version("css/app.css"),
        "public_auth_js_version": static_asset_version("js/public-auth.js"),
        "legal_document": document,
        "support_email": SUPPORT_EMAIL,
        "canonical_url": url_for(endpoint, _external=True),
        "account_deletion_url": url_for("main_bp.index", _anchor="settingsDangerZonePanel"),
    }


def recipe_rows_context(recipe_urls=None, food_rules=None, image_variants=None, include_detail_images=True):
    recipe_urls = recipe_urls if recipe_urls is not None else recipe_url_rows()
    food_rules = food_rules if food_rules is not None else load_food_rules()
    recipe_rows = recipe_view_rows(
        recipe_urls,
        food_rules=food_rules,
        image_variants=image_variants,
        include_detail_images=include_detail_images,
    )
    ensure_unclassified_cookbook_for_recipes(recipe_rows)
    cookbook_assignments = recipe_cookbook_assignments()
    apply_cookbook_assignments_to_recipe_rows(recipe_rows, cookbook_assignments)
    rendered_cookbook_view = cookbook_view_for_render(
        recipe_rows,
        food_rules=food_rules,
        image_variants=image_variants,
    )
    attach_restaurant_menu_assets_to_cookbooks(rendered_cookbook_view)
    cookbook_recipe_count = sum(
        len(cookbook.get("recipes", []))
        for cookbook in rendered_cookbook_view.get("cookbooks", [])
    )

    return {
        "recipe_urls": recipe_urls,
        "food_rules": food_rules,
        "recipe_view_rows": recipe_rows,
        "cookbook_view": rendered_cookbook_view,
        "cookbook_count": len(rendered_cookbook_view.get("cookbooks", [])),
        "cookbook_recipe_count": cookbook_recipe_count,
        "cookbook_assignments": cookbook_assignments,
    }


def attach_restaurant_menu_assets_to_cookbooks(rendered_cookbook_view):
    logs_by_cookbook = menu_pdf_logs_by_cookbook()
    menus_grouped = menus_by_cookbook()

    for cookbook in rendered_cookbook_view.get("cookbooks", []):
        cookbook_id = cookbook.get("id", "")
        cookbook["menu_pdf_logs"] = logs_by_cookbook.get(cookbook_id, [])
        cookbook["restaurant_menus"] = menus_grouped.get(cookbook_id, [])

    return rendered_cookbook_view


def recipe_workspace_context(image_variants=None, include_detail_images=True):
    recipe_context = recipe_rows_context(
        image_variants=image_variants,
        include_detail_images=include_detail_images,
    )
    recipe_log_rows = recipe_url_log_rows(
        recipe_context["recipe_urls"],
        recipe_context["cookbook_assignments"],
        food_rules=recipe_context["food_rules"],
        image_variants=image_variants,
    )

    return {
        **recipe_context,
        "current_urls": recipe_log_rows,
        "current_recipe_count": len(recipe_log_rows),
    }


def _attach_recipe_membership(cards, recipe_urls, *, items=None, plan=None):
    """Keep live cart and schedule state out of the cached display index."""
    from PushShoppingList.services import recipe_library_cart, recipe_library_plan

    today = request_local_calendar_date()
    if cards:
        membership = recipe_library_cart.status(recipe_urls, items=items)
        schedules = recipe_library_plan.membership(membership, today, plan=plan)
        for card in cards:
            card["cart"] = membership.get(card["url"], {})
            card["meal_plan"] = schedules.get(card["url"])
    return today.isoformat()


def current_recipes_context():
    from PushShoppingList.services import recipe_library_cart, recipe_library_index

    recipe_urls = recipe_library_cart.library_rows(recipe_url_rows())
    food_rules = load_food_rules()
    context = recipe_library_index.materialize(
        recipe_urls, food_rules,
        lambda projection: _build_recipe_library(recipe_urls, food_rules, projection),
    )
    context["library_today"] = _attach_recipe_membership(context["current_urls"], recipe_urls)
    return context


def _build_recipe_library(recipe_urls, food_rules, projection):
    current_rows = recipe_url_log_rows(
        recipe_urls,
        food_rules=food_rules,
        image_variants=("thumb", "card"),
        library=True,
        projection=projection,
    )
    cards = [row.pop("library_card") for row in current_rows]
    # Older imports sometimes have no timestamps in the saved output. Use
    # recorded import events, never file modification times or recipe edits.
    missing_dates = {normalize_recipe_url_key(card["url"]): card for card in cards
                     if not card.get("imported") and card.get("origin") != "manual"}
    if missing_dates and active_user_id() and not active_guest_session_id():
        from PushShoppingList.services import openai_usage_service as activity
        owner = active_user_id()
        events = activity.load_openai_usage_payload(activity.openai_usage_file_for_user(owner), user_id=owner)
        for event in reversed(events["records"]):
            if event["userId"] != owner or event["feature"] not in activity.RECIPE_IMPORT_ACTIVITY_FEATURES:
                continue
            key = normalize_recipe_url_key(event["metadata"].get("recipeUrl"))
            card = missing_dates.pop(key, None)
            if card is not None:
                card["imported"] = event["createdAt"]
                card["added"] = card.get("added") or event["createdAt"]
            if not missing_dates:
                break
    ensure_unclassified_cookbook_for_recipes(current_rows)
    cookbook_assignments = recipe_cookbook_assignments()
    apply_cookbook_assignments_to_recipe_rows(cards, cookbook_assignments)
    # Only the editor branch of the template needs the unit/type registries.
    return {"current_urls": cards, "cookbook_view": lightweight_cookbook_view()}


def cookbooks_context():
    return recipe_rows_context(
        image_variants=("thumb", "card"),
        include_detail_images=False,
    )


def recipe_quantity_rows(recipe_urls):
    """Build only the recipe fields needed by shopping-list quantity summaries."""
    rows = []
    recipe_ingredient_data = load_recipe_ingredients()

    for index, recipe in enumerate(recipe_urls, start=1):
        recipe_meta = recipe_ingredient_data.get(normalize_recipe_url_key(recipe["url"]), {})
        recipe_data = recipe_meta.get("shopping_preview_recipe")
        if not isinstance(recipe_data, dict):
            recipe_data = load_saved_recipe_output(recipe["url"])
        recipe_quantity = effective_recipe_quantity(recipe.get("quantity") or 1, recipe_data, recipe_meta)
        use_scaled_meta = scaled_recipe_metadata_matches(recipe_meta, recipe_quantity)
        scaled_ingredients = recipe_meta.get("scaled_ingredients", {}) if use_scaled_meta else {}

        rows.append({
            "number": index,
            "url": recipe["url"],
            "quantity": recipe_quantity,
            "sections": build_recipe_sections(
                recipe_data,
                recipe_quantity,
                scaled_ingredients,
                include_images=False,
            ),
        })

    return rows


def recipe_view_batch_context(recipe_urls):
    """Build rich rows only for the visible recipe batch."""
    food_rules = load_food_rules()
    recipe_rows = recipe_view_rows(
        recipe_urls,
        food_rules=food_rules,
        image_variants=("thumb", "card", "detail"),
        include_detail_images=True,
    )
    ensure_unclassified_cookbook_for_recipes(recipe_rows)
    cookbook_assignments = recipe_cookbook_assignments()
    apply_cookbook_assignments_to_recipe_rows(recipe_rows, cookbook_assignments)
    cookbook_view_data = lightweight_cookbook_view()

    return {
        "recipe_urls": recipe_urls,
        "food_rules": food_rules,
        "recipe_view_rows": recipe_rows,
        "cookbook_view": cookbook_view_data,
        "cookbook_count": len(cookbook_view_data.get("cookbooks", [])),
        "cookbook_recipe_count": sum(
            int(cookbook.get("recipe_count") or 0)
            for cookbook in cookbook_view_data.get("cookbooks", [])
        ),
        "cookbook_assignments": cookbook_assignments,
    }


def recipe_view_page(recipe_urls, requested_page, page_size=RECIPE_VIEW_PAGE_SIZE):
    total_count = len(recipe_urls)
    page_count = max(1, (total_count + page_size - 1) // page_size)

    try:
        page = int(requested_page)
    except (TypeError, ValueError):
        page = 1

    page = min(max(1, page), page_count)
    start = (page - 1) * page_size
    end = min(start + page_size, total_count)

    return {
        "page": page,
        "page_count": page_count,
        "page_size": page_size,
        "total_count": total_count,
        "start": start,
        "end": end,
        "has_more": end < total_count,
        "recipe_urls": recipe_urls[start:end],
    }


def _list_food_status(name, item_state, planner_components, rules):
    if planner_components:
        key = purchase_mapping_for_item(name, item_state)["purchase_group_key"]
        if planner_components.get(key):
            name = {"ingredient": name, "components": planner_components[key]}
    return shopping_item_food_rule_status(name, rules=rules)


def shopping_row_quantities(items, item_state, all_recipe_urls, recipe_page, recipe_rows, recipe_batch_only):
    if recipe_batch_only:
        quantity_rows = []
    elif recipe_page is None:
        quantity_rows = recipe_rows
    else:
        quantity_rows = recipe_quantity_rows(all_recipe_urls)
    purchase_mappings = purchase_mapping_lookup_for_items(shopping_items_only(items), item_state)
    recipe_item_quantities = (
        {} if recipe_batch_only else recipe_quantity_lookup(quantity_rows)
    )
    recipe_item_quantity_sources = (
        {} if recipe_batch_only else recipe_quantity_sources_lookup(quantity_rows)
    )
    planner_components = {}
    if not recipe_batch_only:
        from PushShoppingList.services.meal_plan_shopping_service import current_shopping_quantity_sources, merge_plan_quantity_sources
        planner_sources = current_shopping_quantity_sources(shopping_items_only(items), components_by_group=planner_components)
        if planner_sources:
            direct = {key for key, record in load_recipe_ingredients().items() if record.get("shopping_uses")}
            for sources in recipe_item_quantity_sources.values():
                for source in sources:
                    if normalize_recipe_url_key(source.get("url")) in direct:
                        source["direct"] = True
            recipe_item_quantity_sources = merge_plan_quantity_sources(recipe_item_quantity_sources, planner_sources)
            recipe_item_quantities = {
                key: summarize_quantity_displays([source.get("quantity", "") for source in sources])
                for key, sources in recipe_item_quantity_sources.items() if sources
            }
    else:
        planner_sources = {}
    item_quantities = apply_manual_item_quantities(
        recipe_item_quantities,
        item_state,
    )
    for key, sources in planner_sources.items():
        manual_qty = str((item_state.get(key) or {}).get("manual_qty") or "").strip()
        if manual_qty:
            item_quantities[key] = summarize_quantity_displays([manual_qty] + [source["quantity"] for source in sources])

    return purchase_mappings, recipe_item_quantities, recipe_item_quantity_sources, item_quantities, planner_components


def shopping_views_context(recipe_page=None, recipe_batch_only=False):
    list_rules = shopping_rules()
    items = [] if recipe_batch_only else load_items()
    item_state = load_item_state()
    store_settings = load_store_settings()
    product_choices = {} if recipe_batch_only else product_choices_by_item()
    from PushShoppingList.services.recipe_ingredient_service import shopping_recipes
    all_recipe_urls = shopping_recipes(recipe_url_rows())
    pagination = None

    if recipe_page is None:
        page_recipe_urls = all_recipe_urls
    else:
        pagination = recipe_view_page(all_recipe_urls, recipe_page)
        page_recipe_urls = pagination["recipe_urls"]

    if pagination:
        if not recipe_batch_only:
            # Preserve the pre-pagination invariant without hydrating every rich recipe card.
            ensure_unclassified_cookbook_for_recipes(all_recipe_urls)
        recipe_context = recipe_view_batch_context(page_recipe_urls)
    else:
        recipe_context = recipe_rows_context(
            recipe_urls=page_recipe_urls,
            image_variants=("thumb", "card", "detail"),
            include_detail_images=True,
        )
    recipe_rows = recipe_context["recipe_view_rows"]

    if pagination:
        for index, recipe_row in enumerate(recipe_rows, start=pagination["start"] + 1):
            recipe_row["number"] = index
        pagination["next_url"] = (
            url_for(
                "main_bp.recipe_view_section",
                page=pagination["page"] + 1,
                batch="1",
            )
            if pagination["has_more"]
            else ""
        )

    (purchase_mappings, recipe_item_quantities, recipe_item_quantity_sources,
     item_quantities, planner_components) = shopping_row_quantities(
        items, item_state, all_recipe_urls, recipe_page, recipe_rows, recipe_batch_only)

    def list_status(name):
        return _list_food_status(name, item_state, planner_components, list_rules)

    from PushShoppingList.services.shopping_workspace import full_list_rows
    shopping_groups = full_list_rows(items, item_state) if items else []
    shopping_labels = {name: label for row in shopping_groups for name, label in
                       row.get("member_labels", {}).items()}
    shopping_labels.update({row["name"]: row["display_name"] for row in shopping_groups if row.get("display_name")})
    return {
        **recipe_context,
        "items": items,
        "shopping_groups": shopping_groups,
        "shopping_labels": shopping_labels,
        "shopping_section_counts": Counter(row.get("section") for row in shopping_groups),
        "shopping_items": shopping_items_only(items),
        "purchase_mappings": purchase_mappings,
        "item_state": item_state,
        "item_quantities": item_quantities,
        "recipe_item_quantities": recipe_item_quantities,
        "recipe_item_quantity_sources": recipe_item_quantity_sources,
        "recipe_view_pagination": pagination,
        "recipe_view_batch_only": recipe_batch_only,
        "section_counts": section_counts(items),
        "store_view": build_store_view(
            items,
            item_state,
            store_settings["stores"],
            store_settings["enabled_stores"],
        ),
        "available_stores": store_settings["stores"],
        "enabled_stores": store_settings["enabled_stores"],
        "product_choices": product_choices,
        "item_store_price_cells": store_price_cells_for_item,
        "normalize": normalize,
        "is_section_header": is_section_header,
        "food_rule_status": list_status,
    }


def store_options_context():
    store_settings = load_store_settings()
    can_edit_workspace_stores = bool(current_public_user() or is_guest_session())

    if not can_edit_workspace_stores:
        store_settings = clean_store_settings(store_settings)

    nearest_store_results = load_nearest_store_results()

    return {
        "home_address": load_home_address(),
        "home_address_history": load_home_address_history(),
        "nearest_store_results": nearest_store_results,
        "nearest_store_locations": nearest_store_results.get("store_locations", {}),
        "nearest_store_search_radius_miles": format_store_search_radius(
            nearest_store_results.get("search_radius_miles", DEFAULT_STORE_SEARCH_RADIUS_MILES)
        ),
        "available_stores": store_settings["stores"],
        "enabled_stores": store_settings["enabled_stores"],
        "can_toggle_stores": can_edit_workspace_stores,
        "can_edit_store_credentials": can_edit_workspace_stores,
        "store_options_public_view": not can_edit_workspace_stores,
    }


def rules_context():
    store_settings = load_store_settings()
    settings = food_editor_context(with_people=True) if active_user_id() else {"food_rules": load_food_rules()}

    return {
        "home_address": load_home_address(),
        "available_stores": store_settings["stores"],
        "enabled_stores": store_settings["enabled_stores"],
        **settings,
        "rules_display": load_rules_display(),
        "dietary_kinds": DIETARY_KINDS,
    }


def pantry_context():
    recipe_context = recipe_rows_context(
        image_variants=("thumb",),
        include_detail_images=False,
    )
    inventory = load_pantry_inventory()
    pantry_items = pantry_items_for_view(request_local_calendar_date(), inventory=inventory)
    for item in pantry_items:
        item["restriction_marker"] = shopping_item_food_rule_status(item, recipe_context["food_rules"])["marker"]
    pantry_storage_locations = pantry_storage_location_options_for_view()
    pantry_receipt_review = receipt_review(session.get("pantry_receipt_review", {}))

    return {
        **recipe_context,
        "pantry_items": pantry_items,
        "pantry_storage_locations": pantry_storage_locations,
        "pantry_has_removable_storage_locations": any(
            option.get("removable") for option in pantry_storage_locations
        ),
        "pantry_storage_location_values": [
            option["value"] for option in pantry_storage_locations
        ],
        "pantry_store_sections": pantry_store_sections_for_view(),
        "pantry_use_soon_items": pantry_use_soon_items_for_view(items=pantry_items),
        "pantry_recipe_matches": pantry_recipe_matches_for_view(
            recipe_context["recipe_view_rows"],
            [item for item in pantry_items if item["lifecycle_status"]["urgency"] != "expired" and item["status"] != "used"],
        ),
        "pantry_receipt_review": pantry_receipt_review,
        "pantry_receipt_history": receipt_history_for_view(inventory=inventory),
        "pantry_messages": session.pop("pantry_messages", []),
    }


def meal_plan_recipe_option_rows(recipe_urls, recipe_ingredient_data=None):
    recipe_ingredient_data = (
        recipe_ingredient_data
        if isinstance(recipe_ingredient_data, dict)
        else load_recipe_ingredients()
    )
    options = []

    for recipe in recipe_urls or []:
        if not isinstance(recipe, dict):
            continue
        recipe_url = str(recipe.get("url") or "").strip()
        if not recipe_url:
            continue

        recipe_key = normalize_recipe_url_key(recipe_url)
        recipe_meta = recipe_ingredient_data.get(recipe_key, {})
        recipe_meta = recipe_meta if isinstance(recipe_meta, dict) else {}
        recipe_data = load_saved_recipe_output(recipe_url) or {}
        scaling = recipe_scaling_from_data(recipe_data, default_to_common=False) or {}
        raw_scaling = (
            recipe_data.get("scaling")
            if isinstance(recipe_data.get("scaling"), dict)
            else {}
        )
        recipe_yield = (
            recipe_base_servings(recipe_data)
            or raw_scaling.get("base_servings")
            or scaling.get("base_servings")
            or recipe_meta.get("base_servings")
            or recipe_meta.get("servings")
            or recipe.get("base_servings")
            or recipe.get("servings")
        )
        # Request only the selected recipe's thumbnail in the browser; do not
        # generate image variants for the entire recipe picker while rendering.
        cover = recipe_data.get("cover_image", recipe_meta.get("cover_image"))
        cover = cover if isinstance(cover, dict) else {}
        image_url = recipe_cover_image_src(recipe_url, cover)
        if image_url and cover.get("path"):
            image_url = recipe_cover_image_url(recipe_url, variant="thumb")
        options.append({
            "url": recipe_url,
            "name": str(
                recipe.get("name")
                or recipe.get("title")
                or recipe_url
                or "Recipe"
            ).strip(),
            "default_servings": planned_servings_from_yield(recipe_yield) or 1,
            "yield_servings": planned_servings_from_yield(recipe_yield),
            "yield_label": meal_plan_yield_label(recipe_yield),
            "image_url": image_url,
            "image_alt": str(cover.get("alt") or "").strip(),
            "ingredient_requirements": [
                public_requirement(requirement)
                for requirement in ingredient_requirements(recipe_data)
                if requirement["selection_required"]
            ],
        })

    return options


def planner_recipe_names():
    """Cheap, account-scoped index. Yield and ingredient choices belong to the editor."""
    return {
        row["url"]: {"url": row["url"], "name": str(row.get("name") or row.get("title") or row["url"]).strip()}
        for row in recipe_url_rows() if row.get("url")
    }


def library_planning_recipes():
    from PushShoppingList.services.recipe_library_cart import library_rows
    return {row["url"]: row for row in library_rows(recipe_url_rows())}


def matching_planning_recipe(recipes, source_url):
    """Resolve equivalent Preview links to a saved recipe in this viewer's library."""
    try:
        key = normalize_recipe_url_key(source_url)
    except ValueError:
        return None
    if not key:
        return None
    return next((row for url, row in recipes.items() if normalize_recipe_url_key(url) == key), None)


@main_bp.route("/api/meal-plan/recipes", methods=["GET", "POST"])
def planner_recipes():
    if not (current_public_user() or is_guest_session()):
        abort(403)
    validate_master_data_viewer_scope()
    if request.method == "GET":
        rows = list(planner_recipe_names().values())
    else:
        body = request.get_json(silent=True)
        urls = body.get("urls") if isinstance(body, dict) else None
        if not isinstance(urls, list) or not 1 <= len(urls) <= 100 or not all(isinstance(u, str) for u in urls):
            return jsonify(error="Choose up to 100 recipes."), 400
        # A saved plan may reference a recipe no longer in the current collection.
        recipes = library_planning_recipes() if body.get("library") else {
            row["url"]: row for row in recipe_url_rows() if row.get("url")}
        selected = [recipes[url] for url in dict.fromkeys(urls) if url in recipes]
        # Preview can arrive via an equivalent source link (e.g. a trailing slash).
        # Return the saved library URL so subsequent edits use its canonical record.
        if body.get("library") and len(urls) == 1 and not selected:
            match = matching_planning_recipe(recipes, urls[0])
            if match:
                selected.append(match)
        rows = meal_plan_recipe_option_rows(selected) if selected else []
        if body.get("library"):
            from PushShoppingList.services.recipe_library_plan import attach_schedules
            attach_schedules(rows, today=request_local_calendar_date() if body.get("active_only") else None)
        for row in rows:
            row["edit_url"] = recipe_edit_page_url(row["url"]) + "#recipe-preview"
    response = jsonify(recipes=rows)
    response.cache_control.no_store = True
    return response


def mark_planner_prep_recipes(week):
    steps = [step for day in week["prep_steps_by_day"].values() for step in day]
    steps.extend(week.get("unscheduled_prep_batches", []))
    if not steps:
        return
    # Prep can fall in a different week than the meal. Read each missing recipe once.
    inferred = {meal["recipe_url"]: meal.get("ai_inferred", False) for meal in week.get("meals", [])}
    metadata = recipe_metadata_reader(len(steps))
    for step in steps:
        url = step["recipe_url"]
        if url not in inferred:
            inferred[url] = recipe_is_ai_inferred(metadata(url) or {})
        step["ai_inferred"] = inferred[url]


def planner_week_context():
    """Render a calendar without preparing the Home dashboard or the recipe editor."""
    today = request_local_calendar_date()
    try:
        week = meal_plan_for_week(request.args.get("meal_week"), reference_date=today)
    except OverflowError:
        abort(400)
    urls = {normalize_recipe_url_key(row["url"]): row["url"] for row in recipe_url_rows() if row.get("url")}
    cards = {}
    metadata = recipe_metadata_reader(len(week["meals"]))
    for meal in week["meals"]:
        url = urls.get(normalize_recipe_url_key(meal["recipe_url"]))
        if not url:
            meal.update(edit_url="", cover_image={})
            continue
        if url not in cards:
            saved = metadata(url) or {}
            cover = saved.get("cover_image") or {}
            cover = cover if isinstance(cover, dict) else {}
            src = recipe_cover_image_url(url, variant="thumb") if cover.get("path") else recipe_cover_image_src(url, cover)
            cards[url] = dict(edit_url=recipe_edit_page_url(url), cover_image={"src": src, "thumb_url": src},
                              ai_inferred=recipe_is_ai_inferred(saved))
        meal.update(cards[url])
    mark_planner_prep_recipes(week)
    thumbnails = [card["cover_image"]["src"] for card in cards.values()
                  if (card["cover_image"]["src"] or "").startswith("/recipe_cover_image?")]
    return dict(meal_plan=week, planner_only=True, planner_dynamic=True, planner_has_recipes=bool(urls),
                planner_thumbnails=thumbnails[:4], meal_plan_recipe_options=[], initial_app_page="mealPlannerPage")


@main_bp.get("/stores")
def stores_page():
    user = current_public_user()
    if not user:
        return redirect(url_for("main_bp.index", _anchor="storesPage"))
    validate_master_data_viewer_scope()

    response = make_response(render_template(
        "sections/stores_page.html", store_catalog=store_catalog(),
        current_user=user, is_guest_demo=False, app_css_version=static_asset_version("css/app.css"),
        app_js_version=static_asset_version("js/app.js"),
    ))
    response.cache_control.no_store = True
    return response


@main_bp.get("/meal-planner")
def meal_planner_page():
    user = current_public_user()
    if not user:
        return redirect(url_for("main_bp.index", _anchor="mealPlannerPage"))
    validate_master_data_viewer_scope()
    response = make_response(render_template(
        "sections/meal_planner_page.html", **planner_week_context(), planner_document=True,
        current_user=user, is_guest_demo=False, app_css_version=static_asset_version("css/app.css"),
        app_js_version=static_asset_version("js/app.js"),
    ))
    response.cache_control.no_store = True
    return response


@main_bp.get("/api/meal-plan/calendar")
def planner_calendar():
    if not (current_public_user() or is_guest_session()):
        abort(403)
    validate_master_data_viewer_scope()
    response = make_response(render_template("sections/app_workspaces.html", **planner_week_context(),
                                             planner_grid_only=True))
    response.cache_control.no_store = True
    return response


def meal_workspace_context(local_calendar_date, requested_meal_week, *, include_planner,
                           recipe_urls, recipe_ingredient_data, cookbook_assignments, recipe_preview_rows=(),
                           snapshot=None):
    """Home needs the preview. The recipe picker loads independently of both views."""
    if snapshot is None:
        snapshot = load_meal_plan()
    meal_plan = meal_plan_for_week(
        requested_meal_week,
        reference_date=local_calendar_date,
        snapshot=snapshot,
    ) if include_planner else None
    home_meal_plan = meal_plan_home_preview(snapshot, reference_date=local_calendar_date)
    home_preview_meals = [
        meal
        for slot in home_meal_plan["slots"]
        for meal in slot["meals"]
    ]
    meals = [*meal_plan["meals"], *home_preview_meals] if meal_plan else home_preview_meals
    planned_recipe_keys = {
        normalize_recipe_url_key(meal.get("recipe_url"))
        for meal in meals
        if normalize_recipe_url_key(meal.get("recipe_url"))
    }
    preview_recipe_keys = {
        normalize_recipe_url_key(recipe.get("url"))
        for recipe in recipe_preview_rows
        if normalize_recipe_url_key(recipe.get("url"))
    }
    missing_planned_recipe_keys = planned_recipe_keys - preview_recipe_keys
    planned_recipe_rows = [
        recipe
        for recipe in recipe_urls
        if normalize_recipe_url_key(recipe.get("url")) in missing_planned_recipe_keys
    ]
    planned_preview_rows = (
        recipe_url_log_rows(
            planned_recipe_rows,
            cookbook_assignments,
            image_variants=("card", "thumb"),
            recipe_ingredient_data=recipe_ingredient_data,
            include_review=False,
        )
        if planned_recipe_rows
        else []
    )
    recipe_preview_by_key = {
        normalize_recipe_url_key(recipe.get("url")): recipe
        for recipe in [*recipe_preview_rows, *planned_preview_rows]
        if normalize_recipe_url_key(recipe.get("url"))
    }
    for meal in meals:
        preview = recipe_preview_by_key.get(normalize_recipe_url_key(meal["recipe_url"]), {})
        meal["cover_image"] = preview.get("cover_image") or {}
        meal["ai_inferred"] = recipe_is_ai_inferred(preview)
        linked_recipe_url = str(preview.get("url") or "").strip()
        meal["edit_url"] = recipe_edit_page_url(linked_recipe_url)
    if meal_plan:
        mark_planner_prep_recipes(meal_plan)

    return {
        "home_today": local_calendar_date.isoformat(),
        "meal_plan": meal_plan,
        "home_meal_plan": home_meal_plan,
        "meal_plan_recipe_options": [],
        "planner_dynamic": True, "planner_has_recipes": bool(recipe_urls),
    }


@main_bp.get("/api/meal-plan/workspace")
def meal_workspace_route():
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in to view your plan."}), 403
    validate_master_data_viewer_scope()
    if request.args.get("calendar") == "1":
        response = make_response(render_template("sections/app_workspaces.html", **planner_week_context()))
        response.cache_control.no_store = True
        return response
    preview_only = request.args.get("preview") == "1"
    context = meal_workspace_context(
        request_local_calendar_date(), request.args.get("meal_week", ""),
        include_planner=not preview_only, recipe_urls=recipe_url_rows(),
        recipe_ingredient_data=load_recipe_ingredients(),
        cookbook_assignments=cookbook_recipe_index().get("assignments", {}),
    )
    return render_template("sections/meal_workspace_update.html", **context, planner_only=True)


def shell_context(active_public_user=None):
    from PushShoppingList.services import recipe_library_index
    from PushShoppingList.services.shopping_workspace import current_item_count
    items = load_items()
    recipe_urls = recipe_url_rows()
    recipe_ingredient_data = load_recipe_ingredients()
    recipe_cookbook_index = cookbook_recipe_index()
    cookbook_assignments = recipe_cookbook_index.get("assignments", {})
    active_recipe_keys = {
        normalize_recipe_url_key(recipe.get("url"))
        for recipe in recipe_urls
        if isinstance(recipe, dict) and normalize_recipe_url_key(recipe.get("url"))
    }
    food_rules = load_food_rules() if recipe_urls else None
    recipe_preview_rows = recipe_url_log_rows(
        recipe_urls[:4],
        cookbook_assignments,
        food_rules=food_rules,
        projection=recipe_library_index.recent_projection(food_rules) if recipe_urls else None,
        image_variants=("card", "thumb"),
        recipe_ingredient_data=recipe_ingredient_data,
        library=True,
    )
    recent_cards = [row.pop("library_card") for row in recipe_preview_rows]
    apply_cookbook_assignments_to_recipe_rows(recent_cards, cookbook_assignments)
    # Recent Recipes and Upcoming Meal Plan should describe the same schedule.
    plan = load_meal_plan()
    recent_today = _attach_recipe_membership(recent_cards, recipe_urls[:4], items=items, plan=plan)
    # Home needs the same display fields, without the full ingredient search index.
    for card in recent_cards:
        card["has_ingredients"] = bool(card.pop("ingredients", None))
        card.pop("search_terms", None)
    # The shell only needs names and counts. Grouping every recipe by every
    # menu sort belongs to the full cookbook editor, not initial navigation.
    cookbook_view_data = {"cookbooks": [
        {"id": book["id"], "name": book["name"], "is_unclassified": is_unclassified_cookbook(book),
         "recipe_count": len(book["recipes"]), "recipes": []}
        for book in recipe_cookbook_index["cookbooks"]
    ]}
    store_settings = load_store_settings(include_credentials=False)
    pantry_items = pantry_items_for_view(request_local_calendar_date(), include_receipts=False)
    requested_meal_week = str(request.args.get("meal_week") or "").strip()
    meal_context = meal_workspace_context(
        request_local_calendar_date(), requested_meal_week, include_planner=bool(requested_meal_week),
        recipe_urls=recipe_urls, recipe_ingredient_data=recipe_ingredient_data,
        cookbook_assignments=cookbook_assignments, recipe_preview_rows=recipe_preview_rows, snapshot=plan,
    )
    pantry_running_low = [
        item
        for item in pantry_items
        if str(item.get("status") or "").lower() in {"running low", "low", "out of stock"}
        or item.get("running_low")
    ]
    pantry_expiring_soon = [
        item
        for item in pantry_items
        if (item.get("lifecycle_status") or {}).get("urgency")
        in {"expired", "urgent", "soon"}
    ]
    pantry_out_of_stock = [
        item
        for item in pantry_items
        if str(item.get("status") or "").lower() == "out of stock"
    ]
    # The existing low-stock total includes empty items. Keep the two alerts distinct.
    pantry_alerts = [
        (label, rows) for label, rows in (
            ("Expired", [item for item in pantry_expiring_soon if item["lifecycle_status"]["urgency"] == "expired"]),
            ("Expiring soon", [item for item in pantry_expiring_soon if item["lifecycle_status"]["urgency"] != "expired"]),
            ("Running low", [item for item in pantry_running_low if str(item.get("status")).lower() != "out of stock"]),
            ("Out of stock", pantry_out_of_stock),
        ) if rows
    ]
    actor_user_id = str((active_public_user or {}).get("user_id") or "").strip()
    actor_guest_session_id = str(active_guest_session_id() or "").strip()
    home_recent_imports = []
    if actor_user_id or actor_guest_session_id:
        existing_urls = [row["url"] for row in recipe_urls if isinstance(row, dict) and row.get("url")]
        home_recent_imports = home_recent_import_rows([
            job_for_client(job, existing_recipe_urls=existing_urls)
            for job in recent_jobs(
                user_id=actor_user_id,
                guest_session_id=actor_guest_session_id,
                limit=3,
                job_types=HOME_IMPORT_JOB_TYPES,
            )
        ])

    return {
        **shared_page_context(active_public_user),
        "items": items,
        "shopping_count": current_item_count(items, load_item_state()),
        "recent_recipe_cards": recent_cards,
        "recent_today": recent_today,
        "recipe_pdfs_css_version": static_asset_version("css/recipe-pdfs.css"),
        "recipe_pdfs_js_version": static_asset_version("js/recipe-pdfs.js"),
        "mobile_recipes_css_version": static_asset_version("css/mobile-recipes.css"),
        "mobile_recipes_js_version": static_asset_version("js/mobile-recipes.js"),
        "mobile_cookbooks_css_version": static_asset_version("css/mobile-cookbooks.css"),
        "mobile_cookbooks_js_version": static_asset_version("js/mobile-cookbooks.js"),
        "library_css_version": static_asset_version("css/recipe-library.css"),
        "library_js_version": static_asset_version("js/recipe-library.js"),
        "pantry_css_version": static_asset_version("css/pantry-workspace.css"),
        "pantry_js_version": static_asset_version("js/pantry-workspace.js"),
        "cleanup_css_version": static_asset_version("css/pantry-cleanup.css"),
        "cleanup_js_version": static_asset_version("js/pantry-cleanup.js"),
        "receipts_js_version": static_asset_version("js/pantry-receipts.js"),
        "receipts_css_version": static_asset_version("css/pantry-receipts.css"),
        "settings_css_version": static_asset_version("css/settings-workspace.css"),
        "settings_js_version": static_asset_version("js/settings-workspace.js"),
        "receipt_storage_js_version": static_asset_version("js/receipt-storage.js"),
        "tickets_js_version": static_asset_version("js/feedback-tickets.js"),
        "management_js_version": static_asset_version("js/user-management.js"),
        "management_css_version": static_asset_version("css/user-management.css"),
        "intake_js_version": static_asset_version("js/feedback-intake.js"),
        "intake_css_version": static_asset_version("css/feedback-intake.css"),
        "tickets_css_version": static_asset_version("css/feedback-tickets.css"),
        "feedback_js_version": static_asset_version("js/feedback-attachments.js"),
        "feedback_css_version": static_asset_version("css/feedback-attachments.css"),
        "home_address_css_version": static_asset_version("css/home-address.css"),
        "home_address_js_version": static_asset_version("js/home-address.js"),
        "home_recent_imports": home_recent_imports,
        "recipe_collection_breakdown": recipe_collection_breakdown(
            recipe_urls,
            records_by_key=recipe_cookbook_index.get("records_by_key", {}),
        ),
        "recipe_top_ingredients": recipe_top_ingredient_rows(
            recipe_urls,
            recipe_ingredient_data=recipe_ingredient_data,
        ),
        "current_recipe_count": len(recipe_urls),
        "cookbook_view": cookbook_view_data,
        "cookbook_count": len(cookbook_view_data.get("cookbooks", [])),
        "cookbook_recipe_count": sum(
            1 for recipe_key in active_recipe_keys if recipe_key in cookbook_assignments
        ),
        "available_stores": store_settings["stores"],
        "enabled_stores": store_settings["enabled_stores"],
        "home_address": load_home_address(),
        "home_address_history": load_home_address_history(),
        "home_address_history_limit": MAX_HOME_ADDRESS_HISTORY,
        "pantry_preview_items": pantry_items[:5],
        "pantry_use_soon_items": pantry_expiring_soon[:5],
        "pantry_alerts": pantry_alerts,
        **meal_context,
        "pantry_summary": {
            "total": len(pantry_items),
            "running_low": len(pantry_running_low),
            "expiring_soon": len(pantry_expiring_soon),
            "out_of_stock": len(pantry_out_of_stock),
        },
        "initial_app_page": "mealPlannerPage" if requested_meal_week else "",
        "settings_legal_documents": [
            (endpoint, get_legal_document(slug)) for slug, endpoint in LEGAL_PAGE_ENDPOINTS.items()
        ],
        "family_members_css_version": static_asset_version("css/family-members.css"),
        "family_members_js_version": static_asset_version("js/family-members.js"),
        "family_selection_js_version": static_asset_version("js/family-selection.js"),
        "family_group_selection_js_version": static_asset_version("js/family-group-selection.js"),
        "alias_js": static_asset_version("js/master-data-alias-editor.js"),
    }


def int_query_arg(name, default, minimum=None, maximum=None):
    try:
        value = int(request.args.get(name, default))
    except (TypeError, ValueError):
        value = default

    if minimum is not None:
        value = max(minimum, value)
    if maximum is not None:
        value = min(maximum, value)

    return value


def master_data_short_user_id(user_id):
    user_id = str(user_id or "").strip()
    if len(user_id) <= 18:
        return user_id
    return f"{user_id[:10]}...{user_id[-6:]}"


def master_data_user_identity(user_id, user=None):
    user_id = str(user_id or "").strip()
    short_id = master_data_short_user_id(user_id)
    email = str((user or {}).get("email") or "").strip()

    if user:
        display_name = user_display_name(user) or email or str(user.get("username") or "").strip() or user_id
    elif user_id == recipe_master_data.LOCAL_USER_ID:
        display_name = "Local recipe data"
    elif user_id.startswith("guest:"):
        display_name = "Guest session"
    elif user_id:
        display_name = "Unknown user"
    else:
        display_name = "Unknown user"

    email_detail = email if email.lower() != display_name.lower() else ""
    label_parts = [part for part in (display_name, email_detail, short_id) if part]
    return {
        "user_id": user_id,
        "short_id": short_id,
        "display_name": display_name,
        "email": email,
        "email_detail": email_detail,
        "label": " - ".join(label_parts),
    }


def master_data_user_identity_lookup(user_ids):
    normalized_ids = {
        str(user_id or "").strip()
        for user_id in user_ids
        if str(user_id or "").strip()
    }
    users_by_id = {
        str(user.get("user_id") or ""): user
        for user in load_users().get("users", [])
        if isinstance(user, dict) and str(user.get("user_id") or "")
    }
    return {
        user_id: master_data_user_identity(user_id, users_by_id.get(user_id))
        for user_id in sorted(normalized_ids)
    }


def master_data_date_label(value):
    raw_value = str(value or "").strip()
    if not raw_value:
        return "Unknown"
    try:
        parsed = datetime.fromisoformat(raw_value.replace("Z", "+00:00"))
    except ValueError:
        return raw_value
    return f"{parsed.strftime('%b')} {parsed.day}, {parsed.year}"


def enrich_master_data_rows_with_users(rows, user_identities):
    enriched = []
    for row in rows:
        row_data = dict(row)
        user_id = str(row_data.get("user_id") or "").strip()
        row_data["user_identity"] = user_identities.get(user_id) or master_data_user_identity(user_id)
        row_data["updated_at_label"] = master_data_date_label(row_data.get("updated_at"))
        row_data["created_at_label"] = master_data_date_label(row_data.get("created_at"))
        enriched.append(row_data)
    return enriched


def master_data_query_values(values, name):
    if hasattr(values, "getlist"):
        return list(values.getlist(name))
    if isinstance(values, dict):
        value = values.get(name)
        return list(value) if isinstance(value, (list, tuple)) else [value] if value is not None else []

    found = []
    for key, value in values or ():
        if str(key) == name:
            found.append(value)
    return found


def master_data_registered_user_ids():
    return {
        str(user.get("user_id") or "")
        for user in load_users().get("users", [])
        if isinstance(user, dict) and str(user.get("user_id") or "")
    }


def validate_master_data_target_scope(is_admin, values=None, *, allow_admin_scope=True):
    """Resolve an optional admin target without changing viewer authority."""

    values = request.args if values is None else values
    target_values = master_data_query_values(values, "user_id")
    if len(target_values) > 1:
        abort(400)

    current_scope_user_id = recipe_master_data.scoped_recipe_user_id()
    requested_user_id = str(target_values[0] or "").strip() if target_values else ""
    requested_scope = str(
        (master_data_query_values(values, "scope") or ["mine"])[0] or "mine"
    ).strip().lower()
    scope_was_supplied = bool(master_data_query_values(values, "scope"))

    mine = {
        "user_id": current_scope_user_id,
        "include_all_users": False,
        "scope": "mine",
        "current_scope_user_id": current_scope_user_id,
    }
    if not is_admin or not allow_admin_scope:
        return mine

    if requested_scope == "all":
        return {
            "user_id": "",
            "include_all_users": True,
            "scope": "all",
            "current_scope_user_id": current_scope_user_id,
        }

    # Before explicit scopes were introduced, generated admin bookmarks used
    # only ?user_id=<target>. Preserve those bookmarks without making user_id
    # authoritative for non-admin sessions.
    legacy_user_scope = bool(requested_user_id and not scope_was_supplied)
    if requested_scope == "user" or legacy_user_scope:
        if not requested_user_id or requested_user_id not in master_data_registered_user_ids():
            abort(400)
        return {
            "user_id": requested_user_id,
            "include_all_users": False,
            "scope": "user",
            "current_scope_user_id": current_scope_user_id,
        }

    return mine


def master_data_scope(is_admin, *, record_type=None):
    return validate_master_data_target_scope(
        is_admin, request.args, allow_admin_scope=record_type != "equipment",
    )


def build_canonical_master_data_url(
    page,
    *,
    parameters=None,
    scope_info=None,
    overrides=None,
):
    scope_info = scope_info or {
        "scope": "mine",
        "user_id": recipe_master_data.scoped_recipe_user_id(),
    }
    viewer_user_id = str(scope_info.get("viewer_user_id") or active_user_id() or "")
    if is_guest_session():
        viewer_user_id = ""
    return master_data_url_service.build_master_data_url(
        page,
        parameters=parameters,
        viewer_user_id=viewer_user_id,
        scope=scope_info.get("scope") or "mine",
        target_user_id=(
            scope_info.get("user_id")
            if scope_info.get("scope") == "user"
            else ""
        ),
        overrides=overrides,
        base_path=url_for(MASTER_DATA_PAGE_ENDPOINTS[page]),
    )


def canonicalize_master_data_redirect_url(
    redirect_url,
    *,
    default_page="ingredients",
    fallback_scope_info=None,
):
    """Return a safe canonical page URL for mutation responses."""

    raw_url = str(redirect_url or "").strip()
    parsed = urlparse(raw_url)
    page_by_path = {
        url_for(endpoint): page
        for page, endpoint in MASTER_DATA_PAGE_ENDPOINTS.items()
    }
    page = page_by_path.get(parsed.path) if not parsed.scheme and not parsed.netloc else None
    parameters = parse_qsl(parsed.query, keep_blank_values=True) if page else None

    if page:
        scope_info = validate_master_data_target_scope(
            is_admin_user(current_public_user()),
            parameters,
            allow_admin_scope=page not in {
                "equipment",
                "store_sections",
                "units",
                "types",
                "cuisine_categories",
            },
        )
    else:
        page = default_page
        scope_info = fallback_scope_info or {
            "scope": "mine",
            "user_id": recipe_master_data.scoped_recipe_user_id(),
            "current_scope_user_id": recipe_master_data.scoped_recipe_user_id(),
        }

    scope_info = dict(scope_info)
    scope_info["viewer_user_id"] = active_user_id()
    return build_canonical_master_data_url(
        page,
        parameters=parameters,
        scope_info=scope_info,
    )


def validate_canonical_master_data_page_request(page, *, allow_admin_scope=True):
    """Validate the viewer and return the canonical target scope/redirect."""

    session_viewer_user_id = validate_master_data_viewer_scope()

    active_public_user = current_public_user()
    scope_info = validate_master_data_target_scope(
        is_admin_user(active_public_user),
        request.args,
        allow_admin_scope=allow_admin_scope,
    )
    scope_info["viewer_user_id"] = session_viewer_user_id

    canonical_url = build_canonical_master_data_url(
        page,
        parameters=request.args,
        scope_info=scope_info,
    )
    requested_url = request.full_path[:-1] if request.full_path.endswith("?") else request.full_path
    if requested_url != canonical_url:
        return scope_info, redirect(canonical_url)
    return scope_info, None


def ingredient_duplicate_review_workspace(active_public_user, values):
    values = values if isinstance(values, dict) or hasattr(values, "get") else {}
    scope_info = validate_master_data_target_scope(
        is_admin_user(active_public_user),
        values,
    )
    return "" if scope_info["scope"] == "all" else scope_info["user_id"]


def master_data_form_scope(*, record_type=None):
    scope_info = validate_master_data_target_scope(
        is_admin_user(current_public_user()),
        request.form,
        allow_admin_scope=record_type != "equipment",
    )
    scope_info["viewer_user_id"] = active_user_id()
    return scope_info


MASTER_PAGE_SIZES = (50, 100, 250, 500)


def master_batch_ids():
    raw = request.headers.get("X-Master-Row-Ids")
    if raw is None:
        return []
    parts = raw.split(",")
    if len(parts) > 50 or any(
        not part.isascii() or not part.isdecimal() or len(part) > 19
        or not 0 < int(part) < 2**63 for part in parts
    ):
        abort(400)
    ids = [int(part) for part in parts]
    if len(set(ids)) != len(ids):
        abort(400)
    return ids


def master_thumbnail(url):
    if url and url.startswith("/static/"):
        source = image_variant_service.local_static_image_path(url)
        thumb = source and image_variant_service.ready_webp_variant(source, "thumb")
        if thumb:
            return image_variant_service.static_url_for_path(thumb) or url
    return url


def master_data_context(record_type, scope_info=None):
    config = MASTER_DATA_PAGE_CONFIG[record_type]
    active_public_user = current_public_user()
    is_admin = is_admin_user(active_public_user)
    status = recipe_master_data.recipe_master_db_status()
    search = recipe_master_data.clean_text(request.args.get("search"))
    sort = str(request.args.get("sort") or "updated_at_desc").strip()
    if sort not in recipe_master_data.MASTER_RECORD_SORTS:
        sort = "updated_at_desc"
    if record_type not in {"ingredients", "equipment"} and sort == "manual_order":
        sort = "updated_at_desc"
    display_key = f"master_{record_type}_{active_user_id()}"
    saved = request.cookies.get(display_key, "all")
    if saved not in {str(n) for n in MASTER_PAGE_SIZES}:
        saved = "all"
    size = request.args.get("limit", "100" if "page" in request.args else saved)
    continuous = size == "all"
    limit = int_query_arg("limit", int(saved) if saved != "all" else 100, minimum=1, maximum=500)
    page = 1 if continuous else int_query_arg("page", 1, minimum=1)
    batch_ids = master_batch_ids()
    manifest = []
    offset = (page - 1) * limit
    if record_type == "equipment":
        # Equipment is always an active-workspace surface, including for admins.
        scope_info = master_data_scope(is_admin, record_type=record_type)
        scope_info["viewer_user_id"] = active_user_id()
    else:
        scope_info = scope_info or master_data_scope(is_admin)
    store_section = ""
    store_section_details = []
    if record_type == "ingredients":
        store_section_details = recipe_master_data.ingredient_store_section_details(
            user_id=scope_info["user_id"] or scope_info["current_scope_user_id"],
        )
        store_section = recipe_master_data.ingredient_store_section_from_source(
            request.args.get("store_section"),
            user_id=scope_info["user_id"] or scope_info["current_scope_user_id"],
        )
    equipment_section = ""
    if record_type == "equipment":
        equipment_section = recipe_master_data.equipment_section_from_source(
            request.args.get("equipment_section")
        )

    rows = []
    total_count = 0
    equipment_type_counts = {}
    equipment_summary = {
        "total_count": 0,
        "type_count": 0,
        "in_use_count": 0,
        "unused_count": 0,
    }
    available_user_ids = []
    edit_key = {"ingredients": "edit_ingredient_id", "equipment": "edit_equipment_id"}.get(record_type)
    if batch_ids and (not continuous or edit_key in request.args):
        abort(400)
    if edit_key and edit_key in request.args:
        # An exact link from a recipe must work even beyond the first page.
        rows = recipe_master_data.list_master_records(
            record_type, record_id=request.args[edit_key],
            user_id=scope_info["user_id"], include_all_users=scope_info["include_all_users"],
        )
        if not rows:
            abort(404, description="Equipment record was not found." if record_type == "equipment" else "Ingredient record was not found.")
        total_count = page = 1
        offset = 0
    elif status["exists"]:
        filters = dict(
            user_id=scope_info["user_id"], search=search,
            include_all_users=scope_info["include_all_users"],
            store_section=store_section if record_type == "ingredients" else None,
            equipment_section=equipment_section if record_type == "equipment" else None,
        )
        if continuous:
            # Use stable IDs, not moving offsets. Every fetch reapplies the
            # authenticated workspace and all search and section restrictions.
            if not batch_ids:
                manifest = recipe_master_data.list_master_records(
                    record_type, **filters, sort=sort, index_only=True,
                )
                if record_type == "ingredients":
                    sections = [section["section_key"] for section in store_section_details]
                    for entry in manifest:
                        if entry["store_section"] not in sections:
                            entry["store_section"] = recipe_master_data.clean_ingredient_store_section(entry["store_section"])
                    field = "store_section"
                else:
                    sections = recipe_master_data.equipment_section_options()
                    field = "equipment_section"
                    for entry in manifest:
                        entry[field] = recipe_master_data.clean_equipment_section(entry[field])
                rank = {key: i for i, key in enumerate(sections)}
                manifest.sort(key=lambda entry: rank.get(entry[field], len(rank)))
            ids = batch_ids or [entry["id"] for entry in manifest[:14]]
            rows = recipe_master_data.list_master_records(
                record_type, **filters, record_ids=ids, limit=50, sort=sort,
            ) if ids else []
            total_count = len(manifest) if not batch_ids else len(rows)
        else:
            rows = config["list_func"](**filters, limit=limit, offset=offset, sort=sort)
            total_count = config["count_func"](**filters)
        if record_type == "equipment" and not batch_ids:
            equipment_type_counts = recipe_master_data.equipment_type_counts(
                user_id=scope_info["user_id"],
                search=search,
                include_all_users=scope_info["include_all_users"],
                equipment_section=equipment_section,
            )
            equipment_summary = recipe_master_data.equipment_summary_counts(
                user_id=scope_info["user_id"],
                include_all_users=scope_info["include_all_users"],
            )
        if is_admin and record_type != "equipment" and not batch_ids:
            registered_user_ids = master_data_registered_user_ids()
            available_user_ids = [
                user_id
                for user_id in recipe_master_data.recipe_master_user_ids()
                if user_id in registered_user_ids
            ]

    latest_ingredient_merge = None
    latest_store_section_reclassification = None
    if (
        status["exists"] and not batch_ids
        and record_type == "ingredients"
        and scope_info["scope"] != "all"
        and scope_info["user_id"]
    ):
        latest_ingredient_merge = recipe_master_data.latest_undoable_ingredient_merge(
            scope_info["user_id"]
        )
        latest_store_section_reclassification = (
            recipe_master_data.latest_undoable_ingredient_store_section_reclassification(
                scope_info["user_id"]
            )
        )

    total_pages = 1 if continuous else max(1, (total_count + limit - 1) // limit)
    if page > total_pages:
        page = total_pages
        offset = (page - 1) * limit
        if total_count:
            rows = config["list_func"](
                user_id=scope_info["user_id"],
                search=search,
                limit=limit,
                offset=offset,
                sort=sort,
                include_all_users=scope_info["include_all_users"],
                store_section=store_section if record_type == "ingredients" else None,
                equipment_section=equipment_section if record_type == "equipment" else None,
            )

    user_ids_for_labels = set(available_user_ids)
    user_ids_for_labels.update(str(row.get("user_id") or "").strip() for row in rows)
    user_ids_for_labels.add(scope_info["current_scope_user_id"])
    if scope_info["user_id"]:
        user_ids_for_labels.add(scope_info["user_id"])
    user_identities = master_data_user_identity_lookup(user_ids_for_labels)
    rows = enrich_master_data_rows_with_users(rows, user_identities)
    for row in rows:
        row["thumbnail_url"] = master_thumbnail(row.get("image_url"))
    if record_type == "equipment":
        action_details = equipment_registry.equipment_action_details(rows)
        visible_counts = {}
        for row in rows:
            key = (row["user_id"], row["equipment_section"])
            visible_counts[key] = visible_counts.get(key, 0) + 1
        for row in rows:
            row.update(action_details.get(int(row["id"]), {}))
            row["order_enabled"] = bool(sort == "manual_order" and not search and
                ((continuous and edit_key not in request.args) or
                 visible_counts[(row["user_id"], row["equipment_section"])] == row["section_count"]))
    if record_type == "ingredients":
        deletion_details = ingredient_deletion.ingredient_deletion_details(rows)
        # Merge targets belong to the source workspace, regardless of the
        # current search, section filter, or page of visible ingredients.
        workspace_ingredient_counts = {
            user_id: recipe_master_data.count_ingredients(user_id=user_id)
            for user_id in {row["user_id"] for row in rows}
        }
        for row in rows:
            row.update(deletion_details.get(int(row["id"]), {}))
            if not is_admin and row["user_id"] != scope_info["current_scope_user_id"]:
                row["merge_blocked_reason"] = "You can only merge ingredients in your workspace."
            elif workspace_ingredient_counts[row["user_id"]] < 2:
                row["merge_blocked_reason"] = (
                    "Add another ingredient in this workspace before merging duplicates."
                )
            else:
                row["merge_blocked_reason"] = ""
            row["can_merge"] = not row["merge_blocked_reason"]
    available_users = [
        user_identities.get(str(user_id or "").strip()) or master_data_user_identity(user_id)
        for user_id in available_user_ids
    ]
    current_scope_user = (
        user_identities.get(scope_info["current_scope_user_id"])
        or master_data_user_identity(scope_info["current_scope_user_id"])
    )
    scope_user = (
        user_identities.get(scope_info["user_id"])
        or master_data_user_identity(scope_info["user_id"])
    )

    endpoint = MASTER_DATA_PAGE_ENDPOINTS[record_type]
    page_name = record_type
    canonical_overrides = {
        "search": search or None,
        "sort": sort,
        "limit": "all" if continuous else limit,
        "store_section": store_section if record_type == "ingredients" else None,
        "equipment_section": equipment_section if record_type == "equipment" else None,
    }
    prev_url = None
    next_url = None
    if page > 1:
        prev_url = build_canonical_master_data_url(
            page_name,
            parameters=request.args,
            scope_info=scope_info,
            overrides={**canonical_overrides, "page": page - 1},
        )
    if page < total_pages:
        next_url = build_canonical_master_data_url(
            page_name,
            parameters=request.args,
            scope_info=scope_info,
            overrides={**canonical_overrides, "page": page + 1},
        )
    current_url = build_canonical_master_data_url(
        page_name,
        parameters=request.args,
        scope_info=scope_info,
        overrides={
            **canonical_overrides,
            "page": page if page > 1 else None,
        },
    )

    ingredient_url = build_canonical_master_data_url(
        "ingredients",
        parameters=request.args,
        scope_info=scope_info,
        overrides={"equipment_section": None, "limit": None, "page": None},
    )
    equipment_url = build_canonical_master_data_url(
        "equipment",
        parameters=request.args,
        scope_info=scope_info,
        overrides={"store_section": None, "limit": None, "page": None},
    )

    row_groups = []
    if record_type == "ingredients":
        actor = active_user_id()
        if actor and rows and is_admin_user(current_public_user()):
            from PushShoppingList.services import condition_ingredients
            conditions, _, food = condition_library.admin_catalog(with_food=True)
            associations = condition_ingredients.reverse(
                conditions, food, actor, {row["id"] for row in rows if row.get("user_id") == actor},
            )
            for row in rows:
                if row.get("user_id") == actor:
                    row["condition_links"] = associations.get(row["id"], [])
        visible_groups = {}
        for row in rows:
            key = (row["user_id"], row["store_section"])
            visible_groups[key] = visible_groups.get(key, 0) + 1
        for row in rows:
            row["order_enabled"] = bool(
                sort == "manual_order" and not search and scope_info["scope"] != "all"
                and ((continuous and edit_key not in request.args) or
                     visible_groups[(row["user_id"], row["store_section"])] == row["section_count"])
            )
    initial_count = len(rows)
    if manifest:
        loaded = {row["id"]: row for row in rows}
        rows = []
        # Large lists reserve height in blocks rather than creating thousands
        # of empty table rows before the first paint. Never span a heading.
        pack_size = 20 if total_count > 500 and sort != "manual_order" else 1
        for entry in manifest:
            if entry["id"] in loaded:
                rows.append(loaded[entry["id"]])
            elif (rows and rows[-1].get("pending") and rows[-1][field] == entry[field]
                  and len(rows[-1]["ids"]) < pack_size):
                rows[-1]["ids"].append(entry["id"])
            else:
                rows.append(dict(entry, pending=True, ids=[entry["id"]]))
    if record_type == "ingredients" and rows and not store_section:
        for section_detail in store_section_details:
            section = section_detail["section_key"]
            section_rows = [
                row
                for row in rows
                if row["store_section"] == section
            ]
            if section_rows:
                default_display_name = (
                    recipe_master_data.INGREDIENT_STORE_SECTION_DISPLAY_NAMES.get(section)
                )
                display_name = section_detail["display_name"]
                row_groups.append({
                    "section": (
                        section
                        if display_name == default_display_name
                        else display_name
                    ),
                    "section_key": section,
                    "rows": section_rows,
                })
    elif record_type == "equipment" and rows:
        for section in recipe_master_data.equipment_section_options():
            section_rows = [
                row
                for row in rows
                if recipe_master_data.clean_equipment_section(row.get("equipment_section")) == section
            ]
            if section_rows:
                row_groups.append({
                    "section": section,
                    "count": equipment_type_counts.get(section, 0),
                    "rows": section_rows,
                })

    equipment_review_tenant = (
        str(scope_info.get("user_id") or "").strip()
        if scope_info.get("scope") != "all"
        else ""
    )
    equipment_review_enabled = bool(
        record_type == "equipment"
        and not batch_ids
        and equipment_review_tenant
        and recipe_equipment_requirements.structured_equipment_ui_enabled(
            equipment_review_tenant
        )
    )
    equipment_review_queue = (
        recipe_equipment_requirements.structured_equipment_review_queue(
            equipment_review_tenant
        )
        if equipment_review_enabled
        else []
    )

    return {
        "record_type": record_type,
        "title": config["title"],
        "empty_label": config["empty_label"],
        "route_endpoint": endpoint,
        "rows": rows,
        "row_groups": row_groups,
        "total_count": total_count,
        "page": page,
        "total_pages": total_pages,
        "limit": "all" if continuous else limit,
        "batch": bool(batch_ids),
        "initial_count": initial_count,
        "display_key": display_key,
        "offset": offset,
        "search": search,
        "sort": sort,
        "store_section": store_section,
        "store_section_options": [
            section["section_key"]
            for section in store_section_details
        ],
        "store_section_labels": {
            section["section_key"]: section["display_name"]
            for section in store_section_details
        },
        "store_section_icons": {section["section_key"]: section["icon"] for section in store_section_details},
        "equipment_section": equipment_section,
        "equipment_summary": equipment_summary,
        "equipment_review_enabled": equipment_review_enabled and bool(equipment_review_queue),
        # Phase 4B intentionally exposes no review-write endpoint. The controls
        # remain disabled even if a review-write environment value is present.
        "equipment_review_writes_enabled": False,
        "equipment_review_queue": equipment_review_queue,
        "equipment_section_options": recipe_master_data.equipment_section_options()
        if record_type == "equipment"
        else [],
        "group_by_store_section": bool(record_type == "ingredients" and not store_section),
        "group_by_equipment_section": record_type == "equipment",
        "table_column_count": 6,
        "sort_options": [
            {"value": "updated_at_desc", "label": "Updated At"},
            {"value": "usage_count_desc", "label": "Usage Count"},
            {"value": "name_asc", "label": "Name"},
        ] + [{"value": "manual_order", "label": "Manual Order"}],
        "limit_options": MASTER_PAGE_SIZES,
        "db_status": status,
        "is_admin": is_admin,
        "scope": scope_info["scope"],
        "viewer_user_id": scope_info.get("viewer_user_id") or active_user_id(),
        "scope_user_id": scope_info["user_id"],
        "current_scope_user_id": scope_info["current_scope_user_id"],
        "available_user_ids": available_user_ids,
        "available_users": available_users,
        "current_scope_user": current_scope_user,
        "scope_user": scope_user,
        "messages": [] if batch_ids else (
            session.pop("equipment_master_data_messages", [])
            if record_type == "equipment"
            else session.pop("recipe_master_data_messages", [])
        ),
        "navigation_urls": {"ingredients": ingredient_url, "equipment": equipment_url},
        "backfill_status_url": url_for("main_bp.recipe_master_data_backfill_status_route"),
        "image_generation_url": url_for("main_bp.recipe_master_data_generate_missing_images_route"),
        "image_generation_status_url": url_for("main_bp.recipe_master_data_image_generation_status_route"),
        "ingredient_duplicate_scan_url": url_for("main_bp.ingredient_duplicate_scan_route"),
        "ingredient_duplicate_reviews_url": url_for("main_bp.ingredient_duplicate_reviews_route"),
        "ingredient_duplicate_review_history_url": url_for(
            "main_bp.ingredient_duplicate_review_history_route"
        ),
        "ingredient_duplicate_decision_url": url_for(
            "main_bp.ingredient_duplicate_decision_route",
            review_id=0,
        ),
        "ingredient_duplicate_ai_second_opinion_url": url_for(
            "main_bp.ingredient_duplicate_ai_second_opinion_route",
            review_id=0,
        ),
        "ingredient_duplicate_bulk_decision_url": url_for(
            "main_bp.ingredient_duplicate_bulk_decision_route"
        ),
        "ingredient_duplicate_restore_decision_url": url_for(
            "main_bp.ingredient_duplicate_restore_decision_route",
            review_id=0,
        ),
        "ingredient_merge_undo_url": url_for(
            "main_bp.undo_ingredient_master_merge_route"
        ),
        "ingredient_merge_undo_preview_url": url_for(
            "main_bp.preview_ingredient_master_merge_undo_route"
        ),
        "latest_ingredient_merge": latest_ingredient_merge,
        "ingredient_store_section_undo_url": url_for(
            "main_bp.undo_misc_ingredient_reclassification_route"
        ),
        "latest_store_section_reclassification": latest_store_section_reclassification,
        "ingredient_reference_url": url_for(
            "main_bp.master_data_record_references_route",
            record_type="ingredients",
            record_id=0,
        ),
        "current_url": current_url,
        "prev_url": prev_url,
        "next_url": next_url,
    }


def render_master_data_page(record_type, scope_info):
    response = make_response(render_template(
        "master_data.html",
        master_data=master_data_context(record_type, scope_info),
        current_user=current_public_user(),
        is_guest_demo=is_guest_session(),
        app_css_version=static_asset_version("css/app.css"),
        app_js_version=static_asset_version("js/app.js"),
        master_data_js_version=static_asset_version("js/master-data.js"),
        ingredient_selection_js_version=static_asset_version("js/ingredient-selection.js"),
        master_selection_css_version=static_asset_version("css/master-data-selection.css"),
        master_selection_js_version=static_asset_version("js/master-data-selection.js"),
        equipment_selection_js_version=static_asset_version("js/equipment-selection.js"),
        equipment_css_version=static_asset_version("css/equipment-rows.css"),
        equipment_js_version=static_asset_version("js/equipment-rows.js"),
    ))
    response.cache_control.private = True
    response.cache_control.no_store = True
    response.vary.add("X-Master-Row-Ids")
    return response


@main_bp.route("/api/master-data/health-conditions", methods=["GET", "POST"])
def health_condition_catalog():
    if not active_user_id() or is_guest_session():
        abort(403)
    if request.method == "GET":
        response = jsonify(records=condition_choices.records(is_admin_user(current_public_user())))
    else:
        if not is_admin_user(current_public_user()):
            abort(403)
        payload = request.get_json()
        if not isinstance(payload, dict):
            abort(400)
        try:
            result = condition_library.save_record(payload.get("record"), payload.get("revision"),
                                                   payload.get("category_revision"), payload.get("kind_revision"),
                                                   payload.get("food_edit"))
        except condition_library.InvalidField as error:
            return jsonify(field=error.field, error=str(error)), 400
        except condition_library.StaleLibrary:
            return jsonify(error="The library has changed. Reload before saving."), 409
        except ValueError as error:
            return jsonify(error=str(error)), 400
        if not payload["record"].get("id") and payload.get("draft_key"):
            reference_reviews.link_new_record(payload["draft_key"], active_user_id(), result["record"])
        response = jsonify(result)
    response.cache_control.no_store = True
    return response


@main_bp.route("/api/master-data/health-conditions/research", methods=["GET", "POST"])
def condition_research_inbox():
    actor = active_user_id()
    if not actor or is_guest_session() or not is_admin_user(current_public_user()):
        abort(403)
    try:
        payload = request.get_json() if request.method == "POST" else None
        response = jsonify(items=condition_research.inbox(payload, actor))
    except ValueError as error:
        response = jsonify(error=str(error))
        response.status_code = 400
    response.cache_control.no_store = True
    return response


@main_bp.post("/api/food_rules/condition-research")
def research_condition_links():
    if not active_user_id() or is_guest_session():
        abort(403)
    try:
        response = jsonify(condition_research.review(request.get_json(), active_user_id()))
    except ValueError as error:
        response = jsonify(error=str(error))
        response.status_code = 400
    response.cache_control.no_store = True
    return response


@main_bp.get("/api/food_rules/condition-insights")
def condition_insights():
    if not active_user_id() or is_guest_session():
        abort(403)
    response = jsonify(condition_auto_links.insights(active_user_id()))
    response.cache_control.no_store = True
    return response


@main_bp.post("/api/food_rules/condition-links")
def condition_links():
    if not active_user_id() or is_guest_session():
        abort(403)
    try:
        response = jsonify(condition_auto_links.review(request.get_json(), active_user_id()))
    except ValueError as error:
        response = jsonify(error=str(error))
        response.status_code = 400
    response.cache_control.no_store = True
    return response


@main_bp.post("/api/food_rules/condition-suggestions")
def condition_suggestions():
    if not active_user_id() or is_guest_session():
        abort(403)
    try:
        response = jsonify(condition_choices.suggest(request.get_json(), active_user_id()))
    except ValueError as error:
        response = jsonify(error=str(error))
        response.status_code = 400
    response.cache_control.no_store = True
    return response


@main_bp.route("/api/master-data/health-conditions/restrictions", methods=["GET", "POST"])
def health_condition_restrictions():
    if request.method == "GET":
        if not active_user_id() or is_guest_session() or not is_admin_user(current_public_user()):
            abort(403)
        response = jsonify(condition_restrictions.handle({"action": "list"}, active_user_id()))
        response.cache_control.no_store = True
        return response
    return _change_condition_labels(lambda payload: condition_restrictions.handle(payload, active_user_id()))


@main_bp.post("/api/master-data/health-conditions/categories")
def health_condition_categories():
    return _change_condition_labels(condition_library.change_category)


@main_bp.post("/api/master-data/health-conditions/types")
def health_condition_types():
    return _change_condition_labels(condition_library.change_kind)


def _change_condition_labels(change):
    if not active_user_id() or is_guest_session() or not is_admin_user(current_public_user()):
        abort(403)
    payload = request.get_json()
    if not isinstance(payload, dict):
        abort(400)
    try:
        response = jsonify(change(payload))
    except condition_library.StaleLibrary:
        return jsonify(error="The library changed. Reload before editing."), 409
    except ValueError as error:
        return jsonify(error=str(error)), 400
    response.cache_control.no_store = True
    return response


@main_bp.post("/api/master-data/health-conditions/reviews")
def health_reference_review():
    actor = active_user_id()
    if not actor or is_guest_session() or not is_admin_user(current_public_user()):
        abort(403)
    payload = request.get_json()
    if not isinstance(payload, dict):
        abort(400)
    action = payload.get("action")
    try:
        if action == "review_settings":
            with reference_reviews.database() as db:
                result = reference_policy.configure(db, payload)
        elif action in ("combined", "discover", "add_candidate", "dismiss_candidate", "revalidate"):
            result = reference_discovery.handle(action, payload, actor)
        elif action in ("review", "decision", "details", "opinion"):
            row, url = reference_reviews.draft(payload, actor)
            if action == "review":
                if payload.get("stream") is True:
                    lines = reference_reviews.stream(row, url, actor, retry=payload.get("retry_content") is True,
                                                    fresh=payload.get("fresh") is True)
                    response = current_app.response_class(stream_with_context(lines), mimetype="application/x-ndjson")
                    response.cache_control.no_store = True
                    response.headers["X-Accel-Buffering"] = "no"
                    return response
                mode = "fresh" if payload.get("fresh") is True else (
                    "retry_content" if payload.get("retry_content") is True else "manual")
                reference_reviews.run(row, url, actor, mode=mode)
            elif action == "opinion":
                reference_reviews.second_opinion(row, url, actor, payload)
            elif action == "decision":
                reference_reviews.decide(row, url, payload, actor)
            result = reference_reviews.inspect(row, url)
        else:
            result = reference_jobs.handle(action, payload, actor)
    except condition_library.StaleLibrary:
        return jsonify(error="The record or review has changed. Reload before continuing."), 409
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    response = jsonify(result)
    response.cache_control.no_store = True
    return response


@main_bp.route("/admin/master-data/dietary-profiles", methods=["GET", "POST"])
def master_dietary_profiles():
    if not active_user_id() or is_guest_session() or any(
            key in request.args for key in ("viewer_user_id", "user_id")):
        abort(403)
    try:
        if request.method == "POST":
            dietary_profile_library.save(request.get_json(silent=True))
            response = jsonify(ok=True, library=dietary_profile_library.view())
        elif request.accept_mimetypes.best == "application/json":
            # The rule editor needs the matching save revision and membership
            # from the same read when returning from the profile library.
            state = food_editor_context(with_people=True)
            response = jsonify(owner=active_user_id(), food_rules=state["food_rules"],
                               dietary=state["dietary"], personal=state["personal"],
                               profile_guidance=state["profile_guidance"])
        else:
            response = make_response(render_template(
                "dietary_profile_library.html", current_user=current_public_user(), is_guest_demo=False,
                app_css_version=static_asset_version("css/app.css"),
                app_js_version=static_asset_version("js/app.js"),
                library_css=static_asset_version("css/dietary-profile-library.css"),
                library_js=static_asset_version("js/dietary-profile-library.js"),
                library=dietary_profile_library.view(), kinds=DIETARY_KINDS,
                health_patterns={kind: DIETARY_KINDS[kind] for kind in HEALTH},
            ))
    except ProfileError as exc:
        response = make_response(jsonify(ok=False, error=str(exc), checks=exc.checks), exc.status)
    except (OSError, TimeoutError):
        response = make_response(jsonify(ok=False, error="Unable to access your profiles. Please retry."), 503)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@main_bp.route("/admin/master-data/health-conditions", methods=["GET", "POST"])
def master_health_conditions():
    if not active_user_id() or is_guest_session() or not is_admin_user(current_public_user()):
        abort(403)
    rows, catalog, food = condition_library.admin_catalog(with_food=True)
    # Open Master submits only a public record ID, keeping selections out of URLs.
    selected = request.form.get("record", "")
    if selected and selected not in rows:
        abort(404)
    response = current_app.make_response(render_template(
        "condition_library.html", current_user=current_public_user(), is_guest_demo=False,
        app_css_version=static_asset_version("css/app.css"), app_js_version=static_asset_version("js/app.js"),
        library_css=static_asset_version("css/condition-library.css"),
        library_js=static_asset_version("js/condition-library.js"),
        allergen_js=static_asset_version("js/condition-allergen-scan.js"),
        restrictions_js=static_asset_version("js/condition-restrictions.js"),
        classifications_js=static_asset_version("js/condition-classifications.js"),
        dropdown_js=static_asset_version("js/master-data-dropdown.js"),
        categories_js=static_asset_version("js/condition-categories.js"),
        references_js=static_asset_version("js/condition-references.js"),
        reviews_js=static_asset_version("js/condition-reviews.js"),
        combined_js=static_asset_version("js/condition-combined.js"),
        batch_js=static_asset_version("js/condition-review-batch.js"),
        gaps_js=static_asset_version("js/condition-gaps.js"),
        reviews_css=static_asset_version("css/condition-reviews.css"),
        alias_js=static_asset_version("js/master-data-alias-editor.js"),
        picker_js=static_asset_version("js/condition-picker.js"),
        library=dict(records=list(rows.values()), selected=selected, ingredient_entry=request.form.get("section") == "food",
                     food=condition_restrictions.catalog(rows, food, active_user_id()),
                     **reference_jobs.catalog(rows), **catalog),
    ))
    response.cache_control.no_store = True
    return response


@main_bp.route("/admin/master-data/ingredients")
def master_data_ingredients_route():
    scope_info, canonical_redirect = validate_canonical_master_data_page_request("ingredients")
    if canonical_redirect:
        return canonical_redirect
    return render_master_data_page("ingredients", scope_info)


@main_bp.route("/admin/master-data/equipment")
def master_data_equipment_route():
    scope_info, canonical_redirect = validate_canonical_master_data_page_request(
        "equipment", allow_admin_scope=False,
    )
    if canonical_redirect:
        return canonical_redirect
    return render_master_data_page("equipment", scope_info)


@main_bp.route(
    "/api/master-data/equipment/<int:equipment_id>/display-name",
    methods=["PATCH", "POST", "DELETE"],
)
def equipment_master_display_name_route(equipment_id):
    payload = request.get_json(silent=True) if request.is_json else request.form
    payload = payload if isinstance(payload, dict) or hasattr(payload, "get") else {}
    reset = request.method == "DELETE" or str(payload.get("reset") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    result = recipe_master_data.update_equipment_display_name(
        equipment_id,
        payload.get("display_name"),
        reset=reset,
        user_id=recipe_master_data.scoped_recipe_user_id(),
    )
    if result.get("ok"):
        result["record"]["updated_at_label"] = master_data_date_label(result["record"]["updated_at"])
    status = int(result.pop("status", 200 if result.get("ok") else 400))
    return jsonify({**result, "success": result.get("ok", False)}), status


@main_bp.route("/api/master-data/equipment/<int:equipment_id>", methods=["PATCH", "POST"])
def update_equipment_master_record_route(equipment_id):
    payload = request.get_json(silent=True) or {}
    result = equipment_registry.update_equipment_master_record(equipment_id, payload)
    return jsonify({**result, "success": result.get("ok", False)}), 200 if result.get("ok") else int(result.get("status") or 400)


@main_bp.get("/api/master-data/equipment/options")
def equipment_master_options_route():
    records = equipment_registry.equipment_options(request.args.get("search", ""))
    return jsonify(ok=True, equipment=records), 200, {"Cache-Control": "private, no-store"}


@main_bp.route("/api/master-data/equipment/<int:equipment_id>/editor")
def equipment_master_editor_route(equipment_id):
    record = equipment_registry.equipment_editor_record(equipment_id)
    if not record:
        return jsonify({"ok": False, "error": "Equipment was not found."}), 404
    return jsonify({"ok": True, "record": record})


@main_bp.route("/api/master-data/equipment/<int:equipment_id>/image-preview", methods=["POST"])
def equipment_master_image_preview_route(equipment_id):
    record = equipment_registry.equipment_editor_record(equipment_id)
    if not record:
        return jsonify({"ok": False, "error": "Equipment was not found."}), 404
    payload = request.get_json(silent=True) if request.is_json else {}
    payload = payload if isinstance(payload, dict) else {}
    try:
        if isinstance(payload.get("name"), str) and payload["name"].strip():
            record = {**record, "name": recipe_master_data.clean_text(payload["name"])[:160]}
        preview = master_image_preview.prepare_master_image(
            record, record_type="equipment", uploaded_file=request.files.get("image"), generate=payload.get("action") == "generate",
        )
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception:
        current_app.logger.exception("Equipment image preview failed")
        return jsonify({"ok": False, "error": "The image could not be prepared. Please try again."}), 502
    return jsonify({"ok": True, **preview})


@main_bp.route("/api/master-data/equipment/<int:equipment_id>/order", methods=["PATCH"])
def reorder_equipment_master_record_route(equipment_id):
    payload = request.get_json(silent=True) or {}
    payload = payload if isinstance(payload, dict) else {}
    result = equipment_registry.move_equipment_master_record(equipment_id, payload.get("position"), payload.get("expected_ids"))
    return jsonify(result), 200 if result.get("ok") else int(result.get("status") or 400)


@main_bp.route("/admin/master-data/equipment/<int:equipment_id>/delete", methods=["POST"])
def delete_equipment_master_record_route(equipment_id):
    payload = request.get_json(silent=True) or {}
    payload = payload if isinstance(payload, dict) else {}
    result = equipment_registry.delete_equipment_master_record(equipment_id, confirm=payload.get("confirm"))
    return jsonify({**result, "success": result.get("ok", False), "result": result}), 200 if result.get("ok") else int(result.get("status") or 400)


@main_bp.route("/api/master-data/equipment/<int:equipment_id>/merge-options")
def equipment_master_merge_options_route(equipment_id):
    source = equipment_registry.equipment_editor_record(equipment_id)
    if not source:
        return jsonify({"ok": False, "error": "Equipment was not found."}), 404
    limit = int_query_arg("limit", 20, minimum=1, maximum=50)
    rows = recipe_master_data.list_equipment(search=request.args.get("search"), limit=limit + 1,
                                            sort="name_asc" if request.args.get("search") else "usage_count_desc")
    candidates = [{**row, "equipment_id": row["id"]} for row in rows if row["id"] != equipment_id][:limit]
    if "target_equipment_id" in request.args:
        target_id = request.args.get("target_equipment_id", type=int)
        target = equipment_registry.equipment_editor_record(target_id) if target_id and target_id != equipment_id else None
        if not target:
            return jsonify({"ok": False, "error": "Equipment was not found."}), 404
        # Conflict resolution must not depend on display-name search or which
        # page happens to contain the Equipment ID returned by validation.
        candidates = [{**target, "equipment_id": target["id"]}] + [
            candidate for candidate in candidates if candidate["id"] != target["id"]
        ]
        candidates = candidates[:limit]
    return jsonify({"ok": True, "success": True, "source": {**source, "equipment_id": equipment_id,
                    "reference_count": source["delete_reference_count"]}, "equipment": candidates})


@main_bp.route("/admin/master-data/equipment/<int:equipment_id>/merge", methods=["POST"])
def merge_equipment_master_record_route(equipment_id):
    payload = request.get_json(silent=True) if request.is_json else request.form
    payload = payload if isinstance(payload, dict) or hasattr(payload, "get") else {}
    result = equipment_registry.merge_equipment_master_records(equipment_id, payload.get("target_equipment_id"))
    return jsonify({**result, "success": result.get("ok", False), "result": result}), 200 if result.get("ok") else int(result.get("status") or 400)


def unit_master_data_context(scope_info):
    workspace_user_id = scope_info["current_scope_user_id"]
    registry = recipe_master_data.workspace_unit_registry_with_usage(workspace_user_id)

    category_labels = {
        item["key"]: item["label"]
        for item in registry.get("categories", [])
    }
    category_order = tuple(category_labels)
    categories = []
    for category in category_order:
        units = []
        for unit in registry["units"]:
            if unit["category"] != category:
                continue
            unit_data = dict(unit)
            unit_data["aliases"] = sorted(
                unit.get("aliases", []),
                key=lambda value: (len(value), value.lower()),
            )
            units.append(unit_data)
        categories.append({
            "key": category,
            "label": category_labels[category],
            "units": units,
        })

    workspace_scope = {
        "scope": "mine",
        "user_id": scope_info["current_scope_user_id"],
        "viewer_user_id": scope_info.get("viewer_user_id") or active_user_id(),
    }
    return {
        "title": "Units",
        "record_type": "units",
        "viewer_user_id": workspace_scope["viewer_user_id"],
        "scope_user_id": workspace_scope["user_id"],
        "registry": registry,
        "categories": categories,
        "seeded_count": sum(1 for unit in registry["units"] if unit.get("seeded")),
        "custom_count": sum(1 for unit in registry["units"] if not unit.get("seeded")),
        "alias_count": sum(len(unit.get("aliases", [])) for unit in registry["units"]),
        "category_count": len(registry["categories"]),
        "category_options": registry.get("categories", []),
        "create_url": url_for("main_bp.master_data_units_api_route"),
        "categories_url": url_for("main_bp.master_data_unit_categories_api_route"),
        "update_url_template": url_for(
            "main_bp.master_data_unit_api_route",
            unit_id="__UNIT_ID__",
        ),
        "usage_url_template": url_for(
            "main_bp.master_data_unit_references_route",
            unit_id="__UNIT_ID__",
        ),
        "import_url": url_for("main_bp.master_data_units_import_api_route"),
        "suggest_url": url_for("main_bp.master_data_units_suggest_api_route"),
    }


@main_bp.route("/admin/master-data/restaurant-sources")
def master_data_restaurant_sources_route():
    scope, canonical_redirect = validate_canonical_master_data_page_request(
        "restaurant_sources", allow_admin_scope=False,
    )
    if canonical_redirect:
        return canonical_redirect
    return render_template(
        "restaurant_sources.html", master_data=scope,
        current_user=current_public_user(), is_guest_demo=is_guest_session(),
        app_css_version=static_asset_version("css/app.css"),
        app_js_version=static_asset_version("js/app.js"),
        sources_js_version=static_asset_version("js/restaurant-sources.js"),
        sources_css_version=static_asset_version("css/restaurant-sources.css"),
    )


@main_bp.route("/api/master-data/restaurant-sources", methods=["GET", "POST"])
def master_data_restaurant_sources_api():
    from PushShoppingList.services import restaurant_sources_service as sources

    validate_master_data_viewer_scope()
    try:
        if request.method == "GET":
            data = sources.catalog()
        else:
            data = sources.action(request.get_json(silent=True))
    except sources.SourceError as exc:
        return jsonify(ok=False, error=str(exc)), 409
    response = jsonify(data)
    response.cache_control.no_store = True
    return response


@main_bp.route("/admin/master-data/units")
def master_data_units_route():
    scope_info, canonical_redirect = validate_canonical_master_data_page_request(
        "units",
        allow_admin_scope=False,
    )
    if canonical_redirect:
        return canonical_redirect
    return render_template(
        "units.html",
        master_data=unit_master_data_context(scope_info),
        current_user=current_public_user(),
        is_guest_demo=is_guest_session(),
        app_css_version=static_asset_version("css/app.css"),
        app_js_version=static_asset_version("js/app.js"),
        units_js_version=static_asset_version("js/units.js"),
        unit_categories_js_version=static_asset_version("js/unit_categories.js"),
        dropdown_js=static_asset_version("js/master-data-dropdown.js"),
    )


@main_bp.route("/api/master-data/units", methods=["GET", "POST"])
def master_data_units_api_route():
    workspace_user_id = recipe_master_data.scoped_recipe_user_id()
    if request.method == "GET":
        return jsonify({
            "ok": True,
            "registry": recipe_master_data.workspace_unit_registry_with_usage(
                workspace_user_id
            ),
        })

    payload = request.get_json(silent=True) or {}
    result = recipe_master_data.save_workspace_unit(
        payload,
        user_id=workspace_user_id,
    )
    if result.get("ok"):
        result["registry"] = recipe_master_data.workspace_unit_registry_with_usage(
            workspace_user_id
        )
    status = int(result.pop("status", 201 if result.get("created") else 200))
    return jsonify(result), status


@main_bp.route("/api/master-data/unit-categories", methods=["POST"])
@main_bp.route("/api/master-data/unit-categories/<category_id>", methods=["PUT", "PATCH", "DELETE"])
def master_data_unit_categories_api_route(category_id=""):
    from PushShoppingList.services import unit_category_service

    workspace_user_id = recipe_master_data.scoped_recipe_user_id()
    payload = request.get_json(silent=True) or {}
    action = "delete" if request.method == "DELETE" else (
        payload.get("action", "save") if isinstance(payload, dict) else "save")
    result = unit_category_service.mutate_category(
        payload, category_id, action=action, user_id=workspace_user_id)
    if result.get("ok"):
        result["registry"] = recipe_master_data.workspace_unit_registry_with_usage(workspace_user_id)
    status = int(result.pop("status", 201 if result.get("created") else 200))
    return jsonify(result), status


@main_bp.route("/api/master-data/units/<unit_id>", methods=["PUT", "PATCH"])
def master_data_unit_api_route(unit_id):
    workspace_user_id = recipe_master_data.scoped_recipe_user_id()
    payload = request.get_json(silent=True) or {}
    if isinstance(payload, dict) and payload.get("action") == "move_to":
        result = recipe_master_data.move_workspace_unit(
            unit_id, payload.get("position"), user_id=workspace_user_id,
        )
    else:
        result = recipe_master_data.save_workspace_unit(
            payload, unit_id=unit_id, user_id=workspace_user_id,
        )
    if result.get("ok"):
        result["registry"] = recipe_master_data.workspace_unit_registry_with_usage(
            workspace_user_id
        )
    status = int(result.pop("status", 200))
    return jsonify(result), status


@main_bp.route("/api/master-data/units/<unit_id>/references")
def master_data_unit_references_route(unit_id):
    workspace_user_id = recipe_master_data.scoped_recipe_user_id()
    result = recipe_master_data.workspace_unit_recipe_references(
        unit_id,
        user_id=workspace_user_id,
        limit=int_query_arg("limit", 100, minimum=1, maximum=500),
        offset=int_query_arg("offset", 0, minimum=0),
    )
    if not result.get("unit"):
        return jsonify({
            "ok": False,
            "success": False,
            "error": "Unit not found for this workspace.",
        }), 404

    for reference in result.get("references", []):
        recipe_url = recipe_master_data.clean_text(reference.get("recipe_url"))
        reference["edit_url"] = recipe_edit_page_url(recipe_url) if recipe_url else ""
        for match in reference.get("matches", []):
            match["edit_url"] = (
                reference["edit_url"] + "#unit-usage=" + quote(json.dumps(match["editor_target"]), safe="")
                if reference["edit_url"] else ""
            )
        cover_image = (
            reference.get("cover_image")
            if isinstance(reference.get("cover_image"), dict)
            else {}
        )
        rendered_cover_image = recipe_cover_image_for_view(
            recipe_url,
            {
                "recipe_title": reference.get("recipe_title"),
                "cover_image": cover_image,
            },
            {"cover_image": cover_image},
            variants=("thumb", "detail"),
        )
        reference["recipe_image_url"] = (
            rendered_cover_image.get("thumb_url")
            or rendered_cover_image.get("display_url")
            or rendered_cover_image.get("src")
            or ""
        )
        reference["recipe_image_srcset"] = rendered_cover_image.get("srcset") or ""
        reference["recipe_image_alt"] = (
            rendered_cover_image.get("alt")
            or f"{reference.get('recipe_title') or 'Recipe'} image"
        )

    return jsonify({
        "ok": True,
        "success": True,
        **result,
    })


@main_bp.route("/api/master-data/units/suggest", methods=["POST"])
def master_data_units_suggest_api_route():
    result = unit_suggestions.suggest_workspace_unit(
        request.get_json(silent=True) or {},
        user_id=recipe_master_data.scoped_recipe_user_id(),
    )
    status = int(result.pop("status", 200))
    return jsonify(result), status


@main_bp.route("/api/master-data/units/import-local", methods=["POST"])
def master_data_units_import_api_route():
    payload = request.get_json(silent=True) or {}
    workspace_user_id = recipe_master_data.scoped_recipe_user_id()
    result = recipe_master_data.import_workspace_unit_names(
        payload.get("units"),
        user_id=workspace_user_id,
    )
    result["registry"] = recipe_master_data.workspace_unit_registry_with_usage(
        workspace_user_id
    )
    return jsonify(result)


def ingredient_type_master_data_context(scope_info):
    workspace_scope = {
        "scope": "mine",
        "user_id": scope_info["current_scope_user_id"],
        "viewer_user_id": scope_info.get("viewer_user_id") or active_user_id(),
    }
    registry = ingredient_types.ingredient_type_registry_payload(
        workspace_scope["user_id"],
        include_usage=True,
    )
    type_rows = registry.get("types", [])
    return {
        "title": "Types",
        "record_type": "types",
        "viewer_user_id": workspace_scope["viewer_user_id"],
        "scope_user_id": workspace_scope["user_id"],
        "registry": registry,
        "types": type_rows,
        "seeded_count": sum(1 for item in type_rows if item.get("seeded")),
        "custom_count": sum(1 for item in type_rows if item.get("custom")),
        "used_count": sum(1 for item in type_rows if item.get("recipe_count")),
        "create_url": url_for("main_bp.master_data_types_api_route"),
        "update_url_template": url_for(
            "main_bp.master_data_type_api_route",
            type_id="__TYPE_ID__",
        ),
        "usage_url_template": url_for(
            "main_bp.master_data_type_references_route",
            type_id="__TYPE_ID__",
        ),
        "import_url": url_for("main_bp.master_data_types_import_api_route"),
    }


@main_bp.route("/admin/master-data/types")
def master_data_types_route():
    scope_info, canonical_redirect = validate_canonical_master_data_page_request(
        "types",
        allow_admin_scope=False,
    )
    if canonical_redirect:
        return canonical_redirect
    return render_template(
        "types.html",
        master_data=ingredient_type_master_data_context(scope_info),
        current_user=current_public_user(),
        is_guest_demo=is_guest_session(),
        app_css_version=static_asset_version("css/app.css"),
        app_js_version=static_asset_version("js/app.js"),
        types_js_version=static_asset_version("js/types.js"),
        review_csrf=admin_csrf_token(),
    )


@main_bp.route("/api/master-data/types", methods=["GET", "POST"])
def master_data_types_api_route():
    workspace_user_id = recipe_master_data.scoped_recipe_user_id()
    if request.method == "GET":
        return jsonify({
            "ok": True,
            "registry": ingredient_types.ingredient_type_registry_payload(
                workspace_user_id,
                include_usage=True,
            ),
        })

    result = ingredient_types.save_workspace_ingredient_type(
        request.get_json(silent=True) or {},
        user_id=workspace_user_id,
    )
    if result.get("ok"):
        result["registry"] = ingredient_types.ingredient_type_registry_payload(
            workspace_user_id,
            include_usage=True,
        )
    status = int(result.pop("status", 201 if result.get("created") else 200))
    return jsonify(result), status


@main_bp.route(
    "/api/master-data/types/<type_id>",
    methods=["PUT", "PATCH", "DELETE"],
)
def master_data_type_api_route(type_id):
    workspace_user_id = recipe_master_data.scoped_recipe_user_id()
    if request.method == "DELETE":
        result = ingredient_types.delete_workspace_ingredient_type(
            type_id,
            user_id=workspace_user_id,
        )
    else:
        values = request.get_json(silent=True) or {}
        if isinstance(values, dict) and str(values.get("action") or "").strip().lower() == "move_to":
            result = ingredient_types.move_workspace_ingredient_type(
                type_id, values.get("position"), user_id=workspace_user_id,
            )
        else:
            result = ingredient_types.save_workspace_ingredient_type(
                values, type_id=type_id, user_id=workspace_user_id,
            )
    if result.get("ok"):
        result["registry"] = ingredient_types.ingredient_type_registry_payload(
            workspace_user_id,
            include_usage=True,
        )
    status = int(result.pop("status", 200))
    return jsonify(result), status


@main_bp.route("/api/master-data/types/review", methods=["POST"])
def master_data_type_review_route():
    from PushShoppingList.services import ingredient_type_review
    from PushShoppingList.services.shopping_workspace import Changed

    user = recipe_master_data.scoped_recipe_user_id()
    if not active_user_id() or is_guest_session():
        return jsonify(ok=False, error="Sign in to review recipe types."), 403
    if not valid_token(request.headers.get("X-CSRF-Token")):
        return jsonify(ok=False, error="Refresh the Types page before reviewing recipes."), 403
    try:
        return jsonify(ok=True, **ingredient_type_review.handle(user, request.get_json(silent=True)))
    except Changed as error:
        return jsonify(ok=False, error=str(error)), 409
    except ValueError as error:
        return jsonify(ok=False, error=str(error)), 422


@main_bp.route("/api/master-data/types/<type_id>/references")
def master_data_type_references_route(type_id):
    workspace_user_id = recipe_master_data.scoped_recipe_user_id()
    result = ingredient_types.workspace_ingredient_type_recipe_references(
        type_id,
        user_id=workspace_user_id,
        limit=int_query_arg("limit", 100, minimum=1, maximum=500),
    )
    if not result.get("type"):
        return jsonify({
            "ok": False,
            "success": False,
            "error": "Type not found for this workspace.",
        }), 404

    for reference in result.get("references", []):
        recipe_url = recipe_master_data.clean_text(reference.get("recipe_url"))
        reference["edit_url"] = recipe_edit_page_url(recipe_url) if recipe_url else ""
        cover_image = (
            reference.get("cover_image")
            if isinstance(reference.get("cover_image"), dict)
            else {}
        )
        rendered_cover_image = recipe_cover_image_for_view(
            recipe_url,
            {
                "recipe_title": reference.get("recipe_title"),
                "cover_image": cover_image,
            },
            {"cover_image": cover_image},
            variants=("thumb", "detail"),
        )
        reference["recipe_image_url"] = (
            rendered_cover_image.get("thumb_url")
            or rendered_cover_image.get("display_url")
            or rendered_cover_image.get("src")
            or ""
        )
        reference["recipe_image_srcset"] = rendered_cover_image.get("srcset") or ""
        reference["recipe_image_alt"] = (
            rendered_cover_image.get("alt")
            or f"{reference.get('recipe_title') or 'Recipe'} image"
        )

    return jsonify({"ok": True, "success": True, **result})


@main_bp.route("/api/master-data/types/import-local", methods=["POST"])
def master_data_types_import_api_route():
    payload = request.get_json(silent=True) or {}
    workspace_user_id = recipe_master_data.scoped_recipe_user_id()
    result = ingredient_types.import_workspace_ingredient_type_names(
        payload.get("types"),
        user_id=workspace_user_id,
    )
    result["registry"] = ingredient_types.ingredient_type_registry_payload(
        workspace_user_id,
        include_usage=True,
    )
    return jsonify(result)


def cuisine_category_master_data_context(scope_info):
    workspace_scope = {
        "scope": "mine",
        "user_id": scope_info["current_scope_user_id"],
        "viewer_user_id": scope_info.get("viewer_user_id") or active_user_id(),
    }
    registry = cuisine_categories.cuisine_category_registry_payload(
        workspace_scope["user_id"],
        include_usage=True,
    )
    category_rows = registry.get("categories", [])
    return {
        "title": "Cuisine Categories",
        "record_type": "cuisine_categories",
        "viewer_user_id": workspace_scope["viewer_user_id"],
        "scope_user_id": workspace_scope["user_id"],
        "registry": {**registry, "categories": category_rows},
        "categories": category_rows,
        "seeded_count": sum(1 for item in category_rows if item.get("seeded")),
        "custom_count": sum(1 for item in category_rows if item.get("custom")),
        "active_count": sum(1 for item in category_rows if item.get("active")),
        "used_count": sum(1 for item in category_rows if item.get("recipe_count")),
        "create_url": url_for("main_bp.master_data_cuisine_categories_api_route"),
        "update_url_template": url_for(
            "main_bp.master_data_cuisine_category_api_route",
            category_id="__CATEGORY_ID__",
        ),
        "usage_url_template": url_for(
            "main_bp.master_data_cuisine_category_references_route",
            category_id="__CATEGORY_ID__",
        ),
        "import_url": url_for(
            "main_bp.master_data_cuisine_categories_import_api_route"
        ),
    }


@main_bp.route("/admin/master-data/cuisine-categories")
def master_data_cuisine_categories_route():
    scope_info, canonical_redirect = validate_canonical_master_data_page_request(
        "cuisine_categories",
        allow_admin_scope=False,
    )
    if canonical_redirect:
        return canonical_redirect
    return render_template(
        "cuisine_categories.html",
        master_data=cuisine_category_master_data_context(scope_info),
        current_user=current_public_user(),
        is_guest_demo=is_guest_session(),
        app_css_version=static_asset_version("css/app.css"),
        app_js_version=static_asset_version("js/app.js"),
        cuisine_categories_js_version=static_asset_version(
            "js/cuisine_categories.js"
        ),
        cuisine_icon_visuals_js_version=static_asset_version(
            "js/cuisine-icon-visuals.js"
        ),
    )


@main_bp.route("/api/master-data/cuisine-categories", methods=["GET", "POST"])
def master_data_cuisine_categories_api_route():
    workspace_user_id = recipe_master_data.scoped_recipe_user_id()
    if request.method == "GET":
        return jsonify({
            "ok": True,
            "registry": cuisine_categories.cuisine_category_registry_payload(
                workspace_user_id,
                include_usage=True,
            ),
        })

    result = cuisine_categories.save_workspace_cuisine_category(
        request.get_json(silent=True) or {},
        user_id=workspace_user_id,
    )
    if result.get("ok"):
        result["registry"] = cuisine_categories.cuisine_category_registry_payload(
            workspace_user_id,
            include_usage=True,
        )
    status = int(result.pop("status", 201 if result.get("created") else 200))
    return jsonify(result), status


@main_bp.route(
    "/api/master-data/cuisine-categories/<category_id>",
    methods=["PUT", "PATCH", "DELETE"],
)
def master_data_cuisine_category_api_route(category_id):
    workspace_user_id = recipe_master_data.scoped_recipe_user_id()
    if request.method == "DELETE":
        result = cuisine_categories.delete_workspace_cuisine_category(
            category_id,
            user_id=workspace_user_id,
        )
    else:
        values = request.get_json(silent=True) or {}
        if str(values.get("action") or "").strip().lower() == "move_to":
            result = cuisine_categories.move_workspace_cuisine_category(
                category_id,
                values.get("position"),
                user_id=workspace_user_id,
            )
        else:
            result = cuisine_categories.save_workspace_cuisine_category(
                values,
                category_id=category_id,
                user_id=workspace_user_id,
            )
    if result.get("ok"):
        result["registry"] = cuisine_categories.cuisine_category_registry_payload(
            workspace_user_id,
            include_usage=True,
        )
    status = int(result.pop("status", 200))
    return jsonify(result), status


@main_bp.route("/api/master-data/cuisine-categories/<category_id>/references")
def master_data_cuisine_category_references_route(category_id):
    workspace_user_id = recipe_master_data.scoped_recipe_user_id()
    result = cuisine_categories.workspace_cuisine_category_recipe_references(
        category_id,
        user_id=workspace_user_id,
        limit=int_query_arg("limit", 100, minimum=1, maximum=500),
    )
    if not (result.get("category") or result.get("cuisine_category")):
        return jsonify({
            "ok": False,
            "success": False,
            "error": "Cuisine category not found for this workspace.",
        }), 404

    for reference in result.get("references", []):
        recipe_url = recipe_master_data.clean_text(reference.get("recipe_url"))
        reference["edit_url"] = recipe_edit_page_url(recipe_url) if recipe_url else ""
        cover_image = (
            reference.get("cover_image")
            if isinstance(reference.get("cover_image"), dict)
            else {}
        )
        rendered_cover_image = recipe_cover_image_for_view(
            recipe_url,
            {
                "recipe_title": reference.get("recipe_title"),
                "cover_image": cover_image,
            },
            {"cover_image": cover_image},
            variants=("thumb", "detail"),
        )
        reference["recipe_image_url"] = (
            rendered_cover_image.get("thumb_url")
            or rendered_cover_image.get("display_url")
            or rendered_cover_image.get("src")
            or ""
        )
        reference["recipe_image_srcset"] = rendered_cover_image.get("srcset") or ""
        reference["recipe_image_alt"] = (
            rendered_cover_image.get("alt")
            or f"{reference.get('recipe_title') or 'Recipe'} image"
        )

    return jsonify({"ok": True, "success": True, **result})


@main_bp.route(
    "/api/master-data/cuisine-categories/import-local",
    methods=["POST"],
)
def master_data_cuisine_categories_import_api_route():
    payload = request.get_json(silent=True) or {}
    workspace_user_id = recipe_master_data.scoped_recipe_user_id()
    result = cuisine_categories.import_workspace_cuisine_category_names(
        payload.get("categories"),
        user_id=workspace_user_id,
    )
    result["registry"] = cuisine_categories.cuisine_category_registry_payload(
        workspace_user_id,
        include_usage=True,
    )
    return jsonify(result)


def store_section_master_data_context():
    user_id = recipe_master_data.scoped_recipe_user_id()
    viewer_user_id = active_user_id()
    sections = recipe_master_data.ingredient_store_section_details(
        user_id=user_id,
        include_inactive=True,
    )
    return {
        "title": "Store Sections",
        "record_type": "store_sections",
        "viewer_user_id": viewer_user_id,
        "scope_user_id": user_id,
        "sections": sections,
        "section_count": len(sections),
        "ingredient_count": sum(
            int(section.get("ingredient_count") or 0)
            for section in sections
        ),
        "recipe_reference_count": sum(
            int(section.get("recipe_reference_count") or 0)
            for section in sections
        ),
        "icon_options": recipe_master_data.INGREDIENT_STORE_SECTION_ICON_OPTIONS,
        "messages": session.pop("recipe_master_data_messages", []),
        "create_url": build_canonical_master_data_url("store_sections"),
    }


@main_bp.route("/admin/master-data/store-sections")
def master_data_store_sections_route():
    _scope_info, canonical_redirect = validate_canonical_master_data_page_request(
        "store_sections",
        allow_admin_scope=False,
    )
    if canonical_redirect:
        return canonical_redirect
    return render_template(
        "store_sections.html",
        master_data=store_section_master_data_context(),
        current_user=current_public_user(),
        is_guest_demo=is_guest_session(),
        app_css_version=static_asset_version("css/app.css"),
        app_js_version=static_asset_version("js/app.js"),
    )


@main_bp.route("/api/master-data/store-sections/<int:section_id>/usage")
def master_data_store_section_usage_route(section_id):
    usage = recipe_master_data.ingredient_store_section_usage(
        section_id,
        user_id=active_user_id(),
    )
    if not usage:
        return jsonify({
            "ok": False,
            "success": False,
            "error": "Store Section was not found for this workspace.",
        }), 404

    section_key = recipe_master_data.clean_text(
        usage.get("section", {}).get("section_key")
    )
    ingredients = []
    for ingredient in usage.get("ingredients", []):
        item = dict(ingredient)
        item["manage_url"] = build_canonical_master_data_url(
            "ingredients",
            overrides={
                "store_section": section_key,
                "search": item.get("name") or None,
                "sort": "name_asc",
            },
        )
        ingredients.append(item)

    recipes = []
    for recipe in usage.get("recipes", []):
        item = dict(recipe)
        recipe_url = recipe_master_data.clean_text(item.get("recipe_url"))
        item["edit_url"] = recipe_edit_page_url(recipe_url)
        cover_image = (
            item.get("cover_image")
            if isinstance(item.get("cover_image"), dict)
            else {}
        )
        rendered_cover_image = recipe_cover_image_for_view(
            recipe_url,
            {
                "recipe_title": item.get("recipe_title"),
                "cover_image": cover_image,
            },
            {"cover_image": cover_image},
            variants=("thumb", "detail"),
        )
        item["recipe_image_url"] = (
            rendered_cover_image.get("thumb_url")
            or rendered_cover_image.get("display_url")
            or rendered_cover_image.get("src")
            or ""
        )
        item["recipe_image_full_url"] = (
            rendered_cover_image.get("full_url")
            or rendered_cover_image.get("detail_url")
            or rendered_cover_image.get("display_url")
            or rendered_cover_image.get("src")
            or ""
        )
        item["recipe_image_srcset"] = rendered_cover_image.get("srcset") or ""
        item["recipe_image_alt"] = (
            rendered_cover_image.get("alt")
            or f"{item.get('recipe_title') or 'Recipe'} image"
        )
        recipes.append(item)

    return jsonify({
        "ok": True,
        "success": True,
        **usage,
        "ingredients": ingredients,
        "recipes": recipes,
    })


def set_store_section_master_data_message(result, *, success_prefix):
    if result.get("ok"):
        message = success_prefix.format(
            name=result.get("display_name") or "Store Section"
        )
        category = "success"
    else:
        message = result.get("error") or "Store Section could not be updated."
        category = "error"
    session["recipe_master_data_messages"] = [{
        "category": category,
        "text": message,
    }]


@main_bp.route("/admin/master-data/store-sections", methods=["POST"])
def create_master_data_store_section_route():
    result = recipe_master_data.create_ingredient_store_section(
        request.form.get("display_name"),
        request.form.get("icon"),
        user_id=active_user_id(),
    )
    if (
        request.headers.get("X-Requested-With") == "fetch"
        or request.accept_mimetypes.best == "application/json"
    ):
        return jsonify(result), int(result.get("status") or 200)
    set_store_section_master_data_message(
        result,
        success_prefix="Store Section created: {name}.",
    )
    redirect_url = build_canonical_master_data_url("store_sections")
    if result.get("ok") and request.form.get("return_to_created") == "1":
        redirect_url = f"{redirect_url}#storeSectionMasterRow-{result['id']}"
    return redirect(redirect_url)


@main_bp.route("/admin/master-data/store-sections/<int:section_id>", methods=["POST"])
def update_master_data_store_section_route(section_id):
    action = recipe_master_data.clean_text(request.form.get("action")).lower() or "save"
    result = recipe_master_data.update_ingredient_store_section_definition(
        section_id,
        action=action,
        display_name=request.form.get("display_name"),
        icon=request.form.get("icon"),
        position=request.form.get("position"),
        user_id=active_user_id(),
    )
    action_messages = {
        "save": "Store Section updated: {name}.",
        "move_up": "Store Section moved up: {name}.",
        "move_down": "Store Section moved down: {name}.",
        "move_to": "Store Section moved: {name}.",
        "delete": "Store Section deleted: {name}.",
    }
    stale_availability_action = action in {"archive", "restore"}
    if (
        stale_availability_action
        or request.headers.get("X-Requested-With") == "fetch"
        or request.accept_mimetypes.best == "application/json"
    ):
        return jsonify(result), int(result.get("status") or 200)
    set_store_section_master_data_message(
        result,
        success_prefix=action_messages.get(action, "Store Section updated: {name}."),
    )
    return redirect(build_canonical_master_data_url("store_sections"))


@main_bp.post("/api/master-data/ingredients/links")
def ingredient_master_links_route():
    if is_guest_session() or not current_public_user() or not valid_token(request.headers.get("X-CSRF-Token")):
        abort(403)
    data = request.get_json()
    if not isinstance(data, dict):
        abort(400)
    if data.get("action") == "resolve":
        response = jsonify(results=ingredient_links.resolve(data.get("items"), details=data.get("details") is True))
    else:
        response = jsonify(record=ingredient_links.confirm(data))
    response.cache_control.no_store = True
    return response


@main_bp.route("/api/master-data/ingredients/options")
def ingredient_master_options_route():
    search = recipe_master_data.clean_text(
        request.args.get("search") or request.args.get("q")
    )
    limit = int_query_arg("limit", 20, minimum=1, maximum=50)
    rows = recipe_master_data.list_ingredients(
        search=search,
        limit=limit,
        sort="usage_count_desc",
    )
    return jsonify({
        "ok": True,
        "success": True,
        "search": search,
        "ingredients": [
            {
                "ingredient_id": int(row.get("id") or 0),
                "name": recipe_master_data.clean_text(row.get("name")),
                "normalized_name": recipe_master_data.normalized_master_name(
                    row.get("normalized_name") or row.get("name")
                ),
                "canonical_ingredient": recipe_master_data.clean_text(
                    row.get("canonical_ingredient")
                ),
                "form": recipe_master_data.clean_text(row.get("form")),
                "store_section": recipe_master_data.clean_ingredient_store_section(
                    row.get("store_section")
                ),
                "store_section_source": recipe_master_data.clean_text(
                    row.get("store_section_source")
                ),
                "store_section_confidence": recipe_master_data.ingredient_store_section_confidence(
                    row.get("store_section_confidence")
                ),
                "store_section_user_confirmed": recipe_master_data.truthy(
                    row.get("store_section_user_confirmed")
                ),
                "classifier_version": recipe_master_data.clean_text(
                    row.get("classifier_version")
                ),
                "store_section_reason": recipe_master_data.clean_text(
                    row.get("store_section_reason")
                ),
                "store_section_rule": recipe_master_data.clean_text(
                    row.get("store_section_rule")
                ),
                "image_url": recipe_master_data.clean_text(row.get("image_url")),
                "usage_count": int(row.get("usage_count") or 0),
                "aliases": [
                    recipe_master_data.clean_text(alias)
                    for alias in row.get("aliases", [])
                    if recipe_master_data.clean_text(alias)
                ],
            }
            for row in rows
        ],
        "manage_url": build_canonical_master_data_url("ingredients"),
    })


@main_bp.post("/api/master-data/equipment/selection")
def equipment_selection_route():
    from PushShoppingList.services import equipment_selection, user_management_service as management
    from PushShoppingList.services.shopping_workspace import Changed
    viewer = active_user_id()
    if not viewer or request.headers.get("X-Viewer-User-Id") != viewer or not management.valid_token(
            request.headers.get("X-CSRF-Token")):
        return jsonify(error="Refresh this page before reviewing equipment."), 403
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="Invalid equipment request."), 400
    try:
        data = equipment_selection.run(body)
        for recipe in data.get("usage", []):
            recipe["href"] = recipe_edit_page_url(recipe.pop("url"))
        return jsonify(ok=True, **data), 200, {"Cache-Control": "private, no-store"}
    except (Changed, TimeoutError) as exc:
        return jsonify(error=str(exc)), 409
    except ValueError as exc:
        return jsonify(error=str(exc)), 400


@main_bp.post("/api/master-data/ingredients/classifications")
def ingredient_classification_route():
    from PushShoppingList.services import ingredient_classifications, user_management_service as management
    from PushShoppingList.services.shopping_workspace import Changed
    viewer = active_user_id()
    if not viewer or request.headers.get("X-Viewer-User-Id") != viewer or not management.valid_token(
            request.headers.get("X-CSRF-Token")):
        return jsonify(error="Refresh this page before reviewing ingredients."), 403
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="Invalid classification request."), 400
    try:
        data = ingredient_classifications.run(body)
        for recipe in data.get("usage", []):
            recipe["href"] = recipe_edit_page_url(recipe.pop("url"))
        for issue in data.get("issues", []):
            issue["recipes"] = [dict(name=url, href=recipe_edit_page_url(url)) for url in issue["recipes"]]
        return jsonify(ok=True, **data), 200, {"Cache-Control": "private, no-store"}
    except (Changed, TimeoutError) as exc:
        return jsonify(error=str(exc)), 409
    except ValueError as exc:
        return jsonify(error=str(exc)), 400


@main_bp.route("/api/master-data/ingredients/reclassify-misc", methods=["POST"])
def reclassify_misc_ingredient_master_data_route():
    payload = request.get_json(silent=True) or {}
    decisions = payload.get("decisions") if isinstance(payload.get("decisions"), list) else None
    if bool(payload.get("apply")) and decisions is not None:
        result = recipe_master_data.apply_misc_ingredient_store_section_decisions(
            user_id=active_user_id(),
            decisions=decisions,
        )
    else:
        result = recipe_master_data.review_misc_ingredient_store_sections(
            user_id=active_user_id(),
            apply=bool(payload.get("apply")),
        )
    status = 200 if result.get("ok") else int(result.get("status") or 400)
    return jsonify({**result, "success": result.get("ok", False)}), status


@main_bp.route("/api/master-data/ingredients/reclassify-misc/ai-second-opinion", methods=["POST"])
def reclassify_misc_ingredient_ai_second_opinion_route():
    payload = request.get_json(silent=True) or {}
    ingredient_ids = payload.get("ingredient_ids") if isinstance(payload.get("ingredient_ids"), list) else None
    result = ingredient_store_section_reviews.review_misc_ingredient_store_sections_with_ai(
        user_id=active_user_id(),
        scope=payload.get("scope") or "suggested",
        ingredient_ids=ingredient_ids,
    )
    status = 200 if result.get("ok") else int(result.get("status") or 400)
    return jsonify({**result, "success": result.get("ok", False)}), status


@main_bp.route("/api/master-data/ingredients/reclassify-misc/undo", methods=["POST"])
def undo_misc_ingredient_reclassification_route():
    payload = request.get_json(silent=True) or {}
    result = recipe_master_data.undo_last_ingredient_store_section_reclassification(
        user_id=active_user_id(),
        expected_batch_id=payload.get("batch_id"),
        expected_ingredient_id=payload.get("ingredient_id"),
    )
    status = 200 if result.get("ok") else int(result.get("status") or 400)
    restored_count = int(result.get("restored_ingredient_count") or 0)
    message = (
        f"Restored {restored_count} ingredient store-section "
        f"decision{'s' if restored_count != 1 else ''}."
        if result.get("ok")
        else result.get("error")
    )
    return jsonify({
        **result,
        "success": result.get("ok", False),
        "message": message,
        "undo_available": bool(result.get("next_batch")),
    }), status


@main_bp.route("/api/master-data/ingredients/reclassify-misc/undo-preview")
def preview_misc_ingredient_reclassification_undo_route():
    result = recipe_master_data.ingredient_store_section_reclassification_undo_preview(
        user_id=active_user_id(),
        batch_id=request.args.get("batch_id"),
        ingredient_id=request.args.get("ingredient_id"),
    )
    status = 200 if result.get("ok") else int(result.get("status") or 400)
    if not result.get("ok"):
        return jsonify({**result, "success": False}), status
    return jsonify({
        "ok": True,
        "success": True,
        "preview": result,
        "batches": result.get("undoable_batches", []),
        "items": result.get("history_items", []),
    }), status


@main_bp.route("/api/master-data/ingredients/duplicate-scan", methods=["POST"])
def ingredient_duplicate_scan_route():
    active_public_user = current_public_user()
    payload = request.get_json(silent=True) if request.is_json else request.form
    payload = payload if isinstance(payload, dict) or hasattr(payload, "get") else {}
    workspace_user_id = ingredient_duplicate_review_workspace(active_public_user, payload)
    if not workspace_user_id:
        return jsonify({
            "ok": False,
            "success": False,
            "error": "Choose one user workspace before scanning for duplicate ingredients.",
        }), 400

    result = ingredient_duplicate_reviews.scan_potential_duplicates(workspace_user_id)
    return jsonify({**result, "success": result.get("ok", False)})


@main_bp.route("/api/master-data/ingredients/duplicate-reviews")
def ingredient_duplicate_reviews_route():
    active_public_user = current_public_user()
    workspace_user_id = ingredient_duplicate_review_workspace(active_public_user, request.args)
    if not workspace_user_id:
        return jsonify({
            "ok": False,
            "success": False,
            "error": "Choose one user workspace to view duplicate ingredient reviews.",
        }), 400
    reviews = ingredient_duplicate_reviews.list_duplicate_reviews(workspace_user_id)
    return jsonify({
        "ok": True,
        "success": True,
        "user_id": workspace_user_id,
        "review_count": len(reviews),
        "reviews": reviews,
        "scan": ingredient_duplicate_reviews.duplicate_scan_summary(workspace_user_id),
    })


@main_bp.route("/api/master-data/ingredients/duplicate-reviews/history")
def ingredient_duplicate_review_history_route():
    active_public_user = current_public_user()
    workspace_user_id = ingredient_duplicate_review_workspace(active_public_user, request.args)
    if not workspace_user_id:
        return jsonify({
            "ok": False,
            "success": False,
            "error": "Choose one user workspace to view review decision history.",
        }), 400
    decisions = ingredient_duplicate_reviews.list_duplicate_decision_history(
        workspace_user_id,
        limit=int_query_arg("limit", 200, minimum=1, maximum=500),
    )
    return jsonify({
        "ok": True,
        "success": True,
        "user_id": workspace_user_id,
        "decision_count": len(decisions),
        "decisions": decisions,
    })


@main_bp.route(
    "/api/master-data/ingredients/duplicate-reviews/<int:review_id>/ai-second-opinion",
    methods=["POST"],
)
def ingredient_duplicate_ai_second_opinion_route(review_id):
    active_public_user = current_public_user()
    payload = request.get_json(silent=True) if request.is_json else request.form
    payload = payload if isinstance(payload, dict) or hasattr(payload, "get") else {}
    force = str(payload.get("force") or "").strip().lower() in {"1", "true", "yes", "on"}
    result = ingredient_duplicate_reviews.generate_ai_second_opinion(
        review_id,
        allow_other_users=is_admin_user(active_public_user),
        force=force,
    )
    if not result.get("ok"):
        return jsonify({**result, "success": False}), int(result.get("status") or 400)
    return jsonify({
        **result,
        "success": True,
        "message": "AI second opinion updated.",
    })


@main_bp.route(
    "/api/master-data/ingredients/duplicate-reviews/<int:review_id>/decision",
    methods=["POST"],
)
def ingredient_duplicate_decision_route(review_id):
    active_public_user = current_public_user()
    payload = request.get_json(silent=True) if request.is_json else request.form
    payload = payload if isinstance(payload, dict) or hasattr(payload, "get") else {}
    result = ingredient_duplicate_reviews.decide_duplicate_review(
        review_id,
        payload.get("action"),
        target_ingredient_id=payload.get("target_ingredient_id"),
        allow_other_users=is_admin_user(active_public_user),
    )
    if result.get("ok"):
        if result.get("action") == "merge":
            merge = result.get("merge") or {}
            message = (
                f"Merged {merge.get('source_name')} into {merge.get('target_name')} and kept "
                "the removed name as an alias."
            )
        elif result.get("action") == "related":
            message = "Marked as a related variant. This pair will not be suggested again."
        else:
            message = "Marked as not a duplicate. This pair will not be suggested again."
        return jsonify({
            **result,
            "success": True,
            "message": message,
        })
    return jsonify({
        **result,
        "success": False,
    }), int(result.get("status") or 400)


@main_bp.route(
    "/api/master-data/ingredients/duplicate-reviews/<int:review_id>/restore",
    methods=["POST"],
)
def ingredient_duplicate_restore_decision_route(review_id):
    active_public_user = current_public_user()
    result = ingredient_duplicate_reviews.restore_duplicate_review_decision(
        review_id,
        allow_other_users=is_admin_user(active_public_user),
    )
    if not result.get("ok"):
        return jsonify({**result, "success": False}), int(result.get("status") or 400)
    return jsonify({
        **result,
        "success": True,
        "message": (
            f"Restored {result.get('left_name')} and {result.get('right_name')} "
            "to the duplicate review queue."
        ),
    })


@main_bp.route(
    "/api/master-data/ingredients/duplicate-reviews/bulk-decision",
    methods=["POST"],
)
def ingredient_duplicate_bulk_decision_route():
    active_public_user = current_public_user()
    payload = request.get_json(silent=True) if request.is_json else {}
    payload = payload if isinstance(payload, dict) else {}
    result = ingredient_duplicate_reviews.decide_duplicate_reviews(
        payload.get("decisions"),
        allow_other_users=is_admin_user(active_public_user),
    )
    if not result.get("ok"):
        return jsonify({**result, "success": False}), int(result.get("status") or 400)

    succeeded_count = int(result.get("succeeded_count") or 0)
    failed_count = int(result.get("failed_count") or 0)
    merged_count = int(result.get("merged_count") or 0)
    message = f"Applied {succeeded_count} bulk review decision{'s' if succeeded_count != 1 else ''}."
    if failed_count:
        message += f" {failed_count} item{'s' if failed_count != 1 else ''} could not be applied."
    if merged_count:
        message += f" {merged_count} duplicate pair{'s' if merged_count != 1 else ''} merged."
        session["recipe_master_data_messages"] = [{
            "category": "success" if not failed_count else "warning",
            "text": message,
        }]
    return jsonify({
        **result,
        "success": True,
        "message": message,
    })


@main_bp.route("/api/master-data/ingredients/merges/undo-preview")
def preview_ingredient_master_merge_undo_route():
    active_public_user = current_public_user()
    workspace_user_id = ingredient_duplicate_review_workspace(active_public_user, request.args)
    if not workspace_user_id:
        return jsonify({
            "ok": False,
            "success": False,
            "error": "Choose one user workspace before previewing an ingredient merge undo.",
        }), 400

    result = recipe_master_data.ingredient_merge_undo_preview(
        workspace_user_id,
        merge_id=request.args.get("merge_id"),
    )
    if not result.get("ok"):
        return jsonify({**result, "success": False}), int(result.get("status") or 400)
    return jsonify({
        "ok": True,
        "success": True,
        "merge": result,
        "merges": result.get("undoable_merges", []),
    })


@main_bp.route("/api/master-data/ingredients/merges/undo", methods=["POST"])
def undo_ingredient_master_merge_route():
    active_public_user = current_public_user()
    payload = request.get_json(silent=True) if request.is_json else request.form
    payload = payload if isinstance(payload, dict) or hasattr(payload, "get") else {}
    workspace_user_id = ingredient_duplicate_review_workspace(active_public_user, payload)
    if not workspace_user_id:
        return jsonify({
            "ok": False,
            "success": False,
            "error": "Choose one user workspace before undoing an ingredient merge.",
        }), 400

    result = recipe_master_data.undo_last_ingredient_master_merge(
        workspace_user_id,
        expected_merge_id=payload.get("merge_id"),
    )
    if not result.get("ok"):
        return jsonify({**result, "success": False}), int(result.get("status") or 400)

    restored_count = int(result.get("restored_reference_count") or 0)
    message = (
        f"Restored {result.get('source_name')} after undoing its merge into "
        f"{result.get('target_name')}; restored {restored_count} recipe "
        f"reference{'s' if restored_count != 1 else ''}."
    )
    return jsonify({
        **result,
        "success": True,
        "message": message,
        "undo_available": bool(result.get("next_merge")),
    })


@main_bp.route("/api/master-data/<record_type>/<int:record_id>/references")
def master_data_record_references_route(record_type, record_id):
    if record_type not in MASTER_DATA_PAGE_CONFIG:
        return jsonify({
            "ok": False,
            "success": False,
            "error": "Unsupported master data type.",
        }), 404

    active_public_user = current_public_user()
    scope_info = master_data_scope(is_admin_user(active_public_user), record_type=record_type)
    references = recipe_master_data.list_master_record_recipe_references(
        record_type,
        record_id,
        user_id=scope_info["user_id"],
        include_all_users=scope_info["include_all_users"],
        limit=int_query_arg("limit", 25, minimum=1, maximum=500),
        offset=int_query_arg("offset", 0, minimum=0),
    )
    if not references.get("record"):
        return jsonify({
            "ok": False,
            "success": False,
            "error": "Master data record was not found for this scope.",
        }), 404

    enriched_references = []
    for reference in references.get("references", []):
        recipe_url = recipe_master_data.clean_text(reference.get("recipe_url"))
        reference = dict(reference)
        reference_owner_user_id = str(reference.get("user_id") or "")
        active_viewer_user_id = str((active_public_user or {}).get("user_id") or "")
        # An administrator can inspect another account's master-data
        # references, but /recipe/edit always resolves the signed-in viewer's
        # workspace. Emitting an admin-viewer editor URL here would therefore
        # open an unrelated recipe (or an empty editor) and misrepresent the
        # selected target scope.
        reference["edit_url"] = (
            recipe_edit_page_url(recipe_url)
            if reference_owner_user_id == active_viewer_user_id
            else ""
        )
        cover_image = reference.get("cover_image") if isinstance(reference.get("cover_image"), dict) else {}
        rendered_cover_image = recipe_cover_image_for_view(
            recipe_url,
            {
                "recipe_title": reference.get("recipe_title"),
                "cover_image": cover_image,
            },
            {"cover_image": cover_image},
            variants=("thumb", "detail"),
        )
        reference["recipe_image_url"] = (
            rendered_cover_image.get("thumb_url")
            or rendered_cover_image.get("display_url")
            or rendered_cover_image.get("src")
            or ""
        )
        reference["recipe_image_full_url"] = (
            rendered_cover_image.get("full_url")
            or rendered_cover_image.get("detail_url")
            or rendered_cover_image.get("display_url")
            or rendered_cover_image.get("src")
            or ""
        )
        reference["recipe_image_srcset"] = rendered_cover_image.get("srcset") or ""
        reference["recipe_image_alt"] = (
            rendered_cover_image.get("alt")
            or f"{reference.get('recipe_title') or 'Recipe'} image"
        )
        enriched_references.append(reference)

    return jsonify({
        "ok": True,
        "success": True,
        "record_type": record_type,
        "record": references.get("record"),
        "references": enriched_references,
        "total": int(references.get("total") or 0),
        "total_reference_count": int(references.get("total_reference_count") or 0),
        "ingredient_name_recipe_count": int(
            references.get("ingredient_name_recipe_count") or 0
        ),
        "buy_as_recipe_count": int(references.get("buy_as_recipe_count") or 0),
        "limit": int(references.get("limit") or 0),
        "next_offset": references.get("next_offset"),
    })


@main_bp.route("/api/master-data/ingredients/<int:ingredient_id>/editor")
def ingredient_master_editor_route(ingredient_id):
    record = recipe_master_data.master_record_for_id(
        "ingredients", ingredient_id, include_all_users=is_admin_user(current_public_user()),
    )
    if not record:
        return jsonify({"ok": False, "error": "Ingredient record was not found."}), 404
    return jsonify({"ok": True, **ingredient_editor.ingredient_editor_context(record)})


@main_bp.route("/api/master-data/ingredients/<int:ingredient_id>/image-preview", methods=["POST"])
def ingredient_master_image_preview_route(ingredient_id):
    record = recipe_master_data.master_record_for_id(
        "ingredients", ingredient_id, include_all_users=is_admin_user(current_public_user()),
    )
    if not record:
        return jsonify({"ok": False, "error": "Ingredient record was not found."}), 404
    payload = request.get_json(silent=True) if request.is_json else {}
    payload = payload if isinstance(payload, dict) else {}
    try:
        if payload.get("name"):
            record = {**record, "name": recipe_master_data.clean_text(payload["name"])[:160]}
        preview = ingredient_editor.prepare_ingredient_image(
            record, uploaded_file=request.files.get("image"), generate=payload.get("action") == "generate",
        )
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception:
        current_app.logger.exception("Ingredient image preview failed")
        return jsonify({"ok": False, "error": "The image could not be prepared. Please try again."}), 502
    return jsonify({"ok": True, **preview})


@main_bp.route("/admin/master-data/ingredients/<int:ingredient_id>", methods=["POST"])
def update_ingredient_master_record_route(ingredient_id):
    active_public_user = current_public_user()
    allow_other_users = is_admin_user(active_public_user)
    payload = request.get_json(silent=True) if request.is_json else request.form
    payload = payload if isinstance(payload, dict) or hasattr(payload, "get") else {}
    redirect_url = canonicalize_master_data_redirect_url(
        payload.get("redirect_url"),
        default_page="ingredients",
    )
    image = None
    if request.is_json and payload.get("image") is not None:
        record = recipe_master_data.master_record_for_id("ingredients", ingredient_id, include_all_users=allow_other_users)
        if not record:
            return jsonify({"ok": False, "error": "Ingredient record was not found."}), 404
        try:
            image = ingredient_editor.resolve_ingredient_image(record, payload["image"])
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc), "result": {"errors": {"image": str(exc)}}}), 400
    result = recipe_master_data.update_ingredient_master_record(
        ingredient_id,
        payload.get("name"),
        payload.get("normalized_name"),
        payload.get("store_section"),
        allow_other_users=allow_other_users,
        aliases=payload.get("aliases") if request.is_json else None,
        food_relationships=payload.get("food_relationships") if request.is_json else None,
        image=image,
        order=payload.get("order") if request.is_json else None,
    )
    if result.get("ok"):
        if result.get("changed"):
            message = f"Ingredient master record updated: {result.get('name')}."
        else:
            message = f"Ingredient master record was already up to date: {result.get('name')}."
        category = "success"
    else:
        message = result.get("error") or "Ingredient master record could not be updated."
        category = "error"

    session["recipe_master_data_messages"] = [{
        "category": category,
        "text": message,
    }]
    wants_json = (
        request.is_json
        or request.headers.get("X-Requested-With") == "fetch"
        or request.accept_mimetypes.best == "application/json"
    )
    if wants_json:
        status = 200 if result.get("ok") else int(result.get("status") or 400)
        return jsonify({
            "ok": result.get("ok", False),
            "success": result.get("ok", False),
            "category": category,
            "message": message,
            "result": result,
            "redirect_url": redirect_url,
        }), status

    return redirect(redirect_url)


@main_bp.route("/admin/master-data/ingredients/<int:ingredient_id>/delete", methods=["POST"])
def delete_ingredient_master_record_route(ingredient_id):
    payload = request.get_json(silent=True) if request.is_json else request.form
    payload = payload if isinstance(payload, dict) or hasattr(payload, "get") else {}
    redirect_url = canonicalize_master_data_redirect_url(
        payload.get("redirect_url"), default_page="ingredients",
    )
    confirmation = payload.get("confirm")
    if not request.is_json:
        confirmation = confirmation == "true"
    result = ingredient_deletion.delete_ingredient_master_record(
        ingredient_id, confirm=confirmation,
        allow_other_users=is_admin_user(current_public_user()),
    )
    message = result.get("message") or result.get("error") or "Ingredient could not be deleted."
    category = "success" if result.get("ok") else "error"
    wants_json = (
        request.is_json or request.headers.get("X-Requested-With") == "fetch"
        or request.accept_mimetypes.best == "application/json"
    )
    if wants_json:
        return jsonify({
            "ok": result.get("ok", False), "success": result.get("ok", False),
            "category": category, "message": message, "error": result.get("error", ""),
            "result": result, "redirect_url": redirect_url,
        }), 200 if result.get("ok") else int(result.get("status") or 400)
    session["recipe_master_data_messages"] = [{"category": category, "text": message}]
    return redirect(redirect_url)


@main_bp.route("/api/master-data/ingredients/<int:ingredient_id>/order", methods=["PATCH"])
def reorder_ingredient_master_record_route(ingredient_id):
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        payload = {}
    result = recipe_master_data.move_ingredient_master_record(
        ingredient_id, payload.get("position"), payload.get("expected_ids"),
        allow_other_users=is_admin_user(current_public_user()),
    )
    return jsonify(result), 200 if result.get("ok") else int(result.get("status") or 400)


@main_bp.route("/api/master-data/ingredients/<int:ingredient_id>/merge-options")
def ingredient_master_merge_options_route(ingredient_id):
    active_public_user = current_public_user()
    allow_other_users = is_admin_user(active_public_user)
    source = recipe_master_data.master_record_for_id(
        "ingredients",
        ingredient_id,
        include_all_users=allow_other_users,
    )
    if not source:
        return jsonify({
            "ok": False,
            "success": False,
            "error": "Ingredient record was not found.",
        }), 404

    source_reference_count = recipe_master_data.count_ingredient_merge_references(
        source["id"],
        user_id=source["user_id"],
    )
    search = recipe_master_data.clean_text(request.args.get("search"))
    limit = int_query_arg("limit", 20, minimum=1, maximum=50)
    rows = recipe_master_data.list_ingredients(
        user_id=source["user_id"],
        search=search,
        limit=min(50, limit + 1),
        sort="usage_count_desc" if not search else "name_asc",
    )
    candidates = [
        row
        for row in rows
        if int(row.get("id") or 0) != int(source["id"])
    ][:limit]
    return jsonify({
        "ok": True,
        "success": True,
        "search": search,
        "source": {
            "ingredient_id": int(source["id"]),
            "name": recipe_master_data.clean_text(source.get("name")),
            "normalized_name": recipe_master_data.normalized_master_name(source.get("normalized_name")),
            "usage_count": recipe_master_data.count_ingredient_usage(
                source["id"],
                user_id=source["user_id"],
            ),
            "reference_count": source_reference_count,
        },
        "ingredients": [
            {
                "ingredient_id": int(row.get("id") or 0),
                "name": recipe_master_data.clean_text(row.get("name")),
                "normalized_name": recipe_master_data.normalized_master_name(
                    row.get("normalized_name") or row.get("name")
                ),
                "store_section": recipe_master_data.clean_ingredient_store_section(
                    row.get("store_section")
                ),
                "image_url": recipe_master_data.clean_text(row.get("image_url")),
                "usage_count": int(row.get("usage_count") or 0),
                "aliases": [
                    recipe_master_data.clean_text(alias)
                    for alias in row.get("aliases", [])
                    if recipe_master_data.clean_text(alias)
                ],
            }
            for row in candidates
        ],
    })


@main_bp.route("/admin/master-data/ingredients/<int:ingredient_id>/merge", methods=["POST"])
def merge_ingredient_master_record_route(ingredient_id):
    active_public_user = current_public_user()
    allow_other_users = is_admin_user(active_public_user)
    payload = request.get_json(silent=True) if request.is_json else request.form
    payload = payload if isinstance(payload, dict) or hasattr(payload, "get") else {}
    redirect_url = canonicalize_master_data_redirect_url(
        payload.get("redirect_url"),
        default_page="ingredients",
    )
    result = recipe_master_data.merge_ingredient_master_records(
        ingredient_id,
        payload.get("target_ingredient_id"),
        allow_other_users=allow_other_users,
    )
    if result.get("ok"):
        moved_count = int(result.get("moved_reference_count") or 0)
        message = (
            f"Merged {result.get('source_name')} into {result.get('target_name')}; "
            f"moved {moved_count} recipe reference{'s' if moved_count != 1 else ''} "
            "and kept the old name as an alias."
        )
        category = "success"
    else:
        message = result.get("error") or "Ingredient records could not be merged."
        category = "error"

    session["recipe_master_data_messages"] = [{
        "category": category,
        "text": message,
    }]
    wants_json = (
        request.is_json
        or request.headers.get("X-Requested-With") == "fetch"
        or request.accept_mimetypes.best == "application/json"
    )
    if wants_json:
        status = 200 if result.get("ok") else int(result.get("status") or 400)
        return jsonify({
            "ok": result.get("ok", False),
            "success": result.get("ok", False),
            "category": category,
            "message": message,
            "result": result,
            "redirect_url": redirect_url,
        }), status

    return redirect(redirect_url)


@main_bp.route("/admin/master-data/ingredients/<int:ingredient_id>/store-section", methods=["POST"])
def update_ingredient_master_store_section_route(ingredient_id):
    active_public_user = current_public_user()
    allow_other_users = is_admin_user(active_public_user)
    redirect_url = canonicalize_master_data_redirect_url(
        request.form.get("redirect_url"),
        default_page="ingredients",
    )
    result = recipe_master_data.update_ingredient_store_section(
        ingredient_id,
        request.form.get("store_section"),
        allow_other_users=allow_other_users,
    )
    if result.get("ok"):
        section = result.get("store_section") or "MISC"
        if result.get("changed"):
            message = f"Store section updated to {section}."
        else:
            message = f"Store section was already {section}."
        category = "success"
    else:
        message = result.get("error") or "Store section could not be updated."
        category = "error"

    session["recipe_master_data_messages"] = [{
        "category": category,
        "text": message,
    }]

    wants_json = (
        request.headers.get("X-Requested-With") == "fetch"
        or request.accept_mimetypes.best == "application/json"
    )
    if wants_json:
        return jsonify({
            "ok": result.get("ok", False),
            "success": result.get("ok", False),
            "category": category,
            "message": message,
            "result": result,
            "redirect_url": redirect_url,
        }), 200 if result.get("ok") else 404

    return redirect(redirect_url)


@main_bp.route("/admin/master-data/backfill", methods=["POST"])
def recipe_master_data_backfill_route():
    active_public_user = current_public_user()
    if not is_admin_user(active_public_user):
        return jsonify({
            "ok": False,
            "success": False,
            "error": "Admin access is required.",
        }), 403

    record_type = str(request.form.get("record_type") or "ingredients").strip()
    if record_type not in MASTER_DATA_PAGE_CONFIG:
        record_type = "ingredients"
    scope_info = master_data_form_scope()
    redirect_url = canonicalize_master_data_redirect_url(
        request.form.get("redirect_url"),
        default_page=record_type,
        fallback_scope_info=scope_info,
    )

    include_legacy = str(request.form.get("include_legacy") or "").strip().lower() in {"1", "true", "yes", "on"}
    force = str(request.form.get("force") or "").strip().lower() in {"1", "true", "yes", "on"}
    job_id = recipe_master_data.clean_text(request.form.get("job_id")) or uuid.uuid4().hex
    wants_json = (
        request.headers.get("X-Requested-With") == "fetch"
        or request.accept_mimetypes.best == "application/json"
    )
    recipe_master_data.start_recipe_master_backfill_progress(
        job_id,
        include_legacy=include_legacy,
        force=force,
    )

    try:
        result = recipe_master_data.backfill_all_recipe_master_records(
            include_legacy=include_legacy,
            force=force,
            progress_callback=lambda event, payload: recipe_master_data.update_recipe_master_backfill_progress(
                job_id,
                event,
                payload,
            ),
        )
        if result.get("skipped"):
            message = (
                "Backfill was skipped because the recipe master migration marker already exists. "
                "Use Force rerun if you need to rebuild it."
            )
            category = "warning"
        else:
            message = (
                "Backfill finished: "
                f"{int(result.get('users') or 0)} users, "
                f"{int(result.get('recipes') or 0)} recipes, "
                f"{int(result.get('ingredient_rows') or 0)} ingredient links, "
                f"{int(result.get('equipment_rows') or 0)} equipment links."
            )
            category = "success"
    except Exception as exc:
        message = f"Backfill failed: {exc}"
        category = "error"
        recipe_master_data.update_recipe_master_backfill_progress(
            job_id,
            "failed",
            {"error": message},
        )

    progress = recipe_master_data.recipe_master_backfill_progress(job_id)

    session[
        "equipment_master_data_messages"
        if record_type == "equipment" else "recipe_master_data_messages"
    ] = [{
        "category": category,
        "text": message,
    }]

    if wants_json:
        return jsonify({
            "ok": category != "error",
            "success": category != "error",
            "job_id": job_id,
            "category": category,
            "message": message,
            "progress": progress,
            "redirect_url": redirect_url,
        }), 200 if category != "error" else 500

    return redirect(redirect_url)


@main_bp.route("/api/master-data/backfill-status")
def recipe_master_data_backfill_status_route():
    active_public_user = current_public_user()
    if not is_admin_user(active_public_user):
        return jsonify({
            "ok": False,
            "success": False,
            "error": "Admin access is required.",
        }), 403

    job_id = recipe_master_data.clean_text(request.args.get("job_id"))
    progress = recipe_master_data.recipe_master_backfill_progress(job_id)
    if not progress:
        return jsonify({
            "ok": False,
            "success": False,
            "error": "No backfill progress was found.",
        }), 404

    return jsonify({
        "ok": True,
        "success": True,
        "progress": progress,
    })


@main_bp.route("/api/master-data/generate-missing-images", methods=["POST"])
def recipe_master_data_generate_missing_images_route():
    active_public_user = current_public_user()
    if not is_admin_user(active_public_user):
        return jsonify({
            "ok": False,
            "success": False,
            "error": "Admin access is required.",
        }), 403

    record_type = recipe_master_data.clean_text(request.form.get("record_type")) or "ingredients"
    if record_type not in MASTER_DATA_PAGE_CONFIG:
        return jsonify({
            "ok": False,
            "success": False,
            "error": "Missing-image generation is not available for this master data type.",
        }), 400

    scope_info = master_data_form_scope(record_type=record_type)
    redirect_url = canonicalize_master_data_redirect_url(
        request.form.get("redirect_url"),
        default_page=record_type,
        fallback_scope_info=scope_info,
    )

    job_id = recipe_master_data.clean_text(request.form.get("job_id")) or uuid.uuid4().hex
    search = recipe_master_data.clean_text(request.form.get("search"))
    progress = recipe_master_images.start_master_image_generation_job(
        job_id,
        record_type=record_type,
        user_id=scope_info["user_id"],
        include_all_users=scope_info["include_all_users"],
        search=search,
    )

    return jsonify({
        "ok": True,
        "success": True,
        "job_id": job_id,
        "progress": progress,
        "scope": scope_info["scope"],
        "user_id": scope_info["user_id"],
        "include_all_users": scope_info["include_all_users"],
        "redirect_url": redirect_url,
    })


@main_bp.route("/api/master-data/image-generation-status")
def recipe_master_data_image_generation_status_route():
    active_public_user = current_public_user()
    if not is_admin_user(active_public_user):
        return jsonify({
            "ok": False,
            "success": False,
            "error": "Admin access is required.",
        }), 403

    job_id = recipe_master_data.clean_text(request.args.get("job_id"))
    progress = recipe_master_images.master_image_progress(job_id)
    if not progress or (
        progress.get("record_type") == "equipment"
        and (
            progress.get("include_all_users")
            or progress.get("user_id") != recipe_master_data.scoped_recipe_user_id()
        )
    ):
        return jsonify({
            "ok": False,
            "success": False,
            "error": "No image-generation progress was found.",
        }), 404

    return jsonify({
        "ok": True,
        "success": True,
        "progress": progress,
    })


@main_bp.route("/api/device-stale", methods=["POST"])
def api_device_stale_route():
    return api_device_status_route()


@main_bp.route("/api/device-status", methods=["POST"])
def api_device_status_route():
    payload = request.get_json(silent=True) or {}
    user_id = str(active_user_id() or "").strip()
    guest_session_id = str(active_guest_session_id() or "").strip()
    if not user_id:
        payload = dict(payload)
        payload.pop("user_id", None)
    event = record_device_status_event(
        payload,
        request_user_agent=request.headers.get("User-Agent", ""),
        session_user_id=user_id,
        guest_session_id=guest_session_id,
    )
    if event.get("write_suppressed"):
        return jsonify({
            "ok": True,
            "recorded": False,
            "event": {
                "timestamp": None,
                "device_id": None,
                "stale_reason": None,
            },
        })

    return jsonify({
        "ok": True,
        "event": {
            "timestamp": event.get("timestamp"),
            "device_id": event.get("device_id"),
            "stale_reason": event.get("stale_reason"),
        },
    })


@main_bp.route("/api/openai_usage_dashboard", methods=["GET"])
def api_openai_usage_dashboard_route():
    return jsonify({
        "ok": True,
        "dashboard": openai_usage_dashboard_for_user(current_public_user()),
    })


@main_bp.get("/admin/chatgpt-models/review/<operation>")
def adaptive_review_download(operation):
    from flask import send_file
    from PushShoppingList.services.storage_service import user_data_root

    user = current_public_user()
    if not is_admin_user(user):
        abort(403)
    if not re.fullmatch(r"[0-9a-f]{32}", operation):
        abort(404)
    path = user_data_root(user["user_id"]) / "adaptive_review" / (operation + ".json")
    if not path.is_file():
        abort(404)
    response = send_file(path, as_attachment=True, download_name="unverified-" + operation + ".json")
    response.headers["Cache-Control"] = "private, no-store"
    return response


@main_bp.route("/admin/chatgpt-models", methods=["POST"])
def update_chatgpt_models_route():
    user = current_public_user()
    if not is_admin_user(user):
        return jsonify({
            "ok": False,
            "success": False,
            "error": "Admin access is required.",
        }), 403

    show_advanced_models = request.form.get("show_advanced_models") == "1"
    action = request.form.get("action")
    strategy = request.form.get("strategy", DEFAULT_STRATEGY)
    if strategy not in STRATEGIES:
        return jsonify(ok=False, error="Unknown recommendation strategy."), 400
    panel_request = request.headers.get("X-Model-Panel") == "1"
    refresh_models = action in ("refresh_models", "check_health")
    errors = []
    if refresh_models:
        message = "Refreshing OpenAI model list."
    elif action == "refresh_recommendations":
        message = "Recommendations refreshed."
    else:
        result = update_openai_model_settings_for_admin(user, request.form)
        errors = result.get("errors", [])
        message = "AI model settings updated."

    if panel_request:
        if errors:
            return jsonify(ok=False, errors=errors), 422
        dashboard = chatgpt_models_dashboard_for_user(
            user, show_advanced_models=show_advanced_models, force_refresh=refresh_models, strategy=strategy
        )
        return jsonify(ok=True, unverified=dashboard["unverified"], html=render_template(
            "sections/chatgpt_models.html", chatgpt_models_dashboard=dashboard
        ))

    session["chatgpt_model_force_refresh"] = refresh_models
    session["chatgpt_model_show_advanced"] = show_advanced_models
    session["chatgpt_model_messages"] = [
        {"category": "error", "text": error} for error in errors
    ] or [{"category": "success", "text": message}]
    return redirect(url_for("main_bp.index", account_panel="chatgpt_models", _anchor="chatGptModelsSection"))


def recipe_pdf_rows(user, history, items, state):
    """Send only display metadata and authorized destinations to the browser."""
    from PushShoppingList.services.pdf_publication_service import cloud_state
    rows = []
    for key, pdf in items.items():
        link = pdf.get("active_share")
        cloud = pdf["r2_public_url"]
        local = pdf["local_available"]
        filename = pdf["pdf_filename"]
        storage = pdf["storage"]
        recipe_group = pdf_health.recipe_group(pdf)
        view = url_for("pdf_bp.view_pdf_route", pdf_filename=filename, storage=storage) if local else cloud
        report = pdf_health.saved_result(history, user, pdf)
        rows.append({
            "id": key, "kind": pdf_health.kind(pdf),
            "recipe_group": recipe_group, "recipe_title": pdf["title"] if recipe_group else "",
            "local": local, "cloud": bool(cloud or pdf["r2_object_key"]),
            "health": report, "cloud_state": cloud_state(user, pdf, report),
            "filename": filename, "title": pdf_trash.title(state, key, pdf), "storage": storage,
            "size": pdf["size"] or None, "modified": pdf["modified_at"], "created": pdf.get("created_at"),
            "uploaded": pdf["r2_uploaded_at"], "recipe": pdf["recipe_url"],
            "can_publish": local and bool(pdf["recipe_url"]),
            "view": view, "public_url": cloud, "expired": bool(pdf.get("expired")),
            "link": {
                "share_url": url_for("pdf_bp.share_pdf_route", token=link["token"], _external=True),
                "token": link["token"], "created_at": link["created_at"], "expires_at": link["expires_at"],
                "allow_download": link["allow_download"],
            } if link else None,
        })
    return rows


US_STATE_ABBREVIATIONS = {
    "alabama": "AL",
    "alaska": "AK",
    "arizona": "AZ",
    "arkansas": "AR",
    "california": "CA",
    "colorado": "CO",
    "connecticut": "CT",
    "delaware": "DE",
    "district of columbia": "DC",
    "florida": "FL",
    "georgia": "GA",
    "hawaii": "HI",
    "idaho": "ID",
    "illinois": "IL",
    "indiana": "IN",
    "iowa": "IA",
    "kansas": "KS",
    "kentucky": "KY",
    "louisiana": "LA",
    "maine": "ME",
    "maryland": "MD",
    "massachusetts": "MA",
    "michigan": "MI",
    "minnesota": "MN",
    "mississippi": "MS",
    "missouri": "MO",
    "montana": "MT",
    "nebraska": "NE",
    "nevada": "NV",
    "new hampshire": "NH",
    "new jersey": "NJ",
    "new mexico": "NM",
    "new york": "NY",
    "north carolina": "NC",
    "north dakota": "ND",
    "ohio": "OH",
    "oklahoma": "OK",
    "oregon": "OR",
    "pennsylvania": "PA",
    "rhode island": "RI",
    "south carolina": "SC",
    "south dakota": "SD",
    "tennessee": "TN",
    "texas": "TX",
    "utah": "UT",
    "vermont": "VT",
    "virginia": "VA",
    "washington": "WA",
    "west virginia": "WV",
    "wisconsin": "WI",
    "wyoming": "WY",
}


DEFAULT_STORES = {
    "aldi": {
        "label": "Aldi",
        "url": "https://www.aldi.us/store/aldi/s?k=",
        "urlStoreSelector": "https://info.aldi.us/stores",
    },
    "kroger": {
        "label": "Kroger",
        "url": "https://www.kroger.com/search?query=",
        "urlStoreSelector": "https://www.kroger.com/stores/search",
    },
    "walmart": {
        "label": "Walmart",
        "url": "https://www.walmart.com/search?q=",
        "urlStoreSelector": "https://www.walmart.com/",
    },
    "meijer": {
        "label": "Meijer",
        "url": "https://www.meijer.com/shopping/search.html?text=",
        "urlStoreSelector": "https://www.meijer.com/",
    },
    "target": {
        "label": "Target",
        "url": "https://www.target.com/s?searchTerm=",
        "urlStoreSelector": "https://www.target.com/store-locator/find-stores",
    },
    "costco": {
        "label": "Costco",
        "url": "https://www.costco.com/CatalogSearch?keyword=",
        "urlStoreSelector": "https://www.costco.com/s?keyword=&openFMW=true",
    },
}


def normalize(text):
    return " ".join(str(text).strip().lower().split())


def is_section_header(text):
    text = str(text or "").strip()
    return text.startswith("===") and text.endswith("===")


def shopping_items_only(items):
    return [
        item
        for item in items
        if not is_section_header(item)
    ]


def section_counts(items):
    counts = {}
    current_section = None

    for item in items:
        if is_section_header(item):
            current_section = item.replace("===", "").strip()
            counts.setdefault(current_section, 0)
            continue

        if current_section:
            counts[current_section] = counts.get(current_section, 0) + 1

    return counts


def recipe_pdf_public_url(recipe_url, pdf_kind=PDF_KIND_GENERATED_RECIPE, *, recipe_data=None):
    if recipe_data is None:
        recipe_data = load_saved_recipe_output(recipe_url)
    metadata = normalize_recipe_pdf_storage_metadata(recipe_data, pdf_kind)
    public_url = str(metadata.get("public_url") or "").strip()

    return public_url if is_shareable_pdf_public_url(public_url) else ""


def recipe_view_rows(recipe_urls, food_rules=None, image_variants=None, include_detail_images=True):
    rows = []
    recipe_ingredient_data = load_recipe_ingredients()

    for index, recipe in enumerate(recipe_urls, start=1):
        recipe_meta = recipe_ingredient_data.get(normalize_recipe_url_key(recipe["url"]), {})
        recipe_data = recipe_meta.get("shopping_preview_recipe")
        if not isinstance(recipe_data, dict):
            recipe_data = load_saved_recipe_output(recipe["url"])
        else:
            recipe_data = deepcopy(recipe_data)
            saved_recipe = load_saved_recipe_output(recipe["url"])
            recipe_data["favorite"] = bool(saved_recipe.get("favorite"))
            # Cover edits persist immediately, independently of the captured
            # shopping ingredients. Suppress the metadata fallback on removal.
            recipe_data["cover_image"] = deepcopy(saved_recipe.get("cover_image") or {})
            recipe_meta = {**recipe_meta, "cover_image": recipe_data["cover_image"]}
        recipe_quantity = effective_recipe_quantity(recipe.get("quantity") or 1, recipe_data, recipe_meta)
        cover_image = recipe_cover_image_for_view(
            recipe["url"],
            recipe_data,
            recipe_meta,
            variants=image_variants,
        )
        nutrition_summary = recipe_view_nutrition_summary(recipe_data.get("nutrition", {}))
        use_scaled_meta = scaled_recipe_metadata_matches(recipe_meta, recipe_quantity)
        scaled_ingredients = recipe_meta.get("scaled_ingredients", {}) if use_scaled_meta else {}
        scaled_servings = recipe_meta.get("scaled_servings") if use_scaled_meta else None
        sections = build_recipe_sections(
            recipe_data,
            recipe_quantity,
            scaled_ingredients,
            image_variants=image_variants,
        )

        rows.append({
            "number": index,
            "name": recipe_data.get("recipe_title") or recipe["name"],
            "url": recipe["url"],
            "source_type": recipe_data.get("source_type", ""),
            "ai_inferred": bool(recipe_data.get("ai_inferred")),
            "needs_ai_recipe": bool(recipe_data.get("needs_ai_recipe")),
            "recipe_status": recipe_data.get("recipe_status", ""),
            "menu_section": recipe_data.get("menu_section", ""),
            "menu_order_url": clean_display_text(recipe_data.get("menu_order_url") or recipe_data.get("deep_link_url")),
            "deep_link_url": clean_display_text(recipe_data.get("deep_link_url") or recipe_data.get("menu_order_url")),
            "parent_menu_snapshot_id": recipe_menu_snapshot_id(recipe_data),
            "menu_mega_snapshot_id": recipe_menu_snapshot_id(recipe_data),
            "source_href": recipe_source_href(recipe["url"]),
            "source_display_url": recipe_source_display_url(recipe["url"]),
            "pdf_public_url": recipe_pdf_public_url(recipe["url"]),
            "source_pdf_public_url": recipe_pdf_public_url(recipe["url"], PDF_KIND_WEBPAGE_BACKUP),
            "cover_image": cover_image,
            "description": recipe_description_for_view(recipe_data),
            "servings": recipe_base_servings(recipe_data) or "",
            "level": recipe_data.get("level", ""),
            "prep_time": recipe_data.get("prep_time", ""),
            "inactive_time": recipe_data.get("inactive_time", ""),
            "cook_time": recipe_data.get("cook_time", ""),
            "total_time": recipe_data.get("total_time", ""),
            "preview_time": recipe_preview_time_label(recipe_data),
            "quantity": recipe_quantity,
            "scaling_options": recipe_log_scaling_options(recipe_data, recipe_quantity),
            "archive_pdf_available": recipe_archive_pdf_exists(recipe["url"]),
            "food_rule_status": recipe_food_rule_status(recipe_data, food_rules=food_rules),
            "import_failure_status": recipe_import_failure_status(recipe_data),
            "rating": recipe_rating_for_view(recipe_data),
            "rating_stars": recipe_rating_stars_for_view(recipe_data),
            "favorite": bool(recipe_data.get("favorite")),
            "base_servings": recipe_base_servings(recipe_data),
            "scaled_servings": scaled_servings or scale_servings(recipe_base_servings(recipe_data), recipe_quantity),
            "serving_basis": nutrition_summary["serving_basis"],
            "calories": nutrition_summary["calories"],
            "equipment_items": (
                normalize_equipment_items(recipe_data.get("equipment", []), image_variants=image_variants)
                if include_detail_images
                else []
            ),
            "instruction_items": (
                normalize_instruction_items(recipe_data.get("instructions", []), image_variants=image_variants)
                if include_detail_images
                else []
            ),
            "recipe_notes": recipe_notes_for_view(recipe_data),
            "nutrition_items": normalize_nutrition_items(recipe_data.get("nutrition", {})),
            "sections": sections,
        })

    return rows


def recipe_view_nutrition_summary(nutrition):
    if not isinstance(nutrition, dict):
        return {"serving_basis": "", "calories": ""}

    return {
        "serving_basis": clean_display_text(nutrition.get("serving_basis")),
        "calories": clean_display_text(nutrition.get("calories")),
    }


def recipe_description_for_view(recipe_data):
    if not isinstance(recipe_data, dict):
        return ""

    for key in ("description", "summary", "recipe_description", "excerpt"):
        value = clean_display_text(recipe_data.get(key))
        if value:
            return value

    return ""


def recipe_notes_for_view(recipe_data):
    recipe_data = recipe_data if isinstance(recipe_data, dict) else {}
    sections = []

    if "recipe_notes" in recipe_data:
        sections = normalize_recipe_note_sections(recipe_data["recipe_notes"])
    else:
        for key in ("recipe_note_sections", "source_notes"):
            sections.extend(normalize_recipe_note_sections(recipe_data.get(key)))
        raw = recipe_data.get("raw") if isinstance(recipe_data.get("raw"), dict) else {}
        for key in ("recipe_notes", "recipe_note_sections", "source_notes"):
            sections.extend(normalize_recipe_note_sections(raw.get(key)))

    seen = set()
    unique_sections = []
    for section in sections:
        heading = clean_display_text(section.get("heading"))
        items = [
            clean_display_text(item)
            for item in section.get("items", [])
            if clean_display_text(item)
        ]
        if not heading and not items:
            continue
        signature = (heading.lower(), tuple(item.lower() for item in items))
        if signature in seen:
            continue
        seen.add(signature)
        unique_sections.append({
            "heading": heading,
            "items": items,
        })

    return unique_sections


def recipe_import_failure_status(recipe_data):
    recipe_data = recipe_data if isinstance(recipe_data, dict) else {}
    failures = recipe_data.get("menu_import_failures")
    normalized = []
    if isinstance(failures, list):
        for failure in failures:
            if not isinstance(failure, dict):
                continue
            stage = clean_display_text(failure.get("stage"))
            error = clean_display_text(failure.get("error") or failure.get("message"))
            if stage or error:
                normalized.append({
                    "stage": stage,
                    "error": error,
                    "failed_at": clean_display_text(failure.get("failed_at")),
                })

    if not normalized and (
        recipe_data.get("menu_import_failed")
        or recipe_data.get("menu_import_failure_error")
        or recipe_data.get("menu_import_failure_stage")
    ):
        normalized.append({
            "stage": clean_display_text(recipe_data.get("menu_import_failure_stage")),
            "error": clean_display_text(recipe_data.get("menu_import_failure_error")),
            "failed_at": clean_display_text(recipe_data.get("menu_import_failure_at")),
        })

    if not normalized:
        return {
            "failed": False,
            "label": "",
            "title": "",
            "stage": "",
            "error": "",
            "failures": [],
        }

    latest = normalized[-1]
    stage = latest.get("stage") or "Import"
    error = latest.get("error") or "This item failed during import."
    label = f"Failed: {stage}" if stage else "Failed"
    return {
        "failed": True,
        "label": label,
        "title": f"{stage}: {error}" if stage and error else error or label,
        "stage": stage,
        "error": error,
        "failures": normalized,
    }


def recipe_menu_snapshot_id(recipe_data):
    recipe_data = recipe_data if isinstance(recipe_data, dict) else {}
    metadata = recipe_data.get("source_metadata") if isinstance(recipe_data.get("source_metadata"), dict) else {}
    return clean_display_text(
        recipe_data.get("parent_menu_snapshot_id")
        or recipe_data.get("menu_mega_snapshot_id")
        or recipe_data.get("menu_snapshot_id")
        or metadata.get("parent_menu_snapshot_id")
        or metadata.get("menu_mega_snapshot_id")
        or metadata.get("menu_snapshot_id")
    )


def recipe_rating_for_view(recipe_data):
    try:
        rating = int((recipe_data or {}).get("rating") or 0)
    except (TypeError, ValueError):
        return 0

    return max(0, min(5, rating))


def recipe_rating_stars_for_view(recipe_data):
    rating = recipe_rating_for_view(recipe_data)

    return "\u2605" * rating + "\u2606" * (5 - rating)


def apply_cookbook_assignments_to_recipe_rows(rows, cookbook_assignments):
    cookbook_assignments = cookbook_assignments or {}

    for row in rows:
        recipe_key = normalize_recipe_url_key(row.get("url", ""))
        cookbook_assignment = cookbook_assignments.get(recipe_key, {})
        row["cookbook_id"] = cookbook_assignment.get("cookbook_id", "")
        row["cookbook_name"] = cookbook_assignment.get("cookbook_name", "")
        row["cookbook_is_unclassified"] = cookbook_assignment.get("cookbook_is_unclassified", False)

    return rows


def recipe_url_log_rows(
    recipe_urls,
    cookbook_assignments=None,
    food_rules=None,
    image_variants=None,
    recipe_ingredient_data=None,
    *,
    library=False,
    projection=None,
    include_review=True,
):
    rows = []
    recipe_ingredient_data = (
        recipe_ingredient_data
        if isinstance(recipe_ingredient_data, dict)
        else load_recipe_ingredients()
    )
    cookbook_assignments = cookbook_assignments or {}

    for recipe in recipe_urls:
        recipe_key = normalize_recipe_url_key(recipe["url"])
        recipe_data = load_saved_recipe_output(recipe["url"])
        recipe_meta = recipe_ingredient_data.get(recipe_key, {})
        if projection is not None:
            cached = projection.lookup(recipe, recipe_data, recipe_meta)
            if cached is not None:
                rows.append(cached)
                continue
        status = {}
        if include_review:
            def review():
                return recipe_food_rule_status(recipe_data, food_rules=food_rules)
            status = projection.review(recipe["url"], recipe_data, review) if projection else review()
        nutrition_summary = recipe_view_nutrition_summary(recipe_data.get("nutrition", {}))
        recipe_quantity = effective_recipe_quantity(recipe.get("quantity") or 1, recipe_data, recipe_meta)
        use_scaled_meta = scaled_recipe_metadata_matches(recipe_meta, recipe_quantity)
        scaled_servings = recipe_meta.get("scaled_servings") if use_scaled_meta else None
        cookbook_assignment = cookbook_assignments.get(recipe_key, {})
        rows.append({
            **recipe,
            "quantity": recipe_quantity,
            "scaling_options": recipe_log_scaling_options(recipe_data, recipe_quantity),
            "source_type": recipe_data.get("source_type", ""),
            "ai_inferred": bool(recipe_data.get("ai_inferred")),
            "needs_ai_recipe": bool(recipe_data.get("needs_ai_recipe")),
            "recipe_status": recipe_data.get("recipe_status", ""),
            "meal_type": recipe_data.get("meal_type", ""),
            "recipe_category": recipe_data.get("recipe_category") or recipe_data.get("category") or "",
            "recipe_tags": recipe_data.get("tags") or recipe_data.get("recipe_tags") or [],
            "menu_section": recipe_data.get("menu_section", ""),
            "menu_order_url": clean_display_text(recipe_data.get("menu_order_url") or recipe_data.get("deep_link_url")),
            "deep_link_url": clean_display_text(recipe_data.get("deep_link_url") or recipe_data.get("menu_order_url")),
            "parent_menu_snapshot_id": recipe_menu_snapshot_id(recipe_data),
            "menu_mega_snapshot_id": recipe_menu_snapshot_id(recipe_data),
            "source_href": recipe_source_href(recipe["url"]),
            "source_display_url": recipe_source_display_url(recipe["url"]),
            "pdf_public_url": recipe_pdf_public_url(recipe["url"], recipe_data=recipe_data),
            "source_pdf_public_url": recipe_pdf_public_url(recipe["url"], PDF_KIND_WEBPAGE_BACKUP, recipe_data=recipe_data),
            "cover_image": recipe_cover_image_for_view(
                recipe["url"],
                recipe_data,
                recipe_meta,
                variants=image_variants,
            ),
            "description": recipe_description_for_view(recipe_data),
            "servings": recipe_base_servings(recipe_data) or "",
            "level": recipe_data.get("level", ""),
            "prep_time": recipe_data.get("prep_time", ""),
            "inactive_time": recipe_data.get("inactive_time", ""),
            "cook_time": recipe_data.get("cook_time", ""),
            "total_time": recipe_data.get("total_time", ""),
            "food_rule_status": status,
            "import_failure_status": recipe_import_failure_status(recipe_data),
            "rating": recipe_rating_for_view(recipe_data),
            "rating_stars": recipe_rating_stars_for_view(recipe_data),
            "favorite": bool(recipe_data.get("favorite")),
            "archive_pdf_available": recipe_archive_pdf_exists(recipe["url"]),
            "base_servings": recipe_base_servings(recipe_data),
            "scaled_servings": scaled_servings or scale_servings(recipe_base_servings(recipe_data), recipe_quantity),
            "serving_basis": nutrition_summary["serving_basis"],
            "calories": nutrition_summary["calories"],
            "cookbook_id": cookbook_assignment.get("cookbook_id", ""),
            "cookbook_name": cookbook_assignment.get("cookbook_name", ""),
            "cookbook_is_unclassified": cookbook_assignment.get("cookbook_is_unclassified", False),
        })

        if library:
            rows[-1]["library_card"] = recipe_library_card(rows[-1], recipe_data, recipe_meta)
            if projection is not None:
                projection.store(recipe["url"], rows[-1])

    if library and rows:
        # Editor category changes live in the cookbook, outside the per-recipe cache.
        # Resolve badges for both freshly built and reused cards from one workspace index.
        records = cookbook_recipe_index()["records_by_key"]
        for row in rows:
            record = records.get(normalize_recipe_url_key(row["url"]))
            row["library_card"]["category"] = recipe_home_badge_label(row, record)

    return rows


def recipe_library_card(row, saved, meta):
    """Send the display/search index only. Full records stay in the recipe editor."""
    url = row["url"]
    cover = row.get("cover_image") or {}
    thumbnail = cover.get("card_url") or cover.get("thumb_url")
    source = cover.get("src") or ""
    # Match the preview's private offline card when a recipe only has a remote
    # cover. Never fetch or resize an external original to build the library.
    if not thumbnail and source.startswith("https://") and not cover.get("path"):
        cached = remote_cover_card_path(source)
        if cached.is_file():
            thumbnail = recipe_cover_image_url(url, variant="card", version=image_cache_version(cached))
    duration = row["cook_time"] or row["total_time"] or row["prep_time"]
    profiles = saved.get("dietary_profiles") or []
    if isinstance(profiles, str):
        profiles = [profiles]
    ingredients = {}
    for item in meta.get("ingredients") or saved.get("ingredients") or []:
        if isinstance(item, dict):
            item = item.get("ingredient") or item.get("name") or item.get("original_text")
        if isinstance(item, str) and item.strip():
            ingredients.setdefault(ingredient_key(item), item.strip())
    inferred = row["ai_inferred"] or row["source_type"] == "menu_item_inferred"

    def document_url(slot, kind):
        if saved.get(f"{slot}_pdf_detached"):
            return ""
        public = row["pdf_public_url" if slot == "generated" else "source_pdf_public_url"]
        if public:
            return public
        path = recipe_pdf_path(url, kind)
        if slot == "source":
            path = recipe_source_edits.uploaded_path(saved, path) or path
        if path.is_file():
            return recipe_archive_pdf_url(url, kind=kind)
        return ""

    return {
        **{key: row.get(key) for key in (
            "url", "name", "quantity", "scaling_options", "rating", "favorite", "source_type",
            "needs_ai_recipe", "menu_section", "parent_menu_snapshot_id", "menu_order_url",
            "source_href", "base_servings", "scaled_servings", "serving_basis", "description",
            "import_failure_status",
        )},
        "origin": "manual" if recipe_url_type(url) == "Manual" else "ai" if inferred else "imported",
        "ai_inferred": inferred,
        "conflicts": row["food_rule_status"].get("conflicts", 0),
        "alternative_conflicts": row["food_rule_status"].get("alternative_conflicts", 0),
        "review": row["food_rule_status"].get("count") if row["food_rule_status"].get("needs_review") else 0,
        "cuisine": home_label_text(saved.get("cuisine")),
        "profiles": [v.strip() for v in profiles if isinstance(v, str) and v.strip()] if isinstance(profiles, list) else [],
        "search_terms": recipe_search_terms(saved, {}, meta, {}),
        "ingredients": ingredients,
        "time": recipe_card_cook_time_label({"cook_time": duration}),
        "minutes": duration_minutes(duration),
        **library_energy(saved),
        "imported": meta.get("library_imported_at") or saved.get("imported_at") or (
            saved.get("created_at") if recipe_url_type(url) != "Manual" else None),
        "added": saved.get("created_at") or saved.get("imported_at") or meta.get("library_imported_at") or row.get("added_at"),
        "updated": saved.get("updated_at") or saved.get("last_modified"),
        "full_image": cover.get("src"),
        "image": thumbnail or cover.get("src"),
        "srcset": cover.get("srcset"),
        "edit": recipe_edit_page_url(url),
        "pdf": document_url("generated", PDF_KIND_GENERATED_RECIPE),
        "source_pdf": document_url("source", PDF_KIND_WEBPAGE_BACKUP),
    }


def recipe_collection_breakdown(recipe_urls, records_by_key=None):
    records_by_key = records_by_key if isinstance(records_by_key, dict) else {}
    counts = {
        "created_by_you": 0,
        "ai_inferred": 0,
        "imported": 0,
    }

    for recipe in recipe_urls or []:
        if not isinstance(recipe, dict):
            continue

        recipe_url = str(recipe.get("url") or "").strip()
        recipe_key = normalize_recipe_url_key(recipe_url)
        recipe_record = records_by_key.get(recipe_key, {})
        recipe_record = recipe_record if isinstance(recipe_record, dict) else {}

        if recipe_url_type(recipe_url) == "Manual":
            counts["created_by_you"] += 1
        elif (
            recipe_record.get("ai_inferred")
            or str(recipe_record.get("source_type") or "").strip().lower() == "menu_item_inferred"
        ):
            counts["ai_inferred"] += 1
        else:
            counts["imported"] += 1

    return counts


def recipe_preview_time_label(recipe_data):
    recipe_data = recipe_data if isinstance(recipe_data, dict) else {}

    for key in ("total_time", "cook_time", "prep_time"):
        value = str(recipe_data.get(key) or "").strip()
        if not value:
            continue
        if re.fullmatch(r"\d+(?:\.\d+)?", value):
            return f"{value} min"
        return value

    return "Time TBD"


def home_label_text(value):
    if isinstance(value, (list, tuple)):
        value = next((item for item in value if str(item or "").strip()), "")
    text = clean_display_text(value)
    text = re.sub(r"^[\W_]+", "", text).strip()
    return text


def recipe_home_badge_label(recipe, cookbook_record=None):
    recipe = recipe if isinstance(recipe, dict) else {}
    cookbook_record = cookbook_record if isinstance(cookbook_record, dict) else {}
    # An explicitly cleared Meal Type must not resurrect an old import value.
    meal_type = cookbook_record.get("meal_type") if cookbook_record else recipe.get("meal_type")
    candidates = (
        category_choice_label("meal_type", meal_type),
        cookbook_record.get("menu_section"),
        recipe.get("menu_section"),
        cookbook_record.get("section_name"),
    )
    for label in map(home_label_text, candidates):
        if label and label.casefold() != "misc":
            return label
    return "MISC"


def recipe_card_cook_time_label(recipe_data):
    recipe_data = recipe_data if isinstance(recipe_data, dict) else {}
    value = clean_display_text(recipe_data.get("cook_time"))
    if not value:
        return ""

    minutes = duration_minutes(value)
    if minutes is not None:
        return format_home_duration(minutes)
    if re.fullmatch(r"\d+(?:\.\d+)?", value):
        return f"{value} min"
    return value


def recipe_card_calories_label(value):
    text = clean_display_text(value)
    if not text:
        return ""

    lowered = text.lower()
    if re.search(r"\b(?:cal|kcal|calorie|calories)\b", lowered):
        return text
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        number = float(text)
        display_number = str(int(number)) if number.is_integer() else text
        return f"{display_number} cal"
    return text


def format_home_duration(minutes):
    if minutes is None:
        return ""
    minutes = max(0, int(minutes))
    hours, remainder = divmod(minutes, 60)
    if hours and remainder:
        return f"{hours} hr {remainder} min"
    if hours:
        return f"{hours} hr"
    return f"{remainder} min"


def recipe_home_preview_time_label(recipe_data):
    recipe_data = recipe_data if isinstance(recipe_data, dict) else {}
    total_time = duration_minutes(recipe_data.get("total_time"))
    if total_time is not None:
        return format_home_duration(total_time)

    prep_time = duration_minutes(recipe_data.get("prep_time"))
    cook_time = duration_minutes(recipe_data.get("cook_time"))
    if prep_time is not None and cook_time is not None:
        return format_home_duration(prep_time + cook_time)
    if cook_time is not None:
        return format_home_duration(cook_time)
    return ""


HOME_IMPORT_JOB_TYPES = {
    "recipe-import": {"fallback_title": "Recipe URL import", "count_noun": "recipes imported", "icon": "link"},
    "doc-photo-import": {"fallback_title": "Recipe document import", "count_noun": "recipes extracted", "icon": "document"},
    "menu-import": {"fallback_title": "Menu import", "count_noun": "menu items extracted", "icon": "menus"},
    "menu-generate-recipes": {"fallback_title": "Menu recipe import", "count_noun": "recipes imported", "icon": "menus"},
}


def relative_time_label(value, reference_time=None):
    try:
        parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return ""
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    reference_time = reference_time or datetime.now(timezone.utc)
    if reference_time.tzinfo is None:
        reference_time = reference_time.replace(tzinfo=timezone.utc)
    seconds = max(0, int((reference_time - parsed.astimezone(timezone.utc)).total_seconds()))
    if seconds < 60:
        return "just now"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes}m ago"
    hours = minutes // 60
    if hours < 24:
        return f"{hours}h ago"
    days = hours // 24
    if days == 1:
        return "yesterday"
    return f"{days}d ago"


def home_import_source_title(job, fallback_title):
    source_items = job.get("source_items") if isinstance(job.get("source_items"), list) else []
    first = source_items[0] if source_items and isinstance(source_items[0], dict) else {}
    label = clean_display_text(first.get("label"))
    if label.lower().startswith(("http://", "https://")):
        parsed = urlparse(label)
        path_name = parsed.path.rstrip("/").split("/")[-1].replace("-", " ").replace("_", " ").strip()
        label = path_name or parsed.netloc
    if not label:
        label = fallback_title
    remaining = max(0, len(source_items) - 1)
    return f"{label} + {remaining} more" if remaining else label


def home_import_success_count(job):
    result = job.get("result_payload") if isinstance(job.get("result_payload"), dict) else {}
    for key in ("created_urls", "successful_urls", "recipes", "extracted_recipes"):
        values = result.get(key)
        if isinstance(values, list):
            return len(values)
    return max(0, int(job.get("completed_items") or 0))


def home_import_deleted_count(job):
    result = job.get("result_payload") if isinstance(job.get("result_payload"), dict) else {}
    deleted_urls = result.get("deleted_recipe_urls")
    if isinstance(deleted_urls, list):
        return len(deleted_urls)
    return max(0, int(result.get("deleted_recipe_count") or 0))


def home_import_count_text(count, count_noun):
    count = max(0, int(count or 0))
    noun = str(count_noun or "").strip()
    if count == 1:
        singular_nouns = {
            "recipes imported": "recipe imported",
            "recipes extracted": "recipe extracted",
            "menu items extracted": "menu item extracted",
        }
        noun = singular_nouns.get(noun, noun)
    return f"{count} {noun}".strip()


def home_recent_import_rows(jobs, limit=3, reference_time=None):
    rows = []
    for job in jobs or []:
        job_type = str((job or {}).get("job_type") or "").strip()
        config = HOME_IMPORT_JOB_TYPES.get(job_type)
        if not config:
            continue
        status = str(job.get("status") or "").strip().lower()
        completed_count = home_import_success_count(job)
        deleted_count = home_import_deleted_count(job)
        failed_count = max(0, int(job.get("failed_items") or 0))
        if status == "completed" and failed_count:
            status = "failed" if not completed_count else "completed_with_warnings"
        if status in {"completed", "completed_with_warnings"} and deleted_count:
            status = "completed_recipe_deleted"
        timestamp = (
            job.get("completed_at")
            or job.get("finished_at")
            or job.get("updated_at")
            or job.get("created_at")
        )
        count_text = ""
        if completed_count:
            count_text = home_import_count_text(completed_count, config["count_noun"])
        elif status in {"queued", "running", "cancel_requested"}:
            total_items = max(0, int(job.get("total_items") or 0))
            count_text = (
                f"{int(job.get('progress_percent') or 0)}% complete"
                if int(job.get("progress_percent") or 0)
                else (f"0 of {total_items} processed" if total_items else "Processing")
            )
        elif status in {"failed", "cancelled"}:
            count_text = "Import failed" if status == "failed" else "Import cancelled"
        result_note = ""
        if deleted_count == 1:
            result_note = "Recipe deleted"
        elif deleted_count > 1:
            result_note = f"{deleted_count} imported recipes deleted"
        rows.append({
            "job_id": str(job.get("id") or job.get("job_id") or ""),
            "title": home_import_source_title(job, config["fallback_title"]),
            "count_text": count_text,
            "time_label": relative_time_label(timestamp, reference_time=reference_time),
            "status": status or "queued",
            "source_icon": config["icon"],
            "error_message": clean_display_text(job.get("error_message")),
            "result_note": result_note,
        })
        if len(rows) >= max(1, int(limit or 3)):
            break
    return rows


@main_bp.get("/api/imports/recent")
def recent_imports_route():
    user = current_public_user() or {}
    user_id = str(user.get("user_id") or "").strip()
    guest_id = str(active_guest_session_id() or "").strip()
    if not user_id and not guest_id:
        return jsonify({"ok": False, "error": "Sign in to view imports."}), 403

    jobs = recent_jobs(user_id=user_id, guest_session_id=guest_id, limit=5, job_types=HOME_IMPORT_JOB_TYPES)
    existing = load_recipe_urls_for_owner(user_id=user_id, guest_session_id=guest_id) if jobs else []
    owned = {normalize_recipe_url_key(url): url for url in existing}
    summaries = home_recent_import_rows(
        [job_for_client(job, existing_recipe_urls=existing) for job in jobs], limit=5,
    )
    for row, job in zip(summaries, jobs):
        payload = job.get("input_payload") or {}
        result = job.get("result_payload") or {}
        menu_file = job["job_type"] == "doc-photo-import" and (
            payload.get("import_mode") in {"menu_extract", "menu", "menu-extract"} or result.get("menu_extract")
        )
        if result.get("read_text_only"):
            row.update(status="needs_review", count_text="No written recipe found")
        elif menu_file:
            row["source_icon"] = "menus"
            if row["status"] == "completed":
                count = result.get("created_count", home_import_success_count(job))
                row["count_text"] = home_import_count_text(count, "menu items extracted")
        elif row["status"] == "completed" and job["job_type"] in {"recipe-import", "doc-photo-import"}:
            urls = job_recipe_result_urls(job) or [result.get("source_url")]
            if len(urls) == 1:
                row["recipe_url"] = owned.get(normalize_recipe_url_key(urls[0] or ""), "")
                if row["recipe_url"]:
                    row["ai_inferred"] = recipe_is_ai_inferred(load_recipe_output_metadata(row["recipe_url"]) or {})
        row["can_retry"] = row["status"] == "failed" and retryable_job_type(job["job_type"])
        row["updated_at"] = job.get("updated_at")
    response = jsonify(ok=True, imports=summaries)
    response.headers["Cache-Control"] = "private, no-store"
    return response


def recipe_top_ingredient_rows(recipe_urls, recipe_ingredient_data=None, limit=5):
    recipe_ingredient_data = (
        recipe_ingredient_data
        if isinstance(recipe_ingredient_data, dict)
        else load_recipe_ingredients()
    )
    ingredient_counts = {}
    ingredient_labels = {}

    for recipe in recipe_urls or []:
        if not isinstance(recipe, dict):
            continue

        recipe_url = str(recipe.get("url") or "").strip()
        recipe_key = normalize_recipe_url_key(recipe_url)
        recipe_data = (
            recipe_ingredient_data.get(recipe_key)
            or recipe_ingredient_data.get(recipe_url)
            or {}
        )
        if not isinstance(recipe_data, dict):
            continue

        seen_ingredients = set()
        for ingredient in recipe_data.get("ingredients", []) or []:
            if isinstance(ingredient, dict):
                display_name = str(
                    ingredient.get("ingredient")
                    or ingredient.get("name")
                    or ingredient.get("original_text")
                    or ""
                ).strip()
            else:
                display_name = str(ingredient or "").strip()

            normalized_name = ingredient_key(display_name)
            if not normalized_name or normalized_name in seen_ingredients:
                continue

            seen_ingredients.add(normalized_name)
            ingredient_counts[normalized_name] = ingredient_counts.get(normalized_name, 0) + 1
            if normalized_name not in ingredient_labels:
                ingredient_labels[normalized_name] = (
                    display_name.title()
                    if display_name == display_name.lower()
                    else display_name
                )

    ranked_ingredients = sorted(
        ingredient_counts,
        key=lambda name: (-ingredient_counts[name], ingredient_labels.get(name, name).lower()),
    )
    return [
        {
            "name": ingredient_labels.get(name, name),
            "recipe_count": ingredient_counts[name],
        }
        for name in ranked_ingredients[:max(0, int(limit or 0))]
    ]


def recipe_cover_image_for_view(recipe_url, recipe_data, recipe_meta=None, variants=None):
    recipe_meta = recipe_meta if isinstance(recipe_meta, dict) else {}
    candidates = []

    if isinstance(recipe_data, dict):
        candidates.append(recipe_data.get("cover_image"))

    candidates.append(recipe_meta.get("cover_image"))

    for cover_image in candidates:
        if not isinstance(cover_image, dict):
            continue

        src = recipe_cover_image_src(recipe_url, cover_image)

        if not src:
            continue

        variant_payload = recipe_cover_image_variant_payload(recipe_url, cover_image, src, variants=variants)
        alt = (
            str(cover_image.get("alt") or "").strip()
            or str((recipe_data or {}).get("recipe_title") or "").strip()
            or "Recipe cover image"
        )
        return {
            **cover_image,
            "src": src,
            "alt": alt,
            **variant_payload,
        }

    return {}


def recipe_cover_image_variant_payload(recipe_url, cover_image, original_src, variants=None):
    image_path = recipe_cover_image_file_path(cover_image)

    if not image_path:
        return local_static_image_variants(original_src, variants=variants)

    def build_url(variant, version):
        return recipe_cover_image_url(
            recipe_url,
            variant=variant,
            version=version,
        )

    return build_cover_image_variant_payload(original_src, image_path, build_url, variants=variants)


def recipe_cover_image_src(recipe_url, cover_image):
    if cover_image.get("path"):
        try:
            return recipe_cover_image_url(recipe_url)
        except RuntimeError:
            return ""

    return canonicalize_private_recipe_url(cover_image.get("url"))


def canonicalize_recipe_cover_image_payload(cover_image):
    """Refresh legacy rendered image links before returning them to a viewer."""

    result = dict(cover_image) if isinstance(cover_image, dict) else {}
    for field in (
        "url",
        "src",
        "thumb_url",
        "card_url",
        "detail_url",
        "display_url",
        "full_url",
    ):
        if result.get(field):
            result[field] = canonicalize_private_recipe_url(result[field])

    srcset = str(result.get("srcset") or "").strip()
    if "/recipe_cover_image" in srcset:
        entries = []
        for entry in srcset.split(","):
            parts = entry.strip().split()
            if parts:
                parts[0] = canonicalize_private_recipe_url(parts[0])
                entries.append(" ".join(parts))
        result["srcset"] = ", ".join(entries)

    return result


def cookbook_cover_image_for_view(recipe, recipe_data=None, recipe_meta=None, variants=None):
    if not isinstance(recipe, dict):
        return {}

    cover_image = recipe.get("cover_image")

    if isinstance(cover_image, dict):
        if cover_image.get("src"):
            alt = str(cover_image.get("alt") or recipe.get("name") or "Recipe cover image").strip()
            return {
                **canonicalize_recipe_cover_image_payload(cover_image),
                "alt": alt,
            }

        rendered_cover_image = recipe_cover_image_for_view(
            recipe.get("url", ""),
            {
                "recipe_title": recipe.get("name"),
                "cover_image": cover_image,
            },
            {"cover_image": cover_image},
            variants=variants,
        )

        if rendered_cover_image:
            return rendered_cover_image

    return recipe_cover_image_for_view(
        recipe.get("url", ""),
        recipe_data if isinstance(recipe_data, dict) else {},
        recipe_meta if isinstance(recipe_meta, dict) else {},
        variants=variants,
    )


def cookbook_view_for_render(recipe_rows, food_rules=None, image_variants=None):
    view = cookbook_view(recipe_rows)
    recipe_ingredient_data = load_recipe_ingredients()

    for cookbook in view.get("cookbooks", []):
        for recipe in cookbook.get("recipes", []):
            recipe_url = recipe.get("url", "")
            recipe_key = normalize_recipe_url_key(recipe_url)
            recipe_data = load_saved_recipe_output(recipe_url)
            recipe_meta = recipe_ingredient_data.get(recipe_key, {})
            recipe_quantity = effective_recipe_quantity(recipe.get("quantity") or 1, recipe_data, recipe_meta)
            nutrition_summary = recipe_view_nutrition_summary(recipe_data.get("nutrition", {}))
            use_scaled_meta = scaled_recipe_metadata_matches(recipe_meta, recipe_quantity)
            scaled_servings = recipe_meta.get("scaled_servings") if use_scaled_meta else None

            recipe["name"] = recipe.get("name") or recipe_data.get("recipe_title") or recipe_url
            recipe_source_link = recipe.get("source_href") or recipe_source_href(recipe_url)
            recipe["source_href"] = (
                recipe_source_link
                if recipe_source_href_is_openable(recipe_source_link)
                else recipe_source_href(recipe_url)
            )
            recipe["source_display_url"] = (
                recipe.get("source_display_url")
                if recipe["source_href"]
                else recipe_source_display_url(recipe_url)
            ) or recipe_source_display_url(recipe_url)
            recipe["source_type"] = recipe_data.get("source_type") or recipe.get("source_type") or ""
            recipe["ai_inferred"] = bool(recipe_data.get("ai_inferred") or recipe.get("ai_inferred"))
            if recipe_data:
                recipe["needs_ai_recipe"] = bool(recipe_data.get("needs_ai_recipe"))
            else:
                recipe["needs_ai_recipe"] = bool(recipe.get("needs_ai_recipe"))
            recipe["recipe_status"] = recipe_data.get("recipe_status") or recipe.get("recipe_status") or ""
            if str(recipe["recipe_status"] or "").strip().lower() == "generated":
                recipe["needs_ai_recipe"] = False
            recipe["menu_section"] = recipe.get("menu_section") or recipe_data.get("menu_section", "")
            recipe["restaurant_id"] = recipe.get("restaurant_id") or recipe_data.get("restaurant_id", "")
            recipe["menu_id"] = recipe.get("menu_id") or recipe_data.get("menu_id", "")
            recipe["menu_section_id"] = recipe.get("menu_section_id") or recipe_data.get("menu_section_id", "")
            recipe["menu_item_id"] = recipe.get("menu_item_id") or recipe_data.get("menu_item_id", "")
            recipe["menu_item_name"] = recipe.get("menu_item_name") or recipe_data.get("menu_item_name", "")
            recipe["menu_description"] = recipe.get("menu_description") or recipe_data.get("menu_description", "")
            recipe["menu_price"] = recipe.get("menu_price") or recipe_data.get("menu_price", "")
            recipe["menu_order_url"] = clean_display_text(
                recipe.get("menu_order_url")
                or recipe_data.get("menu_order_url")
                or recipe.get("deep_link_url")
                or recipe_data.get("deep_link_url")
            )
            recipe["deep_link_url"] = clean_display_text(
                recipe.get("deep_link_url")
                or recipe_data.get("deep_link_url")
                or recipe.get("menu_order_url")
                or recipe_data.get("menu_order_url")
            )
            recipe["parent_menu_snapshot_id"] = recipe.get("parent_menu_snapshot_id") or recipe_menu_snapshot_id(recipe_data)
            recipe["menu_mega_snapshot_id"] = recipe.get("menu_mega_snapshot_id") or recipe_menu_snapshot_id(recipe_data)
            recipe["quantity"] = recipe_quantity
            recipe["description"] = recipe.get("description") or recipe_description_for_view(recipe_data)
            recipe["servings"] = recipe_base_servings(recipe_data) or recipe.get("servings") or ""
            recipe["level"] = recipe.get("level") or recipe_data.get("level", "")
            recipe["prep_time"] = recipe.get("prep_time") or recipe_data.get("prep_time", "")
            recipe["inactive_time"] = recipe.get("inactive_time") or recipe_data.get("inactive_time", "")
            recipe["cook_time"] = recipe.get("cook_time") or recipe_data.get("cook_time", "")
            recipe["total_time"] = recipe.get("total_time") or recipe_data.get("total_time", "")
            recipe["scaling_options"] = recipe_log_scaling_options(recipe_data, recipe_quantity)
            recipe["food_rule_status"] = recipe_food_rule_status(recipe_data, food_rules=food_rules)
            recipe["import_failure_status"] = recipe_import_failure_status(recipe_data)
            recipe["rating"] = recipe_rating_for_view(recipe_data)
            recipe["rating_stars"] = recipe_rating_stars_for_view(recipe_data)
            recipe["favorite"] = bool(recipe_data.get("favorite"))
            recipe["pdf_public_url"] = recipe_pdf_public_url(recipe_url)
            recipe["source_pdf_public_url"] = recipe_pdf_public_url(recipe_url, PDF_KIND_WEBPAGE_BACKUP)
            recipe["archive_pdf_available"] = recipe_archive_pdf_exists(recipe_url)
            recipe["base_servings"] = recipe_base_servings(recipe_data) or recipe.get("base_servings")
            recipe["scaled_servings"] = (
                scaled_servings
                or recipe.get("scaled_servings")
                or scale_servings(recipe_base_servings(recipe_data), recipe_quantity)
            )
            recipe["serving_basis"] = recipe.get("serving_basis") or nutrition_summary["serving_basis"]
            recipe["calories"] = recipe.get("calories") or nutrition_summary["calories"]
            recipe["cover_image"] = cookbook_cover_image_for_view(
                recipe,
                recipe_data=recipe_data,
                recipe_meta=recipe_meta,
                variants=image_variants,
            )

    for recipe in view.get("recipes", []):
        recipe["cover_image"] = cookbook_cover_image_for_view(recipe, variants=image_variants)

    return prepare_cookbook_menu_view(view)


def recipe_log_scaling_options(recipe_data, selected_multiplier):
    scaling = recipe_scaling_from_data(recipe_data, default_to_common=True)
    options = scaling.get("available_multipliers", [])
    selected_multiplier = normalize_recipe_quantity(selected_multiplier)
    normalized_options = []
    selected_found = False

    for option in options:
        value = normalize_recipe_quantity(option.get("value") if isinstance(option, dict) else option)
        selected = multipliers_match(value, selected_multiplier)
        selected_found = selected_found or selected
        normalized_options.append({
            "label": option.get("label") if isinstance(option, dict) and option.get("label") else scaling_multiplier_label(value),
            "value": value,
            "selected": selected,
        })

    if not selected_found:
        normalized_options.append({
            "label": scaling_multiplier_label(selected_multiplier),
            "value": selected_multiplier,
            "selected": True,
            "custom": True,
        })

    return sorted(normalized_options, key=lambda option: float(option["value"]))


def multipliers_match(left, right):
    return abs(float(normalize_recipe_quantity(left)) - float(normalize_recipe_quantity(right))) < 0.000001


def recipe_source_href(recipe_url):
    if imported_recipe_uses_pdf_path(recipe_url):
        return recipe_archive_pdf_url(recipe_url)

    return recipe_url if recipe_source_href_is_openable(recipe_url) else ""


def recipe_source_href_is_openable(value):
    value = clean_display_text(value)
    if not value:
        return False

    lower_value = value.lower()
    if lower_value.startswith(("uploaded://", "manual://", "menu-item://")):
        return False

    return lower_value.startswith(("http://", "https://", "/"))


def recipe_source_display_url(recipe_url):
    if recipe_url_type(recipe_url) == "File":
        if not recipe_archive_pdf_exists(recipe_url):
            filename = str(recipe_url or "").replace("uploaded://", "", 1).strip()
            return f"Uploaded file: {filename}" if filename else "Uploaded file"
        return str(recipe_archive_pdf_path(recipe_url))

    return recipe_url


def imported_recipe_uses_pdf_path(recipe_url):
    return recipe_url_type(recipe_url) == "File" and recipe_archive_pdf_exists(recipe_url)


def recipe_food_rule_status(recipe_data, food_rules=None):
    from PushShoppingList.services.recipe_food_review import summary
    return summary(recipe_data, food_rules if food_rules is not None else load_food_rules(),
                   include_alternatives=True)


def recipe_food_rule_ingredient_has_text(ingredient):
    if isinstance(ingredient, dict):
        return bool(" ".join([
            str(ingredient.get("ingredient") or ""),
            str(ingredient.get("original_text") or ""),
            str(ingredient.get("preparation") or ""),
        ]).strip())

    return bool(str(ingredient or "").strip())


def recipe_food_rule_checked_ingredient_count(recipe_data):
    return sum(
        1
        for ingredient in recipe_data.get("ingredients", []) or []
        if recipe_food_rule_ingredient_has_text(ingredient)
    )


def recipe_food_rule_apply_summary(recipe_url, recipe_data, food_rules=None):
    status = recipe_food_rule_status(recipe_data, food_rules=food_rules)
    return {
        "recipe_url": recipe_url,
        "recipe_name": (
            recipe_data.get("display_name")
            or recipe_data.get("recipe_title")
            or recipe_url
        ),
        "checked_ingredients": recipe_food_rule_checked_ingredient_count(recipe_data),
        "flagged_ingredients": status.get("count", 0),
        "needs_review": bool(status.get("needs_review")),
        "marker": status.get("marker", ""),
    }


def apply_food_rules_to_saved_recipe(recipe_url, food_rules=None):
    recipe_url = str(recipe_url or "").strip()

    if not recipe_url:
        return {"ok": False, "error": "Recipe URL is required."}

    recipe_data = load_saved_recipe_output(recipe_url)
    if not recipe_data:
        return {"ok": False, "error": "Recipe was not found."}

    rules = food_rules if food_rules is not None else load_food_rules()
    source_url = str(recipe_data.get("source_url") or recipe_url).strip() or recipe_url
    applied_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    summary = recipe_food_rule_apply_summary(source_url, recipe_data, food_rules=rules)
    recipe_data["food_rules_last_applied_at"] = applied_at
    recipe_data["food_rules_last_applied"] = {
        **summary,
        "applied_at": applied_at,
    }
    # Re-application writes a timestamp. Its bulk AI work is separately confirmed.
    if has_request_context():
        g.reapplying_food_rules = True
    try:
        save_recipe_output(recipe_url, recipe_data)
    finally:
        if has_request_context():
            g.pop("reapplying_food_rules", None)
    if has_request_context():
        g.pop("_saved_recipe_output_cache", None)

    return {
        "ok": True,
        **summary,
        "applied_at": applied_at,
    }


def cookbook_for_food_rule_apply(cookbook_id):
    cookbook_id = str(cookbook_id or "").strip()

    for cookbook in load_cookbooks().get("cookbooks", []):
        if str(cookbook.get("id") or "").strip() == cookbook_id:
            return cookbook

    return {}


def recipe_quantity_lookup(recipe_rows):
    quantities = {}

    for recipe in recipe_rows:
        for section_items in recipe.get("sections", {}).values():
            for item in section_items:
                display_name = item.get("display_name") or item.get("name")
                quantity_display = item.get("quantity_display") or item.get("base_display")

                if not display_name or not quantity_display:
                    continue

                key = normalize(display_name)
                quantities.setdefault(key, []).append(str(quantity_display).strip())

    return {
        key: summarize_quantity_displays(values)
        for key, values in quantities.items()
    }


def recipe_quantity_sources_lookup(recipe_rows):
    sources = {}

    for recipe in recipe_rows:
        recipe_number = recipe.get("number")
        recipe_label = f"Recipe {recipe_number} Qty" if recipe_number else "Recipe Qty"

        for section_items in recipe.get("sections", {}).values():
            for item in section_items:
                display_name = item.get("display_name") or item.get("name")
                quantity_display = item.get("quantity_display") or item.get("base_display")

                if not display_name or not quantity_display:
                    continue

                key = normalize(display_name)
                sources.setdefault(key, []).append({
                    "label": recipe_label,
                    "ingredient": str(item.get("name") or display_name).strip(),
                    "recipe_ingredient": str(item.get("name") or display_name).strip(),
                    "purchasable_item": str(item.get("purchasable_item") or item.get("buy_as") or display_name).strip(),
                    "purchase_group": str(item.get("purchase_group") or item.get("purchasable_item") or item.get("buy_as") or display_name).strip(),
                    "purchase_group_key": str(item.get("purchase_group_key") or key).strip(),
                    "default_quantity": str(item.get("base_display") or "").strip(),
                    "default_quantity_value": str(item.get("base_quantity") or "").strip(),
                    "default_unit": str(item.get("unit") or "").strip(),
                    "recipe_number": recipe_number,
                    "recipe_quantity": recipe.get("quantity") or 1,
                    "url": recipe.get("url") or "",
                    "quantity": str(quantity_display).strip(),
                })

    return sources


def apply_manual_item_quantities(item_quantities, item_state):
    quantities = dict(item_quantities)

    for item_key, state in item_state.items():
        if not isinstance(state, dict):
            continue

        manual_qty = str(state.get("manual_qty") or "").strip()
        if manual_qty:
            quantities[normalize(item_key)] = manual_qty

    return quantities


def summarize_quantity_displays(values):
    cleaned_values = [
        value
        for value in values
        if value
    ]

    if not cleaned_values:
        return ""

    if len(cleaned_values) == 1:
        return cleaned_values[0]

    summed = sum_quantity_displays(cleaned_values)
    if summed:
        return summed

    unique_values = []
    seen = set()

    for value in cleaned_values:
        key = normalize(value)

        if key not in seen:
            unique_values.append(value)
            seen.add(key)

    return " + ".join(unique_values)


def sum_quantity_displays(values):
    parsed_values = [
        parse_quantity_display(value)
        for value in values
    ]

    if not parsed_values or any(value is None for value in parsed_values):
        return ""

    unit_order = []
    grouped_values = {}

    for value in parsed_values:
        unit = value["unit"]

        if unit not in grouped_values:
            unit_order.append(unit)
            grouped_values[unit] = []

        grouped_values[unit].append(value)

    return " + ".join(
        sum_parsed_quantity_group(grouped_values[unit], unit)
        for unit in unit_order
    )


def sum_parsed_quantity_group(values, unit):
    low_total = sum(value["low"] for value in values)
    has_range = any(value["high"] is not None for value in values)
    high_total = (
        sum(value["high"] if value["high"] is not None else value["low"] for value in values)
        if has_range
        else None
    )

    if high_total is not None and high_total != low_total:
        quantity_text = f"{format_fraction(low_total)} to {format_fraction(high_total)}"
    else:
        quantity_text = format_fraction(low_total)

    return format_quantity_unit(quantity_text, unit)


def parse_quantity_display(value):
    text = str(value or "").strip()

    if not text or " OR " in text.upper():
        return None

    match = re.match(
        r"^(?P<low>\d+(?:\s+\d+/\d+|/\d+)?)(?:\s*(?:-|to)\s*(?P<high>\d+(?:\s+\d+/\d+|/\d+)?))?(?:\s+(?P<unit>.+))?$",
        text,
        flags=re.IGNORECASE,
    )

    if not match:
        return None

    low = parse_quantity_fraction(match.group("low"))
    high = parse_quantity_fraction(match.group("high")) if match.group("high") else None

    if low is None or (match.group("high") and high is None):
        return None

    return {
        "low": low,
        "high": high,
        "unit": normalize_quantity_unit(match.group("unit")),
    }


def normalize_quantity_unit(unit):
    unit = str(unit or "").strip()
    registered = canonical_unit(unit)
    if registered:
        return registered["name"]
    unit_key = unit.lower()
    singular_units = {
        "c": "cup",
        "c.": "cup",
        "cups": "cup",
        "tsp": "teaspoon",
        "tsp.": "teaspoon",
        "teaspoons": "teaspoon",
        "tbsp": "tablespoon",
        "tbsp.": "tablespoon",
        "tbs": "tablespoon",
        "tbs.": "tablespoon",
        "tablespoons": "tablespoon",
        "oz": "ounce",
        "oz.": "ounce",
        "ounces": "ounce",
        "lb": "pound",
        "lb.": "pound",
        "lbs": "pound",
        "lbs.": "pound",
        "pounds": "pound",
        "g": "g",
        "grams": "gram",
        "kg": "kilogram",
        "kilograms": "kilogram",
        "ml": "milliliter",
        "milliliters": "milliliter",
        "l": "liter",
        "liters": "liter",
        "pinches": "pinch",
        "dashes": "dash",
        "cloves": "clove",
        "sticks": "stick",
    }

    return singular_units.get(unit_key, unit)


def saved_recipe_output_index():
    if has_request_context():
        cached = getattr(g, "_saved_recipe_output_index", None)
        if cached is not None:
            return cached

    index = {}

    for json_path in OUTPUT_FOLDER.glob("*.json"):
        if json_path.name == "sorted_ingredients.json":
            continue

        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
        except Exception:
            continue

        recipe_key = normalize_recipe_url_key(data.get("source_url", ""))
        if recipe_key:
            index[recipe_key] = data

    if has_request_context():
        g._saved_recipe_output_index = index

    return index


def load_saved_recipe_output(recipe_url):
    # The editor loader overlays the user-scoped normalized SQLite hierarchy
    # when it exists. Keep route-level meal/shopping resolution on that same
    # source of truth instead of consulting the JSON-only index directly.
    if not has_request_context():
        return load_recipe_output(recipe_url, equipment_consumer="recipe_display") or {}

    cache = getattr(g, "_saved_recipe_output_cache", None)
    if cache is None:
        cache = {}
        g._saved_recipe_output_cache = cache
    recipe_key = normalize_recipe_url_key(recipe_url) or str(recipe_url or "").strip()
    if recipe_key not in cache:
        cache[recipe_key] = (
            load_recipe_output(recipe_url, equipment_consumer="recipe_display") or {}
        )
    # Historically every load returned an independent JSON/SQL projection.
    # Keep that mutation isolation while eliminating repeated file/SQL reads.
    return deepcopy(cache[recipe_key])


def build_recipe_sections(
    recipe_data,
    recipe_quantity=1,
    scaled_ingredients=None,
    image_variants=None,
    include_images=True,
):
    sections = {section: [] for section in STORE_SECTION_ORDER.keys()}
    scaled_ingredients = scaled_ingredients or {}

    for ingredient_index, ingredient in enumerate(recipe_data.get("ingredients", []) or [], start=1):
        if not isinstance(ingredient, dict):
            continue

        name = str(ingredient.get("ingredient", "") or "").strip()
        if not name:
            continue

        section = str(ingredient.get("store_section", "") or "MISC").strip().upper()
        if section not in sections:
            section = "MISC"

        base_quantity = recipe_base_ingredient_quantity(ingredient, recipe_data)
        base_unit = recipe_base_ingredient_unit(ingredient, recipe_data)
        scaled_value = scaled_ingredients.get(name) or scaled_ingredients.get(ingredient_key(name)) or {}
        scaled_quantity = scaled_value.get("quantity") if isinstance(scaled_value, dict) else None
        scaled_unit = scaled_value.get("unit") if isinstance(scaled_value, dict) else None
        scaled_display = scaled_value.get("display") if isinstance(scaled_value, dict) else None
        fallback_quantity = scale_quantity(base_quantity, recipe_quantity)
        display_name = name
        base_display = format_quantity_unit(base_quantity, base_unit)
        quantity_display = scaled_display or format_quantity_unit(fallback_quantity, base_unit)
        alternative = parse_quantity_alternative(
            name,
            base_quantity,
            base_unit,
            recipe_quantity,
            scaled_quantity or fallback_quantity,
        )

        if alternative:
            display_name = alternative["name"]
            base_display = alternative["base_display"]
            quantity_display = alternative["scaled_display"] if not multipliers_match(recipe_quantity, 1) else alternative["base_display"]

        purchase_mapping = purchase_mapping_for_recipe_ingredient(ingredient)
        food_review = recipe_view_ingredient_food_review(ingredient)
        ingredient_image_url = clean_display_text(
            ingredient.get("ingredient_image_url") or ingredient.get("image_url") or ""
        )
        ingredient_image_generated_at = clean_display_text(
            ingredient.get("ingredient_image_generated_at") or ingredient.get("image_generated_at") or ""
        )
        image_variant_payload = (
            local_static_image_variants(
                ingredient_image_url,
                variants=image_variants,
            )
            if include_images
            else {}
        )

        sections[section].append({
            "ingredient_index": ingredient_index,
            "name": name,
            "display_name": display_name,
            "purchasable_item": purchase_mapping["purchasable_item"],
            "buy_as": purchase_mapping["buy_as"],
            "purchase_group": purchase_mapping["purchase_group"],
            "purchase_group_key": purchase_mapping["purchase_group_key"],
            "purchase_is_mapped": purchase_mapping["is_mapped"],
            "quantity": base_quantity,
            "base_quantity": base_quantity,
            "scaled_quantity": scaled_quantity or fallback_quantity,
            "unit": scaled_unit if scaled_unit is not None else base_unit,
            "base_display": base_display,
            "quantity_display": quantity_display,
            "url": recipe_data.get("source_url"),
            "food_review": food_review,
            "ingredient_image_url": ingredient_image_url,
            "ingredient_image_display_url": image_variant_payload.get("display_url") or ingredient_image_url,
            "ingredient_image_srcset": image_variant_payload.get("srcset", ""),
            "ingredient_image_full_url": image_variant_payload.get("full_url") or ingredient_image_url,
            "ingredient_image_generated_at": ingredient_image_generated_at,
        })

    return {
        section: sorted(items, key=lambda item: normalize(item["name"]))
        for section, items in sections.items()
        if items
    }


def recipe_view_ingredient_food_review(ingredient):
    if not isinstance(ingredient, dict):
        return {}

    review = ingredient.get("food_review")
    if not review:
        review = fallback_ingredient_text_review(ingredient)

    normalized = normalize_ingredient_text_review(review, ingredient)
    if isinstance(normalized, dict):
        return normalized

    return recipe_ingredient_choice_review(ingredient)


def scale_servings(servings, multiplier):
    servings_text = str(servings or "").strip()

    if not servings_text or multiplier == 1:
        return servings

    match = re.search(r"\d+(?:\.\d+)?", servings_text)
    if not match:
        return servings

    scaled = format_number(float(match.group(0)) * multiplier)
    return servings_text[:match.start()] + scaled + servings_text[match.end():]


def scale_quantity(quantity, multiplier):
    quantity_text = str(quantity or "").strip()

    if not quantity_text or multiplier == 1:
        return quantity

    range_match = re.match(r"^(.+?)\s*(?:-|to)\s*(.+)$", quantity_text)
    if range_match:
        left = scale_quantity_part(range_match.group(1), multiplier)
        right = scale_quantity_part(range_match.group(2), multiplier)
        separator = " to " if " to " in quantity_text else "-"
        return f"{left}{separator}{right}"

    return scale_quantity_part(quantity_text, multiplier)


def parse_quantity_alternative(name, quantity, unit, recipe_quantity, scaled_quantity):
    match = re.match(
        r"^(?P<first>.+?)\s+or\s+(?P<quantity>\d+(?:\s+\d+/\d+|/\d+)?|\d+/\d+)\s+(?P<unit>[A-Za-z]+)\s+(?P<second>.+)$",
        str(name or "").strip(),
        flags=re.IGNORECASE,
    )

    if not match:
        return None

    first_name = match.group("first").strip()
    second_quantity = match.group("quantity").strip()
    second_unit = match.group("unit").strip()
    second_name = match.group("second").strip()
    first_base = format_quantity_unit(quantity, unit)
    second_base = format_quantity_unit(second_quantity, second_unit)
    first_scaled = format_quantity_unit(scaled_quantity, unit)
    second_scaled = format_quantity_unit(scale_quantity(second_quantity, recipe_quantity), second_unit)

    return {
        "name": f"{first_name} OR {second_name}",
        "base_display": f"{first_base} OR {second_base}",
        "scaled_display": f"{first_scaled} OR {second_scaled}",
    }


def format_quantity_unit(quantity, unit):
    quantity = str(quantity or "").strip()
    unit = display_unit(unit, quantity)

    if not quantity:
        return ""

    return f"{quantity} {unit}".strip()


def scale_quantity_part(value, multiplier):
    parsed = parse_quantity_fraction(value)

    if parsed is None:
        return value

    return format_fraction(parsed * multiplier)


def parse_quantity_fraction(value):
    text = str(value or "").strip()

    mixed_match = re.match(r"^(\d+)\s+(\d+)/(\d+)$", text)
    if mixed_match:
        whole, numerator, denominator = mixed_match.groups()
        return Fraction(int(whole), 1) + Fraction(int(numerator), int(denominator))

    fraction_match = re.match(r"^(\d+)/(\d+)$", text)
    if fraction_match:
        numerator, denominator = fraction_match.groups()
        return Fraction(int(numerator), int(denominator))

    decimal_match = re.match(r"^\d+(?:\.\d+)?$", text)
    if decimal_match:
        return Fraction(text)

    return None


def format_fraction(value):
    value = Fraction(value)

    if value.denominator == 1:
        return str(value.numerator)

    whole = value.numerator // value.denominator
    remainder = value - whole

    if whole:
        return f"{whole} {remainder.numerator}/{remainder.denominator}"

    return f"{remainder.numerator}/{remainder.denominator}"


def format_number(value):
    if float(value).is_integer():
        return str(int(value))

    return f"{value:g}"


def normalize_text_list(value):
    if not value:
        return []

    if isinstance(value, str):
        return [value]

    if not isinstance(value, list):
        return []

    items = []
    for item in value:
        if isinstance(item, str):
            text = item.strip()
        elif isinstance(item, dict):
            text = str(item.get("name") or item.get("text") or item.get("equipment") or "").strip()
        else:
            text = str(item or "").strip()

        if text:
            items.append(text)

    return items


def normalize_equipment_items(value, image_variants=None):
    if isinstance(value, str):
        value = value.splitlines()

    if not isinstance(value, list):
        value = normalize_text_list(value)

    items = []
    for index, item in enumerate(value, start=1):
        if isinstance(item, dict):
            text = clean_display_text(item.get("equipment") or item.get("text") or item.get("name") or "")
            equipment_image_url = clean_display_text(item.get("equipment_image_url") or item.get("image_url") or "")
            equipment_image_generated_at = clean_display_text(
                item.get("equipment_image_generated_at") or item.get("image_generated_at") or ""
            )
        else:
            text = clean_display_text(item)
            equipment_image_url = ""
            equipment_image_generated_at = ""

        if text:
            image_variant_payload = local_static_image_variants(
                equipment_image_url,
                variants=image_variants,
            )
            items.append({
                "number": index,
                "text": text,
                "equipment": text,
                "equipment_image_url": equipment_image_url,
                "equipment_image_display_url": image_variant_payload.get("display_url") or equipment_image_url,
                "equipment_image_srcset": image_variant_payload.get("srcset", ""),
                "equipment_image_full_url": image_variant_payload.get("full_url") or equipment_image_url,
                "equipment_image_generated_at": equipment_image_generated_at,
            })

    return items


def normalize_instruction_items(value, image_variants=None):
    if isinstance(value, str):
        value = value.splitlines()

    if not isinstance(value, list):
        value = normalize_text_list(value)

    items = []
    for index, item in enumerate(value, start=1):
        if isinstance(item, dict):
            text = clean_display_text(item.get("instruction") or item.get("text") or "")
            step_number = item.get("step_number") or index
            step_image_url = clean_display_text(item.get("step_image_url") or item.get("image_url") or "")
            step_image_generated_at = clean_display_text(
                item.get("step_image_generated_at") or item.get("image_generated_at") or ""
            )
        else:
            text = clean_display_text(item)
            step_number = index
            step_image_url = ""
            step_image_generated_at = ""

        if text:
            image_variant_payload = local_static_image_variants(
                step_image_url,
                variants=image_variants,
            )
            items.append({
                "step_number": step_number,
                "text": text,
                "instruction": text,
                "step_image_url": step_image_url,
                "step_image_display_url": image_variant_payload.get("display_url") or step_image_url,
                "step_image_srcset": image_variant_payload.get("srcset", ""),
                "step_image_full_url": image_variant_payload.get("full_url") or step_image_url,
                "step_image_generated_at": step_image_generated_at,
            })

    return items


def clean_display_text(value):
    return " ".join(html.unescape(str(value or "")).split())


def normalize_nutrition_items(nutrition):
    if not isinstance(nutrition, dict):
        return []

    labels = {
        "serving_basis": "Serving basis",
        "calories": "Calories",
        "carbohydrates": "Carbohydrates",
        "protein": "Protein",
        "fat": "Fat",
        "saturated_fat": "Saturated fat",
        "polyunsaturated_fat": "Polyunsaturated fat",
        "monounsaturated_fat": "Monounsaturated fat",
        "trans_fat": "Trans fat",
        "cholesterol": "Cholesterol",
        "sodium": "Sodium",
        "potassium": "Potassium",
        "fiber": "Fiber",
        "sugar": "Sugar",
        "vitamin_a": "Vitamin A",
        "vitamin_c": "Vitamin C",
        "calcium": "Calcium",
        "iron": "Iron",
    }

    items = [
        {"label": label, "value": value}
        for key, label in labels.items()
        for value in [nutrition.get(key)]
        if value
    ]

    other = nutrition.get("other", [])
    if isinstance(other, list):
        for item in other:
            if isinstance(item, dict):
                label = item.get("label") or item.get("name") or "Other"
                value = item.get("value") or item.get("amount")
                if value:
                    items.append({"label": label, "value": value})

    return items


def build_store_view(items, item_state, available_stores, enabled_stores):
    section_order = []
    item_sections = {}
    current_section = "MISC"

    for item in items:
        if is_section_header(item):
            current_section = item.replace("===", "").strip()
            if current_section not in section_order:
                section_order.append(current_section)
            continue

        item_sections[item] = current_section

    if "MISC" not in section_order:
        section_order.append("MISC")

    store_keys = [
        store_key
        for store_key in enabled_stores
        if store_key in available_stores
    ]
    buckets = {store_key: {} for store_key in store_keys}
    buckets["unselected"] = {}

    for item, section in item_sections.items():
        purchase_mapping = purchase_mapping_for_item(item, item_state=item_state)
        purchase_state = item_state.get(purchase_mapping["purchase_group_key"], {})
        item_specific_state = item_state.get(normalize(item), {})
        selected_store = purchase_state.get("store") or item_specific_state.get("store")
        bucket_key = selected_store if selected_store in store_keys else "unselected"
        buckets[bucket_key].setdefault(section, []).append(item)

    display_rows = []

    for store_key in store_keys + ["unselected"]:
        sections = buckets.get(store_key, {})
        cleaned_sections = []

        for section in section_order:
            section_items = sections.get(section, [])
            if section_items:
                cleaned_sections.append({
                    "name": section,
                    "items": sorted(section_items, key=normalize),
                })

        if not cleaned_sections:
            continue

        store = available_stores.get(store_key, {})
        display_rows.append({
            "key": store_key,
            "label": store.get("label", "Unselected" if store_key == "unselected" else store_key.title()),
            "sections": cleaned_sections,
        })

    return display_rows


@main_bp.route("/")
def index():
    active_public_user = current_public_user()

    if not active_public_user and not is_guest_session():
        context = public_auth_page_context()
        template = "public_auth.html"
        if session.get("verification_user_id") and not any(
            context.get(key) for key in ("password_reset_token", "two_factor_recovery_token", "account_delete_token")
        ):
            from PushShoppingList.services import email_verification_service as verification
            from PushShoppingList.services import user_account_service as accounts

            user = accounts.pending_verification_user()
            if user and accounts.account_status(user) in (accounts.PENDING_EMAIL, "active"):
                template = "verify_email.html"
                context.update(
                    address=user.get("verification_change_email") or user["email"],
                    correcting=bool(user.get("verification_change_email")),
                    requested=bool(user.get("verification_requested_at")),
                    firebase=user.get("auth_provider") == "firebase",
                    retry_after=verification.retry_after(user),
                    notice=session.pop("verification_notice", ""),
                    csrf=session.get("verification_csrf"),
                )
            else:
                session.clear()
        response = make_response(render_template(template, **context))
    else:
        response = make_response(render_template("index.html", **shell_context(active_public_user)))

    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
    response.headers["Pragma"] = "no-cache"
    return response


@main_bp.route("/terms")
def terms_route():
    return render_template("legal_page.html", **legal_page_context("terms"))


@main_bp.route("/privacy")
def privacy_route():
    return render_template("legal_page.html", **legal_page_context("privacy"))


def clean_global_search_query(value):
    """Normalize decoded search text before the canonical encoding pass."""

    return " ".join(str(value or "").strip().split())[:160]


def clean_global_search_group(value):
    group = str(value or "").strip().lower()
    return group if group in GROUP_LABELS else ""


def clean_global_search_limit(value, *, query, favorites=False):
    """Return the effective compact-search limit and its canonical value."""

    default = DEFAULT_RESULT_LIMIT if query or favorites else 4
    maximum = MAX_RESULT_LIMIT if query or favorites else 4
    try:
        limit = int(str(value).strip())
    except (TypeError, ValueError):
        limit = default
    return max(1, min(maximum, limit)), default


def canonical_global_search_request(*, api):
    """Validate viewer identity and normalize one global-search GET URL."""

    viewer = validate_authenticated_viewer(request.args)
    query = clean_global_search_query(request.args.get("q"))
    group_filter = clean_global_search_group(request.args.get("type"))
    favorite_values = request.args.getlist("favorites")
    if len(favorite_values) > 1:
        abort(400)
    favorite_value = str(favorite_values[0] if favorite_values else "").strip().lower()
    favorites = favorite_value in {"1", "true", "on", "yes"}
    if favorites:
        # Favorites are a recipe-only scope, not an additional entity type.
        group_filter = ""
    if api and not query:
        # An empty API query returns recent records, so a record type is not a
        # meaningful filter and must not survive in a canonical URL.
        group_filter = ""

    overrides = [
        ("viewer_user_id", viewer.viewer_user_id),
        ("q", query),
        ("type", group_filter),
        ("favorites", "1" if favorites else ""),
    ]
    allowed_keys = {"viewer_user_id", "q", "type", "favorites"}
    limit = DEFAULT_RESULT_LIMIT
    if api:
        limit, default_limit = clean_global_search_limit(
            request.args.get("limit"),
            query=query,
            favorites=favorites,
        )
        overrides.append(("limit", "" if limit == default_limit else str(limit)))
        allowed_keys.add("limit")

    canonical_url = build_canonical_url(
        request.path,
        parameters=request.args,
        overrides=overrides,
        allowed_keys=allowed_keys,
    )
    requested_url = request.full_path[:-1] if request.full_path.endswith("?") else request.full_path
    return {
        "viewer_user_id": viewer.viewer_user_id,
        "query": query,
        "group_filter": group_filter,
        "favorites": favorites,
        "limit": limit,
        "redirect": redirect(canonical_url) if requested_url != canonical_url else None,
    }


@main_bp.route("/api/global-search", methods=["GET"])
def global_search_route():
    """Return a compact, active-workspace-only result set for AppHeader."""
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in to search AI Pantry."}), 401

    canonical_request = canonical_global_search_request(api=True)
    if canonical_request["redirect"] is not None:
        return canonical_request["redirect"]

    query = canonical_request["query"]
    group_filter = canonical_request["group_filter"]
    limit = canonical_request["limit"]
    favorites = canonical_request["favorites"]
    try:
        if not query.strip() and not favorites:
            return jsonify(recent_global_search(limit=limit))
        # Header page shortcuts are sourced from the rendered shared Sidebar so
        # their SPA handlers remain intact. The API supplies record results only.
        return jsonify(global_search(
            query,
            limit=limit,
            group_filter=[group_filter] if group_filter else None,
            include_pages=False,
            favorites=favorites,
        ))
    except Exception:
        current_app.logger.exception("Global application search failed")
        return jsonify({
            "ok": False,
            "query": query,
            "favorites": favorites,
            "error": "AI Pantry search is temporarily unavailable.",
        }), 500


@main_bp.route("/api/global-search/recent", methods=["POST"])
def record_global_search_recent_route():
    """Record a clicked, server-resolved result in the active workspace."""
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in to update recent search records."}), 401
    # POST requests are not redirected for a missing assertion, but any
    # producer-supplied assertion must still match the resolved session.
    validate_authenticated_viewer(request.args)

    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        payload = {}
    group = str(payload.get("group") or "").strip().lower()
    stable_id = str(payload.get("id") or "").strip()
    if group not in ACTUAL_RECORD_GROUPS or not valid_recent_id(group, stable_id):
        return jsonify({"ok": False, "error": "A record group and id are required."}), 400

    try:
        result = record_recent_global_search_result(group, stable_id)
    except Exception:
        current_app.logger.exception("Recording recent global search result failed")
        return jsonify({"ok": False, "error": "The recent item could not be recorded."}), 500
    if not result:
        return jsonify({"ok": False, "error": "That search record was not found."}), 404
    return jsonify({"ok": True, "result": result})


def search_selection_session(*, create=False):
    """Opaque boundary for a tab's search state, independent of the search query."""
    viewer = (current_public_user() or {}).get("user_id")
    guest = active_guest_session_id() if not viewer else None
    if not viewer and not guest:
        abort(403)
    owner = f"user:{viewer}" if viewer else f"guest:{guest}"
    current = session.get("search_selection", {})
    if current.get("owner") != owner:
        if not create:
            abort(403)
        current = session["search_selection"] = {"owner": owner, "id": uuid.uuid4().hex}
    return current["id"]


def validate_collection_selection(body, field, key):
    """Recheck actual operation rows, even if a recipe changed during review."""
    if not isinstance(body, dict):
        return
    if "discovery_owner" in body:
        viewer = (current_public_user() or {}).get("user_id")
        if not viewer or viewer != body["discovery_owner"] or is_guest_session():
            abort(403)
    elif "search_session" not in body:
        return
    elif body["search_session"] != search_selection_session():
        abort(403)
    from PushShoppingList.services.recipe_library_cart import verified_collection_records
    rows = body.get(field)
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("Review the selected recipes again.")
    verified_collection_records((current_public_user() or {}).get("user_id") or "", [row.get(key) for row in rows])


@main_bp.get("/api/search/matching-recipes")
def matching_search_recipes_route():
    from PushShoppingList.services.global_search_service import matching_recipe_rows
    if request.headers.get("X-Search-Session") != search_selection_session():
        abort(403)
    params = canonical_global_search_request(api=False)
    if params["redirect"] is not None:
        return params["redirect"]
    rows = []
    if not params["group_filter"] or params["group_filter"] == "recipes":
        rows = matching_recipe_rows(params["query"], params["favorites"])
    return jsonify(recipes=rows), 200, {"Cache-Control": "private, no-store"}


@main_bp.route("/search", methods=["GET"])
def global_search_results_route():
    """Render the grouped full-results view for the active workspace."""
    if not current_public_user() and not is_guest_session():
        return redirect(url_for("main_bp.index", _anchor="userAccountSection"))

    canonical_request = canonical_global_search_request(api=False)
    if canonical_request["redirect"] is not None:
        return canonical_request["redirect"]

    query = canonical_request["query"]
    group_filter = canonical_request["group_filter"]
    viewer_user_id = canonical_request["viewer_user_id"]
    favorites = canonical_request["favorites"]
    try:
        search_payload = global_search(
            query,
            group_filter=[group_filter] if group_filter else None,
            full=True,
            favorites=favorites,
        )
        search_error = ""
    except Exception:
        current_app.logger.exception("Global full-results search failed")
        search_payload = {
            "ok": False,
            "query": query,
            "favorites": favorites,
            "total_count": 0,
            "groups": [],
            "available_groups": [],
        }
        search_error = "AI Pantry search is temporarily unavailable. Please try again."

    return render_template(
        "search_results.html",
        search_payload=search_payload,
        search_session=search_selection_session(create=True),
        search_error=search_error,
        search_type_filter=group_filter,
        search_favorites=favorites,
        search_viewer_user_id=viewer_user_id,
        current_user=current_public_user(),
        is_guest_demo=is_guest_session(),
        app_css_version=static_asset_version("css/app.css"),
        app_js_version=static_asset_version("js/app.js"),
    )


@main_bp.route("/settings/family-members")
def family_members_route():
    user = current_public_user()
    if not user and not is_guest_session():
        return redirect(url_for("main_bp.index", _anchor="userAccountSection"))
    validate_master_data_viewer_scope()
    # Direct visits use the same Settings workspace. Only bootstrap the list
    # here, so ordinary visits to the app don't fetch the household registry.
    response = make_response(render_template(
        "index.html",
        **shell_context(user),
        family_members={
            "members": list_meal_plan_members(include_archived=True),
            "groups": list_meal_plan_groups(include_archived=True),
        },
    ))
    response.headers["Cache-Control"] = "private, no-store"
    return response


@main_bp.route("/api/planning/week", methods=["GET"])
def planning_week_route():
    from PushShoppingList.services import shopping_trip_service as service
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to view your plan."}), 403
    validate_master_data_viewer_scope()
    try:
        view = request.args.get("view")
        week = service.planning_week(request.args.get("week_start"), reference_date=request_local_calendar_date(), view=view)
        if view == "prep":
            mark_planner_prep_recipes(week)
        response = jsonify({"ok": True, **week})
        response.cache_control.no_store = True
        return response
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), getattr(exc, "status", 400)


@main_bp.route("/api/shopping-trips/options", methods=["GET"])
def shopping_trip_options_route():
    from PushShoppingList.services import shopping_trip_service as service
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to schedule shopping."}), 403
    validate_master_data_viewer_scope()
    try:
        return jsonify({"ok": True, **service.shopping_trip_options()})
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), getattr(exc, "status", 400)


@main_bp.route("/api/shopping-trips", methods=["POST"])
def shopping_trips_route():
    from PushShoppingList.services import shopping_trip_service as service
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to schedule shopping."}), 403
    validate_master_data_viewer_scope()
    try:
        return jsonify({"ok": True, "trip": service.add_shopping_trip(request.get_json(silent=True))}), 201
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), getattr(exc, "status", 400)


@main_bp.route("/api/shopping-trips/<trip_id>", methods=["GET", "PATCH", "DELETE"])
def shopping_trip_route(trip_id):
    from PushShoppingList.services import shopping_trip_service as service
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to manage shopping trips."}), 403
    validate_master_data_viewer_scope()
    try:
        if request.method == "DELETE":
            return jsonify({"ok": True, "removed_id": service.delete_shopping_trip(trip_id)})
        if request.method == "PATCH":
            trip = service.update_shopping_trip(trip_id, request.get_json(silent=True))
        else:
            trip = service.shopping_trip_detail(trip_id)
        return jsonify({"ok": True, "trip": trip})
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), getattr(exc, "status", 400)


@main_bp.post("/api/meal-plan/selection")
def meal_plan_selection_route():
    from PushShoppingList.services import meal_plan_selection, entitlement_service
    if not current_public_user() and not is_guest_session():
        abort(403)
    validate_master_data_viewer_scope()
    data = request.get_json(silent=True)
    if isinstance(data, dict) and data.get("action") == "cart":
        entitlement_service.check_endpoint("main_bp.meal_plan_shopping_add_route")
    try:
        return jsonify(meal_plan_selection.submit(data))
    except (ValueError, OverflowError) as exc:
        return jsonify(ok=False, error=str(exc)), getattr(exc, "status", 400)
    except TimeoutError:
        return jsonify(ok=False, error="The planner is busy. Review your selection again."), 409


@main_bp.route("/api/meal-plan/shopping/review", methods=["POST"])
def meal_plan_shopping_review_route():
    from PushShoppingList.services import meal_plan_shopping_service as service
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to shop your plan."}), 403
    validate_master_data_viewer_scope()
    payload = request.get_json(silent=True)
    try:
        if not isinstance(payload, dict) or set(payload) != {"selection"}:
            raise service.ShoppingPlanError("Choose the meals or prep batches to review.")
        result = service.review_meal_plan_shopping(payload["selection"])
        result.pop("_contributions", None)
        return jsonify(result)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), getattr(exc, "status", 400)


@main_bp.route("/api/meal-plan/shopping/add", methods=["POST"])
def meal_plan_shopping_add_route():
    from PushShoppingList.services import meal_plan_shopping_service as service
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to shop your plan."}), 403
    validate_master_data_viewer_scope()
    try:
        return jsonify(service.add_meal_plan_shopping(request.get_json(silent=True))), 201
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), getattr(exc, "status", 400)


@main_bp.route("/api/meal-plan/shopping/lists", methods=["GET"])
def meal_plan_shopping_lists_route():
    from PushShoppingList.services import meal_plan_shopping_service as service
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to view shopping lists."}), 403
    validate_master_data_viewer_scope()
    return jsonify({"ok": True, "lists": service.list_shopping_plans()})


@main_bp.route("/api/meal-plan/shopping/lists/<list_id>", methods=["GET"])
def meal_plan_shopping_list_route(list_id):
    from PushShoppingList.services import meal_plan_shopping_service as service
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to view shopping lists."}), 403
    validate_master_data_viewer_scope()
    try:
        return jsonify({"ok": True, "list": service.shopping_plan_detail(list_id, include_groups=True)})
    except service.ShoppingPlanError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status


@main_bp.route("/api/meal-plan/shopping/lists/<list_id>/items/<item_id>", methods=["PATCH"])
def meal_plan_shopping_list_item_route(list_id, item_id):
    from PushShoppingList.services import meal_plan_shopping_service as service
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to update shopping lists."}), 403
    validate_master_data_viewer_scope()
    payload = request.get_json(silent=True)
    try:
        if not isinstance(payload, dict) or set(payload) != {"checked"}:
            raise service.ShoppingPlanError("Provide an item's checked state.")
        return jsonify({"ok": True, "list": service.set_shopping_plan_item_checked(list_id, item_id, payload["checked"])})
    except service.ShoppingPlanError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status


@main_bp.route("/api/meal-plan", methods=["GET"])
def recipe_meal_plan_entries_route():
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to view meal plans."}), 403
    validate_master_data_viewer_scope()
    url = request.args.get("recipe_url", "")
    recipe_key = normalize_recipe_url_key(url)
    if not recipe_key:
        return jsonify({"ok": False, "error": "Choose a recipe to view its planned meals."}), 400
    # load_meal_plan already resolves the active user's or guest's workspace.
    plan = load_meal_plan()
    meals = [
        {key: meal.get(key) for key in ("id", "date", "meal_type", "planned_servings", "prep_notes", "batch_id", "portion_mode", "member_portions")}
        for meal in plan["meals"]
        if normalize_recipe_url_key(meal.get("recipe_url")) == recipe_key
    ]
    meal_order = {name: index for index, name in enumerate(("breakfast", "lunch", "dinner", "snack"))}
    meals.sort(key=lambda meal: (meal["date"], meal_order.get(meal["meal_type"], 4), meal["id"]))
    batches = [
        meal_prep_batch_summary(batch, meals)
        for batch in plan["batches"]
        if normalize_recipe_url_key(batch.get("recipe_url")) == recipe_key
    ]
    result = dict(ok=True, meals=meals, batches=batches)
    if request.args.get("membership") == "1":
        from PushShoppingList.services import recipe_library_cart, recipe_library_plan
        result["cart"] = recipe_library_cart.status([{"url": url}])[url]
        result["meal_plan"] = recipe_library_plan.membership(
            [url], request_local_calendar_date(), plan=plan).get(url)
    response = jsonify(result)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@main_bp.route("/api/meal-plan/members", methods=["GET", "POST"])
def meal_plan_members_route():
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to manage family members."}), 403
    validate_master_data_viewer_scope()
    if request.method == "GET":
        include_archived = request.args.get("include_archived", "false").strip().lower() == "true"
        plan = load_meal_plan()
        response = jsonify({
            "ok": True,
            "members": [meal_plan_member_summary(member, plan["meals"]) for member in plan["members"]
                        if include_archived or not member["archived"]],
            "groups": [group for group in plan["groups"] if include_archived or not group["archived"]],
            "archived_members": [{"id": member["id"], "name": member["name"]} for member in plan["members"]
                                 if member["archived"]],
        })
        response.headers["Cache-Control"] = "private, no-store"
        return response
    payload = request.get_json(silent=True)
    try:
        if not isinstance(payload, dict) or "name" not in payload or set(payload) - {"name", "first_name", "last_name", "default_portion", "group_ids"}:
            raise ValueError("Provide a name and supported member details.")
        member = add_meal_plan_member(**payload)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True, "member": member}), 201


@main_bp.route("/api/meal-plan/members/<member_id>", methods=["PATCH"])
def update_meal_plan_member_route(member_id):
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to manage family members."}), 403
    validate_master_data_viewer_scope()
    payload = request.get_json(silent=True)
    try:
        if not isinstance(payload, dict) or not payload or set(payload) - {"name", "archived", "first_name", "last_name", "default_portion", "group_ids", "expected"}:
            raise ValueError("Provide supported member details to update.")
        member = update_meal_plan_member(member_id, **payload)
    except FamilyEditConflict as exc:
        return jsonify({"ok": False, "error": str(exc)}), 409
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    if not member:
        return jsonify({"ok": False, "error": "That family member was not found."}), 404
    return jsonify({"ok": True, "member": member})


@main_bp.patch("/api/meal-plan/members/bulk")
def update_meal_plan_members_bulk_route():
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to manage family members."}), 403
    validate_master_data_viewer_scope()
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or set(payload) - {"reviewed_groups"} != {"field", "changes"}:
        return jsonify({"ok": False, "error": "Provide a field and the reviewed changes."}), 400
    try:
        members = update_meal_plan_members_bulk(**payload)
    except FamilyEditConflict as exc:
        return jsonify({"ok": False, "error": str(exc)}), 409
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True, "members": members})


@main_bp.route("/api/meal-plan/members/bulk", methods=["POST"])
def add_meal_plan_members_bulk_route():
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to manage family members."}), 403
    validate_master_data_viewer_scope()
    payload = request.get_json(silent=True)
    try:
        if not isinstance(payload, dict) or "members" not in payload or set(payload) - {"members", "group_ids"}:
            raise ValueError("Provide members and optional group IDs to add.")
        members = add_meal_plan_members_bulk(**payload)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True, "members": members}), 201


@main_bp.route("/api/meal-plan/groups", methods=["GET", "POST"])
def meal_plan_groups_route():
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to manage family groups."}), 403
    validate_master_data_viewer_scope()
    if request.method == "GET":
        include_archived = request.args.get("include_archived", "false").strip().lower() == "true"
        return jsonify({"ok": True, "groups": list_meal_plan_groups(include_archived=include_archived)})
    payload = request.get_json(silent=True)
    try:
        if not isinstance(payload, dict) or set(payload) != {"name"}:
            raise ValueError("Provide a group name.")
        group = add_meal_plan_group(payload["name"])
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True, "group": group}), 201


@main_bp.patch("/api/meal-plan/groups/bulk")
def update_meal_plan_groups_bulk_route():
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to manage family groups."}), 403
    validate_master_data_viewer_scope()
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or set(payload) != {"archived", "changes"}:
        return jsonify({"ok": False, "error": "Provide the reviewed groups and archive status."}), 400
    try:
        groups = set_meal_plan_groups_archived(**payload)
    except FamilyEditConflict as exc:
        return jsonify({"ok": False, "error": str(exc)}), 409
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True, "groups": groups})


@main_bp.route("/api/meal-plan/groups/<group_id>", methods=["PATCH"])
def update_meal_plan_group_route(group_id):
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to manage family groups."}), 403
    validate_master_data_viewer_scope()
    payload = request.get_json(silent=True)
    try:
        if not isinstance(payload, dict) or not payload or set(payload) - {"name", "archived", "expected"}:
            raise ValueError("Provide a group name or archived status to update.")
        group = update_meal_plan_group(group_id, **payload)
    except FamilyEditConflict as exc:
        return jsonify({"ok": False, "error": str(exc)}), 409
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    if not group:
        return jsonify({"ok": False, "error": "That family group was not found."}), 404
    return jsonify({"ok": True, "group": group})


@main_bp.route("/api/meal-plan/batches", methods=["POST"])
def add_meal_prep_batch_route():
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to plan meals."}), 403
    validate_master_data_viewer_scope()
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "Provide a meal-prep batch."}), 400
    recipe_url = str(payload.get("recipe_url") or "").strip()
    recipe = planner_recipe_names().get(recipe_url)
    if not recipe and recipe_url:
        # A cookbook can retain a recipe after it leaves the current URL list.
        recipe = matching_planning_recipe(library_planning_recipes(), recipe_url)
    if not recipe:
        return jsonify({"ok": False, "error": "Choose a recipe from your current recipe collection."}), 400
    recipe_url = recipe["url"]
    try:
        recipe_data = load_recipe_output(recipe_url) or {}
        resolution = resolve_ingredient_requirements(
            recipe_data,
            payload.get("ingredient_option_selections"),
        )
        batch, meals = add_meal_prep_batch({
            "recipe_url": recipe_url,
            "recipe_name": recipe["name"],
            **({"batch_servings": payload["batch_servings"]} if "batch_servings" in payload else {}),
            "portion_mode": payload.get("portion_mode", "household"),
            "prep_notes": payload.get("prep_notes"),
            "prep_steps": payload.get("prep_steps", []),
        }, payload.get("allocations"), {
            "ingredient_option_selections": resolution["selected_options"],
            "unresolved_ingredient_requirement_ids": [item["id"] for item in resolution["unresolved_requirements"]],
            "ingredient_selection_needed": resolution["selection_needed"],
            **meal_ingredient_snapshot(recipe_data, resolution["items"]),
        })
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True, "batch": batch, "meals": meals}), 201


def prepare_meal_plan_entries(rows, saved=None, *, available=None):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
        raise ValueError("Add between 1 and 100 recipe plans.")
    saved = saved or {}
    available_recipes = available if available is not None else planner_recipe_names()
    entries = []
    for index, entry in enumerate(rows):
        try:
            if not isinstance(entry, dict):
                raise ValueError("Provide a recipe and meal schedule.")
            recipe_url = str(entry.get("recipe_url") or "").strip()
            if entry.get("batch_id") is not None and not isinstance(entry["batch_id"], str):
                raise ValueError("Choose a saved recipe batch from this meal plan.")
            prior = saved.get(entry.get("batch_id"))
            if prior and prior["recipe_url"] == recipe_url:
                recipe_name = prior["recipe_name"]
            elif recipe_url in available_recipes:
                recipe_name = available_recipes[recipe_url]["name"]
            else:
                raise ValueError("Choose a recipe from your current recipe collection.")
            recipe_data = load_recipe_output(recipe_url) or {}
            resolution = resolve_ingredient_requirements(recipe_data, entry.get("ingredient_option_selections"))
            entries.append({
                "batch_id": entry.get("batch_id"),
                **({"ingredient_option_selections": entry["ingredient_option_selections"]} if "ingredient_option_selections" in entry else {}),
                "batch": {
                    "recipe_url": recipe_url,
                    "recipe_name": recipe_name,
                    **({"planned_yield": entry["planned_yield"]} if "planned_yield" in entry else {}),
                    **({"batch_servings": entry["batch_servings"]} if "batch_servings" in entry else {}),
                    "portion_mode": entry.get("portion_mode", "household"),
                    "prep_notes": entry.get("prep_notes"),
                    "prep_steps": entry.get("prep_steps", []),
                },
                "allocations": entry.get("allocations"),
                "ingredient_data": {
                    "ingredient_option_selections": resolution["selected_options"],
                    "unresolved_ingredient_requirement_ids": [item["id"] for item in resolution["unresolved_requirements"]],
                    "ingredient_selection_needed": resolution["selection_needed"],
                    **meal_ingredient_snapshot(recipe_data, resolution["items"]),
                },
            })
        except ValueError as exc:
            raise ValueError(f"Recipe {index + 1}: {exc}") from exc
    return entries


@main_bp.route("/api/meal-plan/batches/bulk", methods=["POST"])
def add_meal_prep_batches_route():
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to plan meals."}), 403
    validate_master_data_viewer_scope()
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or not isinstance(payload.get("batches"), list) or not 1 <= len(payload["batches"]) <= 100:
        return jsonify({"ok": False, "error": "Add between 1 and 100 recipe plans to your batch."}), 400
    try:
        if "library_action" in payload:
            validate_collection_selection(payload, "batches", "recipe_url")
            from PushShoppingList.services import recipe_library_plan
            try:
                return recipe_library_plan.submit(payload, prepare_meal_plan_entries, library_planning_recipes,
                                                  request_local_calendar_date())
            except recipe_library_plan.ShoppingPlanError as exc:
                return jsonify(ok=False, error=str(exc)), exc.status
            except (OSError, TimeoutError):
                current_app.logger.exception("Could not complete recipe planning")
                return jsonify(ok=False, error="Could not complete your plan. Retry this request to finish safely."), 503
        entries = prepare_meal_plan_entries(payload["batches"])
        batches, meals = add_meal_prep_batches(entries, payload.get("editor_state"))
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True, "batches": batches, "meals": meals, "plan": saved_meal_plan_detail(batches[0]["plan_id"])["plan"]}), 201


@main_bp.route("/api/meal-plan/plans/<plan_id>", methods=["GET", "PATCH"])
def saved_meal_plan_route(plan_id):
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to update meal plans."}), 403
    validate_master_data_viewer_scope()
    detail = saved_meal_plan_detail(plan_id)
    if not detail:
        return jsonify({"ok": False, "error": "That saved meal plan was not found."}), 404
    if request.method == "PATCH":
        data = request.get_json(silent=True)
        try:
            if not isinstance(data, dict):
                raise ValueError("Provide the complete meal plan to update.")
            entries = prepare_meal_plan_entries(data.get("batches"), {batch["id"]: batch for batch in detail["batches"]})
            detail = update_saved_meal_plan(plan_id, entries, data.get("revision"), data.get("editor_state"))
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True, **detail})


@main_bp.route("/api/meal-plan/batches/<batch_id>", methods=["GET", "PATCH", "DELETE"])
def delete_meal_prep_batch_route(batch_id):
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to update meal plans."}), 403
    validate_master_data_viewer_scope()
    if request.method in ("GET", "PATCH"):
        try:
            detail = (meal_prep_batch_detail(batch_id) if request.method == "GET"
                      else update_meal_prep_batch(batch_id, request.get_json(silent=True)))
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        if not detail:
            return jsonify({"ok": False, "error": "That meal-prep batch was not found."}), 404
        return jsonify({"ok": True, **detail})
    if not delete_meal_prep_batch(batch_id):
        return jsonify({"ok": False, "error": "That meal-prep batch was not found."}), 404
    return jsonify({"ok": True})


@main_bp.route("/api/meal-plan/batches/<batch_id>/prep-steps/<step_id>", methods=["PATCH"])
def update_meal_prep_step_route(batch_id, step_id):
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to update meal plans."}), 403
    payload = request.get_json(silent=True)
    try:
        step = update_meal_prep_step(batch_id, step_id, payload.get("completed") if isinstance(payload, dict) else None)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    if not step:
        return jsonify({"ok": False, "error": "That preparation step was not found."}), 404
    return jsonify({"ok": True, "step": step})


@main_bp.route("/api/meal-plan", methods=["POST"])
def add_meal_plan_entry_route():
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to plan meals."}), 403

    payload = request.get_json(silent=True) or {}
    recipe_url = str(payload.get("recipe_url") or "").strip()
    available_recipes = {
        recipe["url"]: recipe
        for recipe in meal_plan_recipe_option_rows([row for row in recipe_url_rows() if row.get("url") == recipe_url])
    }
    if recipe_url not in available_recipes:
        return jsonify({"ok": False, "error": "Choose a recipe from your current recipe collection."}), 400

    try:
        planned_servings = (
            normalize_planned_servings(payload.get("planned_servings"))
            if "planned_servings" in payload
            else available_recipes[recipe_url]["default_servings"]
        )
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    try:
        recipe_data = load_recipe_output(recipe_url) or {}
        ingredient_resolution = resolve_ingredient_requirements(
            recipe_data,
            payload.get("ingredient_option_selections"),
        )
        meal = add_meal({
            "date": payload.get("date"),
            "meal_type": payload.get("meal_type"),
            "recipe_url": recipe_url,
            "recipe_name": available_recipes[recipe_url]["name"],
            "prep_notes": str(payload.get("prep_notes") or "").strip(),
            "planned_servings": planned_servings,
            "ingredient_option_selections": ingredient_resolution["selected_options"],
            "unresolved_ingredient_requirement_ids": [
                requirement["id"]
                for requirement in ingredient_resolution["unresolved_requirements"]
            ],
            "ingredient_selection_needed": ingredient_resolution["selection_needed"],
            **meal_ingredient_snapshot(recipe_data, ingredient_resolution["items"]),
        })
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    return jsonify({"ok": True, "meal": meal}), 201


@main_bp.route("/api/meal-plan/<meal_id>", methods=["GET", "PATCH", "DELETE"])
def delete_meal_plan_entry_route(meal_id):
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to update meal plans."}), 403
    validate_master_data_viewer_scope()
    if request.method in ("GET", "PATCH"):
        try:
            detail = (meal_plan_entry_detail(meal_id) if request.method == "GET"
                      else update_meal(meal_id, request.get_json(silent=True)))
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        if not detail:
            return jsonify({"ok": False, "error": "That planned meal was not found."}), 404
        return jsonify({"ok": True, **detail})
    if "If-Match" in request.headers:
        from PushShoppingList.services.recipe_library_plan import remove_scheduled_meal
        if not remove_scheduled_meal(meal_id, request.if_match, request_local_calendar_date()):
            return jsonify(ok=False, error="This meal changed. Reopen the schedule to review it."), 409
    elif not delete_meal(meal_id):
        return jsonify({"ok": False, "error": "That planned meal was not found."}), 404
    return jsonify({"ok": True})


@main_bp.route("/api/meal-plan/<meal_id>/ingredient-options", methods=["PATCH"])
def update_meal_plan_ingredient_options_route(meal_id):
    if not current_public_user() and not is_guest_session():
        return jsonify({"ok": False, "error": "Sign in or start a guest workspace to update meal plans."}), 403
    meal = next(
        (item for item in load_meal_plan()["meals"] if item["id"] == meal_id),
        None,
    )
    if not meal:
        return jsonify({"ok": False, "error": "That planned meal was not found."}), 404
    payload = request.get_json(silent=True) or {}
    recipe_data = load_recipe_output(meal["recipe_url"]) or {}
    resolution = resolve_ingredient_requirements(
        recipe_data,
        payload.get("ingredient_option_selections"),
    )
    updated = update_meal_ingredient_option_selections(
        meal_id,
        resolution["selected_options"],
        [
            requirement["id"]
            for requirement in resolution["unresolved_requirements"]
        ],
        **meal_ingredient_snapshot(recipe_data, resolution["items"]),
    )
    return jsonify({
        "ok": True,
        "meal": updated,
        "selection_needed": resolution["selection_needed"],
        "requirements": resolution["unresolved_requirements"],
    })


def mobile_menu_item_fields(record, saved):
    def field(name):
        return clean_display_text(record.get(name) or saved.get(name))

    order_url = field("menu_order_url") or field("deep_link_url")
    return {
        "section": field("menu_section") or field("section_name"),
        "price": field("menu_price"),
        "description": field("menu_description") or field("description")[:240],
        "orderUrl": order_url if re.match(r"^https?://", order_url, re.I) else "",
        "inferred": bool(record.get("ai_inferred") or saved.get("ai_inferred")
                         or field("source_type") == "menu_item_inferred"),
    }


def recipe_search_terms(saved, record, ingredient_record, assignment):
    """Index only searchable fields. Keep notes, instructions and internal IDs off the cards."""
    fields = ("recipe_title", "display_name", "description", "menu_description", "menu_section",
              "cookbook_name", "section_name", "restaurant_name", "restaurant", "source_name",
              "meal_type", "category", "course", "recipe_category", "recipe_categories", "categories",
              "cuisine_tags", "main_ingredient", "tags", "recipe_tags", "custom_tags", "cooking_method",
              "preparation_method", "dietary_preferences", "dietary_profiles", "ingredients")

    def words(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, list):
            for item in value:
                yield from words(item)
        elif isinstance(value, dict):
            for name in ("name", "ingredient", "preparation", "display_name", "label", "title",
                         "cuisine", "cuisine_tags", "meal_type", "cooking_method", "category", "tags"):
                yield from words(value.get(name))

    terms = dict.fromkeys(term for source in (saved, record, assignment) for field in fields
                          for term in words(source.get(field)))
    if isinstance(ingredient_record, dict):
        terms.update(dict.fromkeys(words(ingredient_record.get("ingredients"))))
    return " ".join(terms)[:5000]


def mobile_recipe_cards(cookbook=None, menu_store=None, *, discovery=False, only_url=None):
    return list(iter_recipe_cards(cookbook, menu_store, discovery=discovery, only_url=only_url))


def iter_recipe_cards(cookbook=None, menu_store=None, *, discovery=False, only_url=None, only_urls=None):
    """Read the current workspace's collection without building the full editors."""
    from PushShoppingList.services.recipe_library_cart import library_rows

    index = {} if cookbook else cookbook_recipe_index()
    ingredients = load_recipe_ingredients()
    rows = cookbook["recipes"] if cookbook else library_rows(recipe_url_rows())
    if cookbook:
        menu_store = indexed_menu_store(menu_store)
    metadata = recipe_metadata_reader(len(rows)) if cookbook else load_recipe_output_metadata
    for row in rows:
        url = row["url"]
        if (only_url is not None and url != only_url) or (only_urls is not None and url not in only_urls):
            continue
        key = normalize_recipe_url_key(url)
        saved = metadata(url) or {}
        record = index.get("records_by_key", {}).get(key, {})
        if cookbook:
            record = apply_menu_store_metadata_to_recipe(row.copy(), menu_store, cookbook["id"])
        assignment = index.get("assignments", {}).get(key, {})
        book = clean_display_text(assignment.get("cookbook_name"))
        if assignment.get("cookbook_is_unclassified"):
            book = ""
        elif re.fullmatch(r"[a-z0-9]+(?:[-_][a-z0-9]+)+", book):
            book = re.sub(r"[-_]", " ", book).title()

        if cookbook:
            cover = cookbook_thumbnail(url, saved, ingredients.get(key), row)
        else:
            cover = recipe_cover_image_for_view(url, saved, ingredients.get(key), variants=("thumb", "card"))
        calories = recipe_view_nutrition_summary(saved.get("nutrition"))["calories"]
        energy = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:k?cal|calories?)?", calories, re.I)
        time = saved.get("cook_time") or saved.get("total_time") or saved.get("prep_time") or record.get("cook_time")
        # Only explicit assignments qualify. Never infer profiles from ingredients or tags.
        profiles = saved.get("dietary_profiles") or record.get("dietary_profiles") or []
        if isinstance(profiles, str):
            profiles = [profiles]
        card = {
            "url": url,
            "name": (saved.get("recipe_title") if cookbook else "") or row["name"],
            "search_terms": recipe_search_terms(saved, record, ingredients.get(key), assignment),
            "book": book,
            "category": recipe_home_badge_label(saved, record),
            "cuisine": home_label_text(saved.get("cuisine") or record.get("cuisine")),
            "profiles": [p.strip() for p in profiles if isinstance(p, str) and p.strip()]
                        if isinstance(profiles, list) else [],
            "rating": recipe_rating_for_view(saved if "rating" in saved else record),
            "favorite": bool(saved.get("favorite")),
            "time": recipe_card_cook_time_label({"cook_time": time}),
            "minutes": duration_minutes(time),
            "energy": recipe_card_calories_label(calories),
            "calories": float(energy[1]) if energy else None,
            "added": saved.get("created_at") or saved.get("imported_at"),
            "updated": saved.get("updated_at") or saved.get("last_modified"),
            "aiImage": bool(cover and (saved.get("cover_image_generated_at") or
                            (saved.get("cover_image") or {}).get("source") in
                            ("ai_generated_image", "comfyui_generated_image"))),
            "image": cover.get("card_url") or cover.get("thumb_url") or cover.get("src"),
            "srcset": cover.get("srcset"),
        }
        if discovery:
            # Internal only. Never expose the stored recipe, notes or raw
            # ingredient records through the public cards response.
            meta = ingredients.get(key) or {}
            # A cart selection is only a subset of the ingredients in a saved recipe.
            source = meta.get("shopping_preview_recipe") or saved
            if isinstance(source, dict) and source.get("shopping_subset"):
                source = saved
            if not isinstance(source, dict) or not source.get("ingredients"):
                source = saved if saved.get("ingredients") else meta
            from PushShoppingList.services import food_answers, rule_analysis, ingredient_option_service as options
            selected = options.normalize_selection_map(saved.get("ingredient_option_selections"))
            rows_for_matching = []
            for item_index, raw in enumerate(source.get("ingredients") or []):
                item = raw if isinstance(raw, dict) else {"ingredient": raw}
                if not (item.get("ingredient") or item.get("name")):
                    continue
                if selected and options.substitution_rows(item):
                    group = options.ingredient_requirement(item, item_index)
                    if group["id"] in selected:
                        item = dict(item, selected_option_id=selected[group["id"]])
                mapping = purchase_mapping_for_recipe_ingredient(item)
                rows_for_matching.append({
                    **item, "purchasable_item": mapping["purchasable_item"],
                    "purchase_group": mapping["purchase_group"],
                    "quantity": recipe_base_ingredient_quantity(item, source),
                    "unit": recipe_base_ingredient_unit(item, source),
                })
            card.update(
                ai_inferred=recipe_is_ai_inferred(saved) or recipe_is_ai_inferred(record),
                _food_scope=food_answers.source_key(saved, url) if saved else "",
                _food_context=rule_analysis.culinary_context(saved or source),
                ingredients=rows_for_matching, servings=recipe_base_servings(source),
                prep_minutes=duration_minutes(source.get("prep_time")),
                cook_minutes=duration_minutes(source.get("cook_time")),
                total_minutes=duration_minutes(source.get("total_time")),
                description=clean_display_text(saved.get("description"))[:260],
                calorie_basis=recipe_view_nutrition_summary(saved.get("nutrition"))["serving_basis"],
            )
        if cookbook:
            card.update(mobile_menu_item_fields(record, saved))
            if key != url:
                card["selection_key"] = key
            card["saved_recipe"] = bool(saved and not saved.get("needs_ai_recipe")
                                        and saved.get("recipe_status") != "stub"
                                        and saved.get("source_type") != "menu_item_stub"
                                        and not saved.get("archived_at") and not saved.get("deleted_at"))
        yield card


@main_bp.route("/recipes")
def recipes_page():
    """Direct library opens don't need the dashboard, meal planner or stores."""
    response = make_response(render_template(
        "recipes.html",
        current_user=current_public_user(),
        is_guest_demo=is_guest_session(),
        app_css_version=static_asset_version("css/app.css"),
        app_js_version=static_asset_version("js/app.js"),
        **current_recipes_context(),
    ))
    response.cache_control.private = True
    response.cache_control.no_store = True
    return response


@main_bp.route("/sections/current-recipes")
def current_recipes_section():
    if request.args.get("view") == "prepare":
        if current_public_user():
            current_recipes_context()
        return "", 204, {"Cache-Control": "private, no-store"}
    if request.args.get("view") == "cards":
        response = jsonify(cards=mobile_recipe_cards())
        response.cache_control.no_store = True
        return response
    return render_template(
        "sections/current_recipe_url_log.html",
        current_user=current_public_user(),
        **current_recipes_context(),
        normalize=normalize,
    ), {"Cache-Control": "private, no-store"}


@main_bp.route("/sections/user-devices")
def user_devices_section():
    actor = current_public_user()
    if not admin_support.active_admin(actor):
        abort(403)
    records = device_status_summary()
    params = request.args.to_dict()
    # A saved selection can only match an option in the current admin's live report.
    if params.get("account_ref"):
        params["account"] = next((option["key"] for option in device_status.device_status_filter_options(records)
                                  if filter_reference(actor, "account", option["key"]) == params["account_ref"]), "")
    page = device_status.device_report_page(records, params)
    for option in page["filters"]:
        option["reference"] = filter_reference(actor, "account", option["key"])
    return render_template("sections/user_devices.html", **page), {
        "Cache-Control": "private, no-store",
    }


@main_bp.route("/sections/admin-support")
def admin_support_section():
    # Retain the existing lazy URL and hash for bookmarks. Only load system tools here.
    actor = current_public_user()
    if not admin_support.active_admin(actor):
        return "", 204
    history = admin_support.maintenance_history(actor)
    latest = {item["group"]: item for item in reversed(history)}
    cleanup = admin_support.guest_cleanup_status_for_admin(actor)
    oldest = None
    inactive = 0
    backend = "Unavailable"
    try:
        backend = admin_support.guest_storage_summary()
        retrying = cleanup.pop("retry_ids", set())
        guests = [row for key, row in device_status.guest_session_lookup().items() if key not in retrying]
        now = device_status.current_utc()
        active = sum(guest_session_is_valid(row, at_time=now) for row in guests)
        dates = (device_status.parse_status_datetime(row.get("expires_at")) for row in guests)
        expired_dates = [date for date in dates if date is not None and date <= now]
        expired = len(expired_dates)
        inactive = len(guests) - active - expired
        if expired_dates:
            oldest = admin_support.display_datetime(min(expired_dates).isoformat())
    except GuestSessionStorageError:
        active = expired = None
        if not cleanup["blocker"]:
            cleanup = {"eligible_count": None, "blocker": "Check guest storage and refresh to verify session counts."}
    return render_template(
        "sections/admin_support.html", history=history, latest=latest,
        active_guests=active, expired_guests=expired, inactive_guests=inactive, cleanup=cleanup,
        backend=backend, oldest=oldest,
        last_cleanup=next((e["when"] for e in history if e["group"] == "guests" and e["ok"]), None),
        approvals=admin_support.guest_purge_service.BATCH_APPROVALS,
        csrf_token=admin_csrf_token(), errors=session.pop("admin_support_errors", []),
    ), {"Cache-Control": "private, no-store"}


@main_bp.route("/sections/shared-recipe-pdfs")
def shared_recipe_pdfs_section():
    active_public_user = current_public_user()
    if not is_admin_user(active_public_user):
        return "", 204

    if request.args.get("view") != "library":
        return redirect(url_for("main_bp.index", _anchor="recipePdfs"))
    history = pdf_health.history(active_public_user)
    state = pdf_trash.load(active_public_user)
    items = pdf_management.documents(active_public_user, state)
    response = jsonify(pdfs=recipe_pdf_rows(active_public_user, history, items, state),
                       **pdf_management.listing(active_public_user, state, items, history), csrf=admin_csrf_token(),
                       last_scan=history.get("last_scan"))
    response.cache_control.no_store = True
    response.cache_control.private = True
    return response


@main_bp.route("/cookbooks")
def cookbooks_page():
    """Direct visits need the shared navigation, without the dashboard and other workspaces."""
    response = make_response(render_template(
        "cookbooks.html", current_user=current_public_user(), is_guest_demo=is_guest_session(),
        app_css_version=static_asset_version("css/app.css"), app_js_version=static_asset_version("js/app.js"),
    ))
    response.cache_control.private = True
    response.cache_control.no_store = True
    return response


def mobile_cookbook_library():
    """List memberships and resolve just one cover per book, in saved order."""
    books = cookbook_card_catalog()["cookbooks"]
    assigned = {normalize_recipe_url_key(row["url"]) for book in books for row in book["recipes"]}
    unassigned = [row for row in recipe_url_rows() if normalize_recipe_url_key(row["url"]) not in assigned]
    if unassigned:
        # Keep the same Unclassified membership as the full collection.
        rows = recipe_view_rows(unassigned, image_variants=("thumb", "card"), include_detail_images=False)
        books = ensure_unclassified_cookbook_for_recipes(rows)["cookbooks"]
    store = load_menu_store()
    menu_catalog = MenuCatalog(store, menu_mega_json_service.load_snapshot_index())
    ingredients = load_recipe_ingredients()
    summaries = []
    metadata = recipe_metadata_reader(len(assigned))
    restaurant_for_book = cookbook_restaurant_index(store, metadata)
    for book in books:
        rows = book["recipes"]
        system = is_unclassified_cookbook(book)
        source = restaurant_for_book(book)
        cover = {}
        for row in rows:
            url = row["url"]
            meta = ingredients.get(normalize_recipe_url_key(url))
            cover = cookbook_thumbnail(url, meta, row)
            if not cover:
                cover = cookbook_thumbnail(url, metadata(url))
            if cover:
                break
        summaries.append({
            "id": book["id"], "name": book["name"], "count": len(rows),
            "restaurantName": source.get("restaurant_name") or "",
            "restaurantId": source.get("id") or "",
            "linkedRecipeCount": linked_recipe_count(book, source.get("id"), store, metadata),
            "linkedId": book.get("restaurant_id", ""),
            "autoAssignRestaurant": not system and book.get("auto_assign_restaurant", True),
            "titles": [row["name"] for row in rows],
            "system": system,
            "image": cover.get("card_url") or cover.get("thumb_url") or cover.get("src"),
            "srcset": cover.get("srcset"),
            **menu_catalog.summary(book),
        })
    return summaries


def cookbook_banner(book):
    viewer = (current_public_user() or {}).get("user_id")
    if not viewer:
        return {}
    args = {"cookbook_id": book["id"], "viewer_user_id": viewer}
    system = is_unclassified_cookbook(book)
    return {
        "url": url_for("main_bp.cookbook_banner_route", **args),
        "restaurantUrl": "" if system else url_for("main_bp.cookbook_restaurant_route", **args),
        "autoAssignRestaurant": not system and book.get("auto_assign_restaurant", True),
        "applyRestaurantUrl": "" if system else url_for("main_bp.cookbook_recipe_restaurant_route", **args),
        "generate": url_for("main_bp.generate_cookbook_cover_route", **args),
        "website": url_for("main_bp.cookbook_website_cover_route", **args),
        "coverMode": book.get("cover_mode", "auto"),
        "ordersUrl": url_for("main_bp.cookbook_orders_route", **args),
        "picksUrl": url_for("main_bp.cookbook_picks_route", **args),
        "orders": book.get("menu_orders", {}),
        "cover": url_for("main_bp.cookbook_banner_route", **args, v=book["cover_id"]) if book.get("cover_id") else "",
        "favorite": bool(book.get("favorite")),
    }


def require_cookbook_viewer():
    viewer = (current_public_user() or {}).get("user_id")
    if not viewer or request.args.getlist("viewer_user_id") != [viewer]:
        abort(403)


@main_bp.route("/api/menu-schedules", methods=["GET","POST"], defaults={"recurring": True})
@main_bp.route("/api/active-menus", methods=["GET","POST"])
def active_menus_route(recurring=False):
    if recurring:
        from PushShoppingList.services.menu_schedule_service import manage
    else:
        from PushShoppingList.services.active_menu_service import manage
    require_cookbook_viewer()
    write = request.method == "POST"
    if write and request.headers.get("X-Requested-With") != "fetch":
        abort(403)
    try:
        data = request.get_json(silent=True) if write else request.args.to_dict()
        result = manage(data,write=write)
    except LookupError as exc:
        return jsonify(error=str(exc)), 404
    except ValueError as exc:
        return jsonify(error=str(exc)), 409
    return jsonify(result), 200, {"Cache-Control":"private, no-store"}


@main_bp.route("/api/cookbooks/<cookbook_id>/linked-menus", methods=["GET", "PUT", "DELETE"])
def cookbook_linked_menus_route(cookbook_id):
    require_cookbook_viewer()
    try:
        if request.method in ("PUT", "DELETE"):
            body = request.get_json(silent=True)
            key = body.get("menu_id") if isinstance(body, dict) else None
            if not isinstance(key, str) or not key.strip():
                return jsonify(error="Choose a saved menu."), 400
            set_menu_link(cookbook_id, key, request.method == "PUT")
            result = jsonify(ok=True)
        else:
            result = jsonify(menus=library_projection(cookbook_id, available=request.args.get("view") == "available"))
    except LookupError as exc:
        return jsonify(error=str(exc)), 404
    except ValueError as exc:
        return jsonify(error=str(exc)), 409
    return result, 200, {"Cache-Control": "private, no-store"}


@main_bp.route("/api/cookbooks/<cookbook_id>/restaurant-menu", methods=["GET", "PUT", "DELETE"])
def cookbook_restaurant_menu_route(cookbook_id):
    require_cookbook_viewer()
    change = None
    if request.method in ("PUT", "DELETE"):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or "previous_id" not in body
                or (body["previous_id"] is not None and not isinstance(body["previous_id"], str))):
            return jsonify(error="The current menu link is required."), 400
        key = "" if request.method == "DELETE" else body.get("menu_id")
        if request.method == "PUT" and body.get("restore") is True:
            key = None
        elif request.method == "PUT" and (not isinstance(key, str) or not key):
            return jsonify(error="Choose a saved menu."), 400
        change = dict(menu_id=key, previous_id=body["previous_id"])
    try:
        result = menu_selection(cookbook_id, change=change)
    except LookupError as exc:
        return jsonify(error=str(exc)), 404
    except ValueError as exc:
        return jsonify(error=str(exc)), 409
    return jsonify(result), 200, {"Cache-Control": "private, no-store"}


@main_bp.get("/api/cookbooks/restaurant-options", defaults={"cookbook_id": None})
@main_bp.route("/api/cookbooks/<cookbook_id>/restaurant", methods=["GET", "PUT", "DELETE", "PATCH"])
def cookbook_restaurant_route(cookbook_id):
    from PushShoppingList.services import restaurant_sources_service as sources
    from PushShoppingList.services.recipe_edit_service import editable_restaurant_location

    require_cookbook_viewer()
    if request.method in ("GET", "HEAD"):
        book = find_cookbook(cookbook_card_catalog(), cookbook_id) if cookbook_id else {}
        if cookbook_id and not book:
            abort(404)
        if is_unclassified_cookbook(book):
            return jsonify(system=True, restaurant={}, restaurantId="", linkedId="", choices=[],
                           autoAssignRestaurant=False), 200, {"Cache-Control": "private, no-store"}
        store = load_menu_store()
    else:
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get("previous_id"), str):
            return jsonify(error="The current cookbook link is required."), 400
        rid = auto_assign = None
        if request.method == "PATCH":
            rid = body["previous_id"]
            auto_assign = body.get("auto_assign")
            if not rid or not isinstance(auto_assign, bool):
                return jsonify(error="Choose a linked restaurant and an assignment setting."), 400
        elif request.method == "PUT":
            rid = body.get("restaurant_id")
            if not isinstance(rid, str) or not rid.strip():
                return jsonify(error="Choose a restaurant."), 400
        try:
            book, store = cookbook_banners.set_restaurant(cookbook_id, rid, body["previous_id"],
                                                          auto_assign=auto_assign)
        except LookupError as exc:
            return jsonify(error=str(exc)), 404
        except ValueError as exc:
            return jsonify(error=str(exc)), 409

    source = cookbook_restaurant_source(book, store) if book else {}
    result = dict(restaurant=restaurant_details(source), restaurantId=source.get("id", ""),
                  linkedId=book.get("restaurant_id", ""), autoAssignRestaurant=book.get("auto_assign_restaurant", True))
    if request.method in ("PUT", "DELETE"):
        result["linkedRecipeCount"] = linked_recipe_count(
            book, source.get("id"), store, recipe_metadata_reader(len(book["recipes"])))
    if request.method == "GET":
        view = request.args.get("view")
        if view == "import" and book:
            result["system"] = False
            if not result["linkedId"]:
                result["sites"] = cookbook_banners.menu_site_suggestions(store)
        elif view == "choices":
            result["choices"] = sorted([
                dict(id=row["id"], name=row.get("restaurant_name") or "Unnamed restaurant",
                     address=editable_restaurant_location(row), phone=row.get("phone") or "")
                for row in store.get("restaurants", [])
                if row.get("id") and not row.get("archived_at") and not row.get("merged_into")
            ], key=lambda row: (row["name"].casefold(), row["address"]))
        elif view in ("edit", "create"):
            if view == "edit":
                if not source.get("id") or request.args.get("id") != source["id"]:
                    return jsonify(error="The restaurant changed. Refresh the cookbook and try again."), 409
                try:
                    result["editor"] = sources.action({"action": "detail", "id": source["id"]})
                except sources.SourceError as exc:
                    return jsonify(error=str(exc)), 409
            result["html"] = render_template("partials/restaurant_source_editor.html", source_master=True)
    return jsonify(result), 200, {"Cache-Control": "private, no-store"}


@main_bp.route("/api/cookbooks/<cookbook_id>/restaurant/recipes", methods=["GET", "POST", "PATCH"])
def cookbook_recipe_restaurant_route(cookbook_id):
    require_cookbook_viewer()
    manage = request.args.get("view") == "manage"
    revision = selected = None
    unlink = []
    if request.method in ("POST", "PATCH"):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or body.get("confirmed") is not True
                or not isinstance(body.get("revision"), str) or not body["revision"]):
            return jsonify(error="Review and confirm the recipe changes first."), 400
        revision = body["revision"]
        if request.method == "PATCH":
            selected = body.get("selected")
            unlink = body.get("unlink", [])
            if not isinstance(selected, list) or not isinstance(unlink, list) or (unlink and not manage):
                return jsonify(error="Choose recipes from the review list."), 400
            keys = selected + unlink
            if (not keys or not all(isinstance(key, str) and key for key in keys)
                    or len(set(keys)) != len(keys)):
                return jsonify(error="Choose one or more recipes from the review list."), 400
        elif "selected" in body or "unlink" in body or manage:
            return jsonify(error="Use the selected recipes action to apply a partial update."), 400
    try:
        result = restaurant_assignment(cookbook_id, request.args.get("id"), revision=revision,
                                       selected=selected, unlink=unlink, manage=manage)
    except LookupError as exc:
        return jsonify(error=str(exc)), 404
    except AssignmentError as exc:
        return jsonify(error=str(exc)), 409
    except OSError:
        return jsonify(error="Couldn’t read the recipe links. Please try again."), 503
    return jsonify(result), 200, {"Cache-Control": "private, no-store"}


@main_bp.get("/api/cookbooks/<cookbook_id>/menu-picks")
def cookbook_picks_route(cookbook_id):
    require_cookbook_viewer()
    book = find_cookbook(cookbook_card_catalog(), cookbook_id)
    if not book:
        abort(404)
    rules = load_food_rules()
    active = {key: rules.get(key, []) for key in ("avoid", "require", "review")}
    picks = menu_picks(book, recipe_metadata_reader(len(book["recipes"])), active)
    return jsonify(picks=picks), 200, {"Cache-Control": "private, no-store"}


@main_bp.route("/api/cookbooks/<cookbook_id>/menu-orders", methods=["PUT", "DELETE"])
def cookbook_orders_route(cookbook_id):
    require_cookbook_viewer()
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("url"), str) or not body["url"]:
        return jsonify(error="Choose a dish from this menu."), 400
    ordered_on = None
    if request.method == "PUT":
        try:
            ordered_on = date.fromisoformat(body.get("date"))
        except (ValueError, TypeError):
            return jsonify(error="Choose the date you ordered this dish."), 400
        if ordered_on > request_local_calendar_date():
            return jsonify(error="Choose today or an earlier date."), 400
    try:
        orders = set_menu_order_date(cookbook_id, body["url"], ordered_on)
    except LookupError as exc:
        return jsonify(error=str(exc)), 404
    return jsonify(orders=orders), 200, {"Cache-Control": "private, no-store"}


@main_bp.route("/api/cookbooks/<cookbook_id>/banner", methods=["GET", "POST", "DELETE", "PATCH"])
def cookbook_banner_route(cookbook_id):
    from flask import send_file

    require_cookbook_viewer()
    if request.method in ("GET", "HEAD"):
        book = find_cookbook(cookbook_card_catalog(), cookbook_id)
        if not book or not book.get("cover_id") or book["cover_id"] != request.args.get("v"):
            abort(404)
        path = cookbook_cover_path(book["cover_id"])
        if not path.is_file():
            abort(404)
        response = send_file(path.path, mimetype="image/webp")
        response.headers["Cache-Control"] = "private, no-store"
        return response

    try:
        if request.method == "PATCH":
            body = request.get_json(silent=True)
            if body == {"coverMode": "collage"}:
                book = cookbook_banners.update_banner(cookbook_id, collage=True)
            elif isinstance(body, dict) and isinstance(body.get("favorite"), bool):
                book = cookbook_banners.update_banner(cookbook_id, favorite=body["favorite"])
            else:
                abort(400)
        else:
            cover = None
            if request.method == "POST":
                upload = request.files.get("cover")
                if not upload:
                    return jsonify(error="Choose a cover image."), 400
                cover = cookbook_banners.cover_bytes(upload.read(cookbook_banners.MAX_UPLOAD + 1))
            book = cookbook_banners.update_banner(cookbook_id, cover=cover)
    except LookupError:
        abort(404)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    return jsonify(cookbook_banner(book)), 200, {"Cache-Control": "private, no-store"}


@main_bp.post("/api/cookbooks/<cookbook_id>/banner/website")
def cookbook_website_cover_route(cookbook_id):
    require_cookbook_viewer()
    body = request.get_json(silent=True)
    start = body.get("start", 0) if isinstance(body, dict) else None
    if type(start) is not int or not 0 <= start < 8:
        abort(400)
    book = find_cookbook(cookbook_card_catalog(), cookbook_id)
    if not book or is_unclassified_cookbook(book):
        abort(404)
    source = cookbook_restaurant_source(book, load_menu_store())
    try:
        image, following = cookbook_banners.website_cover(source, start)
    except ValueError as exc:
        return jsonify(error=str(exc)), 422
    headers = {"Cache-Control": "private, no-store"}
    if following is not None:
        headers["X-Next-Image"] = str(following)
    return current_app.response_class(image, mimetype="image/webp", headers=headers)


@main_bp.post("/api/cookbooks/<cookbook_id>/banner/generate")
def generate_cookbook_cover_route(cookbook_id):
    from PushShoppingList.services.recipe_preview_service import RecipePreviewError

    require_cookbook_viewer()
    if not request.is_json:
        abort(415)
    book = find_cookbook(cookbook_card_catalog(), cookbook_id)
    if not book:
        abort(404)
    try:
        store = load_menu_store()
        source = cookbook_restaurant_source(book, store)
        menu_rows = None
        if book.get("menu_link") or not book["recipes"]:
            catalog = MenuCatalog(store, menu_mega_json_service.load_snapshot_index())
            menu_id = catalog.summary(book)["menuId"]
            if menu_id:
                _, menu_rows = catalog.selected_menu(dict(book, menu_link=menu_id))
        image = cookbook_banners.generate_cover(book, openai_usage_dashboard_for_user(current_public_user()),
                                               restaurant=restaurant_details(source), menu_rows=menu_rows)
    except RecipePreviewError as exc:
        return jsonify(error=str(exc)), exc.status
    except ValueError as exc:
        return jsonify(error=str(exc)), 422
    return current_app.response_class(image, mimetype="image/webp", headers={"Cache-Control": "private, no-store"})


def cookbook_menu_links(book, store):
    if is_unclassified_cookbook(book):
        return []
    links = []
    for menu in store.get("menus", []):
        if menu.get("cookbook_id") == book["id"] and menu.get("id"):
            links.append({"name": menu.get("menu_title") or "Restaurant menu",
                          "url": url_for("menu_bp.menu_view_route", menu_id=menu["id"])})
    for log in menu_pdf_logs_for_cookbook(book["id"]):
        url = menu_pdf_url(log)
        if url:
            links.append({"name": (log.get("pdf_title") or log.get("menu_title") or "Menu") + " (PDF)", "url": url})
    return links


def mobile_cookbook_detail(book, catalog_data, *, stream=False):
    store = load_menu_store()
    cards = [] if stream else mobile_recipe_cards(book, store)
    snapshots = menu_mega_json_service.load_snapshot_index()
    catalog = MenuCatalog(store, snapshots)
    selection = catalog.summary(book)
    if not is_unclassified_cookbook(book):
        from PushShoppingList.services.active_menu_service import restaurant
        selection["publication"] = restaurant(book,store)
    selection["linkedMenuCount"] = linked_menu_count(book, store, catalog_data)
    links, sections, menu_rows = [], [], None
    if selection["menu"]:
        if selection.get("publication", {}).get("closed"):
            menu_rows = []
        elif selection["menuChoice"]:
            links, menu_rows = catalog.selected_menu(book)
            sections = list(dict.fromkeys(row["section"] for row in menu_rows))
        else:
            links = cookbook_menu_links(book, store)
            sections = merged_cookbook_menu_section_choices(book, snapshot_index=snapshots)
    source = cookbook_restaurant_source(book, store)
    banner = cookbook_banner(book)
    if banner:
        banner.update(restaurantId=source.get("id", ""), linkedId=book.get("restaurant_id", ""))
    detail = {"cards": cards, "links": links, "sections": sections, "menuRows": menu_rows,
            "restaurant": restaurant_details(source),
            "banner": banner,
            "book": {"id": book["id"], "name": book["name"], "count": len(book["recipes"]),
                     "system": is_unclassified_cookbook(book), **selection}}

    if not stream:
        return detail

    # One authorized snapshot and one request. Never rebuild the full menu,
    # re-read the cookbook, or restart enumeration between batches.
    @stream_with_context
    def batches():
        rows = iter_recipe_cards(book, store)
        detail["cards"] = list(islice(rows, 16))
        yield json.dumps(detail, ensure_ascii=False) + "\n"
        while True:
            chunk = list(islice(rows, 96))
            if not chunk:
                break
            yield json.dumps(chunk, ensure_ascii=False) + "\n"

    return current_app.response_class(batches(), mimetype="application/x-ndjson")


@main_bp.post("/api/cookbooks/membership", defaults={"collection": "cookbooks"})
@main_bp.post("/api/menus/membership", defaults={"collection": "menus"})
@main_bp.post("/api/search/membership", defaults={"collection": "search"})
@main_bp.post("/api/discovery/membership", defaults={"collection": "discovery"})
def collection_recipe_membership(collection):
    from PushShoppingList.services.recipe_library_cart import collection_membership

    viewer = (current_public_user() or {}).get("user_id") or ""
    if (not viewer and not is_guest_session()) or request.args.getlist("viewer_user_id") != [viewer]:
        abort(403)
    body = request.get_json(silent=True)
    links = body.get("urls") if isinstance(body, dict) else None
    if not isinstance(links, list) or len(links) > 24 or not all(isinstance(u, str) and u.strip() for u in links):
        abort(400)
    source = body.get("cookbook_id") if collection == "cookbooks" else None
    if source is not None and (not isinstance(source, str) or not source):
        abort(400)
    search = collection == "search" and "search_session" in body
    if search and body["search_session"] != search_selection_session():
        abort(403)
    allowed = None
    if collection == "menus" and "menu_key" in body:
        if not isinstance(body["menu_key"], str) or not body["menu_key"]:
            abort(400)
        _, allowed = menu_selection_scope(body["menu_key"])
    recipes = collection_membership(viewer, links, request_local_calendar_date(),
                                    include_library=collection != "cookbooks", cookbook_id=source, allowed_keys=allowed,
                                    include_inferred=collection == "menus")
    if search and body.get("move"):
        from PushShoppingList.services.cookbook_service import search_move_options
        search_move_options(recipes)
    return jsonify(recipes=recipes), 200, {"Cache-Control": "private, no-store"}


@main_bp.route("/sections/cookbooks")
def cookbooks_section():
    view = request.args.get("view")
    if view == "destinations":
        return jsonify(books=[{"id": book["id"], "name": book["name"]}
                              for book in cookbook_card_catalog()["cookbooks"]]), 200, {"Cache-Control": "private, no-store"}
    if view == "library":
        response = jsonify(books=mobile_cookbook_library())
        response.cache_control.private = True
        response.cache_control.no_store = True
        return response
    if view in {"cards", "choices"}:
        catalog = cookbook_card_catalog()
        book = find_cookbook(catalog, request.args.get("id", ""))
        if not book:
            return jsonify(error="Cookbook not found."), 404
        if view == "choices":
            index = cookbook_recipe_index()["assignments"]
            choices = []
            for row in recipe_url_rows():
                owner = index.get(normalize_recipe_url_key(row["url"]), {})
                if owner.get("cookbook_id") != book["id"]:
                    choices.append({"name": row["name"], "url": row["url"], "book": owner.get("cookbook_name")})
            response = jsonify(choices=choices)
        elif request.headers.get("Accept") == "application/x-ndjson" and len(book["recipes"]) > 48:
            response = mobile_cookbook_detail(book, catalog, stream=True)
        else:
            response = jsonify(mobile_cookbook_detail(book, catalog))
        response.cache_control.private = True
        response.cache_control.no_store = True
        return response
    return render_template(
        "sections/cookbooks.html",
        **cookbooks_context(),
    )


@main_bp.get("/purchase-history")
def purchase_history_page():
    user = current_public_user()
    if not user or is_guest_session():
        return redirect(url_for("main_bp.index"))
    response = make_response(render_template(
        "sections/purchase_history_page.html", current_user=user, is_guest_demo=False,
        app_css_version=static_asset_version("css/app.css"), app_js_version=static_asset_version("js/app.js"),
    ))
    response.cache_control.no_store = True
    return response


@main_bp.get("/shopping-lists")
def shopping_lists_page():
    user = current_public_user()
    if not user and not is_guest_session():
        return redirect(url_for("main_bp.index"))
    items = load_items()
    stores = load_store_settings()
    names = shopping_items_only(items)
    # A single normal-sized list fits in one document. For larger collections
    # load the index in parallel with the shell to keep time to first byte low.
    initial = shopping_index(items, names, load_item_state(), stores) if len(names) <= 500 else None
    response = make_response(render_template(
        "sections/shopping_page.html", current_user=user, is_guest_demo=is_guest_session(),
        initial_shopping_index=initial,
        shopping_count=len(initial["groups"]) if initial else len(names),
        available_stores=stores["stores"], enabled_stores=stores["enabled_stores"],
        app_css_version=static_asset_version("css/app.css"), app_js_version=static_asset_version("js/app.js"),
    ))
    response.cache_control.no_store = True
    return response


def shopping_projection(view):
    """Derive independent presentation layers from the viewer's current list.
    Never use a filtered page to resolve aliases, overrides or estimates.
    """
    from PushShoppingList.services import shopping_workspace as workspace
    items = load_items()
    names = shopping_items_only(items)
    state = load_item_state()
    if view == "amounts":
        return jsonify(groups=workspace.full_list_rows(items, state))
    if view == "edit":
        from PushShoppingList.services.recipe_ingredient_service import shopping_recipes
        _, quantities, sources, _, _ = shopping_row_quantities(
            items, state, shopping_recipes(recipe_url_rows()), 1, [], False)
        return jsonify(items={normalize(n): dict(quantity=quantities.get(normalize(n), ""),
                                                 sources=sources.get(normalize(n), [])) for n in names})

    settings = load_store_settings()
    if view == "index":
        return jsonify(**shopping_index(items, names, state, settings))
    if view == "prices":
        stores, enabled = settings["stores"], settings["enabled_stores"]
        mappings = purchase_mapping_lookup_for_items(names, state)
        # Use the existing personalized eligibility and pricing logic. Never
        # send the underlying retailer or rejected candidate records.
        from PushShoppingList.services.product_selection_service import shopping_price_choices
        choices = shopping_price_choices({m["purchase_group_key"] for m in mappings.values()})
        prices = {}
        for name in names:
            key = normalize(name)
            purchase = mappings.get(key, {}).get("purchase_group_key", key)
            if purchase not in choices or purchase in prices:
                continue
            context = dict(product_choices=choices, product_choice_key=purchase, item_key=key,
                           available_stores=stores, enabled_stores=enabled,
                           item_store_price_cells=store_price_cells_for_item,
                           store_price_item_label=name, selected_store_key=state.get(purchase, {}).get("store", ""))
            prices[purchase] = dict(grid=render_template("sections/item_store_price_grid.html", **context),
                                    product=render_template("sections/product_choice_line.html", **context))
        return jsonify(prices=prices)
    raise ValueError("Unknown shopping projection")


def shopping_index(items, names, state, settings):
    from PushShoppingList.services import shopping_workspace as workspace
    stores, enabled = settings["stores"], settings["enabled_stores"]
    mappings = purchase_mapping_lookup_for_items(names, state)
    rows = workspace.full_list_groups(items, state)
    members = {}
    for name in names:
        key = normalize(name)
        mapped = mappings.get(key, {})
        purchase = mapped.get("purchase_group_key", key)
        members[name] = dict(key=key, purchase=purchase, buy=mapped.get("purchasable_item", name),
                             group=mapped.get("purchase_group", name),
                             store=state.get(purchase, {}).get("store", "") or state.get(key, {}).get("store", ""),
                             manual=state.get(key, {}).get("manual_qty", ""))
    return dict(groups=rows, members=members,
                   stores=[dict(key=k, label=stores[k].get("label", k)) for k in enabled if k in stores])


@main_bp.route("/sections/recipe-view")
def recipe_view_section():
    view = request.args.get("view")
    if view in {"index", "amounts", "prices", "edit"}:
        if not (current_public_user() or is_guest_session()):
            abort(403)
        response = shopping_projection(view)
        response.cache_control.no_store = True
        return response
    if view in {"food-rules", "review-lines"}:
        if not (current_public_user() or is_guest_session()):
            abort(403)
        from PushShoppingList.services.meal_plan_shopping_service import current_shopping_quantity_sources
        names = shopping_items_only(load_items())
        rules, state, components = shopping_rules(), load_item_state(), {}
        current_shopping_quantity_sources(names, components_by_group=components)
        def markers(lines):
            return {normalize(name): _list_food_status(name, state, components, rules)["marker"]
                    for name in lines}

        if view == "review-lines":
            # Return the first warnings without waiting for the last aisle.
            # Keep the same account, food rules and planner snapshot throughout.
            from flask import stream_with_context
            def lines():
                for start in range(0, len(names), 64):
                    yield json.dumps(markers(names[start:start + 64])) + "\n"
                yield "null\n"  # distinguish completion from a truncated stream
            response = current_app.response_class(stream_with_context(lines()), mimetype="application/x-ndjson")
        else:
            response = jsonify(markers=markers(names))
        response.cache_control.no_store = True
        return response
    requested_page = request.args.get("page", "1")
    batch_only = request.args.get("batch", "").strip() == "1"

    return render_template(
        "sections/shopping_views.html",
        **shopping_views_context(
            recipe_page=requested_page,
            recipe_batch_only=batch_only,
        ),
    )


@main_bp.route("/sections/rules")
def rules_section():
    if "edit_person" in request.args:
        owner = active_user_id()
        if not owner or is_guest_session() or request.args.get("viewer_user_id") != owner:
            abort(403)
        pid = request.args["edit_person"]
        try:
            editor = food_editor_context(edit_person=pid)
        except ProfileError as error:
            abort(error.status)
        editor.update(edit_person=pid, viewer_user_id=owner, dietary_kinds=DIETARY_KINDS)
        editor["active_rules"] = list(editor["active_rules"])
        response = make_response(render_template(
            "personal_profile_rules.html", editor=editor, **editor, master_shortcuts=[],
            personal_rules_css_version=static_asset_version("css/personal-profile-rules.css"),
            app_css_version=static_asset_version("css/app.css"), **rules_asset_versions(),
        ))
        response.cache_control.no_store = True
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        return response
    return render_template(
        "sections/rules.html",
        **rules_context(),
    )


@main_bp.get("/pantry")
def pantry_page():
    user = current_public_user()
    if not user or is_guest_session():
        return redirect(url_for("main_bp.index", _anchor="aiPantrySection"))
    response = make_response(render_template(
        "sections/pantry_page.html", current_user=user, is_guest_demo=False,
        app_css_version=static_asset_version("css/app.css"), app_js_version=static_asset_version("js/app.js"),
    ))
    response.cache_control.no_store = True
    return response


def pantry_workspace_data(*, progressive=False):
    today = request_local_calendar_date()
    from PushShoppingList.services.pantry_selection import low_stock
    inventory = pantry_cleanup.maintain()
    # Return usable cards before evaluating the profile against every product.
    deferred = progressive and bool(inventory["items"])
    cards = pantry_cards(inventory, today, progressive=progressive, deferred=deferred)
    return {
        **pantry_cleanup.workspace(inventory), "review_pending": deferred,
        "low_stock": low_stock(inventory, today),
        "items": cards, "locations": pantry_storage_location_options_for_view(inventory=inventory),
        "sections": pantry_store_sections_for_view(), "today": today.isoformat(),
        "messages": session.pop("pantry_messages", []),
    }


def pantry_cards(inventory, today, *, progressive=True, deferred=False):
    rules = None if deferred else load_food_rules()
    items = pantry_items_for_view(today, include_receipts=False, inventory=inventory, summary=True)
    fields = (
        "id", "ingredient_name", "product_name", "quantity", "unit", "store_section", "category",
        "storage_location", "storage_location_label", "source", "source_receipt_id", "purchased_date", "store",
        "expiration_date", "expiration_date_type", "freeze_by_date", "frozen_best_by_date_label", "status", "confidence_label", "image_display_url",
        "image_srcset", "name_suggestion", "lifecycle_status", "opened_date", "frozen_date",
    )
    cards = []
    for item in items:
        card = {key: item.get(key) for key in fields}
        card["separate_batch"] = separate_pantry_batch(item)
        card["restriction"] = "Checking food rules…" if deferred else shopping_item_food_rule_status(item, rules)["marker"]
        if progressive:
            # Details, receipt lines and long labels are requested only when editing.
            card["lifecycle_status"] = {k: card["lifecycle_status"].get(k) for k in (
                "key", "urgency", "sort_key", "target_label", "target_date", "days_until", "detail")}
        cards.append(card)
    return cards


def pantry_workspace_tool(view):
    if view == "review-lines":
        if not current_public_user():
            abort(403)
        from flask import stream_with_context
        inventory = load_pantry_inventory()
        if request.args.get("revision") != inventory.revision:
            return jsonify(error="Inventory changed. Refresh to recheck."), 409
        rules = load_food_rules()
        from PushShoppingList.services.pantry_service import pantry_store_section_sort_key
        items = sorted(inventory["items"], key=pantry_store_section_sort_key)

        def checks():
            for start in range(0, len(items), 48):
                batch = items[start:start + 48]
                yield json.dumps({item["id"]: shopping_item_food_rule_status(item, rules)["marker"]
                                  for item in batch}) + "\n"
            yield "null\n"  # A dropped connection is not a successful review.

        return current_app.response_class(stream_with_context(checks()), mimetype="application/x-ndjson")
    if view == "food-rules":
        # A cross-tab recheck must neither run inventory maintenance nor
        # consume the messages belonging to an open pantry editor.
        rules = load_food_rules()
        return jsonify(markers={item["id"]: shopping_item_food_rule_status(item, rules)["marker"]
                                for item in load_pantry_inventory()["items"]})
    if view in ("workspace", "items"):
        data = pantry_workspace_data(progressive=view == "workspace" or request.args.get("progressive") == "1")
        if view == "items":
            return jsonify(data)
        return render_template("sections/pantry_workspace.html", inventory=data)
    if view == "item":
        _, item = find_pantry_item(load_pantry_inventory(), request.args.get("id", ""))
        if not item:
            return jsonify(error="Item no longer available."), 404
        return jsonify(item={**item, "source_receipt": pantry_item_source_receipt(item)})
    if view == "receipts":
        locations = pantry_storage_location_options_for_view()
        reference = session.get("pantry_receipt_review", {})
        requested = request.args.get("id")
        if requested and requested != reference.get("receipt_id"):
            reference = {"receipt_id": requested}
        review = receipt_review(reference)
        if requested and not review:
            return jsonify(error="This review is no longer available."), 404
        catalog = pantry_receipts.stores()
        history = [receipt_summary(record, catalog) for record in receipt_history_for_view(limit=None)]
        return render_template(
            "sections/ai_pantry.html", pantry_tool=view,
            pantry_storage_locations=locations, pantry_storage_location_values=[loc["value"] for loc in locations],
            pantry_receipt_review=review, pantry_receipt_history=history,
            receipt_stores=catalog, receipt_currencies=pantry_receipts.CURRENCIES,
            receipt_extensions=pantry_receipts.EXTENSIONS, receipt_limit=pantry_receipts.FILE_LIMIT,
            receipt_photo_limit=pantry_receipts.PHOTO_LIMIT, receipt_batch_limit=pantry_receipts.BATCH_LIMIT,
            receipt_text_limit=pantry_receipts.TEXT_LIMIT,
        )
    if view == "feeling":
        titles = [row["name"] for row in recipe_url_rows() if row.get("name")][:12]
        return render_template("sections/ai_pantry.html", pantry_tool=view, pantry_titles=titles)
    if view in ("cook", "soon", "missing"):
        items = pantry_items_for_view(request_local_calendar_date(), include_receipts=False)
        available = [item for item in items if item["status"] != "used"
                     and item["lifecycle_status"]["urgency"] != "expired" and item["quantity"] > 0]
        recipes = recipe_view_rows(recipe_url_rows(), food_rules=load_food_rules(),
                                   image_variants=("thumb",), include_detail_images=False)
        matches = [match for match in pantry_recipe_matches_for_view(recipes, available)
                   if match["total_count"] > 0]
        if view == "soon":
            soon = pantry_use_soon_items_for_view(len(available), available)
            matches = [m for m in matches if match_recipe_to_pantry(m["recipe"], soon)["matched_count"]]
        return render_template("sections/ai_pantry.html", pantry_tool=view, pantry_recipe_matches=matches)
    return jsonify(error="Unknown pantry view."), 404


@main_bp.route("/sections/pantry")
def pantry_section():
    if is_guest_session():
        return render_template(
            "sections/guest_ai_pantry.html",
            ai_pantry_account_panel=True,
        )

    if request.args.get("view"):
        response = current_app.make_response(pantry_workspace_tool(request.args["view"]))
        response.cache_control.no_store = True
        return response
    return render_template(
        "sections/ai_pantry.html",
        **pantry_context(),
        ai_pantry_account_panel=True,
    )


@main_bp.route("/sections/store-options")
def store_options_section():
    return render_template(
        "sections/store_options.html",
        **store_options_context(),
    )


@main_bp.post("/clear")
@main_bp.post("/save")
def retired_shopping_form():
    return jsonify(ok=False, error="Reopen your shopping list and choose Edit list."), 410


@main_bp.route("/api/cookbooks", methods=["POST"])
def create_cookbook_route():
    try:
        if request.form.get("restaurant_id"):
            require_cookbook_viewer()
            rid = request.form["restaurant_id"]
            with cookbook_banners.active_restaurant(rid):
                cookbook = create_cookbook(request.form.get("name", ""), restaurant_id=rid)
        elif request.form.get("reuse_existing") == "1":
            cookbook = find_or_create_cookbook(request.form.get("name", ""))
        else:
            cookbook = create_cookbook(request.form.get("name", ""))
    except ValueError as err:
        return jsonify({"ok": False, "error": str(err)}), 400

    return jsonify({
        "ok": True,
        "cookbook": {
            "id": cookbook.get("id", ""),
            "name": cookbook.get("name", ""),
        },
    })


@main_bp.route("/api/cookbooks/<cookbook_id>", methods=["DELETE"])
def delete_cookbook_route(cookbook_id):
    try:
        delete_cookbook(cookbook_id)
    except ValueError as err:
        status = 400 if "cannot be deleted" in str(err).lower() else 404
        return jsonify({"ok": False, "error": str(err)}), status

    return jsonify({"ok": True})


def generated_pdf_cleanup_warnings(recipe_urls):
    warnings = []
    for recipe_url in recipe_urls or []:
        cleanup = delete_generated_recipe_pdf_for_recipe_deletion(recipe_url)
        if cleanup.get("ok"):
            continue
        warnings.append(
            cleanup.get("error")
            or f"The generated PDF for {recipe_url} could not be fully removed."
        )
    return warnings


@main_bp.route("/api/cookbooks/<cookbook_id>/purge", methods=["DELETE"])
def purge_cookbook_route(cookbook_id):
    cleanup_warnings = []
    try:
        recipe_urls = delete_cookbook_and_purge_recipe_urls(cookbook_id)
        for recipe_url in recipe_urls:
            remove_recipe_and_unused_ingredients(recipe_url)
            remove_recipe_url(recipe_url)
        discard_purged(recipe_urls)
        cleanup_warnings = generated_pdf_cleanup_warnings(recipe_urls)
    except ValueError as err:
        status = 400 if "cannot be purged" in str(err).lower() else 404
        return jsonify({"ok": False, "error": str(err)}), status
    except Exception as exc:
        return jsonify({
            "ok": False,
            "error": str(exc) or "Unable to purge cookbook.",
        }), 500

    response = {
        "ok": True,
        "purged_recipe_count": len(recipe_urls),
    }
    if cleanup_warnings:
        response["warnings"] = cleanup_warnings
    return jsonify(response)


@main_bp.route("/api/cookbooks/<cookbook_id>/purge_recipes", methods=["POST"])
def purge_cookbook_recipes_route(cookbook_id):
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        data = {}

    confirmation = data.get("confirm_purge_recipes") or request.form.get("confirm_purge_recipes", "")
    if str(confirmation or "").strip().upper() != "PURGE":
        return jsonify({
            "ok": False,
            "error": "Type PURGE to confirm purging cookbook recipes.",
        }), 400

    cleanup_warnings = []
    try:
        cookbook = find_cookbook(load_cookbooks(), cookbook_id)
        unclassified_purge = is_unclassified_cookbook(cookbook)
        if unclassified_purge:
            recipe_urls = purge_unclassified_cookbook_recipe_urls(cookbook_id)
        else:
            recipe_urls = purge_cookbook_recipe_urls(cookbook_id)
            for recipe_url in recipe_urls:
                remove_recipe_and_unused_ingredients(recipe_url)
                remove_recipe_url(recipe_url)
            discard_purged(recipe_urls)
            cleanup_warnings = generated_pdf_cleanup_warnings(recipe_urls)
    except ValueError as err:
        status = 400 if "unclassified" in str(err).lower() else 404
        return jsonify({"ok": False, "error": str(err)}), status
    except Exception as exc:
        return jsonify({
            "ok": False,
            "error": str(exc) or "Unable to purge cookbook recipes.",
        }), 500

    response = {
        "ok": True,
        "purged_recipe_count": len(recipe_urls),
    }
    if cleanup_warnings:
        response["warnings"] = cleanup_warnings
    return jsonify(response)


def selected_cookbook_recipe_urls_from_request():
    data = request.get_json(silent=True) or {}
    requested_urls = []

    if isinstance(data, dict):
        for key in ("recipe_urls", "urls", "selected_recipe_urls"):
            value = data.get(key)

            if isinstance(value, list):
                requested_urls.extend(value)
            elif value:
                requested_urls.append(value)

    for key in ("recipe_urls", "urls", "selected_recipe_urls"):
        requested_urls.extend(request.form.getlist(key))

    return [
        str(url or "").strip()
        for url in requested_urls
        if str(url or "").strip()
    ]


@main_bp.route("/api/cookbooks/<cookbook_id>/remove_selected_recipes", methods=["POST"])
def remove_selected_cookbook_recipes_route(cookbook_id):
    try:
        removed_urls = remove_recipes_from_cookbook(
            cookbook_id,
            selected_cookbook_recipe_urls_from_request(),
        )
    except ValueError as err:
        return jsonify({"ok": False, "error": str(err)}), 400

    return jsonify({
        "ok": True,
        "removed_recipe_count": len(removed_urls),
    })


@main_bp.route("/api/cookbooks/<cookbook_id>/purge_selected_recipes", methods=["POST"])
def purge_selected_cookbook_recipes_route(cookbook_id):
    cleanup_warnings = []
    try:
        recipe_urls = purge_selected_cookbook_recipe_urls(
            cookbook_id,
            selected_cookbook_recipe_urls_from_request(),
        )
        for recipe_url in recipe_urls:
            remove_recipe_and_unused_ingredients(recipe_url)
            remove_recipe_url(recipe_url)
        discard_purged(recipe_urls)
        cleanup_warnings = generated_pdf_cleanup_warnings(recipe_urls)
    except ValueError as err:
        return jsonify({"ok": False, "error": str(err)}), 400
    except Exception as exc:
        return jsonify({
            "ok": False,
            "error": str(exc) or "Unable to purge selected cookbook recipes.",
        }), 500

    response = {
        "ok": True,
        "purged_recipe_count": len(recipe_urls),
    }
    if cleanup_warnings:
        response["warnings"] = cleanup_warnings
    return jsonify(response)


@main_bp.route("/api/cookbooks/<cookbook_id>/rename", methods=["POST"])
def rename_cookbook_route(cookbook_id):
    try:
        name = request.form.get("name", "")
        if "restaurant_id" in request.form:
            require_cookbook_viewer()
            rid = request.form["restaurant_id"]
            with cookbook_banners.active_restaurant(rid or None):
                rename_cookbook(cookbook_id, name, restaurant_id=rid, previous_id=request.form.get("previous_id"))
        else:
            rename_cookbook(cookbook_id, name)
    except ValueError as err:
        return jsonify({"ok": False, "error": str(err)}), 400

    return jsonify({"ok": True})


@main_bp.route("/api/cookbooks/reorder", methods=["POST"])
def reorder_cookbooks_route():
    data = request.get_json(silent=True) or {}
    cookbook_ids = data.get("cookbook_ids") if isinstance(data.get("cookbook_ids"), list) else []

    if not cookbook_ids:
        return jsonify({
            "ok": False,
            "error": "Cookbook order is required.",
        }), 400

    try:
        cookbooks = reorder_cookbooks(cookbook_ids)
    except ValueError as err:
        return jsonify({"ok": False, "error": str(err)}), 400

    return jsonify({
        "ok": True,
        "cookbook_ids": [
            cookbook.get("id", "")
            for cookbook in cookbooks
            if cookbook.get("id")
        ],
    })


@main_bp.route("/api/cookbooks/move_recipes", methods=["POST"])
def move_cookbook_recipes_route():
    source_id = request.form.get("source_cookbook_id", "")
    menu_key = request.form.get("source_menu_key")
    viewer = (current_public_user() or {}).get("user_id") or ""
    if menu_key is not None and (not menu_key or source_id or request.form.get("viewer_user_id") != viewer):
        abort(403)
    search = "search_session" in request.form
    if search and (source_id or menu_key is not None or request.form.get("viewer_user_id") != viewer
                   or request.form["search_session"] != search_selection_session()):
        abort(403)
    try:
        move_recipes_to_cookbook(
            request.form.get("cookbook_id", ""),
            request.form.getlist("recipe_urls"),
            None if source_id or menu_key or search else recipe_view_rows(recipe_url_rows()),
            overwrite_existing=not (menu_key or search) and request.form.get("overwrite_existing") == "1",
            search_selection=(viewer, request.form.getlist("search_source")) if search else None,
            menu_selection=(menu_key, viewer) if menu_key else None,
            source_cookbook_id=source_id,
            insert_before_recipe_url=request.form.get("insert_before_recipe_url", ""),
            insert_after_recipe_url=request.form.get("insert_after_recipe_url", ""),
        )
    except CookbookRecipeConflict as err:
        return jsonify({
            "ok": False,
            "error": str(err),
            "conflict": "cookbook_recipe_exists",
            "conflicts": err.conflicts,
        })
    except ValueError as err:
        return jsonify({"ok": False, "error": str(err)}), 400

    return jsonify({"ok": True})


@main_bp.route("/api/cookbooks/remove_recipe", methods=["POST"])
def remove_cookbook_recipe_route():
    try:
        remove_recipe_from_cookbook(
            request.form.get("cookbook_id", ""),
            request.form.get("recipe_url", ""),
        )
    except ValueError as err:
        return jsonify({"ok": False, "error": str(err)}), 400

    return jsonify({"ok": True})


@main_bp.route("/api/cookbooks/<cookbook_id>/recipe_categories", methods=["POST"])
def update_cookbook_recipe_categories_route(cookbook_id):
    categories = {
        "meal_type": request.form.get("meal_type", ""),
        "cuisine": request.form.get("cuisine", ""),
        "main_ingredient": request.form.get("main_ingredient", ""),
        "cooking_method": request.form.get("cooking_method", ""),
        "occasion": request.form.get("occasion", ""),
        "dietary_preference": request.form.get("dietary_preference", ""),
        "prep_time_group": request.form.get("prep_time_group", ""),
        "custom_categories": request.form.get("custom_categories", ""),
    }
    if "menu_section" in request.form:
        categories["menu_section"] = request.form.get("menu_section", "")

    category_sources = {}
    category_sources_json = request.form.get("category_sources", "")
    if category_sources_json:
        try:
            parsed_sources = json.loads(category_sources_json)
            if isinstance(parsed_sources, dict):
                category_sources = parsed_sources
        except (TypeError, ValueError):
            category_sources = {}

    try:
        update_cookbook_recipe_categories(
            cookbook_id,
            request.form.get("recipe_url", ""),
            categories,
            confirm_overwrite=request.form.get("confirm_overwrite") == "1",
            category_sources=category_sources,
        )
    except CookbookCategoryOverwriteConflict as err:
        return jsonify({
            "ok": False,
            "error": str(err),
            "conflict": "cookbook_category_overwrite",
            "recipe_name": err.recipe_name,
        }), 409
    except ValueError as err:
        return jsonify({"ok": False, "error": str(err)}), 400

    return jsonify({"ok": True})


@main_bp.route("/api/cookbooks/<cookbook_id>/menu_sections/reorder", methods=["POST"])
def reorder_cookbook_menu_section_route(cookbook_id):
    try:
        section_order = reorder_cookbook_menu_section(
            cookbook_id,
            request.form.get("menu_section", ""),
            request.form.get("direction", ""),
        )
    except ValueError as err:
        return jsonify({"ok": False, "error": str(err)}), 400

    return jsonify({
        "ok": True,
        "menu_section_order": section_order,
    })


@main_bp.route("/api/cookbooks/<cookbook_id>/infer_missing_details", methods=["POST"])
def infer_cookbook_missing_details_route(cookbook_id):
    data = request.get_json(silent=True) or {}
    overwrite_ai_fields = False
    preview_only = False
    if isinstance(data, dict):
        overwrite_ai_fields = bool(data.get("overwrite_ai_fields"))
        preview_only = bool(data.get("preview_only"))
    if request.form:
        overwrite_ai_fields = overwrite_ai_fields or request.form.get("overwrite_ai_fields") == "1"
        preview_only = preview_only or request.form.get("preview_only") == "1"

    try:
        result = infer_missing_details_for_cookbook(
            cookbook_id,
            overwrite_ai_fields=overwrite_ai_fields,
            preview_only=preview_only,
        )
    except ValueError as err:
        return jsonify({"ok": False, "error": str(err)}), 404

    return jsonify({
        **result,
        "openai_usage_dashboard": openai_usage_dashboard_for_user(current_public_user()),
    }), 200 if result.get("ok") else 400


@main_bp.route("/api/recipes/reapply_food_rules", methods=["POST"])
def reapply_recipe_food_rules_route():
    data = request.get_json(silent=True) or {}
    recipe_url = ""
    if isinstance(data, dict):
        recipe_url = str(
            data.get("recipe_url")
            or data.get("url")
            or data.get("source_url")
            or ""
        ).strip()
    recipe_url = recipe_url or str(request.form.get("recipe_url") or request.form.get("url") or "").strip()

    result = apply_food_rules_to_saved_recipe(recipe_url)
    status = 200 if result.get("ok") else (404 if "not found" in str(result.get("error", "")).lower() else 400)
    return jsonify(result), status


def summarize_food_rule_reapply_results(results, scope_label):
    checked_results = [result for result in results if result.get("ok")]
    skipped_results = [result for result in results if not result.get("ok")]
    flagged_recipe_count = sum(1 for result in checked_results if result.get("needs_review"))
    flagged_ingredient_count = sum(int(result.get("flagged_ingredients") or 0) for result in checked_results)
    checked_ingredient_count = sum(int(result.get("checked_ingredients") or 0) for result in checked_results)
    summary_message = (
        f"Food rules reapplied to {len(checked_results)} recipe"
        f"{'' if len(checked_results) == 1 else 's'} in {scope_label}. "
        f"{flagged_ingredient_count} ingredient"
        f"{'' if flagged_ingredient_count == 1 else 's'} need review."
    )
    if skipped_results:
        summary_message += (
            f" {len(skipped_results)} recipe"
            f"{'' if len(skipped_results) == 1 else 's'} skipped."
        )

    return {
        "recipe_count": len(results),
        "checked_recipe_count": len(checked_results),
        "skipped_recipe_count": len(skipped_results),
        "flagged_recipe_count": flagged_recipe_count,
        "checked_ingredient_count": checked_ingredient_count,
        "flagged_ingredient_count": flagged_ingredient_count,
        "summary_message": summary_message,
        "results": results,
    }


@main_bp.post("/api/recipes/food_review_scope")
def food_review_scope():
    """Estimate work without triggering generation or editing recipes."""
    from PushShoppingList.services import ingredient_assessments as knowledge
    body = request.get_json(silent=True)
    if not knowledge.snapshot() or not isinstance(body, dict):
        return jsonify(error="Sign in to assess recipes."), 401
    scope = body.get("scope")
    if scope == "cookbook":
        book = cookbook_for_food_rule_apply(str(body.get("id", "")))
        if not book:
            return jsonify(error="Cookbook unavailable."), 404
        rows = book.get("recipes", [])
    elif scope == "current":
        rows = recipe_url_rows()
    else:
        rows = body.get("urls", [])
        if not isinstance(rows, list) or not all(isinstance(u, str) for u in rows) or len(rows) > 1000:
            return jsonify(error="Choose up to 1000 saved recipes."), 400
    urls = list(dict.fromkeys(row.get("url") if isinstance(row, dict) else row for row in rows))
    rules = load_food_rules()
    if scope == "selected" and body.get("apply") is True:
        results = [apply_food_rules_to_saved_recipe(url, rules) for url in urls if url]
        return jsonify(ok=True, **summarize_food_rule_reapply_results(results, "Selected recipes"))
    items = (item for url in urls if url for item in (load_saved_recipe_output(url) or {}).get("ingredients", []))
    return jsonify(ok=True, assessment=knowledge.report(items, rules))


@main_bp.route("/api/recipes/current/reapply_food_rules", methods=["POST"])
def reapply_current_recipes_food_rules_route():
    food_rules = load_food_rules()
    seen_recipe_keys = set()
    results = []

    for recipe in recipe_url_rows():
        recipe_url = str(recipe.get("url") if isinstance(recipe, dict) else "").strip()
        recipe_key = normalize_recipe_url_key(recipe_url)

        if not recipe_url or not recipe_key or recipe_key in seen_recipe_keys:
            continue

        seen_recipe_keys.add(recipe_key)
        results.append(apply_food_rules_to_saved_recipe(recipe_url, food_rules=food_rules))

    return jsonify({
        "ok": True,
        "scope": "current_recipes",
        **summarize_food_rule_reapply_results(results, "Current Recipes"),
    })


@main_bp.route("/api/cookbooks/<cookbook_id>/reapply_food_rules", methods=["POST"])
def reapply_cookbook_food_rules_route(cookbook_id):
    cookbook = cookbook_for_food_rule_apply(cookbook_id)
    if not cookbook:
        return jsonify({"ok": False, "error": "Cookbook was not found."}), 404

    food_rules = load_food_rules()
    seen_recipe_keys = set()
    results = []

    for recipe in cookbook.get("recipes", []) or []:
        recipe_url = str(recipe.get("url") if isinstance(recipe, dict) else "").strip()
        recipe_key = normalize_recipe_url_key(recipe_url)

        if not recipe_url or not recipe_key or recipe_key in seen_recipe_keys:
            continue

        seen_recipe_keys.add(recipe_key)
        results.append(apply_food_rules_to_saved_recipe(recipe_url, food_rules=food_rules))

    cookbook_name = cookbook.get("name") or "this cookbook"

    return jsonify({
        "ok": True,
        "cookbook_id": cookbook_id,
        "cookbook_name": cookbook_name,
        **summarize_food_rule_reapply_results(results, cookbook_name),
    })


@main_bp.route("/api/cookbooks/restore_recipes", methods=["POST"])
def restore_cookbook_recipes_route():
    raw_selections = request.form.get("option_selections") or ""
    try:
        option_selections = json.loads(raw_selections) if raw_selections else {}
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Ingredient option selections are invalid."}), 400
    try:
        result = restore_cookbook_recipes_to_log(
            request.form.getlist("recipe_urls"),
            option_selections=option_selections,
        )
    except IngredientOptionSelectionRequired as err:
        return jsonify({
            "ok": False,
            "selection_required": True,
            "error": str(err),
            "requirements": err.requirements,
        }), 409
    except ValueError as err:
        return jsonify({"ok": False, "error": str(err)}), 400

    return jsonify({"ok": True, **result})


def restore_cookbook_recipes_to_log(recipe_urls, option_selections=None):
    recipes = cookbook_recipes_for_urls(recipe_urls)
    urls = []
    ingredients_by_recipe = {}
    selected_options_by_recipe = {}
    shopping_sources = {}
    all_ingredients = []
    unresolved_requirements = []
    option_selections = option_selections if isinstance(option_selections, dict) else {}

    for recipe in recipes:
        url = recipe.get("url")

        if not url:
            continue

        recipe_data = load_recipe_output(url)
        if isinstance(recipe_data, dict) and recipe_data.get("ingredients"):
            recipe_selections = option_selections.get(url)
            if not isinstance(recipe_selections, dict) and len(recipes) == 1:
                recipe_selections = option_selections
            resolution = resolve_ingredient_requirements(
                recipe_data,
                recipe_selections,
                for_shopping=True,
            )
            if resolution["unresolved_requirements"]:
                for requirement in resolution["unresolved_requirements"]:
                    requirement["recipe_url"] = url
                    requirement["recipe_name"] = recipe.get("name") or "Recipe"
                    unresolved_requirements.append(requirement)
                continue
            ingredients = [
                shopping_item_name(item)
                for item in resolution["items"]
                if shopping_item_name(item)
            ]
            from PushShoppingList.services.shopping_provenance import capture
            shopping_sources[url] = capture(recipe_data, resolution["items"])
            selected_options_by_recipe[url] = resolution["selected_options"]
        else:
            ingredients = recipe_ingredients_for_record(recipe)

        urls.append(url)
        ingredients_by_recipe[url] = ingredients
        all_ingredients.extend(ingredients)

    if unresolved_requirements:
        raise IngredientOptionSelectionRequired(unresolved_requirements)

    if not urls:
        raise ValueError("Selected cookbook recipes were not found.")

    if not all_ingredients:
        raise ValueError("No ingredients were found for the selected cookbook recipes.")

    add_items(all_ingredients)
    for url, selections in selected_options_by_recipe.items():
        save_recipe_option_selections(url, selections)

    for recipe in recipes:
        url = recipe.get("url")

        if not url:
            continue

        if url in shopping_sources:
            recipe = dict(recipe, shopping_source=shopping_sources[url])
        save_ingredients_for_recipe(url, ingredients_by_recipe.get(url, []), recipe, add_to_cart=True)
        save_recipe_url_name(url, recipe.get("name", ""))
        save_recipe_url_quantity(url, recipe.get("quantity", 1))

    add_recipe_urls(urls)
    sort_ingredients()

    return {
        "restored_count": len(urls),
        "ingredient_count": len(all_ingredients),
    }


@main_bp.route("/sort", methods=["POST"])
def sort_list():
    sort_ingredients()

    return redirect("/")


@main_bp.route("/save_home_address", methods=["POST"])
def save_home_address_route():
    action = request.form.get("action")
    if action in ("save", "edit"):
        if not any(request.form.get("address_" + key, "").strip() for key in ("street", "city", "zip", "county", "state")):
            return jsonify(ok=False, error="Enter a street, city, region or postal code."), 400
        if action == "edit":
            result = update_home_address_history_entry(request.form.get("entry_id"), address_from_form(request.form))
            if not result["ok"]:
                return jsonify(result), 409 if result.get("conflict") else 404
            return jsonify(result)

    if action == "run_find_nearest" and request.form.get("use_saved_address") == "1":
        # Store searches must never submit an uncommitted Settings draft.
        saved_address = load_home_address()
    elif action == "use":
        saved_address = use_saved_home_address(request.form.get("entry_id"))
        if saved_address is None:
            return jsonify(ok=False, error="Saved address was not found."), 404
    else:
        saved_address = save_home_address(request.form)
    nearest_store_results = None

    if action == "run_find_nearest":
        nearest_store_results = resolve_nearest_stores_for_home_address(
            saved_address,
            search_radius_miles=request.form.get("store_search_radius_miles"),
        )

    if (
        request.headers.get("X-Requested-With") == "fetch"
        or request.form.get("ajax") == "1"
    ):
        response = {
            "ok": True,
            "home_address": saved_address,
            "home_address_history": load_home_address_history(),
        }
        if nearest_store_results is not None:
            response["nearest_store_results"] = nearest_store_results
            if nearest_store_results.get("error"):
                response["warning"] = nearest_store_results.get("error")
        return jsonify(response)

    return redirect("/#storeOptionsSection" if nearest_store_results is not None else "/#home-address-section")


@main_bp.route("/api/home_address_history/<entry_id>/label", methods=["POST"])
def update_home_address_history_label_route(entry_id):
    data = request.get_json(silent=True) or {}
    label = data.get("label") if "label" in data else request.form.get("label", "")
    result = update_home_address_history_label(entry_id, label)
    status = 200 if result.get("ok") else 404

    return jsonify(result), status


@main_bp.route("/api/home_address_history/<entry_id>/delete", methods=["POST"])
def delete_home_address_history_entry_route(entry_id):
    result = delete_home_address_history_entry(entry_id)
    status = 200 if result.get("ok") else 404

    return jsonify(result), status


@main_bp.route("/api/reverse_geocode", methods=["POST"])
def reverse_geocode_route():
    data = request.get_json(silent=True) or {}

    try:
        latitude = float(data.get("latitude"))
        longitude = float(data.get("longitude"))
    except (TypeError, ValueError):
        return jsonify({
            "ok": False,
            "error": "Latitude and longitude are required.",
        }), 400

    if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        return jsonify({
            "ok": False,
            "error": "Latitude or longitude is out of range.",
        }), 400

    try:
        result = reverse_geocode_coordinates(latitude, longitude)
    except Exception as exc:
        return jsonify({
            "ok": False,
            "error": f"Unable to look up address for this location: {exc}",
        }), 502

    return jsonify({
        "ok": True,
        "address": result["address"],
        "display_name": result["display_name"],
    })


@main_bp.route("/api/address_options", methods=["POST"])
def address_options_route():
    data = request.get_json(silent=True) or {}
    query = build_address_options_query(data)

    if not query:
        return jsonify({
            "ok": False,
            "error": "Enter at least part of an address before searching.",
        }), 400

    try:
        response = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={
                "format": "jsonv2",
                "q": query,
                "addressdetails": 1,
                "countrycodes": "us",
                "limit": 8,
            },
            headers={
                "User-Agent": "PushShoppingList/1.0 local address lookup",
            },
            timeout=(5, 12),
        )
        response.raise_for_status()
        payload = response.json()
    except Exception as exc:
        return jsonify({
            "ok": False,
            "error": f"Unable to search address options: {exc}",
        }), 502

    return jsonify({
        "ok": True,
        "query": query,
        "options": normalize_address_options(payload if isinstance(payload, list) else []),
    })


@main_bp.route("/api/complete_address", methods=["POST"])
def complete_address_route():
    data = request.get_json(silent=True) or {}
    candidate_address = normalize_address_form_fields(data.get("address") or {})
    current_address = normalize_address_form_fields(data.get("current_address") or {})
    display_name = str(data.get("display_name") or "").strip()
    completed_address = complete_address_fields_locally(
        candidate_address,
        current_address,
        display_name,
    )
    completion_source = "local"

    if os.getenv("OPENAI_API_KEY") and address_needs_completion(completed_address):
        openai_address = complete_address_fields_with_openai(
            candidate_address,
            current_address,
            display_name,
        )

        if openai_address:
            completed_address = merge_completed_address_fields(
                openai_address,
                completed_address,
            )
            completion_source = "openai"

    return jsonify({
        "ok": True,
        "address": completed_address,
        "source": completion_source,
        "openai_usage_dashboard": openai_usage_dashboard_for_user(current_public_user()),
    })


def reverse_geocode_coordinates(latitude, longitude):
    response = requests.get(
        "https://nominatim.openstreetmap.org/reverse",
        params={
            "format": "jsonv2",
            "lat": latitude,
            "lon": longitude,
            "addressdetails": 1,
        },
        headers={
            "User-Agent": "PushShoppingList/1.0 local address lookup",
        },
        timeout=(5, 12),
    )
    response.raise_for_status()
    payload = response.json()
    address = payload.get("address") if isinstance(payload, dict) else {}

    return {
        "address": reverse_geocode_address_fields(address or {}),
        "display_name": payload.get("display_name", "") if isinstance(payload, dict) else "",
    }


def build_address_options_query(data):
    query = str(data.get("query", "") or "").strip()

    if query:
        return query

    street = str(data.get("street") or data.get("address_street") or "").strip()
    city = str(data.get("city") or data.get("address_city") or "").strip()
    state = str(data.get("state") or data.get("address_state") or "").strip()
    zip_code = str(data.get("zip") or data.get("address_zip") or "").strip()

    return ", ".join(part for part in [street, city, state, zip_code] if part)


def normalize_address_options(results):
    options = []
    seen = set()

    for result in results:
        if not isinstance(result, dict):
            continue

        display_name = str(result.get("display_name") or "").strip()
        key = normalize(display_name)

        if not display_name or key in seen:
            continue

        seen.add(key)
        address = result.get("address") if isinstance(result.get("address"), dict) else {}
        options.append({
            "display_name": display_name,
            "address": reverse_geocode_address_fields(address),
            "latitude": result.get("lat"),
            "longitude": result.get("lon"),
        })

    return options


def normalize_address_form_fields(data):
    if not isinstance(data, dict):
        data = {}

    return {
        "street": address_field_value(
            data,
            "street",
            "address_street",
            "street_address",
            "streetaddress",
            "line1",
            "address1",
        ),
        "apartment": address_field_value(
            data,
            "apartment",
            "address_apartment",
            "unit",
            "line2",
            "address2",
        ),
        "city": address_field_value(data, "city", "address_city"),
        "county": address_field_value(data, "county", "address_county"),
        "state": abbreviate_us_state(address_field_value(data, "state", "address_state")),
        "zip": address_field_value(
            data,
            "zip",
            "address_zip",
            "zip_code",
            "zipcode",
            "postal_code",
            "postcode",
        ),
        "country": address_field_value(data, "country", "address_country"),
    }


def address_field_value(data, *keys):
    lower_data = {
        str(key).lower(): value
        for key, value in data.items()
    }

    for key in keys:
        value = data.get(key)

        if value in (None, ""):
            value = lower_data.get(key.lower())

        value = str(value or "").strip()

        if value:
            return value

    return ""


def complete_address_fields_locally(candidate_address, current_address, display_name):
    parsed_address = parse_display_name_address(display_name)

    return {
        "street": best_street_value(
            candidate_address.get("street"),
            parsed_address.get("street"),
            current_address.get("street"),
        ),
        "apartment": first_address_value_from_dicts(
            [candidate_address, current_address, parsed_address],
            "apartment",
        ),
        "city": first_address_value_from_dicts(
            [candidate_address, parsed_address, current_address],
            "city",
        ),
        "county": first_address_value_from_dicts(
            [candidate_address, parsed_address, current_address],
            "county",
        ),
        "state": abbreviate_us_state(first_address_value_from_dicts(
            [candidate_address, parsed_address, current_address],
            "state",
        )),
        "zip": first_address_value_from_dicts(
            [candidate_address, parsed_address, current_address],
            "zip",
        ).split("-")[0],
        "country": first_address_value_from_dicts(
            [candidate_address, parsed_address, current_address],
            "country",
        ),
    }


def parse_display_name_address(display_name):
    parts = [
        part.strip()
        for part in str(display_name or "").split(",")
        if part.strip()
    ]
    parsed = {
        "street": "",
        "apartment": "",
        "city": "",
        "county": "",
        "state": "",
        "zip": "",
        "country": "",
    }

    for part in parts:
        zip_match = re.search(r"\b\d{5}(?:-\d{4})?\b", part)
        if zip_match and not parsed["zip"]:
            parsed["zip"] = zip_match.group(0).split("-")[0]

        state_text = re.sub(r"\b\d{5}(?:-\d{4})?\b", "", part).strip(" ,")
        state = abbreviate_us_state(state_text)
        if state != part or re.fullmatch(r"[A-Z]{2}", state):
            parsed["state"] = parsed["state"] or state

    if parts:
        parsed["street"] = parts[0]

    for part in parts[1:]:
        lowered = part.lower()

        if lowered in {"united states", "usa", "us"}:
            parsed["country"] = parsed["country"] or part
            continue

        if lowered.endswith(" county"):
            parsed["county"] = parsed["county"] or part
            continue

        if parsed["zip"] and parsed["zip"] in part:
            continue

        if parsed["state"] and part.upper() == parsed["state"]:
            continue

        if abbreviate_us_state(part) == parsed["state"]:
            continue

        parsed["city"] = parsed["city"] or part

    return parsed


def first_address_value_from_dicts(dicts, key):
    for data in dicts:
        value = str((data or {}).get(key, "") or "").strip()

        if value:
            return value

    return ""


def best_street_value(*values):
    cleaned_values = [
        str(value or "").strip()
        for value in values
        if str(value or "").strip()
    ]

    if not cleaned_values:
        return ""

    return max(cleaned_values, key=street_value_score)


def street_value_score(value):
    value = str(value or "")
    return (
        100 if re.search(r"\d", value) else 0,
        len(value.split()),
        len(value),
    )


def address_needs_completion(address):
    street = str(address.get("street") or "")

    return (
        not street
        or not re.search(r"\d", street)
        or not address.get("city")
        or not address.get("state")
        or not address.get("zip")
    )


def complete_address_fields_with_openai(candidate_address, current_address, display_name):
    global address_openai_client

    if address_openai_client is None:
        address_openai_client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"), timeout=20)

    prompt = f"""
Extract the most complete US mailing address fields from the data below.

Rules:
- Return only JSON.
- Use only information present in the candidate, display text, or current form fields.
- Do not invent a house number.
- Preserve the current apartment/unit when the candidate does not include one.
- Prefer a full street address with house number over a road-only value.
- Use a two-letter US state abbreviation when possible.
- Unknown fields should be empty strings.

Candidate address fields:
{json.dumps(candidate_address, ensure_ascii=False)}

Candidate display text:
{display_name}

Current form fields:
{json.dumps(current_address, ensure_ascii=False)}

Output shape:
{{
  "street": "",
  "apartment": "",
  "city": "",
  "county": "",
  "state": "",
  "zip": "",
  "country": ""
}}
"""

    address_model = os.getenv("OPENAI_ADDRESS_MODEL", "gpt-4o-mini")

    try:
        messages = [
            {
                "role": "system",
                "content": "You extract structured US mailing address fields and return only JSON.",
            },
            {
                "role": "user",
                "content": prompt,
            },
        ]
        request_payload = {
            "model": address_model,
            "messages": messages,
            "response_format": {"type": "json_object"},
        }
        if supports_custom_temperature(address_model):
            request_payload["temperature"] = 0

        response = throttled_chat_completion(
            address_openai_client,
            request_payload,
            action_name="address-completion",
            model=address_model,
        )
        record_openai_usage(
            response,
            "address-completion",
            model=address_model,
        )
        data = json.loads(clean_json_response(response.choices[0].message.content))
    except Exception as exc:
        print(f"OpenAI address completion failed; using local address fields: {exc}")
        return {}

    return normalize_address_form_fields(data)


def merge_completed_address_fields(primary, fallback):
    return {
        key: str(primary.get(key) or fallback.get(key) or "").strip()
        for key in ["street", "apartment", "city", "county", "state", "zip", "country"]
    }


def clean_json_response(text):
    text = str(text or "").strip()
    text = text.replace("```json", "").replace("```", "").strip()
    start = text.find("{")
    end = text.rfind("}")

    if start != -1 and end != -1 and end > start:
        return text[start:end + 1]

    return text


def reverse_geocode_address_fields(address):
    road = first_address_value(address, [
        "road",
        "pedestrian",
        "footway",
        "path",
        "residential",
        "neighbourhood",
    ])
    house_number = first_address_value(address, ["house_number"])
    street = " ".join(part for part in [house_number, road] if part)
    state = first_address_value(address, ["state_code"]) or abbreviate_us_state(
        first_address_value(address, ["state"])
    )

    return {
        "street": street,
        "apartment": "",
        "city": first_address_value(address, [
            "city",
            "town",
            "village",
            "municipality",
            "hamlet",
            "county",
        ]),
        "county": first_address_value(address, ["county"]),
        "state": state,
        "zip": first_address_value(address, ["postcode"]).split("-")[0],
        "country": first_address_value(address, ["country"]),
    }


def first_address_value(address, keys):
    for key in keys:
        value = str(address.get(key, "") or "").strip()

        if value:
            return value

    return ""


def abbreviate_us_state(state):
    state = str(state or "").strip()

    if len(state) == 2:
        return state.upper()

    return US_STATE_ABBREVIATIONS.get(state.lower(), state)


@main_bp.route("/save_item_qty", methods=["POST"])
def save_item_qty_route():
    item_key = normalize(request.form.get("item_key", ""))
    manual_qty = str(request.form.get("manual_qty", "") or "").strip()
    purchasable_item = str(request.form.get("purchasable_item", "") or "").strip()

    if item_key:
        save_item_manual_qty(item_key, manual_qty)
        save_item_purchase_mapping(item_key, purchasable_item)
        update_saved_recipe_purchase_mapping(item_key, purchasable_item)

    if (
        request.headers.get("X-Requested-With") == "fetch"
        or request.form.get("ajax") == "1"
    ):
        purchase_mapping = purchase_mapping_for_item(item_key, item_state=load_item_state())
        return jsonify({
            "ok": True,
            "item_key": item_key,
            "manual_qty": manual_qty,
            "purchasable_item": purchase_mapping["purchasable_item"],
            "purchase_group": purchase_mapping["purchase_group"],
            "purchase_group_key": purchase_mapping["purchase_group_key"],
        })

    return redirect("/")
