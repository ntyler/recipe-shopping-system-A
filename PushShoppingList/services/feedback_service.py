import json
import os
import re
import uuid
import asyncio
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from threading import RLock

from PushShoppingList.services import feedback_attachments as uploads
from PushShoppingList.services import feedback_intake as intake
from PushShoppingList.services import support_agent as agent
from PushShoppingList.services import user_account_service as accounts
from PushShoppingList.services.user_account_service import SUPPORT_EMAIL
from PushShoppingList.services.user_account_service import get_public_support_identity
from PushShoppingList.services.user_account_service import is_admin_user
from PushShoppingList.services import durable_document_runtime_service as durable_runtime


PACKAGE_DIR = Path(__file__).resolve().parent.parent
FEEDBACK_FILE = Path(os.getenv("SHOPPING_APP_FEEDBACK_FILE", PACKAGE_DIR / "feedback.json"))
FEEDBACK_UPLOAD_DIR = Path(os.getenv("SHOPPING_APP_FEEDBACK_UPLOAD_DIR", uploads.DEFAULT_ROOT))
FEEDBACK_TYPES = list(intake.BY_TYPE)
FEEDBACK_STATUSES = [
    "Submitted", "In Progress", "Awaiting Customer", "Awaiting Support",
    "Resolved", "Closed", "Reopened",
]
LEGACY_STATUS_MAP = {
    "Under Review": "In Progress",
    "Planned": "In Progress",
    "Acknowledged": "In Progress",
    "Investigating": "In Progress",
    "Waiting on User": "Awaiting Customer",
    "Declined": "Closed",
}
FEEDBACK_PRIORITIES = [
    "Low",
    "Normal",
    "High",
    "Critical",
]
TIMELINE_EVENTS = [
    "Priority Changed",
    "Assignment Changed",
    "Escalated to support",
    "AI reply requested",
    "Human takeover",
    agent.HAND_BACK_EVENT,
    "Human support requested",
    "Submitted",
    "Acknowledged",
    "Investigating",
    "Support Update Added",
    "User Comment Added",
    "Resolution Notes Added",
    "Resolved",
    "Reopened",
]
# Feedback is one shared document. Serialize read/modify/write operations across
# Waitress workers so simultaneous submissions cannot claim the same ticket.
_write_lock = RLock()
_pending_ai_requests = set()


def serialize_update(fn):
    @wraps(fn)
    def update(*args, **kwargs):
        with _write_lock:
            return fn(*args, **kwargs)
    return update


def now_iso():
    return datetime.utcnow().isoformat(timespec="microseconds") + "Z"


class FeedbackUnavailable(Exception):
    """An existing ticket file could not be read safely."""


def load_feedback_payload():
    def legacy_loader():
        # Windows cannot replace a JSON file while a thumbnail or thread
        # request has it open. Share the writer lock for just the file read.
        try:
            with _write_lock:
                raw = FEEDBACK_FILE.read_text(encoding="utf-8")
            payload = json.loads(raw)
        except FileNotFoundError:
            return {"feedback": []}
        except (OSError, ValueError) as exc:
            raise FeedbackUnavailable from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("feedback"), list):
            raise FeedbackUnavailable
        return payload

    payload = durable_runtime.load_json_document(
        legacy_loader,
        domain="support",
        document_key="feedback",
        source_key="feedback",
        source_ref="feedback",
        workspace_id=durable_runtime.GLOBAL_WORKSPACE_ID,
        workspace_type=durable_runtime.GLOBAL_WORKSPACE_TYPE,
        subject_id=durable_runtime.GLOBAL_SUBJECT_ID,
    )
    if not isinstance(payload, dict):
        return {"feedback": []}

    return normalize_feedback_payload(payload)


def normalize_feedback_payload(payload):
    result = {
        "feedback": [
            normalize_feedback_record(item)
            for item in payload.get("feedback", [])
            if isinstance(item, dict) and item.get("feedback_id")
        ],
    }
    # Store only non-default preferences in the same serialized document as
    # the events, so a concurrent delivery sees a consistent preference set.
    if payload.get("notification_mutes"):
        result["notification_mutes"] = payload["notification_mutes"]
    if isinstance(payload.get("support_settings"), dict):
        result["support_settings"] = agent.settings(payload)
    return result


def save_feedback_payload(payload):
    normalized = normalize_feedback_payload(payload)
    return durable_runtime.save_json_document(
        normalized,
        lambda value: durable_runtime.atomic_write_json(FEEDBACK_FILE, value),
        domain="support",
        document_key="feedback",
        source_key="feedback",
        source_ref="feedback",
        workspace_id=durable_runtime.GLOBAL_WORKSPACE_ID,
        workspace_type=durable_runtime.GLOBAL_WORKSPACE_TYPE,
        subject_id=durable_runtime.GLOBAL_SUBJECT_ID,
    )


def normalize_feedback_record(item):
    timestamp = str(item.get("created_at") or now_iso())
    status = clean_status(item.get("status")) or "Submitted"
    updated = str(item.get("updated_at") or timestamp)
    timeline = normalize_timeline(item.get("timeline"), status, timestamp)

    def legacy_time(field, event):
        return str(item.get(field) or next(
            (row["timestamp"] for row in reversed(timeline) if row["event"] == event), updated
        ))
    priority = clean_priority(item.get("priority")) or "Normal"
    return {
        "feedback_id": str(item.get("feedback_id") or "").strip(),
        "user": normalize_feedback_user(item.get("user")),
        "created_at": timestamp,
        "updated_at": updated,
        "staff_updated_at": str(item.get("staff_updated_at") or updated),
        "assigned_to": str(item.get("assigned_to") or ""),
        "assigned_name": str(item.get("assigned_name") or ""),
        "staff_read": dict(item.get("staff_read") or {}),
        "staff_read_extra": dict(item.get("staff_read_extra") or {}),
        **({"agent": item["agent"]} if isinstance(item.get("agent"), dict) else {}),
        **({"staff_muted": item["staff_muted"]} if item.get("staff_muted") else {}),
        "support_at": legacy_time("support_at", "Support Update Added"),
        "resolution_at": legacy_time("resolution_at", "Resolution Notes Added"),
        "feedback_type": clean_feedback_type(item.get("feedback_type")) or "General Feedback",
        "intake": item["intake"] if isinstance(item.get("intake"), dict) else {},
        "subject": str(item.get("subject") or "").strip(),
        "description": str(item.get("description") or "").strip(),
        "attachments": normalize_attachments(item.get("attachments")),
        "status": status,
        "priority": priority,
        "admin_notes": str(item.get("admin_notes") or "").strip(),
        "resolution_notes": str(item.get("resolution_notes") or "").strip(),
        "admin_attachments": normalize_attachments(item.get("admin_attachments")),
        "timeline": timeline,
        "notifications": normalize_notifications(item.get("notifications"), item["feedback_id"], updated),
        "comments": normalize_comments(item.get("comments"), item["feedback_id"], updated),
    }


def normalize_feedback_user(user):
    user = user if isinstance(user, dict) else {}
    return {
        "user_id": str(user.get("user_id") or "").strip(),
        "username": str(user.get("username") or "").strip(),
        "display_name": str(user.get("display_name") or user.get("username") or user.get("email") or "Customer").strip(),
        "email": str(user.get("email") or "").strip(),
    }


def normalize_attachments(attachments):
    normalized = []

    for attachment in attachments if isinstance(attachments, list) else []:
        if not isinstance(attachment, dict):
            continue
        stored_path = str(attachment.get("path") or "").strip()
        if not stored_path:
            continue
        normalized.append({
            "attachment_id": str(attachment.get("attachment_id") or uuid.uuid5(uuid.NAMESPACE_URL, stored_path).hex),
            "original_name": str(attachment.get("original_name") or "Attachment").strip(),
            "path": stored_path,
            "size": attachment.get("size") if isinstance(attachment.get("size"), int) else None,
            "uploaded_at": str(attachment.get("uploaded_at") or now_iso()),
            "uploaded_by": str(attachment.get("uploaded_by") or "").strip(),
            "attachment_type": clean_attachment_type(
                attachment.get("attachment_type")
                or attachment.get("kind")
                or attachment.get("type")
            ),
        })

    return normalized


def normalize_timeline(timeline, status, timestamp):
    normalized = []

    for entry in timeline if isinstance(timeline, list) else []:
        if not isinstance(entry, dict):
            continue

        event = clean_timeline_event(entry.get("event") or entry.get("status")) or status
        actor_private_email = str(
            entry.get("actorPrivateEmail")
            or entry.get("actorEmail")
            or entry.get("actor")
            or ""
        ).strip()
        actor_public_email = str(entry.get("actorPublicEmail") or "").strip()
        actor_type = clean_author_type(entry.get("actorType")) or infer_actor_type(actor_private_email, event)
        if actor_type == "support":
            actor_public_email = actor_public_email or public_support_email_for_private(actor_private_email)

        normalized.append({
            "event": event,
            "status": clean_status(entry.get("status")) or (event if event in FEEDBACK_STATUSES else status),
            "timestamp": str(entry.get("timestamp") or timestamp),
            "actor": str(entry.get("actor") or "").strip(),
            "actorUid": str(entry.get("actorUid") or "").strip(),
            "actorEmail": str(entry.get("actorEmail") or actor_private_email).strip(),
            "actorPrivateEmail": actor_private_email,
            "actorPublicEmail": actor_public_email,
            "actorType": actor_type,
            **({"recipientView": "admin"} if entry.get("recipientView") == "admin" else {}),
            **({"assignedTo": str(entry["assignedTo"])} if entry.get("assignedTo") else {}),
            **({"aiHandled": True} if entry.get("aiHandled") is True else {}),
        })

    if not normalized:
        normalized.append({
            "event": status,
            "status": status,
            "timestamp": timestamp,
            "actor": "System",
            "actorUid": "",
            "actorEmail": "",
            "actorPrivateEmail": "",
            "actorPublicEmail": "",
            "actorType": "system",
        })

    return normalized


def normalize_comments(comments, ticket_id="", fallback=""):
    normalized = []

    for comment in comments if isinstance(comments, list) else []:
        if not isinstance(comment, dict):
            continue

        comment_text = str(comment.get("commentText") or comment.get("text") or "").strip()
        files = normalize_attachments(comment.get("attachments"))
        if not comment_text and not files:
            continue

        author_type = clean_author_type(comment.get("authorType")) or "user"
        author_email = str(comment.get("authorEmail") or comment.get("author_email") or "").strip()
        author_private_email = str(
            comment.get("authorPrivateEmail")
            or comment.get("actorPrivateEmail")
            or author_email
        ).strip()
        author_public_email = str(comment.get("authorPublicEmail") or comment.get("actorPublicEmail") or "").strip()

        if author_type == "support":
            author_public_email = author_public_email or public_support_email_for_private(author_private_email)
        else:
            author_public_email = author_public_email or author_email

        internal = comment.get("visibility") == "internal" or comment.get("kind") == "note"
        normalized.append({
            "commentId": str(comment.get("commentId") or comment.get("comment_id") or
                             uuid.uuid5(uuid.NAMESPACE_URL, f"{ticket_id}/comment/{len(normalized)}").hex),
            "ticketId": ticket_id,
            "kind": "note" if internal else "resolution" if comment.get("kind") == "resolution" else "reply",
            "visibility": "internal" if internal else "public",
            "authorName": str(comment.get("authorName") or ""),
            "commentText": comment_text,
            "attachments": files,
            "authorUid": str(comment.get("authorUid") or comment.get("author_uid") or "").strip(),
            "authorEmail": author_email,
            "authorPrivateEmail": author_private_email,
            "authorPublicEmail": author_public_email,
            "authorType": author_type,
            "createdAt": str(comment.get("createdAt") or comment.get("created_at") or fallback or now_iso()),
        })

    return sorted(normalized, key=lambda item: parse_iso_datetime(item.get("createdAt")) or datetime.min)


def normalize_notifications(notifications, ticket_id="", fallback=""):
    normalized = []

    for notification in notifications if isinstance(notifications, list) else []:
        if not isinstance(notification, dict):
            continue
        normalized.append({
            "notification_id": str(notification.get("notification_id") or
                                   uuid.uuid5(uuid.NAMESPACE_URL, f"{ticket_id}/notice/{len(normalized)}").hex),
            "user_id": str(notification.get("user_id") or "").strip(),
            "message": str(notification.get("message") or "").strip(),
            "created_at": str(notification.get("created_at") or fallback or now_iso()),
            "read_at": str(notification.get("read_at") or "").strip(),
            **({"recipient_view": "mine"} if notification.get("recipient_view") == "mine" else {}),
        })

    return normalized


def feedback_dashboard_for_user(user, *, summary_only=False):
    try:
        payload = load_feedback_payload()
    except FeedbackUnavailable:
        # Keep the rest of the app usable without offering a blank ticket store.
        return {"unavailable": True, "my_feedback": [], "admin_feedback": [], "unread_count": 0}
    user = user if isinstance(user, dict) else None
    is_admin = is_feedback_admin(user)
    user_id = str((user or {}).get("user_id") or "")
    project = ticket_summary if summary_only else feedback_view
    my_feedback = [
        project(item, user)
        for item in payload["feedback"]
        if user_id and item.get("user", {}).get("user_id") == user_id
    ]
    admin_feedback = [
        project(item, user, include_user=True)
        for item in payload["feedback"]
    ] if is_admin else []

    return {
        "is_admin": is_admin,
        "ai_enabled": agent.available() and agent.settings(payload)["mode"] != "off",
        **({"ai_panel": agent.panel(payload)} if is_admin else {}),
        "agents": support_agents() if is_admin else {},
        "feedback_types": list(FEEDBACK_TYPES),
        "intake": intake.FORM,
        "attachment_formats": uploads.MIME_TYPES,
        "feedback_statuses": list(FEEDBACK_STATUSES),
        "feedback_priorities": list(FEEDBACK_PRIORITIES),
        "my_feedback": sorted(my_feedback, key=lambda item: item["sort_updated_at"], reverse=True),
        "admin_feedback": sorted(admin_feedback, key=lambda item: item["sort_updated_at"], reverse=True),
        "unread_count": sum(item.get("unread_notifications_count", 0) for item in my_feedback),
    }


def support_agents():
    return {
        user["user_id"]: accounts.user_display_name(user)
        for user in accounts.load_users().get("users", [])
        if user.get("user_id") and is_feedback_admin(user) and accounts.account_status(user) == "active"
    }


def record_staff_event(payload, item, topic, *, customer=None, recipient=None):
    """Freeze the customer's dual role and staff opt-outs when the event occurs.

    Zero is ticket creation. Other keys refer to the append-only timeline, not
    the individual agent's cursor (which also accounts for private assignments).
    """
    # Only new customer actions by an active admin can reach their own queue.
    # Neither old tickets nor later promotions should create historical alerts.
    if customer and is_feedback_admin(customer) and customer["user_id"] == item["user"]["user_id"]:
        item["timeline"][-1]["recipientView"] = "admin"
    position = 0 if topic == "new_tickets" and len(item["timeline"]) == 1 else len(item["timeline"])
    for uid, muted in payload.get("notification_mutes", {}).items():
        if topic in muted and (recipient is None or uid == recipient):
            item.setdefault("staff_muted", {}).setdefault(uid, []).append(position)


def staff_inbox(item, user_id):
    """Retain cursor slots for muted and legacy self-authored events."""
    muted = set(item.get("staff_muted", {}).get(user_id, []))
    own = item["user"]["user_id"] == user_id
    legacy_own = own and item["timeline"][0].get("recipientView") != "admin"
    silent = legacy_own or 0 in muted or item["timeline"][0].get("aiHandled")
    inbox = [(item["created_at"], "" if silent else "new_tickets")]
    for position, entry in enumerate(item["timeline"], 1):
        event = entry["event"]
        if event == "Escalated to support":
            topic = "new_tickets"
        elif entry["actorType"] == "user" and event in {"User Comment Added", "Reopened"}:
            author = entry.get("actorUid") or item["user"]["user_id"]
            topic = "customer_replies" if event == "User Comment Added" else "reopened"
            if author == user_id and entry.get("recipientView") != "admin":
                topic = ""
        elif (event == "Assignment Changed" and entry.get("assignedTo") == user_id
              and entry["actorUid"] != user_id):
            topic = "assignments"
        else:
            continue
        inbox.append((entry["timestamp"], "" if position in muted or entry.get("aiHandled") else topic))
    return inbox


def customer_notice_topic(event):
    if event == "Support Update Added":
        return "support_replies"
    if event in {"Resolution Notes Added", "Resolved"}:
        return "resolutions"
    return "ticket_status"


def notify_ticket_owner(payload, item, actor_id, timestamp):
    owner = item["user"]["user_id"]
    # One public action may also update the status. The final public timeline
    # entry (reply or resolution if present) determines the notification.
    entry = item["timeline"][-1]
    if entry["actorType"] != "support" or entry["actorUid"] != actor_id:
        return
    topic = customer_notice_topic(entry["event"])
    if owner and topic not in payload.get("notification_mutes", {}).get(owner, []):
        verb = "replied to" if topic == "support_replies" else "updated"
        append_user_notification(item, f"Support {verb} {display_feedback_id(item['feedback_id'])}.", timestamp)


def staff_read_positions(item, user_id):
    # A single acknowledgement in the center may leave a gap before it.
    return item["staff_read"].get(user_id, 0), set(item.get("staff_read_extra", {}).get(user_id, []))


def acknowledge_staff(item, user_id, *, through=0, positions=()):
    seen, extra = staff_read_positions(item, user_id)
    seen = max(seen, through)
    extra.update(positions)
    while seen + 1 in extra:
        seen += 1
    item["staff_read"][user_id] = seen
    remainder = sorted(pos for pos in extra if pos > seen)
    if remainder:
        item.setdefault("staff_read_extra", {})[user_id] = remainder
    else:
        item.get("staff_read_extra", {}).pop(user_id, None)


def ticket_summary(item, current_user, include_user=False):
    staff = include_user and is_feedback_admin(current_user)
    owner = item["user"]
    updated = item["staff_updated_at"] if staff else item["updated_at"]
    if staff:
        inbox = staff_inbox(item, current_user["user_id"])
        seen, extra = staff_read_positions(item, current_user["user_id"])
        unread = [when for pos, (when, topic) in enumerate(inbox, 1)
                  if topic and pos > seen and pos not in extra]
        cursor = str(len(inbox))
    else:
        notifications = user_notifications_for_feedback(item, current_user)
        unread = [n["created_at"] for n in notifications if not n["read_at"]]
        cursor = notifications[-1]["notification_id"] if notifications else ""
    status = clean_status(item["status"])
    file_count = len(item["attachments"]) + len(item["admin_attachments"]) + sum(
        len(comment["attachments"]) for comment in item["comments"]
        if staff or comment["visibility"] == "public"
    )
    description = item["description"]
    state = item.get("agent", {}).get("state", "")
    ai_assigned = state in {"ready", "active"}
    return {
        "feedback_id": item["feedback_id"],
        "preview": description[:480].rstrip() + ("…" if len(description) > 480 else ""),
        "file_count": file_count,
        "display_feedback_id": display_feedback_id(item["feedback_id"]),
        "subject": item["subject"],
        "feedback_type": item["feedback_type"],
        "priority": item["priority"],
        "status": status,
        "ai_state": state,
        "routing": ("ai-resolved" if state == "resolved" else "ai" if ai_assigned
                    else "waiting" if status == "Awaiting Customer" else "human"),
        "requester": owner.get("display_name") or owner.get("username") or owner["email"],
        "assigned_to": item["assigned_to"] if staff else "",
        "assigned_name": agent.IDENTITY["first_name"] if ai_assigned else item["assigned_name"],
        "created_at": item["created_at"],
        "display_created_at": format_display_datetime(item["created_at"]),
        "display_updated_at": format_display_datetime(updated),
        "sort_updated_at": updated,
        "unread_notifications_count": len(unread),
        "first_unread": unread[0] if unread else "",
        "cursor": cursor,
        "can_reopen": status == "Resolved",
        "staff": staff,
        **({"user": owner} if staff else {}),
    }


def message_initials(name):
    # Use only the display name already safe for this viewer.
    parts = re.findall(r"[^\W_]+", name.partition("@")[0], re.UNICODE)
    if not parts:
        return "?"
    return (parts[0][0] + (parts[-1][0] if len(parts) > 1 else "")).upper()[:2]


def feedback_view(item, current_user=None, include_user=False):
    """Build a role-specific presentation without exposing storage or private note fields."""
    view = ticket_summary(item, current_user, include_user)
    staff = view["staff"]
    if staff and item.get("agent"):
        review = agent.review(item)
        if any(review.values()):
            view["ai_review"] = review
    if staff and item.get("intake"):
        view["intake_sections"] = intake.staff_sections(item["intake"])
        view["suggested_priority"] = clean_priority(item["intake"].get("suggested_priority"))
    timeline = []
    workflow = [{"status": "Submitted", "date": view["display_created_at"]}]
    messages = []
    comments = []
    initial = display_attachments(item["attachments"])
    legacy_files = display_attachments(item["admin_attachments"], support=True)

    def message(key, role, when, body, files, kind="reply", name="", automated=False):
        name = name or ("AI Pantry Support" if role == "support" else view["requester"])
        messages.append({
            "id": key, "role": role, "when": when, "body": body, "files": files, "kind": kind,
            "name": name, "initials": message_initials(name), "automated": automated,
            "date": format_display_datetime(when),
        })

    message("initial", "user", item["created_at"], item["description"], initial)
    automatic = {c["createdAt"] for c in item["comments"] if c["visibility"] == "public"}
    for entry in item["timeline"]:
        event = entry["event"]
        if event == "AI reply requested" and not staff:
            continue
        timeline.append({
            "event": event, "display_date": format_display_datetime(entry["timestamp"]),
            "display_actor": (agent.IDENTITY["first_name"] if entry["actorUid"] == agent.IDENTITY["user_id"]
                              else timeline_actor_for_view(entry, True) if staff or entry["actorType"] != "support" else SUPPORT_EMAIL),
        })
        if event in FEEDBACK_STATUSES and event != workflow[-1]["status"]:
            workflow.append({"status": event, "date": timeline[-1]["display_date"]})
        # A reply already shows whose turn it is. Retain automatic changes
        # in the audit history without inserting a second line per reply.
        if event in {"Awaiting Support", "Awaiting Customer"} and entry["timestamp"] in automatic:
            continue
        if event in FEEDBACK_STATUSES and event != "Submitted":
            message("event-" + str(len(timeline)), "system", entry["timestamp"], event, [], "status")

    # Old "admin_notes" were public updates. Freeze the original timestamps so
    # later replies cannot move those updates to the end of the conversation.
    for field, when, files, kind in [
        ("admin_notes", "support_at", legacy_files, "reply"),
        ("resolution_notes", "resolution_at", [], "resolution"),
    ]:
        text = item[field]
        if not text and not files:
            continue
        matching = next((c for c in item["comments"] if c["visibility"] == "public"
                         and c["authorType"] == "support" and c["commentText"] == text
                         and c["createdAt"] == item[when]), None)
        if matching and not files:
            continue
        message(field, "support", item.get(when) or item["updated_at"], "" if matching else text, files, kind)

    for comment in item["comments"]:
        if comment["visibility"] != "public" and not staff:
            continue
        support = comment["authorType"] == "support"
        files = display_attachments(comment["attachments"], support=support)
        author = comment_author_for_view(comment, True) if staff or not support else SUPPORT_EMAIL
        comments.append({
            "commentId": comment["commentId"], "commentText": comment["commentText"],
            "display_author": author, "author_type_label": "Support Team" if support else "You",
            "attachments": files, "display_created_at": format_display_datetime(comment["createdAt"]),
        })
        message(comment["commentId"], comment["authorType"], comment["createdAt"],
                comment["commentText"], files, comment["kind"], comment["authorName"],
                automated=comment["authorUid"] == agent.IDENTITY["user_id"])

    messages.sort(key=lambda m: parse_iso_datetime(m["when"]) or datetime.min)
    first = parse_iso_datetime(view["first_unread"])
    if first:
        incoming = [m for m in messages if (parse_iso_datetime(m["when"]) or datetime.min) >= first]
        role = "user" if staff else "support"
        target = next((m for m in incoming if m["role"] == role), incoming[0] if incoming else messages[-1])
        target["unread"] = True
    if workflow[-1]["status"] != view["status"]:
        # Older tickets sometimes record the current state without a change time.
        workflow.append({"status": view["status"], "date": ""})
    view.update(
        workflow=workflow, timeline=timeline, comments=comments, messages=messages, support_public_email=SUPPORT_EMAIL,
        user_attachments=initial, support_attachments=legacy_files,
        all_files=[file for row in messages for file in row["files"]],
    )
    return view


def support_conversation(messages, pending_reply=None):
    """Use the customer view's ordering, visibility and legacy update deduplication."""
    turns = []
    for message in messages:
        if message["kind"] == "note":
            continue
        if message["role"] == "user":
            role = "customer"
        elif message["role"] == "support":
            role = "assistant" if message["automated"] else "staff"
        else:
            continue
        if message["body"]:
            turns.append((role, message["body"]))
    # The new reply is committed only after the model returns and ownership is rechecked.
    if pending_reply is not None:
        turns.append(("customer", pending_reply))
    return turns


def ai_followup_enabled(item, config):
    return config["mode"] != "off" and agent.available() and agent.can_follow_up(item)


def ai_reply_target(item, config, messages):
    """Only the latest public turn can be answered, including the opening description."""
    if item["feedback_type"] == "Account & Billing" or agent.reply_limit_reached(item, config):
        return ""
    for message in reversed(messages):
        if message["role"] == "system" or message["kind"] == "note":
            continue
        if message["role"] == "user" and message["body"] and not message["files"]:
            return message["id"]
        break
    return ""


def ticket_for_reader(user, feedback_id, staff=False):
    if not (user or {}).get("user_id") or (staff and not is_feedback_admin(user)):
        return None
    payload = load_feedback_payload()
    item = find_feedback_in_payload(payload, feedback_id)
    if not item or (not staff and user["user_id"] != item["user"]["user_id"]):
        return None
    result = feedback_view(item, user, include_user=staff)
    config = agent.settings(payload)
    result["ai_followup"] = ai_followup_enabled(item, config)
    if staff:
        result["can_hand_back"] = agent.can_hand_back(item, config)
        result["draft_mode"] = config["mode"] == "draft"
        if result["ai_followup"]:
            result["ai_reply_target"] = ai_reply_target(item, config, result["messages"])
    if is_feedback_admin(user) and item["user"]["user_id"] == user["user_id"]:
        result["other_row"] = ticket_summary(item, user, include_user=not staff)
    return result


def display_feedback_id(feedback_id):
    feedback_id = str(feedback_id or "").strip().upper()
    if not feedback_id:
        return "RSL-FB"
    if feedback_id.startswith("RSL-"):
        return feedback_id
    return f"RSL-{feedback_id}"


def public_support_email_for_private(email):
    email = str(email or "").strip()
    public_email = get_public_support_identity(email)

    if not public_email or "@" not in public_email:
        return SUPPORT_EMAIL

    return public_email


def display_attachments(attachments, support=False):
    return [
        {
            "attachment_id": attachment["attachment_id"],
            "original_name": attachment["original_name"],
            "size": attachment.get("size"),
            "is_image": Path(attachment["path"]).suffix[1:].lower() in uploads.IMAGE_FORMATS,
            "extension": Path(attachment["path"]).suffix[1:].upper(),
            "display_label": attachment_display_label(attachment, index, support=support),
        }
        for index, attachment in enumerate(attachments if isinstance(attachments, list) else [])
        if isinstance(attachment, dict) and attachment.get("path")
    ]


def attachment_display_label(attachment, index=0, support=False):
    attachment_type = clean_attachment_type((attachment or {}).get("attachment_type"))

    if support or attachment_type == "support":
        return "Support Attachment"
    if attachment_type == "screenshot":
        return "Screenshot"
    if attachment_type == "file":
        return "Uploaded File"

    return "Screenshot" if index == 0 else "Uploaded File"


def timeline_actor_for_view(entry, include_private=False):
    actor_type = clean_author_type(entry.get("actorType"))

    if actor_type == "support":
        if include_private:
            return (
                str(entry.get("actorPrivateEmail") or entry.get("actorEmail") or "").strip()
                or SUPPORT_EMAIL
            )
        return (
            str(entry.get("actorPublicEmail") or "").strip()
            or public_support_email_for_private(entry.get("actorPrivateEmail") or entry.get("actorEmail"))
        )

    return str(entry.get("actorEmail") or entry.get("actor") or entry.get("actorPublicEmail") or "").strip() or "System"


def comment_author_for_view(comment, include_private=False):
    if comment.get("authorType") == "support":
        if include_private:
            return str(comment.get("authorPrivateEmail") or comment.get("authorEmail") or "").strip() or SUPPORT_EMAIL
        return (
            str(comment.get("authorPublicEmail") or "").strip()
            or public_support_email_for_private(comment.get("authorPrivateEmail") or comment.get("authorEmail"))
        )

    return str(comment.get("authorEmail") or comment.get("authorPublicEmail") or "").strip() or "User"


def display_notification_message(message, item):
    message = str(message or "").strip()
    feedback_id = str((item or {}).get("feedback_id") or "").strip()

    if not message or not feedback_id:
        return message

    return re.sub(
        rf"(?<!RSL-)(?<![A-Za-z0-9-]){re.escape(feedback_id)}(?![A-Za-z0-9-])",
        display_feedback_id(feedback_id),
        message,
    )


def user_notifications_for_feedback(item, current_user):
    user_id = str((current_user or {}).get("user_id") or "")
    if not user_id:
        return []

    # Older records also contain updates an administrator made to their own ticket.
    self_updates = {entry["timestamp"] for entry in item.get("timeline", [])
                    if entry.get("actorType") == "support" and entry.get("actorUid") == user_id}
    return [
        notification
        for notification in item.get("notifications", [])
        if notification.get("user_id") == user_id
        and (notification.get("recipient_view") == "mine" or notification["created_at"] not in self_updates)
    ]


def create_feedback(user, form, files):
    if not (user or {}).get("user_id"):
        return {"ok": False, "errors": ["Sign in before submitting feedback so updates can be tracked to your account."]}

    feedback_type = clean_feedback_type(form.get("feedback_type")) or ""
    subject = str(form.get("subject") or "").strip()
    description = str(form.get("description") or "").strip()
    errors = []

    if feedback_type not in FEEDBACK_TYPES:
        errors.append("Choose a feedback type.")
    if not subject:
        errors.append("Subject is required.")
    if not description:
        errors.append("Description is required.")
    if len(subject) > 200 or len(description) > 10000:
        errors.append("Use up to 200 characters for the subject and 10,000 for the description.")
    details, intake_errors = intake.validate_intake(feedback_type, form)
    errors.extend(intake_errors)

    if errors:
        return {"ok": False, "errors": errors}

    # Model I/O must never hold the shared ticket lock. Commit the request,
    # response and notifications together after rechecking the settings.
    snapshot = load_feedback_payload()
    config = agent.settings(snapshot)
    decision = None
    if form.get("human") == "yes":
        decision = agent.Decision(reason="requested")
    elif config["mode"] != "off" and agent.available():
        request = dict(feedback_type=feedback_type, subject=subject, description=description, intake=details)
        decision = agent.triage(snapshot, user["user_id"], request, config,
                                conversation=[("customer", description)], files=has_uploads(files))
    return _create_ticket(user, feedback_type, subject, description, details, files, config, decision)


@serialize_update
def _create_ticket(user, feedback_type, subject, description, details, files, config, decision):
    payload = load_feedback_payload()
    timestamp = now_iso()
    feedback_id = next_feedback_id(payload)
    record = {
        "feedback_id": feedback_id,
        "user": {
            "user_id": user.get("user_id", ""),
            "display_name": user.get("display_name", ""),
            "username": user.get("username", ""),
            "email": user.get("email", ""),
        },
        "created_at": timestamp,
        "updated_at": timestamp,
        "feedback_type": feedback_type,
        "intake": details,
        "subject": subject,
        "description": description,
        "attachments": [],
        "status": "Submitted",
        "priority": "Normal",
        "admin_notes": "",
        "resolution_notes": "",
        "admin_attachments": [],
        "timeline": [{
            "event": "Submitted",
            "status": "Submitted",
            "timestamp": timestamp,
            "actor": user.get("email") or user.get("username") or "User",
            "actorUid": user.get("user_id", ""),
            "actorEmail": user.get("email") or user.get("username") or "",
            "actorPrivateEmail": "",
            "actorPublicEmail": user.get("email") or user.get("username") or "",
            "actorType": "user",
        }],
        "staff_read": {},
        "staff_updated_at": timestamp,
        "assigned_to": "",
        "assigned_name": "",
        "notifications": [],
        "comments": [],
    }
    if decision and (decision.reason == "requested" or agent.settings(payload) == config):
        apply_agent_decision(payload, record, decision)
    else:
        record_staff_event(payload, record, "new_tickets", customer=user)
    payload["feedback"].append(record)
    result = save_with_attachments(payload, record, files, "user", record["attachments"])
    if not result["ok"]:
        return result
    if record.get("agent", {}).get("state") == "active":
        public_notification(record, "support_update_added")
    result = {"ok": True, "feedback": feedback_view(record, user), "feedback_id": feedback_id}
    if is_feedback_admin(user):
        result["admin_row"] = ticket_summary(record, user, include_user=True)
    return result


def has_uploads(files):
    return bool(files and any(upload.filename for _, upload in files.items(multi=True)))


def change_status(item, status, user, role, timestamp):
    if item["status"] != status:
        item["status"] = status
        append_timeline_event(item, status, user, role, timestamp=timestamp)


def apply_agent_decision(payload, item, decision, *, notify_staff=True):
    # Preserve these timeline positions for read cursors, even after handoff.
    item["timeline"][-1]["aiHandled"] = True
    state = item.setdefault("agent", {"steps": [], "calls": []})
    if decision.model:
        state["calls"].append({"model": decision.model, "cost": decision.cost, "tokens": decision.tokens})
    now = now_iso()
    item["updated_at"] = item["staff_updated_at"] = now
    if decision.reason:
        state.update(state="escalated", reason=decision.reason)
        if decision.reason == "review":
            state["draft"] = decision.reply
        if decision.reason in {"sensitive", "impact"} and item["priority"] not in {"High", "Critical"}:
            item["priority"] = "High"
            append_timeline_event(item, "Priority Changed", agent.IDENTITY, "support", now)
        change_status(item, "Awaiting Support", agent.IDENTITY, "support", now)
        if notify_staff:
            append_timeline_event(item, "Escalated to support", agent.IDENTITY, "support", now)
            record_staff_event(payload, item, "new_tickets")
    else:
        state["state"] = "active"
        state.pop("reason", None)
        change_status(item, "Awaiting Customer", agent.IDENTITY, "support", now)
        comment = append_feedback_comment(item, agent.IDENTITY, decision.reply, "support", now)
        state["steps"].append(comment["commentId"])
        append_timeline_event(item, "Support Update Added", agent.IDENTITY, "support", now)
        notify_ticket_owner(payload, item, agent.IDENTITY["user_id"], now)


def human_takeover(item, user, timestamp):
    # Record takeovers even on tickets that predate the assistant. A private
    # note alone never claims a ticket.
    if item.get("agent", {}).get("state") == "human":
        return
    if item.get("agent"):
        item["agent"]["state"] = "human"
        item["agent"].pop("draft", None)
    if not agent.takeover_in_effect(item):
        append_timeline_event(item, "Human takeover", user, "support", timestamp)


@serialize_update
def customer_agent_action(user, feedback_id, action):
    payload = load_feedback_payload()
    item = find_feedback_in_payload(payload, feedback_id)
    uid = (user or {}).get("user_id")
    if not uid or not item or item["user"]["user_id"] != uid:
        return {"ok": False, "errors": ["Feedback item was not found."]}
    active = item.get("agent", {}).get("state") == "active" and item["status"] == "Awaiting Customer"
    if not ((active and action in {"flagged", "resolve"}) or (action == "requested" and agent.can_follow_up(item))):
        return {"ok": False, "errors": ["This ticket has changed. Reopen it to see the latest reply."]}
    if action == "resolve":
        now = now_iso()
        item["agent"]["state"] = "resolved"
        change_status(item, "Resolved", user, "user", now)
        item["updated_at"] = item["staff_updated_at"] = now
    else:
        # Mark only the customer's new event silent, leaving the escalation
        # as the single staff alert.
        append_timeline_event(item, "Human support requested", user, "user")
        apply_agent_decision(payload, item, agent.Decision(reason=action))
    save_feedback_payload(payload)
    return {"ok": True, "feedback_id": item["feedback_id"]}


@serialize_update
def save_agent_settings(user, form):
    if not is_feedback_admin(user) or not user.get("user_id"):
        return {"ok": False, "errors": ["Administrator access required."]}
    mode = form.get("mode")
    limit = form.get("limit")
    enabled = set(form.getlist("guide"))
    if mode not in agent.MODES or limit not in {"1", "2"} or enabled - agent.GUIDES.keys():
        return {"ok": False, "errors": ["Choose a valid support mode, reply limit and product references."]}
    payload = load_feedback_payload()
    payload["support_settings"] = dict(mode=mode, limit=int(limit), disabled=sorted(agent.GUIDES.keys() - enabled))
    save_feedback_payload(payload)
    return {"ok": True}


def public_notification(item, event):
    # Never pass staff notes, files, or private identities to delivery hooks.
    queue_support_notification({
        key: item[key] for key in ("feedback_id", "user", "subject", "status", "updated_at")
    }, event)


def _requested_conversation(item, config, form):
    # Bind the action to what the admin saw. In particular, a draft button must
    # never publish a reply if someone enabled autonomous mode in another tab.
    if (not item or form.get("revision") != item["staff_updated_at"]
            or form.get("mode") != config["mode"] or not ai_followup_enabled(item, config)):
        return None
    messages = feedback_view(item)["messages"]
    target = ai_reply_target(item, config, messages)
    if target and target == form.get("message_id"):
        return support_conversation(messages)
    return None


def request_ai_reply(admin_user, feedback_id, form, files):
    if not is_feedback_admin(admin_user) or not admin_user.get("user_id"):
        return {"ok": False, "errors": ["Administrator access required."]}
    if has_uploads(files) or any(form.get(key) for key in ("support_comment", "admin_notes", "resolution_notes")):
        return {"ok": False, "errors": ["Send replies and files separately."]}

    changed = {"ok": False, "errors": ["AI cannot reply to this message. Reopen the ticket to check its current status."]}
    with _write_lock:
        snapshot = load_feedback_payload()
        item = find_feedback_in_payload(snapshot, feedback_id)
        config = agent.settings(snapshot)
        conversation = _requested_conversation(item, config, form)
        if not conversation:
            return changed
        key = item["feedback_id"]
        if key in _pending_ai_requests:
            return {"ok": False, "errors": ["AI is already working on this ticket."]}
        _pending_ai_requests.add(key)

    try:
        # Keep the ticket writable during generation. A newer reply, takeover,
        # customer opt-out or settings change invalidates the result.
        decision = agent.triage(snapshot, item["user"]["user_id"], item, config, conversation=conversation)
        with _write_lock:
            payload = load_feedback_payload()
            current = find_feedback_in_payload(payload, key)
            if (config != agent.settings(payload)
                    or _requested_conversation(current, config, form) != conversation):
                return changed
            already_escalated = current.get("agent", {}).get("state") == "escalated"
            append_timeline_event(current, "AI reply requested", admin_user, "support")
            apply_agent_decision(payload, current, decision, notify_staff=not already_escalated)
            save_feedback_payload(payload)
        if not decision.reason:
            public_notification(current, "support_update_added")
        return {"ok": True, "feedback_id": key}
    finally:
        with _write_lock:
            _pending_ai_requests.discard(key)


@serialize_update
def update_feedback_as_admin(admin_user, feedback_id, form, files):
    if not is_feedback_admin(admin_user) or not admin_user.get("user_id"):
        return {"ok": False, "errors": ["Only the feedback administrator can update feedback."]}

    payload = load_feedback_payload()
    item = find_feedback_in_payload(payload, feedback_id)
    if not item:
        return {"ok": False, "errors": ["Feedback item was not found."]}

    action = form.get("action", "legacy")
    if action not in {"legacy", "reply", "note", "details", "takeover", "hand_back"}:
        return {"ok": False, "errors": ["Choose a valid ticket action."]}
    text = str(form.get("support_comment") or "").strip()
    uploaded = has_uploads(files)
    timestamp = now_iso()
    destination = []
    event = None
    if action == "hand_back":
        if text or uploaded or form.get("resolution_notes") or form.get("admin_notes"):
            return {"ok": False, "errors": ["Send replies and files separately before handing back to AI."]}
        if form.get("revision") != item["staff_updated_at"]:
            return {"ok": False, "errors": ["This ticket changed. Reopen it before handing back to AI."]}
        if not agent.can_hand_back(item, agent.settings(payload)):
            return {"ok": False, "errors": ["AI support is unavailable for this ticket. Refresh to see its current routing."]}
        if item["assigned_to"]:
            item["assigned_to"] = item["assigned_name"] = ""
            append_timeline_event(item, "Assignment Changed", admin_user, "support", timestamp)
        state = item.setdefault("agent", {"steps": [], "calls": []})
        state.update(state="ready", steps_at_hand_back=len(state["steps"]))
        state.pop("reason", None)
        state.pop("draft", None)
        append_timeline_event(item, agent.HAND_BACK_EVENT, admin_user, "support", timestamp)
        item["updated_at"] = item["staff_updated_at"] = timestamp
        # Routing alone must not replay an old message or send a reply notification.
        save_feedback_payload(payload)
        return {"ok": True, "feedback_id": item["feedback_id"]}

    if action in {"reply", "note"} and not (text or uploaded):
        return {"ok": False, "errors": ["Write a message or attach a file."]}
    if action == "details" and (uploaded or text):
        return {"ok": False, "errors": ["Use the composer to send files or replies."]}
    if action == "note":
        # An internal submission cannot also change any public fields.
        note = append_feedback_comment(item, admin_user, text, "support", timestamp, kind="note")
        item["staff_updated_at"] = timestamp
        result = save_with_attachments(payload, item, files, "admin", note["attachments"], timestamp)
        return {"ok": True, "feedback_id": item["feedback_id"]} if result["ok"] else result

    if action == "reply" and item["status"] == "Closed":
        return {"ok": False, "errors": ["Reopen this ticket before replying."]}
    if action == "takeover":
        if item.get("agent", {}).get("state") != "escalated" and not agent.can_follow_up(item):
            return {"ok": False, "errors": ["This ticket is no longer awaiting takeover."]}
        form = {"status": "In Progress", "assigned_to": admin_user["user_id"]}
        action, text, uploaded = "details", "", False
    if (text or uploaded or form.get("assigned_to") or form.get("status", item["status"]) != item["status"]
            or form.get("admin_notes") or form.get("resolution_notes")):
        human_takeover(item, admin_user, timestamp)
    if action in {"details", "legacy"}:
        status = clean_status(form.get("status", item["status"]))
        priority = clean_priority(form.get("priority", item["priority"]))
        if not status or not priority:
            return {"ok": False, "errors": ["Choose a valid status and priority."]}
        if "assigned_to" in form and form["assigned_to"] != item["assigned_to"]:
            agent_id = form["assigned_to"]
            agents = support_agents()
            if agent_id and agent_id not in agents:
                return {"ok": False, "errors": ["Choose an active support representative."]}
            item["assigned_to"] = agent_id
            name = agents.get(agent_id, "")
            item["assigned_name"] = ("AI Pantry Support" if "@" in name else name.split(" ")[0]) if agent_id else ""
            append_timeline_event(item, "Assignment Changed", admin_user, "support", timestamp)
            item["timeline"][-1]["assignedTo"] = agent_id
            if agent_id and agent_id != admin_user["user_id"]:
                record_staff_event(payload, item, "assignments", recipient=agent_id)
        if priority != item["priority"]:
            item["priority"] = priority
            append_timeline_event(item, "Priority Changed", admin_user, "support", timestamp)
        if status != item["status"]:
            change_status(item, status, admin_user, "support", timestamp)
            event = "ticket_resolved" if status == "Resolved" else "status_changed"
    else:
        change_status(item, "Awaiting Customer", admin_user, "support", timestamp)

    if text or uploaded:
        comment = append_feedback_comment(item, admin_user, text, "support", timestamp)
        destination = comment["attachments"]
        append_timeline_event(item, "Support Update Added", admin_user, "support", timestamp)
        event = event or "support_update_added"

    if action in {"details", "legacy"}:
        for field, kind, activity in [("admin_notes", "reply", "Support Update Added"),
                                      ("resolution_notes", "resolution", "Resolution Notes Added")]:
            body = str(form.get(field) or "").strip()
            if body and body != item[field] and body != text:
                append_feedback_comment(item, admin_user, body, "support", timestamp, kind=kind)
                append_timeline_event(item, activity, admin_user, "support", timestamp)
                event = event or ("resolution_notes_added" if kind == "resolution" else "support_update_added")

    if event:
        notify_ticket_owner(payload, item, admin_user["user_id"], timestamp)
    item["updated_at"] = item["staff_updated_at"] = timestamp
    result = save_with_attachments(payload, item, files, "admin", destination)
    if not result["ok"]:
        return result
    if event:
        public_notification(item, event)
    return {"ok": True, "feedback_id": item["feedback_id"], "feedback": feedback_view(item, admin_user, include_user=True)}


def append_timeline_event(item, event, actor_user, actor_type, timestamp=None, status=None):
    timestamp = timestamp or now_iso()
    actor_type = clean_author_type(actor_type) or "system"
    actor_private_email = str((actor_user or {}).get("email") or "").strip()
    actor_public_email = (
        public_support_email_for_private(actor_private_email)
        if actor_type == "support"
        else actor_private_email
    )

    item.setdefault("timeline", []).append({
        "event": clean_timeline_event(event) or event,
        "status": clean_status(status) or clean_status(item.get("status")) or "Submitted",
        "timestamp": timestamp,
        "actor": actor_public_email or actor_private_email or "System",
        "actorUid": str((actor_user or {}).get("user_id") or "").strip(),
        "actorEmail": actor_private_email,
        "actorPrivateEmail": actor_private_email if actor_type == "support" else "",
        "actorPublicEmail": actor_public_email,
        "actorType": actor_type,
    })


def append_user_notification(item, message, timestamp=None):
    item.setdefault("notifications", []).append({
        "notification_id": uuid.uuid4().hex,
        "recipient_view": "mine",
        "user_id": item.get("user", {}).get("user_id", ""),
        "message": str(message or "").strip(),
        "created_at": timestamp or now_iso(),
        "read_at": "",
    })


def append_feedback_comment(item, actor_user, comment_text, author_type, timestamp=None, kind="reply"):
    author_type = clean_author_type(author_type) or "user"
    author_private_email = str((actor_user or {}).get("email") or "").strip()
    author_public_email = (
        public_support_email_for_private(author_private_email)
        if author_type == "support"
        else author_private_email
    )
    comment = {
        "commentId": uuid.uuid4().hex,
        "ticketId": item["feedback_id"],
        "kind": kind,
        "visibility": "internal" if kind == "note" else "public",
        "authorName": (actor_user.get("first_name") or "AI Pantry Support") if author_type == "support"
                      else actor_user.get("display_name") or actor_user.get("username") or "Customer",
        "attachments": [],
        "commentText": str(comment_text or "").strip(),
        "authorUid": str((actor_user or {}).get("user_id") or "").strip(),
        "authorEmail": author_private_email,
        "authorPrivateEmail": author_private_email if author_type == "support" else "",
        "authorPublicEmail": author_public_email,
        "authorType": author_type,
        "createdAt": timestamp or now_iso(),
    }
    item.setdefault("comments", []).append(comment)
    return comment


async def send_support_notification(ticket, event_type):
    # TODO: send email from support@recipeshoppinglist.com
    # Subject example:
    # [RSL-FB-1001] Status updated to Investigating
    return {"ok": True, "skipped": True, "event_type": event_type, "ticket_id": display_feedback_id(ticket.get("feedback_id"))}


def queue_support_notification(ticket, event_type):
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        asyncio.run(send_support_notification(ticket, event_type))
    else:
        loop.create_task(send_support_notification(ticket, event_type))


def add_feedback_comment(user, feedback_id, comment_text, files=None):
    if not user:
        return {"ok": False, "errors": ["Sign in before replying to support."]}

    comment_text = str(comment_text or "").strip()
    if not comment_text and not has_uploads(files):
        return {"ok": False, "errors": ["Write a message or attach a file."]}
    if len(comment_text) > 10000:
        return {"ok": False, "errors": ["Use up to 10,000 characters for the message."]}

    snapshot = load_feedback_payload()
    item = find_feedback_in_payload(snapshot, feedback_id)
    decision = None
    config = agent.settings(snapshot)
    if (item and user.get("user_id") and item["user"]["user_id"] == user["user_id"]
            and agent.can_follow_up(item)
            and (item.get("agent", {}).get("state") in {"active", "ready"}
                 or (config["mode"] != "off" and agent.available()))):
        conversation = support_conversation(feedback_view(item)["messages"], comment_text)
        decision = agent.triage(snapshot, user["user_id"], item, config,
                                conversation=conversation, files=has_uploads(files))
    return _save_comment(user, feedback_id, comment_text, files, config, decision, item and item["updated_at"])


@serialize_update
def _save_comment(user, feedback_id, comment_text, files, config, decision, revision):
    payload = load_feedback_payload()
    item = find_feedback_in_payload(payload, feedback_id)

    if not item:
        return {"ok": False, "errors": ["Feedback item was not found."]}

    user_id = str(user.get("user_id") or "")
    owner_id = str(item.get("user", {}).get("user_id") or "")
    user_is_admin = is_feedback_admin(user)

    if not user_id or (owner_id != user_id and not user_is_admin):
        return {"ok": False, "errors": ["Feedback item was not found."]}

    timestamp = now_iso()
    author_type = "support" if user_is_admin and owner_id != user_id else "user"
    if item["status"] == "Closed":
        return {"ok": False, "errors": ["This ticket is closed."]}
    # Recheck before appending the new message. Its own human request must
    # go through triage, but an intervening takeover must win the race.
    automated = author_type == "user" and decision is not None and agent.can_follow_up(item)
    if author_type == "support":
        human_takeover(item, user, timestamp)
    elif item.get("agent") and item["status"] == "Resolved":
        return {"ok": False, "errors": ["Reopen this ticket before replying."]}
    if item["status"] != "Resolved":
        change_status(item, "Awaiting Customer" if author_type == "support" else "Awaiting Support",
                      user, author_type, timestamp)
    comment = append_feedback_comment(item, user, comment_text, author_type, timestamp=timestamp)
    append_timeline_event(
        item,
        "Support Update Added" if author_type == "support" else "User Comment Added",
        user,
        author_type,
        timestamp=timestamp,
        status=item.get("status"),
    )

    stale = item["updated_at"] != revision or config != agent.settings(payload)
    item["updated_at"] = item["staff_updated_at"] = timestamp
    if author_type == "support":
        notify_ticket_owner(payload, item, user_id, timestamp)
    elif automated:
        apply_agent_decision(payload, item, agent.Decision(reason="changed") if stale else decision)
    else:
        record_staff_event(payload, item, "customer_replies", customer=user)

    actor = "admin" if author_type == "support" else "user"
    result = save_with_attachments(payload, item, files, actor, comment["attachments"])
    if not result["ok"]:
        return result
    if author_type == "support" or (automated and item["agent"]["state"] == "active"):
        public_notification(item, "support_update_added")
    return {"ok": True, "feedback": feedback_view(item, user, include_user=author_type == "support")}


@serialize_update
def reopen_feedback_ticket(user, feedback_id):
    if not user:
        return {"ok": False, "errors": ["Sign in before reopening a ticket."]}

    payload = load_feedback_payload()
    item = find_feedback_in_payload(payload, feedback_id)
    user_id = str(user.get("user_id") or "")

    if not user_id or not item or item.get("user", {}).get("user_id") != user_id:
        return {"ok": False, "errors": ["Feedback item was not found."]}

    if item.get("status") != "Resolved":
        return {"ok": False, "errors": ["Only resolved tickets can be reopened."]}

    timestamp = now_iso()
    change_status(item, "Reopened", user, "user", timestamp)
    if item.get("agent", {}).get("state") == "resolved":
        item["agent"].update(state="escalated", reason="reopened")
    record_staff_event(payload, item, "reopened", customer=user)
    item["updated_at"] = item["staff_updated_at"] = timestamp
    save_feedback_payload(payload)
    public_notification(item, "ticket_reopened")
    return {"ok": True, "feedback": feedback_view(item, user)}


@serialize_update
def mark_feedback_notifications_read(user, feedback_id, *, staff=False, through=None):
    user_id = str((user or {}).get("user_id") or "")
    payload = load_feedback_payload()
    item = find_feedback_in_payload(payload, feedback_id)
    authorized = is_feedback_admin(user) if staff else item and item["user"]["user_id"] == user_id
    if not item or not user_id or not authorized:
        return {"ok": False, "errors": ["Feedback item was not found."]}

    # A reply received after the displayed snapshot must remain unread.
    if staff:
        size = len(staff_inbox(item, user_id))
        if not str(through).isdigit() or len(str(through)) > 10 or int(through) > size:
            return {"ok": False, "errors": ["Invalid read position."]}
        acknowledge_staff(item, user_id, through=int(through))
    else:
        notifications = user_notifications_for_feedback(item, user)
        if through is not None and not any(n["notification_id"] == through for n in notifications):
            return {"ok": False, "errors": ["Invalid read position."]}
        timestamp = now_iso()
        for notification in notifications:
            if not notification.get("read_at"):
                notification["read_at"] = timestamp
            if notification["notification_id"] == through:
                break

    save_feedback_payload(payload)
    return {"ok": True}


def save_with_attachments(payload, ticket, files, actor, destination, timestamp=None):
    return uploads.save_batch(
        FEEDBACK_UPLOAD_DIR, secure_feedback_id(ticket["feedback_id"]), files, actor,
        timestamp or ticket["updated_at"], destination, lambda: save_feedback_payload(payload),
    )


def get_feedback_attachment(user, feedback_id, attachment_id):
    user_id = (user or {}).get("user_id")
    if not user_id:
        return None
    item = find_feedback_in_payload(load_feedback_payload(), feedback_id)
    if not item or (item["user"]["user_id"] != user_id and not is_feedback_admin(user)):
        return None
    groups = [item["attachments"], item["admin_attachments"]]
    groups.extend(comment["attachments"] for comment in item["comments"]
                  if comment["visibility"] == "public" or is_feedback_admin(user))
    for group in groups:
        for attachment in group:
            if attachment["attachment_id"] == attachment_id:
                path = uploads.attachment_path(
                    FEEDBACK_UPLOAD_DIR, secure_feedback_id(item["feedback_id"]), attachment["path"]
                )
                if path:
                    return attachment, path
    return None


def next_feedback_id(payload):
    highest = 1000

    for item in payload.get("feedback", []):
        match = re.search(r"(\d+)$", str(item.get("feedback_id") or ""))
        if match:
            highest = max(highest, int(match.group(1)))

    return f"FB-{highest + 1}"


def find_feedback_in_payload(payload, feedback_id):
    feedback_id = normalize_feedback_id_lookup(feedback_id)
    return next(
        (
            item
            for item in payload.get("feedback", [])
            if normalize_feedback_id_lookup(item.get("feedback_id")) == feedback_id
        ),
        None,
    )


def normalize_feedback_id_lookup(feedback_id):
    feedback_id = str(feedback_id or "").strip().upper()
    feedback_id = feedback_id[1:] if feedback_id.startswith("#") else feedback_id
    return feedback_id[4:] if feedback_id.startswith("RSL-") else feedback_id


def clean_feedback_type(value):
    value = str(value or "").strip()
    return value if value in FEEDBACK_TYPES else ""


def clean_status(value):
    value = str(value or "").strip()
    value = LEGACY_STATUS_MAP.get(value, value)
    return value if value in FEEDBACK_STATUSES else ""


def clean_priority(value):
    value = str(value or "").strip().title()
    return value if value in FEEDBACK_PRIORITIES else ""


def clean_timeline_event(value):
    value = str(value or "").strip()
    value = LEGACY_STATUS_MAP.get(value, value)
    if value in FEEDBACK_STATUSES or value in TIMELINE_EVENTS:
        return value
    return ""


def clean_author_type(value):
    value = str(value or "").strip().lower()
    return value if value in {"user", "support", "system"} else ""


def clean_attachment_type(value):
    value = str(value or "").strip().lower()
    return value if value in {"screenshot", "file", "support"} else ""


def infer_actor_type(actor_email, event):
    actor_email = str(actor_email or "").strip()
    event = str(event or "").strip()

    if get_public_support_identity(actor_email) == SUPPORT_EMAIL or event in {
        "Acknowledged",
        "Investigating",
        "Support Update Added",
        "Resolution Notes Added",
        "Resolved",
        "Closed",
    }:
        return "support"

    return "system" if actor_email.lower() == "system" or not actor_email else "user"


def is_feedback_admin(user):
    return is_admin_user(user) and accounts.account_status(user) == "active"


def secure_feedback_id(feedback_id):
    return re.sub(r"[^A-Za-z0-9_-]+", "", str(feedback_id or ""))[:40] or uuid.uuid4().hex


def format_display_datetime(value):
    parsed = parse_iso_datetime(value)

    if not parsed:
        return ""

    hour = parsed.strftime("%I").lstrip("0") or "0"
    minute = parsed.strftime("%M")
    meridiem = parsed.strftime("%p")
    return f"{parsed.strftime('%B')} {parsed.day}, {parsed.year} {hour}:{minute} {meridiem} UTC"


def parse_iso_datetime(value):
    try:
        stamp = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
        return stamp.astimezone(timezone.utc).replace(tzinfo=None) if stamp.tzinfo else stamp
    except ValueError:
        return None
