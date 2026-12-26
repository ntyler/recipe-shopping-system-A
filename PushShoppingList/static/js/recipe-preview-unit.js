import {action,setInput} from './recipe-preview-edit-controls.js';
import {createPreviewPicker} from './recipe-preview-picker.js';

const key = recipeIngredientUnitKey;
const registryUrl = '/admin/master-data/units';

const matchedUnit = recipeIngredientUnitRecord;

// Both the embedded registry and the refreshed workspace registry supply the
// alias map. Only the latter includes per-record aliases and recipe counts.
function unitMatches(value, filter, optional) {
    const registry = recipeIngredientUnitRegistry();
    const categories = new Map(registry.categories.map(category => [category.key, category.label]));
    const aliases = new Map();
    for (const [alias, name] of Object.entries(registry.aliases)) {
        if (!aliases.has(name)) aliases.set(name, []);
        if (alias !== key(name)) aliases.get(name).push(alias);
    }
    const seen = new Set();
    const query = filter ? key(value) : '';
    const selected = key(matchedUnit(value)?.name || value);
    const matches = [];
    for (const unit of registry.units) {
        const id = unit.id || key(unit.name);
        if (!unit.name || seen.has(id)) continue;
        seen.add(id);
        const names = [...(unit.aliases || []), ...(aliases.get(unit.name) || [])];
        const terms = [unit.name, ...names, unit.abbreviation].filter(Boolean).map(key);
        const exact = terms.includes(query);
        const rank = !query || exact ? 0 : terms.some(term => term.startsWith(query)) ? 1 : 2;
        if (rank === 2 && !terms.some(term => term.includes(query))) continue;
        const short = unit.abbreviation || names.find(alias => alias.length < unit.name.length && !alias.endsWith('s'));
        matches.push({name:unit.name, short, category:categories.get(unit.category), rank,
            selected:key(unit.name) === selected});
    }
    matches.sort((a,b) => a.rank - b.rank || b.selected - a.selected);
    if (optional && !query) matches.splice(selected ? matches.length : 0, 0, {name:'', selected:!selected});
    return matches;
}

function optionHtml(unit, id) {
    const esc = recipePreviewEscapeHtml;
    return `<button type="button" tabindex="-1" role="option" id="${id}" aria-selected="${unit.selected}"
        class="recipe-edit-ingredient-master-option${unit.selected ? ' is-selected' : ''}">
        <strong>${esc(unit.name || 'No unit')}</strong>
        <span>${esc(unit.short || '')}</span><span>${esc(unit.category || '')}</span>
        <span class="recipe-edit-ingredient-master-check" aria-hidden="true">${recipeEditSvgIcon('check')}</span>
    </button>`;
}

// A shopping total is one free-text field. Only offer a unit for a single
// numeric amount. Leave ranges, notes and compound amounts intact.
function amountParts(value) {
    return value.trim().match(/^((?:\d+\s+)?\d+\/\d+|\d*[¼½¾⅐-⅞]|\d+(?:[.,]\d+)?)(?:\s*([^\d+/-]*))$/u);
}

// Use one menu for the whole page. The popup positioner temporarily places
// it inside the native dialog that owns the active input.
function createUnitMenu() {
    const manage = document.body.hasAttribute('data-can-manage-units') ? document.createElement('a') : null;
    if (manage) {
        manage.href = masterDataViewerUrl(registryUrl);
        manage.target = '_blank';
        manage.rel = 'noopener noreferrer';
        manage.textContent = 'Manage units';
        manage.onclick = () => closeRecipeEditRowMenus();
    }
    let anchor;
    const observer = new IntersectionObserver(entries => {
        if (entries.some(entry => entry.target === anchor && !entry.isIntersecting)) closeRecipeEditRowMenus();
    });
    const picker = createPreviewPicker(document.body, {
        kind:'unit', title:'Units', footer:manage, optionHtml,
        empty:'No matching units',
        options(value,filter,field) {
            const amount = field.hasAttribute('data-unit-amount');
            const parts = amount && amountParts(value);
            if (amount && !parts) return null;
            const term = amount ? parts[2] || '' : value;
            // A plain quantity is complete on its own. Enter must never add
            // the first registry unit just because a number was typed.
            if (amount && filter && !term && !/\s$/.test(value)) return null;
            if (anchor !== field) {
                anchor = field;
                observer.observe(field);
            }
            const matches = unitMatches(term,filter,!field.required && !amount);
            const status = filter && term.trim() ? matches.length + ' matching unit' + (matches.length === 1 ? '' : 's')
                : 'Select a measurement unit';
            return {matches,status, highlightFirst:!amount || !!term};
        },
        onSelect(field,match) {
            const amount = field.hasAttribute('data-unit-amount') && amountParts(field.value);
            setInput(field, amount ? amount[1] + ' ' + match.name : match.name);
        },
        onClose(field,cancelled,initial) {
            observer.disconnect();
            anchor = null;
            if (cancelled && field.value !== initial) {
                field.value = initial;
                field.dispatchEvent(new Event('input',{bubbles:true}));
            }
        },
    });
    document.addEventListener('ingredient-units-updated', () => {
        document.querySelectorAll('[data-recipe-edit-unit-trigger]').forEach(field => field.updateUnitLink?.());
        picker.refresh();
    });
    window.addEventListener('storage', event => {
        if (event.key === 'ai-pantry:recipe-display') refreshRecipeIngredientUnitRegistry();
    });
    if (!recipeIngredientUnitRegistry().units.some(unit => unit.recipe_count != null)) refreshRecipeIngredientUnitRegistry();
    return picker;
}

let picker;
const bound = new WeakSet();
export function bindField(field) {
    if (bound.has(field)) return;
    bound.add(field);
    field.dataset.recipeEditUnitTrigger = 'true';
    picker ??= createUnitMenu();
    field.removeAttribute('list');
    picker.bind(field);
    if (field.hasAttribute('data-unit-amount')) return;
    if (field.hasAttribute('data-confirm-unit')) {
        // A partial search is not a suitable recipe correction or autosave.
        const validate = () => {
            const raw = field.value.trim();
            const partial = raw && !matchedUnit(raw) && unitMatches(raw,true,false).length > 0;
            field.setCustomValidity(partial ? 'Choose a matching unit or finish typing the unit.' : '');
        };
        field.addEventListener('input', validate);
        field.addEventListener('change', validate, true);
        validate();
    }
    // Resolve exact aliases before a form's change handler reads the value.
    // Unrecognized text still follows the host editor's existing review rules.
    field.addEventListener('change', () => {
        const unit = matchedUnit(field.value);
        if (!unit || unit.name === field.value) return;
        field.value = unit.name;
        field.dispatchEvent(new Event('input',{bubbles:true}));
    }, true);
}

export function bindUnitPicker(field) {
    if (!document.body.hasAttribute('data-can-manage-units')) {
        bindField(field);
        return () => {};
    }
    const label = field.closest('label');
    const lookup = document.createElement('div');
    lookup.className = 'quick-unit-lookup';
    label.before(lookup);
    const open = action('Open master unit', () => {
        const id = matchedUnit(field.value)?.id;
        if (!id) return;
        closeRecipeEditRowMenus();
        window.open(masterDataViewerUrl(registryUrl, {edit_unit_id:id}), '_blank', 'noopener,noreferrer');
    }, 'external');
    open.classList.add('quick-unit-master');
    lookup.append(label, open);
    field.updateUnitLink = () => {
        open.disabled = !matchedUnit(field.value)?.id;
        open.title = open.disabled ? 'Select a known unit to open its record' : 'Open master unit';
    };
    field.updateUnitLink();
    field.addEventListener('input', field.updateUnitLink);
    bindField(field);
    return field.updateUnitLink;
}
