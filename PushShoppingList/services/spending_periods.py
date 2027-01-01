"""Shared comparisons, rankings and monthly budget calculations for spending recaps."""
from calendar import monthrange
from collections import Counter
from datetime import timedelta
from typing import NamedTuple

from . import purchase_spending
from .budget_alerts import format_amount


class Period(NamedTuple):
    year: int
    label: str
    months: frozenset


def periods(day, length):
    """Return the two most recently completed quarters, half-years or years."""
    # Use whole months so leap years and varying quarter lengths need no special cases.
    month = day.year * 12 + day.month - 1
    boundary = month - month % length

    def closed_period(start):
        year, first = divmod(start, 12)
        if length == 12:
            label = str(year)
        elif length == 6:
            label = f"Jan–Jun {year}" if first == 0 else f"Jul–Dec {year}"
        else:
            label = f"Q{first // 3 + 1} {year}"
        months = frozenset(f"{year}-{m:02d}" for m in range(first + 1, first + length + 1))
        return Period(year, label, months)

    return closed_period(boundary - length), closed_period(boundary - 2 * length)


def monthly_progress(total, limit, currency, day, incomplete):
    return "\n".join(monthly_details(total, limit, currency, day, incomplete))


def monthly_details(total, limit, currency, day, incomplete):
    def money(value):
        return format_amount(value, currency)

    name = day.strftime("%B")
    if limit is None:
        return f"{name} · {money(total)} spent", "No monthly grocery budget set."
    balance = limit - total
    status = f"{money(abs(balance))} {'over' if balance < 0 else 'left'}"
    line = f"{name} · {money(total)} of {money(limit)} spent · {status}"
    days = monthrange(day.year, day.month)[1]
    if balance < 0:
        return line, "Over budget"
    if incomplete:
        return line, "Pace unavailable until missing prices are filled in."
    if day.day == days:
        return line, "Within budget"
    if balance == 0:
        return line, "At the limit"
    # Project the elapsed daily average in integer minor units, including today.
    unit = 100 if currency == "JPY" else 1
    divisor = day.day * unit
    projected = ((total * days + divisor // 2) // divisor) * unit
    pace = "On track" if projected <= limit else "Off track"
    return line, f"{pace} · projected {money(projected)} by month end"


def budget_score(rows, limits, incomplete):
    if not limits:
        return "No overall monthly budgets set."
    totals = Counter()
    for row in rows:
        totals[row["month"]] += row["amount"]
    within = over = 0
    for month, limit in limits.items():
        # A known overage is conclusive even if some other prices are missing.
        # A month with no receipts is not evidence of a zero-spend month.
        if totals[month] > limit:
            over += 1
        elif month in totals and month not in incomplete:
            within += 1
    scored = within + over
    if scored:
        percent = (100 * within + scored // 2) // scored
        unit = "month" if scored == 1 else "months"
        line = f"Within budget {within} of {scored} {unit} ({percent}%)"
        if over:
            line += f" · {over} over"
    else:
        line = "No months with enough data to check the budget."
    skipped = len(limits) - scored
    if skipped:
        noun = "month" if skipped == 1 else "months"
        line += f"\n{skipped} budgeted {noun} excluded for missing spending data."
    return line


def rankings(rows, money, *, show_stores=True, show_categories=True):
    lines = _store_rankings(rows, money) if show_stores else []
    if show_categories:
        lines.extend(_category_rankings(rows, money))
    return lines


def _store_rankings(rows, money):
    stores, labels = Counter(), {}
    for row in rows:
        key = row["storeKey"]
        if key and key != "store not recorded" and row["amount"] > 0:
            labels.setdefault(key, " ".join(row["store"].split()))
            stores[key] += row["amount"]
    top = sorted(stores, key=lambda key: (-stores[key], key))[:3]
    lines = []
    if top:
        lines.append("Top stores")
        for index, key in enumerate(top, 1):
            name = labels[key]
            if len(name) > 42:
                name = name[:41] + "…"
            lines.append(f"{index}. {name} {money(stores[key])}")
    else:
        lines.append("No store breakdown available.")
    return lines


def _category_rankings(rows, money):
    lines = []
    totals, ranked = purchase_spending.category_totals(rows)
    if ranked:
        lines.append("Top categories")
        lines.extend(f"{index}. {name} {money(totals[name])}" for index, name in enumerate(ranked[:3], 1))
    else:
        lines.append("No category breakdown available.")
    return lines


def summary(data, plans, closed, prior):
    months = closed.months | prior.months
    plans = [p for p in plans if p["month"] in closed.months and p["overall"] is not None]
    rows = [r for r in data["rows"] if r["month"] in months]
    missing = [r for r in data["missing"] if r["month"] in months]
    planned = {p["currency"] for p in plans}
    currencies = planned | {r["currency"] for r in rows}
    blocks = []
    for code in sorted(currencies, key=lambda key: (key not in planned, key)):
        def money(value):
            return format_amount(value, code)

        purchases = [r for r in rows if r["currency"] == code]
        current = [r for r in purchases if r["month"] in closed.months]
        previous = [r for r in purchases if r["month"] in prior.months]
        incomplete = {r["month"] for r in purchases if r.get("partial")}
        incomplete.update(r["month"] for r in missing if r["currency"] in ("", code))
        total = sum(r["amount"] for r in current)
        label = (code or "Currency unknown") + " · " if len(currencies) > 1 or not code else ""
        if current:
            qualifier = "recorded" if incomplete & closed.months else "spent"
            lines = [f"{label}{closed.label} · {money(total)} {qualifier}"]
        else:
            lines = [f"{label}{closed.label} · No priced purchases recorded."]
        if previous:
            before = sum(r["amount"] for r in previous)
            lines.append(purchase_spending.spending_change(
                total, before, prior.label, money, bool(incomplete) or not current))
        else:
            lines.append(f"No priced purchases recorded in {prior.label}.")
        limits = {p["month"]: p["overall"] for p in plans if p["currency"] == code}
        lines.append(budget_score(current, limits, incomplete))
        if total:
            lines.extend(rankings(current, money))
        blocks.append("\n".join(lines))
    if not blocks:
        blocks.append(f"{closed.label} · No priced purchases recorded.\nNo overall monthly budgets set.")
    if missing or any(r.get("partial") for r in rows):
        blocks.append("Some prices are missing. Totals include recorded amounts only.")
    return "\n\n".join(blocks)


def build(day, length):
    from . import grocery_budgets, purchase_history
    data = purchase_spending.records(purchase_history.for_display(spending_only=True))
    closed, prior = periods(day, length)
    return summary(data, grocery_budgets.year_plans(closed.year), closed, prior)


def _range(start, end):
    if start.month == end.month:
        return f"{start:%b} {start.day}–{end.day}"
    return f"{start:%b} {start.day} – {end:%b} {end.day}"


def recent_summary(data, plans, day, *, days):
    """Compare today or the last N complete days, and budget through today in either case."""
    daily = days == 1
    end = day if daily else day - timedelta(days=1)
    start = end - timedelta(days=days - 1)
    previous = start - timedelta(days=days)
    period = f"Today, {day:%b} {day.day}" if daily else _range(start, end)
    prior = "yesterday" if daily else _range(previous, start - timedelta(days=1))
    today, boundary, before = day.isoformat(), start.isoformat(), previous.isoformat()
    through = end.isoformat()
    month = day.replace(day=1).isoformat()
    first = min(before, month)
    rows = [r for r in data["rows"] if first <= r["date"] <= today]
    missing = [r for r in data["missing"] if first <= r["date"] <= today]
    limits = {p["currency"]: p["overall"] for p in plans if p["month"] == month[:7]}
    currencies = set(limits) | {r["currency"] for r in rows}
    blocks = []
    for code in sorted(currencies, key=lambda key: (limits.get(key) is None, key)):
        def money(amount):
            return format_amount(amount, code)

        purchases = [r for r in rows if r["currency"] == code]
        incomplete = {r["date"] for r in purchases if r.get("partial")}
        incomplete.update(r["date"] for r in missing if r["currency"] in ("", code))
        recent = [r for r in purchases if boundary <= r["date"] <= through]
        earlier = [r for r in purchases if before <= r["date"] < boundary]
        current = [r for r in purchases if r["date"] >= month]
        total = sum(r["amount"] for r in recent)
        label = (code or "Currency unknown") + " · " if len(currencies) > 1 or not code else ""
        if recent:
            qualifier = "recorded" if any(boundary <= d <= through for d in incomplete) else "spent"
            if daily:
                qualifier += " so far"
            lines = [f"{label}{period} · {money(total)} {qualifier}"]
        else:
            lines = [f"{label}{period} · No priced purchases recorded."]
        if daily and earlier and not recent:
            lines.append(f"Yesterday · {money(sum(r['amount'] for r in earlier))} recorded")
        elif earlier:
            partial = not recent or any(before <= d <= through for d in incomplete)
            lines.append(purchase_spending.spending_change(
                total, sum(r["amount"] for r in earlier), prior, money, partial))
        elif daily:
            lines.append("No priced purchases recorded yesterday.")
        else:
            lines.append(f"No priced purchases recorded in {prior}.")
        limit = limits.get(code)
        if not current and limit is not None:
            lines.append(f"{day:%B} · {money(limit)} budget\nPace unavailable until spending is recorded.")
        else:
            lines.append(monthly_progress(
                sum(r["amount"] for r in current), limit, code, day, any(d >= month for d in incomplete)))
        if total:
            lines.extend(rankings(recent, money))
        blocks.append("\n".join(lines))
    if not blocks:
        blocks.append(f"{period} · No priced purchases recorded.\nNo monthly grocery budget set.")
    if missing or any(r.get("partial") for r in rows):
        blocks.append("Some prices are missing. Totals include recorded amounts only.")
    return "\n\n".join(blocks)


def build_recent(day, *, days):
    from . import grocery_budgets, purchase_history

    data = purchase_spending.records(purchase_history.for_display(spending_only=True))
    return recent_summary(data, grocery_budgets.month_plans(day.isoformat()[:7]), day, days=days)
