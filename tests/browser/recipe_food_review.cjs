const {chromium} = require(process.argv[1]);
const assert = require('node:assert/strict');
const base = process.argv[2];
const {scenario,...cookie} = JSON.parse(require('node:fs').readFileSync(0,'utf8'));
(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome'});
    const page = await browser.newPage({viewport:{width:1440,height:900}, reducedMotion:'reduce'});
    const errors = [];
    page.setDefaultTimeout(7000);
    page.on('pageerror', error => errors.push(error.stack));
    await page.context().addCookies([{...cookie,url:base}]);
    await page.route('**/*', route => {
        const {origin,pathname} = new URL(route.request().url());
        if (origin !== base || pathname === '/static/js/firebase-auth.js')
            return route.fulfill({contentType:'text/javascript',body:''});
        if (pathname === '/api/device-status') return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    const shot = async name => {
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({path:process.env.RECIPE_SCREENSHOTS + '/fr-' + name + '.png'});
    };
    const panel = page.locator('dialog.quick-ingredient[open]');
    const bar = page.locator('.food-review-bar');
    const button = (root,name) => root.getByRole('button',{name,exact:true});
    try {
        await page.goto(base + '/#currentRecipeUrlLogCard');
        await page.locator('.rl-card').first().waitFor();
        await page.evaluate(() => window.aiPantryTheme.setPreference('dark'));
        await page.locator('[data-quick="review"]').click();
        assert.equal(await page.locator('.rl-card').count(),1);
        await page.locator('.rl-card [data-review]').click();
        await bar.getByText('Food Review (2)').waitFor();
        assert.equal(await page.locator('.food-review-icon:focus').count(),1);
        if (scenario) {
            const warning = page.locator('[data-food-status=review] .food-review-icon');
            const choices = page.locator('dialog.quick-choices[open]');
            const group = page.locator('.recipe-preview-choice-group');
            const head = page.locator('.recipe-preview-heading');
            const open = async () => {
                await warning.click();
                await button(panel,'Split into ingredient choices').waitFor();
                assert.equal(await panel.locator('[name=choices]:visible').count(),0);
            };
            await open();
            await shot('choices');
            if (scenario === 'keep') {
                await button(panel,'Keep original wording').click();
                await button(panel,'Review choices again').waitFor();
                await button(panel,'Done').click();
                await bar.getByText('Food Review (1)').waitFor();
            } else {
                await button(panel,'Suggest alternatives with AI').click();
                await button(panel,'Add as another choice').click();
                await choices.waitFor();
                assert.equal(await choices.locator('.bundle-item').count(),3);
                await button(choices,'Cancel').click();
                await warning.waitFor();
                assert.equal(await group.count(),0);
                await open();
                await panel.locator('[name=ingredient]').fill('1 tablespoon citric acid or 1 teaspoon lemon juice');
                await button(panel,'Use lemon juice only').waitFor();
                await button(panel,'Split into ingredient choices').click();
                await choices.locator('[data-assessment=conflict]').waitFor();
                assert.equal(await choices.locator('[data-choice-default]').last().isChecked(),true);
                assert.equal(await choices.locator('[data-choice-field=unit]').last().inputValue(),'teaspoon');
                await button(choices,'Cancel').click();
                await page.setViewportSize({width:390,height:844});
                await open();
                await button(panel,'Split into ingredient choices').click();
                await choices.locator('.food-choice-check').first().waitFor();
                assert.equal(await choices.locator('[data-choice-label]').inputValue(),'Cooking liquid');
                assert.deepEqual(await choices.locator('[data-choice-field=ingredient]').evaluateAll(nodes=>nodes.map(n=>n.value)),['fish broth','water']);
                assert.equal(await choices.locator('[data-choice-default]').first().isChecked(),true);
                assert.equal(await choices.locator('[data-choice-field=quantity]').last().inputValue(),'2');
                assert.equal(await choices.locator('[data-choice-field=unit]').last().inputValue(),'cup');
                await choices.locator('[data-choice-default]').last().check();
                await shot('split-mobile');
                assert(await choices.evaluate(el=>el.scrollWidth <= el.clientWidth+1));
                await button(choices,'Apply choices').click();
                await group.waitFor();
                await bar.getByText('Food Review (1)').waitFor();
                assert.match(await group.innerText(),/water/i);
                await page.setViewportSize({width:1440,height:900});
                await button(head,'Undo').click();
                await warning.waitFor();
                assert.equal(await group.count(),0);
                await button(head,'Redo').click();
                await group.waitFor();
                await shot('group');
            }
            await button(head,'Save Changes').click();
            await button(page,'Save Without PDF').click();
            await head.locator('[data-preview-action="edit"]:visible').waitFor();
            await page.goto(base + '/#currentRecipeUrlLogCard');
            await page.locator('.rl-card [data-review]').click();
            await bar.getByText('Food Review (1)').waitFor();
            if (scenario === 'split') {
                await group.waitFor();
                assert.match(await group.innerText(),/water/i);
            } else {
                assert.equal(await group.count(),0);
                assert.match(await page.locator('.recipe-preview-ingredients:visible').innerText(), /fish broth OR water/i);
            }
            console.log(JSON.stringify({errors}));
            return;
        }
        await shot('desktop');
        await button(bar,'Flagged only').click();
        assert.equal(await page.locator('li[data-quick-kind=ingredient]:visible').count(),2);
        await button(bar,'Next').click();
        await page.locator('[data-food-status=conflict] .food-review-icon').click();
        await button(panel,'Suggest alternatives with AI').click();
        await button(panel,'Use lemon juice').waitFor();
        assert.equal(await button(panel,'Use sodium nitrate').count(),0);
        await shot('dialog');
        await button(panel,'Use lemon juice').click();
        await button(panel,'Cancel').click();
        assert.equal(await page.locator('[data-food-status=conflict]').count(),1);
        await page.setViewportSize({width:390,height:844});
        await page.locator('[data-food-status=review] .food-review-icon').click();
        await button(panel,'Use water only').waitFor();
        await shot('mobile');
        await button(panel,'Use water only').click();
        assert.equal(await panel.locator('[name=quantity]').inputValue(),'2');
        await button(panel,'Done').click();
        await bar.getByText('Food Review (1)').waitFor();
        await button(bar,'Flagged only').click();
        await shot('resolved');
        assert.equal(await page.locator('li[data-quick-kind=ingredient]:visible').count(),3);
        await page.setViewportSize({width:1440,height:900});
        const head = page.locator('.recipe-preview-heading');
        await button(head, 'Undo').click();
        await bar.getByText('Food Review (2)').waitFor();
        await button(head, 'Redo').click();
        await bar.getByText('Food Review (1)').waitFor();

        const conflict = page.locator('[data-food-status=conflict] .food-review-icon');
        await conflict.click();
        const field = panel.locator('[name=ingredient]');
        await field.fill('lemon juice');
        await panel.locator('[name=keepOriginal]').check();
        await button(panel, 'Done').click();
        await page.locator('.recipe-preview-choice-group').waitFor();
        await page.locator('.recipe-preview-choice-group summary').click();
        const selected = page.locator('.recipe-preview-choice-option[data-selected=true]');
        assert.match(await selected.innerText(), /citric acid/);
        assert.match(await page.locator('.recipe-preview-choice-option[data-selected=false]').innerText(), /lemon juice/);
        await button(head, 'Undo').click();
        await page.locator('.recipe-preview-choice-group').waitFor({state:'detached'});
        await conflict.click();
        await field.fill('lemon juice');
        page.once('dialog', d => d.accept());
        const req = page.waitForRequest(r => r.url().endsWith('/api/recipe_preview/shopping-list'));
        await button(panel, 'Use for shopping list only').click();
        const payload = (await req).postDataJSON();
        assert.equal(payload.recipe.ingredients[2].ingredient,'lemon juice');
        await panel.waitFor({state:'hidden'});
        assert.equal(await conflict.count(), 1);
        await conflict.click();
        await field.fill('lemon juice');
        await button(panel, 'Done').click();
        await bar.getByText('No remaining food review flags').waitFor();
        await button(head,'Save Changes').click();
        await button(page,'Save Without PDF').click();
        await head.locator('[data-preview-action="edit"]:visible').waitFor();
        await page.goto(base + '/#currentRecipeUrlLogCard');
        await page.locator('[data-quick="review"] [data-total="review"]').filter({hasText:/^0$/}).waitFor();
        const clear = page.locator('.rl-chips [data-action=reset]');
        if (await clear.isVisible()) await clear.click();
        await page.locator('.rl-card').first().waitFor();
        assert.equal(await page.locator('.rl-card [data-review]:visible').count(),0);
        console.log(JSON.stringify({errors}));
    } catch (err) {
        await shot('error');
        console.error(errors, page.url(), (await page.locator('body').innerText()).slice(-680));
        throw err;
    } finally {
        await browser.close();
    }
})().catch(err => { console.error(err); process.exitCode = 1; });
