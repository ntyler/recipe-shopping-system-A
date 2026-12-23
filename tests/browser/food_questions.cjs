const {chromium} = require(process.argv[1]);
const assert = require('node:assert/strict');
const base = process.argv[2];
const {master,...cookie} = JSON.parse(require('node:fs').readFileSync(0,'utf8'));
(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome'});
    const context = await browser.newContext({viewport:{width:1440,height:900},reducedMotion:'reduce'});
    // Verify exact copy content without replacing the desktop clipboard.
    await context.addInitScript(() => {
        let text;
        Object.defineProperty(navigator,'clipboard',{value:{
            writeText:async value => {text=value;},readText:async () => text
        }});
    });
    await context.addCookies([{...cookie,url:base}]);
    await context.route('**/*', route => {
        const {origin,pathname} = new URL(route.request().url());
        if (origin !== base || pathname === '/static/js/firebase-auth.js')
            return route.fulfill({contentType:'text/javascript',body:''});
        if (pathname === '/api/device-status') return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    const page = await context.newPage(), errors=[];
    page.setDefaultTimeout(10000);
    page.on('pageerror',error=>errors.push(error.stack));
    page.on('console',msg=>{if (['error','warning'].includes(msg.type())) errors.push(msg.text());});
    const shot = async name => {
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({path:process.env.RECIPE_SCREENSHOTS+'/fq-'+name+'.png'});
    };
    const button = (root,name) => root.getByRole('button',{name,exact:true});
    const dialog = page.locator('.fq-dialog[open]');
    const row = page.locator('li[data-preview-requirement-id]').filter({hasText:'Huancaína sauce'}).first();
    const bar = page.locator('#recipeFoodReview');
    const fit = async () => assert(await dialog.evaluate(d => [...d.querySelectorAll('.fq-view,fieldset,.fq-questions')]
        .every(e=>e.scrollWidth <= e.clientWidth+1)));
    const address = base + '/recipe/edit?viewer_user_id=user-a&url='+encodeURIComponent('https://example.com/dish0')+'#recipe-preview';
    try {
        if (master) {
            // The seeded tomato record references a thumbnail outside the test data root.
            await page.route('**/static/generated/tomato.png',route => route.fulfill({status:204}));
            await page.goto(base+'/admin/master-data/ingredients?sort=manual_order');
            assert.equal(await page.title(),'Ingredient');
            const record = page.locator('[data-ingredient-master-row][data-master-record-id="'+master+'"]');
            await record.locator('[data-ingredient-row-name]').click();
            await record.locator('[data-ingredient-row-alias]').click();
            const aliases = page.locator('#ingredientAliasManager');
            await aliases.getByText('Food relationships',{exact:true}).click();
            await aliases.locator('.fq-trigger').click();
            await dialog.locator('.fq-sub').getByText(/tomato/i).waitFor();
            await fit();
            await button(dialog,'Close').click();
            assert(await aliases.isVisible());
            console.log(JSON.stringify({errors,base}));
            return;
        }
        await page.goto(address);
        await row.locator('.fq-trigger').waitFor();
        await page.evaluate(()=>window.aiPantryTheme.setPreference('dark'));
        assert.equal(page.url(),address);
        assert(await page.title());
        assert.equal(await page.locator('vite-error-overlay,nextjs-portal').count(),0);
        const snapshot = () => page.evaluate(()=>recipeEditorCurrentSaveSnapshot());
        const original = await snapshot();
        assert.match(await row.locator('.fq-trigger').getAttribute('title'),/restaurant/);
        await row.locator('.fq-trigger').click();
        await dialog.getByText('Local suggestion',{exact:false}).waitFor();
        await button(dialog,'Generate with AI').click();
        await dialog.getByText('What do you use to thicken the sauce?').waitFor();
        await dialog.locator('summary').filter({hasText:'Follow-up questions'}).click();
        await button(dialog,'Copy all').click();
        await dialog.getByText('Copied to clipboard.').waitFor();
        assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),
            'What do you use to thicken the sauce?\n\nCould you share the label for any prepared mix?');
        await fit();
        await shot('desktop');
        await button(dialog,'Translate to Spanish · AI').click();
        await dialog.getByText('¿Qué usan para espesar la salsa?').waitFor();
        await page.setViewportSize({width:390,height:844});
        await page.evaluate(()=>window.aiPantryTheme.setPreference('light'));
        await dialog.evaluate(async node => {
            node.getBoundingClientRect();
            await Promise.allSettled(node.getAnimations({subtree:true}).map(a=>a.finished));
        });
        await fit();
        await shot('mobile');
        await button(dialog,'Show original').click();
        await button(dialog,'Record answer').click();
        await button(dialog,'Back').click();
        await dialog.getByText('What do you use to thicken the sauce?').waitFor();
        await button(dialog,'Close').click();
        assert.equal(await snapshot(), original);
        await page.setViewportSize({width:1440,height:900});
        await button(page.locator('.recipe-preview-heading'),'Quick Edit').click();
        await row.locator('.quick-row-tools .food-review-icon + .fq-trigger').waitFor();
        await row.scrollIntoViewIfNeeded();
        await shot('controls');
        await row.locator('.food-review-icon').click();
        const editor = page.locator('dialog.quick-ingredient[open]');
        await editor.locator('[name=ingredient]').fill('Teriyaki sauce');
        await editor.locator('.fq-trigger').click();
        await dialog.locator('.fq-sub').getByText('Teriyaki sauce').waitFor();
        await button(dialog,'Close').click();
        assert.equal(await editor.locator('[name=ingredient]').inputValue(), 'Teriyaki sauce');
        await button(editor,'Cancel').click();
        assert.equal(await snapshot(), original);
        await row.locator('.fq-trigger').click();
        await button(dialog,'Record answer').click();
        await dialog.getByLabel('Original response').fill('Our crackers contain wheat flour.');
        await dialog.getByLabel('Heard from').selectOption('chef');
        await button(dialog,'Analyze answer with AI').click();
        const check = dialog.getByLabel('Accept this detail');
        await check.waitFor();
        assert(!await check.isChecked());
        await check.check();
        await dialog.getByLabel('I reviewed',{exact:false}).check();
        await shot('review');
        await button(dialog,'Save and recheck').click();
        await dialog.getByText(/Needs review → Confirmed conflict/).waitFor();
        await shot('updated');
        await button(dialog,'Close').click();
        await page.locator('.food-review-toggle[data-status=conflict]').waitFor();
        assert.equal(await snapshot(), original);
        if (!await bar.isVisible()) await page.locator('.food-review-toggle').click();
        await button(bar,'Generate questions for this recipe').click();
        assert(!await dialog.getByLabel('Include alternatives').isChecked());
        await dialog.getByLabel('Include alternatives').check();
        await dialog.getByText(/Recorded answers/).waitFor();
        await button(dialog,'Close').click();
        await page.reload();
        await page.locator('.food-review-toggle[data-status=conflict]').waitFor();
        await row.locator('.fq-trigger').click();
        await dialog.locator('summary').filter({hasText:'Recorded answers'}).click();
        await dialog.getByText('Our crackers contain wheat flour.').waitFor();
        await button(dialog,'Close').click();
        await button(page.locator('.recipe-preview-heading'),'Back to Editor').click();
        await page.locator('[data-recipe-edit-tab=ingredients]').click();
        await page.evaluate(() => setRecipeEditIngredientView('choices',{persist:false}));
        const full = page.locator('#recipeEditIngredientViewChoices');
        await full.locator('[data-choice-finding=conflict]').first().waitFor();
        await full.locator('.fq-trigger').first().click();
        await dialog.getByText(/Recorded answers/).waitFor();
        await button(dialog,'Close').click();
        console.log(JSON.stringify({errors,base}));
    } catch(error) {
        await shot('error');
        console.error(errors,page.url(),(await page.locator('body').innerText()).slice(-800));
        throw error;
    } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
