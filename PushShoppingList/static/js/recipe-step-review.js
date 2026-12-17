import {selectedChanges} from './recipe-step-suggestions.js';
import {normalizedName} from './recipe-preview-step-detection.js';

const esc = recipePreviewEscapeHtml;
const labels = {time:'Time',temperature:'Temperature',section:'Section',ingredient:'Ingredient',equipment:'Equipment'};
const selectable = item => item.unresolved ? item.match : item.value;

function summary(cards,changes) {
    const count = (n,singular,plural = singular+'s') => n ? `<span><b>${n}</b> ${n===1?singular:plural}</span>` : '';
    const total = key => changes.filter(c => c.key === key && !c.unresolved).length;
    const missing = new Set(changes.filter(c => c.status === 'Missing')
        .map(c => c.key + '/' + normalizedName(c.hint || c.value)));
    return count(cards.length,'step analyzed','steps analyzed') + count(total('section'),'section')
        + count(total('time'),'time') + count(total('temperature'),'temperature')
        + count(total('ingredient'),'ingredient link') + count(total('equipment'),'equipment link')
        + count(missing.size,'missing item');
}

function suggestion(change) {
    const {key,previous,value,proof,status,hint,unresolved,remove,choices,origin} = change;
    const needsReview = unresolved || previous || choices || remove;
    const literal = proof.toLowerCase() === value?.toLowerCase();
    const evidence = origin === 'Inherited' ? proof : origin === 'AI suggested' ? origin
        : literal && !unresolved ? '' : '“' + proof + '”';
    const display = choices ? `<select aria-label="Choose ${labels[key].toLowerCase()}"><option value="">Choose one</option>
        ${choices.map(choice => `<option>${esc(choice)}</option>`).join('')}</select>`
        : `<strong>${remove?'Remove ':''}${esc(value)}</strong>`;
    return `<div class="analysis-change">
        <div class="analysis-line">
            <label><input type="checkbox" aria-label="${recipePreviewEscapeAttribute(labels[key]+' · '+(value || 'Choose one'))}">
                <span>${labels[key]}</span></label>
            <div class="analysis-value">${previous ? `<del>${esc(previous)}</del> → ` : ''}${display}</div>
            <small class="${needsReview?'needs-review':change.clear?'clear':''}">${status}</small>
        </div>
        ${evidence && evidence !== status ? `<div class="analysis-proof">${esc(evidence)}</div>` : ''}
        ${unresolved ? `<div class="analysis-resolve">
            <span>${change.candidates.length ? 'Multiple recipe matches' : 'No matching recipe item'}${hint ? ' · Master match — '+esc(hint) : ''}</span>
            ${change.candidates.length ? '' : '<button type="button" data-add>Add to Recipe</button>'}
            <select aria-label="Match Existing"></select><button type="button" data-ignore>Ignore</button>
        </div>` : ''}
    </div>`;
}

function cardHtml(card) {
    return `<details class="analysis-card" open>
        <summary><strong>Step ${card.number}</strong><small></small></summary>
        <p>${esc(card.text)}</p>
        ${card.assigned.length ? `<p class="analysis-assigned">Already assigned · ${esc(card.assigned.join(' · '))}</p>` : ''}
        ${card.changes.map(suggestion).join('') || '<p class="analysis-assigned">No new suggestions for this step.</p>'}
    </details>`;
}

export function renderReview(form,recipe,cards,notice,add,local) {
    const body = form.querySelector('.quick-fields');
    const submit = form.querySelector('[type=submit]');
    const changes = cards.flatMap(card => card.changes);
    const options = {ingredient:recipe.ingredient.map(item => item.name),equipment:recipe.equipment.map(item => item.name)};
    body.innerHTML = `${notice ? `<p class="analysis-notice" role="status">${esc(notice)} Showing local detections only. Contextual AI suggestions are unavailable.</p>` : ''}
        <div class="analysis-summary">${summary(cards,changes)}</div>
        ${changes.length ? `<div class="analysis-controls">
            <button type="button" data-clear-matches>Accept all clear matches</button>
            <button type="button" data-all>Select All</button><button type="button" data-none>Clear All</button>
            <button type="button" data-open>Expand All</button><button type="button" data-close>Collapse All</button>
        </div>
        <small>Check suggestions to accept them. Review replacements, removals and missing items individually.</small>`
        : '<p role="status">No new suggestions. Your draft is unchanged.</p>'}
        ${cards.map(cardHtml).join('')}`;
    const count = document.createElement('span');
    count.setAttribute('role','status');
    form.querySelector('footer').prepend(count);
    submit.textContent = 'Apply Selected Changes';
    submit.hidden = !changes.length;
    const entries = [...body.querySelectorAll('.analysis-change')];
    const panels = [...body.querySelectorAll('details')];
    function refresh() {
        const total = selectedChanges(cards).length;
        submit.disabled = !total;
        count.textContent = total + ' selected' + (local ? ' · Confirm with Done' : ' · Draft only');
        panels.forEach((panel,i) => {
            const rows = cards[i].changes;
            panel.querySelector('summary small').textContent = rows.filter(row => row.checked).length + ' of ' + rows.length + ' selected';
        });
        entries.forEach((entry,i) => {
            const change = changes[i];
            const checkbox = entry.querySelector('input');
            checkbox.checked = change.checked;
            checkbox.disabled = !selectable(change);
        });
    }
    function matchOptions(change,select) {
        const names = [...new Set([...change.candidates,...options[change.key]])];
        select.replaceChildren(new Option('Match Existing',''),...names.map(name => new Option(name,name)));
        select.value = change.match || '';
        select.disabled = !names.length;
    }
    entries.forEach((entry,i) => {
        const change = changes[i];
        entry.querySelector('input').onchange = event => {
            change.checked = event.target.checked;
            refresh();
        };
        if (change.choices) entry.querySelector('select').onchange = event => {
            change.value = event.target.value;
            change.checked = !!change.value;
            refresh();
        };
        if (!change.unresolved) return;
        const select = entry.querySelector('select');
        matchOptions(change,select);
        const choose = name => {
            change.match = name;
            change.checked = !!name;
            select.value = name;
            refresh();
        };
        select.onchange = () => choose(select.value);
        entry.querySelector('[data-ignore]').onclick = () => {
            choose('');
            entry.hidden = true;
        };
        const button = entry.querySelector('[data-add]');
        if (button) button.onclick = () => add(change,name => {
            options[change.key].push(name);
            changes.forEach((other,j) => {
                if (!other.unresolved || other.key !== change.key) return;
                matchOptions(other,entries[j].querySelector('select'));
                if (other.value === change.value) {
                    entries[j].querySelector('[data-add]')?.setAttribute('disabled','');
                    if (!other.match) {
                        other.match = name;
                        entries[j].querySelector('select').value = name;
                    }
                }
            });
            button.textContent = 'Ready to add';
            choose(name);
        });
    });
    if (changes.length) {
        function bulk(mode) {
            changes.forEach((change,i) => {
                if (mode === 'none') change.checked = false;
                else if (change.clear || (mode === 'all' && !change.previous && !change.remove && !change.unresolved
                    && !change.choices && !entries[i].hidden && selectable(change))) change.checked = true;
            });
            refresh();
        }
        body.querySelector('[data-clear-matches]').onclick = () => bulk('clear');
        body.querySelector('[data-all]').onclick = () => bulk('all');
        body.querySelector('[data-none]').onclick = () => bulk('none');
        body.querySelector('[data-open]').onclick = () => panels.forEach(panel => panel.open = true);
        body.querySelector('[data-close]').onclick = () => panels.forEach(panel => panel.open = false);
    }
    refresh();
}
