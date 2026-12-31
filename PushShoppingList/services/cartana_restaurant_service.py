"""Read the public branch records used by Cartana-hosted restaurant pages.

Menu items and the site's terms are deliberately outside the restaurant record.
This module parses data only. The caller handles all HTTP and access checks.
"""
import re
from urllib.parse import urlencode, urljoin, urlparse

from PushShoppingList.services.restaurant_hours_service import normalize_weekly_hours


def company_url(html, source):
    parsed = urlparse(source)
    if re.fullmatch(r"/rs/\w+\.action", parsed.path, re.I):
        if "companyInfo.restaurantList" in html and ("showHeaderAndFooter(" in html or "showRestaurantObj(" in html):
            return urljoin(source, "getCompanyInfo_home.action")
    elif parsed.path in ("", "/") and re.search(
        r"""(?i)http-equiv=["']refresh["'][^>]+URL=(?:\.\.)?/rs/index_home\.action\b""", html
    ):
        return urljoin(source, "/rs/getCompanyInfo_home.action")
    return ""


def _obj(value):
    return value if isinstance(value, dict) else {}


def _image_url(source, key, image_id):
    value = str(image_id or "")
    if not re.fullmatch(r"[\w-]{1,64}", value) or value.lower() in {"null", "none", "0"}:
        return ""
    return urljoin(source, "/rs/imageDownloadAction.action") + "?" + urlencode({
        "imagesListIdIn": value, "restaurantIdIn": key, "imageSize": "large",
    })


def _branches(payload, requested_id):
    for row in payload.get("restaurantList") or []:
        obj = _obj(_obj(row).get("resObj"))
        business = _obj(obj.get("restaurant"))
        key = str(business.get("restaurantId") or _obj(row).get("restaurantId") or "")
        if not re.fullmatch(r"RES[\w-]{1,64}", key, re.I) or (requested_id and key != requested_id):
            continue
        if not isinstance(business.get("name"), str) or not business["name"].strip() or row.get("restaurantId", key) != key:
            continue
        yield key, row, obj, business, _obj(obj.get("restaurantDetail"))


def branch_cover_urls(payload, source, requested_id=""):
    """Only offer the gallery for an unambiguous branch, with the icon last."""
    branches = list(_branches(payload, requested_id))
    if len(branches) != 1:
        return []
    key, _, _, _, details = branches[0]
    icon = details.get("iconImage")
    images = details.get("imageList")
    gallery = [item for item in images if str(item) != str(icon)] if isinstance(images, list) else []
    urls = (_image_url(source, key, item) for item in [*gallery, icon])
    return list(dict.fromkeys(url for url in urls if url))[:8]


def _flag(value):
    if isinstance(value, bool):
        return value
    return {"Y": True, "N": False, "TRUE": True, "FALSE": False}.get(str(value).upper())


def _clock(raw):
    value = _obj(raw)
    try:
        hour, minute = int(value["hour"]), int(value["minute"])
    except (ValueError, TypeError, KeyError, OverflowError):
        return None
    period = str(value.get("amOrPm", "")).lower()
    if period in ("am", "pm") and 1 <= hour <= 12:
        hour = hour % 12 + (12 if period == "pm" else 0)
    elif period:
        return None
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return f"{hour:02d}:{minute:02d}"
    return None


def _schedule(hours):
    weekly = {}
    for row in hours if isinstance(hours, list) else []:
        day = str(_obj(row).get("operationDay") or "").lower()
        if not day:
            continue
        # A closed day may still have default start and end times on file.
        if str(row.get("status", "")).lower() == "closed":
            weekly.setdefault(day, {"closed": True, "ranges": []})
            continue
        start, end = _clock(row.get("startTime")), _clock(row.get("endTime"))
        if not start or not end or start == end:
            continue
        item = weekly.setdefault(day, {"ranges": []})
        item["closed"] = False
        item["ranges"].append({"opens": start, "closes": end})
    return normalize_weekly_hours(weekly)


def _rewards(row, obj, features):
    reward = _obj(row.get("resReward"))
    terms = _obj(reward.get("packageData"))
    if (reward.get("status") != "ACTIVE" or _flag(obj.get("useCRMService")) is not True
            or _flag(features.get("rewardAvailable")) is False):
        return ""
    rate = terms.get("earningRate")
    if not isinstance(rate, (float, int)) or not 0 < rate <= 100:
        return ""
    parts = [f"Earn {rate:g}% in rewards on eligible purchases."]
    minimum = terms.get("minimumPurchase")
    if isinstance(minimum, (float, int)) and minimum > 0:
        parts.append(f"Minimum purchase of {'$' if obj['restaurant'].get('countryCd') == 'US' else ''}{minimum:g}.")
    days = row.get("rewardExpirationDays")
    if str(days).isdigit() and 0 < int(days) < 10000:
        parts.append(f"Rewards may expire after {days} days of inactivity.")
    return " ".join(parts)


def branch_records(payload, source, requested_id=""):
    config = {}
    for item in payload.get("websiteConfigList") or []:
        config.update(_obj(_obj(_obj(item).get("websiteData")).get("websiteFeatureConfig")))
    records = []
    for key, row, obj, business, details in _branches(payload, requested_id):
        website = str(details.get("websiteUrl") or payload.get("hostName") or "").strip()
        if website and "://" not in website:
            website = "https://" + website
        origin = urlparse(source)
        try:
            site = urlparse(website)
            if (site.scheme not in ("http", "https") or site.username is not None or site.port not in (None, 80, 443)
                    or (site.hostname or "").removeprefix("www.") != origin.hostname.removeprefix("www.")):
                website = ""
        except ValueError:
            website = ""
        menu = urljoin(source, "/rs/menu_home.action") + "?resInput=" + key
        if re.fullmatch(r"/rs/menu_home\d*\.action", origin.path, re.I):
            menu = origin._replace(query="resInput=" + key, fragment="").geturl()
        fields = {
            "restaurant_name": business["name"], "phone": details.get("phone"),
            "street_address": " ".join(str(business[k]).strip() for k in ("addr1", "addr2") if business.get(k)),
            "city": business.get("city"), "state_or_region": business.get("state"),
            "postal_code": business.get("zip"), "country": business.get("countryCd"),
            "latitude": business.get("latitude"), "longitude": business.get("longitude"),
            "website_url": website, "menu_url": menu, "weekly_hours": _schedule(details.get("dinnerHours")),
            "pickup": _flag(details.get("pickup")), "reservations": _flag(config.get("webFormReserve")),
            "rewards_promotions": _rewards(row, obj, config),
        }
        # The site can show global delivery even when the branch's own delivery flag is off.
        # Keep contradictory flags for explicit review, never silently choose a service.
        if _flag(obj.get("useDeliveryService")):
            global_info = _obj(row.get("globalDeliveryInfo"))
            delivery = _flag(global_info.get("deliveryPosOnly"))
            delivery = not delivery if delivery is not None else None
        else:
            delivery = _flag(details.get("delivery"))
            if _flag(_obj(details.get("deliveryInfo")).get("deliveryPosOnly")):
                delivery = False
        uncertain = set()
        for name, value, available in (
            ("online_ordering", _flag(obj.get("useOnlineOrderService")), "onlineOrderAvailable"),
            ("online_payment", _flag(obj.get("useIPayService")), "onlinePayAvailable"),
            ("delivery", delivery, "deliveryOrderAvailable"),
        ):
            enabled = _flag(config.get(available))
            fields[name] = value if value is not None else enabled
            if value is not None and enabled is not None and enabled != value:
                uncertain.add(name)
        icon = _image_url(source, key, details.get("iconImage"))
        if icon:
            fields["image_url"] = icon
        records.append((fields, uncertain))
    return records
