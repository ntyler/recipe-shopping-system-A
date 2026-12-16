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


def run_quick_edit(monkeypatch, tmp_path, scenario, nutrition=None, url="https://example.test/quick-edit",
                   instructions=None, equipment=None):
    configure_recipe_save_storage(monkeypatch, tmp_path)
    fixture = Path(__file__).parent / "fixtures" / "corn_spoon_bread_requirements.json"
    ingredients = json.loads(fixture.read_text(encoding="utf-8"))["ingredients"]
    seed_recipe(url, recipe_title="Corn Spoon Bread", description="Original", servings="12 servings",
                ingredients=ingredients, nutrition=nutrition or {},
                equipment=equipment or [{"equipment": "oven"}, {"equipment": "whisk"}],
                instructions=instructions or [{"instruction": "Preheat oven.", "time": "5 min", "equipment_used": ["oven"]},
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


def test_preview_header_stays_below_toolbar_in_both_modes(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        const content = page.locator('#appContent');
        const heading = preview.locator('.recipe-preview-heading');
        const scrollTo = y => content.evaluate(async (el, y) => {
            el.scrollTop = y;
            await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        }, y);
        await page.emulateMedia({reducedMotion: 'reduce'});
        for (const width of [1440, 1151, 820, 768, 700, 430, 390, 375, 320]) {
            await page.setViewportSize({width, height: 720});
            await scrollTo(0);
            const top = (await content.boundingBox()).y;
            const mobile = width <= 700;
            const checkHeader = async (compact, editing) => {
                const box = await heading.boundingBox();
                assert.equal(box.y, top);
                assert.equal(await heading.locator('nav').isVisible(), !compact);
                assert(await heading.evaluate(el => el.scrollWidth <= el.clientWidth));
                const actions = await heading.locator('button:visible').evaluateAll(buttons => buttons.map(button => {
                    const {y, width, height} = button.getBoundingClientRect();
                    return {name: button.getAttribute('aria-label'), title: button.title, y, width, height,
                        icon: button.querySelector('svg')?.getBoundingClientRect().width,
                        label: button.querySelector('.recipe-preview-action-label').getClientRects().length > 0};
                }));
                assert.deepEqual(actions.map(a => a.name), ['Back to Editor',
                    ...(editing ? ['Cancel','Save Changes'] : ['Quick Edit']), 'Download PDF', 'Print']);
                assert(actions.every(a => a.name === a.title && a.label === !compact));
                if (compact) {
                    assert(box.height >= 52 && box.height <= 60);
                    assert(actions.every(a => a.y === actions[0].y && a.width >= 44 && a.height >= 44 && a.icon > 0));
                }
                return box.height;
            };
            const expanded = await checkHeader(false, true);
            const options = preview.locator('.recipe-preview-options');
            const start = (await options.boundingBox()).y;
            if (width === 390) {
                await scrollTo(95);
                await checkHeader(false, true);
                await scrollTo(96);
                await checkHeader(true, true);
            }
            await scrollTo(300);
            const editHeight = await checkHeader(mobile, true);
            assert.equal((await options.boundingBox()).y, start - 300);
            assert((await options.boundingBox()).y < top);
            await render('Cancel', heading);
            assert.equal(await checkHeader(mobile, false), editHeight);
            await scrollTo(150);
            await checkHeader(mobile, false);
            await scrollTo(96);
            await checkHeader(mobile, false);
            await scrollTo(95);
            assert.equal(await checkHeader(false, false), expanded);
            await scrollTo(310);
            await checkHeader(mobile, false);
            if (width === 390) await scrollTo(10000);
            await render('Quick Edit', heading);
            assert.equal(await checkHeader(mobile, true), editHeight);
            if (width === 390) {
                // Switching modes can shorten the document and clamp the scroll position.
                await scrollTo(10000);
                await render('Cancel', heading);
                await checkHeader(true, false);
                await scrollTo(0);
                await checkHeader(false, false);
                await render('Quick Edit', heading);
            }
        }
        await page.emulateMedia({media:'print'});
        assert(await heading.isHidden());
    """)


def test_preview_toolbar_only_unfolds_near_top_in_both_modes(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, r"""
        await page.emulateMedia({reducedMotion: 'no-preference'});
        const heading = preview.locator('.recipe-preview-heading');
        const sample = y => heading.evaluate(async (el, y) => {
            const content = el.closest('#appContent');
            content.scrollTop = y;
            await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
            const bar = el.getBoundingClientRect();
            const buttons = [...el.querySelectorAll('button:not([hidden])')];
            const boxes = buttons.map(b => b.getBoundingClientRect());
            return {
                height: bar.height, pinned: bar.top === content.getBoundingClientRect().top,
                options: el.nextElementSibling.getBoundingClientRect().top - bar.top + content.scrollTop,
                label: Number(getComputedStyle(buttons[0].querySelector('.recipe-preview-action-label')).opacity),
                rows: boxes.at(-1).top - boxes[0].top,
                width: boxes[0].width,
                clear: boxes.every((a, i) => a.width >= 44 && a.height >= 38 &&
                    a.left >= bar.left - 0.1 && a.right <= bar.right + 0.1 &&
                    a.top >= bar.top && a.bottom <= bar.bottom &&
                    boxes.slice(i + 1).every(b => a.right <= b.left || b.right <= a.left ||
                        a.bottom <= b.top || b.bottom <= a.top)),
            };
        }, y);
        for (const width of [320, 375, 390, 430, 600, 601, 700]) {
            await page.setViewportSize({width, height: 780});
            for (const action of ['Cancel', 'Quick Edit']) {
                const start = await sample(0);
                const quarter = await sample(24);
                const middle = await sample(48);
                const late = await sample(72);
                const end = await sample(96);
                const stages = [start, quarter, middle, late, end];
                // Height and its compensating margin can round to different subpixels.
                assert(stages.every(s => s.clear && s.pinned && Math.abs(s.options - start.options) < 0.1),
                    JSON.stringify({width, stages}));
                assert(stages.slice(1).every((s, i) => s.height < stages[i].height), width);
                assert.equal(end.height, 57);
                if (width <= 600) {
                    assert(quarter.label > 0 && quarter.label < 1);
                    assert(start.width > quarter.width && quarter.width > end.width);
                    assert(middle.rows > late.rows && late.rows > 0 && end.rows === 0);
                }
                // Reversing direction deep in the recipe must leave the controls in one row.
                for (const y of [300, 800, 1200, 900, 600, 300, 150, 96, 800, 750, 820, 600, 700, 300, 96]) {
                    assert.deepEqual(await sample(y), end, JSON.stringify({width, action, y}));
                }
                assert.deepEqual(await sample(72), late);
                assert.deepEqual(await sample(48), middle);
                assert.deepEqual(await sample(24), quarter);
                assert.deepEqual(await sample(0), start);
                await sample(24);
                await render(action, heading);
                assert.equal((await sample(24)).height, quarter.height);
            }
        }
        await page.setViewportSize({width: 390, height: 780});
        await sample(0);
        const end = await sample(600);
        assert.equal(end.height, 57);
        assert.deepEqual(await sample(552), end);
        await page.setViewportSize({width: 768, height: 780});
        assert.equal((await sample(600)).label, 1);
        await page.setViewportSize({width: 390, height: 780});
        assert.deepEqual(await sample(600), end);
    """)


def test_preview_step_details(monkeypatch, tmp_path):
    text = ("Preheat the oven to 350°F. Grease a 2 quart or 9-inch baking dish with butter. "
            "Combine the cornmeal, flour, sugar, baking powder, and salt in a small mixing bowl and whisk to combine.")
    saved = run_quick_edit(monkeypatch, tmp_path, STEP_DETAILS, equipment=[
        {"equipment": "mixing bowl"}, {"equipment": "oven", "equipment_id": "oven-1"}, {"equipment": "whisk"},
    ], instructions=[
        {"instruction": text, "instruction_id": "prep-1", "equipment_used": ["oven"], "source_note": "retain"},
        {"instruction": "Bake for 36–40 minutes.", "section": "Finish", "temperature": "medium heat"},
    ])
    bake, prep = saved["instructions"]
    assert prep["instruction"] == text
    assert prep["instruction_id"] == "prep-1"
    assert prep["source_note"] == "retain"
    assert prep["section"] == "Prep the pan"
    assert prep["temperature"] == "350°F"
    assert not prep.get("time")
    assert set(prep["ingredients_used"]) == {"butter", "yellow cornmeal", "all-purpose flour", "sugar",
                                             "baking powder", "kosher salt"}
    assert set(prep["equipment_used"]) == {"oven", "mixing bowl", "whisk", "baking dish"}
    assert prep["equipment_used_manual"]
    assert bake["time"] == "36–40 min"
    assert bake["temperature"] == "medium heat"
    assert bake["section"] == "Finish"
    assert len(saved["ingredients"]) == 10
    assert any(item.get("equipment_id") == "oven-1" for item in saved["equipment"])
    assert len(ingredient_requirement(saved["ingredients"][7], 7)["options"]) == 2


def test_step_detection_draft_and_ambiguous_matches(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, STEP_DRAFT,
                           equipment=[{"equipment": "oven", "equipment_image_url": "/static/images/menu-order-icon.svg"},
                                      {"equipment": "whisk"}])
    assert len(saved["ingredients"]) == 10
    assert len(saved["instructions"]) == 2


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


def test_quick_nutrition_round_trip(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, NUTRITION, {
        "serving_basis": "per serving", "calories": "240 kcal", "carbohydrates": "32 g", "protein": "4 g",
        "fat": "12 g", "sodium": "330 mg", "saturated_fat": "7 g", "sugar": 0,
        "_row_metadata": {"calories": {"nutrition_id": "energy-row", "origin": "imported"}},
        "other": [{"label": "My custom amount", "value": "0.123456789123456 mg", "id": "other-1"}],
    })["nutrition"]
    assert saved["serving_basis"] == "per serving"
    assert saved["calories"] == "260 kcal"
    assert saved["protein"] == "6.25 g"
    assert saved["carbohydrates"] == "30 g"
    assert saved["fat"] == "11.5 g"
    assert saved["sugar"] == "0"
    assert saved["sodium"] == "0.31 g"
    assert "saturated_fat" not in saved
    assert saved["_row_metadata"]["calories"]["nutrition_id"] == "energy-row"
    assert saved["_row_metadata"]["calories"]["origin"] == "imported"
    extra = {item["label"]: item for item in saved["other"]}
    assert extra["My custom amount"]["id"] == "other-1"
    assert extra["My custom amount"]["value"] == "0.123456789123456 mg"
    assert extra["Custom mineral"]["value"] == "5 mg"
    assert extra["Custom mineral"]["nutrition_group"] == "Vitamins & minerals"


def test_quick_nutrition_empty_and_whole_recipe_basis(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, EMPTY_NUTRITION)["nutrition"]
    assert saved["serving_basis"] == "whole recipe"
    assert saved["calories"] == "3000 kcal"
    assert saved["fiber"] == "0.6 g"


def test_quick_nutrition_manual_recipe(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, MANUAL_NUTRITION, url="manual://quick-edit")["nutrition"]
    assert saved["calories"] == "240 kcal"
    assert saved["protein"] == "0 g"
    assert "fat" not in saved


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

STEP_DRAFT = r"""
        page.setDefaultTimeout(8000);
        await click('Add step');
        const step = page.locator('.step-dialog[open]');
        const nested = page.locator('dialog.preview-edit-dialog[open]:not(.step-dialog)');
        const check = name => step.getByRole('checkbox',{name,exact:true});
        const field = name => step.locator('[name="'+name+'"]');
        assert.equal(await step.locator('h2').innerText(),'Step 3 Details');
        await step.locator('.step-thumbnail img').first().waitFor();
        assert(await step.locator('.step-thumbnail img').first().evaluate(img=>img.naturalWidth>0));
        await field('instruction').fill('Whisk eggs, flour and milk. Bake at 350 degrees Fahrenheit for 10 minutes.');
        await click('Add Ingredient',step);
        await nested.locator('[name=ingredient]').fill('rice flour');
        await click('Done',nested);
        await check('rice flour').uncheck();
        await click('Detect Step Details',step);
        await click('Accept All',step);
        assert(await check('egg').isChecked());
        assert.equal(await check('all-purpose flour').isChecked(),false);
        assert.equal(await check('rice flour').isChecked(),false);
        assert.equal(await field('temperature').inputValue(),'350');
        assert.equal(await field('time').inputValue(),'10');
        await field('timeUnit').selectOption('sec');
        assert.equal(await field('time').inputValue(),'600');
        await click('Detect Step Details',step);
        await click('Use rice flour',step);
        await click('Add milk',step);
        assert.equal(await nested.locator('[name=quantity]').inputValue(),'');
        await click('Done',nested);
        await render('Done',step);
        const added = row('step',2);
        assert.match(await added.innerText(), /egg, rice flour, milk/);
        await render('Move ingredient down',row('ingredient',0));
        assert.match(await added.innerText(), /egg, rice flour, milk/);
        await click('Edit step temperature',added);
        const inline = added.locator('.step-inline-editor');
        await inline.locator('[name=temperature]').fill('400');
        await click('Confirm step temperature',added);
        assert.match(await added.innerText(),/400°F/);
        page.once('dialog',d=>d.accept());
        await render('Delete equipment',row('equipment',1));
        assert.match(await added.innerText(),/Add equipment/);
        await render('Cancel');
        assert.equal(await snapshot(),draft);
        assert.equal(saves,0);
"""

STEP_DETAILS = r"""
        page.setDefaultTimeout(8000);
        const modal = page.locator('dialog.step-dialog[open]');
        const nested = page.locator('dialog.preview-edit-dialog[open]:not(.step-dialog)');
        const check = name => modal.getByRole('checkbox',{name,exact:true});
        const measure = key => modal.locator('[name="'+key+'"]');
        const edit = (n=0) => click('Edit step',row('step',n));
        const detect = () => click('Detect Step Details',modal);
        await edit();
        assert.equal(await modal.locator('h2').innerText(),'Step 1 Details');
        const text = await measure('instruction').inputValue();
        assert(await check('oven').isChecked());
        assert.equal(await modal.locator('[name=ingredients_used]').count(),10);
        assert.match(await modal.innerText(),/3\/4 cup/);
        assert.match(await modal.innerText(),/Ingredient choice/);
        for (const width of [1920,820,390,320,1440]) {
            await page.setViewportSize({width,height:900});
            assert(await modal.evaluate(el=>el.scrollWidth <= el.clientWidth && el.querySelector('footer').getBoundingClientRect().bottom <= innerHeight));
        }
        await measure('temperature').fill('375');
        await detect();
        await click('Accept All',modal);
        assert.equal(await measure('temperature').inputValue(),'375');
        await click('Replace Temperature',modal);
        assert.equal(await measure('temperature').inputValue(),'350');
        await measure('temperatureUnit').selectOption('°C');
        assert(Math.abs(Number(await measure('temperature').inputValue())-176.67)<0.01);
        await measure('temperatureUnit').selectOption('°F');
        assert.equal(await measure('temperature').inputValue(),'350');
        await click('Add Ingredient',modal);
        await nested.locator('[name=ingredient]').fill('vanilla');
        await click('Done',nested);
        assert(await check('vanilla').isChecked());
        await click('Cancel',modal);
        assert.equal(await snapshot(),draft);
        await edit();
        await measure('instruction').fill('Discard with Escape');
        await measure('instruction').press('Escape');
        await modal.waitFor({state:'hidden'});
        await edit();
        assert.equal(await measure('instruction').inputValue(),text);
        await click('Close',modal);
        assert.equal(await snapshot(),draft);
        await edit();
        await detect();
        await click('Accept butter',modal);
        assert(await check('butter').isChecked());
        await click('Accept All',modal);
        assert.equal(await measure('time').inputValue(),'');
        assert.equal(await measure('section').inputValue(),'Preparation');
        assert.equal(await modal.locator('[name=ingredients_used]:checked').count(),6);
        assert.equal(await modal.locator('[name=equipment_used]:checked').count(),3);
        assert.equal(await check('baking dish').count(),0);
        await click('Add baking dish',modal);
        assert.equal(await nested.getByLabel('Equipment').inputValue(),'baking dish');
        await click('Done',nested);
        assert(await check('baking dish').isChecked());
        await render('Done',modal);
        assert.match(await row('step').innerText(),/350°F/);
        await click('Edit step section',row('step'));
        await row('step').locator('[name=section]').fill('Prep the pan');
        await row('step').locator('[name=section]').press('Enter');
        await click('Edit step time',row('step'));
        await row('step').locator('[name=time]').fill('5');
        await row('step').locator('[name=time]').press('Escape');
        await click('Edit step ingredients',row('step'));
        await dialog.getByRole('searchbox').fill('egg');
        await click('Select All',dialog);
        assert.equal(await dialog.locator('[name=ingredients_used]:checked').count(),7);
        await click('Clear All',dialog);
        await render('Done',dialog);
        await edit(1);
        await detect();
        await click('Accept All',modal);
        assert.equal(await measure('section').inputValue(),'Finish');
        assert.equal(await measure('time').inputValue(),'36–40');
        await click('Dismiss All',modal);
        await render('Done',modal);
        await render('Move step down',row('step'));
        await page.emulateMedia({media:'print'});
        assert.equal(await preview.locator('.step-quick-details:visible').count(),0);
        assert.match(await row('step',1).innerText(), /350°F/);
        await page.emulateMedia({media:'screen'});
        assert.equal(saves,0);
        await click('Save Changes');
        await click('Save Without PDF',page);
        await preview.locator('[data-preview-action="edit"]:visible').waitFor();
        await ready();
        assert.equal(saves,1);
        await page.reload();
        await ready();
        assert.match(await preview.locator('.recipe-preview-instructions').innerText(),/Prep the pan/);
        assert.equal(await preview.locator('.step-quick-details').count(),0);
        await render('Quick Edit');
        await edit(1);
        assert(await check('baking dish').isChecked());
        assert(await check('yellow cornmeal').isChecked());
        await click('Cancel',modal);
        await render('Cancel');
"""


NUTRITION_CONTROLS = r"""
        page.setDefaultTimeout(10000);
        const section = preview.locator('.recipe-preview-nutrition');
        const form = section.locator('.quick-nutrient-editor');
        const amount = form.locator('[name=amount]');
        const tile = label => section.locator('.recipe-preview-nutrient-grid > div').filter({hasText:label});
        const value = label => tile(label).locator('strong').innerText();
        const setAmount = async (label, number, unit) => {
            await click('Edit ' + label);
            await amount.fill(number);
            if (unit) await form.locator('select').selectOption(unit);
            await Promise.all([page.waitForResponse(r => r.url() === base + '/api/recipe_preview'), amount.press('Enter')]);
            await ready();
        };
        const commit = async () => {
            await click('Save Changes');
            await click('Save Without PDF', page);
            await preview.locator('[data-preview-action="edit"]:visible').waitFor();
            await ready();
            assert.equal(saves, 1);
            assert.equal(await section.locator('.quick-action').count(), 0);
        };
"""

NUTRITION = NUTRITION_CONTROLS + r"""
        assert.equal(await value('Calories'), '240 kcal');
        await tile('Calories').locator('strong').click();
        for (const invalid of ['-8','1..3','NaN','']) {
            await amount.fill(invalid);
            await amount.press('Enter');
            assert(await form.locator('[role=alert]').isVisible());
        }
        await amount.press('Escape');
        assert.equal(await snapshot(), draft);
        await setAmount('Protein','4.75');
        await render('Whole recipe');
        assert.equal(await value('Protein'), '57 g');
        await click('Edit Servings');
        await preview.locator('[data-summary-input="recipeEditServingsCount"]').fill('6');
        await render('Done');
        assert.equal(await value('Protein'), '28.5 g');
        await render('Cancel');
        assert.equal(await snapshot(), draft);
        assert.equal(saves, 0);

        await render('Quick Edit');
        await render('Whole recipe');
        assert.equal(await value('Calories'), '2880 kcal');
        await setAmount('Calories','3120');
        await click('Edit My custom amount');
        await amount.press('Enter');
        await render('Per serving');
        assert.equal(await value('Calories'), '260 kcal');
        await setAmount('Carbohydrates','30');
        await setAmount('Total fat','11.5');
        await setAmount('Sodium','0.31','g');
        await click('Edit nutrition');
        const bulk = dialog.locator('.quick-grid');
        const entry = key => bulk.filter({has:page.locator('input[name=name][value="' + key + '"]')}).locator('[name=value]');
        assert.equal(await entry('calories').inputValue(), '260 kcal');
        await entry('protein').fill('6.25 g');
        await render('Done',dialog);
        assert.equal(await value('Protein'), '6.25 g');
        await click('Add nutrient to Vitamins & minerals');
        await dialog.locator('[name=nutrient]').fill('TOTAL-fat');
        await dialog.locator('[name=amount]').fill('5');
        await click('Done',dialog);
        assert.match(await dialog.locator('[role=alert]').innerText(),/already exists/);
        await dialog.locator('[name=category]').selectOption('Vitamins & minerals');
        await dialog.locator('[name=nutrient]').fill('Custom mineral');
        await dialog.locator('[name=unit]').selectOption('mg');
        await render('Done',dialog);
        const minerals = section.locator('.recipe-preview-nutrient-group').filter({hasText:'Vitamins & minerals'});
        assert.match(await minerals.innerText(), /Custom mineral/);
        page.once('dialog', d => d.dismiss());
        await click('Delete Saturated fat');
        assert.match(await section.innerText(), /Saturated fat/);
        page.once('dialog', d => d.accept());
        await render('Delete Saturated fat');
        assert.doesNotMatch(await section.innerText(), /Saturated fat/);
        for (const width of [320,390,820,1440,1920]) {
            await page.setViewportSize({width,height:940});
            await click('Edit Sodium');
            assert(await section.evaluate(el => el.scrollWidth <= el.clientWidth));
            await amount.press('Escape');
        }
        await page.emulateMedia({media:'print'});
        assert.equal(await section.locator('.quick-action:visible').count(),0);
        assert.match(await section.locator('.recipe-preview-print-nutrition').innerText(), /260 kcal/);
        await page.emulateMedia({media:'screen'});
        assert.equal(saves,0);
        await commit();
        assert.equal(await value('Calories'), '260 kcal');
        await render('Whole recipe');
        assert.equal(await value('Calories'), '6240 kcal');
        await page.reload();
        await ready();
        assert.equal(await value('Calories'), '260 kcal');
        assert.match(await minerals.innerText(), /Custom mineral/);
        assert.doesNotMatch(await section.innerText(), /Saturated fat/);
"""

MANUAL_NUTRITION = NUTRITION_CONTROLS + r"""
        assert.equal(await value('Protein'), 'Not provided');
        await setAmount('Calories','240');
        await click('Edit nutrition');
        await render('Done',dialog);
        await click('Edit Protein');
        await amount.fill('0');
        await page.evaluate(() => {
            window.print = () => {
                window.printedNutrition = document.querySelector('.recipe-preview-print-nutrition').textContent;
            };
        });
        await click('Print');
        await page.waitForFunction(() => window.printedNutrition?.includes('Protein: 0 g'));
        await commit();
"""

EMPTY_NUTRITION = NUTRITION_CONTROLS + r"""
        assert.equal(await value('Calories'), 'Not provided');
        assert(await section.getByRole('button',{name:'Whole recipe'}).isDisabled());
        await setAmount('Calories','2880');
        await click('Edit nutrition');
        await click('Add serving basis',dialog);
        await dialog.locator('[name=value]').last().fill('whole recipe');
        await render('Done',dialog);
        await render('Per serving');
        assert.equal(await value('Calories'), '240 kcal');
        await click('Add nutrient');
        await dialog.locator('[name=nutrient]').fill('Fiber');
        await dialog.locator('[name=amount]').fill('.05');
        await render('Done',dialog);
        await render('Whole recipe');
        assert.match(await section.innerText(),/0.6 g/);
        await render('Per serving');
        await click('Edit Calories');
        await amount.fill('250');
        await commit();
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
