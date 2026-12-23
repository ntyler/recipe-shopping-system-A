"""The in-app inbox projects authorized support events, without copying ticket content."""
from collections import defaultdict
from datetime import datetime
import uuid

from PushShoppingList.services import feedback_service as tickets


CUSTOMER_TOPICS = {
    "support_replies": ("Support replies", "When the support team replies to your ticket."),
    "ticket_status": ("Status changes", "When support changes the status or closes your ticket."),
    "resolutions": ("Resolutions", "When support resolves your ticket or adds a resolution."),
}
STAFF_TOPICS = {
    "new_tickets": ("New tickets", "When a customer submits a ticket."),
    "customer_replies": ("Customer replies", "When a customer adds a public reply."),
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
    return [
        {"key": key, "label": label, "description": description,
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
            title = "Support replied"
        elif event == "Resolution Notes Added":
            title = "Resolution added"
        elif event in tickets.FEEDBACK_STATUSES:
            title = "Ticket " + event.lower()
        else:
            continue
        titles[entry["timestamp"]] = (tickets.customer_notice_topic(event), title)
    return titles


def _events(payload, user):
    """Yield a public event and its private read target, scoped to this viewer."""
    uid = user["user_id"]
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
                yield (_event(uid, item, "admin", pos, topic, STAFF_TITLES[topic], stamp, pos > seen and pos not in extra),
                       item, pos)


def inbox(user, *, state="all", view="", topic="", search="", limit=0):
    payload = tickets.load_feedback_payload()
    events = []
    unread_tickets = {"mine": {}, "admin": {}}
    for event, item, _ in _events(payload, user):
        events.append(event)
        if event["unread"]:
            role = event["view"]
            unread_tickets[role][event["ticket"]] = item["staff_updated_at" if role == "admin" else "updated_at"]
    events.sort(key=lambda e: tickets.parse_iso_datetime(e["created_at"]) or datetime.min, reverse=True)
    unread = [event for event in events if event["unread"]]
    result = {
        "viewer": user["user_id"],
        "total": len(events),
        "unread_count": len(unread),
        "recent": events[:6],
        "unread_tickets": unread_tickets,
        # Mark all acknowledges exactly this snapshot, including older pages.
        "unread_ids": [event["id"] for event in unread],
        "views": sorted({e["view"] for e in events}),
    }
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
            items=matches[:limit], matches=len(matches), preferences=preferences(payload, user),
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
    for event, item, target in found.values():
        if not event["unread"]:
            continue
        changed = True
        if event["view"] == "admin":
            positions[item["feedback_id"]].append(target)
        else:
            target["read_at"] = now
    if changed:
        for item in payload["feedback"]:
            if item["feedback_id"] in positions:
                tickets.acknowledge_staff(item, user["user_id"], positions=positions[item["feedback_id"]])
        tickets.save_feedback_payload(payload)
    return True
