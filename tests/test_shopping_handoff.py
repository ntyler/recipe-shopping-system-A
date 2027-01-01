"""Two isolated browser sessions sharing exactly one shopping trip."""
from io import BytesIO

import pytest
from flask import session
from PIL import Image

from test_rules_editor import rules_app, sign_in
from PushShoppingList.services import shopping_list_service, handoff_store, pantry_service

OWNER = "/api/shopping/handoff"
GUEST = "/api/shop-trip"


@pytest.fixture
def family(rules_app, tmp_path, monkeypatch):
    rules_app.config["HANDOFF_DB"] = tmp_path / "handoff.db"
    monkeypatch.delenv("SHOPPING_APP_SHOPPER_BASE_URL", raising=False)
    monkeypatch.delenv("SHOPPING_APP_ACCOUNT_LINK_BASE_URL", raising=False)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping_list_service.save_items(["Red wine vinegar", "Lemons", "Onions", "Limes", "Garlic", "Tomatoes", "Carrots", "Basil"])
    owner = rules_app.test_client()
    sign_in(owner, "user-a")
    with owner.session_transaction() as s:
        s["admin_csrf"] = "test"
    owner.environ_base.update(HTTP_X_VIEWER_USER_ID="user-a", HTTP_X_CSRF_TOKEN="test")
    return owner, rules_app.test_client()


def create(family, list_id="current", ai=False):
    owner, dad = family
    preview = owner.get(OWNER+"?preview="+list_id)
    assert preview.status_code == 200, preview.get_data(as_text=True)[:300]
    response = owner.post(OWNER, json=dict(action="create", list=list_id, shopper="Dad", ai=ai,
                                          fingerprint=preview.json["preview"]["fingerprint"]))
    assert response.status_code == 200, response.get_data(as_text=True)[:300]
    trip = response.json["trip"]
    dad.environ_base["HTTP_X_SHOPPING_LINK"] = trip["link"].split("#")[1]
    return trip


def test_access_and_expiry(family, rules_app, monkeypatch):
    owner, dad = family
    trip = create(family)
    assert len(trip["rows"]) == 8
    assert dad.get(GUEST).status_code == 200
    item = dad.get(GUEST).json["trip"]
    assert not {"owner", "rules", "id", "link"} & item.keys()
    assert "key" not in item["rows"][0]
    assert dad.post(GUEST, json=dict(action="revoke")).status_code == 400
    assert dad.get(OWNER).status_code in (401, 403)
    other = rules_app.test_client()
    sign_in(other, "user-b")
    assert other.get(OWNER+"?id="+trip["id"], headers={"X-Viewer-User-Id":"user-b"}).status_code == 410
    assert other.get(GUEST).status_code == 410
    assert owner.post(OWNER, json=dict(action="revoke", id=trip["id"]), headers={"X-CSRF-Token":"bad"}).status_code == 403
    assert owner.post(OWNER, json=dict(action="revoke", id=trip["id"])).status_code == 200
    assert dad.get(GUEST).status_code == 410
    trip = create(family)
    monkeypatch.setattr(handoff_store, "now", lambda: trip["expires"])
    assert dad.get(GUEST).status_code == 410


def test_substitute_and_finish(family, rules_app):
    owner, dad = family
    t = create(family)
    line = next(i for i in t["rows"] if i["name"].lower() == "limes")
    target = dict(row=line["id"], name=line["name"])
    def post(**fields):
        return dad.post(GUEST, json=dict(target, **fields))
    assert post(action="message", text="Found juice").status_code == 200
    req = post(action="substitute", product="Lime juice", unit="fl oz", amount="4")
    assert req.status_code == 200, req.json
    latest = owner.get(OWNER+"?id="+t["id"]).json["trip"]
    assert latest["messages"][0]["text"] == "Found juice"
    assert post(action="check", value=True).status_code == 409
    req_id = latest["rows"][int(line["id"])]["pending"]["id"]
    result = owner.post(OWNER, json=dict(action="approve", row=line["id"], id=t["id"], request=req_id))
    assert result.status_code == 200, result.json
    assert post(action="check", value=True).status_code == 409
    updated = post(action="check", name="Lime juice", value=True).json["trip"]
    assert post(action="finish", rev=updated["rev"]).json["finished"]
    assert dad.get(GUEST).status_code == 410
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        before = len(pantry_service.load_pantry_inventory()["items"])
    payload = dict(action="confirm", id=t["id"], entries=[dict(row=line["id"], amount="4", unit="fl oz")])
    response = owner.post(OWNER, json=payload)
    assert response.status_code == 200, response.json
    assert owner.post(OWNER, json=payload).status_code == 410
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        items = pantry_service.load_pantry_inventory()["items"]
        assert len(items) == before+1 and items[-1]["ingredient_name"].lower() == "lime juice"
    history = "/api/edit-history?area=pantry"
    edit = owner.get(history).json["undo"][0]
    undo = owner.post(history, json=dict(direction="undo", id=edit["id"], record=""))
    assert undo.status_code == 200, undo.json
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert len(pantry_service.load_pantry_inventory()["items"]) == before


def test_scan_rules(family):
    import json
    owner, dad = family
    t = create(family)
    row = t["rows"][0]
    target = dict(row=row["id"], name=row["name"])
    blob = BytesIO()
    Image.new("RGB", (128, 128), "gray").save(blob, format="JPEG")
    response = dad.post(GUEST, data=dict(photo=(BytesIO(blob.getvalue()), "sample.jpg"), data=json.dumps(
        dict(target, action="scan", ingredients="Water, citric acid", complete=True))))
    assert response.status_code == 200, response.json
    result = response.json["trip"]["scans"][0]
    assert result["status"] == "conflict"
    path = GUEST+"/photo/"+result["photos"][0]
    assert owner.get(path+"?id="+t["id"]).mimetype == "image/jpeg"
    assert dad.post(GUEST, json=dict(target, action="check", value=True)).status_code == 400
    retry = dad.post(GUEST, json=dict(target, action="scan", ingredients="organic vinegar", complete=True))
    assert retry.json["trip"]["scans"][0]["status"] == "match", retry.json
    assert dad.post(GUEST, json=dict(target, action="check", value=True)).status_code == 200
    conflict = dad.post(GUEST, json=dict(target, action="scan", ingredients="citric acid", complete=True))
    assert not conflict.json["trip"]["rows"][0]["checked"]
    assert dad.post(GUEST, json=dict(target, action="scan", ai=True)).status_code == 403
    owner.post(OWNER, json=dict(action="revoke", id=t["id"]))
    assert dad.get(path).status_code == 410


def test_handoff_browser(family, rules_app, monkeypatch):
    import os
    from pathlib import Path
    from test_ingredient_image_lightbox import run_browser
    from PushShoppingList.services import shopping_workspace
    from PushShoppingList.routes import handoff_routes
    monkeypatch.setenv("SHOPPING_APP_SHOPPER_BASE_URL", "https://pantry.example")
    monkeypatch.setattr(handoff_routes.sms_service, "password_reset_sms_configured", lambda: False)
    fake_vision(monkeypatch, "complete")
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        shopping_list_service.save_items([])
        state = shopping_workspace.workspace()
        additions = [dict(name="Red wine vinegar", amount="12", unit="tbsp", section="Oils & Vinegars")]
        additions.extend(dict(name=name, amount="2", unit="each", section="Produce")
                         for name in ["Lemons", "Onions", "Limes", "Garlic", "Tomatoes", "Carrots", "Basil"])
        shopping_workspace.workspace(dict(action="edit", list="current", revision=state["revision"],
                                          additions=additions, freehand=True))
    cookie = family[0].get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    result = run_browser(rules_app, Path("tests/browser/shopping_handoff.cjs").read_text(encoding="utf8"), {
        "cookie": dict(name=cookie.key, value=cookie.value, domain="127.0.0.1", path="/"),
        "shots": os.environ.get("HANDOFF_SHOTS"),
        "mockVision": True,
    }, timeout=300)
    assert result["visits"][-1] == "owner-review"
    assert not result["errors"], result["errors"]


def fake_vision(monkeypatch, quality):
    """Exercise the real label reader, replacing only the provider and usage billing."""
    import json
    from types import SimpleNamespace
    from PushShoppingList.services import (food_label_scanner, food_question_jobs, recipe_extract_service,
                                         storage_service)
    calls = []

    def completion(client, body, **kwargs):
        content = body["messages"][-1]["content"]
        photos = [entry["image_url"]["url"] for entry in content if entry["type"] == "image_url"]
        assert all(s.startswith("data:image/jpeg;base64,") for s in photos)
        calls.append((storage_service.active_user_id(), len(photos)))
        label = dict.fromkeys(food_label_scanner.PRODUCT_FIELDS, "")
        label.update(quality=quality, guidance="", name="Red wine vinegar",
                     panels=[dict(text="Organic vinegar", english="")],
                     findings=[dict(kind="ingredient", value="Organic vinegar", quote="Organic vinegar",
                                    photo=1, parent="")])
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(label)))])

    monkeypatch.setattr(food_question_jobs, "throttled_chat_completion", completion)
    monkeypatch.setattr(food_question_jobs, "record_openai_usage", lambda *a, **kw: None)
    monkeypatch.setattr(recipe_extract_service, "get_openai_client", lambda: None)
    return calls


def test_ai_uses_only_trip_owner_and_consent(family, rules_app, monkeypatch):
    import json
    owner, dad = family
    t = create(family, ai=True)
    row = t["rows"][0]
    calls = fake_vision(monkeypatch, "partial")
    blob = BytesIO()
    Image.new("RGB", (128, 128), "gray").save(blob, format="JPEG")
    def scan(consent):
        return dad.post(GUEST, data=dict(photo=(BytesIO(blob.getvalue()), "label.jpg"), data=json.dumps(
            dict(action="scan", ai=True, consent=consent, row=row["id"], name=row["name"]))))
    assert scan(False).status_code == 403
    assert not calls
    reply = scan(True)
    assert reply.json["trip"]["scans"][0]["status"] == "review", reply.json
    assert calls == [("user-a", 1)]
    assert dad.get(OWNER).status_code in (401, 403)
    other = rules_app.test_client()
    assert other.get(GUEST+"/photo/"+reply.json["trip"]["scans"][0]["photos"][0]).status_code == 410


def test_saved_shopping_list_is_scoped(family, rules_app):
    from PushShoppingList.services import meal_plan_shopping_service as plans
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        source = dict(id="one", recipe_name="Test", recipe_url="https://example.com/dinner",
                      servings=2, items=[dict(id="v", name="Spinach", quantity="2 oz")])
        plans._save(dict(lists=[dict(id="dinner", name="Dinner", contributions=[source], checked={})]))
    owner, dad = family
    trip = create(family, "dinner")
    assert [r["name"].lower() for r in trip["rows"]] == ["spinach"]
    assert trip["title"] == "Dinner"
    assert "example.com" not in dad.get(GUEST).get_data(as_text=True)
    assert dad.post(GUEST, json=dict(action="check", row="12", value=True)).status_code == 400


def test_text_transport(family, monkeypatch):
    from types import SimpleNamespace
    from PushShoppingList.routes import handoff_routes
    monkeypatch.setenv("SHOPPING_APP_SHOPPER_BASE_URL", "https://pantry.example")
    monkeypatch.setattr(handoff_routes.sms_service, "password_reset_sms_configured", lambda: True)
    sent = []
    def send(url, data, **kwargs):
        sent.append(data)
        return SimpleNamespace(raise_for_status=lambda: None)
    monkeypatch.setattr(handoff_routes.requests, "post", send)
    owner, dad = family
    trip = create(family)
    payload = dict(action="sms", id=trip["id"], phone="202-555-0146")
    assert owner.post(OWNER, json=payload).status_code == 200
    assert owner.post(OWNER, json=payload).status_code == 429
    assert len(sent) == 1 and sent[0]["To"] == "+12025550146"
    assert "https://pantry.example/shop-trip#" in sent[0]["Body"]
