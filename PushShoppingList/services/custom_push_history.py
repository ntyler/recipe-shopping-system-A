"""Account-private history for custom spending pushes and their email alerts."""
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import logging
import math
import re
import socket
import sqlite3
import time

import requests
from urllib3.exceptions import NewConnectionError

from . import custom_schedules
from .file_lock_service import WorkspaceLockTimeout, process_lock
from .storage_service import user_data_root

log = logging.getLogger(__name__)
PAGE_SIZE = 10
SUMMARY_TEST_WAIT = 60


def reserve_summary_test(user_id, *, channel="email"):
    """Limit samples across tabs and workers independently for each kind of alert."""
    key = {
        "email": "summary-email-test",
        "push": "summary-email-push-test",
        "phone-failure-email": "summary-phone-failure-email-test",
    }[channel]
    try:
        folder = user_data_root(user_id) / ".locks"
        stamp = folder / f"{key}.last"
        with process_lock(folder / f"{key}.guard", timeout_seconds=0):
            if stamp.exists():
                remaining = math.ceil(stamp.stat().st_mtime + SUMMARY_TEST_WAIT - time.time())
                if remaining > 0:
                    return {"ok": False, "throttled": True, "retry_after": min(remaining, SUMMARY_TEST_WAIT)}
            stamp.touch()
    except WorkspaceLockTimeout:
        return {"ok": False, "throttled": True, "retry_after": SUMMARY_TEST_WAIT}
    except OSError:
        return {"ok": False, "unavailable": True}


def draft_scope(key):
    if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{32}", key):
        raise ValueError("Reopen this draft before testing or saving.")
    return "draft:" + key


@contextmanager
def _store(user_id):
    path = user_data_root(user_id) / "custom-push-history.sqlite3"
    with closing(sqlite3.connect(path, timeout=2)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("""CREATE TABLE IF NOT EXISTS attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, summary_id TEXT NOT NULL,
            attempted_at TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL,
            message TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'unknown', http_code INTEGER
        )""")
        db.execute("CREATE INDEX IF NOT EXISTS by_summary ON attempts(summary_id, id)")
        if db.execute("PRAGMA user_version").fetchone()[0] < 14:
            # Both the scheduler and a settings request can open an existing log on upgrade.
            with db:
                db.execute("BEGIN IMMEDIATE")
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version == 0:
                    db.execute("ALTER TABLE attempts ADD COLUMN resend_of INTEGER")
                    db.execute("ALTER TABLE attempts ADD COLUMN scheduled_for TEXT")
                    db.execute("ALTER TABLE attempts ADD COLUMN schedule_revision INTEGER")
                    db.execute("CREATE UNIQUE INDEX one_resend ON attempts(resend_of) WHERE resend_of IS NOT NULL")
                    db.execute("CREATE INDEX by_delivery ON attempts(summary_id, scheduled_for, schedule_revision)")
                if version < 2:
                    db.execute("ALTER TABLE attempts ADD COLUMN retry_number INTEGER")
                    db.execute("ALTER TABLE attempts ADD COLUMN retry_limit INTEGER")
                    db.execute("ALTER TABLE attempts ADD COLUMN retry_at TEXT")
                if version < 3:
                    # Old failures must never send mail retroactively.
                    db.execute("ALTER TABLE attempts ADD COLUMN email_due TEXT")
                    db.execute("ALTER TABLE attempts ADD COLUMN email_tries INTEGER NOT NULL DEFAULT 0")
                    db.execute("ALTER TABLE attempts ADD COLUMN failure_kind TEXT")
                    db.execute("CREATE INDEX due_email ON attempts(email_due) WHERE email_due IS NOT NULL")
                if version < 4:
                    # A deleted summary takes its email history with it. Tests have no push.
                    db.execute("""CREATE TABLE email_attempts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        push_id INTEGER REFERENCES attempts(id) ON DELETE CASCADE,
                        summary_name TEXT NOT NULL, retry_number INTEGER NOT NULL,
                        recipient TEXT NOT NULL, subject TEXT NOT NULL, body TEXT NOT NULL,
                        attempted_at TEXT NOT NULL, completed_at TEXT,
                        status TEXT NOT NULL DEFAULT 'unknown', reason TEXT NOT NULL DEFAULT ''
                    )""")
                    db.execute("CREATE INDEX emails_by_push ON email_attempts(push_id)")
                if version < 5:
                    db.execute("ALTER TABLE email_attempts ADD COLUMN resend_of INTEGER")
                    db.execute("""CREATE UNIQUE INDEX one_email_resend ON email_attempts(resend_of)
                                  WHERE resend_of IS NOT NULL""")
                if version < 6:
                    # A cleared deadline alone cannot distinguish exhaustion from cancellation.
                    # Earlier attempts, tests and manual sends have no automatic retry limit.
                    db.execute("ALTER TABLE email_attempts ADD COLUMN retry_limit INTEGER")
                    db.execute("""CREATE INDEX exhausted_emails ON email_attempts(push_id)
                                  WHERE status = 'failed' AND retry_number = retry_limit""")
                if version < 7:
                    # Only new terminal failures can queue a phone alert. Never backfill old mail.
                    db.execute("""CREATE TABLE IF NOT EXISTS email_failure_pushes (
                        email_id INTEGER PRIMARY KEY REFERENCES email_attempts(id) ON DELETE CASCADE,
                        due TEXT, tries INTEGER NOT NULL DEFAULT 0
                    )""")
                if version < 8:
                    # Keep actual payloads independent of the disposable retry queue.
                    # Older queue rows do not tell us what was sent or whether ntfy accepted it.
                    db.execute("""CREATE TABLE IF NOT EXISTS email_push_attempts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        email_id INTEGER REFERENCES email_attempts(id) ON DELETE CASCADE,
                        summary_name TEXT NOT NULL, retry_number INTEGER NOT NULL,
                        title TEXT NOT NULL, message TEXT NOT NULL,
                        attempted_at TEXT NOT NULL, completed_at TEXT,
                        status TEXT NOT NULL DEFAULT 'unknown', reason TEXT NOT NULL DEFAULT ''
                    )""")
                    db.execute("CREATE INDEX IF NOT EXISTS pushes_by_email ON email_push_attempts(email_id)")
                if version < 9:
                    columns = {row["name"] for row in db.execute("PRAGMA table_info(email_push_attempts)")}
                    if "resend_of" not in columns:
                        db.execute("ALTER TABLE email_push_attempts ADD COLUMN resend_of INTEGER")
                    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_email_push_resend
                                  ON email_push_attempts(resend_of) WHERE resend_of IS NOT NULL""")
                if version < 10:
                    # A missing deadline can also mean cancelled or interrupted. Mark only
                    # confirmed final failures, never infer them from pre-upgrade history.
                    columns = {row["name"] for row in db.execute("PRAGMA table_info(email_push_attempts)")}
                    if "retry_limit" not in columns:
                        db.execute("ALTER TABLE email_push_attempts ADD COLUMN retry_limit INTEGER")
                    db.execute("""CREATE INDEX IF NOT EXISTS exhausted_email_pushes ON email_push_attempts(email_id)
                                  WHERE retry_limit IS NOT NULL""")
                if version < 11:
                    # Only newly finalized pushes can queue a follow-up email.
                    columns = {row["name"] for row in db.execute("PRAGMA table_info(email_push_attempts)")}
                    if "fallback_status" not in columns:
                        db.execute("ALTER TABLE email_push_attempts ADD COLUMN fallback_status TEXT")
                    db.execute("""CREATE INDEX IF NOT EXISTS pending_phone_failure_emails ON email_push_attempts(id)
                                  WHERE fallback_status = 'pending'""")
                if version < 12:
                    # Follow-up mail is separate from email_attempts, which can queue another push.
                    # A test has no parent. Deleting a summary removes its entire alert chain.
                    db.execute("""CREATE TABLE IF NOT EXISTS phone_failure_emails (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        push_id INTEGER UNIQUE REFERENCES email_push_attempts(id) ON DELETE CASCADE,
                        summary_name TEXT NOT NULL, recipient TEXT NOT NULL, subject TEXT, body TEXT,
                        attempted_at TEXT, completed_at TEXT,
                        status TEXT NOT NULL DEFAULT 'unknown', reason TEXT NOT NULL DEFAULT ''
                    )""")
                    # Older logs captured only the outcome. Never use the push time as the email time.
                    db.execute("""
                        INSERT OR IGNORE INTO phone_failure_emails(push_id, summary_name, recipient, status)
                        SELECT a.id, a.summary_name, e.recipient, a.fallback_status
                        FROM email_push_attempts a JOIN email_attempts e ON e.id = a.email_id
                        WHERE a.fallback_status IN ('accepted', 'failed', 'unknown') ORDER BY a.id
                    """)
                if version < 13:
                    # Only the first email owns the unique push_id. Each resend points to the
                    # original for summary deletion and to its immediate predecessor for deduplication.
                    columns = {row["name"] for row in db.execute("PRAGMA table_info(phone_failure_emails)")}
                    if "original_id" not in columns:
                        db.execute("""ALTER TABLE phone_failure_emails ADD COLUMN original_id INTEGER
                                      REFERENCES phone_failure_emails(id) ON DELETE CASCADE""")
                    if "resend_of" not in columns:
                        db.execute("ALTER TABLE phone_failure_emails ADD COLUMN resend_of INTEGER")
                    db.execute("""CREATE INDEX IF NOT EXISTS phone_emails_by_original
                                  ON phone_failure_emails(original_id)""")
                    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_phone_email_resend
                                  ON phone_failure_emails(resend_of) WHERE resend_of IS NOT NULL""")
                if version < 14:
                    # A missing deadline means no retry. Never schedule historical failures on upgrade.
                    columns = {row["name"] for row in db.execute("PRAGMA table_info(phone_failure_emails)")}
                    if "retry_number" not in columns:
                        db.execute("ALTER TABLE phone_failure_emails ADD COLUMN retry_number INTEGER NOT NULL DEFAULT 0")
                    if "retry_at" not in columns:
                        db.execute("ALTER TABLE phone_failure_emails ADD COLUMN retry_at TEXT")
                    db.execute("""CREATE INDEX IF NOT EXISTS due_phone_failure_emails
                                  ON phone_failure_emails(retry_at) WHERE retry_at IS NOT NULL""")
                    db.execute("PRAGMA user_version = 14")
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
def attempt(user_id, summary_id, kind, title, message, *, scheduled_for=None, revision=None,
            delivery=None, email_on_failure=False):
    if not summary_id:
        yield
        return
    # Commit before making the request. Interruptions leave an unconfirmed attempt.
    attempted_at = datetime.now(timezone.utc)
    number = limit = retry_at = None
    legacy_timeout = False
    if delivery:
        attempted_at, number, entry = delivery
        attempted_at = attempted_at.astimezone(timezone.utc)
        policy = entry.get("retry", custom_schedules.DEFAULT_RETRY)
        limit = policy["count"]
        if number < limit:
            retry_at = (attempted_at + timedelta(minutes=policy["minutes"])).isoformat()
        legacy_timeout = "retry" not in entry
    row_id = _write(user_id, """INSERT INTO attempts(summary_id, attempted_at, kind, title, message,
                                                     scheduled_for, schedule_revision, retry_number, retry_limit)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (summary_id, attempted_at.isoformat(), kind, title, message,
                     scheduled_for, revision, number, limit), clean_drafts=True)
    if number and not row_id:
        raise sqlite3.OperationalError("Unable to record automatic retry")
    email_due = None
    if email_on_failure and delivery and kind == "scheduled" and number == limit:
        email_due = attempted_at.isoformat()
    with outcome(user_id, row_id, retry_at=retry_at, legacy_timeout=legacy_timeout, email_due=email_due):
        yield


def could_not_connect(exc):
    # A refused connection or failed DNS lookup is safe to retry. A dropped
    # connection after posting is different: ntfy may already have the message.
    if isinstance(exc, (requests.ConnectTimeout, ConnectionRefusedError, socket.gaierror)):
        return True
    if isinstance(exc, requests.ConnectionError) and exc.args:
        cause = exc.args[0]
        return isinstance(getattr(cause, "reason", cause), (NewConnectionError, ConnectionRefusedError, socket.gaierror))
    return False


@contextmanager
def outcome(user_id, row_id, *, retry_at=None, legacy_timeout=False, email_due=None):
    status, code, kind = "unknown", None, None
    try:
        yield
        status = "accepted"
        retry_at = None
    except requests.HTTPError as exc:
        status = "failed"
        if exc.response is not None:
            code = exc.response.status_code
        raise
    except (requests.RequestException, TimeoutError, ConnectionError) as exc:
        # Unconfirmed requests may have arrived. Only pre-existing schedules
        # without an explicit policy retain their prior timeout recovery.
        if could_not_connect(exc):
            status, kind = "failed", "connection"
        elif not legacy_timeout or not isinstance(exc, (requests.Timeout, TimeoutError)):
            retry_at = None
        raise
    except Exception:
        status = "failed"
        raise
    finally:
        if row_id and (status != "unknown" or retry_at):
            # Queue the email in the same commit as the final failed result.
            _write(user_id, """UPDATE attempts SET status = ?, http_code = ?, failure_kind = ?,
                               retry_at = ?, email_due = ? WHERE id = ?""",
                   (status, code, kind, retry_at, email_due if status == "failed" else None, row_id))


def failure_reason(code, kind=None):
    """Keep raw provider responses and subscription URLs out of alerts."""
    if kind == "connection":
        return "AI Pantry could not connect to the ntfy push service."
    if not code:
        return "The push could not be sent. No error code was recorded."
    reasons = {
        400: "ntfy rejected the message format",
        401: "ntfy requires authentication",
        403: "ntfy denied permission to publish",
        404: "ntfy could not find the destination",
        408: "ntfy timed out while receiving the message",
        413: "The message was too large for ntfy",
        429: "ntfy received too many requests",
    }
    default = "ntfy returned a server error" if 500 <= code < 600 else "ntfy rejected the push"
    return f"{reasons.get(code, default)} (HTTP {code})."


def exhausted_deliveries(user_id, *, email_before=None):
    """Project one outstanding alert per scheduled occurrence, including zero retries.

    Follow manual sends to the latest attempt without changing the alert's identity.
    Never include the original message, totals or destination in the inbox query.
    """
    if not (user_data_root(user_id) / "custom-push-history.sqlite3").is_file():
        return []
    with _store(user_id) as db:
        sql = """
            SELECT failure.id AS failure_id, failure.summary_id, failure.retry_limit,
                   failure.attempted_at, failure.http_code AS original_code, failure.failure_kind AS original_kind,
                   failure.email_tries, failure.email_due,
                   latest.id AS attempt_id, latest.status, latest.http_code, latest.failure_kind
            FROM attempts AS failure
            JOIN attempts AS latest ON latest.id = (
                SELECT a.id FROM attempts AS a
                WHERE a.summary_id = failure.summary_id AND a.scheduled_for = failure.scheduled_for
                  AND a.schedule_revision = failure.schedule_revision AND a.kind = 'scheduled'
                ORDER BY a.id DESC LIMIT 1
            )
            WHERE failure.kind = 'scheduled' AND failure.status = 'failed'
              AND failure.retry_number = failure.retry_limit AND failure.retry_at IS NULL
              AND latest.status != 'accepted'
        """
        if email_before is not None:
            return db.execute(sql + " AND failure.email_due <= ? AND latest.status = 'failed'",
                              (email_before.astimezone(timezone.utc).isoformat(),)).fetchall()
        return db.execute(sql).fetchall()


def reschedule_alert_retries(user_id, previous, delays, *, push=False, phone_failure=False):
    """Move pending retries relative to the last automatic send. Never requeue a finished alert."""
    if not (user_data_root(user_id) / "custom-push-history.sqlite3").is_file():
        return
    try:
        with _store(user_id) as db:
            db.execute("BEGIN IMMEDIATE")
            if phone_failure:
                pending = db.execute("""
                    SELECT id, retry_number + 1, retry_at FROM phone_failure_emails WHERE retry_at IS NOT NULL
                """).fetchall()
                update = "UPDATE phone_failure_emails SET retry_at = ? WHERE id = ?"
            elif push:
                pending = db.execute("""
                    SELECT email_id, tries, due FROM email_failure_pushes WHERE due IS NOT NULL AND tries > 0
                """).fetchall()
                update = "UPDATE email_failure_pushes SET due = ? WHERE email_id = ?"
            else:
                pending = db.execute("""
                    SELECT id, email_tries, email_due FROM attempts WHERE email_due IS NOT NULL AND email_tries > 0
                """).fetchall()
                update = "UPDATE attempts SET email_due = ? WHERE id = ?"
            for row_id, tries, deadline in pending:
                index = tries - 1
                due = None
                if index < len(delays):
                    # The stored deadline already includes the old interval.
                    old_due = datetime.fromisoformat(deadline)
                    offset = delays[index] - previous[index] if index < len(previous) else 0
                    due = (old_due + timedelta(minutes=offset)).isoformat()
                db.execute(update, (due, row_id))
    except (OSError, sqlite3.Error):
        # The worker also checks the current limit before claiming a queued send.
        log.warning("Could not adjust pending %s retries.", "push" if push else "email")


def claim_failure_email(user_id, failure, now, delays):
    """Reserve this email across monitors. No database lock is held during SMTP."""
    tries = failure["email_tries"]
    if tries > len(delays):
        clear_failure_email(user_id, failure["failure_id"])
        return False
    next_due = None
    if tries < len(delays):
        next_due = (now.astimezone(timezone.utc) + timedelta(minutes=delays[tries])).isoformat()
    with _store(user_id) as db:
        claimed = db.execute("""
            UPDATE attempts SET email_due = ?, email_tries = email_tries + 1
            WHERE id = ? AND email_due = ? AND email_tries = ?
              AND NOT EXISTS (SELECT 1 FROM attempts WHERE resend_of = ?)
        """, (next_due, failure["failure_id"], failure["email_due"], tries, failure["attempt_id"]))
        return claimed.rowcount == 1


def clear_failure_email(user_id, failure_id=None):
    if not (user_data_root(user_id) / "custom-push-history.sqlite3").is_file():
        return
    if failure_id is None:
        _write(user_id, "UPDATE attempts SET email_due = NULL WHERE email_due IS NOT NULL", ())
    else:
        _write(user_id, "UPDATE attempts SET email_due = NULL WHERE id = ?", (failure_id,))


def failure_email_lock(user_id):
    # Serialize the worker and manual sends across processes, without holding SQLite during SMTP.
    return process_lock(user_data_root(user_id) / ".locks" / "summary-failure-email.guard", timeout_seconds=0)


def start_email(user_id, push_id, name, retry_number, recipient, subject, body, *, resend_of=None, retry_limit=None):
    """Commit an immutable snapshot before SMTP, leaving interrupted sends unconfirmed."""
    return _write(user_id, """
        INSERT INTO email_attempts(push_id, summary_name, retry_number, recipient, subject, body,
                                   attempted_at, resend_of, retry_limit)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (push_id, name, retry_number, recipient, subject, body, datetime.now(timezone.utc).isoformat(),
          resend_of, retry_limit))


def finish_email(user_id, row_id, status, reason="", *, phone_due=None):
    if not row_id:
        return
    try:
        with _store(user_id) as db:
            db.execute("UPDATE email_attempts SET status = ?, reason = ?, completed_at = ? WHERE id = ?",
                       (status, reason, datetime.now(timezone.utc).isoformat(), row_id))
            if status == "failed" and phone_due is not None:
                # Persist the decision with the SMTP result, even if the worker stops here.
                db.execute("""
                    INSERT OR IGNORE INTO email_failure_pushes(email_id, due)
                    SELECT id, ? FROM email_attempts
                    WHERE id = ? AND push_id IS NOT NULL AND resend_of IS NULL AND retry_number = retry_limit
                """, (phone_due.astimezone(timezone.utc).isoformat(), row_id))
            if status == "accepted":
                # Commit the resend result and cancel the original occurrence’s retry together.
                # The push referenced by the email may itself have been a manual resend.
                db.execute("""
                    UPDATE attempts SET email_due = NULL WHERE email_due IS NOT NULL
                      AND (summary_id, scheduled_for, schedule_revision) = (
                          SELECT p.summary_id, p.scheduled_for, p.schedule_revision
                          FROM email_attempts e JOIN attempts p ON p.id = e.push_id
                          WHERE e.id = ? AND e.resend_of IS NOT NULL
                      )
                """, (row_id,))
    except (OSError, sqlite3.Error):
        log.warning("Could not record the email delivery result.")


@contextmanager
def email_push_attempt(user_id, name, title, message, *, item=None):
    """Record only actual publish attempts. Interrupted calls remain unconfirmed."""
    row_id = _write(user_id, """
        INSERT INTO email_push_attempts(email_id, summary_name, retry_number, title, message, attempted_at)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (item["email_id"] if item else None, name, item["tries"] if item else 0,
          title, message, datetime.now(timezone.utc).isoformat()))
    with email_push_outcome(user_id, row_id):
        yield row_id


@contextmanager
def email_push_outcome(user_id, row_id, *, resend=None):
    status, reason = "unknown", "The push service didn’t confirm whether it accepted this notification."
    try:
        yield
        status, reason = "accepted", ""
    except requests.HTTPError as exc:
        code = exc.response.status_code if exc.response is not None else None
        status, reason = "failed", failure_reason(code if type(code) is int else None)
        raise
    except (requests.RequestException, TimeoutError, ConnectionError) as exc:
        if could_not_connect(exc):
            status, reason = "failed", failure_reason(None, "connection")
        raise
    finally:
        if row_id:
            _write(user_id, """
                UPDATE email_push_attempts SET status = ?, reason = ?, completed_at = ? WHERE id = ?
            """, (status, reason, datetime.now(timezone.utc).isoformat(), row_id))
            if resend and status != "failed":
                _write(user_id, """
                    UPDATE email_failure_pushes SET due = NULL
                    WHERE email_id = (SELECT email_id FROM email_push_attempts WHERE id = ?)
                """, (row_id,))


def cancel_email_failure_pushes(user_id):
    if (user_data_root(user_id) / "custom-push-history.sqlite3").is_file():
        _write(user_id, "DELETE FROM email_failure_pushes", ())


def due_email_failure_pushes(user_id, now):
    """Read only the delivery details needed for a phone alert, never the email body."""
    if not (user_data_root(user_id) / "custom-push-history.sqlite3").is_file():
        return []
    with _store(user_id) as db:
        return db.execute("""
            SELECT q.email_id, q.due, q.tries, e.summary_name, e.reason, e.retry_limit, e.recipient,
                   p.summary_id, e.body != '' AS has_body
            FROM email_failure_pushes q JOIN email_attempts e ON e.id = q.email_id
            JOIN attempts p ON p.id = e.push_id
            WHERE q.due <= ? AND e.status = 'failed'
              AND NOT EXISTS (SELECT 1 FROM email_attempts newer WHERE newer.push_id = e.push_id AND newer.id > e.id)
              AND NOT EXISTS (SELECT 1 FROM email_push_attempts manual WHERE manual.email_id = q.email_id
                              AND manual.resend_of IS NOT NULL AND manual.status != 'failed')
        """, (now.astimezone(timezone.utc).isoformat(),)).fetchall()


def claim_email_failure_push(user_id, item):
    # An interrupted or ambiguous push must not be posted twice.
    with _store(user_id) as db:
        return db.execute("""
            UPDATE email_failure_pushes SET due = NULL, tries = tries + 1
            WHERE email_id = ? AND due = ? AND tries = ?
        """, (item["email_id"], item["due"], item["tries"])).rowcount == 1


def retry_email_failure_push(user_id, item, due):
    _write(user_id, """
        UPDATE email_failure_pushes SET due = ?
        WHERE email_id = ? AND tries = ? AND due IS NULL
    """, (due.astimezone(timezone.utc).isoformat(), item["email_id"], item["tries"] + 1))


def mark_final_email_push_failure(user_id, item, attempt_id, retry_limit, *, email_on_failure=False):
    """A cancelled queue or an unconfirmed delivery must never generate an alert."""
    if attempt_id:
        _write(user_id, """
            UPDATE email_push_attempts SET retry_limit = ?, fallback_status = ?
            WHERE id = ? AND email_id = ? AND status = 'failed' AND resend_of IS NULL AND retry_limit IS NULL
              AND EXISTS (SELECT 1 FROM email_failure_pushes
                          WHERE email_id = ? AND tries = ? AND due IS NULL)
        """, (retry_limit, "pending" if email_on_failure else None, attempt_id,
              item["email_id"], item["email_id"], item["tries"] + 1))


def pending_phone_failure_emails(user_id):
    """Read pending work under failure_email_lock, including sends interrupted before claim."""
    if not (user_data_root(user_id) / "custom-push-history.sqlite3").is_file():
        return []
    with _store(user_id) as db:
        return db.execute("""
            SELECT a.id, a.summary_name, a.completed_at, a.retry_number, a.retry_limit, a.reason,
                   e.recipient, p.summary_id,
                   (EXISTS (SELECT 1 FROM email_push_attempts newer WHERE newer.email_id = e.id AND newer.id > a.id)
                    OR EXISTS (SELECT 1 FROM email_attempts newer WHERE newer.push_id = e.push_id AND newer.id > e.id))
                   AS superseded
            FROM email_push_attempts a
            JOIN email_attempts e ON e.id = a.email_id
            JOIN attempts p ON p.id = e.push_id
            WHERE a.fallback_status = 'pending' AND a.status = 'failed' AND a.resend_of IS NULL
        """).fetchall()


def claim_phone_failure_email(user_id, attempt_id, *, eligible):
    # Commit before SMTP. A crash or lost reply must not send the same email again.
    with _store(user_id) as db:
        changed = db.execute("""
            UPDATE email_push_attempts SET fallback_status = ? WHERE id = ? AND fallback_status = 'pending'
        """, ("unknown" if eligible else "cancelled", attempt_id)).rowcount
        return eligible and changed == 1


def start_phone_failure_email(user_id, push_id, name, recipient, subject, body):
    """Persist the exact message before SMTP. An interrupted send stays unconfirmed."""
    return _write(user_id, """
        INSERT INTO phone_failure_emails(push_id, summary_name, recipient, subject, body, attempted_at)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (push_id, name, recipient, subject, body, datetime.now(timezone.utc).isoformat()))


def finish_phone_failure_email(user_id, push_id, row_id, status, reason, *, retry_at=None, manual_of=None):
    try:
        with _store(user_id) as db:
            if row_id:
                if manual_of:
                    # A rejected manual resend keeps the current deadline without consuming a
                    # retry. Acceptance or an uncertain reply must stop automatic delivery.
                    db.execute("BEGIN IMMEDIATE")
                    previous = db.execute("SELECT retry_at FROM phone_failure_emails WHERE id = ?",
                                          (manual_of,)).fetchone()
                    if previous and status == "failed":
                        retry_at = previous["retry_at"]
                    db.execute("UPDATE phone_failure_emails SET retry_at = NULL WHERE id = ?", (manual_of,))
                db.execute("""
                    UPDATE phone_failure_emails SET status = ?, reason = ?, completed_at = ?, retry_at = ? WHERE id = ?
                """, (status, reason, datetime.now(timezone.utc).isoformat(), retry_at, row_id))
            if push_id:
                db.execute("""
                    UPDATE email_push_attempts SET fallback_status = ? WHERE id = ? AND fallback_status = 'unknown'
                """, (status, push_id))
    except (OSError, sqlite3.Error):
        log.warning("Could not record the email result for a failed phone alert.")


def cancel_phone_failure_emails(user_id):
    if (user_data_root(user_id) / "custom-push-history.sqlite3").is_file():
        _write(user_id, """
            UPDATE email_push_attempts SET fallback_status = 'cancelled' WHERE fallback_status = 'pending'
        """, ())
        _write(user_id, "UPDATE phone_failure_emails SET retry_at = NULL WHERE retry_at IS NOT NULL", ())


def exhausted_email_pushes(user_id, recipient):
    """Keep one notice per failed phone alert until it or the underlying email is superseded."""
    if not (user_data_root(user_id) / "custom-push-history.sqlite3").is_file():
        return []
    with _store(user_id) as db:
        return db.execute("""
            SELECT failed.id AS failure_id, failed.summary_name, failed.retry_number, failed.retry_limit,
                   failed.completed_at, failed.reason AS original_reason, p.summary_id,
                   latest.id AS attempt_id, latest.status, latest.completed_at AS latest_result,
                   latest.reason, e.recipient = ? AS same_recipient
            FROM email_push_attempts failed
            JOIN email_attempts e ON e.id = failed.email_id
            JOIN attempts p ON p.id = e.push_id
            JOIN email_push_attempts latest ON latest.id = (
                SELECT a.id FROM email_push_attempts a WHERE a.email_id = failed.email_id
                ORDER BY a.id DESC LIMIT 1
            )
            WHERE failed.retry_limit IS NOT NULL AND failed.status = 'failed'
              AND failed.resend_of IS NULL AND latest.status != 'accepted'
              AND NOT EXISTS (SELECT 1 FROM email_attempts newer WHERE newer.push_id = e.push_id AND newer.id > e.id)
        """, (recipient,)).fetchall()


def exhausted_emails(user_id, recipient):
    """One stable notice per exhausted alert. Follow manual sends without exposing the email."""
    if not (user_data_root(user_id) / "custom-push-history.sqlite3").is_file():
        return []
    with _store(user_id) as db:
        return db.execute("""
            SELECT failed.id AS failure_id, failed.summary_name, failed.retry_limit,
                   failed.completed_at, failed.reason AS original_reason, p.summary_id,
                   latest.id AS email_id, latest.status, latest.completed_at AS latest_result,
                   latest.reason, latest.body != '' AS has_body, latest.recipient = ? AS same_recipient
            FROM email_attempts failed
            JOIN attempts p ON p.id = failed.push_id
            JOIN email_attempts latest ON latest.id = (
                SELECT e.id FROM email_attempts e WHERE e.push_id = failed.push_id
                ORDER BY e.id DESC LIMIT 1
            )
            WHERE failed.status = 'failed' AND failed.retry_number = failed.retry_limit
              AND failed.resend_of IS NULL AND latest.status != 'accepted'
        """, (recipient,)).fetchall()


def _before_id(before):
    if not re.fullmatch(r"[1-9][0-9]{0,18}", before) or int(before) > 2**63 - 1:
        raise ValueError("Invalid history position.")
    return int(before)


# One scheduled occurrence can have multiple push attempts. A later email for any of
# them supersedes this one. Test messages have no push and form independent chains.
_EMAILS = """
    SELECT e.id, e.push_id, p.summary_id, e.summary_name, e.retry_number, e.recipient, e.subject, e.body,
           e.attempted_at, e.completed_at, e.status, e.reason, e.resend_of, child.status AS resend_status,
           (SELECT q.email_due FROM attempts q
            WHERE q.email_due IS NOT NULL AND q.email_tries > 0
              AND q.summary_id = p.summary_id AND q.scheduled_for = p.scheduled_for
              AND q.schedule_revision = p.schedule_revision
              AND NOT EXISTS (SELECT 1 FROM attempts sent
                              WHERE sent.summary_id = p.summary_id AND sent.scheduled_for = p.scheduled_for
                                AND sent.schedule_revision = p.schedule_revision AND sent.id > p.id
                                AND sent.status != 'failed')) AS next_retry_at,
           EXISTS (SELECT 1 FROM attempts a JOIN email_attempts newer ON newer.push_id = a.id
                   WHERE a.summary_id = p.summary_id AND a.scheduled_for = p.scheduled_for
                     AND a.schedule_revision = p.schedule_revision AND newer.id > e.id) AS superseded
    FROM email_attempts e LEFT JOIN attempts p ON p.id = e.push_id
    LEFT JOIN email_attempts child ON child.resend_of = e.id
    WHERE 1=1
"""


def resend_source(user_id, email_id, *, phone_failure=False):
    """Called under failure_email_lock. Never reuse an older or uncertain attempt."""
    sql = _PHONE_FAILURE_EMAILS if phone_failure else _EMAILS
    with _store(user_id) as db:
        row = db.execute(sql + " AND e.id = ?", (email_id,)).fetchone()
    if not row:
        return None
    if row["status"] != "failed":
        raise AlreadyHandled("Only failed emails can be resent.")
    if phone_failure and row["superseded"]:
        raise AlreadyHandled("This phone alert is out of date. Check push history.")
    if row["resend_status"] or row["superseded"] or (phone_failure and row["retried"]):
        raise AlreadyHandled("This email has a newer attempt. Check the latest result.")
    if not row["subject"] or not row["body"]:
        raise AlreadyHandled("There’s no saved message to resend.")
    return row


_EMAIL_PUSHES = """
    SELECT e.id, p.summary_id, e.summary_name, e.retry_number, e.title, e.message,
           e.attempted_at, e.completed_at, e.status, e.reason, q.due AS next_retry_at,
           e.resend_of, child.status AS resend_status,
           (COALESCE(original.recipient != ?, 0) OR EXISTS (
               SELECT 1 FROM email_attempts newer
               WHERE newer.push_id = original.push_id AND newer.id > original.id
           )) AS email_outdated,
           EXISTS (SELECT 1 FROM email_push_attempts newer
                   WHERE newer.email_id = e.email_id AND newer.id > e.id) AS superseded
    FROM email_push_attempts e
    LEFT JOIN email_push_attempts child ON child.resend_of = e.id
    LEFT JOIN email_attempts original ON original.id = e.email_id
    LEFT JOIN attempts p ON p.id = original.push_id
    LEFT JOIN email_failure_pushes q ON q.email_id = e.email_id AND q.tries = e.retry_number + 1
    WHERE 1=1
"""


def email_push_resend_source(user_id, attempt_id, recipient):
    """Read the original payload under failure_email_lock, without exposing a topic or email."""
    with _store(user_id) as db:
        row = db.execute(_EMAIL_PUSHES + " AND e.id = ?", (recipient, attempt_id)).fetchone()
    if not row:
        return None
    if row["status"] != "failed":
        raise AlreadyHandled("Only failed pushes can be resent.")
    if row["resend_status"] or row["superseded"]:
        raise AlreadyHandled("This push has a newer attempt. Check the latest result.")
    if row["email_outdated"]:
        raise AlreadyHandled("This email alert is out of date. Check email history.")
    return row


def claim_email_push_resend(user_id, source):
    """Commit a single child and suspend its queued retry before contacting ntfy."""
    with _store(user_id) as db:
        result = db.execute("""
            INSERT OR IGNORE INTO email_push_attempts
                (email_id, summary_name, retry_number, title, message, attempted_at, resend_of)
            SELECT email_id, summary_name, retry_number, title, message, ?, id
            FROM email_push_attempts WHERE id = ? AND status = 'failed'
        """, (datetime.now(timezone.utc).isoformat(), source["id"]))
        if not result.rowcount:
            raise AlreadyHandled("This push was already handled. Refresh history.")
        # The unconfirmed child blocks automatic delivery, including after a crash.
        # Keep its deadline editable so a rejected resend respects concurrent policy changes.
        return result.lastrowid


_PHONE_FAILURE_EMAILS = """
    SELECT e.id, first.push_id, p.summary_id, e.summary_name, e.recipient, e.subject, e.body,
           e.attempted_at, e.completed_at, e.status, e.reason, e.resend_of, child.status AS resend_status,
           e.retry_number, e.retry_at AS next_retry_at,
           EXISTS (SELECT 1 FROM phone_failure_emails newer WHERE newer.original_id = first.id
                   AND newer.id > e.id AND newer.resend_of IS NULL) AS retried,
           (EXISTS (SELECT 1 FROM email_push_attempts newer WHERE newer.email_id = a.email_id AND newer.id > a.id)
            OR EXISTS (SELECT 1 FROM email_attempts newer
                       WHERE newer.push_id = original.push_id AND newer.id > original.id)) AS superseded
    FROM phone_failure_emails e
    JOIN phone_failure_emails first ON first.id = COALESCE(e.original_id, e.id)
    LEFT JOIN phone_failure_emails child ON child.resend_of = e.id
    LEFT JOIN email_push_attempts a ON a.id = first.push_id
    LEFT JOIN email_attempts original ON original.id = a.email_id
    LEFT JOIN attempts p ON p.id = original.push_id
    WHERE 1=1
"""


def due_phone_failure_email_retries(user_id, now):
    if not (user_data_root(user_id) / "custom-push-history.sqlite3").is_file():
        return []
    with _store(user_id) as db:
        return db.execute(_PHONE_FAILURE_EMAILS + """
            AND e.retry_at <= ? AND e.status = 'failed' AND first.push_id IS NOT NULL
            AND child.id IS NULL ORDER BY e.retry_at
        """, (now.astimezone(timezone.utc).isoformat(),)).fetchall()


def claim_phone_failure_email_retry(user_id, item, *, eligible):
    """Consume the stored deadline and commit the unconfirmed copy before contacting SMTP."""
    with _store(user_id) as db:
        changed = db.execute("""
            UPDATE phone_failure_emails SET retry_at = NULL WHERE id = ? AND retry_at = ? AND status = 'failed'
        """, (item["id"], item["next_retry_at"])).rowcount
        if not changed or not eligible:
            return None
        return db.execute("""
            INSERT INTO phone_failure_emails
                (original_id, summary_name, recipient, subject, body, attempted_at, retry_number)
            SELECT COALESCE(original_id, id), summary_name, recipient, subject, body, ?, retry_number + 1
            FROM phone_failure_emails WHERE id = ?
        """, (datetime.now(timezone.utc).isoformat(), item["id"])).lastrowid


def claim_phone_failure_email_resend(user_id, email_id):
    """Commit one unconfirmed attempt before SMTP, independent of all automatic work."""
    with _store(user_id) as db:
        result = db.execute("""
            INSERT OR IGNORE INTO phone_failure_emails
                (original_id, resend_of, summary_name, recipient, subject, body, attempted_at, retry_number)
            SELECT COALESCE(original_id, id), id, summary_name, recipient, subject, body, ?, retry_number
            FROM phone_failure_emails WHERE id = ? AND status = 'failed'
        """, (datetime.now(timezone.utc).isoformat(), email_id))
        if not result.rowcount:
            raise AlreadyHandled("This email was already handled. Refresh history.")
        return result.lastrowid


def email_page(user_id, source="all", status="all", before=None, *, channel="email", recipient=None):
    """Page through alert emails, their phone notifications or the final follow-up emails."""
    sql = {"email": _EMAILS, "push": _EMAIL_PUSHES, "phone-failure-email": _PHONE_FAILURE_EMAILS}[channel]
    values = [recipient] if channel == "push" else []
    if source == "test":
        sql += " AND p.summary_id IS NULL"
    elif source == "automatic":
        sql += " AND p.summary_id IS NOT NULL"
    elif source != "all":
        sql += " AND p.summary_id = ?"
        values.append(source)
    if status != "all":
        if status not in ("accepted", "failed", "unknown"):
            raise ValueError("Choose a valid delivery status.")
        sql += " AND e.status = ?"
        values.append(status)
    if before is not None:
        sql += " AND e.id < ?"
        values.append(_before_id(before))
    if not (user_data_root(user_id) / "custom-push-history.sqlite3").is_file():
        return {"items": [], "next_before": None}
    with _store(user_id) as db:
        rows = db.execute(sql + " ORDER BY e.id DESC LIMIT ?", [*values, PAGE_SIZE + 1]).fetchall()
    items = [dict(row) for row in rows[:PAGE_SIZE]]
    for item in items:
        if "next_retry_at" not in item:
            continue
        if (item["superseded"] or item.get("email_outdated") or item.get("resend_status")
                or item["status"] == "accepted" or not item["completed_at"]):
            item["next_retry_at"] = None
    return {"items": items, "next_before": items[-1]["id"] if len(rows) > PAGE_SIZE else None}


def latest_delivery(user_id, entry, day):
    """Called under the delivery lock. A manual resend supersedes the scheduled attempt."""
    if not (user_data_root(user_id) / "custom-push-history.sqlite3").is_file():
        return None
    with _store(user_id) as db:
        return db.execute("""SELECT title, message, retry_number, retry_at FROM attempts
                             WHERE summary_id = ? AND scheduled_for = ? AND schedule_revision = ?
                               AND kind = 'scheduled' ORDER BY id DESC LIMIT 1""",
                          (entry["id"], day.isoformat(), entry["revision"])).fetchone()


# Use the same eligibility rules for the display and the atomic resend claim.
# Older logs have no delivery date. Never infer one from the server timestamp.
_ATTEMPTS = """
    SELECT a.*, child.status AS resend_status,
           EXISTS (SELECT 1 FROM attempts AS newer
                   WHERE newer.summary_id = a.summary_id AND newer.scheduled_for = a.scheduled_for
                     AND newer.schedule_revision = a.schedule_revision AND newer.retry_number > 0
                     AND newer.id > a.id) AS retried,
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
        if source["resend_status"] or source["recovered"] or source["retried"]:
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


def page(user_id, summary_id, kind="all", before=None, *, active_entry=None):
    if kind not in ("all", "test", "scheduled"):
        raise ValueError("Choose all notifications, scheduled sends or tests.")
    sql = _ATTEMPTS
    params = [summary_id]
    if kind != "all":
        sql += " AND a.kind = ?"
        params.append(kind)
    if before is not None:
        sql += " AND a.id < ?"
        params.append(_before_id(before))
    with _store(user_id) as db:
        rows = db.execute(sql + " ORDER BY a.id DESC LIMIT ?", [*params, PAGE_SIZE + 1]).fetchall()
    fields = ("id", "attempted_at", "kind", "title", "message", "status", "http_code", "resend_of", "resend_status")
    items = []
    if active_entry:
        from .spending_summaries import zone

        schedule = active_entry["schedule"]
        local = datetime.now(zone(schedule["timezone"]))
        earliest = local.date() - timedelta(days=int(local.hour < schedule["hour"]))
    for row in rows[:PAGE_SIZE]:
        item = {key: row[key] for key in fields}
        item.update(recovered=bool(row["recovered"]), retried=bool(row["retried"]),
                    retry_number=row["retry_number"], retry_limit=row["retry_limit"])
        if (row["retry_at"] and active_entry and row["schedule_revision"] == active_entry["revision"]
                and row["scheduled_for"] >= max(earliest.isoformat(), schedule["starts_on"])
                and row["scheduled_for"] > schedule["last_sent"]
                and not (row["retried"] or row["resend_status"] or row["recovered"])):
            item["retry_at"] = row["retry_at"]
        if row["status"] == "failed":
            item["failure_reason"] = failure_reason(row["http_code"], row["failure_kind"])
        items.append(item)
    return dict(items=items, next_before=items[-1]["id"] if len(rows) > PAGE_SIZE else None)
