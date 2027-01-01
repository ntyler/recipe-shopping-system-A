import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from threading import Barrier

import pytest
from flask import session
from PIL import Image

from PushShoppingList.services import pantry_receipts as receipts
from PushShoppingList.services import pantry_service as pantry
from test_ingredient_image_lightbox import run_browser
from test_pantry_workspace import inventory, VIEW
from test_rules_editor import rules_app


UPLOAD = "/pantry/receipt/upload"
COMMIT = "/pantry/receipt/add"
HEADERS = {"X-Pantry-Workspace": "1"}
TEXT = "Welcome to Meijer #432\n07/04/2026\n4148302201     WHOLE MILK         5.29  F\nTOTAL $5.29"


def test_review_corrections_and_isolation(rules_app, inventory):
    result = inventory.post(UPLOAD, headers=HEADERS, data={"receipt_text": TEXT}).get_json()
    assert result["ok"]
    key = result["receipt_id"]
    path = VIEW + "receipts&id=" + key
    original = f"/pantry/receipts/{key}/file"
    assert inventory.get(original).text == TEXT
    with inventory.session_transaction() as auth:
        assert auth["pantry_receipt_review"] == {"receipt_id": key}
        auth.pop("pantry_receipt_review")
    review = inventory.get(path)
    assert b'value="Meijer"' in review.data and b'value="2026-07-04"' in review.data
    assert b'value="5.29"' in review.data
    assert b'"currency_code": ""' in review.data and b'"pending_candidates"' not in review.data
    form = {"receipt_id": key, "action": "all", "store_name": "ALDI", "purchase_date": "2026-07-03",
            "receipt_total": "6.01", "currency_code": "USD"}
    other = rules_app.test_client()
    with other.session_transaction() as auth:
        auth["user_id"] = "user-b"
    assert other.get(path).status_code == other.get(original).status_code == 404
    assert key not in other.get(VIEW + "receipts").text
    assert other.post(COMMIT, headers=HEADERS, data=form).status_code == 400
    for invalid in [{"receipt_total": "-2"}, {"purchase_date": "2026-13-41"}, {"currency_code": "n/a"}]:
        assert inventory.post(COMMIT, headers=HEADERS, data={**form, **invalid}).status_code == 400
    assert inventory.post(COMMIT, headers=HEADERS, data=form).get_json()["ok"]
    assert inventory.post(COMMIT, headers=HEADERS, data=form).status_code == 400
    items = inventory.get(VIEW + "items").get_json()["items"]
    added = [i for i in items if i.get("source_receipt_id") == key]
    assert [(i["purchased_date"], i["store"]) for i in added] == [("2026-07-03", "ALDI")]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        record = pantry.receipt_history_record(key)
        assert record["status"] == "added" and record["store_id"] == "aldi"
        assert record["receipt_total"] == "6.01" and record["currency_code"] == "USD"
        assert "pending_candidates" not in record


def test_file_types_validation_and_cancel(rules_app, inventory, monkeypatch):
    def send(data, filename):
        return inventory.post(UPLOAD, headers=HEADERS, data={"receipt_file": (BytesIO(data), filename)})

    for content, name in [(b"", "empty.txt"), (b"oops", "wrong.pdf"), (b"abc", "image.jpg"),
                          (b"text", "web.html"), (b"0" * (receipts.FILE_LIMIT + 1), "huge.png")]:
        assert send(content, name).status_code == 400
    assert inventory.post(UPLOAD, headers=HEADERS, data={"receipt_text": " "}).status_code == 400
    assert send(b"", "receipt.png").get_json()["error"].startswith("This file is empty")
    image = BytesIO()
    Image.new("RGB", (20, 20), "white").save(image, "PNG")
    monkeypatch.setattr(receipts, "image_text", lambda path: "")
    assert send(image.getvalue(), "blank.png").status_code == 400
    assert b'"status": "failed"' not in inventory.get(VIEW + "receipts").data
    monkeypatch.setattr(receipts, "image_text", lambda path: TEXT)
    for content, name in [(TEXT.encode(), "order.txt"), (image.getvalue(), "groceries.png")]:
        result = send(content, name).get_json()
        assert result["ok"]
        key = result["receipt_id"]
        response = inventory.get(f"/pantry/receipts/{key}/file")
        assert response.data == content
        response.close()
        assert inventory.post(COMMIT, headers=HEADERS, data={"action": "cancel", "receipt_id": key}).get_json()["ok"]
        assert inventory.get(VIEW + "receipts&id=" + key).status_code == 404
        assert key.encode() not in inventory.get(VIEW + "receipts").data
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert pantry.receipt_history_for_view() == []
        assert [r["status"] for r in pantry.load_receipt_history()["receipts"]] == ["failed", "cancelled", "cancelled"]
    assert len(inventory.get(VIEW + "items").get_json()["items"]) == 3


def test_history_filters_before_limiting_and_keeps_pending_reviews(rules_app, inventory):
    now = datetime.now(timezone.utc)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = dict(receipt_id="saved", status="added", created_at=(now - timedelta(days=3)).isoformat(),
                     added_count=15, original_removed=True)
        active = dict(receipt_id="active", status="pending", created_at=(now - timedelta(hours=1)).isoformat(),
                      pending_candidates=[{"product_name": "Apples"}])
        hidden = [dict(receipt_id=f"hidden-{i}", created_at=now.isoformat(), status=status, added_count=0)
                  for i, status in enumerate(["cancelled", "failed", "expired", "canceled"] * 3)]
        history = {"receipts": [saved, active, *hidden]}
        pantry.save_receipt_history(history)
        assert [r["receipt_id"] for r in pantry.receipt_history_for_view(limit=2)] == ["active", "saved"]
        assert pantry.load_receipt_history() == history
    html = inventory.get(VIEW + "receipts").data
    assert b"hidden-" not in html and b'"can_resume": true' in html and b'"added_count": 15' in html


@pytest.mark.parametrize("saved", [False, True], ids=["missing", "expired"])
def test_old_session_cannot_restore_closed_review(rules_app, inventory, saved):
    rid = "abandoned-review"
    with inventory.session_transaction() as auth:
        auth["pantry_receipt_review"] = {"receipt_id": rid, "candidates": pantry.parse_receipt_text(TEXT)}
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        before = pantry.load_pantry_inventory()
        if saved:
            pantry.save_receipt_history({"receipts": [dict(
                receipt_id=rid, status="pending", candidate_count=1,
                created_at=(datetime.now(timezone.utc) - timedelta(hours=25)).isoformat(),
            )]})
    assert rid.encode() not in inventory.get(VIEW + "receipts").data
    assert inventory.get(VIEW + "receipts&id=" + rid).status_code == 404
    assert inventory.post(COMMIT, headers=HEADERS, data={"receipt_id": rid, "action": "all"}).status_code == 400
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert pantry.load_pantry_inventory() == before


def test_history_preserves_credited_imports_after_stock_removal(rules_app, inventory):
    from PushShoppingList.services.shopping_workspace import key

    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        history = {"receipts": [
            dict(receipt_id="partial", status="cancelled", added_count=1),
            dict(receipt_id="snapshot", status="failed", purchase_lines=[{"id": "item-a"}]),
            dict(receipt_id="archived", status="cancelled", added_count=0, review_expired=True),
            dict(receipt_id="linked", status="cancelled", added_count=0, candidate_count=2),
            dict(receipt_id="abandoned", status="cancelled", candidate_count=2, added_count=0),
        ]}
        pantry.save_receipt_history(history)
        pantry.save_pantry_inventory({"items": [], "reconciliation": {
            "receipts": {key("linked", 1): "shopping-operation"},
            "receipt_lines": {"line": dict(source_receipt_id="archived", id="item-b")},
        }})
        visible = pantry.receipt_history_for_view(limit=None)
        assert {r["receipt_id"]: r["added_count"] for r in visible} == {
            "partial": 1, "snapshot": 1, "archived": 1, "linked": 1,
        }
        assert pantry.load_receipt_history() == history


def test_pdf_receipt(inventory):
    canvas = pytest.importorskip("reportlab.pdfgen.canvas")
    pdf = BytesIO()
    doc = canvas.Canvas(pdf)
    for i, line in enumerate(TEXT.splitlines()):
        doc.drawString(30, 700 - 22*i, line)
    doc.save()
    pdf.seek(0)
    result = inventory.post(UPLOAD, headers=HEADERS, data={"receipt_file": (pdf, "receipt.pdf")}).get_json()
    assert result["ok"]
    assert b'value="Meijer"' in inventory.get(VIEW + "receipts").data


def test_metadata_avoids_inventing_missing_data(monkeypatch):
    monkeypatch.setattr(receipts, "stores", lambda: {"walmart": "Walmart", "target": "Target"})
    info = receipts.metadata("WAL-MART Supercenter #155\nSUBTOTAL 10.00\nTotal CAD $11.05", "")
    assert (info["store_name"], info["currency_code"], info["receipt_total"]) == ("Walmart", "CAD", "11.05")
    info = receipts.metadata("TARGET $10.00\nSUBTOTAL 10.00\nTax 1.05", "")
    assert not info["store_name"] and not info.get("receipt_total")
    assert pantry.receipt_purchase_date(["2026-08-01"]) == "2026-08-01"
    legacy = {"receipt_id": "test", "text_excerpt": "06/28/26   LEXI\nMEIJER SAVINGS\nTOTAL 154.39"}
    recovered = pantry.receipt_summary(legacy, {"meijer": "Meijer"})
    assert recovered["store_name"] == "Meijer" and recovered["purchase_date"] == "2026-06-28"
    assert "store_name" not in legacy and "text_excerpt" not in recovered
    corrected = pantry.receipt_summary({**legacy, "purchase_date": "", "store_name": "Local Market"})
    assert corrected["purchase_date"] == "" and corrected["store_name"] == "Local Market"


def test_duplicate_receipt_after_use_and_removal(rules_app, inventory):
    def send(filename, token=""):
        return inventory.post(UPLOAD, headers=HEADERS, data={
            "receipt_file": (BytesIO(TEXT.encode()), filename), "review_confirmation": token}).get_json()

    original = send("purchase.txt")
    assert not original["duplicate"]
    first = {"receipt_id": original["receipt_id"], "action": "all"}
    assert inventory.post(COMMIT, headers=HEADERS, data=first).get_json()["ok"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        added = next(i for i in pantry.load_pantry_inventory()["items"]
                     if i.get("source_receipt_id") == original["receipt_id"])
        assert pantry.update_pantry_item_lifecycle_action(added["id"], "mark_used")["ok"]
    renamed = send("new-name.txt")
    prior = renamed["duplicate"]
    assert prior["added_count"] == 1 and prior["store_name"] == "Meijer"
    assert prior["receipt_total"] == "5.29" and prior["purchase_date"] == "2026-07-04"
    assert "digest" not in json.dumps(renamed)
    assert "receipt_id" not in renamed and prior["original_id"] == original["receipt_id"]
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert len(pantry.load_receipt_history()["receipts"]) == 1
    renamed = send("new-name.txt", prior["confirmation"])
    review = inventory.get(VIEW + "receipts&id=" + renamed["receipt_id"])
    assert b"data-duplicate=" in review.data
    retry = dict(first, receipt_id=renamed["receipt_id"], store_name="Other", purchase_date="2026-07-05")
    assert inventory.post(COMMIT, headers=HEADERS, data=retry).status_code == 409
    assert inventory.post(COMMIT, headers=HEADERS, data=dict(retry, action="cancel")).get_json()["ok"]
    assert len(inventory.get(VIEW + "items").get_json()["items"]) == 3

    pasted = inventory.post(UPLOAD, headers=HEADERS, data={"receipt_text": TEXT.replace("   ", " ")}).get_json()
    assert pasted["duplicate"]["purchase"] == prior["purchase"]
    pasted = inventory.post(UPLOAD, headers=HEADERS, data={"receipt_text": TEXT.replace("   ", " "),
                            "review_confirmation": pasted["duplicate"]["confirmation"]}).get_json()
    selected = {"receipt_id": pasted["receipt_id"], "action": "selected", "candidate_index": "0",
                "duplicate_confirmation": prior["confirmation"]}
    assert inventory.post(COMMIT, headers=HEADERS, data=selected).status_code == 409
    selected["duplicate_confirmation"] = pasted["duplicate"]["confirmation"]
    assert inventory.post(COMMIT, headers=HEADERS, data=selected).status_code == 409
    selected["confirm_repeat"] = "yes"
    assert inventory.post(COMMIT, headers=HEADERS, data=selected).get_json()["ok"]
    assert inventory.post(COMMIT, headers=HEADERS, data=selected).status_code == 400
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        lots = pantry.load_pantry_inventory()["items"]
        assert len(lots) == 4
        repeat = next(i for i in lots if i.get("source_receipt_id") == pasted["receipt_id"])
        assert pantry.delete_pantry_item(repeat["id"])["ok"]
        # Even without a surviving inventory or line ledger, history protects the purchase.
        pantry.save_pantry_inventory({"items": []})
    attempt = send("again.txt")
    assert attempt["duplicate"]
    assert "receipt_id" not in attempt and inventory.post(COMMIT, headers=HEADERS, data=first).status_code == 400
    assert not inventory.get(VIEW + "items").get_json()["items"]
    other = rules_app.test_client()
    with other.session_transaction() as auth:
        auth["user_id"] = "user-b"
    assert not other.post(UPLOAD, headers=HEADERS, data={"receipt_text": TEXT}).get_json()["duplicate"]


def test_duplicate_check_on_stale_and_partial_reviews(inventory):
    def upload(text=TEXT + "\nTransaction #123456", token=""):
        return inventory.post(UPLOAD, headers=HEADERS, data={"receipt_text": text, "review_confirmation": token}).get_json()

    # Identical text in another format resumes the same draft. A distinct
    # transcription may only become a checkout match after the first commit.
    a = upload()
    assert upload()["receipt_id"] == a["receipt_id"]
    same = inventory.post(UPLOAD, headers=HEADERS, data={
        "receipt_file": (BytesIO((TEXT + "\nTransaction #123456").encode()), "same.txt")}).get_json()
    assert same["resumed"] and same["receipt_id"] == a["receipt_id"]
    b = upload(TEXT + "\nTxn ID 123456\nThank you")
    assert not a["duplicate"] and not b["duplicate"]
    assert inventory.post(COMMIT, headers=HEADERS, data={"receipt_id": a["receipt_id"], "action": "selected",
                                                         "candidate_index": "0"}).get_json()["ok"]
    stale = {"receipt_id": b["receipt_id"], "action": "all"}
    blocked = inventory.post(COMMIT, headers=HEADERS, data=stale)
    assert blocked.status_code == 409 and blocked.get_json()["duplicate"]["added_count"] == 1
    assert len(inventory.get(VIEW + "items").get_json()["items"]) == 4
    assert not upload(TEXT.replace("WHOLE MILK", "FRESH LIME"))["duplicate"]
    repeat = upload(token=upload()["duplicate"]["confirmation"])
    assert inventory.post(COMMIT, headers=HEADERS, data={
        "receipt_id": repeat["receipt_id"], "action": "all",
        "duplicate_confirmation": repeat["duplicate"]["confirmation"], "confirm_repeat": "yes"}).get_json()["ok"]
    stale["duplicate_confirmation"] = blocked.get_json()["duplicate"]["confirmation"]
    stale["confirm_repeat"] = "yes"
    assert inventory.post(COMMIT, headers=HEADERS, data=stale).status_code == 409


def test_two_clients_confirming_the_same_receipt(rules_app, inventory):
    ready = Barrier(2)

    def confirm(name):
        client = rules_app.test_client()
        with client.session_transaction() as auth:
            auth["user_id"] = "user-a"
        upload = client.post(UPLOAD, headers=HEADERS, data={"receipt_file": (BytesIO(TEXT.encode()), name)})
        assert upload.status_code == 200 and not upload.get_json()["duplicate"]
        ready.wait(timeout=30)
        return client.post(COMMIT, headers=HEADERS, data={
            "receipt_id": upload.get_json()["receipt_id"], "action": "all"}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(confirm, ["receipt.txt", "copy.txt"])) == [200, 400]
    assert len(inventory.get(VIEW + "items").get_json()["items"]) == 4


def test_rescans_need_shared_checkout_evidence(rules_app, inventory):
    from PushShoppingList.services import purchase_receipts as matcher

    def record(rid, text):
        return dict(receipt_id=rid, status="pending", checkout=matcher.checkout(text),
                    store_name="Meijer", purchase_date="2026-07-04", receipt_total="5.29")
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        first = record("1", TEXT + "\nTransaction #123456")
        first.update(status="added", added_count=1)

        def check(text, **changes):
            return matcher.duplicate_import({**record("2", text), **changes}, records=[first], inventory={})

        changed = TEXT + "\nTxn ID 123456\nThank you"
        assert check(changed)
        assert not check(changed, purchase_date="2026-07-05")
        assert not check(changed, store_name="Another store")
        assert not check(changed, receipt_total="6.29")
        assert not check(changed.replace("123456", "456789"))
        assert not check(TEXT + "\nThank you")
        first.update(status="cancelled", added_count=0)
        assert not check(changed)


def test_partial_receipt_overlap_is_a_review_signal_only():
    from PushShoppingList.services import purchase_receipts as matcher

    rows = [dict(name=name, quantity=1, purchase_price=f"{i}.00")
            for i, name in enumerate(["Whole Milk", "Green Onions", "Black Beans", "Tea", "Coffee"], 1)]
    first = dict(receipt_id="original", status="added", added_count=5,
                 store_name="Meijer", purchase_date="2026-06-28", receipt_total="15.00", currency_code="USD",
                 checkout=dict(items=rows, transaction_id="A1234"))
    # A split word and an OCR substitution. Only three of five prices survived.
    noisy = [dict(rows[2], name="BlackBeans"), rows[1], dict(rows[0], name="Wh0le Milk")]
    scan = dict(first, receipt_id="scan", added_count=0, status="pending",
                checkout=dict(items=noisy), receipt_total="15", currency_code="")

    def check(**changes):
        return matcher.duplicate_import({**scan, **changes}, records=[first], inventory={})

    result = check()
    assert (result["kind"], result["matching_lines"]) == ("possible", 3)
    assert result["warning"] == "Possible duplicate receipt detected"
    assert check(checkout=dict(items=noisy, transaction_id="A1234"))["kind"] == "checkout"
    assert not check(checkout=dict(items=noisy, transaction_id="B1234"))
    assert not check(checkout=dict(items=noisy[:2]))
    assert not check(checkout=dict(items=[*noisy[:2], dict(noisy[2], purchase_price="9.99")]))
    assert not check(checkout=dict(items=[rows[0]] * 5))
    for changes in (dict(store_name="Target"), dict(purchase_date="2026-06-29"),
                    dict(receipt_total="15.01"), dict(receipt_total=""), dict(currency_code="CAD"),
                    dict(purchase_date=""), dict(store_name="")):
        assert not check(**changes)

    # An exact copy must win even when another saved purchase looks similar.
    copy = dict(scan, receipt_id="copy", status="added", added_count=3,
                checkout=dict(items=noisy, file_digest="exact"))
    exact = matcher.duplicate_import(dict(scan, checkout=copy["checkout"]), records=[first, copy], inventory={})
    assert exact["kind"] == "exact" and exact["added_count"] == 3
    assert not matcher._confidence(dict(lines=rows, total="15"), dict(lines=noisy, total="15"))


def test_possible_photo_duplicate_after_using_and_removing_pdf_items(rules_app, inventory, monkeypatch):
    from PushShoppingList.services import purchase_receipts as matcher

    original = "\n".join(["Meijer", "06/28/2026", "11111 WHOLE MILK 1.00 F", "22222 PEAS 2.00 F",
                          "33333 GREEN ONIONS 3.00 F", "44444 BLACK BEANS 4.00 F", "55555 TEA 5.00 F",
                          "TOTAL USD 15.00"])
    scanned = original.replace("44444 BLACK BEANS 4.00 F\n55555 TEA 5.00 F", "blurred")
    monkeypatch.setattr(pantry, "extract_pdf_text", lambda path: original)
    monkeypatch.setattr(receipts, "image_text", lambda path: scanned)

    def send(extension, token=""):
        data = BytesIO()
        if extension == "pdf":
            data.write(b"%PDF-1.4\n%%EOF")
        else:
            Image.new("RGB", (20, 20), "white").save(data, "PNG" if extension == "png" else "JPEG")
        data.seek(0)
        response = inventory.post(UPLOAD, headers=HEADERS, data={
            "receipt_file": (data, "receipt." + extension), "review_confirmation": token})
        assert response.status_code == (409 if extension == "png" and not token else 200)
        return response.get_json()

    pdf = send("pdf")
    stale = send("jpg")
    assert not pdf["duplicate"] and not stale["duplicate"]
    assert inventory.post(COMMIT, headers=HEADERS, data={"receipt_id": pdf["receipt_id"], "action": "all"}).status_code == 200
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        ids = [i["id"] for i in pantry.load_pantry_inventory()["items"] if i.get("source_receipt_id") == pdf["receipt_id"]]
        assert len(ids) == 5
        assert pantry.update_pantry_item_lifecycle_action(ids[0], "mark_used")["ok"]
        assert pantry.delete_pantry_items(ids[1:])["ok"]

    form = {"receipt_id": stale["receipt_id"], "action": "all", "store_name": "Other Store"}
    blocked = inventory.post(COMMIT, headers=HEADERS, data=form)
    assert blocked.status_code == 409 and blocked.get_json()["duplicate"]["kind"] == "possible"
    screen = send("png")
    match = screen["duplicate"]
    assert match["kind"] == "possible" and match["added_count"] == 5 and match["matching_lines"] == 3
    assert match["warning"] == screen["message"] == blocked.get_json()["error"]
    assert "receipt_id" not in screen and len(match["saved"]["items"]) == 5 and len(match["incoming"]["items"]) == 3
    screen = send("png", match["confirmation"])
    match = screen["duplicate"]
    assert match["warning"] in inventory.get(VIEW + "receipts&id=" + screen["receipt_id"]).text
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert not list(matcher.shopping_receipts(pantry.load_receipt_history()["receipts"], pantry.load_pantry_inventory()))
    assert len(inventory.get(VIEW + "items").get_json()["items"]) == 3
    request = {"receipt_id": screen["receipt_id"], "action": "selected", "candidate_index": "0",
               "duplicate_confirmation": blocked.get_json()["duplicate"]["confirmation"]}
    assert inventory.post(COMMIT, headers=HEADERS, data=request).status_code == 409
    assert inventory.post(COMMIT, headers=HEADERS, data=dict(form, action="cancel")).status_code == 200
    request["duplicate_confirmation"] = match["confirmation"]
    request["confirm_repeat"] = "yes"
    assert inventory.post(COMMIT, headers=HEADERS, data=request).status_code == 200
    assert inventory.post(COMMIT, headers=HEADERS, data=request).status_code == 400
    assert len(inventory.get(VIEW + "items").get_json()["items"]) == 4


def test_linked_duplicate_shows_one_receipt_without_changing_saved_history(rules_app, inventory):
    from PushShoppingList.services import purchase_receipts
    from PushShoppingList.services.shopping_workspace import key

    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        facts = purchase_receipts.checkout(TEXT, TEXT.encode())
        purchase = dict(status="added", store_name="Meijer", purchase_date="2026-07-04", checkout=facts,
                        receipt_total="5.29", candidate_count=1, added_count=1, total_item_count=1)
        keeper = dict(purchase, receipt_id="keeper", created_at="2026-07-06T12:00:00Z",
                      cloud_id="private", original_filename="receipt.pdf", purchase_lines=[{"id": "milk"}])
        old = dict(purchase, receipt_id="old", created_at="2026-07-05T12:00:00Z",
                   original_removed=True, linked_purchase_group=key("receipt", "keeper"))
        saved = {"receipts": [old, keeper]}
        pantry.save_receipt_history(saved)
        stock = pantry.load_pantry_inventory()
        for limit in (8, None):
            row, = pantry.receipt_history_for_view(limit)
            assert row == dict(keeper, other_uploads=[old["created_at"]])
            assert pantry.receipt_summary(row)["has_file"]
        assert pantry.load_receipt_history() == saved and pantry.load_pantry_inventory() == stock
        assert purchase_receipts.duplicate_import(dict(purchase, receipt_id="new"))["kind"] == "exact"

        # No grouping by store, day or even identical file alone. A broken link
        # or a second credited set of lines must never hide another purchase.
        for changes in (dict(linked_purchase_group=""), dict(linked_purchase_group="missing"),
                        dict(checkout={**facts, "file_digest": "different"}), dict(added_count=2),
                        dict(purchase_lines=[{"id": "second"}]), dict(stored_path="older.txt"),
                        dict(receipt_total="10.00"), dict(status="pending")):
            pantry.save_receipt_history({"receipts": [dict(old, **changes), keeper]})
            assert len(pantry.receipt_history_for_view()) == 2
        pantry.save_receipt_history(saved)
        stock["reconciliation"] = {"receipts": {key("old", 0): "other-purchase"}}
        assert len(pantry.receipt_history_for_view(inventory=stock)) == 2


def test_receipt_browser(rules_app, inventory):
    from PushShoppingList.services import purchase_receipts
    from PushShoppingList.services.shopping_workspace import key

    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        text = "ALDI\n06/27/2026\n11111 PEAS 5.00 F\n22222 LEMON 2.55 F\n33333 TEA 20.00 F\nTOTAL 27.55"
        facts = purchase_receipts.checkout(text, text.encode())
        pantry.save_receipt_history({"receipts": [
            dict(receipt_id="legacy", created_at="2026-07-05T02:35:11Z", status="cancelled",
                 candidate_count=4, total_item_count=6, added_count=1),
            dict(receipt_id="empty", created_at="2026-07-06T02:35:11Z", status="cancelled",
                 store_name="Hidden Store", candidate_count=4, added_count=0),
            dict(receipt_id="linked", created_at="2026-06-27T18:00:00Z", purchase_date="2026-06-27",
                 store_name="ALDI", status="added", added_count=3, original_removed=True, checkout=facts,
                 linked_purchase_group=key("receipt", "older")),
            dict(receipt_id="older", created_at="2026-06-28T18:00:00Z", purchase_date="2026-06-27",
                 store_name="ALDI", store_id="aldi", receipt_total="27.55", currency_code="USD",
                 status="added", candidate_count=3, total_item_count=5, added_count=3,
                 pasted_text=text, checkout=facts,
                 purchase_lines=[dict(line, id=str(i)) for i, line in enumerate(facts["items"])]),
        ]})
        stock = pantry.load_pantry_inventory()
        lime = next(item for item in stock["items"] if item["id"] == "lime")
        lime.update(image_url="/static/generated/pantry_items/test-lime.png", source_receipt_id="older")
        pantry.save_pantry_inventory(stock)
    cookie = inventory.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "pantry_receipts.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "cookie": {"name": cookie.key, "value": cookie.value}, "text": TEXT,
    })
    assert result["errors"] == []
