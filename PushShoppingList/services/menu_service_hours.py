"""Extract and explain local meal service hours without changing a publication."""
from collections import defaultdict
from itertools import chain
import re

from . import menu_version_service as history
from .restaurant_hours_service import WEEKDAYS, normalize_weekly_hours

MEAL = re.compile(r"\b(breakfast|brunch|lunch(?:eon)?|dinner|supper|happy[\s-]*hour|late[\s-]*night)\b", re.I)
ALL_DAY = re.compile(r"\ball[\s-]*day\b|\b(?:served|available) (?:at )?all times\b", re.I)
DAY = re.compile(r"\b(mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|thu(?:rs?(?:day)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)s?\b", re.I)
DAYS = re.compile(r"\b(?:daily|every day|weekdays?|weekends?|seven days)\b", re.I)
TIME = r"(?:noon|midnight|(?:[01]?\d|2[0-3])(?::[0-5]\d)?\s*(?:[ap]\.?\s?m\.?)?|24:00)"
SPAN = re.compile(rf"(?<![\d.$:])({TIME})\s*(?:[-–—−]|to|through|until)\s*({TIME})(?![\d.:]?\d|\w)", re.I)
SINGLE = re.compile(rf"\b(until|till?|ends?(?: at)?|before|from|after|starts?(?: at)?|beginning(?: at)?)\s+({TIME})(?!\w)", re.I)
SERVICE = re.compile(r"\b(served|available|service|hours|only|specials?|menu|buffet)\b", re.I)
MARKED = re.compile(r"[:ap]|noon|midnight", re.I)
ALL = list(range(7))


def _clean(value):
    return " ".join(str(value or "").split())[:320]


def _meal(text):
    match = MEAL.search(text)
    if not match:
        return ""
    key = match[0].lower()
    if key.startswith("happy"):
        return "Happy hour"
    if key.startswith("late"):
        return "Late night"
    return {"supper": "Dinner", "luncheon": "Lunch"}.get(key, key.title())


def _days(text):
    if re.search(r"\bweekends?\b", text, re.I):
        return [5, 6]
    if re.search(r"\bweekdays?\b", text, re.I):
        return ALL[:5]
    found = list(DAY.finditer(text))
    days = set()
    previous = None
    for match in found:
        value = next(i for i, name in enumerate(WEEKDAYS) if name.startswith(match[0][:3].lower()))
        days.add(value)
        if previous and re.fullmatch(r"\s*\.?\s*(?:[-–—−]|to|through|thru)\s*", text[previous.end():match.start()], re.I):
            days.update((last + i) % 7 for i in range((value - last) % 7))
        last, previous = value, match
    return sorted(days) or (ALL if DAYS.search(text) else [])


def _minutes(value):
    value = re.sub(r"[\s.]", "", value.lower())
    if value in ("noon", "midnight", "24:00"):
        return [720 if value == "noon" else 0]
    h, _, m = value.rstrip("apm").partition(":")
    hour = int(h)
    minute = int(m or "0")
    if value.endswith("m"):
        if not 1 <= hour <= 12:
            return []
        return [(hour % 12 + (12 if "p" in value else 0)) * 60 + minute]
    if hour == 0 or hour > 12 or len(h) == 2 and h.startswith("0"):
        return [hour * 60 + minute]
    return [hour % 12 * 60 + offset for offset in (0, 720)]


def _clock(n):
    return f"{n // 60:02d}:{n % 60:02d}"


def _times(text, label):
    span = SPAN.search(text)
    if span and (MARKED.search(span[0]) or len(_minutes(span[1])) == len(_minutes(span[2])) == 1):
        left, right = _minutes(span[1]), _minutes(span[2])
        if all(re.fullmatch(r"\d\d:\d\d", t.strip()) for t in span.groups()) and (len(left) == 1 or len(right) == 1):
            # A 24-hour end such as 15:00 also disambiguates 11:00 or 12:00.
            left, right = [[int(t[:2])*60 % 1440 + int(t[3:5])] for t in span.groups()]
        pairs = [(a, b) for a in left for b in right if a != b]
        if pairs:
            if len(pairs) == 1:
                return _clock(pairs[0][0]), _clock(pairs[0][1]), False
            # A single meridiem in "11–3 pm" anchors the shorter interval.
            if len(left) == 1 or len(right) == 1:
                a, b = min(pairs, key=lambda p: (p[1] - p[0]) % 1440)
                if (b - a) % 1440 <= 720:
                    return _clock(a), _clock(b), True
            if ":" in span[1] and ":" in span[2]:
                plausible = [(a, b) for a, b in pairs if (b-a) % 1440 <= 720 and
                             (a >= 720) == (label in ("Dinner", "Late night", "Happy hour"))]
                if len(plausible) == 1:
                    return _clock(plausible[0][0]), _clock(plausible[0][1]), True
    match = SINGLE.search(text)
    if match and len(_minutes(match[2])) == 1:
        value = _clock(_minutes(match[2])[0])
        if match[1].lower().startswith(("until", "til", "end", "before")):
            return "", value, False
        return value, "", False
    return "", "", False


def _lines(text):
    """Join adjacent headings and hours, never carrying context across pages."""
    lines = [" ".join(v.split()) for v in re.split(r"[\r\n|;]+", text) if v.strip()]
    for i, line in enumerate(lines):
        if not MEAL.search(line):
            continue
        if (i and len(lines[i-1]) < 38 and not MEAL.search(lines[i-1]) and not SPAN.search(lines[i-1])
                and _days(lines[i-1]) and not _days(line)):
            line = lines[i-1] + " " + line
        for more in lines[i+1:i+3]:
            if len(more) > 95 or MEAL.search(more) or SPAN.search(line) or SINGLE.search(line):
                break
            if not (_days(more) or SPAN.search(more) or SINGLE.search(more) or SERVICE.search(more)):
                break
            line += " " + more
        # Some web pages flatten all headings into one line.
        matches = list(MEAL.finditer(line))
        for j, match in enumerate(matches):
            start = match.start() if j else max(0, match.start()-45)
            end = matches[j+1].start() if j+1 < len(matches) else len(line)
            yield line[start:min(end, start+260)].strip()


def import_evidence(facts):
    """Keep short attributable fragments only, never whole uploads or file paths."""
    saved = []
    kind = str(facts.get("source_input_type") or "").lower()
    text = str(facts.get("extracted_text") or "")[:500000]
    pages = text.split("\f")

    def add(quote, page, source):
        if not isinstance(quote, str) or not MEAL.search(quote):
            return
        row = dict(text=_clean(quote), source=source)
        if type(page) is int and 0 < page <= 9999:
            row["page"] = page
        if row not in saved and len(saved) < 80:
            saved.append(row)

    for i, page in enumerate(pages, 1):
        for line in _lines(page):
            if SPAN.search(line) or SINGLE.search(line) or _days(line) or SERVICE.search(line):
                add(line, i if "pdf" in kind or len(pages) > 1 else None, "Imported text")
    for section in facts.get("sections") or []:
        if isinstance(section, dict) and section.get("source_page"):
            add(" ".join(filter(None, [_clean(section.get("section_name")), _clean(section.get("section_description"))])),
                section["source_page"], "Category")
    raw = facts["menu"].get("service_hours") if isinstance(facts.get("menu"), dict) else None
    if isinstance(raw, list):
        for item in raw[:80]:
            if isinstance(item, dict):
                quote = item.get("text")
                if not isinstance(quote, str):
                    continue
                if text:
                    # For readable documents use only verifiable source excerpts.
                    page = next((n for n,p in enumerate(pages, 1) if _clean(quote) in " ".join(p.split())), None)
                    if page:
                        add(quote, page if "pdf" in kind else None, "Imported text")
                else:
                    add(quote, 1 if "image" in kind else item.get("page"), "Image transcription")
    return saved


def _candidates(menu, sections):
    for value in menu.get("service_evidence") or []:
        yield value["text"], value["source"], value.get("page")
    for field in ("menu_title", "menu_subtitle", "menu_description", "version_name"):
        text = menu.get(field)
        if text:
            title = _clean(menu.get("menu_title"))
            if (field == "menu_subtitle" and len(MEAL.findall(title)) == 1 and not MEAL.search(str(text))
                    and not SPAN.search(title) and (SPAN.search(str(text)) or SINGLE.search(str(text)))):
                yield _clean(title + " · " + str(text)), "Menu subtitle", None
            for line in _lines(str(text)):
                yield line, "Menu " + field.split("_")[-1], None
    for section in sections:
        name = _clean(section.get("section_name"))
        description = _clean(section.get("section_description"))
        page = section.get("source_page")
        yield _clean(name+" "+description), "Category", page
        for item in section.get("items") or []:
            desc = _clean(item.get("menu_description") or item.get("description"))
            if not desc or not (SINGLE.search(desc) or SPAN.search(desc)):
                continue
            if not MEAL.search(desc) and MEAL.search(name):
                desc = name+" · "+desc
            yield desc, "Dish description", item.get("source_page") or page


def operating_hours(restaurant):
    weekly = normalize_weekly_hours(restaurant.get("weekly_hours"))
    if weekly:
        return weekly
    text = str(restaurant.get("hours_text") or "")
    weekly = normalize_weekly_hours(text)
    for line in re.split(r"[\n;|]", text[:4000]):
        if MEAL.search(line) or len(list(SPAN.finditer(line))) != 1:
            continue
        start, end, inferred = _times(line, "")
        if start and end and not inferred:
            for i in _days(line):
                weekly.setdefault(WEEKDAYS[i], dict(closed=False, ranges=[dict(opens=start, closes=end)]))
    return weekly


def detect(menu, sections, restaurant=None):
    """Return proposals independent of any cookbook's existing decisions."""
    if menu.get("studio") or menu.get("source_type") in ("cookbook_generated_menu", "ai_generated_menu"):
        return []
    restaurant = restaurant or {}
    weekly = operating_hours(restaurant)
    categories = defaultdict(list)
    for section in sections:
        name = section.get("section_name") or ""
        label = _meal(name)
        if ALL_DAY.search(name):
            categories["all"].append(name)
        elif label:
            categories[label].append(name)

    candidates = {}
    overrides = menu.get("website_hours") or {}
    website = (row for rows in overrides.values() for row in rows)
    for text, source, page in chain(_candidates(menu, sections),
                                    ((r["text"], "Website", r.get("page")) for r in website)):
        label = _meal(text)
        if not label or (label in overrides and source != "Website"):
            continue
        start, end, inferred = _times(text, label)
        if len(list(SPAN.finditer(text))) > 1:
            # Never publish the first range as if it covered multiple services.
            start = end = ""
        days = _days(text)
        if source not in ("Category", "Menu title", "Menu name") and not (
                start or end or days or SERVICE.search(text) or text.strip().lower()==label.lower()):
            continue
        rank = (bool(start) + bool(end), bool(days), not inferred, bool(page), source in ("Imported text","Image transcription"))
        key = label, start, end, tuple(days)
        if key not in candidates or candidates[key][0] < rank:
            candidates[key] = rank, dict(text=text, source=source, page=page)

    result = []
    for (label, start, end, stated), (rank, evidence) in candidates.items():
        # Prefer the dated or timed heading to a generic duplicate such as "Lunch".
        if any(key[0] == label and other[:2] > rank[:2] and (not stated or set(stated) <= set(key[3]))
               for key, (other, _) in candidates.items()):
            continue
        groups = defaultdict(list)
        days = list(stated) or [i for i, d in enumerate(WEEKDAYS) if not weekly.get(d, {}).get("closed")]
        for i in days or ALL:
            hours = weekly.get(WEEKDAYS[i], {})
            ranges = hours.get("ranges") or []
            a, b = start, end
            if len(ranges) == 1:
                if end and not start:
                    a = ranges[0]["opens"]
                if start and not end:
                    b = ranges[0]["closes"].replace("24:00", "00:00")
            if a and b and not (start and end) and (a == b or (a > b and b != "00:00" and label != "Late night")):
                a, b = start, end
            groups[a, b].append(i)

        for (a, b), group in groups.items():
            notes = []
            if not stated:
                notes.append("Days not stated. Check the selected days.")
            if (a, b) != (start, end):
                notes.append("Filled the missing time from restaurant hours.")
            if not rank[2]:
                notes.append("Inferred AM or PM. Confirm both times.")
            if not a or not b:
                notes.append("Enter the missing service hours.")
            if any(weekly.get(WEEKDAYS[i], {}).get("closed") for i in group):
                notes.append("Includes a day marked closed in restaurant hours.")
            confidence = ("low" if not a or not b else
                          "medium" if not start or not end or not rank[2] else "high")
            scope = []
            if label in categories and len(categories) > 1:
                scope = list(dict.fromkeys(categories[label] + categories.get("all", [])))
            proposal = dict(label=label, days=group, start=a, end=b, sections=scope,
                            confidence=confidence, evidence=evidence, notes=notes)
            proposal["id"] = history._digest([menu["id"], label, group, a, b, scope])[:32]
            result.append(proposal)
    return sorted(result, key=lambda r: (r["start"] or "99", r["label"]))[:60]


def proposals(menu, sections, restaurant, book, assigned=None):
    """A cookbook may have a different restaurant assignment than the original import."""
    if assigned and (assigned.get("weekly_hours") or assigned.get("hours_text")):
        restaurant = assigned
    if not any(s.get("items") for s in sections):
        return []
    return reviewed(detect(menu, sections, restaurant), menu["id"], book)


def reviewed(rows, mid, book):
    """Ignore only decided service patterns. Changed days or hours get a new identity."""
    state = book.get("menu_activation", {})
    ignored = set(state.get("ignored_hours", []))
    rules = (state.get("recurring") or {}).get("rules", [])
    result = []
    for row in rows:
        if row["id"] in ignored or any(rule.get("detected") == row["id"] for rule in rules):
            continue
        services = [i for i, rule in enumerate(rules) if not rule["date"]
                    and rule.get("target") and rule["label"].casefold() == row["label"].casefold()]
        matches = [i for i in services if set(rules[i]["days"]).intersection(row["days"])]
        same = [i for i in matches if rules[i]["target"]["id"] == "menu:" + mid]
        if not matches and sum(r["label"] == row["label"] for r in rows) == 1:
            same = [i for i in services if rules[i]["target"]["id"] == "menu:" + mid]
        if any(all(rules[i][k] == row[k] for k in ("days", "start", "end")) for i in same):
            continue
        candidates = same or matches
        index = candidates[0] if len(candidates) == 1 else None
        result.append(dict(row, previous=index, sameMenu=bool(same)))
    return result


def cookbook_source(book, dishes):
    """Build an in-memory candidate when an older import only has cookbook recipes."""
    grouped = defaultdict(list)
    for row in dishes:
        grouped[row.get("menu_section") or "Menu"].append(dict(
            item_name=row.get("menu_item_name") or row.get("name"), recipe_url=row.get("url"),
            menu_description=row.get("menu_description") or row.get("description"),
            menu_price=row.get("menu_price"), menu_order_url=row.get("menu_order_url")))
    sections = [dict(section_name=name, items=items) for name, items in grouped.items()]
    mid = "schedule_" + history._digest([book["id"], sections])[:24]
    menu = dict(id=mid, menu_title=book["name"] + " · Imported menu", source_type="imported_menu",
                source_cookbook=book["id"], restaurant_id=book.get("restaurant_id", ""), cookbook_id="")
    return menu, sections


def add_sources(payload, catalog, requested=None):
    """Only persist a copy for a recipe-only menu actually chosen on Save schedule."""
    from . import menu_library_service as library
    from . import menu_store_service as store
    choices = {b["id"]: b for b in catalog["cookbooks"] if not library.is_unclassified_cookbook(b)}
    if requested is not None:
        raw = requested.get("plan")
        if not isinstance(raw, dict) or not isinstance(raw.get("rules"), list):
            return {}
        targets = [raw.get("fallback")] + [r.get("target") for r in raw["rules"] if isinstance(r, dict)]
        wanted = {r["id"][5:] for r in targets if isinstance(r, dict) and isinstance(r.get("id"), str)
                  and r["id"].startswith("menu:schedule_")}
        if not wanted:
            return {}
    pending = {}
    for _, book, dishes in library._library_sources(payload, choices).values():
        if not dishes:
            continue
        menu, sections = cookbook_source(book, dishes)
        mid = menu["id"]
        if (requested is not None and mid not in wanted) or store.find_menu(payload, mid):
            continue
        if not detect(menu, sections):
            continue
        menu["created_at"] = menu["updated_at"] = store.utc_now_iso()
        payload["menus"].append(menu)
        store.replace_menu_sections_and_items(payload, menu, sections)
        pending["menu:" + mid] = "cookbook:" + book["id"]
    return pending
