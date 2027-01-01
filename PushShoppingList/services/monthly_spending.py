"""Recap the last two completed calendar months in each recorded currency."""
from collections import Counter
from datetime import timedelta

from .budget_alerts import format_amount


PREFERENCE = "monthly_spending"
TITLE = "AI Pantry | Monthly spending"
DEFAULT = {"hour": 9, "timezone": "UTC"}


def periods(day):
    closed = day.replace(day=1) - timedelta(days=1)
    previous = closed.replace(day=1) - timedelta(days=1)
    return closed, previous


def _comparison(total, previous, name, money, incomplete):
    if incomplete:
        return f"{name} · {money(previous)} recorded. Comparison unavailable."
    change = total - previous
    if not change:
        return f"Same as {name}"
    # Round half up to tenths of one percent, without floating point currency.
    percent = ""
    if previous:
        tenths = (abs(change) * 1000 + previous // 2) // previous
        percent = f" ({tenths / 10:g}%)" if tenths else " (<0.1%)"
    return f"{money(abs(change))}{percent} {'more' if change > 0 else 'less'} than {name} ({money(previous)})"


def _budget(total, plan, money, incomplete):
    limit = plan.get("overall")
    if limit is None:
        return "No overall grocery budget set."
    if total > limit:
        qualifier = "At least " if incomplete else ""
        return f"{qualifier}{money(total - limit)} over your {money(limit)} budget"
    if incomplete:
        return f"Budget status uncertain · {money(limit)} limit"
    if total == limit:
        return f"Exactly on budget · {money(limit)}"
    return f"{money(limit - total)} under your {money(limit)} budget"


def _categories(rows, plan, money, incomplete):
    totals = Counter()
    for row in rows:
        for item in row["items"]:
            totals[item["category"]] += item["amount"]
    # Receipt-level differences and unknowns contribute to the overall total,
    # but cannot be attributed to any named grocery category.
    ranked = sorted((name for name, amount in totals.items()
                     if amount > 0 and name not in {"Adjustments", "Unallocated", "Uncategorized"}),
                    key=lambda name: (-totals[name], name))
    lines = []
    limits = plan.get("categories", {})
    over = sorted(((totals[name] - limit, name) for name, limit in limits.items() if totals[name] > limit),
                  key=lambda item: (-item[0], item[1]))
    if over:
        labels = [f"{name} {money(amount)} over" for amount, name in over[:3]]
        if len(over) > 3:
            labels.append(f"{len(over) - 3} more")
        lines.append("Category limits · " + " · ".join(labels))
    elif limits and plan.get("overall") is None:
        if incomplete or totals["Unallocated"] or totals["Uncategorized"]:
            lines.append("Category limits cannot be fully checked.")
        else:
            lines.append("Within all category limits")
    if ranked:
        lines.append("Top categories")
        lines.extend(f"{index}. {name} {money(totals[name])}" for index, name in enumerate(ranked[:3], 1))
    elif any(row["amount"] for row in rows):
        lines.append("No category breakdown available.")
    return lines


def summary(data, plans, day):
    closed, prior = periods(day)
    month, before = closed.isoformat()[:7], prior.isoformat()[:7]
    title, compare = closed.strftime("%B %Y"), prior.strftime("%B")
    budgets = {p["currency"]: p for p in plans if p["month"] == month}
    rows = [r for r in data["rows"] if r["month"] in (month, before)]
    missing = [r for r in data["missing"] if r["month"] in (month, before)]
    currencies = set(budgets) | {r["currency"] for r in rows}
    blocks = []
    for code in sorted(currencies, key=lambda k: (budgets.get(k, {}).get("overall") is None, k)):
        def money(n):
            return format_amount(n, code)

        def incomplete(key, purchases):
            return any(r.get("partial") for r in purchases) or any(
                r["month"] == key and r["currency"] in ("", code) for r in missing)

        plan = budgets.get(code, {})
        current = [r for r in rows if r["month"] == month and r["currency"] == code]
        previous = [r for r in rows if r["month"] == before and r["currency"] == code]
        total = sum(r["amount"] for r in current)
        partial, prior_partial = incomplete(month, current), incomplete(before, previous)
        prefix = (code or "Currency unknown") + " · " if len(currencies) > 1 or not code else ""
        lines = [f"{prefix}{title} · {money(total)} {'recorded' if partial or not current else 'spent'}"]
        if not previous:
            lines.append(f"No priced purchases recorded in {compare}.")
        else:
            lines.append(_comparison(total, sum(r["amount"] for r in previous), compare, money,
                                     partial or prior_partial))
        lines.append(_budget(total, plan, money, partial))
        lines.extend(_categories(current, plan, money, partial))
        blocks.append("\n".join(lines))
    if not blocks:
        blocks.append(f"{title} · No priced purchases recorded.\nNo overall grocery budget set.")
    if missing or any(r.get("partial") for r in rows):
        blocks.append("Some prices are missing. Totals include recorded amounts only.")
    return "\n\n".join(blocks)


def build(day):
    from . import grocery_budgets, purchase_history, purchase_spending
    data = purchase_spending.records(purchase_history.for_display(spending_only=True))
    closed, _ = periods(day)
    return summary(data, grocery_budgets.month_plans(closed.isoformat()[:7]), day)
