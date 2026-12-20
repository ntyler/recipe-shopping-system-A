"""One bounded library batch at a time, with durable progress and per-source outcomes."""
import json
import logging
import threading
import time
from uuid import uuid4

from PushShoppingList.services import condition_library as library, health_reference_ai as ai
from PushShoppingList.services import health_reference_reviews as reviews, user_account_service as accounts
from PushShoppingList.services import health_reference_monitor as monitor
from PushShoppingList.services import health_reference_combined as combined
from PushShoppingList.services import health_reference_policy as policy
from PushShoppingList.services import health_reference_gaps as gaps
from PushShoppingList.services import health_reference_queue as queue
from PushShoppingList.services import condition_restriction_review as restrictions

LOG = logging.getLogger(__name__)
ACTIVE = ("running", "stopping")


def statuses(rows=None):
    return reviews.summaries(rows if rows is not None else library.records(), monitor.settings()["review_days"])


def catalog(rows):
    return dict(reviews=statuses(rows), combined=combined.summaries(rows))


def plan(payload, actor=None):
    if payload.get("mode") == "restrictions":
        return restrictions.plan(payload, actor)
    if payload.get("mode") == "resolve":
        return gaps.plan(payload, actor)
    scope = payload.get("scope")
    mode = payload.get("mode", "complete")
    if mode not in ("metadata", "content", "complete"):
        raise ValueError("Choose a review mode.")
    if scope not in ("selected", "none", "attention", "overdue", "all", "retry", "missing_title",
                     "missing_publisher", "missing_source_date", "missing_metadata", "content_failed"):
        raise ValueError("Choose a review scope.")
    selected = payload.get("selected", [])
    if not isinstance(selected, list) or not all(isinstance(item, str) for item in selected):
        raise ValueError("Choose the conditions to include.")
    retry = set()
    if scope == "retry":
        previous = progress(payload.get("job"))
        if previous and previous["state"] not in ACTIVE:
            retry = {(item["id"], item["url"]) for item in previous["errors"]}
    rows = library.records()
    state = statuses(rows)
    tasks = []
    for row in rows.values():
        rid = row["id"]
        if not row["active"]:
            continue
        for url in row["references"]:
            if (scope == "all" or (scope == "selected" and rid in selected) or
                    (scope == "retry" and (rid, url) in retry) or scope in state[rid][url]["flags"]):
                tasks.append(dict(id=rid, url=url, snapshot=reviews.snapshot(row, url), mode=mode,
                                  retry_failed=scope in ("retry", "content_failed") and mode != "metadata"))
    model = None if mode == "metadata" else ai.model()
    unit = 0 if mode == "metadata" else ai.estimate(model)
    with reviews.database() as db:
        limits = policy.active(db, model) if model else None
    if limits:
        for task in tasks:
            task["approved_policy"] = (model, limits)
    preview = dict(conditions=len({t["id"] for t in tasks}), total=len(tasks), model=model, mode=mode,
                   **(policy.preview(limits, model, len(tasks)) if limits else {}),
                   cost=round(len(tasks)*unit, 4) if unit is not None else None,
                   token=library.revision([tasks, model, unit, mode]))
    return preview, tasks


def _expire(db):
    db.execute("""UPDATE batches SET state='interrupted' WHERE state IN ('running','stopping') AND updated<?""",
               (time.time()-900,))


def progress(job=None, cancel=False, actor=None):
    if job is not None and not isinstance(job, str):
        raise ValueError("Invalid batch.")
    with reviews.database() as db:
        _expire(db)
        row = (db.execute("SELECT * FROM batches WHERE id=?", (job,)) if job else
               db.execute("SELECT * FROM batches ORDER BY started DESC LIMIT 1")).fetchone()
        if row:
            data = json.loads(row["data"])
            if actor is not None and row["actor"] != actor and (data.get("classify") or data.get("general")):
                return None
            state = row["state"]
            if cancel and job and state == "running":
                db.execute("UPDATE batches SET state='stopping' WHERE id=? AND state='running'", (job,))
                state = "stopping"
            return dict(data, id=row["id"], state=state, at=reviews.timestamp(row["started"]))


def _write(job, data, state=None):
    with reviews.database() as db:
        db.execute("""UPDATE batches SET updated=?, data=?, state=COALESCE(?,state)
                      WHERE id=? AND state IN ('running','stopping')""",
                   (time.time(), json.dumps(data), state, job))


def _resolve_one(job, actor, task, data, row, index_links):
    def checkpoint():
        if (progress(job)["state"] != "running" or not accounts.is_admin_user(accounts.find_user_by_id(actor))
                or library.revision(library.records().get(task["id"])) != task["snapshot"]):
            raise gaps.Stopped()
        _write(job, data)

    try:
        if not row or not row["active"]:
            raise ValueError("This condition changed. Preview again.")
        item = gaps.resolve(row, actor, task, data, checkpoint, index_links)
    except ValueError as exc:
        item = dict(id=task["id"], name=data["current"], after="technical", errors=[str(exc)],
                    notes=[], unresolved=[], candidates=0, descriptions=0, proposals=0)
    if item["errors"] or item["after"] == "technical":
        data["failed"] += 1
        data["errors"].append(dict(id=task["id"], name=data["current"],
                                   message=" ".join(item["errors"]) or "Retry incomplete checks."))
    elif item["after"] == "verified":
        data["completed"] += 1
    else:
        data["partial"] += 1
    if item["after"] == "verified":
        data["newly_verified"] += int(item.get("before") != "verified")
    elif item.get("improved"):
        data["improved"] += 1
    data["attention"] += int(item["after"] != "verified")
    data["candidates"] += item["candidates"]
    data["descriptions"] += item["descriptions"]
    data["suggestions"] += item["proposals"]
    data["awaiting"] += int(bool(item["proposals"]))
    data["results"].append(item)
    data["current"] = data["activity"] = ""
    _write(job, data)
    return item.get("stopped")


def _work(job, actor, tasks, data):
    state = "complete"
    index_links = {}
    try:
        for task in tasks:
            if data["scheduled"]:
                config = monitor.settings()
                if not config["enabled"] or config.get("actor") != actor:
                    state = "cancelled"
                    break
            if progress(job)["state"] != "running" or not accounts.is_admin_user(accounts.find_user_by_id(actor)):
                state = "cancelled"
                break
            row = library.records().get(task["id"])
            data["current"] = row["name"] if row else "Unknown condition"
            _write(job, data)
            if task["mode"] == "resolve":
                reason = _resolve_one(job, actor, task, data, row, index_links)
                if reason:
                    data["notice"] = reason
                    state = "cancelled" if reason == "Review cancelled." else "limited"
                    break
                continue
            url = task["url"]
            try:
                if (not row or not row["active"]
                        or (url and url not in row["references"] and task.get("origin") != "discovered")
                        or (reviews.snapshot(row, url) if url else library.revision(row)) != task["snapshot"]):
                    raise ValueError("Record changed. Review the updated entry separately.")
                if task["mode"] == "restrictions":
                    def checkpoint():
                        if (progress(job)["state"] != "running"
                                or not accounts.is_admin_user(accounts.find_user_by_id(actor))):
                            raise gaps.Stopped()
                        _write(job, data)
                    result = restrictions.run(task, row, data, actor, checkpoint, index_links)
                else:
                    result = reviews.run(row, url, actor, mode=task["mode"], job=job,
                                         approved_policy=task.get("approved_policy"),
                                         reserve=monitor.reserve if data["scheduled"] else None,
                                         previous_hash=task.get("previous_hash"), retry_failed=task.get("retry_failed", False))
            except ValueError as exc:
                result = {"error": str(exc)}
            data["suggestions"] += len(result.get("suggestions", [])) - result.get("carried", 0)
            if result.get("status") == "partial":
                data["partial"] += 1
            elif result.get("error"):
                data["failed"] += 1
            else:
                data["completed"] += 1
            if result.get("error") or result.get("retry"):
                message = result.get("error") or "Some proposals need another evidence check."
                data["errors"].append(dict(id=task["id"], url=url, name=data["current"], message=message))
                if task.get("resolve_ids"):
                    data["errors"][-1]["resolve_ids"] = list(task["resolve_ids"])
                if task["mode"] == "restrictions" and result.get("error"):
                    if len(data["results"]) < data["failed"]+data["completed"]+data["partial"]:
                        data["results"].append(dict(name=data["current"], id=task["id"], issues=[]))
                    if message not in data["results"][-1]["issues"]:
                        data["results"][-1]["issues"].append(message)
                    data["results"][-1]["outcome"] = "Technical failure"
            if result.get("error") or result.get("status") in ("attention", "partial"):
                data["attention"] += 1
            data["current"] = ""
            _write(job, data)
            if data.get("notice"):
                state = "cancelled" if data["notice"] == "Review cancelled." else "limited"
                break
    except gaps.Stopped:
        state = "cancelled"
    except Exception:
        LOG.exception("Reference review batch interrupted")
        state = "interrupted"
    finally:
        data["current"] = ""
        _write(job, data, state)


def start(actor, tasks, scheduled=False):
    if not tasks:
        raise ValueError("No eligible references in this scope.")
    job = uuid4().hex
    data = dict(total=len(tasks), scheduled=scheduled, mode=tasks[0]["mode"], current="", completed=0,
                errors=[], failed=0, partial=0, attention=0, suggestions=0)
    if data["mode"] == "restrictions":
        origin = tasks[0].get("origin")
        data.update(general=origin in ("general","general_check"), checking=origin == "general_check", classify=origin == "classify",
                    complete_food=origin == "complete",
                    supporting=tasks[0].get("options", {}).get("supporting", False),
                    auto_approve_ai=tasks[0].get("options", {}).get("auto_approve_ai", False),
                    calls=0, max_calls=sum(t["calls"] for t in tasks), reserved=0,
                    results=[], tokens=0, usage_cost=None, model=tasks[0]["model"])
    if data["mode"] == "resolve":
        data.update(results=[], calls=0, candidates=0, descriptions=0, awaiting=0, reserved=0,
                    improved=0, newly_verified=0, activity="", options=tasks[0]["options"],
                    max_calls=sum((len(t["urls"])+t["search_limit"])*t["options"]["attempts"] for t in tasks))
    with reviews.database() as db:
        _expire(db)
        if db.execute("SELECT 1 FROM batches WHERE state IN ('running','stopping')").fetchone():
            raise ValueError("A library review is already running. Check progress before starting another.")
        now = time.time()
        db.execute("INSERT INTO batches VALUES(?,?,?,?,?,?)", (job, actor, now, now, "running", json.dumps(data)))
    threading.Thread(target=_work, args=(job, actor, tasks, data), daemon=True, name="health-reference-batch").start()
    return progress(job)


def handle(action, payload, actor):
    if action in ("queue", "stage", "save_drafts", "refresh_candidate", "dismiss_proposal", "discard_stage"):
        return queue.handle(action, payload, actor)
    if action == "monitor":
        return monitor.configure(actor, payload.get("settings"))
    if action in ("preview", "start"):
        preview, tasks = plan(payload, actor)
        if action == "preview":
            return preview
        if payload.get("token") != preview["token"]:
            raise ValueError("Review scope or model changed. Preview the review again.")
        if preview["mode"] in ("resolve", "restrictions") and payload.get("confirmed") is not True:
            raise ValueError("Confirm the batch limits first.")
        return dict(batch=start(actor, tasks))
    if action in ("progress", "cancel"):
        return dict(batch=progress(payload.get("job"), cancel=action == "cancel", actor=actor))
    if action == "statuses":
        result = catalog(library.records())
        return dict(statuses=result["reviews"], combined=result["combined"])
    raise ValueError("Unknown reference review action.")
