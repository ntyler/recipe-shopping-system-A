"""Behavioral contracts for the Choices projection of canonical editor rows."""

import json
from pathlib import Path
import shutil
import subprocess

import pytest
from bs4 import BeautifulSoup


ROOT = Path(__file__).resolve().parents[1]
CHOICES_JS = ROOT / "PushShoppingList/static/js/ingredient-choices.js"
APP_JS = ROOT / "PushShoppingList/static/js/app.js"


def app_function(name):
    source = APP_JS.read_text(encoding="utf-8")
    start = source.index(f"function {name}(")
    end = source.find("\nfunction ", start + 1)
    return source[start:end] if end >= 0 else source[start:]


def run_choices_javascript(script, app_functions=()):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required for the Ingredient Choices authoring contract")
    harness = CHOICES_JS.read_text(encoding="utf-8")
    harness += "\n" + "\n".join(app_function(name) for name in app_functions)
    harness += r"""
const written = [];
let dirtyUpdates = 0;
const document = {createElement: () => ({type: 'hidden', dataset: {}, value: ''})};
function makeRow(values, optionRows = []) {
    const row = {
        fields: {}, optionRows,
        appendChild(input) { this.fields[input.dataset.field] = input; },
        querySelector(selector) {
            if (selector === '[data-original-option-id]') return this.fields.original_option_id || null;
            const name = selector.match(/data-field="([^"]+)"/);
            return name ? this.fields[name[1]] || null : null;
        },
    };
    for (const [key, value] of Object.entries(values)) {
        row.fields[key] = {value: String(value ?? ''), type: 'text', dataset: {field: key}};
    }
    row.list = {innerHTML: ''};
    row.container = {
        querySelectorAll: () => optionRows,
        querySelector: () => row.list,
    };
    return row;
}
function recipeIngredientSubstitutionContainer(row) { return row.container; }
function recipeIngredientDirectField(row, field) { return row.fields[field] || null; }
function fieldValuesFromRow(row) {
    return Object.fromEntries(Object.entries(row.fields).map(([key, input]) => [key, input.value]));
}
function recipeIngredientMatchFlag(value) { return ['true', '1', 'yes'].includes(String(value).toLowerCase()); }
function nextRecipeIngredientAlternativeId() { throw new Error('Existing group IDs must remain stable'); }
function recipeIngredientRecipeViewAmount(value) { return [value.quantity, value.unit].filter(Boolean).join(' '); }
function recipeIngredientSubstitutionOptionRowHtml(component) { written.push(component); return '<row>'; }
function bindRecipeIngredientSubstitutionRows() {}
function updateRecipeIngredientSubstitutionState() {}
function updateRecipeIngredientSummary() {}
function updateRecipeIngredientRowIndexes() {}
function updateRecipeEditorDirtyState() { dirtyUpdates += 1; }
"""
    harness += "\n" + script
    result = subprocess.run(
        [node], input=harness, cwd=ROOT, capture_output=True, text=True,
        encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_ingredient_layouts_are_independent_user_preferences_and_do_not_edit_the_recipe():
    result = run_choices_javascript(r"""
const RECIPE_EDIT_INGREDIENT_DISPLAY_PREFERENCES_STORAGE_KEY = 'ingredient-display';
document.body = {dataset: {userId: 'user/a'}};
const storage = new Map();
const window = {localStorage: {
    getItem: key => storage.get(key),
    setItem: (key, value) => storage.set(key, value),
}};
const sections = ['standard', 'choices'];
const buttons = sections.flatMap(section => ['grid', 'list'].map(layout => ({
    dataset: {choiceAction: section + '-layout', layout},
    'aria-pressed': String(layout === 'grid'),
    closest() { return this; },
    setAttribute(name, value) { this[name] = value; },
})));
const load = () => sections.map(loadIngredientSectionLayout);
const initial = load();
const panel = {
    dataset: {standardLayout: initial[0], choicesLayout: initial[1]},
    querySelectorAll(selector) {
        return buttons.filter(button => selector === `[data-choice-action="${button.dataset.choiceAction}"]`);
    },
};
function select(index) {
    handleRecipeChoiceAction({target: buttons[index], currentTarget: panel});
    const pressed = buttons.filter(b => b['aria-pressed'] === 'true').map(b => b.dataset.layout);
    return [panel.dataset.standardLayout, panel.dataset.choicesLayout, ...pressed];
}
const standardList = select(1);
const legacyKey = storage.get('ingredient-display:user%2Fa:standard-layout');
const bothLists = select(3);
const choicesList = select(0);
document.body.dataset.userId = 'user/b';
const otherUser = load();
storage.set(ingredientSectionLayoutKey('choices'), 'invalid');
const invalid = load();
document.body.dataset.userId = 'user/a';
const restored = load();
const bothGrids = select(2);
const restoredGrid = load();
Object.defineProperty(window, 'localStorage', {get() { throw new Error('blocked'); }});
const fallback = load();
const localOnly = select(3);
process.stdout.write(JSON.stringify({
    initial, standardList, legacyKey, bothLists, choicesList, otherUser, invalid, restored,
    bothGrids, restoredGrid, fallback, localOnly, dirtyUpdates,
}));
""", app_functions=("recipeEditIngredientDisplayPreferencesStorageKey",))

    assert result["initial"] == result["otherUser"] == result["invalid"] == ["grid", "grid"]
    assert result["legacyKey"] == "list"
    assert result["standardList"] == ["list", "grid"] * 2
    assert result["bothLists"] == ["list"] * 4
    assert result["choicesList"] == result["localOnly"] == ["grid", "list"] * 2
    assert result["bothGrids"] == ["grid"] * 4
    assert result["restored"] == ["grid", "list"]
    assert result["restoredGrid"] == result["fallback"] == ["grid", "grid"]
    assert result["dirtyUpdates"] == 0


def test_standard_delete_confirms_the_named_ingredient_and_uses_its_canonical_row():
    result = run_choices_javascript(r"""
const group = makeRow({ingredient: 'potatoes'}, [
    makeRow({ingredient: 'potatoes', alternative_id: 'regular', option_type: 'original'}),
    makeRow({ingredient: 'sweet potatoes', alternative_id: 'sweet', option_type: 'recipe_choice'}),
]);
const onion = makeRow({ingredient: 'yellow onion'});
const rows = [group, onion, makeRow({ingredient: 'salt'})];
function recipeEditIngredientRows() { return rows; }
const button = {
    dataset: {choiceAction: 'standard-remove'},
    closest(selector) {
        if (selector === '[data-choice-action]') return this;
        if (selector === '[data-choice-row]') return {dataset: {choiceRow: '1'}};
        return null;
    },
};
const prompts = [];
let confirmed = false;
const window = {confirm(message) { prompts.push(message); return confirmed; }};
let focused = false;
document.getElementById = () => ({
    querySelectorAll: selector => selector.includes('standard-remove')
        ? [button] : [{focus() { focused = true; }}],
});
onion.closest = selector => selector.includes('.recipe-edit-ingredient-row') ? onion : null;
onion.classList = {contains: name => name === 'recipe-edit-ingredient-row'};
onion.remove = () => rows.splice(rows.indexOf(onion), 1);
function closeRecipeEditRowMenus() {}
function applyRecipeIngredientColumnView() {}
function updateRecipeEditContextPanels() {}
function state() { return {names: rows.map(row => fieldValuesFromRow(row).ingredient), dirtyUpdates, focused}; }
handleRecipeChoiceAction({target: button});
const canceled = state();
confirmed = true;
handleRecipeChoiceAction({target: button});
process.stdout.write(JSON.stringify({prompts, canceled, deleted: state()}));
""", app_functions=("recipeIngredientSubstitutionDomGroups", "recipeEditActionRowFromButton",
                    "recipeEditMovableRowSelector", "removeRecipeEditRow"))

    assert result["prompts"] == ["Are you sure you want to delete yellow onion?"] * 2
    assert result["canceled"] == {
        "names": ["potatoes", "yellow onion", "salt"], "dirtyUpdates": 0, "focused": False,
    }
    assert result["deleted"] == {
        "names": ["potatoes", "salt"], "dirtyUpdates": 1, "focused": True,
    }


def test_explicit_bundle_replaces_source_while_legacy_original_stays_separate():
    result = run_choices_javascript(r"""
const source = {
    ingredient: 'butter', quantity: '1/2', unit: 'cup', preparation: 'melted',
    source_text: '1/2 cup butter (melted)', original_option_id: 'original:butter',
};
const butterEgg = [
    makeRow({ingredient: 'unsalted butter', alternative_id: 'butter-egg', option_type: 'original'}),
    makeRow({ingredient: 'egg', alternative_id: 'butter-egg', option_type: 'original'}),
    makeRow({ingredient: 'butter', alternative_id: 'butter-only', option_type: 'recipe_choice'}),
];
const explicit = makeRow(source, butterEgg);
const legacy = makeRow(source, [
    makeRow({ingredient: 'margarine', alternative_id: 'margarine', option_type: 'substitution'}),
]);
function snapshot(row) {
    return recipeChoiceGroups(row).map(group => ({id: group.id, values: group.values}));
}
process.stdout.write(JSON.stringify({explicit: snapshot(explicit), legacy: snapshot(legacy), label: recipeChoiceLabel(explicit)}));
""", app_functions=("recipeIngredientSubstitutionDomGroups",))

    assert [group["id"] for group in result["explicit"]] == ["butter-egg", "butter-only"]
    assert [item["ingredient"] for item in result["explicit"][0]["values"]] == ["unsalted butter", "egg"]
    assert all("quantity" not in item for group in result["explicit"] for item in group["values"])
    assert result["label"] == "1/2 cup butter (melted)"
    assert [group["id"] for group in result["legacy"]] == ["original:butter", "margarine"]
    assert result["legacy"][0]["values"][0]["quantity"] == "1/2"
    assert "quantity" not in result["legacy"][1]["values"][0]


def test_default_display_does_not_invent_a_selection_for_unresolved_legacy_groups():
    result = run_choices_javascript(r"""
const groups = [
    {id: 'butter-egg', values: [{ingredient: 'unsalted butter'}, {ingredient: 'egg'}]},
    {id: 'butter-only', values: [{ingredient: 'butter'}]},
];
const missing = recipeChoiceDefault(makeRow({}), groups);
const stale = recipeChoiceDefault(makeRow({default_option_id: 'removed-option'}), groups);
const explicit = recipeChoiceDefault(makeRow({default_option_id: 'butter-only'}), groups);
groups[0].values[0].preferred = true;
const legacyFlag = recipeChoiceDefault(makeRow({}), groups);
const explicitOverridesLegacyFlag = recipeChoiceDefault(makeRow({default_option_id: 'butter-only'}), groups);
process.stdout.write(JSON.stringify({missing, stale, explicit, legacyFlag, explicitOverridesLegacyFlag}));
""")

    assert result == {
        "missing": "", "stale": "", "explicit": "butter-only",
        "legacyFlag": "butter-egg", "explicitOverridesLegacyFlag": "butter-only",
    }


def test_option_reordering_preserves_amounts_notes_and_exactly_one_default():
    result = run_choices_javascript(r"""
const source = makeRow({
    ingredient: 'butter', quantity: '1/2', unit: 'cup', preparation: 'melted',
    source_text: '1/2 cup butter (melted)', default_option_id: 'bundle',
});
const groups = [
    {id: 'single', values: [{ingredient: 'butter', quantity: '1/2', unit: 'cup', notes: 'salted is fine'}]},
    {id: 'bundle', values: [
        {ingredient: 'egg', quantity: '', unit: '', preparation: 'beaten', notes: 'room temperature'},
        {ingredient: 'unsalted butter', quantity: '1/4', unit: 'cup'},
    ]},
];
const before = JSON.stringify(groups);
writeRecipeChoiceGroups(source, groups, 'bundle');
process.stdout.write(JSON.stringify({written, source: fieldValuesFromRow(source), unchanged: before === JSON.stringify(groups), dirtyUpdates}));
""")

    rows = result["written"]
    assert [item["ingredient"] for item in rows] == ["butter", "egg", "unsalted butter"]
    assert [item["quantity"] for item in rows] == ["1/2", "", "1/4"]
    assert rows[1]["unit"] == ""
    assert rows[1]["preparation"] == "beaten"
    assert rows[1]["notes"] == "room temperature"
    assert [item["alternative_order"] for item in rows] == [0, 1, 1]
    assert [item["alternative_component_order"] for item in rows] == [0, 0, 1]
    assert {item["alternative_id"] for item in rows if item["is_default"]} == {"bundle"}
    assert [item["option_type"] for item in rows] == ["original", "recipe_choice", "recipe_choice"]
    assert result["source"]["source_text"] == "1/2 cup butter (melted)"
    assert result["source"]["quantity"] == "1/2"
    assert result["source"]["default_option_id"] == "bundle"
    assert result["unchanged"] is True
    assert result["dirtyUpdates"] == 1


def test_opening_choice_editor_does_not_rewrite_originals_or_select_a_default():
    result = run_choices_javascript(r"""
const row = makeRow({ingredient: 'butter', ingredient_image_url: '/butter.png'});
const alternative = makeRow({ingredient: 'oil'});
recipeChoiceContext = () => ({
    row, groups: [
        {id: 'original', rows: [row], values: [fieldValuesFromRow(row)]},
        {id: 'oil', rows: [alternative], values: [fieldValuesFromRow(alternative)]},
    ],
});
const button = {dataset: {choiceAction: 'group-edit'}, closest() { return this; }};
document.getElementById = () => null;
handleRecipeChoiceAction({target: button});
process.stdout.write(JSON.stringify({editing: row.recipeChoicesEditing, written, row: fieldValuesFromRow(row)}));
""")
    assert result == {
        "editing": True, "written": [],
        "row": {"ingredient": "butter", "ingredient_image_url": "/butter.png"},
    }


def test_choice_editor_uses_each_components_view_thumbnail_and_falls_back_for_new_rows():
    result = run_choices_javascript(r"""
function escapeAttribute(value) { return String(value); }
function escapeHtml(value) { return String(value); }
function recipeIngredientViewAmount() { return ''; }
function recipeIngredientReadingType() { return ''; }
const values = [
    {ingredient: 'unsalted butter', ingredient_image_url: '/static/generated/butter.png'},
    {ingredient: 'egg', quantity: '4', ingredient_image_url: '/static/generated/egg.png'},
    {ingredient: ''},
];
const render = editing => values.map((value, index) =>
    recipeChoiceIngredient(value, editing, index, values.length)).join('');
process.stdout.write(JSON.stringify({view: render(false), edit: render(true)}));
""", app_functions=("recipeIngredientImageCandidateUrl", "recipeIngredientImageUrl",
                    "recipeImageVariantUrl", "recipeEditSvgIcon", "recipeIngredientMeaningfulBuyAs"))

    view = BeautifulSoup(result["view"], "html.parser")
    choices = view.select(".recipe-choice-details")
    assert "Quantity needed before shopping" in choices[0].get_text()
    assert "Quantity needed before shopping" not in choices[1].get_text()
    edit = BeautifulSoup(result["edit"], "html.parser")
    rows = edit.select("[data-choice-component]")
    assert len(rows) == 3
    assert [row.select_one('[data-choice-field="ingredient"]')["value"] for row in rows] == [
        "unsalted butter", "egg", "",
    ]
    images = [row.select_one(".recipe-choice-image img")["src"] for row in rows[:2]]
    assert images == [img["src"] for img in view.select("img")] == [
        "/static/generated/butter__thumb.webp", "/static/generated/egg__thumb.webp",
    ]
    assert not rows[2].select_one("img")
    assert rows[2].select_one(".recipe-choice-image svg")


def test_renaming_only_clears_the_edited_components_thumbnail_and_image_metadata():
    result = run_choices_javascript(r"""
const butter = makeRow({ingredient: 'butter', ingredient_image_url: '/butter.png'});
const egg = makeRow({ingredient: 'egg', ingredient_image_url: '/egg.png',
    ingredient_image_prompt: 'egg', ingredient_image_generated_at: '2026-01-01'});
recipeChoiceContext = () => ({
    row: makeRow({}), groups: [{rows: [butter, egg]}], optionIndex: 0, componentIndex: 1,
});
let removed = 0;
const input = {
    dataset: {choiceField: 'notes'}, value: 'whisked', hasAttribute: () => false,
    closest: () => ({querySelector: () => ({remove() { removed++; }})}),
};
handleRecipeChoiceInput({target: input});
const before = [removed, egg.fields.ingredient_image_url.value];
input.dataset.choiceField = 'ingredient';
input.value = 'milk';
handleRecipeChoiceInput({target: input});
process.stdout.write(JSON.stringify({
    before, removed, first: fieldValuesFromRow(butter), second: fieldValuesFromRow(egg),
}));
""")
    assert result["before"] == [0, "/egg.png"]
    assert result["removed"] == 1
    assert result["first"]["ingredient_image_url"] == "/butter.png"
    assert result["second"]["ingredient"] == "milk"
    for key in ("ingredient_image_url", "ingredient_image_prompt", "ingredient_image_generated_at"):
        assert result["second"][key] == ""


def test_component_amount_edits_at_scale_two_save_base_values_and_allow_clearing():
    result = run_choices_javascript(r"""
const component = makeRow({ingredient: 'egg', quantity: '', base_quantity: '', unit: '', base_unit: '', preparation: '', notes: ''});
const source = makeRow({ingredient: 'butter', quantity: '1/2', unit: 'cup'});
recipeChoiceContext = () => ({row: source, groups: [{rows: [component]}], optionIndex: 0, componentIndex: 0});
function currentRecipeEditScaleMultiplier() { return 2; }
function recipeIngredientUnitRecord(value) { return value === 'each' ? {id:'count_each'} : null; }
function scaleQuantityForDisplay(value, multiplier) { return value ? String(Number(value) * multiplier) : ''; }
function edit(field, value) {
    handleRecipeChoiceInput({target: {dataset: {choiceField: field}, value, hasAttribute: () => false}});
}
edit('quantity', '3');
edit('unit', 'each');
edit('preparation', 'beaten');
edit('notes', 'room temperature');
const materialized = fieldValuesFromRow(component);
const saved = canonicalRecipeIngredientAmountForSave({...materialized});
edit('quantity', '');
edit('unit', '');
const cleared = canonicalRecipeIngredientAmountForSave(fieldValuesFromRow(component));
process.stdout.write(JSON.stringify({materialized, saved, cleared, source: fieldValuesFromRow(source)}));
""", app_functions=("applyRecipeScaleToIngredientRow", "canonicalRecipeIngredientAmountForSave"))

    assert result["materialized"]["quantity"] == "6"
    assert result["saved"]["quantity"] == "3"
    assert result["saved"]["base_quantity"] == "3"
    assert result["saved"]["unit_id"] == "count_each"
    assert result["cleared"]["unit_id"] == ""
    assert result["saved"]["preparation"] == "beaten"
    assert result["saved"]["notes"] == "room temperature"
    assert result["cleared"]["quantity"] == ""
    assert result["cleared"]["recipe_qty"] == ""
    assert result["cleared"]["unit"] == ""
    assert result["source"]["quantity"] == "1/2"


def test_preparation_edits_round_trip_through_actual_canonical_row_markup():
    # Preparation edits must reach the same canonical control the save
    # serializer reads, without a stale duplicate overriding the new value.
    harness = r"""
function escapeAttribute(value) { return String(value ?? ''); }
function escapeHtml(value) { return String(value ?? ''); }
function recipeIngredientSubstitutionAlternativeId(value) { return value.alternative_id; }
function recipeIngredientImageUrl() { return ''; }
function recipeImageVariantUrl() { return ''; }
function recipeImageVariantSrcSet() { return ''; }
function recipeIngredientSubstitutionMatchQuality() { return {label: '', className: ''}; }
function recipeIngredientMatchSnapshot() { return {}; }
function recipeIngredientSubstitutionRatio() { return ''; }
function recipeIngredientTypeValue() { return 'standard'; }
function ensureRecipeIngredientUnitOption() {}
function recipeEditSvgIcon() { return ''; }
function recipeIngredientBadgesHtml() { return ''; }
function recipeStoreSectionOptions() { return ''; }
function recipeIngredientTypeOptions() { return ''; }
function recipeIngredientInferredValue() { return 'false'; }
function canonicalizeRecipeIngredientUnitControl() { return true; }
"""
    harness += app_function("recipeIngredientComposition")
    harness += app_function("recipeIngredientSubstitutionOptionRowHtml")
    harness += app_function("fieldValuesFromRow")
    harness += r"""
const html = recipeIngredientSubstitutionOptionRowHtml({
    ingredient: 'egg', alternative_id: 'butter-egg', preparation: 'whole', notes: 'room temperature',
});
const controls = [...html.matchAll(/<input\b([^>]+)>/g)].flatMap(match => {
    const field = match[1].match(/data-field="([^"]+)"/);
    if (!field) return [];
    return [{
        dataset: {field: field[1]}, value: match[1].match(/value="([^"]*)"/)?.[1] || '',
        type: match[1].match(/type="([^"]*)"/)?.[1] || 'text',
    }];
});
const row = {querySelectorAll: () => controls};
controls.forEach(input => { input.closest = () => row; });
recipeIngredientDirectField = (_row, field) => controls.find(input => input.dataset.field === field);
recipeChoiceSetField(row, 'preparation', 'beaten');
recipeChoiceSetField(row, 'notes', 'whisk until smooth');
process.stdout.write(JSON.stringify(fieldValuesFromRow(row)));
"""
    result = run_choices_javascript(harness)

    assert result["preparation"] == "beaten"
    assert result["notes"] == "whisk until smooth"


def test_reopening_explicit_empty_preparation_does_not_copy_notes():
    result = run_choices_javascript(r"""
const rows = recipeIngredientSubstitutionRows({substitutions: [
    {ingredient: 'egg', alternative_id: 'bundle', preparation: '', notes: 'room temperature'},
    {ingredient: 'butter', alternative_id: 'other', preparation: 'melted', notes: ''},
]});
process.stdout.write(JSON.stringify(rows));
""", app_functions=("recipeIngredientSubstitutionRows", "recipeIngredientSubstitutionAlternativeId", "recipeIngredientSubstitutionGroupId"))

    assert result[0]["preparation"] == ""
    assert result[0]["notes"] == "room temperature"
    assert result[1]["preparation"] == "melted"
    assert result[1]["notes"] == ""


def test_scale_changes_refresh_choices_after_standard_and_bundle_amounts_update():
    result = run_choices_javascript(r"""
const standard = makeRow({ingredient: 'flour', quantity: '3', base_quantity: '3', unit: 'cup', base_unit: 'cup'});
const butter = makeRow({ingredient: 'unsalted butter', quantity: '0.25', base_quantity: '0.25', unit: 'cup', base_unit: 'cup'});
const egg = makeRow({ingredient: 'egg', quantity: '', base_quantity: '', unit: '', base_unit: ''});
const source = makeRow({ingredient: 'butter', quantity: '0.5', base_quantity: '0.5', unit: 'cup', base_unit: 'cup', source_text: '1/2 cup butter (melted)'}, [butter, egg]);
const rows = [standard, source];
rows.forEach(row => { row.querySelectorAll = () => row.optionRows; });
const scaleInput = {dataset: {}};
const legacyInput = {value: '1'};
document.getElementById = () => legacyInput;
function recipeEditIngredientRows() { return rows; }
function formatRecipeScaleInputValue(value) { return String(value); }
function scaleQuantityForDisplay(value, multiplier) { return value ? String(Number(value) * multiplier) : ''; }
const renders = [];
renderRecipeIngredientChoicesView = () => {
    renders.push({
        amounts: [standard, source, butter, egg].map(row => row.fields.quantity.value),
        multiplier: scaleInput.dataset.activeMultiplier,
        legacyMultiplier: legacyInput.value,
        sourceLabel: source.fields.source_text.value,
    });
};
applyRecipeScaleValue(scaleInput, 2);
applyRecipeScaleValue(scaleInput, 1);
process.stdout.write(JSON.stringify({renders, egg: fieldValuesFromRow(egg)}));
""", app_functions=("applyRecipeScaleValue", "applyRecipeScaleToIngredientRow"))

    assert result["renders"] == [
        {
            "amounts": ["6", "1", "0.5", ""],
            "multiplier": "2", "legacyMultiplier": "2",
            "sourceLabel": "1/2 cup butter (melted)",
        },
        {
            "amounts": ["3", "0.5", "0.25", ""],
            "multiplier": "1", "legacyMultiplier": "1",
            "sourceLabel": "1/2 cup butter (melted)",
        },
    ]
    assert result["egg"]["quantity"] == ""
    assert result["egg"]["base_quantity"] == ""
    assert result["egg"]["unit"] == ""
