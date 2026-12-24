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
    const delay = ms => new Promise(resolve => setTimeout(resolve,ms));

    // Keep preferences on this device, scoped to the signed-in viewer. Never store question text.
    const viewer = document.currentScript?.dataset.viewerUserId;
    function speechPreferences() {
        const key = 'food-question-speech:' + viewer + ':';
        let storage;
        try { if (viewer) storage = window.localStorage; } catch { /* Private browsing */ }
        const read = name => storage && safeStorageGet(storage,key + name);
        const write = (name,value) => { if (storage) safeStorageSet(storage,key + name,value); };
        const voices = new Map();
        return {
            autoShare:read('auto-share') === '1',
            setAutoShare(enabled) {
                this.autoShare = enabled;
                write('auto-share',enabled ? '1' : '0');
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
    function questionOptions(heading,message,extra,copy) {
        const panel = el('dialog','','fq-menu');
        panel.id = 'fq-question-options';
        const title = el('strong','More options');
        title.id = panel.id + '-title';
        panel.setAttribute('aria-labelledby',title.id);
        const top = el('div','','fq-line');
        const close = action('',() => panel.close(),'fq-icon-button');
        close.innerHTML = recipeEditSvgIcon('x');
        close.setAttribute('aria-label','Close options');
        top.append(title,close);
        panel.append(top);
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
        panel.addEventListener('click',event => {
            if (event.target !== panel) return;
            const rect = panel.getBoundingClientRect();
            if (event.clientX < rect.left || event.clientX > rect.right ||
                event.clientY < rect.top || event.clientY > rect.bottom) panel.close();
        });
        return {settings,open,close() { if (panel.open) panel.close(); }};
    }

    let stopCurrentReading;
    function addQuestionReader(box, controls, text, language, speechOptions, options) {
        const controller = new AbortController();
        const {signal} = controller;
        const button = action('', toggle, 'fq-read fq-primary-btn');
        const voiceNote = el('div');
        options.settings.append(voiceNote);
        const picker = field(options.settings,'Voice on this device',select({}));
        const autoShare = field(options.settings,'Auto-share',input('checkbox'),speechOptions.autoShare);
        const shareHelp = el('div','When enabled, Read aloud prefers online voices and sends the question, including private terms, to your browser’s speech provider without asking again. This choice applies to all languages on this device.');
        shareHelp.id = 'fq-auto-share-help';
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
            button.append(active ? started ? 'Stop' : 'Starting…' : 'Read aloud');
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
            stop();
            update();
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

    function languagePicker(settings, languages, initial, choose) {
        const group = el('div','','fq-language');
        const heading = el('div','','fq-language-heading');
        const label = el('label','Language');
        const menu = el('select');
        label.htmlFor = menu.id = 'fq-language';
        const hint = el('small','','fq-language-hint');
        hint.id = 'fq-language-hint';
        const reason = el('small',languages.reason,'fq-language-reason');
        reason.id = 'fq-language-reason';
        const suggested = languages.options.find(item => item.code === languages.recommended);
        const advice = action('',() => {
            reason.hidden = !reason.hidden;
            advice.setAttribute('aria-expanded',String(!reason.hidden));
        },'fq-language-action');
        if (suggested) {
            advice.textContent = '✦ ' + suggested.name + ' suggested';
            advice.title = languages.reason;
            advice.setAttribute('aria-controls',reason.id);
            advice.setAttribute('aria-describedby',reason.id);
        }
        const reset = action('Reset',() => {
            menu.value = 'en';
            menu.focus({preventScroll:true});
            choose(null);
        },'fq-language-action');
        reset.title = 'Forget the saved language for this restaurant';
        reset.setAttribute('aria-label',reset.title);
        const saved = el('span','','fq-language-saved');
        saved.append('Saved · ',reset);
        heading.append(label,advice,saved);
        for (const item of languages.options) {
            const text = item.code === 'en' ? 'English (Original)' : item.name+' ('+item.label+')';
            menu.append(new Option(text,item.code));
        }
        menu.value = initial;
        function refresh() {
            saved.hidden = !languages.saved;
            advice.hidden = !!languages.saved || !suggested;
            reason.hidden = true;
            advice.setAttribute('aria-expanded','false');
            for (const option of menu.options) {
                const marked = !advice.hidden && option.value === suggested.code;
                option.text = (marked ? '✦ ' : '') + option.text.replace(/^✦ /,'');
            }
            hint.textContent = 'New translations use your AI allowance.';
            menu.setAttribute('aria-describedby',hint.id + (advice.hidden ? '' : ' '+reason.id));
        }
        menu.onchange = () => choose(menu.value);
        group.append(heading,menu);
        settings.append(group,hint,reason);
        refresh();
        return refresh;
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
        let reader, translation, scanner, languageCode = 'en';
        let preferenceWrites = Promise.resolve();
        const translations = new Map();
        const speechOptions = speechPreferences();
        let selected = new Set(), outdated=false;
        const chosen = () => (report.concerns || []).filter(c => selected.has(c.id));
        const invalidate = () => box.close();
        const channel = window.BroadcastChannel && new BroadcastChannel('pantry-food-rules');
        channel?.addEventListener('message',invalidate);
        window.addEventListener('pantry-food-rules',invalidate);
        box.onclose = () => {
            scanner?.dispose();
            translation?.abort();
            reader?.dispose();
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
            reader?.stop();
            return post({...payload,action,context:report?.context,...extra});
        };
        async function inspect() {
            translation?.abort();
            const data = await request('inspect');
            if (box.open) render(data);
        }
        async function ai(type, extra, signal, upload) {
            let data = upload ? await upload({...payload,context:report.context,action:type,consent:true,...extra})
                : await request(type,{consent:true,...extra});
            const job = data.job;
            let stop, cancelled = false;
            if (signal?.aborted || !box.open) throw Error('Request cancelled.');
            if (data.status !== 'completed') {
                stop = action('Cancel request', async () => {
                    stop.disabled = true;
                    try {
                        await window.ingredientAssessments.request({},'/api/jobs/'+encodeURIComponent(job)+'/cancel');
                        cancelled = true;
                    } catch (err) { show(err.message,true); stop.disabled = false; }
                });
                foot.insertBefore(stop,foot.lastChild);
                signal?.addEventListener('abort',() => stop.remove(),{once:true});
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
                stop?.remove();
            }
        }
        function copy(value) {
            return run(async () => {
                await navigator.clipboard.writeText(value);
                return 'Copied to clipboard.';
            },'Copying…');
        }
        function render(data, preserve=false) {
            translation?.abort();
            reader?.dispose();
            reader = null;
            const sameItem = preserve || (data.selection_scope && report?.selection_scope === data.selection_scope && !data.changed);
            if (!sameItem) selected = new Set(data.selected_concerns || []);
            report = data;
            editing = false;
            if (!preserve) {
                outdated = sameItem && (generated || outdated);
                current = localMessage(report,chosen());
                generated = false;
                languageCode = report.languages.saved || 'en';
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
            who.onchange = () => { payload.recipient = who.value; run(inspect); };
            const languages = report.languages;
            const byCode = Object.fromEntries(languages.options.map(item => [item.code,item]));
            const refreshLanguage = current && languagePicker(settings,languages,languageCode,code => {
                languageCode = code || 'en';
                show('');
                draw(true);
                if (!languages.remember) return;
                const change = {...payload,action:'language',context:report.context,language:code};
                // Serialize writes so a slower earlier selection cannot overwrite a later one.
                preferenceWrites = preferenceWrites.then(() => post(change)).then(result => {
                    languages.saved = result.saved;
                    refreshLanguage();
                }).catch(() => {
                    if (box.open && report === data) show('Could not save the restaurant language.',true);
                });
            });
            if (payload.whole) {
                const alt = field(settings,'Include alternatives',input('checkbox'),payload.include_alternatives);
                alt.onchange = () => { payload.include_alternatives = alt.checked; run(inspect); };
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
            function draw(translate=false) {
                translation?.abort();
                reader?.dispose();
                const checks = chosen();
                disclosure.textContent = JSON.stringify(sharedDetails(report,checks),null,2);
                const local = checks.filter(c => !c.shareable && c.wording);
                privacy.hidden = !local.length;
                privacy.textContent = 'Private terms stay out of AI requests and remain in English. Copied text may include them.';
                const originalExtra = extraChecks(current,checks);
                const target = byCode[languageCode];
                const ids = checks.map(c => c.id);
                const key = JSON.stringify([report.context,ids,current,originalExtra,languageCode]);
                const translated = translations.get(key);
                const message = translated || current;
                const language = translated ? target : byCode.en;
                const extra = translated ? translated.extra : originalExtra;
                function localized(tag,text,cls) {
                    const node = el(tag,text,cls);
                    node.lang = language.tag;
                    node.dir = language.direction;
                    return node;
                }
                const primary = el('div','','fq-primary');
                const heading = el('div','','fq-question-heading');
                heading.append(el('small', (generated ? 'AI suggestion' : 'Local suggestion') + ' · ' + language.label));
                const options = questionOptions(heading,message,extra,copy);
                primary.append(heading,localized('p',message.primary));
                if (extra) primary.append(localized('div',extra,'fq-additional'));
                const controls = el('div','','fq-reader');
                reader = addQuestionReader(box,controls,message.primary,language,speechOptions,options);
                primary.append(controls);
                questions.replaceChildren(primary);
                if (outdated) questions.prepend(el('small','Previous AI suggestion is out of date. Showing the updated local question.'));
                if (message.followups.length) {
                    const more = details('Follow-up questions (' + message.followups.length + ')');
                    message.followups.forEach((q,i) => {
                        const line = el('div','','fq-line');
                        const btn = action('Copy',() => copy(q));
                        btn.setAttribute('aria-label','Copy follow-up ' + (i+1));
                        line.append(localized('span',q),btn);
                        more.append(line);
                    });
                    questions.append(more);
                }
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
                if (target.code !== 'en' && !translated) {
                    const masked = translationRequest(current,checks,originalExtra);
                    const params = {language:target.code,message:masked.message};
                    if (report.concerns?.length) params.selected_concerns = ids;
                    translation = new AbortController();
                    loadTranslation(translation.signal,translate,target,key,masked,params);
                }
            }
            async function loadTranslation(signal, translate, target, key, masked, params) {
                const line = el('div','','fq-translation');
                line.setAttribute('role','status');
                const retry = action('Translate to '+target.name+' · AI',() => draw(true));
                // Keep progress and retry controls readable while the old question is inactive.
                questions.before(line);
                signal.addEventListener('abort',() => {
                    line.remove();
                    questions.inert = false;
                },{once:true});
                questions.inert = true;
                line.textContent = translate ? 'Translating to '+target.name+'…' : 'Checking saved translations…';
                try {
                    // Keyboard navigation may briefly select several languages. Only submit the last one.
                    if (translate) await delay(300);
                    if (signal.aborted) return;
                    const result = translate ? await ai('translate',params,signal)
                        : await request('translate',{...params,cache_only:true});
                    if (signal.aborted || !box.open) return;
                    if (result.status === 'missing') {
                        line.replaceChildren('Showing the English original.',retry);
                        return;
                    }
                    translations.set(key,masked.restore(result.result));
                    draw();
                    show(target.name+' translation ready. Check names and restrictions before sharing.');
                } catch (error) {
                    if (signal.aborted || !box.open) return;
                    line.replaceChildren('Showing the English original.',retry);
                    show(error.message || 'Could not translate this question.',true);
                } finally {
                    if (!signal.aborted) questions.inert = false;
                }
            }
            if (current) {
                main.append(questions);
                draw();
                if (report.custom) {
                    const custom = field(main,'Include custom matching terms',input('checkbox'),payload.custom);
                    custom.onchange = () => { payload.custom=custom.checked; run(inspect); };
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
            reader?.stop();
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
            translation?.abort();
            reader?.dispose();
            reader = null;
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
    return {button,draftId,checkLabel,checkStatus,checkAction};
})();
