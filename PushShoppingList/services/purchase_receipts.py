"""Read-only checkout evidence and reversible receipt associations for Purchase History."""
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from functools import lru_cache
import hashlib
import re

from . import pantry_receipts, pantry_service as pantry
from .purchase_spending import _cents


_AMOUNT = re.compile(
    r"(sub\s*total|total tax|sales tax|tax|total savings|savings total|you saved|savings)"
    r"[\s:=-]*[$€£₹]?(\d{0,9}\.\d{2})", re.I
)
_TRANSACTION = re.compile(
    r"(?:transaction|trans|txn|trx|receipt)\s*(?:number|no\.?|id|#|:)\s*[:#-]*\s*([a-z0-9-]{3,64})", re.I
)
_REGISTER = re.compile(r"Tx:\s*(\d+)\s+Op:\s*\d+\s+Tm:\s*(\d+)\s+St:\s*(\d+)\s+(\d\d:\d\d:\d\d)", re.I)


def checkout(text, data=None):
    """Keep parsed evidence separate from reviewed fields. Never store payment lines here."""
    lines = [s.strip() for s in text.splitlines() if s.strip()]
    result = {}
    if text.strip():
        normalized = " ".join(text.lstrip("\ufeff").casefold().split())
        result["text_digest"] = hashlib.sha256(normalized.encode()).hexdigest()
    if data:
        result["file_digest"] = hashlib.sha256(data).hexdigest()
    for line in lines:
        register = _REGISTER.fullmatch(line)
        transaction = _TRANSACTION.fullmatch(line)
        if register:
            # A short register counter is only meaningful with terminal, branch and time.
            result["transaction_id"] = "/".join(register.groups())
        elif transaction and any(c.isdigit() for c in transaction[1]):
            result["transaction_id"] = transaction[1].upper()
        match = _AMOUNT.fullmatch(line)
        if match:
            label = match[1].lower()
            field = "subtotal" if label.startswith("sub") else "tax" if "tax" in label else "savings"
            if field not in result or label == "total tax":
                result[field] = str(Decimal(match[2]))
    items = []
    for row in pantry.receipt_product_rows(lines):
        price = pantry.receipt_price_details(row["line"], row["quantity"], row["price_line"], row.get("sale_line"))
        if price["line_total"] is not None:
            items.append(dict(name=row["product_name"], quantity=row["quantity"],
                              raw=row["line"], purchase_price=f'{price["line_total"]:.2f}'))
    result["items"] = items
    return result


@lru_cache(maxsize=128)
def _legacy_file(path, modified, size):
    # Cache only the derived checkout, never the whole receipt or an account's edits.
    if not 0 < size <= pantry_receipts.FILE_LIMIT:
        return {}
    text = pantry.extract_receipt_text_from_file(path) if path.suffix.lower() in (".pdf", ".txt", ".csv") else ""
    if len(text) > pantry_receipts.TEXT_LIMIT:
        text = ""
    return _legacy_text(text, path.read_bytes())


def _legacy_text(text, data=None):
    facts = checkout(text, data)
    meta = pantry_receipts.metadata(text, "", {})
    for field in ("receipt_total", "currency_code"):
        if meta.get(field):
            facts[field] = meta[field]
    return facts


def evidence(record):
    if isinstance(record.get("checkout"), dict):
        return record["checkout"]
    if record.get("pasted_text"):
        return _legacy_text(record["pasted_text"])
    if record.get("stored_path"):
        try:
            path = pantry.receipt_file_for_record(record)
            if path:
                stat = path.stat()
                return _legacy_file(path, stat.st_mtime_ns, stat.st_size)
        except OSError:
            pass
    # A truncated excerpt can identify the merchant, but never proves file equality.
    return {}


def _name(line):
    return pantry_receipts.normalized(str(line.get("name") or ""))


def _fill_lines(lines, items, currency):
    """Use a raw receipt line first. A repeated product name alone is ambiguous."""
    by_raw, by_name = defaultdict(list), defaultdict(list)
    for item in items:
        if item.get("raw"):
            by_raw[item["raw"]].append(item)
        by_name[_name(item)].append(item)
    counts = Counter(map(_name, lines))
    for line in lines:
        candidates = by_raw.get(line.get("source_receipt_line"))
        if not candidates and counts[_name(line)] == 1:
            candidates = by_name.get(_name(line))
        if not candidates or any(other != candidates[0] for other in candidates[1:]):
            continue
        item = candidates[0]
        if line.get("currency") and currency and line["currency"] != currency:
            continue
        if not line.get("quantity") and not line.get("unit"):
            line["quantity"] = item["quantity"]
        if line.get("purchase_price") in (None, ""):
            line["purchase_price"] = item["purchase_price"]
            line["currency"] = currency


def prepare(group, record):
    facts = evidence(record)
    for field in ("tax", "subtotal", "savings", "transaction_id"):
        value = record.get(field, facts.get(field))
        if value is not None:
            group[field] = value
    if "receipt_total" not in record and facts.get("receipt_total"):
        group["total"] = facts["receipt_total"]
    if "currency_code" not in record and facts.get("currency_code"):
        group["currency"] = facts["currency_code"]
    group["_original_removed"] = record.get("original_removed")
    group["_digest"] = facts.get("file_digest")
    group["_items"] = facts.get("items", [])
    group["_separate"] = record.get("separate_purchase_group")
    _fill_lines(group["lines"], group["_items"], group.get("currency"))


def _basket(rows):
    return Counter((_name(row), str(row.get("quantity") or ""), _cents(row.get("purchase_price"))) for row in rows)


def _conflicting_checkout(source, target):
    for field in ("transaction_id", "currency"):
        a, b = (str(group.get(field) or "").strip().upper() for group in (source, target))
        if a and b and a != b:
            return True
    a, b = _cents(source.get("total")), _cents(target.get("total"))
    return a is not None and b is not None and a != b


def _confidence(source, target):
    if _conflicting_checkout(source, target):
        return ""
    if source.get("_digest") and source["_digest"] == target.get("_digest"):
        return "Identical receipt files"
    if str(source.get("transaction_id") or "").strip() and str(target.get("transaction_id") or "").strip():
        return "Same transaction ID"
    left = source.get("_items") or source["lines"]
    right = target.get("_items") or target["lines"]
    basket = _basket(left)
    if len(set(map(_name, left))) >= 4 and basket == _basket(right):
        if all(qty and price is not None for _, qty, price in basket):
            return "Matching items, quantities and prices"
    return ""


def _import_evidence(record):
    facts = evidence(record)
    if "checkout" in record and not facts.get("text_digest"):
        # Pre-digest uploads may still have the full original. Never hash an excerpt.
        legacy = evidence({k: v for k, v in record.items() if k != "checkout"})
        facts = {**legacy, **facts}
    return facts


def _checkout_group(info, facts):
    return dict(total=info.get("receipt_total") or facts.get("receipt_total"),
                currency=info.get("currency_code") or facts.get("currency_code"),
                transaction_id=facts.get("transaction_id"), lines=facts.get("items", []))


def priced_product(row):
    name = _name(row).replace(" ", "")
    # Only fold digits embedded in words, preserving product and size numbers.
    name = re.sub(r"(?<=[a-z])0(?=[a-z])", "o", name)
    name = re.sub(r"(?<=[a-z])1(?=[a-z])", "i", name)
    price = _cents(row.get("purchase_price"))
    return (name, price) if name and price else None


def _priced_products(rows):
    return Counter(product for row in rows if (product := priced_product(row)))


def _possible_overlap(left, right):
    """A partial basket can prompt a review, never an automatic history merge."""
    if not _cents(left["total"]) or not _cents(right["total"]) or _conflicting_checkout(left, right):
        return 0
    a, b = _priced_products(left["lines"]), _priced_products(right["lines"])
    common = a & b  # Match each line at most once, regardless of scan order.
    count = sum(common.values())
    if count * 5 < 3 * max(sum(a.values()), sum(b.values())):
        return 0
    # Multiple copies of one familiar product aren't independent evidence.
    if len({name for name, _ in common}) < 2:
        return 0
    return count


def _match_import(info, facts, prior, previous, corrections=None):
    if any(facts.get(field) and facts[field] == previous.get(field)
           for field in ("file_digest", "text_digest")):
        return "exact", 0
    # An individual crop often has no date or total. Still recognize the saved original.
    images = set(facts.get("photo_digests", []))
    originals = set(previous.get("photo_digests", []))
    if images or originals:
        if facts.get("file_digest"):
            images.add(facts["file_digest"])
        if previous.get("file_digest"):
            originals.add(previous["file_digest"])
        if images & originals:
            return "photo", 0
    store = pantry_receipts.normalized(prior.get("store_name") or "")
    day = prior.get("purchase_date")
    if not store or not day:
        return None
    original = _checkout_group(prior, previous)
    overlap = 0
    for current in (info, corrections):
        if not current or current.get("purchase_date") != day:
            continue
        if pantry_receipts.normalized(current.get("store_name") or "") != store:
            continue
        candidate = _checkout_group(current, facts)
        if _confidence(candidate, original):
            return "checkout", 0
        overlap = max(overlap, _possible_overlap(candidate, original))
    if overlap:
        return "possible", overlap
    return None


def shopping_receipts(records, inventory, *, pending_hours=24):
    """Offer a single uncredited copy. Only receipt review can authorize a repeat."""
    from .receipt_storage import review_expired

    offered = []
    for record in records:
        if (record.get("status") != "pending" or record.get("repeat_review") or record.get("continuation")
                or not record.get("pending_candidates")):
            continue
        # A multi-photo review can change row indices. Only commit it in receipt review.
        if record.get("photos") or review_expired(record, pending_hours):
            continue
        if duplicate_import(record, records=records, inventory=inventory):
            continue
        info, facts = pantry.receipt_summary(record), _import_evidence(record)
        if any(_match_import(info, facts, prior, previous) for prior, previous in offered):
            continue
        offered.append((info, facts))
        yield record


def credited_operations(record, credited):
    from .shopping_workspace import key

    if not credited:
        return []
    size = int(record.get("candidate_count") or len(record.get("pending_candidates") or []))
    return [credited[k] for i in range(size) if (k := key(record["receipt_id"], i)) in credited]


def merge_linked_history(records, lines, credits):
    """Fold a linked, fileless import into its itemized receipt for display only."""
    from .receipt_storage import location
    from .shopping_workspace import key

    targets = {key("receipt", r["receipt_id"]): r for r in records
               if r.get("status") == "added" and not r.get("linked_purchase_group")}
    merged = set()
    for source in records:
        link = source.get("linked_purchase_group")
        target = targets.get(link)
        if not target or source.get("status") != "added" or source.get("separate_purchase_group"):
            continue
        # An intentional repeat can have the very same PDF. Preserve every
        # independently credited purchase and every accessible original.
        rid = source["receipt_id"]
        if (not source.get("original_removed") or location(source) or source.get("purchase_lines")
                or lines.get(rid) or credited_operations(source, credits)):
            continue
        old, current = source.get("checkout") or {}, target.get("checkout") or {}
        if not old.get("file_digest") or old["file_digest"] != current.get("file_digest"):
            continue
        if _conflicting_checkout(_checkout_group(source, old), _checkout_group(target, current)):
            continue
        if any(source.get(k) != target.get(k) for k in ("store_name", "purchase_date", "added_count")):
            continue
        count = int(target.get("added_count") or 0)
        if not count or max(len(target.get("purchase_lines") or []), len(lines.get(target["receipt_id"], {}))) < count:
            continue
        merged.add(rid)
        if source.get("created_at"):
            target.setdefault("other_uploads", []).append(source["created_at"])
    return [r for r in records if r["receipt_id"] not in merged]


def _comparison(record):
    """Only send purchase details, never OCR excerpts, file paths or fingerprints."""
    info = pantry.receipt_summary(record)
    items = (record.get("checkout") or {}).get("items", [])
    return dict(store_name=info.get("store_name"), purchase_date=info.get("purchase_date"),
                receipt_total=info.get("receipt_total"), currency_code=info.get("currency_code"),
                count=info.get("candidate_count"), items=[
                    dict(name=row.get("name"), quantity=row.get("quantity"), price=row.get("purchase_price"))
                    for row in items[:100]])


def duplicate_import(record, *, records=None, inventory=None, corrections=None, preview=False):
    """Check this workspace's completed imports, independent of the remaining stock."""
    from . import receipt_fragments as fragments
    from .shopping_workspace import key

    rid = record.get("receipt_id")
    if not rid:
        return None
    records = pantry.load_receipt_history()["receipts"] if records is None else records
    if inventory is None:
        inventory = pantry.load_pantry_inventory()
    credited = inventory.get("reconciliation", {}).get("receipts", {})
    info = pantry.receipt_summary(record)
    facts = _import_evidence(record)
    matches = []
    for other in records:
        oid = other.get("receipt_id")
        if not oid or oid == rid:
            continue
        # A shopping reconciliation can credit a line before the review is closed.
        # This also covers an interruption between saving stock and closing the review.
        count = int(other.get("added_count") or 0)
        completed = other.get("status") in ("added", "completed", "committed", "saved")
        group = key("receipt", oid)
        if not count and credited:
            operations = credited_operations(other, credited)
            count = len(operations)
            if operations and not completed and operations[0] != "imported":
                group = key("purchase", operations[0])
        if not count and not (completed and other.get("added_count") is None):
            continue
        prior = pantry.receipt_summary(other)
        previous = _import_evidence(other)
        if facts.get("file_digest") in other.get("receipt_pdf_digests", ()):
            match = "exact", 0
        else:
            match = _match_import(info, facts, prior, previous, corrections)
        if not match and (fragments.is_photo(record) or fragments.is_photo(other)):
            # A crop may contain neither the merchant nor the date or total.
            partial = fragments.overlap(prior, previous, info, facts)
            if partial:
                match = "fragment", partial[0]
        if not match:
            continue
        # Prefer a confirmed match, then the closest basket and its visible original.
        kind, overlap = match
        priority = (("exact", "checkout", "photo", "possible", "fragment").index(kind), -overlap,
                    not completed, bool(other.get("linked_purchase_group")))
        matches.append((priority, group, prior, count, kind, overlap))
    if not matches:
        return None
    _, group, prior, count, kind, overlap = min(matches, key=lambda row: row[0])
    # Consent belongs to this review and this set of prior imports. A second tab
    # importing another copy invalidates an earlier confirmation.
    prior_imports = sorted((g, n) for _, g, _, n, _, _ in matches)
    # The upload comparison can only open a review. Adding stock requires a
    # different confirmation tied to its saved ID, even across simultaneous tabs.
    confirmation = (key("review-matched-upload", facts, prior_imports) if preview else
                    key("repeat-receipt", rid, prior_imports))
    original = next(r for r in records if r["receipt_id"] == prior["receipt_id"])
    warning = ("Possible duplicate receipt detected" if kind != "exact"
               else "This receipt has already been imported.")
    extension = None
    incoming = _comparison(record)
    if preview and kind == "fragment" and len(matches) == 1:
        from . import receipt_continuation
        extension = receipt_continuation.offer(original, record)
        if extension:
            incoming["items"] = receipt_continuation.comparison(record["pending_candidates"], extension)
    return dict(purchase=group, confirmation=confirmation, added_count=count, extension=extension,
                original_id=prior["receipt_id"] if prior["has_file"] or prior["has_text"] else None,
                saved=_comparison(original), incoming=incoming,
                kind=kind, matching_lines=overlap, warning=warning,
                store_name=prior.get("store_name"), purchase_date=prior.get("purchase_date"),
                receipt_total=prior.get("receipt_total"), currency_code=prior.get("currency_code"))


class UploadMatch(Exception):
    """Unwind local staging before returning an existing review or a comparison."""

    def __init__(self, *, review_id=None, duplicate=None):
        super().__init__("Receipt already recognized.")
        self.review_id = review_id
        self.duplicate = duplicate


def check_upload(history, record, review_token, photo_choice=""):
    """Run under the account receipt lock before storing any new original or draft."""
    from . import receipt_storage as storage, receipt_fragments, receipt_photos, receipt_continuation

    records = history["receipts"]
    hours = storage.preferences(history)["pending_hours"]
    facts = record.get("checkout") or {}
    inventory = pantry.load_pantry_inventory()
    receipt_continuation.recover(history, inventory)
    match = duplicate_import(record, records=records, inventory=inventory, preview=True)
    plan = match and match.get("extension")
    if plan and photo_choice == "extend-" + plan["confirmation"]:
        parent = next(r for r in records if r["receipt_id"] == plan["source"])
        receipt_continuation.begin(history, parent, record, plan)
        return None
    if photo_choice.startswith("extend-"):
        if match:
            raise UploadMatch(duplicate=match)
        raise ValueError(receipt_continuation.STALE)
    if match and review_token != match["confirmation"]:
        raise UploadMatch(duplicate=match)
    for draft in reversed(records):
        if (draft.get("status") != "pending" or not draft.get("pending_candidates")
                or storage.review_expired(draft, hours) or bool(draft.get("repeat_review")) != bool(match)):
            continue
        previous = draft.get("checkout") or {}
        identical = any(facts.get(field) and facts[field] == previous.get(field)
                        for field in ("file_digest", "text_digest"))
        already_in_review = (not record.get("photos") and facts.get("file_digest")
                             and facts["file_digest"] in previous.get("photo_digests", []))
        if identical or already_in_review:
            # Preserve the first deadline and any edits, including photo order.
            if draft.get("cloud_id"):
                for number in range(1, len(draft.get("photos") or [draft]) + 1):
                    storage.read_original(draft, number)
            raise UploadMatch(review_id=draft["receipt_id"], duplicate=match)
    join = None
    offer = None if match else receipt_fragments.continuation(history, record, inventory, hours)
    if offer:
        count, prepend, draft, token = offer
        if photo_choice == "combine-" + token:
            combined = receipt_photos.combine_review(history, draft, record, prepend)
            # The joined photos may identify a checkout that neither fragment did alone.
            match = duplicate_import(combined, records=records, inventory=inventory, preview=True)
            if draft.get("continuation"):
                plan = match and match.get("extension")
                if not plan or plan["source"] != draft["continuation"]["source"]:
                    raise ValueError("Finish the earlier photo review before adding this section.")
                receipt_continuation.check_limits(receipt_continuation.parent_for(history, draft), draft, record)
                combined["continuation"] = plan
                match = None
            elif match and review_token != match["confirmation"]:
                raise UploadMatch(duplicate=match)
            join = draft, combined, prepend
        elif photo_choice != "separate-" + token:
            raise UploadMatch(duplicate=dict(
                kind="continuation", warning="Part of an unfinished receipt?", matching_lines=count,
                saved=_comparison(draft), incoming=_comparison(record), confirmation=token,
                prepend=prepend, purchase="", review_id=draft["receipt_id"]))
    elif photo_choice and not match:
        raise ValueError("The earlier receipt changed or expired. Upload the photo again to check it.")
    if review_token and not match:
        raise ValueError("The previous match changed. Upload the receipt again to check it.")
    if match:
        record["repeat_review"] = True
    return join


def _match_day(groups):
    # Prefer the most complete set of recorded items. Stable ordering prevents cycles.
    ordered = sorted(groups, key=lambda g: (-len(g["lines"]), g["kind"] == "receipt", g["group"]))
    candidates = {}
    for i, source in enumerate(ordered):
        if source["kind"] != "receipt" or not (source.get("receipt") or source.get("text") or source.get("_original_removed")):
            continue
        for target in ordered[:i]:
            if source["lines"]:
                # Never hide distinct items or collapse repeated lines on a single receipt.
                if Counter(map(_name, source["lines"])) != Counter(map(_name, target["lines"])):
                    continue
            reason = _confidence(source, target)
            if not reason and not target["lines"]:
                continue
            target_id = target["group"]
            source["matches"].append(target_id)
            if reason and source.get("_separate") != target_id:
                candidates[source["group"], target_id] = reason

    # Manual decisions win. No chains, ambiguous automatic matches, or disappearing orphans.
    reserved = set()
    for source in ordered:
        target = source.get("linked_to")
        if not target:
            continue
        if target not in source.get("matches", ()) or target in reserved or source["group"] in reserved:
            source["linked_to"] = ""
            continue
        reserved.update((target, source["group"]))
    degrees = Counter(key for pair in candidates for key in pair)
    by_id = {g["group"]: g for g in groups}
    for (key, target), reason in candidates.items():
        if key not in reserved and target not in reserved and degrees[key] == degrees[target] == 1:
            by_id[key].update(linked_to=target, match_reason=reason)


def resolve(groups):
    days = defaultdict(list)
    for group in groups:
        store = " ".join(str(group.get("store") or "").casefold().split())
        day = group.get("purchase_date", group["date"])
        if group["kind"] == "receipt":
            group["matches"] = []
        try:
            date.fromisoformat(day or "")
        except (TypeError, ValueError):
            continue
        if store:
            days[store, day].append(group)
    for same_day in days.values():
        _match_day(same_day)
    by_id = {group["group"]: group for group in groups}
    for source in groups:
        if source.get("linked_to") not in source.get("matches", ()):
            if "linked_to" in source:
                source["linked_to"] = ""
            continue
        target = by_id[source["linked_to"]]
        for field in ("currency", "total", "subtotal", "tax", "savings"):
            if target.get(field) in (None, "") and source.get(field) not in (None, ""):
                target[field] = source[field]
        _fill_lines(target["lines"], source.get("_items", []), target.get("currency"))
    for group in groups:
        for field in ("transaction_id", "_digest", "_items", "_separate", "_original_removed"):
            group.pop(field, None)
        tax, total = _cents(group.get("tax")), _cents(group.get("total"))
        if tax is not None and total is not None and not group.get("subtotal"):
            prices = [_cents(line.get("purchase_price")) for line in group["lines"]]
            if prices and None not in prices and sum(prices) + tax == total:
                group["subtotal"] = f"{Decimal(total - tax) / 100:.2f}"
