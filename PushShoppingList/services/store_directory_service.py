"""Compact, viewer-scoped projections of saved data. No store or geocoder requests."""
import math
from urllib.parse import urlsplit

from PushShoppingList.services.home_address_service import load_home_address, load_home_address_history
from PushShoppingList.services.home_store_location_service import load_nearest_store_results
from PushShoppingList.services.store_settings_service import load_store_settings
from PushShoppingList.services.user_account_service import current_public_user, is_admin_user


def _link(value):
    url = str(value or "").strip()
    try:
        parts = urlsplit(url)
        if parts.scheme in ("http", "https") and parts.hostname and parts.username is None:
            return url
    except ValueError:
        pass
    return ""


def store_catalog(settings=None):
    if settings is None:
        settings = load_store_settings(include_credentials=False)
    enabled = settings["enabled_stores"]
    user = current_public_user()
    admin = is_admin_user(user)
    rows = []
    for key, store in settings["stores"].items():
        if not isinstance(store, dict):
            continue
        row = dict(key=key, label=str(store.get("label") or key), url=_link(store.get("url")))
        if admin:
            row["selector"] = _link(store.get("urlStoreSelector"))
        rows.append(row)
    return dict(rows=rows, enabled=enabled, can_manage=admin)


def _miles(location, current):
    if current:
        try:
            miles = float(location.get("distance_miles"))
            if math.isfinite(miles) and miles >= 0:
                return miles
        except (TypeError, ValueError, OverflowError):
            pass
    return None


def _saved_locations():
    saved = load_nearest_store_results()
    home = str(load_home_address().get("full_address") or "").strip()
    origin = str(saved.get("home_address") or "").strip()
    return saved["store_locations"], bool(home and home == origin)


def store_location_summary():
    locations, current = _saved_locations()
    summaries = {}
    for key, location in locations.items():
        count = sum(bool(item.get("address")) for item in location["nearby_locations"])
        if count or location.get("address"):
            summaries[key] = dict(count=count, miles=_miles(location, current))
    return dict(locations=summaries, saved_count=len(load_home_address_history()))


def store_branches(key):
    locations, current = _saved_locations()
    location = locations.get(key, {})
    return dict(
        address=str(location.get("address") or ""),
        miles=_miles(location, current),
        branches=[
            dict(index=index, address=str(branch["address"]), miles=_miles(branch, current))
            for index, branch in enumerate(location.get("nearby_locations", []))
            if branch.get("address")
        ],
    )
