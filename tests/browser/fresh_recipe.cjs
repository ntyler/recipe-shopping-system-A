// Run via pytest -s tests/benchmark_shopping.py::test_fresh_recipe_preview.
const {chromium} = require('./queued_playwright.cjs')(process.argv[2]);
const assert = require('node:assert/strict');
const base = process.argv[3];
const {cookie, url, count} = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));

async function measure() {
    const browser = await chromium.launch({channel: 'chrome'});
    try {
        const page = await browser.newPage({viewport: {width: 1912, height: 914}, reducedMotion: 'reduce'});
        await page.context().addCookies([{...cookie, url: base}]);
        // Avoid network interception on local assets. Playwright routing disables the HTTP cache.
        const client = await page.context().newCDPSession(page);
        await client.send('Network.enable');
        await client.send('Network.setBlockedURLs', {urls: ['https://*', 'http://example.*']});
        const errors = [];
        page.on('pageerror', error => errors.push(error.message));
        await page.addInitScript(expected => {
            const times = window.previewTimes = {};
            function painted(key) {
                times[key] = 0;
                requestAnimationFrame(() => requestAnimationFrame(() => {
                    times[key] = Math.round(performance.now());
                }));
            }
            new MutationObserver((_, observer) => {
                if (!('ingredients' in times)) {
                    const rows = document.querySelectorAll('.recipe-preview-ingredients .recipe-task-row');
                    if (rows.length !== expected || !rows[0].textContent.trim()) return;
                    painted('ingredients');
                }
                if (document.querySelector('.reading-checks[data-status]:not([data-status=checking])')) {
                    painted('checks');
                    observer.disconnect();
                }
            }).observe(document, {childList: true, subtree: true, attributes: true, attributeFilter: ['data-status']});
        }, count);
        await page.goto(base + '/recipe/edit?viewer_user_id=user-a&url=' + encodeURIComponent(url) + '#recipe-preview');
        await page.waitForFunction(() => window.previewTimes.ingredients && window.previewTimes.checks,
            null, {timeout: 8000}).catch(async error => {
            console.error(errors, await page.evaluate(() => ({
                title: document.title, times: window.previewTimes,
                rows: document.querySelectorAll('.recipe-preview-ingredients .recipe-task-row').length,
                status: document.querySelector('.reading-checks')?.dataset.status,
            })));
            throw error;
        });
        assert(await page.locator('.recipe-preview-ingredients .recipe-task-row').first().isVisible());
        assert.notEqual(await page.locator('.reading-checks').getAttribute('data-status'), 'error');
        assert.equal(await page.evaluate(() => recipeEditIngredientRows().length), 0);
        assert.deepEqual(errors, []);
        return await page.evaluate(() => window.previewTimes);
    } finally {
        await browser.close();
    }
}

(async () => {
    const runs = [];
    for (let i = 0; i < 3; i++) runs.push(await measure());
    console.log(JSON.stringify(runs));
})().catch(error => { console.error(error); process.exitCode = 1; });
