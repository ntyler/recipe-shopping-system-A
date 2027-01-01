const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const fs = require("node:fs");
const {cookie, scenario, url} = JSON.parse(fs.readFileSync(0,"utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const mobile = scenario === "hidden" || scenario === "mobile-bell";
    const bellFlow = scenario.includes("bell");
    const page = await browser.newPage({viewport:mobile ? {width:390,height:844} : {width:1440,height:960},
        isMobile:mobile, hasTouch:mobile, reducedMotion:"reduce"});
    const errors = [];
    page.setDefaultTimeout(30000);
    page.setDefaultNavigationTimeout(65000);
    page.on("pageerror", error => errors.push(error.message));
    page.on("console", msg => {
        if (["error","warning"].includes(msg.type())) errors.push([msg.text(), msg.location().url]);
    });
    await page.context().addCookies([{...cookie, url:base}]);
    let release;
    const gate = new Promise(resolve => { release = resolve; });
    let origin;
    await page.route("**/*", async route => {
        const req = route.request();
        const target = new URL(req.url());
        if (target.origin !== base || target.pathname === "/static/js/firebase-auth.js") {
            return route.fulfill({contentType:"text/javascript",body:""});
        }
        if (target.pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        if (target.pathname === "/api/jobs/menu-import" && req.method() === "POST") {
            origin = req.postDataJSON().import_origin;
            if (scenario === "hidden") await gate;
        }
        return route.continue();
    });
    const button = name => page.getByRole("button",{name,exact:true});
    const shot = async name => {
        if (process.env.RULES_QA) await page.screenshot({path:process.env.RULES_QA+"/"+name+".png"});
    };
    const detail = page.locator(".cb-detail:visible");
    const overlay = page.locator("#extractProgressModalBackdrop");
    const summary = page.locator("[data-import-result]:visible");
    const book = "/cookbooks#cookbooksCard/vel-asian-cuisine";
    try {
        if (scenario === "image-badges") {
            for (const hidden of [false, true]) {
                await page.goto(base+"/#settingsDisplayPanel");
                const toggle = page.locator("#settingsDisplayPanel [data-recipe-badge-toggle]");
                await toggle.waitFor();
                assert.equal(await toggle.isChecked(), !hidden);
                const saved = page.waitForResponse(r => r.url().endsWith("/account/preferences") &&
                    r.request().method() === "POST");
                await toggle.setChecked(hidden);
                assert.equal((await (await saved).json()).preferences.hide_ai_inferred_recipe_badges, hidden);

                await page.goto(base+book);
                for (const [tab, selector] of [["recipes", ".mr-card"], ["menu", ".cb-dish"]]) {
                    await detail.locator('[data-cb="'+tab+'"]').click();
                    const cards = detail.locator(selector);
                    await cards.nth(1).waitFor();
                    assert.equal(await cards.locator("img").count(), 2);
                    const badge = cards.getByText("AI image", {exact:true});
                    assert.equal(await badge.count(), 1);
                    assert.equal(await badge.isVisible(), !hidden);
                }
            }
            console.log(JSON.stringify({errors}));
            return;
        }
        if (scenario === "preferences") {
            await page.goto(base+"/#settingsImportsPanel");
            const mode = page.locator("#defaultImportMode");
            await mode.waitFor();
            assert.equal(await mode.inputValue(),"background");
            await mode.selectOption("ask");
            await page.locator("#settingsImportsPanel .pref-status").getByText("Changes saved.").waitFor();
            await page.reload();
            await mode.waitFor();
            assert.equal(await mode.inputValue(),"ask");
            await shot("settings");
            await page.goto(base+"/#menuUrlPage");
            await page.locator("#menuUrlPage textarea").fill(url);
            await button("Import menu links").click();
            await page.getByRole("dialog",{name:/How would you like/}).waitFor();
            await shot("ask");
            console.log(JSON.stringify({errors}));
            return;
        }
        if (scenario === "menus") {
            await page.goto(base+"/menus");
            await page.locator('[data-open="import"]').click();
            await page.getByRole("link",{name:"Import Menu URL"}).click();
        } else if (scenario === "import") {
            await page.goto(base+"/#menuUrlPage");
        } else {
            await page.goto(base+book);
            await detail.getByText("Vel Asian Cuisine",{exact:true}).first().waitFor();
            await detail.locator(".cb-banner-count").getByText("0 recipes",{exact:true}).waitFor();
            await button("Import menu").click();
        }
        const flow = page.locator("#menuUrlPage:visible");
        await flow.locator("textarea").fill(url);
        for (const option of ["photos","recipes","nutrition","images","pdfs"]) {
            assert.ok(await flow.locator("[data-dish-"+option+"]").isChecked(),option);
        }
        if (scenario === "automatic-bell") {
            page.once("dialog", dialog => dialog.accept());
        } else {
            // Keep exercising the original basic-only import and manual image picker.
            await flow.locator("[data-dish-images]").uncheck();
            await flow.locator("[data-dish-recipes]").uncheck();
            assert.ok(!await flow.locator("[data-dish-pdfs]").isChecked());
        }
        if (!bellFlow) await flow.locator("[data-import-progress]").selectOption("watch");
        if (bellFlow && scenario !== "automatic-bell") {
            assert.ok(await flow.locator("[data-dish-photos]").isChecked());
            await flow.locator("[data-dish-nutrition]").check();
            assert.ok(await flow.locator("[data-dish-recipes]").isChecked());
            await flow.locator("[data-dish-recipes]").uncheck();
            assert.ok(!await flow.locator("[data-dish-nutrition]").isChecked());
            await shot("start-"+scenario);
        }
        const destination = flow.locator(".recipe-import-cookbook-select");
        if (["menus","import"].includes(scenario)) {
            await destination.click();
            await page.locator("[data-import-cookbook-option]:visible").filter({hasText:"Vel-Asian-Cuisine"}).click();
        }
        await flow.getByText("Vel-Asian-Cuisine",{exact:true}).filter({visible:true}).first().waitFor();
        const started = page.waitForResponse(res => res.url().endsWith("/api/jobs/menu-import"));
        await button("Import menu links").click();
        if (scenario === "hidden") {
            await overlay.getByRole("button",{name:"Hide",exact:true}).first().click();
            await overlay.waitFor({state:"hidden"});
            release();
        }
        const initial = (await (await started).json()).job;
        assert.equal(origin, ["menus","import"].includes(scenario) ? scenario : "cookbook");
        if (bellFlow) {
            await overlay.waitFor({state:"hidden"});
            await page.locator("#pantryActivity").waitFor();
            if (mobile) await page.goto(base+"/menus");
            await page.locator("#pantryActivity").click();
            const panel = page.getByRole("dialog",{name:"Background activity"});
            await panel.getByText(/Menu import/).waitFor();
            await panel.getByRole("button",{name:"Close"}).click();
            await page.locator("#notificationBell").click();
            const live = page.locator("#notificationPopover [data-active-job]");
            await live.getByText(/Menu import/).waitFor();
            assert.equal(await live.count(),1);
            await shot("live-"+scenario);
            await live.getByRole("button",{name:"View progress"}).click();
            const progress = mobile ? page.getByRole("dialog",{name:"Menu import"}) : overlay;
            await progress.getByText(/Queued|Starting|Downloading|menu page|importing/i).first().waitFor();
            await shot("reopened-"+scenario);
            await progress.getByRole("button",{name:"Hide",exact:true}).first().click();
            await progress.waitFor({state:"hidden"});
            const stay = page.url();
            await page.request.get(base+"/api/jobs/"+initial.id+"?test_release=1");
            await page.locator("#notificationBell").click();
            const done = page.locator("#notificationPopover [data-kind=import]");
            await done.getByText("Menu import complete",{exact:true}).waitFor({timeout:45000});
            assert.equal(page.url(),stay);
            assert.equal(await live.count(),0);
            await shot("done-"+scenario);
            if (scenario === "automatic-bell") {
                assert.equal(await done.count(),1);
                assert.match(await done.innerText(), /2 PDFs published/);
                assert.equal(await done.getByRole("button",{name:"Generate images"}).count(),0);
                console.log(JSON.stringify({errors}));
                return;
            }
            await done.getByRole("button",{name:"Generate images"}).click();
            const picker = page.getByRole("dialog",{name:"Generate missing images"});
            await picker.getByText("Miso Soup",{exact:true}).click();
            await picker.getByText(/Estimated AI use.*1 image/).waitFor();
            await picker.getByRole("button",{name:"Select all"}).click();
            await picker.getByText(/Estimated AI use.*2 images/).waitFor();
            await shot("picker-"+scenario);
            await picker.getByRole("button",{name:"Close"}).click();
            console.log(JSON.stringify({errors}));
            return;
        }
        if (scenario === "reload") {
            await overlay.getByRole("button",{name:"Hide",exact:true}).first().click();
            await page.reload();
            await flow.waitFor();
            await page.waitForFunction(async id => {
                const response = await fetch("/api/jobs/"+id);
                return (await response.json()).job.status === "completed";
            },initial.id,{polling:500,timeout:90000});
        } else {
            // Navigate immediately on foreground success. Read the persisted
            // result independently of the old page's discarded response bodies.
            const deadline = Date.now() + 90000;
            let job = initial;
            while (!job.import_summary && Date.now() < deadline) {
                await new Promise(resolve => setTimeout(resolve, 350));
                job = (await (await page.request.get(base + "/api/jobs/" + initial.id)).json()).job;
            }
            assert.equal(job.id, initial.id);
            assert.equal(job.import_summary.outcome, "success",job.error_message);
        }
        const title = "Menu import complete";
        if (mobile || scenario === "reload") {
            await page.locator("#menuUrlPage").waitFor({state:"visible"});
            await page.locator("#notificationBell").click();
            const notices = page.locator('#notificationPopover [data-kind="import"]');
            await notices.getByText(title,{exact:true}).waitFor();
            assert.equal(await notices.count(),1);
            assert.equal(await overlay.isVisible(), false);
            assert.equal(new URL(page.url()).hash,"#menuUrlPage");
            if (mobile) await shot("hidden-notification");
            await notices.locator("a").click();
        }
        await summary.getByText(title,{exact:true}).waitFor();
        if (scenario === "menus") {
            assert.equal(new URL(page.url()).pathname, "/menus/from-cookbook/vel-asian-cuisine");
            await page.getByText("Miso Soup",{exact:true}).first().waitFor();
        } else if (scenario === "import") {
            assert.equal(new URL(page.url()).hash,"#menuUrlPage");
            assert.ok(await overlay.getByRole("link",{name:"View cookbook"}).isVisible());
            assert.ok(await overlay.getByRole("link",{name:"View menu"}).isVisible());
            assert.ok(await summary.evaluate(el => el.scrollWidth <= el.clientWidth + 1), "Import summary overflow");
            await shot(scenario);
        } else {
            assert.equal(new URL(page.url()).hash,"#cookbooksCard/vel-asian-cuisine");
            assert.match(await page.title(),/Cookbooks/);
            assert.match(await detail.innerText(),/Vel Asian Cuisine/);
            assert.match(await summary.innerText(),/2 menu items saved/);
            await detail.getByText("Miso Soup",{exact:true}).first().waitFor();
            assert.ok(await detail.getByText("Restaurant Menu",{exact:true}).isVisible());
            await button("Generate recipes").waitFor();
            await shot(scenario);
            await button("View imported items").click();
            await button("Show all recipes").click();
            await summary.getByRole("button",{name:"Dismiss"}).click();
            assert.equal(await summary.count(),0);
            assert.equal(new URL(page.url()).searchParams.has("import_job"), false);
        }
        assert.doesNotMatch(await page.locator("body").innerText(), /Unhandled Runtime Error|Internal Server Error/);
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 2));
        console.log(JSON.stringify({errors}));
    } catch (error) {
        await shot("error-"+scenario);
        console.error(page.url(),origin,errors,(await page.locator("body").innerText()).slice(-650));
        throw error;
    } finally {
        release();
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode=1; });
