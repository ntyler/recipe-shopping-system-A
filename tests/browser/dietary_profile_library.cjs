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
    await page.route("**/*", route => {
        const req = route.request(), {origin,pathname} = new URL(req.url());
        if (origin !== base || pathname === "/static/js/firebase-auth.js") return route.fulfill({body:""});
        if (pathname === "/api/device-status" || (req.method() !== "GET" && pathname !== path))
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
        await page.locator("#rulesCard [data-inline=label]").first().fill("Draft only");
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
