const {chromium} = require(process.argv[1]);
const assert = require('node:assert/strict');
const base = process.argv[2], screens = process.env.AI_PANTRY_SOURCE_SCREENSHOTS;

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome'});
    const page = await browser.newPage({viewport:{width:1920,height:914}, permissions:['clipboard-read','clipboard-write']});
    page.setDefaultTimeout(10000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    page.on('console', msg => {
        if (['error','warning'].includes(msg.type())) errors.push(msg.text());
    });
    await page.context().route('**/*', route => {
        const {origin,pathname} = new URL(route.request().url());
        if (origin !== base || pathname === '/static/js/firebase-auth.js') return route.fulfill({body:''});
        if (pathname === '/api/device-status') return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    const preview = page.locator('#recipePreviewPage');
    const drawer = page.locator('#recipePreviewSourceDrawer');
    const panel = page.locator('#recipeEditPanelSourceInformation');
    const button = (name, root=drawer) => root.getByRole('button', {name,exact:true});
    const link = name => drawer.getByRole('link',{name,exact:true});
    const ready = () => preview.locator('.recipe-preview-card[aria-busy=false]').waitFor();
    async function render(name, root=preview) {
        const next = page.waitForResponse(r => r.url() === base + '/api/recipe_preview');
        await button(name,root).click();
        assert((await next).ok());
        await ready();
    }
    const open = async (caption='Source Details') => {
        await button(caption,preview).click();
        await drawer.waitFor();
        await drawer.evaluate(el => Promise.all(el.getAnimations().map(a => a.finished)));
        assert(await drawer.evaluate(el => el.matches(':modal') && el.contains(document.activeElement)));
    };
    const shot = async name => {
        if (screens) await page.screenshot({path:screens + '/' + name + '.png',animations:'disabled'});
    };
    const snapshot = () => page.evaluate(() => recipeEditorCurrentSaveSnapshot());
    const editLink = async (name, value) => {
        await button(name).click();
        const input = drawer.getByRole('textbox',{name:'Source URL', exact:true});
        await input.fill(value);
        await input.press('Enter');
    };
    try {
        await page.goto(base + '/start/menu#recipe-editor');
        await page.evaluate(() => window.aiPantryTheme.setPreference('dark'));
        await page.locator('#recipeEditIngredientCount').filter({hasText:/\(4\)/}).waitFor();
        await page.locator('[data-recipe-edit-tab=recipeinformation]').click();
        await page.locator('#recipeEditDescription').fill('Tender potatoes served with a creamy, mildly spicy huancaína cheese sauce.');
        const draft = await snapshot();
        await render('Preview Recipe',page);
        assert.match(page.url(), /recipe\/edit.*#recipe-preview/);
        assert.match(await page.title(), /Papas/);
        assert.equal(await page.locator('vite-error-overlay, nextjs-portal').count(),0);
        await open();
        assert.equal(await drawer.locator('[data-restaurant-field=name]').textContent(),'Pisco Mar');
        assert.match(await drawer.locator('[data-restaurant-detail-row=phone]').getAttribute('href'),/^tel:317/);
        assert.match(await drawer.locator('[data-restaurant-action=map]').getAttribute('href'),/Allisonville/);
        assert.equal(await drawer.locator('[data-restaurant-rating] .is-filled').count(),3);
        assert(await button('Edit Source URL').isHidden());
        for (const field of ['Source URL','Source Menu URL','Menu Item URL']) {
            const anchor = link('Open ' + field);
            assert.equal(await anchor.getAttribute('target'),'_blank');
            await button('Copy ' + field).click();
            assert.equal(await page.evaluate(() => navigator.clipboard.readText()), await anchor.getAttribute('href'));
        }
        await page.keyboard.press('Escape');
        await drawer.waitFor({state:'hidden'});
        assert(await button('Source Details',preview).evaluate(el => el === document.activeElement));
        assert.equal(await snapshot(),draft);
        await open();
        const [sourceTab] = await Promise.all([page.waitForEvent('popup'), link('Open Source PDF').click()]);
        await sourceTab.waitForURL(/recipe_archive_pdf/, {waitUntil:'commit'});
        await sourceTab.close();
        for (const name of ['Source PDF','Generated Recipe PDF']) {
            const [download] = await Promise.all([page.waitForEvent('download'), link('Download ' + name).click()]);
            assert.equal(await download.failure(),null);
            assert.match(download.suggestedFilename(),/\.pdf$/);
        }
        // Opening the generated PDF only resolves the previously verified link.
        await page.route(base + '/pdfs/publication', route => {
            errors.push('Source Details started a publication');
            return route.abort();
        });
        await page.route(base + '/pdfs/publication/link', route => {
            assert.match(route.request().postDataJSON().url,/fromtherestaurant/);
            return route.fulfill({json:{ok:true, reused:true, public_url:'https://cdn.example.test/recipe.pdf'}});
        });
        const [recipeTab] = await Promise.all([page.waitForEvent('popup'), link('Open Generated Recipe PDF').click()]);
        await recipeTab.waitForURL('https://cdn.example.test/recipe.pdf',{waitUntil:'commit'});
        await recipeTab.close();
        await button('Done').click();
        await drawer.waitFor({state:'hidden'});
        await render('Quick Edit');
        await shot('desktop-closed');
        await open();
        assert.equal(await button('Edit Source URL').evaluate(el => getComputedStyle(el).opacity), '1');
        await shot('desktop-open');
        await button('Done').click();
        await drawer.waitFor({state:'hidden'});
        const beforeScroll = await page.locator('#appContent').evaluate(el => (el.scrollTop = 80,el.scrollTop));
        await open();
        await drawer.locator('.recipe-edit-source-documents-advanced summary').click();
        assert(await button('Refresh Source PDF cloud upload').isEnabled());
        await drawer.locator('.recipe-edit-source-documents-advanced summary').click();
        await button('Done').click();
        await drawer.waitFor({state:'hidden'});
        assert.equal(await page.locator('#appContent').evaluate(el => el.scrollTop),beforeScroll);
        await page.locator('#appContent').evaluate(el => el.scrollTop = 0);
        await open();
        for (const width of [820,390,320]) {
            await page.setViewportSize({width,height:844});
            const box = await drawer.boundingBox();
            assert.equal(box.width,width < 600 ? width : 460);
            assert.equal(box.x + box.width,width);
            assert(await drawer.locator('#recipePreviewSourceContent').evaluate(el => el.scrollWidth <= el.clientWidth));
            if (width === 390) {
                await shot('mobile-open');
                await link('Download Generated Recipe PDF').scrollIntoViewIfNeeded();
                await shot('mobile-documents');
            }
        }
        await button('Close Source Information').click();
        await page.mouse.move(10,400);
        await drawer.waitFor({state:'hidden'});
        await page.setViewportSize({width:390,height:844});
        await page.locator('#appContent').evaluate(el => el.scrollTop = 0);
        await shot('mobile-closed');
        await page.setViewportSize({width:1440,height:940});
        await open();
        await page.emulateMedia({media:'print'});
        assert(await drawer.isHidden());
        assert(await preview.locator('.preview-source-details').isHidden());
        await page.emulateMedia({media:'screen'});
        await page.mouse.click(50,300);
        await drawer.waitFor({state:'hidden'});
        await open();
        await button('Edit').click();
        await page.locator('[data-restaurant-edit-modal]').waitFor();
        await page.keyboard.press('Escape');
        await page.locator('[data-restaurant-edit-modal]').waitFor({state:'hidden'});
        assert(await drawer.isVisible());
        await button('Change restaurant').click();
        await button('Garden Cafe').click();
        await button('More actions for Source PDF').click();
        await button('Rename · Source PDF').click();
        await drawer.getByRole('textbox').fill('temporary');
        await page.keyboard.press('Enter');
        await render('Done',drawer);
        await preview.getByText('Garden Cafe',{exact:true}).waitFor();
        await render('Cancel');
        assert.equal(await snapshot(),draft);
        await open();
        assert(await drawer.getByText('pisco-mar-menu.pdf',{exact:true}).isVisible());
        await render('Edit Sources',drawer);
        await editLink('Edit Source URL','file:///invalid');
        assert(await drawer.locator('[aria-invalid=true]').isVisible());
        await page.keyboard.press('Escape');
        assert(await drawer.isVisible());
        await editLink('Edit Source URL','https://example.test/new-source');
        await render('Done',drawer);
        await render('Undo');
        assert.match(await preview.locator('.recipe-preview-source a').innerText(),/fromtherestaurant/);
        await render('Redo');
        assert.match(await preview.locator('.recipe-preview-source a').innerText(),/example.test/);
        await open();
        await button('More actions for Source PDF').click();
        await button('Rename · Source PDF').click();
        await drawer.getByRole('textbox').fill('original-menu');
        await button('Apply Source PDF filename').click();
        await render('Done',drawer);
        await render('Save Changes');
        await page.reload();
        await ready();
        await open();
        assert.equal(await link('Open Source URL').getAttribute('href'),'https://example.test/new-source');
        assert(await drawer.getByText('original-menu.pdf',{exact:true}).isVisible());
        await button('Done').click();
        await drawer.waitFor({state:'hidden'});
        await button('Back to Editor',preview).click();
        await page.locator('[data-recipe-edit-tab=sourceinformation]').click();
        assert(await panel.getByText('original-menu.pdf',{exact:true}).isVisible());
        assert.equal(await panel.getByRole('link',{name:'Open Source URL'}).getAttribute('href'),'https://example.test/new-source');
        await render('Preview Recipe',page);
        await render('Quick Edit');
        await open();
        await button('Edit').click();
        const restaurant = page.locator('[data-restaurant-edit-modal]');
        await restaurant.locator('[data-restaurant-edit-field=restaurant_name]').fill('Pisco Mar Kitchen');
        await restaurant.locator('[data-restaurant-edit-save]').click();
        await restaurant.waitFor({state:'hidden'});
        page.once('dialog', dialog => dialog.accept());
        await button('Remove restaurant association').click();
        await button('Undo restaurant change').waitFor();
        await render('Done',drawer);
        await render('Cancel');
        await preview.getByText('Pisco Mar Kitchen',{exact:true}).waitFor();
        await page.goto(base + '/start/manual');
        await ready();
        await open('Add Source');
        await drawer.getByText('No source has been added to this recipe yet.').waitFor();
        await button('Add Source URL').waitFor();
        await shot('empty');
        assert.equal(await drawer.locator('[data-document-open]:visible').count(),0);
        await editLink('Add Source URL','https://example.test/by-hand');
        await render('Done',drawer);
        await button('Save Changes',preview).click();
        await render('Save Without PDF',page);
        console.log(JSON.stringify(errors));
    } catch (error) {
        await shot('failure');
        console.error(page.url(), errors, await page.locator('#recipePreviewStatus').textContent({timeout:1000}).catch(() => ''));
        throw error;
    } finally {
        await browser.close();
    }
})().catch(err => {console.error(err); process.exit(1);});
