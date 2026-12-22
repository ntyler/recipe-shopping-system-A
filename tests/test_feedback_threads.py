"""End-to-end ticket permissions, role-specific views and lifecycle."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json

import pytest

from PushShoppingList.app import create_app
from PushShoppingList.services import feedback_service as tickets
from PushShoppingList.services import user_account_service as accounts
from test_feedback_mark_read_route import configure_feedback, sign_in, make_user

HEADERS = {"X-Requested-With": "XMLHttpRequest", "X-Feedback-Workspace": "tickets"}
BASE = "/feedback/FB-1001/"


@pytest.fixture
def desk(tmp_path, monkeypatch):
    configure_feedback(monkeypatch, tmp_path)
    users = accounts.load_users()
    users["users"].append(dict(make_user("admin-2", "agent@example.com"),
                               first_name="Robin", admin_access_enabled=True))
    accounts.save_users(users)
    events = []
    monkeypatch.setattr(tickets, "queue_support_notification", lambda ticket, event: events.append((ticket, event)))
    client = create_app().test_client()
    sign_in(client, "user-1")
    return client, events


def post(client, endpoint, **fields):
    return client.post(BASE + endpoint, data=fields, headers=HEADERS)


def latest():
    return tickets.load_feedback_payload()["feedback"][0]


def submit_guided(client, **fields):
    return client.post("/feedback/submit", headers=HEADERS, data={
        "intake_version": "1", "feedback_type": "Bug Report", "subject": "List refresh",
        "description": "The list is blank.", "scope": "Just me",
        "effect": "I cannot complete a specific task", **fields,
    })


def test_guided_ticket_staff_details_and_priority(desk):
    client, _ = desk
    result = submit_guided(
        client, steps="Open <b>List</b>", expected="Milk", actual="Blank page",
        priority="Critical", suggested_priority="Critical", user_id="admin-1",
        include_diagnostics="yes", browser="Firefox", platform="Linux", device="Computer",
        page="Shopping Lists", captured_at="2026-12-22T10:31:22.123Z", cookie="secret",
    ).json
    assert result["ok"] and result["display_id"] == "RSL-" + result["feedback_id"]
    assert result["admin_row"] is None and "Firefox" not in result["row"]
    record = tickets.load_feedback_payload()["feedback"][-1]
    intake = record["intake"]
    assert record["user"]["user_id"] == "user-1"
    assert record["priority"] == "Normal" and intake["suggested_priority"] == "High"
    assert intake["technical"]["browser"] == "Firefox" and "cookie" not in intake["technical"]
    path = "/feedback/" + result["feedback_id"]
    assert "Firefox" not in client.get(path + "/thread").json["html"]
    assert client.get(path + "/thread?view=admin").status_code == 404
    sign_in(client, "admin-1")
    html = client.get(path + "/thread?view=admin").json["html"]
    assert "Firefox" in html and "Suggested Priority" in html
    assert "Open &lt;b&gt;List&lt;/b&gt;" in html
    assert "Expected Behavior" in html and "Actual Behavior" in html
    assert client.post(path + "/admin", headers=HEADERS, data={"action":"details", "priority":"Low"}).json["ok"]
    changed = tickets.load_feedback_payload()["feedback"][-1]
    assert changed["priority"] == "Low" and changed["intake"] == intake
    assert changed["timeline"][-1]["event"] == "Priority Changed"


@pytest.mark.parametrize("fields", [
    {"scope":""}, {"effect":"urgent"}, {"frequency":"rare"}, {"feature":"x" * 161},
    {"feedback_type":"Recipe Issue", "source_url":"javascript:alert(1)"},
    {"include_diagnostics":"yes", "platform":"full user agent"},
    {"subject":" "}, {"description":" "}, {"intake_version":"unknown"},
])
def test_invalid_guided_fields_do_not_save(desk, fields):
    client, _ = desk
    original = tickets.FEEDBACK_FILE.read_bytes()
    response = submit_guided(client, **fields)
    assert response.status_code == 422 and response.json["errors"]
    assert tickets.FEEDBACK_FILE.read_bytes() == original


@pytest.mark.parametrize("kind", tickets.FEEDBACK_TYPES)
def test_guided_categories_ignore_irrelevant_fields_and_opted_out_diagnostics(desk, kind):
    client, _ = desk
    result = submit_guided(client, feedback_type=kind, browser="Chrome", item="Milk",
                           effect="This is a minor inconvenience").json
    assert result["ok"]
    record = tickets.load_feedback_payload()["feedback"][-1]
    assert record["feedback_type"] == kind
    intake = record["intake"]
    assert not intake["technical"]
    assert ("item" in intake["details"]) == (kind == "Pantry Issue")
    assert bool(intake["impact"]) == (kind not in {"Feature Request", "General Feedback", "Store Request"})
    assert intake["suggested_priority"] == ("Normal" if kind in {"General Feedback", "Store Request"} else "Low")


def test_private_note_is_invisible_to_owner_and_other_users(desk):
    client, notifications = desk
    sign_in(client, "admin-1")
    old = latest()
    response = post(client, "admin", **{
        "action": "note", "support_comment": "Restricted private content",
        "status": "Closed", "priority": "Critical",
        "admin_attachment": (BytesIO(b"restricted"), "staff-only.txt"),
    })
    assert response.json["ok"]
    current = latest()
    for key in ("status", "priority", "updated_at", "timeline", "notifications"):
        assert current[key] == old[key]
    assert not notifications
    private = current["comments"][0]["attachments"][0]
    url = BASE + "attachments/" + private["attachment_id"]
    sign_in(client, "admin-2")
    admin = client.get(BASE + "thread?view=admin")
    assert "Restricted private content" in admin.json["html"]
    assert "staff-only.txt" in admin.json["html"]
    assert "<dt>Attachments</dt><dd>1</dd>" in admin.json["row"]
    assert client.get(url).data == b"restricted"
    assert client.get(url + "?preview=document").mimetype == "text/plain"
    sign_in(client, "user-1")
    assert client.get(BASE + "thread?view=admin").status_code == 404
    assert client.get(url).status_code == client.get(url + "?preview=document").status_code == 404
    page = client.get(BASE + "thread")
    assert page.status_code == 200 and "no-store" in page.headers["Cache-Control"]
    public = json.dumps(tickets.feedback_dashboard_for_user(make_user("user-1", "user1@example.com")))
    assert "Looking into it." in page.json["html"]
    assert "<dt>Attachments</dt><dd>0</dd>" in page.json["row"]
    assert "Looking into it." not in page.json["row"]
    for secret in ("Restricted private content", "staff-only.txt", private["attachment_id"], private["path"]):
        assert secret not in page.get_data(as_text=True) + public
    assert post(client, "admin", **{"action":"note", "support_comment":"Private"}).status_code >= 400
    sign_in(client, "user-2")
    assert client.get(BASE + "thread").status_code == 404
    assert not post(client, "comment", commentText="Not mine").json["ok"]


def test_assignment_reply_resolution_and_reopen(desk):
    client, events = desk
    sign_in(client, "admin-1")
    def manage(**fields):
        return post(client, "admin", **{"action":"details", **fields}).json["ok"]
    assert not manage(assigned_to="user-2")
    assert manage(assigned_to="admin-1", status="In Progress", priority="High")
    assert manage(assigned_to="admin-2")
    assert latest()["assigned_name"] == "Robin"
    assert not post(client, "admin", **{"action":"reply"}).json["ok"]
    assert post(client, "admin", **{"action":"reply", "admin_attachment":(BytesIO(b"a"), "a.txt")}).json["ok"]
    assert latest()["status"] == "Awaiting Customer"
    assert latest()["comments"][-1]["attachments"][0]["original_name"] == "a.txt"
    assert len(events) == 1
    sign_in(client, "user-1")
    assert not post(client, "comment", commentText=" ").json["ok"]
    assert post(client, "comment", attachment=(BytesIO(b"details"), "facts.txt")).json["ok"]
    assert latest()["status"] == "Awaiting Support"
    sign_in(client, "admin-2")
    assert manage(status="Resolved", resolution_notes="Restored <b>sync</b>")
    sign_in(client, "user-1")
    html = client.get(BASE + "thread").json["html"]
    assert html.count("Restored &lt;b&gt;sync&lt;/b&gt;") == 1
    html = html.split('class="desk-log"', 1)[1]
    assert html.index("Looking into it.") < html.index("a.txt") < html.index("facts.txt") < html.index("Restored")
    assert "agent@example.com" not in html
    assert post(client, "reopen").json["ok"]
    assert latest()["status"] == "Reopened"
    view = tickets.feedback_view(latest(), make_user("user-1", "user1@example.com"))
    assert [step["status"] for step in view["workflow"]][-4:] == [
        "Awaiting Customer", "Awaiting Support", "Resolved", "Reopened",
    ]
    assert view["file_count"] == 2
    sign_in(client, "admin-1")
    assert manage(status="Closed")
    sign_in(client, "user-1")
    assert not post(client, "reopen").json["ok"]
    assert not post(client, "comment", commentText="can't post").json["ok"]
    assert "This ticket is closed." in client.get(BASE + "thread").json["html"]


def test_unread_positions_are_scoped_to_recipient_and_displayed_snapshot(desk):
    client, events = desk
    sign_in(client, "admin-1")
    assert post(client, "mark-read", view="admin", through="1").json["ok"]
    assert post(client, "admin", **{"action":"reply", "support_comment":"A new question"}).json["ok"]
    assert len(events) == 1
    assert "comments" not in events[0][0]
    assert latest()["staff_read"] == {"admin-1":1}
    sign_in(client, "user-1")
    assert post(client, "mark-read", through="notice-1").json["ok"]
    assert not latest()["notifications"][-1]["read_at"]
    assert not post(client, "mark-read", view="admin", through="1").json["ok"]
    assert post(client, "comment", commentText="Here is the answer").json["ok"]
    sign_in(client, "admin-1")
    assert "data-unread" in client.get(BASE + "thread?view=admin").json["html"]
    assert post(client, "mark-read", view="admin", through="2").json["ok"]
    assert "data-unread" not in client.get(BASE + "thread?view=admin").json["html"]
    sign_in(client, "admin-2")
    assert "data-unread" in client.get(BASE + "thread?view=admin").json["html"]


def test_parallel_replies_and_normalization_are_lossless(desk):
    customer = make_user("user-1", "user1@example.com")
    def reply(n):
        return tickets.add_feedback_comment(customer, "FB-1001", f"message {n}")["ok"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert all(pool.map(reply, range(8)))
    record = latest()
    assert tickets.normalize_feedback_record(record) == record
    assert len({c["commentId"] for c in record["comments"]}) == 8
    assert {c["commentText"] for c in record["comments"]} == {f"message {n}" for n in range(8)}
    assert tickets.feedback_view(record, customer)["messages"][1]["body"] == "Looking into it."


def test_unreadable_ticket_store_cannot_be_overwritten(desk):
    client, _ = desk
    truncated = b'{"feedback": ['
    tickets.FEEDBACK_FILE.write_bytes(truncated)
    assert tickets.feedback_dashboard_for_user(None)["unavailable"]
    assert client.get(BASE + "thread").status_code == 503
    response = client.post("/feedback/submit", headers=HEADERS, data={
        "feedback_type": "Bug Report", "subject": "Cannot sync", "description": "Test"
    })
    assert response.status_code == 503
    assert tickets.FEEDBACK_FILE.read_bytes() == truncated
