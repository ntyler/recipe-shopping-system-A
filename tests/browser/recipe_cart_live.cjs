const assert = require("node:assert/strict");

module.exports = async function liveCart(desktop,phone) {
    const line = (device,name) => device.dialog.locator("details:visible").filter({
        has:device.page.getByText(name,{exact:true})
    });
    const servings = device => device.dialog.locator("footer .rl-quantity input");
    const ready = device => device.dialog.locator("[data-apply]:visible:enabled").waitFor();
    async function mirrored(device,locator,value) {
        await locator.waitFor();
        const input = await locator.elementHandle();
        await device.page.waitForFunction(({input,value})=>input.isConnected && input.value===value,{input,value});
        assert.equal(await locator.inputValue(),value);
        assert.equal(await device.button("Continue").count(),0);
    }
    async function focused(device,locator,start,end=start,direction) {
        await locator.waitFor();
        const input = await locator.elementHandle();
        await device.page.waitForFunction(({input,start,end,direction}) =>
            input === document.activeElement && input.selectionStart === start && input.selectionEnd === end &&
            (!direction || input.selectionDirection === direction),{input,start,end,direction});
    }
    async function save(device) {
        await device.dialog.locator("[data-apply]:visible:enabled").tap();
        await device.dialog.waitFor({state:"hidden"});
    }
    async function scale(device,value) {
        await device.dialog.locator("[data-cart-scale]").tap();
        await device.dialog.locator('[data-scale="'+value+'"]').tap();
        await ready(device);
    }
    async function edit(device,name,value) {
        const item = line(device,name);
        if (!await item.evaluate(el=>el.open)) await item.locator("summary").tap();
        const input = item.locator("input");
        await input.fill(value);
        return input;
    }
    await desktop.open();
    await phone.open();
    // Just selecting a serving count leaves the cart and the preview alone.
    await servings(desktop).selectText();
    await focused(phone,servings(phone),0,1);
    await servings(phone).press("End");
    await focused(desktop,servings(desktop),1);
    await desktop.button("Open shopping list").waitFor();
    // Closing immediately after a move still hands off the last position.
    await servings(phone).press("Home");
    await phone.close();
    await focused(desktop,servings(desktop),0);
    await phone.open();
    await focused(phone,servings(phone),0);
    // A fresh serving preview must preserve decimal formatting and the range.
    const received = phone.drafts();
    await servings(desktop).fill("12.50");
    await servings(desktop).evaluate(el=>el.setSelectionRange(1,4,"forward"));
    await ready(phone);
    await mirrored(phone,servings(phone),"12.50");
    await focused(phone,servings(phone),1,4,"forward");
    await servings(desktop).press("ArrowUp");
    await mirrored(phone,servings(phone),"13.5");
    await focused(phone,servings(phone),4);
    assert.equal(phone.drafts(),received);
    // Cancel on the recipient clears the shared preview without changing the cart.
    await scale(phone,2);
    await desktop.dialog.locator("[data-servings]").filter({hasText:"16 servings"}).waitFor();
    await ready(desktop);
    await desktop.close();
    await desktop.open();
    await ready(desktop);
    assert.equal(await servings(desktop).inputValue(),"16");
    await desktop.dialog.locator("footer [data-close]").tap();
    await phone.button("Open shopping list").waitFor();
    assert.equal(await servings(phone).inputValue(),"4");
    await desktop.open();
    // Observe a reset and the next update while there are no reset groups.
    await desktop.button("Reset recipe").tap();
    await ready(desktop);
    await line(phone,"Onion").waitFor();
    await ready(phone);
    assert.equal(await phone.dialog.locator(".rl-reset-toggle").count(),0);
    await save(desktop);
    await phone.button("Open shopping list").waitFor();
    await line(phone,"Onion").waitFor();
    assert.equal(await phone.dialog.locator(".rl-reset-toggle").count(),0);
    assert.equal(await servings(phone).inputValue(),"4");
    await desktop.open();
    await scale(desktop,1);
    await phone.dialog.locator("[data-servings]").filter({hasText:"8 servings"}).waitFor();
    await desktop.dialog.locator(".rl-add-ingredient").tap();
    const form = desktop.dialog.locator(".rl-ingredient-form");
    const remoteForm = phone.dialog.locator(".rl-ingredient-form");
    const phoneDrafts = phone.drafts();
    await focused(phone,remoteForm.getByLabel("Ingredient"),0);
    // Simulate a failed text write that takes longer than a cursor debounce.
    // The retry must carry both the text and the more recent caret.
    const endpoint = "**/api/recipe-library/cart/draft";
    await desktop.page.route(endpoint,async route=>{
        await new Promise(resolve=>setTimeout(resolve,500));
        await route.fulfill({json:{ok:false}});
    },{times:1});
    const writing = desktop.page.waitForRequest(endpoint);
    await form.getByLabel("Ingredient").fill("Min");
    await writing;
    await form.getByLabel("Ingredient").press("ArrowLeft");
    await mirrored(phone,remoteForm.getByLabel("Ingredient"),"Min");
    await focused(phone,remoteForm.getByLabel("Ingredient"),2);
    await form.getByLabel("Ingredient").press("End");
    await focused(phone,remoteForm.getByLabel("Ingredient"),3);
    await form.getByLabel("Ingredient").press("Shift+ArrowLeft");
    await focused(phone,remoteForm.getByLabel("Ingredient"),2,3,"backward");
    await form.getByLabel("Ingredient").fill("Mint");
    await form.getByLabel("Amount").fill("1/");
    await mirrored(phone,remoteForm.getByLabel("Amount"),"1/");
    await focused(phone,remoteForm.getByLabel("Amount"),2);
    await form.getByLabel("Amount").evaluate(el=>el.setSelectionRange(0,2,"backward"));
    await focused(phone,remoteForm.getByLabel("Amount"),0,2,"backward");
    assert.equal(await remoteForm.getByLabel("Ingredient").inputValue(),"Mint");
    // Restore the unfinished fields after the serving preview has loaded.
    await phone.close();
    await phone.open();
    await mirrored(phone,remoteForm.getByLabel("Amount"),"1/");
    await focused(phone,remoteForm.getByLabel("Amount"),0,2,"backward");
    assert.equal(await remoteForm.getByLabel("Ingredient").inputValue(),"Mint");
    assert.ok(await phone.dialog.locator("[data-apply]").isDisabled());
    assert.equal(phone.drafts(),phoneDrafts);
    await phone.shot("incoming-ingredient");
    await form.getByLabel("Amount").evaluate(el=>el.setSelectionRange(1,1));
    await focused(phone,remoteForm.getByLabel("Amount"),1);
    await remoteForm.getByLabel("Amount").fill("1 cup");
    await mirrored(desktop,form.getByLabel("Amount"),"1 cup");
    await focused(desktop,form.getByLabel("Amount"),5);
    await remoteForm.getByLabel("Ingredient").focus();
    await remoteForm.getByLabel("Ingredient").press("Home");
    await focused(desktop,form.getByLabel("Ingredient"),0);
    await phone.shot("unfinished-phone");
    await form.getByRole("button",{name:"Add",exact:true}).tap();
    await ready(desktop);
    await line(desktop,"Onion").locator("summary").tap();
    await desktop.button("Remove Onion from this cart recipe").tap();
    await ready(desktop);
    await line(phone,"Mint").waitFor();
    await phone.button("Reset all removed ingredients (1)").waitFor();
    await ready(phone);
    assert.equal(await servings(phone).inputValue(),"8");
    assert.equal(await line(phone,"Onion").count(),0);
    await phone.shot("unsaved-phone");
    await save(phone);
    await desktop.button("Open shopping list").waitFor();
    await line(desktop,"Mint").waitFor();
    assert.equal(await line(desktop,"Onion").count(),0);
    assert.equal(await servings(desktop).inputValue(),"8");
    await desktop.button("Reset all removed ingredients (1)").waitFor();
    // A recipient can edit the refreshed rows using their new quantity versions.
    await phone.open();
    assert.ok(!await line(desktop,"Shrimp").evaluate(el=>el.open));
    const desktopDrafts = desktop.drafts();
    const desktopTotal = line(desktop,"Shrimp").locator("input");
    await line(phone,"Shrimp").locator("summary").tap();
    await line(phone,"Shrimp").locator("input").selectText();
    await focused(desktop,desktopTotal,0,4);
    const partial = await edit(phone,"Shrimp","8/");
    await mirrored(desktop,desktopTotal,"8/");
    await focused(desktop,desktopTotal,2);
    assert.equal(desktop.drafts(),desktopDrafts);
    await line(desktop,"Shrimp").getByRole("button",{name:"Cancel edit"}).tap();
    await mirrored(phone,partial,"4 oz");
    await partial.fill("9 o");
    await mirrored(desktop,desktopTotal,"9 o");
    await partial.evaluate(el=>el.setSelectionRange(0,1,"forward"));
    await focused(desktop,desktopTotal,0,1,"forward");
    await desktop.shot("incoming-quantity");
    await desktopTotal.fill("9 oz");
    await mirrored(phone,partial,"9 oz");
    await desktop.shot("unfinished-desktop");
    await line(desktop,"Shrimp").getByRole("button",{name:"Set total"}).tap();
    await ready(desktop);
    await ready(phone);
    await save(desktop);
    await phone.button("Open shopping list").waitFor();
    await desktop.open();
    const updated = line(desktop,"Shrimp");
    await updated.locator("summary").tap();
    await updated.locator("summary").filter({hasText:"9 oz"}).waitFor();
    assert.ok(await updated.evaluate(el=>el.open));
    await updated.locator("input").waitFor();
    assert.equal(await updated.locator("input").inputValue(),"9 oz");
    await desktop.shot("quantity-desktop");
    // A new save must not overwrite a total still being typed.
    const typed = await edit(desktop,"Shrimp","13 oz");
    await mirrored(phone,line(phone,"Shrimp").locator("input"),"13 oz");
    await scale(phone,1.5);
    await desktop.dialog.locator(".rl-cart-update").filter({hasText:"Draft changed elsewhere"}).waitFor();
    assert.equal(await typed.inputValue(),"13 oz");
    await save(phone);
    const notice = desktop.dialog.locator(".rl-cart-update");
    await notice.filter({hasText:"Cart updated elsewhere"}).waitFor();
    assert.equal(await typed.inputValue(),"13 oz");
    assert.ok(await typed.evaluate(el=>el===document.activeElement));
    assert.equal(await servings(desktop).inputValue(),"8");
    await desktop.shot("draft-desktop");
    await desktop.button("Load latest").tap();
    await notice.waitFor({state:"hidden"});
    assert.equal(await servings(desktop).inputValue(),"12");
    assert.equal(await desktop.dialog.locator("[data-multiplier]").textContent(),"1.5×");
    assert.ok(await desktop.dialog.evaluate(el=>el.open && el.scrollWidth<=el.clientWidth+1));
    await desktop.shot("servings-desktop");
    // Canceling a draft also catches up, including on a small phone.
    await phone.page.setViewportSize({width:320,height:568});
    await phone.open();
    await phone.dialog.locator(".rl-add-ingredient").tap();
    const draft = phone.dialog.locator(".rl-ingredient-form");
    await draft.getByLabel("Ingredient").fill("Basil");
    await mirrored(desktop,desktop.dialog.locator(".rl-ingredient-form").getByLabel("Ingredient"),"Basil");
    await edit(desktop,"Shrimp","10 oz");
    await line(desktop,"Shrimp").getByRole("button",{name:"Set total"}).tap();
    await save(desktop);
    const warning = phone.dialog.locator(".rl-cart-update");
    await warning.filter({hasText:"Cart updated elsewhere"}).waitFor();
    assert.equal(await draft.getByLabel("Ingredient").inputValue(),"Basil");
    assert.ok(await warning.evaluate(el=>el.scrollWidth<=el.clientWidth+1 && el.getBoundingClientRect().bottom<=innerHeight));
    await phone.shot("draft-phone");
    await draft.getByRole("button",{name:"Cancel"}).tap();
    await warning.waitFor({state:"hidden"});
    await line(phone,"Shrimp").locator("summary").filter({hasText:"10 oz"}).waitFor();
    assert.equal(await line(phone,"Basil").count(),0);
};
