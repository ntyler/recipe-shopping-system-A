const {chromium} = require(process.argv[1]);
const assert = require("node:assert/strict");
const fs = require("node:fs");
const {screens} = JSON.parse(fs.readFileSync(0, "utf8"));

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page = await browser.newPage({viewport:{width:1540,height:940}, reducedMotion:"reduce"});
    const base = process.argv[2], path = "/admin/master-data/dietary-profiles", errors = [];
    page.on("pageerror", error => errors.push(error.message));
    page.setDefaultTimeout(8000);
    await page.context().route("**/*", route => {
        const req = route.request(), {origin,pathname} = new URL(req.url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js") return route.fulfill({body:""});
        if (pathname === "/api/device-status" || (req.method() !== "GET" && ![path,"/api/food_rules"].includes(pathname)))
            return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    const shot = name => screens && page.screenshot({path:screens + "/" + name + ".png"});
    const picker = page.locator("#fdProfileChoices");
    const assign = page.getByRole("button", {name:"Dietary profiles for Certified organic", exact:true});
    const row = page.locator("#dietRows tr").filter({hasText:"Organic"});
    const submit = async () => {
        await page.locator("#dietSave").click();
        await page.locator("#dietDialog").waitFor({state:"hidden"});
    };
    try {
        await page.goto(base + "/test-rules");
        await page.locator('[data-settings-section="rules-automation"]').click();
        await assign.click();
        await picker.getByRole("link",{name:"Manage dietary profiles"}).click();
        await page.waitForURL(base + path);
        await page.locator("#dietAdd").click();
        await page.locator("#dietName").fill("Organic");
        await page.getByRole("checkbox",{name:/Certified organic/}).check();
        await submit();
        await row.getByText("Certified organic").waitFor();
        await row.getByText("Edit").click();
        await page.locator("#dietName").fill("Organic foods");
        await page.locator("#dietEnabled").selectOption("inactive");
        await submit();
        await row.getByText("Inactive").waitFor();
        await page.locator("#dietStatus").selectOption("active");
        assert.equal(await row.count(),0);
        await page.locator("#dietStatus").selectOption("all");
        await page.locator("#dietSearch").fill("Certified");
        assert.equal(await row.count(),1);
        await page.locator("#dietSearch").fill("");
        await page.getByRole("link",{name:"Food restriction rules", exact:true}).click();
        await assign.click();
        assert(await picker.getByRole("checkbox",{name:/Organic foods/}).isChecked());
        await picker.getByRole("button",{name:"Cancel"}).click();
        await page.locator("#rulesCard [data-fr=profiles]").click();
        await page.setViewportSize({width:390,height:844});
        await row.getByText("Organic foods").waitFor();
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        await row.evaluate(el => el.scrollIntoView({block:"center",behavior:"instant"}));
        const nav = await page.locator(".app-mobile-bottom-nav").boundingBox();
        const remove = await row.getByText("Remove").boundingBox();
        assert(remove.y + remove.height < nav.y);
        await shot("dietary-mobile");
        await row.getByText("Remove").click();
        await page.keyboard.press("Escape");
        assert.equal(await row.count(),1);
        await row.getByText("Remove").click();
        await submit();
        await page.reload();
        await page.locator("#dietEmpty").waitFor();
        await page.setViewportSize({width:1540,height:940});
        await page.getByRole("link",{name:"Food restriction rules", exact:true}).click();
        const editor=page.locator("#rulesCard .fr-reason-dialog[open]");
        await page.getByRole("button",{name:"Edit rule Certified organic",exact:true}).click();
        assert.equal(await editor.getByRole("link",{name:"Manage conditions"}).count(),0);
        await editor.locator("[name=label]").fill("Organic produce");
        await editor.locator("[name=terms]").fill("organic, certified organic");
        const link=editor.getByRole("link",{name:"Manage dietary profiles",exact:true});
        const [library]=await Promise.all([page.waitForEvent("popup"),link.click()]);
        await library.waitForURL(base+path);
        await library.locator("#dietAdd").click();
        await library.locator("#dietName").fill("Fresh foods");
        await library.locator("#dietSave").click();
        await library.locator("#dietDialog").waitFor({state:"hidden"});
        await library.close();
        await page.bringToFront();
        await page.evaluate(()=>window.dispatchEvent(new Event("focus")));
        await editor.getByRole("checkbox",{name:"Fresh foods"}).check();
        assert.equal(await editor.locator("[name=label]").inputValue(),"Organic produce");
        assert.equal(await editor.locator("[name=terms]").inputValue(),"organic, certified organic");
        await editor.locator("[type=submit]").click();
        const [saved]=await Promise.all([
            page.waitForResponse(res=>new URL(res.url()).pathname==="/api/food_rules" && res.request().method()==="POST"),
            page.locator("#rulesCard [data-table-action=save]").click()
        ]);
        assert.equal(saved.status(),200,await saved.text());
        await page.locator("#rulesCard .fd-draft").waitFor({state:"hidden"});
        await page.getByRole("button",{name:"Dietary profiles for Organic produce",exact:true}).getByText("Fresh foods").waitFor();
        await page.locator("#rulesCard [data-inline=label]").first().fill("Draft only");
        await page.getByRole("button",{name:"Edit rule Organic produce",exact:true}).click();
        await editor.getByRole("checkbox",{name:"Fresh foods"}).uncheck();
        const [second]=await Promise.all([page.waitForEvent("popup"),link.click()]);
        await second.locator("#dietRows tr").filter({hasText:"Fresh foods"}).getByText("Edit").click();
        await second.locator("#dietName").fill("Produce");
        await second.locator("#dietSave").click();
        await second.locator("#dietDialog").waitFor({state:"hidden"});
        await second.close();
        await page.bringToFront();
        await page.evaluate(()=>window.dispatchEvent(new Event("focus")));
        const renamed=editor.getByRole("checkbox",{name:"Produce",exact:true});
        await renamed.waitFor();
        assert.equal(await renamed.isChecked(),false);
        await editor.getByRole("button",{name:"Cancel"}).click();
        assert.equal(await page.locator("#rulesCard [data-inline=label]").first().inputValue(),"Draft only");
        await page.locator("#rulesCard [data-table-action=undo]").click();
        await page.getByRole("button",{name:"Edit rule No citric acid",exact:true}).waitFor();
        await page.locator("#rulesCard [data-table-action=redo]").click();
        await page.getByRole("button",{name:"Edit rule Draft only",exact:true}).waitFor();
        await page.getByRole("button",{name:"Dietary profiles for Organic produce",exact:true}).getByText("Produce").waitFor();
        await page.locator("#rulesCard .fr-owner").first().click();
        await picker.getByRole("button",{name:"Edit profiles in draft"}).waitFor();
        assert.equal(await picker.getByRole("link").count(),0);
        console.log(JSON.stringify({errors}));
    } catch (error) {
        await shot("dietary-error");
        console.error(errors, error);
        process.exitCode = 1;
    } finally {
        await browser.close();
    }
})();
