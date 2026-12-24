// Profile details never go in a cross-tab message.
function notifyFoodRuleChange() {
    window.dispatchEvent(new Event('pantry-food-rules'));
    try { localStorage.setItem('pantry-food-rules-version', String(Date.now())); }
    catch { /* Storage can be disabled. Same-page listeners have already run. */ }
}

/* All assessment text is untrusted. Never insert a model response as markup. */
window.ingredientAssessments = (() => {
    const endpoint = '/api/food_rules/assessments';
    const watchers = new Map();
    const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
    const labels = {common:'Commonly contains', possible:'May contain', derived:'Derived from',
        cross_contact:'Cross-contact', processing:'Processing-dependent'};
    const states = {local:'Known ingredient', missing:'Local checks only', pending:'Checking…', complete:'AI assessed',
        stale:'Recheck needed', unavailable:'Unavailable', failed:'Needs review'};
    function element(tag, text) {
        const el = document.createElement(tag);
        if (text) el.textContent = text;
        return el;
    }
    async function request(data, path = endpoint) {
        const res = await fetch(path, data === undefined ? {cache:'no-store'} :
            {method:'POST', headers:{'Content-Type':'application/json'},
            body:JSON.stringify(data)});
        const json = await res.json().catch(() => null);
        if (!res.ok || !json) throw Error(json?.error || 'Ingredient review unavailable. Retry Food Review.');
        return json;
    }
    function button(label, run, message) {
        const el = element('button', label);
        el.type = 'button';
        el.className = 'secondary';
        el.onclick = async event => {
            event.preventDefault();
            el.disabled = true;
            try { await run(); }
            catch (error) { message.textContent = error.message; }
            finally { el.disabled = false; }
        };
        return el;
    }
    function watch(job, update) {
        if (!watchers.has(job)) {
            const listeners = new Set();
            const promise = (async () => {
                try {
                    for (let i=0; i<450; i++) {
                        const data = await request({action:'progress', job});
                        if (['completed','failed','cancelled','cancel_requested'].includes(data.status)) return data;
                        for (const fn of listeners) fn(data);
                        await delay(i < 8 ? 900 : 4000);
                    }
                    throw Error('Still checking. View progress in Jobs.');
                } finally { watchers.delete(job); }
            })();
            watchers.set(job, {listeners,promise});
        }
        const {listeners,promise} = watchers.get(job);
        listeners.add(update);
        return promise.finally(() => listeners.delete(update));
    }
    async function track(ids, message) {
        const unique = [...new Set(ids)];
        if (!unique.length) return;
        const progress = element('span','Checking ingredient composition…');
        const stop = button('Cancel assessment', async () => {
            await Promise.all(unique.map(id => request({}, '/api/jobs/' + encodeURIComponent(id) + '/cancel')));
        }, message);
        message.replaceChildren(progress,stop);
        const results = await Promise.all(unique.map(id => watch(id, data => {
            progress.textContent = 'Checking ingredients · ' + data.completed_items + ' of ' + data.total_items;
        })));
        const failed = results.find(data => data.status !== 'completed');
        message.textContent = failed ? failed.error_message || 'Assessment cancelled.' : 'Ingredient review updated.';
        return failed;
    }
    function consent(custom, limit) {
        return window.confirm('Enable automatic AI ingredient checks for this account?\n\n' +
            'AI Pantry sends ingredient and product names and processing terms to OpenAI. ' +
            (custom ? 'It also sends custom food matching terms. ' : 'Profile names, rule labels and notes stay local. ') +
            'Use food names only. Results are stored for reuse and may need verification. ' +
            (limit === null ? 'Automatic checks have no daily plan limit and may incur API costs. ' :
                'Uses your AI allowance for up to ' + limit + ' new automatic checks per day. ') +
            'You can turn this off here.');
    }
    function mount(container, report, {auto=false, signal, reload, expanded=false}={}) {
        if (!container || !report) return;
        const rows = report.ingredients;
        const names = rows.map(row => row.name);
        const pending = rows.filter(row => row.job).map(row => row.job);
        const missing = rows.filter(row => ['missing','stale'].includes(row.state));
        const panel = element('details');
        panel.className = 'ingredient-ai-review';
        panel.open = expanded;
        const complete = rows.filter(row => ['complete','local'].includes(row.state)).length;
        const summary = element('summary', report.enabled ? 'Ingredient checks · ' + complete + ' of ' + rows.length
            : 'AI ingredient assessment · Off');
        const message = element('div');
        message.setAttribute('aria-live','polite');
        const content = element('div');
        panel.append(summary, content);
        container.append(panel,message);
        message.className = 'ingredient-ai-progress';
        const valid = () => panel.isConnected && !signal?.aborted;
        const refresh = () => {
            if (reload && valid()) reload();
            notifyFoodRuleChange();
        };
        async function run(action, requested) {
            const manual = action !== 'check';
            if (manual && !window.confirm('Check ' + requested.length + ' ingredients with AI? This uses your AI allowance.')) return;
            const data = await request({action, names:requested, confirm_usage:manual});
            if (!data.jobs.length) {
                if (manual) refresh();
                else if (data.assessment.ingredients.some(row => row.state === 'missing'))
                    message.textContent = report.limit === null ? 'Some ingredients still need assessment. Retry manually.' :
                        'Some ingredients still need assessment. Check the daily limit or retry manually.';
                return;
            }
            await track(data.jobs, message);
            refresh();
        }
        const about = element('div', report.enabled ?
            'AI suggestions are unverified. Confirm the exact product label. Decisions apply to this ingredient in your account.' :
            'Local checks remain active. Enable AI to investigate typical ingredients and hidden sources during import and editing.');
        const custom = element('input');
        custom.type = 'checkbox';
        custom.checked = report.custom;
        const label = element('label');
        label.append(custom, ' Include custom food terms');
        const setEnabled = async enabled => {
            if (enabled && !consent(custom.checked, report.limit)) { custom.checked = report.custom; return; }
            await request({action:'settings', enabled, custom:custom.checked, consent:enabled});
            refresh();
        };
        if (report.enabled) custom.onchange = () => setEnabled(true).catch(error => {
            message.textContent = error.message;
            custom.checked = report.custom;
        });
        content.append(about,label,button(report.enabled ? 'Turn off AI checks' : 'Enable AI checks',
            () => setEnabled(!report.enabled),message));
        if (report.enabled && names.length) {
            const incomplete = rows.filter(r => ['missing','failed','stale'].includes(r.state));
            if (incomplete.length) content.append(button('Check remaining ingredients', () =>
                run('bulk',incomplete.map(row => row.name)), message));
            content.append(button('Reassess with AI', () => run('reassess',names),message));
        }
        for (const row of rows) {
            const item = element('details');
            item.append(element('summary',row.name + ' · ' + (states[row.state] || 'Needs review')));
            if (row.message) item.append(element('div',row.message));
            if (row.checked) {
                item.append(element('small',[row.category, row.model, new Date(row.checked * 1000).toLocaleDateString(),
                    row.confidence + ' confidence', row.variable && 'Formulation varies'].filter(Boolean).join(' · ')),
                    element('div',row.explanation));
            }
            const edges = new Map((row.edges || []).map(edge => [edge.target, labels[edge.kind]]));
            for (const target of Object.keys(row.decisions)) if (!edges.has(target)) edges.set(target,'Previous suggestion');
            for (const [target,kind] of edges) {
                const decision = row.decisions[target];
                const line = element('div', (decision ? decision.action === 'confirm' ? 'Confirmed component' : 'Rejected' : kind) + ' · ' + target);
                const decide = async action => {
                    const evidence = action === 'confirm' ? window.prompt('Enter the label or source confirming this ingredient contains ' + target + '.') : '';
                    if (action === 'confirm' && !evidence?.trim()) return;
                    await request({action:'decide',name:row.name,target,decision:action,evidence});
                    refresh();
                };
                if (decision) {
                    if (decision.evidence) line.append(element('small',' · ' + decision.evidence));
                    line.append(button('Restore suggestion', () => decide('restore'),message));
                } else line.append(button('Confirm component', () => decide('confirm'),message),
                    button('Reject', () => decide('reject'),message));
                item.append(line);
            }
            if (report.enabled && !row.job) item.append(button('Reassess ' + row.name, () => run('reassess',[row.name]),message));
            content.append(item);
        }
        if (pending.length || (auto && report.enabled && report.active && missing.length)) {
            setTimeout(async () => {
                if (!valid()) return;
                try {
                    if (pending.length) {
                        await track(pending,message);
                        refresh();
                    } else await run('check',missing.map(row => row.name));
                } catch (error) { if (valid()) message.textContent = error.message; }
            }, 700);
        }
        return panel;
    }
    async function beforeApply(scope) {
        const {assessment} = await request(scope, '/api/recipes/food_review_scope');
        if (!assessment.enabled || !assessment.active) return;
        const names = assessment.ingredients.filter(r => ['failed','missing','stale'].includes(r.state)).map(r => r.name);
        const ids = assessment.ingredients.filter(r => r.job).map(r => r.job);
        if (names.length && window.confirm('Check ' + names.length + ' incomplete ingredients with AI? ' +
            'This uses your AI allowance. Cancel to apply local checks only.')) {
            for (let i=0; i<names.length; i+=600) {
                const data = await request({action:'bulk',names:names.slice(i,i+600),confirm_usage:true});
                ids.push(...data.jobs);
            }
        }
        if (!ids.length) return;
        const message = element('div');
        message.className = 'ingredient-ai-progress ingredient-ai-bulk';
        message.setAttribute('role','status');
        document.body.append(message);
        try { await track(ids,message); }
        finally { message.remove(); notifyFoodRuleChange(); }
    }
    async function selected(urls) {
        const scope = {scope:'selected',urls};
        await beforeApply(scope);
        const result = await request({...scope,apply:true}, '/api/recipes/food_review_scope');
        notifyFoodRuleChange();
        return result.summary_message;
    }
    const following = new Set();
    function follow(ids) {
        const next = ids.filter(id => !following.has(id));
        if (!next.length) return;
        next.forEach(id => following.add(id));
        Promise.all(next.map(id => watch(id, () => {}))).then(notifyFoodRuleChange)
            .catch(() => next.forEach(id => following.delete(id)));
    }
    async function followLibrary() {
        try { follow((await request()).pending); }
        catch { /* The local flags stay visible if background progress is unavailable. */ }
    }
    async function preferences() {
        const holder = document.querySelector('[data-ingredient-ai-settings]');
        if (!holder) return;
        try {
            const data = await request();
            const expanded = holder.querySelector('details')?.open;
            holder.replaceChildren();
            mount(holder, data.assessment, {reload:preferences,expanded});
        } catch { holder.textContent = 'AI ingredient settings unavailable.'; }
    }
    document.addEventListener('DOMContentLoaded',preferences,{once:true});
    return {mount,beforeApply,selected,request,follow,followLibrary};
})();
