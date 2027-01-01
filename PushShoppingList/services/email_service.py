import math
import os
import smtplib
import ssl
import sys
import time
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


def send_summary_failure_test(user):
    """Send a single example, independent of saved schedules and automatic alerts."""
    from .custom_push_history import failure_reason
    from .file_lock_service import process_lock, WorkspaceLockTimeout
    from .storage_service import user_data_root

    if not password_reset_email_configured():
        return {"ok": False, "configured": False}

    # Keep test requests separate from the automatic queue and push history.
    # An account can request one email per minute, even across tabs or workers.
    try:
        folder = user_data_root(user["user_id"]) / ".locks"
        stamp = folder / "summary-email-test.last"
        with process_lock(folder / "summary-email-test.guard", timeout_seconds=0):
            if stamp.exists():
                remaining = math.ceil(stamp.stat().st_mtime + 60 - time.time())
                if remaining > 0:
                    return {"ok": False, "throttled": True, "retry_after": min(remaining, 60)}
            stamp.touch()
    except WorkspaceLockTimeout:
        return {"ok": False, "throttled": True, "retry_after": 60}
    except OSError:
        return {"ok": False, "unavailable": True}

    result = send_summary_failure_email(
        user, name="Evening check-in", failed_at=datetime.now(timezone.utc).strftime("%b %d, %Y at %I:%M %p %Z"),
        retries=3, reason=failure_reason(503), summary_id=None, attempt_id=None, test=True,
    )
    return {**result, "retry_after": 60}


def send_summary_failure_email(user, *, name, failed_at, retries, reason, summary_id, attempt_id, test=False):
    """Send only the delivery details to the account's own verified address."""
    if not password_reset_email_configured():
        return {"ok": False, "configured": False}

    try:
        config = smtp_config()
        message = EmailMessage()
        message["Subject"] = ("[Test] " if test else "") + "AI Pantry | Spending summary delivery failed"
        message["From"] = formataddr((config["from_name"], config["from_email"]))
        message["To"] = Address(addr_spec=user["email"].strip())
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
        # Only the configured account site can be a link target. Opening it never sends a push.
        base = (env_value("SHOPPING_APP_ACCOUNT_LINK_BASE_URL")
                or env_value("SHOPPING_APP_PASSWORD_RESET_BASE_URL")).rstrip("/")
        site = urlsplit(base)
        if (site.scheme == "https" and site.hostname and not site.username and not site.query
                and not site.fragment and site.hostname not in ("localhost", "127.0.0.1", "::1")):
            query = "" if test else "?" + urlencode({"summary_history": summary_id, "summary_attempt": attempt_id})
            lines.append(f"{base}/{query}#settingsNotificationsPanel")
        if test:
            lines[:0] = ["This is a sample alert. No push failed and there’s nothing to resend.", ""]
        lines.extend([
            "",
            "You can also find this summary under Settings → Notifications → Custom spending summaries.",
            "To stop these emails, turn off “Email me when a custom summary fails” in Notifications.",
        ])
        message.set_content("\n".join(lines))
        _send_smtp(config, message)
    except Exception:
        # SMTP errors can contain addresses, credentials or server responses.
        return {"ok": False, "configured": True}
    if test:
        return {"ok": True, "configured": True,
                "preview": {"subject": str(message["Subject"]), "body": message.get_content()}}
    return {"ok": True, "configured": True}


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
