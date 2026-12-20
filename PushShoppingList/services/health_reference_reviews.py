"""Administrator-only reference checks. No write path to the public library."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import re
import sqlite3
import time

from PushShoppingList.services import condition_library as library
from PushShoppingList.services import health_reference_ai as ai
from PushShoppingList.services import health_reference_allergy as allergy
from PushShoppingList.services import health_reference_policy as policy
from PushShoppingList.services import health_reference_reconciliation as reconciliation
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
        if db.execute("PRAGMA user_version").fetchone()[0] < 2:
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE INDEX IF NOT EXISTS candidate_history ON reviews(actor,mode,id DESC);
                CREATE TABLE IF NOT EXISTS review_drafts (
                    actor TEXT NOT NULL, condition_id TEXT NOT NULL, baseline TEXT NOT NULL,
                    changes TEXT NOT NULL, created REAL NOT NULL, PRIMARY KEY(actor,condition_id)
                );
                PRAGMA user_version = 2;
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


def draft(payload, actor, require_url=True):
    rows, guide_kinds = library.records_with_guide_kinds()
    if library.revision(rows) != payload.get("revision"):
        raise library.StaleLibrary
    record = payload.get("record")
    if not isinstance(record, dict):
        raise ValueError("Choose a condition first.")
    # Allow a new description to be proposed from the article.
    row = library.validate(dict(record, description=record.get("description") or "Pending"), rows,
                           kind_names=guide_kinds.keys())
    if not record.get("description"):
        row["description"] = ""
    if not record.get("id"):
        key = payload.get("draft_key")
        if not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{32}", key):
            raise ValueError("Reopen the new condition and retry.")
        row["id"] = "draft-" + library.revision([actor, key])
    url = payload.get("url")
    if require_url and url not in row["references"]:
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


def second_opinion(row, url, actor, payload):
    """Only retry a real disagreement on the same current article and draft."""
    with database() as db:
        prior = _actionable(db, row, url)
        primary = ai.model()
        limits = policy.active(db, primary)
    if (not prior or not prior.get("opinion_fields") or prior["id"] != payload.get("id")
            or prior.get("validator_revision") != ai.VALIDATOR_REVISION or prior.get("version") != ai.VERSION
            or prior["snapshot"] != snapshot(row, url) or prior.get("problems") or prior.get("error")
            or payload.get("model") != (limits["secondary"] or primary)):
        raise library.StaleLibrary
    page = source.fetch(url)
    if (page["source_hash"] != prior["source_hash"] or page["url"] != prior["destination"]
            or any(page["passages"].get(k) != p for k, p in prior["citations"].items())):
        raise ValueError("The source changed. Run a fresh review instead.")
    run(row, url, actor, mode="opinion", job=str(prior["id"]), fetched_page=page,
        approved_policy=(primary, limits))


def run(row, url, actor, mode="manual", job=None, reserve=None, previous_hash=None, retry_failed=False,
        fetched_page=None, approved_policy=None):
    # The synchronous API, background jobs and streaming UI use one review pipeline.
    for report in steps(row, url, actor, mode, job, reserve, previous_hash, retry_failed, fetched_page, approved_policy):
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


def _decisions(db, row, url, page):
    """Stop at a different article revision. Never reuse decisions as validation findings."""
    changes = []
    for event in events(db, row, url, -1):
        if event.get("source_hash") and event["source_hash"] != page["source_hash"]:
            break
        decision = event.get("decision")
        if (decision and event.get("version") in ("4", "5", "6", "7", ai.VERSION)
                and event.get("source_hash") == page["source_hash"]
                and decision.get("context") == reconciliation.context(row)):
            changes.extend(decision.get("changes", []))
    return changes


def recheck_duration(row, previous, page):
    """Re-evaluate an earlier review without mutating its evidence, decisions or audit entry."""
    if (previous.get("version") != ai.VERSION or previous.get("validator_revision") != 2
            or previous.get("decision") or previous.get("error") or previous.get("problems")
            or not previous.get("accessible") or previous.get("truncated")
            or previous.get("content_status") != "partial" or previous.get("model") != ai.model()
            or previous.get("reference_id") != library.revision(page["url"])
            or previous.get("destination") != page["url"] or previous.get("source_hash") != page["source_hash"]
            or any(page["passages"].get(pid) != p for pid, p in previous.get("citations", {}).items())):
        return None
    checks = dict(previous["checks"])
    diagnostic = ai.recover_duration(row, page, checks)
    if not diagnostic:
        return None
    # Older reports kept the validated field verdict, not the raw provider response.
    diagnostic["previous_review"] = previous["id"]
    complete = all(checks.get(field, {}).get("status") == "supported" for field in ai.CHECKS)
    citations = dict(previous["citations"])
    citations.update({pid: page["passages"][pid] for pid in diagnostic["passage_ids"]})
    return dict(checks=checks, citations=citations, rechecked_fields=["description"],
                diagnostics=[*previous["diagnostics"], diagnostic], problems={}, attempts=0,
                content_status="supported" if complete else "partial", attention=not complete,
                suggestions=[s for s in previous.get("suggestions", []) if s["field"] not in source.FIELDS])


def steps(row, url, actor, mode="manual", job=None, reserve=None, previous_hash=None, retry_failed=False,
          fetched_page=None, approved_policy=None):
    rid = _start(row, url, actor, mode, job)
    retry_failed = retry_failed or mode == "retry_content"
    result = dict(status="unavailable", version=ai.VERSION, validator_revision=ai.VALIDATOR_REVISION,
                  accessible=False, source_status="unavailable",
                  metadata_status="unable", content_status="skipped", attempts=0, diagnostics=[])
    try:
        page = fetched_page if fetched_page is not None else source.fetch(url)
        if mode == "allergy":
            # A local assessment may use the complete index beyond the model window.
            # Keep its passage count and truncation flag consistent with that index.
            page = source.dietary_view(page)
        result.update(accessible=True, source_status="accessible", destination=page["url"],
                      reference_id=library.revision(page["url"]), article_title=page["title"],
                      source_date=page["source_date"], publisher=page["publisher"],
                      passage_count=len(page["passages"]), truncated=page["truncated"], source_hash=page["source_hash"],
                      related_links=page.get("related_links", []))
        local = allergy.collect(row, page)
        if local:
            result["allergy_citations"] = local
        with database() as db:
            previous = _actionable(db, row, url)
            if mode == "allergy" and not page["truncated"] and not page.get("navigation_only"):
                prior = latest(db, row, url)[2]
                # Supplement current reviews without masking a conflict or failed check.
                if not prior or _outdated(prior, result, row, url):
                    result["local_assessment"] = True
            if mode == "resolve":
                previous = latest(db, row, url)[2]
            decisions = [] if mode in ("fresh", "link") else _decisions(db, row, url, page)
            for other in row["references"]:
                if other == url:
                    continue
                prior = next(events(db, row, other, 1), {})
                if page["url"] == other or (prior.get("destination") == page["url"] and prior.get("accessible")):
                    raise source.ReviewError("Duplicate destination. Keep one direct link to this article.", "duplicate")
        if (previous and ((mode == "manual" and previous.get("decision")) or mode == "retry_content")
                and previous.get("validator_revision") == ai.VALIDATOR_REVISION
                and not previous.get("problems") and not previous.get("error")
                and previous["mode"] in ("manual", "fresh", "complete", "retry_content")
                and previous.get("content_status") in ("supported", "partial", "insufficient", "conflict")
                and previous.get("version") == ai.VERSION
                and previous["snapshot"] == snapshot(row, url) and previous.get("source_hash") == page["source_hash"]
                and previous.get("model") == ai.model()):
            # A link check is not a new AI assessment and must not reset its age.
            result.update(status="checked", reused=previous["id"])
        elif mode in ("link", "allergy") or (mode == "compare" and previous_hash == page["source_hash"]):
            result["status"] = "checked"
        else:
            info = row.get("reference_details", {}).get(url, {})
            retry = None
            # Revision 4 already persisted server-resolved checks keyed by the same
            # target IDs. A failed citation list can be retried without discarding
            # those checks only when the original document and citations still match.
            if (retry_failed and previous and previous.get("version") == ai.VERSION
                    and previous.get("validator_revision") in (4, 5, ai.VALIDATOR_REVISION)
                    and previous.get("destination") == page["url"]
                    and all(page["passages"].get(pid) == p for pid, p in previous.get("citations", {}).items())
                    and previous.get("model") == ai.model()):
                previous_hash = previous.get("source_hash")
                if (previous_hash == page["source_hash"] and previous.get("problems")
                        and previous["condition_hash"] == condition_hash(row)
                        and (previous["snapshot"] == snapshot(row, url) or
                             _matches_decision(previous, row, url, metadata_only=True))):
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
                preview = dict(result, id=rid)
                reconciliation.reconcile(row, url, page, preview, decisions)
                yield preview
                result["model"] = ai.model()
                with database() as db:
                    limits = policy.active(db, result["model"])
                if approved_policy and approved_policy != (result["model"], limits):
                    raise source.ReviewError("Review settings changed. Check the new estimate and try again.")
                if mode == "discovery":
                    result["candidate_for"] = row.get("candidate_for")
                if reserve and hasattr(reserve, "review_policy"):
                    limits = reserve.review_policy(limits)
                    result["gap_descriptions"] = limits["descriptions"]
                if mode == "opinion" and (not previous or str(previous["id"]) != job):
                    raise source.ReviewError("The review changed. Reopen the reference.")
                budget = (lambda model, inputs, outputs: reserve(rid, model, inputs, outputs)) if reserve else None
                report = None
                if (mode == "resolve" and limits.get("preserve") and previous
                        and previous["condition_hash"] == condition_hash(row)
                        and previous.get("model") == result["model"]
                        and previous.get("reference_id") == result["reference_id"]):
                    retained = ai.replay_checks(row, page, previous)
                    pending = {k: "Review this field." for k in ai.CHECKS if k not in retained}
                    if not pending:
                        report = ai._finish(dict(checks=retained, suggestions=[], attention=False,
                                                 previous_review=previous["id"], rechecked_fields=list(retained),
                                                 problems={}, claim_schema=ai.CLAIM_SCHEMA), page, 0, [])
                    elif retained:
                        retry = dict(previous, checks=retained, local_replay=True, suggestions=[],
                                     problems=dict(pending, suggestions="Review unresolved fields."))
                if (mode == "revalidate" and previous and previous["condition_hash"] == condition_hash(row)
                        and previous["snapshot"] == snapshot(row, url)):
                    report = recheck_duration(row, previous, page)
                if not report and mode == "resolve" and limits["attempts"] == 0:
                    raise source.ReviewError("The saved citations could not resolve every check for this source. "
                                             "Use an AI review or add a more specific article.", "checked")
                if not report:
                    report = ai.review(row, page, actor, result["model"], budget, previous=retry, info=info,
                                       policy=limits, opinion=previous if mode == "opinion" else None)
                if getattr(reserve, "blocked", None) and report.get("error"):
                    # The preview budget stopped a call before submission. This is
                    # a link check, never an assessment that replaces valid findings.
                    raise source.ReviewError(reserve.blocked, "checked")
                for claim in report.get("checks", {}).get("description", {}).get("supported_claims", []):
                    for item in claim.get("duration_evidence", []):
                        item.update(reference_id=result["reference_id"], source_hash=page["source_hash"])
                if mode != "content":
                    result.update(source.metadata(page, info))
                report["suggestions"] = result["suggestions"] + [
                    item for item in report["suggestions"] if item["value"] != info.get(item["field"])]
                prior_hash = previous_hash or (previous or {}).get("source_hash")
                changed = bool(prior_hash and prior_hash != page["source_hash"])
                conflict = any(f["state"] == "conflict" for f in result.get("metadata", {}).values())
                status = "attention" if changed or conflict or report["attention"] else "ai"
                if report.get("error") or report["content_status"] in ("partial", "insufficient"):
                    status = "partial"
                    if not result.get("metadata") and report["content_status"] in ("failed", "unavailable"):
                        status = "unavailable"
                result.update(report, changed=changed, status=status)
            if previous and mode in ("content", "metadata"):
                _carry_forward(previous, result, mode, row, url)
            reconciliation.reconcile(row, url, page, result, decisions)
            if result["overall"] in ("update", "conflict") and result["status"] == "ai":
                result["status"] = "attention"
    except source.ReviewError as exc:
        if exc.status == "checked":
            result.update(status="checked", content_status="skipped", notice=str(exc))
        else:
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
        result.setdefault("overall", reconciliation.overall(result))
        finished = time.time()
        with database() as db:
            updated = db.execute("UPDATE reviews SET outcome=?, finished=? WHERE id=? AND finished IS NULL",
                                 (json.dumps(result), finished, rid)).rowcount
            if not updated:
                raise ValueError("This review expired. Retry with the current record.")
    yield dict(result, id=rid, at=timestamp(finished))


def _matches_decision(previous, row, url, metadata_only=False):
    """Trust only the exact source values accepted from this review. A manual edit needs a new check."""
    decision = previous.get("decision") or {}
    changes = [c for c in decision.get("changes", []) if c["action"] != "keep"]
    if not changes:
        return False
    info = dict(row.get("reference_details", {}).get(url, {}))
    for change in changes:
        field = change["field"]
        if (field in ai.PUBLIC or (metadata_only and field not in source.FIELDS)
                or change["validation"] not in ("source", "excerpt", "combined")
                or info.get(field) != change["final"]):
            return False
        info[field] = change["previous"]
    return previous["snapshot"] == snapshot(dict(row, reference_details={url: info}), url)


def _outdated(result, last, row, url):
    return (result.get("version") != ai.VERSION
            or last.get("source_hash") != result.get("source_hash")
            or (result["snapshot"] != snapshot(row, url) and not _matches_decision(result, row, url)))


def stream(row, url, actor, retry=False, fresh=False):
    pipeline = steps(row, url, actor, mode="fresh" if fresh else "retry_content" if retry else "manual")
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
        if entry["mode"] not in ("link", "metadata", "allergy"):
            content = content or entry
        if entry.get("local_assessment") or (entry["mode"] not in ("link", "metadata") and entry["status"] != "checked"):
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
    outdated = assessment and _outdated(assessment, last, row, url)
    if outdated and status not in ("broken", "partial"):
        status = "attention"
    if (last and last["mode"] == "metadata" and not last.get("decision") and status == "none"
            and any(s["field"] in source.FIELDS for s in last.get("suggestions", []))):
        status = "metadata_ready"
    if status in ("attention", "broken", "overdue", "partial"):
        flags.add("attention")
    if not success and not admin:
        flags.add("none")
    flags.add(status)
    overall = (assessment or {}).get("overall")
    if status == "broken":
        overall = "source_unavailable"
    elif outdated and overall != "conflict":
        overall = "attention"
    return dict(status=status, flags=sorted(flags), at=at, overall=overall)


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
    if result and _outdated(result, last, row, url):
        result = dict(result, stale=True)
    if result and last.get("reused") == result["id"]:
        result = dict(result, reused=True)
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
        decision = reconciliation.decision(row, url, result, accepted, payload.get("choices", {}))
        decision["at"] = timestamp(time.time())
        db.execute("UPDATE reviews SET decision=? WHERE id=?", (json.dumps(dict(decision, actor=actor)), result["id"]))
    return decision
