"""Shared reference records. Never store searches, user selections or rules here."""
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import unicodedata
from urllib.parse import urlsplit
from uuid import uuid4

from PushShoppingList.services import storage_service
from PushShoppingList.services.durable_document_runtime_service import atomic_write_json
from PushShoppingList.services.file_lock_service import workspace_write_lock

SEED = Path(__file__).resolve().parents[1] / "data" / "health_conditions.json"
KINDS = ("Medical condition", "Food allergy", "Food intolerance", "Other")
TRUSTED = ("nih.gov", "fda.gov", "cdc.gov", "medlineplus.gov")
CATEGORIES = ("Autoimmune", "Thyroid", "Digestive", "Cardiovascular", "Metabolic",
              "Kidney", "Hormonal", "Neurological", "Inflammatory", "Food allergens",
              "Food intolerances", "Nutritional", "Other")
PICKER_FIELDS = ("id", "name", "aliases", "abbreviations", "kind", "category", "description", "references", "active")


class InvalidField(ValueError):
    def __init__(self, field, message):
        super().__init__(message)
        self.field = field


def picker_records(rows):
    # Administrative notes, review history and inactive records stay in the registry.
    return [{k: row.get(k) for k in PICKER_FIELDS} for row in rows.values() if row["active"]]


def key(value):
    return "".join(c for c in unicodedata.normalize("NFKD", value.lower()) if c.isalnum())


def names(record):
    return {key(v) for v in (record["name"], *record["aliases"], *record["abbreviations"])}


def _path():
    return storage_service.USER_DATA_DIR.parent / "health_condition_library.json"


def records():
    # Keep the seed versioned. An admin edit overrides only that specific ID.
    base = {r["id"]: r for r in json.loads(SEED.read_text(encoding="utf-8"))}
    path = _path()
    if path.exists():
        base.update(json.loads(path.read_text(encoding="utf-8")))
    return base


def revision(rows):
    return sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def _text(value, limit):
    if not isinstance(value, str) or not key(value) or len(value) > limit or re.search(r"@|https?:|www\.", value, re.I):
        raise ValueError("Enter valid text within the field limits. Keep links in References.")
    return " ".join(value.split())


def _list(value, limit):
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError(f"Enter at most {limit} values.")
    return value


def _url(value):
    if isinstance(value, str) and len(value) <= 500 and re.fullmatch(
        r"https://(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]+/[\w./%~-]*", value, re.ASCII | re.I
    ):
        host = urlsplit(value).hostname
        if any(host == domain or host.endswith("." + domain) for domain in TRUSTED):
            return value
    raise ValueError("Use direct HTTPS links to NIH, MedlinePlus, CDC or FDA pages.")


def _review_date(value, today):
    if value is None or value == "":
        return None
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            if date.fromisoformat(value) <= today:
                return value
        except ValueError:
            pass
    raise ValueError("Use a valid past or current review date.")


def source_date(value, today):
    """Retain the publisher's original ISO precision, including year or month only."""
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}(?:-[0-9]{2}){0,2}", value):
        try:
            if date.fromisoformat(value + "-01" * (2 - value.count("-"))) <= today:
                return value
        except ValueError:
            pass
    raise ValueError("Use a source review date through today in YYYY, YYYY-MM or YYYY-MM-DD format.")


def _references(record, previous, today):
    # Keep the original URL array for existing readers and store optional
    # administrative fields by URL. Old clients may omit the extra fields.
    urls = [_url(s) for s in _list(record.get("references"), 6)]
    if not urls:
        raise ValueError("Include at least one public reference.")
    if len(set(urls)) != len(urls):
        raise ValueError("Remove duplicate reference URLs.")
    metadata = record.get("reference_details", previous.get("reference_details", {}))
    if not isinstance(metadata, dict):
        raise ValueError("Check the reference details.")
    details = {}
    for url in urls:
        item = metadata.get(url, {})
        if not isinstance(item, dict):
            raise ValueError("Check the reference details.")
        if item:
            details[url] = {"reviewed_at": _review_date(item.get("reviewed_at"), today)}
            if item.get("source_date"):
                details[url]["source_date"] = source_date(item["source_date"], today)
            if item.get("dietary"):
                details[url]["dietary"] = _text(item["dietary"], 400)
            for field, limit in (("title", 160), ("publisher", 100), ("notes", 400)):
                value = item.get(field, "")
                details[url][field] = _text(value, limit) if value != "" else ""
    return urls, details


def validate(record, rows):
    if not isinstance(record, dict) or record.get("kind") not in KINDS or type(record.get("active")) is not bool:
        raise ValueError("Choose a valid type and status.")
    rid = record.get("id", "")
    if not isinstance(rid, str) or (rid and rid not in rows):
        raise ValueError("Unknown library record.")
    now = datetime.now(timezone.utc)
    previous = rows.get(rid, {})
    result = dict(id=rid or uuid4().hex, kind=record["kind"], active=record["active"],
                  created_at=previous.get("created_at", now.isoformat()), updated_at=now.isoformat())
    try:
        for field, limit in (("name", 80), ("category", 60), ("description", 240)):
            result[field] = _text(record.get(field), limit)
        # Reuse the existing spelling without rewriting older records on read.
        categories = {key(v): v for v in CATEGORIES}
        categories.update({key(r["category"]): r["category"] for r in rows.values() if r.get("category")})
        if previous.get("category") != result["category"]:
            result["category"] = categories.get(key(result["category"]), result["category"])
        owners = {word: r["name"] for r in rows.values() if r["id"] != rid for word in names(r)}
        seen = set()
        for field in ("name", "aliases", "abbreviations"):
            if field != "name":
                result[field] = [_text(s, 80) for s in _list(record.get(field, []), 30)]
            for value in ([result["name"]] if field == "name" else result[field]):
                word = key(value)
                if word in owners:
                    raise ValueError("Already used by " + owners[word] + ". Review that entry first.")
                # Some legacy records include a punctuation variant of their own name.
                if word in seen and not (value in previous.get(field, []) and
                                         word == key(previous["name"]) == key(result["name"]) and
                                         result[field].count(value) == 1):
                    raise ValueError("Each name, alias or abbreviation must be distinct.")
                seen.add(word)
        field = "reviewed_at"
        result[field] = _review_date(record.get(field, previous.get(field)), now.date())
        field = "references"
        result["references"], details = _references(record, previous, now.date())
        if details:
            result["reference_details"] = details
    except ValueError as exc:
        raise InvalidField(field, str(exc)) from exc
    return result


class StaleLibrary(Exception):
    pass


def update(record, expected):
    path = _path()
    with workspace_write_lock("health_condition_library", lock_root=path.parent / ".locks"):
        rows = records()
        if revision(rows) != expected:
            raise StaleLibrary
        clean = validate(record, rows)
        overrides = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        overrides[clean["id"]] = clean
        atomic_write_json(path, overrides)
        rows[clean["id"]] = clean
        return clean, revision(rows)
