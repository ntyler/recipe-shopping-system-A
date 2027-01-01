import json
from pathlib import Path

import pytest
from flask import session

from PushShoppingList.services import product_selection_service, recipe_edit_service, recipe_url_service
from PushShoppingList.services import store_settings_service as settings
from PushShoppingList.services import home_store_location_service as nearby
from test_ingredient_image_lightbox import run_browser
from test_rules_editor import data_dir, rules_app
from test_store_permissions import sign_in


@pytest.fixture
def viewer(rules_app):
    client = rules_app.test_client()
    sign_in(client, "user-a")
    return client


def seed(tmp_path, count):
    path = data_dir(tmp_path) / "store_settings.json"
    rows = {f"s{i}": {"label": f"Market {i:04}", "url": "https://example.org"} for i in range(count)}
    path.write_text(json.dumps({"stores": rows, "enabled_stores": list(rows)[::2]}), encoding="utf8")


@pytest.mark.parametrize("count", [0, 1, 10, 50, 100, 500, 1000])
def test_catalog_is_complete_and_ordered(viewer, tmp_path, count):
    seed(tmp_path, count)
    response = viewer.get("/api/stores/catalog")
    assert response.cache_control.no_store
    assert response.cache_control.private
    data = response.get_json()
    assert not data["can_manage"]
    assert [row["key"] for row in data["rows"]] == [f"s{i}" for i in range(count)]
    assert data["enabled"] == [f"s{i}" for i in range(0, count, 2)]


def test_store_directory_is_compact_and_isolated(viewer, tmp_path, monkeypatch):
    path = data_dir(tmp_path) / "store_settings.json"
    stored = {"label": "Unused brand", "username": "private-user", "password": "private-password",
              "url": "javascript:alert(1)", "urlStoreSelector": "https://private-selector.example"}
    original = json.dumps({"stores": {"new": stored}, "enabled_stores": []})
    path.write_text(original, encoding="utf8")

    def unexpected(*args, **kwargs):
        pytest.fail("The directory must not load credentials or nearby locations")

    monkeypatch.setattr(settings, "load_store_credentials", unexpected)
    monkeypatch.setattr("PushShoppingList.services.store_directory_service.load_nearest_store_results", unexpected)
    for url in ["/stores", "/api/stores/catalog"]:
        response = viewer.get(url)
        assert response.status_code == 200 and response.cache_control.no_store
        assert b"Unused brand" in response.data
        assert b"private-user" not in response.data and b"private-password" not in response.data
        assert b"private-selector" not in response.data and b"javascript:alert(1)" not in response.data
        assert viewer.get(url + "?viewer_user_id=user-b").status_code == 403
    assert path.read_text(encoding="utf8") == original
    sign_in(viewer, "user-b")
    assert b"Unused brand" not in viewer.get("/stores").data


def test_store_toggle_only_updates_current_account(viewer):
    url = "/api/stores/aldi/enabled"
    assert viewer.post(url + "?viewer_user_id=user-b", data={"enabled": "0"}).status_code == 403
    assert viewer.post(url, data={"enabled": "maybe"}).status_code == 400
    assert viewer.post("/api/stores/absent/enabled", data={"enabled": "1"}).status_code == 404
    for _ in range(2):
        assert viewer.post(url, data={"enabled": "0"}).get_json()["enabled"] == ["meijer"]
    assert viewer.post("/api/stores/target/enabled", data={"enabled": "1"}).get_json()["enabled"] == ["meijer", "target"]
    assert viewer.get("/api/stores").get_json()["enabled_stores"] == ["meijer", "target"]
    sign_in(viewer, "user-b")
    assert viewer.get("/api/stores/catalog").get_json()["enabled"] == ["aldi", "meijer"]


def test_location_projection_and_selection(viewer, tmp_path, monkeypatch):
    target = tmp_path / "saved-locations.json"
    monkeypatch.setattr(nearby, "NEAREST_STORE_RESULTS_FILE", target)
    def set_origin(origin):
        target.write_text(json.dumps({"home_address": origin, "store_locations": {
            "aldi": {"address": "Only branch", "distance_miles": 1},
            "meijer": {"address": "Main", "latitude": 70, "distance_miles": 2,
                       "nearby_locations": [{}, {"address": "East", "distance_miles": 3}]},
        }}), encoding="utf8")

    set_origin("Old home")
    path = "/api/stores/locations"
    summary = viewer.get(path)
    assert b"Only branch" not in summary.data and b"Old home" not in summary.data
    assert summary.get_json()["locations"]["aldi"] == {"count": 1, "miles": None}
    assert viewer.get(path + "/meijer?viewer_user_id=user-b").status_code == 403
    assert viewer.get(path + "/other").status_code == 404
    monkeypatch.setattr("PushShoppingList.services.store_directory_service.load_home_address",
                        lambda: {"full_address": "New home"})
    set_origin("New home")
    assert viewer.get(path + "/meijer").get_json() == {
        "address": "Main", "miles": 2, "branches": [{"index": 1, "address": "East", "miles": 3}],
    }
    response = viewer.post("/select_nearby_store_location/meijer", data={"ajax": "1", "nearby_index": 1})
    assert response.get_json()["ok"]
    assert viewer.get(path).get_json()["locations"]["meijer"]["miles"] == 3


def run_stores_browser(viewer, rules_app, **options):
    cookie = viewer.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "stores_workspace.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "cookie": {"name": cookie.key, "value": cookie.value}, **options,
    })
    assert result["errors"] == []


def test_store_scrolling_and_navigation(viewer, rules_app, tmp_path, monkeypatch):
    monkeypatch.setattr("PushShoppingList.services.store_logo_service.discover", lambda site: b"")
    seed(tmp_path, 1000)
    run_stores_browser(viewer, rules_app)


def test_add_store_from_grid(viewer, rules_app, monkeypatch):
    monkeypatch.setattr("PushShoppingList.services.user_account_service.ADMIN_EMAIL", "user-a@example.com")
    monkeypatch.setattr("PushShoppingList.services.store_logo_service.discover", lambda site: b"")
    run_stores_browser(viewer, rules_app, add_store=True)
    rows = viewer.get("/api/stores/catalog").get_json()["rows"]
    assert [row["label"] for row in rows].count("Corner Market") == 1


@pytest.fixture
def badge_recipes(rules_app):
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        product_selection_service.save_product_choices({"items": {"broth": {"candidates": [
            {"id": "broth-1", "store_key": "aldi", "product_name": "Vegetable broth"},
        ]}}})
        urls = []
        for title, metadata in [("Lentil soup", {"ai_inferred": True}),
                                ("Bean soup", {"source_type": "menu_item_inferred"}), ("Onion soup", {})]:
            url = f"https://example.com/soup-{len(urls)}"
            urls.append(url)
            recipe_url_service.save_recipe_url_name(url, title)
            recipe_edit_service.save_recipe_output(url, {
                "source_url": url, "recipe_title": title, "ingredients": [{"ingredient": "broth"}], **metadata,
            })
        recipe_url_service.save_recipe_urls(urls)


def test_store_recipe_badge_preference(viewer, rules_app, badge_recipes):
    run_stores_browser(viewer, rules_app, badges=True)


def test_settings_recipe_badge_preference(viewer, rules_app, badge_recipes):
    run_stores_browser(viewer, rules_app, badges="settings")
