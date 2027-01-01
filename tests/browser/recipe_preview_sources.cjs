const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require('node:assert/strict');
const base = process.argv[2], screens = process.env.AI_PANTRY_SOURCE_SCREENSHOTS;

(async () => {
    // Playwright normally hides the scrollbars whose dimensions we need to exercise.
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome',
        ignoreDefaultArgs:['--hide-scrollbars']});
    const errors = [];
    async function newPage(options) {
        const page = await browser.newPage(options);
        await page.addInitScript(() => {
            let text;
            Object.defineProperty(navigator,'clipboard',{value:{
                writeText:async value => {text=value;},readText:async () => text
            }});
        });
        page.setDefaultTimeout(10000);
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
        return page;
    }
    const page = await newPage({viewport:{width:1920,height:914}});
    const preview = page.locator('#recipePreviewPage');
    const drawer = page.locator('#recipePreviewSourceDrawer');
    const panel = page.locator('#recipeEditPanelSourceInformation');
    const button = (name, root=drawer) => root.getByRole('button', {name,exact:true});
    const link = name => drawer.getByRole('link',{name,exact:true});
    const ready = () => preview.locator('.recipe-preview-card[aria-busy=false]').waitFor();
    async function render(name, root=preview) {
        const next = page.waitForResponse(r => r.url() === base + '/api/recipe_preview');
        if (['Undo','Redo'].includes(name)) await page.locator('[data-history-step='+name.toLowerCase()+']').click();
        else await button(name,root).click();
        assert((await next).ok());
        await ready();
    }
    const sourceButton = button('Links & PDFs',preview);
    const sourceHelp = preview.locator('#recipePreviewSourceHelp');
    const open = async (caption='Links & PDFs') => {
        await button(caption,preview).click();
        await page.getByRole('dialog',{name:'Links & PDFs',exact:true}).waitFor();
        assert(await sourceHelp.isHidden());
        await drawer.evaluate(el => Promise.all(el.getAnimations().map(a => a.finished)));
        assert(await drawer.evaluate(el => el.matches(':modal') && el.contains(document.activeElement)));
    };
    const shot = async name => {
        if (screens) await page.screenshot({path:screens + '/' + name + '.png',animations:'disabled'});
    };
    const snapshot = () => page.evaluate(() => recipeEditorCurrentSaveSnapshot());
    const layout = () => page.evaluate(() => {
        const content = document.getElementById('appContent');
        const targets = ['.app-sidebar','.app-topbar','.app-mobile-bottom-nav','.app-mobile-nav-link',
            '#appContent','.recipe-preview-heading',
            '.recipe-preview-actions','.recipe-preview-options','.recipe-preview-card','.recipe-preview-photo',
            '.recipe-preview-summary h1','.preview-source-details','[data-preview-metric]',
            '.recipe-preview-ingredients','.recipe-preview-equipment','.recipe-preview-instructions',
            '.recipe-preview-nutrition','.recipe-preview-actions button','.recipe-task-check'];
        const rects = {};
        for (const selector of targets) {
            rects[selector] = Array.from(document.querySelectorAll(selector), node => {
                const {x,y,width,height} = node.getBoundingClientRect();
                return [x,y,width,height];
            });
        }
        for (const node of [document.documentElement,content]) {
            if (node.scrollWidth > node.clientWidth) throw Error('Horizontal overflow on ' + node.tagName);
        }
        return {contentWidth:content.clientWidth,
            scroll:[window.scrollX,window.scrollY,content.scrollLeft,content.scrollTop],rects};
    });
    const content = page.locator('#appContent');
    const tip = drawer.getByRole('tooltip');
    const help = name => button('About ' + name);
    async function checkHelp() {
        const source = help('Source URL'), pdf = help('Generated Recipe PDF');
        const positions = () => drawer.locator('.recipe-edit-document-row').evaluateAll(rows =>
            rows.map(row => row.getBoundingClientRect().toJSON()));
        const before = await positions();
        const writes = [];
        const watch = request => {
            if (request.method() !== 'GET') writes.push(request.url());
        };
        page.on('request',watch);
        assert.equal(await drawer.locator('.source-help:visible').count(),5);
        assert.equal(await tip.count(),0);
        await source.hover();
        assert.match(await tip.textContent(), /webpage saved as the source/);
        assert.equal(await source.getAttribute('aria-describedby'), await tip.getAttribute('id'));
        await tip.hover();
        await drawer.locator('header').hover();
        await tip.waitFor({state:'hidden'});
        await source.hover();
        await page.keyboard.press('Escape');
        assert.equal(await tip.count(),0);
        assert(await drawer.isVisible());
        await source.click();
        await drawer.locator('header').hover();
        assert.equal(await source.getAttribute('aria-expanded'),'true');
        await source.click();
        assert.equal(await tip.count(),0);
        await pdf.focus();
        assert.match(await tip.textContent(), /printable PDF/);
        await page.keyboard.press('Enter');
        await drawer.locator('header').hover();
        if (screens) await drawer.screenshot({path:screens + '/desktop-tooltip.png',animations:'disabled'});
        await page.keyboard.press('Escape');
        assert.equal(await tip.count(),0);
        assert(await drawer.isVisible());
        assert(await pdf.evaluate(node => node === document.activeElement));
        await page.keyboard.press('Space');
        assert.equal(await tip.count(),1);
        assert.deepEqual(await positions(),before);
        await drawer.locator('header').click();
        assert.equal(await tip.count(),0);
        await help('Source Menu URL').hover();
        assert.match(await tip.textContent(), /restaurant website/);
        await help('Source PDF').focus();
        assert.match(await tip.textContent(), /reference document/);
        await help('Menu Item URL').focus();
        assert.match(await tip.textContent(), /full menu/);
        await page.keyboard.press('Escape');
        page.off('request',watch);
        assert.deepEqual(writes,[]);
    }
    const checkOverlay = async (width,height,{testScroll=false,fits=false}={}) => {
        await page.setViewportSize({width,height});
        await sourceButton.scrollIntoViewIfNeeded();
        // The mobile options panel animates when crossing the desktop breakpoint.
        await preview.locator('#recipePreviewOptions').evaluate(el =>
            Promise.allSettled(el.getAnimations().map(animation => animation.finished)));
        if (fits) {
            // Size the no-scroll case to the actual recipe, including its responsive content.
            const overflow = await content.evaluate(el => el.scrollHeight - el.clientHeight);
            if (overflow > 0) await page.setViewportSize({width, height:height + overflow + 32});
        }
        // On phones the fixed bottom bar can cover an otherwise in-viewport button.
        // Establish the pre-open position after bringing the trigger clear of it.
        if (width <= 600) await sourceButton.evaluate(el =>
            el.scrollIntoView({block:'center',behavior:'instant'}));
        const before = await layout();
        if (fits) assert(await content.evaluate(el => el.scrollHeight === el.clientHeight));
        await open();
        assert.deepEqual(await layout(),before);
        assert.equal(await content.evaluate(el => getComputedStyle(el).overflowY),'hidden');
        const box = await drawer.boundingBox();
        assert.equal(box.x + box.width,width);
        assert.equal(box.width,width <= 600 ? width : 460);
        if (testScroll) {
            await page.mouse.move(600,400);
            await page.mouse.wheel(0,150);
            await drawer.locator('#recipePreviewSourceContent').hover();
            await page.mouse.wheel(0,150);
            await page.waitForFunction(() => document.getElementById('recipePreviewSourceContent').scrollTop > 0);
            assert.deepEqual(await layout(),before);
            await page.mouse.click(600,400);
        } else await button('Done').click();
        await drawer.waitFor({state:'hidden'});
        assert.deepEqual(await layout(),before);
        assert.equal(await content.evaluate(el => getComputedStyle(el).overflowY),'auto');
        if (testScroll) {
            await page.mouse.wheel(0,150);
            await page.waitForFunction(y => document.getElementById('appContent').scrollTop > y,before.scroll[3]);
            await content.evaluate(el => {el.scrollTop=0;});
        }
    };
    const editLink = async (name, value) => {
        await button(name).click();
        const input = drawer.getByRole('textbox',{name:'Source URL', exact:true});
        await input.fill(value);
        await input.press('Enter');
    };
    async function checkSharedLinks() {
        const phone = await newPage({viewport:{width:390,height:844},hasTouch:true});
        const modal = phone.locator('#recipePreviewSourceDrawer');
        const body = modal.locator('#recipePreviewSourceContent');
        const popover = modal.getByRole('tooltip');
        const about = name => button('About ' + name, modal);
        async function load(kind) {
            await phone.goto(base + '/start/' + kind);
            await phone.evaluate(() => window.aiPantryTheme.setPreference('light'));
            const trigger = button('Links & PDFs',phone.locator('#recipePreviewPage'));
            const help = phone.locator('#recipePreviewSourceHelp');
            if (kind === 'shared') {
                await trigger.scrollIntoViewIfNeeded();
                await trigger.dispatchEvent('pointerdown',{pointerType:'touch'});
                await help.waitFor({timeout:2500});
                await trigger.dispatchEvent('pointerup',{pointerType:'touch'});
                await trigger.dispatchEvent('click',{detail:1});
                assert(await modal.isHidden());
                const box = await help.boundingBox();
                assert(box.x >= 0 && box.x + box.width <= 390 && box.y >= 0 && box.y + box.height <= 844);
                if (screens) await phone.screenshot({path:screens + '/mobile-source-help.png',animations:'disabled'});
            }
            await trigger.tap();
            await modal.waitFor();
            assert(await help.isHidden());
            await modal.evaluate(el => Promise.all(el.getAnimations().map(a => a.finished)));
            assert(await body.evaluate(el => el.scrollWidth === el.clientWidth));
        }
        await load('shared');
        if (screens) await phone.screenshot({path:screens + '/mobile-drawer.png',animations:'disabled'});
        const caption = 'Source URL & Menu Item';
        const combined = about(caption);
        assert.equal(await modal.locator('[data-document-kind=url]:visible').count(),2);
        assert(await about('Source PDF').isVisible());
        assert(await about('Generated Recipe PDF').isHidden());
        await combined.tap();
        assert.match(await popover.textContent(), /recipe source and the link for this dish/);
        if (screens) await phone.screenshot({path:screens + '/mobile-tooltip.png',animations:'disabled'});
        await combined.tap();
        assert.equal(await popover.count(),0);
        await combined.tap();
        await modal.locator('header').tap();
        assert.equal(await popover.count(),0);
        const href = await modal.getByRole('link',{name:'Open ' + caption}).getAttribute('href');
        assert.match(href,/item=a+#soup$/);
        await button('Copy ' + caption,modal).tap();
        assert.equal(await phone.evaluate(() => navigator.clipboard.readText()),href);
        await phone.setViewportSize({width:320,height:540});
        await about('Source PDF').tap();
        const box = await popover.boundingBox();
        assert(box.x >= 0 && box.x + box.width <= 320 && box.y >= 0 && box.y + box.height <= 540);
        assert(await body.evaluate(el => el.scrollWidth === el.clientWidth));
        await body.evaluate(el => {el.scrollTop=0;});
        await popover.waitFor({state:'hidden'});
        await button('Edit Sources',modal).tap();
        await button('Edit Source URL',modal).waitFor();
        assert.equal(await modal.locator('[data-document-kind=url]:visible').count(),3);
        for (const name of ['Source URL','Menu Item URL']) {
            assert(await about(name).isVisible());
            assert.equal(await modal.getByRole('link',{name:'Open ' + name,exact:true}).getAttribute('href'),href);
        }
        await button('Done',modal).tap();
        await modal.waitFor({state:'hidden'});
        await load('same');
        assert.equal(await modal.locator('[data-document-kind=url]:visible').count(),1);
        assert.equal(await modal.locator('[data-document-logical-kind]:visible').count(),0);
        await about('Source URL, Menu & Menu Item').tap();
        assert.match(await popover.textContent(),/recipe source, the restaurant menu link, and the link for this dish/);
        await button('Done',modal).tap();
        await modal.waitFor({state:'hidden'});
        await load('separate');
        // These destinations have the same shortened display text but differ in their fragments.
        assert(await about('Source URL').isVisible());
        assert(await about('Menu Item URL').isVisible());
        assert(await about('Source PDF').isHidden());
        assert(await about('Generated Recipe PDF').isVisible());
        await phone.close();
    }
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
        const sourceLine = preview.locator('.recipe-preview-source');
        const direct = button('Pisco Mar',sourceLine);
        assert.match(await sourceLine.innerText(), /Restaurant:\s*Pisco Mar/);
        assert.equal(await direct.getAttribute('aria-haspopup'), 'dialog');
        assert.equal(await sourceLine.locator('.preview-source-web a').getAttribute('href'),
            'https://fromtherestaurant.com/pisco-mar/menu/9546-Allisonville-Rd');
        await direct.press('Enter');
        const sourceModal = page.locator('[data-restaurant-edit-modal]');
        await sourceModal.waitFor();
        assert(await drawer.isHidden());
        assert.equal(page.context().pages().length,1);
        assert.equal(await sourceModal.locator('[data-restaurant-edit-field=restaurant_name]').inputValue(),'Pisco Mar');
        const master = sourceModal.getByRole('link',{name:'Open in Master Data'});
        assert.equal(await master.getAttribute('target'), '_blank');
        const masterHref = await master.getAttribute('href');
        const [directory] = await Promise.all([page.waitForEvent('popup'), master.click()]);
        try {
            const modal = directory.locator('[data-restaurant-master] [data-restaurant-edit-field="restaurant_name"]:visible');
            await modal.waitFor({timeout:10000});
            assert.equal(await modal.inputValue(), 'Pisco Mar');
            const destination = new URL(directory.url());
            assert.equal(destination.pathname, '/admin/master-data/restaurant-sources');
            assert.equal(destination.searchParams.get('edit_restaurant_id'), 'pisco');
        } finally {
            await directory.close();
        }
        await page.keyboard.press('Escape');
        await sourceModal.waitFor({state:'hidden'});
        assert(await direct.evaluate(el=>document.activeElement===el));
        assert.equal(await snapshot(), draft);
        assert(await drawer.isHidden());
        assert.equal(await panel.locator('[data-restaurant-field=name] a').getAttribute('href'),
            masterHref);
        assert.equal(await page.locator('vite-error-overlay, nextjs-portal').count(),0);
        await page.evaluate(() => document.fonts.ready);
        const before = await layout();
        await shot('before');
        assert.equal(await sourceButton.getAttribute('aria-describedby'),'recipePreviewSourceHelp');
        assert.equal(await sourceButton.getAttribute('title'),null);
        assert.equal(await sourceButton.locator('.recipe-edit-inline-icon-info').count(),1);
        await sourceButton.hover();
        await sourceHelp.waitFor();
        assert.equal(await sourceHelp.textContent(),
            'View restaurant information, original source links, menu documents, and generated recipe PDFs.');
        assert.deepEqual(await layout(),before);
        if (screens) {
            const {x,y} = await sourceButton.boundingBox();
            await page.screenshot({path:screens + '/source-help.png',animations:'disabled',
                clip:{x:x-275,y:y-60,width:585,height:195}});
        }
        await page.mouse.move(0,0);
        await sourceHelp.waitFor({state:'hidden'});
        await sourceButton.press('Shift+Tab');
        await page.keyboard.press('Tab');
        await sourceHelp.waitFor();
        await page.keyboard.press('Escape');
        assert(await sourceHelp.isHidden() && await preview.isVisible());
        await page.keyboard.press('Shift+Tab');
        await page.keyboard.press('Tab');
        await sourceHelp.waitFor();
        await page.keyboard.press('Shift+Tab');
        assert(await sourceHelp.isHidden());
        await sourceButton.hover();
        await sourceHelp.waitFor();
        await open();
        await shot('open');
        if (screens) await drawer.screenshot({path:screens + '/desktop-drawer.png',animations:'disabled'});
        await checkHelp();
        assert.deepEqual(await layout(),before);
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
        assert.equal(await panel.locator('.source-help').count(),0);
        await shot('after');
        assert.deepEqual(await layout(),before);
        assert(await sourceButton.evaluate(el => el === document.activeElement));
        assert(await sourceHelp.isHidden());
        await sourceButton.hover();
        await sourceHelp.waitFor();
        await page.mouse.move(0,0);
        await sourceHelp.waitFor({state:'hidden'});
        assert.equal(await snapshot(),draft);
        await checkSharedLinks();
        await checkOverlay(1366,640,{testScroll:true});
        await checkOverlay(1440,2000,{fits:true});
        await page.evaluate(() => window.aiPantryTheme.setPreference('light'));
        await checkOverlay(820,844);
        await checkOverlay(390,844);
        await page.evaluate(() => window.aiPantryTheme.setPreference('dark'));
        await page.setViewportSize({width:1920,height:914});
        await content.evaluate(el => {el.scrollTop=0;});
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
            errors.push('Links & PDFs started a publication');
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
        await content.evaluate(el => {el.scrollTop=80;});
        const scrolled = await layout();
        assert(scrolled.scroll[3] > 0);
        await open();
        assert.deepEqual(await layout(),scrolled);
        await drawer.locator('.recipe-edit-source-documents-advanced summary').click();
        assert(await button('Refresh Source PDF cloud upload').isEnabled());
        await drawer.locator('.recipe-edit-source-documents-advanced summary').click();
        await button('Done').click();
        await drawer.waitFor({state:'hidden'});
        assert.deepEqual(await layout(),scrolled);
        await content.evaluate(el => {el.scrollTop=0;});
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
        await button('Close Links & PDFs').click();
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
        assert(await sourceLine.locator('.recipe-restaurant-master').isHidden());
        assert.match(await sourceLine.innerText(), /Restaurant:\s*Pisco Mar/);
        assert(await sourceLine.locator('.preview-source-web a').isVisible());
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
        const cafe = button('Garden Cafe',sourceLine);
        await cafe.waitFor();
        await cafe.click();
        await preview.locator('#recipePreviewStatus').filter({hasText:/Save or undo/}).waitFor();
        assert(await sourceModal.isHidden());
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
        assert.match(await preview.locator('.preview-source-web a').innerText(),/fromtherestaurant/);
        await render('Redo');
        assert.match(await preview.locator('.preview-source-web a').innerText(),/example.test/);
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
        await button('Pisco Mar Kitchen',sourceLine).waitFor();
        await page.goto(base + '/start/manual');
        await ready();
        await button('Add Source',preview).hover();
        await sourceHelp.waitFor();
        assert.equal(await sourceHelp.textContent(),
            'Add source links, restaurant information, or reference documents to this recipe.');
        await open('Add Source');
        await drawer.getByText('No source has been added to this recipe yet.').waitFor();
        assert.equal(await drawer.locator('.source-help:visible').count(),0);
        await button('Add Source URL').waitFor();
        await shot('empty');
        assert.equal(await drawer.locator('[data-document-open]:visible').count(),0);
        await editLink('Add Source URL','https://example.test/by-hand');
        await render('Done',drawer);
        await sourceButton.waitFor();
        assert.equal(await preview.locator('.preview-source-details').count(),1);
        assert.match(await sourceHelp.textContent(), /View restaurant information/);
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
