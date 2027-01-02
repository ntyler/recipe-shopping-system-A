import os
import smtplib
import socket
import ssl
import sys
from datetime import datetime, timezone
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formataddr
from urllib.parse import urlencode, urlsplit

from PushShoppingList.services.user_account_service import get_public_support_identity


DEFAULT_FROM_NAME = "Recipe Shopping System"


def env_value(name, default=""):
    value = os.getenv(name)

    if value is None and sys.platform.startswith("win"):
        value = windows_user_env_value(name)

    return str(value if value is not None else default).strip()


def windows_user_env_value(name):
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _ = winreg.QueryValueEx(key, name)
            return value
    except Exception:
        return None


def env_bool(name, default=False):
    value = env_value(name)

    if not value:
        return default

    return value.lower() in {"1", "true", "yes", "on"}


def smtp_config():
    use_ssl = env_bool("SHOPPING_APP_SMTP_USE_SSL", False)
    default_port = 465 if use_ssl else 587

    return {
        "host": env_value("SHOPPING_APP_SMTP_HOST"),
        "port": env_int("SHOPPING_APP_SMTP_PORT", default_port),
        "username": env_value("SHOPPING_APP_SMTP_USERNAME"),
        "password": env_value("SHOPPING_APP_SMTP_PASSWORD"),
        "from_email": env_value("SHOPPING_APP_SMTP_FROM_EMAIL"),
        "from_name": env_value("SHOPPING_APP_SMTP_FROM_NAME", DEFAULT_FROM_NAME),
        "use_tls": env_bool("SHOPPING_APP_SMTP_USE_TLS", not use_ssl),
        "use_ssl": use_ssl,
    }


def password_reset_email_configured():
    config = smtp_config()

    if not config["host"] or not config["from_email"]:
        return False

    if config["username"] and not config["password"]:
        return False

    return True


def env_int(name, default):
    try:
        return int(env_value(name, str(default)))
    except ValueError:
        return default


def send_password_reset_email(user, reset_url):
    config = smtp_config()

    if not password_reset_email_configured():
        return {
            "ok": False,
            "configured": False,
            "error": "Password reset email is not configured.",
        }

    recipient = str((user or {}).get("email") or "").strip()
    username = str((user or {}).get("username") or "there").strip()

    if not recipient:
        return {
            "ok": False,
            "configured": True,
            "error": "This account does not have an email address.",
        }

    message = EmailMessage()
    message["Subject"] = "Reset your Recipe Shopping System password"
    message["From"] = formataddr((config["from_name"], config["from_email"]))
    message["To"] = recipient
    message.set_content(
        "\n".join([
            f"Hi {username},",
            "",
            "Use this one-time link to reset your password:",
            reset_url,
            "",
            "This link expires in 1 hour. If you did not request this reset, you can ignore this email.",
        ])
    )

    try:
        _send_smtp(config, message)
    except smtplib.SMTPAuthenticationError as err:
        return {
            "ok": False,
            "configured": True,
            "error": smtp_auth_error_message(err),
        }
    except Exception as err:
        return {
            "ok": False,
            "configured": True,
            "error": f"Password reset email could not be sent. Check SMTP settings. {err}",
        }

    return {"ok": True, "configured": True}


def send_two_factor_recovery_email(user, recovery_url):
    config = smtp_config()

    if not password_reset_email_configured():
        return {
            "ok": False,
            "configured": False,
            "error": "Two-factor disable verification email is not configured.",
        }

    recipient = str((user or {}).get("email") or "").strip()
    username = str((user or {}).get("username") or "there").strip()

    if not recipient:
        return {
            "ok": False,
            "configured": True,
            "error": "This account does not have an email address.",
        }

    message = EmailMessage()
    message["Subject"] = "Verify disabling Recipe Shopping System two-factor authentication"
    message["From"] = formataddr((config["from_name"], config["from_email"]))
    message["To"] = recipient
    message.set_content(
        "\n".join([
            f"Hi {username},",
            "",
            "Use this one-time link to verify that you want to disable two-factor authentication:",
            recovery_url,
            "",
            "This link expires in 30 minutes. Local accounts must also enter the current password.",
            "If you did not request this change, change your password and ignore this email.",
        ])
    )

    try:
        _send_smtp(config, message)
    except smtplib.SMTPAuthenticationError as err:
        return {
            "ok": False,
            "configured": True,
            "error": smtp_auth_error_message(err),
        }
    except Exception as err:
        return {
            "ok": False,
            "configured": True,
            "error": f"Two-factor disable verification email could not be sent. Check SMTP settings. {err}",
        }

    return {"ok": True, "configured": True}


def send_account_verification_email(user, verification_url):
    config = smtp_config()

    if not password_reset_email_configured():
        return {
            "ok": False,
            "configured": False,
            "error": "Account verification email is not configured.",
        }

    recipient = str((user or {}).get("email") or "").strip()
    username = str((user or {}).get("username") or "there").strip()

    if not recipient:
        return {
            "ok": False,
            "configured": True,
            "error": "This account does not have an email address.",
        }

    message = EmailMessage()
    message["Subject"] = "Verify your AI Pantry email"
    message["From"] = formataddr((config["from_name"], config["from_email"]))
    message["To"] = recipient
    message.set_content(
        "\n".join([
            f"Hi {username},",
            "",
            "Follow this link to verify your email and return to AI Pantry.",
            verification_url,
            "",
            "If you did not request this email, you can ignore it.",
        ])
    )

    try:
        _send_smtp(config, message)
    except smtplib.SMTPAuthenticationError as err:
        return {
            "ok": False,
            "configured": True,
            "error": smtp_auth_error_message(err),
        }
    except Exception as err:
        return {
            "ok": False,
            "configured": True,
            "error": f"Account verification email could not be sent. Check SMTP settings. {err}",
        }

    return {"ok": True, "configured": True}


def send_account_delete_email(user, delete_url):
    config = smtp_config()

    if not password_reset_email_configured():
        return {
            "ok": False,
            "configured": False,
            "error": "Account deletion email is not configured.",
        }

    recipient = str((user or {}).get("email") or "").strip()
    username = str((user or {}).get("username") or "there").strip()

    if not recipient:
        return {
            "ok": False,
            "configured": True,
            "error": "This account does not have an email address.",
        }

    message = EmailMessage()
    message["Subject"] = "Verify Recipe Shopping System account deletion"
    message["From"] = formataddr((config["from_name"], config["from_email"]))
    message["To"] = recipient
    message.set_content(
        "\n".join([
            f"Hi {username},",
            "",
            "Use this one-time link to verify that you want to delete your Recipe Shopping System account:",
            delete_url,
            "",
            "This link expires in 1 hour. The account will not be deleted until the final delete button is submitted from that link.",
            "If you did not request account deletion, change your password and ignore this email.",
        ])
    )

    try:
        _send_smtp(config, message)
    except smtplib.SMTPAuthenticationError as err:
        return {
            "ok": False,
            "configured": True,
            "error": smtp_auth_error_message(err),
        }
    except Exception as err:
        return {
            "ok": False,
            "configured": True,
            "error": f"Account deletion email could not be sent. Check SMTP settings. {err}",
        }

    return {"ok": True, "configured": True}


def send_admin_support_access_email(user, admin_user, audit_entry):
    config = smtp_config()

    if not password_reset_email_configured():
        return {
            "ok": False,
            "configured": False,
            "error": "Admin support access email is not configured.",
        }

    recipient = str((user or {}).get("email") or "").strip()
    username = str((user or {}).get("username") or "there").strip()
    admin_email = str(
        (audit_entry or {}).get("actorPublicEmail")
        or (audit_entry or {}).get("admin_public_email")
        or get_public_support_identity((admin_user or {}).get("email"))
        or "an administrator"
    ).strip()
    timestamp_label = str(
        (audit_entry or {}).get("timestamp_label")
        or (audit_entry or {}).get("timestamp")
        or ""
    ).strip()
    reason = str((audit_entry or {}).get("reason") or "").strip()

    if not recipient:
        return {
            "ok": False,
            "configured": True,
            "error": "This account does not have an email address.",
        }

    message = EmailMessage()
    message["Subject"] = "Your Recipe Shopping System account support record was viewed"
    message["From"] = formataddr((config["from_name"], config["from_email"]))
    message["To"] = recipient
    message.set_content(
        "\n".join([
            f"Hi {username},",
            "",
            "An administrator opened your read-only account support record.",
            f"Admin: {admin_email}",
            f"Time: {timestamp_label or 'Unknown'}",
            f"Reason: {reason or 'No reason provided'}",
            "",
            "The record includes account status, sign-in metadata, security settings, and workspace counts.",
            "It also shows membership, monthly usage totals, recent device activity, ticket counts, and review history.",
            "Not shown: passwords, two-factor secrets, backup code values, home address, store passwords, or private recipe data.",
            "",
            "If this does not look right, contact support or change your password.",
        ])
    )

    try:
        _send_smtp(config, message)
    except smtplib.SMTPAuthenticationError as err:
        return {
            "ok": False,
            "configured": True,
            "error": smtp_auth_error_message(err),
        }
    except Exception as err:
        return {
            "ok": False,
            "configured": True,
            "error": f"Admin support access email could not be sent. Check SMTP settings. {err}",
        }

    return {"ok": True, "configured": True}


def send_summary_failure_test(user, *, phone_failure=False):
    """Send a single example, independent of saved schedules and automatic alerts."""
    from .custom_push_history import SUMMARY_TEST_WAIT, failure_reason, reserve_summary_test

    if not password_reset_email_configured():
        return {"ok": False, "configured": False}
    channel = "phone-failure-email" if phone_failure else "email"
    limited = reserve_summary_test(user["user_id"], channel=channel)
    if limited:
        return limited
    failed_at = datetime.now(timezone.utc).strftime("%b %d, %Y at %I:%M %p %Z")
    if phone_failure:
        from .custom_schedules import email_push_retry

        retries = email_push_retry(user)["count"]
        sample = dict(summary_name="Evening check-in", reason=failure_reason(503),
                      retry_number=retries, retry_limit=retries)
        result = send_phone_failure_email(user, sample, failed_at, test=True)
    else:
        result = send_summary_failure_email(
            user, name="Evening check-in", failed_at=failed_at, retries=3, reason=failure_reason(503),
            summary_id=None, attempt_id=None, test=True,
        )
    return {**result, "retry_after": SUMMARY_TEST_WAIT}


def _email_failure(exc):
    """Save a safe diagnosis only. A lost SMTP response may follow a successful send."""
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return "failed", "The mail server rejected the app’s sign-in."
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return "failed", "The mail server rejected the recipient address."
    if isinstance(exc, smtplib.SMTPSenderRefused):
        return "failed", "The mail server rejected the sender address."
    if isinstance(exc, (ConnectionRefusedError, socket.gaierror, ssl.SSLError)):
        return "failed", "AI Pantry could not connect securely to the mail server."
    if isinstance(exc, (smtplib.SMTPServerDisconnected, TimeoutError, ConnectionError)):
        return "unknown", "The connection ended before the mail server confirmed the result."
    if isinstance(exc, smtplib.SMTPResponseException) and type(exc.smtp_code) is int:
        return "failed", f"The mail server rejected the request (SMTP {exc.smtp_code})."
    if isinstance(exc, smtplib.SMTPException):
        return "failed", "The mail server could not process the email."
    return "unknown", "AI Pantry could not confirm whether the mail server accepted this email."


def _summary_history_link(**params):
    """Only link to the configured account site. Opening history never sends a notification."""
    base = (env_value("SHOPPING_APP_ACCOUNT_LINK_BASE_URL")
            or env_value("SHOPPING_APP_PASSWORD_RESET_BASE_URL")).rstrip("/")
    try:
        site = urlsplit(base)
    except ValueError:
        return None
    if (site.scheme == "https" and site.hostname and not site.username and not site.query
            and not site.fragment and site.hostname not in ("localhost", "127.0.0.1", "::1")):
        query = "?" + urlencode(params) if params else ""
        return f"{base}/{query}#settingsNotificationsPanel"


def send_summary_failure_email(user, *, name, failed_at, retries, reason, summary_id, attempt_id,
                               test=False, email_retry=0, email_retry_limit=None, phone_due=None):
    """Send only the delivery details to the account's own verified address."""
    from . import custom_push_history as history

    uid = user["user_id"]
    recipient = user["email"].strip()
    subject = ("[Test] " if test else "") + "AI Pantry | Spending summary delivery failed"
    try:
        message = EmailMessage()
        message["Subject"] = subject
        message["To"] = Address(addr_spec=recipient)
        count = "1 automatic retry" if retries == 1 else f"{retries} automatic retries"
        explanation = (f"The push failed after {count}." if retries
                       else "The push failed on the first attempt. Automatic retries were off.")
        lines = [
            f"AI Pantry couldn’t send “{name}” on {failed_at}.",
            explanation,
            reason,
            "",
            "To send the original notification again, open its history and choose Resend.",
        ]
        link = _summary_history_link() if test else _summary_history_link(
            summary_history=summary_id, summary_attempt=attempt_id)
        if link:
            lines.append(link)
        if test:
            lines[:0] = ["This is a sample alert. No push failed and there’s nothing to resend.", ""]
        lines.extend([
            "",
            "You can also find this summary under Settings → Notifications → Custom spending summaries.",
            "To stop these emails, turn off “Email me when a custom summary fails” in Notifications.",
        ])
        message.set_content("\n".join(lines))
        body = message.get_content()
    except Exception:
        row = history.start_email(uid, attempt_id, name, email_retry, recipient, subject, "",
                                  retry_limit=email_retry_limit)
        history.finish_email(uid, row, "failed", "The email could not be prepared.", phone_due=phone_due)
        return {"ok": False, "configured": True}

    row = history.start_email(uid, attempt_id, name, email_retry, recipient, subject, body,
                              retry_limit=email_retry_limit)
    result = _deliver_failure_email(uid, row, message, phone_due=phone_due)
    if test and result["ok"]:
        result["preview"] = {"subject": subject, "body": body}
    return result


def _submit_alert_email(message):
    try:
        if not password_reset_email_configured():
            return "failed", "Email delivery is not configured on this server.", False
        config = smtp_config()
        message["From"] = formataddr((config["from_name"], config["from_email"]))
        _send_smtp(config, message)
    except Exception as exc:
        status, reason = _email_failure(exc)
        return status, reason, True
    return "accepted", "", True


def _deliver_failure_email(uid, row, message, *, phone_due=None):
    from . import custom_push_history as history

    status, reason, configured = _submit_alert_email(message)
    history.finish_email(uid, row, status, reason, phone_due=phone_due)
    if reason and configured:
        return {"ok": False, "configured": True, "error": reason}
    return {"ok": status == "accepted", "configured": configured}


def _deliver_phone_failure_email(uid, row, message, *, now, push_id=None, summary_id=None, number=0):
    from . import custom_push_history as history, user_account_service as accounts

    status, reason, configured = _submit_alert_email(message)
    if status == "failed" and now is not None and row:
        accounts.schedule_phone_failure_email_retry(
            uid, push_id, row, str(message["To"]), summary_id, number, now, reason)
    else:
        history.finish_phone_failure_email(uid, push_id, row, status, reason)
    result = {"ok": status == "accepted", "configured": configured}
    if status == "failed":
        result["error"] = reason
    return result


def _saved_email(source):
    message = EmailMessage()
    message["Subject"] = source["subject"]
    message["To"] = Address(addr_spec=source["recipient"])
    message.set_content(source["body"])
    return message


def retry_phone_failure_email(uid, item, row, now):
    """Replay only the recorded email. The failed phone alert and summary stay untouched."""
    return _deliver_phone_failure_email(uid, row, _saved_email(item), now=now,
                                        summary_id=item["summary_id"], number=item["retry_number"] + 1)


def send_phone_failure_email(user, failure, failed_at, *, test=False, now=None):
    """Record this final alert separately so its outcome can never start a new push cycle."""
    from . import custom_push_history as history

    uid = user["user_id"]
    push_id = None if test else failure["id"]
    recipient = user["email"].strip()
    subject = ("[Test] " if test else "") + "AI Pantry | Phone alert failed for a spending summary"
    try:
        message = EmailMessage()
        message["Subject"] = subject
        message["To"] = Address(addr_spec=recipient)
        retries = failure["retry_number"]
        if retries:
            count = "1 automatic retry" if retries == 1 else f"{retries} automatic retries"
            detail = f"The phone alert failed after {count}."
        elif failure["retry_limit"]:
            detail = "The push service rejected the alert and it could not be retried automatically."
        else:
            detail = "The phone alert failed on the first attempt. Automatic retries were off."
        lines = [
            f'AI Pantry couldn’t email you about a problem with your “{failure["summary_name"]}” spending summary.',
            "We tried to notify your phone instead.",
            "",
            detail,
            f'Last attempt on {failed_at}',
            failure["reason"],
            "",
            "To resend just the phone alert, open Settings → Notifications → Push history and choose Resend push.",
        ]
        if test:
            lines[:0] = ["This is a sample alert. No phone alert failed and there’s nothing to resend.", ""]
            link = _summary_history_link()
        else:
            link = _summary_history_link(summary_history=failure["summary_id"], summary_email_push=failure["id"])
        if link:
            lines.append(link)
        lines.extend(["", "To stop these emails, turn off “Email me if the phone alert fails” in Notifications."])
        message.set_content("\n".join(lines))
        body = message.get_content()
    except Exception:
        row = history.start_phone_failure_email(uid, push_id, failure["summary_name"], recipient, subject, "")
        reason = "The email could not be prepared."
        history.finish_phone_failure_email(uid, push_id, row, "failed", reason)
        return {"ok": False, "error": reason}

    row = history.start_phone_failure_email(uid, push_id, failure["summary_name"], recipient, subject, body)
    result = _deliver_phone_failure_email(
        uid, row, message, now=None if test else now, push_id=push_id, summary_id=None if test else failure["summary_id"])
    if test and result["ok"]:
        result["preview"] = {"subject": subject, "body": body}
    return result


def resend_summary_failure_email(uid, email_id, *, phone_failure=False):
    """Send a saved email once without republishing a push or changing the user's preferences."""
    from . import custom_push_history as history, custom_schedules, user_account_service as accounts

    with history.failure_email_lock(uid):
        user = accounts.find_user_by_id(uid)
        if not accounts.can_receive_summary_email(user):
            return {"ok": False, "status": 403, "error": "Verify your account email before resending."}
        source = history.resend_source(uid, email_id, phone_failure=phone_failure)
        if not source or (source["push_id"] and not custom_schedules.lookup(user, source["summary_id"])):
            return {"ok": False, "status": 404, "error": "This email is no longer available."}
        recipient = user["email"].strip()
        if recipient != source["recipient"]:
            return {"ok": False, "status": 409, "error": "The original address no longer matches your account."}
        if not password_reset_email_configured():
            return {"ok": False, "status": 503, "error": "Email delivery isn’t configured on this server."}
        if not source["push_id"]:
            limit = history.reserve_summary_test(uid, channel="phone-failure-email" if phone_failure else "email")
            if limit:
                if limit.get("throttled"):
                    return {**limit, "status": 429, "error": "Please wait before resending a test email."}
                return {"ok": False, "status": 503, "error": "Test email is temporarily unavailable."}

        message = _saved_email(source)
        if phone_failure:
            row = history.claim_phone_failure_email_resend(uid, email_id)
            status, reason, _ = _submit_alert_email(message)
            # The original fallback result is final. A manual retry only updates its own row.
            history.finish_phone_failure_email(uid, None, row, status, reason, manual_of=email_id)
            if status != "accepted":
                if status == "unknown":
                    reason = "Couldn’t confirm the resend. Check your inbox before trying again."
                return {"ok": False, "status": 502, "error": reason}
            return {"ok": True, "email_id": row}

        row = history.start_email(uid, source["push_id"], source["summary_name"], source["retry_number"],
                                  recipient, source["subject"], source["body"], resend_of=email_id)
        if not row:
            return {"ok": False, "status": 503, "error": "Couldn’t record the resend. Refresh email history."}
        result = _deliver_failure_email(uid, row, message)
        if not result["ok"]:
            return {"ok": False, "status": 502, "error": result.get("error", "Email delivery is unavailable.")}
        return {"ok": True, "email_id": row}


def _send_smtp(config, message):
    context = ssl.create_default_context()
    if config["use_ssl"]:
        with smtplib.SMTP_SSL(config["host"], config["port"], timeout=15, context=context) as smtp:
            login_smtp(smtp, config)
            smtp.send_message(message)
    else:
        with smtplib.SMTP(config["host"], config["port"], timeout=15) as smtp:
            smtp.ehlo()
            if config["use_tls"]:
                smtp.starttls(context=context)
                smtp.ehlo()
            login_smtp(smtp, config)
            smtp.send_message(message)


def login_smtp(smtp, config):
    if config["username"]:
        smtp.login(config["username"], config["password"])


def smtp_auth_error_message(err):
    details = " ".join(str(part) for part in getattr(err, "args", []) if part)

    if "Application-specific password required" in details or "5.7.9" in details:
        return (
            "Gmail rejected the SMTP login. Create a Gmail app password and use it "
            "for SHOPPING_APP_SMTP_PASSWORD, then restart the app."
        )

    return "Password reset email could not be sent. Check the SMTP username and password."
