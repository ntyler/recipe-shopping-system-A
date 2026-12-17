import {action} from './recipe-preview-edit-controls.js';
import {createPreviewPicker} from './recipe-preview-picker.js';

const key = recipeIngredientUnitKey;
const registryUrl = '/admin/master-data/units';

function matchedUnit(value) {
    const registry = recipeIngredientUnitRegistry();
    const name = registry.aliases[key(value)] || value.trim();
    return registry.byName.get(String(name).toLowerCase());
}

// Both the embedded registry and the refreshed workspace registry supply the
// alias map. Only the latter includes per-record aliases and recipe counts.
function unitMatches(value, filter) {
    const registry = recipeIngredientUnitRegistry();
    const categories = new Map(registry.categories.map(category => [category.key, category.label]));
    const aliases = new Map();
    for (const [alias, name] of Object.entries(registry.aliases)) {
        if (!aliases.has(name)) aliases.set(name, []);
        if (alias !== key(name)) aliases.get(name).push(alias);
    }
    const units = [...registry.units];
    for (const name of recipeIngredientCustomUnitNames()) {
        if (!matchedUnit(name)) units.push({name});
    }
    const query = filter ? key(value) : '';
    const selected = key(matchedUnit(value)?.name || value);
    const matches = [];
    for (const unit of units) {
        const names = unit.aliases || aliases.get(unit.name) || [];
        const terms = [unit.name, ...names, unit.abbreviation].filter(Boolean).map(key);
        const exact = terms.includes(query);
        const rank = !query || exact ? 0 : terms.some(term => term.startsWith(query)) ? 1 : 2;
        if (rank === 2 && !terms.some(term => term.includes(query))) continue;
        const short = unit.abbreviation || names.find(alias => alias.length < unit.name.length && !alias.endsWith('s'));
        matches.push({name:unit.name, short, category:categories.get(unit.category), rank,
            selected:key(unit.name) === selected, uses:unit.recipe_count || 0});
    }
    matches.sort((a,b) => a.rank - b.rank || b.selected - a.selected || b.uses - a.uses);
    if (!query) matches.splice(selected ? matches.length : 0, 0, {name:'', selected:!selected});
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

// One floating list per dialog. Choice groups can replace their inputs as
// ingredients are added, removed or reordered.
function createUnitMenu(box) {
    const manage = document.createElement('a');
    manage.href = masterDataViewerUrl(registryUrl);
    manage.target = '_blank';
    manage.rel = 'noopener noreferrer';
    manage.textContent = 'Manage units';
    manage.onclick = () => closeRecipeEditRowMenus();
    const picker = createPreviewPicker(box, {
        kind:'unit', title:'Units', footer:manage, optionHtml,
        empty:'No matching units. You can keep this unit for this recipe.',
        options(value,filter) {
            const matches = unitMatches(value,filter);
            const status = filter && value.trim() ? matches.length + ' matching unit' + (matches.length === 1 ? '' : 's')
                : 'Select a measurement unit';
            return {matches,status};
        },
    });
    async function refresh() {
        if (!await refreshRecipeIngredientUnitRegistry() || picker.signal.aborted) return;
        box.querySelectorAll('[data-recipe-edit-unit-trigger]').forEach(field => field.updateUnitLink());
        picker.refresh();
    }
    window.addEventListener('focus', refresh, {signal:picker.signal});
    if (!recipeIngredientUnitRegistry().units.some(unit => unit.recipe_count != null)) refresh();
    return picker;
}

const dialogs = new WeakMap();

export function bindUnitPicker(field) {
    const box = field.closest('dialog');
    if (!dialogs.has(box)) dialogs.set(box, createUnitMenu(box));
    const picker = dialogs.get(box);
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
    field.dataset.recipeEditUnitTrigger = 'true';
    field.addEventListener('input', field.updateUnitLink);
    picker.bind(field);
    return field.updateUnitLink;
}
