"""Validate shopping drafts against the locked, account-scoped list snapshot.

Only workspace() commits. Manual additions are separate demand sources, so
a list edit never rewrites a recipe, meal snapshot, or catalog product.
"""
import re
import uuid

from . import shopping_estimates as estimates
from . import shopping_totals as totals
from . import shopping_workspace as workspace
from . import shopping_sections as sections
from .ingredient_unit_service import canonical_unit, normalize_fraction_text
from .shopping_list_service import is_section_header

DEFAULT_SECTION = "Added by you"
LIMIT = 500
NUMBER = re.compile(r"^(\d+\s+\d+/\d+|\d+/\d+|\d+(?:\.\d+)?|\.\d+)\s*(.*)$")


def _text(value, field, limit=140):
    if not isinstance(value, str) or not value.isprintable() or len(value) > limit:
        raise ValueError(f"Use one line of up to {limit} characters for {field}.")
    return " ".join(value.split())


def _entry(data):
    if not isinstance(data, dict):
        raise ValueError("Check your shopping items.")
    name = _text(data.get("name"), "item")
    section = _text(data.get("section", ""), "section", 60) or DEFAULT_SECTION
    if not name or "===" in name or "===" in section or not any(c.isalpha() for c in name):
        raise ValueError("Enter an item name and check the section.")
    amount = _text(data.get("amount", ""), "amount", 30)
    unit = _text(data.get("unit", ""), "unit", 30)
    if unit and not amount:
        raise ValueError("Enter an amount with the unit.")
    if amount:
        pair = totals._parse(amount, name)
        if not pair or pair[1] or pair[0] > 1000000:
            raise ValueError("Use a positive number, such as 2 or 1 1/2.")
        if unit:
            matched = canonical_unit(unit)
            unit = matched["name"] if matched else ""
            if not unit or not totals._parse(amount + " " + unit, name):
                raise ValueError("Choose a unit from the list.")
        else:
            unit = "each"
    intent = data.get("pantry_intent")
    if intent not in (None, "stock", "extra"):
        raise ValueError("Choose a pantry preference.")
    return dict(name=name, section=section, amount=amount, unit=unit,
                **({"pantry_intent": intent} if intent else {}),
                quantity=" ".join(filter(None, (amount, unit))), notes=_text(data.get("notes", ""), "notes", 300))


def preview_items(body):
    """Parse without writing. Revalidate every field on save, including edited previews."""
    if "name" in body:
        name = _text(body["name"], "item")
        return dict(match=totals.identity(name), suggestion=sections.classify([name])[name], sections=sections.catalog())
    lines = body.get("text")
    if not isinstance(lines, str) or len(lines) > 60000 or len(lines.splitlines()) > LIMIT:
        raise ValueError(f"Paste up to {LIMIT} lines at a time.")
    entries, section, heading = [], DEFAULT_SECTION, 0
    headings = {DEFAULT_SECTION.casefold(): DEFAULT_SECTION}
    for number, original in enumerate(lines.splitlines(), 1):
        line = " ".join(original.split())
        if not line:
            continue
        if line.startswith("=") or line.endswith("==="):
            header = re.fullmatch(r"===\s*([^=]+?)\s*===", line)
            label = header.group(1).strip() if header else ""
            if not label or len(label) > 60 or not label.isprintable():
                entries.append(dict(line=number, name=line, error="Use a section like === PRODUCE === (up to 60 characters)."))
            else:
                section = headings.setdefault(label.casefold(), label)
                heading = number
            continue
        name, unit, amount = line, "", ""
        normalized = normalize_fraction_text(line)
        match = NUMBER.match(normalized)
        if match:
            amount, name = match.groups()
            words = name.split()
            for length in range(min(3, len(words)-1), 0, -1):
                matched = canonical_unit(" ".join(words[:length]))
                if matched:
                    unit, name = matched["name"], " ".join(words[length:])
                    break
            # Keep product names like 7UP and 2% milk. Still accept 250ml milk.
            if not unit and name and not normalized[len(amount)].isspace() and name[0] not in "/.":
                name, amount, match = line, "", None
        data = dict(name=name, unit=unit, amount=amount, section=section)
        try:
            if name.startswith(("-", "/", ".", "=")) or (match and re.match(r"\d+(?:\s|$)", name)):
                raise ValueError("Check the amount and item name.")
            data = _entry(data)
        except ValueError as error:
            data["error"] = str(error)
        data.update(match=totals.identity(name), line=number, heading=heading)
        entries.append(data)
    suggestions = sections.classify(e["name"] for e in entries if not e.get("error"))
    for entry in entries:
        if entry.get("error"):
            continue
        entry["suggestion"] = suggestions[entry["name"]]
        if entry["heading"]:
            entry["placement"] = "manual"
        else:
            entry.update(section=entry["suggestion"]["section"], placement="automatic")
    return dict(entries=entries, sections=sections.catalog())


def _insert(items, row):
    section = row["section"]
    for i, line in enumerate(items):
        if is_section_header(line) and line.strip("= ").casefold() == section.casefold():
            j = i + 1
            while j < len(items) and not is_section_header(items[j]):
                j += 1
            items.insert(j, row["name"])
            return
    items.extend([f"=== {section} ===", row["name"]])


def _drop(record, items, row):
    """Remove just the selected group's native lines and demand references."""
    current = record["id"] == "current"
    names = {totals.key(n) for n in row.get("members", [row["name"]])}
    ids = set(row.get("ids", []))
    if current:
        items[:] = [n for n in items if totals.key(n) not in names]
        record["owned_item_keys"] = [key for key in record.get("owned_item_keys", []) if key not in names]
        edits = record.get("shopping_source_edits", {})
        for uid in list(edits):
            if edits[uid]["member"] in names:
                edits.pop(uid)
    for source in record["contributions"]:
        keep = []
        for entry in source["items"]:
            if (totals.key(entry["name"]) in names if current else entry["id"] in ids):
                record["checked"].pop(entry["id"], None)
            else:
                keep.append(entry)
        source["items"] = keep
    record["contributions"] = [s for s in record["contributions"] if s["items"]]


def _add(record, items, data, matches, suggestions, existing_extras):
    entry = _entry(data)
    sections.place(entry, data, suggestions.get(entry["name"]))
    name = entry["name"]
    duplicate = matches.get(totals.identity(name))
    if duplicate:
        mode = data.get("mode")
        entry["buy_extra"] = True
        if mode == "separate":
            i = 1
            while totals.identity(entry["name"]) in matches:
                suffix = "extra" if i == 1 else f"extra {i}"
                entry["name"] = f"{name} ({suffix})"
                i += 1
            entry.update(display_name=name, extra_number=i-1)
            duplicate = None
        elif mode == "combine":
            entry["name"] = duplicate["name"]
            entry["section"] = duplicate.get("section", entry["section"])
            entry["section_source"] = "combined"
        else:
            raise ValueError(f"{name} is already on this list. Choose Combine or Keep separate.")
    # By item can replace an existing contribution to edit its notes. Keep
    # the display metadata only for identities already known to this list.
    if entry["name"] in existing_extras and not entry.get("display_name"):
        entry.update(existing_extras[entry["name"]])
    source_id = uuid.uuid4().hex
    entry["id"] = duplicate["ids"][0] if duplicate and duplicate.get("ids") else source_id
    if not duplicate:
        if record["id"] == "current":
            _insert(items, entry)
        matches[totals.identity(entry["name"])] = dict(name=entry["name"], ids=[entry["id"]], section=entry["section"])
    record["checked"].pop(entry["id"], None)
    record["contributions"].append(dict(id=source_id, added_by_user=True, recipe_name="Added by you",
                                        recipe_url="", servings=1, items=[entry]))


def _standalone(record, row, sources):
    """Resolve only an unadjusted, single manual contribution in this locked list."""
    parts = row.get("sources", [])
    if len(parts) != 1 or row.get("calculated") or row.get("mixed") or row.get("checked"):
        return None
    addition = parts[0].get("addition") or {}
    source = sources.get(addition.get("source"))
    if not source or not source.get("added_by_user") or len(source["items"]) != 1:
        return None
    item = source["items"][0]
    if (item.get("notes") or item["name"] != row["name"] or item["id"] != addition.get("id")
            or record.get("checked", {}).get(item["id"]) or len(row.get("members", [])) > 1
            or len(row.get("ids", [])) > 1):
        return None
    return item


def _edit_manual(record, items, row, change, sources):
    item = _standalone(record, row, sources)
    if not item or change.get("source") != row["sources"][0]["addition"]["source"]:
        raise ValueError("Edit linked, checked or adjusted items individually.")
    if change["kind"] == "manual_remove":
        _drop(record, items, row)
        return
    updated = _entry(change.get("item"))
    if updated["name"] != item["name"] or updated["notes"]:
        raise ValueError("Check the manual item name and notes.")
    placement = record.get("section_placements", {})
    previous = row.get("section") or placement.get(change["id"], item["section"])
    if updated["section"] != previous:
        updated["section_source"] = "manual"
        record.get("section_modes", {}).pop(change["id"], None)
        placement.pop(change["id"], None)
    if record["id"] == "current" and updated["section"] != previous:
        items.remove(item["name"])
        _insert(items, updated)
    item.update(updated)
    row["section"] = updated["section"]


def _reorder(record, items, order):
    """Permute manual entries within their sections, leaving other slots alone."""
    if not isinstance(order, list) or len(order) > LIMIT or not all(isinstance(s, str) for s in order):
        raise ValueError("Check the item order.")
    rank = {name: i for i, name in enumerate(order)}
    if len(rank) != len(order):
        raise ValueError("Resolve duplicates before reordering.")
    positions = {}
    if record["id"] == "current":
        section = ""
        for i, name in enumerate(items):
            if is_section_header(name):
                section = name.casefold()
            elif name in rank:
                positions.setdefault(section, []).append(i)
        for indices in positions.values():
            ordered = sorted((items[i] for i in indices), key=rank.get)
            for i, name in zip(indices, ordered):
                items[i] = name
    else:
        sources = record["contributions"]
        for i, source in enumerate(sources):
            if source.get("added_by_user") and source["items"][0]["name"] in rank:
                source["manual_order"] = True
                positions.setdefault(source["items"][0]["section"].casefold(), []).append(i)
        for indices in positions.values():
            ordered = sorted((sources[i] for i in indices), key=lambda s: rank[s["items"][0]["name"]])
            for i, source in zip(indices, ordered):
                sources[i] = source


def edit_list(doc, record, items, offers, body):
    changes = body.get("changes", [])
    additions = body.get("additions", [])
    order = body.get("manual_order")
    if (not isinstance(changes, list) or not isinstance(additions, list) or len(additions) > LIMIT
            or not all(isinstance(c, dict) for c in changes)):
        raise ValueError("Check your list changes.")
    freehand = body.get("freehand", False)
    if not isinstance(freehand, bool):
        raise ValueError("Choose a valid editing mode.")
    if freehand:
        # Structured operations such as clearing, setting a total or dropping a
        # source never belong to a text edit, even with a valid row version.
        if body.get("clear") or any(c.get("kind") not in ("manual", "manual_remove") for c in changes):
            raise ValueError("Use By item to change protected items.")
        for addition in additions:
            if (not isinstance(addition, dict) or addition.get("notes")
                    or addition.get("mode") not in (None, "combine", "separate")):
                raise ValueError("Review the manual addition and its duplicate action.")
    list_id = record["id"]
    current = list_id == "current"
    if "section_moves" in body:
        if freehand or additions or changes or order or body.get("clear"):
            raise ValueError("Apply section moves separately.")
        return sections.apply(record, items, body["section_moves"])
    decisions = doc.setdefault("quantity_decisions", {}).setdefault(list_id, {})
    if body.get("clear") is True:
        if changes or additions or order or body.get("confirm") != list_id:
            raise ValueError("Confirm the selected list before clearing.")
        record.update(contributions=[], packages={}, checked={}, owned_item_keys=[])
        for field in ("section_placements", "preferred_stores", "price_picks", "shopping_source_edits", "source_checks",
                      "recipe_originals"):
            record.pop(field, None)
        record.pop("section_modes", None)
        decisions.clear()
        if current:
            items.clear()
        return
    if not changes and not additions and not order:
        raise ValueError("No changes to save.")
    combining = freehand and any(isinstance(a, dict) and a.get("mode") == "combine" for a in additions)
    if changes or order or combining:
        rows = estimates._rows(list_id, doc)
        if any(c.get("kind") == "manual" for c in changes):
            sections.decorate(list(rows.values()), record)
    else:
        # Additions only need the group names, not a second projection of every recipe.
        groups = (workspace.current_rows(items, list(record.get("packages", {}).values())) if current else
                  totals.saved_groups(workspace.plans._aggregate(record["contributions"]),
                                      record["contributions"], include_amounts=False))
        rows = {estimates.quantity_key(row, list_id): row for row in groups if not row.get("id")}
    packages = set(record.get("packages", {}))
    source_by_id = {s["id"]: s for s in record["contributions"]}
    existing_extras = sections.extra_labels(record, (r["name"] for r in rows.values())) if changes else {}
    seen = set()
    for change in changes:
        uid, action = change.get("id"), change.get("kind")
        if not isinstance(uid, str) or uid in seen:
            raise ValueError("Check the edited rows.")
        seen.add(uid)
        if uid in packages:
            if action not in ("remove", "package"):
                raise ValueError("Choose the package count.")
            workspace.update_package(record, items, offers, dict(offer=uid,
                                     quantity=0 if action == "remove" else change.get("quantity")))
            continue
        row = rows.get(uid)
        if not row or row["quantity_version"] != change.get("version"):
            raise workspace.Changed("Shopping quantities changed. Reopen the list to check the new totals.")
        if action in ("manual", "manual_remove"):
            _edit_manual(record, items, row, change, source_by_id)
            if action == "manual_remove":
                decisions.pop(uid, None)
                del rows[uid]
        elif action == "remove":
            _drop(record, items, row)
            decisions.pop(uid, None)
            del rows[uid]
        elif action == "restore":
            decisions.pop(uid, None)
        elif action == "total":
            primary = estimates._manual(row, change.get("entry"))
            decisions[uid] = dict(primary=primary, basis=row["_basis"])
        elif action == "remove_additions":
            sources = change.get("sources")
            attached = {s["addition"]["source"] for s in row["sources"] if s.get("addition")}
            if (not isinstance(sources, list) or not sources or
                    any(not isinstance(s, str) or s not in attached for s in sources)):
                raise ValueError("Choose manual additions on this item.")
            if len(set(sources)) == len(row["sources"]):
                _drop(record, items, row)
                del rows[uid]
            else:
                record["contributions"] = [s for s in record["contributions"] if s["id"] not in sources]
            decisions.pop(uid, None)
        else:
            raise ValueError("Unknown shopping edit.")
    for uid in seen - rows.keys():
        record.get("section_placements", {}).pop(uid, None)
        record.get("section_modes", {}).pop(uid, None)
        record.get("preferred_stores", {}).pop(uid, None)
    # A removed recipe may have been the only remaining evidence for an
    # old generated key. Retain its label on the surviving manual record.
    if existing_extras:
        for source in record["contributions"]:
            if source.get("added_by_user"):
                for item in source["items"]:
                    if item["name"] in existing_extras:
                        item.update(existing_extras[item["name"]])
    matches = {totals.identity(row["name"]): row for row in rows.values()}
    if order:
        editable = {r["name"] for r in rows.values() if _standalone(record, r, source_by_id)}
        editable.update(a.get("name") for a in additions if isinstance(a, dict) and
                        isinstance(a.get("name"), str) and not a.get("notes") and not a.get("mode"))
        if not isinstance(order, list) or any(not isinstance(n, str) or n not in editable for n in order):
            raise ValueError("Only standalone manual items can be reordered.")
    if freehand and not (rows or additions or record.get("packages")):
        raise ValueError("Use Clear this list to remove everything.")
    protected = {totals.identity(r["name"]) for r in rows.values()
                 if not _standalone(record, r, source_by_id)} if combining else set()
    package_names = {totals.identity(p["name"]) for p in record.get("packages", {}).values()}
    suggestions = sections.classify(_text(data.get("name"), "item") for data in additions
                                    if isinstance(data, dict) and sections.automatic(data))
    for data in additions:
        if freehand:
            name = totals.identity(_text(data.get("name"), "item"))
            if name in package_names and data.get("mode") != "separate":
                raise ValueError("Choose Keep separate to add a manual item beside a package.")
            if data.get("mode") == "combine" and name in protected:
                raise ValueError("Use By item to change protected quantities.")
        _add(record, items, data, matches, suggestions, existing_extras)
        if not current and body.get("freehand"):
            record["contributions"][-1]["manual_order"] = True
    if order:
        _reorder(record, items, order)
    if current and changes:
        from .recipe_ingredient_service import remove_empty_sections
        items[:] = remove_empty_sections(items)
