import json
import hashlib
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path

import requests
from flask import g
from flask import has_request_context
from flask import session
from werkzeug.security import check_password_hash
from werkzeug.security import generate_password_hash
from werkzeug.utils import secure_filename

from PushShoppingList.services import custom_push_history, custom_schedules
from PushShoppingList.services.firebase_auth_service import delete_firebase_auth_user
from PushShoppingList.services.two_factor_service import ISSUER_NAME
from PushShoppingList.services.two_factor_service import backup_codes_remaining
from PushShoppingList.services.two_factor_service import generate_backup_codes
from PushShoppingList.services.two_factor_service import generate_totp_secret
from PushShoppingList.services.two_factor_service import hash_backup_codes
from PushShoppingList.services.two_factor_service import totp_qr_data_uri
from PushShoppingList.services.two_factor_service import totp_uri
from PushShoppingList.services.two_factor_service import verify_backup_code
from PushShoppingList.services.two_factor_service import verify_totp_code
from PushShoppingList.services.storage_service import USER_DATA_DIR
from PushShoppingList.services.storage_service import safe_user_id
from PushShoppingList.services.subscription_service import membership_for_user
from PushShoppingList.services.user_workspace_seed_service import seed_new_user_rule_workspace


PACKAGE_DIR = Path(__file__).resolve().parent.parent
USERS_FILE = Path(os.getenv("SHOPPING_APP_USERS_FILE", PACKAGE_DIR / "users.json"))
AVATAR_UPLOAD_DIR = Path(os.getenv("SHOPPING_APP_AVATAR_UPLOAD_DIR", PACKAGE_DIR / "static" / "uploads" / "avatars"))
ALLOWED_AVATAR_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_DIGITS_PATTERN = re.compile(r"\d+")
_USERS_FILE_LOCK = threading.RLock()
_USERS_FILE_LOCK_STATE = threading.local()
_ACCOUNT_READ_REVISION = ContextVar("account_read_revision", default=None)
USERS_FILE_LOCK_TIMEOUT_SECONDS = 30


class AccountRegistryIntegrityError(RuntimeError):
    """Raised instead of treating unreadable authentication state as empty."""


class AccountRegistryConflictError(RuntimeError):
    """Raised when an account registry changed during a read/modify/write."""


def _try_lock_file(handle):
    handle.seek(0)
    if os.name == "nt":
        import msvcrt

        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    import fcntl

    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock_file(handle):
    handle.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        return
    import fcntl

    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextmanager
def _users_registry_write_lock():
    """Serialize JSON compare-and-replace writes across threads and processes."""

    with _USERS_FILE_LOCK:
        depth = int(getattr(_USERS_FILE_LOCK_STATE, "depth", 0) or 0)
        if depth:
            _USERS_FILE_LOCK_STATE.depth = depth + 1
            try:
                yield
            finally:
                _USERS_FILE_LOCK_STATE.depth = depth
            return

        lock_path = USERS_FILE.with_name(".%s.lock" % USERS_FILE.name)
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        handle = lock_path.open("a+b")
        acquired = False
        try:
            if lock_path.stat().st_size == 0:
                handle.write(b"\0")
                handle.flush()
            deadline = time.monotonic() + USERS_FILE_LOCK_TIMEOUT_SECONDS
            while not acquired:
                acquired = _try_lock_file(handle)
                if acquired:
                    break
                if time.monotonic() >= deadline:
                    raise AccountRegistryConflictError(
                        "Account registry write lock timed out."
                    )
                time.sleep(0.05)
            _USERS_FILE_LOCK_STATE.depth = 1
            yield
        finally:
            _USERS_FILE_LOCK_STATE.depth = 0
            if acquired:
                try:
                    _unlock_file(handle)
                except OSError:
                    pass
            handle.close()


def configured_email(name, default):
    return str(os.getenv(name, default) or default).strip().lower()


def configured_email_tuple(name, default):
    raw_value = str(os.getenv(name, default) or default)
    return tuple(
        email.strip().lower()
        for email in re.split(r"[,;]", raw_value)
        if email.strip()
    )


ADMIN_EMAIL = configured_email("SHOPPING_APP_ADMIN_EMAIL", "admin@example.com")
BUILT_IN_ADMIN_EMAILS = configured_email_tuple(
    "SHOPPING_APP_BUILT_IN_ADMIN_EMAILS",
    "ntylerbert@gmail.com",
)
SUPPORT_EMAIL = str(
    os.getenv("SHOPPING_APP_SUPPORT_EMAIL", "support@recipeshoppinglist.com")
    or "support@recipeshoppinglist.com"
).strip()
SUPPORT_ADMIN_EMAILS = configured_email_tuple("SHOPPING_APP_SUPPORT_ADMIN_EMAILS", ADMIN_EMAIL)
PASSWORD_RESET_TTL_HOURS = 1
ACCOUNT_DELETE_TTL_HOURS = 1
ACCOUNT_VERIFICATION_TTL_HOURS = 24
PHONE_VERIFICATION_TTL_MINUTES = 10
TWO_FACTOR_TRUST_DAYS = 30
TWO_FACTOR_RECOVERY_TTL_MINUTES = 30
NTFY_TOPIC_PREFIX = os.getenv("SHOPPING_APP_NTFY_TOPIC_PREFIX", "shopping-user").strip() or "shopping-user"
WEB_PUSH_PUBLIC_KEY = os.getenv("SHOPPING_APP_WEB_PUSH_PUBLIC_KEY", os.getenv("VAPID_PUBLIC_KEY", "")).strip()
DEFAULT_KEEP_REMINDER_HOURS = 24
KEEP_REMINDER_OPTIONS = {
    1: "1 hour", 6: "6 hours", 12: "12 hours", 24: "24 hours",
    48: "2 days", 72: "3 days", 168: "7 days", 336: "14 days",
}
NOTIFICATION_PREFERENCE_OPTIONS = (
    ("all_notifications", "Allow notifications"),
    ("pantry_keep_history", "Pantry Keep history reminders"),
    ("recipe_import_complete", "Recipe Import Complete"),
    ("recipe_pdf_generated", "Recipe PDF Generated"),
    ("cloudflare_upload_complete", "Cloudflare Upload Complete"),
    ("store_search_complete", "Store Search Complete"),
    ("shopping_list_updated", "Shopping List Updated"),
    ("pantry_expiration_reminders", "Pantry Expiration Reminders"),
    ("budget_alerts", "Budget Alerts"),
    ("summary_failure_email", "Email me when a custom summary fails"),
    ("summary_email_failure_push", "Notify my phone if the alert email fails"),
    ("summary_phone_failure_email", "Email me if the phone alert fails"),
    ("custom_spending", "Custom spending summary"),
    ("daily_spending", "Daily spending summary"),
    ("weekly_spending", "Weekly spending summary"),
    ("biweekly_spending", "Biweekly spending summary"),
    ("monthly_spending", "Monthly spending summary"),
    ("quarterly_spending", "Quarterly spending summary"),
    ("semiannual_spending", "Semiannual spending summary"),
    ("yearly_spending", "Yearly spending summary"),
    ("feedback_response", "Feedback Response"),
    ("security_alerts", "Security Alerts"),
)
DEFAULT_RECIPE_PDF_PREFERENCES = {
    "show_image": True,
    "show_nutrition": True,
    "print_bundle_info": True,
    "print_substitutes": False,
    "show_favorites_rating": True,
    "combine_ingredients": False,
    "print_notes": False,
}

DEFAULT_NOTIFICATION_PREFERENCES = {
    key: key not in {"budget_alerts", "pantry_keep_history", "summary_failure_email",
                     "summary_email_failure_push", "summary_phone_failure_email"}
    and not key.endswith("_spending")
    for key, _label in NOTIFICATION_PREFERENCE_OPTIONS
}
SUPPORTED_NOTIFICATION_DEVICES = (
    {"key": "browser", "name": "Browser"},
    {"key": "iphone", "name": "iPhone"},
    {"key": "android", "name": "Android"},
)


def now_iso():
    return datetime.utcnow().replace(microsecond=0).isoformat() + "Z"


def parse_iso_datetime(value):
    try:
        return datetime.fromisoformat(str(value or "").replace("Z", ""))
    except ValueError:
        return None


def display_datetime(value):
    parsed = parse_iso_datetime(value)

    if not parsed:
        return ""

    return parsed.strftime("%b %-d, %Y %-I:%M %p UTC") if os.name != "nt" else parsed.strftime("%b %#d, %Y %#I:%M %p UTC")


def _normalized_users_payload(payload):
    return {
        "users": [
            user
            for user in payload.get("users", [])
            if isinstance(user, dict) and user.get("user_id")
        ],
    }


def _json_users_revision():
    if not USERS_FILE.exists():
        return "missing"
    return hashlib.sha256(USERS_FILE.read_bytes()).hexdigest()


def _load_users_json_snapshot():
    if not USERS_FILE.exists():
        return {"users": []}, "missing"

    try:
        raw = USERS_FILE.read_bytes()
        payload = json.loads(raw.decode("utf-8-sig", errors="strict"))
    except Exception as exc:
        raise AccountRegistryIntegrityError(
            "Account registry is unreadable; refusing to treat it as empty."
        ) from exc

    if not isinstance(payload, dict):
        raise AccountRegistryIntegrityError("Account registry root must be an object.")

    return _normalized_users_payload(payload), hashlib.sha256(raw).hexdigest()


def _load_users_json():
    payload, _revision = _load_users_json_snapshot()
    return payload


def _save_users_json(normalized, *, expected_revision=None):
    serialized = json.dumps(normalized, indent=2, ensure_ascii=False) + "\n"
    with _users_registry_write_lock():
        if (
            expected_revision is not None
            and _json_users_revision() != expected_revision
        ):
            raise AccountRegistryConflictError(
                "Account registry changed concurrently; retry the operation."
            )
        USERS_FILE.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="",
                dir=str(USERS_FILE.parent),
                prefix=f".{USERS_FILE.name}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                temporary_path = Path(handle.name)
                handle.write(serialized)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_path, USERS_FILE)
            temporary_path = None
        finally:
            if temporary_path is not None:
                try:
                    temporary_path.unlink()
                except FileNotFoundError:
                    pass
    _ACCOUNT_READ_REVISION.set((
        "json",
        str(USERS_FILE.resolve()),
        hashlib.sha256(serialized.encode("utf-8")).hexdigest(),
    ))
    return normalized


def _account_runtime_storage():
    from PushShoppingList.services import account_runtime_storage_service

    return account_runtime_storage_service


def load_users():
    runtime = _account_runtime_storage()
    mode = runtime.account_backend_mode()
    with _USERS_FILE_LOCK:
        if mode == "db_only":
            if not runtime.database_accounts_are_authoritative(require_schema=True):
                raise runtime.AccountRuntimeStorageError(
                    "Account database migration coverage is unavailable."
                )
            payload, revision = runtime.database_users_snapshot()
            _ACCOUNT_READ_REVISION.set((
                "database",
                str(runtime.account_database_path().resolve()),
                revision,
            ))
            return payload
        if mode == "db_preferred" and runtime.database_accounts_are_authoritative():
            payload, revision = runtime.database_users_snapshot()
            _ACCOUNT_READ_REVISION.set((
                "database",
                str(runtime.account_database_path().resolve()),
                revision,
            ))
            return payload
        payload, revision = _load_users_json_snapshot()
        _ACCOUNT_READ_REVISION.set(("json", str(USERS_FILE.resolve()), revision))
        return payload


def save_users(payload):
    normalized = _normalized_users_payload(payload)
    runtime = _account_runtime_storage()
    mode = runtime.account_backend_mode()
    read_revision = _ACCOUNT_READ_REVISION.get()

    def expected_revision(kind, source_id):
        if (
            isinstance(read_revision, tuple)
            and len(read_revision) == 3
            and read_revision[0] == kind
            and read_revision[1] == source_id
        ):
            return read_revision[2]
        return None

    def save_database():
        database_source_id = str(runtime.account_database_path().resolve())
        runtime.replace_database_users(
            normalized,
            expected_revision=expected_revision("database", database_source_id),
            require_authoritative=True,
        )
        latest, revision = runtime.database_users_snapshot()
        _ACCOUNT_READ_REVISION.set(("database", database_source_id, revision))
        return latest

    with _USERS_FILE_LOCK:
        if mode == "db_only":
            if not runtime.database_accounts_are_authoritative(require_schema=True):
                raise runtime.AccountRuntimeStorageError(
                    "Account database migration coverage is unavailable."
                )
            return save_database()
        if mode == "db_preferred":
            if runtime.database_accounts_are_authoritative():
                return save_database()
            return _save_users_json(
                normalized,
                expected_revision=expected_revision("json", str(USERS_FILE.resolve())),
            )
        if mode == "shadow":
            # JSON remains authoritative in shadow mode.  A shadow failure is
            # observable and prevents a later cutover because source coverage
            # will no longer match, but it must not turn a completed primary
            # write into an ambiguous application error.
            saved = _save_users_json(
                normalized,
                expected_revision=expected_revision("json", str(USERS_FILE.resolve())),
            )
            try:
                runtime.replace_database_users(normalized)
            except Exception as exc:
                from PushShoppingList.services.maintenance_log_service import (
                    emit_maintenance_event,
                )

                emit_maintenance_event(
                    event="account_shadow_write",
                    run_id=uuid.uuid4().hex,
                    phase="compatibility_write",
                    mode=mode,
                    outcome="failed",
                    counts={"accounts": len(normalized["users"])},
                    error_code=type(exc).__name__,
                )
            return saved
        return _save_users_json(
            normalized,
            expected_revision=expected_revision("json", str(USERS_FILE.resolve())),
        )


def normalize_ntfy_topic(topic):
    return re.sub(r"[^a-zA-Z0-9_-]+", "", str(topic or "").strip())[:200]


def generate_ntfy_topic():
    prefix = normalize_ntfy_topic(NTFY_TOPIC_PREFIX) or "shopping-user"
    return normalize_ntfy_topic(f"{prefix}-{secrets.token_urlsafe(24)}")


def notification_topic(user):
    if not isinstance(user, dict):
        return ""

    return normalize_ntfy_topic(user.get("notification_topic") or user.get("ntfy_topic"))


def ensure_user_notification_topic_fields(user):
    if not isinstance(user, dict):
        return ""

    topic = notification_topic(user) or generate_ntfy_topic()
    user["notification_topic"] = topic
    user["ntfy_topic"] = topic
    user["ntfy_topic_created_at"] = user.get("ntfy_topic_created_at") or now_iso()
    user["notification_topic_created_at"] = user.get("notification_topic_created_at") or user["ntfy_topic_created_at"]
    return topic


def ntfy_subscription_url(topic):
    topic = normalize_ntfy_topic(topic)

    if not topic:
        return ""

    return f"https://ntfy.sh/{topic}"


def ntfy_deep_link(topic):
    topic = normalize_ntfy_topic(topic)

    if not topic:
        return ""

    return f"ntfy://ntfy.sh/{topic}"


def valid_keep_reminder_hours(value):
    return type(value) is int and value in KEEP_REMINDER_OPTIONS


def keep_reminder_hours(user):
    value = user.get("pantry_keep_reminder_hours")
    return value if valid_keep_reminder_hours(value) else DEFAULT_KEEP_REMINDER_HOURS


def normalize_notification_preferences(preferences):
    normalized = DEFAULT_NOTIFICATION_PREFERENCES.copy()

    if isinstance(preferences, dict):
        for key in normalized:
            if key in preferences:
                normalized[key] = bool(preferences.get(key))

    return normalized


def normalize_notification_device_key(value):
    value = str(value or "").strip().lower()
    value = re.sub(r"[^a-z0-9]+", "_", value).strip("_")

    aliases = {
        "windows_pc": "browser",
        "desktop": "browser",
        "chrome": "browser",
        "edge": "browser",
        "phone": "iphone",
        "ios": "iphone",
    }
    return aliases.get(value, value)


def normalize_notification_device_status(status):
    status = str(status or "").strip().lower()

    if status in {"connected", "registered", "subscribed", "enabled"}:
        return "Connected"

    if status in {"pending", "requested", "opened", "waiting"}:
        return "Pending"

    return "Not Connected"


def normalize_notification_devices(devices):
    normalized = []
    seen = set()

    for device in devices if isinstance(devices, list) else []:
        if isinstance(device, str):
            name = device.strip()
            if name:
                key = normalize_notification_device_key(name)
                normalized.append({"key": key, "name": name, "status": "Connected"})
                seen.add(key)
            continue

        if not isinstance(device, dict):
            continue

        name = str(device.get("name") or "").strip()
        if not name:
            continue

        key = normalize_notification_device_key(device.get("key") or name)
        if key in seen:
            continue

        normalized.append({
            "key": key,
            "name": name,
            "status": normalize_notification_device_status(device.get("status")),
            "last_seen_at": str(device.get("last_seen_at") or "").strip(),
            "last_seen_at_label": display_datetime(device.get("last_seen_at")),
        })
        seen.add(key)

    return normalized


def upsert_notification_device(user, key, name, status, timestamp=None):
    if not isinstance(user, dict):
        return

    key = normalize_notification_device_key(key)
    status = normalize_notification_device_status(status)
    timestamp = timestamp or now_iso()
    devices = normalize_notification_devices(user.get("notification_devices"))

    for device in devices:
        if normalize_notification_device_key(device.get("key") or device.get("name")) == key:
            device["name"] = name or device.get("name") or key.title()
            device["status"] = status
            device["last_seen_at"] = timestamp
            device["last_seen_at_label"] = display_datetime(timestamp)
            user["notification_devices"] = devices
            return

    devices.append({
        "key": key,
        "name": name or key.title(),
        "status": status,
        "last_seen_at": timestamp,
        "last_seen_at_label": display_datetime(timestamp),
    })
    user["notification_devices"] = devices


def notification_device_statuses(user):
    devices = {
        normalize_notification_device_key(device.get("key") or device.get("name")): device
        for device in normalize_notification_devices((user or {}).get("notification_devices"))
    }
    enabled = notifications_enabled(user)
    browser_subscription = (user or {}).get("browser_push_subscription")
    browser_connected = isinstance(browser_subscription, dict) and bool(browser_subscription.get("endpoint"))
    permission = str((user or {}).get("browser_notification_permission") or "").strip().lower()
    result = []

    for supported in SUPPORTED_NOTIFICATION_DEVICES:
        key = supported["key"]
        name = supported["name"]
        stored = devices.get(key, {})
        status = normalize_notification_device_status(stored.get("status"))

        if not enabled:
            status = "Not Connected"
        elif key == "browser":
            if browser_connected:
                status = "Connected"
            elif permission == "denied":
                status = "Not Connected"
            else:
                status = status if stored else "Pending"
        else:
            status = status if stored else "Pending"

        result.append({
            "key": key,
            "name": name,
            "status": status,
            "status_class": status.lower().replace(" ", "-"),
            "last_seen_at": str(stored.get("last_seen_at") or "").strip(),
            "last_seen_at_label": display_datetime(stored.get("last_seen_at")),
        })

    return result


def notifications_enabled(user):
    if not isinstance(user, dict):
        return False

    value = user.get("notifications_enabled")

    if isinstance(value, bool):
        return value

    if isinstance(value, str) and value.strip().lower() in {"0", "false", "no", "off", "disabled"}:
        return False

    return bool(notification_topic(user))


def alerts_allowed(user):
    """Account-wide pause is independent of device enrollment and individual topics."""
    return normalize_notification_preferences((user or {}).get("notification_preferences"))["all_notifications"]


def can_receive_summary_email(user):
    return account_can_sign_in(user) and bool(EMAIL_PATTERN.fullmatch(str(user.get("email") or "").strip()))


def summary_failure_email_enabled(user):
    # Email is independent of the push subscription and inbox topic.
    return (can_receive_summary_email(user) and alerts_allowed(user)
            and (user.get("notification_preferences") or {}).get("summary_failure_email") is True)


def summary_email_failure_push_enabled(user):
    return (summary_failure_email_enabled(user) and bool(notification_topic(user))
            and notification_preference_enabled(user, "summary_email_failure_push"))


def summary_phone_failure_email_enabled(user):
    return (summary_email_failure_push_enabled(user)
            and (user.get("notification_preferences") or {}).get("summary_phone_failure_email") is True)


def notification_preference_enabled(user, preference_key=""):
    return alerts_allowed(user) and _push_configured(user, preference_key)


def _push_configured(user, preference_key):
    # Pausing delivery must not restart recurring schedules or change their dates.
    if not notifications_enabled(user):
        return False

    preference_key = str(preference_key or "").strip()

    if not preference_key:
        return True

    preferences = normalize_notification_preferences(
        (user or {}).get("notification_preferences")
    )
    return bool(preferences.get(preference_key, True))


@_users_registry_write_lock()
def ensure_user_ntfy_topic(user_id):
    payload = load_users()
    user = find_user_by_id_in_payload(payload, user_id)

    if not user:
        return None

    topic = notification_topic(user)

    if not topic or topic != str(user.get("notification_topic") or "") or topic != str(user.get("ntfy_topic") or ""):
        ensure_user_notification_topic_fields(user)
        user["updated_at"] = now_iso()
        save_users(payload)

    return user


def public_user(user):
    if not isinstance(user, dict):
        return None
    two_factor = user.get("two_factor") if isinstance(user.get("two_factor"), dict) else {}
    ntfy_topic = notification_topic(user)
    is_firebase = str(user.get("auth_provider") or "").strip().lower() == "firebase"
    email_verified = account_email_verified(user)
    last_sign_in_at = user.get("firebase_last_login_at") or user.get("last_login_at") or ""
    notification_preferences = normalize_notification_preferences(user.get("notification_preferences"))
    admin_user = is_admin_user(user)
    owner_admin = is_owner_admin_user(user)

    return {
        "user_id": user.get("user_id", ""),
        "first_name": user.get("first_name", ""),
        "last_name": user.get("last_name", ""),
        "display_name": user_display_name(user),
        "username": user.get("username", ""),
        "email": user.get("email", ""),
        "auth_provider": user.get("auth_provider", "local"),
        "provider": provider_label(user),
        "provider_label": provider_label(user),
        "firebase_uid": user.get("firebase_uid", ""),
        "picture": user.get("picture", ""),
        "email_verified_at": user.get("email_verified_at", "") if email_verified else "",
        "email_verified": email_verified,
        "email_verified_label": "Email verified" if email_verified else "Email not verified",
        "account_status": account_status(user),
        "phone": user.get("phone", ""),
        "phone_verified_at": user.get("phone_verified_at", ""),
        "phone_verified": bool(user.get("phone") and user.get("phone_verified_at")),
        "notification_topic": ntfy_topic,
        "ntfy_topic": ntfy_topic,
        "ntfy_url": ntfy_subscription_url(ntfy_topic),
        "ntfy_deep_link": ntfy_deep_link(ntfy_topic),
        "notifications_enabled": notifications_enabled(user),
        "notification_preferences": notification_preferences,
        "summary_failure_email_retry": custom_schedules.email_retry(user),
        "summary_email_failure_push_retry": custom_schedules.email_push_retry(user),
        "summary_phone_failure_email_retry": custom_schedules.phone_failure_email_retry(user),
        "summary_email_retry_minutes": custom_schedules.RETRY_MINUTES,
        "summary_email_retry_steps": custom_schedules.EMAIL_RETRY_STEPS,
        "pantry_keep_reminder_hours": keep_reminder_hours(user),
        "pantry_keep_reminder_options": list(KEEP_REMINDER_OPTIONS.items()),
        "custom_spending_summaries": custom_schedules.entries(user),
        "custom_spending_schedule": user.get("custom_spending_schedule"),
        "daily_spending_schedule": user.get("daily_spending_schedule"),
        "weekly_spending_schedule": user.get("weekly_spending_schedule"),
        "biweekly_spending_schedule": user.get("biweekly_spending_schedule"),
        "monthly_spending_schedule": user.get("monthly_spending_schedule"),
        "quarterly_spending_schedule": user.get("quarterly_spending_schedule"),
        "semiannual_spending_schedule": user.get("semiannual_spending_schedule"),
        "yearly_spending_schedule": user.get("yearly_spending_schedule"),
        "notification_preference_options": [
            {
                "key": key,
                "label": label,
                "enabled": bool(notification_preferences.get(key, True)),
            }
            for key, label in NOTIFICATION_PREFERENCE_OPTIONS
        ],
        "notification_devices": notification_device_statuses(user),
        "supported_notification_devices": list(SUPPORTED_NOTIFICATION_DEVICES),
        "browser_push_connected": bool(
            isinstance(user.get("browser_push_subscription"), dict)
            and user.get("browser_push_subscription", {}).get("endpoint")
        ),
        "web_push_public_key": WEB_PUSH_PUBLIC_KEY,
        "last_notification_sent": user.get("last_notification_sent", ""),
        "last_notification_sent_label": display_datetime(user.get("last_notification_sent")),
        "last_notification_received": user.get("last_notification_received", ""),
        "last_notification_received_label": display_datetime(user.get("last_notification_received")),
        "last_test_notification": user.get("last_test_notification", ""),
        "last_test_notification_label": display_datetime(user.get("last_test_notification")),
        "avatar_path": user.get("avatar_path", ""),
        "created_at": user.get("created_at", ""),
        "created_at_label": display_datetime(user.get("created_at")),
        "last_sign_in_at": last_sign_in_at,
        "last_sign_in_at_label": display_datetime(last_sign_in_at),
        "updated_at": user.get("updated_at", ""),
        "is_admin": admin_user,
        "role": "Admin" if admin_user else "User",
        "admin_access_enabled": admin_access_enabled(user),
        "admin_access_locked": owner_admin,
        "can_manage_admin_access": can_manage_admin_access(user),
        "two_factor_enabled": bool(two_factor.get("enabled")),
        "two_factor_setup_pending": has_pending_two_factor_setup(user),
        "two_factor_backup_codes_remaining": backup_codes_remaining(two_factor) if two_factor.get("enabled") else 0,
    }


def normalize_email_key(email):
    return str(email or "").strip().lower()


def is_support_admin_email(email):
    return normalize_email_key(email) in SUPPORT_ADMIN_EMAILS


def get_public_support_identity(email):
    email = str(email or "").strip()

    if is_support_admin_email(email):
        return SUPPORT_EMAIL

    return email


def is_admin_email(email):
    email_key = normalize_email_key(email)
    return (
        email_key == normalize_email_key(ADMIN_EMAIL)
        or email_key in BUILT_IN_ADMIN_EMAILS
        or email_key in SUPPORT_ADMIN_EMAILS
    )


def is_owner_admin_email(email):
    email_key = normalize_email_key(email)
    return (
        email_key == normalize_email_key(ADMIN_EMAIL)
        or email_key in BUILT_IN_ADMIN_EMAILS
    )


def admin_access_enabled(user):
    return bool((user or {}).get("admin_access_enabled"))


def is_admin_user(user):
    return account_can_sign_in(user) and (
        is_admin_email(user.get("email")) or admin_access_enabled(user)
    )


def is_owner_admin_user(user):
    return is_owner_admin_email((user or {}).get("email"))


def can_manage_admin_access(user):
    return account_can_sign_in(user) and is_owner_admin_user(user)


def provider_label(user):
    provider = str((user or {}).get("auth_provider") or "local").strip().lower()

    if provider == "firebase":
        return "Firebase Authentication"

    return "Local Account"


def firebase_provider_ids(firebase_user, sign_in_provider=""):
    providers = set()
    sign_in_provider = str(sign_in_provider or "").strip()

    if sign_in_provider:
        providers.add(sign_in_provider)

    provider_info = firebase_user.get("providerUserInfo", [])
    if isinstance(provider_info, list):
        for provider in provider_info:
            if isinstance(provider, dict) and str(provider.get("providerId") or "").strip():
                providers.add(str(provider.get("providerId")).strip())

    firebase_claims = firebase_user.get("firebase")
    identities = firebase_claims.get("identities") if isinstance(firebase_claims, dict) else {}
    if isinstance(identities, dict):
        for provider_id in identities.keys():
            if str(provider_id or "").strip():
                providers.add(str(provider_id).strip())

    return sorted(providers)


def user_display_name(user):
    first_name = str((user or {}).get("first_name") or "").strip()
    last_name = str((user or {}).get("last_name") or "").strip()
    full_name = " ".join(part for part in (first_name, last_name) if part)
    return full_name or str((user or {}).get("username") or (user or {}).get("email") or "").strip()


PENDING_EMAIL = "pending_email_verification"


def account_status(user):
    status = str((user or {}).get("account_status") or "active").strip() or "active"
    if status == "active" and user and user.get("auth_provider") == "firebase" and not account_email_verified(user):
        return PENDING_EMAIL
    return status


def account_email_verified(user):
    if not user:
        return False
    if user.get("auth_provider") == "firebase":
        # Public projections expose email_verified. The historical timestamp
        # predates verification enforcement and is not evidence of ownership.
        return user.get("firebase_email_verified", user.get("email_verified")) is True
    return user.get("account_status") != PENDING_EMAIL


def account_can_sign_in(user):
    return bool(user and account_status(user) == "active" and account_email_verified(user))


def begin_email_verification(user):
    # Keep the limited challenge separate from workspace and MFA sessions.
    session.clear()
    session["verification_user_id"] = user["user_id"]
    session["verification_csrf"] = secrets.token_urlsafe(32)
    return {"ok": True, "requires_verification": True}


def pending_verification_user():
    uid = session.get("verification_user_id")
    return find_user_by_id(uid) if uid else None


def current_user():
    if not has_request_context():
        return None

    if session.get("is_guest"):
        g.authenticated_user_id = ""
        return None

    user_id = session.get("user_id")
    if not user_id:
        g.authenticated_user_id = ""
        return None

    user = find_user_by_id(user_id)
    if not account_can_sign_in(user):
        if user and account_status(user) == PENDING_EMAIL:
            begin_email_verification(user)
        g.authenticated_user_id = ""
        return None
    g.authenticated_user_id = str((user or {}).get("user_id") or "")

    topic = notification_topic(user or {})

    if user and (
        not topic
        or topic != str((user or {}).get("notification_topic") or "")
        or topic != str((user or {}).get("ntfy_topic") or "")
    ):
        user = ensure_user_ntfy_topic(user_id) or user

    return user


def current_public_user():
    user = current_user()
    viewer = public_user(user)
    if viewer:
        viewer["membership"] = membership_for_user(user)
    return viewer


def find_user_by_id(user_id):
    user_id = str(user_id or "")
    return next(
        (user for user in load_users().get("users", []) if str(user.get("user_id")) == user_id),
        None,
    )


def save_current_user_record(user):
    user_id = str((user or {}).get("user_id") or "").strip()

    if not user_id:
        return False

    payload = load_users()
    stored_user = find_user_by_id_in_payload(payload, user_id)

    if not stored_user:
        return False

    stored_user.update(user)
    save_users(payload)
    return True


def find_user_by_identity(identity):
    return find_user_by_identity_in_payload(load_users(), identity)


def find_user_by_firebase_uid_in_payload(payload, firebase_uid):
    firebase_uid = str(firebase_uid or "").strip()

    if not firebase_uid:
        return None

    return next(
        (
            user
            for user in payload.get("users", [])
            if str(user.get("firebase_uid") or "").strip() == firebase_uid
        ),
        None,
    )


def find_user_by_identity_in_payload(payload, identity):
    identity_key = normalize_identity(identity)

    if not identity_key:
        return None

    for user in payload.get("users", []):
        if (
            normalize_identity(user.get("username")) == identity_key
            or normalize_identity(user.get("email")) == identity_key
        ):
            return user

    return None


def find_user_by_phone_in_payload(payload, phone):
    phone_keys = phone_lookup_candidates(phone)

    if not phone_keys:
        return None

    for user in payload.get("users", []):
        if phone_lookup_candidates(user.get("phone")) & phone_keys:
            return user

    return None


def name_parts_from_display_name(display_name):
    parts = str(display_name or "").strip().split()

    if not parts:
        return "", ""

    if len(parts) == 1:
        return parts[0], ""

    return parts[0], " ".join(parts[1:])


def set_signed_in_session(user):
    if not account_can_sign_in(user):
        raise ValueError("Account is not active.")
    session.pop("verification_user_id", None)
    session.pop("verification_csrf", None)
    session.pop("verification_notice", None)
    session.permanent = True
    session["user_id"] = user["user_id"]
    session.pop("is_guest", None)
    session.pop("guest_session_id", None)

    if str((user or {}).get("auth_provider") or "").strip().lower() == "firebase":
        session["firebase_uid"] = user.get("firebase_uid", "")
        session["email"] = user.get("email", "")
        session["display_name"] = user_display_name(user)
        session["picture"] = user.get("picture", "")
        session["provider"] = "Firebase Authentication"

    session["is_admin"] = is_admin_user(user)
    session.pop("pending_2fa_user_id", None)
    session.pop("pending_2fa_provider", None)
    session.pop("pending_2fa_context", None)


def initialize_verified_workspace(user):
    """Only first activation may bring forward temporary, user-authored data."""
    from PushShoppingList.services.user_workspace_seed_service import import_guest_workspace

    guest_id = user.get("verification_guest_id")
    if guest_id:
        try:
            import_guest_workspace(guest_id, user["user_id"])
        except (OSError, ValueError):
            return {"ok": False, "errors": ["Could not finish importing your demo. Please try again."]}
    if not seed_new_user_rule_workspace(user["user_id"]).get("ok"):
        return {"ok": False, "errors": ["Could not initialize your workspace. Please try again."]}
    return {"ok": True}


def save_verified_account(payload, user):
    guest_id = user.pop("verification_guest_id", None)
    user.pop("verification_new_workspace", None)
    save_users(payload)
    if guest_id:
        # End access only after the new account and copied data are durable.
        from PushShoppingList.services.guest_session_service import deactivate_guest_session
        deactivate_guest_session(guest_id, delete_data=False)


@_users_registry_write_lock()
def sign_in_firebase_user(firebase_user, profile=None, trusted_device_token="", *, interactive=False):
    profile = profile if isinstance(profile, dict) else {}
    firebase_claims = firebase_user.get("firebase") if isinstance(firebase_user.get("firebase"), dict) else {}
    sign_in_provider = str(
        firebase_claims.get("sign_in_provider")
        or ""
    ).strip()
    firebase_uid = str(firebase_user.get("uid") or firebase_user.get("localId") or "").strip()
    email = str(firebase_user.get("email") or "").strip()
    verified = firebase_user.get("email_verified") is True
    display_name = str(
        firebase_user.get("name")
        or firebase_user.get("displayName")
        or profile.get("display_name")
        or profile.get("displayName")
        or ""
    ).strip()
    picture = str(
        firebase_user.get("picture")
        or firebase_user.get("photoUrl")
        or profile.get("picture")
        or profile.get("photoURL")
        or ""
    ).strip()
    first_name = str(profile.get("first_name") or "").strip()
    last_name = str(profile.get("last_name") or "").strip()
    username = str(profile.get("username") or email or display_name or firebase_uid).strip()

    if not firebase_uid or not email:
        return {"ok": False, "errors": ["Sign in with a provider that supplies an email address."]}

    if not first_name and not last_name:
        first_name, last_name = name_parts_from_display_name(display_name)

    payload = load_users()
    user = find_user_by_firebase_uid_in_payload(payload, firebase_uid)

    # Never link a new Firebase identity to a pre-existing account by email.
    mismatch = {"ok": False, "errors": ["Sign in again with the original account or contact support."]}
    if any(normalize_email_key(row.get("email")) == normalize_email_key(email)
           and row is not user for row in payload["users"]):
        return mismatch
    if user:
        if user.get("auth_provider") != "firebase" or account_status(user) not in ("active", PENDING_EMAIL):
            return mismatch
        if normalize_email_key(user.get("email")) != normalize_email_key(email):
            if (not verified or account_status(user) != PENDING_EMAIL
                    or normalize_email_key(user.get("verification_change_email")) != normalize_email_key(email)):
                return mismatch
        if not verified and account_email_verified(user):
            return {"ok": False, "errors": ["Refresh your sign-in to confirm your email."]}

    timestamp = now_iso()
    created = False

    if not user:
        user_id = uuid.uuid4().hex
        user = {
            "user_id": user_id,
            "first_name": first_name,
            "last_name": last_name,
            "username": username,
            "email": email,
            "auth_provider": "firebase",
            "firebase_uid": firebase_uid,
            "picture": picture,
            "account_status": PENDING_EMAIL,
            "email_verified_at": "",
            "verification_new_workspace": True,
            "phone": "",
            "notification_topic": generate_ntfy_topic(),
            "ntfy_topic": "",
            "ntfy_topic_created_at": timestamp,
            "notifications_enabled": True,
            "notification_preferences": DEFAULT_NOTIFICATION_PREFERENCES.copy(),
            "notification_devices": [],
            "browser_push_subscription": {},
            "browser_notification_permission": "",
            "last_notification_sent": "",
            "last_notification_received": "",
            "last_test_notification": "",
            "password_hash": "",
            "avatar_path": "",
            "created_at": timestamp,
            "updated_at": timestamp,
        }
        user["ntfy_topic"] = user["notification_topic"]
        user["notification_topic_created_at"] = timestamp
        if interactive and session.get("is_guest") and session.get("guest_session_id") and not any(
            row.get("verification_guest_id") == session["guest_session_id"] for row in payload["users"]
        ):
            user["verification_guest_id"] = session["guest_session_id"]
        payload["users"].append(user)
        created = True
    else:
        if first_name:
            user["first_name"] = first_name
        if last_name:
            user["last_name"] = last_name
        if email:
            user["email"] = email
        if profile.get("username") and username:
            user["username"] = username
        user["auth_provider"] = "firebase"
        user["firebase_uid"] = firebase_uid
        if picture:
            user["picture"] = picture

    provider_ids = firebase_provider_ids(firebase_user, sign_in_provider)
    user["firebase_provider_ids"] = provider_ids
    user["firebase_sign_in_provider"] = sign_in_provider
    previously_verified = user.get("firebase_email_verified") is True
    user["firebase_email_verified"] = verified
    if not verified:
        user["account_status"] = PENDING_EMAIL
        user["email_verified_at"] = ""
        save_users(payload)
        if session.get("verification_user_id") == user["user_id"]:
            return {"ok": True, "requires_verification": True}
        return {**begin_email_verification(user), "created": created}

    if user.get("verification_new_workspace"):
        seed_result = initialize_verified_workspace(user)
        if not seed_result.get("ok"):
            return seed_result
    if not previously_verified or not user.get("email_verified_at"):
        user["email_verified_at"] = timestamp
    user["account_status"] = "active"
    user.pop("verification_change_email", None)
    user.pop("account_verification", None)
    user["firebase_last_login_at"] = timestamp
    user["updated_at"] = timestamp
    save_verified_account(payload, user)

    session.pop("verification_notice", None)
    session.pop("verification_user_id", None)
    session.pop("verification_csrf", None)

    if signed_in_as_same_firebase_user(user, firebase_uid):
        set_signed_in_session(user)
        return {"ok": True, "created": created, "user": public_user(user)}

    if two_factor_enabled(user) and not verify_trusted_two_factor_device(user, trusted_device_token):
        session.permanent = True
        session.pop("user_id", None)
        session["pending_2fa_user_id"] = user["user_id"]
        session["pending_2fa_provider"] = "firebase"
        if two_factor_setup_confirmation_pending(user):
            session["pending_2fa_context"] = "setup_confirmation"
        else:
            session.pop("pending_2fa_context", None)
        return {"ok": True, "created": created, "requires_2fa": True, "user": public_user(user)}

    set_signed_in_session(user)
    return {"ok": True, "created": created, "user": public_user(user)}


def signed_in_as_same_firebase_user(user, firebase_uid):
    if not has_request_context():
        return False

    session_user_id = str(session.get("user_id") or "")
    session_firebase_uid = str(session.get("firebase_uid") or "")

    if not session_user_id or session_user_id != str((user or {}).get("user_id") or ""):
        return False

    return not session_firebase_uid or session_firebase_uid == str(firebase_uid or "")


def normalize_identity(value):
    return str(value or "").strip().lower()


def normalize_phone_lookup(value):
    return "".join(PHONE_DIGITS_PATTERN.findall(str(value or "")))


def phone_lookup_candidates(value):
    digits = normalize_phone_lookup(value)

    if not digits:
        return set()

    candidates = {digits}

    if len(digits) == 10:
        candidates.add(f"1{digits}")
    elif len(digits) == 11 and digits.startswith("1"):
        candidates.add(digits[1:])

    return candidates


def normalize_phone_for_storage(phone):
    phone = str(phone or "").strip()
    digits = normalize_phone_lookup(phone)

    if not digits:
        return ""

    if phone.startswith("+"):
        return f"+{digits}"

    if len(digits) == 10:
        return f"+1{digits}"

    if len(digits) == 11 and digits.startswith("1"):
        return f"+{digits}"

    if len(digits) > 10:
        return f"+{digits}"

    return digits


def validate_phone(phone):
    phone = str(phone or "").strip()

    if not phone:
        return ""

    digits = normalize_phone_lookup(phone)

    if len(digits) < 7:
        return "Enter a valid phone number."

    return ""


def validate_account_fields(username, email, password=None, confirm_password=None, require_password=True, phone=""):
    errors = []
    username = str(username or "").strip()
    email = str(email or "").strip()
    phone = str(phone or "").strip()
    password = str(password or "")
    confirm_password = str(confirm_password or "")

    if not username:
        errors.append("Username is required.")

    if not email:
        errors.append("Email is required.")
    elif not EMAIL_PATTERN.match(email):
        errors.append("Enter a valid email address.")

    phone_error = validate_phone(phone)
    if phone_error:
        errors.append(phone_error)

    if require_password and not password:
        errors.append("Password is required.")

    if password or confirm_password:
        if password != confirm_password:
            errors.append("Password and confirm password must match.")

    return errors


@_users_registry_write_lock()
def create_user(
    username,
    email,
    password,
    confirm_password,
    avatar_file=None,
    phone="",
    first_name="",
    last_name="",
):
    errors = validate_account_fields(username, email, password, confirm_password, require_password=True, phone=phone)
    first_name = str(first_name or "").strip()
    last_name = str(last_name or "").strip()
    username = str(username or "").strip()
    email = str(email or "").strip()
    phone = normalize_phone_for_storage(phone)
    phone_keys = phone_lookup_candidates(phone)
    payload = load_users()

    if any((username and normalize_identity(user.get("username")) == normalize_identity(username))
           or (email and normalize_identity(user.get("email")) == normalize_identity(email))
           or (phone_keys and phone_lookup_candidates(user.get("phone")) & phone_keys)
           for user in payload["users"]):
        errors.append("Try different registration details or sign in.")

    if errors:
        return {"ok": False, "errors": errors}

    user_id = uuid.uuid4().hex
    timestamp = now_iso()
    verification_token = secrets.token_urlsafe(32)
    user = {
        "user_id": user_id,
        "first_name": first_name,
        "last_name": last_name,
        "username": username,
        "email": email,
        "account_status": "pending_email_verification",
        "email_verified_at": "",
        "account_verification": {
            "token_hash": generate_password_hash(verification_token),
            "created_at": timestamp,
            "expires_at": (
                datetime.utcnow().replace(microsecond=0)
                + timedelta(hours=ACCOUNT_VERIFICATION_TTL_HOURS)
            ).isoformat() + "Z",
        },
        "phone": phone,
        "notification_topic": generate_ntfy_topic(),
        "ntfy_topic": "",
        "ntfy_topic_created_at": timestamp,
        "notifications_enabled": True,
        "notification_preferences": DEFAULT_NOTIFICATION_PREFERENCES.copy(),
        "notification_devices": [],
        "browser_push_subscription": {},
        "browser_notification_permission": "",
        "last_notification_sent": "",
        "last_notification_received": "",
        "last_test_notification": "",
        "password_hash": generate_password_hash(password),
        "avatar_path": "",
        "created_at": timestamp,
        "updated_at": timestamp,
    }
    user["ntfy_topic"] = user["notification_topic"]
    user["notification_topic_created_at"] = timestamp
    avatar_result = save_avatar_upload(avatar_file, user_id)

    if not avatar_result.get("ok"):
        return {"ok": False, "errors": avatar_result.get("errors", ["Avatar upload failed."])}

    user["avatar_path"] = avatar_result.get("avatar_path", "")
    if has_request_context() and session.get("is_guest") and session.get("guest_session_id") and not any(
        row.get("verification_guest_id") == session["guest_session_id"] for row in payload["users"]
    ):
        user["verification_guest_id"] = session["guest_session_id"]
    payload["users"].append(user)
    save_users(payload)
    return {"ok": True, "token": verification_token, "user": public_user(user)}


def authenticate_user(identity, password, trusted_device_token=""):
    identity = str(identity or "").strip()
    password = str(password or "")

    if not identity or not password:
        return {"ok": False, "errors": ["Enter your username or email and password."]}

    user = find_user_by_identity(identity)
    if not user or not check_password_hash(str(user.get("password_hash") or ""), password):
        return {"ok": False, "errors": ["We could not sign you in with those details."]}

    if user.get("auth_provider") == "firebase":
        return {"ok": False, "errors": ["Use your original sign-in provider."]}
    if account_status(user) == PENDING_EMAIL:
        return begin_email_verification(user)
    if not account_can_sign_in(user):
        return {"ok": False, "errors": ["This account is unavailable."]}

    sign_out_user()
    if two_factor_enabled(user):
        if verify_trusted_two_factor_device(user, trusted_device_token):
            user["last_login_at"] = now_iso()
            save_current_user_record(user)
            set_signed_in_session(user)
            return {"ok": True, "user": public_user(user)}

        session.pop("user_id", None)
        session["pending_2fa_user_id"] = user["user_id"]
        if two_factor_setup_confirmation_pending(user):
            session["pending_2fa_context"] = "setup_confirmation"
        else:
            session.pop("pending_2fa_context", None)
        return {"ok": True, "requires_2fa": True, "user": public_user(user)}

    user["last_login_at"] = now_iso()
    save_current_user_record(user)
    set_signed_in_session(user)
    return {"ok": True, "user": public_user(user)}


def request_password_reset(identity, delivery_method="email"):
    identity = str(identity or "").strip()
    delivery_method = str(delivery_method or "email").strip().lower()

    if delivery_method not in {"email", "phone"}:
        delivery_method = "email"

    if not identity:
        return {
            "ok": False,
            "errors": [
                "Enter your phone number to reset your password."
                if delivery_method == "phone"
                else "Enter your username or email to reset your password."
            ],
        }

    payload = load_users()
    user = (
        find_user_by_phone_in_payload(payload, identity)
        if delivery_method == "phone"
        else find_user_by_identity_in_payload(payload, identity)
    )

    if not user:
        return {"ok": True, "sent": False}

    if not account_can_sign_in(user):
        return {"ok": True, "sent": False}

    if delivery_method == "phone" and not user.get("phone_verified_at"):
        return {"ok": True, "sent": False}

    token = secrets.token_urlsafe(32)
    timestamp = now_iso()
    user["password_reset"] = {
        # Store only a hash of the one-time token, never the reset token itself.
        "token_hash": generate_password_hash(token),
        "created_at": timestamp,
        "expires_at": (
            datetime.utcnow().replace(microsecond=0)
            + timedelta(hours=PASSWORD_RESET_TTL_HOURS)
        ).isoformat() + "Z",
    }
    save_users(payload)
    return {"ok": True, "sent": True, "token": token, "user": public_user(user), "delivery_method": delivery_method}


def reset_password_with_token(token, password, confirm_password):
    token = str(token or "").strip()
    password = str(password or "")
    confirm_password = str(confirm_password or "")
    errors = []

    if not token:
        errors.append("Password reset link is missing. Request a new one.")

    if not password:
        errors.append("New password is required.")

    if password or confirm_password:
        if password != confirm_password:
            errors.append("Password and confirm password must match.")

    if errors:
        return {"ok": False, "errors": errors}

    payload = load_users()
    user = find_user_by_reset_token(payload, token)

    if not user:
        return {
            "ok": False,
            "errors": ["That reset link is invalid or expired. Request a new password reset link."],
        }

    user["password_hash"] = generate_password_hash(password)
    user.pop("password_reset", None)
    user["updated_at"] = now_iso()
    save_users(payload)
    session.pop("user_id", None)
    return {"ok": True, "user": public_user(user)}


@_users_registry_write_lock()
def verify_account_creation(token):
    token = str(token or "").strip()

    if not token:
        return {"ok": False, "errors": ["Account verification link is missing. Request a new account."]}

    payload = load_users()
    user = find_user_by_account_verification_token(payload, token)

    if not user or user.get("auth_provider") == "firebase" or account_status(user) != PENDING_EMAIL:
        return {
            "ok": False,
            "errors": ["That verification link is invalid or expired. Sign in to request another email."],
        }

    address = user.pop("verification_change_email", "") or user["email"]
    if any(row is not user and normalize_email_key(row.get("email")) == normalize_email_key(address)
           for row in payload["users"]):
        return {"ok": False, "errors": ["Sign in to request another verification email."]}
    user["email"] = address
    seed_result = initialize_verified_workspace(user)
    if not seed_result.get("ok"):
        return {"ok": False, "errors": seed_result.get("errors", ["Unable to initialize account rules."])}

    timestamp = now_iso()
    user["account_status"] = "active"
    user["email_verified_at"] = timestamp
    user.pop("account_verification", None)
    user["updated_at"] = timestamp
    save_verified_account(payload, user)
    session.clear()
    if two_factor_enabled(user):
        session["pending_2fa_user_id"] = user["user_id"]
        return {"ok": True, "requires_2fa": True}
    set_signed_in_session(user)
    return {"ok": True, "user": public_user(user)}


def phone_verification_code():
    return f"{secrets.randbelow(1000000):06d}"


def request_phone_verification(user_id):
    user_id = str(user_id or "").strip()

    if not user_id:
        return {"ok": False, "errors": ["Sign in before verifying your phone number."]}

    payload = load_users()
    user = find_user_by_id_in_payload(payload, user_id)

    if not user:
        return {"ok": False, "errors": ["Sign in again before verifying your phone number."]}

    if not str(user.get("phone") or "").strip():
        return {"ok": False, "errors": ["Add a phone number before requesting a verification code."]}

    code = phone_verification_code()
    timestamp = now_iso()
    user["phone_verification"] = {
        "code_hash": generate_password_hash(code),
        "phone": user.get("phone", ""),
        "created_at": timestamp,
        "expires_at": (
            datetime.utcnow().replace(microsecond=0)
            + timedelta(minutes=PHONE_VERIFICATION_TTL_MINUTES)
        ).isoformat() + "Z",
    }
    user["updated_at"] = timestamp
    save_users(payload)
    return {"ok": True, "code": code, "user": public_user(user)}


def verify_phone_code(user_id, code):
    user_id = str(user_id or "").strip()
    code = str(code or "").strip()

    if not user_id:
        return {"ok": False, "errors": ["Sign in before verifying your phone number."]}

    if not code:
        return {"ok": False, "errors": ["Enter the verification code from the text message."]}

    payload = load_users()
    user = find_user_by_id_in_payload(payload, user_id)

    if not user:
        return {"ok": False, "errors": ["Sign in again before verifying your phone number."]}

    verification = user.get("phone_verification") if isinstance(user.get("phone_verification"), dict) else None

    if not verification:
        return {"ok": False, "errors": ["Request a new phone verification code first."]}

    expires_at = parse_iso_datetime(verification.get("expires_at"))
    if not expires_at or expires_at < datetime.utcnow():
        user.pop("phone_verification", None)
        save_users(payload)
        return {"ok": False, "errors": ["That phone verification code expired. Request a new code."]}

    if str(verification.get("phone") or "") != str(user.get("phone") or ""):
        user.pop("phone_verification", None)
        save_users(payload)
        return {"ok": False, "errors": ["The phone number changed. Request a new verification code."]}

    code_hash = str(verification.get("code_hash") or "")
    if not code_hash or not check_password_hash(code_hash, code):
        return {"ok": False, "errors": ["That phone verification code did not match."]}

    user["phone_verified_at"] = now_iso()
    user.pop("phone_verification", None)
    user["updated_at"] = now_iso()
    save_users(payload)
    return {"ok": True, "user": public_user(user)}


def find_user_by_reset_token(payload, token):
    for user in payload.get("users", []):
        reset = user.get("password_reset") if isinstance(user, dict) else None

        if not isinstance(reset, dict):
            continue

        expires_at = parse_iso_datetime(reset.get("expires_at"))
        if not expires_at or expires_at < datetime.utcnow():
            continue

        token_hash = str(reset.get("token_hash") or "")
        if token_hash and check_password_hash(token_hash, token):
            return user

    return None


def find_user_by_account_verification_token(payload, token):
    for user in payload.get("users", []):
        verification = user.get("account_verification") if isinstance(user, dict) else None

        if not isinstance(verification, dict):
            continue

        expires_at = parse_iso_datetime(verification.get("expires_at"))
        if not expires_at or expires_at < datetime.utcnow():
            continue

        token_hash = str(verification.get("token_hash") or "")
        if token_hash and check_password_hash(token_hash, token):
            return user

    return None


def request_account_delete(user_id):
    user_id = str(user_id or "").strip()

    if not user_id:
        return {"ok": False, "errors": ["Sign in before requesting account deletion."]}

    payload = load_users()
    user = find_user_by_id_in_payload(payload, user_id)

    if not user:
        return {"ok": False, "errors": ["Sign in again before requesting account deletion."]}

    token = secrets.token_urlsafe(32)
    timestamp = now_iso()
    user["account_delete"] = {
        "token_hash": generate_password_hash(token),
        "created_at": timestamp,
        "expires_at": (
            datetime.utcnow().replace(microsecond=0)
            + timedelta(hours=ACCOUNT_DELETE_TTL_HOURS)
        ).isoformat() + "Z",
    }
    user["updated_at"] = timestamp
    save_users(payload)
    return {"ok": True, "sent": True, "token": token, "user": public_user(user)}


def delete_account_with_token(token):
    token = str(token or "").strip()

    if not token:
        return {"ok": False, "errors": ["Account deletion link is missing. Request a new verification email."]}

    payload = load_users()
    user = find_user_by_account_delete_token(payload, token)

    if not user:
        return {
            "ok": False,
            "errors": ["That account deletion link is invalid or expired. Request a new verification email."],
        }

    user_id = str(user.get("user_id") or "")
    deleted_user = public_user(user)
    # The validated deletion token may belong to a different account than the signed-in browser.
    from flask import current_app
    from . import receipt_storage
    try:
        receipt_storage.purge_account(current_app, user_id)
    except (receipt_storage.StorageError, OSError, TimeoutError):
        return {"ok": False, "errors": ["Could not clear private receipt storage. Please retry account deletion."]}
    firebase_delete_result = delete_firebase_auth_user(user.get("firebase_uid"))
    if not firebase_delete_result.get("ok"):
        print(
            "[account_delete] Firebase Auth user deletion skipped or failed for "
            f"user_id={user_id}: {firebase_delete_result.get('code', 'unknown')}"
        )
    payload["users"] = [
        item
        for item in payload.get("users", [])
        if str(item.get("user_id") or "") != user_id
    ]
    save_users(payload)
    delete_user_avatar(user)
    delete_user_workspace(user_id)
    sign_out_user()
    return {"ok": True, "user": deleted_user}


def find_user_by_account_delete_token(payload, token):
    for user in payload.get("users", []):
        account_delete = user.get("account_delete") if isinstance(user, dict) else None

        if not isinstance(account_delete, dict):
            continue

        expires_at = parse_iso_datetime(account_delete.get("expires_at"))
        if not expires_at or expires_at < datetime.utcnow():
            continue

        token_hash = str(account_delete.get("token_hash") or "")
        if token_hash and check_password_hash(token_hash, token):
            return user

    return None


def delete_user_workspace(user_id):
    user_id = safe_user_id(user_id)

    if not user_id:
        return False

    try:
        base = USER_DATA_DIR.resolve()
        target = (USER_DATA_DIR / user_id).resolve()

        if target == base or base not in target.parents or not target.exists():
            return False

        shutil.rmtree(target)
        return True
    except Exception:
        return False


def delete_user_avatar(user):
    avatar_path = str((user or {}).get("avatar_path") or "").strip()

    if not avatar_path:
        return False

    try:
        avatar_file = (AVATAR_UPLOAD_DIR / Path(avatar_path).name).resolve()
        upload_dir = AVATAR_UPLOAD_DIR.resolve()

        if upload_dir not in avatar_file.parents or not avatar_file.exists():
            return False

        avatar_file.unlink()
        return True
    except Exception:
        return False


def request_two_factor_recovery(user_id):
    """Create an email token to verify disabling two-factor authentication."""
    user_id = str(user_id or "").strip()

    if not user_id:
        return {"ok": False, "errors": ["Sign in before requesting a two-factor disable verification link."]}

    payload = load_users()
    user = find_user_by_id_in_payload(payload, user_id)

    if not user:
        return {"ok": False, "errors": ["Sign in before requesting a two-factor disable verification link."]}

    if not two_factor_enabled(user):
        return {"ok": False, "errors": ["Two-factor authentication is not enabled for this account."]}

    token = secrets.token_urlsafe(32)
    timestamp = now_iso()
    user["two_factor_recovery"] = {
        # Store only a hash of the one-time recovery token.
        "token_hash": generate_password_hash(token),
        "created_at": timestamp,
        "expires_at": (
            datetime.utcnow().replace(microsecond=0)
            + timedelta(minutes=TWO_FACTOR_RECOVERY_TTL_MINUTES)
        ).isoformat() + "Z",
    }
    user["updated_at"] = timestamp
    save_users(payload)
    return {"ok": True, "sent": True, "token": token, "user": public_user(user)}


def recover_two_factor_with_token(token, password):
    token = str(token or "").strip()
    password = str(password or "")
    errors = []

    if not token:
        errors.append("Two-factor disable verification link is missing. Request a new verification email.")

    if errors:
        return {"ok": False, "errors": errors}

    payload = load_users()
    user = find_user_by_two_factor_recovery_token(payload, token)

    if not user:
        return {
            "ok": False,
            "errors": ["That two-factor disable verification link is invalid or expired. Request a new verification email."],
        }

    requires_local_password = str(user.get("auth_provider") or "local").strip().lower() != "firebase"
    if requires_local_password and not password:
        return {"ok": False, "errors": ["Current password is required to disable two-factor authentication."]}

    if requires_local_password and not check_password_hash(str(user.get("password_hash") or ""), password):
        return {"ok": False, "errors": ["Enter the current password for this account to disable two-factor authentication."]}

    user.pop("two_factor", None)
    user.pop("two_factor_setup", None)
    user.pop("two_factor_recovery", None)
    user["updated_at"] = now_iso()
    save_users(payload)
    sign_out_user()
    return {"ok": True, "user": public_user(user)}


def admin_disable_two_factor_for_identity(identity, allow_non_admin=False, reason="", actor="local_admin_script"):
    """Disable two-factor authentication from a local admin-only recovery path."""
    identity = str(identity or "").strip()

    if not identity:
        return {"ok": False, "errors": ["Enter the account email or username to unlock."]}

    payload = load_users()
    user = find_user_by_identity_in_payload(payload, identity)

    if not user:
        return {"ok": False, "errors": [f"No account was found for {identity}."]}

    if not is_admin_user(user) and not allow_non_admin:
        return {
            "ok": False,
            "errors": [
                (
                    "Refusing to disable two-factor authentication for a non-admin account. "
                    "Pass --allow-non-admin only when you intentionally want to unlock that user."
                )
            ],
            "user": public_user(user),
        }

    had_two_factor_state = any(
        key in user
        for key in ("two_factor", "two_factor_setup", "two_factor_recovery")
    )

    if not had_two_factor_state:
        return {"ok": True, "changed": False, "user": public_user(user)}

    timestamp = now_iso()
    user.pop("two_factor", None)
    user.pop("two_factor_setup", None)
    user.pop("two_factor_recovery", None)
    user["two_factor_disabled_by_admin_at"] = timestamp
    user["two_factor_disabled_by_admin_actor"] = str(actor or "local_admin_script").strip() or "local_admin_script"
    user["two_factor_disabled_by_admin_reason"] = str(reason or "").strip()
    user["updated_at"] = timestamp
    save_users(payload)
    return {"ok": True, "changed": True, "user": public_user(user)}


def public_two_factor_recovery_user(token):
    token = str(token or "").strip()

    if not token:
        return None

    return public_user(find_user_by_two_factor_recovery_token(load_users(), token))


def find_user_by_two_factor_recovery_token(payload, token):
    for user in payload.get("users", []):
        recovery = user.get("two_factor_recovery") if isinstance(user, dict) else None

        if not isinstance(recovery, dict):
            continue

        expires_at = parse_iso_datetime(recovery.get("expires_at"))
        if not expires_at or expires_at < datetime.utcnow():
            continue

        token_hash = str(recovery.get("token_hash") or "")
        if token_hash and check_password_hash(token_hash, token):
            return user

    return None


def two_factor_enabled(user):
    two_factor = user.get("two_factor") if isinstance(user, dict) else None
    return isinstance(two_factor, dict) and bool(two_factor.get("enabled"))


def two_factor_setup_confirmation_pending(user):
    two_factor = user.get("two_factor") if isinstance(user, dict) else None
    return (
        isinstance(two_factor, dict)
        and bool(two_factor.get("enabled"))
        and bool(two_factor.get("setup_confirmation_required"))
    )


def has_pending_two_factor_setup(user):
    setup = user.get("two_factor_setup") if isinstance(user, dict) else None
    return isinstance(setup, dict) and bool(setup.get("secret")) and not two_factor_enabled(user)


def is_current_two_factor_setup(user):
    if not has_pending_two_factor_setup(user):
        return False
    if not has_request_context():
        return True
    setup_id = hashlib.sha256(user["two_factor_setup"]["secret"].encode()).hexdigest()
    return secrets.compare_digest(setup_id, session.get("two_factor_setup_id", ""))


def pending_two_factor_setup(user_id):
    user = find_user_by_id(user_id)
    # Other sessions can see setup progress, but only the initiating session gets the QR/key.
    if not is_current_two_factor_setup(user):
        return None

    setup = user["two_factor_setup"]
    otpauth_uri = totp_uri(setup.get("secret", ""), user.get("username") or user.get("email"), ISSUER_NAME)

    return {
        "secret": setup.get("secret", ""),
        "otpauth_uri": otpauth_uri,
        "qr_data_uri": totp_qr_data_uri(otpauth_uri),
        "issuer": ISSUER_NAME,
        "account_name": user.get("username") or user.get("email") or "account",
    }


@_users_registry_write_lock()
def start_two_factor_setup(user_id):
    payload = load_users()
    user = find_user_by_id_in_payload(payload, user_id)

    if not user:
        return {"ok": False, "errors": ["Sign in again before setting up two-factor authentication."]}

    if two_factor_enabled(user):
        return {"ok": False, "errors": ["Two-factor authentication is already enabled."]}

    if has_pending_two_factor_setup(user):
        return {"ok": False, "errors": ["Setup is already in progress. Finish or cancel it before starting again."]}

    secret = generate_totp_secret()
    user["two_factor_setup"] = {
        "secret": secret,
        "created_at": now_iso(),
    }
    user["updated_at"] = now_iso()
    save_users(payload)
    if has_request_context():
        # Bind the signed session to this enrollment without putting the key in the cookie.
        session["two_factor_setup_id"] = hashlib.sha256(secret.encode()).hexdigest()

    return {
        "ok": True,
        "setup": pending_two_factor_setup(user_id),
    }


@_users_registry_write_lock()
def enable_two_factor(user_id, code):
    payload = load_users()
    user = find_user_by_id_in_payload(payload, user_id)
    setup = user.get("two_factor_setup") if isinstance(user, dict) else None

    if not user:
        return {"ok": False, "errors": ["Sign in again before enabling two-factor authentication."]}

    if two_factor_enabled(user):
        return {"ok": False, "errors": ["Two-factor authentication is already enabled."]}

    if not is_current_two_factor_setup(user):
        return {"ok": False, "errors": ["Complete setup in the browser where you started it."]}

    if not verify_totp_code(setup["secret"], code):
        return {"ok": False, "errors": ["That authenticator code did not match. Try the current 6-digit code."]}

    backup_codes = generate_backup_codes()
    user["two_factor"] = {
        "enabled": True,
        "secret": setup["secret"],
        "enabled_at": now_iso(),
        "setup_confirmation_required": True,
        "setup_confirmed_at": "",
        "backup_codes": hash_backup_codes(backup_codes),
        "trusted_devices": [],
    }
    user.pop("two_factor_setup", None)
    user["updated_at"] = now_iso()
    save_users(payload)
    if has_request_context():
        session.pop("two_factor_setup_id", None)

    return {"ok": True, "backup_codes": backup_codes, "user": public_user(user)}


@_users_registry_write_lock()
def cancel_two_factor_setup(user_id):
    payload = load_users()
    user = find_user_by_id_in_payload(payload, user_id)

    if not user:
        return {"ok": False, "errors": ["Sign in again before changing two-factor authentication."]}

    user.pop("two_factor_setup", None)
    user["updated_at"] = now_iso()
    save_users(payload)
    if has_request_context():
        session.pop("two_factor_setup_id", None)
    return {"ok": True}


def complete_two_factor_sign_in(code, remember_device=False):
    user_id = session.get("pending_2fa_user_id")

    if not user_id:
        return {"ok": False, "errors": ["Sign in with your password before entering a two-factor code."]}

    payload = load_users()
    user = find_user_by_id_in_payload(payload, user_id)

    if not account_can_sign_in(user) or not two_factor_enabled(user):
        session.pop("pending_2fa_user_id", None)
        session.pop("pending_2fa_context", None)
        return {"ok": False, "errors": ["Two-factor verification is no longer available. Sign in again."]}

    verified = verify_user_two_factor_code(user, code)

    if not verified:
        save_users(payload)
        return {"ok": False, "errors": ["That two-factor code did not match."]}

    trust_token = ""
    if remember_device:
        trust_token = add_trusted_two_factor_device(user)

    timestamp = now_iso()
    two_factor = user.get("two_factor") if isinstance(user.get("two_factor"), dict) else {}
    if isinstance(two_factor, dict) and two_factor.get("setup_confirmation_required"):
        two_factor["setup_confirmation_required"] = False
        two_factor["setup_confirmed_at"] = timestamp
    user["last_login_at"] = timestamp
    user["updated_at"] = timestamp
    save_users(payload)
    set_signed_in_session(user)
    return {"ok": True, "user": public_user(user), "trust_token": trust_token}


def cancel_two_factor_sign_in():
    session.pop("pending_2fa_user_id", None)
    session.pop("pending_2fa_provider", None)
    session.pop("pending_2fa_context", None)
    return {"ok": True}


@_users_registry_write_lock()
def disable_two_factor(user_id, password, code):
    payload = load_users()
    user = find_user_by_id_in_payload(payload, user_id)

    if not user:
        return {"ok": False, "errors": ["Sign in again before disabling two-factor authentication."]}

    requires_local_password = str(user.get("auth_provider") or "local").strip().lower() != "firebase"
    if requires_local_password and not check_password_hash(str(user.get("password_hash") or ""), str(password or "")):
        return {"ok": False, "errors": ["Enter your current password to disable two-factor authentication."]}

    if not two_factor_enabled(user):
        user.pop("two_factor_setup", None)
        save_users(payload)
        return {"ok": True, "user": public_user(user)}

    if not verify_user_two_factor_code(user, code):
        save_users(payload)
        return {"ok": False, "errors": ["Enter a valid authenticator or backup code to disable two-factor authentication."]}

    user.pop("two_factor", None)
    user.pop("two_factor_setup", None)
    user["updated_at"] = now_iso()
    save_users(payload)
    return {"ok": True, "user": public_user(user)}


@_users_registry_write_lock()
def regenerate_two_factor_backup_codes(user_id, password, code):
    payload = load_users()
    user = find_user_by_id_in_payload(payload, user_id)

    if not user:
        return {"ok": False, "errors": ["Sign in again before regenerating backup codes."]}

    requires_local_password = str(user.get("auth_provider") or "local").strip().lower() != "firebase"
    if requires_local_password and not check_password_hash(str(user.get("password_hash") or ""), str(password or "")):
        return {"ok": False, "errors": ["Enter your current password to regenerate backup codes."]}

    if not two_factor_enabled(user):
        return {"ok": False, "errors": ["Enable two-factor authentication before generating backup codes."]}

    if not verify_user_two_factor_code(user, code):
        save_users(payload)
        return {"ok": False, "errors": ["Enter a valid authenticator or backup code to regenerate backup codes."]}

    backup_codes = generate_backup_codes()
    user["two_factor"]["backup_codes"] = hash_backup_codes(backup_codes)
    user["updated_at"] = now_iso()
    save_users(payload)
    return {"ok": True, "backup_codes": backup_codes, "user": public_user(user)}


def verify_user_two_factor_code(user, code):
    two_factor = user.get("two_factor") if isinstance(user, dict) else None

    if not isinstance(two_factor, dict) or not two_factor.get("enabled"):
        return False

    if verify_totp_code(two_factor.get("secret", ""), code):
        return True

    return verify_backup_code(two_factor, code, now_iso())


def add_trusted_two_factor_device(user):
    token = secrets.token_urlsafe(32)
    expires_at = (
        datetime.utcnow().replace(microsecond=0)
        + timedelta(days=TWO_FACTOR_TRUST_DAYS)
    ).isoformat() + "Z"

    two_factor = user.setdefault("two_factor", {})
    devices = purge_expired_trusted_devices(two_factor.get("trusted_devices", []))
    devices.append({
        "token_hash": generate_password_hash(token),
        "created_at": now_iso(),
        "expires_at": expires_at,
    })
    two_factor["trusted_devices"] = devices[-10:]
    return f"{user.get('user_id', '')}:{token}"


def verify_trusted_two_factor_device(user, trusted_device_token):
    if not trusted_device_token or not two_factor_enabled(user):
        return False

    user_id, sep, token = str(trusted_device_token or "").partition(":")

    if sep != ":" or user_id != str(user.get("user_id") or "") or not token:
        return False

    two_factor = user.get("two_factor", {})
    devices = purge_expired_trusted_devices(two_factor.get("trusted_devices", []))
    changed = len(devices) != len(two_factor.get("trusted_devices", []))
    matched = False

    for device in devices:
        token_hash = str(device.get("token_hash") or "")
        if token_hash and check_password_hash(token_hash, token):
            matched = True
            break

    if changed:
        payload = load_users()
        stored_user = find_user_by_id_in_payload(payload, user.get("user_id"))
        if stored_user and two_factor_enabled(stored_user):
            stored_user["two_factor"]["trusted_devices"] = devices
            save_users(payload)

    return matched


def purge_expired_trusted_devices(devices):
    now = datetime.utcnow()
    kept = []

    for device in devices if isinstance(devices, list) else []:
        expires_at = parse_iso_datetime(device.get("expires_at"))
        if expires_at and expires_at >= now:
            kept.append(device)

    return kept


def find_user_by_id_in_payload(payload, user_id):
    user_id = str(user_id or "")
    return next(
        (user for user in payload.get("users", []) if str(user.get("user_id")) == user_id),
        None,
    )


def sign_out_user():
    session.pop("verification_user_id", None)
    session.pop("verification_csrf", None)
    session.pop("verification_notice", None)
    session.pop("user_id", None)
    session.pop("is_guest", None)
    session.pop("guest_session_id", None)
    session.pop("firebase_uid", None)
    session.pop("email", None)
    session.pop("display_name", None)
    session.pop("picture", None)
    session.pop("provider", None)
    session.pop("is_admin", None)
    session.pop("pending_2fa_user_id", None)
    session.pop("pending_2fa_provider", None)
    session.pop("pending_2fa_context", None)
    session.pop("two_factor_recovery_link", None)
    session.pop("account_delete_link", None)
    session.pop("account_verification_link", None)
    session.pop("phone_verification_code", None)


def update_user_profile(
    user_id,
    username,
    email,
    password="",
    confirm_password="",
    avatar_file=None,
    phone="",
    first_name="",
    last_name="",
    remove_avatar=False,
):
    payload = load_users()
    user = next((item for item in payload["users"] if item.get("user_id") == user_id), None)

    if not user:
        return {"ok": False, "errors": ["Sign in again before editing your profile."]}

    errors = validate_account_fields(
        username,
        email,
        password,
        confirm_password,
        require_password=False,
        phone=phone,
    )
    first_name = str(first_name or "").strip()
    last_name = str(last_name or "").strip()
    username = str(username or "").strip()
    email = str(email or "").strip()
    phone = normalize_phone_for_storage(phone)
    phone_keys = phone_lookup_candidates(phone)

    for existing in payload["users"]:
        if existing.get("user_id") == user_id:
            continue
        if normalize_identity(existing.get("username")) == normalize_identity(username):
            errors.append("That username is already in use.")
        if normalize_identity(existing.get("email")) == normalize_identity(email):
            errors.append("That email is already in use.")
        if phone_keys and phone_lookup_candidates(existing.get("phone")) & phone_keys:
            errors.append("That phone number is already in use.")

    if errors:
        return {"ok": False, "errors": errors}

    if normalize_email_key(user.get("email")) != normalize_email_key(email):
        return {"ok": False, "errors": ["Your verified sign-in address cannot be changed in Profile."]}
    previous_phone = str(user.get("phone") or "")
    avatar_result = save_avatar_upload(avatar_file, user_id)
    if not avatar_result.get("ok"):
        return {"ok": False, "errors": avatar_result.get("errors", ["Avatar upload failed."])}

    user["first_name"] = first_name
    user["last_name"] = last_name
    user["username"] = username
    user["email"] = email
    user["phone"] = phone
    if password:
        user["password_hash"] = generate_password_hash(password)
    if avatar_result.get("avatar_path"):
        delete_user_avatar(user)
        user["avatar_path"] = avatar_result["avatar_path"]
    elif remove_avatar:
        delete_user_avatar(user)
        user["avatar_path"] = ""
    if phone != previous_phone:
        user.pop("phone_verified_at", None)
        user.pop("phone_verification", None)
    user["updated_at"] = now_iso()
    save_users(payload)
    return {"ok": True, "user": public_user(user)}


def recipe_pdf_preferences(user_id, patch=None):
    """Read or conditionally update this account's preview and print options."""
    payload = load_users()
    user = find_user_by_id_in_payload(payload, user_id)
    if not user:
        return {"ok": False, "error": "Sign in to sync PDF settings."}, 401

    stored = user.get("recipe_pdf_preferences", {})
    revision = stored.get("revision", 0)
    options = {key: stored.get(key, default) for key, default in DEFAULT_RECIPE_PDF_PREFERENCES.items()}
    if patch is not None:
        changes = patch.get("changes") if isinstance(patch, dict) else None
        if (not isinstance(changes, dict) or not changes
                or set(patch) != {"revision", "changes"}
                or type(patch["revision"]) is not int or patch["revision"] < 0
                or any(key not in options or not isinstance(value, bool) for key, value in changes.items())):
            return {"ok": False, "error": "Invalid PDF settings."}, 400
        if patch["revision"] != revision:
            return {"ok": False, "preferences": options, "revision": revision}, 409
        options.update(changes)
        revision += 1
        user["recipe_pdf_preferences"] = {**options, "revision": revision}
        user["updated_at"] = now_iso()
        try:
            save_users(payload)
        except (AccountRegistryConflictError, _account_runtime_storage().AccountRuntimeConflictError):
            # The account store also checks its own revision across processes.
            latest, status = recipe_pdf_preferences(user_id)
            if status != 200:
                return latest, status
            return {**latest, "ok": False}, 409
    return {"ok": True, "preferences": options, "revision": revision}, 200


@_users_registry_write_lock()
def update_notification_settings(
    user_id,
    enabled=None,
    preferences=None,
    browser_subscription=None,
    browser_permission=None,
    device_info=None,
    weekly_schedule=None,
    monthly_schedule=None,
    quarterly_schedule=None,
    yearly_schedule=None,
    semiannual_schedule=None,
    biweekly_schedule=None,
    daily_schedule=None,
    custom_schedule=None,
    custom_summary=None,
    pantry_keep_reminder_hours=None,
    summary_failure_email_retry=None,
    summary_email_failure_push_retry=None,
    summary_phone_failure_email_retry=None,
):
    payload = load_users()
    user = find_user_by_id_in_payload(payload, user_id)

    if not user:
        return {"ok": False, "errors": ["Sign in again before editing notification settings."]}

    from . import spending_summaries as summaries
    choices = {
        "custom_spending": custom_schedule,
        "daily_spending": daily_schedule,
        "weekly_spending": weekly_schedule,
        "biweekly_spending": biweekly_schedule,
        "monthly_spending": monthly_schedule,
        "quarterly_spending": quarterly_schedule,
        "semiannual_spending": semiannual_schedule,
        "yearly_spending": yearly_schedule,
    }
    was_on = {key: _push_configured(user, key) for key in choices}
    if enabled is not None and not isinstance(enabled, bool):
        return {"ok": False, "errors": ["Choose whether to enable notifications."]}
    if summary_failure_email_retry is not None:
        if not custom_schedules.valid_email_retry(summary_failure_email_retry):
            return {"ok": False, "errors": ["Choose a valid number of email retries and wait time."]}
        previous_retry = custom_schedules.email_retry(user)
        user["summary_failure_email_retry"] = summary_failure_email_retry.copy()
    if summary_email_failure_push_retry is not None:
        if not custom_schedules.valid_email_retry(summary_email_failure_push_retry):
            return {"ok": False, "errors": ["Choose a valid number of push retries and wait time."]}
        previous_push_retry = custom_schedules.email_push_retry(user)
        user["summary_email_failure_push_retry"] = summary_email_failure_push_retry.copy()
    if summary_phone_failure_email_retry is not None:
        if not custom_schedules.valid_email_retry(summary_phone_failure_email_retry):
            return {"ok": False, "errors": ["Choose a valid retry count and wait time for phone alert emails."]}
        previous_followup_retry = custom_schedules.phone_failure_email_retry(user)
        user["summary_phone_failure_email_retry"] = summary_phone_failure_email_retry.copy()
    if pantry_keep_reminder_hours is not None:
        if not valid_keep_reminder_hours(pantry_keep_reminder_hours):
            return {"ok": False, "errors": ["Choose a valid Pantry reminder time."]}
        user["pantry_keep_reminder_hours"] = pantry_keep_reminder_hours
    if preferences is not None:
        if not isinstance(preferences, dict) or any(
            key not in DEFAULT_NOTIFICATION_PREFERENCES or not isinstance(value, bool)
            for key, value in preferences.items()
        ):
            return {"ok": False, "errors": ["Invalid notification preferences."]}
        # A different device may have edited other categories since this panel opened.
        merged = normalize_notification_preferences(user.get("notification_preferences"))
        merged.update(preferences)
        user["notification_preferences"] = merged

    if enabled is not None:
        user["notifications_enabled"] = enabled

        if user["notifications_enabled"]:
            ensure_user_notification_topic_fields(user)

    explicit_legacy = custom_schedule is not None or (preferences and "custom_spending" in preferences)
    if explicit_legacy and (custom_summary is not None or custom_schedules.FIELD in user):
        return {"ok": False, "status": 409, "errors": ["Reload Settings to manage individual summaries."]}
    draft_scope = None
    try:
        now = datetime.now(timezone.utc)
        if custom_summary is not None:
            if isinstance(custom_summary, dict) and custom_summary.get("action") == "create" and "draft_key" in custom_summary:
                custom_summary = dict(custom_summary)
                draft_scope = custom_push_history.draft_scope(custom_summary.pop("draft_key"))
            changed_id = custom_schedules.change(user, custom_summary, now)
        if enabled and not was_on["custom_spending"]:
            for item in user.get(custom_schedules.FIELD, []):
                if item["enabled"]:
                    custom_schedules.restart(item, now)
    except custom_schedules.Conflict as exc:
        return {"ok": False, "status": 409, "errors": [str(exc)]}
    except ValueError as exc:
        return {"ok": False, "errors": [str(exc)]}

    for report in summaries.REPORTS:
        if report is summaries.custom_spending and custom_schedules.FIELD in user:
            continue
        key = report.PREFERENCE
        selection = choices[key]
        previous = user.get(key + "_schedule") or {}
        active = _push_configured(user, key)
        if selection is None:
            if not active or (was_on[key] and previous):
                continue
            selection = summaries.options(report, previous) if previous else report.DEFAULT
        try:
            user[key + "_schedule"] = summaries.make_schedule(report, selection, previous, datetime.now(timezone.utc))
        except ValueError as exc:
            return {"ok": False, "errors": [str(exc)]}

    timestamp = now_iso()

    if browser_permission is not None:
        user["browser_notification_permission"] = str(browser_permission or "").strip().lower()

    if isinstance(browser_subscription, dict) and browser_subscription.get("endpoint"):
        user["browser_push_subscription"] = browser_subscription
        user["browser_push_subscription_updated_at"] = timestamp
        upsert_notification_device(user, "browser", "Browser", "Connected", timestamp)
    elif user.get("notifications_enabled") and str(browser_permission or "").strip().lower() == "denied":
        upsert_notification_device(user, "browser", "Browser", "Not Connected", timestamp)
    elif user.get("notifications_enabled") and browser_permission is not None:
        upsert_notification_device(user, "browser", "Browser", "Pending", timestamp)

    if isinstance(device_info, dict):
        device_key = normalize_notification_device_key(device_info.get("key") or device_info.get("type"))
        device_name = str(device_info.get("name") or "").strip()
        if device_key:
            upsert_notification_device(
                user,
                device_key,
                device_name or device_key.title(),
                device_info.get("status") or "Pending",
                timestamp,
            )

    user["updated_at"] = now_iso()
    save_users(payload)
    changes = preferences or {}
    stop_email = changes.get("summary_failure_email") is False or changes.get("all_notifications") is False
    stop_phone = stop_email or enabled is False or changes.get("summary_email_failure_push") is False
    if stop_phone or changes.get("summary_phone_failure_email") is False:
        custom_push_history.cancel_phone_failure_emails(user_id)
    elif summary_phone_failure_email_retry is not None and previous_followup_retry != summary_phone_failure_email_retry:
        custom_push_history.reschedule_alert_retries(
            user_id, custom_schedules.email_retry_delays(previous_followup_retry),
            custom_schedules.email_retry_delays(summary_phone_failure_email_retry), phone_failure=True)
    if stop_phone:
        custom_push_history.cancel_email_failure_pushes(user_id)
    elif summary_email_failure_push_retry is not None and previous_push_retry != summary_email_failure_push_retry:
        custom_push_history.reschedule_alert_retries(
            user_id, custom_schedules.email_retry_delays(previous_push_retry),
            custom_schedules.email_retry_delays(summary_email_failure_push_retry), push=True)
    if stop_email:
        custom_push_history.clear_failure_email(user_id)
    elif summary_failure_email_retry is not None and previous_retry != summary_failure_email_retry:
        custom_push_history.reschedule_alert_retries(
            user_id, custom_schedules.email_retry_delays(previous_retry),
            custom_schedules.email_retry_delays(summary_failure_email_retry))
    if draft_scope:
        custom_push_history.attach_draft(user_id, draft_scope, changed_id)
    elif custom_summary and custom_summary["action"] == "delete":
        custom_push_history.remove(user_id, changed_id)
    return {"ok": True, "user": public_user(user)}


@_users_registry_write_lock()
def start_device_notification_subscription(user_id, device_type):
    payload = load_users()
    user = find_user_by_id_in_payload(payload, user_id)

    if not user:
        return {"ok": False, "errors": ["Sign in again before connecting notifications."]}

    topic = ensure_user_notification_topic_fields(user)
    user["notifications_enabled"] = True
    device_key = normalize_notification_device_key(device_type)
    device_name = {
        "iphone": "iPhone",
        "android": "Android",
        "browser": "Browser",
    }.get(device_key, "Device")

    if device_key:
        upsert_notification_device(user, device_key, device_name, "Pending", now_iso())

    user["updated_at"] = now_iso()
    save_users(payload)
    return {
        "ok": True,
        "user": public_user(user),
        "topic": topic,
        "deep_link": ntfy_deep_link(topic),
        "history_url": ntfy_subscription_url(topic),
    }


@_users_registry_write_lock()
def record_notification_sent(user_id, timestamp=None, *, test=False, summary_sent=None, custom_id=None,
                             custom_revision=None):
    # Delivery can take several seconds. Record it against the latest account settings.
    payload = load_users()
    user = find_user_by_id_in_payload(payload, user_id)

    if not user:
        return

    timestamp = timestamp or now_iso()
    if test:
        user["last_test_notification"] = timestamp
    if summary_sent:
        key, delivered = summary_sent
        if custom_id:
            entry = custom_schedules.lookup(user, custom_id)
            schedule = entry and entry["schedule"]
            if entry and custom_revision is not None and entry["revision"] != custom_revision:
                schedule = None
        else:
            schedule = user.get(key + "_schedule")
        if schedule:
            schedule["last_sent"] = max(schedule["last_sent"], delivered)
    user["last_notification_sent"] = timestamp
    user["updated_at"] = timestamp
    save_users(payload)
    return public_user(user)


SPENDING_PUSH_TAGS = "shopping_cart"


def _publish_push(topic, title, message, tags="", priority=""):
    headers = {"Title": str(title or "Recipe Shopping List").strip() or "Recipe Shopping List"}
    if tags:
        headers["Tags"] = str(tags)
    if priority:
        headers["Priority"] = str(priority)
    response = requests.post(
        f"https://ntfy.sh/{topic}",
        data=str(message or "").encode("utf-8"),
        headers=headers,
        timeout=5,
    )
    response.raise_for_status()


def _email_failure_push(name, retries, reason, *, has_body=True, test=False):
    title = ("[Test] " if test else "") + "AI Pantry | Summary email failed"
    attempts = retries + 1
    count = "1 attempt" if attempts == 1 else f"{attempts} attempts"
    action = "to resend" if has_body else "for details"
    message = (f"Email for “{name}” failed after {count}. {reason}\n"
               f"Open Settings → Notifications → Email history {action}.")
    return title, message, "warning"


def send_test_email_failure_push(user_id):
    """Send a sample directly to this account, without creating a failure or scheduling retries."""
    user = find_user_by_id(user_id)
    if not account_can_sign_in(user):
        return {"ok": False, "status": 403, "error": "Sign in again before testing push notifications."}
    topic = notification_topic(user)
    if not notifications_enabled(user) or not topic:
        return {"ok": False, "status": 409, "error": "Enable push and connect your phone before sending a test."}

    limited = custom_push_history.reserve_summary_test(user_id, channel="push")
    if limited:
        if limited.get("throttled"):
            return {**limited, "status": 429, "error": "A test push was just requested. Please wait before trying again."}
        return {"ok": False, "status": 503, "error": "Test push is temporarily unavailable. Try again later."}

    name = "Evening check-in"
    title, message, tags = _email_failure_push(
        name, custom_schedules.email_retry(user)["count"],
        "The mail server rejected the request (SMTP 554).", test=True)
    wait = custom_push_history.SUMMARY_TEST_WAIT
    try:
        with custom_push_history.email_push_attempt(user_id, name, title, message):
            _publish_push(topic, title, message, tags)
    except requests.HTTPError:
        return {"ok": False, "status": 502, "retry_after": wait,
                "error": "The push service rejected the test. Check your phone setup and try again."}
    except Exception:
        return {"ok": False, "status": 502, "retry_after": wait,
                "error": "Couldn’t confirm the test push. Check your phone before trying again."}
    recorded = record_notification_sent(user_id, test=True)
    return {"ok": True, "preview": {"title": title, "message": message}, "retry_after": wait,
            "last_test_notification_label": (recorded or {}).get("last_test_notification_label")}


def resend_email_failure_push(user_id, attempt_id):
    """Replay just the failed phone alert. Do not resend the email or change the summary."""
    with custom_push_history.failure_email_lock(user_id):
        user = find_user_by_id(user_id)
        if not account_can_sign_in(user):
            return {"ok": False, "status": 401, "error": "Sign in again before resending."}
        topic = notification_topic(user)
        if not notifications_enabled(user) or not topic:
            return {"ok": False, "status": 409, "error": "Enable push and connect your phone before resending."}

        source = custom_push_history.email_push_resend_source(
            user_id, attempt_id, str(user.get("email") or "").strip())
        if not source or (source["summary_id"] and not custom_schedules.lookup(user, source["summary_id"])):
            return {"ok": False, "status": 404, "error": "This push is no longer available."}
        test = source["summary_id"] is None
        if test:
            limited = custom_push_history.reserve_summary_test(user_id, channel="push")
            if limited:
                if limited.get("throttled"):
                    return {**limited, "status": 429, "error": "A test push was just requested."}
                return {"ok": False, "status": 503, "error": "Test push is temporarily unavailable."}

        row_id = custom_push_history.claim_email_push_resend(user_id, source)
        try:
            with custom_push_history.email_push_outcome(user_id, row_id, resend=source):
                _publish_push(topic, source["title"], source["message"], "warning")
        except requests.HTTPError:
            return {"ok": False, "status": 502, "error": "The push service rejected the resend. Check the latest attempt."}
        except Exception as exc:
            if custom_push_history.could_not_connect(exc):
                return {"ok": False, "status": 502, "error": "Couldn’t connect to the push service. Check the latest attempt."}
            return {"ok": False, "status": 502, "error": "Resend unconfirmed. Check your phone before trying again."}

        record_notification_sent(user_id, test=test)
        return {"ok": True, "attempt_id": row_id}


@_users_registry_write_lock()
def resolve_failed_email_push(user_id, item, result, now):
    """Use the latest settings, even when the user edited them during the ntfy request."""
    user = find_user_by_id(user_id)
    if not summary_email_failure_push_enabled(user):
        return False
    delays = custom_schedules.email_retry_delays(custom_schedules.email_push_retry(user))
    index = item["tries"]
    if result["retryable"] and index < len(delays):
        custom_push_history.retry_email_failure_push(user_id, item, now + timedelta(minutes=delays[index]))
        return True
    if index <= len(delays):
        custom_push_history.mark_final_email_push_failure(
            user_id, item, result["attempt_id"], len(delays),
            email_on_failure=summary_phone_failure_email_enabled(user) and user["email"].strip() == item["recipient"])
    return False


@_users_registry_write_lock()
def reserve_phone_failure_email(user_id, failure):
    """Recheck consent, address and summary immediately before claiming the email."""
    user = find_user_by_id(user_id)
    entry = custom_schedules.lookup(user, failure["summary_id"]) if summary_phone_failure_email_enabled(user) else None
    eligible = bool(entry and user["email"].strip() == failure["recipient"] and not failure["superseded"])
    if custom_push_history.claim_phone_failure_email(user_id, failure["id"], eligible=eligible):
        return user, entry


@_users_registry_write_lock()
def schedule_phone_failure_email_retry(user_id, push_id, row_id, recipient, summary_id, number, now, reason):
    """Read edits made during SMTP and record the rejection with its next deadline."""
    user = find_user_by_id(user_id)
    retry_at = None
    if (summary_phone_failure_email_enabled(user) and user["email"].strip() == recipient
            and custom_schedules.lookup(user, summary_id)):
        delays = custom_schedules.email_retry_delays(custom_schedules.phone_failure_email_retry(user))
        if number < len(delays):
            retry_at = (now.astimezone(timezone.utc) + timedelta(minutes=delays[number])).isoformat()
    custom_push_history.finish_phone_failure_email(user_id, push_id, row_id, "failed", reason, retry_at=retry_at)


@_users_registry_write_lock()
def reserve_phone_failure_email_retry(user_id, item):
    """Recheck consent, ownership, the retry limit and the parent alert before each retry."""
    user = find_user_by_id(user_id)
    eligible = (summary_phone_failure_email_enabled(user) and user["email"].strip() == item["recipient"]
                and not item["superseded"] and not item["retried"] and item["body"]
                and item["retry_number"] < custom_schedules.phone_failure_email_retry(user)["count"]
                and custom_schedules.lookup(user, item["summary_id"]) is not None)
    return custom_push_history.claim_phone_failure_email_retry(user_id, item, eligible=eligible)


def send_email_failure_push(user_id, item):
    """Use the existing phone subscription without starting another summary/email cycle."""
    user = find_user_by_id(user_id)
    if (not summary_email_failure_push_enabled(user) or user["email"].strip() != item["recipient"]
            or item["tries"] > custom_schedules.email_push_retry(user)["count"]
            or not custom_schedules.lookup(user, item["summary_id"])):
        return {"skipped": True}

    name = item["summary_name"]
    title, message, tags = _email_failure_push(name, item["retry_limit"], item["reason"], has_body=item["has_body"])
    try:
        with custom_push_history.email_push_attempt(user_id, name, title, message, item=item) as attempt_id:
            _publish_push(notification_topic(user), title, message, tags)
    except requests.HTTPError as exc:
        code = exc.response.status_code if exc.response is not None else None
        return {"attempt_id": attempt_id, "retryable": code == 429 or (code is not None and 500 <= code < 600)}
    except (requests.RequestException, TimeoutError, ConnectionError) as exc:
        return {"attempt_id": attempt_id, "retryable": custom_push_history.could_not_connect(exc)}
    record_notification_sent(user_id)
    return {"ok": True}


def send_user_notification(
    user_id,
    title,
    message,
    preference_key="",
    tags="",
    priority="",
    *,
    summary_delivery=None,
    custom_entry=None,
    custom_delivery=None,
):
    payload = load_users()
    user = find_user_by_id_in_payload(payload, user_id)

    if not user:
        return {"ok": False, "error": "User was not found."}

    # A summary may have been disabled or rescheduled while its totals were loading.
    if summary_delivery:
        current = (custom_schedules.lookup(user, custom_entry["id"]) if custom_entry
                   else user.get(preference_key + "_schedule"))
        if not account_can_sign_in(user) or current != (custom_entry or summary_delivery[0]):
            return {"ok": False, "skipped": True, "reason": "schedule_changed"}
    if not notification_preference_enabled(user, preference_key):
        return {"ok": False, "skipped": True, "reason": "notifications_disabled"}

    topic = notification_topic(user) or notification_topic(ensure_user_ntfy_topic(user_id))
    if not topic:
        return {"ok": False, "skipped": True, "reason": "missing_topic"}

    try:
        summary_id = custom_entry["id"] if custom_entry else None
        with custom_push_history.attempt(
            user_id, summary_id, "scheduled", title, message,
            scheduled_for=summary_delivery[1] if custom_entry and summary_delivery else None,
            revision=custom_entry["revision"] if custom_entry else None, delivery=custom_delivery,
            email_on_failure=bool(custom_delivery and summary_failure_email_enabled(user)),
        ):
            _publish_push(topic, title, message, tags, priority)
    except Exception:
        return {"ok": False, "error": "The notification could not be sent."}

    if summary_delivery:
        recorded = record_notification_sent(
            user_id, summary_sent=(preference_key, summary_delivery[1]),
            custom_id=custom_entry["id"] if custom_entry else None,
            custom_revision=custom_entry["revision"] if custom_entry else None)
        return {"ok": True, "user": recorded}
    return {"ok": True, "user": record_notification_sent(user_id)}


@_users_registry_write_lock()
def reserve_summary_failure_email(user_id, failure, now):
    """Serialize schedule changes with the queue claim, releasing the lock before SMTP."""
    user = find_user_by_id(user_id)
    if not summary_failure_email_enabled(user):
        custom_push_history.clear_failure_email(user_id)
        return None
    entry = custom_schedules.lookup(user, failure["summary_id"])
    if not entry:
        custom_push_history.clear_failure_email(user_id, failure["failure_id"])
        return None
    delays = custom_schedules.email_retry_delays(custom_schedules.email_retry(user))
    if custom_push_history.claim_failure_email(user_id, failure, now, delays):
        return user, entry
    return None


def resend_custom_notification(user_id, summary_id, attempt_id):
    """Send only the saved snapshot to the current account's connected devices."""
    from . import custom_spending, spending_summaries

    with spending_summaries.delivery_lock(user_id, custom_spending, timeout_seconds=2):
        user = find_user_by_id(user_id)
        if not user or not account_can_sign_in(user):
            return {"ok": False, "status": 401, "error": "Sign in again before resending."}
        entry = custom_schedules.lookup(user, summary_id)
        if not entry:
            return {"ok": False, "status": 404, "error": "This summary is no longer available."}
        # Like Send test, one explicit send does not turn on a paused schedule.
        topic = notification_topic(user)
        if not notifications_enabled(user) or not topic:
            return {"ok": False, "status": 409, "error": "Enable push and connect your phone before resending."}

        claim = custom_push_history.claim_resend(user_id, summary_id, attempt_id)
        if not claim:
            return {"ok": False, "status": 404, "error": "This notification is no longer available."}
        row_id, source = claim
        try:
            with custom_push_history.outcome(user_id, row_id):
                _publish_push(topic, source["title"], source["message"], SPENDING_PUSH_TAGS)
        except requests.HTTPError:
            return {"ok": False, "status": 502, "error": "ntfy rejected the resend. Check the latest attempt."}
        except (requests.RequestException, TimeoutError, ConnectionError):
            return {"ok": False, "status": 502, "error": "Resend unconfirmed. Check your phone before trying again."}
        except Exception:
            return {"ok": False, "status": 502, "error": "Resend failed. Check the latest attempt."}

        # Satisfy only the original scheduled occurrence, never today's unrelated send.
        if source["kind"] == "scheduled" and source["scheduled_for"]:
            record_notification_sent(user_id, summary_sent=(custom_spending.PREFERENCE, source["scheduled_for"]),
                                     custom_id=summary_id, custom_revision=source["schedule_revision"])
        else:
            record_notification_sent(user_id, test=source["kind"] == "test")
        return {"ok": True, "attempt_id": row_id}


def send_test_notification(user_id, *, custom_push=None, saved=None, draft_scope=None):
    payload = load_users()
    user = find_user_by_id_in_payload(payload, user_id)

    if not user:
        return {"ok": False, "errors": ["Sign in again before testing push notifications."]}

    if not notifications_enabled(user):
        return {"ok": False, "errors": ["Enable push notifications before sending a test notification."]}

    # A manual test, like the generic phone test, does not opt the user into automatic pushes.
    if custom_push is not None:
        if not account_can_sign_in(user) or (saved and custom_schedules.lookup(user, saved["id"]) != saved):
            return {"ok": False, "status": 409, "errors": [custom_schedules.STALE_TEST]}
        topic = notification_topic(user)
        title, message = custom_push
        tags = SPENDING_PUSH_TAGS
    else:
        topic = notification_topic(user) or notification_topic(ensure_user_ntfy_topic(user_id))
        title, message, tags = "Recipe Shopping List", "Test notification from Recipe Shopping List", ""
    if not topic:
        return {"ok": False, "status": 409, "errors": ["Unable to find a notification subscription."]}

    try:
        summary_id = saved["id"] if saved else draft_scope
        with custom_push_history.attempt(user_id, summary_id, "test", title, message):
            _publish_push(topic, title, message, tags)
    except Exception:
        return {"ok": False, "errors": ["The test notification could not be sent. Try again in a moment."]}

    return {"ok": True, "user": record_notification_sent(user_id, test=True)}


def save_avatar_upload(upload, user_id):
    if not upload or not getattr(upload, "filename", ""):
        return {"ok": True, "avatar_path": ""}

    filename = secure_filename(upload.filename or "")
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""

    if extension not in ALLOWED_AVATAR_EXTENSIONS:
        return {
            "ok": False,
            "errors": ["Avatar must be a PNG, JPG, JPEG, or WEBP image."],
        }

    AVATAR_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    stored_name = f"{secure_filename(str(user_id))}_{uuid.uuid4().hex[:10]}.{extension}"
    upload.save(AVATAR_UPLOAD_DIR / stored_name)
    return {
        "ok": True,
        "avatar_path": f"uploads/avatars/{stored_name}",
    }
