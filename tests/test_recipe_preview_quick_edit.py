"""Exercise Preview Quick Edit against the same isolated recipe as the full editor."""
import json
from pathlib import Path
from urllib.parse import urlencode

from flask import redirect, session

from PushShoppingList.app import create_app
from PushShoppingList.services import recipe_edit_service
from PushShoppingList.services.ingredient_option_service import ingredient_requirement, resolve_ingredient_requirements
from test_ingredient_image_lightbox import run_browser
from test_recipe_save_backend import RECIPE_SAVE_TEST_USER_ID, configure_recipe_save_storage, seed_recipe


def run_quick_edit(monkeypatch, tmp_path, scenario):
    configure_recipe_save_storage(monkeypatch, tmp_path)
    url = "https://example.test/quick-edit"
    fixture = Path(__file__).parent / "fixtures" / "corn_spoon_bread_requirements.json"
    ingredients = json.loads(fixture.read_text(encoding="utf-8"))["ingredients"]
    seed_recipe(url, recipe_title="Corn Spoon Bread", description="Original", servings="12 servings",
                ingredients=ingredients, equipment=[{"equipment": "oven"}, {"equipment": "whisk"}],
                instructions=[{"instruction": "Preheat oven.", "time": "5 min", "equipment_used": ["oven"]},
                              {"instruction": "Mix ingredients."}], prep_time="5 min", cook_time="40 min")
    app = create_app({"TESTING": True})

    @app.get("/test-quick-edit")
    def start():
        session["user_id"] = RECIPE_SAVE_TEST_USER_ID
        return redirect("/recipe/edit?" + urlencode({"viewer_user_id": RECIPE_SAVE_TEST_USER_ID, "url": url}))

    assert run_browser(app, START + scenario + END, {}) == []
    return recipe_edit_service.load_recipe_output(url)


def test_preview_quick_edit_cancel_and_save(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, SCENARIO)
    assert saved["description"] == "Earlier editor draft"
    assert saved["ingredients"][0]["quantity"] == "1/2"
    assert saved["instructions"][1]["instruction"] == "Preheat oven."
    assert saved["instructions"][1]["time"] == "5 min"
    assert saved["instructions"][1]["equipment_used"] == ["oven", "whisk"]
    assert saved["instructions"][1]["ingredients_used"] == ["yellow cornmeal"]
    assert saved["recipe_notes"][0]["items"] == ["Serve warm."]


def test_preview_quick_edit_bundles(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, BUNDLES)
    butter, corn = (ingredient_requirement(saved["ingredients"][i], i) for i in (7, 9))
    assert butter["options"][0]["label"] == "Baking blend"
    assert butter["default_option_id"] == butter["options"][0]["id"]
    assert butter["options"][1]["id"] == "original:requirement-e919369467e87fe1"
    assert butter["options"][1]["items"][0]["quantity"] == "1/4"
    selected = resolve_ingredient_requirements([saved["ingredients"][7]], require_all=True)["items"]
    assert [item["ingredient"] for item in selected] == ["egg", "unsalted butter"]
    assert selected[0]["quantity"] == "4"
    assert selected[0]["optional"]
    assert selected[0]["preparation"] == "beaten"
    assert selected[0]["notes"] == "room temperature"
    assert butter["options"][2]["label"] == "Oil"
    assert butter["options"][2]["items"][0]["ingredient"] == "olive oil"
    assert butter["options"][2]["items"][0]["quantity"] == "3"
    assert butter["options"][2]["items"][0]["unit"] == "tablespoon"
    assert not butter["options"][2]["items"][0]["optional"]
    assert [item["ingredient"] for item in corn["options"][0]["items"]] == ["onion", "corn"]


START = r"""
const {chromium} = require(process.argv[1]);
const assert = require('node:assert/strict');
(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome'});
    try {
        const page = await browser.newPage({viewport: {width: 1440, height: 950}});
        const base = process.argv[2], errors = [];
        let saves = 0;
        page.on('pageerror', error => errors.push(error.message));
        await page.route('**/*', route => {
            const request = route.request();
            const {origin, pathname} = new URL(request.url());
            if (origin !== base) return route.abort();
            if (pathname === '/api/device-status') return route.fulfill({json:{ok:true}});
            if (request.method() !== 'GET' && pathname !== '/api/recipe_preview') {
                if (pathname === '/api/recipe') saves++;
                else {
                    errors.push('Unexpected write: ' + pathname);
                    return route.abort();
                }
            }
            return route.continue();
        });
        const preview = page.locator('#recipePreviewPage');
        const dialog = page.locator('dialog.preview-edit-dialog[open]');
        const row = (kind, n = 0) => preview.locator('[data-quick-kind="' + kind + '"]').nth(n);
        const click = (name, root = preview) => root.getByRole('button', {name, exact: true}).click();
        const ready = () => preview.locator('.recipe-preview-card[aria-busy="false"]').waitFor();
        const render = async (name, root) => {
            const response = page.waitForResponse(r => r.url() === base + '/api/recipe_preview');
            await click(name, root);
            assert((await response).ok());
            await ready();
        };
        const snapshot = () => page.evaluate(() => recipeEditorCurrentSaveSnapshot());
        await page.goto(base + '/test-quick-edit');
        await page.locator('#recipeEditIngredientCount').filter({hasText: /\(10\)/}).waitFor();
        await page.locator('[data-recipe-edit-tab="recipeinformation"]').click();
        await page.locator('#recipeEditDescription').fill('Earlier editor draft');
        const draft = await snapshot();
        await render('Preview Recipe', page);
        await render('2x');
        await render('Quick Edit');
        assert.match(await row('ingredient').innerText(), /3\/4/);
"""

SCENARIO = r"""
        const equipment = row('equipment');
        await equipment.locator('.recipe-task-text > span').click();
        await equipment.getByLabel('Equipment', {exact:true}).fill('Test oven');
        await equipment.getByLabel('Equipment', {exact:true}).press('Enter');
        assert.equal(await equipment.locator('.recipe-task-check').isChecked(), false);
        await row('ingredient').locator('.recipe-task-text').click();
        await click('Cancel', dialog);
        assert.equal(await row('ingredient').locator('.recipe-task-check').isChecked(), false);
        await click('Edit ingredient', row('ingredient', 7));
        await dialog.locator('[data-choice-field=ingredient]').first().fill('alternate butter');
        await render('Done', dialog);
        await click('Edit recipe image');
        await dialog.locator('[name=mode]').selectOption('generate');
        await render('Done', dialog);
        await click('Edit Prep Time');
        await preview.locator('[data-summary-input="recipeEditPrepTime"]').fill('8');
        await render('Done');
        await page.setViewportSize({width: 390, height: 844});
        assert(await preview.evaluate(el => el.scrollWidth <= el.clientWidth));
        await render('Cancel');
        assert.equal(await snapshot(), draft);
        assert.equal(saves, 0);
        assert.equal(await preview.locator('[data-preview-scale="2"]').getAttribute('aria-pressed'), 'true');

        await page.setViewportSize({width: 1440, height: 950});
        await render('Quick Edit');
        await click('Edit Recipe title');
        const title = preview.getByLabel('Recipe title', {exact: true});
        await title.fill('Updated spoon bread');
        await title.press('Enter');
        await click('Edit ingredient', row('ingredient'));
        await dialog.locator('[name=quantity]').fill('1/2');
        await render('Done', dialog);
        await click('Edit step', row('step'));
        await dialog.getByLabel('whisk', {exact:true}).check();
        await dialog.getByLabel('yellow cornmeal', {exact:true}).check();
        await render('Done', dialog);
        await render('Move step down', row('step'));
        await preview.locator('[data-preview-notes] summary').click();
        await click('Add note section');
        await preview.locator('[data-preview-note-field=items]').last().fill('Serve warm.');
        await page.emulateMedia({media: 'print'});
        assert.equal(await preview.locator('.quick-action:visible').count(), 0);
        await page.emulateMedia({media: 'screen'});
        await click('Save Changes');
        await click('Save Without PDF', page);
        await preview.locator('[data-preview-action="edit"]:visible').waitFor();
        await ready();
        assert.equal(saves, 1);
        assert.equal(new URL(page.url()).hash, '#recipe-preview');
        assert.match(await preview.locator('.recipe-preview-ingredients li').first().innerText(), /^1\s+cup/);
        await page.reload();
        await ready();
        assert.equal(await preview.locator('h1').innerText(), 'Updated spoon bread');
        assert.match(await preview.locator('.recipe-preview-ingredients li').first().innerText(), /^1\/2/);
        await render('Quick Edit');
        await click('Edit Recipe title');
        await title.fill('Back test');
        await title.press('Enter');
        page.once('dialog', dialog => dialog.dismiss());
        await click('Back to Editor');
        assert(await preview.isVisible());
        page.once('dialog', dialog => dialog.accept());
        await click('Back to Editor');
        await preview.waitFor({state:'detached'});
        assert.equal(await page.locator('#recipeEditDisplayName').inputValue(), 'Updated spoon bread');
"""

BUNDLES = r"""
        page.setDefaultTimeout(8000);
        const butter = preview.locator('.recipe-preview-choice-group').first();
        const corn = preview.locator('.recipe-preview-choice-group').last();
        const bundle = (n, root = butter) => root.locator('.recipe-preview-choice-option').nth(n);
        const component = (b, i) => b.locator('li').nth(i);
        const select = async b => {
            const response = page.waitForResponse(r => r.url() === base + '/api/recipe_preview');
            await b.locator('input[type=radio]').check();
            assert((await response).ok());
            await ready();
        };
        const fill = (name, text) => dialog.locator('[name=' + name + ']').fill(text);
        const done = () => render('Done', dialog);
        const checked = b => b.locator('input[type=radio]').isChecked();
        const remove = async (name, root) => {
            page.once('dialog', d => d.accept());
            await render(name, root);
        };
        await butter.locator('summary').click();
        const first = bundle(0), second = bundle(1);
        const original = await first.locator('input[type=radio]').inputValue();
        assert(await first.getByRole('button', {name:'Delete bundle', exact:true}).isDisabled());
        assert(await first.getByRole('button', {name:'Delete bundle ingredient'}).isDisabled());
        await first.locator('.recipe-task-text').click();
        assert.equal(await dialog.locator('[name=quantity]').inputValue(), '1/2');
        await fill('quantity', '3/4');
        await click('Cancel', dialog);
        assert.equal(await snapshot(), draft);
        assert.equal(await first.locator('.recipe-task-check').isChecked(), false);
        await first.locator('.recipe-task-check').check();
        await render('Move bundle down', first);
        assert(await checked(second));
        assert(await second.locator('.recipe-task-check').isChecked());
        assert.equal(await second.locator('input[type=radio]').inputValue(), original);
        await click('Add bundle', butter);
        await fill('bundle', 'Trial');
        await fill('ingredient', '   ');
        await click('Done', dialog);
        assert.match(await dialog.locator('[role=alert]').innerText(), /name/);
        await fill('ingredient', 'yogurt');
        await done();
        assert(await checked(second));
        assert.match(await bundle(2).innerText(), /Trial/);
        await select(bundle(2));
        page.once('dialog', d => d.dismiss());
        await click('Delete bundle', bundle(2));
        assert(await checked(bundle(2)));
        await remove('Delete bundle', bundle(2));
        assert(await checked(first));
        assert.equal(await butter.locator('.recipe-preview-option-selected').count(), 1);
        assert(await butter.locator('details[open]').isVisible());
        assert.equal(saves, 0);
        await render('Cancel');
        assert.equal(await snapshot(), draft);
        assert.equal(await preview.locator('[data-preview-scale="2"]').getAttribute('aria-pressed'), 'true');
        assert.equal(await butter.locator('.quick-action').count(), 0);
        assert(await first.locator('.recipe-task-check').isChecked());

        await render('Quick Edit');
        await click('Edit bundle ingredient', first);
        await fill('quantity','1/4');
        await done();
        await click('Rename bundle', second);
        await fill('bundle', 'Baking blend');
        await done();
        await click('Add ingredient to bundle', second);
        await fill('ingredient', 'egg');
        await fill('quantity', '4');
        await fill('preparation', 'beaten');
        await fill('notes', 'room temperature');
        await dialog.locator('[name=optional]').check();
        await done();
        assert(await checked(first));
        await render('Move bundle ingredient up', component(second,1));
        assert.match(await component(second,0).innerText(), /4\s*egg/);
        assert.equal(await second.locator('.recipe-task-check').count(), 0);
        await select(second);
        await render('Move bundle up', second);
        assert(await checked(first));
        assert.match(await first.innerText(), /Baking blend/);
        await click('Add bundle', butter);
        await fill('bundle', 'Oil');
        await fill('ingredient', 'vegetable oil');
        await dialog.locator('[name=optional]').check();
        await done();
        await click('Edit bundle ingredient', bundle(2));
        await fill('ingredient', 'olive oil');
        await fill('quantity', '3');
        await fill('unit', 'tablespoon');
        await dialog.locator('[name=optional]').uncheck();
        await done();
        assert(await checked(first));
        await corn.locator('summary').click();
        await component(bundle(0,corn),2).locator('.recipe-task-check').check();
        await remove('Delete bundle ingredient', component(bundle(0,corn),1));
        assert(await component(bundle(0,corn),1).locator('.recipe-task-check').isChecked());
        await render('Move bundle ingredient down', component(bundle(0,corn),0));
        assert.match(await component(bundle(0,corn),0).innerText(), /onion/);
        assert(await component(bundle(0,corn),0).locator('.recipe-task-check').isChecked());
        for (const width of [320, 390, 1440, 1920]) {
            await page.setViewportSize({width, height: 940});
            assert(await butter.evaluate(el => el.scrollWidth <= el.clientWidth));
        }
        await page.emulateMedia({media: 'print'});
        assert.equal(await preview.locator('.quick-action:visible').count(), 0);
        await page.emulateMedia({media: 'screen'});
        assert.equal(saves, 0);
        await click('Save Changes');
        await click('Save Without PDF', page);
        await preview.locator('[data-preview-action="edit"]:visible').waitFor();
        await ready();
        assert.equal(saves, 1);
        assert.match(await component(first,0).innerText(), /8\s*egg/);
        await page.reload();
        await ready();
        await butter.locator('summary').click();
        assert(await checked(first));
        assert.match(await first.locator('.recipe-preview-option-heading').innerText(), /Baking blend/);
        assert.match(await component(first,0).innerText(), /4\s*egg/);
        await corn.locator('summary').click();
        assert(await component(bundle(0,corn),0).locator('.recipe-task-check').isChecked());
        assert.equal(await component(bundle(0,corn),1).locator('.recipe-task-check').isChecked(), false);
        await render('Quick Edit');
        await click('Edit ingredient', butter);
        assert.equal(await dialog.locator('[data-choice-option-label]').first().inputValue(), 'Baking blend');
        assert.equal(await dialog.locator('[data-choice-field=ingredient]').first().inputValue(), 'egg');
        await render('Cancel', dialog);
        await render('Cancel');
"""

END = r"""
        console.log(JSON.stringify(errors));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exit(1); });
"""
