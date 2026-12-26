// Measure the shopper's wait, including browser actionability and rendering.
const assert = require('node:assert/strict');

module.exports = async ({page,loc,click,paint}) => {
    const timings = {};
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
        await loc('#shopCart .st-estimate').waitFor();
    });
    await time('review', async () => {
        await click('#shopCart .st-estimate');
        await dock.getByText(/No reliable suggestions/).waitFor();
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
    await time('save', async () => {
        await form.locator('[data-correct]').click();
        await dock.getByText(/Shopping quantities refreshed/).waitFor();
    });
    await time('next', async () => {
        await dock.locator('[data-edit=next]').click();
        await unit.waitFor();
        await paint();
    });
    assert(await form.isVisible());
    return timings;
};
