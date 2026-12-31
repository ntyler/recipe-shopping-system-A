// Chromium dispatches native touch events. WebKit uses the matching pointer sequence.
module.exports = async function recipeHold(page, channel) {
    const client = channel === "webkit" ? null : await page.context().newCDPSession(page);
    return async function hold(locator, swipe = false) {
        const box = await locator.boundingBox();
        const x = Math.round(box.x+box.width/2), y = Math.round(box.y+box.height/2);
        const pointer = {pointerId:1, pointerType:"touch", button:0, isPrimary:true, clientX:x, clientY:y};
        if (client) {
            const touch = (type,...touchPoints)=>client.send("Input.dispatchTouchEvent",{type,touchPoints});
            await touch("touchStart",{x,y,id:1});
            if (swipe) for (let i=1;i<=5;i++) await touch("touchMove",{x:x-i*16,y,id:1});
            await page.waitForTimeout(600);
            await touch("touchEnd");
        } else {
            await locator.dispatchEvent("pointerdown",pointer);
            if (swipe) await locator.dispatchEvent("pointermove",{...pointer,clientX:x-100});
            await page.waitForTimeout(600);
            await locator.dispatchEvent("pointerup",pointer);
            if (!swipe) await locator.dispatchEvent("click",{detail:1});
        }
        await page.waitForTimeout(350);
    };
};
