import {createPreviewPicker} from './recipe-preview-picker.js';
import {bindViewer,imageUrl} from './recipe-preview-image.js';
import {referenceDetail,referenceElement} from './recipe-preview-step-editor.js';
import {normalizedName} from './recipe-preview-step-detection.js';

const esc = recipePreviewEscapeHtml;
const attr = recipePreviewEscapeAttribute;

export function resolutionHtml({key,value,candidates,hint}) {
    const ambiguous = candidates.length > 0;
    const help = ambiguous ? 'Several recipe items could match.' : 'No exact match in this recipe.';
    return `<div class="analysis-resolve">
        <small>${help}${hint ? ' Suggested master record · ' + esc(hint) : ''}</small>
        <div class="analysis-actions" role="group" aria-label="Resolve ${attr(value)}">
            ${ambiguous ? '' : `<button type="button" data-mode="add">Add new ${key}</button>`}
            <button type="button" data-mode="match">Match existing ${key}</button>
            <button type="button" data-mode="ignore">Ignore suggestion</button>
        </div>
        <label class="quick-picker-lookup" hidden>Match to recipe ${key}
            <input type="text" placeholder="Search recipe ${key === 'ingredient' ? 'ingredients' : 'equipment'}…">
        </label>
        <div class="analysis-reference" hidden></div>
        <small class="analysis-outcome" aria-live="polite"></small>
    </div>`;
}

function optionHtml({ref,kind,candidate,selected,assigned,detail},id) {
    const food = kind === 'ingredient';
    const local = food ? recipeIngredientImageUrl(ref.item) : ref.item.equipment_image_url;
    const src = imageUrl(ref.change?.mode !== 'remove' && local) || imageUrl(ref.master?.image_url);
    const badge = assigned ? 'Already assigned' : ref.staged ? 'Staged' : candidate ? 'Possible match' : '';
    return `<button type="button" role="option" tabindex="-1" id="${id}" aria-selected="${selected}"
        class="recipe-edit-ingredient-master-option${selected ? ' is-selected' : ''}">
        <span class="recipe-edit-ingredient-master-media" aria-hidden="true">
            ${src ? `<img loading="lazy" src="${attr(recipeImageVariantUrl(src,'thumb'))}" alt="" referrerpolicy="no-referrer">`
                : recipeEditSvgIcon(food ? 'basket' : 'whisk')}
        </span>
        <span class="recipe-edit-ingredient-master-copy"><strong>${esc(ref.name)}</strong>
            ${detail ? `<span>${esc(detail)}</span>` : ''}</span>
        <span>${badge}</span>
        <span class="recipe-edit-ingredient-master-check" aria-hidden="true">${recipeEditSvgIcon('check')}</span>
    </button>`;
}

// Reuse the recipe picker, but only search this draft and items staged in this review.
// Text is a filter. A link always requires choosing an actual result.
export function resolutionPicker(box,recipe,references) {
    bindViewer(box);
    const rows = new Map();
    const picker = createPreviewPicker(box,{
        kind:'step-match',title:'Recipe items',optionHtml,empty:'No matching recipe items.',
        options(query,filter,field) {
            const {change,assigned} = rows.get(field);
            const kind = change.key;
            const term = filter ? query.trim().toLowerCase() : '';
            const matches = [];
            references[kind].forEach((ref,i) => {
                const detail = referenceDetail(kind,ref);
                const terms = [ref.name,detail,ref.master?.name,...(recipe[kind][i]?.aliases || [])];
                if (term && !terms.some(t => t?.toLowerCase().includes(term))) return;
                matches.push({ref,kind,detail,candidate:change.candidates.includes(ref.name),
                    selected:ref === change.ref,assigned:assigned(ref)});
            });
            matches.sort((a,b) => Number(b.candidate) - Number(a.candidate));
            return {matches,status:matches.length + (matches.length === 1 ? ' result' : ' results')};
        },
        onSelect(field,{ref}) { rows.get(field).choose('match',ref); },
        onClose(field) { field.value = rows.get(field).change.ref?.name || ''; },
    });
    return (field,row) => {
        rows.set(field,row);
        picker.bind(field);
        field.addEventListener('input',() => {
            if (row.change.ref) row.choose('match');
        });
        field.addEventListener('keydown',event => {
            if (event.key === 'Enter') event.preventDefault();
        });
    };
}

function outcome(change,number) {
    const {key,ref,ignored,assigned,checked,duplicate} = change;
    if (ignored) return 'Ignored. No changes to this step.';
    if (!ref) return change.mode === 'match' ? 'Select a result to link it to Step ' + number + '.' : 'Skipped unless you choose an action.';
    if (assigned) return '“' + ref.name + '” is already assigned to Step ' + number + '. No change needed.';
    if (duplicate) return 'Already selected for Step ' + number + '. This link will be applied once.';
    if (!checked) return 'Unchecked. This link will be skipped.';
    return ref.staged
        ? `Will add ${ref.name} to the recipe and link it to Step ${number}.`
        : `Will link ${ref.name} to Step ${number}. No new ${key} will be added.`;
}

export function bindResolution(entry,change,number,{box,recipe,references,bindPicker,add,refresh,duplicate}) {
    const kind = change.key;
    const refs = references[kind];
    const current = new Set(recipe.steps[number-1][kind].map(normalizedName));
    const assigned = ref => current.has(normalizedName(ref.name));
    const field = entry.querySelector('.quick-picker-lookup input');
    const preview = entry.querySelector('.analysis-reference');
    const actions = entry.querySelectorAll('[data-mode]');
    const addButton = entry.querySelector('[data-mode=add]');
    const ignore = entry.querySelector('[data-mode=ignore]');
    const message = entry.querySelector('.analysis-outcome');
    const stagedMatch = () => refs.find(ref => ref.staged &&
        normalizedName(ref.name) === normalizedName(change.hint || change.value));
    const outcomeId = 'analysis-outcome-' + number + '-' + entry.dataset.index;
    message.id = outcomeId;
    entry.querySelector('[type=checkbox]').setAttribute('aria-describedby',outcomeId);
    field.setAttribute('aria-describedby',outcomeId);
    const edit = document.createElement('button');
    edit.type = 'button';
    edit.textContent = 'Edit staged ' + kind;
    edit.onclick = () => add(change,refresh,change.ref);
    let displayed;
    function choose(mode,ref) {
        change.mode = mode;
        change.ref = ref;
        change.ignored = mode === 'ignore';
        change.assigned = !!ref && assigned(ref);
        change.checked = !!ref && !change.assigned && !duplicate(number,change,ref);
        refresh();
    }
    bindPicker(field,{change,assigned,choose});
    entry.querySelector('[data-mode=match]').onclick = event => {
        // The document's outside-click handler would close the newly focused picker.
        event.stopPropagation();
        if (change.mode !== 'match') choose('match');
        field.scrollIntoView({block:'nearest'});
        field.focus({preventScroll:true});
    };
    ignore.onclick = () => choose(change.ignored ? '' : 'ignore');
    if (addButton) addButton.onclick = () => {
        const staged = stagedMatch();
        if (change.mode === 'add') return choose('');
        if (staged) choose('add',staged);
        else add(change,ref => choose('add',ref));
    };

    return () => {
        const {mode,ref,ignored} = change;
        const matching = mode === 'match';
        entry.classList.toggle('is-ignored',!!ignored);
        for (const button of actions) button.setAttribute('aria-pressed',String(mode === button.dataset.mode));
        ignore.textContent = ignored ? 'Undo ignore' : 'Ignore suggestion';
        if (addButton) addButton.textContent = (mode !== 'add' && stagedMatch() ? 'Use staged ' : 'Add new ') + kind;
        field.closest('label').hidden = !matching;
        if (ref || document.activeElement !== field) field.value = matching && ref ? ref.name : '';
        const text = outcome(change,number);
        if (message.textContent !== text) message.textContent = text;
        if (displayed === ref?.item) return;
        displayed = ref?.item;
        preview.hidden = !ref;
        if (!ref) return preview.replaceChildren();
        const row = referenceElement(box,kind,ref,true);
        if (preview.firstElementChild) preview.firstElementChild.replaceWith(row);
        else preview.append(row,edit);
        edit.hidden = !ref.staged;
    };
}
