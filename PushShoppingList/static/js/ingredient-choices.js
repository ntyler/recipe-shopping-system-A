/* Ingredient Choices is a projection of the editor's canonical ingredient rows.
 * Bundles use the existing substitution IDs/order fields, so every editor view,
 * save path, and shopping resolver consumes the same data. */
let recipeChoicesRendering = false;

function recipeChoiceGroups(row) {
    const container = recipeIngredientSubstitutionContainer(row);
    const groups = recipeIngredientSubstitutionDomGroups(
        [...(container?.querySelectorAll('[data-substitution-option-row]') || [])],
    ).map(group => ({
        id: group.alternativeId,
        rows: group.rows,
        values: group.rows.map(fieldValuesFromRow),
    }));
    if (groups.length && !groups.some(group => group.values.some(value => value.option_type === 'original'))) {
        groups.unshift({
            id: row.querySelector('[data-original-option-id]')?.value || nextRecipeIngredientAlternativeId(),
            rows: [row],
            values: [{...fieldValuesFromRow(row), option_type: 'original', alternative_label: ''}],
        });
    }
    return groups;
}

// A label naming one food can conceal other ingredients from the shopper.
function recipeChoiceDisclosure(label, items) {
    const key = s => String(s || '').trim().toLowerCase().replace(/\s+/g, ' ');
    if (items.length < 2 || !key(label)) return '';
    const main = items.find(i => i.ingredient && [i.ingredient,
        [i.preparation,i.ingredient].filter(Boolean).join(' '),
        [i.ingredient,i.preparation].filter(Boolean).join(', ')].some(v=>key(v)===key(label)));
    if (!main) return '';
    const extras = items.filter(i => i.ingredient && key(i.ingredient)!==key(main.ingredient))
        .map(i=>[i.quantity,i.unit,i.preparation,i.ingredient].filter(Boolean).join(' '));
    return extras.length ? 'Choosing “'+label+'” also adds '+extras.join(' + ')+'.' : '';
}

function updateChoiceDisclosure(card) {
    if (!card) return;
    const notice = card.querySelector('[data-choice-disclosure]');
    if (!notice) return;
    const field = (row, key) => row.querySelector('[data-choice-field="'+key+'"]')?.value || '';
    const items = [...card.querySelectorAll('[data-choice-component]')].map(row=>({
        ingredient:field(row,'ingredient'), preparation:field(row,'preparation'),
        quantity:field(row,'quantity'), unit:field(row,'unit')
    }));
    notice.textContent = recipeChoiceDisclosure(card.querySelector('[data-choice-option-label]')?.value, items);
    notice.hidden = !notice.textContent;
}

function recipeChoiceKind(groups) {
    return groups.some(group => group.values.length > 1) ? 'bundle' : 'option';
}

function recipeChoiceGeneratedLabel(groups, base = true) {
    return recipeAutomaticChoiceLabel(groups.map(group => ({
        items: group.values.map(item => base ? {
            ...item, quantity: item.base_quantity ?? item.quantity, unit: item.base_unit ?? item.unit,
        } : item),
    })));
}

function recipeChoiceLabel(row, base = true) {
    const value = fieldValuesFromRow(row);
    const automatic = value.choice_label_mode === 'auto' && recipeChoiceGeneratedLabel(recipeChoiceGroups(row), base);
    return automatic || value.requirement_label || value.source_text || value.original_text
        || [recipeIngredientRecipeViewAmount(value), value.ingredient, value.preparation].filter(Boolean).join(' ');
}

function recipeChoiceDefault(row, groups) {
    const id = recipeIngredientDirectField(row, 'default_option_id')?.value;
    return groups.find(group => group.id === id)?.id
        || groups.find(group => group.values.some(value => recipeIngredientMatchFlag(value.is_default) || recipeIngredientMatchFlag(value.preferred)))?.id
        || '';
}

function recipeChoiceSetField(row, field, value) {
    let input = recipeIngredientDirectField(row, field);
    if (!input) {
        input = document.createElement('input');
        input.type = 'hidden';
        input.dataset.field = field;
        row.appendChild(input);
    }
    if (input.type === 'checkbox') input.checked = recipeIngredientMatchFlag(value);
    else input.value = String(value ?? '');
}

function newRecipeChoiceOption(item = {ingredient: '', quantity: '', unit: '', optional: false}) {
    return {id: nextRecipeIngredientAlternativeId(), values: [item]};
}

function addRecipeChoiceGroup(options = {}) {
    const row = addRecipeIngredientRow({}, {...options, deferChoiceInitialization: true});
    row.recipeChoicesEditing = true;
    row.recipeChoicesNew = true;
    const groups = [newRecipeChoiceOption(), newRecipeChoiceOption()];
    writeRecipeChoiceGroups(row, groups, groups[0].id);
    return row;
}

function writeRecipeChoiceGroups(row, groups, defaultId) {
    const container = recipeIngredientSubstitutionContainer(row);
    const list = container?.querySelector('[data-ingredient-substitution-list]');
    if (!list) return;
    // A detached split with no suitable option must wait for an explicit choice.
    if (defaultId !== null && !groups.some(group => group.id === defaultId)) defaultId = groups[0]?.id;
    // The resolver maps legacy original:<requirement> IDs to the original
    // option. Moving that option must not transfer its identity to another.
    const original = groups.find(group => group.values.some(value => value.option_type === 'original')) || groups[0];
    const originalId = row.querySelector('[data-original-option-id]');
    if (originalId && original) originalId.value = original.id;
    const source = recipeIngredientDirectField(row, 'source_text');
    if (source && !source.value && !row.recipeChoicesNew) {
        source.value = recipeIngredientDirectField(row, 'original_text')?.value || recipeChoiceLabel(row);
    }
    if (recipeIngredientDirectField(row, 'choice_label_mode')?.value === 'auto') {
        recipeChoiceSetField(row, 'requirement_label', recipeChoiceGeneratedLabel(groups));
    }
    recipeChoiceSetField(row, 'default_option_id', defaultId);
    recipeChoiceSetField(row, 'selection_required', false);
    recipeChoiceSetField(row, 'original_is_default', false);
    list.innerHTML = groups.map((group, groupIndex) => group.values.map((value, componentIndex) => {
        // Never inherit the source requirement's amount into bundle components.
        const component = {...value,
            alternative_id: group.id,
            alternative_order: groupIndex,
            alternative_component_order: componentIndex,
            option_type: group === original ? 'original' : 'recipe_choice',
            recipe_authored: true,
            is_default: group.id === defaultId,
            preferred: group.id === defaultId,
        };
        delete component.substitutions;
        return recipeIngredientSubstitutionOptionRowHtml(component, componentIndex, {index: groupIndex, componentIndex});
    }).join('')).join('');
    // Quick Edit can stage a new group outside the recipe until Done.
    if (row.isConnected === false) return;
    bindRecipeIngredientSubstitutionRows(row);
    updateRecipeIngredientSubstitutionState(row);
    updateRecipeIngredientSummary(row);
    updateRecipeIngredientRowIndexes();
    updateRecipeEditorDirtyState();
    globalThis.scheduleEditorFoodReview?.();
}

function recipeChoiceButton(action, label, content, disabled = false) {
    return `<button type="button" data-choice-action="${action}" aria-label="${escapeAttribute(label)}" title="${escapeAttribute(label)}" ${disabled ? 'disabled' : ''}>${content || escapeHtml(label)}</button>`;
}

function ingredientSectionLayoutKey(section) {
    const key = recipeEditIngredientDisplayPreferencesStorageKey();
    return key ? `${key}:${section}-layout` : '';
}

function loadIngredientSectionLayout(section) {
    const key = ingredientSectionLayoutKey(section);
    try {
        return key && window.localStorage.getItem(key) === 'list' ? 'list' : 'grid';
    } catch {
        return 'grid';
    }
}

function ingredientSectionLayoutToggle(section, title, selected) {
    const button = (layout, label) => `
            <button type="button" data-choice-action="${section}-layout" data-layout="${layout}"
                    aria-pressed="${layout === selected}" aria-label="${label} view" title="${label} view">
                ${recipeEditSvgIcon(layout)}<span class="recipe-layout-label">${label}</span>
            </button>`;
    return `<div class="recipe-ingredient-layout" role="group" aria-label="${title} layout">
                ${button('grid', 'Grid')}
                ${button('list', 'List')}
            </div>`;
}

function setIngredientSectionLayout(panel, section, layout) {
    const field = `${section}Layout`;
    if (panel.dataset[field] === layout) return;
    // Only change the presentation. Keep the editor rows, focus and unsaved inputs intact.
    panel.dataset[field] = layout;
    panel.querySelectorAll(`[data-choice-action="${section}-layout"]`).forEach(button => {
        button.setAttribute('aria-pressed', String(button.dataset.layout === layout));
    });
    const key = ingredientSectionLayoutKey(section);
    try {
        if (key) window.localStorage.setItem(key, layout);
    } catch {
        // The panel retains the selection when browser storage is unavailable.
    }
}

function recipeChoiceMoveButtons(kind, label, index, length) {
    return recipeChoiceButton(`${kind}-up`, `Move ${label} up`, '&#8593;', index === 0)
        + recipeChoiceButton(`${kind}-down`, `Move ${label} down`, '&#8595;', index === length - 1);
}

function recipeChoiceImage(value, editing = false) {
    const url = recipeIngredientImageUrl(value);
    const image = url
        ? `<img src="${escapeAttribute(recipeImageVariantUrl(url, 'thumb'))}" data-full-src="${escapeAttribute(url)}" alt="${escapeAttribute(value.ingredient || 'Alternative ingredient')}" loading="lazy" onerror="this.hidden=true">`
        : '';
    const placeholder = !url || editing ? recipeEditSvgIcon('ingredients') : '';
    return `<span class="recipe-choice-image">${image}${placeholder}</span>`;
}

function recipeChoiceIngredient(value, editing, index, length) {
    const amount = recipeIngredientViewAmount(value);
    const notes = [value.preparation, value.notes].filter(Boolean).join(' · ');
    if (!editing) {
        const name = (value.ingredient && globalThis.IngredientLinks?.markup(value.ingredient,value))
            || escapeHtml(value.ingredient || 'Unnamed ingredient');
        const buy = recipeIngredientMeaningfulBuyAs(value);
        const needsAmount = length && !String(value.quantity || value.base_quantity || '').trim()
            && !/\b(?:to taste|as needed|as required)\b/i.test([value.unit, notes, value.original_text].join(' '));
        const details = [needsAmount && 'Quantity needed before shopping', recipeIngredientReadingType(value), buy && 'Buy as: ' + buy, notes]
            .filter(Boolean).map(text => '<small>' + escapeHtml(text) + '</small>').join('');
        return `<div class="recipe-choice-ingredient">${recipeChoiceImage(value)}<div class="recipe-choice-details"><strong>${name}</strong>${amount ? `<span>${escapeHtml(amount)}</span>` : ''}${details}</div></div>`;
    }
    return `<div class="recipe-choice-component-editor" data-choice-component="${index}">
        ${recipeChoiceImage(value, true)}
        ${recipeChoiceIngredientFields(value)}
        <div class="recipe-choice-tools">
            ${recipeChoiceMoveButtons('component', 'ingredient', index, length)}
            ${recipeChoiceButton('component-remove', 'Remove ingredient', recipeEditSvgIcon('trash'), length <= 1)}
        </div>
    </div>`;
}

function recipeChoiceIngredientFields(value) {
    const field = (key, label, val, placeholder) => `<label class="choice-field-${key}"><span>${label}</span><input data-choice-field="${key}" aria-label="${label}" value="${escapeAttribute(val ?? '')}" placeholder="${placeholder}"></label>`;
    return `${field('ingredient', 'Ingredient', value.ingredient, 'Ingredient name')}
        <div class="recipe-choice-fields">
            ${field('quantity', 'Quantity', value.base_quantity || value.quantity, 'Enter amount')}
            ${field('unit', 'Unit', value.base_unit ?? value.unit, 'Unspecified')}
            ${field('preparation', 'Preparation', value.preparation, 'Optional')}
            ${field('notes', 'Notes', value.notes, 'Optional')}
        </div>`;
}

function renderRecipeIngredientChoicesView() {
    const panel = document.getElementById('recipeEditIngredientViewChoices');
    if (!panel || panel.hidden || recipeChoicesRendering) return;
    // Preserve caret and in-progress edits when another editor refresh runs.
    if (panel.contains(document.activeElement) && document.activeElement.matches('input')) return;
    recipeChoicesRendering = true;
    try {
        const rows = recipeEditIngredientRows();
        const choices = rows.filter(row => recipeChoiceGroups(row).length);
        const standard = rows.filter(row => !recipeChoiceGroups(row).length
            && recipeIngredientRecipeViewHasContent(fieldValuesFromRow(row), []));
        panel.dataset.standardLayout ||= loadIngredientSectionLayout('standard');
        panel.dataset.choicesLayout ||= loadIngredientSectionLayout('choices');
        panel.innerHTML = `<div class="recipe-choices-intro"><div><h3>Ingredient Choices</h3><p>Keep everyday ingredients together. Choose one bundle for each recipe requirement.</p></div>${recipeChoiceButton('group-add', 'Add choice group', '+ Add choice group')}</div>
            <section class="recipe-choices-section">
                <header>
                    <span class="recipe-choices-symbol">&#10003;</span>
                    <div><h4>Standard Ingredients <span>(${standard.length})</span></h4><p>Always included in this recipe.</p></div>
                    ${ingredientSectionLayoutToggle('standard', 'Standard ingredients', panel.dataset.standardLayout)}
                </header>
                <div class="recipe-choices-standard">${standard.map(row => `
                    <div class="recipe-choices-standard-item" data-choice-row="${rows.indexOf(row)}">
                        ${recipeChoiceIngredient(fieldValuesFromRow(row), false)}
                        <div class="recipe-choice-tools">
                            ${recipeChoiceButton('standard-edit', 'Edit ingredient', recipeEditSvgIcon('edit'))}
                            ${recipeChoiceButton('standard-convert', 'Make ingredient a choice group', recipeEditSvgIcon('plus'))}
                            ${recipeChoiceButton('standard-remove', 'Delete ingredient', recipeEditSvgIcon('trash'))}
                        </div>
                    </div>`).join('') || '<p class="recipe-choices-empty">No standard ingredients. Add an ingredient or create a choice group.</p>'}</div>
            </section>
            <section class="recipe-choices-section">
                <header>
                    <span class="recipe-choices-symbol">&#8644;</span>
                    <div><h4>Ingredient Choices <span>(${choices.length})</span></h4><p>Choose one option per group. Only the selected option goes to your shopping list.</p></div>
                    ${ingredientSectionLayoutToggle('choices', 'Ingredient choices', panel.dataset.choicesLayout)}
                </header>
                <div class="recipe-choices-groups">${choices.map((row, groupIndex) => {
                const groups = recipeChoiceGroups(row);
                const selected = recipeChoiceDefault(row, groups);
                const editing = Boolean(row.recipeChoicesEditing);
                const label = recipeChoiceLabel(row, editing);
                const kind = recipeChoiceKind(groups);
                const noun = kind === 'bundle' ? 'Bundle' : 'Option';
                const restore = editing && !row.recipeChoicesNew
                    ? recipeChoiceButton('group-restore', 'Restore original wording', 'Restore',
                        fieldValuesFromRow(row).choice_label_mode === 'auto') : '';
                return `<article class="recipe-choice-group${editing ? ' is-editing' : ''}" data-choice-row="${rows.indexOf(row)}"><div class="recipe-choice-group-heading"><span class="recipe-choice-number">${groupIndex + 1}</span><div class="recipe-choice-group-title">${editing ? `<label>Choice group name<input data-choice-label aria-label="Choice group name" value="${escapeAttribute(label)}" placeholder="e.g. 1/2 cup butter (melted)"></label>${restore}` : `<h5>${escapeHtml(label || 'Untitled choice group')}</h5>`}<span>Choose 1${editing ? ' · Quantities below are for the original recipe (1×).' : ''}</span></div><div class="recipe-choice-tools">${recipeChoiceMoveButtons('group', 'choice group', groupIndex, choices.length)}${recipeChoiceButton('group-edit', editing ? 'Done editing group' : 'Edit choice group', editing ? 'Done' : 'Edit')}${recipeChoiceButton('group-remove', 'Remove choice group', recipeEditSvgIcon('trash'))}</div></div>
                    <div class="recipe-choice-options" role="radiogroup" aria-label="${escapeAttribute(label || 'Ingredient choice')}">${groups.map((group, optionIndex) => {
                        const isDefault = selected === group.id;
                        const name = group.values[0]?.alternative_label || `${noun} ${optionIndex + 1}`;
                        return `<div class="recipe-choice-option${isDefault ? ' is-default' : ''}" data-choice-option="${optionIndex}"><div class="recipe-choice-option-heading"><label class="recipe-choice-select"><input type="radio" name="choice-default-${rows.indexOf(row)}" data-choice-default aria-label="Use ${escapeAttribute(name)} as default" ${isDefault ? 'checked' : ''}><span>${escapeHtml(name)}</span>${isDefault ? '<span class="recipe-choice-default-badge">Default</span>' : ''}</label>${editing ? `<div class="recipe-choice-tools">${recipeChoiceMoveButtons('option', kind, optionIndex, groups.length)}${recipeChoiceButton('option-remove', 'Remove ' + kind, recipeEditSvgIcon('trash'), groups.length <= 2)}</div>` : ''}</div>
                        ${editing ? `<label class="recipe-choice-option-name">${noun} label<input data-choice-option-label aria-label="${noun} label" placeholder="${noun} ${optionIndex + 1}" value="${escapeAttribute(group.values[0]?.alternative_label || '')}"></label>` : ''}
                        <small data-choice-disclosure class="recipe-choice-disclosure" role="status" ${recipeChoiceDisclosure(name,group.values)?'':'hidden'}>${escapeHtml(recipeChoiceDisclosure(name,group.values))}</small>
                        <div class="recipe-choice-components">${group.values.map((value, index) => recipeChoiceIngredient(value, editing, index, group.values.length)).join('')}</div>${editing ? recipeChoiceButton('component-add', 'Add ingredient to ' + kind, '+ Add ingredient') : ''}</div>`;
                    }).join('')}</div>${editing ? `<div class="recipe-choice-group-footer"><span>Choosing an option adds every ingredient in it to the shopping list. Use a separate option for a replacement. Give each ingredient its own quantity before shopping. For unmeasured ingredients, add “to taste” or “as needed” in Notes.</span>${recipeChoiceButton('option-add', 'Add ' + kind, '+ Add ' + kind)}</div>` : ''}</article>`;
            }).join('') || '<p class="recipe-choices-empty">No choices yet. Use “Add choice group” or turn a standard ingredient into a choice.</p>'}</div></section>`;

        panel.querySelectorAll('[data-choice-field="unit"]').forEach(bindRecipeIngredientUnitPickerTrigger);
        panel.onclick = handleRecipeChoiceAction;
        panel.oninput = event => {
            handleRecipeChoiceInput(event);
            updateChoiceDisclosure(event.target.closest('[data-choice-option]'));
        };
        panel.onchange = handleRecipeChoiceSelection;
        globalThis.scheduleEditorFoodReview?.();
    } finally {
        recipeChoicesRendering = false;
    }
}

function recipeChoiceContext(control) {
    const article = control.closest('[data-choice-row]');
    const row = control.closest('.recipe-choices-view')?.previewChoiceRow
        || recipeEditIngredientRows()[Number(article?.dataset.choiceRow)];
    const groups = row ? recipeChoiceGroups(row) : [];
    const optionIndex = Number(control.closest('[data-choice-option]')?.dataset.choiceOption ?? -1);
    const componentIndex = Number(control.closest('[data-choice-component]')?.dataset.choiceComponent ?? -1);
    return {row, groups, optionIndex, componentIndex};
}

function handleRecipeChoiceInput(event) {
    const input = event.target;
    let {row, groups, optionIndex, componentIndex} = recipeChoiceContext(input);
    if (!row) return;
    // Legacy originals share the requirement row until the first actual option edit.
    if (optionIndex >= 0 && groups[0]?.rows[0] === row && !input.hasAttribute('data-choice-default')) {
        writeRecipeChoiceGroups(row, groups, recipeChoiceDefault(row, groups));
        groups = recipeChoiceGroups(row);
    }
    if (input.hasAttribute('data-choice-label')) {
        const restore = input.closest('[data-choice-row]')?.querySelector('[data-choice-action=group-restore]');
        if (restore) restore.disabled = false;
        recipeChoiceSetField(row, 'choice_label_mode', 'custom');
        recipeChoiceSetField(row, 'requirement_label', input.value);
        if (row.recipeChoicesNew) recipeChoiceSetField(row, 'ingredient', input.value);
    } else if (input.hasAttribute('data-choice-option-label')) {
        groups[optionIndex].rows.forEach(component => recipeChoiceSetField(component, 'alternative_label', input.value));
    } else if (input.dataset.choiceField) {
        const component = groups[optionIndex].rows[componentIndex];
        const field = input.dataset.choiceField;
        recipeChoiceSetField(component, field, input.type === 'checkbox' ? input.checked : input.value);
        if (field === 'optional') recipeChoiceSetField(component, 'section', input.checked ? 'optional' : 'main');
        if (field === 'ingredient') {
            // An edited identity must not retain a stale master-data purchase mapping.
            const original = recipeIngredientDirectField(component, 'original_text')?.value;
            if (original && !recipeIngredientDirectField(component, 'source_text')?.value) {
                recipeChoiceSetField(component, 'source_text', original);
            }
            recipeChoiceSetField(component, 'original_text', '');
            ['purchasable_item', 'parsed_name', 'normalized_name', 'master_normalized_name'].forEach(key => recipeChoiceSetField(component, key, input.value));
            ['ingredient_id', 'canonical_ingredient', 'purchase_group', 'ingredient_image_url', 'ingredient_image_generated_at', 'ingredient_image_prompt'].forEach(key => recipeChoiceSetField(component, key, ''));
            input.closest('[data-choice-component]').querySelector('.recipe-choice-image img')?.remove();
        }
        if (field === 'quantity' || field === 'unit') {
            recipeChoiceSetField(component, `base_${field}`, input.value);
            if (field === 'quantity') recipeChoiceSetField(component, 'quantity_text', '');
            else {
                recipeChoiceSetField(component, 'unit_id', recipeIngredientUnitRecord(input.value)?.id || '');
                recipeChoiceSetField(component, 'unit_raw', input.value);
            }
            applyRecipeScaleToIngredientRow(component, currentRecipeEditScaleMultiplier());
        }
    }
    if (row.isConnected !== false) {
        globalThis.scheduleEditorFoodReview?.();
        if (input.dataset.choiceField && fieldValuesFromRow(row).choice_label_mode === 'auto') {
            const label = recipeChoiceLabel(row);
            recipeChoiceSetField(row, 'requirement_label', label);
            input.closest('[data-choice-row]').querySelector('[data-choice-label]').value = label;
        }
        updateRecipeEditorDirtyState();
    }
}

function handleRecipeChoiceSelection(event) {
    if (!event.target.hasAttribute('data-choice-default')) return;
    const {row, groups, optionIndex} = recipeChoiceContext(event.target);
    event.target.blur();
    writeRecipeChoiceGroups(row, groups, groups[optionIndex].id);
    renderRecipeIngredientChoicesView();
    const panel = document.getElementById('recipeEditIngredientViewChoices');
    panel.querySelector(`[data-choice-row="${recipeEditIngredientRows().indexOf(row)}"] [data-choice-option="${optionIndex}"] [data-choice-default]`)?.focus();
    setRecipeEditStatus('Default option selected. Save Recipe to keep it.');
}

function changeRecipeChoiceBundles(groups, action, optionIndex, componentIndex) {
    const option = groups[optionIndex];
    if (action === 'option-add') groups.push(newRecipeChoiceOption());
    else if (action === 'option-remove' && groups.length > 2) groups.splice(optionIndex, 1);
    else if (action === 'component-add') option.values.push({
        ingredient: '', quantity: '', unit: '', optional: false, alternative_label: option.values[0]?.alternative_label || '',
    });
    else if (action === 'component-remove' && option.values.length > 1) option.values.splice(componentIndex, 1);
    else if (action.endsWith('-up') || action.endsWith('-down')) {
        const items = action.startsWith('option-') ? groups : option.values;
        const index = action.startsWith('option-') ? optionIndex : componentIndex;
        const next = index + (action.endsWith('up') ? -1 : 1);
        if (next >= 0 && next < items.length) [items[index], items[next]] = [items[next], items[index]];
    }
}

function handleRecipeChoiceAction(event) {
    const button = event.target.closest('[data-choice-action]');
    if (!button || button.disabled) return;
    const action = button.dataset.choiceAction;
    if (action === 'standard-layout' || action === 'choices-layout') {
        const section = action === 'standard-layout' ? 'standard' : 'choices';
        setIngredientSectionLayout(event.currentTarget, section, button.dataset.layout);
        return;
    }
    const {row, groups, optionIndex, componentIndex} = recipeChoiceContext(button);
    let defaultId = row ? recipeChoiceDefault(row, groups) : '';
    if (action === 'group-add') {
        addRecipeChoiceGroup();
    } else if (action === 'standard-edit') {
        recipeEditIngredientModalReturnView = 'choices';
        setRecipeEditIngredientView('table', {persist: false});
        setRecipeIngredientEditMode(row, true, {trigger: button});
        return;
    } else if (action === 'standard-convert') {
        row.recipeChoicesEditing = true;
        const original = {...fieldValuesFromRow(row)};
        const options = [newRecipeChoiceOption(original), newRecipeChoiceOption()];
        writeRecipeChoiceGroups(row, options, options[0].id);
    } else if (action === 'standard-remove') {
        if (!row || groups.length) return;
        const name = fieldValuesFromRow(row).ingredient?.trim() || 'this ingredient';
        if (!window.confirm(`Are you sure you want to delete ${name}?`)) return;
        const panel = document.getElementById('recipeEditIngredientViewChoices');
        const index = [...panel.querySelectorAll('[data-choice-action="standard-remove"]')].indexOf(button);
        removeRecipeEditRow(row);
        // The shared delete handler rebuilds the list. Keep focus on a non-destructive action.
        const edits = panel.querySelectorAll('[data-choice-action="standard-edit"]');
        (edits[index] || edits[index - 1] || document.querySelector('.recipe-edit-add-ingredient-button'))?.focus({preventScroll: true});
        return;
    } else if (action === 'group-restore') {
        recipeChoiceSetField(row, 'choice_label_mode', 'auto');
        recipeChoiceSetField(row, 'requirement_label', recipeChoiceGeneratedLabel(groups));
        updateRecipeIngredientSummary(row);
    } else if (action === 'group-edit') {
        row.recipeChoicesEditing = !row.recipeChoicesEditing;
        if (!row.recipeChoicesEditing) {
            updateRecipeIngredientSummary(row);
            updateRecipeIngredientRowIndexes();
        }
    } else if (action === 'group-remove') {
        if (!window.confirm('Remove this choice group and all of its options?')) return;
        recipeIngredientSubstitutionContainer(row)?.remove();
        row.remove();
        updateRecipeIngredientRowIndexes();
        applyRecipeIngredientColumnView();
    } else if (action.startsWith('group-')) {
        const allRows = recipeEditIngredientRows();
        const choiceRows = allRows.filter(candidate => recipeChoiceGroups(candidate).length);
        const index = choiceRows.indexOf(row);
        const target = choiceRows[index + (action.endsWith('up') ? -1 : 1)];
        if (!target) return;
        const from = allRows.indexOf(row);
        const to = allRows.indexOf(target);
        [allRows[from], allRows[to]] = [allRows[to], allRows[from]];
        allRows.forEach((candidate, order) => {
            candidate.recipeIngredientColumnViewCanonicalOrder = order;
            document.getElementById('recipeEditIngredients').appendChild(candidate);
        });
        updateRecipeIngredientRowIndexes();
        applyRecipeIngredientColumnView();
    } else {
        changeRecipeChoiceBundles(groups, action, optionIndex, componentIndex);
        writeRecipeChoiceGroups(row, groups, defaultId);
    }
    updateRecipeEditorDirtyState();
    renderRecipeIngredientChoicesView();
    const panel = document.getElementById('recipeEditIngredientViewChoices');
    if (!panel) return;
    if (action === 'group-add') panel.querySelector('[data-choice-row]:last-child [data-choice-label]')?.focus();
    else if (row?.isConnected) {
        const article = panel.querySelector(`[data-choice-row="${recipeEditIngredientRows().indexOf(row)}"]`);
        (article?.querySelector(`[data-choice-action="${action}"]:not(:disabled)`) || article?.querySelector('[data-choice-action="group-edit"]'))?.focus({preventScroll: true});
    }
}

function validateRecipeIngredientChoices(errors) {
    recipeEditIngredientRows().forEach(row => {
        const groups = recipeChoiceGroups(row);
        if (!groups.length) return;
        if (recipeEditIngredientView === 'choices' && !recipeChoiceDefault(row, groups)) {
            addRecipeEditorValidationError(errors, 'Choose one default option for each ingredient choice group.', recipeIngredientDirectField(row, 'default_option_id'));
        }
        if (!recipeChoiceLabel(row).trim()) {
            addRecipeEditorValidationError(errors, 'Enter a source requirement or label for the choice group.', recipeIngredientDirectField(row, 'requirement_label'));
        }
        if (row.recipeChoicesEditing && groups.length < 2) {
            addRecipeEditorValidationError(errors, 'A choice group needs at least two options.', recipeIngredientDirectField(row, 'ingredient'));
        }
    });
}
