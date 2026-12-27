import json
import os

from flask import session

from PushShoppingList.services import pantry_service as pantry
from test_pantry_workspace import VIEW, inventory, run_pantry_browser
from test_rules_editor import rules_app


def seed_items(app):
    with app.test_request_context("/"):
        session["user_id"] = "user-a"
        pantry.save_pantry_inventory({"items": [
            dict(id=f"batch-{i}", ingredient_name=f"Food {i:03d}", quantity=1, unit="each",
                 storage_location="pantry", store_section="PRODUCE")
            for i in range(121)
        ]})


def test_pantry_progressive_checks(rules_app, inventory):
    seed_items(rules_app)
    shell = inventory.get("/pantry")
    assert shell.cache_control.no_store and b"data-pantry-document" in shell.data
    assert b"Food 120" not in shell.data
    data = inventory.get(VIEW + "items&progressive=1").get_json()
    assert len(data["items"]) == 121
    assert data["review_pending"]
    assert all(item["restriction"] == "Checking food rules…" for item in data["items"])
    url = VIEW + "review-lines&revision="
    assert inventory.get(url + "stale").status_code == 409
    response = inventory.get(url + data["revision"])
    assert response.cache_control.no_store and response.mimetype == "application/x-ndjson"
    batches = [json.loads(line) for line in response.data.splitlines()]
    assert batches.pop() is None
    assert len(batches) > 1 and sum(map(len, batches)) == 121
    actual = {key: marker for batch in batches for key, marker in batch.items()}
    assert actual == inventory.get(VIEW + "food-rules").get_json()["markers"]
    assert actual == {item["id"]: item["restriction"] for item in inventory.get(VIEW + "items").get_json()["items"]}
    other = rules_app.test_client()
    with other.session_transaction() as auth:
        auth["user_id"] = "user-b"
    assert b"Food 120" not in other.get(url + data["revision"]).data
    assert b"data-pantry-document" not in rules_app.test_client().get("/pantry").data


def test_pantry_edit_returns_one_card_and_rejects_a_stale_edit(inventory):
    original = inventory.get(VIEW + "items&progressive=1").get_json()
    headers = {"X-Pantry-Workspace": "1", "X-Pantry-Revision": original["revision"]}
    url = "/pantry/items/lime/update"
    result = inventory.post(url, headers=headers, data={
        "ingredient_name": "Lemons", "quantity": 4, "unit": "each", "storage_location": "fridge",
        "notes": "private note",
    })
    payload = result.get_json()
    assert payload["ok"] and result.cache_control.no_store
    assert b"private note" not in result.data and "items" not in payload
    assert payload["card"]["quantity"] == 4
    assert inventory.post(url, headers=headers, data={"quantity": 42}).status_code == 409
    refreshed = inventory.get(VIEW + "items&progressive=1").get_json()
    assert payload["revision"] == refreshed["revision"] != original["revision"]
    card = refreshed["items"][payload["position"]]
    assert card["restriction"] == "Checking food rules…"
    card["restriction"] = inventory.get(VIEW + "food-rules").get_json()["markers"]["lime"]
    assert payload["card"] == card


def test_pantry_card_images_respect_freshness_and_legacy_names(tmp_path, monkeypatch):
    monkeypatch.setattr(pantry, "PANTRY_IMAGE_FOLDER", tmp_path)
    for filename, stamp in (("green_onion_old.png", 10), ("green_onion_new.png", 20),
                            ("green_onion_new__card.webp", 30), ("green_onion_new__thumb.webp", 15)):
        image = tmp_path / filename
        image.write_bytes(b"photo")
        os.utime(image, (stamp, stamp))
    url = pantry.PANTRY_IMAGE_URL_PREFIX + "/green_onion_new.png"
    recovered, variants = pantry.pantry_card_images([{"ingredient_name": "green onion"}])
    assert recovered == {"green_onion": url}
    assert variants[url]["display_url"].endswith("green_onion_new__card.webp")
    assert "__thumb" not in variants[url]["srcset"]
    assert pantry.pantry_card_images([{"image_url": url}]) == ({}, variants)


def test_pantry_stream_without_scrolling_and_paged_selection(rules_app, inventory):
    seed_items(rules_app)
    run_pantry_browser(rules_app, inventory, "stream")
