const recipeHistoryDraft = (() => {
    const byId = id => document.getElementById(id);
    const listRows = (id,selector) => [...byId(id).querySelectorAll(selector)];
    const text = row => row.querySelector('[data-field=text]')?.value.trim();
    const menuIds = [...Object.values(RECIPE_EDIT_MENU_METADATA_INPUT_IDS),...Object.values(RECIPE_EDIT_MENU_RELATION_INPUT_IDS),'recipeEditMenuSourceSelect'];
    const read = ids => Object.fromEntries(ids.filter(byId).map(id => [id,byId(id).value]));
    const write = fields => Object.entries(fields).forEach(([id,value]) => setValue(id,value));
    const times = ['recipeEditPrepTime','recipeEditCookTime','recipeEditInactiveTime','recipeEditTotalTime'];
    const sourceFields = ['recipeEditSourceUrl','recipeEditDocumentSourceUrl','recipeEditMenuItemUrl','recipeEditSourceMenuUrl'];
    const book = () => {
        const field = byId('recipeEditCookbookField');
        return {cookbook_id:currentRecipeEditorCookbookId(),cookbook_name:field.dataset.currentCookbookName,
            cookbook_is_unclassified:field.querySelector('.recipe-edit-cookbook-value')?.classList.contains('is-unclassified'),
            pending:byId('recipeEditForm').dataset.pendingCookbookId};
    };

    function capture(snapshot,quick,previous = {}) {
        const {payload:{recipe},category_values,category_sources} = JSON.parse(snapshot);
        const ingredients = recipeEditIngredientRows().filter(row =>
            recipeIngredientDirectField(row,'ingredient')?.value.trim() || recipeIngredientDirectField(row,'original_text')?.value.trim());
        const equipment = listRows('recipeEditEquipment','.recipe-edit-equipment-row').filter(text);
        const source = globalThis.recipeSourceEditor?.historyState();
        const state = {
            title:recipe.display_name,description:recipe.description,level:recipe.level,rating:recipe.rating,
            times:JSON.stringify(read(times)),
            servings:JSON.stringify({value:recipe.servings,quantity:recipe.quantity,scaling:recipe.scaling}),
            book:JSON.stringify(book()),menu:JSON.stringify(read(menuIds)),
            categories:JSON.stringify({values:category_values,sources:category_sources,
                tags:read(['recipeEditCuisineTags','recipeEditDietaryPreferences','recipeEditCategoryCustomCategories'])}),
            source:JSON.stringify({fields:read(sourceFields),edits:recipe.source_edits,regenerate:recipe.regenerate_pdf}),
            ingredients:JSON.stringify(recipe.ingredients),
            equipment:JSON.stringify(recipe.equipment),
            instructions:JSON.stringify(recipe.instructions),
            nutrition:JSON.stringify(recipe.nutrition),
            notes:JSON.stringify(recipe.recipe_notes),
            reflections:JSON.stringify(recipe.reflection_notes),
            cover:JSON.stringify(recipe.cover_image),
        };
        // Reuse auxiliary data unless its corresponding list has changed. Never retain rows.
        state.ingredientInfo = state.ingredients === previous.ingredients ? previous.ingredientInfo : {
            positions:ingredients.map(recipeIngredientModalPersistedIndex),
            masters:new Map(byId('recipeEditIngredients').ingredientMasters),
        };
        state.equipmentInfo = state.equipment === previous.equipment ? previous.equipmentInfo :
            equipment.map(row => row.recipeEquipmentLinkedText === text(row) ? row.recipeEquipmentMaster : null);
        state.timeMode = state.times === previous.times ? previous.timeMode : {...recipeEditTotalTimeCalculationStates.get(byId('recipeEditForm'))};
        state.sourceData = state.source === previous.source ? previous.sourceData : source;
        const images = quick?.captureImages() || [];
        state.images = previous.images?.length === images.length &&
            images.every(([pos,value],i) => previous.images[i][0] === pos && previous.images[i][1] === value)
            ? previous.images : images;
        return state;
    }

    function restoreIngredients(items,info) {
        const wrap = byId('recipeEditIngredients');
        const expanded = captureRecipeIngredientChoiceExpansionState();
        const collapsed = wrap.classList.contains('recipe-edit-ingredients-collapsed');
        wrap.replaceChildren();
        wrap.ingredientMasters = new Map(info.masters);
        items.forEach((item,i) => {
            const row = addRecipeIngredientRow(item,{
                persistedIndex:info.positions[i],deferChoiceInitialization:true,
            });
            // Authored choices store their default on the bundle. Loading a legacy
            // row normally infers this flag again from the original option ID.
            const original = recipeIngredientDirectField(row,'original_is_default');
            if (original && item.original_is_default != null) original.value = item.original_is_default;
        });
        if (!items.length) addEmptyRecipeIngredientRow();
        setRecipeIngredientsCollapsed(collapsed);
        restoreRecipeIngredientChoiceExpansionState(expanded);
        updateRecipeIngredientRowIndexes();
        applyRecipeIngredientColumnView();
    }

    function restore(patch,state,quick) {
        const form = byId('recipeEditForm');
        const data = key => JSON.parse(state[key]);
        if ('title' in patch) {
            setValue('recipeEditDisplayName',state.title);
            if (!quick) {
                const crumb = byId('recipeEditBreadcrumbName');
                if (crumb) crumb.textContent = state.title || 'Recipe';
            }
        }
        if ('description' in patch) {
            setValue('recipeEditDescription',state.description);
            updateRecipeEditDescriptionCount();
            updateRecipeDescriptionAiActionLabel();
        }
        if ('rating' in patch) setRecipeRating(state.rating);
        if ('level' in patch) setRecipeEditDifficultyValue(state.level);
        if (patch.times) {
            write(data('times'));
            recipeEditTotalTimeCalculationStates.set(form,{...state.timeMode});
            syncRecipeEditTotalTimeStatus();
        }
        if (patch.servings) {
            const {value,quantity,scaling} = data('servings');
            setValue('recipeEditServings',value);
            setValue('recipeEditQuantity',quantity);
            syncRecipeEditServingsStepper();
            populateRecipeScalingControls(scaling,value);
        }
        if (patch.cover) setRecipeEditorCoverImage(data('cover'),state.title);
        if (patch.book) {
            const book = data('book');
            setRecipeEditorCookbook(book,recipeEditorCurrentUrl());
            if (book.pending) form.dataset.pendingCookbookId = book.pending;
            else delete form.dataset.pendingCookbookId;
        }
        if (patch.menu) {
            write(data('menu'));
            const currency = byId('recipeEditMenuPriceCurrency');
            syncRecipeEditCurrencyControl(currency,currency.value);
        }
        if (patch.categories || patch.book) {
            const {values,sources,tags} = data('categories');
            for (const field of RECIPE_EDIT_CATEGORY_FIELD_NAMES) setCookbookCategoryFieldValue(form,field,values[field]);
            write(tags);
            setRecipeEditorMenuSectionValue(values.menu_section);
            setFormCategorySources(form,sources,values);
            ['cuisine','dietary','custom'].forEach(renderRecipeEditMultiselect);
            refreshRecipeEditCategorySuggestions();
        }
        if (patch.source) {
            write(data('source').fields);
            globalThis.recipeSourceEditor?.restoreHistory(state.sourceData);
        }
        if (patch.ingredients) restoreIngredients(data('ingredients'),state.ingredientInfo);
        if (patch.equipment) {
            const collapsed = byId('recipeEditEquipment').classList.contains('recipe-edit-equipment-collapsed');
            replaceRecipeEditorEquipment(data('equipment').map((item,i) => ({...item,equipment_master:state.equipmentInfo[i]})));
            setRecipeEquipmentCollapsed(collapsed);
        }
        if (patch.instructions) replaceRecipeEditorInstructions(data('instructions'));
        if (patch.notes) replaceRecipeEditorRecipeNotes(data('notes'));
        if (patch.nutrition) {
            const rows = data('nutrition');
            byId('recipeEditNutrition').innerHTML = recipeNutritionHeaderHtml();
            rows.forEach(item => addRecipeNutritionRow(item));
            if (!rows.length) addRecipeNutritionRow();
        }
        if (patch.reflections) {
            byId('recipeEditReflectionNotes').replaceChildren();
            data('reflections').forEach(note => addRecipeReflectionNoteRow(note));
        }
        quick?.restoreImages(state.images);
        clearRecipeEditorValidation(form);
        updateRecipeEditContextPanels();
        updateRecipeEditorDirtyState(form);
    }
    return {capture,restore};
})();

// The editor owns the unsaved form. Quick Edit borrows it until Save or Cancel.
// Keep the outer timeline intact while the nested checkpoint is active.
globalThis.recipeEditHistory = (() => {
    const form = document.getElementById('recipeEditForm');
    if (!form) return;
    let history, parent, quick, restoring = false, timer, lastSnapshot, typing;
    const buttons = [];
    const names = {undo:'Undo',redo:'Redo'};
    const preview = () => typeof integratedRecipePreview !== 'undefined' && integratedRecipePreview;
    const blocked = () => !history || restoring || form.dataset.saving === 'true' || recipeAiGenerationPending
        || (preview() && (!preview().historyController || preview().historyBusy || preview().notesBusy || preview().aiBusy
            || preview().page.inert || preview().page.querySelector('.recipe-preview-card[aria-busy=true]')));
    const modalOpen = () => [...document.querySelectorAll('dialog[open],#recipeSummaryEditor,[aria-modal=true]:not(.recipe-edit-dialog)')]
        .some(element => element.getClientRects().length && !element.closest('[hidden]'));
    function update() {
        window.workspaceHistory?.update();
        const busy = !!blocked();
        for (const button of buttons) {
            const direction = button.dataset.recipeHistory;
            const entry = history?.next(direction);
            const hint = entry ? names[direction] + ' ' + entry.label : 'Nothing to ' + direction;
            button.disabled = busy || !entry;
            button.title = hint;
            button.setAttribute('aria-description',hint);
        }
    }
    function attach(anchor,signal) {
        if (document.querySelector('[data-edit-history]') && !form.closest('dialog[open]')) {
            update();
            return;
        }
        if (!anchor || anchor.parentElement.querySelector('[data-recipe-history]')) return;
        const controls = [];
        for (const [direction,name] of Object.entries(names)) {
            const button = document.createElement('button');
            button.type = 'button';
            button.dataset.recipeHistory = direction;
            button.setAttribute('aria-label',name);
            button.setAttribute('aria-keyshortcuts',direction === 'undo' ? 'Control+Z Meta+Z' : 'Control+Y Control+Shift+Z Meta+Shift+Z');
            button.innerHTML = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 4 4 9l5 5M4 9h10a6 6 0 0 1 0 12h-3"/></svg>'
                + '<span class="recipe-preview-action-label">' + name + '</span>';
            button.onclick = () => move(direction);
            buttons.push(button);
            controls.push(button);
            anchor.after(button);
            anchor = button;
            signal?.addEventListener('abort',() => {
                buttons.splice(buttons.indexOf(button),1);
                button.remove();
            },{once:true});
        }
        if (!signal) {
            // On phones keep the editor action row intact and use the space by the breadcrumb.
            const title = form.querySelector('.recipe-edit-title-block');
            const cancel = form.querySelector('.recipe-edit-header-cancel');
            const narrow = window.matchMedia('(max-width: 520px)');
            const place = () => narrow.matches && title ? title.after(...controls) : cancel?.before(...controls);
            narrow.addEventListener('change',place);
            place();
        }
        update();
    }

    function dismiss() {
        const notice = document.querySelector('#recipeQuantityUpdateOverlay.is-history');
        if (notice) {
            notice.classList.remove('visible','is-history');
            notice.replaceChildren();
        }
    }
    function notify(direction,entry,message) {
        showRecipeQuantityUpdatedMessage('','','',message,{
            label:names[direction], run() {
                if (history?.next(direction) === entry) move(direction,entry);
            }, dismiss,
        });
    }
    function feedback(entry,undo = false) {
        if (entry.createdChoice && !undo) return entry.createdChoice.message;
        if (entry.action?.kind === 'shopping') return undo ? 'Shopping list change undone.' : 'Shopping list change restored.';
        const [action,item] = entry.label.split(' — ');
        if (item && action.startsWith('Delete ')) return (undo ? 'Restored ' : 'Deleted ') + item;
        if (item && action.startsWith('Add ')) return (undo ? 'Removed ' : 'Added ') + item;
        return (undo ? 'Undone · ' : 'Applied · ') + entry.label;
    }
    function label(before,after) {
        const changed = key => before[key] !== after[key];
        const rows = {ingredients:['Ingredient','ingredient'],equipment:['Equipment','equipment'],
            instructions:['Step','instruction'],reflections:['Reflection Note','text']};
        for (const [key,[kind,field]] of Object.entries(rows)) {
            if (!changed(key)) continue;
            const a = JSON.parse(before[key]), b = JSON.parse(after[key]);
            const i = a.findIndex((row,i) => JSON.stringify(row) !== JSON.stringify(b[i]));
            const item = (b.length < a.length ? a[i] : b[i < 0 ? a.length : i]) || {};
            const suffix = item[field] ? ' — ' + item[field].slice(0,55) : '';
            if (a.length !== b.length) return (b.length > a.length ? 'Add ' : 'Delete ') + kind + suffix;
            if (i >= 0 && b.some((row,j) => j !== i && row[field] === a[i][field]) && a[i][field] !== b[i][field])
                return 'Reorder ' + kind + (key === 'equipment' ? '' : 's');
            if (key === 'ingredients' && JSON.stringify(a[i]?.substitutions) !== JSON.stringify(item.substitutions))
                return 'Edit Ingredient Choices' + suffix;
            return 'Edit ' + kind + suffix;
        }
        const titles = {title:'Title',description:'Description',nutrition:'Nutrition',notes:'Recipe Notes',times:'Recipe Times',
            level:'Difficulty',servings:'Servings',book:'Cookbook Assignment',source:'Source Information',
            categories:'Recipe Categories',menu:'Menu Details',cover:'Recipe Image',rating:'Rating'};
        for (const [key,name] of Object.entries(titles)) if (changed(key)) return 'Edit ' + name;
        const kind = (after.images.find(pair => !before.images.some(old => old[1] === pair[1])) || before.images[0])?.[1].kind;
        return 'Edit ' + ({step:'Step',equipment:'Equipment'}[kind] || 'Recipe') + ' Image';
    }

    function reset(fresh = false, snapshot = recipeEditorCurrentSaveSnapshot(form)) {
        clearTimeout(timer);
        timer = typing = null;
        dismiss();
        lastSnapshot = snapshot;
        const previous = history;
        history = snapshot ? createEditHistory(recipeHistoryDraft.capture(snapshot,quick)) : null;
        if (!fresh && preview() && previous && history) {
            previous.transferActions(history,action => action.kind !== 'rating' || previous.current.rating === history.current.rating);
        }
        update();
    }
    function recordAction(action) {
        if (!history || restoring || !preview()?.historyController) return;
        flush();
        dismiss();
        const entry = history.recordAction(action);
        update();
        if (action.message) notify('undo',entry,action.message);
    }
    function savedRating() {
        const saved = recipeEditSavedFormSnapshots.get(form);
        return saved ? normalizeRecipeRatingValue(JSON.parse(saved).payload.recipe.rating) : null;
    }
    function acceptRating() {
        rememberRecipeEditorFieldsAsSaved(form,['rating'],{resetHistory:false});
        history.rebase({rating:currentRecipeRating()});
        lastSnapshot = recipeEditorCurrentSaveSnapshot(form);
        updateRecipeEditorDirtyState(form);
    }
    // A shared restaurant save is independent of recipe Undo. Update just
    // the linked fields, including older cookbook and source edits, without
    // recording the rest of the current draft as saved.
    function acceptRestaurant(record) {
        const id = recipeRestaurantRecordId(record);
        const metadata = collectRecipeMenuMetadataPayload();
        const names = Object.keys(metadata).filter(key => key.startsWith('restaurant_') || key === 'source_menu_url');
        const fields = Object.fromEntries(names.map(key => [key,metadata[key]]));
        const menuFields = Object.fromEntries(names.filter(key => key in RECIPE_EDIT_MENU_METADATA_INPUT_IDS)
            .map(key => [RECIPE_EDIT_MENU_METADATA_INPUT_IDS[key],metadata[key]]));
        const links = {recipeEditMenuItemUrl:recipeEditInputValue('recipeEditMenuItemUrl'),
            recipeEditSourceMenuUrl:recipeEditInputValue('recipeEditSourceMenuUrl')};
        const saved = snapshot => {
            if (!snapshot) return snapshot;
            const data = JSON.parse(snapshot);
            if (data.payload.recipe.restaurant_id !== id) return snapshot;
            Object.assign(data.payload.recipe,fields);
            return JSON.stringify(data);
        };
        if (recipeEditSavedFormSnapshots.has(form)) {
            recipeEditSavedFormSnapshots.set(form,saved(recipeEditSavedFormSnapshots.get(form)));
        }
        quick?.updateRestaurant?.(saved);
        function remap(patch) {
            const updated = {...patch};
            if (patch.menu) {
                const menu = JSON.parse(patch.menu);
                if (menu.recipeEditRestaurantId === id) updated.menu = JSON.stringify({...menu,...menuFields});
            }
            if (patch.sourceData && recipeRestaurantRecordId(patch.sourceData.restaurant) === id) {
                updated.sourceData = {...patch.sourceData,restaurant:record};
            }
            if (patch.source) {
                const source = JSON.parse(patch.source);
                if (!source.edits?.association) {
                    if (!('menu_item_url' in (source.edits || {}))) source.fields.recipeEditMenuItemUrl = links.recipeEditMenuItemUrl;
                    if (!('source_menu_url' in (source.edits || {}))) source.fields.recipeEditSourceMenuUrl = links.recipeEditSourceMenuUrl;
                    updated.source = JSON.stringify(source);
                }
            }
            return updated;
        }
        history?.remap(remap);
        parent?.remap(remap);
        lastSnapshot = saved(lastSnapshot);
        if (preview()) Object.assign(preview().draft,fields);
        if (!form.pendingRecipeRows) updateRecipeEditorDirtyState(form);
    }
    function record(explicit, snapshot = recipeEditorCurrentSaveSnapshot(form), createdChoice, clearedChecks) {
        clearTimeout(timer);
        timer = null;
        if (!history || restoring || form.dataset.saving === 'true') return;
        if (!snapshot || (snapshot === lastSnapshot && !quick)) return;
        const before = history.current;
        const after = recipeHistoryDraft.capture(snapshot,quick,before);
        lastSnapshot = snapshot;
        const entry = history.record(after,explicit || label(before,after),explicit ? null : typing);
        if (entry === undefined) return;
        if (entry && clearedChecks?.length) entry.clearedChecks = clearedChecks;
        dismiss();
        update();
        if (entry && createdChoice) entry.createdChoice = createdChoice;
        else if (entry && /^(Add |Delete |Regenerate |Auto-Fill |Infer |Apply AI )/.test(entry.label)) {
            notify('undo',entry,feedback(entry));
        }
    }
    function confirmChoice(created) {
        // Redo already announces the restored entry after renderDraft succeeds.
        const entry = history?.next('undo');
        if (!restoring && entry?.createdChoice === created) notify('undo', entry, feedback(entry));
    }
    function observe(snapshot) {
        if (!history || restoring || preview() || form.dataset.saving === 'true') return;
        if (document.getElementById('recipeSummaryEditor')) return;
        // One committed interaction may synchronously update several fields and derived totals.
        clearTimeout(timer);
        timer = snapshot === lastSnapshot ? null : setTimeout(() => record(null,snapshot),0);
    }
    function flush() {
        if (timer) record();
        typing = null;
    }
    function begin(context, snapshot) {
        flush();
        parent = history;
        quick = context;
        reset(true, snapshot);
    }
    function openPreview(state) {
        flush();
        // Independent reading actions (scale, checklists) can be
        // undone before editing. reset() transfers them to the first draft.
        if (form.pendingRecipeRows) history = createEditHistory({});
        state.historyController = new AbortController();
        const {signal} = state.historyController;
        const actions = state.page.querySelector('.recipe-preview-actions');
        attach(actions.querySelector('.recipe-edit-ai-tools'),signal);
        signal.addEventListener('abort',() => {
            history?.discardActions();
            dismiss();
        },{once:true});
    }
    function end(saved) {
        // Save/Cancel closes the draft while independent reading actions remain reversible.
        dismiss();
        const session = history;
        quick = null;
        history = parent;
        parent = null;
        typing = null;
        if (saved) reset();
        else lastSnapshot = recipeEditorCurrentSaveSnapshot(form);
        if (history) session?.transferActions(history);
        update();
    }
    async function renderDraft(view,session,createdChoice) {
        if (!view) return;
        if (session) await session.refresh(undefined,createdChoice);
        else {
            view.draft = recipePreviewDraft();
            view.selections = undefined;
            view.page.querySelector('[data-preview-breadcrumb]').textContent = view.draft.display_name || 'Recipe';
            await refreshIntegratedRecipePreview();
        }
        if (view === preview() && !view.projectionReady) throw new Error('Recipe preview did not refresh');
    }
    async function move(direction,expected) {
        flush();
        if (blocked() || modalOpen()) return;
        const entry = history.next(direction);
        if (!entry || (expected && expected !== entry)) return;
        const content = document.getElementById('appContent');
        const scroll = content.scrollTop;
        const focused = document.activeElement;
        const pos = focused.closest('[data-quick-kind]');
        const focusKey = pos && [pos.dataset.quickKind,pos.dataset.quickIndex,focused.getAttribute('aria-label')];
        const view = preview();
        const session = quick;
        restoring = true;
        update();
        dismiss();
        try {
            if (entry.action) {
                await applyRecipePreviewHistory(view,entry.action,direction);
                history.move(direction);
            } else {
                const patch = history.move(direction);
                recipeHistoryDraft.restore(patch,history.current,quick);
                lastSnapshot = recipeEditorCurrentSaveSnapshot(form);
                await renderDraft(view,session,direction === 'redo' ? entry.createdChoice : undefined);
                if (entry.clearedChecks) {
                    for (const key of entry.clearedChecks)
                        localStorage.setItem('recipe-task-checked:' + key, direction === 'undo' ? '1' : '0');
                    bindRecipeTaskChecks();
                    if (view) syncRecipePreviewTotalChecks(view.page);
                }
            }
            if (view !== preview() || session !== quick) return;
            if (!view || (!quick && !view.captureReading)) content.scrollTop = scroll;
            if (view && focusKey) {
                const [kind,index,name] = focusKey;
                view.page.querySelector(`[data-quick-kind="${kind}"][data-quick-index="${index}"] [aria-label="${CSS.escape(name)}"]`)?.focus({preventScroll:true});
            }
            notify(direction === 'undo' ? 'redo' : 'undo',entry,feedback(entry,direction === 'undo'));
            return true;
        } catch (error) {
            if (view !== preview() || session !== quick) return;
            if (entry.action) {
                recipePreviewStatus(error.message,true);
                showRecipeQuantityUpdatedMessage('','','',error.message);
                return;
            }
            console.warn('Recipe history restore failed',error);
            const rollback = history.move(direction === 'undo' ? 'redo' : 'undo');
            recipeHistoryDraft.restore(rollback,history.current,quick);
            lastSnapshot = recipeEditorCurrentSaveSnapshot(form);
            await renderDraft(view,session).catch(() => {});
            showRecipeQuantityUpdatedMessage('','','','Could not restore that recipe change.');
        } finally {
            restoring = false;
            update();
            if (focused.isConnected && focused.matches('[data-recipe-history]:enabled')) focused.focus({preventScroll:true});
        }
    }
    document.addEventListener('focusin',event => {
        if (restoring) return;
        flush();
        if (event.target.matches('input:not([type=checkbox],[type=radio],[type=file]),textarea,[contenteditable=true]')) typing = {};
    },true);
    document.addEventListener('keydown',event => {
        if (window.workspaceHistory) return;
        if (event.defaultPrevented || event.isComposing || event.altKey || !(event.metaKey || event.ctrlKey)
            || event.target.closest('input:not([type=checkbox],[type=radio]),textarea,select,[contenteditable=true],[role=textbox]') || blocked() || modalOpen()) return;
        const key = event.key.toLowerCase();
        if (key !== 'z' && !(key === 'y' && event.ctrlKey)) return;
        event.preventDefault();
        move(key === 'y' || event.shiftKey ? 'redo' : 'undo');
    });
    function workspace() {
        const view = preview();
        const key = view?.url || document.getElementById('recipeEditOriginalUrl')?.value;
        const title = view?.draft?.recipe_title || document.getElementById('recipeEditDisplayName')?.value || document.getElementById('recipeEditBreadcrumbName')?.textContent || 'Untitled';
        return {
            active:!!view || !!form.getClientRects().length,
            key, title:'Recipe · '+title, busy:!!blocked(),
            exclusive:!!quick || !key || form.dataset.recipeEditDirty==='true' || form.dataset.staleRecipe==='true',
            undo:history?.entries('undo') || [], redo:history?.entries('redo') || [],
            hint:quick ? 'No changes in Quick Edit. Finish editing to see saved changes.' : '',
            move, notifies:true,
        };
    }
    async function applySaved(key,recipe) {
        invalidateRecipeEditorCache(key);
        if (workspace().key!==key || quick || recipeEditorHasUnsavedChanges(form)) return;
        const view = preview();
        globalThis.recipeEditGuard?.accepted(form,recipe);
        populateRecipeEditor(recipe,key);
        reset(true);
        if (view) {
            view.url = key;
            await renderDraft(view,null);
        }
    }
    return {attach,openPreview,begin,end,reset,observe,record,recordAction,confirmChoice,update,flush,savedRating,acceptRating,acceptRestaurant,workspace,applySaved,
        get busy() {return restoring;}};
})();
