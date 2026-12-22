import json
from io import BytesIO
from pathlib import Path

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
    assert b'"status": "failed"' in inventory.get(VIEW + "receipts").data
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
    assert len(inventory.get(VIEW + "items").get_json()["items"]) == 3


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


def test_receipt_browser(rules_app, inventory):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        pantry.save_receipt_history({"receipts": [
            dict(receipt_id="legacy", created_at="2026-07-05T02:35:11Z", status="cancelled",
                 candidate_count=4, total_item_count=6, added_count=0),
            dict(receipt_id="older", created_at="2026-06-28T18:00:00Z", purchase_date="2026-06-27",
                 store_name="ALDI", store_id="aldi", receipt_total="27.55", currency_code="USD",
                 status="added", candidate_count=3, total_item_count=5, added_count=3, pasted_text="Sample purchase"),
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
