"""Live Keep history notices and optional, deduplicated phone reminders."""
from contextlib import closing
from datetime import datetime, timezone
import sqlite3
from threading import Thread
import time
import uuid

from . import keep_history, storage_service, user_account_service as accounts
from .file_lock_service import process_lock


TOPIC = "pantry_keep_history"


def _path():
    return storage_service.workspace_data_root() / ".assistant.sqlite3"


def due(user, now=None):
    """Return one notice per original change, even when a partial Undo split it."""
    uid = user["user_id"]
    if storage_service.active_user_id() != uid or not _path().is_file():
        return []
    warning_seconds = accounts.keep_reminder_hours(user) * 3600
    now = time.time() if now is None else now
    cutoff = now - keep_history.KEEP_UNDO_SECONDS
    with closing(sqlite3.connect(_path(), timeout=0.25)) as db:
        # The bell polls frequently. Avoid loading a household or inventory unless
        # someone in this workspace actually has history inside the warning window.
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='trash_keep_undo'").fetchone():
            return []
        if not db.execute("SELECT 1 FROM trash_keep_undo WHERE created>? AND created<=? LIMIT 1",
                          (cutoff, cutoff + warning_seconds)).fetchone():
            return []
        from . import assistant_workspace as workspace
        from ..routes.pantry_routes import pantry_local_day
        _, profile = workspace.profile()
        db.row_factory = sqlite3.Row
        keep_history.ensure_schema(db)
        db.execute("BEGIN")
        history = keep_history.load(db, profile, now)
        kept = keep_history.kept_batches(db, profile)

    if not any(step.expires_at <= now + warning_seconds for stack in history.values() for step in stack):
        return []
    expired = {row["id"] for row in workspace.pantry_rows(pantry_local_day())
               if row["lifecycle_status"]["urgency"] == "expired"}
    groups = {}
    for direction, stack in keep_history.available_steps(history, kept, expired).items():
        for step in stack:
            if now < step.expires_at <= now + warning_seconds:
                groups.setdefault(step.expires_at, []).append((direction.title(), step))

    notices = []
    for deadline, steps in groups.items():
        # Changing the reminder time must preserve reads and delivery receipts.
        identity = uuid.uuid5(uuid.NAMESPACE_URL, f"pantry-keep/{uid}/{profile}/{deadline}").hex
        actions = " and ".join(dict.fromkeys(direction for direction, _ in steps))
        count = sum(len(step.ids) for _, step in steps)
        selected = sum(len(step.selection["selected"]) for _, step in steps)
        notices.append(dict(
            id=identity, category="pantry", topic=TOPIC, view="mine", reference="Keep history",
            title=f"Pantry {actions} {'expire' if ' and ' in actions else 'expires'} soon",
            subject=f"{count} {'item' if count == 1 else 'items'} · {selected} selected · "
                    "History and saved checkboxes expire",
            expires_at=deadline,
            created_at=datetime.fromtimestamp(deadline - warning_seconds, timezone.utc).isoformat(),
        ))
    return notices


def _enabled(user):
    return (accounts.account_can_sign_in(user) and accounts.notification_preference_enabled(user, TOPIC)
            and accounts.notification_topic(user))


def _deliver(uid):
    from . import feedback_service
    with process_lock(_path().parent / ".locks" / "keep-reminders.guard", timeout_seconds=12):
        user = accounts.find_user_by_id(uid)
        if not user or not _enabled(user):
            return
        notices = due(user)
        if not notices or TOPIC in feedback_service.load_feedback_payload().get("notification_mutes", {}).get(uid, []):
            return
        with closing(sqlite3.connect(_path(), timeout=5)) as db:
            # Keep the receipt through moves between stacks and across restarts.
            # Release SQLite's write lock before the network call.
            with db:
                db.execute("CREATE TABLE IF NOT EXISTS keep_reminder_push (id TEXT PRIMARY KEY, expires REAL)")
                db.execute("DELETE FROM keep_reminder_push WHERE expires<=?", (time.time(),))
                sent = {row[0] for row in db.execute("SELECT id FROM keep_reminder_push")}
            pending = [(n["id"], n["expires_at"]) for n in notices
                       if n["id"] not in sent and n["expires_at"] > time.time()]
            if not pending:
                return
            lead = accounts.KEEP_REMINDER_OPTIONS[accounts.keep_reminder_hours(user)]
            result = accounts.send_user_notification(
                uid, "AI Pantry | Keep history",
                f"Pantry Undo or Redo history and saved checkbox selections expire within {lead}. "
                "Open Pantry, then Expired and Keep history to review them.",
                preference_key=TOPIC, tags="hourglass_flowing_sand", priority="default")
            if result.get("ok") and not result.get("skipped"):
                with db:
                    db.executemany("INSERT OR IGNORE INTO keep_reminder_push VALUES (?,?)", pending)


def run_due(app):
    from .budget_push import account_context
    for user in accounts.load_users().get("users", []):
        try:
            if _enabled(user):
                with account_context(app, user["user_id"]) as viewer:
                    if viewer and _path().is_file():
                        _deliver(viewer["user_id"])
        except Exception:
            app.logger.exception("Could not process Pantry Keep reminders")


def start_monitor(app):
    def loop():
        while True:
            try:
                run_due(app)
            except Exception:
                app.logger.exception("Could not check Pantry Keep reminders")
            time.sleep(900)

    Thread(target=loop, name="pantry-keep-reminders", daemon=True).start()
