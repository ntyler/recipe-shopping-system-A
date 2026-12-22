const assert = require("node:assert/strict");

// Exercise provider failures with real browser File objects. No file on disk is
// changed, and all requests in this scenario must stay in the browser.
module.exports = async function checkReads({page, form, image, textFile, verify, snap}) {
    const files = form.locator("input[name=attachment]");
    const submit = form.locator("[type=submit]");
    const cards = form.locator("[data-files]");
    const clear = form.locator("[data-clear]");
    const state = name => cards.locator('[data-state="' + name + '"]');
    const button = name => form.getByRole("button",{name,exact:true});
    const pending = () => cards.locator('[data-state="reading"],[data-state="validating"]').first().waitFor({state:"hidden"});
    const requests = [];
    const intercept = route => {
        requests.push(route.request().postDataBuffer());
        return route.fulfill({json:{ok:false,errors:["A temporary upload error."]}});
    };
    await page.route("**/feedback/submit", intercept);

    // Each individual file can return bad metadata, refuse a read, or return
    // incomplete data. The next selection also clears the previous FileList.
    const select = (...specs) => files.evaluate((field, specs) => {
        window.attempts ??= {};
        const batch = new DataTransfer();
        for (const [name, contents, mode] of specs) {
            const file = new File([contents], name, {type:"text/plain"});
            const original = file.arrayBuffer.bind(file);
            window.attempts[name] = 0;
            if (mode === "zero") Object.defineProperty(file, "size", {value:0});
            file.arrayBuffer = async () => {
                const attempt = ++window.attempts[name];
                if (mode === "delay") await new Promise(resolve => { window.finishRead = resolve; });
                if (mode === "unavailable" || (mode === "retry" && attempt < 4) ||
                    (mode === "temporary" && attempt === 1)) throw new DOMException("", "NotReadableError");
                if (mode === "partial" && attempt === 1) return new ArrayBuffer(3);
                if (mode === "short") return new ArrayBuffer(0);
                return original();
            };
            batch.items.add(file);
        }
        field.files = batch.files;
        field.dispatchEvent(new Event("change"));
        field.value = "";
    }, specs);

    await select(["initial.txt","verified bytes","zero"], ["second.txt","second","temporary"]);
    await select(["third.txt","third","partial"]);
    await pending();
    assert.equal(await state("ready").count(),3);
    assert.deepEqual(await page.evaluate(()=>window.attempts),{"initial.txt":1,"second.txt":2,"third.txt":2});
    await submit.click();
    await form.getByText("A temporary upload error.").waitFor();
    assert.equal(requests.length,1);
    assert.ok(requests[0].includes(Buffer.from("verified bytes")));
    assert.equal(await state("failed").count(),3);
    assert.ok(await submit.isEnabled());
    await clear.click();

    // Neither a pending nor a failed file may cause a partial submission.
    await select(["valid.txt","keep"], ["cloud.txt","data","unavailable"]);
    await state("ready").waitFor();
    assert.ok(await submit.isDisabled());
    await form.evaluate(f => f.requestSubmit());
    await state("unreadable").waitFor();
    assert.ok(await submit.isDisabled());
    assert.equal(await page.evaluate(()=>window.attempts["cloud.txt"]),3);
    await form.evaluate(f => f.requestSubmit());
    await files.setInputFiles(image);
    await pending();
    assert.equal(await state("ready").count(),2);
    assert.equal(await state("unreadable").count(),1);
    assert.equal(requests.length,1);
    assert.equal(await form.locator("[name=subject]").inputValue(),"Shopping list quantities");
    assert.match(await form.locator("[name=description]").inputValue(), /quantities changed/);
    assert.equal(await form.locator("[name=feedback_type]").inputValue(),"Shopping List Issue");
    for (const width of [1440,390,320]) {
        await page.setViewportSize({width,height:width === 1440 ? 1080 : 844});
        for (const theme of ["light","dark"]) {
            await page.evaluate(t=>window.aiPantryTheme.setPreference(t),theme);
            await cards.evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
            await verify();
            if (width !== 320) await snap("read-recovery-"+width+"-"+theme);
        }
    }
    const choose = page.waitForEvent("filechooser");
    await button("Choose again for cloud.txt").click();
    await (await choose).setFiles(textFile);
    await pending();
    assert.equal(await state("ready").count(),3);
    assert.ok(await submit.isEnabled());
    await clear.click();
    await page.setViewportSize({width:1440,height:1080});

    await select(["later.txt","notes","retry"]);
    await state("unreadable").waitFor();
    await button("Retry later.txt").click();
    await state("ready").waitFor();
    assert.equal(await page.evaluate(()=>window.attempts["later.txt"]),4);
    await select(["short.txt","notes","short"]);
    await state("unreadable").waitFor();
    assert.equal(await state("duplicate").count(),0);
    await button("Remove short.txt").click();
    assert.ok(await submit.isEnabled());
    await clear.click();

    await select(["removed.txt","old","delay"], ["remaining.txt","keep"]);
    await page.waitForFunction(()=>window.attempts["removed.txt"] === 1);
    await button("Remove removed.txt").click();
    await pending();
    assert.equal(await state("ready").count(),1);
    assert.equal(await state("ready").locator("b").textContent(),"remaining.txt");
    await page.evaluate(()=>window.finishRead());
    await select(["stale.txt","old","delay"], ["queued.txt","queued"]);
    await page.waitForFunction(()=>window.attempts["stale.txt"] === 1);
    await clear.click();
    await select(["new.txt","new"]);
    await pending();
    await page.evaluate(()=>window.finishRead());
    assert.equal(await page.evaluate(()=>window.attempts["queued.txt"]),0);
    assert.equal(await state("ready").count(),1);
    assert.equal(await state("ready").locator("b").textContent(),"new.txt");
    await clear.click();

    await files.setInputFiles([textFile,{...textFile,buffer:Buffer.from("Example".toLowerCase())}]);
    await pending();
    assert.equal(await state("ready").count(),2);
    // Index errors by upload order, even with identical names and sizes.
    await page.route("**/feedback/submit", route => route.fulfill({
        json:{ok:false,errors:["Rejected"],file_errors:{"1":"Check the file contents."}}
    }), {times:1});
    await submit.click();
    await state("invalid").getByText("Check the file contents.").waitFor();
    assert.equal(await state("ready").count(),1);
    assert.equal(await cards.locator(".feedback-file").first().getAttribute("data-state"),"ready");
    assert.ok(await submit.isDisabled());
    await clear.click();
    assert.equal(await files.evaluate(el => el.files.length),0);
    const pdf = {name:"Recipe.pdf",mimeType:"application/pdf",buffer:Buffer.from("%PDF-1.4\n%fixture")};
    await files.setInputFiles([image,pdf,{...image,name:"other.png"}]);
    await pending();
    assert.equal(await state("ready").count(),2);
    assert.match(await state("duplicate").innerText(), /Already attached as feedback.png/);
    assert.ok(await submit.isEnabled());
    await cards.evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
    await snap("duplicate");
    await submit.click();
    await form.getByText("A temporary upload error.").waitFor();
    assert.equal(requests.length,2);
    assert.ok(!requests[1].includes(Buffer.from('filename="other.png"')));
    await button("Dismiss other.png").click();
    assert.equal(await state("duplicate").count(),0);
    await clear.click();
    await page.unroute("**/feedback/submit", intercept);
};
