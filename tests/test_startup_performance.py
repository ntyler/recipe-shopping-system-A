"""Regression checks for public bundle delivery and the private, lazy planner."""
import gzip
import json
from pathlib import Path

from flask import url_for
from jinja2 import DictLoader

from PushShoppingList.app import create_app

from PushShoppingList.routes import main_routes
from PushShoppingList.services import job_service
from PushShoppingList.services.static_asset_service import warm_startup_resources
from test_ingredient_image_lightbox import run_browser
from test_mobile_recipes import recipe_client, rules_app


def test_development_reloads_changed_includes_alongside_versioned_scripts():
    app = create_app({"TESTING": True, "SHOPPING_APP_ENV": "development"})
    templates = {"page": "{% include 'dialog' %}", "dialog": "My Recipes"}
    app.jinja_env.loader = DictLoader(templates)
    page = app.jinja_env.get_template("page")
    assert page.render() == "My Recipes"
    templates["dialog"] = "My Recipes / Discover with AI / Both"
    assert page.render() == templates["dialog"]

    production = create_app({"TESTING": True, "SHOPPING_APP_ENV": "production"})
    assert not production.jinja_env.auto_reload
    override = create_app({"TESTING": True, "SHOPPING_APP_ENV": "local", "TEMPLATES_AUTO_RELOAD": False})
    assert not override.jinja_env.auto_reload


def test_static_variants_and_browser_cache(rules_app, recipe_client):
    warm_startup_resources(rules_app)
    with rules_app.test_request_context():
        url = url_for("static", filename="css/app.css", v="parent-bundle")
    assert "parent-bundle" not in url
    plain = recipe_client.get(url)
    zipped = recipe_client.get(url, headers={"Accept-Encoding": "br, gzip"})
    assert zipped.status_code == plain.status_code == 200
    assert gzip.decompress(zipped.data) == plain.data
    assert len(zipped.data) < len(plain.data) * .3
    assert zipped.content_length == len(zipped.data)
    assert zipped.headers["Content-Encoding"] == "gzip"
    assert zipped.mimetype == "text/css"
    assert zipped.get_etag() != plain.get_etag()
    for response in (plain, zipped):
        assert "Accept-Encoding" in response.vary
        assert "Cookie" not in response.vary
        assert response.cache_control.public and response.cache_control.immutable
        assert "Set-Cookie" not in response.headers
    head = recipe_client.head(url, headers={"Accept-Encoding": "gzip"})
    assert not head.data and head.content_length == zipped.content_length
    assert head.headers["Content-Encoding"] == "gzip"
    conditional = {"If-None-Match": zipped.headers["ETag"], "Accept-Encoding": "gzip"}
    cached = recipe_client.get(url, headers=conditional)
    assert cached.status_code == 304 and "Accept-Encoding" in cached.vary
    assert recipe_client.get(url, headers={**conditional, "Accept-Encoding": "gzip;q=0"}).status_code == 200
    partial = recipe_client.get(url, headers={"Range": "bytes=0-19", "Accept-Encoding": "gzip"})
    assert partial.status_code == 206 and partial.data == plain.data[:20]
    assert "Content-Encoding" not in partial.headers
    plain.close()


def test_recipe_bundle_tracks_every_source_and_keeps_script_order(rules_app, tmp_path, monkeypatch):
    from PushShoppingList.services.static_asset_service import RECIPE_BUNDLES

    filename = "js/recipe-editor.bundle.js"
    monkeypatch.setattr(rules_app, "static_folder", str(tmp_path))
    (tmp_path / "js").mkdir()
    sources = [tmp_path / "js" / f"{name}.js" for name in RECIPE_BUNDLES[filename]]
    for source in sources:
        source.write_bytes(source.name.encode())
    client = rules_app.test_client()
    with rules_app.test_request_context():
        old = url_for("static", filename=filename)
        expected = b"\n;\n".join(source.read_bytes() for source in sources)
        assert client.get(old).data == expected
        zipped = client.get(old, headers={"Accept-Encoding": "gzip"})
        assert gzip.decompress(zipped.data) == expected
        assert zipped.cache_control.immutable
        assert client.get(old, headers={"Range": "bytes=0-9"}).data == expected[:10]
        sources[1].write_bytes(b"updated")
        new = url_for("static", filename=filename)
        assert new != old
        assert not client.get(old).cache_control.immutable
        assert client.get(new).data == b"\n;\n".join(source.read_bytes() for source in sources)


def test_initial_preview_is_optional_private_and_specific_to_each_open(recipe_client):
    url = "https://example.com/dish0"
    original = recipe_client.get("/api/recipe", query_string={"url": url}).get_json()
    assert "preview" not in original
    sessions = set()
    for _ in range(2):
        response = recipe_client.get("/api/recipe", query_string={"url": url, "preview": "1"})
        assert response.status_code == 200
        assert response.cache_control.private and response.cache_control.no_store
        data = response.get_json()
        preview = data["preview"]
        assert data["recipe"] == original["recipe"]
        assert preview["ok"] and preview["recipe"]["title"] == "Papas a la Huancaína"
        assert preview["pdf_publication"]["viewer_user_id"] == "user-a"
        assert "food_review" in preview
        sessions.add(preview["product_session"])
    assert len(sessions) == 2


def test_recipe_head_starts_requests_before_the_editor_pickers(recipe_client, monkeypatch):
    import zlib
    from PushShoppingList.routes import recipe_routes

    lookups = []
    original = recipe_routes.recipe_edit_cookbook_view

    def choices():
        lookups.append(True)
        return original()

    monkeypatch.setattr(recipe_routes, "recipe_edit_cookbook_view", choices)
    for encoding in ("gzip", "identity"):
        lookups.clear()
        response = recipe_client.get(
            "/recipe/edit", query_string={"viewer_user_id": "user-a", "url": "https://example.com/dish0"},
            headers={"Accept-Encoding": encoding}, follow_redirects=True, buffered=False,
        )
        with response:
            assert response.status_code == 200
            assert response.cache_control.private and response.cache_control.no_store
            assert "Accept-Encoding" in response.vary
            chunks = iter(response.response)
            head = next(chunks)
            if encoding == "gzip":
                decoder = zlib.decompressobj(wbits=31)
                head = decoder.decompress(head)
            assert b"window.initialRecipeRequest" in head and b"</head>" in head
            assert not lookups
            body = b"".join(chunks)
            if encoding == "gzip":
                body = decoder.decompress(body)
                assert decoder.eof
            assert b'ingredientUnitConfig' in body and b'</html>' in body
            assert lookups == [True]


def test_preview_preloads_only_a_current_private_card_and_keeps_original(
        recipe_client, rules_app, tmp_path, monkeypatch):
    import os
    from html import unescape
    from flask import session
    from PushShoppingList.routes import recipe_routes
    from PushShoppingList.services import recipe_edit_service as edit

    url = "https://example.com/dish0"
    source = tmp_path / "cover.png"
    card = tmp_path / "cover__card.webp"
    source.write_bytes(b"original")
    with rules_app.test_request_context("/"):
        session["user_id"] = "user-a"
        saved = edit.load_recipe_output_metadata(url)
        edit.save_recipe_output(url, dict(saved, cover_image={"path": "cover.png"}))
    monkeypatch.setattr(recipe_routes, "recipe_cover_image_file_path", lambda cover: source)

    def preview():
        result = recipe_client.get("/api/recipe", query_string={"url": url, "preview": "1"})
        return result.get_json()["preview"]["recipe"]

    assert "card_image_url" not in preview() and not card.exists()
    card.write_bytes(b"smaller")
    view = preview()
    image = view["card_image_url"]
    assert "viewer_user_id=user-a" in image and "variant=card" in image and "&v=" in image
    page = recipe_client.get("/recipe/edit", query_string={"viewer_user_id": "user-a", "url": url})
    assert image in unescape(page.get_data(as_text=True))
    assert recipe_client.get(image).data == b"smaller"
    assert recipe_client.get(view["image_url"]).data == b"original"
    os.utime(card, (1, 1))
    assert "card_image_url" not in preview()
    assert card.read_bytes() == b"smaller"


def test_offline_cover_is_private_and_bound_to_the_saved_source(recipe_client, rules_app, monkeypatch):
    from io import BytesIO
    from flask import session
    from PIL import Image
    from PushShoppingList.services import image_variant_service as images
    from PushShoppingList.services import recipe_edit_service as edit
    from PushShoppingList.services import recipe_extract_service, storage_service

    url = "https://example.com/dish0"
    source = "https://example.com/cover.jpg"
    # The library watches account-specific output, not the flat save fixture.
    output = storage_service.scoped_extractor_data_path("output")
    monkeypatch.setattr(edit, "OUTPUT_FOLDER", output)
    monkeypatch.setattr(recipe_extract_service, "OUTPUT_FOLDER", output)

    def save_source(value):
        with rules_app.test_request_context("/"):
            session["user_id"] = "user-a"
            output.mkdir(parents=True, exist_ok=True)
            recipe = edit.load_recipe_output_metadata(url) or {"source_url": url, "recipe_title": "Dish"}
            edit.save_recipe_output(url, dict(recipe, cover_image={"url": value}))

    def preview():
        return recipe_client.get("/api/recipe", query_string={
            "url": url, "preview": "1",
        }).get_json()["preview"]["recipe"]

    def library_image():
        page = recipe_client.get("/recipes").get_data(as_text=True)
        cards = json.loads(page.split("data-library-index>", 1)[1].split("</script>", 1)[0])
        return next(card["image"] for card in cards if card["url"] == url)

    save_source(source)
    buffer = BytesIO()
    Image.new("RGB", (800, 600)).save(buffer, "JPEG")
    images.cache_remote_cover_card(source, buffer.getvalue(), user_id="user-b")
    assert "card_image_url" not in preview()
    assert library_image() == source
    path = images.cache_remote_cover_card(source, buffer.getvalue(), user_id="user-a")
    result = preview()
    assert result["image_url"] == source
    assert library_image() == result["card_image_url"]
    response = recipe_client.get(result["card_image_url"])
    assert response.cache_control.private and response.cache_control.no_store
    assert response.data == path.read_bytes()
    with Image.open(BytesIO(response.data)) as image:
        assert image.size == (640, 480) and image.format == "WEBP"
    response.close()
    save_source(source + "?updated")
    assert "card_image_url" not in preview()
    assert library_image() == source + "?updated"
    assert recipe_client.get(result["card_image_url"]).status_code == 404


def test_preview_stream_flushes_recipe_before_private_checks(recipe_client, monkeypatch):
    import zlib
    from PushShoppingList.routes import recipe_routes

    checked = []
    def review(url, saved, recipe, product_session):
        checked.append(product_session)
        return {"scope": "My profile"}

    monkeypatch.setattr(recipe_routes, "_preview_food_review", review)
    for compressed in (False, True):
        checked.clear()
        response = recipe_client.get(
            "/api/recipe", query_string={"url": "https://example.com/dish0", "preview": "1"},
            headers={"Accept": "application/x-ndjson", "Accept-Encoding": "gzip" if compressed else "identity"},
            buffered=False,
        )
        assert response.mimetype == "application/x-ndjson"
        assert response.cache_control.private and response.cache_control.no_store
        assert (response.headers.get("Content-Encoding") == "gzip") == compressed
        decoder = zlib.decompressobj(31) if compressed else None
        chunks = iter(response.response)
        first = next(chunks)
        preview = json.loads(decoder.decompress(first) if decoder else first)["preview"]
        assert preview["ok"] and "food_review" not in preview and not checked
        last = b"".join(chunks)
        assert json.loads(decoder.decompress(last) if decoder else last) == {"scope": "My profile"}
        assert checked == [preview["product_session"]]
        response.close()


def test_related_lookup_requires_matching_viewer_and_excludes_current_recipe(recipe_client):
    endpoint = "/api/recipe_preview/related?viewer_user_id="
    payload = {"url": "https://example.com/dish0", "tags": ["Appetizer"]}
    assert recipe_client.post(endpoint + "other", json=payload).status_code == 403
    assert recipe_client.post(endpoint + "user-a", json={**payload, "tags": [{}]}).status_code == 400
    response = recipe_client.post(endpoint + "user-a", json=payload)
    assert response.status_code == 200
    assert response.cache_control.private and response.cache_control.no_store
    urls = {row["url"] for row in response.json["related"]}
    assert urls
    assert urls <= {f"https://example.com/dish{i}" for i in range(2, 14, 2)}


def test_only_current_asset_urls_are_immutable(rules_app, tmp_path, monkeypatch):
    monkeypatch.setattr(rules_app, "static_folder", str(tmp_path))
    path = tmp_path / "js" / "demo.js"
    path.parent.mkdir()
    path.write_bytes(b"a" * 2000)
    client = rules_app.test_client()
    headers = {"Accept-Encoding": "gzip"}
    with rules_app.test_request_context():
        old = url_for("static", filename="js/demo.js")
        assert gzip.decompress(client.get(old, headers=headers).data) == path.read_bytes()
        path.write_bytes(b"b" * 2100)
        new = url_for("static", filename="js/demo.js")
    assert new != old
    for url in (old, new, "/static/js/demo.js"):
        result = client.get(url, headers=headers)
        assert bool(result.cache_control.immutable) == (url == new)
        assert gzip.decompress(result.data) == path.read_bytes()
    assert client.get("/static/js/missing.js").status_code == 404


def test_home_loads_only_preview_and_planner_is_private(rules_app, recipe_client, monkeypatch, tmp_path):
    monkeypatch.setattr(job_service, "JOBS_DB_PATH", tmp_path / "jobs.sqlite3")
    calls = []
    original = main_routes.meal_plan_recipe_option_rows

    def record(*args, **kwargs):
        calls.append(True)
        return original(*args, **kwargs)

    monkeypatch.setattr(main_routes, "meal_plan_recipe_option_rows", record)
    recipe_client.set_cookie("ai_pantry_local_date", "2026-07-09")
    home = recipe_client.get("/", headers={"Accept-Encoding": "gzip"})
    assert home.cache_control.no_store and home.cache_control.private
    html = gzip.decompress(home.data)
    assert b'data-calendar-date="2026-07-09"' in html
    assert b'id="mealPlannerRecipe"' not in html
    calendar = html.split(b"window.syncAppLocalCalendarDate =", 1)[1].split(b"</script>", 1)[0]
    assert b'window.location.reload();' not in calendar
    endpoint = "/api/meal-plan/workspace"
    preview = recipe_client.get(endpoint + "?preview=1")
    assert b'data-calendar-date="2026-07-09"' in preview.data
    assert b'id="mealPlannerPage"' not in preview.data
    assert not calls
    planner = recipe_client.get(endpoint + "?meal_week=2026-07-12")
    assert planner.cache_control.no_store and planner.cache_control.private
    assert b'id="mealPlannerRecipe"' in planner.data and b"data-planner-search" in planner.data
    assert b"app-shell-body" not in planner.data and not calls
    assert b"dish12" in recipe_client.get("/api/meal-plan/recipes").data
    assert not calls
    for path in ("/api/meal-plan/recipes", "/api/meal-plan/calendar", "/meal-planner"):
        assert recipe_client.get(path + "?viewer_user_id=user-b").status_code == 403
        assert rules_app.test_client().get(path).status_code in (401, 403, 302)
    details = "/api/meal-plan/recipes"
    for body in ({}, {"urls": [None]}, {"urls": ["test"] * 101}):
        assert recipe_client.post(details, json=body).status_code == 400
    assert recipe_client.post(details, json={"urls": ["recipe://foreign"]}).get_json() == {"recipes": []}
    assert not calls
    assert recipe_client.get(endpoint + "?viewer_user_id=user-b").status_code == 403
    assert rules_app.test_client().get(endpoint).status_code in (401, 403, 302)


def test_calendar_rollover_without_navigation(rules_app, recipe_client, monkeypatch, tmp_path):
    monkeypatch.setattr(job_service, "JOBS_DB_PATH", tmp_path / "jobs.sqlite3")
    cookie = recipe_client.get_cookie(rules_app.config["SESSION_COOKIE_NAME"])
    scenario = Path(__file__).with_name("browser") / "startup_calendar.cjs"
    result = run_browser(rules_app, f"require({json.dumps(str(scenario.resolve()))})", {
        "name": cookie.key, "value": cookie.value,
    })
    assert result["errors"] == []
