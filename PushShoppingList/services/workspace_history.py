"""Account/session-bound receipts for explicitly supported, reversible writes.

Only opaque entry ids and display labels leave the server. The journal is
separate from editable data, never a client-supplied set of changes.
"""
from contextlib import closing
from functools import wraps
from hashlib import sha256
import json
import secrets
import sqlite3
import time

from flask import current_app, g, jsonify, request, session

from . import storage_service as storage
from . import user_management_service as management
from .file_lock_service import workspace_write_lock

LIMIT = 50
LIFETIME = 24 * 3600


class Conflict(ValueError):
    pass


def _owner():
    user = storage.active_user_id()
    token = session.get("admin_csrf")
    if not user or not token:
        return ""
    return sha256(f"{user}:{token}".encode()).hexdigest()


def _path():
    return storage.workspace_data_root() / ".edit-history.sqlite3"


def has_saved_history():
    return bool(_owner() and _path().is_file())


def _db():
    db = sqlite3.connect(_path(), timeout=3)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS edits (
        seq INTEGER PRIMARY KEY, uid TEXT UNIQUE, owner TEXT, area TEXT, record TEXT,
        title TEXT, label TEXT, created REAL, endpoint TEXT, bulk INTEGER,
        payload TEXT, undone INTEGER DEFAULT 0)""")
    db.execute("CREATE INDEX IF NOT EXISTS scope ON edits(owner,area,record,seq)")
    return db


def _record(area, record, title, label, payload, *, bulk=False):
    owner = _owner()
    if not owner:
        return
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if len(data) > 512000 or ";base64," in data:
        g.history_skipped = True
        return
    now = time.time()
    key = owner, area, record
    uid = secrets.token_urlsafe(18)
    with closing(_db()) as db, db:
        db.execute("DELETE FROM edits WHERE created < ?", (now - LIFETIME,))
        db.execute("DELETE FROM edits WHERE owner=? AND area=? AND record=? AND undone=1", key)
        db.execute("""INSERT INTO edits(uid,owner,area,record,title,label,created,endpoint,bulk,payload)
                      VALUES (?,?,?,?,?,?,?,?,?,?)""",
                   (uid, *key, title[:120], label[:160], now, request.endpoint, int(bulk), data))
        db.execute("""DELETE FROM edits WHERE seq IN
                      (SELECT seq FROM edits WHERE owner=? AND area=? AND record=?
                       ORDER BY seq DESC LIMIT -1 OFFSET ?)""", (*key, LIMIT))
    g.history_change = (area, record, uid)


def record(*args, **kwargs):
    # An optional journal failure must never cause a completed edit to be resubmitted.
    try:
        _record(*args, **kwargs)
    except Exception:
        current_app.logger.exception("History receipt unavailable")
        g.history_skipped = True


def _entries(db, area, record):
    rows = db.execute("""SELECT uid, label, title, created, undone, bulk FROM edits
                         WHERE owner=? AND area=? AND record=? AND created>=?
                         ORDER BY seq DESC LIMIT ?""", (_owner(), area, record, time.time()-LIFETIME, LIMIT))
    entries = {"undo": [], "redo": []}
    for row in rows:
        entries.setdefault("title", row["title"])
        entries["redo" if row["undone"] else "undo"].append(dict(
            id=row["uid"], label=row["label"], time=int(row["created"]*1000), bulk=bool(row["bulk"])))
    entries["redo"].reverse()
    return entries


def _status(area, selected=None):
    if not _path().exists():
        return dict(undo=[], redo=[], records=[], record=selected or "")
    with closing(_db()) as db:
        records = [] if selected is not None and area in ("recipe", "shopping") else [dict(row) for row in db.execute("""
            SELECT record,title,MAX(seq) AS latest FROM edits
            WHERE owner=? AND area=? AND created>=? GROUP BY record ORDER BY latest DESC""",
            (_owner(), area, time.time()-LIFETIME))]
        if selected is None:
            selected = records[0]["record"] if records else ""
        return dict(_entries(db, area, selected), records=records, record=selected)


def receipt_states(ids):
    """Resolve chat receipts against the same session, expiration and undo order as History."""
    if not ids or not _owner() or not _path().is_file():
        return {}
    with closing(_db()) as db:
        rows = db.execute("""SELECT uid, area, record, undone FROM edits
                             WHERE owner=? AND created>=? ORDER BY seq DESC""",
                          (_owner(), time.time() - LIFETIME))
        latest = set()
        states = {}
        for row in rows:
            key = (row["area"], row["record"])
            if row["uid"] in ids:
                states[row["uid"]] = "undone" if row["undone"] else "older" if key in latest else "undo"
            if not row["undone"]:
                latest.add(key)
        return states


def _reverse(area, body):
    from . import history_workspaces as workspaces
    from . import entitlement_service as entitlements
    from ..app import ADMIN_ENDPOINTS
    from .user_account_service import is_admin_user
    direction, uid, key = (body.get(k) for k in ("direction", "id", "record"))
    if direction not in ("undo", "redo") or not isinstance(uid, str) or not isinstance(key, str):
        return jsonify(error="Select a history entry."), 400
    if not _path().exists():
        return jsonify(error="History expired."), 409
    with workspace_write_lock("edit-history", timeout_seconds=5), closing(_db()) as db:
        next_entry = _entries(db, area, key)[direction]
        if not next_entry or next_entry[0]["id"] != uid:
            raise Conflict("History changed. Review the latest changes and retry.")
        row = db.execute("SELECT * FROM edits WHERE uid=? AND owner=?", (uid, _owner())).fetchone()
        endpoint = row["endpoint"]
        if endpoint in ADMIN_ENDPOINTS and not is_admin_user(g.plan_account):
            return jsonify(error="You no longer have permission to undo this change."), 403
        entitlements.check_endpoint(endpoint)
        result = workspaces.restore(area, key, json.loads(row["payload"]), direction)
        with db:
            db.execute("UPDATE edits SET undone=? WHERE uid=?", (int(direction=="undo"), uid))
        return jsonify(ok=True, result=result, **_status(area, key))


def history_api():
    from .history_workspaces import AREAS
    if not _owner() or request.headers.get("X-Viewer-User-Id") != storage.active_user_id():
        return jsonify(error="Reopen your account before editing."), 403
    area = request.args.get("area")
    if area not in AREAS:
        return jsonify(error="Unknown workspace."), 400
    try:
        if request.method == "GET":
            return jsonify(ok=True, **_status(area, request.args.get("record")))
        body = request.get_json(silent=True)
        if not management.valid_token(request.headers.get("X-CSRF-Token")) or not isinstance(body, dict):
            return jsonify(error="Refresh before changing history."), 403
        return _reverse(area, body)
    except Conflict as error:
        return jsonify(error=str(error)), 409
    except (ValueError, TimeoutError, OSError, sqlite3.Error):
        current_app.logger.exception("History unavailable")
        return jsonify(error="Could not verify this change. Refresh and check the current values."), 409


def _wrap(view, area, label):
    @wraps(view)
    def tracked(**kwargs):
        from . import history_workspaces as workspaces
        if request.method not in ("POST","PATCH","DELETE","PUT") or not _owner():
            return view(**kwargs)
        if not workspaces.eligible(area):
            return view(**kwargs)
        with workspace_write_lock("edit-history", timeout_seconds=5), workspaces.lock(area):
            try:
                before = workspaces.read(area)
            except Exception:
                current_app.logger.exception("History snapshot unavailable")
                g.history_skipped = True
                return view(**kwargs)
            response = current_app.make_response(view(**kwargs))
            if 200 <= response.status_code < 400:
                try:
                    workspaces.capture(area, label, before, workspaces.read(area), kwargs)
                except Exception:
                    current_app.logger.exception("Could not record this edit")
                    g.history_skipped = True
            return response
    return tracked


def install(app):
    from .history_workspaces import ROUTES
    for area, routes in ROUTES.items():
        for endpoint, label in routes.items():
            app.view_functions[endpoint] = _wrap(app.view_functions[endpoint], area, label)

    @app.after_request
    def edit_history_response(response):
        if request.endpoint == "main_bp.history_api":
            response.cache_control.private = response.cache_control.no_store = True
        if hasattr(g, "history_change"):
            response.headers["X-Edit-History"] = json.dumps(g.history_change)
        elif getattr(g, "history_skipped", False):
            response.headers["X-Edit-History"] = "unavailable"
        return response
