"""The in-app inbox projects authorized support events, without copying ticket content."""
from collections import defaultdict
from datetime import datetime
import uuid

from PushShoppingList.services import feedback_service as tickets


def _event(user_id, item, view, key, title, stamp, unread):
    ticket = item["feedback_id"]
    identity = f"support/{user_id}/{view}/{ticket}/{key}"
    return {
        "id": uuid.uuid5(uuid.NAMESPACE_URL, identity).hex,
        "category": "support",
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
        titles[entry["timestamp"]] = title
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
                yield (_event(uid, item, "mine", notice["notification_id"],
                              titles.get(stamp, "Support updated your ticket"), stamp,
                              not notice["read_at"]), item, notice)
        if staff:
            seen, extra = tickets.staff_read_positions(item, uid)
            for pos, (stamp, title) in enumerate(tickets.staff_inbox(item, uid), 1):
                if not title:
                    continue
                yield (_event(uid, item, "admin", pos, title, stamp, pos > seen and pos not in extra),
                       item, pos)


def inbox(user, *, state="all", view="", search="", limit=0):
    events = []
    unread_tickets = {"mine": {}, "admin": {}}
    for event, item, _ in _events(tickets.load_feedback_payload(), user):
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
        matches = [
            e for e in events
            if (not view or view == e["view"])
            and (state == "all" or e["unread"] == (state == "unread"))
            and (not query or query in " ".join((e["reference"], e["subject"], e["title"])).casefold())
        ]
        result.update(items=matches[:limit], matches=len(matches))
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
