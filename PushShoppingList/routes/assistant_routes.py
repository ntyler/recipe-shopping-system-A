"""Account-scoped conversations. A confirmed proposal is claimed once before any write."""
from contextlib import closing
from datetime import date
import json
import secrets
import sqlite3
import time

from flask import Blueprint, Response, g, jsonify, request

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
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("""CREATE TABLE IF NOT EXISTS turns (
        id TEXT PRIMARY KEY, chat TEXT, profile TEXT, created REAL, question TEXT, answer TEXT,
        photo INTEGER, page TEXT, proposal TEXT, preview TEXT, revision TEXT, state TEXT, outcome TEXT, receipt TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS conversations ON turns(profile, chat, created)")
    db.execute("""CREATE TABLE IF NOT EXISTS drafts (
        profile TEXT NOT NULL, chat TEXT NOT NULL, text TEXT NOT NULL, version INTEGER NOT NULL,
        PRIMARY KEY(profile, chat))""")
    db.execute("""CREATE TABLE IF NOT EXISTS draft_photos (
        profile TEXT NOT NULL, chat TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL, jpeg BLOB NOT NULL,
        PRIMARY KEY(profile, chat), FOREIGN KEY(profile, chat) REFERENCES drafts(profile, chat) ON DELETE CASCADE)""")
    return db


def _today(values):
    from .pantry_routes import pantry_local_day

    try:
        today = date.fromisoformat(values.get("today", ""))
        if abs((today - date.today()).days) <= 1:
            return today
    except (ValueError, TypeError):
        pass
    return pantry_local_day()


def _recent(db, profile, chat):
    return db.execute("SELECT * FROM turns WHERE profile=? AND chat=? ORDER BY rowid DESC LIMIT 60",
                      (profile, chat)).fetchall()[::-1]


def _draft(db, profile, chat):
    row = db.execute("""SELECT text, version, id, name FROM drafts LEFT JOIN draft_photos USING(profile, chat)
                        WHERE profile=? AND chat=?""", (profile, chat)).fetchone()
    if not row:
        return {"text": "", "version": 0}
    result = dict(text=row["text"], version=row["version"])
    if row["id"]:
        result["photo"] = dict(id=row["id"], name=row["name"])
    return result


def _photo(db, profile, chat, photo_id):
    row = db.execute("SELECT jpeg FROM draft_photos WHERE profile=? AND chat=? AND id=?",
                     (profile, chat, photo_id)).fetchone()
    return row["jpeg"] if row else None


@assistant_bp.get("/draft/photo")
def draft_photo():
    _, profile = workspace.profile()
    if request.args.get("profile") != profile:
        return jsonify(error="Your shopping profile changed. Reopen the assistant."), 409
    with closing(_db()) as db:
        jpeg = _photo(db, profile, request.args.get("chat"), request.args.get("id"))
    if not jpeg:
        return jsonify(error="This draft photo is no longer available."), 404
    return Response(jpeg, mimetype="image/jpeg", headers={"X-Content-Type-Options": "nosniff"})


@assistant_bp.route("/draft", methods=["GET", "POST"])
def draft():
    writing = request.method == "POST"
    multipart = writing and request.mimetype == "multipart/form-data"
    body = request.args
    if writing:
        body = request.form if multipart else request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("chat"), str):
        raise ValueError("Choose a conversation.")
    chat = body["chat"]  # The empty ID is the unsent first message of New chat.
    _, profile = workspace.profile()
    if body.get("profile") != profile:
        return jsonify(error="Your shopping profile changed. Reopen the assistant."), 409
    jpeg = None
    if writing:
        text, version = body.get("text"), body.get("version")
        remove = body.get("remove_photo", False)
        if multipart:
            version = request.form.get("version", type=int)
            uploads = request.files.getlist("photo")
            if len(uploads) != 1 or not uploads[0] or remove:
                raise ValueError("Choose one photo.")
        if (not isinstance(text, str) or len(text) > 3000 or
                type(version) is not int or version < 0 or type(remove) is not bool):
            raise ValueError("Check your draft and use up to 3,000 characters.")
        if multipart:
            jpeg = assistant.photo_bytes(uploads[0])
            filename = uploads[0].filename.replace("\\", "/").split("/")[-1]
            filename = "".join(c for c in filename if c.isprintable()).strip()[:160] or "Photo"
    with closing(_db()) as db, db:
        db.execute("BEGIN IMMEDIATE" if writing else "BEGIN")
        if chat and not db.execute("SELECT 1 FROM turns WHERE profile=? AND chat=? LIMIT 1",
                                   (profile, chat)).fetchone():
            return jsonify(error="This conversation is no longer available."), 404
        current = _draft(db, profile, chat)
        if writing and "photo_id" in body and body["photo_id"] != current.get("photo", {}).get("id", ""):
            return jsonify(error="Your draft changed on another device.", draft=current), 409
        if writing and (current["text"] != text or jpeg or remove):
            if current["version"] != version:
                return jsonify(error="Your draft changed on another device.", draft=current), 409
            # Keep the version after erasing the text so a delayed save cannot restore it.
            db.execute("""INSERT INTO drafts(profile,chat,text,version) VALUES(?,?,?,?)
                          ON CONFLICT(profile,chat) DO UPDATE SET text=excluded.text, version=excluded.version""",
                       (profile, chat, text, version + 1))
            if jpeg:
                db.execute("""INSERT OR REPLACE INTO draft_photos(profile,chat,id,name,jpeg)
                              VALUES(?,?,?,?,?)""", (profile, chat, secrets.token_urlsafe(16), filename, jpeg))
            elif remove:
                db.execute("DELETE FROM draft_photos WHERE profile=? AND chat=?", (profile, chat))
            current = _draft(db, profile, chat)
    return jsonify(draft=current)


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
        db.execute("BEGIN")
        chats = db.execute("""SELECT chat, question, updated FROM turns JOIN (
                              SELECT min(rowid) AS first_id, max(created) AS updated FROM turns
                              WHERE profile=? GROUP BY chat ORDER BY updated DESC LIMIT 40
                              ) ON turns.rowid=first_id ORDER BY updated DESC""", (profile,))
        choices = [dict(id=row["chat"], title=row["question"][:72], time=row["updated"]) for row in chats]
        chat = request.args.get("chat", choices[0]["id"] if choices else "")
        turns = _with_history(_recent(db, profile, chat)) if chat else []
        if not turns:
            chat = ""
        current = _draft(db, profile, chat)
    return jsonify(**info, chats=choices, chat=chat, turns=turns, pages=assistant.PAGES, draft=current)


@assistant_bp.post("/message")
def message():
    today = _today(request.form)
    _, profile = workspace.profile()
    if request.form.get("profile") != profile:
        return jsonify(error="Your shopping profile changed. Reopen the assistant."), 409
    chat = request.form.get("chat", "")
    draft_chat = chat
    raw_text = request.form.get("question", "").replace("\r\n", "\n")
    question = raw_text.strip()
    if len(question) > 3000:
        raise ValueError("Use up to 3,000 characters.")
    photo_id = request.form.get("photo_id", "")
    jpeg = assistant.photo_bytes(request.files.get("photo"))
    if photo_id and (jpeg or "draft_version" not in request.form):
        raise ValueError("Choose one photo from the current draft.")
    with closing(_db()) as db:
        db.execute("BEGIN")
        turns = _recent(db, profile, chat) if chat else []
        if chat and not turns:
            return jsonify(error="This conversation is unavailable. Start a new chat."), 409
        current_draft = _draft(db, profile, draft_chat)
        if "draft_version" in request.form and (
                request.form["draft_version"] != str(current_draft["version"]) or raw_text != current_draft["text"]
                or photo_id != current_draft.get("photo", {}).get("id", "")):
            return jsonify(error="Your draft changed on another device.", draft=current_draft), 409
        if photo_id:
            jpeg = _photo(db, profile, draft_chat, photo_id)
        if not question:
            if not jpeg:
                raise ValueError("Enter a message or attach a photo.")
            question = "What can you tell me about this photo?"
        if db.execute("SELECT count(*) FROM turns WHERE created>?", (time.time()-60,)).fetchone()[0] >= 20:
            return jsonify(error="Wait a minute before sending more messages."), 429
    history = [dict(question=t["question"], answer=t["answer"], page=t["page"], result=t["outcome"], status=t["state"],
                    preview=(t["preview"] or {}).get("lines", [])[:15]) for t in _with_history(turns[-8:])]
    chat = chat or secrets.token_urlsafe(16)
    key = secrets.token_urlsafe(18)
    page = request.form.get("page")
    reply = assistant.respond(g.assistant_uid, today, page if page in assistant.PAGES else "home",
                              request.form.get("recipe", "")[:2000], history, question, assistant.image_url(jpeg))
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
                   (key, chat, profile, time.time(), question, reply["answer"], bool(jpeg), reply.get("page", ""),
                    json.dumps(action), json.dumps(preview), revision, state, "", "null"))
        db.execute("DELETE FROM turns WHERE rowid NOT IN (SELECT rowid FROM turns ORDER BY rowid DESC LIMIT 500) AND state!='working'")
        # The model call may have taken long enough for another device to start a new draft.
        if ((raw_text or photo_id) and raw_text == current_draft["text"]
                and photo_id == current_draft.get("photo", {}).get("id", "")):
            cleared = db.execute("UPDATE drafts SET text='', version=version+1 WHERE profile=? AND chat=? AND version=?",
                                 (profile, draft_chat, current_draft["version"]))
            if cleared.rowcount and photo_id:
                db.execute("DELETE FROM draft_photos WHERE profile=? AND chat=? AND id=?", (profile, draft_chat, photo_id))
        db.execute("""DELETE FROM drafts WHERE chat!='' AND NOT EXISTS (
                      SELECT 1 FROM turns WHERE turns.profile=drafts.profile AND turns.chat=drafts.chat)""")
    if preview and action["type"] == "add_list" and reply.get("routine") and request.form.get("routine") == "yes":
        return _confirm(key, profile, today)
    return jsonify(chat=chat, navigate=reply.get("page") if reply.get("navigate") else "")


def _confirm(key, profile, today, selected=None):
    with closing(_db()) as db:
        with db:
            claimed = db.execute("""UPDATE turns SET state='working' WHERE id=? AND profile=?
                                    AND state='pending' AND created>=?""", (key, profile, time.time() - TTL))
            if not claimed.rowcount:
                return jsonify(error="This preview is no longer available. Reopen the assistant."), 409
            row = db.execute("SELECT * FROM turns WHERE id=?", (key,)).fetchone()
            action = json.loads(row["proposal"])
            approved = row["preview"]
            if action["type"] == "trash_expired":
                # Invalid selections roll back the claim so the user can correct them.
                approved = json.dumps(workspace.selected_trash_preview(json.loads(approved), selected))
                action["selected"] = sorted(selected)
        state, outcome = "failed", "Could not verify this change. Check your workspace before trying again."
        try:
            outcome = workspace.change(action, today, key, expected=row["revision"])
            state = "applied"
        except (ValueError, ShoppingPlanError, workspace.pantry.InventoryConflict) as exc:
            outcome = str(exc)[:450]
        finally:
            with db:
                db.execute("UPDATE turns SET state=?,outcome=?,proposal=NULL,preview=?,receipt=? WHERE id=?",
                           (state, outcome, approved if state == "applied" else row["preview"],
                            json.dumps(getattr(g, "history_change", None)), key))
    return jsonify(chat=row["chat"], applied=state == "applied")


@assistant_bp.post("/decision")
def decision():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("id"), str):
        raise ValueError("Choose a preview.")
    _, profile = workspace.profile()
    if body.get("decision") == "confirm":
        return _confirm(body["id"], profile, _today(body), body.get("selected"))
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
    _, profile = workspace.profile()
    with closing(_db()) as db, db:
        db.execute("DELETE FROM turns WHERE chat=? AND profile=? AND state!='working'",
                   (body["chat"], profile))
        db.execute("DELETE FROM drafts WHERE chat=? AND profile=?", (body["chat"], profile))
    return jsonify(ok=True)
