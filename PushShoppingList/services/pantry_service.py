import base64
import hashlib
import json
import mimetypes
import os
import re
import uuid
from datetime import datetime, timezone
from datetime import date
from datetime import timedelta
from pathlib import Path

from werkzeug.utils import secure_filename

from PushShoppingList.services import pantry_receipts, storage_service
from PushShoppingList.services.file_lock_service import workspace_write_lock
from PushShoppingList.services import durable_document_runtime_service as durable_runtime
from PushShoppingList.services.image_variant_service import ensure_webp_variants
from PushShoppingList.services.image_variant_service import image_variant_payload
from PushShoppingList.services.image_variant_service import webp_variant_path
from PushShoppingList.services.image_variant_service import local_static_image_variants
from PushShoppingList.services.openai_model_health import provider_error
from PushShoppingList.services.openai_throttle_service import throttled_image_generation
from PushShoppingList.services.openai_usage_service import record_openai_usage
from PushShoppingList.services.recipe_extract_service import STORE_SECTION_ORDER
from PushShoppingList.services.recipe_extract_service import classify_store_section
from PushShoppingList.services.recipe_extract_service import get_openai_client
from PushShoppingList.services.storage_service import scoped_package_path


# AI Pantry storage is intentionally local-file based for the MVP.
PANTRY_INVENTORY_FILENAME = "pantry_inventory.json"
PANTRY_INVENTORY_FILE = scoped_package_path("pantry_inventory.json")
PANTRY_RECEIPT_HISTORY_FILE = scoped_package_path("pantry_receipt_history.json")
PANTRY_RECEIPT_UPLOAD_DIR = scoped_package_path("pantry_receipts")
PANTRY_IMAGE_FOLDER = Path(__file__).resolve().parents[1] / "static" / "generated" / "pantry_items"
PANTRY_IMAGE_URL_PREFIX = "/static/generated/pantry_items"
PANTRY_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".avif"}
PANTRY_DATE_FIELDS = (
    "purchased_date",
    "opened_date",
    "expiration_date",
    "freeze_by_date",
    "frozen_date",
    "reminder_dismissed_until",
)
PANTRY_STATUS_VALUES = {"available", "opened", "frozen", "used"}
DEFAULT_PANTRY_STORAGE_LOCATIONS = ("pantry", "fridge", "freezer", "counter")
PANTRY_STORAGE_LOCATION_VALUES = {"pantry", "fridge", "freezer", "counter", "unknown"}
PANTRY_STORAGE_LOCATION_LABELS = {
    "pantry": "Pantry",
    "fridge": "Fridge",
    "freezer": "Freezer",
    "counter": "Counter",
    "unknown": "Review",
    "": "Review",
}
PANTRY_STORE_SECTION_KEYWORDS = (
    ("baked beans", "CANNED"),
    ("baked bean", "CANNED"),
    ("canned beans", "CANNED"),
    ("canned bean", "CANNED"),
)
DEFAULT_REMINDER_OFFSETS_DAYS = [1]

DEFAULT_CONFIDENCE_BY_SOURCE = {
    "shopping_list": 0.90,
    "receipt": 0.85,
    "manual": 0.75,
    "photo": 0.60,
    "barcode": 0.95,
}

SOURCE_VALUES = set(DEFAULT_CONFIDENCE_BY_SOURCE.keys())
RECEIPT_SKIP_WORDS = {
    "total",
    "subtotal",
    "tax",
    "visa",
    "mastercard",
    "amex",
    "discover",
    "debit",
    "credit",
    "cash",
    "change",
    "balance",
    "approval",
    "auth",
    "card",
    "cvm",
    "tender",
    "receipt",
    "savings",
    "specials",
    "since",
    "payment",
    "payments",
    "mperks",
    "number of items",
    "was",
    "now",
}

BRAND_AND_STORE_WORDS = {
    "aldi",
    "kroger",
    "walmart",
    "meijer",
    "target",
    "costco",
    "great",
    "value",
    "market",
    "pantry",
    "private",
    "selection",
    "good",
    "gather",
    "simply",
    "nature",
    "organic",
}

VARIANT_NORMALIZATION = {
    "diced tomatoes": "tomato",
    "canned tomatoes": "tomato",
    "crushed tomatoes": "tomato",
    "tomatoes": "tomato",
    "whole milk": "milk",
    "jasmine rice": "rice",
    "brown rice": "rice",
    "white rice": "rice",
    "eggs": "egg",
}

_ORDERED_VARIANTS = sorted(VARIANT_NORMALIZATION.items(), key=lambda item: len(item[0]), reverse=True)

NAME_CORRECTION_RULES = (
    {
        "pattern": re.compile(r"\bsalmo\b", re.IGNORECASE),
        "replacement": "salmon",
        "reason": "Receipt text may have clipped salmon.",
    },
)

SHELF_LIFE_RULES = (
    {
        "terms": ("chicken broth", "beef broth", "vegetable broth", "broth", "stock"),
        "storage_location": "fridge",
        "opened_days": 10,
        "fridge_days": 10,
        "freeze_by_days": 7,
        "freezer_days": 90,
    },
    {
        "terms": ("chicken breast", "chicken breasts", "raw chicken", "chicken"),
        "storage_location": "fridge",
        "fridge_days": 2,
        "freeze_by_days": 1,
        "freezer_days": 270,
    },
    {
        "terms": ("ground beef", "ground turkey", "ground pork", "ground meat"),
        "storage_location": "fridge",
        "fridge_days": 2,
        "freeze_by_days": 1,
        "freezer_days": 120,
    },
    {
        "terms": ("fish", "salmon", "salmo", "tilapia", "cod", "shrimp", "crab", "lobster", "seafood"),
        "storage_location": "fridge",
        "fridge_days": 1,
        "freeze_by_days": 1,
        "freezer_days": 90,
    },
    {
        "terms": ("beef", "pork", "steak", "roast", "meat"),
        "storage_location": "fridge",
        "fridge_days": 3,
        "freeze_by_days": 2,
        "freezer_days": 180,
    },
    {
        "terms": ("ham", "ham stk", "ham steak", "honey ham", "deli meat", "lunch meat"),
        "storage_location": "fridge",
        "fridge_days": 5,
        "freeze_by_days": 2,
        "freezer_days": 60,
    },
    {
        "terms": ("green onion", "green onions", "scallion", "scallions", "onion", "onions"),
        "storage_location": "fridge",
        "fridge_days": 7,
        "freeze_by_days": 5,
        "freezer_days": 90,
    },
    {
        "terms": ("lettuce", "spinach", "greens", "leafy greens", "herbs", "cilantro", "parsley"),
        "storage_location": "fridge",
        "fridge_days": 5,
    },
    {
        "terms": ("berries", "strawberries", "blueberries", "raspberries"),
        "storage_location": "fridge",
        "fridge_days": 4,
    },
    {
        "terms": ("vegetable", "vegetables", "broccoli", "pepper", "peppers", "zucchini", "mushroom", "mushrooms"),
        "storage_location": "fridge",
        "fridge_days": 7,
    },
    {
        "terms": ("milk", "cream", "half and half"),
        "storage_location": "fridge",
        "opened_days": 7,
        "fridge_days": 7,
    },
    {
        "terms": ("frozen pizza",),
        "storage_location": "freezer",
        "freezer_days": 180,
    },
    {
        "terms": ("jerky", "beef jerky", "meat stick", "meat sticks"),
        "storage_location": "pantry",
        "pantry_days": 180,
    },
    {
        "terms": ("baked bean", "baked beans", "canned bean", "canned beans", "beans"),
        "storage_location": "pantry",
        "pantry_days": 365,
    },
    {
        "terms": ("soda", "pop", "soft drink"),
        "storage_location": "pantry",
        "pantry_days": 180,
    },
)


def now_iso():
    return datetime.utcnow().replace(microsecond=0).isoformat() + "Z"


def today_iso():
    return datetime.utcnow().date().isoformat()


def pantry_inventory_path(user_id=None, guest_session_id=None):
    user_id = storage_service.safe_user_id(user_id)
    guest_session_id = storage_service.safe_user_id(guest_session_id)

    if user_id:
        return storage_service.user_data_root(user_id) / PANTRY_INVENTORY_FILENAME
    if guest_session_id:
        return storage_service.guest_data_root(guest_session_id) / PANTRY_INVENTORY_FILENAME
    return PANTRY_INVENTORY_FILE


def pantry_runtime_identity(user_id=None, guest_session_id=None):
    raw_user_id = str(user_id or "")
    raw_guest_id = str(guest_session_id or "")
    if raw_user_id:
        return {
            "workspace_id": raw_user_id,
            "workspace_type": "user",
            "subject_id": raw_user_id,
        }
    if raw_guest_id:
        return {
            "workspace_id": "guest:%s" % raw_guest_id,
            "workspace_type": "guest",
            "subject_id": raw_guest_id,
        }
    return {}


def pantry_new_artifact_write_kwargs(path_or_url):
    if durable_runtime.durable_backend_mode() == "json":
        return {}
    return {"new_artifact_paths": (path_or_url,)}


class InventoryConflict(ValueError):
    """A concurrent write invalidated a read/modify/write operation."""


class PantryInventory(dict):
    # Concurrency metadata stays out of the persisted document.
    revision = None


def inventory_revision(document):
    return hashlib.sha256(json.dumps(document, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def load_pantry_inventory(user_id=None, guest_session_id=None):
    inventory_path = pantry_inventory_path(user_id=user_id, guest_session_id=guest_session_id)
    def legacy_loader():
        if not inventory_path.exists():
            return {"items": []}
        try:
            return json.loads(inventory_path.read_text(encoding="utf-8-sig"))
        except Exception:
            return {"items": []}

    payload = durable_runtime.load_json_document(
        legacy_loader,
        domain="pantry",
        document_key="inventory",
        source_key="pantry_inventory",
        source_ref="pantry_inventory.json",
        **pantry_runtime_identity(user_id, guest_session_id),
    )

    if not isinstance(payload, dict):
        payload = {"items": []}

    inventory = PantryInventory({
        "items": [
            # Legacy records need the same ID between listing and confirming a change.
            normalize_pantry_item(item if item.get("id") else
                                  {**item, "id": "legacy-" + inventory_revision([index, item])[:32]})
            for index, item in enumerate(payload.get("items", []))
            if isinstance(item, dict)
        ],
        "storage_locations": normalize_pantry_storage_locations(
            payload.get("storage_locations"),
            include_defaults=True,
        ),
    })
    if "cleanup" in payload:
        inventory["cleanup"] = payload["cleanup"]
    if isinstance(payload.get("reconciliation"), dict):
        inventory["reconciliation"] = payload["reconciliation"]
    if isinstance(payload.get("restock_targets"), dict):
        inventory["restock_targets"] = payload["restock_targets"]
    inventory.revision = inventory_revision(payload)
    return inventory


def save_pantry_inventory(
    payload,
    user_id=None,
    guest_session_id=None,
    *,
    new_artifact_paths=(),
):
    inventory_path = pantry_inventory_path(user_id=user_id, guest_session_id=guest_session_id)
    normalized = {
        "items": [
            normalize_pantry_item(item)
            for item in payload.get("items", [])
            if isinstance(item, dict)
        ],
        "storage_locations": normalize_pantry_storage_locations(
            payload.get("storage_locations"),
            include_defaults=True,
        ),
    }
    if "restock_targets" in payload:
        normalized["restock_targets"] = payload["restock_targets"]
    if "cleanup" in payload:
        normalized["cleanup"] = payload["cleanup"]
    if "reconciliation" in payload:
        normalized["reconciliation"] = payload["reconciliation"]
    # Even slow image generation and reminder writes must not resurrect a
    # removed batch or overwrite its recovery record.
    with workspace_write_lock("pantry", lock_root=inventory_path.parent / ".locks", timeout_seconds=8):
        if isinstance(payload, PantryInventory):
            current = load_pantry_inventory(user_id, guest_session_id)
            if payload.revision != current.revision:
                raise InventoryConflict("The inventory changed. Refresh and review your selection.")
        result = _write_inventory(normalized, inventory_path, user_id, guest_session_id, new_artifact_paths)
        if not user_id and not guest_session_id:
            from .budget_push import spending_changed
            spending_changed()
        if isinstance(payload, PantryInventory):
            payload.revision = inventory_revision(normalized)
        return result


def _write_inventory(normalized, inventory_path, user_id, guest_session_id, new_artifact_paths):
    return durable_runtime.save_json_document(
        normalized,
        lambda value: durable_runtime.atomic_write_json(inventory_path, value),
        domain="pantry",
        document_key="inventory",
        source_key="pantry_inventory",
        source_ref="pantry_inventory.json",
        new_artifact_paths=new_artifact_paths,
        **pantry_runtime_identity(user_id, guest_session_id),
    )


def normalize_pantry_item(item):
    from .ingredient_assessments import PRODUCT_FIELDS
    # The barcode lookup and the shared component evaluator both consume
    # ingredients. Keep a supplied label with this batch, never with its name.
    label = item.get("ingredients") or item.get("ingredients_text") or item.get("ingredient_statement")
    timestamp = str(item.get("date_added") or now_iso())
    source = clean_source(item.get("source"))
    ingredient_name = str(item.get("ingredient_name") or item.get("product_name") or "").strip()
    product_name = str(item.get("product_name") or "").strip()
    category = str(item.get("category") or "").strip()
    normalized_name = normalize_ingredient_name(item.get("normalized_name") or ingredient_name)
    printed_type = item.get("expiration_date_type")
    opened_date = normalize_date_value(item.get("opened_date"))
    frozen_date = normalize_date_value(item.get("frozen_date"))
    storage_location = clean_storage_location(item.get("storage_location"))
    status = clean_pantry_status(item.get("status") or ("frozen" if frozen_date else ("opened" if opened_date else "available")))
    if frozen_date and not storage_location:
        storage_location = "freezer"

    return {
        "id": str(item.get("id") or uuid.uuid4().hex),
        "ingredient_name": ingredient_name,
        "normalized_name": normalized_name,
        "product_name": product_name,
        **({"ingredients": label} if label and isinstance(label, (str, list)) else {}),
        "store": str(item.get("store") or "").strip(),
        "quantity": parse_quantity(item.get("quantity"), default=1),
        "unit": str(item.get("unit") or "").strip(),
        "category": category,
        **({"section_automatic": True} if item.get("section_automatic") or not (
            item.get("store_section") or item.get("store_type") or category) else {}),
        "store_section": clean_pantry_store_section(
            item.get("store_section") or item.get("store_type") or category,
            fallback_text=" ".join(part for part in (ingredient_name, product_name, category) if part),
        ),
        "source": source,
        "confidence": clamp_confidence(item.get("confidence"), DEFAULT_CONFIDENCE_BY_SOURCE[source]),
        "date_added": timestamp,
        "last_updated": str(item.get("last_updated") or timestamp),
        "notes": str(item.get("notes") or "").strip(),
        "purchased_date": normalize_date_value(item.get("purchased_date")),
        "opened_date": opened_date,
        "expiration_date": normalize_date_value(item.get("expiration_date")),
        **({"expiration_date_type": printed_type} if item.get("expiration_date") and
           printed_type in ("use_by", "best_by", "expires") else {}),
        "freeze_by_date": normalize_date_value(item.get("freeze_by_date")),
        "frozen_date": frozen_date,
        "storage_location": storage_location,
        "status": status,
        "reminder_enabled": clean_bool(item.get("reminder_enabled"), default=True),
        "reminder_offsets_days": normalize_reminder_offsets(item.get("reminder_offsets_days")),
        "reminder_dismissed_until": normalize_date_value(item.get("reminder_dismissed_until")),
        "last_reminded_at": str(item.get("last_reminded_at") or "").strip(),
        "last_reminder_key": str(item.get("last_reminder_key") or "").strip(),
        "image_url": str(item.get("image_url") or item.get("pantry_image_url") or "").strip(),
        "image_generated_at": str(
            item.get("image_generated_at")
            or item.get("pantry_image_generated_at")
            or ""
        ).strip(),
        "source_receipt_id": str(item.get("source_receipt_id") or item.get("receipt_id") or "").strip(),
        "source_receipt_line": str(item.get("source_receipt_line") or item.get("receipt_raw_line") or "").strip(),
        **{key: item[key] for key in (*PRODUCT_FIELDS, "brand", "batch_id", "purchase_price",
                                      "master_ingredient_id", "ingredient_id", "package_size", "package_unit",
                                      "receipt_line_key", "purchase_event", "history_origin", "stock_fraction", "sku",
                                      "purchase_quantity", "purchase_unit", "currency") if key in item},
    }


def pantry_store_sections_for_view():
    return list(STORE_SECTION_ORDER.keys())


def clean_source(source):
    source = str(source or "manual").strip().lower()
    return source if source in SOURCE_VALUES else "manual"


def clean_storage_location(value):
    value = str(value or "").strip().lower()
    aliases = {
        "refrigerator": "fridge",
        "refrigerated": "fridge",
        "freezer-safe": "freezer",
        "cupboard": "pantry",
        "shelf": "pantry",
    }
    value = aliases.get(value, value)
    if value in PANTRY_STORAGE_LOCATION_VALUES:
        return value

    value = re.sub(r"['’]", "", value)
    value = re.sub(r"[^a-z0-9]+", "-", value).strip("-")
    return value[:40].strip("-")


def storage_location_label(value):
    cleaned = clean_storage_location(value)
    if cleaned in PANTRY_STORAGE_LOCATION_LABELS:
        return PANTRY_STORAGE_LOCATION_LABELS[cleaned]
    if cleaned:
        return " ".join(part.capitalize() for part in re.split(r"[-_]+", cleaned) if part)
    return "Review"


def normalize_pantry_storage_locations(values, include_defaults=True):
    raw_values = []
    if include_defaults:
        raw_values.extend(DEFAULT_PANTRY_STORAGE_LOCATIONS)

    if isinstance(values, str):
        raw_values.extend(re.split(r"[\n,;]+", values))
    elif isinstance(values, (list, tuple, set)):
        for value in values:
            if isinstance(value, dict):
                raw_values.append(value.get("value") or value.get("location") or value.get("label"))
            else:
                raw_values.append(value)
    elif values:
        raw_values.append(values)

    locations = []
    for value in raw_values:
        location = clean_storage_location(value)
        if not location or location == "unknown" or location in locations:
            continue
        locations.append(location)

    return locations


def pantry_storage_locations(user_id=None, guest_session_id=None, include_item_locations=True, *, inventory=None):
    payload = inventory if inventory is not None else load_pantry_inventory(user_id=user_id, guest_session_id=guest_session_id)
    locations = normalize_pantry_storage_locations(
        payload.get("storage_locations"),
        include_defaults=True,
    )

    if include_item_locations:
        for item in payload.get("items", []):
            location = clean_storage_location(item.get("storage_location"))
            if location and location != "unknown" and location not in locations:
                locations.append(location)

    return locations


def pantry_storage_location_options_for_view(user_id=None, guest_session_id=None, *, inventory=None):
    default_locations = set(DEFAULT_PANTRY_STORAGE_LOCATIONS)
    return [
        {
            "value": location,
            "label": storage_location_label(location),
            "removable": location not in default_locations,
        }
        for location in pantry_storage_locations(
            inventory=inventory, user_id=user_id,
            guest_session_id=guest_session_id,
        )
    ]


def add_pantry_storage_location(location, user_id=None, guest_session_id=None):
    cleaned = clean_storage_location(location)
    if not cleaned or cleaned == "unknown":
        return {"ok": False, "error": "Enter a storage location."}

    payload = load_pantry_inventory(user_id=user_id, guest_session_id=guest_session_id)
    locations = normalize_pantry_storage_locations(
        payload.get("storage_locations"),
        include_defaults=True,
    )

    if cleaned in locations:
        return {
            "ok": True,
            "created": False,
            "location": cleaned,
            "label": storage_location_label(cleaned),
        }

    locations.append(cleaned)
    payload["storage_locations"] = locations
    save_pantry_inventory(payload, user_id=user_id, guest_session_id=guest_session_id)

    return {
        "ok": True,
        "created": True,
        "location": cleaned,
        "label": storage_location_label(cleaned),
    }


def remove_pantry_storage_locations(locations, user_id=None, guest_session_id=None):
    selected_locations = normalize_pantry_storage_locations(
        locations,
        include_defaults=False,
    )
    if not selected_locations:
        return {"ok": False, "error": "Select at least one pantry location to remove."}

    default_locations = set(DEFAULT_PANTRY_STORAGE_LOCATIONS)
    removable_locations = [
        location for location in selected_locations
        if location not in default_locations
    ]
    if not removable_locations:
        return {"ok": False, "error": "Default pantry locations stay available."}

    payload = load_pantry_inventory(user_id=user_id, guest_session_id=guest_session_id)
    current_locations = normalize_pantry_storage_locations(
        payload.get("storage_locations"),
        include_defaults=True,
    )
    removable_set = set(removable_locations)
    next_locations = [
        location for location in current_locations
        if location not in removable_set
    ]
    removed_locations = [
        location for location in current_locations
        if location in removable_set
    ]

    if not removed_locations:
        return {"ok": False, "error": "No matching pantry locations were found."}

    payload["storage_locations"] = next_locations
    save_pantry_inventory(payload, user_id=user_id, guest_session_id=guest_session_id)

    return {
        "ok": True,
        "deleted_count": len(removed_locations),
        "locations": removed_locations,
        "labels": [storage_location_label(location) for location in removed_locations],
    }


def rename_pantry_storage_location(old_location, new_location, user_id=None, guest_session_id=None):
    old_cleaned = clean_storage_location(old_location)
    new_cleaned = clean_storage_location(new_location)

    if not old_cleaned or old_cleaned == "unknown":
        return {"ok": False, "error": "Choose a pantry location to edit."}
    if not new_cleaned or new_cleaned == "unknown":
        return {"ok": False, "error": "Enter a pantry location name."}

    default_locations = set(DEFAULT_PANTRY_STORAGE_LOCATIONS)
    if old_cleaned in default_locations:
        return {"ok": False, "error": "Default pantry locations cannot be renamed."}

    payload = load_pantry_inventory(user_id=user_id, guest_session_id=guest_session_id)
    current_locations = normalize_pantry_storage_locations(
        payload.get("storage_locations"),
        include_defaults=True,
    )
    item_locations = [
        clean_storage_location(item.get("storage_location"))
        for item in payload.get("items", [])
        if isinstance(item, dict)
    ]

    if old_cleaned not in current_locations and old_cleaned not in item_locations:
        return {"ok": False, "error": "No matching pantry location was found."}

    if old_cleaned == new_cleaned:
        return {
            "ok": True,
            "changed": False,
            "location": new_cleaned,
            "label": storage_location_label(new_cleaned),
        }

    next_locations = [
        location for location in current_locations
        if location != old_cleaned
    ]
    if new_cleaned not in next_locations:
        next_locations.append(new_cleaned)

    for item in payload.get("items", []):
        if isinstance(item, dict) and clean_storage_location(item.get("storage_location")) == old_cleaned:
            item["storage_location"] = new_cleaned

    payload["storage_locations"] = next_locations
    save_pantry_inventory(payload, user_id=user_id, guest_session_id=guest_session_id)

    return {
        "ok": True,
        "changed": True,
        "old_location": old_cleaned,
        "location": new_cleaned,
        "label": storage_location_label(new_cleaned),
        "merged": new_cleaned in current_locations,
    }


def clean_pantry_store_section(value, fallback_text=""):
    section = re.sub(r"\s+", " ", str(value or "").strip().upper())
    if section in STORE_SECTION_ORDER:
        return section

    normalized_fallback = re.sub(r"\s+", " ", str(fallback_text or "").strip().lower())
    from .recipe_master_data_service import ingredient_product_section
    if ingredient_product_section(normalized_fallback)[0]:
        return classify_store_section(normalized_fallback)
    for keyword, keyword_section in PANTRY_STORE_SECTION_KEYWORDS:
        if re.search(rf"\b{re.escape(keyword)}s?\b", normalized_fallback):
            return keyword_section

    inferred = classify_store_section(fallback_text)
    return inferred if inferred in STORE_SECTION_ORDER else "MISC"


def pantry_store_section_sort_key(item):
    item = item or {}
    section = clean_pantry_store_section(
        item.get("store_section") or item.get("category"),
        fallback_text=" ".join(
            str(item.get(field) or "").strip()
            for field in ("ingredient_name", "product_name", "category")
        ),
    )
    name = str(item.get("ingredient_name") or item.get("product_name") or "").lower()
    return (STORE_SECTION_ORDER.get(section, STORE_SECTION_ORDER["MISC"]), name)


def clean_pantry_status(value):
    value = str(value or "").strip().lower()
    aliases = {
        "open": "opened",
        "done": "used",
        "finished": "used",
        "gone": "used",
    }
    value = aliases.get(value, value)
    return value if value in PANTRY_STATUS_VALUES else "available"


def clean_bool(value, default=False):
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on", "enabled"}:
        return True
    if text in {"0", "false", "no", "off", "disabled"}:
        return False
    return default


def normalize_reminder_offsets(value):
    if value is None or value == "":
        return list(DEFAULT_REMINDER_OFFSETS_DAYS)

    raw_values = value
    if isinstance(value, str):
        raw_values = re.split(r"[,;\s]+", value.strip())
    elif not isinstance(value, (list, tuple, set)):
        raw_values = [value]

    offsets = []
    for raw in raw_values:
        try:
            offset = int(raw)
        except (TypeError, ValueError):
            continue
        if 0 <= offset <= 30 and offset not in offsets:
            offsets.append(offset)

    return sorted(offsets) if offsets else list(DEFAULT_REMINDER_OFFSETS_DAYS)


def normalize_date_value(value):
    # Stored inventory dates are normally empty or already ISO dates.
    if not value:
        return ""
    if isinstance(value, str) and len(value) == 10:
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            pass
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()

    text = str(value or "").strip()
    if not text:
        return ""

    for parser in (
        lambda raw: datetime.fromisoformat(raw.replace("Z", "")).date(),
        lambda raw: datetime.strptime(raw, "%Y-%m-%d").date(),
        lambda raw: datetime.strptime(raw, "%m/%d/%Y").date(),
        lambda raw: datetime.strptime(raw, "%m/%d/%y").date(),
    ):
        try:
            return parser(text).isoformat()
        except (TypeError, ValueError):
            continue

    return ""


def parse_date_value(value):
    if type(value) is date:
        return value
    if isinstance(value, str) and len(value) == 10:
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    normalized = normalize_date_value(value)
    if not normalized:
        return None
    try:
        return date.fromisoformat(normalized)
    except ValueError:
        return None


def date_plus_days(value, days):
    parsed = parse_date_value(value)
    if not parsed:
        return ""
    return (parsed + timedelta(days=int(days or 0))).isoformat()


def parse_quantity(value, default=1):
    try:
        quantity = float(value)
    except (TypeError, ValueError):
        return default

    if quantity.is_integer():
        return int(quantity)

    return quantity


def clamp_confidence(value, default=0.0):
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        confidence = default

    return max(0.0, min(1.0, round(confidence, 2)))


def normalize_ingredient_name(name):
    text = str(name or "").lower().strip()
    text = re.sub(r"[$]\d+(?:\.\d{2})?", " ", text)
    text = re.sub(r"\b\d+(?:\.\d+)?\s*(?:x|ct|count|oz|lb|lbs|g|kg|ml|l|pk|pkg)?\b", " ", text)
    text = re.sub(r"[^a-z\s]", " ", text)
    text = " ".join(text.split())

    for phrase, replacement in _ORDERED_VARIANTS:
        if phrase in text:
            return replacement

    words = [word for word in text.split() if word not in BRAND_AND_STORE_WORDS]
    text = " ".join(words).strip()

    if text.endswith("ies") and len(text) > 4:
        text = f"{text[:-3]}y"
    elif text.endswith("es") and len(text) > 3:
        text = text[:-2]
    elif text.endswith("s") and len(text) > 3:
        text = text[:-1]

    return text


def display_pantry_name(name):
    text = " ".join(str(name or "").split())
    return text.title() if text else ""


def pantry_name_suggestion(source_name, fallback_name=""):
    original_name = " ".join(str(source_name or fallback_name or "").split())
    if not original_name:
        return {}

    proposed_name = original_name
    applied_reason = ""
    for rule in NAME_CORRECTION_RULES:
        corrected = rule["pattern"].sub(rule["replacement"], proposed_name)
        if corrected != proposed_name and not applied_reason:
            applied_reason = rule.get("reason", "")
        proposed_name = corrected

    proposed_name = display_pantry_name(proposed_name)
    original_display = display_pantry_name(original_name)

    if not proposed_name or proposed_name.lower() == original_display.lower():
        return {}

    return {
        "original_name": original_display or original_name,
        "suggested_name": proposed_name,
        "suggested_normalized_name": normalize_ingredient_name(proposed_name),
        "reason": applied_reason or "Name appears to be a receipt/OCR shorthand.",
        "confidence": 0.9,
    }


def attach_pantry_name_suggestion(item):
    item = item if isinstance(item, dict) else {}
    suggestion = pantry_name_suggestion(
        item.get("product_name"),
        item.get("ingredient_name") or item.get("normalized_name"),
    )
    item["name_suggestion"] = suggestion
    item["suggested_product_name"] = suggestion.get("suggested_name", "")
    item["suggested_normalized_name"] = suggestion.get("suggested_normalized_name", "")
    item["name_suggestion_reason"] = suggestion.get("reason", "")
    return item


def pantry_lifecycle_rule_for_item(item):
    search_text = " ".join(
        str(item.get(key) or "")
        for key in ("ingredient_name", "product_name", "normalized_name", "category", "notes")
    ).lower()
    normalized_name = normalize_ingredient_name(item.get("normalized_name") or item.get("ingredient_name"))
    candidates = f"{search_text} {normalized_name}".strip()

    for rule in SHELF_LIFE_RULES:
        for term in rule.get("terms", ()):
            if term in candidates:
                return rule

    return {}


def apply_lifecycle_suggestions(item, reference_date=None, overwrite=False):
    suggested = normalize_pantry_item(item)
    rule = pantry_lifecycle_rule_for_item(suggested)

    if not rule:
        return suggested

    if not suggested.get("storage_location"):
        suggested["storage_location"] = rule.get("storage_location", "")

    base_date = (
        suggested.get("opened_date")
        or suggested.get("purchased_date")
        or normalize_date_value(reference_date)
    )

    if not base_date:
        return suggested

    if suggested.get("storage_location") == "freezer":
        suggested["status"] = "frozen"
        freezer_days = rule.get("freezer_days")
        if freezer_days is not None and (overwrite or not suggested.get("expiration_date")):
            suggested["expiration_date"] = date_plus_days(base_date, freezer_days)
        return suggested

    is_opened = suggested.get("status") == "opened" or bool(suggested.get("opened_date"))
    expiration_days = rule.get("opened_days") if is_opened else None
    if expiration_days is None and suggested.get("storage_location") in {"fridge", ""}:
        expiration_days = rule.get("fridge_days")
    if expiration_days is None and suggested.get("storage_location") == "pantry":
        expiration_days = rule.get("pantry_days")

    if expiration_days is not None and (overwrite or not suggested.get("expiration_date")):
        suggested["expiration_date"] = date_plus_days(base_date, expiration_days)

    freeze_by_days = rule.get("freeze_by_days")
    if freeze_by_days is not None and suggested.get("status") != "frozen" and (overwrite or not suggested.get("freeze_by_date")):
        suggested["freeze_by_date"] = date_plus_days(base_date, freeze_by_days)

    return suggested


def prepare_pantry_item_for_add(item, reference_date=None):
    reference = normalize_date_value(reference_date) or today_iso()
    prepared = dict(item or {})
    if not any(prepared.get(field) for field in ("purchased_date", "opened_date", "expiration_date", "freeze_by_date")):
        prepared["purchased_date"] = reference
    if prepared.get("opened_date") and not prepared.get("status"):
        prepared["status"] = "opened"
    suggested = apply_lifecycle_suggestions(prepared, reference_date=reference)
    # Skipping a package date is explicit. Don't turn a shelf-life estimate into a printed date.
    if prepared.get("skip_expiration_estimate") and not prepared.get("expiration_date"):
        suggested["expiration_date"] = ""
    return suggested


def add_or_increment_pantry_item(item, user_id=None, guest_session_id=None, reference_date=None, merge_existing=True):
    payload = load_pantry_inventory(user_id=user_id, guest_session_id=guest_session_id)
    result = stage_pantry_item(payload, item, reference_date=reference_date, merge_existing=merge_existing)
    if not result.get("already_recorded"):
        save_pantry_inventory(payload, user_id=user_id, guest_session_id=guest_session_id)
    return result


def stage_pantry_item(payload, item, *, reference_date=None, merge_existing=True):
    """Stage a change so all selected lines of one receipt can be saved atomically."""
    receipt_line = item.get("receipt_line_key")
    if receipt_line:
        receipts = payload.setdefault("reconciliation", {}).setdefault("receipts", {})
        if receipt_line in receipts:
            original = next((i for i in payload["items"] if i.get("receipt_line_key") == receipt_line), item)
            return {"item": original, "created": False, "already_recorded": True}
        receipts[receipt_line] = "imported"
    incoming = normalize_pantry_item({
        **prepare_pantry_item_for_add(item, reference_date=reference_date),
        "normalized_name": normalize_ingredient_name(
            item.get("normalized_name")
            or item.get("ingredient_name")
            or item.get("product_name")
        ),
    })
    timestamp = now_iso()

    if merge_existing:
        from .ingredient_assessments import product_fields
        for existing in payload["items"]:
            if existing.get("normalized_name") == incoming["normalized_name"]:
                if separate_pantry_batch(existing) or separate_pantry_batch(incoming):
                    continue
                # A generic batch cannot acquire the other product's evidence or identifiers.
                if (product_fields(existing) != product_fields(incoming)
                        or existing.get("ingredients") != incoming.get("ingredients")):
                    continue
                if any(
                    str(existing.get(k) or "").strip().casefold() != str(incoming.get(k) or "").strip().casefold()
                    for k in ("brand", "product_name")
                ):
                    continue
                if any(existing.get(k) and item.get(k) and existing[k] != incoming[k]
                       for k in ("purchased_date", "expiration_date")):
                    continue
                # New purchases must not inherit an old batch's expired or used status.
                if (existing.get("status") == "used"
                        or pantry_item_lifecycle_status(existing, reference_date)["urgency"] == "expired"):
                    continue
                location = clean_storage_location(item.get("storage_location"))
                if location and existing.get("storage_location") not in ("", location):
                    continue
                if incoming["unit"] and existing["unit"] and incoming["unit"].lower() != existing["unit"].lower():
                    continue
                existing["quantity"] = parse_quantity(existing.get("quantity"), default=0) + parse_quantity(
                    incoming.get("quantity"),
                    default=1,
                )
                if incoming["source"] == "shopping_list":
                    if not existing.get("source_receipt_id"):
                        existing["source"] = "shopping_list"
                    existing["last_updated"] = timestamp
                    existing["storage_location"] = existing["storage_location"] or incoming["storage_location"]
                    return {"item": existing, "created": False}
                if incoming.get("product_name"):
                    existing["product_name"] = incoming["product_name"]
                if incoming.get("store"):
                    existing["store"] = incoming["store"]
                if incoming.get("unit"):
                    existing["unit"] = incoming["unit"]
                if incoming.get("category"):
                    existing["category"] = incoming["category"]
                if incoming.get("store_section"):
                    existing["store_section"] = incoming["store_section"]
                if not existing.get("source_receipt_id"):
                    existing["source"] = incoming["source"]
                existing["confidence"] = max(existing.get("confidence", 0.0), incoming["confidence"])
                existing["last_updated"] = timestamp
                existing["notes"] = incoming.get("notes") or existing.get("notes", "")
                for field in PANTRY_DATE_FIELDS:
                    if incoming.get(field) and not existing.get(field):
                        existing[field] = incoming[field]
                for field in ["storage_location", "status"]:
                    if incoming.get(field) and not existing.get(field):
                        existing[field] = incoming[field]
                if incoming.get("reminder_offsets_days") and not existing.get("reminder_offsets_days"):
                    existing["reminder_offsets_days"] = incoming["reminder_offsets_days"]
                for field in ["image_url", "image_generated_at"]:
                    if incoming.get(field) and not existing.get(field):
                        existing[field] = incoming[field]
                for field in ["source_receipt_id", "source_receipt_line"]:
                    if incoming.get(field):
                        existing[field] = incoming[field]
                return {"item": existing, "created": False}

    if receipt_line and incoming.get("source_receipt_id"):
        from .purchase_history import receipt_snapshot
        payload["reconciliation"].setdefault("receipt_lines", {})[receipt_line] = receipt_snapshot(incoming)
    incoming["date_added"] = timestamp
    incoming["last_updated"] = timestamp
    payload["items"].append(incoming)
    return {"item": incoming, "created": True}


def separate_pantry_batch(item):
    return bool(item.get("batch_id") or item.get("source_receipt_id") or item.get("purchase_price") is not None)


def update_pantry_item(item_id, updates, user_id=None, guest_session_id=None, suggest_dates=False, *, expected_revision=None):
    payload = load_pantry_inventory(user_id=user_id, guest_session_id=guest_session_id)
    if expected_revision and payload.revision != expected_revision:
        raise InventoryConflict("Your pantry changed. Refresh before editing this item.")

    for item in payload["items"]:
        if item.get("id") != item_id:
            continue

        if "ingredient_name" in updates:
            ingredient_name = str(updates.get("ingredient_name") or "").strip()
            if not ingredient_name:
                return {"ok": False, "error": "Ingredient name is required."}
            item["ingredient_name"] = ingredient_name
            item["normalized_name"] = normalize_ingredient_name(ingredient_name)

        if "product_name" in updates:
            item["product_name"] = str(updates.get("product_name") or "").strip()

        for field in ["quantity", "unit", "category", "notes"]:
            if field in updates:
                item[field] = parse_quantity(updates[field]) if field == "quantity" else str(updates[field] or "").strip()

        if "store_section" in updates:
            item.pop("section_automatic", None)
            item["store_section"] = clean_pantry_store_section(
                updates.get("store_section"),
                fallback_text=" ".join(
                    part for part in (
                        item.get("ingredient_name"),
                        item.get("product_name"),
                        item.get("category"),
                    )
                    if part
                ),
            )

        for field in PANTRY_DATE_FIELDS:
            if field in updates:
                item[field] = normalize_date_value(updates[field])

        if "storage_location" in updates:
            item["storage_location"] = clean_storage_location(updates.get("storage_location"))
        if "status" in updates:
            item["status"] = clean_pantry_status(updates.get("status"))
        if item.get("opened_date") and item.get("status") == "available":
            item["status"] = "opened"
        if item.get("status") == "frozen":
            item["storage_location"] = "freezer"
        if "reminder_enabled" in updates:
            item["reminder_enabled"] = clean_bool(updates.get("reminder_enabled"), default=True)
        if "reminder_offsets_days" in updates:
            item["reminder_offsets_days"] = normalize_reminder_offsets(updates.get("reminder_offsets_days"))
        for field in ["image_url", "image_generated_at"]:
            if field in updates:
                item[field] = str(updates.get(field) or "").strip()
        if suggest_dates:
            item.update(apply_lifecycle_suggestions(item))

        item["last_updated"] = now_iso()
        save_pantry_inventory(
            payload,
            user_id=user_id,
            guest_session_id=guest_session_id,
        )
        if expected_revision:
            ordered = sorted(payload["items"], key=pantry_store_section_sort_key)
            return {"ok": True, "item": item, "revision": payload.revision,
                    "position": ordered.index(item), "inventory": payload,
                    "locations": pantry_storage_location_options_for_view(inventory=payload)}
        return {"ok": True, "item": item}

    return {"ok": False, "error": "Pantry item was not found."}


def update_pantry_item_lifecycle_action(item_id, action, user_id=None, guest_session_id=None, reference_date=None):
    action = str(action or "").strip().lower()
    today = normalize_date_value(reference_date) or today_iso()

    if action == "mark_used":
        from PushShoppingList.services.pantry_cleanup import remove_legacy
        return remove_legacy([item_id], "used", user_id, guest_session_id)

    if action == "mark_opened":
        return update_pantry_item(
            item_id,
            {
                "status": "opened",
                "opened_date": today,
                "storage_location": "fridge",
                "reminder_dismissed_until": "",
            },
            user_id=user_id,
            guest_session_id=guest_session_id,
            suggest_dates=True,
        )
    if action == "mark_frozen":
        return update_pantry_item(
            item_id,
            {
                "status": "frozen",
                "frozen_date": today,
                "storage_location": "freezer",
                "reminder_dismissed_until": "",
            },
            user_id=user_id,
            guest_session_id=guest_session_id,
        )
    if action == "dismiss_today":
        return update_pantry_item(
            item_id,
            {"reminder_dismissed_until": today},
            user_id=user_id,
            guest_session_id=guest_session_id,
        )

    return {"ok": False, "error": "Unsupported pantry action."}


def _selected_pantry_items(items, selected_ids):
    """Each requested ID must match exactly one current inventory item."""
    matches = [item for item in items if item["id"] in selected_ids]
    if len(matches) != len(selected_ids) or {item["id"] for item in matches} != selected_ids:
        return []
    return matches


def move_pantry_items(item_ids, location, *, revision=None):
    """Validate the whole selection before persisting one location change."""
    selected = set(item_ids)
    location = clean_storage_location(location)
    if not selected or location not in pantry_storage_locations():
        return {"ok": False, "error": "Select items and a valid location."}
    payload = load_pantry_inventory()
    if revision is not None and revision != payload.revision:
        raise InventoryConflict("Inventory changed. Refresh your selection.")
    moving = _selected_pantry_items(payload["items"], selected)
    if not moving:
        return {"ok": False, "error": "The inventory changed. Refresh your selection."}
    if location != "freezer" and any(item["status"] == "frozen" for item in moving):
        return {"ok": False, "error": "Update frozen items individually before moving them out of the freezer."}
    for item in moving:
        item.update(storage_location=location, last_updated=now_iso())
    save_pantry_inventory(payload)
    return {"ok": True, "count": len(moving)}


def delete_pantry_items(item_ids, user_id=None, guest_session_id=None):
    selected_ids = {str(item_id or "").strip() for item_id in item_ids or []}
    selected_ids.discard("")

    if not selected_ids:
        return {
            "ok": False,
            "deleted_count": 0,
            "requested_count": 0,
            "error": "No pantry items were selected.",
        }

    from PushShoppingList.services.pantry_cleanup import remove_legacy
    return remove_legacy(selected_ids, "correction", user_id, guest_session_id)


def delete_pantry_item(item_id, user_id=None, guest_session_id=None):
    return delete_pantry_items([item_id], user_id=user_id, guest_session_id=guest_session_id)


def pantry_image_upload_extension(filename, mime_type=""):
    suffix = Path(str(filename or "")).suffix.lower()
    if suffix in PANTRY_IMAGE_EXTENSIONS:
        return suffix

    guessed = mimetypes.guess_extension(str(mime_type or "").split(";", 1)[0].strip().lower())
    if guessed == ".jpe":
        guessed = ".jpg"

    return guessed if guessed in PANTRY_IMAGE_EXTENSIONS else ""


def pantry_image_file_key(item):
    item = item if isinstance(item, dict) else {}
    raw_key = (
        item.get("normalized_name")
        or item.get("ingredient_name")
        or item.get("product_name")
        or item.get("id")
        or "pantry_item"
    )
    key = secure_filename(str(raw_key).strip().lower().replace(" ", "_"))
    return (key or "pantry_item")[:80]


def save_pantry_image_file(item, image_source, extension=".png"):
    PANTRY_IMAGE_FOLDER.mkdir(parents=True, exist_ok=True)
    extension = extension if extension in PANTRY_IMAGE_EXTENSIONS else ".png"
    filename = f"{pantry_image_file_key(item)}_{uuid.uuid4().hex[:12]}{extension}"
    image_path = PANTRY_IMAGE_FOLDER / filename

    if isinstance(image_source, (bytes, bytearray)):
        image_path.write_bytes(bytes(image_source))
    else:
        image_source.save(image_path)

    ensure_webp_variants(image_path)
    return f"{PANTRY_IMAGE_URL_PREFIX}/{filename}"


def recovered_pantry_item_image_url(item):
    if not item or item.get("image_url"):
        return ""

    image_key = pantry_image_file_key(item)
    if not image_key or not PANTRY_IMAGE_FOLDER.is_dir():
        return ""

    try:
        candidates = [
            path
            for path in PANTRY_IMAGE_FOLDER.glob(f"{image_key}_*")
            if path.is_file()
            and "__" not in path.stem
            and path.suffix.lower() in PANTRY_IMAGE_EXTENSIONS
        ]
    except OSError:
        return ""

    if not candidates:
        return ""

    latest = max(candidates, key=lambda path: path.stat().st_mtime)
    return f"{PANTRY_IMAGE_URL_PREFIX}/{latest.name}"


def find_pantry_item(payload, item_id):
    item_id = str(item_id or "").strip()
    if not item_id:
        return -1, None

    for index, item in enumerate(payload.get("items", [])):
        if item.get("id") == item_id:
            return index, item

    return -1, None


def save_pantry_item_image_upload(item_id, uploaded_file, user_id=None, guest_session_id=None):
    payload = load_pantry_inventory(user_id=user_id, guest_session_id=guest_session_id)
    item_index, item = find_pantry_item(payload, item_id)

    if item is None:
        return {"ok": False, "error": "Pantry item was not found."}

    if not uploaded_file or not uploaded_file.filename:
        return {"ok": False, "error": "No image was selected."}

    mime_type = str(
        uploaded_file.mimetype
        or mimetypes.guess_type(uploaded_file.filename or "")[0]
        or ""
    ).split(";", 1)[0].strip().lower()
    guessed_mime_type = str(mimetypes.guess_type(uploaded_file.filename or "")[0] or "").lower()
    if not mime_type.startswith("image/") and guessed_mime_type.startswith("image/"):
        mime_type = guessed_mime_type

    extension = pantry_image_upload_extension(uploaded_file.filename, mime_type)
    if not extension or (mime_type and not mime_type.startswith("image/")):
        return {"ok": False, "error": "Choose a PNG, JPG, WebP, GIF, BMP, or AVIF image."}

    image_url = save_pantry_image_file(item, uploaded_file, extension=extension)
    generated_at = now_iso()
    item["image_url"] = image_url
    item["image_generated_at"] = generated_at
    item["last_updated"] = generated_at
    payload["items"][item_index] = item
    try:
        save_pantry_inventory(
            payload,
            user_id=user_id,
            guest_session_id=guest_session_id,
            **pantry_new_artifact_write_kwargs(image_url),
        )
    except Exception:
        from PushShoppingList.services.artifact_ownership_service import (
            remove_new_local_artifact_family,
        )

        remove_new_local_artifact_family(image_url)
        raise

    return pantry_item_image_response(item, image_url, generated_at)


def generate_pantry_item_image(item_id, user_id=None, guest_session_id=None):
    payload = load_pantry_inventory(user_id=user_id, guest_session_id=guest_session_id)
    item_index, item = find_pantry_item(payload, item_id)

    if item is None:
        return {"ok": False, "error": "Pantry item was not found."}

    if not os.getenv("OPENAI_API_KEY"):
        return {"ok": False, "error": "Image generation is not set up yet."}

    item_name = str(item.get("ingredient_name") or item.get("product_name") or "").strip()
    if not item_name:
        return {"ok": False, "error": "Add an item name before generating an image."}

    prompt = build_pantry_item_image_prompt(item)

    try:
        image_bytes = request_pantry_item_image_bytes(prompt)
    except TimeoutError:
        return {"ok": False, "error": "Image generation timed out. Please try again."}
    except Exception as exc:
        return {"ok": False, "error": provider_error(exc)[0]}

    if not image_bytes:
        return {"ok": False, "error": "Image generation did not return an image. Please try again."}

    image_url = save_pantry_image_file(item, image_bytes, extension=".png")
    generated_at = now_iso()
    item["image_url"] = image_url
    item["image_generated_at"] = generated_at
    item["last_updated"] = generated_at
    payload["items"][item_index] = item
    try:
        save_pantry_inventory(
            payload,
            user_id=user_id,
            guest_session_id=guest_session_id,
            **pantry_new_artifact_write_kwargs(image_url),
        )
    except Exception:
        from PushShoppingList.services.artifact_ownership_service import (
            remove_new_local_artifact_family,
        )

        remove_new_local_artifact_family(image_url)
        raise

    return pantry_item_image_response(item, image_url, generated_at)


def apply_pantry_item_name_suggestion(item_id, suggested_name="", user_id=None, guest_session_id=None):
    payload = load_pantry_inventory(user_id=user_id, guest_session_id=guest_session_id)
    item_index, item = find_pantry_item(payload, item_id)

    if item is None:
        return {"ok": False, "error": "Pantry item was not found."}

    suggestion = pantry_name_suggestion(
        item.get("product_name"),
        item.get("ingredient_name") or item.get("normalized_name"),
    )
    proposed_name = display_pantry_name(suggested_name or suggestion.get("suggested_name"))
    if not proposed_name:
        return {"ok": False, "error": "No name suggestion is available for this pantry item."}

    item["ingredient_name"] = proposed_name
    item["product_name"] = proposed_name
    item["normalized_name"] = normalize_ingredient_name(proposed_name)
    item["last_updated"] = now_iso()
    payload["items"][item_index] = item
    save_pantry_inventory(payload, user_id=user_id, guest_session_id=guest_session_id)

    return {
        "ok": True,
        "item_id": item.get("id"),
        "ingredient_name": item.get("ingredient_name", ""),
        "product_name": item.get("product_name", ""),
        "normalized_name": item.get("normalized_name", ""),
    }


def pantry_item_image_response(item, image_url, generated_at):
    return {
        "ok": True,
        "item_id": item.get("id"),
        "ingredient_name": item.get("ingredient_name", ""),
        "product_name": item.get("product_name", ""),
        "image_url": image_url,
        "pantry_image_url": image_url,
        "image_generated_at": generated_at,
        "pantry_image_generated_at": generated_at,
    }


def build_pantry_item_image_prompt(item):
    item = item if isinstance(item, dict) else {}
    ingredient_name = str(item.get("ingredient_name") or "").strip()
    product_name = str(item.get("product_name") or "").strip()
    category = str(item.get("category") or "").strip()
    storage = storage_location_label(item.get("storage_location"))
    notes = str(item.get("notes") or "").strip()

    return f"""Generate a realistic grocery inventory image for one pantry item.

Ingredient:
{ingredient_name or "Not specified"}

Product:
{product_name or "Not specified"}

Category:
{category or "Not specified"}

Storage location:
{storage or "Not specified"}

Notes:
{notes or "Not specified"}

Visual requirements:
- Show one clear, appetizing food or grocery item matching the ingredient
- Use realistic food photography with bright natural kitchen lighting
- Use a clean shelf, fridge, freezer, pantry, or countertop setting that fits the storage location
- Avoid readable text, labels, barcodes, logos, or branded packaging
- Do not include people or hands
- Do not include captions, watermarks, badges, or UI elements
"""


def request_pantry_item_image_bytes(prompt):
    timeout_seconds = int(os.getenv("OPENAI_PANTRY_IMAGE_TIMEOUT_SECONDS", os.getenv("OPENAI_STEP_IMAGE_TIMEOUT_SECONDS", "90")))
    model = os.getenv("OPENAI_PANTRY_IMAGE_MODEL", os.getenv("OPENAI_STEP_IMAGE_MODEL", "gpt-image-1"))
    size = os.getenv("OPENAI_PANTRY_IMAGE_SIZE", os.getenv("OPENAI_STEP_IMAGE_SIZE", "1024x1024"))
    quality = os.getenv("OPENAI_PANTRY_IMAGE_QUALITY", os.getenv("OPENAI_STEP_IMAGE_QUALITY", "medium"))

    client = get_openai_client()
    if hasattr(client, "with_options"):
        client = client.with_options(timeout=timeout_seconds)

    try:
        print(
            f"[OpenAI] action=pantry-item-image model={model} "
            "temperature_included=False"
        )
        response = throttled_image_generation(
            client,
            {
                "model": model,
                "prompt": prompt,
                "size": size,
                "quality": quality,
                "n": 1,
            },
            action_name="pantry-item-image",
            model=model,
        )
        record_openai_usage(
            response,
            "pantry-item-image",
            model=model,
            metadata={"size": size, "quality": quality},
        )
    except Exception as exc:
        if "timeout" in str(exc).lower() or "timed out" in str(exc).lower():
            raise TimeoutError() from exc
        raise

    image_record = first_openai_image_record(response)
    if not image_record:
        return b""

    b64_json = openai_image_field(image_record, "b64_json")
    if b64_json:
        encoded = str(b64_json).split(",", 1)[-1]
        return base64.b64decode(encoded)

    image_url = openai_image_field(image_record, "url")
    if image_url:
        import requests

        try:
            result = requests.get(image_url, timeout=timeout_seconds)
            result.raise_for_status()
        except requests.Timeout as exc:
            raise TimeoutError() from exc
        return result.content

    return b""


def first_openai_image_record(response):
    data = getattr(response, "data", None)
    if data is None and isinstance(response, dict):
        data = response.get("data")

    if not data:
        return None

    return data[0]


def openai_image_field(image_record, field_name):
    if isinstance(image_record, dict):
        return image_record.get(field_name)

    return getattr(image_record, field_name, None)


def confidence_label(confidence):
    confidence = clamp_confidence(confidence)

    if confidence >= 0.85:
        return "High"
    if confidence >= 0.60:
        return "Medium"
    return "Low"


def date_label(value):
    parsed = parse_date_value(value)
    if not parsed:
        return ""
    return parsed.strftime("%b %#d, %Y") if os.name == "nt" else parsed.strftime("%b %-d, %Y")


def freezer_days_for_item(item):
    rule = pantry_lifecycle_rule_for_item(item or {})
    try:
        freezer_days = int(rule.get("freezer_days"))
    except (TypeError, ValueError):
        return 0

    return freezer_days if freezer_days > 0 else 0


def frozen_best_by_date(item):
    frozen_date = normalize_date_value((item or {}).get("frozen_date"))
    if not frozen_date:
        return ""
    freezer_days = freezer_days_for_item(item)
    return date_plus_days(frozen_date, freezer_days) if freezer_days else ""


def frozen_best_by_label(item):
    best_by = frozen_best_by_date(item)
    best_by_label = date_label(best_by)
    return f"Best frozen until {best_by_label}" if best_by_label else ""


def pantry_date_label(item):
    return {"best_by": "Best by", "expires": "Expires"}.get(item.get("expiration_date_type"), "Use by")


def pantry_target_dates(item):
    targets = []
    if item.get("freeze_by_date") and item.get("status") != "frozen":
        targets.append({
            "field": "freeze_by_date",
            "date": item.get("freeze_by_date"),
            "label": "Freeze by",
            "action": "freeze",
        })
    if item.get("expiration_date") and item.get("status") not in {"frozen", "used"}:
        targets.append({
            "field": "expiration_date",
            "date": item.get("expiration_date"),
            "label": pantry_date_label(item),
            "action": "use",
        })
    if len(targets) < 2:
        return targets
    return sorted(
        targets,
        key=lambda target: parse_date_value(target.get("date")) or date.max,
    )


def pantry_freeze_deadline(item):
    freeze_by = parse_date_value(item.get("freeze_by_date"))
    if freeze_by:
        return {
            "field": "freeze_by_date",
            "date": freeze_by,
            "value": item.get("freeze_by_date", ""),
            "label": "Freeze by",
        }

    use_by = parse_date_value(item.get("expiration_date"))
    if use_by:
        return {
            "field": "expiration_date",
            "date": use_by,
            "value": item.get("expiration_date", ""),
            "label": pantry_date_label(item),
        }

    return {}


def frozen_on_or_before_deadline(item):
    frozen_date = parse_date_value(item.get("frozen_date"))
    deadline = pantry_freeze_deadline(item)
    deadline_date = deadline.get("date")
    return bool(frozen_date and deadline_date and frozen_date <= deadline_date)


def frozen_after_deadline(item):
    frozen_date = parse_date_value(item.get("frozen_date"))
    deadline = pantry_freeze_deadline(item)
    deadline_date = deadline.get("date")
    return bool(frozen_date and deadline_date and frozen_date > deadline_date)


def pantry_item_lifecycle_status(item, reference_date=None):
    today = parse_date_value(reference_date) or datetime.utcnow().date()
    status = clean_pantry_status(item.get("status"))

    if status == "used":
        return {
            "key": "used",
            "label": "Used",
            "detail": "Marked used",
            "urgency": "done",
            "sort_key": (99, ""),
        }
    if status == "frozen":
        frozen_label = date_label(item.get("frozen_date"))
        deadline = pantry_freeze_deadline(item)
        deadline_date = deadline.get("date")
        frozen_date = parse_date_value(item.get("frozen_date"))
        deadline_text = deadline.get("label", "deadline")

        if frozen_date and deadline_date and frozen_date > deadline_date:
            return {
                "key": "frozen_late",
                "label": "Frozen late",
                "detail": f"Frozen after {deadline_text}",
                "urgency": "soon",
                "sort_key": (4, item.get("frozen_date", "")),
            }

        detail = "Stored in freezer"
        if frozen_label and deadline_date:
            detail = f"Frozen {frozen_label} before {deadline_text}"
        elif frozen_label:
            detail = f"Frozen {frozen_label}"

        return {
            "key": "frozen",
            "label": "Frozen",
            "detail": detail,
            "urgency": "safe",
            "sort_key": (90, ""),
        }

    targets = pantry_target_dates(item)
    if not targets:
        return {
            "key": "untracked",
            "label": "No date set",
            "detail": "Add an expiration or freeze-by date",
            "urgency": "neutral",
            "sort_key": (80, ""),
        }

    # A missed freeze-by date is a reminder, not a use-by deadline.
    # Once it passes, prioritize the actual use-by date if one exists.
    target = targets[0]
    if target["action"] == "freeze" and parse_date_value(target["date"]) <= today:
        use = next((entry for entry in targets if entry["action"] == "use"), None)
        if use and (parse_date_value(target["date"]) < today or parse_date_value(use["date"]) <= today):
            target = use
    target_date = parse_date_value(target.get("date"))
    days_until = (target_date - today).days if target_date else 9999
    action_text = "freeze" if target.get("action") == "freeze" else "use"

    if days_until < 0 and action_text == "freeze":
        label = "Review freeze-by"
        detail = f"Freeze by was {abs(days_until)} day{'s' if abs(days_until) != 1 else ''} ago"
        urgency = "soon"
        rank = 4
    elif days_until < 0:
        label = {"Best by": "Past best-by", "Expires": "Expired"}.get(target["label"], "Past use-by")
        detail = f"{target['label']} was {abs(days_until)} day{'s' if abs(days_until) != 1 else ''} ago"
        urgency = "expired"
        rank = 0
    elif days_until == 0:
        label = "Today"
        detail = f"{target['label']} today"
        urgency = "urgent"
        rank = 1
    elif days_until == 1:
        label = "Use soon"
        detail = f"{target['label']} tomorrow"
        urgency = "soon"
        rank = 2
    elif days_until <= 3:
        label = "Coming up"
        detail = f"{target['label']} in {days_until} days"
        urgency = "soon"
        rank = 3
    else:
        label = "Upcoming"
        detail = f"{target['label']} in {days_until} days"
        urgency = "fresh"
        rank = 50

    return {
        "key": target.get("field", ""),
        "label": label,
        "detail": detail,
        "urgency": urgency,
        "target_field": target.get("field", ""),
        "target_date": target.get("date", ""),
        "target_label": target.get("label", ""),
        "action": action_text,
        "days_until": days_until,
        "sort_key": (rank, target.get("date", "")),
    }


def receipt_candidate_date_status(field, value, reference_date=None):
    target_date = parse_date_value(value)
    if not target_date or field not in {"expiration_date", "freeze_by_date"}:
        return {}

    today = parse_date_value(reference_date) or datetime.utcnow().date()
    days_until = (target_date - today).days
    is_use_by = field == "expiration_date"

    if days_until < 0:
        return {
            "key": "use-expired" if is_use_by else "freeze-expired",
            "urgency": "expired" if is_use_by else "freeze-expired",
            "label": "Past use by" if is_use_by else "Freeze window passed",
            "days_until": days_until,
        }
    if days_until == 0:
        return {
            "key": "use-today" if is_use_by else "freeze-today",
            "urgency": "due-soon",
            "label": "Use today" if is_use_by else "Freeze today",
            "days_until": days_until,
        }
    if days_until == 1:
        return {
            "key": "use-tomorrow" if is_use_by else "freeze-tomorrow",
            "urgency": "due-soon",
            "label": "Use by tomorrow" if is_use_by else "Freeze by tomorrow",
            "days_until": days_until,
        }

    return {
        "key": "fresh",
        "urgency": "fresh",
        "days_until": days_until,
    }


def receipt_candidate_next_action(candidate, date_statuses=None):
    candidate = candidate or {}
    date_statuses = date_statuses or {}
    storage_location = clean_storage_location(
        candidate.get("storage_location") or candidate.get("suggested_storage_location")
    )
    use_by = normalize_date_value(candidate.get("expiration_date"))
    freeze_by = normalize_date_value(candidate.get("freeze_by_date"))
    frozen_best_by = frozen_best_by_date(candidate)
    use_status = date_statuses.get("expiration_date") or {}
    freeze_status = date_statuses.get("freeze_by_date") or {}

    def build(label, value, urgency="fresh", key="next-action"):
        display_date = date_label(value)
        if not display_date:
            return {}
        return {
            "key": key,
            "label": f"Next: {label} {display_date}",
            "urgency": urgency,
            "target_date": value,
        }

    if frozen_best_by:
        return build("Best frozen until", frozen_best_by, urgency="safe", key="best-frozen-until")

    if storage_location == "freezer":
        if use_by and use_status.get("urgency") == "expired":
            return build("Past frozen best by", use_by, urgency="expired", key="past-frozen-best-by")
        if use_by:
            urgency = "due-soon" if use_status.get("urgency") == "due-soon" else "safe"
            return build("Best frozen until", use_by, urgency=urgency, key="best-frozen-until")
        return {}

    if use_by and use_status.get("urgency") == "expired":
        return build("Past use by", use_by, urgency="expired", key="past-use-by")
    if freeze_by and freeze_status.get("urgency") == "freeze-expired":
        return build("Freeze window passed", freeze_by, urgency="warning", key="freeze-window-passed")
    if freeze_by and freeze_status.get("urgency") == "due-soon":
        return build("Freeze by", freeze_by, urgency="due-soon", key="freeze-by")
    if use_by:
        urgency = "due-soon" if use_status.get("urgency") == "due-soon" else "fresh"
        return build("Use by", use_by, urgency=urgency, key="use-by")
    if freeze_by:
        return build("Freeze by", freeze_by, urgency="fresh", key="freeze-by")
    return {}


def receipt_candidate_review_status(candidate, reference_date=None):
    statuses = {
        field: receipt_candidate_date_status(field, candidate.get(field), reference_date=reference_date)
        for field in ("expiration_date", "freeze_by_date")
    }
    storage_location = clean_storage_location(
        candidate.get("storage_location") or candidate.get("suggested_storage_location")
    )
    if storage_location == "freezer" and not normalize_date_value(candidate.get("freeze_by_date")):
        statuses["freeze_by_date"] = {
            "key": "already-in-freezer",
            "urgency": "frozen-safe",
            "label": "Already in freezer",
        }
    if candidate.get("frozen_date"):
        statuses["frozen_date"] = receipt_candidate_date_status("frozen_date", candidate.get("frozen_date"), reference_date=reference_date) or {
            "key": "frozen-recorded",
            "urgency": "fresh",
            "label": "Frozen date recorded",
        }
        if frozen_after_deadline(candidate):
            statuses["frozen_date"] = {
                "key": "frozen-late",
                "urgency": "frozen-late",
                "label": "Frozen after deadline",
            }

    if frozen_on_or_before_deadline(candidate):
        frozen_label = frozen_best_by_label(candidate) or "Frozen before deadline"
        statuses["frozen_date"] = {
            "key": "frozen-in-time",
            "urgency": "frozen-safe",
            "label": frozen_label,
        }
        for field, label in (
            ("expiration_date", "Original use by preserved"),
            ("freeze_by_date", "Freeze deadline met"),
        ):
            if statuses.get(field):
                statuses[field] = {
                    **statuses[field],
                    "urgency": "frozen-safe",
                    "label": label,
                    "suppressed_by_frozen_date": True,
                }
        return {
            "row_status": "frozen-in-time",
            "label": "Frozen before deadline",
            "next_action": receipt_candidate_next_action(candidate, statuses),
            "date_statuses": statuses,
        }

    use_status = statuses.get("expiration_date") or {}
    freeze_status = statuses.get("freeze_by_date") or {}

    if use_status.get("urgency") == "expired":
        row_status = "use-expired"
        label = use_status.get("label", "Past use by")
    elif freeze_status.get("urgency") == "freeze-expired":
        row_status = "freeze-expired"
        label = freeze_status.get("label", "Freeze window passed")
    elif use_status.get("urgency") == "due-soon":
        row_status = "due-soon"
        label = use_status.get("label", "Use soon")
    elif freeze_status.get("urgency") == "due-soon":
        row_status = "due-soon"
        label = freeze_status.get("label", "Freeze soon")
    else:
        row_status = "fresh"
        label = ""

    return {
        "row_status": row_status,
        "label": label,
        "next_action": receipt_candidate_next_action(candidate, statuses),
        "date_statuses": statuses,
    }


def pantry_card_images(items):
    """Index ready thumbnails once per request. Uploads create variants at save time."""
    prefix = PANTRY_IMAGE_URL_PREFIX + "/"
    pending = {pantry_image_file_key(item) for item in items if not item.get("image_url")}
    urls = {item["image_url"] for item in items if (item.get("image_url") or "").startswith(prefix)}
    if not pending and not urls:
        return {}, {}
    stamps, recovered = {}, {}
    try:
        with os.scandir(PANTRY_IMAGE_FOLDER) as files:
            for file in files:
                if not file.is_file(follow_symlinks=False):
                    continue
                try:
                    info = file.stat(follow_symlinks=False)
                except OSError:
                    continue
                if info.st_size:
                    stamps[file.name] = info.st_mtime_ns
    except OSError:
        return {}, {}

    if pending:
        for filename, stamp in stamps.items():
            stem, extension = os.path.splitext(filename)
            if "__" in stem or extension.lower() not in PANTRY_IMAGE_EXTENSIONS:
                continue
            # Match the legacy key_* convention, including keys with underscores.
            for offset, ch in enumerate(stem):
                if ch != "_" or stem[:offset] not in pending:
                    continue
                key = stem[:offset]
                if key not in recovered or stamps[recovered[key]] < stamp:
                    recovered[key] = filename
    recovered = {key: prefix + filename for key, filename in recovered.items()}
    variants = {}
    for url in urls.union(recovered.values()):
        filename = url[len(prefix):]
        if filename not in stamps:
            continue
        ready = {}
        for size in ("thumb", "card"):
            path = webp_variant_path(filename, size)
            if path and stamps.get(path.name, -1) >= stamps[filename]:
                ready[size] = prefix + path.name
        variants[url] = image_variant_payload(url, ready)
    return recovered, variants


def pantry_items_for_view(reference_date=None, *, include_receipts=True, inventory=None, summary=False):
    from .shopping_sections import classify
    items = [dict(item) for item in (inventory if inventory is not None else load_pantry_inventory())["items"]]
    eligible = [item for item in items if item.get("section_automatic") or item.get("store_section") in ("", "MISC")]
    suggestions = classify(item["ingredient_name"] for item in eligible if item.get("ingredient_name"))
    for item in eligible:
        suggestion = suggestions.get(item.get("ingredient_name"))
        if suggestion and suggestion["source"] == "master":
            item["store_section"] = suggestion["section"]
    items.sort(key=pantry_store_section_sort_key)

    recovered, variants = pantry_card_images(items) if summary else (None, {})
    for item in items:
        item["confidence_label"] = confidence_label(item.get("confidence"))
        item["storage_location_label"] = storage_location_label(item.get("storage_location"))
        item["store_section_order"] = STORE_SECTION_ORDER.get(
            item.get("store_section"),
            STORE_SECTION_ORDER["MISC"],
        )
        if not summary:
            item["purchased_date_label"] = date_label(item.get("purchased_date"))
            item["opened_date_label"] = date_label(item.get("opened_date"))
            item["expiration_date_label"] = date_label(item.get("expiration_date"))
            item["freeze_by_date_label"] = date_label(item.get("freeze_by_date"))
            item["frozen_date_label"] = date_label(item.get("frozen_date"))
        item["frozen_best_by_date"] = frozen_best_by_date(item)
        item["frozen_best_by_date_label"] = date_label(item["frozen_best_by_date"])
        item["lifecycle_status"] = pantry_item_lifecycle_status(item, reference_date)
        if not item.get("image_url"):
            item["image_url"] = (recovered.get(pantry_image_file_key(item), "") if recovered is not None
                                 else recovered_pantry_item_image_url(item))
        url = item.get("image_url")
        if not summary and url and url not in variants:
            variants[url] = local_static_image_variants(url)
        image_variants = variants.get(url, {})
        item["image_display_url"] = image_variants.get("display_url") or item.get("image_url", "")
        item["image_srcset"] = image_variants.get("srcset", "")
        item["image_full_url"] = image_variants.get("full_url") or item.get("image_url", "")
        if include_receipts:
            item["source_receipt"] = pantry_item_source_receipt(item)
        attach_pantry_name_suggestion(item)

    return items


def pantry_use_soon_items_for_view(limit=12, items=None):
    urgent_items = []
    for item in items if items is not None else pantry_items_for_view():
        lifecycle = item.get("lifecycle_status") or {}
        if lifecycle.get("urgency") not in {"urgent", "soon"}:
            continue
        urgent_items.append(item)

    return sorted(
        urgent_items,
        key=lambda item: (item.get("lifecycle_status") or {}).get("sort_key", (99, "")),
    )[: max(1, int(limit or 12))]


def pantry_reminder_for_item(item, reference_date=None):
    item = normalize_pantry_item(item)
    today = parse_date_value(reference_date) or datetime.utcnow().date()

    if not item.get("reminder_enabled", True) or item.get("status") in {"frozen", "used"}:
        return None

    dismissed_until = parse_date_value(item.get("reminder_dismissed_until"))
    if dismissed_until and dismissed_until >= today:
        return None

    lifecycle = pantry_item_lifecycle_status(item, reference_date=today)
    target_date = parse_date_value(lifecycle.get("target_date"))
    if not target_date:
        return None

    days_until = int(lifecycle.get("days_until") or 0)
    max_offset = max(normalize_reminder_offsets(item.get("reminder_offsets_days")))
    if days_until > max_offset:
        return None

    item_name = item.get("ingredient_name") or item.get("product_name") or "Pantry item"
    action = lifecycle.get("action") or "use"
    target_label = lifecycle.get("target_label") or "Use by"
    reminder_key = f"{item.get('id')}:{lifecycle.get('target_field')}:{lifecycle.get('target_date')}"
    if item.get("last_reminder_key") == reminder_key:
        return None

    if days_until < 0:
        detail = f"{target_label} was {abs(days_until)} day{'s' if abs(days_until) != 1 else ''} ago."
    elif days_until == 0:
        detail = f"{target_label} is today."
    elif days_until == 1:
        detail = f"{target_label} is tomorrow."
    else:
        detail = f"{target_label} is in {days_until} days."

    return {
        "item_id": item.get("id", ""),
        "item_name": item_name,
        "title": f"Use soon: {item_name}",
        "message": f"{detail} Use this soon or put it in the freezer.",
        "reminder_key": reminder_key,
        "target_field": lifecycle.get("target_field", ""),
        "target_date": lifecycle.get("target_date", ""),
        "days_until": days_until,
        "action": action,
    }


def due_pantry_reminders(user_id, reference_date=None):
    return [
        reminder
        for reminder in (
            pantry_reminder_for_item(item, reference_date=reference_date)
            for item in load_pantry_inventory(user_id=user_id)["items"]
        )
        if reminder
    ]


def mark_pantry_reminder_sent(user_id, item_id, reminder_key, timestamp=None):
    payload = load_pantry_inventory(user_id=user_id)
    timestamp = timestamp or now_iso()
    changed = False

    for item in payload["items"]:
        if item.get("id") != item_id:
            continue
        item["last_reminded_at"] = timestamp
        item["last_reminder_key"] = reminder_key
        item["last_updated"] = timestamp
        changed = True
        break

    if changed:
        save_pantry_inventory(payload, user_id=user_id)

    return changed


def send_due_pantry_reminders(user_ids=None, reference_date=None, dry_run=False):
    from PushShoppingList.services.user_account_service import load_users
    from PushShoppingList.services.user_account_service import send_user_notification

    users = load_users().get("users", [])
    allowed_user_ids = {
        str(user_id or "").strip()
        for user_id in (user_ids or [])
        if str(user_id or "").strip()
    }
    sent = []
    skipped = []
    failed = []

    for user in users:
        user_id = str(user.get("user_id") or "").strip()
        if not user_id or (allowed_user_ids and user_id not in allowed_user_ids):
            continue

        if not dry_run:
            from PushShoppingList.services.pantry_cleanup import maintain
            maintain(user_id=user_id)
        for reminder in due_pantry_reminders(user_id, reference_date=reference_date):
            if dry_run:
                skipped.append({"user_id": user_id, **reminder, "reason": "dry_run"})
                continue

            result = send_user_notification(
                user_id,
                reminder["title"],
                reminder["message"],
                preference_key="pantry_expiration_reminders",
                tags="warning",
                priority="default",
            )
            if result.get("ok"):
                mark_pantry_reminder_sent(user_id, reminder["item_id"], reminder["reminder_key"])
                sent.append({"user_id": user_id, **reminder})
            elif result.get("skipped"):
                skipped.append({"user_id": user_id, **reminder, "reason": result.get("reason", "skipped")})
            else:
                failed.append({"user_id": user_id, **reminder, "error": result.get("error") or result.get("errors") or "send_failed"})

    return {
        "ok": not failed,
        "sent_count": len(sent),
        "skipped_count": len(skipped),
        "failed_count": len(failed),
        "sent": sent,
        "skipped": skipped,
        "failed": failed,
    }


def parse_receipt_text(receipt_text):
    lines = [
        raw_line.strip()
        for raw_line in str(receipt_text or "").splitlines()
        if raw_line and raw_line.strip()
    ]
    purchased_date = receipt_purchase_date(lines)
    return [candidate for row in receipt_product_rows(lines)
            if (candidate := receipt_candidate(**row, purchased_date=purchased_date))]


def receipt_product_rows(lines):
    """Parse the checkout lines without looking up pantry suggestions or shelf life."""
    structured_candidates = []
    fallback_candidates = []

    for index, line in enumerate(lines):
        if not line or should_skip_receipt_line(line):
            continue

        structured_name = structured_receipt_product_name(line)
        if structured_name:
            next_line = lines[index + 1] if index + 1 < len(lines) else ""
            # Never copy the following product's price or discount onto this product.
            price_line = next_line if receipt_at_line_price_details(next_line) else ""
            lookahead = lines[index + 1:index + (3 if price_line else 2)]
            sale_line = receipt_sale_line_from_lookahead(lookahead)
            structured_candidates.append(
                dict(
                    line=line,
                    product_name=structured_name,
                    quantity=receipt_line_quantity(price_line or line),
                    price_line=price_line,
                    sale_line=sale_line,
                )
            )
            continue

        if not likely_generic_receipt_item_line(line):
            continue

        fallback_candidates.append(
            dict(
                line=line,
                product_name=clean_receipt_product_name(line),
                quantity=receipt_line_quantity(line),
                price_line=line,
            )
        )

    return structured_candidates or fallback_candidates


def receipt_candidate(line, product_name, quantity=None, price_line="", sale_line="", purchased_date=""):
    product_name = str(product_name or "").strip()
    normalized_name = normalize_ingredient_name(product_name)
    quantity = quantity if quantity is not None else receipt_line_quantity(line)
    price_details = receipt_price_details(line, quantity=quantity, price_line=price_line, sale_line=sale_line)
    lifecycle_dates = receipt_candidate_lifecycle_dates(product_name, normalized_name, purchased_date)
    name_suggestion = pantry_name_suggestion(product_name, normalized_name)

    if not normalized_name:
        return None

    return {
        "raw_line": line,
        "product_name": product_name,
        "normalized_name": normalized_name,
        "quantity": quantity,
        "unit_price": price_details["unit_price"],
        "line_total": price_details["line_total"],
        "unit_price_label": price_details["unit_price_label"],
        "line_total_label": price_details["line_total_label"],
        "purchased_date": lifecycle_dates["purchased_date"],
        "opened_date": lifecycle_dates["opened_date"],
        "expiration_date": lifecycle_dates["expiration_date"],
        "freeze_by_date": lifecycle_dates["freeze_by_date"],
        "frozen_date": lifecycle_dates["frozen_date"],
        "suggested_storage_location": lifecycle_dates["storage_location"],
        "storage_location": receipt_candidate_display_storage_location(lifecycle_dates),
        "storage_location_label": storage_location_label(receipt_candidate_display_storage_location(lifecycle_dates)),
        "confidence": receipt_line_confidence(product_name),
        "needs_review": True,
        "name_suggestion": name_suggestion,
        "suggested_product_name": name_suggestion.get("suggested_name", ""),
        "suggested_normalized_name": name_suggestion.get("suggested_normalized_name", ""),
        "name_suggestion_reason": name_suggestion.get("reason", ""),
    }


def receipt_purchase_date(lines):
    for line in lines[:12]:
        lowered = str(line or "").lower()
        if "since" in lowered or "savings" in lowered:
            continue

        match = re.search(r"\b(?P<date>\d{1,2}/\d{1,2}/\d{2,4}|\d{4}-\d{2}-\d{2})\b", str(line or ""))
        if match:
            normalized = normalize_date_value(match.group("date"))
            if normalized:
                return normalized

    return ""


def receipt_candidate_lifecycle_dates(product_name, normalized_name, purchased_date):
    purchased_date = normalize_date_value(purchased_date)
    suggested = apply_lifecycle_suggestions(
        {
            "ingredient_name": normalized_name or product_name,
            "product_name": product_name,
            "normalized_name": normalized_name,
            "purchased_date": purchased_date,
            "source": "receipt",
        },
        reference_date=purchased_date,
    )

    return {
        "purchased_date": suggested.get("purchased_date", ""),
        "opened_date": suggested.get("opened_date", ""),
        "expiration_date": suggested.get("expiration_date", ""),
        "freeze_by_date": suggested.get("freeze_by_date", ""),
        "frozen_date": suggested.get("frozen_date", ""),
        "storage_location": clean_storage_location(suggested.get("storage_location")),
    }


def receipt_candidate_display_storage_location(candidate):
    if normalize_date_value((candidate or {}).get("frozen_date")):
        return "freezer"

    return clean_storage_location(
        (candidate or {}).get("storage_location")
        or (candidate or {}).get("suggested_storage_location")
    )


def hydrate_receipt_review_dates(review):
    if not isinstance(review, dict):
        return {}

    candidates = review.get("candidates") if isinstance(review.get("candidates"), list) else []
    if not candidates:
        return dict(review)

    purchased_date = normalize_date_value(review.get("purchased_date"))
    if not purchased_date:
        purchased_date = receipt_purchase_date_from_history(review.get("receipt_id"))

    hydrated_candidates = [
        hydrate_receipt_candidate_dates(candidate, purchased_date)
        for candidate in candidates
        if isinstance(candidate, dict)
    ]
    hydrated = dict(review)
    hydrated["candidates"] = hydrated_candidates
    if purchased_date:
        hydrated["purchased_date"] = purchased_date
    return hydrated


def hydrate_receipt_candidate_dates(candidate, purchased_date=""):
    hydrated = dict(candidate or {})
    attach_pantry_name_suggestion(hydrated)
    lifecycle_dates = receipt_candidate_lifecycle_dates(
        hydrated.get("product_name") or hydrated.get("normalized_name") or "",
        hydrated.get("normalized_name") or normalize_ingredient_name(hydrated.get("product_name")),
        hydrated.get("purchased_date") or purchased_date,
    )

    for field in ("purchased_date", "opened_date", "expiration_date", "freeze_by_date", "frozen_date"):
        if not hydrated.get(field) and lifecycle_dates.get(field):
            hydrated[field] = lifecycle_dates[field]

    if not hydrated.get("suggested_storage_location"):
        hydrated["suggested_storage_location"] = lifecycle_dates.get("storage_location", "")
    if not hydrated.get("storage_location"):
        hydrated["storage_location"] = lifecycle_dates.get("storage_location", "")
    hydrated["suggested_storage_location"] = clean_storage_location(hydrated.get("suggested_storage_location"))
    hydrated["storage_location"] = receipt_candidate_display_storage_location(hydrated)
    hydrated["storage_location_label"] = storage_location_label(hydrated.get("storage_location"))
    hydrated["frozen_best_by_days"] = freezer_days_for_item(hydrated)
    hydrated["frozen_best_by_date"] = frozen_best_by_date(hydrated)
    hydrated["frozen_best_by_date_label"] = date_label(hydrated["frozen_best_by_date"])
    hydrated["review_status"] = receipt_candidate_review_status(hydrated)

    return hydrated


def receipt_purchase_date_from_history(receipt_id):
    receipt_id = str(receipt_id or "").strip()
    if not receipt_id:
        return ""

    for receipt in load_receipt_history().get("receipts", []):
        if receipt.get("receipt_id") != receipt_id:
            continue

        if receipt.get("purchase_date"):
            return normalize_date_value(receipt["purchase_date"])
        text_candidates = [
            receipt.get("text_excerpt", ""),
            receipt.get("pasted_text", ""),
        ]
        for text in text_candidates:
            purchased_date = receipt_purchase_date(str(text or "").splitlines())
            if purchased_date:
                return purchased_date

    return ""


def receipt_history_record(receipt_id, *, history=None):
    receipt_id = str(receipt_id or "").strip()
    if not receipt_id:
        return {}

    if history is None:
        history = load_receipt_history()
    for receipt in history.get("receipts", []):
        if receipt.get("receipt_id") == receipt_id:
            return dict(receipt)

    return {}


def receipt_raw_line_from_notes(notes):
    notes = str(notes or "").strip()
    if not notes:
        return ""

    return notes.split("| Receipt details:", 1)[0].strip()


def receipt_history_record_for_line(raw_line):
    raw_line = str(raw_line or "").strip()
    if not raw_line:
        return {}

    for receipt in reversed(load_receipt_history().get("receipts", [])):
        receipt_text = "\n".join(
            str(receipt.get(field) or "")
            for field in ("text_excerpt", "pasted_text")
        )
        if (receipt.get("stored_path") or receipt.get("cloud_id")) and (
                raw_line in receipt_text or any(row.get("raw") == raw_line
                                               for row in receipt.get("checkout", {}).get("items", []))):
            return dict(receipt)

    return {}


def pantry_receipt_file_label(receipt):
    stored_name = Path(str((receipt or {}).get("stored_path") or "")).name
    if not stored_name:
        return "Receipt"

    prefix = f"{receipt.get('receipt_id', '')}_"
    if prefix and stored_name.startswith(prefix):
        return stored_name[len(prefix):] or stored_name

    return stored_name


def pantry_receipt_upload_file_path(receipt_id):
    return receipt_file_for_record(receipt_history_record(receipt_id))


def receipt_file_for_record(receipt):
    stored_path = str(receipt.get("stored_path") or "").strip()
    if not stored_path:
        return None

    upload_root = Path(PANTRY_RECEIPT_UPLOAD_DIR).resolve()
    candidate = (upload_root / Path(stored_path).name).resolve()

    try:
        candidate.relative_to(upload_root)
    except ValueError:
        return None

    if not candidate.exists() or not candidate.is_file():
        return None

    return candidate


def pantry_item_source_receipt(item):
    item = item if isinstance(item, dict) else {}
    if item.get("source") != "receipt":
        return {}

    receipt = receipt_history_record(item.get("source_receipt_id"))
    if not receipt:
        raw_line = item.get("source_receipt_line") or receipt_raw_line_from_notes(item.get("notes"))
        receipt = receipt_history_record_for_line(raw_line)

    if not receipt or not (receipt.get("stored_path") or receipt.get("cloud_id")):
        return {}

    receipt_id = str(receipt.get("receipt_id") or "").strip()
    if not receipt_id or (not receipt.get("cloud_id") and not pantry_receipt_upload_file_path(receipt_id)):
        return {}

    label = receipt.get("original_filename") or pantry_receipt_file_label(receipt)
    return {
        "receipt_id": receipt_id,
        "file_label": label,
        "is_pdf": Path(label).suffix.lower() == ".pdf",
    }


def structured_receipt_product_name(line):
    match = re.match(r"^\s*\*?\d{4,}\s+(?P<body>.+?)\s*$", str(line or ""))
    if not match:
        return ""

    body = match.group("body")
    body = re.sub(r"\s+\d+(?:\.\d{2})?\s*[FT]?\s*$", " ", body)
    body = re.sub(r"\s+[FT]\s*$", " ", body)
    product_name = clean_receipt_product_name(body)

    if not product_name or should_skip_receipt_line(product_name):
        return ""

    return product_name


def likely_generic_receipt_item_line(line):
    text = str(line or "").strip()
    if not text or should_skip_receipt_line(text):
        return False
    if re.search(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b", text):
        return False
    if not re.search(r"(?:[$]\s*)?\d+\.\d{2}\b", text):
        return False

    product_name = clean_receipt_product_name(text)
    normalized_name = normalize_ingredient_name(product_name)

    return bool(normalized_name)


def clean_receipt_product_name(line):
    text = re.sub(r"[$]\s*\d+(?:\.\d{2})?", " ", str(line or ""))
    text = re.sub(r"\b\d+(?:\.\d{2})\b", " ", text)
    text = re.sub(r"\b\d{5,}\b", " ", text)
    text = re.sub(r"^\s*\*?\d{4,}\s+", " ", text)
    text = re.sub(r"^\s*\d+\s*[xX]\s*", " ", text)
    text = re.sub(r"\b[FT]\b\s*$", " ", text)
    text = re.sub(r"[^A-Za-z\s]", " ", text)
    return " ".join(text.split()).title()


def receipt_line_quantity(line):
    match = re.search(r"^\s*(\d+)\s*[xX]\b", str(line or ""))
    if not match:
        match = re.search(r"^\s*(\d+)\s*@", str(line or ""))

    return int(match.group(1)) if match else 1


def receipt_price_details(line, quantity=1, price_line="", sale_line=""):
    quantity = parse_quantity(quantity, default=1) or 1
    unit_price = None
    line_total = None
    at_price = receipt_at_line_price_details(price_line)

    if at_price:
        unit_price = at_price.get("unit_price")
        line_total = at_price.get("line_total")

    sale_total = receipt_sale_line_total(sale_line)
    if sale_total is not None:
        line_total = sale_total

    if line_total is None:
        line_total = receipt_trailing_amount(line)

    if line_total is None and price_line and not at_price:
        line_total = receipt_trailing_amount(price_line)

    if unit_price is None and line_total is not None:
        unit_price = receipt_round_money(line_total / quantity)
    elif unit_price is not None and line_total is None:
        line_total = receipt_round_money(unit_price * quantity)

    return {
        "unit_price": unit_price,
        "line_total": line_total,
        "unit_price_label": receipt_money_label(unit_price),
        "line_total_label": receipt_money_label(line_total),
    }


def receipt_at_line_price_details(line):
    text = str(line or "").strip()
    promo_match = re.search(r"^\s*(?P<quantity>\d+)\s*@\s*(?P<promo_quantity>\d+)\s*/\s*(?P<promo_total>\d+\.\d{2})\b", text)
    if promo_match:
        quantity = int(promo_match.group("quantity"))
        promo_quantity = int(promo_match.group("promo_quantity"))
        promo_total = parse_receipt_money(promo_match.group("promo_total"))
        if promo_quantity > 0 and promo_total is not None:
            unit_price = receipt_round_money(promo_total / promo_quantity)
            return {
                "quantity": quantity,
                "unit_price": unit_price,
                "line_total": receipt_round_money(unit_price * quantity),
            }

    price_match = re.search(
        r"^\s*(?P<quantity>\d+)\s*@\s*(?P<unit_price>\d+(?:\.\d{2})?)(?:\s+(?P<line_total>\d+\.\d{2})\s*[FT]?)?\s*$",
        text,
    )
    if not price_match:
        return {}

    quantity = int(price_match.group("quantity"))
    unit_price = parse_receipt_money(price_match.group("unit_price"))
    line_total = parse_receipt_money(price_match.group("line_total"))
    if unit_price is not None and line_total is None:
        line_total = receipt_round_money(unit_price * quantity)

    return {
        "quantity": quantity,
        "unit_price": unit_price,
        "line_total": line_total,
    }


def receipt_sale_line_from_lookahead(lines):
    for line in lines:
        if re.search(r"\bnow\b", str(line or ""), flags=re.IGNORECASE):
            return line
    return ""


def receipt_sale_line_total(line):
    match = re.search(r"\bnow\s+(?P<amount>\d+\.\d{2})\b", str(line or ""), flags=re.IGNORECASE)
    return parse_receipt_money(match.group("amount")) if match else None


def receipt_trailing_amount(line):
    match = re.search(r"(?:^|\s)[$]?\s*(?P<amount>\d+\.\d{2})\s*[FT]?\s*$", str(line or ""))
    return parse_receipt_money(match.group("amount")) if match else None


def parse_receipt_money(value):
    if value is None:
        return None

    try:
        return receipt_round_money(float(value))
    except (TypeError, ValueError):
        return None


def receipt_round_money(value):
    return round(float(value) + 0.0000001, 2)


def receipt_money_label(value):
    return f"${value:.2f}" if value is not None else ""


def receipt_line_confidence(product_name):
    word_count = len(str(product_name or "").split())
    if word_count >= 2:
        return 0.85
    return 0.72


def should_skip_receipt_line(line):
    lowered = str(line or "").lower()

    if len(re.sub(r"[^a-z]", "", lowered)) < 2:
        return True

    for word in RECEIPT_SKIP_WORDS:
        if " " in word:
            if word in lowered:
                return True
        elif re.search(rf"\b{re.escape(word)}\b", lowered):
            return True

    return False


def receipt_summary(record, catalog=None):
    """Derive missing legacy fields for display without changing the saved receipt."""
    if "store_name" not in record or "purchase_date" not in record:
        text = str(record.get("pasted_text") or record.get("text_excerpt") or "")
        if text:
            purchased = receipt_purchase_date(text.splitlines())
            detected = pantry_receipts.metadata(text, purchased, catalog)
            record = {**detected, **record}
    return pantry_receipts.summary(record)


def receipt_review(reference, *, check_duplicate=True):
    """Resolve the pending review inside the current workspace, including older sessions."""
    from . import purchase_receipts, receipt_photos, receipt_storage

    if not isinstance(reference, dict) or not reference.get("receipt_id"):
        return {}
    history = load_receipt_history()
    record = receipt_history_record(reference["receipt_id"], history=history)
    hours = receipt_storage.preferences(history)["pending_hours"]
    if not record or record.get("status") not in (None, "pending") or receipt_storage.review_expired(record, hours):
        return {}
    candidates = record.get("pending_candidates") or reference.get("candidates")
    if not candidates:
        return {}
    deadline = receipt_storage.review_deadline(record, hours)
    plan = record.get("continuation")
    info = receipt_summary(record)
    if plan:
        from . import receipt_continuation
        parent = receipt_continuation.parent_for(history, record)
        if not parent:
            return {}
        candidates = receipt_continuation.remaining(record)
        info.update(receipt_continuation.metadata(parent, record))
    return hydrate_receipt_review_dates({
        "continuation": plan,
        "review_expires_at": deadline.isoformat() if deadline else None,
        "pending_hours": hours,
        "photo_review": None if plan else receipt_photos.review(record),
        "duplicate": purchase_receipts.duplicate_import(record) if check_duplicate and not plan else None,
        **reference, "candidates": candidates,
        "purchased_date": info.get("purchase_date") or reference.get("purchased_date", ""),
        "metadata": info,
    })


def save_receipt_upload(upload=None, pasted_text="", *, review_token="", photo_choice=""):
    receipt_id = uuid.uuid4().hex
    timestamp = now_iso()
    filename = ""
    path = None
    receipt_text = str(pasted_text or "").strip()
    if not receipt_text and not (upload and upload.filename):
        raise ValueError("Choose a receipt or paste its text.")
    if len(receipt_text) > pantry_receipts.TEXT_LIMIT:
        raise ValueError("Receipt text exceeds 100,000 characters.")
    with pantry_receipts.stage_upload(PANTRY_RECEIPT_UPLOAD_DIR, receipt_id) as stage:
        if upload and upload.filename:
            filename, data = pantry_receipts.clean_upload(upload)
            path = stage(filename, data)
        if path and not receipt_text:
            receipt_text = extract_receipt_text_from_file(path)
        if len(receipt_text) > pantry_receipts.TEXT_LIMIT:
            raise ValueError("Receipt text exceeds 100,000 characters.")
        lines = [line.strip() for line in receipt_text.splitlines() if line.strip()]
        from . import purchase_receipts
        candidates = parse_receipt_text(receipt_text)
        if filename and Path(filename).suffix.lower() in pantry_receipts.IMAGE_FORMATS:
            from . import receipt_photos
            candidates = receipt_photos.product_candidates(candidates)
        record = {
            "checkout": purchase_receipts.checkout(receipt_text, data if path else None),
            "receipt_id": receipt_id,
            "created_at": timestamp,
            "stored_path": f"pantry_receipts/{path.name}" if path else "",
            "original_filename": filename if path else "",
            "pasted_text": receipt_text if not path else "",
            "candidate_count": len(candidates),
            "total_item_count": sum(parse_quantity(candidate.get("quantity"), default=1) for candidate in candidates),
            "status": "pending" if candidates else "failed",
            "pending_candidates": candidates,
            **pantry_receipts.metadata(receipt_text, receipt_purchase_date(lines)),
        }
        if filename and Path(filename).suffix.lower() in pantry_receipts.IMAGE_FORMATS:
            record["checkout"]["photo_digests"] = [record["checkout"]["file_digest"]]
        append_receipt_history(record, review_token=review_token, photo_choice=photo_choice)
    return {"receipt_id": receipt_id, "receipt_text": receipt_text, "candidates": candidates, "record": record}


def extract_receipt_text_from_file(path):
    path = Path(path)
    extension = path.suffix.lower()

    if extension in {".txt", ".csv"}:
        return path.read_text(encoding="utf-8", errors="ignore")

    if extension == ".pdf":
        return extract_pdf_text(path)
    if extension in pantry_receipts.IMAGE_FORMATS:
        return pantry_receipts.image_text(path)

    return ""


def extract_pdf_text(path):
    try:
        from pypdf import PdfReader
    except Exception:
        return ""

    try:
        reader = PdfReader(str(path))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception:
        return ""


def load_receipt_history():
    def legacy_loader():
        if not PANTRY_RECEIPT_HISTORY_FILE.exists():
            return {"receipts": []}
        try:
            return json.loads(
                PANTRY_RECEIPT_HISTORY_FILE.read_text(encoding="utf-8-sig")
            )
        except Exception:
            return {"receipts": []}

    payload = durable_runtime.load_json_document(
        legacy_loader,
        domain="pantry",
        document_key="receipt_history",
        source_key="pantry_receipt_history",
        source_ref="pantry_receipt_history.json",
    )

    if not isinstance(payload, dict):
        return {"receipts": []}

    return {
        **({"receipt_storage": payload["receipt_storage"]} if isinstance(payload.get("receipt_storage"), dict) else {}),
        "receipts": [
            receipt
            for receipt in payload.get("receipts", [])
            if isinstance(receipt, dict) and receipt.get("receipt_id")
        ],
    }


def append_receipt_history(record, *, review_token=None, photo_choice=""):
    with pantry_receipts.HISTORY_LOCK, workspace_write_lock("receipt-history", timeout_seconds=8):
        payload = load_receipt_history()
        from . import purchase_receipts, receipt_storage
        join = None
        if review_token is not None:
            join = purchase_receipts.check_upload(payload, record, review_token, photo_choice)
        receipt_storage.append(payload, record, join=join)
    return record


def update_receipt_history_status(receipt_id, status, added_count=0, metadata=None):
    payload = load_receipt_history()

    for receipt in payload["receipts"]:
        if receipt.get("receipt_id") == receipt_id:
            if status == "added":
                from . import receipt_continuation
                receipt_continuation.remember_lines(receipt)
            receipt["status"] = status
            receipt["added_count"] = added_count
            receipt["last_updated"] = now_iso()
            receipt.pop("pending_candidates", None)
            receipt.pop("photo_rows", None)
            receipt.pop("photo_checks", None)
            receipt.pop("photo_revision", None)
            if metadata:
                receipt.update(metadata)
            from . import receipt_storage
            receipt_storage.finalize(payload, receipt)
            return


def save_receipt_history(payload):
    normalized = {"receipts": payload.get("receipts", [])}
    if "receipt_storage" in payload:
        normalized["receipt_storage"] = payload["receipt_storage"]
    result = durable_runtime.save_json_document(
        normalized,
        lambda value: durable_runtime.atomic_write_json(
            PANTRY_RECEIPT_HISTORY_FILE, value
        ),
        domain="pantry",
        document_key="receipt_history",
        source_key="pantry_receipt_history",
        source_ref="pantry_receipt_history.json",
    )
    from .budget_push import spending_changed
    spending_changed()
    return result


def receipt_history_for_view(limit=8, *, inventory=None):
    """Show active reviews and recorded purchases without changing internal history."""
    from . import purchase_history, purchase_receipts, receipt_storage

    history = load_receipt_history()
    hours = receipt_storage.preferences(history)["pending_hours"]
    now = datetime.now(timezone.utc)
    lines = None
    has_links = any(r.get("linked_purchase_group") for r in history["receipts"])
    receipts = []
    pending_parts = {r["continuation"]["source"]: r["receipt_id"] for r in history["receipts"]
                     if r.get("continuation") and r.get("status") == "pending"
                     and not receipt_storage.review_expired(r, hours, now)}
    for source in history["receipts"]:
        if source.get("continuation"):
            continue
        record = dict(source)
        if record["receipt_id"] in pending_parts:
            record["continuation_review_id"] = pending_parts[record["receipt_id"]]
        if record.get("status") == "canceled":
            record["status"] = "cancelled"
        deadline = receipt_storage.review_deadline(record, hours)
        if record.get("status") == "expired" or record.get("review_expired") or (deadline and deadline <= now):
            # Reflect expiry even before the next storage cleanup pass.
            record.update(status="cancelled", review_expired=True)
            for field in ("cloud_id", "stored_path", "pasted_text", "pending_candidates", "photos", "original_filename"):
                record.pop(field, None)
        elif deadline:
            record["review_expires_at"] = deadline.isoformat()

        closed = record.get("status") in ("cancelled", "failed")
        check_credit = (closed or deadline) and not int(record.get("added_count") or 0)
        if lines is None and (has_links or check_credit):
            # Shopping may credit an item before the review closes. Look beyond
            # current stock so using or removing it later doesn't erase history.
            if inventory is None:
                inventory = load_pantry_inventory()
            lines = purchase_history.receipt_lines(inventory)
            credits = inventory.get("reconciliation", {}).get("receipts", {})
        if check_credit:
            count = max(len(record.get("purchase_lines") or []),
                        len(lines.get(record["receipt_id"], {})),
                        len(purchase_receipts.credited_operations(record, credits)))
            if count:
                record["added_count"] = count
            elif closed or record.get("repeat_review") or purchase_receipts.duplicate_import(
                    source, records=history["receipts"], inventory=inventory):
                continue
        receipts.append(record)
    if has_links:
        receipts = purchase_receipts.merge_linked_history(receipts, lines, credits)
    receipts.sort(key=lambda receipt: str(receipt.get("created_at") or ""), reverse=True)
    return receipts[:limit]


def _comparable_amount(item):
    """Only compare explicit quantities with known, compatible units."""
    from .ingredient_unit_service import UNIT_ALIAS_TO_NAME
    from .recipe_quantity_service import parse_quantity_fraction

    raw_unit = str(item.get("unit") or "").strip().casefold().rstrip(".")
    unit = UNIT_ALIAS_TO_NAME.get(raw_unit)
    if not unit:
        return None, None
    try:
        amount = parse_quantity_fraction(item.get("quantity"))
    except (ValueError, ZeroDivisionError):
        return None, None
    if not amount or amount <= 0:
        return None, None
    base, factor = {"kilogram": ("gram", 1000), "liter": ("milliliter", 1000),
                    "pound": ("ounce", 16)}.get(unit.casefold(), (unit.casefold(), 1))
    return base, amount * factor


def pantry_stock(items):
    """Index once per search. Each recipe gets its own remaining quantities."""
    stock = {}
    for item in items:
        name = item.get("normalized_name") or normalize_ingredient_name(item.get("ingredient_name"))
        if name:
            unit, amount = _comparable_amount(item)
            amounts = stock.setdefault(name, {})
            amounts[unit] = amounts.get(unit, 0) + (amount or 0)
    return stock


def match_recipe_to_pantry(recipe, pantry_items, *, stock=None):
    ingredients = recipe_ingredients_for_matching(recipe, include_amounts=stock is not None)
    pantry_names = stock if stock is not None else {
        item.get("normalized_name") or normalize_ingredient_name(item.get("ingredient_name"))
        for item in pantry_items
    }
    matched, missing = [], []
    remaining = {}
    for ingredient in ingredients:
        candidates = (normalize_ingredient_name(ingredient.get(field))
                      for field in ("name", "purchasable_item", "purchase_group"))
        found = next((name for name in candidates if name and name in pantry_names), None)
        if not found:
            missing.append(ingredient)
            continue
        if stock is not None:
            ingredient["pantry_key"] = found
            unit, amount = _comparable_amount(ingredient)
            amounts = stock[found]
            ingredient["name_only"] = not unit or unit not in amounts or len(amounts) > 1
            if not ingredient["name_only"]:
                left = remaining.get((found, unit), amounts[unit]) - amount
                remaining[found, unit] = left
                if left < 0:
                    ingredient["short"] = True
                    missing.append(ingredient)
                    continue
        matched.append(ingredient)

    total = len(ingredients)
    match_percentage = round((len(matched) / total) * 100) if total else 0

    return {
        "recipe": recipe,
        "recipe_title": recipe.get("name") or "Recipe",
        "recipe_url": recipe.get("url", ""),
        "matched_ingredients": matched,
        "missing_ingredients": missing,
        "matched_count": len(matched),
        "missing_count": len(missing),
        "total_count": total,
        "match_percentage": match_percentage,
        "status": missing_status(len(missing)),
        "sort_key": pantry_recipe_sort_key(len(missing), match_percentage),
    }


def recipe_ingredients_for_matching(recipe, *, include_amounts=False):
    ingredients = []
    sections = recipe.get("sections") or []
    # Recipe views key ingredient lists by store section. Older saved previews
    # use a list of section records instead.
    groups = sections.values() if isinstance(sections, dict) else (
        section.get("items", []) for section in sections if isinstance(section, dict)
    )
    for group in groups:
        for item in group or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("display_name") or "").strip()
            if not name:
                continue
            ingredients.append({
                "name": name,
                "display_name": item.get("display_name") or name,
                "purchasable_item": item.get("purchasable_item") or "",
                "purchase_group": item.get("purchase_group") or "",
            })

            if include_amounts:
                ingredients[-1].update(quantity=item.get("quantity"), unit=item.get("unit"))
    return ingredients


def missing_status(missing_count):
    if missing_count <= 0:
        return "Can make now"
    if missing_count == 1:
        return "Missing 1 item"
    if missing_count == 2:
        return "Missing 2 items"
    return "Missing several items"


def pantry_recipe_sort_key(missing_count, match_percentage):
    if missing_count <= 0:
        rank = 0
    elif missing_count == 1:
        rank = 1
    elif missing_count == 2:
        rank = 2
    else:
        rank = 3

    return (rank, -match_percentage)


def pantry_recipe_matches_for_view(recipe_rows, pantry_items):
    matches = [
        match_recipe_to_pantry(recipe, pantry_items)
        for recipe in recipe_rows
    ]
    return sorted(matches, key=lambda match: match["sort_key"])
