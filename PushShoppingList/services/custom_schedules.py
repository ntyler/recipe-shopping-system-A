"""Account-owned custom recaps. Apply one named change under the account write lock."""
import re
from uuid import uuid4

FIELD = "custom_spending_summaries"
LEGACY = "custom_spending_schedule"
DEFAULT_RETRY = {"count": 3, "minutes": 5}
MAX_RETRIES = 5
RETRY_MINUTES = (5, 10, 15, 30, 60, 120)
# Preserve the original three email waits for accounts with no saved preference.
DEFAULT_EMAIL_RETRY = {"count": 3, "minutes": "increasing"}
# Keep the existing 5 and 15 minute waits for phone alerts about failed emails.
DEFAULT_EMAIL_PUSH_RETRY = {"count": 2, "minutes": "increasing"}
# Existing accounts send the final email once until they opt into retries.
DEFAULT_PHONE_FAILURE_EMAIL_RETRY = {"count": 0, "minutes": "increasing"}
EMAIL_RETRY_STEPS = (5, 15, 60, 120, 240)
STALE = "This summary changed on another device. Reopen it before saving."
STALE_TEST = "This summary changed on another device. Reopen it before sending a test."


class Conflict(ValueError):
    pass


def entries(user):
    """Expose the original schedule once, retaining its cycle and delivery history."""
    if FIELD in user:
        return user[FIELD]
    original = user.get(LEGACY)
    if not original:
        return []
    active = user.get("notification_preferences", {}).get("custom_spending", False)
    return [dict(id="original", name="Custom spending", revision=1, enabled=bool(active), schedule=original)]


def lookup(user, item_id):
    return next((item for item in entries(user) if item["id"] == item_id), None)


def _valid_name(name):
    return isinstance(name, str) and 1 <= len(name) <= 60 and name == name.strip() and name.isprintable()


def valid_retry(policy):
    return (isinstance(policy, dict) and set(policy) == {"count", "minutes"}
            and type(policy["count"]) is int and 0 <= policy["count"] <= MAX_RETRIES
            and type(policy["minutes"]) is int and policy["minutes"] in RETRY_MINUTES)


def valid_email_retry(policy):
    return valid_retry(policy) or (
        isinstance(policy, dict) and set(policy) == {"count", "minutes"}
        and type(policy["count"]) is int and 0 <= policy["count"] <= MAX_RETRIES
        and policy["minutes"] == "increasing"
    )


def email_retry(user):
    policy = user.get("summary_failure_email_retry")
    return policy.copy() if valid_email_retry(policy) else DEFAULT_EMAIL_RETRY.copy()


def email_push_retry(user):
    policy = user.get("summary_email_failure_push_retry")
    return policy.copy() if valid_email_retry(policy) else DEFAULT_EMAIL_PUSH_RETRY.copy()


def phone_failure_email_retry(user):
    policy = user.get("summary_phone_failure_email_retry")
    return policy.copy() if valid_email_retry(policy) else DEFAULT_PHONE_FAILURE_EMAIL_RETRY.copy()


def email_retry_delays(policy):
    if policy["minutes"] == "increasing":
        return EMAIL_RETRY_STEPS[:policy["count"]]
    return (policy["minutes"],) * policy["count"]


def valid_collection(items):
    from . import custom_spending, spending_summaries

    if not isinstance(items, list):
        return False
    ids, names = set(), set()
    for item in items:
        if not isinstance(item, dict) or set(item) - {"retry"} != {"id", "name", "enabled", "revision", "schedule"}:
            return False
        if "retry" in item and not valid_retry(item["retry"]):
            return False
        key, name = item["id"], item["name"]
        if (not isinstance(key, str) or not re.fullmatch(r"original|[0-9a-f]{32}", key) or key in ids
                or not _valid_name(name) or name.casefold() in names
                or type(item["enabled"]) is not bool or type(item["revision"]) is not int or item["revision"] < 1
                or not spending_summaries.valid_record(custom_spending, item["schedule"])):
            return False
        ids.add(key)
        names.add(name.casefold())
    return True


def for_test(user, payload):
    """Return the sendable configuration and the saved version to recheck before publishing."""
    from . import custom_spending, spending_summaries

    reference, draft = {"id", "revision"}, {"name", "schedule"}
    if not isinstance(payload, dict) or set(payload) not in (reference, draft, reference | draft):
        raise ValueError("Choose a saved summary or enter a valid draft.")
    saved = None
    if "id" in payload:
        saved = lookup(user, payload["id"])
        if not saved or type(payload["revision"]) is not int or payload["revision"] != saved["revision"]:
            raise Conflict(STALE_TEST)
    if "schedule" not in payload:
        return dict(name=saved["name"], schedule=spending_summaries.options(custom_spending, saved["schedule"])), saved
    if not _valid_name(payload["name"]):
        raise ValueError("Enter a summary name of up to 60 characters.")
    return dict(name=payload["name"], schedule=payload["schedule"]), saved


def restart(item, now):
    from . import custom_spending, spending_summaries

    schedule = item["schedule"]
    selection = spending_summaries.options(custom_spending, schedule)
    item["schedule"] = spending_summaries.make_schedule(custom_spending, selection, schedule, now)


def change(user, command, now):
    from . import custom_spending, spending_summaries

    action = command.get("action") if isinstance(command, dict) else None
    if action not in ("create", "update", "pause", "resume", "delete"):
        raise ValueError("Choose a valid summary action.")
    expected = {"action"}
    if action != "create":
        expected.update(("id", "revision"))
    if action in ("create", "update"):
        expected.update(("name", "schedule"))
        if "retry" in command:
            if not valid_retry(command["retry"]):
                raise ValueError("Choose 0 to 5 retries and a valid wait time.")
            expected.add("retry")
    if set(command) != expected:
        raise ValueError("Invalid summary details.")

    items = entries(user)
    if action == "create":
        item = dict(id=uuid4().hex, enabled=True, revision=0)
    else:
        item = next((row for row in items if row["id"] == command["id"]), None)
        if item is None or type(command["revision"]) is not int or item["revision"] != command["revision"]:
            raise Conflict(STALE)

    if action in ("create", "update"):
        name = command["name"]
        if not _valid_name(name):
            raise ValueError("Enter a summary name of up to 60 characters.")
        if any(row["id"] != item["id"] and row["name"].casefold() == name.casefold() for row in items):
            raise ValueError("Choose a different name. A summary with that name already exists.")
        schedule = spending_summaries.make_schedule(custom_spending, command["schedule"], item.get("schedule", {}), now)
        item.update(name=name, schedule=schedule)
        if "retry" in command:
            item["retry"] = command["retry"].copy()
        if action == "create":
            items.append(item)
    elif action == "delete":
        items.remove(item)
    else:
        if action == "resume":
            restart(item, now)
        item["enabled"] = action == "resume"
    item["revision"] += 1
    user[FIELD] = items
    user.pop(LEGACY, None)
    user.setdefault("notification_preferences", {})["custom_spending"] = any(row["enabled"] for row in items)
    return item["id"]
