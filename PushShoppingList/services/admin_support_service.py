import json
import os
import uuid
from datetime import datetime
from pathlib import Path

from PushShoppingList.services.email_service import send_admin_support_access_email
from PushShoppingList.services import application_data_service
from PushShoppingList.services import guest_session_service
from PushShoppingList.services import user_account_service as accounts
from PushShoppingList.services import guest_purge_service, guest_json_cleanup_service
from PushShoppingList.services.storage_service import USER_DATA_DIR
from PushShoppingList.services.storage_service import safe_user_id
from PushShoppingList.services.user_account_service import display_datetime
from PushShoppingList.services.user_account_service import can_manage_admin_access
from PushShoppingList.services.user_account_service import get_public_support_identity
from PushShoppingList.services.user_account_service import is_admin_user
from PushShoppingList.services.user_account_service import is_owner_admin_user
from PushShoppingList.services.user_account_service import load_users
from PushShoppingList.services.user_account_service import public_user
from PushShoppingList.services.user_account_service import save_users
from PushShoppingList.services import durable_document_runtime_service as durable_runtime


PACKAGE_DIR = Path(__file__).resolve().parent.parent
ADMIN_SUPPORT_AUDIT_FILE = Path(
    os.getenv("SHOPPING_APP_ADMIN_SUPPORT_AUDIT_FILE", PACKAGE_DIR / "admin_support_audit.json")
)
AUDIT_ACTION = "view_account_support_record"
ADMIN_ACCESS_AUDIT_ACTION = "update_admin_access"
GUEST_DEMO_CLEANUP_AUDIT_ACTION = "delete_expired_guest_demo_sessions"


def now_iso():
    return datetime.utcnow().replace(microsecond=0).isoformat() + "Z"


def load_audit_entries(*, strict=False):
    def legacy_loader():
        try:
            return json.loads(ADMIN_SUPPORT_AUDIT_FILE.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError):
            # Keep account notices from breaking unrelated pages, but never
            # overwrite unreadable history on an administrative action.
            if strict:
                raise
            return []

    payload = durable_runtime.load_json_document(
        legacy_loader,
        domain="audit",
        document_key="admin_support",
        source_key="admin_audit",
        source_ref="admin_audit",
        workspace_id=durable_runtime.GLOBAL_WORKSPACE_ID,
        workspace_type=durable_runtime.GLOBAL_WORKSPACE_TYPE,
        subject_id=durable_runtime.GLOBAL_SUBJECT_ID,
    )

    entries = payload.get("entries") if isinstance(payload, dict) else payload
    if not isinstance(entries, list):
        if strict:
            raise ValueError("Invalid administrator audit history.")
        return []

    return [
        entry
        for entry in entries
        if isinstance(entry, dict) and entry.get("audit_id")
    ]


def save_audit_entries(entries):
    return durable_runtime.save_json_document(
        {"entries": entries},
        lambda value: durable_runtime.atomic_write_json(
            ADMIN_SUPPORT_AUDIT_FILE, value
        ),
        domain="audit",
        document_key="admin_support",
        source_key="admin_audit",
        source_ref="admin_audit",
        workspace_id=durable_runtime.GLOBAL_WORKSPACE_ID,
        workspace_type=durable_runtime.GLOBAL_WORKSPACE_TYPE,
        subject_id=durable_runtime.GLOBAL_SUBJECT_ID,
    )


def append_audit_entry(entry):
    # Serialize the entire read/append/write with permission changes, including
    # support reviews and cleanup events from other requests.
    with accounts._users_registry_write_lock():
        entries = load_audit_entries(strict=True)
        entries.append(entry)
        save_audit_entries(entries)
    return entry


def recent_support_audit_entries(limit=20):
    entries = sorted(
        [
            (index, entry)
            for index, entry in enumerate(load_audit_entries())
            if str(entry.get("action") or "") == AUDIT_ACTION
        ],
        key=lambda item: (str(item[1].get("timestamp") or ""), item[0]),
        reverse=True,
    )
    return [audit_entry_for_render(entry) for _index, entry in entries[:limit]]


def recent_admin_access_audit_entries(limit=20):
    entries = sorted(
        [
            (index, entry)
            for index, entry in enumerate(load_audit_entries())
            if str(entry.get("action") or "") == ADMIN_ACCESS_AUDIT_ACTION
        ],
        key=lambda item: (str(item[1].get("timestamp") or ""), item[0]),
        reverse=True,
    )
    return [admin_access_audit_entry_for_render(entry) for _index, entry in entries[:limit]]


def support_access_notices_for_user(user, limit=2):
    user_id = str((user or {}).get("user_id") or "").strip()
    email = str((user or {}).get("email") or "").strip().lower()

    if not user_id and not email:
        return []

    notices = []
    for index, entry in enumerate(load_audit_entries()):
        if str(entry.get("action") or "") != AUDIT_ACTION:
            continue

        target_user_id = str(entry.get("target_user_id") or "").strip()
        target_email = str(entry.get("target_email") or "").strip().lower()
        # An address can be reassigned. Only fall back to it for legacy notices with no target ID.
        if target_user_id:
            if target_user_id != user_id:
                continue
        elif not email or target_email != email:
            continue
        notices.append((index, audit_entry_for_render(entry)))

    sorted_notices = sorted(
        notices,
        key=lambda item: (str(item[1].get("timestamp") or ""), item[0]),
        reverse=True,
    )
    if limit is None:
        return [notice for _index, notice in sorted_notices]

    return [notice for _index, notice in sorted_notices[:limit]]


def audit_entry_for_render(entry):
    actor_uid = str(entry.get("actorUid") or entry.get("admin_user_id") or "")
    actor_private_email = str(
        entry.get("actorPrivateEmail")
        or entry.get("actorEmail")
        or entry.get("admin_email")
        or ""
    )
    actor_public_email = str(
        entry.get("actorPublicEmail")
        or get_public_support_identity(actor_private_email)
    )
    created_at = str(entry.get("createdAt") or entry.get("timestamp") or "")
    target_user_email = str(entry.get("targetUserEmail") or entry.get("target_email") or "")

    return {
        "audit_id": str(entry.get("audit_id") or ""),
        "action": str(entry.get("action") or ""),
        "timestamp": created_at,
        "timestamp_label": display_datetime(created_at) or created_at,
        "createdAt": created_at,
        "actorUid": actor_uid,
        "actorPrivateEmail": actor_private_email,
        "actorPublicEmail": actor_public_email,
        "admin_user_id": actor_uid,
        "admin_email": actor_private_email,
        "admin_public_email": actor_public_email,
        "target_user_id": str(entry.get("target_user_id") or ""),
        "target_email": target_user_email,
        "targetUserEmail": target_user_email,
        "reason": str(entry.get("reason") or ""),
    }


def admin_access_audit_entry_for_render(entry):
    rendered = audit_entry_for_render(entry)
    enabled = bool(entry.get("admin_access_enabled"))
    rendered.update({
        "admin_access_enabled": enabled,
        "admin_access_action": "Granted" if enabled else "Revoked",
    })
    return rendered


def registered_account(user):
    return bool(
        user and user.get("user_id") and not user.get("is_guest")
        and not user.get("is_guest_demo")
        and user.get("auth_provider") not in {"guest", "guest_demo"}
    )


def active_admin(user):
    return registered_account(user) and accounts.account_status(user) == "active" and is_admin_user(user)


def support_users():
    rows = [
        safe_account_summary(user)
        for user in load_users().get("users", [])
        if registered_account(user)
    ]
    rows = [row for row in rows if row.get("user_id")]
    return sorted(
        rows,
        key=lambda row: (
            str(row.get("email") or "").lower(),
            str(row.get("display_name") or "").lower(),
        ),
    )


def find_support_target(target_user_id):
    target_user_id = str(target_user_id or "").strip()

    if not target_user_id:
        return None

    for user in load_users().get("users", []):
        if registered_account(user) and str(user.get("user_id") or "").strip() == target_user_id:
            return user

    return None


def safe_account_summary(user):
    public = public_user(user) or {}
    admin_access_enabled = bool(public.get("admin_access_enabled"))
    admin_access_locked = bool(public.get("admin_access_locked"))
    return {
        "user_id": str(public.get("user_id") or ""),
        "display_name": str(public.get("display_name") or ""),
        "username": str(public.get("username") or ""),
        "email": str(public.get("email") or ""),
        "auth_provider": str(public.get("auth_provider") or ""),
        "provider_label": str(public.get("provider_label") or public.get("provider") or ""),
        "role": str(public.get("role") or "User"),
        "is_admin": bool(public.get("is_admin")),
        "admin_access_enabled": admin_access_enabled,
        "admin_access_locked": admin_access_locked,
        "admin_access_label": admin_access_label(public),
        "account_status": str(public.get("account_status") or "active"),
        "email_verified": bool(public.get("email_verified")),
        "phone_verified": bool(public.get("phone_verified")),
        "notifications_enabled": bool(public.get("notifications_enabled")),
        "two_factor_enabled": bool(public.get("two_factor_enabled")),
        "two_factor_backup_codes_remaining": int(public.get("two_factor_backup_codes_remaining") or 0),
        "created_at": str(public.get("created_at") or ""),
        "created_at_label": str(public.get("created_at_label") or public.get("created_at") or ""),
        "last_sign_in_at": str(public.get("last_sign_in_at") or ""),
        "last_sign_in_at_label": str(public.get("last_sign_in_at_label") or public.get("last_sign_in_at") or ""),
    }


def admin_access_label(user):
    if bool((user or {}).get("admin_access_locked")):
        return "Main admin"

    if bool((user or {}).get("admin_access_enabled")):
        return "Granted admin"

    if bool((user or {}).get("is_admin")):
        return "Configured admin"

    return "User"


def support_workspace_summary(user_id):
    user_id = safe_user_id(user_id)

    if not user_id:
        return {
            "workspace_exists": False,
            "saved_recipe_files": 0,
            "uploaded_files": 0,
        }

    root = USER_DATA_DIR / user_id
    data_root = root / "recipe-extractor" / "data"

    return {
        "workspace_exists": root.exists(),
        "saved_recipe_files": count_files(data_root / "output", "*.json"),
        "uploaded_files": count_files(data_root / "uploads", "*"),
    }


def count_files(root, pattern):
    if not root.exists():
        return 0

    try:
        return sum(1 for path in root.glob(pattern) if path.is_file())
    except OSError:
        return 0


def safe_account_detail(user):
    detail = safe_account_summary(user)
    detail["workspace"] = support_workspace_summary(user.get("user_id"))
    return detail


def record_support_access(admin_user, target_user, reason, *, action=AUDIT_ACTION, change=None):
    actor_private_email = str((admin_user or {}).get("email") or "")
    created_at = now_iso()
    target_user_email = str((target_user or {}).get("email") or "")
    entry = {
        "audit_id": uuid.uuid4().hex,
        "action": action,
        "timestamp": created_at,
        "createdAt": created_at,
        "actorUid": str((admin_user or {}).get("user_id") or ""),
        "actorPrivateEmail": actor_private_email,
        "actorPublicEmail": get_public_support_identity(actor_private_email),
        "admin_user_id": str((admin_user or {}).get("user_id") or ""),
        "admin_email": actor_private_email,
        "target_user_id": str((target_user or {}).get("user_id") or ""),
        "target_email": target_user_email,
        "targetUserEmail": target_user_email,
        "reason": normalize_reason(reason),
    }
    if change:
        entry["previous_access"], entry["current_access"] = [change[0]], [change[1]]
    return append_audit_entry(entry)


def access_sources(user):
    sources = []
    if is_owner_admin_user(user):
        sources.append("Main Admin")
    if accounts.is_support_admin_email(user.get("email")):
        sources.append("Configured Admin")
    if accounts.admin_access_enabled(user):
        sources.append("Granted Admin")
    return sources or ["User"]


def record_admin_access_change(admin_user, target_user, enabled, reason, previous):
    actor_private_email = str((admin_user or {}).get("email") or "")
    created_at = now_iso()
    target_user_email = str((target_user or {}).get("email") or "")
    entry = {
        "audit_id": uuid.uuid4().hex,
        "action": ADMIN_ACCESS_AUDIT_ACTION,
        "timestamp": created_at,
        "createdAt": created_at,
        "actorUid": str((admin_user or {}).get("user_id") or ""),
        "actorPrivateEmail": actor_private_email,
        "actorPublicEmail": get_public_support_identity(actor_private_email),
        "admin_user_id": str((admin_user or {}).get("user_id") or ""),
        "admin_email": actor_private_email,
        "target_user_id": str((target_user or {}).get("user_id") or ""),
        "target_email": target_user_email,
        "targetUserEmail": target_user_email,
        "admin_access_enabled": bool(enabled),
        "reason": reason,
        "previous_access": previous,
        "current_access": access_sources(target_user),
    }
    return append_audit_entry(entry)


def record_expired_guest_demo_cleanup(admin_user, cleanup_result):
    actor_private_email = str((admin_user or {}).get("email") or "")
    created_at = now_iso()
    deleted_count = int((cleanup_result or {}).get("deleted_count") or 0)
    guest_session_ids = [
        str(guest_id)
        for guest_id in (cleanup_result or {}).get("guest_session_ids", [])
        if str(guest_id)
    ]
    entry = {
        "audit_id": uuid.uuid4().hex,
        "action": GUEST_DEMO_CLEANUP_AUDIT_ACTION,
        "timestamp": created_at,
        "createdAt": created_at,
        "actorUid": str((admin_user or {}).get("user_id") or ""),
        "actorPrivateEmail": actor_private_email,
        "actorPublicEmail": get_public_support_identity(actor_private_email),
        "admin_user_id": str((admin_user or {}).get("user_id") or ""),
        "admin_email": actor_private_email,
        "target_user_id": "",
        "target_email": "",
        "targetUserEmail": "",
        "deleted_count": deleted_count,
        "category": cleanup_result.get("category", "expired"),
        "processed": cleanup_result.get("processed_count", deleted_count),
        "skipped_count": cleanup_result.get("protected_count", 0),
        "review_count": cleanup_result.get("review_count", 0),
        "failed_count": cleanup_result.get("failure_count", 0),
        "retry_count": len(cleanup_result.get("retryable_failures", ())),
        **cleanup_result.get("deleted_counts", {}),
        "ok": bool(cleanup_result.get("ok")),
        "guest_session_ids": guest_session_ids,
        "reason": (f"Guest cleanup completed for {deleted_count} identities."
                   if cleanup_result.get("ok") else "Guest cleanup incomplete. Review the remaining data."),
    }
    return append_audit_entry(entry)


def normalize_reason(reason):
    return str(reason or "").strip()[:300]


def open_admin_support_record(admin_user, target_user_id, reason):
    if not active_admin(admin_user):
        return {
            "ok": False,
            "errors": ["Admin access is required."],
        }

    target_user = find_support_target(target_user_id)
    if not target_user:
        return {
            "ok": False,
            "errors": ["Choose a user account to review."],
        }

    # Use the authenticated actor and resolved registry entry for both JSON and legacy reviews.
    if admin_user.get("user_id") and admin_user["user_id"] == target_user["user_id"]:
        return {"ok": True, "selected_user": safe_account_detail(target_user)}

    reason = normalize_reason(reason)
    if not reason:
        return {"ok": False, "errors": ["Enter a support reason before opening a user account record."]}

    audit_entry = record_support_access(admin_user, target_user, reason)
    rendered_audit_entry = audit_entry_for_render(audit_entry)
    email_notice = send_admin_support_access_email(
        target_user,
        admin_user,
        rendered_audit_entry,
    )
    return {
        "ok": True,
        "selected_user": safe_account_detail(target_user),
        "audit_entry": rendered_audit_entry,
        "email_notice": email_notice,
    }


def update_plan_testing(actor, uid, enabled, reason):
    from . import entitlement_service as access
    with accounts._users_registry_write_lock():
        payload = load_users()
        owner = accounts.find_user_by_id_in_payload(payload, actor["user_id"])
        target = accounts.find_user_by_id_in_payload(payload, uid)
        if not active_admin(owner) or not can_manage_admin_access(owner):
            return {"ok": False, "errors": ["Only the main admin can manage plan testing."]}
        if (not registered_account(target) or is_owner_admin_user(target)
                or (enabled and not active_admin(target)) or bool(target.get("plan_testing_grant")) == enabled):
            return {"ok": False, "errors": ["Refresh and select an eligible administrator."]}
        previous = target.copy()
        if enabled:
            target["plan_testing_grant"] = uuid.uuid4().hex
        else:
            target.pop("plan_testing_grant", None)
        save_users(payload)
        try:
            record_support_access(owner, target, reason, action=access.GRANT if enabled else access.REVOKE,
                                  change=("Disabled", access.LABEL) if enabled else (access.LABEL, "Disabled"))
        except Exception:
            latest = load_users()
            stored = accounts.find_user_by_id_in_payload(latest, uid)
            if stored == target:
                stored.clear()
                stored.update(previous)
                save_users(latest)
            raise
        return {"ok": True, "message": "Plan testing granted." if enabled else "Plan testing revoked."}


def update_account_admin_access(admin_user, target_user_id, enabled, reason=""):
    if not active_admin(admin_user) or not can_manage_admin_access(admin_user):
        return {
            "ok": False,
            "errors": ["Only the main admin can manage admin access."],
        }

    with accounts._users_registry_write_lock():
        return _change_grant(admin_user, target_user_id, enabled, normalize_reason(reason))


def _change_grant(admin_user, target_user_id, enabled, reason):
    target_user_id = str(target_user_id or "").strip()
    if not target_user_id:
        return {
            "ok": False,
            "errors": ["Choose a user account before changing admin access."],
        }

    payload = load_users()
    target_user = next(
        (
            user
            for user in payload.get("users", [])
            if str(user.get("user_id") or "").strip() == target_user_id
        ),
        None,
    )
    if not registered_account(target_user):
        return {
            "ok": False,
            "errors": ["Choose a valid user account before changing admin access."],
        }

    if is_owner_admin_user(target_user):
        return {
            "ok": False,
            "errors": ["Main admin access is built in and cannot be changed here."],
            "selected_user": safe_account_detail(target_user),
        }

    if target_user_id == admin_user["user_id"]:
        return {"ok": False, "errors": ["You cannot change your own admin access."]}
    if not reason:
        return {"ok": False, "errors": ["Enter a reason for this access change."]}
    if enabled and accounts.account_status(target_user) != "active":
        return {"ok": False, "errors": ["Only active accounts can be granted admin access."]}
    if enabled and accounts.is_support_admin_email(target_user.get("email")):
        return {"ok": False, "errors": ["This account already has configured admin access."]}
    if accounts.admin_access_enabled(target_user) == enabled:
        return {"ok": False, "errors": ["No change to granted access. Refresh and check the account."]}

    previous = target_user.copy()
    if not enabled:
        target_user.pop("plan_testing_grant", None)
    target_user["admin_access_enabled"] = bool(enabled)
    target_user["admin_access_updated_at"] = now_iso()
    target_user["admin_access_updated_by"] = str((admin_user or {}).get("user_id") or "")
    target_user["admin_access_updated_by_email"] = str((admin_user or {}).get("email") or "")
    save_users(payload)

    try:
        audit_entry = record_admin_access_change(admin_user, target_user, enabled, reason, access_sources(previous))
    except Exception:
        # The registry and audit are separate durable documents. Compensate
        # only if the record still matches the change we just wrote.
        latest = load_users()
        stored = next(u for u in latest["users"] if u["user_id"] == target_user_id)
        if stored == target_user:
            stored.clear()
            stored.update(previous)
            save_users(latest)
        raise
    action = "granted" if enabled else "revoked"
    remains = " Configured admin access remains." if not enabled and is_admin_user(target_user) else ""
    return {
        "ok": True,
        "changed": True,
        "selected_user": safe_account_detail(target_user),
        "audit_entry": admin_access_audit_entry_for_render(audit_entry),
        "message": f"Admin access {action} for {target_user.get('email') or 'that account'}.{remains}",
    }


_GUEST_CLEANUP_BLOCKERS = {
    "guest_migration_unavailable": (
        "The guest database tables or migration records are unavailable. "
        "Check the application database setup and verify the guest session migration."
    ),
    "guest_migration_incomplete": (
        "The database does not cover all guest sessions. Complete and verify the guest session migration."
    ),
    "guest_storage_unavailable": "Could not verify the guest registry or its storage paths. Check storage and refresh.",
    "guest_storage_file": (
        "Guest sessions still use file storage. Verify the migration and switch guest storage to the database."
    ),
    "application_schema_unavailable": "Check that the application database tables are installed and up to date.",
    "recipe_manifest_drift": "The recipe tables have changed. Review the recipe cleanup rules before retrying.",
    "non_atomic_database_layout": "Cleanup requires guest sessions and recipes to use the same database.",
    "job_candidate_discovery_failed": "Check that the jobs database is available and readable.",
    "candidate_preview_failed": "A guest session failed its safety check. Review guest data before retrying.",
    "scope_changed": "The cleanup scope changed. Preview the current data and confirm again.",
    "preview_required": "Preview this cleanup before confirming it.",
    "invalid_guest_expiration": "A guest session has an invalid expiration date. Correct it before retrying.",
}


def _guest_cleanup_blocked(code, *, dry_run, reason=None):
    reason = reason or _GUEST_CLEANUP_BLOCKERS.get(
        code, "Could not verify which guest data can be removed. Check guest storage and refresh."
    )
    return {
        "ok": False,
        "dry_run": dry_run,
        "applied": False,
        "code": code,
        "errors": [reason if dry_run else f"{reason} No sessions were deleted."],
    }


def delete_expired_guest_demo_sessions_for_admin(
    admin_user,
    *,
    dry_run=True,
    authorized=False,
    approval="",
    category="expired",
    expected_scope=None,
    db_path=None,
    recipe_db_path=None,
    jobs_db_path=None,
    guest_base_dir=None,
    at_time=None,
    artifact_deleters=None,
    rq_canceller=None,
    failure_injector=None,
):
    if not is_admin_user(admin_user):
        return {
            "ok": False,
            "errors": ["Admin access is required."],
        }

    try:
        if db_path is None:
            db_path = guest_session_service.guest_session_db_path()
        file_mode = not guest_cleanup_uses_database()
        if file_mode:
            if (guest_session_service.guest_session_backend_mode() == "shadow"
                    or application_data_service.application_schema_available(db_path)):
                return _guest_cleanup_blocked("guest_storage_file", dry_run=dry_run)
            if not Path(db_path).is_file():
                return _guest_cleanup_blocked(
                    "guest_migration_unavailable", dry_run=dry_run,
                    reason="The recipe database is missing. Check the database path and guest database tables.",
                )
    except Exception:
        return _guest_cleanup_blocked("guest_storage_unavailable", dry_run=dry_run)

    if category not in guest_purge_service.BATCH_APPROVALS:
        return _guest_cleanup_blocked("preview_required", dry_run=dry_run)
    if not dry_run and not expected_scope:
        return _guest_cleanup_blocked("preview_required", dry_run=False)
    try:
        cleanup = (guest_json_cleanup_service.purge_expired_sessions if file_mode
                   else guest_purge_service.purge_expired_guest_batch)
        result = cleanup(
            category=category,
            expected_scope=expected_scope,
            dry_run=bool(dry_run),
            authorized=bool(authorized),
            approval=approval,
            db_path=db_path,
            recipe_db_path=recipe_db_path,
            jobs_db_path=jobs_db_path,
            guest_base_dir=guest_base_dir,
            at_time=at_time,
            failure_injector=failure_injector,
            **({} if file_mode else {"artifact_deleters": artifact_deleters, "rq_canceller": rq_canceller}),
        )
    except guest_purge_service.GuestPurgeApprovalError:
        return {
            "ok": False,
            "dry_run": False,
            "applied": False,
            "code": "approval_required",
            "errors": ["Type the exact guest purge approval phrase."],
        }

    if not result.get("ok") and not result.get("applied"):
        code = result.get("code")
        if code == "candidate_preview_failed" and result.get("candidate_code") in _GUEST_CLEANUP_BLOCKERS:
            code = result["candidate_code"]
        return _guest_cleanup_blocked(code, dry_run=dry_run)

    if dry_run:
        eligible_count = int(result.get("eligible_count") or 0)
        return {
            **result,
            "deleted_count": 0,
            "guest_session_ids": [],
            "message": (
                f"Previewed cleanup for {eligible_count} guest{'s' if eligible_count != 1 else ''}. "
                "No data was deleted."
            ),
        }

    audit_entry = (
        record_expired_guest_demo_cleanup(admin_user, result)
        if result.get("applied")
        else None
    )
    deleted_count = int(result.get("deleted_count") or 0)
    if result.get("code") == "json_cleanup_interrupted":
        return {**result, "errors": ["Cleanup was interrupted. Some data may already be removed. "
                                     "Refresh and preview expired sessions again to finish cleanup."]}
    if not result.get("ok"):
        retryable_count = len(result.get("retryable_failures") or [])
        terminal_count = len(result.get("terminal_failures") or [])
        return {
            **result,
            "deleted_count": deleted_count,
            "guest_session_ids": result.get("guest_session_ids", []),
            "audit_entry": audit_entry_for_render(audit_entry) if audit_entry else None,
            "errors": [
                f"Guest cleanup incomplete. {deleted_count} deleted, "
                f"{retryable_count} available to retry, {terminal_count} needing review."
            ],
        }
    return {
        "ok": True,
        "dry_run": False,
        "applied": True,
        "deleted_count": deleted_count,
        "guest_session_ids": result.get("guest_session_ids", []),
        "audit_entry": audit_entry_for_render(audit_entry) if audit_entry else None,
        "message": f"Cleanup complete. Removed data for {deleted_count} guest{'s' if deleted_count != 1 else ''}.",
    }


def guest_cleanup_status_for_admin(admin_user):
    """Expose only counts and safe guidance, never candidate IDs or storage details."""
    try:
        preview = delete_expired_guest_demo_sessions_for_admin(admin_user, dry_run=True)
        if preview.get("ok"):
            return {
                "eligible_count": int(preview["eligible_count"]), "blocker": None,
                "file_cleanup": preview.get("file_cleanup", False),
                "groups": preview.get("groups", {}), "review_count": preview.get("review_count", 0),
                "retry_ids": set(preview.get("discovery", {}).get("retryable_ids", ())),
            }
        reason = preview["errors"][0]
    except Exception:
        # Unavailable guest storage must not take down the other maintenance tools.
        reason = "Could not preview guest cleanup. Check guest storage and refresh."
    return {"eligible_count": None, "blocker": reason}


def guest_cleanup_uses_database():
    return guest_session_service.guest_session_backend_mode() in {"db_preferred", "db_only"}


def guest_storage_summary():
    """Describe storage independently from eligibility, including file-only installs."""
    mode = guest_session_service.guest_session_backend_mode()
    return {"db_preferred": "Database preferred", "db_only": "Database only",
            "shadow": "File and database (shadow)"}.get(mode, "File storage (JSON)")


def scan_guest_orphans():
    # Orphan estimates never authorize deletion of unregistered identities.
    registry = guest_session_service.load_guest_sessions()["guest_sessions"]
    known = {item["id"] for item in registry}
    database = guest_session_service.guest_session_db_path()
    return guest_purge_service.orphan_inventory(database, known)


MAINTENANCE_ACTIONS = {
    "scan_unlinked_pdfs": ("pdf", "Unlinked PDF scan"),
    "delete_unlinked_pdfs": ("pdf", "Unlinked PDF deletion"),
    "test_local_image": ("images", "Local image test"),
    GUEST_DEMO_CLEANUP_AUDIT_ACTION: ("guests", "Guest cleanup"),
}


def record_maintenance(actor, action, result):
    """Store counts and outcomes only. Never retain prompts, filenames, URLs or provider errors."""
    if action not in MAINTENANCE_ACTIONS or not active_admin(actor):
        raise PermissionError()
    append_audit_entry({
        "audit_id": uuid.uuid4().hex, "timestamp": now_iso(), "action": action,
        "admin_user_id": actor["user_id"], "admin_email": actor.get("email", ""),
        "ok": bool(result.get("ok")),
        **{key: int(result[key]) for key in ("unlinked_pdf_count", "deleted_count", "failed_count", "skipped_count")
           if result.get(key) is not None},
    })


def maintenance_history(actor):
    if not active_admin(actor):
        raise PermissionError()
    owner = can_manage_admin_access(actor)
    events = []
    for entry in reversed(load_audit_entries(strict=True)):
        action = entry.get("action")
        if action not in MAINTENANCE_ACTIONS:
            continue
        group, label = MAINTENANCE_ACTIONS[action]
        info = audit_entry_for_render(entry)
        if group == "guests":
            label = {"expired": "Expired guest cleanup", "orphaned": "Orphaned guest cleanup",
                     "retry": "Guest cleanup retry"}.get(entry.get("category"), label)
        events.append({
            "group": group, "label": label, "when": info["timestamp_label"],
            "actor": info["admin_email"] if owner else info["admin_public_email"],
            "ok": entry.get("ok"),
            "unlinked": entry.get("unlinked_pdf_count"),
            "counts": [f"{entry[key]} {title}" for key, title in (
                ("unlinked_pdf_count", "unlinked"), ("deleted_count", "deleted"),
                ("failed_count", "failed"), ("skipped_count", "skipped"),
                ("processed", "processed"), ("review_count", "requiring review"),
                ("retry_count", "to retry"), ("files_deleted", "files removed"),
                ("local_bytes_deleted", "local bytes reclaimed"), ("jobs_deleted", "jobs removed"),
                ("recipe_rows_deleted", "recipe rows removed"),
                ("application_rows_deleted", "application rows removed")) if key in entry],
        })
    return events
