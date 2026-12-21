"""Exercise the sticky AI Tools menu without calling an AI provider."""
import json
from pathlib import Path
from urllib.parse import urlencode

from flask import redirect, session

from PushShoppingList.app import create_app
from PushShoppingList.services import recipe_edit_service
from test_ingredient_image_lightbox import run_browser
from test_recipe_save_backend import RECIPE_SAVE_TEST_USER_ID, configure_recipe_save_storage, seed_recipe


def test_recipe_ai_tools_share_assistant_state_and_protect_drafts(monkeypatch, tmp_path):
    configure_recipe_save_storage(monkeypatch, tmp_path)
    url = "https://example.test/ai-tools"
    fixture = Path(__file__).parent / "fixtures" / "corn_spoon_bread_requirements.json"
    ingredients = json.loads(fixture.read_text(encoding="utf-8"))["ingredients"]
    seed_recipe(url, ingredients=ingredients, recipe_title="Corn Spoon Bread", description="Original",
                prep_time="10 min", cook_time="20 min", cookbook_item_inferred_fields=["prep_time", "ingredients"])
    app = create_app({"TESTING": True})

    @app.get("/test-ai-tools")
    def start():
        session["user_id"] = RECIPE_SAVE_TEST_USER_ID
        return redirect("/recipe/edit?" + urlencode({"viewer_user_id": RECIPE_SAVE_TEST_USER_ID, "url": url}))

    result = run_browser(app, SCENARIO, {})
    assert result == ["infer_missing_details", "regenerate_description", "infer_missing_details", "regenerate_ingredients"]
    saved = recipe_edit_service.load_recipe_output(url)
    assert saved["description"] == "Original"
    assert saved["ingredients"] == ingredients


SCENARIO = r"""
const {chromium} = require(process.argv[1]);
const assert = require('node:assert/strict');
(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome'});
    try {
        const page = await browser.newPage({viewport: {width: 1440, height: 920}});
        const errors = [], calls = [];
        const base = process.argv[2];
        let release;
        const pending = new Promise(resolve => release = resolve);
        page.on('pageerror', error => errors.push(error.message));
        await page.route('**/*', async route => {
            const request = route.request();
            const {origin, pathname} = new URL(request.url());
            if (origin !== base) return route.abort();
            if (request.method() === 'GET') return route.continue();
            const action = pathname.split('/').pop();
            if (!['infer_missing_details', 'regenerate_description', 'regenerate_ingredients'].includes(action)) {
                if (pathname === '/api/recipe') errors.push('Unexpected save');
                return route.abort();
            }
            const data = request.postDataJSON();
            calls.push({action, data});
            if (calls.length === 1) await pending;
            const result = {
                infer_missing_details: {recipe: {...data.recipe, level: 'hard', description: 'Unrelated'}, would_update_fields: ['level']},
                regenerate_description: {description: 'Proposal'},
                regenerate_ingredients: {ingredients: [{ingredient: 'herbs', quantity: '1', unit: 'cup'}]},
            }[action];
            await route.fulfill({json: {ok: true, preview_only: data.preview_only, ...result}});
        });
        await page.goto(base + '/test-ai-tools#recipe-editor');
        await page.locator('#recipeEditIngredientCount').filter({hasText: /\(10\)/}).waitFor();
        const trigger = page.locator('#recipeEditAiToolsButton');
        const menu = page.locator('#recipeEditAiToolsMenu');
        const previewButton = page.getByRole('button', {name: 'Preview Recipe', exact: true});
        assert.equal(await page.getByRole('button', {name: 'AI Tools', exact: true}).count(), 1);
        assert(await previewButton.evaluate(el =>
            el.previousElementSibling.querySelector('#recipeEditAiToolsButton')?.offsetWidth > 0));
        const item = key => menu.locator('[data-ai-tool="' + key + '"]');
        const run = async key => { await trigger.click(); await item(key).click(); };
        const idle = () => page.locator('#recipeEditAiToolsButton[aria-busy="false"]').waitFor();
        const focused = el => el.evaluate(e => e === document.activeElement);
        const panel = page.locator('#recipeAiToolHelp');
        const about = async key => {
            await trigger.click();
            await menu.locator('[data-ai-help="' + key + '"]').click();
            const text = await panel.innerText();
            if (key === 'infer') {
                const overwrite = await page.locator('#recipeEditInferOverwriteAiFields').isChecked();
                const preview = await page.locator('#recipeEditInferPreviewOnly').isChecked();
                const marked = name => page.locator('[data-ai-impact-target="'+name+'"]');
                assert.equal(await marked('cook_time').count(), 0);
                if (overwrite) assert.equal(await marked('prep_time').first().getAttribute('data-ai-impact'),
                    preview ? 'preview' : 'replace');
                else assert.equal(await marked('prep_time').count(), 0);
                const direct = text.includes('Saves immediately');
                assert.equal((await marked('nutrition').count()) > 0, direct);
                assert.equal((await marked('categories').count()) > 0, direct);
                assert.equal(text.includes('2 choice groups'), overwrite);
                if (preview) assert.doesNotMatch(text, /standard ingredients may change/);
            }
            await page.keyboard.press('Escape');
            await page.keyboard.press('Escape');
            assert.equal(await page.locator('[data-ai-impact]').count(), 0);
            assert(await focused(trigger));
            return text;
        };
        const tab = key => page.locator('[data-recipe-edit-tab="' + key + '"]').click();
        for (const key of ['ingredients','instructions','equipment','nutrition','notes','recipeinformation','cookbookassignment','sourceinformation']) {
            await tab(key);
            await trigger.click();
            assert.deepEqual((await menu.getByRole('menuitem').allInnerTexts()).slice(0, 3),
                ['Infer Missing Details', 'Regenerate Recipe', 'Regenerate Ingredients']);
            assert(await focused(item('infer')));
            await page.keyboard.press('ArrowUp');
            assert(await focused(item('settings')));
            await page.keyboard.press('Escape');
            assert(await focused(trigger));
            assert(await menu.isHidden());
        }

        // Clean recipes can be saved immediately. Here the ingredient choices
        // protect regeneration, but do not prevent filling empty fields.
        assert.match(await about('infer'), /Saves immediately/);
        await tab('ingredients');
        assert.match(await about('ingredients'), /Updates draft[\s\S]*8 standard ingredients may change/);
        assert.match(await about('recipe'), /2 choice groups will be preserved/);
        await tab('recipeinformation');
        assert.equal(calls.length, 0);
        assert(await page.locator('#recipeEditSaveButton').isDisabled());
        await run('settings');
        const overwrite = page.locator('#recipeEditInferOverwriteAiFields');
        const preview = page.locator('#recipeEditInferPreviewOnly');
        await page.waitForFunction(() => document.activeElement.id === 'recipeEditInferOverwriteAiFields');
        await overwrite.check();
        assert.match(await about('infer'), /Updates draft[\s\S]*Overwrite is on/);
        await preview.check();
        assert.match(await about('infer'), /Preview only[\s\S]*without applying or saving/);
        assert.match(await about('settings'), /Preview Only is on/);
        const description = page.locator('#recipeEditDescription');
        await description.fill('');
        assert.match(await about('description'), /^Generate Description/);
        await description.fill('Keep this draft');
        assert.match(await about('description'), /^Regenerate Description/);
        await overwrite.uncheck();
        await preview.uncheck();
        assert.match(await about('infer'), /Updates draft/);
        await overwrite.check();
        await preview.check();
        await tab('notes');
        await run('report');
        await page.locator('#recipeEditAiAnalysisPanel [data-ai-report-field="title"]').waitFor();
        await page.keyboard.press('Escape');
        assert(await focused(trigger));
        for (const key of ['recipe', 'ingredients']) {
            page.once('dialog', dialog => dialog.dismiss());
            await run(key);
        }
        assert.equal(calls.length, 0);
        await run('infer');
        await trigger.click();
        assert(await item('infer').isDisabled());
        await menu.locator('[data-ai-help="infer"]').click();
        assert.match(await panel.innerText(), /^Infer Missing Details/);
        await page.keyboard.press('Escape');
        assert(await item('infer').isDisabled());
        assert(await page.locator('.recipe-edit-ai-infer').isDisabled());
        await page.keyboard.press('Escape');
        release();
        await idle();
        assert(calls[0].data.overwrite_ai_fields && calls[0].data.preview_only);
        // The real action remains directly usable while its explanation is pinned.
        await trigger.click();
        await menu.locator('[data-ai-help="description"]').click();
        await item('description').click();
        assert(await panel.isHidden() && await menu.isHidden());
        const review = page.locator('[data-recipe-description-review]');
        await review.waitFor();
        assert.equal(await description.inputValue(), 'Keep this draft');
        await page.keyboard.press('Escape');
        await review.waitFor({state:'hidden'});
        const choices = () => page.evaluate(() => collectRecipeIngredientRows().filter(i => i.substitutions.length)
            .map(i => [i.ingredient, i.substitutions.length]));
        const before = await choices();
        assert.equal(before.length, 2);
        for (const key of ['recipe', 'ingredients']) {
            page.once('dialog', dialog => dialog.accept());
            await run(key);
            await idle();
        }
        assert.deepEqual(await choices(), before);
        assert.match(await about('ingredients'), /1 standard ingredient may change\s+2 choice groups will be preserved/);
        assert.equal(await page.locator('#recipeEditLevel').inputValue(), 'hard');
        assert.equal(await description.inputValue(), 'Keep this draft');
        assert(await page.locator('#recipeEditSaveButton').isEnabled());
        assert(await overwrite.isChecked() && await preview.isChecked());

        for (const width of [390, 320]) {
            await page.setViewportSize({width, height: 844});
            await trigger.click();
            const box = await menu.boundingBox();
            assert(box.x >= 0 && box.x + box.width <= width && box.y + box.height <= 844);
            assert(await page.locator('.recipe-edit-header-actions').evaluate(el => el.scrollWidth <= el.clientWidth));
            await page.mouse.click(2, 550);
            assert(await menu.isHidden());
        }
        assert.deepEqual(errors, []);
        console.log(JSON.stringify(calls.map(c => c.action)));
    } finally {
        await browser.close();
    }
})().catch(err => { console.error(err); process.exitCode = 1; });
"""
