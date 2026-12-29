// Runs in the existing Quick Edit fixture with a real unsaved description.
const assert = require('node:assert/strict');

module.exports = async function testReading({page, preview, render, click, base, snapshot, draft}) {
    page.setDefaultTimeout(9000);
    await page.emulateMedia({reducedMotion:'reduce'});
    await render('Cancel');
    const find = selector => preview.locator(selector);
    const content = page.locator('#appContent');
    const nextPaint = () => page.evaluate(() => new Promise(resolve =>
        requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
    const setNumber = async (selector,value) => {
        const response = page.waitForResponse(r=>r.url() === base+'/api/recipe_preview');
        await find(selector).fill(value);
        await find(selector).press('Tab');
        assert((await response).ok());
        await find('.recipe-preview-card[aria-busy=false]').waitFor();
    };
    await setNumber('#recipePreviewScale','0.75');
    assert.equal(parseFloat(await find('#recipePreviewServings').inputValue()),9);
    await setNumber('#recipePreviewServings','18');
    assert.equal(await find('#recipePreviewScale').inputValue(),'1.5');
    await render('1x');
    assert.equal(await find('#recipePreviewServings').inputValue(),'12');
    assert.equal(await find('#reading-portions').inputValue(),'12');
    const checklist = find('.recipe-preview-equipment .recipe-task-check').first();
    await checklist.check();
    const changes = find('[data-preview-option]');
    for (const width of [1920,1600,1440,1366,1280,1024,768,430,390,375,360,320]) {
        await page.setViewportSize({width,height:width===320?568:900});
        await nextPaint();
        assert(await content.evaluate(node=>node.scrollWidth<=node.clientWidth+1),'overflow at '+width);
        assert.equal(await find('.reading-lower > section').count(),4);
        assert.equal(await find('.recipe-preview-columns > section').count(),3);
        const columns = selector => find(selector).evaluate(node =>
            getComputedStyle(node).gridTemplateColumns.split(' ').length);
        assert.equal(await columns('.recipe-preview-columns'),width >= 1280 ? 3 : width >= 768 ? 2 : 1);
        assert.equal(await columns('.reading-lower'),width >= 1600 ? 3 : width >= 768 ? 2 : 1);
        assert(Math.abs((await find('.reading-related').boundingBox()).width-(await find('.reading-lower').boundingBox()).width)<1);
        assert.equal(await find('#recipePreviewScale').count(),1);
        assert(await checklist.isChecked());
        if (width < 768) {
            assert(await page.locator('.reading-mobile-tools .app-global-search').isVisible());
            assert(await page.locator('.reading-mobile-tools .app-mobile-favorites').isVisible());
            assert.equal(await page.locator('.app-mobile-actions .pp-trigger').count(),1);
            assert(await find('.reading-nav > button').isVisible());
        }
    }
    await click('Preview Options');
    assert(await changes.first().isVisible());
    await page.keyboard.press('Escape');
    assert(await changes.first().isHidden());
    await find('.reading-nav > button').click();
    assert(await find('[data-jump=meal-planning]').isVisible());
    assert(await find('[data-jump=related]').isVisible());
    await find('[data-jump="instructions"]').click();
    await nextPaint();
    assert.equal(await find('[aria-current="location"]').getAttribute('data-jump'),'instructions');
    assert((await find('#reading-instructions').boundingBox()).y >=
        (await find('.reading-nav').evaluate(el=>el.getBoundingClientRect().bottom))-1);
    await find('.reading-top').click();
    assert.equal(await content.evaluate(el=>el.scrollTop),0);
    await page.setViewportSize({width:1440,height:900});
    await nextPaint();
    const more = find('.reading-more');
    await more.press('Enter');
    assert(await find('[data-jump=meal-planning]').isVisible());
    assert(await find('[data-jump=related]').isVisible());
    await page.keyboard.press('Escape');
    assert(await find('[data-jump=related]').isHidden());
    assert(await more.evaluate(el=>document.activeElement===el));
    await page.setViewportSize({width:1920,height:1080});
    await nextPaint();
    assert(await page.locator('.app-topbar .app-global-search').isVisible());
    assert.equal(await find('[aria-current="location"]').getAttribute('data-jump'),'overview');
    await find('[data-jump=instructions]').click();
    await nextPaint();
    const position = () => content.evaluate(el=>el.scrollTop);
    const before = await position();
    assert(before > 0);
    await page.locator('.shop-cart').click();
    await page.locator('[data-dock] #shopCart').waitFor();
    await nextPaint();
    assert(await position() > 0);
    assert.equal(await snapshot(),draft);
    await page.keyboard.press('Escape');
    await nextPaint();
    assert(Math.abs(await position() - before) <= 1, 'closing the cart should restore the reading position');
    assert(await checklist.isChecked());
    assert.equal(await snapshot(),draft);
    await find('[data-jump=overview]').click();
    await click('Preview Options');
    await find('[data-preview-option=show_nutrition]').uncheck();
    assert(await find('[data-jump=nutrition]').isHidden());
    await find('[data-preview-option=show_nutrition]').check();
    await page.keyboard.press('Escape');
    await find('.reading-full').click();
    assert.equal(await find('.reading-full').getAttribute('aria-expanded'),'true');
    await find('.reading-checks button:last-child').click();
    await page.locator('dialog[open]').first().waitFor();
    await page.keyboard.press('Escape');
    await page.emulateMedia({media:'print'});
    for (const selector of ['.reading-nav','.reading-adjustments','.reading-checks','.reading-related','.reading-plan']) {
        assert(await find(selector).isHidden(),selector);
    }
    await page.emulateMedia({media:'screen'});
    assert.equal(await snapshot(),draft);
};
