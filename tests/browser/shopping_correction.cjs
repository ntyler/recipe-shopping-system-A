const assert=require('node:assert/strict');

module.exports=async({page,loc,click,snap,paint,editor})=>{
    const calls=[];
    page.on('request',r=>{if (r.url().includes('/api/shopping/estimates')) calls.push(r.postDataJSON().action)});
    const box=loc('.st-correction');
    const go=async()=>{
        try {await box.locator('[name=unit]').waitFor({timeout:14000});}
        catch(error) {throw Error(error.message+' '+await editor.innerText()+' '+calls.join(','));}
        await paint();
        assert.ok(await box.locator('[name=unit]').evaluate(el=>el===document.activeElement));
    };
    await page.setViewportSize({width:1920,height:1080});
    await click('.shop-cart');
    await click('#shopCart [data-shop=view-shopping-list]');
    await click('#shopCart .le-tools summary');
    await click('#shopCart .st-estimate');
    await editor.getByRole("heading",{name:"Review quantities"}).waitFor();
    assert.equal(await editor.getAttribute('role'),'complementary');
    await snap('review-open');
    const garlic=editor.locator('section[aria-label="Garlic"]');
    const open=async row=>{
        const head=row.locator('.st-disclosure');
        if (await head.getAttribute('aria-expanded')==='false') await head.click();
    };
    await open(garlic);
    assert.match(await garlic.innerText(),/11 known/);
    assert.equal(await garlic.locator('.st-flagged a[data-source]').count(),2);
    // An unavailable recipe must leave the shopper on the current page.
    const endpoint='**/api/shopping/estimates?*';
    await page.route(endpoint,route=>route.fulfill({json:{ok:false,error:'Recipe unavailable'}}),{times:1});
    const before=page.url();
    await garlic.locator('a[data-source]').first().click();
    await editor.getByText('Recipe unavailable').waitFor();
    assert.equal(page.url(),before);
    await garlic.locator('[data-edit=adjust]').click();
    await garlic.locator('[data-unit-amount]').fill('2 bulbs');
    const documentId=await editor.evaluate(el=>el.dataset.qaDocument='persistent');
    const lookups=calls.filter(action=>action==='locate').length;
    await garlic.locator('a[data-source]').first().click();
    await page.waitForURL(/%2Fgarlic/);
    await go();
    assert.equal(await editor.getAttribute('data-qa-document'),documentId);
    assert.equal(calls.filter(action=>action==='locate').length,lookups+1);
    assert.equal(await page.locator('#recipeEditOriginalUrl').inputValue(),'https://example.com/garlic');
    assert.match(await page.title(),/Pescado a la Macho/);
    assert.equal(await box.locator('[name=amount]').inputValue(),'1/4');
    assert.equal(await box.locator('[name=unit]').inputValue(),'');
    await snap('review-ingredient');
    await box.locator('[name=unit]').fill('cup');
    await editor.locator('[data-edit=next]').click();
    await page.waitForURL(/%2Fdish0/);
    await go();
    assert.equal(await editor.getAttribute('data-qa-document'),documentId);
    assert.equal(calls.filter(action=>action==='locate').length,lookups+2);
    await open(garlic);
    await garlic.locator('a[data-source]').first().click();
    await page.waitForURL(/%2Fgarlic/);
    await go();
    assert.equal(await box.locator('[name=unit]').inputValue(),'cup');
    await garlic.locator('.st-flagged a[data-source]').last().click();
    await page.waitForFunction(()=>document.querySelector('.st-correction [name=amount]')?.value==='3');
    await garlic.locator('a[data-source]').first().click();
    await page.waitForFunction(()=>document.querySelector('.st-correction [name=amount]')?.value==='1/4');
    assert.equal(await garlic.locator('[data-unit-amount]').inputValue(),'2 bulbs');
    const save=box.locator('[data-correct]');
    const initialWidth=(await save.boundingBox()).width;
    let release;
    const hold=new Promise(resolve=>{release=resolve;});
    await page.route(endpoint,async route=>{
        await hold;
        await route.fulfill({json:{ok:false,error:'Save interrupted'}});
    },{times:1});
    await save.click();
    await box.locator('[data-state=saving]').waitFor();
    await snap('ingredient-saving');
    assert.deepEqual(await save.evaluate(el=>{
        const style=getComputedStyle(el);
        return [style.backgroundColor,style.color,style.opacity,el.getBoundingClientRect().width];
    }),['rgb(7, 85, 62)','rgb(255, 255, 255)','1',initialWidth]);
    release();
    await box.getByText('Save interrupted').waitFor();
    assert.equal(await save.getAttribute('data-state'),'failed');
    assert.equal((await save.boundingBox()).width,initialWidth);
    assert.equal(await box.locator('[name=unit]').inputValue(),'cup');
    let interrupted=false;
    await page.route(endpoint,route=>{
        if (route.request().postDataJSON().action==='review' && !interrupted) {
            interrupted=true;
            return route.fulfill({json:{ok:false,error:'Failed refresh'}});
        }
        return route.fallback();
    });
    await box.locator('[data-correct]').click();
    await editor.getByText(/Shopping refresh failed/).waitFor({timeout:15000});
    await editor.locator('[data-edit=refresh]').click();
    try {await editor.getByText(/Shopping quantities refreshed/).waitFor({timeout:15000});}
    catch(e) {throw Error(e.message+' '+await page.locator('.st-correction').allTextContents()+' '+await editor.innerText())}
    await snap('review-saved');
    assert.equal(calls.filter(c=>c==='suggest').length,0);
    assert.equal(calls.filter(c=>c==='correct').length,2);
    // The corrected item moves to Resolved and the next item opens.
    await editor.locator('section[aria-label="Tomato"] .st-body').waitFor();
    await editor.locator('[data-filter=resolved]').click();
    await open(garlic);
    assert.match(await garlic.innerText(),/12 known/);
    assert.match(await garlic.innerText(),/1\/2 cup/);
    assert.match(await garlic.innerText(),/6 cloves/);
    assert.ok(await garlic.locator('[data-unit-amount]').isDisabled());
    assert.ok(await garlic.locator('[data-more]').isVisible());
    // Correct each repeated occurrence without affecting its sibling.
    await open(garlic);
    const known=garlic.locator('[data-more]');
    if (await known.getAttribute('aria-expanded')==='false') await known.click();
    const parts=garlic.getByRole('link',{name:/Calamari Frito/});
    for (const [index,original,amount] of [[1,'2','4'],[0,'1','3']]) {
        await parts.nth(index).click();
        await page.waitForURL(/%2Fother-0/);
        await go();
        assert.equal(await box.locator('[name=amount]').inputValue(),original);
        await box.locator('[name=amount]').fill(amount);
        await box.locator('[data-correct]').click();
        await editor.getByText(/Shopping quantities refreshed/).waitFor({timeout:15000});
    }
    // Browser history crosses recipes, unlike the dock's Shopping list button.
    await page.goBack();
    await page.locator('.reading-bulk').waitFor();
    await page.waitForFunction(()=>document.body?.dataset.recipeEditUrl==='https://example.com/garlic' &&
        document.getElementById('recipeEditOriginalUrl')?.value===document.body.dataset.recipeEditUrl);
    await page.waitForFunction(()=>document.title.includes('Pescado a la Macho'));
    await page.goForward();
    await page.waitForFunction(()=>document.body?.dataset.recipeEditUrl==='https://example.com/other-0' &&
        document.getElementById('recipeEditOriginalUrl')?.value===document.body.dataset.recipeEditUrl);
    await page.waitForFunction(()=>document.title.includes('Calamari Frito'));
    await page.reload();
    await parts.nth(1).waitFor({timeout:15000});
    const group=garlic.locator('.st-origin').filter({hasText:'Calamari Frito'});
    assert.match(await group.innerText(),/3 cloves?/);
    assert.match(await group.innerText(),/4 cloves?/);
    await editor.locator('[data-edit=back]').click();
    await page.locator('#shopCart .st-toggle').first().waitFor();
    await snap('review-back');
    assert.ok(page.url().includes('%2Fother-0'));
    await click('#shopCart .st-estimate');
    await editor.locator('[data-edit=close]').click();
    assert.ok(await editor.isHidden());
    assert.ok(await page.locator('#shopCart').isHidden());
    await click('.shop-cart');
    await click('#shopCart [data-shop=view-shopping-list]');
    await click('#shopCart .st-estimate');
    await page.setViewportSize({width:390,height:820});
    const tomato=editor.locator('section[aria-label="Tomato"]');
    await open(tomato);
    assert.match(await tomato.innerText(),/5 missing units/);
    assert.match(await tomato.innerText(),/2 known/);
    await tomato.locator('a[data-problem]').first().click();
    await page.waitForURL(/%2Fdish0/);
    await go();
    assert.ok(await editor.isHidden());
    await box.locator('[data-return]').click();
    assert.ok(await editor.isVisible());
    await editor.locator('[data-edit=next]').click();
    await page.waitForURL(/%2Fother-0/);
    await go();
    assert.equal(await box.locator('[name=amount]').inputValue(),'2');
    assert.ok(await editor.isHidden());
    assert.equal(calls.filter(c=>c==='suggest').length,0);
};
