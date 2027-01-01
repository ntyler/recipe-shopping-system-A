// Private dialogs live outside the recipe form. Neither questions nor answers are recipe edits.
window.foodQuestions = (() => {
    const titles = {restaurant:'Ask the restaurant', manufacturer:'Ask the manufacturer', store:'Ask the store',
        author:'Ask the recipe author', home:'Verify ingredient details', unknown:'Ask about this ingredient'};
    const kinds = {contains:'Contains', excludes:'Explicitly excludes', possible:'Possibly contains',
        cross_contact:'Cross-contact', preparation:'Preparation', product:'Product or brand',
        unknown:'Unclear', contradiction:'Conflicting details'};
    const states = {confirmed_conflict:'Confirmed conflict',potential_conflict:'Potential conflict',
        cross_contact:'Cross-contact risk',unknown:'Needs review',no_identified_conflict:'No conflict identified',
        verified_compatible:'Verified for the active rules'};
    const sources = {staff:'Staff',chef:'Chef',label:'Ingredient label',manufacturer:'Manufacturer',author:'Recipe author',other:'Other'};
    const drafts = new WeakMap();
    function draftId(form) {
        if (!form) return '';
        if (!drafts.has(form)) drafts.set(form,crypto.randomUUID());
        return drafts.get(form);
    }
    function el(tag, text='', cls='') {
        const node = document.createElement(tag);
        if (text) node.textContent = text;
        if (cls) node.className = cls;
        return node;
    }
    function action(name, run, cls='') {
        const node = el('button',name,cls);
        node.type = 'button';
        node.onclick = e => { e.preventDefault(); e.stopPropagation(); run(); };
        return node;
    }
    function icon() {
        const span = el('span');
        span.innerHTML = recipeEditSvgIcon('question');
        return span;
    }
    function button(getData, label, recipient, name) {
        const node = action('', () => open(getData(), node), 'fq-trigger ' + (label ? 'fq-wide' : 'quick-action'));
        const title = recipient === 'restaurant' ? 'What should I ask the restaurant?' : 'What should I ask about this ingredient?';
        node.title = title;
        node.setAttribute('aria-haspopup','dialog');
        node.setAttribute('aria-label',label || [title,name].filter(Boolean).join(' '));
        node.append(icon());
        if (label) node.append(label);
        return node;
    }
    function field(parent, label, input, value) {
        const box = el('label',label);
        if (input.type === 'checkbox') {
            input.checked = !!value;
            box.prepend(input);
            box.className = 'fq-check';
        } else {
            if (value != null) input.value = value;
            box.append(input);
        }
        parent.append(box);
        return input;
    }
    function input(type='text', max=150) {
        const node = el(type === 'textarea' ? 'textarea' : 'input');
        if (type !== 'textarea') node.type = type;
        if (type !== 'checkbox') node.maxLength = max;
        return node;
    }
    function select(options) {
        const menu = el('select');
        for (const [key,name] of Object.entries(options)) menu.append(new Option(name,key));
        return menu;
    }
    function details(title) {
        const box = el('details');
        box.append(el('summary',title));
        return box;
    }
    // Both Food Review and the question picker display the rule assessment.
    // Checking a box changes the question only, never the assessment.
    const actions = {blocked:'Avoid', review:'Review', unknown:'Verify', missing:'Verify', preferred:'Prefer'};
    function checkAction(issue) {
        if (issue.state === 'potential_conflict' || issue.state === 'cross_contact') return states[issue.state];
        return actions[issue.outcome];
    }
    function checkStatus(issue) {
        if (issue.outcome === 'blocked') return states.confirmed_conflict;
        return checkAction(issue) || 'Review';
    }
    function checkLabel(issue, name=issue.name) {
        const rule = issue.label;
        const simple = [name, 'No ' + name].some(text => text.toLowerCase() === rule.toLowerCase());
        return simple ? rule.charAt(0).toUpperCase() + rule.slice(1) : name;
    }
    function concernPanel(checks, selected, onChange) {
        const panel = el('section','','fq-concerns');
        const header = el('div','','fq-tally');
        const warning = el('span');
        warning.innerHTML = recipeEditSvgIcon('warning');
        warning.setAttribute('aria-hidden','true');
        const count = el('small');
        count.setAttribute('role','status');
        const total = checks.length;
        const verify = checks.every(c => checkStatus(c) === 'Verify');
        const heading = el('strong',total + (total === 1 ? ' dietary check' : ' dietary checks') +
            (verify ? (total === 1 ? ' needs verification' : ' need verification') : ''));
        header.append(warning,heading,count);
        const hint = el('small','Select the concerns you want to ask about.');
        const extraConflicts = checks.slice(4).filter(c => c.outcome === 'blocked');
        const warningNote = el('strong',extraConflicts.length ?
            'Additional confirmed conflicts · ' + extraConflicts.map(c => checkLabel(c)).join(', ') : '', 'fq-extra-conflicts');
        const options = el('div','','fq-options');
        options.id = 'fq-dietary-concerns';
        options.setAttribute('role','group');
        options.setAttribute('aria-label','Dietary concerns to ask about');
        const columns = el('div','','fq-columns');
        columns.setAttribute('aria-hidden','true');
        columns.append(el('strong','Include'),el('strong','Dietary rule'),el('strong','Status'));
        options.append(columns);
        let expanded = false;
        const rows = checks.map((c,i) => {
            const label = el('label');
            const check = input('checkbox');
            check.checked = selected.has(c.id);
            check.onkeydown = event => {
                if (event.key === 'Enter') {
                    event.preventDefault();
                    if (!event.repeat) check.click();
                }
            };
            check.onchange = () => {
                if (check.checked) selected.add(c.id);
                else selected.delete(c.id);
                updateCount();
                onChange();
            };
            const title = checkLabel(c);
            const text = el('span');
            const name = el('span');
            const secondary = c.label.toLowerCase() !== title.toLowerCase() ? el('small',c.label) : null;
            const status = el('strong',checkStatus(c),'fq-rule-status');
            status.classList.toggle('fq-confirmed_conflict',c.outcome === 'blocked');
            name.id = options.id + '-name-' + i;
            status.id = options.id + '-status-' + i;
            check.setAttribute('aria-labelledby',name.id);
            check.setAttribute('aria-describedby',status.id);
            text.append(name);
            if (secondary) {
                secondary.id = options.id + '-detail-' + i;
                check.setAttribute('aria-describedby',secondary.id + ' ' + status.id);
                text.append(secondary);
            }
            label.append(check,text,status);
            options.append(label);
            return {check, display() {
                label.className = expanded ? 'fq-rule' : 'fq-chip';
                label.hidden = !expanded && i >= 4;
                name.textContent = expanded ? title : c.name;
                if (secondary) secondary.hidden = !expanded;
                status.hidden = !expanded && c.state === 'unknown';
            }};
        });
        function setAll(all) {
            if (selected.size === (all ? total : 0)) return;
            selected.clear();
            rows.forEach(({check},i) => {
                check.checked = all;
                if (all) selected.add(checks[i].id);
            });
            updateCount();
            onChange();
        }
        const controls = el('div','','fq-actions');
        const more = action('+' + (total-4) + ' more', () => toggle(true,4),'fq-more');
        const view = action('', () => toggle(!expanded),'fq-more');
        const all = action('Select all', () => setAll(true),'fq-more');
        const clear = action('Clear selection', () => setAll(false),'fq-more');
        if (total > 4) options.append(more);
        controls.append(view);
        for (const btn of [more,view]) btn.setAttribute('aria-controls',options.id);
        if (total > 1) controls.append(all,clear);
        function updateCount() {
            count.textContent = selected.size + (expanded ? ' of ' + total : '') + ' selected';
        }
        function update() {
            updateCount();
            rows.forEach(row => row.display());
            columns.hidden = hint.hidden = !expanded;
            warningNote.hidden = expanded || !extraConflicts.length;
            more.hidden = expanded;
            view.textContent = expanded ? 'Show fewer' : total > 4 ? 'View all dietary concerns' : 'View details';
            view.setAttribute('aria-expanded',String(expanded));
            more.setAttribute('aria-expanded',String(expanded));
            all.hidden = clear.hidden = !expanded && total > 4;
            options.classList.toggle('is-expanded',expanded);
        }
        function toggle(value, focusIndex=0) {
            expanded = value;
            update();
            // “View all” starts at the top. “+N more” goes to the first new rule.
            const {check} = rows[focusIndex];
            check.focus({preventScroll:true});
            check.scrollIntoView({block:'nearest'});
        }
        update();
        panel.append(header,hint,options,warningNote,controls);
        return panel;
    }
    function localMessage(report, chosen) {
        if (!report.concerns?.length) return report.local;
        const {primary,targeted,reason} = report.wording;
        const words = [...new Set(chosen.map(c => c.wording).filter(Boolean))];
        const list = new Intl.ListFormat('en').format(words);
        const conflict = chosen.some(c => c.state === 'confirmed_conflict');
        let question = conflict ? report.local.primary : primary;
        if (words.length && words.length <= 3 && list.length <= 100) {
            question = conflict ? question + ' Could you check for ' + list + '?'
                : targeted.replace('{checks}',() => list);
        }
        const followups = chosen.some(c => c.state === 'cross_contact')
            ? ['Is any equipment or cooking oil shared with other foods?'] : [];
        if (report.items[0]?.history.some(r => r.scan && !r.expired) && chosen.some(c => c.state !== 'confirmed_conflict')) {
            followups.push(report.recipient === 'manufacturer' || report.recipient === 'store'
                ? 'Does this label match the current formulation, including any changes to allergen warnings?'
                : 'Is this the exact product you use, and is anything else added during preparation?');
        }
        return {primary:question,reason,followups};
    }
    // Supplement a broad question when the recipient would otherwise miss a check.
    function extraChecks(message,chosen) {
        const included = [message.primary,...message.followups].join(' ').toLowerCase();
        const missing = [...new Set(chosen.map(c => c.wording).filter(s => s && !included.includes(s.toLowerCase())))];
        if (!missing.length) return '';
        return 'Could you also check for ' + new Intl.ListFormat('en').format(missing) + '?';
    }
    function translationRequest(message, chosen, extra) {
        const terms = [...new Set(chosen.filter(c => !c.shareable).map(c => c.wording).filter(Boolean))];
        terms.sort((a,b) => b.length-a.length);
        // No rule labels, profile metadata or unapproved custom terms are sent for translation.
        function mask(text) {
            if (!terms.length) return text;
            const pattern = terms.map(word => word.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')).join('|');
            return text.replace(new RegExp(pattern,'giu'), word =>
                'TERM'+(terms.findIndex(t => t.toLowerCase() === word.toLowerCase())+1)+'X');
        }
        const primary = mask(message.primary);
        const followups = message.followups.map(mask);
        if (extra) followups.push(mask(extra));
        function restore(original,translated) {
            const markers = text => (text.match(/TERM\d+X/g) || []).sort().join(' ');
            if (markers(original) !== markers(translated)) {
                throw Error('Could not preserve private terms. Please use the original.');
            }
            return translated.replace(/TERM(\d+)X/g,(token,n) => terms[n-1] || token);
        }
        return {message:{primary,followups}, restore(result) {
            if (typeof result?.primary !== 'string' || !Array.isArray(result.followups) ||
                result.followups.length !== followups.length || result.followups.some(s => typeof s !== 'string'))
                throw Error('The translation is incomplete. Please retry.');
            const lines = result.followups.map((s,i) => restore(followups[i],s));
            const additional = extra ? lines.pop() : '';
            return {primary:restore(primary,result.primary), followups:lines, extra:additional};
        }};
    }
    function sharedDetails(report,chosen) {
        if (!report.concerns?.length) return report.shared;
        const food = {...report.shared.ingredients[0], topics:chosen.flatMap(c => c.topics),
            state:chosen.find(c => c.topics.length)?.state || 'unknown'};
        if (!chosen.length) {
            for (const key of ['reported','components','incomplete','listed_ingredients']) delete food[key];
        }
        return {...report.shared,ingredients:[food]};
    }
    function reviewDetails(why,report) {
        if (!report.concerns?.length) {
            for (const item of report.items)
                why.append(el('strong',item.name+' · '+states[item.state]),el('div',item.labels.join(', ')));
        } else {
            const groups = new Map();
            for (const c of report.concerns) {
                const key = [states[c.state],c.detail].filter(Boolean).join(' · ');
                if (!groups.has(key)) groups.set(key,new Set());
                groups.get(key).add(c.label);
            }
            for (const [key,labels] of groups) why.append(el('strong',key),el('p',[...labels].join(', ')));
            why.append(el('small','Your selection changes the question only. All Food Review findings still apply.'));
        }
        const reminders = report.items[0]?.shopping;
        if (reminders?.length) why.append(el('strong','Shopping reminders'),el('p',reminders.join(', ')));
    }
    const post = data => window.ingredientAssessments.request(data,'/api/food_rules/questions');
    async function waitForResult(data,{signal,box,show,cancelHost,foot}) {
        const job = data.job;
        let stop, cancelled = false;
        const removeStop = () => stop?.remove();
        if (signal?.aborted || !box.open) throw Error('Request cancelled.');
        if (data.status !== 'completed') {
            stop = action('Cancel request', async () => {
                stop.disabled = true;
                try {
                    await window.ingredientAssessments.request({},'/api/jobs/'+encodeURIComponent(job)+'/cancel');
                    cancelled = true;
                } catch (err) { show(err.message,true); stop.disabled = false; }
            });
            if (cancelHost) cancelHost.append(stop);
            else foot.insertBefore(stop,foot.lastChild);
            signal?.addEventListener('abort',removeStop,{once:true});
        }
        try {
            for (let i=0; data.status !== 'completed'; i++) {
                if (data.status === 'failed') throw Error(data.error || 'AI unavailable. Try again.');
                if (i >= 130) throw Error('Request is still processing. Check Jobs or retry later.');
                if (i) await delay(i < 12 ? 800 : 2500);
                if (cancelled || signal?.aborted || !box.open || ['cancelled','cancel_requested'].includes(data.status))
                    throw Error('Request cancelled.');
                data = await post({action:'progress',job});
            }
            if (cancelled || signal?.aborted || !box.open) throw Error('Request cancelled.');
            return data;
        } finally {
            signal?.removeEventListener('abort',removeStop);
            removeStop();
        }
    }
    const delay = ms => new Promise(resolve => setTimeout(resolve,ms));

    // Keep preferences on this device, scoped to the signed-in viewer. Never store question text.
    const viewer = document.currentScript?.dataset.viewerUserId;
    function questionPreferences() {
        let storage;
        try { if (viewer) storage = window.localStorage; } catch { /* Private browsing */ }
        const key = name => 'food-question-' + name + ':' + viewer + ':';
        const read = name => storage && safeStorageGet(storage,key('speech') + name);
        const write = (name,value) => { if (storage) safeStorageSet(storage,key('speech') + name,value); };
        const voices = new Map();
        return {
            language: storage && safeStorageGet(storage,key('display')+'language'),
            expanded: storage && safeStorageGet(storage,key('display')+'expanded'),
            remember(name,value) {
                this[name] = value;
                if (storage) safeStorageSet(storage,key('display')+name,value);
            },
            changes:new EventTarget(),
            autoShare:read('auto-share') === '1',
            setAutoShare(enabled) {
                this.autoShare = enabled;
                write('auto-share',enabled ? '1' : '0');
                this.changes.dispatchEvent(new Event('sharing'));
            },
            voice(code) { return voices.get(code) || read(code); },
            setVoice(code,value) {
                voices.set(code,value);
                write(code,value);
            }
        };
    }

    // Select the voice explicitly so the sharing notice matches playback.
    const isOnlineVoice = voice => voice.localService !== true;
    const voiceKey = v => JSON.stringify([v.voiceURI,v.name,v.lang]);
    function questionVoice(synth, language, preferOnline, localChoice) {
        const unsupported = {error:'Read aloud is unavailable on this device.'};
        if (!synth?.speak || !synth.cancel || !window.SpeechSynthesisUtterance) return unsupported;
        try {
            const normalize = tag => tag.toLowerCase().replaceAll('_','-');
            const target = normalize(language.tag);
            const matching = synth.getVoices().filter(v => {
                if (!v.lang) return false;
                const tag = normalize(v.lang);
                // Cantonese voices are sometimes advertised under the Chinese language tag.
                if (language.code === 'zh') return /^(zh|cmn)(-|$)/.test(tag) &&
                    !/-(yue|hk|mo)(-|$)/.test(tag) && !/cantonese/i.test(v.name || '');
                return tag.split('-')[0] === language.code;
            });
            if (!matching.length) return {error:'No ' + language.name + ' voice is available. Try another browser or install a voice for this language.'};
            const preferred = matching.filter(v => isOnlineVoice(v) === preferOnline);
            const voices = preferred.length ? preferred : matching;
            const local = matching.filter(v => !isOnlineVoice(v));
            // An explicit local choice can never select a remote voice, even after voiceschanged.
            const chosen = local.find(v => voiceKey(v) === localChoice);
            if (chosen && !isOnlineVoice(voices[0])) return {voice:chosen,local};
            for (const locale of [target,...(navigator.languages || [])]) {
                const candidates = voices.filter(v => normalize(v.lang) === normalize(locale));
                if (!candidates.length) continue;
                // WebKit can mark every voice as default, including novelty voices.
                const voice = candidates.find(v => /^com\.apple\.voice\.(compact|enhanced|premium)\./i.test(v.voiceURI))
                    || candidates.find(v => v.default) || candidates[0];
                return {voice,local};
            }
            return {voice:voices.find(v => v.default) || voices[0],local};
        } catch {
            return unsupported;
        }
    }

    // A modal in the top layer keeps the options clear of the scrolling card and its footer.
    function optionPanel(id,name,closeLabel) {
        const panel = el('dialog','','fq-menu');
        panel.id = id;
        const title = el('strong',name);
        title.id = panel.id + '-title';
        panel.setAttribute('aria-labelledby',title.id);
        const top = el('div','','fq-line');
        const close = action('',() => panel.close(),'fq-icon-button');
        close.innerHTML = recipeEditSvgIcon('x');
        close.setAttribute('aria-label',closeLabel);
        top.append(title,close);
        panel.append(top);
        panel.addEventListener('click',event => {
            if (event.target !== panel) return;
            const rect = panel.getBoundingClientRect();
            if (event.clientX < rect.left || event.clientX > rect.right ||
                event.clientY < rect.top || event.clientY > rect.bottom) panel.close();
        });
        return panel;
    }
    function questionOptions(heading,message,extra,copy,code) {
        const panel = optionPanel('fq-question-options-'+code,'More options','Close options');
        function copyAction(name,value) {
            const item = action(name,async () => {
                panel.close();
                await copy(value);
                // The clipboard request briefly disables the fieldset, which can drop focus.
                if (document.activeElement === document.body) trigger.focus({preventScroll:true});
            },'fq-copy');
            item.insertAdjacentHTML('afterbegin',recipeEditSvgIcon('copy'));
            panel.append(item);
        }
        copyAction('Copy question',message.primary);
        const additional = [extra,...message.followups].filter(Boolean);
        if (additional.length) copyAction('Copy all',[message.primary,...additional].join('\n\n'));
        function section(name,icon) {
            const group = details(name);
            const summary = group.firstChild;
            summary.insertAdjacentHTML('afterbegin',recipeEditSvgIcon(icon));
            summary.insertAdjacentHTML('beforeend',recipeEditSvgIcon('chevron-down'));
            panel.append(group);
            return group;
        }
        const settings = section('Voice settings','settings');
        const support = section('Playback troubleshooting','question');
        const ios = /iPhone|iPad|iPod/i.test(navigator.userAgent) ||
            (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);
        support.append(el('div',(ios ? 'Try turning off Silent Mode. ' : '') +
            'Check media volume and Bluetooth output. You can also select the question and use your device’s Read Aloud command.'));
        const trigger = action('',() => open(trigger),'fq-icon-button');
        trigger.textContent = '⋯';
        trigger.setAttribute('aria-label','More options');
        trigger.setAttribute('aria-haspopup','dialog');
        trigger.setAttribute('aria-controls',panel.id);
        heading.append(trigger,panel);
        function open(opener) {
            settings.open = opener !== trigger;
            support.open = false;
            // Touch browsers don't always focus the tapped button before showModal().
            opener.focus({preventScroll:true});
            panel.showModal();
            panel.scrollTop = 0;
            if (settings.open) settings.firstChild.focus();
        }
        return {settings,open,close() { if (panel.open) panel.close(); }};
    }

    let stopCurrentReading;

    // Automatic scans must never send profile or rule names to an online voice.
    // Store only the viewer's mute preference. Keep the current result in memory.
    function scanReader(button,note,viewerId,signal) {
        const synth = window.speechSynthesis;
        const language = {code:'en',tag:'en-US',name:'English'};
        const key = 'food-rule-scan-muted:'+viewerId;
        const playback = new EventTarget();
        let lastHint = '', verdict = false;
        let muted = false, failed = false, active, timer, latest = '', voice;
        try { muted = localStorage.getItem(key)==='1'; } catch { /* Storage is optional. */ }
        function update() {
            const on = !!voice && !muted && !failed;
            button.disabled = !voice;
            button.setAttribute('aria-pressed',String(on));
            button.querySelector('span').textContent = failed ? 'Retry voice' : on ? 'Voice on' : 'Voice off';
            note.textContent = !voice ? 'Spoken results need an English voice installed on this device.' :
                failed ? 'Couldn’t play audio. Tap Retry voice to hear the latest result.' : '';
        }
        function stop() {
            clearTimeout(timer);
            if (!active) return;
            active = stopCurrentReading = null;
            try { synth.cancel(); } catch { /* The browser may already have stopped. */ }
            playback.dispatchEvent(new Event('change'));
        }
        function clear() {
            latest = lastHint = '';
            verdict = false;
            stop();
        }
        function speak(text,isVerdict=false) {
            if (signal.aborted || document.hidden) return;
            stop();
            latest = text;
            lastHint = '';
            verdict = isVerdict;
            play(text);
        }
        // Camera hints are transient. Never queue one behind a verdict or
        // replace the result that Retry voice should read.
        function guide(text) {
            if (active || stopCurrentReading) return false;
            if (!play(text)) return false;
            lastHint = text;
            return true;
        }
        function repeat() {
            // Keep the checked product available even after a move-away cue.
            const text = verdict ? latest : lastHint || latest;
            if (text && !active) play(text);
        }
        function feedback(text) {
            // A save confirmation can supersede a camera cue without replacing
            // the food-rule result available through “repeat that”.
            stop();
            play(text);
        }
        function play(text) {
            if (!text || !voice || muted || failed || signal.aborted || document.hidden) return false;
            stopCurrentReading?.();
            function fail() {
                stop();
                failed = true;
                update();
            }
            try {
                const utterance = new SpeechSynthesisUtterance(text);
                utterance.voice = voice;
                utterance.lang = voice.lang;
                active = utterance;
                stopCurrentReading = stop;
                playback.dispatchEvent(new Event('change'));
                utterance.onstart = utterance.onboundary = () => {
                    if (active === utterance) clearTimeout(timer);
                };
                utterance.onend = () => {
                    if (active !== utterance) return;
                    clearTimeout(timer);
                    active = stopCurrentReading = null;
                    playback.dispatchEvent(new Event('change'));
                };
                utterance.onerror = () => { if (active === utterance) fail(); };
                timer = setTimeout(fail,8000);
                if (synth.paused) synth.resume();
                synth.speak(utterance);
                return true;
            } catch { fail(); }
        }
        function loadVoice() {
            const available = questionVoice(synth,language,false).voice;
            const wasMissing = !voice;
            voice = available?.localService === true ? available : null;
            update();
            if (wasMissing && voice && latest) speak(latest,verdict);
        }
        button.onclick = () => {
            muted = !muted && !failed;
            failed = false;
            try { localStorage.setItem(key,muted ? '1' : '0'); } catch { /* Session only. */ }
            update();
            if (muted) stop();
            else speak(latest || 'Voice alerts on.',verdict);
        };
        synth?.addEventListener?.('voiceschanged',loadVoice,{signal});
        signal.addEventListener('abort',clear,{once:true});
        document.addEventListener('visibilitychange',()=>{ if (document.hidden) clear(); },{signal});
        window.addEventListener('pagehide',clear,{signal});
        loadVoice();
        return {speak,guide,clear,repeat,feedback,playback,get speaking() { return !!active; }};
    }

    function addQuestionReader(box, controls, text, language, speechOptions, options) {
        const controller = new AbortController();
        const {signal} = controller;
        const button = action('', toggle, 'fq-read fq-primary-btn');
        const voiceNote = el('div');
        options.settings.append(voiceNote);
        const picker = field(options.settings,'Voice on this device',select({}));
        const autoShare = field(options.settings,'Auto-share',input('checkbox'),speechOptions.autoShare);
        const shareHelp = el('div','When enabled, Read aloud prefers online voices and sends the question, including private terms, to your browser’s speech provider without asking again. This choice applies to all languages on this device.');
        shareHelp.id = 'fq-auto-share-help-' + language.code;
        autoShare.setAttribute('aria-describedby',shareHelp.id);
        autoShare.autocomplete = 'off';
        options.settings.append(shareHelp);
        const shareNote = el('span','Read aloud sends this question, including any private terms, to your browser’s speech provider.','fq-speech-note');
        shareNote.id = 'fq-share-note-' + language.tag;
        const tip = el('span','','recipe-edit-metadata-tooltip');
        tip.id = 'fq-read-help-' + language.tag;
        tip.setAttribute('role','tooltip');
        tip.hidden = true;
        const note = el('span','','fq-speech-note');
        note.id = tip.id + '-status';
        note.setAttribute('role','status');
        const consent = el('div','','fq-online-confirm');
        consent.id = tip.id + '-consent';
        consent.hidden = true;
        consent.setAttribute('role','group');
        const heading = el('strong','Use an online ' + language.name + ' voice?');
        heading.id = consent.id + '-title';
        const explanation = el('span','Your browser will send only this question to its speech provider, including any private terms in it.');
        explanation.id = consent.id + '-description';
        const quote = el('q');
        quote.lang = language.tag;
        quote.dir = language.direction;
        quote.id = consent.id + '-question';
        consent.setAttribute('aria-labelledby',heading.id);
        consent.setAttribute('aria-describedby',explanation.id + ' ' + quote.id);
        const cancel = action('Cancel',() => dismiss(true));
        const approve = action('Share and read once',() => {
            if (consent.hidden || signal.aborted) return;
            dismiss(true);
            play(true);
        },'fq-primary-btn');
        const choices = el('div','','fq-actions');
        choices.append(cancel,approve);
        consent.append(heading,explanation,quote,choices);
        const recovery = el('div','','fq-actions fq-recovery');
        const retry = action('Retry',() => {
            button.focus({preventScroll:true});
            help.hide();
            toggle();
        });
        // Changing voice clears the error and removes its actions. Return focus to Read aloud.
        const changeVoice = action('Voice settings',() => options.open(button));
        recovery.append(retry,changeVoice);
        controls.append(shareNote,button,tip,note,recovery,consent);
        const help = bindRecipePreviewActionHelp(button,tip,signal,() => !button.matches(':disabled'));
        const synth = window.speechSynthesis;
        const selectedVoice = () => questionVoice(synth,language,autoShare.checked,speechOptions.voice(language.code));
        const failure = 'Unable to read this question aloud. Please try again.';
        let active, onlineDisclosed, started, timer;
        picker.onchange = () => {
            speechOptions.setVoice(language.code,picker.value);
            stop();
            update('Voice changed. Tap Read aloud to try it.');
        };

        function update(announcement='', failed=false) {
            const {voice,error:unavailable,local=[]} = selectedVoice();
            const currentVoice = active?.voice || voice;
            const online = !!currentVoice && isOnlineVoice(currentVoice);
            onlineDisclosed = online && autoShare.checked;
            voiceNote.textContent = unavailable || (!online ? 'Read aloud uses a voice on your device.'
                : autoShare.checked ? 'Read aloud will use an online voice.'
                : 'Only an online voice is available. You’ll be asked before sharing.');
            shareNote.hidden = !onlineDisclosed;
            if (online && !active && !autoShare.checked) {
                button.setAttribute('aria-controls',consent.id);
                button.setAttribute('aria-expanded',String(!consent.hidden));
            } else {
                dismiss();
                button.removeAttribute('aria-controls');
                button.removeAttribute('aria-expanded');
            }
            picker.parentElement.hidden = online || local.length < 2;
            if (!picker.parentElement.hidden) {
                picker.replaceChildren(...local.map(v => new Option([v.name,v.lang].filter(Boolean).join(' · '),voiceKey(v))));
                picker.value = voiceKey(currentVoice);
            }
            recovery.hidden = !failed;
            button.disabled = !!unavailable && !active;
            button.classList.toggle('is-reading',!!active);
            button.innerHTML = recipeEditSvgIcon(active ? 'stop' : 'speaker');
            button.append(active ? started ? 'Stop' : 'Starting…' : 'Read aloud in ' + language.name);
            button.setAttribute('aria-label',(active ? started ? 'Stop reading' : 'Cancel playback' : 'Read aloud') + ' in ' + language.name);
            tip.textContent = active ? 'Stop reading this question.' : onlineDisclosed
                ? 'Share this question online and read it aloud.' : online
                ? 'Review this question before sharing it with an online voice.'
                : 'Read this question aloud in its current language.';
            if (unavailable) help.hide();
            button.setAttribute('aria-describedby',unavailable ? note.id : onlineDisclosed && !active ? shareNote.id : tip.id);
            note.classList.toggle('sr-only',!unavailable && !failed);
            note.textContent = unavailable || announcement;
            if (failed) recovery.scrollIntoView({block:'nearest'});
        }
        autoShare.addEventListener('change',() => {
            speechOptions.setAutoShare(autoShare.checked);
        },{signal});
        speechOptions.changes.addEventListener('sharing',() => {
            autoShare.checked = speechOptions.autoShare;
            stop();
            update();
        },{signal});
        speechOptions.changes.addEventListener('play',event => {
            if (event.detail !== button) stop();
        },{signal});
        function dismiss(restoreFocus=false) {
            if (consent.hidden) return;
            consent.hidden = true;
            quote.textContent = '';
            button.setAttribute('aria-expanded','false');
            if (restoreFocus) {
                button.focus({preventScroll:true});
                help.hide();
            }
        }
        box.addEventListener('cancel',event => {
            if (consent.hidden) return;
            event.preventDefault();
            dismiss(true);
        },{signal});
        function stop() {
            dismiss();
            if (!active) return;
            // Invalidate first. Cancel can dispatch an error immediately or after a new start.
            clearTimeout(timer);
            active = stopCurrentReading = null;
            try {
                synth.cancel();
                if (!signal.aborted) update('Reading stopped.');
            } catch {
                if (!signal.aborted) update('Unable to stop reading. Please try again.',true);
            }
        }
        function toggle() {
            if (active) return stop();
            if (!consent.hidden) return dismiss();
            // A voice may appear before voiceschanged. Don't silently switch from local to online.
            play(onlineDisclosed);
        }
        function play(approved) {
            if (signal.aborted || !button.isConnected) return;
            const {voice} = selectedVoice();
            if (!voice) return update();
            speechOptions.changes.dispatchEvent(new CustomEvent('play',{detail:button}));
            if (isOnlineVoice(voice) && !approved) {
                if (autoShare.checked) update();
                quote.textContent = text;
                consent.hidden = false;
                button.setAttribute('aria-controls',consent.id);
                button.setAttribute('aria-expanded','true');
                cancel.focus({preventScroll:true});
                consent.scrollIntoView({block:'nearest'});
                return;
            }
            stopCurrentReading?.();
            try {
                const utterance = new SpeechSynthesisUtterance(text);
                utterance.voice = voice;
                utterance.lang = voice.lang;
                function finish(error='') {
                    if (active !== utterance) return;
                    clearTimeout(timer);
                    active = stopCurrentReading = null;
                    update(error || 'Reading finished.',!!error);
                }
                function timeout(message,ms) {
                    clearTimeout(timer);
                    timer = setTimeout(() => {
                        if (active !== utterance) return;
                        stop();
                        update(message,true);
                    },ms);
                }
                function speaking() {
                    if (active !== utterance) return;
                    if (!started) {
                        started = true;
                        update('Reading in ' + language.name + '.');
                    }
                    // Some mobile engines never dispatch end after an interruption.
                    timeout('Playback stalled. Check your audio output and retry.',Math.max(45000,text.length*250));
                }
                utterance.onstart = utterance.onboundary = speaking;
                utterance.onend = () => finish(started ? '' : 'The browser did not confirm playback. Try another voice.');
                utterance.onerror = event => {
                    const reason = event?.error;
                    if (reason === 'voice-unavailable' || reason === 'language-unavailable')
                        finish('That voice is unavailable. Choose another voice in Voice settings.');
                    else if (reason === 'audio-busy' || reason === 'audio-hardware')
                        finish('Audio output is unavailable. Check your speaker or Bluetooth connection.');
                    else finish(failure);
                };
                active = utterance;
                started = false;
                stopCurrentReading = stop;
                update('Starting playback.');
                timeout('Speech didn’t start. Retry or choose another voice.',8000);
                // Keep both calls inside the tap, including after an interrupted or paused session.
                if (synth.paused) synth.resume();
                synth.speak(utterance);
            } catch {
                clearTimeout(timer);
                active = stopCurrentReading = null;
                update(failure,true);
            }
        }
        synth?.addEventListener?.('voiceschanged',() => { if (!active) update(); },{signal});
        for (const type of ['pagehide','hashchange','popstate']) window.addEventListener(type,stop,{signal});
        update();
        return {stop, dispose() { controller.abort(); options.close(); stop(); }};
    }

    function languagePicker(slot,languages,current,other,choose) {
        const recipient = slot === 'recipient';
        const label = recipient ? 'Recipient language' : 'Your language';
        const panel = optionPanel('fq-languages-'+slot,label,'Close languages');
        panel.classList.add('fq-languages');
        const saved = el('div','','fq-line fq-saved');
        const savedLabel = el('span');
        const trigger = action(current?.name || 'Choose language',() => {
            const savedLanguage = languages.options.find(option => option.code === languages.saved);
            saved.hidden = !savedLanguage;
            if (savedLanguage) savedLabel.textContent = 'Saved for this restaurant · ' + savedLanguage.name;
            trigger.focus({preventScroll:true});
            panel.showModal();
            (list.querySelector('[aria-pressed=true]') || list.querySelector('button:enabled')).focus();
        },'fq-language-button');
        trigger.insertAdjacentHTML('beforeend',recipeEditSvgIcon('chevron-down'));
        trigger.setAttribute('aria-haspopup','dialog');
        trigger.setAttribute('aria-controls',panel.id);
        trigger.setAttribute('aria-label',label + ', ' + (current?.name || 'Choose language'));
        const list = el('div','','fq-language-list');
        for (const language of languages.options) {
            const item = action('',() => {
                panel.close();
                if (language !== current || (recipient && languages.remember && language.code !== languages.saved))
                    choose(language.code);
            },'fq-choice');
            item.dataset.language = language.code;
            item.disabled = language.code === other;
            item.setAttribute('aria-pressed',String(language === current));
            const name = el('span',language.name);
            if (language.label !== language.name) {
                const native = el('span',language.label);
                native.lang = language.tag;
                native.dir = language.direction;
                name.append(' ',native);
            }
            item.append(name);
            if (language === current) item.insertAdjacentHTML('beforeend',recipeEditSvgIcon('check'));
            else if (item.disabled) item.append(el('small','Other card'));
            else if (recipient && languages.recommended === language.code) item.append(el('small','Suggested'));
            list.append(item);
        }
        list.onkeydown = event => {
            const items = [...list.querySelectorAll('button:enabled')];
            const index = items.indexOf(event.target);
            const next = {ArrowUp:index-1,ArrowDown:index+1,Home:0,End:items.length-1}[event.key];
            if (next == null) return;
            event.preventDefault();
            items[(next+items.length)%items.length].focus();
        };
        if (recipient && languages.remember) {
            const reset = action('Reset',() => { panel.close(); choose(null); },'fq-link');
            reset.setAttribute('aria-label','Forget the saved language for this restaurant');
            saved.append(savedLabel,reset);
            panel.append(saved);
        }
        if (recipient && languages.reason) panel.append(el('small',languages.reason,'fq-language-reason'));
        panel.append(list);
        return {trigger,panel};
    }

    function questionContent(card,heading,message,extra,language,copy) {
        function localized(tag,text,cls) {
            const node = el(tag,text,cls);
            node.lang = language.tag;
            node.dir = language.direction;
            return node;
        }
        const options = questionOptions(heading,message,extra,copy,language.code);
        card.append(localized('p',message.primary));
        if (extra) card.append(localized('div',extra,'fq-additional'));
        const controls = el('div','','fq-reader');
        card.append(controls);
        if (message.followups.length) {
            const more = details('Follow-up questions (' + message.followups.length + ')');
            message.followups.forEach((q,i) => {
                const line = el('div','','fq-line');
                const btn = action('Copy',() => copy(q));
                btn.setAttribute('aria-label','Copy follow-up ' + (i+1) + ' in ' + language.name);
                line.append(localized('span',q),btn);
                more.append(line);
            });
            card.append(more);
        }
        return {controls,options};
    }

    function open(payload, opener) {
        const box = el('dialog','','fq-dialog');
        const header = el('header'), title = el('h2','Ingredient questions');
        title.id = 'foodQuestionTitle';
        box.setAttribute('aria-labelledby',title.id);
        const heading = el('div');
        heading.append(el('small','FOOD REVIEW'),title);
        const close = action('×',() => box.close(),'fq-close');
        close.setAttribute('aria-label','Close questions');
        header.append(icon(),heading,close);
        const viewport = el('div','','fq-view');
        const main = el('fieldset'), status = el('div','','fq-status'), foot = el('footer');
        status.setAttribute('role','status');
        status.setAttribute('aria-live','polite');
        viewport.append(main);
        foot.append(status,action('Close', () => box.close()));
        box.append(header,viewport,foot);
        document.body.append(box);
        const originalScroll = document.querySelector('#appContent')?.scrollTop;
        let report, current, generated, editing=false, changed=false, busy=false;
        let scanner, readingCode, recipientCode, expanded, swapped = false;
        let preferenceWrites = Promise.resolve();
        const preferences = questionPreferences();
        const readers = new Map();
        const lifetime = new AbortController();
        const translations = new Map();
        const pendingTranslations = new Map();
        let version = 0;
        function stopReaders() {
            for (const reader of readers.values()) reader.stop();
        }
        function clearCards() {
            version++;
            for (const reader of readers.values()) reader.dispose();
            readers.clear();
            for (const panel of box.querySelectorAll('.fq-languages[open]')) panel.close();
        }
        let selected = new Set(), outdated=false;
        const chosen = () => (report.concerns || []).filter(c => selected.has(c.id));
        const invalidate = () => box.close();
        const channel = window.BroadcastChannel && new BroadcastChannel('pantry-food-rules');
        channel?.addEventListener('message',invalidate);
        window.addEventListener('pantry-food-rules',invalidate);
        box.onclose = () => {
            scanner?.dispose();
            lifetime.abort();
            clearCards();
            channel?.close();
            window.removeEventListener('pantry-food-rules',invalidate);
            box.remove();
            if (opener.isConnected) opener.focus({preventScroll:true});
            const content = document.querySelector('#appContent');
            if (content && originalScroll != null) content.scrollTop = originalScroll;
            if (changed) notifyFoodRuleChange();
        };
        box.addEventListener('keydown', e => e.stopPropagation());
        // A question can be opened from an active master-record popover.
        // Its outside-click handler should leave the underlying draft open.
        box.addEventListener('pointerdown', e => e.stopPropagation());
        box.addEventListener('click', e => e.stopPropagation());
        box.showModal();
        function show(text, error=false) {
            status.textContent = text;
            status.classList.toggle('fq-error',error);
        }
        async function run(fn, loading='Checking ingredients…') {
            if (busy) return;
            busy = main.disabled = true;
            show(loading);
            try {
                const message = await fn();
                if (box.open) show(message || '');
            } catch (err) {
                show(err.message || 'Could not complete this action. Try again.',true);
                if (!report) {
                    main.replaceChildren(action('Retry', () => run(inspect)));
                }
            } finally {
                busy = main.disabled = false;
            }
        }
        const request = (action, extra={}) => {
            stopReaders();
            return post({...payload,action,context:report?.context,...extra});
        };
        async function inspect(changes={}) {
            const data = await request('inspect',changes);
            if (box.open) {
                Object.assign(payload,changes);
                render(data);
            }
        }
        function inspectOnChange(control,key) {
            const property = control.type === 'checkbox' ? 'checked' : 'value';
            const previous = control[property];
            control.onchange = () => run(async () => {
                try { await inspect({[key]:control[property]}); }
                catch (error) { control[property] = previous; throw error; }
            });
        }
        async function ai(type, extra, signal, upload, cancelHost) {
            const data = upload ? await upload({...payload,context:report.context,action:type,consent:true,...extra})
                : await request(type,{consent:true,...extra});
            return waitForResult(data,{signal,box,show,cancelHost,foot});
        }
        // An in-flight request can serve a card again after hiding it or changing languages.
        function translationTask(key,params,masked,billable) {
            if (pendingTranslations.has(key)) return pendingTranslations.get(key);
            const cancel = el('div','','fq-cancel-translation');
            const work = billable ? ai('translate',params,lifetime.signal,null,cancel)
                : post({...payload,context:report.context,action:'translate',...params,cache_only:true});
            const promise = work.then(result => {
                if (result.status === 'missing') return null;
                if (result.status !== 'completed') throw Error(result.error || 'Translation unavailable. Please retry.');
                const translated = masked.restore(result.result);
                translations.set(key,translated);
                return translated;
            }).finally(() => pendingTranslations.delete(key));
            const task = {billable,cancel,promise};
            pendingTranslations.set(key,task);
            return task;
        }
        function copy(value) {
            return run(async () => {
                await navigator.clipboard.writeText(value);
                return 'Copied to clipboard.';
            },'Copying…');
        }
        function render(data, preserve=false) {
            clearCards();
            const sameItem = preserve || (data.selection_scope && report?.selection_scope === data.selection_scope && !data.changed);
            if (!sameItem) selected = new Set(data.selected_concerns || []);
            report = data;
            editing = false;
            if (!preserve) {
                outdated = sameItem && (generated || outdated);
                current = localMessage(report,chosen());
                generated = false;
                readingCode = report.languages.options.some(item=>item.code === preferences.language) ? preferences.language : 'en';
                const target = report.languages.saved || report.languages.recommended;
                recipientCode = target !== readingCode ? target : null;
                expanded = preferences.expanded == null ? !!recipientCode : preferences.expanded === '1';
                swapped = false;
            }
            title.textContent = titles[report.recipient];
            main.replaceChildren();
            viewport.scrollTop = 0;
            const names = report.items.map(r => r.name + (r.alternative ? ' (alternative)' : ''));
            const sub = el('div','','fq-sub');
            sub.append(el('strong',payload.whole ? report.title || 'This recipe' : names[0] || 'Ingredient'),
                el('small',[payload.whole ? names.join(', ') : report.title, report.business,report.profile].filter(Boolean).join(' · ')));
            main.append(sub);
            const settings = el('div','','fq-settings');
            const who = field(settings,'Recipient', select({restaurant:'Restaurant staff',manufacturer:'Manufacturer',
                store:'Store',author:'Recipe author',home:'Home cook',unknown:'Other'}), report.recipient);
            inspectOnChange(who,'recipient');
            const languages = report.languages;
            const byCode = Object.fromEntries(languages.options.map(item => [item.code,item]));
            let confirmedLanguage = languages.saved;
            let latestChange;
            function choose(slot,code) {
                show('');
                if (slot === 'reading') {
                    readingCode = code;
                    preferences.remember('language',code);
                    if (recipientCode === code) recipientCode = null;
                } else {
                    recipientCode = code || (languages.recommended !== readingCode ? languages.recommended : null);
                    if (languages.remember) {
                        const change = {...payload,action:'language',context:data.context,language:code};
                        latestChange = change;
                        languages.saved = code;
                        // Save only an explicit recipient selection, in the order it was made.
                        preferenceWrites = preferenceWrites.then(() => post(change)).then(result => {
                            confirmedLanguage = result.saved;
                        }).catch(() => {
                            if (change !== latestChange) return;
                            languages.saved = confirmedLanguage;
                            if (box.open && report === data) show('Could not save the restaurant language.',true);
                        });
                    }
                }
                draw(slot);
            }
            if (payload.whole) {
                const alt = field(settings,'Include alternatives',input('checkbox'),payload.include_alternatives);
                inspectOnChange(alt,'include_alternatives');
            }
            main.append(settings);
            if (report.concerns?.length) {
                main.append(concernPanel(report.concerns,selected,() => {
                    outdated = generated || outdated;
                    generated = false;
                    current = localMessage(report,chosen());
                    show('');
                    draw();
                }));
            }
            if (report.changed) {
                const note = el('div','','fq-note');
                note.classList.toggle('fq-conflict',report.changed.some(row => row.after === 'confirmed_conflict'));
                note.append(el('strong',report.changed.length ? 'Food review updated' : 'No change to the rule findings.'));
                for (const change of report.changed) {
                    note.append(el('div',change.name + ' · ' + states[change.before] + ' → ' + states[change.after]));
                    if (change.resolved.length) note.append(el('div','No longer flagged · ' + change.resolved.join(', ')));
                    if (change.remaining.length > 4) {
                        const flags = details('Still flagged ('+change.remaining.length+')');
                        flags.append(el('p',change.remaining.join(', ')));
                        note.append(flags);
                    } else if (change.remaining.length) note.append(el('div','Still flagged · ' + change.remaining.join(', ')));
                }
                note.append(el('small','Based on your recorded information. Missing details cannot establish safety.'));
                main.append(note);
            }
            const questions = el('section','','fq-questions');
            const disclosure = el('pre'), privacy = el('small');
            function draw(focus) {
                clearCards();
                const generation = version;
                const checks = chosen();
                const ids = checks.map(c=>c.id);
                const source = current;
                const originalExtra = extraChecks(source,checks);
                disclosure.textContent = JSON.stringify(sharedDetails(report,checks),null,2);
                privacy.hidden = !checks.some(c => !c.shareable && c.wording);
                privacy.textContent = 'Private terms stay out of AI requests and remain in English. Copied text may include them.';

                const pair = el('div','','fq-pair');
                const switcher = el('div','','fq-switcher');
                const swap = action('',() => {
                    swapped = !swapped;
                    draw('swap');
                },'fq-swap');
                swap.setAttribute('aria-label','Swap languages');
                swap.title = 'Swap languages';
                swap.innerHTML = recipeEditSvgIcon('arrow-down') + recipeEditSvgIcon('arrow-down');
                const toggle = action('',() => {
                    show('');
                    expanded = !expanded;
                    preferences.remember('expanded',expanded ? '1' : '0');
                    swapped = false;
                    draw(expanded ? 'recipient' : 'toggle');
                },'fq-link fq-toggle');
                toggle.append(expanded ? 'Hide translation' : recipientCode
                    ? 'Show '+byCode[recipientCode].name+' translation' : 'Show translation');
                toggle.insertAdjacentHTML('beforeend',recipeEditSvgIcon('chevron-down'));
                toggle.setAttribute('aria-expanded',String(expanded));
                toggle.setAttribute('aria-controls','fq-recipient-card');
                switcher.append(swap,toggle);
                const original = details('English original');
                original.className = 'fq-original';
                const selectors = {};
                const visibleEnglish = readingCode === 'en' || (expanded && recipientCode === 'en');
                if (!visibleEnglish) {
                    original.lang = 'en';
                    original.append(el('p',source.primary));
                    if (originalExtra) original.append(el('p',originalExtra));
                    for (const line of source.followups) original.append(el('p',line));
                    original.open = true;
                }
                function refresh() {
                    swap.hidden = !expanded || readers.size !== 2;
                    original.hidden = visibleEnglish;
                }
                function cardFor(slot,code,other) {
                    const card = el('section','','fq-primary');
                    card.id = 'fq-'+slot+'-card';
                    card.dataset.slot = slot;
                    card.dataset.language = code || '';
                    if (slot === 'recipient' && !expanded) {
                        card.hidden = true;
                        return card;
                    }
                    const language = byCode[code];
                    const heading = el('div','','fq-question-heading');
                    const label = el('small',code !== 'en' ? 'AI translation' : generated ? 'AI suggestion' : 'Local suggestion');
                    const {trigger,panel} = languagePicker(slot,languages,language,other,value=>choose(slot,value));
                    selectors[slot] = trigger;
                    const caption = el('div','','fq-caption');
                    caption.append(label,trigger);
                    heading.append(caption,panel);
                    card.setAttribute('aria-label',(slot === 'reading' ? 'Your question' : 'Recipient question') +
                        (language ? ' in '+language.name : ''));
                    card.append(heading);
                    if (!language) return card;
                    const prompt = el('div','','fq-translate');
                    card.append(prompt);
                    function ready(message,extra) {
                        const restore = prompt.contains(document.activeElement);
                        prompt.remove();
                        const {controls,options} = questionContent(card,heading,message,extra,language,copy);
                        readers.set(slot,addQuestionReader(box,controls,message.primary,language,preferences,options));
                        if (slot === 'reading') original.open = false;
                        refresh();
                        if (restore) trigger.focus({preventScroll:true});
                    }
                    if (code === 'en') {
                        ready(source,originalExtra);
                        return card;
                    }
                    // Include the unmasked source in the in-memory key. Only masked text leaves the page.
                    const key = JSON.stringify([data.context,ids,source,originalExtra,code]);
                    if (translations.has(key)) {
                        const saved = translations.get(key);
                        ready(saved,saved.extra);
                        return card;
                    }

                    const masked = translationRequest(source,checks,originalExtra);
                    const params = {language:code,message:masked.message};
                    if (data.concerns?.length) params.selected_concerns = ids;
                    if (slot === 'recipient' && code === languages.recommended && !languages.saved) {
                        const reason = el('small',languages.reason,'fq-language-reason');
                        reason.id = 'fq-recommendation';
                        reason.hidden = true;
                        const advice = action(language.name+' suggested',() => {
                            reason.hidden = !reason.hidden;
                            advice.setAttribute('aria-expanded',String(!reason.hidden));
                        },'fq-link fq-suggested');
                        advice.insertAdjacentHTML('afterbegin',recipeEditSvgIcon('sparkles'));
                        advice.title = languages.reason;
                        advice.setAttribute('aria-controls',reason.id);
                        advice.setAttribute('aria-expanded','false');
                        prompt.append(advice,reason);
                    }
                    const line = el('span','','fq-translation-state');
                    line.setAttribute('role','status');
                    const allowance = el('small','New translations use your AI allowance.');
                    allowance.id = 'fq-allowance-'+slot;
                    let retryLookup = false;
                    const translate = action('Translate to '+language.name,()=>load(!retryLookup),'fq-translate-button');
                    translate.setAttribute('aria-describedby',allowance.id);
                    prompt.append(line,translate,allowance);
                    async function load(billable) {
                        if (generation !== version || !box.open || (billable && translate.disabled)) return;
                        const focused = translate === document.activeElement;
                        translate.disabled = translate.hidden = allowance.hidden = true;
                        line.classList.remove('fq-error');
                        const task = translationTask(key,params,masked,billable);
                        prompt.append(task.cancel);
                        line.textContent = task.billable ? 'Translating to '+language.name+'…' : 'Checking saved translations…';
                        if (focused) trigger.focus({preventScroll:true});
                        try {
                            const result = await task.promise;
                            if (generation !== version || !box.open) return;
                            if (result) {
                                ready(result,result.extra);
                                if (task.billable && !editing && !scanner)
                                    show(language.name+' translation ready. Check names and restrictions before sharing.');
                                return;
                            }
                            line.textContent = '';
                            retryLookup = false;
                            translate.textContent = 'Translate to '+language.name;
                        } catch (error) {
                            if (generation !== version || !box.open) return;
                            line.classList.add('fq-error');
                            line.textContent = error.message || 'Translation unavailable. Check your connection.';
                            retryLookup = !task.billable;
                            translate.textContent = retryLookup ? 'Check saved translations again' : 'Retry translation to '+language.name;
                        }
                        translate.disabled = translate.hidden = false;
                        allowance.hidden = retryLookup;
                    }
                    load(false);
                    return card;
                }
                const reading = cardFor('reading',readingCode,expanded ? recipientCode : null);
                const recipient = cardFor('recipient',recipientCode,readingCode);
                refresh();
                if (swapped && expanded) pair.append(recipient,switcher,reading);
                else pair.append(reading,switcher,recipient);
                questions.replaceChildren(pair,original);
                if (outdated) questions.prepend(el('small','Previous AI suggestion is out of date. Showing the updated local question.'));
                const why = details('Why ask?');
                why.append(el('p',current.reason));
                reviewDetails(why,report);
                questions.append(why);
                const buttons = el('div','','fq-actions');
                buttons.append(action(generated || outdated ? 'Regenerate with AI' : 'Generate with AI',() => run(async () => {
                    const options = {refresh:generated};
                    if (report.concerns?.length) options.selected_concerns = checks.map(c => c.id);
                    const result = await ai('generate',options);
                    current = result.result;
                    generated = true;
                    outdated = false;
                    draw();
                    viewport.scrollTop = 0;
                    return result.cached ? 'Reused a saved question.' : 'Review the wording before sharing.';
                },'Preparing questions…'),'fq-primary-btn'),
                window.foodLabelScanner.cameraButton(action('Scan Label',() => scan(report.items[0]))),
                action('Record answer',() => edit(report.items[0])));
                questions.append(buttons);
                const focusTarget = focus === 'swap' ? swap : focus === 'toggle' ? toggle : selectors[focus];
                if (focusTarget) {
                    focusTarget.focus({preventScroll:true});
                    focusTarget.scrollIntoView({block:'nearest'});
                }
            }
            if (current) {
                main.append(questions);
                draw();
                if (report.custom) {
                    const custom = field(main,'Include custom matching terms',input('checkbox'),payload.custom);
                    inspectOnChange(custom,'custom');
                }
                main.append(privacy,el('small',(report.enabled ? '' : 'Automatic assessment is off. ') +
                    'AI actions use your allowance. Nothing is sent to the recipient.'));
                const sharing = details('What will AI receive?');
                sharing.append(el('p','Translation sends only the questions, with private terms hidden. Generate sends the details below.'),
                    disclosure);
                main.append(sharing);
            } else main.append(el('p','No selected ingredients need a question.'));
            for (const item of report.items) {
                if (!item.history.length) continue;
                const history = details(item.name+' · Recorded answers ('+item.history.length+')');
                for (const record of item.history) {
                    const entry = el('div','','fq-record');
                    entry.append(el('strong',[record.business,record.location,record.date].filter(Boolean).join(' · ')),
                        el('small',[record.scan?'Scanned product label':sources[record.source],record.complete?'Complete':'Partial',record.expired?'Expired · Recheck':''].filter(Boolean).join(' · ')));
                    if (record.scan) {
                        entry.append(el('strong',record.product));
                        const text = details('Label text · '+record.facts.length+' reviewed details');
                        text.append(el('p',record.answer));
                        entry.append(text);
                    } else {
                        entry.append(el('p',record.answer));
                        if (record.original && record.original !== record.answer) entry.append(el('small','Original response · '+record.original));
                        for (const fact of record.facts) entry.append(el('div',kinds[fact.kind]+' · '+fact.value+' · '+fact.origin));
                    }
                    const buttons = el('div','','fq-actions');
                    buttons.append(record.scan ? action('Review label',() => scan(item,record)) :
                        action('Edit answer',() => edit(item,record)),action(record.scan?'Delete scan':'Delete answer',() => {
                        if (!confirm('Remove this answer and its evidence from Food Review?')) return;
                        run(async () => {
                            const updated = await request('delete',{target:item.key,id:record.id,revision:record.revision,confirm:true});
                            changed = true;
                            render(updated);
                            return 'Answer deleted.';
                        });
                    }));
                    entry.append(buttons);
                    history.append(entry);
                }
                main.append(history);
            }
        }
        function scan(item, record={}, mode='', draft={}) {
            stopReaders();
            const previous = [...main.childNodes], heading = title.textContent, pos = viewport.scrollTop;
            const trigger = document.activeElement, restoreDraft = editing;
            const back = () => {
                scanner?.dispose();
                scanner = null;
                title.textContent = heading;
                main.replaceChildren(...previous);
                viewport.scrollTop = pos;
                trigger?.focus({preventScroll:true});
                show('');
            };
            title.textContent = 'Scan product label';
            show('');
            main.replaceChildren();
            viewport.scrollTop = 0;
            scanner = window.foodLabelScanner.mount({
                el,action,field,input,select,details,main,viewport,show,run,ai,request,back,
                report,item,record,mode,draft,restoreDraft,
                saved(updated) {
                    changed = true;
                    back();
                    if (restoreDraft) {
                        report = updated;
                        draft.saved();
                    } else render(updated);
                }
            });
        }
        function edit(item, record={}) {
            clearCards();
            editing = true;
            title.textContent = record.id ? 'Edit answer' : 'Record answer';
            show('');
            main.replaceChildren();
            viewport.scrollTop = 0;
            const target = field(main,'Applies to',select(Object.fromEntries(report.items.map(r =>
                [r.key,r.name+(r.alternative?' (alternative)':'')]))),item.key);
            target.disabled = !!record.id;
            const scope = payload.url ? 'this recipe and ingredient' : payload.draft ?
                'this unsaved draft only' : 'this private master record only';
            main.append(el('small','Applies to '+scope+'. Recheck after 90 days. Use a distinct product name for brand-specific information.'));
            const fields = el('div','','fq-fields');
            const business = field(fields,'Source or business',input(),record.business || report.business);
            const location = field(fields,'Location (optional)',input('text',200),record.location || report.location);
            const product = field(fields,'Product or brand (optional)',input(),record.product);
            const source = field(fields,'Heard from',select(sources),record.source || 'staff');
            const today = new Date();
            const localDate = new Date(today.getTime()-today.getTimezoneOffset()*60000).toISOString().slice(0,10);
            const date = field(fields,'Answer date',input('date'),record.date || localDate);
            date.max = localDate;
            const complete = field(fields,'Complete response',input('checkbox'),record.complete);
            main.append(fields);
            let scanSaved = false;
            const label = el('section','','fq-label-entry');
            const tools = el('div','','fq-actions');
            const hint = el('small','Scan packaging as separate evidence alongside this answer.');
            const openLabel = mode => scan(report.items.find(row => row.key === target.value),{},mode,{
                business:business.value,location:location.value,product:product.value,date:date.value,
                saved() {
                    scanSaved = true;
                    confirmReview.checked = false;
                    hint.textContent = 'Label saved separately. Your response is still a draft.';
                }
            });
            tools.append(window.foodLabelScanner.cameraButton(action('Take Photo',() => openLabel('camera'))),
                action('Upload Image',() => openLabel('upload')));
            label.append(el('strong','Product Label'),tools,hint);
            main.append(label);
            const answer = field(main,'Original response',input('textarea',4000),record.answer);
            answer.rows = 3;
            const notes = field(main,'Private notes (optional)',input('textarea',1000),record.notes);
            notes.rows = 2;
            const rows = el('section','','fq-facts');
            const remaining = el('div');
            let analysis = null;
            function factRow(fact={}, accepted=false) {
                const line = el('div','','fq-fact');
                const check = field(line,'Accept this detail',input('checkbox'),accepted);
                const kind = field(line,'Finding',select(kinds),fact.kind || 'contains');
                const value = field(line,'Component or detail',input('text',100),fact.value);
                const quote = field(line,'Exact words from the response',input('text',500),fact.quote || answer.value.slice(0,500));
                line.append(action('Remove',() => line.remove()));
                line.fact = () => check.checked ? {kind:kind.value,value:value.value.trim(),quote:quote.value.trim()} : null;
                rows.append(line);
            }
            for (const fact of record.facts || []) factRow(fact,true);
            const reset = () => {
                if (rows.childElementCount || analysis) show('Response changed. Review the details again.');
                confirmReview.checked = false;
                analysis = null;
                rows.replaceChildren();
                remaining.replaceChildren();
            };
            target.onchange = answer.oninput = reset;
            const analyze = action('Analyze answer with AI',() => {
                if (!answer.value.trim()) return show('Enter the response first.',true);
                if (rows.childElementCount && !confirm('Replace the details below with new suggestions for review?')) return;
                run(async () => {
                    const result = await ai('analyze',{target:target.value,answer:answer.value.trim()});
                    reset();
                    analysis = result.job;
                    for (const fact of result.result.facts) factRow(fact);
                    if (result.result.remaining.length) {
                        remaining.append(el('strong','Still to ask'));
                        for (const question of result.result.remaining) remaining.append(el('p',question));
                    }
                    rows.scrollIntoView({block:'nearest'});
                    return 'Only checked details will be used.';
                },'Reading the response…');
            });
            main.append(el('small','Analysis sends only the ingredient name and response to AI and uses your allowance. Remove personal details first.'),
                analyze,el('strong','Review disclosed information'),
                el('small','Check each fact against the original response. Only accept exclusions the source explicitly confirmed. Unchecked details are ignored.'),
                rows,action('Add detail manually',() => factRow()),remaining);
            const confirmReview = field(main,'I reviewed the source and selected details.',input('checkbox'));
            main.addEventListener('input',event => {
                if (!scanner && event.target !== confirmReview) confirmReview.checked = false;
            },{signal:editListeners().signal});
            const buttons = el('div','','fq-actions');
            buttons.append(action('Save and recheck', () => {
                if (!business.value.trim() || !date.value || !answer.value.trim() || !confirmReview.checked)
                    return show('Enter a source, date and response, then confirm your review.',true);
                const facts = [...rows.children].map(r => r.fact()).filter(Boolean);
                if (facts.some(f => !f.value || !f.quote || !answer.value.trim().includes(f.quote)))
                    return show('Check each detail and quote its exact wording.',true);
                run(async () => {
                    const updated = await request('save',{id:record.id,revision:record.revision,analysis,
                        target:target.value,confirm:true,business:business.value,location:location.value,product:product.value,
                        date:date.value,source:source.value,complete:complete.checked,answer:answer.value,notes:notes.value,facts});
                    changed = true;
                    render(updated);
                    return 'Saved and rechecked.';
                },'Rechecking food rules…');
            },'fq-primary-btn'), action('Back',() => { show(''); render(report,!scanSaved); }));
            main.append(buttons);
            answer.focus({preventScroll:true});
        }
        let editController;
        function editListeners() {
            editController?.abort();
            editController = new AbortController();
            return editController;
        }
        box.addEventListener('cancel', event => {
            if (scanner) {
                event.preventDefault();
                if (!busy) scanner.back();
                return;
            }
            if (editing && !busy) {
                event.preventDefault();
                show('');
                render(report,!report.changed);
            }
        });
        run(inspect);
    }
    return {button,draftId,checkLabel,checkStatus,checkAction,waitForResult,scanReader};
})();
