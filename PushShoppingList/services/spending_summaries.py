"""One background monitor for the account's independent spending recaps."""
from datetime import date, datetime, timedelta, timezone
from threading import Thread
from time import sleep
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import biweekly_spending, custom_schedules, custom_spending, daily_spending, monthly_spending
from . import custom_push_history, quarterly_spending, semiannual_spending, weekly_spending, yearly_spending
from . import user_account_service as accounts
from .file_lock_service import WorkspaceLockTimeout, process_lock
from .storage_service import user_data_root


CALENDAR_MONTHS = {
    monthly_spending: 1,
    quarterly_spending: quarterly_spending.MONTHS,
    semiannual_spending: semiannual_spending.MONTHS,
    yearly_spending: yearly_spending.MONTHS,
}
REPORTS = (daily_spending, weekly_spending, biweekly_spending, *CALENDAR_MONTHS, custom_spending)
PREVIEWS = {report.PREFERENCE.removesuffix("_spending") + "_preview": report for report in REPORTS}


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
    if "weekday" in report.DEFAULT and (type(selection["weekday"]) is not int or not 0 <= selection["weekday"] <= 6):
        raise ValueError("Choose a valid weekday.")
    if report is custom_spending:
        custom_spending.validate(selection)
    return zone(selection["timezone"])


def options(report, schedule):
    return {key: schedule[key] for key in report.DEFAULT}


def _period_start(report, day):
    length = CALENDAR_MONTHS.get(report)
    return not length or (day.day == 1 and (day.month - 1) % length == 0)


def valid_record(report, schedule):
    if not isinstance(schedule, dict) or set(schedule) != {*report.DEFAULT, "starts_on", "last_sent"}:
        return False
    try:
        validate(report, options(report, schedule))
        start = date.fromisoformat(schedule["starts_on"])
        if report is custom_spending:
            if not custom_spending.scheduled_on(schedule, start):
                return False
        elif "weekday" in report.DEFAULT and start.weekday() != schedule["weekday"]:
            return False
        if not _period_start(report, start):
            return False
        if schedule["last_sent"] != "":
            last = date.fromisoformat(schedule["last_sent"])
            if not _period_start(report, last):
                return False
    except (ValueError, TypeError):
        return False
    return True


def make_schedule(report, selection, previous, now):
    local = now.astimezone(validate(report, selection))
    if report is custom_spending:
        custom_spending.ranges(selection, local.date())
        earliest = local.date()
        if local.hour >= selection["hour"]:
            earliest += timedelta(days=1)
        if previous.get("last_sent"):
            earliest = max(earliest, date.fromisoformat(previous["last_sent"]) + timedelta(days=1))
        start = custom_spending.next_date(selection, earliest, previous)
    elif report is daily_spending:
        start = local.date()
        if local.hour >= selection["hour"]:
            start += timedelta(days=1)
    elif report in CALENDAR_MONTHS:
        length = CALENDAR_MONTHS[report]
        month = local.month - 1
        month -= month % length
        if not _period_start(report, local.date()) or local.hour >= selection["hour"]:
            month += length
        years, month = divmod(month, 12)
        start = date(local.year + years, month + 1, 1)
    else:
        days = (selection["weekday"] - local.weekday()) % 7
        if days == 0 and local.hour >= selection["hour"]:
            days = 7
        start = local.date() + timedelta(days=days)
        if report is biweekly_spending and previous.get("weekday") == selection["weekday"]:
            # Changing the hour or time zone must not flip the user's alternating weeks.
            anchor = date.fromisoformat(previous["starts_on"])
            if (start - anchor).days % report.DAYS:
                start += timedelta(days=7)
    return dict(selection, starts_on=start.isoformat(), last_sent=previous.get("last_sent", ""))


def due(report, user, now, entry=None, *, check_retries=False):
    if entry is not None and not entry["enabled"]:
        return None
    schedule = entry["schedule"] if entry else user.get(report.PREFERENCE + "_schedule")
    if (not schedule or not accounts.account_can_sign_in(user)
            or not accounts.notification_preference_enabled(user, report.PREFERENCE)
            or not accounts.notification_topic(user)):
        return None
    # Use wall-clock hours for daylight saving changes. The delivery date is
    # stable across the repeated hour and across a server restart.
    local = now.astimezone(zone(schedule["timezone"]))
    if report is custom_spending:
        # Allow a recorded failure to cross midnight, up to the next delivery hour.
        # Never generate a first send for yesterday.
        days = int(check_retries and local.hour < schedule["hour"])
        target = local.date() - timedelta(days=days)
        if custom_spending.next_date(schedule, target, schedule) != target:
            return None
        window = 24
    elif report is daily_spending:
        # Retry until local midnight. A late recap must never call yesterday "today".
        days, window = 0, 24
    elif report in CALENDAR_MONTHS:
        if not _period_start(report, local.date().replace(day=1)):
            return None
        # Allow a week for catch-up delivery, or all of January for the yearly recap.
        days, window = local.day - 1, (31 if report is yearly_spending else 7) * 24
    elif report is biweekly_spending:
        # Count local dates from the first delivery, including across DST and ISO week 53.
        anchor = date.fromisoformat(schedule["starts_on"])
        days, window = (local.date() - anchor).days % report.DAYS, 24
    else:
        days, window = (local.weekday() - schedule["weekday"]) % 7, 24
    if not 0 <= days * 24 + local.hour - schedule["hour"] < window:
        return None
    target = local.date() - timedelta(days=days)
    if target.isoformat() < schedule["starts_on"] or target.isoformat() <= schedule["last_sent"]:
        return None
    return target


def delivery_lock(uid, report, timeout_seconds=12):
    path = user_data_root(uid) / ".locks" / (report.PREFERENCE.replace("_", "-") + ".guard")
    return process_lock(path, timeout_seconds=timeout_seconds)


def _deliver(app, uid, report, now, custom_id=None):
    from .budget_push import account_context
    with account_context(app, uid) as viewer:
        if not viewer:
            return
        # Recheck after taking the workspace lock in case another process sent it.
        with delivery_lock(uid, report):
            user = accounts.find_user_by_id(uid)
            if not user:
                return
            entry = custom_schedules.lookup(user, custom_id) if custom_id else None
            if custom_id and not entry:
                return
            day = due(report, user, now, entry, check_retries=True)
            if not day:
                return
            title = report.TITLE
            delivery = None
            if entry:
                schedule = entry["schedule"]
                previous = custom_push_history.latest_delivery(uid, entry, day)
                if previous is None:
                    if day != now.astimezone(zone(schedule["timezone"])).date():
                        return
                    title, message = report.notification(day, entry)
                    number = 0
                else:
                    retry_at = previous["retry_at"]
                    if not retry_at or now < datetime.fromisoformat(retry_at):
                        return
                    number = previous["retry_number"] + 1
                    if number > entry.get("retry", custom_schedules.DEFAULT_RETRY)["count"]:
                        return
                    title, message = previous["title"], previous["message"]
                delivery = (now, number, entry)
            else:
                schedule = user[report.PREFERENCE + "_schedule"]
                message = report.build(day)
            result = accounts.send_user_notification(
                uid, title, message, preference_key=report.PREFERENCE, tags=accounts.SPENDING_PUSH_TAGS,
                summary_delivery=(schedule, day.isoformat()), custom_entry=entry, custom_delivery=delivery)
            if not result.get("ok") and not result.get("skipped"):
                app.logger.warning("%s delivery failed.", report.PREFERENCE)


def _send_failure_emails(app, uid, now):
    from . import email_service

    # Sending does not require a working push subscription or an open browser.
    for failure in custom_push_history.exhausted_deliveries(uid, email_before=now):
        reserved = accounts.reserve_summary_failure_email(uid, failure, now)
        if not reserved:
            continue
        user, entry = reserved
        when = datetime.fromisoformat(failure["attempted_at"]).astimezone(zone(entry["schedule"]["timezone"]))
        result = email_service.send_summary_failure_email(
            user, name=entry["name"], failed_at=when.strftime("%b %d, %Y at %I:%M %p %Z"),
            retries=failure["retry_limit"], summary_id=entry["id"], attempt_id=failure["attempt_id"],
            email_retry=failure["email_tries"], email_retry_limit=custom_schedules.email_retry(user)["count"],
            phone_due=now if accounts.summary_email_failure_push_enabled(user) else None,
            reason=custom_push_history.failure_reason(failure["original_code"], failure["original_kind"]),
        )
        if result.get("ok"):
            custom_push_history.clear_failure_email(uid, failure["failure_id"])
        else:
            app.logger.warning("Could not send a spending summary failure email.")


def _send_email_failure_pushes(app, uid, now):
    # The push provider may still be unavailable. Only retry definite, temporary failures.
    for item in custom_push_history.due_email_failure_pushes(uid, now):
        if not custom_push_history.claim_email_failure_push(uid, item):
            continue
        result = accounts.send_email_failure_push(uid, item)
        if result.get("ok") or result.get("skipped"):
            continue
        if not accounts.resolve_failed_email_push(uid, item, result, now):
            app.logger.warning("Could not send the phone alert for a failed summary email.")


def _send_phone_failure_emails(app, uid, now):
    from . import email_service

    for failure in custom_push_history.pending_phone_failure_emails(uid):
        reserved = accounts.reserve_phone_failure_email(uid, failure)
        if not reserved:
            continue
        user, entry = reserved
        when = datetime.fromisoformat(failure["completed_at"]).astimezone(zone(entry["schedule"]["timezone"]))
        result = email_service.send_phone_failure_email(
            user, failure, when.strftime("%b %d, %Y at %I:%M %p %Z"), now=now)
        if not result["ok"]:
            app.logger.warning("Could not confirm the email about a failed spending summary phone alert.")

    for item in custom_push_history.due_phone_failure_email_retries(uid, now):
        row = accounts.reserve_phone_failure_email_retry(uid, item)
        if row and not email_service.retry_phone_failure_email(uid, item, row, now)["ok"]:
            app.logger.warning("Could not confirm a retry of the failed phone alert email.")


def run_due(app, now):
    users = accounts.load_users().get("users", [])
    for user in users:
        for report in REPORTS:
            entries = custom_schedules.entries(user) if report is custom_spending else (None,)
            for entry in entries:
                try:
                    if due(report, user, now, entry, check_retries=True):
                        _deliver(app, user["user_id"], report, now, entry["id"] if entry else None)
                except Exception:
                    app.logger.exception("Could not deliver %s", report.PREFERENCE)

    # Check queued mail independently of push schedules, including after a restart.
    for user in users:
        if custom_schedules.entries(user) and accounts.summary_failure_email_enabled(user):
            try:
                with custom_push_history.failure_email_lock(user["user_id"]):
                    _send_failure_emails(app, user["user_id"], now)
                    if accounts.summary_email_failure_push_enabled(user):
                        _send_email_failure_pushes(app, user["user_id"], now)
                    if accounts.summary_phone_failure_email_enabled(user):
                        _send_phone_failure_emails(app, user["user_id"], now)
            except WorkspaceLockTimeout:
                # A manual send or another monitor is processing this account’s mail.
                continue
            except Exception:
                app.logger.warning("Could not process pending spending summary emails.")


def start_monitor(app):
    def loop():
        while True:
            try:
                run_due(app, datetime.now(timezone.utc))
            except Exception:
                app.logger.exception("Could not check spending schedules")
            sleep(300)

    Thread(target=loop, name="spending-summaries", daemon=True).start()
