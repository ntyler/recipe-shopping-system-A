"""Check the reading position during real Quick Edit transitions, including intermediate paints."""
from test_recipe_preview_quick_edit import run_quick_edit


READING = r"""
        page.setDefaultTimeout(12000);
        const header = preview.locator('.recipe-preview-heading');
        const panel = page.locator('#appContent');
        const ingredient = '.recipe-preview-ingredients > ul > li:nth-child(3)';
        const equipment = '.recipe-preview-equipment > ul > li:first-child';
        const step = '.recipe-preview-instructions > ol > li:nth-child(2)';
        const nutrition = '.recipe-preview-nutrition h2';
        const frames = () => page.evaluate(() => new Promise(resolve =>
            requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
        await page.setViewportSize({width:393,height:852});
        await frames();
        const read = async selector => {
            await panel.evaluate((el,selector) => {
                const page = el.querySelector('#recipePreviewPage');
                el.scrollTop += page.querySelector(selector).getBoundingClientRect().top
                    - el.getBoundingClientRect().top - page.querySelector('.reading-nav').offsetHeight - 21;
            }, selector);
            await frames();
        };
        const track = async (selector, act) => {
            const probe = await panel.evaluateHandle((el, selector) => {
                const page = el.querySelector('#recipePreviewPage');
                const bar = page.querySelector('.reading-nav');
                const y = () => page.querySelector(selector).getBoundingClientRect().top - bar.getBoundingClientRect().bottom;
                const initial = y();
                let drift = 0, minScroll = el.scrollTop, frame;
                function sample() {
                    minScroll = Math.min(el.scrollTop, minScroll);
                    drift = Math.max(drift, Math.abs(y() - initial));
                    frame = requestAnimationFrame(sample);
                }
                sample();
                return () => {
                    cancelAnimationFrame(frame);
                    return {initial, drift, minScroll, final:y()};
                };
            }, selector);
            await act();
            await frames();
            const result = await probe.evaluate(stop => stop());
            await probe.dispose();
            assert(result.minScroll > 0 && result.drift <= 5, selector + JSON.stringify(result));
        };
        const toolbar = async name => {
            // The toolbar now scrolls away. Exercise its handler without Playwright
            // scrolling it back into view before we measure the transition.
            await header.getByRole('button', {name, exact:true}).evaluate(button => button.click());
        };
        const transition = async name => {
            const response = page.waitForResponse(r => r.url() === base+'/api/recipe_preview');
            await toolbar(name);
            if (name === 'Save Changes') await click('Save Without PDF',page);
            assert((await response).ok());
            await ready();
        };
"""


def test_preview_reading_position_enter_cancel_and_save(monkeypatch, tmp_path):
    saved = run_quick_edit(monkeypatch, tmp_path, READING + r"""
        await read(equipment);
        await track(equipment, async () => {
            await click('Edit equipment image', row('equipment'));
            await click('Close',dialog);
            assert(await row('equipment').getByRole('button',{name:'Edit equipment image'})
                .evaluate(button => document.activeElement === button));
            await click('Edit Equipment', row('equipment'));
            await dialog.getByRole('combobox',{name:'Equipment',exact:true}).fill('Draft oven');
            await render('Done',dialog);
        });
        await read(equipment);
        await track(equipment, () => transition('Cancel'));
        assert.doesNotMatch(await preview.locator(equipment).innerText(), /Draft oven/);
        assert.equal(await snapshot(), draft);
        for (const selector of [ingredient, equipment, step, nutrition, ingredient]) {
            await read(selector);
            await track(selector, () => transition('Quick Edit'));
            if (selector === nutrition) {
                await click('Edit Protein');
                await preview.locator('.quick-nutrient-editor input').fill('6');
                await render('Whole recipe');
                await read(nutrition);
                await track(nutrition, () => render('Per serving'));
            }
            await track(selector, () => transition('Cancel'));
        }
        await transition('Quick Edit');
        await click('Edit ingredient', row('ingredient', 2));
        await dialog.locator('[name=quantity]').fill('5');
        await render('Done',dialog);
        await read(ingredient);
        await track(ingredient, () => transition('Save Changes'));
        // The preview was at 2× before editing the original quantity.
        assert.match(await preview.locator(ingredient).innerText(), /10 cups?\s+sugar/);
        assert.equal(saves, 1);
        assert(await header.getByRole('button',{name:'Quick Edit',exact:true}).evaluate(el => el === document.activeElement));
        await panel.evaluate(el => { el.scrollTop = 0; });
        await frames();
        await transition('Quick Edit');
        await transition('Cancel');
        assert.equal(await panel.evaluate(el => el.scrollTop), 0);
    """, nutrition={
        "serving_basis":"per serving", "calories":"240 kcal", "protein":"4 g",
        "saturated_fat":"7 g", "fiber":"2 g", "sodium":"330 mg",
    })
    assert saved["ingredients"][2]["quantity"] == "5"


def test_preview_position_during_delayed_response_and_failed_save(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, READING + r"""
        let hold;
        const pending = new Promise(resolve => { hold = resolve; });
        await page.route(base+'/api/recipe_preview',hold,{times:1});
        await read(ingredient);
        await toolbar('Cancel');
        const delayed = await pending;
        await read(step);
        await track(step, async () => {
            await delayed.continue();
            await ready();
        });
        await track(step, () => transition('Quick Edit'));
        await page.route(base+'/api/recipe',route =>
            route.fulfill({status:500, json:{ok:false,error:'Save unavailable'}}),{times:1});
        await track(step, async () => {
            await toolbar('Save Changes');
            await click('Save Without PDF',page);
            await preview.locator('#recipePreviewStatus.is-error').waitFor();
            assert(await header.getByRole('button',{name:'Save Changes'}).isEnabled());
        });
        await click('Edit Instruction 2',row('step',1));
        const text = row('step',1).locator('textarea.quick-inline');
        await text.fill('Whisk until smooth.');
        await text.press('Tab');
        await read(step);
        await track(step, () => transition('Save Changes'));
        assert.match(await preview.locator(step).innerText(), /Whisk until smooth/);
        // The columns stack in Quick Edit on tablets and stay side by side on desktop.
        for (const width of [768, 1440]) {
            await page.setViewportSize({width, height:760});
            await frames();
            await read(equipment);
            await track(equipment, () => transition('Quick Edit'));
            await track(equipment, () => transition('Cancel'));
        }
    """, instructions=[{"instruction":f"Mix ingredients for step {i}.", "instruction_id":f"step-{i}"}
                       for i in range(1, 13)])


def test_preview_position_when_rows_move_or_disappear(monkeypatch, tmp_path):
    run_quick_edit(monkeypatch, tmp_path, READING + r"""
        await read(ingredient);
        const top = async index => (await row('ingredient',index).boundingBox()).y;
        const start = await top(2);
        await render('Move ingredient down',row('ingredient',2));
        await frames();
        assert.match(await row('ingredient',3).innerText(), /sugar/);
        assert(Math.abs(await top(3) - start) <= 5, 'Follow the reordered ingredient');
        page.once('dialog', d => d.accept());
        await render('Delete ingredient',row('ingredient',3));
        await frames();
        assert.match(await row('ingredient',3).innerText(), /kosher salt/);
        assert(Math.abs(await top(3) - start) <= 5, 'Fall back to the following ingredient');

        const bundle = '.recipe-preview-ingredients details[data-preview-choice]';
        await preview.locator(bundle).first().locator('summary').click();
        await read(bundle + ' summary');
        await track(bundle + ' summary', () => transition('Cancel'));
        assert(await preview.locator(bundle).first().evaluate(details => details.open));
        assert.equal(await snapshot(), draft);
        assert.equal(saves, 0);
    """)
