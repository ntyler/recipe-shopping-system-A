// Both entry points use the same camera and photo reader. Only an explicit save changes inventory.
window.pantryLabel = (() => {
    const cameraNotice = 'The camera stays open between products and sends photos to AI automatically. Each read uses your allowance.';
    const photoTools = hintId => `<div class="pp-photo-tools">
                <button type="button" data-camera>Scan with camera</button>
                <button type="button" data-upload>Upload photo</button>
            </div>
            <p id="${hintId}">Photograph the barcode, ingredients or date on one package.</p>
            <div class="pp-date-prompt" hidden>
                <div aria-live="polite" aria-atomic="true">
                    <strong>Scan the expiration date?</strong>
                    <div class="pp-date-hint"></div>
                </div>
                <div class="pp-date-actions">
                    <button type="button" data-scan-stamp>Scan date</button>
                    <button type="button" data-enter-date>Enter manually</button>
                    <button type="button" data-skip-date>Skip</button>
                </div>
            </div>
            <div class="pp-analysis" hidden>
                <div class="pp-photos"></div>
                <small>Reading photos sends them to the AI provider and uses your allowance. Photos are cached privately for up to 7 days.</small>
                <button type="button" data-read>Read photos with AI</button>
            </div>
            <div class="pp-scan-note" aria-live="polite"></div>`;
    const dateType = `<label>Date type<select name="expiration_date_type">
                        <option value="use_by">Use by</option><option value="best_by">Best by</option>
                        <option value="expires">Expires</option>
                    </select></label>`;
    const labelFields = hintId => `<div class="pp-code-row">
                <label>Barcode<input type="text" inputmode="numeric" name="barcode" maxlength="18" pattern="[0-9]{6,18}"
                    placeholder="6–18 digits" aria-describedby="${hintId}"></label>
            </div>
            <label>Ingredients and label claims<textarea name="label" rows="3" maxlength="12000"
                placeholder="Type or paste the text from the package"></textarea></label>`;
    const readingPanel = `<div class="pp-reading" aria-live="polite" hidden>Reading photos…</div>`;
    const markup = `
        <div class="fl-page">
            ${photoTools("ppBarcodeHint")}
            <div class="pp-intake" hidden>
                <label>Item name<input name="product_name" type="text" maxlength="240" autocomplete="off"
                    placeholder="Name on the package"></label>
                <div class="pp-stamp">
                    ${dateType}
                    <label>Printed date (optional)<input type="date" name="expiration_date" max="9999-12-31"></label>
                </div>
                <div class="pp-date-tools">
                    <button type="button" data-date>Scan date</button>
                    <small>Check the stamp on this package. Leave blank to skip.</small>
                </div>
            </div>
            ${labelFields("ppBarcodeHint")}
            <div role="status"></div>
        </div>
        ${readingPanel}`;

    async function savePantryItem(payload) {
        const response = await fetch('/pantry/items/add',{method:'POST',body:payload,
            headers:{'X-Pantry-Workspace':'1','X-Requested-With':'fetch'}});
        const saved = await response.json().catch(() => null);
        if (!response.ok || !saved?.ok) throw Error(saved?.error || saved?.message ||
            'Couldn’t confirm the save. Check your pantry before retrying.');
        window.dispatchEvent(new Event('pantry-updated'));
        if (window.pantryWorkspace?.active()) window.pantryWorkspace.refresh();
    }

    const stampLabels = {use_by:'Use by',best_by:'Best by',expires:'Expires'};
    const longDate = date => new Date(date+'T00:00:00Z').toLocaleDateString('en-US',{dateStyle:'long',timeZone:'UTC'});
    const formatStamp = ({kind,date}) => stampLabels[kind]+' '+longDate(date);
    // English speech recognition can return digits or spell out the numbers.
    const months = new Map([['sept',9]]);
    'january february march april may june july august september october november december'.split(' ')
        .forEach((name,i)=>months.set(name,i+1).set(name.slice(0,3),i+1));
    const units = ('zero one two three four five six seven eight nine ten eleven twelve '+
        'thirteen fourteen fifteen sixteen seventeen eighteen nineteen').split(' ');
    const ordinals = ('first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth '+
        'thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth').split(' ');
    const tens = 'twenty thirty forty fifty sixty seventy eighty ninety'.split(' ');
    function spokenNumber(words,day=false) {
        if (/^\d{1,2}$/.test(words)) return Number(words);
        if (day) {
            if (words==='thirtieth') return 30;
            if (ordinals.includes(words)) return ordinals.indexOf(words)+1;
        }
        if (units.includes(words)) return units.indexOf(words);
        const [ten,one,extra] = words.split(' ');
        if (extra || !tens.includes(ten)) return NaN;
        const base = (tens.indexOf(ten)+2)*10;
        if (!one) return base;
        const digit = day && ordinals.includes(one) ? ordinals.indexOf(one)+1 : units.indexOf(one);
        return digit>0 && digit<10 ? base+digit : NaN;
    }
    function spokenAddition(command) {
        const match = /^(?:please )?add(?: (.+))? to (?:my |the )?(shopping list|pantry)$/.exec(command);
        if (!match) return;
        const [,what,destination] = match;
        if (!what) return {destination};
        if (what==='it' || what==='this') return {destination,quantity:1};
        if (destination!=='pantry') return;
        const count = what.replace(/ of (?:these|those|them)$/,'').replace(/-/g,' ');
        return {destination,quantity:spokenNumber(count)};
    }
    // Consume the year from the right, leaving the month and day intact.
    // Accept "twenty twenty-eight" and "two thousand and twenty-eight",
    // but don't turn a two-digit "twenty-eight" into 2008.
    function takeYear(words) {
        const last = words.pop();
        if (/^\d{4}$/.test(last)) return Number(last);
        let suffix = spokenNumber(last);
        if (suffix>0 && suffix<10 && tens.includes(words.at(-1)))
            suffix = spokenNumber(words.pop()+' '+last);
        const prefix = words.pop();
        if ((prefix==='twenty' || prefix==='20') && suffix>=10) return 2000+suffix;
        if ((prefix==='and' ? words.pop() : prefix)==='thousand' && words.pop()==='two') return 2000+suffix;
        return NaN;
    }
    const weekdays = 'sunday monday tuesday wednesday thursday friday saturday'.split(' ');
    function relativeDays(value,today) {
        if (value==='today') return 0;
        if (value==='tomorrow') return 1;
        if (value==='day after tomorrow') return 2;
        if (value==='next week') return 7;
        const weekday = /^(?:(next|this|coming) )?([a-z]+)\.?$/.exec(value);
        if (weekday) {
            const target = weekdays.findIndex(day=>weekday[2]===day || weekday[2]===day.slice(0,3));
            if (target>=0) {
                const days = (target-today.getDay()+7)%7;
                // "Next Friday" is strictly in the future, including on Fridays.
                return days || (weekday[1]==='next' ? 7 : 0);
            }
        }
        const span = /^(?:in (.+)|(.+) from (?:now|today))$/.exec(value);
        if (!span) return;
        const duration = /^(\d{1,3}|[a-z]+(?:[ -][a-z]+)?) (days?|weeks?)$/.exec(span[1] || span[2]);
        if (!duration) return NaN;
        const amount = duration[1].replace('-',' ');
        const count = amount==='a' ? 1 : /^\d+$/.test(amount) ? Number(amount) : spokenNumber(amount);
        return count>0 ? count*(duration[2].startsWith('week') ? 7 : 1) : NaN;
    }
    function spokenStamp(command,today=new Date(),defaultKind='expires') {
        const text = command.replace(/’/g,"'").replace(/,/g,' ').replace(/\s+/g,' ').trim()
            .replace(/^no /,'').replace(/^(?:it is|it's|the) /,'');
        const prefix = text.match(/^(?:(?:it|this) )?(expires?|expiration(?: date)?|use by|best (?:before|by|if used by))(?: is| on)?\b/);
        const kind = !prefix ? defaultKind : prefix[1].startsWith('best') ? 'best_by' : prefix[1]==='use by' ? 'use_by' : 'expires';
        const phrase = text.slice(prefix?.[0].length || 0).trim().replace(/^the /,'');
        const offset = relativeDays(phrase,today);
        if (Number.isInteger(offset))
            return calendarStamp(kind,today.getFullYear(),today.getMonth()+1,today.getDate(),offset);
        if (Number.isNaN(offset)) return {message:'Say a whole number of days or weeks, like “in two weeks”.'};
        const value = phrase.replace(/[.-]/g,' ').replace(/\s+/g,' ').trim().replace(/(\d)(?:st|nd|rd|th)\b/g,'$1');
        const invalid = {message:'Please say a valid month name and day. You can include the full year.'};
        let day, month, year;
        const numeric = value.match(/^(\d{1,4})[ /](\d{1,2})(?:[ /](\d{1,4}))?$/);
        if (numeric) {
            const [a,b,c] = numeric.slice(1).map(Number);
            if (a>=1000) [year,month,day] = [a,b,c];
            else if (a>12) [day,month,year] = [a,b,c];
            else if (b>12 || a===b) [month,day,year] = [a,b,c];
            else return invalid;
        } else {
            let words = value.split(' ');
            if (!prefix && !/^\d/.test(value) && !words.some(word=>months.has(word))) return;
            year = takeYear(words);
            if (Number.isNaN(year)) words = value.split(' ');
            month = months.has(words[0]) ? months.get(words.shift()) : months.get(words.pop());
            if (!month) return invalid;
            day = spokenNumber(words.join(' ').replace(/^the | of$/g,''),true);
        }
        if (!Number.isInteger(year)) {
            // Compare local calendar days, not timestamps. Today stays in this
            // year even late at night when the UTC date may already differ.
            const thisMonth = today.getMonth()+1;
            const passed = month<thisMonth || (month===thisMonth && day<today.getDate());
            year = today.getFullYear() + (passed ? 1 : 0);
        }
        return calendarStamp(kind,year,month,day) || invalid;
    }
    function calendarStamp(kind,year,month,day,offset=0) {
        // Reject calendar rollovers (including a non-leap February 29).
        const check = new Date(Date.UTC(year,month-1,day));
        if (!(year>=1000 && year<=9999) || check.getUTCMonth()!==month-1 || check.getUTCDate()!==day) return;
        // Advance the device's local calendar date, independent of DST and time of day.
        check.setUTCDate(check.getUTCDate()+offset);
        const stamp = {kind,date:check.toISOString().slice(0,10)};
        return {...stamp,label:formatStamp(stamp)};
    }
    const repeatSplit = 'Say the count and date for each group, like “two expire next Friday and one expires in two weeks”.';
    function spokenGroups(command,expected) {
        // Only split before another counted date. Preserve commas in dates
        // and the "and" in years such as "two thousand and thirty".
        const clauses = command.replace(/^no,? /,'').split(/(?:,? and |, )(?=[\w-]+(?: [a-z]+)? (?:expires?|best|use by)\b)/);
        if (clauses.length<2) return;
        // All groups use the same local day, even across midnight.
        const today = new Date(), groups = [];
        for (const clause of clauses) {
            const match = /^([\w-]+(?: [a-z]+)?) ((?:expires?|use by|best (?:by|before|if used by))\b.*)$/.exec(clause);
            const count = match && spokenNumber(match[1].replace(/-/g,' '));
            const stamp = match && spokenStamp(match[2],today);
            if (!(count>0) || !stamp?.date) return {split:true,message:repeatSplit};
            groups.push({quantity:count,kind:stamp.kind,date:stamp.date});
        }
        return groupReview(groups,expected);
    }
    function describeGroups(groups) {
        return groups.map(b=>{
            const type = b.kind==='expires' ? (b.quantity===1 ? 'expires on' : 'expire on') : stampLabels[b.kind].toLowerCase();
            return b.quantity+' '+type+' '+longDate(b.date);
        }).join('. ');
    }
    function groupReview(groups,expected) {
        const quantity = groups.reduce((sum,g)=>sum+g.quantity,0);
        if (quantity>99) return {split:true,message:'Please add up to 99 packages at a time.'};
        const reviewLabel = describeGroups(groups);
        // Keep a mismatched split editable, but don't offer it for saving.
        if (expected && quantity!==expected)
            return {split:true,groups,expected,message:'I counted '+quantity+' packages instead of '+expected+
                '. '+reviewLabel+'. Which count should I change?'};
        // Keep the spoken order for corrections, even if two groups happen
        // to have the same date. Combine matching entries only for storage.
        const batches = [];
        for (const group of groups) {
            const same = batches.find(b=>b.date===group.date && b.kind===group.kind);
            if (same) same.quantity += group.quantity;
            else batches.push({...group});
        }
        return {split:true,groups,batches,quantity,reviewLabel,label:describeGroups(batches)};
    }
    function correctSpokenGroup(command,pending) {
        const change = /^(?:no,? |please )?(?:change|correct|update|replace) (?:the )?(.+?) (?:to|with) (.+)$/.exec(command);
        if (!change) return;
        if (!pending) return {message:'Tell me the dates first, then you can change one.'};
        const groups = pending.groups || [pending];
        const target = change[1].replace(/^(?:date|group|batch|quantity|count) /,'').replace(/^number /,'')
            .replace(/^(\d+)(?:st|nd|rd|th)\b/,'$1').replace(/-/g,' ');
        const position = target.replace(/ (?:one|1|(?:expiration )?date|group|batch|quantity|count)$/,'');
        const number = spokenNumber(target,true) || spokenNumber(position,true);
        const index = position==='last' ? groups.length-1 : number-1;
        const selected = groups[index];
        if (!selected) return {keepDates:true,message:groups.length===1 ?
            'There’s only one date.' : 'Choose a date from 1 to '+groups.length+'.'};
        // Validate both parts of "three packages that expire next Friday"
        // before replacing anything in the pending review.
        const packages = /^(.+?) (?:packages?|packs?|items?|units?)(?:,? (?:that |which )?(.+))?$/.exec(change[2]);
        const amount = packages?.[1] ?? change[2];
        const count = spokenNumber(amount.replace(/-/g,' '));
        const hasCount = !!packages || Number.isInteger(count) || /\b(?:quantity|count)\b/.test(change[1]);
        const replacement = {...selected};
        if (hasCount) {
            if (!Number.isInteger(count) || count<1 || count>99)
                return {keepDates:true,message:'Say a whole number from 1 to 99. Nothing changed.'};
            replacement.quantity = count;
        }
        const dateText = hasCount ? packages?.[2] : change[2];
        if (dateText) {
            const stamp = spokenStamp(dateText,new Date(),selected.kind);
            if (!stamp?.date) return {keepDates:true,message:'I couldn’t read the new date. Nothing changed.'};
            replacement.date = stamp.date;
            replacement.kind = stamp.kind;
        }
        if (!pending.groups) return {...replacement,label:formatStamp(replacement)};
        const revised = groups.slice();
        revised[index] = replacement;
        const review = groupReview(revised,pending.expected);
        return review.groups ? review : {keepDates:true,message:review.message+' Nothing changed.'};
    }
    function spokenDates(command,quantity,pending) {
        if (command==='different dates' || command==='split dates') return {split:true,message:repeatSplit};
        return correctSpokenGroup(command,pending) || spokenGroups(command,quantity) || spokenStamp(command);
    }
    function stampFrom(result) {
        // Only the server's unambiguous calendar date is suitable for storage.
        // The verbatim printed_date may be partial or have two interpretations.
        const {expiration_date:date,expiration_date_type:kind} = result;
        return date && stampLabels[kind] ? {date,kind,label:formatStamp({date,kind})} : null;
    }
    async function readStamp(product,file,signal,progress) {
        const scanner = window.foodLabelScanner;
        const error = scanner.photoError([file],[]);
        if (error) throw Error(error);
        const job = await scanner.uploadPhotos({action:'pantry_label',viewer:product.viewer,
            consent:true,photos:[{rotation:0}]},[{file}],signal);
        const {result} = await window.foodQuestions.waitForResult(job,{
            signal,box:progress.closest('dialog'),cancelHost:progress,
            show:message=>{ if (!signal.aborted) progress.textContent=message; }
        });
        const hasCodes = result.barcode && product.barcode;
        const mismatch = hasCodes ? !scanner.sameBarcode(result.barcode,product.barcode) :
            result.name && result.name.trim().toLowerCase()!==product.name.toLowerCase();
        if (result.quality==='mixed' || mismatch)
            return {message:'That may be a different product. Use the same package.'};
        return stampFrom(result) || {message:'The date isn’t clear.'};
    }

    function listenForCommands(option,voice,{camera,signal,currentProduct,nextProduct,stopCamera,requestDate,dateCommand}) {
        const Speech = window.SpeechRecognition || window.webkitSpeechRecognition;
        if (!option?.checked || !Speech) return;
        const panel = document.createElement('div');
        panel.className = 'pp-mic';
        panel.innerHTML = `<button type="button" aria-label="Voice commands" aria-describedby="ppCommands">
            <svg aria-hidden="true" viewBox="0 0 24 24"><rect x="9" y="2" width="6" height="13" rx="3"/>
            <path d="M5 10v2a7 7 0 0 0 14 0v-2M12 19v3"/></svg><span></span></button>
            <small id="ppCommands"></small>`;
        camera.prepend(panel);
        const toggle = panel.querySelector('button'), state = panel.querySelector('span');
        const note = panel.querySelector('small');
        const help = 'Say “repeat that”, “next product” or “stop scanning”.';
        const saveHelp = 'Say “add to my shopping list”, “add to my pantry” or “add three of these to my pantry”.';
        let listener, restart, quickEnds = 0;
        function status(text,message=help) {
            toggle.setAttribute('aria-pressed',String(option.checked));
            state.textContent = text;
            note.textContent = message;
        }
        function disconnect() {
            clearTimeout(restart);
            const old = listener;
            listener = null;
            try { old?.abort(); } catch { /* Already stopped. */ }
        }
        function setEnabled(value) {
            option.checked = value;
            option.dispatchEvent(new Event('change'));
        }
        function unavailable(reason) {
            disconnect();
            setEnabled(false);
            status('Mic off',reason==='not-allowed' || reason==='service-not-allowed' ?
                'Allow microphone access in your browser, then tap Mic off to retry.' :
                'Voice commands unavailable. Tap Mic off to retry.');
        }
        async function addProduct({destination,quantity:requested,initial},heardFor) {
            // Without an explicit count a split can supply the total itself.
            let quantity = requested ?? 1;
            const product = currentProduct();
            if (!product || (heardFor!==undefined && product!==heardFor)) {
                voice.guide('Wait for the product result, then ask me to add it.');
                return;
            }
            const results = camera.parentElement.querySelector('[role=status]');
            function report(message) {
                if (signal.aborted || product!==currentProduct()) return;
                let receipt = results.querySelector('.pp-scan-receipt');
                if (!receipt) {
                    receipt = document.createElement('small');
                    receipt.className = 'pp-scan-receipt';
                    results.append(receipt);
                }
                receipt.textContent = message;
                voice.feedback(message);
            }
            if (!product.name || /^\d+$/.test(product.name))
                return report('No product name found. Scan again starting with the front of the package.');
            if (product.saved.has(destination))
                return report(product.name+' was already added to your '+destination+' for this scan.');
            if (product.pending.has(destination)) return;
            if (initial && !initial.quantity) return report(initial.message);
            if (!Number.isInteger(quantity) || quantity<1 || quantity>99)
                return report('Please say a whole number from 1 to 99, like “add three of these to my pantry”.');
            results.querySelector('.pp-scan-receipt')?.remove();
            product.pending.add(destination);
            try {
                let dates = initial || product.stamp;
                if (destination==='pantry') {
                    if (!dates || quantity>1) {
                        const help = quantity>1 ?
                            'Try “two expire next Friday and one expires in two weeks”. Say “cancel add” to cancel.' :
                            'Include “use by” or “best by” if printed. Say “capture date” for a photo or “cancel add” to cancel.';
                        function dateFeedback(message,canCorrect) {
                            stampHelp.textContent = canCorrect ?
                                'Try “change the first one to three packages that expire next Friday”. Say “cancel add” to cancel.' : help;
                            voice.feedback(message);
                        }
                        dates = await requestDate((file,requestSignal,progress)=>
                            readStamp(product,file,requestSignal,progress),dateFeedback,requested,dates);
                        if (!dates || signal.aborted || product!==currentProduct()) return;
                        quantity = dates.quantity ?? quantity;
                    }
                    const payload = new FormData();
                    for (const [key,value] of Object.entries({
                        from_label:'1',analyzed:'1',viewer:product.viewer,quantity,
                        product_name:product.name,ingredient_name:product.ingredient,
                        barcode:product.barcode,ingredients:product.ingredients
                    })) payload.set(key,value);
                    if (dates.batches?.length>1) {
                        payload.set('date_batches',JSON.stringify(dates.batches.map(b=>({
                            quantity:b.quantity,expiration_date:b.date,expiration_date_type:b.kind
                        }))));
                    } else if (!dates.skipped) {
                        const stamp = dates.batches?.[0] || dates;
                        payload.set('expiration_date',stamp.date);
                        payload.set('expiration_date_type',stamp.kind);
                    }
                    await savePantryItem(payload);
                } else {
                    await window.shoppingWorkspace.addScannedProduct(product.name,product.barcode);
                }
                product.saved.add(destination);
                const item = quantity>1 ? quantity+' packages of '+product.name : product.name;
                let message = 'Added '+item+' to your '+destination+'.';
                if (destination==='pantry') message += dates.skipped ? ' No date saved.' : ' '+dates.label+'.';
                report(message);
            } catch {
                report('Couldn’t confirm the save. Check your '+destination+' before trying again.');
            } finally {
                product.pending.delete(destination);
            }
        }
        function listen() {
            if (signal.aborted || document.hidden || !option.checked || voice.speaking || listener) return;
            try {
                const current = listener = new Speech();
                const started = performance.now();
                current.lang = 'en-US';
                current.continuous = true;
                current.interimResults = false;
                current.onstart = () => { if (listener===current) status('Listening'); };
                // Don't let delayed recognition save the following product.
                let heardFor;
                current.onspeechstart = () => { heardFor=currentProduct() || null; };
                current.onresult = event => {
                    if (listener!==current || signal.aborted || document.hidden || voice.speaking) return;
                    const result = event.results[event.results.length-1];
                    if (!result?.isFinal) return;
                    const command = result[0].transcript.trim().toLowerCase().replace(/[.!?,]+$/,'').replace(/\s+/g,' ');
                    if ((heardFor===undefined || heardFor===currentProduct()) && dateCommand(command,spokenDates)) return;
                    const add = spokenAddition(command);
                    const groups = !add && currentProduct() && spokenGroups(command);
                    if (add) addProduct(add,heardFor);
                    else if (groups) addProduct({destination:'pantry',quantity:groups.quantity,initial:groups},heardFor);
                    else if (command==='repeat that') voice.repeat();
                    else if (command==='next product') {
                        nextProduct();
                        voice.speak('Show the next label.');
                    }
                    else if (command==='stop scanning') {
                        stopCamera();
                        voice.speak('Scanning stopped.');
                    }
                };
                current.onerror = event => {
                    if (listener===current && event.error!=='no-speech') unavailable(event.error);
                };
                current.onend = () => {
                    if (listener!==current) return;
                    listener = null;
                    // Resume after normal silence, but don't loop on a broken mic.
                    quickEnds = performance.now()-started<1000 ? quickEnds+1 : 0;
                    if (quickEnds>=3) return unavailable();
                    status('Starting…');
                    restart = setTimeout(listen,450);
                };
                status('Starting…');
                current.start();
            } catch { unavailable(); }
        }
        function playbackChanged() {
            if (signal.aborted || !option.checked) return;
            // Stop accepting audio before synthesis starts. A fresh recognizer
            // after the echo dies away also isolates delayed results.
            disconnect();
            status('Mic paused');
            if (!voice.speaking) restart = setTimeout(listen,350);
        }
        toggle.onclick = () => {
            disconnect();
            quickEnds = 0;
            setEnabled(!option.checked);
            if (!option.checked) status('Mic off','Tap to enable voice commands for scans on this device.');
            else if (voice.speaking) playbackChanged();
            else listen();
        };
        signal.addEventListener('abort',disconnect,{once:true});
        voice.playback.addEventListener('change',playbackChanged,{signal});
        const instructions = document.createElement('small');
        instructions.className = 'pp-save-commands';
        instructions.textContent = saveHelp;
        panel.after(instructions);
        const stampHelp = document.createElement('small');
        stampHelp.className = 'pp-stamp-commands';
        instructions.after(stampHelp);
        if (voice.speaking) playbackChanged();
        else listen();
    }

    // Share camera, AI upload and correction handling. Each caller owns its form and save action.
    function connectPhotos({dialog,form,root,viewport,viewer,show,changed,clearResults,checkRules,commands,barcodeCard=false}) {
        const scanner = window.foodLabelScanner;
        const controller = new AbortController(), {signal} = controller;
        const fields = form.elements, find = selector => form.querySelector(selector);
        const footer = find('footer'), note = find('.pp-scan-note');
        const code = fields.barcode, label = fields.label, name = fields.product_name;
        const day = fields.expiration_date, kind = fields.expiration_date_type;
        const photos = [], reading = find('.pp-reading');
        const prompt = find('.pp-date-prompt'), dateButton = find('[data-date]');
        const intake = find('.pp-intake');
        let scannedBarcode = '', skippedBarcode = '';
        let analyzed = false, partial = false, reviewedPhotos = false, lastReading = '';
        const voice = checkRules && window.foodQuestions.scanReader(find('.pp-voice'),find('#ppVoiceNote'),viewer,signal);
        const camera = scanner.createCapture({root,viewport,show,addFiles,autoPhotos:checkRules ? photos : null,
            speakHint:voice?.guide,
            onLive:session => listenForCommands(commands,voice,session),
            resetProduct,
            onCamera:cameraSignal => {
                // Start playback inside the opening tap for browsers that require user activation.
                if (!voice) return;
                cameraSignal.addEventListener('abort',voice.clear,{once:true});
                voice.speak('Show the ingredients and warnings.');
            },
            autoRead:checkRules ? live => readAndCheck(true,live) : null});
        // A local barcode may be available before the user asks to read the photos.
        // The rule checker only needs a date once the user chooses Add to pantry.
        function updateDatePrompt() {
            const awaitingRead = photos.length > 1 || (analyzed && photos.length > 0);
            const visible = !intake?.hidden && !awaitingRead && !day.value &&
                scannedBarcode === code.value && scannedBarcode !== skippedBarcode && !!scannedBarcode;
            prompt.hidden = !visible;
            dateButton.hidden = visible;
            if (visible) {
                find('.pp-date-hint').textContent = 'Barcode ' + scannedBarcode + ' scanned. ' +
                    (photos.length ? 'If the date is on another side, add a close-up before reading the photos.'
                        : 'Take a close-up of the printed date on this package.');
            }
        }
        function dismissDatePrompt() {
            skippedBarcode = code.value;
            updateDatePrompt();
        }
        find('[data-skip-date]').onclick = dismissDatePrompt;
        find('[data-enter-date]').onclick = () => {
            dismissDatePrompt();
            day.scrollIntoView({block:'center'});
            day.focus({preventScroll:true});
            try { day.showPicker?.(); } catch { /* The focused field also accepts manual entry. */ }
        };
        code.addEventListener('input',() => {
            scannedBarcode = '';
            updateDatePrompt();
        });
        day.oninput = kind.onchange = () => {
            if (day.value) scannedBarcode = '';
            updateDatePrompt();
            note.textContent = partial ? 'Partial ingredient list. Verify it against the package.' : '';
            show('');
        };
        function dispose() {
            controller.abort();
            camera.stopCamera();
            photos.forEach(photo => URL.revokeObjectURL(photo.url));
            photos.length = 0;
        }
        dialog.addEventListener('close',dispose,{once:true,signal});
        dialog.addEventListener('cancel',event => {
            if (camera.active) {
                event.preventDefault();
                event.stopImmediatePropagation();
                camera.stopCamera();
            }
        },{signal,capture:true});
        const capture = find('[data-camera]');
        if (barcodeCard) {
            capture.classList.add('pp-scan-card');
            capture.setAttribute('aria-describedby','ppBarcodeHint');
            capture.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M12 5v14"/></svg>Scan Barcode`;
        } else scanner.cameraButton(capture);
        capture.onclick = () => camera.startCamera();
        find('[data-upload]').onclick = () => camera.picker();
        scanner.cameraButton(dateButton).onclick = () => camera.startCamera();
        scanner.cameraButton(find('[data-scan-stamp]')).onclick = () => camera.startCamera();
        const read = find('[data-read]');
        read.onclick = () => readAndCheck(false);
        function resetProduct() {
            for (const photo of photos.splice(0)) URL.revokeObjectURL(photo.url);
            code.value = name.value = label.value = note.textContent = '';
            scannedBarcode = skippedBarcode = lastReading = '';
            analyzed = partial = reviewedPhotos = false;
            clearResults();
            drawPhotos();
            updateDatePrompt();
            viewport.scrollTop = 0;
        }
        async function readAndCheck(automatic,live) {
            const result = await readPhotos(automatic,live);
            if (!result || signal.aborted || !dialog.open) return;
            const checked = await checkRules(live?.signal);
            if (!live || live.signal.aborted) return;
            if (!checked) {
                camera.stopCamera();
                voice?.speak('Couldn’t check your rules. Check the screen.');
                return;
            }
            // Keep the stamp attached to the same completed label as the rules.
            const productName = name.value.trim();
            return {name:productName,ingredient:checked.ingredient_name || productName,viewer,stamp:stampFrom(result),
                barcode:code.value,ingredients:label.value, pending:new Set(),saved:new Set()};
        }
        if (checkRules) {
            read.textContent = 'Read photos & check rules';
            read.className = 'pp-primary';
            read.hidden = true;
            footer.append(read);
        }

        function drawPhotos() {
            find('.pp-analysis').hidden = !photos.length;
            if (checkRules) {
                const submit = find('[type=submit]');
                const pending = Boolean(photos.length) && !reviewedPhotos;
                submit.hidden = submit.disabled = pending;
                read.hidden = !pending;
                find('.pp-code-row').hidden = label.closest('label').hidden = pending;
                find('[data-camera]').disabled = find('[data-upload]').disabled = photos.length >= scanner.maxPhotos;
                find('#ppBarcodeHint').textContent = photos.length ?
                    'Tap a photo to zoom. Check that all ingredients and allergen warnings are visible.' :
                    cameraNotice;
            }
            const strip = find('.pp-photos');
            strip.replaceChildren();
            for (const photo of photos) {
                const remove = document.createElement('button'), image = document.createElement('img');
                image.src = photo.url;
                image.alt = '';
                remove.type = 'button';
                const number = strip.childElementCount+1;
                remove.setAttribute('aria-label','Remove photo ' + number);
                if (checkRules) {
                    const pair = document.createElement('div'), preview = document.createElement('button');
                    pair.className = 'pp-view';
                    preview.type = 'button';
                    preview.setAttribute('aria-label','Enlarge photo '+number);
                    preview.append(image);
                    preview.onclick = () => window.openRecipeImageLightbox(image,{trigger:preview,title:'Label photo '+number});
                    remove.textContent = '×';
                    pair.append(preview,remove);
                    strip.append(pair);
                } else {
                    remove.append(image,'×');
                    strip.append(remove);
                }
                remove.onclick = () => {
                    photos.splice(photos.indexOf(photo),1);
                    URL.revokeObjectURL(photo.url);
                    show('');
                    if (checkRules) {
                        reviewedPhotos = false;
                        clearResults();
                    }
                    if (!photos.length) note.textContent = '';
                    updateDatePrompt();
                    drawPhotos();
                };
            }
        }
        async function addFiles(files) {
            if (signal.aborted || !files.length) return;
            const problem = scanner.photoError(files,photos);
            if (problem) return show(problem);
            show('');
            const incoming = Array.from(files,file => ({file,url:URL.createObjectURL(file)}));
            photos.push(...incoming);
            reviewedPhotos = false;
            updateDatePrompt();
            drawPhotos();
            viewport.scrollTop = 0;
            if (checkRules) {
                clearResults();
                note.textContent = '';
            } else note.textContent = 'Read the photos to fill in the label and any visible date.';
            if (!window.BarcodeDetector || code.value) return;
            for (const photo of incoming) {
                let bitmap;
                try {
                    bitmap = await createImageBitmap(photo.file);
                    const matches = await new BarcodeDetector().detect(bitmap);
                    const match = matches.find(m => /^[0-9]{6,18}$/.test(m.rawValue));
                    if (!match || !photos.includes(photo) || code.value || signal.aborted || !reading.hidden) continue;
                    code.value = match.rawValue;
                    if (!day.value) scannedBarcode = code.value;
                    updateDatePrompt();
                    clearResults();
                    changed();
                    if (!checkRules && prompt.hidden) note.textContent = 'Barcode found. Read the photos for ingredients and dates.';
                    return;
                } catch {
                    // Unsupported image formats and browsers still have the photo reader.
                } finally { bitmap?.close(); }
            }
        }

        async function readPhotos(automatic,live) {
            const requestSignal = live?.signal || signal;
            if (!photos.length || !reading.hidden || requestSignal.aborted || !dialog.open) return;
            show('');
            if (!live) {
                reading.hidden = false;
                find('.fl-page').hidden = footer.hidden = true;
            }
            try {
                const job = await scanner.uploadPhotos({action:'pantry_label',viewer,consent:true,
                    photos:photos.map(() => ({rotation:0}))},photos,requestSignal);
                const {result} = await window.foodQuestions.waitForResult(job,
                    {signal:requestSignal,box:dialog,show,cancelHost:live?.progress || reading});
                if (requestSignal.aborted || !dialog.open) return;
                if (result.quality === 'mixed' || (result.barcode && code.value && !scanner.sameBarcode(result.barcode,code.value)))
                    throw Error('The photos may show different products. Check the barcode and use one package.');
                // A pause is a chance to read, never evidence of a complete
                // panel. Only a new capture schedules another automatic read.
                if (automatic && (result.quality !== 'complete' || !result.ingredients?.trim())) {
                    const message = result.quality === 'unreadable' || !result.ingredients?.trim()
                        ? 'Show the ingredient list closer and reduce glare.'
                        : 'Partial label. Show the rest of the ingredients and warnings.';
                    if (live && photos.length < scanner.maxPhotos) {
                        live.instructions.textContent = message;
                        live.progress.textContent = 'Waiting for a new view…';
                        voice?.speak(message);
                        return;
                    }
                    throw Error(message + (photos.length >= scanner.maxPhotos ?
                        ' Remove a photo to make room for a new view.' : ' Take another photo to continue.'));
                }
                if (result.quality === 'unreadable') throw Error('Couldn’t read this photo. Try a closer photo or enter the details.');
                if (checkRules && !result.ingredients)
                    throw Error('No ingredients found. Add a clear photo of the ingredients and allergen warnings.');
                if (result.barcode && !code.value) {
                    code.value = result.barcode;
                    clearResults();
                }
                if (result.name && !name.value) name.value = result.name;
                if (result.ingredients && (!label.value || label.value === result.ingredients || (checkRules && label.value === lastReading) ||
                        confirm('Replace the current ingredients with the new label text?'))) {
                    label.value = result.ingredients;
                    lastReading = result.ingredients;
                    partial = result.quality !== 'complete';
                    clearResults();
                } else if (checkRules) {
                    if (live) camera.stopCamera();
                    return;
                }
                if (!checkRules && result.expiration_date && (!day.value || day.value === result.expiration_date ||
                        confirm('Replace the current date with ' + result.expiration_date + '?'))) {
                    day.value = result.expiration_date;
                    kind.value = result.expiration_date_type;
                }
                if (day.value) scannedBarcode = '';
                else if (result.barcode) scannedBarcode = result.barcode;
                analyzed = true;
                changed();
                // An incomplete wraparound panel may need one more overlapping view.
                reviewedPhotos = Boolean(checkRules && partial);
                if (!reviewedPhotos) for (const photo of photos.splice(0)) URL.revokeObjectURL(photo.url);
                drawPhotos();
                updateDatePrompt();
                if (checkRules) {
                    note.textContent = partial ? (photos.length >= scanner.maxPhotos ?
                        'Partial label. Remove a photo and take a closer view of the missing text.' :
                        'Partial label. Add a closer view of the missing text and read the photos again.') :
                        'Compare the text with the package. If needed, edit it and recheck your rules.';
                    return result;
                }
                const message = [];
                if (day.value && result.expiration_date === day.value) {
                    message.push(kind.selectedOptions[0].text + ' ' + day.value + '.');
                } else if (day.value) message.push('Kept the date already entered.');
                else if (result.printed_date) message.push('Check “' + result.printed_date + '” and enter the date manually.');
                else if (!scannedBarcode) message.push('No clear date found. Try a close-up of the stamp.');
                if (partial) message.push('Partial ingredient list. Verify it against the package.');
                else if (prompt.hidden) message.push('Review the details before saving.');
                note.textContent = message.join(' ');
            } catch (error) {
                if (requestSignal.aborted || !dialog.open) return;
                if (live) camera.stopCamera();
                show(error.message);
                if (live) voice?.speak('Label check stopped. Check the screen.');
            } finally {
                if (!signal.aborted && !live) {
                    reading.hidden = true;
                    find('.fl-page').hidden = footer.hidden = false;
                    viewport.scrollTop = 0;
                }
            }
        }
        function prepare(values,force=false) {
            if (camera.active || !reading.hidden) return false;
            if (photos.length && !confirm('These photos haven’t been read with AI. Continue with only the values shown?')) return false;
            // Untouched manual additions retain their original merge and shelf-life behavior.
            values.delete('label');
            if (force || analyzed || code.value || label.value.trim() || (day.value && kind.value !== 'use_by')) {
                values.set('from_label','1');
                values.set('viewer',viewer);
                values.set('analyzed',analyzed ? '1' : '0');
                values.set('ingredients',label.value.trim());
                values.set('barcode',code.value.trim());
            }
            return true;
        }
        return {camera,dispose,prepare,updateDatePrompt,voice,get partial() { return partial; }};
    }

    function attachEditor({dialog,form,viewer,changed}) {
        const fields = form.elements, viewport = form.querySelector('.pw-editor-fields');
        const more = viewport.querySelector('details');
        more.querySelector('summary').after(...['store_section','category','purchased_date','freeze_by_date','frozen_date']
            .map(key => fields[key].parentElement));
        viewport.insertAdjacentHTML('afterbegin',`<div class="pw-capture wide">${photoTools("pwBarcodeHint")}
            <div class="pw-scan-error" role="alert"></div></div>`);
        const date = fields.expiration_date.parentElement;
        fields.storage_location.parentElement.insertAdjacentHTML('beforebegin',`<div class="pw-stamp wide">${dateType}
            <button type="button" data-date>Scan date</button></div>`);
        date.firstChild.textContent = 'Printed date (optional)';
        fields.expiration_date.max = '9999-12-31';
        viewport.querySelector('.pw-stamp').append(date);
        more.insertAdjacentHTML('beforebegin',`<details class="wide pw-label-details">
            <summary>Product label</summary>${labelFields("pwBarcodeHint")}</details>`);
        const details = viewport.querySelector('.pw-label-details');
        details.querySelector('summary').after(fields.product_name.parentElement);
        form.insertAdjacentHTML('beforeend',readingPanel);
        const show = message => {
            form.querySelector('.pw-scan-error').textContent = message;
            if (message) viewport.scrollTop = 0;
        };
        return connectPhotos({dialog,form,root:form,viewport,viewer,show,
            clearResults:() => { details.open = true; },
            changed:() => {
                if (fields.product_name.value && !fields.ingredient_name.value.trim())
                    fields.ingredient_name.value = fields.product_name.value;
                if (fields.product_name.value || fields.barcode.value || fields.label.value) details.open = true;
                changed();
            },
        });
    }

    function mount({dialog,viewer,run,check,rulesOnly=false,commands}) {
        const form = dialog.querySelector('form'), fields = form.elements;
        const find = selector => form.querySelector(selector);
        const root = find('.pp-body'), footer = find('footer'), submit = find('[type=submit]');
        const results = find('[role=status]'), alert = find('[role=alert]');
        const code = fields.barcode, label = fields.label, name = fields.product_name;
        const day = fields.expiration_date, kind = fields.expiration_date_type;
        const show = message => { alert.textContent = message; };
        let adding = false, lookup;
        const add = document.createElement('button');
        add.type = 'button';
        add.textContent = 'Add to pantry';
        if (!rulesOnly) submit.before(add);
        add.onclick = () => run(async () => {
            if (code.value && !code.validity.valid) throw Error('Enter a barcode with 6–18 digits.');
            if (code.value && !lookup && !name.value) await checkLabel();
            mode(true);
        });
        const clearResults = () => {
            results.replaceChildren();
            if (rulesOnly) {
                // Capturing the first photo shouldn't cut off the opening cue
                // or a request for another view. Clear a previous verdict only.
                if (lookup) scan.voice?.clear();
                find('#ppTitle').lastChild.textContent = 'Check product label';
                submit.textContent = 'Check rules';
            }
            lookup = null;
            show('');
        };
        code.oninput = () => {
            if (rulesOnly || (lookup && name.value === lookup.name)) name.value = '';
            clearResults();
        };
        label.oninput = clearResults;
        function mode(value) {
            adding = value;
            find('.pp-intake').hidden = !adding;
            scan.updateDatePrompt();
            name.required = adding;
            add.hidden = adding;
            submit.textContent = adding ? 'Save item' : 'Check rules';
            find('#ppTitle').lastChild.textContent = adding ? 'Add to pantry' : 'Check product label';
            show('');
            root.scrollTop = 0;
        }
        async function checkLabel(cameraSignal) {
            const result = await check(scan.partial,cameraSignal);
            if (cameraSignal?.aborted) return;
            lookup = result;
            if (!name.value && lookup.ingredient_name) name.value = lookup.name;
            if (rulesOnly) {
                find('#ppTitle').lastChild.textContent = 'Food rule results';
                submit.textContent = 'Recheck rules';
                root.scrollTop = 0;
                scan.voice?.speak(lookup.announcement,true);
            }
        }
        const scan = connectPhotos({dialog,form,root,viewport:root,viewer,show,clearResults,commands,barcodeCard:!rulesOnly,changed:()=>{},
            checkRules:rulesOnly ? async cameraSignal => {
                await run(() => checkLabel(cameraSignal));
                return lookup;
            } : null});
        if (rulesOnly) {
            find('.fl-page').before(results);
            find('#ppBarcodeHint').textContent = cameraNotice;
            find('[data-camera]').focus({preventScroll:true});
            scan.camera.startCamera();
        }
        function back() {
            if (scan.camera.active) return scan.camera.stopCamera();
            if (adding) return mode(false);
            scan.dispose();
            return false;
        }
        async function submitLabel() {
            if (!adding) return checkLabel();
            if (!name.value.trim()) throw Error('Enter an item name.');
            const payload = new FormData(form);
            if (!scan.prepare(payload,true)) return;
            payload.set('product_name',name.value.trim());
            payload.set('ingredient_name',lookup?.ingredient_name || name.value.trim());
            payload.set('quantity','1');
            await savePantryItem(payload);
            scan.dispose();
            const success = document.createElement('p');
            success.setAttribute('role','status');
            success.textContent = name.value.trim() + ' added to pantry.' + (day.value ?
                ' ' + kind.selectedOptions[0].text + ' ' + day.value + '.' : ' No date saved.');
            root.replaceChildren(success);
            footer.remove();
            find('#ppTitle').lastChild.textContent = 'Item added';
        }
        return {back,submit:submitLabel};
    }
    return {markup,mount,attachEditor};
})();
