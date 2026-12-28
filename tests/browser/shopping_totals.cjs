const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

module.exports = async function shoppingTotals({page,loc,click,snap,paint,errors,output}) {
    const audit = {title:await page.title(), url:page.url(), errors};
    page.on('console',m=>{if (['warning','error'].includes(m.type())) errors.push(m.text());});
    page.on('response',r=>{if (r.status()>=400) errors.push(r.status()+' '+r.url());});
    const cart = '#shopCart', full = '#sectionView', saved = '#mealPlanShoppingListsDialog';
    const change = (root,value) => click(root+' [data-st-mode='+value+']');
    const lines = root => page.locator(root+' .st-lines').allInnerTexts();
    const first = root => loc(root+' .st-toggle');
    const resize = async (width,height)=>{await page.setViewportSize({width,height}); await paint();};
    const alignFull = async ()=> {
        await loc('#viewSwitcherSticky').evaluate(el=>el.scrollIntoView({block:'start'}));
        await paint();
    };
    await resize(1920,1080);
    await loc('.shop-cart[aria-label*="11 active"]').waitFor();
    await click('.shop-cart');
    await first(cart).waitFor();
    await loc('#shopCart [data-st-mode=combined][aria-pressed=true]').waitFor();
    audit.drawer = await loc(cart).innerText();
    const initial = await lines(cart);
    const buttons = page.locator('#shopCart .st-toggle');
    const primary = await page.locator('#shopCart .st-quantity b').allInnerTexts();
    assert.deepEqual(primary.slice(0,3),['7','≈ 1 bulb','14½ fl oz']);
    assert.equal(primary[4],'5');
    assert.match(await buttons.nth(1).getAttribute('aria-label'),/Estimated quantity/);
    assert.match(await buttons.nth(2).getAttribute('aria-label'),/Incomplete quantity/);
    assert.equal(await buttons.nth(2).locator('.st-warning').count(),1);
    assert.ok(await page.locator('#shopCart .st-quantity').evaluateAll(nodes=>nodes.every(b=>b.querySelectorAll('b').length===1 &&
        b.querySelector('b').innerText.trim() && !b.innerText.match(/sliced|juiced|unspecified|\+/i))));
    assert.equal(initial.length,11);
    assert.equal(await page.locator('#shopCart .st-sources:visible').count(),0);
    await snap('drawer');
    const lemon = buttons.nth(4);
    await lemon.press('Space');
    const lemonRows = page.locator('#shopCart .st-sources:visible li span:last-child');
    assert.deepEqual((await lemonRows.allInnerTexts()).map(s=>s.replace(/\s+/g,' ')),
        ['2 juiced and zested','1 sliced','2 juiced and strained']);
    await lemon.press('Enter');
    const garlic = buttons.nth(1);
    await garlic.focus();
    await page.keyboard.press('Enter');
    assert.equal(await page.locator('#shopCart .st-sources:visible li').count(),3);
    assert.match(await loc('#shopCart .st-sources:visible').innerText(),/5 cloves.*10 g/);
    assert.match(await loc('#shopCart .st-sources:visible').innerText(),/rounded up to whole bulbs/);
    assert.match(await loc('#shopCart .st-sources:visible li a').getAttribute('href'),/viewer_user_id=user-a/);
    await snap('expanded');
    for (const [width,height] of [[1366,768],[1340,850],[1339,850],[390,844]]) {
        await resize(width,height);
        const m = await snap('drawer-'+width);
        assert.equal(await loc(cart).getAttribute('role'),width>=1340?'complementary':'dialog');
        assert.ok(m['.shop-drawer:not([hidden])'][4]<=1);
        assert.ok(await loc('#shopCart .shop-scroll').evaluate(el=>el.scrollWidth<=el.clientWidth+1));
        assert.ok(await loc('#shopCart [data-shop=full]').evaluate(el=>el.getBoundingClientRect().bottom<=innerHeight));
    }
    await page.evaluate(()=>window.aiPantryTheme.setPreference('light'));
    await page.waitForFunction(()=>document.documentElement.dataset.publicAuthTheme==='light');
    await page.waitForTimeout(300); // Let theme colors settle for the reference screenshot.
    await snap('light-phone');
    await page.keyboard.press('Escape');
    await loc('.shop-cart:focus').waitFor();
    await resize(1920,1080);
    await page.evaluate(()=>window.aiPantryTheme.setPreference('dark'));
    await page.waitForFunction(()=>document.documentElement.dataset.publicAuthTheme==='dark');
    await click('.shop-cart');
    await change(cart,'detailed');
    assert.equal(await page.locator('#shopCart .st-sources:visible').count(),11);
    assert.deepEqual(await lines(cart),initial);
    await snap('detailed');
    await click('#shopCart [data-shop=full]');
    await loc('#sectionView [data-st-mode=detailed][aria-pressed=true]').waitFor();
    assert.deepEqual(await lines(full),initial);
    assert.equal(await page.locator('#sectionView .st-sources:visible').count(),11);
    await snap('full-detailed');
    await change(full,'combined');
    await snap('full');
    audit.full = await loc(full).innerText();
    audit.fullTitle = await page.title();
    audit.fullURL = page.url();
    await alignFull();
    await snap('full-items');
    await first(full).press('Space');
    const onion = '#sectionView .row[data-key="large onion"]';
    await click(onion+' .item-check');
    assert.equal(await loc('#sectionView [data-st-status]').innerText(),'Partly checked');
    await snap('full-expanded');
    await click(onion+' .item-row-menu-btn');
    await click('.edit-qty-btn[data-item-key="large onion"]:visible');
    await loc('#itemQtyManualInput').fill('4');
    await click('.item-qty-save-btn');
    await page.waitForFunction(()=>document.querySelector('#sectionView .st-lines')?.innerText==='9');
    await page.reload();
    await first(full).waitFor();
    assert.equal((await lines(full))[0],'9');
    await resize(390,844);
    await alignFull();
    await snap('full-phone');
    assert.ok(await loc(full).evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await resize(1366,768);
    await click('.shop-cart');
    await first(cart).waitFor();
    assert.equal((await lines(cart))[0],'9');
    await loc('#shopCart [data-shop=list]').selectOption('second');
    await loc('#shopCart [data-st-list=second] .st-toggle').waitFor();
    assert.equal((await lines(cart))[0],'7');
    assert.equal(await loc('#shopCart .st-set b').innerText(),'Set quantity');
    assert.equal(await loc('#shopCart .st-set .st-warning').count(),1);
    assert.match(await loc(cart).innerText(),/Partly checked/);
    await change(cart,'detailed');
    await click('#shopCart [data-shop=full]');
    await loc(saved+' [data-st-mode=detailed][aria-pressed=true]').waitFor();
    assert.equal((await lines(saved))[0],'7');
    assert.match(await loc(saved).innerText(),/to taste/);
    const checks = page.locator(saved+' .st-members input');
    assert.equal(await checks.count(),2);
    assert.equal(await checks.first().isChecked(),true);
    assert.equal(await checks.last().isChecked(),false);
    await snap('saved');
    await checks.last().check();
    await page.getByText('Saved.',{exact:true}).first().waitFor();
    await page.keyboard.press('Escape');
    await click('.shop-cart');
    await loc('#shopCart [data-shop=list]').selectOption('current');
    await loc('#shopCart [data-st-list=current] [data-st-mode=combined][aria-pressed=true]').waitFor();
    await first(cart).waitFor();
    assert.equal((await lines(cart))[0],'9');

    const edited = await lines(cart);
    await page.goto(audit.url);
    await loc('.reading-bulk').waitFor();
    await click('.shop-cart');
    await first(cart).waitFor();
    assert.deepEqual(await lines(cart),edited);
    await click('#shopCart [data-shop=full]');
    await first(full).waitFor();
    assert.deepEqual(await lines(full),edited);

    // Simulate a server still running the previous backend after the JS update.
    // The header has names only. A failed cart request must remain retryable.
    await page.keyboard.press('Escape');
    // The first page projection can now supply the cart. Model the previous
    // server there as well, so we exercise the fallback and its retry control.
    await page.route('**/sections/recipe-view?*', async route=>{
        if (new URL(route.request().url()).searchParams.get('view')!=='amounts') return route.fallback();
        const data=await (await route.fetch()).json();
        for (const row of data.groups) delete row.quantity_id;
        return route.fulfill({json:data});
    });
    await page.reload();
    await loc('#shopCart [data-quantity-status]').waitFor({state:'attached'});
    let attempts = 0;
    await page.route('**/api/shopping/workspace?*',async route=>{
        if (new URL(route.request().url()).searchParams.get('view')!=='cart') return route.fallback();
        if (!attempts++) return route.fulfill({json:{ok:false,error:'Test retry'}});
        const data = await (await route.fetch()).json();
        data.rows = [{name:'Lemon juice',amount:'1 cup'}, {name:'Lemon',amount:'3 + 2 lemons'},
            {name:'Garlic',amount:'<b>2</b> cloves'}, {name:'Mint'}];
        return route.fulfill({json:data});
    });
    await click('.shop-cart');
    await click('#shopCart [data-quantity-status] [data-shop=retry]');
    await loc('#shopCart .st-lines').waitFor();
    assert.deepEqual(await lines(cart),['1 cup','3 + 2 lemons','<b>2</b> cloves','Amount unspecified']);
    assert.equal(await page.locator('#shopCart .st-toggle, #shopCart .st-switch').count(),0);
    if (output) fs.writeFileSync(path.join(output,'audit.json'),JSON.stringify(audit,null,2));
};

