"""Validate shopping drafts against the locked, account-scoped list snapshot.

Only workspace() commits. Manual additions are separate demand sources, so
a list edit never rewrites a recipe, meal snapshot, or catalog product.
"""
import re
import uuid

from . import shopping_estimates as estimates
from . import shopping_totals as totals
from . import shopping_workspace as workspace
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
    return dict(name=name, section=section, amount=amount, unit=unit,
                quantity=" ".join(filter(None, (amount, unit))), notes=_text(data.get("notes", ""), "notes", 300))


def preview_items(body):
    """Parse without writing. Revalidate every field on save, including edited previews."""
    if "name" in body:
        return dict(match=totals.identity(_text(body["name"], "item")))
    lines = body.get("text")
    if not isinstance(lines, str) or len(lines) > 60000 or len(lines.splitlines()) > LIMIT:
        raise ValueError(f"Paste up to {LIMIT} lines at a time.")
    entries, section = [], DEFAULT_SECTION
    for original in lines.splitlines():
        line = original.strip()
        if not line:
            continue
        if is_section_header(line) and line.strip("= ").strip():
            section = line.strip("= ").strip()
            continue
        name, unit, amount = line, "", ""
        match = NUMBER.match(normalize_fraction_text(line))
        if match:
            amount, name = match.groups()
            words = name.split()
            for length in range(min(3, len(words)-1), 0, -1):
                matched = canonical_unit(" ".join(words[:length]))
                if matched:
                    unit, name = matched["name"], " ".join(words[length:])
                    break
        data = dict(name=name, unit=unit, amount=amount, section=section)
        try:
            if name.startswith(("-", "/", ".")) or (match and name and name[0].isdigit()):
                raise ValueError("Check the amount and item name.")
            data = _entry(data)
        except ValueError as error:
            data["error"] = str(error)
        data["match"] = totals.identity(name)
        entries.append(data)
    return dict(entries=entries)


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
    for source in record["contributions"]:
        keep = []
        for entry in source["items"]:
            if (totals.key(entry["name"]) in names if current else entry["id"] in ids):
                record["checked"].pop(entry["id"], None)
            else:
                keep.append(entry)
        source["items"] = keep
    record["contributions"] = [s for s in record["contributions"] if s["items"]]


def _add(record, items, data, matches):
    entry = _entry(data)
    name = entry["name"]
    duplicate = matches.get(totals.identity(name))
    if duplicate:
        mode = data.get("mode")
        if mode == "separate":
            i = 1
            while totals.identity(entry["name"]) in matches:
                suffix = "extra" if i == 1 else f"extra {i}"
                entry["name"] = f"{name} ({suffix})"
                i += 1
            duplicate = None
        elif mode == "combine":
            entry["name"] = duplicate["name"]
            entry["section"] = duplicate.get("section", entry["section"])
        else:
            raise ValueError(f"{name} is already on this list. Choose Combine or Keep separate.")
    source_id = uuid.uuid4().hex
    entry["id"] = duplicate["ids"][0] if duplicate and duplicate.get("ids") else source_id
    if not duplicate:
        if record["id"] == "current":
            _insert(items, entry)
        matches[totals.identity(entry["name"])] = dict(name=entry["name"], ids=[entry["id"]], section=entry["section"])
    record["checked"].pop(entry["id"], None)
    record["contributions"].append(dict(id=source_id, added_by_user=True, recipe_name="Added by you",
                                        recipe_url="", servings=1, items=[entry]))


def edit_list(doc, record, items, offers, body):
    changes = body.get("changes", [])
    additions = body.get("additions", [])
    if (not isinstance(changes, list) or not isinstance(additions, list) or len(additions) > LIMIT
            or not all(isinstance(c, dict) for c in changes)):
        raise ValueError("Check your list changes.")
    list_id = record["id"]
    current = list_id == "current"
    decisions = doc.setdefault("quantity_decisions", {}).setdefault(list_id, {})
    if body.get("clear") is True:
        if changes or additions or body.get("confirm") != list_id:
            raise ValueError("Confirm the selected list before clearing.")
        record.update(contributions=[], packages={}, checked={}, owned_item_keys=[])
        decisions.clear()
        if current:
            items.clear()
        return
    if not changes and not additions:
        raise ValueError("No changes to save.")
    if changes:
        rows = estimates._rows(list_id, doc)
    else:
        # Additions only need the group names, not a second projection of every recipe.
        groups = (workspace.current_rows(items, list(record.get("packages", {}).values())) if current else
                  totals.saved_groups(workspace.plans._aggregate(record["contributions"]),
                                      record["contributions"], include_amounts=False))
        rows = {estimates.quantity_key(row, list_id): row for row in groups if not row.get("id")}
    packages = set(record.get("packages", {}))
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
        if action == "remove":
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
    matches = {totals.identity(row["name"]): row for row in rows.values()}
    for data in additions:
        _add(record, items, data, matches)
    if current and changes:
        from .recipe_ingredient_service import remove_empty_sections
        items[:] = remove_empty_sections(items)
