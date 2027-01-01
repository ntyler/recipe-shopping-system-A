const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require('node:assert/strict');
const base = process.argv[2];
const {retry,inlineWarnings,badges,...cookie} = JSON.parse(require('node:fs').readFileSync(0,'utf8'));
(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome'});
    const context = await browser.newContext({reducedMotion:'reduce',hasTouch:!!inlineWarnings});
    const page = await context.newPage();
    const errors = [];
    let views=0, ai=0, reads=0;
    const screenshot = async (name,tab=page)=>{
        if (process.env.RECIPE_SCREENSHOTS) await tab.screenshot({animations:'disabled',path:process.env.RECIPE_SCREENSHOTS+'/'+name+'.png'});
    };
    page.setDefaultTimeout(8000);
    page.on('response',r=>{if(r.status()>=400) errors.push(new URL(r.url()).pathname+' '+r.status());});
    page.on('pageerror', e=>errors.push(e.message));
    page.on('console', m=>{if(m.type()==='error') errors.push(m.text().slice(0,110));});
    await context.addCookies([{...cookie,url:base}]);
    const offline = route=>{
        const {origin,pathname} = new URL(route.request().url());
        if (origin!==base || pathname==='/static/js/firebase-auth.js')
            return route.fulfill({contentType:'text/javascript',body:''});
        // The settings shell also asks for favorite state for demo cards
        // absent from the temporary account's recipe catalog.
        if (pathname==='/api/recipe_favorite' && route.request().method()==='GET')
            return route.fulfill({json:{ok:true,favorite:false}});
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
    };
    await context.route('**/*',offline);
    const shield = page.locator('.food-review-toggle');
    const clean = async ()=>assert.equal(await page.locator('.food-review-bar,.recipe-preview-ingredients .ingredient-ai-review,.rule-matrix,.food-review-icon,.food-shopping-icon').count(),0);
    page.on('console',m=>{ if (m.type()==='warning') errors.push(m.text().slice(0,120)); });
    const modal = page.locator('dialog.fra[open]');
    const button = (root,n)=>root.getByRole('button',{name:n,exact:true});
    const detail = modal.locator('.fra-detail');
    const summary = detail.locator('h3 + .fra-ingredient-summary');
    const cremaText = 'Possible conflicts with your citric acid and gluten restrictions. Check the product label to verify.';
    async function checkInlineWarnings() {
        await shield.locator('.food-review-count').waitFor({timeout:25000});
        assert.equal(new URL(page.url()).pathname,'/recipe/edit');
        assert.match(await page.title(),/Papas a la Huanca/);
        assert.equal(await page.locator('vite-error-overlay,nextjs-portal').count(),0);
        await page.evaluate(()=>document.fonts.ready);
        const list = page.locator('.recipe-preview-ingredients');
        const heading = page.locator('.recipe-preview-heading');
        const crema = list.locator('li.recipe-task-row:has([aria-label="Mark crema as prepared"])');
        const warning = crema.locator('.fra-row-action');
        const checkbox = crema.locator('.recipe-task-check');
        const total = list.locator('.recipe-preview-total');
        const combined = total.locator(':scope > .fra-row-action');
        const close = async () => {
            await button(modal,'Close assessment').click();
            await modal.waitFor({state:'detached'});
        };
        const prepared = list.getByRole('checkbox',{name:'Mark potatoes as prepared'});
        await prepared.check();
        for (const quick of [false,true]) {
            if (quick) {
                await button(heading,'Quick Edit').click();
                await page.locator('.is-quick-editing .quick-ingredient-actions').waitFor();
            }
            for (const view of ['detailed','combined']) {
                const toggle = list.locator('[data-ingredient-view='+view+']');
                await toggle.click();
                await warning.waitFor();
                assert.equal(await warning.locator('.fra-warning-copy').innerText(),'Verify · wheat, citric acid');
                assert.equal(await crema.locator('.fra-symbol').count(),1);
                assert.equal(await list.locator('li.recipe-task-row').filter({hasText:/yellow onions/}).locator('.fra-row-action').count(),0);
                if (view==='combined') {
                    assert.deepEqual(await combined.locator('.fra-warning-copy > span').allTextContents(),
                        ['Conflict · wheat','Verify · citric acid, msg']);
                    assert.equal(await total.getAttribute('data-food-status'),'conflict');
                    assert.equal(await total.locator('.fra-symbol:visible').count(),1);
                    await combined.tap();
                    const sources = detail.getByRole('combobox',{name:'Ingredient source'});
                    assert.equal(await sources.evaluate(el=>el.selectedIndex),1);
                    assert.match(await summary.innerText(),/Confirmed conflict/);
                    await sources.selectOption({index:0});
                    assert.match(await summary.innerText(),/Possible conflicts/);
                    assert.doesNotMatch(await summary.innerText(),/Confirmed conflict/);
                    await close();
                    assert.equal(await total.locator('details[open]').count(),0);
                } else {
                    const broth = list.locator('li.recipe-task-row').filter({hasText:/chicken broth/});
                    assert.deepEqual(await broth.locator('.fra-warning-copy > span').allTextContents(),
                        ['Verify · wheat, citric acid','Conflict · wheat','Verify · citric acid, msg']);
                }
                const before = reads;
                for (const width of [320,375,390,430,768,1440]) {
                    await page.setViewportSize({width,height:width===320?640:width===1440?900:844});
                    for (const theme of ['light','dark']) {
                        await page.evaluate(value=>window.aiPantryTheme.setPreference(value),theme);
                        await page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
                        const fits = await list.locator('.fra-row-action.actionable:visible').evaluateAll(nodes=>nodes.every(n=>{
                            const row=n.closest('li'), rect=n.getBoundingClientRect(), box=row.getBoundingClientRect();
                            const control=row.querySelector(':scope > .fq-trigger,:scope > .quick-row-tools');
                            const other=control?.getBoundingClientRect();
                            return row.scrollWidth<=row.clientWidth+1 && n.scrollWidth<=n.clientWidth+1 &&
                                rect.left>=box.left && rect.right<=box.right+1 && rect.height>=24 &&
                                (!other || rect.right<=other.left+1 || rect.top>=other.bottom-1 || rect.bottom<=other.top+1);
                        }));
                        assert(fits,[quick,view,width,theme].join(' '));
                        if ([390,1440].includes(width) && process.env.RECIPE_SCREENSHOTS) {
                            await list.evaluate(n=>{n.scrollIntoView();document.querySelector('#appContent').scrollBy(0,-130);});
                            await screenshot([quick?'quick':'preview',view,width,theme].join('-'));
                        }
                    }
                }
                await warning.evaluate(n=>n.scrollIntoView({block:'center'}));
                const offset = () => page.locator('#appContent').evaluate(el=>el.scrollTop);
                const position = await offset();
                await warning.press(quick?'Space':'Enter');
                assert.equal(await detail.locator('h3').innerText(),'Crema');
                assert.equal(await detail.locator('select').count(),0);
                await close();
                assert(await warning.evaluate(n=>document.activeElement===n));
                assert.equal(await offset(),position);
                assert.equal(await toggle.getAttribute('aria-pressed'),'true');
                assert(!await checkbox.isChecked());
                assert(await prepared.isChecked());
                assert.equal(await page.locator('dialog.quick-ingredient[open]').count(),0);
                assert.equal(reads,before);
            }
        }
        assert.equal(ai,0);
        await button(heading,'Cancel').click();
        await page.locator('.is-quick-editing').waitFor({state:'detached'});
        await crema.locator('.fq-trigger').click();
        await button(page.locator('.fq-dialog[open]'),'Close').click();
        assert(!await checkbox.isChecked());
        assert(await prepared.isChecked());
        await page.reload();
        await warning.waitFor();
        assert.match(await warning.innerText(),/Verify · wheat, citric acid/);
        assert(!await checkbox.isChecked());
        assert(await prepared.isChecked());
    }
    async function checkIngredientSummary() {
        const before = reads;
        await shield.click();
        await modal.locator('.fra-overview-row').nth(1).click();
        assert.equal(await detail.locator('h3').innerText(),'Crema');
        assert.equal(await summary.locator('span').last().textContent(),cremaText);
        assert.equal(await summary.locator('.fra-mark.amber [aria-hidden=true]').count(),1);
        assert.equal(await detail.locator('.fra-ingredient-summary + .fra-muted').innerText(),'2 cups · 17 of 17 checks completed');
        assert.deepEqual(await detail.locator('.fra-metrics strong').allTextContents(),['0','2','14','1']);
        await page.evaluate(()=>document.fonts.ready);
        for (const [width,height] of [[320,640],[375,812],[390,844],[430,932],[768,1024],[1024,768],[1440,900],[1920,1080]]) {
            await page.setViewportSize({width,height});
            for (const theme of ['light','dark']) {
                await page.evaluate(mode=>window.aiPantryTheme.setPreference(mode),theme);
                assert(await detail.evaluate(el=>{
                    const p=el.querySelector('.fra-ingredient-summary');
                    return [el,p,el.closest('dialog')].every(n=>n.scrollWidth<=n.clientWidth+1) &&
                        p.getBoundingClientRect().top >= p.previousElementSibling.getBoundingClientRect().bottom &&
                        p.getBoundingClientRect().bottom <= p.nextElementSibling.getBoundingClientRect().top;
                }),theme+' '+width);
                if ([390,1440].includes(width)) await screenshot('crema-'+width+'-'+theme);
            }
        }
        await page.keyboard.press('Escape');
        await modal.locator('.fra-overview-row').first().click();
        assert.match(await summary.innerText(),/Unable to verify.*organic/);
        assert.doesNotMatch(await summary.innerText(),/citric acid|gluten/);
        await button(modal,'Close assessment').click();
        assert.equal(reads,before);
        assert.equal(ai,0);
    }
    const matrix = button(modal,'Comparison Matrix');
    const path = '/recipe/edit?viewer_user_id=user-a&url='+encodeURIComponent('https://example.com/dish0')+'#recipe-preview';
    async function checkAssessmentEntry(fromEditor=false) {
        const trigger = button(page,'AI Tools');
        const menu = page.locator('#recipeEditAiToolsMenu');
        const entry = menu.getByRole('menuitem',{name:'Food Rule Assessment',exact:true});
        const about = button(menu,'About Food Rule Assessment');
        const help = page.locator('#recipeAiToolHelp');
        const before = reads;
        const fits = el=>{
            const r = el.getBoundingClientRect();
            return r.left>=0 && r.top>=0 && r.right<=document.documentElement.clientWidth && r.bottom<=innerHeight &&
                el.scrollWidth<=el.clientWidth+1 && el.scrollHeight<=el.clientHeight+1;
        };
        for (const [width,height] of [[1920,1080],[1440,900],[1366,768],[390,844],[320,844]]) {
            await page.setViewportSize({width,height});
            for (const mode of ['dark','light']) {
                await page.evaluate(mode=>window.aiPantryTheme.setPreference(mode),mode);
                await page.evaluate(()=>document.fonts.ready);
                await trigger.click();
                await menu.waitFor();
                assert.equal(await entry.count(),1);
                assert.equal(await menu.getByRole('separator').count(),2);
                assert(await menu.evaluate(fits),'Menu bounds '+width);
                const label = await entry.locator('span:not([aria-hidden])').boundingBox();
                const sub = await entry.locator('small').boundingBox();
                const info = await about.boundingBox();
                assert(Math.abs(label.x-sub.x)<1 && sub.y>=label.y+label.height && sub.x+sub.width<=info.x);
                assert(Math.abs(info.y+info.height/2-(label.y+sub.y+sub.height)/2)<2);
                await page.keyboard.press('End');
                await page.keyboard.press('ArrowUp');
                await page.keyboard.press('ArrowUp');
                assert(await entry.evaluate(el=>document.activeElement===el));
                assert.match(await menu.locator('#recipeAiHelpHint').textContent(),/Check ingredients against your rules/);
                if (width===1440 || width===390 || width===320) {
                    const name = (fromEditor?'editor-tools-':'tools-')+width+'-'+mode;
                    await screenshot(name);
                    if (!fromEditor && width===1440 && process.env.RECIPE_SCREENSHOTS)
                        await menu.screenshot({path:process.env.RECIPE_SCREENSHOTS+'/menu-'+mode+'.png'});
                }
                if (width===1440 && mode==='dark') {
                    await about.hover();
                    await help.waitFor();
                    assert.equal(await help.getAttribute('role'),'tooltip');
                    await screenshot(fromEditor?'editor-tools-hover':'tools-hover');
                }
                await about.click();
                assert.equal(await help.getAttribute('role'),'dialog');
                assert.equal(await help.locator('strong').first().innerText(),'Food Rule Assessment');
                assert.match(await help.innerText(),/Review ingredients against your active dietary rules/);
                assert.match(await help.innerText(),/Opening this tool does not use your AI allowance/);
                assert.match(await help.innerText(),/requires confirmation/);
                assert(await help.evaluate(fits),'Help bounds '+width);
                assert.equal(await modal.count(),0);
                if (!fromEditor && (width===390 || width===320)) await screenshot('tools-help-'+width+'-'+mode);
                await page.keyboard.press('Escape');
                assert(await help.isHidden() && await menu.isVisible());
                await page.keyboard.press('Escape');
                assert(await menu.isHidden() && await trigger.evaluate(el=>document.activeElement===el));
            }
        }
        assert.equal(reads,before);
        await page.setViewportSize({width:1440,height:900});
        await page.evaluate(()=>window.aiPantryTheme.setPreference('dark'));
        await trigger.click();
        if (fromEditor) await entry.press('Enter');
        else await entry.locator('small').click();
        await modal.waitFor();
        assert(await menu.isHidden());
        assert.match(await modal.locator('.fra-info').innerText(),/170 of 170/);
        assert.equal(await modal.locator('.fra-nav button').count(),3);
        await screenshot(fromEditor?'editor-tools-assessment':'tools-assessment');
        await button(modal,'Close assessment').click();
        if (!fromEditor) assert.equal(reads,before);
        assert.equal(ai,0);
    }
    async function checkActionHelp() {
        const tips = modal.locator('[role=tooltip]:visible');
        const options = modal.locator('.fra-more-actions > summary');
        const startReads = reads;
        const actions = [
            ['↻ Recheck','No AI usage',/all active rules/],
            ['Analyze with AI','Uses your AI allowance as needed',/missing or outdated/],
            ['Reassess all with AI','Uses your AI allowance',/all eligible rule checks/],
            ['Refresh ingredient composition','Uses your AI allowance',/additives and allergens/],
        ];
        await page.setViewportSize({width:1440,height:900});
        await page.evaluate(()=>window.aiPantryTheme.setPreference('dark'));
        for (const [i,[label,usage,description]] of actions.entries()) {
            if (i===2) await options.click();
            const action = button(modal,label);
            await action.hover();
            assert.equal(await tips.count(),0);
            await tips.waitFor();
            assert.equal(await action.getAttribute('aria-describedby'),await tips.getAttribute('id'));
            assert.equal(await tips.locator('.fra-usage').innerText(),usage);
            assert.match(await tips.innerText(),description);
            if (i===1 || i===2) await screenshot(i===1?'14-analyze-help':'15-reassess-help');
            if (i===0) {
                await tips.hover();
                await page.mouse.move(0,0);
                await tips.waitFor({state:'hidden'});
            } else await page.keyboard.press('Escape');
            assert.equal(await tips.count(),0);
            assert(await modal.isVisible());
            assert.equal(await modal.locator('.fra-menu').isVisible(),i>=2);
        }
        await page.mouse.move(0,0);
        await page.keyboard.press('Escape');
        await options.focus();
        await page.keyboard.press('Shift+Tab');
        await tips.waitFor();
        assert.match(await tips.innerText(),/missing or outdated/);
        await page.keyboard.press('Tab');
        assert.equal(await tips.count(),0);
        assert.equal(reads,startReads);
        assert.equal(ai,0);

        // Tapping help must never run its adjacent action or dismiss the menu.
        const phone = await browser.newContext({hasTouch:true,viewport:{width:390,height:844},reducedMotion:'reduce'});
        await phone.route('**/*',offline);
        await phone.addCookies([{...cookie,url:base}]);
        const tab = await phone.newPage();
        tab.on('pageerror',error=>errors.push(error.message));
        await tab.goto(base+path);
        await tab.locator('.food-review-toggle').waitFor();
        await button(tab,'AI Tools').tap();
        await button(tab,'About Food Rule Assessment').tap();
        const help = tab.locator('#recipeAiToolHelp');
        await button(help,'Close help').tap();
        assert.equal(ai,0);
        await tab.getByRole('menuitem',{name:'Food Rule Assessment',exact:true}).tap();
        const dialog = tab.locator('dialog.fra[open]');
        const touchTip = dialog.locator('[role=tooltip]:visible');
        await dialog.waitFor();
        const before = reads;
        for (const [width,mode] of [[390,'light'],[320,'dark']]) {
            await tab.setViewportSize({width,height:844});
            await tab.evaluate(mode=>window.aiPantryTheme.setPreference(mode),mode);
            const toolbar = dialog.locator('.fra-actions');
            const primary = await toolbar.locator('.fra-recheck').boundingBox();
            const more = await toolbar.locator('.fra-more-actions > summary').boundingBox();
            // The optional scanner adds a fourth action. Keep the last two
            // controls together when the toolbar wraps on a phone.
            const analyze = await toolbar.locator('.fra-analyze').boundingBox();
            const hasScanner = await toolbar.locator('.pkg-launch').isVisible();
            assert(Math.abs(analyze.y-more.y)<2 && more.y-primary.y <= (hasScanner ? primary.height+8 : 2),
                'Assessment actions should fit in the mobile toolbar');
            for (const [i,[label,usage]] of actions.entries()) {
                if (i===2) await dialog.locator('.fra-more-actions > summary').tap();
                const info = button(dialog,'About '+label.replace(/^↻ /,''));
                await info.tap();
                await touchTip.waitFor();
                assert.equal(await info.getAttribute('aria-expanded'),'true');
                assert.equal(await touchTip.locator('.fra-usage').innerText(),usage);
                const r = await touchTip.boundingBox();
                assert(r.x>=0 && r.x+r.width<=width && r.y>=0 && r.y+r.height<=844);
                assert(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
                if (width===390 && i===3) await screenshot('16-composition-help',tab);
                if (width===320 && i===0) await screenshot('17-recheck-help',tab);
                await info.tap();
                assert.equal(await touchTip.count(),0);
                assert.equal(await info.getAttribute('aria-expanded'),'false');
            }
            await dialog.locator('.fra-more-actions > summary').tap();
        }
        assert.equal(reads,before);
        assert.equal(ai,0);
        await phone.close();
        await page.evaluate(()=>window.aiPantryTheme.setPreference('light'));
        await page.setViewportSize({width:1920,height:1080});
    }
    try {
        await page.setViewportSize({width:1920,height:1080});
        const assets = new Map();
        if (inlineWarnings) page.on('response',r=>{
            const path = new URL(r.url()).pathname;
            if (/\/(recipe-preview-review\.js|food-rule-workspace\.js|recipe-preview-edit\.js|recipe-preview\.bundle\.css)$/.test(path))
                assets.set(r.url(),r.headers()['cache-control']);
        });
        await page.goto(base+path);
        if (badges) {
            const badge = modal.locator('.fra-inferred');
            const openReview = async () => {
                await shield.locator('.food-review-count').waitFor({timeout:25000});
                await shield.click();
                await modal.waitFor();
                assert.equal(await modal.locator('.fra-overview-row').count(),10);
            };
            await openReview();
            assert.ok(await badge.isHidden());
            await button(modal,'Close assessment').click();
            await page.locator('.app-sidebar [data-person=active-rules]').click();
            const frame = page.frameLocator('.pp-dialog iframe');
            const picker = frame.locator('#frColumnPicker');
            const hide = picker.getByRole('checkbox',{name:'Hide AI-Inferred Recipe badges'});
            await frame.locator('[data-fr=columns]').click();
            await picker.locator('input[value=activation]').waitFor();
            assert.equal(await hide.count(),0);
            await screenshot('food-rules-badges');
            assert.equal(await page.evaluate(() => setRecipeBadgesHidden(false)),true);
            await picker.locator('input[value=activation]').uncheck();
            await picker.locator('[data-fr=show-all]').click();
            await frame.locator('[data-fr=columns]').click();
            assert.equal(await hide.count(),0);
            await page.reload();
            await openReview();
            await badge.waitFor();
            assert.equal(await badge.innerText(),'AI-inferred');
            await screenshot('food-rules-assessment');
            process.stdout.write(JSON.stringify({errors}));
            return;
        }
        if (inlineWarnings) {
            await checkInlineWarnings();
            assert.equal(assets.size,4);
            for (const [url,cache] of assets) assert.match(cache,/immutable/,url);
            process.stdout.write(JSON.stringify({errors}));
            return;
        }
        if (retry) {
            await shield.waitFor({timeout:25000});
            await shield.click();
            await modal.waitFor();
            await checkActionHelp();
            await modal.locator('.fra-more-actions > summary').click();
            await screenshot('12-advanced');
            await page.setViewportSize({width:390,height:844});
            const mobileMenu = await modal.locator('.fra-menu').boundingBox();
            assert(mobileMenu.x>=0 && mobileMenu.x+mobileMenu.width<=390 && mobileMenu.y+mobileMenu.height<=844);
            await screenshot('13-mobile-options');
            await page.setViewportSize({width:1920,height:1080});
            // Closing the workspace during a usage estimate revokes the
            // pending prompt, even if the same workspace is reopened.
            let release, started, prompted=false;
            const held = new Promise(resolve=>{release=resolve;});
            const arrived = new Promise(resolve=>{started=resolve;});
            await page.route('**/api/food_rules/assessments',async route=>{
                assert.equal(route.request().postDataJSON().action,'preflight');
                const response = await route.fetch();
                started();
                await held;
                await route.fulfill({response});
            },{times:1});
            const dismiss = d=>{prompted=true;return d.dismiss();};
            page.on('dialog',dismiss);
            await button(modal,'Reassess all with AI').click();
            await arrived;
            await button(modal,'Close assessment').click();
            await shield.click();
            release();
            await modal.locator('.ingredient-ai-progress[aria-busy=false]').waitFor({state:'attached'});
            page.off('dialog',dismiss);
            assert.equal(prompted,false);
            assert.equal(ai,0);
            await modal.locator('.fra-more-actions > summary').click();
            page.once('dialog',d=>d.accept());
            await button(modal,'Reassess all with AI').click();
            await page.locator('.food-review-toggle[aria-label*="8 of 9"]').waitFor({timeout:20000});
            await modal.locator('.fra-notice').waitFor();
            assert.match(await modal.locator('.fra-info').innerText(),/8 of 9/);
            assert.match(await modal.locator('.fra-notice').innerText(),/disallowed slash/);
            let confirmed=0;
            page.once('dialog',async d=>{
                if (!d.message().includes('1 selected for AI')) return d.dismiss();
                confirmed++;
                await d.accept();
            });
            await button(modal,'Retry incomplete checks').click();
            await modal.locator('.fra-info').filter({hasText:'9 of 9'}).waitFor({timeout:16000});
            await page.locator('.food-review-toggle[aria-label*="9 of 9"]').waitFor();
            await modal.locator('.fra-overview-row').first().click();
            assert.match(await summary.innerText(),/Possible conflict.*citric acid/);
            assert.doesNotMatch(await summary.innerText(),/pending|incomplete|could not be completed/);
            assert.equal(ai,4);
            process.stdout.write(JSON.stringify({errors,confirmed}));
            return;
        }
        assert.equal(new URL(page.url()).pathname,'/recipe/edit');
        await shield.locator('.food-review-count').waitFor({timeout:25000});
        assert.match(await page.title(),/Recipe Preview|Papas a la Huanca/);
        await clean();
        assert.equal(await page.locator('vite-error-overlay,nextjs-portal').count(),0);
        await checkIngredientSummary();
        await checkAssessmentEntry();
        await button(page.locator('.recipe-preview-heading'),'Back to Editor').click();
        await page.locator('#recipeEditForm #recipeEditAiToolsButton').waitFor();
        await checkAssessmentEntry(true);
        const badge=Number(await shield.locator('.food-review-count').innerText());
        assert(badge>0 && badge<10);
        assert.equal(await page.locator('.fra-row-action.actionable').count(),badge);
        assert.equal(await page.locator('.recipe-preview-ingredients .fra-row-action').count(),badge);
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
                assert(await summary.isVisible());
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
        assert(await modal.getByText('Ask about this ingredient').count());
        assert(await modal.locator('.fra-composition').count());
        await button(modal,'Close assessment').click();
        for (const mode of ['detailed','combined']) {
            await page.locator('[data-ingredient-view="'+mode+'"]').click();
            assert.equal(await page.locator('.fra-row-action').count(),badge);
            assert.equal(await page.locator('.fra-row-action .green').count(),0);
        }
        await shield.click();
        await modal.getByText('↻  Recheck').click();
        await modal.locator('.fra-overview-row').first().waitFor();
        await modal.locator('.fra-overview-row').nth(1).click();
        assert.equal(await summary.locator('span').last().textContent(),cremaText);
        await button(modal,'Close assessment').click();
        await page.locator('#recipeEditAiToolsButton').click();
        await page.locator('#recipeEditAiToolsMenu').getByRole('menuitem',{name:'Food Rule Assessment',exact:true}).click();
        await modal.waitFor();
        await modal.locator('.fra-more-actions > summary').click();
        await screenshot('08-actions');
        assert.match(await modal.locator('.fra-menu').innerText(),/eligible rule checks/);
        await page.keyboard.press('Escape');
        await page.keyboard.press('Escape');
        await button(page.locator('.recipe-preview-heading'),'Quick Edit').click();
        await page.locator('.is-quick-editing .fra-row-action').first().waitFor();
        await clean();
        await page.locator('[data-ingredient-view="detailed"]').click();
        await page.locator('.fra-row-action.actionable').first().evaluate(n=>n.scrollIntoView({block:'center'}));
        await page.setViewportSize({width:1920,height:1080});
        await page.locator('.recipe-preview-ingredients h2').first().evaluate(n=>n.scrollIntoView({block:'start'}));
        await page.evaluate(()=>document.querySelector('#appContent').scrollBy(0,-130));
        await page.mouse.move(0,0);
        await screenshot('09-quick-edit');
        if (process.env.RECIPE_SCREENSHOTS) await page.locator('.recipe-preview-ingredients').screenshot({path:process.env.RECIPE_SCREENSHOTS+'/10-ingredients.png'});
        await button(page.locator('.recipe-preview-heading'),'Cancel').click();
        await page.locator('.is-quick-editing').waitFor({state:'detached'});
        await shield.waitFor();
        await clean();
        // Simulate two changes to shopping scope while the first response is
        // still in flight. Use only the temporary server's synthetic recipe.
        let resolveFirst, started, sequence=0;
        const first = new Promise(resolve=>{started=resolve;});
        const release = new Promise(resolve=>{resolveFirst=resolve;});
        const longName = 'Ingredient-'+ 'a'.repeat(120);
        const customRule = '<em data-rule>Custom & personal</em> '+ 'b'.repeat(160);
        await page.route('**/api/recipe_preview',async route=>{
            const i = ++sequence;
            const response = await route.fetch();
            const data = await response.json();
            const review = data.food_review;
            review.scope=review.assessment.matrix.scope='Temporary selection '+i;
            if (i===1) {started(); await release;}
            if (i===2) {
                const m = review.assessment.matrix;
                m.rows[1].checks.find(c=>c.potential?.includes('wheat')).potential=['barley'];
                m.summary.states = {completed:167,retry_required:3};
                for (const row of m.rows.slice(0,3)) row.checks[0].processing='retry_required';
                m.rows[4].ingredient = longName;
                m.rows[4].checks.find(c=>c.status==='preference_unverified').label=customRule;
            }
            await route.fulfill({response,json:data});
        });
        const change = ()=>page.evaluate(()=>window.dispatchEvent(new Event('pantry-food-rules')));
        await shield.click();
        await change();
        assert.equal(await modal.count(),0);
        assert.equal(await page.locator('.fra-row-action').count(),0);
        await first;
        await shield.click();
        assert.equal(await modal.count(),0);
        await change();
        await page.locator('.food-review-toggle[aria-label*="Temporary selection 2"]').waitFor();
        resolveFirst();
        await modal.waitFor();
        const currentWarning = page.locator('.recipe-preview-ingredients .fra-warning-copy').first();
        assert.match(await currentWarning.innerText(),/Verify · barley, citric acid/);
        assert.match(await modal.locator('.fra-info').innerText(),/167 of 170/);
        assert.match(await modal.locator('.fra-notice').innerText(),/3 checks require retry/);
        assert.equal(await shield.locator('.food-review-count').textContent(),String(badge));
        await modal.locator('.fra-overview-row').nth(1).click();
        assert.match(await summary.innerText(),/Possible conflicts.*citric acid and gluten.*could not be completed/);
        await page.keyboard.press('Escape');
        await modal.locator('.fra-overview-row').nth(4).click();
        assert.equal(await detail.locator('h3').innerText(),longName);
        assert((await summary.textContent()).includes(customRule));
        assert.equal(await detail.locator('[data-rule]').count(),0);
        await page.setViewportSize({width:320,height:640});
        assert(await detail.evaluate(n=>n.scrollWidth<=n.clientWidth+1 && n.scrollHeight>n.clientHeight));
        await detail.locator('details').last().scrollIntoViewIfNeeded();
        assert(await detail.evaluate(n=>n.scrollTop>0));
        await page.setViewportSize({width:1920,height:1080});
        await page.keyboard.press('Escape');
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
        await clean();
        await page.goto(base+'/?assessment_settings=1#rulesCard');
        const settings=page.locator('[data-ingredient-ai-settings] .fra-settings');
        await settings.waitFor();
        await settings.locator('details summary').click();
        await settings.evaluate(n=>n.scrollIntoView({block:'center'}));
        await screenshot('11-settings');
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
