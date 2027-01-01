"""Versioned shopping-only edits for one row in Review quantities."""
from collections import defaultdict
from copy import deepcopy

from flask import g

from . import history_workspaces as history, meal_plan_shopping_service as plans
from . import shopping_estimates as estimates, shopping_selection as selection
from . import shopping_totals as totals, shopping_workspace as workspace
from .recipe_ingredient_service import remove_empty_sections


def _edit_components(entry, changes):
    """A planned recipe can contribute multiple measures to one purchase."""
    parts = entry["quantity_parts"]
    entry.setdefault("original_quantity_parts", deepcopy(parts))
    for index, value in sorted(changes.items(), reverse=True):
        if value is None:
            del parts[index]
        else:
            number, unit = totals._parse(value, entry["name"])
            parts[index].update(value=totals.format_fraction(number), unit=unit,
                                quantity=value, amount_unspecified=False)
    entry.update(quantity=plans._quantity_sum([p["quantity"] for p in parts if p.get("quantity")]),
                 amount_unspecified=any(not p.get("value", p.get("quantity")) for p in parts))


def _stage(row, raw, record, body, doc, after, rows, inputs):
    lines = list(totals.source_lines(row["name"], raw))
    if len(lines) != len(row["sources"]) or not lines:
        raise workspace.Changed(estimates.STALE)
    edits = body.get("edits")
    skip = None
    if "skip_optional" in body:
        index = body["skip_optional"]
        if record["id"] != "current" or type(index) is not int or not 0 <= index < len(lines):
            raise ValueError("Choose an optional recipe ingredient.")
        native, _, source = lines[index]
        if (not source.get("optional") or not source.get("url") or not source.get("editor")
                or source.get("meal_plan_source_id") or raw[native].get("parts")):
            raise workspace.Changed(estimates.STALE)
        skip = source
        edits = [dict(index=index, exclude=True)]
    elif body.get("remove") is True:
        edits = [dict(index=i, exclude=True) for i in range(len(lines))]
    if not isinstance(edits, list) or not edits or len(edits) > len(lines):
        raise ValueError("Choose an amount to change.")
    changes = defaultdict(dict)
    removed = []
    # Clients identify a line only within an exact, version-checked projection.
    # Resolve native shopping IDs here, never from a recipe title or a subtotal.
    for edit in edits:
        index = edit.get("index") if isinstance(edit, dict) else None
        if type(index) is not int or not 0 <= index < len(lines):
            raise ValueError("Choose a valid ingredient source.")
        native, component, _ = lines[index]
        if component in changes[native]:
            raise ValueError("Choose each source only once.")
        value = None
        if edit.get("exclude") is not True:
            text = edit.get("entry")
            pair = totals._parse(text, row["name"]) if isinstance(text, str) and len(text) <= 60 else None
            if not pair or not pair[1] or pair[0] <= 0 or pair[0] > 1000000:
                raise ValueError("Enter a positive amount and a unit, such as 1/2 cup or 2 each.")
            value = f"{totals.format_fraction(pair[0])} {pair[1]}"
        changes[native][component] = value

    for native, updates in changes.items():
        source = raw[native]
        part, = selection._parts(row, [source], record)
        count = len(source.get("parts") or [source])
        if len(updates) == count and all(v is None for v in updates.values()):
            removed.append(part["id"])
        elif source.get("parts"):
            _, entry = selection._source(record, part)
            if not entry or entry.get("quantity_parts") != source["parts"]:
                raise workspace.Changed(estimates.STALE)
            _edit_components(entry, updates)
        else:
            selection._set_quantity(record, part, row, updates[0], {}, after["items"])

    if removed:
        # Reuse native removal so shared items, checkmarks, and section/price
        # assignments have the same lifetime as in multi-select.
        targets, groups = {}, []
        for member in rows.values():
            parts = list(selection._parts(member, inputs[id(member)], record))
            groups.append(dict(parts=parts))
            for part in parts:
                if part["id"] in targets:
                    raise workspace.Changed(estimates.STALE)
                targets[part["id"]] = member
        selection._apply(dict(operation="remove", ids=removed), dict(groups=groups),
                         targets, {}, record, doc, after)
        if skip:
            from .recipe_url_service import normalize_recipe_url_key
            recipe = normalize_recipe_url_key(skip["url"])
            requirement = skip["editor"]["requirement"]
            member = totals.key(skip.get("item_key") or row["name"])
            exclusions = record.setdefault("shopping_source_edits", {})
            exclusions.pop(removed[0], None)
            exclusions[selection.optional_key(recipe, member, requirement)] = dict(
                recipe=recipe, member=member, name=row["name"], optional_requirement=requirement, removed=True)
    doc.get("quantity_decisions", {}).get(record["id"], {}).pop(row["quantity_id"], None)
    return any(v is None for updates in changes.values() for v in updates.values())


def _replacement(row, body, rows, items):
    """Only rename a standalone stray list entry. Never relabel linked demand."""
    hint = row.get("review_hint", {})
    raw = body.get("replacement")
    if not hint.get("can_replace") or not isinstance(raw, str):
        raise ValueError("Only unlinked cleanup items can be renamed here.")
    value = " ".join(raw.split())
    if (not value or len(value) > 100 or not any(c.isalpha() for c in value)
            or any(c in value for c in "<>=/\\:") or estimates.rules.label_issue(value)):
        raise ValueError("Enter a single ingredient name, without amounts or alternatives.")
    if any(totals.identity(value) == totals.identity(name)
           for other in rows.values() for name in other.get("members", [other["name"]])):
        raise ValueError("This ingredient is already on the list. Review that entry before removing this one.")
    positions = [i for i, n in enumerate(items) if totals.key(n) == totals.key(row["name"])]
    if len(positions) != 1:
        raise workspace.Changed(estimates.STALE)
    return positions[0], value


def save(list_id, body):
    item = body.get("id")
    if not isinstance(item, str):
        raise ValueError("Choose a shopping item.")
    with history.lock("shopping"):
        before = history.read("shopping")
        after = deepcopy(before)
        doc = history._unproject(after["plans"])
        inputs = {}
        rows = estimates._rows(list_id, doc, inputs=inputs)
        row = rows.get(item)
        if not row or row["quantity_version"] != body.get("version"):
            raise workspace.Changed(estimates.STALE)
        record = next((r for r in doc["lists"] if r["id"] == list_id), None)
        if not record:
            record = dict(id=list_id, name="Current shopping list", checked={}, contributions=[])
            doc["lists"].append(record)
        rename = "replacement" in body
        if rename:
            index, value = _replacement(row, body, rows, after["items"])
            body = {"remove": True}
        removed = _stage(row, inputs[id(row)], record, body, doc, after, rows, inputs)
        if rename:
            after["items"].insert(index, value)
        if list_id == "current" and removed:
            after["items"] = remove_empty_sections(after["items"])
        after["plans"] = history._project(doc)
        label = "Remove from list" if body.get("remove") is True else "Exclude contribution" if removed else "Edit shopping quantities"
        if rename:
            label = "Correct shopping item"
        elif "skip_optional" in body:
            label = "Skip optional ingredient"
        g.shopping_selection_label = f'{label} · {row["name"]}'
        history._save_shopping(before, after)
        return dict(message=g.shopping_selection_label)
