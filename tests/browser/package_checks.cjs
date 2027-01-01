const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const base = process.argv[2];
const {cookie,files,large,previous,retrySetup,unclear} = JSON.parse(fs.readFileSync(0,'utf8'));
(async()=>{
    const browser=await chromium.launch({channel:'chrome'});
    const page=await browser.newPage({viewport:{width:1366,height:768},reducedMotion:'reduce'});
    const errors=[];
    const output=process.env.RECIPE_SCREENSHOTS;
    page.setDefaultTimeout(14000);
    await page.context().addCookies([{...cookie,url:base}]);
    await page.route('**/*',r=>{
        const url=new URL(r.request().url());
        if (url.origin!==base || url.pathname.endsWith('/firebase-auth.js'))
            return r.fulfill({contentType:'text/javascript',body:''});
        if (url.pathname==='/api/device-status') return r.fulfill({json:{ok:true}});
        return r.continue();
    });
    page.on('pageerror',error=>errors.push(error.stack));
    page.on('console',msg=>{if(msg.type()==='error')errors.push(msg.text());});
    const assessment=page.locator('dialog.fra[open]');
    const scan=page.locator('dialog.pkg-dialog[open]');
    const btn=(root,name)=>root.getByRole('button',{name,exact:true});
    const ready=async()=>{await page.locator('.pkg-dialog[aria-busy=false]').waitFor();};
    const shot=async name=>{
        if(output)await page.screenshot({path:path.join(output,name+'.png'),animations:'disabled'});
    };
    async function verify(name) {
        for(const [width,height] of [[1920,1080],[1366,768],[768,1024],[390,844],[320,568]]){
            await page.setViewportSize({width,height});
            await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))));
            await shot(name+'-'+width);
            const bad=await page.evaluate(()=>[...document.querySelectorAll('dialog[open],.pkg-steps,.pkg-dialog footer,.pkg-body,.pkg-tile,.pkg-product,.pkg-result,.pkg-row,.fra-actions,.fra-main')]
                .filter(n=>n.clientWidth && n.scrollWidth>n.clientWidth+2).map(n=>[n.className,n.clientWidth,n.scrollWidth]));
            assert.deepEqual(bad,[],name+' '+width+' '+JSON.stringify(bad));
        }
        await page.setViewportSize({width:1366,height:768});
    }
    async function applyAndReturn(outcome, capture=false) {
        const verdict=scan.locator('.pkg-verdict');
        assert.equal(await verdict.getAttribute('data-outcome'),outcome);
        assert(await btn(scan,'Apply & recheck').isDisabled());
        await scan.getByLabel(/I checked/).check();
        await btn(scan,'Apply & recheck').click();
        await ready();
        assert.equal(await scan.locator('h2').textContent(),'Applied to assessment');
        assert.equal(await verdict.getAttribute('data-outcome'),outcome);
        assert.equal(await scan.locator('.pkg-body').evaluate(n=>n.scrollTop),0);
        assert.equal(await btn(scan,'Apply & recheck').count(),0);
        if (capture) await verify('applied');
        await btn(scan,'Back to assessment').click();
        await scan.waitFor({state:'hidden'});
        await btn(assessment,'View results for Chicken broth').first().waitFor();
    }
    try {
        await page.goto(base+'/recipe/edit?viewer_user_id=user-a&url='+encodeURIComponent('https://example.com/dish0')+'#recipe-preview');
        await page.evaluate(()=>window.aiPantryTheme.setPreference('dark'));
        const preview=page.locator('#recipePreviewPage');
        await btn(preview,'Bulk scan').waitFor();
        if (unclear) {
            await btn(preview,'Bulk scan').click();
            async function review() {
                await ready();
                const chooser=page.waitForEvent('filechooser');
                await btn(scan,'Upload photos').click();
                await (await chooser).setFiles(files.map((file,i)=>({name:'panel'+i+'.png',mimeType:'image/png',buffer:Buffer.from(file,'base64')})));
                await scan.getByLabel(/Send these/).check();
                await btn(scan,'Read with AI').click();
                await ready();
                await btn(scan,'Check against rules').click();
                await ready();
            }
            await review();
            const uncertain=scan.getByRole('link',{name:/Review photo 4/});
            await uncertain.waitFor();
            const href=await uncertain.getAttribute('href');
            await shot('incomplete');
            await applyAndReturn('review');
            await assessment.locator('.fra-close').click();
            await page.locator('#notificationBell').click();
            await shot('photo-four-alert');
            await page.locator('#notificationPopover .notice-open').filter({hasText:'Photo 4 unclear'}).click();
            await ready();
            assert.equal(await uncertain.getAttribute('href'),href);
            await btn(scan,'Back to assessment').click();
            await btn(assessment,'Check product for Chicken broth').click();
            await review();
            assert.match(await scan.locator('.pkg-guidance').innerText(),/Another scan .* incomplete/);
            assert.equal(await scan.locator('.pkg-result .no_evident_conflict').count(),0);
            assert.match(await scan.locator('.pkg-result').innerText(),/Needs more information.*Label · No evident conflict/s);
            await shot('combined');
            await applyAndReturn('review');
            await btn(assessment,'View results for Chicken broth').click();
            await ready();
            const cards=scan.locator('.pkg-report');
            assert.equal(await cards.count(),2);
            const incomplete=cards.filter({hasText:'Review photo 4'});
            await incomplete.locator(':scope > summary').click();
            assert.equal(await uncertain.getAttribute('href'),href);
            await incomplete.getByText('Photos & scan options').click();
            await btn(incomplete,'Remove from assessment').click();
            await scan.waitFor({state:'hidden'});
            await btn(assessment,'View results for Chicken broth').click();
            await ready();
            assert.equal(await cards.count(),1);
            assert.equal(await scan.locator('.pkg-verdict').getAttribute('data-outcome'),'clear');
            await shot('clear');
            assert.deepEqual(errors,[]);
            console.log(JSON.stringify({errors}));
            return;
        }
        if (large || previous || retrySetup) {
            const summary = assessment.locator('.fra-ingredient-summary');
            if (large) {
                await page.locator('.food-review-toggle').first().click();
                await assessment.locator('.fra-overview-row').first().click();
                assert.doesNotMatch(await summary.innerText(),/Confirmed conflict.*wheat/);
                await btn(assessment,'Close assessment').click();
            }
            if (retrySetup) {
                let first=true;
                await page.route('**/api/food_rules/questions',route=>{
                    const req=route.request();
                    if (first && req.headers()['content-type']?.includes('application/json') &&
                        req.postDataJSON().action==='package_list') {
                        first=false;
                        return route.fulfill({status:503,json:{error:'Temporary service failure'}});
                    }
                    return route.fallback();
                });
            }
            const submissions=[];
            if (previous) page.on('request',req=>{
                if (req.url().endsWith('/api/food_rules/questions') && req.headers()['content-type']?.includes('application/json')) {
                    const data=req.postDataJSON();
                    if (['package_review','package_apply'].includes(data.action)) submissions.push(data.products);
                }
            });
            await btn(preview,'Bulk scan').click();
            await ready();
            const chooser=page.waitForEvent('filechooser');
            await btn(scan,'Upload photos').click();
            await (await chooser).setFiles(files.map((file,i)=>({name:'panel'+i+'.png',mimeType:'image/png',buffer:Buffer.from(file,'base64')})));
            await scan.locator('.pkg-tile').nth(files.length-1).waitFor();
            if (retrySetup) {
                assert.match(await scan.getByRole('alert').innerText(),/Temporary service failure/);
                // Chrome logs the intentionally injected 503 as a console resource error.
                assert.match(errors.shift() || '',/^Failed to load resource: .*503 /);
                await scan.getByLabel(/Send these/).check();
                assert(await btn(scan,'Read with AI').isDisabled());
                await btn(scan,'Retry connection').click();
                await ready();
                assert.equal(await scan.locator('.pkg-tile').count(),files.length);
                assert.equal(await scan.getByRole('alert').count(),0);
            }
            if (large) {
                await shot('bulk-23');
                assert.match(await scan.innerText(),/23 photos/);
                assert.match(await scan.innerText(),/3 requests/);
            }
            const read=async()=>{
                await scan.getByLabel(/Send these/).check();
                await btn(scan,'Read with AI').click();
                await page.locator('.pkg-dialog[aria-busy=false]').waitFor({timeout:60000});
            };
            if (large) {
                await read();
                assert.match(await scan.locator('.pkg-message').innerText(),/Completed readings are kept/);
            }
            await read();
            assert.equal(await scan.locator('.pkg-product').count(),1,await scan.locator('.pkg-message').innerText());
            assert.equal(await scan.locator('.pkg-panels img').count(),files.length);
            await btn(scan,'Check against rules').click();
            await ready();
            assert.equal(await scan.locator('.pkg-result a').count(),files.length,await scan.locator('.pkg-message').innerText());
            await applyAndReturn('conflict');
            await assessment.locator('.pkg-count').first().waitFor();
            assert.equal(await assessment.locator('.pkg-count').count(),1);
            if (large) {
                await assessment.locator('.fra-overview-row').first().click();
                assert.match(await summary.innerText(),/Confirmed conflict.*wheat/);
            }
            if (previous) {
                assert.equal(submissions.length,2);
                for (const [product] of submissions)
                    assert(product.pages.every(p=>p.text && p.findings.length && !p.unchanged));
            }
            assert.deepEqual(errors,[]);
            console.log(JSON.stringify({errors}));
            return;
        }
        const scale=preview.locator('[data-preview-scale="2"]');
        await scale.click();
        await preview.locator('[data-preview-scale="2"][aria-pressed=true]').waitFor();
        await page.waitForFunction(()=>document.querySelector('#recipePreviewPage .recipe-preview-card')?.getAttribute('aria-busy')!=='true');
        const positions={};
        async function measure(mode) {
            for(const [width,height] of [[1920,1080],[1366,768],[768,1024],[390,844],[320,568]]) {
                await page.setViewportSize({width,height});
                await page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done()))));
                await shot('toolbar-'+mode+'-'+width);
                positions[width] ||= {};
                positions[width][mode]=await page.evaluate(()=>{
                    const res={};
                const controls=[];
                    for(const selector of ['.recipe-preview-actions','[data-preview-action=back]','.reading-edit-slot',
                        '[data-recipe-history]','#recipeEditAiToolsButton','[data-preview-action=options]',
                        '.recipe-pdf-control','[data-preview-action=print]','.recipe-preview-card']) {
                        const n=document.querySelector('#recipePreviewPage '+selector);
                        if (!n?.getClientRects().length) continue;
                    const box=n.getBoundingClientRect();
                    const {x,y,width}=box;
                    // Mobile only reserves space for a status message when one is present.
                    const status=document.querySelector('#recipePreviewStatus');
                    const messageHeight=selector==='.recipe-preview-card' && innerWidth<768 && status.offsetHeight
                        ? status.offsetHeight+parseFloat(getComputedStyle(status).marginBottom) : 0;
                    res[selector]=[x,y-messageHeight,width].map(Math.round);
                    if (box.left<0 || box.right>innerWidth+1) throw Error(selector+' outside viewport');
                    if (selector==='.recipe-preview-actions') continue;
                    for (const other of controls) {
                        if (box.left<other.right && box.right>other.left && box.top<other.bottom && box.bottom>other.top)
                            throw Error(selector+' overlaps another control at '+innerWidth);
                    }
                    controls.push(box);
                    }
                    return res;
                });
            }
            await page.setViewportSize({width:1366,height:768});
        }
        await measure('initial');
        await btn(preview,'Quick Edit').click();
        await preview.locator('.quick-banner').waitFor();
        assert.match(await preview.locator('.quick-banner').innerText(), /Viewing 2× .*Ingredient edits use original quantities/);
        await measure('editing');
        await btn(preview.locator('.recipe-preview-actions'),'Cancel').click();
        await preview.locator('.quick-banner').waitFor({state:'detached'});
        await measure('cancel');
        assert.equal(await scale.getAttribute('aria-pressed'),'true');
        if (output) fs.writeFileSync(path.join(output,'positions.json'),JSON.stringify(positions,null,2));
        for(const [width,states] of Object.entries(positions)) {
            // Save and Cancel share a wider slot, and the banner can wrap above the card.
            assert.deepEqual(states.editing['.recipe-preview-actions'],states.initial['.recipe-preview-actions'],'Toolbar at '+width);
            assert.deepEqual(states.editing['.reading-edit-slot'].slice(0,2),states.initial['.reading-edit-slot'].slice(0,2),'Edit at '+width);
            assert.deepEqual(Object.keys(states.editing),Object.keys(states.initial),'Controls at '+width);
            assert.deepEqual(states.cancel,states.initial,'Cancel at '+width);
        }
        await btn(preview,'Bulk scan').click();
        await ready();
        await page.keyboard.press('Escape');
        await scan.waitFor({state:'hidden'});
        await page.keyboard.press('Escape');
        await assessment.waitFor({state:'hidden'});
        await page.locator('.food-review-toggle').first().click();
        await btn(assessment,'Scan products').waitFor();
        await verify('assessment');
        await btn(assessment,'Check product for Chicken broth').click();
        await ready();
        await shot('individual');
        const file=(photo,i)=>({name:'panel'+i+'.png',mimeType:'image/png',buffer:Buffer.from(photo,'base64')});
        async function capture(index){
            const event=page.waitForEvent('filechooser');
            await btn(scan,'Take photo').click();
            const chooser=await event;
            assert.equal(await chooser.element().getAttribute('capture'),'environment');
            await chooser.setFiles(file(files[index],index));
            await ready();
        }
        await capture(0);
        await capture(3);
        assert.equal(await scan.locator('.pkg-tile').count(),2);
        await btn(scan,'Rotate').last().click();
        await btn(scan,'Remove').last().click();
        await btn(scan,'Review manually').click();
        await ready();
        assert(await scan.getByLabel('Recipe ingredient').inputValue());
        await scan.getByLabel('Product name').fill('Chicken broth');
        await scan.getByLabel('Reviewed label text').fill('Contains wheat');
        await btn(scan,'＋ Add finding').click();
        await scan.locator('.pkg-fact select').selectOption('contains');
        await scan.getByLabel('Term',{exact:true}).fill('wheat');
        await scan.getByLabel('Exact quote',{exact:true}).fill('Contains wheat');
        await btn(scan,'Check against rules').click();
        await ready();
        assert.equal(await scan.locator('.confirmed_conflict').count(),1);
        await shot('manual');

        await page.keyboard.press('Escape');
        await scan.waitFor({state:'hidden'});
        await page.waitForFunction(()=>document.activeElement?.getAttribute('aria-label')==='Check product for Chicken broth');
        assert.equal(await assessment.locator('.pkg-count').count(),0);
        await btn(assessment,'Scan products').click();
        await ready();
        assert(await btn(scan,'Read with AI').isDisabled());
        assert(await btn(scan,'Review manually').isEnabled());
        assert.equal(await scan.locator('[aria-current=step]').count(),1);
        const chooser=page.waitForEvent('filechooser');
        await btn(scan,'Upload photos').click();
        await (await chooser).setFiles(files.map((file,i)=>({name:'panel'+i+'.png',mimeType:'image/png',buffer:Buffer.from(file,'base64')})));
        await scan.locator('.pkg-tile').nth(9).waitFor();
        await verify('photos');
        assert(await btn(scan,'Read with AI').isDisabled());
        assert(!await scan.getByLabel(/Send these/).isChecked());
        await scan.getByLabel(/Send these/).check();
        assert(await btn(scan,'Read with AI').isEnabled());
        await btn(scan,'Read with AI').click();
        await ready();
        assert.equal(await scan.locator('.pkg-product').count(),3,await scan.locator('.pkg-message').innerText());
        assert.equal(await scan.locator('.pkg-tile').count(),10);
        assert.equal(await scan.locator('.pkg-tile').filter({hasText:'Duplicate'}).count(),1);
        await verify('grouping');
        await page.setViewportSize({width:320,height:568});
        await scan.locator('.pkg-product').first().evaluate(n=>n.scrollIntoView({block:'start'}));
        await shot('phone-match');
        await page.setViewportSize({width:1366,height:768});
        const panel=scan.getByLabel('Photo 4 belongs to');
        const prior=await panel.inputValue();
        await panel.selectOption('new');
        assert.equal(await scan.locator('.pkg-product').count(),4);
        await panel.selectOption(prior);
        assert.equal(await scan.locator('.pkg-product').count(),3);
        const originalPhotos=await scan.locator('.pkg-product').first().locator('details a').evaluateAll(nodes=>nodes.map(a=>a.href));
        const target=scan.getByLabel('Recipe ingredient').first();
        const current=await target.inputValue();
        assert(current);
        await target.selectOption({index:2});
        assert.notEqual(await target.inputValue(),current);
        await shot('wrong-match');
        await target.selectOption(current);
        await scan.locator('.pkg-product').first().evaluate(n=>n.scrollIntoView({block:'start'}));
        await shot('corrected');
        await btn(scan,'Check against rules').click();
        await ready();
        assert(await btn(scan,'Apply & recheck').isDisabled(),await scan.locator('.pkg-message').innerText());
        assert(await scan.locator('.confirmed_conflict').count()>0);
        const quotes=scan.locator('.pkg-result a');
        const links=await quotes.evaluateAll(nodes=>nodes.map(a=>a.href));
        assert.equal(links.length,3);
        const refs=await scan.locator('.pkg-product').first().getByRole('link').evaluateAll(nodes=>nodes.map(a=>a.href));
        assert.deepEqual(refs,links);
        assert.deepEqual(links,originalPhotos);
        for(const url of links){
            const result=await page.request.get(url);
            assert.equal(result.status(),200);
            assert.equal(result.headers()['content-type'],'image/jpeg');
        }
        await verify('evidence');
        await page.evaluate(()=>window.aiPantryTheme.setPreference('light'));
        await shot('light-review');
        await page.setViewportSize({width:390,height:844});
        await shot('phone-light-review');
        await quotes.first().scrollIntoViewIfNeeded();
        await shot('phone-quote');
        await applyAndReturn('conflict',true);
        await assessment.locator('.pkg-count').first().waitFor();
        await page.evaluate(()=>window.aiPantryTheme.setPreference('dark'));
        await verify('updated');
        await btn(assessment,'View results for Chicken broth').click();
        await ready();
        assert.equal(await scan.locator('.pkg-verdict').getAttribute('data-outcome'),'conflict');
        assert.equal(await scan.locator('.pkg-report').count(),1);
        assert.deepEqual(await scan.locator('.pkg-result a').evaluateAll(nodes=>nodes.map(a=>a.href)),originalPhotos);
        await verify('reopened');
        await page.keyboard.press('Escape');
        await scan.waitFor({state:'hidden'});
        await btn(assessment,'Scan products').click();
        await ready();
        await btn(scan,'View results').click();
        assert.equal(await scan.locator('.pkg-report').count(),3);
        await btn(scan,'Back to assessment').click();
        await btn(assessment,'Verification Details').click();
        await assessment.getByText('Reviewed products',{exact:true}).waitFor();
        await btn(assessment,'Comparison Matrix').click();
        await shot('matrix');
        await btn(assessment,'Overview').click();
        await assessment.locator('.fra-overview-row').first().click();
        await btn(assessment.locator('.fra-detail'),'Check product for Chicken broth').click();
        await ready();
        await scan.locator('.pkg-library').waitFor();
        await scan.locator('.pkg-library > summary').click();
        await scan.locator('.pkg-library > details > summary').first().click();
        await shot('history');
        await btn(scan,'Remove from assessment').first().click();
        await scan.waitFor({state:'hidden'});
        await page.waitForFunction(()=>document.querySelectorAll('dialog.fra[open] .pkg-count').length===2);
        assert.deepEqual(errors,[]);
        console.log(JSON.stringify({errors}));
    } catch(e) {
        await shot('issue');
        console.error(e,errors,await page.locator('dialog[open]').last().innerText({timeout:900}).then(t=>t.slice(0,740)).catch(()=>'no dialog'));
        process.exitCode=1;
    } finally { await browser.close(); }
})();
