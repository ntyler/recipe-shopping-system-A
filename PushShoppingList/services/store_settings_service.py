import json
import re
import threading
from pathlib import Path

from PushShoppingList.services.storage_service import scoped_extractor_data_path
from PushShoppingList.services import store_logo_service as logos
from PushShoppingList.services import durable_document_runtime_service as durable_runtime


BASE_DIR = Path(__file__).resolve().parent
STORE_SETTINGS_FILE = scoped_extractor_data_path("store_settings.json")
STORE_CREDENTIALS_FILE = scoped_extractor_data_path("store_credentials.json")
STORE_SETTINGS_LOCK = threading.RLock()

DEFAULT_STORES = {
    "aldi": {
        "label": "Aldi",
        "url": "https://www.aldi.us/store/aldi/s?k=",
        "urlStoreSelector": "https://info.aldi.us/stores",
    },
    "kroger": {
        "label": "Kroger",
        "url": "https://www.kroger.com/search?query=",
        "urlStoreSelector": "https://www.kroger.com/stores/search",
    },
    "walmart": {
        "label": "Walmart",
        "url": "https://www.walmart.com/search?q=",
        "urlStoreSelector": "https://www.walmart.com/",
    },
    "meijer": {
        "label": "Meijer",
        "url": "https://www.meijer.com/shopping/search.html?text=",
        "urlStoreSelector": "https://www.meijer.com/",
    },
    "target": {
        "label": "Target",
        "url": "https://www.target.com/s?searchTerm=",
        "urlStoreSelector": "https://www.target.com/store-locator/find-stores",
    },
    "costco": {
        "label": "Costco",
        "url": "https://www.costco.com/CatalogSearch?keyword=",
        "urlStoreSelector": "https://www.costco.com/s?keyword=&openFMW=true",
    },
}
DEFAULT_ENABLED_STORES = ["meijer", "aldi"]

STORE_SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)


def load_store_settings(*, include_credentials=True):
    data = {
        "stores": deepcopy_stores(DEFAULT_STORES),
        "enabled_stores": list(DEFAULT_ENABLED_STORES),
    }
    legacy_credentials = {}
    needs_legacy_cleanup = False

    def legacy_loader():
        if not STORE_SETTINGS_FILE.exists():
            return {}
        try:
            return json.loads(STORE_SETTINGS_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}

    with STORE_SETTINGS_LOCK:
        saved = durable_runtime.load_json_document(
            legacy_loader,
            domain="stores",
            document_key="settings",
            source_key="store_settings",
            source_ref="recipe-extractor/data/store_settings.json",
        )
    if isinstance(saved, dict):
        stores = saved.get("stores")
        enabled = saved.get("enabled_stores")

        if isinstance(stores, dict):
            data["stores"] = deepcopy_stores(stores)
        if isinstance(enabled, list):
            data["enabled_stores"] = [
                key
                for key in enabled
                if key in data["stores"]
            ]

    for store_key, store in data["stores"].items():
        if not isinstance(store, dict):
            continue

        if not include_credentials:
            strip_store_credentials(store)
            continue

        credential = store_credentials_from_store(store)
        if credential:
            legacy_credentials[store_key] = credential
            needs_legacy_cleanup = True

        strip_store_credentials(store)

    if legacy_credentials:
        merge_store_credentials(legacy_credentials)

    if needs_legacy_cleanup:
        save_store_settings(data)

    if include_credentials:
        apply_store_credentials(data)
    return data


def valid_store_keys(keys):
    return (isinstance(keys, list) and bool(keys)
            and all(isinstance(k, str) and k.strip() for k in keys)
            and len(set(keys)) == len(keys))


def set_selected_stores(keys, enabled, previous):
    """Check only the reviewed memberships and commit the batch under one lock."""
    if (not valid_store_keys(keys) or type(enabled) is not bool
            or (previous != [] and not valid_store_keys(previous))
            or not set(previous).issubset(keys)):
        raise ValueError("Invalid store selection.")
    selected, reviewed = set(keys), set(previous)
    with STORE_SETTINGS_LOCK:
        settings = load_store_settings()
        current = settings["enabled_stores"]
        if (not selected.issubset(settings["stores"])
                or selected.intersection(current) != reviewed):
            return None
        updated = (current + [k for k in keys if k not in reviewed]
                   if enabled else [k for k in current if k not in selected])
        if updated != current:
            settings["enabled_stores"] = updated
            save_store_settings(settings)
        return updated


def set_store_enabled(store_key, enabled):
    """Change just one membership without replacing other stores from a stale form."""
    with STORE_SETTINGS_LOCK:
        settings = load_store_settings()
        if store_key not in settings["stores"]:
            return None
        keys = settings["enabled_stores"]
        if enabled != (store_key in keys):
            settings["enabled_stores"] = (
                keys + [store_key] if enabled else [key for key in keys if key != store_key]
            )
            save_store_settings(settings)
        return settings["enabled_stores"]


def save_enabled_stores(enabled_stores):
    with STORE_SETTINGS_LOCK:
        settings = load_store_settings()
        settings["enabled_stores"] = [
            key
            for key in enabled_stores
            if key in settings["stores"]
        ]
        save_store_settings(settings)
    return settings


def _logo_site(store_key, store, homepage_url):
    if store_key in DEFAULT_STORES:
        return
    site = logos.store_website(store, homepage_url)
    if site:
        store["logo_site"] = site
    else:
        store.pop("logo_site", None)


def _save_with_logo(settings, key, edit, form_data, *, update=False):
    store = settings["stores"][key]
    before = store.copy()
    previous = logos.upload_refs(store)
    try:
        # Resolve the crop against the original links before applying any URL edits.
        logos.apply_edit(key, store, edit)
        removal = form_data.get("remove_logo_background")
        if removal in ("0", "1"):
            store["remove_logo_background"] = removal == "1"
        if update:
            previous_links = (store.get("url", ""), store.get("urlStoreSelector", ""))
            for field, attr in (("store_label", "label"), ("store_url", "url"), ("urlStoreSelector", "urlStoreSelector")):
                store[attr] = str(form_data.get(field, store.get(attr, "")) or "").strip()
            if "homepage_url" in form_data or not store.get("logo_site") or previous_links != (store["url"], store["urlStoreSelector"]):
                _logo_site(key, store, form_data.get("homepage_url"))
            logos.archive_replacement(key, before, store)
            save_store_credentials_for_form(key, form_data)
        save_store_settings(settings)
    except Exception:
        for ref in logos.upload_refs(store) - previous:
            logos.discard_upload(ref)
        raise
    for ref in previous - logos.upload_refs(store):
        logos.discard_upload(ref)


def add_store(form_data, *, logo_edit=None):
    label = str(form_data.get("store_label", "") or "").strip()
    homepage_url = str(form_data.get("homepage_url", "") or "").strip()
    search_url = str(form_data.get("store_url", "") or "").strip()
    selector_url = str(form_data.get("urlStoreSelector", "") or "").strip()

    with STORE_SETTINGS_LOCK:
        settings = load_store_settings()
        if not label:
            return settings
        key = unique_store_key(label, settings["stores"])
        settings["stores"][key] = {
            "label": label,
            "url": search_url or guess_search_url(homepage_url),
            "urlStoreSelector": selector_url,
        }
        _logo_site(key, settings["stores"][key], homepage_url)
        if key not in settings["enabled_stores"]:
            settings["enabled_stores"].append(key)
        _save_with_logo(settings, key, logo_edit, form_data)
    return load_store_settings()


def update_store(store_key, form_data, *, logo_edit=None):
    with STORE_SETTINGS_LOCK:
        settings = load_store_settings()
        store = settings["stores"].get(store_key)
        if not store:
            return settings

        _save_with_logo(settings, store_key, logo_edit, form_data, update=True)
    return load_store_settings()


def update_store_credentials(store_key, form_data):
    settings = load_store_settings()

    if store_key not in settings["stores"]:
        return settings

    save_store_credentials_for_form(store_key, form_data)
    return load_store_settings()


def delete_logo_history(store_key, *, version_id=None, version_ids=None):
    """Remove one archived logo or the exact set reviewed before clearing history."""
    with STORE_SETTINGS_LOCK:
        settings = load_store_settings()
        store = settings["stores"][store_key]
        versions = logos.history(store)
        if version_id is not None:
            remaining = [v for v in versions if v["id"] != version_id]
            if len(remaining) == len(versions):
                raise KeyError(version_id)
        else:
            if version_ids != [v["id"] for v in versions]:
                raise ValueError("Logo history changed. Review the updated list and try again.")
            remaining = []

        previous = logos.upload_refs(store)
        if remaining:
            store["logo_history"] = remaining
        else:
            store.pop("logo_history", None)
        save_store_settings(settings)

        # Revoke access before cleaning up files. Never discard a current logo,
        # another saved version's source, or a shared website cache entry.
        for other in settings["stores"].values():
            if isinstance(other, dict):
                previous.difference_update(logos.upload_refs(other))
        for ref in previous:
            logos.discard_upload(ref)
        return logos.history_entries(store)


def delete_store(store_key):
    with STORE_SETTINGS_LOCK:
        settings = load_store_settings()
        removed = settings["stores"].pop(store_key, None)
        settings["enabled_stores"] = [
            key
            for key in settings["enabled_stores"]
            if key != store_key
        ]
        delete_store_credentials(store_key)
        save_store_settings(settings)
        if removed:
            for ref in logos.upload_refs(removed):
                logos.discard_upload(ref)
    return load_store_settings()


def save_store_settings(settings):
    cleaned_settings = clean_store_settings(settings, include_logo_history=True)
    with STORE_SETTINGS_LOCK:
        return durable_runtime.save_json_document(
            cleaned_settings,
            lambda value: durable_runtime.atomic_write_json(
                STORE_SETTINGS_FILE, value, newline=False
            ),
            domain="stores",
            document_key="settings",
            source_key="store_settings",
            source_ref="recipe-extractor/data/store_settings.json",
        )


def clean_store_settings(settings, *, include_logo_history=False):
    stores = {}

    for store_key, store in (settings.get("stores") or {}).items():
        if not isinstance(store, dict):
            continue

        cleaned = dict(store)
        strip_store_credentials(cleaned)
        if not include_logo_history:
            cleaned.pop("logo_history", None)
        stores[store_key] = cleaned

    return {
        "stores": stores,
        "enabled_stores": [
            key
            for key in settings.get("enabled_stores", [])
            if key in stores
        ],
    }


def load_store_credentials():
    def legacy_loader():
        if not STORE_CREDENTIALS_FILE.exists():
            return {"credentials": {}}
        try:
            return json.loads(STORE_CREDENTIALS_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {"credentials": {}}

    with STORE_SETTINGS_LOCK:
        saved = durable_runtime.load_json_document(
            legacy_loader,
            domain="stores",
            document_key="credentials",
            source_key="store_credentials",
            source_ref="recipe-extractor/data/store_credentials.json",
            encrypted=True,
        )

    if not isinstance(saved, dict):
        return {"credentials": {}}

    credentials = saved.get("credentials")
    if not isinstance(credentials, dict):
        return {"credentials": {}}

    return {
        "credentials": {
            str(store_key): normalize_store_credentials(credential)
            for store_key, credential in credentials.items()
            if isinstance(credential, dict)
        },
    }


def save_store_credentials(credentials_payload):
    credentials = {}

    for store_key, credential in (credentials_payload.get("credentials") or {}).items():
        normalized = normalize_store_credentials(credential)
        if normalized["username"] or normalized["password"]:
            credentials[str(store_key)] = normalized

    normalized = {"credentials": credentials}
    with STORE_SETTINGS_LOCK:
        return durable_runtime.save_json_document(
            normalized,
            lambda value: durable_runtime.atomic_write_json(
                STORE_CREDENTIALS_FILE, value, newline=False
            ),
            domain="stores",
            document_key="credentials",
            source_key="store_credentials",
            source_ref="recipe-extractor/data/store_credentials.json",
            encrypted=True,
        )


def save_store_credentials_for_form(store_key, form_data):
    credentials = load_store_credentials()
    current = credentials["credentials"].get(store_key, {})
    username = str(form_data.get("store_username", current.get("username", "")) or "").strip()
    password = str(form_data.get("store_password", current.get("password", "")) or "")

    if username or password:
        credentials["credentials"][store_key] = {
            "username": username,
            "password": password,
        }
    else:
        credentials["credentials"].pop(store_key, None)

    save_store_credentials(credentials)


def merge_store_credentials(credentials_to_merge):
    credentials = load_store_credentials()

    for store_key, credential in credentials_to_merge.items():
        normalized = normalize_store_credentials(credential)
        if normalized["username"] or normalized["password"]:
            credentials["credentials"][store_key] = normalized

    save_store_credentials(credentials)


def delete_store_credentials(store_key):
    credentials = load_store_credentials()
    credentials["credentials"].pop(store_key, None)
    save_store_credentials(credentials)


def apply_store_credentials(settings):
    # Credentials are stored in the active account's scoped data directory.
    credentials = load_store_credentials().get("credentials", {})

    for store_key, store in settings.get("stores", {}).items():
        credential = credentials.get(store_key, {})
        store["username"] = str(credential.get("username") or "")
        store["password"] = str(credential.get("password") or "")


def normalize_store_credentials(credential):
    return {
        "username": str(credential.get("username") or "").strip(),
        "password": str(credential.get("password") or ""),
    }


def store_credentials_from_store(store):
    credential = normalize_store_credentials(store)
    if credential["username"] or credential["password"]:
        return credential

    return {}


def strip_store_credentials(store):
    store.pop("username", None)
    store.pop("password", None)


def unique_store_key(label, stores):
    base = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_") or "store"
    key = base
    counter = 2

    while key in stores:
        key = f"{base}_{counter}"
        counter += 1

    return key


def guess_search_url(homepage_url):
    homepage_url = homepage_url.rstrip("/")

    if not homepage_url:
        return ""

    return f"{homepage_url}/search?q="


def deepcopy_stores(stores):
    return {
        key: dict(value)
        for key, value in stores.items()
    }
