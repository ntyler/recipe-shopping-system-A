"""Rate-limited email challenges for pending registrations."""
import math
import os
import re
import secrets
from datetime import datetime, timedelta

import requests
from flask import has_request_context, request
from werkzeug.security import generate_password_hash

from PushShoppingList.services import admin_support_service as support
from PushShoppingList.services import email_service as mail
from PushShoppingList.services import firebase_auth_service as firebase
from PushShoppingList.services import user_account_service as accounts

RESEND_SECONDS = 60
AUDIT_ACTION = "verification_requested"
UNAVAILABLE = "We couldn't send the email. Try again later or contact support."


def retry_after(user):
    requested = accounts.parse_iso_datetime(user.get("verification_requested_at"))
    if not requested:
        return 0
    elapsed = (datetime.utcnow() - requested).total_seconds()
    return max(0, math.ceil(RESEND_SECONDS - elapsed))


def local_base():
    configured = (os.getenv("SHOPPING_APP_ACCOUNT_LINK_BASE_URL")
                  or os.getenv("SHOPPING_APP_PASSWORD_RESET_BASE_URL") or "").strip().rstrip("/")
    if configured:
        return configured
    # Never use an arbitrary Host header for emailed links.
    if has_request_context() and request.host in ("127.0.0.1:5083", "localhost:5083"):
        return request.host_url.rstrip("/")
    return ""


def admin_resend_available(user):
    if accounts.account_status(user) != accounts.PENDING_EMAIL or not mail.password_reset_email_configured():
        return False
    if user.get("auth_provider") == "firebase":
        return bool(user.get("firebase_uid") and not user.get("verification_change_email"))
    return bool(local_base())


def _firebase_send(token, email, change):
    body = {"requestType": "VERIFY_EMAIL", "idToken": token}
    if change:
        body.update(requestType="VERIFY_AND_CHANGE_EMAIL", newEmail=change)
    else:
        body["email"] = email
    response = requests.post(
        "https://identitytoolkit.googleapis.com/v1/accounts:sendOobCode",
        params={"key": firebase.firebase_web_config()["apiKey"]},
        json=body, timeout=10, allow_redirects=False,
    )
    return response.status_code == 200


def _admin_link(user):
    from firebase_admin import auth

    app, result = firebase.firebase_admin_app()
    if not result.get("ok"):
        return ""
    record = auth.get_user(user["firebase_uid"], app=app)
    if (record.disabled or record.email_verified
            or accounts.normalize_email_key(record.email) != accounts.normalize_email_key(user["email"])):
        return ""
    return auth.generate_email_verification_link(record.email, app=app)


def request_email(uid, *, token="", change="", actor=None, reason="", local_token=""):
    """Reserve the cooldown under the registry lock, then release it before delivery."""
    with accounts._users_registry_write_lock():
        payload = accounts.load_users()
        user = accounts.find_user_by_id_in_payload(payload, uid)
        if not user or accounts.account_status(user) != accounts.PENDING_EMAIL:
            return {"ok": False, "errors": ["Sign in again to check your email."]}
        is_firebase = user.get("auth_provider") == "firebase"
        if actor is not None:
            if not (support.active_admin(actor) and reason.strip() and admin_resend_available(user)):
                return {"ok": False, "errors": ["Verification resend is unavailable for this account."]}
        elif is_firebase and not token:
            return {"ok": False, "errors": ["Please sign in again."]}
        remaining = retry_after(user)
        if remaining:
            return {"ok": False, "status": 429, "retry_after": remaining,
                    "errors": ["Please wait before requesting another email."]}
        previous = user.copy()
        if change:
            if (not isinstance(change, str) or len(change) > 254
                    or not re.fullmatch(r"[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+", change)
                    or any(accounts.normalize_email_key(row.get("email")) == accounts.normalize_email_key(change)
                           for row in payload["users"])):
                return {"ok": False, "errors": ["Try a different email address or sign in again."]}
            # Only a verified claim for this UID or the matching local code can commit a correction.
            user["verification_change_email"] = change
        change = user.get("verification_change_email") or ""
        user["verification_requested_at"] = datetime.utcnow().isoformat() + "Z"
        if not is_firebase and not local_token:
            local_token = secrets.token_urlsafe(32)
            user["account_verification"] = {
                "token_hash": generate_password_hash(local_token),
                "created_at": user["verification_requested_at"],
                "expires_at": (datetime.utcnow() + timedelta(hours=accounts.ACCOUNT_VERIFICATION_TTL_HOURS)).isoformat() + "Z",
            }
        if actor is not None:
            support.record_support_access(actor, user, reason, action=AUDIT_ACTION)
        accounts.save_users(payload)

    try:
        if is_firebase and actor is None:
            sent = _firebase_send(token, user["email"], change)
        else:
            link = _admin_link(user) if is_firebase else (
                f"{local_base()}/account/verify#{local_token}" if local_base() else ""
            )
            recipient = {**user, "email": change or user["email"]}
            sent = link and mail.send_account_verification_email(recipient, link).get("ok")
    except Exception:
        # Provider exceptions may include credentials, URLs or addresses.
        sent = False
    if not sent:
        # Keep a working link and address if the replacement could not be sent.
        # Retain the cooldown and never overwrite a concurrent activation.
        if change or not is_firebase:
            with accounts._users_registry_write_lock():
                payload = accounts.load_users()
                current = accounts.find_user_by_id_in_payload(payload, uid)
                if (current and accounts.account_status(current) == accounts.PENDING_EMAIL
                        and current.get("verification_requested_at") == user["verification_requested_at"]):
                    for key in ("verification_change_email", "account_verification"):
                        if key in previous:
                            current[key] = previous[key]
                        else:
                            current.pop(key, None)
                    accounts.save_users(payload)
        return {"ok": False, "status": 503, "retry_after": RESEND_SECONDS, "errors": [UNAVAILABLE]}
    return {"ok": True, "message": "Verification email sent.", "retry_after": RESEND_SECONDS}
