"""Read-only pantry allocation. One physical lot can be allocated at most once.

All arithmetic stays rational in a unit family. Reservations are derived from
the live plan, never saved copies or edits of a shopping projection.
"""
from collections import defaultdict
from fractions import Fraction
import math
import re

from . import meal_plan_service as meals, meal_plan_shopping_service as plans
from . import pantry_service as pantry, shopping_totals as totals
from . import recipe_master_data_service as master
from .recipe_ingredient_totals import _ALIASES
from .shopping_weights import BASE, CUP_ML, compatible_source, measure, number as weight_number
from .recipe_quantity_service import format_fraction, parse_quantity_fraction, load_saved_recipe_outputs
from .recipe_url_service import normalize_recipe_url_key
from .shopping_workspace import key

PACKAGES = {"package", "pkg", "box", "bag", "bottle", "jar", "container", "can", "pack"}


def number(raw, *, zero=False):
    text = totals.normalize_fraction_text(str(raw)).strip()
    # A combined metric volume and US weight can have a 16-digit denominator.
    # Allow the exact generated fraction through to pricing and stock allocation.
    if len(text) <= 32 or ("/" in text and len(text) <= 64):
        try:
            value = parse_quantity_fraction("0"+text if text.startswith(".") else text)
            if value is not None and (value > 0 or zero and value == 0) and value <= 10**9:
                return value
        except (ZeroDivisionError, ValueError):
            pass
    raise ValueError("Enter a valid amount, such as 2 or 1/2.")


def unit_for(name, raw):
    value = totals.key(raw)
    if value in ("count", "ct", "units", "unit"):
        return "each"
    return totals._unit(value, name) or (value.rstrip("s") if value.rstrip("s") in PACKAGES else "")


def label(n, unit, *, exact=False):
    if n is None:
        return "Unknown"
    number_text = totals._compact(format_fraction(n))
    if not exact and Fraction(n).denominator > 64:
        # Metric and US conversions may yield long fractions. Round labels only.
        number_text = "≈" + format(float(n), ".5g")
    if unit == "each" or not unit:
        return number_text
    return number_text + " " + (totals._SHORT.get(unit) or totals.display_unit(unit, str(n)))


def quantity(item):
    # Old readers still receive a numeric quantity. A later legacy edit wins.
    raw = Fraction(str(item["quantity"]))
    if item.get("stock_fraction"):
        try:
            exact = Fraction(item["stock_fraction"])
            if float(exact) == float(raw):
                return exact
        except (TypeError, ValueError, ZeroDivisionError, OverflowError):
            pass
    return raw


def set_quantity(item, n):
    item["quantity"] = int(n) if n.denominator == 1 else float(n)
    item.pop("stock_fraction", None)
    if Fraction(str(item["quantity"])) != n:
        item["stock_fraction"] = str(n)
    item["last_updated"] = pantry.now_iso()


def identity(name):
    normalized = totals.identity(name)
    return _ALIASES.get(normalized, normalized)


def compatible_name(name):
    # Only preparation instructions, never product forms like canned or bottled.
    parts = totals.key(name).split(",", 1)
    if len(parts) == 2 and totals._HOME_ACTION.fullmatch(parts[1].strip()):
        return parts[0]
    return name


def plan_sources(plan, state, *, include_past=False):
    """An allocated prep batch is one cooking event across all of its days."""
    by_batch = defaultdict(list)
    events = []
    for meal in plan["meals"]:
        if meal.get("batch_id"):
            by_batch[meal["batch_id"]].append(meal)
        else:
            events.append(("meal", meal, [meal]))
    for batch in plan["batches"]:
        if batch["id"] in by_batch:
            events.append(("batch", batch, by_batch[batch["id"]]))
    today = pantry.today_iso()
    missing = {record["recipe_url"] for _, record, portions in events
               if (include_past or max(m["date"] for m in portions) >= today)
               and any(not (m.get("ingredients") and m.get("ingredient_base_servings")) for m in portions)}
    saved = load_saved_recipe_outputs(normalize_recipe_url_key(url) for url in missing)
    cache = {url: saved.get(normalize_recipe_url_key(url)) for url in missing}
    for kind, record, portions in events:
        if not include_past and max(m["date"] for m in portions) < today:
            continue
        try:
            yield plans._source_requirements(kind, record, portions, state, recipes=cache)
        except ValueError as exc:
            yield dict(id=kind+":"+record["id"], recipe_name=record["recipe_name"], recipe_url=record["recipe_url"],
                       date_from=min(m["date"] for m in portions), items=[], error=str(exc))


def planned_rows(source):
    for item in source["items"]:
        raw = dict(parts=item.get("quantity_parts"), quantity=item["quantity"], ingredient=item["name"],
                   amount_unspecified=item.get("amount_unspecified"), meal_plan_source_id=source["id"],
                   label=source["recipe_name"], url=source["recipe_url"])
        yield dict(name=item["name"], master_ids=totals.component_master_ids(item.get("components")),
                   **totals.summarize(item["name"], [raw]))


def reading(row):
    primary = row.get("primary", {})
    if primary.get("status") in ("accepted", "manual") and primary.get("entry"):
        # The shopper confirmed the entry. Its label can contain ≈ or a form
        # qualifier and is not necessarily a parseable number and unit.
        entry = totals._parse(primary["entry"], row["name"])
        if entry:
            return entry
    if primary.get("status") not in ("exact", "manual", "accepted") and not (
            primary.get("status") == "estimated" and primary.get("method") == "ingredient_weight"):
        return None
    # A combined shopping label can be compound (lb + oz) or rounded.
    if primary.get("measurement"):
        measure = primary["measurement"]
        return Fraction(measure["amount"]), measure["unit"]
    return totals._parse(primary["display"], row["name"])


def _index(names):
    """One bulk master/approved-alias lookup per chunk, including inactive DB fallback."""
    names = sorted(set(names))
    records = {}
    for start in range(0, len(names), 350):
        part = [dict(name=n) for n in names[start:start+350]]
        records.update(master.ingredient_master_records_for_items(part)["by_normalized_name"])
    return {n: str(records.get(master.normalized_master_name(n), {}).get("id") or "") for n in names}


def _name(row):
    return row.get("display_name") or row["name"]


def linked_source(source):
    return bool(source.get("url") or source.get("plan_ref") or source.get("kind") in ("recipe_extra", "meal_plan"))


class Balance:
    def __init__(self, inventory, sources, rows):
        self.inventory = inventory
        self.ledger = inventory.get("reconciliation", {})
        self.sources = {s["id"]: s for s in sources}
        self.completed = self.ledger.get("completed", {})
        self.planned = {uid: list(planned_rows(s)) for uid, s in self.sources.items()
                        if uid not in self.completed}
        self.items = {p["id"]: p for p in inventory["items"] if p.get("status") != "used"
                      and p.get("id") and plans._positive_stock(p.get("quantity"))}
        names = {compatible_name(i["ingredient_name"]) for i in self.items.values()}
        self.master = _index(names.union(_name(r) for r in rows).union(
            _name(r) for group in self.planned.values() for r in group)) if names else {}
        self.by_name, self.by_master = defaultdict(set), defaultdict(set)
        self.lots, self.stock = {}, {}
        self.reserved = defaultdict(lambda: defaultdict(Fraction))
        self.assigned = defaultdict(Fraction)
        # Only a recipe or meal uses up stock. An ordinary shopping target
        # can use the same pantry quantity when calculating a refill.
        self.linked_assigned = defaultdict(Fraction)
        self.claimed = defaultdict(Fraction)
        self.live = {}
        for uid, item in self.items.items():
            name = compatible_name(item["ingredient_name"])
            mid = str(item.get("master_ingredient_id") or item.get("ingredient_id") or self.master.get(name) or "")
            self.by_name[identity(name)].add(uid)
            if mid:
                self.by_master[mid].add(uid)
            unit = unit_for(name, item.get("unit", ""))
            scale = 1
            if unit in PACKAGES and item.get("package_size") and item.get("package_unit"):
                try:
                    scale = number(item["package_size"])
                    unit = unit_for(name, item["package_unit"])
                except ValueError:
                    unit = ""
            dim, factor = measure(unit)
            n = quantity(item)
            expired = pantry.pantry_item_lifecycle_status(item)["urgency"] == "expired"
            self.stock[uid] = 0 if expired else n * factor * scale
            receipt = item.get("source_receipt_id", "")
            if item.get("purchase_event") or uid in self.ledger.get("receipts", {}):
                receipt = ""
            self.lots[uid] = dict(id=uid, name=item["ingredient_name"], unit=item.get("unit", ""), amount=format_fraction(n),
                                  location=item.get("storage_location", ""), expiry=item.get("expiration_date", ""),
                                  expired=expired, dimension=dim, master=mid, factor=str(factor*scale),
                                  receipt=receipt, barcode=item.get("barcode", ""))
        for ref in sorted(self.planned, key=lambda k: (self.sources[k]["date_from"], k)):
            for row in self.planned[ref]:
                self.live[ref, identity(row["name"])] = row
                pair = reading(row)
                if not pair:
                    continue
                n, unit = pair
                dim, factor = measure(unit or "each")
                pending = n * factor
                for uid in self.matches(row):
                    lot = self.lots[uid]
                    if lot["dimension"] != dim or self.uncertain(row, uid):
                        continue
                    allocated = min(pending, self.stock[uid] - sum(self.reserved[uid].values()))
                    self.reserved[uid][ref] += allocated
                    pending -= allocated
                    if not pending:
                        break

    def matches(self, row):
        name = _name(row)
        ids = set(row.get("master_ids") or [])
        if self.master.get(name):
            ids.add(self.master[name])
        candidates = self.by_name[identity(name)].copy()
        if row.get("positions"):
            for member in row.get("members", ()):
                candidates.update(self.by_name[identity(member)])
        for mid in ids:
            candidates.update(self.by_master[str(mid)])
        # Keep individual cloves visible for review against whole garlic.
        if identity(name) in ("garlic clove", "garlic"):
            for alias in ("garlic", "garlic clove", "garlic bulb"):
                candidates.update(self.by_name[alias])
        return sorted(candidates, key=lambda uid: (self.lots[uid]["expiry"] or "9999", uid))

    def uncertain(self, row, uid):
        lot = self.lots[uid]
        ids = row.get("master_ids") or []
        if lot["expired"] or len(ids) > 1 or (ids and lot["master"] and lot["master"] not in ids):
            return True
        if row.get("sku") and row["sku"] != self.items[uid].get("sku"):
            return True
        return any(d.get("purchase") or d.get("package_size") or
                   d.get("size") and totals.key(d["size"]) not in totals.key(lot["name"]).split() or
                   re.search(r"\b(canned|frozen|dried|fresh|bottled|ground)\b", totals.key(d.get("preparation")))
                   for d in row.get("sources", ()))

    def project(self, row, list_id, *, cooking=False):
        name = _name(row)
        parts = row.get("sources", [])
        refs = {s["plan_ref"] for s in parts if s.get("plan_ref")}
        manual = {s["addition"]["source"]: s["addition"] for s in parts if s.get("addition")}
        token = key(list_id, row.get("ids") or row.get("members") or [row["name"]], sorted(refs),
                    sorted(manual), sorted(s.get("url") or "" for s in parts), row.get("id"))
        policy = self.ledger.get("policy", {})
        override = policy.get(token) == "full" and not cooking
        pair = reading(row)
        package = None
        if row.get("id") and row.get("quantity") and not parts:
            package = totals._parse(row.get("size") or "", name)
            pair = (package[0]*row["quantity"], package[1]) if package and package[1] else None
        need, unit = pair or (Fraction(), "")
        unit = unit or ("each" if pair else "")
        dim, factor = measure(unit)
        primary = row.get("primary", {})
        calculated = row.get("calculated", {}) if primary.get("status") == "accepted" else primary
        weighted = unit == "gram" and calculated.get("method") == "ingredient_weight"

        def required_amount(value, live_parts=()):
            # Only scale components of an already validated mixed requirement.
            # Inventory batches keep their native dimension and reservation rules.
            if not value:
                return None
            dimension, scale = measure(value[1] or "each")
            if dimension == dim:
                return value[0] * scale / factor
            if weighted and dimension == "volume":
                # A live plan can change preparation after the shopping snapshot.
                if any(not compatible_source(totals.identity(name), part, dimension) for part in live_parts):
                    return None
                return value[0] * scale / CUP_ML * Fraction(calculated["grams_per_cup"])
            return None

        def demand_label(amount):
            if weighted and amount:
                return f"≈ {weight_number(amount)} g"
            return label(amount, unit)

        review = not pair
        matched = self.matches(row)
        usable, physical, held, free = [], Fraction(), Fraction(), Fraction()
        extras = Fraction()
        intentions = {}
        # A refill must not change an existing item's implicit pantry preference.
        regular_parts = sum(not (s.get("addition") or {}).get("restock_key") for s in parts)
        for sid, addition in manual.items():
            default = "extra" if addition.get("buy_extra") or addition.get("extra_number") or regular_parts>1 or row.get("extra_number") else "stock"
            extra = addition.get("pantry_intent", policy.get(sid, default)) == "extra"
            intentions[sid] = extra
            if extra:
                value = required_amount(totals._parse(addition.get("quantity", ""), name))
                if value is not None:
                    extras += value
                else:
                    review = True
        if not cooking:
            for ref in refs:
                old = [s for s in parts if s.get("plan_ref") == ref]
                full = any(s.get("buy_full") for s in old)
                historical = ref not in self.planned and ref not in self.completed
                if historical and not full:
                    continue
                previous = [required_amount(totals._parse(s.get("requirement") or s["quantity"], name)) for s in old]
                if None in previous:
                    review = True
                    continue
                current = self.live.get((ref, identity(name)))
                if historical or self.sources.get(ref, {}).get("error"):
                    # A legacy saved requirement can still be shopped independently.
                    if full:
                        extras += sum(previous)
                    continue
                updated = required_amount(reading(current), current["sources"]) if current else 0
                if updated is None:
                    review = True
                    continue
                need += updated - sum(previous)
                if full:
                    extras += updated
        need = max(Fraction(), need)
        capacities = {}
        expired = []
        for uid in matched:
            lot = self.lots[uid]
            if lot["expired"] and not cooking:
                # Leave the lot visible for correction. It supplies no usable
                # stock and must not prevent a deduction from a valid batch.
                expired.append(uid)
                continue
            if self.uncertain(row, uid) or not dim or lot["dimension"] != dim:
                review = True
                continue
            usable.append(uid)
            physical += self.stock[uid]/factor
            # Each planned occasion owns its share. Only excess demand competes
            # with other shopping rows for the remaining unreserved stock.
            reserved = self.reserved[uid]
            other = sum(n for ref, n in reserved.items() if ref not in refs)
            held += other/factor
            own = sum(reserved.get(ref, 0)-self.claimed[uid, ref] for ref in refs)
            capacities[uid] = own + max(0, self.stock[uid]-sum(reserved.values())-self.assigned[uid])
            free += capacities[uid]/factor
        paid = Fraction(self.ledger.get("paid", {}).get(key(token, dim), "0")) / factor
        # A shopper can explicitly confirm a total even when the pantry unit or
        # product cannot be matched. Do not consume or credit uncertain stock.
        confirmed_full = review and pair and not cooking and row.get("primary", {}).get("cart_confirmed")
        if confirmed_full:
            need = pair[0]
            override = True
            review = False
        protected = need if override else min(need, extras)
        base = need-protected
        from_stock = min(free, base)
        buy = base-from_stock+max(0, protected-paid)
        if not review:
            pending = from_stock * factor
            for uid in usable:
                used = min(pending, capacities[uid])
                pending -= used
                for ref in sorted(refs):
                    claim = min(used, self.reserved[uid].get(ref, 0)-self.claimed[uid, ref])
                    self.claimed[uid, ref] += claim
                    used -= claim
                self.assigned[uid] += used
                if any(map(linked_source, parts)):
                    self.linked_assigned[uid] += used
                if not pending:
                    break
        categories = ["all"]
        if matched:
            categories.append("in")
        if review:
            categories.append("check")
        elif buy:
            categories.append("buy")
            if not physical:
                categories.append("missing")
        else:
            categories.append("enough")
        explanation = ""
        have = label(physical, unit)
        if review or confirmed_full:
            have = "Unknown"
            if len(matched) == 1:
                lot = self.lots[matched[0]]
                have = (lot["amount"]+" "+lot["unit"]).strip()
            if cooking and any(self.lots[uid]["expired"] for uid in matched):
                explanation = "Check the date on the pantry batch. Past-date stock is excluded."
            elif confirmed_full:
                explanation = "Using your confirmed amount without deducting unmatched pantry stock."
            elif not pair:
                explanation = "The list needs a confirmed quantity. Use Set quantity on the shopping list."
            elif any(self.lots[uid]["dimension"] != dim for uid in matched):
                explanation = "The units differ. Check what you have and enter a compatible amount."
            else:
                explanation = "Verify the ingredient and package before counting it toward this list."
        separate = (not cooking and not pair and primary.get("status") == "manual"
                    and primary.get("mode") == "separate" and row.get("totals")
                    and primary.get("display") == " + ".join(row["totals"])
                    and not refs and not manual and not row.get("qualification")
                    and len(matched) == len(expired))
        if separate:
            # A multi-unit shopping decision is complete. Do not invent a
            # numeric amount for pricing, automatic stock writes or checkout.
            categories = [v for v in categories if v != "check"] + ["buy", "missing"]
            have = "0"
            explanation = "Buy the listed quantities separately. Enter the actual purchase at checkout."
        result = dict(key=token, name=name, filters=categories, unit=unit, reason=explanation,
                    purchased=bool(self.ledger.get("purchased", {}).get(token)),
                    packages=math.ceil(buy/package[0]) if package and not review else None,
                    per_package=format_fraction(package[0]) if package and not review else "",
                    protected=format_fraction(protected),
                    need=demand_label(need) if pair else row.get("primary", {}).get("display", "Unknown"),
                    have=have,
                    reserved=label(held, unit) if held else "", available=label(free, unit),
                    free=str(free), physical=str(physical),
                    allocated=label(from_stock, unit), remaining=label(physical-from_stock, unit),
                    amount=format_fraction(buy) if not review else "", required=format_fraction(need) if pair else "",
                    buy=demand_label(buy) if not review else "", lots=matched, usable=usable,
                    override=override, intentions=intentions, extra=label(extras, unit) if extras else "",
                    paid=label(min(paid, protected), unit) if paid and protected else "")
        if separate:
            result.update(buy=primary["display"], separate=True)
        if expired:
            result["excluded"] = "Past-date pantry stock excluded."
        if weighted and not review:
            # Retain exact amount/required for pricing. Prefill a practical gram
            # value when the shopper confirms what they actually bought or used.
            result["entry_amount"] = weight_number(need if cooking else buy)
        return result


def cart_rows(data):
    replaced = {i for group in data.get("purchases", []) for i in group["positions"]}
    groups = {r["positions"][0]: r for r in data.get("purchases", [])}
    return [groups.get(i, row) for i, row in enumerate(data["rows"]) if i not in replaced or i in groups]


def reconcile(rows, list_id, *, inventory=None, sources=None, cooking=False):
    if inventory is None:
        inventory = pantry.load_pantry_inventory()
    if sources is None:
        # A stand-alone list in an empty pantry has nothing to allocate.
        needs_plan = inventory["items"] or any(
            part.get("plan_ref") for row in rows for part in row.get("sources", ()))
        sources = plan_sources(meals.load_meal_plan(), plans.load_item_state()) if needs_plan else ()
    balance = Balance(inventory, sources, rows)
    for row in rows:
        row["pantry"] = balance.project(row, list_id, cooking=cooking)
    if list_id == "current" and not cooking:
        from .shopping_guidance import annotate
        annotate(rows)
    return balance
