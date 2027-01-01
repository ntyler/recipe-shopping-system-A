const {chromium} = require('./queued_playwright.cjs')(process.argv[2]);
const {selectDates} = require('./meal_planner_test_helpers.cjs');
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path');
const base = process.argv[3], cookie = JSON.parse(fs.readFileSync(0, 'utf8'));

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome',headless:true});
    try {
        for (const mobile of [false,true]) {
            const context = await browser.newContext({viewport:mobile?{width:390,height:844}:{width:1440,height:1100},isMobile:mobile,hasTouch:mobile});
            await context.addCookies([cookie]);
            const page = await context.newPage(), errors = [], writes = [];
            page.on('pageerror', error=>errors.push(error.message));
            page.on('request', request=>{if(['POST','PATCH','DELETE'].includes(request.method())) writes.push(request);});
            await page.goto(base+'/editor-qa');
            const dialog=page.locator('#mealPlannerDialog'), shared=dialog.locator('[data-meal-shared-form]');
            const row=i=>dialog.locator('[data-meal-editor]').nth(i);
            const payloads=()=>dialog.evaluate(el=>el.mealPlanScheduleState.entries.map(entry=>MealPlanSchedule.payload(mealPlannerRecipeDraft(el.mealPlanScheduleState,entry))));
            const open=async()=>{
                await page.getByRole('button',{name:'Add Meals',exact:true}).click();
                await page.waitForFunction(()=>!document.getElementById('mealPlannerDialog').mealPlanScheduleState.panel.ui.loading);
            };
            const add=async recipe=>{await dialog.locator('[data-meal-editor-add]').click();await dialog.locator('[data-meal-editor]').last().locator('[name="recipe_url"]').selectOption(recipe);};
            const save=async method=>{
                const response=page.waitForResponse(r=>r.request().method()===method&&r.url().includes('/api/meal-plan/'));
                await dialog.locator('[data-meal-batch-save]').click();
                const result=await(await response).json();assert.equal(result.ok,true,JSON.stringify(result));
                await dialog.waitFor({state:'hidden'});return result;
            };
            const detail=async id=>(await context.request.get(base+'/api/meal-plan/plans/'+id)).json();
            let opens = 0;
            const reopen=async(planId,wait=true)=>{
                await page.locator('#plannerMealsPanel').evaluate(async el=>{el.innerHTML=await(await fetch('/editor-qa/plan-cards')).text();});
                const trigger=page.locator(`[data-meal-card-actions-toggle][data-plan-id="${planId}"]`).filter({hasText:''});
                const target=trigger.nth(opens++ % await trigger.count());
                await target.scrollIntoViewIfNeeded();
                await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
                if(mobile) await target.tap(); else await target.click();
                const menu=page.locator('[data-meal-card-menu]').filter({visible:true});
                if(!mobile) {
                    await menu.getByRole('button',{name:'Edit entire meal plan',exact:true}).evaluate(el=>el.focus({preventScroll:true}));
                    const preview = await menu.evaluate((el,id)=>({
                        count:[...document.querySelectorAll('[data-meal-plan-group-id].is-edit-preview')].filter(c=>c.dataset.mealPlanGroupId===id).length,
                        pointer:el.mealPreviewPointer?.dataset.mealActionPreview,
                        focus:el.mealPreviewFocus?.dataset.mealActionPreview,
                        active:document.activeElement.dataset.mealActionPreview,
                        previewCards:el.mealActionPreviewCards?.length,
                        open:el.matches(':popover-open')
                    }),planId);
                    assert.equal(preview.count,4,JSON.stringify(preview));
                }
                await menu.getByRole('button',{name:'Edit entire meal plan',exact:true}).click();
                if(!wait)return;
                await page.waitForFunction(()=>document.getElementById('mealPlannerDialog').mealPlanScheduleState.planEdit?.ready);
                assert.equal(await dialog.locator('#mealPlannerDialogTitle').textContent(),'Edit entire meal plan');
                assert.equal(await dialog.locator('[data-meal-batch-save]').textContent(),'Save Changes');
            };
            const dates=mobile?['2026-11-09','2026-11-20']:['2026-10-05','2026-10-16'];
            await open();await row(0).locator('[name="recipe_url"]').selectOption('recipe://soup');
            await selectDates(shared,dates);await add('recipe://bread');
            await row(0).locator('[data-meal-yield-scale="2"]').click();
            await dialog.evaluate(el=>{
                const panel=el.mealPlanScheduleState.panel;
                MealPlanSchedule.setMealNotes(panel.draft,panel.draft.selectedDates[1],'dinner','Use the freezer portion');
                panel.draft.prepSteps=[{date:panel.draft.selectedDates[0],instruction:'Prepare together'}];
                panel.render();
            });
            const before=await payloads(), created=await save('POST'), id=created.plan.id;
            assert.equal(new Set(created.meals.map(m=>m.plan_id)).size,1);
            assert.equal(created.batches[0].planned_yield,8);
            const original=await detail(id);
            // Same recipes and dates saved at lunch are a separate plan.
            await open();await row(0).locator('[name="recipe_url"]').selectOption('recipe://soup');await selectDates(shared,dates);await add('recipe://bread');
            await dialog.evaluate(el=>{const panel=el.mealPlanScheduleState.panel;MealPlanSchedule.setMeals(panel.draft,['lunch']);panel.render();});
            const separate=await save('POST'), otherBefore=await detail(separate.plan.id);
            assert.notEqual(id,separate.plan.id);
            await reopen(id);
            assert.deepEqual(await payloads(),before,'Complete schedule, portions, notes and prep tasks reopen');
            assert.equal(await row(0).locator('[data-meal-table-yield]').inputValue(),'8');
            assert.equal(await row(1).locator('[name="recipe_url"]').inputValue(),'recipe://bread');
            const writeCount=writes.length;
            await row(0).locator('[data-meal-yield-scale="3"]').click();
            await dialog.getByRole('button',{name:'Cancel',exact:true}).click();
            assert.equal(writes.length,writeCount);assert.deepEqual(await detail(id),original);
            await reopen(id);
            await row(0).locator('[data-meal-yield-scale="3"]').click();
            await dialog.locator('[data-meal-shared-portions-auto]').click();
            await dialog.evaluate(el=>{el.scrollTop=0;});
            assert(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
            const dir=process.env.AI_PANTRY_BROWSER_ARTIFACTS;
            if(dir){fs.mkdirSync(dir,{recursive:true});await page.screenshot({path:path.join(dir,`saved-plan-${mobile?'mobile':'desktop'}.png`)});}
            const updated=await save('PATCH');
            assert.equal(updated.plan.id,id);assert.equal(updated.plan.created_at,created.plan.created_at);
            assert.equal(updated.batches[0].planned_yield,12);
            assert.deepEqual(updated.batches.map(b=>b.id),created.batches.map(b=>b.id));
            assert.deepEqual(updated.batches.flatMap(b=>b.allocations.map(m=>m.id)).sort(),created.meals.map(m=>m.id).sort());
            assert.deepEqual(await detail(separate.plan.id),otherBefore);
            await reopen(id);await save('PATCH');
            assert.deepEqual(await detail(id),updated,'Repeated save does not duplicate or change the plan');
            // A later individual edit invalidates the snapshot and is restored from saved meals.
            const meal=updated.batches[1].allocations[1];
            const adjusted=await context.request.patch(base+'/api/meal-plan/'+meal.id,{data:{planned_servings:3.5,prep_notes:'Changed separately'}});
            assert(adjusted.ok());
            await reopen(id);
            assert((await payloads())[1].allocations.some(m=>m.prep_notes==='Changed separately'&&m.planned_servings===3.5));
            await save('PATCH');
            assert.deepEqual(await detail(separate.plan.id),otherBefore);
            // Family mode and per-day adjustments also round-trip, including archived people.
            const member=(await(await context.request.post(base+'/api/meal-plan/members',{data:{name:mobile?'Mobile eater':'Desktop eater'}})).json()).member;
            await open();await row(0).locator('[name="recipe_url"]').selectOption('recipe://rice');
            const familyDates=mobile?['2026-12-07','2026-12-18']:['2026-12-01','2026-12-11'];
            await selectDates(shared,familyDates);
            await dialog.evaluate((el,memberId)=>{
                const panel=el.mealPlanScheduleState.panel;
                MealPlanSchedule.setMeals(panel.draft,['breakfast','snack']);
                MealPlanSchedule.setPortionMode(panel.draft,'family');
                panel.draft.members.forEach(member=>MealPlanSchedule.MEAL_TYPES.forEach(meal=>MealPlanSchedule.setFamilyDefault(panel.draft,member.id,meal,{enabled:member.id===memberId,servings:0.5})));
                MealPlanSchedule.setDayFamily(panel.draft,panel.draft.selectedDates[1],memberId,'snack',{enabled:true,servings:1.5});
                panel.render();
            },member.id);
            const familyBefore=await payloads(), family=await save('POST');
            await reopen(family.plan.id);assert.deepEqual(await payloads(),familyBefore);
            await save('PATCH');
            const archived=await context.request.patch(base+'/api/meal-plan/members/'+member.id,{data:{archived:true}});assert(archived.ok());
            await reopen(family.plan.id);
            assert.deepEqual((await payloads())[0].allocations.map(m=>m.member_portions),familyBefore[0].allocations.map(m=>m.member_portions));
            await save('PATCH');
            const planRoute='**/api/meal-plan/plans/'+family.plan.id;
            let fail=true;
            await page.route(planRoute,route=>{
                if(fail){fail=false;return route.fulfill({status:503,contentType:'application/json',body:JSON.stringify({ok:false,error:'Temporary load failure'})});}
                return route.continue();
            });
            await reopen(family.plan.id,false);
            await dialog.locator('[data-meal-edit-retry]').waitFor({state:'visible'});
            assert(await dialog.locator('[data-meal-batch-save]').isDisabled());
            await dialog.locator('[data-meal-edit-retry]').click();
            await page.waitForFunction(()=>document.getElementById('mealPlannerDialog').mealPlanScheduleState.planEdit?.ready);
            await dialog.getByRole('button',{name:'Cancel',exact:true}).click();
            await page.unroute(planRoute);
            let release, arrived;
            const blocked=new Promise(resolve=>release=resolve), requested=new Promise(resolve=>arrived=resolve);
            await page.route(planRoute,async route=>{arrived();await blocked;await route.continue().catch(()=>{});});
            await reopen(family.plan.id,false);await requested;
            await page.keyboard.press('Escape');await dialog.waitFor({state:'hidden'});
            await open();release();
            assert.equal(await dialog.locator('#mealPlannerDialogTitle').textContent(),'Add Meals');
            assert.equal(await row(0).locator('[name="recipe_url"]').inputValue(),'');
            await dialog.getByRole('button',{name:'Cancel',exact:true}).click();
            assert.deepEqual(errors,[]);await context.close();
        }
        console.log('PASS: whole-plan identity, restore across weeks, yields/portions, family adjustments, Cancel, repeat save, separate-plan isolation, failed loads and loading cancellation on desktop/mobile');
    } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
