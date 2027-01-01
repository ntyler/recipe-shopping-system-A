"""Compact, viewer-scoped projections of saved data. No store or geocoder requests."""
import math
from urllib.parse import urlsplit

from PushShoppingList.services.home_address_service import load_home_address, load_home_address_history
from PushShoppingList.services.home_store_location_service import load_nearest_store_results
from PushShoppingList.services.store_settings_service import load_store_settings
from PushShoppingList.services.store_logo_service import logo_catalog, website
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
            site = website(store.get("logo_site"))
            if site and site != (website(row["url"]) or website(row["selector"])):
                row["website"] = site
        rows.append(row)
    return dict(rows=rows, enabled=enabled, can_manage=admin, logos=logo_catalog(settings["stores"]))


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


def store_selection_info():
    """Resolve optional selection shortcuts from saved evidence only."""
    from datetime import datetime, timezone, timedelta
    from . import price_comparison as prices, shopping_workspace as shop
    from .product_selection_service import load_product_choices

    stores = load_store_settings(include_credentials=False)["stores"]
    saved = load_nearest_store_results()
    home = str(load_home_address().get("full_address") or "").strip()
    current = bool(home and home == str(saved.get("home_address") or "").strip())
    home_key = shop.key(shop.clean(home))
    radius = saved["search_radius_miles"]
    flags = {}
    for key, store in stores.items():
        location = saved["store_locations"].get(key, {}) if current else {}
        branches = [location, *location.get("nearby_locations", [])]
        distances = [m for b in branches if (m := _miles(b, current)) is not None]
        row = flags[key] = dict(priced=False)
        if distances:
            row["nearby"] = min(distances) <= radius
        for method in ("pickup", "delivery"):
            # A default "assumed pickup-capable" location is not evidence.
            values = [r.get(method + "_available") for r in [store, *branches]]
            values.extend(b.get(method + "_enabled") for b in branches
                          if "assumed" not in str(b.get(method + "_status")).lower())
            if any(type(v) is bool for v in values):
                row[method] = any(v is True for v in values)

    now = datetime.now(timezone.utc)
    for offer in shop.catalog(load_product_choices()).values():
        row = flags.get(offer["store"])
        if row is None or offer["home"] and offer["home"] != home_key:
            continue
        stamp = prices.timestamp(offer["updated"])
        if not stamp or not now - prices.MAX_AGE <= stamp <= now + timedelta(minutes=5):
            continue
        for method in ("pickup", "delivery"):
            if type(offer[method]) is bool:
                row[method] = row.get(method, False) or offer[method]
        if offer["available"] is not False and offer["cents"] and offer["currency"]:
            row["priced"] = True
    return dict(flags=flags, radius=radius)
