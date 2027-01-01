"""Monthly grocery limits live with the account, independently of cart and pantry edits."""
import json
import re
from datetime import datetime, timezone
from uuid import uuid4

from . import durable_document_runtime_service as durable
from . import pantry_receipts, pantry_service, shopping_workspace
from .file_lock_service import workspace_write_lock
from .storage_service import scoped_package_path


DEFAULT_ALERT = 80
ALERT_LEVELS = (0, 75, 80, 90, 100)
_FILE = scoped_package_path("grocery_budgets.json")
_DOCUMENT = dict(domain="shopping", document_key="grocery_budgets",
                 source_key="grocery_budgets", source_ref="grocery_budgets.json")


def _load():
    def legacy():
        return json.loads(_FILE.read_text(encoding="utf-8-sig")) if _FILE.exists() else {}

    if durable.durable_backend_mode() == "db_only":
        workspace, _, _ = durable.active_workspace_identity()
        if durable.database_document_state(workspace_id=workspace, **_DOCUMENT) == "absent":
            return {}
    return durable.load_json_document(legacy, **_DOCUMENT)


def _categories():
    return ["Uncategorized" if s == "MISC" else s.title() for s in pantry_service.pantry_store_sections_for_view()]


def recorded_plans():
    return list(_load().values())


def month_plans(month):
    return [plan for plan in _load().values() if plan["month"] == month]


def year_plans(year):
    prefix = f"{year}-"
    return [plan for plan in _load().values() if plan["month"].startswith(prefix)]


def snapshot(today, document=None):
    if document is None:
        document = _load()
    return dict(plans=list(document.values()), current=today.isoformat()[:7],
                categories=_categories(), currencies=pantry_receipts.CURRENCIES,
                default_alert=DEFAULT_ALERT, alert_levels=ALERT_LEVELS)


def save(body, today):
    month, currency = body.get("month"), body.get("currency")
    if not isinstance(month, str) or not re.fullmatch(r"[1-9][0-9]{3}-(?:0[1-9]|1[0-2])", month):
        raise ValueError("Choose a budget month.")
    # Receipts without a recorded currency have their own spending view.
    if currency not in (*pantry_receipts.CURRENCIES, ""):
        raise ValueError("Choose a supported budget currency.")
    overall, categories = body.get("overall"), body.get("categories")
    if not isinstance(categories, dict) or set(categories).difference(_categories()):
        raise ValueError("Choose a pantry category.")
    # Same integer hundredths as the spending overview. A zero limit is intentional.
    amounts = list(categories.values())
    if overall is not None:
        amounts.append(overall)
    if any(type(n) is not int or not 0 <= n <= 99_999_999_999 or (currency == "JPY" and n % 100)
           for n in amounts):
        raise ValueError("Enter a valid, nonnegative budget amount.")

    key = f"{month}:{currency}"
    with workspace_write_lock("grocery-budgets"):
        document = _load()
        previous = document.get(key, {})
        alert_at = body.get("alert_at", previous.get("alert_at", DEFAULT_ALERT))
        if type(alert_at) is not int or alert_at not in ALERT_LEVELS:
            raise ValueError("Choose a budget alert threshold.")
        if previous.get("version") != body.get("budget_version"):
            raise shopping_workspace.Changed("This budget changed elsewhere. Refresh the page before editing it again.")
        if amounts:
            document[key] = dict(month=month, currency=currency, overall=overall,
                                 categories=categories, version=uuid4().hex, alert_at=alert_at,
                                 updated_at=datetime.now(timezone.utc).isoformat())
        else:
            document.pop(key, None)
        durable.save_json_document(
            document, lambda value: durable.atomic_write_json(_FILE, value),
            db_preferred_create_if_legacy_missing=lambda: not _FILE.exists(), **_DOCUMENT)
    if month == today.isoformat()[:7]:
        from .budget_push import spending_changed
        spending_changed()
    return snapshot(today, document)
