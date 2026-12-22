"""Read models for the administrator directory. Never serialize account records."""
import re
import secrets
from collections import Counter

from flask import session

from PushShoppingList.services import admin_support_service as support
from PushShoppingList.services import feedback_service as feedback
from PushShoppingList.services import email_verification_service as verification
from PushShoppingList.services import user_account_service as accounts


def csrf_token():
    return session.setdefault("admin_csrf", secrets.token_urlsafe(32))


def valid_token(value):
    token = session.get("admin_csrf")
    return bool(token and isinstance(value, str) and value.isascii() and secrets.compare_digest(token, value))


def ticket_counts():
    submitted, pending, assigned = Counter(), Counter(), Counter()
    for item in feedback.load_feedback_payload()["feedback"]:
        requester = item["user"]["user_id"]
        submitted[requester] += 1
        if item["status"] not in {"Resolved", "Closed"}:
            pending[requester] += 1
            assigned[item["assigned_to"]] += 1
    return submitted, pending, assigned


def activity(owner, target=None):
    events = []
    for entry in reversed(support.load_audit_entries(strict=True)):
        action = entry.get("action")
        if target and entry.get("target_user_id") != target:
            continue
        if action == support.ADMIN_ACCESS_AUDIT_ACTION and owner:
            label = "Admin granted" if entry.get("admin_access_enabled") else "Admin revoked"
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
            "actor": row["admin_email"] if owner else row["admin_public_email"],
            "reason": row["reason"],
            "before": entry.get("previous_access", []) if owner else [],
            "after": entry.get("current_access", []) if owner else [],
        })
    return sorted(events, key=lambda event: event["at"], reverse=True)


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
        rows.append(row)
    return {"users": rows, "owner": owner, "events": activity(owner)}
