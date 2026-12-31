"""Account-scoped conversations. A confirmed proposal is claimed once before any write."""
from contextlib import closing
from datetime import date
import json
import secrets
import sqlite3
import time

from flask import Blueprint, g, jsonify, request

from ..services import assistant_service as assistant, assistant_workspace as workspace
from ..services import storage_service, user_management_service, workspace_history
from ..services.meal_plan_shopping_service import ShoppingPlanError

assistant_bp = Blueprint("assistant_bp", __name__, url_prefix="/api/assistant")
TTL = 15 * 60


@assistant_bp.before_request
def authorize():
    uid = storage_service.active_user_id()
    if (not uid or request.headers.get("X-Viewer-User-Id") != uid or
            not user_management_service.valid_token(request.headers.get("X-CSRF-Token"))):
        return jsonify(error="Refresh to verify your account."), 403
    if request.content_length and request.content_length > 5_250_000:
        return jsonify(error="Choose a smaller photo."), 413
    g.assistant_uid = uid


@assistant_bp.after_request
def private(response):
    response.cache_control.private = response.cache_control.no_store = True
    return response


@assistant_bp.errorhandler(ValueError)
@assistant_bp.errorhandler(ShoppingPlanError)
def invalid(exc):
    return jsonify(error=str(exc)[:450]), 400


@assistant_bp.errorhandler(sqlite3.Error)
@assistant_bp.errorhandler(TimeoutError)
def unavailable(exc):
    return jsonify(error="Could not verify the latest changes. Refresh the assistant before retrying."), 409


def _db():
    db = sqlite3.connect(storage_service.workspace_data_root() / ".assistant.sqlite3", timeout=5)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS turns (
        id TEXT PRIMARY KEY, chat TEXT, profile TEXT, created REAL, question TEXT, answer TEXT,
        photo INTEGER, page TEXT, proposal TEXT, preview TEXT, revision TEXT, state TEXT, outcome TEXT, receipt TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS conversations ON turns(profile, chat, created)")
    return db


def _today(values):
    try:
        today = date.fromisoformat(values.get("today", ""))
        if abs((today - date.today()).days) <= 1:
            return today
    except (ValueError, TypeError):
        pass
    return date.today()


def _recent(db, profile, chat):
    return db.execute("SELECT * FROM turns WHERE profile=? AND chat=? ORDER BY rowid DESC LIMIT 60",
                      (profile, chat)).fetchall()[::-1]


def _public(row):
    state = row["state"]
    if state == "pending" and time.time() - row["created"] > TTL:
        state = "expired"
    return dict(id=row["id"], question=row["question"], answer=row["answer"], photo=bool(row["photo"]),
                page=row["page"], state=state, outcome=row["outcome"], created=row["created"],
                preview=json.loads(row["preview"]), receipt=json.loads(row["receipt"]))


def _with_history(rows):
    turns = [_public(row) for row in rows]
    states = workspace_history.receipt_states({t["receipt"][2] for t in turns if t["receipt"]})
    for turn in turns:
        if turn["receipt"]:
            status = states.get(turn["receipt"][2])
            if status != "undo":
                turn["receipt"] = None
            if status == "undone":
                turn.update(state="undone", outcome="Change undone.")
    return turns


@assistant_bp.get("")
def conversations():
    info = workspace.overview(_today(request.args))
    profile = info["revision"]
    with closing(_db()) as db:
        chats = db.execute("""SELECT chat, question, updated FROM turns JOIN (
                              SELECT min(rowid) AS first_id, max(created) AS updated FROM turns
                              WHERE profile=? GROUP BY chat ORDER BY updated DESC LIMIT 40
                              ) ON turns.rowid=first_id ORDER BY updated DESC""", (profile,))
        choices = [dict(id=row["chat"], title=row["question"][:72], time=row["updated"]) for row in chats]
        chat = request.args.get("chat", choices[0]["id"] if choices else "")
        turns = _with_history(_recent(db, profile, chat)) if chat else []
        if not turns:
            chat = ""
    return jsonify(**info, chats=choices, chat=chat, turns=turns, pages=assistant.PAGES)


@assistant_bp.post("/message")
def message():
    today = _today(request.form)
    _, profile = workspace.profile()
    if request.form.get("profile") != profile:
        return jsonify(error="Your shopping profile changed. Reopen the assistant."), 409
    chat = request.form.get("chat", "")
    question = request.form.get("question", "").strip()
    if len(question) > 3000:
        raise ValueError("Use up to 3,000 characters.")
    photo = assistant.image_data(request.files.get("photo"))
    if not question:
        if not photo:
            raise ValueError("Enter a message or attach a photo.")
        question = "What can you tell me about this photo?"
    with closing(_db()) as db:
        turns = _recent(db, profile, chat) if chat else []
        if chat and not turns:
            return jsonify(error="This conversation is unavailable. Start a new chat."), 409
        if db.execute("SELECT count(*) FROM turns WHERE created>?", (time.time()-60,)).fetchone()[0] >= 20:
            return jsonify(error="Wait a minute before sending more messages."), 429
    history = [dict(question=t["question"], answer=t["answer"], result=t["outcome"], status=t["state"],
                    preview=(t["preview"] or {}).get("lines", [])[:15]) for t in _with_history(turns[-8:])]
    chat = chat or secrets.token_urlsafe(16)
    key = secrets.token_urlsafe(18)
    page = request.form.get("page")
    reply = assistant.respond(g.assistant_uid, today, page if page in assistant.PAGES else "home",
                              request.form.get("recipe", "")[:2000], history, question, photo)
    if workspace.profile()[1] != profile:
        return jsonify(error="Your shopping profile changed. Reopen the assistant."), 409
    action = reply.get("action")
    preview, revision, state = None, "", "answered"
    if action:
        try:
            preview, revision = workspace.change(action, today, key)
            reply["answer"] = "Review the details before confirming."
            reply["page"] = preview["page"]
            state = "pending"
        except (ValueError, ShoppingPlanError) as exc:
            reply["answer"] = str(exc)[:450]
            action = None
    with closing(_db()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        current = _recent(db, profile, chat)
        if (turns and not current) or (current and turns and
                (current[-1]["id"], current[-1]["state"]) != (turns[-1]["id"], turns[-1]["state"])):
            return jsonify(error="This conversation changed. Reopen it to see the latest message."), 409
        db.execute("UPDATE turns SET state='expired', proposal=NULL WHERE chat=? AND state='pending'", (chat,))
        db.execute("INSERT INTO turns VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (key, chat, profile, time.time(), question, reply["answer"], bool(photo), reply.get("page", ""),
                    json.dumps(action), json.dumps(preview), revision, state, "", "null"))
        db.execute("DELETE FROM turns WHERE rowid NOT IN (SELECT rowid FROM turns ORDER BY rowid DESC LIMIT 500) AND state!='working'")
    if preview and reply.get("routine") and request.form.get("routine") == "yes":
        return _confirm(key, profile, today)
    return jsonify(chat=chat, navigate=reply.get("page") if reply.get("navigate") else "")


def _confirm(key, profile, today):
    with closing(_db()) as db:
        with db:
            claimed = db.execute("""UPDATE turns SET state='working' WHERE id=? AND profile=?
                                    AND state='pending' AND created>=?""", (key, profile, time.time() - TTL))
            if not claimed.rowcount:
                return jsonify(error="This preview is no longer available. Reopen the assistant."), 409
            row = db.execute("SELECT * FROM turns WHERE id=?", (key,)).fetchone()
        state, outcome = "failed", "Could not verify this change. Check your workspace before trying again."
        try:
            outcome = workspace.change(json.loads(row["proposal"]), today, key, expected=row["revision"])
            state = "applied"
        except (ValueError, ShoppingPlanError, workspace.pantry.InventoryConflict) as exc:
            outcome = str(exc)[:450]
        finally:
            with db:
                db.execute("UPDATE turns SET state=?,outcome=?,proposal=NULL,receipt=? WHERE id=?",
                           (state, outcome, json.dumps(getattr(g, "history_change", None)), key))
    return jsonify(chat=row["chat"], applied=state == "applied")


@assistant_bp.post("/decision")
def decision():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("id"), str):
        raise ValueError("Choose a preview.")
    _, profile = workspace.profile()
    if body.get("decision") == "confirm":
        return _confirm(body["id"], profile, _today(body))
    if body.get("decision") != "cancel":
        raise ValueError("Choose Confirm or Cancel.")
    with closing(_db()) as db, db:
        if not db.execute("UPDATE turns SET state='cancelled',proposal=NULL WHERE id=? AND profile=? AND state='pending'",
                          (body["id"], profile)).rowcount:
            return jsonify(error="This preview is no longer pending."), 409
    return jsonify(ok=True)


@assistant_bp.post("/forget")
def forget():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("chat"), str) or body.get("confirm") is not True:
        raise ValueError("Confirm the conversation you want to delete.")
    with closing(_db()) as db, db:
        db.execute("DELETE FROM turns WHERE chat=? AND profile=? AND state!='working'",
                   (body["chat"], workspace.profile()[1]))
    return jsonify(ok=True)
