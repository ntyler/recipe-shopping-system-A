"""Shared receipt projection for Purchase History and current-month budget notifications."""
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re


def _cents(value):
    raw = str(value).strip()
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]*)?", raw):
        return None
    try:
        return int((Decimal(raw) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except InvalidOperation:
        return None


def _currency(value):
    code = str(value or "").strip().upper()
    return code if re.fullmatch("[A-Z]{3}", code) else ""


def _store_key(name):
    return " ".join(name.split()).lower()


def _category(line):
    section = line.get("store_section") or line.get("category")
    return section.title() if section and section != "MISC" else "Uncategorized"


def records(groups):
    """Use each dated receipt once, falling back to priced lines when no total exists."""
    linked = {g["linked_to"]: g for g in groups if g.get("linked_to") in g.get("matches", ())}
    sources = {line["source_receipt_id"] for g in groups if g["kind"] == "receipt"
               for line in g["lines"] if line.get("source_receipt_id")}
    rows, missing, undated = [], [], 0
    for group in groups:
        if group.get("linked_to") in group.get("matches", ()):
            continue
        is_receipt = group["kind"] == "receipt"
        lines = [line for line in group["lines"] if is_receipt or line.get("source_receipt_id") not in sources]
        if group["lines"] and not lines:
            continue
        purchased = group.get("purchase_date") if is_receipt else group["date"]
        try:
            day = date.fromisoformat(purchased or "").isoformat()
        except ValueError:
            undated += 1
            continue
        receipt = group if _cents(group.get("total")) is not None else linked.get(group["group"], {})
        total = _cents(receipt.get("total"))
        currency = _currency(receipt.get("currency") or group.get("currency"))
        store = group.get("store") or "Store not recorded"
        base = dict(date=day, month=day[:7], store=store, storeKey=_store_key(store), currency=currency,
                    group=group["group"], matches=group.get("matches", []),
                    recorded_at=receipt.get("recorded_at") or group.get("recorded_at") or day + "T00:00:00Z")
        priced = defaultdict(list)
        merchants = {}
        for line in lines:
            amount = _cents(line.get("purchase_price"))
            if amount is None:
                continue
            unit = _currency(line.get("currency")) or currency
            merchant = store if total is not None else line.get("store") or store
            key = _store_key(merchant)
            merchants.setdefault(key, merchant)
            priced[unit, key].append(dict(name=line["name"], category=_category(line), amount=amount))
        if total is not None:
            items = priced[currency, base["storeKey"]]
            diff = total - sum(item["amount"] for item in items)
            if diff or not items:
                items.append(dict(name="Difference from receipt total" if items else "Receipt without item prices",
                                  category="Adjustments" if diff < 0 else "Unallocated", amount=diff))
            rows.append(dict(base, items=items, amount=total, receipt=True))
        elif priced:
            partial = bool(group.get("incomplete") or sum(map(len, priced.values())) < len(lines))
            for (unit, key), items in priced.items():
                rows.append(dict(base, currency=unit, store=merchants[key], storeKey=key, items=items,
                                 amount=sum(item["amount"] for item in items), partial=partial))
        else:
            missing.append(base)
    return dict(rows=rows, missing=missing, undated=undated)
