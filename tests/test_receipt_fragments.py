"""Overlapping receipt images submitted as independent requests, including fresh sessions."""
import base64
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from pathlib import Path

import pytest
from flask import session

from PushShoppingList.services import pantry_service as pantry, purchase_receipts, receipt_storage
from PushShoppingList.services import purchase_history, private_receipt_r2 as r2
from test_pantry_receipts import UPLOAD, HEADERS, run_browser
from test_pantry_workspace import inventory
from test_receipt_photos import A, B, C, D, E, F, PAGES, image, mock_ocr, commit
from test_receipt_storage import bucket, choose, file
from test_rules_editor import rules_app


FULL = "\n".join(["Meijer", "06/28/2026", A, B, C, D, E, F, F, "TOTAL USD 17.00"])


def reopen(app, owner="user-a"):
    client = app.test_client()
    with client.session_transaction() as auth:
        auth["user_id"] = owner
    return client


def photo(client, n, choice="", token=""):
    return client.post(UPLOAD, headers=HEADERS, data={
        "receipt_file": (BytesIO(image(n)), f"part-{n}.png"),
        "photo_choice": choice, "review_confirmation": token})


def offer(client, n):
    result = photo(client, n)
    assert result.status_code == 409
    data = result.get_json()
    assert "receipt_id" not in data and data["duplicate"]["kind"] == "continuation"
    assert "raw_line" not in result.text and "digest" not in result.text and "stored_path" not in result.text
    return data["duplicate"]


def add_page(client, n):
    decision = offer(client, n)
    reply = photo(client, n, "combine-" + decision["confirmation"])
    assert reply.status_code == 200
    return reply.get_json()["receipt_id"]


@pytest.mark.parametrize("mode", ["cloud", "local", "history"])
def test_completed_pdf_blocks_separate_crops_after_stock_removed(rules_app, inventory, bucket, monkeypatch, mode):
    choose(inventory, mode)
    mock_ocr(monkeypatch)
    monkeypatch.setattr(pantry, "extract_pdf_text", lambda path: FULL)
    reply = inventory.post(UPLOAD, headers=HEADERS, data={"receipt_file": (BytesIO(b"%PDF-1.4\n%%EOF"), "day.pdf")})
    rid = reply.get_json()["receipt_id"]
    assert commit(inventory, rid).status_code == 200
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        pantry.save_pantry_inventory({"items": []})
        original = pantry.load_receipt_history()
        paths = list(Path(pantry.PANTRY_RECEIPT_UPLOAD_DIR).glob("*"))
        puts = list(bucket.puts)
    for n in (1, 2, 3, 2):
        blocked = photo(reopen(rules_app), n)
        assert blocked.status_code == 409 and "receipt_id" not in blocked.get_json()
        match = blocked.get_json()["duplicate"]
        assert match["kind"] == "fragment" and match["matching_lines"] >= 3
        assert "digest" not in blocked.text and "raw_line" not in blocked.text
        assert photo(inventory, n, token="stale").status_code == 409
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert pantry.load_receipt_history() == original
        assert not pantry.load_pantry_inventory()["items"]
        assert len(purchase_history.for_display(spending_only=True)) == 1
        assert list(Path(pantry.PANTRY_RECEIPT_UPLOAD_DIR).glob("*")) == paths
        assert bucket.puts == puts and not bucket.deletes
    assert photo(reopen(rules_app, "user-b"), 2).status_code == 200


@pytest.mark.parametrize("mode", ["cloud", "local", "history"])
def test_separate_photos_join_across_sessions_and_keep_one_purchase(rules_app, inventory, bucket, monkeypatch, mode):
    choose(inventory, mode)
    mock_ocr(monkeypatch)
    rid = photo(inventory, 1).get_json()["receipt_id"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        started = pantry.receipt_history_record(rid)["created_at"]
    decision = offer(reopen(rules_app), 2)
    assert not decision["prepend"] and decision["matching_lines"] == 2
    # Closing instead of accepting an offer saves no new file or review.
    assert len(bucket.puts) == int(mode == "cloud")
    two = add_page(reopen(rules_app), 2)
    assert commit(inventory, rid).status_code == 400
    assert photo(inventory, 2).get_json()["receipt_id"] == two
    assert photo(inventory, 1).get_json()["receipt_id"] == two
    assert photo(inventory, 3, "combine-" + decision["confirmation"]).status_code == 409
    three = add_page(reopen(rules_app), 3)
    assert commit(inventory, two).status_code == 400
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        record, = pantry.load_receipt_history()["receipts"]
        assert record["created_at"] == started
        assert record["candidate_count"] == 7 and record["photo_skips"] == [3, 4, 7, 8]
        assert not record["photo_checks"]
        assert len(pantry.receipt_history_for_view()) == 1
        for i in (1, 2, 3):
            assert receipt_storage.read_original(record, i) == image(i)
    assert len(bucket.puts) == (3 if mode == "cloud" else 0)
    assert commit(reopen(rules_app), three).status_code == 200
    assert commit(inventory, three).status_code == 400
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert len(purchase_history.for_display(spending_only=True)) == 1
        items = [x for x in pantry.load_pantry_inventory()["items"] if x.get("source_receipt_id") == three]
        assert len(items) == 7 and sum(x["quantity"] for x in items) == 8
        assert sum(x["source_receipt_line"] == F for x in items) == 2
    assert photo(inventory, 1).get_json()["duplicate"]["kind"] == "photo"


def test_reverse_order_cancel_and_expiry(rules_app, inventory, bucket, monkeypatch):
    choose(inventory, "cloud")
    mock_ocr(monkeypatch)
    photo(inventory, 3)
    assert offer(inventory, 2)["prepend"]
    add_page(inventory, 2)
    rid = add_page(inventory, 1)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        record = pantry.receipt_history_record(rid)
        assert record["candidate_count"] == 7
        assert [receipt_storage.read_original(record, i) for i in (1, 2, 3)] == [image(i) for i in (1, 2, 3)]
        receipt_storage.cleanup_due(pantry.load_receipt_history(), datetime.now(timezone.utc)+timedelta(hours=25))
        assert not pantry.receipt_history_for_view() and not bucket.data
    assert commit(inventory, rid).status_code == 400
    photo(inventory, 1)
    other = add_page(inventory, 2)
    assert commit(inventory, other, "cancel").status_code == 200 and not bucket.data


def test_declined_join_still_rechecks_on_approval(rules_app, inventory, bucket, monkeypatch):
    choose(inventory, "cloud")
    mock_ocr(monkeypatch)
    first = photo(inventory, 1).get_json()["receipt_id"]
    decision = offer(inventory, 2)
    second = photo(inventory, 2, "separate-" + decision["confirmation"]).get_json()["receipt_id"]
    assert commit(inventory, first).status_code == 200
    other = reopen(rules_app)
    blocked = commit(other, second)
    assert blocked.status_code == 409 and blocked.get_json()["duplicate"]["kind"] == "fragment"
    repeat = blocked.get_json()["duplicate"]["confirmation"]
    assert commit(other, second, duplicate_confirmation=repeat).status_code == 409
    assert commit(other, second, duplicate_confirmation=repeat, confirm_repeat="yes").status_code == 200


def test_failed_join_does_not_destroy_first_photo(inventory, bucket, monkeypatch):
    choose(inventory, "cloud")
    mock_ocr(monkeypatch)
    first = photo(inventory, 1).get_json()["receipt_id"]
    decision = offer(inventory, 2)
    saved = dict(bucket.data)
    write = r2.Vault.write

    def broken(self, *args):
        write(self, *args)
        raise r2.StorageError("Interrupted")

    monkeypatch.setattr(r2.Vault, "write", broken)
    assert photo(inventory, 2, "combine-" + decision["confirmation"]).status_code == 400
    assert bucket.data == saved and inventory.get(file(first)).data == image(1)
    assert photo(inventory, 1).get_json()["receipt_id"] == first


def test_stale_and_cross_account_join_decisions_are_rejected(rules_app, inventory, monkeypatch):
    mock_ocr(monkeypatch)
    first = photo(inventory, 1).get_json()["receipt_id"]
    token = "combine-" + offer(inventory, 2)["confirmation"]
    assert photo(reopen(rules_app, "user-b"), 2, token).status_code == 400
    assert commit(inventory, first, "cancel").status_code == 200
    assert photo(inventory, 2, token).status_code == 400


def test_ordered_evidence_requires_distinct_items_and_consistent_metadata():
    def record(text, rid):
        return dict(receipt_id=rid, original_filename="img.jpg", status="added",
                    added_count=4, checkout=purchase_receipts.checkout(text))
    prior = dict(record(FULL, "saved"), store_name="Meijer", purchase_date="2026-06-28",
                 receipt_total="17.00", currency_code="USD")
    prior["checkout"]["transaction_id"] = "T123"

    def check(text, **changes):
        item = {**record(text, "photo"), **changes}
        return purchase_receipts.duplicate_import(item, records=[prior], inventory={})

    crop = "\n".join([C, D, E])
    assert check(crop.replace("WHOLE MILK", "WH0LE M1LK"))["matching_lines"] == 3
    assert check(crop.replace("WHOLE MILK", "GARBLED"))["matching_lines"] == 3
    assert not check(crop, store_name="Target")
    assert not check(crop, purchase_date="2026-06-29")
    assert not check(crop, receipt_total="19.99")
    assert not check(crop, currency_code="EUR")
    assert not check(crop + "\nTransaction # T987")
    assert not check(crop.replace("2.00", "2.50"))
    assert not check("\n".join([D, C, E]))
    assert not check("\n".join([F, F, F]))
    assert not check(D)
    # Two lost prices in an otherwise ordered crop must not defeat the check.
    skipped = check("\n".join([A, C, E, F]))
    assert skipped and skipped["matching_lines"] == 4


def test_expired_offer_cannot_restore_the_earlier_review(rules_app, inventory, bucket, monkeypatch):
    choose(inventory, "cloud")
    mock_ocr(monkeypatch)
    rid = photo(inventory, 1).get_json()["receipt_id"]
    decision = offer(inventory, 2)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        history = pantry.load_receipt_history()
        history["receipts"][0]["created_at"] = (datetime.now(timezone.utc)-timedelta(hours=25)).isoformat()
        pantry.save_receipt_history(history)
    assert photo(inventory, 2, "combine-" + decision["confirmation"]).status_code == 400
    assert commit(inventory, rid).status_code == 400
    assert len(bucket.puts) == 1


def test_manual_decisions_survive_another_photo(rules_app, inventory, monkeypatch):
    mock_ocr(monkeypatch)
    photo(inventory, 1)
    two = add_page(inventory, 2)
    assert commit(inventory, two, "resolve_photos", omit_line=["3"]).status_code == 200
    three = add_page(inventory, 3)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        rec = pantry.receipt_history_record(three)
        assert rec["photo_skips"] == [3, 7, 8]
        assert rec["candidate_count"] == 8


def test_separate_receipt_browser(rules_app, inventory, monkeypatch):
    mock_ocr(monkeypatch, [*PAGES, "\n".join([B, C, D])])
    photo(inventory, 1)
    cookie = inventory.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "receipt_fragments.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "cookie": {"name": cookie.key, "value": cookie.value},
        "photos": [base64.b64encode(image(i)).decode() for i in (1, 2, 3, 4)],
    }, timeout=420)
    assert not result["errors"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        row, = pantry.load_receipt_history()["receipts"]
        assert row["status"] == "added" and row["added_count"] == 7
