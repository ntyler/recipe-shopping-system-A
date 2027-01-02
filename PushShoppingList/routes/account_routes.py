import os
import sqlite3
import time
import secrets
from datetime import datetime
from datetime import timedelta

from itsdangerous import BadData, URLSafeTimedSerializer

from flask import Blueprint
from flask import abort
from flask import current_app
from flask import flash
from flask import g
from flask import jsonify
from flask import make_response
from flask import redirect
from flask import render_template
from flask import request
from flask import session
from flask import url_for

from PushShoppingList.services.device_session_service import SIGNED_OUT_COOKIE
from PushShoppingList.services.device_session_service import account_sessions
from PushShoppingList.services.device_session_service import revoke_current_login
from PushShoppingList.services.device_session_service import signed_out_on_device
from PushShoppingList.services.guest_session_service import GUEST_COOKIE_NAME
from PushShoppingList.services.guest_session_service import clear_guest_cookie
from PushShoppingList.services.guest_session_service import delete_current_guest_session
from PushShoppingList.services.guest_session_service import set_guest_cookie
from PushShoppingList.services.guest_session_service import start_or_restore_guest_session
from PushShoppingList.services import email_verification_service as verification
from PushShoppingList.services import user_account_service as accounts
from PushShoppingList.services.firebase_auth_service import firebase_user_from_id_token
from PushShoppingList.services.email_service import password_reset_email_configured
from PushShoppingList.services.email_service import send_account_delete_email
from PushShoppingList.services.email_service import send_password_reset_email
from PushShoppingList.services.email_service import send_two_factor_recovery_email
from PushShoppingList.services.sms_service import password_reset_sms_configured
from PushShoppingList.services.sms_service import send_password_reset_sms
from PushShoppingList.services.sms_service import send_phone_verification_sms
from PushShoppingList.services.admin_support_service import open_admin_support_record
from PushShoppingList.services import admin_support_service as support
from PushShoppingList.services.admin_support_service import active_admin
from PushShoppingList.services import user_management_service as management
from PushShoppingList.services import interface_preferences_service as preferences
from PushShoppingList.services.user_account_service import can_manage_admin_access
from PushShoppingList.services.admin_support_service import delete_expired_guest_demo_sessions_for_admin
from PushShoppingList.services.admin_support_service import update_account_admin_access
from PushShoppingList.services.user_account_service import authenticate_user
from PushShoppingList.services.user_account_service import cancel_two_factor_setup
from PushShoppingList.services.user_account_service import cancel_two_factor_sign_in
from PushShoppingList.services.user_account_service import complete_two_factor_sign_in
from PushShoppingList.services.user_account_service import create_user
from PushShoppingList.services.user_account_service import current_public_user
from PushShoppingList.services.user_account_service import delete_account_with_token
from PushShoppingList.services.user_account_service import disable_two_factor
from PushShoppingList.services.user_account_service import enable_two_factor
from PushShoppingList.services.user_account_service import regenerate_two_factor_backup_codes
from PushShoppingList.services.user_account_service import request_account_delete
from PushShoppingList.services.user_account_service import request_password_reset
from PushShoppingList.services.user_account_service import request_phone_verification
from PushShoppingList.services.user_account_service import request_two_factor_recovery
from PushShoppingList.services.user_account_service import recover_two_factor_with_token
from PushShoppingList.services.user_account_service import reset_password_with_token
from PushShoppingList.services.user_account_service import recipe_pdf_preferences
from PushShoppingList.services.user_account_service import send_test_notification
from PushShoppingList.services.user_account_service import sign_out_user
from PushShoppingList.services.user_account_service import sign_in_firebase_user
from PushShoppingList.services.user_account_service import start_two_factor_setup
from PushShoppingList.services.user_account_service import start_device_notification_subscription
from PushShoppingList.services.user_account_service import update_notification_settings
from PushShoppingList.services.user_account_service import update_user_profile
from PushShoppingList.services.user_account_service import verify_account_creation
from PushShoppingList.services.user_account_service import verify_phone_code


account_bp = Blueprint("account_bp", __name__)
TWO_FACTOR_TRUST_COOKIE = "shopping_2fa_trust"
TWO_FACTOR_TRUST_MAX_AGE = 30 * 24 * 60 * 60
ADMIN_SUPPORT_SESSION_KEYS = (
    "admin_support_selected_user",
    "admin_support_reason",
    "admin_support_errors",
)


def flash_account_result(result, success_message):
    if result.get("ok"):
        flash(success_message, "success")
        return

    for error in result.get("errors", ["Something went wrong. Please try again."]):
        flash(error, "error")


def security_form_user_id():
    # A tab may still have the previous account's form after a sign-in elsewhere.
    user_id = session.get("user_id")
    viewers = request.form.getlist("security_viewer_id")
    if viewers and viewers != [str(user_id)]:
        abort(403, description="Account changed. Reload Settings.")
    return user_id


def two_factor_panel_redirect(**values):
    values.setdefault("account_panel", "two_factor")
    return redirect(url_for("main_bp.index", **values, _anchor="accountTwoFactorPanel"))


def two_factor_request_redirect():
    if session.get("pending_2fa_user_id") and not session.get("user_id"):
        return redirect(url_for("main_bp.index", _anchor="userAccountSection"))

    return two_factor_panel_redirect()


def json_account_result(result, success_status=200, error_status=400):
    if result.get("ok"):
        return jsonify({"success": True, **{key: value for key, value in result.items() if key != "ok"}}), success_status

    return jsonify({
        "success": False,
        "errors": result.get("errors", ["Something went wrong. Please try again."]),
    }), error_status


def request_is_secure():
    forwarded_proto = str(request.headers.get("X-Forwarded-Proto") or "").split(",", 1)[0].strip().lower()
    cloudflare_visitor = str(request.headers.get("CF-Visitor") or "").lower()
    return request.is_secure or forwarded_proto == "https" or '"scheme":"https"' in cloudflare_visitor


def set_two_factor_trust_cookie(response, trust_token):
    if not trust_token:
        return response

    response.set_cookie(
        TWO_FACTOR_TRUST_COOKIE,
        trust_token,
        max_age=TWO_FACTOR_TRUST_MAX_AGE,
        expires=datetime.utcnow() + timedelta(seconds=TWO_FACTOR_TRUST_MAX_AGE),
        httponly=True,
        samesite="Lax",
        secure=request_is_secure(),
        path="/",
    )
    return response


def clear_admin_support_session():
    for key in ADMIN_SUPPORT_SESSION_KEYS:
        session.pop(key, None)


def password_reset_link(token):
    path = url_for(
        "account_bp.open_password_reset_route",
        token=token,
    )
    base_url = str(os.getenv("SHOPPING_APP_PASSWORD_RESET_BASE_URL") or "").strip().rstrip("/")

    if base_url:
        return f"{base_url}{path}"

    return url_for(
        "account_bp.open_password_reset_route",
        token=token,
        _external=True,
    )


def two_factor_recovery_link(token):
    path = url_for(
        "account_bp.open_two_factor_recovery_route",
        token=token,
    )
    base_url = str(os.getenv("SHOPPING_APP_PASSWORD_RESET_BASE_URL") or "").strip().rstrip("/")

    if base_url:
        return f"{base_url}{path}"

    return url_for(
        "account_bp.open_two_factor_recovery_route",
        token=token,
        _external=True,
    )


def account_delete_link(token):
    path = url_for(
        "account_bp.open_account_delete_route",
        token=token,
    )
    base_url = (
        str(os.getenv("SHOPPING_APP_ACCOUNT_LINK_BASE_URL") or "").strip().rstrip("/")
        or str(os.getenv("SHOPPING_APP_PASSWORD_RESET_BASE_URL") or "").strip().rstrip("/")
    )

    if base_url:
        return f"{base_url}{path}"

    return url_for(
        "account_bp.open_account_delete_route",
        token=token,
        _external=True,
    )


def same_origin():
    origin = request.headers.get("Origin")
    return (request.headers.get("Sec-Fetch-Site") != "cross-site"
            and (not origin or origin == request.host_url.rstrip("/")
                 or (request_is_secure() and origin == f"https://{request.host}")))


def valid_challenge():
    supplied = request.headers.get("X-CSRF-Token", "")
    expected = session.get("verification_csrf")
    return bool(expected and supplied.isascii() and secrets.compare_digest(expected, supplied))


def matches_pending(user, claims):
    if not user or user.get("auth_provider") != "firebase" or not claims.get("uid"):
        return False
    email = accounts.normalize_email_key(claims.get("email"))
    return bool(email and claims["uid"] == user.get("firebase_uid") and email in {
        accounts.normalize_email_key(user.get("email")),
        accounts.normalize_email_key(user.get("verification_change_email")),
    })


@account_bp.post("/auth/verification")
def verification_action():
    body = request.get_json(silent=True)
    if not same_origin() or not valid_challenge() or not isinstance(body, dict):
        return jsonify(success=False, error="Refresh the page to continue."), 403
    user = accounts.pending_verification_user()
    if not user or body.get("action") not in ("change", "resend"):
        return jsonify(success=False, error="Please sign in again."), 400
    token = body.get("idToken")
    if user.get("auth_provider") == "firebase":
        claims = firebase_user_from_id_token(token)
        identity = claims.get("firebase_user") or {}
        if not claims.get("ok") or not matches_pending(user, identity) or identity.get("email_verified") is True:
            return jsonify(success=False, error="Check your verification or sign in again."), 403
    change = ""
    if body.get("action") == "change":
        change = str(body.get("email") or "").strip()
        if not change:
            return jsonify(success=False, error="Enter an email address."), 400
    result = verification.request_email(user["user_id"], token=token, change=change)
    if not result["ok"]:
        delay = result.get("retry_after", 0)
        return jsonify(success=False, error=result["errors"][0], retry_after=delay), result.get("status", 400)
    return json_account_result(result)


@account_bp.route("/auth/session", methods=["GET"])
def firebase_session_route():
    user = current_public_user()
    return jsonify({
        "success": True,
        "authenticated": bool(user),
        "signed_out": signed_out_on_device(),
        "requires_verification": bool(session.get("verification_user_id")),
        "pending_2fa": bool(session.get("pending_2fa_user_id")),
        "pending_2fa_provider": session.get("pending_2fa_provider", ""),
        "user": user,
    })


def finish_explicit_login(response):
    if session.get("user_id"):
        # Browser storage can outlast cookies. Only a completed login should
        # release the client-side guard, including after native 2FA navigation.
        session["_explicit_login_completed"] = True
    if SIGNED_OUT_COOKIE in request.cookies:
        response.delete_cookie(
            SIGNED_OUT_COOKIE, httponly=True, samesite="Lax",
            secure=current_app.config["SESSION_COOKIE_SECURE"] or request_is_secure(),
        )
    return response


@account_bp.route("/auth/firebase-login", methods=["POST"])
def firebase_login_route():
    payload = request.get_json(silent=True) or {}
    if not same_origin() or not request.is_json or not isinstance(payload, dict):
        return jsonify(success=False, error="Invalid sign-in request."), 400
    interactive = payload.get("interactive") is True
    if signed_out_on_device() and not interactive:
        return jsonify(success=False, error="Please sign in again."), 401
    token_result = firebase_user_from_id_token(payload.get("idToken"))

    if not token_result.get("ok"):
        status = 503 if token_result.get("code") in {
            "firebase_admin_credentials_missing",
            "firebase_admin_credentials_invalid",
            "firebase_admin_initialization_failed",
            "firebase_admin_sdk_missing",
        } else 401
        return json_account_result(token_result, error_status=status)

    firebase_user = token_result.get("firebase_user") or {}
    if session.get("verification_user_id") and (
        not valid_challenge() or not matches_pending(accounts.pending_verification_user(), firebase_user)
    ):
        return jsonify(success=False, error="Please sign in again to verify this account."), 403
    if SIGNED_OUT_COOKIE in request.cookies:
        # Token refresh changes iat, but only reauthentication changes auth_time.
        try:
            fresh = int(firebase_user.get("auth_time", 0)) >= int(request.cookies[SIGNED_OUT_COOKIE])
        except (TypeError, ValueError):
            fresh = False
        if not fresh:
            return jsonify(success=False, error="Please sign in again."), 401

    result = sign_in_firebase_user(
        firebase_user,
        interactive=interactive,
        profile=payload.get("profile") if isinstance(payload.get("profile"), dict) else {},
        trusted_device_token=request.cookies.get(TWO_FACTOR_TRUST_COOKIE, ""),
    )
    if result.get("requires_verification"):
        if interactive and payload.get("registration") is True and result.get("created"):
            delivery = verification.request_email(session["verification_user_id"], token=payload["idToken"])
            session["verification_notice"] = delivery.get("message") or verification.UNAVAILABLE
        return jsonify(success=True, requires_verification=True)
    if result.get("requires_2fa"):
        result.pop("user", None)
    response = make_response(json_account_result(result, success_status=200, error_status=400))
    if result.get("ok"):
        clear_guest_cookie(response)
        if interactive and not result.get("requires_2fa"):
            finish_explicit_login(response)
    return response


def sign_out_current_device(*, json_response=False):
    revoke_current_login()
    clear_admin_support_session()
    delete_current_guest_session()
    session.clear()
    flash("Signed out.", "success")
    if json_response:
        response = jsonify({"success": True, "authenticated": False, "user": None})
    else:
        response = make_response(redirect(url_for("main_bp.index")))
    clear_guest_cookie(response)
    # Keep this separate from Flask's cookie. A delayed response can replace
    # that cookie after logout, but cannot undo this device's sign-out.
    response.set_cookie(
        SIGNED_OUT_COOKIE, str(int(time.time())), max_age=365 * 24 * 60 * 60,
        httponly=True, samesite="Lax",
        secure=current_app.config["SESSION_COOKIE_SECURE"] or request_is_secure(),
    )
    return response


@account_bp.route("/auth/logout", methods=["POST"])
def firebase_logout_route():
    return sign_out_current_device(json_response=True)


@account_bp.route("/guest/start", methods=["GET"])
def guest_start_route():
    if session.get("verification_user_id"):
        session.clear()
    clear_admin_support_session()
    record = start_or_restore_guest_session(request.cookies.get(GUEST_COOKIE_NAME, ""))
    flash("Demo workspace started. Nothing is saved permanently.", "success")
    response = make_response(redirect(url_for("main_bp.index", _anchor="userAccountSection")))
    set_guest_cookie(response, record["id"])
    return response


@account_bp.route("/guest/expired", methods=["GET"])
def guest_expired_route():
    sign_out_user()
    response = make_response(render_template("guest_expired.html"))
    clear_guest_cookie(response)
    return response


@account_bp.route("/guest/delete", methods=["POST"])
def guest_delete_route():
    delete_current_guest_session()
    clear_admin_support_session()
    flash(
        "Demo access ended. Temporary data will be securely deleted after its scheduled expiration.",
        "success",
    )
    response = make_response(redirect(url_for("main_bp.index", _anchor="userAccountSection")))
    clear_guest_cookie(response)
    return response


@account_bp.route("/logout", methods=["GET", "POST"])
def logout_route():
    return sign_out_current_device()


@account_bp.route("/account/create", methods=["POST"])
def create_account_route():
    if not same_origin():
        return "Invalid origin", 403
    result = create_user(
        request.form.get("username"),
        request.form.get("email"),
        request.form.get("password"),
        request.form.get("confirm_password"),
        request.files.get("avatar"),
        phone=request.form.get("phone"),
        first_name=request.form.get("first_name"),
        last_name=request.form.get("last_name"),
    )

    if result.get("ok"):
        user = result["user"]
        accounts.begin_email_verification(user)
        delivery = verification.request_email(user["user_id"], local_token=result["token"])
        session["verification_notice"] = delivery.get("message") or verification.UNAVAILABLE
        return redirect(url_for("main_bp.index"))
    flash_account_result(result, "")
    return redirect(url_for("main_bp.index", _anchor="userAccountSection"))


@account_bp.route("/account/verify", methods=["GET", "POST"], defaults={"token": None})
@account_bp.route("/account/verify/<token>")
def verify_account_creation_route(token):
    if token is None:
        if request.method == "GET":
            from PushShoppingList.routes.main_routes import public_auth_page_context
            return render_template("verify_email.html", confirm_link=True, **public_auth_page_context())
        if not same_origin():
            return "Invalid origin", 403
        token = request.form.get("token")
    result = verify_account_creation(token)

    if result.get("ok"):
        session.pop("account_verification_link", None)
        if result.get("requires_2fa"):
            return redirect(url_for("main_bp.index", _anchor="userAccountSection"))
        flash("Account verified. You are signed in.", "success")
        response = finish_explicit_login(redirect(url_for("main_bp.index")))
        clear_guest_cookie(response)
        return response
    else:
        flash_account_result(result, "")

    return redirect(url_for("main_bp.index", _anchor="userAccountSection"))


@account_bp.route("/account/sign-in", methods=["POST"])
def sign_in_route():
    if not same_origin():
        return "Invalid origin", 403
    result = authenticate_user(
        request.form.get("identity"),
        request.form.get("password"),
        request.cookies.get(TWO_FACTOR_TRUST_COOKIE, ""),
    )

    if result.get("requires_verification"):
        return redirect(url_for("main_bp.index"))
    if result.get("ok") and result.get("requires_2fa"):
        flash("Enter your authenticator code to finish signing in.", "success")
        return redirect(url_for("main_bp.index", _anchor="userAccountSection"))

    flash_account_result(result, "Signed in.")
    destination = url_for("main_bp.index") if result.get("ok") else url_for(
        "main_bp.index",
        _anchor="userAccountSection",
    )
    response = make_response(redirect(destination))
    if result.get("ok"):
        clear_guest_cookie(response)
        finish_explicit_login(response)
    return response


@account_bp.route("/account/2fa/verify", methods=["POST"])
def verify_two_factor_route():
    two_factor_context = session.get("pending_2fa_context", "")
    result = complete_two_factor_sign_in(
        request.form.get("code"),
        remember_device=request.form.get("remember_device") == "1",
    )

    if result.get("ok"):
        if two_factor_context == "setup_confirmation":
            flash("Two-factor setup confirmed. You are signed in.", "success")
            destination = url_for("main_bp.index", _anchor="userAccountSection")
        else:
            flash("Signed in.", "success")
            destination = url_for("main_bp.index")
        response = make_response(redirect(destination))

        set_two_factor_trust_cookie(response, result.get("trust_token", ""))
        clear_guest_cookie(response)

        return finish_explicit_login(response)

    flash_account_result(result, "")
    return redirect(url_for("main_bp.index", _anchor="userAccountSection"))


@account_bp.route("/account/2fa/cancel-sign-in", methods=["POST"])
def cancel_two_factor_sign_in_route():
    cancel_two_factor_sign_in()
    flash("Two-factor sign-in canceled.", "success")
    return redirect(url_for("main_bp.index", _anchor="userAccountSection"))


@account_bp.route("/account/2fa/recovery/request", methods=["POST"])
def request_two_factor_recovery_route():
    result = request_two_factor_recovery(security_form_user_id())

    if result.get("ok"):
        session.pop("two_factor_recovery_link", None)
        recovery_link = two_factor_recovery_link(result["token"])

        if password_reset_email_configured():
            email_result = send_two_factor_recovery_email(result.get("user"), recovery_link)

            if not email_result.get("ok"):
                flash(
                    email_result.get("error")
                    or "Two-factor disable verification email could not be sent. Check SMTP settings.",
                    "error",
                )
                return two_factor_request_redirect()
        else:
            session["two_factor_recovery_link"] = recovery_link
            flash(
                "Email is not configured yet, so a local two-factor disable verification link is available below.",
                "success",
            )
            return two_factor_request_redirect()

        flash("A two-factor disable verification email has been sent.", "success")
    else:
        flash_account_result(result, "")

    return two_factor_request_redirect()


@account_bp.route("/account/2fa/recovery/<token>", methods=["GET"])
def open_two_factor_recovery_route(token):
    return redirect(url_for("main_bp.index", two_factor_recovery_token=token, _anchor="userAccountSection"))


@account_bp.route("/account/2fa/recovery/complete", methods=["POST"])
def complete_two_factor_recovery_route():
    result = recover_two_factor_with_token(
        request.form.get("two_factor_recovery_token"),
        request.form.get("password"),
    )

    response = make_response(redirect(url_for("main_bp.index", _anchor="userAccountSection")))

    if result.get("ok"):
        session.pop("two_factor_recovery_link", None)
        recovered_user = result.get("user") or {}
        recovered_email = str(recovered_user.get("email") or "").strip()
        response = make_response(redirect(url_for(
            "main_bp.index",
            two_factor_disabled="1",
            _anchor="userAccountSection",
        )))
        flash(
            (
                f"Two-factor authentication disabled for {recovered_email}. "
                "Sign in with your password and set up a new authenticator."
            )
            if recovered_email
            else "Two-factor authentication disabled. Sign in with your password and set up a new authenticator.",
            "success",
        )
        response.delete_cookie(TWO_FACTOR_TRUST_COOKIE)
        return response

    flash_account_result(result, "")
    return redirect(
        url_for(
            "main_bp.index",
            two_factor_recovery_token=request.form.get("two_factor_recovery_token", ""),
            _anchor="userAccountSection",
        )
    )


@account_bp.route("/account/password-reset/request", methods=["POST"])
def request_password_reset_route():
    reset_method = str(request.form.get("reset_method") or "email").strip().lower()
    result = request_password_reset(request.form.get("identity"), reset_method)

    if result.get("ok"):
        session.pop("password_reset_link", None)
        if result.get("sent") and result.get("token"):
            reset_link = password_reset_link(result["token"])

            if reset_method == "phone":
                if password_reset_sms_configured():
                    sms_result = send_password_reset_sms(result.get("user"), reset_link)

                    if not sms_result.get("ok"):
                        flash(
                            sms_result.get("error")
                            or "Password reset text could not be sent. Check SMS settings.",
                            "error",
                        )
                        return redirect(url_for("main_bp.index", _anchor="userAccountSection"))
                else:
                    session["password_reset_link"] = reset_link
                    flash(
                        "Text messaging is not configured yet, so a local password reset link is available below.",
                        "success",
                    )
                    return redirect(url_for("main_bp.index", _anchor="userAccountSection"))
            elif password_reset_email_configured():
                email_result = send_password_reset_email(result.get("user"), reset_link)

                if not email_result.get("ok"):
                    flash(
                        email_result.get("error")
                        or "Password reset email could not be sent. Check SMTP settings.",
                        "error",
                    )
                    return redirect(url_for("main_bp.index", _anchor="userAccountSection"))
            else:
                session["password_reset_link"] = reset_link
                flash(
                    "Email is not configured yet, so a local password reset link is available below.",
                    "success",
                )
                return redirect(url_for("main_bp.index", _anchor="userAccountSection"))

        flash(
            (
                "If that account exists, a password reset text has been sent."
                if reset_method == "phone" and password_reset_sms_configured()
                else "If that account exists, a password reset email has been sent."
                if password_reset_email_configured()
                else "If that account exists, a password reset link has been prepared."
            ),
            "success",
        )
    else:
        flash_account_result(result, "")

    return redirect(url_for("main_bp.index", _anchor="userAccountSection"))


@account_bp.route("/account/password-reset/<token>", methods=["GET"])
def open_password_reset_route(token):
    return redirect(url_for("main_bp.index", reset_token=token, _anchor="userAccountSection"))


@account_bp.route("/account/password-reset/complete", methods=["POST"])
def complete_password_reset_route():
    result = reset_password_with_token(
        request.form.get("reset_token"),
        request.form.get("password"),
        request.form.get("confirm_password"),
    )

    if result.get("ok"):
        session.pop("password_reset_link", None)
        flash("Password reset. Sign in with your new password.", "success")
        return redirect(url_for("main_bp.index", _anchor="userAccountSection"))

    flash_account_result(result, "")
    return redirect(
        url_for(
            "main_bp.index",
            reset_token=request.form.get("reset_token", ""),
            _anchor="userAccountSection",
        )
    )


@account_bp.route("/account/sign-out", methods=["POST"])
def sign_out_route():
    return sign_out_current_device()


def management_response(status=200, **fields):
    response = jsonify(**fields)
    response.headers["Cache-Control"] = "private, no-store"
    return response, status


@account_bp.route("/account/preferences", methods=["GET", "POST"])
def interface_preferences():
    if request.method == "POST":
        result, status = preferences.save(request.get_json(silent=True), request.headers.get("X-CSRF-Token", ""))
    else:
        result, status = preferences.bootstrap(), 200
    response = jsonify(result)
    response.headers["Cache-Control"] = "private, no-store"
    return response, status


@account_bp.route("/account/plan-testing", methods=["GET", "POST"])
def plan_testing():
    from PushShoppingList.services import entitlement_service as access
    from PushShoppingList.services.openai_usage_service import openai_usage_dashboard_for_user

    actor = current_public_user()
    if not actor or not access.current_policy(actor["user_id"]):
        return management_response(403, error="Plan testing access is required.")
    if request.method == "POST":
        if not same_origin() or not management.valid_token(request.headers.get("X-CSRF-Token")):
            return management_response(403, error="Refresh before switching plans.")
        access.change_plan(request.get_json(silent=True))
    dashboard = openai_usage_dashboard_for_user(actor)
    return management_response(csrf=management.csrf_token(), dashboard=dashboard,
                               defaults=access.simulated_limits(), plans=access.plans(),
                               membership=(actor.get("membership") or {}).get("label"))


@account_bp.route("/account/user-management", methods=["GET", "POST"])
def user_management():
    actor = current_public_user()
    if not active_admin(actor):
        return management_response(403, error="Administrator access is required.")
    if request.method == "GET":
        directory = management.directory(actor)
        # The legacy form already handled the review. Return its snapshot once.
        previous = session.pop("admin_support_selected_user", None)
        if previous:
            directory["previous"] = previous
        directory["errors"] = session.pop("admin_support_errors", [])
        return management_response(csrf=management.csrf_token(), **directory)
    if not same_origin() or not management.valid_token(request.headers.get("X-CSRF-Token")):
        return management_response(403, error="Refresh User Management before trying again.")
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or body.get("action") not in ("review", "grant", "revoke", "resend", "grant_testing", "revoke_testing"):
        return management_response(400, error="Choose a valid account action.")
    action = body["action"]
    if action in ("grant", "revoke", "grant_testing", "revoke_testing") and not can_manage_admin_access(actor):
        return management_response(403, error="Only the main admin can change admin access.")
    uid, reason = body.get("id"), body.get("reason", "")
    # The review service checks the target identity before requiring a reason.
    if (not isinstance(uid, str) or not uid.strip() or not isinstance(reason, str)
            or len(reason) > 300 or (action != "review" and not reason.strip())):
        return management_response(400, error="Choose an account and enter a reason of up to 300 characters.")
    if action == "review":
        result = open_admin_support_record(actor, uid, reason)
    elif action in ("grant_testing", "revoke_testing"):
        from PushShoppingList.services.admin_support_service import update_plan_testing
        result = update_plan_testing(actor, uid, action == "grant_testing", reason)
    elif action == "resend":
        result = verification.request_email(uid, actor=actor, reason=reason)
    else:
        result = update_account_admin_access(actor, uid, action == "grant", reason)
    if not result["ok"]:
        return management_response(400, error=result["errors"][0])
    if action != "review":
        session.pop("admin_support_selected_user", None)
        return management_response(message=result["message"])
    notice = result.get("email_notice") or {}
    return management_response(
        provider=result["selected_user"]["provider_label"],
        **management.review_summary(result["selected_user"]),
        notice_failed=bool(notice.get("configured") and not notice.get("ok")),
        history=management.activity(can_manage_admin_access(actor), target=result["selected_user"]["user_id"]),
    )


@account_bp.route("/account/admin-support", methods=["POST"])
def open_admin_support_record_route():
    admin_user = current_public_user()

    if not active_admin(admin_user):
        clear_admin_support_session()
        flash("Admin access is required.", "error")
        return redirect(url_for("main_bp.index", _anchor="userAccountSection"))

    if not same_origin() or not management.valid_token(request.form.get("csrf_token")):
        return management_response(403, error="Refresh User Management before trying again.")
    reason = request.form.get("support_reason", "")
    result = open_admin_support_record(
        admin_user,
        request.form.get("target_user_id", ""),
        reason,
    )
    session["admin_support_reason"] = str(reason or "").strip()[:300]

    if result.get("ok"):
        session["admin_support_selected_user"] = result.get("selected_user") or {}
        email_notice = result.get("email_notice") if isinstance(result.get("email_notice"), dict) else {}
        if email_notice.get("configured") and not email_notice.get("ok"):
            session["admin_support_errors"] = [
                email_notice.get("error")
                or "Support record opened, but the user email notice could not be sent.",
            ]
        else:
            session.pop("admin_support_errors", None)
    else:
        session["admin_support_errors"] = result.get(
            "errors",
            ["Unable to open that support record."],
        )
        session.pop("admin_support_selected_user", None)

    return redirect(url_for("main_bp.index", _anchor="settingsUserManagementPanel"))


@account_bp.route("/account/admin-access", methods=["POST"])
def update_admin_access_route():
    admin_user = current_public_user()

    if not active_admin(admin_user):
        clear_admin_support_session()
        flash("Admin access is required.", "error")
        return redirect(url_for("main_bp.index", _anchor="userAccountSection"))

    if not can_manage_admin_access(admin_user) or not management.valid_token(request.form.get("csrf_token")):
        return management_response(403, error="Refresh User Management and check your permissions.")
    action = str(request.form.get("admin_access_action") or "").strip().lower()
    if action not in {"grant", "revoke"}:
        session["admin_support_errors"] = ["Choose whether to grant or revoke admin access."]
        return redirect(url_for("main_bp.index", _anchor="settingsUserManagementPanel"))

    result = update_account_admin_access(
        admin_user,
        request.form.get("target_user_id", ""),
        action == "grant",
        request.form.get("reason", ""),
    )

    if result.get("ok"):
        session["admin_support_selected_user"] = result.get("selected_user") or {}
        session.pop("admin_support_errors", None)
        flash(result.get("message") or "Admin access updated.", "success")
    else:
        selected_user = result.get("selected_user")
        if isinstance(selected_user, dict):
            session["admin_support_selected_user"] = selected_user
        session["admin_support_errors"] = result.get(
            "errors",
            ["Unable to update admin access."],
        )
        for error in session["admin_support_errors"]:
            flash(error, "error")

    return redirect(url_for("main_bp.index", _anchor="settingsUserManagementPanel"))


def _guest_review_signer(actor, category):
    # Bind the redacted scope to this administrator, session and category.
    salt = f"guest-review-v1/{actor['user_id']}/{management.csrf_token()}/{category}"
    return URLSafeTimedSerializer(current_app.secret_key, salt=salt)


@account_bp.post("/account/admin-support/preview-guest-cleanup")
def preview_guest_cleanup_route():
    actor = current_public_user()
    if not active_admin(actor) or not management.valid_token(request.form.get("csrf_token")):
        return management_response(403, error="Refresh System Maintenance and check your access.")
    category = request.form.get("category", "")
    try:
        if category == "scan":
            if not support.guest_cleanup_uses_database():
                scan = support.scan_guest_orphans()
                return management_response(inventory={
                    "estimate": True, "unmatched": scan["unmatched"], "excluded": scan["unverified_directories"],
                })
            result = delete_expired_guest_demo_sessions_for_admin(actor, dry_run=True, category="orphaned")
            if not result.get("ok"):
                return management_response(409, error=result["errors"][0])
            return management_response(inventory={
                "estimate": False, "unmatched": result["eligible_count"], "excluded": result["review_count"],
            })
        if category not in support.guest_purge_service.BATCH_APPROVALS:
            return management_response(400, error="Select a cleanup category.")
        result = delete_expired_guest_demo_sessions_for_admin(actor, dry_run=True, category=category)
        if not result.get("ok"):
            return management_response(409, error=result["errors"][0])
        count = result["eligible_count"]
        if not count:
            return management_response(409, error="There is no eligible data in this group. Refresh the page.")
        return management_response(
            count=count, counts=result["counts"], protected=result["protected_count"],
            review=result["review_count"],
            token=_guest_review_signer(actor, category).dumps(result["scope_sha256"]),
        )
    except Exception:
        return management_response(503, error="Could not verify guest storage. Refresh and try again.")


@account_bp.route("/account/admin-support/delete-expired-guest-demos", methods=["POST"])
def delete_expired_guest_demos_route():
    admin_user = current_public_user()

    if not active_admin(admin_user):
        clear_admin_support_session()
        flash("Admin access is required.", "error")
        return redirect(url_for("main_bp.index", _anchor="userAccountSection"))

    if not management.valid_token(request.form.get("csrf_token")):
        return management_response(403, error="Refresh System Maintenance before trying again.")

    category = request.form.get("category", "")
    if category not in support.guest_purge_service.BATCH_APPROVALS:
        return management_response(400, error="Select a cleanup category.")
    try:
        scope = _guest_review_signer(admin_user, category).loads(request.form.get("review", ""), max_age=600)
    except BadData:
        return management_response(409, error="This review is missing or expired. Preview the cleanup again.")
    if request.form.get("approval") != support.guest_purge_service.BATCH_APPROVALS[category]:
        return management_response(400, error="Type the exact confirmation phrase shown in the preview.")

    try:
        result = delete_expired_guest_demo_sessions_for_admin(
            admin_user, dry_run=False, authorized=True, category=category,
            expected_scope=scope, approval=request.form["approval"],
        )
    except Exception:
        return management_response(503, error="Could not confirm the outcome. Refresh and check the Maintenance Log.")

    if request.accept_mimetypes.best == "application/json":
        if not result.get("ok"):
            return management_response(409, error=result["errors"][0])
        return management_response(message=result["message"])

    if result.get("ok"):
        session.pop("admin_support_errors", None)
        flash(result.get("message") or "Expired guest demo sessions deleted.", "success")
    else:
        session["admin_support_errors"] = result.get(
            "errors",
            ["Unable to delete expired guest demo sessions."],
        )
        for error in session["admin_support_errors"]:
            flash(error, "error")

    return redirect(url_for("main_bp.index", _anchor="adminSupportSection"))


@account_bp.route("/account/profile", methods=["POST"])
def update_profile_route():
    user_id = security_form_user_id()
    result = update_user_profile(
        user_id,
        request.form.get("username"),
        request.form.get("email"),
        request.form.get("password"),
        request.form.get("confirm_password"),
        request.files.get("avatar"),
        phone=request.form.get("phone"),
        first_name=request.form.get("first_name"),
        last_name=request.form.get("last_name"),
        remove_avatar=request.form.get("remove_avatar") == "1",
    )
    flash_account_result(result, "Profile updated.")
    return redirect(url_for("main_bp.index", _anchor="userAccountSection"))


@account_bp.route("/api/account/recipe-pdf-preferences", methods=["GET", "PATCH"])
def recipe_pdf_preferences_route():
    user_id = session.get("user_id")
    if not user_id or session.get("is_guest"):
        return jsonify(ok=False, error="Sign in to sync PDF settings."), 401
    # An old tab must never send settings to a different signed-in account.
    if request.args.get("viewer_user_id") != str(user_id):
        return jsonify(ok=False, error="Account changed. Reload the recipe."), 403
    patch = (request.get_json(silent=True) or {}) if request.method == "PATCH" else None
    result, status = recipe_pdf_preferences(user_id, patch)
    return jsonify(result), status, {"Cache-Control": "private, no-store"}


def notification_account_error():
    user_id = session.get("user_id")
    if not user_id or session.get("is_guest"):
        return jsonify(success=False, errors=["Sign in to manage notifications."]), 401
    viewers = request.args.getlist("viewer_user_id")
    if viewers and viewers != [str(user_id)]:
        return jsonify(success=False, errors=["Account changed. Reload Settings."]), 403


@account_bp.route("/account/notifications/custom-preview", methods=["POST"])
def preview_custom_spending():
    from PushShoppingList.services import custom_schedules, custom_spending, spending_summaries as summaries

    error = notification_account_error()
    if error:
        return error
    user = current_public_user()
    if not user:
        return jsonify(success=False, errors=["Sign in to preview spending."]), 401
    draft = request.get_json(silent=True)
    item_id = request.args.get("summary_id")
    previous = user.get("custom_spending_schedule") or {}
    if item_id == "new":
        previous = {}
    elif item_id is not None:
        item = custom_schedules.lookup(user, item_id)
        if not item:
            return jsonify(success=False, errors=["This summary no longer exists. Reopen Settings."]), 409
        previous = item["schedule"]
    try:
        now = datetime.now(summaries.validate(custom_spending, draft))
        schedule = summaries.make_schedule(custom_spending, draft, previous, now)
    except ValueError as exc:
        return jsonify(success=False, errors=[str(exc)]), 400
    message = custom_spending.build(now.date(), draft)
    return jsonify(success=True, message=message, next_on=schedule["starts_on"]), 200, {
        "Cache-Control": "private, no-store"}


@account_bp.route("/account/notifications", methods=["GET", "POST"])
def update_notification_settings_route():
    error = notification_account_error()
    if error:
        return error
    if request.method == "GET":
        user = current_public_user()
        if not user:
            return jsonify(success=False, errors=["Sign in to manage notifications."]), 401
        from PushShoppingList.services import spending_summaries as summaries
        for key, report in summaries.PREVIEWS.items():
            if key not in request.args:
                continue
            try:
                zone = summaries.zone(request.args[key])
            except ValueError as exc:
                return jsonify(success=False, errors=[str(exc)]), 400
            day = datetime.now(zone).date()
            title = report.TITLE
            if report is summaries.custom_spending:
                from PushShoppingList.services import custom_schedules

                items = custom_schedules.entries(user)
                item_id = request.args.get("summary_id")
                if item_id is not None:
                    item = custom_schedules.lookup(user, item_id)
                    if not item:
                        return jsonify(success=False, errors=["This summary no longer exists."]), 404
                else:
                    item = items[0] if items else None
                try:
                    if item:
                        title, text = report.notification(day, item)
                    else:
                        text = report.build(day)
                except ValueError as exc:
                    return jsonify(success=False, errors=[str(exc)]), 400
            else:
                text = report.build(day)
            return jsonify(success=True, title=title, message=text), 200, {
                "Cache-Control": "private, no-store"}
        if request.args.get("phone_code") == "1":
            # The topic grants access to the account's notification stream. Never
            # put it in an image URL, a public asset cache or a third-party QR API.
            from io import BytesIO
            import qrcode

            if not user["notifications_enabled"] or not user["notification_topic"]:
                return jsonify(success=False, errors=["Enable notifications first."]), 409
            image = BytesIO()
            qrcode.make(user["notification_topic"]).save(image, format="PNG")
            return image.getvalue(), 200, {"Content-Type": "image/png", "Cache-Control": "private, no-store",
                                           "Cross-Origin-Resource-Policy": "same-origin"}
        fields = (
            "user_id", "notifications_enabled", "notification_preferences", "notification_devices",
            "pantry_keep_reminder_hours", "summary_failure_email_retry", "summary_email_failure_push_retry",
            "summary_phone_failure_email_retry",
            "browser_push_connected", "notification_topic", "ntfy_url", "ntfy_deep_link",
            "last_test_notification_label", "custom_spending_schedule", "custom_spending_summaries",
            "daily_spending_schedule", "weekly_spending_schedule",
            "monthly_spending_schedule",
            "biweekly_spending_schedule", "quarterly_spending_schedule",
            "semiannual_spending_schedule",
            "yearly_spending_schedule",
        )
        return jsonify(success=True, user={key: user[key] for key in fields}), 200, {"Cache-Control": "private, no-store"}

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(success=False, errors=["Invalid notification settings."]), 400
    if "custom_summary" in payload and not isinstance(payload["custom_summary"], dict):
        return jsonify(success=False, errors=["Invalid custom summary."]), 400
    if "summary_phone_failure_email_retry" in payload and payload["summary_phone_failure_email_retry"] is None:
        return jsonify(success=False, errors=["Choose a valid retry schedule for phone alert emails."]), 400
    if "summary_email_failure_push_retry" in payload and payload["summary_email_failure_push_retry"] is None:
        return jsonify(success=False, errors=["Choose a valid push retry schedule."]), 400
    if "summary_failure_email_retry" in payload and payload["summary_failure_email_retry"] is None:
        return jsonify(success=False, errors=["Choose a valid email retry schedule."]), 400
    if "pantry_keep_reminder_hours" in payload and payload["pantry_keep_reminder_hours"] is None:
        return jsonify(success=False, errors=["Choose a valid Pantry reminder time."]), 400
    result = update_notification_settings(
        session.get("user_id"),
        pantry_keep_reminder_hours=payload.get("pantry_keep_reminder_hours"),
        summary_failure_email_retry=payload.get("summary_failure_email_retry"),
        summary_email_failure_push_retry=payload.get("summary_email_failure_push_retry"),
        summary_phone_failure_email_retry=payload.get("summary_phone_failure_email_retry"),
        custom_summary=payload.get("custom_summary"),
        enabled=payload.get("enabled"),
        preferences=payload.get("preferences"),
        custom_schedule=payload.get("custom_spending_schedule"),
        daily_schedule=payload.get("daily_spending_schedule"),
        weekly_schedule=payload.get("weekly_spending_schedule"),
        biweekly_schedule=payload.get("biweekly_spending_schedule"),
        monthly_schedule=payload.get("monthly_spending_schedule"),
        quarterly_schedule=payload.get("quarterly_spending_schedule"),
        semiannual_schedule=payload.get("semiannual_spending_schedule"),
        yearly_schedule=payload.get("yearly_spending_schedule"),
        browser_subscription=payload.get("browser_push_subscription") if isinstance(payload.get("browser_push_subscription"), dict) else None,
        browser_permission=payload.get("browser_permission") if "browser_permission" in payload else None,
        device_info=payload.get("device") if isinstance(payload.get("device"), dict) else None,
    )
    return json_account_result(result, error_status=result.get("status", 400))


@account_bp.route("/account/notifications/device-subscribe", methods=["POST"])
def start_device_notification_subscription_route():
    error = notification_account_error()
    if error:
        return error
    payload = request.get_json(silent=True) or {}
    result = start_device_notification_subscription(
        session.get("user_id"),
        payload.get("device_type") or payload.get("device") or "",
    )
    return json_account_result(result)


@account_bp.route("/account/notifications/custom-history", methods=["GET"])
def custom_spending_history():
    import sqlite3
    from PushShoppingList.services import custom_push_history, custom_schedules

    error = notification_account_error()
    if error:
        return error
    headers = {"Cache-Control": "private, no-store"}
    summary_id = request.args.get("summary_id")
    user = current_public_user() or {}
    entry = custom_schedules.lookup(user, summary_id)
    if not entry:
        return jsonify(success=False, errors=["This summary is no longer available."]), 404, headers
    try:
        active = entry["enabled"] and accounts.notification_preference_enabled(user, "custom_spending")
        result = custom_push_history.page(session["user_id"], summary_id, request.args.get("kind", "all"),
                                          request.args.get("before"), active_entry=entry if active else None)
    except ValueError as exc:
        return jsonify(success=False, errors=[str(exc)]), 400, headers
    except (OSError, sqlite3.Error):
        return jsonify(success=False, errors=["History is temporarily unavailable. Try again."]), 503, headers
    return jsonify(success=True, **result), 200, headers


@account_bp.route("/account/notifications/custom-history/resend", methods=["POST"])
def resend_custom_spending_history():
    import sqlite3
    from PushShoppingList.services import custom_push_history
    from PushShoppingList.services.file_lock_service import WorkspaceLockTimeout

    error = notification_account_error()
    if error:
        return error
    headers = {"Cache-Control": "private, no-store"}
    payload = request.get_json(silent=True)
    if (not isinstance(payload, dict) or set(payload) != {"summary_id", "attempt_id"}
            or not isinstance(payload["summary_id"], str) or type(payload["attempt_id"]) is not int
            or not 0 < payload["attempt_id"] < 2**63):
        return jsonify(success=False, errors=["Choose a failed notification from history."]), 400, headers
    try:
        result = accounts.resend_custom_notification(session["user_id"], payload["summary_id"], payload["attempt_id"])
    except custom_push_history.AlreadyHandled as exc:
        return jsonify(success=False, errors=[str(exc)]), 409, headers
    except WorkspaceLockTimeout:
        return jsonify(success=False, errors=["Another summary is sending. Refresh history in a moment."]), 409, headers
    except (OSError, sqlite3.Error):
        return jsonify(success=False, errors=["History is unavailable. Refresh to check the latest result."]), 503, headers
    if not result["ok"]:
        return jsonify(success=False, errors=[result["error"]]), result["status"], headers
    return jsonify(success=True, attempt_id=result["attempt_id"]), 200, headers


@account_bp.route("/account/notifications/summary-failure-email/history", methods=["GET"])
def summary_failure_email_history():
    return _summary_alert_history("email")


@account_bp.route("/account/notifications/summary-failure-email/push-history", methods=["GET"])
def summary_email_failure_push_history():
    return _summary_alert_history("push")


@account_bp.route("/account/notifications/summary-phone-failure-email/history", methods=["GET"])
def phone_failure_email_history():
    return _summary_alert_history("phone-failure-email")


def _summary_alert_history(channel):
    from PushShoppingList.services import custom_push_history, custom_schedules

    error = notification_account_error()
    if error:
        return error
    headers = {"Cache-Control": "private, no-store"}
    label = "push" if channel == "push" else "email"
    if not request.args.get("viewer_user_id"):
        return jsonify(success=False, errors=[f"Reload Settings to view {label} history."]), 403, headers
    user = accounts.find_user_by_id(session["user_id"])
    if not accounts.account_can_sign_in(user):
        return jsonify(success=False, errors=[f"Sign in to view {label} history."]), 401, headers
    summaries = {item["id"]: item["name"] for item in custom_schedules.entries(user)}
    source = request.args.get("source", "all")
    if source not in ("all", "automatic", "test") and source not in summaries:
        return jsonify(success=False, errors=["This summary is no longer available."]), 404, headers
    try:
        page = custom_push_history.email_page(
            user["user_id"], source, request.args.get("status", "all"), request.args.get("before"),
            channel=channel, recipient=str(user.get("email") or "").strip())
    except ValueError as exc:
        return jsonify(success=False, errors=[str(exc)]), 400, headers
    except (OSError, sqlite3.Error):
        return jsonify(success=False, errors=[f"{label.title()} history is temporarily unavailable. Try again."]), 503, headers
    if channel != "push":
        for item in page["items"]:
            item["recipient_changed"] = item["recipient"] != user["email"].strip()
    return jsonify(success=True, summaries=summaries, **page), 200, headers


@account_bp.route("/account/notifications/summary-failure-email/resend", methods=["POST"])
def resend_summary_failure_email():
    return _resend_summary_alert("email")


@account_bp.route("/account/notifications/summary-failure-email/push-history/resend", methods=["POST"])
def resend_summary_email_failure_push():
    return _resend_summary_alert("push")


@account_bp.route("/account/notifications/summary-phone-failure-email/resend", methods=["POST"])
def resend_phone_failure_email():
    return _resend_summary_alert("phone-failure-email")


def _resend_summary_alert(channel):
    from PushShoppingList.services import custom_push_history, email_service
    from PushShoppingList.services.file_lock_service import WorkspaceLockTimeout

    error = notification_account_error()
    if error:
        return error
    headers = {"Cache-Control": "private, no-store"}
    push = channel == "push"
    field = "attempt_id" if push else "email_id"
    label = "push" if push else "email"
    if not same_origin() or not request.args.get("viewer_user_id"):
        return jsonify(success=False, errors=["Reload Settings before resending."]), 403, headers
    payload = request.get_json(silent=True)
    if (not isinstance(payload, dict) or set(payload) != {field}
            or type(payload[field]) is not int or not 0 < payload[field] < 2**63):
        return jsonify(success=False, errors=[f"Choose a failed {label} from history."]), 400, headers
    try:
        if push:
            result = accounts.resend_email_failure_push(session["user_id"], payload[field])
        else:
            result = email_service.resend_summary_failure_email(
                session["user_id"], payload[field], phone_failure=channel == "phone-failure-email")
    except custom_push_history.AlreadyHandled as exc:
        return jsonify(success=False, errors=[str(exc)]), 409, headers
    except WorkspaceLockTimeout:
        return jsonify(success=False, errors=["Another alert is sending. Refresh history in a moment."]), 409, headers
    except (OSError, sqlite3.Error):
        return jsonify(success=False, errors=[f"{label.title()} history is temporarily unavailable. Try again."]), 503, headers
    if not result["ok"]:
        if result.get("retry_after"):
            headers["Retry-After"] = str(result["retry_after"])
        response = jsonify(success=False, errors=[result["error"]], retry_after=result.get("retry_after"))
        return response, result["status"], headers
    return jsonify(success=True, **{field: result[field]}), 200, headers


@account_bp.route("/account/notifications/summary-failure-email/test-push", methods=["POST"])
def test_summary_email_failure_push():
    error = notification_account_error()
    if error:
        return error
    headers = {"Cache-Control": "private, no-store"}
    if not same_origin() or not request.args.get("viewer_user_id"):
        return jsonify(success=False, errors=["Reload Settings before sending a test push."]), 403, headers
    if request.get_json(silent=True) != {}:
        return jsonify(success=False, errors=["This test uses only your connected phone and sample data."]), 400, headers

    result = accounts.send_test_email_failure_push(session["user_id"])
    if result["ok"]:
        return jsonify(success=True, preview=result["preview"], retry_after=result["retry_after"],
                       last_test_notification_label=result["last_test_notification_label"]), 200, headers
    wait = result.get("retry_after", 0)
    if wait:
        headers["Retry-After"] = str(wait)
    return jsonify(success=False, errors=[result["error"]], retry_after=wait), result["status"], headers


@account_bp.route("/account/notifications/summary-failure-email/test", methods=["POST"])
def test_summary_failure_email():
    return _test_failure_email(phone_failure=False)


@account_bp.route("/account/notifications/summary-phone-failure-email/test", methods=["POST"])
def test_phone_failure_email():
    return _test_failure_email(phone_failure=True)


def _test_failure_email(*, phone_failure):
    from PushShoppingList.services import email_service

    error = notification_account_error()
    if error:
        return error
    headers = {"Cache-Control": "private, no-store"}
    if not same_origin() or not request.args.get("viewer_user_id"):
        return jsonify(success=False, errors=["Reload Settings before sending a test email."]), 403, headers
    if request.get_json(silent=True) != {}:
        return jsonify(success=False, errors=["This test uses your verified account email only."]), 400, headers
    user = accounts.find_user_by_id(session["user_id"])
    if not accounts.can_receive_summary_email(user):
        return jsonify(success=False, errors=["Verify your account email before sending a test."]), 403, headers

    result = email_service.send_summary_failure_test(user, phone_failure=phone_failure)
    if result["ok"]:
        return jsonify(success=True, preview=result["preview"], retry_after=result["retry_after"]), 200, headers
    if result.get("configured") is False:
        return jsonify(success=False, errors=["Email delivery isn’t configured on this server."]), 503, headers
    if result.get("unavailable"):
        return jsonify(success=False, errors=["Test email is temporarily unavailable. Try again later."]), 503, headers
    wait = result["retry_after"]
    headers["Retry-After"] = str(wait)
    if result.get("throttled"):
        return jsonify(success=False, errors=["A test was requested recently. Please wait before trying again."],
                       retry_after=wait), 429, headers
    error = result.get("error") or "Couldn’t confirm the test email. Check your inbox before trying again."
    return jsonify(success=False, errors=[error], retry_after=wait), 502, headers


@account_bp.route("/account/notifications/custom-test", methods=["POST"])
def test_custom_spending_push():
    from PushShoppingList.services import custom_push_history, custom_schedules, custom_spending, spending_summaries

    error = notification_account_error()
    if error:
        return error
    user = current_public_user()
    if not user:
        return jsonify(success=False, errors=["Sign in to test notifications."]), 401
    if not user["notifications_enabled"] or not user["notification_topic"]:
        return jsonify(success=False, errors=["Enable push and connect your phone before sending a test."]), 409
    try:
        payload = request.get_json(silent=True)
        draft_scope = None
        if isinstance(payload, dict) and "id" not in payload and "draft_key" in payload:
            draft_scope = custom_push_history.draft_scope(payload.pop("draft_key"))
        item, saved = custom_schedules.for_test(user, payload)
        zone = spending_summaries.validate(custom_spending, item["schedule"])
        push = custom_spending.notification(datetime.now(zone).date(), item)
    except custom_schedules.Conflict as exc:
        return jsonify(success=False, errors=[str(exc)]), 409
    except ValueError as exc:
        return jsonify(success=False, errors=[str(exc)]), 400
    result = send_test_notification(session["user_id"], custom_push=push, saved=saved, draft_scope=draft_scope)
    if not result["ok"]:
        return jsonify(success=False, errors=result["errors"]), result.get("status", 502)
    return jsonify(success=True, last_test_notification_label=result["user"]["last_test_notification_label"]), 200, {
        "Cache-Control": "private, no-store"}


@account_bp.route("/account/notifications/test", methods=["POST"])
def send_test_notification_route():
    error = notification_account_error()
    if error:
        return error
    result = send_test_notification(session.get("user_id"))
    return json_account_result(result)


@account_bp.route("/account/phone/verification/request", methods=["POST"])
def request_phone_verification_route():
    result = request_phone_verification(session.get("user_id"))

    if result.get("ok"):
        session.pop("phone_verification_code", None)

        if password_reset_sms_configured():
            sms_result = send_phone_verification_sms(result.get("user"), result.get("code"))

            if not sms_result.get("ok"):
                flash(
                    sms_result.get("error")
                    or "Phone verification text could not be sent. Check SMS settings.",
                    "error",
                )
                return redirect(url_for("main_bp.index", _anchor="userAccountSection"))
        else:
            session["phone_verification_code"] = result.get("code")
            flash(
                "Text messaging is not configured yet, so a local phone verification code is available below.",
                "success",
            )
            return redirect(url_for("main_bp.index", _anchor="userAccountSection"))

        flash("A phone verification code has been sent.", "success")
    else:
        flash_account_result(result, "")

    return redirect(url_for("main_bp.index", _anchor="userAccountSection"))


@account_bp.route("/account/phone/verification/confirm", methods=["POST"])
def confirm_phone_verification_route():
    result = verify_phone_code(
        session.get("user_id"),
        request.form.get("phone_verification_code"),
    )

    if result.get("ok"):
        session.pop("phone_verification_code", None)
        flash("Phone number verified.", "success")
    else:
        flash_account_result(result, "")

    return redirect(url_for("main_bp.index", _anchor="userAccountSection"))


@account_bp.route("/account/delete/request", methods=["POST"])
def request_account_delete_route():
    result = request_account_delete(session.get("user_id"))

    if result.get("ok"):
        session.pop("account_delete_link", None)
        delete_link = account_delete_link(result["token"])

        if password_reset_email_configured():
            email_result = send_account_delete_email(result.get("user"), delete_link)

            if not email_result.get("ok"):
                flash(
                    email_result.get("error")
                    or "Account deletion email could not be sent. Check SMTP settings.",
                    "error",
                )
                return redirect(url_for("main_bp.index", _anchor="userAccountSection"))
        else:
            session["account_delete_link"] = delete_link
            flash(
                "Email is not configured yet, so a local account deletion verification link is available below.",
                "success",
            )
            return redirect(url_for("main_bp.index", _anchor="userAccountSection"))

        flash("An account deletion verification email has been sent.", "success")
    else:
        flash_account_result(result, "")

    return redirect(url_for("main_bp.index", _anchor="userAccountSection"))


@account_bp.route("/account/delete/<token>", methods=["GET"])
def open_account_delete_route(token):
    return redirect(url_for("main_bp.index", account_delete_token=token, _anchor="userAccountSection"))


@account_bp.route("/account/delete/complete", methods=["POST"])
def complete_account_delete_route():
    result = delete_account_with_token(request.form.get("account_delete_token"))
    response = make_response(redirect(url_for("main_bp.index", _anchor="userAccountSection")))

    if result.get("ok"):
        session.pop("account_delete_link", None)
        flash("Account deleted. You are using the guest workspace.", "success")
        response.delete_cookie(TWO_FACTOR_TRUST_COOKIE)
        return response

    flash_account_result(result, "")
    return redirect(
        url_for(
            "main_bp.index",
            account_delete_token=request.form.get("account_delete_token", ""),
            _anchor="userAccountSection",
        )
    )


@account_bp.get("/api/account/sessions")
def sessions_status_route():
    account = g.get("plan_account")
    if not account or session.get("is_guest"):
        return jsonify(error="Sign in to view sessions."), 401
    if request.args.getlist("viewer_user_id") != [str(account["user_id"])]:
        return jsonify(error="Account changed. Reload Settings."), 403
    try:
        browsers = account_sessions()
    except (OSError, sqlite3.Error):
        return jsonify(error="Could not load signed-in browsers."), 503
    return jsonify(
        user_id=account["user_id"], email=account.get("email", ""),
        last_sign_in_at=account.get("firebase_last_login_at") or account.get("last_login_at"),
        sessions=browsers,
    ), 200, {"Cache-Control": "private, no-store"}


@account_bp.get("/api/account/security")
def security_status_route():
    # Use the account validated for this request. Never return enrollment or recovery material.
    account = g.get("plan_account")
    if not account or session.get("is_guest"):
        return jsonify(error="Sign in to view security settings."), 401
    if request.args.getlist("viewer_user_id") != [str(account["user_id"])]:
        return jsonify(error="Account changed. Reload Settings."), 403
    user = accounts.public_user(account)
    fields = (
        "user_id", "email", "email_verified", "auth_provider", "two_factor_enabled",
        "two_factor_setup_pending", "two_factor_backup_codes_remaining",
    )
    status = {key: user[key] for key in fields}
    status["setup_in_this_session"] = accounts.is_current_two_factor_setup(account)
    return jsonify(status), 200, {"Cache-Control": "private, no-store"}


@account_bp.route("/account/2fa/start", methods=["POST"])
def start_two_factor_setup_route():
    result = start_two_factor_setup(security_form_user_id())
    flash_account_result(result, "Two-factor setup started.")
    return two_factor_panel_redirect()


@account_bp.route("/account/2fa/enable", methods=["POST"])
def enable_two_factor_route():
    result = enable_two_factor(
        security_form_user_id(),
        request.form.get("code"),
    )

    if result.get("ok"):
        session["two_factor_backup_codes"] = result.get("backup_codes", [])
        session["pending_2fa_context"] = "setup_confirmation"

    flash_account_result(result, "Two-factor authentication enabled.")
    return two_factor_panel_redirect()


@account_bp.route("/account/2fa/cancel-setup", methods=["POST"])
def cancel_two_factor_setup_route():
    result = cancel_two_factor_setup(security_form_user_id())
    flash_account_result(result, "Two-factor setup canceled.")
    return two_factor_panel_redirect()


@account_bp.route("/account/2fa/disable", methods=["POST"])
def disable_two_factor_route():
    result = disable_two_factor(
        security_form_user_id(),
        request.form.get("password"),
        request.form.get("code"),
    )
    flash_account_result(result, "Two-factor authentication disabled.")
    response = make_response(two_factor_panel_redirect())

    if result.get("ok"):
        response.delete_cookie(TWO_FACTOR_TRUST_COOKIE)

    return response


@account_bp.route("/account/2fa/backup-codes/regenerate", methods=["POST"])
def regenerate_two_factor_backup_codes_route():
    result = regenerate_two_factor_backup_codes(
        security_form_user_id(),
        request.form.get("password"),
        request.form.get("code"),
    )

    if result.get("ok"):
        session["two_factor_backup_codes"] = result.get("backup_codes", [])

    flash_account_result(result, "Backup codes regenerated.")
    if result.get("ok"):
        return redirect(url_for("main_bp.index", _anchor="userAccountSection"))

    return two_factor_panel_redirect()
