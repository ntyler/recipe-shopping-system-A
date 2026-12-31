import hashlib
import json
import os
import sqlite3
import threading
import uuid
from urllib.parse import parse_qs
from urllib.parse import unquote
from urllib.parse import urlparse
from contextlib import contextmanager
from datetime import datetime
from datetime import timedelta
from pathlib import Path

from PushShoppingList.services.recipe_url_service import normalize_recipe_url_key
from PushShoppingList.services.recipe_url_service import recipe_edit_page_url
from PushShoppingList.services.storage_service import PACKAGE_DIR


JOB_STATUSES = {"queued", "running", "cancel_requested", "completed", "failed", "cancelled"}
ACTIVE_JOB_STATUSES = {"queued", "running", "cancel_requested"}
TERMINAL_JOB_STATUSES = {"completed", "failed", "cancelled"}
CANCEL_REQUESTED_JOB_STATUSES = {"cancel_requested", "cancelled"}
DEFAULT_JOB_RETENTION_HOURS = 168
DEFAULT_GUEST_JOB_RETENTION_HOURS = 24
DEFAULT_JOB_TIMEOUT_MINUTES = 180
DEFAULT_MENU_AI_LOCK_STALE_MINUTES = 30
DEFAULT_QUEUED_LIMIT_PER_OWNER_TYPE = 5
DEFAULT_MENU_GENERATE_MAX_DEFER_ATTEMPTS = 30
ACTIVE_LIMITS_BY_KEY = {
    "menu-import": 1,
    "menu-ai": 3,
    "menu-heavy": 1,
    "dish-images": 1,
    "cookbook-routine": 1,
    "recipe-import": 2,
    "recipe-discovery": 1,
    "ingredient-assessment": 1,
    "food-question": 1,
    "media-import": 1,
}
RECIPE_RESULT_JOB_TYPES = {
    "recipe-import",
    "doc-photo-import",
    "menu-import",
    "menu-generate-recipes",
    "menu-deferred-heavy-tasks",
}
RECIPE_RESULT_URL_LIST_KEYS = (
    "recipe_urls",
    "created_urls",
    "created_recipe_urls",
    "generated_recipe_urls",
    "committed_recipe_urls",
    "successful_urls",
)
RECIPE_PDF_JOB_TYPES = {
    "publish-recipe-pdf",
    "create-recipe-pdf",
    "upload-generated-pdf",
}

JOBS_DB_PATH = Path(
    os.getenv("SHOPPING_APP_JOBS_DB", PACKAGE_DIR / "user_data" / "jobs.sqlite3")
)
JOBS_DB_LOCK = threading.RLock()


class GuestJobWriteFencedError(RuntimeError):
    """Raised when a tombstoned guest attempts to enqueue new work."""


JOB_SCHEMA_ADDITIONAL_COLUMNS = {
    "plan_snapshot": "TEXT",
    "queue_name": "TEXT NOT NULL DEFAULT ''",
    "attempts": "INTEGER NOT NULL DEFAULT 0",
    "model_used": "TEXT NOT NULL DEFAULT ''",
    "model_source": "TEXT NOT NULL DEFAULT ''",
    "model_env_var_used": "TEXT NOT NULL DEFAULT ''",
    "worker_id": "TEXT NOT NULL DEFAULT ''",
    "finished_at": "TEXT",
}


def utc_now():
    return datetime.utcnow().replace(microsecond=0)


def now_iso():
    return utc_now().isoformat() + "Z"


def parse_iso_datetime(value):
    try:
        return datetime.fromisoformat(str(value or "").replace("Z", ""))
    except ValueError:
        return None


def env_int(name, default_value, minimum=1):
    try:
        value = int(os.getenv(name, str(default_value)))
    except (TypeError, ValueError):
        return default_value
    return max(minimum, value)


def job_retention_hours(guest=False):
    if guest:
        return env_int("GUEST_JOB_RETENTION_HOURS", DEFAULT_GUEST_JOB_RETENTION_HOURS)
    return env_int("JOB_RETENTION_HOURS", DEFAULT_JOB_RETENTION_HOURS)


def job_timeout_minutes():
    return env_int("JOB_TIMEOUT_MINUTES", DEFAULT_JOB_TIMEOUT_MINUTES)


def menu_ai_lock_stale_minutes():
    return env_int("MENU_AI_LOCK_STALE_MINUTES", DEFAULT_MENU_AI_LOCK_STALE_MINUTES)


def stale_lock_timeout_seconds(limit_key=""):
    limit_key = str(limit_key or "").strip()
    if limit_key == "menu-ai":
        return max(60, menu_ai_lock_stale_minutes() * 60)
    return max(60, job_timeout_minutes() * 60)


def json_dumps(value):
    return json.dumps(value if value is not None else {}, ensure_ascii=False, sort_keys=True)


def json_loads(value, fallback):
    try:
        parsed = json.loads(value or "")
    except (TypeError, ValueError, json.JSONDecodeError):
        return fallback
    return parsed if parsed is not None else fallback


@contextmanager
def _guest_job_write_guard(guest_session_id):
    """Order one guest job mutation with the durable purge tombstone.

    Jobs live in a separate SQLite database, so their row mutation cannot join
    the purge transaction. Holding an application-database ``BEGIN IMMEDIATE``
    reservation through the jobs commit supplies the cross-process ordering:
    a following purge sees and deletes the committed job, while a following
    job mutation sees the purge tombstone and is rejected or cancelled.

    A JSON-only deployment has no application database. In that case this
    guard does not open SQLite, create a database, or install schema.
    """

    guest_session_id = str(guest_session_id or "").strip()
    if not guest_session_id:
        yield False
        return
    if "\x00" in guest_session_id:
        raise GuestJobWriteFencedError("Guest job ownership is invalid.")

    from PushShoppingList.services import application_data_service as application_data

    application_path = Path(application_data.application_data_db_path())
    if not application_path.is_file():
        yield False
        return

    connection = None
    with application_data.APPLICATION_DATA_LOCK:
        try:
            # mode=rw is intentional: a disappearing/missing application DB
            # must fail closed rather than being recreated by an ordinary job.
            uri = "%s?mode=rw" % application_path.resolve().as_uri()
            connection = sqlite3.connect(uri, uri=True, timeout=30)
            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN IMMEDIATE")
            tombstone_table = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'guest_tombstones'"
            ).fetchone()
            fenced = False
            if tombstone_table is not None:
                columns = {
                    str(row["name"])
                    for row in connection.execute(
                        "PRAGMA table_info(guest_tombstones)"
                    ).fetchall()
                }
                if not {"guest_session_id", "lifecycle_state"}.issubset(columns):
                    raise GuestJobWriteFencedError(
                        "Guest purge fence schema is incomplete."
                    )
                row = connection.execute(
                    """
                    SELECT lifecycle_state
                      FROM guest_tombstones
                     WHERE guest_session_id = ?
                     LIMIT 1
                    """,
                    (guest_session_id,),
                ).fetchone()
                fenced = bool(
                    row
                    and str(row["lifecycle_state"] or "") in {"purging", "purged"}
                )
        except GuestJobWriteFencedError:
            if connection is not None:
                connection.rollback()
                connection.close()
            raise
        except sqlite3.Error as exc:
            if connection is not None:
                connection.rollback()
                connection.close()
            raise GuestJobWriteFencedError(
                "Guest purge fence could not be verified."
            ) from exc

        try:
            yield fenced
        except BaseException:
            connection.rollback()
            raise
        else:
            try:
                connection.commit()
            except sqlite3.Error as exc:
                connection.rollback()
                raise GuestJobWriteFencedError(
                    "Guest job ordering transaction could not commit."
                ) from exc
        finally:
            connection.close()


@contextmanager
def jobs_connection(db_path=None):
    resolved_path = Path(db_path) if db_path is not None else Path(JOBS_DB_PATH)
    resolved_path.parent.mkdir(parents=True, exist_ok=True)
    with JOBS_DB_LOCK:
        connection = sqlite3.connect(str(resolved_path), timeout=30)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            ensure_jobs_schema(connection)
            yield connection
            connection.commit()
        finally:
            connection.close()


@contextmanager
def _ordered_jobs_connection(*, guest_session_id="", job_id="", db_path=None):
    """Yield a jobs transaction under the exact guest purge reservation."""

    guest_session_id = str(guest_session_id or "").strip()
    job_id = str(job_id or "").strip()
    if not guest_session_id and job_id:
        # Job ownership is immutable. Resolve it without holding JOBS_DB_LOCK
        # while acquiring the application-database reservation, then re-read
        # the job under the ordered jobs transaction in the caller.
        with jobs_connection(db_path) as lookup_connection:
            owner = lookup_connection.execute(
                "SELECT guest_session_id FROM jobs WHERE id = ?", (job_id,)
            ).fetchone()
        if owner is not None:
            guest_session_id = str(owner["guest_session_id"] or "").strip()

    with _guest_job_write_guard(guest_session_id) as fenced:
        with jobs_connection(db_path) as connection:
            yield connection, fenced, guest_session_id


def ensure_jobs_schema(connection):
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY,
            user_id TEXT,
            guest_session_id TEXT,
            job_type TEXT NOT NULL,
            status TEXT NOT NULL,
            current_step TEXT NOT NULL,
            progress_percent INTEGER NOT NULL DEFAULT 0,
            total_items INTEGER NOT NULL DEFAULT 0,
            completed_items INTEGER NOT NULL DEFAULT 0,
            failed_items INTEGER NOT NULL DEFAULT 0,
            input_payload TEXT NOT NULL DEFAULT '{}',
            result_payload TEXT NOT NULL DEFAULT '{}',
            error_message TEXT NOT NULL DEFAULT '',
            warning_messages TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL,
            started_at TEXT,
            updated_at TEXT NOT NULL,
            completed_at TEXT,
            expires_at TEXT NOT NULL,
            rq_job_id TEXT,
            retry_of TEXT
        )
        """
    )
    existing_columns = {
        row["name"]
        for row in connection.execute("PRAGMA table_info(jobs)").fetchall()
    }
    for column_name, column_sql in JOB_SCHEMA_ADDITIONAL_COLUMNS.items():
        if column_name in existing_columns:
            continue
        connection.execute(f"ALTER TABLE jobs ADD COLUMN {column_name} {column_sql}")

    connection.execute("CREATE INDEX IF NOT EXISTS idx_jobs_owner_user ON jobs(user_id)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_jobs_owner_guest ON jobs(guest_session_id)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_jobs_updated_at ON jobs(updated_at)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_jobs_expires_at ON jobs(expires_at)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_jobs_queue_status ON jobs(queue_name, status)")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_jobs_owner_type_status ON jobs(user_id, guest_session_id, job_type, status)")


def normalize_job_type(job_type):
    return str(job_type or "").strip().lower().replace("_", "-")


def normalize_status(status):
    status = str(status or "").strip().lower()
    return status if status in JOB_STATUSES else "queued"


def import_payload_is_menu(payload):
    payload = payload if isinstance(payload, dict) else {}
    mode = str(
        payload.get("import_mode")
        or payload.get("extraction_mode")
        or payload.get("mode")
        or ""
    ).strip().lower()
    return mode in {"menu", "menu_extract", "menu-extract"}


def upload_payload_is_image(payload):
    payload = payload if isinstance(payload, dict) else {}
    upload_mode = str(payload.get("upload_mode") or "").strip().lower()
    source_type = str(payload.get("source_type") or payload.get("import_source_type") or "").strip().lower()
    content_type = str(payload.get("content_type") or "").strip().lower()
    filename = str(payload.get("filename") or "").strip().lower()
    return bool(
        upload_mode == "image"
        or source_type == "image"
        or content_type.startswith("image/")
        or filename.endswith((".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif"))
    )


def job_limit_key(job_type, input_payload=None):
    job_type = normalize_job_type(job_type)
    payload = input_payload if isinstance(input_payload, dict) else {}
    if job_type == "menu-import":
        return "menu-import"
    if job_type == "menu-generate-recipes":
        return "menu-ai"
    if job_type == "menu-deferred-heavy-tasks":
        return "menu-heavy"
    if job_type == "cookbook-infer-missing-details":
        return "cookbook-routine"
    if job_type == "recipe-import":
        return "recipe-import"
    if job_type == "doc-photo-import":
        return "menu-import" if import_payload_is_menu(payload) else "media-import"
    return job_type


def active_limit_for_job(job_type, input_payload=None):
    if job_limit_key(job_type, input_payload) == "menu-ai":
        return env_int("MAX_PARALLEL_MENU_AI_JOBS", ACTIVE_LIMITS_BY_KEY["menu-ai"], minimum=1)
    return ACTIVE_LIMITS_BY_KEY.get(job_limit_key(job_type, input_payload), 0)


def queued_limit_per_owner_type():
    return env_int(
        "JOB_QUEUE_MAX_QUEUED_PER_USER_TYPE",
        DEFAULT_QUEUED_LIMIT_PER_OWNER_TYPE,
        minimum=1,
    )


def owner_identity(user_id="", guest_session_id=""):
    user_id = str(user_id or "").strip()
    guest_session_id = str(guest_session_id or "").strip()
    if guest_session_id:
        return "guest", guest_session_id
    return "user", user_id


def owner_where_clause(user_id="", guest_session_id=""):
    owner_type, owner_value = owner_identity(user_id, guest_session_id)
    if owner_type == "guest":
        return "guest_session_id = ?", (owner_value,)
    return "COALESCE(user_id, '') = ?", (owner_value,)


def _row_limit_key(row):
    payload = json_loads(row["input_payload"], {}) if row else {}
    return job_limit_key(row["job_type"], payload)


def _owner_jobs_by_status(connection, user_id="", guest_session_id="", statuses=None):
    statuses = [normalize_status(status) for status in (statuses or []) if str(status or "").strip()]
    if not statuses:
        statuses = ["queued", "running"]
    owner_clause, owner_args = owner_where_clause(user_id, guest_session_id)
    placeholders = ", ".join("?" for _ in statuses)
    return connection.execute(
        f"""
        SELECT *
          FROM jobs
         WHERE {owner_clause}
           AND status IN ({placeholders})
         ORDER BY created_at ASC
        """,
        (*owner_args, *statuses),
    ).fetchall()


def owner_job_count_for_limit_key(
    user_id="",
    guest_session_id="",
    limit_key="",
    statuses=None,
    exclude_job_id="",
    connection=None,
):
    limit_key = str(limit_key or "").strip()
    exclude_job_id = str(exclude_job_id or "").strip()

    def count_rows(active_connection):
        rows = _owner_jobs_by_status(
            active_connection,
            user_id=user_id,
            guest_session_id=guest_session_id,
            statuses=statuses,
        )
        return sum(
            1
            for row in rows
            if str(row["id"] or "") != exclude_job_id and _row_limit_key(row) == limit_key
        )

    if connection is not None:
        return count_rows(connection)

    with jobs_connection() as active_connection:
        return count_rows(active_connection)


def queued_limit_status(user_id="", guest_session_id="", job_type="", input_payload=None):
    limit_key = job_limit_key(job_type, input_payload)
    queued_count = owner_job_count_for_limit_key(
        user_id=user_id,
        guest_session_id=guest_session_id,
        limit_key=limit_key,
        statuses=["queued"],
    )
    limit = queued_limit_per_owner_type()
    if queued_count >= limit:
        return {
            "ok": False,
            "limit_key": limit_key,
            "limit": limit,
            "queued_count": queued_count,
            "message": (
                "You already have several jobs queued for this import type. "
                "Let one finish or cancel an older queued job before starting another."
            ),
        }
    return {
        "ok": True,
        "limit_key": limit_key,
        "limit": limit,
        "queued_count": queued_count,
        "message": "",
    }


def new_job_id():
    return uuid.uuid4().hex


def row_to_job(row):
    if not row:
        return None

    job = dict(row)
    job.pop("plan_snapshot", None)
    job["input_payload"] = json_loads(job.get("input_payload"), {})
    job["result_payload"] = json_loads(job.get("result_payload"), {})
    job["warning_messages"] = json_loads(job.get("warning_messages"), [])
    return job


def _first_text(*values):
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return ""


def _safe_source_label(value):
    text = str(value or "").strip()
    if not text:
        return ""
    parsed = urlparse(text)
    if parsed.scheme and parsed.netloc:
        return text
    return Path(text).name or text


def _humanized_menu_item_token(token):
    text = unquote(str(token or "").strip())
    if not text:
        return ""

    prefix = "menu-item-"
    if text.lower().startswith(prefix):
        remainder = text[len(prefix):]
        parts = remainder.split("-", 1)
        if len(parts) == 2 and parts[0].isdigit():
            text = parts[1]
        else:
            text = remainder

    text = " ".join(text.replace("_", " ").replace("-", " ").split())
    if not text:
        return ""

    words = [
        word[:1].upper() + word[1:] if word.islower() else word
        for word in text.split(" ")
    ]
    return " ".join(words).strip()


def menu_item_label_from_url(value):
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        parsed = urlparse(text)
    except ValueError:
        return ""

    query = parse_qs(parsed.query or "")
    for key in ("menu_item", "menuItemIdInput", "menu_item_id"):
        values = query.get(key) or []
        if values:
            label = _humanized_menu_item_token(values[0])
            if label:
                return label

    if parsed.scheme == "menu-item":
        label = _humanized_menu_item_token(Path(parsed.path).name or parsed.netloc)
        if label:
            return label

    return ""


def _append_source_item(items, seen, source_type, value, detail=""):
    label = _safe_source_label(value)
    if not label:
        return

    key = (source_type, label)
    if key in seen:
        return

    item = {
        "type": source_type,
        "label": label,
        "detail": str(detail or "").strip(),
    }
    if source_type == "url":
        item["url"] = str(value or "").strip()
    seen.add(key)
    items.append(item)


def _append_recipe_source_item(items, seen, value, detail="menu item", label=None, user_id=""):
    label = _safe_source_label(label) or menu_item_label_from_url(value) or _safe_source_label(value)
    if not label:
        return

    recipe_url = str(value or "").strip()
    key = ("recipe", recipe_url or label)
    if key in seen:
        return

    seen.add(key)
    items.append({
        "type": "recipe",
        "label": label,
        "detail": str(detail or "").strip(),
        "url": recipe_edit_page_url(recipe_url, viewer_user_id=user_id),
        "recipe_url": recipe_url,
    })


def job_source_items(job):
    input_payload = job.get("input_payload") if isinstance(job.get("input_payload"), dict) else {}
    items = []
    seen = set()
    job_type = normalize_job_type(job.get("job_type"))

    if job_type in {"menu-generate-recipes", "menu-deferred-heavy-tasks", "cookbook-infer-missing-details"}:
        menu_recipe_urls = []
        recipe_names = input_payload.get("recipe_names") if isinstance(input_payload.get("recipe_names"), dict) else {}
        for key in ("recipe_urls", "urls"):
            values = input_payload.get(key)
            if isinstance(values, str):
                values = [line.strip() for line in values.splitlines() if line.strip()]
            if isinstance(values, list):
                menu_recipe_urls.extend(str(value or "").strip() for value in values if str(value or "").strip())
        for key in ("recipe_url", "url", "source_url"):
            value = str(input_payload.get(key) or "").strip()
            if value:
                menu_recipe_urls.append(value)
        for recipe_url in menu_recipe_urls:
            _append_recipe_source_item(
                items,
                seen,
                recipe_url,
                label=recipe_names.get(recipe_url),
                user_id=job.get("user_id") or "",
            )
        return items

    urls = input_payload.get("urls")
    if isinstance(urls, str):
        urls = [line.strip() for line in urls.splitlines() if line.strip()]
    if not isinstance(urls, list):
        urls = []
    for url in urls:
        _append_source_item(items, seen, "url", url)

    for key in ("url", "recipe_url", "menu_url", "source_url"):
        _append_source_item(items, seen, "url", input_payload.get(key))

    filename = _first_text(input_payload.get("filename"), input_payload.get("original_filename"))
    if filename:
        _append_source_item(items, seen, "file", filename)

    if not filename and input_payload.get("source_path"):
        _append_source_item(items, seen, "file", Path(str(input_payload.get("source_path"))).name)

    return items


def job_model_details(job):
    input_payload = job.get("input_payload") if isinstance(job.get("input_payload"), dict) else {}
    result_payload = job.get("result_payload") if isinstance(job.get("result_payload"), dict) else {}
    model_env_var = _first_text(
        job.get("model_env_var_used"),
        result_payload.get("model_env_var_used"),
        result_payload.get("model_env_var"),
        input_payload.get("model_env_var_used"),
        input_payload.get("model_env_var"),
    )
    return {
        "model_used": _first_text(
            job.get("model_used"),
            result_payload.get("model_used"),
            result_payload.get("model"),
            input_payload.get("model_used"),
            input_payload.get("model"),
        ),
        "model_source": _first_text(
            job.get("model_source"),
            result_payload.get("model_source"),
            input_payload.get("model_source"),
        ),
        "model_env_var": model_env_var,
        "model_env_var_used": model_env_var,
    }


def queued_position(job):
    if not job or job.get("status") != "queued":
        return None

    queue_name = str(job.get("queue_name") or "").strip()
    if not queue_name:
        return None

    with jobs_connection() as connection:
        row = connection.execute(
            """
            SELECT COUNT(*) AS position
              FROM jobs
             WHERE queue_name = ?
               AND status = 'queued'
               AND created_at <= ?
            """,
            (queue_name, job.get("created_at") or ""),
        ).fetchone()

    position = int(row["position"] or 0) if row else 0
    return position or None


def duration_seconds_between(started_at, finished_at):
    if not started_at or not finished_at:
        return None
    seconds = int((finished_at - started_at).total_seconds())
    return max(0, seconds)


def job_duration_details(job, reference_time=None):
    job = job if isinstance(job, dict) else {}
    reference_time = reference_time or utc_now()
    created = parse_iso_datetime(job.get("created_at") or "")
    started = parse_iso_datetime(job.get("started_at") or "")
    finished = parse_iso_datetime(
        job.get("finished_at")
        or job.get("completed_at")
        or ""
    )
    status = normalize_status(job.get("status"))
    cancel_requested = status == "cancel_requested"
    cancel_requested_at = parse_iso_datetime(job.get("updated_at") or "") if cancel_requested else None
    end = finished or cancel_requested_at or reference_time
    elapsed_seconds = duration_seconds_between(created, end)
    runtime_seconds = duration_seconds_between(started, end)
    queue_wait_seconds = duration_seconds_between(created, started)

    return {
        "duration_seconds": elapsed_seconds if status in TERMINAL_JOB_STATUSES and finished else None,
        "elapsed_seconds": elapsed_seconds,
        "runtime_seconds": runtime_seconds,
        "queue_wait_seconds": queue_wait_seconds,
    }


def recipe_url_from_result_link(link):
    if not isinstance(link, dict):
        return ""

    recipe_url = _first_text(
        link.get("recipe_url"),
        link.get("source_url"),
    )
    if recipe_url:
        return recipe_url

    href = str(link.get("url") or "").strip()
    if not href:
        return ""
    parsed = urlparse(href)
    if parsed.path.rstrip("/") != "/recipe/edit":
        return ""
    return _first_text(*(parse_qs(parsed.query or "").get("url") or []))


def job_recipe_result_urls(job):
    if normalize_job_type((job or {}).get("job_type")) not in RECIPE_RESULT_JOB_TYPES:
        return []

    result = job.get("result_payload") if isinstance(job.get("result_payload"), dict) else {}
    candidates = []
    for key in RECIPE_RESULT_URL_LIST_KEYS:
        values = result.get(key)
        if isinstance(values, list):
            candidates.extend(values)

    recipes = result.get("recipes")
    if isinstance(recipes, list):
        candidates.extend(
            _first_text(
                recipe.get("recipe_url"),
                recipe.get("source_url"),
                recipe.get("url"),
            )
            for recipe in recipes
            if isinstance(recipe, dict)
        )

    links = result.get("links")
    if isinstance(links, list):
        candidates.extend(recipe_url_from_result_link(link) for link in links)

    urls = []
    seen = set()
    for candidate in candidates:
        value = str(candidate or "").strip()
        key = normalize_recipe_url_key(value)
        if not key or key in seen:
            continue
        seen.add(key)
        urls.append(value)
    return urls


def recipe_result_payload_for_client(job, existing_recipe_urls=None):
    result = job.get("result_payload") if isinstance(job.get("result_payload"), dict) else {}
    if existing_recipe_urls is None:
        return result

    recipe_urls = job_recipe_result_urls(job)
    if not recipe_urls:
        return result

    existing_keys = {
        normalize_recipe_url_key(url)
        for url in existing_recipe_urls
        if normalize_recipe_url_key(url)
    }
    deleted_urls = [
        url
        for url in recipe_urls
        if normalize_recipe_url_key(url) not in existing_keys
    ]
    deleted_keys = {
        normalize_recipe_url_key(url)
        for url in deleted_urls
        if normalize_recipe_url_key(url)
    }
    payload = {
        **result,
        "recipe_result_count": len(recipe_urls),
        "available_recipe_result_count": len(recipe_urls) - len(deleted_urls),
        "deleted_recipe_count": len(deleted_urls),
        "deleted_recipe_urls": deleted_urls,
    }

    links = result.get("links")
    if isinstance(links, list):
        payload["links"] = [
            {
                **link,
                "recipe_deleted": (
                    normalize_recipe_url_key(recipe_url_from_result_link(link)) in deleted_keys
                ),
            }
            if isinstance(link, dict) and recipe_url_from_result_link(link)
            else link
            for link in links
        ]
    return payload


def job_recipe_reference_url(job):
    job = job if isinstance(job, dict) else {}
    input_payload = job.get("input_payload") if isinstance(job.get("input_payload"), dict) else {}
    result_payload = job.get("result_payload") if isinstance(job.get("result_payload"), dict) else {}
    return _first_text(
        input_payload.get("recipe_url"),
        input_payload.get("url"),
        input_payload.get("source_url"),
        result_payload.get("recipe_url"),
        result_payload.get("url"),
        result_payload.get("source_url"),
    )


def mark_recipe_pdf_result_cleanup(
    recipe_url,
    cleanup_result,
    user_id="",
    guest_session_id="",
):
    recipe_key = normalize_recipe_url_key(recipe_url)
    if not recipe_key:
        return 0

    cleanup_result = cleanup_result if isinstance(cleanup_result, dict) else {}
    cleanup_ok = bool(cleanup_result.get("ok"))
    cleanup_error = str(cleanup_result.get("error") or "").strip()
    result_status = "deleted_with_recipe" if cleanup_ok else "cleanup_failed"
    deleted_at = now_iso()
    owner_clause, owner_args = owner_where_clause(
        user_id=user_id,
        guest_session_id=guest_session_id,
    )
    placeholders = ", ".join("?" for _ in RECIPE_PDF_JOB_TYPES)

    with jobs_connection() as connection:
        rows = connection.execute(
            f"""
            SELECT *
              FROM jobs
             WHERE {owner_clause}
               AND job_type IN ({placeholders})
            """,
            (*owner_args, *sorted(RECIPE_PDF_JOB_TYPES)),
        ).fetchall()
        updated_count = 0

        for row in rows:
            job = row_to_job(row)
            if normalize_recipe_url_key(job_recipe_reference_url(job)) != recipe_key:
                continue

            result_payload = (
                job.get("result_payload")
                if isinstance(job.get("result_payload"), dict)
                else {}
            )
            next_payload = {
                **result_payload,
                "pdf_result_status": result_status,
                "pdf_deleted_with_recipe": cleanup_ok,
                "pdf_deleted_with_recipe_at": deleted_at if cleanup_ok else "",
                "pdf_cleanup_error": cleanup_error if not cleanup_ok else "",
                "pdf_cleanup_attempted_at": deleted_at,
            }
            links = result_payload.get("links")
            if isinstance(links, list):
                next_payload["links"] = [
                    {
                        **link,
                        "pdf_result_status": result_status,
                        "pdf_deleted_with_recipe": cleanup_ok,
                        "pdf_cleanup_error": cleanup_error if not cleanup_ok else "",
                    }
                    if isinstance(link, dict)
                    else link
                    for link in links
                ]

            connection.execute(
                "UPDATE jobs SET result_payload = ? WHERE id = ?",
                (json_dumps(next_payload), job.get("id") or ""),
            )
            updated_count += 1

    return updated_count


def job_for_client(job, include_input=False, existing_recipe_urls=None):
    if not job:
        return None

    if job.get("job_type") in ("recipe-discovery", "ingredient-assessment", "food-question", "publish-recipe-pdf"):
        # Prompts, optional pantry context and unsaved drafts belong only on the owner endpoint.
        job = {**job, "input_payload": {}, "result_payload": {}}

    input_payload = job.get("input_payload") if isinstance(job.get("input_payload"), dict) else {}
    model_details = job_model_details(job)
    duration_details = job_duration_details(job)
    result_payload = recipe_result_payload_for_client(
        job,
        existing_recipe_urls=existing_recipe_urls,
    )
    progress_percent = max(0, min(100, int(job.get("progress_percent") or 0)))
    status = normalize_status(job.get("status"))
    current_stage = str(result_payload.get("current_stage") or "").strip()
    stage_label = str(result_payload.get("stage_label") or job.get("current_step") or "").strip()
    if status == "completed":
        current_stage = "complete"
        stage_label = str(job.get("current_step") or "Import complete").strip()
    elif not current_stage and status in {"failed", "cancelled", "cancel_requested"}:
        current_stage = status
    payload = {
        "id": job.get("id", ""),
        "job_id": job.get("id", ""),
        "user_id": job.get("user_id") or "",
        "guest_session_id": job.get("guest_session_id") or "",
        "job_type": job.get("job_type", ""),
        "status": job.get("status", ""),
        "current_step": job.get("current_step", ""),
        "current_stage": current_stage,
        "stage_label": stage_label,
        "progress_percent": progress_percent,
        "percent_complete": progress_percent,
        "total_items": int(job.get("total_items") or 0),
        "completed_items": int(job.get("completed_items") or 0),
        "failed_items": int(job.get("failed_items") or 0),
        "result_payload": result_payload,
        "error_message": job.get("error_message") or "",
        "warning_messages": job.get("warning_messages") or [],
        "created_at": job.get("created_at") or "",
        "started_at": job.get("started_at") or "",
        "updated_at": job.get("updated_at") or "",
        "completed_at": job.get("completed_at") or "",
        "finished_at": job.get("finished_at") or job.get("completed_at") or "",
        "expires_at": job.get("expires_at") or "",
        "queue_name": job.get("queue_name") or "",
        "rq_job_id": job.get("rq_job_id") or "",
        "attempts": int(job.get("attempts") or 0),
        "retry_count": int(job.get("attempts") or 0),
        "worker_id": job.get("worker_id") or "",
        "source_job_id": str(input_payload.get("source_job_id") or "").strip(),
        "queued_position": queued_position(job),
        "retry_of": job.get("retry_of") or "",
        "source_items": job_source_items(job),
        **duration_details,
        **model_details,
    }

    if status in TERMINAL_JOB_STATUSES and (job["job_type"] == "dish-images" or
            (job["job_type"] in ("menu-import", "recipe-import", "doc-photo-import") and input_payload.get("import_origin"))):
        from .import_result_service import import_summary
        payload["import_summary"] = import_summary(job)
    if include_input:
        payload["input_payload"] = job.get("input_payload") or {}

    return payload


def create_job(
    job_type,
    input_payload=None,
    user_id="",
    guest_session_id="",
    total_items=0,
    retry_of="",
    queue_name="",
    job_id="",
):
    job_type = normalize_job_type(job_type)
    user_id = str(user_id or "").strip()
    guest_session_id = str(guest_session_id or "").strip()
    queue_name = str(queue_name or "").strip()
    created_at = now_iso()
    expires_at = (utc_now() + timedelta(hours=job_retention_hours(bool(guest_session_id)))).isoformat() + "Z"
    job_id = str(job_id or "").strip() or new_job_id()
    # Never accept a plan, grant or login ID from the job input or retry payload.
    from . import entitlement_service as access
    policy = access.current_policy(user_id) if user_id and not guest_session_id else None
    access.check_job(policy, job_type, input_payload or {}, total_items)

    with _ordered_jobs_connection(guest_session_id=guest_session_id) as (
        connection,
        fenced,
        _guarded_guest_session_id,
    ):
        if fenced:
            raise GuestJobWriteFencedError(
                "Guest session is being purged and cannot accept new jobs."
            )
        connection.execute(
            """
            INSERT INTO jobs (
                id, user_id, guest_session_id, job_type, status, current_step,
                progress_percent, total_items, completed_items, failed_items,
                input_payload, result_payload, error_message, warning_messages,
                created_at, started_at, updated_at, completed_at, expires_at,
                rq_job_id, retry_of, queue_name, plan_snapshot
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job_id,
                user_id or None,
                guest_session_id or None,
                job_type,
                "queued",
                "Queued",
                0,
                int(total_items or 0),
                0,
                0,
                json_dumps(input_payload or {}),
                json_dumps({}),
                "",
                json_dumps([]),
                created_at,
                None,
                created_at,
                None,
                expires_at,
                None,
                str(retry_of or "").strip() or None,
                queue_name,
                json_dumps(policy) if policy else None,
            ),
        )

    return get_job(job_id)


def get_job(job_id):
    job_id = str(job_id or "").strip()
    if not job_id:
        return None

    with jobs_connection() as connection:
        row = connection.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return row_to_job(row)


def update_job(job_id, **fields):
    job_id = str(job_id or "").strip()
    if not job_id:
        return None

    allowed = {
        "status",
        "current_step",
        "progress_percent",
        "total_items",
        "completed_items",
        "failed_items",
        "input_payload",
        "result_payload",
        "error_message",
        "warning_messages",
        "started_at",
        "completed_at",
        "finished_at",
        "expires_at",
        "rq_job_id",
        "retry_of",
        "queue_name",
        "attempts",
        "model_used",
        "model_source",
        "model_env_var_used",
        "worker_id",
    }
    updates = {}

    for key, value in fields.items():
        if key not in allowed:
            continue
        if key == "status":
            value = normalize_status(value)
        if key in {"input_payload", "result_payload"}:
            value = json_dumps(value or {})
        if key == "warning_messages":
            value = json_dumps(value or [])
        if key == "attempts":
            value = max(0, int(value or 0))
        updates[key] = value

    updates["updated_at"] = now_iso()

    assignments = ", ".join(f"{key} = ?" for key in updates)
    values = list(updates.values()) + [job_id]

    with jobs_connection() as connection:
        # A late worker must not resurrect a PDF job after a timeout or cancellation.
        condition = ""
        if updates.get("status") in ("completed", "failed"):
            condition = (" AND (job_type <> 'publish-recipe-pdf' "
                         "OR status IN ('queued', 'running'))")
        connection.execute(f"UPDATE jobs SET {assignments} WHERE id = ?{condition}", values)

    return get_job(job_id)


def append_job_warning(job_id, message):
    message = str(message or "").strip()
    if not message:
        return get_job(job_id)

    job = get_job(job_id)
    if not job:
        return None

    warnings = job.get("warning_messages") if isinstance(job.get("warning_messages"), list) else []
    warnings.append(message)
    return update_job(job_id, warning_messages=warnings)


def start_job(job_id, current_step="Starting"):
    if job_cancelled(job_id):
        return get_job(job_id)

    job = get_job(job_id) or {}
    return update_job(
        job_id,
        status="running",
        current_step=current_step,
        started_at=job.get("started_at") or now_iso(),
        progress_percent=1,
        attempts=int(job.get("attempts") or 0) + 1,
    )


def active_limit_wait_message(limit_key):
    labels = {
        "menu-import": "menu import",
        "menu-ai": "menu recipe inference",
        "menu-heavy": "menu PDF/nutrition routine",
        "cookbook-routine": "cookbook inference routine",
        "recipe-import": "recipe import",
        "media-import": "media or vision import",
    }
    label = labels.get(limit_key, "job")
    return f"Queued behind your active {label}. This job will start automatically."


def retry_delay_for_attempts(attempts):
    attempts = max(0, int(attempts or 0))
    return min(60, 5 + (attempts * 5))


def max_defer_attempts_for_job(job_type):
    job_type = normalize_job_type(job_type)
    if job_type == "menu-generate-recipes":
        return env_int(
            "MENU_GENERATE_RECIPES_MAX_DEFER_ATTEMPTS",
            DEFAULT_MENU_GENERATE_MAX_DEFER_ATTEMPTS,
            minimum=1,
        )
    return 0


def job_row_age_seconds(row, reference_time=None):
    if not row:
        return 0
    reference_time = reference_time or utc_now()
    started = parse_iso_datetime(row["started_at"] if "started_at" in row.keys() else "")
    updated = parse_iso_datetime(row["updated_at"] if "updated_at" in row.keys() else "")
    created = parse_iso_datetime(row["created_at"] if "created_at" in row.keys() else "")
    origin = started or updated or created
    if not origin:
        return 0
    return max(0, int((reference_time - origin).total_seconds()))


def job_lock_age_seconds(row, reference_time=None):
    if not row:
        return 0
    reference_time = reference_time or utc_now()
    updated = parse_iso_datetime(row["updated_at"] if "updated_at" in row.keys() else "")
    started = parse_iso_datetime(row["started_at"] if "started_at" in row.keys() else "")
    created = parse_iso_datetime(row["created_at"] if "created_at" in row.keys() else "")
    origin = updated or started or created
    if not origin:
        return 0
    return max(0, int((reference_time - origin).total_seconds()))


def source_menu_import_wait_status(connection, row, payload):
    job_type = normalize_job_type(row["job_type"] if row else "")
    if job_type != "menu-generate-recipes":
        return {}

    source_job_id = str((payload or {}).get("source_job_id") or "").strip()
    if not source_job_id:
        return {}

    source_row = connection.execute("SELECT * FROM jobs WHERE id = ?", (source_job_id,)).fetchone()
    if not source_row:
        return {
            "source_job_id": source_job_id,
            "source_job_status": "missing",
            "waiting": False,
        }

    source_type = normalize_job_type(source_row["job_type"])
    source_status = normalize_status(source_row["status"])
    if source_type == "menu-import" and source_status in ACTIVE_JOB_STATUSES:
        return {
            "source_job_id": source_job_id,
            "source_job_status": source_status,
            "waiting": True,
        }

    return {
        "source_job_id": source_job_id,
        "source_job_status": source_status,
        "waiting": False,
    }


def running_limit_blockers(connection, row, limit_key, exclude_job_id=""):
    owner_clause, owner_args = owner_where_clause(row["user_id"] or "", row["guest_session_id"] or "")
    rows = connection.execute(
        f"""
        SELECT *
          FROM jobs
         WHERE {owner_clause}
           AND status IN ('running', 'cancel_requested')
         ORDER BY started_at ASC, updated_at ASC, created_at ASC
        """,
        owner_args,
    ).fetchall()
    return [
        blocker
        for blocker in rows
        if str(blocker["id"] or "") != str(exclude_job_id or "")
        and _row_limit_key(blocker) == limit_key
    ]


def stale_lock_info_for_row(row, reference_time=None):
    reference_time = reference_time or utc_now()
    limit_key = _row_limit_key(row) if row else ""
    age_seconds = job_lock_age_seconds(row, reference_time=reference_time)
    status = normalize_status(row["status"] if row else "")
    has_finished_marker = bool(row and (row["completed_at"] or row["finished_at"]))
    timeout_seconds = stale_lock_timeout_seconds(limit_key)
    stale = bool(
        not row
        or status in TERMINAL_JOB_STATUSES
        or has_finished_marker
        or age_seconds >= timeout_seconds
    )
    return {
        "lock_owner_job_id": str(row["id"] or "") if row else "",
        "lock_age_seconds": age_seconds,
        "lock_stale": stale,
        "lock_owner_status": status,
        "lock_stale_after_seconds": timeout_seconds,
    }


def cleanup_stale_limit_blockers(connection, blockers, reference_time=None):
    reference_time = reference_time or utc_now()
    active = []
    cleaned = []
    now = now_iso()
    for blocker in blockers or []:
        info = stale_lock_info_for_row(blocker, reference_time=reference_time)
        if not info.get("lock_stale"):
            active.append(blocker)
            continue

        status = normalize_status(blocker["status"])
        if status in {"running", "cancel_requested"}:
            connection.execute(
                """
                UPDATE jobs
                   SET status = 'failed',
                       current_step = 'Stale job lock cleared',
                       error_message = 'This job was marked failed because its running lock became stale.',
                       completed_at = COALESCE(completed_at, ?),
                       finished_at = COALESCE(finished_at, ?),
                       updated_at = ?
                 WHERE id = ?
                   AND status IN ('running', 'cancel_requested')
                """,
                (now, now, now, blocker["id"]),
            )
        cleaned.append(info)
    return active, cleaned


def update_deferred_job_row(connection, job_id, message, attempts, queue_name, now):
    connection.execute(
        """
        UPDATE jobs
           SET current_step = ?,
               attempts = ?,
               queue_name = COALESCE(NULLIF(?, ''), queue_name),
               updated_at = ?
         WHERE id = ?
        """,
        (message, attempts, queue_name, now, job_id),
    )
    return connection.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()


def defer_limit_result(connection, row, attempts, defer_reason, message, queue_name, now, **details):
    max_attempts = max_defer_attempts_for_job(row["job_type"])
    if not max_attempts or attempts <= max_attempts:
        return None

    error = (
        f"Job deferred too many times waiting for {defer_reason}. "
        f"max_defer_attempts={max_attempts}"
    )
    updated = update_deferred_job_row(connection, row["id"], error, attempts, queue_name, now)
    return {
        "started": False,
        "ok": False,
        "defer_limit_exceeded": True,
        "defer_reason": defer_reason,
        "max_defer_attempts": max_attempts,
        "attempts": attempts,
        "error": error,
        "message": message or error,
        "job": row_to_job(updated),
        **details,
    }


def try_start_job(
    job_id,
    current_step="Starting",
    queue_name="",
    model_used="",
    model_source="",
    model_env_var_used="",
    worker_id="",
):
    job_id = str(job_id or "").strip()
    if not job_id:
        return {"started": False, "ok": False, "error": "Job id is required."}

    with _ordered_jobs_connection(job_id=job_id) as (
        connection,
        fenced,
        guarded_guest_session_id,
    ):
        row = connection.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            return {"started": False, "ok": False, "error": "Job not found."}

        guest_session_id = str(row["guest_session_id"] or "").strip()
        if guest_session_id != guarded_guest_session_id:
            return {
                "started": False,
                "ok": False,
                "error": "Job ownership changed before the ordered start transaction.",
            }
        if guest_session_id and fenced:
            now = now_iso()
            connection.execute(
                """
                UPDATE jobs
                   SET status = 'cancelled', current_step = ?, updated_at = ?,
                       completed_at = COALESCE(completed_at, ?),
                       finished_at = COALESCE(finished_at, ?)
                 WHERE id = ?
                """,
                ("Guest session is being purged", now, now, now, job_id),
            )
            cancelled = connection.execute(
                "SELECT * FROM jobs WHERE id = ?", (job_id,)
            ).fetchone()
            return {
                "started": False,
                "ok": True,
                "cancelled": True,
                "guest_session_purging": True,
                "job": row_to_job(cancelled),
            }

        if row["status"] in CANCEL_REQUESTED_JOB_STATUSES:
            return {"started": False, "ok": True, "cancelled": True, "job": row_to_job(row)}
        if row["status"] in TERMINAL_JOB_STATUSES:
            return {"started": False, "ok": True, "terminal": True, "job": row_to_job(row)}
        if row["status"] == "running":
            return {"started": False, "ok": True, "already_running": True, "job": row_to_job(row)}

        payload = json_loads(row["input_payload"], {})
        limit_key = job_limit_key(row["job_type"], payload)
        active_limit = active_limit_for_job(row["job_type"], payload)
        attempts = int(row["attempts"] or 0) + 1
        now = now_iso()
        reference_time = utc_now()

        source_wait = source_menu_import_wait_status(connection, row, payload)
        if source_wait.get("waiting"):
            defer_reason = "waiting_for_menu_import"
            message = "Waiting for the menu import job to finish before generating recipes."
            limit_result = defer_limit_result(
                connection,
                row,
                attempts,
                defer_reason,
                message,
                queue_name,
                now,
                source_job_id=source_wait.get("source_job_id", ""),
                source_job_status=source_wait.get("source_job_status", ""),
            )
            if limit_result:
                return limit_result
            updated = update_deferred_job_row(connection, row["id"], message, attempts, queue_name, now)
            return {
                "started": False,
                "ok": True,
                "deferred": True,
                "defer_reason": defer_reason,
                "source_job_id": source_wait.get("source_job_id", ""),
                "source_job_status": source_wait.get("source_job_status", ""),
                "delay_seconds": retry_delay_for_attempts(attempts),
                "message": message,
                "job": row_to_job(updated),
            }

        if active_limit > 0:
            blockers = running_limit_blockers(connection, row, limit_key, exclude_job_id=job_id)
            active_blockers, cleaned_blockers = cleanup_stale_limit_blockers(
                connection,
                blockers,
                reference_time=reference_time,
            )
            running_count = len(active_blockers)
            if running_count >= active_limit:
                message = active_limit_wait_message(limit_key)
                blocker_info = stale_lock_info_for_row(
                    active_blockers[0] if active_blockers else None,
                    reference_time=reference_time,
                )
                defer_reason = "running_lock"
                lock_name = limit_key
                limit_result = defer_limit_result(
                    connection,
                    row,
                    attempts,
                    defer_reason,
                    message,
                    queue_name,
                    now,
                    lock_name=lock_name,
                    lock_owner_job_id=blocker_info.get("lock_owner_job_id", ""),
                    lock_age_seconds=blocker_info.get("lock_age_seconds", 0),
                    lock_stale=blocker_info.get("lock_stale", False),
                    lock_stale_after_seconds=blocker_info.get("lock_stale_after_seconds", 0),
                    cleaned_stale_lock_count=len(cleaned_blockers),
                )
                if limit_result:
                    return limit_result
                updated = update_deferred_job_row(connection, row["id"], message, attempts, queue_name, now)
                return {
                    "started": False,
                    "ok": True,
                    "deferred": True,
                    "defer_reason": defer_reason,
                    "limit_key": limit_key,
                    "lock_name": lock_name,
                    "lock_owner_job_id": blocker_info.get("lock_owner_job_id", ""),
                    "lock_age_seconds": blocker_info.get("lock_age_seconds", 0),
                    "lock_stale": blocker_info.get("lock_stale", False),
                    "lock_stale_after_seconds": blocker_info.get("lock_stale_after_seconds", 0),
                    "cleaned_stale_lock_count": len(cleaned_blockers),
                    "delay_seconds": retry_delay_for_attempts(attempts),
                    "message": message,
                    "job": row_to_job(updated),
                }

        connection.execute(
            """
            UPDATE jobs
               SET status = 'running',
                   current_step = ?,
                   started_at = COALESCE(started_at, ?),
                   progress_percent = CASE WHEN progress_percent < 1 THEN 1 ELSE progress_percent END,
                   attempts = ?,
                   queue_name = COALESCE(NULLIF(?, ''), queue_name),
                   model_used = ?,
                   model_source = ?,
                   model_env_var_used = ?,
                   worker_id = ?,
                   updated_at = ?
             WHERE id = ?
               AND status = 'queued'
            """,
            (
                current_step,
                now,
                attempts,
                queue_name,
                str(model_used or "").strip(),
                str(model_source or "").strip(),
                str(model_env_var_used or "").strip(),
                str(worker_id or "").strip(),
                now,
                job_id,
            ),
        )
        updated = connection.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()

    job = row_to_job(updated)
    return {
        "started": bool(job and job.get("status") == "running"),
        "ok": True,
        "job": job,
        "limit_key": job_limit_key(job.get("job_type"), job.get("input_payload") if job else {}),
    }


def update_job_progress(
    job_id,
    current_step=None,
    progress_percent=None,
    total_items=None,
    completed_items=None,
    failed_items=None,
    warning_message=None,
    result_payload=None,
):
    if job_cancelled(job_id):
        return get_job(job_id)

    fields = {}
    if current_step is not None:
        fields["current_step"] = str(current_step or "").strip() or "Running"
    if progress_percent is not None:
        fields["progress_percent"] = max(0, min(100, int(progress_percent or 0)))
    if total_items is not None:
        fields["total_items"] = max(0, int(total_items or 0))
    if completed_items is not None:
        fields["completed_items"] = max(0, int(completed_items or 0))
    if failed_items is not None:
        fields["failed_items"] = max(0, int(failed_items or 0))
    if result_payload is not None:
        current = get_job(job_id) or {}
        merged = {
            **(current.get("result_payload") if isinstance(current.get("result_payload"), dict) else {}),
            **(result_payload if isinstance(result_payload, dict) else {}),
        }
        fields["result_payload"] = merged

    job = update_job(job_id, **fields) if fields else get_job(job_id)
    if warning_message:
        job = append_job_warning(job_id, warning_message)
    return job


def complete_job(job_id, result_payload=None, current_step="Completed"):
    if job_cancelled(job_id):
        return get_job(job_id)

    finished_at = now_iso()
    return update_job(
        job_id,
        status="completed",
        current_step=current_step,
        progress_percent=100,
        result_payload=result_payload or {},
        error_message="",
        completed_at=finished_at,
        finished_at=finished_at,
    )


def fail_job(job_id, error_message, result_payload=None, current_step="Failed"):
    if job_cancelled(job_id):
        return get_job(job_id)

    finished_at = now_iso()
    return update_job(
        job_id,
        status="failed",
        current_step=current_step,
        result_payload=result_payload or {},
        error_message=str(error_message or "Job failed.").strip(),
        completed_at=finished_at,
        finished_at=finished_at,
    )


def cancel_job(job_id, message="Cancelled"):
    job = get_job(job_id)
    if not job:
        return None

    status = normalize_status(job.get("status"))
    if status == "cancel_requested":
        finished_at = now_iso()
        return update_job(
            job_id,
            status="cancelled",
            current_step=message or "Cancelled",
            completed_at=finished_at,
            finished_at=finished_at,
        )

    if status == "running":
        return update_job(
            job_id,
            status="cancel_requested",
            current_step=message if message and message != "Cancelled" else "Cancel requested...",
        )

    if status in TERMINAL_JOB_STATUSES:
        return job

    finished_at = now_iso()
    return update_job(
        job_id,
        status="cancelled",
        current_step=message,
        completed_at=finished_at,
        finished_at=finished_at,
    )


def job_cancelled(job_id):
    job_id = str(job_id or "").strip()
    if not job_id:
        return False
    job = get_job(job_id)
    if not job:
        return True
    return normalize_status(job.get("status")) in CANCEL_REQUESTED_JOB_STATUSES


def cleanup_expired_jobs():
    now = now_iso()
    with jobs_connection() as connection:
        connection.execute("DELETE FROM jobs WHERE expires_at <= ?", (now,))


def delete_guest_jobs(guest_session_id, db_path=None):
    guest_session_id = str(guest_session_id or "").strip()
    if not guest_session_id:
        return 0

    with jobs_connection(db_path) as connection:
        cursor = connection.execute(
            "DELETE FROM jobs WHERE guest_session_id = ?",
            (guest_session_id,),
        )
        return cursor.rowcount


def guest_jobs_for_cleanup(guest_session_id, db_path=None):
    """Return every job owned by one exact guest for purge coordination."""
    guest_session_id = str(guest_session_id or "").strip()
    if not guest_session_id:
        return []

    with jobs_connection(db_path) as connection:
        rows = connection.execute(
            """
            SELECT *
              FROM jobs
             WHERE guest_session_id = ?
             ORDER BY created_at, id
            """,
            (guest_session_id,),
        ).fetchall()
    return [row_to_job(row) for row in rows]


def preview_guest_jobs_cleanup(guest_session_id, db_path=None, *, include_manifest=False):
    """Count guest jobs through a read-only connection without installing schema."""
    guest_session_id = str(guest_session_id or "").strip()
    resolved_path = Path(db_path) if db_path is not None else Path(JOBS_DB_PATH)
    if not guest_session_id:
        return {
            "ok": False,
            "dry_run": True,
            "code": "invalid_guest_session_id",
            "job_count": 0,
            "active_job_count": 0,
        }
    if not resolved_path.is_file():
        return {
            "ok": True,
            "dry_run": True,
            "code": "database_not_found",
            "job_count": 0,
            "active_job_count": 0,
        }

    connection = None
    try:
        uri = f"file:{resolved_path.resolve().as_posix()}?mode=ro"
        connection = sqlite3.connect(uri, uri=True, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        table_exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'jobs'"
        ).fetchone()
        if not table_exists:
            return {
                "ok": True,
                "dry_run": True,
                "code": "jobs_table_not_found",
                "job_count": 0,
                "active_job_count": 0,
            }
        row = connection.execute(
            """
            SELECT COUNT(*) AS job_count,
                   SUM(CASE WHEN status IN ('queued', 'running', 'cancel_requested')
                            THEN 1 ELSE 0 END) AS active_job_count
              FROM jobs
             WHERE guest_session_id = ?
            """,
            (guest_session_id,),
        ).fetchone()
        manifest = {}
        if include_manifest:
            rows = connection.execute(
                "SELECT id, user_id, status FROM jobs WHERE guest_session_id = ? ORDER BY id",
                (guest_session_id,),
            ).fetchall()
            if any(item["user_id"] for item in rows):
                return {"ok": False, "code": "conflicting_job_owner"}
            manifest["jobs_sha256"] = hashlib.sha256(
                json.dumps([tuple(item) for item in rows]).encode()
            ).hexdigest()
        return {
            "ok": True,
            "dry_run": True,
            "code": "preview_complete",
            **manifest,
            "job_count": int(row["job_count"] or 0),
            "active_job_count": int(row["active_job_count"] or 0),
        }
    except sqlite3.Error as exc:
        return {
            "ok": False,
            "dry_run": True,
            "code": "database_error",
            "error": str(exc),
            "job_count": 0,
            "active_job_count": 0,
        }
    finally:
        if connection is not None:
            connection.close()


def request_guest_job_cancellation(
    guest_session_id,
    message="Guest session expired",
    db_path=None,
):
    """Atomically prevent queued guest jobs from starting and flag running jobs."""
    guest_session_id = str(guest_session_id or "").strip()
    if not guest_session_id:
        return {"ok": False, "jobs": [], "running_job_ids": [], "rq_job_ids": []}

    now = now_iso()
    with jobs_connection(db_path) as connection:
        rows = connection.execute(
            "SELECT * FROM jobs WHERE guest_session_id = ? ORDER BY created_at, id",
            (guest_session_id,),
        ).fetchall()
        rq_job_ids_to_cancel = sorted({
            str(row["rq_job_id"] or "").strip()
            for row in rows
            if normalize_status(row["status"]) not in TERMINAL_JOB_STATUSES
            and str(row["rq_job_id"] or "").strip()
        })
        for row in rows:
            status = normalize_status(row["status"])
            if status in TERMINAL_JOB_STATUSES:
                continue
            if status in {"running", "cancel_requested"}:
                next_status = "cancel_requested"
                finished_at = row["finished_at"]
                completed_at = row["completed_at"]
            else:
                next_status = "cancelled"
                finished_at = now
                completed_at = now
            connection.execute(
                """
                UPDATE jobs
                   SET status = ?, current_step = ?, updated_at = ?,
                       completed_at = ?, finished_at = ?
                 WHERE id = ? AND guest_session_id = ?
                """,
                (
                    next_status,
                    str(message or "Guest session expired"),
                    now,
                    completed_at,
                    finished_at,
                    row["id"],
                    guest_session_id,
                ),
            )

        updated_rows = connection.execute(
            "SELECT * FROM jobs WHERE guest_session_id = ? ORDER BY created_at, id",
            (guest_session_id,),
        ).fetchall()

    jobs = [row_to_job(row) for row in updated_rows]
    return {
        "ok": True,
        "jobs": jobs,
        "running_job_ids": [
            job["id"]
            for job in jobs
            if normalize_status(job.get("status")) == "cancel_requested"
        ],
        "rq_job_ids": rq_job_ids_to_cancel,
    }


def clear_recent_jobs(user_id="", guest_session_id="", include_all=False):
    cleanup_expired_jobs()
    mark_stuck_jobs()

    statuses = sorted(TERMINAL_JOB_STATUSES | {"cancel_requested"})
    placeholders = ", ".join("?" for _ in statuses)
    user_id = str(user_id or "").strip()
    guest_session_id = str(guest_session_id or "").strip()

    if include_all:
        query = f"DELETE FROM jobs WHERE status IN ({placeholders})"
        args = tuple(statuses)
    elif guest_session_id:
        query = f"DELETE FROM jobs WHERE guest_session_id = ? AND status IN ({placeholders})"
        args = (guest_session_id, *statuses)
    else:
        query = f"DELETE FROM jobs WHERE COALESCE(user_id, '') = ? AND status IN ({placeholders})"
        args = (user_id, *statuses)

    with jobs_connection() as connection:
        cursor = connection.execute(query, args)
        return cursor.rowcount


def mark_stuck_jobs():
    cutoff = utc_now() - timedelta(minutes=job_timeout_minutes())
    cutoff_iso = cutoff.isoformat() + "Z"
    with jobs_connection() as connection:
        connection.execute(
            """
            UPDATE jobs
               SET status = CASE
                       WHEN status = 'cancel_requested' THEN 'cancelled'
                       ELSE 'failed'
                   END,
                   current_step = CASE
                       WHEN status = 'cancel_requested' THEN 'Cancelled'
                       ELSE 'Timed out'
                   END,
                   error_message = CASE
                       WHEN status = 'cancel_requested' THEN ''
                       ELSE 'This job stopped updating and timed out.'
                   END,
                   completed_at = ?,
                   finished_at = ?,
                   updated_at = ?
             WHERE status IN ('queued', 'running', 'cancel_requested')
               AND updated_at <= ?
            """,
            (now_iso(), now_iso(), now_iso(), cutoff_iso),
        )


def recent_jobs(user_id="", guest_session_id="", include_all=False, limit=25, *, job_type="", job_types=()):
    cleanup_expired_jobs()
    mark_stuck_jobs()
    limit = max(1, min(100, int(limit or 25)))
    user_id = str(user_id or "").strip()
    guest_session_id = str(guest_session_id or "").strip()

    if job_types:
        # Import history is always personal, even in the admin workspace.
        owner_column = "guest_session_id" if guest_session_id else "user_id"
        owner = guest_session_id or user_id
        if not owner:
            return []
        placeholders = ", ".join("?" for _ in job_types)
        query = (f"SELECT * FROM jobs WHERE {owner_column} = ? AND job_type IN ({placeholders}) "
                 "ORDER BY updated_at DESC, rowid DESC LIMIT ?")
        args = (owner, *job_types, limit)
    elif include_all:
        query = "SELECT * FROM jobs ORDER BY updated_at DESC LIMIT ?"
        args = (limit,)
    elif guest_session_id:
        query = "SELECT * FROM jobs WHERE guest_session_id = ? ORDER BY updated_at DESC LIMIT ?"
        args = (guest_session_id, limit)
    elif job_type:
        query = "SELECT * FROM jobs WHERE user_id = ? AND job_type = ? ORDER BY updated_at DESC LIMIT ?"
        args = (user_id, normalize_job_type(job_type), limit)
    else:
        query = "SELECT * FROM jobs WHERE COALESCE(user_id, '') = ? ORDER BY updated_at DESC LIMIT ?"
        args = (user_id, limit)

    with jobs_connection() as connection:
        rows = connection.execute(query, args).fetchall()

    return [row_to_job(row) for row in rows]


def user_can_access_job(job, user_id="", guest_session_id="", is_admin=False):
    if not job:
        return False
    if is_admin:
        return True

    user_id = str(user_id or "").strip()
    guest_session_id = str(guest_session_id or "").strip()
    job_user_id = str(job.get("user_id") or "").strip()
    job_guest_session_id = str(job.get("guest_session_id") or "").strip()

    if guest_session_id:
        return bool(job_guest_session_id and job_guest_session_id == guest_session_id)
    return bool(job_user_id and job_user_id == user_id)


def retryable_job_type(job_type):
    return normalize_job_type(job_type) in {
        "estimate-per-serving",
        "create-recipe-pdf",
        "product-matching",
        "upload-source-pdf",
        "upload-generated-pdf",
        "recipe-category-decision",
        "menu-generate-recipes",
        "cookbook-infer-missing-details",
    }


def create_retry_job(job):
    if not job or not retryable_job_type(job.get("job_type")):
        return None

    return create_job(
        job.get("job_type"),
        input_payload=job.get("input_payload") or {},
        user_id=job.get("user_id") or "",
        guest_session_id=job.get("guest_session_id") or "",
        total_items=job.get("total_items") or 0,
        retry_of=job.get("id") or "",
        queue_name=job.get("queue_name") or "",
    )
