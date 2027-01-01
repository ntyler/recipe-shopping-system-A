const {chromium}=require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const base=process.argv[2];
const {cookie,totals,estimates,mealHtml,purchaseHistory}=JSON.parse(fs.readFileSync(0,'utf8'));
(async()=>{
    const browser=await chromium.launch({channel:'chrome'});
    const page=await browser.newPage({viewport:{width:1912,height:914},reducedMotion:'reduce'});
    const errors=[],output=process.env.RECIPE_SCREENSHOTS;
    page.setDefaultTimeout(26000);
    if (estimates==='performance') {
        await page.addInitScript(() => {
            new MutationObserver((_, observer) => {
                if (!document.querySelector('.recipe-preview-ingredients .recipe-task-row')) return;
                observer.disconnect();
                requestAnimationFrame(() => requestAnimationFrame(() => {
                    window.recipePaint = performance.now();
                }));
            }).observe(document, {childList:true, subtree:true});
        });
    }
    await page.context().addCookies([{...cookie,url:base}]);
    page.on('pageerror',error=>errors.push(error.message));
    await page.route('**/*',r=>{
        const u=new URL(r.request().url());
        if (mealHtml && u.pathname==='/test-log-meal') return r.fulfill({contentType:'text/html',body:mealHtml});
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
        if (purchaseHistory) {
            await page.goto(base+'/');
            const open=()=>click('.app-sidebar [data-purchase-history-link]');
            const historyPage=page.locator('#purchaseHistoryPage');
            const hide=historyPage.getByRole('checkbox',{name:'Hide AI-Inferred Recipe badges'});
            const trip=historyPage.locator('.ph-detail');
            const badges=trip.locator('.shop-inferred:visible');
            await open();
            assert.equal(await hide.count(), 0);
            await trip.getByRole('heading',{name:'Weekend'}).waitFor();
            assert.match(await trip.innerText(),/Potatoes · Soup · Salad/);
            assert.equal(await badges.count(),0);
            await snap('purchase-history-default');
            await page.evaluate(() => setRecipeBadgesHidden(false));
            assert.equal(await badges.count(),2);
            assert(await trip.getByText('Onions').isVisible());
            await historyPage.getByRole('searchbox').fill('Soup');
            assert.equal(await historyPage.locator('[data-trip]').count(),1);
            await page.reload();
            await trip.getByText('Onions').waitFor();
            assert.equal(await badges.count(),2);
            await page.evaluate(() => setRecipeBadgesHidden(true));
            assert.equal(await badges.count(),0);
            console.log(JSON.stringify({errors}));
            return;
        }
        await page.goto(base+'/recipe/edit?viewer_user_id=user-a&url='+encodeURIComponent('https://example.com/dish0')+'#recipe-preview');
        await page.evaluate(()=>window.aiPantryTheme.setPreference('dark'));
        await loc('.reading-bulk').waitFor();
        if (estimates==='performance') {
            const timings=await require('./shopping_performance.cjs')({page,loc,click,paint});
            console.log(JSON.stringify({errors,timings}));
            return;
        }
        if (estimates) {
            await require('./shopping_estimates.cjs')({page,loc,click,snap,paint,errors,output,estimates});
            console.log(JSON.stringify({errors}));
            return;
        }
        if (totals) {
            const scenario = totals===true ? './shopping_totals.cjs' : './shopping_source_quantities.cjs';
            await require(scenario)({page,loc,click,snap,paint,errors,output,totals});
            console.log(JSON.stringify({errors}));
            return;
        }
        await loc('.shop-cart[aria-label*="3 active"]').waitFor();
        assert.equal(await loc('[data-jump=overview]').getAttribute('aria-current'),'location');
        const wide=await snap('01-recipe-wide');
        await click('.shop-cart');
        const cartLayout=()=>loc('#shopCart').evaluate(el=>{
            const {x,width}=el.getBoundingClientRect();
            const bounds=selector=>{
                const {x,y,width,height}=el.querySelector(selector).getBoundingClientRect();
                return {x,y,width,height};
            };
            const title=el.querySelector('.shop-cart-header h2');
            const {x:left,y:top,height}=title.getBoundingClientRect();
            const {fontSize,fontWeight,letterSpacing}=getComputedStyle(title);
            const badge=getComputedStyle(title.querySelector('.shop-cart-count'));
            const button=bounds('.shop-view-switch');
            return {x,width,mainWidth:document.querySelector('.app-main-shell').getBoundingClientRect().width,
                title:{left,top,height,fontSize,fontWeight,letterSpacing},
                picker:bounds('.shop-cart-picker'),listSelect:bounds('.shop-cart-picker select'),
                badge:{color:badge.color,background:badge.backgroundColor,radius:badge.borderRadius,fontSize:badge.fontSize},
                button:{right:button.x+button.width,y:button.y,height:button.height},
                close:bounds('[data-shop=close]'),icon:bounds('[data-shop=close] svg')};
        });
        const actionStyle=selector=>loc('#shopCart '+selector).evaluate(button=>{
            const {borderTop,color,fontSize,fontWeight}=getComputedStyle(button);
            const {width,height}=button.querySelector('svg').getBoundingClientRect();
            return {borderTop,color,fontSize,fontWeight,width,height,buttonHeight:button.offsetHeight};
        });
        for (const [width,expected,height=914] of [[320,320,568],[390,390],[844,460,390],[1339,460],[1340,440],[1500,450],[1912,480]]) {
            await page.setViewportSize({width,height});
            await loc('#shopCart .shop-recipe-count:not(:empty)').waitFor();
            await paint();
            const recipes=await cartLayout();
            const recipeStyle=await actionStyle('[data-shop=recipe-ingredients]');
            assert.match(recipeStyle.borderTop,/^0px/,'Borderless ingredient disclosure at '+width);
            const toggle=loc('#shopCart [data-shop=recipe-ingredients]');
            const chevron=()=>toggle.evaluate(el=>getComputedStyle(el,'::after').content);
            assert.equal(await chevron(),'none','No ingredient chevron at '+width);
            const pickerStyle=await actionStyle('.shop-cart-picker');
            assert.match(pickerStyle.borderTop,/^0px/);
            assert.match((await actionStyle('[data-shop=view-shopping-list]')).borderTop,/^0px/);
            assert.equal(recipes.width,expected);
            assert.equal(recipes.close.x+recipes.close.width,recipes.button.right);
            assert.equal(recipes.picker.x,recipes.title.left);
            assert.equal(recipes.picker.y,recipes.button.y);
            assert.ok(recipes.listSelect.width>=recipes.picker.width-2 && recipes.listSelect.height>=recipes.picker.height-2);
            assert.ok(recipes.title.top+recipes.title.height<=recipes.picker.y);
            assert.equal(recipes.close.width,44);
            assert.equal(recipes.close.height,44);
            const closeStyle=await actionStyle('[data-shop=close]');
            assert.match(closeStyle.borderTop,/^0px/);
            const iconStyle=await actionStyle('[data-shop=remove-recipe]');
            assert.match(iconStyle.borderTop,/^0px/);
            assert.equal(iconStyle.color,closeStyle.color,'Neutral removal icon at '+width);
            const trash=await loc('#shopCart [data-shop=remove-recipe]').boundingBox();
            assert.equal(trash.width,recipes.close.width);
            assert.ok(trash.x+trash.width<=recipes.close.x+recipes.close.width);
            const servings=loc('#shopCart .shop-recipe-servings input');
            const field=await servings.boundingBox();
            const headings=page.locator('#shopCart .shop-recipe-headings span');
            assert.deepEqual(await headings.allInnerTexts(),['Image','Recipe','Servings','Remove']);
            assert.equal(await page.locator('#shopCart .shop-recipe-servings[data-field=servings] > span').count(),0);
            const [imageHeading,recipeHeading,column,removeHeading]=await Promise.all(
                (await headings.all()).map(heading=>heading.boundingBox()));
            const thumbnail=await loc('#shopCart .shop-recipe-photo').boundingBox();
            assert.equal(imageHeading.y,column.y,'Image on the same line as Servings at '+width);
            assert.equal(imageHeading.x+imageHeading.width/2,thumbnail.x+thumbnail.width/2,
                'Image centered over the thumbnail at '+width);
            assert.equal(removeHeading.y,column.y,'Remove on the same line as Servings at '+width);
            assert.ok(Math.abs(removeHeading.x+removeHeading.width/2-trash.x-trash.width/2)<0.5,
                'Remove centered over the trash icon at '+width);
            assert.equal(column.x+column.width/2,field.x+field.width/2,'Servings header centered at '+width);
            assert.ok(column.y+column.height<=field.y);
            const ingredients=await toggle.boundingBox();
            const recipeName=await loc('#shopCart .shop-recipe-title a').boundingBox();
            assert.equal(recipeHeading.x,recipeName.x,'Recipe header aligned with names at '+width);
            assert.equal(recipeHeading.y,column.y,'Cart headings on the same line at '+width);
            assert.equal(recipeHeading.height,column.height,'Recipe heading stays on one line at '+width);
            const recipeRow=await loc('#shopCart .shop-recipes li').boundingBox();
            assert.equal(ingredients.x,recipeName.x);
            assert.equal(ingredients.y,recipeName.y+recipeName.height,'Count directly beneath recipe name at '+width);
            assert.ok(ingredients.x+ingredients.width<=recipeName.x+recipeName.width);
            const servingStyle=await actionStyle('[data-shop=recipe-step]:last-child');
            assert.equal(await servings.evaluate(el=>getComputedStyle(el).borderTop),servingStyle.borderTop);
            for (const selector of ['[data-shop=recipe-step]:first-child','[data-shop=recipe-step]:last-child']) {
                assert.deepEqual(await actionStyle(selector),servingStyle,'Serving button style for '+selector+' at '+width);
                const step=await loc('#shopCart '+selector).boundingBox();
                assert.equal(step.width,trash.width);
                assert.equal(field.width,step.width);
                assert.equal(field.height,step.height);
                assert.equal(field.y,step.y);
                assert.equal(Math.abs(field.x-step.x),field.width,'Joined serving control at '+width);
                assert.equal(step.y+step.height/2,trash.y+trash.height/2,'Serving and remove buttons aligned at '+width);
                assert.ok(step.x+step.width<=trash.x);
            }
            if (width===1912) await snap('recipe-controls');
            await click('#shopCart [data-shop=view-shopping-list]');
            await loc('#shopCart [data-shop=view-recipes]').waitFor();
            await paint();
            assert.deepEqual(await cartLayout(),recipes,'Switching to ingredients at '+width);
            assert.deepEqual(await actionStyle('[data-shop=close]'),closeStyle,'Shopping list close style at '+width);
            const [select,edit,menu]=await Promise.all(['.pick-start','[data-shop=edit-list]','[data-shop=edit-options]']
                .map(selector=>loc('#shopCart .shop-list-actions '+selector).boundingBox()));
            assert.equal(select.x,recipes.title.left);
            assert.equal(select.y,edit.y);
            assert.equal(select.height,edit.height);
            assert.equal(select.width,edit.width+menu.width,'Equal action widths at '+width);
            assert.equal(edit.x+edit.width,menu.x);
            assert.equal(menu.x+menu.width,recipes.button.right);
            const [add,finish]=await Promise.all(['[data-shop=quick-add]','[data-pb=finish]']
                .map(selector=>loc('#shopCart .pb-actions '+selector).boundingBox()));
            assert.equal(add.x,select.x);
            assert.equal(finish.x,edit.x);
            assert.equal(add.width,select.width);
            assert.equal(finish.width,select.width);
            const selectStyle=await actionStyle('.pick-start');
            assert.deepEqual(await actionStyle('.shop-cart-picker'),pickerStyle);
            assert.equal(servingStyle.color,selectStyle.color);
            assert.equal(servingStyle.borderTop,selectStyle.borderTop);
            for (const selector of ['[data-shop=edit-list]','[data-pb=finish]','[data-shop=full]']) {
                assert.deepEqual(await actionStyle(selector),selectStyle,'Neutral action style for '+selector+' at '+width);
            }
            assert.match((await actionStyle('[data-shop=view-recipes]')).borderTop,/^0px/);
            assert.equal(await loc('#shopCart .pb-actions .shop-primary').getAttribute('data-shop'),'quick-add');
            assert.ok(await loc('#shopCart .shop-pantry-filter').isHidden());
            for (const selector of ['.st-switch','.le-tools summary','.shop-place','[data-shop=full]']) {
                const row=await loc('#shopCart '+selector).boundingBox();
                assert.equal(row.x,select.x);
                assert.equal(row.x+row.width,recipes.button.right);
            }
            // Click again without letting a locator move the pointer to the new button.
            await page.mouse.down();
            await page.mouse.up();
            await loc('#shopCart .shop-recipe-count:not(:empty)').waitFor();
            await paint();
            assert.deepEqual(await cartLayout(),recipes,'Switching to recipes at '+width);
            await toggle.press('Enter');
            assert.equal(await chevron(),'none','No expanded ingredient chevron at '+width);
            const [addIngredient,resetAll]=await Promise.all(['[data-shop=ingredient-add]','[data-shop=recipe-reset]']
                .map(selector=>loc('#shopCart '+selector).boundingBox()));
            assert.deepEqual(await actionStyle('[data-shop=recipe-reset]'),selectStyle,'Secondary reset action at '+width);
            assert.equal(await loc('#shopCart .shop-recipe-actions .shop-primary').getAttribute('data-shop'),'ingredient-add');
            assert.notEqual((await actionStyle('[data-shop=ingredient-add]')).color,selectStyle.color);
            assert.equal(addIngredient.width,resetAll.width);
            assert.equal(addIngredient.y,resetAll.y);
            assert.ok(addIngredient.x+addIngredient.width<resetAll.x);
            const [pencil,bin]=await Promise.all(['[data-shop=ingredient-quantity] .shop-ingredient-icon','[data-shop=ingredient-remove]'].map(async selector=>{
                assert.deepEqual(await actionStyle(selector),iconStyle,'Ingredient icon style for '+selector+' at '+width);
                return loc('#shopCart '+selector).boundingBox();
            }));
            assert.equal(pencil.width,trash.width);
            assert.equal(bin.width,trash.width);
            assert.equal(pencil.y,bin.y);
            assert.ok(pencil.x+pencil.width<bin.x && bin.x+bin.width<=recipeRow.x+recipeRow.width);
            if (width===320 || width===1912) await snap('ingredient-actions-'+width);
            await toggle.press('Enter');
        }
        await loc('#shopCart').getByRole('button',{name:'Close Recipes in cart'}).click();
        assert.ok(await loc('#shopCart').isHidden());
        await click('.shop-cart');
        await click('#shopCart [data-shop=view-shopping-list]');
        assert.equal(await page.locator('#shopCart .shop-category').count(),2);
        assert.equal(await page.locator('#shopCart .shop-line').count(),3);
        assert.equal(await loc('#shopCart h2 .shop-item-count').innerText(),'3');
        const toolsSummary=loc('#shopCart .le-tools summary');
        const fixUnits=loc('#shopCart .le-tools [data-estimate=units]');
        await toolsSummary.click();
        assert.ok(await fixUnits.isVisible());
        await toolsSummary.press('Enter');
        assert.ok(await fixUnits.isHidden());
        const quantities=loc('#shopCart').getByRole('group',{name:'Shopping quantities'});
        for (const name of ['Detailed','Combined']) {
            await quantities.getByRole('button',{name,exact:true}).click();
            assert.equal(await quantities.getByRole('button',{pressed:true}).innerText(),name);
            const fills=await quantities.locator('button').evaluateAll(buttons=>buttons.map(b=>getComputedStyle(b).backgroundColor));
            assert.notEqual(fills[0],fills[1]);
        }
        assert.equal(await page.locator('#shopCart [data-shop=list]').count(),1);
        const listPicker=page.locator('#shopCart .shop-cart-picker select');
        await listPicker.selectOption({label:'Current recipe list'});
        await loc('#shopCart .shop-recipe-count:not(:empty)').waitFor();
        await listPicker.selectOption('current');
        await loc('#shopCart .shop-item-count').waitFor();
        assert.equal(await page.locator('#shopCart [data-shop=edit-list]').count(),1);
        assert.equal(await page.locator('#shopCart [data-shop=quick-add]').count(),1);
        assert.match(await loc('#shopCart .shop-foot').innerText(),/No prices available yet\s+3 unpriced/);
        assert.ok(await loc('#appContent').evaluate(el=>!el.inert));
        await page.keyboard.press('Control+k');
        await loc('[data-app-global-search]:focus[aria-expanded=true]').waitFor();
        await page.keyboard.press('Escape');
        assert.ok(await loc('[data-global-search-dropdown]').isHidden());
        assert.ok(await loc('#shopCart').isVisible());
        await click('#reading-equipment .recipe-task-check');
        await click('#notificationBell');
        assert.ok(await loc('#shopCart').isHidden());
        assert.ok(await loc('#reading-equipment .recipe-task-check').isChecked());
        await loc('#notificationPopover .notice-row').waitFor();
        const group = loc('#notificationPopover .notice-meals');
        assert.match(await group.locator('summary').innerText(), /2 dinners planned/);
        assert.equal(await group.locator('.notice-row').count(),2);
        assert.equal(await page.locator('#notificationPopover [data-kind=meal]').count(),4);
        assert.equal(await page.locator('#notificationPopover .notice-meals').count(),1);
        const unread = await page.locator('#notificationPopover .notice-row.is-unread').count();
        assert.ok(unread>=5); // Includes any local scan alert in addition to persisted events.
        assert.equal(await loc('[data-notice-unread]').textContent(),unread+' unread');
        await group.locator('summary').click();
        await group.locator('[data-notice-read]').first().click();
        await page.waitForFunction(n=>document.querySelector('[data-notice-unread]').textContent===n+' unread',unread-1);
        assert.equal(await group.locator('[data-notice-read]').count(),1);
        assert.ok(await group.evaluate(el=>el.open));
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
        await click('#shopCart [data-shop=view-shopping-list]');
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
        assert.equal(pd['.shop-drawer:not([hidden])'][2],480);
        assert.ok(Math.abs(pd['.app-main-shell'][2]-1360)<=15);
        assert.match(await loc('#shopCart .shop-foot').innerText(),/8\.50/);
        assert.match(await loc('#shopCart .shop-foot').innerText(),/Partial estimate/);
        assert.equal(await page.locator('.shop-offer').count(),3);
        assert.equal(await loc('.shop-assessment').getAttribute('data-result'),'review');
        await click('[data-shop=zoom]');
        await page.keyboard.press('Escape');
        await page.getByRole('button',{name:/32 fl oz/}).first().click();
        assert.equal(await page.locator('.shop-offer').count(),1);
        assert.equal(await loc('.shop-assessment').getAttribute('data-result'),'none');
        await click('#shopCart [data-shop=minus]');
        await page.waitForFunction(()=>document.querySelector('#shopCart output')?.textContent==='1');
        await click('#shopCart [data-shop=location]');
        await click('.shop-modal [data-shop=delivery]');
        await loc('.shop-modal [data-shop=delivery][aria-pressed=true]').waitFor();
        await page.keyboard.press('Escape');
        await loc('#shopCart [data-shop=location]:focus').waitFor();
        assert.match(await loc('#shopCart .shop-place').innerText(),/Delivery/);
        await click('.shop-location');
        await loc('.shop-modal [data-shop=address]').waitFor();
        await snap('location');
        await click('.shop-modal [data-shop=address]');
        await page.waitForFunction(()=>document.querySelector('.shop-location span').textContent==='Work');
        await page.waitForFunction(()=>!document.querySelector('.shop-status').textContent);
        await page.setViewportSize({width:390,height:844});
        await page.keyboard.press('Escape');
        assert.ok(await loc('.app-topbar .app-global-search').isVisible());
        assert.equal(await loc('.app-mobile-actions .pp-trigger').count(),1);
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
        await click('#appProfileMenuTrigger');
        await click('.app-mobile-actions .shop-location');
        const locationDialog = loc('.shop-location-dialog[open]');
        await locationDialog.waitFor();
        assert.ok(await locationDialog.evaluate(dialog => {
            const title = dialog.querySelector('h2');
            const close = dialog.querySelector('[data-shop=close]');
            return dialog.scrollWidth <= dialog.clientWidth + 1
                && title.getBoundingClientRect().right <= close.getBoundingClientRect().left
                && title.offsetHeight <= Math.ceil(parseFloat(getComputedStyle(title).lineHeight)) + 1;
        }), 'Location title and close button fit on a narrow phone');
        assert.ok(await locationDialog.locator('button,a,label').evaluateAll(controls =>
            controls.every(control => control.getBoundingClientRect().height >= 44)
        ), 'Location actions retain their touch targets');
        await page.keyboard.press('Escape');
        await loc('#appProfileMenuTrigger:focus').waitFor();
        await click('.shop-cart');
        await loc('#shopCart .shop-recipe-count:not(:empty)').waitFor();
        await snap('phone-recipes');
        await click('#shopCart [data-shop=view-shopping-list]');
        await snap('phone-list');
        await loc('#shopCart').getByRole('button',{name:'Close Shopping list'}).click();
        assert.ok(await loc('#shopCart').isHidden());
        await page.setViewportSize({width:1912,height:914});
        await page.reload();
        await loc('.reading-bulk').waitFor();
        assert.equal(await loc('.app-sidebar').evaluate(n=>n.offsetWidth),230);
        await click('.shop-cart');
        await click('#shopCart [data-shop=view-shopping-list]');
        await loc('#shopCart .shop-step').waitFor();
        assert.match(await loc('#shopCart .shop-place').innerText(),/Delivery/);
        await click('#shopCart [data-shop=remove]');
        await loc('#shopCart .shop-step').waitFor({state:'hidden'});
        await click('.shop-cart');
        await click('.app-sidebar [data-purchase-history-link]');
        await loc('#purchaseHistoryPage .ph-trip').first().waitFor();
        await snap('history');
        await page.keyboard.press('Escape');
        await page.goto(base+'/#shoppingListsPage');
        for(const width of [320,360,375,390,430]) {
            await page.setViewportSize({width,height:844});
            await paint();
            const fits=await page.evaluate(()=>{
                const cart=document.querySelector('.shop-cart');
                const count=cart.querySelector('span');
                const badge=document.querySelector('.notice-badge');
                const activity=document.querySelector('#pantryActivity');
                const original=[count.textContent,badge.textContent,badge.hidden,activity.hidden];
                try {
                    badge.hidden=false;
                    count.textContent=badge.textContent='99+';
                    return [true,false].every(hidden=>{
                        activity.hidden=hidden;
                        const box=cart.getBoundingClientRect();
                        return document.querySelector('.app-topbar-brand').getBoundingClientRect().right
                                <= document.querySelector('.app-toolbar-primary').getBoundingClientRect().left
                            && badge.getBoundingClientRect().right < box.left
                            && count.getBoundingClientRect().right <= box.right
                            && box.right <= document.querySelector('#appProfileMenuTrigger').getBoundingClientRect().left
                            && cart.scrollWidth<=cart.clientWidth;
                    });
                } finally {
                    [count.textContent,badge.textContent,badge.hidden,activity.hidden]=original;
                }
            });
            assert.ok(fits,'Header controls or counts overlap at '+width);
        }
        await page.setViewportSize({width:390,height:844});
        await loc('.app-mobile-favorites').waitFor();
        const field=await loc('[data-app-global-search]').boundingBox();
        const star=await loc('.app-mobile-favorites').boundingBox();
        assert.ok(field.x + field.width <= star.x && field.y === star.y && star.height>=44);
        await click('.app-mobile-favorites');
        await loc('[data-global-search-favorites][aria-pressed=true]').waitFor();
        await click('[data-global-search-favorites]');
        assert.equal(await loc('.app-mobile-favorites').getAttribute('aria-pressed'),'false');
        await page.keyboard.press('Escape');
        await click('#appProfileMenuTrigger');
        await loc('.app-mobile-actions [data-pt-badge]').waitFor();
        assert.ok(await loc('.app-mobile-actions .pp-trigger').isVisible());
        await page.keyboard.press('Escape');
        await page.setViewportSize({width:1912,height:914});
        await loc('.app-toolbar-actions [data-pt-badge]').waitFor();
        await click('.shop-cart');
        await loc('#shopCart [data-shop=list]').selectOption('second');
        await page.waitForFunction(()=>document.querySelector('#shopCart .shop-total')?.textContent.includes('empty'));
        assert.equal(await page.locator('#shopCart .shop-line').count(),0);
        assert.equal(await loc('#shopCart h2 .shop-item-count').innerText(),'0');
        await click('#shopCart [data-shop=browse]');
        await click('.shop-modal [data-shop=product]');
        await click('[data-shop=add]');
        await loc('#shopCart .shop-step').waitFor();
        assert.match(await loc('#shopCart .shop-foot').innerText(),/Estimated total/);
        assert.doesNotMatch(await loc('#shopCart .shop-foot').innerText(),/excluded/);
        await click('#shopCart [data-shop=remove]');
        await loc('#shopCart .shop-step').waitFor({state:'hidden'});
        await click('#shopProduct [data-shop=back]');
        await loc('#shopProduct').waitFor({state:'hidden'});
        if (await loc('#shopCart').isHidden()) await click('.shop-cart');
        await snap('spa');
        await loc('#shopCart [data-shop=list]').selectOption('large');
        await page.waitForFunction(()=>document.querySelectorAll('#shopCart .shop-line').length===150);
        assert.equal(await loc('#shopCart h2 .shop-item-count').innerText(),'150');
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
        throw Error(error.stack+' '+JSON.stringify(errors));
    } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exit(1);});
