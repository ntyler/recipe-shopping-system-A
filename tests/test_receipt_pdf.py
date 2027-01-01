"""Private photo-to-PDF replacement, using only synthetic purchases and an in-memory bucket."""
from hashlib import sha256
from io import BytesIO

import pytest
from flask import session
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader

from PushShoppingList.services import receipt_pdf, pdf_rendering, receipt_storage as storage
from PushShoppingList.services import pantry_service as pantry
from test_pantry_receipts import UPLOAD, HEADERS
from test_pantry_workspace import inventory
from test_receipt_continuation import extend, start
from test_receipt_fragments import photo, reopen
from test_receipt_photos import image, mock_ocr, upload, commit
from test_receipt_storage import bucket, choose, file
from test_rules_editor import rules_app


def fingerprint(data):
    return sha256(data).hexdigest()


def encode(im):
    stream = BytesIO()
    im.save(stream, "JPEG", quality=93)
    return stream.getvalue()


def scans():
    im = Image.new("RGB", (680, 1950), "white")
    draw = ImageDraw.Draw(im)
    font = ImageFont.load_default(size=25)
    for i in range(38):
        # A unique product code, item name and price per line, with repeatable baselines.
        label = ["Pineapple", "Orange Juice", "Brown Rice", "Coffee Beans", "Salmon"][i % 5]
        draw.text((42, 28 + i*50), f"{73591 + 1027*i}    {label}   #{i}", font=font, fill="black")
        draw.text((546, 28 + i*50), f"{i * 1.07 + 1:.2f}", font=font, fill="black")
    return [encode(im.crop((0, y, 680, y+900)).rotate(angle, Image.Resampling.BICUBIC,
                   expand=True, fillcolor="white")) for y, angle in ((0, 2), (530, -2), (1050, 1))]


def test_stitched_pdf_keeps_every_row_and_extends_without_recompressing():
    photos = scans()
    hashes = list(map(fingerprint, photos))
    whole, facts = receipt_pdf.build(photos, None, hashes)
    assert facts["pages"] == 1 and facts["frames"] == 3
    with Image.open(pdf_rendering.page_png(whole, 1)) as im:
        assert 2.5 < im.height / im.width < 3.05
        # Count visible lines independently of the source image objects.
        ink = im.convert("L").point(lambda p: 255 if p < 130 else 0).resize((1, im.height), Image.Resampling.BOX)
        rows = [y for y in range(ink.height) if ink.getpixel((0, y)) > 3]
        # Dots and accents can be separated from the rest of a letter.
        assert 1 + sum(b-a > 12 for a, b in zip(rows, rows[1:])) == 38
    for prepend in (False, True):
        ids = slice(1, 3) if prepend else slice(0, 2)
        prior, manifest = receipt_pdf.build(photos[ids], None, hashes[ids])
        files = [photos[0], prior] if prepend else [prior, photos[2]]
        updated, latest = receipt_pdf.build(files, manifest, hashes)
        assert latest == facts and updated == whole


def test_no_safe_seam_keeps_each_distinct_photo_on_a_full_page():
    photos = [image(1), image(2), image(2), image(3)]
    data, manifest = receipt_pdf.build(photos, None, list(map(fingerprint, photos)))
    assert manifest["pages"] == len(PdfReader(BytesIO(data)).pages) == 3
    assert receipt_pdf._sections(data, 3)[0] == [receipt_pdf._jpeg(image(n)) for n in (1, 2, 3)]
    with pytest.raises(ValueError):
        receipt_pdf.build(photos[::-1], None, list(map(fingerprint, photos)))


@pytest.mark.parametrize("reverse", [True, False])
def test_private_pdf_replaced_after_each_separate_approval(rules_app, inventory, bucket, monkeypatch, reverse):
    choose(inventory, "cloud")
    order = [3, 2, 1] if reverse else [1, 2, 3]
    rid = start(inventory, monkeypatch, order[0])
    versions = []
    for count, n in enumerate(order[1:], 2):
        before = dict(bucket.data)
        draft = extend(reopen(rules_app), n)
        assert before.items() <= bucket.data.items() and len(bucket.data) == 2
        assert commit(reopen(rules_app), draft).status_code == 200
        assert not set(bucket.data).intersection(before) and len(bucket.data) == 1
        resp = reopen(rules_app).get(file(rid)+"?download=1")
        assert resp.mimetype == "application/pdf" and "no-store" in resp.headers["Cache-Control"]
        assert "Receipt.pdf" in resp.headers["Content-Disposition"]
        assert len(PdfReader(BytesIO(resp.data)).pages) == count
        assert b"%PDF" not in next(iter(bucket.data.values())) and resp.data not in bucket.data.values()
        assert reopen(rules_app, "user-b").get(file(rid)).status_code == 404
        assert inventory.get(file(rid)+"?photo=1").status_code == 404
        assert inventory.get(file(rid)+"?preview=page&page=1").mimetype == "image/png"
        versions.append(resp.data)
    assert receipt_pdf._sections(versions[-1], 3)[0] == [receipt_pdf._jpeg(image(n)) for n in (1, 2, 3)]
    before = list(bucket.puts)
    for data in versions:
        response = inventory.post(UPLOAD, headers=HEADERS, data={"receipt_file": (BytesIO(data), "copy.pdf")})
        assert response.status_code == 409 and response.get_json()["duplicate"]["kind"] == "exact"
    assert all(photo(inventory, n).status_code == 409 for n in order)
    assert bucket.puts == before
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        row, = pantry.load_receipt_history()["receipts"]
        assert row["added_count"] == 7 and row["receipt_id"] == rid
        assert not row.get("remove_copies") and not row.get("pdf_pending")


@pytest.mark.parametrize("fault", ["render", "verification", "cleanup"])
def test_failed_conversion_retries_without_recredit(rules_app, inventory, bucket, monkeypatch, fault):
    choose(inventory, "cloud")
    mock_ocr(monkeypatch)
    rid = upload(inventory, 1, 2, 3).get_json()["receipt_id"]
    sources = dict(bucket.data)
    with monkeypatch.context() as patch:
        if fault == "render":
            def fail(*args):
                raise ValueError("Simulated failure")
            patch.setattr(receipt_pdf, "build", fail)
        elif fault == "verification":
            get = bucket.get_object

            def bad_pdf(Bucket, Key):
                if Key not in sources:
                    return {"Body": BytesIO(b"truncated")}
                return get(Bucket, Key)
            patch.setattr(bucket, "get_object", bad_pdf)
        else:
            patch.setattr(bucket, "offline", True)
        assert commit(inventory, rid).status_code == 200
        assert sources.items() <= bucket.data.items()
        if fault == "cleanup":
            assert inventory.get(file(rid)).data.startswith(b"%PDF")
        else:
            assert bucket.data == sources
            assert inventory.get(file(rid)+"?photo=2").data == image(2)
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        old = pantry.load_pantry_inventory()
        storage.cleanup_due(pantry.load_receipt_history())
        storage.cleanup_due(pantry.load_receipt_history())
        assert pantry.load_pantry_inventory() == old
    assert len(bucket.data) == 1 and inventory.get(file(rid)).mimetype == "application/pdf"
    assert commit(inventory, rid).status_code == 400


def test_shared_pending_original_survives_conversion(inventory, bucket, monkeypatch):
    choose(inventory, "cloud")
    mock_ocr(monkeypatch)
    other = photo(inventory, 1).get_json()["receipt_id"]
    rid = upload(inventory, 1, 2, 3).get_json()["receipt_id"]
    assert len(bucket.data) == 3
    assert commit(inventory, rid).status_code == 200
    assert len(bucket.data) == 2 and inventory.get(file(other)).data == image(1)
    assert commit(inventory, other, "cancel").status_code == 200
    assert len(bucket.data) == 1 and inventory.get(file(rid)).mimetype == "application/pdf"


def test_out_of_order_batch_uses_same_order_in_pdf_and_pantry(rules_app, inventory, bucket, monkeypatch):
    choose(inventory, "cloud")
    mock_ocr(monkeypatch)
    rid = upload(inventory, 3, 1, 2).get_json()["receipt_id"]
    assert commit(inventory, rid).status_code == 200
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        rec, = pantry.load_receipt_history()["receipts"]
        assert rec["added_count"] == 7 and len(bucket.data) == 1
        assert rec["checkout"]["photo_digests"] == [fingerprint(image(i)) for i in (1, 2, 3)]
        assert receipt_pdf._sections(storage.read_original(rec), 3)[0] == [
            receipt_pdf._jpeg(image(i)) for i in (1, 2, 3)]
