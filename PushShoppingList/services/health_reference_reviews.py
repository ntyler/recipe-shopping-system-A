"""Administrator-only reference checks. No write path to the public library."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import re
import sqlite3
import time

from PushShoppingList.services import condition_library as library
from PushShoppingList.services import health_reference_ai as ai
from PushShoppingList.services import health_reference_source as source


@contextmanager
def database():
    path = library._path().with_name("health_reference_reviews.sqlite3")
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(path), timeout=8)) as db, db:
        db.row_factory = sqlite3.Row
        if db.execute("PRAGMA user_version").fetchone()[0] < 1:
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS reviews (
                    id INTEGER PRIMARY KEY, condition_id TEXT NOT NULL, url TEXT NOT NULL,
                    condition_hash TEXT NOT NULL, snapshot TEXT NOT NULL, actor TEXT NOT NULL,
                    mode TEXT NOT NULL, started REAL NOT NULL, finished REAL, outcome TEXT,
                    decision TEXT, job TEXT
                );
                CREATE UNIQUE INDEX IF NOT EXISTS running ON reviews(condition_id,url) WHERE finished IS NULL;
                CREATE INDEX IF NOT EXISTS history ON reviews(condition_id,url,id DESC);
                CREATE TABLE IF NOT EXISTS batches (
                    id TEXT PRIMARY KEY, actor TEXT, started REAL, updated REAL, state TEXT, data TEXT
                );
                CREATE TABLE IF NOT EXISTS monitoring (id INTEGER PRIMARY KEY, settings TEXT);
                CREATE TABLE IF NOT EXISTS reservations (review INTEGER PRIMARY KEY, month TEXT, usd REAL);
                PRAGMA user_version = 1;
                COMMIT;
            """)
        yield db


def timestamp(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="seconds")


def condition_hash(row):
    return library.revision({field: row[field] for field in ai.PUBLIC})


def snapshot(row, url):
    metadata = row.get("reference_details", {}).get(url, {})
    return library.revision([condition_hash(row), url, {k: v for k, v in metadata.items() if v}])


def draft(payload, actor):
    rows = library.records()
    if library.revision(rows) != payload.get("revision"):
        raise library.StaleLibrary
    record = payload.get("record")
    if not isinstance(record, dict):
        raise ValueError("Choose a condition first.")
    # Allow a new description to be proposed from the article.
    row = library.validate(dict(record, description=record.get("description") or "Pending"), rows)
    if not record.get("description"):
        row["description"] = ""
    if not record.get("id"):
        key = payload.get("draft_key")
        if not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{32}", key):
            raise ValueError("Reopen the new condition and retry.")
        row["id"] = "draft-" + library.revision([actor, key])
    url = payload.get("url")
    if url not in row["references"]:
        raise ValueError("Choose a reference from this condition.")
    return row, url


def link_new_record(key, actor, record):
    if not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{32}", key):
        return
    with database() as db:
        for url in record["references"]:
            db.execute("UPDATE reviews SET condition_id=? WHERE condition_id=? AND url=? AND actor=?",
                       (record["id"], "draft-" + library.revision([actor, key]), url, actor))


def _start(row, url, actor, mode, job):
    with database() as db:
        now = time.time()
        db.execute("UPDATE reviews SET finished=?,outcome=? WHERE finished IS NULL AND started<?",
                   (now, json.dumps(dict(status="unavailable", error="Interrupted. Retry this review.")), now-600))
        if db.execute("SELECT count(*) FROM reviews WHERE finished IS NULL").fetchone()[0] >= 3:
            raise ValueError("Review capacity reached. Wait for a running review to finish.")
        try:
            return db.execute("""INSERT INTO reviews
                (condition_id,url,condition_hash,snapshot,actor,mode,started,job) VALUES (?,?,?,?,?,?,?,?)""",
                (row["id"], url, condition_hash(row), snapshot(row, url), actor, mode, now, job)).lastrowid
        except sqlite3.IntegrityError:
            raise ValueError("This reference is already being reviewed.") from None


def run(row, url, actor, mode="manual", job=None, reserve=None, previous_hash=None):
    rid = _start(row, url, actor, mode, job)
    result = dict(status="unavailable", version=ai.VERSION, accessible=False)
    try:
        page = source.fetch(url)
        result.update(accessible=True, destination=page["url"], source_date=page["source_date"],
                      truncated=page["truncated"], source_hash=page["source_hash"])
        # Different saved links can redirect to the very same article.
        with database() as db:
            for other in row["references"]:
                if other == url:
                    continue
                prior = next(events(db, row, other, 1), {})
                if page["url"] == other or (prior.get("destination") == page["url"] and not prior.get("error")):
                    raise source.ReviewError("Duplicate destination. Keep one direct link to this article.", "duplicate")
        if mode == "link" or (mode == "compare" and previous_hash == page["source_hash"]):
            result["status"] = "checked"
        else:
            result["model"] = ai.model()
            budget = (lambda inputs, outputs: reserve(rid, result["model"], inputs, outputs)) if reserve else None
            report = ai.review(row, page, actor, result["model"], budget)
            info = row.get("reference_details", {}).get(url, {})
            report["suggestions"] = [item for item in report["suggestions"] if item["value"] != info.get(item["field"])]
            changed = bool(previous_hash and previous_hash != page["source_hash"])
            result.update(report, changed=changed, status="attention" if changed or report["attention"] else "ai")
    except source.ReviewError as exc:
        result.update(status=exc.status, error=str(exc))
    except Exception:
        # Do not propagate provider messages, scraped content or network details.
        result["error"] = "Review interrupted. Check the source and AI settings, then retry."
    finished = time.time()
    with database() as db:
        changed = db.execute("UPDATE reviews SET outcome=?, finished=? WHERE id=? AND finished IS NULL",
                             (json.dumps(result), finished, rid)).rowcount
        if not changed:
            raise ValueError("This review expired. Retry with the current record.")
    return dict(result, id=rid, at=timestamp(finished))


def events(db, row, url, limit=30):
    for item in db.execute("""SELECT * FROM reviews WHERE condition_id=? AND url=? AND finished IS NOT NULL
                             ORDER BY id DESC LIMIT ?""", (row["id"], url, limit)):
        yield dict(json.loads(item["outcome"]), id=item["id"], mode=item["mode"], at=timestamp(item["finished"]),
                   time=item["finished"], decision=json.loads(item["decision"] or "null"),
                   condition_hash=item["condition_hash"], snapshot=item["snapshot"])


def latest(db, row, url):
    # Link-only checks must not mask the last assessment or erase evidence of failed AI calls.
    entries = events(db, row, url, -1)
    last = assessed = success = content = None
    for entry in entries:
        last = last or entry
        if entry["mode"] != "link":
            content = content or entry
        if entry["mode"] != "link" and entry["status"] != "checked":
            assessed = assessed or entry
        if "checks" in entry:
            success = entry
            break
    return last, content, assessed, success


def summary(db, row, url, days):
    last, _, assessment, success = latest(db, row, url)
    admin = row.get("reference_details", {}).get(url, {}).get("reviewed_at")
    status = "admin" if admin else "none"
    flags = set()
    at = None
    if admin:
        flags.add("admin")
    if success:
        flags.add("ai")
        status = "admin" if admin else success["status"]
        at = success["at"]
        if success["condition_hash"] != condition_hash(row) or success["version"] != ai.VERSION:
            status = "attention"
        if time.time()-success["time"] >= days*86400:
            flags.add("overdue")
            if status != "attention":
                status = "overdue"
        if success["status"] == "attention":
            status = "attention"
    if assessment and assessment.get("error"):
        status = "attention"
    if last and last.get("error"):
        status = "broken" if last["status"] in ("broken", "blocked") else "attention"
    if status in ("attention", "broken", "overdue"):
        flags.add("attention")
    if not success and not admin:
        flags.add("none")
    flags.add(status)
    return dict(status=status, flags=sorted(flags), at=at)


def summaries(rows, days=90):
    with database() as db:
        return {r["id"]: {url: summary(db, r, url, days) for url in r["references"]} for r in rows.values()}


def inspect(row, url):
    with database() as db:
        last, _, assessment, success = latest(db, row, url)
        history = list(events(db, row, url))
    result = last if last and last.get("error") else assessment
    if result and (result["condition_hash"] != condition_hash(row) or
                   (not result.get("decision") and result["snapshot"] != snapshot(row, url))):
        result = dict(result, stale=True)
    return dict(result=result, last_ai=success and success["at"], history=history)


def decide(row, url, payload, actor):
    accepted = payload.get("accepted")
    if not isinstance(accepted, list) or type(payload.get("id")) is not int:
        raise ValueError("Check the selected suggestions.")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        last, _, result, _ = latest(db, row, url)
        if (not result or result["id"] != payload["id"] or last.get("error") or "checks" not in result
                or result["snapshot"] != snapshot(row, url) or result["decision"]):
            raise library.StaleLibrary
        indices = list(range(len(result["suggestions"])))
        if any(type(i) is not int or i not in indices for i in accepted):
            raise ValueError("Unknown suggestion.")
        decision = dict(accepted=accepted, rejected=[i for i in indices if i not in accepted], at=timestamp(time.time()))
        db.execute("UPDATE reviews SET decision=? WHERE id=?", (json.dumps(dict(decision, actor=actor)), result["id"]))
    return decision
