// Measure the shopper's wait, including browser actionability and rendering.
const assert = require('node:assert/strict');

module.exports = async ({page,loc,click,paint}) => {
    await page.waitForFunction(() => window.recipePaint > 0);
    const timings = {firstRecipePaint: await page.evaluate(() => Math.round(window.recipePaint))};
    async function time(name, task) {
        const start = performance.now();
        await task();
        timings[name] = Math.round(performance.now() - start);
    }
    const dock = page.locator('#shoppingReview[open]');
    const form = page.locator('.st-correction');
    const unit = form.locator('[name=unit]');
    const bottle = page.locator('.quick-unit-menu:visible').getByRole('option',{name:/bottle/});
    await time('cart', async () => {
        await click('.shop-cart');
        await click('#shopCart [data-shop=view-shopping-list]');
        await click('#shopCart .le-tools summary');
        await loc('#shopCart .st-estimate').waitFor();
    });
    await time('review', async () => {
        await click('#shopCart .st-estimate');
        await dock.getByRole("heading",{name:"Review quantities"}).waitFor();
    });
    const soda = dock.locator('section[aria-label="Lemon-lime soda"]');
    const toggle = soda.locator('.st-disclosure');
    if (await toggle.getAttribute('aria-expanded') !== 'true') await toggle.click();
    await time('open', async () => {
        await soda.locator('a[data-source]').filter({hasText:'Inca Kola'}).click();
        await unit.waitFor();
        await paint();
    });
    assert.match(await page.title(), /Inca Kola/);
    await time('search', async () => {
        await unit.fill('bo');
        await bottle.waitFor();
        await paint();
    });
    await bottle.click();
    assert.equal(await unit.inputValue(), 'bottle');
    // Keep the end-to-end automation time, and separately measure the actual
    // click to a painted, server-confirmed shopping refresh without polling lag.
    await form.locator('[data-correct]').evaluate(button => {
        button.addEventListener('click', () => {
            const start = performance.now();
            const status = document.querySelector('#shoppingReview');
            new MutationObserver((_, observer) => {
                if (!status.querySelector('[role=status]')?.textContent.includes('Shopping quantities refreshed')) return;
                observer.disconnect();
                requestAnimationFrame(() => requestAnimationFrame(() => {
                    window.savePaint = performance.now() - start;
                }));
            }).observe(status, {childList:true, subtree:true, characterData:true});
        }, {once:true, capture:true});
    });
    await time('save', async () => {
        await form.locator('[data-correct]').click();
        await dock.getByText(/Shopping quantities refreshed/).waitFor();
    });
    await page.waitForFunction(() => window.savePaint > 0);
    timings.savePaint = await page.evaluate(() => Math.round(window.savePaint));
    await time('next', async () => {
        await dock.locator('[data-edit=next]').click();
        await unit.waitFor();
        await paint();
    });
    assert(await form.isVisible());
    return timings;
};
