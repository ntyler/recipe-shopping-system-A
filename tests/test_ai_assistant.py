"""Assistant integration tests with isolated accounts, real saved recipes and shopping storage."""
import base64
from datetime import date, timedelta
from io import BytesIO
import json
import os
from pathlib import Path

from flask import session
from PIL import Image
import pytest

from PushShoppingList.services import assistant_service as ai, feedback_service as tickets
from test_recipe_library_servings import library, recipe_client, reviewed, rules_app, URL
from test_rules_editor import data_dir
from test_ingredient_image_lightbox import run_browser


BASE = "/api/assistant"
HEADERS = {"X-Viewer-User-Id": "user-a", "X-CSRF-Token": "assistant-test"}


@pytest.fixture
def chat(library, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    with library.session_transaction() as state:
        state["admin_csrf"] = HEADERS["X-CSRF-Token"]
    (data_dir(tmp_path) / "food_rules.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(tickets, "FEEDBACK_FILE", tmp_path / "feedback.json")
    monkeypatch.setattr(ai.usage, "openai_usage_dashboard_for_user", lambda user: {})
    calls = []
    def generate(uid, facts, history, text, photo):
        calls.append(dict(uid=uid, facts=facts, history=history, text=text, photo=photo))
        if text == "Suggest a recipe":
            return dict(answer="Try papas.", page="recipes")
        if text == "Plan dinners and shop":
            action = dict(type="plan", shop=True, meals=[
                dict(recipe=row["id"], date=(date.today()+timedelta(days=i)).isoformat(), slot="dinner", servings=4)
                for i, row in enumerate(facts["recipes"][:2])])
        elif text == "Open a support ticket":
            action = dict(type="ticket", subject="Report", description="The import failed.")
        elif text == "Add apples":
            action = dict(type="pantry", items=[dict(name="apples", quantity=2)])
        elif text == "Favorite this":
            action = dict(type="favorite", recipe=next(r["id"] for r in facts["recipes"] if r["selected"]))
        elif text == "Add missing":
            action = dict(type="ingredients", recipe=facts["recipes"][0]["id"])
        elif text == "Make a purchase":
            action = dict(type="purchase", url="https://example.org")
        else:
            action = dict(type="add_list", items=["carrots"])
        return dict(answer="Preview", action=action)
    monkeypatch.setattr(ai, "generate", generate)
    return library, calls


def read(client, chat=None):
    response = client.get(BASE, headers=HEADERS, query_string={} if chat is None else {"chat": chat})
    assert response.status_code == 200, response.data
    return response.json


def send(client, text, chat="", **fields):
    response = client.post(BASE+"/message", headers=HEADERS,
        data=dict(profile=read(client)["revision"], chat=chat, question=text, **fields))
    assert response.status_code == 200, response.data
    return read(client, response.json["chat"])


def decide(client, turn, decision="confirm", **fields):
    if decision == "confirm" and turn["page"] == "pantry_trash":
        fields.setdefault("selected", list(range(len(turn["preview"]["lines"]))))
    return client.post(BASE+"/decision", headers=HEADERS, json=dict(id=turn["id"], decision=decision, **fields))


def test_drafts_are_private_versioned_and_scoped_to_chat_and_profile(chat, monkeypatch):
    client, calls = chat
    url = BASE + "/draft"
    initial = read(client)
    assert initial["draft"] == {"text": "", "version": 0}
    data = dict(chat="", profile=initial["revision"], version=0, text="  Soup\nwith rice 🥣 ")
    assert client.post(url, json=data).status_code == 403
    for invalid in ({"chat": 1}, {"text": None}, {"text": "a"*3001}, {"version": True}, {"version": -1}):
        assert client.post(url, headers=HEADERS, json={**data, **invalid}).status_code == 400
    assert client.post(url, headers=HEADERS, json={**data, "chat": "missing"}).status_code == 404
    first = client.post(url, headers=HEADERS, json=data)
    assert first.status_code == 200 and "no-store" in first.headers["Cache-Control"]
    assert first.json["draft"] == dict(text=data["text"], version=1)
    assert read(client)["draft"] == first.json["draft"]
    assert "Soup" not in json.dumps(client.get("/account/preferences").json)
    assert not read(client)["turns"] and not calls
    assert client.post(url, headers=HEADERS, json=data).json == first.json
    stale = client.post(url, headers=HEADERS, json={**data, "text": "Elsewhere"})
    assert stale.status_code == 409 and stale.json["draft"] == first.json["draft"]
    existing = send(client, "Take me to my pantry")
    assert existing["draft"]["text"] == ""
    row = dict(data, chat=existing["chat"], text="Second draft")
    assert client.post(url, headers=HEADERS, json=row).status_code == 200
    assert read(client, row["chat"])["draft"]["text"] == row["text"]
    assert read(client, "")["draft"]["text"] == data["text"]
    assert client.post(BASE+"/forget", headers=HEADERS, json=dict(chat=row["chat"],confirm=True)).json["ok"]
    assert client.post(url, headers=HEADERS, json=row).status_code == 404
    from PushShoppingList.services import assistant_workspace
    with monkeypatch.context() as scoped:
        scoped.setattr(assistant_workspace, "profile", lambda: ("Family", "other"))
        assert client.post(url, headers=HEADERS, json=data).status_code == 409
        assert read(client, "")["draft"]["text"] == ""
    with client.session_transaction() as session:
        session["user_id"] = "user-b"
    assert client.get(url, headers=HEADERS, query_string=dict(chat="", profile=initial["revision"])).status_code == 403
    other = client.get(BASE, headers={**HEADERS,"X-Viewer-User-Id":"user-b"})
    assert other.json["draft"]["text"] == ""


def test_draft_clear_send_and_concurrent_edit(chat, monkeypatch):
    client, calls = chat
    url = BASE + "/draft"
    scope = dict(profile=read(client)["revision"], chat="")
    def save(text, version):
        return client.post(url, headers=HEADERS, json=dict(scope, text=text, version=version))
    def post(text, version):
        return client.post(BASE+"/message", headers=HEADERS, data=dict(scope, question=text, draft_version=version))
    assert save("Delete me", 0).status_code == 200
    assert save("", 1).json["draft"] == dict(text="", version=2)
    assert save("Late edit", 0).status_code == 409
    assert save("Suggest\na recipe", 2).status_code == 200
    assert post("Stale", 1).status_code == 409 and not calls
    assert post("Suggest\r\na recipe", 3).status_code == 200
    assert client.get(url, headers=HEADERS, query_string=scope).json["draft"] == dict(text="", version=4)
    assert save("Late edit", 3).status_code == 409
    scope["chat"] = read(client)["chat"]
    assert save("A question", 0).status_code == 200
    def failed(*args):
        raise ValueError("Unavailable")
    monkeypatch.setattr(ai, "respond", failed)
    assert post("A question", 1).status_code == 400
    assert read(client)["draft"]["text"] == "A question"
    def typing_on_phone(*args):
        assert save("Next question", 1).status_code == 200
        return dict(answer="Done.")
    monkeypatch.setattr(ai, "respond", typing_on_phone)
    assert post("A question", 1).status_code == 200
    assert read(client)["draft"] == dict(text="Next question", version=2)


def draft_image(color="red"):
    image = BytesIO()
    photo = Image.new("RGB", (1600, 800), color)
    exif = Image.Exif()
    exif[270] = "Private description"
    photo.save(image, "JPEG", exif=exif)
    image.seek(0)
    return image, "photos/meal.jpg"


def test_photo_draft_sync_and_send(chat, monkeypatch):
    client, calls = chat
    scope = dict(profile=read(client)["revision"], chat="")
    url = BASE+"/draft"
    upload = client.post(url, headers=HEADERS, data=dict(scope, version=0, text="", photo=draft_image()))
    assert upload.status_code == 200
    saved = upload.json["draft"]
    assert saved["version"] == 1 and saved["photo"]["name"] == "meal.jpg"
    assert not calls and "base64" not in json.dumps(saved)
    phone = client.application.test_client()
    with phone.session_transaction() as session:
        session.update(user_id="user-a", admin_csrf="phone")
    headers = {**HEADERS, "X-CSRF-Token": "phone"}
    assert phone.get(BASE, headers=headers).json["draft"] == saved
    args = dict(scope, id=saved["photo"]["id"])
    preview = phone.get(url+"/photo", query_string=args, headers=headers)
    assert preview.mimetype == "image/jpeg" and "no-store" in preview.headers["Cache-Control"]
    with Image.open(BytesIO(preview.data)) as photo:
        assert photo.size == (1280, 640) and not photo.getexif()
    assert phone.get(url+"/photo", query_string=args).status_code == 403
    assert phone.get(url+"/photo", query_string=dict(args, chat="other"), headers=headers).status_code == 404
    with monkeypatch.context() as scoped:
        from PushShoppingList.services import assistant_workspace
        scoped.setattr(assistant_workspace, "profile", lambda: ("Family", "other"))
        assert phone.get(url+"/photo", query_string=args, headers=headers).status_code == 409
    with client.session_transaction() as session:
        session["user_id"] = "user-b"
    assert client.get(url+"/photo", query_string=args,
                      headers={**HEADERS,"X-Viewer-User-Id":"user-b"}).status_code == 404
    assert phone.post(BASE+"/message", headers=headers, data=dict(scope, draft_version=1)).status_code == 409
    assert not calls
    sent = phone.post(BASE+"/message", headers=headers,
                      data=dict(scope, draft_version=1, photo_id=args["id"], question=""))
    assert sent.status_code == 200
    assert base64.b64decode(calls[0]["photo"].split(",")[1]) == preview.data
    assert phone.get(url+"/photo", query_string=args, headers=headers).status_code == 404
    assert phone.get(url, query_string=scope, headers=headers).json["draft"] == dict(text="",version=2)
    history = phone.get(BASE, headers=headers).json
    assert history["turns"][0]["photo"] and "base64" not in json.dumps(history)


def test_draft_photo_replacement_removal_and_chat_deletion(chat, monkeypatch):
    client, calls = chat
    existing = send(client, "Take me to my pantry")
    scope = dict(profile=existing["revision"], chat=existing["chat"])
    url = BASE+"/draft"
    def attach(version, photo):
        return client.post(url, headers=HEADERS, data=dict(scope, version=version, text="meal", photo=photo))
    def preview(photo_id):
        return client.get(url+"/photo", query_string=dict(scope, id=photo_id), headers=HEADERS)
    first = attach(0, draft_image()).json["draft"]["photo"]
    assert attach(1, (BytesIO(b"not a photo"), "oops.png")).status_code == 400
    assert attach(0, draft_image()).status_code == 409
    assert read(client)["draft"]["photo"] == first
    caption = client.post(url, headers=HEADERS, json=dict(scope, version=1, text="new caption"))
    assert caption.json["draft"]["photo"] == first
    second = attach(2, draft_image("blue")).json["draft"]["photo"]
    assert preview(first["id"]).status_code == 404 and preview(second["id"]).status_code == 200
    stale = client.post(BASE+"/message", headers=HEADERS,
                        data=dict(scope, draft_version=3, photo_id=first["id"], question="meal"))
    assert stale.status_code == 409 and not calls
    removed = client.post(url, headers=HEADERS, json=dict(scope, version=3, text="meal", remove_photo=True))
    assert removed.json["draft"] == dict(text="meal", version=4)
    assert preview(second["id"]).status_code == 404
    third = attach(4, draft_image()).json["draft"]["photo"]
    def replace_while_sending(*args):
        assert attach(5, draft_image("green")).status_code == 200
        return dict(answer="Done.")
    monkeypatch.setattr(ai, "respond", replace_while_sending)
    assert client.post(BASE+"/message", headers=HEADERS,
                       data=dict(scope, draft_version=5, photo_id=third["id"], question="meal")).status_code == 200
    newer = read(client)["draft"]["photo"]["id"]
    assert newer != third["id"] and preview(newer).status_code == 200
    assert client.post(BASE+"/forget", headers=HEADERS, json=dict(chat=scope["chat"], confirm=True)).json["ok"]
    assert preview(newer).status_code == 404


def test_isolation_and_navigation(chat):
    client, calls = chat
    assert client.get(BASE).status_code in (401,403)
    assert client.post(BASE+"/message", headers={**HEADERS,"X-Viewer-User-Id":"user-b"}).status_code == 403
    first = send(client, "Take me to my pantry")
    assert first["turns"][0]["page"] == "pantry" and not calls
    second = send(client, "Suggest a recipe", first["chat"], recipe=URL)
    assert calls[0]["history"][0]["question"] == "Take me to my pantry"
    assert "42 Market" not in json.dumps(calls) and "example.com" not in json.dumps(calls)
    assert any(row["selected"] for row in calls[0]["facts"]["recipes"])
    assert second["turns"][-1]["answer"] == "Try papas."
    assert read(client)["chats"][0]["title"] == "Take me to my pantry"
    with client.session_transaction() as state:
        state["user_id"] = "user-b"
    other = client.get(BASE, headers={**HEADERS,"X-Viewer-User-Id":"user-b"}, query_string=dict(chat=first["chat"]))
    assert other.json["turns"] == []


def seed_pantry(client, today, items):
    client.set_cookie("ai_pantry_local_date", today.isoformat())
    with client.application.test_request_context("/"):
        session["user_id"] = "user-a"
        ai.workspace.pantry.save_pantry_inventory({"items": [
            dict({"id": str(i), "quantity": 1, "storage_location": "fridge"}, **item)
            for i, item in enumerate(items)
        ]})
    return client.get("/sections/pantry?view=items").get_json()["items"]


def test_expired_and_disposal_questions_use_the_dashboard(chat, monkeypatch):
    client, calls = chat
    today = date(2026, 12, 31)
    items = [dict(ingredient_name=f"Batch {i:02}", expiration_date="2026-12-12") for i in range(13)]
    items += [dict(ingredient_name="Pizza", status="frozen", frozen_date="2026-11-30",
                   expiration_date="2026-12-01", storage_location="freezer"),
              dict(ingredient_name="Beans", expiration_date="2027-06-28")]
    cards = seed_pantry(client, today, items)
    assert sum(row["lifecycle_status"]["urgency"] == "expired" for row in cards) == 13
    assert read(client)["pantry_counts"] == {"expired":13, "use_soon":0}
    monkeypatch.delenv("OPENAI_API_KEY")
    first = send(client, "which items in my pantry are expired")
    followup = send(client, "what will I have to throw out this week?", first["chat"])
    assert first["turns"][-1]["page"] == "pantry_expired"
    assert followup["turns"][-1]["page"] == "pantry"
    for state in (first, followup):
        turn = state["turns"][-1]
        assert turn["state"] == "answered"
        assert "Expired · 13 items" in turn["answer"]
        assert all(row["ingredient_name"] in turn["answer"] for row in items[:13])
        assert "Pizza" not in turn["answer"] and "Beans" not in turn["answer"]
    assert "2027-01-03" in followup["turns"][-1]["answer"]
    assert "Use Soon · 0 items" in send(client, "What is expiring soon?")["turns"][0]["answer"]
    seed_pantry(client, today, [])
    refreshed = send(client, "which items in my pantry are expired", first["chat"])
    assert "Expired · 0 items" in refreshed["turns"][-1]["answer"]
    assert not calls


def test_pantry_tab_requests_and_followups(chat, monkeypatch):
    client, calls = chat
    monkeypatch.delenv("OPENAI_API_KEY")
    profile = read(client)["revision"]
    conversation = ""

    def ask(text, page, navigate=True):
        nonlocal conversation
        response = client.post(BASE+"/message", headers=HEADERS,
            data=dict(profile=profile, chat=conversation, question=text))
        assert response.status_code == 200, response.data
        assert response.json["navigate"] == (page if navigate else ""), text
        conversation = response.json["chat"]
        turn = read(client, conversation)["turns"][-1]
        assert turn["state"] == "answered" and turn["page"] == page, text

    ask("Show me my expired items", "pantry_expired")
    ask("Please open the Use Soon tab in my Pantry", "pantry_soon")
    ask("Take me to Expired", "pantry_expired")
    ask("Can I see what's expiring soon?", "pantry_soon")
    ask("Which pantry items have expired?", "pantry_expired", False)
    ask("Show me those items", "pantry_expired")
    ask("What's expiring soon?", "pantry_soon", False)
    ask("Open that tab", "pantry_soon")
    ask("Show me how many items have expired", "pantry_expired", False)
    ask("Show me items expiring tomorrow", "pantry", False)
    ask("Show me expired and expiring soon", "pantry", False)
    assert not calls


def test_assistant_use_soon_matches_lifecycle_and_local_day(chat):
    client, calls = chat
    today = date(2026, 5, 4)
    cards = seed_pantry(client, today, [
        dict(ingredient_name="Milk", expiration_date="2026-05-04"),
        dict(ingredient_name="Eggs", expiration_date="2026-05-07"),
        dict(ingredient_name="Bread", expiration_date="2026-05-08"),
        dict(ingredient_name="Pasta", expiration_date="2026-05-11"),
        dict(ingredient_name="Peas", freeze_by_date="2026-05-05", expiration_date="2026-05-15"),
        dict(ingredient_name="Fish", freeze_by_date="2026-05-03"),
        dict(ingredient_name="Soup", freeze_by_date="2026-05-03", expiration_date="2026-05-02"),
        dict(ingredient_name="Steak", status="frozen", frozen_date="2026-05-03",
             expiration_date="2026-05-01", storage_location="freezer"),
        dict(ingredient_name="Salt"),
        dict(ingredient_name="Used", status="used", expiration_date="2026-05-02"),
    ])
    urgent = [row for row in cards if row["lifecycle_status"]["urgency"] in ("soon","urgent")]
    assert {row["ingredient_name"] for row in urgent} == {"Milk","Eggs","Fish","Steak","Peas"}
    info = read(client)
    assert info["pantry_counts"] == {"expired":1, "use_soon":5}
    assert {row["name"] for row in info["expiring"]} <= {row["ingredient_name"] for row in urgent}
    result = send(client, "Which items should I use soon?")["turns"][0]["answer"]
    assert all(row["ingredient_name"] in result for row in urgent)
    assert "Soup" not in result and "Bread" not in result and "Frozen after" in result
    expired = send(client, "Show me my expired items")["turns"][0]["answer"]
    assert "Soup" in expired and "Fish" not in expired and "Steak" not in expired
    query = send(client, "What expires this week?")
    this_week = query["turns"][0]["answer"]
    assert "Bread" in this_week and "Pasta" not in this_week and "Soup" not in this_week
    assert "Peas — Freeze by 2026-05-05" in this_week
    tomorrow = send(client, "What about tomorrow?", query["chat"])["turns"][-1]["answer"]
    assert "Peas" in tomorrow and "Milk" not in tomorrow and "Eggs" not in tomorrow
    assert "Milk — Use by 2026-05-04 (today)" in send(client, "What expires today?")["turns"][0]["answer"]
    assert "Pasta" in send(client, "What expires next week?")["turns"][0]["answer"]
    assert not calls
    send(client, "Suggest a recipe")
    facts = calls[0]["facts"]
    assert facts["pantry_counts"] == info["pantry_counts"]
    assert {row["ingredient_name"]:row["lifecycle_status"]["urgency"] for row in facts["pantry"]} == {
        row["ingredient_name"]:row["lifecycle_status"]["urgency"] for row in cards}


def test_assistant_expiration_totals_include_unsampled_items(chat):
    client, calls = chat
    seed_pantry(client, date(2026, 5, 4), [
        dict(ingredient_name=f"Item {i}", expiration_date="2026-05-03" if i < 100 else "2026-05-05")
        for i in range(115)])
    answer = send(client, "What's expired or expiring soon?")["turns"][0]["answer"]
    assert "Expired · 100 items" in answer and "Use Soon · 15 items" in answer
    assert "Item 114" in answer and "first 30" in answer
    assert not calls
    send(client, "What can I cook with items expiring soon?")
    assert calls[0]["facts"]["pantry_counts"] == {"expired":100, "use_soon":15}


@pytest.mark.parametrize("text,area", [("Plan dinners and shop","planner"), ("Add apples","pantry"),
                                       ("Add milk to my shopping list","shopping"), ("Favorite this","favorites"),
                                       ("Add missing","shopping")])
def test_review_confirm_and_undo(chat, text, area):
    client, _ = chat
    turn = send(client, text, recipe=URL)["turns"][0]
    assert turn["state"] == "pending", turn
    if area == "planner":
        assert len(turn["preview"]["lines"]) >= 4
        assert not client.get("/api/meal-plan", query_string=dict(recipe_url=URL)).json["meals"]
    response = decide(client, turn)
    saved = read(client)["turns"][0]
    assert response.json["applied"] and saved["state"] == "applied", saved
    assert decide(client, turn).status_code == 409
    if area == "planner":
        assert client.get("/api/meal-plan", query_string=dict(recipe_url=URL)).json["meals"]
    workspace, record, key = saved["receipt"]
    assert workspace == area
    undo = client.post("/api/edit-history?area="+area, headers=HEADERS, json=dict(direction="undo",record=record,id=key))
    assert undo.status_code == 200, undo.data
    if area == "planner":
        assert not client.get("/api/meal-plan", query_string=dict(recipe_url=URL)).json["meals"]


def test_pending_cancel_stale_and_opt_in(chat):
    client, _ = chat
    first = send(client, "Add carrots to my shopping list")["turns"][0]
    second = send(client, "Add apples to my shopping list")["turns"][0]
    assert decide(client, first, "cancel").status_code == 200
    assert decide(client, first).status_code == 409
    quick = send(client, "Add milk to my shopping list", routine="yes")["turns"][0]
    assert quick["state"] == "applied"
    assert not decide(client, second).json["applied"]
    assert send(client, "Please add carrots", routine="yes")["turns"][0]["state"] == "pending"
    assert send(client, "Make a purchase")["turns"][0]["state"] == "answered"


def test_image_and_ticket(chat):
    client, calls = chat
    photo = BytesIO()
    Image.new("RGB", (8,8)).save(photo, "PNG")
    photo.seek(0)
    state = send(client, "Suggest a recipe", photo=(photo, "meal.png"))
    assert calls[0]["photo"].startswith("data:image/jpeg;base64,") and "base64" not in json.dumps(state)
    turn = send(client, "Open a support ticket", state["chat"])["turns"][-1]
    assert not tickets.FEEDBACK_FILE.exists()
    assert decide(client, turn).json["applied"]
    record = tickets.load_feedback_payload()["feedback"][0]
    assert record["description"] == "The import failed." and record["agent"]["reason"] == "requested"
    assert client.post(BASE+"/forget", headers=HEADERS, json=dict(chat=state["chat"],confirm=True)).json["ok"]
    assert not read(client)["chats"]


@pytest.mark.parametrize("scenario", ["main", "trash", "keeps"])
def test_assistant_browser(chat, firebase_web_config_stub, scenario):
    client, calls = chat
    seed_pantry(client, date.today(), [
        dict(ingredient_name="Test batch " + str(i),
             expiration_date=(date.today() + timedelta(days=10 if i >= 13 else -5)).isoformat())
        for i in range(15)
    ])
    cookie = client.get_cookie(client.application.config["SESSION_COOKIE_NAME"])
    phone = client.application.test_client()
    with phone.session_transaction() as session:
        session["user_id"] = "user-a"
        session["admin_csrf"] = "phone-assistant-test"
    phone_cookie = phone.get_cookie(client.application.config["SESSION_COOKIE_NAME"])
    other = client.application.test_client()
    with other.session_transaction() as session:
        session["user_id"] = "user-b"
    other_cookie = other.get_cookie(client.application.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "ai_assistant.cjs"
    result = run_browser(client.application, f"require({json.dumps(str(script.resolve()))})", {
        "cookie": dict(name=cookie.key, value=cookie.value),
        "phoneCookie": dict(name=phone_cookie.key, value=phone_cookie.value),
        "otherCookie": dict(name=other_cookie.key, value=other_cookie.value),
        "screens": os.getenv("ASSISTANT_QA"),
        "scenario": scenario,
    }, timeout=300)
    assert result["errors"] == [], result["errors"][:3]
    if scenario in {"trash", "keeps"}:
        assert not calls
    else:
        assert any(call["text"] == "Plan dinners and shop" for call in calls)


def test_family_plan_uses_saved_recipes_with_pantry_coverage(chat):
    client, calls = chat
    text = ("Plan five dinners for my family of four, use ingredients I already own, "
            "follow our food rules, and build a shopping list for everything else.")
    turn = send(client, text)["turns"][0]
    assert turn["state"] == "pending", turn
    assert not calls
    preview = turn["preview"]
    assert "current list" in preview["title"] and len(preview["lines"]) > 5
    assert all("(4 servings)" in row for row in preview["lines"][:5])
    assert decide(client, turn).json["applied"]


def test_no_partial_schedule():
    text = "Plan 5 dinners and build my shopping list"
    assert not ai.complete_plan(dict(type="add_list",items=["rice"]), text)
    assert not ai.complete_plan(dict(type="plan",shop=True,meals=[{}]), text)
    assert ai.complete_plan(dict(type="plan",shop=True,meals=[{}]*5), text)


def test_prior_preview_expires_and_changed_profile_blocks_write(chat, monkeypatch):
    client, _ = chat
    first = send(client, "Add apples")
    next_chat = send(client, "Suggest a recipe", first["chat"])
    assert next_chat["turns"][0]["state"] == "expired"
    assert decide(client, first["turns"][0]).status_code == 409
    pending = send(client, "Add apples")["turns"][-1]
    monkeypatch.setattr(ai.workspace, "profile", lambda: ("Different profile", "other"))
    assert decide(client, pending).status_code == 409
    assert read(client)["chats"] == []


def test_food_rule_blocker_and_direct_shortcuts(chat,tmp_path):
    client, calls = chat
    (data_dir(tmp_path)/"food_rules.json").write_text(json.dumps({
        "avoid":[{"label":"No milk","terms":["milk"]}]}),encoding="utf-8")
    state = send(client, "Add milk to my shopping list", routine="yes")
    turn = state["turns"][0]
    assert turn["state"] == "answered" and "food rules" in turn["answer"]
    assert not calls
    assert ai.direct("Take me to my food rules")["page"] == "rules"
    assert ai.direct("Add milk and flour to my shopping list") is None


def test_pantry_adjustment_and_recoverable_removal(chat, monkeypatch):
    client, _ = chat
    assert decide(client, send(client,"Add apples")["turns"][0]).json["applied"]
    def propose(uid, facts, history, text, photo):
        lot = facts["pantry"][0]
        return dict(answer="Review", action=dict(type=text,item=lot["id"],quantity=4))
    monkeypatch.setattr(ai,"generate",propose)
    adjustment = send(client,"adjust_pantry")["turns"][0]
    assert decide(client, adjustment).json["applied"]
    removal = send(client,"remove_pantry")["turns"][0]
    assert "4" in removal["preview"]["lines"][0] and removal["preview"]["confirm"] == "Move to Trash"
    assert decide(client, removal).json["applied"]
    area, record, uid = read(client)["turns"][0]["receipt"]
    assert client.post("/api/edit-history?area="+area, headers=HEADERS,
                       json=dict(direction="undo", record=record, id=uid)).status_code == 200


def test_trash_expired_requires_review_and_supports_undo(chat, monkeypatch):
    client, calls = chat
    monkeypatch.delenv("OPENAI_API_KEY")
    today = date(2026, 5, 4)
    seed_pantry(client, today, [
        dict(ingredient_name="Milk", quantity=2, unit="L", expiration_date="2026-05-02"),
        dict(ingredient_name="Eggs", expiration_date="2026-04-29"),
        dict(ingredient_name="Milk", expiration_date="2026-05-04"),
        dict(ingredient_name="Peas", freeze_by_date="2026-05-03"),
        dict(ingredient_name="Bread", expiration_date="2026-05-06"),
        dict(ingredient_name="Pizza", status="frozen", frozen_date="2026-05-03", expiration_date="2026-05-01"),
        dict(ingredient_name="Used", status="used", expiration_date="2026-05-01"),
        dict(ingredient_name="Rice"),
    ])
    def pantry():
        return client.get("/sections/pantry?view=items").get_json()

    before = pantry()
    state = send(client, "Can you move all expired items in my Pantry to the Trash?", routine="yes")
    turn = state["turns"][-1]
    assert turn["state"] == "pending" and turn["preview"]["confirm"] == "Move to Trash"
    assert "2 expired items" in turn["preview"]["title"]
    assert len(turn["preview"]["lines"]) == 2
    assert "Milk · 2 L · Fridge · Use by 2026-05-02" in turn["preview"]["lines"][1]
    assert str(before["retention_days"]) in turn["preview"]["notice"]
    assert pantry()["revision"] == before["revision"]
    assert decide(client, turn, "cancel").json["ok"]
    assert decide(client, turn).status_code == 409
    assert pantry()["revision"] == before["revision"]

    report = send(client, "Which items in my pantry are expired?", state["chat"])
    turn = send(client, "Move them all to Trash", report["chat"])["turns"][-1]
    assert turn["state"] == "pending" and decide(client, turn).json["applied"]
    assert decide(client, turn).status_code == 409
    after = pantry()
    assert {row["id"] for row in after["items"]} == {str(i) for i in range(2, 8)}
    assert {row["ingredient_name"] for row in after["trash"]} == {"Milk", "Eggs"}
    assert all(row["kind"] == "correction" for row in after["trash"])
    saved = read(client, state["chat"])["turns"][-1]
    assert saved["state"] == "applied" and saved["page"] == "pantry_trash"
    area, record, uid = saved["receipt"]
    assert client.post("/api/edit-history?area="+area, headers=HEADERS,
                       json=dict(direction="undo", record=record, id=uid)).status_code == 200
    assert len(pantry()["items"]) == 8 and not pantry()["trash"]
    assert not calls


def test_trash_expired_moves_only_checked_batches_and_records_selection(chat):
    client, calls = chat
    seed_pantry(client, date(2026, 5, 4), [
        dict(ingredient_name="Milk", quantity=2, expiration_date="2026-04-30"),
        dict(ingredient_name="Milk", quantity=3, expiration_date="2026-04-30"),
        dict(ingredient_name="Eggs", expiration_date="2026-05-03"),
        dict(ingredient_name="Bread", expiration_date="2026-05-05"),
    ])
    state = send(client, "Move all expired items to Trash")
    turn = state["turns"][-1]
    assert len(turn["preview"]["lines"]) == 3
    assert decide(client, turn, selected=[1]).json["applied"]
    data = client.get("/sections/pantry?view=items").get_json()
    assert {item["id"] for item in data["items"]} == {"0", "2", "3"}
    assert [(row["ingredient_name"], row["quantity"]) for row in data["trash"]] == [("Milk",3)]
    saved = read(client, state["chat"])["turns"][-1]
    assert saved["preview"]["lines"] == [turn["preview"]["lines"][1]]
    assert saved["preview"]["title"] == "Move 1 expired item to Trash"
    assert saved["outcome"] == "Moved 1 expired item to Pantry Trash."
    assert decide(client, turn, selected=[0,2]).status_code == 409
    area, record, uid = saved["receipt"]
    assert client.post("/api/edit-history?area="+area, headers=HEADERS,
                       json=dict(direction="undo", record=record, id=uid)).status_code == 200
    restored = client.get("/sections/pantry?view=items").get_json()
    assert {item["id"] for item in restored["items"]} == {"0", "1", "2", "3"}
    assert not restored["trash"] and not calls


def test_trash_expired_rejects_invalid_selection_without_consuming_preview(chat):
    client, _ = chat
    seed_pantry(client, date(2026, 5, 4), [
        dict(ingredient_name=name, expiration_date="2026-04-30") for name in ("Milk", "Eggs", "Beans")])
    state = send(client, "Trash all expired items")
    turn = state["turns"][-1]
    assert client.post(BASE+"/decision", headers=HEADERS,
                       json=dict(id=turn["id"], decision="confirm")).status_code == 400
    for bad in [None, [], "all", [0, 0], [-1], [0, 3], [False], [1.0], ["0"], [{}]]:
        assert decide(client, turn, selected=bad).status_code == 400
    assert read(client, state["chat"])["turns"][-1]["state"] == "pending"
    assert not client.get("/sections/pantry?view=items").get_json()["trash"]
    assert decide(client, turn, selected=[2,0]).json["applied"]
    lines = turn["preview"]["lines"]
    assert read(client, state["chat"])["turns"][-1]["preview"]["lines"] == [lines[0], lines[2]]


def test_trash_selection_sync_conflicts_and_confirmation(chat):
    client, calls = chat
    seed_pantry(client, date(2026, 5, 4), [
        dict(ingredient_name=name, expiration_date="2026-04-30") for name in ("Milk", "Eggs", "Bread")])
    state = send(client, "Trash all expired items")
    turn = state["turns"][-1]
    phone = client.application.test_client()
    with phone.session_transaction() as session:
        session["user_id"] = "user-a"
        session["admin_csrf"] = "second-device"
    headers = {**HEADERS, "X-CSRF-Token":"second-device"}
    scope = dict(chat=state["chat"], profile=state["revision"], id=turn["id"])
    url = BASE+"/trash-selection"

    def poll():
        return phone.get(BASE+"/draft", headers=headers, query_string=dict(
            chat=scope["chat"], profile=scope["profile"], review=turn["id"])).json["selection"]

    assert poll() == turn["selection"] == dict(version=0, selected=[0,1,2])
    first = client.post(url, headers=HEADERS, json=dict(scope, version=0, selected=[]))
    assert first.json["selection"] == poll() == dict(version=1, selected=[])
    assert read(client, scope["chat"])["turns"][-1]["selection"] == poll()
    assert decide(client, turn, selected=[], selection_version=1).status_code == 400
    stale = phone.post(url, headers=headers, json=dict(scope, version=0, selected=[0]))
    assert stale.status_code == 409 and stale.json["selection"] == poll()
    saved = phone.post(url, headers=headers, json=dict(scope, version=1, selected=[2,0]))
    assert saved.json["selection"] == poll() == dict(version=2, selected=[0,2])
    assert client.post(url, headers=HEADERS, json=dict(scope, version=1, selected=[0,2])).json == saved.json
    for args in [dict(selected=[0,2], selection_version=0), dict(selected=[1], selection_version=2),
                 dict(selected=[0,1,2]), dict(selected=[0,2], selection_version=True)]:
        rejected = decide(client, turn, **args)
        assert rejected.status_code == 409 and rejected.json["selection"] == poll()
    assert not client.get("/sections/pantry?view=items").get_json()["trash"]
    assert decide(client, turn, selected=[0,2], selection_version=2).json["applied"]
    assert poll() is None
    assert phone.post(url, headers=headers, json=dict(scope, version=2, selected=[1])).status_code == 409
    assert [item["ingredient_name"] for item in client.get("/sections/pantry?view=items").json["items"]] == ["Eggs"]
    assert not calls


def test_trash_selection_is_private_and_expires_with_preview(chat, monkeypatch):
    client, _ = chat
    seed_pantry(client, date(2026, 5, 4), [dict(ingredient_name="Milk", expiration_date="2026-04-30")])
    state = send(client, "Trash all expired items")
    turn = state["turns"][-1]
    url = BASE+"/trash-selection"
    body = dict(chat=state["chat"], profile=state["revision"], id=turn["id"], version=0, selected=[])
    assert client.post(url, json=body).status_code == 403
    for changes in [dict(selected=[-1]), dict(selected=[0,0]), dict(selected=[True]), dict(selected=None),
                    dict(selected=[1]), dict(version=True), dict(version=-1)]:
        assert client.post(url, headers=HEADERS, json={**body, **changes}).status_code == 400
    other = send(client, "Trash all expired items")
    for changes in [dict(chat=other["chat"]), dict(profile="another profile"), dict(id="unknown")]:
        assert client.post(url, headers=HEADERS, json={**body, **changes}).status_code == 409
    assert client.post(url, headers=HEADERS, json=body).status_code == 200
    assert read(client, other["chat"])["turns"][-1]["selection"] == dict(version=0, selected=[0])
    with client.session_transaction() as session:
        session["user_id"] = "user-b"
    other_headers = {**HEADERS, "X-Viewer-User-Id":"user-b"}
    assert client.post(url, headers=other_headers, json=body).status_code == 409
    assert not client.get(BASE, headers=other_headers, query_string={"chat":state["chat"]}).json["turns"]
    with client.session_transaction() as session:
        session["user_id"] = "user-a"
    assert decide(client, turn, "cancel").json["ok"]
    assert client.post(url, headers=HEADERS, json=body).status_code == 409
    assert "selection" not in read(client, state["chat"])["turns"][-1]
    from PushShoppingList.routes import assistant_routes
    monkeypatch.setattr(assistant_routes, "TTL", -1)
    expired = dict(body, chat=other["chat"], id=other["turns"][-1]["id"])
    assert client.post(url, headers=HEADERS, json=expired).status_code == 409
    assert "selection" not in read(client, other["chat"])["turns"][-1]


def save_trash_choices(client, state, selected, headers=HEADERS):
    turn = state["turns"][-1]
    response = client.post(BASE+"/trash-selection", headers=headers, json={
        "id":turn["id"], "chat":state["chat"], "profile":state["revision"],
        "version":turn["selection"]["version"], "selected":selected})
    assert response.status_code == 200, response.data
    return response.json["selection"]


def test_pantry_keeps_sync_with_current_and_future_reviews(chat):
    client, calls = chat
    milk = dict(ingredient_name="Milk", expiration_date="2026-04-30")
    seed_pantry(client, date(2026,5,4), [dict(milk, id="a"), dict(milk, id="b"), dict(milk, id="c")])
    inventory = client.get("/sections/pantry?view=items").json
    url = BASE + "/trash-keeps"
    snapshot = client.get(url, headers=HEADERS).json
    assert snapshot["kept"] == []
    scope = dict(profile=snapshot["profile"], revision=inventory["revision"])

    def toggle(key, keep):
        response = client.post(url, headers=HEADERS, json=dict(scope, id=key, keep=keep))
        assert response.status_code == 200, response.data
        return response.json["kept"]

    assert toggle("b", True) == ["b"]
    assert not read(client)["chats"]
    command = "Trash all expired items"
    state = send(client, command)
    turn = state["turns"][-1]
    assert turn["selection"] == dict(version=1, selected=[0,2], remembered=True)
    save_trash_choices(client, state, [2])
    assert client.get(url, headers=HEADERS).json["kept"] == ["a", "b"]
    assert toggle("c", True) == ["a","b","c"]
    assert toggle("b", False) == ["a","c"]
    assert toggle("b", False) == ["a","c"]  # Retrying the same change is safe.
    poll = client.get(BASE+"/draft", headers=HEADERS, query_string=dict(
        profile=scope["profile"], chat=state["chat"], review=turn["id"])).json["selection"]
    assert poll == dict(version=4, selected=[1])
    assert read(client, state["chat"])["turns"][-1]["selection"] == poll
    assert decide(client, turn, selected=[2], selection_version=2).status_code == 409
    assert client.get("/sections/pantry?view=items").json["revision"] == inventory["revision"]
    assert decide(client, turn, "cancel").json["ok"]
    assert send(client, command)["turns"][-1]["selection"]["selected"] == [1]
    assert not client.get("/sections/pantry?view=items").json["trash"] and not calls


def test_pantry_keeps_reject_stale_or_ineligible_edits_and_scope_to_profile(chat, monkeypatch):
    client, _ = chat
    today = date(2026,5,4)
    milk = dict(id="milk", ingredient_name="Milk", expiration_date="2026-04-30")
    eggs = dict(id="eggs", ingredient_name="Eggs", expiration_date="2026-05-05")
    seed_pantry(client, today, [milk, eggs])
    url = BASE + "/trash-keeps"
    revision = client.get("/sections/pantry?view=items").json["revision"]
    body = dict(profile=read(client)["revision"], revision=revision, id="milk", keep=True)
    assert client.get(url).status_code == 403
    assert client.post(url, json=body).status_code == 403
    for invalid in (dict(id=1), dict(keep="false"), dict(keep=1)):
        assert client.post(url, headers=HEADERS, json={**body, **invalid}).status_code == 400
    for invalid in (dict(id="eggs"), dict(id="unknown"), dict(revision="stale")):
        assert client.post(url, headers=HEADERS, json={**body, **invalid}).status_code == 409
    assert client.get(url, headers=HEADERS).json["kept"] == []
    assert client.post(url, headers=HEADERS, json=body).json["kept"] == ["milk"]
    with monkeypatch.context() as scoped:
        scoped.setattr(ai.workspace, "profile", lambda: ("Family", "other"))
        assert client.get(url, headers=HEADERS).json == dict(profile="other", kept=[])
        assert client.post(url, headers=HEADERS, json=body).status_code == 409
    assert client.get(url, headers=HEADERS).json["kept"] == ["milk"]
    seed_pantry(client, today, [dict(milk, expiration_date="2026-06-01"), eggs])
    assert client.get(url, headers=HEADERS).json["kept"] == []
    assert client.post(url, headers=HEADERS, json=body).status_code == 409


def test_trash_choices_follow_batches_after_expiry_and_reordering(chat, monkeypatch):
    from types import SimpleNamespace
    from PushShoppingList.routes import assistant_routes

    client, calls = chat
    command = "Move all expired items to Trash"
    milk = dict(ingredient_name="Milk", expiration_date="2026-05-02")
    keep, other = dict(milk, id="keep"), dict(milk, id="other")
    bread = dict(id="bread", ingredient_name="Bread", expiration_date="2026-05-04")
    seed_pantry(client, date(2026,5,4), [keep, other, bread])
    first = send(client, command)
    original = first["turns"][-1]
    save_trash_choices(client, first, [1])
    now = original["created"] + assistant_routes.TTL + 1
    monkeypatch.setattr(assistant_routes, "time", SimpleNamespace(time=lambda: now))
    assert read(client, first["chat"])["turns"][-1]["state"] == "expired"
    assert decide(client, original, selected=[1], selection_version=1).status_code == 409

    # Two original entries look identical. Another lot has the same name and date.
    seed_pantry(client, date(2026,5,5), [other, dict(milk, id="fresh"), keep, bread])
    again = send(client, command, first["chat"])
    turn = again["turns"][-1]
    assert turn["state"] == "pending" and turn["id"] != original["id"]
    assert turn["selection"] == dict(version=1, selected=[0,1,3], remembered=True)
    assert "batch_ids" not in json.dumps(turn)
    assert not client.get("/sections/pantry?view=items").json["trash"]
    assert decide(client, turn, selected=[0,1,2,3], selection_version=0).status_code == 409
    assert decide(client, turn, selected=[0,1,3], selection_version=1).json["applied"]
    data = client.get("/sections/pantry?view=items").json
    assert [row["id"] for row in data["items"]] == ["keep"]
    assert len(data["trash"]) == 3
    last = send(client, command)
    assert last["turns"][-1]["selection"]["selected"] == []
    assert not calls


def test_trash_memory_survives_new_chat_and_rechecking_resets_it(chat, monkeypatch):
    client, _ = chat
    command = "Trash all expired items"
    seed_pantry(client, date(2026,5,4), [
        dict(ingredient_name=name, expiration_date="2026-04-30") for name in ("Milk", "Eggs")])
    first = send(client, command)
    older = send(client, command)
    save_trash_choices(client, first, [])
    assert decide(client, first["turns"][-1], "cancel").json["ok"]
    with monkeypatch.context() as scoped:
        scoped.setattr(ai.workspace, "profile", lambda: ("Other", "other-profile"))
        assert send(client, command)["turns"][-1]["selection"]["selected"] == [0,1]
    # A preview in a second chat cannot move items excluded since it opened.
    assert decide(client, older["turns"][-1], selected=[0,1], selection_version=0).status_code == 409
    phone = client.application.test_client()
    with phone.session_transaction() as session:
        session["user_id"] = "user-a"
        session["admin_csrf"] = HEADERS["X-CSRF-Token"]
    phone.set_cookie("ai_pantry_local_date", "2026-05-04")
    again = send(phone, command)
    assert again["turns"][-1]["selection"]["selected"] == []
    save_trash_choices(phone, again, [0])
    next_review = send(client, command, again["chat"])
    assert next_review["turns"][-1]["selection"]["selected"] == [0]
    save_trash_choices(client, next_review, [0,1])
    assert send(phone, command)["turns"][-1]["selection"] == dict(version=0, selected=[0,1])
    assert not client.get("/sections/pantry?view=items").json["trash"]


@pytest.mark.parametrize("reordered", [False, True])
def test_older_trash_selections_require_an_exact_batch_match(chat, monkeypatch, reordered):
    from PushShoppingList.routes import assistant_routes

    client, _ = chat
    command = "Trash all expired items"
    items = [dict(id=key, ingredient_name="Milk", expiration_date="2026-04-30") for key in ("a", "b")]
    seed_pantry(client, date(2026,5,4), items)
    # Simulate the older writer at the point where it persisted the proposal.
    def old_preview(db, profile, action, revision):
        action.pop("batch_ids")

    with monkeypatch.context() as old:
        old.setattr(assistant_routes, "_start_trash_review", old_preview)
        previous = send(client, command)
        save_trash_choices(client, previous, [1])
    if reordered:
        seed_pantry(client, date(2026,5,4), items[::-1])
    new = send(client, command)
    assert new["turns"][-1]["selection"]["selected"] == ([0,1] if reordered else [1])
    save_trash_choices(client, new, [0,1])
    assert send(client, command)["turns"][-1]["selection"]["selected"] == [0,1]


def test_trash_expired_rechecks_snapshot_and_day(chat):
    client, calls = chat
    today = date(2026, 5, 4)
    command = "Move all of my expired pantry items to Trash"
    items = [dict(ingredient_name="A", expiration_date="2026-05-04")]
    seed_pantry(client, today, items)
    empty = send(client, command)["turns"][-1]
    assert empty["state"] == "answered" and "no expired items" in empty["answer"] and not empty["preview"]
    items.append(dict(ingredient_name="B", expiration_date="2026-05-03"))
    seed_pantry(client, today, items)
    preview = send(client, command)["turns"][-1]
    items.append(dict(ingredient_name="C", expiration_date="2026-05-01"))
    seed_pantry(client, today, items)
    assert not decide(client, preview, selected=[0]).json["applied"]
    preview = send(client, command)["turns"][-1]
    client.set_cookie("ai_pantry_local_date", "2026-05-05")
    assert not decide(client, preview, selected=[0]).json["applied"]
    data = client.get("/sections/pantry?view=items").get_json()
    assert len(data["items"]) == 3 and not data["trash"] and not calls


def test_trash_expired_reviews_all_lots_even_beyond_model_sample(chat):
    client, calls = chat
    seed_pantry(client, date(2026, 5, 4), [
        dict(ingredient_name=f"Batch {i}", expiration_date="2026-05-02") for i in range(110)])
    turn = send(client, "Trash all expired items")["turns"][-1]
    assert len(turn["preview"]["lines"]) == 110
    assert decide(client, turn).json["applied"]
    data = client.get("/sections/pantry?view=items").get_json()
    assert not data["items"] and len(data["trash"]) == 110
    assert not calls


def test_trash_expired_requires_explicit_scope(chat, monkeypatch):
    client, _ = chat
    seed_pantry(client, date(2026, 5, 4), [dict(ingredient_name="Milk", expiration_date="2026-05-02")])
    for text in ["Move all expired items in my Pantry to the Trash, with a confirmation first.",
                 "Please remove all the items in my pantry that have expired",
                 "Can you put everything that's expired into the trash?"]:
        assert ai.direct(text)["action"] == {"type":"trash_expired"}
    for text in ["Don't trash all expired items", "Move all expired items except milk to Trash",
                 "Move everything to Trash", "Trash all items expiring soon", "Move them all to Trash",
                 "Move all expired items to the freezer", "How do I move expired items to Trash?"]:
        assert ai.direct(text) is None
    monkeypatch.setattr(ai, "generate", lambda *args: dict(answer="", action=dict(type="trash_expired")))
    result = send(client, "Suggest a recipe")["turns"][-1]
    assert result["state"] == "answered" and not result["preview"]
    assert read(client)["pantry_counts"]["expired"] == 1


def test_price_scope_and_guidance(chat, monkeypatch):
    from PushShoppingList.services import price_comparison
    client, calls = chat
    def compare(request, uid):
        assert uid == "user-a" and request == {"action":"price_index"}
        return dict(list_name="Current shopping list", stores=[dict(key="a",label="Nearby")], items=[
            dict(offers=[dict(store="a",address="Private address", currency="USD",total=310, warnings=[],disabled=False)]),
            dict(offers=[])])
    monkeypatch.setattr(price_comparison, "execute", compare)
    send(client,"Compare prices")
    assert calls[0]["facts"]["saved_prices"]["stores"] == [dict(store="Nearby",priced=1,usd=3.1)]
    assert "Private address" not in json.dumps(calls)


def test_bad_inputs_and_provider_failure_do_not_write(chat, monkeypatch):
    client, _ = chat
    response = client.post(BASE+"/message", headers=HEADERS, data=dict(
        profile=read(client)["revision"], photo=(BytesIO(b"broken"),"image.png")))
    assert response.status_code == 400
    def unavailable(*args):
        raise TimeoutError
    monkeypatch.setattr(ai,"generate",unavailable)
    reply = send(client,"Plan a meal")["turns"][0]
    assert reply["state"] == "answered" and not reply["receipt"] and "retry" in reply["answer"]
    assert decide(client, reply).status_code == 409
