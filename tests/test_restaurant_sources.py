"""Use only isolated workspace copies to exercise source management."""
import json
import pytest

from PushShoppingList.services import menu_store_service as menus, storage_service as storage
from test_recipe_pdf_library import signed_in
from test_restaurant_usage_loading import restaurant_app, write_rows, dishes

API = "/api/master-data/restaurant-sources"
PAGE = "/admin/master-data/restaurant-sources"


def store_file():
    return storage.USER_DATA_DIR / "user-a/restaurant_menus.json"


def seed(count):
    store_file().write_text(json.dumps({"restaurants": [
        {"id": str(i), "restaurant_name": f"Dining Room {i:04d}", "city": "Dublin",
         "restaurant_website_url": f"https://r{i}.example.org"} for i in range(count)
    ]}), encoding="utf8")


@pytest.mark.parametrize("count", [0, 1, 20, 50, 100, 250, 500, 1000])
def test_directory(restaurant_app, count):
    seed(count)
    client = signed_in(restaurant_app, "user-a")
    data = client.get(API)
    assert data.status_code == 200
    assert len(data.json["sources"]) == count
    assert client.get(API).json == data.json


def test_route_and_scoping(restaurant_app):
    client = signed_in(restaurant_app, "user-a")
    page = client.get(PAGE + "?edit_restaurant_id=mar", follow_redirects=True)
    assert page.status_code == 200 and b"Restaurant Sources" in page.data
    assert "edit_restaurant_id=mar" in page.request.url
    write_rows(dishes(2))
    assert sum(row["recipes"] for row in client.get(API).json["sources"]) == 2
    assert client.get(API + "?viewer_user_id=user-b").status_code == 403
    other = signed_in(restaurant_app, "user-b")
    assert sum(row["recipes"] for row in other.get(API).json["sources"]) == 0
    assert restaurant_app.test_client().get(API).status_code in (302, 401, 403)


def setup_pair():
    store = json.loads(store_file().read_text())
    primary, second = store["restaurants"]
    primary["phone"] = "3175550123"
    second.update(phone="3175550123", city="Lima", restaurant_name="Second Kitchen",
                  menu_url="https://example.test/dinner")
    for group in ("menus", "sections", "items", "pdf_logs"):
        store[group] = [{"id": group, "restaurant_id": "other", "source_url": "https://example.test/supper"}]
    store_file().write_text(json.dumps(store))
    recipe = next(dishes(1))
    recipe.update(restaurant_id="other", menu_item_url="https://example.test/menu/2",
                  source_metadata={"restaurant_id": "other", "menu_id": "menus"})
    write_rows([recipe])
    return recipe


def test_edit_scope_and_stale_form(restaurant_app):
    setup_pair()
    client = signed_in(restaurant_app, "user-a")
    detail = client.post(API, json={"action": "detail", "id": "other"}).json
    assert detail["restaurant"]["source_menu_url"] == "https://example.test/dinner"
    payload = dict(action="edit", id="other", revision=detail["revision"],
                   values=dict(restaurant_name="New name", source_menu_url="https://example.test/brunch"))
    assert client.post(API, json=payload).json["ok"]
    assert client.post(API, json=payload).status_code == 409
    store = json.loads(store_file().read_text())
    assert store["restaurants"][1]["menu_url"] == "https://example.test/brunch"
    assert store["menus"][0]["source_url"] == "https://example.test/supper"
    assert client.get(API).json["sources"][0]["name"] == "New name"


@pytest.mark.parametrize("decision", ["ignore", "keep"])
def test_distinct_branches_and_archive(restaurant_app, decision):
    setup_pair()
    client = signed_in(restaurant_app, "user-a")
    assert all(row["duplicates"] for row in client.get(API).json["sources"])
    assert client.post(API, json=dict(action=decision, id="mar", other="other", confirmed=True)).json["ok"]
    assert all(not row["duplicates"] for row in client.get(API).json["sources"])

    def change(rid, action):
        rev = client.post(API, json=dict(action="detail", id=rid)).json["revision"]
        return client.post(API, json=dict(id=rid, action=action, revision=rev, confirmed=True))

    assert change("other", "archive").status_code == 409
    assert change("mar", "archive").json["ok"]
    assert client.get("/api/recipe/restaurants").json["count"] == 1
    assert change("mar", "restore").json["ok"]
    assert client.get("/api/recipe/restaurants").json["count"] == 2


def test_preview_merge_and_rollback(restaurant_app, monkeypatch):
    recipe = setup_pair()
    path = storage.USER_DATA_DIR / "user-a/recipe-extractor/data/output/dish-0.json"
    client = signed_in(restaurant_app, "user-a")
    cookbook_path = store_file().with_name("cookbooks.json")
    entry = {"url": recipe["source_url"], "restaurant_id": "other", "menu_item_id": "untouched"}
    cookbook_path.write_text(json.dumps({"cookbooks": [
        {"id": "book", "name": "Book", "recipes": [entry]},
        {"id": "linked", "name": "Linked", "restaurant_id": "other", "recipes": []},
    ]}))
    original_book = cookbook_path.read_bytes()
    previous = store_file().read_bytes(), path.read_bytes()
    preview = dict(id="mar", other="other", action="preview")
    result = client.post(API, json=preview).json
    assert result["impact"]["recipes"] == 1 and result["impact"]["menus"] == 1
    assert result["impact"]["cookbooks"] == 2
    assert result["automatic"] and "name" in result["conflicts"]
    merge = dict(preview, action="merge", choices={"name": "other"}, revision=result["revision"])
    assert client.post(API, json=merge).status_code == 409
    merge["confirmed"] = True
    assert client.post(API, json=dict(merge, revision="old")).status_code == 409
    assert (store_file().read_bytes(), path.read_bytes()) == previous

    def fail(*_):
        raise OSError("Simulated save failure")

    with monkeypatch.context() as patch:
        patch.setattr(menus, "save_menu_store", fail)
        with pytest.raises(OSError, match="Simulated"):
            client.post(API, json=merge)
    assert (store_file().read_bytes(), path.read_bytes()) == previous
    assert cookbook_path.read_bytes() == original_book
    merge["revision"] = client.post(API, json=preview).json["revision"]
    assert client.post(API, json=merge).json["ok"]
    saved = json.loads(store_file().read_text())
    primary, secondary = saved["restaurants"]
    assert primary["restaurant_name"] == "Second Kitchen" and primary["city"] == "Lima"
    assert secondary["merged_into"] == "mar" and secondary["archived_at"]
    assert primary["source_history"][-1]["action"] == "merge"
    for key in ("menus", "sections", "items", "pdf_logs"):
        assert saved[key][0]["restaurant_id"] == "mar"
    recipe["restaurant_id"] = recipe["source_metadata"]["restaurant_id"] = "mar"
    assert json.loads(path.read_text()) == recipe
    entry["restaurant_id"] = "mar"
    assert json.loads(cookbook_path.read_text())["cookbooks"][0]["recipes"] == [entry]
    assert json.loads(cookbook_path.read_text())["cookbooks"][1]["restaurant_id"] == "mar"
    assert client.post(API, json=merge).status_code == 409


def test_menu_import_respects_location_and_archive():
    store = menus.empty_store()
    store["restaurants"] = [
        {"id": "gone", "restaurant_name": "Cafe", "city": "Portland", "archived_at": "2026"},
        {"id": "branch", "restaurant_name": "Cafe", "city": "Salem"},
    ]
    assert menus.find_restaurant(store, "Cafe", location={"city": "Portland"}) is None
    assert menus.find_restaurant(store, "Cafe", location={"city": "Salem"})["id"] == "branch"


def test_directory_in_browser(restaurant_app):
    from pathlib import Path
    from test_ingredient_image_lightbox import run_browser

    seed(1000)
    store = json.loads(store_file().read_text())
    for row in store["restaurants"][:2]:
        row["phone"] = "317-555-0112"
    store["restaurants"][-1]["hours_text"] = "Seasonal hours. Call ahead."
    store["restaurants"][-1]["logo_url"] = "/restaurant_source_logo?restaurant_id=999"
    store_file().write_text(json.dumps(store))
    client = signed_in(restaurant_app, "user-a")
    cookie = client.get_cookie(restaurant_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "restaurant_sources.cjs"
    result = run_browser(restaurant_app, f"require({json.dumps(str(script.resolve()))})", {
        "cookie": {"name": cookie.key, "value": cookie.value},
    })
    assert result["errors"] == []
    edited = next(row for row in json.loads(store_file().read_text())["restaurants"] if row["id"] == "999")
    assert edited["logo_url"] == "/restaurant_source_logo?restaurant_id=999"
