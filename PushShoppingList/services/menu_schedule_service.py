"""Per-cookbook weekly publication, exceptions and short-lived overrides."""
from copy import deepcopy
from datetime import timedelta

from . import cookbook_service as books
from . import menu_schedule as schedule
from . import menu_store_service as store
from . import menu_version_service as history
from .file_lock_service import workspace_write_lock
from .restaurant_hours_service import normalize_weekly_hours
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
    return _snapshot(payload, {k: raw.get(k) for k in ("id", "mode", "key")})


def _book(catalog, bid):
    book = books.find_cookbook(catalog, bid)
    if not book or books.is_unclassified_cookbook(book):
        raise LookupError("Cookbook not found.")
    return book


def _token(book):
    state = book.get("menu_activation", {})
    return history._digest([book["id"], state.get("recurring"), len(state.get("schedule_log", [])),
                            state.get("scheduled"), None if live(state) else [book.get("menu_link"), state.get("current")]])


def _editor(payload, catalog, data):
    from . import menu_library_service as library
    from .active_menu_service import _title, selection
    choices = {b["id"]: b for b in catalog["cookbooks"] if not books.is_unclassified_cookbook(b)}
    if not choices:
        raise ValueError("Create a cookbook before scheduling menus.")
    sources = library._library_sources(payload, choices)
    links = library._associations(sources, choices)
    menus = []
    for key, (menu, owner, _) in sources.items():
        if not key.startswith("menu:"):
            continue
        head = history.capture(payload, menu["id"])
        versions = [dict(key=r["key"], title=_title(r, r["data"]["menu"]), at=r["at"])
                    for r in reversed(payload["menu_history"]) if r["mid"] == menu["id"]]
        versions[0]["title"] = _title(head, menu)
        menus.append(dict(id=key, name=menu.get("menu_title"), title=versions[0]["title"],
                          owner=owner.get("name"), linked=list(links[key]), versions=versions))
    ranked = sorted(choices.values(), key=lambda b: (
        not b.get("menu_activation", {}).get("recurring"),
        not any(b["id"] in m["linked"] for m in menus), b["name"].casefold()))
    book = _book(catalog, data.get("book") or ranked[0]["id"])
    state = book.get("menu_activation", {})
    source = library.cookbook_restaurant_source(book, payload)
    zone = source.get("time_zone") or source.get("timezone") or data.get("zone") or "UTC"
    try:
        schedule.zone(zone)
    except ValueError:
        zone = "UTC"
    return dict(book=book["id"], books=[dict(id=b["id"], name=b["name"],
                scheduled=bool(b.get("menu_activation", {}).get("recurring"))) for b in ranked],
                menus=menus, current=selection(book), oneTime=state.get("scheduled"),
                plan=state.get("recurring"), zone=zone, hours=normalize_weekly_hours(source.get("weekly_hours")),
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
    return dict(week=schedule.calendar(plan, at.astimezone(tz).date()), result=result,
                local=at.astimezone(tz).strftime("%Y-%m-%dT%H:%M"),
                now=now.astimezone(tz).strftime("%Y-%m-%dT%H:%M"))


def _change(data, payload, book):
    from .active_menu_service import selection, _snapshot
    state = book.setdefault("menu_activation", {})
    if data.get("token") != _token(book):
        raise ValueError("The schedule changed. Reopen it and review the latest settings.")
    now, actor = store.utc_now_iso(), active_user_id()
    action = data.get("action")
    plan = state.get("recurring")
    if action == "save":
        if state.get("scheduled"):
            raise ValueError("Cancel the one-time switch in Active menu before scheduling recurring service.")
        value = _validated(data, payload, state)
        if not value["rules"]:
            raise ValueError("Add a service before saving your schedule.")
        if not plan:
            state["previous"] = _snapshot(payload, selection(book))
        for target in schedule.targets(value):
            book.setdefault("linked_menu_overrides", {})[target["id"]] = True
        state["recurring"] = value
        action = "schedule_updated" if plan else "schedule_created"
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
    _log(state, action, now, actor)
    project(book, now)
    store.save_menu_store(payload)
    return dict(ok=True, book=book["id"])


def manage(data, *, write=False):
    if not isinstance(data, dict) or not isinstance(data.get("book", ""), str):
        raise ValueError("Choose a cookbook.")
    if not write:
        return _editor(store.load_menu_store(), books.cookbook_card_catalog(), data)
    if data.get("action") == "preview":
        return _preview(data, store.load_menu_store(), _book(books.cookbook_card_catalog(), data.get("book")))
    with workspace_write_lock("restaurant-sources"), store.MENU_STORE_LOCK, books.COOKBOOKS_LOCK:
        payload = store.load_menu_store()
        catalog = books.load_cookbooks()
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
