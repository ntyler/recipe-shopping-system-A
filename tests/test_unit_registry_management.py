import json
from pathlib import Path

import pytest
from bs4 import BeautifulSoup
from flask import session

from PushShoppingList.app import create_app
from PushShoppingList.services import guest_session_service
from PushShoppingList.services import recipe_master_data_service as master_data
from PushShoppingList.services import recipe_edit_service
from PushShoppingList.services import storage_service
from PushShoppingList.services import unit_suggestion_service
from PushShoppingList.services import user_account_service
from PushShoppingList.services.ingredient_unit_service import canonical_unit
from PushShoppingList.services.ingredient_unit_service import normalize_ingredient_unit_fields


@pytest.fixture
def unit_registry_app(monkeypatch, tmp_path):
    users_file = tmp_path / "users.json"
    users_file.write_text(
        json.dumps({
            "users": [
                {
                    "user_id": "user-a",
                    "username": "user-a",
                    "email": "user-a@example.com",
                    "account_status": "active",
                },
                {
                    "user_id": "user-b",
                    "username": "user-b",
                    "email": "user-b@example.com",
                    "account_status": "active",
                },
            ],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        master_data,
        "RECIPE_MASTER_DB_PATH",
        tmp_path / "recipe_master.sqlite3",
    )
    monkeypatch.setattr(storage_service, "USER_DATA_DIR", tmp_path / "users")
    monkeypatch.setattr(storage_service, "GUEST_DATA_DIR", tmp_path / "guests")
    monkeypatch.setattr(user_account_service, "USERS_FILE", users_file)
    monkeypatch.setattr(
        guest_session_service,
        "GUEST_SESSIONS_FILE",
        tmp_path / "guest_sessions.json",
    )
    monkeypatch.setattr(
        guest_session_service,
        "GUEST_DATA_DIR",
        tmp_path / "guests",
    )
    monkeypatch.setenv("JOB_QUEUE_MODE", "inline")

    app = create_app()
    app.config.update(TESTING=True)
    return app


def sign_in(client, user_id):
    with client.session_transaction() as active_session:
        active_session["user_id"] = user_id


def registry_for(client):
    response = client.get("/api/master-data/units")
    assert response.status_code == 200
    return response.get_json()["registry"]


def unit_named(registry, name):
    return next(unit for unit in registry["units"] if unit["name"] == name)


@pytest.mark.parametrize("custom_alias", [False, True])
def test_each_upgrade_preserves_existing_registry(unit_registry_app, custom_alias):
    from PushShoppingList.services.ingredient_count_service import classify

    with unit_registry_app.test_request_context("/"):
        session["user_id"] = "user-a"
        master_data.ensure_workspace_unit_registry()
        with master_data.recipe_master_connection() as connection:
            connection.execute("DELETE FROM workspace_units WHERE user_id='user-a' AND id='count_each'")
            connection.execute("UPDATE workspace_unit_registry_seeds SET seed_version='canonical_units_v1' "
                               "WHERE user_id='user-a'")
            connection.execute("UPDATE workspace_units SET sort_order=999 WHERE user_id='user-a' AND id='count_piece'")
            if custom_alias:
                connection.execute("UPDATE workspace_unit_aliases SET alias='each', normalized_alias='each' "
                                   "WHERE user_id='user-a' AND normalized_alias='pc'")
        preview = master_data.read_workspace_unit_registry("user-a")
        assert preview["aliases"]["each"] == ("piece" if custom_alias else "each")
        assert classify(dict(ingredient="onion", quantity="1")) == ("review" if custom_alias else "safe")
        upgraded = master_data.ensure_workspace_unit_registry()
        assert [row["id"] for row in upgraded["units"]] == [row["id"] for row in preview["units"]]
        assert unit_named(upgraded, "piece")["sort_order"] == 999
        assert upgraded["aliases"] == preview["aliases"]
        assert master_data.ensure_workspace_unit_registry() == upgraded


def test_create_unit_with_multiple_aliases_persists_and_reaches_editor_menu(
    unit_registry_app,
):
    with unit_registry_app.test_client() as client:
        sign_in(client, "user-a")
        created = client.post(
            "/api/master-data/units",
            json={
                "canonical_name": "scoop",
                "category": "count_package",
                "aliases": ["scoops", "sc"],
            },
        )
        assert created.status_code == 201
        payload = created.get_json()
        assert payload["ok"] is True
        assert unit_named(payload["registry"], "scoop")["aliases"] == ["sc", "scoops"]

    with unit_registry_app.test_client() as next_client:
        sign_in(next_client, "user-a")
        persisted = registry_for(next_client)
        assert unit_named(persisted, "scoop")["custom"] is True
        editor = next_client.get(
            "/recipe/edit",
            query_string={
                "viewer_user_id": "user-a",
                "url": "https://example.test/recipes/persistent-unit",
            },
        )
        assert editor.status_code == 200
        soup = BeautifulSoup(editor.get_data(as_text=True), "html.parser")
        editor_registry = json.loads(soup.select_one("#ingredientUnitConfig").string)
        assert unit_named(editor_registry, "scoop")["id"] == payload["unit_id"]
        assert editor_registry["aliases"]["sc"] == "scoop"


def test_edit_custom_name_and_add_remove_aliases_updates_normalization(
    unit_registry_app,
):
    with unit_registry_app.test_client() as client:
        sign_in(client, "user-a")
        created = client.post(
            "/api/master-data/units",
            json={
                "canonical_name": "scoop",
                "category": "count_package",
                "aliases": ["scoops", "scoopful"],
            },
        ).get_json()
        unit_id = created["unit_id"]
        edited = client.put(
            f"/api/master-data/units/{unit_id}",
            json={
                "canonical_name": "measuring scoop",
                "category": "count_package",
                "aliases": ["scoops", "ms"],
            },
        )
        assert edited.status_code == 200
        unit = unit_named(edited.get_json()["registry"], "measuring scoop")
        assert unit["category"] == "count_package"
        assert set(unit["aliases"]) == {"scoop", "scoops", "ms"}
        assert "scoopful" not in edited.get_json()["registry"]["aliases"]

        with unit_registry_app.test_request_context("/"):
            session["user_id"] = "user-a"
            normalized = normalize_ingredient_unit_fields({
                "ingredient": "protein powder",
                "quantity": "1",
                "unit": "ms",
            })
            assert normalized["unit"] == "measuring scoop"
            assert normalized["unit_id"] == unit_id

        removed = client.patch(
            f"/api/master-data/units/{unit_id}",
            json={
                "canonical_name": "measuring scoop",
                "category": "count_package",
                "aliases": ["ms"],
            },
        ).get_json()
        assert unit_named(removed["registry"], "measuring scoop")["aliases"] == ["ms"]


def test_seeded_category_is_editable_and_unit_cannot_be_deleted(unit_registry_app):
    master_data.ensure_workspace_unit_registry('user-a')
    with unit_registry_app.test_client() as client:
        sign_in(client, "user-a")
        original = unit_named(registry_for(client), "teaspoon")
        edited = client.put(
            f'/api/master-data/units/{original["id"]}',
            json={"canonical_name": original["name"], "category": "count_package",
                  "aliases": original["aliases"]},
        )
        assert edited.status_code == 200
        changed = unit_named(edited.json["registry"], "teaspoon")
        assert changed["category"] == "count_package"
        assert changed["id"] == original["id"] and changed["seeded"] is True
        assert client.delete(f'/api/master-data/units/{original["id"]}').status_code == 405
        assert unit_named(registry_for(client), "teaspoon") == changed


def test_edit_seeded_unit_keeps_stable_id_and_migrates_recipe_references(
    unit_registry_app,
):
    with unit_registry_app.test_client() as client:
        sign_in(client, "user-a")
        registry = registry_for(client)
        teaspoon = unit_named(registry, "teaspoon")

        with unit_registry_app.test_request_context("/"):
            session["user_id"] = "user-a"
            master_data.sync_recipe_master_records(
                "https://example.test/recipes/seeded-rename",
                recipe_data={
                    "ingredients": [{
                        "ingredient": "salt",
                        "quantity": "1",
                        "unit": "teaspoon",
                    }],
                },
                user_id="user-a",
            )
            recipe_edit_service.save_recipe_output(
                "https://example.test/recipes/seeded-rename",
                {
                    "source_url": "https://example.test/recipes/seeded-rename",
                    "ingredients": [{
                        "ingredient": "salt",
                        "quantity": "1",
                        "unit": "teaspoon",
                        "unit_id": teaspoon["id"],
                    }],
                },
            )

        edited = client.put(
            f'/api/master-data/units/{teaspoon["id"]}',
            json={
                "canonical_name": "measuring teaspoon",
                "category": "volume",
                "aliases": ["tsp", "tsps", "teaspoons"],
            },
        )
        assert edited.status_code == 200
        renamed = unit_named(edited.get_json()["registry"], "measuring teaspoon")
        assert renamed["id"] == teaspoon["id"]
        assert renamed["seeded"] is True
        assert "teaspoon" in renamed["aliases"]

        with master_data.recipe_master_connection() as connection:
            stored = connection.execute(
                """
                SELECT unit, unit_id FROM recipe_ingredients
                 WHERE user_id = ? AND recipe_id = ?
                """,
                (
                    "user-a",
                    master_data.recipe_id_for_url(
                        "https://example.test/recipes/seeded-rename"
                    ),
                ),
            ).fetchone()
        assert stored["unit"] == "measuring teaspoon"
        assert stored["unit_id"] == teaspoon["id"]

        with unit_registry_app.test_request_context("/"):
            session["user_id"] = "user-a"
            assert canonical_unit("teaspoon")["name"] == "measuring teaspoon"
            assert canonical_unit("tsp")["id"] == teaspoon["id"]
            saved_recipe = recipe_edit_service.load_editable_recipe(
                "https://example.test/recipes/seeded-rename"
            )
            assert saved_recipe["recipe"]["ingredients"][0]["unit"] == "measuring teaspoon"
            assert saved_recipe["recipe"]["ingredients"][0]["unit_id"] == teaspoon["id"]

        refreshed = registry_for(client)
        assert unit_named(refreshed, "measuring teaspoon")["id"] == teaspoon["id"]


def test_collisions_and_repeated_submissions_do_not_create_duplicates(
    unit_registry_app,
):
    request_payload = {
        "canonical_name": "scoop",
        "category": "count_package",
        "aliases": ["scp", "scoops"],
    }
    with unit_registry_app.test_client() as client:
        sign_in(client, "user-a")
        first = client.post("/api/master-data/units", json=request_payload)
        repeated = client.post("/api/master-data/units", json=request_payload)
        assert first.status_code == 201
        assert repeated.status_code == 200
        assert repeated.get_json()["created"] is False
        assert sum(
            unit["name"] == "scoop"
            for unit in repeated.get_json()["registry"]["units"]
        ) == 1

        canonical_collision = client.post(
            "/api/master-data/units",
            json={
                "canonical_name": "SCOOP",
                "category": "volume",
                "aliases": [],
            },
        )
        assert canonical_collision.status_code == 422
        assert "canonical_name" in canonical_collision.get_json()["errors"]

        alias_collision = client.post(
            "/api/master-data/units",
            json={
                "canonical_name": "ladle",
                "category": "volume",
                "aliases": ["scp"],
            },
        )
        assert alias_collision.status_code == 422
        assert alias_collision.get_json()["errors"]["aliases"]["0"]

        built_in_collision = client.post(
            "/api/master-data/units",
            json={
                "canonical_name": "pour",
                "category": "volume",
                "aliases": ["cup"],
            },
        )
        assert built_in_collision.status_code == 422

        duplicate_aliases = client.post(
            "/api/master-data/units",
            json={
                "canonical_name": "ladle",
                "category": "volume",
                "aliases": ["ld", "LD", ""],
            },
        )
        assert duplicate_aliases.status_code == 422
        assert set(duplicate_aliases.get_json()["errors"]["aliases"]) == {"1", "2"}

        invented_category = client.post(
            "/api/master-data/units",
            json={
                "canonical_name": "recipe minute",
                "category": "time",
                "aliases": [],
            },
        )
        assert invented_category.status_code == 422
        assert invented_category.get_json()["errors"]["category"] == (
            "Choose a unit category."
        )


def test_registry_is_workspace_isolated_and_unit_routes_require_authorization(
    unit_registry_app,
):
    with unit_registry_app.test_client() as unauthenticated:
        denied = unauthenticated.post(
            "/api/master-data/units",
            json={
                "canonical_name": "scoop",
                "category": "count_package",
                "aliases": [],
            },
        )
        assert denied.status_code == 401

    with unit_registry_app.test_client() as user_a:
        sign_in(user_a, "user-a")
        created = user_a.post(
            "/api/master-data/units",
            json={
                "canonical_name": "scoop",
                "category": "count_package",
                "aliases": ["scp"],
            },
        ).get_json()
        unit_id = created["unit_id"]

    with unit_registry_app.test_client() as user_b:
        sign_in(user_b, "user-b")
        registry = registry_for(user_b)
        assert all(unit["name"] != "scoop" for unit in registry["units"])
        forbidden_edit = user_b.put(
            f"/api/master-data/units/{unit_id}",
            json={
                "canonical_name": "stolen scoop",
                "category": "volume",
                "aliases": [],
            },
        )
        assert forbidden_edit.status_code == 404
        assert "scoop" not in forbidden_edit.get_data(as_text=True).lower()
        forbidden_usage = user_b.get(
            f"/api/master-data/units/{unit_id}/references"
        )
        assert forbidden_usage.status_code == 404


def test_units_page_exposes_accessible_inline_editor_and_import_offer(
    unit_registry_app,
):
    with unit_registry_app.test_client() as client:
        sign_in(client, "user-a")
        response = client.get("/admin/master-data/units")
    assert response.status_code == 200
    soup = BeautifulSoup(response.get_data(as_text=True), "html.parser")
    add_buttons = soup.select("button[data-unit-master-add-button]")
    assert len(add_buttons) == 2
    assert all(button.get("type") == "button" for button in add_buttons)
    assert all(button.get("aria-controls") == "unitMasterDraft" for button in add_buttons)
    assert all(button.get("aria-expanded") == "false" for button in add_buttons)
    assert all(button.get_text(" ", strip=True) == "Add Unit" for button in add_buttons)
    assert soup.select_one("dialog[data-unit-master-dialog]") is None
    form = soup.select_one("form#unitMasterInlineEditor[data-unit-master-form]")
    assert form is not None
    assert form.has_attr("hidden")
    assert form.get("role") == "dialog"
    assert form.get("popover") == "manual"
    assert form.select_one("[data-unit-master-name], [data-unit-master-category-select], [data-unit-master-save]") is None
    assert soup.select_one(".unit-master-ai-assist, .unit-master-inline-editor") is None
    assert soup.select_one("[data-unit-draft-home]").has_attr("hidden")
    alias_input = form.select_one("[data-unit-master-alias-input]")
    assert alias_input is not None and not alias_input.has_attr("disabled")
    expected = {unit['id']: unit for unit in master_data.default_workspace_unit_registry_payload()['units']}
    rows = soup.select('[data-unit-master-row]')
    assert len(rows) == len(expected)
    for row in rows:
        unit = expected[row['data-unit-id']]
        name = row.select_one('[data-unit-row-activate="name"]')
        category = row.select_one('[data-unit-row-activate="category"]')
        assert name.name == category.name == 'button'
        assert name.get_text(strip=True) == unit['name']
        assert category.get_text(strip=True) == dict(master_data.UNIT_REGISTRY_CATEGORIES)[unit['category']]
        assert category['aria-haspopup'] == 'menu'
        for control in (name, category):
            assert not any(control.has_attr(attr) for attr in ('disabled', 'readonly', 'hidden'))
            assert control.get('aria-label')
        assert row.select_one('input, select') is None
        assert row.select_one('[data-unit-row-save]').has_attr('disabled')
        assert not row.select_one('[data-unit-row-save]').has_attr('hidden')
        assert row.select_one('[data-unit-row-cancel]').has_attr('hidden')
        assert row.select_one('[data-unit-row-save]').get_text(strip=True) == 'Save'
        assert row.select_one('[data-unit-master-edit-button]') is None
    assert not soup.select("[data-unit-master-category-readonly]")
    assert form.select_one("[data-unit-master-alias-chips]") is not None
    assert "unitAliasPreview" in form.select_one("[data-unit-master-alias-input]")["aria-describedby"]
    assert form.select_one("[data-unit-master-alias-error]")["aria-live"] == "polite"
    assert form.select_one("[data-unit-master-dirty-status]")["aria-live"] == "polite"
    assert form.select_one("[data-unit-master-editor-feedback]")["role"] == "status"
    ai_button = form.select_one("[data-unit-master-ai-suggest]")
    assert ai_button is not None
    assert soup.select_one("[data-unit-master-page]")["data-suggest-url"] == (
        "/api/master-data/units/suggest"
    )
    assert soup.select_one("[data-unit-master-import]") is not None
    assert expected["count_each"]["name"] == "each"
    assert soup.select_one("[data-unit-master-total-count]").get_text(strip=True) == str(len(expected))
    assert soup.select_one("[data-unit-master-count-label]").get_text(" ", strip=True) == (
        f"Showing {len(expected)} of {len(expected)} Units."
    )
    assert soup.select_one(".unit-master-stats") is None
    assert soup.select_one(".unit-master-add-footer") is not None
    assert len(soup.select("[data-unit-row-save]")) == len(expected)

    assert all(button.get("aria-controls") == "unitMasterInlineEditor"
               and button.get("aria-expanded") == "false"
               and button.get("aria-haspopup") == "dialog"
               and button.get("aria-label") == button.get("title") == "Manage aliases"
               and not button.has_attr("disabled")
               for button in soup.select("[data-unit-row-alias]"))
    assert len(soup.select('[data-unit-row-alias="add"]')) == len(expected)
    assert not soup.select('[data-unit-row-alias="suggest"]')
    for row in soup.select('[data-unit-master-row]'):
        if not row.select('.unit-master-aliases code'):
            assert row.select_one('.unit-master-no-aliases').get_text(strip=True) == 'No aliases'


def test_unit_usage_counts_distinct_recipes_and_lists_matching_lines(
    unit_registry_app,
    monkeypatch,
):
    monkeypatch.setattr(
        "PushShoppingList.routes.main_routes.recipe_cover_image_for_view",
        lambda *_args, **_kwargs: {
            "thumb_url": "/static/generated/recipe-thumb.webp",
            "srcset": "/static/generated/recipe-thumb.webp 52w",
            "alt": "Recipe thumbnail",
        },
    )
    first_url = "https://example.test/recipes/teaspoon-first"
    second_url = "https://example.test/recipes/teaspoon-option"
    master_data.sync_recipe_master_records(
        first_url,
        recipe_data={
            "ingredients": [
                {
                    "recipe_ingredient_id": "salt",
                    "ingredient": "salt",
                    "quantity": "1",
                    "unit": "tsp",
                    "original_text": "1 tsp salt",
                },
                {
                    "recipe_ingredient_id": "vanilla",
                    "ingredient": "vanilla",
                    "quantity": "2",
                    "unit": "teaspoons",
                    "original_text": "2 teaspoons vanilla",
                },
            ],
        },
        user_id="user-a",
    )
    master_data.sync_recipe_master_records(
        second_url,
        recipe_data={
            "ingredients": [{
                "recipe_ingredient_id": "sweetener",
                "ingredient": "sugar",
                "quantity": "1",
                "unit": "tablespoon",
                "original_text": "1 tablespoon sugar",
                "substitutions": [{
                    "alternative_id": "honey-option",
                    "alternative_label": "Honey",
                    "option_type": "substitution",
                    "ingredient": "honey",
                    "quantity": "1",
                    "unit": "tsp",
                    "original_text": "1 tsp honey",
                }],
            }],
        },
        user_id="user-a",
    )

    with unit_registry_app.test_client() as client:
        sign_in(client, "user-a")
        registry = registry_for(client)
        teaspoon = unit_named(registry, "teaspoon")
        assert teaspoon["recipe_count"] == 2

        response = client.get(
            f'/api/master-data/units/{teaspoon["id"]}/references'
        )
        assert response.status_code == 200
        payload = response.get_json()
        assert payload["total"] == 2
        assert payload["total_reference_count"] >= 3
        assert all(
            reference["recipe_image_url"]
            == "/static/generated/recipe-thumb.webp"
            for reference in payload["references"]
        )
        assert all(
            reference["recipe_image_alt"] == "Recipe thumbnail"
            for reference in payload["references"]
        )
        assert {row["recipe_id"] for row in payload["references"]} == {
            master_data.recipe_id_for_url(first_url),
            master_data.recipe_id_for_url(second_url),
        }
        all_matches = [
            match
            for reference in payload["references"]
            for match in reference["matches"]
        ]
        assert {match["ingredient_line"] for match in all_matches} >= {
            "1 tsp salt",
            "2 teaspoons vanilla",
            "1 tsp honey",
        }
        honey_match = next(
            match for match in all_matches if match["ingredient_line"] == "1 tsp honey"
        )
        assert honey_match["kind"] == "option"
        assert honey_match["context"] == "Honey"


def test_units_page_renders_clickable_recipe_counts_and_usage_dialog(
    unit_registry_app,
):
    master_data.sync_recipe_master_records(
        "https://example.test/recipes/usage-page",
        recipe_data={
            "ingredients": [{
                "ingredient": "salt",
                "quantity": "1",
                "unit": "teaspoon",
                "original_text": "1 teaspoon salt",
            }],
        },
        user_id="user-a",
    )

    with unit_registry_app.test_client() as client:
        sign_in(client, "user-a")
        response = client.get("/admin/master-data/units")

    assert response.status_code == 200
    soup = BeautifulSoup(response.get_data(as_text=True), "html.parser")
    headers = [
        header.get_text(" ", strip=True)
        for header in soup.select(".unit-master-table-head [role='columnheader']")[:8]
    ]
    assert headers == [
        "Order",
        "Canonical name",
        "Accepted aliases",
        "Category",
        "Recipe Display",
        "Used in",
        "Source",
        "Action",
    ]
    teaspoon_row = next(
        row
        for row in soup.select("[data-unit-master-row]")
        if row.select_one('[data-unit-row-activate="name"]').get_text(strip=True) == "teaspoon"
    )
    usage_button = teaspoon_row.select_one("[data-unit-master-usage-button]")
    assert usage_button is not None
    assert usage_button.select_one("strong").get_text(strip=True) == "1"
    assert usage_button["aria-controls"] == "unitMasterUsageDialog"
    assert soup.select_one("dialog[data-unit-master-usage-dialog]") is not None
    assert soup.select_one("[data-unit-master-page]")["data-usage-url-template"] == (
        "/api/master-data/units/__UNIT_ID__/references"
    )
    script = Path("PushShoppingList/static/js/units.js").read_text(encoding="utf-8")
    css = Path("PushShoppingList/static/css/app.css").read_text(encoding="utf-8")
    assert "const createUsageRecipeVisual = reference =>" in script
    assert 'image.loading = "lazy";' in script
    assert 'image.addEventListener("error", revealFallback, { once: true });' in script
    assert "unit-master-usage-recipe-fallback" in script
    assert ".unit-master-usage-recipe-visual" in css
    assert ".unit-master-usage-recipe-fallback" in css


def test_unit_inline_editor_uses_compact_registry_styles():
    css = Path("PushShoppingList/static/css/app.css").read_text(encoding="utf-8")
    alias_button_rules = css[
        css.index(".unit-master-alias-chip button {"):
        css.index(".unit-master-alias-chip small {")
    ]

    assert "width: 24px;" in alias_button_rules
    assert ".unit-master-page--registry-v2 .unit-master-category-list" in css
    assert "grid-template-columns: minmax(0, 1fr);" in css
    assert ":is(.unit-master-page--registry-v2, .master-data-inline-page) .unit-master-alias-popover[hidden] { display: none !important; }" in css
    assert ".unit-master-page--registry-v2 .unit-master-add-footer" in css


def test_unit_registry_uses_readable_type_at_normal_browser_zoom():
    css = Path("PushShoppingList/static/css/app.css").read_text(encoding="utf-8")
    table_head_start = css.index(".unit-master-table-head {")
    row_start = css.index(".unit-master-row {", table_head_start)
    table_head_rules = css[
        table_head_start:
        row_start
    ]
    row_rules = css[
        row_start:
        css.index(".unit-master-row:last-child")
    ]
    alias_rules = css[
        css.index(".unit-master-aliases code {"):
        css.index(".unit-master-aliases > span")
    ]
    source_badge_rules = css[
        css.index(".unit-master-source-badge {"):
        css.index(".unit-master-source-badge.user-created")
    ]

    assert "font-size: 12px;" in table_head_rules
    assert "font-size: 14px;" in row_rules
    assert "min-height: 58px;" in row_rules
    assert "font-size: 13px;" in alias_rules
    assert "color: var(--app-text);" in alias_rules
    assert "font-size: 12px;" in source_badge_rules


def test_ai_suggestion_returns_only_aliases_without_persisting(
    unit_registry_app,
    monkeypatch,
):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(
        unit_suggestion_service,
        "request_openai_unit_suggestion",
        lambda values, user_id=None: (
            {
                "canonical_name": "serving scoop",
                "category": "volume",
                "aliases": ["ss", "scoops", "cup", "SS", "serving scoop"],
            },
            "test-model",
            "test",
        ),
    )

    with unit_registry_app.test_client() as client:
        sign_in(client, "user-a")
        before = registry_for(client)
        response = client.post(
            "/api/master-data/units/suggest",
            headers={"X-Requested-With": "fetch"},
            json={
                "canonical_name": "scoop",
                "category": "count_package",
                "aliases": ["scoopful"],
            },
        )
        after = registry_for(client)

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["ok"] is True
    assert payload["suggestion"] == {
        "aliases": ["scoopful", "ss", "scoops", "serving scoop"],
    }
    assert any('Ignored "cup"' in warning for warning in payload["warnings"])
    assert len(after["units"]) == len(before["units"])
    assert all(unit["name"] != "serving scoop" for unit in after["units"])


def test_ai_suggestion_keeps_entered_name_when_ai_canonical_collides(
    unit_registry_app,
    monkeypatch,
):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(
        unit_suggestion_service,
        "request_openai_unit_suggestion",
        lambda values, user_id=None: (
            {
                "canonical_name": "cup",
                "category": "volume",
                "aliases": ["scp", "cups"],
            },
            "test-model",
            "test",
        ),
    )

    with unit_registry_app.test_client() as client:
        sign_in(client, "user-a")
        response = client.post(
            "/api/master-data/units/suggest",
            json={
                "canonical_name": "scoop",
                "category": "count_package",
                "aliases": [],
            },
        )

    assert response.status_code == 200
    payload = response.get_json()
    assert set(payload["suggestion"]) == {"aliases"}
    assert payload["suggestion"]["aliases"] == ["scp"]
    assert any("cups" in warning for warning in payload["warnings"])


def test_ai_suggestion_collision_filter_is_workspace_scoped(
    unit_registry_app,
    monkeypatch,
):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(
        unit_suggestion_service,
        "request_openai_unit_suggestion",
        lambda values, user_id=None: (
            {
                "canonical_name": values["canonical_name"],
                "category": "volume",
                "aliases": ["workspace-only"],
            },
            "test-model",
            "test",
        ),
    )

    with unit_registry_app.test_client() as user_a:
        sign_in(user_a, "user-a")
        created = user_a.post(
            "/api/master-data/units",
            json={
                "canonical_name": "private measure",
                "category": "count_package",
                "aliases": ["workspace-only"],
            },
        )
        assert created.status_code == 201
        response_a = user_a.post(
            "/api/master-data/units/suggest",
            json={"canonical_name": "ladleful", "category": "volume", "aliases": []},
        )

    with unit_registry_app.test_client() as user_b:
        sign_in(user_b, "user-b")
        response_b = user_b.post(
            "/api/master-data/units/suggest",
            json={"canonical_name": "ladleful", "category": "volume", "aliases": []},
        )

    assert response_a.get_json()["suggestion"]["aliases"] == []
    assert response_b.get_json()["suggestion"]["aliases"] == ["workspace-only"]


def test_ai_suggestion_rejects_invalid_or_unauthorized_requests(
    unit_registry_app,
    monkeypatch,
):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    calls = []
    monkeypatch.setattr(
        unit_suggestion_service,
        "request_openai_unit_suggestion",
        lambda values, user_id=None: calls.append(values),
    )

    with unit_registry_app.test_client() as anonymous:
        unauthorized = anonymous.post(
            "/api/master-data/units/suggest",
            headers={"X-Requested-With": "fetch"},
            json={"canonical_name": "scoop"},
        )
    with unit_registry_app.test_client() as client:
        sign_in(client, "user-a")
        blank = client.post(
            "/api/master-data/units/suggest",
            json={"canonical_name": "   ", "category": "volume"},
        )
        existing = client.post(
            "/api/master-data/units/suggest",
            json={"canonical_name": "TBSP", "category": "volume"},
        )

    assert unauthorized.status_code == 401
    assert blank.status_code == 422
    assert blank.get_json()["errors"]["canonical_name"]
    assert existing.status_code == 422
    assert "tablespoon" in existing.get_json()["errors"]["canonical_name"]
    assert calls == []


def test_ai_suggestion_failure_does_not_change_the_registry(
    unit_registry_app,
    monkeypatch,
):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(
        unit_suggestion_service,
        "request_openai_unit_suggestion",
        lambda values, user_id=None: (_ for _ in ()).throw(RuntimeError("temporary")),
    )

    with unit_registry_app.test_client() as client:
        sign_in(client, "user-a")
        before = registry_for(client)
        response = client.post(
            "/api/master-data/units/suggest",
            json={"canonical_name": "scoop", "category": "count_package"},
        )
        after = registry_for(client)

    assert response.status_code == 503
    assert "not changed" in response.get_json()["error"]
    assert after == before


def test_legacy_browser_unit_import_skips_existing_names(unit_registry_app):
    with unit_registry_app.test_client() as client:
        sign_in(client, "user-a")
        imported = client.post(
            "/api/master-data/units/import-local",
            json={"units": ["scoop", "SCOOP", "cup", "ladle"]},
        )
        assert imported.status_code == 200
        payload = imported.get_json()
        assert set(payload["imported"]) == {"scoop", "ladle"}
        assert {item["name"] for item in payload["skipped"]} == {"SCOOP", "cup"}
        assert sum(unit["name"] == "scoop" for unit in payload["registry"]["units"]) == 1
