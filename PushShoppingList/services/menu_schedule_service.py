"""Per-cookbook weekly publication, exceptions and short-lived overrides."""
from copy import deepcopy
from datetime import timedelta

from . import cookbook_service as books
from . import menu_schedule as schedule
from . import menu_service_hours as smart
from . import menu_store_service as store
from . import menu_version_service as history
from .file_lock_service import workspace_write_lock
from .storage_service import active_user_id


def live(state):
    plan = state.get("recurring")
    return plan if plan and not plan.get("paused") else None


def project(book, now):
    state = book["menu_activation"]
    plan = live(state)
    if not plan:
        return
    if plan.get("override") and plan["override"]["until"] <= now:
        plan.pop("override")
    choice = schedule.service(plan, schedule.instant(now))
    state["current"] = choice["target"] or dict(id="", mode="original", title="Closed")
    book["menu_link"] = state["current"]["id"]


def _log(state, kind, now, actor):
    state.setdefault("schedule_log", []).append(dict(
        kind=kind, at=now, actor=actor, plan=deepcopy(state.get("recurring"))))


def override(book, target, now, actor, until=None):
    state = book["menu_activation"]
    plan = state["recurring"]
    if until:
        end = schedule.local_input(until, schedule.zone(plan["zone"]))
        until = schedule.stamp(end)
    else:
        until = schedule.service({**plan, "override": None}, schedule.instant(now)).get("until")
    if not until or until <= now:
        raise ValueError("Choose a future end time for this temporary override.")
    plan["override"] = dict(target=target, until=until)
    if target:
        book.setdefault("linked_menu_overrides", {})[target["id"]] = True
    _log(state, "override", now, actor)
    project(book, now)


def publication(state, payload, now):
    from .active_menu_service import _describe
    plan = state["recurring"]
    if plan.get("paused"):
        return dict(paused=True, zone=plan["zone"])
    value = schedule.outlook(plan, schedule.instant(now))
    value.pop("target")
    for field in ("next", "opening"):
        if field in value:
            item = value[field]
            item["target"] = _describe(payload, item["target"])
    value["zone"] = plan["zone"]
    return value


def _resolve(payload, raw):
    from .active_menu_service import _snapshot
    if raw is None:
        return None
    if (not isinstance(raw, dict) or not isinstance(raw.get("id"), str)
            or not raw["id"].startswith("menu:") or raw.get("mode") not in ("fixed", "auto")
            or (raw["mode"] == "fixed" and not isinstance(raw.get("key"), str))):
        raise ValueError("Choose a saved menu version or Closed.")
    # The editor can offer a deterministic first revision for an imported menu
    # before that menu has ever been edited. Recreate it in this transaction.
    if raw["mode"] == "fixed" and not history._find(payload, raw["key"]):
        history.capture(payload, raw["id"][5:])
    target = _snapshot(payload, {k: raw.get(k) for k in ("id", "mode", "key")})
    if raw.get("sections") is not None:
        names = raw["sections"]
        if not isinstance(names, list) or not all(isinstance(s, str) for s in names):
            raise ValueError("Choose menu categories.")
        if names:
            entry = history._find(payload, target["key"])
            available = {s["section_name"] for s in entry["data"]["sections"]}
            if target["mode"] != "fixed" or not set(names) <= available:
                raise ValueError("Choose available categories from a fixed revision.")
            target["sections"] = list(dict.fromkeys(names))
    return target


def _book(catalog, bid):
    book = books.find_cookbook(catalog, bid)
    if not book or books.is_unclassified_cookbook(book):
        raise LookupError("Cookbook not found.")
    return book


def _token(book):
    state = book.get("menu_activation", {})
    return history._digest([book["id"], state.get("recurring"), state.get("ignored_hours"), len(state.get("schedule_log", [])),
                            state.get("scheduled"), None if live(state) else [book.get("menu_link"), state.get("current")]])


def _editor(payload, catalog, data):
    from . import menu_library_service as library
    from .active_menu_service import _title, selection
    choices = {b["id"]: b for b in catalog["cookbooks"] if not books.is_unclassified_cookbook(b)}
    if not choices:
        raise ValueError("Create a cookbook before scheduling menus.")
    virtual = smart.add_sources(payload, catalog)
    sources = library._library_sources(payload, choices)
    links = library._associations(sources, choices)
    for key, parent in virtual.items():
        links[key] = links[parent]
    focus = data.get("menu")
    if focus and (focus not in sources or not focus.startswith("menu:")):
        raise LookupError("This menu has changed. Refresh the menu library.")
    ranked = sorted(choices.values(), key=lambda b: (
        bool(focus) and b["id"] not in links.get(focus, {}),
        not b.get("menu_activation", {}).get("recurring"),
        not any(b["id"] in members for members in links.values()), b["name"].casefold()))
    book = _book(catalog, data.get("book") or ranked[0]["id"])
    state = book.get("menu_activation", {})
    source = library.cookbook_restaurant_source(book, payload)
    menus = []
    for key, (menu, owner, _) in sources.items():
        if not key.startswith("menu:"):
            continue
        head = history.capture(payload, menu["id"])
        versions = [dict(key=r["key"], title=_title(r, r["data"]["menu"]), at=r["at"],
                         sections=list(dict.fromkeys(s["section_name"] for s in r["data"]["sections"])))
                    for r in reversed(payload["menu_history"]) if r["mid"] == menu["id"]]
        versions[0]["title"] = _title(head, menu)
        restaurant = store.restaurant_for(payload, menu.get("restaurant_id")) or {}
        sections = head["data"]["sections"]
        found = smart.proposals(menu, sections, restaurant, book, source if book.get("restaurant_id") else None)
        menus.append(dict(id=key, name=menu.get("menu_title"), title=versions[0]["title"],
                          owner=owner.get("name"), linked=list(links[key]), versions=versions,
                          suggestions=found, virtual=key in virtual))
    zone = source.get("time_zone") or source.get("timezone") or data.get("zone") or "UTC"
    try:
        schedule.zone(zone)
    except ValueError:
        zone = "UTC"
    return dict(book=book["id"], books=[dict(id=b["id"], name=b["name"],
                scheduled=bool(b.get("menu_activation", {}).get("recurring"))) for b in ranked],
                menus=menus, current=selection(book), oneTime=state.get("scheduled"),
                plan=state.get("recurring"), zone=zone, hours=smart.operating_hours(source),
                canUndo=bool(state.get("undo_hours")), ignored=bool(state.get("ignored_hours")),
                now=store.utc_now_iso(), token=_token(book))


def _validated(data, payload, state):
    cache = {}

    def resolve(raw):
        key = history._digest(raw)
        if key not in cache:
            cache[key] = _resolve(payload, raw)
        return cache[key]

    result = schedule.validate(data.get("plan"), resolve)
    previous = state.get("recurring") or {}
    if previous.get("override"):
        result["override"] = previous["override"]
    if previous.get("paused"):
        result["paused"] = True
    return result


def _preview(data, payload, book):
    from .active_menu_service import _describe
    plan = _validated(data, payload, book.get("menu_activation", {}))
    tz = schedule.zone(plan["zone"])
    now = schedule.instant(store.utc_now_iso())
    at = schedule.local_input(data["at"], tz) if data.get("at") else now
    if at < now and plan.get("override"):
        plan.pop("override")
    result = schedule.outlook(plan, at)
    result["target"] = _describe(payload, result["target"])
    if result["target"] and (result["target"].get("sections") or
                             result["target"]["id"].startswith("menu:schedule_")):
        result["target"]["dishes"] = _dishes(payload, result["target"])
    return dict(week=schedule.calendar(plan, at.astimezone(tz).date()), result=result,
                local=at.astimezone(tz).strftime("%Y-%m-%dT%H:%M"),
                now=now.astimezone(tz).strftime("%Y-%m-%dT%H:%M"))


def _dishes(payload, target):
    entry = history._find(payload, target["key"])
    return [dict(name=s["section_name"], dishes=[dict(name=i["item_name"], price=i.get("menu_price"))
                 for i in s["items"]]) for s in entry["data"]["sections"]
            if not target.get("sections") or s["section_name"] in target["sections"]]


def _restore(payload, book, state):
    previous = state.pop("undo_hours", None)
    if not previous:
        raise ValueError("No suggested schedule to undo.")
    plan = previous["plan"]
    if plan:
        for target in schedule.targets(plan):
            _resolve(payload, target)
            if book.get("linked_menu_overrides", {}).get(target["id"]) is False:
                raise ValueError("Link the previous menu before restoring the schedule.")
        state["recurring"] = plan
    else:
        state.pop("recurring", None)
    current = previous["current"]
    if (current.get("id") or "").startswith("menu:") and not live(state):
        _resolve(payload, current)
    state["current"] = current
    if current["id"] is None:
        book.pop("menu_link", None)
    else:
        book["menu_link"] = current["id"]
    if previous["previous"]:
        state["previous"] = previous["previous"]
    else:
        state.pop("previous", None)


def _change(data, payload, book):
    from .active_menu_service import selection, _snapshot
    state = book.setdefault("menu_activation", {})
    if data.get("token") != _token(book):
        raise ValueError("The schedule changed. Reopen it and review the latest settings.")
    now, actor = store.utc_now_iso(), active_user_id()
    action = data.get("action")
    plan = state.get("recurring")
    if action in ("dismiss", "reset_dismissed"):
        ids = data.get("ids", [])
        if not isinstance(ids, list) or not all(isinstance(i, str) and len(i) == 32 for i in ids):
            raise ValueError("Choose suggestions to dismiss.")
        if action == "dismiss":
            state["ignored_hours"] = list(dict.fromkeys(state.get("ignored_hours", []) + ids))[-500:]
        else:
            state.pop("ignored_hours", None)
        return dict(ok=True, book=book["id"], token=_token(book))
    if action == "undo_suggestions":
        _restore(payload, book, state)
    elif action == "save":
        if state.get("scheduled"):
            raise ValueError("Cancel the one-time switch in Active menu before scheduling recurring service.")
        value = _validated(data, payload, state)
        if not value["rules"]:
            raise ValueError("Add a service before saving your schedule.")
        existing = {r.get("detected") for r in (plan or {}).get("rules", [])}
        additions = [r for r in value["rules"] if r.get("detected") and r["detected"] not in existing]
        if additions:
            allowed = {}
            assigned = store.restaurant_for(payload, book.get("restaurant_id")) if book.get("restaurant_id") else None
            for rule in additions:
                target = rule["target"]
                if not target or target["mode"] != "fixed":
                    raise ValueError("Choose a fixed revision for a suggested service.")
                mid = target["id"][5:]
                if mid not in allowed:
                    head = history.capture(payload, mid)
                    menu = store.find_menu(payload, mid)
                    restaurant = store.restaurant_for(payload, menu.get("restaurant_id"))
                    rows = smart.proposals(menu, head["data"]["sections"], restaurant, book, assigned)
                    allowed[mid] = {(head["key"], row["id"]) for row in rows}
                if (target["key"], rule["detected"]) not in allowed[mid]:
                    raise ValueError("The imported menu changed. Reopen detection before applying its hours.")
            state["undo_hours"] = dict(plan=deepcopy(plan), current=_snapshot(payload, selection(book)),
                                       previous=state.get("previous"))
        if not plan:
            state["previous"] = _snapshot(payload, selection(book))
        for target in schedule.targets(value):
            book.setdefault("linked_menu_overrides", {})[target["id"]] = True
        state["recurring"] = value
        action = "suggestions_applied" if additions else "schedule_updated" if plan else "schedule_created"
    elif not plan:
        raise ValueError("Save a schedule first.")
    elif action == "pause" and not plan.get("paused"):
        plan["paused"] = True
        plan.pop("override", None)
    elif action == "resume" and plan.get("paused"):
        plan.pop("paused")
    elif action == "end_override" and plan.get("override"):
        plan.pop("override")
    elif action == "remove":
        state.pop("recurring")
    else:
        raise ValueError("Choose a valid schedule action.")
    if action not in ("suggestions_applied", "pause", "resume", "end_override"):
        state.pop("undo_hours", None)
    _log(state, action, now, actor)
    project(book, now)
    store.save_menu_store(payload)
    return dict(ok=True, book=book["id"])


def manage(data, *, write=False):
    if not isinstance(data, dict) or not isinstance(data.get("book", ""), str):
        raise ValueError("Choose a cookbook.")
    if not write:
        return _editor(store.load_menu_store(), books.cookbook_card_catalog(), data)
    if data.get("action") in ("preview", "dishes"):
        payload = store.load_menu_store()
        catalog = books.cookbook_card_catalog()
        book = _book(catalog, data.get("book"))
        if data["action"] == "dishes":
            target = _resolve(payload, data.get("target"))
            if not target:
                raise ValueError("Choose a menu.")
            return dict(dishes=_dishes(payload, target))
        smart.add_sources(payload, catalog, data)
        return _preview(data, payload, book)
    with workspace_write_lock("restaurant-sources"), store.MENU_STORE_LOCK, books.COOKBOOKS_LOCK:
        payload = store.load_menu_store()
        catalog = books.load_cookbooks()
        if data.get("action") == "save":
            smart.add_sources(payload, catalog, data)
        result = _change(data, payload, _book(catalog, data.get("book")))
        books.save_cookbooks(catalog)
        return result


def timeline(book, entries):
    """Replay saved schedule intervals so idle restaurants need no background jobs."""
    log = book.get("menu_activation", {}).get("schedule_log", [])
    if not log:
        return []
    now = store.utc_now_iso()
    events = []
    revisions = {}
    for entry in entries.values():
        revisions.setdefault("menu:" + entry["mid"], []).append(entry)
    for values in revisions.values():
        values.sort(key=lambda e: e["at"])

    def emit(kind, when, target, label="", actor="", as_of=None):
        link = target["id"]
        if link not in revisions:
            return
        key = target["key"]
        if target["mode"] == "auto":
            key = next((r["key"] for r in reversed(revisions[link]) if r["at"] <= (as_of or when)), key)
        if key not in entries:
            return
        revision = entries[key]
        title = revision["name"] or revision["data"]["menu"].get("version_name") or target["title"]
        events.append(dict(key=f'{book["id"]}-service-{len(events)}', mid=link[5:], kind=kind,
                           order=len(events), at=when, actor=actor, base=key,
                           title=" · ".join(filter(None, [label, title])), book=book["name"], mode=target["mode"]))

    previous = {}
    for i, item in enumerate(log):
        plan = item.get("plan") or {}
        targets = {t["id"]: t for t in schedule.targets(plan)}
        when = item["at"]
        if item["kind"] == "override":
            target = plan["override"]["target"]
            affected = [target] if target else targets.values()
        else:
            affected = {**previous, **targets}.values()
        for target in affected:
            emit(item["kind"], when, target, actor=item["actor"])
        previous = targets
        if not plan or plan.get("paused") or not targets.keys() & revisions.keys():
            continue
        stop = log[i + 1]["at"] if i + 1 < len(log) else None
        while when and when <= now and (not stop or when < stop):
            current = schedule.service(plan, schedule.instant(when))
            target, end = current["target"], current.get("until")
            if target:
                if current["kind"] != "override" or when != item["at"]:
                    emit("automatic", when, target, current["label"])
                if target["mode"] == "auto":
                    for r in revisions.get(target["id"], []):
                        if (when < r["at"] <= now and (not stop or r["at"] < stop)
                                and (not end or r["at"] < end)):
                            emit("synced", r["at"], target, current["label"])
                if end and end <= now and (not stop or end < stop):
                    emit("service_end", end, target, current["label"],
                         as_of=schedule.stamp(schedule.instant(end) - timedelta(seconds=1)))
            when = end
    return events
