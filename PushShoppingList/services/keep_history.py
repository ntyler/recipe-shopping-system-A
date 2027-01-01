"""Shared availability and expiration rules for Pantry Keep history and reminders."""
from dataclasses import dataclass
import json


# Bulk Pantry Undo and Redo share a deadline with their saved checkbox selections.
KEEP_UNDO_SECONDS = 30 * 24 * 60 * 60


def ensure_schema(db):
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


def kept_batches(db, profile):
    return {row[0] for row in db.execute("SELECT batch_id FROM trash_exclusions WHERE profile=?", (profile,))}


@dataclass
class _KeepStep:
    token: str
    keep: bool
    ids: set
    expires_at: float
    selection: dict


def load(db, profile, now, lifetime=KEEP_UNDO_SECONDS):
    rows = db.execute("""SELECT token,kept,batch_ids,undone,created,selection
                         FROM trash_keep_undo WHERE profile=? AND created>?
                         ORDER BY stack_order DESC""", (profile, now - lifetime))
    history = {"undo": [], "redo": []}
    for row in rows:
        stack = history["redo" if row["undone"] else "undo"]
        ids = json.loads(row["batch_ids"])
        selection = json.loads(row["selection"]) if row["selection"] else dict(version=0, selected=ids)
        stack.append(_KeepStep(row["token"], bool(row["kept"]), set(ids),
                               row["created"] + lifetime, selection))
    return history


def available_steps(history, kept, expired):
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
