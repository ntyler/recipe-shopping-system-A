const {chromium}=require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const {cookie,url,names}=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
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
            && request.postDataJSON().action!=='preview_items') writes.push(request.postDataJSON());
    });
    const cart=page.locator('#shopCart');
    const shop=name=>cart.locator('[data-shop="'+name+'"]');
    const action=name=>cart.locator('[data-le="'+name+'"]').first();
    const area=cart.locator('#le-text');
    const filter=cart.locator('#le-filter');
    const editable=()=>filter.selectOption('editable');
    const shot=async name=>{
        if(process.env.FREEHAND_SHOTS) await page.screenshot({path:path.join(process.env.FREEHAND_SHOTS,name+'.png')});
    };
    const lock=name=>cart.getByRole('button',{name:'Details for '+name,exact:true});
    const popup=cart.locator('.le-source');
    const locks=cart.locator('.le-locked > span');
    const fields=cart.locator('.le-run textarea');
    const values=()=>fields.evaluateAll(nodes=>nodes.map(t=>t.value).join('\n'));
    const fits=async()=>{
        await page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
        assert(await cart.evaluate(el=>el.scrollWidth<=el.clientWidth+1 &&
            [...el.querySelectorAll('.le-paper, .le-source, .le-actions, #le-filter')].every(e=>
                e.scrollWidth<=e.clientWidth+1 && e.getBoundingClientRect().right<=innerWidth+1)));
    };
    try {
        await page.context().addCookies([{...cookie,url:base}]);
        await page.route('https://example.invalid/front.png',route=>route.fulfill({
            contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24"/>',
        }));
        await page.addInitScript(()=>localStorage.setItem('item-checked:sponges','1'));
        await page.goto(base+'/recipe/edit?viewer_user_id=user-a&url='+encodeURIComponent(url)+'#recipe-preview');
        await page.evaluate(()=>window.aiPantryTheme.setPreference('dark'));
        await page.locator('.reading-bulk').first().waitFor();
        assert(await page.locator('.recipe-preview-actions').first().isVisible());
        assert.equal(await page.locator('vite-error-overlay, nextjs-portal [data-nextjs-dialog-overlay]').count(),0);
        await page.locator('.shop-cart').first().click();
        await page.locator('#shopCart [data-shop=view-shopping-list]').click();
        await cart.locator('[data-shop-lines]').getByText('Lemons',{exact:true}).waitFor();
        await shop('edit-options').click();
        await shop('freehand').click();
        await filter.waitFor();
        await fits();
        await shot('all-desktop');
        assert.equal(await filter.inputValue(),'all');
        assert.deepEqual(await filter.locator('option').allTextContents(),
            ['All items (226)','Editable only (44)','Linked only (176)']);
        const locked=await locks.allTextContents();
        const blockedDrop=await locks.first().evaluate(el=>{
            const dataTransfer=new DataTransfer();
            dataTransfer.setData('text/plain','Replace everything');
            return !el.dispatchEvent(new DragEvent('drop',{bubbles:true,cancelable:true,dataTransfer}));
        });
        assert.equal(blockedDrop,true);
        assert(await action('review').isDisabled());
        const lines=(await values()).split('\n').filter(t=>t && !t.startsWith('===')).concat(locked);
        assert.equal(lines.length,names.length);
        for(const name of names) assert.equal(lines.filter(t=>t===name || t.endsWith(' '+name)).length,names.filter(n=>n===name).length,name);
        assert.doesNotMatch(await values(),/Cloths|Sponges|Napkins|Decaf coffee|Garlic|Imported spice/);
        await lock('Garlic').click();
        assert.doesNotMatch(await cart.locator('#le-feedback').textContent(),/Drop text/);
        await popup.getByText(/Roasted potatoes/).waitFor();
        await popup.getByText(/Garden soup/).waitFor();
        assert.equal(await popup.locator('a[href*="recipe/edit"]').count(),3);
        await shot('source');
        await page.keyboard.press('Escape');
        assert(await popup.isHidden());
        assert(await lock('Garlic').evaluate(b=>document.activeElement===b));
        for(const theme of ['light','dark']) {
            await page.evaluate(t=>window.aiPantryTheme.setPreference(t),theme);
            for(const width of [320,375,390,430,768,1024,1366,1440,1920]) {
                await page.setViewportSize({width,height:width===320?568:width<768?844:900});
                await fits();
                if(width===390) {
                    await shot('all-mobile-'+theme);
                    await lock('Garlic').tap();
                    await fits();
                    await shot('source-mobile-'+theme);
                    await cart.locator('.le-context').tap();
                    assert(await popup.isHidden());
                }
            }
        }
        await page.setViewportSize({width:1440,height:900});
        await filter.selectOption('linked');
        assert.equal(await fields.count(),0);
        assert.equal(await locks.count(),176);
        await fits();
        await shot('linked');
        await lock('Pantry staple 168').click();
        await popup.locator('[data-open-item]').click();
        await cart.locator('.le-inline').waitFor();
        assert.equal(await cart.locator('[data-le=row][aria-expanded=true]').getByText('Pantry staple 168').count(),1);
        await action('freehand').click();
        await filter.selectOption('all');
        await lock('Garlic').click();
        await popup.locator('[data-insert-below]').click();
        const slot=cart.getByPlaceholder('Type an item…');
        await slot.fill('Fresh basil');
        await slot.press('Control+a');
        await slot.press('Backspace');
        assert.deepEqual(await locks.allTextContents(),locked);
        await slot.press('Control+z');
        assert.equal(await slot.inputValue(),'Fresh basil');
        await filter.selectOption('linked');
        await filter.selectOption('all');
        assert.equal(await slot.inputValue(),'Fresh basil');
        await editable();
        const initial=await area.inputValue();
        assert.match(initial,/Fresh basil/);
        await fits();
        await shot('editable');
        await area.fill('Bread\n'+initial);
        await filter.selectOption('all');
        assert.equal(await area.inputValue(),'Bread');
        await area.fill('Whole wheat bread');
        await editable();
        assert.match(await area.inputValue(),/^Whole wheat bread\n\n=== PRODUCE ===/);
        await area.fill(initial);
        await area.press('Control+a');
        await area.press('Delete');
        await action('review').click();
        await cart.getByText(/Use Clear this list/).waitFor();
        await area.press('Control+z');
        assert.equal(await area.inputValue(),initial);
        await area.fill(initial+'\n2 Garlic\n2 pkg Chicken broth');
        await action('review').click();
        const duplicate=cart.locator('.le-diff select[name=mode]');
        await duplicate.first().waitFor();
        assert.equal(await duplicate.count(),2);
        assert.equal(await duplicate.locator('[value=combine]').count(),0);
        assert(await action('commit').isDisabled());
        await action('back').click();
        await area.fill(initial.replace('5 Lemons','8 Lemons').replace('Paper towels\n',''));
        await filter.selectOption('linked');
        await filter.selectOption('all');
        assert.match(await values(),/Fresh basil/);
        assert.match(await values(),/8 Lemons/);
        assert.deepEqual(await locks.allTextContents(),locked);
        await lock('Garlic').click();
        await popup.locator('[data-open-item]').click();
        await cart.locator('.le-inline').waitFor();
        await action('freehand').click();
        assert.match(await values(),/Fresh basil/);
        assert.match(await values(),/8 Lemons/);
        assert.doesNotMatch(await values(),/Paper towels/);
        assert.equal(await slot.inputValue(),'Fresh basil');
        await action('review').click();
        await action('commit').waitFor();
        await shot('changes');
        assert.equal(writes.length,0);
        await action('commit').click();
        await shop('edit-list').waitFor();
        assert.equal(writes.length,1);
        assert.equal(writes[0].freehand,true);
        assert.deepEqual(writes[0].additions.map(a=>a.name),['Fresh basil']);
        assert.equal(writes[0].changes.length,2);
        const basil=cart.locator('[data-shop-lines]').getByText('Fresh basil',{exact:true});
        await basil.waitFor();
        await page.locator('[data-history-step=undo]').click();
        await basil.waitFor({state:'detached'});
        await page.locator('[data-history-step=redo]').click();
        await basil.waitFor();
        assert.deepEqual(errors,[]);
        console.log(JSON.stringify({ok:true}));
    } catch(error) {
        await shot('all-failed');
        console.error(error,errors);
        process.exitCode=1;
    } finally {await browser.close();}
})();
