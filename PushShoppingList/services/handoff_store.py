"""One private, expiring shopping snapshot per list. No session data or raw link in storage."""
import json
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from flask import current_app, g
from itsdangerous import BadSignature, URLSafeSerializer

from . import storage_service

DAY = 86400


class TripError(ValueError):
    def __init__(self, message, status=400):
        self.status = status
        super().__init__(message)


def now():
    return int(time.time())


def signer():
    return URLSafeSerializer(current_app.secret_key, salt="shopping-handoff-v1")


def token_id(token):
    try:
        value = signer().loads(token[:256])
        if isinstance(value, str) and len(value) == 32:
            return value
    except (BadSignature, TypeError, ValueError):
        pass
    raise TripError("This shopping link is invalid or has ended.", 410)


@contextmanager
def connection(write=False):
    root = Path(storage_service.USER_DATA_DIR).parent
    path = Path(current_app.config.get("HANDOFF_DB") or root / "shopping-handoffs.sqlite3")
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("""CREATE TABLE IF NOT EXISTS trips(
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, list_id TEXT NOT NULL,
            updated INTEGER NOT NULL, expires INTEGER NOT NULL, state TEXT NOT NULL,
            rev INTEGER NOT NULL, payload TEXT NOT NULL, UNIQUE(owner,list_id))""")
        db.execute("""CREATE TABLE IF NOT EXISTS trip_photos(
            id TEXT PRIMARY KEY, trip TEXT REFERENCES trips(id) ON DELETE CASCADE, jpeg BLOB NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS trip_limits(
            owner TEXT, kind TEXT, stamp INTEGER)""")
        if write:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM trip_limits WHERE stamp < ?", (now()-DAY,))
            db.execute("DELETE FROM trips WHERE (state='active' AND expires<=?) OR updated<?",
                       (now(), now()-30*DAY))
        yield db
        db.commit()
    finally:
        db.close()


def limit(db, owner, kind, maximum, seconds):
    n = db.execute("SELECT count(*) FROM trip_limits WHERE owner=? AND kind=? AND stamp>?",
                   (owner, kind, now()-seconds)).fetchone()[0]
    if n >= maximum:
        raise TripError("This limit has been reached. Try again later.", 429)
    db.execute("INSERT INTO trip_limits VALUES(?,?,?)", (owner, kind, now()))


def create(db, owner, data):
    limit(db, owner, "link", 20, 3600)
    uid = secrets.token_hex(16)
    data.update(id=uid, owner=owner, state="active", rev=1, expires=now()+DAY, created=now(),
                messages=[], events=[], photos=[], scans=[], reads=0)
    try:
        db.execute("INSERT INTO trips VALUES(?,?,?,?,?,?,?,?)",
                   (uid, owner, data["list"], now(), data["expires"], "active", 1, json.dumps(data)))
    except sqlite3.IntegrityError as e:
        raise TripError("This list already has a trip. Refresh to view it.", 409) from e
    return data


def load(db, uid, owner=None):
    row = db.execute("SELECT payload FROM trips WHERE id=? AND (owner=? OR ? IS NULL) AND updated>?",
                     (uid, owner, owner, now()-30*DAY)).fetchone()
    if row:
        data = json.loads(row[0])
        if owner is None and getattr(g, "verified_shopping_owner", None) != data["owner"]:
            from . import user_account_service as accounts
            if not accounts.account_can_sign_in(accounts.find_user_by_id(data["owner"])):
                raise TripError("This shopping link has ended.", 410)
            g.verified_shopping_owner = data["owner"]
        if (data["state"] == "active" and data["expires"] > now() or
                owner and data["state"] == "finished"):
            return data
    raise TripError("This shopping link has ended. Ask for a new one.", 410)


def save(db, data):
    data["rev"] += 1
    data["events"] = data["events"][:80]
    db.execute("UPDATE trips SET payload=?,rev=?,state=?,updated=? WHERE id=?",
               (json.dumps(data), data["rev"], data["state"], now(), data["id"]))


def delete(db, uid):
    db.execute("DELETE FROM trips WHERE id=?", (uid,))


def overview(db, owner):
    return [dict(id=uid, list=ls, rev=rev, state=state, expires=expiry, title=title, shopper=shopper)
            for uid, ls, rev, state, expiry, title, shopper in db.execute(
                """SELECT id,list_id,rev,state,expires,json_extract(payload,'$.title'),
                json_extract(payload,'$.shopper') FROM trips WHERE owner=?
                AND (expires>? OR (state='finished' AND updated>?)) ORDER BY updated DESC""",
                (owner, now(), now()-30*DAY))]


def attach(db, trip, blobs):
    if len(trip["photos"]) + len(blobs) > 75:
        raise TripError("This trip has reached its photo limit. Review the label manually.")
    keys = []
    for blob in blobs:
        key = secrets.token_hex(16)
        db.execute("INSERT INTO trip_photos VALUES(?,?,?)", (key, trip["id"], blob))
        keys.append(key)
    trip["photos"].extend(keys)
    return keys


def photo(db, trip, key):
    row = db.execute("SELECT jpeg FROM trip_photos WHERE trip=? AND id=?", (trip["id"], key)).fetchone()
    if not row:
        raise TripError("Photo unavailable.", 404)
    return row[0]
