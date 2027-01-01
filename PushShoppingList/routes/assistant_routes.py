"""Account-scoped conversations. A confirmed proposal is claimed once before any write."""
from contextlib import closing
from dataclasses import dataclass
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
# Bulk Pantry Undo and Redo share a deadline with their saved checkbox selections.
KEEP_UNDO_SECONDS = 30 * 24 * 60 * 60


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


def _ensure_keep_history(db):
    # Originally the profile was the primary key, so only one Undo could survive.
    schema = """CREATE TABLE IF NOT EXISTS trash_keep_undo (
        profile TEXT NOT NULL, token TEXT PRIMARY KEY, created REAL NOT NULL,
        kept INTEGER NOT NULL, batch_ids TEXT NOT NULL, undone INTEGER NOT NULL DEFAULT 0,
        stack_order INTEGER NOT NULL DEFAULT 0, selection TEXT)"""
    db.execute(schema)
    legacy = "SELECT 1 FROM pragma_table_info('trash_keep_undo') WHERE name='profile' AND pk=1"
    has_redo = "SELECT 1 FROM pragma_table_info('trash_keep_undo') WHERE name='undone'"
    has_order = "SELECT 1 FROM pragma_table_info('trash_keep_undo') WHERE name='stack_order'"
    has_selection = "SELECT 1 FROM pragma_table_info('trash_keep_undo') WHERE name='selection'"
    if not db.execute(has_selection).fetchone():
        with db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute(legacy).fetchone():
                db.execute("ALTER TABLE trash_keep_undo RENAME TO legacy_keep_undo")
                db.execute(schema)
                db.execute("""INSERT INTO trash_keep_undo(profile,token,created,kept,batch_ids)
                              SELECT profile,token,created,kept,batch_ids FROM legacy_keep_undo""")
                db.execute("DROP TABLE legacy_keep_undo")
            elif not db.execute(has_order).fetchone():  # Another connection may have upgraded first.
                if not db.execute(has_redo).fetchone():
                    db.execute("ALTER TABLE trash_keep_undo ADD COLUMN undone INTEGER NOT NULL DEFAULT 0")
                db.execute("ALTER TABLE trash_keep_undo ADD COLUMN stack_order INTEGER NOT NULL DEFAULT 0")
                # Older rows kept their insertion order. Redo read it in reverse.
                db.execute("UPDATE trash_keep_undo SET stack_order=CASE WHEN undone THEN -rowid ELSE rowid END")
            if not db.execute(has_selection).fetchone():
                db.execute("ALTER TABLE trash_keep_undo ADD COLUMN selection TEXT")
    db.execute("CREATE INDEX IF NOT EXISTS keep_history ON trash_keep_undo(profile, created)")


def _db():
    db = sqlite3.connect(storage_service.workspace_data_root() / ".assistant.sqlite3", timeout=5)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("""CREATE TABLE IF NOT EXISTS turns (
        id TEXT PRIMARY KEY, chat TEXT, profile TEXT, created REAL, question TEXT, answer TEXT,
        photo INTEGER, page TEXT, proposal TEXT, preview TEXT, revision TEXT, state TEXT, outcome TEXT, receipt TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS conversations ON turns(profile, chat, created)")
    db.execute("""CREATE TABLE IF NOT EXISTS trash_exclusions (
        profile TEXT NOT NULL, batch_id TEXT NOT NULL, PRIMARY KEY(profile, batch_id))""")
    _ensure_keep_history(db)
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
        if not writing and "review" in body:
            row = _pending_trash(db, profile, chat, body["review"])
            selection = _selection(json.loads(row["proposal"]), json.loads(row["preview"])) if row else None
            return jsonify(draft=current, selection=selection)
    return jsonify(draft=current)


def _pending_trash(db, profile, chat, turn_id):
    return db.execute("""SELECT preview,proposal FROM turns WHERE profile=? AND chat=? AND id=?
                          AND page='pantry_trash' AND state='pending' AND created>=?""",
                      (profile, chat, turn_id, time.time() - TTL)).fetchone()


def _selection(action, preview):
    # Keep mutable choices separate from the signed-off inventory snapshot.
    if "selection" in action:
        return action["selection"]
    return dict(version=0, selected=list(range(len(preview["lines"]))))


def _set_kept_batches(db, profile, batch_ids, *, keep):
    sql = ("INSERT OR IGNORE INTO trash_exclusions(profile,batch_id) VALUES(?,?)" if keep else
           "DELETE FROM trash_exclusions WHERE profile=? AND batch_id=?")
    db.executemany(sql, ((profile, key) for key in batch_ids))


def _remember_exclusions(db, profile, batch_ids, selected):
    checked = {batch_ids[i] for i in selected}
    kept = _kept_batches(db, profile)
    remove = checked & kept
    add = set(batch_ids) - checked - kept
    _invalidate_keep_history(db, profile, add | remove)
    _set_kept_batches(db, profile, remove, keep=False)
    _set_kept_batches(db, profile, add, keep=True)


def _kept_batches(db, profile):
    return {row[0] for row in db.execute("SELECT batch_id FROM trash_exclusions WHERE profile=?", (profile,))}


def _remembered_selection(db, profile, batch_ids):
    excluded = _kept_batches(db, profile)
    return [i for i, key in enumerate(batch_ids) if key not in excluded]


def _start_trash_review(db, profile, action, revision):
    batch_ids = action["batch_ids"]
    # Older previews only stored positions. Import them once, and only if the
    # full inventory, date, profile and ordered batch IDs match the new review.
    previous = db.execute("""SELECT id,proposal FROM turns WHERE profile=? AND page='pantry_trash'
                             AND state='pending' AND revision=? ORDER BY rowid""", (profile, revision)).fetchall()
    for row in previous:
        old = json.loads(row["proposal"])
        if "batch_ids" not in old:
            old["batch_ids"] = batch_ids
            if "selection" in old:
                _remember_exclusions(db, profile, batch_ids, old["selection"]["selected"])
            db.execute("UPDATE turns SET proposal=? WHERE id=?", (json.dumps(old), row["id"]))
    selected = _remembered_selection(db, profile, batch_ids)
    if len(selected) < len(batch_ids):
        action["selection"] = dict(version=1, selected=selected, remembered=True)


def _checked_selection(db, profile, turn_id, action, preview):
    current = _selection(action, preview)
    if "batch_ids" in action:
        # Another chat may have changed the defaults since this preview opened.
        # Return the new version for review before accepting any stale edit or move.
        selected = _remembered_selection(db, profile, action["batch_ids"])
        if selected != current["selected"]:
            current = action["selection"] = dict(version=current["version"] + 1, selected=selected)
            db.execute("UPDATE turns SET proposal=? WHERE id=?", (json.dumps(action), turn_id))
    return current


def _selection_conflict(current):
    return jsonify(error="The selection changed on another device, in Pantry or in another chat. Review the updated items before confirming.",
                   selection=current), 409


def _sync_kept_batches(db, profile, keys):
    # Update the version seen by open assistants in the same transaction as the
    # Pantry toggle. A confirmation already in flight must re-review the change.
    rows = db.execute("""SELECT id,proposal,preview,created FROM turns WHERE profile=?
                         AND page='pantry_trash' AND state='pending'""", (profile,)).fetchall()
    cutoff = time.time() - TTL
    for row in rows:
        action = json.loads(row["proposal"])
        if "batch_ids" not in action:
            # A positional-only preview cannot safely map a Pantry edit. It must
            # neither confirm the old positions nor import them over this choice.
            db.execute("UPDATE turns SET state='expired', proposal=NULL WHERE id=?", (row["id"],))
        elif row["created"] >= cutoff and not keys.isdisjoint(action["batch_ids"]):
            _checked_selection(db, profile, row["id"], action, json.loads(row["preview"]))


def _keep_request(body, preview):
    if not isinstance(body, dict):
        raise ValueError("Choose expired Pantry items to update.")
    direction = None
    if preview or "undo" in body or "redo" in body:
        direction = "undo" if "undo" in body else "redo"
        version = body.get("selection_version", None if preview else 0)
        if (body.keys() - {direction, "profile", "revision", "ids", "selection_version"}
                or not isinstance(body.get(direction), str) or not body[direction]
                or type(version) is not int or version < 0 or (preview and "ids" not in body)):
            raise ValueError("Choose one saved Keep change.")
        if "ids" not in body:
            return direction, None  # One-click Undo and Redo apply the entire step.
    elif type(body.get("keep")) is not bool or ("id" in body) == ("ids" in body):
        raise ValueError("Choose expired Pantry items to update.")
    requested = body["ids"] if "ids" in body else [body["id"]]
    if (not isinstance(requested, list) or (not requested and not preview)
            or not all(isinstance(key, str) and key for key in requested)):
        raise ValueError("Choose expired Pantry items to update.")
    keys = set(requested)
    if len(keys) != len(requested):
        raise ValueError("Choose each Pantry item only once.")
    return direction, keys


@dataclass
class _KeepStep:
    token: str
    keep: bool
    ids: set
    expires_at: float
    selection: dict


def _keep_history(db, profile):
    rows = db.execute("""SELECT token,kept,batch_ids,undone,created,selection
                         FROM trash_keep_undo WHERE profile=? AND created>?
                         ORDER BY stack_order DESC""", (profile, time.time() - KEEP_UNDO_SECONDS))
    history = {"undo": [], "redo": []}
    for row in rows:
        stack = history["redo" if row["undone"] else "undo"]
        ids = json.loads(row["batch_ids"])
        selection = json.loads(row["selection"]) if row["selection"] else dict(version=0, selected=ids)
        stack.append(_KeepStep(row["token"], bool(row["kept"]), set(ids),
                               row["created"] + KEEP_UNDO_SECONDS, selection))
    return history


def _record_keep_step(db, profile, changed, keep, direction, step):
    # Stack order changes on every move, but neither half of a split gets a new expiry.
    position = db.execute("SELECT COALESCE(MAX(stack_order),0)+1 FROM trash_keep_undo WHERE profile=?",
                          (profile,)).fetchone()[0]
    batches = json.dumps(sorted(changed))
    if not direction:
        db.execute("DELETE FROM trash_keep_undo WHERE profile=? AND undone=1", (profile,))
        db.execute("""INSERT INTO trash_keep_undo(profile,token,created,kept,batch_ids,stack_order)
                      VALUES(?,?,?,?,?,?)""", (profile, secrets.token_urlsafe(18), time.time(), keep, batches, position))
        return
    remaining = step.ids - changed
    if remaining:
        # Leave unchecked batches at the head of this stack with a fresh token.
        db.execute("""INSERT INTO trash_keep_undo(profile,token,created,kept,batch_ids,undone,stack_order)
                      SELECT profile,?,created,kept,?,undone,stack_order FROM trash_keep_undo
                      WHERE profile=? AND token=?""",
                   (secrets.token_urlsafe(18), json.dumps(sorted(remaining)), profile, step.token))
    db.execute("""UPDATE trash_keep_undo SET undone=?,token=?,batch_ids=?,stack_order=?,selection=NULL
                  WHERE profile=? AND token=?""",
               (direction == "undo", secrets.token_urlsafe(18), batches, position, profile, step.token))


def _invalidate_keep_history(db, profile, changed):
    # A manual edit (including an assistant checkbox) is outside the bulk history.
    # Discard affected steps and their dependents in each direction.
    if not changed:
        return
    for stack in _keep_history(db, profile).values():
        blocked = set(changed)
        for step in stack:
            if not blocked.isdisjoint(step.ids):
                db.execute("DELETE FROM trash_keep_undo WHERE profile=? AND token=?", (profile, step.token))
                blocked.update(step.ids)


def _available_keep_steps(history, kept, expired):
    # Starting from the same current state, simulate each path independently.
    # Undo expects the original result, Redo expects its opposite.
    available = {"undo": [], "redo": []}
    for direction, stack in history.items():
        state, blocked = set(kept), set()
        for step in stack:
            keys = step.ids
            was_kept = step.keep if direction == "undo" else not step.keep
            matches = keys.issubset(state) if was_kept else keys.isdisjoint(state)
            if not matches or not keys.issubset(expired) or not blocked.isdisjoint(keys):
                blocked.update(keys)
                continue
            available[direction].append(step)
            state.symmetric_difference_update(keys)
    return available


@assistant_bp.post("/trash-keeps/preview", defaults={"preview": True})
@assistant_bp.route("/trash-keeps", methods=["GET", "POST"])
def trash_keeps(preview=False):
    """Edit Keep defaults and navigate their history without moving inventory."""
    from .pantry_routes import pantry_local_day

    writing = request.method == "POST"
    _, profile = workspace.profile()
    if writing:
        body = request.get_json(silent=True)
        direction, keys = _keep_request(body, preview)
        if body.get("profile") != profile:
            return jsonify(error="Your shopping profile changed. Refresh Pantry and try again."), 409
        inventory = workspace.pantry.load_pantry_inventory()
    with closing(_db()) as db, db:
        db.execute("BEGIN IMMEDIATE" if writing else "BEGIN")
        if writing:
            db.execute("DELETE FROM trash_keep_undo WHERE profile=? AND created<=?",
                       (profile, time.time() - KEEP_UNDO_SECONDS))
        kept = _kept_batches(db, profile)
        history = _keep_history(db, profile)
        has_history = any(history.values())
        if not writing:
            if not kept and not has_history:
                return jsonify(profile=profile, kept=[])
            inventory = workspace.pantry.load_pantry_inventory()
        today = pantry_local_day()
        ids = {item["id"] for item in inventory["items"]
               if (writing or has_history or item["id"] in kept)
               and workspace.pantry.pantry_item_lifecycle_status(item, today)["urgency"] == "expired"}
        available = _available_keep_steps(history, kept, ids)
        if writing:
            step = None
            if direction:
                stack = available[direction]
                if not stack or stack[0].token != body[direction]:
                    return jsonify(error="Your Keep history changed. Review the latest choices and try again."), 409
                step = stack[0]
                if keys is None:
                    keys = step.ids
                elif not keys.issubset(step.ids):
                    return jsonify(error="Choose only items in the current Keep preview."), 400
                keep = step.keep if direction == "redo" else not step.keep
            else:
                keep = body["keep"]
            if body.get("revision") != inventory.revision or not keys.issubset(ids):
                return jsonify(error="Your expired items changed. Refresh Pantry and try again."), 409
            if direction:
                selection = step.selection
                matches = sorted(keys) == selection["selected"]
                if (body.get("selection_version", 0) != selection["version"]
                        or (not preview and selection["version"] and not matches)):
                    return _selection_conflict(selection)
                if preview:
                    # A draft belongs to this exact step. It never moves history or changes Keep.
                    if not matches:
                        selection = dict(version=selection["version"] + 1, selected=sorted(keys))
                        db.execute("UPDATE trash_keep_undo SET selection=? WHERE profile=? AND token=?",
                                   (json.dumps(selection), profile, step.token))
                    return jsonify(selection=selection)
            # Only rows that changed need reversing. Capture the actual before-state
            # under the same lock as the write, never from the browser's snapshot.
            changed = keys - kept if keep else keys & kept
            if changed:
                if direction or "ids" in body:
                    _record_keep_step(db, profile, changed, keep, direction, step)
                else:
                    _invalidate_keep_history(db, profile, changed)
                _set_kept_batches(db, profile, changed, keep=keep)
                _sync_kept_batches(db, profile, changed)
                kept = _kept_batches(db, profile)
                available = _available_keep_steps(_keep_history(db, profile), kept, ids)
        result = dict(profile=profile, kept=sorted(kept & ids))
        if writing and "ids" in body:
            result["changed"] = len(changed)
        # Preview only the next step in each direction, using the same inventory
        # snapshot and changed batches that a matching token would apply.
        if any(available.values()):
            result["revision"] = inventory.revision
        for action, stack in available.items():
            if stack:
                step = stack[0]
                # Include deadlines for the full stack, but only the next action is executable.
                later = [dict(keep=item.keep, count=len(item.ids), selected_count=len(item.selection["selected"]),
                              expires_at=item.expires_at) for item in stack[1:]]
                result[action] = dict(token=step.token, keep=step.keep, count=len(step.ids), available=len(stack),
                                      ids=sorted(step.ids), selection=step.selection, expires_at=step.expires_at,
                                      later=later)
    return jsonify(result)


@assistant_bp.post("/trash-selection")
def save_trash_selection():
    body = request.get_json(silent=True)
    if (not isinstance(body, dict) or not isinstance(body.get("id"), str)
            or not isinstance(body.get("chat"), str) or type(body.get("version")) is not int
            or body["version"] < 0):
        raise ValueError("Choose a pending Pantry preview.")
    _, profile = workspace.profile()
    if body.get("profile") != profile:
        return jsonify(error="Your shopping profile changed. Reopen the assistant."), 409
    with closing(_db()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = _pending_trash(db, profile, body["chat"], body["id"])
        if not row:
            return jsonify(error="This preview is no longer available. Reopen the assistant."), 409
        action, preview = json.loads(row["proposal"]), json.loads(row["preview"])
        current = _checked_selection(db, profile, body["id"], action, preview)
        selected = workspace.trash_indexes(preview, body.get("selected"))
        if current["selected"] != selected:
            if body["version"] != current["version"]:
                return _selection_conflict(current)
            if "batch_ids" in action:
                _remember_exclusions(db, profile, action["batch_ids"], selected)
            current = action["selection"] = dict(version=current["version"] + 1, selected=selected)
            db.execute("UPDATE turns SET proposal=? WHERE id=?", (json.dumps(action), body["id"]))
    return jsonify(selection=current)


def _public(row):
    state = row["state"]
    if state == "pending" and time.time() - row["created"] > TTL:
        state = "expired"
    turn = dict(id=row["id"], question=row["question"], answer=row["answer"], photo=bool(row["photo"]),
                page=row["page"], state=state, outcome=row["outcome"], created=row["created"],
                preview=json.loads(row["preview"]), receipt=json.loads(row["receipt"]))
    if state == "pending" and row["page"] == "pantry_trash":
        turn["selection"] = _selection(json.loads(row["proposal"]), turn["preview"])
    return turn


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
        if preview and action["type"] == "trash_expired":
            _start_trash_review(db, profile, action, revision)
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


def _confirm(key, profile, today, selected=None, selection_version=None):
    with closing(_db()) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT * FROM turns WHERE id=? AND profile=? AND state='pending'
                                AND created>=?""", (key, profile, time.time() - TTL)).fetchone()
            if not row:
                return jsonify(error="This preview is no longer available. Reopen the assistant."), 409
            action = json.loads(row["proposal"])
            approved = row["preview"]
            if action["type"] == "trash_expired":
                preview = json.loads(approved)
                current = _checked_selection(db, profile, key, action, preview)
                selected = workspace.trash_indexes(preview, selected)
                # Legacy clients can confirm an untouched preview only until a selection is saved.
                if selection_version is not None or current["version"]:
                    if (type(selection_version) is not int or selection_version != current["version"]
                            or selected != current["selected"]):
                        return _selection_conflict(current)
                approved = json.dumps(workspace.selected_trash_preview(preview, selected))
                action["selected"] = selected
            db.execute("UPDATE turns SET state='working' WHERE id=?", (key,))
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
        return _confirm(body["id"], profile, _today(body), body.get("selected"), body.get("selection_version"))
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
