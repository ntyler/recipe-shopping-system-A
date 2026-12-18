import {reviewSelection} from './recipe-step-suggestions.js';
import {normalizedName} from './recipe-preview-step-detection.js';
import {resolutionHtml,resolutionPicker,bindResolution} from './recipe-step-resolution.js';

const esc = recipePreviewEscapeHtml;
const labels = {time:'Time',temperature:'Temperature',section:'Section',ingredient:'Ingredient',equipment:'Equipment'};
const selectable = item => item.unresolved ? item.ref && !item.assigned && !item.ignored : item.value;

function summary(cards,changes,selected,unresolved) {
    const count = (n,singular,plural = singular+'s') => n ? `<span><b>${n}</b> ${n===1?singular:plural}</span>` : '';
    const total = key => selected.filter(c => c.key === key && !c.remove).length;
    const staged = key => new Set(selected.filter(c => c.key === key && c.ref?.staged).map(c => c.ref)).size;
    const missing = new Set(unresolved.filter(c => c.status === 'Missing')
        .map(c => c.key + '/' + normalizedName(c.hint || c.value)));
    return count(cards.length,'step analyzed','steps analyzed') + count(total('section'),'section')
        + count(total('time'),'time') + count(total('temperature'),'temperature')
        + count(total('ingredient'),'ingredient link') + count(total('equipment'),'equipment link')
        + count(staged('ingredient'),'new ingredient') + count(staged('equipment'),'new equipment item')
        + count(selected.filter(c => c.remove).length,'link removal')
        + count(missing.size,'missing item') + count(unresolved.filter(c => c.candidates.length).length,'ambiguous match','ambiguous matches')
        + count(changes.filter(c => c.ignored).length,'ignored','ignored');
}

function badge(entry,change) {
    let status = change.status;
    if (change.ignored) status = 'Ignored';
    else if (change.assigned) status = 'Already assigned';
    else if (change.duplicate) status = 'Duplicate link';
    else if (change.ref) status = change.ref.staged ? (change.checked ? 'Ready to add' : 'Staged') : 'Matched';
    else if (change.mode === 'match' || (change.choices && !change.value)) status = 'Needs selection';
    else if (change.choices && !change.previous) status = 'Detected';
    const tag = entry.querySelector('.analysis-line small');
    tag.textContent = status;
    if (change.ignored || change.assigned || change.duplicate) tag.className = '';
    else if (change.remove) tag.className = 'removal';
    else if (change.previous || (change.unresolved && !change.ref) || !change.value) tag.className = 'needs-review';
    else if (status === 'AI suggested') tag.className = 'ai';
    else tag.className = change.ref || status === 'Detected' ? 'clear' : '';
}

function suggestion(change,index) {
    const {key,previous,value,proof,status,unresolved,remove,choices,origin} = change;
    const literal = proof.toLowerCase() === value?.toLowerCase();
    const evidence = origin === 'Inherited' ? proof : origin === 'AI suggested' ? origin
        : literal ? '' : '“' + proof + '”';
    const display = choices ? `<select aria-label="Choose ${labels[key].toLowerCase()}"><option value="">Choose one</option>
        ${choices.map(choice => `<option>${esc(choice)}</option>`).join('')}</select>`
        : `<strong>${remove?'Remove ':''}${esc(value)}</strong>`;
    return `<div class="analysis-change" data-index="${index}">
        <div class="analysis-line">
            <label><input type="checkbox" aria-label="${recipePreviewEscapeAttribute(labels[key]+' · '+(value || 'Choose one'))}">
                <span>${labels[key]}</span></label>
            <div class="analysis-value">${previous ? `<del>${esc(previous)}</del> → ` : ''}${display}</div>
            <small></small>
        </div>
        ${evidence && evidence !== status ? `<div class="analysis-proof">${esc(evidence)}</div>` : ''}
        ${unresolved ? resolutionHtml(change) : ''}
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

export function renderReview(form,recipe,cards,notice,add,local,references) {
    const body = form.querySelector('.quick-fields');
    const submit = form.querySelector('[type=submit]');
    const changes = cards.flatMap(card => card.changes);
    const box = form.closest('dialog');
    body.innerHTML = `${notice ? `<p class="analysis-notice" role="status">${esc(notice)} Showing local detections only. Contextual AI suggestions are unavailable.</p>` : ''}
        <div class="analysis-summary"></div>
        ${changes.length ? `<div class="analysis-controls">
            <button type="button" data-clear-matches>Accept all clear matches</button>
            <button type="button" data-all>Select All</button><button type="button" data-none>Clear All</button>
            <button type="button" data-open>Expand All</button><button type="button" data-close>Collapse All</button>
        </div>
        <small>Review each missing or ambiguous item. Only checked changes apply. Replacements and removals require individual approval.</small>`
        : '<p role="status">No new suggestions. Your draft is unchanged.</p>'}
        ${cards.map(cardHtml).join('')}`;
    const count = document.createElement('span');
    count.setAttribute('role','status');
    form.querySelector('footer').prepend(count);
    submit.textContent = 'Apply Selected Changes';
    submit.hidden = !changes.length;
    const panels = [...body.querySelectorAll('.analysis-card')];
    const rows = [];
    const bindPicker = resolutionPicker(box,recipe,references);
    let review;
    const duplicate = (number,change,ref) => review.duplicate(number,change,ref);
    const help = document.createElement('small');
    help.textContent = local ? 'Confirm with Done' : 'Draft only · Choose ' + (recipeAiPreview() ? 'Save Changes' : 'Save Recipe') + ' to keep edits.';
    function refresh() {
        review = reviewSelection(cards);
        const selection = review.selected;
        const selected = [...selection.values()];
        const unresolved = changes.filter(c => c.unresolved && !c.ignored && !c.ref);
        const added = new Set(selected.filter(c => c.ref?.staged).map(c => c.ref)).size;
        submit.disabled = !selection.size;
        body.querySelector('.analysis-summary').innerHTML = summary(cards,changes,selected,unresolved);
        count.textContent = [selection.size + ' selected',added && added + ' new ' + (added === 1 ? 'item' : 'items'),
            unresolved.length && unresolved.length + ' unresolved ' + (unresolved.length === 1 ? 'link' : 'links') + ' will be skipped'].filter(Boolean).join(' · ');
        count.append(help);
        panels.forEach((panel,i) => {
            const items = cards[i].changes;
            panel.querySelector('summary small').textContent = items.filter(c => selection.has(c)).length + ' of ' + items.length + ' selected';
        });
        for (const {entry,change,number,checkbox,update} of rows) {
            change.duplicate = change.ref && !change.assigned && duplicate(number,change,change.ref);
            if (change.duplicate) change.checked = false;
            checkbox.checked = selection.has(change);
            checkbox.disabled = !selectable(change) || change.duplicate;
            badge(entry,change);
            update?.();
        }
    }
    panels.forEach((panel,i) => {
        const card = cards[i];
        panel.querySelectorAll('.analysis-change').forEach((entry,j) => {
            const change = card.changes[j];
            const checkbox = entry.querySelector('[type=checkbox]');
            checkbox.onchange = () => {
                change.checked = checkbox.checked;
                refresh();
            };
            if (change.choices) entry.querySelector('select').onchange = event => {
                change.value = event.target.value;
                change.checked = !!change.value;
                refresh();
            };
            const update = change.unresolved ? bindResolution(entry,change,card.number,
                {box,recipe,references,bindPicker,add,refresh,duplicate}) : null;
            rows.push({entry,change,number:card.number,checkbox,update});
        });
    });
    if (changes.length) {
        function bulk(mode) {
            changes.forEach(change => {
                if (mode === 'none') change.checked = false;
                else if (!change.previous && !change.remove && !change.unresolved && !change.choices
                    && selectable(change) && (change.clear || mode === 'all')) change.checked = true;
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
