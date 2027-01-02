"""Finish a single purchase over several approvals, without depending on live stock."""
import base64
from collections import Counter
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
import os
from pathlib import Path

import pytest
from flask import session

from PushShoppingList.services import pantry_service as pantry, receipt_storage as storage
from PushShoppingList.services import pantry_receipts, shopping_workspace
from test_pantry_receipts import UPLOAD, HEADERS, run_browser
from test_pantry_workspace import inventory, VIEW
from test_receipt_fragments import photo, reopen
from test_receipt_photos import A, B, C, D, E, F, PAGES, image, mock_ocr, commit
from test_receipt_storage import bucket, choose
from test_rules_editor import rules_app


def start(client, monkeypatch, n=1, pages=PAGES):
    mock_ocr(monkeypatch, pages)
    rid = photo(client, n).get_json()["receipt_id"]
    assert commit(client, rid).status_code == 200
    return rid


def request_part(client, pages, choice=""):
    return client.post(UPLOAD, headers=HEADERS, data={
        "photo_choice": choice, "receipt_file": [(BytesIO(image(i)), "page.png") for i in pages]})


def compare(client, *pages):
    result = request_part(client, pages)
    assert result.status_code == 409 and "receipt_id" not in result.get_json()
    assert "raw_line" not in result.text and "file_digest" not in result.text
    return result.get_json()["duplicate"]["extension"]


def extend(client, *pages):
    plan = compare(client, *pages)
    result = request_part(client, pages, "extend-"+plan["confirmation"])
    assert result.status_code == 200 and not result.get_json()["duplicate"]
    return result.get_json()["receipt_id"]


@pytest.mark.parametrize("mode", ["local", "cloud", "history"])
def test_separate_approvals_preserve_purchase_snapshots_and_originals(rules_app, inventory, bucket, monkeypatch, mode):
    choose(inventory, mode)
    rid = start(inventory, monkeypatch)
    plan = compare(reopen(rules_app), 2)
    assert (plan["source"], plan["previous"], plan["skipped"], plan["new_count"]) == (rid, 3, 2, 2)
    assert len(bucket.puts) == (2 if mode == "cloud" else 0)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        started = pantry.receipt_history_record(rid)["created_at"]
        prior = [x for x in pantry.load_pantry_inventory()["items"] if x.get("source_receipt_id") == rid]
        pantry.update_pantry_item_lifecycle_action(prior[0]["id"], "mark_used")
        pantry.delete_pantry_items([x["id"] for x in prior[1:]])
        old = pantry.load_pantry_inventory()["items"]
    for n in (2, 3):
        draft = extend(reopen(rules_app), n)
        assert extend(reopen(rules_app), n) == draft
        with rules_app.test_request_context("/"):
            session["user_id"] = "user-a"
            only, = pantry.receipt_history_for_view()
            assert only["continuation_review_id"] == draft and only["receipt_id"] == rid
            assert len(pantry.receipt_review({"receipt_id": draft})["candidates"]) == 2
        assert commit(reopen(rules_app), draft).status_code == 200
        assert commit(inventory, draft).status_code == 400
        again = photo(inventory, n)
        assert again.status_code == 409 and not again.get_json()["duplicate"].get("extension")
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        row, = pantry.load_receipt_history()["receipts"]
        assert (row["receipt_id"], row["created_at"]) == (rid, started)
        assert (row["candidate_count"], row["added_count"], row["total_item_count"]) == (7, 7, 8)
        assert row["receipt_total"] == "17.00" and row["purchase_date"] == "2026-06-28"
        items = pantry.load_pantry_inventory()["items"]
        assert len(items) == len(old)+4
        new = [x for x in items if x["id"] not in {v["id"] for v in old}]
        assert all(x["source_receipt_id"] == rid for x in new)
        assert Counter(x["source_receipt_line"] for x in new) == Counter([D, E, F, F])
        trip, = shopping_workspace.history(include_recipes=False)
        assert len(trip["lines"]) == 7 and trip["total"] == "17.00"
        if mode == "history":
            assert not storage.location(row) and not list(Path(pantry.PANTRY_RECEIPT_UPLOAD_DIR).glob("*"))
        elif mode == "cloud":
            assert storage.read_original(row).startswith(b"%PDF-")
            assert row["photo_pdf"]["frames"] == 3 and not row.get("photos")
        else:
            assert [storage.read_original(row, n) for n in (1, 2, 3)] == [image(n) for n in (1, 2, 3)]
    assert len(bucket.data) == int(mode == "cloud")
    assert len(bucket.puts) == (6 if mode == "cloud" else 0)


def test_remaining_photos_together_and_selection(rules_app, inventory, monkeypatch):
    rid = start(inventory, monkeypatch)
    plan = compare(inventory, 2, 3)
    assert plan["new_count"] == 4
    draft = extend(inventory, 2, 3)
    preview = inventory.get(VIEW+"receipts&id="+draft)
    assert b"Add 4 new items" in preview.data
    assert commit(inventory, draft, "selected", candidate_index="9").status_code == 400
    assert commit(inventory, draft, "selected", candidate_index=["0","2","3"]).status_code == 200
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        record, = pantry.load_receipt_history()["receipts"]
        assert record["added_count"] == 6 and record["candidate_count"] == 7
        assert len(record["photos"]) == 3 and record["receipt_id"] == rid
        assert Counter(x["source_receipt_line"] for x in pantry.load_pantry_inventory()["items"]
                       if x.get("source_receipt_id") == rid) == Counter([A,B.splitlines()[0],C,D,F,F])


def test_continuation_in_reverse_order(rules_app, inventory, monkeypatch):
    rid = start(inventory, monkeypatch, 3)
    for n in (2, 1):
        assert compare(inventory, n)["prepend"]
        assert commit(inventory, extend(inventory, n)).status_code == 200
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        row = pantry.receipt_history_record(rid)
        assert [storage.read_original(row,n) for n in (1,2,3)] == [image(n) for n in (1,2,3)]
        assert row["store_name"] == "Meijer" and row["receipt_total"] == "17.00"
        assert len([i for i in pantry.load_pantry_inventory()["items"] if i.get("source_receipt_id")==rid]) == 7


def test_cancel_expire_and_other_account_never_change_parent(rules_app, inventory, bucket, monkeypatch):
    choose(inventory, "cloud")
    rid = start(inventory, monkeypatch)
    saved = dict(bucket.data)
    plan = compare(inventory, 2)
    other = reopen(rules_app, "user-b")
    assert photo(other, 2, "extend-"+plan["confirmation"]).status_code == 400
    draft = extend(inventory, 2)
    assert commit(other, draft).status_code == 400
    assert commit(inventory, draft, "cancel").status_code == 200
    assert bucket.data == saved
    draft = extend(inventory, 2)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        storage.cleanup_due(pantry.load_receipt_history(), datetime.now(timezone.utc)+timedelta(hours=25))
        row, = pantry.receipt_history_for_view()
        assert row["receipt_id"] == rid and row["added_count"] == 3 and "continuation_review_id" not in row
        assert storage.read_original(row).startswith(b"%PDF-") and row["photo_pdf"]["frames"] == 1
    assert commit(inventory, draft).status_code == 400 and bucket.data == saved


def test_explicit_extension_cannot_be_replayed_for_another_file(rules_app, inventory, monkeypatch):
    rid = start(inventory, monkeypatch)
    token = "extend-" + compare(inventory, 2)["confirmation"]
    assert photo(inventory, 3, token).status_code == 400
    draft = extend(inventory, 2)
    assert commit(inventory, draft, store_name="Other Store").status_code == 400
    assert commit(inventory, draft).status_code == 200
    assert photo(reopen(rules_app), 2, token).status_code == 409
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        row, = pantry.load_receipt_history()["receipts"]
        assert row["receipt_id"] == rid and row["added_count"] == 5


def test_interrupted_final_save_recovers_without_double_credit(rules_app, inventory, bucket, monkeypatch):
    choose(inventory, "cloud")
    rid = start(inventory, monkeypatch)
    draft = extend(inventory, 2)
    original = pantry.save_receipt_history

    def interrupt(history):
        if len(history["receipts"]) == 1 and history["receipts"][0]["added_count"] == 5:
            raise OSError("Simulated interruption")
        return original(history)

    with monkeypatch.context() as patch:
        patch.setattr(pantry, "save_receipt_history", interrupt)
        with pytest.raises(OSError):
            commit(inventory, draft)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        storage.cleanup_due(pantry.load_receipt_history(), datetime.now(timezone.utc)+timedelta(hours=25))
        row, = pantry.load_receipt_history()["receipts"]
        assert row["receipt_id"] == rid and row["added_count"] == 5
        assert len([x for x in pantry.load_pantry_inventory()["items"] if x.get("source_receipt_id")==rid]) == 5
    assert commit(inventory, draft).status_code == 400 and len(bucket.data) == 1


def test_continue_while_last_page_review_is_pending(rules_app, inventory, monkeypatch):
    rid = start(inventory, monkeypatch)
    draft = extend(inventory, 2)
    join = photo(reopen(rules_app), 3).get_json()["duplicate"]
    assert join["kind"] == "continuation"
    combined = photo(inventory, 3, "combine-"+join["confirmation"]).get_json()["receipt_id"]
    assert commit(inventory, draft).status_code == 400
    assert commit(inventory, combined).status_code == 200
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        row, = pantry.load_receipt_history()["receipts"]
        assert row["receipt_id"] == rid and row["added_count"] == 7



def test_changed_photo_cannot_credit_the_purchase(rules_app, inventory, monkeypatch):
    rid = start(inventory, monkeypatch)
    draft = extend(inventory, 2)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        stored = pantry.receipt_file_for_record(pantry.receipt_history_record(draft))
        assert stored.read_bytes() == image(2)
        stored.write_bytes(image(3))
        before = pantry.load_pantry_inventory()
    assert commit(inventory, draft).status_code == 400
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert pantry.load_pantry_inventory() == before
        assert storage.read_original(pantry.receipt_history_record(rid)) == image(1)


def test_pending_join_counts_completed_photos_toward_limit(rules_app, inventory, monkeypatch):
    monkeypatch.setattr(pantry_receipts, "PHOTO_LIMIT", 2)
    start(inventory, monkeypatch)
    draft = extend(inventory, 2)
    join = photo(inventory, 3).get_json()["duplicate"]
    blocked = photo(inventory, 3, "combine-"+join["confirmation"])
    assert blocked.status_code == 400 and "photo limit" in blocked.text
    assert commit(inventory, draft).status_code == 200


@pytest.mark.parametrize("middle, warn", [(B, False), (B.replace("4.00", "5.00"), True),
                                           ("22222 BAKED BEANS", True)])
def test_legacy_receipt_and_uncertain_overlap(rules_app, inventory, monkeypatch, middle, warn):
    pages = [PAGES[0], "\n".join([A, middle, C, D])]
    rid = start(inventory, monkeypatch, pages=pages)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        history = pantry.load_receipt_history()
        history["receipts"][0].pop("photo_lines")
        pantry.save_receipt_history(history)
    match = photo(inventory, 2).get_json()["duplicate"]
    assert match["extension"]["check"] is warn
    assert [row["overlap"] for row in match["incoming"]["items"]] == [True, True, True, False]
    assert commit(inventory, extend(inventory, 2)).status_code == 200
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        row, = pantry.load_receipt_history()["receipts"]
        assert row["receipt_id"] == rid and row["added_count"] == 4


def test_receipt_continuation_browser(rules_app, inventory, monkeypatch):
    rid = start(inventory, monkeypatch)
    cookie = inventory.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "receipt_fragments.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "cookie": {"name": cookie.key, "value": cookie.value},
        "photos": [base64.b64encode(image(i)).decode() for i in (1, 2, 3)],
        "continueReceipt": True,
        "screenshots": os.environ.get("AI_PANTRY_RECEIPT_SCREENSHOTS"),
    }, timeout=420)
    assert not result["errors"]
    assert "error" not in result["warnings"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        row, = pantry.load_receipt_history()["receipts"]
        assert row["receipt_id"] == rid and row["added_count"] == 7
