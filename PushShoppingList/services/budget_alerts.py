"""Active budget notices, projected from the same receipt totals as Purchase History."""
from collections import defaultdict
from datetime import date

from . import durable_document_runtime_service as durable
from . import grocery_budgets, pantry_service, purchase_history, purchase_spending
from . import shopping_trip_service, shopping_workspace, storage_service
from .feedback_service import parse_iso_datetime
from .shopping_projection_cache import ProjectionCache


_cache = ProjectionCache(4 * 1024 * 1024)


def _month_rows(month):
    def build():
        data = purchase_spending.records(purchase_history.for_display(spending_only=True))
        return [row for row in data["rows"] if row["month"] == month]

    # The bell polls on every page. Only reuse a file-backed projection if all
    # account-specific source revisions are unchanged. Read preferences live.
    if durable.durable_backend_mode() != "json":
        return build()
    revisions = []
    for path in (pantry_service.PANTRY_INVENTORY_FILE, pantry_service.PANTRY_RECEIPT_HISTORY_FILE,
                 shopping_trip_service.SHOPPING_TRIPS_FILE):
        try:
            stat = path.stat()
            revisions.append((str(path), stat.st_mtime_ns, stat.st_size, stat.st_ino))
        except FileNotFoundError:
            revisions.append(None)
    return _cache.compute(_cache.scope(month), revisions, build)


def _level(amount, limit, threshold):
    if not amount or limit is None or not threshold:
        return None
    if amount > limit:
        return "over"
    if amount == limit:
        return "reached"
    if 100 * amount >= threshold * limit:
        return "near"
    return None


def format_amount(n, currency):
    value = f"{n // 100:,}" if currency == "JPY" else f"{n // 100:,}.{n % 100:02d}"
    symbol = {"USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥", "CAD": "CA$", "AUD": "A$"}.get(currency)
    return symbol + value if symbol else f"{value} {currency}".rstrip()


def _notices(uid, plan, rows):
    currency, month = plan["currency"], plan["month"]
    threshold = plan.get("alert_at", grocery_budgets.DEFAULT_ALERT)
    limits = {"": plan["overall"], **plan["categories"]}
    totals, stages = defaultdict(int), {}
    # Preserve the first crossing time for each stage even as more receipts arrive.
    for row in rows:
        if row["currency"] != currency:
            continue
        changes = defaultdict(int, {"": row["amount"]})
        for item in row["items"]:
            if item["category"] in limits:
                changes[item["category"]] += item["amount"]
        for name, amount in changes.items():
            totals[name] += amount
            level = _level(totals[name], limits[name], threshold)
            if level and stages.get(name, (None,))[0] != level:
                stages[name] = level, row["recorded_at"]

    for name, (level, stamp) in stages.items():
        amount, limit = totals[name], limits[name]
        title = f"{name or 'Grocery'} budget"
        if level == "near":
            title += f" at {100 * amount // limit}%"
            balance = f"{format_amount(limit - amount, currency)} left"
        elif level == "reached":
            title += " reached"
            balance = "Limit reached"
        else:
            title += " exceeded"
            balance = f"{format_amount(amount - limit, currency)} over"
        subject = f"{balance} · {format_amount(amount, currency)} of {format_amount(limit, currency)} spent"
        if not currency:
            subject += " · Currency not recorded"
        reference = date.fromisoformat(month + "-01").strftime("%B %Y") + " · All stores"
        updated = plan.get("updated_at")
        if updated and parse_iso_datetime(updated) > parse_iso_datetime(stamp):
            stamp = updated
        # Acknowledgement belongs to a stage, not the changing balance or the edit revision.
        identity = shopping_workspace.key(uid, "budget", month, currency, name, level)
        yield dict(id=identity, category="budget", topic="budget_alerts", view="mine", level=level,
                   month=month, currency=currency, budget=name or "All groceries", title=title,
                   reference=reference, subject=subject, created_at=stamp)


def active(uid, today):
    if storage_service.active_user_id() != uid:
        return
    month = today.isoformat()[:7]
    plans = [p for p in grocery_budgets.month_plans(month)
             if p.get("alert_at", grocery_budgets.DEFAULT_ALERT)]
    if not plans:
        return
    rows = _month_rows(month)
    for row in rows:
        if not parse_iso_datetime(row["recorded_at"]):
            row["recorded_at"] = row["date"] + "T00:00:00Z"
    rows.sort(key=lambda r: parse_iso_datetime(r["recorded_at"]))
    for plan in plans:
        yield from _notices(uid, plan, rows)
