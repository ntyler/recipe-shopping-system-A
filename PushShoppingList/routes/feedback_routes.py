from flask import Blueprint, abort, jsonify, redirect, request, send_file, session, url_for, render_template
from werkzeug.exceptions import RequestEntityTooLarge

from PushShoppingList.services import feedback_attachments as uploads
from PushShoppingList.services import feedback_service as tickets
from PushShoppingList.services import notification_service as notifications
from PushShoppingList.services import user_management_service as management
from PushShoppingList.services.feedback_service import get_feedback_attachment
from PushShoppingList.services.feedback_service import add_feedback_comment
from PushShoppingList.services.feedback_service import create_feedback
from PushShoppingList.services.feedback_service import display_feedback_id
from PushShoppingList.services.feedback_service import mark_feedback_notifications_read
from PushShoppingList.services.feedback_service import reopen_feedback_ticket
from PushShoppingList.services.feedback_service import update_feedback_as_admin
from PushShoppingList.services.user_account_service import current_public_user


feedback_bp = Blueprint("feedback_bp", __name__)


@feedback_bp.before_request
def limit_feedback_request():
    if request.method == "POST":
        # Allow space for text fields and the multipart envelope.
        limit = uploads.MAX_TOTAL + 1024 * 1024
        request.max_content_length = min(request.max_content_length or limit, limit)


@feedback_bp.errorhandler(tickets.FeedbackUnavailable)
def feedback_unavailable(error):
    return jsonify(ok=False, errors=["Tickets are temporarily unavailable. Please try again later."]), 503


@feedback_bp.errorhandler(RequestEntityTooLarge)
def feedback_too_large(error):
    return jsonify(ok=False, errors=["Attachments exceed the 50 MB limit."]), 413


@feedback_bp.route("/api/notifications", methods=["GET", "POST"])
def notification_inbox():
    user = current_public_user()
    if not user or not user.get("user_id"):
        return jsonify(ok=False), 401
    if request.method == "POST":
        if not management.valid_token(request.headers.get("X-CSRF-Token")):
            return jsonify(ok=False), 403
        body = request.get_json(silent=True)
        ids = body.get("ids") if isinstance(body, dict) else None
        if not isinstance(ids, list) or not ids or not all(isinstance(key, str) and len(key) == 32 for key in ids):
            return jsonify(ok=False), 400
        if not notifications.acknowledge(user, ids):
            return jsonify(ok=False), 404
        return jsonify(ok=True), 200, {"Cache-Control": "private, no-store"}

    state = request.args.get("state", "all")
    view = request.args.get("view", "")
    topic = request.args.get("topic", "")
    if topic and topic not in notifications.topics_for(user):
        return jsonify(ok=False), 400
    limit = request.args.get("limit", 0, type=int)
    if state not in {"all", "read", "unread"} or view not in {"", "mine", "admin"} or limit < 0:
        return jsonify(ok=False), 400
    data = notifications.inbox(user, state=state, view=view, topic=topic, search=request.args.get("search", ""), limit=limit)
    return jsonify(ok=True, csrf=management.csrf_token(), **data), 200, {"Cache-Control": "private, no-store"}


@feedback_bp.post("/api/notifications/preferences")
def save_notification_preferences():
    user = current_public_user()
    if not user or not user.get("user_id"):
        return jsonify(ok=False), 401
    if not management.valid_token(request.headers.get("X-CSRF-Token")):
        return jsonify(ok=False), 403
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not notifications.update_preferences(user, body.get("preferences")):
        return jsonify(ok=False), 400
    return jsonify(ok=True), 200, {"Cache-Control": "private, no-store"}


@feedback_bp.get("/feedback/<feedback_id>/attachments/<attachment_id>")
def download_attachment(feedback_id, attachment_id):
    match = get_feedback_attachment(current_public_user(), feedback_id, attachment_id)
    if not match:
        abort(404)
    attachment, path = match
    ext = path.suffix[1:].lower()
    if request.args.get("preview") == "document" and ext in {"txt", "csv", "md", "pdf"}:
        response = send_file(path, as_attachment=False, download_name=attachment["original_name"],
                             mimetype="application/pdf" if ext == "pdf" else "text/plain")
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
    elif request.args.get("preview"):
        if path.suffix[1:].lower() not in uploads.IMAGE_FORMATS:
            abort(404)
        try:
            image = uploads.preview(path, thumbnail=request.args["preview"] == "thumb")
        except Exception:
            abort(404)
        response = send_file(image, mimetype="image/png")
    else:
        response = send_file(path, as_attachment=True, download_name=attachment["original_name"],
                             mimetype="application/octet-stream")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "private, no-store"
    return response


@feedback_bp.get("/feedback/rows")
def changed_ticket_rows():
    """Refresh affected list rows only. Loading these summaries never reads a conversation."""
    user = current_public_user()
    if not user or not user.get("user_id"):
        return jsonify(ok=False), 401
    mine = set(request.args.getlist("mine"))
    admin = set(request.args.getlist("admin")) if tickets.is_feedback_admin(user) else set()
    rows = []
    for item in tickets.load_feedback_payload()["feedback"]:
        key = item["feedback_id"]
        for view, allowed in (("mine", key in mine and item["user"]["user_id"] == user["user_id"]),
                              ("admin", key in admin)):
            if allowed:
                summary = tickets.ticket_summary(item, user, include_user=view == "admin")
                rows.append(dict(view=view, ticket=key,
                                 html=render_template("sections/feedback_row.html", feedback=summary)))
    return jsonify(viewer=user["user_id"], rows=rows), 200, {"Cache-Control": "private, no-store"}


@feedback_bp.get("/feedback/<feedback_id>/thread")
def ticket_thread(feedback_id):
    staff = request.args.get("view") == "admin"
    ticket = tickets.ticket_for_reader(current_public_user(), feedback_id, staff)
    if not ticket:
        abort(404)
    response = jsonify(
        html=render_template("sections/feedback_ticket.html", feedback=ticket,
                             statuses=tickets.FEEDBACK_STATUSES, priorities=tickets.FEEDBACK_PRIORITIES,
                             agents=tickets.support_agents() if staff else {}),
        row=render_template("sections/feedback_row.html", feedback=ticket),
        other_row=render_template("sections/feedback_row.html", feedback=ticket["other_row"])
        if ticket.get("other_row") else None,
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


def feedback_response(result, message, anchor):
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        if not result.get("ok"):
            return jsonify(
                ok=False, errors=result.get("errors", ["Please try again."]),
                file_errors=result.get("file_errors", {}),
            ), 422
        if request.headers.get("X-Feedback-Workspace") == "tickets":
            return jsonify(ok=True, feedback_id=result.get("feedback_id"))
        flash_feedback_result(result, message)
        return jsonify(ok=True, redirect=url_for("main_bp.index", _anchor=anchor))
    flash_feedback_result(result, message)
    return redirect(url_for("main_bp.index", _anchor=anchor))


def flash_feedback_result(result, success_message):
    if result.get("ok"):
        session["feedback_messages"] = [{"category": "success", "text": success_message}]
        return

    session["feedback_messages"] = [
        {"category": "error", "text": error}
        for error in result.get("errors", ["Something went wrong. Please try again."])
    ]


@feedback_bp.route("/feedback/submit", methods=["POST"])
def submit_feedback_route():
    result = create_feedback(
        current_public_user(),
        request.form,
        request.files,
    )
    if result.get("ok") and request.headers.get("X-Feedback-Workspace") == "tickets":
        ticket = result["feedback"]
        return jsonify(
            ok=True, feedback_id=result["feedback_id"], display_id=ticket["display_feedback_id"],
            status=ticket["status"], ai_state=ticket["ai_state"],
            row=render_template("sections/feedback_row.html", feedback=ticket),
            admin_row=render_template("sections/feedback_row.html", feedback=result["admin_row"])
            if result.get("admin_row") else None,
        )
    message = (
        f"Feedback {display_feedback_id(result.get('feedback_id'))} submitted."
        if result.get("feedback_id")
        else "Feedback submitted."
    )
    return feedback_response(result, message, "feedbackSupportSection")


@feedback_bp.route("/feedback/<feedback_id>/admin", methods=["POST"])
def update_feedback_admin_route(feedback_id):
    action = request.form.get("action")
    if action in {"takeover", "hand_back", "ai_reply"} and not management.valid_token(request.form.get("csrf")):
        abort(403)
    update = tickets.request_ai_reply if action == "ai_reply" else update_feedback_as_admin
    result = update(
        current_public_user(),
        feedback_id,
        request.form,
        request.files,
    )
    return feedback_response(result, "Feedback updated.", f"admin-feedback-{feedback_id}")


@feedback_bp.get("/feedback/assistant/settings")
def read_support_settings_route():
    user = current_public_user()
    if not tickets.is_feedback_admin(user) or request.args.getlist("viewer_user_id") != [user["user_id"]]:
        return jsonify(ok=False), 403
    settings = tickets.agent.settings(tickets.load_feedback_payload())
    return jsonify(viewer=user["user_id"], settings=settings), 200, {"Cache-Control": "private, no-store"}


@feedback_bp.post("/feedback/assistant/settings")
def support_settings_route():
    user = current_public_user()
    if not tickets.is_feedback_admin(user) or not management.valid_token(request.form.get("csrf")):
        return jsonify(ok=False, errors=["Administrator access required. Refresh and try again."]), 403
    result = tickets.save_agent_settings(user, request.form)
    return feedback_response(result, "AI support settings saved.", "settingsFeedbackPanel")


@feedback_bp.post("/feedback/<feedback_id>/assistant")
def support_action_route(feedback_id):
    if not management.valid_token(request.form.get("csrf")):
        return jsonify(ok=False, errors=["Refresh the ticket and try again."]), 403
    result = tickets.customer_agent_action(current_public_user(), feedback_id, request.form.get("action"))
    return feedback_response(result, "Ticket updated.", f"feedback-{feedback_id}")


@feedback_bp.route("/feedback/<feedback_id>/comment", methods=["POST"])
def add_feedback_comment_route(feedback_id):
    result = add_feedback_comment(
        current_public_user(),
        feedback_id,
        request.form.get("commentText"),
        request.files,
    )
    return feedback_response(result, "Reply sent to support.", f"feedback-{feedback_id}")


@feedback_bp.route("/feedback/<feedback_id>/reopen", methods=["POST"])
def reopen_feedback_route(feedback_id):
    result = reopen_feedback_ticket(
        current_public_user(),
        feedback_id,
    )
    return feedback_response(result, "Ticket reopened.", f"feedback-{feedback_id}")


@feedback_bp.route("/feedback/<feedback_id>/mark-read", methods=["POST"])
def mark_feedback_read_route(feedback_id):
    result = mark_feedback_notifications_read(
        current_public_user(),
        feedback_id, staff=request.form.get("view") == "admin", through=request.form.get("through"),
    )
    return feedback_response(result, "Feedback updates marked read.", f"feedback-{feedback_id}")
