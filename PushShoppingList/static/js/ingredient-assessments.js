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
        if (!res.ok || !json) throw Error(json?.error || 'Ingredient review unavailable. Please try again.');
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
    async function track(ids, message, progressEnabled=true) {
        const unique = [...new Set(ids)];
        if (!unique.length) return;
        const progress = element('span','Checking ingredient composition…');
        const stop = button('Cancel assessment', async () => {
            await Promise.all(unique.map(id => request({}, '/api/jobs/' + encodeURIComponent(id) + '/cancel')));
        }, message);
        message.replaceChildren(progress,stop);
        const results = await Promise.all(unique.map(id => watch(id, data => {
            if (progressEnabled) progress.textContent = 'Checking ingredients · ' + data.completed_items + ' of ' + data.total_items +
                (data.provider_requests != null ? ' · AI requests ' + data.provider_requests : '');
        })));
        const failed = results.find(data => data.status !== 'completed');
        const calls = results.reduce((total,data)=>total+(data.provider_requests || 0),0);
        message.textContent = failed ? failed.error_message || 'Assessment cancelled.' :
            'Ingredient review updated.' + (calls ? ' AI requests ' + calls : '');
        return failed;
    }
    function consent(custom, limit) {
        return window.confirm('Allow AI ingredient checks for this account?\n\n' +
            'AI Pantry sends ingredient and product names, processing terms and approved culinary context to OpenAI. ' +
            'Automatic rule analysis also sends standard food terms and rule categories. ' +
            (custom ? 'It also sends custom food matching terms. Large lists may require multiple requests. ' :
                'Profile names, rule labels and notes stay local. ') +
            'Use food names only. Results are stored for reuse and may need verification. ' +
            (limit === null ? 'Automatic checks have no daily plan limit and may incur API costs. ' :
                'Uses your AI allowance for up to ' + limit + ' new automatic checks per day. ') +
            'You can turn this off here.');
    }
    function compositionNotice(report) {
        return report.term_batches > 1 ? 'Composition checks for ' + report.custom_term_count + ' custom terms use ' +
            report.term_batches + ' AI requests per ingredient batch.' : '';
    }
    const pageSize = 600;
    function selectionFor(operation, names, report) {
        const plan = report.matrix?.plan;
        if (operation === 'analyze' && plan)
            return Object.fromEntries(names.filter(n => Object.hasOwn(plan,n)).map(n => [n,plan[n]]));
    }

    async function estimateUsage(operation, names, report) {
        const totals = {};
        let cost = 0, limits;
        for (let i=0; i<names.length; i+=pageSize) {
            const {estimate} = await request({action:'preflight', operation, names:names.slice(i,i+pageSize),
                context:report.context, scope_token:report.scope_token,
                selection:selectionFor(operation,names.slice(i,i+pageSize),report)});
            if (!estimate) throw Error('Usage preview unavailable. Reopen Food Rule Assessment.');
            limits = estimate;
            for (const field of ['ingredients','total_pairs','eligible_pairs','current_pairs','pending_pairs',
                'missing_pairs','provider_requests','input_tokens','output_limit','composition_pending',
                'composition_current','composition_queued','deferred','ineligible']) {
                totals[field] = (totals[field] || 0) + estimate[field];
            }
            if (estimate.provider_requests && estimate.cost_at_output_limit_usd == null) cost = null;
            else if (cost != null) cost += estimate.cost_at_output_limit_usd || 0;
        }
        const n = totals.provider_requests;
        const lines = [totals.ingredients + ' distinct names · ' + limits.active_rules + ' active rules'];
        if (['analyze','refresh_rules'].includes(operation)) {
            lines.push(totals.total_pairs + ' comparisons · ' + totals.eligible_pairs +
                (operation==='analyze' && report.matrix?.plan ? ' selected for AI' : ' AI eligible'),
                totals.current_pairs + ' current · ' + totals.pending_pairs + ' pending · ' +
                totals.missing_pairs + ' missing, expired or incomplete');
        } else {
            lines.push('Composition only · ' + totals.composition_current + ' current · ' +
                totals.composition_pending + ' pending · ' + totals.composition_queued + ' to check');
        }
        if (totals.deferred || totals.ineligible) lines.push(totals.deferred + ' deferred · ' +
            totals.ineligible + ' local only');
        lines.push('Estimated new AI requests: ' + n);
        if (n) {
            lines.push('About ' + totals.input_tokens.toLocaleString() + ' input tokens · up to ' +
                totals.output_limit.toLocaleString() + ' output tokens');
            if (cost != null) lines.push('Estimated provider cost at full output: $' + cost.toFixed(4) + ' USD');
            lines.push('Up to ' + limits.batch_size + ' names per batch. Queue limits and AI allowance apply.');
        }
        lines.push('Estimates can change before processing.');
        return lines.join('\n');
    }
    async function submitBatches(action, names, report, message, valid=()=>true) {
        const manual = action !== 'check';
        const totals = {reused:0, deferred:0, ineligible:0, jobs:0};
        // Await each page before admitting another. Cancellation or failure stops
        // new work, and the user can later request just the remaining checks.
        for (let i=0; i<names.length; i+=pageSize) {
            if (!valid()) break;
            const data = await request({action,names:names.slice(i,i+pageSize),context:report.context,
                confirm_usage:manual,scope_token:report.scope_token,
                selection:selectionFor(action,names.slice(i,i+pageSize),report)});
            totals.jobs += data.jobs.length;
            totals.reused += data.scheduling?.reused_pairs || 0;
            totals.deferred += data.scheduling?.deferred || 0;
            totals.ineligible += data.scheduling?.ineligible || 0;
            if (data.jobs.length) {
                const failed = await track(data.jobs,message,report.options?.progress);
                if (failed) break;
            }
            if (totals.deferred) {
                totals.deferred += Math.max(0,names.length-i-pageSize);
                break;
            }
        }
        if (totals.deferred || totals.ineligible) {
            message.textContent = totals.deferred + ' deferred by queue or daily limits · ' +
                totals.ineligible + ' local only. Check remaining coverage before retrying.';
        } else if (!totals.jobs && manual) {
            message.textContent = totals.reused ? totals.reused + ' AI checks reused. No new requests.' :
                'No new checks scheduled. Review cached coverage and eligibility in the report.';
        }
        return totals;
    }

    // The preview and composition editors share these actions without
    // mounting a second report or any account settings.
    function session(report, valid, changed) {
        const rows = report.ingredients;
        const names = [...new Set(rows.map(row => row.name))];
        const message = element('div');
        message.className = 'ingredient-ai-progress';
        message.setAttribute('role','status');
        const refresh = () => {
            if (valid()) changed?.();
            notifyFoodRuleChange();
        };
        const batchNotice = compositionNotice(report);
        let busy = false;
        function lock(value) {
            busy = value;
            message.setAttribute('aria-busy', String(value));
        }
        const pending = [...(report.pending || []), ...rows.filter(row=>row.job).map(row=>row.job)];
        if (pending.length) {
            lock(true);
            track(pending,message,report.options?.progress).then(refresh)
                .catch(error=>{message.textContent = error.message;}).finally(()=>lock(false));
        }
        async function run(action, requested, source=report) {
            if (!report.enabled || busy || !valid()) return;
            lock(true);
            try {
                await authorize(action,requested,source);
            } catch (error) {
                message.textContent = error.message;
            } finally { lock(false); }
        }
        async function authorize(action, requested, source) {
            const ruleCheck = ['analyze','refresh_rules'].includes(action);
            if (!requested.length) {
                message.textContent = ruleCheck ? 'No eligible unresolved checks. Local evidence and saved results remain available.' :
                    'No ingredients to check.';
                return;
            }
            const prompt = ruleCheck ?
                (action === 'analyze' ? 'Analyze missing or expired checks' : 'Replace current AI assessments with fresh checks') +
                ' for up to ' + requested.length + ' ingredients and ' + report.eligible + ' eligible rules?\n\n' +
                'OpenAI receives ingredient and product names, processing and culinary context, rule categories and ' +
                (report.custom ? 'approved custom and standard food terms.' : 'standard food terms only.') +
                ' Profile names and notes stay local. New calls use your AI allowance.' :
                ['Check ' + requested.length + (requested.length === 1 ? ' ingredient' : ' ingredients') +
                    ' with AI? This uses your AI allowance.', batchNotice]
                    .filter(Boolean).join('\n\n');
            const host = message.closest('dialog');
            message.textContent = 'Estimating AI usage…';
            const estimate = await estimateUsage(action,requested,source);
            // A closed or replaced assessment cannot authorize a later prompt.
            if (!valid() || !message.isConnected || (host && !host.open)) {
                message.textContent = '';
                return;
            }
            message.textContent = estimate;
            if (!window.confirm(prompt + '\n\n' + estimate)) {
                message.textContent = 'Cancelled. No new checks requested.';
                return;
            }
            message.textContent = '';
            const totals = await submitBatches(action,requested,source,message,valid);
            if (totals.jobs) refresh();
        }

        function analyze(retry=false) {
            const matrix = report.matrix;
            let plan = matrix.plan;
            if (retry) {
                plan = Object.create(null);
                const ids = new Map(matrix.columns.map(col=>[col.id,col.key]));
                for (const row of matrix.rows) {
                    const keys = row.checks.filter(c=>['retry_required','failed'].includes(c.processing))
                        .map(c=>ids.get(c.rule_id));
                    if (keys.length) plan[row.normalized] = [...new Set([...(plan[row.normalized] || []),...keys])];
                }
            }
            return run('analyze', plan ? names.filter(n=>Object.hasOwn(plan,n)) : names,
                {...report,matrix:{...matrix,plan}});
        }
        function composition(row) {
            const item = element('details');
            item.append(element('summary',[row.name,row.variant,states[row.state] || 'Needs review'].filter(Boolean).join(' · ')));
            if (window.IngredientLinks && row.name) {
                item.insertAdjacentHTML('beforeend',window.IngredientLinks.markup('Open master ingredient',row,'action'));
            }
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
                    if (!valid() || busy) return;
                    const evidence = action === 'confirm' ? window.prompt('Enter the label or source confirming this ingredient contains ' + target + '.') : '';
                    if (action === 'confirm' && !evidence?.trim()) return;
                    await request({action:'decide',name:row.name,target,decision:action,evidence,decision_scope:row.decision_scope});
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

            return item;
        }
        const missing = [...new Set(rows.filter(r=>['missing','failed','stale'].includes(r.state)).map(r=>r.name))];
        return {report,message,composition,analyze,hasMissing:!!missing.length,
            refreshRules:()=>run('refresh_rules',names),
            refreshComposition:()=>run('reassess',names),
            missingComposition:()=>run('bulk',missing)};
    }
    function settingsLink() {
        const link = element('a','Food Rule Assessment Settings ↗');
        link.href = '/?assessment_settings=1#rulesCard';
        link.target = '_blank';
        link.rel = 'noopener';
        return link;
    }
    // Composition-only views in the ingredient editor and master data.
    function mount(container, report, {signal, reload, expanded=false}={}) {
        if (!container || !report) return;
        const panel = element('details');
        panel.className = 'ingredient-ai-review';
        panel.open = expanded;
        const rows = report.ingredients;
        const actions = session(report,()=>panel.isConnected && !signal?.aborted,reload);
        const complete = rows.filter(row=>row.state==='complete').length;
        panel.append(element('summary',report.enabled ? 'AI composition checks · '+complete+' of '+rows.length :
            'AI ingredient assessment · Off'),actions.message,settingsLink());
        if (report.enabled && rows.length) {
            if (actions.hasMissing) panel.append(button('Check missing composition',actions.missingComposition,actions.message));
            panel.append(button('Reassess composition only',actions.refreshComposition,actions.message));
        }
        for (const row of rows) panel.append(actions.composition(row));
        container.append(panel);
        return panel;
    }
    function configure(holder,report,expanded) {
        const panel = element('details');
        panel.className = 'ingredient-ai-review fra-settings';
        panel.open = expanded;
        const summary = element('summary','Food Rule Assessment Settings');
        summary.append(element('span', report.enabled ? 'AI on' : 'AI off'));
        const message = element('div');
        message.setAttribute('role','status');
        const content = element('div');
        content.append(element('p','Local checks run when you view a recipe. Optional AI checks send food names, processing terms and approved culinary context to OpenAI and use your AI allowance. Profile names and private notes stay local.'));
        panel.append(summary,content,message);
        holder.replaceChildren(panel);
        const custom = element('input');
        custom.type = 'checkbox';
        custom.checked = report.custom;
        const label = element('label');
        label.append(custom, ' Include custom food terms');
        const controls = {};
        const options = report.options || {};
        const daily = element('input');
        daily.type = 'number';
        daily.min = 1;
        daily.max = report.max_daily || 48;
        daily.value = options.daily || '';
        daily.placeholder = report.limit === null ? 'Plan limit' : String(report.limit);
        const setEnabled = async enabled => {
            const prefs = {...options};
            for (const [key,input] of Object.entries(controls)) prefs[key] = input.checked;
            if (enabled && !daily.reportValidity()) return;
            prefs.daily = daily.value ? Number(daily.value) : null;
            if (enabled && !consent(custom.checked, prefs.daily || report.limit)) {
                custom.checked = report.custom;
                return;
            }
            const saved = await request({action:'settings',enabled,custom:custom.checked,consent:enabled,options:prefs});
            if (saved.assessment) configure(holder,saved.assessment,true);
            else holder.textContent = 'AI checks are off. Reload to review settings.';
            notifyFoodRuleChange();
        };
        content.append(label);
        if (compositionNotice(report)) content.append(element('small',compositionNotice(report)));
        const settings = element('details');
        settings.append(element('summary','Automatic checks and limits'));
        const choices = {
            analyze:'Include rule-by-rule AI analysis in automatic checks',
            imports:'Check newly imported recipes',
            added:'Check ingredients added on save',
            changed:'Check changed ingredients and cooking context on save',
            rules:'Check newly active rules against previously analyzed ingredients',
            stale:'Refresh outdated results during automatic checks',
            progress:'Show detailed progress',
        };
        for (const [key,text] of Object.entries(choices)) {
            const input = controls[key] = element('input');
            input.type = 'checkbox';
            input.checked = Boolean(options[key]);
            const holder = element('label');
            holder.append(input,' ' + text);
            settings.append(holder);
        }
        const cap = element('label');
        cap.append('Daily automatic ingredient limit ',daily);
        settings.append(cap, element('small','Blank uses your plan limit. Checks on save and rule changes can use your AI allowance. Viewing a recipe does not start AI checks.'));
        controls.rules.onchange = () => { if (controls.rules.checked) controls.analyze.checked = true; };
        controls.analyze.onchange = () => { if (!controls.analyze.checked) controls.rules.checked = false; };
        content.append(settings);
        if (report.enabled) content.append(button('Save AI settings',()=>setEnabled(true),message));
        content.append(button(report.enabled ? 'Turn off AI checks' : 'Enable AI checks',
            () => setEnabled(!report.enabled),message));
    }
    async function beforeApply(scope) {
        const {assessment} = await request(scope, '/api/recipes/food_review_scope');
        if (!assessment.enabled || !assessment.active) return;
        const names = [...new Set(assessment.ingredients.filter(r => ['failed','missing','stale'].includes(r.state)).map(r => r.name))];
        const ids = assessment.ingredients.filter(r => r.job).map(r => r.job);
        const confirmed = names.length && window.confirm(['Check ' + names.length + ' incomplete ingredients with AI? ' +
            'This uses your AI allowance. Cancel to apply local checks only.', compositionNotice(assessment),
            await estimateUsage('bulk', names, assessment)]
            .filter(Boolean).join('\n\n'));
        if (!ids.length && !confirmed) return;
        const message = element('div');
        message.className = 'ingredient-ai-progress ingredient-ai-bulk';
        message.setAttribute('role','status');
        document.body.append(message);
        try {
            if (ids.length && await track(ids,message)) return;
            if (confirmed) await submitBatches('bulk',names,assessment,message);
        }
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
            const expanded = holder.querySelector('details')?.open ??
                new URLSearchParams(location.search).get('assessment_settings') === '1';
            configure(holder,data.assessment,expanded);
        } catch { holder.textContent = 'AI ingredient settings unavailable.'; }
    }
    document.addEventListener('DOMContentLoaded',()=>{
        const holder = document.querySelector('[data-ingredient-ai-settings]');
        if (!holder) return;
        const panel = holder.closest('[data-settings-panel]');
        if (!panel) return preferences();
        const visible = () => { if (!panel.hidden) preferences(); };
        new MutationObserver(visible).observe(panel,{attributes:true,attributeFilter:['hidden']});
        visible();
    },{once:true});
    return {mount,session,settingsLink,beforeApply,selected,request,follow,followLibrary};
})();
