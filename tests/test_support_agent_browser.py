"""Real ticket submission, human handoff and support controls in Settings."""
import json
import os
from pathlib import Path

from PushShoppingList.services import feedback_service as tickets, support_agent as agent
from PushShoppingList.services import user_account_service as accounts
from test_ingredient_image_lightbox import run_browser
from test_rules_editor import rules_app


def test_autonomous_ticket_workflow(rules_app, tmp_path, monkeypatch, firebase_web_config_stub):
    monkeypatch.setattr(tickets, "FEEDBACK_FILE", tmp_path / "feedback.json")
    monkeypatch.setattr(accounts, "ADMIN_EMAIL", "user-a@example.com")
    monkeypatch.setattr(accounts, "SUPPORT_ADMIN_EMAILS", {"user-a@example.com"})
    tickets.save_feedback_payload({"feedback": [{
        "feedback_id": "FB-1001", "user": {"user_id": "user-b", "display_name": "Customer"},
        "feedback_type": "Recipe Issue", "subject": "Recipe imports", "description": "I need help with imports.",
        "status": "Awaiting Support", "admin_notes": "Which import method are you using?",
        "created_at": "2026-02-01T10:00:00Z", "updated_at": "2026-02-02T10:00:00Z",
    }]})
    progress_questions = []

    def generate(context, references):
        turns = context["conversation"]
        reply = ("For the link you mentioned, use Website URL under Import → Recipes."
                 if len(turns) > 1 else "Choose Website URL under Import → Recipes, then paste the recipe link.")
        if turns[-1]["text"] == "Where can I see its progress?":
            progress_questions.append(turns)
            if len(progress_questions) == 1:
                return {"action": "escalate"}, "support-model", {}
            if len(progress_questions) == 2:
                return {"action": "reply", "reply": "Send me your password.", "confidence": "high"}, "support-model", {}
            reply = "Check the progress of your website import in Settings → Job Activity."
        return {"action": "reply", "reply": reply, "confidence": "high"}, "support-model", {"totalTokens": 120}

    monkeypatch.setattr(agent, "_generate", generate)
    cookies = {}
    for uid in ("user-a", "user-b"):
        client = rules_app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = uid
        cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
        cookies[uid] = dict(name=cookie.key, value=cookie.value)
    scenario = Path(__file__).with_name("browser") / "support_agent.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(scenario.resolve()))})", {
        "cookies": cookies, "screens": os.getenv("SUPPORT_AGENT_QA"),
    }, timeout=240)
    assert result["errors"] == []
    assert len(progress_questions) == 3 and all(turns == progress_questions[0] for turns in progress_questions)
    legacy, record = tickets.load_feedback_payload()["feedback"]
    assert legacy["agent"]["state"] == "active" and len(legacy["agent"]["steps"]) == 2
    assert not legacy["assigned_to"] and agent.can_follow_up(legacy)
    assert record["assigned_to"] == "user-a" and record["agent"]["state"] == "human"
    assert agent.settings(tickets.load_feedback_payload())["mode"] == "draft"
