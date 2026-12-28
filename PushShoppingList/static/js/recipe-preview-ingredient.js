import {action, dialog, input, select} from './recipe-preview-edit-controls.js';
import {mountFoodReview} from './recipe-preview-review.js';
import {bindUnitPicker} from './recipe-preview-unit.js';
import {createPreviewPicker} from './recipe-preview-picker.js';
import {bindGeneration, ingredientPhoto} from './recipe-preview-image.js';

export function masterId(item) {
    const id = String(item.ingredient_id || item.master_ingredient_id || '');
    return /^[1-9]\d*$/.test(id) ? id : '';
}

// Keep recipe quantities, preparation, notes and option identity independent
// of a master match. In particular a recipe row's own id is never a master id.
function rename(item, name) {
    if (item.ingredient === name) return;
    // Keep the imported wording as provenance, separate from the new match.
    if (item.original_text && !item.source_text) item.source_text = item.original_text;
    for (const key of [...Object.keys(recipeIngredientComposition(item)), ...Object.keys(recipeIngredientMatchSnapshot(item)), 'ingredient_id', 'original_text',
        'master_ingredient_id', 'canonical_ingredient', 'form', 'purchase_group', 'ingredient_image_url',
        'ingredient_image_generated_at', 'ingredient_image_prompt', 'ingredient_image_source', 'food_review', 'confidence']) {
        delete item[key];
    }
    Object.assign(item, {ingredient:name, parsed_name:name, normalized_name:name,
        master_normalized_name:name, purchasable_item:name, store_section_save_to_master:'false'});
}

function readFields(form, draft) {
    const fields = form.elements;
    const item = {...draft};
    rename(item, fields.ingredient.value.trim());
    const buyAs = fields.purchasable_item.value.trim();
    if (buyAs !== (item.purchasable_item || item.buy_as || '')) {
        item.purchase_group = '';
        if ('buy_as' in item) item.buy_as = buyAs;
        item.purchasable_item = buyAs;
    }
    item.size = fields.size.value.trim();
    const section = fields.section.resolve()?.value;
    if (section && section !== recipeIngredientTypeValue(item)) {
        item.section = section;
        for (const key of ['ingredient_type','ingredientType','type']) if (key in item) item[key] = section;
        item.optional = section === 'optional';
    }
    const store = fields.store_section.resolve()?.value;
    if (store !== undefined && recipeIngredientStoreSectionKey(store) !== recipeIngredientStoreSectionKey(item.store_section)) {
        Object.assign(item, {store_section:store, store_section_custom:recipeIngredientBuiltInStoreSectionValue(store) ? 'false' : 'true',
            store_section_source:'recipe_override',
            store_section_confidence:'1', store_section_user_confirmed:'true', store_section_save_to_master:'false',
            classifier_version:'2.0', store_section_reason:'User selected this section for the current recipe.',
            store_section_rule:'recipe.user_confirmed'});
    }
    const quantity = fields.quantity.value.trim();
    const unit = fields.unit.value.trim();
    if (item.quantity !== quantity) item.quantity_text = '';
    if (item.unit !== unit) { item.unit_id = recipeIngredientUnitRecord(unit)?.id || ''; item.unit_raw = unit; }
    Object.assign(item, {quantity, base_quantity:quantity, unit, base_unit:unit,
        preparation:fields.preparation.value.trim(), notes:fields.notes.value.trim()});
    if (form.dataset.keptWording === item.ingredient) {
        item.food_review = {kind:'ingredient_choice', status:'reviewed', needs_review:false,
            original_ingredient:item.ingredient, source:'manual'};
    } else if (item.food_review?.kind === 'ingredient_choice' && item.food_review.status === 'reviewed') {
        delete item.food_review;
    }
    return canonicalRecipeIngredientAmountForSave(item);
}

// Keep the editor's existing layout context while its form is hidden.
// Only direct children of the list are recipe rows. The isolated draft
// is nested under a separate host and never joins the recipe collection.
function openAdvanced(item, trigger, confirm) {
    const list = document.getElementById('recipeEditIngredients');
    const marker = document.createComment('Recipe ingredient list');
    const portal = document.createElement('div');
    portal.className = 'quick-ingredient-portal recipe-edit-ingredient-table-scroll';
    const host = document.createElement('div');
    host.className = 'quick-ingredient-stage';
    list.before(marker);
    document.body.append(portal);
    portal.append(list);
    list.append(host);
    const restore = () => {
        host.remove();
        marker.replaceWith(list);
        portal.remove();
    };
    try {
        const row = addRecipeIngredientRow(item, {draftHost:host});
        const panel = row.querySelector('[data-recipe-ingredient-edit-panel]');
        row.ingredientDraftName = item.ingredient || '';
        panel.applyIngredientDraft = values => {
            const next = {...item, ...values};
            if (values.ingredient !== row.ingredientDraftName) {
                next.ingredient = row.ingredientDraftName;
                rename(next, values.ingredient);
                if (values.purchasable_item !== row.ingredientDraftName) next.purchasable_item = values.purchasable_item;
            }
            for (const key of ['id','recipe_ingredient_id','row_id']) next[key] = item[key];
            if (next.quantity !== item.quantity) next.quantity_text = '';
            confirm(next);
        };
        panel.querySelector('[data-recipe-ingredient-modal-save]').textContent = 'Apply Changes';
        const box = trigger.closest('dialog');
        const dismiss = () => {
            if (panel.open) setRecipeIngredientEditMode(row, false, {restoreFocus:false});
        };
        panel.addEventListener('close', () => {
            box.removeEventListener('close', dismiss);
            restore();
            if (trigger.isConnected) trigger.focus({preventScroll:true});
        }, {once:true});
        box.addEventListener('close', dismiss, {once:true});
        setRecipeIngredientEditMode(row, true, {trigger});
    } catch (error) {
        restore();
        throw error;
    }
}

export function openIngredientMaster(id, search) {
    if (!id) return;
    closeRecipeEditRowMenus();
    // Search narrows the registry on older servers. Only the exact ID may open the editor.
    const url = window.IngredientLinks?.url(id) ?? masterDataViewerUrl('/admin/master-data/ingredients', {edit_ingredient_id:id, search});
    if (url) window.open(url, '_blank', 'noopener,noreferrer');
}

function bindIngredientPicker(form, draft, generation, refreshReview) {
    const box = form.closest('dialog');
    const field = form.elements.ingredient;
    const buy = form.elements.purchasable_item;
    const store = form.elements.store_section;
    let previousName = field.value;
    let followsName = !buy.value || buy.value === previousName;
    let storeEdited = recipeIngredientMatchFlag(draft.store_section_custom) || draft.store_section_source === 'recipe_override';
    store.addEventListener('input', () => { storeEdited = true; });
    const openBuy = action('Open Buy As master ingredient', () => openIngredientMaster(buy.dataset.masterId, buy.value), 'external', '');
    openBuy.disabled = true;
    buy.closest('label').after(openBuy);
    buy.recipeIngredientDraft = {
        id:() => buy.dataset.masterId || '',
        pick(name,id) {
            buy.value = name;
            buy.dispatchEvent(new Event('input',{bubbles:true}));
            closeRecipeEditRowMenus();
            buy.dataset.masterId = id || '';
            buy.dataset.selectedName = name;
            openBuy.disabled = !id;
        },
    };
    buy.dataset.recipeIngredientMasterField = 'purchasable_item';
    bindRecipeIngredientMasterPicker(buy);
    buy.addEventListener('input', () => {
        followsName = false;
        delete buy.dataset.selectedName;
        delete buy.dataset.masterId;
        openBuy.disabled = true;
    });
    const open = action('Open master ingredient', () => {
        openIngredientMaster(currentId(), draft.master_ingredient_name || draft.master_normalized_name || draft.ingredient);
    }, 'external', 'Open master');
    open.classList.add('quick-open-master');
    field.closest('label').after(open);
    const hint = form.querySelector('[data-ingredient-hint]');
    const controller = new AbortController();
    const {signal} = controller;
    const showPhoto = ingredientPhoto(form, signal);
    const currentId = () => field.value.trim() === draft.ingredient ? masterId(draft) : '';
    const update = () => {
        if (previousName !== field.value && followsName) {
            buy.value = field.value;
            delete buy.dataset.masterId;
        }
        previousName = field.value;
        if (followsName) {
            buy.dataset.masterId = currentId();
            openBuy.disabled = !currentId();
        }
        generation?.sync();
        showPhoto(field.value.trim() === draft.ingredient ? draft : null, currentId());
        open.disabled = !currentId();
        open.title = open.disabled ? 'Select a master ingredient to open its record' : 'Open master ingredient';
        hint.textContent = open.disabled ? 'Select a match to open its master record, or keep a custom name.' : '';
    };
    const pick = (fields, match) => {
        if (fields.ingredient !== draft.ingredient) {
            if (draft.original_text && !draft.source_text) draft.source_text = draft.original_text;
            delete draft.original_text;
            delete draft.food_review;
        }
        if (fields.ingredient_id !== masterId(draft)) {
            for (const key of Object.keys(recipeIngredientMatchSnapshot(draft))) delete draft[key];
            delete draft.ingredient_image_url;
            delete draft.ingredient_image_source;
            delete draft.purchase_group;
        }
        delete draft.master_ingredient_id;
        if (storeEdited) {
            for (const key of Object.keys(fields)) if (key.startsWith('store_section') || key === 'classifier_version') delete fields[key];
        }
        Object.assign(draft, fields, match);
        field.value = fields.ingredient;
        if (!storeEdited) store.setValue(draft.store_section);
        update();
        refreshReview?.();
    };
    field.recipeIngredientDraft = {
        id:currentId, pick,
        get ingredient() { return draft.ingredient; },
        get purchasable_item() { return buy.value; },
    };
    bindRecipeIngredientMasterPicker(field);
    field.addEventListener('input', update);
    // Opening the modal focuses this field automatically. Wait for an
    // intentional click, keystroke, or subsequent focus to show the popup.
    queueMicrotask(() => field.addEventListener('focus', () => openRecipeIngredientMasterPicker(field, {immediate:true})));
    const closePicker = () => {
        const menu = document.getElementById('recipeIngredientMasterMenu');
        if ([field,buy].includes(menu?.recipeEditAnchorButton)) closeRecipeEditRowMenus();
    };
    form.addEventListener('focusin', event => { if (event.target !== document.getElementById('recipeIngredientMasterMenu')?.recipeEditAnchorButton) closePicker(); });
    box.addEventListener('close', () => {
        closePicker();
        controller.abort();
    }, {once:true});
    window.visualViewport?.addEventListener('resize', handleRecipeEditRowMenuScrollOrResize, {signal});
    window.visualViewport?.addEventListener('scroll', handleRecipeEditRowMenuScrollOrResize, {signal});

    // The registry notifies other tabs only after an explicit master save.
    // Refresh by id and ignore results for a name edited while awaiting it.
    let version = 0;
    window.addEventListener('storage', async event => {
        if (event.key !== RECIPE_EDIT_INGREDIENT_MASTER_VERSION_STORAGE_KEY) return;
        const id = currentId();
        if (!id || !event.newValue?.startsWith(id + ':')) return;
        const request = ++version;
        try {
            const response = await fetch(masterDataViewerUrl(`/api/master-data/ingredients/${id}/editor`), {signal});
            const result = await response.json();
            if (signal.aborted || currentId() !== id || request !== version) return;
            if (response.status === 404) {
                delete draft.ingredient_id;
                delete draft.master_ingredient_id;
                return update();
            }
            const record = result.record;
            if (!response.ok || !result.ok || String(record?.id) !== id) throw new Error();
            const name = record.name || record.normalized_name;
            if (draft.purchasable_item === draft.ingredient) draft.purchasable_item = name;
            Object.assign(draft, {ingredient:name, parsed_name:name, normalized_name:record.normalized_name,
                master_normalized_name:record.normalized_name, master_ingredient_name:name,
                matched_master_ingredient:record.normalized_name, ingredient_image_url:record.image_url});
            if (!storeEdited) {
                draft.store_section = record.store_section;
                store.setValue(draft.store_section);
            }
            field.value = name;
            update();
        } catch {
            if (!signal.aborted && currentId() === id) hint.textContent = 'Could not refresh the master record. Your edits are still here.';
        }
    }, {signal});
    update();
    update.reset = () => {
        previousName = field.value;
        buy.value = draft.purchasable_item || draft.buy_as || '';
        followsName = !buy.value || buy.value === previousName;
        if (buy.dataset.selectedName !== buy.value) {
            delete buy.dataset.masterId;
            openBuy.disabled = true;
        }
        storeEdited = recipeIngredientMatchFlag(draft.store_section_custom) || draft.store_section_source === 'recipe_override';
        store.setValue(draft.store_section);
        form.elements.section.setValue(recipeIngredientTypeValue(draft));
        update();
    };
    return update;
}

// Reuse the preview listbox and the same registry options as Advanced Edit.
function bindDetails(form, item) {
    const box = form.closest('dialog');
    function bind(field, title, options, current, custom = false) {
        const select = document.createElement('select');
        select.innerHTML = options;
        const entries = Array.from(select.options, opt => ({value:opt.value, name:opt.textContent}));
        const store = field.name === 'store_section';
        const key = store ? recipeIngredientStoreSectionKey : recipeIngredientTypeKey;
        const match = value => entries.find(entry => key(entry.name) === key(value) || key(entry.value) === key(value));
        field.resolve = () => match(field.value);
        const icon = () => {
            if (store) form.querySelector('.quick-aisle-icon').innerHTML = field.resolve()?.value
                ? recipeIngredientStoreSectionIconHtml(field.resolve().value) : '';
        };
        field.setValue = value => {
            if (value && !match(value)) entries.push({value, name:value});
            field.value = match(value)?.name || value || '';
            icon();
        };
        field.setValue(current);
        field.addEventListener('input', icon);
        const picker = createPreviewPicker(box, {
            kind:field.name, title, empty:custom ? 'Keep this size' : 'Choose an existing value',
            options:(value,filter) => {
                const matches = entries.filter(entry => !filter || key(entry.name).includes(key(value)));
                return {matches,status:matches.length + ' results'};
            },
            optionHtml:(entry,id) => '<button type="button" class="recipe-edit-ingredient-master-option" tabindex="-1" role="option" id="' + id
                + '" aria-selected="' + (field.resolve() === entry) + '">' + (store ? recipeIngredientStoreSectionIconHtml(entry.value) : '')
                + '<strong>' + recipePreviewEscapeHtml(entry.name) + '</strong></button>',
            onClose:(input,cancel,initial) => { if (cancel) input.setValue(initial); },
            onSelect:(input,entry) => {
                input.setValue(entry.value);
                input.dispatchEvent(new Event('input',{bubbles:true}));
                closeRecipeEditRowMenus();
            },
        });
        field.closest('label').classList.add('quick-picker-lookup');
        picker.bind(field);
    }
    const type = recipeIngredientTypeValue(item);
    bind(form.elements.section,'Ingredient types',recipeIngredientTypeOptions(type),type);
    bind(form.elements.store_section,'Store sections',recipeStoreSectionOptions(item.store_section),item.store_section);
    bind(form.elements.size,'Sizes',['small','medium','large','extra large'].map(s => '<option>'+s+'</option>').join(''),item.size,true);
    const optional = form.elements.optional;
    if (optional) {
        const field = form.elements.section;
        let previous = type === 'optional' ? 'main' : type;
        optional.onchange = () => field.setValue(optional.checked ? 'optional' : previous);
        field.addEventListener('input', () => {
            const value = field.resolve()?.value;
            if (!value) return;
            optional.checked = value === 'optional';
            if (!optional.checked) previous = value;
        });
    }
}

export function ingredientDialog(title, item, apply, {component = false, bundleName = '', imageDraft, review} = {}) {
    const draft = {...item};
    let generation;
    const checked = recipeIngredientIsOptional(item) ? 'checked' : '';
    return dialog(title, bundleName
        + '<div class="quick-ingredient-lookup">'
        + input('Ingredient','ingredient',item.ingredient,'required autocomplete="off" aria-describedby="quick-ingredient-hint"')
        + '</div><small id="quick-ingredient-hint" data-ingredient-hint></small>'
        + '<div class="quick-buy-lookup">' + input('Buy As','purchasable_item',item.purchasable_item || item.buy_as || '', 'placeholder="Use ingredient name" autocomplete="off"') + '</div>'
        + '<div class="quick-grid quick-measures">' + input('Quantity','quantity',item.quantity) + input('Unit','unit',item.unit)
        + input('Size','size',item.size,'placeholder="Optional"') + '</div>'
        + '<div class="quick-classification">' + input('Ingredient Type','section')
        + '<div class="quick-aisle">' + input('Store Section','store_section','','placeholder="Unassigned"') + '<span class="quick-aisle-icon" aria-hidden="true"></span></div></div>'
        + input('Preparation','preparation',item.preparation) + input('Notes','notes',item.notes)
        + (component
            ? `<label class="quick-check"><input type="checkbox" name="optional" ${checked}>Optional ingredient</label>`
            : '<label class="quick-check"><input type="checkbox" name="choices">Add alternative bundles</label>')
        + (imageDraft ? '<details class="quick-equipment-images" '+(imageDraft.pending ? 'open' : '')+'>'
            + '<summary>Ingredient image</summary>'
            + select('Image action','mode',imageDraft.pending?.mode || 'keep',
                [['keep','No change'],['generate','Generate image']])
            + '<small data-message hidden></small></details>' : ''),
    (data, form) => {
        if (!data.ingredient.trim()) return 'Enter an ingredient name.';
        const error = form.checkDetails();
        if (error) return error;
        if (data.quantity && recipeEditorNumericExpressionIsMalformed(data.quantity)) return 'Enter a valid quantity.';
        if (generation && form.elements.mode.value === 'generate') {
            const {change,error} = generation.read();
            if (error) {
                form.querySelector('.quick-equipment-images').open = true;
                return error;
            }
            imageDraft.change = change;
        }
        const next = readFields(form, draft);
        for (const key of Object.keys(item)) if (!(key in next)) delete item[key];
        Object.assign(item, next);
        return apply(data);
    }, form => {
        form.closest('dialog').classList.add('quick-ingredient');
        bindDetails(form,draft);
        form.checkDetails = () => {
            if (!form.elements.section.resolve()) return 'Choose an ingredient type from the list.';
            const store = form.elements.store_section;
            if (!store.resolve() && (store.value.trim() || draft.store_section)) return 'Choose a store section from the list.';
        };
        if (imageDraft) {
            generation = bindGeneration(form, {kind:'ingredient',pending:imageDraft.pending,target:() => {
                const item = readFields(form,draft);
                return {name:item.ingredient,item};
            }});
            form.elements.mode.onchange = () => {
                form.querySelector('[role=alert]').textContent = '';
                generation.sync();
                form.querySelector('.quick-generation').scrollIntoView({block:'nearest'});
            };
        }
        let refreshReview;
        const update = bindIngredientPicker(form, draft, generation, () => refreshReview?.());
        const updateUnit = bindUnitPicker(form.elements.unit);
        if (review) {
            if (draft.food_review?.kind === 'ingredient_choice' && draft.food_review.status === 'reviewed') {
                form.dataset.keptWording = draft.food_review.original_ingredient;
            }
            refreshReview = mountFoodReview(form, review, () => readFields(form, draft), option => {
                if (option) {
                    rename(draft, option.ingredient);
                    if (option.ingredient_id) {
                        draft.ingredient_id = option.ingredient_id;
                        draft.ingredient_image_url = option.ingredient_image_url;
                        draft.store_section = option.store_section;
                    }
                    for (const key of ['ingredient','quantity','unit','preparation']) form.elements[key].value = option[key] || '';
                    updateUnit();
                }
                update();
            }, component);
        }
        const advanced = action('Advanced Edit', () => {
            closeRecipeEditRowMenus();
            const error = form.checkDetails();
            form.querySelector('[role=alert]').textContent = error || '';
            if (error) return;
            openAdvanced(readFields(form, draft), advanced, next => {
                for (const key of Object.keys(draft)) delete draft[key];
                Object.assign(draft, next);
                for (const key of ['ingredient','quantity','unit','size','preparation','notes']) {
                    form.elements[key].value = next[key] || '';
                }
                if (component) form.elements.optional.checked = recipeIngredientIsOptional(next);
                updateUnit();
                update.reset();
                refreshReview?.();
            });
        }, 'settings', 'Advanced Edit');
        form.querySelector('footer').prepend(advanced);
    });
}
