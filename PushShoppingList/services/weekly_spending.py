"""Account-local weekly spending summaries for the phone notification channel."""
from datetime import timedelta


PREFERENCE = "weekly_spending"
TITLE = "AI Pantry | Weekly spending"
DEFAULT = {"weekday": 6, "hour": 18, "timezone": "UTC"}


def summary(data, plans, day):
    """Seven calendar dates and the current month may have different start dates."""
    from .budget_alerts import format_amount
    from .spending_periods import monthly_progress

    start = day - timedelta(days=6)
    month = day.replace(day=1).isoformat()
    first, last = min(start.isoformat(), month), day.isoformat()
    rows = [r for r in data["rows"] if first <= r["date"] <= last]
    missing = [r for r in data["missing"] if first <= r["date"] <= last]
    limits = {p["currency"]: p["overall"] for p in plans if p["month"] == month[:7]}
    currencies = set(limits) | {r["currency"] for r in rows}
    period = f"{start.strftime('%b')} {start.day} – {day.strftime('%b')} {day.day}"
    blocks = []
    for code in sorted(currencies, key=lambda k: (limits.get(k) is None, k)):
        group = [r for r in rows if r["currency"] == code]
        weekly = sum(r["amount"] for r in group if r["date"] >= start.isoformat())
        current = [r for r in group if r["date"] >= month]
        total = sum(r["amount"] for r in current)
        partial = any(r.get("partial") for r in current) or any(
            r["date"] >= month and r["currency"] in ("", code) for r in missing)
        label = (code or "Currency unknown") + " · " if len(currencies) > 1 or not code else ""
        blocks.append(f"{label}{period} · {format_amount(weekly, code)} spent\n"
                      + monthly_progress(total, limits.get(code), code, day, partial))
    if not blocks:
        blocks.append(f"{period} · No priced purchases recorded this month or in the last week.\n"
                      "No monthly grocery budget set.")
    if missing or any(r.get("partial") for r in rows):
        blocks.append("Some prices are missing. Totals include recorded amounts only.")
    return "\n\n".join(blocks)


def build(day):
    from . import grocery_budgets, purchase_history, purchase_spending
    data = purchase_spending.records(purchase_history.for_display(spending_only=True))
    return summary(data, grocery_budgets.month_plans(day.isoformat()[:7]), day)
