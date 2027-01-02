"""The in-app inbox projects authorized support events, without copying ticket content."""
from collections import defaultdict
from datetime import datetime
import uuid
import json
import sqlite3

from PushShoppingList.services import feedback_service as tickets
from PushShoppingList.services import keep_reminders, user_account_service as accounts_service
from PushShoppingList.services import durable_document_runtime_service as documents
from PushShoppingList.services.storage_service import scoped_package_path


CUSTOMER_TOPICS = {
    "pantry_keep_history": ("Pantry Undo & Redo", "{lead} before Keep history and its saved checkbox selections expire."),
    "budget_alerts": ("Budget alerts", "When a monthly grocery or category budget is close to, at or over its limit."),
    "spending_summary_failures": ("Spending summary failures", "When a scheduled custom summary runs out of retries or fails with retries off."),
    "summary_email_failures": ("Summary email failures", "When a custom summary alert email fails on its last attempt."),
    "summary_email_push_failures": ("Phone alert failures", "When the push about a failed summary email can’t be sent and no retries remain."),
    "meal": ("Meal plans", "When meals are added to your plan."),
    "price": ("Price drops", "When a saved product drops in price."),
    "scan": ("Product scans", "Updates from product scans on this device."),
    "handoff": ("Shared shopping trips", "Messages, substitutions and purchases from your shopper."),
    "activity": ("Background tasks", "Show running jobs in the bell while they finish."),
    "imports": ("Imports", "When a recipe or menu import finishes or needs attention."),
    "menu_updates": ("Menu monitoring", "Website changes and issues for menus you monitor."),
    "recipe_pdfs": ("Recipe PDFs", "When a shared recipe PDF is ready or needs attention."),
    "support_replies": ("Support replies", "When the support team replies to your ticket."),
    "ticket_status": ("Status changes", "When support changes the status or closes your ticket."),
    "resolutions": ("Resolutions", "When support resolves your ticket or adds a resolution."),
}
STAFF_TOPICS = {
    "new_tickets": ("New tickets", "When a new or escalated ticket needs human support."),
    "customer_replies": ("Customer replies", "When a customer replies on a ticket handled by staff."),
    "assignments": ("Assignments", "When another team member assigns a ticket to you."),
    "reopened": ("Reopened tickets", "When a customer reopens a resolved ticket."),
}
STAFF_TITLES = {
    "new_tickets": "New support ticket",
    "customer_replies": "Customer replied",
    "assignments": "Ticket assigned to you",
    "reopened": "Customer reopened ticket",
}


def topics_for(user):
    if tickets.is_feedback_admin(user):
        return {**CUSTOMER_TOPICS, **STAFF_TOPICS}
    return CUSTOMER_TOPICS


def preferences(payload, user):
    muted = payload.get("notification_mutes", {}).get(user["user_id"], [])
    lead = accounts_service.KEEP_REMINDER_OPTIONS[accounts_service.keep_reminder_hours(user)]
    return [
        {"key": key, "label": label, "description": description.format(lead=lead),
         "view": "admin" if key in STAFF_TOPICS else "mine", "enabled": key not in muted}
        for key, (label, description) in topics_for(user).items()
    ]


@tickets.serialize_update
def update_preferences(user, patch):
    allowed = topics_for(user)
    if not isinstance(patch, dict) or not patch or any(
        key not in allowed or not isinstance(value, bool) for key, value in patch.items()
    ):
        return False
    payload = tickets.load_feedback_payload()
    accounts = payload.setdefault("notification_mutes", {})
    uid = user["user_id"]
    muted = set(accounts.get(uid, []))
    for key, enabled in patch.items():
        if enabled:
            muted.discard(key)
        else:
            muted.add(key)
    if muted:
        accounts[uid] = sorted(muted)
    else:
        accounts.pop(uid, None)
    tickets.save_feedback_payload(payload)
    return True


def _event(user_id, item, view, key, topic, title, stamp, unread):
    ticket = item["feedback_id"]
    identity = f"support/{user_id}/{view}/{ticket}/{key}"
    return {
        "id": uuid.uuid5(uuid.NAMESPACE_URL, identity).hex,
        "category": "support",
        "topic": topic,
        "view": view,
        "ticket": ticket,
        "reference": tickets.display_feedback_id(ticket),
        "subject": item["subject"],
        "title": title,
        "created_at": stamp,
        "unread": unread,
    }


def _customer_titles(item):
    # A reply and its automatic status change are one customer notification.
    titles = {}
    for entry in item["timeline"]:
        if entry["actorType"] != "support":
            continue
        event = entry["event"]
        if event == "Support Update Added":
            title = "AI assistant replied" if entry["actorUid"] == tickets.agent.IDENTITY["user_id"] else "Support replied"
        elif event == "Resolution Notes Added":
            title = "Resolution added"
        elif event in tickets.FEEDBACK_STATUSES:
            title = "Ticket " + event.lower()
        else:
            continue
        titles[entry["timestamp"]] = (tickets.customer_notice_topic(event), title)
    return titles


SHOPPING_READS = scoped_package_path("shopping_notification_reads.json")


def _read_positions():
    if not SHOPPING_READS.exists():
        return {}
    positions = json.loads(SHOPPING_READS.read_text(encoding="utf-8"))
    if not isinstance(positions, dict):
        raise tickets.FeedbackUnavailable
    return positions


def _summary_failures(user, read):
    from . import custom_push_history as history, custom_schedules

    uid = user["user_id"]
    summaries = {entry["id"]: entry["name"] for entry in custom_schedules.entries(user)}
    if not summaries:
        return
    connected = accounts_service.notifications_enabled(user) and bool(accounts_service.notification_topic(user))
    for failure in history.exhausted_deliveries(uid):
        summary_id = failure["summary_id"]
        if summary_id not in summaries:
            continue
        identity = f'spending-failure/{uid}/{summary_id}/{failure["failure_id"]}'
        key = uuid.uuid5(uuid.NAMESPACE_URL, identity).hex
        retries = failure["retry_limit"]
        label = "1 retry" if retries == 1 else f"{retries} retries"
        reason = history.failure_reason(failure["http_code"], failure["failure_kind"])
        uncertain = failure["status"] == "unknown"
        if uncertain:
            reason = history.failure_reason(failure["original_code"], failure["original_kind"])
            reason += " Resend unconfirmed. Check your phone."
        elif failure["attempt_id"] != failure["failure_id"]:
            reason = "Manual resend failed. " + reason
        if not connected and not uncertain:
            reason += " Enable push in Settings to resend."
        yield (dict(id=key, category="summary-failure", view="mine", topic="spending_summary_failures",
                    summary_id=summary_id, attempt_id=failure["attempt_id"], can_resend=connected and not uncertain,
                    title=summaries[summary_id], subject=reason,
                    reference=f"Failed after {label}" if retries else "Delivery failed · retries off",
                    created_at=failure["attempted_at"], unread=key not in read), None, key)


def _summary_email_failures(user, read):
    from . import custom_push_history as history, custom_schedules

    uid = user["user_id"]
    summaries = {entry["id"] for entry in custom_schedules.entries(user)}
    if not summaries:
        return
    verified = accounts_service.can_receive_summary_email(user)
    for failure in history.exhausted_emails(uid, (user.get("email") or "").strip()):
        if failure["summary_id"] not in summaries:
            continue
        identity = f'summary-email-failure/{uid}/{failure["failure_id"]}'
        key = uuid.uuid5(uuid.NAMESPACE_URL, identity).hex
        retries = failure["retry_limit"]
        label = "1 retry" if retries == 1 else f"{retries} retries"
        reference = f"Email failed after {label}" if retries else "Email failed · retries off"
        reason = failure["reason"] or "The mail server did not accept this alert."
        can_resend = False
        if failure["status"] == "unknown":
            update = ("Email resend unconfirmed. Check your inbox." if failure["latest_result"]
                      else "Waiting for the resend result.")
            reason = f'{failure["original_reason"]} {update}'
        else:
            if failure["email_id"] != failure["failure_id"]:
                reason = "Resend failed. " + reason
            if not failure["same_recipient"]:
                reason += " The original address no longer matches your account."
            elif not verified:
                reason += " Verify your account email before resending."
            else:
                can_resend = bool(failure["has_body"])
        yield (dict(id=key, category="summary-email-failure", view="mine", topic="summary_email_failures",
                    summary_id=failure["summary_id"], email_id=failure["email_id"], can_resend=can_resend,
                    title=failure["summary_name"], subject=reason, reference=reference,
                    created_at=failure["completed_at"], unread=key not in read), None, key)


def _summary_email_push_failures(user, read):
    from . import custom_push_history as history, custom_schedules

    uid = user["user_id"]
    summaries = {entry["id"] for entry in custom_schedules.entries(user)}
    if not summaries:
        return
    connected = accounts_service.notifications_enabled(user) and bool(accounts_service.notification_topic(user))
    for failure in history.exhausted_email_pushes(uid, (user.get("email") or "").strip()):
        if failure["summary_id"] not in summaries:
            continue
        identity = f'summary-email-push-failure/{uid}/{failure["failure_id"]}'
        key = uuid.uuid5(uuid.NAMESPACE_URL, identity).hex
        retries = failure["retry_number"]
        reference = "Phone alert failed"
        if retries:
            reference += " after 1 retry" if retries == 1 else f" after {retries} retries"
        elif not failure["retry_limit"]:
            reference += " · retries off"
        reason = failure["reason"] or "The push service rejected this notification."
        can_resend = False
        if failure["status"] == "unknown":
            update = ("Resend unconfirmed. Check your phone." if failure["latest_result"]
                      else "Waiting for the resend result.")
            reason = f'{failure["original_reason"]} {update}'
        else:
            if failure["attempt_id"] != failure["failure_id"]:
                reason = "Resend failed. " + reason
            if not failure["same_recipient"]:
                reason += " The original email address no longer matches your account."
            elif not connected:
                reason += " Enable push in Settings to resend."
            else:
                can_resend = True
        yield (dict(id=key, category="summary-email-push-failure", view="mine", topic="summary_email_push_failures",
                    summary_id=failure["summary_id"], attempt_id=failure["attempt_id"], can_resend=can_resend,
                    title=failure["summary_name"], subject=reason, reference=reference,
                    created_at=failure["completed_at"], unread=key not in read), None, key)


def _shopping_events(user, muted):
    from PushShoppingList.services.storage_service import active_user_id
    uid = user["user_id"]
    if active_user_id() != uid:
        return
    from PushShoppingList.services import meal_plan_service, product_selection_service, shopping_workspace
    read = _read_positions()
    if "spending_summary_failures" not in muted:
        try:
            yield from _summary_failures(user, read)
        except (sqlite3.Error, OSError):
            from flask import current_app
            current_app.logger.warning("Spending summary alerts are temporarily unavailable.")
    if "summary_email_failures" not in muted:
        try:
            yield from _summary_email_failures(user, read)
        except (sqlite3.Error, OSError):
            from flask import current_app
            current_app.logger.warning("Summary email alerts are temporarily unavailable.")
    if "summary_email_push_failures" not in muted:
        try:
            yield from _summary_email_push_failures(user, read)
        except (sqlite3.Error, OSError):
            from flask import current_app
            current_app.logger.warning("Summary email push alerts are temporarily unavailable.")
    if keep_reminders.TOPIC not in muted:
        try:
            for notice in keep_reminders.due(user):
                notice["unread"] = notice["id"] not in read
                yield notice, None, notice["id"]
        except (sqlite3.Error, OSError, ValueError):
            from flask import current_app
            current_app.logger.warning("Pantry Keep history is unavailable", exc_info=True)
    if "budget_alerts" not in muted:
        from . import budget_alerts
        from PushShoppingList.routes.main_routes import request_local_calendar_date
        for notice in budget_alerts.active(uid, request_local_calendar_date()):
            notice["unread"] = notice["id"] not in read
            yield notice, None, notice["id"]

    def event(category, target, stamp, title, subject, action):
        identity = shopping_workspace.key(uid, category, target, stamp)
        return (dict(id=identity, category=category, view="mine", topic=category, **target,
                     title=title, subject=subject, reference=action, created_at=stamp, unread=identity not in read),
                None, identity)
    meals = [] if "meal" in muted else meal_plan_service.load_meal_plan()["meals"]
    for meal in meals:
        notice, item, identity = event("meal", dict(meal=meal["id"], date=meal["date"]), meal["created_at"],
                                       meal["meal_type"].title()+" planned", meal["recipe_name"]+" · "+meal["date"], "View meal plan")
        # Display metadata must not change the identity of an already read notice.
        notice["meal_type"] = meal["meal_type"]
        # Older multi-day entries only share a recipe and creation timestamp.
        if meal.get("batch_id") or meal.get("plan_id"):
            notice["meal_group"] = shopping_workspace.key(uid, meal.get("plan_id"), meal.get("batch_id"))
        else:
            notice["meal_group"] = shopping_workspace.key(uid, meal["recipe_url"], meal["created_at"])
        yield notice, item, identity
    if "price" in muted:
        return
    data = product_selection_service.load_product_choices()
    if data.get("price_drops"):
        offers = shopping_workspace.catalog(data)
        for oid, drop in data["price_drops"].items():
            offer = offers.get(oid)
            if offer and offer["cents"] == drop["now"] and offer["available"] is not False:
                yield event("price", dict(offer=oid), drop["created_at"], "Price dropped",
                            f'{offer["name"]} · {offer["label"]} · {drop["now"]/100:.2f} {offer["currency"]}',
                            "Compare prices")


def _pdf_events(uid):
    from . import pdf_publication_jobs as pdf, storage_service
    if storage_service.active_user_id() != uid:
        return
    read = _read_positions()
    for job in pdf.recent(uid):
        data = job["input_payload"]
        if (not data["notify"] or job["status"] not in ("completed", "failed")
                or job["result_payload"].get("pdf_deleted_with_recipe")):
            continue
        ready = job["status"] == "completed"
        key = uuid.uuid5(uuid.NAMESPACE_URL, f'pdf/{uid}/{job["id"]}').hex
        yield (dict(id=key, category="pdf", view="mine", topic="recipe_pdfs", job=job["id"],
                    url=data["url"], subject=data["title"], ready=ready,
                    title="Shared PDF ready" if ready else "PDF update failed",
                    reference="Open PDF" if ready else "Review and retry",
                    created_at=job["completed_at"], unread=key not in read), None, key)


def _import_events(uid):
    from . import import_result_service, storage_service

    if storage_service.active_user_id() != uid:
        return
    read = _read_positions()
    for job in import_result_service.finished_imports(uid):
        result = import_result_service.import_summary(job)
        if not result:
            continue
        key = uuid.uuid5(uuid.NAMESPACE_URL, f'import/{uid}/{job["id"]}').hex
        book = result["cookbook_id"] if result["saved"] or result["outcome"] == "duplicates" else ""
        yield (dict(id=key, category="import", view="mine", topic="imports", job=job["id"],
                    cookbook_id=book, subject=result["description"], title=result["title"],
                    images=bool(book and job["result_payload"].get("missing_images") and
                                not job["result_payload"].get("generate_dish_images")),
                    recipes=bool(result["menu"] and result["saved"] and not job["result_payload"].get("auto_enrich")
                                 and job["job_type"] == "menu-import" and job["status"] == "completed"),
                    reference="View cookbook" if book else "Review import",
                    created_at=job["completed_at"], unread=key not in read), None, key)


def _events(payload, user):
    """Yield a public event and its private read target, scoped to this viewer."""
    uid = user["user_id"]
    muted = payload.get("notification_mutes", {}).get(uid, [])
    if not accounts_service.alerts_allowed(user):
        return
    yield from _shopping_events(user, muted)
    if "recipe_pdfs" not in muted:
        yield from _pdf_events(uid)
    if "imports" not in muted:
        yield from _import_events(uid)
    if "menu_updates" not in muted:
        from . import menu_monitor_service
        read = None
        for event in menu_monitor_service.events(uid):
            if read is None:
                read = _read_positions()
            event["unread"] = event["id"] not in read
            yield event, None, event["id"]
    staff = tickets.is_feedback_admin(user)
    for item in payload["feedback"]:
        if item["user"]["user_id"] == uid:
            notices = tickets.user_notifications_for_feedback(item, user)
            titles = _customer_titles(item)
            for notice in notices:
                stamp = notice["created_at"]
                topic, title = titles.get(stamp, ("ticket_status", "Support updated your ticket"))
                yield (_event(uid, item, "mine", notice["notification_id"], topic, title, stamp,
                              not notice["read_at"]), item, notice)
        if staff:
            seen, extra = tickets.staff_read_positions(item, uid)
            for pos, (stamp, topic) in enumerate(tickets.staff_inbox(item, uid), 1):
                if not topic:
                    continue
                # Position one is always the original submission, even when
                # the assistant starts helping much later on an older ticket.
                title = "Human support needed" if topic == "new_tickets" and pos > 1 else STAFF_TITLES[topic]
                yield (_event(uid, item, "admin", pos, topic, title, stamp, pos > seen and pos not in extra),
                       item, pos)


def inbox(user, *, state="all", view="", topic="", search="", limit=0):
    payload = tickets.load_feedback_payload()
    events = []
    unread_tickets = {"mine": {}, "admin": {}}
    for event, item, _ in _events(payload, user):
        events.append(event)
        if event["unread"] and item is not None:
            role = event["view"]
            unread_tickets[role][event["ticket"]] = item["staff_updated_at" if role == "admin" else "updated_at"]
    events.sort(key=lambda e: tickets.parse_iso_datetime(e["created_at"]) or datetime.min, reverse=True)
    unread = [event for event in events if event["unread"]]
    result = {
        "viewer": user["user_id"],
        "notifications_paused": not accounts_service.alerts_allowed(user),
        "preferences": preferences(payload, user),
        "budget_alerts_muted": "budget_alerts" in payload.get("notification_mutes", {}).get(user["user_id"], []),
        "total": len(events),
        "unread_count": len(unread),
        "recent": events[:6],
        "drawer": events,
        "unread_tickets": unread_tickets,
        # Mark all acknowledges exactly this snapshot, including older pages.
        "unread_ids": [event["id"] for event in unread],
        "views": sorted({e["view"] for e in events}),
    }
    from .import_activity import active_tasks
    result["activity"] = active_tasks(user["user_id"])
    muted = payload.get("notification_mutes", {}).get(user["user_id"], [])
    for job in result["activity"]:
        if (result["notifications_paused"] or "activity" in muted
                or ("imports" in muted and job["job_type"].endswith("-import"))
                or ("recipe_pdfs" in muted and "pdf" in job["job_type"])):
            job["muted"] = True
    if limit:
        query = search.strip().casefold()
        filtered = [
            e for e in events
            if (not view or view == e["view"]) and (not topic or topic == e["topic"])
            and (not query or query in " ".join((e["reference"], e["subject"], e["title"])).casefold())
        ]
        count = sum(e["unread"] for e in filtered)
        matches = [e for e in filtered if state == "all" or e["unread"] == (state == "unread")]
        result.update(
            items=matches[:limit], matches=len(matches),
            topics=sorted({e["topic"] for e in events}),
            counts={"all": len(filtered), "unread": count, "read": len(filtered) - count},
        )
    return result


@tickets.serialize_update
def acknowledge(user, ids):
    """Validate the whole request against current permissions before writing anything."""
    payload = tickets.load_feedback_payload()
    wanted = set(ids)
    found = {e["id"]: (e, item, target) for e, item, target in _events(payload, user) if e["id"] in wanted}
    if wanted != found.keys():
        return False
    now = tickets.now_iso()
    positions = defaultdict(list)
    changed = False
    shopping_reads = {}
    for event, item, target in found.values():
        if not event["unread"]:
            continue
        if item is None:
            shopping_reads[target] = now
            continue
        changed = True
        if event["view"] == "admin":
            positions[item["feedback_id"]].append(target)
        else:
            target["read_at"] = now
    if shopping_reads:
        documents.atomic_write_json(SHOPPING_READS, {**_read_positions(), **shopping_reads})
    if changed:
        for item in payload["feedback"]:
            if item["feedback_id"] in positions:
                tickets.acknowledge_staff(item, user["user_id"], positions=positions[item["feedback_id"]])
        tickets.save_feedback_payload(payload)
    return True
