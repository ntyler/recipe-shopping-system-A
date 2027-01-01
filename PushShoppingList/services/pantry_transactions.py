"""Review and commit a pantry operation with one revision-checked inventory write."""
import re
import uuid
from fractions import Fraction

from flask import g
from . import pantry_balance as pb, pantry_cleanup, pantry_service as pantry
from . import shopping_workspace as shop, meal_plan_service as meals, meal_plan_shopping_service as plans
from .ingredient_option_service import resolve_ingredient_requirements
from .recipe_quantity_service import format_fraction, recipe_base_servings
from .storage_service import active_user_id


def _text(raw, limit=180):
    if not isinstance(raw, str) or len(raw) > limit or not raw.isprintable():
        raise ValueError("Check the selected item.")
    return raw.strip()


def _cook(context, sources, inventory, state):
    ref = _text(context.get("ref", ""))
    if ref:
        source = next((s for s in sources if s["id"] == ref), None)
        if not source:
            raise pantry.InventoryConflict("This meal is no longer scheduled.")
        if ref in inventory.get("reconciliation", {}).get("completed", {}):
            raise pantry.InventoryConflict("This cooking event was already recorded.")
        if source.get("error"):
            raise ValueError(source["error"])
    else:
        url = _text(context.get("recipe"), 4096)
        recipe = plans.load_saved_recipe_output(url)
        if not recipe:
            raise ValueError("Save or restore this recipe first.")
        choices = context.get("selections") or {}
        if not isinstance(choices, dict):
            raise ValueError("Review the selected ingredients.")
        selected = resolve_ingredient_requirements(recipe, choices, require_all=True)["items"]
        servings = meals.planned_servings_from_yield(recipe_base_servings(recipe)) or 1
        entry = dict(id="preview", recipe_name=recipe.get("recipe_title") or recipe.get("name") or "Recipe",
                     recipe_url=url, planned_servings=servings, date=pantry.today_iso(),
                     **meals.meal_ingredient_snapshot(recipe, selected))
        entry.setdefault("ingredient_base_servings", servings)
        source = plans._source_requirements("meal", entry, [entry], state, recipes={url: recipe})
    rows = list(pb.planned_rows(source))
    servings = meals.normalize_positive_servings(context.get("servings") or source["servings"])
    if servings > 10000:
        raise ValueError("Review the number of servings.")
    scale = Fraction(str(servings)) / Fraction(str(source["servings"]))
    for row in rows:
        pair = pb.reading(row)
        if pair:
            row["primary"]["display"] = pb.label(pair[0]*scale, pair[1] or "each", exact=True)
            if row["primary"].get("measurement"):
                row["primary"]["measurement"]["amount"] = str(pair[0] * scale)
    return rows, source, servings


def review(context, inventory):
    if not isinstance(context, dict):
        raise ValueError("Select a shopping list or recipe.")
    cooking = bool(context.get("recipe") or context.get("ref"))
    list_id = _text(context.get("list", "current"))
    state = plans.load_item_state()
    plan = meals.load_meal_plan()
    sources = list(pb.plan_sources(plan, state, include_past=bool(context.get("ref"))))
    if cooking:
        rows, source, servings = _cook(context, sources, inventory, state)
        title = source["recipe_name"]
        today = pantry.today_iso()
        future = {("batch:"+m["batch_id"] if m.get("batch_id") else "meal:"+m["id"])
                  for m in plan["meals"] if m["date"] >= today}
        sources = [s for s in sources if s["id"] in future or s["id"] == context.get("ref")]
        list_id = source["id"]
    else:
        comparison = {}
        data = shop.workspace(include_amounts=True, review_list=list_id, comparison=comparison)
        if list_id == "current":
            shop.hydrate_cart(data)
        rows = pb.cart_rows(data)
        title = next(s["name"] for s in data["lists"] if s["id"] == list_id)
    balance = pb.reconcile(rows, list_id, inventory=inventory, sources=sources, cooking=cooking)
    if not cooking:
        from .price_comparison import attach_picks
        attach_picks(data, rows, comparison)
        offers = {v["id"]: v for v in data["offers"]}
    lines = []
    for row in rows:
        line = row["pantry"]
        if context.get("trip_preview") and not cooking:
            line["section"] = row.get("section", "")
        line.update(members=row.get("members", [row["name"]]), checked=row.get("checked", False),
                    retail=bool(row.get("id")),
                    mixed=row.get("mixed", False), package=row.get("size", "") if row.get("id") else "",
                    barcode=row.get("code", ""), sku=row.get("sku", ""), store=row.get("store", ""))
        if line.get("pick"):
            offer = offers[line["pick"]["offer"]]
            line.update(package=offer["size"], store=offer["store"], barcode=offer["code"], sku=offer["sku"])
        if row.get("id"):
            line["package_member"] = shop.package_line(row)
        lines.append(line)
    if "selected" in context:
        selected = context["selected"]
        if (cooking or not isinstance(selected, list) or not selected or not all(isinstance(k, str) for k in selected)
                or len(set(selected)) != len(selected)):
            raise ValueError("Choose shopping items to review.")
        keys = set(selected)
        lines = [line for line in lines if line["key"] in keys]
        if len(lines) != len(keys) or any(line["purchased"] for line in lines):
            raise pantry.InventoryConflict("An item changed or was already recorded. Review your purchases.")
    locations = pantry.pantry_storage_location_options_for_view(inventory=inventory)
    result = dict(title=title, lines=lines, lots=balance.lots, locations=locations)
    if cooking:
        for uid, lot in balance.lots.items():
            held = sum(n for ref, n in balance.reserved[uid].items() if ref != context.get("ref"))
            lot["held"] = str(held/Fraction(lot["factor"]))
        result.update(servings=servings, url=source["recipe_url"],
                      planned=[dict(id=s["id"], title=s["recipe_name"], date=s["date_from"])
                               for s in sources if s["recipe_url"] == source["recipe_url"]
                               and s["id"] not in balance.completed and not s.get("error")])
    else:
        from .purchase_receipts import shopping_receipts
        from .receipt_storage import preferences
        receipts = []
        history = pantry.load_receipt_history()
        for receipt in shopping_receipts(history["receipts"], inventory,
                                         pending_hours=preferences(history)["pending_hours"]):
            rid = receipt["receipt_id"]
            for index, candidate in enumerate(receipt["pending_candidates"]):
                link = shop.key(rid, index)
                if link not in balance.ledger.get("receipts", {}):
                    receipts.append(dict(key=link, id=rid, date=receipt.get("purchase_date", ""),
                                         name=candidate.get("product_name", ""), line=candidate.get("raw_line", "")))
        result.update(receipts=receipts)
    result["revision"] = shop.key(inventory.revision, context, result, sources)
    return result


def _amount(row, field="amount"):
    n = pb.number(row.get(field))
    if n < Fraction(1, 1000000):
        raise ValueError("Amount too small to record.")
    return n


def _unit(row, name):
    unit = pb.unit_for(name, _text(row.get("unit"), 40))
    if not unit or unit in ("to taste", "as needed"):
        raise ValueError(f"Choose a recognized measurement for {name}.")
    return unit


def _location(entry, preview):
    location = _text(entry.get("location", ""))
    if location and location not in {v["value"] for v in preview["locations"]}:
        raise ValueError("Choose an available pantry location.")
    return location


def _edit(inventory, ledger, line, entry, operation, kind, preview):
    name = line["name"]
    if kind == "policy":
        sid, value = entry.get("source"), entry.get("value")
        if sid:
            if _text(sid) not in line["intentions"] or value not in ("extra", "stock"):
                raise ValueError("Choose a manual addition.")
        elif value not in ("full", "stock"):
            raise ValueError("Choose how to use pantry stock.")
        ledger.setdefault("policy", {})[sid or line["key"]] = value
        return dict(name=name, policy=value, source=sid or line["key"])
    uid = _text(entry.get("id", ""))
    item = next((it for it in inventory["items"] if it["id"] == uid), None)
    if uid and (uid not in line["lots"] or not item):
        raise ValueError("Choose a current pantry batch.")
    if kind == "correct":
        amount = _amount(entry)
        unit = _unit(entry, name)
        if not item:
            item = pantry.normalize_pantry_item(dict(ingredient_name=name, source="manual",
                                                    storage_location=_location(entry, preview)))
            inventory["items"].append(item)
        before = dict(amount=item["quantity"] if uid else 0, unit=item["unit"])
        if item["unit"] != unit:
            for field in ("package_unit", "package_size"):
                item.pop(field, None)
        item["unit"] = unit
        pb.set_quantity(item, amount)
        return dict(name=name, id=item["id"], before=before, quantity=format_fraction(amount), unit=unit)
    if not item:
        raise ValueError("Choose an inventory batch.")
    before = pb.quantity(item)
    n = _amount(entry)
    if n > before:
        raise ValueError("The amount exceeds this batch.")
    cleanup = inventory.setdefault("cleanup", {"events": {}, "recovery": {}, "shopping": {}})
    pantry_cleanup._remove(inventory, cleanup, dict(kind=kind, items=[dict(id=uid, quantity=float(n))]),
                           pantry_cleanup._now(), active_user_id(), operation)
    if n < before:
        pb.set_quantity(item, before-n)
    return dict(name=name, id=uid, before=format_fraction(before), quantity=format_fraction(n),
                remaining=format_fraction(before-n), unit=item["unit"])


def _purchase(inventory, ledger, line, entry, preview, operation):
    name = line["name"]
    count = _amount(entry, "packages") if entry.get("packages") else 1
    if count != int(count) or count > 9999:
        raise ValueError("Enter a whole number of packages.")
    n = count * _amount(entry)
    unit = _unit(entry, name)
    if n > 10**9:
        raise ValueError("Check the purchased quantity.")
    location = _location(entry, preview)
    receipt = _text(entry.get("receipt", ""))
    matches = {r["key"]: r for r in preview["receipts"]}
    existing = next((it for it in inventory["items"] if it["id"] == receipt and
                     it.get("source_receipt_id") and it["id"] in line["lots"]), None)
    if existing and existing.get("purchase_event"):
        raise pantry.InventoryConflict("This receipt line is already linked to a purchase.")
    if receipt:
        if receipt in ledger.setdefault("receipts", {}) or not (existing or receipt in matches):
            raise pantry.InventoryConflict("This receipt line was already recorded or changed.")
        ledger["receipts"][receipt] = operation
    if existing:
        # A confirmed receipt already increased stock. Associate it without adding a second lot.
        item = existing
        if not item["unit"]:
            item.update(unit=unit)
            pb.set_quantity(item, n)
        elif pb.measure(pb.unit_for(name, item["unit"]))[0] != pb.measure(unit)[0] or (
                pb.quantity(item)*pb.measure(pb.unit_for(name, item["unit"]))[1] != n*pb.measure(unit)[1]):
            raise ValueError("Review the amount on the existing receipt batch.")
    else:
        linked = matches.get(receipt, {})
        item = pantry.normalize_pantry_item(pantry.prepare_pantry_item_for_add(dict(
            ingredient_name=name, unit=unit, quantity=float(n), storage_location=location,
            source="shopping_list", batch_id=uuid.uuid4().hex, purchase_event=operation,
            store=line["store"], barcode=line["barcode"], sku=line["sku"],
            source_receipt_id=linked.get("id", ""), source_receipt_line=linked.get("line", ""),
            receipt_line_key=receipt, purchased_date=linked.get("date", ""))))
        pb.set_quantity(item, n)
        inventory["items"].append(item)
    dim, scale = pb.measure(unit)
    expected, factor = pb.measure(line["unit"])
    if expected == dim and line["protected"] != "0":
        credits = ledger.setdefault("paid", {})
        key = shop.key(line["key"], dim)
        # Satisfy any recipe shortage first. The extra is never counted twice.
        protected = pb.number(line["protected"])*factor
        base = pb.number(line["required"])*factor - protected
        stock_before = Fraction(line["free"])*factor
        if existing and existing["id"] in line["usable"]:
            # The imported lot is already part of the preview's available stock.
            stock_before = max(0, stock_before - n*scale)
        credit = max(0, n*scale - max(0, base-stock_before))
        credits[key] = str(min(protected, Fraction(credits.get(key, "0"))+credit))
    ledger.setdefault("purchased", {})[line["key"]] = operation
    before = after = ""
    if dim == expected and not line["reason"]:
        stock = Fraction(line["physical"])*factor/scale
        before = pb.label(stock, unit)
        after = pb.label(stock if existing else stock+n, unit)
    return dict(name=name, id=item["id"], code=line["barcode"], quantity=format_fraction(n), unit=unit,
                store=line["store"], sku=line["sku"], source_receipt_id=item.get("source_receipt_id",""),
                receipt_line_key=item.get("receipt_line_key",""),
                before=before, after=after,
                packages=int(count), receipt=receipt, linked=bool(existing), key=line["key"])


def _consume(inventory, line, entry, preview, operation):
    unit = _unit(entry, line["name"])
    n = _amount(entry)
    dimension, factor = pb.measure(unit)
    uid = _text(entry.get("id", ""))
    ids = [uid] if uid else line["usable"]
    if not ids or uid and uid not in preview["lots"]:
        raise ValueError("Choose an available pantry batch or skip this ingredient.")
    if uid and unit in pb.PACKAGES:
        # Picking a specific package allows entering the fraction of that package used.
        selected = preview["lots"][uid]
        if unit == pb.unit_for(selected["name"], selected["unit"]):
            dimension, factor = selected["dimension"], Fraction(selected["factor"])
    due = n*factor
    changes = []
    for batch in ids:
        lot = preview["lots"][batch]
        if lot["expired"] or lot["dimension"] != dimension:
            raise ValueError("Review the inventory condition and units before cooking.")
        item = next((r for r in inventory["items"] if r["id"] == batch), None)
        if not item:
            continue
        ratio = Fraction(lot["factor"])
        stock = pb.quantity(item)
        held = Fraction(lot["held"]) if entry.get("allow_reserved") != "yes" else 0
        take = min(due/ratio, stock-held)
        if take <= 0:
            continue
        due -= take * ratio
        pb.set_quantity(item, stock-take)
        if stock == take:
            item["status"] = "used"
        changes.append(dict(id=batch, name=lot["name"], before=format_fraction(stock),
                            used=format_fraction(take), remaining=format_fraction(stock-take), unit=lot["unit"]))
        if not due:
            break
    if due:
        raise ValueError(f"Not enough unreserved stock for {line['name']}. Adjust the amount, substitute or skip.")
    remaining = sum(pb.quantity(item)*Fraction(preview["lots"][item["id"]]["factor"])
                    for item in inventory["items"] if item["id"] in ids)
    return dict(name=line["name"], quantity=format_fraction(n), unit=unit, batches=changes,
                before=pb.label(remaining/factor+n, unit), after=pb.label(remaining/factor, unit))


def execute(body, *, trip_replacements=None):
    action = body.get("action")
    inventory = pantry.load_pantry_inventory()
    if action == "review":
        return review(body.get("context"), inventory)
    if action not in ("purchase", "cook", "policy", "correct", "used", "waste"):
        raise ValueError("Choose a pantry action.")
    operation = _text(body.get("operation"))
    if not re.fullmatch("[A-Za-z0-9-]{16,80}", operation):
        raise ValueError("Reopen the confirmation.")
    ledger = inventory.setdefault("reconciliation", {})
    events = ledger.setdefault("events", {})
    if operation in events:
        if events[operation]["request"] != shop.key(body):
            raise pantry.InventoryConflict("This confirmation was already used.")
        return dict(event=events[operation], replay=True)
    context = body.get("context")
    preview = review(context, inventory)
    if body.get("revision") != preview["revision"]:
        raise pantry.InventoryConflict("Your list, meal plan or pantry changed. Review the latest amounts.")
    if (action == "cook") != ("servings" in preview):
        raise ValueError("Review the correct shopping list or meal.")
    rows = {r["key"]: r for r in preview["lines"]}
    entries = body.get("entries")
    if not isinstance(entries, list) or not entries or len(entries) > len(rows):
        raise ValueError("Select at least one item with an amount.")
    if len(entries) > 1 and action not in ("purchase", "cook"):
        raise ValueError("Edit one batch at a time.")
    changes = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("Invalid item.")
        line = rows.pop(_text(entry.get("key")), None)
        if not line:
            raise ValueError("Review the selected items.")
        if action == "cook":
            changes.append(_consume(inventory, line, entry, preview, operation))
        elif action == "purchase":
            if trip_replacements and line["key"] in trip_replacements:
                # The substitute satisfies the list line but must not inherit the
                # original item's barcode, existing stock or recipe allocation.
                line = dict(line, name=trip_replacements[line["key"]], store="", sku="",
                            barcode="", lots=[], protected="0", reason="Substitution")
            changes.append(_purchase(inventory, ledger, line, entry, preview, operation))
        else:
            changes.append(_edit(inventory, ledger, line, entry, operation, action, preview))
    event = dict(kind=action, request=shop.key(body), timestamp=pantry.now_iso(), user=active_user_id(),
                 title=preview["title"], lines=changes, list=context.get("list"))
    if action == "cook":
        event.update(ref=context.get("ref"), url=preview["url"], servings=preview["servings"])
        if context.get("ref"):
            ledger.setdefault("completed", {})[context["ref"]] = operation
    events[operation] = event
    pantry.save_pantry_inventory(inventory)
    g.pantry_change_label = dict(purchase="Record purchases", cook="Cook "+preview["title"],
                                 policy="Change pantry allocation", correct="Correct stock",
                                 used="Record usage", waste="Record waste")[action]
    return dict(event=event)
