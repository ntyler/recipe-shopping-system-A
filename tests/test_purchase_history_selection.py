"""Purchase History actions run against real, isolated shopping and pantry stores."""
import json
from pathlib import Path
import pytest
from flask import session
from test_shopping_workspace import (
    API,
    shop,
    packages,
    kitchen,
    studio,
    wheat_recipe,
    reviewed,
    recipe_client,
    rules_app,
    run_browser,
)
from PushShoppingList.services import (
    shopping_trip_service as trips,
    pantry_service as pantry,
)
from PushShoppingList.services import pantry_selection as refill

HEAD = {"X-CSRF-Token": "test", "X-Viewer-User-Id": "user-a"}


@pytest.fixture
def purchases(shop):
    c = shop.client
    with c.session_transaction() as auth:
        auth.update(user_id="user-a", admin_csrf="test")
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        trips._save(
            {
                "trips": [
                    dict(
                        id="1",
                        date="2026-12-20",
                        store_label="Market",
                        list_name="Weekly groceries",
                        status="completed",
                        purchases=[
                            dict(name="Eggs", id="eggs", quantity=12, unit="each"),
                            dict(name="Milk", id="milk", quantity=2, unit="cup"),
                            dict(name="Rice", id="rice", quantity=2, size="5 lb"),
                            dict(
                                name="Chicken broth",
                                id="stock",
                                quantity=1,
                                size="48 fl oz",
                                code="036000291452",
                            ),
                            dict(name="Lemons", id="lemons", quantity=4, unit="each"),
                            dict(name="Coffee", id="unknown"),
                        ],
                    ),
                    dict(
                        id="2",
                        date="2026-12-19",
                        store_label="Grocer",
                        list_name="Weekend",
                        status="completed",
                        purchases=[dict(name="Eggs", id="eggs", quantity=6, unit="each")],
                    ),
                ]
            }
        )
        pantry.save_pantry_inventory(
            dict(
                items=[
                    dict(id="e", ingredient_name="Eggs", quantity=4, unit="each"),
                    dict(id="m", ingredient_name="Milk", quantity=16, unit="fl oz"),
                    dict(id="r", ingredient_name="Rice", quantity=7, unit="lb"),
                    dict(
                        id="e-old",
                        ingredient_name="Eggs",
                        quantity=8,
                        unit="each",
                        expiration_date="2000-01-01",
                    ),
                ]
            )
        )
    return shop


def groups(c):
    return c.get(API + "&view=history").json["history"]


def post(c, body, code=200):
    r = c.post(API, json=body, headers=HEAD)
    assert r.status_code == code, r.data
    return r


def review(c, mode, *lines):
    payload = dict(action="purchase_history", mode=mode, stage="review", ids=[s["uid"] for s in lines])
    r = post(c, payload).json
    return r["lines"], dict(payload, stage="apply", token=r["token"])


def history(c, resp, action):
    area, key, uid = json.loads(resp.headers["X-Edit-History"])
    r = c.post(
        "/api/edit-history?area=" + area, json=dict(direction=action, id=uid, record=key), headers=HEAD
    )
    assert r.status_code == 200, r.data


def lot(row, **kwargs):
    return {
        **{k: row[k] for k in ("uid", "amount", "unit", "date", "name", "location", "expiration")},
        **kwargs,
    }


def test_rebuy(purchases):
    c = purchases.client
    original = groups(c)
    first, second = original[:2]
    assert first["lines"][0]["uid"] != second["lines"][0]["uid"]
    rows, apply = review(c, "cart", *first["lines"], *second["lines"])
    eggs, milk, rice, broth, lemons, unknown, duplicate = rows
    assert eggs["suggestion"] == "8" and eggs["free"] == "4", eggs
    assert milk["status"] == "covered", milk
    assert rice["suggestion"] == "5", rice
    assert unknown["status"] == duplicate["status"] == "verify"
    apply["entries"] = [dict(uid=s["uid"], amount=s["suggestion"], unit=s["unit"]) for s in (eggs, rice)]
    assert c.post(API, json=apply).status_code == 403
    assert c.post(API.replace("user-a", "user-b"), json=apply, headers=HEAD).status_code == 403
    post(c, dict(apply, entries=[apply["entries"][0]] * 2), 400)
    post(c, dict(apply, ids=["forged"]), 409)
    saved = post(c, apply)
    post(c, apply, 409)
    assert groups(c) == original
    result, _ = review(c, "cart", first["lines"][0])
    assert result[0]["status"] == "cart", result
    cart = c.get(API + "&view=cart").json
    assert any(s["label"] == "Purchase History" for r in cart["rows"] for s in r.get("sources", []))
    history(c, saved, "undo")
    assert len(c.get(API + "&view=cart").json["rows"]) == 1
    history(c, saved, "redo")
    assert len(c.get(API + "&view=cart").json["rows"]) == 3
    with purchases.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert len(pantry.load_pantry_inventory()["items"]) == 4


def test_import_and_history(purchases):
    c = purchases.client
    original = groups(c)
    egg, lemon = original[0]["lines"][::4]
    (e, l), apply = review(c, "pantry", egg, lemon)
    assert e["status"] == "duplicate" and l["status"] == "ready"
    post(c, dict(apply, entries=[lot(l), lot(e)]), 400)
    post(c, dict(apply, entries=[lot(l, amount="-1")]), 400)
    apply["entries"] = [lot(l, amount="1"), lot(e, confirm=True)]
    saved = post(c, apply)
    post(c, apply, 409)
    assert groups(c) == original
    (e, l), again = review(c, "pantry", egg, lemon)
    assert e["status"] == "imported" and l["status"] == "partial" and l["amount"] == "3"
    post(c, dict(again, entries=[lot(e)]), 400)
    history(c, saved, "undo")
    assert review(c, "pantry", lemon)[0][0]["status"] == "ready"
    history(c, saved, "redo")
    with purchases.app.test_request_context("/"):
        session["user_id"] = "user-a"
        data = pantry.load_pantry_inventory()
        data["items"] = []
        pantry.save_pantry_inventory(data)
    assert review(c, "pantry", egg)[0][0]["status"] == "imported"


def test_receipt_survives_consumption(purchases):
    c = purchases.client
    with purchases.app.test_request_context("/"):
        session["user_id"] = "user-a"
        pantry.add_or_increment_pantry_item(
            dict(
                ingredient_name="Apples",
                source="receipt",
                source_receipt_id="receipt1",
                receipt_line_key="a",
                purchase_quantity=3,
                purchase_unit="each",
                purchase_price="2.50",
                store_section="PRODUCE",
                quantity=3,
            ),
            merge_existing=False,
        )
        stock = pantry.load_pantry_inventory()
        stock["items"] = []
        pantry.save_pantry_inventory(stock)
    receipt = groups(c)[-1]
    (apple,) = receipt["lines"]
    assert apple["amount"] == "3" and apple["purchase_price"] == "2.50"
    assert apple["store_section"] == "PRODUCE"
    (row,), apply = review(c, "pantry", apple)
    assert row["status"] == "imported"
    post(c, dict(apply, entries=[lot(row)]), 400)
    post(c, dict(apply, entries=[lot(row, confirm=True)]))
    assert groups(c)[-1] == receipt


@pytest.fixture
def receipt_history(purchases):
    with purchases.app.test_request_context("/"):
        session["user_id"] = "user-a"
        pantry.append_receipt_history(dict(receipt_id="same", store_name="Market", purchase_date="2026-12-20",
                                           status="added", pasted_text="Same day receipt", currency_code="USD",
                                           receipt_total="17.35"))
        pantry.append_receipt_history(dict(receipt_id="nov", store_name="Market", purchase_date="2026-11-30",
                                           status="added", pasted_text="November purchase"))
    return purchases


def test_purchase_page_and_receipt_links(receipt_history):
    c = receipt_history.client
    response = c.get("/purchase-history")
    assert response.status_code == 200 and response.cache_control.no_store
    assert b'id="purchaseHistoryPage"' in response.data
    trip, other = groups(c)[:2]
    receipt = next(group for group in groups(c) if group.get("text") == "Same day receipt")
    assert receipt["matches"] == [trip["group"]]
    request = dict(action="purchase_receipt_link", receipt=receipt["group"], purchase=trip["group"], link=True)
    post(c, dict(request, purchase=other["group"]), 409)
    assert c.post(API, json=request).status_code == 403
    assert post(c, request).json["linked_to"] == trip["group"]
    post(c, request, 409)
    assert groups(c)[0]["lines"] == trip["lines"]
    assert post(c, dict(request, link=False)).json["linked_to"] == ""
    assert next(g for g in groups(c) if g.get("text") == "Same day receipt") == receipt
    with c.session_transaction() as auth:
        auth.clear()
    assert c.get("/purchase-history").status_code in (302, 303)


def test_history_browser(receipt_history):
    purchases = receipt_history
    cookie = purchases.client.get_cookie(purchases.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "purchase_history.cjs"
    result = run_browser(
        purchases.app,
        f"require({json.dumps(str(script.resolve()))})",
        dict(cookie=dict(name=cookie.key, value=cookie.value)),
    )
    assert result["errors"] == []


def test_saved_target_and_stale_review(purchases):
    c = purchases.client
    egg, *_, coffee = groups(c)[0]["lines"]
    (row,), before = review(c, "cart", egg)
    assert not row["saved"]
    with purchases.app.test_request_context("/"):
        session["user_id"] = "user-a"
        stock = pantry.load_pantry_inventory()
        stock["restock_targets"] = {refill._stock_key(stock["items"][0]): "6"}
        pantry.save_pantry_inventory(stock)
    request = dict(uid=egg["uid"], amount="12", unit="each")
    post(c, dict(before, entries=[request]), 409)
    (row, unknown), apply = review(c, "cart", egg, coffee)
    assert row["saved"] and row["target"] == "6" and row["suggestion"] == "2"
    assert unknown["warning"] and not unknown["suggestion"]
    manual = dict(uid=coffee["uid"], amount="1/2", unit="lb")
    post(c, dict(apply, entries=[request, manual]), 400)
    post(c, dict(apply, token="tampered", entries=[request]), 409)
    assert len(c.get(API + "&view=cart").json["rows"]) == 1
    post(c, dict(apply, entries=[request, dict(manual, confirm=True)]))
    row = review(c, "cart", egg)[0][0]
    assert row["cart"] == "12" and row["status"] == "cart"


def test_pantry_validation_and_batch_details(purchases):
    c = purchases.client
    lines = groups(c)[0]["lines"][3:5]
    (broth, lemon), apply = review(c, "pantry", *lines)
    assert broth["status"] == lemon["status"] == "ready"
    frozen = lot(broth, status="frozen", status_date=broth["date"], location="freezer")
    for bad in (
        dict(expiration="1999-12-31"),
        dict(status="frozen", location="pantry"),
        dict(unit="??"),
        dict(amount="1/2"),
        dict(location="unknown-test-location"),
    ):
        post(c, dict(apply, entries=[frozen, lot(lemon, **bad)]), 400)
    post(c, dict(apply, entries=[frozen, lot(lemon)]))
    with purchases.app.test_request_context("/"):
        session["user_id"] = "user-a"
        broth, lemon = pantry.load_pantry_inventory()["items"][-2:]
        assert broth["barcode"] == "036000291452"
        assert broth["status"] == "frozen" and broth["frozen_date"] == frozen["date"]
        assert broth["store"] == "Market" and broth["history_origin"] == frozen["uid"]
        assert lemon["quantity"] == 4 and lemon["unit"] == "each"


def test_purchase_insights_browser(shop):
    """Use signed-in receipt snapshots, including duplicate lines and incomparable prices."""
    records, items = [], []

    def receipt(day, store, entries, currency="USD"):
        rid = f"visit{len(records)}"
        records.append(dict(receipt_id=rid, store_name=store, purchase_date=day, currency_code=currency,
                            status="added", added_count=len(entries), pasted_text="Whole Milk and groceries"))
        for name, qty, price, unit in entries:
            items.append(dict(id=f"line{len(items)}", ingredient_name=name, product_name=name, quantity=1,
                              source="receipt", source_receipt_id=rid, purchase_quantity=qty, purchase_unit=unit,
                              currency=currency, store=store, purchase_price=price))

    receipt("2026-06-28", "Meijer", [("Whole Milk", 2, "6.50", ""), ("Green Onions", 1, "0.89", ""),
                                     ("Green Onions", 1, "0.79", ""), ("Baked Beans", 3, "5.25", "each")])
    records[-1]["pasted_text"] = ("Meijer\nJune 28, 2026\n\nGroceries\nWhole Milk  6.50\n"
                                  "Green Onions  0.89\nGreen Onions  0.79\nBaked Beans  5.25")
    receipt("2026-06-18", "Kroger", [("Whole Milk", 1, "3.75", ""), ("Green Onions", 1, None, ""),
                                     ("Honey Ham", 1, None, ""), ("Vanilla", 1, "2.50", ""),
                                     ("Vanilla", 1, "3.00", ""), ("Zucchini", 1, None, ""),
                                     ("Zucchini", 1, None, "")])
    records[-1]["pasted_text"] = ("Kroger\nJune 18, 2026\n\nGroceries\nWhole Milk  3.75\nGreen Onions\n"
                                  "Honey Ham\nVanilla  2.50\nVanilla  3.00\nZucchini\nZucchini\n\nThank you for shopping")
    receipt("2026-05-30", "Meijer", [("whole   milk", 1, "3.50", ""), ("Baked Beans", 2, "3.00", "each")])
    receipt("2026-05-22", "ALDI", [("Whole Milk", 2, "4.00", "liter"), ("Honey Ham", 2, None, "")])
    receipt("2026-05-10", "Market", [("Whole Milk", 1, "5.20", "")], currency="CAD")
    records[-1]["pasted_text"] = "Groceries\nWhole Milk  5.20"
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        pantry.save_receipt_history({"receipts": records})
        pantry.save_pantry_inventory({"items": items})
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "purchase_insights.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value)))
    assert result == {"errors": []}


def test_purchase_spending_browser(shop, tmp_path, monkeypatch):
    """Spending reconciles to dated receipts without mixing currencies, uploads or linked trips."""
    records, items = [], []

    def receipt(date, store, total, entries, currency="USD"):
        rid = f"spend{len(records)}"
        records.append(dict(receipt_id=rid, store_name=store, purchase_date=date, created_at="2026-06-12",
                            receipt_total=total, currency_code=currency, status="added", added_count=len(entries),
                            pasted_text=f"Receipt {rid}"))
        for name, section, amount in entries:
            items.append(dict(id=f"line{len(items)}", ingredient_name=name, quantity=1, store_section=section,
                              source="receipt", source_receipt_id=rid, purchase_quantity=2,
                              currency=currency, store=store, purchase_price=amount))

    receipt("2026-06-28", "Meijer", "11.50", [("Milk", "DAIRY & EGGS", "6.50"), ("Apples", "PRODUCE", "4")])
    receipt("2026-06-28", "Meijer", "11.50", [])  # Link the scan to its already itemized purchase.
    monkeypatch.setattr(pantry, "PANTRY_RECEIPT_UPLOAD_DIR", tmp_path)
    original = ("Meijer\nJune 28, 2026\n\nGROCERY\nMilk                 6.50\n\n"
                "PRODUCE\nApples               4.00\n\nSubtotal            10.50\n"
                "Tax                  1.00\nTotal 11.50\n\nThank you for shopping")
    (tmp_path / "spend1.txt").write_text(original, encoding="utf8")
    records[-1].update(stored_path="spend1.txt", pasted_text=original)
    receipt("2026-06-24", "Kroger", None, [("Oranges", "PRODUCE", "2.15"), ("Bread", "BAKERY", None)])
    records[-1]["pasted_text"] = ""
    receipt("2026-06-17", "ALDI", "5.00", [])
    receipt("2026-06-15", "Market", None, [])
    receipt("2026-06-09", "Market", "44", [], "CAD")
    receipt("2026-06-03", "Market", "13", [], "")
    # Identical names and prices still need distinct targets, including below the fold.
    receipt("2026-05-31", "Meijer", "10", [("Tuna", "CANNED", "1")] * 12)
    records[-1]["pasted_text"] = "Meijer\n" + "10502 TNA CAN  1.00 F\n" * 12 + "Total 10.00"
    for item in items[-12:]:
        item["source_receipt_line"] = "10502 TNA CAN  1.00 F"
    receipt("2025-11-11", "Meijer", "4", [])
    receipt("", "Market", "99", [])
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        pantry.save_receipt_history({"receipts": records})
        pantry.save_pantry_inventory({"items": items})
    c = shop.client
    with c.session_transaction() as auth:
        auth.update(user_id="user-a", admin_csrf="test")
    dataset = groups(c)
    scan = next(g for g in dataset if g.get("receipt") == "spend1")
    post(c, dict(action="purchase_receipt_link", receipt=scan["group"], purchase=scan["matches"][0], link=True))
    cookie = c.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "purchase_spending.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value)))
    assert result == {"errors": []}


def test_receipt_file_highlights(shop, tmp_path, monkeypatch):
    """Scroll a private original to a match on page two, in a photo and in a text upload."""
    from PushShoppingList.services import pdf_rendering, pantry_receipts
    canvas = pytest.importorskip("reportlab.pdfgen.canvas")
    monkeypatch.setattr(pantry, "PANTRY_RECEIPT_UPLOAD_DIR", tmp_path)
    pdf = tmp_path / "receipt.pdf"
    doc = canvas.Canvas(str(pdf), pagesize=(310, 640))
    doc.drawString(20, 600, "Grocery receipt, page 1")
    doc.drawString(26, 360, "10678  BLACK TEA           4.25 F")
    beans = "76483  GREEN BEANS         1.39 F"
    doc.drawString(26, 330, beans)
    doc.showPage()
    doc.setFont("Courier", 11)
    rows = ["65321  WHOLE MILK          5.29 F", beans,
            "28456  RED GRAPES          2.99 F", "84203  FRESH LEMONS        3.49 F",
            "31659  GROUND COFFEE", beans]
    for index, row in enumerate(rows):
        doc.drawString(26, 360 - 16*index, row)
    doc.save()
    (tmp_path / "receipt.txt").write_text("\n"*15 + rows[1] + "\n"*15, encoding="utf8")
    photo = pdf_rendering.page_png(pdf.read_bytes(), 2).getvalue()
    (tmp_path / "receipt.png").write_bytes(photo)
    # Keep the browser test independent of the optional Tesseract installation.
    if not pantry_receipts.image_text(tmp_path / "receipt.png"):
        monkeypatch.setattr(pantry_receipts, "image_layout",
                            lambda data: [dict(text=rows[3], top=.50, bottom=.515)])
    records, items = [], []
    for day, (kind, name, index, price) in enumerate([
        ("pdf", "Red grapes", 2, "2.99"), ("png", "Lemons", 3, "3.49"), ("txt", "Green beans", 1, "1.39")
    ], 1):
        records.append(dict(receipt_id=kind, store_name="Market", purchase_date=f"2026-06-0{day}",
                            currency_code="USD", status="added", added_count=1, receipt_total=price,
                            stored_path=f"receipt.{kind}"))
        items.append(dict(id=kind, ingredient_name=name, quantity=1, store_section="PRODUCE",
                          source="receipt", source_receipt_id=kind, source_receipt_line=rows[index],
                          currency="USD", store="Market", purchase_price=price))
    records[0].update(added_count=7, receipt_total="23.19")
    # One purchase has three identical lines across two pages. The text receipt has one.
    for index in range(3):
        items.append(dict(id=f"beans{index}", ingredient_name="Green beans", quantity=1, store_section="PRODUCE",
                          source="receipt", source_receipt_id="pdf", source_receipt_line=beans,
                          currency="USD", store="Market", purchase_price="1.39"))
    items.append(dict(id="tea", ingredient_name="Black tea", quantity=1, store_section="BEVERAGES",
                      source="receipt", source_receipt_id="pdf", source_receipt_line="10678  BLACK TEA           4.25 F",
                      currency="USD", store="Market", purchase_price="4.25"))
    # A renamed line with no original description cannot safely match WHOLE MILK by price alone.
    items.append(dict(id="milk", ingredient_name="Dairy milk", quantity=1, store_section="DAIRY",
                      source="receipt", source_receipt_id="pdf", currency="USD", store="Market", purchase_price="5.29"))
    # The original line is known even though its individual price wasn't saved.
    items.append(dict(id="coffee", ingredient_name="Ground coffee", quantity=1, store_section="BEVERAGES",
                      source="receipt", source_receipt_id="pdf", source_receipt_line=rows[4],
                      currency="USD", store="Market"))
    # A second store has the same unpriced item. Only the receipt totals appear in Spending.
    records.append(dict(receipt_id="other", store_name="Corner shop", purchase_date="2026-06-04",
                        currency_code="USD", status="added", added_count=1, receipt_total="7.50",
                        pasted_text="Corner shop\nGROUND COFFEE\nTotal 7.50"))
    items.append(dict(id="coffee-other", ingredient_name="Ground coffee", quantity=1, store_section="BEVERAGES",
                      source="receipt", source_receipt_id="other", source_receipt_line="GROUND COFFEE",
                      currency="USD", store="Corner shop"))
    with shop.app.test_request_context("/"):
        session["user_id"] = "user-a"
        pantry.save_receipt_history({"receipts": records})
        pantry.save_pantry_inventory({"items": items})
    url = "/pantry/receipts/pdf/file"
    other = shop.app.test_client()
    with other.session_transaction() as auth:
        auth["user_id"] = "user-b"
    for query in ("?preview=lines", "?preview=page&page=2"):
        assert other.get(url + query).status_code == 404
        assert shop.client.get(url + query).cache_control.no_store
    assert shop.client.get(url + "?preview=page&page=3").status_code == 404
    cookie = shop.client.get_cookie(shop.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).parent / "browser" / "purchase_spending.cjs"
    result = run_browser(shop.app, f"require({json.dumps(str(script.resolve()))})",
                         dict(cookie=dict(name=cookie.key, value=cookie.value), previewFiles=True))
    assert result == {"errors": []}
    assert shop.client.get(url).data == pdf.read_bytes()


def test_duplicate_checkout_and_persistent_undo(purchases, tmp_path, monkeypatch):
    """Two imported copies share one total. Original lots, counts and line IDs survive."""
    c = purchases.client
    content = ("Meijer\n06/28/26\nSAVINGS TOTAL 1.50\n"
               "4068 GREEN ONIONS 1.09 F\n3940001612 BAKED BEANS\n2 @ 2.39 4.78 F\n"
               "4125018910 MJR IM CRAB 2.50 F\n4125018911 MJR IM CRAB 2.50 F\n"
               "TOTAL TAX .35\nTOTAL USD 11.22")
    monkeypatch.setattr(pantry, "PANTRY_RECEIPT_UPLOAD_DIR", tmp_path)
    with purchases.app.test_request_context("/"):
        session["user_id"] = "user-a"
        for rid in ("old", "new"):
            (tmp_path / f"{rid}.txt").write_text(content, encoding="utf8")
            pantry.append_receipt_history(dict(receipt_id=rid, store_name="Meijer", purchase_date="2026-06-28",
                                               stored_path=f"{rid}.txt", status="added", added_count=4))
        for row in pantry.receipt_product_rows(content.splitlines()):
            pantry.add_or_increment_pantry_item(
                dict(ingredient_name=row["product_name"], source="receipt", source_receipt_id="new",
                     source_receipt_line=row["line"], quantity=9), merge_existing=False)
        before = pantry.load_pantry_inventory()["items"]
    result = c.get(API + "&view=history").json
    meijer = [g for g in result["history"] if g["store"] == "Meijer"]
    receipt = next(g for g in meijer if not g["lines"])
    trip = next(g for g in meijer if g["lines"])
    assert receipt["linked_to"] == trip["group"] and receipt["match_reason"] == "Identical receipt files"
    assert (trip["subtotal"], trip["tax"], trip["savings"], trip["total"]) == ("10.87", "0.35", "1.50", "11.22")
    assert [line["quantity"] for line in trip["lines"]] == [1, 2, 1, 1]
    assert [line["purchase_price"] for line in trip["lines"]] == ["1.09", "4.78", "2.50", "2.50"]
    assert len({line["uid"] for line in trip["lines"]}) == 4
    assert [r["amount"] for r in result["spending"]["rows"] if r["store"] == "Meijer"] == [1122]
    action = dict(action="purchase_receipt_link", receipt=receipt["group"], purchase=trip["group"], link=False)
    post(c, action)
    post(c, action, 409)
    assert not next(g for g in groups(c) if g["group"] == receipt["group"])["linked_to"]
    post(c, dict(action, link=True))
    assert next(g for g in groups(c) if g["group"] == trip["group"])["lines"] == trip["lines"]
    with purchases.app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert pantry.load_pantry_inventory()["items"] == before
        assert (tmp_path / "old.txt").read_text() == (tmp_path / "new.txt").read_text() == content


def test_receipt_match_requires_unambiguous_checkout_evidence():
    from copy import deepcopy
    from PushShoppingList.services import purchase_receipts as matches

    rows = [dict(name=name, quantity=1, purchase_price="1.00") for name in ("A", "B", "C", "D")]
    trip = dict(kind="trip", group="trip", store="Market", date="2026-06-28", lines=rows, total="4", currency="USD")
    scan = dict(kind="receipt", group="scan", store=" Market ", date="2026-06-28", purchase_date="2026-06-28",
                receipt="doc", lines=[], linked_to="", total="4.00", currency="USD")

    def resolve(source, *targets):
        data = deepcopy([source, *targets])
        matches.resolve(data)
        return data[0]

    assert not resolve(scan, trip)["linked_to"]  # same day, store and total
    assert not resolve(dict(scan, purchase_date=""), trip)["matches"]  # uploaded that day
    txn = matches.checkout("Transaction ID: A3321\nTOTAL TAX .35\nTOTAL 4.00")["transaction_id"]
    source, target = dict(scan, transaction_id=txn), dict(trip, transaction_id=txn)
    assert resolve(source, target)["linked_to"] == "trip"
    assert not resolve(source, target, dict(target, group="other"))["linked_to"]
    assert not resolve(dict(source, total="3.90"), target)["linked_to"]
    assert not resolve(dict(source, currency="CAD"), target)["linked_to"]
    assert not resolve(dict(source, purchase_date="2026-06-27"), target)["linked_to"]
    assert not resolve(dict(source, store="Elsewhere"), target)["linked_to"]
    assert resolve(dict(scan, _items=rows[::-1]), trip)["linked_to"] == "trip"
    assert not resolve(dict(scan, _items=rows[:3]), trip)["linked_to"]
    assert not resolve(dict(source, _items=rows, transaction_id="A3322"), target)["linked_to"]


def test_itemized_duplicate_receipts_preserve_quantity_and_line_multiplicity():
    from PushShoppingList.services import purchase_receipts, purchase_spending

    rows = [dict(name="Beans", quantity=2, purchase_price="4.00"),
            dict(name="Milk", quantity=1, purchase_price="2.00"),
            dict(name="Milk", quantity=1, purchase_price="2.00")]
    groups = [dict(group=key, receipt=key, kind="receipt", purchase_date="2026-06-28", date="2026-07-01",
                   currency="USD", transaction_id="X888", store="Meijer", total="8.00", linked_to="",
                   lines=[dict(row) for row in rows]) for key in ("copy-b", "copy-a")]
    purchase_receipts.resolve(groups)
    assert [g["group"] for g in groups if not g["linked_to"]] == ["copy-a"]
    assert all(g["lines"] == rows for g in groups)
    assert [row["amount"] for row in purchase_spending.records(groups)["rows"]] == [800]
    assert not any("transaction_id" in g for g in groups)
