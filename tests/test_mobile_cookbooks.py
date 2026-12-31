"""Phone cookbook library, details, menu and management entry points."""
import json
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image
from flask import session as flask_session

from PushShoppingList.routes import main_routes as routes
from PushShoppingList.services import cookbook_service
from PushShoppingList.services import menu_mega_json_service as snapshots
from PushShoppingList.services import menu_store_service as menus
from PushShoppingList.services import recipe_edit_service as edit
from PushShoppingList.services import recipe_url_service as urls
from test_ingredient_image_lightbox import run_browser
from test_rules_editor import rules_app


@pytest.fixture
def cookbook_client(rules_app):
    client = rules_app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = "user-a"
    with rules_app.test_request_context("/"):
        flask_session["user_id"] = "user-a"
        rows = []
        for i, name in enumerate(["Papas a la Huancaína", "Roast chicken", "Challah"]):
            url = f"https://example.com/dish{i}"
            urls.save_recipe_url_name(url, name)
            edit.save_recipe_output(url, {
                "source_url": url, "recipe_title": name, "favorite": i == 0,
                "notes": "personal recipe notes", "ai_inferred": i == 0,
            })
            rows.append({"url": url, "name": name})
        urls.save_recipe_urls([row["url"] for row in rows])
        rows[0].update(menu_section="Starters", menu_price="$12.50",
                       menu_order_url="https://example.com/order")
        rows[1].update(menu_section="Mains", menu_order_url="javascript:void(0)")
        snapshots.save_menu_mega_json_snapshot({"menu": {"sections": [
            {"section_name": row["menu_section"], "items": [{"item_name": row["name"]}]} for row in rows[:2]
        ]}}, cookbook_id="supper", cookbook_name="Supper Club")
        cookbook_service.save_cookbooks({"cookbooks": [
            {"id": "supper", "name": "Supper Club", "recipes": rows[:2]},
            {"id": "bread", "name": "Breads", "recipes": rows[2:]},
            *[{"id": f"set{i}", "name": f"Collection {i}", "recipes": []} for i in range(10)],
            {"id": "unclassified", "name": "Unclassified", "recipes": []},
        ]})
    return client


def test_mobile_cookbooks_load_one_collection_at_a_time(cookbook_client, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Browsing the library should not build the full cookbook editor")

    monkeypatch.setattr(routes, "cookbooks_context", unexpected)
    monkeypatch.setattr(routes, "recipe_view_rows", unexpected)
    library = cookbook_client.get("/sections/cookbooks?view=library")
    assert library.cache_control.no_store
    books = library.get_json()["books"]
    assert books[0]["name"] == "Supper Club" and books[0]["count"] == 2 and books[0]["menu"]
    assert "Challah" in books[1]["titles"] and not books[1]["menu"]
    assert next(b for b in books if b["id"] == "unclassified")["system"]
    assert b"example.com" not in library.data
    response = cookbook_client.get("/sections/cookbooks?view=cards&id=supper")
    assert response.cache_control.no_store and b"personal recipe notes" not in response.data
    first, second = response.get_json()["cards"]
    assert first["favorite"] and first["section"] == "Starters" and first["price"] == "$12.50"
    assert first["orderUrl"] == "https://example.com/order"
    assert second["orderUrl"] == ""
    choices = cookbook_client.get("/sections/cookbooks?view=choices&id=supper").get_json()["choices"]
    assert [row["name"] for row in choices] == ["Challah"]


def test_only_saved_menu_imports_for_this_cookbook_qualify(cookbook_client, rules_app):
    def check(expected):
        books = cookbook_client.get("/sections/cookbooks?view=library").json["books"]
        assert next(book for book in books if book["id"] == "bread")["menu"] is expected
        detail = cookbook_client.get("/sections/cookbooks?view=cards&id=bread").json
        assert detail["book"]["menu"] is expected

    with rules_app.test_request_context("/"):
        flask_session["user_id"] = "user-a"
        menu = {"menu": {"sections": [{"section_name": "Brunch", "items": [{"item_name": "Challah"}]}]}}
        # Neither matching names nor a recipe moved from another menu link this cookbook.
        other = snapshots.save_menu_mega_json_snapshot(menu, cookbook_id="elsewhere", cookbook_name="Breads")
        catalog = cookbook_service.load_cookbooks()
        cookbook_service.find_cookbook(catalog, "bread")["recipes"][0]["menu_mega_snapshot_id"] = other["id"]
        cookbook_service.save_cookbooks(catalog)
        snapshots.save_menu_mega_json_snapshot({}, cookbook_id="bread")
    check(False)
    with rules_app.test_request_context("/"):
        flask_session["user_id"] = "user-a"
        menu.pop("snapshot_id")
        saved = snapshots.save_menu_mega_json_snapshot(menu, cookbook_id="bread")
        path = snapshots.snapshot_dir() / (saved["id"] + ".json")
    check(True)
    path.unlink()
    check(False)


def test_menu_pdf_needs_a_usable_link(cookbook_client, rules_app):
    for url, expected in [("", False), ("javascript:void(0)", False), ("https://example.com/menu.pdf", True)]:
        with rules_app.test_request_context("/"):
            flask_session["user_id"] = "user-a"
            menus.save_menu_store({"pdf_logs": [{"id": "pdf", "cookbook_id": "bread", "cloudflare_pdf_url": url}]})
        books = cookbook_client.get("/sections/cookbooks?view=library").json["books"]
        assert next(book for book in books if book["id"] == "bread")["menu"] is expected
        detail = cookbook_client.get("/sections/cookbooks?view=cards&id=bread").json
        assert detail["book"]["menu"] is expected
        assert bool(detail["links"]) is expected


def test_mobile_cookbooks_link_only_the_selected_restaurant_and_its_pdfs(cookbook_client, monkeypatch):
    store = {"menus": [
        {"id": "dinner", "cookbook_id": "supper", "menu_title": "Dinner", "restaurant_id": "club"},
        {"id": "dessert", "cookbook_id": "other", "menu_title": "Dessert"},
    ], "restaurants": [{
        "id": "club", "restaurant_name": "Club Kitchen", "cuisine_tags": ["Peruvian"],
        "restaurant_website_url": "https://example.com/club", "phone": "private",
        "ordering_links": [{"url": "https://example.com/order", "provider": "doordash"},
                           {"url": "javascript:alert(1)"}, {"url": "https://example.com/old", "active": False}],
    }]}
    monkeypatch.setattr(routes, "load_menu_store", lambda: store)
    monkeypatch.setattr(routes, "menu_pdf_logs_for_cookbook", lambda book_id: [
        {"id": "first", "menu_id": "dinner", "local_pdf_path": "/private/menu.pdf"},
        {"id": "second", "menu_id": "dinner", "cloudflare_pdf_url": "https://example.com/supper.pdf"},
    ] if book_id == "supper" else [])
    response = cookbook_client.get("/sections/cookbooks?view=cards&id=supper")
    assert b"/private/" not in response.data
    assert [link["url"] for link in response.get_json()["links"]] == [
        "/menus/dinner", "/menus/dinner/pdf/first", "https://example.com/supper.pdf",
    ]
    assert response.get_json()["restaurant"] == {
        "name": "Club Kitchen", "cuisines": ["Peruvian"],
        "links": [{"name": "Website", "url": "https://example.com/club"},
                  {"name": "DoorDash", "url": "https://example.com/order"}],
    }
    store["restaurants"][0].update(
        phone="(317) 555-0123", city="Indianapolis", state="IN", address_line="42 Market St",
        hours_text="Monday 10–5", logo_url="javascript:alert(1)", hero_image_url="https://example.com/cover",
    )
    info = cookbook_client.get("/sections/cookbooks?view=cards&id=supper").json["restaurant"]
    assert info["location"] == "Indianapolis, IN" and info["address"] == "42 Market St, Indianapolis, IN"
    assert info["phone"] == "(317) 555-0123" and info["hours"] == "Monday 10–5"
    assert info["hero"] == "https://example.com/cover" and "logo" not in info and "status" not in info
    store["menus"].append({"id": "second", "cookbook_id": "supper", "restaurant_id": "other"})
    assert not cookbook_client.get("/sections/cookbooks?view=cards&id=supper").get_json()["restaurant"]


def test_cookbook_library_does_not_cross_workspaces(cookbook_client, rules_app):
    other = rules_app.test_client()
    with other.session_transaction() as session:
        session["user_id"] = "user-b"
    guest = rules_app.test_client()
    guest.get("/guest/start")
    for client in (other, guest):
        assert b"Supper Club" not in client.get("/sections/cookbooks?view=library").data
        for view in ("cards", "choices"):
            assert client.get(f"/sections/cookbooks?view={view}&id=supper").status_code == 404


@pytest.fixture
def cover_provider(monkeypatch):
    png = BytesIO()
    Image.new("RGB", (180, 80), "teal").save(png, "PNG")
    calls = []

    def generate(provider, recipe, title, prompt):
        calls.append((provider, prompt))
        return png.getvalue(), provider, "ai_generated_image", False, prompt

    monkeypatch.setattr(routes, "openai_usage_dashboard_for_user", lambda user: {})
    monkeypatch.setattr(edit, "title_image_provider", lambda: edit.TITLE_IMAGE_PROVIDER_OPENAI)
    monkeypatch.setattr(edit, "generate_recipe_cover_image_bytes_for_provider", generate)
    return calls


def test_cookbook_banner_preview_and_persistence(cookbook_client, cover_provider, rules_app, monkeypatch):
    client = cookbook_client
    detail = "/sections/cookbooks?view=cards&id=supper"
    data = client.get(detail).json
    banner = data["banner"]
    assert not banner["cover"] and not cover_provider
    assert client.get(banner["url"].replace("user-a", "user-b")).status_code == 403
    assert client.post(banner["generate"].replace("user-a", "user-b"), json={}).status_code == 403
    guest = rules_app.test_client()
    guest.get("/guest/start")
    assert guest.delete(banner["url"]).status_code == 403
    assert not cover_provider
    preview = client.post(banner["generate"], json={"prompt": "untrusted text"})
    assert preview.status_code == 200 and preview.mimetype == "image/webp" and preview.cache_control.no_store
    provider, prompt = cover_provider[0]
    assert provider == edit.TITLE_IMAGE_PROVIDER_OPENAI
    assert "Papas a la Huancaína" in prompt and "Roast chicken" in prompt
    assert "untrusted" not in prompt and "notes" not in prompt and "example.com" not in prompt
    assert not client.get(detail).json["banner"]["cover"]

    def upload(raw):
        return client.post(banner["url"], data={"cover": (BytesIO(raw), "cover.webp")})

    saved = upload(preview.data).json["cover"]
    assert client.get(saved).cache_control.no_store
    assert Image.open(BytesIO(client.get(saved).data)).size == (180, 80)
    assert upload(b"invalid").status_code == 400
    assert client.patch(banner["url"], json={"favorite": True}).json["favorite"]
    other = rules_app.test_client()
    with other.session_transaction() as session:
        session["user_id"] = "user-b"
    assert other.get(saved).status_code == 403
    assert other.get(saved.replace("user-a", "user-b")).status_code == 404
    monkeypatch.setattr(routes, "openai_usage_dashboard_for_user", lambda user: {"monthly_tokens_remaining": 0})
    assert client.post(banner["generate"], json={}).status_code == 429
    assert len(cover_provider) == 1
    after = client.get(detail).json
    assert after["cards"] == data["cards"] and after["banner"]["cover"] == saved
    assert after["banner"]["favorite"]
    replacement = upload(preview.data).json["cover"]
    assert replacement != saved and client.get(saved).status_code == 404
    assert not client.delete(banner["url"]).json["cover"]
    assert client.get(replacement).status_code == 404
    assert not client.get(detail).json["banner"]["cover"]


def _run_cookbook_browser(cookbook_client, rules_app, *, selection_only=False):
    cookie = cookbook_client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    script = Path(__file__).with_name("browser") / "mobile_cookbooks.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(script.resolve()))})", {
        "name": cookie.key, "value": cookie.value, "selectionOnly": selection_only,
    })
    assert result["errors"] == []


def test_mobile_cookbook_flows(cookbook_client, rules_app, cover_provider):
    _run_cookbook_browser(cookbook_client, rules_app)


def test_filtered_restaurant_selection(cookbook_client, rules_app):
    # Include a longer review list so the search and selection controls run together.
    with rules_app.test_request_context("/"):
        flask_session["user_id"] = "user-a"
        menus.save_menu_store({
            "menus": [{"id": "lunch", "cookbook_id": "set9", "restaurant_id": "garden"}],
            "restaurants": [
                {"id": "garden", "restaurant_name": "Garden Cafe"},
                {"id": "harbor", "restaurant_name": "Harbor Bistro"},
            ],
            "sections": [{"id": "mains", "section_name": "Entrées"}],
            "items": [{"id": "tacos", "menu_section_id": "mains", "url": "https://example.com/garden/3"}],
        })
        catalog = cookbook_service.load_cookbooks()
        book = cookbook_service.find_cookbook(catalog, "set9")
        book["restaurant_id"] = "garden"
        dishes = [("Tomato soup", "APPETIZERS"), ("Onion soup", "APPETIZERS"), ("Salad", "APPETIZERS"),
                  ("Tacos", ""), ("Stew", "Entrées"), ("Wrap", "Entrées"), ("Pie", "")]
        book["recipes"] = [
            dict(url=f"https://example.com/garden/{i}", name=name, menu_section=section)
            for i, (name, section) in enumerate(dishes)
        ]
        for dish in book["recipes"]:
            if dish["name"] in ("Onion soup", "Tacos"):
                dish["restaurant_id"] = "harbor"
            elif dish["name"] == "Stew":
                # The saved recipe matches the restaurant, but the cookbook entry needs syncing.
                edit.save_recipe_output(dish["url"], dict(source_url=dish["url"], recipe_title=dish["name"],
                                                          restaurant_id="garden"))
        cookbook_service.save_cookbooks(catalog)
    _run_cookbook_browser(cookbook_client, rules_app, selection_only=True)


def test_imported_menu_header_uses_the_restaurant_not_the_first_dish(cookbook_client, rules_app, monkeypatch):
    with rules_app.test_request_context("/"):
        flask_session["user_id"] = "user-a"
        catalog = cookbook_service.load_cookbooks()
        dish = catalog["cookbooks"][0]["recipes"][0]
        dish["menu_mega_snapshot_id"] = "imported"
        cookbook_service.save_cookbooks(catalog)
        edit.save_recipe_output(dish["url"], {
            "source_url": dish["url"], "source_menu_url": "https://example.com/menu",
            "restaurant_name": "Imported name", "cuisine_tags": ["Dish only"],
            "restaurant_website_url": "javascript:alert(1)",
        })
    store = {"restaurants": []}
    monkeypatch.setattr(routes, "load_menu_store", lambda: store)
    endpoint = "/sections/cookbooks?view=cards&id=supper"
    assert cookbook_client.get(endpoint).get_json()["restaurant"] == {
        "name": "Imported name", "cuisines": [], "links": [],
    }
    store["restaurants"].append({"source_menu_url": "https://example.com/menu",
                                 "restaurant_name": "Updated name", "cuisine_tags": ["Peruvian"]})
    first = cookbook_client.get(endpoint, headers={"Accept": "application/x-ndjson"}).data.splitlines()[0]
    assert json.loads(first)["restaurant"] == {"name": "Updated name", "cuisines": ["Peruvian"], "links": []}


def test_restaurant_link_overrides_import_without_changing_dishes(cookbook_client, rules_app):
    client = cookbook_client
    with rules_app.test_request_context("/"):
        flask_session["user_id"] = "user-a"
        books = cookbook_service.load_cookbooks()
        books["cookbooks"][0]["recipes"][0]["restaurant_id"] = "original"
        cookbook_service.save_cookbooks(books)
        before = cookbook_service.load_cookbooks()
        menus.save_menu_store({"restaurants": [
            {"id": "original", "restaurant_name": "Harbor", "city": "Miami"},
            {"id": "new", "restaurant_name": "Harbor", "city": "Boston"},
            {"id": "old", "restaurant_name": "Closed", "archived_at": "2026"},
        ]})
    cards = "/sections/cookbooks?view=cards&id=supper"
    banner = client.get(cards).json["banner"]
    assert banner["restaurantId"] == "original" and not banner["linkedId"]
    endpoint = banner["restaurantUrl"]
    assert client.get(endpoint.replace("user-a", "user-b")).status_code == 403
    assert rules_app.test_client().put(endpoint, json={}).status_code == 401
    assert client.get(endpoint.replace("supper", "unknown")).status_code == 404
    assert client.get(endpoint + "&view=edit&id=new").status_code == 409
    choices = client.get(endpoint + "&view=choices")
    assert choices.cache_control.no_store
    assert [r["id"] for r in choices.json["choices"]] == ["new", "original"]
    assert client.put(endpoint, json={"restaurant_id": "new"}).status_code == 400
    for rid in ("old", "missing"):
        assert client.put(endpoint, json=dict(previous_id="", restaurant_id=rid)).status_code == 409
    change = dict(previous_id="", restaurant_id="new")
    response = client.put(endpoint, json=change)
    assert response.json["linkedId"] == "new" and response.json["restaurant"]["location"] == "Boston"
    assert client.put(endpoint, json=change).status_code == 409
    assert client.delete(endpoint, json={"previous_id": ""}).status_code == 409
    assert client.patch(banner["url"], json={"favorite": True}).status_code == 200
    assert client.get(cards).json["banner"]["linkedId"] == "new"
    assert client.get("/api/menu-library").json["menus"][0]["restaurant"] == "Harbor"
    assert b"<h1>Harbor</h1>" in client.get("/menus/from-cookbook/supper").data
    assert client.get(endpoint + "&view=edit&id=new").json["editor"]["restaurant"]["restaurant_id"] == "new"
    with rules_app.test_request_context("/"):
        flask_session["user_id"] = "user-a"
        after = cookbook_service.load_cookbooks()
        before["cookbooks"][0].update(restaurant_id="new", favorite=True)
        assert after == before
    directory = "/api/master-data/restaurant-sources"
    source = next(row for row in client.get(directory).json["sources"] if row["id"] == "new")
    assert source["cookbooks"] == [{"id": "supper", "name": "Supper Club"}]
    assert client.post(directory, json=dict(action="archive", id="new", revision=source["revision"],
                                            confirmed=True)).status_code == 409
    reset = client.delete(endpoint, json={"previous_id": "new"})
    assert reset.json["restaurantId"] == "original" and not reset.json["linkedId"]
    assert client.get(cards).json["restaurant"]["location"] == "Miami"


def _recipe_restaurant_fixture(client, app):
    with app.test_request_context("/"):
        flask_session["user_id"] = "user-a"
        books = cookbook_service.load_cookbooks()
        book, other = books["cookbooks"][:2]
        first, second = book["recipes"]
        first["restaurant_id"] = "old"
        other["recipes"].append(first.copy())
        book["recipes"].append({"url": "https://example.com/stub", "name": "Menu only"})
        cookbook_service.save_cookbooks(books)
        menus.save_menu_store({
            "restaurants": [{"id": "old", "restaurant_name": "First Cafe"},
                            {"id": "target", "restaurant_name": "Second Cafe",
                             "source_menu_url": "https://example.com/second"}],
            "menus": [{"id": "dinner", "restaurant_id": "old", "source_url": "https://example.com/first"}],
            "items": [{"id": "one", "menu_id": "dinner", "restaurant_id": "old"}],
        })
        saved = edit.load_recipe_output_metadata(first["url"])
        saved.update(restaurant_id="old", menu_item_url="https://example.com/one", menu_price="$12.50",
                     menu_id="dinner", source_metadata={"restaurant_id": "old", "menu_item_id": "one",
                                                        "menu_order_url": "https://example.com/order"})
        edit.save_recipe_output(first["url"], saved)
    banner = client.get("/sections/cookbooks?view=cards&id=supper").json["banner"]
    assert client.put(banner["restaurantUrl"], json=dict(restaurant_id="target", previous_id="")).status_code == 200
    return banner["applyRestaurantUrl"] + "&id=target"


def test_apply_restaurant_preview_and_confirm(cookbook_client, rules_app):
    client = cookbook_client
    endpoint = _recipe_restaurant_fixture(client, rules_app)
    assert client.get(endpoint.replace("user-a", "user-b")).status_code == 403
    assert client.get(endpoint.replace("id=target", "id=old")).status_code == 409
    preview = client.get(endpoint)
    assert preview.cache_control.no_store
    assert preview.json["summary"] == dict(total=3, assign=2, replace=1, sync=0, unchanged=0,
                                           shared=1, entriesOnly=1)
    dishes = preview.json["unlinked"]
    assert len({dish.pop("id") for dish in dishes}) == 3
    assert dishes == [
        dict(name="Papas a la Huancaína", section="Starters", reason="replace", restaurant="First Cafe",
             shared=True, entryOnly=False),
        dict(name="Roast chicken", section="Mains", reason="assign", shared=False, entryOnly=False),
        dict(name="Menu only", section="", reason="assign", shared=False, entryOnly=True),
    ]
    assert b"personal recipe notes" not in preview.data
    revision = preview.json["revision"]
    assert client.post(endpoint, json=dict(revision=revision)).status_code == 400
    assert client.post(endpoint, json=dict(confirmed=True, revision="stale")).status_code == 409
    with rules_app.test_request_context("/"):
        flask_session["user_id"] = "user-a"
        assert edit.load_recipe_output_metadata("https://example.com/dish0")["restaurant_id"] == "old"
        assert not edit.load_recipe_output_metadata("https://example.com/dish1").get("restaurant_id")
    confirm = dict(confirmed=True, revision=revision)
    assert client.post(endpoint, json=confirm).status_code == 200
    assert client.post(endpoint, json=confirm).status_code == 409
    after = client.get(endpoint).json
    assert after["summary"]["unchanged"] == 3 and after["unlinked"] == []
    with rules_app.test_request_context("/"):
        flask_session["user_id"] = "user-a"
        book, other = cookbook_service.load_cookbooks()["cookbooks"][:2]
        assert all(row["restaurant_id"] == "target" for row in book["recipes"])
        assert other["recipes"][-1]["restaurant_id"] == "old"
        first = edit.load_recipe_output_metadata("https://example.com/dish0")
        assert first["source_metadata"] == {"restaurant_id": "target", "menu_order_url": "https://example.com/order"}
        assert first["menu_item_url"] == "https://example.com/one" and first["menu_price"] == "$12.50"
        assert first["notes"] == "personal recipe notes" and first["favorite"]
        metadata = edit.editable_recipe_menu_metadata(first)
        assert metadata["restaurant_name"] == "Second Cafe" and not metadata["menu_id"]
        assert metadata["source_menu_url"] == "https://example.com/second"
        assert menus.load_menu_store()["menus"][0]["restaurant_id"] == "old"
        assert edit.load_recipe_output_metadata("https://example.com/dish1")["restaurant_id"] == "target"
        assert not edit.load_recipe_output_metadata("https://example.com/dish2").get("restaurant_id")
        assert edit.load_recipe_output_metadata("https://example.com/stub") is None


def test_card_link_manager_validates_and_saves_only_changes(cookbook_client, rules_app, monkeypatch):
    client = cookbook_client
    endpoint = _recipe_restaurant_fixture(client, rules_app) + "&view=manage"

    def count():
        books = client.get("/sections/cookbooks?view=library").json["books"]
        return next(b["linkedRecipeCount"] for b in books if b["id"] == "supper")

    initial = client.get(endpoint).json
    assert count() == 0 and initial["linked"] == []
    first, second, stub = (dish["id"] for dish in initial["unlinked"])
    add = dict(confirmed=True, revision=initial["revision"], selected=[first, stub])
    assert client.patch(endpoint, json=add).json == {"applied": 2, "removed": 0}
    preview = client.get(endpoint).json
    assert count() == preview["summary"]["unchanged"] == 2
    assert [d["id"] for d in preview["linked"]] == [first, stub]
    assert preview["linked"][0]["shared"] and preview["linked"][1]["entryOnly"]
    assert [d["id"] for d in preview["unlinked"]] == [second]
    change = dict(confirmed=True, revision=preview["revision"], selected=[second], unlink=[first])
    assert client.patch(endpoint.replace("user-a", "user-b"), json=change).status_code == 403
    assert client.patch(endpoint.replace("&view=manage", ""), json=change).status_code == 400
    assert client.patch(endpoint, json=dict(change, confirmed=False)).status_code == 400
    for invalid in ([second], [first, first], [None], "all"):
        assert client.patch(endpoint, json=dict(change, unlink=invalid)).status_code == 400
    assert client.patch(endpoint, json=dict(change, unlink=["other"])).status_code == 409
    assert client.patch(endpoint, json=dict(change, selected=[], unlink=[second])).status_code == 409
    with monkeypatch.context() as patch:
        def fail(_):
            raise OSError("Simulated save error")
        patch.setattr(cookbook_service, "save_cookbooks", fail)
        assert client.patch(endpoint, json=change).status_code == 409
    assert client.get(endpoint).json == preview
    assert client.patch(endpoint, json=change).json == {"applied": 1, "removed": 1}
    assert client.patch(endpoint, json=change).status_code == 409
    after = client.get(endpoint).json
    assert count() == 2 and [d["id"] for d in after["linked"]] == [second, stub]
    remove = dict(confirmed=True, revision=after["revision"], selected=[], unlink=[stub])
    assert client.patch(endpoint, json=remove).json == {"applied": 0, "removed": 1}
    assert count() == 1
    with rules_app.test_request_context("/"):
        flask_session["user_id"] = "user-a"
        book, other = cookbook_service.load_cookbooks()["cookbooks"][:2]
        assert book["restaurant_id"] == "target" and other["recipes"][-1]["restaurant_id"] == "old"
        recipe = edit.load_recipe_output_metadata("https://example.com/dish0")
        assert not recipe.get("restaurant_id") and not recipe["source_metadata"].get("restaurant_id")
        assert recipe["notes"] == "personal recipe notes" and recipe["favorite"]
        assert recipe["source_metadata"]["menu_order_url"] == "https://example.com/order"
        assert edit.load_recipe_output_metadata("https://example.com/stub") is None
        saved = edit.load_recipe_output_metadata("https://example.com/dish1")
        saved["restaurant_id"] = "old"
        edit.save_recipe_output("https://example.com/dish1", saved)
    # A matching cookbook row with a different saved recipe source is not a complete link.
    assert count() == client.get(endpoint).json["summary"]["unchanged"] == 0


def test_apply_restaurant_to_selected_recipes_only(cookbook_client, rules_app):
    client = cookbook_client
    endpoint = _recipe_restaurant_fixture(client, rules_app)
    preview = client.get(endpoint).json
    first, second, stub = preview["unlinked"]
    payload = dict(confirmed=True, revision=preview["revision"], selected=[second["id"], stub["id"]])
    assert client.patch(endpoint.replace("user-a", "user-b"), json=payload).status_code == 403
    assert client.patch(endpoint, json=dict(payload, confirmed=False)).status_code == 400
    assert client.post(endpoint, json=payload).status_code == 400
    for invalid in (None, [], "all", [None], [first["id"]] * 2):
        assert client.patch(endpoint, json=dict(payload, selected=invalid)).status_code == 400
    assert client.patch(endpoint, json=dict(payload, selected=[first["id"], "unknown"])).status_code == 409
    assert client.get(endpoint).json == preview
    with rules_app.test_request_context("/"):
        flask_session["user_id"] = "user-a"
        before = cookbook_service.load_cookbooks()
        original = edit.load_recipe_output_metadata("https://example.com/dish0")
    assert client.patch(endpoint, json=payload).json == {"applied": 2}
    assert client.patch(endpoint, json=payload).status_code == 409
    after = client.get(endpoint).json
    assert after["summary"]["unchanged"] == 2 and after["unlinked"] == [first]
    assert client.patch(endpoint, json=dict(payload, revision=after["revision"])).status_code == 409
    with rules_app.test_request_context("/"):
        flask_session["user_id"] = "user-a"
        for row in before["cookbooks"][0]["recipes"][1:]:
            row["restaurant_id"] = "target"
        assert cookbook_service.load_cookbooks() == before
        assert edit.load_recipe_output_metadata("https://example.com/dish0") == original
        assert edit.load_recipe_output_metadata("https://example.com/dish1")["restaurant_id"] == "target"
        assert edit.load_recipe_output_metadata("https://example.com/stub") is None


@pytest.mark.parametrize("method", ["post", "patch"])
def test_apply_restaurant_rechecks_membership_and_rolls_back(cookbook_client, rules_app, monkeypatch, method):
    client = cookbook_client
    endpoint = _recipe_restaurant_fixture(client, rules_app)
    preview = client.get(endpoint).json
    confirm = dict(confirmed=True, revision=preview["revision"])
    if method == "patch":
        confirm["selected"] = [preview["unlinked"][0]["id"]]
    submit = getattr(client, method)
    with rules_app.test_request_context("/"):
        flask_session["user_id"] = "user-a"
        catalog = cookbook_service.load_cookbooks()
        catalog["cookbooks"][0]["recipes"].pop()
        cookbook_service.save_cookbooks(catalog)
    assert submit(endpoint, json=confirm).status_code == 409
    preview = client.get(endpoint).json

    def fail(_):
        raise OSError("Simulated cookbook write failure")

    monkeypatch.setattr(cookbook_service, "save_cookbooks", fail)
    response = submit(endpoint, json=dict(confirm, revision=preview["revision"]))
    assert response.status_code == 409 and "No changes were kept" in response.json["error"]
    assert client.get(endpoint).json == preview


def test_apply_restaurant_syncs_already_matched_dishes(cookbook_client, rules_app):
    client = cookbook_client
    with rules_app.test_request_context("/"):
        flask_session["user_id"] = "user-a"
        book = cookbook_service.load_cookbooks()
        dish = book["cookbooks"][0]["recipes"][0]
        dish["menu_mega_snapshot_id"] = "imported"
        cookbook_service.save_cookbooks(book)
        source = "https://example.com/menu"
        menus.save_menu_store({"restaurants": [dict(id="matched", restaurant_name="Cafe", source_menu_url=source)]})
        saved = dict(source_url=dish["url"], restaurant_id="matched", source_menu_url=source,
                     source_metadata={"restaurant_id": "matched", "menu_item_id": "one"})
        edit.save_recipe_output(dish["url"], saved)
    banner = client.get("/sections/cookbooks?view=cards&id=supper").json["banner"]
    assert banner["restaurantId"] == "matched" and not banner["linkedId"]
    endpoint = banner["applyRestaurantUrl"] + "&id=matched"
    preview = client.get(endpoint).json
    assert preview["summary"]["sync"] == 1 and preview["summary"]["assign"] == 1
    assert [dish["reason"] for dish in preview["unlinked"]] == ["sync", "assign"]
    applied = client.post(endpoint, json=dict(revision=preview["revision"], confirmed=True))
    assert applied.json["linkedId"] == "matched"
    with rules_app.test_request_context("/"):
        flask_session["user_id"] = "user-a"
        assert edit.load_recipe_output_metadata(dish["url"]) == saved


def test_cookbook_stream_is_ordered_private_and_complete(cookbook_client, rules_app):
    """The first usable rows arrive before the remainder. Browsing stays read-only."""
    with rules_app.test_request_context("/"):
        flask_session["user_id"] = "user-a"
        data = cookbook_service.load_cookbooks()
        rows = data["cookbooks"][0]["recipes"]
        rows.extend({"url": f"https://example.com/new{i}", "name": f"New {i}"}
                    for i in range(115))
        cookbook_service.save_cookbooks(data)
        before = cookbook_service.load_cookbooks()

    page = cookbook_client.get("/cookbooks")
    assert page.status_code == 200 and page.cache_control.private and page.cache_control.no_store
    assert b"cookbook-collection.js" in page.data and b'id="mobileCookbooks"' in page.data
    endpoint = "/sections/cookbooks?view=cards&id=supper"
    headers = {"Accept": "application/x-ndjson"}
    result = cookbook_client.get(endpoint, headers=headers)
    assert result.mimetype == "application/x-ndjson"
    assert result.cache_control.private and result.cache_control.no_store
    body = result.data
    assert b"personal recipe notes" not in body
    first, *remaining = map(json.loads, body.splitlines())
    assert len(first["cards"]) == 16
    assert first["book"]["count"] == 117
    cards = first["cards"] + [entry for group in remaining for entry in group]
    assert [card["url"] for card in cards] == [item["url"] for item in rows]
    assert cards == cookbook_client.get(endpoint).get_json()["cards"]
    other = rules_app.test_client()
    with other.session_transaction() as session:
        session["user_id"] = "user-b"
    assert other.get(endpoint, headers=headers).status_code == 404
    with rules_app.test_request_context("/"):
        flask_session["user_id"] = "user-a"
        assert before == cookbook_service.load_cookbooks()


def test_indexed_menu_precedence_matches_original():
    items = [
        dict(id="a", item_name="Same name", cookbook_id="other", url="https://example.com/a"),
        dict(id="b", item_name="Same name", cookbook_id="supper", url="https://example.com/b"),
        dict(id="c", item_name="Same name", cookbook_id="supper", url="https://example.com/c"),
    ]
    store = {"items": items}
    indexed = cookbook_service.indexed_menu_store(store)
    for row in (dict(name="Same name"), dict(name="Same name", menu_item_id="c"),
                dict(name="Same name", source_url=items[2]["url"], menu_order_url=items[0]["url"]),
                dict(name="Missing")):
        expected = cookbook_service.menu_store_item_for_recipe(row, store, "supper")
        assert cookbook_service.menu_store_item_for_recipe(row, indexed, "supper") == expected
