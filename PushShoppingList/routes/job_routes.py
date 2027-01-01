from pathlib import Path
from uuid import uuid4

from flask import Blueprint
from flask import current_app
from flask import jsonify
from flask import request
from werkzeug.utils import secure_filename

from PushShoppingList.services.job_queue_service import cancel_queued_rq_job
from PushShoppingList.services.job_queue_service import enqueue_job
from PushShoppingList.services.job_queue_service import queue_name_for_job
from PushShoppingList.services.job_queue_service import redis_queue_readiness
from PushShoppingList.services.job_service import active_limit_for_job
from PushShoppingList.services.job_service import active_limit_wait_message
from PushShoppingList.services.job_service import cancel_job
from PushShoppingList.services.job_service import clear_recent_jobs
from PushShoppingList.services.job_service import create_job
from PushShoppingList.services.job_service import create_retry_job
from PushShoppingList.services.job_service import get_job
from PushShoppingList.services.job_service import job_limit_key
from PushShoppingList.services.job_service import job_for_client
from PushShoppingList.services.job_service import owner_job_count_for_limit_key
from PushShoppingList.services.job_service import queued_limit_status
from PushShoppingList.services.job_service import recent_jobs
from PushShoppingList.services.job_service import retryable_job_type
from PushShoppingList.services.job_service import update_job
from PushShoppingList.services.job_service import user_can_access_job
from PushShoppingList.services.recipe_extract_service import MODEL
from PushShoppingList.services.recipe_extract_service import OPENAI_MENU_FAST_RECIPE_MODEL_ENV_VAR
from PushShoppingList.services.recipe_extract_service import OPENAI_MENU_RECIPE_MODEL_ENV_VAR
from PushShoppingList.services.recipe_extract_service import menu_item_recipe_model_resolution
from PushShoppingList.services.recipe_extract_service import resolve_menu_cleanup_model
from PushShoppingList.services.recipe_extract_service import resolve_menu_cleanup_model_source
from PushShoppingList.services.recipe_extract_service import resolve_menu_model
from PushShoppingList.services.recipe_extract_service import resolve_menu_model_source
from PushShoppingList.services.recipe_extract_service import resolve_vision_model
from PushShoppingList.services.recipe_extract_service import resolve_vision_model_source
from PushShoppingList.services.recipe_url_service import load_recipe_urls_for_owner
from PushShoppingList.services.ollama_service import OLLAMA_BASE_URL_ENV_VAR
from PushShoppingList.services.ollama_service import OLLAMA_FULL_RECIPE_BATCH_SIZE_ENV_VAR
from PushShoppingList.services.ollama_service import OLLAMA_FULL_RECIPE_MODEL_ENV_VAR
from PushShoppingList.services.ollama_service import OLLAMA_FULL_RECIPE_PROVIDER_ENV_VAR
from PushShoppingList.services.ollama_service import OLLAMA_FULL_RECIPE_WORKERS_ENV_VAR
from PushShoppingList.services.ollama_service import ollama_base_url
from PushShoppingList.services.ollama_service import ollama_full_recipe_model
from PushShoppingList.services.ollama_service import ollama_full_recipe_provider
from PushShoppingList.services.ollama_service import ollama_provider_label
from PushShoppingList.services.openai_model_service import model_value_for_env as active_model_value_for_env
from PushShoppingList.services.storage_service import active_guest_session_id
from PushShoppingList.services.storage_service import active_user_id
from PushShoppingList.services.storage_service import workspace_data_root
from PushShoppingList.services.recipe_url_service import normalize_recipe_url_key
from PushShoppingList.services.user_account_service import current_user
from PushShoppingList.services.user_account_service import is_admin_user


job_bp = Blueprint("job_bp", __name__)

MENU_IMPORT_ADMIN_ERROR = "Menu import is admin-only. Sign in with an admin account to use menu extraction."


def actor_context():
    user = current_user()
    user_id = str((user or {}).get("user_id") or active_user_id() or "").strip()
    guest_session_id = str(active_guest_session_id() or "").strip()
    return {
        "user": user,
        "user_id": user_id,
        "guest_session_id": guest_session_id,
        "is_admin": is_admin_user(user),
    }


def job_for_request_client(job, include_input=False):
    return job_for_client(
        job,
        include_input=include_input,
        existing_recipe_urls=load_recipe_urls_for_owner(
            user_id=(job or {}).get("user_id") or "",
            guest_session_id=(job or {}).get("guest_session_id") or "",
        ),
    )


def json_payload():
    return request.get_json(silent=True) or {}


def form_or_json_payload():
    if request.is_json:
        return json_payload()

    payload = dict(request.form.items())
    recipe_urls = payload.get("recipe_urls", "")
    if recipe_urls:
        payload["urls"] = [
            line.strip()
            for line in recipe_urls.splitlines()
            if line.strip()
        ]
    return payload


def urls_from_payload(payload, *fallback_keys):
    urls = payload.get("urls")
    if isinstance(urls, str):
        urls = [line.strip() for line in urls.splitlines() if line.strip()]
    if not isinstance(urls, list):
        urls = []

    for key in fallback_keys:
        value = str(payload.get(key) or "").strip()
        if value:
            urls.append(value)

    return [str(url or "").strip() for url in urls if str(url or "").strip()]


def with_model_metadata(payload, model_used="", model_source="", model_env_var=""):
    payload = payload if isinstance(payload, dict) else {}
    return {
        **payload,
        "model_used": str(model_used or "").strip(),
        "model_source": str(model_source or "").strip(),
        "model_env_var": str(model_env_var or "").strip(),
        "model_env_var_used": str(model_env_var or "").strip(),
    }


def active_model_metadata_for_env(env_var, default_model="", default_source=""):
    model, source = active_model_value_for_env(env_var, default_model)
    return with_model_metadata(
        {},
        model_used=model,
        model_source=source or default_source,
        model_env_var=env_var,
    )


def with_active_model_metadata(payload, env_var, default_model="", default_source=""):
    model, source = active_model_value_for_env(env_var, default_model)
    return with_model_metadata(
        payload,
        model_used=model,
        model_source=source or default_source,
        model_env_var=env_var,
    )


def payload_truthy(payload, key, default=False):
    value = (payload if isinstance(payload, dict) else {}).get(key, default)
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def payload_is_menu_extract(payload):
    mode = str(
        (payload if isinstance(payload, dict) else {}).get("import_mode")
        or (payload if isinstance(payload, dict) else {}).get("extraction_mode")
        or (payload if isinstance(payload, dict) else {}).get("mode")
        or ""
    ).strip().lower()
    return mode in {"menu", "menu_extract", "menu-extract"}


def require_admin_for_menu_import_job():
    actor = actor_context()
    if actor["is_admin"]:
        return None
    return jsonify({"ok": False, "error": MENU_IMPORT_ADMIN_ERROR}), 403


def create_and_enqueue(job_type, payload, total_items=0, *, retry_of=""):
    actor = actor_context()
    if not retry_of:
        payload.pop("_retry_dishes", None)
    if job_type == "menu-import" or (job_type == "doc-photo-import" and payload_is_menu_extract(payload)):
        from PushShoppingList.services.menu_completion import prepare_import
        payload = prepare_import(payload)
    if job_type in ("menu-import", "recipe-import", "doc-photo-import"):
        origin = payload.get("import_origin")
        payload["import_origin"] = origin if origin in ("cookbook", "menus") else "import"
        from PushShoppingList.services import feedback_service
        payload.pop("mute_import", None)
        if actor["user_id"] and "imports" in feedback_service.load_feedback_payload().get(
                "notification_mutes", {}).get(actor["user_id"], []):
            payload["mute_import"] = True
    queue_name = queue_name_for_job(job_type, payload)
    queued_status = queued_limit_status(
        user_id=actor["user_id"],
        guest_session_id=actor["guest_session_id"],
        job_type=job_type,
        input_payload=payload,
    )
    if not queued_status.get("ok"):
        return jsonify({
            "ok": False,
            "error": queued_status.get("message") or "Too many queued jobs for this import type.",
            "limit": queued_status.get("limit"),
            "queued_count": queued_status.get("queued_count"),
            "job_type": job_type,
            "queue_name": queue_name,
        }), 429

    limit_key = job_limit_key(job_type, payload)
    active_limit = active_limit_for_job(job_type, payload)
    active_count = owner_job_count_for_limit_key(
        user_id=actor["user_id"],
        guest_session_id=actor["guest_session_id"],
        limit_key=limit_key,
        statuses=["running"],
    ) if active_limit else 0

    job = create_job(
        job_type,
        input_payload=payload,
        retry_of=retry_of,
        user_id=actor["user_id"],
        guest_session_id=actor["guest_session_id"],
        total_items=total_items,
        queue_name=queue_name,
    )
    if active_limit and active_count >= active_limit:
        job = update_job(job["id"], current_step=active_limit_wait_message(limit_key), queue_name=queue_name) or job

    queue_result = enqueue_job(job["id"], queue_name_override=queue_name)
    job = get_job(job["id"]) or job

    response = {
        "ok": bool(queue_result.get("ok")),
        "job_id": job["id"],
        "job": job_for_request_client(job),
        "queue": {
            key: value
            for key, value in queue_result.items()
            if key not in {"details"}
        },
        "message": job.get("current_step") if active_limit and active_count >= active_limit else "",
    }
    status = 202 if queue_result.get("ok") else 503
    return jsonify(response), status


def job_access_or_404(job_id):
    actor = actor_context()
    job = get_job(job_id)
    if not job:
        return None, (jsonify({"ok": False, "error": "Job not found."}), 404)
    if not user_can_access_job(
        job,
        user_id=actor["user_id"],
        guest_session_id=actor["guest_session_id"],
        is_admin=actor["is_admin"],
    ):
        return None, (jsonify({"ok": False, "error": "Job not found."}), 404)
    return job, None


@job_bp.route("/api/jobs/menu-import", methods=["POST"])
def start_menu_import_job_route():
    admin_response = require_admin_for_menu_import_job()
    if admin_response:
        return admin_response

    payload = form_or_json_payload()
    urls = urls_from_payload(payload, "menu_url", "url", "recipe_url")
    if not urls:
        return jsonify({"ok": False, "error": "At least one menu URL is required."}), 400

    payload = {
        **payload,
        "urls": urls,
        "extraction_mode": "menu_extract",
    }
    payload = with_model_metadata(
        payload,
        model_used=resolve_menu_cleanup_model(),
        model_source=resolve_menu_cleanup_model_source(),
        model_env_var="OPENAI_MENU_CLEANUP_MODEL",
    )
    return create_and_enqueue("menu-import", payload, total_items=len(urls))


@job_bp.route("/api/debug/job-queue", methods=["GET"])
def debug_job_queue_route():
    actor = actor_context()
    if not actor["is_admin"]:
        return jsonify({
            "ok": False,
            "error": "Admin access is required.",
        }), 403

    environment = str(
        current_app.config.get("SHOPPING_APP_ENV") or ""
    ).strip().lower()
    debug_environment = bool(
        current_app.testing
        or environment in {"development", "dev", "testing", "test", "local"}
    )
    if not debug_environment:
        return jsonify({
            "ok": False,
            "error": "Debug diagnostics are unavailable.",
        }), 404

    return jsonify({
        "ok": True,
        "job_queue": redis_queue_readiness(check_connection=True),
    })


def start_menu_generate_recipes_job(ollama_support=False):
    payload = json_payload()
    urls = urls_from_payload(payload, "recipe_url", "url", "source_url")
    recipe_urls = payload.get("recipe_urls")
    if isinstance(recipe_urls, str):
        urls.extend(line.strip() for line in recipe_urls.splitlines() if line.strip())
    elif isinstance(recipe_urls, list):
        urls.extend(str(url or "").strip() for url in recipe_urls if str(url or "").strip())
    urls = list(dict.fromkeys([url for url in urls if url]))
    if not urls:
        return jsonify({"ok": False, "error": "At least one menu item stub URL is required."}), 400

    enrichment_mode = str(
        payload.get("menu_enrichment_mode")
        or payload.get("enrichment_mode")
        or ""
    ).strip().lower()
    if enrichment_mode not in {"fast", "full"}:
        enrichment_mode = ""
    if ollama_support:
        enrichment_mode = "full"

    payload = {
        **payload,
        "recipe_urls": urls,
        "force_reprocess": payload_truthy(payload, "force_reprocess", False),
    }
    if ollama_support:
        ollama_provider = ollama_full_recipe_provider(payload.get("ai_provider") or payload.get("provider"))
        payload.update({
            "menu_enrichment_mode": "full",
            "ai_provider": ollama_provider,
            "provider": ollama_provider,
            "provider_label": ollama_provider_label(ollama_provider),
            "ollama_support": True,
            "ollama_model": ollama_full_recipe_model(),
            "ollama_base_url": ollama_base_url(),
            "ollama_model_env_var": OLLAMA_FULL_RECIPE_MODEL_ENV_VAR,
            "ollama_base_url_env_var": OLLAMA_BASE_URL_ENV_VAR,
            "ollama_provider_env_var": OLLAMA_FULL_RECIPE_PROVIDER_ENV_VAR,
            "ollama_batch_size_env_var": OLLAMA_FULL_RECIPE_BATCH_SIZE_ENV_VAR,
            "ollama_workers_env_var": OLLAMA_FULL_RECIPE_WORKERS_ENV_VAR,
        })
    if enrichment_mode:
        payload["menu_enrichment_mode"] = enrichment_mode
    effective_enrichment_mode = enrichment_mode or "fast"
    if ollama_support:
        recipe_model_resolution = None
        recipe_model_env_var = OLLAMA_FULL_RECIPE_MODEL_ENV_VAR
        model_used = ollama_full_recipe_model()
        model_source = payload.get("ai_provider") or ollama_full_recipe_provider()
    else:
        recipe_model_resolution = menu_item_recipe_model_resolution(effective_enrichment_mode)
        recipe_model_env_var = (
            OPENAI_MENU_FAST_RECIPE_MODEL_ENV_VAR
            if effective_enrichment_mode == "fast"
            else OPENAI_MENU_RECIPE_MODEL_ENV_VAR
        )
        model_used = recipe_model_resolution.model
        model_source = recipe_model_resolution.source
    payload = with_model_metadata(
        payload,
        model_used=model_used,
        model_source=model_source,
        model_env_var=recipe_model_env_var,
    )
    if ollama_support:
        print(
            "[MenuRecipeGeneration] action=generate-full-recipes-ollama-support_requested "
            f"total_items={len(urls)} provider={payload.get('ai_provider', '')} "
            f"ollama_model={model_used} ollama_base_url={payload.get('ollama_base_url', '')}"
        )
    return create_and_enqueue("menu-generate-recipes", payload, total_items=len(urls))


@job_bp.route("/api/jobs/menu-generate-recipes", methods=["POST"])
def start_menu_generate_recipes_job_route():
    return start_menu_generate_recipes_job(ollama_support=False)


@job_bp.route("/api/jobs/menu-generate-recipes-ollama", methods=["POST"])
def start_menu_generate_recipes_ollama_job_route():
    return start_menu_generate_recipes_job(ollama_support=True)


def menu_generate_recipe_urls_from_payload(payload):
    payload = payload if isinstance(payload, dict) else {}
    urls = []
    for key in ("recipe_urls", "urls"):
        values = payload.get(key)
        if isinstance(values, str):
            values = [line.strip() for line in values.splitlines() if line.strip()]
        if isinstance(values, list):
            urls.extend(str(url or "").strip() for url in values if str(url or "").strip())
    for key in ("recipe_url", "url", "source_url"):
        value = str(payload.get(key) or "").strip()
        if value:
            urls.append(value)

    seen = set()
    deduped = []
    for url in urls:
        key = normalize_recipe_url_key(url) or url
        if key in seen:
            continue
        seen.add(key)
        deduped.append(url)
    return deduped


def menu_generate_result_urls(result, *keys):
    result = result if isinstance(result, dict) else {}
    urls = []
    for key in keys:
        values = result.get(key)
        if isinstance(values, str):
            values = [line.strip() for line in values.splitlines() if line.strip()]
        if isinstance(values, list):
            urls.extend(str(url or "").strip() for url in values if str(url or "").strip())

    links = result.get("links")
    if isinstance(links, list):
        urls.extend(
            str((link or {}).get("recipe_url") or "").strip()
            for link in links
            if isinstance(link, dict) and str((link or {}).get("recipe_url") or "").strip()
        )
    return menu_generate_recipe_urls_from_payload({"recipe_urls": urls})


def menu_generate_recipe_already_generated(recipe_url):
    from PushShoppingList.services.recipe_edit_service import load_recipe_output

    try:
        recipe_data = load_recipe_output(recipe_url)
    except Exception:
        recipe_data = {}
    recipe_data = recipe_data if isinstance(recipe_data, dict) else {}
    inference = recipe_data.get("recipe_inference") if isinstance(recipe_data.get("recipe_inference"), dict) else {}
    recipe_status = str(recipe_data.get("recipe_status") or "").strip().lower()
    inference_status = str(inference.get("status") or "").strip().lower()
    return bool(
        (recipe_status == "generated" and not recipe_data.get("needs_ai_recipe"))
        or inference_status == "generated"
    )


def menu_generate_resume_urls(job):
    job = job if isinstance(job, dict) else {}
    payload = job.get("input_payload") if isinstance(job.get("input_payload"), dict) else {}
    result = job.get("result_payload") if isinstance(job.get("result_payload"), dict) else {}
    original_urls = menu_generate_recipe_urls_from_payload(payload)
    completed_urls = menu_generate_result_urls(
        result,
        "generated_recipe_urls",
        "skipped_recipe_urls",
        "recipe_urls",
        "created_urls",
        "committed_recipe_urls",
    )
    completed_keys = {
        normalize_recipe_url_key(url) or url
        for url in completed_urls
        if str(url or "").strip()
    }

    remaining_urls = []
    for recipe_url in original_urls:
        key = normalize_recipe_url_key(recipe_url) or recipe_url
        if key in completed_keys:
            continue
        if menu_generate_recipe_already_generated(recipe_url):
            completed_keys.add(key)
            continue
        remaining_urls.append(recipe_url)

    return remaining_urls


@job_bp.route("/api/jobs/<job_id>/resume", methods=["POST"])
def resume_job_route(job_id):
    job, error_response = job_access_or_404(job_id)
    if error_response:
        return error_response

    job_type = str(job.get("job_type") or "").strip()
    status = str(job.get("status") or "").strip().lower()
    if job_type != "menu-generate-recipes":
        return jsonify({
            "ok": False,
            "error": "Only menu recipe generation jobs can continue from a cancelled run right now.",
        }), 400
    if status in {"queued", "running", "cancel_requested"}:
        return jsonify({
            "ok": False,
            "error": "Wait for the current worker to stop before continuing this job.",
        }), 409
    if status not in {"cancelled", "failed"}:
        return jsonify({
            "ok": False,
            "error": "Only cancelled or failed menu recipe generation jobs can be continued.",
        }), 400

    remaining_urls = menu_generate_resume_urls(job)
    if not remaining_urls:
        return jsonify({
            "ok": False,
            "error": "No remaining menu recipes were found to continue.",
            "remaining_count": 0,
        }), 400

    original_payload = job.get("input_payload") if isinstance(job.get("input_payload"), dict) else {}
    enrichment_mode = str(
        original_payload.get("menu_enrichment_mode")
        or original_payload.get("enrichment_mode")
        or ""
    ).strip().lower()
    if enrichment_mode not in {"fast", "full"}:
        enrichment_mode = "fast"
    recipe_model_resolution = menu_item_recipe_model_resolution(enrichment_mode)
    recipe_model_env_var = (
        OPENAI_MENU_FAST_RECIPE_MODEL_ENV_VAR
        if enrichment_mode == "fast"
        else OPENAI_MENU_RECIPE_MODEL_ENV_VAR
    )
    payload = with_model_metadata(
        {
            **original_payload,
            "recipe_urls": remaining_urls,
            "force_reprocess": False,
            "menu_enrichment_mode": enrichment_mode,
            "resume_of_job_id": job_id,
            "resume_original_total_items": len(menu_generate_recipe_urls_from_payload(original_payload)),
            "resume_remaining_count": len(remaining_urls),
        },
        model_used=recipe_model_resolution.model,
        model_source=recipe_model_resolution.source,
        model_env_var=recipe_model_env_var,
    )
    recipe_names = payload.get("recipe_names") if isinstance(payload.get("recipe_names"), dict) else {}
    if recipe_names:
        remaining_keys = {normalize_recipe_url_key(url) or url for url in remaining_urls}
        payload["recipe_names"] = {
            url: name
            for url, name in recipe_names.items()
            if (normalize_recipe_url_key(url) or url) in remaining_keys
        }

    queue_name = job.get("queue_name") or queue_name_for_job("menu-generate-recipes", payload)
    queued_status = queued_limit_status(
        user_id=job.get("user_id") or "",
        guest_session_id=job.get("guest_session_id") or "",
        job_type="menu-generate-recipes",
        input_payload=payload,
    )
    if not queued_status.get("ok"):
        return jsonify({
            "ok": False,
            "error": queued_status.get("message") or "Too many queued jobs for this import type.",
            "limit": queued_status.get("limit"),
            "queued_count": queued_status.get("queued_count"),
            "job_type": "menu-generate-recipes",
            "queue_name": queue_name,
        }), 429

    limit_key = job_limit_key("menu-generate-recipes", payload)
    active_limit = active_limit_for_job("menu-generate-recipes", payload)
    active_count = owner_job_count_for_limit_key(
        user_id=job.get("user_id") or "",
        guest_session_id=job.get("guest_session_id") or "",
        limit_key=limit_key,
        statuses=["running"],
    ) if active_limit else 0
    resumed = create_job(
        "menu-generate-recipes",
        input_payload=payload,
        user_id=job.get("user_id") or "",
        guest_session_id=job.get("guest_session_id") or "",
        total_items=len(remaining_urls),
        retry_of=job_id,
        queue_name=queue_name,
    )
    if active_limit and active_count >= active_limit:
        resumed = update_job(resumed["id"], current_step=active_limit_wait_message(limit_key), queue_name=queue_name) or resumed

    queue_result = enqueue_job(resumed["id"], queue_name_override=queue_name)
    resumed = get_job(resumed["id"]) or resumed
    status_code = 202 if queue_result.get("ok") else 503
    return jsonify({
        "ok": bool(queue_result.get("ok")),
        "job_id": resumed["id"],
        "job": job_for_request_client(resumed),
        "remaining_count": len(remaining_urls),
        "resumed_from_job_id": job_id,
        "queue": {
            key: value
            for key, value in queue_result.items()
            if key not in {"details"}
        },
    }), status_code


@job_bp.route("/api/jobs/menu-deferred-heavy-tasks", methods=["POST"])
def start_menu_deferred_heavy_tasks_job_route():
    payload = json_payload()
    urls = urls_from_payload(payload, "recipe_url", "url", "source_url")
    recipe_urls = payload.get("recipe_urls")
    if isinstance(recipe_urls, str):
        urls.extend(line.strip() for line in recipe_urls.splitlines() if line.strip())
    elif isinstance(recipe_urls, list):
        urls.extend(str(url or "").strip() for url in recipe_urls if str(url or "").strip())
    urls = list(dict.fromkeys([url for url in urls if url]))
    if not urls:
        return jsonify({"ok": False, "error": "At least one recipe URL is required."}), 400

    payload = {
        **payload,
        "recipe_urls": urls,
        "force_reprocess": payload_truthy(payload, "force_reprocess", False),
    }
    payload = with_active_model_metadata(
        payload,
        "OPENAI_NUTRITION_MODEL",
        MODEL,
        "fallback:OPENAI_RECIPE_MODEL",
    )
    return create_and_enqueue("menu-deferred-heavy-tasks", payload, total_items=len(urls))


@job_bp.route("/api/jobs/cookbook-infer-missing-details", methods=["POST"])
def start_cookbook_infer_missing_details_job_route():
    from PushShoppingList.services.cookbook_item_inference_service import COOKBOOK_ITEM_MODEL_ENV_VAR
    from PushShoppingList.services.cookbook_item_inference_service import recipe_context_from_cookbook
    from PushShoppingList.services.cookbook_item_inference_service import resolve_cookbook_item_model

    payload = json_payload()
    cookbook_id = str(payload.get("cookbook_id") or "").strip()
    if not cookbook_id:
        return jsonify({"ok": False, "error": "Cookbook is required."}), 400

    try:
        cookbook = recipe_context_from_cookbook(cookbook_id)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc) or "Cookbook was not found."}), 404

    recipe_names = {}
    recipe_urls = []
    for recipe in cookbook.get("recipes", []):
        if not isinstance(recipe, dict):
            continue
        recipe_url = str(recipe.get("url") or "").strip()
        if not recipe_url:
            continue
        recipe_urls.append(recipe_url)
        recipe_name = str(
            recipe.get("name")
            or recipe.get("display_name")
            or recipe.get("recipe_title")
            or recipe.get("menu_item_name")
            or ""
        ).strip()
        if recipe_name:
            recipe_names[recipe_url] = recipe_name
    recipe_urls = list(dict.fromkeys(recipe_urls))
    model, model_source = resolve_cookbook_item_model()
    payload = with_model_metadata(
        {
            **payload,
            "cookbook_id": cookbook_id,
            "cookbook_name": str(payload.get("cookbook_name") or cookbook.get("name") or "").strip(),
            "recipe_urls": recipe_urls,
            "recipe_names": recipe_names,
            "overwrite_ai_fields": payload_truthy(payload, "overwrite_ai_fields", False),
            "preview_only": payload_truthy(payload, "preview_only", False),
        },
        model,
        model_source,
        COOKBOOK_ITEM_MODEL_ENV_VAR,
    )
    return create_and_enqueue("cookbook-infer-missing-details", payload, total_items=len(recipe_urls))


@job_bp.route("/api/jobs/recipe-import", methods=["POST"])
def start_recipe_import_job_route():
    payload = form_or_json_payload()
    urls = urls_from_payload(payload, "url", "recipe_url")
    if not urls:
        return jsonify({"ok": False, "error": "At least one recipe URL is required."}), 400

    payload = {
        **payload,
        "urls": urls,
        "extraction_mode": "recipe",
    }
    payload = with_active_model_metadata(
        payload,
        "OPENAI_RECIPE_MODEL",
        MODEL,
        "recipe",
    )
    return create_and_enqueue("recipe-import", payload, total_items=len(urls))


def save_job_upload(uploaded_file):
    filename = secure_filename(uploaded_file.filename or "upload")
    suffix = Path(filename).suffix
    staging_dir = workspace_data_root() / "job_uploads"
    staging_dir.mkdir(parents=True, exist_ok=True)
    path = staging_dir / f"{uuid4().hex}_{filename or ('upload' + suffix)}"
    uploaded_file.save(path)
    return path


@job_bp.route("/api/jobs/doc-photo-import", methods=["POST"])
def start_doc_photo_import_job_route():
    payload = form_or_json_payload()
    import_mode = str(
        payload.get("import_mode")
        or payload.get("extraction_mode")
        or payload.get("mode")
        or "recipe"
    ).strip().lower()
    if payload_is_menu_extract({**payload, "import_mode": import_mode}):
        admin_response = require_admin_for_menu_import_job()
        if admin_response:
            return admin_response

    uploaded_file = (
        request.files.get("recipe_media")
        or request.files.get("menu_media")
        or request.files.get("file")
        or request.files.get("upload")
    )
    if not uploaded_file or not uploaded_file.filename:
        return jsonify({"ok": False, "error": "No file was selected."}), 400

    from PushShoppingList.services import entitlement_service as access
    access.check_job(access.current_policy(), "doc-photo-import", {"import_mode": import_mode}, 1)
    source_path = save_job_upload(uploaded_file)
    payload = {
        **payload,
        "source_path": str(source_path),
        "filename": uploaded_file.filename,
        "content_type": uploaded_file.content_type or "",
        "import_mode": import_mode,
        "extraction_mode": import_mode,
        "manual_description": payload.get("photo_description") or payload.get("recipe_description") or "",
    }
    upload_mode = str(payload.get("upload_mode") or "auto").strip().lower()
    if import_mode in {"menu", "menu_extract", "menu-extract"}:
        payload = with_model_metadata(payload, resolve_menu_model(), resolve_menu_model_source(), "OPENAI_MENU_MODEL")
    elif upload_mode in {"image", "vision", "manual_description"}:
        payload = with_model_metadata(payload, resolve_vision_model(), resolve_vision_model_source(), "OPENAI_VISION_MODEL")
    else:
        payload = with_active_model_metadata(payload, "OPENAI_RECIPE_MODEL", MODEL, "recipe")
    return create_and_enqueue("doc-photo-import", payload, total_items=1)


@job_bp.route("/api/jobs/estimate-per-serving", methods=["POST"])
def start_estimate_per_serving_job_route():
    payload = json_payload()
    if not payload.get("recipe") and not (payload.get("url") or payload.get("recipe_url") or payload.get("source_url")):
        return jsonify({"ok": False, "error": "Recipe payload or URL is required."}), 400
    payload = with_active_model_metadata(
        payload,
        "OPENAI_NUTRITION_MODEL",
        MODEL,
        "fallback:OPENAI_RECIPE_MODEL",
    )
    return create_and_enqueue("estimate-per-serving", payload, total_items=1)


@job_bp.route("/api/jobs/create-recipe-pdf", methods=["POST"])
def start_create_recipe_pdf_job_route():
    payload = json_payload()
    if not (payload.get("url") or payload.get("recipe_url") or payload.get("source_url")):
        return jsonify({"ok": False, "error": "Recipe URL is required."}), 400
    return create_and_enqueue("create-recipe-pdf", payload, total_items=1)


@job_bp.route("/api/jobs/upload-source-pdf", methods=["POST"])
def start_upload_source_pdf_job_route():
    payload = json_payload()
    if not (payload.get("url") or payload.get("recipe_url") or payload.get("source_url")):
        return jsonify({"ok": False, "error": "Recipe URL is required."}), 400
    payload = {
        **payload,
        "pdf_kind": "webpage_backup",
    }
    return create_and_enqueue("upload-source-pdf", payload, total_items=1)


@job_bp.route("/api/jobs/upload-generated-pdf", methods=["POST"])
def start_upload_generated_pdf_job_route():
    payload = json_payload()
    if not (payload.get("url") or payload.get("recipe_url") or payload.get("source_url")):
        return jsonify({"ok": False, "error": "Recipe URL is required."}), 400
    payload = {
        **payload,
        "pdf_kind": "generated_recipe",
    }
    return create_and_enqueue("upload-generated-pdf", payload, total_items=1)


@job_bp.route("/api/jobs/product-matching", methods=["POST"])
def start_product_matching_job_route():
    payload = json_payload()
    items = payload.get("items") if isinstance(payload.get("items"), list) else []
    payload = with_active_model_metadata(
        payload,
        "OPENAI_PRODUCT_ANALYSIS_MODEL",
        MODEL,
        "fallback:OPENAI_RECIPE_MODEL",
    )
    return create_and_enqueue("product-matching", payload, total_items=len(items))


@job_bp.route("/api/jobs/recipe-category-decision", methods=["POST"])
def start_recipe_category_decision_job_route():
    payload = json_payload()
    if not payload:
        return jsonify({"ok": False, "error": "Recipe payload is required."}), 400
    payload = with_active_model_metadata(payload, "OPENAI_RECIPE_CATEGORY_MODEL", MODEL, "fallback:OPENAI_RECIPE_MODEL")
    return create_and_enqueue("recipe-category-decision", payload, total_items=1)


@job_bp.route("/api/jobs/dish-images", methods=["GET", "POST"])
def cookbook_dish_images():
    from PushShoppingList.services import cookbook_service as books, import_activity
    if not actor_context()["user_id"]:
        return jsonify(ok=False, error="Sign in to manage dish images."), 401
    data = request.args if request.method == "GET" else json_payload()
    book = books.find_cookbook(books.load_cookbooks(), data.get("cookbook_id"))
    if not book:
        return jsonify(ok=False, error="Cookbook not found."), 404
    items = import_activity.missing_items(book)
    if request.method == "GET":
        return jsonify(ok=True, name=book["name"], items=items), 200, {"Cache-Control": "private, no-store"}
    urls = data.get("recipe_urls")
    if not isinstance(urls, list) or not urls or not all(isinstance(u, str) for u in urls):
        return jsonify(ok=False, error="Select one or more dishes."), 400
    allowed = {row["url"] for row in items}
    if not set(urls) <= allowed:
        return jsonify(ok=False, error="Some dishes changed. Reopen the image picker to refresh."), 409
    urls = list(dict.fromkeys(urls))
    return create_and_enqueue("dish-images", {"cookbook_id": book["id"], "cookbook_name": book["name"],
                              "recipe_urls": urls}, total_items=len(urls))


@job_bp.route("/api/jobs/<job_id>", methods=["GET"])
def job_status_route(job_id):
    job, error_response = job_access_or_404(job_id)
    if error_response:
        return error_response
    return jsonify({
        "ok": True,
        "job": job_for_request_client(job, include_input=actor_context()["is_admin"]),
    })


@job_bp.route("/api/jobs/recent", methods=["GET", "DELETE"])
def recent_jobs_route():
    actor = actor_context()
    scope_values = request.args.getlist("scope")
    if len(scope_values) > 1:
        return jsonify({
            "ok": False,
            "error": "Duplicate scope parameters are not allowed.",
        }), 400

    requested_scope = str(scope_values[0] if scope_values else "mine").strip().lower() or "mine"
    if requested_scope == "all" and not actor["is_admin"]:
        return jsonify({
            "ok": False,
            "error": "Admin access is required.",
        }), 403

    include_all = requested_scope == "all"
    try:
        limit = int(request.args.get("limit", "25"))
    except ValueError:
        limit = 25

    deleted_count = 0
    if request.method == "DELETE":
        deleted_count = clear_recent_jobs(
            user_id=actor["user_id"],
            guest_session_id=actor["guest_session_id"],
            include_all=include_all,
        )

    jobs = recent_jobs(
        user_id=actor["user_id"],
        guest_session_id=actor["guest_session_id"],
        include_all=include_all,
        limit=limit,
    )
    return jsonify({
        "ok": True,
        "jobs": [job_for_request_client(job, include_input=include_all) for job in jobs],
        "scope": "all" if include_all else "mine",
        "is_admin": actor["is_admin"],
        "deleted_count": deleted_count,
    })


@job_bp.route("/api/jobs/<job_id>/cancel", methods=["POST"])
def cancel_job_route(job_id):
    job, error_response = job_access_or_404(job_id)
    if error_response:
        return error_response

    cancel_queued_rq_job(job.get("rq_job_id"))
    job = cancel_job(job_id)
    if job.get("job_type") == "ingredient-assessment":
        from PushShoppingList.services.ingredient_assessment_jobs import release
        release(job_id, "Assessment cancelled")
    if job.get("job_type") == "food-question":
        from PushShoppingList.services.food_question_jobs import discard
        discard(job_id)
    return jsonify({"ok": True, "job": job_for_request_client(job)})


@job_bp.route("/api/jobs/<job_id>/retry", methods=["POST"])
def retry_job_route(job_id):
    job, error_response = job_access_or_404(job_id)
    if error_response:
        return error_response

    kind = job.get("job_type")
    if kind in ("menu-import", "recipe-import", "doc-photo-import"):
        actor = actor_context()
        if not user_can_access_job(job, user_id=actor["user_id"], guest_session_id=actor["guest_session_id"]):
            return jsonify(ok=False, error="Job not found."), 404
        payload = dict(job["input_payload"])
        if kind == "menu-import" or payload_is_menu_extract(payload):
            denied = require_admin_for_menu_import_job()
            if denied:
                return denied
        failed = job["result_payload"].get("failed_source_urls") or []
        if job["status"] != "failed" and not (job["status"] == "completed" and
                (failed or job["result_payload"].get("partial_failure"))):
            return jsonify(ok=False, error="There are no failed imports to retry."), 400
        if payload.get("finish_menu") and job["result_payload"].get("incomplete_recipe_urls"):
            # Only the owner's stored failures may be resumed. Never trust client-supplied recipe URLs.
            payload["_retry_dishes"] = job["result_payload"]["incomplete_recipe_urls"]
            payload["urls"] = failed
            return create_and_enqueue(kind, payload, total_items=len(failed) + len(payload["_retry_dishes"]),
                                      retry_of=job_id)
        if kind == "doc-photo-import":
            from pathlib import Path
            if not Path(payload.get("source_path") or "").is_file():
                return jsonify(ok=False, error="Please choose the original file again."), 400
            return create_and_enqueue(kind, payload, total_items=1, retry_of=job_id)
        payload["urls"] = failed or payload.get("urls") or []
        if not payload["urls"]:
            return jsonify(ok=False, error="Choose the original links again."), 400
        return create_and_enqueue(kind, payload, total_items=len(payload["urls"]), retry_of=job_id)

    if not retryable_job_type(job.get("job_type")):
        return jsonify({
            "ok": False,
            "error": "This job type cannot be retried safely. Start it again from the original workflow.",
        }), 400

    retry = create_retry_job(job)
    if not retry:
        return jsonify({"ok": False, "error": "Unable to create retry job."}), 400

    queue_result = enqueue_job(retry["id"])
    retry = get_job(retry["id"]) or retry
    status = 202 if queue_result.get("ok") else 503
    return jsonify({
        "ok": bool(queue_result.get("ok")),
        "job_id": retry["id"],
        "job": job_for_request_client(retry),
        "queue": {
            key: value
            for key, value in queue_result.items()
            if key not in {"details"}
        },
    }), status
