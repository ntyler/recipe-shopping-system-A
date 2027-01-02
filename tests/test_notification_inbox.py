"""In-app notifications share the existing ticket store and read positions."""
from PushShoppingList.services import feedback_service as tickets
from test_feedback_threads import desk, latest, post, sign_in, submit_guided, BASE


API = "/api/notifications"


def inbox(client, query=""):
    response = client.get(API + "?limit=10" + query)
    assert response.status_code == 200 and "no-store" in response.cache_control.to_header()
    return response.json


def mark(client, snapshot, ids=None):
    return client.post(API, json={"ids": snapshot["unread_ids"] if ids is None else ids},
                       headers={"X-CSRF-Token": snapshot["csrf"]})


def test_customer_snapshot_history_filters_and_permissions(desk):
    client, _ = desk
    first = inbox(client)
    assert first["unread_count"] == 1 and first["views"] == ["mine"]
    assert first["items"][0]["reference"] == "RSL-FB-1001"
    assert inbox(client)["items"] == first["items"]
    assert not latest()["notifications"][0]["read_at"]
    assert client.post(API, json={"ids": first["unread_ids"]}).status_code == 403
    sign_in(client, "user-2")
    other = inbox(client)
    assert not other["items"]
    assert mark(client, other, first["unread_ids"]).status_code == 404
    sign_in(client, "admin-1")
    assert post(client, "admin", action="note", support_comment="private content").json["ok"]
    assert post(client, "admin", action="reply", support_comment="Follow up").json["ok"]
    sign_in(client, "user-1")
    assert mark(client, first).json["ok"]
    assert mark(client, first).json["ok"]
    data = inbox(client, "&state=unread&search=fb-1001")
    assert len(data["items"]) == data["unread_count"] == 1
    assert data["items"][0]["title"] == "Support replied"
    assert data["unread_tickets"] == {"mine": {"FB-1001": latest()["updated_at"]}, "admin": {}}
    rows = client.get("/feedback/rows?mine=FB-1001&admin=FB-1001").json["rows"]
    assert len(rows) == 1 and rows[0]["view"] == "mine" and "private content" not in rows[0]["html"]
    assert data["total"] == 2 and "private content" not in str(data)
    assert inbox(client, "&state=read&search=button")["items"][0]["id"] == first["items"][0]["id"]
    assert inbox(client, "&view=admin")["matches"] == 0
    assert mark(client, data).json["ok"]
    assert not inbox(client)["unread_count"] and len(inbox(client)["items"]) == 2
    assert "data-unread" not in client.get(BASE + "thread").json["html"]
    with client.session_transaction() as session:
        session.clear()
    assert client.get(API).status_code == 401


def test_agent_individual_reads_assignments_and_late_replies(desk):
    client, _ = desk
    assert post(client, "comment", commentText="One").json["ok"]
    sign_in(client, "admin-1")
    data = inbox(client)
    assert data["unread_count"] == 2 and data["views"] == ["admin"]
    assert mark(client, data, [data["items"][0]["id"]]).json["ok"]
    assert inbox(client, "&state=unread")["items"][0]["title"] == "New support ticket"
    assert "data-unread" in client.get(BASE + "thread?view=admin").json["html"]
    assert post(client, "admin", action="details", assigned_to="admin-2").json["ok"]
    assert inbox(client)["unread_count"] == 1
    sign_in(client, "user-1")
    assert post(client, "comment", commentText="Two").json["ok"]
    sign_in(client, "admin-1")
    assert post(client, "mark-read", view="admin", through="2").json["ok"]
    assert inbox(client)["unread_count"] == 1
    sign_in(client, "admin-2")
    agent = inbox(client)
    assert agent["unread_count"] == 4
    assert inbox(client, "&search=assigned")["matches"] == 1
    assert mark(client, agent, data["unread_ids"]).status_code == 404
    assert mark(client, agent).json["ok"]
    assert "data-unread" not in client.get(BASE + "thread?view=admin").json["html"]
    sign_in(client, "admin-1")
    assert inbox(client)["unread_count"] == 1


def submit_admin_ticket(client):
    # The desk fixture starts with one unrelated legacy ticket.
    tickets.save_feedback_payload({"feedback": []})
    sign_in(client, "admin-1")
    assert submit_guided(client).json["feedback_id"] == "FB-1001"


def test_one_account_opposite_roles_and_snapshot_reads(desk):
    client, _ = desk
    submit_admin_ticket(client)
    first = inbox(client)
    assert [(e["view"], e["topic"]) for e in first["items"]] == [("admin", "new_tickets")]
    assert post(client, "mark-read", view="admin", through="1").json["ok"]
    assert inbox(client)["unread_count"] == 0

    assert post(client, "admin", action="reply", support_comment="Please retry", view="mine").json["ok"]
    reply = inbox(client)
    assert reply["unread_count"] == 1
    assert reply["items"][0]["topic"] == "support_replies"
    assert reply["unread_tickets"] == {"mine": {"FB-1001": latest()["updated_at"]}, "admin": {}}
    through = latest()["notifications"][-1]["notification_id"]
    assert "data-unread" not in client.get(BASE + "thread?view=admin").json["html"]
    assert "data-unread" in client.get(BASE + "thread?view=mine").json["html"]
    assert post(client, "mark-read", view="admin", through="1").json["ok"]
    assert inbox(client)["unread_ids"] == reply["unread_ids"]
    assert post(client, "admin", action="note", support_comment="Private note").json["ok"]
    assert "Private note" not in client.get(BASE + "thread?view=mine").json["html"]
    assert inbox(client)["total"] == 2

    assert post(client, "comment", commentText="Still broken", view="admin").json["ok"]
    both = inbox(client)
    assert both["unread_count"] == 2 and set(both["views"]) == {"admin", "mine"}
    assert both["items"][0]["topic"] == "customer_replies"
    assert both["items"][0]["view"] == "admin"
    assert len(set(both["unread_ids"])) == 2
    assert post(client, "mark-read", view="mine", through=through).json["ok"]
    assert inbox(client)["unread_ids"] == [both["items"][0]["id"]]
    assert post(client, "mark-read", view="admin", through="2").json["ok"]
    assert inbox(client)["unread_count"] == 0

    assert post(client, "admin", action="details", status="In Progress").json["ok"]
    assert post(client, "admin", action="details", status="Resolved", resolution_notes="Fixed").json["ok"]
    assert post(client, "reopen").json["ok"]
    assert submit_guided(client, subject="Another question").json["ok"]
    data = inbox(client, "&state=unread")
    assert [(e["view"], e["topic"]) for e in data["items"]] == [
        ("admin", "new_tickets"), ("admin", "reopened"),
        ("mine", "resolutions"), ("mine", "ticket_status"),
    ]
    assert mark(client, data, [data["items"][2]["id"]]).json["ok"]
    with client.session_transaction() as session:
        session.clear()
    sign_in(client, "admin-1")
    remaining = inbox(client)
    assert remaining["unread_count"] == 3
    assert mark(client, remaining).json["ok"]
    assert inbox(client)["unread_count"] == 0
    sign_in(client, "admin-2")
    assert inbox(client)["unread_count"] == 4


def test_legacy_own_actions_remain_suppressed_on_an_existing_ticket(desk):
    client, _ = desk
    payload = tickets.load_feedback_payload()
    ticket = payload["feedback"][0]
    ticket["user"]["user_id"] = "admin-1"
    ticket["timeline"][0]["actorUid"] = "admin-1"
    notice = ticket["notifications"][0]
    notice["user_id"] = "admin-1"
    for role, event in [("user", "User Comment Added"), ("support", "Support Update Added")]:
        ticket["timeline"].append(dict(ticket["timeline"][0], event=event, actorType=role,
                                       timestamp=notice["created_at"]))
    tickets.save_feedback_payload(payload)
    sign_in(client, "admin-1")
    assert inbox(client)["total"] == 0
    assert post(client, "admin", action="reply", support_comment="Current reply").json["ok"]
    assert post(client, "comment", commentText="Current question").json["ok"]
    assert inbox(client)["total"] == 2
    assert post(client, "mark-read", view="admin", through="2").json["ok"]
    assert inbox(client)["unread_count"] == 2
    assert post(client, "mark-read", view="admin", through="3").json["ok"]
    assert inbox(client, "&state=unread")["items"][0]["view"] == "mine"
    assert mark(client, inbox(client)).json["ok"]
    assert latest()["notifications"][0] == notice
    assert inbox(client)["total"] == 2


def test_role_metadata_cannot_grant_admin_access_or_backfill_after_promotion(desk):
    client, _ = desk
    tickets.save_feedback_payload({"feedback": []})
    assert submit_guided(client, view="admin", recipientView="admin").json["ok"]
    assert post(client, "comment", commentText="From customer", recipientView="admin").json["ok"]
    assert inbox(client)["total"] == 0

    users = tickets.accounts.load_users()
    owner = next(u for u in users["users"] if u["user_id"] == "user-1")
    owner["admin_access_enabled"] = True
    tickets.accounts.save_users(users)
    assert inbox(client)["total"] == 0
    assert post(client, "comment", commentText="Now in both roles").json["ok"]
    queue = inbox(client)
    assert [e["topic"] for e in queue["items"]] == ["customer_replies"]
    assert post(client, "admin", action="reply", support_comment="Customer-visible").json["ok"]

    owner["admin_access_enabled"] = False
    tickets.accounts.save_users(users)
    assert inbox(client)["views"] == ["mine"]
    assert client.get(BASE + "thread?view=admin").status_code == 404
    assert post(client, "mark-read", view="admin", through="3").status_code == 422
    assert mark(client, queue).status_code == 404
    assert inbox(client)["unread_count"] == 1


def test_admin_owner_mutes_are_independent_and_self_assignment_stays_silent(desk):
    client, _ = desk
    submit_admin_ticket(client)
    assert save_preferences(client, support_replies=False, reopened=False, new_tickets=False).json["ok"]
    assert post(client, "admin", action="details", assigned_to="admin-1").json["ok"]
    assert post(client, "admin", action="reply", support_comment="No alert").json["ok"]
    assert post(client, "comment", commentText="Please help").json["ok"]
    assert post(client, "admin", action="details", status="Resolved").json["ok"]
    assert post(client, "reopen").json["ok"]
    assert submit_guided(client, subject="Another issue").json["ok"]
    assert save_preferences(client, support_replies=True, reopened=True, new_tickets=True).json["ok"]
    assert [e["topic"] for e in inbox(client)["items"]] == ["resolutions", "customer_replies", "new_tickets"]
    sign_in(client, "admin-2")
    assert inbox(client)["unread_count"] == 4


def test_legacy_staff_positions_and_dual_roles_stay_independent(desk):
    client, _ = desk
    payload = tickets.load_feedback_payload()
    ticket = payload["feedback"][0]
    ticket["user"]["user_id"] = "admin-1"
    ticket["staff_read"] = {"admin-1": 1}
    tickets.save_feedback_payload(payload)
    sign_in(client, "admin-2")
    assert post(client, "admin", action="details", assigned_to="admin-1", status="Resolved").json["ok"]
    sign_in(client, "admin-1")
    data = inbox(client)
    assert data["unread_count"] == 2 and data["views"] == ["admin", "mine"]
    assert inbox(client, "&view=admin")["items"][0]["title"] == "Ticket assigned to you"
    assert post(client, "mark-read", view="admin", through="2").json["ok"]
    assert inbox(client)["unread_count"] == 1
    assert inbox(client, "&state=unread")["items"][0]["view"] == "mine"


def test_paging_and_mark_all_include_older_updates_but_exclude_new_arrivals(desk):
    client, _ = desk
    payload = tickets.load_feedback_payload()
    ticket = payload["feedback"][0]
    for n in range(100):
        tickets.append_user_notification(ticket, f"Update {n}")
    tickets.save_feedback_payload(payload)
    page = inbox(client)
    assert page["matches"] == page["unread_count"] == 101
    assert len(page["recent"]) == 6 and len(page["items"]) == 10
    assert client.get(API + "?limit=20").json["items"][:10] == page["items"]
    assert mark(client, page, [page["unread_ids"][0], "x" * 32]).status_code == 404
    assert inbox(client)["unread_count"] == 101
    sign_in(client, "admin-1")
    assert post(client, "admin", action="reply", support_comment="Late reply").json["ok"]
    sign_in(client, "user-1")
    assert mark(client, page).json["ok"]
    assert inbox(client)["unread_count"] == 1
    assert inbox(client, "&state=read")["matches"] == 101


def test_inbox_storage_failure_is_recoverable(desk, monkeypatch):
    client, _ = desk
    page = inbox(client)
    with monkeypatch.context() as patch:
        def unavailable():
            raise tickets.FeedbackUnavailable()
        patch.setattr(tickets, "load_feedback_payload", unavailable)
        assert client.get(API).status_code == 503
        assert mark(client, page).status_code == 503
    assert inbox(client)["unread_count"] == 1


def save_preferences(client, **patch):
    token = inbox(client)["csrf"]
    return client.post(API + "/preferences", json={"preferences": patch}, headers={"X-CSRF-Token": token})


def test_preferences_are_role_scoped_and_protected(desk):
    client, _ = desk
    settings = inbox(client)["preferences"]
    assert {p["key"] for p in settings} == {"support_replies", "ticket_status", "resolutions", "recipe_pdfs",
                                            "imports", "menu_updates", "budget_alerts", "spending_summary_failures", "summary_email_failures",
                                            "summary_email_push_failures", "pantry_keep_history",
                                            "meal", "price", "scan",
                                            "handoff", "activity"}
    assert all(p["enabled"] and p["view"] == "mine" for p in settings)
    assert client.post(API + "/preferences", json={"preferences": {"ticket_status": False}}).status_code == 403
    assert save_preferences(client, assignments=False, ticket_status=False).status_code == 400
    assert save_preferences(client, ticket_status="no").status_code == 400
    assert save_preferences(client, unknown=True).status_code == 400
    assert inbox(client)["preferences"] == settings
    assert client.get(API + "?topic=customer_replies").status_code == 400
    assert save_preferences(client, support_replies=False).json["ok"]
    sign_in(client, "user-2")
    assert inbox(client)["preferences"] == settings
    sign_in(client, "admin-1")
    staff = {p["key"] for p in inbox(client)["preferences"]}
    assert staff == {p["key"] for p in settings} | {"new_tickets", "customer_replies", "assignments", "reopened"}
    with client.session_transaction() as session:
        session.clear()
    assert client.post(API + "/preferences").status_code == 401


def test_muting_only_affects_future_notices_and_leaves_delivery_hooks_alone(desk):
    client, deliveries = desk
    before = inbox(client)
    assert save_preferences(client, support_replies=False, resolutions=False).json["ok"]
    sign_in(client, "admin-1")
    assert post(client, "admin", action="reply", support_comment="Muted for the owner").json["ok"]
    assert post(client, "admin", action="details", status="Resolved", resolution_notes="Done").json["ok"]
    assert len(deliveries) == 2
    sign_in(client, "user-1")
    assert inbox(client)["items"] == before["items"]
    assert len(latest()["notifications"]) == 1
    assert mark(client, before).json["ok"]
    assert "data-unread" not in client.get(BASE + "thread").json["html"]
    assert post(client, "reopen").json["ok"]
    assert save_preferences(client, support_replies=True, resolutions=True).json["ok"]
    assert inbox(client)["total"] == 1
    sign_in(client, "admin-1")
    assert post(client, "admin", action="reply", support_comment="One event despite status change").json["ok"]
    assert post(client, "admin", action="details", status="Resolved").json["ok"]
    assert post(client, "admin", action="details", status="Closed").json["ok"]
    sign_in(client, "user-1")
    data = inbox(client)
    assert data["counts"] == {"all": 4, "read": 1, "unread": 3}
    assert [row["topic"] for row in data["items"][:3]] == ["ticket_status", "resolutions", "support_replies"]
    filtered = inbox(client, "&topic=support_replies")
    assert filtered["counts"] == {"all": 1, "read": 0, "unread": 1}
    assert filtered["unread_count"] == 3
    assert mark(client, data).json["ok"]


def test_staff_opt_out_preserves_cursor_positions_and_other_agents_inbox(desk):
    client, _ = desk
    sign_in(client, "admin-2")
    first = inbox(client)
    disabled = dict(new_tickets=False, customer_replies=False, assignments=False, reopened=False)
    assert save_preferences(client, **disabled).json["ok"]
    sign_in(client, "user-1")
    assert submit_guided(client).json["ok"]
    assert post(client, "comment", commentText="I still need help").json["ok"]
    sign_in(client, "admin-1")
    assert post(client, "admin", action="details", assigned_to="admin-2", status="Resolved").json["ok"]
    sign_in(client, "user-1")
    assert post(client, "reopen").json["ok"]
    sign_in(client, "admin-2")
    assert inbox(client)["items"] == first["items"]
    assert mark(client, first).json["ok"]
    assert "data-unread" not in client.get(BASE + "thread?view=admin").json["html"]
    assert save_preferences(client, **dict.fromkeys(disabled, True)).json["ok"]
    assert inbox(client)["total"] == 1
    sign_in(client, "user-1")
    assert post(client, "comment", commentText="A new reply").json["ok"]
    sign_in(client, "admin-2")
    assert post(client, "mark-read", view="admin", through="4").json["ok"]
    assert inbox(client)["unread_count"] == 1
    assert post(client, "mark-read", view="admin", through="5").json["ok"]
    assert inbox(client)["unread_count"] == 0
    sign_in(client, "admin-1")
    assert inbox(client)["unread_count"] == 5
