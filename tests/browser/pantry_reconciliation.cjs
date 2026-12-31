const {chromium}=require(process.argv[1]);
const assert=require('node:assert/strict');
const path=require('node:path');
const {cookie,url}=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const base=process.argv[2];

(async()=>{
    const browser=await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL||'chrome'});
    const page=await browser.newPage({viewport:{width:1440,height:900},hasTouch:true,isMobile:true});
    const errors=[];
    page.on('pageerror',err=>errors.push(err.message));
    page.on('console',msg=>{if(['warning','error'].includes(msg.type())) errors.push(msg.text());});

    page.setDefaultTimeout(10500);
    const cart=page.locator('#shopCart');
    const mode=value=>cart.locator('[data-st-mode="'+value+'"]').click();
    const vinegar=cart.locator('.shop-line').filter({hasText:'red wine vinegar'});
    const shot=async name=>{
        await page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
        if(process.env.FREEHAND_SHOTS) await page.screenshot({animations:'disabled',path:path.join(process.env.FREEHAND_SHOTS,name+'.png')});
    };
    async function fit(width,height=844) {
        await page.setViewportSize({width,height});
        await page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
        assert(await cart.evaluate(el=>el.scrollWidth<=el.clientWidth+1 &&
            [...el.querySelectorAll('.shop-line-name,.st-sources,.shop-scroll,.pb-display > *')].every(e=>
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
        const filter=cart.locator('[data-pb-filter]');
        const amounts=root=>root.getByRole('checkbox',{name:'Show Have / Need'});
        const pantryMatch=root=>root.getByText('Check amount · Pantry match',{exact:true});
        const dialog=page.locator('#pantryReconcile');
        const press=(name)=>dialog.locator('[data-pb="'+name+'"]').first().click();
        const heading=t=>dialog.locator('#pbHeading').filter({hasText:t}).waitFor();
        const tools=cart.locator('.le-tools summary');
        await tools.waitFor();
        assert(await filter.isHidden());
        await page.mouse.move(0,0);
        await shot('pantry-desktop');
        await fit(1912,914);
        await shot('list-wide');
        await page.evaluate(()=>window.aiPantryTheme.setPreference('light'));
        await fit(320,568);
        const firstLine=await cart.locator('.shop-line-name').first().boundingBox();
        assert.ok(firstLine.y+firstLine.height<=(await cart.locator('.shop-foot').boundingBox()).y);
        await shot('list-light');
        await page.evaluate(()=>window.aiPantryTheme.setPreference('dark'));
        await fit(390);
        await shot('list-mobile');
        await fit(1440,900);
        await tools.press('Enter');
        await filter.waitFor();
        assert.equal(await filter.locator('option').count(),6);
        assert.equal(await vinegar.locator('.st-lines').innerText(),'8 tbsp');
        assert.match(await vinegar.innerText(),/Have 4 tbsp · Need 12 tbsp/);
        assert(await amounts(cart).isChecked());
        assert(await pantryMatch(cart).isVisible());
        const color=selector=>cart.locator(selector).evaluate(el=>getComputedStyle(el).color);
        assert.equal(await color('[data-pb=verify]'),await color('.pick-start'));
        assert.notEqual(await color('[data-pb=verify] svg'),await color('[data-pb=verify]'));
        const thumb=()=>amounts(cart).evaluate(el=>getComputedStyle(el,'::before').justifySelf);
        const on=await thumb();
        await shot('pantry-tools');
        await amounts(cart).uncheck();
        assert.notEqual(await thumb(),on);
        assert.equal(await cart.locator('.pb-caption:visible').count(),0);
        assert.equal(await vinegar.locator('.st-lines').innerText(),'8 tbsp');
        assert(await cart.locator('[data-pb=verify]').isVisible());
        await mode('detailed');
        assert.equal(await vinegar.locator('.st-sources li').count(),2);
        assert(await vinegar.getByText('Review pantry',{exact:true}).isVisible());
        assert.equal(await cart.locator('.pb-caption:visible').count(),0);
        await mode('combined');
        for(const width of [320,375,430,768,1024,390]) {
            await fit(width);
            const [show,verify]=await cart.locator('.pb-display > *').evaluateAll(els=>els.map(el=>el.getBoundingClientRect().toJSON()));
            assert.equal(show.width,verify.width);
            assert.equal(show.width,(await cart.locator('.shop-pantry-filter').boundingBox()).width);
            assert.ok(show.height>=42 && verify.height>=42);
            assert.ok(show.bottom<=verify.top);
            if(width===320) await shot('pantry-narrow');
        }
        assert(!await amounts(cart).isChecked());
        assert.equal(await cart.locator('.pb-caption:visible').count(),0);
        await shot('pantry-compact');
        await amounts(cart).check();
        assert.match(await vinegar.innerText(),/Have 4 tbsp · Need 12 tbsp/);
        assert(await pantryMatch(cart).isVisible());
        await shot('pantry-mobile');
        for(const value of ['in','enough','missing','buy','check','all']) {
            await filter.selectOption(value);
            const rows=cart.locator('.shop-line:visible');
            await rows.first().waitFor();
            const texts=await rows.allInnerTexts();
            assert.equal(texts.length,({in:3,enough:1,missing:1,buy:2,check:1,all:4})[value],JSON.stringify(texts));
            if(value==='buy') {
                await tools.click();
                assert(await filter.isHidden());
                assert.match(await tools.innerText(),/Need to buy/);
                await shot('pantry-filter');
                await tools.press('Space');
            }
        }
        await cart.locator('[data-pb=verify]').click();
        await dialog.locator('[data-pb=row]').first().click();
        await dialog.locator('[name=batch]').waitFor();
        await shot('pantry-check');
        await press('close');
        await vinegar.locator('[data-pb=adjust]').first().click();
        await dialog.locator('[name=batch]').waitFor();
        await shot('pantry-correction');
        await press('override');
        await heading('Preference updated');
        await press('close');
        await vinegar.locator('.st-lines').filter({hasText:'12 tbsp'}).waitFor();
        await vinegar.locator('[data-pb=adjust]').first().click();
        await press('override');
        await heading('Preference updated');
        await press('close');
        await vinegar.locator('.st-lines').filter({hasText:'8 tbsp'}).waitFor();
        await cart.locator('[data-pb=finish]').click();
        const line=dialog.locator('.pb-line').filter({hasText:'red wine vinegar'});
        await line.locator('[name=include]').check();
        await line.locator('[name=amount]').fill('16');
        await line.locator('summary').click();
        await line.locator('[name=receipt]').selectOption({index:1});
        assert.equal(await line.locator('[name=amount]').inputValue(),'4');
        assert.match(await line.innerText(),/leave stock unchanged/);
        await line.locator('[name=receipt]').selectOption('');
        await line.locator('summary').click();
        assert.equal(await line.locator('[name=amount]').inputValue(),'16');
        assert.match(await line.innerText(),/4 → 20/);
        await shot('finish-shopping');
        await press('purchase');
        await heading('Purchases added');
        await press('close');
        await vinegar.getByText(/Have 20 tbsp/).waitFor();
        await amounts(cart).uncheck();
        await cart.locator('[data-shop=close]').click();
        await page.getByText('Meal Planning',{exact:true}).filter({visible:true}).first().click();
        await page.locator('[data-preview-action=cooked]').click();
        await dialog.locator('[name=servings]').waitFor();
        await shot('cooking');
        await press('cook');
        await heading('Cooking recorded');
        await shot('updated');
        await press('undo');
        await heading('Change undone');
        await press('redo');
        await heading('Change restored');
        await press('close');
        await page.setViewportSize({width:1440,height:900});
        await page.goto(base+'/shopping-lists');
        const full=page.locator('#sectionView');
        await amounts(full).waitFor();
        assert(!await amounts(full).isChecked());
        await full.getByText(/Have 14 tbsp/).waitFor({state:'attached'});
        assert.equal(await full.locator('.pb-caption:visible').count(),0);
        await amounts(full).check();
        await full.getByText(/Have 14 tbsp/).waitFor();
        await pantryMatch(full).waitFor();
        await shot('pantry-full');
        await full.locator('[data-pb-filter]').selectOption('missing');
        await page.getByText('1 of 4 items').first().waitFor();
        await page.setViewportSize({width:320,height:690});
        assert(await full.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
        await page.locator('.shop-cart').first().click();
        await page.locator('#shopCart [data-shop=view-shopping-list]').click();
        await filter.waitFor();
        assert.equal(await filter.inputValue(),'missing');
        await cart.locator('[data-shop=list]').selectOption('second');
        await cart.locator('[data-st-list=second] [data-pb-filter]').waitFor();
        assert.equal(await filter.inputValue(),'all');
        await filter.selectOption('enough');
        await cart.locator('[data-shop=full]').click();
        const saved=page.locator('#mealPlanShoppingListsDialog');
        await saved.locator('[data-pb-filter]').waitFor();
        assert.equal(await saved.locator('.st-group:visible').count(),1);
        await amounts(saved).uncheck();
        assert.equal(await saved.locator('.pb-caption:visible').count(),0);
        await amounts(saved).check();
        await saved.getByText(/Have 8 tbsp/).first().click();
        await dialog.locator('[name=batch]').waitFor();
        await press('close');
        await page.setViewportSize({width:1024,height:768});
        await page.goto(base+'/meal-planner?meal_week=2099-01-01');
        await page.locator('#mealActionsTriggerlunch').click();
        await page.locator('[data-ref="meal:lunch"][data-pb=cook]').click();
        await dialog.locator('[name=servings]').waitFor();
        await shot('scheduled-cooking');
        await press('cook');
        await heading('Cooking recorded');
        assert.match(await dialog.innerText(),/8 tbsp → 6 tbsp/);
        assert.deepEqual(errors,[]);
        console.log(JSON.stringify({ok:true}));
    } catch(error) {
        await shot('pantry-failed');
        console.error(error,errors);
        process.exitCode=1;
    } finally {await browser.close();}
})();
