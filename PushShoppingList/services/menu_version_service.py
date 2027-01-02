"""Private, immutable menu revisions. All writes share the menu store transaction."""
from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from flask import url_for

from . import cookbook_service as books
from . import menu_comparison_service as diff
from . import menu_store_service as store
from .file_lock_service import workspace_write_lock
from .storage_service import active_user_id


class Changed(ValueError):
    pass


def _digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _fingerprint(detail):
    menu = detail["menu"]
    fields = ("menu_title", "menu_subtitle", "menu_description", "menu_style", "menu_theme",
              "studio", "restaurant_id", "cookbook_id", "source_url", "source_name")
    # Saves regenerate section and item IDs even if no printed fields changed.
    rows = [(s["section_name"], [{k:v for k,v in item.items() if k not in
             ("id", "menu_section_id", "imported_at", "last_seen_at", "updated_at")} for item in s["items"]])
            for s in detail["sections"]]
    content = [[menu.get(k) for k in fields], rows]
    descriptions = [s.get("section_description") for s in detail["sections"]]
    if menu.get("service_evidence") or any(descriptions):
        content.append([menu.get("service_evidence") or [], descriptions])
    if menu.get("website_hours"):
        content.append(menu["website_hours"])
    return _digest(content)


def _art(doc):
    studio = doc.get("studio") or {}
    brand = studio.get("brand") or {}
    for key in ("logo", "banner"):
        yield brand, key
    for section in studio.get("sectionDetails", []):
        yield section, "image"


def _freeze(payload, detail):
    # Store a photograph once even when many revisions use it.
    menu = deepcopy(detail["menu"])
    assets = payload.setdefault("menu_artwork", [])
    known = {r["id"] for r in assets}
    for obj, field in _art(menu):
        value = obj.get(field)
        if isinstance(value, str) and value.startswith("data:image/"):
            key = sha256(value.encode()).hexdigest()
            if key not in known:
                assets.append(dict(id=key, value=value))
                known.add(key)
            obj[field] = {"asset":key}
    return dict(menu=menu, sections=deepcopy(detail["sections"]),
                restaurant={"restaurant_name":detail.get("restaurant", {}).get("restaurant_name") or ""})


def thaw(payload, entry):
    detail = deepcopy(entry["data"])
    assets = {r["id"]:r["value"] for r in payload.get("menu_artwork", [])}
    for obj, field in _art(detail["menu"]):
        if isinstance(obj.get(field), dict):
            obj[field] = assets[obj[field]["asset"]]
    detail["items"] = [item for s in detail["sections"] for item in s["items"]]
    detail["pdf_logs"] = []
    return detail


def _summary(change):
    return {k:change.get(k) for k in ("kind", "name", "before", "after", "percent")}


def capture(payload, mid, kind="existing", *, base=None, source=None, decisions=None):
    """Capture before an edit as well as after it. Read-only calls synthesize legacy entries in memory."""
    if not mid:
        return None
    detail = store.get_menu(mid, payload)
    if not detail:
        return None
    menu = detail["menu"]
    history = payload.setdefault("menu_history", [])
    last = next((e for e in reversed(history) if e["mid"] == mid), None)
    signature = _fingerprint(detail)
    if last and last["signature"] == signature and kind not in ("restore", "merge"):
        if menu.get("revision") and menu["revision"] not in last["revisions"]:
            last["revisions"].append(menu["revision"])
        return last
    base = base or last
    delta = [_summary(c) for c in diff.change_set(thaw(payload,base), detail)] if base else []
    if kind == "edit" and delta and all(c["kind"] == "design" for c in delta):
        kind = "design"
    key = "mh_" + _digest([mid, signature, last and last["key"], menu.get("revision")])[:32]
    entry = dict(key=key, mid=mid, kind=kind, signature=signature, data=_freeze(payload, detail),
                 at=menu.get("updated_at") or menu.get("created_at") or "",
                 actor=active_user_id() if kind != "existing" else "",
                 revisions=[menu["revision"]] if menu.get("revision") else [],
                 base=base and base["key"], source=source and source["key"],
                 changes=delta, decisions=decisions or [], name="", tags=[], note="",
                 pinned=False, protected=False, archived=False)
    history.append(entry)
    return entry


def _find(payload, key):
    return next((r for r in payload.get("menu_history", []) if r["key"] == key), None)


def reference(payload, identifier):
    if identifier.startswith("mh_"):
        return _find(payload, identifier)
    return capture(payload, identifier)


def resolve(payload, identifier, owner=""):
    """Expose an immutable revision only to the viewer, never to ordinary edit/delete routes."""
    if not identifier.startswith("mh_"):
        return store.get_menu(identifier, payload)
    entry = _find(payload, identifier)
    if not entry:
        # Legacy menus acquire deterministic keys on read before their first recorded write.
        for mid in ([owner] if owner else [m["id"] for m in payload["menus"]]):
            candidate = capture(payload, mid)
            if candidate and candidate["key"] == identifier:
                entry = candidate
                break
    live = store.find_menu(payload, entry["mid"]) if entry else None
    if not live:
        return {}
    detail = thaw(payload, entry)
    menu = detail["menu"]
    revision = menu.get("revision") if menu.get("studio") else None
    if revision and revision == live.get("revision") and entry["signature"] == _fingerprint(store.get_menu(live["id"],payload)):
        # Reuse the current card's print cache for the exact same saved Studio revision.
        detail["preview_cache_id"] = live["id"]
    if not menu.get("studio") and detail["items"]:
        # Imported items can be previewed as a reconstruction, even with no original PDF.
        from .menu_merge_service import _draft
        from .menu_studio_service import validate
        draft = _draft(detail)
        recipes = {r["recipe"]:{} for r in draft["dishes"] if r["recipe"]}
        doc = validate(draft, recipes)
        doc.pop("dishes")
        menu["studio"] = doc
    menu.update(id=identifier, revision=revision or identifier, history_owner=entry["mid"])
    return detail


def remove_menu(payload, mid):
    records = payload.get("menu_history", [])
    if any(r["mid"] == mid and r["protected"] for r in records):
        raise ValueError("Unlock protected versions in Version history before deleting this menu.")
    payload["menu_history"] = [r for r in records if r["mid"] != mid]
    used = {obj[key]["asset"] for r in payload["menu_history"] for obj,key in _art(r["data"]["menu"])
            if isinstance(obj.get(key), dict)}
    payload["menu_artwork"] = [a for a in payload.get("menu_artwork", []) if a["id"] in used]


def _family(payload, mid):
    menu = store.find_menu(payload, mid)
    if not menu:
        raise LookupError("Menu no longer available.")
    def related(other):
        if menu.get("restaurant_id") and other.get("restaurant_id"):
            return menu["restaurant_id"] == other["restaurant_id"]
        return menu.get("cookbook_id") and menu["cookbook_id"] == other.get("cookbook_id")
    live = {m["id"]:m for m in payload["menus"] if m.get("id") == mid or related(m)}
    heads = {key:capture(payload, key) for key in live}
    rows = {r["key"]:r for r in payload.get("menu_history", []) if r["mid"] in live}
    # Follow parent references across a Studio restaurant rename as well.
    queue = list(rows.values())
    while queue:
        row = queue.pop()
        for key in (row["base"],row["source"]):
            if key and key not in rows:
                parent = _find(payload,key)
                if parent and store.find_menu(payload,parent["mid"]):
                    rows[key] = parent
                    queue.append(parent)
    return live, heads, rows


def _export_rows(payload, entries, heads):
    from .menu_export_service import _cloud_key, _export_id
    from .menu_pdf_service import MENU_PDF_DIR
    by_rev = {(r["mid"],rev):r["key"] for r in entries.values() for rev in r["revisions"]}
    exports = []
    for log in payload["pdf_logs"]:
        mid = log.get("menu_id")
        if mid not in heads or log.get("status") == "failed" or not log.get("id"):
            continue
        parent = log.get("history_key") or by_rev.get((mid,log.get("menu_revision")))
        href = ""
        if log.get("local_pdf_path") and Path(log["local_pdf_path"]).is_file():
            href = url_for("menu_bp.view_menu_pdf_route", menu_id=mid, log_id=log["id"])
        elif _cloud_key(log):
            filename = Path(log.get("local_pdf_path") or _cloud_key(log)).name
            href = url_for("menu_bp.exported_pdf", export_id=_export_id(Path(MENU_PDF_DIR), filename))
        exports.append(dict(key=log["id"], mid=mid, base=parent, kind="pdf", at=log.get("generated_at") or "",
                            actor=log.get("history_actor",""), title=log.get("pdf_title") or "PDF export",
                            pages=log.get("page_count"), href=href))
    return exports


def _can_restore(row, current):
    if row is current:
        return False
    if row["mid"] == current["mid"]:
        return True
    a, b = row["data"]["menu"], current["data"]["menu"]
    return bool(a.get("studio") and b.get("studio") and a.get("cookbook_id") and
                a["cookbook_id"] == b.get("cookbook_id") and a.get("restaurant_id") == b.get("restaurant_id"))


def timeline(mid):
    payload = store.load_menu_store()
    live, heads, entries = _family(payload,mid)
    current = heads[mid]
    from .active_menu_service import timeline as activation_history
    marks, events = activation_history(payload, entries)
    rows = []
    for key,r in entries.items():
        m = r["data"]["menu"]
        owner = r["mid"]
        latest = heads.get(owner) is r
        label = (live[owner] if latest else m).get("version_name")
        title = r["name"] or label or m.get("menu_title") or "Menu"
        row = {k:r[k] for k in ("key","mid","kind","at","actor","base","source","name","tags","note",
                                "pinned","archived","protected","changes","decisions")}
        row.update(title=title, restaurant=m.get("menu_title") or "", count=m.get("item_count") or 0,
                   activations=[a for a in marks.get("menu:"+owner,[]) if a["key"]==key],
                   dishNames=[item.get("item_name","") for section in r["data"]["sections"] for item in section["items"]],
                   current=r is current, latest=latest, imported=not bool(m.get("studio")),
                   id="menu:"+key, versionName=title, preview=url_for("menu_bp.revision_preview",menu_id=owner,key=key),
                   compare=url_for("menu_bp.menu_comparison",menu_id=key),
                   canUpdate=_can_restore(r,current),
                   origin=m.get("source_name") or ("Menu URL" if m.get("source_url") else ""))
        rows.append(row)
    target = dict(id="menu:"+mid, name=live[mid].get("menu_title") or "Menu",
                  versionName=live[mid].get("version_name") or "Current menu",
                  preview=url_for("menu_bp.menu_thumbnail",menu_id=mid),
                  compare=url_for("menu_bp.menu_comparison",menu_id=mid),
                  editable=bool(live[mid].get("studio")))
    return dict(entries=rows, exports=_export_rows(payload,entries,heads), events=events, target=target,
                current=current["key"], viewer=active_user_id())


def _prices(entries, anchor, index):
    """Walk the selected dish through related versions, omitting uncertain matches."""
    rows = {key:diff.dishes(r["data"]) for key,r in entries.items()}
    if type(index) is not int or not 0 <= index < len(rows[anchor]):
        raise ValueError("Select a dish.")
    item = rows[anchor][index]
    found = []
    for key, dishes in rows.items():
        if key == anchor:
            match = item
        else:
            pair = diff._pairs([item],dishes)[0].get(0)
            if pair is None or pair[1]:
                continue
            match = dishes[pair[0]]
        found.append(dict(key=key, name=match["name"], price=match["price"], at=entries[key]["at"]))
    found.sort(key=lambda r:r["at"])
    for before, after in zip(found, found[1:]):
        after["percent"] = diff._price(before["price"], after["price"])[1]
    first, last = found[0]["price"], found[-1]["price"]
    direction, percent = diff._price(first, last)
    delta = None
    if direction in ("increase", "decrease"):
        a, b = diff._AMOUNT.fullmatch(first), diff._AMOUNT.fullmatch(last)
        amount = Decimal(b[2].replace(",", "")) - Decimal(a[2].replace(",", ""))
        delta = ("+" if amount > 0 else "−") + (a[1] or b[1]) + f"{abs(amount):,.2f}"
    return dict(prices=found, total=percent, delta=delta)


def dishes(mid, key, index=None):
    payload = store.load_menu_store()
    entries = _family(payload,mid)[2]
    if key not in entries:
        raise LookupError("Version unavailable.")
    if index is not None:
        return _prices(entries,key,index)
    return dict(dishes=[dict(name=d["name"], section=d["category"], price=d["price"])
                        for d in diff.dishes(entries[key]["data"])])


def _restore(payload, mid, row, current, data):
    from .menu_merge_service import _inherit_links
    replacing = data.get("action") == "restore"
    original = store.find_menu(payload, mid if replacing else row["mid"])
    if replacing and (not _can_restore(row, current) or data.get("confirmed") is not True):
        raise ValueError("Choose a compatible revision and confirm the destination menu.")
    detail = thaw(payload, row)
    now = store.utc_now_iso()
    if replacing:
        target = original
    else:
        target = dict(id=store.new_id("menu"), created_at=now, is_public=False)
        payload["menus"].append(target)
    keep = {field:target.get(field) for field in ("id","created_at","is_public")}
    keep.update({field:original.get(field) for field in ("cookbook_id","cookbook_name","restaurant_id")})
    label = original.get("version_name","") if replacing else (store.clean_text(data.get("name"))[:80] or "Restored menu")
    target.clear()
    target.update(detail["menu"])
    target.update(keep, version_name=label, updated_at=now, revision=store.new_id("rev"))
    dest = target["id"]
    for field in ("sections","items"):
        payload[field] = [r for r in payload[field] if r.get("menu_id") != dest]
    for section in detail["sections"]:
        sid = store.new_id("section")
        common = dict(menu_id=dest, cookbook_id=target["cookbook_id"], restaurant_id=target["restaurant_id"])
        fields = {k:v for k,v in section.items() if k != "items"}
        payload["sections"].append(dict(fields, **common, id=sid))
        for item in section["items"]:
            payload["items"].append(dict(item, **common, id=store.new_id("item"), menu_section_id=sid))
    capture(payload,dest,"restore",base=current if replacing else row,source=row)
    catalog = books.load_cookbooks() if not replacing else None
    changed = _inherit_links(catalog,row["mid"],dest) if catalog else None
    if changed != catalog:
        books.save_cookbooks(changed)
    try:
        store.save_menu_store(payload)
    except Exception:
        if changed != catalog:
            books.save_cookbooks(catalog)
        raise
    return dict(id=dest, name=label or target.get("menu_title"), replaced=replacing)


def update(mid, data):
    with workspace_write_lock("restaurant-sources"), store.MENU_STORE_LOCK, books.COOKBOOKS_LOCK:
        payload = store.load_menu_store()
        _, heads, rows = _family(payload,mid)
        current = heads[mid]
        if data.get("current") != current["key"]:
            raise Changed("This menu changed. Reopen history before continuing.")
        row = rows.get(data.get("key"))
        if not row:
            raise LookupError("Version unavailable.")
        action = data.get("action")
        if action in ("copy","restore"):
            return _restore(payload,mid,row,current,data)
        if action != "organize":
            raise ValueError("Choose a history action.")
        for key in ("pinned","archived","protected"):
            if key in data:
                if type(data[key]) is not bool:
                    raise ValueError("Invalid version option.")
                if key == "archived" and data[key] and row is current and not row["archived"]:
                    raise ValueError("The current version cannot be archived here.")
                row[key] = data[key]
        for key,limit in (("name",80),("note",1000)):
            if key in data:
                row[key] = store.clean_text(data[key])[:limit]
        if "tags" in data:
            row["tags"] = list(dict.fromkeys(t.strip()[:36] for t in str(data["tags"]).split(",") if t.strip()))[:12]
        store.save_menu_store(payload)
        return dict(ok=True)
