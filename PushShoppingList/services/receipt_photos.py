"""Ordered photos of one checkout. Never deduplicate products across an entire basket."""
from difflib import SequenceMatcher
import hashlib
from pathlib import Path
import re
import uuid

from . import pantry_receipts as receipts, pantry_service as pantry, purchase_receipts as purchases


_ADDRESS = re.compile(
    r"^\d{3,6}\s+.+\s(?:rd|road|st|street|ave|avenue|blvd|drive|dr|ln|lane|pike|hwy|highway)\.?$", re.I
)


def product_candidates(candidates):
    # A street address in a header can look like a short product code.
    return [row for i, row in enumerate(candidates)
            if i >= 10 or not _ADDRESS.fullmatch(row["raw_line"])]


def _identity(row):
    code = re.match(r"^\*?(\d{4,14})\s", row["raw_line"])
    name = receipts.normalized(row["product_name"]).replace(" ", "")
    return (code[1] if code else "", name, row["quantity"], row.get("line_total"))


def _same(a, b):
    # A missing barcode is common at the edge of a photo. Two different readable
    # codes or two different prices/quantities cannot safely be reconciled.
    if a[0] and b[0] and a[0] != b[0]:
        return False
    product = (a[0] and a[0] == b[0]) or (a[1] and a[1] == b[1])
    return product and a[3] is not None and a[2:] == b[2:]


def boundary(previous, incoming):
    """Return indices in the new photo and any reason the join needs human review."""
    left = list(map(_identity, previous))
    right = list(map(_identity, incoming))
    for size in range(min(len(left), len(right)), 0, -1):
        if not all(left[i-size][1] == right[i][1] or
                   (right[i][0] and left[i-size][0] == right[i][0]) for i in range(size)):
            continue
        conflicts = [i for i in range(size) if not _same(left[i-size], right[i])
                     or left[i-size][1] != right[i][1]]
        if conflicts:
            names = ", ".join(incoming[i]["product_name"] for i in conflicts[:3])
            return set(range(size)), f"Check {names}. The product details differ between photos."
        if len({row[1] for row in right[:size]}) >= 2:
            return set(range(size)), ""
        return set(range(size)), "The same product appears on both sides. Check how many times it was purchased."

    # OCR can drop a row, split a description or misread a quantity. Suggest
    # matches only near the boundary, never silently discard these lines.
    tail, head = left[-12:], right[:12]
    possible = set()
    for key in (0, 1):
        align = SequenceMatcher(None, [a[key] for a in tail], [b[key] for b in head], autojunk=False)
        for i, j, size in align.get_matching_blocks():
            if size and j <= 2 and len(tail) - i - size <= 2:
                possible.update(k for k in range(j, j+size) if head[k][key] and _same(tail[i+k-j], head[k]))
    if possible:
        return possible, "Some lines match, but their order or details differ. Check the suggested skips."
    return set(), "No clear overlap found. Check for repeated lines or a gap between photos."


def _assemble(record, omitted):
    rows = record["photo_rows"]
    candidates = [row for i, row in enumerate(rows) if i not in omitted]
    if not candidates:
        raise ValueError("Keep at least one receipt item.")
    record["pending_candidates"] = candidates
    record["candidate_count"] = len(candidates)
    record["total_item_count"] = sum(row["quantity"] or 1 for row in candidates)
    record["photo_skips"] = sorted(omitted)
    record["checkout"]["items"] = [
        dict(name=row["product_name"], quantity=row["quantity"], raw=row["raw_line"],
             purchase_price=f'{row["line_total"]:.2f}')
        for row in candidates if row.get("line_total") is not None
    ]


def _ordered(photos, texts, digests):
    """Use only an unambiguous chain of exact product overlaps to change batch order."""
    lines = [[_identity(dict(raw_line=item["raw"], product_name=item["name"],
                             quantity=item["quantity"], line_total=item["purchase_price"]))
              for item in purchases.checkout(text)["items"]] for text in texts]
    next_page, previous = {}, set()
    for i, a in enumerate(lines):
        for j, b in enumerate(lines):
            if i == j:
                continue
            for n in range(min(len(a), len(b)) - 1, 1, -1):
                if (len({row[1] for row in b[:n]}) >= 2
                        and all(_same(x, y) for x, y in zip(a[-n:], b[:n]))):
                    if i in next_page or j in previous:
                        return photos, texts, digests
                    next_page[i] = j
                    previous.add(j)
                    break
    roots = set(range(len(photos))) - previous
    if len(roots) == 1:
        order = [roots.pop()]
        while order[-1] in next_page:
            order.append(next_page[order[-1]])
        if len(order) == len(photos) and order != list(range(len(photos))):
            # Preserve original attachment numbers for review links and ZIP downloads.
            return ([dict(photos[i], upload_number=i+1) for i in order],
                    [texts[i] for i in order], [digests[i] for i in order])
    return photos, texts, digests


def _combine(rid, photos, texts, digests, created_at):
    if sum(map(len, texts)) + len(texts) - 1 > receipts.TEXT_LIMIT:
        raise ValueError("The combined receipt exceeds 100,000 characters.")
    photos, texts, digests = _ordered(photos, texts, digests)
    combined = "\n".join(texts)
    meta, transactions = {}, set()
    catalog = receipts.stores()
    for text in texts:
        lines = [s.strip() for s in text.splitlines() if s.strip()]
        info = receipts.metadata(text, pantry.receipt_purchase_date(lines), catalog)
        transaction = purchases.checkout(text).get("transaction_id")
        if transaction:
            transactions.add(transaction)
        for field in ("store_name", "purchase_date", "currency_code", "receipt_total"):
            if meta.get(field) and info.get(field) and meta[field] != info[field]:
                raise ValueError("The photos have conflicting receipt details. Check that they show one purchase.")
        meta.update({key: value for key, value in info.items() if value})
    if len(transactions) > 1:
        raise ValueError("The photos show different transaction numbers. Process separate purchases individually.")
    purchased = meta.setdefault("purchase_date", "")
    meta.setdefault("store_name", "")
    checkout = purchases.checkout(combined)
    checkout["photo_digests"] = digests
    checkout["file_digest"] = hashlib.sha256("".join(sorted(digests)).encode()).hexdigest()
    rows, checks, skipped, previous = [], {}, set(), []
    for page, text in enumerate(texts, 1):
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        # A street number in the header can look like a short product code.
        products = [line for i, line in enumerate(lines) if i >= 10 or not _ADDRESS.fullmatch(line)]
        candidates = [dict(candidate, photo_number=page) for row in pantry.receipt_product_rows(products)
                      if (candidate := pantry.receipt_candidate(**row, purchased_date=purchased))]
        if not candidates:
            checks[str(page)] = "No products detected. Check that this photo only shows receipt details."
            continue
        if digests[page-1] in digests[:page-1]:
            # An identical file selected twice is the same photo, even in non-adjacent positions.
            skipped.update(range(len(rows), len(rows)+len(candidates)))
        elif previous:
            overlap, reason = boundary(previous, candidates)
            skipped.update(len(rows)+i for i in overlap)
            if reason:
                checks[str(page)] = reason
            previous = candidates
        else:
            previous = candidates
        rows.extend(candidates)
    if not rows:
        raise ValueError("No purchases detected. Try clearer receipt photos.")
    record = dict(receipt_id=rid, created_at=created_at, status="pending",
                  original_filename=f"{len(photos)} receipt photos", stored_path=photos[0]["stored_path"],
                  photos=photos, photo_rows=rows, photo_checks=checks, checkout=checkout,
                  **meta)
    _assemble(record, skipped)
    return record


def combine_review(history, draft, incoming, prepend):
    """Plan a replacement review using the saved OCR. No originals are written here."""
    from . import receipt_storage as storage

    mode = storage.preferences(history)["mode"]
    location = storage.location(draft)
    if (not location or (mode == "cloud") != (location == "cloud")
            or bool(draft.get("discard_after_review")) != (mode == "history")):
        raise ValueError("Receipt storage changed. Cancel the old review and upload the photos together.")
    storage.finish_cleanup(history, draft)
    count = len(draft.get("photos") or [draft])
    if count >= receipts.PHOTO_LIMIT or storage.size(draft) + storage.size(incoming) > receipts.BATCH_LIMIT:
        raise ValueError(f"Choose up to {receipts.PHOTO_LIMIT} photos totaling up to 40 MB.")
    existing = draft["checkout"]
    digests = list(existing.get("photo_digests") or [existing.get("file_digest")])
    if len(digests) != count or not all(digests):
        raise ValueError("The earlier photos could not be verified. Upload them together.")
    try:
        for n, digest in enumerate(digests, 1):
            if hashlib.sha256(storage.read_original(draft, n)).hexdigest() != digest:
                raise ValueError("The earlier photo changed. Upload the photos together.")
    except OSError:
        raise ValueError("The earlier photo is unavailable. Upload the photos together.") from None
    extra = incoming["checkout"]
    digests.insert(0 if prepend else count, extra["file_digest"])
    checkout = {**existing, **extra}
    checkout.pop("text_digest", None)
    checkout["photo_digests"] = digests
    checkout["file_digest"] = hashlib.sha256("".join(sorted(digests)).encode()).hexdigest()
    combined = dict(receipt_id=incoming["receipt_id"], created_at=draft["created_at"], status="pending",
                    original_filename=f"{count+1} receipt photos", checkout=checkout)
    for field in ("store_id", "store_name", "purchase_date", "currency_code", "receipt_total"):
        combined[field] = draft.get(field) or incoming.get(field) or ""

    # Preserve manual decisions at every earlier join. Only compare the two adjacent pages.
    offset = int(prepend)

    old = [dict(row, photo_number=row.get("photo_number", 1)+offset)
           for row in draft.get("photo_rows") or product_candidates(draft["pending_candidates"])]
    new = [dict(row, photo_number=1 if prepend else count+1) for row in product_candidates(incoming["pending_candidates"])]
    rows = new + old if prepend else old + new
    split = 1 if prepend else count
    left = [r for r in rows if r["photo_number"] == split]
    right = [r for r in rows if r["photo_number"] == split+1]
    skips, reason = boundary(left, right)
    checks = {str(int(n)+offset): note for n, note in draft.get("photo_checks", {}).items()}
    if reason:
        checks[str(split+1)] = reason
    omitted = {i + (len(new) if prepend else 0) for i in draft.get("photo_skips", [])}
    omitted.update(i + (len(new) if prepend else len(old)) for i in skips)
    combined.update(photo_rows=rows, photo_checks=checks)
    _assemble(combined, omitted)
    return combined


def save(uploads, *, review_token="", photo_choice=""):
    if not 2 <= len(uploads) <= receipts.PHOTO_LIMIT:
        raise ValueError(f"Choose up to {receipts.PHOTO_LIMIT} photos of one receipt.")
    rid = uuid.uuid4().hex
    created_at = pantry.now_iso()
    paths, photos, texts, digests = [], [], [], []
    total = 0
    with receipts.stage_upload(pantry.PANTRY_RECEIPT_UPLOAD_DIR, rid) as stage:
        for index, upload in enumerate(uploads, 1):
            filename, data = receipts.clean_upload(upload)
            suffix = Path(filename).suffix.lower()
            if suffix not in receipts.IMAGE_FORMATS:
                raise ValueError("Combine only photos of one receipt. Upload a PDF or text file separately.")
            total += len(data)
            if total > receipts.BATCH_LIMIT:
                raise ValueError("Choose receipt photos totaling up to 40 MB.")
            path = stage(f"{index:02}{suffix}", data)
            paths.append(path)
            photos.append(dict(stored_path=f"pantry_receipts/{path.name}", filename=filename))
            digests.append(hashlib.sha256(data).hexdigest())
        for page, path in enumerate(paths, 1):
            text = pantry.extract_receipt_text_from_file(path).strip()
            if not text:
                raise ValueError(f"Couldn’t read photo {page}. Replace it with a clearer photo and try again.")
            texts.append(text)
        record = _combine(rid, photos, texts, digests, created_at)
        pantry.append_receipt_history(record, review_token=review_token, photo_choice=photo_choice)
    return dict(receipt_id=rid, record=record, candidates=record["pending_candidates"])


def review(record):
    if not record.get("photo_rows"):
        return None
    skipped = set(record["photo_skips"])
    photos = record.get("photos") or []
    pages = [dict(number=photos[i-1].get("upload_number", i) if photos else i,
                  rows=[], check=record["photo_checks"].get(str(i)))
             for i in range(1, record.get("review_photo_count", len(record.get("photos", [])))+1)]
    for index, row in enumerate(record["photo_rows"]):
        pages[row["photo_number"]-1]["rows"].append(dict(
            index=index, skip=index in skipped, name=row["product_name"], quantity=row["quantity"],
            price=row.get("line_total_label"), code=_identity(row)[0], raw=row["raw_line"]))
    return dict(pages=pages, skipped=len(skipped), checks=len(record["photo_checks"]),
                revision=record.get("photo_revision", "initial"))


def resolve(rid, values):
    """Called under the receipt write lock. Rebuild the evidence before the duplicate check."""
    history = pantry.load_receipt_history()
    record = next(r for r in history["receipts"] if r["receipt_id"] == rid)
    allowed = {str(i) for i in range(len(record["photo_rows"]))}
    if not set(values) <= allowed:
        raise ValueError("Check the receipt lines and try again.")
    _assemble(record, {int(v) for v in values})
    record.update(photo_checks={}, photo_revision=uuid.uuid4().hex)
    pantry.save_receipt_history(history)
