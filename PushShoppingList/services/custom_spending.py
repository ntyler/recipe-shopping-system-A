"""User-selected delivery intervals, comparison dates and spending details."""
from calendar import monthrange
from datetime import date, timedelta

from . import purchase_spending, spending_periods
from .budget_alerts import format_amount

PREFERENCE = "custom_spending"
TITLE = "AI Pantry | Custom spending"
DEFAULT = {
    "hour": 9, "timezone": "UTC", "interval": 1, "unit": "weeks", "weekday": 0, "monthday": 1,
    "period": {"kind": "rolling", "days": 7}, "compare": {"kind": "previous"},
    "include": ["total", "change", "stores", "categories", "budget", "pace"],
}
MAX_INTERVAL = {"days": 365, "weeks": 52, "months": 12}
PERIODS = {"today", "yesterday", "rolling", "week_to_date", "month_to_date", "year_to_date",
           "last_week", "last_month", "last_quarter", "last_half", "last_year", "dates"}
SECTIONS = {"total", "change", "stores", "categories", "budget", "pace", "history"}
ONE_DAY = timedelta(days=1)


def _validate_range(spec, *, comparison=False):
    if not isinstance(spec, dict) or not isinstance(spec.get("kind"), str):
        raise ValueError("Choose a spending period.")
    kind = spec["kind"]
    if kind == "rolling":
        if set(spec) != {"kind", "days"} or type(spec["days"]) is not int or not 1 <= spec["days"] <= 365:
            raise ValueError("Choose between 1 and 365 full days.")
    elif kind == "dates":
        if set(spec) != {"kind", "start", "end"}:
            raise ValueError("Choose a start and end date.")
        try:
            start, end = date.fromisoformat(spec["start"]), date.fromisoformat(spec["end"])
        except (TypeError, ValueError) as exc:
            raise ValueError("Choose valid start and end dates.") from exc
        if start > end or start.year < 1000 or start.isoformat() != spec["start"] or end.isoformat() != spec["end"]:
            raise ValueError("Choose a valid date range with the start on or before the end.")
    elif set(spec) != {"kind"} or not (kind in PERIODS or comparison and kind in {"previous", "year_ago"}):
        raise ValueError("Choose a supported spending period.")


def validate(config):
    unit, count = config["unit"], config["interval"]
    if (not isinstance(unit, str) or unit not in MAX_INTERVAL or type(count) is not int
            or not 1 <= count <= MAX_INTERVAL[unit]):
        raise ValueError("Choose a delivery interval of up to 365 days, 52 weeks or 12 months.")
    if type(config["monthday"]) is not int or not 1 <= config["monthday"] <= 31:
        raise ValueError("Choose a day of the month from 1 to 31.")
    fields = config["include"]
    if (not isinstance(fields, list) or not fields or not all(isinstance(f, str) and f in SECTIONS for f in fields)
            or len(set(fields)) != len(fields)):
        raise ValueError("Choose at least one summary detail, with no duplicates.")
    _validate_range(config["period"])
    _validate_range(config["compare"], comparison=True)


def _shift_month(day, count, preferred=1):
    year, month = divmod(day.year * 12 + day.month - 1 + count, 12)
    return date(year, month + 1, min(preferred, monthrange(year, month + 1)[1]))


def _months_between(start, end):
    return 12 * (end.year - start.year) + end.month - start.month


def next_date(config, earliest, previous):
    """Keep the original cycle when only the hour, time zone or report changes."""
    unit, count = config["unit"], config["interval"]
    same = (previous.get("unit") == unit and previous.get("interval") == count
            and (unit != "weeks" or previous.get("weekday") == config["weekday"])
            and (unit != "months" or previous.get("monthday") == config["monthday"]))
    anchor = date.fromisoformat(previous["starts_on"]) if same else earliest
    if unit == "months":
        offset = max(0, _months_between(anchor, earliest))
        offset += -offset % count
        candidate = _shift_month(anchor, offset, config["monthday"])
        if candidate < earliest:
            candidate = _shift_month(anchor, offset + (count if same else 1), config["monthday"])
        return candidate
    if unit == "weeks":
        anchor += timedelta(days=(config["weekday"] - anchor.weekday()) % 7)
        count *= 7
    if earliest <= anchor:
        return anchor
    return earliest + timedelta(days=(anchor - earliest).days % count)


def scheduled_on(config, day):
    if config["unit"] == "weeks":
        return day.weekday() == config["weekday"]
    if config["unit"] == "months":
        return day.day == min(config["monthday"], monthrange(day.year, day.month)[1])
    return True


def _period(spec, day):
    kind = spec["kind"]
    if kind == "dates":
        return date.fromisoformat(spec["start"]), date.fromisoformat(spec["end"])
    if kind == "today":
        return day, day
    if kind == "yesterday":
        return day - ONE_DAY, day - ONE_DAY
    if kind == "rolling":
        return day - timedelta(days=spec["days"]), day - ONE_DAY
    monday = day - timedelta(days=day.weekday())
    if kind == "week_to_date":
        return monday, day
    if kind == "last_week":
        return monday - timedelta(days=7), monday - ONE_DAY
    if kind == "month_to_date":
        return day.replace(day=1), day
    if kind == "year_to_date":
        return day.replace(month=1, day=1), day
    length = {"last_month": 1, "last_quarter": 3, "last_half": 6, "last_year": 12}[kind]
    boundary = _shift_month(day, -((day.month - 1) % length))
    return _shift_month(boundary, -length), boundary - ONE_DAY


def ranges(config, day):
    start, end = _period(config["period"], day)
    if end > day:
        raise ValueError("Choose a report end date no later than today.")
    if "change" not in config["include"]:
        return (start, end), None
    against = config["compare"]["kind"]
    if against == "year_ago":
        prior = _shift_month(start, -12, start.day), _shift_month(end, -12, end.day)
    elif against == "previous":
        kind = config["period"]["kind"]
        if kind in {"last_month", "last_quarter", "last_half", "last_year"}:
            prior = _shift_month(start, -(_months_between(start, end) + 1)), start - ONE_DAY
        elif kind in {"month_to_date", "year_to_date"}:
            offset = -1 if kind == "month_to_date" else -12
            prior = _shift_month(start, offset), _shift_month(end, offset, end.day)
        elif kind == "week_to_date":
            prior = start - timedelta(days=7), end - timedelta(days=7)
        else:
            prior = start - (end - start) - ONE_DAY, start - ONE_DAY
    else:
        prior = _period(config["compare"], day)
    if prior[1] > day:
        raise ValueError("Choose a comparison end date no later than today.")
    return (start, end), prior


def _label(bounds):
    start, end = bounds
    if start == end:
        return f"{start:%b} {start.day}, {start.year}"
    if start.year != end.year:
        return f"{start:%b} {start.day}, {start.year} – {end:%b} {end.day}, {end.year}"
    if start.month == end.month:
        return f"{start:%b} {start.day}–{end.day}, {end.year}"
    return f"{start:%b} {start.day} – {end:%b} {end.day}, {end.year}"


def _full_months(bounds):
    start, end = bounds
    first = _shift_month(start, int(start.day != 1))
    last = end if end.day == monthrange(end.year, end.month)[1] else end.replace(day=1) - ONE_DAY
    return first.isoformat()[:7], last.isoformat()[:7]


def summary(data, plans, day, config):
    fields = set(config["include"])
    bounds, against = ranges(config, day)
    period = _label(bounds)
    month = day.isoformat()[:7]
    start, end = (d.isoformat() for d in bounds)
    first_month, last_month = _full_months(bounds)
    earlier = tuple(d.isoformat() for d in against) if against else None
    track_month = bool(fields & {"budget", "pace"})
    track_range = bool(fields & {"total", "change", "stores", "categories", "history"})
    today = day.isoformat()

    def relevant(row):
        when = row["date"]
        return ((track_range and start <= when <= end)
                or (earlier and earlier[0] <= when <= earlier[1])
                or (track_month and month + "-01" <= when <= today))

    rows = [r for r in data["rows"] if relevant(r)]
    missing = [r for r in data["missing"] if relevant(r)]
    budgets = [p for p in plans if p["overall"] is not None and (
        (track_month and p["month"] == month) or
        ("history" in fields and first_month <= p["month"] <= last_month))]
    planned = {p["currency"] for p in budgets}
    currencies = planned | {r["currency"] for r in rows}
    blocks = []
    for code in sorted(currencies or {""}, key=lambda key: (key not in planned, key)):
        def money(value):
            return format_amount(value, code)

        purchases = [r for r in rows if r["currency"] == code]
        gaps = {r["date"] for r in purchases if r.get("partial")}
        gaps.update(r["date"] for r in missing if r["currency"] in ("", code))
        selected = [r for r in purchases if start <= r["date"] <= end]
        total = sum(r["amount"] for r in selected)
        partial = any(start <= d <= end for d in gaps)
        limits = {p["month"]: p["overall"] for p in budgets if p["currency"] == code}
        lines = []
        if track_range:
            lines.append(period)
        if "total" in fields:
            amount = f"{money(total)} {'recorded' if partial else 'spent'}" if selected else "No priced purchases recorded."
            lines[0] += " · " + amount
        if earlier:
            previous = [r for r in purchases if earlier[0] <= r["date"] <= earlier[1]]
            incomplete = not selected or partial or any(earlier[0] <= d <= earlier[1] for d in gaps)
            if not previous:
                lines.append(f"{_label(against)} · No priced purchases recorded.")
            else:
                lines.append(purchase_spending.spending_change(
                    total, sum(r["amount"] for r in previous), _label(against), money, incomplete,
                    show_previous="total" in fields))
        if fields & {"stores", "categories"}:
            lines.extend(spending_periods.rankings(
                selected, money, show_stores="stores" in fields, show_categories="categories" in fields))
        if "history" in fields:
            scored = {m: v for m, v in limits.items() if first_month <= m <= last_month}
            if first_month > last_month:
                lines.append("No full months in this period.")
            else:
                lines.append(spending_periods.budget_score(selected, scored, {d[:7] for d in gaps}))
        if track_month:
            current = [r for r in purchases if r["date"][:7] == month]
            if month not in limits:
                lines.append(f"{day:%B} · No monthly grocery budget set.")
            elif not current:
                limit = f"{money(limits[month])} budget · " if "budget" in fields else ""
                lines.append(f"{day:%B} · {limit}No spending recorded yet.")
            else:
                balance, pace = spending_periods.monthly_details(
                    sum(r["amount"] for r in current), limits[month], code, day, any(d[:7] == month for d in gaps))
                if "budget" in fields:
                    lines.append(balance)
                if "pace" in fields:
                    lines.append(pace if "budget" in fields else f"{day:%B} · {pace}")
        if gaps:
            lines.append("Some prices are missing. Only recorded amounts are included.")
        prefix = (code or "Currency unknown") + " · " if len(currencies) > 1 or (currencies and not code) else ""
        blocks.append(prefix + "\n".join(lines))
    return "\n\n".join(blocks)


def build(day, config=DEFAULT):
    from . import grocery_budgets, purchase_history

    data = purchase_spending.records(purchase_history.for_display(spending_only=True))
    return summary(data, grocery_budgets.recorded_plans(), day, config)


def notification(day, item):
    """Produce the same named message for a saved preview and its scheduled push."""
    message = build(day, item["schedule"])
    # The title travels in an HTTP header. Send non-ASCII names in the UTF-8 body.
    if item["name"].isascii():
        return "AI Pantry | " + item["name"], message
    return TITLE, item["name"] + "\n" + message
