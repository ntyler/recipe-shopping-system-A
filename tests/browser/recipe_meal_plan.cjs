        page.setDefaultTimeout(8000);
        const shot = async name => {
            if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({animations:'disabled',path:process.env.RECIPE_SCREENSHOTS+'/'+name+'.png'});
        };
        await page.route('**/static/js/firebase-auth.js', route => route.fulfill({body:''}));
        await page.route('**/static/meal-preview.png', route => route.fulfill(process.env.RECIPE_VIEWER_SAMPLE
            ? {path:process.env.RECIPE_VIEWER_SAMPLE}
            : {contentType:'image/svg+xml', body:'<svg xmlns="http://www.w3.org/2000/svg" width="300" height="200"/>'}));
        const plans = [];
        await page.route('**/api/meal-plan/members', route => route.fulfill({json:{ok:true,members:[{id:'one',name:'Alex'}]}}));
        await page.route('**/api/meal-plan/batches', route => {
            plans.push(route.request().postDataJSON());
            return route.fulfill({json:{ok:true}});
        });
        page.on('console', message => {
            if (['warning','error'].includes(message.type())) errors.push(message.text());
        });
        await page.goto(base+'/test-quick-edit#recipe-preview');
        await ready();
        assert.match(await page.title(), /Aguadito de Pollo/);
        assert.equal(new URL(page.url()).pathname, '/recipe/edit');
        assert.equal(await page.locator('vite-error-overlay, nextjs-portal').count(), 0);
        const trigger = preview.getByRole('button',{name:'Add to Meal Plan',exact:true});
        const initialDate = await preview.locator('.reading-plan input[type=date]').inputValue();
        const plan = page.getByRole('dialog',{name:'Add to Meal Plan'});
        const summary = plan.locator('[data-schedule-summary] strong');
        const field = name => plan.locator('[data-schedule-field="'+name+'"]');
        const showPlan = async () => {
            await trigger.click();
            await plan.locator('[data-schedule-submit]:enabled').waitFor();
            assert(await plan.evaluate(el => el.matches(':modal')));
            assert(await plan.getByText('Aguadito de Pollo').isVisible());
        };
        await showPlan();
        assert.equal(await field('single-date').inputValue(),initialDate);
        assert.equal(await field('household').count(),1);
        assert.equal(await field('day-household').count(),0);
        assert.equal(await field('meal').count(),4);
        assert.equal(await summary.innerText(),'1 day · 1 meal · 4 servings');
        await page.mouse.move(0,0);
        await shot('desktop');
        await click('Increase Dinner servings',plan);
        assert.match(await summary.innerText(),/4½ servings/);
        await page.keyboard.press('Escape');
        await plan.waitFor({state:'hidden'});
        assert(await trigger.evaluate(el => el === document.activeElement));
        assert.equal(plans.length,0);
        await render('Quick Edit');
        const before = await snapshot();
        await showPlan();
        assert.equal(await field('household').inputValue(),'4.5');
        await click('Decrease Dinner servings',plan);
        for (const width of [320,390,768,1366]) {
            await page.setViewportSize({width,height:width===320?640:844});
            const box = await plan.boundingBox();
            assert(box.x>=0 && box.x+box.width<=width && box.y>=0 && box.y+box.height<=(width===320?640:844));
            assert(await plan.locator('form').evaluate(el => el.scrollWidth<=el.clientWidth));
            const submit = await plan.locator('[data-schedule-submit]').boundingBox();
            assert(submit.y >= box.y && submit.y + submit.height <= box.y + box.height);
            if (width===390) await shot('mobile');
            if (width===768) {
                await page.evaluate(()=>document.documentElement.dataset.publicAuthTheme='light');
                await shot('light');
                await page.evaluate(()=>document.documentElement.dataset.publicAuthTheme='dark');
            }
        }
        await click('By family member',plan);
        await field('family').waitFor();
        await click('Household total',plan);
        await click('Select days',plan);
        assert.equal(await plan.locator('[data-schedule-action=date]').count(),42);
        await shot('calendar');
        await click('Date range',plan);
        const offsetDate = days => new Date(Date.parse(initialDate) + days * 86400000).toISOString().slice(0,10);
        await field('start-date').fill(offsetDate(1));
        await field('end-date').fill(offsetDate(2));
        await plan.locator('.meal-schedule-day').first().locator('summary').click();
        await field('day-household').first().fill('3');
        assert.equal(await summary.innerText(),'2 days · 2 meals · 7 servings');
        assert.equal(await plan.locator('[data-schedule-section=members] summary svg').count(),1);
        await shot('range');
        await click('One day',plan);
        await plan.locator('[data-schedule-section=notes] summary').click();
        await field('notes').fill('Make ahead');
        await field('day-notes').fill('Pack separately');
        await plan.getByLabel('Lunch',{exact:true}).check();
        await click('Add 2 meals',plan);
        await plan.waitFor({state:'hidden'});
        assert.equal(plans.length,1);
        assert.equal(plans[0].prep_notes,'Make ahead');
        assert.deepEqual(plans[0].allocations.map(a=>[a.meal_type,a.planned_servings,a.prep_notes]),
            [['lunch',4,'Pack separately'],['dinner',4,'Pack separately']]);
        assert.deepEqual(await snapshot(),before);
        assert.equal(saves,0);
        await preview.locator('#reading-portions').fill('6');
        await preview.locator('.reading-plan select').selectOption('breakfast');
        await showPlan();
        assert.equal(await field('household').inputValue(),'6');
        assert(await plan.getByLabel('Breakfast',{exact:true}).isChecked());
        await click('Cancel',plan);
        await plan.waitFor({state:'hidden'});
        await showPlan();
        await page.mouse.click(4,4);
        await plan.waitFor({state:'hidden'});
        assert.equal(plans.length,1);
