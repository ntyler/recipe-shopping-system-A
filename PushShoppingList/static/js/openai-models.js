(() => {
    const panel = document.querySelector('[data-chatgpt-models-panel]');
    if (!panel) return;
    const find = selector => panel.querySelector(selector);
    const all = selector => [...panel.querySelectorAll(selector)];
    const staged = new Map();
    const accepted = new Set();
    const pendingFallbacks = new Map();
    const adaptiveStrategy = 'smart_adaptive';
    const fallbackFor = row => pendingFallbacks.get(row.key) ?? row.savedFallback;
    const routeName = (model, fallback) => fallback ? model + ' → ' + fallback + ' (Smart Adaptive)' : model + ' (Fixed)';
    const strategyInput = () => find('[name=strategy]');
    const strategyName = () => strategyInput().selectedOptions[0].textContent.trim();
    const costAdvice = {
        smart_adaptive: 'Retries difficult imports once if validation fails. Fallback attempts may incur additional AI usage charges.',
        lowest_viable: 'Prioritizes lower rates. Savings depend on your usage.',
        recommended: 'Balances quality and cost. Total cost depends on your usage.',
        highest_viable: 'Higher capability may increase operating costs.',
    };
    let rows, plans, expiry, retry, helpEvents, filter = 'All', busy = false, stale = false;

    function preference(value) {
        const key = 'aiPantry.modelStrategy.' + find('[data-model-plans]').dataset.preference;
        try {
            if (value) localStorage.setItem(key, value);
            else return localStorage.getItem(key);
        } catch {
            // Preference storage can be disabled by the browser.
        }
    }

    function selectPlan() {
        const strategy = strategyInput().value;
        const plan = plans[strategy];
        for (const row of rows.values()) {
            const {model, reason, fallback = '', adaptive = false} = plan[row.key];
            row.proposedFallback = fallback;
            row.adaptive = adaptive;
            row.proposed = model;
            row.select.dataset.proposed = model;
            const cell = row.element.querySelector('.chatgpt-model-proposed');
            cell.querySelector('code').textContent = model || 'No verified replacement available';
            const pair = cell.querySelector('[data-proposed-fallback]');
            if (pair) {
                pair.hidden = !adaptive;
                pair.querySelector('code').textContent = fallback || 'No verified fallback available';
            }
            cell.querySelector('small').textContent = reason;
        }
        find('[data-summary-strategy]').textContent = strategyName();
        find('[data-adaptive-counts]').hidden = strategy !== adaptiveStrategy;
        find('[data-cost]').textContent = costAdvice[strategy] +
            (strategy === adaptiveStrategy ? '' : ' Cost estimate unavailable.');
        find('[data-cost]').classList.toggle('is-advisory', strategy === 'highest_viable');
    }

    function help(open) {
        find('#modelStrategyHelp').hidden = !open;
        find('[data-strategy-info]').setAttribute('aria-expanded', String(open));
    }

    function bindHelp() {
        const info = find('[data-strategy-info]');
        const group = info.parentElement;
        let pinned = false;
        info.addEventListener('pointerenter', event => {
            if (event.pointerType !== 'touch') help(true);
        });
        group.addEventListener('pointerleave', () => {
            if (!pinned && !info.matches(':focus-visible')) help(false);
        });
        info.addEventListener('focus', () => help(true));
        info.addEventListener('blur', () => { pinned = false; help(false); });
        info.addEventListener('click', () => { pinned = !pinned; help(pinned); });
        document.addEventListener('pointerdown', event => {
            if (!group.contains(event.target) && !find('#modelStrategyHelp').hidden) {
                pinned = false;
                help(false);
            }
        }, {signal: helpEvents.signal});
        document.addEventListener('keydown', event => {
            if (event.key === 'Escape' && !find('#modelStrategyHelp').hidden) {
                pinned = false;
                help(false);
                event.stopPropagation();
            }
        }, {signal: helpEvents.signal});
    }

    // Only explicit choices are submitted. Project any changes to inherited
    // features without turning the children into independent overrides.
    function fallbackKey(row, changes) {
        if (row.origin === 'default' || row.origin.startsWith('fallback: ')) {
            for (const key of row.fallbacks) {
                if (changes.has(key)) return key;
                if (row.origin === 'fallback: ' + key) break;
            }
        }
    }

    function inherited(row) {
        return staged.get(fallbackKey(row, staged)) || row.saved;
    }

    function stage(row, value, proposal = false, fallback = '') {
        if (proposal) fallback = row.proposedFallback;
        if (row.routing && fallback !== row.savedFallback) pendingFallbacks.set(row.key, fallback);
        else pendingFallbacks.delete(row.key);
        if (value === inherited(row) && !pendingFallbacks.has(row.key)) staged.delete(row.key);
        else staged.set(row.key, value);
        if (proposal && staged.has(row.key)) accepted.add(row.key);
        else accepted.delete(row.key);
    }

    function options(row, selected) {
        const advanced = find('[name=show_advanced_models]').checked;
        const groups = new Map();
        for (const [name, check] of Object.entries(row.checks)) {
            if (name !== selected && (!check.selectable || (check.advanced && !advanced))) continue;
            const label = check.selectable ? check.status : 'Current selection';
            if (!groups.has(label)) groups.set(label, Object.assign(document.createElement('optgroup'), {label}));
            const option = new Option(name + (check.status === 'Supported' ? '' : ' ⚠'), name, false, name === selected);
            option.title = check.reason;
            groups.get(label).append(option);
        }
        row.select.replaceChildren(...['Current selection', 'Supported', 'Deprecated'].map(k => groups.get(k)).filter(Boolean));
        row.select.value = selected;
    }

    function showRoute(row, primary) {
        const selector = row.element.querySelector('[data-fallback-for]');
        const value = fallbackFor(row);
        const choices = row.routing[primary] || [];
        const advanced = find('[name=show_advanced_models]').checked;
        const visible = choices.filter(name => advanced || !row.checks[name].advanced);
        if (value && !visible.includes(value)) visible.unshift(value);
        selector.replaceChildren(new Option('Fixed · No fallback', ''),
            ...visible.map(name => new Option(name, name)));
        selector.value = value;
        selector.disabled = !value && (!visible.length || stale);
        const status = row.element.querySelector('[data-fallback-health]');
        status.hidden = !value;
        row.element.querySelector('[data-route-label]').hidden = !value;
        const check = row.checks[value];
        status.dataset.health = check?.status || 'Unavailable';
        status.textContent = 'Fallback · ' + status.dataset.health;
        row.element.querySelector('[data-fallback-note]').textContent = value
            ? !choices.includes(value) ? 'Choose a supported pair or use fixed routing.'
                : 'One validation retry may add AI charges. Changing the primary turns off the fallback.'
            : visible.length ? 'Select a fallback to enable Smart Adaptive.' : 'No verified fallback available';
    }

    function fallbackIssueFor(row, primary, fallback) {
        if (!fallback || row.routing?.[primary]?.includes(fallback)) return '';
        const status = row.checks[fallback]?.status || 'Unavailable';
        return status === 'Supported' ? 'Incompatible' : status;
    }

    // One count per mapping. The filters describe the draft, navigation describes saved routes.
    function countHealth(counts, primaryStatus, fallbackIssue) {
        const status = primaryStatus === 'Supported' && fallbackIssue ? fallbackIssue : primaryStatus;
        counts[status] = (counts[status] || 0) + 1;
        if (status !== 'Supported') counts.Issues++;
        return status;
    }

    function update(message = '') {
        const counts = {All: rows.size, Issues: 0};
        let pending = 0, invalid = false, visible = 0, replacements = 0, matches = 0;
        let adaptive = 0, unpaired = 0;
        for (const row of rows.values()) {
            const {key, saved, element, proposed, select, checks} = row;
            const value = staged.get(key) || inherited(row);
            const change = value !== saved || pendingFallbacks.has(key);
            if (row.routing) showRoute(row, value);
            const fallbackIssue = fallbackIssueFor(row, value, fallbackFor(row));
            if (row.adaptive) {
                if (row.proposedFallback && !stale) adaptive++;
                else unpaired++;
            }
            // A pending model may disappear from the catalog during refresh.
            if (!checks[value]) checks[value] = {status: 'Unavailable', reason: 'Missing from the refreshed list.'};
            const check = checks[value];
            const health = countHealth(counts, check.status, fallbackIssue);
            const issue = health !== 'Supported';
            if (change) pending++;
            if (change && (fallbackIssue || (stale && fallbackFor(row)) || !check.selectable || (accepted.has(key) && issue))) invalid = true;
            element.hidden = !(filter === 'All' || filter === health || (filter === 'Issues' && issue));
            if (!element.hidden) visible++;
            if (select.value !== value || !select.dataset.ready) {
                options(row, value);
                select.dataset.ready = '1';
            }
            select.title = value;
            const badge = element.querySelector('[data-health]');
            badge.dataset.health = check.status;
            badge.textContent = check.status;
            element.querySelector('[data-reason]').textContent = check.reason;
            const note = element.querySelector('[data-pending]');
            note.hidden = !change;
            note.textContent = change ? (staged.has(key) ? 'Pending' : 'Pending via fallback') + ' · Saved as ' + (row.routing ? routeName(saved, row.savedFallback) : saved) : '';
            element.querySelector('[data-source]').textContent = 'Source: ' + (staged.has(key) ? 'pending override' : row.origin);
            const temperature = element.querySelector('[data-temperature]');
            if (temperature) temperature.textContent = 'Temperature: ' + (check.temperature ? 'yes' : 'no');
            const use = element.querySelector('.chatgpt-model-use-proposed-btn');
            const strategyBadge = element.querySelector('[data-strategy-badge]');
            const standard = strategyInput().value === adaptiveStrategy && !row.adaptive;
            strategyBadge.dataset.strategyBadge = stale ? 'stale' : standard ? 'recommended' : strategyInput().value;
            strategyBadge.textContent = stale ? 'Unverified' : standard ? 'Standard · Balanced' : strategyName();
            strategyBadge.title = row.adaptive ? costAdvice.smart_adaptive : '';
            const valid = !stale && checks[proposed]?.status === 'Supported' &&
                (!row.adaptive || row.routing[proposed]?.includes(row.proposedFallback));
            const same = value === proposed && fallbackFor(row) === row.proposedFallback;
            use.disabled = !valid || same;
            use.textContent = stale ? 'Refresh required' : !valid ? 'No replacement'
                : same ? '✓ Matches Recommendation' : row.adaptive ? 'Use Proposed Models' : 'Use Proposed Model';
            if (valid && same) matches++;
            if (!use.disabled) replacements++;
        }
        for (const button of all('[data-filter]')) {
            const name = button.dataset.filter;
            button.setAttribute('aria-pressed', String(name === filter));
            button.querySelector('b').textContent = counts[name] || 0;
        }
        const totals = {adaptive, unpaired, standard: rows.size - adaptive - unpaired, evaluated: rows.size, changes: replacements, matches, missing: rows.size - replacements - matches};
        for (const counter of all('[data-total]')) counter.textContent = totals[counter.dataset.total];
        find('[data-empty]').hidden = visible > 0;
        find('[data-bulk]').disabled = replacements === 0;
        for (const undo of all('[data-undo]')) undo.disabled = !staged.size;
        for (const save of all('[value=save]')) save.disabled = !staged.size || invalid || (stale && accepted.size > 0);
        const summary = pending ? pending + ' pending · ' + counts.Issues + ' remaining issues' : 'No pending changes';
        const guidance = invalid ? 'Review unsupported selections before saving.' : message;
        for (const output of all('[data-changes]')) output.textContent = [guidance, summary].filter(Boolean).join(' · ');
    }

    function initializeReferencePolicy() {
        const box = find('[data-reference-policy]');
        if (!box || box.dataset.bound) return;
        box.dataset.bound = 'true';
        const control = name => box.querySelector('[data-' + name + ']');
        const fields = control('policy-fields'), status = control('policy-status');
        const secondary = control('secondary'), attempts = control('attempts');
        const escalate = control('escalate'), searches = control('searches'), automatic = control('automatic');
        let policy;

        function calculate() {
            const unavailable = !secondary.value || attempts.value === '1';
            if (unavailable) escalate.checked = false;
            escalate.disabled = unavailable;
            control('policy-hint').textContent = !policy.models.length
                ? 'No higher-capability model is available in the verified catalog. Use Check Model Health to refresh it.'
                : unavailable ? 'Choose a secondary model and two attempts to enable escalation.'
                : escalate.checked ? 'A second attempt can use ' + secondary.value + '.'
                : 'Both attempts use the primary model.';
            const primaryPrice = policy.prices[policy.primary];
            const retry = attempts.value === '1' ? 0 : policy.prices[escalate.checked ? secondary.value : policy.primary];
            const articles = 1 + (automatic.checked ? Number(searches.value) : 0);
            const cost = primaryPrice == null || retry == null ? 'Pricing unavailable' :
                'Estimated $' + ((primaryPrice + retry) * articles).toFixed(4) + ' with all attempts';
            control('policy-price').textContent = cost + ' · Up to ' + (articles * attempts.value) +
                ' AI calls for one reference' + (automatic.checked ? ' including discovery' : '');
        }

        async function configure(save) {
            if (fields.inert) return;
            const data = {action: 'review_settings'};
            if (save) {
                data.revision = policy.revision;
                data.settings = {secondary: secondary.value, attempts: Number(attempts.value),
                    searches: Number(searches.value), escalate: escalate.checked, automatic: automatic.checked};
            }
            status.textContent = save ? 'Saving…' : 'Loading verification settings…';
            fields.inert = true;
            try {
                const response = await fetch('/api/master-data/health-conditions/reviews', {
                    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)
                });
                const value = await response.json();
                if (!response.ok) throw new Error(value.error || 'Could not load verification settings.');
                policy = value;
                control('policy-primary').textContent = policy.primary;
                secondary.replaceChildren(new Option('Use primary model', ''),
                    ...policy.models.map(name => new Option(name, name)));
                const saved = policy.settings;
                secondary.value = policy.models.includes(saved.secondary) ? saved.secondary : '';
                attempts.value = saved.attempts;
                searches.value = saved.searches;
                automatic.checked = saved.automatic;
                escalate.checked = saved.escalate;
                calculate();
                status.textContent = saved.secondary && !secondary.value
                    ? 'The saved secondary model is unavailable. Escalation is paused.'
                    : save ? 'Verification settings saved.' : '';
                fields.hidden = false;
            } catch (error) {
                status.textContent = error.message;
            } finally {
                fields.inert = false;
            }
        }
        box.addEventListener('toggle', () => { if (box.open && !policy) configure(false); });
        fields.addEventListener('change', () => { calculate(); status.textContent = 'Unsaved verification settings'; });
        control('save-policy').addEventListener('click', () => configure(true));
    }
    function initialize(message, selectedStrategy) {
        initializeReferencePolicy();
        const source = find('[data-model-plans]');
        plans = JSON.parse(source.textContent);
        const selected = selectedStrategy || preference();
        if (Object.hasOwn(plans, selected)) strategyInput().value = selected;
        stale = source.dataset.unverified === '1';
        clearTimeout(expiry);
        if (!stale) {
            expiry = setTimeout(() => {
                if (!busy) showFailure('Model information expired. Refresh to verify proposals.', 'check_health');
            }, Math.max(0, Date.parse(source.dataset.validUntil) - Date.now()));
        }
        helpEvents?.abort();
        helpEvents = new AbortController();
        bindHelp();
        const profiles = JSON.parse(find('[data-model-health]').textContent);
        rows = new Map();
        for (const select of all('select[data-key]')) {
            const {key, saved, proposed, profile, origin, fallbacks, routing, savedFallback = ''} = select.dataset;
            const element = select.closest('tr');
            rows.set(key, {key, saved, proposed, select, element, origin, routing: routing && JSON.parse(routing), savedFallback, checks: profiles[profile],
                fallbacks: JSON.parse(fallbacks), feature: element.querySelector('strong').textContent});
            if (staged.get(key) === saved && fallbackFor(rows.get(key)) === savedFallback) {
                pendingFallbacks.delete(key);
                staged.delete(key);
                accepted.delete(key);
            }
        }
        const savedCounts = {Issues: 0};
        for (const row of rows.values()) {
            countHealth(savedCounts, row.checks[row.saved]?.status || 'Unavailable',
                fallbackIssueFor(row, row.saved, row.savedFallback));
        }
        window.modelNavigation?.update(stale ? null : savedCounts, source.dataset.validUntil);
        selectPlan();
        update(message);
        if (stale) showFailure('Unable to verify proposals. Check access and retry.', 'check_health');
    }

    function reviewCount() {
        const boxes = all('[data-choices] input');
        // A checked parent also changes features that inherit its model.
        // Keep those child checkboxes in sync with what Save will actually do.
        const chosen = new Set(boxes.filter(box => box.checked && !box.disabled).map(box => box.value));
        for (const box of boxes) {
            const row = rows.get(box.value);
            const parent = rows.get(fallbackKey(row, chosen));
            const linked = !staged.has(row.key) && parent?.proposed === row.proposed;
            if (linked && !box.disabled) {
                box.dataset.independent = String(box.checked);
                box.checked = true;
            } else if (!linked && box.disabled) {
                box.checked = box.dataset.independent === 'true';
            }
            box.disabled = linked;
        }
        const total = boxes.filter(box => box.checked).length;
        find('[data-select-all]').checked = total === boxes.length;
        find('[data-select-all]').indeterminate = total > 0 && total < boxes.length;
        find('[data-apply]').disabled = !total;
        find('[data-apply]').textContent = 'Apply Selected (' + total + ')';
    }

    function review() {
        find('[data-review-strategy]').textContent = strategyName();
        find('[data-review-cost]').textContent = costAdvice[strategyInput().value];
        const list = find('[data-choices]');
        list.replaceChildren();
        for (const row of rows.values()) {
            const {key, select, proposed, element, checks, feature} = row;
            if (element.querySelector('.chatgpt-model-use-proposed-btn').disabled) continue;
            const label = document.createElement('label');
            const status = checks[select.value].status === 'Supported' && fallbackFor(row) &&
                !row.routing[select.value]?.includes(fallbackFor(row)) ? 'Fallback issue' : checks[select.value].status;
            const box = Object.assign(document.createElement('input'), {type: 'checkbox', value: key, checked: status !== 'Supported'});
            const detail = document.createElement('span');
            const fallback = rows.get(fallbackKey(row, rows));
            const follows = fallback && !staged.has(key) && (row.origin === 'default' || row.origin.startsWith('fallback: '));
            detail.append(Object.assign(document.createElement('strong'), {textContent: feature + ' · ' + status}),
                document.createTextNode(row.routing
                    ? routeName(select.value, fallbackFor(row)) + ' → ' + routeName(proposed, row.proposedFallback)
                    : select.value + ' → ' + proposed),
                Object.assign(document.createElement('small'), {textContent:
                    element.querySelector('.chatgpt-model-proposed small').textContent +
                    (fallbackFor(row) && !row.adaptive ? ' This will disable Smart Adaptive.' : '') +
                    (follows ? ' Inherits changes to ' + fallback.feature + '.' : '')}));
            label.append(box, detail);
            list.append(label);
        }
        reviewCount();
        find('[data-review]').showModal();
    }

    panel.addEventListener('change', event => {
        const target = event.target;
        if (target.matches('select[data-key]')) {
            const row = rows.get(target.dataset.key);
            const disabled = Boolean(fallbackFor(row));
            stage(row, target.value);
            update(disabled ? 'Primary changed. Fallback turned off pending save.' : '');
        } else if (target.matches('[data-fallback-for]')) {
            const row = rows.get(target.dataset.fallbackFor);
            stage(row, row.select.value, false, target.value);
            update();
        } else if (target.name === 'strategy') {
            preference(target.value);
            selectPlan();
            update();
            if (stale) requestAction('check_health');
        } else if (target.name === 'show_advanced_models') {
            for (const row of rows.values()) options(row, row.select.value);
            update();
        } else if (target.closest('[data-review]')) {
            if (target.matches('[data-select-all]')) {
                for (const box of all('[data-choices] input')) {
                    box.disabled = false;
                    box.checked = target.checked;
                }
            }
            reviewCount();
        }
    });

    panel.addEventListener('click', event => {
        const button = event.target.closest('button');
        if (!button || busy) return;
        if (button.dataset.filter) {
            filter = button.dataset.filter;
            update();
        } else if (button.matches('[data-undo]')) {
            staged.clear();
            pendingFallbacks.clear();
            accepted.clear();
            update('Pending changes discarded');
        } else if (button.matches('.chatgpt-model-use-proposed-btn')) {
            const row = rows.get(button.closest('tr').querySelector('select').dataset.key);
            stage(row, row.proposed, true);
            update();
        } else if (button.matches('[data-clear-all]')) {
            const toggle = find('[data-select-all]');
            toggle.checked = false;
            toggle.dispatchEvent(new Event('change', {bubbles: true}));
        } else if (button.matches('[data-retry]')) requestAction(retry);
        else if (button.matches('[data-bulk]')) review();
        else if (button.matches('[data-cancel]')) find('[data-review]').close();
        else if (button.matches('[data-apply]')) {
            const selected = all('[data-choices] input:checked:enabled').map(box => rows.get(box.value));
            selected.sort((a, b) => a.fallbacks.length - b.fallbacks.length);
            for (const row of selected) stage(row, row.proposed, true);
            find('[data-review]').close();
            update('Review before saving');
        }
    });

    function showFailure(message, action) {
        retry = action;
        if (action !== 'save') {
            stale = true;
            window.modelNavigation?.update(null);
            find('[data-review]').close();
            clearTimeout(expiry);
        }
        const alert = find('[data-model-error]');
        alert.querySelector('span').textContent = message;
        alert.hidden = false;
        update();
    }

    panel.addEventListener('submit', event => {
        event.preventDefault();
        if (event.submitter) requestAction(event.submitter.value);
    });

    async function requestAction(action) {
        if (busy || !action) return;
        const form = find('form');
        const saving = action === 'save';
        if (saving && find('[value=save]').disabled) return;
        const refreshing = action === 'refresh_recommendations';
        const strategy = strategyInput().value;
        const data = new FormData();
        data.set('action', action);
        data.set('strategy', strategy);
        if (find('[name=show_advanced_models]').checked) data.set('show_advanced_models', '1');
        if (saving) {
            for (const [key, value] of staged) {
                data.set('model_' + key, value);
                data.set('original_' + key, rows.get(key).saved);
                const row = rows.get(key);
                if (row.routing) {
                    data.set('adaptive_' + key, fallbackFor(row));
                    data.set('original_fallback_' + key, row.savedFallback);
                }
                if (accepted.has(key)) data.set('proposed_' + key, '1');
            }
        }
        busy = true;
        form.inert = true;
        form.setAttribute('aria-busy', 'true');
        find('[data-model-error]').hidden = true;
        const progress = find('[data-progress]');
        progress.textContent = saving ? 'Saving…' : refreshing ? 'Refreshing recommendations…' : 'Checking models…';
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 30000);
        try {
            const response = await fetch(form.getAttribute('action'), {
                method: 'POST', headers: {'X-Model-Panel': '1'}, body: data, signal: controller.signal,
            });
            const result = await response.json();
            if (!response.ok || !result.ok) throw new Error(result.errors?.join(' ') || result.error || 'Unable to update models.');
            const fresh = new DOMParser().parseFromString(result.html, 'text/html').querySelector('[data-chatgpt-models-panel]');
            if (!fresh) throw new Error('Unable to read model status. Reload to verify settings.');
            if (!saving && result.unverified) {
                const warning = fresh.querySelector('.chatgpt-model-message.warning');
                throw new Error(warning?.textContent || 'Could not verify the model list.');
            }
            if (!saving) {
                for (const select of fresh.querySelectorAll('select[data-key]')) {
                    const {key, saved, savedFallback = ''} = select.dataset;
                    const previous = rows.get(key);
                    if (staged.has(key) && (saved !== previous.saved || savedFallback !== previous.savedFallback)) {
                        throw new Error('Another session changed these models. Reload before saving.');
                    }
                }
            }
            if (saving) {
                staged.clear();
                pendingFallbacks.clear();
                accepted.clear();
            }
            const expanded = find('.adaptive-performance').open;
            panel.replaceChildren(...fresh.childNodes);
            find('.adaptive-performance').open = expanded;
            initialize('', strategy);
            find('[data-progress]').textContent = saving ? 'Models saved' : refreshing
                ? 'Recommendations updated for ' + rows.size + ' features.' : 'Models checked';
            find('button[value="' + action + '"]')?.focus({preventScroll: true});
        } catch (error) {
            const detail = error instanceof SyntaxError ? 'Check your session and try again.'
                : error.name === 'AbortError' ? 'Request timed out.' : error.message;
            showFailure(saving ? detail : 'Previous proposals are unverified. ' + detail, action);
            find('[data-model-error]').scrollIntoView({block: 'nearest'});
        } finally {
            clearTimeout(timer);
            progress.textContent = '';
            form.inert = false;
            form.removeAttribute('aria-busy');
            busy = false;
        }
    }
    window.addEventListener('beforeunload', event => {
        if (!staged.size) return;
        event.preventDefault();
        event.returnValue = true;
    });
    initialize();
})();
