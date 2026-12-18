(() => {
    const panel = document.querySelector('[data-chatgpt-models-panel]');
    if (!panel) return;
    const find = selector => panel.querySelector(selector);
    const all = selector => [...panel.querySelectorAll(selector)];
    const staged = new Map();
    let rows, filter = 'All', busy = false;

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

    function stage(row, value) {
        if (value === inherited(row)) staged.delete(row.key);
        else staged.set(row.key, value);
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

    function update(message = '') {
        const counts = {All: rows.size, Issues: 0};
        let pending = 0, invalid = false, visible = 0, replacements = 0;
        for (const row of rows.values()) {
            const {key, saved, element, proposed, select, checks} = row;
            const value = staged.get(key) || inherited(row);
            const change = value !== saved;
            // A pending model may disappear from the catalog during refresh.
            if (!checks[value]) checks[value] = {status: 'Unavailable', reason: 'Missing from the refreshed list.'};
            const check = checks[value];
            const issue = check.status !== 'Supported';
            counts[check.status] = (counts[check.status] || 0) + 1;
            if (issue) counts.Issues++;
            if (change) pending++;
            if (change && !check.selectable) invalid = true;
            element.hidden = !(filter === 'All' || filter === check.status || (filter === 'Issues' && issue));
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
            note.textContent = change ? (staged.has(key) ? 'Pending' : 'Pending via fallback') + ' · Saved as ' + saved : '';
            element.querySelector('[data-source]').textContent = 'Source: ' + (staged.has(key) ? 'pending override' : row.origin);
            const temperature = element.querySelector('[data-temperature]');
            if (temperature) temperature.textContent = 'Temperature: ' + (value.startsWith('gpt-5') ? 'no' : 'yes');
            const use = element.querySelector('.chatgpt-model-use-proposed-btn');
            const valid = checks[proposed]?.status === 'Supported';
            use.disabled = !valid || value === proposed;
            use.textContent = !valid ? 'No replacement' : value === proposed ? '✓ Matches recommendation' : 'Use Proposed Model';
            if (!use.disabled) replacements++;
        }
        for (const button of all('[data-filter]')) {
            const name = button.dataset.filter;
            button.setAttribute('aria-pressed', String(name === filter));
            button.querySelector('b').textContent = counts[name] || 0;
        }
        find('[data-empty]').hidden = visible > 0;
        find('[data-bulk]').disabled = replacements === 0;
        for (const undo of all('[data-undo]')) undo.disabled = !staged.size;
        for (const save of all('[value=save]')) save.disabled = !staged.size || invalid;
        const summary = pending ? pending + ' pending · ' + counts.Issues + ' remaining issues' : 'No pending changes';
        const guidance = invalid ? 'Review unsupported selections before saving.' : message;
        for (const output of all('[data-changes]')) output.textContent = [guidance, summary].filter(Boolean).join(' · ');
    }

    function initialize(message) {
        const profiles = JSON.parse(find('[data-model-health]').textContent);
        rows = new Map();
        for (const select of all('select[data-key]')) {
            const {key, saved, proposed, profile, origin, fallbacks} = select.dataset;
            const element = select.closest('tr');
            rows.set(key, {key, saved, proposed, select, element, origin, checks: profiles[profile],
                fallbacks: JSON.parse(fallbacks), feature: element.querySelector('strong').textContent});
            if (staged.get(key) === saved) staged.delete(key);
        }
        update(message);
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
        const list = find('[data-choices]');
        list.replaceChildren();
        for (const row of rows.values()) {
            const {key, select, proposed, element, checks, feature} = row;
            if (element.querySelector('.chatgpt-model-use-proposed-btn').disabled) continue;
            const label = document.createElement('label');
            const status = checks[select.value].status;
            const box = Object.assign(document.createElement('input'), {type: 'checkbox', value: key, checked: status !== 'Supported'});
            const detail = document.createElement('span');
            const fallback = rows.get(fallbackKey(row, rows));
            const follows = fallback && !staged.has(key) && (row.origin === 'default' || row.origin.startsWith('fallback: '));
            detail.append(Object.assign(document.createElement('strong'), {textContent: feature + ' · ' + status}),
                document.createTextNode(select.value + ' → ' + proposed),
                Object.assign(document.createElement('small'), {textContent:
                    element.querySelector('.chatgpt-model-proposed small').textContent +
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
            stage(rows.get(target.dataset.key), target.value);
            update();
        } else if (target.name === 'show_advanced_models') {
            for (const row of rows.values()) options(row, row.select.value);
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
            update('Pending changes discarded');
        } else if (button.matches('.chatgpt-model-use-proposed-btn')) {
            const row = rows.get(button.closest('tr').querySelector('select').dataset.key);
            stage(row, row.proposed);
            update();
        } else if (button.matches('[data-bulk]')) review();
        else if (button.matches('[data-cancel]')) find('[data-review]').close();
        else if (button.matches('[data-apply]')) {
            const selected = all('[data-choices] input:checked:enabled').map(box => rows.get(box.value));
            selected.sort((a, b) => a.fallbacks.length - b.fallbacks.length);
            for (const row of selected) stage(row, row.proposed);
            find('[data-review]').close();
            update('Review before saving');
        }
    });

    panel.addEventListener('submit', async event => {
        event.preventDefault();
        if (busy) return;
        const form = event.target;
        const action = event.submitter?.value;
        if (!action) return;
        const saving = action === 'save';
        const data = new FormData();
        data.set('action', action);
        if (find('[name=show_advanced_models]').checked) data.set('show_advanced_models', '1');
        if (saving) {
            for (const [key, value] of staged) {
                data.set('model_' + key, value);
                data.set('original_' + key, rows.get(key).saved);
            }
        }
        busy = true;
        form.inert = true;
        form.setAttribute('aria-busy', 'true');
        find('[data-model-error]').hidden = true;
        for (const output of all('[data-changes]')) output.textContent = saving ? 'Saving…' : 'Checking models…';
        try {
            const response = await fetch(form.getAttribute('action'), {method: 'POST', headers: {'X-Model-Panel': '1'}, body: data});
            const result = await response.json();
            if (!response.ok || !result.ok) throw new Error(result.errors?.join(' ') || result.error || 'Unable to update models.');
            const fresh = new DOMParser().parseFromString(result.html, 'text/html').querySelector('[data-chatgpt-models-panel]');
            if (!fresh) throw new Error('Unable to read model status. Reload to verify settings.');
            if (saving) staged.clear();
            panel.replaceChildren(...fresh.childNodes);
            const refreshMessage = action.includes('mappings') ? 'Recommendations refreshed' : 'Models checked';
            initialize(saving ? 'Models saved' : find('.chatgpt-model-message.warning') ? 'Check incomplete' : refreshMessage);
            find('[value="' + action + '"]')?.focus({preventScroll: true});
        } catch (error) {
            update();
            const alert = find('[data-model-error]');
            alert.textContent = error instanceof SyntaxError ? 'Unable to read the response. Check your session.' : error.message;
            alert.hidden = false;
            alert.scrollIntoView({block: 'nearest'});
        } finally {
            form.inert = false;
            form.removeAttribute('aria-busy');
            busy = false;
        }
    });
    initialize();
})();
