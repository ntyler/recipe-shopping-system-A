import json
import math
import os
import re
import uuid
from datetime import datetime
from datetime import timezone
from functools import lru_cache
from pathlib import Path

from PushShoppingList.services.admin_support_service import registered_account
from PushShoppingList.services.durable_document_runtime_service import atomic_write_json
from PushShoppingList.services.file_lock_service import workspace_write_lock
from PushShoppingList.services.storage_service import GUEST_DATA_DIR
from PushShoppingList.services.storage_service import PACKAGE_DIR
from PushShoppingList.services.storage_service import USER_DATA_DIR
from PushShoppingList.services.storage_service import safe_user_id
from PushShoppingList.services.guest_session_service import load_guest_sessions
from PushShoppingList.services.user_account_service import display_datetime
from PushShoppingList.services.user_account_service import account_email_verified, account_status
from PushShoppingList.services.user_account_service import load_users
from PushShoppingList.services.user_account_service import user_display_name


DEVICE_STATUS_EVENTS_FILE = "device_status_events.json"
DEVICE_STATUS_MAX_EVENTS = 500
DEVICE_STATUS_ACTIVE_MINUTES = 60
DEVICE_STATUS_WRITE_SUPPRESSED_TENANTS_ENV = (
    "SHOPPING_APP_DEVICE_STATUS_WRITE_SUPPRESSED_TENANTS"
)


def now_iso():
    return datetime.utcnow().replace(microsecond=0).isoformat() + "Z"


def current_utc():
    return datetime.now(timezone.utc)


def clamp_string(value, limit=500):
    return str(value or "").strip()[:limit]


def clamp_float(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0

    if not math.isfinite(number) or number < 0:
        return 0.0

    return round(number, 2)


def parse_status_datetime(value):
    text = str(value or "").strip()
    if not text:
        return None

    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None

    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)

    try:
        return parsed.astimezone(timezone.utc)
    except OverflowError:
        return None


def utc_stamp(value):
    parsed = parse_status_datetime(value)
    return parsed.isoformat().replace("+00:00", "Z") if parsed else ""


def minutes_since_status_datetime(value, reference_time=None):
    parsed = parse_status_datetime(value)
    if not parsed:
        return None

    reference = reference_time or current_utc()
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    else:
        reference = reference.astimezone(timezone.utc)

    minutes = (reference - parsed).total_seconds() / 60
    return round(max(0.0, minutes), 1)


def device_activity_key(last_active_at, reference_time=None):
    inactive_minutes = minutes_since_status_datetime(
        last_active_at,
        reference_time=reference_time,
    )
    if inactive_minutes is None:
        return "unknown"

    return "active" if inactive_minutes < DEVICE_STATUS_ACTIVE_MINUTES else "inactive"


def device_activity_label(activity_key):
    return {"active": "Recently active", "inactive": "Inactive"}.get(activity_key, "Unknown")


def device_status_events_path(user_id="", guest_session_id=""):
    safe_id = safe_user_id(user_id)
    if safe_id:
        return USER_DATA_DIR / safe_id / DEVICE_STATUS_EVENTS_FILE

    safe_guest_id = safe_user_id(guest_session_id)
    if safe_guest_id:
        return GUEST_DATA_DIR / safe_guest_id / DEVICE_STATUS_EVENTS_FILE

    return Path(os.getenv(
        "SHOPPING_APP_DEVICE_STATUS_EVENTS_FILE",
        PACKAGE_DIR / DEVICE_STATUS_EVENTS_FILE,
    ))


def device_status_write_suppressed(session_user_id="", guest_session_id=""):
    """Return whether writes are disabled for one validated registered tenant."""
    tenant = str(session_user_id or "").strip()
    if not tenant:
        return False

    # Storage also gives a registered ID precedence if a malformed internal
    # caller supplies both identities, so suppression must use that same
    # precedence rather than allowing a guest ID to bypass the tenant guard.
    # Exact canonical values only. Sanitized aliases, overlong values, and
    # wildcard/glob tokens are ignored rather than broadened into a match.
    if "*" in tenant or tenant != safe_user_id(tenant):
        return False

    configured = {
        token
        for raw_token in str(
            os.getenv(DEVICE_STATUS_WRITE_SUPPRESSED_TENANTS_ENV, "") or ""
        ).split(",")
        if (token := raw_token.strip())
        and "*" not in token
        and token == safe_user_id(token)
    }
    return tenant in configured


def _read_history(path):
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [], {}
    entries = payload.get("entries", []) if isinstance(payload, dict) else payload
    observations = payload.get("first_seen_by_device", {}) if isinstance(payload, dict) else {}
    if not isinstance(entries, list) or not isinstance(observations, dict):
        raise ValueError("Invalid device history")
    return [row for row in entries if isinstance(row, dict) and row.get("device_id")], observations


def load_device_status_events(user_id="", guest_session_id=""):
    path = device_status_events_path(user_id=user_id, guest_session_id=guest_session_id)
    return _read_history(path)[0]


def save_device_status_events(entries, user_id="", guest_session_id="", *, observations=None):
    path = device_status_events_path(user_id=user_id, guest_session_id=guest_session_id)
    history = {"entries": entries[-DEVICE_STATUS_MAX_EVENTS:]}
    if observations:
        history["first_seen_by_device"] = dict(list(observations.items())[-DEVICE_STATUS_MAX_EVENTS:])
    atomic_write_json(path, history)


def first_observation(entry):
    """Legacy reports prove only that the browser had been seen by that date."""
    recorded = parse_status_datetime(entry.get("first_seen_at"))
    if recorded:
        return recorded, bool(entry.get("first_seen_inferred"))
    return (parse_status_datetime(entry.get("created_at")) or
            parse_status_datetime(entry.get("timestamp"))), True


def normalize_device_status_event(payload, request_user_agent="", session_user_id="", guest_session_id=""):
    payload = payload if isinstance(payload, dict) else {}
    user_id = clamp_string(session_user_id, 120)
    device_id = clamp_string(payload.get("device_id"), 120) or uuid.uuid4().hex
    timestamp = clamp_string(payload.get("timestamp"), 80) or now_iso()
    user_agent = clamp_string(payload.get("user_agent") or request_user_agent, 500)

    return {
        "event_id": uuid.uuid4().hex,
        "user_id": user_id,
        "guest_session_id": clamp_string(guest_session_id, 120),
        "device_id": device_id,
        "route": report_route(clamp_string(payload.get("route"), 300)),
        "stale_reason": clamp_string(payload.get("stale_reason"), 120),
        "is_stale": bool(payload.get("is_stale", True)),
        "timestamp": timestamp,
        "last_active_at": clamp_string(payload.get("last_active_at"), 80),
        "created_at": now_iso(),
        "minutes_inactive": clamp_float(payload.get("minutes_inactive")),
        "minutes_hidden": clamp_float(payload.get("minutes_hidden")),
        "user_agent": user_agent,
    }


def record_device_status_event(payload, request_user_agent="", session_user_id="", guest_session_id=""):
    if device_status_write_suppressed(
        session_user_id=session_user_id,
        guest_session_id=guest_session_id,
    ):
        return {"write_suppressed": True}

    event = normalize_device_status_event(
        payload,
        request_user_agent=request_user_agent,
        session_user_id=session_user_id,
        guest_session_id=guest_session_id,
    )
    scope = {"user_id": event["user_id"], "guest_session_id": event["guest_session_id"]}
    path = device_status_events_path(**scope)
    # Carry the server's first observation through log rotation, inside the same
    # workspace and retention boundary. A guest purge removes it with the log.
    with workspace_write_lock(path.name, timeout_seconds=5, lock_root=path.parent):
        entries, observations = _read_history(path)
        # A busy browser can push a quieter one out of the rolling event log.
        # Retain only first-seen metadata for the most recent browser IDs.
        device = event["device_id"]
        saved = observations.pop(device, {})
        if not isinstance(saved, dict) or not parse_status_datetime(saved.get("first_seen_at")):
            previous = [row for row in entries if row.get("device_id") == device]
            known = [first_observation(row) for row in previous]
            first, inferred = min((item for item in known if item[0]), default=(None, bool(previous)))
            saved = {"first_seen_at": utc_stamp(first) or event["created_at"], "first_seen_inferred": inferred}
        event["first_seen_at"] = saved["first_seen_at"]
        event["first_seen_inferred"] = bool(saved.get("first_seen_inferred"))
        observations[device] = saved
        entries.append(event)
        save_device_status_events(entries, observations=observations, **scope)
    return event


def record_device_stale_event(payload, request_user_agent="", session_user_id="", guest_session_id=""):
    return record_device_status_event(
        payload,
        request_user_agent=request_user_agent,
        session_user_id=session_user_id,
        guest_session_id=guest_session_id,
    )


def device_description(user_agent):
    ua = str(user_agent or "")
    browser, version = "Unknown", ""
    for token, name in (("Edg(?:A|iOS)?", "Edge"), ("OPR", "Opera"),
                        ("Firefox|FxiOS", "Firefox"), ("Chrome|CriOS", "Chrome"),
                        ("Version", "Safari"), ("Safari", "Safari")):
        match = re.search(r"(?:" + token + r")/([\d.]+)", ua)
        if match:
            browser, version = name, match.group(1) if token != "Safari" else ""
            break
    platform = next((label for token, label in (
        ("Windows", "Windows"), ("Android", "Android"), ("iPhone", "iPhone"),
        ("iPad", "iPad"), ("Mac OS X", "macOS"), ("CrOS", "ChromeOS"), ("Linux", "Linux")
    ) if token in ua), "Unknown")
    if platform == "iPad" or ("Android" in ua and "Mobile" not in ua):
        kind = "Tablet"
    elif "Mobile" in ua or platform == "iPhone":
        kind = "Mobile"
    else:
        kind = "Desktop" if platform != "Unknown" else "Unknown"
    label = f"{browser} on {platform}" if platform != "Unknown" else browser
    return {"device_label": label if label != "Unknown" else "Unknown device", "browser": browser,
            "version": version, "platform": platform, "kind": kind}


def report_route(value):
    # Older clients included the query string and arbitrary fragments.
    path, _, anchor = str(value or "").partition("#")
    path = path.partition("?")[0]
    if not re.fullmatch(r"/[\w/-]*", path) or re.search(r"[\w-]{24,}", path):
        return ""
    return path + ("#" + anchor if re.fullmatch(r"[a-zA-Z][\w-]{0,60}(?:Section|Panel|Page|Header)", anchor) else "")


def account_identity_lookup():
    lookup = {}
    for user in load_users().get("users", []):
        user_id = str(user.get("user_id") or "").strip()
        if not user_id or not registered_account(user):
            continue

        lookup[user_id] = {
            "account_created_at": utc_stamp(user.get("created_at")),
            "account_verified": account_email_verified(user),
            "account_status": account_status(user),
            "account_email": str(user.get("email") or "").strip(),
            "account_display_name": user_display_name(user),
        }

    return lookup


def guest_session_lookup():
    lookup = {}
    payload = load_guest_sessions()

    for record in payload.get("guest_sessions", []):
        if not isinstance(record, dict):
            continue

        session_id = str(record.get("id") or record.get("session_id") or "").strip()
        if not session_id:
            continue

        lookup[session_id] = record

    return lookup


def short_device_identity(value):
    text = str(value or "").strip()
    if len(text) <= 16:
        return text

    return f"{text[:12]}..."


def device_status_filter_key(event):
    user_id = str(event.get("user_id") or "").strip()
    guest_session_id = str(event.get("guest_session_id") or "").strip()

    if event.get("account_type") == "registered" and user_id:
        return f"account:{user_id}"

    if user_id:
        return f"user:{user_id}"

    if guest_session_id:
        return f"guest:{guest_session_id}"

    return "anonymous"


def device_status_filter_label(event):
    if event.get("account_email"):
        display = str(event.get("account_display_name") or event.get("account_email") or "").strip()
        email = str(event.get("account_email") or "").strip()
        if display and display != email:
            return f"{display} - {email}"

        return email

    user_id = str(event.get("user_id") or "").strip()
    if user_id:
        return f"User {short_device_identity(user_id)}"

    guest_session_id = str(event.get("guest_session_id") or "").strip()
    if guest_session_id:
        demo_status = ""
        if event.get("guest_session_expired") is True:
            demo_status = " expired"
        elif event.get("guest_session_active"):
            demo_status = " Active"

        return f"Guest Demo{demo_status} {short_device_identity(guest_session_id)}"

    return "Unlinked Browser"


def device_status_filter_options(events):
    options = []
    seen = set()

    for event in events if isinstance(events, list) else []:
        key = str(event.get("device_filter_key") or device_status_filter_key(event))
        if not key or key in seen:
            continue

        seen.add(key)
        options.append({
            "key": key,
            "label": str(event.get("device_filter_label") or device_status_filter_label(event)),
        })

    return sorted(options, key=lambda option: option.get("label", "").lower())


def guest_expiry_context(guest_record):
    if not isinstance(guest_record, dict):
        return {}
    expires_at = utc_stamp(guest_record.get("expires_at"))
    expires = parse_status_datetime(expires_at)
    active = guest_record.get("is_active")
    ended = utc_stamp(guest_record.get("ended_at"))
    now = current_utc()
    expired = bool(ended or active is False or (expires and expires <= now))
    remaining = max(0, int((expires - now).total_seconds())) if expires and not expired else 0
    return {
        "guest_session_created_at": utc_stamp(guest_record.get("created_at")),
        "guest_session_ended_at": ended,
        "guest_session_expires_at": expires_at,
        "guest_session_expires_label": display_datetime(expires_at),
        "guest_session_active": bool(active and expires and not expired),
        "guest_session_expired": expired,
        "guest_session_remaining_label": f"{remaining // 3600:02d}:{remaining % 3600 // 60:02d}",
    }


def device_status_event_for_render(entry, account_lookup, guest_lookup):
    guest_id = entry.get("guest_session_id", "")
    user_id = entry.get("user_id", "")
    account = account_lookup.get(user_id, {}) if not guest_id else {}
    guest = guest_expiry_context(guest_lookup.get(guest_id))
    activity = utc_stamp(entry.get("last_active_at"))
    key = device_activity_key(activity)
    report = utc_stamp(entry.get("timestamp")) or utc_stamp(entry.get("created_at"))
    agent = clamp_string(entry.get("user_agent"))
    inactivity = minutes_since_status_datetime(activity)
    event = {
        "user_id": user_id if account else "",
        "account_email": "", "account_display_name": "",
        "guest_session_id": guest_id,
        "device_id": entry.get("device_id", ""),
        "account_type": "guest" if guest_id else "registered" if account else "unlinked",
        "route": report_route(entry.get("route")),
        "stale_reason": clamp_string(entry.get("stale_reason"), 120),
        "is_stale": bool(entry.get("is_stale")),
        "activity_key": key,
        "activity_label": device_activity_label(key),
        "timestamp": report, "timestamp_label": display_datetime(report),
        "last_active_at": activity,
        "minutes_inactive": inactivity if inactivity is not None else entry.get("minutes_inactive"),
        "minutes_hidden": entry.get("minutes_hidden"),
        "user_agent": agent,
        "first_seen_at": entry.get("first_seen_at", ""),
        "first_seen_inferred": entry.get("first_seen_inferred", False),
        "matched_identity_from_device": False,
        **device_description(agent), **account, **guest,
    }
    event["guest_state"] = ("expired" if guest.get("guest_session_expired") else
                            "active" if guest.get("guest_session_active") else "")
    event["device_filter_key"] = device_status_filter_key(event)
    event["device_filter_label"] = device_status_filter_label(event)
    return event


def iter_status_event_files():
    for root, scope in ((USER_DATA_DIR, "user"), (GUEST_DATA_DIR, "guest")):
        for path in root.glob(f"*/{DEVICE_STATUS_EVENTS_FILE}"):
            yield path, scope
    yield device_status_events_path(), "anonymous"


@lru_cache(maxsize=512)
def _file_summary(path, scope, modified, size, inode):
    """Cache only the latest report and first observation per browser in each file."""
    entries, observations = _read_history(path)
    latest, first = {}, {}
    for device, item in observations.items():
        if isinstance(item, dict) and parse_status_datetime(item.get("first_seen_at")):
            first[device] = first_observation(item)
    for row in entries:
        device = clamp_string(row.get("device_id"), 120)
        if not device:
            continue
        observed = first_observation(row)
        if observed[0] and (device not in first or observed < first[device]):
            first[device] = observed
        received = parse_status_datetime(row.get("created_at")) or datetime.min.replace(tzinfo=timezone.utc)
        when = (parse_status_datetime(row.get("timestamp")) or received, received, modified)
        if device in latest and latest[device][0] > when:
            continue
        # The storage scope, never a bare ID in an anonymous payload, establishes identity.
        item = dict(row, device_id=device, user_id="", guest_session_id="")
        if scope == "user" and (row.get("user_id") or path.parent.name) == path.parent.name:
            item["user_id"] = path.parent.name
        elif scope == "guest":
            item["guest_session_id"] = path.parent.name
        latest[device] = when, item
    return latest, first


def device_status_summary(limit=None):
    accounts = account_identity_lookup()
    guests = guest_session_lookup()
    latest, first, owners = {}, {}, {}
    for path, scope in iter_status_event_files():
        try:
            stat = path.stat()
            reports, observations = _file_summary(path, scope, stat.st_mtime_ns, stat.st_size, stat.st_ino)
        except (OSError, ValueError):
            continue
        for device, observation in observations.items():
            if device not in first or observation < first[device]:
                first[device] = observation
        for device, (when, row) in reports.items():
            if row["user_id"] or row["guest_session_id"]:
                owners.setdefault(device, set()).add((row["user_id"], row["guest_session_id"]))
            if device not in latest or when >= latest[device][0]:
                latest[device] = when, row

    results, represented = [], set()
    for device, (_, row) in latest.items():
        seen, inferred = first.get(device, (None, False))
        event = device_status_event_for_render(dict(row, first_seen_at=utc_stamp(seen),
                                                    first_seen_inferred=inferred), accounts, guests)
        if event["guest_session_id"]:
            represented.add(event["guest_session_id"])
        # Prior use of a browser is context, never proof of who is using it now.
        if event["account_type"] == "unlinked" and owners.get(device):
            identities = owners[device]
            if len(identities) == 1:
                uid, _ = next(iter(identities))
                if uid in accounts:
                    event["previous_account"] = accounts[uid]["account_display_name"]
            else:
                event["shared_browser"] = True
        results.append(event)

    # A guest session can exist without a heartbeat, or outlive the last device
    # that used it. Do not manufacture a device ID or a report time for it.
    for guest_id, guest in guests.items():
        if guest_id not in represented:
            results.append(device_status_event_for_render({
                "guest_session_id": guest_id, "last_active_at": guest.get("used_at"),
            }, accounts, guests))
    results.sort(key=lambda event: (event["timestamp"], event["device_id"], event["guest_session_id"]), reverse=True)
    return results[:limit]


def device_report_page(records, params):
    """Filter the full retained directory, then send only the requested page."""
    guests = {row["guest_session_id"]: row.get("guest_state") for row in records if row.get("guest_session_id")}
    counts = {
        "all": len(records),
        "devices": sum(bool(row.get("device_id")) for row in records),
        "active": sum(row.get("activity_key") == "active" for row in records),
        "inactive": sum(row.get("activity_key") == "inactive" for row in records),
        "registered": sum(row.get("account_type") == "registered" for row in records),
        "guest": len(guests),
        "expired": sum(state == "expired" for state in guests.values()),
        "unlinked": sum(row.get("account_type") == "unlinked" for row in records),
    }
    query = str(params.get("q", "")).strip().casefold()[:250]
    terms = ("device_label", "kind", "device_id", "guest_session_id", "account_email",
             "account_display_name", "account_type", "browser", "platform")
    criteria = {"account": "device_filter_key", "type": "account_type",
                "activity": "activity_key", "guest": "guest_state"}
    selected = {field: params[name] for name, field in criteria.items() if params.get(name)}
    if selected.get("guest_state") == "all":
        del selected["guest_state"]
        selected["account_type"] = "guest"
    bounds = [(key, parse_status_datetime(params.get(key + "_from")),
               parse_status_datetime(params.get(key + "_until")))
              for key in ("first_seen_at", "last_active_at")]

    def matches(row):
        if params.get("devices") and not row.get("device_id"):
            return False
        if any(row.get(key) != value for key, value in selected.items()):
            return False
        if query and query not in " ".join(str(row.get(k) or "") for k in terms).casefold():
            return False
        for key, start, stop in bounds:
            if start or stop:
                at = parse_status_datetime(row.get(key))
                if not at or (start and at < start) or (stop and at >= stop):
                    return False
        return True

    rows = [row for row in records if matches(row)]
    order = params.get("sort", "active_desc")
    if order == "account":
        rows.sort(key=lambda r: (r.get("account_display_name") or r.get("account_email") or
                                 r.get("guest_session_id") or "Unlinked browser").casefold())
    elif order == "device":
        rows.sort(key=lambda r: r["device_label"].casefold())
    elif order == "status":
        rows.sort(key=lambda r: "Expired" if r.get("guest_state") == "expired" else r["activity_label"])
    else:
        key = "first_seen_at" if order in {"first_asc", "first_desc"} else "last_active_at"
        direction = 1 if order in {"first_asc", "active_asc"} else -1

        epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)

        def by_time(row):
            at = parse_status_datetime(row.get(key))
            return (at is None, direction * (at - epoch).total_seconds() if at else 0)

        rows.sort(key=by_time)

    size = int(params["size"]) if params.get("size") in ("10", "25", "50", "100") else 25
    pages = max(1, (len(rows) + size - 1) // size)
    try:
        page = min(pages, max(1, int(params.get("page", 1))))
    except (TypeError, ValueError):
        page = 1
    start = (page - 1) * size
    return {
        "events": rows[start:start + size], "counts": counts, "filters": device_status_filter_options(records),
        "total": len(rows), "start": start + 1 if rows else 0, "stop": min(len(rows), start + size),
        "page": page, "pages": pages, "size": size,
    }
