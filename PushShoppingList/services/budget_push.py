"""Send changes to monthly budget status without depending on an open browser."""
from collections import Counter
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Timer

from flask import g, has_request_context, session

from . import durable_document_runtime_service as durable
from . import storage_service as storage
from . import user_account_service as accounts
from .file_lock_service import process_lock


_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="budget-push")
_RETRIES = (15, 60, 300)
_FILE = storage.scoped_package_path("budget_push.json")
_DOCUMENT = dict(domain="shopping", document_key="budget_push",
                 source_key="budget_push", source_ref="budget_push.json")
_LEVELS = {"near": 1, "reached": 2, "over": 3}


def spending_changed():
    # A single receipt may write several documents. Evaluate once, after commit
    # and after the request has released the pantry and shopping locks.
    if has_request_context():
        g.budget_spending_changed = True


def _enabled(user):
    return (accounts.account_can_sign_in(user)
            and accounts.notification_preference_enabled(user, "budget_alerts")
            and bool(accounts.notification_topic(user)))


def finish_request(app, error):
    if error is not None or not g.pop("budget_spending_changed", False):
        return
    try:
        from ..routes.main_routes import request_local_calendar_date
        uid = storage.active_user_id()
        if not uid:
            return
        user = getattr(g, "plan_account", None) or accounts.find_user_by_id(uid)
        if _enabled(user):
            _POOL.submit(_run, app, uid, request_local_calendar_date())
    except Exception:
        app.logger.exception("Could not schedule a budget notification")


@contextmanager
def account_context(app, uid):
    """Create a fresh workspace context without reusing a browser session."""
    with app.test_request_context("/"):
        user = accounts.find_user_by_id(uid)
        if not accounts.account_can_sign_in(user):
            yield None
            return
        session["user_id"] = uid
        g.authenticated_user_id = uid
        g.session_identity_validated = True
        g.plan_account = user
        yield user


def _run(app, uid, today, attempt=0):
    try:
        with account_context(app, uid) as user:
            if not _enabled(user):
                return
            if _deliver(uid, today):
                return
    except Exception:
        app.logger.exception("Could not process a budget notification")
    if attempt < len(_RETRIES):
        # Re-read current preferences and spending on every attempt.
        timer = Timer(_RETRIES[attempt], _POOL.submit, args=(_run, app, uid, today, attempt + 1))
        timer.daemon = True
        timer.start()
    else:
        app.logger.warning("Budget push delivery failed after retries")


def _load():
    def legacy():
        return json.loads(_FILE.read_text(encoding="utf-8-sig")) if _FILE.exists() else {}

    if durable.durable_backend_mode() == "db_only":
        workspace, _, _ = durable.active_workspace_identity()
        if durable.database_document_state(workspace_id=workspace, **_DOCUMENT) == "absent":
            return {}
    return durable.load_json_document(legacy, **_DOCUMENT)


def _message(events):
    # The ntfy topic and phone lock screen must not receive transaction details,
    # category names, account identifiers, links to local hosts or dollar amounts.
    labels = {"near": "near the limit", "reached": "at the limit", "over": "over budget"}
    grocery = [e for e in events if e["budget"] == "All groceries"]
    categories = Counter(e["level"] for e in events if e["budget"] != "All groceries")
    parts = []
    for event in grocery:
        parts.append("Groceries " + labels[event["level"]])
    for level in ("over", "reached", "near"):
        n = categories[level]
        if n:
            parts.append(f"{n} {'category' if n == 1 else 'categories'} {labels[level]}")
    return ". ".join(parts) + ". Check Spending in AI Pantry."


def _deliver(uid, today):
    from . import budget_alerts, feedback_service, shopping_workspace

    if storage.active_user_id() != uid:
        return True
    # This lock only serializes push delivery for this workspace. Purchase writes
    # and inbox reads never wait on the phone provider.
    with process_lock(storage.workspace_data_root() / ".locks" / "budget-push.guard", timeout_seconds=12):
        if not _enabled(accounts.find_user_by_id(uid)):
            return True
        muted = feedback_service.load_feedback_payload().get("notification_mutes", {}).get(uid, [])
        if "budget_alerts" in muted:
            return True
        events = list(budget_alerts.active(uid, today))
        if not events:
            return True
        history = _load()
        month = today.isoformat()[:7]
        sent = history.setdefault(month, {})
        pending = []
        for event in events:
            key = shopping_workspace.key(uid, month, event["currency"], event["budget"])
            level = _LEVELS[event["level"]]
            if level > sent.get(key, 0):
                pending.append(event)
                sent[key] = level
        if not pending:
            return True
        result = accounts.send_user_notification(
            uid, "AI Pantry | Budget alert", _message(pending),
            preference_key="budget_alerts", tags="shopping_cart", priority="default")
        if result.get("skipped"):
            return True
        if not result.get("ok"):
            return False
        # Keep compact per-limit high water marks across process restarts. A
        # correction or a read in the inbox must not cause another phone alert.
        recent = {k: history[k] for k in sorted(history)[-13:]}
        durable.save_json_document(
            recent, lambda value: durable.atomic_write_json(_FILE, value),
            db_preferred_create_if_legacy_missing=lambda: not _FILE.exists(), **_DOCUMENT)
        return True
