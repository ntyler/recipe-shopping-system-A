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
    if isinstance(value, str) and len(value) <= 500 and re.fullmatch(r"https://[A-Za-z0-9.-]+/[\w./%~-]*", value):
        host = urlsplit(value).hostname
        if any(host == domain or host.endswith("." + domain) for domain in TRUSTED):
            return value
    raise ValueError("Use direct HTTPS links to NIH, MedlinePlus, CDC or FDA pages.")


def validate(record, rows):
    if not isinstance(record, dict) or record.get("kind") not in KINDS or type(record.get("active")) is not bool:
        raise ValueError("Choose a valid type and status.")
    rid = record.get("id", "")
    if not isinstance(rid, str) or (rid and rid not in rows):
        raise ValueError("Unknown library record.")
    now = datetime.now(timezone.utc)
    reviewed = record.get("reviewed_at") or None
    if reviewed and (not isinstance(reviewed, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", reviewed)
                     or date.fromisoformat(reviewed) > now.date()):
        raise ValueError("Use a valid past or current review date.")
    result = dict(id=rid or uuid4().hex, name=_text(record.get("name"), 80),
                  kind=record["kind"], category=_text(record.get("category"), 60),
                  description=_text(record.get("description"), 240), active=record["active"],
                  created_at=rows.get(rid, {}).get("created_at", now.isoformat()),
                  updated_at=now.isoformat(), reviewed_at=reviewed)
    for field in ("aliases", "abbreviations"):
        result[field] = list(dict.fromkeys(_text(s, 80) for s in _list(record.get(field, []), 30)))
    result["references"] = list(dict.fromkeys(_url(s) for s in _list(record.get("references"), 6)))
    if not result["references"]:
        raise ValueError("Include at least one public reference.")
    for other in rows.values():
        if other["id"] != rid and names(other) & names(result):
            raise ValueError("A name or alias already belongs to " + other["name"] + ". Review that entry first.")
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
