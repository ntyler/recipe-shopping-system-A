import {action, dialog, fitDialog} from './recipe-preview-edit-controls.js';
import {masterId, openIngredientMaster} from './recipe-preview-ingredient.js';
import {describeAssessment} from './recipe-preview-review.js';
import {bindUnitPicker} from './recipe-preview-unit.js';

const icon = recipeEditSvgIcon;
const button = recipeChoiceButton;

function tools(kind, name, index, count) {
    const minimum = kind === 'option' ? 2 : 1;
    return `<div class="bundle-tools">
        ${button(`${kind}-up`, `Move ${name} up`, icon('arrow-down'), index === 0)}
        ${button(`${kind}-down`, `Move ${name} down`, icon('arrow-down'), index === count - 1)}
        ${button(`${kind}-remove`, `Remove ${name}`, icon('trash'), count <= minimum)}
    </div>`;
}

function ingredientRow(item, index, count, bundleIndex, expanded) {
    const id = `choice-fields-${bundleIndex}-${index}`;
    return `<div class="bundle-item" data-choice-component="${index}">
        <div class="bundle-line">
            ${recipeChoiceImage(item, true)}
            <button type="button" class="bundle-summary" aria-expanded="${expanded}" aria-controls="${id}">
                <span class="bundle-description"><strong></strong><small></small></span>
                <span class="bundle-optional" hidden>Optional</span>
                ${icon('edit')}${icon('chevron-down')}
            </button>
            ${tools('component', 'ingredient', index, count)}
        </div>
        <div class="bundle-fields" id="${id}" ${expanded ? '' : 'hidden'}>
            ${recipeChoiceIngredientFields(item)}
            <label class="quick-check"><input type="checkbox" data-choice-field="optional" ${recipeIngredientIsOptional(item) ? 'checked' : ''}>Optional</label>
        </div>
    </div>`;
}

function bundleCard(group, index, count, selected, expanded, kind) {
    const name = group.values[0].alternative_label || '';
    const noun = kind === 'bundle' ? 'Bundle' : 'Option';
    const placeholder = `${noun} ${index + 1}`;
    const size = group.values.length;
    return `<section class="recipe-choice-option${selected ? ' is-default' : ''}" data-choice-option="${index}">
        <div class="bundle-heading">
            <label class="bundle-select"><input type="radio" name="choice-default" data-choice-default
                aria-label="Use ${escapeAttribute(name || placeholder)} as default" ${selected ? 'checked' : ''}></label>
            <div class="bundle-identity">
                <button type="button" class="bundle-name" ${name ? '' : 'hidden'} title="Edit ${kind} name">
                    <span>${escapeHtml(name || placeholder)}</span>${icon('edit')}
                </button>
                <input data-choice-option-label aria-label="${noun} name" value="${escapeAttribute(name)}"
                    placeholder="${placeholder}" ${name ? 'hidden' : ''}>
                <div class="bundle-meta"><span class="recipe-choice-default-badge" ${selected ? '' : 'hidden'}>Default</span>
                    ${size} ${size === 1 ? 'ingredient' : 'ingredients'}</div>
            </div>
            ${tools('option', kind, index, count)}
        </div>
        <small data-choice-disclosure class="recipe-choice-disclosure" role="status" hidden></small>
        ${group.values.map((item, i) => ingredientRow(item, i, size, index, expanded.has(item) || !item.ingredient?.trim())).join('')}
        ${button('component-add', 'Add ingredient', icon('plus') + 'Add ingredient')}
    </section>`;
}

function setExpanded(node, open) {
    node.querySelector('.bundle-summary').setAttribute('aria-expanded', String(open));
    node.querySelector('.bundle-fields').hidden = !open;
}

function bindIngredient(node, component) {
    const summary = node.querySelector('.bundle-summary');
    const field = node.querySelector('[data-choice-field=ingredient]');
    const value = key => recipeIngredientDirectField(component, key)?.value || '';
    const currentId = () => masterId({ingredient_id:value('ingredient_id')});
    const openMaster = action('Open master ingredient', () => openIngredientMaster(currentId(), field.value), 'external');
    field.closest('label').after(openMaster);
    const update = () => {
        const item = fieldValuesFromRow(component);
        const amount = recipeIngredientViewAmount({...item, quantity:item.base_quantity ?? item.quantity, unit:item.base_unit ?? item.unit});
        const name = item.ingredient?.trim() || 'New ingredient';
        const caption = [amount, name].filter(Boolean).join(' ');
        summary.querySelector('strong').textContent = caption;
        summary.querySelector('small').textContent = item.preparation?.trim() || '';
        summary.querySelector('.bundle-optional').hidden = !recipeIngredientIsOptional(item);
        openMaster.hidden = !currentId();
    };
    summary.onclick = () => {
        const open = summary.getAttribute('aria-expanded') !== 'true';
        setExpanded(node, open);
        if (open) {
            field.focus({preventScroll:true});
            field.scrollIntoView({block:'nearest', behavior:'instant'});
        }
        else summary.focus({preventScroll:true});
    };
    field.closest('label').classList.add('quick-ingredient-lookup');
    field.autocomplete = 'off';
    field.recipeIngredientDraft = {
        id: currentId,
        get ingredient() { return value('ingredient'); },
        get purchasable_item() { return value('purchasable_item'); },
        pick(fields, match) {
            for (const [key, item] of Object.entries({...fields, ...match})) recipeChoiceSetField(component, key, item);
            field.value = fields.ingredient;
            node.querySelector('.recipe-choice-image').outerHTML = recipeChoiceImage(fields, true);
            update();
            node.dispatchEvent(new Event('input', {bubbles:true}));
        },
    };
    bindRecipeIngredientMasterPicker(field);
    bindUnitPicker(node.querySelector('[data-choice-field=unit]'));
    node.oninput = event => {
        handleRecipeChoiceInput(event);
        update();
    };
    update();
}

function bindBundle(card, group) {
    const name = card.querySelector('.bundle-name');
    const input = card.querySelector('[data-choice-option-label]');
    const radio = card.querySelector('[data-choice-default]');
    name.onclick = () => {
        name.hidden = true;
        input.hidden = false;
        input.focus();
        input.select();
    };
    input.oninput = event => {
        handleRecipeChoiceInput(event);
        const label = input.value.trim() || input.placeholder;
        name.querySelector('span').textContent = label;
        radio.setAttribute('aria-label', `Use ${label} as default`);
    };
    input.onblur = () => {
        if (!input.value.trim()) return;
        input.hidden = true;
        name.hidden = false;
    };
    input.onkeydown = event => {
        if (event.key === 'Enter' && !event.isComposing) {
            event.preventDefault();
            input.blur();
            name.focus();
        }
    };
    card.querySelectorAll('[data-choice-component]').forEach((node, i) => bindIngredient(node, group.rows[i]));
    card.addEventListener('input', () => updateChoiceDisclosure(card));
    updateChoiceDisclosure(card);
}

function bindBundles(panel, row, check, updateName) {
    const list = panel.querySelector('.bundle-list');
    function render(groups, expanded = new Set()) {
        const selected = recipeChoiceDefault(row, groups);
        const kind = recipeChoiceKind(groups);
        panel.closest('form').querySelector('.bundle-guidance strong').textContent = 'Select one ' + kind;
        list.setAttribute('aria-label', 'Ingredient ' + kind + 's');
        panel.querySelector('[data-choice-action=option-add]').outerHTML =
            button('option-add', 'Add ' + kind, icon('plus') + 'Add ' + kind);
        list.innerHTML = groups.map((group, i) => bundleCard(group, i, groups.length, selected === group.id, expanded, kind)).join('');
        updateName();
        const current = recipeChoiceGroups(row);
        [...list.children].forEach((card, i) => bindBundle(card, current[i]));
        check?.();
    }
    panel.previewChoiceRow = row;
    render(recipeChoiceGroups(row));
    panel.onchange = event => {
        if (!event.target.matches('[data-choice-default]')) return;
        const {groups, optionIndex} = recipeChoiceContext(event.target);
        recipeChoiceSetField(row, 'default_option_id', groups[optionIndex].id);
        for (const card of list.children) {
            const selected = card.contains(event.target);
            card.classList.toggle('is-default', selected);
            card.querySelector('.recipe-choice-default-badge').hidden = !selected;
        }
    };
    panel.onclick = event => {
        const trigger = event.target.closest('[data-choice-action]');
        if (!trigger || trigger.disabled) return;
        const action = trigger.dataset.choiceAction;
        const {groups, optionIndex, componentIndex} = recipeChoiceContext(trigger);
        const selected = recipeChoiceDefault(row, groups);

        // A structural edit rebuilds the substitution rows. Track open rows
        // by value object for this move only, outside the saved recipe data.
        const expanded = new Set();
        list.querySelectorAll('.bundle-summary[aria-expanded=true]').forEach(summary => {
            const bundle = summary.closest('[data-choice-option]').dataset.choiceOption;
            const index = summary.closest('[data-choice-component]').dataset.choiceComponent;
            expanded.add(groups[bundle].values[index]);
        });
        const option = groups[optionIndex];
        const item = option?.values[componentIndex];
        changeRecipeChoiceBundles(groups, action, optionIndex, componentIndex);
        const needDefault = check && !groups.some(group => group.id === selected);
        writeRecipeChoiceGroups(row, groups, needDefault ? null : selected);
        render(groups, expanded);

        const position = (items, previous, index) => items.includes(previous) ? items.indexOf(previous) : Math.min(index, items.length - 1);
        if (action === 'option-add') return list.lastElementChild.querySelector('[data-choice-option-label]').focus();
        const card = list.children[position(groups, option, optionIndex)];
        if (action === 'component-add') card.querySelector('.bundle-item:last-of-type [data-choice-field=ingredient]').focus();
        else if (action.startsWith('component-')) {
            const index = position(option.values, item, componentIndex);
            card.querySelectorAll('.bundle-summary')[index].focus();
        } else card.querySelector('[data-choice-default]').focus();
    };
}

function validate(panel, groups, selected) {
    const label = panel.querySelector('[data-choice-label]');
    if (!label.value.trim()) {
        label.focus();
        return 'Enter a choice group name.';
    }
    if (groups.length < 2 || !selected) {
        panel.querySelector('[data-choice-default]')?.focus();
        return 'Choose a default from at least two ' + recipeChoiceKind(groups) + 's.';
    }
    for (const control of panel.querySelectorAll('[data-choice-field]')) {
        const key = control.dataset.choiceField;
        const missing = key === 'ingredient' && !control.value.trim();
        if (missing || (key === 'quantity' && control.value && recipeEditorNumericExpressionIsMalformed(control.value))) {
            setExpanded(control.closest('[data-choice-component]'), true);
            control.focus();
            return missing ? 'Give each ingredient a name or remove its empty row.' : 'Enter a valid quantity.';
        }
    }
}

// Copy only editable recipe fields. In particular the combined ingredient's
// purchase mapping, image, rule assessments and master ID are not inherited.
function seedChoices(row, {item, choice, extra}) {
    const groups = choice.options.map(option => newRecipeChoiceOption({
        ingredient:option.ingredient, purchasable_item:option.ingredient,
        quantity:option.quantity, unit:option.unit, preparation:option.preparation,
        notes:item.notes, section:item.section, optional:item.optional,
        ingredient_id:option.ingredient_id, ingredient_image_url:option.ingredient_image_url,
        store_section:option.store_section, alternative_label:option.ingredient,
    }));
    const eligible = choice.options.map(option => option.assessment);
    let index = eligible.findIndex(a => a.status === 'clear' && a.checks.some(c => c.outcome === 'preferred'));
    if (index < 0) index = eligible.findIndex(a => a.status === 'clear');
    if (extra) groups.push(newRecipeChoiceOption({ingredient:extra.name, alternative_label:extra.name,
        quantity:item.quantity, unit:item.unit, preparation:item.preparation, notes:item.notes,
        section:item.section, optional:item.optional}));
    writeRecipeChoiceGroups(row, groups, groups[index]?.id ?? null);
}

function watchChoices(form, row, url, culinary) {
    const box = form.closest('dialog');
    const message = form.querySelector('[data-bundle-check]');
    let timer, pending;
    function stop() {
        clearTimeout(timer);
        pending?.abort();
    }
    async function assess() {
        const request = pending = new AbortController();
        const components = recipeChoiceGroups(row).flatMap(group => group.values.map(item => ({
            ...recipeIngredientComposition(item), ingredient_id:item.ingredient_id,
            ingredient:item.ingredient, preparation:item.preparation, notes:item.notes,
            purchasable_item:item.purchasable_item,
        })));
        try {
            const response = await fetch('/api/recipe_preview/food-review', {method:'POST',
                headers:{'Content-Type':'application/json'}, signal:request.signal,
                body:JSON.stringify({url, components, culinary})});
            const data = await response.json();
            if (request.signal.aborted) return;
            if (!response.ok || !data.ok) throw Error();
            message.textContent = data.scope + ' · Only the selected option is used for shopping.';
            form.querySelectorAll('.bundle-item').forEach((node, i) => {
                if (components[i].ingredient) describeAssessment(node, data.rows[i]);
            });
        } catch {
            if (!request.signal.aborted) message.textContent = 'Food rules unavailable. Check again before using these ingredients.';
        }
    }
    function check() {
        stop();
        form.querySelectorAll('.food-choice-check').forEach(el => el.remove());
        message.textContent = 'Checking food rules…';
        timer = setTimeout(assess, 220);
    }
    form.addEventListener('input', event => {
        if (event.target.matches('[data-choice-field]')) check();
    });
    box.addEventListener('ruleschanged', check);
    box.addEventListener('close', stop, {once:true});
    return check;
}

// Stage both new and existing groups in detached canonical rows. Only Done
// copies the finished bundles to the Quick Edit draft.
export function choiceDialog(item, newChoice, apply, split, url, culinary) {
    const draftHost = document.createDocumentFragment();
    const row = item ? addRecipeIngredientRow(item, {draftHost}) : addRecipeChoiceGroup({draftHost});
    if (split) seedChoices(row, split);
    else if (newChoice) {
        const first = newRecipeChoiceOption(newChoice);
        writeRecipeChoiceGroups(row, [first, newRecipeChoiceOption()], first.id);
    }
    // Materialize legacy originals before binding inputs to individual rows.
    const initial = recipeChoiceGroups(row);
    if (initial[0]?.rows[0] === row) writeRecipeChoiceGroups(row, initial, recipeChoiceDefault(row, initial));
    const original = item?.original_text || item?.source_text || (split
        ? [recipeChoiceAmount(item), item.ingredient, item.preparation].filter(Boolean).join(' ') : '');
    let mode = split ? 'auto' : item?.choice_label_mode || '';
    const label = split ? recipeChoiceGeneratedLabel(initial) : item ? recipeChoiceLabel(row) : '';
    let draft;
    const title = split ? 'Split into ingredient choices' : item ? 'Edit Ingredient Choices' : 'Add Choice Group';
    const box = dialog(title, `
        <div class="choice-naming">
            <label>Choice group name<input data-choice-label autofocus value="${escapeAttribute(label)}"
                placeholder="e.g. Fresh or frozen corn"></label>
            <button type="button" data-restore-choice aria-label="Restore original wording" title="Restore original wording">Restore</button>
            <small class="choice-original">Original recipe wording · ${escapeHtml(original)}</small>
        </div>
        <div class="bundle-guidance"><strong></strong><span>Choosing an option adds every ingredient in it to the shopping list. Use a separate option for a replacement. Quantities are based on the original recipe (1×).</span></div>
        ${split?.choice.check_amounts || split?.extra ? '<strong>Check each amount and unit before saving.</strong>' : ''}
        ${split ? '<small role="status" data-bundle-check></small>' : ''}
        <div class="recipe-choices-view">
            <div class="bundle-list" role="group"></div>
            ${button('option-add', 'Add option')}
        </div>`, (_, form) => {
            const groups = recipeChoiceGroups(row);
            const selected = recipeChoiceDefault(row, groups);
            const error = validate(form, groups, selected);
            if (error) return error;
            draft = {label:form.querySelector('[data-choice-label]').value.trim(), groups, selected, mode};
        }, form => {
            const box = form.closest('dialog');
            box.classList.add('quick-choices');
            fitDialog(box);
            const field = form.querySelector('[data-choice-label]');
            const restore = form.querySelector('[data-restore-choice]');
            const hint = form.querySelector('.choice-original');
            const updateName = () => {
                if (mode === 'auto') field.value = recipeChoiceGeneratedLabel(recipeChoiceGroups(row));
                restore.hidden = !item;
                restore.disabled = mode === 'auto';
                hint.hidden = !original || original.trim().toLowerCase() === field.value.trim().toLowerCase();
            };
            restore.onclick = () => {
                mode = 'auto';
                updateName();
                field.focus();
            };
            bindBundles(form.querySelector('.recipe-choices-view'), row, split ? watchChoices(form, row, url, culinary) : null, updateName);
            if (split) form.querySelector('button[type=submit]').textContent = 'Apply choices';
            form.addEventListener('focusin', event => {
                if (box.querySelector('#recipeIngredientMasterMenu') && !event.target.recipeIngredientDraft) closeRecipeEditRowMenus();
            });
            form.oninput = event => {
                form.querySelector('[role=alert]').textContent = '';
                if (event.target === field) mode = 'custom';
                updateName();
            };
        });
    box.addEventListener('close', () => {
        if (box.querySelector('#recipeIngredientMasterMenu')) closeRecipeEditRowMenus();
        if (draft) apply(draft.label, draft.groups, draft.selected, draft.mode, original);
    }, {once:true, capture:true});
    return box;
}
