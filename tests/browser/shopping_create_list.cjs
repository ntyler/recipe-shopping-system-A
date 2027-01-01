const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require('node:assert/strict');
const {cookie} = JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL||'chrome'});
    const page = await browser.newPage({viewport:{width:1440,height:900},hasTouch:true,reducedMotion:'reduce'});
    const errors = [];
    page.on('pageerror',error=>errors.push(error.message));
    page.setDefaultTimeout(30000);
    const shot = async name => {
        if (process.env.RECIPE_SCREENSHOTS)
            await page.screenshot({path:require('node:path').join(process.env.RECIPE_SCREENSHOTS,'shopping-create-'+name+'.png')});
    };
    try {
        await page.context().addCookies([{...cookie,url:base}]);
        await page.goto(base+'/shopping-lists',{waitUntil:'domcontentloaded'});
        await page.locator('#sectionView .sl-block').first().waitFor();
        await page.evaluate(()=>window.aiPantryTheme.setPreference('dark'));
        const card = page.locator('#shoppingListsPage').getByRole('button',{name:'Create Shopping List',exact:true});
        const form = page.locator('.sl-create-form:visible');
        const input = form.getByLabel('List name');
        const submit = form.getByRole('button',{name:'Create list',exact:true});
        await card.waitFor();
        await page.evaluate(async () => {
            await document.fonts.ready;
            await Promise.allSettled(document.getAnimations().filter(a=>a instanceof CSSTransition).map(a=>a.finished));
        });
        await shot('desktop');
        await card.click();
        await input.fill('Canceled list');
        await form.getByRole('button',{name:'Cancel'}).click();
        await form.waitFor({state:'hidden'});
        await page.setViewportSize({width:320,height:640});
        await card.locator('svg').waitFor();
        assert.ok(await card.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
        await shot('narrow');
        await page.setViewportSize({width:390,height:844});
        await shot('mobile');
        assert.ok(await page.locator('[data-app-content]').evaluate(el=>el.scrollWidth<=el.clientWidth+1));
        await card.tap();
        await input.waitFor();
        assert.equal(await input.inputValue(),'');
        assert.ok(await form.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
        await shot('dialog');
        await input.fill('   ');
        await submit.click();
        await form.getByText('Enter a list name.').waitFor();
        await input.fill(' weekly ');
        await submit.click();
        await form.getByRole('alert').filter({hasText:'already exists'}).waitFor();
        await input.fill('Weekend groceries');
        await input.press('Enter');
        const cart = page.locator('#shopCart');
        await cart.locator('[name=name]').fill('Pears');
        await cart.locator('[data-le=insert]').click();
        await cart.locator('[data-shop-lines]').getByText('Pears',{exact:true}).waitFor();
        assert.equal(await cart.locator('[data-shop=list] option:checked').innerText(),'Weekend groceries');
        await page.reload({waitUntil:'domcontentloaded'});
        await page.locator('#sectionView').getByText('Onion',{exact:true}).first().waitFor();
        await page.getByRole('button',{name:'Saved meal shopping lists',exact:true}).first().click();
        const saved = page.locator('#mealPlanShoppingListsDialog[open]');
        await saved.locator('[data-shopping-list-id]').filter({hasText:'Weekend groceries'}).click();
        await saved.getByText('Pears',{exact:true}).first().waitFor();
        assert.deepEqual(errors,[]);
        console.log(JSON.stringify({ok:true}));
    } catch (error) {
        await shot('failure');
        throw error;
    } finally {
        await browser.close();
    }
})().catch(error=>{console.error(error);process.exitCode=1;});
