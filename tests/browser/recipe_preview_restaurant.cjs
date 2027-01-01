const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require('node:assert/strict');
const fs = require('node:fs');
const base = process.argv[2], folder = process.env.AI_PANTRY_SOURCE_SCREENSHOTS;

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome'});
    const context = await browser.newContext({viewport:{width:1440,height:940}});
    const page = await context.newPage();
    page.setDefaultTimeout(8000);
    const errors = [], measurements = [], writes = [];
    let details = 0, directories = 0;
    page.on('pageerror', error => errors.push(error.message));
    page.on('console', msg => {
        if (['warning','error'].includes(msg.type())) errors.push(msg.text());
    });
    await context.route('**/*', route => {
        const request = route.request();
        const {origin,pathname} = new URL(request.url());
        if (origin!==base || pathname==='/static/js/firebase-auth.js') return route.fulfill({body:''});
        if (pathname==='/api/device-status') return route.fulfill({json:{ok:true}});
        if (pathname==='/api/recipe/restaurants') ++directories;
        if (pathname==='/api/master-data/restaurant-sources') {
            if (request.method()==='GET') ++directories;
            else if (request.postDataJSON().action==='detail') ++details;
            else writes.push(request.postDataJSON());
        }
        if (pathname==='/api/recipe/restaurant-source') writes.push(request.postDataJSON());
        return route.continue();
    });
    const preview = page.locator('#recipePreviewPage');
    const modal = page.locator('[data-restaurant-edit-modal]');
    const name = modal.locator('[data-restaurant-edit-field=restaurant_name]');
    const save = modal.locator('[data-restaurant-edit-save]');
    const direct = preview.locator('.preview-source-restaurant button.recipe-restaurant-master');
    const drawer = page.locator('#recipePreviewSourceDrawer');
    const button = (label,root=preview) => root.getByRole('button',{name:label,exact:true});
    const ready = () => preview.locator('.recipe-preview-card[aria-busy=false]').waitFor();
    const description = () => page.locator('#recipeEditDescription').inputValue();
    const top = () => page.locator('#appContent').evaluate(el=>el.scrollTop);
    const capture = async file => {
        if (folder) await page.screenshot({path:folder+'/restaurant-'+file+'.png',animations:'disabled'});
    };
    try {
        await page.goto(base+'/start/menu#recipe-preview');
        await ready();
        await page.evaluate(()=>window.aiPantryTheme.setPreference('dark'));
        assert.equal(new URL(page.url()).pathname,'/recipe/edit');
        assert.match(await page.title(),/Papas/);
        assert.equal(await direct.innerText(),'Pisco Mar');
        assert.equal(await page.locator('vite-error-overlay,nextjs-portal').count(),0);
        await page.evaluate(()=>{
            document.addEventListener('click',event=>{
                if (event.target.closest('.recipe-preview-source .recipe-restaurant-master')) window.clickedAt=performance.now();
            },true);
        });
        for (const [width,height] of [[1440,940],[360,740],[390,844],[430,932],[768,1024],[1024,768],[1920,1080]]) {
            await page.setViewportSize({width,height});
            await direct.scrollIntoViewIfNeeded();
            await page.evaluate(()=>window.aiPantryTheme.setPreference(innerWidth===768?'light':'dark'));
            if (width===1440) await capture('summary');
            const scroll = await top();
            const count = details;
            if (width===360) await direct.evaluate(el=>{ el.click(); el.click(); });
            else await direct.click();
            await modal.waitFor();
            const elapsed = await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>
                requestAnimationFrame(()=>resolve(performance.now()-window.clickedAt)))));
            assert.equal(details,count+1);
            assert.equal(directories,0);
            assert.equal(await name.inputValue(),'Pisco Mar');
            assert(await drawer.isHidden());
            assert.equal(page.context().pages().length,1);
            assert(await button('Quick Edit').isVisible());
            await modal.locator('[data-restaurant-usage-note]').filter({hasText:/all 3 linked recipes/}).waitFor();
            const geometry = await modal.evaluate(el=>{
                const form = el.querySelector('[data-restaurant-edit-form]');
                const save = el.querySelector('[data-restaurant-edit-save]').getBoundingClientRect();
                return {overflow:form.scrollWidth-form.clientWidth, bottom:save.bottom,right:save.right};
            });
            assert(geometry.overflow<=1 && geometry.right<=width && geometry.bottom<=height,JSON.stringify(geometry));
            measurements.push({width,height,elapsed,...geometry});
            if ([1440,390,768].includes(width)) await capture(String(width));
            await page.keyboard.press('Escape');
            await modal.waitFor({state:'hidden'});
            assert(await direct.evaluate(el=>el===document.activeElement));
            assert.equal(await top(),scroll);
        }
        if (folder) fs.writeFileSync(folder+'/restaurant-qa.json',JSON.stringify({base,title:await page.title(),measurements,errors}));
        const original = await description();
        await direct.click();
        await modal.waitFor();
        const url = new URL(await modal.getByRole('link',{name:'Open in Master Data'}).getAttribute('href'),base);
        url.searchParams.delete('edit_restaurant_id');
        const directory = await context.newPage();
        directory.setDefaultTimeout(8000);
        directory.on('pageerror',error=>errors.push(error.message));
        await directory.goto(url.href);
        await button('Edit Pisco Mar',directory).waitFor();
        await page.bringToFront();
        await name.fill('Pisco Mar Norte');
        await save.click();
        await modal.waitFor({state:'hidden'});
        assert.equal(await direct.innerText(),'Pisco Mar Norte');
        assert(await button('Quick Edit').isVisible());
        assert.equal(await description(),original);
        assert.equal(await page.locator('#recipeEditForm').getAttribute('data-recipe-edit-dirty'),'false');
        await directory.bringToFront();
        await button('Edit Pisco Mar Norte',directory).waitFor();
        await directory.close();
        await page.bringToFront();
        await button('Quick Edit').click();
        const inline = preview.locator('.quick-inline');
        await button('Edit Description').click();
        await inline.fill('Unsubmitted draft');
        await inline.press('Control+Enter');
        await ready();
        const undo = page.locator('[data-history-step=undo]');
        const redo = page.locator('[data-history-step=redo]');
        const pencil = button('Edit restaurant source');
        const label = await undo.getAttribute('title');
        assert.match(label,/Description/);
        await pencil.click();
        await modal.waitFor();
        assert.equal(await name.inputValue(),'Pisco Mar Norte');
        await name.fill('Discard me');
        page.once('dialog', d=>d.accept());
        await button('Cancel',modal).click();
        await modal.waitFor({state:'hidden'});
        assert(await pencil.evaluate(el=>el===document.activeElement));
        assert.equal(await direct.innerText(),'Pisco Mar Norte');
        assert.equal(await description(),'Unsubmitted draft');
        await capture('quick');
        if (folder) await preview.locator('.recipe-preview-source').screenshot({
            path:folder+'/restaurant-controls.png', animations:'disabled'
        });
        const scroll = await top();
        await direct.press('Space');
        await name.fill('Pisco Mar Centro');
        await save.click();
        await modal.waitFor({state:'hidden'});
        assert.equal(await top(),scroll);
        assert.equal(await direct.innerText(),'Pisco Mar Centro');
        assert.equal(await description(),'Unsubmitted draft');
        assert.equal(await undo.getAttribute('title'),label);
        assert.equal(writes.length,2);
        for (const body of writes) {
            assert.equal(body.action,'edit');
            assert.equal(body.id,'pisco');
            assert(!('source_menu_url' in body.values || 'menu_item_url' in body.values));
        }
        await undo.click();
        await ready();
        assert.equal(await description(),original);
        assert.equal(await direct.innerText(),'Pisco Mar Centro');
        await redo.click();
        await ready();
        assert.equal(await description(),'Unsubmitted draft');
        await button('Links & PDFs').click();
        await drawer.waitFor();
        assert.equal(await drawer.locator('[data-restaurant-field=name]').innerText(),'Pisco Mar Centro');
        await button('Done',drawer).click();
        await drawer.waitFor({state:'hidden'});
        await button('Cancel').click();
        await button('Quick Edit').waitFor();
        await ready();
        assert.equal(await direct.innerText(),'Pisco Mar Centro');
        assert.equal(await description(),original);
        await page.route('**/api/master-data/restaurant-sources',route=>route.fulfill({
            json:{ok:true,restaurant:{restaurant_name:'Pisco Mar Centro',restaurant_master_id:'cafe',id:'cafe'}}
        }),{times:1});
        await direct.click();
        await preview.locator('#recipePreviewStatus').filter({hasText:/unavailable/}).waitFor();
        assert(await modal.isHidden());
        await direct.click();
        await modal.waitFor();
        assert.equal(await name.inputValue(),'Pisco Mar Centro');
        assert.doesNotMatch(await preview.locator('#recipePreviewStatus').innerText(),/unavailable/);
        await page.keyboard.press('Escape');
        await modal.waitFor({state:'hidden'});
        console.log(JSON.stringify(errors));
    } catch (error) {
        await capture('error');
        console.error(page.url(),errors,measurements,await page.locator('#recipePreviewStatus').textContent({timeout:500}).catch(()=>''));
        throw error;
    } finally {
        await browser.close();
    }
})().catch(error=>{console.error(error);process.exit(1);});
