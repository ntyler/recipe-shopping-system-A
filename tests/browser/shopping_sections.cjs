const {chromium}=require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const {cookie,url}=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const assert=require('node:assert/strict');
const path=require('node:path');
const base=process.argv[2];
(async()=>{
    const browser=await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL||'chrome'});
    const page=await browser.newPage({viewport:{width:1440,height:900},hasTouch:true,isMobile:true});
    const errors=[], writes=[];
    page.setDefaultTimeout(15000);
    page.on('pageerror',err=>errors.push(err.message));
    page.on('dialog',dialog=>{
        if(dialog.type()==='confirm' && /Edit shopping list — [34] changes/.test(dialog.message())) return dialog.accept();
        errors.push(dialog.message());
        return dialog.dismiss();
    });
    page.on('console',msg=>{if(['warning','error'].includes(msg.type())) errors.push(msg.text());});
    page.on('request',request=>{
        if(request.url().includes('/api/shopping/workspace') && request.method()==='POST'
            && request.postDataJSON().action==='edit') writes.push(request.postDataJSON());
    });
    const cart=page.locator('#shopCart');
    const shop=name=>cart.locator('[data-shop="'+name+'"]');
    const action=name=>cart.locator('[data-le="'+name+'"]').first();
    const area=cart.locator('#le-text');
    const filter=cart.locator('#le-filter');
    const shot=async name=>{
        if(process.env.FREEHAND_SHOTS) await page.screenshot({path:path.join(process.env.FREEHAND_SHOTS,name+'.png')});
    };
    const fits=async()=>{
        await page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
        assert(await cart.evaluate(el=>el.scrollWidth<=el.clientWidth+1 &&
            [...el.querySelectorAll('.le-paper, .le-source, .le-actions, .le-destination, .le-panel .shop-scroll')].every(e=>
                e.scrollWidth<=e.clientWidth+1 && e.getBoundingClientRect().right<=innerWidth+1)));
    };
    try {
        await page.context().addCookies([{...cookie,url:base}]);
        await page.route('https://example.invalid/front.png',route=>route.fulfill({
            contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24"/>',
        }));
        await page.goto(base+'/recipe/edit?viewer_user_id=user-a&url='+encodeURIComponent(url)+'#recipe-preview');
        await page.evaluate(()=>window.aiPantryTheme.setPreference('dark'));
        await page.locator('.reading-bulk').first().waitFor();
        assert(await page.locator('.recipe-preview-actions').first().isVisible());
        assert.equal(await page.locator('vite-error-overlay, nextjs-portal [data-nextjs-dialog-overlay]').count(),0);
        await page.locator('.shop-cart').first().click();
        await page.locator('#shopCart [data-shop=view-shopping-list]').click();
        const lines=cart.locator('[data-shop-lines]');
        await lines.getByText('red wine vinegar',{exact:true}).waitFor();
        await shop('edit-options').click();
        await shop('freehand').click();
        await filter.waitFor();
        await area.fill('6 tbsp red wine vinegar');
        await action('review').click();
        await cart.locator('[name=mode]').selectOption('separate');
        const picker=cart.locator('[data-assignment-index]');
        await picker.waitFor();
        assert.equal(await picker.inputValue(),'OILS & VINEGARS');
        await fits();
        await shot('review-desktop');
        await page.setViewportSize({width:390,height:844});
        await fits();
        await shot('review-mobile');
        for(const width of [320,375,430,768,1024]) {
            await page.setViewportSize({width,height:width===320?568:844});
            await fits();
        }
        await page.setViewportSize({width:390,height:844});
        await picker.selectOption('PRODUCE');
        await action('back').last().click();
        await action('review').click();
        assert.equal(await picker.inputValue(),'PRODUCE');
        await picker.selectOption('OILS & VINEGARS');
        assert.equal(writes.length,0);
        await action('commit').click();
        await shop('edit-list').waitFor();
        assert.equal(writes.length,1);
        const extra=lines.locator('.shop-line').filter({has:page.locator('.sl-manual')});
        await extra.waitFor();
        await extra.scrollIntoViewIfNeeded();
        assert.match(await extra.innerText(),/red wine vinegar/);
        assert.doesNotMatch(await extra.innerText(),/extra/);
        // The linked line is still in Misc and we explicitly chose a different section.
        assert.match(await extra.innerText(),/6 tbsp/);
        await fits();
        await page.locator('.shop-status').waitFor({state:'hidden'});
        await shot('manual-mobile');
        await shop('edit-list').click();
        const menu=cart.locator('.le-menu summary');
        await menu.click();
        await action('organize').click();
        const apply=cart.locator('[data-apply-moves]');
        await apply.waitFor();
        await fits();
        await shot('moves-mobile');
        await cart.locator('[data-none]').click();
        assert(await apply.isDisabled());
        await cart.locator('[data-all]').click();
        await page.setViewportSize({width:1440,height:900});
        await page.evaluate(()=>window.aiPantryTheme.setPreference('light'));
        await fits();
        await shot('moves-desktop');
        assert.equal(writes.length,1);
        await apply.click();
        await shop('edit-list').waitFor();
        assert.equal(writes.length,2);
        assert.equal(writes[1].section_moves.length,3);
        await page.evaluate(()=>window.aiPantryTheme.setPreference('dark'));
        await lines.getByText('red wine vinegar',{exact:true}).first().waitFor();
        await extra.scrollIntoViewIfNeeded();
        await fits();
        assert.match(await extra.innerText(),/7 tbsp/);
        assert.match(await extra.innerText(),/\+ Manual/);
        await shot('organized-desktop');
        const notice=page.locator('.eh-notice');
        await notice.getByRole('button',{name:'Undo',exact:true}).click();
        await notice.getByRole('button',{name:'Redo',exact:true}).click();
        await notice.getByText('Shopping list change restored.').waitFor();
        await shop('edit-options').click();
        await shop('freehand').click();
        await filter.selectOption('editable');
        assert.match(await area.inputValue(),/6 tbsp red wine vinegar/);
        assert.doesNotMatch(await area.inputValue(),/extra/);
        assert.equal(await cart.locator('.le-hand').count(),1);
        await fits();
        await shot('freehand-manual');
        await area.fill((await area.inputValue()).replace('6 tbsp','7 tbsp'));
        await action('review').click();
        await action('commit').click();
        await shop('edit-list').waitFor();
        assert.match(await extra.innerText(),/8 tbsp/);
        assert.equal(writes[2].changes[0].kind,'manual');
        await page.goto(base+'/shopping-lists',{waitUntil:'domcontentloaded'});
        const marked=page.locator('#sectionView .sl-block').filter({has:page.locator('.sl-manual')});
        await marked.first().waitFor();
        await marked.first().scrollIntoViewIfNeeded();
        await marked.first().locator('.st-toggle').click();
        await marked.first().locator('.item-text').first().waitFor();
        assert.deepEqual(await marked.first().locator('.item-text').allTextContents(),['red wine vinegar','red wine vinegar']);
        assert.equal(await marked.first().locator('.st-lines').innerText(),'8 tbsp');
        await marked.first().getByRole('img',{name:/Manually added/}).waitFor();
        await shot('full-list');
        assert.deepEqual(errors,[]);
        console.log(JSON.stringify({ok:true}));
    } catch(error) {
        await shot('sections-failed');
        console.error(error,errors);
        process.exitCode=1;
    } finally {await browser.close();}
})();
