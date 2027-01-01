const {chromium}=require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert=require("node:assert/strict");

(async()=>{
    const browser=await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const page=await browser.newPage({viewport:{width:1920,height:1080},reducedMotion:"reduce"});
    const base=process.argv[2], errors=[], calls=[];
    let mismatched=false;
    page.setDefaultTimeout(8000);
    page.on("pageerror",e=>errors.push(e.message));
    page.on("console",m=>{if (["warning","error"].includes(m.type())) errors.push(m.text());});
    await page.route("**/*",async route=>{
        const req=route.request(), {origin,pathname}=new URL(req.url());
        if (pathname==="/static/js/firebase-auth.js" || origin!==base)
            return route.fulfill({contentType:"text/javascript",body:""});
        if (pathname==="/api/device-status") return route.fulfill({json:{ok:true}});
        if (mismatched && pathname==="/api/food_rules/condition-insights")
            return route.fulfill({json:{hc009:{version:"not-current",details:{}}}});
        if (req.method()!=="GET") {
            if (pathname.startsWith("/api/food_rules")) {
                calls.push(req.postDataJSON().action);
                if (pathname.endsWith("condition-links") || pathname.endsWith("condition-research"))
                    return route.continue();
            }
            return route.fulfill({json:{ok:true}});
        }
        return route.continue();
    });
    const root=page.locator("#rulesCard .dp-private");
    const row=name=>root.locator(".fr-record").filter({hasText:name});
    const citric=row("No citric acid"), popup=root.locator(".fr-source-dialog[open]");
    const first=citric.getByRole("button",{name:/Show supporting evidence for First condition/});
    const second=citric.getByRole("button",{name:/Show supporting evidence for Second condition/});
    try {
        await page.goto(base+"/test-rules");
        await page.locator('[data-settings-section="rules-automation"]').click();
        await citric.locator(".fr-book[data-source-state=verified]").first().waitFor();
        const marker=()=>citric.locator(".fr-term-name").first().evaluate(el=>getComputedStyle(el,"::before").content);
        assert.match(await marker(),/✓/);
        assert.equal(await citric.locator(".fr-book").count(),2);
        const expected=["Avoid · Citric acid","Food and type verified","Citric acid",
            "Reviewed explanation.","https://medlineplus.gov/example.html"].join("\n");
        const name=citric.locator(".fr-linked").filter({hasText:"First condition"});
        assert.equal(await name.getAttribute("title"),expected);
        await name.click();
        const reason=root.locator(".fr-reason-dialog[open]");
        const choice=reason.getByRole("button",{name:"First condition",exact:true});
        await choice.hover();
        assert.equal(await choice.getAttribute("title"),expected);
        assert.equal(await choice.getAttribute("aria-pressed"),"true");
        assert.equal(await reason.locator("details[open]").count(),0);
        const other=reason.getByRole("button",{name:"Second condition",exact:true});
        await other.hover();
        assert.equal(await other.getAttribute("title"),expected.replace("example.html","second.html"));
        assert.equal(await reason.locator("[data-reason-choice=preference]").getAttribute("title"),null);
        await reason.getByRole("button",{name:"Cancel"}).click();
        await first.click();
        assert.equal(await popup.locator("article").count(),2);
        assert.match(await popup.innerText(),/P001 First article excerpt/);
        assert.match(await popup.innerText(),/P002 Separate guidance/);
        assert.match(await popup.innerText(),/2026-01-02/);
        assert.doesNotMatch(await popup.innerText(),/Second condition/);
        assert.equal(await popup.locator('a[target="_blank"][rel~=noopener]').count(),2);
        assert.equal(await popup.locator("input,textarea,select").count(),0);
        await page.keyboard.press("Escape");
        await popup.waitFor({state:"hidden"});
        assert.ok(await first.evaluate(el=>el===document.activeElement));
        await second.click();
        assert.equal(await popup.locator("article").count(),1);
        assert.match(await popup.innerText(),/P003 Second condition only/);
        assert.doesNotMatch(await popup.innerText(),/P001|P002/);
        await popup.getByRole("button",{name:"Close",exact:true}).click();
        const termInput=root.locator(".fr-term-editor:popover-open textarea");
        await citric.locator("[data-fr=term-add]").click();
        await termInput.fill("another term");
        await termInput.press("Enter");
        assert.equal(await first.getAttribute("data-source-state"),"partial");
        assert.equal(await marker(),"none");
        assert.match(await name.getAttribute("title"),/Partially verified/);
        await first.click();
        assert.match(await popup.innerText(),/Partially verified/);
        await page.keyboard.press("Escape");
        await root.locator("[data-table-action=undo]").click();
        // A different rule type keeps the library context, never the verification.
        await citric.locator("[data-inline=key]").selectOption("review");
        const context=expected.replace("Food and type verified","Unverified · Your rule uses Review. The library lists Avoid.");
        assert.equal(await first.getAttribute("data-source-state"),"none");
        assert.equal(await name.getAttribute("title"),context);
        await name.click();
        await choice.hover();
        assert.equal(await choice.getAttribute("title"),context);
        const book=reason.getByRole("button",{name:/Show supporting evidence for First condition/});
        await book.hover();
        assert.equal(await book.getAttribute("title"),context);
        await book.click();
        const proof=reason.locator(".fr-source-body");
        assert.match(await proof.innerText(),/Library guidance · Citric acid/);
        assert.doesNotMatch(await proof.innerText(),/Verified source|Food and type verified|Second condition/);
        assert.equal(await proof.locator("a").getAttribute("href"),"https://medlineplus.gov/example.html");
        await reason.getByRole("button",{name:"Cancel"}).click();
        await citric.locator("[data-fr=term-edit]").click();
        await termInput.fill("unrelated ingredient");
        await termInput.press("Enter");
        assert.equal(await name.getAttribute("title"),"Unverified");
        await root.locator("[data-table-action=undo]").click();
        await root.locator("[data-table-action=undo]").click();
        assert.equal(await name.getAttribute("title"),expected);
        await row("No nitrates").locator(".fr-book[data-source-state=none]").click();
        assert.match(await popup.innerText(),/AI suggestion · Unverified/);
        await page.keyboard.press("Escape");
        await row("No nitrites").locator(".fr-book[data-source-state=none]").click();
        assert.match(await popup.innerText(),/No verified supporting evidence/);
        assert.deepEqual(calls,[]);
        await popup.locator("[data-fr=find-source]").click();
        await root.locator(".hc-dialog[open]").waitFor();
        await page.keyboard.press("Escape");
        assert.ok(!calls.includes("review"));
        mismatched=true;
        await page.reload();
        await citric.locator(".fr-book[data-source-state=error]").first().waitFor();
        assert.equal(await name.getAttribute("title"),"Verification error");
        await first.click();
        assert.match(await popup.innerText(),/Verification error/);
        assert.equal(await popup.locator("article").count(),0);
        console.log(JSON.stringify({errors}));
    } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
