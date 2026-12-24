const {chromium,webkit,devices} = require(process.argv[1]);
const assert = require('node:assert/strict');
const base = process.argv[2];
const {master,many,mixed,sizes,languages,scanner,phone,...cookie} = JSON.parse(require('node:fs').readFileSync(0,'utf8'));
(async () => {
    const browser = phone && process.env.AI_PANTRY_BROWSER_CHANNEL === 'webkit' ? await webkit.launch()
        : await chromium.launch({channel:process.env.AI_PANTRY_BROWSER_CHANNEL || 'chrome'});
    const context = await browser.newContext({viewport:{width:1440,height:900},reducedMotion:'reduce',hasTouch:!!mixed,
        ...phone && devices['iPhone 13']});
    // Verify exact copy content without replacing the desktop clipboard.
    await context.addInitScript(({unsupported,delayed}) => {
        let text;
        Object.defineProperty(navigator,'clipboard',{value:{
            writeText:async value => {text=value;},readText:async () => text
        }});
        // No test speaks through the system or depends on installed voices.
        const speech = Object.assign(new EventTarget(),{
            voices:[], spoken:[], current:null,
            getVoices() { return this.voices; },
            load(local=['en-GB','en-US','es-MX'],online=['en-US','es-ES']) {
                this.voices = [
                    ...online.map(lang => ({lang,localService:false,default:lang==='en-US'})),
                    ...local.map(lang => ({lang,localService:true}))
                ];
                this.dispatchEvent(new Event('voiceschanged'));
            },
            speak(question) {
                if (this.fail) throw Error('Speech unavailable');
                this.spoken.push(question);
                this.current = question;
                if (!this.stalled && !this.paused) question.onstart?.();
            },
            resume() { this.paused = false; },
            cancel() { this.current = null; },
            finish(event) {
                const last = this.current;
                this.current = null;
                last[event]();
            }
        });
        if (!delayed) speech.load();
        Object.defineProperty(window,'speechSynthesis',{value:unsupported ? undefined : speech});
        window.SpeechSynthesisUtterance = class { constructor(value) { this.text = value; } };
    },{unsupported:!!master,delayed:!!many});
    await context.addCookies([{...cookie,url:base}]);
    await context.route('**/*', route => {
        const {origin,pathname} = new URL(route.request().url());
        if (origin !== base || pathname === '/static/js/firebase-auth.js')
            return route.fulfill({contentType:'text/javascript',body:''});
        if (pathname === '/api/device-status') return route.fulfill({json:{ok:true}});
        return route.continue();
    });
    const page = await context.newPage(), errors=[];
    page.setDefaultTimeout(10000);
    page.on('pageerror',error=>errors.push(error.stack));
    page.on('console',msg=>{if (['error','warning'].includes(msg.type())) errors.push(msg.text());});
    const shot = async name => {
        if (process.env.RECIPE_SCREENSHOTS) await page.screenshot({path:process.env.RECIPE_SCREENSHOTS+'/fq-'+name+'.png'});
    };
    const button = (root,name) => root.getByRole('button',{name,exact:true});
    const dialog = page.locator('.fq-dialog[open]');
    const row = page.locator('li[data-preview-requirement-id]').filter({hasText:'Huancaína sauce'}).first();
    const bar = page.locator('#recipeFoodReview');
    const fit = async () => assert(await dialog.evaluate(d => [...d.querySelectorAll('.fq-view,fieldset,.fq-questions,.fq-options,.fq-rule,.fq-primary,.fq-actions')]
        .every(e=>e.scrollWidth <= e.clientWidth+1)));
    const checks = dialog.locator('.fq-options input');
    const selected = dialog.locator('.fq-tally small');
    const rules = dialog.locator('.fq-rule');
    const capture = async (name, fromTop=true) => {
        await fit();
        if (fromTop) await dialog.locator('.fq-view').evaluate(view => {view.scrollTop=0;});
        if (process.env.RECIPE_SCREENSHOTS)
            await dialog.screenshot({path:process.env.RECIPE_SCREENSHOTS+'/fq-'+name+'.png',animations:'disabled',scale:'css'});
    };
    const read = button(dialog,'Read aloud in English'), stop = button(dialog,'Stop reading in English');
    const spanish = button(dialog,'Read aloud in Spanish');
    const language = dialog.getByRole('combobox',{name:'Language',exact:true});
    const chooseLanguage = async code => {
        await language.selectOption(code);
        await dialog.locator('.fq-primary p[lang^="'+code+'-"]').waitFor();
        assert.equal(await language.inputValue(),code);
    };
    const more = button(dialog,'More options');
    const menu = dialog.getByRole('dialog',{name:'More options',exact:true});
    const closeOptions = button(menu,'Close options');
    const autoShare = dialog.locator('.fq-menu input[type=checkbox]');
    const openSettings = async () => {
        await more.click();
        await menu.getByText('Voice settings',{exact:true}).click();
        await menu.getByRole('checkbox',{name:'Auto-share',exact:true}).waitFor();
    };
    async function setSharing(enabled) {
        await openSettings();
        assert.equal(await autoShare.isChecked(),!enabled);
        await autoShare.press('Space');
        assert.equal(await autoShare.isChecked(),enabled);
        await closeOptions.click();
        await menu.waitFor({state:'hidden'});
    }
    async function copyQuestion(name) {
        await more.click();
        await button(menu,name).click();
        await menu.waitFor({state:'hidden'});
        await page.waitForFunction(()=>document.activeElement?.getAttribute('aria-label') === 'More options');
    }
    const consent = dialog.getByRole('group',{name:'Use an online Spanish voice?'});
    const approve = button(consent,'Share and read once');
    const silent = async () => assert(await page.evaluate(() => !speechSynthesis.current));
    async function checkReaderLayout(action) {
        assert(await autoShare.isHidden() && await menu.isHidden());
        const bounds = await action.boundingBox(), trigger = await more.boundingBox();
        const text = await dialog.locator('.fq-primary p').boundingBox();
        assert(bounds.height >= 44 && trigger.width >= 44 && trigger.height >= 44);
        assert(Math.abs(bounds.width-text.width) < 1 && Math.abs(bounds.x-text.x) < 1);
        assert(trigger.y+trigger.height <= text.y+1 && bounds.y >= text.y+text.height);
    }
    async function checkMenu() {
        assert(await menu.evaluate(el=>{
            const rect = el.getBoundingClientRect();
            return rect.left >= 0 && rect.right <= innerWidth && rect.top >= 0 && rect.bottom <= innerHeight &&
                el.scrollWidth <= el.clientWidth+1;
        }));
    }
    const onlineNotice = dialog.getByText(/Read aloud sends this question, including any private terms/);
    async function checkSpeech(lang='en-US',local=false) {
        const spoken = await page.evaluate(() => {
            const u = speechSynthesis.current;
            return [u.text,u.lang,u.voice.lang,u.voice.localService];
        });
        assert.deepEqual(spoken,[await dialog.locator('.fq-primary p').textContent(),lang,lang,local]);
    }
    async function checkReader() {
        const requests = [];
        // The app shell polls job status independently while the modal is open.
        const polls = [base+'/api/jobs/recent?limit=25',base+'/api/extract_progress'];
        const track = req => {
            if (req.method() !== 'GET' || !polls.includes(req.url())) requests.push(req.url());
        };
        page.on('request',track);
        assert(await read.isDisabled());
        assert(await autoShare.isHidden() && !await autoShare.isChecked());
        await dialog.locator('.fq-reader').getByText(/No English voice is available/).waitFor();
        await page.evaluate(() => speechSynthesis.load());
        assert.equal(await page.evaluate(() => speechSynthesis.spoken.length),0);
        await checkReaderLayout(read);
        assert(await onlineNotice.isHidden());
        await capture('card-desktop');
        await page.setViewportSize({width:390,height:844});
        await capture('card-mobile-top');
        await dialog.locator('.fq-primary').evaluate(el=>el.scrollIntoView({block:'center'}));
        await capture('card-mobile',false);
        await page.setViewportSize({width:1440,height:1024});
        await dialog.locator('.fq-view').evaluate(view => {view.scrollTop=0;});
        await more.press('Enter');
        await menu.waitFor();
        assert(await button(menu,'Copy question').isVisible());
        assert(await button(menu,'Copy all').isHidden());
        await page.keyboard.press('Escape');
        await menu.waitFor({state:'hidden'});
        assert(await more.evaluate(el=>el===document.activeElement));
        await setSharing(true);
        assert(await autoShare.isChecked() && await onlineNotice.isVisible());
        assert.equal(await read.getAttribute('aria-describedby'),await onlineNotice.getAttribute('id'));
        await page.mouse.move(0,0);
        await capture('collapsed');
        await checkReaderLayout(read);
        const bounds = await read.boundingBox();
        await read.hover();
        await dialog.getByRole('tooltip').filter({hasText:'Share this question online and read it aloud.'}).waitFor();
        const tip = await dialog.getByRole('tooltip').boundingBox(), modal = await dialog.boundingBox();
        assert(tip.x >= modal.x && tip.x + tip.width <= modal.x + modal.width);
        await capture('read-tooltip');
        await page.keyboard.press('Escape');
        assert(await dialog.isVisible() && !await dialog.getByRole('tooltip').count());
        await read.press('Enter');
        await checkSpeech();
        assert.deepEqual(await stop.boundingBox(),bounds);
        await page.mouse.move(0,0);
        await capture('reading');
        await stop.hover();
        await dialog.getByRole('tooltip').filter({hasText:'Stop reading this question.'}).waitFor();
        await stop.press('Space');
        await silent();
        await read.click();
        // A cancelled utterance can report completion after another has started.
        await page.evaluate(() => {
            speechSynthesis.spoken[0].onend();
            speechSynthesis.spoken[0].onerror();
        });
        assert(await stop.isVisible());
        await checkSpeech();
        await page.evaluate(() => speechSynthesis.finish('onend'));
        assert(await read.isEnabled());
        await read.click();
        await page.evaluate(() => speechSynthesis.finish('onerror'));
        await dialog.getByText(/Unable to read this question/).waitFor();
        await page.evaluate(() => { speechSynthesis.fail = true; });
        await button(dialog,'Retry').click();
        assert(await read.isEnabled());
        await page.evaluate(() => { speechSynthesis.fail = false; });
        await button(dialog,'Retry').click();
        await checkSpeech();
        assert(await button(dialog,'Retry').isHidden());
        await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pagehide')));
        await silent();
        await read.evaluate(el => { el.click(); el.click(); el.click(); });
        await checkSpeech();
        await stop.click();
        await silent();
        page.off('request',track);
        assert.deepEqual(requests,[]);
    }
    const address = base + '/recipe/edit?viewer_user_id=user-a&url='+encodeURIComponent('https://example.com/dish0')+'#recipe-preview';
    try {
        if (master) {
            // The seeded tomato record references a thumbnail outside the test data root.
            await page.route('**/static/generated/tomato.png',route => route.fulfill({status:204}));
            await page.goto(base+'/admin/master-data/ingredients?sort=manual_order');
            assert.equal(await page.title(),'Ingredient');
            const record = page.locator('[data-ingredient-master-row][data-master-record-id="'+master+'"]');
            await record.locator('[data-ingredient-row-name]').click();
            await record.locator('[data-ingredient-row-alias]').click();
            const aliases = page.locator('#ingredientAliasManager');
            await aliases.getByText('Food relationships',{exact:true}).click();
            await aliases.locator('.fq-trigger').click();
            await dialog.locator('.fq-sub').getByText(/tomato/i).waitFor();
            assert(await read.isDisabled());
            await dialog.locator('.fq-reader').getByText('Read aloud is unavailable on this device.').waitFor();
            await fit();
            await button(dialog,'Close').click();
            assert(await aliases.isVisible());
            console.log(JSON.stringify({errors,base}));
            return;
        }
        await page.goto(address);
        await row.locator('.fq-trigger').waitFor();
        await page.evaluate(()=>window.aiPantryTheme.setPreference('dark'));
        assert.equal(page.url(),address);
        assert(await page.title());
        assert.equal(await page.locator('vite-error-overlay,nextjs-portal').count(),0);
        const snapshot = () => page.evaluate(()=>recipeEditorCurrentSaveSnapshot());
        const original = await snapshot();
        if (phone) {
            const loadPhoneVoices = () => page.evaluate(() => {
                const synth = speechSynthesis;
                synth.paused = true;
                synth.voices = [
                    {lang:'en-US',name:'Novelty',voiceURI:'com.apple.speech.synthesis.voice.Novelty'},
                    {lang:'en-US',name:'Samantha',voiceURI:'com.apple.voice.compact.en-US.Samantha'},
                    {lang:'es-ES',name:'Spanish',voiceURI:'es'}
                ].map(v => ({...v,default:true,localService:true}));
            });
            await loadPhoneVoices();
            await row.locator('.fq-trigger').tap();
            await read.waitFor();
            for (const [width,height] of [[320,568],[375,667],[430,932],[844,390],[390,844]]) {
                await page.setViewportSize({width,height});
                await fit();
                await checkReaderLayout(read);
                await more.tap();
                await menu.waitFor();
                await checkMenu();
                if (width === 390) await capture('mobile-options',false);
                await menu.getByText('Playback troubleshooting',{exact:true}).tap();
                await menu.getByText(/Check media volume/).waitFor();
                await menu.getByText('Voice settings',{exact:true}).tap();
                await menu.getByText(/Read aloud uses a voice on your device/).waitFor();
                await checkMenu();
                await page.touchscreen.tap(4,4);
                await menu.waitFor({state:'hidden'});
                assert(await dialog.isVisible() && await more.evaluate(el=>el===document.activeElement));
            }
            await silent();
            await read.tap();
            await stop.waitFor();
            await checkSpeech('en-US',true);
            assert.equal(await page.evaluate(()=>speechSynthesis.current.voice.name),'Samantha');
            assert(await onlineNotice.isHidden());
            await page.evaluate(()=>speechSynthesis.finish('onend'));
            await page.evaluate(()=>{ speechSynthesis.stalled=true; });
            await read.tap();
            const starting = button(dialog,'Cancel playback in English');
            await starting.waitFor();
            assert(await stop.isHidden());
            await capture('phone-starting',false);
            await dialog.getByText(/Speech didn’t start/).waitFor({timeout:12000});
            await silent();
            assert(await read.isEnabled());
            await capture('phone-retry',false);
            await button(dialog,'Voice settings').tap();
            const picker = menu.getByLabel('Voice on this device');
            await picker.waitFor();
            assert.equal(await picker.locator('option').count(),2);
            await capture('phone-settings',false);
            await picker.selectOption({index:0});
            await closeOptions.tap();
            assert(await read.evaluate(el => el === document.activeElement));
            await silent();
            await read.tap();
            await page.evaluate(()=>{
                speechSynthesis.spoken[1].onstart();
                speechSynthesis.spoken[1].onend();
            });
            assert(await starting.isVisible());
            await page.evaluate(()=>speechSynthesis.current.onboundary());
            await stop.waitFor();
            assert.equal(await page.evaluate(()=>speechSynthesis.current.voice.name),'Novelty');
            await stop.tap();
            await silent();
            await read.tap();
            await starting.tap();
            await silent();
            await page.evaluate(()=>{ speechSynthesis.stalled=false; });
            await read.tap();
            await stop.waitFor();
            await capture('phone-reading',false);
            await button(dialog,'Close').tap();
            await dialog.waitFor({state:'detached'});
            await silent();
            assert.equal(await snapshot(),original);
            // The chosen voice survives a fresh page. Speech must still wait for a tap.
            await page.reload();
            await loadPhoneVoices();
            await row.locator('.fq-trigger').tap();
            await read.waitFor();
            await silent();
            await read.tap();
            assert.equal(await page.evaluate(()=>speechSynthesis.current.voice.name),'Novelty');
            await page.evaluate(()=>speechSynthesis.current.onerror({error:'audio-hardware'}));
            await dialog.getByText(/Audio output is unavailable/).waitFor();
            await button(dialog,'Retry').tap();
            await checkSpeech('en-US',true);
            await stop.tap();
            await setSharing(true);
            await page.reload();
            await row.locator('.fq-trigger').tap();
            await onlineNotice.waitFor();
            assert(await autoShare.isChecked());
            await silent();
            await setSharing(false);
            await page.reload();
            await row.locator('.fq-trigger').tap();
            await read.waitFor();
            assert(!await autoShare.isChecked() && await onlineNotice.isHidden());
            await silent();
            console.log(JSON.stringify({errors,base}));
            return;
        }
        if (scanner) {
            await require(scanner.script)({page,dialog,row,button,scanner,capture,shot,fit,checks});
            assert.equal(await snapshot(), original);
            console.log(JSON.stringify({errors,base}));
            return;
        }
        if (languages) {
            const open = async () => {
                await row.locator('.fq-trigger').click();
                await language.waitFor();
            };
            const primary = dialog.locator('.fq-primary p');
            const reset = button(dialog,'Forget the saved language for this restaurant');
            const suggestion = dialog.getByRole('button',{name:/Spanish suggested/});
            const requests = [];
            let releaseItalian;
            const hold = new Promise(resolve => { releaseItalian = resolve; });
            await page.route('**/api/food_rules/questions', async route => {
                const request = route.request().postDataJSON();
                if (request.action !== 'translate' || request.cache_only) return route.fallback();
                requests.push(request.language);
                if (request.language === 'it') {
                    await hold;
                    return route.fulfill({json:{ok:true,status:'completed',result:{primary:'Domanda precedente?',followups:[]}}});
                }
                if (request.language === 'de') return route.fulfill({json:{ok:true,status:'failed',error:'AI allowance reached.'}});
                return route.fallback();
            });
            await open();
            assert.equal(await language.inputValue(),'en');
            assert.equal(await language.locator('option').count(),13);
            assert.match(await suggestion.getAttribute('title'),/Peruvian cuisine and the dish name/);
            await suggestion.click();
            assert(await dialog.locator('.fq-language-reason').isVisible());
            assert.deepEqual(requests,[]);
            await capture('recommended');
            await suggestion.click();
            const english = await primary.innerText();
            await chooseLanguage('es');
            await reset.waitFor();
            await capture('translated');
            const text = await primary.innerText();
            await copyQuestion('Copy question');
            await dialog.getByText('Copied to clipboard.').waitFor();
            assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),text);
            await setSharing(true);
            await spanish.click();
            await checkSpeech('es-ES');
            await page.evaluate(() => speechSynthesis.load(['en-US','fr-CA'],['fr-FR','es-ES','ar-SA','ja-JP']));
            await chooseLanguage('fr');
            await silent();
            await button(dialog,'Read aloud in French').click();
            await checkSpeech('fr-FR');
            await capture('french-reading');
            await chooseLanguage('es');
            await silent();
            assert.equal(await primary.innerText(),text);
            assert.deepEqual(requests,['es','fr']);
            await chooseLanguage('en');
            assert.equal(await primary.innerText(),english);
            const saved = page.waitForResponse(res => res.url().endsWith('/api/food_rules/questions') &&
                res.request().postDataJSON().action === 'language' && res.request().postDataJSON().language === 'fr');
            await chooseLanguage('fr');
            await saved;
            await button(dialog,'Close').click();
            await dialog.waitFor({state:'detached'});
            await open();
            await dialog.locator('.fq-primary p[lang="fr-FR"]').waitFor();
            assert.equal(await language.inputValue(),'fr');
            assert.deepEqual(requests,['es','fr']);
            await reset.click();
            await suggestion.waitFor();
            assert.equal(await language.inputValue(),'en');
            const started = page.waitForRequest(req => req.url().endsWith('/api/food_rules/questions') &&
                req.postDataJSON().action === 'translate' && req.postDataJSON().language === 'it');
            await language.selectOption('it');
            await started;
            await chooseLanguage('ar');
            releaseItalian();
            await page.setViewportSize({width:390,height:844});
            await page.evaluate(()=>window.aiPantryTheme.setPreference('light'));
            await button(dialog,'Read aloud in Arabic').click();
            await checkSpeech('ar-SA');
            assert.equal(await primary.getAttribute('dir'),'rtl');
            await capture('arabic-mobile');
            await chooseLanguage('ja');
            await silent();
            assert.match(await primary.innerText(),/？$/);
            await page.setViewportSize({width:320,height:640});
            await fit();
            await language.selectOption('de');
            await dialog.getByText('AI allowance reached.').waitFor();
            assert.equal(await primary.innerText(),english);
            await button(dialog,'Translate to German · AI').waitFor();
            await reset.click();
            await suggestion.waitFor();
            await button(dialog,'Close').click();
            await open();
            assert.equal(await language.inputValue(),'en');
            assert.deepEqual(requests,['es','fr','it','ar','ja','de']);
            assert.equal(await snapshot(),original);
            console.log(JSON.stringify({errors,base}));
            return;
        }
        if (sizes) {
            const triggers = page.locator('li.recipe-task-row .fq-trigger');
            assert.equal(await triggers.count(),sizes.length);
            for (const [index,total] of sizes.entries()) {
                await triggers.nth(index).click();
                await selected.waitFor();
                assert.equal(await checks.count(),total);
                assert.equal(await dialog.locator('.fq-options input:visible').count(),Math.min(4,total));
                assert.equal(await selected.innerText(),Math.min(total,3)+' selected');
                if (total > 4) {
                    assert.equal(await dialog.locator('.fq-chip:visible .fq-confirmed_conflict').count(),4);
                    assert.match(await dialog.locator('.fq-extra-conflicts').innerText(),/Additional confirmed conflicts/);
                    await capture('additional-conflicts');
                }
                await button(dialog,total > 4 ? 'View all dietary concerns' : 'View details').click();
                assert.equal(await rules.count(),total);
                assert(await checks.first().evaluate(n => n === document.activeElement));
                assert.equal(await dialog.locator('.fq-confirmed_conflict').count(),Math.min(total,5));
                await checks.first().press('Space');
                await button(dialog,'Show fewer').click();
                assert(!await checks.first().isChecked());
                assert.equal(await selected.innerText(),(Math.min(total,3)-1)+' selected');
                await page.keyboard.press('Escape');
                await dialog.waitFor({state:'detached'});
                assert(await triggers.nth(index).evaluate(n => n === document.activeElement));
            }
            assert.equal(await snapshot(),original);
            console.log(JSON.stringify({errors,base}));
            return;
        }
        if (mixed) {
            await page.locator('.food-review-toggle').click();
            const cards = bar.locator('[data-finding]');
            const three = cards.first(), conflict = cards.last();
            assert.equal(await cards.count(),2);
            assert.equal(await three.locator('.food-check-chips .fq-chip').count(),3);
            assert.equal(await three.locator('.food-check-chips button').count(),0);
            await button(three,'View 3 dietary checks').click();
            assert.equal(await three.locator('.food-check-row:visible').count(),3);
            await button(three,'Hide 3 dietary checks').click();
            const warning = await conflict.locator(':scope > .food-conflict').innerText();
            for (const name of ['Ginger','Garlic','Onion','Cumin']) assert(warning.includes(name),warning);
            assert.equal(await conflict.locator('.food-check-chips .fq-chip').count(),3);
            assert(await button(conflict,'+2 more').isVisible());
            await button(conflict,'View 5 dietary checks').click();
            assert.equal(await conflict.locator('.food-check-row .food-conflict').count(),4);
            assert.equal(await conflict.locator('.food-check-row').filter({hasText:'Verify'}).count(),1);
            assert.match(await conflict.innerText(),/Formulation varies/);
            assert.match(await conflict.innerText(),/Matched/);
            await button(conflict,'Ask about this ingredient').click();
            await button(dialog,'View all dietary concerns').click();
            const statuses = dialog.locator('.fq-rule-status');
            assert.deepEqual(await statuses.allTextContents(),['Confirmed conflict','Confirmed conflict',
                'Confirmed conflict','Confirmed conflict','Verify']);
            assert.equal(await dialog.locator('.fq-confirmed_conflict').count(),4);
            await capture('mixed');
            await button(dialog,'Clear selection').click();
            assert.equal(await selected.innerText(),'0 of 5 selected');
            assert.equal(await dialog.locator('.fq-confirmed_conflict:visible').count(),4);
            await page.setViewportSize({width:320,height:844});
            assert(!await autoShare.isChecked());
            await silent();
            await read.tap();
            await checkSpeech('en-US',true);
            await fit();
            await stop.tap();
            await silent();
            await checkReaderLayout(read);
            assert(!await autoShare.isChecked());
            await page.evaluate(() => speechSynthesis.load([]));
            assert(!await autoShare.isChecked());
            await setSharing(true);
            await silent();
            await read.tap();
            await checkSpeech('en-US',false);
            await fit();
            await stop.tap();
            await setSharing(false);
            assert(!await autoShare.isChecked());
            await silent();
            await button(dialog,'Close').click();
            await dialog.waitFor({state:'detached'});
            await button(conflict,'Ask about this ingredient').click();
            await more.waitFor();
            assert(!await autoShare.isChecked());
            await button(dialog,'Close').click();
            assert(await bar.evaluate(el => el.scrollWidth <= el.clientWidth+1));
            assert.equal(await snapshot(),original);
            console.log(JSON.stringify({errors,base}));
            return;
        }
        if (many) {
            await page.setViewportSize({width:1440,height:1024});
            const entry = page.locator('li.recipe-task-row').filter({hasText:'Bouillon cubes'}).locator('.fq-trigger').first();
            await entry.click();
            await dialog.getByText('16 dietary checks need verification').waitFor();
            const primary = dialog.locator('.fq-primary p');
            const shared = async () => JSON.parse(await dialog.locator('pre').textContent());
            assert.equal(await selected.innerText(),'3 selected');
            assert.equal(await dialog.locator('.fq-chip:visible').count(),4);
            assert.match(await primary.innerText(),/brand of bouillon cubes.*gluten/i);
            assert.deepEqual((await shared()).ingredients[0].bundle,['chicken broth','Bouillon cubes']);
            await checkReader();
            await button(dialog,'+12 more').click();
            assert.equal(await checks.count(),16);
            assert(await checks.nth(4).evaluate(node => node === document.activeElement));
            assert.equal(await selected.innerText(),'3 of 16 selected');
            assert.equal(await rules.count(),16);
            assert.deepEqual(await dialog.locator('.fq-columns strong').allTextContents(),['Include','Dietary rule','Status']);
            assert.equal(await rules.filter({hasText:'Verify'}).count(),16);
            assert.match(await rules.last().innerText(),/Review concentrated iodine sources/);
            const titles = await rules.locator('span > span').allTextContents();
            assert.equal(await button(dialog,'Show fewer').getAttribute('aria-expanded'),'true');
            await capture('expanded');
            await checks.nth(4).press('Space');
            assert.equal(await selected.innerText(),'4 of 16 selected');
            await checks.nth(4).press('Enter');
            assert.equal(await selected.innerText(),'3 of 16 selected');
            await checks.last().focus();
            assert(await dialog.locator('.fq-options').evaluate(el => el.scrollTop > 0 &&
                Math.abs(el.firstChild.getBoundingClientRect().top - el.getBoundingClientRect().top) <= 2));
            await rules.last().click();
            assert(await checks.last().isChecked());
            await button(dialog,'Show fewer').click();
            assert.equal(await selected.innerText(),'4 selected');
            assert(await checks.first().evaluate(node => node === document.activeElement));
            await button(dialog,'View all dietary concerns').press('Enter');
            assert(await checks.last().isChecked());
            await button(dialog,'Select all').click();
            assert.equal(await selected.innerText(),'16 of 16 selected');
            assert.doesNotMatch(await primary.innerText(),/MSG/);
            await page.setViewportSize({width:320,height:568});
            await fit();
            assert((await dialog.locator('.fq-additional').innerText()).length > 100);
            assert.equal(await primary.evaluate(el=>getComputedStyle(el).userSelect),'text');
            await read.scrollIntoViewIfNeeded();
            const readerBounds = await read.boundingBox();
            assert(readerBounds.y+readerBounds.height <= (await dialog.locator('footer').boundingBox()).y+1);
            await capture('long-mobile',false);
            await more.click();
            await checkMenu();
            assert(await button(menu,'Copy all').isVisible());
            await capture('copy-options',false);
            await closeOptions.click();
            await page.setViewportSize({width:1440,height:1024});
            await copyQuestion('Copy question');
            await dialog.getByText('Copied to clipboard.').waitFor();
            assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),await primary.innerText());
            await copyQuestion('Copy all');
            await dialog.getByText('Copied to clipboard.').waitFor();
            assert.match(await page.evaluate(()=>navigator.clipboard.readText()),/titanium dioxide/);
            await read.click();
            await checkSpeech();
            await button(dialog,'Clear selection').click();
            await silent();
            assert.equal(await selected.innerText(),'0 of 16 selected');
            assert.doesNotMatch(await primary.innerText(),/gluten|nitrates|MSG/i);
            await dialog.getByRole('checkbox',{name:/^No citric acid$/i}).check();
            await button(dialog,'Show fewer').click();
            await read.click();
            await dialog.getByLabel('Recipient').selectOption('manufacturer');
            await dialog.getByText('Ask the manufacturer').waitFor();
            await silent();
            assert.equal(await selected.innerText(),'1 selected');
            assert.match(await primary.innerText(),/sub-ingredients.*citric acid/);
            await dialog.getByLabel('Recipient').selectOption('restaurant');
            await dialog.getByText('Ask the restaurant').waitFor();
            const disclosed = await shared();
            await read.click();
            await button(dialog,'Generate with AI').click();
            await dialog.getByText('AI suggestion',{exact:false}).waitFor();
            await silent();
            await dialog.getByLabel('Gluten',{exact:true}).check();
            await dialog.getByText(/out of date/).waitFor();
            assert.match(await primary.innerText(),/gluten.*citric acid/i);
            await dialog.getByLabel('Gluten',{exact:true}).uncheck();
            await chooseLanguage('es');
            await dialog.getByText('¿Pueden comprobar si contiene citric acid?').waitFor();
            await page.evaluate(() => speechSynthesis.load(['en-US'],['fr-FR']));
            assert(await spanish.isDisabled());
            assert(await autoShare.isHidden());
            await dialog.locator('.fq-reader').getByText(/No Spanish voice is available/).waitFor();
            await page.evaluate(() => speechSynthesis.load(['en-US']));
            assert(await spanish.isEnabled());
            assert(await autoShare.isChecked() && await onlineNotice.isVisible());
            await silent();
            await spanish.click();
            await checkSpeech('es-ES',false);
            assert(await consent.isHidden());
            await button(dialog,'Stop reading in Spanish').click();
            await setSharing(false);
            assert(!await autoShare.isChecked());
            const spokenBefore = await page.evaluate(() => speechSynthesis.spoken.length);
            await spanish.click();
            await consent.waitFor();
            assert.equal(await consent.locator('q').textContent(),await primary.textContent());
            assert(await button(consent,'Cancel').evaluate(el => el === document.activeElement));
            await capture('online-confirm');
            await button(consent,'Cancel').click();
            await silent();
            await spanish.press('Enter');
            await consent.waitFor();
            await page.keyboard.press('Escape');
            assert(await dialog.isVisible() && await consent.isHidden());
            assert(await spanish.evaluate(el => el === document.activeElement));
            await spanish.click();
            assert.equal(await page.evaluate(() => speechSynthesis.spoken.length),spokenBefore);
            await approve.click();
            await checkSpeech('es-ES',false);
            await button(dialog,'Stop reading in Spanish').click();
            await silent();
            await spanish.click();
            await consent.waitFor();
            assert.equal(await page.evaluate(() => speechSynthesis.spoken.length),spokenBefore+1);
            // Opting in while the prompt is visible only changes the next click.
            await setSharing(true);
            assert(await autoShare.isChecked() && await consent.isHidden());
            assert.equal(await page.evaluate(() => speechSynthesis.spoken.length),spokenBefore+1);
            await page.mouse.move(0,0);
            await capture('auto-share');
            await checkReaderLayout(spanish);
            await spanish.click();
            await checkSpeech('es-ES',false);
            assert(await consent.isHidden() && await autoShare.isChecked());
            assert.equal(await page.evaluate(() => speechSynthesis.spoken.length),spokenBefore+2);
            await page.evaluate(() => speechSynthesis.finish('onend'));
            await spanish.press('Enter');
            await checkSpeech('es-ES',false);
            await button(dialog,'Stop reading in Spanish').click();
            await setSharing(false);
            await spanish.click();
            await consent.waitFor();
            await silent();
            const stale = await approve.elementHandle();
            await chooseLanguage('en');
            await stale.evaluate(el => el.click());
            await silent();
            assert(!await autoShare.isChecked() && await onlineNotice.isHidden());
            await read.click();
            await checkSpeech('en-US',true);
            await stop.click();
            await chooseLanguage('es');
            assert(!await autoShare.isChecked());
            await setSharing(true);
            await chooseLanguage('en');
            await checkReaderLayout(read);
            assert(await autoShare.isChecked() && await onlineNotice.isVisible());
            await page.mouse.move(0,0);
            await capture('english');
            await silent();
            await read.click();
            await checkSpeech('en-US',false);
            await checkReaderLayout(stop);
            assert(await autoShare.isChecked() && await dialog.locator('.fq-online-confirm').isHidden());
            await stop.click();
            await silent();
            await chooseLanguage('es');
            await page.evaluate(() => speechSynthesis.load());
            await checkReaderLayout(spanish);
            assert(await autoShare.isChecked() && await onlineNotice.isVisible());
            await spanish.click();
            await checkSpeech('es-ES',false);
            await button(dialog,'Stop reading in Spanish').click();
            await page.evaluate(() => speechSynthesis.load(['es-MX'],['en-US']));
            assert(await autoShare.isChecked() && await onlineNotice.isHidden());
            await openSettings();
            await menu.getByText(/Read aloud uses a voice on your device/).waitFor();
            await closeOptions.click();
            // The voice list can change before the browser dispatches voiceschanged.
            await page.evaluate(() => speechSynthesis.voices.push({lang:'es-ES',localService:false}));
            await spanish.click();
            await consent.waitFor();
            await silent();
            assert(await onlineNotice.isVisible());
            await button(consent,'Cancel').click();
            await page.evaluate(() => speechSynthesis.load(['es-MX'],['en-US']));
            await spanish.click();
            await checkSpeech('es-MX',true);
            await setSharing(false);
            await dialog.getByLabel('Gluten',{exact:true}).press('Space');
            await silent();
            assert(!await autoShare.isChecked());
            await button(dialog,'Translate to Spanish · AI').waitFor();
            assert.equal(await dialog.locator('.fq-primary p').getAttribute('lang'),'en-US');
            assert.equal(await selected.innerText(),'2 selected');
            await button(dialog,'Close').click();
            assert.equal(await snapshot(),original);
            if (!await bar.isVisible()) await page.locator('.food-review-toggle').click();
            const finding = name => bar.locator('[data-finding]').filter({has:page.getByText(name,{exact:true})});
            const cubes = finding('Bouillon cubes'), sauce = finding('Crema de Huancaína sauce');
            const view = card => button(card,'View 16 dietary checks');
            const hide = card => button(card,'Hide 16 dietary checks');
            const captureCards = async (name, target) => {
                await page.mouse.move(1,1);
                assert(await bar.evaluate(el => [el,...el.querySelectorAll('[data-finding],.food-check-details')]
                    .every(n => n.scrollWidth <= n.clientWidth+1)));
                if (process.env.RECIPE_SCREENSHOTS) {
                    // Keep the sticky toolbar clear of the captured card.
                    await target.evaluate(el => {
                        el.scrollIntoView({block:'start',behavior:'instant'});
                        document.getElementById('appContent').scrollTop -=
                            document.querySelector('.recipe-preview-heading').offsetHeight + 12;
                    });
                    await target.screenshot({path:process.env.RECIPE_SCREENSHOTS+'/review-'+name+'.png',animations:'disabled'});
                }
            };
            assert.match(await page.title(),/Papas/);
            assert.deepEqual(await bar.locator('.food-review-counts b').allTextContents(),['0','0','2','0']);
            for (const card of [cubes,sauce]) {
                assert.equal(await view(card).getAttribute('aria-expanded'),'false');
                assert.deepEqual(await card.locator('.fq-chip').allTextContents(),['Composition needs verification']);
                assert.equal(await card.locator('input').count(),0);
                assert.equal(await card.locator('.food-check-row:visible').count(),0);
                assert.doesNotMatch(await card.innerText(), /Citric acid|Gluten|Nitrates/i);
                assert.equal(await view(card).getAttribute('aria-controls'),
                    await card.locator('.food-check-details').getAttribute('id'));
                assert.equal((await card.innerText()).match(/Formulation varies/g)?.length,1);
            }
            const activity = [];
            const track = request => {
                // The global notification timer runs independently of these interactions.
                const path = new URL(request.url()).pathname;
                if (request.method() !== 'GET' || (path.startsWith('/api/') && path !== '/api/notifications'))
                    activity.push(request.url());
            };
            page.on('request',track);
            const pdf = page.locator('.recipe-pdf-indicator').first();
            const pdfStatus = await pdf.textContent();
            await page.setViewportSize({width:1920,height:1080});
            await captureCards('collapsed',bar.locator('.food-review-findings'));
            await view(cubes).click();
            assert(await hide(cubes).evaluate(n => n === document.activeElement));
            assert.equal(await cubes.locator('.food-check-row:visible').count(),16);
            assert.deepEqual(await cubes.locator('.food-check-row > div').evaluateAll(
                rows => rows.map(row => row.firstChild.textContent)),titles);
            assert.equal((await cubes.innerText()).match(/Formulation varies/g)?.length,1);
            assert.match(await cubes.innerText(),/chicken broth \+ Bouillon cubes → Bouillon cubes/);
            assert(await view(sauce).isVisible());
            await captureCards('expanded',cubes);
            await view(sauce).press('Enter');
            assert.equal(await bar.locator('.food-check-row:visible').count(),32);
            await hide(cubes).press('Space');
            assert(await view(cubes).isVisible() && await hide(sauce).isVisible());
            await button(bar,'Flagged only').click();
            assert(await view(cubes).isVisible() && await hide(sauce).isVisible());
            await button(bar,'Flagged only').click();
            await hide(sauce).click();
            for (const width of [820,390,320]) {
                await page.setViewportSize({width,height:844});
                await page.evaluate(()=>window.aiPantryTheme.setPreference('light'));
                await captureCards('collapsed-'+width,bar.locator('.food-review-findings'));
                await view(cubes).click();
                assert.equal(await cubes.locator('.food-check-row:visible').count(),16);
                if (process.env.RECIPE_SCREENSHOTS) await page.setViewportSize({width,height:1300});
                await captureCards('expanded-'+width,cubes);
                await hide(cubes).click();
            }
            await view(sauce).click();
            page.off('request',track);
            assert.deepEqual(activity,[]);
            assert.equal(await pdf.textContent(),pdfStatus);
            assert.equal(await snapshot(),original);
            await button(sauce,'Ask about this ingredient').click();
            await dialog.getByText('3 selected').waitFor();
            assert.match(await primary.innerText(),/Crema de Huancaína sauce/i);
            assert.doesNotMatch(await primary.innerText(),/bouillon/i);
            assert(!('bundle' in (await shared()).ingredients[0]));
            await button(dialog,'Close').click();
            assert(await hide(sauce).isVisible() && await view(cubes).isVisible());
            await page.setViewportSize({width:390,height:844});
            await page.evaluate(()=>window.aiPantryTheme.setPreference('light'));
            await page.evaluate(()=>speechSynthesis.load());
            await button(finding('Bouillon cubes'),'Ask about this ingredient').click();
            await dialog.getByText('3 selected').waitFor();
            assert.match(await primary.innerText(),/bouillon cubes/i);
            await capture('checks-mobile');
            const mobileBounds = await read.boundingBox();
            assert(mobileBounds.height >= 44);
            await read.click();
            await checkSpeech('en-US',true);
            await capture('reading-mobile');
            assert.deepEqual(await stop.boundingBox(),mobileBounds);
            await stop.click();
            await button(dialog,'View all dietary concerns').click();
            assert.equal(await dialog.locator('.fq-options').evaluate(n => n.scrollTop),0);
            await capture('mobile-expanded');
            await page.setViewportSize({width:820,height:844});
            await capture('tablet-expanded');
            await page.setViewportSize({width:320,height:640});
            await fit();
            await page.setViewportSize({width:390,height:844});
            await dialog.getByText('Why ask?',{exact:true}).click();
            await dialog.locator('details').getByText(/No gluten/i).first().waitFor();
            await fit();
            await read.click();
            await page.evaluate(()=>window.dispatchEvent(new Event('pantry-food-rules')));
            await dialog.waitFor({state:'hidden'});
            await silent();
            assert.equal(await snapshot(),original);
            console.log(JSON.stringify({errors,base,shared:disclosed}));
            return;
        }
        assert.match(await row.locator('.fq-trigger').getAttribute('title'),/restaurant/);
        await row.locator('.fq-trigger').click();
        await dialog.getByText('Local suggestion',{exact:false}).waitFor();
        await button(dialog,'Generate with AI').click();
        await dialog.getByText('What do you use to thicken the sauce?').waitFor();
        await dialog.locator('summary').filter({hasText:'Follow-up questions'}).click();
        await copyQuestion('Copy all');
        await dialog.getByText('Copied to clipboard.').waitFor();
        assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),
            'What do you use to thicken the sauce?\n\nCould you also check for gluten?\n\nCould you share the label for any prepared mix?');
        await fit();
        await shot('desktop');
        await read.click();
        await checkSpeech('en-US',true);
        await chooseLanguage('es');
        await dialog.getByText('¿Qué usan para espesar la salsa?').waitFor();
        await silent();
        await dialog.getByText('¿Podrían comprobar también si contiene gluten?').waitFor();
        await page.setViewportSize({width:390,height:844});
        await page.evaluate(()=>window.aiPantryTheme.setPreference('light'));
        await dialog.evaluate(async node => {
            node.getBoundingClientRect();
            await Promise.allSettled(node.getAnimations({subtree:true}).map(a=>a.finished));
        });
        await fit();
        await shot('mobile');
        await page.evaluate(() => speechSynthesis.load(['en-US']));
        assert(!await autoShare.isChecked());
        await spanish.click();
        await consent.waitFor();
        await silent();
        await fit();
        assert.equal(await consent.locator('q').textContent(),'¿Qué usan para espesar la salsa?');
        await page.waitForFunction(() => {
            const consent = document.querySelector('.fq-online-confirm');
            const viewport = consent.closest('.fq-view').getBoundingClientRect();
            const box = consent.getBoundingClientRect();
            return box.top >= viewport.top && box.bottom <= viewport.bottom;
        });
        await capture('online-mobile',false);
        await approve.click();
        await checkSpeech('es-ES',false);
        await capture('spanish');
        await button(dialog,'Stop reading in Spanish').click();
        await setSharing(true);
        await silent();
        await capture('auto-share-mobile');
        await spanish.click();
        await checkSpeech('es-ES',false);
        assert(await consent.isHidden());
        await chooseLanguage('en');
        await silent();
        await read.click();
        await button(dialog,'Record answer').click();
        await silent();
        await button(dialog,'Back').click();
        await dialog.getByText('What do you use to thicken the sauce?').waitFor();
        await read.click();
        await button(dialog,'Close').click();
        await dialog.waitFor({state:'detached'});
        await silent();
        assert.equal(await snapshot(), original);
        await page.setViewportSize({width:1440,height:900});
        await button(page.locator('.recipe-preview-heading'),'Quick Edit').click();
        await row.locator('.quick-row-tools .food-review-icon + .fq-trigger').waitFor();
        await row.scrollIntoViewIfNeeded();
        await shot('controls');
        await row.locator('.food-review-icon').click();
        const editor = page.locator('dialog.quick-ingredient[open]');
        await editor.locator('[name=ingredient]').fill('Teriyaki sauce');
        await editor.locator('.fq-trigger').click();
        await dialog.locator('.fq-sub').getByText('Teriyaki sauce').waitFor();
        await button(dialog,'Close').click();
        assert.equal(await editor.locator('[name=ingredient]').inputValue(), 'Teriyaki sauce');
        await button(editor,'Cancel').click();
        assert.equal(await snapshot(), original);
        await row.locator('.fq-trigger').click();
        await button(dialog,'Record answer').click();
        await dialog.getByLabel('Original response').fill('Our crackers contain wheat flour.');
        await dialog.getByLabel('Heard from').selectOption('chef');
        await button(dialog,'Analyze answer with AI').click();
        const check = dialog.getByLabel('Accept this detail');
        await check.waitFor();
        assert(!await check.isChecked());
        await check.check();
        await dialog.getByLabel('I reviewed',{exact:false}).check();
        await shot('review');
        await button(dialog,'Save and recheck').click();
        await dialog.getByText(/Needs review → Confirmed conflict/).waitFor();
        await shot('updated');
        await button(dialog,'Close').click();
        await page.locator('.food-review-toggle[data-status=conflict]').waitFor();
        assert.equal(await snapshot(), original);
        if (!await bar.isVisible()) await page.locator('.food-review-toggle').click();
        await button(bar,'Generate questions for this recipe').click();
        assert(!await dialog.getByLabel('Include alternatives').isChecked());
        await dialog.getByLabel('Include alternatives').check();
        await dialog.getByText(/Recorded answers/).waitFor();
        await button(dialog,'Close').click();
        await page.reload();
        await page.locator('.food-review-toggle[data-status=conflict]').waitFor();
        await row.locator('.fq-trigger').click();
        await dialog.locator('summary').filter({hasText:'Recorded answers'}).click();
        await dialog.getByText('Our crackers contain wheat flour.').waitFor();
        await button(dialog,'Close').click();
        await button(page.locator('.recipe-preview-heading'),'Back to Editor').click();
        await page.locator('[data-recipe-edit-tab=ingredients]').click();
        await page.evaluate(() => setRecipeEditIngredientView('choices',{persist:false}));
        const full = page.locator('#recipeEditIngredientViewChoices');
        await full.locator('[data-choice-finding=conflict]').first().waitFor();
        await full.locator('.fq-trigger').first().click();
        await dialog.getByText(/Recorded answers/).waitFor();
        await button(dialog,'Close').click();
        console.log(JSON.stringify({errors,base}));
    } catch(error) {
        await shot('error');
        console.error(errors,page.url(),(await page.locator('body').innerText()).slice(-800));
        throw error;
    } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
