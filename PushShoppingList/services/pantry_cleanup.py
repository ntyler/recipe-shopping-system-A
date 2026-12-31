"""Pantry stock changes, recoverable snapshots and disposal history share one write."""
import os
import uuid
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from PushShoppingList.services import pantry_service as pantry, storage_service


def _retention_days():
    try:
        days = int(os.getenv("PANTRY_TRASH_RETENTION_DAYS", "30"))
    except ValueError:
        return 30
    return days if 0 < days <= 365000 else 30


RETENTION_DAYS = _retention_days()
UNDO_SECONDS = 10
REASONS = {
    "used": [],
    "waste": ["Expired", "Spoiled", "Mold", "Damaged", "Opened too long", "Prepared too much",
              "Purchased too much", "Did not like", "Food safety concern", "Other"],
    "correction": ["Duplicate entry", "Incorrect receipt import", "Incorrect quantity",
                   "Incorrect product", "Added by mistake", "Other"],
}
HISTORY_FIELDS = ("ingredient_name", "product_name", "barcode", "product_id", "category", "store_section",
                  "store", "unit", "purchased_date", "opened_date", "expiration_date", "storage_location",
                  "source_receipt_id", "source", "batch_id", "purchase_price", "purchase_quantity",
                  "purchase_unit", "currency", "history_origin", "receipt_line_key")


def _now():
    return datetime.now(timezone.utc)


def _number(value):
    try:
        number = Decimal(str(value))
        if number.is_finite() and Decimal("0.000001") <= number <= 10**12 and Decimal(str(float(number))) == number:
            return number
    except (InvalidOperation, ValueError, OverflowError):
        pass
    raise ValueError("Enter a valid positive quantity.")


def _amount(quantity, item):
    amount = _number(quantity)
    if item["unit"].lower() in {"pcs", "pc", "pieces", "piece", "each", "ea", "count", "ct"}:
        if amount != int(amount):
            raise ValueError("Enter a whole number for counted items.")
    return amount


def _value(item, amount):
    if str(item.get("purchase_unit") or "").lower() != item["unit"].lower():
        return None
    try:
        total = _number(item.get("purchase_price"))
        quantity = _number(item.get("purchase_quantity"))
    except ValueError:
        return None
    if _number(item["quantity"]) > quantity:
        return None
    return float((total * amount / quantity).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _locations(inventory):
    return set(inventory["storage_locations"]) | {i["storage_location"] for i in inventory["items"]}


def _missing_location(item, locations):
    return item["storage_location"] not in ("", "unknown") and item["storage_location"] not in locations


def _expire(ledger, now):
    changed = False
    for event_id in list(ledger["recovery"]):
        event = ledger["events"][event_id]
        if now >= datetime.fromisoformat(event["recover_until"]):
            del ledger["recovery"][event_id]
            event["deleted_at"] = now.isoformat()
            changed = True
    for operation, entry in list(ledger["shopping"].items()):
        if now >= datetime.fromisoformat(entry["until"]):
            del ledger["shopping"][operation]
            changed = True
    return changed


def maintain(user_id=None):
    """Run on pantry load and in the existing daily reminder job, even without reminders."""
    inventory = pantry.load_pantry_inventory(user_id)
    ledger = inventory.get("cleanup")
    if ledger and _expire(ledger, _now()):
        try:
            pantry.save_pantry_inventory(inventory, user_id)
        except pantry.InventoryConflict:
            return pantry.load_pantry_inventory(user_id)
    return inventory


def workspace(inventory):
    ledger = inventory.get("cleanup", {})
    locations = _locations(inventory)
    trash = []
    for key, item in ledger.get("recovery", {}).items():
        event = ledger["events"][key]
        if event["kind"] == "used":
            continue
        trash.append({
            **{k: event[k] for k in ("id", "kind", "quantity", "reason", "notes", "removed_at",
                                     "recover_until", "waste_value")},
            **{k: item[k] for k in ("ingredient_name", "product_name", "unit", "storage_location",
                                    "expiration_date", "store_section", "source_receipt_id")},
            "image_url": item.get("image_url") or pantry.recovered_pantry_item_image_url(item),
            "storage_location_label": pantry.storage_location_label(item["storage_location"]),
            "needs_location": _missing_location(item, locations),
            "currency": item.get("currency", ""),
        })
    return {"revision": inventory.revision, "trash": trash, "retention_days": RETENTION_DAYS,
            "reasons": REASONS, "undo_seconds": UNDO_SECONDS}


def _ids(values):
    if (not isinstance(values, list) or not values
            or any(not isinstance(v, str) or not v.strip() for v in values)
            or len(set(values)) != len(values)):
        raise ValueError("Select one or more distinct items.")
    return values


def _remove(inventory, ledger, request, now, owner, operation):
    rows = request.get("items")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("Invalid selection.")
    ids = _ids([row.get("id") for row in rows])
    items = pantry._selected_pantry_items(inventory["items"], set(ids))
    if not items:
        raise pantry.InventoryConflict("The inventory changed. Refresh your selection.")
    kind = request.get("kind")
    reason, notes = request.get("reason", ""), request.get("notes", "")
    if not isinstance(kind, str) or kind not in REASONS or (reason and reason not in REASONS[kind]):
        raise ValueError("Choose a valid removal type and reason.")
    if not isinstance(notes, str) or len(notes) > 500 or not isinstance(reason, str):
        raise ValueError("Enter a short reason and up to 500 characters of notes.")
    lifetime = timedelta(seconds=UNDO_SECONDS) if kind == "used" else timedelta(days=RETENTION_DAYS)
    by_id = {i["id"]: i for i in items}
    replacements = []
    for row in rows:
        item = by_id[row["id"]]
        stock = _number(item["quantity"])
        amount = _amount(row.get("quantity"), item)
        if amount > stock:
            raise ValueError("The quantity exceeds the available stock.")
        if item["status"] == "used" and kind != "correction":
            raise ValueError("This item was already used. Choose Remove Entry to correct it.")
        if row.get("replace") is True:
            replacements.append((item, _amount(row.get("replacement_quantity", amount), item)))
        key = uuid.uuid4().hex
        quantity = pantry.parse_quantity(amount)
        ledger["events"][key] = {
            **{k: item[k] for k in HISTORY_FIELDS if k in item},
            "id": key, "user_id": owner, "operation": operation, "inventory_id": item["id"],
            "kind": kind, "reason": reason, "notes": notes.strip(), "quantity": quantity,
            "removed_at": now.isoformat(), "recover_until": (now + lifetime).isoformat(),
            "waste_quantity": quantity if kind == "waste" else 0,
            "waste_value": _value(item, amount) if kind == "waste" else None,
        }
        ledger["recovery"][key] = {**item, "quantity": quantity}
        item["quantity"] = pantry.parse_quantity(_number(stock - amount)) if amount < stock else 0
        item["last_updated"] = now.isoformat()
    inventory["items"] = [i for i in inventory["items"] if i["id"] not in by_id or i["quantity"]]
    return replacements


def _restore_item(inventory, snapshot, now):
    # A new purchase with the same name must never absorb a different batch.
    original = next((i for i in inventory["items"] if i["id"] == snapshot["id"]), None)
    if original is not None:
        if all(original.get(k) == v for k, v in snapshot.items() if k not in ("quantity", "last_updated")):
            total = _number(original["quantity"]) + _number(snapshot["quantity"])
            original.update(quantity=pantry.parse_quantity(_number(total)), last_updated=now.isoformat())
            return
        snapshot["id"] = uuid.uuid4().hex
    inventory["items"].append(snapshot)


def _recover(inventory, ledger, request, now):
    action = request["action"]
    if action == "undo":
        events = [e for e in ledger["events"].values() if e["operation"] == request.get("operation")]
        if not events or now >= datetime.fromisoformat(events[0]["removed_at"]) + timedelta(seconds=UNDO_SECONDS):
            raise ValueError("Undo has expired.")
        ids = [e["id"] for e in events]
    else:
        ids = _ids(request.get("ids"))
        if action == "purge" and request.get("confirm") is not True:
            raise ValueError("Confirm permanent deletion first.")
    locations = _locations(inventory)
    choices = request.get("locations", {})
    if not isinstance(choices, dict):
        raise ValueError("Choose a valid location.")
    for key in ids:
        snapshot = ledger["recovery"].pop(key, None)
        event = ledger["events"].get(key)
        if not snapshot or (action != "undo" and event["kind"] == "used"):
            raise pantry.InventoryConflict("Trash changed. Refresh and select the items again.")
        if action == "purge":
            event["deleted_at"] = now.isoformat()
            continue
        if _missing_location(snapshot, locations):
            location = choices.get(key)
            if not isinstance(location, str) or not location or location not in locations:
                raise ValueError("Choose a replacement for the missing location.")
            snapshot["storage_location"] = location
        _restore_item(inventory, snapshot, now)
        event.update(restored_at=now.isoformat(), waste_quantity=0, waste_value=None)
    return len(ids)


def _commit_shopping(inventory, operation, replacements, now):
    """Write only new list lines. Compensate list writes if the stock commit fails."""
    from PushShoppingList.services import shopping_list_service as shopping, item_state_service as states
    from PushShoppingList.services.food_rules_service import shopping_rules, shopping_item_food_rule_status

    ledger = inventory["cleanup"]
    warnings = []
    with shopping.SHOPPING_LIST_LOCK:
        previous = shopping.load_items()
        previous_state = states.load_item_state()
        lines, state = previous[:], deepcopy(previous_state)
        if replacements:
            rules = shopping_rules()
            added = {}
            existing = {line.casefold() for line in lines}
            for item, amount in replacements:
                name = shopping.normalize_ingredient_for_shopping_list(item["ingredient_name"])
                key = " ".join(name.lower().split())
                if not name or "\n" in name or name.startswith("==="):
                    raise ValueError("Use a valid shopping item name.")
                check = shopping_item_food_rule_status(item, rules)
                if check["needs_review"]:
                    warnings.append(f"{name} skipped for food rule review.")
                    continue
                if name.casefold() in existing:
                    warnings.append(f"{name} already on list.")
                    continue
                prior = state.get(key)
                added[key] = {"name": name, "prior": prior}
                qty = f"{pantry.parse_quantity(amount)} {item['unit']}".strip()
                state[key] = {**(prior or {}), "manual_qty": qty}
                added[key]["after"] = state[key]
                lines.append(name)
                existing.add(name.casefold())
        else:
            record = ledger["shopping"].pop(operation)
            # A list edit (including a remove and re-add) breaks ownership of a line.
            if (not shopping.SHOPPING_LIST_FILE.exists() or
                    shopping.SHOPPING_LIST_FILE.stat().st_mtime_ns != record["mtime"]):
                warnings.append("The shopping list changed, so it was left intact.")
            else:
                for key, change in record["added"].items():
                    if state.get(key) != change["after"] or change["name"] not in lines:
                        warnings.append("Edited shopping item kept.")
                        continue
                    lines.remove(change["name"])
                    if change["prior"] is None:
                        state.pop(key)
                    else:
                        state[key] = change["prior"]
        changed = lines != previous
        try:
            if changed:
                shopping.save_items(lines, preserve_plan_contributions=True)
                states.save_item_state(state)
                if replacements:
                    ledger["shopping"][operation] = {
                        "until": (now + timedelta(seconds=UNDO_SECONDS)).isoformat(),
                        "mtime": shopping.SHOPPING_LIST_FILE.stat().st_mtime_ns, "added": added,
                    }
            pantry.save_pantry_inventory(inventory)
        except Exception:
            if changed:
                shopping.save_items(previous, preserve_plan_contributions=True)
                states.save_item_state(previous_state)
            raise
    return changed, warnings


def apply(request):
    owner = storage_service.active_user_id()
    if not owner:
        raise PermissionError("Sign in to manage pantry items.")
    inventory = pantry.load_pantry_inventory()
    if not isinstance(request, dict) or request.get("revision") != inventory.revision:
        raise pantry.InventoryConflict("The inventory changed. Refresh and review your selection.")
    ledger = inventory.setdefault("cleanup", {"events": {}, "recovery": {}, "shopping": {}})
    now = _now()
    _expire(ledger, now)
    action = request.get("action")
    operation = uuid.uuid4().hex
    replacements = []
    if action == "remove":
        replacements = _remove(inventory, ledger, request, now, owner, operation)
        count = len(request["items"])
    elif action in ("restore", "undo", "purge"):
        count = _recover(inventory, ledger, request, now)
        if action == "undo":
            operation = request["operation"]
    else:
        raise ValueError("Unknown pantry action.")
    changed, warnings = False, []
    if replacements or (action == "undo" and operation in ledger["shopping"]):
        changed, warnings = _commit_shopping(inventory, operation, replacements, now)
    else:
        pantry.save_pantry_inventory(inventory)
    return {"ok": True, "count": count, "operation": operation, "warnings": warnings,
            "shopping_changed": changed, "undo_seconds": UNDO_SECONDS}


def remove_legacy(ids, kind, user_id=None, guest_session_id=None):
    inventory = pantry.load_pantry_inventory(user_id, guest_session_id)
    ledger = inventory.setdefault("cleanup", {"events": {}, "recovery": {}, "shopping": {}})
    items = {i["id"]: i for i in inventory["items"]}
    rows = [{"id": key, "quantity": items.get(key, {}).get("quantity")} for key in ids]
    try:
        _remove(inventory, ledger, {"kind": kind, "items": rows}, _now(),
                user_id or storage_service.active_user_id(), uuid.uuid4().hex)
        pantry.save_pantry_inventory(inventory, user_id, guest_session_id)
    except ValueError as exc:
        return {"ok": False, "deleted_count": 0, "requested_count": len(ids), "error": str(exc)}
    return {"ok": True, "deleted_count": len(ids), "requested_count": len(ids)}
