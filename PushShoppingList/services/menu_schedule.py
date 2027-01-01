"""Restaurant-local service windows. All instants crossing the API are UTC."""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DAY = timedelta(days=1)
UTC = timezone.utc


def stamp(instant):
    return instant.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def instant(value):
    return datetime.fromisoformat(value).astimezone(UTC)


def zone(value):
    try:
        if isinstance(value, str) and value and len(value) <= 100:
            return ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        pass
    raise ValueError("Choose a valid restaurant time zone.")


def day(value):
    try:
        parsed = date.fromisoformat(value)
        if 1900 <= parsed.year <= 9998 and value == parsed.isoformat():
            return parsed
    except (TypeError, ValueError):
        pass
    raise ValueError("Choose a valid calendar date.")


def clock(value):
    try:
        parsed = time.fromisoformat(value)
        if value == parsed.strftime("%H:%M"):
            return parsed.hour * 60 + parsed.minute
    except (TypeError, ValueError):
        pass
    raise ValueError("Choose a start and end time in hours and minutes.")


def local_time(d, minutes, tz, *, strict=False):
    # Use the first occurrence of a repeated time. A skipped boundary fires as
    # soon as the clock resumes, so adjacent services always meet.
    wall = datetime.combine(d, time.min) + timedelta(minutes=minutes)
    while True:
        value = wall.replace(tzinfo=tz, fold=0).astimezone(UTC)
        if value.astimezone(tz).replace(tzinfo=None) == wall:
            return value
        if strict:
            raise ValueError("That local time is skipped by a clock change. Choose another time.")
        wall += timedelta(minutes=1)


def local_input(value, tz):
    if not isinstance(value, str) or len(value) != 16 or value[10] != "T":
        raise ValueError("Choose a date and time in the restaurant’s time zone.")
    return local_time(day(value[:10]), clock(value[11:]), tz, strict=True)


def _bounds(rule):
    if rule["date"]:
        d = day(rule["date"])
        return d, d, [d.weekday()]
    return (day(rule["from"]) if rule["from"] else date.min,
            day(rule["through"]) if rule["through"] else date.max - DAY, rule["days"])


def _first(start, end, days):
    offset = min((i - start.weekday()) % 7 for i in days)
    if (end - start).days >= offset:
        return start + DAY * offset


def _segments(rule):
    start, end = clock(rule["start"]), clock(rule["end"])
    first, last, days = _bounds(rule)
    yield start, end if end > start else 1440, first, last, set(days)
    if end and end <= start:
        yield 0, end, first + DAY, last + DAY, {(i + 1) % 7 for i in days}


def _conflicts(rules):
    seen = []
    for rule in rules:
        for begin, end, first, last, days in _segments(rule):
            for a, b, lo, hi, weekdays, other in seen:
                if bool(other["date"]) != bool(rule["date"]) or max(a, begin) >= min(b, end):
                    continue
                shared = weekdays & days
                if shared and _first(max(first, lo), min(last, hi), shared):
                    raise ValueError(f'{other["label"]} and {rule["label"]} overlap. Adjust their days or hours.')
            seen.append((begin, end, first, last, days, rule))


def validate(raw, resolve):
    if not isinstance(raw, dict):
        raise ValueError("Choose a schedule.")
    tz = zone(raw.get("zone"))
    rows = raw.get("rules")
    if not isinstance(rows, list) or len(rows) > 200:
        raise ValueError("Choose up to 200 service windows.")
    rules = []
    for raw_row in rows:
        if not isinstance(raw_row, dict):
            raise ValueError("Choose a service window.")
        row = {k: raw_row.get(k, "") for k in ("label", "start", "end", "date", "from", "through")}
        if not all(isinstance(x, str) for x in row.values()):
            raise ValueError("Enter a service name, dates and hours.")
        row["label"] = row["label"].strip()
        if not 1 <= len(row["label"]) <= 60:
            raise ValueError("Give each service a name of up to 60 characters.")
        if clock(row["start"]) == clock(row["end"]) != 0:
            raise ValueError("Choose different times or midnight to midnight for all day.")
        days = raw_row.get("days")
        if row["date"]:
            day(row["date"])
            row.update(days=[], through="")
            row["from"] = ""
        elif isinstance(days, list) and days and all(type(i) is int and 0 <= i <= 6 for i in days):
            row["days"] = sorted(set(days))
            if not _first(*_bounds(row)):
                raise ValueError("Check the date range and service days for " + row["label"] + ".")
        else:
            raise ValueError("Choose at least one day for " + row["label"] + ".")
        row["target"] = resolve(raw_row.get("target"))
        if raw_row.get("detected"):
            key = raw_row["detected"]
            if not isinstance(key, str) or len(key) != 32:
                raise ValueError("Review the suggested service again.")
            row["detected"] = key
        rules.append(row)
    _conflicts(rules)
    return dict(zone=tz.key, rules=rules, fallback=resolve(raw.get("fallback")))


def targets(plan):
    return [r for r in [plan.get("fallback"), (plan.get("override") or {}).get("target"),
                        *(row["target"] for row in plan.get("rules", []))] if r]


def _windows(plan, at):
    tz = zone(plan["zone"])
    today = at.astimezone(tz).date()
    for index, row in enumerate(plan["rules"]):
        first, last, days = _bounds(row)
        d = _first(max(first, today - DAY), last, days)
        begin, end = clock(row["start"]), clock(row["end"])
        # Only the current window and the next start can affect the next switch.
        while d:
            start = local_time(d, begin, tz)
            stop = local_time(d + DAY if end <= begin else d, end, tz)
            if stop > at and stop > start:
                yield start, stop, index, row
                if start > at:
                    break
            d = _first(d + DAY, last, days)


def service(plan, at):
    override = plan.get("override")
    if override and at < instant(override["until"]):
        return dict(label="Temporary override", target=override["target"], kind="override",
                    until=override["until"])
    current = dict(label="Fallback" if plan["fallback"] else "Closed",
                   target=plan["fallback"], kind="fallback")
    next_start = None
    for start, stop, index, row in _windows(plan, at):
        if start <= at:
            current = dict(label=row["label"], target=row["target"], index=index,
                           kind="exception" if row["date"] else "recurring", until=stamp(stop))
            if row["date"]:
                return current
        elif next_start is None or start < next_start:
            next_start = start
    if next_start and ("until" not in current or stamp(next_start) < current["until"]):
        current["until"] = stamp(next_start)
    return current


def outlook(plan, at):
    result = service(plan, at)
    if result.get("until"):
        after = service(plan, instant(result["until"]))
        result["next"] = dict(after, at=result["until"])
        # Keep the next opening visible during a closed interval between services.
        # Bound the search even when a cookbook explicitly closes every day.
        for _ in range(16):
            if after["target"] or not after.get("until"):
                break
            boundary = after["until"]
            after = service(plan, instant(boundary))
            if after["target"]:
                result["opening"] = dict(after, at=boundary)
    return result


def calendar(plan, selected):
    """Local wall-clock layout of the underlying week, including exception masks."""
    monday = selected - DAY * selected.weekday()
    result = []
    for i in range(7):
        d = monday + DAY * i
        windows = []
        edges = {0, 1440}
        for index, rule in enumerate(plan["rules"]):
            for start, end, first, last, days in _segments(rule):
                if first <= d <= last and i in days:
                    windows.append((bool(rule["date"]), start, end, index))
                    edges.update([start, end])
        blocks = []
        cuts = sorted(edges)
        for a, b in zip(cuts, cuts[1:]):
            found = max((w for w in windows if w[1] <= a < w[2]), default=None)
            index = found[3] if found else None
            if blocks and blocks[-1]["index"] == index:
                blocks[-1]["end"] = b
            else:
                blocks.append(dict(start=a, end=b, index=index))
        result.append(dict(date=d.isoformat(), blocks=blocks))
    return result
