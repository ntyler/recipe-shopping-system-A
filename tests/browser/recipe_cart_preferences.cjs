const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
const assert = require("node:assert/strict");
const base = process.argv[2];
const data = JSON.parse(require("node:fs").readFileSync(0,"utf8"));

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const errors = [];
    async function device(cookie,width,height) {
        // Each page gets its own independent cookie jar and browser storage.
        const page = await browser.newPage({viewport:{width,height},hasTouch:true,reducedMotion:"reduce"});
        page.setDefaultTimeout(15000);
        let reads = 0, writes = 0, drafts = 0;
        page.on("request",req=>{
            const path = new URL(req.url()).pathname;
            if (path === "/api/recipe-library/cart/draft") drafts++;
            if (path !== "/api/recipe-library/cart/preferences") return;
            if (req.method() === "GET") reads++;
            else writes++;
        });
        page.on("pageerror",error=>errors.push(error.stack));
        page.on("console",message=>{ if (message.type()==="error") errors.push(message.text()); });
        await page.context().addCookies([{...cookie,url:base}]);
        await page.route("**/*",route=>{
            const {origin,pathname} = new URL(route.request().url());
            if (origin !== base || pathname === "/static/js/firebase-auth.js")
                return route.fulfill({contentType:"text/javascript",body:""});
            if (pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
            return route.continue();
        });
        await page.goto(base+"/recipes#recipesPage",{waitUntil:"domcontentloaded",timeout:30000});
        const root = page.locator("#currentRecipeUrlLogCard.rl");
        const recipe = url => root.locator('.rl-card[data-recipe-url="'+url+'"]');
        const card = recipe(data.url).locator(data.combined ? ".rl-cart" : ".in-cart");
        await card.waitFor();
        assert.match(await page.title(),/Recipes|AI Pantry/);
        assert.equal(new URL(page.url()).pathname,"/recipes");
        const dialog = root.locator(".rl-review");
        const button = name => dialog.getByRole("button",{name,exact:true});
        const check = name => dialog.getByRole("checkbox",{name,exact:true});
        const layout = () => dialog.locator(".rl-reset-toggle").evaluateAll(rows=>rows.map(
            row=>row.getAttribute("aria-expanded")==="true"));
        async function open() {
            if (data.combined) {
                const choose = root.locator('.rl-toolbar [data-action="select"]');
                if (await choose.getAttribute("aria-pressed") !== "true") {
                    await choose.tap();
                    const urls = width < 500 ? [data.combined,data.url] : [data.url,data.combined];
                    for (const url of urls) await recipe(url).locator("h3 a").tap();
                }
                await root.locator(".rl-bulk [data-cart=add]").tap();
                await dialog.locator("[data-apply]:enabled").waitFor();
                assert.equal(await dialog.getAttribute("data-cart-mode"),"bulk");
                return;
            }
            await card.tap();
            await dialog.locator(".rl-add-ingredient:visible,.rl-ingredient-form:visible").first().waitFor();
        }
        async function close() {
            await dialog.locator("header [data-close]").tap();
            await dialog.waitFor({state:"hidden"});
        }
        function saved(match) {
            return page.waitForResponse(response=>response.request().method()==="POST" &&
                response.url().includes("/api/recipe-library/cart/preferences") &&
                response.ok() && match(response.request().postDataJSON()));
        }
        async function shot(name) {
            if (process.env.RECIPE_SCREENSHOTS) await dialog.screenshot({
                path:process.env.RECIPE_SCREENSHOTS+"/"+name+".png",animations:"disabled"
            });
        }
        return {page,dialog,button,check,layout,open,close,saved,shot,reads:()=>reads,writes:()=>writes,drafts:()=>drafts};
    }
    try {
        const desktop = await device(data.desktop,1440,960);
        const phone = await device(data.phone,390,844);
        if (data.liveCart || data.liveScroll || data.liveRows || data.bulkRows || data.combined) {
            try {
                if (data.combined && data.liveScroll) await combinedScroll(desktop,phone);
                else if (data.combined) await combinedRows(desktop,phone);
                else if (data.bulkRows) await bulkRows(desktop,phone);
                else if (data.liveRows) await liveRows(desktop,phone);
                else if (data.liveScroll) await liveScroll(desktop,phone);
                else await require("./recipe_cart_live.cjs")(desktop,phone);
            } catch (error) {
                for (const [name,device] of Object.entries({desktop,phone})) {
                    if (await device.dialog.isVisible()) await device.shot("error-" + name);
                }
                throw error;
            }
            console.log(JSON.stringify({errors}));
            return;
        }
        await desktop.page.evaluate(({url,legacy})=>{
            const scope = JSON.stringify(["user-a",url]);
            localStorage.setItem("recipe-cart-groups:"+scope,JSON.stringify(["added"]));
            localStorage.setItem("recipe-cart-selection:"+scope,JSON.stringify(legacy));
        },data);
        const imported = desktop.saved(body=>body.defaults?.selected?.length===1);
        await desktop.open();
        await imported;
        assert.ok(await desktop.check("Cilantro").isChecked());
        await phone.open();
        assert.deepEqual(await phone.layout(),[true,false,false]);
        assert.ok(await phone.check("Cilantro").isChecked());
        // Keep both dialogs open. A layout update should not be echoed as a write.
        await desktop.button("Modified (2)").tap();
        await phone.check("Shrimp").waitFor();
        assert.deepEqual(await phone.layout(),[true,false,true]);
        assert.equal(phone.writes(),0);
        // Simultaneous taps must converge, regardless of POST ordering.
        await Promise.all([desktop.check("Avocado").tap(),phone.check("Shrimp").tap()]);
        for (const device of [desktop,phone]) {
            await device.button("Reset selected (3)").waitFor();
            for (const name of ["Avocado","Shrimp","Cilantro"]) assert.ok(await device.check(name).isChecked());
            assert.ok(await device.check("Deselect all added ingredients").isChecked());
        }
        await desktop.shot("live-desktop");
        // A remote update must leave a local unsaved ingredient form intact.
        await phone.dialog.locator(".rl-add-ingredient").tap();
        const form = phone.dialog.locator(".rl-ingredient-form");
        const field = form.getByPlaceholder("e.g. Cilantro");
        await field.fill("Mint");
        await desktop.check("Avocado").tap();
        // The form temporarily hides the footer actions while we type.
        await phone.dialog.locator("[data-reset-selected]").filter({hasText:"Reset selected (2)"})
            .waitFor({state:"attached"});
        assert.equal(await field.inputValue(),"Mint");
        assert.ok(await field.evaluate(el=>el===document.activeElement));
        await form.getByRole("button",{name:"Cancel"}).tap();
        await phone.button("Reset selected (2)").waitFor();
        assert.ok(await phone.check("Cilantro").isChecked());
        assert.ok(await phone.check("Shrimp").isChecked());
        assert.ok(!await phone.check("Avocado").isChecked());
        await phone.shot("live-phone");
        const folded = phone.saved(body=>body.changes?.expanded?.length===0);
        await phone.button("Collapse all").tap();
        await folded;
        await desktop.dialog.locator(".rl-reset-options:visible").first().waitFor({state:"hidden"});
        await desktop.button("Reset selected (2)").waitFor();
        const desktopWrites = desktop.writes();
        const cleared = phone.saved(body=>body.changes?.selected?.length===0);
        await phone.button("Clear selection").tap();
        await cleared;
        await desktop.button("Open shopping list").waitFor();
        assert.deepEqual(await desktop.layout(),[false,false,false]);
        assert.equal(await desktop.dialog.locator(".rl-reset-groups :checked,.rl-reset-groups :indeterminate").count(),0);
        assert.equal(desktop.writes(),desktopWrites);
        assert.ok(phone.reads()>0 && desktop.reads()>0);
        await desktop.shot("cleared-desktop");
        await Promise.all([desktop.close(),phone.close()]);
        const closed = phone.reads();
        await desktop.open();
        assert.deepEqual(await desktop.layout(),[false,false,false]);
        await desktop.button("Open shopping list").waitFor();
        await desktop.dialog.locator(".rl-reset-groups input:checked").waitFor({state:"detached"});
        assert.equal(phone.reads(),closed);
        console.log(JSON.stringify({errors}));
    } finally { await browser.close(); }
})();

async function combinedRows(desktop,phone) {
    const group = (device,kind) => device.dialog.locator(".rl-line-group.rl-"+kind);
    const onion = device => group(device,"check").locator("details").filter({hasText:"Onion"});
    const command = (device,verb,title) => device.button(verb+" all ingredients"+(title?" in "+title:""));
    async function expectRows(check,buy,covered) {
        for (const device of [desktop,phone]) {
            const dialog = await device.dialog.elementHandle();
            await device.page.waitForFunction(({dialog,counts}) => {
                const groups = dialog.querySelectorAll(".rl-line-group");
                return groups.length === 3 && [...groups].every((group,i) =>
                    group.querySelectorAll("details[open]").length === counts[i]);
            },{dialog,counts:[check,buy,covered]});
        }
    }
    await desktop.open();
    await phone.open();
    await expectRows(0,0,0);
    const purchases = await group(desktop,"buy").locator("details").count();
    assert.ok(purchases >= 2);
    const saved = desktop.saved(body => !!body.preview_id && !body.url && body.changes.open_rows.length===1);
    await onion(desktop).locator("summary").tap();
    await saved;
    await expectRows(1,0,0);
    assert.equal(phone.writes(),0);
    await onion(phone).locator("summary").press("Space");
    await expectRows(0,0,0);
    await Promise.all([command(phone,"Expand","To buy").tap(),command(desktop,"Expand","Already covered").tap()]);
    await expectRows(0,purchases,1);
    await command(desktop,"Collapse","To buy").tap();
    await expectRows(0,0,1);
    const writes = phone.writes();
    await command(phone,"Expand").tap();
    await expectRows(3,purchases,1);
    assert.equal(phone.writes(),writes+1);
    await phone.shot("combined-phone");
    await desktop.shot("combined-desktop");
    // Recalculating the preview on one device preserves its row subscription.
    const quantity = desktop.dialog.locator(".rl-review-recipes input").first();
    await quantity.fill("9");
    await desktop.dialog.locator("[data-apply]:enabled").waitFor();
    await expectRows(3,purchases,1);
    await command(desktop,"Collapse").tap();
    await expectRows(0,0,0);
    await command(phone,"Expand","Needs review").tap();
    await phone.close();
    await phone.open();
    await expectRows(3,0,0);
    assert.equal(await quantity.inputValue(),"9");
    // A remote collapse should neither discard nor publish an unfinished total.
    const amount = device => onion(device).locator(".rl-total-editor input");
    await amount(desktop).fill("2/");
    await command(phone,"Collapse").tap();
    await expectRows(0,0,0);
    await command(phone,"Expand","Needs review").tap();
    await expectRows(3,0,0);
    assert.equal(await amount(desktop).inputValue(),"2/");
    assert.notEqual(await amount(phone).inputValue(),"2/");
    await onion(desktop).getByRole("button",{name:"Cancel edit"}).tap();
    assert.ok(await desktop.dialog.locator("[data-apply]").isEnabled());
    assert.equal(phone.drafts()+desktop.drafts(),0);
    for (const device of [desktop,phone])
        assert.ok(await device.dialog.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
}

async function bulkRows(desktop,phone) {
    const action = (device,verb,section) => device.button(verb + " all ingredients" + (section ? " in " + section : ""));
    const expectRows = async counts => {
        for (const device of [desktop,phone]) {
            const panel = await device.dialog.locator(".rl-review-lines:visible").elementHandle();
            await device.page.waitForFunction(({panel,counts}) => {
                const groups = [...panel.querySelectorAll(".rl-line-group")];
                return groups.length === counts.length &&
                    groups.every((group,i)=>group.querySelectorAll("details[open]").length===counts[i]);
            },{panel,counts});
            assert.ok(await panel.evaluate(el => [el,...el.querySelectorAll(".rl-line-heading,.rl-row-overview,.rl-row-actions")]
                .every(node => node.scrollWidth <= node.clientWidth + 1)));
            const total = counts.reduce((n,x)=>n+x,0);
            assert.equal(await action(device,"Expand").isDisabled(),total===6);
            assert.equal(await action(device,"Collapse").isDisabled(),total===0);
        }
    };
    await phone.page.setViewportSize({width:320,height:568});
    await desktop.open();
    await phone.open();
    await expectRows([0,0,0]);
    await action(desktop,"Expand","Needs review").press("Enter");
    await expectRows([3,0,0]);
    assert.ok(await action(desktop,"Collapse","Needs review").evaluate(el=>document.activeElement===el));
    assert.equal(desktop.writes(),1);
    assert.equal(phone.writes(),0);
    await Promise.all([action(desktop,"Collapse","Needs review").tap(),action(phone,"Expand","To buy").tap()]);
    await expectRows([0,2,0]);
    await action(phone,"Expand","Already covered").tap();
    await expectRows([0,2,1]);
    await action(desktop,"Collapse","To buy").tap();
    await expectRows([0,0,1]);
    await action(phone,"Collapse","Already covered").tap();
    await expectRows([0,0,0]);
    const writes = phone.writes();
    await action(phone,"Expand").tap();
    await expectRows([3,2,1]);
    assert.equal(phone.writes(),writes+1);
    await desktop.shot("expanded-desktop");
    await phone.shot("expanded-phone");
    // A single exception leaves both actions available in the section.
    await desktop.dialog.locator(".rl-check summary").first().tap();
    await expectRows([2,2,1]);
    for (const verb of ["Expand","Collapse"])
        assert.ok(await action(phone,verb,"Needs review").isEnabled());
    const total = device => device.dialog.getByLabel("Whole list total for Shrimp",{exact:true});
    await total(desktop).fill("7/");
    await phone.page.waitForFunction(el=>el.value==="7/",await total(phone).elementHandle());
    await action(phone,"Collapse").tap();
    await expectRows([0,0,0]);
    await phone.close();
    await phone.open();
    await expectRows([0,0,0]);
    await action(desktop,"Expand","Needs review").tap();
    await expectRows([3,0,0]);
    for (const device of [desktop,phone]) assert.equal(await total(device).inputValue(),"7/");
    await phone.button("Cancel edit").tap();
    await desktop.page.waitForFunction(el=>el.value!=="7/",await total(desktop).elementHandle());
    await action(desktop,"Collapse").tap();
    await expectRows([0,0,0]);
    await phone.shot("collapsed-rows-phone");
}

async function liveRows(desktop,phone) {
    const row = (device,group,name) => device.dialog.locator(".rl-" + group + " details:visible")
        .filter({has:device.page.getByText(name,{exact:true})});
    const onion = device => row(device,"check","Onion");
    const lemon = device => row(device,"buy","Lemon juice");
    const salt = device => row(device,"covered","Salt");
    const toggle = item => item.locator("summary").tap();
    async function expectOpen(device,item,open=true) {
        const el = await item.elementHandle();
        await device.page.waitForFunction(({el,open})=>el.isConnected && el.open===open,{el,open});
        if (open) await item.locator(".rl-total-editor input").waitFor();
    }
    await desktop.open();
    await phone.open();
    await toggle(onion(desktop));
    await expectOpen(phone,onion(phone));
    assert.equal(phone.writes(),0);
    // Independent simultaneous changes must merge across sections.
    await Promise.all([toggle(lemon(desktop)),toggle(salt(phone))]);
    for (const device of [desktop,phone]) {
        for (const item of [onion,lemon,salt]) await expectOpen(device,item(device));
    }
    await phone.shot("open-rows-phone");
    await desktop.shot("open-rows-desktop");
    await onion(phone).locator("summary").press("Space");
    await expectOpen(desktop,onion(desktop),false);
    await toggle(salt(desktop));
    await expectOpen(phone,salt(phone),false);
    // Closing a row on the other device must preserve an unfinished amount.
    await lemon(desktop).locator("input").fill("2/");
    await phone.page.waitForFunction(el=>el.value==="2/" && el===document.activeElement,
        await lemon(phone).locator("input").elementHandle());
    await toggle(lemon(phone));
    await expectOpen(desktop,lemon(desktop),false);
    await desktop.close();
    await desktop.open();
    await expectOpen(desktop,lemon(desktop),false);
    await toggle(lemon(desktop));
    await expectOpen(phone,lemon(phone));
    for (const device of [desktop,phone]) assert.equal(await lemon(device).locator("input").inputValue(),"2/");
    await lemon(phone).getByRole("button",{name:"Cancel edit"}).tap();
    await desktop.page.waitForFunction(el=>el.value!=="2/",await lemon(desktop).locator("input").elementHandle());
    await toggle(salt(phone));
    await phone.close();
    await expectOpen(desktop,salt(desktop));
    await phone.open();
    await expectOpen(phone,salt(phone));
    await expectOpen(phone,lemon(phone));
    await expectOpen(phone,onion(phone),false);
}

function scrollControls() {
    const body = device => device.dialog.locator(".rl-review-body");
    const move = (row,offset) => row.evaluate((el,offset) => {
        const container = el.closest(".rl-review-body");
        container.scrollTop += el.getBoundingClientRect().top - container.getBoundingClientRect().top + offset;
    },offset);
    async function aligned(device,row,offset) {
        const el = await row.elementHandle();
        await device.page.waitForFunction(({el,offset}) => Math.abs(el.getBoundingClientRect().top -
            el.closest(".rl-review-body").getBoundingClientRect().top + offset) <= 2,{el,offset});
    }
    async function edge(device,bottom) {
        const el = await body(device).elementHandle();
        await device.page.waitForFunction(({el,bottom}) => Math.abs(el.scrollTop -
            (bottom ? el.scrollHeight - el.clientHeight : 0)) <= 1,{el,bottom});
    }
    return {body,move,aligned,edge};
}

async function combinedScroll(desktop,phone) {
    const {body,move,aligned,edge} = scrollControls();
    const recipe = device => device.dialog.locator('[data-cart-anchor="recipe:1"]');
    const shrimp = device => device.dialog.locator(".rl-check details").filter({hasText:"Shrimp"});
    const buy = device => device.dialog.locator(".rl-line-group.rl-buy");
    await phone.page.setViewportSize({width:320,height:568});
    await desktop.open();
    await phone.open();
    await desktop.button("Expand all ingredients").tap();
    await phone.page.waitForFunction(el=>el.querySelectorAll("details[open]").length===8,
        await body(phone).elementHandle());
    const writes = phone.writes();
    await move(recipe(desktop),7);
    await aligned(phone,recipe(phone),7);
    await move(shrimp(desktop),13);
    await aligned(phone,shrimp(phone),13);
    assert.equal(phone.writes(),writes);
    await desktop.shot("combined-scroll-desktop");
    await phone.shot("combined-scroll-phone");
    // Restore after the asynchronous review has recreated the expanded rows.
    await phone.close();
    await phone.open();
    await aligned(phone,shrimp(phone),13);
    const desktopWrites = desktop.writes();
    await body(phone).evaluate(el=>el.scrollTop=el.scrollHeight);
    await edge(desktop,true);
    await move(buy(phone),6);
    await phone.close();
    await aligned(desktop,buy(desktop),6);
    assert.equal(desktop.writes(),desktopWrites);
    await phone.open();
    await aligned(phone,buy(phone),6);
    await body(desktop).evaluate(el=>el.scrollTop=0);
    await edge(phone,false);
    // A temporary skip can leave the other device without the target row.
    // Match relative progress without changing that device's recipe choices.
    const action = recipe(phone).locator("select");
    await action.selectOption("skip");
    await phone.dialog.locator("[data-apply]:enabled").waitFor();
    assert.equal(await shrimp(phone).count(),0);
    await move(shrimp(desktop),17);
    const fraction = await body(desktop).evaluate(el=>el.scrollTop/(el.scrollHeight-el.clientHeight));
    await phone.page.waitForFunction(({el,fraction})=>el.scrollTop>0 &&
        Math.abs(el.scrollTop - fraction*(el.scrollHeight-el.clientHeight)) <= 2,
        {el:await body(phone).elementHandle(),fraction});
    assert.equal(await action.inputValue(),"skip");
    await body(desktop).evaluate(el=>el.scrollTop=0);
    await edge(phone,false);
    assert.equal(desktop.drafts()+phone.drafts(),0);
}

async function liveScroll(desktop,phone) {
    const {body,move,aligned,edge} = scrollControls();
    const serving = device => device.dialog.locator("footer .rl-quantity input");
    const group = device => device.dialog.locator('[data-cart-anchor="changed"]');
    const line = device => device.dialog.locator("details[data-quantity-id]:visible").nth(2);
    await phone.page.setViewportSize({width:320,height:568});
    await desktop.open();
    await phone.open();
    await desktop.button("Expand all").tap();
    await phone.check("Shrimp").waitFor();
    // Reopening a shared serving preview rebuilds the ingredient rows
    // asynchronously. Its scroll should be restored after those rows exist.
    await serving(desktop).fill("6");
    await phone.dialog.locator("[data-apply]:visible:enabled").waitFor();
    await move(line(desktop),9);
    await aligned(phone,line(phone),9);
    await phone.close();
    await phone.open();
    await phone.dialog.locator("[data-apply]:visible:enabled").waitFor();
    await aligned(phone,line(phone),9);
    assert.equal(await serving(phone).inputValue(),"6");
    await phone.dialog.locator("footer [data-close]").tap();
    await desktop.button("Open shopping list").waitFor();
    await phone.open();
    // The desktop may still have focus from entering the preview above.
    const selected = phone.page.waitForResponse(response => response.url().endsWith("/cart/draft") &&
        response.request().postDataJSON().cursor?.field === "servings" && response.ok());
    await serving(phone).selectText();
    await selected;
    await desktop.page.waitForFunction(input=>input===document.activeElement &&
        input.selectionStart===0 && input.selectionEnd===1,await serving(desktop).elementHandle());
    const phoneWrites = phone.drafts();
    await move(group(desktop),7);
    await aligned(phone,group(phone),7);
    await move(line(desktop),12);
    await aligned(phone,line(phone),12);
    assert.equal(phone.drafts(),phoneWrites);
    assert.ok(await serving(phone).evaluate(el=>el===document.activeElement && el.selectionEnd===1));
    await phone.shot("scroll-phone");
    await desktop.shot("scroll-desktop");
    const desktopWrites = desktop.drafts();
    await body(phone).evaluate(el=>el.scrollTop=el.scrollHeight);
    await edge(desktop,true);
    assert.equal(desktop.drafts(),desktopWrites);
    // Close the sender immediately after a move, then reopen it with both
    // the original serving selection and the new ingredient in view.
    await move(line(phone),5);
    await phone.close();
    await aligned(desktop,line(desktop),5);
    await phone.open();
    await aligned(phone,line(phone),5);
    assert.ok(await serving(phone).evaluate(el=>el===document.activeElement && el.selectionEnd===1));
    await body(desktop).evaluate(el=>el.scrollTop=0);
    await edge(phone,false);
}
