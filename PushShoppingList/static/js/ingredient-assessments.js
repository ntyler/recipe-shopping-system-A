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
    const coverageLabels = {assessed:'AI assessed', off:'AI off', local_only:'Local only · consent or rule type',
        missing:'Not assessed', stale:'Expired', failed:'Unavailable', unavailable:'Unavailable', pending:'Pending'};
    const results = {confirmed_conflict:'Confirmed conflict', potential_conflict:'Potential conflict',
        cross_contact:'Cross-contact concern', unknown:'Insufficient information', verified_compatible:'Verified compatible',
        no_identified_conflict:'No identified conflict', no_match:'No match', blocked:'Confirmed conflict',
        review:'Review', preferred:'Preference matched', required:'Requirement met', missing:'Requirement not established'};
    const findings = {no_indication:'No indication', verify:'Verification required',
        unknown:'Insufficient information', potential_conflict:'Potential conflict', cross_contact:'Cross-contact concern'};
    function matrixView(container, matrix) {
        const report = element('dialog');
        report.className = 'rule-matrix';
        report.setAttribute('aria-label','Food Rules Analysis Report');
        const count = matrix.counts.assessed || 0;
        const eligible = matrix.eligible_pairs ?? matrix.total;
        const trigger = element('button','Food Rules Analysis Report · AI ' + count + ' of ' + eligible);
        trigger.type = 'button';
        trigger.setAttribute('aria-haspopup','dialog');
        trigger.onclick = () => {
            if (report.open) return;
            draw();
            report.showModal();
            report.scrollTop = 0;
        };
        container.append(trigger,report);
        const failures = (matrix.failures || []).join('\n');
        if (failures) {
            const notice = element('div', failures);
            notice.className = 'ingredient-ai-progress';
            notice.setAttribute('role', 'status');
            container.append(notice);
        }
        function draw() {
            if (report.childElementCount) return;
            const header = element('header');
            const close = element('button','Close');
            close.type = 'button';
            close.onclick = () => report.close();
            header.append(element('strong','Food Rules Analysis Report'),close);
            report.append(header,element('div',[matrix.scope, matrix.context,
                'Checked ' + new Date(matrix.checked*1000).toLocaleString()].filter(Boolean).join(' · ')));
            const rows = matrix.rows;
            const stats = element('div');
            stats.className = 'rule-matrix-stats';
            const alternatives = rows.filter(row => row.alternative).length;
            for (const [label, number] of [['Ingredients', rows.length - alternatives], ['Alternatives', alternatives],
                ['Active rules',matrix.rules], ['Local checks',matrix.total], ['AI checks',count], ['Pending',matrix.counts.pending || 0]]) {
                const stat = element('div');
                const caption = number === 1 && label.endsWith('s') ? label.slice(0,-1) : label;
                stat.append(element('strong',String(number)), element('small',caption));
                stats.append(stat);
            }
            const all = rows.flatMap(row => row.checks);
            const conflicts = all.filter(c => c.outcome === 'blocked').length;
            const present = all.filter(c => c.category === 'review' && c.presence === 'confirmed').length;
            const concerns = all.filter(c => ['potential_conflict','cross_contact'].includes(c.state)).length;
            const verify = rows.filter(r => r.checks.some(c => ['unknown','missing'].includes(c.outcome))).length;
            const number = (n, label) => n + ' ' + label + (n === 1 ? '' : 's');
            report.append(stats,element('div',number(conflicts,'ingredient conflict') + ' · ' +
                (present ? number(present,'review match') + ' · ' : '') + number(concerns,'possible concern') + ' · ' +
                number(verify,'ingredient') + ' to verify'),
                element('small', 'AI findings are unverified. No identified conflict does not establish compatibility.'));
            if (count < eligible) report.append(element('div','Incomplete AI coverage · ' +
                Object.entries(matrix.counts).filter(([k]) => k !== 'assessed' && k !== 'local_only')
                    .map(([k,n]) => coverageLabels[k] + ' (' + n + ')').join(' · ')));
            if (failures) report.append(element('div', failures));
            if (matrix.counts.local_only) report.append(element('small',
                number(matrix.counts.local_only,'local-only check') + ' outside AI coverage'));
            if (matrix.eligible_pairs != null) report.append(element('small',
                number(matrix.unique_ingredients,'distinct ingredient') + ' · ' +
                matrix.local_decisive + ' local ' + (matrix.local_decisive === 1 ? 'match' : 'matches') + ' · ' +
                number(matrix.unresolved,'unresolved check') + ' · ' +
                matrix.ai_remaining + ' of ' + matrix.eligible_pairs + ' eligible AI checks outstanding'));
            if (!matrix.rules) report.append(element('div','No active rules for this selection.'));
            if (matrix.configuration_conflicts?.length) {
                report.append(element('strong','Conflicting food rules'));
                for (const conflict of matrix.configuration_conflicts) report.append(element('div',conflict));
            }
            for (const row of rows) {
                const details = element('details');
                details.append(element('summary',(row.alternative ? 'Alternative · ' : '') + row.ingredient + ' · ' +
                    row.checks.filter(c => c.ai.coverage === 'assessed').length + '/' +
                    row.checks.filter(c => c.ai.coverage !== 'local_only').length + ' AI'));
                if (row.path) details.append(element('small', row.path));
                details.addEventListener('toggle', () => {
                    if (!details.open || details.querySelector('.rule-cell')) return;
                    for (const check of row.checks) {
                        const cell = element('div');
                        cell.className = 'rule-cell';
                        const ai = check.ai;
                        const label = check.presence === 'confirmed' && check.category === 'review'
                            ? 'Present · Review required'
                            : check.generic ? 'Verify composition' : results[check.state || check.outcome] || check.outcome;
                        const rule = element('div'), result = element('div'), analysis = element('div');
                        const inferred = check.source === 'Unverified AI rule analysis';
                        rule.append(element('strong',check.label),element('small',check.category + ' · ' + check.profiles));
                        const status = check.status?.replaceAll('_',' ');
                        result.append(element('b',status ? status.charAt(0).toUpperCase()+status.slice(1) : label));
                        const evidence = inferred ? check.source :
                            [check.chain?.join(' → ') || check.source,check.provenance,
                                check.excluded_by_precaution && 'Excluded by precaution. Check the current label.']
                                .filter(Boolean).join(' · ');
                        result.append(element('small',check.explanation || evidence));
                        analysis.append(element('b',[coverageLabels[ai.coverage],
                            ai.checked && new Date(ai.checked*1000).toLocaleDateString()].filter(Boolean).join(' · ')));
                        const reason = ai.decision || [!inferred && findings[ai.finding],ai.reason,ai.verify].filter(Boolean).join(' · ');
                        if (reason) analysis.append(element('small',reason));
                        cell.dataset.state = check.state || check.outcome;
                        cell.append(rule,result,analysis);
                        details.append(cell);
                    }
                });
                report.append(details);
            }
        }
        return trigger;
    }
    function consent(custom, limit, initial) {
        return window.confirm('Allow AI ingredient checks for this account?\n\n' +
            'AI Pantry sends ingredient and product names, processing terms and approved culinary context to OpenAI. ' +
            'Automatic rule analysis also sends standard food terms and rule categories. ' +
            (initial ? 'Enabling checks here also checks missing ingredient composition for this recipe now. ' : '') +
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
            if (!estimate) throw Error('Usage preview unavailable. Reopen Food Review.');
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
    function mount(container, report, {signal, reload, expanded=false}={}) {
        if (!container || !report) return;
        const rows = report.ingredients;
        const names = [...new Set(rows.map(row => row.name))];
        const pending = [...(report.pending || []), ...rows.filter(row => row.job).map(row => row.job)];
        const matrix = report.matrix && matrixView(container, report.matrix);
        const panel = element('details');
        panel.className = 'ingredient-ai-review';
        panel.open = expanded;
        const complete = rows.filter(row => row.state === 'complete').length;
        const summary = element('summary', report.enabled && rows.length
            ? 'AI composition checks · ' + complete + ' of ' + rows.length
            : 'AI ingredient assessment · ' + (report.enabled ? 'On' : 'Off'));
        const batchNotice = compositionNotice(report);
        const message = element('div');
        message.setAttribute('aria-live','polite');
        const content = element('div');
        panel.append(summary, content);
        panel.showAction = action => {
            if (action === 'food_report' && matrix) return matrix.click();
            panel.open = true;
            summary.focus({preventScroll:true});
            summary.scrollIntoView({block:'center'});
            if (['analyze','refresh_rules'].includes(action)) {
                if (!report.enabled) message.textContent = 'Enable AI checks here, then choose Analyze Food Rules with AI. Local review remains available.';
                else if (!report.eligible) message.textContent = 'No eligible rules. Review custom term permission and active profiles.';
                else (action === 'analyze' ? analyze : reassess)?.click();
            }
        };
        container.append(panel);
        panel.insertBefore(message,content);
        message.className = 'ingredient-ai-progress';
        const valid = () => panel.isConnected && !signal?.aborted;
        const refresh = () => {
            if (reload && valid()) reload();
            notifyFoodRuleChange();
        };
        let analyze, reassess;
        async function run(action, requested, source=report) {
            const ruleCheck = ['analyze','refresh_rules'].includes(action);
            if (!requested.length) {
                message.textContent = ruleCheck ? 'No eligible unresolved checks. Local evidence and saved results remain available.' :
                    'No ingredients to check.';
                return;
            }
            const manual = action !== 'check';
            const prompt = ruleCheck ?
                (action === 'analyze' ? 'Analyze missing or expired checks' : 'Replace current AI assessments with fresh checks') +
                ' for up to ' + requested.length + ' ingredients and ' + report.eligible + ' eligible rules?\n\n' +
                'OpenAI receives ingredient and product names, processing and culinary context, rule categories and ' +
                (report.custom ? 'approved custom and standard food terms.' : 'standard food terms only.') +
                ' Profile names and notes stay local. New calls use your AI allowance.' :
                ['Check ' + requested.length + (requested.length === 1 ? ' ingredient' : ' ingredients') +
                    ' with AI? This uses your AI allowance.', batchNotice]
                    .filter(Boolean).join('\n\n');
            if (manual) {
                message.textContent = 'Estimating AI usage…';
                const estimate = await estimateUsage(action,requested,source);
                if (!valid()) return;
                message.textContent = estimate;
                if (!window.confirm(prompt + '\n\n' + estimate)) {
                    message.scrollIntoView({block:'center',behavior:'instant'});
                    return;
                }
                message.textContent = '';
            }
            const totals = await submitBatches(action,requested,source,message,valid);
            if (totals.jobs) refresh();
        }
        const about = element('div', report.enabled ?
            'AI suggestions are unverified. Confirm the exact product label. Decisions apply to this ingredient in your account.' :
            'Local checks remain active. Choose automatic checks below or use Analyze Food Rules with AI after enabling.');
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
        const setEnabled = async (enabled,initial=false) => {
            const prefs = {...options};
            initial = initial && checkNow.checked;
            for (const [key,input] of Object.entries(controls)) prefs[key] = input.checked;
            if (enabled && !daily.reportValidity()) return;
            prefs.daily = daily.value ? Number(daily.value) : null;
            if (enabled && !consent(custom.checked, prefs.daily || report.limit, initial && names.length && report.active)) {
                custom.checked = report.custom;
                return;
            }
            const saved = await request({action:'settings', enabled, custom:custom.checked, consent:enabled,options:prefs});
            if (initial && names.length && report.active) {
                try { await run('check',names,saved.assessment); }
                finally { refresh(); }
            } else refresh();
        };
        const checkNow = element('input');
        checkNow.type = 'checkbox';
        content.append(about,label);
        if (batchNotice) content.append(element('small',batchNotice));
        if (!report.enabled && report.active && names.length) {
            const start = element('label');
            start.append(checkNow,' Check missing ingredient composition now using my AI allowance');
            content.append(start);
        }
        {
            if (report.enabled && matrix && names.length) {
                const plan = report.matrix?.plan;
                analyze = button('Analyze Food Rules with AI', () => run('analyze',
                    plan ? names.filter(n => Object.hasOwn(plan,n)) : names),message);
                panel.retryChecks = () => {
                    const retry = Object.create(null);
                    for (const row of report.matrix.rows) {
                        const keys = row.checks.filter(c => ['retry_required','failed'].includes(c.processing))
                            .map(c => report.matrix.columns.find(col => col.id === c.rule_id).key);
                        if (keys.length) retry[row.normalized] = [...new Set([...(retry[row.normalized] || []),...keys])];
                    }
                    return run('analyze', names.filter(n => Object.hasOwn(retry,n)),
                        {...report,matrix:{...report.matrix,plan:retry}});
                };
                reassess = button('Reassess Food Rules with AI', () => run('refresh_rules', names),message);
                analyze.disabled = reassess.disabled = !report.eligible;
                content.append(analyze, reassess, element('small',report.eligible +
                    ' eligible rules. Analyze reuses saved results. Reassess requests fresh checks. New checks use your AI allowance.'));
            }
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
            settings.append(cap, element('small','Blank uses your plan limit. Checks on save and rule changes can use your AI allowance. Reading a recipe does not start a check.'));
            controls.rules.onchange = () => { if (controls.rules.checked) controls.analyze.checked = true; };
            controls.analyze.onchange = () => { if (!controls.analyze.checked) controls.rules.checked = false; };
            content.append(settings);
            if (report.enabled) content.append(button('Save AI settings',()=>setEnabled(true),message));
        }
        content.append(button(report.enabled ? 'Turn off AI checks' : 'Enable AI checks',
            () => setEnabled(!report.enabled,!report.enabled),message));
        if (report.enabled && names.length) {
            const incomplete = rows.filter(r => ['missing','failed','stale'].includes(r.state));
            if (incomplete.length) content.append(button('Check missing composition', () =>
                run('bulk',[...new Set(incomplete.map(row => row.name))]), message));
            content.append(button('Reassess composition only', () => run('reassess',names),message));
        }
        for (const row of rows) {
            const item = element('details');
            item.append(element('summary',[row.name,row.variant,states[row.state] || 'Needs review'].filter(Boolean).join(' · ')));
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
            content.append(item);
        }
        if (pending.length) {
            setTimeout(async () => {
                if (!valid()) return;
                try {
                    await track(pending,message, options.progress);
                    refresh();
                } catch (error) { if (valid()) message.textContent = error.message; }
            }, 700);
        }
        return panel;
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
            const expanded = holder.querySelector('details')?.open;
            holder.replaceChildren();
            mount(holder, data.assessment, {reload:preferences,expanded});
        } catch { holder.textContent = 'AI ingredient settings unavailable.'; }
    }
    document.addEventListener('DOMContentLoaded',preferences,{once:true});
    return {mount,beforeApply,selected,request,follow,followLibrary};
})();
