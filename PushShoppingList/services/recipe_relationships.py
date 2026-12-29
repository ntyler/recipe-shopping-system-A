"""Private manual links between saved recipes. URLs are locators, never relationship keys."""
from __future__ import annotations

from collections import Counter
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import sqlite3
from uuid import uuid4

from flask import g

from . import recipe_edit_service as edit, related_recipes as related, storage_service as storage
from .file_lock_service import workspace_write_lock
from .recipe_url_service import normalize_recipe_url_key

NOTE_LIMIT = 500
PAGE_SIZE = 20
TYPES = {
    "related": ("Related to", "related", "Keep these recipes together for any reason."),
    "pairs": ("Pairs well with", "pairs", "Serve these dishes together."),
    "uses": ("Uses recipe", "used_in", "The current recipe calls for the selected recipe."),
    "used_in": ("Used in", "uses", "The current recipe is a component of the selected recipe."),
    "variation": ("Variation of", "has_variation", "The current recipe adapts the selected recipe."),
    "has_variation": ("Has variation", "variation", "The selected recipe adapts the current recipe."),
    "alternative": ("Alternative to", "alternative", "Choose either recipe as a substitute for the other."),
    "meal": ("Part of a meal", "meal", "These recipes belong to the same meal."),
}


class LinkError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _path(owner):
    if not owner or storage.safe_user_id(owner) != owner:
        raise LinkError("Sign in to link recipes.", 403)
    return storage.USER_DATA_DIR / owner / "recipe_relationships.sqlite3"


@contextmanager
def _write(owner):
    path = _path(owner)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS links (
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, left_id TEXT NOT NULL, right_id TEXT NOT NULL,
            kind TEXT NOT NULL, note TEXT NOT NULL, revision INTEGER NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            CHECK(left_id < right_id), UNIQUE(owner, left_id, right_id))""")
        db.execute("CREATE INDEX IF NOT EXISTS incoming ON links(owner, right_id)")
        yield db


def identity(raw):
    # Keep the generated key when a later trip through the editor adds a recipe_id.
    for field in ("_relationship_uid", "recipe_uuid", "recipe_id"):
        value = related.text(raw.get(field))
        if value:
            return value
    return ""


def _ensure_identity(link, raw):
    if identity(raw):
        return identity(raw)
    # Legacy files have no immutable identity. Do not change the edit/PDF revision,
    # schedule a food assessment, or write normalized ingredient data back to disk.
    path = edit.recipe_output_json_path(link, output_folder=edit.OUTPUT_FOLDER)
    original = raw
    if edit.durable_runtime.durable_backend_mode() in {"json", "shadow"}:
        if not path.is_file() or edit._read_recipe_output_json(path) != raw:
            raise LinkError("Save this recipe in the editor before linking it.", 409)
        original = json.loads(path.read_text(encoding="utf-8-sig"))
    uid = uuid4().hex
    edit.save_recipe_output_to_path(path, dict(original, _relationship_uid=uid),
                                    url=link, identity_only=True)
    raw["_relationship_uid"] = uid
    return uid


def _rows(owner, uid):
    if not uid:
        return []
    path = _path(owner)
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        # During the first write the file can exist before its schema commits.
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='links'").fetchone():
            return []
        return db.execute("""SELECT * FROM links WHERE owner=? AND (left_id=? OR right_id=?)
                             ORDER BY created_at DESC, id""", (owner, uid, uid)).fetchall()


def _perspective(row, uid):
    left = row["left_id"] == uid
    peer = row["right_id"] if left else row["left_id"]
    return peer, row["kind"] if left else TYPES[row["kind"]][1]


def _available(records, target):
    counts = Counter(identity(raw) for _, raw in records.values())
    for key in related.unique_keys(records, target):
        uid = identity(records[key][1])
        if uid and counts[uid] > 1:
            continue
        yield key


def projection(owner, target, records, books):
    """Resolve both endpoints against today's library, even for incoming links."""
    choices = [dict(value=k, label=v[0], inverse=v[1], description=v[2]) for k, v in TYPES.items()]
    result = dict(types=choices, limit=NOTE_LIMIT, recipes=[])
    uid = identity(records[target][1])
    if not uid:
        return result
    available = {identity(records[k][1]): k for k in _available(records, target)}
    if uid not in available:
        result["unavailable"] = True
        return result
    for row in _rows(owner, uid):
        peer, kind = _perspective(row, uid)
        key = available.get(peer)
        if not key or key == target:
            continue
        card, _, _ = related.recipe_card(*records[key], *books.get(key, ({}, "")), owner)
        result["recipes"].append(dict(card, relationship=dict(
            id=row["id"], revision=row["revision"], type=kind, note=row["note"])))
    return result


def _search(owner, target, records, payload):
    query = payload.get("query", "")
    offset = payload.get("offset", 0)
    if not isinstance(query, str) or len(query) > 200 or type(offset) is not int or offset < 0:
        raise LinkError("Enter a shorter recipe search.")
    books = related.cookbook_rows(records)
    normalized = related.key(query)
    words = normalized.split()
    uid = identity(records[target][1])
    linked = {_perspective(row, uid)[0] for row in _rows(owner, uid)}
    matches = []
    for k in _available(records, target):
        if k == target:
            continue
        link, raw = records[k]
        stored, book = books.get(k, ({}, ""))
        name = next((related.text(item.get(f)) for f in ("display_name", "recipe_title", "name")
                     for item in (raw, stored) if related.text(item.get(f))), "")
        title = related.key(name)
        fields = related.key(f"{name} {book} {raw.get('cookbook_name', '')} {raw.get('cuisine', '')} {raw.get('meal_type', '')}")
        if name and all(word in fields for word in words):
            matches.append((not title.startswith(normalized), title, k))
    rows = []
    for _, _, k in sorted(matches)[offset:offset + PAGE_SIZE]:
        link, raw = records[k]
        stored, book = books.get(k, ({}, ""))
        card, _, _ = related.recipe_card(link, raw, stored, book, owner)
        tags = related.classifications(link, raw, stored)
        rows.append(dict(card, linked=identity(raw) in linked,
                         classification=" · ".join(next(iter(tags[f].values())) for f in ("course", "cuisine") if tags[f])))
    return dict(recipes=rows, more=len(matches) > offset + PAGE_SIZE)


def _locator(url):
    try:
        return normalize_recipe_url_key(url) if isinstance(url, str) else ""
    except ValueError:
        return ""


def _source(records, payload):
    key = _locator(payload.get("url"))
    if key not in records:
        raise LinkError("This recipe is no longer available in your library.", 404)
    return key


def handle(owner, payload):
    action = payload.get("action")
    if action == "search":
        records = related.library_records(owner)
        return _search(owner, _source(records, payload), records, payload)
    if action not in ("create", "update", "remove"):
        raise LinkError("Unknown relationship action.")
    kind, note = payload.get("type", "related"), payload.get("note", "")
    if not isinstance(kind, str) or kind not in TYPES:
        raise LinkError("Select a relationship type.")
    if not isinstance(note, str) or len(note) > NOTE_LIMIT or "\x00" in note:
        raise LinkError(f"Enter a note of up to {NOTE_LIMIT} characters.")
    peer = _locator(payload.get("target"))
    # Serialize first-time identity assignment with other link writers and duplicate merges.
    with workspace_write_lock("restaurant-recipe-duplicates"), edit._RECIPE_OUTPUT_WRITE_LOCK:
        g.pop("_recipe_edit_output_index", None)
        records = related.library_records(owner)
        source = _source(records, payload)
        if peer == source:
            raise LinkError("Choose a different recipe.")
        allowed = set(_available(records, source))
        if source not in allowed or peer not in allowed:
            raise LinkError("Choose an available recipe from your library.", 404)
        if action != "create" and not all(identity(records[k][1]) for k in (source, peer)):
            raise LinkError("This relationship is no longer available.", 409)
        books = related.cookbook_rows(records)
        with _write(owner) as db:
            uid, other = (_ensure_identity(*records[k]) for k in (source, peer))
            left, right = sorted((uid, other))
            value = kind if uid == left else TYPES[kind][1]
            row = db.execute("SELECT * FROM links WHERE owner=? AND left_id=? AND right_id=?",
                             (owner, left, right)).fetchone()
            now = datetime.now(timezone.utc).isoformat()
            if action == "create":
                if row:
                    raise LinkError("These recipes are already linked.", 409)
                db.execute("INSERT INTO links VALUES (?,?,?,?,?,?,1,?,?)",
                           (uuid4().hex, owner, left, right, value, note.strip(), now, now))
            elif (not row or payload.get("id") != row["id"] or type(payload.get("revision")) is not int
                  or row["revision"] != payload["revision"]):
                raise LinkError("This relationship changed. Reopen it to see the latest version.", 409)
            elif action == "update":
                db.execute("UPDATE links SET kind=?, note=?, updated_at=?, revision=revision+1 WHERE id=?",
                           (value, note.strip(), now, row["id"]))
            else:
                db.execute("DELETE FROM links WHERE id=?", (row["id"],))
        return projection(owner, source, records, books)


def prepare_merge(owner, primary, removed):
    if owner and not identity(primary) and any(_rows(owner, identity(raw)) for raw in removed):
        primary["_relationship_uid"] = uuid4().hex


def discard_purged(urls):
    """Purge retains output files for other workflows. Remove their private edges explicitly."""
    owner = storage.active_user_id()
    if not owner or not _path(owner).is_file():
        return
    index = edit.recipe_output_index()
    records = [index.get(normalize_recipe_url_key(url)) for url in urls]
    reassign(owner, [raw for raw in records if raw and raw.get("owner_user_id") in (None, "", owner)])


def reassign(owner, removed, primary=None):
    """Last operation of a duplicate merge/delete. Primary links win collisions."""
    if not owner or not _path(owner).is_file():
        return
    keep = identity(primary) if primary else ""
    with _write(owner) as db:
        for uid in sorted({identity(raw) for raw in removed} - {"", keep}):
            rows = db.execute("SELECT * FROM links WHERE owner=? AND (left_id=? OR right_id=?)",
                              (owner, uid, uid)).fetchall()
            for row in rows:
                peer, kind = _perspective(row, uid)
                db.execute("DELETE FROM links WHERE id=?", (row["id"],))
                if keep and keep != peer:
                    left, right = sorted((keep, peer))
                    db.execute("""INSERT INTO links VALUES (?,?,?,?,?,?,?,?,?)
                                  ON CONFLICT(owner,left_id,right_id) DO NOTHING""",
                               (row["id"], owner, left, right, kind if left == keep else TYPES[kind][1],
                                row["note"], row["revision"] + 1, row["created_at"],
                                datetime.now(timezone.utc).isoformat()))
