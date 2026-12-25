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
const attention = c => ['confirmed_conflict','possible_conflict'].includes(c.status);
const incomplete = c => c.processing !== 'completed';
const pref = c => c.category === 'prefer';
const unique = values => [...new Set(values.filter(Boolean))];
const words = value => String(value).replaceAll('_',' ');
const qty = r => [r.quantity, Number(r.quantity)>1 && /^(piece|cup|tablespoon|teaspoon|pound|ounce)$/i.test(r.unit)
    ? r.unit+'s' : r.unit].filter(Boolean).join(' ');
const count = (rows, status) => rows.filter(c => c.status === status).length;
const concern = c => c.potential[0] || c.matched_terms[0] || c.label;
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
    const [text, symbol, tone] = statuses[status];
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
    shield.removeAttribute('data-local-only');
    shield.removeAttribute('aria-expanded');
    shield.removeAttribute('aria-controls');
    shield.setAttribute('aria-haspopup','dialog');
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
export function rowAction(row, open) {
    const issues = row.checks.filter(attention);
    const status = worst(row.checks);
    const terms = unique(issues.map(concern));
    const text = (status === 'confirmed_conflict' ? 'Conflict' : 'Verify') + ' · ' +
        terms.slice(0,3).join(', ') + (terms.length>3 ? ' and '+(terms.length-3)+' more' : '');
    const b = btn('', event => {
        event.stopPropagation();
        event.preventDefault();
        open(row,b);
    }, 'fra-row-action' + (issues.length ? ' actionable' : ''));
    b.append(marker(status,false));
    if (issues.length) b.append(text);
    b.title = 'Food rule details for '+row.ingredient+' · '+(issues.length ? text : statuses[status][0]);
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
function cellInfo(c) {
    const card = el('article','fra-card');
    const h = el('div','fra-card-title');
    h.append(el('strong','',c.label),el('small','',c.category),marker(c.status));
    if (incomplete(c)) h.append(marker(c.processing));
    card.append(h,el('p','',c.explanation));
    const evidence = unique([c.evidence, !c.generic && c.chain?.join(' → ')]);
    card.append(el('div','fra-muted',c.method+' · '+evidence.filter(v => !c.explanation.includes(v)).join(' · ')));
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

export function openAssessment({matrix, title, focus, recheck, retry, analyze, origin, review, settings}) {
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
    sub.append(el('strong','',title),el('span','','Shopping for · '+matrix.scope));
    titleBlock.append(h,sub);
    const actions = el('div','fra-actions');
    const close = btn('×',() => box.close(),'fra-close');
    close.setAttribute('aria-label','Close assessment');
    actions.append(btn('↻  Recheck',()=>{ box.close(); recheck(); }),close);
    head.append(titleBlock,actions);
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
        if (retry) tech.append(btn('Retry incomplete checks',async event=>{
            const b = event.currentTarget;
            b.disabled = true;
            b.textContent = 'Reviewing usage…';
            try { await retry(); }
            catch { tech.append(el('span','','Retry failed. Review AI settings and check again.')); }
            finally { b.disabled=false; b.textContent='Retry incomplete checks'; }
        }));
        else tech.append(el('span','','AI is off. Local evidence is still shown.'));
    }
    if (states.processing) tech.append(el('span','',states.processing+' AI checks in progress'));
    if (matrix.summary.composition_failed) {
        tech.append(el('span','',matrix.summary.composition_failed+' separate composition checks incomplete.'),
            btn('Composition settings',()=>{box.close();settings();}));
    }
    if (states.pending) {
        tech.append(el('span','',states.pending+' checks awaiting AI review'));
        if (analyze) tech.append(btn('Review AI usage',()=>{box.close(); analyze();}));
    }
    for (const issue of matrix.configuration_conflicts) tech.append(el('span','',issue));
    tech.hidden = !tech.childElementCount;
    box.append(head,info,tech,nav,main,detail);
    let previous, back, active;
    function showDetail(row,cell) {
        previous = document.activeElement;
        main.hidden = nav.hidden = tech.hidden = true;
        detail.hidden = false;
        back = btn('‹  Back to '+(active || 'overview'), goBack,'fra-link');
        const complete = row.checks.filter(c=>!incomplete(c)).length;
        detail.replaceChildren(back,el('h3','',name(row)),el('div','fra-muted',
            [qty(row), complete+' of '+row.checks.length+' checks completed'].filter(Boolean).join(' · ')));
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
        intro.append(el('strong','',affected+' of '+rows.length+' ingredients require review'),
            btn('Food Review tools ›',()=>{box.close();review();},'fra-link'));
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
            grid.append(line);
        }
        main.append(metrics(all),intro,grid);
        if (!matrix.rules) main.append(el('p','fra-empty','No active food rules for this selection.'));
        if (matrix.summary.statuses.insufficient_information) main.append(el('p','fra-muted',
            matrix.summary.statuses.insufficient_information+' checks have insufficient information. See Verification Details.'));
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
            if (!body.childElementCount) body.append(el('p','fra-empty','No checks require this action.'));
        }
        main.append(filter,body);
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
    box.oncancel = e=>{ if (!detail.hidden) { e.preventDefault(); goBack(); } };
    box.onclose = ()=>{
        box.remove();
        if (origin?.isConnected && !document.querySelector('.fra[open]')) origin.focus({preventScroll:true});
    };
    document.body.append(box);
    nav.firstChild.click();
    box.showModal();
    if (focus) showDetail(focus);
    else nav.firstChild.focus({preventScroll:true});
    return box;
}
