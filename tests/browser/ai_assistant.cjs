const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require(process.argv[1]);
const {cookie, screens} = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const base = process.argv[2];

(async () => {
    const browser = await chromium.launch({channel: process.env.AI_PANTRY_BROWSER_CHANNEL || "chrome"});
    const errors = [];
    const page = await browser.newPage({viewport:{width:1600,height:960}, reducedMotion:"reduce"});
    page.setDefaultTimeout(12000);
    page.on("pageerror", error => errors.push(error.message));
    page.on("requestfailed", req => {
        if (req.failure().errorText !== "net::ERR_ABORTED")
            errors.push(req.failure().errorText + " " + new URL(req.url()).pathname);
    });
    page.on("console", msg => {
        if (["error","warning"].includes(msg.type())) errors.push(msg.text().slice(0,180));
    });
    await page.route("**/*", route => {
        const url = new URL(route.request().url());
        // Use the signed-in fixture instead of the hosted Firebase modules.
        if (url.origin === "https://www.gstatic.com" && url.pathname.includes("firebasejs/")) {
            const names = ["initializeApp", "getAnalytics", "getAuth", "onAuthStateChanged",
                "browserLocalPersistence", "browserSessionPersistence", "setPersistence",
                "signInWithEmailAndPassword", "createUserWithEmailAndPassword", "sendPasswordResetEmail",
                "signInWithPopup", "GoogleAuthProvider", "signOut", "sendEmailVerification"];
            return route.fulfill({contentType:"text/javascript",
                body:names.map(n=>"export function "+n+"(){return {}}").join("\n")});
        }
        if (url.origin !== base) return route.fulfill({body:""});
        // Avoid hundreds of simultaneous loopback connections on Windows.
        // Only serve static scripts and styles, using the app's actual files.
        if (/^\/static\/(?:js|css)\/[\w.-]+\.(?:js|css)$/.test(url.pathname)) {
            const file = path.join(__dirname, "../../PushShoppingList", url.pathname);
            if (require("node:fs").existsSync(file)) return route.fulfill({path:file});
        }
        if (url.pathname === "/api/device-status") return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    const panel = page.locator("#aiAssistant");
    const button = name => panel.getByRole("button",{name,exact:true});
    async function shot(name) {
        assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
        if (screens) {
            await page.screenshot({path:screens+"/"+name+".png",animations:"disabled"});
            await panel.screenshot({path:screens+"/"+name+"-panel.png",animations:"disabled"});
        }
    }
    async function say(text) {
        await panel.locator("textarea").fill(text);
        await button("Send message").click();
        await panel.getByText(text,{exact:true}).waitFor();
    }
    try {
        await page.context().addCookies([{...cookie,url:base}]);
        await page.goto(base+"/");
        await page.locator(".app-sidebar [data-open-assistant]").waitFor();
        assert.equal(new URL(page.url()).origin,base);
        assert.ok((await page.title()).length > 0);
        assert.equal(await page.locator("vite-error-overlay,webpack-dev-server-client-overlay").count(),0);
        await page.evaluate(()=>window.aiPantryTheme.setPreference("dark"));
        await page.locator(".app-sidebar [data-open-assistant]").click();
        await panel.locator(".aa-prompts button").first().waitFor();
        await shot("welcome");
        await say("Take me to my pantry");
        await page.locator("#aiPantrySection").waitFor();
        await say("Plan dinners and shop");
        await button("Confirm").waitFor();
        await shot("plan");
        await button("Confirm").click();
        await button("Undo").waitFor();
        await shot("saved");
        await button("Undo").click();
        await panel.getByText("Change undone.").waitFor();
        await button("New chat").click();
        await panel.getByText("How can I help?").waitFor();
        await say("Add milk to my shopping list");
        await button("Cancel").click();
        await panel.getByText(/Cancelled/).waitFor();
        await button("Close assistant").click();
        await page.locator(".assistant-shortcut").click();
        await button("Chat history").click();
        await panel.locator(".aa-chat").filter({hasText:"Take me to my pantry"}).click();
        await panel.getByText("Change undone.").waitFor();
        await button("Close assistant").click();
        await page.setViewportSize({width:390,height:844});
        await page.locator("[data-app-mobile-nav-toggle]").click();
        await page.locator("[data-app-mobile-nav-drawer] [data-open-assistant]").click();
        await panel.getByText("Change undone.").waitFor();
        await shot("mobile");
        await button("New chat").click();
        await panel.getByText("How can I help?").waitFor();
        await shot("mobile-welcome");
        await button("Close assistant").click();
        console.log(JSON.stringify({errors}));
    } catch(err) {
        if(screens) await page.screenshot({path:screens+"/failure.png"});
        console.error("Assistant error",await panel.locator("[data-error]").textContent({timeout:1000}).catch(()=>""),errors.slice(0,3));
        throw err;
    } finally { await browser.close(); }
})().catch(error=>{ console.error(error);process.exitCode=1; });
