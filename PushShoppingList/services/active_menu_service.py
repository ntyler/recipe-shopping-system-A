"""Per-cookbook publication of immutable menu revisions or a following selection."""
from copy import deepcopy
from datetime import datetime, timezone

from flask import url_for

from . import cookbook_service as books
from . import menu_store_service as store
from . import menu_version_service as history
from . import menu_comparison_service as comparison
from . import menu_schedule as schedule
from . import menu_schedule_service as schedules
from .file_lock_service import workspace_write_lock
from .storage_service import active_user_id


def selection(book):
    link = book.get("menu_link")
    state = book.get("menu_activation", {})
    active = state.get("current")
    if active and active.get("id") == link:
        return active
    # Explicit choices from the original picker already follow their source.
    return dict(id=link, mode="auto" if (link or "").startswith("menu:") else "original")


def _record(book, event, target, at, actor):
    state = book.setdefault("menu_activation", {})
    state.setdefault("events", []).append(dict(kind=event, at=at, actor=actor, **target))


def _switch(book, target, at, actor):
    state = book.setdefault("menu_activation", {})
    old = selection(book)
    state["previous"] = dict(old,mode="fixed") if old.get("key") else old
    state["current"] = target
    if old.get("id"):
        _record(book, "deactivated", old, at, actor)
    if target["id"] is None:
        book.pop("menu_link", None)
    else:
        book["menu_link"] = target["id"]
    if target["id"]:
        _record(book, "activated", target, at, actor)
        if target["id"].startswith("menu:"):
            book.setdefault("linked_menu_overrides", {})[target["id"]] = True


def normalize(book, state):
    """Resolve due schedules on reads too, without a worker or a write during a GET."""
    config = book["menu_activation"] = deepcopy(state)
    scheduled = config.get("scheduled")
    if scheduled and scheduled["at"] <= store.utc_now_iso():
        config.pop("scheduled")
        _switch(book, scheduled["target"], scheduled["at"], scheduled["actor"])
    if config.get("recurring"):
        schedules.project(book, store.utc_now_iso())


def picker_change(book, key, payload):
    if "menu_activation" not in book:
        return False
    if book["menu_activation"].get("scheduled"):
        raise ValueError("Cancel the scheduled change in Active menu before switching.")
    if schedules.live(book["menu_activation"]):
        raise ValueError("Use Switch version for a temporary override, or pause the recurring schedule.")
    target = dict(id=key, mode="auto" if (key or "").startswith("menu:") else "original")
    book["menu_activation"]["current"] = _snapshot(payload,selection(book))
    _switch(book, _snapshot(payload,target),store.utc_now_iso(), active_user_id())
    store.save_menu_store(payload)
    return True


def guard(book, keys):
    state = book.get("menu_activation", {})
    if any(t["id"] in keys for t in schedule.targets(state.get("recurring", {}))):
        raise ValueError("Remove the menu from the schedule for " + book["name"] + " first.")
    planned = state.get("scheduled", {}).get("target", {})
    if planned.get("id") in keys:
        raise ValueError("Cancel the scheduled menu for "+book["name"]+" first.")
    if state.get("current") and book.get("menu_link") in keys:
        raise ValueError("Switch or deactivate the active menu for "+book["name"]+" first.")


def _entry(payload, target):
    key = target.get("id") or ""
    if not key.startswith("menu:"):
        return None
    mid = key[5:]
    if target.get("mode") == "fixed":
        entry = history._find(payload, target.get("key"))
        if not entry or entry["mid"] != mid:
            raise LookupError("The saved revision is no longer available.")
        return entry
    return history.capture(payload, mid)


def _title(entry, menu):
    return entry.get("name") or menu.get("version_name") or menu.get("menu_title") or "Menu"


def _describe(payload, target):
    if target is None:
        return None
    link = target.get("id")
    if not (link or "").startswith("menu:"):
        return dict(id=link, mode="original", title=target.get("title") or
                    ("Original selection" if link is None else "Previous selection" if link else "No menu"))
    menu = store.find_menu(payload, link[5:])
    if not menu:
        return None
    entry = _entry(payload,target)
    head = history.capture(payload,menu["id"])
    fixed = target["mode"] == "fixed"
    return dict(id=link, mode=target["mode"], key=entry["key"], latest=head["key"],
                preview=url_for("menu_bp.revision_preview",menu_id=menu["id"],key=entry["key"]),
                compare=url_for("menu_bp.menu_comparison",menu_id=entry["key"]),
                name=entry["data"]["menu"].get("menu_title") or "Menu",
                title=entry.get("name") or (target.get("title") if fixed and entry is not head else None)
                      or _title(entry,menu if entry is head else entry["data"]["menu"]),
                updated=entry["at"], sections=target.get("sections", []),
                count=sum(len(s["items"]) for s in entry["data"]["sections"]
                          if not target.get("sections") or s["section_name"] in target["sections"]),
                newer=fixed and entry["key"] != head["key"])


def status(book, payload):
    state = book.get("menu_activation", {})
    planned = state.get("scheduled")
    active = _describe(payload, selection(book))
    previous = _describe(payload,state.get("previous"))
    if previous and (previous.get("id") or "").startswith("menu:") and (
            book.get("linked_menu_overrides",{}).get(previous["id"]) is False):
        previous = None
    record = dict(book=book["id"], name=book["name"], active=active, previous=previous,
                  scheduled=dict(at=planned["at"], target=_describe(payload,planned["target"])) if planned else None)
    if state.get("recurring"):
        record["schedule"] = schedules.publication(state, payload, store.utc_now_iso())
        record["closed"] = book.get("menu_link") == ""
    return record


def card_states(catalog, payload):
    result = {}
    for book in catalog:
        if books.is_unclassified_cookbook(book) or not (book.get("menu_activation") or book.get("menu_link")):
            continue
        record = status(book, payload)
        rotation = record.get("schedule", {})
        for kind, value in (("active",record["active"]), ("scheduled",(record["scheduled"] or {}).get("target"))):
            if value and (value.get("id") or "").startswith("menu:"):
                result.setdefault(value["id"], []).append(dict(value, book=book["id"], name=book["name"],
                    kind=kind, at=record["scheduled"]["at"] if kind=="scheduled" else "",
                    temporary=rotation.get("kind") == "override", refresh=rotation.get("until")))
        if rotation:
            plan = book["menu_activation"]["recurring"]
            upcoming = rotation.get("opening") or rotation.get("next") or {}
            seen = set()
            for target in schedule.targets(dict(plan, override=None)):
                pair = (target["id"], target.get("key") if target["mode"] == "fixed" else "auto")
                if pair in seen:
                    continue
                seen.add(pair)
                item = _describe(payload, target)
                if item:
                    next_at = upcoming.get("at") if (upcoming.get("target") or {}).get("key") == item["key"] else ""
                    result.setdefault(item["id"], []).append(dict(item, book=book["id"], name=book["name"],
                        kind="recurring", paused=bool(rotation.get("paused")), at=next_at, refresh=rotation.get("until")))
    return result


def timeline(payload, entries):
    catalog = books.cookbook_card_catalog()["cookbooks"]
    marks = card_states(catalog,payload)
    events = []
    owners = {r["mid"] for r in entries.values()}
    for book in catalog:
        events.extend(schedules.timeline(book, entries))
        for n, event in enumerate(book.get("menu_activation",{}).get("events",[])):
            link = event["id"] or ""
            if not link.startswith("menu:") or link[5:] not in owners:
                continue
            events.append(dict(key=book["id"]+"-"+str(n), mid=link[5:], kind=event["kind"], order=n,
                               at=event["at"], actor=event["actor"], base=event.get("key"),
                               title=event.get("title") or book["name"], book=book["name"],
                               mode=event["mode"], due=event.get("due")))
    return marks, events


def restaurant(book, store_data):
    record = status(book,store_data)
    if record.get("schedule"):
        record["serverTime"] = store.utc_now_iso()
    active = record["active"]
    if active and (active.get("id") or "").startswith("menu:"):
        mid = active["id"][5:]
        menu = store.find_menu(store_data,mid)
        active["edit"] = (url_for("menu_bp.cookbook_menu_builder_route",cookbook_id=menu["cookbook_id"],menu=mid)
                          if menu.get("studio") and menu.get("cookbook_id") else url_for("menu_bp.menu_edit_route",menu_id=mid))
        active["history"] = url_for("menu_bp.menu_versions",menu_id=mid,viewer_user_id=active_user_id())
    return record


def _snapshot(payload, target):
    # Record the exact head involved in each event, even when following future saves.
    resolved = _describe(payload,target)
    if not resolved:
        raise LookupError("That version is no longer available.")
    if resolved.get("key"):
        snapshot = dict(id=resolved["id"], key=resolved["key"], title=resolved["title"], mode=resolved["mode"])
        if resolved.get("sections"):
            snapshot["sections"] = resolved["sections"]
        return snapshot
    return resolved


def _date(value):
    try:
        date = datetime.fromisoformat(str(value))
        if date.tzinfo is None:
            raise ValueError
        at = date.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00","Z")
    except (ValueError, OverflowError):
        raise ValueError("Choose a valid date and time.") from None
    if at <= store.utc_now_iso():
        raise ValueError("Choose a future date and time.")
    return at


def merge_choice(payload, book):
    if not book or books.is_unclassified_cookbook(book) or book.get("menu_activation",{}).get("scheduled"):
        return None
    if schedules.live(book.get("menu_activation", {})):
        return None
    chosen = _snapshot(payload,selection(book))
    return dict(book=book["id"],name=book["name"],current=chosen,
                token=history._digest([book["id"],book.get("menu_activation"),chosen]))


def activate_merge(catalog, choice, entry):
    book = books.find_cookbook(catalog,choice["book"])
    book.setdefault("menu_activation",{})["current"] = choice["current"]
    target = dict(id="menu:"+entry["mid"],key=entry["key"],mode="fixed",
                  title=_title(entry,entry["data"]["menu"]))
    _switch(book,target,store.utc_now_iso(),active_user_id())


def _options(payload, catalog, data):
    from .menu_library_service import _associations, _library_sources
    choices = {b["id"]: b for b in catalog["cookbooks"] if not books.is_unclassified_cookbook(b)}
    sources = _library_sources(payload,choices)
    links = _associations(sources,choices)
    source = data.get("menu") or ""
    if source and (not source.startswith("menu:") or source not in sources):
        raise LookupError("Choose an available saved menu.")
    owner = sources[source][0].get("cookbook_id") if source else ""
    targets = [dict(id=bid,name=b["name"],linked=bid in links.get(source,{})) for bid,b in choices.items()]
    targets.sort(key=lambda x:(not x["linked"], x["id"] != owner, x["name"].casefold()))
    if not targets:
        raise ValueError("Create a cookbook before activating a menu.")
    bid = data.get("book") or targets[0]["id"]
    if bid not in choices:
        raise LookupError("Cookbook not found.")
    book = choices[bid]
    info = status(book,payload)
    current = info["active"] or {}
    options = []
    for key,(menu,_,_) in sources.items():
        if not key.startswith("menu:") or (bid not in links.get(key,{}) and key != source):
            continue
        name = menu.get("version_name") or menu.get("menu_title") or "Menu"
        options.append(dict(id=key,title=name, date=menu.get("updated_at") or menu.get("created_at")))
    if not source:
        source = current.get("id") if current.get("key") else next((o["id"] for o in options), "")
    revision = data.get("key") or ""
    selected = None
    changes = []
    if source:
        mid = source[5:]
        head = history.capture(payload,mid)
        entry = history._find(payload,revision) if revision else head
        if not entry or entry["mid"] != mid:
            raise LookupError("That revision is no longer available.")
        selected = _describe(payload,dict(id=source, mode="fixed", key=entry["key"]))
        selected["linked"] = bid in links.get(source,{})
        selected["versions"] = [dict(key=r["key"],title=_title(r,r["data"]["menu"]),at=r["at"])
                                for r in reversed(payload["menu_history"]) if r["mid"] == mid]
        selected["versions"][0]["title"] = _title(head, store.find_menu(payload,mid))
        if current.get("key") and current["key"] != entry["key"]:
            before = history._find(payload,current["key"])
            changes = [history._summary(c) for c in comparison.change_set(history.thaw(payload,before),history.thaw(payload,entry))]
        selected["sample"] = [dict(name=d["name"],price=d["price"]) for d in comparison.dishes(entry["data"])]
    info.update(books=targets,menus=options,selected=selected,changes=changes,
                token=history._digest([bid,book.get("menu_link"),book.get("menu_activation"),current,selected,info["previous"]]))
    return book, info


def manage(data, *, write=False):
    if not isinstance(data,dict) or any(not isinstance(data.get(field,""),str) for field in ("menu","book","key")):
        raise ValueError("Choose a cookbook and menu.")
    if not write:
        if data.get("watch"):
            book = books.find_cookbook(books.cookbook_card_catalog(),data["watch"])
            if not book or books.is_unclassified_cookbook(book):
                raise LookupError("Cookbook not found.")
            return restaurant(book,store.load_menu_store())
        return _options(store.load_menu_store(),books.cookbook_card_catalog(),data)[1]
    with workspace_write_lock("restaurant-sources"), store.MENU_STORE_LOCK, books.COOKBOOKS_LOCK:
        payload = store.load_menu_store()
        catalog = books.load_cookbooks()
        book, info = _options(payload,catalog,data)
        if not data.get("book") or data.get("token") != info["token"]:
            raise ValueError("The menu or cookbook changed. Reopen the selection and review it again.")
        state = book.setdefault("menu_activation",{})
        action = data.get("action")
        now, actor = store.utc_now_iso(), active_user_id()
        rotating = schedules.live(state)
        if state.get("recurring") and action == "schedule":
            raise ValueError("Use a dated exception for a one-time change to a recurring schedule.")
        if rotating and action not in ("activate", "clear"):
            raise ValueError("Use Manage schedule to edit this recurring menu.")
        if action == "cancel":
            plan = state.pop("scheduled",None)
            if not plan:
                raise ValueError("There is no scheduled switch.")
            _record(book,"cancelled",plan["target"],now,actor)
        else:
            if state.get("scheduled"):
                raise ValueError("Cancel the existing schedule before switching.")
            if action in ("activate","schedule"):
                choice = info["selected"]
                mode = data.get("mode")
                if not choice or mode not in ("auto","fixed") or (mode=="auto" and choice["newer"]):
                    raise ValueError("Auto-sync requires the latest revision.")
                target = dict(id=choice["id"],key=choice["key"],mode=mode,title=choice["title"])
                book.setdefault("linked_menu_overrides",{})[target["id"]] = True
            elif action == "rollback" and info["previous"]:
                target = _snapshot(payload,info["previous"])
            elif action == "clear":
                target = dict(id="",mode="original")
            else:
                raise ValueError("Choose a menu action.")
            if rotating:
                schedules.override(book, target if action == "activate" else None, now, actor, data.get("until"))
            elif action == "schedule":
                at = _date(data.get("at"))
                state["current"] = _snapshot(payload,selection(book))
                state["scheduled"] = dict(target=target,at=at,actor=actor)
                _record(book,"scheduled",dict(target,due=at),now,actor)
            else:
                state["current"] = _snapshot(payload,selection(book))
                _switch(book,target,now,actor)
        # Persist legacy snapshots before exposing a reference in a cookbook.
        store.save_menu_store(payload)
        books.save_cookbooks(catalog)
        return dict(ok=True,book=book["id"])
