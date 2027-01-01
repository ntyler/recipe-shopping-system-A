"""An account-private record of the actual custom pushes handed to ntfy."""
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import logging
import re
import sqlite3

import requests

from .storage_service import user_data_root

log = logging.getLogger(__name__)
PAGE_SIZE = 10


def draft_scope(key):
    if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{32}", key):
        raise ValueError("Reopen this draft before testing or saving.")
    return "draft:" + key


@contextmanager
def _store(user_id):
    path = user_data_root(user_id) / "custom-push-history.sqlite3"
    with closing(sqlite3.connect(path, timeout=2)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, summary_id TEXT NOT NULL,
            attempted_at TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL,
            message TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'unknown', http_code INTEGER
        )""")
        db.execute("CREATE INDEX IF NOT EXISTS by_summary ON attempts(summary_id, id)")
        if db.execute("PRAGMA user_version").fetchone()[0] == 0:
            # Both the scheduler and a settings request can open an existing log on upgrade.
            with db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("PRAGMA user_version").fetchone()[0] == 0:
                    db.execute("ALTER TABLE attempts ADD COLUMN resend_of INTEGER")
                    db.execute("ALTER TABLE attempts ADD COLUMN scheduled_for TEXT")
                    db.execute("ALTER TABLE attempts ADD COLUMN schedule_revision INTEGER")
                    db.execute("CREATE UNIQUE INDEX one_resend ON attempts(resend_of) WHERE resend_of IS NOT NULL")
                    db.execute("CREATE INDEX by_delivery ON attempts(summary_id, scheduled_for, schedule_revision)")
                    db.execute("PRAGMA user_version = 1")
        yield db


def _write(user_id, sql, params, *, clean_drafts=False):
    # Never retry a push or block a settings save because the local log failed.
    try:
        with _store(user_id) as db:
            if clean_drafts:
                cutoff = datetime.now(timezone.utc) - timedelta(days=1)
                db.execute("DELETE FROM attempts WHERE summary_id GLOB 'draft:*' AND attempted_at < ?",
                           (cutoff.isoformat(),))
            return db.execute(sql, params).lastrowid
    except (OSError, sqlite3.Error):
        log.warning("Could not update custom push history.")


@contextmanager
def attempt(user_id, summary_id, kind, title, message, *, scheduled_for=None, revision=None):
    if not summary_id:
        yield
        return
    # Commit before making the request. Interruptions leave an unconfirmed attempt.
    row_id = _write(user_id, """INSERT INTO attempts(summary_id, attempted_at, kind, title, message,
                                                     scheduled_for, schedule_revision)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (summary_id, datetime.now(timezone.utc).isoformat(), kind, title, message,
                     scheduled_for, revision), clean_drafts=True)
    with outcome(user_id, row_id):
        yield


@contextmanager
def outcome(user_id, row_id):
    status, code = "unknown", None
    try:
        yield
        status = "accepted"
    except requests.HTTPError as exc:
        status = "failed"
        if exc.response is not None:
            code = exc.response.status_code
        raise
    except (requests.RequestException, TimeoutError, ConnectionError):
        # The server may have accepted the message before the connection dropped.
        raise
    except Exception:
        status = "failed"
        raise
    finally:
        if row_id and status != "unknown":
            _write(user_id, "UPDATE attempts SET status = ?, http_code = ? WHERE id = ?",
                   (status, code, row_id))


# Use the same eligibility rules for the display and the atomic resend claim.
# Older logs have no delivery date. Never infer one from the server timestamp.
_ATTEMPTS = """
    SELECT a.*, child.status AS resend_status,
           EXISTS (SELECT 1 FROM attempts AS sent
                   WHERE sent.summary_id = a.summary_id AND sent.scheduled_for = a.scheduled_for
                     AND sent.schedule_revision = a.schedule_revision AND sent.status = 'accepted'
                     AND sent.id > a.id) AS recovered
    FROM attempts AS a
    LEFT JOIN attempts AS child ON child.resend_of = a.id
    WHERE a.summary_id = ?
"""


class AlreadyHandled(ValueError):
    pass


def claim_resend(user_id, summary_id, attempt_id):
    """Reserve one child per failed attempt before contacting the provider."""
    with _store(user_id) as db:
        db.execute("BEGIN IMMEDIATE")
        source = db.execute(_ATTEMPTS + " AND a.id = ?", (summary_id, attempt_id)).fetchone()
        if not source:
            return None
        if source["status"] != "failed":
            raise AlreadyHandled("Only failed notifications can be resent.")
        if source["resend_status"] or source["recovered"]:
            raise AlreadyHandled("This notification already has a newer attempt. Check the latest result.")
        row_id = db.execute("""
            INSERT INTO attempts(summary_id, attempted_at, kind, title, message, resend_of, scheduled_for, schedule_revision)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (summary_id, datetime.now(timezone.utc).isoformat(), source["kind"], source["title"],
             source["message"], attempt_id, source["scheduled_for"], source["schedule_revision"])).lastrowid
        return row_id, source


def attach_draft(user_id, scope, summary_id):
    _write(user_id, "UPDATE attempts SET summary_id = ? WHERE summary_id = ?",
           (summary_id, scope), clean_drafts=True)


def remove(user_id, summary_id):
    _write(user_id, "DELETE FROM attempts WHERE summary_id = ?", (summary_id,))


def page(user_id, summary_id, kind="all", before=None):
    if kind not in ("all", "test", "scheduled"):
        raise ValueError("Choose all notifications, scheduled sends or tests.")
    sql = _ATTEMPTS
    params = [summary_id]
    if kind != "all":
        sql += " AND a.kind = ?"
        params.append(kind)
    if before is not None:
        if not re.fullmatch(r"[1-9][0-9]{0,18}", before) or int(before) > 2**63 - 1:
            raise ValueError("Invalid history position.")
        sql += " AND a.id < ?"
        params.append(int(before))
    with _store(user_id) as db:
        rows = db.execute(sql + " ORDER BY a.id DESC LIMIT ?", [*params, PAGE_SIZE + 1]).fetchall()
    fields = ("id", "attempted_at", "kind", "title", "message", "status", "http_code", "resend_of", "resend_status")
    items = [dict({key: row[key] for key in fields}, recovered=bool(row["recovered"])) for row in rows[:PAGE_SIZE]]
    return dict(items=items, next_before=items[-1]["id"] if len(rows) > PAGE_SIZE else None)
