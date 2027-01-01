const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const {cookie, recipe, other, title, publicUrl} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2], screens = process.env.RECIPE_PDF_QA;

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    try {
        const context = await browser.newContext({
            viewport:{width:1600,height:940}, colorScheme:"dark", reducedMotion:"reduce"
        });
        context.setDefaultTimeout(15000);
        await context.addInitScript(() => {
            Object.defineProperty(navigator, "clipboard", {
                configurable:true, value:{writeText:async url => {window.copiedLink = url;}}
            });
        });
        await context.addCookies([{...cookie,url:base}]);
        const errors = [], payloads = [], lookups = [];
        context.on("page", page => {
            page.on("pageerror", error => errors.push(error.message));
            page.on("console", msg => { if (["error","warning"].includes(msg.type())) errors.push(msg.text()); });
        });
        await context.route("**/*", async route => {
            const req = route.request(), {origin,pathname} = new URL(req.url());
            if (req.url() === publicUrl) {
                const response = await context.request.get(base + "/test-public-pdf");
                return route.fulfill({response});
            }
            if (origin !== base || pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType:"application/javascript",body:""});
            if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            if (pathname === "/pdfs/publication/settings" || pathname === "/pdfs/publication") payloads.push(req.postDataJSON());
            if (pathname === "/pdfs/publication/link") lookups.push(req.postDataJSON());
            if (pathname === "/api/recipe_preview/pdf") errors.push("Unexpected temporary PDF");
            return route.continue();
        });
        const shot = async (page,name) => {
            if (screens) await page.screenshot({path:screens + "/" + name + ".png",animations:"disabled"});
        };
        const library = await context.newPage();
        await library.goto(base + "/#recipePdfs");
        assert.ok(await library.title());
        assert.equal(new URL(library.url()).hash,"#recipePdfs");
        const root = library.locator("#recipePdfs"), search = root.locator("input[type=search]");
        const report = root.getByRole("dialog",{name:"Generated PDF Report"});
        const showReport = async () => {
            await root.getByRole("button",{name:"Library Tools"}).click();
            await root.getByRole("button",{name:"Generated PDF Report"}).click();
            await report.getByLabel("Filter PDF findings").selectOption("failed");
        };
        const closeReport = () => report.getByRole("button",{name:"Done"}).click();
        await search.fill(title);
        const cards = root.locator(".rp-card");
        const target = cards.filter({hasText:"Generated recipe"}).filter({hasText:"fromtherestaurant.com"});
        await target.getByText("Sync failed", {exact:true}).waitFor();
        // The failing PDF is also in the unfiltered results. Wait for the search to finish.
        await cards.nth(3).waitFor({state:"detached"});
        assert.equal(await cards.count(),3);
        assert.equal(await root.locator("[data-state=attention] span").textContent(),"1");
        await shot(library,"publication-before");
        await showReport();
        const finding = report.getByRole("listitem").filter({hasText:"fromtherestaurant.com"});
        assert.ok((await finding.innerText()).includes(title));
        await shot(library,"diagnostics");
        await library.setViewportSize({width:390,height:844});
        assert.ok(await finding.isVisible());
        await shot(library,"diagnostics-mobile");
        await closeReport();
        await library.setViewportSize({width:1600,height:940});
        const [editor] = await Promise.all([
            context.waitForEvent("page"), target.getByRole("link",{name:"View Recipe"}).click()
        ]);
        const preview = editor.locator("#recipePreviewPage");
        await preview.locator('.recipe-preview-card[aria-busy="false"]').waitFor();
        assert.equal(new URL(editor.url()).searchParams.get("url"),recipe);
        assert.ok((await preview.innerText()).includes(title));
        const error = preview.getByRole("button",{name:"Retry update",exact:true});
        await error.waitFor();
        await shot(editor,"publication-preview");
        const open = preview.getByRole("button",{name:"Open PDF",exact:true});
        const toggle = preview.getByRole("button",{name:"PDF actions",exact:true});
        const copy = preview.getByRole("menuitem",{name:"Copy PDF link",exact:true});
        for (const cached of [false,true]) {
            // Only the initial repair should tell other tabs to refresh.
            if (cached) {
                await showReport();
                assert.equal(await finding.count(),0);
            }
            let popup, response;
            if (!cached) {
                await toggle.click();
                assert(await copy.isDisabled());
                await preview.getByRole("menuitem",{name:"Retry PDF update", exact:true}).click();
                const updated = editor.waitForResponse(base + "/pdfs/publication/settings",{timeout:60000});
                const confirm = editor.getByRole("button",{name:"Save and publish"});
                await confirm.evaluate(button => {
                    const primary = document.querySelector('[data-preview-action=pdf]');
                    button.addEventListener("click", () => {
                        const now = performance.now();
                        const observer = new MutationObserver(() => {
                            if (primary.disabled) {
                                window.feedbackMs = performance.now()-now;
                                observer.disconnect();
                            }
                        });
                        observer.observe(primary,{attributes:true});
                    }, {once:true});
                });
                const metrics = {};
                await confirm.click();
                const submitted = await updated;
                assert.equal(submitted.status(),202,await submitted.text());
                const submittedJob = (await submitted.json()).job;
                assert(submittedJob.id);
                metrics.feedbackMs = await editor.evaluate(()=>window.feedbackMs);
                metrics.submissionMs = submitted.request().timing().responseEnd;
                const notice = editor.locator('.pdf-job-toasts > div').first();
                try {
                    assert(submittedJob.notify);
                    await notice.waitFor({timeout:2500});
                    assert(await notice.evaluate(el => el.offsetHeight < 120 && el.scrollWidth <= el.clientWidth+1));
                    await shot(editor,"publication-notice");
                    assert(Number.isFinite(metrics.feedbackMs));
                    assert.equal(await (await context.request.get(base+"/test-upload-wait", {timeout:50000})).text(),"uploading");
                    await preview.locator('[data-pdf-state=updating]').waitFor();
                    assert.equal(await preview.evaluate(el=>el.inert),false);
                    assert(await preview.locator('[data-preview-action=pdf]').isDisabled());
                    await preview.getByRole("button",{name:"Quick Edit",exact:true}).click({trial:true,timeout:1500});
                    const cartTime = Date.now();
                    await editor.locator('.shop-cart').click();
                    await editor.locator('[data-dock] #shopCart').waitFor();
                    metrics.cartMs = Date.now()-cartTime;
                    await editor.keyboard.press('Escape');
                    await editor.locator('#appContent').evaluate(el=>el.scrollTop=300);
                    assert(await editor.locator('#appContent').evaluate(el=>el.scrollTop>0));
                    await editor.locator('#appContent').evaluate(el=>el.scrollTop=0);
                    await editor.setViewportSize({width:820,height:1000});
                    await editor.evaluate(()=>window.aiPantryTheme.setPreference("light"));
                    assert(await preview.evaluate(el=>el.scrollWidth<=el.clientWidth+2));
                    if (await notice.isVisible()) assert(await notice.evaluate(el=>el.offsetHeight < 120));
                    await shot(editor,"publication-tablet");
                    await editor.setViewportSize({width:1600,height:940});
                    await preview.getByRole("button",{name:"2x",exact:true}).click();
                    await preview.getByRole("button",{name:"1x",exact:true}).click();
                    await preview.locator('.recipe-preview-card[aria-busy="false"]').waitFor();
                    const original = editor.url();
                    const here = new URL(original);
                    here.searchParams.set("url",other);
                    async function navigate(url) {
                        const start = Date.now();
                        await editor.goto(url,{waitUntil:"domcontentloaded"});
                        await preview.locator('.recipe-preview-card[aria-busy=false]').waitFor();
                        return Date.now()-start;
                    }
                    metrics.switchMs = await navigate(here.href);
                    assert(!await preview.locator('[data-preview-action=pdf]').isDisabled());
                    assert.equal(await preview.locator("[data-pdf-state=updating]").count(),0);
                    metrics.returnMs = await navigate(original);
                    if (screens) require("node:fs").writeFileSync(screens+"/delayed-metrics.json",JSON.stringify(metrics));
                    await shot(editor,"publication-running");
                    await preview.getByRole("button",{name:"Quick Edit",exact:true}).click();
                    await preview.locator('[data-quick-kind="ingredient"]').first().waitFor();
                    await preview.getByRole("button",{name:"Cancel",exact:true}).first().click();
                    await preview.locator('.recipe-preview-card[aria-busy=false]').waitFor();
                    await preview.locator('[data-pdf-state=updating]').waitFor();
                    await preview.getByRole("button",{name:"Back to Editor"}).click({trial:true,timeout:1500});
                } finally {
                    await context.request.post(base+"/test-upload-release");
                }
                const settled = await editor.waitForResponse(async r => r.url()===base+"/pdfs/publication/jobs" &&
                    (await r.json()).jobs?.some(job=>job.id===submittedJob.id && job.status==="completed"),{timeout:60000});
                const job = (await settled.json()).jobs.find(row=>row.id===submittedJob.id);
                assert.equal(job.publication.public_url,publicUrl);
                assert.equal(job.reused,false);
                response = submitted;
                await preview.locator('[data-pdf-state=current]').waitFor();
                await editor.locator('#notificationBell').click();
                const ready = editor.locator('#notificationPopover [data-kind=pdf]').filter({hasText:"Shared PDF ready"});
                await ready.waitFor();
                assert((await ready.innerText()).includes(title));
                assert.equal(await ready.count(),1);
                const [fromInbox] = await Promise.all([
                    editor.waitForEvent("popup"), ready.locator("a").click()
                ]);
                await fromInbox.waitForURL(publicUrl,{waitUntil:"commit"});
                await fromInbox.close();
                await editor.locator('#notificationPopover').waitFor({state:"hidden"});
            } else {
                [popup,response] = await Promise.all([
                    editor.waitForEvent("popup"), editor.waitForResponse(base + "/pdfs/publication/link"),
                    open.click({clickCount:2})
                ]);
            }
            const result = await response.json();
            assert.ok(response.ok(), JSON.stringify(result));
            if (cached) {
                assert.equal(result.public_url,publicUrl);
                assert.equal(result.reused,true);
            } else assert.equal(result.public_url,undefined);
            if (popup) {
                await popup.waitForURL(publicUrl,{waitUntil:"commit"});
                await popup.close();
            }
            await editor.evaluate(() => { window.copiedLink = null; });
            await toggle.click();
            await copy.click();
            await editor.waitForFunction(() => window.copiedLink);
            assert.equal(await editor.evaluate(() => window.copiedLink),publicUrl);
            if (cached) {
                assert.ok(await report.isVisible());
                await closeReport();
                assert.equal(await preview.locator(".recipe-pdf-status").innerText(),"");
            }
            await target.getByText("Synced",{exact:true}).waitFor();
            assert.equal(await search.inputValue(),title);
            assert.equal(await cards.count(),3);
            assert.ok(await target.getByText("Healthy",{exact:true}).isVisible());
            assert.ok(await target.getByText("Shared",{exact:true}).isVisible());
            const published = target.getByRole("link",{name:"Open PDF",exact:true});
            assert.ok(await published.isVisible());
            assert.equal(await published.getAttribute("href"),publicUrl);
            assert.ok(await target.getByRole("button",{name:"Copy Link",exact:true}).isVisible());
            assert.equal(await target.locator(".rp-repair,.rp-reason").count(),0);
            assert.equal(await root.locator("[data-state=attention] span").textContent(),"0");
            assert.equal(await root.locator("[data-state=recipes] span").textContent(),"2");
        }
        const [libraryTab] = await Promise.all([
            library.waitForEvent("popup"),target.getByRole("link",{name:"Open PDF",exact:true}).click()
        ]);
        await libraryTab.waitForURL(publicUrl,{waitUntil:"commit"});
        await libraryTab.close();
        await target.getByRole("button",{name:"Copy Link",exact:true}).click();
        await library.waitForFunction(() => window.copiedLink);
        assert.equal(await library.evaluate(() => window.copiedLink),publicUrl);
        await editor.reload();
        await open.waitFor();
        await shot(editor,"permanent-link");
        await editor.setViewportSize({width:390,height:844});
        await preview.locator('[data-preview-action="options"]').click();
        await toggle.click();
        await copy.click();
        await editor.waitForFunction(() => window.copiedLink);
        assert.equal(await editor.evaluate(() => window.copiedLink),publicUrl);
        await shot(editor,"permanent-link-mobile");
        assert.equal(payloads.length,1);
        assert.equal(payloads[0].url,recipe);
        assert.deepEqual(payloads[0].settings.approved,["show_favorites_rating"]);
        assert.equal(lookups.filter(payload => payload.url === recipe && payload.id).length,2);
        await shot(library,"publication-synced");
        await library.setViewportSize({width:390,height:844});
        await target.evaluate(element => element.scrollIntoView({block:"center",behavior:"instant"}));
        assert.ok(await target.evaluate(el => el.getBoundingClientRect().right <= innerWidth));
        await shot(library,"publication-mobile");
        console.log(JSON.stringify({errors}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exit(1); });
