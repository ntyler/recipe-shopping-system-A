const {chromium} = require(process.env.AI_PANTRY_BROWSER_GATE || './queued_playwright.cjs')(process.argv[1]);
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
        page.on('console',msg=>{ if (['warning','error'].includes(msg.type())) errors.push(msg.text()+' '+msg.location().url); });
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
        await dialog.getByRole('button',{name:'Scan Barcode',exact:true}).press('Enter');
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
        await click('Scan Barcode');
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

        // The recipe picker can open the rules reader directly and restore a filtered list.
        await page.setViewportSize({width:1920,height:920});
        await page.goto(base+'/cookbooks');
        assert.match(await page.title(),/Cookbooks/i);
        const picker = page.getByRole('dialog',{name:'Scan products',exact:true});
        const rulesButton = scope => scope.getByRole('button',{name:'Scan Product',exact:true});
        await page.locator('.app-sidebar [data-shop=scan]').click();
        const search = picker.getByRole('searchbox');
        await search.waitFor();
        assert(await rulesButton(picker).locator('svg').isVisible());
        assert.equal(await rulesButton(picker).getAttribute('aria-describedby'),'shopScanNotice');
        await shot('rules-picker');
        await search.fill('unmatched recipe');
        await picker.getByText(/No matching recipes/).waitFor();
        await page.evaluate(()=>{
            // Don't silently send rule names to an online-only speech service.
            Object.defineProperty(window,'speechSynthesis',{value:{
                getVoices:()=>[{lang:'en-US',localService:false}],
                speak:()=>{window.sharedSpeech=true;},cancel:()=>{}
            }});
            Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:async()=>{
                throw new Error('Camera denied');
            }});
        });
        await rulesButton(picker).click();
        await dialog.getByText(/Camera unavailable/).waitFor();
        assert(await dialog.getByRole('button',{name:'Spoken results'}).isDisabled());
        assert(!await page.evaluate(()=>window.sharedSpeech));
        assert(await dialog.getByRole('button',{name:'Upload photo'}).isVisible());
        await click('Back');
        assert.equal(await search.inputValue(),'unmatched recipe');
        assert(await rulesButton(picker).evaluate(el=>document.activeElement===el));
        await picker.getByRole('button',{name:'Close Scan products'}).click();
        await page.close();
        page = await openPage({viewport:{width:393,height:704},hasTouch:true,isMobile:true,
            timezoneId:'America/Indiana/Indianapolis'});
        await page.goto(base+'/cookbooks');
        await page.evaluate(()=>{
            delete window.BarcodeDetector;
            window.listeners=[];
            window.SpeechRecognition=class {
                start() { listeners.push(this); this.onstart(); }
                abort() { this.aborted=true; this.onend(); }
                say(transcript,isFinal=true) {
                    this.onspeechstart?.();
                    this.onresult({resultIndex:0,results:[Object.assign([{transcript}],{isFinal})]});
                }
            };
            const speech = Object.assign(new EventTarget(),{
                spoken:[],current:null,
                getVoices:()=>[{lang:'en-US',localService:false,default:true},{lang:'en-US',localService:true}],
                speak(utterance) {
                    this.current=utterance;
                    this.spoken.push(utterance);
                    utterance.onstart();
                },
                finish() {
                    const previous=this.current;
                    this.current=null;
                    previous.onend();
                },
                cancel() {
                    const previous=this.current;
                    this.current=null;
                    previous?.onerror({error:'canceled'});
                }
            });
            Object.defineProperty(window,'speechSynthesis',{value:speech});
            window.SpeechSynthesisUtterance=class { constructor(text) { this.text=text; } };
        });
        await page.locator('[data-app-mobile-nav-toggle]:visible').first().tap();
        await page.locator('[data-app-mobile-nav-drawer] [data-shop=scan]').tap();
        const mobilePicker = page.locator('.shop-scan-picker[open]');
        await mobilePicker.getByRole('searchbox').waitFor();
        assert(await rulesButton(mobilePicker).locator('svg').isVisible());
        assert(await mobilePicker.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
        const commands=mobilePicker.getByRole('checkbox',{name:'Voice commands'});
        assert(!await commands.isChecked());
        await commands.check();
        assert.equal(await page.evaluate(()=>listeners.length),0);
        await shot('rules-mobile');
        const rules = page.locator('.pp-dialog[open]');
        const voice = rules.getByRole('button',{name:'Spoken results'});
        const spoken = ()=>page.evaluate(()=>speechSynthesis.spoken.map(u=>u.text));
        const speaking = ()=>page.evaluate(()=>speechSynthesis.current?.text || '');
        const finishSpeech = ()=>page.evaluate(()=>speechSynthesis.finish());
        const listening = ()=>rules.getByText('Listening',{exact:true}).waitFor();
        const say = async text=>{
            await listening();
            await page.evaluate(text=>listeners.at(-1).say(text),text);
        };
        const hear = text=>page.waitForFunction(text=>speechSynthesis.current?.text.includes(text),text);
        const uploads = [];
        const checks = [];
        const additions = [];
        page.on('request',req=>{
            if (req.method()==='POST' && (req.url().endsWith('/pantry/items/add') ||
                (req.url().includes('/api/shopping/workspace?') && req.postDataJSON().action==='edit')))
                additions.push(req);
            if (req.url().endsWith('/api/food_rules/questions') && req.headers()['content-type']?.startsWith('multipart/'))
                uploads.push(req);
            if (req.url().includes('/api/personal-profiles?') && req.method()==='POST' && req.postDataJSON().action==='label')
                checks.push(req.postDataJSON().label);
        });
        // Feed a real video track to the mobile preview. A stationary panel, a
        // blank frame and a return to an earlier side must not use extra slots.
        await page.evaluate(async b64=>{
            const panel = new Image();
            panel.src = 'data:image/png;base64,' + b64;
            await panel.decode();
            const canvas = document.createElement('canvas');
            canvas.width=900;
            canvas.height=600;
            const ctx = canvas.getContext('2d');
            window.turnPackage = side=>{
                ctx.fillStyle='#fff';
                ctx.fillRect(0,0,900,600);
                if (side==='ingredients') ctx.drawImage(panel,0,90);
                if (side==='coffee' || side==='smudge') {
                    ctx.fillStyle='#552d12';
                    ctx.fillRect(0,0,900,600);
                    ctx.fillStyle='#fff';
                    ctx.font='bold 64px sans-serif';
                    if (side==='coffee') {
                        ctx.fillText('COLD BREW',90,175);
                        ctx.font='42px sans-serif';
                        ctx.fillText('Ingredients: Water, coffee.',90,250);
                    } else ctx.fillText('USE BY  ...  /  ...  /  ...',120,480);
                }
                if (side==='stamp') {
                    ctx.fillStyle='#194363';
                    ctx.fillRect(0,0,900,600);
                    ctx.fillStyle='#fff';
                    ctx.fillRect(60,185,780,230);
                    ctx.fillStyle='#111';
                    ctx.font='bold 90px monospace';
                    ctx.fillText('EXP 15MAR33',145,330);
                }
                if (side==='water') {
                    ctx.fillStyle='#d7f3ff';
                    ctx.fillRect(45,50,810,500);
                    ctx.fillStyle='#125977';
                    ctx.font='bold 72px sans-serif';
                    ctx.fillText('SPRING WATER',110,245);
                    ctx.font='48px sans-serif';
                    ctx.fillText('Ingredients: Water.',110,348);
                }
                if (side==='warnings') {
                    ctx.fillStyle='#174832';
                    ctx.fillRect(45,50,810,500);
                    ctx.fillStyle='#fff';
                    ctx.font='bold 62px sans-serif';
                    ctx.fillText('ALLERGENS',110,205);
                    ctx.font='44px sans-serif';
                    ctx.fillText('May contain soy.',110,300);
                    ctx.fillText('Contains wheat flour.',110,382);
                }
            };
            window.turnPackage('blank');
            Object.defineProperty(navigator.mediaDevices,'getUserMedia',{configurable:true,value:async constraints=>{
                window.rulesConstraints=constraints;
                window.rulesStream=canvas.captureStream(10);
                const draw = () => {
                    if (!window.rulesStream.active) return;
                    ctx.drawImage(canvas,0,0);
                    requestAnimationFrame(draw);
                };
                draw();
                return window.rulesStream;
            }});
        },image);
        await rulesButton(mobilePicker).tap();
        await rules.getByText(/Move closer or adjust the focus/).waitFor();
        assert.equal(await voice.getAttribute('aria-pressed'),'true');
        assert.equal(await page.evaluate(()=>listeners.length),0);
        await finishSpeech();
        await hear('Move the package closer');
        await finishSpeech();
        await page.waitForTimeout(1200);
        assert.equal((await spoken()).filter(t=>t.includes('Move the package closer')).length,1);
        await say('Add to my pantry');
        await hear('Wait for the product result');
        await finishSpeech();
        assert.equal(additions.length,0);
        assert.deepEqual(await page.evaluate(()=>[rulesConstraints.audio,rulesConstraints.video.facingMode.ideal]),[false,'environment']);
        const views = rules.locator('.fl-views img');
        assert.equal(await views.count(),0);
        await page.evaluate(()=>turnPackage('ingredients'));
        await views.first().waitFor();
        await rules.getByText(/Partial label. Show the rest/).waitFor();
        assert.match(await speaking(),/Partial label.*ingredients/);
        await shot('rules-more');
        assert.deepEqual(checks,[]);
        assert.equal(uploads.length,1);
        assert.equal(await page.evaluate(()=>rulesStream.active),true);
        await rules.getByText(/Turn to another side/).waitFor();
        assert(!(await spoken()).some(t=>t.includes('Rotate the package')));
        await finishSpeech();
        await hear('Rotate the package');
        await finishSpeech();
        assert.equal(await views.count(),1);
        await page.evaluate(()=>turnPackage('warnings'));
        await views.nth(1).waitFor();
        await shot('rules-rotate');
        await page.evaluate(()=>turnPackage('ingredients'));
        // No review or submit click. The next complete read must check rules once.
        await rules.locator('[data-check=avoid]').filter({hasText:'No Gluten'}).waitFor();
        const next = rules.getByRole('button',{name:'Next product'});
        await next.waitFor();
        assert.match(await speaking(),/Sample Stock Mix.*Rule conflict.*No Gluten/);
        assert(await page.evaluate(()=>listeners.every(listener=>listener.aborted)));
        // The scanner's own spoken words and delayed recognition must do nothing.
        await page.evaluate(()=>listeners.at(-1).say('next product'));
        assert(await next.isVisible());
        assert(!(await speaking()).includes('No conflicts'));
        assert.equal(await page.evaluate(()=>rulesStream.active),true);
        assert.equal(uploads.length,2);
        assert.equal(checks.length,1);
        assert.match(checks[0],/May contain soy/);
        assert.equal(await rules.getByRole('button',{name:'Add to pantry'}).count(),0);
        assert.equal(await page.locator('dialog[open]').count(),1);
        assert.equal(new URL(page.url()).pathname,'/cookbooks');
        await shot('rules-results');
        // Neither a familiar angle nor the same package returning after a gap
        // should start another automatic read.
        const readyForNext = rules.getByText(/Ready for the next product/);
        await page.evaluate(()=>turnPackage('warnings'));
        await page.waitForTimeout(2000);
        await page.evaluate(()=>turnPackage('blank'));
        await readyForNext.waitFor();
        // The rule warning gets to finish. The obsolete move-away prompt
        // must not play once the package has already left the frame.
        assert.match(await speaking(),/No Gluten/);
        await finishSpeech();
        await hear('Ready for the next product');
        await finishSpeech();
        assert(!(await spoken()).some(t=>t.includes('Move this package out of view')));
        await page.evaluate(()=>turnPackage('ingredients'));
        await readyForNext.waitFor({state:'hidden'});
        assert(await next.isVisible());
        assert.equal((await spoken()).filter(text=>text.includes('No Gluten')).length,1);
        assert.equal(uploads.length,2);
        await page.evaluate(()=>turnPackage('blank'));
        await readyForNext.waitFor();
        assert.equal((await spoken()).filter(t=>t.includes('Ready for the next product')).length,1);
        await listening();
        await shot('rules-listening');
        await page.evaluate(()=>{
            const mic=listeners.at(-1);
            mic.say('stop scanning',false);
            mic.say('do not stop scanning');
            mic.onend();
        });
        await say('Repeat that.');
        assert.match(await speaking(),/Sample Stock Mix.*No Gluten/);
        assert.equal(uploads.length,2);
        assert.equal(checks.length,1);
        await finishSpeech();
        await say('Add to my shopping list.');
        await hear('Added Sample Stock Mix to your shopping list');
        await finishSpeech();
        await say('Add to my shopping list');
        await hear('already added');
        await finishSpeech();
        assert.equal(additions.length,1);
        assert.equal(additions[0].postDataJSON().additions[0].name,'Sample Stock Mix');
        // A quantity correction also keeps a shared date from the camera.
        await say('Add 2 of these to my pantry');
        await hear('Best by February 29, 2032 for all 2 packages');
        await finishSpeech();
        await say('Change the first one to four packages');
        await hear('Best by February 29, 2032 for all 4 packages');
        assert.equal(additions.length,1);
        await finishSpeech();
        await say('Yes');
        await hear('Added 4 packages of Sample Stock Mix to your pantry. Best by February 29, 2032');
        assert.equal(uploads.length,2);
        assert.equal(additions.length,2);
        await finishSpeech();
        await page.evaluate(()=>turnPackage('water'));
        await views.first().waitFor();
        assert.equal(await speaking(),'');
        assert.equal(await rules.locator('[role=status]').textContent(),'');
        assert.equal(await rules.locator('[name=barcode]').inputValue(),'');
        assert.equal(await rules.locator('textarea').inputValue(),'');
        await rules.getByText('Spring Water',{exact:true}).waitFor();
        await next.waitFor();
        assert.match(await speaking(),/Spring Water.*No conflicts found on this label/);
        assert(await page.evaluate(()=>speechSynthesis.spoken.every(u=>u.voice.localService)));
        assert.deepEqual(checks.slice(1),['Water.']);
        assert.equal(uploads.length,3);
        assert.equal(await rules.locator('[name=barcode]').inputValue(),'009876543210');
        assert(await page.evaluate(()=>rulesStream.active && document.querySelector('.fl-camera-view video').srcObject===rulesStream));
        assert.equal(await rules.locator('[data-check=avoid]').count(),0);
        await shot('rules-next');
        await finishSpeech();
        await hear('Move this package out of view');
        await finishSpeech();
        await listening();
        await page.evaluate(()=>{
            const mic=listeners.at(-1);
            mic.say('Do not add to my pantry.');
            mic.say('Add to my pantry',false);
        });
        assert.equal(additions.length,2);
        await say('Add to my pantry.');
        await hear('Show the expiration date');
        await finishSpeech();
        await listening();
        await shot('rules-find-date');
        await page.waitForTimeout(1400);
        assert.equal(uploads.length,3);
        assert.equal(additions.length,2);
        await page.evaluate(()=>turnPackage('blank'));
        await page.waitForTimeout(800);
        await page.evaluate(()=>turnPackage('stamp'));
        await hear('Added Spring Water to your pantry');
        assert.match(await speaking(),/Expires March 15, 2033/);
        assert.equal(await rules.locator('[name=barcode]').inputValue(),'009876543210');
        assert.equal(await rules.locator('textarea').inputValue(),'Water.');
        await shot('rules-pantry');
        await finishSpeech();
        await say('Add to my pantry');
        await hear('already added');
        await finishSpeech();
        await say('Add to my shopping list');
        await hear('Added Spring Water to your shopping list');
        assert.equal(additions.length,4);
        assert.equal(uploads.length,4);
        assert.equal(checks.length,2);
        assert(await page.evaluate(()=>rulesStream.active));
        // A failed close-up can be replaced by speech, without another photo.
        await finishSpeech();
        await say('Next product');
        await finishSpeech();
        await page.evaluate(()=>turnPackage('coffee'));
        await hear('Cold Brew');
        await finishSpeech();
        await hear('Move this package out of view');
        await finishSpeech();
        await say('Add zero of these to my pantry');
        await hear('whole number');
        await finishSpeech();
        await say('Add three of these to my pantry.');
        await hear('how many expire on each date');
        assert.match(await speaking(),/for all 3 packages/);
        assert.equal(await rules.getByText(/whole number/).count(),0);
        await finishSpeech();
        await page.evaluate(()=>turnPackage('smudge'));
        await hear('The date isn’t clear');
        await shot('rules-dictate');
        await finishSpeech();
        // The local calendar is still December 31 even though UTC is in January.
        await page.clock.setFixedTime(new Date('2031-12-31T23:30:00-05:00'));
        await say('One expires December 31 and two expire January 1');
        await hear('1 expires on December 31, 2031. 2 expire on January 1, 2032');
        await finishSpeech();
        await say('One expires tomorrow and two expire next Friday');
        await hear('1 expires on January 1, 2032. 2 expire on January 2, 2032');
        await finishSpeech();
        await say('Use by February 29th');
        await hear('Use by February 29, 2032');
        await finishSpeech();
        // Friday evening before the spring time change. Elapsed hours would
        // give Saturday, and "next Friday" must not mean today.
        await page.clock.setFixedTime(new Date('2032-03-12T23:30:00-05:00'));
        await say('2 expire next Friday and 1 expires in 2 weeks');
        await hear('2 expire on March 19, 2032. 1 expires on March 26, 2032');
        await finishSpeech();
        await say('In two and a half days');
        await hear('whole number of days or weeks');
        await finishSpeech();
        await page.clock.setFixedTime(new Date('2032-03-22T23:30:00-04:00'));
        for (const invalid of ['February 29th, 2031','February 29th','04/06/2032','March 32','June eighth twenty eight']) {
            await say(invalid);
            await hear('full year');
            await finishSpeech();
        }
        for (const [phrase,expected] of [
            ['Use by the day after tomorrow','Use by March 24, 2032'],
            ['Best by next Friday','Best by March 26, 2032'],
            ['In a week','Expires March 29, 2032'],
            ['In 10 days','Expires April 1, 2032'],
            ['One expires in two weeks and two expire on April 5','1 expires on April 5, 2032. 2 expire on April 5, 2032'],
            ['Change the first one to tomorrow','1 expires on March 23, 2032. 2 expire on April 5, 2032'],
            ['One best by April 4 and two use by April 7','1 best by April 4, 2032. 2 use by April 7, 2032'],
            ['Change the 2nd date to April 2nd','1 best by April 4, 2032. 2 use by April 2, 2032'],
            ['March 14','Expires March 14, 2033'],
            ['Best by March twenty-second','Best by March 22, 2032'],
            ['Use by March 23rd','Use by March 23, 2032'],
            ['Two expire March 15 and one expires March 22, 2035','2 expire on March 15, 2033. 1 expires on March 22, 2035']
        ]) {
            await say(phrase);
            await hear(expected);
            await finishSpeech();
        }
        // An explicit past year or day is never rolled forward.
        await say('It expires on March twenty-first, twenty thirty-two.');
        await hear('Expires March 21, 2032');
        await finishSpeech();
        await say('Repeat that');
        await hear('Expires March 21, 2032');
        await finishSpeech();
        await say('No');
        await hear('Show the expiration date');
        await finishSpeech();
        await say('Best by May third two thousand and thirty two');
        await hear('Best by May 3, 2032');
        await finishSpeech();
        await say('Use by February 29th, 2032.');
        await hear('Use by February 29, 2032 for all 3 packages');
        await finishSpeech();
        await listening();
        await rules.getByRole('button',{name:'Save date',exact:true}).waitFor();
        await shot('rules-confirm-date');
        // Changing a shared date to a split replaces the pending confirmation.
        await say('Two expire on March 15 and two expire on March 22');
        await hear('I counted 4 packages instead of 3');
        await finishSpeech();
        await say('Yes');
        assert.equal(additions.length,4);
        // Keep both dates available when a misheard count caused a mismatch.
        await say('Change the second one to 1 package');
        await hear('2 expire on March 15, 2033. 1 expires on March 22, 2032');
        assert.match(await speaking(),/add all 3/);
        await finishSpeech();
        await say('Two expire on March 15th and one expires on March 22nd.');
        await hear('2 expire on March 15, 2033. 1 expires on March 22, 2032');
        await finishSpeech();
        await say('Two expire next Friday and one expires in two weeks.');
        const original = '2 expire on March 26, 2032. 1 expires on April 5, 2032';
        await hear(original);
        await finishSpeech();
        await say('Change the third one to tomorrow');
        await hear('Choose a date from 1 to 2');
        assert((await speaking()).includes(original));
        await finishSpeech();
        await say('Change the second one to February 30th');
        await hear('Nothing changed');
        assert((await speaking()).includes(original));
        await finishSpeech();
        await say('Change the second one to next Saturday.');
        const revisedDates = '2 expire on March 26, 2032. 1 expires on March 27, 2032';
        await hear(revisedDates);
        await finishSpeech();
        for (const count of ['zero','1.5','99']) {
            await say('Change the first one to '+count+' packages');
            await hear('Nothing changed');
            assert((await speaking()).includes(revisedDates));
            await finishSpeech();
        }
        await say('Change the first one to three packages.');
        const breakdown = '3 expire on March 26, 2032. 1 expires on March 27, 2032';
        await hear(breakdown);
        assert.match(await speaking(),/add all 4/);
        assert.equal(additions.length,4);
        await finishSpeech();
        // Matching dates still have separate positions during voice review.
        await say('Change the first one to 2 packages that expire next Saturday.');
        const sameDate = '2 expire on March 27, 2032. 1 expires on March 27, 2032';
        await hear(sameDate);
        assert.match(await speaking(),/add all 3/);
        await finishSpeech();
        for (const replacement of ['three packages that expire February 30th','zero packages that expire tomorrow']) {
            await say('Change the first one to '+replacement);
            await hear('Nothing changed');
            assert((await speaking()).includes(sameDate));
            await finishSpeech();
        }
        await say('Change the first one to three packages that expire next Friday.');
        await hear(breakdown);
        assert.match(await speaking(),/add all 4/);
        assert.equal(additions.length,4);
        await finishSpeech();
        await say('Repeat that');
        await hear(breakdown);
        assert.match(await speaking(),/add all 4/);
        await finishSpeech();
        await listening();
        await rules.getByRole('button',{name:'Save dates',exact:true}).waitFor();
        await shot('rules-split-dates');
        await page.evaluate(()=>turnPackage('warnings'));
        await page.waitForTimeout(1600);
        await page.evaluate(()=>{ listeners.at(-1).say('yes',false); listeners.at(-1).say('do not save date'); });
        await page.evaluate(()=>turnPackage('coffee'));
        assert.equal(additions.length,4);
        assert.equal(uploads.length,6);
        await say('Yes.');
        await hear('Added 4 packages of Cold Brew to your pantry. '+breakdown+'.');
        await page.clock.setFixedTime(new Date());
        assert.equal(additions.length,5);
        assert.equal(checks.length,3);
        assert(await page.evaluate(()=>rulesStream.active));
        await finishSpeech();
        await listening();
        await shot('rules-saved-date');
        await say('Add three of these to my pantry');
        await hear('already added');
        assert.equal(additions.length,5);
        await rules.getByRole('button',{name:'Done',exact:true}).tap();
        assert.equal(await speaking(),'');
        assert.equal(await page.evaluate(()=>rulesStream.active),false);
        assert.equal(await rules.locator('textarea').inputValue(),'Water, coffee.');
        await rules.locator('textarea').fill('Water');
        assert.equal(await rules.locator('[data-check=avoid]').count(),0);
        await rules.getByRole('button',{name:'Check rules'}).tap();
        await rules.locator('.pp-record').waitFor();
        await voice.tap();
        assert.equal(await speaking(),'');
        const beforeMute=await spoken();
        assert.equal(uploads.length,6);
        await rules.getByRole('button',{name:'Back',exact:true}).tap();
        await page.evaluate(()=>turnPackage('blank'));
        assert(await commands.isChecked());
        await rulesButton(mobilePicker).tap();
        await listening();
        await page.evaluate(()=>turnPackage('water'));
        await views.first().waitFor();
        await say('Next product!');
        assert.equal(await views.count(),0);
        assert(await page.evaluate(()=>rulesStream.active));
        await say('Stop scanning');
        assert(await page.evaluate(()=>!rulesStream.active && listeners.at(-1).aborted));
        await rules.getByRole('button',{name:'Back',exact:true}).tap();
        await page.evaluate(()=>turnPackage('blank'));
        await rulesButton(mobilePicker).tap();
        await listening();
        await page.evaluate(()=>listeners.at(-1).onerror({error:'not-allowed'}));
        await rules.getByText(/Allow microphone access/).waitFor();
        assert.equal(await voice.getAttribute('aria-pressed'),'false');
        await rules.getByText(/Move closer or adjust the focus/).waitFor();
        await page.waitForTimeout(1400);
        assert.deepEqual(await spoken(),beforeMute);
        await page.evaluate(()=>turnPackage('water'));
        await views.first().waitFor();
        await rules.getByRole('button',{name:'Review manually'}).tap();
        await addPhoto(rules,'Upload photo',labelPhoto);
        await rules.getByLabel('Remove photo 2').waitFor();
        await shot('rules-photos');
        await rules.getByLabel('Enlarge photo 2').tap();
        const zoom = page.locator('#recipeImageLightbox[open]');
        await zoom.getByRole('button',{name:'Zoom in'}).tap();
        await zoom.getByRole('button',{name:'Close image'}).tap();
        await rules.getByLabel('Remove photo 2').tap();
        await rules.getByLabel('Remove photo 1').tap();
        await rules.getByRole('button',{name:'Scan with camera'}).tap();
        await rules.getByRole('button',{name:'Capture photo'}).tap();
        await views.first().waitFor();
        await page.keyboard.press('Escape');
        await rules.getByLabel('Remove photo 1').waitFor();
        assert.equal(await page.evaluate(()=>rulesStream.active),false);
        await rules.getByLabel('Remove photo 1').tap();
        assert.equal(uploads.length,6);
        await page.evaluate(()=>Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:undefined}));
        await addPhoto(rules,'Scan with camera',labelPhoto);
        await rules.locator('[data-check=avoid]').filter({hasText:'No Gluten'}).waitFor();
        assert.equal(uploads.length,7);
        assert.deepEqual(await spoken(),beforeMute);
        await voice.tap();
        assert.match(await speaking(),/Rule conflict.*No Gluten/);
        await rules.getByRole('button',{name:'Close',exact:true}).tap();
        await page.waitForFunction(()=>!speechSynthesis.current);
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
