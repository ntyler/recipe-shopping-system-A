const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const fs = require("node:fs");
const {cookie, scenario, url} = JSON.parse(fs.readFileSync(0,"utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const mobile = scenario === "hidden";
    const page = await browser.newPage({viewport:mobile ? {width:390,height:844} : {width:1440,height:960},
        isMobile:mobile, hasTouch:mobile, reducedMotion:"reduce"});
    const errors = [];
    page.setDefaultTimeout(15000);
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
            if (mobile) await gate;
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
        const destination = flow.locator(".recipe-import-cookbook-select");
        if (["menus","import"].includes(scenario)) {
            await destination.click();
            await page.locator("[data-import-cookbook-option]:visible").filter({hasText:"Vel-Asian-Cuisine"}).click();
        }
        await flow.getByText("Vel-Asian-Cuisine",{exact:true}).filter({visible:true}).first().waitFor();
        const started = page.waitForResponse(res => res.url().endsWith("/api/jobs/menu-import"));
        const completed = scenario !== "reload" && page.waitForResponse(async res => {
            if (res.request().method() !== "GET" || !/\/api\/jobs\/[a-f0-9-]+$/.test(res.url())) return false;
            return Boolean((await res.json()).job?.import_summary);
        }, {timeout:90000});
        await button("Import menu links").click();
        if (mobile) {
            await overlay.getByRole("button",{name:"Hide",exact:true}).first().click();
            await overlay.waitFor({state:"hidden"});
            release();
        }
        const initial = (await (await started).json()).job;
        assert.equal(origin, ["menus","import"].includes(scenario) ? scenario : "cookbook");
        if (scenario === "reload") {
            await overlay.getByRole("button",{name:"Hide",exact:true}).first().click();
            await page.reload();
            await flow.waitFor();
            await page.waitForFunction(async id => {
                const response = await fetch("/api/jobs/"+id);
                return (await response.json()).job.status === "completed";
            },initial.id,{polling:500,timeout:90000});
        } else {
            const job = (await (await completed).json()).job;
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
