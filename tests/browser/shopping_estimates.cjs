const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

module.exports = async ({page,loc,click,snap,paint,errors,output,estimates})=>{
    const audit = {title:await page.title(),url:page.url(),errors};
    page.on('console',m=>{
        if (estimates==='network' && m.location().url.includes('/api/shopping/estimates?') &&
            m.text().includes('net::ERR_CONNECTION_RESET')) return;
        if (['error','warning'].includes(m.type())) errors.push(m.text());
    });
    page.on('response',r=>{if (r.status()>=400) errors.push(r.status()+' '+r.url());});
    const drawer = '#shopCart', full='#sectionView', saved='#mealPlanShoppingListsDialog';
    const editor = page.locator('#shoppingReview[open]');
    if (estimates==='display') {
        await page.setViewportSize({width:1440,height:900});
        const first=page.locator('.recipe-preview-ingredients .recipe-task-text').first();
        const onion=page.locator('.recipe-preview-ingredients .recipe-task-text').filter({hasText:/onion/i});
        assert.ok(await page.title() && page.url().includes('/recipe/edit?'));
        assert.equal(await page.locator('vite-error-overlay,nextjs-portal').count(),0);
        assert.match(await first.innerText(),/2 lemons/i);
        await snap('display-recipe');
        await click('[data-preview-action=edit]');
        // Automatic "each" stays implicit. Quick Edit exposes other stored units.
        await onion.filter({hasText:/2 pieces of large onion/i}).waitFor();
        assert.match(await first.innerText(),/2 lemons/i);
        await snap('display-edit');
        await page.evaluate(()=>window.dispatchEvent(new Event('beforeprint')));
        assert.match(await first.innerText(),/2 lemons/i);
        assert.match(await onion.innerText(),/2 large onions/i);
        await page.evaluate(()=>window.dispatchEvent(new Event('afterprint')));
        assert.match(await first.innerText(),/2 lemons/i);
        assert.match(await onion.innerText(),/2 pieces of large onion/i);
        await page.locator('.recipe-preview-action-label').filter({hasText:/^Cancel$/}).click();
        await onion.filter({hasText:/2 large onions/i}).waitFor();
        const [settings] = await Promise.all([
            page.waitForEvent('popup'),
            page.evaluate(() => { window.open('/admin/master-data/units', '_blank'); })
        ]);
        await settings.waitForLoadState('load');
        const row = settings.locator('[data-unit-master-row][data-unit-id="count_each"]');
        await row.locator('[data-unit-row-display]').click();
        await settings.locator('#unitDisplayOptions [data-mode="always"]').click();
        await row.locator('[data-unit-row-save]').click();
        await row.getByText('Saved',{exact:true}).waitFor();
        await settings.close();
        await first.filter({hasText:/2 each lemons/i}).waitFor();
        return;
    }
    if (estimates==='units') return require('./shopping_units.cjs')({page,click,editor,snap});
    if (estimates==='dock') return require('./shopping_correction.cjs')({page,loc,click,snap,paint,errors,output,editor});
    if (['picker','fields'].includes(estimates)) return require('./unit_picker.cjs')({page,click,snap,paint,editor,estimates});
    const button = (root,n) => page.locator(root+' .st-estimate').filter({hasText:'('+n+')'});
    const item = (root,name) => page.locator(root+' .st-group').filter({has:page.locator('.st-toggle[aria-label^="'+name+',"]')}).first();
    const amount = (root,name) => item(root,name).locator('.st-lines b');
    const card = name=>editor.locator('section[aria-label="'+name+'"]');
    const expand = async name=>{
        const toggle = card(name).locator('.st-disclosure');
        if (await toggle.getAttribute('aria-expanded')!=='true') await toggle.click();
        await card(name).locator('.st-body').waitFor();
        assert.equal(await editor.locator('.st-disclosure[aria-expanded=true]').count(),1);
    };
    const action = async (root,label)=>root.getByRole('button',{name:label,exact:true}).click();
    const save = async label=>{
        await action(editor,label);
        if (label==='Apply selected') {
            await editor.getByText('Shopping totals saved.',{exact:false}).waitFor();
            await editor.locator('[data-edit=back]').click();
        }
        await editor.waitFor({state:'hidden'});
    };
    const size = async (width,height)=>{
        await page.setViewportSize({width,height});
        await paint();
    };
    await size(1920,1080);
    await click('.shop-cart');
    await click('#shopCart [data-shop=view-shopping-list]');
    await click('#shopCart .le-tools summary');
    if (estimates==='entire') {
        await button(drawer,0).click();
        assert.equal(await editor.locator('.shop-count-summary').innerText(),'5 ingredients · 5 shopping items');
        const all=editor.getByRole('checkbox',{name:'Review entire shopping list',exact:true});
        await all.check();
        await action(editor,'Quick review');
        const receipt=editor.locator('.st-usage');
        await receipt.getByText(/Quick · 5 of 5 checked/).waitFor();
        assert.match(await receipt.innerText(),/0 API requests/);
        await action(editor,'Deep AI review (5)');
        await receipt.getByText(/Deep AI · 5 of 5 checked · 1 discrepancy · 1 to confirm/).waitFor();
        assert.match(await receipt.innerText(),/5 sent to AI · 1 API request/);
        assert.match(await receipt.innerText(),/321 tokens/);
        assert.equal(await editor.locator('[data-edit=accept],[data-choice]').count(),0);
        assert.equal(await editor.locator('.st-result[data-kind=verified]').count(),1);
        await expand('Butter');
        assert.equal(await card('Butter').locator('.st-result').getAttribute('data-kind'),'calculated');
        await card('Butter').getByText(/verdict conflicts with the calculated amounts/).waitFor();
        await card('Butter').getByText(/Unverified AI response · difference/).click();
        assert.match(await card('Butter').innerText(),/combined amount is short/);
        await action(editor,'Next discrepancy (1)');
        await card('Milk').getByText(/Original AI response · difference/).click();
        await card('Milk').getByText(/Manual total exceeds two cups/).waitFor();
        assert.match(await card('Milk').innerText(),/Manual total protected/);
        await action(editor,'Check yield (1)');
        await card('Cilantro').getByText(/Bunch sizes vary/).waitFor();
        await expand('Ginger');
        await card('Ginger').getByText(/Purchase estimate · medium confidence/).waitFor();
        await card('Ginger').getByText(/2.58–2.95 oz/).waitFor();
        assert.match(await card('Ginger').innerText(),/Manual total protected/);
        assert.ok(await editor.locator('footer button[type=submit]').isDisabled());
        for (const width of [1440,390]) {
            await size(width,width===390?844:900);
            assert.ok(await editor.evaluate(el=>[el,...el.querySelectorAll('header,footer,.st-cards')]
                .every(e=>e.scrollWidth<=e.clientWidth+1) && el.getBoundingClientRect().bottom<=innerHeight));
            if(output) await editor.screenshot({path:path.join(output,'entire-'+width+'.png')});
        }
        return;
    }
    if (estimates==='weights') {
        const group=item(drawer,'unsalted butter');
        const total=amount(drawer,'unsalted butter');
        await button(drawer,0).waitFor();
        assert.equal(await total.innerText(),'≈ 627 g');
        await group.locator('.st-toggle').click();
        assert.match(await group.innerText(),/2 US cups × 226 g per cup/);
        assert.equal(await group.locator('.st-references a').innerText(),'King Arthur Baking');
        assert.equal(await group.locator('.st-sources li').count(),2);
        await action(group,'Set quantity');
        await editor.locator('[data-unit-amount]').fill('650 g');
        await save('Save total');
        await total.filter({hasText:'650 g'}).waitFor();
        const toggle=group.locator('.st-toggle');
        if (await toggle.getAttribute('aria-expanded')!=='true') await toggle.click();
        assert.match(await group.innerText(),/Calculated total · ≈ 627 g/);
        await action(group,'Clear');
        await save('Clear total');
        await total.filter({hasText:'≈ 627 g'}).waitFor();
        return;
    }
    if (estimates==='review') {
        const calls=[];
        page.on('request',r=>{if (r.url().includes('/api/shopping/estimates')) calls.push(r.postDataJSON().action);});
        assert.ok(audit.title && new URL(audit.url).pathname==='/recipe/edit');
        assert.equal(await page.locator('vite-error-overlay,nextjs-portal').count(),0);
        await button(drawer,3).click();
        await editor.getByRole('heading',{name:'Review quantities'}).waitFor();
        const soda=card('Lemon-lime soda');
        const shot=async name=>{
            await paint();
            if(output) await editor.screenshot({path:path.join(output,name+'.png')});
            assert.ok(await editor.evaluate(d=>[d,...d.querySelectorAll('header,footer,.st-cards,.st-origin')]
                .every(el=>el.scrollWidth<=el.clientWidth+1)));
        };
        await expand('Lemon-lime soda');
        await shot('review-desktop');
        assert.deepEqual(calls,[]);
        const field=soda.locator('.st-flagged [data-line-unit]');
        assert.equal(await soda.locator('.st-flagged [data-qty]').inputValue(),'2');
        await action(soda,'Use bottle');
        assert.equal(await field.inputValue(),'bottle');
        await action(soda,'Save changes');
        await editor.getByText(/Saved · 3 bottles/).waitFor();
        await editor.locator('[data-filter=needs]').filter({hasText:'(2)'}).waitFor();
        await editor.locator('[data-filter=resolved]').click();
        await expand('Lemon-lime soda');
        await soda.locator('[data-more][aria-expanded=false]').click();
        await soda.locator('[data-edit=exclude]').first().click();
        await action(soda,'Undo');
        assert.ok(await soda.locator('.st-save-lines').isHidden());
        await soda.locator('[data-edit=exclude]').first().click();
        await action(soda,'Save changes');
        await soda.locator('.st-count').filter({hasText:'1 recipe'}).waitFor();
        await editor.locator('[data-filter=needs]').click();
        await size(390,844);
        await expand('Garlic');
        await shot('review-mobile');
        await action(card('Garlic'),'Keep separate');
        await action(editor,'Apply selected');
        await editor.getByText(/Shopping totals saved/).waitFor();
        await expand('Yellow onion');
        await action(card('Yellow onion'),'Remove from list');
        await action(card('Yellow onion'),'Remove item');
        await editor.getByText('Item removed from this list.').waitFor();
        assert.equal(await card('Yellow onion').count(),0);
        await page.locator('.eh-notice button').filter({hasText:'Undo'}).click();
        await card('Yellow onion').waitFor();
        assert.ok(!calls.some(action=>action.includes('suggest')));
        await size(320,680);
        await shot('review-small');
        return;
    }
    if (estimates==='confidence') {
        await button(drawer,8).click();
        const scope=editor.getByRole('combobox',{name:'Filter review results'});
        await action(editor,'Deep AI review (8)');
        await editor.getByText(/4 suggested · 4 without suggestions/).waitFor();
        assert.equal(await editor.locator('[data-choice]').count(),0);
        await action(editor,'Select high & medium (3)');
        assert.equal(await editor.locator('[data-choice=accept]').count(),3);
        assert.equal(await card('Lemon').getAttribute('data-choice'),null);
        await action(editor,'Deselect estimates');
        await scope.selectOption('high');
        await card('Potato').getByText('18 potatoes + 3 lb',{exact:true}).waitFor();
        await scope.selectOption('medium');
        assert.equal(await editor.locator('section:visible').count(),2);
        await expand('Red bell pepper');
        await card('Red bell pepper').getByText('4 each',{exact:true}).waitFor();
        if(output) await editor.screenshot({path:path.join(output,'confidence.png')});
        await scope.selectOption('combine');
        await card('Lemon juice').getByRole('button',{name:'Combine · 9 tbsp'}).waitFor();
        await scope.selectOption('manual');
        await card('Carrot').getByText(/Confirm its unit first/).waitFor();
        await scope.selectOption('cleanup');
        await size(390,844);
        await expand('Water OR fish stock');
        await action(card('Water OR fish stock'),'fish stock');
        assert.equal(await card('Water OR fish stock').locator('[data-replacement]').inputValue(),'fish stock');
        for (const width of [390,320]) {
            await size(width,width===390?844:680);
            assert.ok(await editor.evaluate(d=>[d,...d.querySelectorAll('header,.st-body,.st-cleanup,footer')]
                .every(el=>el.scrollWidth<=el.clientWidth+1)));
            if(output) await editor.screenshot({path:path.join(output,'cleanup-'+width+'.png')});
        }
        await action(card('Water OR fish stock'),'Save name on this list');
        await editor.getByText('Name corrected on this list.').waitFor();
        await page.locator('.eh-notice button').filter({hasText:'Undo'}).click();
        await card('Water OR fish stock').waitFor();
        return;
    }
    if (estimates==='network') {
        // Drop connections before the API receives them. Chromium rejects fetch()
        // with a TypeError, a different path from a JSON error returned by Flask.
        const failures=[], requests=[];
        page.on('requestfailed',r=>{
            if (r.url().includes('/api/shopping/estimates?')) failures.push(r.failure().errorText);
        });
        let quick=0, deep=0, stalled;
        await page.route('**/api/shopping/estimates?*',route=>{
            const body=route.request().postDataJSON();
            requests.push(body.action);
            if ((body.action==='suggest' && ++quick===1) || (body.action==='deep_suggest' && ++deep===2))
                return route.abort('connectionreset');
            if (body.action==='suggest' && quick===2) {
                stalled=route;
                return;
            }
            return route.fallback();
        });
        await button(drawer,169).click();
        await editor.getByRole('heading',{name:'Review quantities'}).waitFor();
        assert.deepEqual(requests,[]);
        await action(editor,'AI suggestions');
        const alert=editor.locator('header [role=alert]');
        await alert.getByRole('button',{name:'Retry'}).waitFor();
        assert.doesNotMatch(await alert.innerText(),/failed to fetch/i);
        await expand('Lemon-lime soda');
        await action(card('Lemon-lime soda'),'Set shopping total');
        const manual=card('Lemon-lime soda').locator('[data-unit-amount]');
        await manual.fill('4 bottles');
        // Exercise the actual client deadline without a one-minute pause.
        await page.clock.install();
        const sent=page.waitForRequest('**/api/shopping/estimates?*');
        await action(alert,'Retry');
        await sent;
        await alert.waitFor({state:'hidden'});
        await page.clock.fastForward(61000);
        await alert.getByRole('button',{name:'Retry'}).waitFor();
        assert.match(await alert.innerText(),/timed out.*still enter quantities/i);
        assert.equal(await manual.inputValue(),'4 bottles');
        await stalled.fulfill({json:{ok:false,error:'Late response'}});
        await action(alert,'Retry');
        await editor.getByText(/1 suggested/).waitFor();
        assert.ok(await alert.isHidden());
        await expand('Yellow onion');
        await action(card('Yellow onion'),'Skip');
        await action(editor,'Deep AI review (166)');
        await alert.waitFor();
        assert.doesNotMatch(await alert.innerText(),/failed to fetch/i);
        assert.equal(await editor.locator('[data-edit=accept]').count(),13);
        await action(editor,'Deep AI review (154)');
        await editor.getByText(/167 suggested/).waitFor({timeout:90000});
        assert.equal(await editor.locator('[data-edit=accept]').count(),167);
        assert.equal(await manual.inputValue(),'4 bottles');
        assert.equal(await card('Yellow onion').getAttribute('data-choice'),'skip');
        assert.ok(await alert.isHidden());
        assert.deepEqual(failures.filter(e=>e!=='net::ERR_ABORTED'),['net::ERR_CONNECTION_RESET','net::ERR_CONNECTION_RESET']);
        assert.equal(quick,3);
        assert.equal(deep,15);
        return;
    }
    if (estimates==='deep') {
        assert.ok(audit.title && new URL(audit.url).pathname==='/recipe/edit');
        assert.equal(await page.locator('vite-error-overlay,nextjs-portal').count(),0);
        await button(drawer,16).click();
        await editor.getByRole('heading',{name:'Review quantities'}).waitFor();
        await expand('Squash A');
        await action(card('Squash A'),'Set shopping total');
        await card('Squash A').locator('[data-unit-amount]').fill('5 each');
        await expand('Squash B');
        await action(card('Squash B'),'Skip');
        // An interrupted second batch must not lose or resend the first 12.
        let attempts=0;
        await page.route('**/api/shopping/estimates?*',async route=>{
            const body=route.request().postDataJSON();
            if (body.action==='deep_suggest' && ++attempts===2) {
                return route.fulfill({json:{ok:true,list:body.list,viewer:'user-a',proposals:{},warning:'AI review interrupted.'}});
            }
            return route.fallback();
        });
        await action(editor,'Deep AI review (14)');
        await editor.locator('header [role=alert]').filter({hasText:'AI review interrupted.'}).waitFor();
        assert.equal(await editor.locator('[data-edit=accept]').count(),12);
        await action(editor,'Deep AI review (2)');
        await editor.getByText(/14 suggested/).waitFor();
        assert.equal(await editor.locator('[data-edit=accept]').count(),14);
        assert.equal(await editor.locator('[data-choice=accept]').count(),0);
        await expand('Squash C');
        await card('Squash C').locator('.st-confidence').filter({hasText:/Low confidence/}).waitFor();
        assert.equal(await editor.locator('.st-selection').filter({hasText:'Rough estimate'}).count(),14);
        for (const width of [1920,390]) {
            await size(width,width===390?844:1080);
            assert.ok(await editor.evaluate(d=>[d,...d.querySelectorAll('header,footer,.st-cards')]
                .every(el=>el.scrollWidth<=el.clientWidth+1) && d.getBoundingClientRect().bottom<=innerHeight));
            if(output) await editor.screenshot({path:path.join(output,'deep-'+width+'.png')});
        }
        const scope=editor.getByRole('combobox',{name:'Filter review results'});
        assert.ok(await editor.locator('[data-edit=select-suggestions]').isHidden());
        await scope.selectOption('low');
        assert.equal(await editor.locator('section:visible').count(),14);
        await action(editor,'Select low confidence (14)');
        assert.equal(await editor.locator('[data-choice=accept]').count(),14);
        await action(editor,'Deselect estimates');
        assert.equal(await editor.locator('[data-choice=accept]').count(),0);
        await action(editor,'Select low confidence (14)');
        await scope.selectOption('pending');
        assert.equal(await editor.locator('section:visible').count(),2);
        assert.equal(await editor.locator('.st-next span').innerText(),'1 selected');
        await scope.selectOption('all');
        assert.equal(await card('Squash A').locator('[data-unit-amount]').inputValue(),'5 each');
        assert.equal(await card('Squash B').getAttribute('data-choice'),'skip');
        await save('Apply selected');
        await button(drawer,1).waitFor();
        assert.equal(await amount(drawer,'Squash C').innerText(),'≈ 2 each');
        return;
    }
    if (estimates==='sources') {
        const attempts = new Set();
        await page.route('**/test-images/*',route=>{
            attempts.add(new URL(route.request().url()).pathname);
            return route.fulfill({contentType:'image/png',body:'invalid image bytes'});
        });
        const soda = card('Lemon-lime soda'), garlic = card('Garlic'), onion = card('Onion');
        const toggle = row=>row.locator('.st-disclosure');
        assert.ok(audit.title && new URL(audit.url).pathname==='/recipe/edit');
        assert.equal(await page.locator('vite-error-overlay,nextjs-portal').count(),0);
        const capture = async (state,width)=>{
            await paint();
            assert.ok(await editor.evaluate(d=>[d,...d.querySelectorAll('.st-cards,.st-disclosure,.st-origin,footer')]
                .every(el=>el.scrollWidth<=el.clientWidth+1) && d.getBoundingClientRect().bottom<=innerHeight));
            if(output) await editor.screenshot({path:path.join(output,`sources-${state}-${width}.png`)});
        };
        const requests=[];
        page.on('request',r=>{if (r.url().includes('/api/shopping/estimates')) requests.push(r.postDataJSON().action)});
        await page.locator('#shopCart .st-estimate').click();
        await editor.getByRole('heading',{name:'Review quantities'}).waitFor();
        assert.equal(await editor.locator('section[data-edit-id]:visible').count(),107);
        await expand('Lemon-lime soda');
        for (const [row,src] of [[soda,'/static/images/ai-pantry-logo.svg'],[garlic,'/static/images/cookbook-art.svg']]) {
            const photo = row.locator('.st-art img:not([hidden])');
            await photo.waitFor();
            assert.equal(await photo.getAttribute('src'),src);
            assert.ok(await photo.evaluate(img=>img.complete && img.naturalWidth>0));
            assert.equal(await row.locator('.st-art').evaluate(el=>getComputedStyle(el).backgroundImage),'none');
        }
        assert.deepEqual([...attempts],['/test-images/invalid.png']);
        assert.equal(await onion.locator('.st-art-onion img').count(),0);
        assert.equal(await card('Salt').locator('.st-art-basket').count(),1);
        assert.match(await toggle(soda).innerText(),/2 recipes/);
        assert.match(await toggle(soda).innerText(),/1 known/);
        assert.match(await soda.locator('.st-origin').first().innerText(),/Inca Kola[\s\S]*2[\s\S]*Missing unit/);
        assert.match(await soda.locator('.st-origin').last().textContent(),/Passion Fruit \(Pitcher\)[\s\S]*1 bottle/);
        assert.equal(await editor.locator('[data-choice]').count(),0);
        const master = soda.locator('.st-heading a.im-link');
        await master.waitFor();
        assert.equal(await master.getAttribute('target'),'_blank');
        assert.equal(await master.getAttribute('rel'),'noopener noreferrer');
        assert.equal(await soda.locator('button a, a button').count(),0);
        const openMaster = async keyboard => {
            await master.focus();
            const scroll = await editor.locator('.st-cards').evaluate(el=>el.scrollTop);
            const [tab] = await Promise.all([page.waitForEvent('popup'),keyboard?master.press('Enter'):master.click()]);
            try {
                const row = tab.locator('[data-ingredient-master-row]');
                await row.first().waitFor();
                assert.equal(await row.count(),1);
                const url = new URL(tab.url());
                assert.equal(url.pathname,'/admin/master-data/ingredients');
                assert.equal(url.searchParams.get('edit_ingredient_id'),await row.getAttribute('data-master-record-id'));
                assert.equal((await row.locator('[data-ingredient-row-name]').inputValue()).toLowerCase(),'lemon-lime soda');
                assert.equal(await tab.evaluate(()=>!!window.opener),false);
            } finally { await tab.close(); }
            await page.bringToFront();
            assert.equal(page.url(),audit.url);
            assert.equal(await toggle(soda).getAttribute('aria-expanded'),'true');
            assert.equal(await editor.locator('.st-cards').evaluate(el=>el.scrollTop),scroll);
        };
        await openMaster(false);
        if (process.env.LINK_QA) await editor.screenshot({path:path.join(process.env.LINK_QA,'links-desktop.png')});
        for (const width of [1920,1340,1339,390,320]) {
            await size(width,width>=1339?900:width===390?844:640);
            await capture('expanded',width);
            await toggle(soda).press('Enter');
            assert.equal(await editor.locator('.st-body:visible').count(),0);
            assert.match(await soda.locator('.st-heading').innerText(),/Inca Kola/);
            await capture('collapsed',width);
            await expand('Lemon-lime soda');
        }
        await action(soda,'Set shopping total');
        const input = soda.locator('[data-unit-amount]');
        await input.fill('2 bottles');
        await capture('edit',320);
        await size(390,844);
        await capture('edit',390);
        await openMaster(true);
        assert.equal(await input.inputValue(),'2 bottles');
        if (process.env.LINK_QA) await editor.screenshot({path:path.join(process.env.LINK_QA,'links-mobile.png')});
        await expand('Garlic');
        assert.match(await soda.locator('.st-heading').innerText(),/Selected · 2 bottles/);
        assert.match(await toggle(garlic).innerText(),/12 recipes/);
        assert.match(await garlic.locator('.st-flagged').innerText(),/Pescado a la Macho[\s\S]*¼ cup tablespoon[\s\S]*Conflicting units/);
        const calamari=garlic.locator('.st-origin').filter({hasText:'Calamari Frito'});
        assert.equal(await calamari.count(),1);
        assert.equal(await calamari.locator('.st-contribution').count(),2);
        await expand('Onion');
        assert.match(await onion.locator('.st-heading').innerText(),/6 missing units/);
        assert.match(await toggle(onion).innerText(),/19 known/);
        assert.equal(await onion.locator('.st-flagged:visible').count(),6);
        assert.equal(await onion.locator('.st-origin:visible').count(),6);
        await action(onion,'Show 19 known recipes');
        assert.equal(await onion.locator('.st-origin:visible').count(),25);
        await action(onion,'Hide known amounts');
        assert.equal(await onion.locator('.st-origin:visible').count(),6);
        await expand('Cilantro');
        assert.match(await card('Cilantro').locator('.st-heading').innerText(),/Mixed units · sprigs and cups/);
        assert.match(await toggle(card('Cilantro')).innerText(),/4 known/);
        assert.equal(await card('Cilantro').locator('.st-flagged').count(),0);
        await expand('Pepper');
        const pepper=card('Pepper');
        await pepper.locator('button.im-link').click();
        const choices = page.getByRole('dialog',{name:'Choose a master ingredient'});
        assert.deepEqual((await choices.locator('a.im-link').allTextContents()).sort(),['Black pepper','White pepper']);
        await action(choices,'Cancel');
        assert.equal(await toggle(pepper).getAttribute('aria-expanded'),'true');
        assert.match(await toggle(pepper).innerText(),/2 recipes/);
        assert.equal(await pepper.locator('.st-flagged .st-contribution').count(),2);
        assert.match(await pepper.textContent(),/Missing amount/);
        assert.equal(await pepper.locator('.st-flagged a').count(),2);
        const href = await pepper.locator('.st-flagged a[data-problem]').getAttribute('href');
        assert.equal(new URL(href,audit.url).searchParams.get('url'),'https://example.com/p?x=2&y=3');
        await expand('Salt');
        assert.equal(await card('Salt').locator('a,b').count(),0);
        assert.match(await card('Salt').innerText(),/<b>test<\/b>/);
        await capture('long-name',390);
        await expand('Milk');
        assert.match(await toggle(card('Milk')).innerText(),/1 source/);
        assert.match(await card('Milk').innerText(),/Manual quantity/);
        await expand('Unmeasured item 99');
        const last=card('Unmeasured item 99');
        assert.equal(await last.locator('a').count(),0);
        assert.match(await last.innerText(),/Missing amount/);
        assert.ok(await last.evaluate(el=>{
            const rect=el.getBoundingClientRect(), viewport=el.parentElement.getBoundingClientRect();
            return rect.top>=viewport.top && rect.bottom<=viewport.bottom;
        }));
        await action(last,'Link to master ingredient');
        const picker = page.locator('dialog.im-picker[open]');
        await picker.getByRole('searchbox').fill('Lemon-lime soda');
        await action(picker,'Lemon-lime soda');
        assert.equal(await last.locator('a.im-link').count(),0);
        await action(picker,'Cancel');
        assert.equal(await last.locator('a.im-link').count(),0);
        await action(last,'Link to master ingredient');
        await picker.getByRole('searchbox').fill('Lemon-lime soda');
        await action(picker,'Lemon-lime soda');
        await action(picker,'Confirm link');
        await last.locator('a.im-link').waitFor();
        assert.equal(await last.locator('a.im-link').getAttribute('href'),await master.getAttribute('href'));
        assert.equal(await input.inputValue(),'2 bottles');
        await expand('Lemon-lime soda');
        await size(1920,1080);
        await capture('edit',1920);
        await action(soda,'Show 1 known recipe');
        const link=soda.getByRole('link',{name:'Passion Fruit (Pitcher)'});
        assert.equal(await link.getAttribute('target'),null);
        const scroll = ()=>editor.locator('.st-cards').evaluate(el=>el.scrollTop);
        const before=await scroll();
        const href2=new URL(await link.getAttribute('href'),audit.url);
        assert.equal(href2.searchParams.get('viewer_user_id'),'user-a');
        assert.equal(href2.origin,new URL(audit.url).origin);
        await page.keyboard.press('Escape');
        assert.ok(await editor.isVisible());
        await page.locator('.shop-cart').click();
        assert.ok(await editor.isVisible());
        assert.equal(await input.inputValue(),'2 bottles');
        assert.equal(await scroll(),before);
        assert.deepEqual(requests,[]);
        await input.fill('');
        await expand('Garlic');
        await action(editor,'Apply selected');
        assert.ok(await input.evaluate(el=>document.activeElement===el));
        assert.deepEqual(requests,[]);
        // An invalid *unit* is diagnosed by the server, including its row ID.
        // Replay the validation payload without polluting the browser console.
        await input.fill('2 mystery');
        await expand('Onion');
        await page.route('**/api/shopping/estimates?*',route=>{
            const body=route.request().postDataJSON();
            assert.equal(body.changes.length,1);
            return route.fulfill({json:{ok:false,quantity_id:body.changes[0].id,error:'Include a unit'}});
        },{times:1});
        await action(editor,'Apply selected');
        await soda.locator('input[aria-invalid=true]').waitFor();
        assert.ok(await input.evaluate(el=>document.activeElement===el));
        assert.equal(await input.inputValue(),'2 mystery');
        await action(soda,'Skip');
        assert.equal(await editor.locator('[type=submit]').isDisabled(),true);
        await action(editor,'Cancel');
        await page.evaluate(()=>window.aiPantryTheme.setPreference('light'));
        await page.locator('#shopCart .st-estimate').click();
        await editor.getByRole('heading',{name:'Review quantities'}).waitFor();
        assert.equal(await editor.locator('[data-choice]').count(),0);
        await expand('Cilantro');
        await editor.locator('.st-cards').evaluate(el=>{el.scrollTop=0});
        await capture('light',1920);
        await size(390,844);
        await expand('Garlic');
        await capture('light',390);
        await editor.locator('[data-edit=back]').click();
        assert.equal(await amount(drawer,'Lemon-lime soda').innerText(),'1 bottle');
        const fallback = await page.evaluate(()=>{
            const shared=window.ShoppingTotals;
            const row={name:'Beans',quantity_id:'q',quantity_version:'v',primary:{status:'partial',display:'1 can'},totals:['1 can']};
            const {amount,details}=shared.breakdown(row,'current');
            return {amount,details,unsafe:shared.sourceLink({url:'javascript:alert(0)',label:'<b>unsafe</b>'},true)};
        });
        assert.match(fallback.amount,/1 can/);
        assert.doesNotMatch(fallback.details,/href/);
        assert.equal(fallback.unsafe,'&lt;b&gt;unsafe&lt;/b&gt;');
        if(output) fs.writeFileSync(path.join(output,'sources-audit.json'),JSON.stringify(audit,null,2));
        return;
    }
    await button(drawer,3).waitFor();
    audit.drawer=await loc(drawer).innerText();
    assert.match(audit.drawer,/Review quantities/);
    assert.equal(await amount(drawer,'Lemon').innerText(),'5');
    assert.equal(await amount(drawer,'Large onions').innerText(),'7');
    assert.equal(await amount(drawer,'Garlic').innerText(),'Set quantity');
    assert.equal(await amount(drawer,'Lemon-lime soda').innerText(),'1 bottle');
    await snap('drawer');
    for (const width of [1366,1340,1339,390]) {
        await size(width,width===390?844:768);
        await snap('combined-'+width);
        assert.equal(await loc(drawer).getAttribute('role'),width>=1340?'complementary':'dialog');
        assert.ok(await loc('#shopCart .shop-scroll').evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    }
    await item(drawer,'Garlic').locator('.st-set').click();
    await editor.locator('[data-unit-amount]').fill('3 bulbs');
    await action(editor,'Cancel');
    assert.equal(await amount(drawer,'Garlic').innerText(),'Set quantity');

    let attempts = 0;
    const estimateActions = [];
    let automaticIds;
    const endpoint = '**/api/shopping/estimates?*';
    let release;
    const delayed = new Promise(resolve=>{release=resolve;});
    await page.route(endpoint,async route=>{
        const payload = route.request().postDataJSON();
        estimateActions.push(payload.action);
        if (payload.action==='deep_suggest') automaticIds=Object.keys(payload.versions);
        attempts++;
        if (attempts===1) {
            await delayed;
            return route.fulfill({json:{ok:false,error:'Late response'}});
        }
        if (attempts===2) return route.fulfill({json:{ok:false,error:'Temporarily unavailable'}});
        return route.fallback();
    });
    const started = page.waitForRequest(endpoint);
    await button(drawer,3).evaluate(b=>{ b.click(); b.click(); });
    await action(editor,'AI suggestions');
    await started;
    await editor.locator('[data-edit=back]').click();
    release();
    await button(drawer,3).click();
    await action(editor,'AI suggestions');
    await editor.getByText('Temporarily unavailable',{exact:false}).first().waitFor();
    assert.equal(attempts,2);
    await expand('Lemon-lime soda');
    await action(card('Lemon-lime soda'),'Set shopping total');
    await card('Lemon-lime soda').locator('[data-unit-amount]').fill('4 bottles');
    await action(editor,'Retry');
    await editor.getByText(/1 suggested/).waitFor();
    assert.equal(await card('Lemon-lime soda').locator('[data-unit-amount]').inputValue(),'4 bottles');
    assert.equal(await card('Lemon-lime soda').locator('.st-disclosure').getAttribute('aria-expanded'),'true');
    await expand('Garlic');
    await action(card('Garlic'),'Accept');
    // The successful retry automatically reviews the remaining linked row.
    // Neither the typed soda quantity nor the quick garlic result is resent.
    assert.deepEqual(estimateActions,['suggest','suggest','suggest','deep_suggest']);
    assert.deepEqual(automaticIds,[await card('Yellow onion').getAttribute('data-edit-id')]);
    assert.equal(await card('Garlic').locator('b').innerText(),'≈ 2 bulbs');
    assert.equal(await card('Garlic').locator('.st-references a').count(),3);
    assert.equal(await editor.locator('[data-edit=accept]').count(),1);
    assert.ok(await editor.evaluate(el=>el.scrollWidth<=el.clientWidth+1 && el.getBoundingClientRect().bottom<=innerHeight));
    await snap('proposal-phone');
    await size(1920,1080);
    await snap('suggested');
    await action(card('Garlic'),'Adjust');
    await card('Garlic').locator('[data-unit-amount]').fill('9 bulbs');
    await action(card('Garlic'),'Accept');
    await expand('Yellow onion');
    await action(card('Yellow onion'),'Skip');
    await expand('Lemon-lime soda');
    await action(card('Lemon-lime soda'),'Set shopping total');
    await card('Lemon-lime soda').locator('[data-unit-amount]').fill('2 bottles');
    await snap('proposals');
    await save('Apply selected');
    await button(drawer,1).waitFor();
    assert.equal(await amount(drawer,'Garlic').innerText(),'≈ 2 bulbs');
    assert.equal(await amount(drawer,'Lemon-lime soda').innerText(),'2 bottles');
    await snap('accepted');
    await item(drawer,'Garlic').locator('.st-toggle').click();
    await item(drawer,'Garlic').getByText('Accepted estimate',{exact:true}).waitFor();
    assert.equal(await item(drawer,'Garlic').locator('.st-sources li').count(),3);
    await snap('accepted-expanded');
    await click('#shopCart [data-st-mode=detailed]');
    await snap('detailed');
    await click('#shopCart [data-st-mode=combined]');
    await click('#shopCart [data-shop=full]');
    await click(full+' [data-st-tools]');
    await button(full,1).waitFor();
    audit.fullTitle=await page.title();
    audit.fullURL=page.url();
    await loc('#viewSwitcherSticky').evaluate(el=>el.scrollIntoView());
    await snap('full');
    await item(full,'Yellow onion').locator('.st-set').click();
    await card('Yellow onion').locator('.st-disclosure').waitFor();
    await editor.locator('[data-unit-amount]').fill('3 each');
    await save('Save total');
    assert.equal(await amount(full,'Yellow onion').innerText(),'3');
    await button(full,0).waitFor();
    await page.reload();
    await amount(full,'Garlic').waitFor();
    assert.equal(await amount(full,'Garlic').innerText(),'≈ 2 bulbs');
    await click('.shop-cart');
    await click('#shopCart [data-shop=view-shopping-list]');
    await amount(drawer,'Garlic').waitFor();
    assert.equal(await amount(drawer,'Yellow onion').innerText(),'3');
    await loc('#shopCart [data-shop=list]').selectOption('second');
    await button(drawer,3).waitFor();
    await click('#shopCart [data-shop=full]');
    await click(saved+' [data-st-tools]');
    await button(saved,3).waitFor();
    await item(saved,'Garlic').locator('.st-set').click();
    assert.equal(await card('Garlic').locator('.st-origin a').count(),3);
    await editor.locator('[data-unit-amount]').fill('4 bulbs');
    await save('Save total');
    await button(saved,2).waitFor();
    assert.equal(await amount(saved,'Garlic').innerText(),'4 bulbs');
    assert.equal(await amount(full,'Garlic').innerText(),'≈ 2 bulbs');
    await snap('saved');
    await item(saved,'Garlic').locator('.st-toggle').click();
    await action(item(saved,'Garlic'),'Clear');
    assert.equal(await editor.locator('.st-disclosure').count(),0);
    await save('Clear total');
    await button(saved,3).waitFor();
    assert.equal(await amount(saved,'Garlic').innerText(),'Set quantity');
    await page.keyboard.press('Escape');
    await item(full,'Garlic').locator('.st-toggle').click();
    await action(item(full,'Garlic'),'Edit');
    await editor.locator('[data-unit-amount]').fill('3 bulbs');
    await save('Save total');
    assert.equal(await amount(full,'Garlic').innerText(),'3 bulbs');
    if(output) fs.writeFileSync(path.join(output,'audit.json'),JSON.stringify(audit,null,2));
};

