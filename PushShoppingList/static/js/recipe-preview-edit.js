import {ingredientDialog} from './recipe-preview-ingredient.js';
import {editImage} from './recipe-preview-image.js';
import {equipmentDialog} from './recipe-preview-equipment.js';
import {choiceDialog} from './recipe-preview-choices.js';
import {action, setInput, dialog, fitDialog, input, area, select} from './recipe-preview-edit-controls.js';
import {setupNutritionEditing} from './recipe-preview-nutrition.js';
import {assignment, editAssignment} from './recipe-preview-cookbook.js';
import {captureReadingPosition, quickRowSources, revealRecipeChoice} from './recipe-preview-position.js';
import {createStepEditor} from './recipe-preview-step-editor.js';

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
    return result.filter(row => textField(row)?.value.trim());
};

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
    const sectionSelector = '[data-recipe-edit-menu-section-row]';
    const sections = new Set(recipeEditorMenuSectionButtons(null, sectionSelector));
    const sources = collectRecipeEditorCategorySources();
    const time = {...recipeEditTotalTimeCalculationStates.get(form)};
    const rating = currentRecipeRating();
    const restoreSources = globalThis.recipeSourceEditor?.checkpoint();
    const children = Object.values(lists).map(id => [byId(id), [...byId(id).children]]);
    const steps = rows('step').map(row => [row, row.recipeStepMetadata]);
    const equipment = rows('equipment').map(row => [row, row.recipeEquipmentMaster, row.recipeEquipmentLinkedText]);
    const order = recipeEditIngredientRows().map(row => [row, row.recipeIngredientColumnViewCanonicalOrder]);
    const inputs = [...form.querySelectorAll('input,select,textarea')].filter(el =>
        el.type !== 'file' && (el.closest('#recipeEditEquipment,#recipeEditInstructions,#recipeEditNutrition,#recipeEditReflectionNotes,#recipeEditCategoriesSection') ||
            ['recipeEditDisplayName','recipeEditDescription','recipeEditServings','recipeEditLevel','recipeEditTotalTime',
                'recipeEditPrepTime','recipeEditCookTime','recipeEditInactiveTime','recipeEditMenuPrice','recipeEditMenuPriceCurrency',
                'recipeEditCuisineTags','recipeEditDietaryPreferences','recipeEditCategoryMenuSection',
                'recipeEditSourceUrl','recipeEditSourcePdfPath','recipeEditGeneratedPdfPath'].includes(el.id)))
        .map(el => [el, el.value]);
    return {
        book, snapshot: recipeEditorCurrentSaveSnapshot(form),
        restore() {
            for (const [list, nodes] of children) list.replaceChildren(...nodes);
            for (const [row, metadata] of steps) row.recipeStepMetadata = metadata;
            for (const [row, master, text] of equipment) {
                row.recipeEquipmentMaster = master;
                row.recipeEquipmentLinkedText = text;
            }
            for (const [row, index] of order) row.recipeIngredientColumnViewCanonicalOrder = index;
            for (const [input, value] of inputs) input.value = value;
            setRecipeRating(rating);
            restoreSources?.();
            delete form.dataset.pendingCookbookId;
            // Done can register draft-only sections in both full editor menus.
            for (const row of recipeEditorMenuSectionButtons(null, sectionSelector)) {
                if (!sections.has(row)) row.remove();
            }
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
            updateRecipeDescriptionAiActionLabel();
            clearRecipeEditorValidation(form);
            syncRecipeEditCompactSummary();
            updateRecipeEditorDirtyState(form);
        },
    };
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

// Keep the picker in the modal's top layer, outside the scrolling fields'
// clipping area. Reserve room for the form's own Cancel and Done buttons.
function positionClassificationPicker({field, control, popover}) {
    const viewport = window.visualViewport;
    const viewportTop = (viewport?.offsetTop || 0) + 8;
    const body = field.closest('.quick-fields').getBoundingClientRect();
    const bottom = Math.min(viewportTop + (viewport?.height || window.innerHeight) - 16, body.bottom - 5);
    const rect = control.getBoundingClientRect();
    // Prefer keeping the title visible. On short screens the visual viewport
    // can shrink to less than the height of the search and action rows.
    const endAbove = Math.min(field.getBoundingClientRect().top - 6, bottom);
    const top = endAbove - body.top >= 240 ? Math.max(viewportTop, body.top + 4) : viewportTop;
    const startBelow = Math.max(rect.bottom + 6, top);
    const above = endAbove - top;
    const below = bottom - startBelow;
    const compact = Math.max(above, below) < 195;
    const flip = !compact && above > below;
    const height = compact ? bottom - top : Math.max(above, below);
    Object.assign(popover.style, {
        left: rect.left + 'px', width: rect.width + 'px', maxHeight: Math.max(0, height) + 'px',
        top: (compact ? top : flip ? endAbove : startBelow) + 'px',
        transform: flip ? 'translateY(-100%)' : '',
    });
}

function classifications(refresh) {
    const form = byId('recipeEditForm');
    const singles = {meal_type: 'Meal type', main_ingredient: 'Main ingredient', cooking_method: 'Cooking method', occasion: 'Occasion'};
    const multiple = {cuisine: 'Cuisine categories', dietary: 'Dietary preferences', custom: 'Custom tags'};
    const fields = Object.entries(singles).map(([name, label]) => {
        const control = form.elements[name];
        return select(label, name, control.value, [...control.options].map(o => [o.value, o.text]));
    }).join('');
    const kinds = Object.keys(multiple);
    const tags = kinds.map(kind =>
        `<div data-tags="${kind}" role="group" aria-label="${multiple[kind]}"><span>${multiple[kind]}</span></div>`).join('');
    const pending = Object.fromEntries(kinds.map(kind => [kind, recipeEditMultiselectValues(kind)]));
    const changed = kind => JSON.stringify(pending[kind]) !== JSON.stringify(recipeEditMultiselectValues(kind));
    dialog('Classification', `<div class="quick-grid">${fields}</div>${tags}`, data => {
        for (const key of Object.keys(singles)) setInput(form.elements[key], data[key]);
        for (const kind of kinds) {
            if (changed(kind)) setRecipeEditMultiselectValues(kind, pending[kind]);
        }
        refresh('Edit Recipe Classifications');
    }, editor => {
        const box = editor.closest('dialog');
        box.classList.add('quick-recipe-classification');
        fitDialog(box);
        const field = kind => editor.querySelector(`[data-tags="${kind}"]`);
        const picker = createRecipeMultiselectPicker({
            idPrefix: 'quickClassification',
            field,
            values: kind => pending[kind].slice(),
            setValues(kind, values) {
                pending[kind] = uniqueRecipeEditMultiselectValues(values, kind);
                picker.renderRecipeEditMultiselect(kind);
            },
            source: kind => changed(kind) ? CATEGORY_SOURCE_USER_SELECTED : recipeEditMultiselectSource(kind),
            singleControl: name => editor.elements[name],
            management: recipeEditMultiselectField,
            position: positionClassificationPicker,
        });
        for (const kind of kinds) picker.initializeRecipeEditMultiselectField(field(kind), kind);
        box.addEventListener('cuisine-options-changed', event => {
            pending.cuisine = recipeEditCanonicalCuisineAliasValues(pending.cuisine, event.detail);
            picker.renderRecipeEditMultiselect('cuisine');
        });
        box.addEventListener('close', () => {
            for (const kind of kinds) picker.closeRecipeEditMultiselect(kind);
        }, {once: true});
    });
}

// Existing upload/remove endpoints operate on the newly saved recipe.
async function saveImage({kind, mode, file, index, confirmed}) {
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
    if (mode === 'remove') return cover ? applyRecipeCoverRemoval(byId('recipeEditCoverRemove'), {confirmed,detachOnly:true})
        : removeRecipeDetailImage(recipeImagePanelRemoveButton(panel));
    return false;
}


// Edit a fresh canonical row, leaving the previous row (and its option nodes)
// intact for Cancel. Preserve persisted indexes and identity when replacing it.
function editableIngredient(row, item = collectRecipeIngredientRows()[rows('ingredient').indexOf(row)]) {
    const next = addRecipeIngredientRow(item, {persistedIndex: recipeIngredientModalPersistedIndex(row), deferChoiceInitialization: true});
    next.recipeIngredientColumnViewCanonicalOrder = row.recipeIngredientColumnViewCanonicalOrder;
    const images = integratedRecipePreview.quick?.images;
    if (images?.has(row)) {
        images.set(next,images.get(row));
        images.delete(row);
    }
    row.replaceWith(next);
    reindex('ingredient');
    return next;
}

function editChoices(original, refresh, newChoice, split) {
    const index = original ? rows('ingredient').indexOf(original) : -1;
    const item = split?.item || (original && collectRecipeIngredientRows()[index]);
    return choiceDialog(item, newChoice, async (label, groups, defaultId, mode, originalText) => {
        // The heading is a requirement, never a purchasable master ingredient.
        const value = split ? {
            id:item.id, row_id:item.row_id, recipe_ingredient_id:item.recipe_ingredient_id,
            section:item.section, optional:item.optional, inferred:item.inferred,
            ingredient:label, requirement_label:label, choice_label_mode:mode,
            source_text:item.source_text || originalText, original_text:originalText,
            preparation:item.preparation, notes:item.notes,
        } : {...item, requirement_label:label, choice_label_mode:mode};
        if (split) {
            updateStepReferences('ingredient', recipeIngredientDirectField(original,'ingredient').value, label, original);
        }
        const row = original ? editableIngredient(original, value)
            : addRecipeIngredientRow({ingredient:label, requirement_label:label, choice_label_mode:mode, source_text:label},
                {deferChoiceInitialization:true});
        if (split) integratedRecipePreview.quick.images.delete(row);
        writeRecipeChoiceGroups(row, groups, defaultId);
        if (split || !original || newChoice) {
            const selected = groups.find(group => group.id === defaultId);
            const name = selected.values[0].alternative_label || selected.values.map(item => item.ingredient).join(' + ');
            const displayName = name.charAt(0).toUpperCase() + name.slice(1);
            const kind = recipeChoiceKind(groups) === 'bundle' ? 'bundles' : 'choices';
            await refresh(split ? 'Split into ingredient choices' : 'Add ingredient choices', {
                optionId: defaultId,
                message: `Created ${groups.length} ingredient ${kind}. ${displayName} selected as default.` +
                    (split ? ' Select Save Changes to keep them.' : ''),
            });
            return;
        }
        await refresh();
        if (document.activeElement === document.body) {
            const page = byId('recipePreviewPage');
            const target = page.querySelector(`[data-quick-index="${index}"] .quick-bundle-link:not(details:not([open]) *),
                [data-quick-kind="ingredient"][data-quick-index="${index}"] > .quick-row-tools button:not(.food-choice-warning)`);
            target?.focus({preventScroll:true});
        }
    }, split, integratedRecipePreview.url, {
        cuisine:integratedRecipePreview.model.cuisine, cooking_method:integratedRecipePreview.model.cooking_method
    });
}

function updateStepReferences(kind, previous, next, sourceRow) {
    if (!previous || previous === next || !['equipment','ingredient'].includes(kind)) return;
    // The saved references are names. A second row may still use this name.
    if (rows(kind).some(row => row !== sourceRow && (kind === 'equipment'
        ? textField(row).value : recipeIngredientDirectField(row,'ingredient')?.value) === previous)) return;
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
    const images = integratedRecipePreview.quick.images;
    const imageDraft = {pending:row ? images.get(row) : null};
    const item = row ? collectRecipeIngredientRows()[rows('ingredient').indexOf(row)] : {};
    const original = {...item};
    const review = integratedRecipePreview.quick.foodReview.context(row);
    if (review) review.split = (item, choice, extra) => editChoices(row, refresh, null, {item, choice, extra});
    if (row?.dataset.imageSource) item.ingredient_image_source = row.dataset.imageSource;
    return ingredientDialog(row ? 'Edit ingredient' : 'Add ingredient', item, data => {
        if (data.keepOriginal && row) {
            const first = newRecipeChoiceOption(original);
            const alternative = newRecipeChoiceOption(item);
            writeRecipeChoiceGroups(editableIngredient(row, original), [first, alternative], first.id);
            refresh('Add ingredient alternative');
            return;
        }
        if (row) updateStepReferences('ingredient', recipeIngredientDirectField(row,'ingredient').value, item.ingredient,row);
        const result = row ? editableIngredient(row,item) : addRecipeIngredientRow(item);
        if (imageDraft.change) images.set(result,imageDraft.change);
        else images.delete(result);
        if (data.choices) editChoices(result, refresh, item);
        else refresh();
    }, {imageDraft, review});
}

function moveActions(name, index, count, move) {
    return [-1,1].map(delta => {
        const button = action('Move ' + name + (delta < 0 ? ' up' : ' down'), () => move(delta), 'arrow-down');
        if (delta < 0) button.classList.add('quick-up');
        button.disabled = index + delta < 0 || index + delta >= count;
        return button;
    });
}

function bundleTools(items, index, kind, isBundle, edit, update, defaultId) {
    const name = isBundle ? kind : kind + ' ingredient';
    const strip = document.createElement('div');
    strip.className = 'quick-row-tools';
    const remove = action('Delete ' + name, () => {
        const message = isBundle && items[index].id === defaultId
            ? `Delete this default ${kind}? The first remaining ${kind} will become the default.`
            : `Delete this ${name}?`;
        if (!window.confirm(message)) return;
        items.splice(index, 1);
        update(Math.min(index, items.length - 1));
    }, 'trash');
    remove.disabled = items.length <= (isBundle ? 2 : 1);
    if (remove.disabled) remove.title = isBundle ? `Keep at least two ${kind}s` : 'Keep at least one ingredient in the ' + kind;
    strip.append(action(isBundle ? 'Rename ' + kind : 'Edit ' + name, edit, 'edit'),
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

function bundleComponentEditor(group, kind, prefix, orders, update, addOption) {
    const values = group.values;
    const label = values.find(value => value.alternative_label)?.alternative_label || '';
    const order = orders.get(prefix) || {size:values.length, next:values.length, positions:values.map((_, i) => i)};
    const positions = new Map(values.map((value, i) => [value, order.positions[i]]));
    const updateItems = component => {
        order.positions = values.map(value => positions.get(value) ?? order.next++);
        orders.set(prefix, order);
        update(component);
    };
    const edit = (component, node) => {
        const adding = component === values.length;
        // An omitted optional flag defaults to true in the substitution editor.
        // Preserve the unchecked default shown for a new bundle ingredient.
        const item = canonicalRecipeIngredientAmountForSave(adding ? {optional:false} : {...values[component]});
        ingredientDialog(adding ? 'Add ingredient to ' + kind : `Edit ${kind} ingredient`, item, data => {
            if (data.keepOriginal && !adding) {
                // Replace just this component in a new option. Keep the other
                // components, the existing option and the default unchanged.
                const id = nextRecipeIngredientAlternativeId();
                const copies = values.map((value, i) => ({...(i === component ? item : value),
                    alternative_label:'', option_type:'recipe_choice'}));
                addOption({id, values:copies});
                return;
            }
            item.alternative_label = label;
            values[component] = item;
            if (adding) updateItems(component);
            else update(component);
        }, {component:true, review:integratedRecipePreview.quick.foodReview.context(node)});
    };
    function bind(node, component) {
        if (!values[component]) return;
        node.dataset.quickKind = 'component';
        node.dataset.quickComponent = component;
        const check = node.querySelector('.recipe-task-check');
        if (check) check.dataset.taskKey = prefix + order.positions[component];
        const copy = node.querySelector('.recipe-task-text, .recipe-preview-option-text');
        copy.title = `Edit ${kind} ingredient`;
        copy.onclick = () => edit(component, node);
        node.append(bundleTools(values, component, kind, false, () => edit(component, node), updateItems));
    }
    return {bind, label, add: () => edit(values.length)};
}

function decorateBundles(line, row, refresh, url, orders) {
    // Group values are detached copies of the original form fields. Only a
    // confirmed action replaces the row, keeping the pre-edit draft intact.
    const groups = recipeChoiceGroups(row);
    const options = line.querySelector('.recipe-preview-choice-options');
    const defaultId = recipeChoiceDefault(row, groups) || options.querySelector(':checked')?.value;
    const page = line.closest('#recipePreviewPage');
    const kind = recipeChoiceKind(groups);
    const noun = kind === 'bundle' ? 'Bundle' : 'Option';
    const nameInput = (index, label = '') => input(noun + ' name', 'bundle', label, `placeholder="${noun} ${index + 1}"`);
    async function update(index, component) {
        if (!row.isConnected) return;
        writeRecipeChoiceGroups(editableIngredient(row), groups, defaultId);
        await refresh();
        const current = page.querySelector(`[data-quick-kind="ingredient"][data-quick-index="${line.dataset.quickIndex}"]`);
        const option = current?.querySelectorAll('.recipe-preview-choice-option')[index];
        const list = option?.querySelector('ul') || (option?.dataset.selected === 'true'
            ? current.querySelector(':scope > ul') : null);
        const target = component == null ? option : list?.children[component];
        target?.querySelector('.quick-row-tools button:not(.food-choice-warning)')?.focus({preventScroll:true});
    }

    options.querySelectorAll('.recipe-preview-choice-option').forEach((option, position) => {
        const heading = option.querySelector('.recipe-preview-option-heading');
        const radio = heading.querySelector('input');
        const id = radio.value;
        const group = groups.find(group => group.id === id) || groups[position];
        if (!group) return;
        const index = groups.indexOf(group);
        const values = group.values;
        const prefix = recipePreviewIngredientTaskKey(url, radio.dataset.previewRequirement, id, '');
        const {bind, label, add} = bundleComponentEditor(group, kind, prefix, orders,
            component => update(index, component), option => {
                groups.push(option);
                update(groups.length - 1);
            });
        const rename = () => dialog('Rename ' + kind, nameInput(index, label), data => {
            values.forEach(value => value.alternative_label = data.bundle.trim());
            update(index);
        });
        // Buttons stay outside the radio label so they never select a bundle.
        const header = document.createElement('div');
        header.className = 'quick-bundle-heading';
        heading.before(header);
        header.append(heading, bundleTools(groups, index, kind, true, rename, update, defaultId));

        option.querySelectorAll('li').forEach(bind);
        option.append(action('Add ingredient to ' + kind, add, 'plus', 'Add to this ' + kind));
    });

    options.after(action('Add ' + kind, () => {
        const item = {optional:false};
        ingredientDialog('Add ' + kind, item, data => {
            item.alternative_label = data.bundle.trim();
            groups.push({id:nextRecipeIngredientAlternativeId(), values:[item]});
            update(groups.length - 1);
        }, {component:true, bundleName:nameInput(groups.length)});
    }, 'plus', 'Add ' + noun));
}

export {rows as editorRows};

export function addStepItem(kind,name,apply,staged) {
    if (kind === 'ingredient') {
        const item = staged ? {...staged} : {ingredient:name};
        return ingredientDialog(staged ? 'Edit ingredient' : 'Add ingredient',item,() => apply(item),{component:true});
    }
    return equipmentDialog({name,staged}, apply);
}

function addReflection(refresh) {
    return dialog('Add reflection note', area('Reflection note', 'value'), data => {
        const value = data.value.trim();
        if (!value) return 'Enter a reflection note.';
        addRecipeReflectionNoteRow({text:value});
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


export async function startQuickEdit(state, initialChange = null, historyLabel) {
    const {page} = state;
    const form = byId('recipeEditForm');
    ensureRecipeEditorRows(form);
    if (form.dataset.saving === 'true' || globalThis.recipeSourceEditor?.beforeSave() === false) {
        recipePreviewStatus('Finish your current edit or save before starting Quick Edit.', true);
        return;
    }
    const baseline = checkpoint(form);
    const bundleChecks = new Map();
    const earlierEdits = recipeEditorHasUnsavedChanges(form);
    const images = new Map();
    const previousSelection = state.selections;
    const trigger = page.querySelector('[data-preview-action="edit"]');
    const status = byId('recipePreviewStatus');
    const banner = document.createElement('div');
    banner.className = 'quick-banner';
    const controller = new AbortController();
    const {signal} = controller;
    let saving = false;
    const activeDialog = () => document.querySelector('dialog.preview-edit-dialog[open]');
    function actionLabel(text) {
        const label = document.createElement('span');
        label.className = 'recipe-preview-action-label';
        label.textContent = text;
        return label;
    }
    const cancel = action('Cancel', () => { if (!saving) finish(false); }, 'x', actionLabel('Cancel'));
    const saveLabel = actionLabel('Save Changes');
    const save = action('Save Changes', commit, 'check', saveLabel);
    save.classList.add('is-primary');

    // Switch the toolbar, banner and row styles in the same paint as the card.
    // Removing the editing styles from the old card first can reflow every row.
    function beginQuickRender() {
        const restore = state.model ? captureReadingPosition(page) : () => {};
        if (state.quick && !cancel.isConnected) {
            trigger.hidden = true;
            trigger.after(cancel,save);
            status.before(banner);
            page.classList.add('is-quick-editing');
        } else if (!state.quick) {
            delete state.beginQuickRender;
            page.classList.remove('is-quick-editing');
            for (const node of [save,cancel,banner]) node.remove();
            trigger.hidden = false;
            page.inert = false;
        }
        return restore;
    }

    function report(message, error = false) {
        const restore = captureReadingPosition(page);
        recipePreviewStatus(message, error);
        restore();
        const top = page.closest('#appContent').getBoundingClientRect().top;
        if (error && status.getBoundingClientRect().bottom <= top + (page.querySelector('.reading-nav')?.offsetHeight || 0)) {
            showRecipeQuantityUpdatedMessage('', '', '', message);
        }
    }

    function sync(label, createdChoice) {
        // A newly authored instruction can no longer use a preview signed for the previous text.
        for (const [row, change] of images) {
            if (change.instruction && change.instruction !== textField(row).value.trim()) {
                images.delete(row);
                report('The instruction changed. Generate a new step image if needed.');
            }
        }
        state.draft = recipePreviewDraft();
        state.selections = undefined;
        page.querySelector('[data-preview-breadcrumb]').textContent = state.draft.display_name || 'Recipe';
        updateRecipeEditorDirtyState(form);
        if (state.quick) globalThis.recipeEditHistory?.record(typeof label === 'string' ? label : undefined, undefined, createdChoice);
    }
    let pendingChoice;
    function refresh(label, createdChoice) {
        if (state.quick && !saving) {
            if (createdChoice) pendingChoice = createdChoice;
            sync(label, createdChoice);
            return refreshIntegratedRecipePreview();
        }
    }
    function setBaseServings(input) {
        if (saving) return;
        const count = byId('recipeEditServingsCount');
        const value = input.valueAsNumber;
        if (!Number.isFinite(value) || value < 1) {
            input.value = count.value;
            report('Enter at least one serving.', true);
            return;
        }
        input.value = String(Number(value.toFixed(2)));
        if (input.value === count.value) return;
        // Use the editor's original yield and preserve any surrounding text.
        count.value = input.value;
        updateRecipeEditServingsFromStepper(count);
        return refresh('Edit Servings');
    }
    // The server assigns the requirement ID for new and legacy rows. Resolve it
    // from the newly authored option ID only once, on the winning preview request.
    function prepareChoiceReveal() {
        const created = pendingChoice;
        pendingChoice = null;
        const groups = state.model.ingredient_groups;
        if (!created) {
            if (state.quick.detailedForChoice && !groups.some(group =>
                group.is_choice && group.requirement_id === state.quick.detailedForChoice)) {
                delete state.quick.detailedForChoice;
            }
            return;
        }
        const group = groups.find(group => group.is_choice && group.options.some(option => option.id === created.optionId));
        if (!group) return;
        const id = group.requirement_id;
        (state.expandedChoices ??= new Set()).add(id);
        if (state.options.combine_ingredients && !state.quick.detailedForChoice) state.quick.detailedForChoice = id;
        return () => {
            globalThis.recipeEditHistory?.confirmChoice(created);
            revealRecipeChoice(page, id);
        };
    }
    const nutrition = setupNutritionEditing(state, {sync, refresh, cancel, save, signal});
    function appendEquipment(item) {
        const row = addRecipeEquipmentRow(item);
        if (item.imageChange) images.set(row,item.imageChange);
    }
    const steps = createStepEditor({rows,reindex,refresh,sync,addItem:addStepItem,appendEquipment,images,page,signal,cancel});
    function dirty() {
        return Boolean(images.size || form.dataset.pendingCookbookId || baseline.snapshot !== recipeEditorCurrentSaveSnapshot(form)
            || page.querySelector('.quick-inline, .quick-nutrient-editor, .step-inline-editor') || activeDialog());
    }
    function exit(saved, replacing = false) {
        controller.abort();
        document.querySelectorAll('dialog.preview-edit-dialog[open]').forEach(box => box.close());
        byId('recipeSummaryEditor')?.querySelector('[data-summary-cancel]')?.click();
        delete state.quick;
        finishBundleChecks(bundleChecks, saved);
        if (!saved && !replacing) baseline.restore();
        if (!replacing) sync();
        globalThis.recipeEditHistory?.end(saved);
        if (!saved) state.selections = previousSelection;
    }
    async function finish(saved, message = '') {
        page.inert = true;
        exit(saved);
        await refreshIntegratedRecipePreview({
            statusMessage: message || (saved ? 'Recipe saved successfully.' : 'Quick edits canceled.'),
        });
        if (integratedRecipePreview === state && !state.quick) trigger.focus({preventScroll:true});
    }
    function leave({replacing = false} = {}) {
        if (saving) return false;
        if (dirty()) {
            globalThis.recipeEditGuard.confirmLeave(() => {
                exit(false);
                closeIntegratedRecipePreview();
            }, () => closeIntegratedRecipePreview());
            return false;
        }
        exit(false, replacing);
        return true;
    }
    window.addEventListener('beforeunload', event => {
        if (!globalThis.recipeEditGuard?.leaving && (saving || dirty())) { event.preventDefault(); event.returnValue = ''; }
    }, {signal});
    window.addEventListener('beforeprint', () => page.querySelector('.quick-inline')?.blur(), {signal});

    async function commit(explicit = false) {
        if (saving) return;
        const pending = [...images].map(([row,change]) => ({...change, index:row ? rows(change.kind).indexOf(row) : 0}))
            .filter(change => change.index >= 0);
        saving = true;
        page.inert = true;
        saveLabel.textContent = 'Saving…';
        let saved = false;
        let submitting = false;
        let message = '';
        try {
            // Resolve accepted images by row at commit time. The server writes
            // them in the same save as their recipe, never on a second AI call.
            const generated = pending.filter(change => change.candidate)
                .map(({index,candidate}) => ({index,...candidate}));
            const result = await saveRecipeEditor(undefined,generated, {state, explicit:explicit === true});
            if (!result) {
                const summary = byId('recipeEditValidationSummary');
                const errors = summary.hidden ? '' : [...summary.querySelectorAll('li')].map(el => el.textContent).join(' ');
                report(errors || byId('recipeEditStatus').textContent || 'Changes were not saved.', true);
                return;
            }
            saved = true;
            state.url = result.sourceUrl;
            queuePreviewMembership(state);
            message = byId('recipeSaveProgressSummary')?.textContent || 'Recipe saved successfully.';
            if (form.dataset.pendingCookbookId) {
                // A follow-up move failed after the recipe itself was saved.
                delete form.dataset.pendingCookbookId;
                setRecipeEditorCookbook(baseline.book, state.url);
            }
            hideRecipeSaveProgressOverlay();
            for (const change of pending) {
                if (change.candidate) continue;
                report('Updating images…');
                const ok = await saveImage(change);
                if (!ok) {
                    message += ` The ${change.kind} image was not updated.`;
                    if (change.kind === 'cover' && state.options.show_image && result.publishPdf)
                        result.pdfError = 'Check the recipe image before publishing.';
                }
            }
            if (result.pdfError) {
                state.pdfFailed = true;
                message += ' ' + result.pdfError + ' Open PDF actions to retry.';
            } else if (result.publishPdf) {
                // Release the edit transaction immediately. Even slow queue submission
                // must not hold the draft's leave guard or block another recipe.
                submitting = true;
                void publishRecipePreviewSettings(state).catch(error => {
                    if (integratedRecipePreview !== state) return;
                    state.pdfFailed = true;
                    recipePreviewStatus('Recipe saved. ' + error.message + ' Open PDF actions to retry.', true);
                }).finally(() => {
                    state.pdfUpdating = false;
                    syncPdfSettingsButton(state);
                });
            }
        } catch (error) {
            if (saved) message = 'Recipe saved. Image update failed. ' + error.message;
            else report(error.message || 'Unable to save. Your edits are still available.',true);
        } finally {
            page.inert = false;
            saving = false;
            if (!submitting) state.pdfUpdating = false;
            syncPdfSettingsButton(state);
            if (saved) await finish(true, message);
            else {
                hideRecipeSaveProgressOverlay();
                globalThis.recipeEditHistory?.update();
                saveLabel.textContent = 'Save Changes';
                save.focus({preventScroll:true});
            }
        }
        return saved;
    }

    function openEquipment(row, expanded = false) {
        const name = row ? textField(row).value : '';
        equipmentDialog({row,name,expanded,pending:row ? images.get(row) : null}, item => {
            if (row) {
                row.recipeEquipmentMaster = item.equipment_master;
                row.recipeEquipmentLinkedText = item.equipment_master ? item.equipment : '';
                setInput(textField(row),item.equipment);
                updateStepReferences('equipment',name,item.equipment,row);
                if (item.imageChange) images.set(row,item.imageChange);
                else images.delete(row);
            } else appendEquipment(item);
            refresh();
        });
    }

    function editRow(kind,row) {
        if (kind === 'ingredient') editIngredient(row,refresh);
        else if (kind === 'step') steps.open(row);
        else if (kind === 'equipment') openEquipment(row);
        else addReflection(refresh);
    }

    function tools(kind,row,index,count) {
        const strip = document.createElement('div');
        strip.className = 'quick-row-tools';
        const name = kind === 'reflection' ? 'reflection note' : kind;
        if (kind === 'ingredient' || kind === 'step') {
            const edit = action('Edit ' + name, () => editRow(kind,row), kind === 'step' ? 'settings' : 'edit');
            if (kind === 'ingredient' && images.get(row)?.candidate) {
                edit.classList.add('has-change');
                edit.title = 'Edit ingredient and selected image';
            }
            strip.append(edit);
        }
        if (kind === 'equipment' || kind === 'step') {
            const image = action('Edit ' + name + ' image', () => {
                if (kind === 'equipment') openEquipment(row,true);
                else editImage(images,row,kind,refresh);
            }, 'image');
            image.classList.toggle('has-change',images.has(row));
            const candidate = images.get(row)?.candidate;
            if (candidate) {
                const thumbnail = new Image();
                const caption = () => kind === 'step' ? recipeInstructionImageTitle(row) : row.querySelector('[data-field=text]').value;
                const view = action('View selected ' + kind + ' image', () => openRecipeImageLightbox(thumbnail, {
                    trigger:view, title:caption(), context:'AI-generated preview',
                }));
                view.title = 'View full-size image';
                view.classList.add('quick-candidate-view');
                view.hidden = true;
                thumbnail.onload = () => { view.hidden = false; };
                thumbnail.alt = caption();
                thumbnail.src = candidate.image;
                view.replaceChildren(thumbnail);
                strip.append(view);
                image.title = 'Edit selected ' + kind + ' image';
            }
            strip.append(image);
        }
        strip.append(...moveActions(name, index, count, async delta => {
            reorder(kind,row,delta);
            await refresh();
            page.querySelector(`[data-quick-kind="${kind}"][data-quick-index="${index+delta}"] > .quick-row-tools button:not(.food-choice-warning)`)?.focus({preventScroll:true});
        }));
        strip.append(action('Delete ' + name, () => {
            if (!window.confirm(`Delete this ${name} from the recipe?`)) return;
            images.delete(row);
            if (kind === 'ingredient') updateStepReferences(kind, recipeIngredientDirectField(row,'ingredient')?.value, '',row);
            if (kind === 'equipment') updateStepReferences(kind, textField(row).value, '',row);
            row.remove();
            reindex(kind);
            refresh();
        }, 'trash'));
        return strip;
    }

    const foodReview = state.foodReview;
    function decorateIngredients(section) {
        const list = rows('ingredient');
        const {ingredients, ingredient_groups: groups} = state.model;
        const indexById = new Map(groups.map((group, i) => [group.requirement_id, i]));
        const editors = new Map();
        const combined = recipePreviewCombined(state) && Boolean(state.model.combined_ingredients);

        // The flat projection can have several items per requirement. Resolve each
        // contributor through its requirement and selected option, never its visual position.
        const selector = combined ? '[data-preview-source-index]' : ':scope > ul > li';
        section.querySelectorAll(selector).forEach((line, position) => {
            const source = combined && ingredients[line.dataset.previewSourceIndex];
            const i = combined ? indexById.get(source.requirement_id) : position;
            const row = list[i];
            if (!row) return;
            line.dataset.quickIndex = i;
            if (source && groups[i].is_choice) {
                if (!editors.has(i)) editors.set(i, selectedBundleEditor(row, groups[i], i));
                const editor = editors.get(i);
                if (!editor) return;
                editor.bind(line, source.component_index);
                const origin = line.querySelector('.recipe-total-source');
                const name = origin?.textContent || source.ingredient;
                // Only an expanded total needs the source name beside its contribution.
                const caption = origin && line.closest('[data-preview-total]') ? name : 'Edit choices';
                const link = action('Edit choices for ' + name, event => {
                    event.stopPropagation();
                    editChoices(row, refresh);
                }, 'edit', caption);
                link.classList.add('quick-bundle-link');
                line.querySelector('.recipe-task-text').append(link);
                return;
            }
            line.dataset.quickKind = 'ingredient';
            quickRowSources.set(line, row);
            if (line.matches('.recipe-preview-choice-group')) decorateBundles(line,row,refresh,state.url,bundleChecks);
            const copy = line.querySelector(':scope > .recipe-task-text');
            if (copy) {
                copy.onclick = e => {e.stopPropagation(); editIngredient(row,refresh);};
                copy.title = 'Edit ingredient';
            }
            line.append(tools('ingredient',row,i,list.length));
        });

        foodReview.decorate(section, list);
        // Totals only disclose their sources. Moving or deleting a total would
        // ambiguously affect several independently authored ingredients.
        for (const total of section.querySelectorAll('.recipe-preview-total')) {
            const summary = total.querySelector('summary');
            const hint = document.createElement('span');
            hint.className = 'quick-source-hint';
            hint.textContent = 'Edit sources';
            summary.querySelector('.recipe-preview-choice-chevron').before(hint);
        }
    }

    function selectedBundleEditor(row, group, index) {
        const groups = recipeChoiceGroups(row);
        const id = group.selected_option_id;
        const selected = groups.find(option => option.id === id)
            || groups[group.options.findIndex(option => option.id === id)];
        if (!selected) return;
        const prefix = recipePreviewIngredientTaskKey(state.url, group.requirement_id, id, '');
        return bundleComponentEditor(selected, recipeChoiceKind(groups), prefix, bundleChecks, async component => {
            if (!row.isConnected) return;
            const defaultId = recipeChoiceDefault(row, groups) || selected.id;
            writeRecipeChoiceGroups(editableIngredient(row), groups, defaultId);
            await refresh();
            const target = page.querySelector(`[data-quick-index="${index}"][data-quick-component="${component}"]`);
            target?.querySelector('.quick-row-tools button:not(.food-choice-warning)')?.focus({preventScroll:true});
        }, option => {
            groups.push(option);
            writeRecipeChoiceGroups(editableIngredient(row), groups, recipeChoiceDefault(row, groups) || selected.id);
            refresh('Add ingredient alternative');
        });
    }

    function decorateRows(kind, section, selector) {
        const list = rows(kind);
        section.querySelectorAll(selector).forEach((line,i) => {
            const row = list[i];
            if (!row) return;
            line.dataset.quickKind = kind;
            line.dataset.quickIndex = i;
            quickRowSources.set(line, row);
            const copy = line.querySelector(':scope > .recipe-task-text');
            if (kind === 'step') {
                const body = line.querySelector('div');
                const content = document.createElement('span');
                body.childNodes.forEach(node => { if (node.nodeType === Node.TEXT_NODE) node.replaceWith(content); });
                if (!content.isConnected) body.prepend(content);
                inlineText(content,textField(row),'Instruction ' + (i+1),() => {
                    if (Array.isArray(row.recipeStepMetadata.equipment_used)) {
                        row.recipeStepMetadata = {...row.recipeStepMetadata,equipment_used_manual:true};
                    }
                    updateRecipeInstructionReadSummary(row);
                    if (images.get(row)?.candidate) refresh();
                    else sync();
                },true);
                steps.decorate(body,row);
            } else if (kind === 'equipment') {
                const display = document.createElement('span');
                display.textContent = textField(row).value;
                const pencil = action('Edit Equipment', () => openEquipment(row), 'edit');
                pencil.classList.add('quick-pencil');
                copy.classList.add('quick-text');
                copy.replaceChildren(display,pencil);
                copy.onclick = event => event.stopPropagation();
                display.onclick = () => {
                    pencil.focus({preventScroll:true});
                    openEquipment(row);
                };
            } else inlineText(copy,textField(row),'Reflection note',() => sync(),true);
            line.append(tools(kind,row,i,list.length));
        });
        const label = kind === 'reflection' ? 'reflection note' : kind;
        section.append(action('Add ' + label, () => editRow(kind,null),'plus','Add ' + label));
    }

    function addIngredientActions(section) {
        const add = action('Add ingredient', () => editIngredient(null,refresh),'plus','Add ingredient');
        const actions = document.createElement('div');
        actions.className = 'quick-ingredient-actions';
        const choice = action('Add choice group', () => editChoices(null, refresh), 'plus', 'Add choice group');
        choice.dataset.addChoice = '';
        actions.append(add, choice);
        section.append(actions);
    }

    let coverObjectUrl;
    function releaseCover() {
        if (coverObjectUrl) URL.revokeObjectURL(coverObjectUrl);
        coverObjectUrl = null;
    }
    signal.addEventListener('abort', releaseCover, {once:true});
    function decorate() {
        const card = page.querySelector('.recipe-preview-card');
        const one = selector => card.querySelector(selector);
        banner.textContent = (state.options.scale === 1 ? 'Editing original quantities.'
            : 'Viewing ' + Number(state.options.scale.toPrecision(5)) + '× · Ingredient edits use original quantities.')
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
        inlineText(description,byId('recipeEditDescription'),'Description',() => sync(),true);
        const cover = one('[data-preview-image]');
        releaseCover();
        const pending = images.get(null);
        if (pending?.file || pending?.candidate) {
            const photo = new Image();
            photo.alt = state.draft.display_name || 'Recipe';
            if (pending.file) coverObjectUrl = URL.createObjectURL(pending.file);
            photo.src = coverObjectUrl || pending.candidate.image;
            cover.querySelector('img, .recipe-preview-no-image')?.replaceWith(photo);
        } else if (pending?.mode === 'remove') {
            const placeholder = document.createElement('span');
            placeholder.className = 'recipe-preview-no-image';
            placeholder.textContent = 'Image removed';
            cover.querySelector('img')?.replaceWith(placeholder);
        }
        if (pending) state.reading.sync();
        const tags = one('.recipe-preview-tags');
        const assignmentLine = one('.recipe-preview-assignment');
        for (const [node,label,open] of [[tags,'Edit classification and tags',() => classifications(refresh)],
            [assignmentLine,'Edit cookbook assignment',() => editAssignment(baseline.book,() => refresh('Edit Cookbook Assignment'))]]) {
            node.classList.add('quick-target');
            node.append(action(label, () => {}, 'edit', node === tags && !node.children.length ? 'Add tags' : ''));
            node.addEventListener('click', open);
        }
        const sourceEditor = globalThis.recipeSourceEditor;
        const source = one('.recipe-preview-source');
        const sources = globalThis.recipePreviewSources;
        if (source?.querySelector('.preview-source-restaurant') && sources?.restaurantId(state)) {
            const pencil = action('Edit restaurant source', () => sources.openRestaurant(state,pencil), 'edit');
            pencil.classList.add('preview-restaurant-edit');
            pencil.setAttribute('aria-haspopup','dialog');
            pencil.dataset.screenOnly = '';
            source.append(pencil);
        } else if (sourceEditor && source?.querySelector('.preview-source-web a')) {
            const editSource = () => dialog('Source URL',
                input('Source URL','url',sourceEditor.read('document_source_url'),'type="url"'), data => {
                    if (sourceEditor.invalidLink(data.url.trim())) return 'Enter a valid HTTP or HTTPS link.';
                    sourceEditor.applyLink('document_source_url',data.url.trim());
                    sourceEditor.render();
                    refresh();
                });
            const edit = action('Edit source URL',editSource,'edit');
            edit.classList.add('preview-source-edit');
            source.append(edit);
        }
        const metrics = one('.recipe-preview-metrics');
        const difficulty = document.createElement('div');
        difficulty.dataset.previewMetric = 'level';
        const level = byId('recipeEditLevel');
        difficulty.innerHTML = recipeEditSvgIcon('chart') + `<span><span>Difficulty</span><strong>${esc(level.selectedOptions[0]?.text || 'Not set')}</strong></span>`;
        metrics.append(difficulty);
        [...metrics.children].forEach(node => {
            // Keep the static yield for print. The panel edits it on screen.
            if (node.dataset.previewMetric === 'servings') return;
            const [key,label,id] = node.dataset.previewMetric === 'level' ? ['difficulty','Difficulty','recipeEditLevel'] :
                ['time','Recipe times','recipeEditTotalTime'];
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

        decorateIngredients(one('.recipe-preview-ingredients'));
        addIngredientActions(one('.recipe-preview-ingredients'));
        decorateRows('equipment',one('.recipe-preview-equipment'),':scope > ul > li');
        decorateRows('step',one('.recipe-preview-instructions'),':scope > ol > li');
        nutrition.decorate(one('.recipe-preview-nutrition'));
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
    state.quick = {commit, dirty, setBaseServings, foodReview, prepareChoiceReveal, decorate, decorateIngredients, decorateNutritionValues: nutrition.decorateValues, leave, editableIngredient, refresh, images,
        editCover: mode => editImage(images,null,'cover',refresh,mode),
        hasPendingImage: kind => [...images.values()].some(change => change.kind === kind)};
    globalThis.recipeEditHistory?.begin({
        refresh,
        updateRestaurant: rebase => { baseline.snapshot = rebase(baseline.snapshot); },
        captureImages: () => [...images].map(([row,change]) => [row ? rows(change.kind).indexOf(row) : 0,change])
            .filter(([index]) => index >= 0),
        restoreImages(pending) {
            images.clear();
            for (const [index,change] of pending) {
                const row = change.kind === 'cover' ? null : rows(change.kind)[index];
                if (row !== undefined) images.set(row,change);
            }
        },
    }, baseline.snapshot);
    if (initialChange) {
        try {
            if (initialChange() === false) return exit(false);
        } catch (error) {
            exit(false);
            throw error;
        }
    }
    state.beginQuickRender = beginQuickRender;
    if (!state.model && !initialChange) {
        // The just-opened editor already supplied this draft and baseline.
        // No fields have changed since opening the page.
        await refreshIntegratedRecipePreview();
    } else await refresh(historyLabel);
}
