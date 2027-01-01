const {chromium} = require('./queued_playwright.cjs')(process.argv[2]);
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome', headless:true});
    const errors = [], sizes = [], output = process.env.RECIPE_SCREENSHOTS;
    try {
        const context = await browser.newContext({viewport:{width:1920,height:1080}, colorScheme:'dark'});
        await context.addCookies([JSON.parse(fs.readFileSync(0, 'utf8'))]);
        const page = await context.newPage();
        page.setDefaultTimeout(8000);
        page.on('pageerror', e=>errors.push(e.message));
        page.on('console', m=>{ if (['error','warning'].includes(m.type())) errors.push(m.text()); });
        const snap = async name=>{
            if (output) await page.screenshot({path:path.join(output,name+'.png'), animations:'disabled'});
        };
        const row = id=>page.locator('[data-unit-master-row][data-unit-id="'+id+'"]');
        const display = id=>row(id).locator('[data-unit-row-display]');
        const menu = page.locator('#unitDisplayOptions');
        const mode = value=>menu.locator('button[data-mode="'+value+'"]');
        const each = row('count_each'), target = display('count_each');
        const url = process.argv[3]+'/admin/master-data/units';
        await page.goto(url);
        await page.evaluate(()=>document.fonts.ready);
        assert.equal(await page.title(),'Units');
        assert.equal(page.url(),url);
        assert.equal(await page.locator('vite-error-overlay,nextjs-portal,webpack-dev-server-client-overlay').count(),0);
        assert.equal(await target.getAttribute('data-mode'),'hidden');
        await snap('units-overview');
        await each.evaluate(r=>r.scrollIntoView({block:'center'}));
        await snap('units-count');
        await target.click();
        await menu.waitFor();
        assert.equal(await mode('always').locator('small').innerText(),'2 each lemons');
        assert.equal(await mode('hidden').locator('small').innerText(),'2 lemons');
        await snap('units-dropdown');
        await page.keyboard.press('Escape');
        await menu.waitFor({state:'hidden'});
        await target.press('Enter');
        await page.keyboard.press('Home');
        await page.keyboard.press('Enter');
        assert.equal(await target.getAttribute('data-mode'),'always');
        assert.ok(await each.locator('[data-unit-row-save]').isEnabled());
        await snap('units-pending');
        await each.locator('[data-unit-row-cancel]').click();
        assert.equal(await target.getAttribute('data-mode'),'hidden');
        await target.click();
        await mode('always').click();
        await each.locator('[data-unit-row-save]').click();
        await each.getByText('Saved',{exact:true}).waitFor();
        await page.reload();
        await target.waitFor();
        assert.equal(await target.getAttribute('data-mode'),'always');
        await display('volume_cup').click();
        await mode('hidden').click();
        assert.equal(await display('volume_cup').getAttribute('data-mode'),'always');
        await menu.locator('[data-confirm-hide]').waitFor();
        await snap('units-warning');
        await menu.locator('[data-confirm-hide]').click();
        assert.equal(await display('volume_cup').getAttribute('data-mode'),'hidden');
        await row('volume_cup').locator('[data-unit-row-cancel]').click();
        for (const width of [1920,1440,1366,1280,1024,768,390,320]) {
            await page.setViewportSize({width,height:width < 600 ? 844 : 900});
            const primary = width === 390 || width === 1366 ? 'light' : 'dark';
            await page.evaluate(theme=>window.aiPantryTheme.setPreference(theme),primary);
            const piece = row('count_piece');
            if (width <= 600 && !await display('count_piece').isVisible()) await piece.locator('[data-unit-row-toggle]').click();
            await piece.evaluate(r=>r.scrollIntoView({block:'center'}));
            await display('count_piece').click();
            await menu.waitFor();
            assert.equal(await mode('automatic').locator('small').innerText(),'2 large onions');
            for (const theme of [primary,primary === 'light' ? 'dark' : 'light']) {
                await page.evaluate(mode=>window.aiPantryTheme.setPreference(mode),theme);
                await snap('units-'+width+(theme === primary ? '' : '-'+theme));
                const stats=await page.evaluate(()=>{
                    const b = document.querySelector('#unitDisplayOptions').getBoundingClientRect();
                    const overflow = [...document.querySelectorAll('[data-unit-row-display]')].some(e=>e.scrollWidth>e.clientWidth+1);
                    return {width:innerWidth, scroll:document.documentElement.scrollWidth, overflow,
                        clipped:b.left < 0 || b.right > innerWidth+1 || b.top < 0 || b.bottom > innerHeight+1};
                });
                sizes.push({...stats,theme});
            }
            await page.keyboard.press('Escape');
            await menu.waitFor({state:'hidden'});
        }
        // Switching the setting on the narrowest phone must expose the
        // same row's actions without losing the persisted value on Cancel.
        await display('count_piece').click();
        await mode('always').click();
        const pieceRow = row('count_piece');
        assert.ok(await pieceRow.locator('[data-unit-row-save]').isEnabled());
        await pieceRow.locator('[data-unit-row-cancel]').click();
        assert.equal(await display('count_piece').getAttribute('data-mode'),'automatic');
        assert.ok(sizes.every(s=>s.scroll<=s.width+1 && !s.clipped && !s.overflow),JSON.stringify(sizes));
        assert.deepEqual(errors,[]);
    } finally {
        if (output) fs.writeFileSync(path.join(output,'units-audit.json'),JSON.stringify({sizes,errors}));
        await browser.close();
    }
})().catch(error=>{console.error(error); process.exitCode=1;});
