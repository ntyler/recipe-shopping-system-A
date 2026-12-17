import {action, setInput} from './recipe-preview-edit-controls.js';

const key = recipeIngredientUnitKey;
const registryUrl = '/admin/master-data/units';
let nextId = 0;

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
    const menu = document.createElement('div');
    menu.className = 'recipe-edit-row-menu recipe-edit-ingredient-master-menu quick-unit-menu';
    menu.hidden = true;
    menu.innerHTML = '<div class="recipe-edit-ingredient-master-heading"><strong>Units</strong><span role="status"></span></div>'
        + '<div class="recipe-edit-ingredient-master-list" role="listbox" aria-label="Units"></div>'
        + '<a class="recipe-edit-ingredient-master-manage" target="_blank" rel="noopener noreferrer">Manage units</a>';
    box.append(menu);
    const list = menu.querySelector('[role=listbox]');
    list.id = 'quick-unit-options-' + ++nextId;
    const manage = menu.querySelector('a');
    manage.href = masterDataViewerUrl(registryUrl);
    manage.onclick = () => closeRecipeEditRowMenus();
    const status = menu.querySelector('[role=status]');
    let matches, filtering;
    function show(field, filter = false) {
        if (menu.hidden || menu.recipeEditAnchorButton !== field) closeRecipeEditRowMenus();
        filtering = filter;
        matches = unitMatches(field.value, filter);
        status.textContent = filter && field.value.trim()
            ? matches.length + ' matching unit' + (matches.length === 1 ? '' : 's')
            : 'Select a measurement unit';
        list.innerHTML = matches.map((unit, i) => optionHtml(unit, list.id + '-' + i)).join('')
            || '<div class="recipe-edit-ingredient-master-state" role="status">No matching units. You can keep this unit for this recipe.</div>';
        menu.hidden = false;
        field.setAttribute('aria-expanded', 'true');
        positionRecipeEditPopupMenu(menu, field);
        list.scrollTop = 0;
        clearRecipeEditListboxActiveOption(menu);
        if (!menu.hidden && filter && matches.length) setRecipeEditListboxActiveOption(menu, 0);
    }
    list.onmousedown = event => event.preventDefault();
    list.onclick = event => {
        const option = event.target.closest('[role=option]');
        if (!option) return;
        const field = menu.recipeEditAnchorButton;
        const unit = matches[Array.from(list.children).indexOf(option)];
        field.focus({preventScroll:true});
        closeRecipeEditRowMenus();
        setInput(field, unit.name);
    };
    box.addEventListener('focusin', event => {
        if (!menu.hidden && event.target !== menu.recipeEditAnchorButton && !menu.contains(event.target)) closeRecipeEditRowMenus();
    });
    box.addEventListener('keydown', event => {
        if (event.isComposing || menu.hidden) return;
        if (event.key === 'Escape') {
            event.preventDefault();
            event.stopPropagation();
            menu.recipeEditAnchorButton.focus({preventScroll:true});
            closeRecipeEditRowMenus();
        } else if (event.key === 'Tab') {
            closeRecipeEditRowMenus();
        } else if (event.key === 'ArrowUp' && event.target === manage) {
            event.preventDefault();
            menu.recipeEditAnchorButton.focus({preventScroll:true});
        } else if (event.key === 'Enter' && event.target === menu.recipeEditAnchorButton) {
            event.preventDefault();
            const active = list.querySelector('.is-active');
            if (active) active.click();
            else closeRecipeEditRowMenus();
        }
    }, true);

    const controller = new AbortController();
    const {signal} = controller;
    const reposition = () => {
        if (!menu.hidden && menu.recipeEditAnchorButton?.isConnected) positionRecipeEditPopupMenu(menu, menu.recipeEditAnchorButton);
    };
    window.visualViewport?.addEventListener('resize', reposition, {signal});
    window.visualViewport?.addEventListener('scroll', reposition, {signal});
    async function refresh() {
        if (!await refreshRecipeIngredientUnitRegistry() || signal.aborted) return;
        box.querySelectorAll('[data-recipe-edit-unit-trigger]').forEach(field => field.updateUnitLink());
        if (!menu.hidden && menu.recipeEditAnchorButton?.isConnected) show(menu.recipeEditAnchorButton, filtering);
    }
    window.addEventListener('focus', refresh, {signal});
    box.addEventListener('close', () => controller.abort(), {once:true});
    if (!recipeIngredientUnitRegistry().units.some(unit => unit.recipe_count != null)) refresh();
    return {menu, list, manage, show};
}

const dialogs = new WeakMap();

export function bindUnitPicker(field) {
    const box = field.closest('dialog');
    if (!dialogs.has(box)) dialogs.set(box, createUnitMenu(box));
    const {menu, list, manage, show} = dialogs.get(box);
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
    label.insertAdjacentHTML('beforeend', recipeEditSvgIcon('chevron-down'));
    field.updateUnitLink = () => {
        open.disabled = !matchedUnit(field.value)?.id;
        open.title = open.disabled ? 'Select a known unit to open its record' : 'Open master unit';
    };
    field.updateUnitLink();
    field.dataset.recipeEditUnitTrigger = 'true';
    field.autocomplete = 'off';
    field.setAttribute('role', 'combobox');
    field.setAttribute('aria-autocomplete', 'list');
    field.setAttribute('aria-expanded', 'false');
    field.setAttribute('aria-controls', list.id);
    field.addEventListener('focus', () => {
        if (menu.recipeEditAnchorButton === field && !menu.hidden) return;
        show(field);
        field.select();
    });
    field.addEventListener('click', () => {
        if (menu.hidden) {
            show(field);
            // Let the browser finish placing the caret on a second click.
            const current = field.value;
            setTimeout(() => {
                if (document.activeElement === field && field.value === current && !menu.hidden) field.select();
            }, 0);
        }
    });
    field.addEventListener('input', event => {
        field.updateUnitLink();
        if (event.isTrusted && !event.isComposing) show(field, true);
    });
    field.addEventListener('keydown', event => {
        if (event.isComposing || !['ArrowUp','ArrowDown'].includes(event.key)) return;
        event.preventDefault();
        if (menu.hidden) show(field);
        const down = event.key === 'ArrowDown';
        const current = Number(menu.dataset.activeIndex);
        const last = recipeEditListboxOptions(menu).length - 1;
        if (down && current === last) return manage.focus({preventScroll:true});
        const start = down ? 0 : last;
        setRecipeEditListboxActiveOption(menu, current < 0 ? start : current + (down ? 1 : -1));
    });
    return field.updateUnitLink;
}
