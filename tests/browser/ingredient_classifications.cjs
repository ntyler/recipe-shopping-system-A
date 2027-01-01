const {chromium}=require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const {cookie,url}=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const assert=require('node:assert/strict');
const path=require('node:path');
const base=process.argv[2];
(async()=>{
    const browser=await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL||'chrome'});
    const page=await browser.newPage({viewport:{width:1440,height:900},hasTouch:true,isMobile:true});
    const errors=[];
    page.on('pageerror',error=>errors.push(error.message));
    page.setDefaultTimeout(9000);
    const dialog=page.locator('#ic-dialog');
    const shot=async name=>{
        if(process.env.FREEHAND_SHOTS) await page.screenshot({path:path.join(process.env.FREEHAND_SHOTS,'classification-'+name+'.png')});
    };
    const check=async prefix=>{
        for(const width of [320,375,390,430,768,1024,1440]) {
            await page.setViewportSize({width,height:width<500?740:900});
            await page.evaluate(theme=>window.aiPantryTheme.setPreference(theme),[375,768,1024].includes(width)?'light':'dark');
            await page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
            await shot(prefix+'-'+width);
            assert(await dialog.evaluate(el=>[el,...el.querySelectorAll('header,main,article,footer')].every(
                x=>x.scrollWidth<=x.clientWidth+1 && x.getBoundingClientRect().right<=innerWidth+1)));
        }
    };
    try {
        await page.context().addCookies([{...cookie,url:base}]);
        await page.goto(base+'/admin/master-data/ingredients');
        const open=page.locator('[data-classification-review]');
        await open.evaluate(el=>el.closest('details').open=true);
        await open.click();
        const chicken=dialog.locator('article').filter({hasText:'skinless chicken breasts'}).first();
        await chicken.waitFor();
        await check('review');
        await dialog.getByText('Select all',{exact:true}).click();
        assert.equal(await dialog.locator('[data-rename]:checked').count(),0);
        await dialog.getByText('Deselect all',{exact:true}).click();
        await chicken.locator('[data-rename]').check();
        await dialog.locator('article').filter({hasText:'lemon-lime soda'}).locator('[data-approve]').check();
        await dialog.locator('[data-save]').click();
        await dialog.waitFor({state:'hidden'});
        await page.goto(base+'/recipe/edit?viewer_user_id=user-a&url='+encodeURIComponent(url)+'#recipePreview');
        await page.locator('.shop-cart').first().click();
        await page.locator('#shopCart [data-shop=view-shopping-list]').click();
        const cart=page.locator('#shopCart');
        await cart.getByText('boneless, skinless chicken breasts',{exact:true}).first().waitFor();
        const soda=cart.locator('.st-group').filter({hasText:'lemon-lime soda'}).first();
        await soda.locator('.st-toggle').click();
        await soda.locator('[data-classify-item]').click();
        await dialog.locator('[value=override]').check();
        await dialog.locator('select').selectOption('BAKING');
        await check('placement');
        await dialog.locator('[data-save]').click();
        await dialog.waitFor({state:'hidden'});
        await cart.locator('.shop-category').filter({hasText:/baking/i}).first().waitFor();
        await cart.locator('[data-shop=edit-list]').click();
        await cart.locator('.le-line').filter({hasText:'lemon-lime soda'}).click();
        await cart.locator('.le-inline [data-classify-item]').click();
        await dialog.locator('[value=master]').check();
        await dialog.locator('[data-save]').click();
        await cart.locator('.shop-category').filter({hasText:/beverages/i}).first().waitFor();
        await cart.locator('[data-shop=edit-options]').click();
        await cart.locator('[data-shop=freehand]').click();
        await cart.locator('#le-filter').waitFor();
        await cart.locator('.le-locked').filter({hasText:/boneless, skinless chicken breasts/i}).first().waitFor();
        await shot('freehand');
        await page.goto(base+'/shopping-lists',{waitUntil:'domcontentloaded'});
        const full=page.locator('#sectionView .sl-block').filter({hasText:'boneless, skinless chicken breasts'}).first();
        await full.locator('.st-toggle').click();
        await full.locator('[data-classify-item]').click();
        await dialog.getByText(/Meat & Seafood/).first().waitFor();
        await shot('full');
        await page.keyboard.press('Escape');
        assert.deepEqual(errors,[]);
        console.log(JSON.stringify({ok:true}));
    } catch(e) {
        await shot('failure');
        console.error(e,errors,(await dialog.textContent({timeout:200}).catch(()=>''))?.slice(-240));
        process.exitCode=1;
    } finally {await browser.close();}
})();
