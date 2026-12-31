"""Track signed-in browsers separately and end only the current login on sign-out."""

import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

from flask import current_app, g, request, session
from flask.sessions import SecureCookieSessionInterface

from PushShoppingList.services import user_account_service


SIGNED_OUT_COOKIE = "shopping_signed_out"


def _revocations_path(app):
    configured = app.config.get("SESSION_REVOCATIONS_FILE")
    return Path(configured) if configured else user_account_service.USERS_FILE.with_suffix(".revoked.sqlite3")


@contextmanager
def _revocations(path):
    with closing(sqlite3.connect(path)) as db, db:
        # Readers can arrive while the first sign-out is creating the file.
        db.execute("CREATE TABLE IF NOT EXISTS signed_out (login_id TEXT PRIMARY KEY, expires REAL)")
        db.execute("""CREATE TABLE IF NOT EXISTS active_logins (
            login_id TEXT PRIMARY KEY, owner TEXT NOT NULL, device TEXT NOT NULL,
            first_seen REAL NOT NULL, last_seen REAL NOT NULL, expires REAL NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS login_owner ON active_logins(owner, last_seen)")
        db.execute("CREATE INDEX IF NOT EXISTS login_expiry ON active_logins(expires)")
        yield db


def _login_status(app, login_id, owner):
    path = _revocations_path(app)
    if not path.exists():
        return False, 0
    with _revocations(path) as db:
        return db.execute(
            """SELECT EXISTS(SELECT 1 FROM signed_out WHERE login_id = ? AND expires > ?),
                      COALESCE((SELECT last_seen FROM active_logins WHERE login_id = ? AND owner = ?), 0)""",
            (login_id, time.time(), login_id, owner),
        ).fetchone()


def _record_activity(app, state):
    # Keep the activity index separate from account preferences and notification registrations.
    from .device_status_service import device_description

    previous = getattr(state, "previous_login", None)
    owner = state.get("user_id")
    current = (state["_login_id"], owner) if owner and not state.get("is_guest") else None
    now = time.time()
    if previous == current and (not current or now - state.last_recorded < 60):
        return
    path = _revocations_path(app)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _revocations(path) as db:
        if previous and previous != current:
            db.execute("DELETE FROM active_logins WHERE login_id = ? AND owner = ?", previous)
        if current:
            device = device_description(request.user_agent.string)["device_label"]
            expires = now + app.permanent_session_lifetime.total_seconds()
            db.execute("DELETE FROM active_logins WHERE expires <= ?", (now,))
            # A request already in flight at logout must not put the login back in the list.
            db.execute("""
                INSERT INTO active_logins (login_id, owner, device, first_seen, last_seen, expires)
                SELECT ?, ?, ?, ?, ?, ?
                WHERE NOT EXISTS (SELECT 1 FROM signed_out WHERE login_id = ? AND expires > ?)
                ON CONFLICT(login_id) DO UPDATE SET
                    device = excluded.device, last_seen = excluded.last_seen, expires = excluded.expires
                WHERE active_logins.owner = excluded.owner AND active_logins.last_seen < excluded.last_seen
            """, (*current, device, now, now, expires, current[0], now))
    state.previous_login = current
    state.last_recorded = now


def account_sessions():
    """Return only display metadata for the signed-in account, newest other browser first."""
    def timestamp(value):
        return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="seconds")

    _record_activity(current_app, session)
    with _revocations(_revocations_path(current_app)) as db:
        rows = db.execute(
            """SELECT login_id = ?, device, first_seen, last_seen FROM active_logins
               WHERE owner = ? AND expires > ? ORDER BY last_seen DESC""",
            (session["_login_id"], session["user_id"], time.time()),
        ).fetchall()
    return [
        {"current": bool(current), "device": device, "first_seen": timestamp(first), "last_seen": timestamp(last)}
        for current, device, first, last in rows
    ]


class DeviceSessionInterface(SecureCookieSessionInterface):
    """Give each signed Flask cookie a stable ID across rolling renewals."""

    def open_session(self, app, request):
        state = super().open_session(app, request)
        if not state or not (state.get("user_id") or state.get("pending_2fa_user_id") or state.get("verification_user_id")):
            return state
        if "_login_id" not in state:
            # A pre-upgrade cookie must resolve to the same ID on replay.
            cookie = request.cookies.get(self.get_cookie_name(app), "")
            state["_login_id"] = sha256(cookie.encode()).hexdigest()
        suppressed = state.get("user_id") and SIGNED_OUT_COOKIE in request.cookies
        revoked, state.last_recorded = _login_status(app, state["_login_id"], state.get("user_id"))
        if suppressed or revoked:
            state.clear()
            state.revoked = True
        elif state.get("user_id"):
            state.previous_login = (state["_login_id"], state["user_id"])
        return state

    def save_session(self, app, session, response):
        # Never renew or attach a user's cookie to a shared public asset.
        if request.endpoint == "static" and getattr(g, "serving_public_asset", False):
            return
        if (session.get("user_id") or session.get("pending_2fa_user_id") or session.get("verification_user_id")) and "_login_id" not in session:
            session["_login_id"] = secrets.token_urlsafe(24)
        if g.get("session_identity_validated") and request.endpoint != "static":
            try:
                _record_activity(app, session)
            except (OSError, sqlite3.Error):
                # Session visibility should never block a successful sign-in.
                app.logger.warning("Could not update the signed-in browser list.", exc_info=True)
        super().save_session(app, session, response)


def signed_out_on_device():
    return SIGNED_OUT_COOKIE in request.cookies or getattr(session, "revoked", False)


def revoke_current_login():
    # Flask signs cookies but cannot withdraw copies held by concurrent requests.
    # Retain just the opaque ID until even the last cookie would have expired.
    login_id = session.get("_login_id")
    if not login_id:
        return
    from .entitlement_service import end_session
    end_session()
    path = _revocations_path(current_app)
    path.parent.mkdir(parents=True, exist_ok=True)
    now = time.time()
    with _revocations(path) as db:
        db.execute("DELETE FROM signed_out WHERE expires <= ?", (now,))
        db.execute("DELETE FROM active_logins WHERE login_id = ?", (login_id,))
        db.execute(
            "INSERT OR REPLACE INTO signed_out VALUES (?, ?)",
            (login_id, now + current_app.permanent_session_lifetime.total_seconds() + 1),
        )
