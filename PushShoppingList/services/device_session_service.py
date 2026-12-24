"""End one browser session without changing the account's other sessions."""

import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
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
        yield db


def _revoked(app, login_id):
    path = _revocations_path(app)
    if not path.exists():
        return False
    with _revocations(path) as db:
        return db.execute(
            "SELECT 1 FROM signed_out WHERE login_id = ? AND expires > ?",
            (login_id, time.time()),
        ).fetchone() is not None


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
        if suppressed or _revoked(app, state["_login_id"]):
            state.clear()
            state.revoked = True
        return state

    def save_session(self, app, session, response):
        # Never renew or attach a user's cookie to a shared public asset.
        if request.endpoint == "static" and getattr(g, "serving_public_asset", False):
            return
        if (session.get("user_id") or session.get("pending_2fa_user_id") or session.get("verification_user_id")) and "_login_id" not in session:
            session["_login_id"] = secrets.token_urlsafe(24)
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
        db.execute(
            "INSERT OR REPLACE INTO signed_out VALUES (?, ?)",
            (login_id, now + current_app.permanent_session_lifetime.total_seconds() + 1),
        )
