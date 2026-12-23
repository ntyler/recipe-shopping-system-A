import os
import smtplib
import ssl
import sys
from email.message import EmailMessage
from email.utils import formataddr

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

    context = ssl.create_default_context()

    try:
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

    context = ssl.create_default_context()

    try:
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

    context = ssl.create_default_context()

    try:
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

    context = ssl.create_default_context()

    try:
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

    context = ssl.create_default_context()

    try:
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
