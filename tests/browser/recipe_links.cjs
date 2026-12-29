        page.setDefaultTimeout(7500);
        const fs = require('node:fs'), path = require('node:path');
        const sample = process.env.RECIPE_VIEWER_SAMPLE;
        const photoNames = ['caldo_de_gallina','pollo_saltado','parihuela','aji_de_gallina'];
        await page.route('**/static/js/firebase-auth.js', route => route.fulfill({body:''}));
        await page.route('**/static/links-*.png', route => {
            if (!sample) return route.fulfill({contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="300" height="200"/>'});
            const key = photoNames[route.request().url().match(/links-(\d)/)?.[1]];
            const dir = path.dirname(sample);
            const file = key && fs.readdirSync(dir).find(name => name.toLowerCase().includes(key) && name.endsWith('.png'));
            return route.fulfill({path:file ? path.join(dir,file) : sample});
        });
        await page.route('**/api/recipe_preview/related/links?*', route => route.continue());
        await page.route('**/api/recipe_preview/related/reviews?*', route => route.fulfill({json:{reviews:
            Object.fromEntries(route.request().postDataJSON().urls.map(url=>[url,'inactive']))}}));
        page.on('console', msg => { if (['warning','error'].includes(msg.type())) errors.push(msg.text()); });
        const shot = async name => {
            if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
                animations:'disabled',path:process.env.RECIPE_SCREENSHOTS+'/'+name+'.png'});
        };
        await page.emulateMedia({reducedMotion:'reduce'});
        await page.goto(base+'/test-quick-edit#recipe-preview');
        await ready();
        const before = await snapshot();
        const section = preview.locator('.reading-related');
        const jumpToLinks = async () => section.evaluate(el=>{
            const content=document.getElementById('appContent');
            const top=content.getBoundingClientRect().top+document.querySelector('.reading-nav').offsetHeight+16;
            content.scrollTop+=el.getBoundingClientRect().top-top;
        });
        const lastTab = section.getByRole('tab').last();
        const linkedCards = section.locator('.related-card');
        const box = page.getByRole('dialog').filter({has:page.locator('#relationship-title')});
        const search = box.getByRole('searchbox');
        const addButton = section.getByRole('button',{name:'Link Recipe',exact:true});
        const note = box.locator('textarea');
        const type = box.getByLabel('Relationship',{exact:true});
        const saveLink = async label => {
            await click(label,box);
            await box.waitFor({state:'hidden'}).catch(async e=>{throw Error(JSON.stringify([await box.innerText(),errors])+e.message);});
        };
        const menuAction = async name => {
            await linkedCards.first().getByRole('button',{name:/More actions/}).click();
            await section.getByRole('menuitem',{name,exact:true}).click();
        };
        const count = n => lastTab.filter({hasText:'Linked Recipes ('+n+')'}).waitFor();
        await jumpToLinks();
        await addButton.waitFor().catch(async e=>{throw Error(JSON.stringify([await section.innerText(),errors])+e.message);});
        await section.getByRole('tab').first().press('End');
        await section.getByText('No linked recipes yet').waitFor();
        await addButton.click();
        await box.getByText('Caldo de Gallina',{exact:true}).waitFor();
        assert(await box.getByRole('button',{name:'Link Recipe'}).isDisabled());
        await box.locator('.relationship-results img').first().evaluate(node=>node.decode());
        await shot('link-picker');
        await search.fill('nonsense');
        await box.getByText(/No matching/).waitFor();
        await search.fill('caldo');
        await box.getByText('Caldo de Gallina',{exact:true}).waitFor();
        await search.press('ArrowDown');
        await page.keyboard.press('Enter');
        await type.selectOption('uses');
        await box.getByText('is used in',{exact:true}).waitFor();
        await note.fill('Use the broth as a base and save the chicken for another meal.');
        page.once('dialog', d=>d.dismiss());
        await page.keyboard.press('Escape');
        assert(await box.isVisible());
        for (const theme of ['dark','light']) {
            await page.evaluate(t=>document.documentElement.dataset.publicAuthTheme=t,theme);
            for (const control of [note,type]) {
                assert(await control.evaluate(el=>{
                    const style=getComputedStyle(el);
                    const brightness=color=>color.match(/\d+/g).slice(0,3).reduce((sum,n,i)=>sum+n*[.299,.587,.114][i],0);
                    return Math.abs(brightness(style.color)-brightness(style.backgroundColor))>120;
                }),theme+' field contrast');
            }
            for (const width of [1920,1440,1366,1024,768,430,390,375,320]) {
                await page.setViewportSize({width,height:width<600?844:900});
                await page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
                assert(await box.evaluate(el=>el.scrollWidth<=el.clientWidth+1 &&
                    el.getBoundingClientRect().bottom<=innerHeight+1 && el.getBoundingClientRect().top>=0 &&
                    [...el.querySelectorAll('button,select,textarea')].every(node=>node.getBoundingClientRect().right<=innerWidth+1)),theme+' '+width);
                assert(await section.evaluate(el=>el.scrollWidth<=el.clientWidth+1),theme+' '+width);
                if (width===1440 || width===390) await shot('link-'+theme+'-'+width);
            }
        }
        await saveLink('Link Recipe');
        await count(1);
        await linkedCards.getByText('Uses recipe',{exact:true}).waitFor();
        await addButton.tap();
        await box.getByText('Already linked').waitFor();
        await click('Cancel',box);
        await menuAction('Edit note');
        assert(await note.evaluate(el=>el===document.activeElement));
        const long = 'Serve together. '.repeat(11)+'<b>Text only</b>';
        await note.fill(long);
        await saveLink('Save Changes');
        await click('Read more',section);
        assert.equal(await linkedCards.locator('.related-note').innerText(),long);
        await menuAction('Edit relationship');
        await type.selectOption('pairs');
        await note.fill('Serve as a starter with fresh lime and cilantro.');
        await saveLink('Save Changes');
        await page.setViewportSize({width:1440,height:900});
        await jumpToLinks();
        await menuAction('Remove relationship');
        await click('Cancel',box);
        await count(1);
        await menuAction('Remove relationship');
        await saveLink('Remove Relationship');
        await count(0);
        const historyStep = async name => {
            await Promise.all([page.waitForResponse(r=>r.url().includes('/related/links?') && r.ok()),click(name)]);
        };
        for(let i=0;i<4;i++) await historyStep('Undo');
        await count(0);
        for(let i=0;i<3;i++) await historyStep('Redo');
        await count(1);
        await linkedCards.getByText('Pairs well with',{exact:true}).waitFor();
        const similar = section.getByRole('tab').first();
        await similar.click();
        const firstTitle = await linkedCards.first().locator('.related-link strong').innerText();
        assert.equal(firstTitle,'Aji de Gallina');
        const originalScore = await linkedCards.first().locator('.related-score').innerText();
        await menuAction('Link Recipe');
        await box.getByText(firstTitle,{exact:true}).waitFor();
        await type.selectOption('alternative');
        await note.fill('Another way to use leftover chicken.');
        await saveLink('Link Recipe');
        await count(2);
        await similar.click();
        assert.equal(await linkedCards.first().locator('.related-score').innerText(),originalScore);
        await linkedCards.first().getByText('Linked',{exact:true}).waitFor();
        await menuAction('Edit relationship');
        assert.equal(await type.inputValue(),'alternative');
        await page.keyboard.press('Escape');
        await box.waitFor({state:'hidden'});
        assert.equal(await snapshot(),before);
        await page.evaluate(()=>document.documentElement.dataset.publicAuthTheme='dark');
        await page.reload();
        await ready();
        await jumpToLinks();
        await count(2);
        await lastTab.click();
        await jumpToLinks();
        await linkedCards.last().locator('.related-review').waitFor({state:'hidden'});
        await linkedCards.locator('img').evaluateAll(nodes=>Promise.all(nodes.map(node=>node.decode())));
        await shot('linked-desktop');
        await page.setViewportSize({width:390,height:844});
        await jumpToLinks();
        await shot('linked-mobile');
        await linkedCards.getByText('Caldo de Gallina',{exact:true}).click();
        await page.waitForURL(url=>url.searchParams.get('url')==='https://example.test/link-0');
        await ready();
        await jumpToLinks();
        await count(1);
        await lastTab.click();
        await linkedCards.getByText('Aguadito de Pollo',{exact:true}).waitFor();
        await linkedCards.getByText(/Serve as a starter/).waitFor();
        assert.equal(saves,0);
