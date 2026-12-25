import {dialog} from './recipe-preview-edit-controls.js';
import {assessShield, openAssessment, rowAction} from './food-rule-workspace.js';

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
const {checkLabel,checkStatus,checkAction} = window.foodQuestions;
function explanation(issue, scope) {
    if (issue.generic) return 'Verify · ' + (issue.chain?.join(' → ') || 'Check ingredient composition.');
    if (issue.category === 'choice') return issue.label;
    const detail = [issue.label, issue.chain?.join(' → ') || (issue.term && 'Matched “' + issue.term + '”'),
        issue.profiles !== scope && issue.profiles];
    return checkAction(issue) + ' · ' + detail.filter(Boolean).join(' · ');
}

// Each component is a single occurrence, even if several people or rules match.
// The server owns rule matching. Label checks stay distinct from conflicts.
function reviewKind(row, selected) {
    if (row.status === 'conflict') return selected ? 'selected' : 'alternative';
    if (row.status === 'review') return 'review';
    return row.checks.some(check => check.shopping) ? 'shopping' : 'clear';
}

const categories = {
    selected:'Selected conflicts', alternative:'Alternative conflicts',
    review:'Needs review',
};
const countLabels = {...categories, shopping:'Shopping reminders'};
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
                const entry = {index, group, option, component, selected, row, kind:reviewKind(row, selected)};
                entries.push(entry);
                for (const [child,nested] of (row.nested_alternatives || []).entries()) {
                    entries.push({...entry, parent:entry, child, row:nested, selected:false, kind:reviewKind(nested, false)});
                }
            }
        }
    }
    return entries;
}

function reviewExplanation(entry) {
    const {row, kind} = entry;
    if (kind === 'shopping') return 'Shopping requirement';
    if (kind === 'review' && row.choice) return 'Multiple ingredient choices detected';
    const blocked = row.issues.find(issue => issue.outcome === 'blocked');
    if (!blocked && row.issues[0]?.generic) return explanation(row.issues[0]);
    if (blocked?.chain?.length > 1) {
        const name = row.name.toLowerCase() === blocked.chain[0].toLowerCase() ? '' : row.name + ' · ';
        return name + blocked.chain.slice(1).join(' → ') + ' · ' + blocked.label;
    }
    if (!blocked && row.issues[0]?.chain) return explanation(row.issues[0]);
    if (blocked?.term) return 'Avoid · Matched “' + blocked.term + '”';
    return blocked?.label || row.issues[0]?.label || labels[row.status];
}

// Keep the review category for filtering, but never promote an unselected
// option's review to a warning about the current selection.
function findingKind(entry) {
    return !entry.selected && entry.kind === 'review' ? 'alternative' : entry.kind;
}

const choicePriority = {selected:0, review:1, alternative:2, shopping:3};
const choiceLabels = {
    selected:'Selected conflict', alternative:'Alternative conflict',
    review:'Needs review', shopping:'Shopping reminder',
};

function findingLabel(entry) {
    return !entry.selected && entry.kind === 'review' ? 'Alternative needs review' : choiceLabels[entry.kind];
}

function checkReason(issue, name) {
    const chain = issue.chain || [];
    // The ingredient is already named in the card header.
    const path = chain.length > 1 && chain[0] === name ? chain.slice(1) : chain;
    return path.join(' → ') || (issue.term && 'Matched “' + issue.term + '”') ||
        issue.source || issue.label;
}

function renderCheckList(details, row, groups, scope) {
    const heading = node('div', '', 'food-check-heading');
    heading.append(node('strong','Dietary rule'), node('strong','Status'));
    details.append(heading);
    for (const [reason,checks] of groups) {
        // A shared reason is already visible above the disclosure. With mixed
        // reasons, group the corresponding rules under each explanation once.
        if (groups.size > 1) details.append(node('div',reason,'food-check-reason'));
        const sources = new Set(checks.map(check => check.evidence));
        for (const {issue, title, evidence} of checks) {
            const line = node('div', '', 'food-check-row');
            const rule = issue.label;
            const label = node('div', title);
            const status = node('strong', checkStatus(issue));
            if (rule.toLowerCase() !== title.toLowerCase() && rule !== reason) label.append(node('small',rule));
            if (sources.size > 1 && evidence) label.append(node('small',evidence));
            if (issue.outcome === 'blocked') status.className = 'food-conflict';
            line.append(label, status);
            details.append(line);
        }
        if (sources.size === 1 && checks[0].evidence) details.append(node('small',checks[0].evidence));
    }
    for (const check of row.checks) details.append(node('small',
        (check.shopping ? 'Shopping reminder · ' : '') + explanation(check,scope)));
    if (row.location) {
        const path = row.location.split(' → ');
        if (path[1]?.startsWith(path[0] + ' + ')) path.shift();
        details.append(node('small','Location · ' + path.join(' → ')));
    }
}

function renderChecks(card, row, scope, id, open, onChange) {
    const {issues} = row;
    const checks = row.concerns || issues.map((issue,i) => ({name:issue.label, issues:[i]}));
    if (!checks.length) return;
    const groups = new Map();
    const blocked = new Set();
    for (const check of checks) {
        for (const index of check.issues) {
            const issue = issues[index];
            const title = checkLabel(issue,check.name);
            if (issue.outcome === 'blocked') {
                blocked.add(title.toLowerCase() === issue.label.toLowerCase() ? title : issue.label + ' (' + title + ')');
            }
            const reason = checkReason(issue,row.name);
            const evidence = [issue.source !== reason && issue.source,
                issue.provenance?.replace(/^ai · /,'AI assessment · '), issue.profiles !== scope && issue.profiles]
                .filter(Boolean).join(' · ');
            if (!groups.has(reason)) groups.set(reason,[]);
            groups.get(reason).push({issue, title, evidence});
        }
    }
    if (blocked.size) {
        card.append(node('strong', 'Confirmed conflict · ' + [...blocked].join(', '), 'food-conflict'));
    }
    const risks = new Set(issues.filter(issue => issue.outcome !== 'blocked' &&
        ['potential_conflict','cross_contact'].includes(issue.state)).map(checkStatus));
    const summary = groups.size === 1 ? groups.keys().next().value : 'Review the individual checks for details.';
    card.append(node('div', [...risks,summary].join(' · '), 'food-check-summary'));

    const chips = node('div', '', 'food-check-chips');
    const specific = checks.filter(check => check.issues.some(i => !issues[i].generic));
    for (const check of specific.slice(0,3)) chips.append(node('span', check.name, 'fq-chip'));
    if (!specific.length) chips.append(node('span', 'Composition needs verification', 'fq-chip'));
    const details = node('div', '', 'food-check-details');
    details.id = id;
    const count = checks.length + (checks.length === 1 ? ' dietary check' : ' dietary checks');
    const toggle = button('', () => setOpen(details.hidden));
    toggle.className = 'food-check-toggle';
    toggle.setAttribute('aria-controls',id);
    if (specific.length && checks.length > 3) {
        const more = button('+' + (checks.length - Math.min(specific.length,3)) + ' more', () => {
            setOpen(true);
            toggle.focus({preventScroll:true});
        });
        more.setAttribute('aria-controls',id);
        chips.append(more);
    }
    function setOpen(value) {
        if (value && !details.childElementCount) renderCheckList(details,row,groups,scope);
        details.hidden = !value;
        chips.hidden = value;
        toggle.setAttribute('aria-expanded',String(value));
        chips.querySelector('button')?.setAttribute('aria-expanded',String(value));
        toggle.innerHTML = recipeEditSvgIcon('chevron-down');
        toggle.append((value ? 'Hide ' : 'View ') + count);
        onChange(value);
    }
    card.append(chips,toggle,details);
    setOpen(open);
}

function choiceDescription(findings, scope, selectionClear) {
    const name = option => option.label && option.label !== 'Original'
        ? option.label : option.items.map(item => item.ingredient).join(' + ');
    const lines = [scope];
    for (const entry of findings.slice(0, 3)) {
        const {row, option, component, kind} = entry;
        const item = [recipeChoiceAmount(option.items[component]), row.name].filter(Boolean).join(' ');
        const issue = kind === 'shopping' ? row.checks.find(check => check.shopping)
            : row.issues.find(issue => issue.outcome === 'blocked') || row.issues[0];
        const prefix = findingLabel(entry) === findingLabel(findings[0]) ? '' : findingLabel(entry) + ' · ';
        lines.push(prefix + name(option) + ' · ' + item, issue ? explanation(issue, scope) : reviewExplanation(entry));
    }
    if (findings.length > 3) lines.push('+' + (findings.length - 3) + ' more in Food Review');
    const {group} = findings[0];
    const selected = group.options.find(option => option.id === group.selected_option_id);
    if (selected && findings.every(entry => !entry.selected && entry.group === group)) {
        lines.push('Currently selected · ' + name(selected));
        if (selectionClear) lines.push('No matching conflicts detected for this selection.');
    }
    return lines.join('\n');
}

export function createFoodReview(state, signal) {
    const {page} = state;
    const openChecks = new Set();
    let reviewProfile;
    let contexts = new WeakMap();
    let focusFirst = !!state.openFoodReview;
    let expanded = focusFirst, hasRules, projecting = false, configurationConflicts = [];
    let shopping = [], shoppingOpen = false;
    let entries = [], flags = [], scope, checkedAt, stale = false, pending, debounce, messageTimer;
    let filter = '', current = 0, revealedId, detailed = false, dirty = false;
    let bar, list, section;
    let assessment, assessmentPanel;
    let recipient;
    function ask(entry, label, read) {
        return window.foodQuestions.button(() => ({
            url:state.url, title:state.model.title, cuisine:state.model.cuisine,
            culinary:{cuisine:state.model.cuisine, cooking_method:state.model.cooking_method},
            bundle:entry && !entry.parent && entry.option.items.length > 1
                ? entry.option.items.map(item => item.ingredient) : undefined,
            method:(state.draft?.instructions || []).map?.(s => s.instruction || s).join(' '),
            whole:!entry, include_alternatives:!!entry,
            items:(entry ? [entry] : entries.filter(e => !e.parent)).map(e => ({
                item:read ? read() : e.row.question_item || e.option.items[e.component], alternative:!e.selected
            }))
        }), label, recipient, entry?.row.name);
    }
    const matches = entry => !filter || filter === 'all' || filter === entry.kind;
    const visible = () => flags.filter(matches);

    let workspace;
    function openWorkspace(focus, origin=shield) {
        const matrix = assessment?.matrix;
        if (dirty || pending || projecting) return;
        if (stale || !matrix?.summary) return setExpanded(!expanded);
        if (workspace?.open) workspace.close();
        workspace = openAssessment({
            matrix, title:state.model.title, focus, origin, review:()=>show('review'),
            retry:assessmentPanel?.retryChecks, settings:()=>show('food_settings'),
            analyze:assessment.enabled ? ()=>show('analyze') : null,
            recheck:async ()=>{
                await recheck();
                if (!signal.aborted && !dirty && !stale && !pending && !projecting) openWorkspace();
            }
        });
    }
    const shield = button('', () => {
        hint.hidden = true;
        openWorkspace();
    });
    shield.className = 'food-review-toggle';
    shield.setAttribute('aria-controls', 'recipeFoodReview');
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

    function setExpanded(value) {
        expanded = value;
        if (!expanded && filter) {
            filter = '';
            revealedId = null;
            current = 0;
            applyFilter();
            renderBar();
        } else syncShield();
    }

    function counts() {
        const result = {selected:0, alternative:0, review:0, selectedReviews:0, shopping:shopping.length};
        for (const entry of flags) {
            result[entry.kind]++;
            if (findingKind(entry) === 'review') result.selectedReviews++;
        }
        return result;
    }

    function syncShield() {
        if (!bar) return;
        const busy = Boolean(projecting || pending || dirty);
        const count = counts();
        const {selectedReviews} = count;
        const kind = busy ? 'checking' : stale ? 'error' : !checkedAt ? 'unchecked'
            : count.selected ? 'conflict' : selectedReviews || configurationConflicts.length ? 'review' : flags.length ? 'alternative'
            : shopping.length ? 'shopping'
            : hasRules === true ? 'clear' : 'unchecked';
        const matrix = assessment?.matrix;
        const limited = kind === 'clear' && (matrix ? matrix.total > (matrix.counts.assessed || 0)
            : assessment?.ingredients?.some(row => row.state === 'missing'));
        shield.toggleAttribute('data-local-only', Boolean(limited));
        const [icon, description] = {
            checking:['shield', 'Checking ingredients…'],
            error:['shield-alert', 'Check failed. Retry Food Review.'],
            unchecked:['shield', hasRules === false ? 'No active food rules' : 'Rule status unavailable'],
            conflict:['shield-x', 'Selected ingredient conflict'],
            review:['shield-alert', configurationConflicts.length ? 'Conflicting food rules need review' : 'Selected ingredients need review'],
            alternative:['shield-info', 'Only alternatives are flagged. No matching conflicts detected for your selection.'],
            shopping:['shield-info', 'Shopping reminders only'],
            clear:limited ? ['shield','No local matches. AI rule coverage incomplete.'] : ['shield-check', 'No findings'],
        }[kind];
        const currentResults = !busy && !stale && checkedAt;
        const details = ['Food Review' + (scope && !busy ? ' · ' + scope : ''), description];
        if (currentResults) {
            for (const [key,label] of Object.entries(countLabels)) {
                if (key === 'review' && (count.review > selectedReviews || kind === 'alternative')) {
                    details.push('Selected ingredients needing review · ' + selectedReviews);
                    if (count.review > selectedReviews) details.push('Alternatives needing review · ' + (count.review - selectedReviews));
                } else details.push(label + ' · ' + count[key]);
            }
        }
        const action = (expanded ? 'Collapse' : 'Expand') + ' Food Review';
        shield.setAttribute('aria-label', [action, ...details.slice(1), !busy && scope].filter(Boolean).join(', '));
        shield.setAttribute('aria-expanded', String(expanded));
        if (shield.dataset.status !== kind || shield.dataset.icon !== icon) {
            shield.dataset.icon = icon;
            shield.dataset.status = kind;
            shield.innerHTML = recipeEditSvgIcon(icon);
        }
        const badge = shield.querySelector('.food-review-count');
        if (currentResults && flags.length) {
            if (badge) badge.textContent = String(flags.length);
            else shield.append(node('b', String(flags.length), 'food-review-count'));
        } else badge?.remove();
        hint.textContent = [...details, action].join('\n');
        if (currentResults && matrix?.summary) assessShield(shield,hint,matrix);
        bar.hidden = !expanded;
        bar.setAttribute('aria-busy', String(busy));
        bar.querySelector('.food-review-title > span').textContent = busy ? 'Checking…' : scope || 'Not checked';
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
        // An old projection may now point at different ingredients. Keep only
        // its summary, never attach its warnings to new or reordered rows.
        entries = rows || [];
        if (!rows) {
            assessment = null;
            flags = shopping = [];
            return;
        }
        scope = data.scope;
        assessment = data.assessment;
        recipient = data.recipient;
        hasRules = data.has_active_rules;
        configurationConflicts = data.configuration_conflicts || [];
        checkedAt = new Date();
        // Each occurrence has a single primary status. Secondary purchasing
        // checks remain in the ingredient's details until that issue is resolved.
        flags = rows.filter(entry => entry.kind in categories);
        const profile = data.profile_key || scope;
        if (reviewProfile !== profile) openChecks.clear();
        reviewProfile = profile;
        for (const entry of flags) {
            entry.reviewKey = JSON.stringify([state.url, entry.group.requirement_id, entry.option.id,
                entry.component, entry.row.name, entry.child, entry.parent && entry.row.location]);
        }
        const active = new Set(flags.map(entry => entry.reviewKey));
        for (const key of openChecks) if (!active.has(key)) openChecks.delete(key);
        shopping = rows.filter(entry => entry.kind === 'shopping');
        current = 0;
    }

    function failedProjection() {
        projecting = dirty = false;
        stale = true;
        if (bar?.isConnected) renderBar();
    }

    // A manual check and a profile change only update review decorations.
    // Never replace editor fields, draft selections, checkboxes or history.
    async function recheck(action) {
        if (signal.aborted) return;
        if (!state.projectionReady) { dirty = true; return; }
        beforeProjection();
        const request = pending = new AbortController();
        const previousEntries = entries;
        if (action) {
            setExpanded(true);
            bar.querySelector('.food-review-status').textContent = 'Checking ingredients against ' + (scope || 'your food rules') + '…';
        }
        syncShield();
        try {
            const response = await fetch('/api/recipe_preview', {
                method:'POST', headers:{'Content-Type':'application/json'}, signal:request.signal,
                body:JSON.stringify({...recipePreviewRequest(state), include_food_review:true}),
            });
            const data = await response.json();
            if (request.signal.aborted) return;
            if (!response.ok || !data.ok) throw Error();
            receive(data.food_review);
        } catch {
            if (request.signal.aborted) return;
            stale = true;
        }
        pending = null;
        const restore = state.beginQuickRender?.();
        const focused = document.activeElement;
        const previous = previousEntries.findIndex(entry => entry.icon === focused);
        const control = bar.contains(focused) && (focused.getAttribute('aria-label') || focused.textContent);
        if (!stale) decorate(section, list);
        else renderBar();
        restore?.();
        if (action && expanded) show(action);
        // The draft is unchanged, so the same component may have a new icon,
        // or just its pencil if the last warning was resolved.
        if (control || previous >= 0) {
            const target = control
                ? [...bar.querySelectorAll('button,select')].find(el => (el.getAttribute('aria-label') || el.textContent) === control)
                : entries[previous]?.icon || entries[previous]?.line?.querySelector(':scope > .quick-row-tools > button');
            (target || bar.querySelector('button')).focus({preventScroll:true});
        }
    }

    function rulesChanged() {
        if (workspace?.open) workspace.close();
        assessment = null;
        assessmentPanel = {open:assessmentPanel?.open};
        scope = recipient = null;
        contexts = new WeakMap();
        entries = flags = shopping = configurationConflicts = [];
        checkedAt = null;
        if (bar) {
            const title = node('div','','food-review-title');
            title.append(node('span'));
            bar.replaceChildren(title,node('div','','food-review-status'));
        }
        section?.querySelectorAll('.fra-row-action,.food-review-reason,.food-review-icon,.food-shopping-icon,.fq-trigger,.food-choice-warning,.food-verified')
            .forEach(el=>el.remove());
        section?.querySelectorAll('[data-food-status]').forEach(el=>delete el.dataset.foodStatus);
        page.ownerDocument.querySelectorAll('dialog.quick-ingredient[open], dialog.quick-choices[open]')
            .forEach(editor => editor.dispatchEvent(new Event('ruleschanged')));
        pending?.abort();
        dirty = true;
        syncShield();
        clearTimeout(debounce);
        debounce = setTimeout(() => recheck(), 120);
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
    signal.addEventListener('abort', () => {
        beforeProjection();
        clearTimeout(messageTimer);
    }, {once:true});

    function ensureDetailed() {
        if (recipePreviewCombined(state)) {
            detailed = true;
            syncRecipePreviewIngredientView(state);
        }
    }

    function reveal(entry) {
        const parent = entry?.line?.closest('.recipe-preview-choice-group');
        if (parent) parent.querySelector('details').open = true;
    }

    function focusFinding(entry) {
        if (filter && !visible().includes(entry)) selectFilter('');
        ensureDetailed();
        const details = entry.line?.closest('.recipe-preview-choice-group')?.querySelector('details');
        function focus() {
            if (!entry.icon?.isConnected) return;
            entry.icon.focus({preventScroll:true});
            entry.line.scrollIntoView({block:'center', behavior:'instant'});
        }
        // Wait for the disclosure to expose the target before moving focus.
        if (details && !details.open) {
            details.addEventListener('toggle', focus, {once:true});
            details.open = true;
        } else focus();
    }

    function jump(index) {
        const results = visible();
        if (!results.length) return;
        current = (index + results.length) % results.length;
        focusFinding(results[current]);
    }

    function show(action) {
        if (!bar?.isConnected) return;
        setExpanded(true);
        if (!stale) {
            if (filter) {
                filter = '';
                revealedId = null;
                applyFilter();
                renderBar();
            }
            if (flags.length && !['food_report','food_settings','analyze','refresh_rules'].includes(action)) ensureDetailed();
            flags.forEach(reveal);
        }
        const heading = shield.closest('.recipe-preview-section-heading');
        heading.style.scrollMarginTop = (page.querySelector('.recipe-preview-heading').offsetHeight + 12) + 'px';
        heading.scrollIntoView({block:'start', behavior:'instant'});
        if (stale) return;
        if (['food_report','food_settings','analyze','refresh_rules'].includes(action)) {
            if (!assessmentPanel?.isConnected) {
                bar.querySelector('.food-review-status').textContent = 'Sign in to access saved assessments.';
                return;
            }
            assessmentPanel.showAction(action);
            return;
        }
        if (action === 'alternatives' && flags.length) {
            chooseAlternative();
            return;
        }
        const {selected, alternative, review} = counts();
        const plural = n => n === 1 ? ' conflict' : ' conflicts';
        const message = flags.length
            ? 'Checked · ' + selected + ' selected' + plural(selected) + ' · ' +
                alternative + ' alternative' + plural(alternative) + ' · ' + review + ' to check'
            : action === 'alternatives' ? 'No flagged ingredients need alternatives.'
            : 'Checked against ' + scope + '.';
        const status = bar.querySelector('.food-review-status');
        status.textContent = message;
        clearTimeout(messageTimer);
        messageTimer = setTimeout(() => { if (!pending) status.textContent = ''; }, 4500);
    }

    function chooseAlternative() {
        const box = dialog('Suggest Ingredient Alternatives',
            '<p>Choose an ingredient to request AI suggestions. AI receives the ingredient, amount, cooking context and eligible food terms. This uses your AI allowance.</p>',
            () => {}, form => {
                form.querySelector('[type=submit]').remove();
                const fields = form.querySelector('.quick-fields');
                for (const entry of flags) {
                    const choice = button('', () => {
                        // A profile update may have invalidated this list while it was open.
                        if (stale || dirty || pending || !flags.includes(entry) || !entry.line?.isConnected) {
                            fields.replaceChildren(node('p','Food review changed. Close this window and check the latest results.'));
                            return;
                        }
                        box.close();
                        jump(flags.indexOf(entry));
                        entry.open(true);
                    });
                    choice.className = 'food-review-candidate';
                    choice.append(node('strong', entry.row.name + (entry.selected ? '' : ' · Alternative')),
                        node('small', scope + ' · ' + reviewExplanation(entry)));
                    fields.append(choice);
                }
            });
    }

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
        findings.sort((a,b) => choicePriority[findingKind(a)] - choicePriority[findingKind(b)]);
        const first = findings[0];
        const kind = findingKind(first);
        const info = kind === 'shopping' || (kind === 'alternative' && parent.matches('.recipe-preview-choice-group'));
        const title = findingLabel(first) + (findings.length > 1 ? ' · ' + findings.length + ' findings' : '');
        const selectionClear = kind === 'alternative' && !flags.some(entry => entry.group === first.group && entry.selected);
        const description = choiceDescription(findings, scope, selectionClear);
        const icon = button('', event => {
            event.stopPropagation();
            dismiss();
            focusFinding(first);
        });
        icon.className = 'food-choice-warning';
        icon.dataset.kind = kind;
        if (parent.matches('.recipe-preview-choice-option') && findings.some(e => e.row.status === 'conflict'))
            icon.dataset.confirmed = 'true';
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
        dismiss();
        ul.querySelectorAll('.food-choice-warning').forEach(icon => icon.remove());
        const byGroup = new Map();
        const totals = new Map();
        for (const entry of entries) {
            if (entry.kind === 'clear' || !entry.line || entry.line.classList.contains('food-review-hidden')) continue;
            // Combined rows already have their own component decorations. Only
            // roll up findings from the actual contributors of a shared total.
            const total = entry.line.closest('.recipe-preview-total');
            if (total && entry.selected) {
                if (!totals.has(total)) totals.set(total, []);
                totals.get(total).push(entry);
            }
            if (!entry.group.is_choice || entry.line.hasAttribute('data-preview-source-index')) continue;
            const id = entry.group.requirement_id;
            if (!byGroup.has(id)) byGroup.set(id, []);
            byGroup.get(id).push(entry);
        }
        for (const details of ul.querySelectorAll('details[data-preview-choice]')) {
            const findings = byGroup.get(details.dataset.previewChoice);
            if (!findings) continue;
            addWarning(details.parentElement, findings);
            for (const option of details.querySelectorAll('.recipe-preview-choice-option')) {
                const id = option.querySelector('[data-preview-choice-option], [data-preview-swap]').value;
                addWarning(option, findings.filter(entry => entry.option.id === id));
            }
        }
        for (const [total, findings] of totals) addWarning(total, findings);
    }

    function applyFilter() {
        const results = visible();
        const ul = section.querySelector(':scope > ul');
        for (const li of ul.children) {
            const created = revealedId && li.querySelector('details[data-preview-choice]')?.dataset.previewChoice === revealedId;
            li.classList.toggle('food-review-hidden', !!filter && !created && !results.some(entry => li.contains(entry.line)));
        }
        for (const entry of entries) {
            if (!entry.group.is_choice || !entry.line) continue;
            const option = entry.line.closest('.recipe-preview-choice-option')
                || entry.line.closest('.recipe-preview-bundle')?.querySelector('.recipe-preview-choice-option[data-selected="true"]');
            const hide = filter && entry.group.requirement_id !== revealedId && !results.some(r => r.line === entry.line);
            entry.line.classList.toggle('food-review-hidden', !!hide);
            option?.classList.toggle('food-review-hidden', !!hide && !results.some(result => result.option === entry.option));
        }
        decorateChoices(ul);
    }

    function selectFilter(value) {
        revealedId = null;
        filter = value;
        current = 0;
        if (filter) ensureDetailed();
        applyFilter();
        if (filter) visible().forEach(reveal);
        renderBar();
        bar.querySelector(filter ? 'select' : '[aria-pressed]')?.focus({preventScroll:true});
    }

    function shoppingRequirements() {
        const panel = node('details', '', 'food-shopping');
        panel.open = shoppingOpen;
        panel.ontoggle = () => { if (panel.isConnected) shoppingOpen = panel.open; };
        panel.append(node('summary', 'Shopping requirements (' + shopping.length + ')'));
        const groups = new Map();
        const owners = new Map();
        for (const entry of shopping) {
            for (const rule of entry.row.checks.filter(check => check.shopping)) {
                const key = rule.label + ' · ' + (rule.profiles || scope);
                if (!groups.has(key)) groups.set(key, new Set());
                groups.get(key).add(entry);
                for (const [id,name] of Object.entries(rule.owners || {})) owners.set(id,name);
            }
        }
        for (const [label,items] of groups) {
            const links = node('div');
            for (const entry of items) {
                links.append(button(entry.row.name + (entry.selected ? '' : ' · Alternative'), () => {
                    focusFinding(entry);
                }));
            }
            panel.append(node('strong', label), links);
        }
        panel.append(node('small', 'Check these requirements when choosing products for your shopping list.'));
        appendRuleLinks(panel, owners);
        return panel;
    }

    function renderFindings(count) {
        const panel = node('div', '', 'food-review-findings');
        const owners = new Map();
        const alternatives = new Set();
        if (count) panel.append(node('strong', count + ' ingredient conflict' + (count === 1 ? '' : 's') + ' detected'));
        for (const [index,entry] of flags.entries()) {
            const {row, group, selected} = entry;
            const item = node('div');
            item.dataset.finding = findingKind(entry);
            const header = node('div', '', 'food-finding-header');
            const heading = node('strong');
            heading.innerHTML = warningIcon;
            heading.append((selected ? '' : findingLabel(entry) + ' · ') + row.name);
            header.append(heading);
            if (assessment) header.append(ask(entry, 'Ask about this ingredient'));
            item.append(header);
            const key = entry.reviewKey;
            renderChecks(item,row,scope,'food-checks-' + index,openChecks.has(key),
                value => value ? openChecks.add(key) : openChecks.delete(key));
            for (const issue of row.issues) {
                for (const [id,name] of Object.entries(issue.owners || {})) owners.set(id,name);
            }
            panel.append(item);
            if (selected && group.is_choice) {
                for (const option of group.options) {
                    if (option.id === group.selected_option_id || !option.items.length) continue;
                    if (!entries.some(e => e.option === option && e.row.status !== 'clear')) {
                        alternatives.add(option.label === 'Original' ? option.items.map(i => i.ingredient).join(' + ') : option.label);
                    }
                }
            }
        }
        if (alternatives.size) panel.append(node('div','Potentially compatible · ' + [...alternatives].join(', ')));
        appendRuleLinks(panel, owners);
        bar.append(panel);
    }

    function renderBar() {
        const title = node('div', '', 'food-review-title');
        const heading = node('strong', 'Food Review' + (flags.length ? ' (' + flags.length + ')' : ''));
        const retry = () => state.projectionReady ? recheck('recheck') : refreshIntegratedRecipePreview();
        const refresh = button('', retry);
        refresh.innerHTML = '<svg width="17" height="17" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M20 11a8 8 0 1 0-2 6M20 4v7h-7"/></svg>';
        refresh.title = 'Recheck Food Rules';
        refresh.setAttribute('aria-label',refresh.title);
        title.append(heading, node('span'), refresh);
        const status = node('div', '', 'food-review-status');
        status.setAttribute('role','status');
        bar.replaceChildren(title);
        syncShield();
        bar.classList.toggle('is-stale', stale);
        if (stale) {
            filter = '';
            revealedId = null;
            section.querySelectorAll('.food-review-hidden').forEach(el => el.classList.remove('food-review-hidden'));
            status.append(checkedAt ? 'Results outdated. ' : 'Not checked. ', 'Couldn’t check food rules. ',
                button('Retry', retry));
        }
        if (!stale && configurationConflicts.length) {
            bar.append(node('strong','Conflicting food rules'));
            for (const conflict of configurationConflicts) bar.append(node('div',conflict));
        }
        if (flags.length || shopping.length) {
            const grid = node('div', '', 'food-review-counts');
            const totals = counts();
            for (const [kind,label] of Object.entries(countLabels)) {
                const count = totals[kind];
                const cell = node('div');
                const onlyAlternatives = kind === 'review' && count && !totals.selectedReviews;
                cell.dataset.kind = count ? kind : 'none';
                if (onlyAlternatives) cell.dataset.alternativesOnly = 'true';
                const text = onlyAlternatives ? (count === 1 ? 'Alternative needs review' : 'Alternatives need review')
                    : count === 1 ? label.replace(/s$/, '') : label;
                cell.append(node('b', String(count)), text);
                grid.append(cell);
            }
            bar.append(grid);
            if (!stale && flags.length) renderFindings(totals.selected);
        }
        if (!flags.length && !stale && !configurationConflicts.length) {
            bar.append(shield.hasAttribute('data-local-only') ? node('div','No identified conflict in available evidence. AI rule coverage is incomplete.')
                : hasRules === true ? node('div','No ingredient conflicts or unresolved reviews.','food-review-clear')
                : node('div',hasRules === false ? 'No active food rules for this profile.' : 'Rule status unavailable.'));
        }
        if (!stale && assessment) {
            if (flags.length || entries.some(e => e.row.has_answers))
                bar.append(ask(null, 'Generate questions for this recipe'));
            assessmentPanel = window.ingredientAssessments.mount(bar, assessment,
                {signal,expanded:assessmentPanel?.open});
        }
        bar.append(status);
        if (checkedAt) {
            const footer = node('div', '', 'food-review-footer');
            const time = node('time','Last checked ' + checkedAt.toLocaleTimeString());
            time.dateTime = checkedAt.toISOString();
            time.title = checkedAt.toLocaleString();
            footer.append(time);
            if (!stale && (flags.length || filter)) {
                const toggle = button('Flagged only', () => selectFilter(filter ? '' : 'all'));
                toggle.setAttribute('aria-pressed', String(!!filter));
                footer.append(toggle);
            }
            bar.append(footer);
        }
        if (stale) return;
        const controls = node('div', '', 'food-review-navigation');
        if (filter) {
            const select = node('select');
            select.setAttribute('aria-label','Filter flagged ingredients');
            for (const [kind,label] of Object.entries({all:'All flagged ingredients', ...categories})) {
                select.add(new Option(label, kind, false, kind === filter));
            }
            select.onchange = () => selectFilter(select.value);
            controls.append(select);
            if (!visible().length && !revealedId) controls.append(node('small', 'No matches'));
        }
        if (visible().length > 1) {
            controls.append(button('Previous', () => jump(current-1)), button('Next', () => jump(current+1)));
        } else if (visible().length === 1) controls.append(button('View item', () => jump(0)));
        if (controls.childNodes.length) {
            if (filter) bar.append(controls);
            else bar.querySelector('.food-review-footer').append(...controls.childNodes);
        }
        if (shopping.length) bar.append(shoppingRequirements());
    }

    function decorate(container, rows) {
        section = container;
        list = rows;
        contexts = new WeakMap();
        dismiss();
        section.querySelectorAll('.food-review-bar,.food-review-icon,.food-shopping-icon,.food-review-reason,.food-choice-warning,.food-verified,.fq-trigger,.fra-row-action')
            .forEach(el => el.remove());
        section.querySelectorAll('[data-food-status]').forEach(el => delete el.dataset.foodStatus);
        const ul = section.querySelector(':scope > ul');
        if (!ul) return;
        section.querySelector('.recipe-preview-section-heading h2').after(shield, hint);
        bar = node('div','','food-review-bar');
        bar.id = 'recipeFoodReview';
        bar.style.scrollMarginTop = (page.querySelector('.recipe-preview-heading').offsetHeight + 12) + 'px';
        ul.before(bar);
        if (dirty) {
            clearTimeout(debounce);
            debounce = setTimeout(() => recheck(), 120);
        }
        if (!entries.length) {
            renderBar();
            return;
        }
        const byComponent = new Map(entries.filter(entry => !entry.parent).map(entry => {
            entry.line = entry.icon = null;
            return [JSON.stringify([entry.group.requirement_id, entry.option.id, entry.component]), entry];
        }));
        const byPosition = new Map((assessment?.matrix?.rows || []).filter(r=>r.position)
            .map(r=>[JSON.stringify(r.position),r]));
        // Match the actual component, even when several sources share a total.
        for (const line of ul.querySelectorAll('li[data-preview-requirement-id]')) {
            const {previewRequirementId, previewOptionId, previewComponent} = line.dataset;
            const entry = byComponent.get(JSON.stringify([previewRequirementId,previewOptionId,Number(previewComponent)]));
            if (!entry) continue;
            const {row, index} = entry;
            const kind = row.nested_alternatives?.length && entry.kind === 'clear' ? 'alternative' : entry.kind;
            entry.line = line;
            const pencil = line.querySelector(':scope > .quick-row-tools > button');
            const ctx = {state, row, index, scope, focus:false};
            if (assessment) ctx.ask = read => ask(entry, 'Ask about this ingredient', read);
            if (pencil) contexts.set(line.dataset.quickKind === 'component' ? line : list[index], ctx);
            const question = assessment && (row.has_answers || kind !== 'clear' && kind !== 'shopping') ? ask(entry) : null;
            const assessed = byPosition.get(JSON.stringify([index,entry.option.id,entry.component]));
            if (assessed && assessed.checks.length) {
                const action = rowAction(assessed,openWorkspace);
                const text = line.querySelector('.recipe-task-text > span:nth-child(2), .recipe-preview-option-text > span:nth-child(2)');
                const note = text?.querySelector('.recipe-ingredient-note');
                if (note && !action.classList.contains('actionable')) note.before(action);
                else (text || line).append(action);
                entry.icon = action;
                if (assessed.checks.some(c=>c.status==='confirmed_conflict')) line.dataset.foodStatus='conflict';
                else if (assessed.checks.some(c=>c.status==='possible_conflict')) line.dataset.foodStatus='review';
                if (pencil) {
                    entry.open = ai => {
                        ctx.focus = true;
                        ctx.ai = ai;
                        pencil.click();
                        ctx.focus = ctx.ai = false;
                    };
                } else {
                    if (question) line.append(question);
                    continue;
                }
            }
            if (kind === 'clear') {
                if (question) {
                    if (pencil) pencil.before(question);
                    else line.append(question);
                }
                if (row.state === 'verified_compatible') {
                    const badge = node('small','✓ Verified for active rules','food-verified');
                    line.querySelector('.recipe-task-text > span:nth-child(2), .recipe-preview-option-text > span:nth-child(2)')?.append(badge);
                }
                continue;
            }
            if (!assessed && kind !== 'shopping') {
                line.dataset.foodStatus = kind === 'alternative' && row.status === 'clear' ? 'review' : row.status;
                const caption = node('small', kind === 'alternative' && row.status === 'clear'
                    ? 'Nested alternative needs review' : reviewExplanation(entry),'food-review-reason');
                line.querySelector('.recipe-task-text > span:nth-child(2), .recipe-preview-option-text > span:nth-child(2)')?.append(caption);
            }
            if (!pencil) {
                if (question) line.append(question);
                // In preview, navigation focuses the ingredient itself.
                line.tabIndex = -1;
                entry.icon = line;
                continue;
            }
            entry.open = ai => {
                ctx.focus = true;
                ctx.ai = ai;
                pencil.click();
                ctx.focus = ctx.ai = false;
            };
            const icon = entry.icon = button('', event => {
                event.stopPropagation();
                entry.open(false);
            });
            if (kind === 'shopping') {
                icon.className = 'quick-action food-shopping-icon';
                icon.textContent = 'ⓘ';
                icon.title = 'Shopping requirements for ' + row.name;
                icon.setAttribute('aria-label', icon.title);
                pencil.before(icon);
                continue;
            }
            icon.className = 'quick-action food-review-icon';
            icon.innerHTML = warningIcon;
            icon.title = [...new Set([...row.issues, ...row.checks].map(issue => explanation(issue)))].join('\n');
            icon.setAttribute('aria-label', 'Review ' + row.name + ' · ' + categories[kind] + ' · ' + scope);
            icon.onfocus = () => { current = visible().indexOf(entry); };
            pencil.before(icon);
            if (question) pencil.before(question);
        }
        for (const entry of entries) {
            if (entry.parent) Object.assign(entry, {line:entry.parent.line, icon:entry.parent.icon, open:entry.parent.open});
        }
        if (revealedId && !state.model.ingredient_groups.some(group => group.is_choice && group.requirement_id === revealedId)) {
            revealedId = null;
            if (!flags.length) filter = '';
        }
        if (!flags.some(matches) && !revealedId) filter = '';
        renderBar();
        applyFilter();
        if (focusFirst && flags.length && !stale) {
            focusFirst = false;
            const target = bar;
            requestAnimationFrame(() => {
                if (!signal.aborted && target.isConnected) jump(0);
            });
        }
    }

    return {decorate, receive, beforeProjection, failedProjection, recheck, show,
        get detailed() { return detailed; },
        resetView() { detailed = false; filter = ''; revealedId = null; },
        reveal(id) { revealedId = filter ? id : null; }, context:source => contexts.get(source)};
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
    let suggest = context.ai;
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
        if (panel.open) check(suggest);
        suggest = false;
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
