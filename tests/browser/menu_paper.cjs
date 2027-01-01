const {chromium} = require('./queued_playwright.cjs')(process.argv[2]);
const assert = require("node:assert/strict");
const path = require("node:path");
const assets = path.resolve(__dirname, "../../PushShoppingList/static");

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    try {
        const page = await browser.newPage();
        await page.setContent("<!doctype html><body></body>");
        await page.addStyleTag({path: path.join(assets, "css/menu-paper.css")});
        await page.addScriptTag({path: path.join(assets, "js/menu-paper.js")});
        for (const [width, height, flow] of [[9,12,"rows"], [8,6,"columns"], [5.5,8.5,"rows"]]) {
            let preview;
            for (const interactive of [true, false]) {
                await page.emulateMedia({media: interactive ? "screen" : "print"});
                const layout = await page.evaluate(({width, height, flow, interactive}) => {
                    const art = "data:image/svg+xml," + encodeURIComponent(
                        '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="50"/>');
                    const section = "Noodles and house specialties";
                    const dishes = Array.from({length: 56}, (_, i) => ({
                        section: i < 50 ? section : "Dessert", name: "Choice " + i,
                        description: "A description with enough text to wrap in a narrow column."
                    }));
                    const doc = {
                        width, height, columns: 2, dishes, restaurant: "Cafe", title: "Menu",
                        theme: "source", font: "source", descriptions: true,
                        sectionDetails: [{name: section, note: "Choose a broth", image: art}],
                        brand: {body: "Verdana", heading: "Verdana", fallback: "sans-serif",
                            flow, border: "none", showBanner: true, banner: art, bannerText: true,
                            size: 14, gap: 10, sectionSize: 24, uppercase: false}
                    };
                    const pages = MenuPaper.render(document.body, doc, "", interactive);
                    const all = (root, selector) => [...root.querySelectorAll(selector)];
                    for (const header of all(document, ".mp-intro")) {
                        const first = Number(header.nextElementSibling.querySelector(".mp-dish").dataset.index);
                        const continued = first > 0 && dishes[first].section === dishes[first-1].section;
                        if (!!header.querySelector(".mp-continued") !== continued) throw Error("Wrong cue at " + first);
                    }
                    const desc = getComputedStyle(document.querySelector(".mp-desc"));
                    return {
                        // Measure the final size, including the scale applied to small sheets.
                        banner: document.querySelector(".mp-banner").getBoundingClientRect().height,
                        size: parseFloat(desc.fontSize), gap: parseFloat(desc.marginTop),
                        photos: all(document, ".mp-section-photo").length,
                        notes: all(document, ".mp-note").length,
                        cues: all(document, ".mp-continued").length,
                        overflow: all(document, ".mp-column").some(c =>
                            c.scrollHeight > c.clientHeight + 1 || c.scrollWidth > c.clientWidth + 1),
                        pages: pages.map(p => all(p, ".mp-dish").map(e => Number(e.dataset.index)))
                    };
                }, {width, height, flow, interactive});
                if (interactive) preview = layout;
                else assert.deepEqual(layout, preview);
                const expectedHeight = Math.max(64, width * 96 * .08);
                assert.ok(Math.abs(layout.banner - expectedHeight) < 4,
                    `Rendered banner was ${layout.banner}px at ${width} × ${height}`);
                assert.equal(layout.size, 14, `Description size at ${width} × ${height} with ${flow} flow`);
                assert.ok(layout.gap > 10, `Description spacing was ${layout.gap}px at ${width} × ${height}`);
                assert.equal(layout.photos, 1);
                assert.equal(layout.notes, 1);
                assert.ok(layout.cues > 0 && !layout.overflow);
                assert.deepEqual(layout.pages.flat(), Array.from({length: 56}, (_, i) => i));
            }
        }
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
