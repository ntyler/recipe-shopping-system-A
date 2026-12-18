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


def run(row, url, actor, mode="manual", job=None, reserve=None, previous_hash=None, retry_failed=False):
    # The synchronous API, background jobs and streaming UI use one review pipeline.
    for report in steps(row, url, actor, mode, job, reserve, previous_hash, retry_failed):
        if report["status"] != "pending":
            return report


def _carry_forward(previous, result, mode, row, url):
    """Keep pending suggestions from the other stage only for an identical draft and article."""
    if (not previous or previous.get("decision") or previous.get("version") != ai.VERSION
            or previous["snapshot"] != snapshot(row, url) or previous.get("source_hash") != result["source_hash"]):
        return
    want_metadata = mode == "content"
    pending = [item for item in previous.get("suggestions", []) if (item["field"] in source.FIELDS) == want_metadata]
    if not pending:
        return
    result["carried"] = len(pending)
    if want_metadata:
        result.update(metadata=previous["metadata"], metadata_status=previous["metadata_status"],
                      suggestions=pending + result["suggestions"])
        if result.get("error"):
            result["status"] = "partial"
    else:
        result.update(checks=previous.get("checks", {}), content_status=previous["content_status"],
                      citations=previous.get("citations", {}), problems=previous.get("problems", {}),
                      suggestions=result["suggestions"] + pending)
    stage = "metadata" if want_metadata else "content"
    result["retained"] = previous.get("retained") if previous.get("retained", {}).get("stage") == stage else dict(
        stage=stage, id=previous["id"], at=previous["at"])


def steps(row, url, actor, mode="manual", job=None, reserve=None, previous_hash=None, retry_failed=False):
    rid = _start(row, url, actor, mode, job)
    retry_failed = retry_failed or mode == "retry_content"
    result = dict(status="unavailable", version=ai.VERSION, accessible=False, source_status="unavailable",
                  metadata_status="unable", content_status="skipped", attempts=0, diagnostics=[])
    try:
        page = source.fetch(url)
        result.update(accessible=True, source_status="accessible", destination=page["url"],
                      source_date=page["source_date"], publisher=page["publisher"],
                      passage_count=len(page["passages"]), truncated=page["truncated"], source_hash=page["source_hash"])
        with database() as db:
            previous = _actionable(db, row, url) if retry_failed or mode in ("metadata", "content") else None
            for other in row["references"]:
                if other == url:
                    continue
                prior = next(events(db, row, other, 1), {})
                if page["url"] == other or (prior.get("destination") == page["url"] and prior.get("accessible")):
                    raise source.ReviewError("Duplicate destination. Keep one direct link to this article.", "duplicate")
        if mode == "link" or (mode == "compare" and previous_hash == page["source_hash"]):
            result["status"] = "checked"
        else:
            info = row.get("reference_details", {}).get(url, {})
            retry = None
            if retry_failed and previous and previous.get("version") == ai.VERSION:
                previous_hash = previous.get("source_hash")
                if (previous_hash == page["source_hash"] and previous.get("problems")
                        and previous["condition_hash"] == condition_hash(row)
                        and (previous["snapshot"] == snapshot(row, url) or previous.get("decision"))):
                    retry = previous
                    # A prior disambiguation remains valid only if the heading is still present.
                    title = previous.get("metadata", {}).get("title", {})
                    if title.get("method") == "AI matched heading" and title.get("value") in page["title_candidates"]:
                        page["detected"]["title"] = {k: title[k] for k in ("method", "value", "evidence")}
            if mode == "content":
                result.update(metadata_status="skipped", suggestions=[])
                page["title_candidates"] = []
            else:
                result.update(source.metadata(page, info))
            if mode == "metadata":
                result["status"] = "metadata"
            else:
                result.update(status="pending", content_status="pending")
                yield dict(result, id=rid)
                result["model"] = ai.model()
                budget = (lambda inputs, outputs: reserve(rid, result["model"], inputs, outputs)) if reserve else None
                report = ai.review(row, page, actor, result["model"], budget, previous=retry)
                if mode != "content":
                    result.update(source.metadata(page, info))
                report["suggestions"] = result["suggestions"] + [
                    item for item in report["suggestions"] if item["value"] != info.get(item["field"])]
                changed = bool(previous_hash and previous_hash != page["source_hash"])
                conflict = any(f["state"] == "conflict" for f in result.get("metadata", {}).values())
                status = "attention" if changed or conflict or report["attention"] else "ai"
                if report.get("error") or report["content_status"] in ("partial", "insufficient"):
                    status = "partial"
                    if not result.get("metadata") and report["content_status"] in ("failed", "unavailable"):
                        status = "unavailable"
                result.update(report, changed=changed, status=status)
            if previous and mode in ("content", "metadata"):
                _carry_forward(previous, result, mode, row, url)
    except source.ReviewError as exc:
        result.update(status=exc.status, source_status=exc.status, error=str(exc))
        result["diagnostics"].append(dict(stage="source", field="url", attempt=1, reason=str(exc)))
    except Exception:
        result["error"] = "Review interrupted. Check the source and AI settings, then retry."
    finally:
        # A closed stream or an unexpected provider failure must not discard source evidence.
        if result["status"] == "pending":
            result.setdefault("error", "Content check interrupted. Retry content validation.")
            result.update(status="partial" if result.get("metadata") else "unavailable", content_status="unavailable")
            result["diagnostics"].append(dict(stage="content", field="content", attempt=result["attempts"],
                                               reason=result["error"]))
        finished = time.time()
        with database() as db:
            updated = db.execute("UPDATE reviews SET outcome=?, finished=? WHERE id=? AND finished IS NULL",
                                 (json.dumps(result), finished, rid)).rowcount
            if not updated:
                raise ValueError("This review expired. Retry with the current record.")
    yield dict(result, id=rid, at=timestamp(finished))


def stream(row, url, actor, retry=False):
    pipeline = steps(row, url, actor, mode="retry_content" if retry else "manual")
    # Start before sending headers so capacity and duplicate checks still return HTTP errors.
    first = next(pipeline)

    def lines():
        with closing(pipeline):
            if first["status"] == "pending":
                yield json.dumps(dict(result=first)) + "\n"
                next(pipeline)
            yield json.dumps(inspect(row, url)) + "\n"
    return lines()


def events(db, row, url, limit=30):
    for item in db.execute("""SELECT * FROM reviews WHERE condition_id=? AND url=? AND finished IS NOT NULL
                             ORDER BY id DESC LIMIT ?""", (row["id"], url, limit)):
        yield dict(json.loads(item["outcome"]), id=item["id"], mode=item["mode"], at=timestamp(item["finished"]),
                   source_url=item["url"],
                   time=item["finished"], decision=json.loads(item["decision"] or "null"),
                   condition_hash=item["condition_hash"], snapshot=item["snapshot"])


def latest(db, row, url):
    # Link-only checks must not mask the last assessment or erase evidence of failed AI calls.
    entries = events(db, row, url, -1)
    last = assessed = success = content = None
    for entry in entries:
        last = last or entry
        if entry["mode"] not in ("link", "metadata"):
            content = content or entry
        if entry["mode"] not in ("link", "metadata") and entry["status"] != "checked":
            assessed = assessed or entry
        if entry["mode"] != "metadata" and entry.get("checks") and not entry.get("error"):
            success = entry
            break
    return last, content, assessed, success


def summary(db, row, url, days):
    last, _, assessment, success = latest(db, row, url)
    admin = row.get("reference_details", {}).get(url, {}).get("reviewed_at")
    status = "admin" if admin else "none"
    info = row.get("reference_details", {}).get(url, {})
    flags = {"missing_" + field for field in source.FIELDS if not info.get(field)}
    flags.add("missing_metadata" if flags else "metadata_complete")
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
    if assessment and (assessment.get("content_status") in ("failed", "unavailable") or assessment.get("problems")):
        flags.add("content_failed")
    if assessment and assessment["status"] == "partial" and status != "broken":
        status = "partial"
    if last and last["status"] == "checked" and assessment and last.get("source_hash") != assessment.get("source_hash"):
        status = "attention"
    if (last and last["mode"] == "metadata" and not last.get("decision") and status == "none"
            and any(s["field"] in source.FIELDS for s in last.get("suggestions", []))):
        status = "metadata_ready"
    if status in ("attention", "broken", "overdue", "partial"):
        flags.add("attention")
    if not success and not admin:
        flags.add("none")
    flags.add(status)
    return dict(status=status, flags=sorted(flags), at=at)


def summaries(rows, days=90):
    with database() as db:
        return {r["id"]: {url: summary(db, r, url, days) for url in r["references"]} for r in rows.values()}


def _actionable(db, row, url):
    return next((item for item in events(db, row, url, -1) if item["status"] != "checked"), None)


def inspect(row, url):
    with database() as db:
        last, _, _, success = latest(db, row, url)
        history = list(events(db, row, url))
        result = _actionable(db, row, url)
    if result and (result["condition_hash"] != condition_hash(row) or
                   last.get("source_hash") != result.get("source_hash") or
                   (result.get("suggestions") and result.get("version") != ai.VERSION) or
                   (not result.get("decision") and result["snapshot"] != snapshot(row, url))):
        result = dict(result, stale=True)
    return dict(result=result, last_ai=success and success["at"], history=history)


def decide(row, url, payload, actor):
    accepted = payload.get("accepted")
    if not isinstance(accepted, list) or type(payload.get("id")) is not int:
        raise ValueError("Check the selected suggestions.")
    # Recheck the source before accepting edits. Never hold a SQLite lock during HTTPS.
    if accepted:
        with database() as db:
            prior = _actionable(db, row, url)
        if not prior or prior["id"] != payload["id"] or prior["decision"] or prior["snapshot"] != snapshot(row, url):
            raise library.StaleLibrary
        try:
            page = source.fetch(url)
        except source.ReviewError as exc:
            raise ValueError("Cannot verify the current article. " + str(exc)) from None
        if prior.get("source_hash") != page["source_hash"] or prior.get("version") != ai.VERSION:
            raise ValueError("The source or review version changed. Review this article again before applying edits.")
        for pid, citation in prior.get("citations", {}).items():
            if page["passages"].get(pid) != citation:
                raise library.StaleLibrary
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM reviews WHERE condition_id=? AND url=? AND finished IS NULL",
                      (row["id"], url)).fetchone():
            raise library.StaleLibrary
        result = _actionable(db, row, url)
        last = next(events(db, row, url, 1), {})
        if (not result or result["id"] != payload["id"] or not result.get("suggestions")
                or last.get("source_hash") != result.get("source_hash")
                or result["snapshot"] != snapshot(row, url) or result["decision"]):
            raise library.StaleLibrary
        indices = list(range(len(result["suggestions"])))
        if any(type(i) is not int or i not in indices for i in accepted):
            raise ValueError("Unknown suggestion.")
        decision = dict(accepted=accepted, rejected=[i for i in indices if i not in accepted], at=timestamp(time.time()))
        db.execute("UPDATE reviews SET decision=? WHERE id=?", (json.dumps(dict(decision, actor=actor)), result["id"]))
    return decision
