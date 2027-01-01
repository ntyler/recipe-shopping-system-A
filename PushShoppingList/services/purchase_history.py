"""Purchase history, receipt associations and reviewed additions to lists or inventory."""
from collections import Counter, defaultdict
from contextlib import nullcontext
from copy import deepcopy
from fractions import Fraction
import math
import uuid

from flask import current_app
from itsdangerous import BadSignature, URLSafeTimedSerializer

from . import history_workspaces as history, workspace_history as journal
from . import pantry_balance as balance, pantry_service as pantry, pantry_selection as refill
from . import shopping_workspace as shop, shopping_editor as editor, shopping_totals as totals
from . import shopping_trip_service as trips, meal_plan_service as meals, pantry_receipts, pantry_cleanup
from .file_lock_service import workspace_write_lock
from .recipe_quantity_service import format_fraction

PRODUCT = (
    "barcode",
    "upc",
    "gtin",
    "sku",
    "product_id",
    "brand",
    "master_ingredient_id",
    "purchase_price",
    "currency",
    "source_receipt_id",
    "receipt_line_key",
    "source_receipt_line",
    "product_name",
    "ingredient_name",
    "store",
)


def receipt_snapshot(item):
    # Remaining stock is never evidence of the originally purchased amount.
    return dict(
        _fields(item),
        id=item["id"],
        name=item.get("product_name") or item["ingredient_name"],
        store_section=item.get("store_section") or item.get("category") or "",
        quantity=item.get("purchase_quantity") or "",
        unit=item.get("purchase_unit") or "",
    )


def _fields(item):
    return {k: item[k] for k in PRODUCT if item.get(k) is not None}


def receipt_lines(inventory):
    result = defaultdict(dict)
    ledger = inventory.get("reconciliation", {})
    for line in ledger.get("receipt_lines", {}).values():
        result[line["source_receipt_id"]][line["id"]] = line
    for event in ledger.get("events", {}).values():
        if event["kind"] == "purchase":
            for line in event["lines"]:
                if line.get("source_receipt_id"):
                    result[line["source_receipt_id"]].setdefault(line["id"], line)
    # Older receipt uploads did not save snapshots. Recover what is still known.
    for lot in inventory["items"] + list(inventory.get("cleanup", {}).get("events", {}).values()):
        if lot.get("source_receipt_id") and not lot.get("history_origin"):
            uid = lot.get("inventory_id") or lot["id"]
            result[lot["source_receipt_id"]].setdefault(uid, dict(receipt_snapshot(lot), id=uid))
    return result


def _measure(line):
    raw = str(line.get("quantity") or "").strip()
    size = str(line.get("size") or "").strip()
    product = line["name"]
    try:
        n = balance.number(raw)
    except ValueError:
        return None, "", None
    unit = balance.unit_for(product, line.get("unit", ""))
    pack = None
    if not unit and size and not line.get("unit"):
        parsed = totals._parse(size, product)
        if parsed and parsed[1] and parsed[0] > 0 and n.denominator == 1:
            pack, unit = parsed
            n *= pack
    return n, unit, pack


def identify(record):
    seen = Counter()
    rows = []
    for source in record["lines"]:
        if not isinstance(source, dict) or not source.get("name"):
            continue
        line = dict(source)
        if line.get("label") and not line.get("store"):
            line["store"] = line["label"]
        native = line.get("receipt_line_key") or line.get("id") or line.get("key") or shop.key(source)
        seen[native] += 1
        n, unit, pack = _measure(line)
        line.update(
            uid=shop.key(record["group"], native, seen[native]),
            code=line.get("code") or line.get("barcode") or line.get("upc") or line.get("gtin") or "",
            amount=format_fraction(n) if n else "",
            measure=unit,
            previous=balance.label(n, unit) if n and unit else "Check amount",
            pack=format_fraction(pack) if pack else "",
        )
        rows.append(line)
    record["lines"] = rows
    if not record.get("store"):
        stores = {r["store"] for r in rows if r.get("store")}
        if len(stores) == 1:
            record["store"] = stores.pop()


def _product(line):
    return dict(
        _fields(line),
        ingredient_name=line.get("ingredient_name") or line["name"],
        product_name=line.get("product_name", ""),
        barcode=line["code"],
        unit=line["measure"],
    )


def _name(item):
    return balance.identity(balance.compatible_name(item["ingredient_name"]))


def _identifiers(item):
    yield "name", _name(item)
    for field in ("barcode", "product_id", "sku", "master_ingredient_id"):
        if item.get(field):
            yield field, str(item[field])


def _lot_index(stock):
    # Build one index for the whole review, including "all matching" requests.
    index = defaultdict(dict)
    for lot in stock["items"]:
        for identifier in _identifiers(lot):
            index[identifier][lot["id"]] = lot
    return index


def _matches(product, index):
    """Flag conflicting product identifiers instead of combining variants."""
    candidates = {}
    for identifier in _identifiers(product):
        candidates.update(index.get(identifier, {}))
    same, loose = [], []
    for lot in candidates.values():
        conflict = any(
            product.get(k) and lot.get(k) and totals.key(str(product[k])) != totals.key(str(lot[k]))
            for k in ("barcode", "product_id", "sku", "brand", "master_ingredient_id", "product_name")
        )
        if conflict:
            loose.append(lot)
        else:
            same.append(lot)
    return same, loose


def _receipt_matches(groups):
    """Only dated, itemized purchases can receive a separate receipt. Never use upload day."""
    purchases = defaultdict(list)
    receipts = []
    for group in groups:
        store = shop.clean(group.get("store")).casefold()
        day = group.get("purchase_date", group["date"])
        if not store or not day:
            continue
        if group["lines"]:
            purchases[store, day].append(group["group"])
        elif group["kind"] == "receipt" and (group["receipt"] or group["text"]):
            receipts.append((group, (store, day)))
    for receipt, key in receipts:
        receipt["matches"] = purchases[key]
        # An edited or removed trip must never make its receipt disappear.
        if receipt["linked_to"] not in receipt["matches"]:
            receipt["linked_to"] = ""
    return [receipt for receipt, _ in receipts]


def for_display(*, spending_only=False):
    """Enrich only the read model. Photos never affect line IDs or quantity review tokens."""
    stock = pantry.load_pantry_inventory()
    groups = shop.history(stock, include_recipes=not spending_only)
    _receipt_matches(groups)
    index = _lot_index(stock)
    if not spending_only:
        recovered, variants = pantry.pantry_card_images(stock["items"])
    inferred_sections = {}
    for group in groups:
        for line in group["lines"]:
            if spending_only and (line.get("purchase_price") in (None, "") or line.get("store_section")):
                continue
            lots, _ = _matches(_product(line), index)
            if line.get("purchase_price") not in (None, "") and not line.get("store_section"):
                # Old snapshots predate saved sections. Use the original lot when it still exists.
                section = next((lot.get("store_section") for lot in lots if lot["id"] == line.get("id")), None)
                name = line.get("ingredient_name") or line["name"]
                if not section and not line.get("category"):
                    if name not in inferred_sections:
                        inferred_sections[name] = pantry.clean_pantry_store_section("", fallback_text=name)
                    section = inferred_sections[name]
                line["store_section"] = section or line["category"]
            if spending_only:
                continue
            for lot in lots:
                url = lot.get("image_url") or recovered.get(pantry.pantry_image_file_key(lot), "")
                if url.startswith("/static/"):
                    line["thumbnail"] = variants.get(url, {}).get("display_url") or url
                    break
    return groups


def set_receipt_link(body):
    """Change only the receipt reference, without rewriting purchases or inventory."""
    source, target, link = body.get("receipt"), body.get("purchase"), body.get("link")
    if not isinstance(link, bool) or not isinstance(source, str) or not isinstance(target, str):
        raise ValueError("Choose a receipt and a purchase.")
    with trips.SHOPPING_TRIPS_LOCK, pantry_receipts.HISTORY_LOCK:
        from . import purchase_spending
        groups = for_display(spending_only=True)
        receipts = [g for g in groups if "matches" in g]
        receipt = next((r for r in receipts if r["group"] == source), None)
        if not receipt or target not in receipt["matches"] or receipt["linked_to"] != ("" if link else target):
            raise shop.Changed("This receipt or purchase changed. Refresh purchase history.")
        if link and any(r["linked_to"] == target for r in receipts):
            raise shop.Changed("This purchase already has a linked receipt. Refresh purchase history.")
        document = pantry.load_receipt_history()
        for record in document["receipts"]:
            if shop.key("receipt", record["receipt_id"]) == source:
                if link:
                    record["linked_purchase_group"] = target
                else:
                    record.pop("linked_purchase_group", None)
                pantry.save_receipt_history(document)
                receipt["linked_to"] = target if link else ""
                return dict(linked_to=receipt["linked_to"], spending=purchase_spending.records(groups))
        raise shop.Changed("Receipt no longer available.")


def _cart_lines(lines, stock, cart, today):
    from .food_rules_service import shopping_item_food_rule_status, shopping_rules

    rules = shopping_rules()
    # An unsaved historical target is used only on this copy, never written to inventory.
    proposal = dict(stock, restock_targets=dict(stock.get("restock_targets", {})))
    index = _lot_index(stock)
    products, selected, warnings = {}, {}, {}
    for line in lines:
        item = _product(line)
        matches, loose = _matches(item, index)
        reasons = []
        unit = line["measure"]
        dim, factor = balance.measure(unit)
        if matches:
            compatible = [i for i in matches if balance.measure(refill._unit(i))[0] == dim and unit]
            if len({refill._stock_key(i) for i in matches}) != 1 or not compatible:
                reasons.append("Check the pantry product or unit.")
            else:
                item = dict(compatible[0], unit=unit)
        if loose and not matches:
            reasons.append("Similar products have different identifiers.")
        if not unit or not line["amount"]:
            reasons.append("Verify the original quantity and unit.")
        if shopping_item_food_rule_status(item, rules)["needs_review"]:
            reasons.append("Review your food rules before adding this product.")
        key = refill._stock_key(item)
        if line["amount"] and unit:
            proposal["restock_targets"].setdefault(key, str(balance.number(line["amount"]) * factor))
        products.setdefault(key, item)
        selected[line["uid"]] = key
        warnings[line["uid"]] = reasons
    # Reuse Pantry's allocation of recipe demand, meal reservations, outstanding
    # purchases, package credit and expiration checks.
    suggestions, _ = refill._restock(proposal, list(products.values()), cart, {}, today, True)
    suggested = {s["id"]: s for s in suggestions}
    seen = set()
    output = []
    for line in lines:
        uid = line["uid"]
        key = selected[uid]
        result = suggested[key]
        reasons = warnings[uid]
        if result["warning"]:
            reasons.append(result["warning"])
        repeated = key in seen
        seen.add(key)
        if repeated:
            reasons.append("Another purchase of this product is selected. Verify any extra quantity.")
        n = balance.number(result["suggestion"], zero=True) if result["suggestion"] and not reasons else None
        package_note = ""
        if line["pack"] and n:
            pack = balance.number(line["pack"])
            count = math.ceil(n / pack)
            package_note = f"{count} pack{'s' if count!=1 else ''} of {balance.label(pack, line['measure'])}"
            if count * pack > n:
                package_note += f" for a shortage of {balance.label(n, line['measure'])}."
            n = count * pack
        if n is None:
            state = "verify"
        elif n:
            state = "add"
        elif result["has_credit"]:
            state = "cart"
        else:
            state = "covered"
        output.append(
            dict(
                uid=uid,
                product=key,
                name=result["name"],
                unit=line["measure"],
                target=result["target"],
                package_note=package_note,
                target_label=balance.label(balance.number(result["target"]), result["unit"])
                if result["target"]
                else "",
                saved=key in stock.get("restock_targets", {}),
                have=result["have"],
                free=result["free"],
                cart=result["cart"],
                need=result["need"],
                suggestion=format_fraction(n) if n is not None else "",
                status=state,
                warning=" ".join(dict.fromkeys(reasons)),
                missing=not result["has_stock"] and not reasons,
                in_cart=result["in_cart"],
                low=not reasons and result["below_target"],
            )
        )
    return output


def _pantry_lines(lines, stock, today):
    index = _lot_index(stock)
    ledger = stock.get("reconciliation", {})
    imports = ledger.get("history_imports", {})
    output = []
    seen = set()
    for line in lines:
        product = _product(line)
        uid = line["uid"]
        key = refill._stock_key(product)
        same, loose = _matches(product, index)
        unit = line["measure"]
        amount = balance.number(line["amount"]) if line["amount"] and unit else None
        existing = imports.get(uid, [])
        # Receipt lines and purchase events are recorded only after inventory
        # was credited. Consuming that inventory must not reset import status.
        linked = (
            line["kind"] in ("receipt", "purchase")
            or line.get("receipt_line_key") in ledger.get("receipts", {})
            or line.get("transaction_id") in ledger.get("events", {})
        )
        if linked:
            status = "imported"
        elif existing:
            dim, factor = balance.measure(unit)
            if not amount or any(balance.measure(v["unit"])[0] != dim for v in existing):
                status = "imported"
            else:
                used = sum(Fraction(v["amount"]) * balance.measure(v["unit"])[1] / factor for v in existing)
                status = "partial" if used < amount else "imported"
                if status == "partial":
                    amount -= used
        elif same or loose or key in seen:
            status = "duplicate"
        elif not amount or not line.get("date"):
            status = "verify"
        else:
            status = "ready"
        seen.add(key)
        defaults = pantry.apply_lifecycle_suggestions(dict(product, purchased_date=line.get("date")), today)
        output.append(
            dict(
                uid=uid,
                name=line["name"],
                unit=unit,
                status=status,
                amount=format_fraction(amount) if amount else "",
                location=defaults["storage_location"] or "pantry",
                date=defaults["purchased_date"],
                expiration=defaults["expiration_date"],
                matches=len(same) + len(loose),
            )
        )
    return output


def _chosen(lines, review, entries):
    if not isinstance(entries, list) or not entries:
        raise ValueError("Select at least one item.")
    offered = {s["uid"]: s for s in review}
    source = {s["uid"]: s for s in lines}
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("uid"), str):
            raise ValueError("Check the selected products.")
        row = offered.pop(entry["uid"], None)
        if not row:
            raise ValueError("Select each purchase line only once.")
        original = source[row["uid"]]
        if row["status"] in ("duplicate", "verify", "imported") and entry.get("confirm") is not True:
            raise ValueError("Confirm the flagged products before continuing.")
        n = balance.number(entry.get("amount", ""))
        unit = balance.unit_for(row["name"], editor._text(entry.get("unit", ""), "unit", 30))
        if not unit:
            raise ValueError("Enter a known unit, such as each, oz or cup.")
        if (unit == "each" or unit in balance.PACKAGES) and n.denominator != 1:
            raise ValueError("Enter a whole number of items or packages.")
        yield original, row, entry, n, unit


def _buy(cart, chosen):
    additions, sources = [], []
    for original, row, entry, n, unit in chosen:
        uid = row["product"]
        sources.append(row["uid"])
        additions.append(
            (
                uid,
                dict(
                    name=row["name"],
                    amount=format_fraction(n),
                    unit=unit,
                    pantry_intent="extra",
                    mode="separate" if row["warning"] else "combine",
                ),
            )
        )
    return refill._stage_cart(cart, additions, purchase_lines=sources)


def _add(stock, chosen, today):
    locations = pantry.pantry_storage_locations(inventory=stock)
    imports = stock.setdefault("reconciliation", {}).setdefault("history_imports", {})
    for line, row, entry, n, unit in chosen:
        date = refill._date(entry.get("date"), today)
        expiry = entry.get("expiration", "")
        if expiry and refill._date(expiry) < date:
            raise ValueError("Expiration cannot precede purchase.")
        status = entry.get("status", "available")
        if status not in ("available", "opened", "frozen"):
            raise ValueError("Select an inventory status.")
        location = entry.get("location")
        if (
            not isinstance(location, str)
            or location not in locations
            or status == "frozen"
            and location != "freezer"
        ):
            raise ValueError("Choose a storage location. Frozen items belong in the freezer.")
        name = editor._text(entry.get("name"), "product")
        if not name:
            raise ValueError("Enter a product name.")
        item = dict(
            _product(line),
            product_name=name,
            quantity=float(n),
            unit=unit,
            source="receipt" if line["kind"] == "receipt" else "shopping_list",
            store=line.get("store", ""),
            history_origin=row["uid"],
            batch_id=uuid.uuid4().hex,
            purchased_date=date.isoformat(),
            purchase_quantity=line["amount"],
            purchase_unit=line["measure"],
            status=status,
            storage_location=location,
            expiration_date=expiry,
        )
        if status != "available":
            item[status + "_date"] = refill._date(entry.get("status_date"), today).isoformat()
            if item[status + "_date"] < item["purchased_date"]:
                raise ValueError("The status date cannot precede purchase.")
        item = pantry.normalize_pantry_item(item)
        balance.set_quantity(item, n)
        stock["items"].append(item)
        imports.setdefault(row["uid"], []).append(dict(id=item["id"], amount=str(n), unit=unit))


def execute(body, owner, today):
    stage, mode = body.get("stage"), body.get("mode")
    if stage not in ("review", "apply") or mode not in ("cart", "pantry"):
        raise ValueError("Choose a purchase history action.")
    ids = pantry_cleanup._ids(body.get("ids"))
    if not journal._owner():
        raise shop.Changed("Reopen purchase history to verify your account.")
    signer = URLSafeTimedSerializer(current_app.secret_key, salt="purchase-history")
    edit_lock = workspace_write_lock("edit-history", timeout_seconds=5) if stage == "apply" else nullcontext()
    with edit_lock, history.lock("shopping"), meals.MEAL_PLAN_LOCK, trips.SHOPPING_TRIPS_LOCK, pantry_receipts.HISTORY_LOCK:
        stock = pantry.load_pantry_inventory()
        rows = shop.history(stock)
        wanted = set(ids)
        lines = [
            dict(
                line,
                kind=group["kind"],
                date=group.get("purchase_date", group["date"]),
                store=line.get("store") or group.get("store") or "",
            )
            for group in rows
            for line in group["lines"]
            if line["uid"] in wanted
        ]
        if len(lines) != len(ids):
            raise shop.Changed("Purchases changed. Reopen purchase history.")
        cart = history.read("shopping") if mode == "cart" else None
        results = _cart_lines(lines, stock, cart, today) if cart else _pantry_lines(lines, stock, today)
        stamp = shop.key(owner, journal._owner(), mode, ids, stock.revision, cart, lines, results, today)
        if stage == "review":
            return dict(
                lines=results,
                token=signer.dumps(stamp),
                today=today.isoformat(),
                locations=pantry.pantry_storage_location_options_for_view(inventory=stock),
            )
        try:
            valid = signer.loads(str(body.get("token", "")), max_age=1800) == stamp
        except BadSignature:
            valid = False
        if not valid:
            raise shop.Changed("The purchases, pantry or cart changed. Go back and review again.")
        entries = body.get("entries")
        chosen = list(_chosen(lines, results, entries))
        count = len(chosen)
        if mode == "cart":
            area, record, title = "shopping", "current", "Current shopping list"
            before, after = cart, _buy(cart, chosen)
            history._save_shopping(before, after)
            before, after = history._project(before), history._project(after)
        else:
            area, record, title = "pantry", "", "Pantry"
            updated = deepcopy(stock)
            _add(updated, chosen, today)
            before, after = history._project(stock), history._project(updated)
            try:
                pantry.save_pantry_inventory(updated)
            except pantry.InventoryConflict as exc:
                raise shop.Changed(str(exc)) from exc
        label = f"Added {count} item{'s' if count!=1 else ''} from Purchase History to {title}"
        journal.record(
            area, record, title, label, dict(changes=list(history._changes(before, after))), bulk=count > 1
        )
        return dict(message=label, count=count)
