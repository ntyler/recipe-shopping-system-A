const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require('node:assert/strict');
const {cookie,url} = JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const base = process.argv[2];

(async()=>{
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome'});
    try {
        const page = await browser.newPage({viewport:{width:1440,height:900}});
        page.setDefaultTimeout(30000);
        const errors=[];
        page.on('pageerror',error=>errors.push(error.message));
        await page.context().addCookies([{...cookie,url:base}]);
        await page.route(url=>url.pathname==='/static/js/firebase-auth.js',route=>
            route.fulfill({contentType:'text/javascript',body:''}));
        await page.goto(base+'/recipe/edit?viewer_user_id=user-a&url='+encodeURIComponent(url)+'#recipe-preview');
        await page.locator('.reading-bulk').first().waitFor();
        await page.locator('.shop-cart').first().click();
        const cart=page.locator('#shopCart');
        await cart.locator('[data-shop=view-shopping-list]').click();
        const rice=cart.locator('.shop-line').filter({hasText:'long-grain rice'});
        await rice.locator('.st-buy-hint').waitFor().catch(async error=>{
            throw Error(error.message+' '+await cart.innerText()+' '+JSON.stringify(errors));
        });
        assert.match(await rice.innerText(),/4 cups cooked/);
        assert.match(await rice.innerText(),/1⅓ cups dry/);
        const guide=cart.locator('.st-purchase-guide');
        assert.match(await guide.innerText(),/2⅓ cups dry rice/);
        await guide.locator('summary').click();
        assert.match(await guide.innerText(),/white rice \(dry\) · 1 cup dry/i);
        await page.setViewportSize({width:390,height:844});
        assert(await guide.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
        await guide.locator('summary').click();
        assert.match(await cart.innerText(),/30 stalks/);
        const optional=cart.locator('.shop-line').filter({hasText:'parsley'});
        assert.match(await optional.innerText(),/Optional/);
        await optional.locator('.st-toggle').click();
        const skip=optional.locator('[data-skip-optional]');
        await skip.waitFor();
        assert(await cart.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
        const write=page.waitForResponse(r=>r.url().includes('/api/shopping/estimates') && r.request().postDataJSON()?.action==='review_sources');
        await skip.click();
        assert.equal((await write).status(),200);
        await optional.waitFor({state:'detached'});
        assert.match(await cart.innerText(),/30 stalks/);
        assert.deepEqual(errors,[]);
        console.log(JSON.stringify({ok:true}));
    } finally {
        await browser.close();
    }
})().catch(error=>{console.error(error);process.exitCode=1;});
