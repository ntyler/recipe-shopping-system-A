"""One long receipt across ordered images, with no external OCR or real stock."""
import base64
from io import BytesIO
import json
from pathlib import Path

from flask import session
from PIL import Image

from PushShoppingList.services import pantry_service as pantry, pantry_receipts as receipts
from PushShoppingList.services import purchase_receipts, purchase_history, purchase_spending, receipt_photos
from test_pantry_receipts import UPLOAD, COMMIT, HEADERS, run_browser
from test_pantry_workspace import inventory, VIEW
from test_rules_editor import rules_app


A = "11111 GREEN ONIONS 1.00 F"
B = "22222 BAKED BEANS 4.00 F\n2 @ 2.00 4.00"
C = "33333 WHOLE MILK 3.00 F"
D = "44444 BLACK TEA 2.00 F"
E = "55555 FRESH LIMES 1.00 F"
F = "66666 RICE 3.00 F"
PAGES = ["\n".join(["Meijer", "06/28/2026", A, B, C]),
         "\n".join([B, C, D, E]),
         "\n".join([D, E, F, F, "TOTAL USD 17.00"])]


def image(number):
    data = BytesIO()
    Image.new("RGB", (12, 12), (number, 0, 0)).save(data, "PNG")
    return data.getvalue()


def mock_ocr(monkeypatch, pages=PAGES):
    def parse(path):
        with Image.open(path) as photo:
            return pages[photo.getpixel((0, 0))[0]-1]
    monkeypatch.setattr(receipts, "image_text", parse)


def upload(client, *numbers, token=""):
    return client.post(UPLOAD, headers=HEADERS, data={
        "review_confirmation": token,
        "receipt_file": [(BytesIO(image(i)), "same_name.png") for i in numbers]})


def commit(client, rid, action="all", **extra):
    return client.post(COMMIT, headers=HEADERS, data={"action": action, "receipt_id": rid, **extra})


def test_three_photos_one_receipt_with_repeated_line(rules_app, inventory, monkeypatch):
    mock_ocr(monkeypatch)
    reply = upload(inventory, 1, 2, 3).get_json()
    assert reply["ok"] and not reply["duplicate"]
    rid = reply["receipt_id"]
    review = inventory.get(VIEW + "receipts&id=" + rid)
    assert b"3 receipt photos combined" in review.data and b"4 overlapping lines automatically skipped" in review.data
    gallery = f"/pantry/receipts/{rid}/file"
    assert inventory.get(gallery).text.count("<img ") == 3
    for number in (1, 2, 3):
        with inventory.get(gallery + f"?photo={number}") as response:
            assert response.data == image(number)
    for invalid in ("0", "-1", "4", "bad"):
        assert inventory.get(gallery + "?photo=" + invalid).status_code == 404
    other = rules_app.test_client()
    with other.session_transaction() as auth:
        auth["user_id"] = "user-b"
    assert other.get(gallery).status_code == other.get(gallery + "?photo=1").status_code == 404

    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        records = pantry.load_receipt_history()["receipts"]
        assert len(records) == 1
        assert not list(purchase_receipts.shopping_receipts(records, {}))
        record = records[0]
        assert record["photo_skips"] == [3, 4, 7, 8]
        assert record["total_item_count"] == 8 and record["candidate_count"] == 7
        assert record["purchase_date"] == "2026-06-28" and record["receipt_total"] == "17.00"
        assert len(record["checkout"]["items"]) == 7
    assert commit(inventory, rid).status_code == 200
    assert commit(inventory, rid).status_code == 400
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        rec = pantry.receipt_history_record(rid)
        assert "photo_rows" not in rec and rec["added_count"] == 7
        added = [row for row in pantry.load_pantry_inventory()["items"] if row.get("source_receipt_id") == rid]
        assert len(added) == 7 and sum(row["quantity"] for row in added) == 8
        assert [row["source_receipt_line"] for row in added].count(F) == 2
        groups = purchase_history.for_display(spending_only=True)
        assert len(groups) == 1 and groups[0]["photo_count"] == 3
        assert [r["amount"] for r in purchase_spending.records(groups)["rows"]] == [1700]
        assert pantry.update_pantry_item_lifecycle_action(added[0]["id"], "mark_used")["ok"]
        assert pantry.delete_pantry_items([i["id"] for i in added[1:]])["ok"]
    for numbers in ((1, 2, 3), (2,), (2, 3)):
        again = upload(inventory, *numbers).get_json()
        assert again["duplicate"]["kind"] == ("exact" if len(numbers) == 3 else "photo")
        assert "receipt_id" not in again
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert len(pantry.load_receipt_history()["receipts"]) == 1
    assert len(inventory.get(VIEW + "items").get_json()["items"]) == 3


def test_uncertain_join_needs_explicit_review_and_guards_stale_tabs(rules_app, inventory, monkeypatch):
    mock_ocr(monkeypatch, [A+"\n"+C, C+"\n"+D])
    rid = upload(inventory, 1, 2).get_json()["receipt_id"]
    assert b"data-check-required" in inventory.get(VIEW + "receipts&id=" + rid).data
    assert commit(inventory, rid).status_code == 400
    assert commit(inventory, rid, "selected", candidate_index="0").status_code == 400
    assert commit(inventory, rid, "resolve_photos", omit_line="90").status_code == 400
    assert commit(inventory, rid, "resolve_photos", omit_line=["0", "1", "2", "3"]).status_code == 400
    # The second milk really was purchased. Unchecking the proposed skip keeps it.
    assert commit(inventory, rid, "resolve_photos").get_json()["receipt_id"] == rid
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        record = pantry.receipt_history_record(rid)
        assert record["candidate_count"] == 4
        assert len(record["checkout"]["items"]) == 4
        assert not record["photo_checks"]
    assert commit(inventory, rid).status_code == 400
    assert commit(inventory, rid, "resolve_photos", omit_line="2").status_code == 400
    assert commit(inventory, rid, photo_revision=record["photo_revision"]).status_code == 200
    assert len(inventory.get(VIEW + "items").get_json()["items"]) == 7
    # Show the existing purchase even while the new copy still needs overlap review.
    again = upload(inventory, 1, 2).get_json()
    assert again["duplicate"]["kind"] == "exact"
    assert "receipt_id" not in again
    copy_id = upload(inventory, 1, 2, token=again["duplicate"]["confirmation"]).get_json()["receipt_id"]
    assert b"View existing purchase" in inventory.get(VIEW + "receipts&id=" + copy_id).data
    assert commit(inventory, copy_id, "resolve_photos", omit_line="2").status_code == 200
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        revision = pantry.receipt_history_record(copy_id)["photo_revision"]
    assert commit(inventory, copy_id, photo_revision=revision).status_code == 409
    assert len(inventory.get(VIEW + "items").get_json()["items"]) == 7


def test_photo_validation_and_atomic_cleanup(rules_app, inventory, monkeypatch):
    mock_ocr(monkeypatch, [A, "", "Meijer\n"+B, "ALDI\n"+D, A+"\nTOTAL 4.00", D+"\nTOTAL 8.00"])
    assert upload(inventory, 1, 2).status_code == 400
    assert upload(inventory, 3, 4).status_code == 400
    assert upload(inventory, 5, 6).status_code == 400
    assert upload(inventory, *([1]*(receipts.PHOTO_LIMIT+1))).status_code == 400
    for second in [(BytesIO(b"test"), "order.txt"), (BytesIO(b"bad"), "photo.jpg")]:
        assert inventory.post(UPLOAD, headers=HEADERS, data={
            "receipt_file": [(BytesIO(image(1)), "part.png"), second]}).status_code == 400
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert not list(Path(pantry.PANTRY_RECEIPT_UPLOAD_DIR).glob("*"))
        assert not pantry.load_receipt_history()["receipts"]
    rid = upload(inventory, 1, 1).get_json()["receipt_id"]
    assert commit(inventory, rid, "cancel").status_code == 200
    assert len(inventory.get(VIEW+"items").get_json()["items"]) == 3


def test_store_from_misread_savings_header():
    catalog = {"meijer": "Meijer"}
    assert receipts.merchant(["meter", "METJER SAVINGS"], catalog) == ("meijer", "Meijer")
    assert receipts.merchant(["METJER JERKY 8.99 F"], catalog) == ("", "")


def test_boundary_uses_order_code_price_and_quantity():
    def line(name, code, qty=1, price=2.0):
        return dict(product_name=name, raw_line=f"{code} {name}", quantity=qty, line_total=price)

    a, b, c = line("Milk", 11111), line("Peas", 22222), line("Tea", 33333)
    assert receipt_photos.boundary([a, b, c], [b, c, c]) == ({0, 1}, "")
    for incoming in ([c, b], [a, c], [b, line("Tea", 44444)], [b, line("Tea", 33333, 2)],
                     [b, line("Tea", 33333, price=4)], [line("Tea", 33333)], [a]):
        assert receipt_photos.boundary([a, b, c], incoming)[1]


def test_ordered_receipt_photos_browser(rules_app, inventory, monkeypatch):
    mock_ocr(monkeypatch)

    def layout(data):
        lines = receipts.image_text(BytesIO(data)).splitlines()
        return [dict(text=text, top=(i+.1)/len(lines), bottom=(i+.9)/len(lines))
                for i, text in enumerate(lines)]

    monkeypatch.setattr(receipts, "image_layout", layout)
    cookie = inventory.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "receipt_photos.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "cookie": {"name": cookie.key, "value": cookie.value},
        "photos": [base64.b64encode(image(i)).decode() for i in (1, 2, 3)],
    })
    assert result["errors"] == []
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        record, = pantry.load_receipt_history()["receipts"]
        assert record["status"] == "added" and record["added_count"] == 7
        assert record["total_item_count"] == 8
