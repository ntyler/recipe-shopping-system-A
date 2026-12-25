const {chromium} = require(process.argv[1]);
const assert = require('node:assert/strict');
const base = process.argv[2];
const {retry,...cookie} = JSON.parse(require('node:fs').readFileSync(0,'utf8'));
(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome'});
    const context = await browser.newContext({reducedMotion:'reduce'});
    const page = await context.newPage();
    const errors = [];
    let views=0, ai=0, reads=0;
    const screenshot = async name=>{
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({animations:'disabled',path:process.env.RECIPE_SCREENSHOTS+'/'+name+'.png'});
    };
    page.setDefaultTimeout(8000);
    page.on('pageerror', e=>errors.push(e.message));
    page.on('console', m=>{if(m.type()==='error') errors.push(m.text().slice(0,110));});
    await context.addCookies([{...cookie,url:base}]);
    await context.route('**/*', route=>{
        const {origin,pathname} = new URL(route.request().url());
        if (origin!==base || pathname==='/static/js/firebase-auth.js')
            return route.fulfill({contentType:'text/javascript',body:''});
        if (pathname==='/api/device-status') return route.fulfill({json:{ok:true}});
        if (pathname==='/api/recipe_preview') reads++;
        if (pathname==='/api/food_rules/assessments' && route.request().method()==='POST') {
            const action = route.request().postDataJSON()?.action;
            if (!['progress','inspect'].includes(action)) {
                ai++;
                if (!retry || !['preflight','analyze','refresh_rules'].includes(action)) return route.abort();
            }
        }
        return route.continue();
    });
    const shield = page.locator('.food-review-toggle');
    const modal = page.locator('dialog.fra[open]');
    const button = (root,n)=>root.getByRole('button',{name:n,exact:true});
    const matrix = button(modal,'Comparison Matrix');
    const path = '/recipe/edit?viewer_user_id=user-a&url='+encodeURIComponent('https://example.com/dish0')+'#recipe-preview';
    try {
        await page.setViewportSize({width:1920,height:1080});
        await page.goto(base+path);
        if (retry) {
            await shield.waitFor({timeout:25000});
            page.once('dialog',d=>d.accept());
            await page.locator('#recipeEditAiToolsButton').click();
            await page.locator('#recipeEditAiToolsMenu').getByRole('menuitem',{name:'Reassess Food Rules with AI',exact:true}).click();
            await page.locator('.food-review-toggle[aria-label*="8 of 9"]').waitFor({timeout:20000});
            await shield.click();
            assert.match(await modal.locator('.fra-info').innerText(),/8 of 9/);
            assert.match(await modal.locator('.fra-notice').innerText(),/disallowed slash/);
            let confirmed=0;
            page.once('dialog',async d=>{
                if (!d.message().includes('1 selected for AI')) return d.dismiss();
                confirmed++;
                await d.accept();
            });
            await button(modal,'Retry incomplete checks').click();
            await modal.waitFor({state:'detached',timeout:16000});
            await page.locator('.food-review-toggle[aria-label*="9 of 9"]').waitFor();
            assert.equal(ai,4);
            process.stdout.write(JSON.stringify({errors,confirmed}));
            return;
        }
        assert.equal(new URL(page.url()).pathname,'/recipe/edit');
        await shield.locator('.food-review-count').waitFor({timeout:25000});
        assert.match(await page.title(),/Recipe Preview|Papas a la Huanca/);
        const badge=Number(await shield.locator('.food-review-count').innerText());
        assert(badge>0 && badge<10);
        assert.equal(await page.locator('.fra-row-action.actionable').count(),badge);
        assert.equal(await page.locator('.recipe-preview-ingredients .fra-row-action').count(),10);
        assert(!(await page.locator('.recipe-preview-ingredients').innerText()).includes('AI assessment incomplete'));
        for(const [width,height] of [[1920,1080],[1440,900],[1366,768],[390,844]]) {
            await page.setViewportSize({width,height});
            for(const mode of ['dark','light']) {
                await page.emulateMedia({colorScheme:mode});
                await page.evaluate(mode=>window.aiPantryTheme.setPreference(mode),mode);
                await shield.evaluate(n=>n.scrollIntoView({block:'center'}));
                await page.evaluate(()=>document.fonts.ready);
                if (width===1920 && mode==='dark') {
                    await page.waitForFunction(()=>getComputedStyle(document.querySelector('.fra-row-action.actionable')).color === 'rgb(255, 202, 112)');
                    await page.evaluate(()=>window.scrollBy(0,215));
                    await screenshot('01-preview');
                }
                const previous = await page.evaluate(()=>[scrollY,document.documentElement.scrollWidth]);
                const before = reads;
                await shield.focus();
                await shield.press('Enter');
                await modal.waitFor();
                assert.equal(await modal.locator('.fra-overview-row').count(),10);
                assert.match(await modal.locator('.fra-context').innerText(),/My Profile/);
                assert.match(await modal.locator('.fra-info').innerText(),/170 of 170/);
                assert.equal(await modal.locator('.fra-overview-row .fra-mark.amber').count(),badge);
                assert.equal(await modal.evaluate(n=>n.scrollWidth<=n.clientWidth+1),true);
                if (width===1440 && mode==='dark') await screenshot('02-overview');
                if (width===390 && mode==='light') await screenshot('06-mobile');
                await matrix.click();
                const cells = modal.locator('.fra-cell');
                assert.equal(await cells.count(),170);
                const grid = modal.locator('.fra-scroll');
                assert(await grid.evaluate(n=>n.scrollWidth>n.clientWidth));
                assert(await cells.evaluateAll(nodes=>nodes.every(n=>n.title && n.getAttribute('aria-label'))));
                if (width===1920 && mode==='dark') await screenshot('03-matrix');
                if (width===1920 && mode==='dark' && process.env.RECIPE_SCREENSHOTS) {
                    // Supplemental full-width capture at native cell size. Keep the
                    // normal responsive view and scroll assertions separate.
                    await page.setViewportSize({width:2500,height:1100});
                    const wide = await page.addStyleTag({content:'dialog.fra { width: 2420px; }'});
                    await modal.screenshot({path:process.env.RECIPE_SCREENSHOTS+'/03-matrix-full.png'});
                    await wide.evaluate(n=>n.remove());
                    await page.setViewportSize({width,height});
                }
                if (width===390 && mode==='dark') await screenshot('07-mobile-matrix');
                await grid.evaluate(n=>{n.scrollLeft=n.scrollWidth;n.scrollTop=n.scrollHeight;});
                assert(await grid.evaluate(n=>n.scrollLeft>0));
                const cell = cells.last();
                await cell.focus();
                await cell.press('Enter');
                assert(await modal.locator('.fra-detail').isVisible());
                await page.keyboard.press('Escape');
                await matrix.waitFor();
                assert(await grid.evaluate(n=>n.scrollLeft>0));
                await modal.getByPlaceholder('Search ingredients').fill('bouillon');
                assert.equal(await cells.count(),17);
                await modal.getByPlaceholder('Search rules').fill('gluten');
                assert.equal(await cells.count(),1);
                await button(modal,'Reset').click();
                await modal.getByLabel('Preferences',{exact:true}).uncheck();
                assert.equal(await cells.count(),160);
                await modal.getByLabel('Affected ingredients').check();
                assert.equal(await cells.count(),badge*16);
                await button(modal,'Reset').click();
                await modal.getByLabel('Rule type',{exact:true}).selectOption('prefer');
                assert.equal(await cells.count(),10);
                await button(modal,'Verification Details').click();
                assert(await modal.locator('.fra-verifications').count()>=2);
                if (width===1440 && mode==='light') await screenshot('05-verification');
                await modal.getByLabel('Verification filter').selectOption('prefer');
                assert.equal(await modal.locator('.fra-issue').count(),10);
                await button(modal,'Overview').click();
                await modal.locator('.fra-overview-row').nth(3).click();
                assert.match(await modal.locator('.fra-detail').innerText(),/17 of 17/);
                if (width===1440 && mode==='dark') await screenshot('04-details');
                await button(modal,'Close assessment').click();
                await page.waitForFunction(()=>document.activeElement?.classList.contains('food-review-toggle'));
                assert.deepEqual(await page.evaluate(()=>[scrollY,document.documentElement.scrollWidth]),previous);
                assert.equal(reads,before);
                views++;
            }
        }
        await page.setViewportSize({width:1440,height:900});
        await page.locator('.fra-row-action.actionable').first().evaluate(n=>n.scrollIntoView({block:'center'}));
        await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
        const hit = await page.locator('.fra-row-action.actionable').first().evaluate(n=>{
            const rect = n.getBoundingClientRect();
            return document.elementsFromPoint(rect.left+rect.width/2, rect.top+rect.height/2).slice(0,5)
                .map(el=>[el.tagName,el.className,getComputedStyle(el).pointerEvents]);
        });
        assert(hit.some(([,cls])=>String(cls).includes('fra-row-action')),JSON.stringify(hit));
        await page.locator('.fra-row-action.actionable').first().click();
        await modal.locator('.fra-detail').waitFor();
        await button(modal,'Close assessment').click();
        for (const mode of ['detailed','combined']) {
            await page.locator('[data-ingredient-view="'+mode+'"]').click();
            assert.equal(await page.locator('.fra-row-action').count(),10);
        }
        await shield.click();
        await modal.getByText('↻  Recheck').click();
        await modal.locator('.fra-overview-row').first().waitFor();
        await button(modal,'Close assessment').click();
        // Simulate two changes to shopping scope while the first response is
        // still in flight. Use only the temporary server's synthetic recipe.
        let resolveFirst, started, sequence=0;
        const first = new Promise(resolve=>{started=resolve;});
        const release = new Promise(resolve=>{resolveFirst=resolve;});
        await page.route('**/api/recipe_preview',async route=>{
            const i = ++sequence;
            const response = await route.fetch();
            const data = await response.json();
            const review = data.food_review;
            review.scope=review.assessment.matrix.scope='Temporary selection '+i;
            if (i===1) {started(); await release;}
            if (i===2) {
                const m = review.assessment.matrix;
                m.summary.states = {completed:167,retry_required:3};
                for (const row of m.rows.slice(0,3)) row.checks[0].processing='retry_required';
            }
            await route.fulfill({response,json:data});
        });
        const change = ()=>page.evaluate(()=>window.dispatchEvent(new Event('pantry-food-rules')));
        await shield.click();
        await change();
        assert.equal(await modal.count(),0);
        assert.equal(await page.locator('.fra-row-action').count(),0);
        await first;
        await change();
        await page.locator('.food-review-toggle[aria-label*="Temporary selection 2"]').waitFor();
        resolveFirst();
        await shield.click();
        assert.match(await modal.locator('.fra-info').innerText(),/167 of 170/);
        assert.match(await modal.locator('.fra-notice').innerText(),/3 checks require retry/);
        assert.equal(await shield.locator('.food-review-count').textContent(),String(badge));
        await matrix.click();
        await modal.getByLabel('Assessment status',{exact:true}).selectOption('retry_required');
        assert.equal(await modal.locator('.fra-cell').count(),3);
        assert.match(await modal.locator('.fra-context').innerText(),/Temporary selection 2/);
        await button(modal,'Close assessment').click();
        await page.unroute('**/api/recipe_preview');
        const shopping = page.locator('[data-preview-action="shopping"]:visible').first();
        const added = page.waitForResponse(r=>r.url().endsWith('/api/recipe_preview/shopping-list'));
        await shopping.click();
        assert.equal((await added).status(),200);
        assert.equal(ai,0);
        assert.deepEqual(errors,[]);
        process.stdout.write(JSON.stringify({views,errors}));
    } catch(e) {
        await screenshot('debug');
        throw new Error('view '+views+', errors '+JSON.stringify(errors)+' '+e.stack);
    } finally {
        await browser.close();
    }
})().catch(e=>{console.error(e.message);process.exitCode=1;});
