"""Extend a completed photo receipt without opening a second purchase or crediting old rows."""
from hashlib import sha256

from . import pantry_receipts, pantry_service as pantry, purchase_receipts as purchases
from . import receipt_fragments, receipt_photos, receipt_storage as storage
from .shopping_workspace import key


FIELDS = ("store_id", "store_name", "purchase_date", "receipt_total", "currency_code")
STALE = "This purchase changed. Reopen the receipt and check the photos again."


def remember_lines(record):
    """Preserve product order, including unreadable prices, after the review and stock are gone."""
    if receipt_fragments.is_photo(record) and record.get("pending_candidates"):
        record["photo_lines"] = [list(receipt_photos._identity(row)) for row in record["pending_candidates"]]


def _lines(record):
    if record.get("photo_lines"):
        return record["photo_lines"]
    # Older completed reviews only kept their priced product lines.
    return [receipt_photos._identity(dict(raw_line=item.get("raw") or "", product_name=item.get("name") or "",
                                         quantity=item.get("quantity"),
                                         line_total=pantry.parse_receipt_money(item.get("purchase_price"))))
            for item in record.get("checkout", {}).get("items", [])]


def _digests(record):
    facts = record["checkout"]
    return facts.get("photo_digests") or [facts.get("file_digest")]


def offer(parent, part):
    """Only offer to extend a unique ordered edge, never an interior rescan."""
    if (not part.get("pending_candidates") or part.get("photo_checks") or
            parent.get("status") not in ("added", "completed", "committed", "saved") or
            parent.get("linked_purchase_group") or not receipt_fragments.is_photo(parent)
            or not receipt_fragments.is_photo(part) or not parent.get("checkout")):
        return None
    edge = receipt_fragments.overlap(parent, parent["checkout"], part, part["checkout"], edges_only=True)
    if not edge or not all(_digests(parent) + _digests(part)):
        return None
    _, prepend = edge
    old = _lines(parent)
    rows = part["pending_candidates"]
    new = [receipt_photos._identity(row) for row in rows]
    left, right = (new, old) if prepend else (old, new)
    # Require a contiguous seam. A missing price can hide a product in the priced
    # comparison, so also check the ordered names and codes before exposing new rows.
    for size in range(min(len(left), len(right)), 1, -1):
        pairs = list(zip(left[-size:], right[:size]))
        if not all((a[1] and a[1] == b[1]) or (a[0] and a[0] == b[0]) for a, b in pairs):
            continue
        if size == len(new) or size < edge[0]:
            return None
        certain = all(a[1] == b[1] and receipt_photos._same(tuple(a), tuple(b)) for a, b in pairs)
        signature = key("continue-receipt", parent["receipt_id"], parent["checkout"], old,
                        parent.get("added_count"), parent.get("candidate_count"),
                        [parent.get(f) for f in FIELDS], part["checkout"], new, size, prepend)
        return dict(source=parent["receipt_id"], confirmation=signature, skipped=size,
                    new_count=len(new)-size, previous=int(parent.get("added_count") or 0),
                    prepend=prepend, check=not certain)
    return None


def new_indices(plan):
    start = 0 if plan["prepend"] else plan["skipped"]
    return range(start, start + plan["new_count"])


def remaining(part):
    return [part["pending_candidates"][i] for i in new_indices(part["continuation"])]


def comparison(rows, plan):
    """Show the same rows as the review, including lines the OCR couldn't price."""
    new = new_indices(plan)
    return [dict(name=row["product_name"], quantity=row["quantity"], overlap=i not in new,
                 price=f'{row["line_total"]:.2f}' if row.get("line_total") is not None else None)
            for i, row in enumerate(rows[:100])]


def parent_for(history, part):
    source = part["continuation"]["source"]
    return next((r for r in history["receipts"] if r["receipt_id"] == source), None)


def metadata(parent, part):
    return {f: parent.get(f) or part.get(f) or "" for f in FIELDS}


def check_limits(*records):
    if sum(len(_digests(r)) for r in records) > pantry_receipts.PHOTO_LIMIT:
        raise ValueError("This receipt has reached the photo limit.")
    if sum(storage.size(r) for r in records) > pantry_receipts.BATCH_LIMIT:
        raise ValueError("The photos for one receipt must total at most 40 MB.")


def begin(history, parent, part, plan):
    """The upload is still disposable. Its originals transfer only after confirmation."""
    hours = storage.preferences(history)["pending_hours"]
    for draft in history["receipts"]:
        if (draft.get("status") == "pending" and not storage.review_expired(draft, hours)
                and draft.get("continuation", {}).get("source") == parent["receipt_id"]):
            if draft.get("continuation") == plan:
                raise purchases.UploadMatch(review_id=draft["receipt_id"])
            raise ValueError("Finish or cancel the new items in Receipt History before adding another section.")
    check_limits(parent, part)
    part["continuation"] = plan


def prepare(history, part, inventory, corrections, selected):
    """Recompute the server-issued plan inside the account lock, including other completed trips."""
    parent = parent_for(history, part)
    match = purchases.duplicate_import(part, records=history["receipts"], inventory=inventory, preview=True)
    plan = part["continuation"]
    if not parent or not match or match.get("extension") != plan:
        raise ValueError(STALE)
    details = metadata(parent, part)
    for field in ("store_name", "purchase_date"):
        if (details[field] and corrections.get(field)
                and pantry_receipts.normalized(details[field]) != pantry_receipts.normalized(corrections[field])):
            raise ValueError("The store and date must match the existing purchase.")
    if purchases._conflicting_checkout(purchases._checkout_group(details, {}),
                                       purchases._checkout_group(corrections, {})):
        raise ValueError("The receipt total and currency must match the existing purchase.")
    for field in FIELDS:
        if corrections.get(field):
            details[field] = corrections[field]
    check_limits(parent, part)
    storage.check_transfer(history, parent, part, _digests(part))
    start = int(parent.get("candidate_count") or len(_lines(parent)))
    indices = sorted(selected.intersection(range(plan["new_count"])))
    credits = inventory.get("reconciliation", {}).get("receipts", {})
    if any(key(parent["receipt_id"], start+i) in credits for i in indices):
        raise ValueError(STALE)
    # Write intent first. If the process stops after Pantry is saved, durable line
    # credits let us finish the same purchase rather than inserting the rows twice.
    part["continuation_commit"] = dict(start=start, indices=indices, metadata=details)
    pantry.save_receipt_history(history)
    return parent["receipt_id"], start, details


def finish(history, part):
    parent = parent_for(history, part)
    plan, commit = part["continuation"], part["continuation_commit"]
    rows = remaining(part)
    facts = dict(parent["checkout"])
    extra = part["checkout"]

    def ordered(old, new):
        return new + old if plan["prepend"] else old + new

    lines = ordered(_lines(parent), [list(receipt_photos._identity(row)) for row in rows])
    more = [dict(name=r["product_name"], raw=r["raw_line"], quantity=r["quantity"],
                 purchase_price=f'{r["line_total"]:.2f}') for r in rows if r.get("line_total") is not None]
    facts["items"] = ordered(facts.get("items", []), more)
    for field in ("subtotal", "tax", "savings", "transaction_id"):
        if field in extra:
            facts.setdefault(field, extra[field])
    digests = ordered(_digests(parent), _digests(part))
    facts["photo_digests"] = digests
    facts["file_digest"] = sha256("".join(sorted(digests)).encode()).hexdigest()
    facts.pop("text_digest", None)
    storage.transfer_photos(parent, part, plan["prepend"])
    parent.update(commit["metadata"], checkout=facts, photo_lines=lines,
                  candidate_count=commit["start"] + len(rows),
                  total_item_count=int(parent.get("total_item_count") or 0) + sum(r.get("quantity") or 1 for r in rows),
                  added_count=plan["previous"] + len(commit["indices"]), last_updated=pantry.now_iso())
    history["receipts"].remove(part)
    pantry.save_receipt_history(history)
    try:
        storage.finish_cleanup(history, parent)
    except storage.StorageError:
        pass  # The persisted removal job will retry.


def recover(history, inventory=None):
    """Complete a previously interrupted confirmation before expiry or another edit."""
    for part in list(history["receipts"]):
        commit = part.get("continuation_commit")
        if not commit:
            continue
        if inventory is None:
            inventory = pantry.load_pantry_inventory()
        credits = inventory.get("reconciliation", {}).get("receipts", {})
        source = part["continuation"]["source"]
        if all(key(source, commit["start"]+i) in credits for i in commit["indices"]):
            finish(history, part)
        else:
            part.pop("continuation_commit")
            pantry.save_receipt_history(history)
