        page.setDefaultTimeout(6000);
        await page.route('**/static/js/firebase-auth.js', route => route.fulfill({body:''}));
        const shot = async name => {
            if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({
                animations:'disabled',path:process.env.RECIPE_SCREENSHOTS+'/'+name+'.png'});
        };
        const path = require('node:path'), fs = require('node:fs');
        const covers = process.env.RECIPE_VIEWER_SAMPLE && path.dirname(process.env.RECIPE_VIEWER_SAMPLE);
        const dishes = ['Caldo de Gallina','Pollo Saltado','Parihuela','Aji de Gallina','Chicken Chaufa'];
        const weights = {ingredients:30, main:20, cuisine:15, course:10, method:10, tags:5, diet:5, time:5};
        const cards = dishes.map((title,i) => ({
            url:'https://example.test/related-'+i,title,image:'/static/example-'+i+'.png',time:(60-i*5)+' min',
            rating:[4,0,3,5,2][i],favorite:i===2,section:i%2?'Entrees':'Soups',price:'18.80 USD',
            band:'Good',reasons:['Salad with soup','Peruvian'],
            points:{},
            shared:{ingredients:['onion','cumin','water'],main:['Chicken'],cuisine:['Mexican'],method:['One Pot'],
                tags:['Comfort Food'],diet:['High Protein'],time:['Prep · 15 vs 15 min']},missing:['course']
        }));
        const contributions = [
            [5,20,15,0,10,2,5,5], [0,20,15,10,0,0,5,5], [5,0,15,10,10,2,5,5],
            [2,20,0,10,10,5,0,3], [5,20,0,10,10,0,0,5]
        ];
        cards.forEach((card,index) => {
            card.shared.course = ['Dinner'];
            card.missing = index ? [] : ['course'];
            Object.keys(weights).forEach((k,i) => {
                card.points[k] = contributions[index][i];
                if (!card.points[k]) card.shared[k] = [];
            });
            card.score = contributions[index].reduce((n,v)=>n+v,0);
        });
        await page.route('**/static/example-*.png', route => {
            const i = Number(route.request().url().match(/example-(\d)/)[1]);
            const file = covers && fs.readdirSync(covers).find(name => name.toLowerCase().includes(dishes[i].toLowerCase().replaceAll(' ','_')) && name.endsWith('.png'));
            return route.fulfill(covers ? {path:file ? path.join(covers,file) : process.env.RECIPE_VIEWER_SAMPLE}
                : {contentType:'image/svg+xml', body:'<svg xmlns="http://www.w3.org/2000/svg" width="300" height="200"/>'});
        });
        let requests=0, batches=0, mode='ready';
        await page.route('**/api/recipe_preview/related?*', route => {
            requests++;
            assert.equal(route.request().postDataJSON().recommendations,true);
            const data = {weights,related:cards,pairings:cards.slice(1,3),restaurant:{available:true,name:'Pisco Mar',recipes:cards},
                links:{csrf:'fixture',recipes:[]}};
            return route.fulfill({json:mode==='ready'?data:mode==='empty'?{related:[]}:{}});
        });
        await page.route('**/api/recipe_preview/related/membership?*', route => route.fulfill({json:{recipes:
            Object.fromEntries(route.request().postDataJSON().urls.map(url=>[url, {
                cart:{quantity:1,direct:false,planned:false}, meal_plan:null, has_ingredients:true
            }]))}}));
        await page.route('**/api/recipe_preview/related/reviews?*', route => {
            batches++;
            const statuses = ['possible_conflict','no_evident_conflict','preference_unverified','insufficient_information','confirmed_conflict'];
            const urls=route.request().postDataJSON().urls;
            assert(urls.length<=12);
            return route.fulfill({json:{reviews:Object.fromEntries(urls.map(url=>[url,statuses[Number(url.at(-1))]]))}});
        });
        await page.route('**/api/recipe_favorite',route=>route.fulfill({json:{ok:true,...route.request().postDataJSON()}}));
        page.on('console', message => {
            if (['warning','error'].includes(message.type())) errors.push(message.text());
        });
        await page.emulateMedia({reducedMotion:'reduce'});
        await page.goto(base+'/test-quick-edit#recipe-preview');
        await ready();
        assert.match(await page.title(), /Aguadito de Pollo/);
        assert.equal(new URL(page.url()).pathname, '/recipe/edit');
        assert.equal(await page.locator('vite-error-overlay, nextjs-portal').count(), 0);
        const related = preview.locator('.reading-related');
        const results = related.locator('.related-card');
        const first = results.first();
        const scrollRelated = async () => related.evaluate(el=>{
            window.scrollTo(0,0);
            const content = document.getElementById('appContent');
            const top = content.getBoundingClientRect().top + document.querySelector('.reading-nav').offsetHeight + 16;
            content.scrollTop += el.getBoundingClientRect().top-top;
        });
        await scrollRelated();
        await first.getByText('Possible conflict',{exact:true}).waitFor().catch(async error=>{
            throw new Error(JSON.stringify([requests,batches,errors,await related.innerText()])+error.message);
        });
        assert.equal(await results.count(),4);
        const destination = new URL(await first.locator('.related-link').getAttribute('href'));
        assert.equal(destination.hash,'#recipe-preview');
        assert.equal(destination.searchParams.get('url'),cards[0].url);
        assert.equal(destination.searchParams.get('viewer_user_id'),new URL(page.url()).searchParams.get('viewer_user_id'));
        await first.locator('summary').click();
        await first.getByText('62 / 100').waitFor();
        await first.getByText('Missing information').waitFor();
        await first.locator('summary').click();
        const heart = first.locator('[data-recipe-favorite]');
        await heart.click();
        await first.locator('[aria-pressed=true]:enabled').waitFor();
        const more = first.getByRole('button',{name:/More actions/});
        const menu = first.getByRole('menu');
        await more.press('ArrowDown');
        await menu.waitFor();
        await page.keyboard.press('Escape');
        await menu.waitFor({state:'hidden'});
        await related.getByRole('button',{name:/View All/}).click();
        assert.equal(await results.count(),5);
        await results.last().scrollIntoViewIfNeeded();
        await results.last().getByText('Confirmed conflict').waitFor();
        await related.getByText('Show less').click();
        const tabs = related.getByRole('tab');
        const position = () => related.evaluate(async section => {
            await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
            return {
                scroll:document.getElementById('appContent').scrollTop,
                tabs:section.querySelector('.related-tabs').getBoundingClientRect().top,
                results:section.querySelector('.related-panel').getBoundingClientRect().top,
            };
        });
        async function checkTabPosition(width) {
            // Exercise changes in heading controls as well as the last, empty
            // tab which would otherwise force the scroll container upward.
            const initial = await position();
            for (const index of [1,2,3,0]) {
                const tab = tabs.nth(index);
                if (width < 600) await tab.tap();
                else await tab.click();
                assert.equal(await tab.getAttribute('aria-selected'),'true');
                assert.equal(await results.count(),[4,2,2,0][index]);
                if (index===3) await related.getByText('No linked recipes yet').waitFor();
                const current = await position();
                for (const key of Object.keys(initial)) {
                    assert(Math.abs(current[key]-initial[key])<=1,
                        `${width}px tab ${index} moved ${key} from ${initial[key]} to ${current[key]}`);
                }
            }
        }
        await tabs.first().press('ArrowRight');
        assert.equal(await results.count(),2);
        assert.equal(await related.locator('.related-score').count(),0);
        await tabs.nth(2).click();
        await related.locator('select').selectOption('Entrees');
        assert.equal(await results.count(),2);
        await first.getByText(/18.80 USD/).waitFor();
        await tabs.first().click();
        assert.equal(await heart.getAttribute('aria-pressed'),'true');
        assert.equal(requests,1);
        // Collapsing a list and visiting an empty tab keep the same scoped selection.
        const bulk = related.locator('.rl-bulk');
        await related.locator('.related-select').click();
        await first.locator('.related-link').click();
        await related.getByRole('button',{name:/View All/}).click();
        assert.equal(await related.locator('[data-recipe-batch-select]:checked').count(),1);
        await results.last().locator('.related-link').click();
        await related.getByText('Show less').click();
        assert.match(await bulk.locator('strong').textContent(),/2 selected.*1 outside view/);
        await tabs.nth(3).click();
        assert.equal(await results.count(),0);
        assert.match(await bulk.locator('strong').textContent(),/2 selected.*2 in other tabs/);
        await tabs.first().click();
        await bulk.locator('[data-action=cancel]').click();
        assert.ok(await bulk.isHidden());
        for (const theme of ['dark','light']) {
            await page.evaluate(theme=>document.documentElement.dataset.publicAuthTheme=theme,theme);
            for (const width of [1920,1440,1366,1024,768,430,390,375,320]) {
                await page.setViewportSize({width,height:width<600?844:900});
                await scrollRelated();
                await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
                if (theme==='dark' && [320,390,430,1440].includes(width)) {
                    await checkTabPosition(width);
                    if (width===390) {
                        await page.locator('#appContent').evaluate(el=>{ el.scrollTop -= 195; });
                        await checkTabPosition(width);
                        await scrollRelated();
                    }
                }
                assert(await related.evaluate(el=>el.scrollWidth<=el.clientWidth+1 &&
                    [...el.querySelectorAll('.related-card,button')].every(node=>node.getBoundingClientRect().right<=innerWidth+1)),theme+' '+width);
                if (width===1440 || width===390) await shot('related-'+theme+'-'+width);
                if (width===320 || width===390) {
                    await more.tap();
                    await menu.waitFor();
                    const box = await menu.boundingBox();
                    assert(box.x>=0 && box.x+box.width<=width && box.y>=0 && box.y+box.height<=844);
                    await more.tap();
                    await menu.waitFor({state:'hidden'});
                }
            }
        }
        await page.setViewportSize({width:1440,height:900});
        await scrollRelated();
        await first.locator('summary').click();
        assert.equal(await first.getByText('5 / 30').count(),1);
        await first.locator('summary').click();
        const previous=batches;
        await page.evaluate(()=>window.dispatchEvent(new Event('pantry-food-rules')));
        await first.getByText('Possible conflict',{exact:true}).waitFor();
        assert(batches>previous);
        mode='error';
        await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));
        const retry = related.locator('.related-panel > button').filter({hasText:'Retry'});
        await retry.waitFor();
        mode='empty';
        await retry.click();
        await related.getByText('No matching recipes in your library.').waitFor();
        await tabs.nth(2).click();
        await related.getByText(/Link this recipe/).waitFor();
        assert.equal(saves,0);
