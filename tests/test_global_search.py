import json
import os
from pathlib import Path
from urllib.parse import parse_qs
from urllib.parse import parse_qsl
from urllib.parse import urlsplit

from bs4 import BeautifulSoup


ROOT = Path(__file__).resolve().parents[1]


def write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def seed_workspace(root, recipe_name="Tomato Soup", pantry_name="Fresh Tomato"):
    root.mkdir(parents=True, exist_ok=True)
    recipe_url = "https://example.test/recipes/tomato-soup"
    (root / "urls.txt").write_text(recipe_url + "\n", encoding="utf-8")
    (root / "shopping_list.txt").write_text("Tomatoes\nBasil\n", encoding="utf-8")
    write_json(root / "cookbooks.json", {
        "cookbooks": [{
            "id": "weeknight",
            "name": "Weeknight Favorites",
            "recipes": [{
                "url": recipe_url,
                "name": recipe_name,
                "description": "A quick garden soup",
                "ingredients": ["tomatoes", "basil"],
            }],
        }],
    })
    write_json(root / "restaurant_menus.json", {
        "restaurants": [{
            "id": "restaurant-1",
            "restaurant_name": "Garden Cafe",
            "city": "Indianapolis",
        }],
        "menus": [{
            "id": "menu-1",
            "restaurant_id": "restaurant-1",
            "menu_title": "Garden Lunch Menu",
        }],
        "sections": [{
            "id": "section-1",
            "menu_id": "menu-1",
            "section_name": "Soups",
        }],
        "items": [{
            "id": "item-1",
            "menu_id": "menu-1",
            "restaurant_id": "restaurant-1",
            "menu_section_id": "section-1",
            "item_name": "Tomato Bisque",
            "menu_description": "Creamy tomato soup",
        }],
        "pdf_logs": [],
    })
    write_json(root / "pantry_inventory.json", {
        "items": [{
            "id": "pantry-1",
            "ingredient_name": pantry_name,
            "product_name": pantry_name,
            "storage_location": "fridge",
            "status": "available",
        }],
    })
    write_json(root / "meal_plan.json", {
        "meals": [{
            "id": "meal-1",
            "date": "2026-07-12",
            "meal_type": "dinner",
            "recipe_url": recipe_url,
            "recipe_name": recipe_name,
        }],
    })
    write_json(root / "recipe-extractor" / "data" / "recipe_ingredients.json", {
        recipe_url: {
            "url": recipe_url,
            "name": recipe_name,
            "ingredients": ["tomatoes", "basil"],
        },
    })
    write_json(root / "recipe-extractor" / "data" / "store_settings.json", {
        "stores": {
            "market": {
                "label": "Neighborhood Market",
                "url": "https://market.example/search?q=",
                "urlStoreSelector": "https://market.example/stores",
            },
        },
        "enabled_stores": ["market"],
    })
    return recipe_url


def configured_app(monkeypatch, tmp_path):
    from PushShoppingList.app import create_app
    from PushShoppingList.services import global_search_service
    from PushShoppingList.services import recipe_master_data_service
    from PushShoppingList.services import storage_service
    from PushShoppingList.services import user_account_service

    user_data = tmp_path / "users"
    monkeypatch.setattr(storage_service, "USER_DATA_DIR", user_data)
    monkeypatch.setattr(storage_service, "GUEST_DATA_DIR", tmp_path / "guests")
    monkeypatch.setattr(recipe_master_data_service, "RECIPE_MASTER_DB_PATH", tmp_path / "recipe_master.sqlite3")
    monkeypatch.setattr(user_account_service, "USERS_FILE", tmp_path / "accounts.json")
    user_account_service.save_users({
        "users": [
            {
                "user_id": "user-one",
                "email": "one@example.test",
                "first_name": "User",
                "last_name": "One",
                "account_status": "active",
            },
            {
                "user_id": "user-two",
                "email": "two@example.test",
                "first_name": "User",
                "last_name": "Two",
                "account_status": "active",
            },
        ],
    })
    seed_workspace(user_data / "user-one")
    seed_workspace(
        user_data / "user-two",
        recipe_name="Foreign Secret Recipe",
        pantry_name="Foreign Secret Pantry Item",
    )

    with recipe_master_data_service.recipe_master_connection() as connection:
        connection.execute(
            """
            INSERT INTO ingredients
                (user_id, name, normalized_name, store_section, image_url, image_path, created_at, updated_at)
            VALUES (?, ?, ?, ?, '', '', ?, ?)
            """,
            ("user-one", "Tomato", "tomato", "PRODUCE", "2026-07-12T00:00:00Z", "2026-07-12T00:00:00Z"),
        )
        connection.execute(
            """
            INSERT INTO ingredients
                (user_id, name, normalized_name, store_section, image_url, image_path, created_at, updated_at)
            VALUES (?, ?, ?, ?, '', '', ?, ?)
            """,
            ("user-two", "Foreign Secret Spice", "foreign secret spice", "SPICES & SEASONINGS", "2026-07-12T00:00:00Z", "2026-07-12T00:00:00Z"),
        )

    global_search_service.clear_global_search_cache()
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "global-search-tests-deterministic-secret-key-2026",
    })
    return app, user_data


def sign_in(client, user_id):
    with client.session_transaction() as session:
        session["user_id"] = user_id


def flattened_results(payload):
    return [result for group in payload.get("groups", []) for result in group.get("results", [])]


def assert_private_no_store(response):
    assert response.headers.get("Cache-Control") == "private, no-store"
    assert response.headers.get("Pragma") == "no-cache"


def test_global_search_is_authenticated_grouped_limited_and_user_scoped(monkeypatch, tmp_path):
    app, _user_data = configured_app(monkeypatch, tmp_path)

    with app.test_client() as client:
        unauthorized = client.get("/api/global-search?q=tomato")
        assert unauthorized.status_code == 401

        sign_in(client, "user-one")
        legacy_target = client.get("/api/global-search?q=tom&limit=8&user_id=user-two")
        response = client.get(legacy_target.headers["Location"])
        infix_response = client.get(
            "/api/global-search?viewer_user_id=user-one&q=mato&limit=8",
        )

    assert legacy_target.status_code == 302
    assert parse_qsl(urlsplit(legacy_target.headers["Location"]).query) == [
        ("viewer_user_id", "user-one"),
        ("q", "tom"),
        ("limit", "8"),
    ]
    assert_private_no_store(unauthorized)
    assert_private_no_store(legacy_target)
    assert response.status_code == 200
    assert_private_no_store(response)
    payload = response.get_json()
    results = flattened_results(payload)
    groups = {group["key"] for group in payload["groups"]}

    assert payload["ok"] is True
    assert payload["query"] == "tom"
    assert len(results) <= 8
    assert {"recipes", "ingredients", "menus", "shopping-lists", "pantry"}.intersection(groups)
    assert any(result["title"] == "Tomato Soup" for result in results)
    assert all("Foreign Secret" not in result["title"] for result in results)
    assert all(set(result) == {"id", "title", "type", "secondary", "url", "thumbnail_url", "icon"} for result in results)
    recipe_result = next(result for result in results if result["title"] == "Tomato Soup")
    assert urlsplit(recipe_result["url"]).path == "/recipe/edit"
    assert parse_qs(urlsplit(recipe_result["url"]).query) == {
        "viewer_user_id": ["user-one"],
        "url": ["https://example.test/recipes/tomato-soup"],
    }
    assert parse_qs(urlsplit(recipe_result["thumbnail_url"]).query) == {
        "viewer_user_id": ["user-one"],
        "url": ["https://example.test/recipes/tomato-soup"],
    }
    assert any(result["title"] == "Tomato Soup" for result in flattened_results(infix_response.get_json()))


def test_global_search_does_not_build_record_projection_below_two_characters(monkeypatch, tmp_path):
    app, _user_data = configured_app(monkeypatch, tmp_path)
    from PushShoppingList.services import global_search_service

    monkeypatch.setattr(
        global_search_service,
        "cached_projection",
        lambda: (_ for _ in ()).throw(AssertionError("record projection should not be loaded")),
    )
    with app.test_client() as client:
        sign_in(client, "user-one")
        response = client.get("/api/global-search?viewer_user_id=user-one&q=r")

    payload = response.get_json()
    assert response.status_code == 200
    assert payload["query_too_short"] is True
    assert payload["groups"] == []


def test_global_search_typed_group_order_and_header_caps():
    from PushShoppingList.services import global_search_service

    assert [key for key, _label in global_search_service.GROUPS] == [
        "recipes",
        "ingredients",
        "menus",
        "restaurants",
        "cookbooks",
        "shopping-lists",
        "pantry",
        "meal-planner",
        "stores",
        "equipment",
        "pages",
    ]
    assert dict(global_search_service.GROUPS)["meal-planner"] == "MEAL PLAN"

    ranked = [
        (1000 - index, {"group": group, "title": f"{group}-{index}"})
        for group in global_search_service.HEADER_GROUP_LIMITS
        for index in range(6)
    ]
    visible = global_search_service.limited_header_results(ranked, 12)
    counts = {}
    for _score, item in visible:
        counts[item["group"]] = counts.get(item["group"], 0) + 1

    assert len(visible) == 12
    assert all(
        count <= global_search_service.HEADER_GROUP_LIMITS[group]
        for group, count in counts.items()
    )
    assert global_search_service.HEADER_GROUP_LIMITS["recipes"] == 4
    assert global_search_service.HEADER_GROUP_LIMITS["ingredients"] == 3
    assert global_search_service.HEADER_GROUP_LIMITS["menus"] == 3
    assert global_search_service.HEADER_GROUP_LIMITS["restaurants"] == 3
    assert global_search_service.HEADER_GROUP_LIMITS["pages"] == 2

    page_urls = {title: url for title, _secondary, url in global_search_service.PAGE_SHORTCUTS}
    assert page_urls["Shopping Lists"] == "/#shoppingViewsSection"
    assert page_urls["Pantry"] == "/#aiPantrySection"
    assert page_urls["Import Recipes"] == "/#recipeUrlsPage"
    assert page_urls["Import Menus"] == "/#menuUrlPage"


def test_master_data_search_candidate_uses_session_scoped_page_url(monkeypatch, tmp_path):
    app, _user_data = configured_app(monkeypatch, tmp_path)
    from flask import session
    from PushShoppingList.services import global_search_service

    with app.test_request_context("/"):
        session["user_id"] = "user-one"
        item = global_search_service.master_data_candidate("ingredients", {
            "id": 42,
            "user_id": "user-two",
            "name": "Café & Honey",
            "normalized_name": "cafe honey",
            "store_section": "PANTRY",
            "usage_count": 2,
        })

    split = urlsplit(item["url"])
    assert split.path == "/admin/master-data/ingredients"
    assert parse_qsl(split.query) == [
        ("edit_ingredient_id", "42"),
    ]
    assert "user_id" not in parse_qs(split.query)


def test_recent_global_search_records_are_actual_sanitized_and_workspace_scoped(monkeypatch, tmp_path):
    app, _user_data = configured_app(monkeypatch, tmp_path)

    with app.test_client() as client:
        sign_in(client, "user-one")
        typed = client.get(
            "/api/global-search?viewer_user_id=user-one&q=tomato&limit=12",
        ).get_json()
        recipe = next(
            result
            for group in typed["groups"]
            if group["key"] == "recipes"
            for result in group["results"]
        )

        recorded = client.post("/api/global-search/recent", json={
            "group": "recipes",
            "id": recipe["id"],
            "title": "Spoofed title",
            "url": "https://evil.example/steal",
        })
        client.post("/api/global-search/recent", json={"group": "pantry", "id": "pantry-1"})
        client.post("/api/global-search/recent", json={"group": "recipes", "id": recipe["id"]})
        user_one_recent_redirect = client.get(
            "/api/global-search?viewer_user_id=user-one&q=&limit=99",
        )
        user_one_recent = client.get(user_one_recent_redirect.headers["Location"])

        with client.session_transaction() as user_two_session:
            user_two_session["user_id"] = "user-two"
        user_two_recent = client.get(
            "/api/global-search?viewer_user_id=user-two",
        )

    assert recorded.status_code == 200
    assert user_one_recent_redirect.status_code == 302
    assert parse_qsl(urlsplit(user_one_recent_redirect.headers["Location"]).query) == [
        ("viewer_user_id", "user-one"),
    ]
    recorded_result = recorded.get_json()["result"]
    assert recorded_result["title"] == "Tomato Soup"
    assert recorded_result["url"].startswith("/")
    assert "evil.example" not in recorded_result["url"]

    user_one_payload = user_one_recent.get_json()
    assert user_one_payload["total_count"] == 2
    assert user_one_payload["groups"][0]["key"] == "recent"
    assert len(user_one_payload["groups"][0]["results"]) <= 4
    assert user_one_payload["groups"][0]["results"][0]["title"] == "Tomato Soup"
    assert user_one_payload["groups"][0]["results"][0]["tracking_group"] == "recipes"
    assert user_one_payload["groups"][0]["results"][1]["tracking_group"] == "pantry"
    assert user_two_recent.get_json()["groups"] == []

def test_recent_global_search_empty_read_never_builds_broad_projection(monkeypatch, tmp_path):
    app, _user_data = configured_app(monkeypatch, tmp_path)
    from PushShoppingList.services import global_search_service

    monkeypatch.setattr(
        global_search_service,
        "cached_projection",
        lambda: (_ for _ in ()).throw(AssertionError("empty recent lookup must stay lightweight")),
    )
    with app.test_client() as client:
        sign_in(client, "user-one")
        response = client.get("/api/global-search?viewer_user_id=user-one")

    assert response.status_code == 200
    assert response.get_json()["groups"] == []


def test_recent_global_search_rejects_non_record_and_stale_ids(monkeypatch, tmp_path):
    app, _user_data = configured_app(monkeypatch, tmp_path)

    with app.test_client() as client:
        sign_in(client, "user-one")
        malformed_result = client.post("/api/global-search/recent", json=["recipes", "anything"])
        page_result = client.post("/api/global-search/recent", json={"group": "pages", "id": "page:1"})
        stale_result = client.post("/api/global-search/recent", json={"group": "recipes", "id": "missing"})

    assert malformed_result.status_code == 400
    assert page_result.status_code == 400
    assert stale_result.status_code == 404


def test_recent_global_search_discards_unsafe_stored_urls(monkeypatch, tmp_path):
    app, user_data = configured_app(monkeypatch, tmp_path)
    write_json(user_data / "user-one" / "global_search_recent.json", {
        "records": [{
            "group": "recipes",
            "viewed_at": "2026-07-12T00:00:00Z",
            "result": {
                "id": "unsafe",
                "title": "Unsafe",
                "type": "Recipe",
                "secondary": "",
                "url": "https://evil.example/steal",
                "thumbnail_url": "javascript:alert(1)",
                "icon": "recipes",
            },
        }],
    })

    with app.test_client() as client:
        sign_in(client, "user-one")
        payload = client.get(
            "/api/global-search?viewer_user_id=user-one",
        ).get_json()

    assert payload["groups"] == []


def test_global_search_projection_rebuilds_after_scoped_source_changes(monkeypatch, tmp_path):
    app, user_data = configured_app(monkeypatch, tmp_path)

    with app.test_client() as client:
        sign_in(client, "user-one")
        before = client.get(
            "/api/global-search?viewer_user_id=user-one&q=dragonfruit",
        ).get_json()
        assert before["total_count"] == 0

        pantry_path = user_data / "user-one" / "pantry_inventory.json"
        write_json(pantry_path, {
            "items": [{
                "id": "pantry-new",
                "ingredient_name": "Dragonfruit",
                "product_name": "Dragonfruit",
                "status": "available",
            }],
        })
        stat = pantry_path.stat()
        os.utime(pantry_path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))

        after = client.get(
            "/api/global-search?viewer_user_id=user-one&q=dragon",
        ).get_json()

    assert any(result["title"] == "Dragonfruit" for result in flattened_results(after))


def test_full_search_results_route_renders_group_counts_and_filters(monkeypatch, tmp_path):
    app, _user_data = configured_app(monkeypatch, tmp_path)

    with app.test_client() as client:
        sign_in(client, "user-one")
        response = client.get(
            "/search?viewer_user_id=user-one&q=tomato&type=recipes",
        )

    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "Search results" in html
    assert "Tomato Soup" in html
    assert "RECIPES" in html
    assert "Fresh Tomato" not in html
    assert html.count('data-app-header') == 1


def test_registered_search_urls_canonicalize_once_and_reject_bad_viewers(monkeypatch, tmp_path):
    app, _user_data = configured_app(monkeypatch, tmp_path)
    complex_query = "café & honey / 50% + ?=yes"

    with app.test_client() as client:
        sign_in(client, "user-one")
        missing = client.get(
            "/api/global-search",
            query_string={
                "q": f"  {complex_query}  ",
                "type": "RECIPES",
                "limit": "008",
                "user_id": "user-two",
                "ignored": "remove-me",
            },
        )
        canonical = client.get(missing.headers["Location"], follow_redirects=True)
        blank = client.get("/search?viewer_user_id=&q=tomato")
        mismatch = client.get(
            "/api/global-search?viewer_user_id=USER-ONE&q=tomato",
        )
        duplicate = client.get(
            "/search?viewer_user_id=user-one&viewer_user_id=user-one&q=tomato",
        )

    assert missing.status_code == 302
    assert parse_qsl(urlsplit(missing.headers["Location"]).query) == [
        ("viewer_user_id", "user-one"),
        ("q", complex_query),
        ("type", "recipes"),
        ("limit", "8"),
    ]
    assert "%2525" not in missing.headers["Location"]
    assert canonical.status_code == 200
    assert len(canonical.history) == 0
    assert canonical.get_json()["query"] == complex_query
    assert {group["key"] for group in canonical.get_json()["groups"]} <= {"recipes"}
    assert blank.status_code == 302
    assert parse_qsl(urlsplit(blank.headers["Location"]).query) == [
        ("viewer_user_id", "user-one"),
        ("q", "tomato"),
    ]
    assert mismatch.status_code == 403
    assert "USER-ONE" not in mismatch.get_data(as_text=True)
    assert "user-one" not in mismatch.get_data(as_text=True)
    assert duplicate.status_code == 400
    for response in (missing, canonical, blank, mismatch, duplicate):
        assert_private_no_store(response)


def test_guest_search_stays_userless_and_anonymous_auth_behavior_is_preserved(monkeypatch, tmp_path):
    app, _user_data = configured_app(monkeypatch, tmp_path)

    with app.test_client() as client:
        anonymous_api = client.get(
            "/api/global-search?viewer_user_id=someone&q=tomato",
        )
        anonymous_page = client.get(
            "/search?viewer_user_id=someone&q=tomato",
        )
        started = client.get("/guest/start")
        guest_api = client.get("/api/global-search?q=tomato")
        guest_page = client.get("/search?q=tomato")
        guest_blank = client.get("/search?viewer_user_id=&q=tomato")
        guest_supplied = client.get(
            "/api/global-search?viewer_user_id=someone&q=tomato",
        )

    assert anonymous_api.status_code == 401
    assert anonymous_page.status_code == 302
    assert anonymous_page.headers["Location"].endswith("/#userAccountSection")
    assert started.status_code == 302
    assert guest_api.status_code == 200
    assert guest_page.status_code == 200
    assert guest_blank.status_code == 302
    assert parse_qsl(urlsplit(guest_blank.headers["Location"]).query) == [("q", "tomato")]
    assert guest_supplied.status_code == 403
    assert "someone" not in guest_supplied.get_data(as_text=True)
    for response in (
        anonymous_api,
        anonymous_page,
        guest_api,
        guest_page,
        guest_blank,
        guest_supplied,
    ):
        assert_private_no_store(response)


def test_search_html_and_api_producers_keep_one_canonical_viewer(monkeypatch, tmp_path):
    app, _user_data = configured_app(monkeypatch, tmp_path)

    with app.test_client() as client:
        sign_in(client, "user-one")
        page = client.get(
            "/search?viewer_user_id=user-one&q=tomato&type=recipes",
        )
        api = client.get(
            "/api/global-search?viewer_user_id=user-one&q=tomato&limit=8",
        )

    soup = BeautifulSoup(page.get_data(as_text=True), "html.parser")
    header_form = soup.select_one("[data-global-search-form]")
    full_form = soup.select_one(".global-search-results-form")
    assert header_form is not None
    assert full_form is not None
    for attribute, expected_path in (
        ("data-global-search-endpoint", "/api/global-search"),
        ("data-global-search-recent-url", "/api/global-search/recent"),
        ("data-global-search-results-url", "/search"),
    ):
        split = urlsplit(header_form[attribute])
        assert split.path == expected_path
        assert parse_qsl(split.query) == [("viewer_user_id", "user-one")]
    assert header_form["data-global-search-viewer-user-id"] == "user-one"
    assert [field["value"] for field in header_form.select('input[name="viewer_user_id"]')] == ["user-one"]
    assert [field["value"] for field in full_form.select('input[name="viewer_user_id"]')] == ["user-one"]

    for link in soup.select(".global-search-result-filters a"):
        params = dict(parse_qsl(urlsplit(link["href"]).query))
        assert params["viewer_user_id"] == "user-one"
        assert params["q"] == "tomato"
        assert link["href"].count("viewer_user_id=") == 1

    api_payload = api.get_json()
    assert parse_qsl(urlsplit(api_payload["view_all_url"]).query) == [
        ("viewer_user_id", "user-one"),
        ("q", "tomato"),
    ]
    assert_private_no_store(page)
    assert_private_no_store(api)


def test_search_error_responses_and_retry_link_are_private_and_canonical(monkeypatch, tmp_path):
    app, _user_data = configured_app(monkeypatch, tmp_path)
    from PushShoppingList.routes import main_routes

    monkeypatch.setattr(
        main_routes,
        "global_search",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("private failure")),
    )
    with app.test_client() as client:
        sign_in(client, "user-one")
        api = client.get(
            "/api/global-search?viewer_user_id=user-one&q=tomato",
        )
        page = client.get(
            "/search?viewer_user_id=user-one&q=tomato",
        )

    assert api.status_code == 500
    assert "private failure" not in api.get_data(as_text=True)
    soup = BeautifulSoup(page.get_data(as_text=True), "html.parser")
    retry = soup.select_one(".global-search-results-error a")
    assert retry is not None
    assert parse_qsl(urlsplit(retry["href"]).query) == [
        ("viewer_user_id", "user-one"),
        ("q", "tomato"),
    ]
    assert_private_no_store(api)
    assert_private_no_store(page)


def test_shared_header_global_search_is_one_accessible_combobox():
    header = (ROOT / "PushShoppingList/templates/includes/app_header.html").read_text(encoding="utf-8")
    authenticated_pages = list((ROOT / "PushShoppingList/templates").glob("*.html"))

    assert header.count("data-global-search-form") == 1
    assert 'onsubmit="return submitGlobalAppSearch(this)"' in header
    assert 'data-global-search-endpoint="{{ global_search_endpoint }}"' in header
    assert 'data-global-search-recent-url="{{ global_search_recent_url }}"' in header
    assert 'data-global-search-results-url="{{ global_search_results_url }}"' in header
    assert 'data-global-search-viewer-user-id="{{ search_viewer_user_id }}"' in header
    assert 'name="viewer_user_id" value="{{ search_viewer_user_id }}"' in header
    assert 'name="q"' in header
    assert 'role="combobox"' in header
    assert 'aria-autocomplete="list"' in header
    assert 'aria-expanded="false"' in header
    assert 'role="listbox"' in header
    assert 'data-global-search-visible-status' in header
    assert 'class="app-search-submit" tabindex="-1"' in header
    assert "<datalist" not in header
    assert all("submitRecipeEditGlobalSearch" not in page.read_text(encoding="utf-8") for page in authenticated_pages)


def test_global_search_client_debounces_groups_and_supports_keyboard_navigation():
    script = (ROOT / "PushShoppingList/static/js/app.js").read_text(encoding="utf-8")
    start = script.index("const GLOBAL_APP_SEARCH_DEBOUNCE_MS")
    end = script.index("\n}", script.index("function initGlobalAppSearch()", start)) + 2
    search_script = script[start:end]

    assert "GLOBAL_APP_SEARCH_DEBOUNCE_MS = 250" in search_script
    assert "GLOBAL_APP_SEARCH_MIN_QUERY_LENGTH = 2" in search_script
    assert "GLOBAL_APP_SEARCH_OPTION_LIMIT = 12" in search_script
    assert "GLOBAL_APP_SEARCH_RECENT_LIMIT = 4" in search_script
    assert "GLOBAL_APP_SEARCH_QUICK_ACTION_LIMIT = 3" in search_script
    assert "GLOBAL_APP_SEARCH_PAGE_LIMIT = 3" in search_script
    assert "GLOBAL_APP_SEARCH_TYPED_PAGE_LIMIT = 2" in search_script
    assert "new AbortController()" in search_script
    assert 'endpoint.searchParams.set("limit", String(GLOBAL_APP_SEARCH_RESULT_LIMIT))' in search_script
    assert '.filter(group => group.key !== "pages" && group.key !== "recent")' in search_script
    assert 'data-global-search-page-shortcut' in search_script
    assert 'data-global-search-quick-action' in search_script
    assert 'label: "RECENT"' in search_script
    assert 'trackingGroup: result.tracking_group || ""' in search_script
    assert 'label: "QUICK ACTIONS"' in search_script
    assert 'label: "PAGES"' in search_script
    assert 'event.key === "ArrowDown" || event.key === "ArrowUp"' in search_script
    assert 'event.key === "Enter"' in search_script
    assert 'event.key === "Escape"' in search_script
    assert 'document.createElement("mark")' in search_script
    assert 'context.append(globalAppSearchHighlightedTitle(result.secondary, query))' in search_script
    assert 'option.tabIndex = -1' in search_script
    assert 'section.setAttribute("role", "group")' in search_script
    assert 'section.setAttribute("aria-labelledby", heading.id)' in search_script
    assert 'event.key === "ArrowDown" ? 0 : options.length - 1' in search_script
    assert "Searching…" in search_script
    assert 'No results for “${query}”' in search_script
    assert "Search could not be completed." in search_script
    assert "Try again." in search_script
    assert "View all results for" in search_script
    assert 'body: JSON.stringify({ group: result.trackingGroup, id: result.id })' in search_script
    assert 'credentials: "same-origin"' in search_script
    assert 'cache: "no-store"' in search_script
    assert "keepalive: true" in search_script
    assert 'event.ctrlKey || event.metaKey || event.shiftKey || event.altKey' in search_script
    assert "innerHTML" not in search_script


def test_global_search_empty_shortcuts_are_explicit_compact_and_reuse_sidebar_links():
    sidebar = (ROOT / "PushShoppingList/templates/includes/app_navigation_sections.html").read_text(encoding="utf-8")

    assert sidebar.count("data-global-search-page-shortcut") == 3
    assert sidebar.count("data-global-search-quick-action") == 2
    assert 'data-global-search-title="Import"' in sidebar
    assert 'data-global-search-secondary="Import recipes or restaurant menus"' in sidebar
    assert 'data-global-search-title="Scan Barcode"' in sidebar
    assert 'data-global-search-secondary="Scan a pantry barcode"' in sidebar


def test_global_search_dropdown_and_full_results_are_responsive_dark_theme_surfaces():
    css = (ROOT / "PushShoppingList/static/css/app.css").read_text(encoding="utf-8")

    assert ".app-global-search-dropdown {" in css
    assert "width: 100%;" in css
    assert "max-height: min(70vh, 440px);" in css
    assert "max-height: min(60vh, 440px);" in css
    assert "min-height: 48px;" in css
    assert ".app-global-search-result.is-active" in css
    assert ".app-global-search-result-copy mark" in css
    assert ".app-global-search-state.is-loading::before" in css
    assert ".global-search-results-page {" in css
    assert ".global-search-result-filters a[aria-current=\"page\"]" in css


def seed_search_recipe_output(root, slug, *, favorite=False, **fields):
    from PushShoppingList.services.recipe_extract_service import recipe_output_json_path

    url = "https://example.test/recipes/" + slug
    payload = {"source_url": url, "recipe_title": slug.replace("-", " ").title(), "favorite": favorite, **fields}
    path = recipe_output_json_path(url, output_folder=root / "recipe-extractor" / "data" / "output")
    write_json(path, payload)
    return url, path


def test_recipe_search_opens_preview_before_showing_the_editor(monkeypatch, tmp_path):
    from test_ingredient_image_lightbox import run_browser

    monkeypatch.setenv("SHOPPING_APP_DURABLE_DATA_BACKEND", "json")
    app, user_data = configured_app(monkeypatch, tmp_path)
    url, _ = seed_search_recipe_output(user_data / "user-one", "tomato-soup", favorite=True, cuisine_tags=["Peruvian"],
                                       ingredients=[{"ingredient": "Tomato"}], instructions=[{"instruction": "Stir."}])
    with app.test_client() as client:
        sign_in(client, "user-one")
        # The editor reloads account preferences. Compare the header in the same theme on every page.
        config = client.get("/account/preferences").get_json()
        saved = client.post("/account/preferences", headers={"X-CSRF-Token": config["csrf"]},
                            json={"revision": config["preferences"]["revision"], "changes": {"appearance": "dark"}})
        assert saved.status_code == 200
        cookie = client.get_cookie(app.config["SESSION_COOKIE_NAME"])
    scenario = r"""
const {chromium} = require(process.argv[1]);
const assert = require('node:assert/strict');
const {cookie, url} = JSON.parse(require('fs').readFileSync(0, 'utf8'));
(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome'});
    try {
        const base = process.argv[2], page = await browser.newPage(), errors = [];
        page.on('pageerror', e => errors.push(e.message));
        await page.context().addCookies([{...cookie, url:base}]);
        await page.route('**/*', route => new URL(route.request().url()).origin === base ? route.continue() : route.abort());
        await page.goto(base + '/search?viewer_user_id=user-one&q=tomato&type=recipes');
        const link = page.locator('.global-search-result-row').filter({hasText:'Tomato Soup'}).first();
        const target = new URL(await link.getAttribute('href'), base);
        assert.equal(target.hash, '#recipe-preview');
        assert.equal(target.searchParams.get('url'), url);
        const search = page.locator('[data-app-global-search]');
        // The toolbar changes width with the surrounding controls. Compare
        // the field itself and each adornment's distance from its own edge.
        const searchStyle = () => search.evaluate(input => {
            const css = getComputedStyle(input);
            const placeholder = getComputedStyle(input, '::placeholder');
            const field = input.getBoundingClientRect();
            const icon = input.form.querySelector('.app-global-search-icon');
            const shortcut = input.form.querySelector('.app-global-search-shortcut');
            return {
                height: field.height, radius: css.borderRadius, background: css.backgroundColor,
                border: css.borderTop, color: css.color, padding: css.padding, font: css.font,
                placeholder: [placeholder.color, placeholder.fontSize, placeholder.fontWeight],
                icon: [getComputedStyle(icon).color, icon.getBoundingClientRect().left - field.left],
                shortcut: [getComputedStyle(shortcut).color, field.right - shortcut.getBoundingClientRect().right],
            };
        });
        const baseline = await searchStyle();
        assert.equal(baseline.height, 44);
        assert.equal(baseline.radius, '24px');
        assert.equal(baseline.background, 'rgb(11, 35, 51)');
        assert.equal(baseline.placeholder[1], '16px');
        await search.fill('Tomato Soup');
        const result = page.locator('[data-global-search-result]').filter({hasText:'Tomato Soup'}).first();
        assert.equal(new URL(await result.getAttribute('href'), base).href, target.href);
        let release;
        const loading = new Promise(resolve => release = resolve);
        await page.route('**/api/recipe?*', async route => {await loading; await route.continue();}, {times:1});
        let releaseMatches, matchRequests = 0;
        const matches = new Promise(resolve => releaseMatches = resolve);
        await page.route('**/api/recipe_preview/related?*', async route => {
            matchRequests++;
            assert(route.request().postDataJSON().tags.includes('Peruvian'));
            await matches;
            await route.fulfill({json:{related:[]}});
        });
        await result.click();
        await page.getByText('Loading recipe preview…', {exact:true}).waitFor();
        const editor = page.locator('#recipeEditModal');
        assert(await editor.isHidden());
        assert.equal(await editor.evaluate(el => el.getClientRects().length), 0,
            'Do not lay out the full editor behind the loading message');
        release();
        const preview = page.locator('#recipePreviewPage');
        const ready = () => preview.locator('.recipe-preview-card[aria-busy=false] h1').filter({hasText:'Tomato Soup'}).waitFor();
        await ready();
        assert(await editor.isHidden());
        const cuisine = editor.locator('[data-recipe-edit-multiselect-field="cuisine"] [data-recipe-edit-multiselect-chips]');
        assert(await cuisine.evaluate(el => el.hasAttribute('data-icons-pending')));
        assert.equal(await page.evaluate(() => performance.getEntriesByType('resource')
            .some(entry => entry.name.includes('flags-4x3.svg'))), false);
        assert.match(await preview.locator('.recipe-preview-ingredients').innerText(), /Tomato/i);
        const unmounted = () => page.evaluate(() => !recipeEditIngredientRows().length
            && !document.querySelector('#recipeEditInstructions .recipe-edit-instruction-row, #recipeEditEquipment .recipe-edit-equipment-row')
            && !recipeEditorHasUnsavedChanges());
        assert(await unmounted(), 'Reading a saved recipe should leave the editor rows unbuilt');
        await preview.locator('.reading-checks[data-status]:not([data-status=checking])').waitFor();
        const loads = await page.evaluate(() => {
            const nav = performance.getEntriesByType('navigation')[0];
            return performance.getEntriesByType('resource')
                .filter(entry => new URL(entry.name).pathname === '/api/recipe')
                .map(entry => ({url:new URL(entry.name).searchParams.get('url'),
                    early:entry.startTime < nav.domContentLoadedEventStart}));
        });
        assert.deepEqual(loads, [{url, early:true}], 'Load the requested recipe once, alongside its scripts');
        assert.equal(await page.evaluate(() => performance.getEntriesByType('resource')
            .some(entry => new URL(entry.name).pathname === '/api/recipe_preview')), false,
            'Opening a saved recipe should not send the draft back to the server');
        assert.deepEqual(await searchStyle(), baseline, 'Recipe Preview search');
        assert(await preview.getByRole('button', {name:'Quick Edit',exact:true}).isVisible());
        assert.equal(await page.locator('#appContent').evaluate(el => el.scrollTop), 0);
        // The recipe must already be usable while recommendations are pending.
        const recommendations = preview.locator('.reading-related');
        await recommendations.scrollIntoViewIfNeeded();
        releaseMatches();
        await recommendations.getByText('No matching recipes in your library.').waitFor({timeout:5000});
        assert.equal(matchRequests, 1);
        assert(await unmounted());
        await preview.getByRole('button', {name:'Back to Editor'}).click();
        await page.waitForURL(u => u.hash === '#recipe-editor');
        assert(await editor.isVisible());
        assert.equal(await cuisine.evaluate(el => el.hasAttribute('data-icons-pending')), false);
        assert(await cuisine.locator('svg.cuisine-category-flag-svg use').count() > 0);
        assert.equal(await page.evaluate(() => recipeEditIngredientRows().length), 1);
        assert(await page.evaluate(() => recipeEditIngredientRows().every(row =>
            !row.pendingIngredientControls && row.querySelector('[data-recipe-ingredient-edit-panel]'))));
        assert.equal(await page.evaluate(() => JSON.parse(recipeEditorCurrentSaveSnapshot()).payload.recipe.ingredients[0].ingredient.toLowerCase()), 'tomato');
        assert.equal(await page.evaluate(() => recipeEditorHasUnsavedChanges()), false);
        assert.deepEqual(await searchStyle(), baseline, 'Editor search');
        await page.setViewportSize({width:390, height:844});
        await search.fill('Tomato Soup');
        await result.waitFor();
        await search.press('ArrowDown');
        await search.press('Enter');
        await ready();
        assert.equal(page.url(), target.href);
        const options = preview.getByRole('button', {name:'Preview Options'});
        assert(await options.isVisible());
        assert.equal(await options.getAttribute('aria-expanded'), 'false');
        assert(await preview.locator('.recipe-preview-options').isHidden());
        assert.equal(await page.locator('#appContent').evaluate(el => el.scrollTop), 0);
        assert(await preview.locator('.recipe-preview-card h1').evaluate(el => el.getBoundingClientRect().top < innerHeight));
        await page.setViewportSize({width:1280, height:720});
        await page.goto(base + '/#appPageHeader');
        await page.locator('#appPageHeader').waitFor();
        assert.deepEqual(await searchStyle(), baseline, 'Home search');
        await page.locator('.app-sidebar a[href="#recipesPage"]').click();
        await page.locator('#recipesPage').waitFor();
        assert.deepEqual(await searchStyle(), baseline, 'Recipes search');
        console.log(JSON.stringify(errors));
    } finally { await browser.close(); }
})().catch(e => {console.error(e); process.exit(1);});
"""
    assert run_browser(app, scenario, {"cookie": {"name": cookie.key, "value": cookie.value}, "url": url}) == []


def test_favorite_search_browses_only_canonical_saved_favorites_without_unrelated_entities(monkeypatch, tmp_path):
    from PushShoppingList.services import global_search_service

    monkeypatch.setenv("SHOPPING_APP_DURABLE_DATA_BACKEND", "json")
    app, user_data = configured_app(monkeypatch, tmp_path)
    root = user_data / "user-one"
    favorite_url, favorite_path = seed_search_recipe_output(root, "tomato-soup", favorite=True,
        description="Garden vegetables with smoky paprika", ingredients=["tomatoes", "basil"], equipment=["immersion blender"])
    _, regular_path = seed_search_recipe_output(root, "regular-soup", favorite=False, description="Tomato soup")
    _, foreign_path = seed_search_recipe_output(user_data / "user-two", "foreign-secret-recipe", favorite=True)
    before = {path: path.read_bytes() for path in (favorite_path, regular_path, foreign_path)}
    monkeypatch.setattr(global_search_service, "cached_projection", lambda: (_ for _ in ()).throw(AssertionError("Favorites do not need unrelated records")))
    monkeypatch.setattr(global_search_service, "master_data_candidates", lambda query: (_ for _ in ()).throw(AssertionError("Favorites do not search master data")))
    with app.test_client() as client:
        sign_in(client, "user-one")
        response = client.get("/api/global-search?viewer_user_id=user-one&favorites=1")
        assert response.status_code == 200
        payload = response.get_json()
        assert payload["favorites"] is True
        assert payload["query"] == ""
        assert payload["query_too_short"] is False
        assert payload["total_count"] == payload["all_total_count"] == 1
        assert [group["key"] for group in payload["groups"]] == ["recipes"]
        assert flattened_results(payload)[0]["id"] == favorite_url
        assert parse_qs(urlsplit(payload["view_all_url"]).query) == {"viewer_user_id": ["user-one"], "favorites": ["1"]}
        assert_private_no_store(response)
        for query in ("mato", "paprika", "basil", "immersion", "weeknight"):
            result = client.get("/api/global-search", query_string={"viewer_user_id": "user-one", "q": query, "favorites": "1"}).get_json()
            assert result["total_count"] == 1, query
            assert flattened_results(result)[0]["id"] == favorite_url
        assert client.get("/api/global-search?viewer_user_id=user-one&q=regular&favorites=1").get_json()["groups"] == []
        assert client.get("/api/global-search?viewer_user_id=user-one&q=tomato&favorites=1").get_json()["available_groups"] == [{"key": "recipes", "label": "RECIPES", "count": 1}]
    assert all(path.read_bytes() == data for path, data in before.items())
    assert not (root / "global_search_recent.json").exists()


def test_favorite_search_refreshes_after_flag_changes_and_ignores_cached_cookbook_flags(monkeypatch, tmp_path):
    monkeypatch.setenv("SHOPPING_APP_DURABLE_DATA_BACKEND", "json")
    app, user_data = configured_app(monkeypatch, tmp_path)
    root = user_data / "user-one"
    url, _ = seed_search_recipe_output(root, "tomato-soup", favorite=False)
    cookbook_path = root / "cookbooks.json"
    cookbook = json.loads(cookbook_path.read_text())
    cookbook["cookbooks"][0]["recipes"][0]["favorite"] = True
    write_json(cookbook_path, cookbook)
    endpoint = "/api/global-search?viewer_user_id=user-one&q=tomato&favorites=1"
    with app.test_client() as client:
        sign_in(client, "user-one")
        assert client.get("/api/global-search?viewer_user_id=user-one&q=tomato").get_json()["groups"]
        assert client.get(endpoint).get_json()["total_count"] == 0
        enabled = client.post("/api/recipe_favorite", json={"url": url, "favorite": True})
        assert enabled.status_code == 200
        assert enabled.get_json()["favorite"] is True
        assert client.get(endpoint).get_json()["total_count"] == 1
        disabled = client.post("/api/recipe_favorite", json={"url": url, "favorite": False})
        assert disabled.status_code == 200
        assert client.get(endpoint).get_json()["total_count"] == 0


def test_favorite_search_canonical_boolean_and_type_scope(monkeypatch, tmp_path):
    app, user_data = configured_app(monkeypatch, tmp_path)
    seed_search_recipe_output(user_data / "user-one", "tomato-soup", favorite=True)
    with app.test_client() as client:
        sign_in(client, "user-one")
        redirected = client.get("/api/global-search?q=tomato&type=menus&favorites=TRUE&limit=008")
        assert redirected.status_code == 302
        assert parse_qsl(urlsplit(redirected.headers["Location"]).query) == [
            ("viewer_user_id", "user-one"), ("q", "tomato"), ("favorites", "1"), ("limit", "8"),
        ]
        result = client.get(redirected.headers["Location"])
        assert result.status_code == 200
        assert [group["key"] for group in result.get_json()["groups"]] == ["recipes"]
        for value in ("0", "false", "no", "off", "unknown"):
            normalized = client.get("/api/global-search", query_string={"viewer_user_id": "user-one", "q": "tomato", "favorites": value}, follow_redirects=True)
            assert normalized.status_code == 200
            assert "favorites" not in normalized.request.args
            assert normalized.get_json()["favorites"] is False
        assert client.get("/api/global-search?viewer_user_id=user-one&favorites=1&favorites=0").status_code == 400


def test_favorite_search_keeps_short_query_guard_and_empty_recent_behavior(monkeypatch, tmp_path):
    from PushShoppingList.services import global_search_service

    app, _user_data = configured_app(monkeypatch, tmp_path)
    monkeypatch.setattr(global_search_service, "build_recipe_candidates", lambda **kwargs: (_ for _ in ()).throw(AssertionError("No recipe scan expected")))
    with app.test_client() as client:
        sign_in(client, "user-one")
        short = client.get("/api/global-search?viewer_user_id=user-one&q=r&favorites=1").get_json()
        assert short["favorites"] is True
        assert short["query_too_short"] is True
        assert short["groups"] == []
        recent = client.get("/api/global-search?viewer_user_id=user-one").get_json()
        assert recent["favorites"] is False
        assert recent["groups"] == []


def test_favorite_search_full_results_caps_counts_and_failure_context(monkeypatch, tmp_path):
    from flask import jsonify
    from PushShoppingList.routes import main_routes

    monkeypatch.setenv("SHOPPING_APP_DURABLE_DATA_BACKEND", "json")
    app, user_data = configured_app(monkeypatch, tmp_path)
    for index in range(55):
        seed_search_recipe_output(user_data / "user-one", f"saved-favorite-{index:02d}", favorite=True)
    monkeypatch.setattr(main_routes, "render_template", lambda name, **context: jsonify({
        "template": name, "payload": context["search_payload"], "favorites": context["search_favorites"],
        "type": context["search_type_filter"], "error": context["search_error"],
    }))
    with app.test_client() as client:
        sign_in(client, "user-one")
        compact = client.get("/api/global-search?viewer_user_id=user-one&favorites=1&limit=12").get_json()
        assert compact["total_count"] == 55
        assert len(flattened_results(compact)) == 4
        full = client.get(compact["view_all_url"]).get_json()
        assert full["template"] == "search_results.html"
        assert full["favorites"] is True
        assert full["type"] == ""
        assert full["payload"]["total_count"] == 55
        assert len(flattened_results(full["payload"])) == 50
        assert [group["key"] for group in full["payload"]["groups"]] == ["recipes"]
        monkeypatch.setattr(main_routes, "global_search", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("private failure")))
        failed_api = client.get("/api/global-search?viewer_user_id=user-one&favorites=1")
        assert failed_api.status_code == 500
        assert failed_api.get_json()["favorites"] is True
        failed_page = client.get("/search?viewer_user_id=user-one&favorites=1").get_json()
        assert failed_page["favorites"] is True
        assert failed_page["payload"]["favorites"] is True
        assert "private failure" not in failed_page["error"]


def test_favorite_search_users_guests_and_missing_favorites_stay_isolated(monkeypatch, tmp_path):
    from PushShoppingList.services import storage_service

    monkeypatch.setenv("SHOPPING_APP_DURABLE_DATA_BACKEND", "json")
    app, user_data = configured_app(monkeypatch, tmp_path)
    seed_search_recipe_output(user_data / "user-one", "tomato-soup", favorite=True)
    seed_search_recipe_output(user_data / "user-two", "foreign-secret-recipe", favorite=True)
    with app.test_client() as client:
        assert client.get("/api/global-search?favorites=1").status_code == 401
        assert client.get("/search?favorites=1").status_code == 302
        sign_in(client, "user-one")
        own = client.get("/api/global-search?viewer_user_id=user-one&favorites=1").get_json()
        assert [row["title"] for row in flattened_results(own)] == ["Tomato Soup"]
        assert client.get("/api/global-search?viewer_user_id=user-two&favorites=1").status_code == 403
        sign_in(client, "user-two")
        other = client.get("/api/global-search?viewer_user_id=user-two&favorites=1").get_json()
        assert [row["title"] for row in flattened_results(other)] == ["Foreign Secret Recipe"]
        with client.session_transaction() as session:
            session.clear()
        assert client.get("/guest/start").status_code == 302
        assert client.get("/api/global-search?favorites=1").get_json()["groups"] == []
        with client.session_transaction() as session:
            guest_id = session["guest_session_id"]
        seed_search_recipe_output(storage_service.GUEST_DATA_DIR / guest_id, "guest-favorite", favorite=True)
        guest = client.get("/api/global-search?favorites=1").get_json()
        assert [row["title"] for row in flattened_results(guest)] == ["Guest Favorite"]
        assert "viewer_user_id" not in parse_qs(urlsplit(guest["view_all_url"]).query)
        assert client.get("/api/global-search?viewer_user_id=user-one&favorites=1").status_code == 403


def test_favorite_menu_recipe_uses_unique_saved_recipe_identity(monkeypatch, tmp_path):
    app, user_data = configured_app(monkeypatch, tmp_path)
    identity = "manual://restaurant-items/soup-1"
    seed_search_recipe_output(user_data / "user-one", "menu-page", favorite=True,
        recipe_record_url=identity, recipe_title="Special menu soup")
    with app.test_client() as client:
        sign_in(client, "user-one")
        result = client.get("/api/global-search?viewer_user_id=user-one&favorites=1").get_json()
    rows = flattened_results(result)
    assert len(rows) == 1
    assert rows[0]["id"] == identity
    assert parse_qs(urlsplit(rows[0]["url"]).query)["url"] == [identity]
