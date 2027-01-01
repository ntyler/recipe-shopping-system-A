const {chromium}=require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert=require('node:assert/strict');
const path=require('node:path');
const {cookie,url}=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const base=process.argv[2];

(async()=>{
    const browser=await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL||'chrome'});
    const page=await browser.newPage({viewport:{width:1440,height:900},hasTouch:true,isMobile:true});
    const errors=[], writes=[];
    page.on('pageerror',err=>errors.push(err.message));
    page.on('console',msg=>{if(['warning','error'].includes(msg.type())) errors.push(msg.text());});
    page.on('request',req=>{
        if(req.url().includes('/api/shopping/workspace') && req.method()==='POST'
            && req.postDataJSON().action==='edit') writes.push(req.postDataJSON());
    });
    page.setDefaultTimeout(10500);
    const cart=page.locator('#shopCart');
    const mode=value=>cart.locator('[data-st-mode="'+value+'"]').click();
    const action=name=>cart.locator('[data-le="'+name+'"]').first().click();
    const vinegar=cart.locator('.shop-line').filter({hasText:'red wine vinegar'});
    const shot=async name=>{
        await page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
        if(process.env.FREEHAND_SHOTS) await page.screenshot({animations:'disabled',path:path.join(process.env.FREEHAND_SHOTS,name+'.png')});
    };
    async function fit(width,height=844) {
        await page.setViewportSize({width,height});
        await page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
        assert(await cart.evaluate(el=>el.scrollWidth<=el.clientWidth+1 &&
            [...el.querySelectorAll('.shop-line-name,.st-sources,.shop-scroll')].every(e=>
                e.scrollWidth<=e.clientWidth+1 && e.getBoundingClientRect().right<=innerWidth+1)));
    }
    try {
        await page.context().addCookies([{...cookie,url:base}]);
        // The local test session uses a cookie and needs no external authentication or analytics.
        await page.route(url=>url.pathname==='/static/js/firebase-auth.js',route=>
            route.fulfill({contentType:'text/javascript',body:''}));
        await page.route('https://example.invalid/front.png',route=>route.fulfill({
            contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24"/>',
        }));
        await page.goto(base+'/recipe/edit?viewer_user_id=user-a&url='+encodeURIComponent(url)+'#recipe-preview');
        await page.evaluate(()=>window.aiPantryTheme.setPreference('dark'));
        await page.locator('.reading-bulk').first().waitFor();
        assert(page.url().includes('/recipe/edit') && (await page.title()).length>0);
        assert.equal(await page.locator('vite-error-overlay, nextjs-portal [data-nextjs-dialog-overlay]').count(),0);
        await page.locator('.shop-cart').first().click();
        await page.locator('#shopCart [data-shop=view-shopping-list]').click();
        await vinegar.locator('.st-toggle').waitFor();
        const summary=cart.locator('.shop-count-summary');
        assert.equal(await summary.innerText(),'7 ingredients combined into 6 shopping items');
        assert.equal(await vinegar.count(),1);
        assert.equal(await vinegar.locator('.st-lines').innerText(),'12 tbsp');
        assert.equal(await vinegar.locator('.sl-manual').innerText(),'+ Manual');
        assert.equal(await vinegar.locator('.st-sources').isVisible(),false);
        assert.doesNotMatch(await cart.innerText(),/\(extra/);
        await shot('combined-desktop');
        await mode('detailed');
        const parts=vinegar.locator('.st-sources li');
        assert.equal(await parts.count(),2);
        assert.match(await parts.first().innerText(),/Garden salad/);
        assert.match(await parts.first().locator('a').getAttribute('href'),/recipe-preview/);
        assert.match(await parts.last().innerText(),/Manual addition/);
        const quantities=await parts.locator(':scope > span:last-child').allTextContents();
        assert.deepEqual(quantities.map(value=>value.trim()),['6 tbsp','6 tbsp']);
        assert.equal(await parts.first().locator('[data-shop=source-quantity]').count(),1);
        assert.equal(await parts.first().locator('[data-shop=edit-addition]').count(),0);
        assert.equal(await parts.last().locator('[data-shop=edit-addition]').count(),1);
        assert.equal(await vinegar.locator('.st-purchase-total strong').last().innerText(),'12 tbsp');
        await shot('detailed-desktop');
        for(const width of [320,375,430,768,1024,390]) await fit(width);
        await shot('detailed-mobile');
        await mode('combined');
        await shot('combined-mobile');
        await vinegar.locator('.st-toggle').click();
        await parts.last().waitFor();
        await shot('expanded-mobile');
        assert.equal(writes.length,0);
        await vinegar.locator('[data-shop=edit-addition]').click();
        assert.equal(await cart.locator('[name=name]').inputValue(),'red wine vinegar');
        const qty=cart.locator('input[name=amount]');
        assert.equal(await qty.inputValue(),'6');
        await qty.fill('8');
        await shot('manual-edit');
        await action('insert');
        await action('save');
        await vinegar.locator('.st-lines').filter({hasText:'14 tbsp'}).waitFor();
        assert.equal(writes.length,1);
        assert.equal(writes[0].changes[0].kind,'manual');
        assert.equal(writes[0].additions.length,0);
        assert.equal(await vinegar.count(),1);
        await page.locator('.shop-status').waitFor({state:'hidden'});
        await page.evaluate(()=>window.aiPantryTheme.setPreference('light'));
        await fit(390);
        await shot('updated-mobile');
        await vinegar.locator('[data-shop=edit-addition]').click();
        await action('drop-entry');
        await action('save');
        await vinegar.locator('.st-lines').filter({hasText:'6 tbsp'}).waitFor();
        assert.equal(await summary.innerText(),'6 ingredients · 6 shopping items');
        assert.equal(await vinegar.locator('.sl-manual').count(),0);
        assert.equal(writes.length,2);
        await cart.locator('[data-shop=list]').selectOption('second');
        await cart.locator('[data-st-list=second] .st-toggle').first().waitFor();
        assert.equal(await vinegar.locator('.st-lines').innerText(),'7 tbsp');
        const grouped='6 ingredients combined into 3 shopping items';
        assert.equal(await summary.innerText(),grouped);
        await cart.locator('details.le-tools summary').click();
        await cart.locator('[data-estimate=bulk]').click();
        const review=page.locator('#shoppingReview');
        assert.equal(await review.locator('.shop-count-summary').innerText(),grouped);
        assert.equal(await review.locator('section[data-edit-id]').count(),6);
        await review.locator('[data-edit=back]').click();
        await mode('detailed');
        await cart.locator('[data-shop=full]').click();
        const saved=page.locator('#mealPlanShoppingListsDialog');
        const group=saved.locator('.st-group').filter({hasText:'red wine vinegar'});
        await group.locator('.st-sources').waitFor();
        assert.equal(await group.locator('.st-members input').count(),2);
        assert.doesNotMatch(await group.innerText(),/\(extra/);
        assert.equal(await group.locator('.st-lines').innerText(),'7 tbsp');
        assert.match(await group.innerText(),/Meal plan/);
        await shot('saved-mobile');
        await group.locator('[data-shop=edit-addition]').click();
        assert.equal(await cart.locator('[name=amount]').inputValue(),'6');
        assert.equal(await cart.locator('[name=name]').inputValue(),'red wine vinegar');
        assert.deepEqual(errors,[]);
        console.log(JSON.stringify({ok:true}));
    } catch(error) {
        await shot('purchase-failed');
        console.error(error,errors);
        process.exitCode=1;
    } finally {await browser.close();}
})();
