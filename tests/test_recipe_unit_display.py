"""Presentation preferences must never change the ingredient or shopping inputs."""
from copy import deepcopy
import os
import sqlite3

import pytest

from flask import session

from browser_queue import browser_scenario
from PushShoppingList.services import ingredient_unit_service as units
from PushShoppingList.services import recipe_master_data_service as master
from PushShoppingList.services import recipe_edit_service as editor
from PushShoppingList.services import recipe_preview_service as preview
from PushShoppingList.services import shopping_totals
from PushShoppingList.services.ingredient_count_service import classify
from PushShoppingList.services.recipe_unit_display import display_settings
from test_unit_registry_management import unit_registry_app, sign_in, registry_for, unit_named
from test_recipe_preview_service import URL, recipe, shared_preview_card


API = "/api/master-data/units"


def test_persistent_display_modes_and_scoped_aliases(unit_registry_app):
    with unit_registry_app.test_client() as client:
        sign_in(client, "user-a")
        original = registry_for(client)
        for unit in original["units"]:
            expected = {"each": "hidden", "piece": "automatic"}.get(unit["name"], "always")
            assert unit["recipe_display_mode"] == expected
        created = client.post(API, json=dict(canonical_name="scoop", category="count_package", aliases=["scoops"]))
        assert created.status_code == 201
        scoop = unit_named(created.json["registry"], "scoop")
        assert scoop["recipe_display_mode"] == "always"
        for value in ("", None, "never", True, {}, []):
            response = client.patch(API + "/count_each", json=dict(recipe_display_mode=value))
            assert response.status_code == 422 and "recipe_display_mode" in response.json["errors"]
        for key in ("count_each", scoop["id"]):
            mode = "always" if key == "count_each" else "hidden"
            response = client.patch(API + "/" + key, json=dict(recipe_display_mode=mode))
            assert response.status_code == 200
        assert units.canonical_unit("scoops")["recipe_display_mode"] == "hidden"
        assert display_settings({"ingredients":[{"unit":"scoops"}]})["scoops"]["mode"] == "hidden"
        assert client.put(API + "/" + scoop["id"], json=dict(canonical_name="scoop", aliases=["scoops"])).status_code == 200
    with unit_registry_app.test_client() as client:
        sign_in(client, "user-a")
        reloaded = registry_for(client)
        assert unit_named(reloaded, "each")["recipe_display_mode"] == "always"
        assert unit_named(reloaded, "scoop")["recipe_display_mode"] == "hidden"
        assert unit_named(reloaded, "scoop")["aliases"] == ["scoops"]
        sign_in(client, "user-b")
        other = registry_for(client)
        assert unit_named(other, "each")["recipe_display_mode"] == "hidden"
        assert not any(u["name"] == "scoop" for u in other["units"])


def test_upgrade_old_table_keeps_names_and_order():
    with sqlite3.connect(":memory:") as db:
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE workspace_units (
            user_id TEXT, id TEXT, name TEXT, normalized_name TEXT, category TEXT,
            is_seeded INTEGER, sort_order INTEGER, created_at TEXT, updated_at TEXT,
            PRIMARY KEY(user_id, id), UNIQUE(user_id, normalized_name))""")
        db.executemany("INSERT INTO workspace_units VALUES ('a', ?, ?, ?, 'count_package', ?, ?, '', '')", [
            ("count_piece", "piece", "piece", 1, 0), ("custom", "scoop", "scoop", 0, 1),
            ("count_each", "each", "each", 1, 2)])
        db.execute("""CREATE TABLE workspace_unit_aliases (
            user_id TEXT, canonical_unit_id TEXT, alias TEXT, normalized_alias TEXT,
            created_at TEXT, updated_at TEXT, PRIMARY KEY(user_id, normalized_alias))""")
        db.execute("INSERT INTO workspace_unit_aliases VALUES ('a', 'custom', 'scoops', 'scoops', '', '')")
        def read():
            return master._workspace_unit_registry_payload_from_connection(db, "a")
        before = read()
        assert [u["recipe_display_mode"] for u in before["units"]] == ["automatic", "always", "hidden"]
        master.ensure_recipe_master_schema(db)
        assert read() == before
        db.execute("UPDATE workspace_units SET recipe_display_mode='always' WHERE id='count_each'")
        master.ensure_recipe_master_schema(db)
        assert unit_named(read(), "each")["recipe_display_mode"] == "always"


def _card(model, combined=False, editing=False):
    return shared_preview_card(model, combined=combined, editing=editing).select_one(".recipe-preview-ingredients")


def test_hidden_units_and_aliases_in_view_and_edit(recipe, unit_registry_app):
    recipe["ingredients"] = [
        dict(ingredient="lemon", unit="each", quantity="2", preparation="juiced and zested"),
        dict(ingredient="onion", unit="piece", quantity="2", size="large"),
        dict(ingredient="chocolate", unit="piece", quantity="2"),
        dict(ingredient="flour", unit="cup", quantity="2"),
        dict(ingredient="garlic", unit="clove", quantity="2"),
        dict(ingredient="lemon", unit="each", quantity="1/2", size="small"),
        dict(ingredient="rice", unit="each", quantity="2"),
    ]
    before = deepcopy(recipe)
    with unit_registry_app.test_request_context("/"):
        session["user_id"] = "user-a"
        view = preview.build_recipe_preview({"url":URL})["recipe"]
        for combined in (False, True):
            line = _card(view, combined).get_text(" ", strip=True)
            for text in ("2 lemons", "juiced and zested", "2 large onions", "2 pieces of chocolate",
                         "2 cups flour", "2 cloves garlic", "1/2 small lemon"):
                assert text in line
            assert " each " not in line
            assert "2 rice" in line and "rices" not in line
            quick = _card(view, combined, editing=True).get_text(" ", strip=True)
            assert "2 lemons" in quick and "1/2 small lemon" in quick and " each " not in quick
        assert master.save_workspace_unit({"recipe_display_mode":"always"}, "count_each")["ok"]
        assert master.save_workspace_unit({"recipe_display_mode":"hidden"}, "volume_cup")["ok"]
        model = preview.build_recipe_preview({"url":URL, "options":{"scale":2}})["recipe"]
        line = _card(model).get_text(" ", strip=True)
        assert "4 each lemons" in line and "4 flour" in line and "4 cups" not in line
        quick = _card(model, editing=True).get_text(" ", strip=True)
        assert "4 cups flour" in quick and "4 each lemons" in quick
        assert model["ingredients"][3]["unit"] == "cup"
    assert recipe == before


def test_display_applies_to_choices_and_promoted_totals(recipe, unit_registry_app):
    with unit_registry_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert master.save_workspace_unit({"recipe_display_mode":"hidden"}, "volume_cup")["ok"]
        view = preview.build_recipe_preview({"url":URL})["recipe"]
        assert "cup" not in _card(view).get_text(" ", strip=True)
        assert "1/4 cup" in _card(view, editing=True).get_text(" ", strip=True)
        recipe["ingredients"] = [dict(ingredient="flour", quantity="8", unit="tablespoon") for _ in range(2)]
        view = preview.build_recipe_preview({"url":URL})["recipe"]
        combined = _card(view, combined=True)
        title = combined.select_one(".recipe-preview-choice-title").get_text(" ", strip=True)
        assert title == "1 flour"
        assert "8 tablespoons" in combined.get_text(" ", strip=True)
        assert "1 cup flour" in _card(view, combined=True, editing=True).get_text(" ", strip=True)


def test_relevant_pdf_revisions_only_and_shopping_unchanged(recipe, unit_registry_app):
    recipe["ingredients"] = [dict(ingredient="lemon", quantity="2", unit="each")]
    other = dict(recipe, ingredients=[dict(ingredient="salt", quantity="1", unit="tsp")])
    sources = [dict(quantity="2 each"), dict(quantity="3 each")]
    with unit_registry_app.test_request_context("/"):
        session["user_id"] = "user-a"
        before = shopping_totals.summarize("Lemon", sources)
        assert before["primary"]["display"] == "5"
        fingerprint = lambda r: (editor.recipe_pdf_revision(r), editor.generated_pdf_content_revision(r))
        rev = fingerprint(recipe)
        other_rev = fingerprint(other)
        backup_rev = editor.recipe_pdf_revision(recipe, editor.PDF_KIND_WEBPAGE_BACKUP)
        assert master.save_workspace_unit(dict(recipe_display_mode="always"), "count_each")["ok"]
        assert all(x != y for x, y in zip(rev, fingerprint(recipe)))
        assert fingerprint(other) == other_rev
        assert editor.recipe_pdf_revision(recipe, editor.PDF_KIND_WEBPAGE_BACKUP) == backup_rev
        assert shopping_totals.summarize("Lemon", sources) == before
        assert classify(recipe["ingredients"][0]) is None
        assert master.save_workspace_unit(dict(recipe_display_mode="hidden"), "count_each")["ok"]
        assert fingerprint(recipe) == rev

@pytest.mark.skipif(os.getenv("AI_PANTRY_TEST_PDF") != "1", reason="Requires the Chrome PDF renderer")
@browser_scenario()
def test_downloaded_pdf_respects_display_modes(recipe, unit_registry_app, monkeypatch, tmp_path):
    from pypdf import PdfReader

    monkeypatch.setenv("RECIPE_PDF_TEMP_DIR", str(tmp_path))
    recipe["ingredients"] = [
        dict(ingredient="lemon", unit="each", quantity="2"),
        dict(ingredient="flour", unit="cup", quantity="2"),
    ]
    with unit_registry_app.test_request_context("/"):
        session["user_id"] = "user-a"
        assert master.save_workspace_unit(dict(recipe_display_mode="always"), "count_each")["ok"]
        assert master.save_workspace_unit(dict(recipe_display_mode="hidden"), "volume_cup")["ok"]
        stream, _ = preview.create_recipe_preview_pdf({"url": URL, "options": {"combine_ingredients": True}})
        text = "".join(PdfReader(stream).pages[0].extract_text().split())
        assert "2eachlemons" in text and "2flour" in text
        assert "2cupsflour" not in text
