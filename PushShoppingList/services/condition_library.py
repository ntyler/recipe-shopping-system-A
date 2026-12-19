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


def picker_records(rows, guide_kinds=None):
    # Administrative notes, review history and inactive records stay in the registry.
    public = [{k: row.get(k) for k in PICKER_FIELDS} for row in rows.values() if row["active"]]
    if guide_kinds:
        for row in public:
            if guide_kinds[row["kind"]] != row["kind"]:
                row["guide_kind"] = guide_kinds[row["kind"]]
    return public


def key(value):
    return "".join(c for c in unicodedata.normalize("NFKD", value.lower()) if c.isalnum())


def names(record):
    return {key(v) for v in (record["name"], *record["aliases"], *record["abbreviations"])}


def _path():
    return storage_service.USER_DATA_DIR.parent / "health_condition_library.json"


def _labels(stored, collection, defaults, rows, field):
    labels = stored.get(collection)
    if labels is None:
        labels = {"seed-" + key(name): name for name in defaults}
    # Include legacy overrides and new seed values without reusing a renamed label's ID.
    by_key = {key(label): cid for cid, label in labels.items()}
    for row in rows.values():
        label = row.get(field) or ""
        normalized = key(label)
        if not normalized:
            continue
        if normalized not in by_key:
            cid = "seed-" + normalized
            while cid in labels:
                cid += "-new"
            by_key[normalized] = cid
            labels[cid] = label
        elif collection not in stored:
            labels[by_key[normalized]] = label
    return labels


def _read(with_food=False):
    """Read records and both sets of labels from one snapshot. Upgrade on the first write."""
    rows = {r["id"]: r for r in json.loads(SEED.read_text(encoding="utf-8"))}
    path = _path()
    stored = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    overrides = stored.get("overrides", stored)
    rows.update(overrides)
    categories = _labels(stored, "categories", CATEGORIES, rows, "category")
    kinds = _labels(stored, "kinds", KINDS, rows, "kind")
    state = rows, overrides, categories, kinds
    if with_food:
        return (*state, stored.get("food", {}) if "overrides" in stored else {})
    return state


def _write(overrides, categories, kinds, food):
    document = dict(overrides=overrides, categories=categories, kinds=kinds)
    if food:
        document["food"] = food
    atomic_write_json(_path(), document)


def records():
    return _read()[0]


def records_with_guide_kinds(with_food=False):
    """Keep the built-in order and the guide's fixed vocabulary independent of display names."""
    rows, _, _, kinds, food = _read(with_food=True)
    roles = {"seed-" + key(label): label for label in KINDS}
    # Custom types receive the same private handling as health concerns in the guide.
    result = rows, {label: roles.get(cid, "Medical condition") for cid, label in kinds.items()}
    return (*result, food) if with_food else result


def revision(rows):
    return sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def _catalog(rows, categories, kinds):
    return dict(revision=revision(rows), category_revision=revision(categories), kind_revision=revision(kinds),
                kinds=[dict(id=cid, name=name) for cid, name in kinds.items()],
                categories=[dict(id=cid, name=name) for cid, name in
                            sorted(categories.items(), key=lambda pair: pair[1].casefold())])


def admin_catalog(with_food=False):
    rows, _, categories, kinds, food = _read(with_food=True)
    result = rows, _catalog(rows, categories, kinds)
    return (*result, food) if with_food else result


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


def validate(record, rows, category_names=None, kind_names=None):
    if kind_names is None:
        kind_names = _read()[3].values()
    if (not isinstance(record, dict) or not isinstance(record.get("kind"), str)
            or record["kind"] not in kind_names or type(record.get("active")) is not bool):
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
        if category_names is None:
            category_names = [r["category"] for r in rows.values() if r.get("category")]
        categories = {key(v): v for v in category_names}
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


def save_record(record, expected, expected_categories=None, expected_kinds=None, food_edit=None):
    result = save_records([record], expected, expected_categories, expected_kinds, food_edit)
    result["record"], = result.pop("records")
    return result


def save_records(records, expected, expected_categories=None, expected_kinds=None, food_edit=None):
    """Validate the entire set against one catalog, then replace the library once."""
    path = _path()
    with workspace_write_lock("health_condition_library", lock_root=path.parent / ".locks"):
        rows, overrides, categories, kinds, food = _read(with_food=True)
        if (revision(rows) != expected or
                (expected_categories is not None and revision(categories) != expected_categories) or
                (expected_kinds is not None and revision(kinds) != expected_kinds)):
            raise StaleLibrary
        saved = []
        for record in records:
            try:
                clean = validate(record, rows, categories.values(), kinds.values())
            except ValueError as exc:
                if len(records) == 1:
                    raise
                raise ValueError(f"{record['name']} — {exc} No drafts were saved.") from exc
            # An administrator can also accept a new category from a reference review.
            if not any(key(label) == key(clean["category"]) for label in categories.values()):
                categories[uuid4().hex] = clean["category"]
            # Later drafts must see the names and aliases claimed by earlier ones.
            if food_edit is not None:
                from PushShoppingList.services import condition_restrictions
                previous = rows.get(clean["id"])
                condition_restrictions.save_links(food, food_edit, clean)
                # A link-only edit must leave condition versions and pending reviews intact.
                if previous and all(clean.get(k) == previous.get(k) for k in (*PICKER_FIELDS, "reviewed_at", "reference_details")):
                    clean = previous
            if clean is not rows.get(clean["id"]):
                rows[clean["id"]] = overrides[clean["id"]] = clean
            saved.append(clean)
        _write(overrides, categories, kinds, food)
        return dict(records=saved, **_catalog(rows, categories, kinds))


def update(record, expected):
    result = save_record(record, expected)
    return result["record"], result["revision"]


def change_category(payload):
    return _change_label(payload, "category", "category")


def change_kind(payload):
    return _change_label(payload, "kind", "condition type")


def _change_label(payload, field, noun):
    """Mutate labels and all affected overrides under the library's existing lock."""
    path = _path()
    with workspace_write_lock("health_condition_library", lock_root=path.parent / ".locks"):
        rows, overrides, categories, kinds, food = _read(with_food=True)
        labels = kinds if field == "kind" else categories
        if (payload.get("revision") != revision(rows) or field + "_revision" not in payload
                or ("kind_revision" in payload and payload["kind_revision"] != revision(kinds))
                or ("category_revision" in payload and payload["category_revision"] != revision(categories))):
            raise StaleLibrary
        action, cid = payload.get("action"), payload.get("id")
        if action not in ("add", "rename", "delete"):
            raise ValueError(f"Choose a {noun} action.")
        if action == "add":
            cid = uuid4().hex
        elif not isinstance(cid, str) or cid not in labels:
            raise ValueError(f"Choose an existing {noun}.")
        old = labels.get(cid)
        affected = [row for row in rows.values() if old and key(row.get(field) or "") == key(old)]
        if action == "delete":
            if payload.get("confirm") is not True:
                raise ValueError(f"Confirm the {noun} deletion.")
            if field == "kind" and len(labels) == 1:
                raise ValueError("Add another condition type before removing the last one.")
            target = payload.get("replacement")
            if (affected or target) and (not isinstance(target, str) or target == cid or target not in labels):
                raise ValueError(f"Choose another {noun} for the affected conditions.")
            name = labels[target] if target else None
            del labels[cid]
        else:
            name = _text(payload.get("name"), 60)
            if any(key(label) == key(name) and other != cid for other, label in labels.items()):
                raise ValueError(f"A {noun} with this name already exists.")
            labels[cid] = name
        now = datetime.now(timezone.utc).isoformat()
        for row in affected:
            row[field] = name
            row["updated_at"] = now
            overrides[row["id"]] = row
        _write(overrides, categories, kinds, food)
        return dict(id=cid, previous=old, name=name, changed=affected, **_catalog(rows, categories, kinds))
