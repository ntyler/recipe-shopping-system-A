"""Resolve selection against native demand, never against a displayed total or row position."""
from collections import defaultdict
from contextlib import nullcontext
from copy import deepcopy

from flask import g

from . import history_workspaces as history, pantry_balance as pantry
from . import shopping_workspace as shop, shopping_totals as totals, shopping_sections as sections
from .shopping_editor import _insert, _text
from .shopping_estimates import quantity_key


LABELS = {"check": "Mark purchased", "uncheck": "Mark unpurchased", "move": "Move to list",
          "remove": "Remove from list", "section": "Change section", "store": "Assign store",
          "quantity": "Adjust quantities"}


def _direct_key(row, source):
    return shop.key("direct", totals.key(source.get("item_key") or source.get("ingredient") or row["name"]),
                    source.get("ref"), source.get("url"), source.get("choice"))


def apply_source_edits(row, sources, edits):
    """Direct recipe demand is regenerated. Keep list-only corrections off the recipe."""
    result = []
    for source in sources:
        edit = None if source.get("meal_plan_source_id") else edits.get(_direct_key(row, source))
        if edit:
            if edit.get("removed"):
                continue
            source = dict(source, quantity=edit["quantity"], amount_unspecified=False)
            for field in ("value", "unit", "parts"):
                source.pop(field, None)
        result.append(source)
    return result


def _amount(source):
    if "value" in source:
        return f"{source['value']} {source.get('unit') or ''}".strip()
    return str(source.get("quantity") or "")


def _parts(row, raw, record):
    current = record["id"] == "current"
    if row.get("id"):
        yield dict(id=shop.key("package", row["id"]), member=shop.package_line(row), item=row["id"],
                   quantity=str(row["quantity"]), label="Product package", retail=True, manual=False,
                   checked=row.get("checked", False))
        return
    seen = set()
    members = {totals.key(n) for n in row.get("members", [row["name"]])}
    for source in raw:
        origin = source.get("meal_plan_source_id") if current else source.get("ref")
        name = source.get("ingredient") or row["name"]
        member = source.get("item_key") or name
        item = None
        if origin:
            contribution = next(c for c in record["contributions"] if c["id"] == origin)
            item = next((i for i in contribution["items"] if
                         (totals.key(i["name"]) == totals.key(name) if current else i["id"] == member)), None)
            if not item:
                raise shop.Changed("Reopen the list to review its sources.")
            name = item["name"]
        uid = shop.key("contribution", origin, item["id"]) if item else _direct_key(row, source)
        if uid in seen:
            continue
        seen.add(uid)
        manual = bool(source.get("addition") or source.get("manual") or
                      not (origin or source.get("url") or source.get("ref")))
        if current and totals.key(member) not in members and len(members) == 1:
            member = row["name"]
        yield dict(id=uid, member=totals.key(member) if current else name,
                   item=item["id"] if item else None, origin=origin, manual=manual,
                   label="Added by you" if manual else source.get("label") or "Recipe",
                   url=source.get("url", ""), quantity=_amount(source),
                   checked=record.get("source_checks", {}).get(uid,
                           record.get("checked", {}).get(item["id"], False) if item else False))


def _snapshot(list_id, record, before, user):
    inputs = {}
    data = shop.workspace(include_amounts=True, review_list=list_id, selection_inputs=inputs)
    if list_id == "current":
        shop.hydrate_cart(data, inputs)
    rows = pantry.cart_rows(data)
    pantry.reconcile(rows, list_id)
    result, targets = [], {}
    for row in rows:
        balance = row["pantry"]
        parts = []
        native = [data["rows"][i] for i in row["positions"]] if "positions" in row else [row]
        for member in native:
            for part in _parts(member, inputs.get(id(member), []), record):
                if part["id"] in targets:
                    raise shop.Changed("Check the duplicate shopping sources before selecting items.")
                targets[part["id"]] = member
                parts.append(part)
        result.append(dict(name=row.get("display_name") or row["name"], key=balance["key"],
                           section=row.get("section", ""), filters=balance["filters"], parts=parts))
    settings = shop.load_store_settings(include_credentials=False)
    stores = [dict(key=k, label=settings["stores"].get(k, {}).get("label") or k)
              for k in settings["enabled_stores"]]
    version = shop.key(user, list_id, data["revision"], before["state"], result, stores, data["sections"])
    return dict(active=list_id, revision=data["revision"], groups=result, stores=stores, sections=data["sections"], lists=data["lists"],
                version=version), targets, {offer["id"]: offer for offer in data["offers"]}


def _quantity(part, name, options):
    mode = options.get("mode")
    value = options.get("value")
    if mode == "individual":
        values = options.get("values")
        value = values.get(part["id"]) if isinstance(values, dict) else ""
    text = _text(value, "quantity", 60)
    change = totals._parse(text, name)
    if not change or change[0] > 1000000:
        raise ValueError(f"Enter a positive quantity and a recognized unit for {name}.")
    n, unit = change
    original = totals._parse(part["quantity"], name)
    if mode in ("increase", "decrease", "multiply"):
        if not original:
            raise ValueError(f"Set an exact amount for {name} first.")
        amount, old_unit = original
        if mode == "multiply":
            if unit:
                raise ValueError("Use a multiplier without a unit.")
            n *= amount
        else:
            old_dim, old_factor = pantry.measure(old_unit or "each")
            dim, factor = pantry.measure(unit or old_unit or "each")
            if old_dim != dim:
                raise ValueError(f"Choose compatible units for {name}.")
            n = amount + (1 if mode == "increase" else -1) * n * factor / old_factor
        unit = old_unit
    elif mode in ("set", "individual"):
        if not unit and original:
            unit = original[1]
        if mode == "set" and original and pantry.measure(unit or "each")[0] != pantry.measure(original[1] or "each")[0]:
            raise ValueError(f"Use individual amounts to change the unit type for {name}.")
    else:
        raise ValueError("Choose a quantity action.")
    if n <= 0 or n > 1000000:
        raise ValueError(f"Keep {name} above zero and within 1,000,000.")
    if part.get("retail") and (unit or n.denominator != 1 or n > 9999):
        raise ValueError("Use a whole package count up to 9999.")
    return f"{totals.format_fraction(n)} {unit}".strip()


def _destination(doc, source, options, version):
    uid = options.get("destination")
    if uid == "new":
        name = _text(options.get("name"), "list name", 80)
        if not name or any(r["name"].casefold() == name.casefold() for r in doc["lists"]):
            raise ValueError("Enter a unique list name.")
        uid = shop.key(version, name)
        doc["lists"].append(dict(id=uid, name=name, checked={}, contributions=[]))
    target = next((r for r in doc["lists"] if r["id"] == uid), None)
    if not target or target is source:
        raise ValueError("Choose another shopping list.")
    return target


def _source(record, part):
    if part.get("origin"):
        source = next(c for c in record["contributions"] if c["id"] == part["origin"])
        return source, next(i for i in source["items"] if i["id"] == part["item"])
    return None, None


def _transfer(target, items, row, part, source, item, options, matches):
    name = item["name"] if item else next((n for n in row.get("members", []) if
                                          totals.key(n) == part["member"]), row["name"])
    duplicate = matches.get(totals.identity(name))
    if duplicate and not duplicate.get("incoming") and options.get("duplicates") == "skip":
        return None
    if duplicate and not duplicate.get("incoming") and options.get("duplicates") != "combine":
        raise ValueError(f"{name} is already on the destination list. Choose how to handle duplicates.")
    if part.get("origin"):
        copy = deepcopy(item)
        incoming = {k: deepcopy(v) for k, v in source.items() if k != "items"}
    else:
        copy = dict(id=part["id"], name=name, quantity=part["quantity"])
        incoming = dict(id=shop.key("snapshot", part["id"]), recipe_name=part["label"],
                        recipe_url=part.get("url", ""), servings=1, added_by_user=part["manual"],
                        direct_snapshot=part["id"])
    copy.setdefault("section", row.get("section") or "MISC")
    if duplicate:
        if duplicate.get("ids"):
            copy["id"] = duplicate["ids"][0]
        if totals.key(duplicate["name"]) != totals.key(copy["name"]):
            raise ValueError(f"Review the matching alias for {name} separately.")
    elif target["id"] == "current":
        _insert(items, copy)
    matches[totals.identity(name)] = dict(name=name, ids=[copy["id"]], incoming=True)
    if target["id"] == "current" and incoming.get("direct_snapshot"):
        # A returned recipe line may have a regenerated baseline. Count just
        # the transferred snapshot, even for direct cart additions.
        target.setdefault("shopping_source_edits", {})[incoming["direct_snapshot"]] = dict(
            removed=True, member=totals.key(name))
    existing = next((c for c in target["contributions"] if c["id"] == incoming["id"]), None)
    if existing:
        if any(i["id"] == copy["id"] for i in existing["items"]):
            raise ValueError(f"The same source for {name} already exists on this list.")
        existing["items"].append(copy)
    else:
        target["contributions"].append(dict(incoming, items=[copy]))
    target.setdefault("checked", {}).setdefault(copy["id"], False)
    return "Combine on " + target["name"] if duplicate else "Move to " + target["name"]


def _set_quantity(record, part, row, quantity, offers, items):
    if part.get("retail"):
        shop.update_package(record, items, offers, dict(offer=part["item"], quantity=int(quantity)))
        return
    source, entry = _source(record, part)
    if not source:
        record.setdefault("shopping_source_edits", {})[part["id"]] = dict(quantity=quantity, member=part["member"])
        return
    entry.update(quantity=quantity, amount_unspecified=False)
    # Keep the component records and their original recipe quantities intact.
    if "quantity_parts" in entry:
        entry.setdefault("original_quantity_parts", entry.pop("quantity_parts"))
    if part["manual"]:
        pair = totals._parse(quantity, row["name"])
        entry.update(amount=totals.format_fraction(pair[0]), unit=pair[1] or "each")


def _apply(body, snapshot, targets, offers, record, doc, after, *, recipe_keep=None):
    ids, op, options = body.get("ids"), body.get("operation"), body.get("options", {})
    if (not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i in targets for i in ids)
            or len(set(ids)) != len(ids) or not isinstance(op, str) or op not in LABELS or not isinstance(options, dict)):
        raise ValueError("Choose valid shopping items and an action.")
    selected = set(ids)
    current = record["id"] == "current"
    items, state = after["items"], after["state"]
    all_parts = [p for group in snapshot["groups"] for p in group["parts"]]
    scope = [p for p in all_parts if p["id"] in selected]
    affected = {id(targets[i]) for i in selected}
    if op in ("section", "store") and any(id(row) in affected and uid not in selected for uid, row in targets.items()):
        raise ValueError("Select all sources for each item to change its section or store.")
    if op == "move":
        destination = _destination(doc, record, options, snapshot["version"])
        matches = {totals.identity(r["name"]): r for r in sections._groups(destination, items).values()}
    if op in ("store", "section"):
        field = options.get(op)
        choices = {s["key"]: s["label"] for s in snapshot[op+"s"]}
        if not isinstance(field, str) or field not in choices:
            raise ValueError("Choose an available " + op + ".")
    preview, placements, removed = [], {}, set()
    checks = defaultdict(list)
    skipped = 0
    for part in scope:
        uid = part["id"]
        row = targets[uid]
        name = row.get("display_name") or row["name"]
        result = LABELS[op]
        if op in ("check", "uncheck"):
            if current:
                raise ValueError("Use the current list checkmarks on this device.")
            checks[part["item"]].append(uid)
        elif op == "quantity":
            qty = _quantity(part, name, options)
            _set_quantity(record, part, row, qty, offers, items)
            result = qty
        elif op in ("section", "store"):
            if part.get("retail"):
                raise ValueError("A saved product is tied to its retailer. Deselect product packages first.")
            key = quantity_key(row, record["id"])
            if op == "section":
                placements[key] = field
            elif current:
                for member in row.get("members", [row["name"]]):
                    purchase = totals.purchase_mapping_for_item(member, state)["purchase_group_key"]
                    state.setdefault(purchase, {})["store"] = field
            else:
                record.setdefault("preferred_stores", {})[key] = field
            result = choices[field]
        elif part.get("retail"):
            sku = part["item"]
            if op == "move":
                packages = destination.setdefault("packages", {})
                if sku in packages:
                    raise ValueError("This package already exists on the destination list.")
                packages[sku] = deepcopy(record["packages"][sku])
                if destination["id"] == "current":
                    if part["member"] in items:
                        raise ValueError("Check the matching package on the current list.")
                    items.append(part["member"])
                result = "Move to " + destination["name"]
            shop.update_package(record, items, offers, dict(offer=sku, quantity=0))
        else:
            source, entry = _source(record, part)
            if op == "move":
                result = _transfer(destination, items, row, part, source, entry, options, matches)
            if result is None:
                skipped += 1
                result = "Already on destination · skipped"
            else:
                removed.add(uid)
                if source:
                    source["items"].remove(entry)
                elif recipe_keep is not None:
                    # Whole-recipe removal disables the recipe itself. A per-line
                    # exclusion here would also suppress this ingredient on re-add.
                    record.get("shopping_source_edits", {}).pop(uid, None)
                else:
                    record.setdefault("shopping_source_edits", {})[uid] = dict(removed=True, member=part["member"])
        preview.append(dict(name=name, source=part["label"], before=part["quantity"], after=result))
    if skipped == len(scope):
        raise ValueError("Every selected item is already on that list. Choose Combine or another list.")
    if placements:
        sections.place_groups(record, items, placements, snapshot["sections"])
    for item, chosen in checks.items():
        related = [p for p in all_parts if p["item"] == item]
        flags = [op == "check" if p["id"] in chosen else p["checked"] for p in related]
        record.setdefault("checked", {})[item] = all(flags)
        overrides = record.setdefault("source_checks", {})
        for p, flag in zip(related, flags):
            if any(flags) and not all(flags):
                overrides[p["id"]] = flag
            else:
                overrides.pop(p["id"], None)
    if removed:
        record["contributions"] = [c for c in record["contributions"] if c["items"]]
        keep = {p["item"] for p in all_parts if p["id"] not in removed}
        for p in scope:
            if p["id"] in removed:
                record.get("source_checks", {}).pop(p["id"], None)
                if p["item"] not in keep:
                    record.get("checked", {}).pop(p["item"], None)
        if current:
            dead = {totals.key(p["member"]) for p in scope if p["id"] in removed}
            dead.difference_update(totals.key(p["member"]) for p in all_parts if p["id"] not in removed)
            dead.difference_update(recipe_keep or ())
            items[:] = [n for n in items if totals.key(n) not in dead]
            if "owned_item_keys" in record:
                record["owned_item_keys"] = [k for k in record["owned_item_keys"] if k not in dead]
            edits = record.get("shopping_source_edits", {})
            for uid in list(edits):
                if edits[uid]["member"] in dead:
                    edits.pop(uid)
        live_rows = {id(row) for k, row in targets.items() if k not in removed}
        if recipe_keep:
            live_rows.update(id(targets[p["id"]]) for p in scope if p["member"] in recipe_keep)
        for uid in removed:
            row = targets[uid]
            if id(row) in live_rows:
                continue
            key = quantity_key(row, record["id"])
            for field in ("section_placements", "section_modes", "preferred_stores"):
                record.get(field, {}).pop(key, None)
            doc.get("quantity_decisions", {}).get(record["id"], {}).pop(key, None)
    return preview


def remove_recipe(body, user):
    """Remove one recipe's direct and planned demand from the current cart only."""
    from . import recipe_ingredient_service as ingredients, recipe_url_service as urls, workspace_history
    from .file_lock_service import workspace_write_lock

    if body.get("list") != "current" or not isinstance(body.get("url"), str) or not body["url"].strip():
        raise ValueError("Choose a recipe from the current shopping list.")
    key = urls.normalize_recipe_url_key(body["url"])
    applying = body["action"] == "recipe_remove_apply"
    journal_lock = workspace_write_lock("edit-history", timeout_seconds=5) if applying else nullcontext()
    with journal_lock, history.lock("shopping"), urls.url_file_lock:
        before = history.read_shopping()
        after = deepcopy(before)
        doc = history._unproject(after["plans"])
        record = next((r for r in doc["lists"] if r["id"] == "current"),
                      dict(id="current", contributions=[], checked={}))
        snapshot, targets, offers = _snapshot("current", record, before, user)
        parts = [p for group in snapshot["groups"] for p in group["parts"]]
        matched = [p for p in parts if not p["manual"] and p.get("url")
                   and urls.normalize_recipe_url_key(p["url"]) == key]
        selected = {p["id"] for p in matched}
        if not selected:
            raise shop.Changed("This recipe is no longer on the current shopping list.")

        index = ingredients.load_recipe_ingredients()
        prior = index.get(key, {})
        keep = set(prior.get("shopping_keep", []))
        # A plain shopping line may predate a meal-plan addition.
        if "owned_item_keys" in record:
            owned = set(record["owned_item_keys"])
            direct = {p["member"] for p in matched if not p.get("origin")}
            planned = {p["member"] for p in parts if p.get("origin") and not p["manual"] and p["id"] not in selected}
            for member in {p["member"] for p in matched}:
                purchase = totals.purchase_mapping_for_item(member, before["state"])["purchase_group_key"]
                if member not in direct and purchase not in owned:
                    keep.add(member)
                # If a meal was added after a direct recipe, it now owns the
                # shared line. Removing that meal later can then clear the line.
                if member in direct and member in planned and member not in keep:
                    owned.add(purchase)
            record["owned_item_keys"] = sorted(owned)

        removed, shared = [], []
        for group in snapshot["groups"]:
            if any(p["id"] in selected for p in group["parts"]):
                remains = any(p["id"] not in selected or p["member"] in keep for p in group["parts"])
                (shared if remains else removed).append(group["name"])
        token = shop.key(snapshot["version"], key, prior, sorted(selected), shared, removed)
        if not applying:
            return dict(token=token, removed=removed, shared=shared)
        if body.get("token") != token:
            raise shop.Changed("Your shopping list changed. Review the recipe again.")

        _apply(dict(ids=list(selected), operation="remove"), snapshot, targets, offers, record, doc, after,
               recipe_keep=keep)
        if after["items"] != before["items"]:
            after["items"] = ingredients.remove_empty_sections(after["items"])
        after["plans"] = history._project(doc)
        # Legacy URL-only recipes can produce a baseline without an index entry.
        # Disable that baseline too, or the remaining shared lines bring it back.
        if prior or any(urls.normalize_recipe_url_key(url) == key for url in urls.read_recipe_urls()):
            updated = dict(prior, shopping_active=False)
            updated.pop("shopping_preview_recipe", None)
            updated.pop("shopping_keep", None)
            before["recipe_index"] = index
            after["recipe_index"] = {**index, key: updated}
        history._save_shopping(before, after)
        workspace_history.record("shopping", "current", "Current shopping list", "Remove recipe from shopping list",
                                 dict(recipe_removal=True, changes=list(history._changes(before, after))))
        return dict(message="Recipe removed from the current shopping list.")


def execute(body, user):
    list_id = body.get("list")
    if not isinstance(list_id, str):
        raise ValueError("Choose a shopping list.")
    with history.lock("shopping"):
        before = history.read("shopping")
        after = deepcopy(before)
        doc = history._unproject(after["plans"])
        records = {r["id"]: r for r in doc["lists"]}
        if "current" not in records:
            records["current"] = dict(id="current", name="Current shopping list", checked={}, contributions=[])
        if list_id not in records:
            raise shop.Changed("Reopen your shopping list.")
        record = records[list_id]
        snapshot, targets, offers = _snapshot(list_id, record, before, user)
        if body["action"] == "selection_index":
            return snapshot
        if snapshot["version"] != body.get("version"):
            raise shop.Changed("Your list changed. Cancel selection and review the latest items.")
        options = body.get("options", {})
        to_current = body.get("operation") == "move" and isinstance(options, dict) and options.get("destination") == "current"
        if (list_id == "current" or to_current) and records["current"] not in doc["lists"]:
            doc["lists"].append(records["current"])
        preview = _apply(body, snapshot, targets, offers, record, doc, after)
        after["plans"] = history._project(doc)
        token = shop.key(snapshot["version"], body["operation"], body["ids"], body.get("options"), preview, after)
        if body["action"] == "selection_review":
            return dict(preview=preview, token=token)
        if body.get("token") != token:
            raise shop.Changed("Review the changes again before applying.")
        if before == after:
            raise ValueError("No shopping items would change.")
        selected = set(body["ids"])
        count = sum(any(part["id"] in selected for part in group["parts"]) for group in snapshot["groups"])
        g.shopping_selection_label = f"{LABELS[body['operation']]} · {count} selected"
        history._save_shopping(before, after)
        return dict(message=g.shopping_selection_label)
