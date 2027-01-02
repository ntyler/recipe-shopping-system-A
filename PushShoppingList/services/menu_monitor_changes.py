"""Compare public dish facts to the current saved copy and publish explicit choices only."""
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal

from . import cookbook_service as books, menu_comparison_service as compare
from . import menu_service_hours as hours, menu_store_service as store, menu_version_service as history
from .menu_merge_service import _inherit_links

PRICES = {"increase", "decrease", "price"}
GROUPS = ("added", "removed", "prices", "hours", "details", "issues")


def detail_for(key, payload):
    if key.startswith("menu:"):
        detail = store.get_menu(key[5:], payload)
        if detail and detail["menu"]["id"]==key[5:]:
            return detail
    elif key.startswith("cookbook:"):
        from .menu_library_service import _library_sources, cookbook_restaurant_source
        book = books.find_cookbook(books.cookbook_card_catalog(), key[9:])
        if book and key in (rows := _library_sources(payload, {book["id"]:book})):
            menu, sections = hours.cookbook_source(book, rows[key][2])
            menu.update(cookbook_id=book["id"], cookbook_name=book["name"])
            return dict(menu=menu, sections=sections, restaurant=cookbook_restaurant_source(book,payload))
    raise LookupError("This menu is no longer in your library.")


def _meal_groups(menu, sections):
    out = defaultdict(list)
    for row in hours.detect(menu, sections):
        if row["start"] or row["end"]:
            out[row["label"]].append(row)
    return out


def _ranges(rows):
    return sorted((tuple(row["days"]), row["start"], row["end"]) for row in rows)


def _label(rows):
    def days(values):
        return ("Daily" if len(values)==7 else "Weekdays" if list(values)==list(range(5))
                else "Weekends" if list(values)==[5,6] else ", ".join(hours.WEEKDAYS[d][:3].title() for d in values))
    return " / ".join(f"{days(d)} {a or '?'} – {b or '?'}" for d, a, b in _ranges(rows))


def _service_changes(detail, page):
    old = _meal_groups(detail["menu"], detail["sections"])
    new = _meal_groups(dict(id="website",service_evidence=page["evidence"]),page["sections"])
    result = []
    for label, rows in new.items():
        if _ranges(rows) == _ranges(old[label]):
            continue
        evidence = [row["evidence"] for row in rows]
        result.append(dict(name=label, kind="hours", before=_label(old[label]), after=_label(rows),
                           rows=[None,None], evidence=evidence, confidence=min(
                               (r["confidence"] for r in rows), key=["low","medium","high"].index)))
    return result, sorted(set(old)-set(new))


def _category(name):
    # Heading changes like "Lunch (11am–3pm)" belong to service hours.
    if hours.MEAL.search(name) and hours.SPAN.search(name):
        return hours.SPAN.sub("", name).strip(" ()·:-–")
    return name


def _price_summary(left, right):
    totals = defaultdict(lambda:[0,Decimal(0),Decimal(0)])
    for i,(j,review) in compare._pairs(left,right)[0].items():
        a,b = (compare._AMOUNT.fullmatch(v) for v in (left[i]["price"], right[j]["price"]))
        if review or not a or not b or (a[1] and b[1] and a[1]!=b[1]):
            continue
        total = totals[a[1] or b[1]]
        total[0] += 1
        total[1] += Decimal(a[2].replace(",",""))
        total[2] += Decimal(b[2].replace(",",""))
    return [dict(count=n, currency=unit, before=f"{a:.2f}",after=f"{b:.2f}",
                 percent=f"{(b-a)*100/a:+.1f}%" if a else "") for unit,(n,a,b) in totals.items()]


def difference(detail, page):
    left, right = compare.dishes(detail), compare.dishes(page)
    for row in left+right:
        row.update(code="",recipe="",estimate=False,spicy=False)
        row["group"] = compare.fold(_category(row["category"]))
    changes, missing_hours = _service_changes(detail,page)
    warnings = []
    if missing_hours:
        warnings.append("Could not verify " + ", ".join(missing_hours) + " hours. Saved hours will stay in place.")
    rows = compare.content_changes(left,right,(),())
    missing = sum(c["kind"] == "removed" for c in rows)
    partial = bool(missing and (missing*3 > len(left) or len(right)*3 < len(left)*2))
    if partial:
        warnings.append(f"Could not verify {missing} dishes. This may be a partial page. Removals are blocked.")
    groups = {r["group"] for r in right}
    absent = set()
    for c in rows:
        kind = c["kind"]
        i,j = c["rows"]
        if kind in ("description","price") and not c["after"]:
            continue
        if kind == "category" and (right[j]["group"] in ("menu",left[i]["group"])):
            continue
        if kind == "removed" and (partial or left[i]["group"] not in groups):
            if not partial:
                absent.add(left[i]["category"])
            continue
        if kind == "review":
            c["confidence"] = "low"
        elif kind == "removed" or page["method"].endswith("text"):
            c["confidence"] = "medium"
        changes.append(c)
    if absent:
        warnings.append("Missing categories kept until verified · " + ", ".join(sorted(absent))[:200])
    occurrences = defaultdict(int)
    for c in changes:
        kind = c["kind"]
        c["group"] = "prices" if kind in PRICES else kind if kind in GROUPS else "details"
        c.setdefault("confidence","high")
        if kind in ("added","removed"):
            row = left[c["rows"][0]] if kind=="removed" else right[c["rows"][1]]
            c["before" if kind=="removed" else "after"] = " · ".join(filter(None,[row["category"],row["price"],row["description"]]))
        identity = history._digest([kind,c["name"],c.get("categories"),c["before"],c["after"]])[:24]
        occurrences[identity] += 1
        c["id"] = identity + "-" + str(occurrences[identity])
    return changes, warnings, _price_summary(left,right)


def _merged(detail, page, changes):
    sections = deepcopy(detail["sections"])
    items = [(s, row) for s in sections for row in s["items"]]
    online = [(s, row) for s in page["sections"] for row in s["items"]]
    overrides = dict(detail["menu"].get("website_hours") or {})

    def place(name, row):
        section = next((s for s in sections if _category(s["section_name"]) == _category(name)),None)
        if not section:
            section = dict(section_name=name,items=[])
            sections.append(section)
        section["items"].append(row)

    for c in changes:
        i,j = c["rows"]
        kind = c["kind"]
        if kind == "hours":
            overrides[c["name"]] = [dict(r,source="Website") for r in c["evidence"]]
            continue
        if i is not None:
            original, row = items[i]
        if j is not None:
            group, fresh = online[j]
        if kind == "added":
            place(group["section_name"], store.normalize_item(fresh,group["section_name"],0))
        elif kind == "removed":
            original["items"].remove(row)
        elif kind == "category":
            original["items"].remove(row)
            place(group["section_name"], row)
        elif kind in PRICES:
            row["menu_price"] = fresh["menu_price"]
        elif kind == "description":
            row["menu_description"] = fresh["menu_description"]
        elif kind == "renamed":
            row["item_name"] = fresh["item_name"]
        elif kind == "review":
            for k in ("item_name","menu_description","menu_price"):
                if fresh.get(k):
                    row[k] = fresh[k]
    sections = [s for s in sections if s["items"]]
    if not sections:
        raise ValueError("Keep at least one dish in the menu.")
    return sections, overrides


def publish(key, payload, detail, page, changes, selected, copy, title):
    menu = detail["menu"]
    legacy = key.startswith("cookbook:")
    if not copy and (legacy or menu.get("studio")):
        raise ValueError("Save a separate menu to keep the original design or cookbook intact.")
    chosen = [c for c in changes if c["id"] in selected]
    sections, overrides = _merged(detail,page,chosen)
    base = None if legacy else history.capture(payload, menu["id"])
    now = store.utc_now_iso()
    if copy:
        target = dict(id=store.new_id("menu"), created_at=now, is_public=False, source_type="imported_menu",
                      source_input_type="menu_url", source_url=page["url"], source_name=page["url"],
                      menu_title=menu.get("menu_title") or "Restaurant menu",version_name=title or "Website update",
                      restaurant_id=menu.get("restaurant_id",""), cookbook_id=menu.get("cookbook_id",""),
                      cookbook_name=menu.get("cookbook_name",""), service_evidence=menu.get("service_evidence", []))
        payload["menus"].append(target)
    else:
        target = store.find_menu(payload,menu["id"])
    mid = target["id"]
    target.update(updated_at=now,revision=store.new_id("rev"),website_hours=overrides)
    # Preserve recipe identities, locally edited fields and dish photography.
    for field in ("sections","items"):
        payload[field] = [r for r in payload[field] if r.get("menu_id") != mid]
    common = dict(menu_id=mid,restaurant_id=target.get("restaurant_id",""),cookbook_id=target.get("cookbook_id",""))
    for n,section in enumerate(sections,1):
        sid = (not copy and section.get("id")) or store.new_id("section")
        fields = {k:v for k,v in section.items() if k!="items"}
        payload["sections"].append(dict(fields,**common,id=sid,display_order=n))
        for order,row in enumerate(section["items"],1):
            itemid = (not copy and row.get("id")) or store.new_id("item")
            payload["items"].append(dict(row,**common,id=itemid,menu_section_id=sid,
                                         menu_section=section["section_name"],display_order=order))
    target.update(section_count=len(sections),item_count=sum(len(s["items"]) for s in sections))
    decisions = [dict(history._summary(c),applied=c["id"] in selected) for c in changes]
    entry = history.capture(payload,mid,"website",base=base, decisions=decisions)
    if entry is base:
        raise ValueError("Those changes are already saved. Refresh your review.")
    entry["changes"].extend(history._summary(c) for c in chosen if c["kind"]=="hours")
    entry["note"] = "Reviewed website update · " + page["url"]
    if copy:
        catalog = books.load_cookbooks()
        changed = _inherit_links(deepcopy(catalog) if legacy else catalog,menu["id"],mid)
        if legacy:
            for book in changed["cookbooks"]:
                if book.get("linked_menu_overrides",{}).get(key):
                    book["linked_menu_overrides"]["menu:"+mid] = True
        if changed != catalog:
            books.save_cookbooks(changed)
    try:
        store.save_menu_store(payload)
    except Exception:
        if copy and changed != catalog:
            books.save_cookbooks(catalog)
        raise
    return dict(id="menu:"+mid, hours=any(c["kind"]=="hours" for c in chosen), copy=copy)
