/* Quick Edit is an alternate view of the mounted recipe form. Only the
 * unscaled editor rows are writable. The preview projection is for display. */
const byId = id => document.getElementById(id);
const esc = recipePreviewEscapeHtml;
const attr = recipePreviewEscapeAttribute;
const textField = row => row.querySelector('[data-field="text"]');
const field = (row, key) => row.querySelector(`[data-field="${key}"]`);
const lists = {
    ingredient: 'recipeEditIngredients', equipment: 'recipeEditEquipment', step: 'recipeEditInstructions',
    nutrition: 'recipeEditNutrition', notes: 'recipeEditRecipeNotes', reflection: 'recipeEditReflectionNotes',
};
const rows = kind => {
    if (kind === 'ingredient') return recipeEditIngredientRows().filter(row =>
        recipeIngredientDirectField(row, 'ingredient')?.value.trim() || recipeIngredientDirectField(row, 'original_text')?.value.trim());
    const selector = kind === 'step' ? 'instruction' : kind === 'reflection' ? 'reflection-note' : kind;
    const result = [...byId(lists[kind]).querySelectorAll(`.recipe-edit-${selector}-row`)];
    if (kind === 'nutrition') return result.filter(row => field(row, 'key').value || field(row, 'value').value);
    return result.filter(row => textField(row)?.value.trim());
};

function assignment() {
    const control = byId('recipeEditCookbookField');
    return {cookbook_id: currentRecipeEditorCookbookId(), cookbook_name: control.dataset.currentCookbookName,
        cookbook_is_unclassified: control.querySelector('.recipe-edit-cookbook-value')?.classList.contains('is-unclassified')};
}

function reindex(kind) {
    if (kind === 'ingredient') {
        updateRecipeIngredientRowIndexes();
        applyRecipeIngredientColumnView();
    } else if (kind === 'step') {
        updateRecipeInstructionStepNumbers();
        rows(kind).forEach(updateRecipeInstructionReadSummary);
    } else if (kind === 'equipment') updateRecipeEquipmentRowNumbers();
}

// Keep the original nodes (including blank rows, hidden data and bound listeners).
// Restoring via populateRecipeEditor would replace the editor's saved baseline.
function checkpoint(form) {
    const book = assignment();
    const sources = collectRecipeEditorCategorySources();
    const time = {...recipeEditTotalTimeCalculationStates.get(form)};
    const rating = currentRecipeRating();
    const sourceEditor = globalThis.recipeSourceEditor;
    const source = sourceEditor?.read('document_source_url');
    const children = Object.values(lists).map(id => [byId(id), [...byId(id).children]]);
    const steps = rows('step').map(row => [row, row.recipeStepMetadata]);
    const order = recipeEditIngredientRows().map(row => [row, row.recipeIngredientColumnViewCanonicalOrder]);
    const inputs = [...form.querySelectorAll('input,select,textarea')].filter(el =>
        el.type !== 'file' && (el.closest('#recipeEditEquipment,#recipeEditInstructions,#recipeEditNutrition,#recipeEditReflectionNotes,#recipeEditCategoriesSection') ||
            ['recipeEditDisplayName','recipeEditDescription','recipeEditServings','recipeEditLevel','recipeEditTotalTime',
                'recipeEditPrepTime','recipeEditCookTime','recipeEditInactiveTime','recipeEditMenuPrice','recipeEditMenuPriceCurrency',
                'recipeEditCuisineTags','recipeEditDietaryPreferences','recipeEditCategoryMenuSection'].includes(el.id)))
        .map(el => [el, el.value]);
    return {
        book, snapshot: recipeEditorCurrentSaveSnapshot(form),
        restore() {
            for (const [list, nodes] of children) list.replaceChildren(...nodes);
            for (const [row, metadata] of steps) row.recipeStepMetadata = metadata;
            for (const [row, index] of order) row.recipeIngredientColumnViewCanonicalOrder = index;
            for (const [input, value] of inputs) input.value = value;
            setRecipeRating(rating);
            if (source !== sourceEditor?.read('document_source_url')) sourceEditor.applyLink('document_source_url', source);
            delete form.dataset.pendingCookbookId;
            setRecipeEditorCookbook(book, recipeEditorCurrentUrl());
            setRecipeEditorMenuSectionValue(byId('recipeEditCategoryMenuSection').value);
            setFormCategorySources(form, sources, collectRecipeEditorCategoryValues());
            ['cuisine','dietary','custom'].forEach(renderRecipeEditMultiselect);
            refreshRecipeEditCategorySuggestions();
            syncRecipeEditCurrencyControl(byId('recipeEditMenuPriceCurrency'), byId('recipeEditMenuPriceCurrency').value);
            recipeEditTotalTimeCalculationStates.set(form, time);
            syncRecipeEditTotalTimeStatus();
            syncRecipeEditServingsStepper();
            setRecipeEditDifficultyValue(byId('recipeEditLevel').value);
            for (const kind of ['ingredient','step','equipment']) reindex(kind);
            updateRecipeNotesEmptyState();
            updateRecipeEditDescriptionCount();
            clearRecipeEditorValidation(form);
            syncRecipeEditCompactSummary();
            updateRecipeEditorDirtyState(form);
        },
    };
}

function action(label, run, icon = '', caption = '') {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'quick-action';
    button.title = label;
    button.setAttribute('aria-label', label);
    if (icon) button.innerHTML = recipeEditSvgIcon(icon);
    if (!icon || caption) button.append(caption || label);
    button.addEventListener('click', run);
    return button;
}

function setInput(control, value) {
    if (control.value === value) return;
    control.value = value;
    control.dispatchEvent(new Event('input', {bubbles: true}));
    control.dispatchEvent(new Event('change', {bubbles: true}));
}

function inlineText(element, control, label, changed, multi = false) {
    const button = action('Edit ' + label, edit, 'edit');
    button.classList.add('quick-pencil');
    const display = document.createElement('span');
    function show() {
        display.textContent = control.value || 'Add ' + label.toLowerCase();
        display.classList.toggle('quick-empty', !control.value);
        element.replaceChildren(display, button);
    }
    function edit() {
        if (element.querySelector('input,textarea')) return;
        const input = document.createElement(multi ? 'textarea' : 'input');
        input.className = 'quick-inline';
        input.setAttribute('aria-label', label);
        input.value = control.value;
        if (control.maxLength > 0) input.maxLength = control.maxLength;
        const resize = () => {
            if (!multi) return;
            input.style.height = 'auto';
            input.style.height = input.scrollHeight + 2 + 'px';
        };
        element.replaceChildren(input);
        resize();
        input.addEventListener('input', resize);
        input.addEventListener('keydown', event => {
            if (event.isComposing) return;
            if (event.key === 'Escape' || (event.key === 'Enter' && (!multi || event.ctrlKey || event.metaKey))) {
                event.preventDefault();
                event.stopPropagation();
                if (event.key === 'Escape') input.value = control.value;
                input.blur();
                button.focus({preventScroll: true});
            }
        });
        input.addEventListener('blur', () => {
            const next = input.value.trim();
            const previous = control.value;
            if (previous !== next) {
                setInput(control, next);
                changed(previous, next);
            }
            show();
        }, {once: true});
        input.focus({preventScroll: true});
        input.select();
    }
    display.addEventListener('click', edit);
    element.classList.add('quick-text');
    show();
}

function dialog(title, html, apply, setup) {
    const box = document.createElement('dialog');
    box.className = 'preview-edit-dialog';
    box.setAttribute('aria-labelledby', 'quick-dialog-title');
    box.innerHTML = `<form><header><h2 id="quick-dialog-title">${esc(title)}</h2>
        <button type="button" aria-label="Close" data-dismiss>×</button></header>
        <div class="quick-fields">${html}</div><p role="alert"></p>
        <footer><button type="button" data-dismiss>Cancel</button><button type="submit" class="is-primary">Done</button></footer></form>`;
    document.body.append(box);
    const form = box.querySelector('form');
    form.querySelectorAll('[data-dismiss]').forEach(button => button.onclick = () => box.close());
    box.addEventListener('close', () => box.remove(), {once: true});
    box.addEventListener('keydown', event => {
        if (event.key === 'Escape') event.stopPropagation();
    });
    form.onsubmit = event => {
        event.preventDefault();
        const error = apply(Object.fromEntries(new FormData(form)), form);
        if (error) box.querySelector('[role="alert"]').textContent = error;
        else box.close();
    };
    setup?.(form);
    box.showModal();
    form.querySelector('.quick-fields :is(input:not([type=hidden]),textarea,select)')?.focus();
    return box;
}

const input = (label, name, value = '', attributes = '') =>
    `<label>${esc(label)}<input name="${name}" value="${attr(value)}" ${attributes}></label>`;
const area = (label, name, value = '') =>
    `<label>${esc(label)}<textarea name="${name}" required rows="3">${esc(value)}</textarea></label>`;
const select = (label, name, selected, options) =>
    `<label>${esc(label)}<select name="${name}">${options.map(([key, text]) =>
        `<option value="${attr(key)}" ${key === selected ? 'selected' : ''}>${esc(text)}</option>`).join('')}</select></label>`;
const suggestions = (id, options) =>
    `<datalist id="${id}">${options.map(item => `<option value="${attr(item)}"></option>`).join('')}</datalist>`;


function classifications(refresh) {
    const form = byId('recipeEditForm');
    const singles = {meal_type: 'Meal type', main_ingredient: 'Main ingredient', cooking_method: 'Cooking method', occasion: 'Occasion'};
    const multiple = {cuisine: 'Cuisine categories', dietary: 'Dietary preferences', custom: 'Custom tags'};
    const fields = Object.entries(singles).map(([name, label]) => {
        const control = form.elements[name];
        return select(label, name, control.value, [...control.options].map(o => [o.value, o.text]));
    }).join('');
    const tags = Object.entries(multiple).map(([kind,label]) =>
        `<fieldset data-tags="${kind}"><legend>${label}</legend><div></div>
        ${input('Add tag',kind,'',`list="suggest-${kind}" autocomplete="off"`)}
        ${suggestions('suggest-' + kind, recipeEditMultiselectOptions(kind))}
        <button type="button">Add</button></fieldset>`).join('');
    const pending = {};
    dialog('Classification', `<div class="quick-grid">${fields}</div>${tags}`, data => {
        for (const key of Object.keys(singles)) setInput(form.elements[key], data[key]);
        for (const kind of Object.keys(multiple)) {
            const values = uniqueRecipeEditMultiselectValues([...pending[kind], ...data[kind].split(/[,;\n]/)], kind);
            if (values.join() !== recipeEditMultiselectValues(kind).join()) setRecipeEditMultiselectValues(kind, values);
        }
        refresh();
    }, editor => {
        editor.querySelectorAll('[data-tags]').forEach(group => {
            const kind = group.dataset.tags;
            pending[kind] = [...recipeEditMultiselectValues(kind)];
            const control = group.querySelector('input');
            const paint = () => group.querySelector('div').replaceChildren(...pending[kind].map((tag,i) =>
                action('Remove ' + tag, () => {pending[kind].splice(i, 1); paint();}, '', tag + ' ×')));
            const add = () => {
                pending[kind] = uniqueRecipeEditMultiselectValues([...pending[kind], ...control.value.split(/[,;\n]/)], kind);
                control.value = '';
                paint();
                control.focus();
            };
            group.querySelector(':scope > button').onclick = add;
            control.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); add(); } };
            paint();
        });
    });
}

function editAssignment(original, refresh) {
    const book = assignment();
    const books = recipeEditorCookbookMenuButtons(byId('recipeEditCookbookField'), '[data-recipe-edit-cookbook-option]')
        .filter(button => !button.disabled).map(button => button.dataset);
    const options = books.map(b => [b.cookbookId,b.cookbookName]);
    if (!options.some(([id]) => id === book.cookbook_id)) options.unshift([book.cookbook_id,book.cookbook_name || 'Unassigned']);
    const sections = recipeEditorMenuSectionMenus().flatMap(menu => [...menu.querySelectorAll('[data-recipe-edit-menu-section-row]')]);
    const currency = byId('recipeEditMenuPriceCurrency');
    const price = byId('recipeEditMenuPrice');
    dialog('Cookbook assignment', select('Cookbook','book',book.cookbook_id,options)
        + input('Section','section',currentRecipeEditorMenuSectionValue(),'list="quick-sections"')
        + '<datalist id="quick-sections"></datalist><div class="quick-grid">'
        + input('Menu price (optional)','price',price.value,'inputmode="decimal"')
        + select('Currency','currency',currency.value,RECIPE_EDIT_MENU_PRICE_CURRENCIES.map(c => [c.code, c.code])) + '</div>',
    data => {
        const target = books.find(b => b.cookbookId === data.book);
        if (data.price.trim() && !recipeMenuPriceAmountValue(data.price, data.currency)) return 'Enter a valid price.';
        if (target && data.book !== book.cookbook_id) {
            setRecipeEditorCookbook({cookbook_id: data.book, cookbook_name: target.cookbookName,
                cookbook_is_unclassified: target.cookbookUnclassified === '1'}, recipeEditorCurrentUrl());
            if (data.book === original.cookbook_id) delete byId('recipeEditForm').dataset.pendingCookbookId;
            else byId('recipeEditForm').dataset.pendingCookbookId = data.book;
        }
        if (currentRecipeEditorMenuSectionValue() !== data.section.trim()) setRecipeEditorMenuSectionValue(data.section, {userSelected: true});
        syncRecipeEditCurrencyControl(currency, data.currency);
        setInput(price, data.price.trim());
        refresh();
    }, form => {
        const update = () => byId('quick-sections').replaceChildren(...sections
            .filter(row => row.dataset.cookbookId === form.elements.book.value)
            .map(row => new Option(row.dataset.menuSection)));
        form.elements.book.onchange = update;
        update();
    });
}

function editNutrition(refresh) {
    const html = `<div class="quick-nutrients"></div><button type="button" data-add>Add nutrient</button>`;
    dialog('Nutrition per original recipe', html, (data, form) => {
        const pending = [...form.querySelectorAll('.quick-grid')].map(line => ({
            row: line.sourceRow, key: line.querySelector('input').value.trim(), value: line.querySelectorAll('input')[1].value.trim(),
        }));
        if (pending.some(item => !item.key || !item.value)) return 'Enter a name and value for each nutrient.';
        for (const row of rows('nutrition')) if (!pending.some(item => item.row === row)) row.remove();
        for (const {row,key,value} of pending) {
            if (!row) addRecipeNutritionRow({key,value});
            else {
                setInput(field(row,'key'), key);
                setInput(field(row,'value'), value);
            }
        }
        refresh();
    }, form => {
        const add = (row, key = '') => {
            const line = document.createElement('div');
            line.className = 'quick-grid';
            line.sourceRow = row;
            line.innerHTML = input('Nutrient','name',row ? field(row,'key').value : key,'required')
                + input('Value','value',row ? field(row,'value').value : '', 'required list="quick-basis"');
            line.append(action('Remove nutrient', () => line.remove(), 'trash'));
            form.querySelector('.quick-nutrients').append(line);
            return line;
        };
        const list = rows('nutrition');
        list.forEach(row => add(row));
        if (!list.some(row => field(row,'key').value === 'serving_basis')) {
            form.querySelector('[data-add]').after(action('Add serving basis', event => {
                add(null, 'serving_basis').querySelector('[name=value]').focus();
                event.currentTarget.remove();
            }));
        }
        form.insertAdjacentHTML('beforeend',suggestions('quick-basis',['per serving','whole recipe']));
        form.querySelector('[data-add]').onclick = () => add().querySelector('input').focus();
    });
}

// Image endpoints persist immediately. Defer requests until the recipe has
// saved and resolve the final position of each row before the form is rebuilt.
function editImage(images, row, kind, refresh) {
    const cover = kind === 'cover';
    const existing = cover ? byId('recipeEditCoverImage').getAttribute('src') : field(row, kind + '_image_url').value;
    const name = cover ? 'Recipe' : kind === 'step' ? 'Step' : 'Equipment';
    const pending = images.get(row);
    const choices = [['keep','Keep current image'],['upload','Upload an image'],['generate',existing ? 'Regenerate image' : 'Generate image']];
    if (existing) choices.push(['remove','Remove image']);
    const current = pending?.file ? URL.createObjectURL(pending.file) : existing;
    const box = dialog(name + ' image', `<img class="quick-image" alt="" hidden>`
        + select('Image action','mode',pending?.mode || 'keep',choices)
        + input('Image file','image','', 'type="file" accept="image/png,image/jpeg,image/webp,image/gif,image/bmp,image/avif"')
        + '<small>Image changes run when you save the recipe.</small>', data => {
        const file = data.image?.size ? data.image : pending?.file;
        if (data.mode === 'upload' && !file) return 'Choose an image to upload.';
        if (data.mode === 'keep') images.delete(row);
        else images.set(row, {kind, mode: data.mode, file: data.mode === 'upload' ? file : null});
        refresh();
    }, form => {
        const img = form.querySelector('img');
        if (current) { img.src = current; img.hidden = false; }
        const file = form.elements.image;
        const mode = form.elements.mode;
        mode.onchange = () => { file.parentNode.hidden = mode.value !== 'upload'; };
        mode.onchange();
        file.onchange = () => {
            if (!file.files[0]) return;
            const url = URL.createObjectURL(file.files[0]);
            img.src = url;
            img.hidden = false;
            form.closest('dialog').addEventListener('close', () => URL.revokeObjectURL(url), {once:true});
        };
    });
    if (pending?.file) box.addEventListener('close', () => URL.revokeObjectURL(current), {once:true});
}

async function saveImage({kind, mode, file, index}) {
    const cover = kind === 'cover';
    const row = cover ? null : rows(kind)[index];
    const panel = row?.querySelector(`[data-${kind}-image-panel]`);
    if (!cover && !panel) return false;
    if (mode === 'upload') {
        const control = cover ? byId('recipeEditCoverUpload') : panel.querySelector('[data-recipe-image-upload]');
        const transfer = new DataTransfer();
        transfer.items.add(file);
        control.files = transfer.files;
        return cover ? uploadRecipeCoverImage(control) : uploadRecipeDetailImage(control);
    }
    if (mode === 'remove') return cover ? removeRecipeCoverImage(byId('recipeEditCoverRemove'))
        : removeRecipeDetailImage(recipeImagePanelRemoveButton(panel));
    if (cover) return generateRecipeCoverImage(byId('recipeEditCoverGenerate'));
    const generate = recipeImagePanelGenerateButton(panel);
    return kind === 'step' ? generateRecipeStepImage(generate) : generateRecipeEquipmentImage(generate);
}


// Edit a fresh canonical row, leaving the previous row (and its option nodes)
// intact for Cancel. Preserve persisted indexes and identity when replacing it.
function editableIngredient(row, item = collectRecipeIngredientRows()[rows('ingredient').indexOf(row)]) {
    const next = addRecipeIngredientRow(item, {persistedIndex: recipeIngredientModalPersistedIndex(row), deferChoiceInitialization: true});
    next.recipeIngredientColumnViewCanonicalOrder = row.recipeIngredientColumnViewCanonicalOrder;
    row.replaceWith(next);
    reindex('ingredient');
    return next;
}

function editChoices(original, refresh, newChoice) {
    const row = editableIngredient(original);
    if (newChoice) {
        const first = {id:nextRecipeIngredientAlternativeId(), values:[newChoice]};
        const second = {id:nextRecipeIngredientAlternativeId(), values:[{ingredient:'',quantity:'',unit:''}]};
        writeRecipeChoiceGroups(row, [first, second], first.id);
    }
    const panel = byId('recipeEditIngredientViewChoices');
    const marker = document.createComment('Ingredient choices');
    const hidden = panel.hidden;
    let accepted = false;
    const box = dialog('Edit ingredient choices', '', () => {
        if (!recipeChoiceLabel(row).trim() || recipeChoiceGroups(row).some(g => g.values.some(v => !v.ingredient?.trim()))) {
            return 'Give each ingredient a name or remove its empty row.';
        }
        accepted = true;
    }, form => {
        panel.before(marker);
        form.querySelector('.quick-fields').append(panel);
        panel.previewChoiceRow = row;
        panel.hidden = false;
        row.recipeChoicesEditing = true;
        renderRecipeIngredientChoicesView();
    });
    box.classList.add('quick-choices');
    box.addEventListener('close', () => {
        delete panel.previewChoiceRow;
        row.recipeChoicesEditing = false;
        if (!accepted) row.replaceWith(original);
        panel.hidden = hidden;
        marker.replaceWith(panel);
        updateRecipeIngredientSummary(accepted ? row : original);
        reindex('ingredient');
        refresh();
    }, {once:true});
    return box;
}

function updateStepReferences(kind, previous, next) {
    if (!previous || previous === next || !['equipment','ingredient'].includes(kind)) return;
    const key = kind === 'equipment' ? 'equipment_used' : 'ingredients_used';
    for (const step of rows('step')) {
        const meta = step.recipeStepMetadata;
        const values = meta?.[key];
        if (!Array.isArray(values) || !values.includes(previous)) continue;
        const updated = values.map(value => value === previous ? next : value).filter(Boolean);
        step.recipeStepMetadata = {...meta, [key]: [...new Set(updated)]};
        if (kind === 'equipment') step.recipeStepMetadata.equipment_used_manual = true;
    }
}

function editIngredient(row, refresh) {
    if (row && recipeChoiceGroups(row).length) return editChoices(row, refresh);
    const item = row ? collectRecipeIngredientRows()[rows('ingredient').indexOf(row)] : {};
    return ingredientDialog(row ? 'Edit ingredient' : 'Add ingredient', item, data => {
        if (row) updateStepReferences('ingredient', recipeIngredientDirectField(row,'ingredient').value, item.ingredient);
        const result = row ? editableIngredient(row,item) : addRecipeIngredientRow(item);
        if (data.choices) editChoices(result, refresh, item);
        else refresh();
    });
}

function ingredientDialog(title, item, apply, {component = false, bundleName = ''} = {}) {
    const units = [...recipeIngredientUnitRegistry().units.map(unit => unit.name), ...recipeIngredientCustomUnitNames()];
    const optional = recipeIngredientIsOptional(item);
    return dialog(title, bundleName
        + input('Ingredient','ingredient',item.ingredient,'required list="quick-ingredients" autocomplete="off"')
        + '<datalist id="quick-ingredients"></datalist><div class="quick-grid">'
        + input('Quantity','quantity',item.quantity) + input('Unit','unit',item.unit,'list="quick-units"') + '</div>'
        + suggestions('quick-units', units)
        + input('Preparation','preparation',item.preparation) + input('Notes','notes',item.notes)
        + (component
            ? `<label class="quick-check"><input type="checkbox" name="optional" ${optional ? 'checked' : ''}>Optional ingredient</label>`
            : '<label class="quick-check"><input type="checkbox" name="choices">Add alternative bundles</label>'),
    data => {
        const name = data.ingredient.trim();
        if (!name) return 'Enter an ingredient name.';
        if (data.quantity && recipeEditorNumericExpressionIsMalformed(data.quantity)) return 'Enter a valid quantity.';
        if (item.ingredient && name !== item.ingredient) {
            for (const key of ['ingredient_id','canonical_ingredient','purchase_group','ingredient_image_url',
                'ingredient_image_generated_at','ingredient_image_prompt','food_review']) delete item[key];
            Object.assign(item,{parsed_name:name,normalized_name:name,master_normalized_name:name,purchasable_item:name});
        }
        if (item.quantity !== data.quantity) item.quantity_text = '';
        if (item.unit !== data.unit) { item.unit_id = ''; item.unit_raw = data.unit.trim(); }
        Object.assign(item, {ingredient:name, quantity:data.quantity.trim(), base_quantity:data.quantity.trim(),
            unit:data.unit.trim(), base_unit:data.unit.trim(), preparation:data.preparation.trim(), notes:data.notes.trim()});
        if (component) {
            item.optional = Boolean(data.optional);
            if (item.optional !== optional) item.section = item.optional ? 'optional' : 'main';
            canonicalRecipeIngredientAmountForSave(item);
        }
        apply(data);
    }, form => {
        const control = form.elements.ingredient;
        let timer;
        control.oninput = () => {
            clearTimeout(timer);
            const search = control.value.trim().slice(0,80);
            if (!search) return;
            timer = setTimeout(async () => {
                if (!control.isConnected) return;
                try {
                    const response = await fetch(masterDataViewerUrl('/api/master-data/ingredients/options', {search,limit:'20'}));
                    if (!response.ok) return;
                    const result = await response.json();
                    if (control.isConnected && search === control.value.trim()) {
                        form.querySelector('datalist').replaceChildren(...(result.ingredients || []).map(it => new Option(it.name || it.normalized_name)));
                    }
                } catch { /* A custom ingredient can always be entered. */ }
            }, 250);
        };
    });
}

function moveActions(name, index, count, move) {
    return [-1,1].map(delta => {
        const button = action('Move ' + name + (delta < 0 ? ' up' : ' down'), () => move(delta), 'arrow-down');
        if (delta < 0) button.classList.add('quick-up');
        button.disabled = index + delta < 0 || index + delta >= count;
        return button;
    });
}

function bundleTools(items, index, isBundle, edit, update, defaultId) {
    const name = isBundle ? 'bundle' : 'bundle ingredient';
    const strip = document.createElement('div');
    strip.className = 'quick-row-tools';
    const remove = action('Delete ' + name, () => {
        const message = isBundle && items[index].id === defaultId
            ? 'Delete this default bundle? The first remaining bundle will become the default.'
            : `Delete this ${name}?`;
        if (!window.confirm(message)) return;
        items.splice(index, 1);
        update(Math.min(index, items.length - 1));
    }, 'trash');
    remove.disabled = items.length <= (isBundle ? 2 : 1);
    if (remove.disabled) remove.title = isBundle ? 'Keep at least two bundles' : 'Keep at least one ingredient in the bundle';
    strip.append(action(isBundle ? 'Rename bundle' : 'Edit bundle ingredient', edit, 'edit'),
        ...moveActions(name, index, items.length, delta => {
            const next = index + delta;
            [items[index], items[next]] = [items[next], items[index]];
            update(next);
        }), remove);
    return strip;
}

// Preparation checks are stored by component position. Keep referencing the
// original positions during a draft, then remap them only after a successful save.
function finishBundleChecks(orders, saved) {
    for (const [prefix, {positions, size, next}] of orders) {
        const key = index => 'recipe-task-checked:' + prefix + index;
        const checked = positions.map(index => localStorage.getItem(key(index)) === '1');
        for (let i = saved ? 0 : size; i < next; i++) {
            if (saved && checked[i]) localStorage.setItem(key(i), '1');
            else localStorage.removeItem(key(i));
        }
    }
}

function decorateBundles(line, row, refresh, url, orders) {
    // Group values are detached copies of the original form fields. Only a
    // confirmed action replaces the row, keeping the pre-edit draft intact.
    const groups = recipeChoiceGroups(row);
    const options = line.querySelector('.recipe-preview-choice-options');
    const defaultId = recipeChoiceDefault(row, groups) || options.querySelector(':checked')?.value;
    const page = line.closest('#recipePreviewPage');
    const nameInput = (index, label = '') => input('Bundle name', 'bundle', label, `placeholder="Bundle ${index + 1}"`);
    async function update(index, component) {
        if (!row.isConnected) return;
        writeRecipeChoiceGroups(editableIngredient(row), groups, defaultId);
        await refresh();
        const current = page.querySelector(`[data-quick-kind="ingredient"][data-quick-index="${line.dataset.quickIndex}"]`);
        const option = current?.querySelectorAll('.recipe-preview-choice-option')[index];
        const target = component == null ? option : option?.querySelectorAll('li')[component];
        target?.querySelector('.quick-row-tools button')?.focus({preventScroll:true});
    }

    options.querySelectorAll('.recipe-preview-choice-option').forEach((option, position) => {
        const heading = option.querySelector('.recipe-preview-option-heading');
        const radio = heading.querySelector('input');
        const id = radio.value;
        const group = groups.find(group => group.id === id) || groups[position];
        if (!group) return;
        const index = groups.indexOf(group);
        const values = group.values;
        const label = values.find(value => value.alternative_label)?.alternative_label || '';
        const rename = () => dialog('Rename bundle', nameInput(index, label), data => {
            values.forEach(value => value.alternative_label = data.bundle.trim());
            update(index);
        });
        // Buttons stay outside the radio label so they never select a bundle.
        const header = document.createElement('div');
        header.className = 'quick-bundle-heading';
        heading.before(header);
        header.append(heading, bundleTools(groups, index, true, rename, update, defaultId));

        const prefix = recipePreviewIngredientTaskKey(url, radio.dataset.previewRequirement, id, '');
        const order = orders.get(prefix) || {size:values.length, next:values.length, positions:values.map((_, i) => i)};
        const positions = new Map(values.map((value, i) => [value, order.positions[i]]));
        const updateItems = component => {
            order.positions = values.map(value => positions.get(value) ?? order.next++);
            orders.set(prefix, order);
            update(index, component);
        };
        const edit = component => {
            const adding = component === values.length;
            const item = canonicalRecipeIngredientAmountForSave(values[component] || {});
            ingredientDialog(adding ? 'Add ingredient to bundle' : 'Edit bundle ingredient', item, () => {
                item.alternative_label = label;
                values[component] = item;
                if (adding) updateItems(component);
                else update(index, component);
            }, {component:true});
        };
        option.querySelectorAll('li').forEach((node, component) => {
            if (!values[component]) return;
            node.dataset.quickKind = 'component';
            const check = node.querySelector('.recipe-task-check');
            if (check) check.dataset.taskKey = prefix + order.positions[component];
            const copy = node.querySelector('.recipe-task-text, .recipe-preview-option-text');
            copy.title = 'Edit bundle ingredient';
            copy.onclick = () => edit(component);
            node.append(bundleTools(values, component, false, () => edit(component), updateItems));
        });
        option.append(action('Add ingredient to bundle', () => edit(values.length), 'plus', 'Add Ingredient'));
    });

    options.after(action('Add bundle', () => {
        const item = {};
        ingredientDialog('Add bundle', item, data => {
            item.alternative_label = data.bundle.trim();
            groups.push({id:nextRecipeIngredientAlternativeId(), values:[item]});
            update(groups.length - 1);
        }, {component:true, bundleName:nameInput(groups.length)});
    }, 'plus', 'Add Bundle'));
}

function editStep(row, refresh) {
    const meta = row?.recipeStepMetadata || {};
    const references = (name,label,items) => {
        const current = Array.isArray(meta[name]) ? meta[name] : [];
        const values = [...new Set([...items,...current.filter(v => typeof v === 'string')].filter(Boolean))];
        if (!values.length) return '';
        return `<fieldset class="quick-references"><legend>${label}</legend>${values.map(value =>
            `<label class="quick-check"><input type="checkbox" name="${name}" value="${attr(value)}" ${current.includes(value) ? 'checked' : ''}>${esc(value)}</label>`).join('')}</fieldset>`;
    };
    return dialog(row ? 'Step details' : 'Add step',
        area('Instruction','instruction',row ? textField(row).value : '')
        + input('Section','section',meta.section || '')
        + '<div class="quick-grid">' + input('Time','time',meta.time || '')
        + input('Temperature','temperature',meta.temperature || '') + '</div>'
        + references('equipment_used','Equipment',collectRecipeEquipmentRows().map(item => item.equipment))
        + references('ingredients_used','Ingredients',collectRecipeIngredientRows().map(item => item.ingredient)),
    (data,form) => {
        const text = data.instruction.trim();
        if (!text) return 'Enter an instruction.';
        const target = row || addRecipeInstructionRow(text);
        setInput(textField(target), text);
        const updated = {...meta};
        for (const key of ['section','time','temperature']) {
            if (data[key].trim() !== String(meta[key] || '')) updated[key] = data[key].trim() || null;
        }
        for (const key of ['equipment_used','ingredients_used']) {
            const previous = Array.isArray(meta[key]) ? meta[key] : [];
            const selected = new FormData(form).getAll(key);
            if (key === 'equipment_used' && (selected.some(v => !previous.includes(v)) || previous.some(v => !selected.includes(v)))) {
                updated.equipment_used_manual = true;
            }
            if (selected.length || previous.length) updated[key] = [...previous.filter(v => typeof v !== 'string'), ...selected];
        }
        target.recipeStepMetadata = updated;
        reindex('step');
        refresh();
    });
}

function addSimpleRow(kind,refresh) {
    const note = kind === 'reflection';
    const name = note ? 'reflection note' : 'equipment';
    return dialog('Add ' + name,
        (note ? area : input)(note ? 'Reflection note' : 'Equipment', 'value', '', 'required'),
    data => {
        const value = data.value.trim();
        if (!value) return 'Enter ' + name + '.';
        if (note) addRecipeReflectionNoteRow({text:value});
        else addRecipeEquipmentRow(value);
        refresh();
    });
}

function reorder(kind, row, delta) {
    const list = rows(kind);
    const index = list.indexOf(row);
    const other = list[index+delta];
    if (!other) return;
    if (kind === 'ingredient') {
        const all = recipeEditIngredientRows();
        const a = all.indexOf(row), b = all.indexOf(other);
        [all[a],all[b]] = [other,row];
        all.forEach((node,i) => {
            node.recipeIngredientColumnViewCanonicalOrder = i;
            byId(lists[kind]).append(node);
        });
    } else if (delta < 0) other.before(row);
    else other.after(row);
    reindex(kind);
}


export async function startQuickEdit(state) {
    const {page} = state;
    const form = byId('recipeEditForm');
    if (form.dataset.saving === 'true' || globalThis.recipeSourceEditor?.beforeSave() === false) {
        recipePreviewStatus('Finish your current edit or save before starting Quick Edit.', true);
        return;
    }
    const baseline = checkpoint(form);
    const bundleChecks = new Map();
    const earlierEdits = recipeEditorHasUnsavedChanges(form);
    const images = new Map();
    const previousScale = state.options.scale;
    const previousSelection = state.selections;
    const trigger = page.querySelector('[data-preview-action="edit"]');
    const status = byId('recipePreviewStatus');
    const banner = document.createElement('div');
    banner.className = 'quick-banner';
    const controller = new AbortController();
    const {signal} = controller;
    let saving = false;
    const activeDialog = () => document.querySelector('dialog.preview-edit-dialog[open]');
    const cancel = action('Cancel', () => { if (!saving) finish(false); });
    const save = action('Save Changes', commit, 'check', 'Save Changes');
    save.classList.add('is-primary');
    trigger.hidden = true;
    trigger.after(cancel,save);
    status.before(banner);
    page.classList.add('is-quick-editing');
    state.options.scale = 1;
    const scaleControls = [...page.querySelectorAll('[data-preview-scale], #recipePreviewServings')].map(el => el.closest('.recipe-preview-control'));
    scaleControls.forEach(el => el.hidden = true);

    function sync() {
        state.draft = recipePreviewDraft();
        state.selections = undefined;
        page.querySelector('[data-preview-breadcrumb]').textContent = state.draft.display_name || 'Recipe';
        updateRecipeEditorDirtyState(form);
    }
    function refresh() {
        if (state.quick && !saving) {
            sync();
            return refreshIntegratedRecipePreview();
        }
    }
    function dirty() {
        return Boolean(images.size || form.dataset.pendingCookbookId || baseline.snapshot !== recipeEditorCurrentSaveSnapshot(form)
            || page.querySelector('.quick-inline') || activeDialog());
    }
    function exit(saved) {
        controller.abort();
        activeDialog()?.close();
        byId('recipeSummaryEditor')?.querySelector('[data-summary-cancel]')?.click();
        delete state.quick;
        finishBundleChecks(bundleChecks, saved);
        if (!saved) baseline.restore();
        state.options.scale = previousScale;
        page.classList.remove('is-quick-editing');
        for (const node of [save,cancel,banner]) node.remove();
        trigger.hidden = false;
        scaleControls.forEach(el => el.hidden = false);
        sync();
        if (!saved) state.selections = previousSelection;
    }
    async function finish(saved, message = '') {
        exit(saved);
        await refreshIntegratedRecipePreview();
        if (integratedRecipePreview !== state) return;
        if (state.projectionReady) recipePreviewStatus(message || (saved ? 'Recipe saved successfully.' : 'Quick edits canceled.'));
        trigger.focus({preventScroll:true});
    }
    function leave() {
        if (saving || (dirty() && !window.confirm('You have unsaved Quick Edit changes. Discard them and return to the editor?'))) return false;
        exit(false);
        return true;
    }
    window.addEventListener('beforeunload', event => {
        if (saving || dirty()) { event.preventDefault(); event.returnValue = ''; }
    }, {signal});
    window.addEventListener('beforeprint', () => page.querySelector('.quick-inline')?.blur(), {signal});

    async function commit() {
        if (saving) return;
        const pending = [...images].map(([row,change]) => ({...change, index:row ? rows(change.kind).indexOf(row) : 0}))
            .filter(change => change.index >= 0);
        saving = true;
        page.inert = true;
        save.textContent = 'Saving…';
        let saved = false;
        let message = '';
        try {
            const result = await saveRecipeEditor();
            if (!result) {
                const summary = byId('recipeEditValidationSummary');
                const errors = summary.hidden ? '' : [...summary.querySelectorAll('li')].map(el => el.textContent).join(' ');
                recipePreviewStatus(errors || byId('recipeEditStatus').textContent || 'Changes were not saved.', true);
                return;
            }
            saved = true;
            state.url = result.sourceUrl;
            message = byId('recipeSaveProgressSummary')?.textContent || 'Recipe saved successfully.';
            if (form.dataset.pendingCookbookId) {
                // A follow-up move failed after the recipe itself was saved.
                delete form.dataset.pendingCookbookId;
                setRecipeEditorCookbook(baseline.book, state.url);
            }
            hideRecipeSaveProgressOverlay();
            for (const change of pending) {
                recipePreviewStatus('Updating images…');
                const ok = await saveImage(change);
                if (!ok) message += ` The ${change.kind} image was not updated.`;
            }
        } catch (error) {
            if (saved) message = 'Recipe saved. Image update failed. ' + error.message;
            else recipePreviewStatus(error.message || 'Unable to save. Your edits are still available.',true);
        } finally {
            page.inert = false;
            saving = false;
            if (saved) await finish(true, message);
            else {
                hideRecipeSaveProgressOverlay();
                save.innerHTML = recipeEditSvgIcon('check') + 'Save Changes';
                status.scrollIntoView({block:'nearest'});
            }
        }
    }

    function editRow(kind,row) {
        if (kind === 'ingredient') editIngredient(row,refresh);
        else if (kind === 'step') editStep(row,refresh);
        else addSimpleRow(kind,refresh);
    }

    function tools(kind,row,index,count) {
        const strip = document.createElement('div');
        strip.className = 'quick-row-tools';
        const name = kind === 'reflection' ? 'reflection note' : kind;
        if (kind === 'ingredient' || kind === 'step') {
            strip.append(action('Edit ' + name, () => editRow(kind,row), kind === 'step' ? 'settings' : 'edit'));
        }
        if (kind === 'equipment' || kind === 'step') {
            const image = action('Edit ' + name + ' image', () => editImage(images,row,kind,refresh), 'image');
            image.classList.toggle('has-change',images.has(row));
            strip.append(image);
        }
        strip.append(...moveActions(name, index, count, async delta => {
            reorder(kind,row,delta);
            await refresh();
            page.querySelector(`[data-quick-kind="${kind}"][data-quick-index="${index+delta}"] > .quick-row-tools button`)?.focus({preventScroll:true});
        }));
        strip.append(action('Delete ' + name, () => {
            if (!window.confirm(`Delete this ${name} from the recipe?`)) return;
            images.delete(row);
            if (kind === 'ingredient') updateStepReferences(kind, recipeIngredientDirectField(row,'ingredient')?.value, '');
            if (kind === 'equipment') updateStepReferences(kind, textField(row).value, '');
            row.remove();
            reindex(kind);
            refresh();
        }, 'trash'));
        return strip;
    }

    function decorateRows(kind, section, selector) {
        const list = rows(kind);
        section.querySelectorAll(selector).forEach((line,i) => {
            const row = list[i];
            if (!row) return;
            line.dataset.quickKind = kind;
            line.dataset.quickIndex = i;
            const copy = line.querySelector(':scope > .recipe-task-text');
            if (kind === 'ingredient') {
                if (line.matches('.recipe-preview-choice-group')) decorateBundles(line,row,refresh,state.url,bundleChecks);
                if (copy) {
                    copy.onclick = e => {e.stopPropagation(); editRow(kind,row);};
                    copy.title = 'Edit ingredient';
                }
            } else if (kind === 'step') {
                const body = line.querySelector('div');
                const content = document.createElement('span');
                body.childNodes.forEach(node => { if (node.nodeType === Node.TEXT_NODE) node.replaceWith(content); });
                if (!content.isConnected) body.prepend(content);
                inlineText(content,textField(row),'Instruction ' + (i+1),() => {updateRecipeInstructionReadSummary(row);sync();},true);
            } else if (kind === 'equipment') {
                inlineText(copy,textField(row),'Equipment',(previous,next) => {
                    updateStepReferences(kind,previous,next);
                    sync();
                    // Update the step captions without replacing the next focus target.
                    rows('step').forEach((step,index) => {
                        const body = page.querySelector(`[data-quick-kind="step"][data-quick-index="${index}"] > div`);
                        body?.querySelector('.recipe-preview-step-meta')?.remove();
                        if (body) body.insertAdjacentHTML('beforeend', recipePreviewInstructionMetadata(step.recipeStepMetadata));
                    });
                });
            } else inlineText(copy,textField(row),'Reflection note',sync,true);
            line.append(tools(kind,row,i,list.length));
        });
        const label = kind === 'reflection' ? 'reflection note' : kind;
        section.append(action('Add ' + label, () => editRow(kind,null),'plus','Add ' + label));
    }

    function decorate() {
        const card = page.querySelector('.recipe-preview-card');
        const one = selector => card.querySelector(selector);
        banner.textContent = 'Quick Edit · Original quantities (1×)'
            + (earlierEdits ? ' · Save Changes includes your earlier editor draft.' : '')
            + (images.size ? ` · ${images.size} pending image change${images.size > 1 ? 's' : ''}` : '');
        const title = one('h1');
        inlineText(title,byId('recipeEditDisplayName'),'Recipe title',() => {
            sync();
            document.title = (state.draft.display_name || 'Recipe') + ' - AI Pantry';
        });
        let description = one('.recipe-preview-description');
        if (!description) {
            description = document.createElement('p');
            description.className = 'recipe-preview-description';
            one('.recipe-preview-summary-text').append(description);
        }
        inlineText(description,byId('recipeEditDescription'),'Description',sync,true);
        const image = action('Edit recipe image', () => editImage(images,null,'cover',refresh),'image','Edit image');
        image.classList.add('quick-photo');
        one('[data-preview-image]').append(image);
        const tags = one('.recipe-preview-tags');
        const assignmentLine = one('.recipe-preview-assignment');
        for (const [node,label,open] of [[tags,'Edit classification and tags',() => classifications(refresh)],
            [assignmentLine,'Edit cookbook assignment',() => editAssignment(baseline.book,refresh)]]) {
            node.classList.add('quick-target');
            node.append(action(label, () => {}, 'edit', node === tags && !node.children.length ? 'Add tags' : ''));
            node.addEventListener('click', open);
        }
        const sourceEditor = globalThis.recipeSourceEditor;
        if (sourceEditor) {
            const source = one('.recipe-preview-source') || document.createElement('p');
            if (!source.isConnected) { source.className = 'recipe-preview-source'; description.before(source); }
            const editSource = () => dialog('Source URL',
                input('Source URL','url',sourceEditor.read('document_source_url'),'type="url"'), data => {
                    if (sourceEditor.invalidLink(data.url.trim())) return 'Enter a valid HTTP or HTTPS link.';
                    sourceEditor.applyLink('document_source_url',data.url.trim());
                    sourceEditor.render();
                    refresh();
                });
            source.append(action('Edit source URL',editSource,'edit',source.querySelector('a') ? '' : 'Add source URL'));
        }
        const metrics = one('.recipe-preview-metrics');
        const difficulty = document.createElement('div');
        const level = byId('recipeEditLevel');
        difficulty.innerHTML = recipeEditSvgIcon('chart') + `<span><span>Difficulty</span><strong>${esc(level.selectedOptions[0]?.text || 'Not set')}</strong></span>`;
        metrics.append(difficulty);
        [...metrics.children].forEach((node,index) => {
            const [key,label,id] = index === 4 ? ['difficulty','Difficulty','recipeEditLevel'] :
                index === 3 ? ['servings','Base servings','recipeEditServingsCount'] : ['time','Recipe times','recipeEditTotalTime'];
            const pencil = action('Edit ' + node.querySelector('span > span').textContent, () => {},'edit');
            node.append(pencil);
            node.classList.add('quick-target');
            node.onclick = event => {
                if (event.target.closest('#recipeSummaryEditor')) return;
                openRecipeSummaryEditor(pencil,key,label,id,canceled => {
                    if (!canceled && state.quick) refresh();
                });
            };
        });

        decorateRows('ingredient',one('.recipe-preview-ingredients'),':scope > ul > li');
        decorateRows('equipment',one('.recipe-preview-equipment'),':scope > ul > li');
        decorateRows('step',one('.recipe-preview-instructions'),':scope > ol > li');
        one('.recipe-preview-nutrition .recipe-preview-section-heading').append(action('Edit nutrition',() => editNutrition(refresh),'edit','Edit nutrition'));
        const notes = one('[data-preview-notes]');
        notes.querySelector('p').textContent = 'Recipe notes will be saved with your changes.';
        notes.querySelector('[data-preview-action="save-notes"]').hidden = true;
        const reflection = document.createElement('details');
        reflection.className = 'recipe-preview-notes quick-reflections';
        reflection.open = Boolean(state.quick.reflectionsOpen);
        reflection.ontoggle = () => { if (reflection.isConnected && state.quick) state.quick.reflectionsOpen = reflection.open; };
        reflection.innerHTML = '<summary>Reflection Notes</summary>' + rows('reflection').map(() => '<div><span class="recipe-task-text"></span></div>').join('');
        notes.after(reflection);
        decorateRows('reflection',reflection,':scope > div');
    }
    state.quick = {decorate, leave, editableIngredient};
    await refresh();
}
