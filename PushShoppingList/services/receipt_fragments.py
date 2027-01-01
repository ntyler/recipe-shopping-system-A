"""Conservative, account-local photo matches. A match only ever prompts for review."""
from collections import defaultdict, deque
from pathlib import Path
import re

from . import pantry_receipts, purchase_receipts as purchases


def is_photo(record):
    return bool((record.get("checkout") or {}).get("photo_digests") or
                Path(record.get("original_filename") or record.get("stored_path") or "").suffix.lower()
                in pantry_receipts.IMAGE_FORMATS)


def _lines(facts):
    # Never compare detached numbers, tax lines, or unpriced product names.
    rows = []
    for row in facts.get("items", []):
        product = purchases.priced_product(row)
        if not product:
            continue
        name, price = product
        code = re.match(r"^\*?(\d{4,14})\s", row.get("raw") or "")
        rows.append((name, price, code[1] if code else ""))
    return rows


def _keys(line):
    name, price, code = line
    yield ("name", name, price)
    if code:
        yield ("code", code, price)


def overlap(prior, previous, info, facts, *, edges_only=False):
    """Find a run of distinct, priced products in scan order, in either upload order."""
    for field in ("store_name", "purchase_date"):
        left, right = (pantry_receipts.normalized(r.get(field) or "") for r in (prior, info))
        if left and right and left != right:
            return None
    if purchases._conflicting_checkout(purchases._checkout_group(prior, previous),
                                       purchases._checkout_group(info, facts)):
        return None
    # Complete checkouts still need the usual transaction or full-basket checks.
    if all(r.get("store_name") and r.get("purchase_date") and r.get("receipt_total")
           for r in (info, prior)):
        return None
    a, b = _lines(previous), _lines(facts)
    if any(len({name for name, _, _ in rows}) < 2 for rows in (a, b)):
        return None
    positions = defaultdict(list)
    for i, line in enumerate(a):
        for key in _keys(line):
            positions[key].append(i)
    best = None
    recent = deque(maxlen=3)
    for j, line in enumerate(b):
        current = {}
        for i in {i for key in _keys(line) for i in positions.get(key, ())}:
            # A price can be unreadable on just one page. Allow up to two missed
            # rows between matches, always advancing on both receipts.
            size, first, start, distinct = 1, i, j, False
            for distance, runs in enumerate(recent, 1):
                for k in range(i-1, i-4, -1):
                    if k not in runs:
                        continue
                    length, x, y, different = runs[k]
                    if length+1 > size:
                        size, first, start = length+1, x, y
                        distinct = different or (a[i][0] != a[k][0] and line[0] != b[j-distance][0])
            current[i] = size, first, start, distinct
            if not distinct:
                continue
            after = i == len(a)-1 and start == 0
            before = j == len(b)-1 and first == 0
            missed = i-first+1 + j-start+1 - 2*size
            if missed > max(1, size//2):
                # A misread price can count as a gap on both sides. Only allow
                # one such row, between priced matches at a shared photo edge,
                # with the same names and readable product codes throughout.
                if not ((after or before) and i-first == j-start == size and all(
                        x[0] == y[0] and x[2] and x[2] == y[2]
                        for x, y in zip(a[first:i+1], b[start:j+1]))):
                    continue
            # Two matching edge lines suggest a continuation. For an interior crop
            # require a longer run covering most of the smaller set of priced lines.
            if not (after or before) and (edges_only or size < 3 or size*5 < 3*min(len(a), len(b))):
                continue
            if best is None or size > best[0]:
                best = size, before and not after
        recent.appendleft(current)
    return best


def continuation(history, record, inventory, hours):
    """Offer a single ordered join, bound to the state the user actually compared."""
    from . import receipt_storage as storage
    from .shopping_workspace import key

    if not is_photo(record) or record.get("photos") or not record.get("pending_candidates"):
        return None
    credits = inventory.get("reconciliation", {}).get("receipts", {})
    best = None
    for draft in reversed(history["receipts"]):
        if (draft.get("status") != "pending" or not draft.get("pending_candidates")
                or not is_photo(draft) or draft.get("repeat_review") or draft.get("added_count")
                or storage.review_expired(draft, hours) or purchases.credited_operations(draft, credits)):
            continue
        evidence = draft.get("checkout") or {}
        found = overlap(draft, evidence, record, record["checkout"], edges_only=True)
        if not found or (best and found[0] <= best[0]):
            continue
        count, prepend = found
        token = key("join-photos", draft["receipt_id"], evidence, draft.get("photo_revision"),
                    draft.get("photo_skips"), record["checkout"], prepend, storage.preferences(history))
        best = count, prepend, draft, token
    return best
