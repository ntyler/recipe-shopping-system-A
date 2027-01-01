"""Apply selected comparison entries to a private draft and publish only on explicit save."""
from collections import Counter
from copy import deepcopy

from . import cookbook_service as books
from . import menu_comparison_service as diff
from . import menu_store_service as store
from . import menu_studio_service as studio
from .file_lock_service import workspace_write_lock
from .menu_thumbnail_service import preview_version


class StaleComparison(ValueError):
    pass


def _draft(detail):
    if detail["menu"].get("studio"):
        return deepcopy(studio.saved_draft(detail))
    # A PDF-backed import has structured dishes but no editable print design.
    restaurant = detail.get("restaurant", {}).get("restaurant_name") or detail["menu"].get("menu_title")
    doc = dict(mode="recreate", restaurant=restaurant, title=detail["menu"].get("menu_subtitle") or "Menu",
               theme="parchment", sectionDetails=[], brand={})
    return studio.saved_draft(dict(detail, menu=dict(studio=doc)))


def _metadata(change, source, target):
    label = change["name"]
    if change["categories"]:
        name = change["categories"][0]
        if not any(row["section"] == name for row in target["dishes"]):
            raise ValueError(f"Include a dish in {name} to apply its section details.")
        def section(doc):
            return next((s for s in doc["sectionDetails"] if s["name"] == name), None)
        entry = section(target)
        if not entry:
            entry = dict(name=name)
            target["sectionDetails"].append(entry)
        key = "note" if change["kind"] == "details" else "image"
        entry[key] = (section(source) or {}).get(key, "")
    elif change["kind"] == "details":
        target[label.lower()] = source.get(label.lower(), "")
    elif label == "Page size":
        for key in ("width", "height", "unit"):
            target[key] = source.get(key)
    elif label in diff.STYLE_FIELDS:
        key = diff.STYLE_FIELDS[label]
        target[key] = source.get(key)
    else:
        art = label in ("Logo", "Banner")
        key = label.lower() if art else diff.BRAND_FIELDS[label]
        brand = target.setdefault("brand", {})
        original = source.get("brand", {}) if source.get("theme") == "source" else {}
        if original.get(key) is not None:
            brand[key] = original[key]
        else:
            brand.pop(key, None)
        if art:
            brand["show" + label] = original.get("show" + label, True)


def _check_duplicates(before, after):
    def identities(rows):
        for row in rows:
            section = diff.fold(row["section"])
            yield "name", section, diff.fold(row["name"]) or row["name"]
            if row.get("recipe"):
                yield "recipe", section, row["recipe"]
    prior = Counter(identities(before))
    seen = Counter()
    for row in after:
        for identity in identities([row]):
            seen[identity] += 1
            if seen[identity] > max(1, prior[identity]):
                raise ValueError(f'{row["name"]} would be duplicated in {row["section"]}. Check your selection.')


def apply_changes(details, source_index, selected):
    """Use original row indices throughout. Reorder moved dishes only after all field edits."""
    target_index = 1 - source_index
    source, target = _draft(details[source_index]), _draft(details[target_index])
    rows = target["dishes"]
    before = deepcopy(rows)
    moved, deleted, metadata, review = {}, set(), [], []
    for change in selected:
        if "rows" not in change:
            metadata.append(change)
            continue
        i, j = change["rows"][source_index], change["rows"][target_index]
        if i is None:
            deleted.add(j)
            continue
        src = source["dishes"][i]
        if j is None:
            moved[i] = dict(src, breakBefore=False)
            continue
        row = rows[j]
        kind = change["kind"]
        if kind == "review":
            review.append(change["name"])
        if kind in ("price", "increase", "decrease", "review"):
            row.update(price=src["price"], origin=src["origin"])
        if kind == "estimate" and row["price"]:
            row["origin"] = src["origin"] or "manual"
        for key, field in (("renamed", "name"), ("description", "description"), ("category", "section"),
                           ("code", "code"), ("spicy", "spicy")):
            if kind in (key, "review"):
                row[field] = src[field]
        if row["section"] != before[j]["section"]:
            moved[i] = row
            row["breakBefore"] = False

    remaining = [row for j, row in enumerate(rows)
                 if j not in deleted and row["section"] == before[j]["section"]]
    for i in sorted(moved):
        row = moved[i]
        end = max((pos + 1 for pos, r in enumerate(remaining) if r["section"] == row["section"]),
                  default=len(remaining))
        remaining.insert(end, row)
    target["dishes"] = remaining
    _check_duplicates(before, remaining)
    if any(not row["recipe"] for row in remaining):
        target["mode"] = "recreate"
    for change in metadata:
        _metadata(change, source, target)
    if target["theme"] != "source" and source["theme"] == "source" and any(
            c["name"] in (*diff.BRAND_FIELDS, "Logo", "Banner") for c in metadata):
        raise ValueError("Include the Original design theme to display the selected branding.")
    return target, [before[j]["name"] for j in sorted(deleted)], review


def _inherit_links(catalog, original, created):
    """Keep explicit links, deliberate unlinks and secondary cookbook associations."""
    updated = []
    old, new = "menu:" + original, "menu:" + created
    for book in catalog["cookbooks"]:
        links = book.get("linked_menu_overrides", {})
        if old in links or book.get("menu_link") == old:
            book = dict(book, linked_menu_overrides={**links, new: links.get(old, True)})
        updated.append(book)
    return dict(catalog, cookbooks=updated)


def _backup(payload, destination):
    # Clone saved fields directly, including recipe links missing from today's catalog.
    # PDF history and imported source identities continue to belong to the original.
    now = store.utc_now_iso()
    mid = store.new_id("menu")
    menu = dict(destination["menu"], id=mid, created_at=now, updated_at=now, revision=store.new_id("rev"))
    payload["menus"].append(menu)
    for section in destination["sections"]:
        sid = store.new_id("section")
        values = {k:v for k,v in section.items() if k != "items"}
        payload["sections"].append(dict(values, id=sid, menu_id=mid))
        for item in section["items"]:
            payload["items"].append(dict(item, id=store.new_id("item"), menu_id=mid, menu_section_id=sid))
    return mid


def _publish(payload, catalog, book, recipes, destination, draft, action, name, *, base, source, decisions, activation):
    from .menu_version_service import capture
    menu = destination["menu"]
    mid = menu.get("history_owner") or menu["id"]
    is_update = action == "update"
    restaurant = menu.get("restaurant_id", "")
    if is_update:
        if menu.get("history_owner"):
            raise ValueError("A historical snapshot cannot be overwritten. Save a new version instead.")
        if not menu.get("studio"):
            raise ValueError("Imported menus can only be saved as a new Studio version.")
        backup = _backup(payload, destination)
        name = "Backup · " + (menu.get("version_name") or menu["menu_title"])[:43] + " · " + store.utc_now_iso()
    result = studio.write_draft(payload, book, recipes, draft, mid if is_update else "",
                                menu.get("revision"), restaurant_id=restaurant)
    created = backup if is_update else result["id"]
    store.find_menu(payload, created)["version_name"] = name
    if is_update:
        capture(payload, created, "backup", base=base)
    entry = capture(payload, result["id"], "merge", base=base, source=source, decisions=decisions)
    changed = _inherit_links(catalog, mid, created)
    if activation:
        from .active_menu_service import activate_merge
        changed = deepcopy(changed)
        activate_merge(changed,activation,entry)
        result["activated"] = activation["book"]
    if changed != catalog:
        books.save_cookbooks(changed)
    try:
        store.save_menu_store(payload)
    except Exception:
        if changed != catalog:
            books.save_cookbooks(catalog)
        raise
    return dict(result, cookbook=book["id"], versionName=menu.get("version_name") if is_update else name,
                backup=created if is_update else None, backupName=name if is_update else None)


def merge(left_id, data):
    action = data.get("action")
    if action not in ("preview", "copy", "update", "studio-copy") or data.get("source") not in ("left", "right"):
        raise ValueError("Choose a merge direction and save option.")
    source = int(data["source"] == "right")
    ids = data.get("selected")
    if not isinstance(ids, list) or not ids or not all(type(n) is int and n >= 0 for n in ids) or len(set(ids)) != len(ids):
        raise ValueError("Select one or more changes.")
    with workspace_write_lock("restaurant-sources"), store.MENU_STORE_LOCK, books.COOKBOOKS_LOCK:
        payload = store.load_menu_store()
        from . import menu_version_service as versions
        details = [versions.resolve(payload, mid) for mid in (left_id, data.get("other"))]
        if not all(details):
            raise LookupError("One of these menus is no longer available.")
        left, right = (d["menu"] for d in details)
        if left["id"] == right["id"]:
            raise ValueError("Choose two different versions.")
        if left.get("restaurant_id") and right.get("restaurant_id"):
            related = left["restaurant_id"] == right["restaurant_id"]
        else:
            related = left.get("cookbook_id") and left["cookbook_id"] == right.get("cookbook_id")
        if not related:
            raise ValueError("Choose two versions from the same restaurant.")
        if (data.get("snapshot") != diff.snapshot(*details) or
                data.get("versions") != [preview_version(d["menu"], d["pdf_logs"]) for d in details]):
            raise StaleComparison("A menu changed. Reopen the comparison and review your selections.")
        changes = diff.change_set(*details)
        if max(ids) >= len(changes):
            raise ValueError("Check the selected changes.")
        selected = [changes[n] for n in sorted(ids)]
        destination = details[1-source]
        menu = destination["menu"]
        catalog = books.load_cookbooks()
        book = books.find_cookbook(catalog, menu.get("cookbook_id"))
        if not book:
            raise ValueError("The destination needs a cookbook to save a Studio menu.")
        recipes = studio.catalog(book)
        draft, removals, reviews = apply_changes(details, source, selected)
        draft = studio.validate(draft, recipes)
        from .active_menu_service import merge_choice
        target = books.find_cookbook(catalog, data.get("activationBook")) if data.get("activationBook") else book
        if action == "preview":
            return dict(draft=draft, removals=removals, reviews=reviews, cookbook=book["id"],
                        activation=merge_choice(payload,target))
        activation = None
        if data.get("activationToken"):
            activation = merge_choice(payload,target)
            if not activation or data["activationToken"] != activation["token"]:
                raise StaleComparison("The active menu changed. Review the merge again before activating it.")
        if removals and data.get("confirmRemovals") is not True:
            raise ValueError("Confirm the dishes to remove.")
        if reviews and data.get("confirmMatches") is not True:
            raise ValueError("Review and confirm the uncertain matches.")
        if action == "update" and data.get("confirmUpdate") is not True:
            raise ValueError("Confirm updating this version.")
        if action == "studio-copy":
            draft = studio.validate(data.get("draft"), recipes)
        name = studio.clean(data.get("name"), 80) or "Merged menu"
        base = versions.reference(payload, menu["id"])
        origin = versions.reference(payload, details[source]["menu"]["id"])
        decisions = []
        accepted = set(ids)
        for change in changes:
            before, after, kind = change["before"], change["after"], change["kind"]
            if source == 0:
                before, after = after, before
                kind = {"added":"removed", "removed":"added", "increase":"decrease",
                        "decrease":"increase"}.get(kind,kind)
            decisions.append(dict(name=change["name"], before=before, after=after, kind=kind,
                                  applied=change["id"] in accepted))
        return _publish(payload, catalog, book, recipes, destination, draft, action, name,
                        base=base, source=origin, decisions=decisions,activation=activation)
