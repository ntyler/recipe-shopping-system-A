"""The pantry reader uses synthetic food photos and no real AI requests."""
import base64
from datetime import date
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import session
from PIL import Image

from PushShoppingList.services import pantry_label, pantry_service
from test_food_label_scanner import picture
from test_food_questions import API, kitchen, studio, jobs, rules_app, recipe_client, reviewed, wheat_recipe, run_browser

READING = dict(name="Sample Stock Mix", barcode="001234567890",
               ingredients="Salt, seasoning (wheat flour), citric acid. May contain soy.",
               quality="complete", date_type="best_by", printed_date="29 FEB 2032")


@pytest.mark.parametrize("stamp, expected", [
    ("29 FEB 2032", "2032-02-29"), ("2030-01-02", "2030-01-02"),
    ("Nov 15, 28", "2028-11-15"), ("10/29/2028", "2028-10-29"),
    ("15MAR27", "2027-03-15"), ("JAN31 2029", "2029-01-31"),
    ("01/02/30", ""), ("2/29/2027", ""), ("Feb 2028", ""), ("LOT 123", ""), ("", ""),
])
def test_read_date(stamp, expected):
    assert pantry_label.validate(dict(READING, printed_date=stamp))["expiration_date"] == expected


def test_reject_unusable_package_data():
    assert not pantry_label.validate(dict(READING, date_type=""))["expiration_date"]
    assert not pantry_label.validate(dict(READING, barcode="bad"))["barcode"]
    for quality in ("mixed", "unreadable"):
        assert pantry_label.validate(dict(READING, quality=quality)) == {"quality": quality}


@pytest.fixture
def grocery(kitchen, monkeypatch):
    def respond(client, request, **kwargs):
        assert request["response_format"]["json_schema"]["name"] == "food_pantry_label"
        assert not request["store"]
        content = request["messages"][1]["content"]
        assert all(row["type"] != "text" or row["text"].startswith("Photo ") for row in content)
        for row in content:
            if row["type"] == "image_url":
                img = Image.open(io.BytesIO(base64.b64decode(row["image_url"]["url"].split(",")[1])))
                assert img.format == "JPEG" and not img.getexif()
        kitchen.events.append("read")
        reading = getattr(kitchen, "next_readings", None)
        data = reading.pop(0) if reading else READING
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(data)))])

    monkeypatch.setattr(jobs, "throttled_chat_completion", respond)
    return kitchen


def inventory(k):
    with k.app.test_request_context("/"):
        session["user_id"] = "user-a"
        return pantry_service.load_pantry_inventory()["items"]


def test_scan_is_private_and_requires_confirmation(grocery):
    k = grocery
    before = inventory(k)

    def read(**changes):
        body = dict(action="pantry_label", viewer="user-a", consent=True, photos=[{}])
        body.update(changes)
        return k.client.post(API, data={"payload": json.dumps(body), "photos": (io.BytesIO(picture()), "test.png")})

    assert read(consent=False).status_code == 400
    assert read(viewer="user-b").status_code == 400
    assert not k.events
    response = read()
    assert response.status_code == 200, response.json
    data = k.client.post(API, json=dict(action="progress", job=response.json["job"])).json
    assert data["status"] == "completed", data
    assert data["result"]["expiration_date"] == "2032-02-29"
    assert data["result"]["barcode"] == "001234567890"
    assert read().json["cached"]
    assert k.events == ["read"]
    assert inventory(k) == before


def test_reviewed_pantries_do_not_share_dates(grocery):
    k = grocery

    def save(**changes):
        data = dict(from_label="1", viewer="user-a", ingredient_name="Milk", barcode=READING["barcode"],
                    ingredients="Milk", expiration_date_type="best_by", expiration_date="2030-05-15")
        data.update(changes)
        return k.client.post("/pantry/items/add", headers={"X-Pantry-Workspace": "1"}, data=data)

    assert save(viewer="user-b").status_code == 403
    assert save(expiration_date="2030-02-30").status_code == 400
    assert save(expiration_date_type="packed_on").status_code == 400
    assert save(barcode="abc").status_code == 400
    assert save().json["ok"]
    assert save(expiration_date="2030-05-17", expiration_date_type="expires").json["ok"]
    assert save(expiration_date="").json["ok"]
    rows = [i for i in inventory(k) if i.get("barcode") == READING["barcode"]]
    assert len(rows) == 3 and len({i["batch_id"] for i in rows}) == 3
    items = {i["expiration_date"]: i for i in rows}
    assert "expiration_date_type" not in items[""]
    for day, label in [("2030-05-15", "Best by"), ("2030-05-17", "Expires")]:
        item = items[day]
        assert item["ingredients"] == "Milk"
        assert pantry_service.pantry_date_label(item) == label
        assert label in pantry_service.pantry_reminder_for_item(item, date.fromisoformat(day))["message"]


def test_split_scan_is_all_or_nothing(grocery):
    k = grocery
    data = dict(from_label="1", viewer="user-a", ingredient_name="Milk", quantity="3",
                barcode=READING["barcode"], ingredients="Milk")
    first = dict(quantity=2, expiration_date="2032-03-15", expiration_date_type="expires")
    second = dict(quantity=1, expiration_date="2032-03-22", expiration_date_type="use_by")

    def save(groups, **changes):
        return k.client.post("/pantry/items/add", headers={"X-Pantry-Workspace": "1"},
                             data={**data, "date_batches": json.dumps(groups), **changes})

    before = inventory(k)
    assert save([first, second], viewer="user-b").status_code == 403
    assert save([first, second], quantity="4").status_code == 400
    assert save([first, second], expiration_date="2032-03-22", expiration_date_type="expires").status_code == 400
    for invalid in [dict(expiration_date="2032-02-31"), dict(expiration_date_type="packed_on"),
                    dict(quantity=0), dict(quantity=1.5), dict(quantity=True)]:
        assert save([first, {**second, **invalid}]).status_code == 400
    assert inventory(k) == before
    assert save([first, second]).json["ok"]
    rows = [i for i in inventory(k) if i.get("barcode") == READING["barcode"]]
    assert len(rows) == 2 and len({i["batch_id"] for i in rows}) == 2
    assert sorted((i["quantity"], i["expiration_date"], i["expiration_date_type"]) for i in rows) == [
        (1, "2032-03-22", "use_by"), (2, "2032-03-15", "expires")]


def test_pantry_scan_browser(grocery):
    k = grocery
    stamp = dict(READING, name="", ingredients="", barcode="", quality="partial")
    k.next_readings = [READING, dict(stamp, printed_date="28FEB32"),
                       dict(READING, date_type="", printed_date=""),
                       dict(READING, quality="partial", ingredients="Wheat flour."), READING,
                       dict(READING, name="Spring Water", barcode="009876543210", ingredients="Water.",
                            date_type="", printed_date=""),
                       dict(stamp, date_type="expires", printed_date="15MAR33"),
                       dict(READING, name="Cold Brew", barcode="001122334455", ingredients="Water, coffee.",
                            date_type="", printed_date=""),
                       dict(stamp, quality="unreadable", date_type="", printed_date=""), stamp]
    cookie = k.client.get_cookie(k.app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "pantry_label.cjs"
    result = run_browser(k.app, f"require({json.dumps(str(script.resolve()))})", {
        "cookie": dict(name=cookie.key, value=cookie.value),
        "image": base64.b64encode(picture()).decode("ascii"),
        "labelPhoto": base64.b64encode(picture("lightblue")).decode("ascii"),
        "stampPhoto": base64.b64encode(picture("yellow")).decode("ascii")}, timeout=240)
    assert result["errors"] == []
    assert k.events == ["read"] * 10 and not k.next_readings
    cart = k.client.get("/api/shopping/workspace?viewer_user_id=user-a&view=cart").get_json()
    names = [row["name"] for row in cart["rows"]]
    assert names.count("Sample Stock Mix") == names.count("Spring Water") == 1
    water = [i for i in inventory(k) if i.get("barcode") == "009876543210"]
    assert len(water) == 1 and water[0]["quantity"] == 1
    assert water[0]["product_name"] == "Spring Water" and water[0]["ingredients"] == "Water."
    assert water[0]["expiration_date"] == "2033-03-15"
    assert water[0]["expiration_date_type"] == "expires"
    coffee = [i for i in inventory(k) if i.get("barcode") == "001122334455"]
    assert len(coffee) == 2 and len({i["batch_id"] for i in coffee}) == 2
    assert all(i["ingredients"] == "Water, coffee." and i["expiration_date_type"] == "expires" for i in coffee)
    assert {i["expiration_date"]: i["quantity"] for i in coffee} == {"2032-03-26": 2, "2032-04-05": 1}
    rows = [i for i in inventory(k) if i.get("barcode") == READING["barcode"]]
    assert sorted(row["quantity"] for row in rows) == [1, 3, 4]
    assert next(row for row in rows if row["quantity"] == 4)["expiration_date"] == "2032-02-29"
    assert {i["expiration_date"] for i in rows} == {"2032-02-27", "2032-02-29"}
    assert all(i["ingredients"] == READING["ingredients"] and i["expiration_date_type"] == "best_by" for i in rows)
