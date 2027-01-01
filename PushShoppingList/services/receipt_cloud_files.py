"""Account-local references to encrypted originals. Called under the receipt history lock."""
from collections import Counter
from hashlib import sha256
import uuid

from . import private_receipt_r2 as r2


def parts(record):
    """Return physical parts in display order, including pre-sharing R2 uploads."""
    if "cloud_parts" in record:
        return record["cloud_parts"]
    checkout = record.get("checkout") or {}
    if not record.get("photos"):
        return [dict(id=record["receipt_id"], number=1, digest=checkout.get("file_digest"),
                     size=record["original_bytes"])]
    hashes = checkout.get("photo_digests") or []
    return [dict(id=record["receipt_id"], number=n, digest=hashes[n-1] if n <= len(hashes) else None)
            for n in range(1, len(record["photos"])+1)]


def address(part):
    return part["id"], part["number"]


def references(record):
    return {address(part) for part in parts(record)}


def removal(identity, objects):
    return {"cloud_id": identity, "objects": [list(key) for key in sorted(objects)]}


def removal_keys(rid, copies):
    if "objects" in copies:
        return {tuple(pair) for pair in copies["objects"]}
    # Cleanup jobs saved before sharing addressed the receipt's own numbered objects.
    return {(rid, n) for n in range(1, copies["count"]+1)}


def unreferenced(history, rid, copies):
    keys = removal_keys(rid, copies)
    for row in history["receipts"]:
        if row.get("cloud_id") == copies["cloud_id"]:
            keys.difference_update(references(row))
    return keys


def plan(history, vault, rid, contents):
    """Resolve existing objects before issuing any PUT. Only new writes belong to rollback."""
    by_digest = {}
    unknown = {}
    occupied = set()
    for row in history["receipts"]:
        cleanup = row.get("remove_copies") or {}
        if cleanup.get("cloud_id") == vault.identity:
            occupied.update(removal_keys(row["receipt_id"], cleanup))
        if row.get("cloud_id") != vault.identity:
            continue
        for part in parts(row):
            key = address(part)
            occupied.add(key)
            if part.get("digest"):
                by_digest[part["digest"]] = key
            else:
                unknown[key] = part.get("size")

    resolved, writes, verified = [], {}, {}
    for number, data in enumerate(contents, 1):
        digest = sha256(data).hexdigest()
        key = by_digest.get(digest)
        if key is None:
            # Older pasted text and some migrated uploads lack a raw file digest.
            for candidate, size in list(unknown.items()):
                if size is not None and size != len(data):
                    continue
                content = vault.read(*candidate)
                del unknown[candidate]
                fingerprint = sha256(content).hexdigest()
                by_digest[fingerprint] = candidate
                if content == data:
                    key = candidate
                    verified[key] = data
                    break
        if key is None:
            key = (rid, number)
            # A previous cloud-to-local move may have left this slot in use by another review.
            if key in occupied:
                key = (uuid.uuid4().hex, number)
            by_digest[digest] = key
            writes[key] = data
            verified[key] = data
        elif key not in verified:
            verified[key] = vault.read(*key)
        if verified[key] != data:
            raise r2.StorageError("The saved receipt could not be verified. Please retry.")
        resolved.append(dict(id=key[0], number=key[1], digest=digest, size=len(data)))
    return resolved, writes


def usage(records):
    """Count each physical object once while keeping every logical review manageable."""
    seen = Counter()
    sets = set()
    total = 0
    # Old photo batches only have an aggregate size. Count their native parts first.
    rows = [r for r in records if r.get("cloud_id")]
    for row in sorted(rows, key=lambda r: "cloud_parts" in r):
        files = {}
        for part in parts(row):
            files[(row["cloud_id"], address(part))] = part.get("size")
        sets.add(frozenset(files))
        if "cloud_parts" not in row:
            total += row["original_bytes"]
        else:
            total += sum(size for key, size in files.items() if key not in seen)
        seen.update(files.keys())
    shared = {r["receipt_id"] for r in rows
              if any(seen[(r["cloud_id"], key)] > 1 for key in references(r))}
    return total, len(sets), shared
