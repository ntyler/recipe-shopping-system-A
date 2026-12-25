const {chromium}=require(process.argv[1]);
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const base=process.argv[2];
const {cookie}=JSON.parse(fs.readFileSync(0,'utf8'));
(async()=>{
    const browser=await chromium.launch({channel:'chrome'});
    const page=await browser.newPage({viewport:{width:1912,height:914},reducedMotion:'reduce'});
    const errors=[],output=process.env.RECIPE_SCREENSHOTS;
    page.setDefaultTimeout(26000);
    await page.context().addCookies([{...cookie,url:base}]);
    page.on('pageerror',error=>errors.push(error.message));
    await page.route('**/*',r=>{
        const u=new URL(r.request().url());
        // Match the single pre-staged synthetic scan in this isolated fixture.
        if (u.pathname==='/api/recipe_preview') {
            const body=r.request().postDataJSON();
            if (body.product_session) body.product_session='7'.repeat(32);
            return r.continue({postData:JSON.stringify(body)});
        }
        if (u.hostname==='example.invalid') return r.fulfill({contentType:'image/svg+xml',body:
            '<svg xmlns="http://www.w3.org/2000/svg" width="220" height="360"><rect fill="#183659" x="18" y="32" width="184" height="310"/><rect fill="#ccc" x="130" y="12" width="52" height="20"/><rect fill="#ffebc3" x="18" y="135" width="184" height="207"/><text x="110" y="76" fill="#fff" text-anchor="middle">SAMPLE</text><text x="110" y="169" text-anchor="middle">'+(u.pathname.includes('back')?'BACK':'Chicken Broth')+'</text><circle cx="110" cy="254" r="63" fill="#ecb23b"/></svg>'});
        if (u.origin!==base || u.pathname.endsWith('/firebase-auth.js')) return r.fulfill({contentType:'text/javascript',body:''});
        if (u.pathname==='/api/device-status') return r.fulfill({json:{ok:true}});
        return r.continue();
    });
    const loc=s=>page.locator(s).first();
    const click=s=>loc(s).click();
    const paint=()=>page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done()))));
    const metrics={};
    async function snap(name) {
        await paint();
        const measure=metrics[name]=await page.evaluate(()=>{
            const box=s=>{
                const el=document.querySelector(s);
                if(!el) return null;
                const {x,y,width,height}=el.getBoundingClientRect();
                return [x,y,width,height,el.scrollWidth-el.clientWidth].map(Math.round);
            };
            return Object.fromEntries(['.app-topbar','.app-sidebar','.app-main-shell','.shop-drawer:not([hidden])','#shopProduct','#appContent','.recipe-preview-actions','.recipe-preview-columns','#notificationBell','.shop-cart','.app-account-button','.shop-buy'].map(s=>[s,box(s)]));
        });
        if(output) {
            await page.screenshot({path:path.join(output,name+'.png')});
            fs.writeFileSync(path.join(output,'metrics.json'),JSON.stringify(metrics,null,2));
        }
        return measure;
    }
    try {
        await page.goto(base+'/recipe/edit?viewer_user_id=user-a&url='+encodeURIComponent('https://example.com/dish0')+'#recipe-preview');
        await page.evaluate(()=>window.aiPantryTheme.setPreference('dark'));
        await loc('.reading-bulk').waitFor();
        await loc('.shop-cart[aria-label*="1 active"]').waitFor();
        const wide=await snap('01-recipe-wide');
        await click('#notificationBell');
        await loc('#notificationPopover .notice-row').waitFor();
        const dock=await snap('02-recipe-notifications');
        assert.equal(wide['.app-topbar'][3],64);
        assert.ok(Math.abs(wide['.app-main-shell'][2]-1682)<=15);
        assert.ok(Math.abs(dock['.app-main-shell'][2]-1302)<=15,JSON.stringify(dock));
        await click('[data-filter=unread]');
        await click('#notificationPopover [data-notice-all]');
        await loc('#notificationBell[aria-label="Notifications"]').waitFor();
        await page.keyboard.press('Escape');
        await click('.shop-menu');
        assert.equal(await loc('.app-sidebar').evaluate(n=>n.offsetWidth),72);
        await click('.shop-cart');
        await click('#shopCart [data-shop=browse]');
        await click('.shop-modal [data-shop=product]');
        await loc('#shopProduct .shop-used a').waitFor();
        const choices=page.locator('.shop-offer input');
        await choices.nth(2).check();
        assert.ok(await loc('[data-shop=add]').isDisabled());
        await choices.first().check();
        await click('[data-shop=plus][data-id=""]');
        let failOnce=true;
        await page.route('**/api/shopping/workspace?*',route=>{
            if (!failOnce || route.request().method()!=='POST') return route.fallback();
            failOnce=false;
            return route.fulfill({status:503,json:{ok:false,error:'Retry test.'}});
        });
        const retry=page.waitForResponse(r=>r.url().includes('/api/shopping/workspace') && r.request().method()==='GET' && r.ok());
        await click('[data-shop=add]');
        await loc('.shop-status').filter({hasText:'Retry test'}).waitFor();
        await (await retry).finished();
        await paint();
        assert.equal(await page.locator('#shopCart .shop-step').count(),0);
        await click('[data-shop=add]');
        await loc('#shopCart .shop-step').waitFor();
        await page.waitForFunction(()=>!document.querySelector('.shop-status').textContent);
        const pd=await snap('03-product-shopping-list');
        assert.ok(Math.abs(pd['.app-main-shell'][2]-1460)<=15);
        assert.match(await loc('#shopCart .shop-foot').innerText(),/8\.50/);
        assert.equal(await page.locator('.shop-offer').count(),3);
        assert.equal(await loc('.shop-assessment').getAttribute('data-result'),'review');
        await click('[data-shop=zoom]');
        await page.keyboard.press('Escape');
        await page.getByRole('button',{name:/32 fl oz/}).first().click();
        assert.equal(await page.locator('.shop-offer').count(),1);
        assert.equal(await loc('.shop-assessment').getAttribute('data-result'),'none');
        await click('#shopCart [data-shop=minus]');
        await page.waitForFunction(()=>document.querySelector('#shopCart output')?.textContent==='1');
        await click('#shopCart [data-shop=delivery]');
        await loc('#shopCart [data-shop=delivery][aria-pressed=true]').waitFor();
        await click('.shop-location');
        await loc('.shop-modal [data-shop=address]').waitFor();
        await snap('location');
        await click('.shop-modal [data-shop=address]');
        await page.waitForFunction(()=>document.querySelector('.shop-location span').textContent==='Work');
        await page.waitForFunction(()=>!document.querySelector('.shop-status').textContent);
        await page.setViewportSize({width:390,height:844});
        await page.keyboard.press('Escape');
        assert.ok(await loc('.app-topbar .app-global-search').isVisible());
        assert.ok(await loc('.app-topbar .pp-trigger').isVisible());
        assert.ok(await loc('#appContent').evaluate(n=>n.inert && getComputedStyle(n).opacity==='0'));
        const mobileProduct=await snap('phone-product');
        assert.ok(mobileProduct['#shopProduct'][4]<=1 && mobileProduct['.app-topbar'][4]<=1);
        await page.setViewportSize({width:1912,height:914});
        await page.goBack();
        await loc('#shopProduct').waitFor({state:'hidden'});
        assert.ok(await loc('#appContent').evaluate(n=>!n.inert));
        await click('#notificationBell');
        await page.keyboard.press('Escape');
        await click('.shop-menu');
        for(const [width,height] of [[1920,1080],[1366,768],[1280,900],[768,1024],[430,860],[390,844],[844,390],[320,568]]) {
            await page.setViewportSize({width,height});
            const m=await snap('recipe-'+width);
            assert.ok(m['.app-topbar'][4]<=1,JSON.stringify(m));
            await click('#notificationBell');
            await snap('notices-'+width);
            await page.keyboard.press('Escape');
        }
        await page.setViewportSize({width:1366,height:768});
        await page.evaluate(()=>document.documentElement.style.fontSize='125%');
        const bigger=await snap('text-125');
        assert.ok(await page.locator('#reading-links a:visible').evaluateAll(
            links=>links.length>0 && links.every(a=>a.offsetHeight<60 && a.scrollWidth<=a.clientWidth+1)));
        assert.ok(bigger['.app-topbar'][4]<=1 && bigger['#appContent'][4]<=1,JSON.stringify(bigger));
        await page.evaluate(()=>document.documentElement.style.removeProperty('font-size'));
        await page.setViewportSize({width:320,height:568});
        await page.evaluate(()=>window.aiPantryTheme.setPreference('light'));
        await click('.shop-menu');
        await snap('phone-menu');
        await page.keyboard.press('Tab');
        assert.ok(await page.evaluate(()=>document.activeElement.closest('#appMobileNavigationDrawer')!==null));
        await page.keyboard.press('Escape');
        await loc('.shop-menu:focus').waitFor();
        await click('.shop-cart');
        await snap('phone-list');
        await page.keyboard.press('Escape');
        await page.setViewportSize({width:1912,height:914});
        await page.reload();
        await loc('.reading-bulk').waitFor();
        assert.equal(await loc('.app-sidebar').evaluate(n=>n.offsetWidth),230);
        await click('.shop-cart');
        await loc('#shopCart .shop-step').waitFor();
        await click('#shopCart [data-shop=remove]');
        await loc('#shopCart .shop-step').waitFor({state:'hidden'});
        await click('.shop-cart');
        await click('.app-sidebar [data-shop=history]');
        await loc('.shop-modal details').waitFor();
        await snap('history');
        await page.keyboard.press('Escape');
        await page.goto(base+'/#shoppingListsPage');
        await click('.shop-cart');
        await loc('#shopCart [data-shop=list]').selectOption('second');
        await page.waitForFunction(()=>document.querySelector('#shopCart .shop-line')?.textContent.includes('empty'));
        await snap('spa');
        await loc('#shopCart [data-shop=list]').selectOption('large');
        await page.waitForFunction(()=>document.querySelectorAll('#shopCart .shop-line').length===150);
        await page.setViewportSize({width:320,height:568});
        await page.locator('#shopCart .shop-line').last().scrollIntoViewIfNeeded();
        assert.ok(await loc('#shopCart .shop-scroll').evaluate(n=>n.scrollWidth<=n.clientWidth+1 && n.scrollTop>0));
        assert.ok(await loc('#shopCart [data-shop=full]').evaluate(n=>n.getBoundingClientRect().bottom<=innerHeight));
        await page.keyboard.press('Escape');
        await page.setViewportSize({width:1912,height:914});
        await page.evaluate(()=>window.openSettingsSection('screen-preview',{targetId:'settingsScreenPreviewPanel'}));
        await click('#openScreenPreview');
        for (const [mode,w,h] of [['computer',1280,900],['phone',390,844],['rotate',844,390],['custom',430,860],['live',0,0]]) {
            if (mode==='rotate') await page.evaluate(()=>window.rotatePhonePreview());
            else await page.evaluate(m=>window.setScreenPreviewMode(m),mode);
            if (w) {
                await snap('preview-'+mode);
                await page.waitForFunction(([width,height])=>{
                    const frame=document.getElementById('screenPreviewFrame');
                    return frame?.clientWidth===width && frame.clientHeight===height;
                },[w,h]);
            }
        }
        console.log(JSON.stringify({errors}));
    } catch(error) {
        await snap('failure');
        throw Error(error.message+' '+JSON.stringify(errors));
    } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exit(1);});
