"""One completion summary for progress, cookbook and personal inbox views."""
from contextlib import closing
from pathlib import Path
import sqlite3

from . import job_service as jobs


def import_summary(job):
    data = job.get("input_payload") or {}
    result = job.get("result_payload") or {}
    if result.get("read_text_only"):
        return None  # A scan still needs review before a recipe is saved.
    menu = job["job_type"] == "menu-import" or jobs.import_payload_is_menu(data)
    book = str(result.get("destination_id") or data.get("cookbook_id") or "").strip()
    name = str(result.get("destination_name") or data.get("cookbook_name") or "").strip()
    if name.casefold() == book.casefold():
        name = name.replace("-", " ").replace("_", " ")
    status = job["status"]
    saved = int(result.get("created_count", job.get("completed_items")) or 0)
    duplicates = int(result.get("existing_count") or 0)
    failed = int(job.get("failed_items") or result.get("failed_items") or 0)
    sections = int(result.get("menu_sections_found") or 0)
    images = job["job_type"] == "dish-images"
    kind = "Image" if images else "Menu" if menu else "Recipe"
    if status == "cancelled":
        outcome, title = "cancelled", f"{kind} import cancelled"
    elif failed or status == "failed" or result.get("partial_failure"):
        outcome, title = ("partial", f"{kind} import partially complete") if saved else ("failed", f"{kind} import failed")
    elif not saved and duplicates:
        outcome, title = "duplicates", "Everything was already imported"
    else:
        outcome, title = "success", f"{kind} import complete"
    if images:
        title = {"success": "Dish images generated", "partial": "Some images failed",
                 "failed": "Image generation failed", "cancelled": "Image generation cancelled",
                 "duplicates": "All dishes already have images"}[outcome]
    unit = "image" if images else "menu item" if menu else "recipe"
    details = [f"{saved} {unit}{'' if saved == 1 else 's'} saved"]
    if sections:
        details.append(f"{sections} section{'' if sections == 1 else 's'}")
    if result.get("linked_count") is not None:
        details.append(f'{result["linked_count"]} linked')
    if result.get("photo_count"):
        details.append(f'{result["photo_count"]} restaurant photos')
    if result.get("finish_menu"):
        for field, noun, action in (("recipe_inference_completed", "recipe", " ready"),
                                    ("nutrition_completed", "nutrition estimate", ""),
                                    ("images_generated", "image", " generated"),
                                    ("pdfs_completed", "PDF", " published")):
            count = result.get(field)
            if count:
                details.append(f"{count} {noun}{'' if count == 1 else 's'}{action}")
    if result.get("missing_images"):
        details.append(f'{result["missing_images"]} missing images')
    if duplicates:
        details.append(f"{duplicates} already imported" if not images else f"{duplicates} skipped")
    if failed or outcome == "partial":
        if result.get("finish_menu"):
            details.append(f"{failed or 1} {'need' if failed > 1 else 'needs'} attention")
            details.extend(result.get("incomplete_stages") or [])
        else:
            details.append(f"{failed or 1} failed")
    description = " · ".join(filter(None, [name, *details]))
    return dict(origin=data.get("import_origin"), cookbook_id=book, cookbook_name=name,
                menu=menu, outcome=outcome, saved=saved, failed=failed, sections=sections,
                duplicates=duplicates, title=title, description=description)


def finished_imports(uid):
    """Read retained personal jobs without running queue cleanup or loading recipe bodies."""
    path = Path(jobs.JOBS_DB_PATH)
    if not uid or not path.exists():
        return []
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("""
                SELECT id, job_type, status, completed_at, completed_items, failed_items, input_payload,
                       json_object(
                           'destination_name', json_extract(result_payload, '$.destination_name'),
                           'destination_id', json_extract(result_payload, '$.destination_id'),
                           'read_text_only', json_extract(result_payload, '$.read_text_only'),
                           'created_count', coalesce(json_extract(result_payload, '$.created_count'), completed_items),
                           'existing_count', json_extract(result_payload, '$.existing_count'),
                           'linked_count', json_extract(result_payload, '$.linked_count'),
                           'missing_images', json_extract(result_payload, '$.missing_images'),
                           'photo_count', json_extract(result_payload, '$.photo_count'),
                           'finish_menu', json_extract(result_payload, '$.finish_menu'),
                           'incomplete_stages', json_extract(result_payload, '$.incomplete_stages'),
                           'recipe_inference_completed', json_extract(result_payload, '$.recipe_inference_completed'),
                           'nutrition_completed', json_extract(result_payload, '$.nutrition_completed'),
                           'images_generated', json_extract(result_payload, '$.images_generated'),
                           'pdfs_completed', json_extract(result_payload, '$.pdfs_completed'),
                           'auto_enrich', json_extract(result_payload, '$.auto_enrich'),
                           'generate_dish_images', json_extract(result_payload, '$.generate_dish_images'),
                           'partial_failure', json_extract(result_payload, '$.partial_failure'),
                           'menu_sections_found', json_extract(result_payload, '$.menu_sections_found')
                       ) AS result_payload
                  FROM jobs WHERE user_id=? AND guest_session_id IS NULL AND expires_at>?
                   AND job_type IN ('menu-import','recipe-import','doc-photo-import','dish-images')
                   AND status IN ('completed','failed','cancelled') AND completed_at IS NOT NULL
                   AND (job_type='dish-images' OR json_extract(input_payload, '$.import_origin') IS NOT NULL)
                   AND coalesce(json_extract(input_payload, '$.mute_import'), 0) = 0
                 ORDER BY completed_at DESC, rowid DESC LIMIT 100
            """, (uid, jobs.now_iso())).fetchall()
    except (OSError, sqlite3.Error):
        return []
    return [dict(row, input_payload=jobs.json_loads(row["input_payload"], {}),
                 result_payload=jobs.json_loads(row["result_payload"], {})) for row in rows]
