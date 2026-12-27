import {attention, assessShield, openAssessment, packageCameraIcon, rowAction} from './food-rule-workspace.js';

import {summarize as scanSummary} from './package-scanner.js';

// Food review belongs to a projection, never to a saved recipe or PDF.
function node(tag, text, className) {
    const el = document.createElement(tag);
    if (text) el.textContent = text;
    if (className) el.className = className;
    return el;
}

function button(text, click) {
    const el = node('button', text);
    el.type = 'button';
    el.onclick = click;
    return el;
}

const labels = {conflict:'Rule conflict', review:'Needs review', clear:'No conflict found'};
const {checkAction} = window.foodQuestions;
function explanation(issue, scope) {
    if (issue.generic) return 'Verify · ' + (issue.chain?.join(' → ') || 'Check ingredient composition.');
    if (issue.category === 'choice') return issue.label;
    const detail = [issue.label, issue.chain?.join(' → ') || (issue.term && 'Matched “' + issue.term + '”'),
        issue.profiles !== scope && issue.profiles];
    return checkAction(issue) + ' · ' + detail.filter(Boolean).join(' · ');
}

const warningIcon = '<svg aria-hidden="true" viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3 2 21h20L12 3Z"/><path d="M12 10v4m0 3v.2"/></svg>';

function reviewEntries(groups, data) {
    if (!data?.scope || data.error || groups.length !== data.groups?.length) return null;
    const entries = [];
    for (const [index, group] of groups.entries()) {
        for (const option of group.options) {
            const results = data.groups[index]?.[option.id];
            if (!Array.isArray(results) || results.length !== option.items.length) return null;
            const selected = option.id === group.selected_option_id;
            for (const [component, row] of results.entries()) {
                if (!row || !labels[row.status] || !Array.isArray(row.checks) || !Array.isArray(row.issues)) return null;
                entries.push({index, group, option, component, selected, row});
            }
        }
    }
    return entries;
}


export function createFoodReview(state, signal, initialSession) {
    const {page} = state;
    const productSession = initialSession || Array.from(crypto.getRandomValues(new Uint8Array(16)),
        b=>b.toString(16).padStart(2,'0')).join('');
    let contexts = new WeakMap();
    let section, list, scope, recipient, actions, workspace, pending, debounce;
    let entries = [], projecting = false, dirty = false, stale = false, detailed = false;
    let reopen = false, openWhenReady = false;
    function ask(entry, label, read) {
        return window.foodQuestions.button(() => ({
            url:state.url, title:state.model.title, cuisine:state.model.cuisine,
            culinary:{cuisine:state.model.cuisine, cooking_method:state.model.cooking_method},
            bundle:entry && entry.option.items.length > 1
                ? entry.option.items.map(item => item.ingredient) : undefined,
            method:(state.draft?.instructions || []).map?.(s => s.instruction || s).join(' '),
            whole:!entry, include_alternatives:!!entry,
            items:(entry ? [entry] : entries).map(e => ({
                item:read ? read() : e.row.question_item || e.option.items[e.component], alternative:!e.selected
            }))
        }), label, recipient, entry?.row.name);
    }

    // Match the exact component across the Quick Edit transition. Opening
    // the local editor never requests an AI suggestion.
    async function edit(row) {
        if (!state.quick) {
            const {startQuickEdit} = await import('./recipe-preview-edit.js');
            if (signal.aborted) return;
            if (!state.quick) await startQuickEdit(state);
        }
        if (signal.aborted || dirty || stale || !state.quick) return;
        if (recipePreviewCombined(state)) {
            detailed = true;
            syncRecipePreviewIngredientView(state);
        }
        const entry = entries.find(e=>e.assessed?.id===row.id);
        if (!entry?.pencil?.isConnected) return;
        const parent = entry.line.closest('details[data-preview-choice]');
        if (parent) parent.open = true;
        entry.context.focus = true;
        entry.pencil.click();
        entry.context.focus = false;
    }

    function show(focus, origin=shield, scanNow=false, reviewId=null) {
        if (signal.aborted) return;
        if (dirty || pending || projecting) {
            // A shield click during a refresh should open the new projection.
            // Never carry a stale ingredient reference across that refresh.
            if (!focus) openWhenReady = true;
            return;
        }
        openWhenReady = false;
        hint.hidden = true;
        workspace?.close();
        if (stale || !actions?.report.matrix?.summary) {
            const box = workspace = node('dialog','','fra-unavailable');
            box.setAttribute('aria-label','Food Rule Assessment');
            box.append(node('h2','Food Rule Assessment'),
                node('p',stale ? 'Couldn’t check food rules. Please retry.' : 'Sign in to view food rule assessments.'),
                button('Close',()=>box.close()));
            if (stale) box.append(button('Retry',async ()=>{
                box.close();
                if (state.projectionReady) await recheck(true);
                else await refreshIntegratedRecipePreview();
            }));
            box.onclose = ()=>{ box.remove(); origin.focus({preventScroll:true}); };
            document.body.append(box);
            box.showModal();
            return;
        }
        workspace = openAssessment({
            actions, title:state.model.title, focus, origin, edit,
            productScan:{session:productSession, preview:()=>recipePreviewRequest(state), scanNow, reviewId},
            reminders:row=>entries.find(e=>e.assessed===row)?.row.checks.filter(c=>c.shopping) || [],
            question:row=>ask(row && entries.find(e=>e.assessed===row),
                row ? 'Ask about this ingredient' : 'Generate questions for this recipe'),
            recheck:()=>recheck(true),
        });
    }
    const shield = button('', () => show());
    shield.className = 'food-review-toggle';
    shield.setAttribute('aria-haspopup','dialog');
    const hint = node('span', '', 'food-review-hint');
    hint.setAttribute('aria-hidden', 'true');
    shield.onkeydown = event => {
        if (event.key === 'Escape') {
            hint.hidden = true;
            event.stopPropagation();
        }
    };
    shield.onfocus = () => { hint.hidden = false; };
    shield.onpointerenter = event => {
        if (event.pointerType === 'mouse' && !shield.matches(':focus-visible')) hint.hidden = false;
    };

    // Summarize the same selected rows as assessment_matrix.finish. Keep every
    // rule, alternative, nested row and resolution action in the full workspace.
    const summary = node('section', '', 'reading-checks');
    summary.setAttribute('aria-label','Ingredient checks');
    const caption = node('strong');
    caption.setAttribute('role','status');
    const groups = node('div');
    const details = button('View details', () => {
        const links = scanLinks();
        if (links.length === 1) openLink(links[0]);
        else show(null,details);
    });
    function scanLinks() {
        if (signal.aborted || dirty || pending || projecting || stale) return [];
        return (actions?.report.matrix?.rows || []).flatMap(row => (row.scan_links || []).map((link,i) => {
            const findings = row.checks.map(c=>({status:c.package_findings?.[i]?.status || 'insufficient_information',
                after:c.status,processing:c.processing}));
            const {outcome,summary} = scanSummary({quality:link.quality,findings});
            return {...link, outcome, summary, target:row.id, ingredient:row.ingredient, scope,
                key:JSON.stringify([row.id,link.id,link.stamp]), open:openLink};
        }));
    }
    async function openLink(link, fallback=true) {
        await recheck();
        const current = scanLinks().find(x=>x.key===link.key);
        const row = actions?.report.matrix?.rows.find(r=>r.id===current?.target);
        if (row) show(row,details,false,current.id);
        else if (fallback && !signal.aborted) show(null,details);
        return !!row;
    }
    function notify() {
        document.dispatchEvent(new CustomEvent('shopping:scans',{detail:scanLinks()}));
    }
    signal.addEventListener('abort',notify,{once:true});
    details.setAttribute('aria-haspopup','dialog');
    const bulk = button('Bulk scan', () => show(null,bulk,true));
    bulk.className = 'reading-quick reading-bulk';
    bulk.insertAdjacentHTML('afterbegin',packageCameraIcon);
    bulk.setAttribute('aria-haspopup','dialog');
    bulk.hidden = true;
    summary.append(caption,groups,bulk,details);

    function summarize(matrix) {
        // A refresh can take several frames. Reserve the previous summary's
        // space until the winning projection restores the reading position.
        if (!matrix && summary.isConnected && (projecting || pending || dirty)) {
            if (summary.dataset.status !== 'checking') {
                summary.style.minHeight = summary.getBoundingClientRect().height + 'px';
            }
        } else summary.style.removeProperty('min-height');
        groups.replaceChildren();
        notify();
        const links = scanLinks();
        details.textContent = links.length === 1 ? 'View results' : 'View details';
        if (links.length === 1) groups.append(node('span',links[0].ingredient));
        summary.dataset.status = shield.dataset.status;
        bulk.disabled = !matrix;
        if (matrix) bulk.hidden = !matrix.product_version || !matrix.rows.some(r=>r.position);
        if (!matrix) {
            caption.textContent = hint.textContent;
            details.disabled = !!(projecting || pending || dirty);
            return;
        }
        details.disabled = false;
        const badge = shield.querySelector('.food-review-count');
        if (badge) badge.title = 'Ingredients with confirmed or possible conflicts';
        const selected = matrix.rows.filter(row=>!row.nested && !row.alternative);
        const types = new Map();
        let affected = 0;
        for (const row of selected) {
            const issues = new Set();
            if (row.composition_state === 'failed') issues.add('Composition incomplete');
            for (const check of row.checks) {
                if (check.status === 'confirmed_conflict') issues.add('Confirmed conflict');
                else if (check.status === 'possible_conflict') issues.add('Possible conflict');
                else if (check.status === 'preference_not_met') issues.add('Preference not met');
                else if (check.status === 'insufficient_information') issues.add('Insufficient information');
                else if (check.status === 'preference_unverified') issues.add('Unverified preference');
                else if (check.processing !== 'completed') issues.add('Incomplete checks');
            }
            if (issues.size) affected++;
            for (const type of issues) types.set(type,(types.get(type)||0)+1);
        }
        if (matrix.configuration_conflicts.length) types.set('Conflicting rules',matrix.configuration_conflicts.length);
        caption.textContent = 'Ingredient checks · ' + (affected ? affected + ' to review' :
            !matrix.summary.total ? 'Not assessed' : types.size ? 'Review rules' :
            shield.dataset.status === 'clear' ? 'No evident conflicts' : 'See assessment');
        if (types.size && summary.dataset.status !== 'conflict') summary.dataset.status = 'review';
        for (const [name,total] of types) {
            const label = node('span',name+' ('+total+')');
            if (name === 'Confirmed conflict' || name === 'Possible conflict') label.className='reading-conflict';
            groups.append(label);
        }
        summary.title = [matrix.scope,'Each ingredient is counted once in the total and may appear in several categories.'].filter(Boolean).join(' · ');
    }

    function syncShield() {
        const busy = projecting || pending || dirty;
        if (!busy && !stale && actions?.report.matrix?.summary) {
            assessShield(shield,hint,actions.report.matrix);
            summarize(actions.report.matrix);
            return;
        }
        shield.dataset.status = busy ? 'checking' : stale ? 'error' : 'unchecked';
        shield.innerHTML = recipeEditSvgIcon(stale && !busy ? 'shield-alert' : 'shield');
        hint.textContent = busy ? 'Checking ingredients…' : stale ? 'Food rule check failed. Retry' : 'Food Rule Assessment';
        shield.setAttribute('aria-label',hint.textContent);
        summarize(null);
    }

    function beforeProjection() {
        if (workspace?.open) workspace.close();
        pending?.abort();
        pending = null;
        clearTimeout(debounce);
        dirty = false;
        projecting = !state.projectionReady;
        if (projecting) syncShield();
    }

    function receive(data) {
        projecting = false;
        if (dirty || signal.aborted) return;
        const rows = reviewEntries(state.model.ingredient_groups, data);
        stale = !rows;
        entries = rows || [];
        scope = data?.scope;
        recipient = data?.recipient;
        actions = null;
        const report = data?.assessment;
        if (!rows || !report?.matrix?.summary) return;
        const byPosition = new Map(report.matrix.rows.filter(r=>r.position).map(r=>[JSON.stringify(r.position),r]));
        for (const entry of entries) {
            entry.assessed = byPosition.get(JSON.stringify([entry.index,entry.option.id,entry.component]));
        }
        const session = window.ingredientAssessments.session(report,
            ()=>!signal.aborted && actions===session && !dirty && !projecting && !pending,
            ()=>{ reopen = !!workspace?.open; });
        actions = session;
    }
    function clearRows() {
        contexts = new WeakMap();
        dismiss();
        section?.querySelectorAll('.fra-row-action,.fq-trigger,.food-choice-warning')
            .forEach(el=>el.remove());
        section?.querySelectorAll('[data-food-status]').forEach(el=>delete el.dataset.foodStatus);
    }
    function failedProjection() {
        projecting = dirty = false;
        stale = true;
        actions = null;
        entries = [];
        clearRows();
        syncShield();
        if (openWhenReady && !pending) show();
    }

    // A manual check and a profile change only update review decorations.
    // Never replace editor fields, draft selections, checkboxes or history.
    async function recheck(open=false, initialReview=null) {
        if (signal.aborted) return;
        if (!state.projectionReady) { dirty = true; return; }
        if (initialReview) {
            // A change of profile during first load invalidates this record.
            // decorate() schedules a fresh check for the new profile.
            projecting = false;
            if (dirty) return;
        } else beforeProjection();
        const request = pending = new AbortController();
        const previousEntries = entries;
        syncShield();
        try {
            let review;
            if (initialReview) {
                review = await initialReview;
            } else {
                const response = await fetch('/api/recipe_preview', {
                    method:'POST', headers:{'Content-Type':'application/json'}, signal:request.signal,
                    body:JSON.stringify({...recipePreviewRequest(state), include_food_review:true, product_session:productSession}),
                });
                const data = await response.json();
                if (!response.ok || !data.ok) throw Error();
                review = data.food_review;
            }
            if (request.signal.aborted) return;
            receive(review);
        } catch {
            if (request.signal.aborted) return;
            failedProjection();
        }
        pending = null;
        const restore = state.beginQuickRender?.();
        const previous = previousEntries.findIndex(entry=>entry.icon===document.activeElement);
        decorate(section,list);
        restore?.();
        if (open && !workspace?.open) show();
        else if (!workspace?.open && previous>=0) (entries[previous]?.icon || shield).focus({preventScroll:true});
        return workspace;
    }
    function rulesChanged() {
        workspace?.close();
        actions = scope = recipient = null;
        entries = [];
        clearRows();
        page.ownerDocument.querySelectorAll('dialog.quick-ingredient[open], dialog.quick-choices[open]')
            .forEach(editor => editor.dispatchEvent(new Event('ruleschanged')));
        pending?.abort();
        dirty = true;
        syncShield();
        clearTimeout(debounce);
        debounce = setTimeout(() => {
            const open = reopen;
            reopen = false;
            recheck(open);
        },120);
    }
    if (window.BroadcastChannel) {
        const channel = new BroadcastChannel('pantry-food-rules');
        channel.onmessage = rulesChanged;
        signal.addEventListener('abort', () => channel.close(), {once:true});
    }
    window.addEventListener('pantry-food-rules', rulesChanged, {signal});
    window.addEventListener('storage', event => {
        if (['ingredient-master-data-version','pantry-food-rules-version'].includes(event.key)) rulesChanged();
    }, {signal});
    signal.addEventListener('abort',beforeProjection,{once:true});

    // Keep the description outside labels and summaries. A shared floating
    // tooltip avoids clipping by the ingredient column and scroll containers.
    const tip = node('div', '', 'food-choice-tooltip');
    tip.setAttribute('role', 'tooltip');
    const dismiss = () => tip.remove();
    signal.addEventListener('abort', dismiss, {once:true});
    window.addEventListener('resize', dismiss, {signal});
    document.addEventListener('scroll', dismiss, {capture:true, signal});
    document.addEventListener('keydown', event => {
        if (event.key === 'Escape' && tip.isConnected) {
            event.stopPropagation();
            dismiss();
        }
    }, {capture:true, signal});

    function addWarning(parent, findings) {
        if (!parent || !findings.length) return;
        const conflict = findings.find(e=>e.assessed.checks.some(c=>c.status==='confirmed_conflict'));
        const first = conflict || findings[0];
        const info = !first.selected;
        const kind = info ? 'alternative' : conflict ? 'selected' : 'review';
        const title = info ? 'Alternative needs review' : conflict ? 'Confirmed conflict' : 'Possible conflict';
        const description = [scope,...findings.map(e=>e.row.name+' · '+
            e.assessed.checks.filter(attention).map(c=>c.label).join(', '))].join('\n');
        const icon = button('', event=>{
            event.stopPropagation();
            dismiss();
            show(first.assessed,icon);
        });
        icon.className = 'food-choice-warning';
        icon.dataset.kind = kind;
        icon.innerHTML = info ? recipeEditSvgIcon('info') : warningIcon;
        icon.setAttribute('aria-label', 'Show ' + title + ' · ' + description);
        const showTip = () => {
            tip.replaceChildren(node('strong', title), node('div', description));
            document.body.append(tip);
            const box = icon.getBoundingClientRect();
            const left = Math.min(box.left + (box.width - tip.offsetWidth)/2, innerWidth - tip.offsetWidth - 8);
            const top = box.bottom + 6 + tip.offsetHeight <= innerHeight - 8
                ? box.bottom + 6 : box.top - tip.offsetHeight - 6;
            tip.style.left = Math.max(8,left) + 'px';
            tip.style.top = Math.max(8,top) + 'px';
        };
        icon.onpointerenter = event => { if (event.pointerType === 'mouse') showTip(); };
        icon.onfocus = showTip;
        icon.onblur = icon.onpointerleave = dismiss;
        const tools = parent.querySelector(':scope > .quick-row-tools, :scope > .quick-bundle-heading > .quick-row-tools');
        if (tools && parent.matches('.recipe-preview-bundle')) {
            // Keep review and Swap independent, in the same order as the visible controls.
            parent.querySelector('details[data-preview-choice]').before(icon);
        } else if (tools) {
            icon.classList.add('quick-action');
            tools.prepend(icon);
        } else if (parent.matches('.recipe-preview-choice-option')) parent.prepend(icon);
        else parent.append(icon);
    }

    function decorateChoices(ul) {
        const byGroup = new Map(), totals = new Map();
        for (const entry of entries) {
            if (!entry.line || !entry.assessed?.checks.some(attention)) continue;
            const total = entry.line.closest('.recipe-preview-total');
            if (total && entry.selected) {
                if (!totals.has(total)) totals.set(total, []);
                totals.get(total).push(entry);
            }
            // Selected components already have an assessment. Mark only
            // concerns hidden inside an unselected Swap choice.
            if (entry.selected || !entry.group.is_choice) continue;
            const id = entry.group.requirement_id;
            if (!byGroup.has(id)) byGroup.set(id, []);
            byGroup.get(id).push(entry);
        }
        for (const details of ul.querySelectorAll('details[data-preview-choice]')) {
            addWarning(details.parentElement,byGroup.get(details.dataset.previewChoice) || []);
        }
        for (const [total, findings] of totals) addWarning(total, findings);
    }
    function decorate(container, rows) {
        section = container;
        list = rows;
        clearRows();
        const ul = section?.querySelector(':scope > ul');
        if (!ul) return;
        summary.prepend(shield,hint);
        const nav = page.querySelector('.reading-nav');
        const adjustments = page.querySelector('.reading-adjustments');
        if (adjustments?.parentElement === nav?.parentElement && adjustments) adjustments.after(summary);
        else nav?.before(summary);
        syncShield();
        if (dirty) {
            clearTimeout(debounce);
            debounce = setTimeout(() => recheck(), 120);
        }
        const byComponent = new Map(entries.map(entry => {
            entry.line = entry.icon = null;
            return [JSON.stringify([entry.group.requirement_id, entry.option.id, entry.component]), entry];
        }));
        // Match the actual component, even when several sources share a total.
        for (const line of ul.querySelectorAll('li[data-preview-requirement-id]')) {
            const {previewRequirementId, previewOptionId, previewComponent} = line.dataset;
            const entry = byComponent.get(JSON.stringify([previewRequirementId,previewOptionId,Number(previewComponent)]));
            if (!entry) continue;
            const {row, index} = entry;
            entry.line = line;
            const pencil = line.querySelector(':scope > .quick-row-tools > button');
            const ctx = {state, row, index, scope, focus:false};
            if (actions) ctx.ask = read => ask(entry, 'Ask about this ingredient', read);
            if (pencil) contexts.set(line.dataset.quickKind === 'component' ? line : list[index], ctx);
            entry.context = ctx;
            entry.pencil = pencil;
            const assessed = entry.assessed;
            if (!assessed) continue;
            const concern = assessed.checks.some(attention);
            if (assessed.checks.length) {
                const action = rowAction(assessed,show);
                if (state.quick) {
                    // Keep explanations aligned with the text, clear of the editing tools.
                    const text = line.querySelector('.recipe-task-text > span:nth-child(2), .recipe-preview-option-text > span:nth-child(2)');
                    const note = text?.querySelector('.recipe-ingredient-note');
                    if (note && !action.classList.contains('actionable')) note.before(action);
                    else (text || line).append(action);
                } else {
                    // Keep confirmed conflicts explicit. Compact markers retain the
                    // full accessible label and link to the same assessment.
                    if (!assessed.checks.some(c=>c.status==='confirmed_conflict') &&
                        action.lastChild?.nodeType === Node.TEXT_NODE) action.lastChild.remove();
                    line.append(action);
                }
                entry.icon = action;
                if (assessed.checks.some(c=>c.status==='confirmed_conflict')) line.dataset.foodStatus='conflict';
                else if (concern || assessed.composition_state === 'failed' ||
                    assessed.checks.some(c=>c.status==='preference_not_met')) line.dataset.foodStatus='review';
            }
            if (row.has_answers || concern || assessed.checks.some(c=>c.status==='insufficient_information')) {
                const question = ask(entry);
                if (pencil) pencil.before(question);
                else line.append(question);
            }
        }
        decorateChoices(ul);
        if (openWhenReady) show();
    }
    return {decorate, receive, beforeProjection, failedProjection, recheck, show, productSession,
        get detailed() { return detailed; },
        resetView() { detailed = false; },
        context:source => contexts.get(source)};
}

function showChecks(container, row, scope, onReturn) {
    const verify = row.checks.some(check => check.outcome !== 'preferred');
    const heading = row.status === 'clear' && verify ? 'Check product label' : labels[row.status];
    container.replaceChildren(node('strong', heading + ' · ' + scope));
    const owners = new Map();
    const seen = new Set();
    for (const issue of [...row.issues, ...row.checks]) {
        const text = explanation(issue);
        if (!seen.has(text)) {
            container.append(node('div', text));
            if (issue.provenance && !issue.generic) container.append(node('small',issue.provenance));
            seen.add(text);
        }
        for (const [id,name] of Object.entries(issue.owners || {})) owners.set(id,name);
    }
    appendRuleLinks(container, owners, onReturn);
}

function appendRuleLinks(container, owners, onReturn = null) {
    const viewer = document.body.dataset.viewerUserId;
    if (viewer && owners.size) {
        for (const [owner,name] of owners) {
            const link = node('a', 'View food rules · ' + name + ' ↗');
            link.href = '/sections/rules?' + new URLSearchParams({edit_person:owner, viewer_user_id:viewer});
            link.target = '_blank';
            link.rel = 'noopener';
            link.onclick = onReturn;
            container.append(link);
        }
    }
}

export function describeAssessment(container, row) {
    const notes = [...new Set([...row.issues, ...row.checks].map(issue => explanation(issue)))];
    const details = node('small', notes.join(' · ') || labels[row.status], 'food-choice-check');
    details.dataset.assessment = row.status === 'clear' && row.checks.some(check => check.shopping) ? 'shopping' : row.status;
    container.append(details);
}

export function mountFoodReview(form, context, read, update, component) {
    const {state, index, row, scope, focus} = context;
    const panel = node('details', '', 'food-review-panel');
    panel.open = focus || row.status !== 'clear';
    const title = node('summary', 'Food review & alternatives');
    const comparison = node('strong', '', 'food-review-comparison');
    const reasons = node('div', '', 'food-review-checks');
    const status = node('small');
    status.setAttribute('role','status');
    const options = node('div', '', 'food-review-options');
    const ai = button('Suggest alternatives with AI', () => check(true));
    const checkAgain = button('Check again', () => check());
    const controls = node('div', '', 'food-review-controls');
    controls.append(checkAgain, ai);
    if (context.ask) controls.append(context.ask(read));
    const note = node('small', 'AI uses your allowance for the ingredient, amount, cooking context and eligible food terms. Verify labels and quantities.');
    const box = form.closest('dialog');
    const controller = new AbortController();
    const {signal} = controller;
    let request, timer, refreshRules = false;
    const working = () => form.elements.ingredient.value.trim().toLowerCase() !== row.name.toLowerCase();
    const keep = node('input');
    keep.type = 'checkbox';
    keep.name = 'keepOriginal';
    const keepLabel = node('label', '', 'quick-check');
    keepLabel.append(keep, component ? 'Add as another choice and keep the original bundle'
        : 'Keep original as default and add this as an alternative');
    const shop = button('Use for shopping list only', async () => {
        const item = read();
        if (!item.ingredient || !working() || !form.reportValidity()) return;
        if (item.quantity && recipeEditorNumericExpressionIsMalformed(item.quantity)) {
            status.textContent = 'Enter a valid quantity.';
            return;
        }
        if (!confirm('Add the whole recipe to your shopping list with ' + item.ingredient + ' instead of ' + row.name + '? The recipe will stay unchanged.')) return;
        const payload = recipePreviewRequest(state);
        const ingredients = [...payload.recipe.ingredients];
        ingredients[index] = item;
        payload.recipe = {...payload.recipe,ingredients};
        const done = form.querySelector('button[type=submit]');
        done.disabled = true;
        const added = await addRecipePreviewToShoppingList(state, shop, payload);
        done.disabled = false;
        if (added) box.close();
        else {
            status.textContent = 'Couldn’t add this recipe to your shopping list. Please try again.';
            shop.disabled = false;
        }
    });
    const choices = form.elements.choices;
    const canSplit = !!context.split && !component;
    let hasChoice = canSplit && !!row.choice;
    function syncActions() {
        const name = form.elements.ingredient.value.trim();
        const allow = working() && !!name;
        comparison.hidden = !working() || !name;
        comparison.textContent = row.name + ' → ' + name;
        shop.hidden = component || !allow;
        keepLabel.hidden = !allow || hasChoice || !!row.choice;
        if (keepLabel.hidden) keep.checked = false;
        if (choices) {
            choices.closest('label').hidden = hasChoice;
            choices.disabled = keep.checked || hasChoice;
            if (choices.disabled) choices.checked = false;
        }
    }
    keep.onchange = syncActions;
    function previewOption(option) {
        update(option);
        refresh();
        title.focus({preventScroll:true});
        title.scrollIntoView({block:'start'});
    }
    function split(choice, extra) {
        const item = read();
        if (!form.reportValidity()) return;
        if (item.quantity && recipeEditorNumericExpressionIsMalformed(item.quantity)) {
            status.textContent = 'Enter a valid quantity.';
            form.elements.quantity.focus();
            return;
        }
        // The next dialog owns a detached draft. Cancel in either dialog
        // leaves the original recipe row and its history untouched.
        box.addEventListener('close', () => context.split(item, choice, extra), {once:true});
        box.close();
    }
    function offerChoices(choice) {
        const heading = node('div', '', 'food-review-split');
        heading.append(node('strong', 'Multiple ingredient choices detected'),
            node('span', choice.flexible
                ? 'Do you use one option at a time, or use them together?'
                : 'Keep all options and choose one for cooking and shopping?'),
            button('Split into ingredient choices', () => split(choice)));
        options.append(heading);
        for (const option of choice.options) {
            const card = node('div', '', 'food-review-option');
            const info = node('div');
            info.append(node('strong', [recipeIngredientViewAmount(option), option.ingredient].filter(Boolean).join(' ')));
            describeAssessment(info, option.assessment);
            const use = button('Use ' + option.ingredient + ' only', () => previewOption(option));
            card.append(info, use);
            options.append(card);
        }
        const decisions = node('div', '', 'food-review-controls');
        if (choice.flexible) {
            decisions.append(button('Use together', () => {
                form.elements.ingredient.value = form.elements.ingredient.value.replace(/\band\s*\/\s*or\b/gi, 'and');
                previewOption();
            }));
        }
        decisions.append(button('Keep original wording', () => {
            form.dataset.keptWording = form.elements.ingredient.value.trim();
            refresh();
        }));
        options.append(decisions);
    }
    function display(data) {
        const choice = canSplit && data.row.choice;
        hasChoice = !!choice;
        syncActions();
        showChecks(reasons, data.row, data.scope, () => { refreshRules = true; });
        options.replaceChildren();
        if (choice) offerChoices(choice);
        const kept = form.dataset.keptWording === form.elements.ingredient.value.trim();
        if (kept) {
            options.append(node('span', 'Original wording kept. Food rules still apply.'),
                button('Review choices again', () => { form.dataset.keptWording = ''; refresh(); }));
        }
        for (const alternative of data.alternatives) {
            const card = node('div');
            const preview = add => {
                form.elements.ingredient.value = alternative.name;
                keep.checked = add;
                previewOption();
            };
            const use = button('Use ' + alternative.name, () => preview(false));
            card.append(node('strong', alternative.name), node('small', alternative.source + ' · ' +
                (alternative.verify.length ? 'Verify ' + alternative.verify.join(', ') : 'No matching conflict')), use);
            if (alternative.reason) use.before(node('small', alternative.reason));
            if (alternative.adjustment) use.before(node('small', alternative.adjustment));
            if (choice) card.append(button('Add as another choice', () => split(choice, alternative)));
            else if (!row.choice) card.append(button('Add as another choice', () => preview(true)));
            options.append(card);
        }
        status.textContent = data.message || (choice ? 'Review quantities and select a default before applying the split.'
            : kept ? 'Select Done to update your draft.' : working()
            ? 'Done updates your draft. Check the quantity and any steps that mention the original ingredient.'
            : data.alternatives.length ? 'Select a suggestion to preview the change.'
            : data.row.status === 'clear' && data.row.checks.some(check => check.shopping)
            ? 'Check the product label when shopping. You can keep this ingredient.'
            : 'No local suggestions. Enter a different ingredient above or try AI.');
        if (working() && keep.checked) status.textContent = 'Done adds a choice and keeps your existing default.';
    }
    async function check(useAI = false) {
        clearTimeout(timer);
        request?.abort();
        const item = read();
        if (!item.ingredient) return;
        const token = request = new AbortController();
        ai.disabled = true;
        status.textContent = useAI ? 'Finding alternatives…' : 'Checking active rules…';
        try {
            const response = await fetch('/api/recipe_preview/food-review', {method:'POST',
                headers:{'Content-Type':'application/json'}, signal:token.signal,
                body:JSON.stringify({url:state.url, ai:useAI, structured:component, kept:form.dataset.keptWording,
                    culinary:{cuisine:state.model.cuisine, cooking_method:state.model.cooking_method},
                    choices:working() || row.choice ? [] : row.options,
                    item:{...recipeIngredientComposition(item), ingredient_id:item.ingredient_id,
                        ingredient:item.ingredient, quantity:item.quantity, unit:item.unit,
                        preparation:item.preparation, notes:item.notes,
                        original_text:item.original_text, purchasable_item:item.purchasable_item}})});
            const data = await response.json();
            if (token.signal.aborted || signal.aborted) return;
            if (!response.ok || !data.ok) throw Error(data.error || 'Unable to check this ingredient.');
            display(data);
        } catch (error) {
            if (!token.signal.aborted) status.textContent = 'Couldn’t verify alternatives. ' + error.message;
        } finally {
            if (token === request) ai.disabled = false;
        }
    }
    function refresh() {
        clearTimeout(timer);
        request?.abort();
        syncActions();
        options.replaceChildren();
        reasons.replaceChildren();
        ai.disabled = !form.elements.ingredient.value.trim();
        status.textContent = ai.disabled ? 'Enter an ingredient.' : 'Checking active rules…';
        if (panel.open) timer = setTimeout(check, 300);
    }
    panel.append(title,comparison,reasons,keepLabel,shop,options,status,controls,note);
    const fields = form.querySelector('.quick-fields');
    if (focus || hasChoice) fields.querySelector('[data-ingredient-hint]').after(panel);
    else fields.insertBefore(panel,fields.querySelector('.quick-equipment-images'));
    showChecks(reasons,row,scope, () => { refreshRules = true; });
    syncActions();
    panel.ontoggle = () => {
        if (panel.open) check();
    };
    form.addEventListener('input', event => {
        if (['ingredient','preparation','notes','unit','quantity'].includes(event.target.name)) refresh();
    });
    box.addEventListener('ruleschanged', () => {
        refreshRules = false;
        options.replaceChildren();
        reasons.replaceChildren();
        check();
    }, {signal});
    window.addEventListener('focus', () => {
        if (refreshRules) {
            context.state.quick?.foodReview.recheck();
            refreshRules = false;
            check();
        }
    }, {signal});
    box.addEventListener('close', () => {
        controller.abort();
        request?.abort();
        clearTimeout(timer);
    }, {once:true});
    if (focus) requestAnimationFrame(() => {
        if (!box.open) return;
        title.focus({preventScroll:true});
        fields.scrollTop = 0;
    });
    return refresh;
}
