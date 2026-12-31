"""Support routing, private context and notification boundaries."""
import json
from io import BytesIO
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from PushShoppingList.services import feedback_service as tickets, support_agent as agent
from test_feedback_threads import desk, HEADERS, sign_in
from test_feedback_mark_read_route import make_user
from test_notification_inbox import inbox


@pytest.fixture
def support(desk, monkeypatch):
    client, events = desk
    requests = []

    def select(context, options):
        requests.append((context, options))
        key = "import_failed" if context["previous_steps"] else "import_link"
        return {"topic": key, "confidence": "high"}, "support-model", {"totalTokens": 42, "rawCostUsd": 0.001}

    monkeypatch.setattr(agent, "available", lambda: True)
    monkeypatch.setattr(agent, "_select", select)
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
    assert "Website URL" in client.get(path + "/thread").json["html"]
    assert inbox(client)["items"][0]["title"] == "AI assistant replied"
    assert not staff_alerts(client)
    assert post(client, path + "/comment", commentText="That failed. What next?").json["ok"]
    assert requests[-1][0]["previous_steps"] == ["import_link"]
    assert not staff_alerts(client)
    assert post(client, path + "/comment", commentText="Still broken").json["ok"]
    record = latest()
    assert len(requests) == 2
    assert record["status"] == "Awaiting Support" and record["agent"]["reason"] == "limit"
    assert [e["title"] for e in staff_alerts(client)] == ["Human support needed"]
    assert "troubleshooting limit" not in client.get(path + "/thread").json["html"]
    sign_in(client, "admin-1")
    html = client.get(path + "/thread?view=admin").json["html"]
    assert "troubleshooting limit" in html and "Import a recipe link" in html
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


@pytest.mark.parametrize("choice", [None, {"topic": "invented", "confidence": "high"},
                                    {"topic": "shopping", "confidence": "low"}, TimeoutError()])
def test_invalid_or_failed_completion_never_generates_public_text(support, monkeypatch, choice):
    client, _ = support

    def select(*args):
        if isinstance(choice, Exception):
            raise choice
        return choice, "model", {}
    monkeypatch.setattr(agent, "_select", select)
    submit(client)
    assert not latest()["comments"] and len(staff_alerts(client)) == 1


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
    assert requests[0][0]["latest_reply"] == question and len(requests) == 1
    assert "Private staff text" not in json.dumps(requests) and "Old staff reply" not in json.dumps(requests)
    assert latest()["agent"]["steps"] == ["import_link"] and latest()["status"] == "Awaiting Customer"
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
    assert "Private draft" not in client.get(path + "/thread").json["html"]
    sign_in(client, "admin-1")
    assert "Private draft" in client.get(path + "/thread?view=admin").json["html"]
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
        return {"topic": "import_failed", "confidence": "high"}, "model", {}

    monkeypatch.setattr(agent, "_select", slow)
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
