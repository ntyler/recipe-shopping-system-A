"""Owner-scoped activity and opt-in cookbook image batches."""
from contextlib import closing
from pathlib import Path
import sqlite3

from . import job_service as jobs

LABELS = {
    "menu-import": "Menu import", "recipe-import": "Recipe import", "doc-photo-import": "File import",
    "menu-generate-recipes": "Recipe generation", "dish-images": "Dish images",
    "menu-deferred-heavy-tasks": "Nutrition and recipe details",
    "cookbook-infer-missing-details": "Cookbook details", "estimate-per-serving": "Nutrition estimate",
    "create-recipe-pdf": "Recipe PDF", "publish-recipe-pdf": "Publish recipe PDF",
    "upload-generated-pdf": "Recipe PDF upload", "upload-source-pdf": "Source PDF upload",
    "product-matching": "Product matching", "recipe-category-decision": "Recipe categories",
    "recipe-discovery": "Recipe discovery", "ingredient-assessment": "Ingredient review",
    "food-question": "AI assistant",
}


def active_tasks(uid):
    """Do not reuse the admin's cross-account job feed or expose input files."""
    path = Path(jobs.JOBS_DB_PATH)
    if not uid or not path.exists():
        return []
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.2)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("""
                SELECT id, job_type, status, progress_percent, total_items, completed_items,
                       failed_items, current_step, created_at,
                       json_extract(input_payload,'$.cookbook_name') AS book,
                       json_extract(input_payload,'$.mute_import') AS muted
                  FROM jobs WHERE user_id=? AND guest_session_id IS NULL AND expires_at>?
                   AND status IN ('queued','running','cancel_requested')
                 ORDER BY created_at DESC, rowid DESC
            """, (uid, jobs.now_iso())).fetchall()
    except sqlite3.Error:
        return []
    return [dict(row, label=LABELS.get(row["job_type"], "Background task")) for row in rows]


def missing_items(book):
    from . import recipe_edit_service as edit
    ingredients = edit.load_recipe_ingredients()
    items = []
    for row in book.get("recipes", []):
        url = row["url"]
        meta = ingredients.get(edit.normalize_recipe_url_key(url), {})
        if row.get("cover_image") or meta.get("cover_image"):
            continue
        doc = edit.load_recipe_output_metadata(url)
        if doc and not doc.get("cover_image"):
            items.append({"url": url, "name": row.get("name") or doc.get("recipe_title") or "Untitled recipe"})
    return items


def queue_images(job_id, payload, urls):
    from .job_tasks import enqueue_followup_job
    if not urls:
        return
    try:
        outcome = enqueue_followup_job("dish-images", {
            "source_job_id": job_id, "recipe_urls": urls,
            "cookbook_id": payload.get("cookbook_id"), "cookbook_name": payload.get("cookbook_name"),
            "mute_import": bool(payload.get("mute_import")),
        }, total_items=len(urls))
        if not outcome.get("queued"):
            jobs.append_job_warning(job_id, outcome.get("error") or "Images could not be queued.")
    except Exception:
        jobs.append_job_warning(job_id, "Images could not be queued. Try Generate missing images in the cookbook.")


def generate_images(job_id, payload):
    from . import recipe_edit_service as edit, cookbook_service as books
    from .job_tasks import ensure_not_cancelled, JobCancelled
    book = books.find_cookbook(books.load_cookbooks(), payload.get("cookbook_id"))
    if not book:
        return jobs.fail_job(job_id, "This cookbook is no longer available.")
    allowed = {item["url"]: item["name"] for item in missing_items(book)}
    urls = list(dict.fromkeys(payload.get("recipe_urls", [])))
    saved, skipped, failed = [], 0, 0
    for index, url in enumerate(urls):
        ensure_not_cancelled(job_id)
        jobs.update_job_progress(job_id, current_step=f"Dish {index + 1} of {len(urls)} · {allowed.get(url, 'Checking image')}",
                                 progress_percent=round(100 * index / len(urls)))
        if url not in allowed:
            skipped += 1
        else:
            try:
                result = edit.generate_recipe_cover_image({"url": url, "overwrite": False})
                if result.get("ok"):
                    saved.append(url)
                elif result.get("cover_image"):
                    skipped += 1
                else:
                    failed += 1
                    if failed == 1:
                        jobs.append_job_warning(job_id, result.get("error") or "Image generation failed.")
            except JobCancelled:
                raise
            except Exception:
                failed += 1
                if failed == 1:
                    jobs.append_job_warning(job_id, "Image generation failed. Check your image settings.")
        jobs.update_job_progress(job_id, completed_items=len(saved), failed_items=failed,
                                 result_payload={"created_count": len(saved), "existing_count": skipped})
    result = {"created_count": len(saved), "existing_count": skipped, "recipe_urls": saved,
              "destination_id": book["id"], "destination_name": book["name"]}
    if not saved and failed:
        return jobs.fail_job(job_id, "No images were generated. Check your image settings.", result_payload=result)
    return jobs.complete_job(job_id, result_payload=result)
