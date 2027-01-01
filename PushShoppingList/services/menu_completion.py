"""Finish newly imported dishes under the original, owner-scoped import job."""
from . import job_service as jobs


def prepare_import(payload):
    """Freeze the choices at submission so a retry uses the same options."""
    from .job_tasks import env_bool, payload_bool

    data = dict(payload)
    default = env_bool("IMPORT_MENU_URL_AUTO_ENRICH", True)
    recipes = next((payload_bool(data, key) for key in
                    ("auto_generate_recipes", "auto_enrich", "run_background_enrichment") if key in data), default)
    images = payload_bool(data, "generate_dish_images", recipes)
    pdfs = next((payload_bool(data, key) for key in
                 ("generate_recipe_pdfs", "run_generated_pdfs", "run_recipe_pdfs") if key in data), recipes)
    data.update(auto_generate_recipes=recipes, generate_dish_images=images,
                estimate_nutrition=recipes and payload_bool(data, "estimate_nutrition", True),
                generate_recipe_pdfs=recipes and pdfs, finish_menu=recipes or images)
    data.setdefault("import_origin", "import")
    return data


def selected_dishes(payload, check):
    """Resolve the selection in the worker's workspace. Never fetch a whole menu for a subset."""
    from .menu_store_service import get_menu, selected_items_as_sections
    from .recipe_extract_service import build_menu_stub_extract_result_from_items

    key = payload["selected_menu_id"]
    detail = get_menu(key)
    sections = selected_items_as_sections(key, payload.get("menu_item_ids"), detail=detail)
    if not sections:
        return {"ok": False, "error": "The selected dishes are no longer available."}
    menu = detail["menu"]
    return build_menu_stub_extract_result_from_items(
        menu.get("source_url") or menu.get("source_uploaded_file_path") or f"menu://{key}", sections,
        source_name=menu.get("menu_title", ""), source_type=menu.get("source_type", "imported_menu"),
        skip_cleanup=True, persist_stubs=False, cancellation_check=check)


def finish(job_id, options, result):
    """Run after commit, outside the workspace write lock. Never schedule a second completion."""
    from . import entitlement_service, job_tasks, pdf_publication_service, recipe_edit_service as edit
    from ..routes import recipe_routes

    urls = list(dict.fromkeys(result["recipe_urls"]))
    total = len(urls)
    source_failures = int(result.get("failed_items") or 0)
    failures = []
    counts = dict(recipe_inference_completed=0, nutrition_completed=0, images_generated=0,
                  pdfs_completed=0, missing_images=0)
    recipes = options["auto_generate_recipes"]
    images = options["generate_dish_images"]
    nutrition = options["estimate_nutrition"]
    pdfs = options["generate_recipe_pdfs"]
    result.update(auto_enrich=recipes, generate_dish_images=images, created_count=total,
                  background_enrichment_status="running", stage="Preparing dishes", summary_message="",
                  recipe_urls=urls, finish_menu=True)
    jobs.update_job_progress(job_id, progress_percent=20, total_items=total, completed_items=0,
                             current_step="Preparing dishes", result_payload=result)

    def progress(label, percent, done, **values):
        job_tasks.ensure_not_cancelled(job_id)
        return jobs.update_job_progress(job_id, current_step=label, progress_percent=percent,
            completed_items=done, failed_items=source_failures + len(failures),
            result_payload={**counts, **values, "stage": label, "stage_label": label, "current_stage": "assets"})

    batch_percent = 20

    def recipe_progress(**update):
        nonlocal batch_percent
        done = update.get("completed_items", 0)
        batch_percent = max(batch_percent, 20 + int(update.get("progress_percent", 0) * .25))
        return progress(update.get("current_step") or "Generating recipes", batch_percent, 0,
                        recipe_inference_completed=done)

    recipe_errors = {}
    if recipes:
        try:
            errors = job_tasks.run_menu_generate_recipes_job(
                job_id, {"recipe_urls": urls, "enrichment_mode": "full"}, import_progress=recipe_progress)
            recipe_errors = {row["recipe_url"]: row.get("error") for row in errors}
        except job_tasks.JobCancelled:
            raise
        except Exception:
            # A provider or index failure must not discard already saved dishes.
            jobs.append_job_warning(job_id, "Recipe generation was interrupted. Checking the saved recipes.")

    start = 45 if recipes else 20
    for index, url in enumerate(urls):
        job_tasks.ensure_not_cancelled(job_id)
        percent = start + (99 - start) * index // total
        name = jobs.menu_item_label_from_url(url) or "Menu item"
        stage = "Recipe"

        def step(label):
            progress(f"{label} · {index + 1} of {total} · {name}", percent, index)

        try:
            saved = edit.load_recipe_output(url) or {}
            name = saved.get("recipe_title") or name
            if not saved:
                raise ValueError("The saved dish is unavailable.")
            if recipes:
                if not saved.get("ingredients") or not saved.get("instructions"):
                    raise ValueError(recipe_errors.get(url) or "Missing ingredients or instructions.")
                counts["recipe_inference_completed"] += 1
            if nutrition:
                stage = "Nutrition"
                step("Estimating nutrition")
                estimate = recipe_routes.ensure_menu_recipe_serving_basis_estimate(url, {"raw": saved})
                if not estimate.get("ok"):
                    raise ValueError(estimate.get("error") or "Nutrition estimate failed.")
                saved = edit.load_recipe_output(url) or {}
                if not recipe_routes._has_per_serving_estimate(saved.get("nutrition")):
                    raise ValueError("No per-serving estimate was saved.")
                counts["nutrition_completed"] += 1
            stage = "Image"
            if not saved.get("cover_image") and images:
                step("Generating image")
                entitlement_service.check_job(entitlement_service.job_policy(job_id), "dish-images", {}, 1)
                image = edit.generate_recipe_cover_image({"url": url, "overwrite": False})
                if not (edit.load_recipe_output(url) or {}).get("cover_image"):
                    raise ValueError(image.get("error") or "No image was saved.")
                if image.get("ok"):
                    counts["images_generated"] += 1
            elif not saved.get("cover_image"):
                counts["missing_images"] += 1
            if pdfs:
                stage = "PDF"
                step("Publishing and verifying PDF")
                publication = pdf_publication_service.background(url)
                if not publication.get("ok") or not job_tasks._published_recipe_pdf_url(publication):
                    raise ValueError(publication.get("error") or "The PDF link could not be verified.")
                counts["pdfs_completed"] += 1
        except job_tasks.JobCancelled:
            raise
        except Exception as exc:
            if stage == "Image":
                counts["missing_images"] += 1
            error = str(exc) if isinstance(exc, ValueError) else f"{stage} processing failed."
            failures.append(dict(recipe_url=url, recipe_name=name, stage=stage, error=error))
            jobs.append_job_warning(job_id, f"{name} · {stage} · {error}")

    job_tasks.ensure_not_cancelled(job_id)
    failed = len(failures) + source_failures
    title = "Menu import partially complete" if failed else "Menu import complete"
    result.update(**counts, failed_recipe_items=failures, failed_items=failed, failed_count=failed,
                  incomplete_stages=list(dict.fromkeys(row["stage"] for row in failures)),
                  partial_failure=bool(failed), full_recipes_generated=counts["recipe_inference_completed"],
                  nutrition_estimates_completed=counts["nutrition_completed"], pdfs_created=counts["pdfs_completed"],
                  background_enrichment_status="partial" if failed else "completed", stage=title,
                  summary_message=title, incomplete_recipe_urls=[row["recipe_url"] for row in failures])
    jobs.update_job_progress(job_id, completed_items=total - len(failures), failed_items=failed,
                             progress_percent=99, result_payload=result)
    return jobs.complete_job(job_id, result_payload=result, current_step=title)
