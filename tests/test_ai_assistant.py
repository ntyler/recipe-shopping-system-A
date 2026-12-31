"""Assistant integration tests with isolated accounts, real saved recipes and shopping storage."""
from datetime import date, timedelta
from io import BytesIO
import json
import os
from pathlib import Path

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


def decide(client, turn, decision="confirm"):
    return client.post(BASE+"/decision", headers=HEADERS, json=dict(id=turn["id"], decision=decision))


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


def test_assistant_browser(chat, firebase_web_config_stub):
    client, calls = chat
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
    }, timeout=150)
    assert result["errors"] == [], result["errors"][:3]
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
