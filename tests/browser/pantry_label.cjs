const {chromium} = require(process.argv[1]);
const assert = require('node:assert/strict');
const base = process.argv[2], fs = require('node:fs');
const {cookie,image} = JSON.parse(fs.readFileSync(0,'utf8'));

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome'});
    const page = await browser.newPage({viewport:{width:1440,height:900},reducedMotion:'reduce'});
    const errors = [];
    page.setDefaultTimeout(25000);
    page.on('pageerror',e=>errors.push(e.stack));
    page.on('console',msg=>{ if (['warning','error'].includes(msg.type())) errors.push(msg.text()); });
    await page.context().addCookies([{...cookie,url:base}]);
    await page.route('**/*',route=>{
        const {origin,pathname} = new URL(route.request().url());
        if (origin !== base || pathname === '/static/js/firebase-auth.js')
            return route.fulfill({contentType:'text/javascript',body:''});
        if (pathname === '/api/device-status') return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    const dialog = page.locator('.pp-dialog[open]');
    const click = name=>dialog.getByRole('button',{name,exact:true}).click();
    const shot = async name=>{
        if (process.env.RULES_QA) await page.screenshot({path:process.env.RULES_QA+'/pantry-'+name+'.png'});
    };
    const fit = async () => assert(await dialog.evaluate(d =>
        [d,...d.querySelectorAll('form,.pp-body,.pp-stamp,footer')].every(n => n.scrollWidth <= n.clientWidth+1)));
    const upload = async () => {
        const picker = page.waitForEvent('filechooser');
        await click('Upload photo');
        await (await picker).setFiles({name:'label.png',mimeType:'image/png',buffer:Buffer.from(image,'base64')});
        await click('Read photos with AI');
        await dialog.getByText(/Best by 2032-02-29/).waitFor();
        assert.equal(await dialog.locator('[name=barcode]').inputValue(),'001234567890');
        assert.match(await dialog.locator('textarea').inputValue(),/May contain soy/);
    };
    try {
        await page.goto(base+'/purchase-history');
        assert.equal(new URL(page.url()).pathname,'/purchase-history');
        assert.match(await page.title(),/Purchase History/i);
        await page.locator('#phTitle').waitFor();
        await page.evaluate(()=>{delete window.BarcodeDetector;window.aiPantryTheme.setPreference('dark');});
        await page.locator('.app-sidebar [aria-label="Scan Barcode"]').click();
        await dialog.getByText('Check product label',{exact:true}).waitFor();
        await fit();
        await shot('scanner');
        await page.evaluate(()=>{
            Object.defineProperty(navigator.mediaDevices,'getUserMedia',{configurable:true,
                value:async()=>{throw new Error('No camera');}});
        });
        await click('Scan with camera');
        await dialog.getByText(/Camera unavailable/).waitFor();
        await page.evaluate(()=>{
            const canvas = document.createElement('canvas');
            Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:async()=>{
                window.cameraStream = canvas.captureStream(4);
                const draw = () => {
                    if (!window.cameraStream.active) return;
                    canvas.getContext('2d').fillRect(0,0,80,80);
                    requestAnimationFrame(draw);
                };
                draw();
                return window.cameraStream;
            }});
        });
        await click('Scan with camera');
        await click('Capture photo');
        await dialog.getByLabel('Remove photo 1').click();
        assert.equal(await page.evaluate(()=>cameraStream.active),false);
        await upload();
        await click('Check rules');
        await dialog.locator('[role=status] .pp-record').first().waitFor();
        await click('Add to pantry');
        const date = dialog.locator('[name=expiration_date]');
        assert.equal(await date.inputValue(),'2032-02-29');
        assert.equal(await dialog.locator('[name=expiration_date_type]').inputValue(),'best_by');
        await page.setViewportSize({width:390,height:844});
        await fit();
        await shot('review');
        await click('Scan date');
        await page.keyboard.press('Escape');
        assert.equal(await page.evaluate(()=>cameraStream.active),false);
        await click('Scan date');
        await click('Capture photo');
        page.once('dialog',prompt=>prompt.accept());
        await click('Read photos with AI');
        await dialog.getByText(/Best by 2032-02-28/).waitFor();
        assert.equal(await date.inputValue(),'2032-02-28');
        assert.match(await dialog.locator('textarea').inputValue(),/May contain soy/);
        assert.equal(await dialog.locator('[name=barcode]').inputValue(),'001234567890');
        await date.fill('2032-02-27');
        assert.equal(await dialog.getByText(/2032-02-28/).count(),0);
        await click('Save item');
        await dialog.getByText(/added to pantry.*2032-02-27/).waitFor();
        await click('Close');
        await page.setViewportSize({width:1440,height:900});
        await page.goto(base+'/pantry');
        assert.match(await page.title(),/Pantry/);
        await page.locator('.pw-head [data-pw=add]').click();
        const form=page.locator('#pwDialog form');
        await form.locator('[name=quantity]').fill('3');
        await form.getByText('Scan label or date').click();
        await upload();
        await click('Use details');
        assert.equal(await form.locator('[name=expiration_date]').inputValue(),'2032-02-29');
        assert.equal(await form.locator('[name=quantity]').inputValue(),'3');
        await form.getByText('Best by',{exact:true}).waitFor();
        await shot('add');
        await form.locator('[type=submit]').click();
        await form.waitFor({state:'hidden'});
        await page.locator('.pw-card').filter({hasText:'Sample Stock Mix'}).nth(1).waitFor();
        assert.equal(await page.locator('vite-error-overlay,webpack-dev-server-client-overlay').count(),0);
        console.log(JSON.stringify({errors}));
    } catch (error) {
        await shot('failure').catch(()=>{});
        console.error(page.url(),errors,await dialog.allTextContents());
        throw error;
    } finally {
        await browser.close();
    }
})().catch(e=>{console.error(e);process.exitCode=1;});
