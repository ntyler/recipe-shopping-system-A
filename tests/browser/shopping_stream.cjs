const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require('node:assert/strict');
const cookie = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome'});
    try {
        const page = await browser.newPage({viewport:{width:390, height:844}, isMobile:true, hasTouch:true});
        await page.context().addCookies([{...cookie, url:base}]);
        const errors = [];
        page.on('pageerror', error => errors.push(error.message));
        await page.route('**/*', route => new URL(route.request().url()).origin === base ?
            route.continue() : route.fulfill({body:''}));
        let resume;
        const hold = new Promise(resolve => {resume = resolve;});
        await page.route('**/sections/recipe-view?view=amounts', async route => {
            await hold;
            await route.continue();
        });
        await page.goto(base + '/shopping-lists', {waitUntil:'domcontentloaded'});
        const search = page.locator('.sl-filter input');
        const groups = page.locator('#sectionView .sl-block');
        await groups.first().waitFor();
        const sidebar = page.locator('[data-shopping-stores] store-logo[brand=aldi] img');
        const column = groups.first().locator('.item-store-price-header[data-store-key=aldi] img');
        await sidebar.evaluate(img=>img.decode());
        await column.first().evaluate(img=>img.decode());
        assert.equal(await sidebar.getAttribute('src'), await column.first().getAttribute('src'));
        assert.equal(new URL(await sidebar.getAttribute('src'), base).pathname, '/static/images/stores/aldi.svg');
        await search.fill('Entry 109');
        await groups.first().getByRole('checkbox').first().check();
        assert.equal(await groups.count(), 1);
        await search.clear();
        resume();
        await page.locator('#sectionView .sl-results[aria-busy=false]').waitFor();
        assert.equal(await groups.count(), 111);
        await page.locator('.sl-display label:not([hidden]) select').selectOption('50');
        await page.locator('#sectionView .sl-results[aria-busy=false]').waitFor();
        assert.equal(await groups.count(), 50);
        assert.deepEqual(await page.evaluate(() => checkedShoppingItemsForPantry().map(item=>item.name)), ['Entry 109']);
        await page.locator('#storeViewBtn').click();
        await page.locator('#storeView .sl-block').first().waitFor();
        await page.locator('#sectionViewBtn').click();
        await search.fill('Entry 109');
        await page.reload({waitUntil:'domcontentloaded'});
        await groups.first().waitFor();
        assert.equal(await search.inputValue(), 'Entry 109');
        assert(await groups.first().getByRole('checkbox').first().isChecked());
        assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth > innerWidth), false);
        await page.locator('#recipeViewBtn').click();
        const badge = page.locator('#recipeView .menu-recipe-status-generated');
        const actions = page.getByRole('button', {name:'View actions', exact:true});
        const hideBadges = page.getByRole('button', {name:'Hide AI-Inferred Recipe badges', exact:true});
        await badge.waitFor({state:'attached'});
        assert.ok(await badge.isHidden());
        await actions.click();
        assert.equal(await hideBadges.count(), 0);
        await page.evaluate(() => setRecipeBadgesHidden(false));
        await page.keyboard.press('Escape');
        await badge.waitFor();
        await page.setViewportSize({width:1440, height:900});
        await page.reload();
        await badge.waitFor();
        await actions.click();
        await page.evaluate(() => setRecipeBadgesHidden(true));
        assert.ok(await badge.isHidden());
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})();
