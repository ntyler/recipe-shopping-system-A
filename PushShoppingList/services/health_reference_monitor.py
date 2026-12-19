"""Opt-in monitoring. Only the application server starts the periodic loop."""
from datetime import datetime, timezone
import json
import logging
import math
import threading
import time

from PushShoppingList.services import condition_library as library, health_reference_ai as ai
from PushShoppingList.services import health_reference_reviews as reviews
from PushShoppingList.services import user_account_service as accounts
from PushShoppingList.services.health_reference_source import ReviewError

DEFAULTS = dict(enabled=False, link_days=7, change_days=30, review_days=90, calls=40, usd=None)
LOG = logging.getLogger(__name__)


def _read(db):
    item = db.execute("SELECT settings FROM monitoring WHERE id=1").fetchone()
    return {**DEFAULTS, **(json.loads(item[0]) if item else {})}


def settings():
    with reviews.database() as db:
        return _read(db)


def _totals(db):
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    count, amount = db.execute("SELECT COUNT(*), COALESCE(SUM(usd),0) FROM reservations WHERE month=?", (month,)).fetchone()
    return month, count, amount


def configure(actor, values=None):
    if values is not None:
        if not isinstance(values, dict) or type(values.get("enabled")) is not bool:
            raise ValueError("Check the monitoring settings.")
        clean = dict(DEFAULTS, actor=actor, enabled=values["enabled"])
        for key in ("link_days", "change_days", "review_days", "calls"):
            value = values.get(key)
            if type(value) is not int or not 1 <= value <= (10000 if key == "calls" else 365):
                raise ValueError("Choose 1–365 days per interval and 1–10,000 calls per month.")
            clean[key] = value
        amount = values.get("usd")
        if amount is not None:
            if type(amount) not in (int, float) or not 0 < amount <= 100000 or not math.isfinite(amount):
                raise ValueError("Enter a positive monthly limit in USD or leave it blank.")
            clean["usd"] = amount
        with reviews.database() as db:
            db.execute("INSERT OR REPLACE INTO monitoring VALUES(1,?)", (json.dumps(clean),))
    with reviews.database() as db:
        current = _read(db)
        _, calls, amount = _totals(db)
    return dict(settings={k: current[k] for k in DEFAULTS}, used=calls, reserved=round(amount, 5),
                priced=ai.estimate(ai.model()) is not None)


def reserve(rid, model, inputs, outputs):
    # Reserve conservatively using UTF-8 bytes and the full output limit, even on timeouts.
    cost = ai.estimate(model, inputs, outputs)
    with reviews.database() as db:
        db.execute("BEGIN IMMEDIATE")
        current = _read(db)
        month, calls, amount = _totals(db)
        if not current["enabled"]:
            raise ReviewError("Monitoring is disabled.")
        if calls >= current["calls"]:
            raise ReviewError("Monthly scheduled AI call limit reached.")
        if current["usd"] is not None:
            if cost is None or db.execute("SELECT 1 FROM reservations WHERE month=? AND usd IS NULL", (month,)).fetchone():
                raise ReviewError("Missing model pricing. Scheduled AI is paused to protect the spending limit.")
            if amount + cost > current["usd"]:
                raise ReviewError("Monthly scheduled review budget would be exceeded.")
        # Version 1 uses the review ID as the primary key. Negative IDs reserve
        # the single repair attempt independently without changing existing ledgers.
        if db.execute("SELECT 1 FROM reservations WHERE review=?", (rid,)).fetchone():
            rid = -rid
        db.execute("INSERT INTO reservations VALUES(?,?,?)", (rid, month, cost))


def due(current, now):
    tasks = []
    model = ai.model()
    with reviews.database() as db:
        for row in library.records().values():
            if not row["active"]:
                continue
            for url in row["references"]:
                last, content, _, success = reviews.latest(db, row, url)
                if last and last["time"] > now-86400:
                    continue
                if (not success or success["time"] <= now-current["review_days"]*86400
                        or success["version"] != ai.VERSION or success["model"] != model
                        or success.get("validator_revision") != ai.VALIDATOR_REVISION
                        or success["condition_hash"] != reviews.condition_hash(row)):
                    mode = "scheduled"
                elif not content or content["time"] <= now-current["change_days"]*86400:
                    mode = "compare"
                elif last["time"] <= now-current["link_days"]*86400:
                    mode = "link"
                else:
                    continue
                tasks.append(dict(id=row["id"], url=url, snapshot=reviews.snapshot(row, url), mode=mode,
                                  previous_hash=success and success.get("source_hash")))
    return tasks


def tick():
    from PushShoppingList.services import health_reference_jobs as jobs

    config = settings()
    actor = config.get("actor")
    if not config["enabled"] or not accounts.is_admin_user(accounts.find_user_by_id(actor)):
        return
    if (jobs.progress() or {}).get("state") in jobs.ACTIVE:
        return
    tasks = due(config, time.time())
    if tasks:
        return jobs.start(actor, tasks, scheduled=True)


def start_monitor():
    def loop():
        while True:
            try:
                tick()
            except Exception:
                LOG.exception("Health reference monitoring could not run")
            time.sleep(3600)
    threading.Thread(target=loop, name="health-reference-monitor", daemon=True).start()
