const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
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
        // The settings shell also asks for favorite state for demo cards
        // absent from the temporary account's recipe catalog.
        if (pathname==='/api/recipe_favorite' && route.request().method()==='GET')
            return route.fulfill({json:{ok:true,favorite:false}});
        if (pathname === '/api/device-status') return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    const shot = async name => {
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({path:process.env.RECIPE_SCREENSHOTS + '/fr-' + name + '.png'});
    };
    const panel = page.locator('dialog.quick-ingredient[open]');
    const bar = page.locator('dialog.fra[open]');
    const shield = page.locator('.food-review-toggle');
    const button = (root,name) => root.getByRole('button',{name,exact:true});
    const undoButton = page.locator('[data-history-step=undo]');
    const redoButton = page.locator('[data-history-step=redo]');
    const clean = async () => assert.equal(await page.locator('.food-review-bar,.food-review-icon,.food-shopping-icon,.rule-matrix').count(),0);
    const status = async (kind,count) => {
        const badge = count ? ':has(.food-review-count:text-is("'+count+'"))' : ':not(:has(.food-review-count))';
        await page.locator('.food-review-toggle[data-status='+kind+']'+badge).waitFor();
        assert.equal(await shield.getAttribute('aria-haspopup'),'dialog');
        await clean();
    };
    const close = async () => {
        await button(bar,'Close assessment').click();
        await bar.waitFor({state:'detached'});
    };
    const advanced = async () => {
        if (!await bar.locator('.fra-menu').isVisible()) await bar.locator('.fra-more-actions > summary').click();
    };
    const recheck = async () => {
        if (!await bar.isVisible()) await shield.click();
        await bar.getByText('↻  Recheck').click();
    };
    const editFromAssessment = async (target) => {
        await target.click();
        await button(bar,'Edit & explore alternatives').click();
        await panel.waitFor();
    };
    const openQuick = async () => {
        if (await bar.isVisible()) await close();
        await button(page.locator('.recipe-preview-heading'),'Quick Edit').click();
        await page.locator('.is-quick-editing .quick-ingredient-actions').waitFor();
        await clean();
    };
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
        const reason = li.querySelector('.fra-row-action.actionable');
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
        await page.locator('#recipesPage .rl-card').first().waitFor();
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
            const card = page.locator('#recipesPage .rl-card[data-recipe-url="https://example.com/dish0"]');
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
                    const {openAssessment}=await import('/static/js/food-rule-workspace.js');
                    const columns=Array.from({length:r},(_,i)=>({id:i,label:'Test '+i,category:'avoid',group:'A'}));
                    const rows=Array.from({length:n},(_,i)=>({ingredient:'Blend '+i,
                        checks:columns.map(c=>({...c,explanation:'Awaiting formulation',ai:{coverage:'missing'},
                            status:'insufficient_information',processing:'pending',verification:[]}))}));
                    const matrix={rows,columns,total:n*r,eligible_pairs:n*r,scope:'A',configuration_conflicts:[],
                        rules:r,counts:{missing:n*r},checked:1,summary:{total:n*r,affected:0,
                            states:{pending:n*r},statuses:{insufficient_information:n*r}}};
                    const start=performance.now();
                    const actions=window.ingredientAssessments.session({matrix,ingredients:[],enabled:false,eligible:r},()=>true);
                    const dialog=openAssessment({actions,title:'Large',origin:document.body,reminders:()=>[],question:()=>''});
                    const width=dialog.clientWidth;
                    const opened=performance.now();
                    const entries=dialog.querySelectorAll('.fra-overview-row');
                    entries[0].click();
                    const cells=dialog.querySelectorAll('.fra-detail .fra-card').length;
                    dialog.close();
                    return {n,r,openMs:Math.round(opened-start),firstMs:Math.round(performance.now()-opened),
                        entries:entries.length,cells,fits:width<=innerWidth};
                },[n,r]);
                const after = await cdp.send('Runtime.getHeapUsage');
                assert.equal(metrics.cells,r);
                assert.equal(metrics.entries,n);
                assert(metrics.fits);
                rendering.push({...metrics,heapMiB:Math.round((after.usedSize-before.usedSize)/10485.76)/100});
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
                await openQuick();
                const group = page.locator('.recipe-preview-choice-group');
                const warning = group.locator('li[data-preview-component]').filter({hasText:/potatoes/i}).first();
                if (!await warning.isVisible()) await group.locator('summary').first().click();
                await editFromAssessment(warning.locator('.fra-row-action'));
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
                await shield.click();
                await advanced();
                assert.deepEqual(requests, []);
                const notice = /49 custom terms use 2 AI requests/;
                let prompt;
                page.once('dialog', dialog => { prompt = dialog.message(); return dialog.accept(); });
                await button(bar,'Check missing composition').click();
                await bar.locator('.fra-menu').getByText(/ingredient compositions assessed/).waitFor({state:'attached'});
                await bar.locator('.fra-notice').waitFor({state:'hidden'});
                await bar.locator('.fra-overview-row').filter({hasText:/potatoes/i}).click();
                await bar.getByText(/potatoes · AI assessed/i).waitFor();
                assert.match(prompt, notice);
                assert.equal(requests.filter(a => a === 'bulk').length, 1);
                assert.equal(await bar.getByText(/Too many custom terms/).count(),0);
                await shot('composition-complete');
                await close();
                await warning.waitFor();
                await warning.locator('.fra-row-action').waitFor({state:'detached'});
                await page.goto(base+'/?assessment_settings=1#rulesCard');
                const settings = page.locator('[data-ingredient-ai-settings]');
                await settings.getByText('AI on').waitFor();
                await settings.getByText(notice).waitFor();
                console.log(JSON.stringify({errors,warnings,base}));
                return;
            }
            await tool('Food Rule Assessment');
            const report = bar;
            await bar.waitFor();
            await clean();
            await advanced();
            assert.match(await report.innerText(), /eligible rule checks/);
            await page.keyboard.press('Escape');
            if (scenario === 'accuracy' || scenario === 'review-integrity') {
                const first = report.locator('.fra-overview-row').first();
                assert.match(await report.innerText(),/My Profile/);
                if (scenario==='review-integrity') assert(await report.locator('.fra-notice').isVisible());
                await first.click();
                const detail=bar.locator('.fra-detail');
                assert.match(await detail.innerText(),/Possible conflict/);
                assert.equal(await detail.locator('.fra-card .fra-mark.red').count(),0);
                if (scenario==='accuracy') {
                    await detail.getByText(/Excluded by precaution/).first().waitFor();
                    await page.keyboard.press('Escape');
                    await report.locator('.fra-overview-row').nth(1).click();
                    await detail.getByText(/Food Standards Agency/).first().waitFor();
                    assert(await detail.locator('.fra-card .fra-mark.red').count());
                }
                for (const width of [1440,390,1440]) {
                    await page.setViewportSize({width,height:844});
                    assert(await report.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
                    await shot(scenario+'-'+width);
                }
                assert.deepEqual(requests,[]);
                console.log(JSON.stringify({errors,warnings,base}));
                return;
            }
            await page.waitForTimeout(900);
            assert.deepEqual(requests,[]);
            const prompt = page.waitForEvent('dialog').then(async d => {
                await d.dismiss();
                return d;
            });
            await button(bar,'Analyze with AI').click();
            const estimate = await prompt;
            // Two formulation questions for each compound. The plain item
            // and undeclared preference require no model inference.
            assert.match(estimate.message(), /6 comparisons · 4 selected for AI/);
            assert.match(estimate.message(), /Estimated new AI requests: 1/);
            assert.deepEqual(requests,['preflight']);
            const message = bar.locator('.ingredient-ai-progress').filter({hasText:'Cancelled'});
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
            await button(bar,'Analyze with AI').click();
            await bar.locator('.fra-menu').getByText(/4 of 9 eligible/).waitFor({state:'attached'});
            await bar.locator('.fra-overview-row').first().click();
            assert.match(await bar.locator('.fra-detail').textContent(),/acidifier/i);
            await page.keyboard.press('Escape');
            await button(bar,'Comparison Matrix').click();
            assert.equal(await report.locator('.fra-cell').count(),9);
            await page.mouse.move(0,0);
            await report.evaluate(el=>el.scrollTop=0);
            await shot('matrix-dark');
            await page.evaluate(() => window.aiPantryTheme.setPreference('light'));
            await page.setViewportSize({width:390,height:844});
            await report.evaluate(el=>el.scrollTop=0);
            assert(await report.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
            await shot('matrix-mobile');
            await page.setViewportSize({width:1440,height:900});
            await advanced();
            assert(await bar.getByRole('link',{name:/Assessment Settings/}).isVisible());
            page.once('dialog',d=>d.dismiss());
            await button(bar,'Reassess all with AI').click();
            await bar.getByText(/Cancelled/).waitFor();
            assert(!requests.includes('refresh_rules'));
            await advanced();
            page.once('dialog',d=>d.accept());
            await Promise.all([page.waitForResponse(r => r.url().endsWith('/api/food_rules/assessments') &&
                r.request().postDataJSON()?.action === 'progress'),button(bar,'Reassess all with AI').click()]);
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
            const show = async () => {
                await page.mouse.move(1,1);
                await shield.evaluate(el => {
                    el.closest('.reading-checks').scrollIntoView({block:'start'});
                    document.querySelector('#appContent').scrollTop -= document.querySelector('.recipe-preview-heading').offsetHeight+12;
                });
            };
            assert.equal(page.url(),address);
            assert(await page.title());
            const prefs = await context.newPage();
            await prefs.goto(base+'/?assessment_settings=1#rulesCard');
            prefs.once('dialog',dialog=>dialog.accept());
            await button(prefs,'Enable AI checks').click();
            await prefs.getByText('AI on',{exact:true}).waitFor();
            await prefs.close();
            await page.locator('.food-review-toggle[aria-label*="1 of 2 checks completed"]').waitFor();
            await shield.click();
            await advanced();
            page.once('dialog',dialog=>dialog.accept());
            await button(bar,'Check missing composition').click();
            await bar.locator('.fra-menu').getByText(/^[1-9].*of .*ingredient compositions/).waitFor({state:'attached'});
            await bar.locator('.fra-overview-row').filter({hasText:/Teriyaki sauce/i}).click();
            await bar.getByText(/teriyaki sauce · AI assessed/i).waitFor();
            assert.match(await bar.locator('.fra-detail').textContent(),/Soy Sauce.*Wheat.*Gluten/i);
            const composition = bar.locator('.fra-composition');
            await composition.locator('summary').click();
            for (const [action,next] of [['Reject','Restore suggestion'],['Restore suggestion','Reject']]) {
                await button(composition,action).click();
                await bar.locator('.fra-overview-row').filter({hasText:/Teriyaki sauce/i}).click();
                await composition.locator('summary').click();
                await button(composition,next).waitFor();
            }
            await close();
            await status('review',1);
            assert.equal(await sauce.getAttribute('data-food-status'),'review');
            await show();
            await shot('teriyaki-review');
            await button(head,'Quick Edit').click();
            await page.locator('.is-quick-editing .food-review-toggle[data-status=review]').waitFor();
            if (!await group.locator('details[open]').count()) await group.locator('summary').first().click();
            await group.locator('[value=water]').check();
            await status('clear',0);
            await show();
            await shot('teriyaki-water');
            await group.locator('[value=broth]').check();
            await status('review',1);
            page.once('dialog',dialog => dialog.accept());
            await sauce.getByRole('button',{name:/Delete .*ingredient/i}).click();
            await status('clear',0);
            await undoButton.click();
            await status('review',1);
            await redoButton.click();
            await status('clear',0);
            await undoButton.click();
            await status('review',1);
            await recheck();
            await bar.waitFor();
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
                    el.closest('.reading-checks').scrollIntoView({block:'start'});
                    document.querySelector('#appContent').scrollTop -= document.querySelector('.recipe-preview-heading').offsetHeight+12;
                });
            };
            assert.equal(page.url(),address);
            assert(await page.title());
            await status('conflict',1);
            await row.locator('.fra-row-action').click();
            assert.match(await bar.locator('.fra-detail').innerText(), /No Gluten/i);
            assert.equal(await bar.locator('.fra-detail .fra-card .fra-mark.red').count(),1);
            await close();
            await showShield();
            await shot('wheat-confirmed');
            await row.locator('.fra-row-action').filter({hasText:/Conflict/}).waitFor();
            await row.locator('.fq-trigger').click();
            const question = page.locator('.fq-dialog[open]');
            await question.locator('.fq-chip').filter({hasText:'Confirmed conflict'}).waitFor();
            assert.match(await question.locator('.fq-primary p').innerText(),/alternative to Wheat.*gluten/i);
            await button(question,'Close').click();
            await button(head,'Quick Edit').click();
            await page.locator('.is-quick-editing .food-review-toggle[data-status=conflict]').waitFor();
            if (!await row.isVisible()) await group.locator('summary').first().click();
            await row.locator('.fra-row-action.actionable').waitFor();
            if (!await group.locator('details[open]').count()) await group.locator('summary').first().click();
            await group.locator('[value=water]').check();
            await status('clear',0);
            await group.locator('[data-selected=false] .fra-row-action.actionable').waitFor();
            await showShield();
            await shot('wheat-alternative');
            await group.locator('[value=broth]').check();
            await status('conflict',1);
            page.once('dialog', dialog => dialog.accept());
            await row.getByRole('button',{name:/Delete .*ingredient/i}).click();
            await status('clear',0);
            await undoButton.click();
            await status('conflict',1);
            await redoButton.click();
            await status('clear',0);
            const removed = page.waitForRequest(req => req.url().endsWith('/api/recipe_preview'));
            await recheck();
            const draft = (await removed).postDataJSON().recipe.ingredients;
            assert(!draft[0].substitutions.some(item => item.ingredient === 'Wheat'));
            await close();
            await status('clear',0);
            await group.locator('[data-selected=true]').getByRole('button',{name:/Add ingredient to (option|bundle)/}).click();
            await panel.locator('[name=ingredient]').fill('Wheat');
            await panel.locator('[name=quantity]').fill('1');
            assert.equal(await panel.locator('[name=optional]').isChecked(),false);
            await button(panel,'Done').click();
            await status('conflict',1);
            assert.match(await row.locator('.fra-warning-copy').innerText(), /Conflict · wheat/i);
            const request = page.waitForRequest(req => req.url().endsWith('/api/recipe_preview'));
            await recheck();
            const added = (await request).postDataJSON().recipe.ingredients[0].substitutions.find(item=>item.ingredient==='Wheat');
            assert.equal(added.optional,false);
            await close();
            await status('conflict',1);
            await page.evaluate(() => window.aiPantryTheme.setPreference('light'));
            await page.setViewportSize({width:390,height:844});
            await showShield();
            assert(await group.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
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
            await status('conflict',2);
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
                await tab.locator('.is-quick-editing .fra-row-action').first().waitFor();
                await state(tab, 'saved');
            };
            const split = async (tab, chooseWater) => {
                await tab.locator('li[data-quick-kind=ingredient]').filter({hasText:/fish broth OR water/i})
                    .locator('.fra-row-action').click();
                await button(tab.locator('dialog.fra[open]'),'Edit & explore alternatives').click();
                await button(tab.locator('dialog.quick-ingredient[open]'),'Split into ingredient choices').click();
                const choices = tab.locator('dialog.quick-choices[open]');
                if (chooseWater) await choices.locator('[data-choice-default]').last().check();
                await button(choices,'Apply choices').click();
                await group(tab).locator('details[open]').waitFor();
                await state(tab, 'dirty');
                assert.equal(await group(tab).locator('.recipe-preview-choice-option:visible').count(), 2);
            };
            const save = async (tab, action = 'Save Changes') => {
                await button(head(tab),action).click();
                await button(tab,'Save Without PDF').click();
            };
            await start(page);
            await clean();
            await status('unchecked',0);
            await page.setViewportSize({width:1680,height:980});
            const standalone=page.locator('.recipe-preview-ingredients > ul > li[data-quick-kind=ingredient]');
            aligned(await measure(standalone),1680);
            await shot('shopping-desktop');
            await shield.click();
            assert.equal(await bar.locator('.fra-overview-row').count(),5);
            await bar.locator('.fra-overview-row').filter({hasText:/ginger/i}).click();
            await bar.getByText(/When shopping.*organic/i).waitFor();
            await page.setViewportSize({width:390,height:844});
            assert(await bar.evaluate(el => el.scrollWidth<=el.clientWidth+1));
            await shot('shopping-mobile');
            await close();
            await page.setViewportSize({width:1440,height:900});
            const other = await context.newPage();
            other.setDefaultTimeout(7000);
            other.on('pageerror', error => errors.push(error.stack));
            await start(other);
            await split(other,true);
            await split(page,false);
            await status('unchecked',0);
            await group(page).locator('[data-selected=false] .fra-row-action').first().click();
            await bar.getByText(/When shopping.*organic/i).waitFor();
            await close();
            await shot('unsaved');
            const alternate = group(page).locator('[data-selected=false]');
            await button(alternate,'Add ingredient to option').click();
            const ingredient = page.locator('dialog.preview-edit-dialog[open]');
            await ingredient.locator('[name=ingredient]').fill('gluten');
            await ingredient.locator('[name=quantity]').fill('2');
            await button(ingredient,'Done').click();
            await alternate.locator('.fra-row-action.actionable').waitFor();
            await status('unchecked',0);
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
            await shield.click();
            await bar.locator('.fra-alternatives summary').click();
            await bar.locator('.fra-alternatives .fra-issue').filter({hasText:/gluten/i}).waitFor();
            await close();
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
            await other.locator('#recipesPage .rl-card').first().waitFor();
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
            await status('clear',0);
            await shield.click();
            await bar.locator('.fra-alternatives summary').click();
            assert(await bar.locator('.fra-alternatives .fra-issue').count()>=3);
            await close();
            await mode('combined');
            assert.match(await total.locator('summary').innerText(), /1 pint water/i);
            assert.equal(await total.locator('.food-choice-warning,.food-review-icon').count(),0);
            await mode('detailed');
            const first = groups.first();
            await first.locator('summary').click();
            await first.locator('[value=paprika]').check();
            await first.locator('[data-selected=true] .fra-row-action').waitFor();
            await first.locator('[value=gluten]').check();
            await status('conflict',1);
            await groups.last().locator('summary').click();
            await groups.last().locator('[value=gluten]').check();
            await status('conflict',2);
            await mode('combined');
            await status('conflict',2);
            assert.match(await total.locator('summary').innerText(), /1 pint gluten/i);
            const combinedWarning = total.locator(':scope > .fra-row-action');
            assert.equal(await total.locator('.food-choice-warning').count(),0);
            assert.equal(await combinedWarning.locator('.fra-warning-copy').innerText(),'Conflict · gluten');
            await combinedWarning.click();
            assert.match(await bar.locator('.fra-detail').innerText(),/gluten/i);
            const sources = bar.getByRole('combobox',{name:'Ingredient source'});
            assert.equal(await sources.locator('option').count(),2);
            await sources.selectOption({index:1});
            assert.equal(await sources.evaluate(n=>n.selectedIndex),1);
            await close();
            assert(await combinedWarning.evaluate(n=>document.activeElement===n));
            assert.equal(await total.locator('details[open]').count(),0);
            await total.locator('summary').first().click();
            assert(await combinedWarning.isHidden());
            assert.equal(await total.locator('.fra-row-action.actionable:visible').count(),2);
            await mode('detailed');
            await status('conflict',2);
            console.log(JSON.stringify({errors}));
            return;
        }
        if (scenario === 'alignment') {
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
            await status('clear',0);
            const previewWarning = group.locator(':scope > .food-choice-warning');
            await checkReviewBeforeSwap(group);
            await previewWarning.click();
            await bar.locator('.fra-detail').getByText(/Alternative ·/).first().waitFor();
            assert.equal(await bar.locator('.fra-detail .fra-card .fra-mark.red').count(),1);
            await close();
            assert(await previewWarning.evaluate(el=>document.activeElement===el));
            assert.equal(await group.locator('details[open]').count(),0);
            await openQuick();
            await status('clear',0);
            if (!await group.locator('details[open]').count()) await group.locator('summary').click();
            await conflict.locator('.fra-row-action').waitFor();
            assert.equal(await rows.count(),4);
            for (const width of [1920,1440,1366,390]) {
                await page.setViewportSize({width,height:900});
                aligned(await measure(rows),width);
                assert(await group.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
                await shot('alignment-'+width);
            }
            await page.setViewportSize({width:1440,height:900});
            const writes=[];
            page.on('request',r=>{if (r.method()==='POST' && /recipe_preview|assessments/.test(r.url())) writes.push(true);});
            await shield.focus();
            await shield.press('Enter');
            await bar.waitFor();
            await button(bar,'Comparison Matrix').click();
            await bar.getByLabel('Affected ingredients').check();
            assert.equal(await bar.locator('.fra-cell').count(),0);
            await page.keyboard.press('Escape');
            await shield.press('Space');
            await close();
            assert.equal(writes.length,0);
            await page.emulateMedia({media:'print'});
            assert(!await shield.isVisible() && !await previewWarning.isVisible());
            await page.emulateMedia({media:'screen'});
            assert(await conflict.locator('.fra-row-action').isVisible());
            await group.locator('input[value=broth]').check();
            await status('conflict',1);
            await group.locator('summary').click();
            await ingredients.locator('[data-ingredient-view=combined]').click();
            await status('conflict',1);
            await ingredients.locator('[data-ingredient-view=detailed]').click();
            await group.locator('summary').click();
            await undoButton.click();
            await status('clear',0);
            await redoButton.click();
            await status('conflict',1);
            await recheck();
            await close();
            await status('conflict',1);
            await clean();
            console.log(JSON.stringify({errors,warnings}));
            return;
        }
        if (scenario === 'profiles') {
            await page.setViewportSize({width:1720,height:1050});
            const head = page.locator('.recipe-preview-heading');
            const menu = page.locator('#recipeEditAiToolsMenu');
            const group = page.locator('.recipe-preview-choice-group');
            const item = page.locator('li[data-food-status=conflict]');
            const count = kind => kind==='selected' ? status('conflict',1) : status('clear',0);
            const openMenu = () => button(head,'AI Tools').click();
            const tool = name => menu.getByRole('menuitem',{name,exact:true}).click();
            const snapshot = () => page.evaluate(() => recipeEditorCurrentSaveSnapshot());
            const check = recheck;
            const done = close;
            const profile = page.locator('.pp-dialog[open]');
            const picker = () => page.locator('.pp-trigger').click();
            const warnings = [];
            page.on('console', msg => {
                if (['error','warning'].includes(msg.type())) warnings.push(msg.text());
            });
            await page.goto(base + '/recipe/edit?viewer_user_id=user-a&url=' +
                encodeURIComponent('https://example.com/dish0') + '#recipe-preview');
            // Wait for the initial review projection before opening its actions.
            await count('alternative');
            await openMenu();
            await tool('Food Rule Assessment');
            await bar.waitFor();
            await openQuick();
            await group.locator('summary').click();
            assert.equal(await item.count(),1);
            assert.match(await item.innerText(),/gluten/i);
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
            await status('checking',0);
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
            await count('alternative');
            assert.equal(await group.locator('details[open]').count(),0);
            await check();
            await done();
            assert.equal(await snapshot(),original);
            assert(await undoButton.isDisabled());
            await group.locator('summary').click();
            await editFromAssessment(item.locator('.fra-row-action'));
            assert.equal(await panel.locator('[name=ingredient]').inputValue(),'gluten');
            await panel.getByText(/Avoid wheat products/).first().waitFor();
            await button(panel,'Cancel').click();

            await group.locator('input[value=mix]').check();
            await count('selected');
            await item.locator('.fra-row-action').click();
            assert.equal(await bar.locator('.fra-detail .fra-card .fra-mark.red').count(),2);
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
            await close();
            await shot('flag-mobile');
            await page.setViewportSize({width:1720,height:1050});

            await picker();
            await button(profile,'Shop only for Alex').click();
            await page.locator('.food-review-toggle[aria-label*="Alex"]').waitFor();
            await status('unchecked',0);
            await shield.click();
            await bar.getByText(/No active food rules/).waitFor();
            await close();
            assert.equal(await snapshot(),unsaved);
            await picker();
            await profile.locator('input[value=me]').check();
            await button(profile,'Use selection').click();
            await count('selected');
            assert.match(await shield.getAttribute('aria-label'),/Alex/);
            await picker();
            await profile.locator('input[name=all]').check();
            await button(profile,'Use selection').click();
            await page.locator('.food-review-toggle[aria-label*="Entire Household"]').waitFor();
            await count('selected');
            assert.equal(await snapshot(),unsaved);

            await page.route('**/api/recipe_preview',route => route.fulfill({json:{ok:true,food_review:{error:'offline'}}}),{times:1});
            await check();
            await status('error',0);
            assert.equal(await page.locator('.fra-row-action').count(),0);
            await button(page.locator('dialog.fra-unavailable'),'Retry').click();
            await done();
            await count('selected');
            assert.equal(await snapshot(),unsaved);
            await undoButton.click();
            await count('alternative');
            await redoButton.click();
            await count('selected');
            await group.locator('input[value=broth]').check();
            await count('alternative');
            await button(page.locator('.recipe-preview-ingredients'),'Combined').click();
            await count('alternative');
            await shield.click();
            await bar.locator('.fra-alternatives summary').click();
            await editFromAssessment(bar.locator('.fra-alternatives .fra-issue').filter({hasText:/· Gluten · Alternative/i}));
            assert.equal((await panel.locator('[name=ingredient]').inputValue()).toLowerCase(),'gluten');
            await button(panel,'Suggest alternatives with AI').click();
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
        assert.equal(await page.locator('#recipesPage .rl-card').count(),1);
        await page.locator('#recipesPage .rl-card [data-review]').click();
        await bar.waitFor();
        assert.equal(await bar.locator('.fra-overview-row').count()>0,true);
        await openQuick();
        await page.locator('[data-ingredient-view=detailed]').click();
        const choiceRow = page.locator('li[data-quick-kind=ingredient]').filter({hasText:/fish broth OR water/i});
        const warning = choiceRow.locator('.fra-row-action');
        const conflict = page.locator('[data-food-status=conflict] .fra-row-action');
        if (scenario) {
            const choices = page.locator('dialog.quick-choices[open]');
            const group = page.locator('.recipe-preview-choice-group');
            const groupName = () => group.locator('[role=radiogroup]').getAttribute('aria-label');
            const head = page.locator('.recipe-preview-heading');
            const open = async () => {
                // These variants remove the organic requirement. Unresolved
                // choice wording alone is not a dietary warning.
                await choiceRow.waitFor();
                assert.equal(await warning.count(),0);
                await shield.click();
                await editFromAssessment(bar.locator('.fra-overview-row').filter({hasText:/fish broth OR water/i}));
                await button(panel,'Split into ingredient choices').waitFor();
                assert.equal(await panel.locator('[name=choices]:visible').count(),0);
            };
            if (scenario === 'last-flag') {
                await open();
                await button(panel,'Split into ingredient choices').click();
                await button(choices,'Apply choices').click();
                await clean();
                await group.locator('details[open]').waitFor();
                assert.equal(await group.locator('.recipe-preview-choice-option:visible').count(),2);
                const selected = group.locator('[data-selected=true]');
                assert.equal(await selected.locator('.recipe-preview-amount').innerText(), '2 cups');
                assert.match(await selected.locator('.recipe-task-text').innerText(), /fish broth/);
                await shot('expanded-broth');
                await undoButton.click();
                await group.waitFor({state:'detached'});
                await choiceRow.waitFor();
                assert.equal(await warning.count(),0);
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
        await choices.waitFor({state:'hidden'});
        if (!await group.locator('details[open]').count()) await group.locator('summary').click();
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
                await clean();
            } else if (scenario === 'split') {
                await button(panel,'Suggest alternatives with AI').click();
                await button(panel,'Add as another choice').click();
                await choices.waitFor();
                assert.equal(await choices.locator('.bundle-item').count(),3);
                await button(choices,'Cancel').click();
                await choiceRow.waitFor();
                assert.equal(await group.count(),0);
                await open();
                await panel.locator('[name=ingredient]').fill('1 tablespoon citric acid or 1 teaspoon lemon juice');
                await button(panel,'Use lemon juice only').waitFor();
                await button(panel,'Split into ingredient choices').click();
                await choices.locator('[data-assessment=conflict]').waitFor();
                assert.equal(await choices.locator('[data-choice-default]').last().isChecked(),true);
                assert.equal(await choices.locator('[data-choice-field=unit]').last().inputValue(),'teaspoon');
                await button(choices,'Cancel').click();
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
                await clean();
                const toast = page.locator('#recipeQuantityUpdateOverlay.is-history.visible');
                const expanded = group.locator('details[open]');
                await expanded.waitFor();
                assert.equal(await expanded.locator('.recipe-preview-choice-option:visible').count(),2);
                assert.equal(await expanded.locator('summary:focus').count(),1);
                assert.match(await expanded.locator('[data-selected=true]').innerText(),/water/);
                assert.equal(await toast.count(),1);
                assert.match(await toast.innerText(),/Created 2 ingredient choices\. water selected as default\./i);
                assert(await group.evaluate(el => el.getBoundingClientRect().top >=
                    document.querySelector('.recipe-preview-heading').getBoundingClientRect().bottom - 1));
                assert(await group.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
                await shot('expanded-mobile');
                await button(toast,'Undo').click();
                await choiceRow.waitFor();
                assert.equal(await warning.count(),0);
                assert.equal(await group.count(),0);
                await page.setViewportSize({width:1440,height:900});
                await redoButton.click();
                await expanded.waitFor();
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
            await page.locator('#recipesPage .rl-card [data-review]').click();
            await bar.waitFor();
            await openQuick();
            await page.locator('[data-ingredient-view=detailed]').click();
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
        await shot('desktop');
        assert.equal(await page.locator('li[data-quick-kind=ingredient]:visible').count(),3);
        await editFromAssessment(conflict);
        await button(panel,'Suggest alternatives with AI').click();
        await button(panel,'Use lemon juice').waitFor();
        assert.equal(await button(panel,'Use sodium nitrate').count(),0);
        await shot('dialog');
        await button(panel,'Use lemon juice').click();
        await button(panel,'Cancel').click();
        assert.equal(await page.locator('[data-food-status=conflict]').count(),1);
        await page.setViewportSize({width:390,height:844});
        await editFromAssessment(warning);
        await button(panel,'Use water only').waitFor();
        await shot('mobile');
        await button(panel,'Use water only').click();
        assert.equal(await panel.locator('[name=quantity]').inputValue(),'2');
        await button(panel,'Done').click();
        await warning.waitFor({state:'detached'});
        await clean();
        await shot('resolved');
        assert.equal(await page.locator('li[data-quick-kind=ingredient]:visible').count(),3);
        await page.setViewportSize({width:1440,height:900});
        const head = page.locator('.recipe-preview-heading');
        await undoButton.click();
        await warning.waitFor();
        await redoButton.click();
        await warning.waitFor({state:'detached'});
        await editFromAssessment(conflict);
        const field = panel.locator('[name=ingredient]');
        await field.fill('lemon juice');
        await panel.locator('[name=keepOriginal]').check();
        await button(panel, 'Done').click();
        await page.locator('.recipe-preview-choice-group').waitFor();
        await page.locator('.recipe-preview-choice-group summary').click();
        const selected = page.locator('.recipe-preview-choice-option[data-selected=true]');
        assert.match(await selected.innerText(), /citric acid/);
        assert.match(await page.locator('.recipe-preview-choice-option[data-selected=false]').innerText(), /lemon juice/);
        await undoButton.click();
        await page.locator('.recipe-preview-choice-group').waitFor({state:'detached'});
        await editFromAssessment(conflict);
        await field.fill('lemon juice');
        page.once('dialog', d => d.accept());
        const req = page.waitForRequest(r => r.url().endsWith('/api/recipe_preview/shopping-list'));
        await button(panel, 'Use for shopping list only').click();
        const payload = (await req).postDataJSON();
        assert.equal(payload.recipe.ingredients[2].ingredient,'lemon juice');
        await panel.waitFor({state:'hidden'});
        assert.equal(await conflict.count(), 1);
        await editFromAssessment(conflict);
        await field.fill('lemon juice');
        await button(panel, 'Done').click();
        await conflict.waitFor({state:'detached'});
        assert.equal(await page.locator('[data-food-status=conflict]').count(),0);
        await button(head,'Save Changes').click();
        await button(page,'Save Without PDF').click();
        await head.locator('[data-preview-action="edit"]:visible').waitFor();
        await page.goto(base + '/#currentRecipeUrlLogCard');
        await page.locator('[data-quick="review"] [data-total="review"]').filter({hasText:/^0$/}).waitFor();
        const clear = page.locator('.rl-chips [data-action=reset]');
        if (await clear.isVisible()) await clear.click();
        await page.locator('#recipesPage .rl-card').first().waitFor();
        assert.equal(await page.locator('#recipesPage .rl-card [data-review]:visible').count(),0);
        console.log(JSON.stringify({errors}));
    } catch (err) {
        await shot('error-'+scenario);
        console.error(errors);
        throw err;
    } finally {
        await browser.close();
    }
})().catch(err => { console.error(err); process.exitCode = 1; });
