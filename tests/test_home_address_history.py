import json
from pathlib import Path
from unittest.mock import Mock

from flask import render_template

from PushShoppingList.app import create_app
from PushShoppingList.routes import main_routes
from PushShoppingList.services import home_address_service
from PushShoppingList.services import storage_service
from test_ingredient_image_lightbox import run_browser
from test_rules_editor import data_dir, rules_app
from test_store_permissions import sign_in


def configure_legacy_home_data(monkeypatch, tmp_path):
    monkeypatch.setattr(storage_service, "LEGACY_EXTRACTOR_DIR", tmp_path / "legacy-extractor")


def test_save_home_address_records_recent_history(monkeypatch, tmp_path):
    configure_legacy_home_data(monkeypatch, tmp_path)

    saved = home_address_service.save_home_address({
        "address_label": "Grandma's House",
        "address_street": "1701 East College Avenue",
        "address_city": "Bloomington",
        "address_county": "McLean County",
        "address_state": "IL",
        "address_zip": "61704",
        "address_country": "United States",
    })
    history = home_address_service.load_home_address_history()

    assert history[0]["full_address"] == saved["full_address"]
    assert history[0]["label"] == "Grandma's House"
    assert history[0]["id"]
    assert history[0]["street"] == "1701 East College Avenue"
    assert history[0]["saved_at"]
    assert history[0]["saved_at_display"]


def test_unauthenticated_visitor_cannot_save_home_address(monkeypatch, tmp_path):
    configure_legacy_home_data(monkeypatch, tmp_path)
    app = create_app()

    with app.test_client() as client:
        response = client.post(
            "/save_home_address",
            data={
                "ajax": "1",
                "address_street": "1701 East College Avenue",
                "address_city": "Bloomington",
                "address_county": "McLean County",
                "address_state": "IL",
                "address_zip": "61704",
                "address_country": "United States",
            },
            headers={"X-Requested-With": "fetch"},
        )

    data = response.get_json()

    assert response.status_code == 401
    assert data["error"] == "Sign in before managing this workspace."
    assert home_address_service.load_home_address_history() == []


def test_unauthenticated_visitor_cannot_update_home_address_history(monkeypatch, tmp_path):
    configure_legacy_home_data(monkeypatch, tmp_path)
    app = create_app()

    saved = home_address_service.save_home_address({
        "address_label": "Home",
        "address_street": "5905 Arlo Drive",
        "address_city": "Indianapolis",
        "address_state": "IN",
        "address_zip": "46237",
        "address_country": "United States",
    })
    entry_id = home_address_service.load_home_address_history()[0]["id"]

    with app.test_client() as client:
        label_response = client.post(
            f"/api/home_address_history/{entry_id}/label",
            json={"label": "Grandma's House"},
            headers={"X-Requested-With": "fetch"},
        )
        delete_response = client.post(
            f"/api/home_address_history/{entry_id}/delete",
            headers={"X-Requested-With": "fetch"},
        )

    assert saved["full_address"]
    assert label_response.status_code == 401
    assert delete_response.status_code == 401
    assert home_address_service.load_home_address_history()[0]["label"] == "Home"


def test_home_address_template_renders_history_panel():
    app = create_app()

    with app.test_request_context("/"):
        html = render_template(
            "sections/home_address.html",
            home_address={
                "street": "",
                "apartment": "",
                "city": "",
                "county": "",
                "state": "",
                "zip": "",
                "country": "",
                "full_address": "",
            },
            home_address_history=[
                {
                    "id": "address-1",
                    "label": "Home",
                    "street": "1701 East College Avenue",
                    "apartment": "",
                    "city": "Bloomington",
                    "county": "McLean County",
                    "state": "IL",
                    "zip": "61704",
                    "country": "United States",
                    "full_address": "1701 East College Avenue, Bloomington, McLean County, IL 61704, United States",
                    "saved_at": "2026-06-03T12:00:00+00:00",
                    "saved_at_display": "2026-06-03 12:00 UTC",
                }
            ],
        )

    assert "Saved Addresses" in html
    assert "Home Address History" not in html
    assert "data-collapse-toggle" not in html
    assert "update_home_stores" not in html
    assert "homeAddressEditor" in html
    assert "1701 East College Avenue, Bloomington" in html


def test_saved_address_changes_are_scoped_and_keep_ids(rules_app, tmp_path, monkeypatch):
    client = rules_app.test_client()
    sign_in(client, "user-a")

    def save(street, **options):
        return client.post("/save_home_address", data={
            "action": "save", "ajax": "1", "address_street": street, **options,
        })

    first = save("1 Example Street").get_json()["home_address_history"][0]
    second = save("2 Example Street").get_json()["home_address_history"][0]
    assert len(save("2 Example Street").get_json()["home_address_history"]) == 2
    assert save("  ", address_label="Home").status_code == 400
    assert save("2 Example Street", action="edit", entry_id=first["id"]).status_code == 409

    edited = save("3 Example Street", action="edit", entry_id=first["id"]).get_json()
    assert edited["home_address"]["street"] == "2 Example Street"
    assert edited["home_address_history"][1]["id"] == first["id"]
    assert edited["home_address_history"][1]["street"] == "3 Example Street"

    current = save("4 Example Street", action="edit", entry_id=second["id"]).get_json()
    assert current["home_address"]["street"] == "4 Example Street"
    assert current["home_address_history"][0]["id"] == second["id"]
    url = f"/api/home_address_history/{second['id']}"
    renamed = client.post(url + "/label", json={"label": "Home"}).get_json()
    assert renamed["home_address"]["label"] == "Home"

    # The stores form must use the committed location even if another form has a draft.
    resolver = Mock(return_value={"ok": True})
    monkeypatch.setattr(main_routes, "resolve_nearest_stores_for_home_address", resolver)
    result = save("Draft", action="run_find_nearest", use_saved_address="1", store_search_radius_miles="12")
    resolver.assert_called_once_with(renamed["home_address"], search_radius_miles="12")
    assert result.get_json()["home_address_history"] == renamed["home_address_history"]

    for user in ("user-b", None):
        other = rules_app.test_client()
        if user:
            sign_in(other, user)
        else:
            other.get("/guest/start")
            assert b"Location unavailable in guest demo" in other.get("/").data
        assert other.post(url + "/label", json={"label": "Other"}).status_code == 404
        assert other.post(url + "/delete").status_code == 404
        assert other.post("/save_home_address", data={
            "action": "use", "entry_id": second["id"],
        }).status_code == 404
        assert other.post("/save_home_address", data={
            "action": "edit", "address_city": "Carmel", "entry_id": second["id"],
        }).status_code == 404

    assert client.post(url + "/delete").status_code == 200
    assert save("4 Example Street", action="edit", entry_id=first["id"]).status_code == 409
    folder = data_dir(tmp_path)
    assert json.loads((folder / "home_address.json").read_text())["street"] == "4 Example Street"
    history = json.loads((folder / "home_address_history.json").read_text())["history"]
    assert [row["id"] for row in history] == [first["id"]]


def test_home_address_activates_legacy_history_by_id(rules_app, tmp_path):
    client = rules_app.test_client()
    sign_in(client, "user-a")
    folder = data_dir(tmp_path)
    (folder / "home_address_history.json").write_text(json.dumps([
        {"id": "legacy", "title": "School", "full_address": "7 Test Avenue"},
    ]))
    response = client.post("/save_home_address", data={
        "action": "use", "ajax": "1", "entry_id": "legacy", "address_street": "Ignored input",
    })
    data = response.get_json()
    assert response.status_code == 200
    assert data["home_address"]["label"] == "School"
    assert data["home_address"]["full_address"] == "7 Test Avenue"
    assert [entry["id"] for entry in data["home_address_history"]] == ["legacy"]
    assert json.loads((folder / "home_address.json").read_text())["street"] == "7 Test Avenue"


def test_home_address_workspace(rules_app, tmp_path, monkeypatch):
    client = rules_app.test_client()
    sign_in(client, "user-a")
    folder = data_dir(tmp_path)
    (folder / "home_address.json").write_text("{}")
    resolver = Mock(return_value={"ok": True})
    monkeypatch.setattr(main_routes, "resolve_nearest_stores_for_home_address", resolver)
    cookie = client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    scenario = Path(__file__).with_name("browser") / "home_address.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(scenario.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []
    resolver.assert_called_once()
    assert resolver.call_args.args[0]["street"] == "1 Example Street"
