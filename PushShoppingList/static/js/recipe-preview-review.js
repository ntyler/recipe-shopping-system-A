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
const actions = {blocked:'Avoid', review:'Review', unknown:'Verify', missing:'Verify', preferred:'Prefer'};
function explanation(issue) {
    if (issue.category === 'choice') return issue.label;
    const detail = [issue.label, issue.term && 'Matched “' + issue.term + '”', issue.profiles];
    return actions[issue.outcome] + ' · ' + detail.filter(Boolean).join(' · ');
}

export function createFoodReview(state, signal) {
    const contexts = new WeakMap();
    let revealedId;
    let reviewing = !!state.openFoodReview, focusFirst = reviewing, only = false, current = 0;
    delete state.openFoodReview;

    if (window.BroadcastChannel) {
        const channel = new BroadcastChannel('pantry-food-rules');
        channel.onmessage = () => {
            const editor = document.querySelector('dialog.quick-ingredient[open], dialog.quick-choices[open]');
            if (editor) editor.dispatchEvent(new Event('ruleschanged'));
            else if (state.projectionReady && !state.page.inert &&
                !state.page.querySelector('.quick-inline, .step-inline-editor, .quick-nutrient-editor')) {
                refreshIntegratedRecipePreview();
            }
        };
        signal.addEventListener('abort', () => channel.close(), {once:true});
    }

    function decorate(section, list) {
        section.querySelector('.food-review-bar')?.remove();
        const data = state.foodReview;
        const bar = node('div', '', 'food-review-bar');
        const ul = section.querySelector(':scope > ul');
        if (!ul) return;
        if (!data?.groups) {
            bar.append(node('span', data?.error || 'Food rules unavailable.'),
                button('Retry', () => refreshIntegratedRecipePreview()));
            ul.before(bar);
            return;
        }

        const flags = [];
        for (const line of ul.querySelectorAll('[data-quick-kind="ingredient"],[data-quick-kind="component"]')) {
            if (line.matches('.recipe-preview-choice-group')) continue;
            const index = Number(line.closest('[data-quick-index]').dataset.quickIndex);
            const group = state.model.ingredient_groups[index];
            const id = line.closest('.recipe-preview-choice-option')?.querySelector('input[type=radio]')?.value
                || group.selected_option_id;
            const row = data.groups[index]?.[id]?.[Number(line.dataset.quickComponent || 0)];
            const pencil = line.querySelector(':scope > .quick-row-tools > button');
            if (!row || !pencil) continue;
            const ctx = {state, row, index, scope:data.scope, focus:false};
            contexts.set(line.dataset.quickKind === 'component' ? line : list[index], ctx);
            if (row.status === 'clear') continue;
            const selected = id === group.selected_option_id;
            const icon = button('', event => {
                event.stopPropagation();
                ctx.focus = true;
                pencil.click();
                ctx.focus = false;
            });
            icon.className = 'quick-action food-review-icon';
            icon.innerHTML = '<svg aria-hidden="true" viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3 2 21h20L12 3Z"/><path d="M12 10v4m0 3v.2"/></svg>';
            icon.title = row.issues.map(explanation).join('\n');
            icon.setAttribute('aria-label', 'Review ' + row.name + ' · ' + labels[row.status]);
            line.dataset.foodStatus = row.status;
            pencil.before(icon);
            const reason = row.choice && row.status !== 'conflict' ? 'Multiple ingredient choices detected' : row.issues[0]?.label;
            const caption = node('small', reason || labels[row.status], 'food-review-reason');
            line.querySelector('.recipe-task-text > span:nth-child(2), .recipe-preview-option-text > span:nth-child(2)')?.append(caption);
            if (selected) {
                const position = flags.push({line,icon,row}) - 1;
                icon.onfocus = () => { current = position; };
                if (focusFirst) {
                    const details = line.closest('details');
                    if (details) details.open = true;
                }
            }
        }
        if (!flags.length && !reviewing) return;
        reviewing = true;
        current = Math.min(current, Math.max(0, flags.length - 1));
        const conflict = flags.filter(f => f.row.status === 'conflict').length;
        const summary = node('strong', flags.length
            ? 'Food Review (' + flags.length + ')'
            : 'No remaining food review flags');
        summary.setAttribute('role','status');
        bar.append(summary, node('span', data.scope + (flags.length
            ? ' · ' + conflict + (conflict === 1 ? ' conflict' : ' conflicts') + ' · ' + (flags.length-conflict) + ' to check' : '')));
        ul.before(bar);
        const revealed = revealedId && ul.querySelector(`details[data-preview-choice="${CSS.escape(revealedId)}"]`);
        if (!flags.length && !revealed) { only = false; return; }
        const filter = button('Flagged only', () => {
            revealedId = null;
            only = !only;
            applyFilter();
            if (!flags.length) filter.remove();
        });
        function applyFilter() {
            filter.setAttribute('aria-pressed', String(only));
            for (const li of ul.children) {
                // Keep a resolved split visible for inspection without counting it as a flag.
                const showChoice = revealedId && li.contains(revealed);
                li.classList.toggle('food-review-hidden', only && !showChoice && !flags.some(flag => li.contains(flag.line)));
            }
        }
        function jump(index) {
            current = (index + flags.length) % flags.length;
            const {line,icon} = flags[current];
            for (let parent = line.parentElement; parent && parent !== ul; parent = parent.parentElement) {
                if (parent.matches('details')) parent.open = true;
            }
            icon.focus({preventScroll:true});
            line.scrollIntoView({block:'center', behavior:'instant'});
        }
        if (flags.length > 1) {
            bar.append(button('Previous', () => jump(current-1)), button('Next', () => jump(current+1)));
        }
        bar.append(filter);
        applyFilter();
        if (focusFirst) {
            focusFirst = false;
            requestAnimationFrame(() => {
                if (!signal.aborted && bar.isConnected) jump(0);
            });
        }
    }
    return {decorate, reveal(id) { revealedId = only ? id : null; }, context:source => contexts.get(source)};
}

function showChecks(container, row, scope, onReturn) {
    const verify = row.checks.some(check => check.outcome !== 'preferred');
    const heading = row.status === 'clear' && verify ? 'Check product label' : labels[row.status];
    container.replaceChildren(node('strong', heading + ' · ' + scope));
    const owners = new Map();
    for (const issue of [...row.issues, ...row.checks]) {
        container.append(node('div', explanation(issue)));
        for (const [id,name] of Object.entries(issue.owners || {})) owners.set(id,name);
    }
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
    const notes = [...row.issues, ...row.checks].map(explanation);
    const details = node('small', notes.join(' · ') || labels[row.status], 'food-choice-check');
    details.dataset.assessment = row.status;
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
    const note = node('small', 'AI uses your allowance and sends only the ingredient name. Rules are checked here. Verify labels, quantities and preparation before use.');
    const box = form.closest('dialog');
    const controller = new AbortController();
    const {signal} = controller;
    let request, timer, refreshRules = false, changed = false;
    const working = () => form.elements.ingredient.value.trim().toLowerCase() !== row.name.toLowerCase();
    const keep = node('input');
    keep.type = 'checkbox';
    keep.name = 'keepOriginal';
    const keepLabel = node('label', '', 'quick-check');
    keepLabel.append(keep, 'Keep original as default and add this as an alternative');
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
        const allow = !component && working() && !!name;
        comparison.hidden = !working() || !name;
        comparison.textContent = row.name + ' → ' + name;
        shop.hidden = !allow;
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
            const use = button('Use ' + alternative.name, () => {
                form.elements.ingredient.value = alternative.name;
                previewOption();
            });
            card.append(node('strong', alternative.name), node('small', alternative.source + ' · ' +
                (alternative.verify.length ? 'Verify ' + alternative.verify.join(', ') : 'No matching conflict')), use);
            if (alternative.reason) use.before(node('small', alternative.reason));
            if (alternative.adjustment) use.before(node('small', alternative.adjustment));
            if (choice) card.append(button('Add as another choice', () => split(choice, alternative)));
            options.append(card);
        }
        status.textContent = data.message || (choice ? 'Review quantities and select a default before applying the split.'
            : kept ? 'Select Done to update your draft.' : working()
            ? 'Done updates your draft. Check the quantity and any steps that mention the original ingredient.'
            : data.alternatives.length ? 'Select a suggestion to preview the change.'
            : 'No local suggestions. Enter a different ingredient above or try AI.');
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
                    choices:working() || row.choice ? [] : row.options,
                    item:{ingredient:item.ingredient, quantity:item.quantity, unit:item.unit,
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
    panel.ontoggle = () => { if (panel.open) check(); };
    form.addEventListener('input', event => {
        if (['ingredient','preparation','notes','unit','quantity'].includes(event.target.name)) refresh();
    });
    box.addEventListener('ruleschanged', () => {
        changed = true;
        refreshRules = false;
        check();
    }, {signal});
    window.addEventListener('focus', () => {
        if (refreshRules) {
            changed = true;
            refreshRules = false;
            check();
        }
    }, {signal});
    box.addEventListener('close', () => {
        controller.abort();
        request?.abort();
        clearTimeout(timer);
        if (changed && state.quick && state.projectionReady) refreshIntegratedRecipePreview();
    }, {once:true});
    if (focus) requestAnimationFrame(() => {
        if (!box.open) return;
        title.focus({preventScroll:true});
        fields.scrollTop = 0;
    });
    return refresh;
}
