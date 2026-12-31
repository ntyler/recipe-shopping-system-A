"""Read models for the administrator directory. Never serialize account records."""
import hmac
import re
import secrets
from collections import Counter

from flask import current_app, session

from PushShoppingList.services import admin_support_service as support
from PushShoppingList.services import entitlement_service as access
from PushShoppingList.services import feedback_service as feedback
from PushShoppingList.services import email_verification_service as verification
from PushShoppingList.services import user_account_service as accounts
from PushShoppingList.services import openai_usage_service as usage
from PushShoppingList.services import subscription_service as subscriptions
from PushShoppingList.services import device_status_service as devices


def csrf_token():
    return session.setdefault("admin_csrf", secrets.token_urlsafe(32))


def valid_token(value):
    token = session.get("admin_csrf")
    return bool(token and isinstance(value, str) and value.isascii() and secrets.compare_digest(token, value))


def filter_reference(actor, kind, value):
    """Keep email addresses and device/session identifiers out of account preferences."""
    secret = current_app.secret_key
    key = secret.encode() if isinstance(secret, str) else secret
    label = f"directory:{actor['user_id']}:{kind}:{value}".encode()
    return hmac.digest(key, label, "sha256")[:16].hex()


def ticket_counts():
    submitted, pending, assigned = Counter(), Counter(), Counter()
    for item in feedback.load_feedback_payload()["feedback"]:
        requester = item["user"]["user_id"]
        submitted[requester] += 1
        if item["status"] not in {"Resolved", "Closed"}:
            pending[requester] += 1
            assigned[item["assigned_to"]] += 1
    return submitted, pending, assigned


def _access_labels(value):
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, list):
        return [label for label in value if isinstance(label, str)]
    return []


def activity(owner, target=None):
    events = []
    for entry in reversed(support.load_audit_entries(strict=True)):
        action = entry.get("action")
        if target and entry.get("target_user_id") != target:
            continue
        if action == support.ADMIN_ACCESS_AUDIT_ACTION and owner:
            label = "Admin granted" if entry.get("admin_access_enabled") else "Admin revoked"
        elif owner and action in (access.SWITCH, access.GRANT, access.REVOKE):
            label = {access.SWITCH: "Testing plan changed", access.GRANT: "Plan testing granted",
                     access.REVOKE: "Plan testing revoked"}[action]
        elif action == support.AUDIT_ACTION:
            label = "Account reviewed"
        elif action == verification.AUDIT_ACTION:
            label = "Verification requested"
        elif action == support.GUEST_DEMO_CLEANUP_AUDIT_ACTION:
            label = "Guest cleanup"
        else:
            continue
        row = support.audit_entry_for_render(entry)
        events.append({
            "at": row["timestamp"], "action": label, "target": row["target_email"],
            "target_id": row["target_user_id"],
            "actor": row["admin_email"] if owner else row["admin_public_email"],
            "reason": row["reason"],
            "before": _access_labels(entry.get("previous_access")) if owner else [],
            "after": _access_labels(entry.get("current_access")) if owner else [],
        })
    return sorted(events, key=lambda event: event["at"], reverse=True)


def review_summary(selected):
    """Read the selected account after self-access or an audited administrator review."""
    uid = selected["user_id"]
    summary = {
        "account": selected,
        "membership": subscriptions.membership_for_user(accounts.find_user_by_id(uid)),
        "usage": None, "devices": None,
    }
    try:
        # The normal dashboard creates a workspace on first access. Support must be read-only.
        path = support.USER_DATA_DIR / support.safe_user_id(uid) / "openai_usage.json"
        records = usage.load_openai_usage_payload(path, user_id=uid)["records"]
        month = usage.current_month_key()
        recent = [item for item in records if item.get("month") == month]
        counts = usage.openai_activity_counts(recent)
        summary["usage"] = {
            "month": month, "imports": counts["recipe_imports"], "scans": counts["pantry_scans"],
            "requests": sum(item.get("recordType") != usage.APP_ACTIVITY_RECORD_TYPE for item in recent),
        }
    except (OSError, RuntimeError, ValueError, TypeError):
        pass  # An unavailable ledger is different from zero activity.
    try:
        summary["devices"] = [
            {key: event.get(key) for key in ("device_label", "activity_label", "last_active_at",
                                             "timestamp", "matched_identity_from_device")}
            for event in devices.device_status_summary(limit=devices.DEVICE_STATUS_MAX_EVENTS)
            if event.get("user_id") == uid and not event.get("guest_session_id")
        ]
    except (OSError, RuntimeError, ValueError, TypeError):
        pass
    return summary


def directory(actor):
    if not support.active_admin(actor):
        raise PermissionError()
    owner = accounts.can_manage_admin_access(actor)
    try:
        counts = ticket_counts()
    except feedback.FeedbackUnavailable:
        counts = None
    rows = []
    for user in accounts.load_users()["users"]:
        if not support.registered_account(user):
            continue
        info = support.safe_account_summary(user)
        uid = info["user_id"]
        sources = support.access_sources(user)
        me = uid == actor["user_id"]
        active = info["account_status"] == "active"
        pending = info["account_status"] == accounts.PENDING_EMAIL
        if pending:
            sources = ["User"]
        action = ""
        if owner and not me and not info["admin_access_locked"]:
            if info["admin_access_enabled"]:
                action = "revoke"
            elif active and not info["is_admin"]:
                action = "grant"
        avatar = str(user.get("avatar_path") or "")
        row = {
            "id": uid, "name": info["display_name"] or info["username"] or info["email"],
            "email": info["email"], "me": me, "sources": sources, "action": action,
            "avatar": avatar if re.fullmatch(r"uploads/avatars/[\w-]+\.(?:jpg|jpeg|webp|png)", avatar, re.I) else "",
            # Show inactive grants so owners can still find and revoke them.
            "active": active, "status": info["account_status"], "admin": sources != ["User"],
            "state": "pending" if pending else "active" if active else "inactive",
            "verified_at": user.get("email_verified_at", "") if info["email_verified"] else "",
            "requested_at": user.get("verification_requested_at", ""),
            "can_resend": pending and verification.admin_resend_available(user),
            "verified": info["email_verified"], "mfa": info["two_factor_enabled"],
            "created": info["created_at"], "login": info["last_sign_in_at"],
            "submitted": counts[0][uid] if counts else None,
            "pending": counts[1][uid] if counts else None,
            "assigned": counts[2][uid] if counts else None,
        }
        if owner and info["admin_access_enabled"]:
            row["granted"] = user.get("admin_access_updated_at") or ""
            row["grantor"] = user.get("admin_access_updated_by_email") or ""
        row["unlimited"] = bool(access.capability(user))
        if me and row["unlimited"]:
            policy = access.current_policy(uid)
            if policy:
                row["effective"] = access.plans()[policy["plan"]]
        if owner and not me and not info["admin_access_locked"]:
            if user.get("plan_testing_grant"):
                row["testing_action"] = "revoke_testing"
            elif support.active_admin(user):
                row["testing_action"] = "grant_testing"
        rows.append(row)
    events = activity(owner)
    actors = {event["actor"] for event in events if event["actor"]}
    return {"users": rows, "owner": owner, "events": events,
            "actor_refs": {name: filter_reference(actor, "actor", name) for name in actors}}
