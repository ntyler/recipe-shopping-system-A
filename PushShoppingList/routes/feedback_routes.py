from flask import Blueprint, abort, jsonify, redirect, request, send_file, session, url_for, render_template
from werkzeug.exceptions import RequestEntityTooLarge

from PushShoppingList.services import feedback_attachments as uploads
from PushShoppingList.services import feedback_service as tickets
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
            status=ticket["status"],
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
    result = update_feedback_as_admin(
        current_public_user(),
        feedback_id,
        request.form,
        request.files,
    )
    return feedback_response(result, "Feedback updated.", f"admin-feedback-{feedback_id}")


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
