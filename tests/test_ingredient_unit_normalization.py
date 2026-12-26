import json
import sqlite3
from pathlib import Path

import pytest

from PushShoppingList.services import recipe_master_data_service as master_data
from PushShoppingList.services.ingredient_unit_service import CANONICAL_UNITS
from PushShoppingList.services.ingredient_unit_service import UNIT_REGISTRY_CATEGORIES
from PushShoppingList.services.ingredient_unit_service import _static_unit_registry_payload
from PushShoppingList.services.ingredient_unit_service import canonical_unit
from PushShoppingList.services.ingredient_unit_service import display_unit
from PushShoppingList.services.ingredient_unit_service import misplaced_unit_ingredient_details
from PushShoppingList.services.ingredient_unit_service import normalize_ingredient_unit_fields
from PushShoppingList.services import recipe_edit_service
from PushShoppingList.services.recipe_extract_service import normalize_extracted_ingredient_fields
from PushShoppingList.services.recipe_extract_service import parse_structured_ingredient_line


@pytest.mark.parametrize(
    ("aliases", "canonical"),
    [
        (("tsp", "tsps", "teaspoons"), "teaspoon"),
        (("tbsp", "tbs", "tbsps", "tablespoons"), "tablespoon"),
        (("c", "cups"), "cup"),
        (("fl oz", "fluid oz", "fluid ounces"), "fluid ounce"),
        (("oz", "ounces"), "ounce"),
        (("lb", "lbs", "pounds"), "pound"),
        (("g", "grams"), "gram"),
        (("kg", "kilograms"), "kilogram"),
        (("ml", "milliliters"), "milliliter"),
        (("l", "litre", "litres"), "liter"),
        (("pt", "pints"), "pint"),
        (("qt", "quarts"), "quart"),
        (("gal", "gallons"), "gallon"),
        (("pc", "pcs", "pieces"), "piece"),
        (("pkg", "packages"), "package"),
        (("cans",), "can"),
        (("jars",), "jar"),
        (("bottles",), "bottle"),
        (("cloves",), "clove"),
        (("slices",), "slice"),
        (("links",), "link"),
        (("sprigs",), "sprig"),
        (("bunches",), "bunch"),
        (("heads",), "head"),
        (("leaves",), "leaf"),
        (("pinches",), "pinch"),
        (("dashes",), "dash"),
        (("drops",), "drop"),
        (("taste",), "to taste"),
        (("needed",), "as needed"),
    ],
)
def test_required_aliases_resolve_to_canonical_singular_units(aliases, canonical):
    for alias in aliases:
        assert canonical_unit(alias)["name"] == canonical


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("medium onion", {"quantity": "1", "unit": "piece", "ingredient": "onion", "size": "medium"}),
        ("1 large can tomatoes", {"quantity": "1", "unit": "can", "ingredient": "tomatoes", "size": "large"}),
        ("2 small yellow peppers", {"quantity": "2", "unit": "piece", "ingredient": "yellow pepper", "size": "small"}),
        ("salt to taste", {"quantity": "", "unit": "to taste", "ingredient": "salt", "preparation": ""}),
        ("1 cup chopped onion", {"quantity": "1", "unit": "cup", "ingredient": "onion", "preparation": "chopped"}),
        ("1 medium pepper", {"quantity": "1", "unit": "piece", "ingredient": "pepper", "size": "medium"}),
    ],
)
def test_field_placement_examples_are_deterministic(source, expected):
    row = parse_structured_ingredient_line(source)
    row["original_text"] = source
    normalize_ingredient_unit_fields(row)
    for key, value in expected.items():
        assert row.get(key, "") == value


def test_fresh_or_frozen_form_choice_parses_as_one_ingredient_with_an_alternative():
    row = parse_structured_ingredient_line("1 cup fresh or frozen corn")

    assert row["quantity"] == "1"
    assert row["unit"] == "cup"
    assert row["ingredient"] == "corn"
    assert row["preparation"] == "fresh"
    assert len(row["substitutions"]) == 1

    alternative = row["substitutions"][0]
    assert alternative["ingredient"] == "corn"
    assert alternative["quantity"] == "1"
    assert alternative["unit"] == "cup"
    assert alternative["preparation"] == "frozen"
    assert alternative["alternative_label"] == "frozen corn"
    assert alternative["source_note"] == "1 cup fresh or frozen corn"


def test_import_repairs_leading_or_form_choice_and_keeps_cream_style_corn_separate():
    recipe = {
        "ingredients": [
            {
                "original_text": "14 ounce canned cream-style corn",
                "ingredient": "canned cream-style corn",
                "quantity": "14",
                "unit": "ounce",
                "substitutions": [],
            },
            {
                "original_text": "1 cup fresh or frozen corn",
                "ingredient": "OR frozen corn",
                "preparation": "fresh",
                "quantity": "1",
                "unit": "cup",
                "substitutions": [],
            },
        ],
    }

    normalize_extracted_ingredient_fields(
        recipe,
        source_text="\n".join(
            item["original_text"]
            for item in recipe["ingredients"]
        ),
    )

    assert len(recipe["ingredients"]) == 2
    assert recipe["ingredients"][0]["ingredient"] == "canned cream-style corn"
    assert recipe["ingredients"][0]["substitutions"] == []

    corn = recipe["ingredients"][1]
    assert corn["ingredient"] == "corn"
    assert corn["parsed_name"] == "corn"
    assert corn["normalized_name"] == "corn"
    assert corn["preparation"] == "fresh"
    assert corn["store_section"] == "PRODUCE"
    assert len(corn["substitutions"]) == 1

    frozen = corn["substitutions"][0]
    assert frozen["ingredient"] == "corn"
    assert frozen["quantity"] == "1"
    assert frozen["unit"] == "cup"
    assert frozen["preparation"] == "frozen"
    assert frozen["store_section"] == "FROZEN"
    assert frozen["alternative_label"] == "frozen corn"


def test_import_does_not_duplicate_an_existing_frozen_form_alternative():
    recipe = {
        "ingredients": [{
            "original_text": "1 cup fresh or frozen corn",
            "ingredient": "fresh OR frozen corn",
            "quantity": "1",
            "unit": "cup",
            "substitutions": [{
                "alternative_id": "source-frozen-corn",
                "ingredient": "corn",
                "quantity": "1",
                "unit": "cup",
                "preparation": "frozen",
            }],
        }],
    }

    normalize_extracted_ingredient_fields(
        recipe,
        source_text="1 cup fresh or frozen corn",
    )

    corn = recipe["ingredients"][0]
    assert corn["ingredient"] == "corn"
    assert corn["preparation"] == "fresh"
    assert len(corn["substitutions"]) == 1
    assert corn["substitutions"][0]["alternative_id"] == "source-frozen-corn"


def test_editor_display_repairs_an_already_saved_leading_or_form_choice(monkeypatch):
    monkeypatch.setattr(
        recipe_edit_service,
        "recipe_edit_ingredient_master_lookup",
        lambda *args, **kwargs: {},
    )

    rows = recipe_edit_service.normalize_edit_ingredients([{
        "original_text": "1 cup fresh or frozen corn",
        "ingredient": "OR frozen corn",
        "quantity": "1",
        "unit": "cup",
        "preparation": "fresh",
        "substitutions": [],
    }])

    assert len(rows) == 1
    assert rows[0]["ingredient"] == "corn"
    assert rows[0]["preparation"] == "fresh"
    assert len(rows[0]["substitutions"]) == 1
    assert rows[0]["substitutions"][0]["ingredient"] == "corn"
    assert rows[0]["substitutions"][0]["preparation"] == "frozen"


def test_editor_same_ingredient_alternative_inherits_parent_thumbnail(monkeypatch):
    monkeypatch.setattr(
        recipe_edit_service,
        "recipe_edit_ingredient_master_lookup",
        lambda *args, **kwargs: {},
    )
    image_url = "/static/generated/recipe_steps/corn.png"
    generated_at = "2026-07-30T01:23:45Z"
    prompt = "A small bowl of yellow corn kernels"

    rows = recipe_edit_service.normalize_edit_ingredients([{
        "ingredient": "corn",
        "ingredient_id": "18460",
        "normalized_name": "corn",
        "purchasable_item": "corn",
        "ingredient_image_url": image_url,
        "ingredient_image_generated_at": generated_at,
        "ingredient_image_prompt": prompt,
        "substitutions": [
            {
                "alternative_id": "frozen-corn",
                "ingredient": "corn",
                "preparation": "frozen",
                "purchasable_item": "corn",
            },
            {
                "alternative_id": "frozen-peas",
                "ingredient": "peas",
                "preparation": "frozen",
                "purchasable_item": "peas",
            },
        ],
    }])

    frozen_corn, frozen_peas = rows[0]["substitutions"]
    assert frozen_corn["ingredient_id"] == "18460"
    assert frozen_corn["ingredient_image_url"] == image_url
    assert frozen_corn["ingredient_image_generated_at"] == generated_at
    assert frozen_corn["ingredient_image_prompt"] == prompt
    assert frozen_peas["ingredient_image_url"] == ""
    assert frozen_peas.get("ingredient_id", "") == ""
    assert frozen_peas["ingredient_image_generated_at"] == ""
    assert frozen_peas["ingredient_image_prompt"] == ""


def test_forbidden_values_are_relocated_and_unknown_units_are_preserved_for_review(caplog):
    size = normalize_ingredient_unit_fields({"quantity": "1", "unit": "large", "ingredient": "onion"})
    assert size["unit"] == "piece"
    assert size["size"] == "large"

    prep = normalize_ingredient_unit_fields({"quantity": "1", "unit": "diced", "ingredient": "onion"})
    assert prep["unit"] == ""
    assert prep["preparation"] == "diced"

    ingredient = normalize_ingredient_unit_fields({"quantity": "1", "unit": "onion", "ingredient": ""})
    assert ingredient["ingredient"] == "onion"
    assert ingredient["unit"] == "piece"

    unknown = normalize_ingredient_unit_fields({"quantity": "1", "unit": "heaping", "ingredient": "sugar"})
    assert unknown["unit"] == "heaping"
    assert unknown["unit_id"] == ""
    assert unknown["unit_raw"] == "heaping"
    assert unknown["unit_review_required"] is True
    assert unknown["unit_review_value"] == "heaping"
    assert "requires review" in caplog.text

    previously_normalized = normalize_ingredient_unit_fields({
        "quantity": "1",
        "unit": "",
        "unit_raw": "link",
        "unit_review_required": True,
        "unit_review_value": "link",
        "ingredient": "chorizo",
    })
    assert previously_normalized["unit"] == "link"
    assert previously_normalized["unit_id"] == "count_link"
    assert previously_normalized["unit_review_required"] is False
    assert previously_normalized["unit_review_value"] == ""

    cleared = normalize_ingredient_unit_fields({
        "quantity": "1",
        "unit": "",
        "unit_raw": "tbsp",
        "unit_review_required": "false",
        "ingredient": "sugar",
    })
    assert cleared["unit"] == ""


def test_unit_name_misplaced_as_ingredient_is_repaired_from_source_text():
    row = normalize_ingredient_unit_fields({
        "quantity": "1/2",
        "unit": "",
        "ingredient": "teaspoon",
        "normalized_name": "teaspoon",
        "original_text": "salt",
        "purchasable_item": "teaspoon",
        "purchase_group": "teaspoon",
    })

    assert row["ingredient"] == "salt"
    assert row["normalized_name"] == "salt"
    assert row["unit"] == "teaspoon"
    assert row["unit_id"] == "volume_teaspoon"
    assert row["unit_raw"] == "teaspoon"
    assert row["purchasable_item"] == "salt"
    assert row["purchase_group"] == "salt"


def test_legitimate_unit_ingredient_source_is_not_rewritten():
    assert misplaced_unit_ingredient_details("teaspoon", "1 teaspoon") is None
    assert misplaced_unit_ingredient_details("teaspoon", "1 teaspoon, salt") is None
    row = normalize_ingredient_unit_fields({
        "quantity": "1",
        "ingredient": "teaspoon",
        "original_text": "teaspoon",
    })
    assert row["ingredient"] == "teaspoon"
    assert row["unit"] == ""


def test_explicit_custom_unit_is_preserved_without_weakening_unknown_unit_review():
    custom = normalize_ingredient_unit_fields({
        "ingredient": "protein powder",
        "quantity": "1",
        "unit": "scoop",
        "unit_custom": True,
    })
    assert custom["unit"] == "scoop"
    assert custom["unit_id"] == ""
    assert custom["unit_custom"] is True
    assert custom["unit_review_required"] is False
    assert custom["unit_review_value"] == ""

    unknown = normalize_ingredient_unit_fields({
        "ingredient": "protein powder",
        "quantity": "1",
        "unit": "scoop",
    }, log_unrecognized=False)
    assert unknown["unit"] == "scoop"
    assert unknown["unit_id"] == ""
    assert unknown["unit_custom"] is False
    assert unknown["unit_review_required"] is True
    assert unknown["unit_review_value"] == "scoop"


def test_shared_post_extraction_normalizer_covers_aliases_and_review_flags():
    recipe = {
        "ingredients": [
            {"original_text": "2 tbsp sugar", "ingredient": "sugar", "quantity": "2", "unit": "tbsp"},
            {"original_text": "1 heaping scoop protein powder", "ingredient": "protein powder", "quantity": "1", "unit": "scoop"},
        ]
    }
    normalize_extracted_ingredient_fields(recipe, source_text="2 tbsp sugar\n1 heaping scoop protein powder")
    assert recipe["ingredients"][0]["unit"] == "tablespoon"
    assert recipe["ingredients"][0]["unit_id"] == "volume_tablespoon"
    assert recipe["ingredients"][1]["unit"] == "scoop"
    assert recipe["ingredients"][1]["unit_id"] == ""
    assert recipe["ingredients"][1]["unit_review_required"] is True


def test_editor_load_recovers_legacy_reviewed_unit_without_mutating_master_data(monkeypatch):
    monkeypatch.setattr(recipe_edit_service, "recipe_edit_ingredient_master_lookup", lambda *args, **kwargs: {})
    rows = recipe_edit_service.normalize_edit_ingredients([{
        "ingredient": "Peruvian chorizo",
        "quantity": "1",
        "unit": "",
        "unit_raw": "link",
        "unit_review_required": True,
        "unit_review_value": "link",
    }])

    assert rows[0]["quantity"] == "1"
    assert rows[0]["unit"] == "link"
    assert rows[0]["unit_id"] == "count_link"
    assert rows[0]["unit_review_required"] is False
    assert rows[0]["unit_review_value"] == ""


def test_units_are_pluralized_only_for_display():
    assert display_unit("cup", "1") == "cup"
    assert display_unit("cup", "2") == "cups"
    assert display_unit("leaf", "2") == "leaves"
    assert display_unit("link", "2") == "links"
    assert display_unit("dash", "2") == "dashes"
    assert display_unit("to taste", "") == "to taste"


def _create_legacy_master_schema(connection):
    connection.executescript(
        """
        CREATE TABLE ingredients (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            name TEXT NOT NULL,
            normalized_name TEXT NOT NULL,
            store_section TEXT NOT NULL DEFAULT 'MISC',
            image_url TEXT NOT NULL DEFAULT '',
            image_path TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(user_id, normalized_name)
        );
        CREATE TABLE equipment (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            name TEXT NOT NULL,
            normalized_name TEXT NOT NULL,
            equipment_section TEXT NOT NULL DEFAULT 'MISC',
            image_url TEXT NOT NULL DEFAULT '',
            image_path TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(user_id, normalized_name)
        );
        CREATE TABLE recipe_ingredients (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            recipe_id TEXT NOT NULL,
            ingredient_id INTEGER NOT NULL,
            quantity TEXT NOT NULL DEFAULT '',
            unit TEXT NOT NULL DEFAULT '',
            buy_as TEXT NOT NULL DEFAULT '',
            store_section TEXT NOT NULL DEFAULT '',
            original_recipe_text TEXT NOT NULL DEFAULT '',
            optional INTEGER NOT NULL DEFAULT 0,
            sort_order INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE recipe_equipment (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            recipe_id TEXT NOT NULL,
            equipment_id INTEGER NOT NULL,
            original_recipe_text TEXT NOT NULL DEFAULT '',
            optional INTEGER NOT NULL DEFAULT 0,
            sort_order INTEGER NOT NULL DEFAULT 0
        );
        INSERT INTO ingredients (
            id, user_id, name, normalized_name, created_at, updated_at
        ) VALUES (1, 'user-a', 'Sugar', 'sugar', 'now', 'now');
        INSERT INTO recipe_ingredients (
            user_id, recipe_id, ingredient_id, quantity, unit, original_recipe_text
        ) VALUES ('user-a', 'recipe-a', 1, '2', 'tbsp', '2 tbsp sugar');
        """
    )


def test_master_schema_seeds_registry_and_migrates_legacy_rows_with_report():
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    _create_legacy_master_schema(connection)

    master_data.ensure_recipe_master_schema(connection)

    assert connection.execute("SELECT COUNT(*) FROM canonical_units").fetchone()[0] == len(CANONICAL_UNITS)
    recipe_ingredient_columns = {
        row[1] for row in connection.execute("PRAGMA table_info(recipe_ingredients)").fetchall()
    }
    assert "unit_custom" in recipe_ingredient_columns
    assert connection.execute("SELECT COUNT(*) FROM unit_aliases WHERE alias = 'tbsp'").fetchone()[0] == 1
    row = connection.execute(
        "SELECT unit, unit_id, unit_raw, unit_review_required FROM recipe_ingredients"
    ).fetchone()
    assert dict(row) == {
        "unit": "tablespoon",
        "unit_id": "volume_tablespoon",
        "unit_raw": "tbsp",
        "unit_review_required": 0,
    }
    report = json.loads(connection.execute(
        "SELECT report_json FROM unit_normalization_reports WHERE migration_name = ?",
        (master_data.UNIT_NORMALIZATION_MIGRATION_NAME,),
    ).fetchone()[0])
    assert report["rows_scanned"] == 1
    assert report["aliases_replaced"] == 1


def test_saved_json_backfill_preserves_quantities_and_records_review(tmp_path):
    data_root = tmp_path / "data"
    output_root = data_root / "output"
    output_root.mkdir(parents=True)
    payload = {
        "recipe": {
            "ingredients": [
                {"quantity": "2", "unit": "oz", "ingredient": "cheese"},
                {"quantity": "1", "unit": "scoop", "ingredient": "protein powder"},
            ]
        }
    }
    path = data_root / "recipe_ingredients.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    summary = master_data.normalize_saved_recipe_units(data_root)
    updated = json.loads(path.read_text(encoding="utf-8"))["recipe"]["ingredients"]
    assert summary["files_updated"] == 1
    assert updated[0]["quantity"] == "2"
    assert updated[0]["unit"] == "ounce"
    assert updated[1]["unit"] == "scoop"
    assert updated[1]["unit_id"] == ""
    assert updated[1]["unit_raw"] == "scoop"
    assert updated[1]["unit_review_required"] is True


def test_saved_json_targeted_repair_fixes_only_misplaced_unit_ingredients(tmp_path):
    data_root = tmp_path / "data"
    output_root = data_root / "output"
    output_root.mkdir(parents=True)
    recipe_url = "https://example.com/fried-rice"
    details = [
        {
            "original_text": "soy sauce",
            "normalized_name": "teaspoon",
            "quantity": "1",
            "unit": "",
        },
        {
            "original_text": "rice",
            "normalized_name": "rice",
            "quantity": "2",
            "unit": "cup",
        },
    ]
    (data_root / "recipe_ingredients.json").write_text(json.dumps({
        recipe_url: {
            "url": recipe_url,
            "ingredients": ["teaspoon", "rice"],
            "ingredient_details": details,
        }
    }), encoding="utf-8")
    (output_root / "fried-rice.json").write_text(json.dumps({
        "source_url": recipe_url,
        "ingredients": [{
            "original_text": "soy sauce",
            "ingredient": "teaspoon",
            "quantity": "1",
            "unit": "",
        }],
    }), encoding="utf-8")

    summary = master_data.repair_saved_misplaced_unit_ingredients(data_root)

    assert summary == {"files_updated": 2, "records_updated": 2, "rows_repaired": 2}
    saved = json.loads((data_root / "recipe_ingredients.json").read_text(encoding="utf-8"))[recipe_url]
    assert saved["ingredients"] == ["soy sauce", "rice"]
    assert saved["ingredient_details"][0]["normalized_name"] == "soy sauce"
    assert saved["ingredient_details"][0]["unit"] == "teaspoon"
    assert saved["scaled_ingredients"]["soy sauce"]["display"] == "1 teaspoon"
    output = json.loads((output_root / "fried-rice.json").read_text(encoding="utf-8"))
    assert output["ingredients"][0]["ingredient"] == "soy sauce"
    assert output["ingredients"][0]["unit"] == "teaspoon"


def test_editor_uses_registry_backed_combobox_and_separate_metadata_fields():
    app_js = Path("PushShoppingList/static/js/app.js").read_text(encoding="utf-8")
    app_css = Path("PushShoppingList/static/css/app.css").read_text(encoding="utf-8")
    template = Path("PushShoppingList/templates/sections/current_recipe_url_log.html").read_text(encoding="utf-8")

    assert 'id="ingredientUnitConfig"' in template
    assert 'role", "combobox"' in app_js
    assert 'aria-autocomplete", "list"' in app_js
    assert 'aria-haspopup", "listbox"' in app_js
    assert 'list="recipeIngredientUnitOptions"' in app_js
    assert "function ensureRecipeIngredientUnitMenu()" in app_js
    assert "function openRecipeIngredientUnitPicker(input, options = {})" in app_js
    assert 'menu.id = "recipeIngredientUnitMenu";' in app_js
    assert 'menu.setAttribute("role", "listbox");' in app_js
    assert 'role="option"' in app_js
    assert "function chooseRecipeIngredientUnit(button)" in app_js
    assert "function handleRecipeIngredientUnitKeydown(event, input)" in app_js
    assert 'RECIPE_INGREDIENT_CUSTOM_UNITS_KEY = "recipeIngredientCustomUnits"' in app_js
    assert "function addRecipeIngredientCustomUnit(button)" in app_js
    assert "function storeRecipeIngredientCustomUnitNames(values)" in app_js
    assert "function replaceRecipeIngredientCustomUnitName(previousValue, nextValue)" in app_js
    assert "function editRecipeIngredientCustomUnit(button)" in app_js
    assert "function deleteRecipeIngredientCustomUnit(button)" in app_js
    assert "const signature = sourceText;" in app_js
    assert 'payload = JSON.parse(sourceText || "{}") || payload;' in app_js
    assert "const units = Array.isArray(payload.units) ? payload.units : [];" in app_js
    assert "const categories = Array.isArray(payload.categories) ? payload.categories : [];" in app_js
    registry_function = app_js[
        app_js.index("function recipeIngredientUnitRegistry()") :
        app_js.index("function recipeIngredientUnitKey")
    ]
    assert "customUnits" not in registry_function
    assert "categories," in registry_function
    assert 'fetch("/api/master-data/units"' in app_js
    assert "function refreshRecipeIngredientUnitRegistry()" in app_js
    assert "if (savedAsCustom && selectedValue)" in app_js
    assert "saveRecipeIngredientCustomUnitName(selectedValue);" in app_js
    assert 'data-unit-action="add-custom"' in app_js
    assert 'data-unit-action="edit-custom"' not in app_js
    assert 'data-unit-action="delete-custom"' not in app_js
    assert 'class="recipe-edit-unit-menu-list" data-unit-menu-list' in app_js
    assert 'class="recipe-edit-menu-group recipe-edit-unit-category"' in app_js
    assert 'role="group"' in app_js
    assert 'class="recipe-edit-menu-group-label recipe-edit-unit-category-label"' in app_js
    assert '" recipe-edit-unit-no-unit-option"' in app_js
    assert '{ id: "", name: "", custom: false }' in app_js
    assert 'class="recipe-edit-unit-menu-footer"' in app_js
    assert 'window.open(masterDataViewerUrl("/admin/master-data/units")' in app_js
    assert "Add custom unit…" in app_js
    assert "Manage Units…" in app_js
    assert 'masterDataViewerUrl("/admin/master-data/units")' in app_js
    assert 'aria-label="Manage Units in a new tab"' in app_js
    assert "recipe-edit-unit-manage-option" in app_js
    assert 'input.setAttribute("aria-controls", "recipeIngredientUnitMenu")' in app_js
    assert 'input.setAttribute("aria-expanded", "false")' in app_js
    assert 'input.removeAttribute("list")' in app_js
    assert 'input.addEventListener("click", () => {' in app_js
    assert 'const wasOpen = Boolean(menu && !menu.hidden && menu.recipeEditAnchorButton === input);' in app_js
    assert 'openRecipeIngredientUnitPicker(input, { showAll: true });' in app_js
    assert 'if (!wasOpen && typeof input.select === "function") {' in app_js
    assert 'input.select();' in app_js
    assert 'input.addEventListener("keydown", event => handleRecipeIngredientUnitKeydown(event, input))' in app_js
    assert 'typeof input.showPicker !== "function"' not in app_js
    assert ".recipe-edit-row-menu.recipe-edit-unit-menu" in app_css
    assert ".recipe-edit-unit-option {\n    display: flex;\n    align-items: center;" in app_css
    assert ".recipe-edit-unit-option.is-selected" in app_css
    assert ".recipe-edit-unit-option.is-active" in app_css
    assert ".recipe-edit-unit-add-option" in app_css
    assert ".recipe-edit-unit-menu-list" in app_css
    assert ".recipe-edit-unit-category" in app_css
    assert ".recipe-edit-unit-category-label" in app_css
    assert "pointer-events: none;" in app_css
    assert ".recipe-edit-unit-menu-footer" in app_css
    assert ".recipe-edit-unit-manage-option" in app_css
    assert ".recipe-edit-unit-custom-row" in app_css
    assert ".recipe-edit-unit-edit-button" in app_css
    assert ".recipe-edit-unit-delete-button" in app_css
    assert ".recipe-edit-unit-menu-list {\n    flex: 1 1 auto;" in app_css
    assert 'data-field="unit_id"' in app_js
    assert 'data-field="unit_raw"' in app_js
    assert 'data-field="unit_custom"' in app_js
    assert 'data-field="size"' in app_js
    assert 'data-field="preparation"' in app_js
    assert 'data-field="notes"' in app_js
    assert "const savedForReview = Boolean(" in app_js
    assert 'item.unit = String(unitInput.value || "").trim();' in app_js


def test_static_unit_registry_exposes_fixed_category_headers():
    payload = _static_unit_registry_payload()
    assert payload["categories"] == [
        {"key": key, "label": label}
        for key, label in UNIT_REGISTRY_CATEGORIES
    ]
    assert [category["label"] for category in payload["categories"]] == [
        "Volume",
        "Weight",
        "Count & Package",
        "Small Amounts & Optional",
    ]


@pytest.mark.parametrize("name,quantity", [
    ("onion", "1"), ("tomatoes", "2"), ("egg", "3"), ("lemon", "½"), ("red onion", "1/2")
])
def test_import_uses_each_only_for_clear_counts(name, quantity):
    item = dict(ingredient=name, quantity=quantity, unit="", preparation="chopped",
                original_text=f"{quantity} {name}, chopped")
    recipe = {"ingredients": [item]}
    normalize_extracted_ingredient_fields(recipe)
    assert item["unit"] == item["base_unit"] == "each"
    assert item["unit_id"] == "count_each" and not item["unit_review_required"]
    assert item["quantity"] == ("1/2" if quantity == "½" else quantity)
    assert item["preparation"] == "chopped"
    normalize_extracted_ingredient_fields(recipe)
    assert item["unit"] == "each" and display_unit(item["unit"], quantity) == ""


def test_count_import_protects_ambiguous_units_and_deliberately_blank_editor_values():
    items = [dict(ingredient=n, quantity="1") for n in ("flour", "oil", "salt", "milk", "garlic", "onion powder")]
    items.extend([dict(ingredient="onion", quantity=""), dict(ingredient="lemon", quantity="1-2"),
                  dict(ingredient="onion", quantity="1", unit="cup"),
                  dict(ingredient="garlic", quantity="2", unit="cloves"),
                  dict(ingredient="tomatoes", quantity="1", original_text="1 cup tomatoes"),
                  dict(ingredient="tomatoes", quantity="1", unit="cup tablespoon"),
                  dict(ingredient="tomatoes", quantity="1", unit="to taste")])
    normalize_extracted_ingredient_fields(dict(ingredients=items))
    assert not any(item.get("unit") == "each" for item in items)
    assert items[8]["unit"] == "cup" and items[9]["unit"] == "clove"
    item = dict(ingredient="onion", quantity="1", unit="")
    normalize_extracted_ingredient_fields(dict(ingredients=[item]), preserve_blank_units=True)
    assert not item["unit"]


def test_count_units_follow_bundle_components_and_leave_summary_alone():
    from PushShoppingList.services.ingredient_count_service import normalize_import_counts
    from PushShoppingList.services.recipe_ingredient_totals import combined_ingredients
    parent = dict(ingredient="onion", quantity="1", substitutions=[
        dict(option_type="original", alternative_id="mix", components=[
            dict(ingredient="onion", quantity="2"), dict(ingredient="garlic", quantity="1", unit="clove")]),
        dict(alternative_id="other", ingredient="egg", quantity="1")
    ])
    normalize_import_counts(dict(ingredients=[parent]))
    assert not parent.get("unit")
    components = parent["substitutions"][0]["components"]
    assert [p["unit"] for p in components] == ["each", "clove"]
    assert parent["substitutions"][1]["unit"] == "each"
    total, = combined_ingredients([components[0], dict(ingredient="onion", quantity="1", unit="each")])
    assert (total["quantity"], total["unit"], total["ingredient"]) == ("3", "", "onions")
    red, unknown = combined_ingredients([dict(ingredient="red onion", quantity="2", unit="each"),
                                         dict(ingredient="red onion", quantity="1", unit="")])
    assert (red["quantity"], red["unit"], red["ingredient"]) == ("2", "", "red onions")
    assert unknown["quantity"] == "1"
