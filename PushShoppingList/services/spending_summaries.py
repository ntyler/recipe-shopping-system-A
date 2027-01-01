"""One background monitor for the account's independent weekly and monthly recaps."""
from datetime import date, datetime, timedelta, timezone
from threading import Thread
from time import sleep
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import monthly_spending, user_account_service as accounts, weekly_spending
from .file_lock_service import process_lock
from .storage_service import workspace_data_root


REPORTS = (weekly_spending, monthly_spending)


def zone(name):
    if not isinstance(name, str) or not 0 < len(name) <= 100:
        raise ValueError("Choose a valid time zone.")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise ValueError("Choose a valid time zone.") from exc


def validate(report, selection):
    if (not isinstance(selection, dict) or selection.keys() != report.DEFAULT.keys()
            or type(selection["hour"]) is not int or not 0 <= selection["hour"] <= 23):
        raise ValueError("Choose a valid time for your spending summary.")
    if report is weekly_spending and (type(selection["weekday"]) is not int or not 0 <= selection["weekday"] <= 6):
        raise ValueError("Choose a valid weekday.")
    return zone(selection["timezone"])


def options(report, schedule):
    return {key: schedule[key] for key in report.DEFAULT}


def valid_record(report, schedule):
    if not isinstance(schedule, dict) or set(schedule) != {*report.DEFAULT, "starts_on", "last_sent"}:
        return False
    try:
        validate(report, options(report, schedule))
        start = date.fromisoformat(schedule["starts_on"])
        if report is weekly_spending and start.weekday() != schedule["weekday"]:
            return False
        if report is monthly_spending and start.day != 1:
            return False
        if schedule["last_sent"] != "":
            last = date.fromisoformat(schedule["last_sent"])
            if report is monthly_spending and last.day != 1:
                return False
    except (ValueError, TypeError):
        return False
    return True


def make_schedule(report, selection, previous, now):
    local = now.astimezone(validate(report, selection))
    if report is monthly_spending:
        start = local.date().replace(day=1)
        if local.day != 1 or local.hour >= selection["hour"]:
            start = (start + timedelta(days=32)).replace(day=1)
    else:
        days = (selection["weekday"] - local.weekday()) % 7
        if days == 0 and local.hour >= selection["hour"]:
            days = 7
        start = local.date() + timedelta(days=days)
    return dict(selection, starts_on=start.isoformat(), last_sent=previous.get("last_sent", ""))


def due(report, user, now):
    schedule = user.get(report.PREFERENCE + "_schedule")
    if (not schedule or not accounts.account_can_sign_in(user)
            or not accounts.notification_preference_enabled(user, report.PREFERENCE)
            or not accounts.notification_topic(user)):
        return None
    # Use wall-clock hours for daylight saving changes. The delivery date is
    # stable across the repeated hour and across a server restart.
    local = now.astimezone(zone(schedule["timezone"]))
    if report is monthly_spending:
        days, window = local.day - 1, 7 * 24
    else:
        days, window = (local.weekday() - schedule["weekday"]) % 7, 24
    if not 0 <= days * 24 + local.hour - schedule["hour"] < window:
        return None
    target = local.date() - timedelta(days=days)
    if target.isoformat() < schedule["starts_on"] or target.isoformat() <= schedule["last_sent"]:
        return None
    return target


def _deliver(app, uid, report, now):
    from .budget_push import account_context
    with account_context(app, uid) as viewer:
        if not viewer:
            return
        # Recheck after taking the workspace lock in case another process sent it.
        lock = workspace_data_root() / ".locks" / (report.PREFERENCE.replace("_", "-") + ".guard")
        with process_lock(lock, timeout_seconds=12):
            user = accounts.find_user_by_id(uid)
            day = user and due(report, user, now)
            if day:
                schedule = user[report.PREFERENCE + "_schedule"]
                result = accounts.send_user_notification(
                    uid, report.TITLE, report.build(day), preference_key=report.PREFERENCE,
                    tags="shopping_cart", summary_delivery=(schedule, day.isoformat()))
                if not result.get("ok") and not result.get("skipped"):
                    app.logger.warning("%s delivery failed. Will retry on the next check.", report.PREFERENCE)


def run_due(app, now):
    for user in accounts.load_users().get("users", []):
        for report in REPORTS:
            try:
                if due(report, user, now):
                    _deliver(app, user["user_id"], report, now)
            except Exception:
                app.logger.exception("Could not deliver %s", report.PREFERENCE)


def start_monitor(app):
    def loop():
        while True:
            try:
                run_due(app, datetime.now(timezone.utc))
            except Exception:
                app.logger.exception("Could not check spending schedules")
            sleep(300)

    Thread(target=loop, name="spending-summaries", daemon=True).start()
