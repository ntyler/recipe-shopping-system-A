"""Resolve selection against native demand, never against a displayed total or row position."""
from collections import defaultdict
from contextlib import nullcontext
from copy import deepcopy

from flask import g

from . import history_workspaces as history, pantry_balance as pantry
from . import shopping_workspace as shop, shopping_totals as totals, shopping_sections as sections
from . import shopping_recipe_reset as reset
from .shopping_editor import _entry, _insert, _text
from .shopping_estimates import quantity_key


LABELS = {"check": "Mark purchased", "uncheck": "Mark unpurchased", "move": "Move to list",
          "remove": "Remove from list", "section": "Change section", "store": "Assign store",
          "quantity": "Adjust quantities"}


def _direct_key(row, source):
    return shop.key("direct", totals.key(source.get("item_key") or source.get("ingredient") or row["name"]),
                    source.get("ref"), source.get("url"), source.get("choice"))


def _excluded_item(recipe_key, member):
    return shop.key("recipe-item", recipe_key, totals.identity(member))


def optional_key(recipe, member, requirement):
    # A row position can change on the next recipe edit. Do not hide a
    # required use of this ingredient elsewhere in the same recipe.
    return shop.key("optional-ingredient", recipe, totals.identity(member), requirement)


def apply_source_edits(row, sources, edits):
    """Direct recipe demand is regenerated. Keep list-only corrections off the recipe."""
    from .recipe_url_service import normalize_recipe_url_key
    result = []
    for source in sources:
        if source.get("url") and not source.get("meal_plan_source_id"):
            recipe = normalize_recipe_url_key(source["url"])
            if _excluded_item(recipe, source.get("item_key") or row["name"]) in edits:
                continue
            if source.get("optional") and optional_key(
                    recipe, source.get("item_key") or row["name"], source["editor"]["requirement"]) in edits:
                continue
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
        return f"{source['value']} {source.get('unit') or ''}".strip() if source["value"] not in (None, "") else ""
    return str(source.get("quantity") or "")


def _parts(row, raw, record, *, bindings=None):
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
        if bindings is not None:
            bindings[uid] = source
        # An amount entered on an orphan line does not establish its origin.
        missing = source.get("missing")
        manual = bool(source.get("addition") or source.get("manual") or
                      not (missing or origin or source.get("url") or source.get("ref")))
        if current and totals.key(member) not in members and len(members) == 1:
            member = row["name"]
        yield dict(id=uid, member=totals.key(member) if current else name,
                   item=item["id"] if item else None, origin=origin, manual=manual,
                   **({"recipe_extra": True} if source.get("recipe_extra") else {}),
                   **({"detached": True} if source.get("addition", {}).get("detached") else {}),
                   **({"missing": True} if missing else {}),
                   **({"recovered": True} if source.get("recovered") else {}),
                   label=("Source unknown" if missing else "Standalone item" if source.get("addition", {}).get("standalone")
                          else "Added by you" if manual else source.get("label") or "Recipe"),
                   url=source.get("url", ""), quantity=_amount(source),
                   checked=record.get("source_checks", {}).get(uid,
                           record.get("checked", {}).get(item["id"], False) if item else False))


def _snapshot(list_id, record, before, user, *, bindings=None):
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
            for part in _parts(member, inputs.get(id(member), []), record, bindings=bindings):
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
    packages = sum(bool(row.get("id")) for row in data["rows"])
    return dict(active=list_id, revision=data["revision"], groups=result, stores=stores, sections=data["sections"], lists=data["lists"],
                ingredient_count=len(data["rows"]) - packages, package_count=packages,
                recipe_servings=data.get("recipe_servings", {}), version=version), targets, {offer["id"]: offer for offer in data["offers"]}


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
    if options.get("display_units") and n > 1 and unit and unit != "each":
        unit = totals.display_unit(unit, str(n))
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
                    # The recipe action manages its own exclusions, including
                    # cleanup when the recipe leaves the cart.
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
                if edits[uid]["member"] in dead and not edits[uid].get("recipe"):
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


def _save_recipe_edit(before, after, doc, index, key, updated, label):
    updates = {key: updated} if updated is not None else {}
    _save_recipe_edits(before, after, doc, index, updates, label)


def _save_recipe_edits(before, after, doc, index, updates, label):
    from . import workspace_history
    after["plans"] = history._project(doc)
    if updates:
        before["recipe_index"] = index
        after["recipe_index"] = {**index, **updates}
    history._save_shopping(before, after)
    workspace_history.record("shopping", "current", "Current shopping list", label,
                             dict(recipe_cart_edit=True, changes=list(history._changes(before, after))))


def _add_ingredient(body, key, info, matched, targets, record, after, *, factor=1, repair_member=None):
    """Attach shopping demand to the recipe, without creating another serving or meal."""
    name = _entry(dict(name=body.get("name")))["name"]
    identity = totals.identity(name)
    for part in matched:
        row = targets[part["id"]]
        if identity in (totals.identity(part["member"]), totals.identity(row["name"])):
            raise ValueError(f"This recipe already includes {name}. Edit its quantity instead.")
    # A shopper can identify the source of an existing line before knowing
    # the measurement. New items still require a valid quantity.
    pending = repair_member is not None and body.get("value") == ""
    quantity = "" if pending else _quantity(dict(quantity=""), name, dict(
        mode="set", value=body.get("value"), display_units=True))
    if factor != 1:
        from .shopping_recipe_servings import _scale_text
        quantity = _quantity(dict(quantity=""), name, dict(mode="set", value=_scale_text(quantity, factor),
                                                          display_units=True))
    # Reuse the native spelling and section of a shared line, including
    # recognized singular/plural variants. Never target a retail package.
    existing = next((row for row in targets.values() if not row.get("id")
                     and totals.identity(row["name"]) == identity), None)
    if existing:
        name = repair_member or existing["name"]
    section = existing.get("section") if existing else sections.classify([name])[name]["section"]
    item = dict(id=shop.key("recipe-item", key, identity), name=name, quantity=quantity, section=section)
    if pending:
        item["amount_unspecified"] = True
    if not existing:
        _insert(after["items"], item)

    # Legacy snapshots without ownership information previously treated all
    # linked lines as owned. Preserve that behavior for their existing lines.
    def purchase(member):
        return totals.purchase_mapping_for_item(member, after["state"])["purchase_group_key"]

    if "owned_item_keys" not in record:
        record["owned_item_keys"] = sorted({purchase(i["name"]) for c in record["contributions"]
                                            if not c.get("added_by_user") for i in c["items"]})
    if not existing:
        record["owned_item_keys"] = sorted(set(record["owned_item_keys"]) | {purchase(name)})

    source_id = shop.key("recipe-extra", key)
    extra = next((c for c in record["contributions"] if c["id"] == source_id), None)
    if not extra:
        source = next((p for p in matched if not p.get("origin")), matched[0])
        extra = dict(id=source_id, recipe_extra=True, recipe_url=source["url"],
                     recipe_name=source["label"].removeprefix("Meal plan: "), items=[])
        record["contributions"].append(extra)
    extra.update(servings=info["servings"], shopping_scale=info["scale"])
    extra["items"].append(item)
    return name


def _ingredient_scope(body, snapshot, matched):
    """Bind the displayed ingredient to this recipe's native shopping sources."""
    groups = [g for g in snapshot["groups"] if g["key"] == body.get("ingredient")]
    if len(groups) != 1:
        raise shop.Changed("The shopping list changed. Check the ingredient and try again.")
    ids = {p["id"] for p in groups[0]["parts"]}
    scope = [p for p in matched if p["id"] in ids]
    if not scope:
        raise shop.Changed("This recipe no longer contributes that ingredient.")
    return groups[0]["name"], scope


def _ingredient_quantity(body, matched, snapshot, targets, offers, record, doc, after):
    values = body.get("values")
    if "value" in body and len(matched) == 1:
        values = {matched[0]["id"]: body["value"]}
    if not isinstance(values, dict) or not values or not values.keys() <= {p["id"] for p in matched}:
        raise ValueError("Choose amounts for this recipe's ingredient only.")
    options = dict(mode="individual", values=values, display_units=True)
    request = dict(ids=list(values), operation="quantity", options=options)
    _apply(request, snapshot, targets, offers, record, doc, after)


def _recipe_keep(record, prior, state, parts, matched):
    """Protect plain shopping lines that predate a direct or planned addition."""
    keep = set(prior.get("shopping_keep", []))
    if "owned_item_keys" in record:
        owned = set(record["owned_item_keys"])
        selected = {p["id"] for p in matched}
        direct = {p["member"] for p in matched if not p.get("origin")}
        planned = {p["member"] for p in parts if p.get("origin") and not p["manual"] and p["id"] not in selected}
        for member in {p["member"] for p in matched}:
            purchase = totals.purchase_mapping_for_item(member, state)["purchase_group_key"]
            if member not in direct and purchase not in owned:
                keep.add(member)
            # Transfer ownership to a later meal so removing it can clear the line.
            if member in direct and member in planned and member not in keep:
                owned.add(purchase)
        record["owned_item_keys"] = sorted(owned)
    return keep


def _after_recipe_removal(key, prior, record, matched, targets, partial):
    from . import recipe_url_service as urls
    # Legacy URL-only recipes can produce a baseline without an index entry.
    # Disable that baseline too, or the remaining shared lines bring it back.
    updated = None
    registered = bool(prior) or any(urls.normalize_recipe_url_key(url) == key for url in urls.read_recipe_urls())
    if partial:
        # Keep the line excluded if another recipe adds it later, or a plan
        # removal exposes a previously hidden direct recipe baseline.
        if registered and prior.get("shopping_active", True):
            edits = record.setdefault("shopping_source_edits", {})
            for part in matched:
                member = part["member"]
                edits[_excluded_item(key, member)] = dict(removed=True, recipe=key, member=member,
                                                          name=targets[part["id"]]["name"])
    else:
        reset.forget(record, key)
        edits = record.get("shopping_source_edits", {})
        for uid in list(edits):
            if edits[uid].get("recipe") == key:
                del edits[uid]
        if registered:
            updated = dict(prior, shopping_active=False)
            updated.pop("shopping_preview_recipe", None)
            updated.pop("shopping_keep", None)
    return updated


def _cart_sources(key, rows, inputs, record):
    from . import recipe_url_service as urls
    targets, parts, matched = {}, [], []
    for row in rows:
        for part in _parts(row, inputs.get(id(row), []), record):
            if part["id"] in targets:
                continue
            targets[part["id"]] = row
            parts.append(part)
            if not part["manual"] and part.get("url") and urls.normalize_recipe_url_key(part["url"]) == key:
                matched.append(part)
    if not matched:
        raise shop.Changed("This recipe's shopping ingredients changed. Reopen the cart.")
    return targets, parts, matched


def _stage_resets(resets, index, snapshot, targets, record, doc, after):
    """Remove shopping-only sources together so a shared line survives only if still needed."""
    parts = [p for group in snapshot["groups"] for p in group["parts"]]
    remove, keep, updates = set(), set(), {}
    for key, (matched, changes, _) in resets.items():
        extras = [p for p in matched if p.get("recipe_extra") and
                  (changes is None or totals.identity(p["member"]) in changes)]
        if extras:
            keep.update(_recipe_keep(record, index.get(key, {}), after["state"], parts, extras))
            remove.update(p["id"] for p in extras)
    if remove:
        request = dict(ids=list(remove), operation="remove")
        _apply(request, snapshot, targets, {}, record, doc, after, recipe_keep=keep)
    for key, (matched, changes, all_changes) in resets.items():
        prior = index.get(key, {})
        if changes is None:
            reset.restore(record, after, key, matched, prior)
        elif all(p["id"] in remove for p in matched) and all(c["status"] == "added" for c in changes.values()):
            updated = _after_recipe_removal(key, prior, record, matched, targets, partial=False)
            if updated is not None:
                updates[key] = updated
        else:
            reset.restore_selected(record, after, key, matched, prior, changes)
            if len(changes) == len(all_changes):
                reset.forget(record, key)
    return updates


def stage_cart_reset(key, rows, inputs, record, after, selected, all_changes):
    from .recipe_ingredient_service import remove_empty_sections
    targets, parts, matched = _cart_sources(key, rows, inputs, record)
    updates = _stage_resets({key: (matched, selected, all_changes)}, after["records"],
                            dict(groups=[dict(parts=parts)]), targets, record, after["document"], after)
    after["records"].update(updates)
    after["items"] = remove_empty_sections(after["items"])


def stage_cart_ingredients(changes, key, rows, inputs, scales, record, doc, after):
    """Use the list editor's recipe operations on a cart preview, without writing it."""
    from fractions import Fraction
    from . import recipe_ingredient_service as ingredients, recipe_url_service as urls
    from .shopping_recipe_servings import serving_index

    targets, parts, matched = _cart_sources(key, rows, inputs, record)
    prior = after["records"].get(key, {})
    info = serving_index(inputs, record, scales)[matched[0]["url"]]
    available = {targets[p["id"]]["quantity_id"]: targets[p["id"]] for p in matched}
    added, removed = {}, set()
    for change in changes:
        if not isinstance(change, dict):
            raise ValueError("Check the ingredient changes.")
        if change.get("operation") == "add":
            factor = 1
            if "scale" in change:
                scale = urls.normalize_recipe_quantity(change["scale"], default=None)
                if not scale or scale > 1000:
                    raise ValueError("Check the servings for the added ingredient.")
                factor = Fraction(str(prior.get("quantity") or 1)) / Fraction(str(scale))
            name = _add_ingredient(change, key, info, matched, targets, record, after, factor=factor)
            identity = totals.identity(name)
            if identity in added:
                raise ValueError(f"You already added {name}.")
            added[identity] = name
        elif change.get("operation") == "remove":
            item = change.get("id")
            row = available.get(item) if isinstance(item, str) else None
            if not row or item in removed or row["quantity_version"] != change.get("version"):
                raise shop.Changed("This ingredient changed. Reopen the cart to check its quantity.")
            removed.add(item)
        else:
            raise ValueError("Choose an ingredient to add or remove.")
    if removed:
        scope = [p for p in matched if targets[p["id"]]["quantity_id"] in removed]
        partial = bool(added) or len(scope) < len(matched)
        if partial:
            reset.remember(record, key, scope, prior)
        keep = _recipe_keep(record, prior, after["state"], parts, scope)
        request = dict(ids=[p["id"] for p in scope], operation="remove")
        _apply(request, dict(groups=[dict(parts=parts)]), targets, {}, record, doc, after, recipe_keep=keep)
        after["items"] = ingredients.remove_empty_sections(after["items"])
        updated = _after_recipe_removal(key, prior, record, scope, targets, partial)
        if updated is not None:
            after["records"][key] = updated
    return list(added.values())


def _selected_resets(requests, parts, snapshot, *, scope):
    """Validate every recipe and change ID against one locked cart before applying any reset."""
    from .recipe_url_service import normalize_recipe_url_key

    if not isinstance(requests, list) or not requests:
        raise ValueError("Select ingredients from the current shopping list.")
    sources = defaultdict(list)
    for part in parts:
        if not part["manual"] and part.get("url"):
            sources[normalize_recipe_url_key(part["url"])].append(part)
    resets = {}
    for request in requests:
        if not isinstance(request, dict) or not isinstance(request.get("url"), str) or not request["url"].strip():
            raise ValueError("Choose a recipe from the current shopping list.")
        key = normalize_recipe_url_key(request["url"])
        if key in resets:
            raise ValueError("Include each recipe only once.")
        matched = sources.get(key)
        info = snapshot["recipe_servings"].get(matched[0]["url"]) if matched else None
        if not info or request.get("version") != info["version"]:
            raise shop.Changed("The shopping list changed. Review your selections and try again.")
        changes = reset.selection(dict(operation="reset_selected", changes=request.get("changes")), info["changes"])
        resets[key] = matched, changes, info["changes"]
    if scope != "selected":
        # A previously untouched recipe may have acquired edits since the confirmation opened.
        current = {c["id"] for info in snapshot["recipe_servings"].values() for c in info["changes"]
                   if scope == "all" or c["status"] == scope}
        reviewed = {c["id"] for _, changes, _ in resets.values() for c in changes.values()}
        if reviewed != current:
            raise shop.Changed("The ingredient changes no longer match the review.")
    return resets


def edit_recipe(body, user):
    """Resolve direct and planned contributions from the current cart only."""
    from . import recipe_ingredient_service as ingredients, recipe_url_service as urls
    from .file_lock_service import workspace_write_lock

    ingredient = body["action"] == "recipe_ingredient"
    operation = body.get("operation") if ingredient else None
    batch = operation in ("reset_selections", "reset_all_changes", "reset_change_category")
    if body.get("list") != "current" or (not batch and (not isinstance(body.get("url"), str) or not body["url"].strip())):
        raise ValueError("Choose a recipe from the current shopping list.")
    applying = ingredient or body["action"] in ("recipe_remove_apply", "recipe_servings")
    journal_lock = workspace_write_lock("edit-history", timeout_seconds=5) if applying else nullcontext()
    with journal_lock, history.lock("shopping"), urls.url_file_lock:
        before = history.read_shopping()
        after = deepcopy(before)
        doc = history._unproject(after["plans"])
        record = next((r for r in doc["lists"] if r["id"] == "current"),
                      dict(id="current", name="Current shopping list", contributions=[], checked={}))
        snapshot, targets, offers = _snapshot("current", record, before, user)
        parts = [p for group in snapshot["groups"] for p in group["parts"]]
        index = ingredients.load_recipe_ingredients()
        if batch:
            scope = "all" if operation == "reset_all_changes" else "selected"
            if operation == "reset_change_category":
                scope = body.get("category")
                if scope not in ("added", "removed", "changed"):
                    raise ValueError("Choose added, removed or changed ingredients.")
            resets = _selected_resets(body.get("recipes"), parts, snapshot, scope=scope)
            updates = _stage_resets(resets, index, snapshot, targets, record, doc, after)
            if after["items"] != before["items"]:
                after["items"] = ingredients.remove_empty_sections(after["items"])
            count = sum(len(changes) for _, changes, _ in resets.values())
            noun = "ingredient change" if scope == "all" else f"{scope} ingredient"
            label = (f"Reset {count} {noun}{'s' if count != 1 else ''} "
                     f"across {len(resets)} recipe{'s' if len(resets) != 1 else ''}")
            _save_recipe_edits(before, after, doc, index, updates, label)
            return dict(message=label + ".")

        key = urls.normalize_recipe_url_key(body["url"])
        matched = [p for p in parts if not p["manual"] and p.get("url")
                   and urls.normalize_recipe_url_key(p["url"]) == key]
        selected = {p["id"] for p in matched}
        if not selected:
            raise shop.Changed("This recipe is no longer on the current shopping list.")

        prior = index.get(key, {})
        info = snapshot["recipe_servings"].get(matched[0]["url"])
        if body["action"] == "recipe_servings":
            from .shopping_recipe_servings import rescale
            updated = rescale(body, info, matched, record, prior)
            label = "Adjust recipe servings" if info["servings"] else "Adjust recipe scale"
            _save_recipe_edit(before, after, doc, index, key, updated, label)
            return dict(message="Shopping quantities updated.")

        partial = False
        if ingredient:
            if not info or body.get("version") != info["version"]:
                raise shop.Changed("The shopping list changed. Check the recipe and try again.")
            if operation in ("reset", "reset_ingredient", "reset_category", "reset_selected"):
                changes = reset.selection(body, info["changes"])
                updates = _stage_resets({key: (matched, changes, info["changes"])}, index, snapshot,
                                        targets, record, doc, after)
                if after["items"] != before["items"]:
                    after["items"] = ingredients.remove_empty_sections(after["items"])
                if before["items"] == after["items"] and before["plans"] == history._project(doc):
                    return dict(message="Ingredients already match the recipe.")
                label, message = "Reset recipe ingredients", "Recipe ingredients reset."
                if operation == "reset_ingredient":
                    label, message = f"Reset {next(iter(changes.values()))['name']}", "Ingredient reset."
                elif operation in ("reset_category", "reset_selected"):
                    count = len(changes)
                    scope_label = "selected" if operation == "reset_selected" else body["category"]
                    label = f"Reset {count} {scope_label} ingredient{'s' if count != 1 else ''}"
                    message = label + "."
                _save_recipe_edits(before, after, doc, index, updates, label)
                return dict(message=message)
            if record not in doc["lists"]:
                doc["lists"].append(record)
            if operation == "add":
                name = _add_ingredient(body, key, info, matched, targets, record, after)
                _save_recipe_edit(before, after, doc, index, key, None, f"Add {name} to shopping list")
                return dict(message=f"{name} added to the current shopping list.")
            name, scope = _ingredient_scope(body, snapshot, matched)
            partial = len(scope) < len(matched)
            matched = scope
            selected = {p["id"] for p in matched}
            if operation == "quantity":
                reset.remember(record, key, scope, prior)
                _ingredient_quantity(body, matched, snapshot, targets, offers, record, doc, after)
                _save_recipe_edit(before, after, doc, index, key, None, f"Adjust {name} quantity")
                return dict(message="Shopping quantity updated.")
            if operation != "remove":
                raise ValueError("Choose an ingredient action.")
            if partial:
                reset.remember(record, key, scope, prior)

        keep = _recipe_keep(record, prior, before["state"], parts, matched)

        removed, shared = [], []
        for group in snapshot["groups"]:
            if any(p["id"] in selected for p in group["parts"]):
                remains = any(p["id"] not in selected or p["member"] in keep for p in group["parts"])
                (shared if remains else removed).append(group["name"])
        if not ingredient:
            token = shop.key(snapshot["version"], key, prior, sorted(selected), shared, removed)
            if not applying:
                return dict(token=token, removed=removed, shared=shared)
            if body.get("token") != token:
                raise shop.Changed("Your shopping list changed. Review the recipe again.")

        _apply(dict(ids=list(selected), operation="remove"), snapshot, targets, offers, record, doc, after,
               recipe_keep=keep)
        if after["items"] != before["items"]:
            after["items"] = ingredients.remove_empty_sections(after["items"])
        updated = _after_recipe_removal(key, prior, record, matched, targets, partial)
        if ingredient:
            _save_recipe_edit(before, after, doc, index, key, updated, f"Remove {name} for {matched[0]['label']}")
            return dict(message="Ingredient removed." if removed else "Shared quantity updated.")
        _save_recipe_edit(before, after, doc, index, key, updated, "Remove recipe from shopping list")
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
        if body["action"] in ("repair_index", "repair_apply"):
            if list_id != "current":
                raise ValueError("Recipe link repair is only available on the current list.")
            from . import shopping_link_repair
            return shopping_link_repair.execute(body, snapshot, targets, offers, record, doc, before, after)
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
