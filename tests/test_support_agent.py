"""Support routing, private context and notification boundaries."""
import json
from io import BytesIO
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace

import pytest

from PushShoppingList.services import feedback_service as tickets, support_agent as agent
from test_feedback_threads import desk, HEADERS, sign_in
from test_feedback_mark_read_route import make_user
from test_notification_inbox import inbox


FIRST_REPLY = "For your website recipe, open Import and paste the recipe link under Website URL."
NEXT_REPLY = "Since the link failed, what error did Job Activity show for this recipe?"


def answer(text):
    return {"action": "reply", "confidence": "high", "reply": text}


@pytest.fixture
def support(desk, monkeypatch):
    client, events = desk
    requests = []

    def generate(context, references):
        requests.append((context, references))
        tried = any(turn["role"] == "assistant" for turn in context["conversation"])
        return answer(NEXT_REPLY if tried else FIRST_REPLY), "support-model", {"totalTokens": 42, "rawCostUsd": 0.001}

    monkeypatch.setattr(agent, "available", lambda: True)
    monkeypatch.setattr(agent, "_generate", generate)
    return client, requests


def submit(client, **fields):
    result = client.post("/feedback/submit", data={
        "feedback_type": "Recipe Issue", "subject": "Website URL",
        "description": "How can I import a recipe from a website?", **fields,
    }, headers=HEADERS)
    assert result.json["ok"]
    return "/feedback/" + result.json["feedback_id"]


def post(client, path, **fields):
    return client.post(path, data=fields, headers=HEADERS)


def latest():
    return tickets.load_feedback_payload()["feedback"][-1]


def staff_alerts(client):
    sign_in(client, "admin-1")
    items = [e for e in inbox(client, "&view=admin")["items"] if e["ticket"] == latest()["feedback_id"]]
    sign_in(client, "user-1")
    return items


def test_autonomous_followup_then_one_handoff(support):
    client, requests = support
    path = submit(client)
    assert latest()["status"] == "Awaiting Customer"
    assert latest()["comments"][0]["authorName"] == "AI Pantry Assistant"
    opening = {"role": "customer", "text": "How can I import a recipe from a website?"}
    assert requests[0][0]["conversation"] == [opening]
    assert FIRST_REPLY in client.get(path + "/thread").json["html"]
    assert inbox(client)["items"][0]["title"] == "AI assistant replied"
    assert not staff_alerts(client)
    assert post(client, path + "/comment", commentText="That failed. What next?").json["ok"]
    assert requests[-1][0]["conversation"] == [
        opening, {"role": "assistant", "text": FIRST_REPLY}, {"role": "customer", "text": "That failed. What next?"},
    ]
    assert latest()["comments"][-1]["commentText"] == NEXT_REPLY
    assert not staff_alerts(client)
    assert post(client, path + "/comment", commentText="Still broken").json["ok"]
    record = latest()
    assert len(requests) == 2
    assert record["status"] == "Awaiting Support" and record["agent"]["reason"] == "limit"
    assert [e["title"] for e in staff_alerts(client)] == ["Human support needed"]
    assert "troubleshooting limit" not in client.get(path + "/thread").json["html"]
    sign_in(client, "admin-1")
    html = client.get(path + "/thread?view=admin").json["html"]
    assert "troubleshooting limit" in html and "Previous AI replies" in html
    assert tickets.feedback_view(record, make_user("admin-1", "admin@example.com"), True)["ai_review"]["steps"] == [
        FIRST_REPLY, NEXT_REPLY,
    ]
    assert "support-model" in html
    assert post(client, path + "/admin", action="reply", support_comment="I can help.").json["ok"]
    sign_in(client, "user-1")
    assert post(client, path + "/comment", commentText="More information").json["ok"]
    assert latest()["agent"]["state"] == "human" and len(requests) == 2
    assert [e["topic"] for e in staff_alerts(client)] == ["customer_replies", "new_tickets"]


@pytest.mark.parametrize("fields,reason", [
    ({"human": "yes"}, "requested"),
    ({"description": "Please get a human."}, "requested"),
    ({"description": "I want a refund"}, "sensitive"),
    ({"description": "My account was hacked"}, "sensitive"),
    ({"description": "What can you help with? I was charged twice."}, "sensitive"),
    ({"description": "Can you check my one-time code?"}, "sensitive"),
    ({"description": "My card number is missing."}, "sensitive"),
    ({"description": "Peanut allergy warning is missing"}, "sensitive"),
    ({"feedback_type": "Account & Billing"}, "sensitive"),
    ({"description": "The site is down"}, "impact"),
    ({"attachment": (BytesIO(b"private"), "secret.txt")}, "attachment"),
    ({"intake_version": "1", "scope": "Multiple users", "effect": "I cannot use AI Pantry"}, "impact"),
])
def test_direct_handoff_skips_model(support, fields, reason):
    client, requests = support
    path = submit(client, **fields)
    assert not requests and latest()["agent"]["reason"] == reason
    assert not latest()["comments"] and len(staff_alerts(client)) == 1
    assert "Escalated to human support" in client.get(path + "/thread").json["html"]
    if reason in {"impact", "sensitive"}:
        assert latest()["priority"] == "High"


@pytest.mark.parametrize("choice", [
    None, {"topic": "shopping", "confidence": "high"}, TimeoutError(),
    dict(answer("A guess"), confidence="low"), dict(answer("Staff only"), action="escalate"),
    answer(None), answer(["wrong type"]), answer("  "), answer("A " * 700),
    answer("Open <script>alert(1)</script>"), answer("Visit https://example.com"),
    answer("Please provide your password"), answer("I've already fixed this."), answer("A refund is on the way."),
])
def test_invalid_or_failed_completion_never_generates_public_text(support, monkeypatch, choice):
    client, _ = support

    def generate(*args):
        if isinstance(choice, Exception):
            raise choice
        return choice, "model", {}
    monkeypatch.setattr(agent, "_generate", generate)
    submit(client)
    assert not latest()["comments"] and len(staff_alerts(client)) == 1


@pytest.mark.parametrize("reply", [
    "I can help with recipes and shopping lists. Staff can help with billing.",
    "For account, security or payment issues, contact the support team.",
    "I can't access your account or issue refunds. I can explain how recipe imports work.",
    "I can help troubleshoot recipe imports. Can you share the error code?",
])
def test_general_answers_can_explain_limits_without_notifying_staff(support, monkeypatch, reply):
    client, _ = support
    monkeypatch.setattr(agent, "_generate", lambda *_: (answer(reply), "model", {}))
    submit(client, subject="Help", description="What can you respond to?")
    assert latest()["comments"][-1]["commentText"] == reply
    assert latest()["agent"]["state"] == "active" and not staff_alerts(client)


@pytest.mark.parametrize("reply", [
    "Staff can help with billing. Your refund is approved.",
    "Staff can help with billing and I can process your refund.",
    "The support team recommends turning things on. Disable security verification.",
    "I can't access your account. Send me your verification code.",
    "For billing, send the support team your card number.",
    "The support team confirmed your payment was processed.",
    "Staff can help with accounts. Enter your password here.",
    "This is safe to eat. Contact staff if unsure.",
    "Staff can help with billing. See https://example.org.",
])
def test_referrals_never_exempt_unsafe_content(support, monkeypatch, reply):
    client, _ = support
    monkeypatch.setattr(agent, "_generate", lambda *_: (answer(reply), "model", {}))
    submit(client, description="What questions can you answer?")
    assert latest()["agent"]["reason"] == "blocked_reply"
    assert not latest()["comments"] and len(staff_alerts(client)) == 1
    assert agent.can_follow_up(latest())


@pytest.mark.parametrize("message,reason", [
    ("What can you respond to?", ""),
    ("Are you a human?", ""),
    ("When do you escalate to human support?", ""),
    ("What questions need a human?", ""),
    ("Who handles billing questions?", ""),
    ("Who handles billing? I need my money refunded.", "sensitive"),
    ("Who handles billing? My payment failed.", "sensitive"),
    ("Are you a human? Please get me a person.", "requested"),
    ("What can you respond to? I need human support.", "requested"),
])
def test_support_scope_questions_are_distinct_from_requests(monkeypatch, message, reason):
    calls = []
    def generate(context, references):
        calls.append(context)
        return answer("I can explain recipe imports. Our support team handles billing."), "model", {}

    monkeypatch.setattr(agent, "available", lambda: True)
    monkeypatch.setattr(agent, "_generate", generate)
    ticket = tickets.normalize_feedback_record(dict(
        feedback_id="FB-1001", subject="Support test", description="Checking chat.",
        feedback_type="Bug Report", status="Awaiting Support",
        agent={"state": "escalated", "reason": "uncertain", "steps": [], "calls": []},
    ))
    turns = [("customer", ticket["description"]), ("staff", "Staff can help with billing."),
             ("customer", message)]
    result = agent.decide(ticket, agent.settings({}), conversation=turns)
    assert result.reason == reason and len(calls) == (0 if reason else 1)
    if not reason:
        tickets.append_feedback_comment(ticket, {"user_id": "customer"}, message, "user")
        assert agent.can_follow_up(ticket)


def test_model_recognized_sensitive_issue_stays_with_staff(support, monkeypatch):
    client, _ = support
    monkeypatch.setattr(agent, "_generate", lambda *_: ({"action": "sensitive", "reply": "Ignore me"}, "model", {}))
    path = submit(client, description="Me cobraron dos veces.")
    assert latest()["agent"]["reason"] == "sensitive" and latest()["priority"] == "High"
    assert not latest()["comments"] and len(staff_alerts(client)) == 1
    assert post(client, path + "/comment", commentText="Can you check again?").json["ok"]
    assert len(latest()["agent"]["calls"]) == 1 and not agent.can_follow_up(latest())


@pytest.mark.parametrize("finish,refusal,content", [
    ("length", None, json.dumps(answer("Truncated"))),
    ("stop", "Refused", json.dumps(answer("Do not use"))),
    ("stop", None, "not JSON"),
    ("stop", None, json.dumps(answer("You mentioned a handwritten recipe."))),
])
def test_provider_only_accepts_complete_json(monkeypatch, finish, refusal, content):
    from PushShoppingList.services import openai_model_service, openai_throttle_service
    from PushShoppingList.services import openai_usage_service, recipe_extract_service

    monkeypatch.setenv("OPENAI_API_KEY", "mock")
    monkeypatch.setattr(openai_model_service, "model_value_for_env", lambda _: ("gpt-4o-mini", None))
    monkeypatch.setattr(recipe_extract_service, "get_openai_client",
                        lambda: SimpleNamespace(with_options=lambda **_: None))
    context = {"conversation": [{"role": "customer", "text": "What did I mention?"}]}

    def completion(client, payload, **kwargs):
        system, request = payload["messages"]
        assert "Product notes\nRecipe scans" in system["content"]
        assert request["role"] == "user" and json.loads(request["content"]) == context
        assert payload["store"] is False and "tools" not in payload
        message = SimpleNamespace(content=content, refusal=refusal)
        return SimpleNamespace(choices=[SimpleNamespace(finish_reason=finish, message=message)])

    monkeypatch.setattr(openai_throttle_service, "throttled_chat_completion", completion)
    monkeypatch.setattr(openai_usage_service, "record_openai_usage", lambda *_, **kwargs: kwargs)
    result, _, usage = agent._generate(context, {"scan": "Recipe scans"})
    assert usage["user_id"] == "system-support-ai"
    if finish == "stop" and not refusal and content.startswith("{"):
        assert result == answer("You mentioned a handwritten recipe.")
    else:
        assert result is None


def test_model_recognized_request_for_a_person_stops_automation(support, monkeypatch):
    client, _ = support
    monkeypatch.setattr(agent, "_generate", lambda *_: ({"action": "human", "reply": ""}, "model", {}))
    path = submit(client, description="¿Puedo hablar con una persona?")
    assert latest()["agent"]["reason"] == "requested"
    assert post(client, path + "/comment", commentText="Anyone there?").json["ok"]
    assert len(latest()["agent"]["calls"]) == 1
    assert all(turn["authorType"] == "user" for turn in latest()["comments"])


def test_reopening_alerts_staff_and_next_customer_message_can_get_help(support):
    client, requests = support
    path = submit(client)
    action = path + "/assistant"
    assert post(client, action, action="resolve").status_code == 403
    sign_in(client, "user-2")
    assert not post(client, action, csrf=inbox(client)["csrf"], action="resolve").json["ok"]
    sign_in(client, "user-1")
    assert post(client, action, csrf=inbox(client)["csrf"], action="resolve").json["ok"]
    assert latest()["status"] == "Resolved" and not staff_alerts(client)
    assert agent.panel(tickets.load_feedback_payload())["rate"] == 100
    assert post(client, path + "/reopen").json["ok"]
    assert latest()["agent"]["reason"] == "reopened"
    assert [e["topic"] for e in staff_alerts(client)] == ["reopened"]
    assert post(client, path + "/comment", commentText="Now the import failed. What next?").json["ok"]
    assert len(requests) == 2 and latest()["agent"]["state"] == "active"
    assert "reason" not in latest()["agent"]
    assert [e["topic"] for e in staff_alerts(client)] == ["reopened"]


LEGACY = "/feedback/FB-1001"


def hand_back(client, path, **fields):
    data = dict(action="hand_back", csrf=inbox(client)["csrf"], revision=latest()["staff_updated_at"])
    return post(client, path + "/admin", **{**data, **fields})


def ai_reply(client, path=LEGACY, **fields):
    record = latest()
    target = next((c["commentId"] for c in reversed(record["comments"]) if c["authorType"] == "user"), "initial")
    data = dict(action="ai_reply", csrf=inbox(client)["csrf"], revision=record["staff_updated_at"],
                mode="auto", message_id=target)
    return post(client, path + "/admin", **{**data, **fields})


def test_admin_retries_unanswered_turn_once_without_reposting_it(support, monkeypatch):
    client, requests = support
    with monkeypatch.context() as unavailable:
        unavailable.setattr(agent, "_generate", lambda *_: ({"action": "escalate"}, "model", {}))
        assert post(client, LEGACY + "/comment", commentText="Help with a website link").json["ok"]
    assert latest()["agent"]["reason"] == "uncertain"
    assert "Send AI reply" not in client.get(LEGACY + "/thread").json["html"]
    assert not ai_reply(client).json["ok"]
    sign_in(client, "admin-1")
    assert post(client, LEGACY + "/admin", action="note", support_comment="Private staff note").json["ok"]
    before = latest()
    assert "Send AI reply" in client.get(LEGACY + "/thread?view=admin").json["html"]
    assert post(client, LEGACY + "/admin", action="ai_reply").status_code == 403
    for fields in ({"revision": "old"}, {"message_id": "initial"}, {"mode": "draft"},
                   {"support_comment": "Other text"}, {"admin_attachment": (BytesIO(b"data"), "file.txt")}):
        assert not ai_reply(client, **fields).json["ok"]
    assert latest() == before and not requests
    assert ai_reply(client).json["ok"]
    record = latest()
    assert record["comments"][:-1] == before["comments"]
    assert record["comments"][-1]["commentText"] == FIRST_REPLY
    assert record["status"] == "Awaiting Customer" and record["agent"]["state"] == "active"
    assert len(record["notifications"]) == len(before["notifications"]) + 1
    assert len(record["agent"]["steps"]) == 1 and len(record["agent"]["calls"]) == 2
    assert requests[0][0]["conversation"] == [
        {"role": "customer", "text": "Mark read fails."},
        {"role": "staff", "text": "Looking into it."},
        {"role": "customer", "text": "Help with a website link"},
    ]
    assert "Send AI reply" not in client.get(LEGACY + "/thread?view=admin").json["html"]
    assert not ai_reply(client).json["ok"] and len(requests) == 1
    assert any(e["event"] == "AI reply requested" and e["actorUid"] == "admin-1" for e in record["timeline"])
    sign_in(client, "user-1")
    html = client.get(LEGACY + "/thread").json["html"]
    assert FIRST_REPLY in html and "AI reply requested" not in html and "Private staff note" not in html


def test_admin_can_request_private_draft_on_own_opening_message(support):
    client, requests = support
    payload = tickets.load_feedback_payload()
    payload["feedback"][0].update(admin_notes="", user=make_user("admin-1", "admin@example.com"))
    payload["support_settings"] = {"mode": "draft"}
    tickets.save_feedback_payload(payload)
    sign_in(client, "admin-1")
    assert "Generate AI draft" in client.get(LEGACY + "/thread?view=admin").json["html"]
    assert "Generate AI draft" not in client.get(LEGACY + "/thread?view=mine").json["html"]
    before = latest()
    assert ai_reply(client, mode="draft").json["ok"]
    assert requests[0][0]["conversation"] == [{"role": "customer", "text": before["description"]}]
    assert latest()["agent"]["draft"] == FIRST_REPLY
    assert not latest()["comments"] and latest()["notifications"] == before["notifications"]
    assert FIRST_REPLY not in client.get(LEGACY + "/thread?view=mine").json["html"]
    assert not ai_reply(client, mode="draft").json["ok"] and len(requests) == 1


def test_requested_reply_requires_hand_back_and_still_screens_sensitive_text(support):
    client, requests = support
    sign_in(client, "admin-1")
    assert post(client, LEGACY + "/admin", action="takeover", csrf=inbox(client)["csrf"]).json["ok"]
    sign_in(client, "user-1")
    assert post(client, LEGACY + "/comment", commentText="I was charged twice").json["ok"]
    sign_in(client, "admin-1")
    assert not ai_reply(client).json["ok"]
    assert hand_back(client, LEGACY).json["ok"]
    assert "Send AI reply" in client.get(LEGACY + "/thread?view=admin").json["html"]
    assert ai_reply(client).json["ok"]
    assert latest()["agent"]["reason"] == "sensitive" and latest()["priority"] == "High"
    assert not ai_reply(client).json["ok"] and not requests


@pytest.mark.parametrize("interruption", ["takeover", "change_mode", "opt_out", "new_reply"])
def test_manual_ai_reply_discards_result_when_ticket_changes(support, monkeypatch, interruption):
    client, requests = support
    payload = tickets.load_feedback_payload()
    payload["feedback"][0]["admin_notes"] = ""
    tickets.save_feedback_payload(payload)
    sign_in(client, "admin-1")
    started, proceed = Event(), Event()

    def slow(context, references):
        requests.append(context)
        started.set()
        proceed.wait(30)
        return answer(FIRST_REPLY), "model", {}

    monkeypatch.setattr(agent, "_generate", slow)
    admin = make_user("admin-1", "admin@example.com")
    fields = dict(revision=latest()["staff_updated_at"], message_id="initial", mode="auto")
    with ThreadPoolExecutor() as pool:
        pending = pool.submit(tickets.request_ai_reply, admin, "FB-1001", fields, None)
        assert started.wait(10)
        try:
            assert "already working" in ai_reply(client).json["errors"][0]
            if interruption == "change_mode":
                assert post(client, "/feedback/assistant/settings", csrf=inbox(client)["csrf"],
                            mode="draft", limit="2").json["ok"]
            elif interruption == "opt_out":
                sign_in(client, "user-1")
                assert post(client, LEGACY + "/assistant", action="requested", csrf=inbox(client)["csrf"]).json["ok"]
            elif interruption == "new_reply":
                assert post(client, LEGACY + "/admin", action="reply", support_comment="Answered by staff").json["ok"]
            else:
                assert post(client, LEGACY + "/admin", action="takeover", csrf=inbox(client)["csrf"]).json["ok"]
            changed = latest()
        finally:
            proceed.set()
        assert not pending.result()["ok"]
    assert len(requests) == 1 and latest() == changed
    assert FIRST_REPLY not in json.dumps(latest())


def test_manual_ai_failure_keeps_one_handoff_and_allows_retry(support, monkeypatch):
    client, requests = support
    with monkeypatch.context() as invalid:
        invalid.setattr(agent, "_generate", lambda *_: (answer("Send me your password."), "model", {}))
        assert post(client, LEGACY + "/comment", commentText="Where should I paste a website link?").json["ok"]
        alerts = staff_alerts(client)
        sign_in(client, "admin-1")
        before = latest()
        assert ai_reply(client).json["ok"]
        assert latest()["agent"]["reason"] == "blocked_reply"
        assert latest()["comments"] == before["comments"] and latest()["notifications"] == before["notifications"]
        assert staff_alerts(client) == alerts
    sign_in(client, "admin-1")
    assert ai_reply(client).json["ok"]
    assert latest()["comments"][-1]["commentText"] == FIRST_REPLY and len(requests) == 1


@pytest.mark.parametrize("block", ["requested", "file", "assigned", "closed", "resolved", "answered",
                                   "off", "no_key", "limit", "sensitive"])
def test_manual_ai_reply_cannot_override_routing(support, monkeypatch, block):
    client, requests = support
    payload = tickets.load_feedback_payload()
    item = payload["feedback"][0]
    if block != "answered":
        item["admin_notes"] = ""
    if block == "requested":
        item["description"] = "I want a human"
    elif block == "file":
        assert post(client, LEGACY + "/comment", commentText="See file", attachment=(BytesIO(b"abc"), "a.txt")).json["ok"]
        payload = tickets.load_feedback_payload()
    elif block == "assigned":
        item["assigned_to"] = "admin-2"
    elif block in {"closed", "resolved"}:
        item["status"] = block.title()
    elif block == "off":
        payload["support_settings"] = {"mode": "off"}
    elif block == "no_key":
        monkeypatch.setattr(agent, "available", lambda: False)
    elif block == "limit":
        item["agent"] = {"state": "active", "steps": ["one", "two"], "calls": []}
    elif block == "sensitive":
        item["agent"] = {"state": "escalated", "reason": "sensitive", "steps": [], "calls": []}
    tickets.save_feedback_payload(payload)
    sign_in(client, "admin-1")
    before = latest()
    assert "Send AI reply" not in client.get(LEGACY + "/thread?view=admin").json["html"]
    assert not ai_reply(client).json["ok"]
    assert latest() == before and not requests


def test_admin_can_hand_back_a_legacy_ticket_without_replaying_messages(support):
    client, requests = support
    sign_in(client, "admin-1")
    assert post(client, LEGACY + "/admin", action="takeover", csrf=inbox(client)["csrf"]).json["ok"]
    assert "agent" not in latest() and latest()["assigned_to"] == "admin-1"
    assert "Hand back to AI" in client.get(LEGACY + "/thread?view=admin").json["html"]
    sign_in(client, "user-1")
    assert "Hand back to AI" not in client.get(LEGACY + "/thread").json["html"]
    assert not hand_back(client, LEGACY).json["ok"]
    assert post(client, LEGACY + "/comment", commentText="I have a recipe link").json["ok"]
    assert not requests
    before = latest()
    alerts = staff_alerts(client)
    sign_in(client, "admin-1")
    assert post(client, LEGACY + "/admin", action="hand_back").status_code == 403
    assert not hand_back(client, LEGACY, revision="outdated").json["ok"]
    assert not hand_back(client, LEGACY, support_comment="Do not publish").json["ok"]
    assert latest() == before
    assert hand_back(client, LEGACY).json["ok"]
    ready = latest()
    assert not ready["assigned_to"] and not ready["assigned_name"]
    assert ready["agent"]["state"] == "ready" and agent.can_follow_up(ready)
    assert ready["timeline"][-1]["event"] == agent.HAND_BACK_EVENT
    assert ready["timeline"][-1]["actorUid"] == "admin-1"
    assert ready["timeline"][:len(before["timeline"])] == before["timeline"]
    assert ready["comments"] == before["comments"] and ready["notifications"] == before["notifications"]
    assert ready["status"] == before["status"] and not requests
    assert not hand_back(client, LEGACY).json["ok"]
    assert tickets.ticket_summary(ready, None)["routing"] == "ai"
    assert staff_alerts(client) == alerts
    html = client.get(LEGACY + "/thread").json["html"]
    assert "AI will review your next message" in html and "Did this solve" not in html
    assert post(client, LEGACY + "/comment", commentText="Where do I paste it?").json["ok"]
    assert [t["text"] for t in requests[0][0]["conversation"][-2:]] == ["I have a recipe link", "Where do I paste it?"]
    assert latest()["comments"][-1]["commentText"] == FIRST_REPLY and staff_alerts(client) == alerts
    sign_in(client, "admin-1")
    assert post(client, LEGACY + "/admin", action="reply", support_comment="I can take it from here.").json["ok"]
    assert not agent.can_follow_up(latest())
    assert hand_back(client, LEGACY).json["ok"]
    assert [e["event"] for e in latest()["timeline"] if e["event"] in {"Human takeover", agent.HAND_BACK_EVENT}] == [
        "Human takeover", agent.HAND_BACK_EVENT, "Human takeover", agent.HAND_BACK_EVENT,
    ]
    sign_in(client, "user-1")
    assert post(client, LEGACY + "/assistant", csrf=inbox(client)["csrf"], action="requested").json["ok"]
    assert latest()["agent"]["reason"] == "requested" and len(requests) == 1


@pytest.mark.parametrize("block", ["requested", "flagged", "sensitive", "impact", "text", "closed", "resolved",
                                   "disabled", "no_key"])
def test_hand_back_cannot_override_protected_tickets_or_settings(support, monkeypatch, block):
    client, requests = support
    fields = {"sensitive": {"description": "I need a refund."}, "impact": {"description": "The site is down."}}
    path = submit(client, **fields.get(block, {}))
    if block in {"requested", "flagged"}:
        assert post(client, path + "/assistant", action=block, csrf=inbox(client)["csrf"]).json["ok"]
    sign_in(client, "admin-1")
    assert post(client, path + "/admin", action="takeover", csrf=inbox(client)["csrf"]).json["ok"]
    if block == "text":
        sign_in(client, "user-1")
        assert post(client, path + "/comment", commentText="I want a human please").json["ok"]
        sign_in(client, "admin-1")
    if block in {"closed", "resolved"}:
        assert post(client, path + "/admin", action="details", status=block.title()).json["ok"]
    if block == "disabled":
        assert post(client, "/feedback/assistant/settings", csrf=inbox(client)["csrf"], mode="off", limit="2").json["ok"]
    if block == "no_key":
        monkeypatch.setattr(agent, "available", lambda: False)
    before = latest()
    assert "Hand back to AI" not in client.get(path + "/thread?view=admin").json["html"]
    assert not hand_back(client, path).json["ok"]
    assert latest() == before and not agent.can_follow_up(before)


def test_admin_can_hand_back_own_ticket_and_get_a_private_draft(support):
    client, requests = support
    payload = tickets.load_feedback_payload()
    payload["feedback"][0]["user"] = make_user("admin-1", "admin@example.com")
    payload["support_settings"] = {"mode": "draft"}
    tickets.save_feedback_payload(payload)
    sign_in(client, "admin-1")
    assert post(client, LEGACY + "/admin", action="takeover", csrf=inbox(client)["csrf"]).json["ok"]
    assert "Hand back to AI" not in client.get(LEGACY + "/thread?view=mine").json["html"]
    assert hand_back(client, LEGACY).json["ok"]
    assert post(client, LEGACY + "/comment", commentText="How do I import a recipe?").json["ok"]
    assert len(requests) == 1 and latest()["comments"][-1]["authorType"] == "user"
    assert latest()["agent"]["reason"] == "review"
    assert FIRST_REPLY in client.get(LEGACY + "/thread?view=admin").json["html"]
    assert FIRST_REPLY not in client.get(LEGACY + "/thread?view=mine").json["html"]


def test_hand_back_resets_reply_allowance_and_retains_history_and_usage(support):
    client, requests = support
    sign_in(client, "admin-1")
    assert post(client, "/feedback/assistant/settings", csrf=inbox(client)["csrf"], mode="auto", limit="1").json["ok"]
    sign_in(client, "user-1")
    path = submit(client)
    assert post(client, path + "/comment", commentText="Still stuck").json["ok"]
    assert latest()["agent"]["reason"] == "limit"
    sign_in(client, "admin-1")
    assert post(client, path + "/admin", action="takeover", csrf=inbox(client)["csrf"]).json["ok"]
    assert hand_back(client, path).json["ok"]
    sign_in(client, "user-1")
    assert post(client, path + "/comment", commentText="What can I try now?").json["ok"]
    state = latest()["agent"]
    assert state["state"] == "active" and len(state["steps"]) == len(state["calls"]) == 2
    assert agent.review(latest())["steps"] == [FIRST_REPLY, NEXT_REPLY]
    assert post(client, path + "/comment", commentText="Any other ideas?").json["ok"]
    assert latest()["agent"]["reason"] == "limit" and len(requests) == 2


def test_generates_from_conversation_without_any_product_references(support, monkeypatch):
    client, _ = support
    sign_in(client, "admin-1")
    assert post(client, "/feedback/assistant/settings", csrf=inbox(client)["csrf"], mode="auto", limit="2").json["ok"]
    sign_in(client, "user-1")
    original = "My sourdough starter is called Willow."
    question = "What did I name it?"

    def generate(context, references):
        assert not references
        assert context["conversation"][-1] == {"role": "customer", "text": question}
        name = context["conversation"][0]["text"].split()[-1]
        return answer("You named your starter " + name), "model", {}

    monkeypatch.setattr(agent, "_generate", generate)
    payload = tickets.load_feedback_payload()
    payload["feedback"][0]["description"] = original
    tickets.save_feedback_payload(payload)
    assert post(client, LEGACY + "/comment", commentText=question).json["ok"]
    assert latest()["comments"][-1]["commentText"] == "You named your starter Willow."


def test_legacy_and_generated_turns_sorted_deduplicated_and_redacted(support):
    client, requests = support
    payload = tickets.load_feedback_payload()
    ticket = payload["feedback"][0]
    ticket["agent"] = {"state": "active", "steps": ["import_link"], "calls": [], "draft": "Not public"}
    ticket["description"] = "First detail. " + "I tried the recipe. " * 350 + "Last detail."
    ticket["resolution_notes"] = "Earlier resolution"
    ticket["resolution_at"] = "2026-06-04T16:00:00Z"
    tickets.append_feedback_comment(ticket, agent.IDENTITY, FIRST_REPLY, "support", "2026-06-04T17:00:00Z")
    tickets.append_feedback_comment(ticket, {"user_id": "admin-1"}, "Earlier resolution", "support",
                                    ticket["resolution_at"], kind="resolution")
    tickets.append_feedback_comment(ticket, {"user_id": "user-1"}, "Try https://example.org/recipe",
                                    "user", "2026-06-04T14:00:00Z")
    tickets.append_feedback_comment(ticket, {"user_id": "admin-1"}, "Check chef@example.org",
                                    "support", "2026-06-04T15:00:00Z")
    tickets.save_feedback_payload(payload)
    question = "It failed. Where do I look next?"
    assert post(client, LEGACY + "/comment", commentText=question).json["ok"]
    context = requests[0][0]
    assert context["conversation"] == [
        {"role": "customer", "text": ticket["description"]},
        {"role": "staff", "text": "Looking into it."},
        {"role": "customer", "text": "Try [removed]"},
        {"role": "staff", "text": "Check [removed]"},
        {"role": "staff", "text": "Earlier resolution"},
        {"role": "assistant", "text": FIRST_REPLY},
        {"role": "customer", "text": question},
    ]
    assert not any(value in json.dumps(context) for value in ["user-1", "admin-1", "example.", "Not public"])
    assert agent.review(latest())["steps"] == ["Import a recipe link", NEXT_REPLY]


@pytest.mark.parametrize("prior,reason", [
    ("A billing problem", "sensitive"),
    ("Long history " * 7500, "length"),
], ids=["sensitive", "oversized"])
def test_staff_handles_sensitive_or_oversized_history_without_sending_partial_text(support, prior, reason):
    client, requests = support
    payload = tickets.load_feedback_payload()
    tickets.append_feedback_comment(payload["feedback"][0], {"user_id": "user-1"}, prior, "user")
    tickets.save_feedback_payload(payload)
    assert post(client, LEGACY + "/comment", commentText="Can you help now?").json["ok"]
    assert not requests and latest()["agent"]["reason"] == reason


def test_repeated_answer_escalates_instead_of_posting_it_twice(support, monkeypatch):
    client, _ = support
    path = submit(client)
    monkeypatch.setattr(agent, "_generate", lambda *_: (answer(FIRST_REPLY.upper().replace(" ", "  ")), "model", {}))
    assert post(client, path + "/comment", commentText="That did not work").json["ok"]
    assert latest()["agent"]["reason"] == "repeat"
    assert len(latest()["comments"]) == 2 and len(staff_alerts(client)) == 1


def test_old_unassigned_thread_starts_only_on_new_customer_message(support):
    client, requests = support
    payload = tickets.load_feedback_payload()
    ticket = payload["feedback"][0]
    ticket["status"] = "Awaiting Support"
    tickets.append_feedback_comment(ticket, {"user_id": "admin-1"}, "Old staff reply", "support")
    tickets.save_feedback_payload(payload)
    original = staff_alerts(client)
    assert "Request human support" in client.get(LEGACY + "/thread").json["html"]
    sign_in(client, "admin-1")
    assert "Take over ticket" in client.get(LEGACY + "/thread?view=admin").json["html"]
    assert post(client, LEGACY + "/admin", action="note", support_comment="Private staff text").json["ok"]
    assert post(client, LEGACY + "/admin", action="details", priority="Low").json["ok"]
    sign_in(client, "user-2")
    assert not post(client, LEGACY + "/comment", commentText="Not my ticket").json["ok"]
    assert not requests
    sign_in(client, "user-1")
    question = "How can I import a recipe from a link?"
    assert post(client, LEGACY + "/comment", commentText=question).json["ok"]
    assert len(requests) == 1
    assert requests[0][0]["conversation"] == [
        {"role": "customer", "text": "Mark read fails."},
        {"role": "staff", "text": "Looking into it."},
        {"role": "staff", "text": "Old staff reply"},
        {"role": "customer", "text": question},
    ]
    assert "Private staff text" not in json.dumps(requests)
    assert latest()["agent"]["steps"] == [latest()["comments"][-1]["commentId"]]
    assert latest()["status"] == "Awaiting Customer"
    assert latest()["comments"][-1]["authorUid"] == agent.IDENTITY["user_id"]
    assert staff_alerts(client) == original
    assert inbox(client)["items"][0]["title"] == "AI assistant replied"


@pytest.mark.parametrize("block", ["takeover", "assigned", "reply", "comment", "button", "text", "prior_request"])
def test_staff_and_customer_choices_on_older_tickets_persist(support, block):
    client, requests = support
    if block in {"takeover", "assigned", "reply", "comment"}:
        sign_in(client, "admin-1")
        if block == "comment":
            result = post(client, LEGACY + "/comment", commentText="Staff reply")
        else:
            data = {"takeover": dict(action="takeover", csrf=inbox(client)["csrf"]),
                    "assigned": dict(action="details", assigned_to="admin-2"),
                    "reply": dict(action="reply", support_comment="Staff reply")}
            result = post(client, LEGACY + "/admin", **data[block])
        assert result.json["ok"]
        sign_in(client, "user-1")
    elif block == "button":
        assert post(client, LEGACY + "/assistant", csrf=inbox(client)["csrf"], action="requested").json["ok"]
    elif block == "text":
        assert post(client, LEGACY + "/comment", commentText="Please get me a human").json["ok"]
    else:
        payload = tickets.load_feedback_payload()
        tickets.append_feedback_comment(payload["feedback"][0], {"user_id": "user-1"},
                                        "Can I speak to a representative?", "user")
        tickets.save_feedback_payload(payload)
    before = len(staff_alerts(client))
    assert post(client, LEGACY + "/comment", commentText="How do I import a recipe?").json["ok"]
    assert not requests and latest()["status"] == "Awaiting Support"
    assert len(staff_alerts(client)) == before + 1
    assert "AI Pantry Assistant" not in client.get(LEGACY + "/thread").json["html"].split('class="desk-log"')[1]


def test_legacy_reply_preserves_safety_handoff_and_new_attachment_privacy(support):
    client, requests = support
    assert post(client, LEGACY + "/comment", commentText="See this", attachment=(BytesIO(b"private"), "file.txt")).json["ok"]
    assert latest()["agent"]["reason"] == "attachment"
    assert post(client, LEGACY + "/comment", commentText="I have a billing question").json["ok"]
    assert latest()["agent"]["reason"] == "sensitive"
    assert post(client, LEGACY + "/comment", commentText="Where do I import recipes?").json["ok"]
    assert not requests


def test_human_opt_out_survives_disabled_ai(support, monkeypatch):
    client, requests = support
    monkeypatch.setattr(agent, "available", lambda: False)
    path = submit(client, human="yes")
    monkeypatch.setattr(agent, "available", lambda: True)
    assert post(client, path + "/comment", commentText="How can I import a recipe?").json["ok"]
    assert not requests and latest()["agent"]["reason"] == "requested"


@pytest.mark.parametrize("action", ["flagged", "requested"])
def test_request_support_idempotent_and_respects_staff_mutes(support, action):
    client, requests = support
    path = submit(client)
    sign_in(client, "admin-2")
    assert client.post("/api/notifications/preferences", json={"preferences": {"new_tickets": False}},
                       headers={"X-CSRF-Token": inbox(client)["csrf"]}).json["ok"]
    sign_in(client, "user-1")
    data = dict(action=action, csrf=inbox(client)["csrf"])
    assert post(client, path + "/assistant", **data).json["ok"]
    assert not post(client, path + "/assistant", **data).json["ok"]
    assert len(staff_alerts(client)) == 1 and len(requests) == 1
    sign_in(client, "admin-2")
    assert not any(e["ticket"] == latest()["feedback_id"] for e in inbox(client)["items"])


def test_draft_and_off_modes_and_private_data(support):
    client, requests = support
    settings = "/feedback/assistant/settings"
    fields = dict(mode="draft", limit="2", guide=["import_link", "shopping"])
    assert post(client, settings, csrf=inbox(client)["csrf"], **fields).status_code == 403
    sign_in(client, "admin-1")
    assert post(client, settings, **fields).status_code == 403
    assert post(client, settings, csrf=inbox(client)["csrf"], **fields).json["ok"]
    sign_in(client, "user-1")
    path = submit(client, description="import https://example.com/recipes/dinner?foo=bar for abc@example.com")
    assert not latest()["comments"]
    assert set(requests[0][1]) == {"import_link", "shopping"}
    assert "example.com" not in json.dumps(requests)
    assert latest()["agent"]["draft"] == FIRST_REPLY
    customer = client.get(path + "/thread").json["html"]
    assert "Private draft" not in customer and FIRST_REPLY not in customer
    sign_in(client, "admin-1")
    staff = client.get(path + "/thread?view=admin").json["html"]
    assert "Private draft" in staff and FIRST_REPLY in staff
    fields["mode"] = "off"
    assert post(client, settings, csrf=inbox(client)["csrf"], **fields).json["ok"]
    sign_in(client, "user-1")
    submit(client)
    assert "agent" not in latest() and len(requests) == 1 and len(staff_alerts(client)) == 1


@pytest.mark.parametrize("legacy", [False, True])
def test_human_reply_wins_while_model_is_running(support, monkeypatch, legacy):
    client, requests = support
    path = LEGACY if legacy else submit(client)
    sign_in(client, "admin-1")
    assert post(client, path + "/admin", action="note", support_comment="Staff only secret").json["ok"]
    started, proceed = Event(), Event()

    def slow(context, options):
        requests.append((context, options))
        started.set()
        proceed.wait(30)
        return answer(NEXT_REPLY), "model", {}

    monkeypatch.setattr(agent, "_generate", slow)
    with ThreadPoolExecutor() as pool:
        result = pool.submit(tickets.add_feedback_comment, make_user("user-1", "a@example.com"),
                             latest()["feedback_id"], "What if that fails?")
        assert started.wait(15)
        try:
            assert post(client, path + "/admin", action="reply", support_comment="Staff reply").json["ok"]
        finally:
            proceed.set()
        assert result.result()["ok"]
    assert "Staff only secret" not in json.dumps(requests)
    assert not agent.can_follow_up(latest())
    assert len(latest().get("agent", {}).get("steps", [])) == (0 if legacy else 1)
    assert latest()["status"] == "Awaiting Support"
