const {chromium}=require(process.argv[1]);
const {cookie,url}=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const assert=require('node:assert/strict');
const path=require('node:path');
const base=process.argv[2];
(async()=>{
    const browser=await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL||'chrome'});
    const page=await browser.newPage({viewport:{width:1440,height:900},hasTouch:true,isMobile:true});
    const errors=[], writes=[];
    page.setDefaultTimeout(9000);
    page.on('pageerror',err=>errors.push(err.message));
    page.on('dialog',dialog=>{
        if(dialog.type()==='confirm' && dialog.message().includes('Edit shopping list — 3 changes')) return dialog.accept();
        errors.push(dialog.message());
        return dialog.dismiss();
    });
    page.on('console',msg=>{if(['warning','error'].includes(msg.type())) errors.push(msg.text());});
    page.on('request',request=>{
        if(request.url().includes('/api/shopping/workspace') && request.method()==='POST'
            && request.postDataJSON().action!=='preview_items') writes.push(request.postDataJSON());
    });
    const cart=page.locator('#shopCart');
    const shop=name=>cart.locator('[data-shop="'+name+'"]');
    const action=name=>cart.locator('[data-le="'+name+'"]').first();
    const area=cart.locator('#le-text');
    const shot=async name=>{
        if(process.env.FREEHAND_SHOTS) await page.screenshot({path:path.join(process.env.FREEHAND_SHOTS,name+'.png')});
    };
    const fits=async()=>{
        assert(await cart.evaluate(el=>el.scrollWidth<=el.clientWidth+1 &&
            [...el.querySelectorAll('.le-panel .shop-scroll, .le-actions, #shopEditOptions, #le-text')].every(e=>
                e.scrollWidth<=e.clientWidth+1 && e.getBoundingClientRect().right<=innerWidth+1)));
    };
    try {
        await page.context().addCookies([{...cookie,url:base}]);
        await page.goto(base+'/recipe/edit?viewer_user_id=user-a&url='+encodeURIComponent(url)+'#recipe-preview');
        await page.evaluate(()=>window.aiPantryTheme.setPreference('dark'));
        await page.locator('.reading-bulk').first().waitFor();
        assert(await page.locator('.recipe-preview-actions').first().isVisible());
        assert.equal(await page.locator('vite-error-overlay, nextjs-portal [data-nextjs-dialog-overlay]').count(),0);
        await page.locator('.shop-cart').first().click();
        await cart.locator('[data-shop-lines]').getByText('lemons',{exact:true}).waitFor();
        const toggle=shop('edit-options');
        await toggle.tap();
        await shop('freehand').waitFor();
        await shot('menu');
        await toggle.tap();
        await shop('freehand').waitFor({state:'hidden'});
        await toggle.press('ArrowDown');
        await page.keyboard.press('ArrowDown');
        assert(await shop('freehand').evaluate(e=>document.activeElement===e));
        await page.keyboard.press('Escape');
        assert(await toggle.evaluate(e=>document.activeElement===e));
        await toggle.click();
        await cart.locator('h2').first().click();
        await shop('freehand').waitFor({state:'hidden'});
        await toggle.click();
        await shop('freehand').click();
        const initial=await area.inputValue();
        assert.match(initial,/=== PRODUCE ===/);
        assert.match(initial,/5 lemons/);
        assert.doesNotMatch(initial,/Onion|Coffee/);
        assert(await action('review').isDisabled());
        await shot('desktop');
        for(const theme of ['light','dark']) {
            await page.evaluate(t=>window.aiPantryTheme.setPreference(t),theme);
            for(const width of [320,375,390,430,768,1024,1366,1440,1920]) {
                await page.setViewportSize({width,height:width===320?568:width<768?844:900});
                await page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
                await fits();
                const metrics=await area.evaluate(el=>[el,el.nextElementSibling].map(e=>{
                    const s=getComputedStyle(e);
                    return [s.fontSize,s.fontFamily,s.fontWeight,s.lineHeight,s.padding,s.visibility];
                }));
                assert.deepEqual(metrics[0],metrics[1]);
                if(width===390 || (theme==='light' && width===1440)) await shot(theme+width);
                if(width===320 && theme==='dark') await shot('small');
            }
        }
        await page.setViewportSize({width:390,height:844});
        const long=initial+'\n'+Array.from({length:220},(_,i)=>'Another item '+i).join('\n');
        await area.fill(long);
        await area.evaluate(el=>{el.setSelectionRange(33,36); el.scrollTop=120;});
        await action('review').click();
        await action('back').click();
        assert.deepEqual(await area.evaluate(el=>[el.selectionStart,el.selectionEnd,el.scrollTop]),[33,36,120]);
        await area.fill(initial);
        await cart.locator('.le-protected summary').tap();
        await cart.locator('.le-protected li').filter({hasText:'Coffee'}).waitFor();
        await shot('protected');
        await cart.locator('.le-protected summary').tap();
        await area.fill('   ');
        await action('review').click();
        await cart.getByText(/Use Clear this list/).waitFor();
        await area.fill(initial+'\n0 apples');
        await action('by-item').tap();
        assert(await action('commit').isDisabled());
        await action('line').click();
        assert.equal(await area.evaluate(e=>e.value.slice(e.selectionStart,e.selectionEnd)),'0 apples');
        const revised=initial.replace('5 lemons','8 lemons').replace('Dish soap\n','')+'\nTissues';
        await area.fill(revised);
        await action('by-item').click();
        await cart.getByText('Tissues',{exact:true}).waitFor();
        await shot('by-item');
        await action('freehand').tap();
        assert.equal(await area.inputValue(),revised);
        await area.fill(revised+'\n1 lemon');
        await action('review').tap();
        const duplicate=cart.locator('.le-diff select');
        await duplicate.waitFor();
        assert(await action('commit').isDisabled());
        await duplicate.selectOption('skip');
        await shot('mobile-review');
        await action('back').tap();
        assert.equal(await area.inputValue(),revised+'\n1 lemon');
        await action('review').tap();
        assert.equal(await duplicate.inputValue(),'skip');
        await page.setViewportSize({width:1440,height:900});
        await shot('review');
        assert.equal(writes.length,0);
        await action('commit').click();
        await shop('edit-list').waitFor();
        assert.equal(writes.length,1);
        assert.equal(writes[0].additions.length,1);
        assert.equal(writes[0].changes.length,2);
        const tissues=cart.locator('[data-shop-lines]').getByText('Tissues',{exact:true});
        await tissues.waitFor();
        await page.locator('[data-history-step=undo]').click();
        await tissues.waitFor({state:'detached'});
        await page.locator('[data-history-step=redo]').click();
        await tissues.waitFor();
        await shop('edit-list').click();
        await action('freehand').click();
        assert.match(await area.inputValue(),/8 lemons/);
        await area.fill('Cabbage');
        await action('review').click();
        await action('commit').click();
        await action('keep').click();
        await action('back').click();
        await action('back').click();
        await action('confirm').click();
        await tissues.waitFor();
        assert.equal(writes.length,1);
        await toggle.click();
        await shop('by-item').click();
        await action('add').click();
        await cart.locator('[name=name]').fill('Baby spinach');
        await action('insert').click();
        await action('freehand').click();
        assert.match(await area.inputValue(),/Baby spinach/);
        await area.fill((await area.inputValue()).replace('Baby spinach','3 bags Baby spinach'));
        await action('review').click();
        await cart.locator('.le-diff').getByText(/Baby spinach/).first().waitFor();
        await action('back').click();
        await action('back').click();
        await action('confirm').click();
        await tissues.waitFor();
        assert.equal(writes.length,1);
        await shop('edit-list').click();
        await action('freehand').click();
        const beforeReorder=await area.inputValue();
        await area.fill(beforeReorder.replace('8 lemons\n2 avocados','2 avocados\n8 lemons'));
        await action('by-item').click();
        await action('undo').waitFor();
        const names=await cart.locator('[data-le=row] span:first-child').allTextContents();
        assert(names.indexOf('avocados')>=0 && names.indexOf('avocados')<names.indexOf('lemons'));
        await action('freehand').click();
        assert.match(await area.inputValue(),/2 avocados\n8 lemons/);
        await shot('edited');
        await action('by-item').click();
        await action('undo').click();
        await action('freehand').click();
        assert.equal(await area.inputValue(),beforeReorder);
        const beforeFailure=await area.inputValue();
        await area.fill(beforeFailure+'\nDish brush');
        await action('review').click();
        // A transient application failure must keep the draft editable for retry.
        await page.route('**/api/shopping/workspace?**',route=>{
            if(route.request().method()==='POST' && route.request().postDataJSON().action==='edit') {
                return route.fulfill({json:{ok:false,error:'Fixture save failed'}});
            }
            return route.continue();
        });
        await action('commit').click();
        await cart.getByText('Fixture save failed').waitFor();
        await action('back').click();
        assert.equal(await area.inputValue(),beforeFailure+'\nDish brush');
        await page.unroute('**/api/shopping/workspace?**');
        await action('back').click();
        await action('confirm').click();
        await tissues.waitFor();
        await shop('edit-list').click();
        await action('freehand').click();
        assert.equal(await area.inputValue(),beforeFailure);
        await area.fill(beforeFailure+'\n2 lemons');
        await action('review').click();
        await duplicate.selectOption('separate');
        assert(await action('commit').isEnabled());
        await duplicate.selectOption('combine');
        await action('back').click();
        await action('by-item').click();
        await action('freehand').click();
        await area.fill((await area.inputValue())+'\nDish brush');
        await action('review').click();
        await action('commit').click();
        await cart.locator('[data-shop-lines]').getByText('Dish brush',{exact:true}).waitFor();
        await shop('edit-list').click();
        await action('freehand').click();
        assert.doesNotMatch(await area.inputValue(),/lemons/);
        await cart.locator('.le-protected summary').click();
        await cart.locator('.le-protected li').filter({hasText:'lemons'}).waitFor();
        const raw=(await area.inputValue())+'\nCloth napkins';
        await area.fill(raw);
        await action('review').click();
        const api=base+'/api/shopping/workspace?viewer_user_id=user-a&view=cart';
        const latest=await (await page.request.get(api)).json();
        const concurrent=await page.request.post(api,{
            headers:{'X-CSRF-Token':latest.csrf},
            data:{action:'edit',revision:latest.revision,list:latest.active,additions:[{name:'Laundry soap'}]},
        });
        assert.equal(concurrent.status(),200);
        await page.evaluate(()=>window.shoppingWorkspace.refresh());
        await cart.getByText(/changed elsewhere/).waitFor();
        assert(await action('commit').isDisabled());
        await action('back').click();
        assert.equal(await area.inputValue(),raw);
        await action('back').click();
        await action('confirm').click();
        await cart.locator('[data-shop-lines]').getByText('Laundry soap',{exact:true}).waitFor();
        assert.deepEqual(errors,[]);
        console.log(JSON.stringify({ok:true}));
    } catch(error) {
        await shot('failed');
        console.error(error);
        process.exitCode=1;
    } finally {await browser.close();}
})();
