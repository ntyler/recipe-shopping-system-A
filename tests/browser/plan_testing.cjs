const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require('node:assert/strict');
const fs = require('node:fs');
const cookie = JSON.parse(fs.readFileSync(0, 'utf8'));
const base = process.argv[2];
(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome'});
    try {
        const page = await browser.newPage({viewport:{width:1500,height:970},reducedMotion:'reduce'});
        page.setDefaultTimeout(12000);
        const errors = [];
        page.on('pageerror', err => errors.push(err.message));
        await page.context().addCookies([{...cookie,url:base}]);
        await page.route('**/*', route => {
            const url = new URL(route.request().url());
            if (url.origin !== base || url.pathname === '/static/js/firebase-auth.js')
                return route.fulfill({contentType:'text/javascript',body:''});
            return route.continue();
        });
        const root = page.locator('#planTester');
        const badge = page.locator('[data-pt-badge]');
        const plan = root.getByLabel('Test application as');
        const mode = root.getByRole('combobox',{name:'Simulated usage'});
        const apply = root.getByRole('button',{name:'Apply testing plan'});
        const status = root.locator('[data-pt-current]');
        const shots = process.env.RECIPE_SCREENSHOTS;
        const capture = async name => {
            if (!shots) return;
            fs.mkdirSync(shots,{recursive:true});
            await page.screenshot({path:shots+'/'+name+'.png'});
        };
        await page.goto(base+'/#subscriptionPlans');
        await status.getByText('Admin Unlimited',{exact:true}).waitFor();
        assert.equal(await plan.inputValue(),'admin_unlimited');
        assert(await apply.isDisabled());
        await capture('unlimited');
        await plan.selectOption('free');
        await root.locator('summary').click();
        await mode.selectOption('100');
        await page.evaluate(() => window.aiPantryTheme.setPreference('dark'));
        await capture('before-apply');
        await apply.click();
        await status.getByText('Testing Free · Simulated').waitFor();
        assert(await root.getByText('0 of 5 left').isVisible());
        await page.evaluate(() => window.openRecipeDiscovery());
        await page.locator('#recipeDiscovery[open]').waitFor();
        assert(await page.locator('[data-rd="focus"]').isDisabled());
        assert.equal(await page.locator('[data-rd="local"]').getAttribute('aria-pressed'), 'true');
        await page.keyboard.press('Escape');
        await page.goto(base+'/#mealPlannerPage');
        await page.locator('.meal-shopping-plan-action[data-plan-locked]').waitFor({state:'attached'});
        await page.goto(base+'/#subscriptionPlans');
        await page.reload();
        await badge.getByText('Testing Free').waitFor();
        await root.locator('summary').click();
        await mode.selectOption('custom');
        await root.getByLabel('Imports used').fill('3');
        await apply.click();
        await root.getByText('2 of 5 left').waitFor();
        await page.evaluate(() => window.aiPantryTheme.setPreference('dark'));
        await capture('simulate');
        for (const width of [390,320]) {
            await page.setViewportSize({width,height:890});
            await root.scrollIntoViewIfNeeded();
            assert(await root.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
            await page.locator('#appProfileMenuTrigger').click();
            await page.locator('.app-mobile-actions [data-pt-badge]').waitFor();
            assert(await badge.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
            await capture('mobile-'+width);
            await page.keyboard.press('Escape');
        }
        await root.locator('[data-pt-reset]').click();
        await status.getByText('Testing Free',{exact:true}).waitFor();
        await plan.selectOption('pro');
        await apply.click();
        await page.locator('#appProfileMenuTrigger').click();
        await badge.getByText('Testing Pro').waitFor();
        await badge.click();
        await page.locator('#ptQuick [data-pt-restore]').click();
        await status.getByText('Admin Unlimited',{exact:true}).waitFor();
        await page.setViewportSize({width:1500,height:970});
        await page.locator('#subscriptionPlans .plans-heading a').click();
        const usage = page.locator('#settingsUsageBillingPanel');
        await usage.getByText('Actual activity this month').waitFor();
        assert.equal(await usage.locator('.pt-meters b').getByText('∞ Unlimited').count(),4);
        assert(await usage.locator('.settings-summary-grid').getByText('0 tokens',{exact:true}).isVisible());
        await capture('actual');
        await page.goto(base+'/#settingsUserManagementPanel');
        const panel = page.locator('#settingsUserManagementPanel');
        const target = panel.locator('tbody tr').filter({hasText:'Avery Wells'});
        for (const action of ['Grant plan testing','Revoke plan testing']) {
            await target.getByRole('button', {name:'Actions for Avery Wells'}).click();
            await panel.locator('[popover]').getByText(action,{exact:true}).click();
            const confirm = panel.locator('[data-confirm]');
            const submit = confirm.locator('[type=submit]');
            assert(await submit.isDisabled());
            await confirm.locator('textarea').fill('Test plan controls');
            await submit.click();
            await confirm.waitFor({state:'hidden'});
            await target.getByText('Admin Unlimited',{exact:true}).waitFor({
                state: action.startsWith('Grant') ? 'visible' : 'hidden'
            });
        }
        console.log(JSON.stringify({errors}));
    } finally { await browser.close(); }
})().catch(err => { console.error(err); process.exitCode=1; });
