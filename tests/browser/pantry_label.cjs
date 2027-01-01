const {chromium} = require(process.argv[1]);
const assert = require('node:assert/strict');
const base = process.argv[2], fs = require('node:fs');
const {cookie,image,labelPhoto,stampPhoto} = JSON.parse(fs.readFileSync(0,'utf8'));

(async () => {
    const browser = await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome'});
    const errors = [];
    const openPage = async options => {
        const page = await browser.newPage({...options,colorScheme:'dark',reducedMotion:'reduce'});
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
        return page;
    };
    let page = await openPage({viewport:{width:1440,height:900}});
    const dialog = page.locator('.pp-dialog[open]');
    const click = name=>dialog.getByRole('button',{name,exact:true}).click();
    const shot = async name=>{
        if (process.env.RULES_QA) await page.screenshot({animations:'disabled',path:process.env.RULES_QA+'/pantry-'+name+'.png'});
    };
    const fit = async () => assert(await dialog.evaluate(d =>
        [d,...d.querySelectorAll('form,.pp-body,.pp-stamp,footer')].every(n => n.scrollWidth <= n.clientWidth+1)));
    const addPhoto = async (scope,button,photo) => {
        const picker = page.waitForEvent('filechooser');
        await scope.getByRole('button',{name:button,exact:true}).click();
        const chooser = await picker;
        if (button !== 'Upload photo') assert.equal(await chooser.element().getAttribute('capture'),'environment');
        await chooser.setFiles({name:'label.png',mimeType:'image/png',buffer:Buffer.from(photo,'base64')});
    };
    const readPhotos = scope=>scope.getByRole('button',{name:'Read photos with AI',exact:true}).click();
    const checkDetails = async scope => {
        await scope.getByText(/Best by 2032-02-29/).waitFor();
        assert.equal(await scope.locator('[name=barcode]').inputValue(),'001234567890');
        assert.match(await scope.locator('[name=label]').inputValue(),/May contain soy/);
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
        await addPhoto(dialog,'Upload photo',image);
        await readPhotos(dialog);
        await checkDetails(dialog);
        await click('Check rules');
        await dialog.locator('[role=status] .pp-record').first().waitFor();
        await click('Add to pantry');
        const date = dialog.locator('[name=expiration_date]');
        assert.equal(await date.inputValue(),'2032-02-29');
        assert.equal(await dialog.locator('.pp-date-prompt').isVisible(),false);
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
        // Checking food rules alone should never ask for an expiration date.
        await page.setViewportSize({width:1440,height:900});
        await page.locator('.app-sidebar [aria-label="Scan Barcode"]').click();
        await addPhoto(dialog,'Upload photo',labelPhoto);
        await readPhotos(dialog);
        await dialog.getByText(/Review the details before saving/).waitFor();
        assert.equal(await dialog.locator('.pp-date-prompt').isVisible(),false);
        await click('Add to pantry');
        await dialog.locator('.pp-date-prompt').waitFor();
        await shot('date-desktop');
        await click('Back');
        assert.equal(await dialog.locator('.pp-date-prompt').isVisible(),false);
        await click('Close');
        await page.close();
        page = await openPage({viewport:{width:393,height:704},hasTouch:true,isMobile:true});
        await page.goto(base+'/pantry');
        assert.equal(new URL(page.url()).pathname,'/pantry');
        assert.match(await page.title(),/Pantry/);
        await page.evaluate(()=>{delete window.BarcodeDetector;window.aiPantryTheme.setPreference('dark');});
        await page.locator('.pw-head [data-pw=add]').tap();
        const form = page.locator('#pwDialog form');
        const scan = form.getByRole('button',{name:'Scan with camera'});
        await scan.waitFor();
        assert.equal(await page.locator('dialog[open]').count(),1);
        assert.equal(await form.locator('input:focus').count(),0);
        await shot('inline');
        const datePicker = page.waitForEvent('filechooser');
        await form.getByRole('button',{name:'Scan date'}).tap();
        const dateCamera = await datePicker;
        assert.equal(await dateCamera.element().getAttribute('capture'),'environment');
        await dateCamera.setFiles([]);
        await form.locator('[name=quantity]').fill('3');
        const location = form.locator('[name=storage_location]');
        await location.selectOption({index:1});
        const selected = await location.inputValue();
        const prompt = form.locator('.pp-date-prompt');
        const barcode = form.locator('[name=barcode]');
        const printedDate = form.locator('[name=expiration_date]');
        assert.equal(await prompt.isVisible(),false);
        await addPhoto(form,'Scan with camera',labelPhoto);
        await readPhotos(form);
        await prompt.getByText('Scan the expiration date?').waitFor();
        assert.equal(await barcode.inputValue(),'001234567890');
        assert.equal(await printedDate.inputValue(),'');
        await shot('date-prompt');
        for (const width of [320,375,393]) {
            await page.setViewportSize({width,height:704});
            assert(await prompt.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
            assert.equal(await form.getByRole('button',{name:'Scan date',exact:true}).count(),1);
        }
        await addPhoto(form,'Scan date',stampPhoto);
        assert.equal(await prompt.isVisible(),false);
        await readPhotos(form);
        await checkDetails(form);
        assert.equal(await prompt.isVisible(),false);
        await shot('date-filled');
        assert.equal(await page.locator('dialog[open]').count(),1);
        assert.equal(await form.locator('[name=ingredient_name]').inputValue(),'Sample Stock Mix');
        assert.equal(await form.locator('[name=expiration_date]').inputValue(),'2032-02-29');
        assert.equal(await form.locator('[name=expiration_date_type]').inputValue(),'best_by');
        assert.equal(await form.locator('[name=quantity]').inputValue(),'3');
        assert.equal(await location.inputValue(),selected);
        await shot('scanned');
        await form.locator('[name=barcode]').scrollIntoViewIfNeeded();
        await shot('barcode');
        await form.getByText('More details',{exact:true}).click();
        for (const [width,height] of [[320,568],[375,667],[393,704],[430,932],[1440,900]]) {
            await page.setViewportSize({width,height});
            const result = await form.evaluate(f=>{
                const scroller = f.querySelector('.pw-editor-fields');
                scroller.scrollTop = scroller.scrollHeight;
                const box = el=>el.getBoundingClientRect();
                const head = box(f.closest('dialog').querySelector('.pw-head'));
                const foot = box(f.querySelector('footer'));
                const body = box(scroller);
                const dates = [...f.querySelectorAll('input[type=date]')];
                return {
                    scrollable:scroller.scrollWidth <= scroller.clientWidth+1 && body.height>0,
                    dates:dates.length===5 && dates.every(el=>{
                        const r = box(el), parent = box(el.parentElement);
                        return r.width>0 && r.left>=parent.left-1 && r.right<=parent.right+1 &&
                            (innerWidth>599 || r.width>body.width*.85);
                    }),
                    controls:head.top>=0 && head.bottom<=body.top+1 && foot.top>=body.bottom-1 && foot.bottom<=innerHeight+1,
                };
            });
            assert.deepEqual(result,{scrollable:true,dates:true,controls:true},'Editor layout at '+width+'px '+JSON.stringify(result));
            if (width===393 && process.env.RULES_QA) {
                await form.locator('[name=purchased_date]').evaluate(el=>el.parentElement.scrollIntoView({block:'start'}));
                await shot('dates');
            }
        }
        await form.locator('.pw-editor-fields').evaluate(el=>el.scrollTop=0);
        await shot('add');
        await form.locator('[type=submit]').click();
        await form.waitFor({state:'hidden'});
        await page.locator('.pw-card').filter({hasText:'Sample Stock Mix'}).nth(1).waitFor();
        // A browser with local barcode support can offer a second photo before the AI read.
        await page.setViewportSize({width:393,height:704});
        await page.evaluate(()=>{
            window.BarcodeDetector = class { async detect() { return [{rawValue:'001234567890'}]; } };
        });
        const newItem = async () => {
            await page.locator('.pw-head [data-pw=add]').tap();
            await addPhoto(form,'Scan with camera',labelPhoto);
            await prompt.waitFor();
        };
        const discard = async () => {
            page.once('dialog',d=>d.accept());
            await form.getByRole('button',{name:'Cancel',exact:true}).tap();
            await form.waitFor({state:'hidden'});
        };
        await newItem();
        await shot('date-local');
        await addPhoto(form,'Scan date',stampPhoto);
        assert.equal(await form.locator('.pp-photos img').count(),2);
        assert.equal(await prompt.isVisible(),false);
        await form.getByLabel('Remove photo 2').tap();
        await prompt.getByRole('button',{name:'Skip'}).tap();
        assert.equal(await prompt.isVisible(),false);
        await readPhotos(form);
        await form.getByText(/Review the details before saving/).waitFor();
        assert.equal(await prompt.isVisible(),false);
        assert.equal(await printedDate.inputValue(),'');
        assert.equal(await barcode.inputValue(),'001234567890');
        await discard();
        await newItem();
        await printedDate.evaluate(el=>{el.showPicker=()=>{};});
        await prompt.getByRole('button',{name:'Enter manually'}).tap();
        assert.equal(await prompt.isVisible(),false);
        assert(await printedDate.evaluate(el=>document.activeElement===el));
        await printedDate.fill('2032-05-12');
        await readPhotos(form);
        await form.getByText(/Kept the date already entered/).waitFor();
        assert.equal(await printedDate.inputValue(),'2032-05-12');
        assert.equal(await prompt.isVisible(),false);
        await printedDate.fill('');
        assert.equal(await prompt.isVisible(),false);
        await discard();
        assert.equal(await page.locator('vite-error-overlay,webpack-dev-server-client-overlay').count(),0);
        console.log(JSON.stringify({errors}));
    } catch (error) {
        await shot('failure').catch(()=>{});
        console.error(page.url(),errors,await page.locator('dialog[open]').allTextContents());
        throw error;
    } finally {
        await browser.close();
    }
})().catch(e=>{console.error(e);process.exitCode=1;});
