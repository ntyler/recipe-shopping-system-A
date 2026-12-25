const {chromium} = require(process.argv[1]);
const assert = require('node:assert/strict');
const base = process.argv[2];
const {scenario,...cookie} = JSON.parse(require('node:fs').readFileSync(0,'utf8'));
(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome'});
    const context = await browser.newContext({viewport:{width:1440,height:900}, reducedMotion:'reduce'});
    const page = await context.newPage();
    const errors = [];
    page.setDefaultTimeout(7000);
    page.on('pageerror', error => errors.push(error.stack));
    await page.context().addCookies([{...cookie,url:base}]);
    await context.route('**/*', route => {
        const {origin,pathname} = new URL(route.request().url());
        if (origin !== base || pathname === '/static/js/firebase-auth.js')
            return route.fulfill({contentType:'text/javascript',body:''});
        if (pathname === '/api/device-status') return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    const shot = async name => {
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({path:process.env.RECIPE_SCREENSHOTS + '/fr-' + name + '.png'});
    };
    const panel = page.locator('dialog.quick-ingredient[open]');
    const bar = page.locator('.food-review-bar');
    const shield = page.locator('.food-review-toggle');
    const status = async (kind, count, expanded) => {
        await page.locator('.food-review-toggle[data-status=' + kind + ']').waitFor();
        assert.equal(await shield.getAttribute('aria-controls'), await bar.getAttribute('id'));
        assert.equal(await shield.getAttribute('aria-expanded'), String(expanded));
        assert.equal(await bar.isVisible(), expanded);
        assert.deepEqual(await shield.locator('.food-review-count').allTextContents(),count ? [String(count)] : []);
    };
    const button = (root,name) => root.getByRole('button',{name,exact:true});
    async function checkSwapPosition(group,width) {
        const icon = await group.locator(':scope > .food-choice-warning').boundingBox();
        const swap = await group.locator('.recipe-swap').boundingBox();
        const adjacent = (left,right) => {
            const gap = right.x - (left.x + left.width);
            assert(gap >= 0 && gap <= 10, `Expected adjacent actions at ${width}px, gap ${gap}`);
            assert(Math.abs(left.y + left.height/2 - right.y - right.height/2) <= 2);
        };
        adjacent(icon,swap);
        const tools = group.locator(':scope > .quick-row-tools');
        if (await tools.count()) adjacent(swap,await button(tools,'Edit ingredient').boundingBox());
    }
    async function checkReviewBeforeSwap(group) {
        const warning = group.locator(':scope > .food-choice-warning');
        await warning.waitFor();
        const desktop = page.viewportSize();
        for (const size of [desktop, {width:390,height:844}]) {
            await page.setViewportSize(size);
            await checkSwapPosition(group,size.width);
        }
        await page.setViewportSize(desktop);
        await warning.hover();
        await page.locator('.food-choice-tooltip').waitFor();
        assert.equal(await group.locator('details[open]').count(),0);
    }
    // Compare peer rows, including the same choice before and after its checkbox appears.
    const measure = rows => rows.evaluateAll(items => items.map(li => {
        const box = el => el.getBoundingClientRect();
        const text = box(li.querySelector('.recipe-task-text,.recipe-preview-option-text'));
        const reason = li.querySelector('.food-review-reason');
        const controls = [...li.querySelectorAll(':scope > .quick-row-tools button')].map(box);
        const buttons = controls.slice(-4);
        return {
            x:text.left, reason:reason && box(reason).left, tools:buttons.map(b=>b.left),
            stacked:buttons[0].top >= text.bottom-1,
            fits:li.scrollWidth <= li.clientWidth+1 && controls.every((b,i)=>
                b.right <= box(li).right+1 && (!i || b.left >= controls[i-1].right-1) &&
                (b.top >= text.bottom-1 || b.left >= text.right-1))
        };
    }));
    function aligned(layout,width) {
        const near=(a,b)=>assert(Math.abs(a-b)<=2,width+'px '+JSON.stringify(layout));
        assert(layout.length>1);
        for (const row of layout) {
            near(row.x,layout[0].x);
            if (row.reason!=null) near(row.reason,row.x);
            assert.equal(row.tools.length,4);
            row.tools.forEach((x,i)=>near(x,layout[0].tools[i]));
            assert.equal(row.stacked,layout[0].stacked);
            assert(row.fits,width+'px '+JSON.stringify(layout));
        }
    }
    try {
        await page.goto(base + '/#currentRecipeUrlLogCard');
        await page.locator('.rl-card').first().waitFor();
        await page.evaluate(() => window.aiPantryTheme.setPreference('dark'));
        if (scenario === 'teriyaki-library') {
            page.setDefaultTimeout(14000);
            const warnings = [], prompts = [];
            const network = [];
            page.on('response', response => {
                if (response.request().method() === 'POST') network.push([response.status(), response.url()]);
            });
            page.on('console', message => {
                if (['error','warning'].includes(message.type())) warnings.push(message.text());
            });
            page.on('dialog', async dialog => {
                prompts.push(dialog.message());
                await dialog.accept();
            });
            const card = page.locator('.rl-card[data-recipe-url="https://example.com/dish0"]');
            for (const attempt of [1,2]) {
                await card.locator('[data-menu=actions]').click();
                const action = button(card, 'Re-apply food rules to this recipe');
                await action.scrollIntoViewIfNeeded();
                if (attempt === 1) await shot('teriyaki-library');
                const old = await card.elementHandle();
                const [response] = await Promise.all([
                    page.waitForResponse(r => new URL(r.url()).pathname === '/api/recipes/reapply_food_rules'),
                    action.click()
                ]).catch(error => {
                    console.error({attempt, warnings, prompts, network});
                    throw error;
                });
                assert(response.ok() && (await response.json()).needs_review);
                await old.waitForElementState('hidden');
                // The assessment and the completed reapply can each replace the
                // card. Wait for the completion notice before reopening its menu.
                if (attempt === 1) await page.locator('#recipeQuantityUpdateOverlay.visible').waitFor();
                await card.locator('[data-review]').filter({hasText:'Food Review (1)'}).waitFor();
            }
            assert.equal(prompts.length, 1);
            assert.match(prompts[0], /incomplete ingredients with AI/);
            console.log(JSON.stringify({errors,warnings,base}));
            return;
        }
        if (scenario === 'recipient-sync') {
            const warnings = [];
            page.on('console', m=>{if (['error','warning'].includes(m.type())) warnings.push(m.text());});
            await page.setViewportSize({width:390,height:844});
            await page.goto(base+'/#aiPantrySection');
            const root = page.locator('#aiPantrySection.pw');
            const card = root.locator('.pw-card').filter({hasText:'Wheat'});
            await card.getByText(/No gluten/).waitFor();
            assert(page.url().endsWith('#aiPantrySection') && await page.title());
            const input = root.locator('.pw-search input');
            await input.fill('Wheat');
            await shot('pantry-before');
            const other = await context.newPage();
            await other.goto(base+'/api/personal-profiles');
            const select = all=>other.evaluate(async all=>{
                const endpoint = '/api/personal-profiles';
                const {revision,people} = await (await fetch(endpoint)).json();
                const response = await fetch(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},
                    body:JSON.stringify({action:'select',revision,people:all?['*']:[people.find(p=>p.name==='Sam').id]})});
                if (!response.ok) throw Error('Could not change recipients');
                const channel = new BroadcastChannel('pantry-food-rules');
                channel.postMessage('changed');
                channel.close();
            },all);
            await select(false);
            await page.locator('.pp-trigger[title="Shopping for Sam"]').waitFor({state:'attached'});
            await card.getByText(/No gluten/).waitFor({state:'hidden'});
            assert.equal(await input.inputValue(),'Wheat');
            assert(await card.isVisible());
            await select(true);
            await page.locator('.pp-trigger[title="Shopping for Entire Household"]').waitFor({state:'attached'});
            await card.getByText(/No gluten/).waitFor();
            await page.setViewportSize({width:1440,height:900});
            await shot('pantry-household');
            console.log(JSON.stringify({errors,warnings}));
            return;
        }
        if (scenario === 'assessment-pages') {
            const calls = [];
            const ingredients = Array.from({length:601},(_,i)=>({name:'Blend '+i,state:'missing'}));
            ingredients.push(ingredients[0]);
            await page.route('**/api/recipes/food_review_scope',route => route.fulfill({json:{assessment:{
                active:true,enabled:true,ingredients,scope_token:'scope'
            }}}));
            let cancel = false;
            await page.route('**/api/food_rules/assessments',route => {
                if (route.request().method() !== 'POST') return route.continue();
                const data = route.request().postDataJSON();
                if (data.action === 'progress') {
                    calls.push('progress');
                    return route.fulfill({json:{status:cancel?'cancelled':'completed'}});
                }
                if (data.action === 'preflight') {
                    assert.equal(data.operation,'bulk');
                    assert.equal(data.scope_token,'scope');
                    return route.fulfill({json:{estimate:{ingredients:data.names.length, active_rules:1,
                        provider_requests:1,composition_current:0,composition_pending:0,
                        composition_queued:data.names.length,input_tokens:100,output_limit:6000,batch_size:12}}});
                }
                assert.equal(data.action,'bulk');
                assert.equal(data.scope_token,'scope');
                assert.equal(data.confirm_usage,true);
                calls.push(data.names.length);
                return route.fulfill({json:{jobs:['mock-page']}});
            });
            page.on('dialog',dialog=>{
                assert.match(dialog.message(),/601 distinct names/);
                assert.match(dialog.message(),/Estimated new AI requests: 2/);
                return dialog.accept();
            });
            const apply = () => page.evaluate(()=>window.ingredientAssessments.beforeApply({scope:'current'}));
            await apply();
            assert.deepEqual(calls,[600,'progress',1,'progress']);
            calls.length = 0;
            cancel = true;
            await page.setViewportSize({width:390,height:844});
            await apply();
            assert.deepEqual(calls,[600,'progress']);
            const rendering = [];
            const cdp = await context.newCDPSession(page);
            for (const [n,r] of [[10,10],[100,100],[500,200]]) {
                await cdp.send('HeapProfiler.collectGarbage');
                const before = await cdp.send('Runtime.getHeapUsage');
                const metrics = await page.evaluate(async ([n,r])=>{
                    const mount=document.createElement('div');
                    mount.id='test-large-report';
                    document.body.append(mount);
                    const rows=Array.from({length:n},(_,i)=>({ingredient:'Blend '+i,
                        checks:Array.from({length:r},(_,j)=>({category:'avoid',label:'Test '+j,
                            profiles:'A',ai:{coverage:'missing'},outcome:'unknown'}))}));
                    const matrix={rows,total:n*r,eligible_pairs:n*r,unique_ingredients:n,local_decisive:0,
                        rules:r,unresolved:n*r,ai_remaining:n*r,counts:{missing:n*r},checked:1};
                    const start=performance.now();
                    const control=window.ingredientAssessments.mount(mount,{matrix,ingredients:[],enabled:false});
                    control.showAction('food_report');
                    const dialog=mount.querySelector('dialog');
                    const width=dialog.clientWidth;
                    const opened=performance.now();
                    const entries=dialog.querySelectorAll('details');
                    entries[0].open=true;
                    await new Promise(resolve=>entries[0].addEventListener('toggle',resolve,{once:true}));
                    return {n,r,openMs:Math.round(opened-start),firstMs:Math.round(performance.now()-opened),
                        entries:entries.length,cells:dialog.querySelectorAll('.rule-cell').length,
                        fits:dialog.scrollWidth<=width+1};
                },[n,r]);
                const after = await cdp.send('Runtime.getHeapUsage');
                assert.equal(metrics.cells,r);
                assert.equal(metrics.entries,n);
                assert(metrics.fits);
                rendering.push({...metrics,heapMiB:Math.round((after.usedSize-before.usedSize)/10485.76)/100});
                await page.evaluate(()=>document.getElementById('test-large-report').remove());
            }
            console.log(JSON.stringify({errors,rendering}));
            return;
        }
        if (['matrix', 'composition-retry', 'review-integrity', 'accuracy'].includes(scenario)) {
            page.setDefaultTimeout(16000);
            const warnings = [], requests = [];
            page.on('console', msg => {
                if (['error','warning'].includes(msg.type())) warnings.push(msg.text());
            });
            page.on('request', req => {
                if (req.url().endsWith('/api/food_rules/assessments') && req.method() === 'POST')
                    requests.push(req.postDataJSON().action);
            });
            const address = base + '/recipe/edit?viewer_user_id=user-a&url=' +
                encodeURIComponent('https://example.com/dish0') + '#recipe-preview';
            await page.goto(address);
            await shield.waitFor();
            assert.equal(page.url(),address);
            assert((await page.title()) && await page.locator('.recipe-preview-heading').isVisible());
            const tool = async name => {
                await page.locator('#recipeEditAiToolsButton').click();
                await page.locator('#recipeEditAiToolsMenu').getByRole('menuitem',{name,exact:true}).click();
            };
            if (scenario === 'composition-retry') {
                assert.match(await page.title(), /Papas a la Huancaína/);
                await button(page.locator('.recipe-preview-heading'), 'Quick Edit').click();
                const group = page.locator('.recipe-preview-choice-group');
                const warning = group.locator('.food-review-icon');
                await warning.waitFor({state:'attached'});
                if (!await group.locator('details[open]').count()) await group.locator('summary').first().click();
                await warning.click();
                const checks = panel.locator('.food-review-checks');
                await checks.getByText(/Check missing composition/).waitFor();
                assert.equal(await checks.locator(':scope > div').count(), 1);
                assert.doesNotMatch(await checks.innerText(), /Too many custom terms|citric acid/i);
                await shot('composition-retry');
                await page.setViewportSize({width:390,height:844});
                assert(await panel.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
                await shot('composition-mobile');
                await page.setViewportSize({width:1440,height:900});
                await button(panel,'Cancel').click();
                await tool('Food Rules AI Settings');
                assert.deepEqual(requests, []);
                const notice = /49 custom terms use 2 AI requests/;
                let prompt;
                page.once('dialog', dialog => { prompt = dialog.message(); return dialog.accept(); });
                await button(bar,'Check missing composition').click();
                await bar.getByText(/potatoes · AI assessed/i).waitFor();
                assert.match(prompt, notice);
                assert.equal(requests.filter(a => a === 'bulk').length, 1);
                assert.equal(await warning.count(), 0);
                await shot('composition-complete');
                await page.goto(base + '/sections/rules?edit_person=me&viewer_user_id=user-a');
                const settings = page.locator('[data-ingredient-ai-settings]');
                await settings.getByText('AI ingredient assessment · On').click();
                await settings.getByText(notice).waitFor();
                console.log(JSON.stringify({errors,warnings,base}));
                return;
            }
            await tool('Recheck Food Rules');
            await bar.waitFor();
            await tool('Food Rules Analysis Report');
            const report = bar.locator('.rule-matrix');
            await report.locator('details').first().waitFor();
            assert.match(await report.innerText(), /eligible AI checks outstanding/);
            if (scenario === 'accuracy') {
                assert.match(await page.title(), /Cinnamon crisps/);
                const first = report.locator('details').first();
                await first.locator('summary').click();
                await first.getByText(/Excluded by precaution/).waitFor();
                assert.match(await first.innerText(), /Potential conflict/);
                assert.match(await first.innerText(), /My Profile/);
                assert.doesNotMatch(await first.innerText(), /Confirmed conflict/);
                const second = report.locator('details').nth(1);
                await second.locator('summary').click();
                await second.getByText(/Food Standards Agency/).waitFor();
                assert.match(await second.innerText(), /Confirmed conflict/);
                for (const width of [1440, 390, 1440]) {
                    await page.setViewportSize({width, height:844});
                    await first.locator('.rule-cell').first().scrollIntoViewIfNeeded();
                    assert(await report.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
                    await shot('accuracy-' + width);
                    await first.locator('summary').click();
                    await first.locator('summary').click();
                    assert.equal(await first.locator('.rule-cell').count(), 2);
                }
                assert.deepEqual(requests, []);
                console.log(JSON.stringify({errors,warnings,base}));
                return;
            }
            if (scenario === 'review-integrity') {
                await report.locator('details > summary').first().click();
                await report.getByText('Present · Review required', {exact:true}).waitFor();
                assert.match(await report.innerText(), /Conflicting food rules/);
                assert.match(await report.innerText(), /0 ingredient conflicts · 1 review match/);
                assert.match(await report.innerText(), /My Profile/);
                assert.doesNotMatch(await report.innerText(), /Confirmed conflict/i);
                for (const width of [1440, 390]) {
                    await page.setViewportSize({width, height:844});
                    await report.evaluate(el => el.scrollTop = el.scrollHeight);
                    assert(await report.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
                    await shot('integrity-' + width);
                }
                assert.deepEqual(requests, []);
                console.log(JSON.stringify({errors, warnings, base}));
                return;
            }
            assert.match(await report.innerText(),/Incomplete AI coverage/);
            await button(report,'Close').click();
            await page.waitForTimeout(900);
            assert.deepEqual(requests,[]);
            const prompt = page.waitForEvent('dialog').then(async d => {
                await d.dismiss();
                return d;
            });
            await tool('Analyze Food Rules with AI');
            const estimate = await prompt;
            // Two formulation questions for each compound. The plain item
            // and undeclared preference require no model inference.
            assert.match(estimate.message(), /6 comparisons · 4 selected for AI/);
            assert.match(estimate.message(), /Estimated new AI requests: 1/);
            assert.deepEqual(requests,['preflight']);
            const message = bar.locator('.ingredient-ai-progress').filter({hasText:'Estimated new AI requests'});
            await message.scrollIntoViewIfNeeded();
            await shot('preflight-desktop');
            await page.setViewportSize({width:390,height:844});
            await page.evaluate(() => window.aiPantryTheme.setPreference('light'));
            await message.evaluate(el=>el.scrollIntoView({block:'center',behavior:'instant'}));
            assert(await message.evaluate(el=>el.scrollWidth<=el.clientWidth+1 &&
                el.getBoundingClientRect().bottom < innerHeight-70));
            await shot('preflight-mobile');
            await page.setViewportSize({width:1440,height:900});
            await page.evaluate(() => window.aiPantryTheme.setPreference('dark'));
            page.once('dialog',d=>d.accept());
            await tool('Analyze Food Rules with AI');
            await bar.getByText(/AI 4 of 9/).waitFor();
            await tool('Food Rules Analysis Report');
            await report.locator('details > summary').first().click();
            await report.locator('.rule-cell').first().waitFor();
            assert.match(await report.innerText(),/acidifier/);
            await page.mouse.move(0,0);
            await report.evaluate(el=>el.scrollTop=0);
            await shot('matrix-dark');
            await page.evaluate(() => window.aiPantryTheme.setPreference('light'));
            await page.setViewportSize({width:390,height:844});
            await report.evaluate(el=>el.scrollTop=0);
            assert(await report.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
            await shot('matrix-mobile');
            await button(report,'Close').click();
            await page.setViewportSize({width:1440,height:900});
            await tool('Food Rules AI Settings');
            await bar.getByText('Automatic checks and limits').waitFor();
            page.once('dialog',d=>d.dismiss());
            await tool('Reassess Food Rules with AI');
            await page.waitForTimeout(400);
            assert(!requests.includes('refresh_rules'));
            page.once('dialog',d=>d.accept());
            await Promise.all([page.waitForResponse(r => r.url().endsWith('/api/food_rules/assessments') &&
                r.request().postDataJSON()?.action === 'progress'),tool('Reassess Food Rules with AI')]);
            assert.equal(requests.filter(a=>a==='refresh_rules').length,1);
            console.log(JSON.stringify({errors,warnings,base}));
            return;
        }
        if (scenario === 'teriyaki') {
            page.setDefaultTimeout(12000);
            const warnings = [];
            page.on('console', msg => {
                if (['error','warning'].includes(msg.type())) warnings.push(msg.text());
            });
            const address = base + '/recipe/edit?viewer_user_id=user-a&url=' +
                encodeURIComponent('https://example.com/dish0') + '#recipe-preview';
            await page.goto(address);
            const head = page.locator('.recipe-preview-heading');
            const group = page.locator('.recipe-preview-choice-group');
            const sauce = group.locator('li[data-preview-component]').filter({hasText:/Teriyaki sauce/i});
            const ai = bar.locator('.ingredient-ai-review');
            const show = async () => {
                await page.mouse.move(1,1);
                await shield.evaluate(el => {
                    el.closest('.recipe-preview-section-heading').scrollIntoView({block:'start'});
                    document.querySelector('#appContent').scrollTop -= document.querySelector('.recipe-preview-heading').offsetHeight+12;
                });
            };
            await shield.click();
            await status('review',1,true);
            assert.equal(page.url(),address);
            assert(await page.title());
            await group.locator('details:not([open]) summary').first().click();
            await ai.locator(':scope > summary').click();
            page.once('dialog',dialog => dialog.accept());
            await ai.getByRole('checkbox',{name:/Check missing ingredient composition/}).check();
            await button(ai,'Enable AI checks').click();
            await ai.getByText(/teriyaki sauce · AI assessed/i).waitFor();
            await status('review',1,true);
            await button(bar,'View 1 dietary check').click();
            assert.match(await bar.innerText(),/Cooking liquid → Fish broth → Teriyaki sauce/);
            assert.match(await bar.innerText(),/AI assessment · Recipes vary/);
            assert.match(await bar.innerText(),/Soy Sauce.*Wheat.*Gluten/i);
            assert.equal(await sauce.getAttribute('data-food-status'),'review');
            await ai.locator(':scope > summary').click();
            await show();
            await shot('teriyaki-review');
            await button(head,'Quick Edit').click();
            await page.locator('.is-quick-editing .food-review-toggle[data-status=review]').waitFor();
            if (!await sauce.isVisible()) await group.locator('summary').first().click();
            await group.locator('[value=water]').check();
            await status('alternative',1,true);
            await show();
            await shot('teriyaki-water');
            await group.locator('[value=broth]').check();
            await status('review',1,true);
            page.once('dialog',dialog => dialog.accept());
            await sauce.getByRole('button',{name:/Delete .*ingredient/i}).click();
            await status('clear',0,true);
            await button(head,'Undo').click();
            await status('review',1,true);
            await button(head,'Redo').click();
            await status('clear',0,true);
            await button(head,'Undo').click();
            await status('review',1,true);
            await button(bar,'Recheck Food Rules').click();
            await bar.locator('[role=status]').filter({hasText:'Checked'}).waitFor();
            await page.evaluate(() => window.aiPantryTheme.setPreference('light'));
            await page.setViewportSize({width:390,height:844});
            await show();
            assert(await bar.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
            await page.getByText(/^Undone.*Cooking liquid/).first().waitFor({state:'hidden'});
            await shot('teriyaki-mobile');
            console.log(JSON.stringify({errors,warnings,base}));
            return;
        }
        if (scenario === 'wheat') {
            const warnings = [];
            page.on('console', msg => {
                if (['error','warning'].includes(msg.type())) warnings.push(msg.text());
            });
            const address = base + '/recipe/edit?viewer_user_id=user-a&url=' +
                encodeURIComponent('https://example.com/dish0') + '#recipe-preview';
            await page.goto(address);
            const head = page.locator('.recipe-preview-heading');
            const group = page.locator('.recipe-preview-choice-group');
            const row = group.locator('li[data-preview-component]').filter({hasText:/Wheat/i});
            const showShield = async () => {
                await page.mouse.move(1,1);
                await shield.evaluate(el => {
                    el.closest('.recipe-preview-section-heading').scrollIntoView({block:'start'});
                    document.querySelector('#appContent').scrollTop -= document.querySelector('.recipe-preview-heading').offsetHeight+12;
                });
            };
            await shield.click();
            assert.equal(page.url(),address);
            assert(await page.title());
            // Preview lists the selected components once, outside the Swap alternatives.
            await group.locator(':scope > .food-choice-warning[data-kind=selected]').waitFor();
            await group.locator('details:not([open]) summary').first().click();
            await showShield();
            await shot('wheat-' + await shield.getAttribute('data-status'));
            await status('conflict',1,true);
            assert.equal(await row.getAttribute('data-food-status'),'conflict');
            assert.match(await bar.innerText(), /1 ingredient conflict detected/i);
            assert.match(await bar.innerText(), /Confirmed conflict · No Gluten/i);
            assert.match(await bar.innerText(), /Contains Gluten/i);
            assert.equal(await bar.locator('.food-check-chips .fq-chip').count(),1);
            assert.equal(await bar.locator('.food-check-chips button').count(),0);
            await button(bar,'View 1 dietary check').click();
            assert.match(await bar.innerText(), /Cooking liquid → Fish broth → Wheat/);
            await button(bar,'Hide 1 dietary check').click();
            await row.locator('.food-review-reason').filter({hasText:'Contains Gluten'}).waitFor();
            await row.locator('.fq-trigger').click();
            const question = page.locator('.fq-dialog[open]');
            await question.locator('.fq-chip').filter({hasText:'Confirmed conflict'}).waitFor();
            assert.match(await question.locator('.fq-primary p').innerText(),/alternative to Wheat.*gluten/i);
            await button(question,'Close').click();
            await button(head,'Quick Edit').click();
            await page.locator('.is-quick-editing .food-review-toggle[data-status=conflict]').waitFor();
            if (!await row.isVisible()) await group.locator('summary').first().click();
            await group.locator('[data-selected=true] .food-choice-warning[data-kind=selected]').waitFor();
            await group.locator('[value=water]').check();
            await status('alternative',1,true);
            await group.locator('[data-selected=false] .food-choice-warning[data-kind=alternative]').waitFor();
            await showShield();
            await shot('wheat-alternative');
            assert.deepEqual(await bar.locator('.food-review-counts b').allTextContents(),['0','1','0','0']);
            await group.locator('[value=broth]').check();
            await status('conflict',1,true);
            page.once('dialog', dialog => dialog.accept());
            await row.getByRole('button',{name:/Delete .*ingredient/i}).click();
            await status('clear',0,true);
            await button(head,'Undo').click();
            await status('conflict',1,true);
            await button(head,'Redo').click();
            await status('clear',0,true);
            const removed = page.waitForRequest(req => req.url().endsWith('/api/recipe_preview'));
            await button(bar,'Recheck Food Rules').click();
            const draft = (await removed).postDataJSON().recipe.ingredients;
            assert(!draft[0].substitutions.some(item => item.ingredient === 'Wheat'));
            await bar.locator('[role=status]').filter({hasText:'Checked'}).waitFor();
            await status('clear',0,true);
            await group.locator('[data-selected=true]').getByRole('button',{name:/Add ingredient to (option|bundle)/}).click();
            await panel.locator('[name=ingredient]').fill('Wheat');
            await panel.locator('[name=quantity]').fill('1');
            await button(panel,'Done').click();
            await status('conflict',1,true);
            const request = page.waitForRequest(req => req.url().endsWith('/api/recipe_preview'));
            await button(bar,'Recheck Food Rules').click();
            assert.match(JSON.stringify((await request).postDataJSON().recipe.ingredients),/Wheat/);
            await bar.locator('[role=status]').filter({hasText:'Checked'}).waitFor();
            await status('conflict',1,true);
            await page.evaluate(() => window.aiPantryTheme.setPreference('light'));
            await page.setViewportSize({width:390,height:844});
            await showShield();
            assert(await bar.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
            await shot('wheat-mobile');
            // A canonical correction in a separate tab must recheck this unsaved recipe in place.
            const other = await context.newPage();
            other.on('pageerror', error => errors.push(error.stack));
            other.setDefaultTimeout(8000);
            await other.goto(base + '/admin/master-data/ingredients?search=Fish%20broth');
            const master = other.locator('[data-ingredient-master-row]').first();
            await master.locator('[data-ingredient-row-alias]').click();
            const editor = other.locator('#ingredientAliasManager');
            await editor.getByText('Food relationships',{exact:true}).click();
            await button(editor,'Add relationship').click();
            await editor.locator('[name=target]').fill('Wheat');
            await editor.locator('[name=evidence]').fill('Test package label');
            await editor.locator('[name=verified]').check();
            await button(editor,'Close aliases').click();
            await master.locator('[data-ingredient-row-save]').click();
            await page.locator('.food-review-count').filter({hasText:'2'}).waitFor();
            await status('conflict',2,true);
            assert.equal(await group.locator('[value=broth]').isChecked(),true);
            assert.equal(await head.locator('[data-recipe-save-state][data-state=dirty]').count(),1);
            await other.close();
            // Independently exercise the full editor's canonical Choices rows.
            const full = await context.newPage();
            full.on('pageerror', error => errors.push(error.stack));
            full.setDefaultTimeout(10000);
            await full.goto(address);
            await button(full.locator('.recipe-preview-heading'),'Back to Editor').click();
            await full.locator('[data-recipe-edit-tab=ingredients]').click();
            await full.evaluate(() => setRecipeEditIngredientView('choices',{persist:false}));
            const choices = full.locator('#recipeEditIngredientViewChoices .recipe-choice-group');
            await choices.locator('[data-choice-finding=conflict]').filter({hasText:'No Gluten'}).first().waitFor();
            assert.equal(await choices.locator('[data-choice-finding=conflict]').count(),2);
            await choices.getByRole('radio',{name:'Use Water as default'}).check();
            await choices.locator('[data-choice-finding=alternative]').first().waitFor();
            assert.equal(await choices.locator('[data-choice-finding=conflict]').count(),0);
            await full.close();
            console.log(JSON.stringify({errors,warnings,base}));
            return;
        }
        if (scenario === 'reminders') {
            const address = base + '/recipe/edit?viewer_user_id=user-a&url=' +
                encodeURIComponent('https://example.com/dish0') + '#recipe-preview';
            const head = tab => tab.locator('.recipe-preview-heading');
            const state = (tab, name) => head(tab).locator('[data-recipe-save-state][data-state=' + name + ']').waitFor();
            const group = tab => tab.locator('.recipe-preview-choice-group');
            const start = async tab => {
                await tab.goto(address);
                await button(head(tab),'Quick Edit').click();
                await tab.locator('.is-quick-editing .food-review-toggle[data-status=review]').click();
                await tab.getByText('Food Review (1)',{exact:true}).waitFor();
                await state(tab, 'saved');
            };
            const split = async (tab, chooseWater) => {
                await tab.locator('[data-food-status=review] .food-review-icon').click();
                await button(tab.locator('dialog.quick-ingredient[open]'),'Split into ingredient choices').click();
                const choices = tab.locator('dialog.quick-choices[open]');
                if (chooseWater) await choices.locator('[data-choice-default]').last().check();
                await button(choices,'Apply choices').click();
                await group(tab).locator('details[open]').waitFor();
                await state(tab, 'dirty');
                await tab.getByText('No ingredient conflicts or unresolved reviews.').waitFor();
                assert.equal(await group(tab).locator('.recipe-preview-choice-option:visible').count(), 2);
            };
            const save = async (tab, action = 'Save Changes') => {
                await button(head(tab),action).click();
                await button(tab,'Save Without PDF').click();
            };
            await start(page);
            assert.deepEqual(await bar.locator('.food-review-counts b').allTextContents(), ['0','0','1','4']);
            assert.equal(await page.locator('.food-shopping-icon').count(),4);
            assert.equal(await page.locator('.food-review-icon').count(),1);
            const reminders = bar.locator('.food-shopping');
            assert.equal(await reminders.getAttribute('open'),null);
            await page.setViewportSize({width:1680,height:980});
            await bar.evaluate(el => el.scrollIntoView({block:'center'}));
            const standalone=page.locator('.recipe-preview-ingredients > ul > li[data-quick-kind=ingredient]');
            aligned(await measure(standalone),1680);
            await shot('shopping-desktop');
            await reminders.locator('summary').click();
            await reminders.getByText(/Must be organic/i).waitFor();
            await reminders.getByText(/View food rules/i).waitFor();
            await page.setViewportSize({width:390,height:844});
            await bar.evaluate(el => el.scrollIntoView({block:'start'}));
            assert(await bar.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
            aligned(await measure(standalone),390);
            await shot('shopping-mobile');
            await button(bar,'Flagged only').click();
            assert.equal(await page.locator('li[data-quick-kind=ingredient]:visible').count(),1);
            await reminders.getByRole('button',{name:/ginger/i}).click();
            assert.equal(await page.locator('.food-shopping-icon:focus').count(),1);
            await page.setViewportSize({width:1440,height:900});
            const other = await context.newPage();
            other.setDefaultTimeout(7000);
            other.on('pageerror', error => errors.push(error.stack));
            await start(other);
            await split(other,true);
            await split(page,false);
            await status('shopping',0,true);
            const shoppingIcon = group(page).locator('[data-selected=false] .food-choice-warning[data-kind=shopping]');
            await shoppingIcon.click();
            assert.equal(await group(page).locator('[data-selected=false] .food-shopping-icon:focus').count(),1);
            await bar.evaluate(el => el.scrollIntoView({block:'start'}));
            await shot('unsaved');
            const alternate = group(page).locator('[data-selected=false]');
            await button(alternate,'Add ingredient to option').click();
            const ingredient = page.locator('dialog.preview-edit-dialog[open]');
            await ingredient.locator('[name=ingredient]').fill('gluten');
            await ingredient.locator('[name=quantity]').fill('2');
            await button(ingredient,'Done').click();
            await bar.locator('[data-kind=alternative] b').waitFor();
            assert.match(await alternate.innerText(), /gluten/i);
            assert.equal(await bar.locator('[data-kind=selected]').count(),0);
            await state(page,'dirty');
            await page.route('**/api/recipe', route => route.fulfill({
                status:500, json:{ok:false,error:'Temporary failure'},
            }), {times:1});
            await save(page);
            await state(page, 'failed');
            await group(page).locator('details[open]').waitFor();
            await save(page,'Retry');
            await button(head(page),'Quick Edit').waitFor();
            await state(page, 'saved');
            const guard = other.locator('dialog.recipe-guard-dialog[open]');
            await button(guard,'Review Latest Version').waitFor();
            if (process.env.RECIPE_SCREENSHOTS) await other.screenshot({path:process.env.RECIPE_SCREENSHOTS + '/fr-newer.png'});
            await button(guard,'Keep Editing').click();
            await state(other,'stale');
            const rejected = other.waitForResponse(res => new URL(res.url()).pathname === '/api/recipe' &&
                res.request().method() === 'POST');
            await save(other);
            assert.equal((await rejected).status(),409);
            await button(guard,'Keep Editing').click();
            assert.match(await group(other).locator('[data-selected=true]').innerText(),/water/i);
            await page.reload();
            await button(head(page),'Quick Edit').click();
            await page.locator('.is-quick-editing .quick-ingredient-actions').waitFor();
            await group(page).waitFor();
            assert.match(await group(page).locator('[data-selected=true]').textContent(),/fish broth/i);
            assert.equal(await group(page).locator('.recipe-preview-choice-option').count(),2);
            await state(page,'saved');
            await status('alternative',1,false);
            await shield.click();
            await bar.locator('[data-kind=alternative] b').waitFor();
            assert.match(await alternate.textContent(),/gluten/i);
            await button(head(other),'Review changes').click();
            other.once('dialog', dialog => dialog.accept());
            await button(guard,'Reload Saved Version').click();
            await button(head(other),'Quick Edit').click();
            await state(other,'saved');
            await group(other).locator('[data-selected=false]').filter({hasText:/gluten/i}).waitFor({state:'attached'});
            await button(head(other),'Back to Editor').click();
            const editor = other.locator('#recipeEditForm');
            await editor.locator('[data-recipe-save-state][data-state=saved]').waitFor();
            const description = editor.locator('#recipeEditDescription');
            await description.evaluate(field => {
                field.value = 'Edited after reloading';
                field.dispatchEvent(new Event('input', {bubbles:true}));
            });
            await editor.locator('[data-recipe-save-state][data-state=dirty]').waitFor();
            const library = editor.locator('.recipe-edit-breadcrumb a');
            await library.click();
            await button(guard,'Continue Editing').click();
            assert.equal(await description.inputValue(),'Edited after reloading');
            await library.click();
            await button(guard,'Save Changes').click();
            await button(other,'Save Without PDF').click();
            await other.locator('.rl-card').first().waitFor();
            const latest = await context.request.get(base + '/api/recipe?url=' +
                encodeURIComponent('https://example.com/dish0'));
            assert.equal((await latest.json()).recipe.description, 'Edited after reloading');
            console.log(JSON.stringify({errors}));
            return;
        }
        if (scenario === 'totals') {
            const ingredients = page.locator('.recipe-preview-ingredients');
            const groups = ingredients.locator('details[data-preview-choice]');
            const total = ingredients.locator('.recipe-preview-total');
            const mode = view => ingredients.locator('[data-ingredient-view=' + view + ']').click();
            await page.goto(base + '/recipe/edit?viewer_user_id=user-a&url=' +
                encodeURIComponent('https://example.com/dish0') + '#recipe-preview');
            await checkReviewBeforeSwap(ingredients.locator('.recipe-swap-group.recipe-preview-single').first());
            await button(page.locator('.recipe-preview-heading'),'Quick Edit').click();
            await page.locator('.is-quick-editing .quick-ingredient-actions').waitFor();
            await status('alternative',3,false);
            assert.deepEqual(await bar.locator('.food-review-counts b').allTextContents(),['0','2','1','0']);
            assert.match(await shield.getAttribute('aria-label'),/Alternatives needing review · 1/);
            assert.match(await bar.locator('[data-kind=review]').textContent(),/Alternative needs review/);
            await mode('combined');
            assert.match(await total.locator('summary').innerText(), /1 pint water/i);
            assert.equal(await total.locator('.food-choice-warning,.food-review-icon').count(),0);
            await mode('detailed');
            const first = groups.first();
            await first.locator('summary').click();
            await first.locator('[value=paprika]').check();
            await status('review',3,false);
            await first.locator('summary').click();
            const parent = ingredients.locator('li:has(> details[data-preview-choice]) > .food-choice-warning').first();
            await checkSwapPosition(first.locator('..'),page.viewportSize().width);
            assert.equal(await parent.getAttribute('data-kind'),'review');
            await parent.click();
            await first.locator('[data-selected=true] .food-review-icon:focus').waitFor();
            await first.locator('[value=gluten]').check();
            await status('conflict',3,false);
            assert.deepEqual(await bar.locator('.food-review-counts b').allTextContents(),['1','1','1','0']);
            const alternateReview = first.locator('[data-selected=false] .food-choice-warning');
            assert.match(await alternateReview.getAttribute('aria-label'), /Alternative needs review/);
            assert.doesNotMatch(await alternateReview.getAttribute('aria-label'), /No matching conflicts/);
            await groups.last().locator('summary').click();
            await groups.last().locator('[value=gluten]').check();
            await bar.locator('[data-kind=selected] b').filter({hasText:'2'}).waitFor({state:'attached'});
            await mode('combined');
            await status('conflict',3,false);
            assert.match(await total.locator('summary').innerText(), /1 pint gluten/i);
            const icon = total.locator(':scope > .food-choice-warning');
            assert.match(await icon.getAttribute('aria-label'),/Selected conflict · 2 findings/);
            assert.doesNotMatch(await icon.getAttribute('aria-label'),/paprika/i);
            await total.locator('summary').click();
            assert.equal(await total.locator('.food-review-icon:visible').count(),2);
            await icon.click();
            await first.locator('[data-selected=true] .food-review-icon:focus').waitFor();
            assert.equal(await groups.locator('[value=gluten]:checked').count(),2);
            console.log(JSON.stringify({errors}));
            return;
        }
        if (scenario === 'alignment') {
            const head = page.locator('.recipe-preview-heading');
            const ingredients = page.locator('.recipe-preview-ingredients');
            const group = ingredients.locator('.recipe-preview-choice-group');
            const rows = group.locator('li[data-quick-kind=component]');
            const conflict = rows.filter({hasText:/gluten/i});
            const warnings = [];
            page.on('console', msg => {
                if (['error','warning'].includes(msg.type())) warnings.push(msg.text());
            });
            await page.setViewportSize({width:1920,height:1080});
            await page.goto(base + '/recipe/edit?viewer_user_id=user-a&url=' +
                encodeURIComponent('https://example.com/dish0') + '#recipe-preview');
            assert.equal(new URL(page.url()).pathname,'/recipe/edit');
            await status('alternative',1,false);
            const previewWarning = group.locator(':scope > .food-choice-warning');
            await checkReviewBeforeSwap(group);
            await previewWarning.click();
            await group.locator('li[data-food-status=conflict]:focus').waitFor();
            assert(!await previewWarning.isVisible());
            const alternative = group.locator('.recipe-preview-choice-option');
            assert.equal(await alternative.count(), 1);
            assert.equal(await alternative.locator('[data-preview-swap]').innerText(), 'Use Fish broth');
            await alternative.locator('.food-choice-warning').click();
            assert(await alternative.locator('li[data-food-status=conflict]:focus').isVisible());
            assert.equal(await group.locator('.recipe-preview-selection').innerText(), 'Water');
            assert.equal(await group.locator(':scope > ul .recipe-task-check:visible').count(), 2);
            await shield.click();
            await status('alternative',1,true);
            await button(bar,'View item').click();
            assert(await group.locator('li[data-food-status=conflict]').isVisible());
            await shield.click();
            await button(head,'Quick Edit').click();
            await page.locator('.is-quick-editing .quick-ingredient-actions').waitFor();
            assert.match(await page.title(),/Chilcano/);
            await status('alternative',1,false);
            if (!await group.locator('details[open]').count()) await group.locator('summary').click();
            await conflict.locator('.food-review-icon').waitFor();
            assert.equal(await rows.count(),4);
            assert.equal(await group.locator('summary .recipe-preview-selection:visible').innerText(),'Water');
            assert.equal(await group.locator('[data-preview-choice-check]').count(),0);
            assert(await conflict.evaluate(row => getComputedStyle(row).borderInlineStartColor ===
                getComputedStyle(row.querySelector('.food-review-icon')).color));
            const capture = async name => {
                if (!process.env.RECIPE_SCREENSHOTS) return;
                const target = name==='mobile' ? group.locator('.recipe-preview-choice-options') : group;
                await target.evaluate(el => el.scrollIntoView({block:'center'}));
                await target.screenshot({path:process.env.RECIPE_SCREENSHOTS+'/fr-alignment-'+name+'.png'});
            };
            assert.deepEqual(await bar.locator('.food-review-counts b').allTextContents(),['0','1','0','0']);
            // The disclosure should use the existing results without writing or
            // requesting a new review, even when it clears a category filter.
            const hint = ingredients.locator('.food-review-hint');
            const calls = [];
            const track = req => {
                if (req.method() === 'POST' && /\/api\/(recipe|ai)/.test(new URL(req.url()).pathname)) {
                    calls.push(req.url());
                }
            };
            const snapshot = () => page.evaluate(() => recipeEditorCurrentSaveSnapshot());
            const draft = await snapshot();
            page.on('request',track);
            const parentWarning = group.locator(':scope > .food-choice-warning');
            const brothWarning = group.locator('.quick-bundle-heading .food-choice-warning');
            const tooltip = page.locator('.food-choice-tooltip');
            const water = group.getByRole('radio',{name:/water/i,includeHidden:true});
            const captureView = async name => {
                if (!process.env.RECIPE_SCREENSHOTS) return;
                await page.mouse.move(1,1);
                await ingredients.evaluate(el => {
                    el.scrollIntoView({block:'start',behavior:'instant'});
                    document.querySelector('#appContent').scrollTop -= document.querySelector('.recipe-preview-heading').offsetHeight+12;
                });
                const top = await ingredients.boundingBox();
                const bottom = await ingredients.locator('.quick-ingredient-actions').boundingBox();
                await page.screenshot({path:process.env.RECIPE_SCREENSHOTS+'/fr-view-'+name+'.png',
                    clip:{x:top.x-6,y:top.y-6,width:top.width,height:bottom.y+bottom.height-top.y+18}});
            };
            const captureWarning = async name => {
                if (!process.env.RECIPE_SCREENSHOTS) return;
                if (name !== 'tooltip') {
                    await page.mouse.move(1,1);
                    await group.evaluate(el => el.scrollIntoView({block:'center',behavior:'instant'}));
                }
                const box = await group.boundingBox();
                const tip = name === 'tooltip' ? await tooltip.boundingBox() : null;
                const right = Math.max(box.x+box.width,tip ? tip.x+tip.width : 0);
                const bottom = Math.max(box.y+box.height,tip ? tip.y+tip.height : 0);
                const y = Math.max(0,Math.min(box.y,tip?.y ?? box.y)-12);
                await page.screenshot({path:process.env.RECIPE_SCREENSHOTS+'/fr-warning-'+name+'.png',
                    clip:{x:box.x-8,y,width:right-box.x+16,height:bottom+12-y}});
            };
            assert.equal(await group.locator('.food-review-badge').count(),0);
            assert.equal(await group.locator('label .food-choice-warning,summary .food-choice-warning').count(),0);
            assert(!await parentWarning.isVisible());
            assert.equal(await brothWarning.getAttribute('data-kind'),'alternative');
            assert(await brothWarning.evaluate(btn => btn.nextElementSibling.getAttribute('aria-label').match(/rename|edit/i) !== null));
            await captureWarning('expanded');
            await captureView('expanded');
            await brothWarning.click();
            assert.equal(await conflict.locator('.food-review-icon:focus').count(),1);
            await group.locator('summary').click();
            await parentWarning.waitFor();
            const checklist = group.locator(':scope > ul');
            await checklist.waitFor();
            assert.equal(await group.locator('.recipe-preview-selection').innerText(),'Water');
            assert(await group.locator('.recipe-swap').isVisible());
            assert.match(await checklist.innerText(), /2 cups\s*water.*1 cup\s*olive oil/is);
            assert.equal(await checklist.locator('.recipe-task-check:visible').count(),2);
            assert.equal(await checklist.locator('.food-review-icon,.food-choice-warning').count(),0);
            assert.doesNotMatch(await group.innerText(),/gluten|broth/i);
            assert.equal(await group.locator('li:visible').count(),2);
            assert(await parentWarning.locator('svg circle').isVisible());
            const blue = await shield.evaluate(el => getComputedStyle(el).color);
            assert.equal(await parentWarning.evaluate(el => getComputedStyle(el).color),blue);
            assert.notEqual(await brothWarning.evaluate(el => getComputedStyle(el).color),blue);
            await captureWarning('collapsed');
            await captureView('collapsed');
            await parentWarning.hover();
            assert.equal(await parentWarning.evaluate(el=>getComputedStyle(el).color),blue);
            await tooltip.waitFor();
            assert.match(await tooltip.innerText(),/Alternative conflict[\s\S]*My Profile[\s\S]*Fish broth[\s\S]*gluten[\s\S]*Water/i);
            assert.match(await tooltip.innerText(),/No matching conflicts detected for this selection/);
            await captureWarning('tooltip');
            assert(await tooltip.evaluate(el => {
                const rect = el.getBoundingClientRect();
                return rect.left >= 0 && rect.top >= 0 && rect.right <= innerWidth && rect.bottom <= innerHeight;
            }));
            await page.keyboard.press('Escape');
            await tooltip.waitFor({state:'hidden'});
            await page.mouse.move(1,1);
            await parentWarning.focus();
            await tooltip.waitFor();
            await parentWarning.press('Enter');
            await conflict.locator('.food-review-icon:focus').waitFor();
            assert(await water.isChecked());
            assert(!await panel.isVisible());
            assert.equal(await group.locator('.food-choice-warning:visible').count(),1);
            await status('alternative',1,false);
            const checks = ingredients.locator('.recipe-task-check').first();
            await checks.check();
            await shield.hover();
            await hint.waitFor();
            assert.match(await hint.innerText(),/My Profile[\s\S]*Alternative conflicts · 1/);
            await shield.press('Enter');
            await status('alternative',1,true);
            assert(!await hint.isVisible());
            await button(bar,'Flagged only').click();
            await bar.getByLabel('Filter flagged ingredients').selectOption('alternative');
            assert(!await checks.isVisible());
            await shield.press('Space');
            await status('alternative',1,false);
            assert(await checks.isChecked() && await checks.isVisible());
            assert.equal(await ingredients.locator('.food-review-hidden').count(),0);
            assert(await conflict.locator('.food-review-icon').isVisible());
            // The single Undo entry must still be the preparation checkbox.
            await button(head,'Undo').click();
            await checks.waitFor();
            assert(!await checks.isChecked());
            await shield.press('Tab');
            await page.keyboard.press('Shift+Tab');
            await hint.waitFor();
            await page.keyboard.press('Escape');
            await hint.waitFor({state:'hidden'});
            assert.equal(await snapshot(),draft);
            assert(await button(head,'Undo').isDisabled());
            assert.deepEqual(calls,[]);
            page.off('request',track);
            assert.equal(await page.locator('vite-error-overlay,nextjs-portal').count(),0);

            // Combined shows only the selected ingredients. The shield still leads to the
            // authored gluten row without selecting the conflicting option.
            await ingredients.locator('[data-ingredient-view=combined]').click();
            await status('alternative',1,false);
            const sources = ingredients.locator('[data-preview-source-index]');
            assert.equal(await sources.locator('.quick-bundle-link:visible').count(),2);
            assert.match(await ingredients.innerText(),/water.*olive oil/is);
            assert.doesNotMatch(await ingredients.innerText(),/gluten|broth/i);
            assert.equal(await ingredients.locator('.food-choice-warning,.food-review-icon,[data-food-status]').count(),0);
            await captureView('combined');
            await shield.click();
            await button(bar,'View item').click();
            await conflict.locator('.food-review-icon:focus').waitFor();
            assert(await water.isChecked());
            await shield.click();
            assert.equal(await snapshot(),draft);
            assert(await button(head,'Undo').isDisabled());

            const captureShield = async name => {
                if (!process.env.RECIPE_SCREENSHOTS) return;
                await page.mouse.move(1,1);
                await hint.waitFor({state:'hidden'});
                const heading = ingredients.locator('.recipe-preview-section-heading');
                await heading.evaluate(el => {
                    el.scrollIntoView({block:'start',behavior:'instant'});
                    const toolbar = document.querySelector('.recipe-preview-heading');
                    document.querySelector('#appContent').scrollTop -= toolbar.offsetHeight + 20;
                });
                const box = await heading.boundingBox();
                const last = await ingredients.locator('li[data-quick-kind=ingredient]').nth(3).boundingBox();
                await page.screenshot({
                    path:process.env.RECIPE_SCREENSHOTS+'/fr-shield-'+name+'.png',
                    clip:{x:box.x-10, y:box.y-10, width:box.width+20,
                          height:Math.min(last.y+last.height+20-box.y, page.viewportSize().height-box.y-65)}
                });
            };
            await button(page,'Dismiss notification').click();
            await captureShield('desktop-collapsed');
            await shield.click();
            await status('alternative',1,true);
            await page.emulateMedia({media:'print'});
            assert(!await shield.isVisible() && !await bar.isVisible());
            assert(!await brothWarning.isVisible());
            await page.emulateMedia({media:'screen'});
            await captureShield('desktop-expanded');
            await shield.click();
            await capture('desktop');
            await page.setViewportSize({width:390,height:844});
            await captureShield('mobile-collapsed');
            await shield.click();
            await captureShield('mobile-expanded');
            await shield.click();
            await capture('mobile');
            await page.setViewportSize({width:390,height:1300});
            await captureWarning('mobile');
            const sizes=[1920,1440,1024,768,430,390,320];
            const layouts = new Map();
            for (const width of sizes) {
                await page.setViewportSize({width,height:900});
                const heading = ingredients.locator('.recipe-preview-section-heading');
                assert(await heading.evaluate(el => el.scrollWidth <= el.clientWidth + 1),width+'px header overflow');
                const label = await heading.locator('h2').boundingBox();
                const toggle = await shield.boundingBox();
                assert(toggle.x >= label.x + label.width && Math.abs(toggle.y+toggle.height/2-label.y-label.height/2)<2);
                if (width<=700) assert(toggle.width>=44 && toggle.height>=44);
                assert(await group.evaluate(el => el.scrollWidth <= el.clientWidth + 1),width+'px choices overflow');
                const swap = group.locator('.recipe-swap');
                await swap.evaluate(el => el.scrollIntoView({block:'center',behavior:'instant'}));
                await swap.click();
                await parentWarning.waitFor();
                await checkSwapPosition(group,width);
                assert(await group.evaluate(el => {
                    const text = el.querySelector('summary .recipe-preview-selection').getBoundingClientRect();
                    const tools = el.querySelector(':scope > .food-choice-warning').getBoundingClientRect();
                    return (tools.left >= text.right-1 || tools.top >= text.bottom-1) && el.scrollWidth <= el.clientWidth+1;
                }),width+'px title and warning overlap');
                await checklist.waitFor();
                const selectedRows = await measure(checklist.locator('li'));
                aligned(selectedRows,width);
                if (width === 390) {
                    assert(!selectedRows[0].stacked,'Hidden conflicts should not stack the visible actions');
                    await captureWarning('collapsed-mobile');
                }
                await parentWarning.press('Space');
                await conflict.locator('.food-review-icon:focus').waitFor();
                const layout = await measure(rows);
                aligned(layout,width);
                layouts.set(width,layout);
            }
            await page.setViewportSize({width:1920,height:1080});
            await group.getByRole('radio',{name:/Fish broth/i}).check();
            await status('conflict',1,false);
            assert.equal(await group.locator('summary .recipe-preview-selection:visible').innerText(),'Fish broth');
            assert.equal(await bar.locator('[data-kind=alternative]').count(),0);
            assert.deepEqual(await bar.locator('.food-review-counts b').allTextContents(),['1','0','0','0']);
            await page.evaluate(()=>window.aiPantryTheme.setPreference('light'));
            await captureShield('light-selected');
            await capture('selected');
            assert.equal(await brothWarning.getAttribute('data-kind'),'selected');
            // The button color can still be transitioning after a theme switch
            // when optional screenshot capture is disabled.
            await brothWarning.evaluate(el => Promise.allSettled(el.getAnimations().map(a => a.finished)));
            assert(await brothWarning.evaluate(el=>getComputedStyle(el).color===
                getComputedStyle(document.querySelector('[data-food-status=conflict]')).borderInlineStartColor));
            await captureWarning('selected');
            await conflict.locator('.food-review-icon').focus();
            await conflict.locator('.quick-row-tools button').nth(1).hover();
            aligned([...layouts.get(1920),...await measure(rows)],1920);
            await group.locator('summary').click();
            await parentWarning.waitFor();
            await checklist.waitFor();
            assert.equal(await group.locator('.recipe-preview-selection').innerText(),'Fish broth');
            assert.match(await checklist.innerText(),/2 cups\s*fish broth.*1 cup\s*gluten/is);
            assert(await checklist.locator('.food-review-icon').isVisible());
            assert.doesNotMatch(await group.innerText(), /water/i);
            assert.equal(await group.locator('li:visible').count(), 2);
            assert.equal(await parentWarning.getAttribute('data-kind'),'selected');
            await parentWarning.click();
            await group.locator('.recipe-preview-choice-options .food-review-icon:focus').waitFor();
            await ingredients.locator('[data-ingredient-view=combined]').click();
            await status('conflict',1,false);
            const broth = sources.filter({has:page.locator('.recipe-task-text > span:nth-child(2)').filter({hasText:/fish broth/i})});
            assert.equal(await broth.count(),1);
            assert(await sources.filter({hasText:/gluten/i}).locator('.food-review-icon').isVisible());
            assert.equal(await broth.locator('.food-review-icon,.food-choice-warning').count(),0);
            await captureView('combined-selected');
            await ingredients.locator('[data-ingredient-view=detailed]').click();

            for (const width of sizes) {
                await page.setViewportSize({width,height:900});
                aligned([...layouts.get(width),...await measure(rows)],width);
            }
            await page.setViewportSize({width:1920,height:1080});
            page.once('dialog', dialog => dialog.accept());
            await conflict.getByRole('button',{name:/Delete .*ingredient/i}).click();
            await conflict.waitFor({state:'detached'});
            await status('clear',0,false);
            assert.equal(await group.locator('.food-choice-warning,.food-review-reason,.food-review-icon').count(),0);
            await captureWarning('resolved');
            assert.equal(await bar.locator('[data-kind=selected],[data-kind=alternative]').count(),0);
            aligned([...layouts.get(1920),...await measure(rows)],1920);
            await button(head,'Undo').click();
            await conflict.locator('.food-review-icon').waitFor();
            await button(head,'AI Tools').click();
            await page.locator('#recipeEditAiToolsMenu').getByRole('menuitem',{name:'Recheck Food Rules'}).click();
            await bar.locator('[role=status]').filter({hasText:'Checked'}).waitFor();
            await status('conflict',1,true);
            aligned(await measure(rows),1920);
            await button(head,'Redo').click();
            await conflict.waitFor({state:'detached'});

            // A long unsaved top-level ingredient and its reason should wrap together.
            await button(head,'Undo').click();
            await conflict.locator('.food-review-icon').waitFor();
            await button(ingredients.locator('.quick-ingredient-actions'),'Add ingredient').click();
            await panel.locator('[name=ingredient]').fill('stone ground whole wheat flour for country style bread with seeds and grains');
            await panel.locator('[name=quantity]').fill('1');
            await button(panel,'Done').click();
            const singles = ingredients.locator(':scope > ul > li[data-quick-kind=ingredient]:not(.recipe-preview-choice-group)');
            await singles.locator('.food-review-reason').filter({hasText:/stone ground/i}).waitFor();
            for (const width of [1920,430,320]) {
                await page.setViewportSize({width,height:900});
                aligned(await measure(singles),width);
            }
            // An affected default outranks alternatives regardless of the
            // order they appear in. All findings still count once each.
            await page.setViewportSize({width:1440,height:900});
            await button(group.locator('[data-selected=false]'),'Add ingredient to bundle').click();
            await panel.locator('[name=ingredient]').fill('gluten');
            await panel.locator('[name=quantity]').fill('1');
            await button(panel,'Done').click();
            await status('conflict',3,true);
            await water.check();
            await group.locator('[data-selected=true] .food-choice-warning[data-kind=selected]').waitFor();
            await group.locator('summary').click();
            assert.match(await parentWarning.getAttribute('aria-label'),/Selected conflict · 2 findings/);
            await parentWarning.click();
            await group.locator('[data-selected=true] .food-review-icon:focus').waitFor();
            assert(await water.isChecked());
            console.log(JSON.stringify({errors,warnings}));
            return;
        }
        if (scenario === 'profiles') {
            await page.setViewportSize({width:1720,height:1050});
            const head = page.locator('.recipe-preview-heading');
            const menu = page.locator('#recipeEditAiToolsMenu');
            const group = page.locator('.recipe-preview-choice-group');
            const item = page.locator('li[data-food-status=conflict]');
            const count = kind => bar.locator('[data-kind=' + kind + '] b').filter({hasText:/^1$/}).waitFor();
            const openMenu = () => button(head,'AI Tools').click();
            const tool = name => menu.getByRole('menuitem',{name,exact:true}).click();
            const snapshot = () => page.evaluate(() => recipeEditorCurrentSaveSnapshot());
            const check = () => button(bar,'Recheck Food Rules').click();
            const done = () => bar.locator('[role=status]').filter({hasText:'Checked'}).waitFor();
            const profile = page.locator('.pp-dialog[open]');
            const picker = () => page.locator('.pp-trigger').click();
            const warnings = [];
            page.on('console', msg => {
                if (['error','warning'].includes(msg.type())) warnings.push(msg.text());
            });
            await page.goto(base + '/recipe/edit?viewer_user_id=user-a&url=' +
                encodeURIComponent('https://example.com/dish0') + '#recipe-preview');
            // Wait for the initial review projection before opening its actions.
            await status('alternative',1,false);
            await openMenu();
            await shot('menu');
            await tool('Recheck Food Rules');
            await count('alternative');
            assert.match(await page.title(),/Chilcano/);
            assert.equal(await group.locator('details[open]').count(),1);
            assert.equal(await item.count(),1);
            assert.match(await item.innerText(),/gluten/i);
            assert.doesNotMatch(await group.innerText(),/alternative conflict/i);
            assert.equal(await group.locator('.food-choice-warning:visible').count(),1);
            assert(await group.locator('[data-selected=false] .food-choice-warning[data-kind=alternative]').isVisible());
            assert.equal(await bar.locator('[data-kind=selected]').count(),0);
            await shot('alternative');
            const original = await snapshot();
            await group.locator('summary').click();
            // Pause a manual request while the profile editor changes a rule.
            let resume, started;
            const delayed = new Promise(resolve => { resume = resolve; });
            const sent = new Promise(resolve => { started = resolve; });
            await page.route('**/api/recipe_preview', async route => {
                const old = await route.fetch();
                started();
                await delayed;
                await route.fulfill({response:old});
            }, {times:1});
            await check();
            await sent;
            await status('checking',0,true);
            const updateRules = async add => {
                const html = await (await page.request.get(base + '/sections/rules')).text();
                const {food_rules,dietary} = JSON.parse(html.split('id="rulesEditorData">')[1].split('</script>')[0]);
                if (add) {
                    food_rules.avoid.push({label:'Avoid scallions',terms:['scallions']});
                    dietary.rows.avoid.push({id:require('node:crypto').randomUUID().replaceAll('-',''),
                        independent:true,origin:'manual'});
                } else {
                    const index = food_rules.avoid.findIndex(rule => rule.label === 'Avoid scallions');
                    assert(index >= 0);
                    food_rules.avoid.splice(index,1);
                    dietary.rows.avoid.splice(index,1);
                }
                const response = await page.request.post(base + '/api/food_rules',{data:{food_rules,dietary}});
                assert(response.ok(), await response.text());
                await page.evaluate(() => {
                    const channel = new BroadcastChannel('pantry-food-rules');
                    channel.postMessage('changed');
                    channel.close();
                });
            };
            await updateRules(true);
            await count('selected');
            resume();
            assert.equal(await group.locator('details[open]').count(),0);
            assert.equal(await item.count(),2);
            await updateRules(false);
            await bar.getByText('Food Review (1)').waitFor();
            assert.equal(await group.locator('details[open]').count(),0);
            await check();
            await done();
            assert(await button(bar,'Recheck Food Rules').evaluate(el => el === document.activeElement));
            assert.equal(await snapshot(),original);
            assert.equal(await group.locator('details[open]').count(),1);
            assert(await button(head,'Undo').isDisabled());
            await group.locator('summary').click();
            await button(bar,'Flagged only').click();
            const filter = bar.getByLabel('Filter flagged ingredients');
            await filter.selectOption('alternative');
            assert.equal(await item.count(),1);
            assert(await item.isVisible());
            assert(!await group.locator('[data-selected=true]').isVisible());
            await filter.selectOption('selected');
            assert(!await item.isVisible());
            await filter.selectOption('alternative');
            await button(bar,'View item').click();
            assert.equal(await item.locator('button:focus').count(),1);
            await button(bar,'Flagged only').click();
            await item.locator('.food-review-icon').click();
            assert.equal(await panel.locator('[name=ingredient]').inputValue(),'gluten');
            await panel.getByText(/Avoid wheat products/).first().waitFor();
            await button(panel,'Cancel').click();

            await group.locator('input[value=mix]').check();
            await count('selected');
            assert.equal(await bar.locator('[data-kind=alternative]').count(),0);
            assert.equal(await bar.locator('.food-check-chips .fq-chip').count(),2);
            assert.equal(await bar.locator('.food-check-chips button').count(),0);
            await button(bar,'View 2 dietary checks').click();
            assert.equal(await bar.locator('.food-check-row:visible').count(),2);
            await page.evaluate(() => window.aiPantryTheme.setPreference('light'));
            await bar.evaluate(el => el.scrollIntoView({block:'start'}));
            await shot('selected');
            await page.evaluate(() => window.aiPantryTheme.setPreference('dark'));
            const unsaved = await snapshot();
            assert.notEqual(original,unsaved);
            await page.setViewportSize({width:390,height:844});
            await bar.evaluate(el => el.scrollIntoView({block:'start'}));
            await page.locator('#appContent').evaluate(el => el.scrollTop -= 75);
            assert(await bar.evaluate(el => el.scrollWidth <= el.clientWidth+1));
            assert(await group.evaluate(el => el.scrollWidth <= el.clientWidth+1));
            await shot('recheck-mobile');
            await button(bar,'View item').click();
            await shot('flag-mobile');
            await page.setViewportSize({width:1720,height:1050});

            await picker();
            await button(profile,'Shop only for Alex').click();
            await bar.getByText('Alex',{exact:true}).waitFor();
            await bar.getByText('No active food rules for this profile.').waitFor();
            await status('unchecked',0,true);
            assert.equal(await snapshot(),unsaved);
            await picker();
            await profile.locator('input[value=me]').check();
            await button(profile,'Use selection').click();
            await count('selected');
            assert.match(await bar.innerText(),/Alex/);
            assert(await button(bar,'View 2 dietary checks').isVisible());
            await picker();
            await profile.locator('input[name=all]').check();
            await button(profile,'Use selection').click();
            await bar.getByText('Entire Household',{exact:true}).waitFor();
            await count('selected');
            assert.equal(await snapshot(),unsaved);

            await button(bar,'Flagged only').click();
            await page.route('**/api/recipe_preview',route => route.fulfill({json:{ok:true,food_review:{error:'offline'}}}),{times:1});
            await check();
            await bar.getByText(/Results outdated/).waitFor();
            await status('error',0,true);
            assert.equal(await page.locator('.food-review-hidden').count(),0);
            await count('selected');
            await button(bar,'Retry').click();
            await done();
            await count('selected');
            assert.equal(await snapshot(),unsaved);
            await button(head,'Undo').click();
            await count('alternative');
            await button(head,'Redo').click();
            await count('selected');
            await group.locator('input[value=broth]').check();
            await count('alternative');
            await button(page.locator('.recipe-preview-ingredients'),'Combined').click();
            await count('alternative');
            await button(bar,'View item').click();
            await group.locator('details[open]').waitFor();
            assert(await item.isVisible());
            assert(await page.evaluate(() => integratedRecipePreview.options.combine_ingredients));
            await openMenu();
            await tool('Suggest Ingredient Alternatives');
            const candidate = page.locator('.food-review-candidate');
            await candidate.click();
            await button(panel,'Use cornstarch').waitFor();
            assert.equal(await button(panel,'Use wheat flour').count(),0);
            await shot('ai-suggestions');
            await button(panel,'Add as another choice').click();
            assert(await panel.locator('[name=keepOriginal]').isChecked());
            await button(panel,'Done').click();
            await group.locator('.recipe-preview-choice-option').nth(2).waitFor();
            const bundles = group.locator('.recipe-preview-choice-option');
            assert.match(await bundles.last().innerText(),/water.*cornstarch/s);
            assert.match(await bundles.nth(1).locator('ul').innerText(),/water.*gluten/s);
            assert.doesNotMatch(await bundles.nth(1).innerText(),/cornstarch/);
            assert(await group.locator('input[value=broth]').isChecked());
            await count('alternative');
            assert.equal(await page.locator('vite-error-overlay,nextjs-portal').count(),0);
            console.log(JSON.stringify({errors,warnings}));
            return;
        }
        await page.locator('[data-quick="review"]').click();
        assert.equal(await page.locator('.rl-card').count(),1);
        await page.locator('.rl-card [data-review]').click();
        const initial = ['legacy','last-flag'].includes(scenario) ? 1 : 2;
        await bar.getByText('Food Review (' + initial + ')').waitFor();
        assert.equal(await shield.getAttribute('aria-expanded'),'true');
        assert.equal(await page.locator('.food-review-icon:focus').count(),1);
        if (scenario) {
            const warning = page.locator('[data-food-status=review] .food-review-icon');
            const choices = page.locator('dialog.quick-choices[open]');
            const group = page.locator('.recipe-preview-choice-group');
            const groupName = () => group.locator('[role=radiogroup]').getAttribute('aria-label');
            const head = page.locator('.recipe-preview-heading');
            const open = async () => {
                await warning.click();
                await button(panel,'Split into ingredient choices').waitFor();
                assert.equal(await panel.locator('[name=choices]:visible').count(),0);
            };
            if (scenario === 'last-flag') {
                await button(bar,'Flagged only').click();
                await open();
                await button(panel,'Split into ingredient choices').click();
                await button(choices,'Apply choices').click();
                await bar.getByText('No identified conflict in available evidence. AI rule coverage is incomplete.').waitFor();
                await group.locator('details[open]').waitFor();
                assert.equal(await group.locator('.recipe-preview-choice-option:visible').count(),2);
                const selected = group.locator('[data-selected=true]');
                assert.equal(await selected.locator('.recipe-preview-amount').innerText(), '2 cups');
                assert.match(await selected.locator('.recipe-task-text').innerText(), /fish broth/);
                assert.equal(await button(bar,'Flagged only').getAttribute('aria-pressed'),'true');
                await button(bar,'Flagged only').click();
                await shot('expanded-broth');
                await button(head,'Undo').click();
                await warning.waitFor();
                assert.equal(await group.count(),0);
                console.log(JSON.stringify({errors}));
                return;
            }
            if (scenario === 'legacy') {
                const label = choices.locator('[data-choice-label]');
                const restore = button(choices,'Restore original wording');
                if (!await group.locator('details[open]').count()) await group.locator('summary').click();
                assert.equal(await groupName(),'Choose one option for Cooking liquid');
                assert.equal(await group.locator('summary .recipe-preview-selection:visible').innerText(),'water');
                await button(group,'Edit ingredient').click();
                assert.equal(await label.inputValue(),'Cooking liquid');
                await restore.click();
                assert.equal(await label.inputValue(),'2 cups fish broth or water');
                await button(choices,'Done').click();
                await choices.waitFor({state:'hidden'});
                assert.equal(await group.locator('summary .recipe-preview-selection:visible').innerText(),'water');
                await button(group,'Edit ingredient').click();
                await label.fill('Soup base for 2');
                await button(choices,'Done').click();
                await group.getByRole('radiogroup',{name:'Choose one option for Soup base for 2'}).waitFor();
                assert.equal(await group.locator('summary .recipe-preview-selection:visible').innerText(),'water');
            } else {
                await open();
                await shot('choices');
            }
            if (scenario === 'keep') {
                await button(panel,'Keep original wording').click();
                await button(panel,'Review choices again').waitFor();
                await button(panel,'Done').click();
                await bar.getByText('Food Review (1)').waitFor();
            } else if (scenario === 'split') {
                await button(panel,'Suggest alternatives with AI').click();
                await button(panel,'Add as another choice').click();
                await choices.waitFor();
                assert.equal(await choices.locator('.bundle-item').count(),3);
                await button(choices,'Cancel').click();
                await warning.waitFor();
                assert.equal(await group.count(),0);
                await open();
                await panel.locator('[name=ingredient]').fill('1 tablespoon citric acid or 1 teaspoon lemon juice');
                await button(panel,'Use lemon juice only').waitFor();
                await button(panel,'Split into ingredient choices').click();
                await choices.locator('[data-assessment=conflict]').waitFor();
                assert.equal(await choices.locator('[data-choice-default]').last().isChecked(),true);
                assert.equal(await choices.locator('[data-choice-field=unit]').last().inputValue(),'teaspoon');
                await button(choices,'Cancel').click();
                await button(bar,'Flagged only').click();
                await page.setViewportSize({width:390,height:844});
                await open();
                await button(panel,'Split into ingredient choices').click();
                await choices.locator('.food-choice-check').first().waitFor();
                const label = choices.locator('[data-choice-label]');
                const restore = button(choices,'Restore original wording');
                assert.equal(await label.inputValue(),'2 cups fish broth or water');
                assert(await restore.isDisabled());
                await button(choices,'Add option').waitFor();
                await label.fill('Cooking liquid');
                assert.match(await choices.locator('.choice-original').innerText(), /2 cups fish broth OR water/);
                await choices.locator('[data-choice-default]').last().check();
                assert.equal(await label.inputValue(),'Cooking liquid');
                await restore.click();
                assert.equal(await label.inputValue(),'2 cups fish broth or water');
                await choices.locator('[data-choice-default]').first().check();
                await choices.locator('.bundle-summary').first().click();
                const amount = choices.locator('[data-choice-field=quantity]').first();
                await amount.fill('1');
                assert.equal(await label.inputValue(),'1 cup fish broth or 2 cups water');
                await amount.fill('2');
                await choices.locator('.bundle-summary').first().click();
                assert.deepEqual(await choices.locator('[data-choice-field=ingredient]').evaluateAll(nodes=>nodes.map(n=>n.value)),['fish broth','water']);
                assert.equal(await choices.locator('[data-choice-default]').first().isChecked(),true);
                assert.equal(await choices.locator('[data-choice-field=quantity]').last().inputValue(),'2');
                assert.equal(await choices.locator('[data-choice-field=unit]').last().inputValue(),'cup');
                await choices.locator('[data-choice-default]').last().check();
                await shot('split-mobile');
                assert(await choices.evaluate(el=>el.scrollWidth <= el.clientWidth+1));
                await button(choices,'Apply choices').click();
                await group.waitFor();
                await bar.getByText('Food Review (1)').waitFor();
                const toast = page.locator('#recipeQuantityUpdateOverlay.is-history.visible');
                const expanded = group.locator('details[open]');
                await expanded.waitFor();
                assert.equal(await expanded.locator('.recipe-preview-choice-option:visible').count(),2);
                assert.equal(await expanded.locator('summary:focus').count(),1);
                assert.match(await expanded.locator('[data-selected=true]').innerText(),/water/);
                assert.equal(await button(bar,'Flagged only').getAttribute('aria-pressed'),'true');
                assert.equal(await toast.count(),1);
                assert.match(await toast.innerText(),/Created 2 ingredient choices\. water selected as default\./i);
                assert(await group.evaluate(el => el.getBoundingClientRect().top >=
                    document.querySelector('.recipe-preview-heading').getBoundingClientRect().bottom - 1));
                assert(await group.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
                await shot('expanded-mobile');
                await button(toast,'Undo').click();
                await warning.waitFor();
                assert.equal(await group.count(),0);
                await page.setViewportSize({width:1440,height:900});
                await button(head,'Redo').click();
                await expanded.waitFor();
                assert.equal(await button(bar,'Flagged only').getAttribute('aria-pressed'),'true');
                await button(bar,'Flagged only').click();
                assert.equal(await group.locator('summary .recipe-preview-selection:visible').innerText(),'water');
                await shot('expanded-desktop');
                await expanded.locator('summary').press('Enter');
                assert.equal(await expanded.count(),0);
                await button(group,'Edit ingredient').click();
                assert.equal(await label.inputValue(),'2 cups fish broth or water');
                await label.fill('Soup base for 2');
                await shot('custom-heading');
                await button(choices,'Cancel').click();
                assert.equal(await groupName(),'Choose one option for 2 cups fish broth or water');
            }
            await button(head,'Save Changes').click();
            await button(page,'Save Without PDF').click();
            await head.locator('[data-preview-action="edit"]:visible').waitFor();
            await page.goto(base + '/#currentRecipeUrlLogCard');
            await page.locator('.rl-card [data-review]').click();
            await bar.getByText('Food Review (1)').waitFor();
            if (scenario === 'legacy') {
                assert.equal(await groupName(),'Choose one option for Soup base for 2');
                await button(group,'Edit ingredient').click();
                assert.equal(await choices.locator('[data-choice-label]').inputValue(),'Soup base for 2');
                await button(choices,'Restore original wording').click();
                assert.equal(await choices.locator('[data-choice-label]').inputValue(),'2 cups fish broth or water');
                await button(choices,'Cancel').click();
                assert.equal(await groupName(),'Choose one option for Soup base for 2');
            } else if (scenario === 'split') {
                await group.waitFor();
                assert.equal(await groupName(),'Choose one option for 2 cups fish broth or water');
                assert(await group.locator('.recipe-swap').isVisible());
                assert.equal(await group.locator('details[open]').count(),0);
                await button(head,'Back to Editor').click();
                await page.locator('[data-recipe-edit-tab=ingredients]').click();
                await page.evaluate(() => setRecipeEditIngredientView('choices',{persist:false}));
                const article = page.locator('#recipeEditIngredientViewChoices .recipe-choice-group');
                await button(article,'Edit choice group').click();
                const name = article.locator('[data-choice-label]');
                assert.equal(await name.inputValue(),'2 cups fish broth or water');
                await name.fill('Soup liquid');
                await button(article,'Restore original wording').click();
                assert.equal(await name.inputValue(),'2 cups fish broth or water');
                assert.equal(await page.evaluate(() => collectRecipeIngredientRows()[1].original_text),
                    '2 cups fish broth OR water');
            } else {
                assert.equal(await group.count(),0);
                assert.match(await page.locator('.recipe-preview-ingredients:visible').innerText(), /fish broth OR water/i);
            }
            console.log(JSON.stringify({errors}));
            return;
        }
        const count = (kind, n) => bar.locator('[data-kind=' + kind + '] b').filter({hasText:String(n)}).waitFor();
        await count('shopping',1);
        await shot('desktop');
        await button(bar,'Flagged only').click();
        assert.equal(await page.locator('li[data-quick-kind=ingredient]:visible').count(),2);
        await button(bar,'Next').click();
        await page.locator('[data-food-status=conflict] .food-review-icon').click();
        await button(panel,'Suggest alternatives with AI').click();
        await button(panel,'Use lemon juice').waitFor();
        assert.equal(await button(panel,'Use sodium nitrate').count(),0);
        await shot('dialog');
        await button(panel,'Use lemon juice').click();
        await button(panel,'Cancel').click();
        assert.equal(await page.locator('[data-food-status=conflict]').count(),1);
        await page.setViewportSize({width:390,height:844});
        await page.locator('[data-food-status=review] .food-review-icon').click();
        await button(panel,'Use water only').waitFor();
        await shot('mobile');
        await button(panel,'Use water only').click();
        assert.equal(await panel.locator('[name=quantity]').inputValue(),'2');
        await button(panel,'Done').click();
        await count('shopping',2);
        await button(bar,'Flagged only').click();
        await shot('resolved');
        assert.equal(await page.locator('li[data-quick-kind=ingredient]:visible').count(),3);
        await page.setViewportSize({width:1440,height:900});
        const head = page.locator('.recipe-preview-heading');
        await button(head, 'Undo').click();
        await count('review',1);
        await button(head, 'Redo').click();
        await count('shopping',2);

        const conflict = page.locator('[data-food-status=conflict] .food-review-icon');
        await conflict.click();
        const field = panel.locator('[name=ingredient]');
        await field.fill('lemon juice');
        await panel.locator('[name=keepOriginal]').check();
        await button(panel, 'Done').click();
        await page.locator('.recipe-preview-choice-group').waitFor();
        await page.locator('.recipe-preview-choice-group summary').click();
        const selected = page.locator('.recipe-preview-choice-option[data-selected=true]');
        assert.match(await selected.innerText(), /citric acid/);
        assert.match(await page.locator('.recipe-preview-choice-option[data-selected=false]').innerText(), /lemon juice/);
        await button(head, 'Undo').click();
        await page.locator('.recipe-preview-choice-group').waitFor({state:'detached'});
        await conflict.click();
        await field.fill('lemon juice');
        page.once('dialog', d => d.accept());
        const req = page.waitForRequest(r => r.url().endsWith('/api/recipe_preview/shopping-list'));
        await button(panel, 'Use for shopping list only').click();
        const payload = (await req).postDataJSON();
        assert.equal(payload.recipe.ingredients[2].ingredient,'lemon juice');
        await panel.waitFor({state:'hidden'});
        assert.equal(await conflict.count(), 1);
        await conflict.click();
        await field.fill('lemon juice');
        await button(panel, 'Done').click();
        await count('shopping',3);
        assert.equal(await page.locator('[data-food-status=conflict]').count(),0);
        await button(head,'Save Changes').click();
        await button(page,'Save Without PDF').click();
        await head.locator('[data-preview-action="edit"]:visible').waitFor();
        await page.goto(base + '/#currentRecipeUrlLogCard');
        await page.locator('[data-quick="review"] [data-total="review"]').filter({hasText:/^0$/}).waitFor();
        const clear = page.locator('.rl-chips [data-action=reset]');
        if (await clear.isVisible()) await clear.click();
        await page.locator('.rl-card').first().waitFor();
        assert.equal(await page.locator('.rl-card [data-review]:visible').count(),0);
        console.log(JSON.stringify({errors}));
    } catch (err) {
        await shot('error');
        console.error(errors, page.url(), (await page.locator('body').innerText()).slice(-680));
        throw err;
    } finally {
        await browser.close();
    }
})().catch(err => { console.error(err); process.exitCode = 1; });
