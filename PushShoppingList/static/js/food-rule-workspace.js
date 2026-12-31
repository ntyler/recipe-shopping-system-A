// Private, read-only view of an existing preview. No network or AI on open.
const statuses = {
    confirmed_conflict:['Confirmed conflict','×','red'], possible_conflict:['Possible conflict','!','amber'],
    insufficient_information:['Insufficient information','?','gray'],
    no_evident_conflict:['No evident conflict','✓','green'],
    preference_met:['Preference met','★','blue'], preference_not_met:['Preference not met','−','blue'],
    preference_unverified:['Preference unverified','☆','blue'], not_applicable:['Not applicable','–','gray'],
    pending:['Pending','…','gray'], processing:['Processing','↻','blue'],
    retry_required:['Retry required','↻','gray'], failed:['Check failed','!','gray']
};
export const attention = c => ['confirmed_conflict','possible_conflict'].includes(c.status);
const incomplete = c => c.processing !== 'completed';
const pref = c => c.category === 'prefer';
const unique = values => [...new Set(values.filter(Boolean))];
const words = value => String(value).replaceAll('_',' ');
const qty = r => [r.quantity, Number(r.quantity)>1 && /^(piece|cup|tablespoon|teaspoon|pound|ounce)$/i.test(r.unit)
    ? r.unit+'s' : r.unit].filter(Boolean).join(' ');
const count = (rows, status) => rows.filter(c => c.status === status).length;
const concern = c => c.potential?.[0] || c.matched_terms?.[0] || c.label;
const name = r => r.ingredient.charAt(0).toUpperCase() + r.ingredient.slice(1);
function el(tag, cls='', text='') {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    n.textContent = text;
    return n;
}
function btn(label, fn, cls='') {
    const b = el('button',cls,label);
    b.type = 'button';
    b.onclick = fn;
    return b;
}
function marker(status, label=true) {
    const [text, symbol, tone] = Object.hasOwn(statuses,status) ? statuses[status] : statuses.insufficient_information;
    const wrap = el('span','fra-mark '+tone);
    wrap.title = text;
    const icon = el('span','fra-symbol',symbol);
    icon.setAttribute('aria-hidden','true');
    wrap.append(icon);
    if (label) wrap.append(text);
    return wrap;
}
function worst(cells) {
    const checks = cells.filter(c => !pref(c));
    return ['confirmed_conflict','possible_conflict','insufficient_information'].find(s => count(checks,s)) ||
        checks.find(incomplete)?.processing || (count(checks,'no_evident_conflict') ? 'no_evident_conflict' : 'not_applicable');
}

const ruleList = new Intl.ListFormat('en');
const cleanName = value => typeof value === 'string' ? value.trim().replace(/\s+/g,' ') : '';
function summaryRule(check) {
    // The label describes the rule even when a scan or a requirement changes
    // the verdict. A match alone is not proof of what the ingredient contains.
    const terms = check.status === 'possible_conflict' ? check.potential : check.matched_terms;
    const label = cleanName(check.label) || (Array.isArray(terms) && terms.map(cleanName).find(Boolean));
    if (!label) return {};
    const restriction = check.category === 'avoid' && label.match(/^(?:no|avoid) ([\p{L}\p{N} -]+)$/iu);
    if (restriction && !/\b(?:or|and|if|unless|except|when|with|without|than)\b/i.test(restriction[1])) {
        return {name:restriction[1].replace(/^[A-Z](?=[a-z])/,s=>s.toLowerCase()), restriction:true};
    }
    return {name:'“'+label+'”'};
}

function summarySubject(rules, limit, kind='rule') {
    const n = rules.length;
    const names = rules.map(r=>r.name).filter(Boolean).sort((a,b)=>a.localeCompare(b,'en')).slice(0,limit);
    if (!names.length) return (n===1?'one':n)+' food '+kind+(n===1?'':'s');
    const more = n-names.length;
    if (more) {
        names.push(more+' additional food '+kind+(more===1?'':'s'));
        return ruleList.format(names);
    }
    if (rules.every(r=>r.restriction)) kind = 'restriction';
    return 'your '+ruleList.format(names)+' '+kind+(n===1?'':'s');
}

function summaryProgress(row, checks, matrix) {
    const hasState = states => states.includes(row?.composition_state) ||
        checks.some(c=>states.includes(c?.processing) || states.includes(c?.status));
    if (hasState(['failed','retry_required','unavailable','stale']))
        return {status:'failed',text:'Some checks could not be completed.'};
    if (hasState(['pending','processing']))
        return {status:'pending',text:'Some checks are still pending.'};
    if (!checks.length || checks.length !== matrix?.rules || row.composition_state==='missing' ||
        checks.some(c=>!c || incomplete(c) || !Object.hasOwn(statuses,c.status)))
        return {status:'insufficient_information',text:'The assessment is incomplete.'};
}

// Summarize the current row on every detail render, never by ingredient name.
// Processing state is separate from the local findings shown in the cards.
export function ingredientSummary(row, matrix) {
    const checks = Array.isArray(row?.checks) ? row.checks : [];
    const result = (status,text) => ({status,text});
    if (!checks.length && matrix?.rules === 0) return result('not_applicable','No active food rules for this selection.');
    const groups = {};
    const seen = new Set();
    for (const status of ['confirmed_conflict','possible_conflict','insufficient_information',
        'preference_not_met','preference_unverified']) {
        const group = [];
        checks.forEach((c,i)=>{
            if (c?.status !== status) return;
            const rule = summaryRule(c);
            // The matrix key identifies equivalent rules by category and terms.
            const key = matrix?.columns?.[i]?.key || (rule.name && c.category+'|'+rule.name.toLowerCase()) || i;
            if (seen.has(key)) return;
            seen.add(key);
            group.push(rule);
        });
        groups[status] = group;
    }
    const problem = summaryProgress(row,checks,matrix);
    const {confirmed_conflict:confirmed, possible_conflict:possible} = groups;
    const conflict = (lead,rules,limit) => lead+' conflict'+(rules.length===1?'':'s')+' with '+summarySubject(rules,limit)+'.';
    if (confirmed.length) {
        const first = conflict('Confirmed',confirmed,possible.length ? 2 : 3);
        const next = possible.length ? conflict('Possible',possible,3-Math.min(2,confirmed.length)) : problem?.text;
        return result('confirmed_conflict',next ? first+' '+next : first);
    }
    if (possible.length) {
        const next = problem?.text || (possible.every(r=>r.restriction) && possible.length<=3
            ? 'Check the product label to verify.' : 'Review the findings below.');
        return result('possible_conflict',conflict('Possible',possible,3)+' '+next);
    }
    if (groups.insufficient_information.length) {
        const text = 'More information is needed to check '+summarySubject(groups.insufficient_information,3)+'.';
        return result('insufficient_information',problem ? text+' '+problem.text : text);
    }
    if (problem) return problem;
    if (matrix.configuration_conflicts?.length)
        return result('insufficient_information','Your food rules conflict with each other. Review your active rules.');
    if (groups.preference_not_met.length)
        return result('preference_not_met','This ingredient does not meet '+summarySubject(groups.preference_not_met,3,'preference')+'.');
    if (groups.preference_unverified.length)
        return result('preference_unverified','Unable to verify '+summarySubject(groups.preference_unverified,3,'preference')+'.');
    if (checks.every(c=>c.status==='not_applicable'))
        return result('not_applicable','No food rules apply to this ingredient.');
    return result('no_evident_conflict','No conflicts identified with your active food rules.');
}

export function assessShield(shield, hint, matrix) {
    const {summary:{statuses:s,states,affected,ingredients,total}} = matrix;
    const failed = (states.failed||0)+(states.retry_required||0);
    const composition = matrix.summary.composition_failed;
    const busy = states.processing || states.pending;
    const kind = s.confirmed_conflict ? 'conflict' : s.possible_conflict ? 'review' : busy ? 'checking'
        : !total || failed || composition || s.insufficient_information || matrix.configuration_conflicts.length ||
          !s.no_evident_conflict ? 'unchecked' : 'clear';
    const icon = {conflict:'shield-x',review:'shield-alert',clear:'shield-check'}[kind] || 'shield';
    shield.dataset.status = kind;
    shield.dataset.icon = icon;
    shield.innerHTML = recipeEditSvgIcon(icon);
    if (affected) shield.append(el('b','food-review-count',affected));
    if (failed || composition || busy) shield.append(el('span','fra-tech',failed || composition ? '↻' : '…'));
    const summary = ['Food Rule Assessment · '+matrix.scope, affected+' of '+ingredients+' ingredients require review',
        (s.confirmed_conflict||0)+' confirmed · '+(s.possible_conflict||0)+' possible conflicts',
        (states.completed||0)+' of '+total+' checks completed', failed && failed+' checks require retry',
        composition && composition+' composition checks incomplete',
        matrix.configuration_conflicts.length && 'Conflicting rules need review'].filter(Boolean).join('\n');
    hint.textContent = summary;
    shield.setAttribute('aria-label',summary.replaceAll('\n',', '));
}
// The full matrix and Ingredient Checks still report every result. Only
// actionable findings need a marker beside the ingredient in the checklist.
function previewWarning(row) {
    for (const status of ['confirmed_conflict','possible_conflict','insufficient_information']) {
        if (row.checks.some(c => c.status === status)) return status;
    }
    if (row.composition_state === 'failed') return 'failed';
    const failure = row.checks.find(c => c.processing === 'failed' || c.processing === 'retry_required');
    if (failure) return failure.processing;
    if (row.checks.some(c => c.status === 'preference_not_met')) return 'preference_not_met';
}
// Only the checklist copy is consolidated. Keep each matrix row intact for
// product checks, edits and the evidence shown in the assessment dialog.
function warningLines(rows) {
    const lines = [];
    const seenTerms = new Set(), seenRules = new Set();
    for (const status of ['confirmed_conflict','possible_conflict']) {
        const terms = [];
        let source;
        for (const row of rows) {
            for (const check of row.checks) {
                if (check.status !== status) continue;
                const matches = status === 'confirmed_conflict' ? check.matched_terms : check.potential;
                const names = Array.isArray(matches) ? matches.map(cleanName).filter(Boolean) : [];
                // A rule can match different substances across products. Keep
                // distinct matches but don't repeat a rule-only fallback.
                if (!names.length && seenRules.has(check.rule_id)) continue;
                if (check.rule_id) seenRules.add(check.rule_id);
                if (!names.length) names.push(cleanName(check.label) || statuses[status][0]);
                for (const term of names) {
                    const key = term.toLowerCase();
                    if (seenTerms.has(key)) continue;
                    seenTerms.add(key);
                    source ||= row;
                    terms.push(term);
                }
            }
        }
        if (!terms.length) continue;
        const lead = status === 'confirmed_conflict' ? 'Conflict' : 'Verify';
        lines.push({status, source, text:lead+' · '+terms.join(', ')});
    }
    return lines;
}

export function rowAction(rows, open) {
    const lines = warningLines(rows);
    const row = lines[0]?.source || rows[0];
    const status = lines[0]?.status || previewWarning(row);
    if (!status) return null;
    const b = btn('', event => {
        event.stopPropagation();
        event.preventDefault();
        open(row,b,{sources:rows});
    }, 'fra-row-action' + (lines.length ? ' actionable' : ''));
    b.append(marker(status,false));
    if (lines.length) {
        const copy = el('span','fra-warning-copy');
        for (const line of lines) copy.append(el('span',statuses[line.status][2],line.text));
        b.append(copy);
    }
    if (status === 'confirmed_conflict') b.dataset.severity = 'conflict';
    else if (lines.length || row.composition_state === 'failed' ||
        row.checks.some(c=>c.status==='preference_not_met')) b.dataset.severity = 'review';
    b.title = 'Food rule details for '+row.ingredient+' · '+(lines.map(line=>line.text).join(' · ') || statuses[status][0]);
    b.setAttribute('aria-haspopup','dialog');
    b.setAttribute('aria-label',b.title);
    return b;
}
function metrics(cells) {
    const grid = el('div','fra-metrics');
    for (const [s,title] of [['confirmed_conflict','Confirmed conflicts'],['possible_conflict','Possible conflicts'],
        ['no_evident_conflict','No evident conflict'],['preference_unverified','Unverified preferences']]) {
        const card = el('div');
        card.append(marker(s,false),el('strong','',count(cells,s)),el('span','',title));
        grid.append(card);
    }
    return grid;
}
const coverage = {
    assessed:'AI assessed', off:'AI off', local_only:'Local only', missing:'Not assessed by AI',
    stale:'Expired', failed:'Unavailable', unavailable:'Unavailable', pending:'Pending'
};
function cellInfo(c) {
    const card = el('article','fra-card');
    const h = el('div','fra-card-title');
    h.append(el('strong','',c.label),el('small','',c.category),marker(c.status));
    if (incomplete(c)) h.append(marker(c.processing));
    card.append(h,el('p','',c.explanation));
    if (c.original_status && c.original_status!==c.status)
        card.append(el('small','fra-muted','Original assessment · '+c.original_explanation));
    for (const result of c.package_findings || []) {
        card.append(el('strong','',result.product),marker(result.status),el('p','',result.reason));
        for (const citation of result.citations) {
            const link = el('a','fra-link','“'+citation.quote+'” · View photo');
            link.href = '/api/food_rules/labels/'+encodeURIComponent(citation.photo);
            link.target = '_blank';
            link.rel = 'noopener';
            card.append(link);
        }
    }
    const evidence = unique([c.evidence, !c.generic && c.chain?.join(' → '), c.provenance,
        c.excluded_by_precaution && 'Excluded by precaution. Check the current label.']);
    card.append(el('div','fra-muted',[c.method,...evidence.filter(v=>!c.explanation.includes(v))].join(' · ')));
    const ai = c.ai;
    if (ai) {
        const date = ai.checked && new Date(ai.checked*1000).toLocaleString();
        card.append(el('small','fra-coverage',[coverage[ai.coverage],date,ai.decision ||
            (ai.reason && !c.explanation.includes(ai.reason) && 'Unverified AI suggestion · '+ai.reason)]
            .filter(Boolean).join(' · ')));
    }
    for (const value of unique(c.verification)) card.append(el('p','fra-verify',value));
    return card;
}
function section(container, label, cells, open) {
    if (!cells.length) return;
    const group = el('details','fra-group');
    group.open = open;
    group.append(el('summary','',label+' ('+cells.length+')'),...cells.map(cellInfo));
    container.append(group);
}
function select(label, choices) {
    const input = el('select');
    input.setAttribute('aria-label',label);
    for (const [value,text] of choices) input.add(new Option(text,value));
    return input;
}

const actionHelp = {
    recheck: ['Apply all active rules using saved results and ingredient information.', 'free', 'No AI usage'],
    analyze: ['Reuse current results. Ask AI to fill in missing or outdated checks for eligible rules.',
        'partial', 'Uses your AI allowance as needed'],
    reassess: ['Run all eligible rule checks again, even if the results are current. Also refresh ingredient composition where needed.',
        'fresh', 'Uses your AI allowance'],
    composition: ['Ask AI what ingredients may contain, including additives and allergens. This skips individual AI rule checks.',
        'fresh', 'Uses your AI allowance'],
};

// Keep the tooltip outside the scrolling options menu, inside the modal.
function assessmentTooltips(box) {
    let current, timer;
    function hide() {
        clearTimeout(timer);
        if (!current) return;
        current.tip.hidden = true;
        current.info.setAttribute('aria-expanded','false');
        current = null;
    }
    function show(group, tip, info, pinned=false) {
        hide();
        if (!box.open || !group.getClientRects().length) return;
        current = {tip,info,pinned};
        info.setAttribute('aria-expanded','true');
        tip.hidden = false;
        const anchor = group.getBoundingClientRect();
        const bounds = box.getBoundingClientRect();
        const x = anchor.left - bounds.left - box.clientLeft;
        const y = anchor.top - bounds.top - box.clientTop;
        const gap = 8, w = tip.offsetWidth, h = tip.offsetHeight;
        const beside = group.closest('.fra-menu') && x > w + 36;
        const top = beside ? y + (anchor.height-h)/2 :
            y + anchor.height + h + gap*2 <= box.clientHeight ? y + anchor.height + gap : y - h - gap;
        const left = beside ? x - w - 26 : x + (anchor.width-w)/2;
        tip.style.left = Math.max(gap,Math.min(left,box.clientWidth-w-gap))+'px';
        tip.style.top = Math.max(gap,Math.min(top,box.clientHeight-h-gap))+'px';
    }
    // Repeated Escape presses can produce a non-cancelable dialog cancel
    // event. Handle the key before the browser attempts to close the dialog.
    box.addEventListener('keydown',event=>{
        if (event.key==='Escape' && current) {
            event.preventDefault();
            hide();
        }
    });
    box.addEventListener('cancel',event=>{
        if (current) event.preventDefault();
        hide();
    });
    box.addEventListener('click',event=>{
        if (!event.target.closest('.fra-help-trigger')) hide();
    },true);
    box.addEventListener('scroll',hide,true);
    window.addEventListener('resize',hide);
    box.addEventListener('close',()=>{
        hide();
        window.removeEventListener('resize',hide);
    },{once:true});

    return (action,key)=>{
        const [description,usage,label] = actionHelp[key];
        const title = action.textContent.replace(/^↻\s*/, '');
        const group = el('span','fra-command');
        const tip = el('div','fra-action-tip');
        tip.id = 'fra-help-'+key;
        tip.setAttribute('role','tooltip');
        tip.hidden = true;
        const heading = el('strong','',title);
        heading.setAttribute('aria-hidden','true');
        tip.append(heading,el('span','',description),el('span','fra-usage '+usage,label));
        box.append(tip);
        action.setAttribute('aria-describedby',tip.id);

        // A separate tap target lets touch users read help without starting work.
        const info = btn('',()=>{
            if (current?.tip===tip && current.pinned) hide();
            else show(group,tip,info,true);
        },'fra-help-trigger');
        info.innerHTML = recipeEditSvgIcon('info');
        info.setAttribute('aria-label','About '+title);
        info.setAttribute('aria-controls',tip.id);
        info.setAttribute('aria-expanded','false');
        info.setAttribute('aria-describedby',tip.id);
        group.append(action,info);
        action.addEventListener('focus',()=>{
            if (action.matches(':focus-visible')) show(group,tip,info);
        });
        group.addEventListener('focusout',hide);
        group.onpointerenter = event=>{
            if (event.pointerType!=='mouse' || current?.pinned) return;
            clearTimeout(timer);
            if (current?.tip!==tip) timer = setTimeout(()=>show(group,tip,info),400);
        };
        group.onpointerleave = tip.onpointerleave = event=>{
            if (event.pointerType!=='mouse' || current?.pinned || action.matches(':focus-visible')) return;
            clearTimeout(timer);
            timer = setTimeout(hide,160);
        };
        tip.onpointerenter = ()=>clearTimeout(timer);
        return group;
    };
}

export const packageCameraIcon = '<svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M3 6h4l2-3h6l2 3h4a1 1 0 0 1 1 1v12H2V7Z"/><circle cx="12" cy="12" r="4"/></svg>';

export function openAssessment({actions, title, aiInferred, focus, sources, recheck, origin, question, edit, reminders, productScan}) {
    const {report,message} = actions;
    const {matrix,enabled,eligible,ingredients} = report;
    const alternatives = matrix.rows.filter(r=>r.alternative || r.nested);
    const rows = matrix.rows.filter(r => !r.nested && !r.alternative);
    const all = rows.flatMap(r => r.checks);
    const {states,affected,total} = matrix.summary;
    const box = el('dialog','fra');
    box.setAttribute('aria-labelledby','fra-heading');
    const head = el('header','fra-head');
    const titleBlock = el('div','fra-title');
    const h = el('h2','','Food Rule Assessment');
    h.id = 'fra-heading';
    const sub = el('div','fra-context');
    sub.append(el('strong','',title));
    if (aiInferred && safeStorageGet(localStorage,'food-rules.hide-ai-inferred-badge.' + recipeFavoriteSyncScope()) === '0') {
        sub.append(el('span','fra-inferred','AI-inferred'));
    }
    sub.append(el('span','','Shopping for · '+matrix.scope));
    titleBlock.append(h,sub);
    const controls = el('div','fra-actions');
    const close = btn('×',() => box.close(),'fra-close');
    close.setAttribute('aria-label','Close assessment');
    const withHelp = assessmentTooltips(box);
    const local = btn('↻  Recheck',()=>{box.close();recheck();},'fra-recheck');
    controls.append(withHelp(local,'recheck'));
    const scan = productScan && matrix.product_version && matrix.rows.some(r=>r.position);
    function scanner(row, viewResults=false) {
        const button = btn(viewResults ? 'View results' : row ? 'Check product' : 'Scan products', async () => {
            try {
                const {openScanner} = await import('./package-scanner.js');
                if (box.open) openScanner({box, matrix, row, button, viewResults, ...productScan,
                    refresh:async ()=>{
                        const scroll = main.scrollTop;
                        const label = button.getAttribute('aria-label');
                        box.close();
                        const next = await recheck();
                        if (!next?.open) return;
                        const list = next.querySelector('.fra-main');
                        if (list) list.scrollTop=scroll;
                        const buttons = [...next.querySelectorAll('.pkg-launch')];
                        const target = buttons.find(b=>b.getAttribute('aria-label')===label);
                        if (target?.getClientRects().length) target.focus({preventScroll:true});
                    }});
            } catch {
                message.textContent = 'Product scanner unavailable. Refresh and try again.';
            }
        }, 'pkg-launch');
        if (viewResults) {
            button.classList.add('pkg-view');
            button.setAttribute('aria-label','View results for '+name(row));
            return button;
        }
        button.insertAdjacentHTML('afterbegin',packageCameraIcon);
        if (row) button.setAttribute('aria-label','Check product for '+name(row));
        return button;
    }
    function scanTools(row) {
        if (!row.products?.length) return scanner(row);
        const tools=el('div','pkg-tools');
        tools.append(scanner(row,true),scanner(row));
        return tools;
    }
    const bulkScan = scan && scanner(null);
    if (bulkScan) controls.append(bulkScan);
    const canAnalyze = enabled && eligible && ingredients.length;
    if (canAnalyze) controls.append(withHelp(btn('Analyze with AI',()=>actions.analyze(),'fra-analyze'),'analyze'));
    const more = el('details','fra-more-actions');
    const toggle = el('summary','','•••');
    toggle.setAttribute('aria-label','More assessment options');
    toggle.title='More assessment options';
    const menu = el('div','fra-menu');
    menu.append(el('strong','','AI coverage'),el('small','',
        (matrix.counts.assessed||0)+' of '+matrix.eligible_pairs+' eligible rule checks · '+eligible+
        (eligible===1?' eligible rule':' eligible rules')),
        el('small','',ingredients.filter(i=>i.state==='complete').length+' of '+ingredients.length+
            ' ingredient compositions assessed by AI'),
        el('small','','Includes alternatives and components. Local checks cover all active rules.'));
    const breakdown = Object.entries(matrix.counts).filter(([,n])=>n)
        .map(([key,n])=>n+' '+coverage[key]).join(' · ');
    if (breakdown) menu.append(el('small','',breakdown));
    const option = (name,run,help)=>{
        const action = btn(name,()=>{
            more.open=false;
            toggle.focus({preventScroll:true});
            run();
        });
        menu.append(help ? withHelp(action,help) : action);
    };
    if (enabled && ingredients.length) {
        if (eligible) option('Reassess all with AI',actions.refreshRules,'reassess');
        if (actions.hasMissing) option('Check missing composition',actions.missingComposition);
        option('Refresh ingredient composition',actions.refreshComposition,'composition');
    } else if (!enabled) menu.append(el('small','','AI is off. Local checks remain available.'));
    menu.append(window.ingredientAssessments.settingsLink());
    more.append(toggle,menu);
    box.addEventListener('click',event=>{ if (!more.contains(event.target)) more.open=false; });
    more.addEventListener('focusout',event=>{
        if (event.relatedTarget && !more.contains(event.relatedTarget)) more.open=false;
    });
    controls.append(more,close);
    head.append(titleBlock,controls);
    const info = el('div','fra-info');
    const time = new Date(matrix.checked*1000);
    info.append(el('span','',rows.length+' ingredients · '+matrix.rules+' active rules · '+total+' checks'),
        el('span','',(states.completed||0)+' of '+total+' checks completed'),
        el('time','','Last assessed '+time.toLocaleString(undefined,{dateStyle:'short',timeStyle:'short'})));
    const nav = el('div','fra-nav');
    nav.setAttribute('role','group');
    nav.setAttribute('aria-label','Assessment views');
    const main = el('div','fra-main');
    const detail = el('div','fra-detail');
    detail.hidden = true;
    const tech = el('div','fra-notice');
    tech.setAttribute('role','status');
    const failed = (states.retry_required||0)+(states.failed||0);
    if (failed) {
        tech.append(el('strong','',failed+' checks require retry'),el('span','',matrix.failures.join(' ') || 'Some technical checks are unavailable.'));
        if (canAnalyze) tech.append(btn('Retry incomplete checks',()=>actions.analyze(true)));
        else tech.append(el('span','',enabled ? 'Review AI eligibility in settings.' : 'AI is off. Local evidence is still shown.'));
    }
    if (states.processing) tech.append(el('span','',states.processing+' AI checks in progress'));
    if (matrix.summary.composition_failed) tech.append(el('span','',
        matrix.summary.composition_failed+' composition checks incomplete. See More assessment options.'));
    if (states.pending) tech.append(el('span','',states.pending+' checks awaiting AI review'));
    for (const issue of matrix.configuration_conflicts) tech.append(el('span','',issue));
    tech.hidden = !tech.childElementCount;
    box.append(head,info,tech,message,nav,main,detail);
    let previous, back, active;
    function showDetail(row,cell) {
        previous = document.activeElement;
        main.hidden = nav.hidden = tech.hidden = true;
        detail.hidden = false;
        back = btn('‹  Back to '+(active || 'overview'), goBack,'fra-link');
        const complete = row.checks.filter(c=>!incomplete(c)).length;
        const heading = el('h3','',name(row));
        const {status,text} = ingredientSummary(row,matrix);
        const summary = el('p','fra-ingredient-summary');
        summary.id = 'fra-ingredient-summary';
        heading.setAttribute('aria-describedby',summary.id);
        summary.append(marker(status,false),el('span','',text));
        detail.replaceChildren(back,heading,summary,el('div','fra-muted',
            [row.alternative && 'Alternative',row.nested && row.path,qty(row),
                complete+' of '+row.checks.length+' checks completed'].filter(Boolean).join(' · ')));
        if (sources?.length > 1 && sources.includes(row)) {
            const label = el('label','fra-source','Ingredient source');
            const select = el('select');
            for (const [i,source] of sources.entries()) {
                const status = previewWarning(source);
                const option = el('option','',[i+1+' of '+sources.length,qty(source),name(source),
                    status && statuses[status][0]].filter(Boolean).join(' · '));
                option.selected = source === row;
                select.append(option);
            }
            select.onchange = () => {
                showDetail(sources[select.selectedIndex]);
                detail.querySelector('.fra-source select').focus({preventScroll:true});
            };
            label.append(select);
            detail.append(label);
        }
        const tools = el('div','fra-detail-tools');
        if (scan && (row.position || row.package_parent)) tools.append(scanTools(row));
        if (row.position) {
            tools.append(question(row),btn('Edit & explore alternatives',()=>{box.close();edit(row);}));
        }
        const composition = ingredients.find(i=>i.name===row.normalized && i.decision_scope===row.decision_scope);
        if (tools.childElementCount) detail.append(tools);
        if (composition) {
            const item = actions.composition(composition);
            item.className = 'fra-composition';
            item.querySelector('summary').prepend('Ingredient composition · ');
            detail.append(item);
        }
        const shopping = unique(reminders(row).map(c=>c.label));
        if (shopping.length) detail.append(el('p','fra-verify','When shopping · '+shopping.join(', ')));
        if (cell) {
            detail.append(cellInfo(cell),btn('View all checks for this ingredient',()=>{
                const target = previous;
                showDetail(row);
                previous = target;
            }));
        } else {
            detail.append(metrics(row.checks));
            for (const [key,label] of [['confirmed_conflict','Confirmed conflicts'],['possible_conflict','Possible conflicts'],
                ['insufficient_information','Insufficient information'],['prefer','Preferences'],
                ['no_evident_conflict','No evident conflict'],['not_applicable','Not applicable']]) {
                section(detail,label,row.checks.filter(c=>!incomplete(c) && (key==='prefer'?pref(c):c.status===key)),
                    ['confirmed_conflict','possible_conflict','insufficient_information'].includes(key));
            }
            section(detail,'Incomplete assessments',row.checks.filter(incomplete),true);
        }
        detail.scrollTop = 0;
        back.focus({preventScroll:true});
    }
    function goBack() {
        detail.hidden = true;
        main.hidden = nav.hidden = false;
        tech.hidden = !tech.childElementCount;
        (previous?.isConnected && previous !== box ? previous : nav.firstChild).focus({preventScroll:true});
    }
    function overview() {
        const intro = el('div','fra-overview-title');
        intro.append(el('strong','',affected+' of '+rows.length+' ingredients require review'));
        const unknown = matrix.summary.statuses.insufficient_information;
        if (unknown) intro.append(btn(unknown+' checks need more information ›',
            ()=>nav.lastChild.click(),'fra-link'));
        const grid = el('div','fra-overview');
        const headings = el('div','fra-overview-head');
        for (const title of ['Ingredient','Avoidance assessment','Potential concerns','Preferences','']) headings.append(el('span','',title));
        grid.append(headings);
        for (const r of rows) {
            const line = btn('',()=>showDetail(r),'fra-overview-row');
            const nameBlock = el('span','fra-name',name(r));
            if (qty(r)) nameBlock.append(el('small','',qty(r)));
            const concerns = unique(r.checks.filter(attention).map(concern));
            const preferences = r.checks.filter(pref).map(c=>c.label+' · '+statuses[c.status][0].replace('Preference ',''));
            line.append(nameBlock,marker(worst(r.checks)),el('span','fra-concerns',concerns.join(', ')),
                el('span','fra-pref',preferences.join(' · ')||'—'),el('span','fra-link','Details  ›'));
            if (r.products) nameBlock.append(el('small','pkg-count',r.products.join(' · ')),el('small','fra-muted',r.product_summary));
            if (scan && r.position) {
                grid.classList.add('pkg-enabled');
                const wrapper = el('div','pkg-row');
                wrapper.append(line,scanTools(r));
                grid.append(wrapper);
            } else grid.append(line);
        }
        main.append(metrics(all),intro,grid);
        if (!matrix.rules) main.append(el('p','fra-empty','No active food rules for this selection.'));
        if (alternatives.length) {
            const group = el('details','fra-group fra-alternatives');
            group.append(el('summary','','Alternatives & components ('+alternatives.length+')'));
            for (const r of alternatives) {
                const line = btn('',()=>showDetail(r),'fra-issue');
                line.append(marker(worst(r.checks)),[r.path,name(r),r.alternative?'Alternative':'Component']
                    .filter(Boolean).join(' · '));
                if (scan && (r.position || r.package_parent)) {
                    const wrapper=el('div','pkg-row');
                    wrapper.append(line,scanTools(r));
                    group.append(wrapper);
                } else group.append(line);
            }
            main.append(group);
        }
    }
    function comparison() {
        const tools = el('div','fra-filters');
        const grid = el('div','fra-scroll');
        const legend = el('div','fra-legend');
        const status = select('Assessment status',[['','All statuses'],...Object.entries(statuses).map(([k,v])=>[k,v[0]])]);
        const type = select('Rule type',[['','All rule types'],['avoid','Avoid'],['review','Review'],['prefer','Prefer'],['require','Require']]);
        function search(label) {
            const input = el('input');
            input.type='search';
            input.placeholder=label;
            input.setAttribute('aria-label',label);
            return input;
        }
        const a = search('Search ingredients'), b = search('Search rules');
        function toggle(label,checked=false) {
            const wrap = el('label');
            const input = el('input');
            input.type='checkbox';
            input.checked=checked;
            wrap.append(input,label);
            tools.append(wrap);
            return input;
        }
        tools.append(a,b,status,type);
        const onlyRows=toggle('Affected ingredients'), onlyCols=toggle('Rules needing attention'), prefs=toggle('Preferences',true);
        const result = el('small');
        result.setAttribute('aria-live','polite');
        tools.append(btn('Reset',()=>{
            a.value=b.value=status.value=type.value='';
            onlyRows.checked=onlyCols.checked=false;
            prefs.checked=true;
            draw();
        },'fra-link'),result);
        for (const key of Object.keys(statuses)) {
            if (all.some(c => c.status===key || c.processing===key)) legend.append(marker(key));
        }
        function draw() {
            const match = c => !status.value || c.status===status.value || c.processing===status.value;
            const table = el('table','fra-table');
            const thead = table.createTHead().insertRow();
            const body = table.createTBody();
            const searched = rows.filter(r=>name(r).toLowerCase().includes(a.value.toLowerCase()));
            const columns = matrix.columns.map((col,i)=>({...col,i})).filter(col =>
                col.label.toLowerCase().includes(b.value.toLowerCase()) && (prefs.checked || col.category!=='prefer') &&
                (!type.value || col.category===type.value) &&
                searched.some(r=>match(r.checks[col.i]) && (!onlyCols.checked || attention(r.checks[col.i]) ||
                    incomplete(r.checks[col.i]) || r.checks[col.i].status==='insufficient_information')))
                .sort((x,y)=>x.group.localeCompare(y.group)||x.i-y.i);
            thead.append(el('th','','Ingredient'));
            for (const col of columns) {
                const th = el('th');
                th.scope = 'col';
                th.title = col.label+' · '+col.category+' · '+col.group;
                th.append(el('small','',col.group),el('span','',col.label));
                thead.append(th);
            }
            for (const r of searched) {
                if (!columns.some(col=>match(r.checks[col.i]) && (!onlyRows.checked || attention(r.checks[col.i])))) continue;
                const tr = body.insertRow();
                const th = el('th');
                th.scope='row';
                th.append(btn(name(r),()=>showDetail(r),'fra-link'));
                tr.append(th);
                for (const {i} of columns) {
                    const cell = r.checks[i];
                    const control = btn('',()=>showDetail(r,cell),'fra-cell');
                    if (!incomplete(cell) || attention(cell)) control.append(marker(cell.status,false));
                    if (incomplete(cell)) control.append(marker(cell.processing,false));
                    control.title = cell.explanation;
                    control.setAttribute('aria-label',[name(r),cell.label,statuses[cell.status][0],
                        incomplete(cell) && words(cell.processing),cell.explanation].filter(Boolean).join(' · '));
                    if (!match(cell)) control.classList.add('fra-dim');
                    tr.insertCell().append(control);
                }
            }
            result.textContent=body.rows.length+' ingredients · '+columns.length+' rules';
            grid.replaceChildren(body.rows.length?table:el('p','fra-empty','No matching checks. Try resetting filters.'));
        }
        tools.addEventListener('input',draw);
        main.append(tools,legend,grid);
        draw();
    }
    function verification() {
        const filter = select('Verification filter',[['','All verification needs'],['confirmed_conflict','Confirmed conflicts'],
            ['possible_conflict','Possible conflicts'],['insufficient_information','Missing information'],
            ['prefer','Preferences'],['incomplete','Incomplete checks']]);
        const body = el('div');
        function draw() {
            body.replaceChildren();
            for (const [label, matches] of [['Avoidance & requirements',c=>!pref(c) && (attention(c)||c.status==='insufficient_information')],
                ['Preferences',c=>pref(c)&&c.status!=='preference_met'],['Incomplete checks',incomplete]]) {
                const list = el('div','fra-verifications');
                for (const r of rows) {
                    const cells = r.checks.filter(c=>matches(c) && (!filter.value ||
                        (filter.value==='incomplete' ? label==='Incomplete checks' :
                            label!=='Incomplete checks' && (c.status===filter.value || c.category===filter.value))));
                    if (!cells.length) continue;
                    const group = el('article','fra-card');
                    group.append(btn(name(r)+'  ›',()=>showDetail(r),'fra-link'));
                    const missing = cells.filter(c=>c.status==='insufficient_information');
                    const many = label!=='Incomplete checks' && missing.length>2;
                    for (const c of cells) {
                        if (many && c.status==='insufficient_information') continue;
                        const line = btn('',()=>showDetail(r,c),'fra-issue');
                        line.append(marker(label==='Incomplete checks'?c.processing:c.status),c.label);
                        group.append(line);
                    }
                    if (label!=='Incomplete checks') {
                        for (const note of unique(cells.filter(c=>!many || c.status!=='insufficient_information')
                            .flatMap(c=>c.verification))) group.append(el('p','fra-verify',note));
                        if (many) {
                            const more = el('details','fra-more');
                            more.append(el('summary','',missing.length+' checks need composition details'));
                            for (const c of missing) more.append(btn(c.label+' · '+c.verification.join(' '),
                                ()=>showDetail(r,c),'fra-issue'));
                            group.append(more);
                        }
                    }
                    list.append(group);
                }
                if (list.childElementCount) body.append(el('h3','',label),list);
            }
            const reviewed = matrix.rows.filter(r=>r.products?.length);
            if (!filter.value && reviewed.length) {
                const products = el('div','fra-verifications');
                for (const row of reviewed) {
                    const card = el('article','fra-card');
                    card.append(btn(name(row)+'  ›',()=>showDetail(row),'fra-link'),
                        el('p','',row.products.join(' · ')),el('p','fra-muted',row.product_summary));
                    if (scan) card.append(scanner(row,true));
                    products.append(card);
                }
                body.append(el('h3','','Reviewed products'),products);
            }
            if (!body.childElementCount) body.append(el('p','fra-empty','No checks require this action.'));
        }
        const controls = el('div','fra-detail-tools');
        controls.append(filter);
        if (rows.length) controls.append(question());
        main.append(controls,body);
        filter.onchange=draw;
        draw();
    }
    for (const [label,render] of [['Overview',overview],['Comparison Matrix',comparison],['Verification Details',verification]]) {
        const tab = btn(label,()=>{
            active = label;
            for (const b of nav.children) b.setAttribute('aria-pressed',String(b===tab));
            main.replaceChildren();
            main.scrollTop = 0;
            main.classList.toggle('is-matrix',render===comparison);
            render();
        });
        nav.append(tab);
    }
    box.onkeydown = e=>{ e.stopPropagation(); };
    box.oncancel = e=>{
        if (e.defaultPrevented) return;
        if (more.open) { e.preventDefault(); more.open=false; toggle.focus(); }
        else if (!detail.hidden) { e.preventDefault(); goBack(); }
    };
    box.onclose = ()=>{
        box.remove();
        if (origin?.isConnected && !document.querySelector('.fra[open]')) origin.focus({preventScroll:true});
    };
    document.body.append(box);
    nav.firstChild.click();
    box.showModal();
    if (scan && productScan.reviewId && focus?.scan_links?.some(item=>item.id===productScan.reviewId)) {
        scanner(focus,true).click();
    } else if (bulkScan && productScan.scanNow) bulkScan.click();
    else if (focus) showDetail(focus);
    else nav.firstChild.focus({preventScroll:true});
    return box;
}
