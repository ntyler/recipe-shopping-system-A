"""Account-scoped previews and reversible lot edits. Never edit a recipe to refill stock."""
from collections import Counter, defaultdict
from contextlib import nullcontext
from copy import deepcopy
from datetime import date, timedelta
from fractions import Fraction
import math

from flask import current_app
from itsdangerous import BadSignature, URLSafeTimedSerializer

from . import history_workspaces as history, workspace_history as journal
from . import pantry_balance as balance, pantry_service as pantry, pantry_cleanup as cleanup
from . import shopping_editor as editor, shopping_totals as totals, shopping_workspace as shop
from . import meal_plan_service as meals, storage_service
from .file_lock_service import workspace_write_lock
from .recipe_quantity_service import format_fraction

LABELS = {
    "quantity": "Adjusted quantities",
    "expiration": "Updated expiration dates",
    "opened": "Marked opened",
    "frozen": "Marked frozen",
    "cart": "Pantry restocking",
}


def _unit(item):
    return balance.unit_for(item["ingredient_name"], item["unit"])


def _stock_key(item):
    # Targets follow the same product across purchases, never just a lot ID.
    unit = _unit(item)
    name = balance.identity(balance.compatible_name(item["ingredient_name"]))
    product = item.get("barcode") or item.get("sku") or item.get("product_id") or ""
    if not product and item.get("product_name"):
        label = balance.identity(item["product_name"])
        product = label if label != name else ""
    return shop.key(
        name,
        product,
        item.get("master_ingredient_id") or item.get("ingredient_id") or "",
        totals.key(item.get("brand", "")),
        balance.measure(unit)[0] if unit else item["unit"],
        item.get("package_size"),
        item.get("package_unit"),
    )


def _usable(item, today):
    return (
        item["status"] != "used"
        and item["quantity"] > 0
        and pantry.pantry_item_lifecycle_status(item, today)["urgency"] != "expired"
    )


def low_stock(inventory, today):
    targets = inventory.get("restock_targets", {})
    if not targets:
        return []
    available = defaultdict(Fraction)
    keys = {}
    for item in inventory["items"]:
        uid = _stock_key(item)
        if uid in targets and item["status"] != "used":
            keys[item["id"]] = uid
            if _usable(item, today):
                available[uid] += balance.quantity(item) * balance.measure(_unit(item))[1]
    return [item for item, uid in keys.items() if available[uid] < Fraction(targets[uid])]


def _date(raw, today=None):
    try:
        day = date.fromisoformat(raw)
    except (ValueError, TypeError):
        raise ValueError("Choose a valid date.") from None
    if today and day > today:
        raise ValueError("Choose today or an earlier date.")
    return day


def _adjust(item, mode, value):
    unit = _unit(item)
    raw = editor._text(value, "amount", 60)
    n, other = totals._parse(raw, item["ingredient_name"]) or (None, None)
    if not n or n <= 0:
        raise ValueError("Use a positive amount. Use Used up or Remove entry to clear a lot.")
    old = balance.quantity(item)
    if mode == "multiply":
        if other:
            raise ValueError("Enter a multiplier without a unit.")
        n *= old
    elif mode in ("set", "increase", "decrease", "individual"):
        if other:
            dim, factor = balance.measure(unit)
            if not unit or balance.measure(other)[0] != dim:
                raise ValueError(f"Use a compatible unit for {item['ingredient_name']}.")
            n *= balance.measure(other)[1] / factor
        if mode in ("increase", "decrease"):
            n = old + (n if mode == "increase" else -n)
    else:
        raise ValueError("Choose a quantity action.")
    if n <= 0 or n > 10**9:
        raise ValueError("Keep the amount above zero and within 1 billion. Review empty lots under Used up.")
    if unit == "each" and n.denominator != 1:
        raise ValueError("Use whole numbers for counted items.")
    if n != old:
        balance.set_quantity(item, n)
    suffix = item["unit"]
    return [f"{format_fraction(q)} {suffix}".strip() for q in (old, n)]


def _edit(stock, items, action, options, today):
    mode = options.get("mode")
    locations = pantry.pantry_storage_locations(inventory=stock)
    changes = []
    for item in items:
        if item["status"] == "used":
            raise ValueError("Deselect used items before editing inventory.")
        value = options.get("values", {}).get(item["id"]) if mode == "individual" else options.get("value")
        if action == "quantity":
            old, new = _adjust(item, mode, value)
        elif action == "expiration":
            old = item["expiration_date"]
            if mode == "clear":
                new = ""
            elif mode == "extend":
                if (
                    not old
                    or not isinstance(value, str)
                    or not value.isdecimal()
                    or not 0 < int(value) <= 36500
                ):
                    raise ValueError("Enter positive days and select only items with an expiration date.")
                try:
                    new = (_date(old) + timedelta(days=int(value))).isoformat()
                except OverflowError:
                    raise ValueError("That date is out of range.") from None
            elif mode in ("set", "individual"):
                new = _date(value).isoformat()
            else:
                raise ValueError("Choose a date action.")
            item["expiration_date"] = new
            old, new = old or "No date", new or "Clear date"
        else:
            when = _date(value, today)
            if item["purchased_date"] and when < _date(item["purchased_date"]):
                raise ValueError("The date precedes a purchase. Check the selected items.")
            field = action + "_date"
            old = item[field] or "Not recorded"
            new = when.isoformat()
            if action == "opened":
                if item["status"] == "frozen" or item["storage_location"] == "freezer":
                    raise ValueError("Review frozen items separately before marking them opened.")
                item.update(opened_date=new, status="opened", reminder_dismissed_until="")
                if not item["storage_location"]:
                    item["storage_location"] = "fridge"
                prior = item["expiration_date"]
                item.update(pantry.apply_lifecycle_suggestions(item, today, overwrite=False))
                if not prior and item["expiration_date"]:
                    new += " · Use by " + item["expiration_date"]
            else:
                location = options.get("location")
                if location not in locations or location in ("pantry", "fridge", "counter", "unknown"):
                    raise ValueError("Select a freezer location.")
                if item["opened_date"] and when < _date(item["opened_date"]):
                    raise ValueError("Freezing cannot precede the recorded opening date.")
                old += " · " + (pantry.storage_location_label(item["storage_location"]) or "Unset")
                item.update(
                    frozen_date=new, status="frozen", storage_location=location, reminder_dismissed_until=""
                )
                new += " · " + pantry.storage_location_label(location)
        if old != new:
            item["last_updated"] = pantry.now_iso()
        changes.append(dict(id=item["id"], name=item["ingredient_name"], before=old, after=new))
    return changes


def _cart_rows(inventory):
    data = shop.workspace(include_amounts=True, review_list="current")
    shop.hydrate_cart(data)
    rows = balance.cart_rows(data)
    account = balance.reconcile(rows, "current", inventory=inventory)
    return rows, account


def _cart_credit(row, dim, factor):
    """Use the actual outstanding Buy amount. Only its non-recipe share refills shelves."""
    p = row["pantry"]
    if p["purchased"]:
        return Fraction(), Fraction()
    # An expired lot can flag a cart row for review even though its entire
    # quantity is an explicit, unpaid refill independent of pantry stock.
    if ("check" in p["filters"] and p["required"] and p["required"] == p["protected"]
            and not p["paid"] and row.get("sources")
            and all(s.get("addition", {}).get("restock_key") for s in row["sources"])
            and balance.measure(p["unit"])[0] == dim):
        refill = balance.number(p["required"]) * balance.measure(p["unit"])[1] / factor
        return refill, refill
    if "check" in p["filters"] or balance.measure(p["unit"])[0] != dim:
        raise ValueError("Check the cart amount or unit before choosing an additional quantity.")
    scale = balance.measure(p["unit"])[1] / factor
    buy = balance.number(p["amount"], zero=True) * scale
    if p["packages"] is not None:
        buy = p["packages"] * balance.number(p["per_package"]) * scale
    linked = [s for s in row.get("sources", []) if balance.linked_source(s)]
    if not linked:
        return buy, buy
    manual = Fraction()
    for source in row["sources"]:
        if source in linked:
            continue
        pair = totals._parse(source["quantity"], row["name"])
        if not pair or balance.measure(pair[1] or "each")[0] != dim:
            raise ValueError("Check the mixed cart quantities.")
        manual += pair[0] * balance.measure(pair[1] or "each")[1] / factor
    needed = balance.number(p["required"], zero=True) * scale
    allocated = min(
        Fraction(p["free"]) * scale, max(0, needed - balance.number(p["protected"], zero=True) * scale)
    )
    return buy, max(Fraction(), buy - max(0, needed - manual - allocated))


def _restock(stock, items, cart, options, today, suggest):
    from .food_rules_service import shopping_rules, shopping_item_food_rule_status

    rows, account = _cart_rows(stock)
    rules = shopping_rules()
    by_product = defaultdict(list)
    for lot in stock["items"]:
        by_product[_stock_key(lot)].append(lot)
    products = {_stock_key(item): item for item in items}
    values = options.get("values", {})
    if set(values) - products.keys():
        raise pantry.InventoryConflict("The selected products changed. Review your pantry.")
    lines, additions = [], []
    names = {}
    for uid, item in products.items():
        source = item["ingredient_name"]
        names[uid] = totals.purchase_mapping_for_item(source, cart["state"])["buy_as"]
    counts = Counter(balance.identity(name) for name in names.values())
    for uid, item in products.items():
        value = values.get(uid, {})
        if not isinstance(value, dict):
            raise ValueError("Review the selected quantities.")
        if value.get("skip") is True:
            continue
        name = names[uid]
        unit = _unit(item)
        dim, factor = balance.measure(unit)
        lots = by_product[uid]
        ids = {i["id"] for i in lots}
        available = sum(
            (balance.quantity(i) * balance.measure(_unit(i))[1] / factor for i in lots if _usable(i, today)),
            Fraction(),
        )
        reserved = sum(
            (sum(account.reserved[i].values()) + account.linked_assigned[i] for i in ids), Fraction()
        )
        package = unit in balance.PACKAGES
        if package and item.get("package_size") and item.get("package_unit"):
            try:
                pack_unit = balance.unit_for(name, item["package_unit"])
                dim, size_factor = balance.measure(pack_unit)
                factor = balance.number(item["package_size"]) * size_factor
            except ValueError:
                dim = ""
        free = max(Fraction(), available - reserved / factor)
        buy = credit = Fraction()
        warnings = []
        mapped = balance.identity(name) != balance.identity(item["ingredient_name"])
        separate = mapped or counts[balance.identity(name)] > 1
        if separate or not unit or not dim:
            warnings.append("Verify the product and unit. Enter the amount to add.")
        matching = []
        for row in rows:
            p = row["pantry"]
            if not (ids.intersection(p["lots"]) or balance.identity(name) == balance.identity(p["name"])):
                continue
            matching.append(row)
            try:
                if (
                    set(p["usable"]) - ids
                    or row.get("sku")
                    and row["sku"] != item.get("sku")
                    or any(
                        s.get("addition", {}).get("restock_key", uid) != uid for s in row.get("sources", [])
                    )
                ):
                    raise ValueError("Multiple products match. Verify the amount to add.")
                total, unused = _cart_credit(row, dim, factor)
                buy += total
                credit += unused
            except ValueError as error:
                separate = True
                warnings.append(str(error))
        if any(shopping_item_food_rule_status(lot, rules)["needs_review"] for lot in lots):
            warnings.append("Review your food rules before adding this product.")
        target = stock.get("restock_targets", {}).get(uid)
        target = Fraction(target) / balance.measure(unit)[1] if target else None
        if "target" in value:
            raw = value["target"]
            if raw and not unit:
                raise ValueError("Set a known inventory unit before saving a target.")
            target = balance.number(raw) if raw else None
            if target is not None:
                stock.setdefault("restock_targets", {})[uid] = str(target * balance.measure(unit)[1])
            elif "restock_targets" in stock:
                stock["restock_targets"].pop(uid, None)
        suggestion = None
        if target is not None and not warnings:
            suggestion = max(Fraction(), target - free - credit)
            if package or unit == "each":
                suggestion = Fraction(math.ceil(suggestion))
        raw = value.get("amount", "")
        auto = raw == ""
        amount = suggestion if auto else balance.number(raw, zero=True)
        if auto and "target" in value and target is None:
            amount = Fraction()
        if amount is None and not suggest:
            raise ValueError(f"Enter a quantity for {name} or exclude it from this review.")
        add_unit = unit or value.get("unit", "")
        if amount and not suggest:
            if not add_unit or not isinstance(add_unit, str):
                raise ValueError(f"Enter a unit for {name}.")
            canonical = balance.unit_for(name, add_unit)
            if (canonical == "each" or canonical in balance.PACKAGES) and amount.denominator != 1:
                raise ValueError(f"Use whole items or packages for {name}.")
            addition = dict(
                name=name,
                amount=format_fraction(amount),
                unit=add_unit,
                mode="separate" if separate else "combine",
                pantry_intent="extra",
            )
            editor._entry(addition)
            additions.append((uid, addition))
        required = [r["pantry"]["need"] for r in matching]
        label = item["product_name"] or item["ingredient_name"]
        brand = str(item.get("brand") or "")
        if brand and brand.casefold() not in label.casefold():
            label = brand + " " + label
        lines.append(
            dict(
                id=uid,
                name=name,
                product=label,
                unit=unit,
                below_target=target is not None and free < target,
                has_credit=bool(credit and target is not None and free < target),
                has_stock=bool(available),
                in_cart=any(not row["pantry"]["purchased"] for row in matching),
                have=balance.label(available, unit),
                free=balance.label(free, unit),
                need=" + ".join(required) or "0",
                cart=balance.label(buy, unit)
                if not separate
                else " + ".join(r["pantry"]["buy"] or "Check" for r in matching) or "0",
                target=format_fraction(target) if target else "",
                suggestion=format_fraction(suggestion) if suggestion is not None else "",
                before="In cart · " + (" + ".join(r["pantry"]["buy"] or "Check" for r in matching) or "0"),
                after=("Add " + balance.label(amount, add_unit) if amount else "Skip purchase"),
                warning=" ".join(dict.fromkeys(warnings)),
            )
        )
    return lines, additions


def _stage_cart(cart, additions, *, purchase_lines=None):
    draft = deepcopy(cart)
    doc = history._unproject(draft["plans"])
    current = next((r for r in doc["lists"] if r["id"] == "current"), None)
    if not current:
        current = dict(id="current", name="Current shopping list", contributions=[], checked={})
        doc["lists"].append(current)
    editor.edit_list(doc, current, draft["items"], {}, dict(additions=[a for _, a in additions]))
    sources = current["contributions"][-len(additions) :]
    for index, (source, (uid, _)) in enumerate(zip(sources, additions)):
        if purchase_lines:
            source["items"][0]["purchase_lines"] = [purchase_lines[index]]
        source["recipe_name"] = "Purchase History" if purchase_lines else "Pantry restocking"
        source["items"][0]["restock_key"] = uid
    draft["plans"] = history._project(doc)
    return draft


def _save(before, stock, cart, after):
    if cart != after:
        history._save_shopping(cart, after)
    try:
        if before != stock:
            pantry.save_pantry_inventory(stock)
    except Exception:
        if cart != after:
            history._save_shopping(after, cart)
        raise


def restore(payload, undo):
    with history.lock("shopping"):
        inventory = pantry.load_pantry_inventory()
        result = history._apply(history._project(inventory), payload["changes"], undo)
        cart = history.read("shopping")
        after = history._apply(cart, payload["restock"], undo)
        _save(inventory, history._unproject(result, inventory), cart, after)
        return {"cart": True}


def execute(body, today):
    owner = storage_service.active_user_id()
    action, stage = body.get("action"), body.get("stage")
    stages = ("suggest", "review", "apply") if action == "cart" else ("review", "apply")
    if not owner or not isinstance(action, str) or action not in LABELS or stage not in stages:
        raise ValueError("Choose a pantry action.")
    ids = cleanup._ids(body.get("ids"))
    options = body.get("options", {})
    if not isinstance(options, dict) or not isinstance(options.get("values", {}), dict):
        raise ValueError("Review the selected items.")
    applying = stage == "apply"
    signer = URLSafeTimedSerializer(current_app.secret_key, salt="pantry-selection")
    with workspace_write_lock("edit-history", timeout_seconds=5) if applying else nullcontext(), (
        history.lock("shopping") if action == "cart" else nullcontext()
    ), (meals.MEAL_PLAN_LOCK if action == "cart" else nullcontext()):
        before = pantry.load_pantry_inventory()
        stock = deepcopy(before)
        items = pantry._selected_pantry_items(stock["items"], set(ids))
        if not items or before.revision != body.get("revision"):
            raise pantry.InventoryConflict("Inventory changed. Refresh and select the items again.")
        cart = after = None
        if action == "cart":
            cart = history.read("shopping")
            lines, additions = _restock(stock, items, cart, options, today, stage == "suggest")
            if stage == "suggest":
                return dict(lines=lines)
            after = _stage_cart(cart, additions) if additions else cart
        else:
            lines = _edit(stock, items, action, options, today)
        if not lines or stock == before and cart == after:
            raise ValueError("No changes to save.")
        stamp = shop.key(owner, journal._owner(), action, ids, options, before.revision, cart, lines, today)
        if not applying:
            return dict(lines=lines, token=signer.dumps(stamp))
        try:
            valid = signer.loads(str(body.get("token", "")), max_age=1800) == stamp
        except BadSignature:
            valid = False
        if not valid:
            raise pantry.InventoryConflict("The selection or cart changed. Review the changes again.")
        _save(before, stock, cart, after)
        # Capture only this operation, even if another writer edits a lot immediately after save.
        changes = list(history._changes(history._project(before), history._project(stock)))
        payload = {"changes": changes}
        if cart != after:
            payload["restock"] = list(history._changes(cart, after))
        label = LABELS[action] + f" · {len(lines)} item" + ("s" if len(lines) != 1 else "")
        journal.record("pantry", "", "Pantry", label, payload, bulk=len(lines) > 1)
        return dict(message=label, shopping_changed=cart != after)
