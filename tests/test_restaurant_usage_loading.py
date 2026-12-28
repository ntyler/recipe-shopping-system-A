"""Restaurant usage reads a complete, private inventory in automatic batches."""
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from flask import session

from PushShoppingList.services import recipe_edit_service as edit, recipe_url_service as urls
from PushShoppingList.services import restaurant_usage_service as usage, storage_service as storage
from test_ingredient_image_lightbox import run_browser
from test_recipe_pdf_library import signed_in
from test_rules_editor import accounts, configure_guest_demo_paths, create_app, create_user

API = "/api/recipe/restaurant-usage"
SOURCE = "https://example.test/menu/first"


@pytest.fixture
def restaurant_app(tmp_path, monkeypatch):
    configure_guest_demo_paths(monkeypatch, tmp_path)
    accounts.save_users({"users": [create_user(user, user + "@example.com") for user in ("user-a", "user-b")]})
    for user in ("user-a", "user-b"):
        root = storage.USER_DATA_DIR / user
        (root / "recipe-extractor/data/output").mkdir(parents=True)
        (root / "restaurant_menus.json").write_text(json.dumps({"restaurants": [
            {"id": "mar", "restaurant_name": "Test Restaurant"},
            {"id": "other", "restaurant_name": "Other Restaurant"},
        ]}), encoding="utf-8")
    return create_app({"TESTING": True})


def dishes(count):
    for i in range(count):
        yield {
            "recipe_id": f"dish-{i}", "source_url": f"https://example.test/menu/{i}",
            "recipe_title": f"Dish {i:04d}", "restaurant_id": "mar", "restaurant_name": "Test Restaurant",
        }


def write_rows(records):
    folder = storage.USER_DATA_DIR / "user-a/recipe-extractor/data/output"
    for row in records:
        (folder / (row["recipe_id"] + ".json")).write_text(json.dumps(row), encoding="utf-8")


def read(client, **params):
    response = client.get(API, query_string={"progressive": 1, "restaurant_id": "mar", **params})
    assert response.status_code == 200
    assert response.cache_control.private and response.cache_control.no_store
    return response.get_json()


@pytest.mark.parametrize("count", [0, 1, 20, 50, 224, 500, 1000])
def test_continuous_pages_are_complete_and_share_one_index(restaurant_app, count, monkeypatch):
    client = signed_in(restaurant_app, "user-a")
    write_rows(dishes(count))
    build = Mock(wraps=usage._build)
    monkeypatch.setattr(usage, "_build", build)
    rows = []
    for number in range(1, max(1, (count + 49) // 50) + 1):
        result = read(client, page=number)
        rows.extend(result["recipes"])
        assert result["recipe_count"] == result["filtered_recipe_count"] == count
        assert result["has_more"] == (len(rows) < count)
        assert len(result["recipes"]) <= 50
    assert [row["url"] for row in rows] == [row["source_url"] for row in dishes(count)]
    assert build.call_count == 1


def test_search_review_scoping_and_invalidation(restaurant_app):
    client = signed_in(restaurant_app, "user-a")
    records = list(dishes(53))
    records[50]["recipe_title"] = records[49]["recipe_title"]
    records[52]["cover_image"] = {"url": "https://example.test/large-menu-scan.jpg"}
    write_rows(records)
    first = read(client)
    last = read(client, page=2)
    assert first["revision"] == last["revision"]
    assert first["recipes"][-1]["duplicate_badge"] == "2 similar"
    assert "duplicate_badge" not in last["recipes"][0]
    assert not last["recipes"][-1]["thumbnail_url"]
    assert not first["included_current_recipe"]
    search = read(client, q="DISH 0052", review_only=1, current_recipe_url=records[52]["source_url"])
    assert search["included_current_recipe"] and search["review_only"]
    assert search["filtered_recipe_count"] == 1
    assert search["recipes"] == [last["recipes"][-1]]
    assert read(client, restaurant_id="other")["recipe_count"] == 0
    assert read(signed_in(restaurant_app, "user-b"))["recipe_count"] == 0
    write_rows([{**records[52], "recipe_title": "New title"}])
    changed = read(client, q="new title")
    assert changed["revision"] != first["revision"]
    assert changed["filtered_recipe_count"] == 1
    assert read(client, q="0052")["recipes"] == []
    assert client.get(API, query_string={"progressive": 1, "restaurant_id": "deleted"}).status_code == 404


def test_restaurant_panel_in_browser(restaurant_app):
    with restaurant_app.test_request_context("/"):
        session["user_id"] = "user-a"
        urls.save_recipe_urls([SOURCE])
        edit.save_recipe_output(SOURCE, {**next(dishes(1)), "source_url": SOURCE})
    client = signed_in(restaurant_app, "user-a")
    cookie = client.get_cookie(restaurant_app.config["SESSION_COOKIE_NAME"])
    result = run_browser(restaurant_app, (Path(__file__).parent / "browser/restaurant_usage.cjs").read_text(
        encoding="utf-8"), {"recipe": SOURCE, "cookie": {"name": cookie.key, "value": cookie.value}})
    assert result["errors"] == []
