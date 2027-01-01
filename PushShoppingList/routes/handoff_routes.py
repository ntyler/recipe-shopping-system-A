"""Signed-in trip management and an isolated, capability-only shopper API."""
import json
import os
import re
from urllib.parse import urlsplit

import requests
from flask import Blueprint, Response, jsonify, request, url_for

from ..services import (entitlement_service, handoff, handoff_store as store, pantry_service,
                        sms_service, storage_service, user_management_service, user_account_service)
from ..services.handoff_store import TripError

handoff_bp = Blueprint("handoff_bp", __name__)


@handoff_bp.after_request
def private(response):
    response.headers.update({"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer",
                             "X-Robots-Tag": "noindex, nofollow", "X-Content-Type-Options": "nosniff"})
    return response


@handoff_bp.errorhandler(ValueError)
def invalid(error):
    code = getattr(error, "status", 400)
    return jsonify(ok=False, error=str(error)), code


@handoff_bp.errorhandler(pantry_service.InventoryConflict)
def changed(error):
    return jsonify(ok=False, error=str(error)), 409


def actor():
    uid = storage_service.active_user_id()
    if not uid or request.headers.get("X-Viewer-User-Id") != uid or (
            request.method == "POST" and not user_management_service.valid_token(request.headers.get("X-CSRF-Token"))):
        raise TripError("Sign in again to manage this shopping list.", 403)
    return uid


def link_base():
    return (os.environ.get("SHOPPING_APP_SHOPPER_BASE_URL") or os.environ.get(
        "SHOPPING_APP_ACCOUNT_LINK_BASE_URL") or "").strip().rstrip("/")


def sms_ready():
    base = urlsplit(link_base())
    return bool(base.scheme == "https" and base.hostname and sms_service.password_reset_sms_configured())


def owner_result(trip):
    result = handoff.public(trip, True)
    if trip["state"] == "active":
        result["link"] = (link_base()+url_for("handoff_bp.shopper_page")+"#"+
                          store.signer().dumps(trip["id"]))
    return jsonify(ok=True, trip=result, sms=sms_ready())


def send_text(owner, trip_id, body):
    if not sms_ready():
        raise TripError("Use your device’s messaging app or copy the link.")
    number = user_account_service.normalize_phone_for_storage(handoff.text(body.get("phone"), 30, True))
    if not re.fullmatch(r"\+[1-9]\d{7,14}", number or ""):
        raise TripError("Use a mobile number with its country code.")
    with store.connection(True) as db:
        trip = store.load(db, trip_id, owner)
        if trip["state"] != "active":
            raise TripError("Shopping has already finished.")
        store.limit(db, owner, "sms", 8, store.DAY)
        store.limit(db, owner, "sms-minute", 1, 60)
        link = link_base()+url_for("handoff_bp.shopper_page")+"#"+store.signer().dumps(trip["id"])
    cfg = sms_service.sms_config()
    try:
        response = requests.post(
            f"https://api.twilio.com/2010-04-01/Accounts/{cfg['account_sid']}/Messages.json",
            data={"To": number, "From": cfg["from_phone"], "Body": f"AI Pantry\n{trip['note']}\n{link}"},
            auth=(cfg["account_sid"], cfg["auth_token"]), timeout=12)
        response.raise_for_status()
    except requests.RequestException as e:
        raise TripError("Text delivery could not be confirmed. You can copy the link.", 502) from e
    return jsonify(ok=True)


def payload():
    if request.mimetype == "multipart/form-data":
        data = json.loads(request.form.get("data", "{}"))
    else:
        data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise TripError("Invalid trip request.")
    return data


@handoff_bp.route("/api/shopping/handoff", methods=["GET", "POST"])
def manage():
    owner = actor()
    if request.method == "GET":
        if "preview" in request.args:
            entitlement_service.check_endpoint("main_bp.meal_plan_shopping_add_route")
            data = handoff.preview(request.args["preview"])
            data["labels"] = [v["label"] for rules in data.pop("rules").values() for v in rules]
            return jsonify(ok=True, preview=data, sms=sms_ready(), base=link_base())
        with store.connection() as db:
            if request.args.get("id"):
                return owner_result(store.load(db, request.args["id"], owner))
            return jsonify(ok=True, trips=store.overview(db, owner))
    body = payload()
    action = body.get("action")
    if action == "create":
        entitlement_service.check_endpoint("main_bp.meal_plan_shopping_add_route")
        return owner_result(handoff.start(owner, body))
    uid = handoff.text(body.get("id"), 40, True)
    if action == "sms":
        return send_text(owner, uid, body)
    with store.connection(True) as db:
        trip = store.load(db, uid, owner)
        if action == "confirm":
            handoff.confirm(trip, body)
            store.delete(db, uid)
            return jsonify(ok=True)
        handoff.change(db, trip, body, True)
        if action == "revoke":
            return jsonify(ok=True)
        store.save(db, trip)
        return owner_result(trip)


@handoff_bp.get("/shop-trip")
def shopper_page():
    # No account shell, access token in URLs sent to the server, or third-party assets.
    from flask import render_template
    response = Response(render_template("shopper.html"), mimetype="text/html")
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' blob:; style-src 'self' 'unsafe-inline'; "
        "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; object-src 'none'; form-action 'none'")
    return response


def shopper_id():
    return store.token_id(request.headers.get("X-Shopping-Link", ""))


@handoff_bp.get("/api/shop-trip/photo/<photo_id>")
def trip_photo(photo_id):
    owner = actor() if request.headers.get("X-Viewer-User-Id") else None
    uid = request.args.get("id") if owner else shopper_id()
    with store.connection() as db:
        data = store.photo(db, store.load(db, uid, owner), photo_id)
    return Response(data, mimetype="image/jpeg")


@handoff_bp.route("/api/shop-trip", methods=["GET", "POST"])
def trip_action():
    uid = shopper_id()
    if request.method == "GET":
        with store.connection() as db:
            trip = store.load(db, uid)
            if request.args.get("rev") == str(trip["rev"]):
                return jsonify(ok=True, unchanged=True)
            return jsonify(ok=True, trip=handoff.public(trip))
    if request.content_length is None or request.content_length > 24*1024*1024:
        raise TripError("Keep the total photo upload below 24 MB.", 413)
    with store.connection() as db:
        store.load(db, uid)
    body = payload()
    if body.get("action") == "scan":
        trip, result = handoff.scan(uid, body, request.files.getlist("photo"))
        return jsonify(ok=True, trip=handoff.public(trip), result=result)
    photos = None
    if body.get("action") == "substitute" and request.files.get("photo"):
        photos = handoff.normalized_photos([request.files["photo"]])
    with store.connection(True) as db:
        trip = store.load(db, uid)
        store.limit(db, uid, "action", 100, 60)
        handoff.change(db, trip, body, False, photos)
        store.save(db, trip)
        if trip["state"] == "finished":
            return jsonify(ok=True, finished=True)
        return jsonify(ok=True, trip=handoff.public(trip))
