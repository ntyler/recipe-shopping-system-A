const assert = require("node:assert/strict");

module.exports = async function ticketWorkflow({page, feedback, verify, snap, textFile}) {
    const size = (width) => page.setViewportSize({width,height:width <= 430 ? 844 : 1080});
    const mode = name => feedback.locator('[data-mode="'+name+'"]');
    const composer = name => feedback.locator('[data-compose="'+name+'"]');
    const tab = name => feedback.locator('[data-desk-tab="'+name+'"]');
    const staff = feedback.locator("#admin-feedback-FB-1001");
    const mine = feedback.locator("#feedback-FB-1001");
    const top = () => page.locator("[data-app-content]").evaluate(el => { el.scrollTop = 0; });
    const queue = feedback.locator("[data-desk-list=admin]");
    const row = queue.locator('[data-ticket="FB-1001"]');
    await size(1920);
    await tab("admin").click();
    await top();
    await verify();
    await snap("admin-queue");
    assert.deepEqual(await queue.locator("[data-scope]").evaluateAll(buttons => buttons.map(b => b.dataset.scope)), ["open","closed"]);
    assert.equal(await queue.locator("[data-scope=open]").getAttribute("aria-pressed"), "true");
    assert.ok(await queue.locator("[data-reset]").isHidden());
    assert.equal(await queue.locator(".desk-row:visible").count(), 2);
    await queue.locator("[data-filter=search]").fill("cooking time");
    assert.equal(await queue.locator(".desk-row:visible").count(), 1);
    await queue.locator("[data-filter-toggle]").click();
    await queue.locator("[data-filter=status]").selectOption("Resolved");
    assert.equal(await queue.locator("[data-scope=closed]").getAttribute("aria-pressed"), "true");
    await queue.getByText("No tickets match these filters.").waitFor();
    await queue.locator("[data-scope=open]").click();
    assert.equal(await queue.locator("[data-filter=status]").inputValue(), "");
    assert.equal(await queue.locator(".desk-row:visible").count(), 1);
    await queue.locator("[data-scope=closed]").click();
    await queue.locator("[data-reset]").click();
    assert.equal(await queue.locator("[data-scope=open]").getAttribute("aria-pressed"), "true");
    await queue.locator("[data-filter-toggle]").click();
    await queue.locator("[data-scope=closed]").click();
    assert.equal(await queue.locator(".desk-row:visible").count(), 0);
    await queue.locator("[data-scope=open]").click();
    await row.locator(".desk-preview summary").click();
    assert.ok(await row.getByText(/30-minute filter would help/).isVisible());
    assert.ok(await queue.isVisible());
    assert.equal(await queue.locator(".desk-file-count").innerText(), "8");
    await snap("expanded-ticket");
    await row.locator("[data-view-ticket]").click();
    await staff.waitFor();
    const manage = staff.locator("[data-manage]");
    await manage.locator("[name=assigned_to]").selectOption("user-a");
    await manage.locator("[name=priority]").selectOption("High");
    await manage.locator("[name=status]").selectOption("In Progress");
    await manage.locator("[type=submit]").click();
    await staff.locator('.desk-badge[data-status="In Progress"]').waitFor();

    const editor = composer("reply").locator("textarea");
    await editor.fill("Thanks for the suggestion!");
    await editor.press("Shift+Enter");
    await editor.pressSequentially("Should that include prep time?");
    await mode("note").click();
    const note = composer("note");
    await note.locator("textarea").fill("Check the existing time filter in the recipe library.");
    await note.locator("input[type=file][name]").setInputFiles({...textFile,name:"team.txt"});
    await note.getByText(/^1 of 10/).waitFor();
    await mode("reply").click();
    assert.ok((await editor.inputValue()).includes("\nShould that"));
    assert.equal(await composer("reply").locator(".feedback-file").count(),0);
    await mode("note").click();
    await note.locator("[type=submit]").click();
    await staff.locator("[data-kind=note] .feedback-file").waitFor();
    await verify();
    await top();
    await snap("internal-note");
    await mode("reply").click();
    await editor.press("Enter");
    await staff.locator('[data-status="Awaiting Customer"]').waitFor();
    assert.equal(await staff.locator("[data-order] span").innerText(), "Newest first");
    assert.match(await staff.locator(".desk-message").first().innerText(), /Thanks for the suggestion/);
    assert.match(await staff.locator(".desk-message").last().innerText(), /30-minute filter/);
    await top();
    await verify();
    await snap("admin-conversation");

    // As the owner of this same ticket the administrator is now the customer.
    await tab("mine").click();
    await feedback.locator('[data-desk-list=mine] [data-ticket="FB-1001"]').click();
    await mine.locator("[data-role=support]").waitFor();
    assert.equal(await mine.locator("[data-kind=note],[data-mode=note]").count(),0);
    assert.ok(!(await mine.innerText()).includes("team.txt"));
    await editor.fill("Yes, please include both prep and cooking time.");
    await editor.press("Enter");
    await mine.locator('[data-status="Awaiting Support"]').waitFor();
    assert.equal(await mine.locator('[data-role=user]').count(),2);
    await top();
    await verify();
    await snap("ticket-dark");
    await snap("ticket-timeline", mine.locator(".desk-log"));
    assert.equal(await mine.locator(".desk-workflow [aria-current=step] strong").innerText(),"Awaiting Support");
    assert.equal(await mine.locator(".desk-avatar").first().innerText(), "UA");
    assert.equal(await mine.locator("[data-order] span").innerText(), "Newest first");
    assert.match(await mine.locator(".desk-message").last().innerText(), /30-minute filter/);
    assert.match(await mine.locator(".desk-message").first().innerText(),/Yes, please/);
    await snap("newest-ticket");
    await mine.locator("[data-order]").click();
    assert.equal(await mine.locator("[data-order] span").innerText(), "Oldest first");
    assert.match(await mine.locator(".desk-message").first().innerText(),/30-minute filter/);
    await mine.locator("[data-order]").click();
    assert.match(await mine.locator(".desk-message").first().innerText(), /Yes, please/);

    for (const width of [1920,1440,1024,768,430,390,375,320]) {
        await size(width);
        for (const theme of ["light","dark"]) {
            await page.evaluate(t=>window.aiPantryTheme.setPreference(t),theme);
            await verify();
            const log = mine.locator(".desk-log");
            const geometry = await log.evaluate(el => {
                const left = el.querySelector("[data-role=support]").getBoundingClientRect();
                const right = el.querySelector("[data-role=user]").getBoundingClientRect();
                return [el.scrollWidth - el.clientWidth, left.left, right.left, left.right, right.right];
            });
            assert.ok(geometry[0] <= 1,"thread overflow at "+width);
            assert.ok(geometry[1] < geometry[2] && geometry[3] < geometry[4],"message alignment at "+width);
            if (width === 1920 || width <= 430) {
                const links = await log.locator(".desk-message").evaluateAll(messages => messages.map(row => {
                    const rail = getComputedStyle(row, "::before");
                    const branch = getComputedStyle(row.querySelector(".desk-bubble"), "::before");
                    if (rail.content === "none" || branch.content === "none") return null;
                    const box = row.getBoundingClientRect();
                    const center = box.left + parseFloat(rail.left) + parseFloat(rail.width) / 2;
                    const start = box.left + parseFloat(branch.left);
                    const end = row.dataset.role === "user" ? start : start + parseFloat(branch.width);
                    return {center, end};
                }));
                if (width <= 430) assert.ok(links.every(link => !link), "mobile keeps full-width conversation");
                else for (const link of links) {
                    assert.ok(link && Math.abs(link.center - links[0].center) < 1, "one shared timeline");
                    assert.ok(Math.abs(link.end - link.center) < 1, "branch reaches the timeline");
                }
            }
            if (width === 1920 && theme === "light") await snap("ticket-light");
            if (width <= 430) {
                assert.ok(!(await mine.locator(".desk-details").evaluate(el => el.open)));
                const send = mine.locator("[data-compose=reply] [type=submit]");
                await send.evaluate(el => el.scrollIntoView({block:"end",behavior:"instant"}));
                const bottom = await page.locator(".app-mobile-bottom-nav:visible").first().boundingBox();
                const box = await send.boundingBox();
                assert.ok(!bottom || box.y + box.height <= bottom.y + 1,"reply obscured at "+width);
                if (width === 390) await snap("ticket-mobile-"+theme);
            }
        }
    }
    await size(1920);
    await tab("admin").click();
    await row.click();
    await manage.locator("[name=status]").selectOption("Resolved");
    await manage.locator("[name=resolution_notes]").fill("The 30-minute filter includes prep and cooking time.");
    await manage.locator("[type=submit]").click();
    await staff.locator("[data-kind=resolution]").waitFor();
    await tab("mine").click();
    const myList = feedback.locator("[data-desk-list=mine]");
    const state = name => myList.locator('[data-scope="'+name+'"]');
    assert.deepEqual(await myList.locator("[data-scope]").evaluateAll(buttons => buttons.map(b => b.dataset.scope)), ["open","closed"]);
    assert.equal(await state("open").getAttribute("aria-pressed"), "true");
    assert.ok(await myList.locator("[data-reset]").isHidden());
    assert.ok(await myList.locator('[data-ticket="FB-1001"]').isHidden());
    assert.equal(await state("closed").locator("span").innerText(),"1");
    await myList.locator("[data-filter-toggle]").click();
    await myList.locator("[data-filter=status]").selectOption("Resolved");
    assert.equal(await state("closed").getAttribute("aria-pressed"), "true");
    await state("open").click();
    assert.equal(await myList.locator("[data-filter=status]").inputValue(), "");
    await myList.locator("[data-filter-toggle]").click();
    await myList.locator("[data-filter=search]").fill("cooking time");
    await state("closed").click();
    assert.equal(await myList.locator(".desk-row:visible").count(),1);
    await myList.locator("[data-reset]").click();
    assert.equal(await state("open").getAttribute("aria-pressed"), "true");
    assert.equal(await myList.locator("[data-filter=search]").inputValue(),"");
    await state("closed").click();
    await feedback.locator('[data-desk-list=mine] [data-ticket="FB-1001"]').click();
    await mine.locator("[data-kind=resolution]").waitFor();
    await top();
    await verify();
    await snap("ticket-resolved");
    await mine.getByRole("button",{name:"Reopen Ticket"}).click();
    await mine.locator('[data-status="Reopened"]').waitFor();
    assert.ok(await editor.isVisible());
};
