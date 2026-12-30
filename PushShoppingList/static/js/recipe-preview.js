/* Direct previews start with saved rows. Edits share the full editor's draft. */
let integratedRecipePreview = null;

// Another tab saved a workspace unit. Reproject the current draft, keeping
// in-progress Quick Edit inputs mounted until the editor is closed.
window.addEventListener('storage', event => {
    if (event.key !== 'ai-pantry:recipe-display' || !integratedRecipePreview) return;
    if (integratedRecipePreview.quick) integratedRecipePreview.pendingUnitDisplay = true;
    else refreshIntegratedRecipePreview();
});

const RECIPE_PDF_DEFAULTS = {
    show_image: true, show_nutrition: true, print_bundle_info: true, print_substitutes: false, print_notes: false,
    show_favorites_rating: true, combine_ingredients: false,
};
const RECIPE_PREVIEW_SAVED_OPTIONS = Object.keys(RECIPE_PDF_DEFAULTS);
const RECIPE_PRINT_SUBSTITUTES_CONTROL = `<label title="Include alternative ingredients and combinations in the printed recipe and PDF."><input type="checkbox" data-preview-option="print_substitutes">Print substitutes</label>`;

function recipePreviewPreferencesKey() {
    const {isGuestDemo, viewerUserId} = document.body.dataset;
    return 'recipe-preview-options:' + (isGuestDemo === 'true' ? 'guest' : viewerUserId || 'local');
}

function cachedRecipePreviewPreferences() {
    try {
        const saved = JSON.parse(localStorage.getItem(recipePreviewPreferencesKey()));
        if (!saved || typeof saved !== 'object' || Array.isArray(saved)) return {};
        // Old browsers saved a snapshot of every checkbox, even when only an
        // unrelated option changed. That snapshot is not an account opt-out.
        // Keep confirmed settings and explicit edits queued during an outage.
        const {viewerUserId, isGuestDemo} = document.body.dataset;
        if (viewerUserId && isGuestDemo !== 'true' && !Number.isInteger(saved.revision)) {
            delete saved.print_bundle_info;
        }
        return saved;
    } catch (_) { return {}; }
}

function loadRecipePreviewPreferences() {
    const saved = cachedRecipePreviewPreferences();
    return Object.fromEntries(RECIPE_PREVIEW_SAVED_OPTIONS.map(key =>
        [key, typeof saved[key] === 'boolean' ? saved[key] : RECIPE_PDF_DEFAULTS[key]]));
}

function saveRecipePreviewPreferences(options, metadata = {}) {
    try {
        const values = Object.fromEntries(RECIPE_PREVIEW_SAVED_OPTIONS.map(key => [key, options[key]]));
        localStorage.setItem(recipePreviewPreferencesKey(), JSON.stringify({...values, ...metadata}));
    } catch (_) { /* The controls still work when browser storage is unavailable. */ }
}

function recipePreviewPreferencesUrl() {
    const viewer = document.body.dataset.viewerUserId;
    if (!viewer || document.body.dataset.isGuestDemo === 'true') return null;
    return '/api/account/recipe-pdf-preferences?viewer_user_id=' + encodeURIComponent(viewer);
}

// Start the read alongside the recipe lookup. The result belongs only to this
// navigation. All edits, retries and exports still use the live sync queue.
function prepareRecipePreviewPreferences() {
    const url = recipePreviewPreferencesUrl();
    if (!url) return null;
    const read = requestRecipePdfPreferences(url).catch(() => null);
    return {url, read};
}

async function requestRecipePdfPreferences(url, changes, revision) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 4000);
    try {
        const response = await fetch(url, {
            cache: 'no-store', signal: controller.signal,
            ...(changes && {method: 'PATCH', keepalive: true, headers: {'Content-Type':'application/json'},
                body: JSON.stringify({revision, changes})}),
        });
        return {response, result:await response.json().catch(() => null)};
    } finally {
        clearTimeout(timer);
    }
}

function bindRecipePdfPreferences(state, prepared) {
    const url = recipePreviewPreferencesUrl();
    if (!url) return null;
    let firstRead = prepared?.url === url ? prepared.read : null;
    const cached = cachedRecipePreviewPreferences();
    let revision = Number.isInteger(cached.revision) ? cached.revision : 0;
    // Never send defaults from a legacy snapshot as edits to the account.
    const pending = new Set(RECIPE_PREVIEW_SAVED_OPTIONS.filter(key =>
        cached.revision == null
            ? typeof cached[key] === 'boolean' && cached[key] !== RECIPE_PDF_DEFAULTS[key]
            : Array.isArray(cached.pending) && cached.pending.includes(key)));
    const cache = () => saveRecipePreviewPreferences(state.options, {revision, pending: [...pending]});
    let queue = Promise.resolve();

    async function request(changes) {
        const operation = (!changes && firstRead) || requestRecipePdfPreferences(url, changes, revision);
        firstRead = null;
        const {response, result} = await operation || {};
        if (!response) throw new Error('PDF preferences unavailable');
        state.accountChanged = response.status === 401 || response.status === 403;
        if ((!response.ok && response.status !== 409) || !Number.isInteger(result?.revision)
            || !RECIPE_PREVIEW_SAVED_OPTIONS.every(key => typeof result.preferences?.[key] === 'boolean')) {
            throw new Error('PDF preferences unavailable');
        }
        if (response.status === 409 || (!changes && revision !== result.revision)) {
            pending.clear();
        } else if (changes) {
            for (const key of Object.keys(changes)) {
                if (state.options[key] === changes[key]) pending.delete(key);
            }
        }
        revision = result.revision;
        for (const key of RECIPE_PREVIEW_SAVED_OPTIONS) {
            if (!pending.has(key)) state.options[key] = result.preferences[key];
        }
        if (integratedRecipePreview === state) {
            cache();
            syncRecipePreviewOptions();
            if (response.status === 409) recipePreviewStatus('PDF options changed elsewhere. Review the updated settings.');
        }
    }

    // Serialize rapid changes and recheck the account before exporting from a long-lived tab.
    const notice = state.page.querySelector('[data-pdf-sync-status]');
    function sync(read = true) {
        queue = queue.then(async () => {
            if (read) await request();
            if (pending.size) await request(Object.fromEntries([...pending].map(key => [key, state.options[key]])));
            notice.textContent = '';
        }).catch(() => {
            notice.textContent = state.accountChanged
                ? 'Account changed. Reload this recipe before opening a PDF.'
                : 'Using PDF options from this browser. Account sync will retry.';
        });
        return queue;
    }
    const reconnect = () => sync();
    window.addEventListener('online', reconnect);
    return {
        sync,
        change(key) {
            pending.add(key);
            cache();
            return sync(false);
        },
        dispose() { window.removeEventListener('online', reconnect); },
    };
}

function recipePreviewRequest(state = integratedRecipePreview) {
    return {url: state.url, recipe: state.draft, options: {...state.options},
        ...(state.selections ? {ingredient_option_selections: state.selections} : {})};
}

function previewPdfSettings(state) {
    const options = {...state.options};
    const selections = (state.model?.ingredient_groups || []).filter(group => group.is_choice)
        .map(group => [group.requirement_id, group.selected_option_id]);
    return {options, ingredient_option_selections:Object.fromEntries(selections)};
}

function pdfDraftDifferences(state) {
    const form = document.getElementById('recipeEditForm');
    const baseline = recipeEditSavedFormSnapshots.get(form);
    if (!baseline) return [];
    const snapshot = recipeEditorCurrentSaveSnapshot(form);
    if (!snapshot || snapshot === baseline) return [];
    const saved = JSON.parse(baseline), current = JSON.parse(snapshot);
    const a = saved.payload.recipe, b = current.payload.recipe;
    const changes = new Set();
    const fields = {
        display_name:'Recipe title', recipe_title:'Recipe title', description:'Description', servings:'Servings',
        prep_time:'Prep time', cook_time:'Cook time', total_time:'Total time', ingredients:'Ingredients',
        equipment:'Equipment', instructions:'Instructions', source_edits:'Source', cuisine_tags:'Cuisine',
        dietary_preferences:'Dietary preferences', rating:'Rating', recipe_notes:'Recipe notes',
        nutrition:'Nutrition', nutrition_serving_basis:'Nutrition', cover_image:'Recipe image',
    };
    for (const [key, label] of Object.entries(fields)) {
        if (JSON.stringify(a[key]) !== JSON.stringify(b[key])) changes.add(label);
    }
    if (JSON.stringify(saved.category_values) !== JSON.stringify(current.category_values)) changes.add('Categories');
    return [...changes];
}

function pdfChangeReasons(state) {
    const publication = state.publication;
    const published = publication.published_settings;
    const reasons = new Set(publication.reasons || []);
    if (!published) return [...reasons];
    const {options, ingredient_option_selections: choices} = previewPdfSettings(state);
    const labels = {scale:'Serving size', show_image:'Image visibility', show_nutrition:'Nutrition visibility',
        nutrition_mode:'Nutrition display', print_bundle_info:'Bundle details', print_substitutes:'Print substitutes', print_notes:'Print Notes',
        show_favorites_rating:'Favorites and rating visibility', text_size:'Text size', combine_ingredients:'Ingredient view'};
    for (const [key, label] of Object.entries(labels)) {
        if (key === 'print_bundle_info' && options.combine_ingredients && published.options.combine_ingredients) continue;
        if (options[key] !== published.options[key]) reasons.add(label + ' changed');
    }
    const savedChoices = published.ingredient_option_selections;
    if (Object.keys(choices).length !== Object.keys(savedChoices).length ||
        Object.keys(choices).some(key => choices[key] !== savedChoices[key])) reasons.add('Ingredient choices changed');
    if (options.show_favorites_rating && state.model) {
        const favorite = document.getElementById('recipeEditFavoriteButton')?.getAttribute('aria-pressed') === 'true';
        if (favorite !== state.model.favorite) reasons.add('Favorite changed');
        if (Number(currentRecipeRating()) !== Number(state.model.rating)) reasons.add('Rating changed');
    }
    if (options.print_notes && state.model && JSON.stringify(normalizeRecipeNoteSectionsSnapshot(state.draft.recipe_notes))
        !== JSON.stringify(normalizeRecipeNoteSectionsSnapshot(state.model.saved_recipe_notes))) reasons.add('Recipe notes changed');
    if (options.show_image && state.quick?.hasPendingImage('cover')) reasons.add('Recipe image changed');
    const visibility = {Rating:options.show_favorites_rating, 'Recipe notes':options.print_notes,
        Nutrition:options.show_nutrition, 'Recipe image':options.show_image};
    for (const field of state.pdfDraftChanges || []) {
        if (visibility[field] !== false) reasons.add(field + ' changed');
    }
    return [...reasons];
}

function syncPdfSettingsButton(state) {
    const menu = state.pdfMenu;
    if (!menu) return;
    const primary = state.page.querySelector('[data-preview-action="pdf"]');
    const toggle = state.page.querySelector('[data-pdf-menu-toggle]');
    const indicator = state.page.querySelector('[data-pdf-state]');
    const publication = state.publication;
    const reasons = publication?.status ? pdfChangeReasons(state) : [];
    const status = state.pdfJob?.status === 'queued' ? 'queued'
        : state.pdfUpdating || state.pdfJob ? 'updating' : state.pdfFailed ? 'failed'
        : publication?.status === 'current' && reasons.length ? 'outdated' : publication?.status;
    const [label, hint, help] = {
        current: ['PDF up to date', 'The shared PDF matches these settings.',
            'The shared PDF matches your current recipe and print settings.'],
        outdated: ['PDF out of date', reasons.join('. ') || 'Choose Update shared PDF to publish changes.',
            'The shared PDF is out of date. Preview your latest changes or update the shared PDF.'],
        missing: ['PDF not created', 'Choose Create shared PDF to get a permanent link.',
            'Preview your recipe or create a shared PDF.'],
        queued: ['PDF queued', 'Waiting to start the PDF update.', 'Your PDF is queued. You can keep working.'],
        updating: ['Updating PDF…', 'Verifying the new document and its public link.',
            'Your shared PDF is being updated.'],
        failed: ['PDF update failed', 'Open PDF actions to retry or preview the recipe.',
            'The shared PDF could not be updated. Open the PDF menu to retry.'],
    }[status] || ['', '', 'Temporary PDF with your current edits and print options. Nothing is published.'];
    indicator.hidden = !label;
    indicator.dataset.pdfState = status || '';
    indicator.textContent = label;
    indicator.title = hint;
    indicator.setAttribute('aria-label', label + '. ' + hint);
    state.pdfStatus = status;
    const busy = Boolean(state.pdfBusy || state.pdfUpdating || state.pdfJob);
    const current = status === 'current' && state.pdfLink;
    const error = status === 'failed';
    const warning = error || status === 'outdated';
    const canUpdate = !!publication?.settings_revision && state.page.querySelector('[data-preview-action="edit"]');
    const title = status === 'queued' ? 'Queued…' : status === 'updating' ? 'Updating…'
        : current ? 'Open PDF' : error && canUpdate ? 'Retry update'
        : status === 'outdated' && canUpdate ? 'Update PDF' : 'Preview PDF';
    const control = primary.closest('.recipe-pdf-control');
    const tip = state.page.querySelector('#recipePdfHelp');
    control.dataset.pdfStatus = status || '';
    if (tip.textContent !== help) {
        tip.textContent = help;
        if (!tip.hidden) positionRecipeEditMetadataTooltip(control, tip);
    }
    primary.querySelector('.recipe-preview-action-label').textContent = title;
    primary.setAttribute('aria-label', ['queued','updating'].includes(status) ? label : title);
    primary.querySelector('svg').toggleAttribute('hidden', warning);
    primary.querySelector('.recipe-edit-inline-icon-warning').hidden = !warning;
    if (busy) primary.setAttribute('aria-busy', 'true');
    else primary.removeAttribute('aria-busy');
    primary.disabled = toggle.disabled = busy || !state.projectionReady;
    const summary = menu.querySelector('[data-pdf-summary]');
    summary.textContent = label;
    summary.hidden = !label;
    summary.dataset.status = status || '';
    menu.querySelector('[data-shared-actions]').hidden = !usesSavedRecipePdf(state);
    const update = menu.querySelector('[data-preview-action="update-pdf"]');
    update.hidden = !publication?.settings_revision || !state.page.querySelector('[data-preview-action="edit"]');
    update.disabled = Boolean(current || state.accountChanged || busy);
    update.querySelector('span').textContent = error ? 'Retry PDF update'
        : status === 'missing' ? 'Create shared PDF' : 'Update shared PDF';
    update.title = current ? hint : 'Publish the recipe and these print settings to its permanent link';
    // A legacy projection without publication metadata can still look up the saved copy.
    menu.querySelector('[data-preview-action="open-shared-pdf"]').disabled = Boolean(state.accountChanged || (status && !state.pdfLink));
    menu.querySelector('[data-preview-action="copy-pdf-link"]').disabled = !state.pdfLink || state.accountChanged;
    const note = menu.querySelector('[data-shared-note]');
    note.hidden = !state.pdfLink || Boolean(current);
    note.textContent = 'Shared link opens the last published PDF.';
}

function confirmRecipePdfSettings(settings, savingRecipe, create) {
    const {options} = settings;
    const personal = options.show_favorites_rating
        ? (options.print_notes ? 'recipe notes, favorite status and star rating' : 'favorite status and star rating')
        : options.print_notes ? 'recipe notes' : '';
    const dialog = document.createElement('dialog');
    dialog.className = 'recipe-pdf-consent';
    dialog.setAttribute('aria-labelledby', 'recipePdfConsentTitle');
    dialog.innerHTML = `<form method="dialog">
        <h2 id="recipePdfConsentTitle">${create ? 'Create a shared PDF?' : 'Update the shared PDF?'}</h2>
        <p>${savingRecipe ? 'Save your changes and use' : 'Use'} these print settings for this recipe. Anyone with the link can view the PDF.</p>
        <p data-pdf-scale hidden></p>
        <p data-pdf-personal></p>
        <div><button value="cancel" autofocus>Cancel</button><button value="publish">Save and publish</button></div>
    </form>`;
    if (options.scale !== 1) {
        const scale = dialog.querySelector('[data-pdf-scale]');
        scale.textContent = 'The shared PDF will use ' + Number(options.scale.toPrecision(5)) + '× the original quantities.';
        scale.hidden = false;
    }
    dialog.querySelector('[data-pdf-personal]').textContent = personal
        ? 'The PDF will show your ' + personal + '. Future updates will include changes to these details until you turn them off.'
        : 'Your notes, favorite status and rating will stay private.';
    document.body.append(dialog);
    return new Promise(resolve => {
        dialog.onclose = () => {
            dialog.remove();
            resolve(dialog.returnValue === 'publish');
        };
        dialog.showModal();
    });
}

async function planRecipePdfSettings(state, {standalone = false, create = false, explicit = false} = {}) {
    const publication = state.publication;
    if (explicit && !publication?.settings_revision) throw new Error('Reload this recipe before updating the shared PDF.');
    if (!publication?.settings_revision) return null;
    const settings = previewPdfSettings(state);
    const previous = publication.settings;
    if (!standalone && !explicit && !create) return null;
    if (!state.projectionReady || state.accountChanged || publication.viewer_user_id !== document.body.dataset.viewerUserId)
        throw new Error('Reload this recipe before saving PDF settings.');
    const approved = ['print_notes','show_favorites_rating'].filter(key =>
        settings.options[key] && !previous?.options[key]);
    if ((standalone || explicit || approved.length) &&
        !await confirmRecipePdfSettings(settings, !standalone, publication.status === 'missing')) return false;
    state.pdfFailed = false;
    state.pdfUpdating = true;
    syncPdfSettingsButton(state);
    return {...settings, revision:publication.settings_revision, approved};
}

async function publishRecipePreviewSettings(state, settings) {
    const url = state.url;
    const revision = settings ? state.publication : {...state.publication, ...state.publishRevision};
    const result = await window.recipePublication.submit({url, ...(settings && {settings})}, revision, revision.regenerate);
    if (integratedRecipePreview !== state || state.url !== url || state.accountChanged) return;
    state.pdfJob = result.job;
    state.publication.settings_revision = result.settings_revision;
    state.publication.settings = result.settings;
    state.pdfPreferences?.dispose();
    state.pdfPreferences = null;
    syncPdfSettingsButton(state);
}

function bindPreviewPublication(state, signal) {
    window.addEventListener("recipe-pdf-progress", ({detail:job}) => {
        if (integratedRecipePreview !== state || state.accountChanged || !state.publication ||
            state.publication.viewer_user_id !== document.body.dataset.viewerUserId) return;
        if (job.url && job.url !== state.url) return;
        if (state.pdfJob && job.id !== state.pdfJob.id && (!job.created || job.created <= state.pdfJob.created)) return;
        if (["queued","running","cancel_requested"].includes(job.status)) {
            state.pdfJob = job;
        } else {
            if (!job.url && state.pdfJob?.id !== job.id) return;
            state.pdfJob = null;
            state.pdfFinished = job.id;
            state.pdfFailed = !["completed","outdated"].includes(job.status);
            // A completed job must not re-render a draft, replace new options,
            // scroll the reader, or move the edit token to another recipe revision.
            const info = job.publication;
            state.finalPublication = info?.edit_revision === state.publication.edit_revision ? info : null;
            if (info?.status && info.edit_revision === state.publication.edit_revision) {
                state.publication = {...state.publication, ...info, job:null};
                setPreviewPdfLink(state, info.public_url);
                if (state.pdfLink) updateRecipeEditorPdfControls({source_url:state.url,
                    generated_cloudflare_pdf_url:state.pdfLink, generated_pdf_local_available:true},
                    {useCurrentForMissing:true});
            } else if (!state.pdfFailed) {
                state.publication.status = 'outdated';
            }
            if (state.pdfFailed) recipePreviewStatus(job.error || 'Could not confirm the PDF update. Check the recipe and retry.', true);
            else if (job.status === 'outdated') recipePreviewStatus(job.error, true);
        }
        syncPdfSettingsButton(state);
    }, {signal});
    window.addEventListener('recipe-pdf-retry', event => {
        if (state.url !== event.detail || !state.projectionReady || state.accountChanged || state.pdfJob ||
            !state.page.querySelector('[data-preview-action="edit"]') || state.page.inert) return;
        event.preventDefault();
        void savePreviewPdfSettings(state);
    }, {signal});
}

async function savePreviewPdfSettings(state) {
    if (!state.projectionReady || state.pdfBusy || state.notesBusy || state.pdfUpdating || state.pdfJob) return;
    const dirty = recipeEditorHasUnsavedChanges() || state.quick?.dirty();
    if (dirty && state.quick) return state.quick.commit(true);
    state.pdfBusy = true;
    try {
        if (state.favoriteUpdate) await state.favoriteUpdate;
        if (integratedRecipePreview !== state) return;
        if (dirty) {
            state.page.inert = true;
            let result;
            try {
                result = await saveRecipeEditor(undefined, [], {state, explicit:true});
                hideRecipeSaveProgressOverlay();
            } finally {
                state.page.inert = false;
            }
            if (!result) return recipePreviewStatus(document.getElementById('recipeEditStatus').textContent, true);
            state.url = result.sourceUrl;
            queuePreviewMembership(state);
            state.draft = recipePreviewDraft();
            if (result.pdfError) throw new Error(result.pdfError);
            if (result.publishPdf) await publishRecipePreviewSettings(state);
            if (integratedRecipePreview === state) await refreshIntegratedRecipePreview();
        } else {
            const settings = await planRecipePdfSettings(state, {standalone:true});
            if (!settings || integratedRecipePreview !== state) return;
            await publishRecipePreviewSettings(state, settings);
        }
    } catch (error) {
        if (integratedRecipePreview === state) {
            state.pdfFailed = true;
            recipePreviewStatus((error.message || 'Unable to verify the shared PDF.') + ' Open PDF actions to retry.', true);
        }
    } finally {
        state.pdfBusy = false;
        state.pdfUpdating = false;
        syncPdfSettingsButton(state);
    }
}

// The preview endpoint resolves the saved record before projecting a draft.
// Missing session metadata must never change the meaning of Open PDF.
function usesSavedRecipePdf(state) {
    const {isGuestDemo, viewerUserId} = document.body.dataset;
    return isGuestDemo !== 'true' && Boolean(viewerUserId || window.recipePublication?.signedIn || state.publication);
}

function recipePreviewStatus(message, error = false) {
    const target = document.getElementById('recipePreviewStatus');
    if (!target) return;
    target.textContent = message;
    target.classList.toggle('is-error', error);
    target.setAttribute('role', error ? 'alert' : 'status');
}

function recipePreviewDraft(collected = collectRecipeEditorPayload()) {
    const categories = collectRecipeEditorCategoryValues();
    return {...(recipeEditOriginalSnapshot || {}), ...collected.recipe, ...categories,
        recipe_categories: categories, course: categories.meal_type,
        source_edits: {association: globalThis.recipeSourceEditor?.payload().source_edits.association},
        source_url: globalThis.recipeSourceEditor?.read('document_source_url') ?? collected.recipe.source_url,
        cookbook_name: document.getElementById('recipeEditCookbookField')?.dataset.currentCookbookName || ''};
}

function bindRecipePreviewActionHelp(control, tip, signal, canShow, overInertControl) {
    let timer, held = false, shownByFocus = false;
    function hide() {
        clearTimeout(timer);
        tip.hidden = true;
        shownByFocus = false;
    }
    function show(fromFocus = false) {
        clearTimeout(timer);
        if (!canShow() || !control.getClientRects().length) return;
        shownByFocus = fromFocus;
        tip.hidden = false;
        positionRecipeEditMetadataTooltip(control, tip);
    }
    function leave(event) {
        if (event.pointerType === 'touch' || shownByFocus) return;
        clearTimeout(timer);
        timer = setTimeout(hide, 150);
    }
    control.addEventListener('pointerenter', event => {
        clearTimeout(timer);
        if (event.pointerType !== 'touch' && tip.hidden) timer = setTimeout(show, 350);
    }, {signal});
    control.addEventListener('pointerleave', leave, {signal});
    tip.addEventListener('pointerenter', () => clearTimeout(timer), {signal});
    tip.addEventListener('pointerleave', leave, {signal});
    control.addEventListener('focusin', event => {
        if (event.target.matches(':focus-visible')) show(true);
    }, {signal});
    control.addEventListener('focusout', hide, {signal});

    // A regular tap always performs the action. Only a deliberate hold requests help.
    document.addEventListener('pointerdown', event => {
        held = false;
        hide();
        if (event.pointerType === 'touch' && canShow() &&
            (control.contains(event.target) || overInertControl?.(event))) {
            timer = setTimeout(() => { show(); held = !tip.hidden; }, 500);
        }
    }, {signal, capture:true});
    for (const type of ['pointerup', 'pointercancel']) {
        document.addEventListener(type, event => {
            if (event.pointerType === 'touch') clearTimeout(timer);
        }, {signal, capture:true});
    }
    control.addEventListener('click', event => {
        if (held && event.detail) {
            event.preventDefault();
            event.stopPropagation();
            held = false;
        } else hide();
    }, {signal, capture:true});
    document.addEventListener('keydown', event => {
        if (event.key !== 'Escape' || tip.hidden) return;
        event.preventDefault();
        event.stopPropagation();
        hide();
    }, {capture:true, signal});
    window.addEventListener('resize', hide, {signal});
    document.addEventListener('scroll', hide, {capture:true, signal});
    signal.addEventListener('abort', hide, {once:true});
    return {show, hide};
}

function bindRecipePdfHelp(state, signal) {
    const control = state.page.querySelector('.recipe-pdf-control');
    const tip = state.page.querySelector('#recipePdfHelp');
    return bindRecipePreviewActionHelp(control, tip, signal, () => state.pdfMenu.hidden).hide;
}

function bindRecipePdfMenu(state, signal) {
    const menu = state.pdfMenu = state.page.querySelector('#recipePdfMenu');
    const hideHelp = bindRecipePdfHelp(state, signal);
    const toggle = state.page.querySelector('[data-pdf-menu-toggle]');
    const primary = state.page.querySelector('[data-preview-action="pdf"]');
    const items = () => [...menu.querySelectorAll('button:enabled')].filter(item => !item.closest('[hidden]'));
    function position() {
        if (menu.hidden) return;
        const anchor = toggle.getBoundingClientRect();
        const height = window.visualViewport?.height || innerHeight;
        const below = height - anchor.bottom - 16;
        const above = anchor.top - 16;
        const flip = below < menu.scrollHeight && above > below;
        menu.style.maxHeight = Math.max(0, flip ? above : below) + 'px';
        menu.style.top = (flip ? anchor.top - menu.offsetHeight - 6 : anchor.bottom + 6) + 'px';
        menu.style.left = Math.max(10, anchor.right - menu.offsetWidth) + 'px';
    }
    function close(restore = false) {
        if (menu.hidden) return;
        menu.hidePopover?.();
        menu.hidden = true;
        toggle.setAttribute('aria-expanded', 'false');
        if (restore) {
            toggle.focus({preventScroll:true});
            hideHelp();
        }
    }
    function open(last = false) {
        if (toggle.disabled) return;
        hideHelp();
        menu.hidden = false;
        menu.showPopover?.();
        toggle.setAttribute('aria-expanded', 'true');
        position();
        items().at(last ? -1 : 0)?.focus({preventScroll:true});
    }
    toggle.addEventListener('click', () => menu.hidden ? open() : close(true), {signal});
    toggle.addEventListener('keydown', event => {
        if (!['ArrowDown','ArrowUp'].includes(event.key)) return;
        event.preventDefault();
        open(event.key === 'ArrowUp');
    }, {signal});
    menu.addEventListener('keydown', event => {
        const buttons = items();
        const index = buttons.indexOf(document.activeElement);
        const next = {ArrowDown:(index + 1) % buttons.length, ArrowUp:(index - 1 + buttons.length) % buttons.length,
            Home:0, End:buttons.length - 1}[event.key];
        if (next !== undefined) {
            event.preventDefault();
            buttons[next].focus();
        } else if (event.key === 'Escape' || event.key === 'Tab') {
            if (event.key === 'Escape') event.preventDefault();
            event.stopPropagation();
            close(true);
        }
    }, {signal});
    menu.addEventListener('click', event => {
        if (event.target.closest('button')) close(true);
    }, {signal});
    function dismiss(event) {
        if (!toggle.contains(event.target) && !menu.contains(event.target)) close();
    }
    document.addEventListener('pointerdown', dismiss, {signal});
    document.addEventListener('focusin', dismiss, {signal});
    window.addEventListener('resize', position, {signal});
    window.visualViewport?.addEventListener('resize', position, {signal});
    state.page.querySelector('.recipe-preview-options').addEventListener('scroll', position, {signal});
    primary.addEventListener('keydown', event => {
        if (event.key === 'ArrowDown') {
            event.preventDefault();
            open();
        }
    }, {signal});
    return close;
}

function bindRecipePreviewOptions(content, state) {
    const {page} = state;
    const toolbar = page.querySelector('.recipe-preview-toolbar');
    const toggle = toolbar.querySelector('[data-preview-action="options"]');
    const actions = toolbar.querySelector('.recipe-preview-actions');
    const printHelp = toolbar.querySelector('.recipe-print-help');
    const panel = toolbar.querySelector('.recipe-preview-options');
    const close = panel.querySelector('[data-preview-action="collapse-options"]');
    const bottomNav = document.querySelector('.app-mobile-bottom-nav');
    const compact = window.matchMedia('screen');
    const controller = new AbortController();
    const {signal} = controller;
    const closePdfMenu = bindRecipePdfMenu(state, signal);
    bindPreviewPublication(state, signal);
    state.sourceTrigger = globalThis.recipePreviewSources?.createTrigger(state, signal);
    const isOpen = () => toggle.getAttribute('aria-expanded') === 'true';

    // Leave room for both rows of bottom navigation on small phones and for the keyboard.
    function fitPanel() {
        if (!isOpen()) return;
        const viewport = window.visualViewport;
        const bottom = Math.min(content.getBoundingClientRect().bottom,
            viewport ? viewport.offsetTop + viewport.height : window.innerHeight,
            bottomNav?.getBoundingClientRect().top || Infinity);
        const available = bottom - actions.getBoundingClientRect().bottom - 12;
        panel.style.setProperty('--options-max-height', Math.max(0, available) + 'px');
    }

    function setOpen(open) {
        if (!open) closePdfMenu();
        toggle.setAttribute('aria-expanded', String(open));
        panel.inert = compact.matches && !open;
        panel.hidden = panel.inert;
        if (open) {
            fitPanel();
            panel.scrollTop = 0;
        }
    }

    function collapse() {
        toggle.focus({preventScroll: true});
        setOpen(false);
    }

    function syncLayout() {
        if (compact.matches && panel.contains(document.activeElement)) toggle.focus({preventScroll: true});
        if (!compact.matches && [toggle, close].includes(document.activeElement)) {
            toolbar.querySelector('[data-preview-action="back"]').focus({preventScroll: true});
        }
        setOpen(false);
    }

    toggle.addEventListener('click', event => {
        if (isOpen()) return collapse();
        setOpen(true);
        if (event.detail === 0) close.focus({preventScroll: true});
    }, {signal});
    close.addEventListener('click', collapse, {signal});
    document.addEventListener('keydown', event => {
        if (event.key !== 'Escape' || event.defaultPrevented) return;
        if (isOpen()) {
            event.preventDefault();
            collapse();
        } else if (!printHelp.hidden) {
            event.preventDefault();
            printHelp.querySelector('[data-preview-action="dismiss-print"]').click();
        }
    }, {signal});
    function dismissOutside(event) {
        if (state.pdfMenu.contains(event.target)) return;
        if (isOpen() && !panel.contains(event.target) && !toggle.contains(event.target)) setOpen(false);
        if (!printHelp.hidden && !event.target.closest('.recipe-print-help, [data-preview-action="print"]')) {
            printHelp.hidden = true;
        }
    }
    document.addEventListener('pointerdown', dismissOutside, {signal});
    document.addEventListener('focusin', dismissOutside, {signal});
    compact.addEventListener('change', syncLayout, {signal});
    window.visualViewport?.addEventListener('resize', fitPanel, {signal});
    const resize = new ResizeObserver(fitPanel);
    resize.observe(content);
    if (bottomNav) resize.observe(bottomNav);
    syncLayout();
    return () => {
        controller.abort();
        resize.disconnect();
    };
}

// The editor stays mounted but hidden and inert. Lend Preview the actual menu
// and review dialog so there's one set of listeners, permissions and AI settings.
function bindRecipePreviewAiTools(state) {
    const tools = document.querySelector('.recipe-edit-header-actions .recipe-edit-ai-tools');
    if (!tools) return;
    const {page} = state;
    const content = document.getElementById('appContent');
    const trigger = tools.querySelector('#recipeEditAiToolsButton');
    const review = recipeDescriptionReviewModal();
    const home = document.createComment('AI Tools');
    const reviewHome = document.createComment('Description review');
    closeRecipeEditRowMenus();
    tools.before(home);
    page.querySelector('[data-preview-action="back"]').before(tools);
    if (review) {
        review.before(reviewHome);
        document.body.append(review);
    }
    let settingsDialog, scrollBeforeRequest;
    return {
        hasPendingImage(field) {
            return state.quick?.hasPendingImage(field === 'instructions' ? 'step' : field);
        },
        editableIngredient(row) {
            return state.quick.editableIngredient(row);
        },
        ready() {
            if (state.notesBusy || !state.projectionReady || page.inert) return false;
            ensureRecipeEditorRows();
            if (page.querySelector('.quick-nutrient-editor, .step-inline-editor, #recipeSummaryEditor')) {
                recipePreviewStatus('Finish the current edit before using AI Tools.', true);
                return false;
            }
            return true;
        },
        async settings() {
            const {dialog} = await import('./recipe-preview-edit-controls.js');
            if (integratedRecipePreview !== state) return;
            const controls = [...document.querySelectorAll('.recipe-edit-ai-overwrite-toggle input')];
            settingsDialog = dialog('Advanced AI Settings',
                '<p>Recipe Preview keeps AI changes in your draft until you choose Save Changes.</p>',
                values => {
                    for (const control of controls) control.checked = Boolean(values[control.id]);
                }, form => {
                    for (const control of controls) {
                        const label = control.closest('label').cloneNode(true);
                        label.className = 'quick-check';
                        const input = label.querySelector('input');
                        input.removeAttribute('id');
                        input.name = control.id;
                        input.checked = control.checked;
                        form.querySelector('.quick-fields p').before(label);
                    }
                });
        },
        async apply(change,label) {
            const {startQuickEdit} = await import('./recipe-preview-edit.js');
            if (integratedRecipePreview !== state) return false;
            const top = content.scrollTop;
            // Start the checkpoint before the first accepted change. Further
            // AI actions belong to that same Save Changes / Cancel session.
            if (!state.quick) await startQuickEdit(state, change, label);
            else {
                if (change() === false) return false;
                await state.quick.refresh(label);
            }
            if (integratedRecipePreview !== state || !state.quick) return false;
            content.scrollTop = top;
            return true;
        },
        busy(value) {
            state.aiBusy = value;
            page.inert = value;
            globalThis.recipeEditHistory?.update();
            // The status line above the card can change the browser's scroll anchor.
            if (value) scrollBeforeRequest = content.scrollTop;
            else {
                // The caller restores the toolbar label after this callback.
                // Let it finish unwrapping before restoring the reading position.
                const top = scrollBeforeRequest;
                queueMicrotask(() => {
                    if (integratedRecipePreview === state && !state.aiBusy) content.scrollTop = top;
                });
                if (review?.hidden && document.getElementById('recipeEditAiAnalysisBackdrop')?.hidden) {
                    trigger.focus({preventScroll: true});
                }
            }
        },
        dispose() {
            closeRecipeEditRowMenus();
            settingsDialog?.close();
            closeRecipeDescriptionReview({restoreFocus: false});
            if (review) reviewHome.replaceWith(review);
            home.replaceWith(tools);
        },
    };
}

async function reviewRecipeFoodRules() {
    if (!integratedRecipePreview) await openIntegratedRecipePreview();
    const state = integratedRecipePreview;
    if (!state?.aiTools?.ready()) return;
    state.foodReview?.show();
}

async function openIntegratedRecipePreview({history = true, quick = false, preferences = null, editModule = null, first = null, cover = null} = {}) {
    if (integratedRecipePreview) return;
    const form = document.getElementById('recipeEditForm');
    if (recipeAiGenerationPending) return setRecipeEditStatus('Please wait for AI Tools to finish.', true);
    if (!form || form.dataset.saving === 'true') {
        setRecipeEditStatus('Please wait for the recipe save to finish.', true);
        return;
    }
    const collected = form.pendingRecipeRows
        ? collectRecipePayloadFromFields(form.pendingRecipeRows)
        : collectRecipeEditorPayload();
    // Only the original, unedited response owns this projection. A cache
    // hit, restored draft or subsequent navigation must project its own rows.
    const prepared = first?.recipe && first.recipe === form.pendingRecipeRows ? first.preview : null;
    if (!collected.original_url) return setRecipeEditStatus('Unable to preview recipe: missing recipe URL.', true);
    const page = document.createElement('section');
    page.id = 'recipePreviewPage';
    page.className = 'recipe-preview-page';
    page.setAttribute('aria-label', 'Recipe Preview');
    const content = document.getElementById('appContent');
    const initialOpen = form.closest('.is-loading-preview') !== null;
    const hidden = [...content.children, document.getElementById('recipeEditModal')]
        .filter((node, index, nodes) => node && nodes.indexOf(node) === index)
        .map(node => ({node, hidden: node.hidden, inert: node.inert}));
    const state = integratedRecipePreview = {
        entryCover: prepared ? cover : null,
        url: collected.original_url,
        draft: recipePreviewDraft(collected),
        options: {scale: currentRecipeEditScaleMultiplier(), ...loadRecipePreviewPreferences(), text_size: 'normal', nutrition_mode: 'per_serving'},
        hidden, page, trigger: document.activeElement, title: document.title,
        contentLabel: content.getAttribute('aria-label'), scroll: initialOpen ? 0 : content.scrollTop,
        shellScroll: initialOpen ? 0 : document.querySelector('[data-app-main-shell]')?.scrollTop || 0,
        requestId: 0, model: null,
    };
    hidden.forEach(({node}) => { node.hidden = true; node.inert = true; });
    content.appendChild(page);
    if (window.RecipeMembership && document.getElementById('recipeMembershipTemplate')) {
        state.membershipController = new AbortController();
        window.RecipeMembership.watch(() => queuePreviewMembership(state),
            () => integratedRecipePreview === state && !document.hidden, state.membershipController.signal);
    }
    content.setAttribute('aria-label', 'Recipe preview');
    document.body.classList.add('recipe-preview-active');
    document.title = 'Recipe Preview · AI Pantry';
    if (history) window.history.pushState({recipePreview: true}, '', '#recipe-preview');
    page.innerHTML = `
        <div class="recipe-preview-toolbar">
            <div class="recipe-preview-heading">
                <div class="recipe-save-heading">
                    <nav aria-label="Breadcrumb"><a href="/#currentRecipeUrlLogCard">Recipes</a><span>/</span><span data-preview-breadcrumb></span><span>/</span><strong>Recipe Preview</strong></nav>
                    <div class="recipe-preview-states">
                        <div class="recipe-save-state" data-recipe-save-state role="status"></div>
                        <span class="recipe-pdf-indicator" data-pdf-state hidden role="status" tabindex="0"></span>
                    </div>
                </div>
                <div class="recipe-preview-actions">
                    <button type="button" data-preview-action="back">${recipePreviewIcon('back')}<span class="recipe-preview-action-label">Back to Editor</span></button>
                    <button type="button" data-preview-action="options" aria-label="Preview Options" aria-expanded="false" aria-controls="recipePreviewOptions">${recipePreviewIcon('sliders')}<span class="recipe-preview-action-label">Display</span></button>
                    <div class="recipe-pdf-control" role="group" aria-label="Recipe PDF">
                        <button type="button" data-preview-action="pdf" disabled aria-label="Preview PDF" aria-describedby="recipePdfHelp">${recipePreviewIcon('pdf')}${recipeEditSvgIcon('warning')}<span class="recipe-preview-action-label">Preview PDF</span></button>
                        <button type="button" data-pdf-menu-toggle disabled aria-haspopup="menu" aria-expanded="false" aria-controls="recipePdfMenu" aria-label="PDF actions" aria-describedby="recipePdfHelp">${recipePreviewIcon('chevronUp')}</button>
                    </div>
                    <button type="button" data-preview-action="print" class="is-primary" disabled>${recipePreviewIcon('print')}<span class="recipe-preview-action-label">Print</span></button>
                </div>
                <span class="recipe-pdf-status" role="status" aria-live="polite"></span>
                <div class="recipe-print-help" hidden>
                    <span role="status">No print dialog?</span>
                    <button type="button" data-preview-action="print-pdf" aria-haspopup="dialog">Print via PDF</button>
                    <button type="button" data-preview-action="dismiss-print" aria-label="Dismiss print options">×</button>
                </div>
            </div>
            <div class="recipe-edit-metadata-tooltip" id="recipePdfHelp" role="tooltip" hidden></div>
            <div class="recipe-pdf-menu" id="recipePdfMenu" role="menu" aria-label="Recipe PDF" popover="manual" hidden>
                <div class="recipe-pdf-menu-heading"><strong>Recipe PDF</strong><span data-pdf-summary></span></div>
                <button type="button" role="menuitem" tabindex="-1" data-preview-action="preview-pdf">${recipePreviewIcon('pdf')}Preview current recipe</button>
                <button type="button" role="menuitem" tabindex="-1" data-preview-action="download-pdf" title="Download a copy with the current edits and print settings">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5"/></svg>Download PDF
                </button>
                <div data-shared-actions role="group" aria-label="Shared PDF">
                    <p data-shared-note hidden></p>
                    <button type="button" role="menuitem" tabindex="-1" data-preview-action="open-shared-pdf">${recipePreviewIcon('external')}Open shared PDF</button>
                    <button type="button" role="menuitem" tabindex="-1" data-preview-action="copy-pdf-link">${recipeEditSvgIcon('copy')}Copy PDF link</button>
                    <button type="button" role="menuitem" tabindex="-1" data-preview-action="update-pdf">
                        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9a8.5 8.5 0 0 1 14-3l2 3m0-6v6h-6M20 15a8.5 8.5 0 0 1-14 3l-2-3m0 6v-6h6"/></svg><span>Update shared PDF</span>
                    </button>
                </div>
            </div>
            <div class="recipe-preview-options" id="recipePreviewOptions" role="region" aria-label="Preview Options" inert>
                <div class="recipe-preview-options-heading">
                    <strong>Preview Options</strong>
                    <button type="button" data-preview-action="collapse-options" aria-label="Collapse preview options" title="Collapse preview options">${recipePreviewIcon('chevronUp')}</button>
                </div>
                <strong class="reading-include">Display / Include</strong>
                <div class="recipe-preview-visibility">
                    <label><input type="checkbox" data-preview-option="show_image" checked>Recipe image</label>
                    <label><input type="checkbox" data-preview-option="show_nutrition" checked>Nutrition</label>
                    <label title="Include bundle headings in Detailed view"><input type="checkbox" data-preview-option="print_bundle_info" checked>Print Bundle Info</label>
                    ${RECIPE_PRINT_SUBSTITUTES_CONTROL}
                    <label><input type="checkbox" data-preview-option="print_notes">Print Notes</label>
                    <label><input type="checkbox" data-preview-option="show_favorites_rating" checked>Favorites &amp; Rating</label>
                </div>
                <small id="recipePreviewBundleHelp" hidden>Bundle details are available in Detailed view.</small>
                <div class="reading-adjustments"><div class="recipe-preview-control"><label for="recipePreviewServings">Servings</label><div class="recipe-preview-segment"><button type="button" data-preview-action="less" aria-label="Decrease servings">${recipePreviewIcon('minus')}</button><input id="recipePreviewServings" type="number" min="0.01" step="any" inputmode="decimal" disabled><button type="button" data-preview-action="more" aria-label="Increase servings">${recipePreviewIcon('plus')}</button></div></div>
                <div class="recipe-preview-control"><label class="reading-scale-label" for="recipePreviewScale">Scale</label><div class="recipe-preview-segment" role="group" aria-label="Recipe scale">${[1,2,3].map(scale => `<button type="button" data-preview-scale="${scale}" aria-label="${scale}x" aria-pressed="false">${scale}×</button>`).join('')}<input type="number" id="recipePreviewScale" aria-label="Custom scale multiplier" title="Enter a multiplier · 1× restores original quantities" min="0" max="1000" step="any" inputmode="decimal"></div></div>
                <div class="recipe-preview-control"><span>Text size</span><div class="recipe-preview-segment" role="group" aria-label="Recipe text size">${['smaller','normal','larger'].map((size,index) => `<button type="button" data-preview-size="${size}" aria-label="${size[0].toUpperCase()+size.slice(1)} text" aria-pressed="${size === 'normal'}">${['A−','A','A+'][index]}</button>`).join('')}</div></div></div>
            </div>
        </div>
        <dialog id="recipePreviewMealDialog" aria-label="Add to Meal Plan">
            <form id="recipePreviewMealPanel" class="recipe-preview-meal-panel" hidden></form>
        </dialog>
        <p data-pdf-sync-status class="recipe-preview-status" role="status"></p>
        <p id="recipePreviewStatus" class="recipe-preview-status" role="status" aria-live="polite">Loading recipe preview…</p>
        <article class="recipe-preview-card" aria-label="Recipe" aria-busy="true"></article>
        <section class="recipe-preview-meal-planning" aria-labelledby="recipePreviewMealHeading">
            <div class="recipe-preview-section-heading"><h2 id="recipePreviewMealHeading">Meal Planning</h2>
                <button type="button" data-preview-action="meal-plan" aria-haspopup="dialog" aria-controls="recipePreviewMealDialog">${recipePreviewIcon('calendar')}Add to Meal Plan</button>
                <button type="button" data-preview-action="cooked" aria-haspopup="dialog">I cooked this</button>
                <button type="button" data-preview-action="refresh-meals">Refresh</button>
                <a href="/#mealPlannerPage">View Meal Planner</a></div>
            <p class="recipe-preview-status" data-preview-plans-status role="status" aria-live="polite"></p>
            <div data-preview-planned-meals></div>
        </section>`;
    if (recipeEditorStandalonePageIsActive() && document.body.dataset.isGuestDemo !== 'true'
        && form.querySelector('[data-recipe-edit-save]') && !form.matches('[aria-readonly="true"], [data-read-only="true"]')) {
        const edit = document.createElement('button');
        edit.type = 'button';
        edit.dataset.previewAction = 'edit';
        edit.innerHTML = recipeEditSvgIcon('edit') + '<span class="recipe-preview-action-label">Quick Edit</span>';
        edit.disabled = true;
        page.querySelector('[data-preview-action="back"]').after(edit);
    }
    page.querySelectorAll('.recipe-preview-actions button:not([aria-label])').forEach(button => {
        const label = button.querySelector('.recipe-preview-action-label').textContent;
        button.title ||= label;
        button.setAttribute('aria-label', label);
    });
    if (page.querySelector('[data-preview-action="edit"]')) {
        state.aiTools = bindRecipePreviewAiTools(state);
        globalThis.recipeEditHistory?.openPreview(state);
    }
    import('./recipe-preview-position.js').then(({captureReadingPosition}) => {
        state.captureReading = () => captureReadingPosition(page);
    }).catch(() => {}); // Preserve native scrolling if the optional helper is unavailable.
    state.reading = createRecipeReading(state, content);
    syncRecipePreviewOptions();
    page.querySelector('[data-preview-breadcrumb]').textContent = state.draft.display_name || state.draft.recipe_title || 'Recipe';
    page.addEventListener('click', handleRecipePreviewClick);
    page.addEventListener('click',event => {
        if (!state.historyBusy && !globalThis.recipeEditHistory?.busy) return;
        if (event.target.closest('[data-preview-action="pdf"], [data-preview-action="preview-pdf"]') && !globalThis.recipeEditHistory?.busy) return;
        event.preventDefault();
        event.stopImmediatePropagation();
    },true);
    page.addEventListener('change', handleRecipePreviewChange);
    page.addEventListener('input', event => {
        if (event.target.matches('[data-preview-note-field]')) syncRecipePreviewNotesDraft();
    });
    page.addEventListener('keydown', event => {
        if (state.quick && event.target.matches('#recipePreviewServings, #recipePreviewScale') && event.key === 'Enter' && !event.isComposing) {
            event.preventDefault();
            event.target.blur();
            return;
        }
        const rating = event.target.closest('[data-preview-rating]');
        if (rating && ['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) {
            event.preventDefault();
            const next = event.key === 'Home' ? 1 : event.key === 'End' ? 5
                : Math.max(1, Math.min(5, Number(rating.dataset.previewRating) + (event.key === 'ArrowRight' ? 1 : -1)));
            page.querySelector(`[data-preview-rating="${next}"]`).click();
            page.querySelector(`[data-preview-rating="${next}"]`).focus();
        }
    });
    state.disposeOptions = bindRecipePreviewOptions(content, state);
    syncPdfSettingsButton(state);
    function focusPreview() {
        if (integratedRecipePreview !== state) return;
        if (!initialOpen) {
            content.scrollTop = 0;
            document.querySelector('[data-app-main-shell]')?.scrollTo(0, 0);
        }
        if (document.activeElement === document.body || document.activeElement === state.trigger)
            page.querySelector('[data-preview-action="back"]').focus({preventScroll: true});
    }
    if (!quick && !initialOpen) requestAnimationFrame(focusPreview);
    globalThis.recipeEditGuard?.render();
    state.pdfPreferences = bindRecipePdfPreferences(state, preferences);
    if (state.pdfPreferences) {
        const inputs = page.querySelectorAll('[data-preview-option]');
        inputs.forEach(input => { input.disabled = true; });
        await state.pdfPreferences.sync();
        if (integratedRecipePreview !== state) return;
        syncRecipePreviewOptionControls(state);
    }
    const previewUrl = new URL(location.href);
    let reviewTarget;
    if (previewUrl.searchParams.has('type_review')) {
        try {
            const ref = JSON.parse(previewUrl.searchParams.get('type_review'));
            if (Array.isArray(ref) && ref.length === 3) reviewTarget = ref.map(String);
        } catch { /* A stale review link can still open the recipe. */ }
        if (reviewTarget) {
            quick = true;
            state.options.combine_ingredients = false;
        }
    }
    if (page.querySelector('[data-preview-action="edit"]')) {
        // Only the editable preview gets private profile checks. Share one review
        // throughout preview and Quick Edit, independent of the saved recipe.
        const createFoodReview = window.createRecipePreviewFoodReview
            || (await import('./recipe-preview-review.js')).createFoodReview;
        if (integratedRecipePreview !== state) return;
        state.reviewController = new AbortController();
        state.foodReview = createFoodReview(state, state.reviewController.signal, prepared?.product_session);
    }
    if (quick && state.foodReview) {
        // Render the shopping correction draft once, using the selected preview scale.
        const {startQuickEdit} = await editModule || await import('./recipe-preview-edit.js');
        if (integratedRecipePreview !== state) return;
        await startQuickEdit(state);
        if (integratedRecipePreview === state) void refreshRecipePreviewMeals(state);
    } else {
        const projection = refreshIntegratedRecipePreview({prepared});
        if (initialOpen) requestAnimationFrame(focusPreview);
        if (initialOpen && window.recipeHeaderReady && !previewUrl.searchParams.has('plan_discovery')) {
            // A meal-plan refresh can reflow the card while its photo and
            // checks are painting. A manual refresh or navigation wins.
            window.recipeHeaderReady.then(() => {
                if (integratedRecipePreview === state && !state.mealsAbort) void refreshRecipePreviewMeals(state);
            });
            await projection;
        } else {
            await Promise.all([projection, refreshRecipePreviewMeals(state)]);
        }
    }
    if (reviewTarget && integratedRecipePreview === state) {
        const [requirement,option,component] = reviewTarget;
        const node = [...page.querySelectorAll('[data-preview-requirement-id]')].find(row =>
            row.dataset.previewRequirementId === requirement && row.dataset.previewOptionId === option
            && row.dataset.previewComponent === component);
        if (node) {
            const details = node.closest('details');
            if (details) details.open = true;
            node.scrollIntoView({block:'center'});
            node.querySelector('.recipe-task-text, .recipe-preview-option-text')?.click();
        } else setRecipeEditStatus('This ingredient has changed. Review the current recipe.', true);
        previewUrl.searchParams.delete('type_review');
        window.history.replaceState(window.history.state, '', previewUrl);
    }
    if (previewUrl.searchParams.get("food_review") === "1" && integratedRecipePreview === state && state.projectionReady) {
        previewUrl.searchParams.delete("food_review");
        window.history.replaceState(window.history.state, "", previewUrl);
        state.foodReview?.show();
    }
    if (previewUrl.searchParams.get("plan_discovery") === "1" && integratedRecipePreview === state) {
        previewUrl.searchParams.delete("plan_discovery");
        window.history.replaceState(window.history.state, "", previewUrl);
        openRecipePreviewMealPanel();
    }
}

function closeIntegratedRecipePreview({history = true, replacing = false} = {}) {
    const state = integratedRecipePreview;
    if (!state) return;
    const report = document.getElementById('recipeEditAiAnalysisBackdrop');
    if (globalThis.recipePreviewSources?.dismiss() || state.aiBusy || state.historyBusy || globalThis.recipeEditHistory?.busy
        || (report && !report.hidden && !recipeAiReportEditor.dismiss()) || (state.quick && !state.quick.leave({replacing}))) {
        if (!history && !replacing) window.history.pushState({recipePreview: true}, '', '#recipe-preview');
        return;
    }
    if (report && !report.hidden) closeRecipeEditAiAnalysis({restoreFocus: false});
    state.aiTools?.dispose();
    state.reviewController?.abort();
    state.membershipController?.abort();
    clearTimeout(state.membershipTimer);
    document.querySelector('#recipePreviewCart dialog[open]')?.close();
    document.querySelector('#libraryMealPlan .lp-close')?.click();
    state.historyController?.abort();
    state.pdfPreferences?.dispose();
    state.pdfAbort?.abort();
    clearTimeout(state.pdfNoticeTimer);
    state.disposePrint?.();
    integratedRecipePreview = null;
    globalThis.recipeEditHistory?.update();
    state.abort?.abort();
    state.mealsAbort?.abort();
    state.reading.dispose();
    state.disposeOptions();
    state.hidden.forEach(({node, hidden, inert}) => { node.hidden = hidden; node.inert = inert; });
    state.page.remove();
    // A direct replacement keeps the hidden editor out of layout until the
    // next preview is mounted. Otherwise pushState can lay out both editors.
    if (!replacing) {
        finishRecipeIngredientControls();
        document.body.classList.remove('recipe-preview-active');
        scheduleEditorFoodReview();
    }
    document.title = state.title;
    if (state.contentLabel === null) document.getElementById('appContent').removeAttribute('aria-label');
    else document.getElementById('appContent').setAttribute('aria-label', state.contentLabel);
    if (replacing) return;
    // The column widths could not be measured while loading a direct preview.
    refreshRecipeEditIngredientColumnLayout();
    updateRecipeEditStickyOffsets();
    document.getElementById('appContent').scrollTop = state.scroll;
    document.querySelector('[data-app-main-shell]')?.scrollTo(0, state.shellScroll);
    state.trigger?.focus({preventScroll: true});
    if (history && window.history.state?.recipeEntry) {
        // Direct opens have no previous full editor entry. Keep Back to Editor on this recipe.
        const {recipeEntry, recipePreview, ...rest} = window.history.state;
        window.history.replaceState(rest, '', '#recipe-editor');
    } else if (history && window.history.state?.recipePreview) {
        window.history.back();
    }
}

async function refreshIntegratedRecipePreview({nutritionMode, statusMessage = '', prepared} = {}) {
    const state = integratedRecipePreview;
    if (!state) return;
    // Don't skip a pending full render if a toggle supersedes a scale or draft change.
    const updateNutrition = Boolean(nutritionMode && state.projectionReady);
    state.abort?.abort();
    state.abort = new AbortController();
    const requestId = ++state.requestId;
    const card = state.page.querySelector('.recipe-preview-card');
    let restoreReading, revealChoice;
    card.toggleAttribute('data-nutrition-update', updateNutrition);
    card.setAttribute('aria-busy', 'true');
    globalThis.recipeEditHistory?.update();
    if (!updateNutrition) {
        state.projectionReady = false;
        syncPreviewMembership(state);
        state.page.querySelectorAll('#recipeEditAiToolsButton, .recipe-pdf-control button, [data-preview-action="print"], [data-preview-action="shopping"], [data-preview-action="edit"]').forEach(button => { button.disabled = true; });
    }
    try {
        // Keep the displayed mode and print options consistent until this request wins.
        const payload = recipePreviewRequest(state);
        if (!state.pdfInitialized) payload.use_saved_pdf_settings = true;
        if (state.foodReview && !updateNutrition) {
            state.foodReview.beforeProjection();
            payload.include_food_review = true;
            payload.product_session = state.foodReview.productSession;
        }
        if (nutritionMode) payload.options.nutrition_mode = nutritionMode;
        let data = prepared;
        if (!data?.ok || data.product_session !== payload.product_session
            || (!data.pdf_publication?.settings && data.options?.scale !== state.options.scale)) {
            const response = await fetch('/api/recipe_preview', {method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(payload), signal: state.abort.signal});
            data = await response.json();
            if (!response.ok || !data.ok) throw new Error(data.error || 'Unable to load recipe preview.');
        } else {
            // Durations use the same localized, normalized fields as Quick Edit.
            for (const key of ['prep_time', 'cook_time', 'inactive_time', 'total_time']) data.recipe[key] = state.draft[key];
        }
        if (integratedRecipePreview !== state || requestId !== state.requestId) return;
        // A new inline edit started while the toggle was in flight. Keep its input and basis.
        if (updateNutrition && card.querySelector('.quick-nutrient-editor')) return;
        applyNutritionGroups(data.recipe.nutrition_summary, state.draft.nutrition);
        if (nutritionMode) state.options.nutrition_mode = data.recipe.nutrition_mode;
        if (updateNutrition) {
            syncRecipePreviewNutrition(state, data.recipe);
            syncPdfSettingsButton(state);
            return;
        }
        // Measure the current view only after the winning request arrives. The
        // reader may have kept scrolling during a save or preview request.
        restoreReading = state.beginQuickRender?.() || (state.model && state.captureReading?.());
        state.model = data.recipe;
        if (!data.pendingReview) state.foodReview?.receive(data.food_review);
        state.publication = data.pdf_publication;
        const job = state.publication?.job;
        if (state.pdfJob?.url !== state.url) state.pdfJob = null;
        if (job && job.id === state.pdfFinished && !state.pdfJob &&
                state.finalPublication?.edit_revision === state.publication.edit_revision) {
            // A refresh begun during the upload returned after its terminal event.
            state.publication = {...state.publication, ...state.finalPublication, job:null};
        } else if (job && (!state.pdfJob || job.created >= state.pdfJob.created)) {
            state.pdfJob = job;
            window.recipePublication.watch(job.id);
        }
        if (state.publication?.settings) {
            if (!state.pdfInitialized) Object.assign(state.options, data.options);
            state.pdfPreferences?.dispose();
            state.pdfPreferences = null;
        }
        state.pdfInitialized = true;
        state.pdfDraftChanges = state.publication?.settings_revision ? pdfDraftDifferences(state) : [];
        setPreviewPdfLink(state, state.publication?.public_url);
        state.selections = data.ingredient_option_selections;
        state.reading.loadRelated();
        state.projectionReady = true;
        if (data.pendingReview) void state.foodReview.recheck(false, data.pendingReview);
        const nutritionFocus = document.activeElement?.dataset.previewNutritionMode;
        const choiceFocus = document.activeElement?.matches('[data-preview-choice-option]') ? {requirement: document.activeElement.dataset.previewRequirement, option: document.activeElement.value} : null;
        revealChoice = renderIntegratedRecipePreview(state);
        if (nutritionFocus) state.page.querySelector(`[data-preview-nutrition-mode="${nutritionFocus}"]`)?.focus({preventScroll: true});
        if (choiceFocus) [...state.page.querySelectorAll('[data-preview-choice-option]')].find(node => node.dataset.previewRequirement === choiceFocus.requirement && node.value === choiceFocus.option)?.focus({preventScroll: true});
        recipePreviewStatus(statusMessage);
        state.page.querySelector('[data-preview-action="print"]').disabled = false;
        state.page.querySelector('[data-preview-action="shopping"]').disabled = Boolean(state.shoppingBusy);
        state.page.querySelectorAll('#recipeEditAiToolsButton, [data-preview-action="edit"]').forEach(button => { button.disabled = false; });
    } catch (error) {
        if (error.name === 'AbortError' || integratedRecipePreview !== state || requestId !== state.requestId) return;
        if (updateNutrition) {
            card.querySelector('.recipe-preview-nutrition-yield').textContent = 'Could not update nutrition. Please try again.';
        } else {
            restoreReading ??= state.beginQuickRender?.();
            state.foodReview?.failedProjection();
            recipePreviewStatus(error.message, true);
        }
    } finally {
        if (integratedRecipePreview === state && requestId === state.requestId) {
            card.setAttribute('aria-busy', 'false');
            globalThis.recipeEditHistory?.update();
            card.removeAttribute('data-nutrition-update');
            restoreReading?.();
            revealChoice?.();
        }
    }
}

function syncRecipePreviewNutrition(state, recipe) {
    // Notes, bundle choices and other preview state may have changed since the request.
    const model = state.model;
    for (const key of Object.keys(recipe)) {
        if (key === 'nutrition' || key.startsWith('nutrition_')) model[key] = recipe[key];
    }
    // Keep the focused toggle, live region and everything above the reader's position mounted.
    const section = state.page.querySelector('[data-preview-nutrition]');
    for (const button of section.querySelectorAll('[data-preview-nutrition-mode]')) {
        const mode = button.dataset.previewNutritionMode;
        button.setAttribute('aria-pressed', String(mode === model.nutrition_mode));
        button.disabled = !model.nutrition_modes.includes(mode);
    }
    section.querySelector('.recipe-preview-nutrition-yield').textContent = model.nutrition_context;
    const values = section.querySelector('[data-preview-nutrition-values]');
    values.innerHTML = recipePreviewNutritionHtml(model, Boolean(state.quick));
    state.quick?.decorateNutritionValues(values);
    state.reading.nutrients();
}

// Use the server's suggested groups unless the author picked a category.
// Category overrides travel with the normal nutrition row metadata.
const recipeNutritionGroups = ['Fats & cholesterol', 'Carbohydrate details', 'Vitamins & minerals', 'Other nutrients'];
function applyNutritionGroups(summary, rows) {
    if (!summary || !Array.isArray(rows)) return;
    const groups = new Map(recipeNutritionGroups.map(label => [label, []]));
    const custom = new Map(rows.filter(row => groups.has(row.nutrition_group)).map(row => [row.key, row.nutrition_group]));
    if (!custom.size) return;
    for (const group of summary.groups) {
        for (const row of group.rows) groups.get(custom.get(row.key) || group.label).push(row);
    }
    summary.groups = [...groups].filter(([,items]) => items.length).map(([label,rows]) => ({label,rows}));
}

// A newly created group needs Detailed view, but the user's saved Combined
// preference still applies to exports and after leaving Quick Edit.
function recipePreviewCombined(state) {
    return state.options.combine_ingredients && !state.quick?.detailedForChoice && !state.foodReview?.detailed;
}

function renderIntegratedRecipePreview(state) {
    if (state.pendingUnitDisplay && !state.quick) {
        delete state.pendingUnitDisplay;
        refreshIntegratedRecipePreview();
    }
    const r = state.model;
    // The same panel is reattached to the new card. Keep keyboard users on
    // their current control when a step or manual entry refreshes the draft.
    const adjustmentFocus = document.activeElement?.closest('.reading-adjustments') && document.activeElement;
    const notesOpen = state.page.querySelector('[data-preview-notes]')?.open;
    // Browser Save as PDF uses the document title as its suggested filename.
    document.title = `${r.title.replace(/[<>:"/\\|?*]/g, '') || 'Recipe'} - AI Pantry`;
    rememberRecipePreviewChoices(state);
    const revealChoice = state.quick?.prepareChoiceReveal();
    const favorite = document.getElementById('recipeEditFavoriteButton')?.getAttribute('aria-pressed') === 'true';
    const display = r.card_image_url ? {...r, image_url: r.card_image_url} : r;
    state.page.querySelector('.recipe-preview-card').innerHTML = recipePreviewCardHtml(display, {
        restaurant: globalThis.recipePreviewSources?.restaurantName(),
        url: state.url, notesOpen, expandedChoices: state.expandedChoices, favorite, rating: currentRecipeRating(),
        combined: recipePreviewCombined(state),
        recipeNotes: state.draft.recipe_notes, notesBusy: state.notesBusy, editing: Boolean(state.quick),
    });
    // Keep the preference outside the replaceable list and the shared PDF renderer.
    if (r.ingredient_groups?.some(group => group.is_choice)) {
        state.page.querySelector('.recipe-preview-ingredients').insertAdjacentHTML('beforeend',
            `<div class="recipe-preview-ingredient-footer">${RECIPE_PRINT_SUBSTITUTES_CONTROL}</div>`);
    }
    state.reading.layout();
    const input = state.page.querySelector('#recipePreviewServings');
    // Changing a scaled serving count adjusts the preview, never the saved yield.
    const editingYield = state.quick && state.options.scale === 1;
    const base = recipeEditServingsParts(r.base_servings).number;
    const servings = editingYield ? base : recipeEditServingsParts(r.servings).number;
    input.min = editingYield ? '1' : '0.01';
    input.value = Number.isFinite(servings) ? servings : '';
    input.disabled = !editingYield && !(base > 0);
    input.title = input.disabled ? 'Set the base servings in Recipe Information to adjust servings.' : '';
    state.page.querySelector('[data-preview-action="less"]').disabled = input.disabled || (editingYield && !(base > 1));
    state.page.querySelector('[data-preview-action="more"]').disabled = input.disabled;
    let image = state.page.querySelector('[data-preview-image] img');
    if (image) {
        // Keep the predecoded image when the projection confirms the same
        // private URL. The renderer supplies the current recipe's alt text.
        if (state.entryCover?.src === image.src && state.entryCover.naturalWidth) {
            state.entryCover.alt = image.alt;
            image.replaceWith(state.entryCover);
            image = state.entryCover;
        }
        state.entryCover = null;
        if (r.card_image_url) image.dataset.fullSrc = r.image_url;
        function recoverCover() {
            if (r.card_image_url && image.getAttribute('src') === r.card_image_url) {
                image.src = r.image_url;
            } else if (image.complete && !image.naturalWidth) image.hidden = true;
        }
        image.addEventListener('error', recoverCover);
        if (image.complete && !image.naturalWidth) recoverCover();
    }
    updateSharedRatingControl(state.page.querySelector('[data-shared-rating-control]'), currentRecipeRating());
    setRecipeFavoriteButtonState(state.page.querySelector('[data-recipe-favorite]'), favorite);
    syncRecipePreviewOptions();
    if (state.quick) state.quick.decorate();
    else state.foodReview?.decorate(state.page.querySelector('.recipe-preview-ingredients'));
    globalThis.recipePreviewSources?.decorate(state);
    syncPreviewMembership(state);
    state.reading.finish();
    adjustmentFocus?.focus({preventScroll:true});
    bindRecipePreviewChecklist(state.page, state);
    return revealChoice;
}

// Reuse the selected list, including its task keys and Quick Edit handlers.
// Native details hides everything except its summary while collapsed.
function syncRecipePreviewBundle(details) {
    details.querySelector('summary')?.setAttribute('aria-expanded', String(details.open));
    // Only Quick Edit moves the checklist into its full option editor.
    const option = details.querySelector('.recipe-preview-choice-option[data-selected="true"]');
    if (!option) return;
    const group = details.parentElement;
    if (details.open) {
        const list = group.querySelector(':scope > ul');
        if (list) option.insertBefore(list, option.querySelector(':scope > .quick-action'));
    } else {
        const list = option.querySelector(':scope > ul');
        if (list) details.after(list);
    }
}

function bindRecipePreviewChecklist(page, state) {
    for (const details of page.querySelectorAll('details[data-preview-choice]')) {
        details.addEventListener('toggle', () => syncRecipePreviewBundle(details));
        details.addEventListener('keydown', event => {
            const summary = details.querySelector('summary');
            if (event.key === 'Escape' && details.open) {
                event.preventDefault();
                event.stopPropagation();
                details.open = false;
                summary.focus({preventScroll:true});
            } else if (event.target === summary && event.key === 'ArrowDown' && state.quick) {
                event.preventDefault();
                details.open = true;
                details.querySelector('[data-preview-choice-option]:not(:checked)')?.focus({preventScroll:true});
            } else if (!state.quick && (event.target === summary || event.target.matches('[data-preview-swap]'))
                && ['ArrowDown', 'ArrowUp'].includes(event.key)) {
                event.preventDefault();
                details.open = true;
                const choices = [...details.querySelectorAll('[data-preview-swap]')].filter(b => b.getClientRects().length);
                const index = choices.indexOf(event.target);
                const next = event.key === 'ArrowDown' ? index + 1 : index < 0 ? choices.length - 1 : index - 1;
                (choices[next] || summary).focus();
            }
        });
        syncRecipePreviewBundle(details);
    }
    for (const total of page.querySelectorAll('details[data-preview-total]')) {
        total.open = Boolean(state.expandedTotals?.has(total.querySelector('[data-task-key]').dataset.taskKey));
    }
    bindRecipeTaskChecks();
    syncRecipePreviewTotalChecks(page);
}

function rememberRecipePreviewChoices(state) {
    if (state.page.querySelector('[data-ingredient-view="combined"][aria-pressed="true"]')) {
        // A quantity edit changes the displayed total. Track its first source instead.
        state.expandedTotals = new Set([...state.page.querySelectorAll('details[data-preview-total][open]')]
            .map(node => node.querySelector('[data-task-key]').dataset.taskKey));
        return;
    }
    state.expandedChoices = new Set([...state.page.querySelectorAll('details[data-preview-choice][open]')]
        .map(node => node.dataset.previewChoice));
}

function syncRecipePreviewIngredientView(state) {
    if (!state.projectionReady || !state.model?.combined_ingredients) return;
    const combined = recipePreviewCombined(state);
    const section = state.page.querySelector('.recipe-preview-ingredients');
    const toggle = section?.querySelector('[data-ingredient-view="combined"]');
    if (!toggle || toggle.getAttribute('aria-pressed') === String(combined)) return;

    // Swap only the list so the toggle, scroll container and other sections stay mounted.
    const restore = state.beginQuickRender?.();
    rememberRecipePreviewChoices(state);
    for (const button of section.querySelectorAll('[data-ingredient-view]')) {
        button.setAttribute('aria-pressed', (button.dataset.ingredientView === 'combined') === combined);
    }
    section.querySelector(':scope > ul').innerHTML = recipePreviewIngredientsHtml(
        state.model, state.url, state.expandedChoices, combined, Boolean(state.quick));
    if (state.quick) state.quick.decorateIngredients(section);
    else state.foodReview?.decorate(section);
    state.reading.counts();
    bindRecipePreviewChecklist(section, state);
    restore?.();
}

function syncRecipePreviewNotesDraft() {
    const state = integratedRecipePreview;
    if (!state) return;
    ensureRecipeEditorRows();
    const sections = [...state.page.querySelectorAll('[data-preview-note-row]')].map(row => ({
        heading: row.querySelector('[data-preview-note-field="heading"]').value.trim(),
        items: normalizeRecipeNoteItemsForEditor(row.querySelector('[data-preview-note-field="items"]').value),
    }));
    state.draft.recipe_notes = sections;
    replaceRecipeEditorRecipeNotes(sections);
    syncPdfSettingsButton(state);
    if (state.historyController) globalThis.recipeEditHistory?.record();
    state.page.querySelector('[data-preview-notes-status]').textContent = 'Unsaved notes. Print uses the last saved notes.';
}

async function saveRecipePreviewNotes() {
    const state = integratedRecipePreview;
    if (!state || state.notesBusy) return;
    syncRecipePreviewNotesDraft();
    state.notesBusy = true;
    globalThis.recipeEditHistory?.update();
    state.page.querySelector('[data-preview-notes] fieldset').disabled = true;
    state.page.querySelector('[data-preview-notes-status]').textContent = 'Saving notes…';
    try {
        const response = await fetch('/api/recipe/notes', {method: 'PATCH', headers: {'Content-Type':'application/json'},
            body: JSON.stringify({url: state.url, recipe_notes: state.draft.recipe_notes, expected_notes: state.model.saved_recipe_notes})});
        const data = await response.json();
        if (!response.ok || !data.ok) throw new Error(data.error || 'Unable to save recipe notes.');
        // Update the mounted editor even if the reader returned there during the request.
        if (recipeEditorCurrentUrl() === state.url) {
            replaceRecipeEditorRecipeNotes(data.recipe_notes);
            if (recipeEditOriginalSnapshot) recipeEditOriginalSnapshot.recipe_notes = normalizeRecipeNoteSectionsSnapshot(data.recipe_notes);
            rememberRecipeEditorFieldsAsSaved(document.getElementById('recipeEditForm'), ['recipe_notes']);
            updateRecipeEditorDirtyState();
        }
        state.draft.recipe_notes = data.recipe_notes;
        state.model.saved_recipe_notes = data.recipe_notes;
        if (integratedRecipePreview === state) {
            state.notesBusy = false;
            await refreshIntegratedRecipePreview();
            state.page.querySelector('[data-preview-notes-status]').textContent = 'Notes saved.';
        }
    } catch (error) {
        if (integratedRecipePreview === state) state.page.querySelector('[data-preview-notes-status]').textContent = error.message;
    } finally {
        state.notesBusy = false;
        globalThis.recipeEditHistory?.update();
        if (integratedRecipePreview === state) state.page.querySelector('[data-preview-notes] fieldset').disabled = false;
    }
}

function recipePreviewPlanDate(value) {
    return new Date(`${value}T12:00:00`).toLocaleDateString(undefined, {weekday:'short', year:'numeric', month:'short', day:'numeric'});
}

function recipePreviewToday() {
    const date = new Date();
    return `${date.getFullYear()}-${String(date.getMonth()+1).padStart(2,'0')}-${String(date.getDate()).padStart(2,'0')}`;
}

function recipePreviewPlannedMealHtml(meal) {
    const esc = escapeHtml, mealName = meal.meal_type[0].toUpperCase() + meal.meal_type.slice(1);
    return `<li><div class="recipe-preview-planned-meal-summary"><strong><time datetime="${escapeAttribute(meal.date)}">${esc(recipePreviewPlanDate(meal.date))}</time> · ${esc(mealName)}</strong>
        <span>${meal.planned_servings ? `${esc(String(meal.planned_servings))} servings` : 'Servings not set'}</span>
        ${meal.batch_id?'':`<button type="button" data-pb="cook" data-ref="meal:${escapeAttribute(meal.id)}">I cooked this</button>`}
        <a href="/?meal_week=${encodeURIComponent(meal.date)}#mealPlannerPage">View in Meal Planner</a></div>
        ${recipePreviewFamilyPortionsHtml(meal)}
        ${meal.prep_notes ? `<p class="recipe-preview-prep-notes"><strong>Meal-prep notes</strong>${esc(meal.prep_notes)}</p>` : ''}</li>`;
}

function recipePreviewFamilyPortionsHtml(meal) {
    if (!meal.member_portions?.length) return '';
    return `<details class="recipe-preview-family-portions"><summary>Family portions (${meal.member_portions.length})</summary><ul>${meal.member_portions.map(member => `<li><span>${escapeHtml(member.name || member.name_snapshot || 'Family member')}</span><span>${escapeHtml(String(member.servings))} ${Number(member.servings) === 1 ? 'serving' : 'servings'}</span></li>`).join('')}</ul></details>`;
}

function recipePreviewMealPlansHtml(result) {
    const esc = escapeHtml, batches = result.batches || [], meals = result.meals || [];
    const grouped = new Set(batches.map(batch => batch.id));
    const singleMeals = meals.filter(meal => !grouped.has(meal.batch_id));
    if (!batches.length && !meals.length) return '<p class="recipe-preview-empty">This recipe has no planned meals yet. Use Add to Meal Plan to choose dates, meals, and portions.</p>';
    const plans = batches.map(batch => {
        const allocations = batch.allocations || meals.filter(meal => meal.batch_id === batch.id);
        const steps = [...(batch.prep_steps || [])].sort((a, b) => a.date.localeCompare(b.date));
        return `<section class="recipe-preview-batch" aria-label="Meal prep batch">
            <div class="recipe-preview-section-heading"><h3>Meal prep · ${esc(String(batch.batch_servings))} servings</h3>
                <button type="button" data-pb="cook" data-ref="batch:${escapeAttribute(batch.id)}">I cooked this batch</button>
                <button type="button" data-preview-action="remove-batch" data-batch-id="${escapeAttribute(batch.id)}">Remove plan</button></div>
            <p class="recipe-preview-batch-balance">${esc(String(batch.allocated_servings))} servings planned · ${esc(String(batch.remaining_servings))} unassigned</p>
            ${batch.member_totals?.length ? `<p class="recipe-preview-batch-balance">${batch.member_totals.map(member => `${esc(member.name || member.name_snapshot || 'Family member')}: ${esc(String(member.servings))} servings`).join(' · ')}</p>` : ''}
            ${batch.prep_notes ? `<p class="recipe-preview-prep-notes"><strong>Batch prep notes</strong>${esc(batch.prep_notes)}</p>` : ''}
            <div class="recipe-preview-batch-columns"><div><h4>Prep timeline</h4>
                ${steps.length ? `<ul class="recipe-preview-prep-timeline">${steps.map(step => `<li class="${step.completed ? 'is-complete' : ''}">
                    <label><input type="checkbox" data-preview-prep-check data-batch-id="${escapeAttribute(batch.id)}" data-step-id="${escapeAttribute(step.id)}" ${step.completed ? 'checked' : ''}>
                    <span><time datetime="${escapeAttribute(step.date)}">${esc(recipePreviewPlanDate(step.date))}</time><span class="recipe-preview-prep-instruction">${esc(step.instruction)}</span></span></label>
                    <a href="/?meal_week=${encodeURIComponent(step.date)}#mealPlannerPage">View day</a></li>`).join('')}</ul>` : '<p class="recipe-preview-empty">No prep steps scheduled.</p>'}</div>
                <div><h4>Eating dates</h4>${allocations.length ? `<ul class="recipe-preview-planned-meals">${allocations.map(recipePreviewPlannedMealHtml).join('')}</ul>` : '<p class="recipe-preview-empty">No eating dates remain in this plan.</p>'}</div></div></section>`;
    }).join('');
    return plans + (singleMeals.length ? `${batches.length ? '<h3>Other scheduled meals</h3>' : ''}<ul class="recipe-preview-planned-meals">${singleMeals.map(recipePreviewPlannedMealHtml).join('')}</ul>` : '');
}

async function toggleRecipePreviewPrepStep(input) {
    const state = integratedRecipePreview, completed = input.checked;
    if (!state || input.disabled) return;
    input.disabled = true;
    const status = state.page.querySelector('[data-preview-plans-status]');
    try {
        const response = await fetch(`/api/meal-plan/batches/${encodeURIComponent(input.dataset.batchId)}/prep-steps/${encodeURIComponent(input.dataset.stepId)}`, {
            method:'PATCH', headers:{'Content-Type':'application/json'}, body:JSON.stringify({completed})});
        const result = await response.json();
        if (!response.ok || !result.ok) throw new Error(result.error || 'Unable to save this prep step.');
        if (integratedRecipePreview !== state) {
            if (typeof refreshMealPlannerWorkspace === 'function') await refreshMealPlannerWorkspace();
            return;
        }
        // A Refresh may have replaced the clicked row while its save was pending.
        // Cancel any older read and update the currently mounted checkbox.
        state.mealsAbort?.abort();
        state.page.querySelectorAll('[data-preview-prep-check]').forEach(current => {
            if (current.dataset.batchId === input.dataset.batchId && current.dataset.stepId === input.dataset.stepId) {
                current.checked = completed;
                current.closest('li').classList.toggle('is-complete', completed);
            }
        });
        status.textContent = completed ? 'Prep step completed.' : 'Prep step reopened.';
        if (typeof refreshMealPlannerWorkspace === 'function') await refreshMealPlannerWorkspace();
    } catch (error) { input.checked = !completed; status.textContent = error.message; }
    finally { input.disabled = false; }
}

async function removeRecipePreviewBatch(button) {
    const state = integratedRecipePreview;
    if (!state || button.disabled || !window.confirm('Remove this meal prep plan, its prep steps, and all its scheduled meals?')) return;
    button.disabled = true;
    try {
        const response = await fetch(`/api/meal-plan/batches/${encodeURIComponent(button.dataset.batchId)}`, {method:'DELETE'});
        const result = await response.json();
        if (!response.ok || !result.ok) throw new Error(result.error || 'Unable to remove this plan.');
        if (integratedRecipePreview === state) await refreshRecipePreviewMeals(state);
        if (typeof refreshMealPlannerWorkspace === 'function') await refreshMealPlannerWorkspace();
    } catch (error) { state.page.querySelector('[data-preview-plans-status]').textContent = error.message; }
    finally { button.disabled = false; }
}

function openRecipePreviewMealPanel(selection, opener) {
    const state = integratedRecipePreview;
    if (!state?.projectionReady || selection === false) return;
    const dialog = state.page.querySelector('#recipePreviewMealDialog');
    if (dialog.open) return;
    state.mealOpener = opener;
    if (!state.mealPanel) {
        const form = dialog.querySelector('form');
        const dismiss = () => form.querySelector('[data-schedule-action="cancel"]')?.click();
        dialog.addEventListener('cancel', event => {
            event.preventDefault();
            dismiss();
        });
        dialog.addEventListener('click', event => {
            if (event.target !== dialog) return;
            const rect = dialog.getBoundingClientRect();
            if (event.clientX < rect.left || event.clientX > rect.right ||
                event.clientY < rect.top || event.clientY > rect.bottom) dismiss();
        });
        const thumbnail = new Image();
        thumbnail.alt = '';
        state.mealPanel = new MealPlanPanel(form, {
            recipePreview: true,
            today: recipePreviewToday(),
            servings: selection?.servings || recipeEditServingsParts(state.model.servings).number || 1,
            title: state.model.title,
            onRender: panel => {
                const heading = form.querySelector('.meal-schedule-heading');
                // Typing a portion updates totals without replacing the controls.
                if (heading.querySelector('img, svg')) return;
                const photo = state.page.querySelector('[data-preview-image]:not([hidden]) > img:not([hidden])');
                if (photo?.naturalWidth) {
                    if (thumbnail.src !== photo.src) thumbnail.src = photo.src;
                    heading.prepend(thumbnail);
                } else heading.insertAdjacentHTML('afterbegin',recipePreviewIcon('calendar'));
                for (const [section, icon] of [['members','creator'], ['notes','note'], ['prep','list']]) {
                    form.querySelector(`[data-schedule-section="${section}"] > summary`)
                        .insertAdjacentHTML('afterbegin', recipePreviewIcon(icon));
                }
                if (panel.ui.error) form.scrollTop = form.scrollHeight;
            },
            getContext: () => integratedRecipePreview === state && state.projectionReady
                ? {recipe_url:state.url, ingredient_option_selections:state.selections} : null,
            onCancel: () => {
                dialog.close();
                state.mealOpener?.focus({preventScroll:true});
            },
            onMembersChanged: async () => {
                if (integratedRecipePreview === state) await refreshRecipePreviewMeals(state);
                if (typeof refreshMealPlannerWorkspace === 'function') await refreshMealPlannerWorkspace();
            },
            onSaved: async (result, date) => {
                dialog.close();
                state.mealSelection = null;
                if (integratedRecipePreview === state) {
                    const trigger = state.mealOpener;
                    state.planSaving = true;
                    syncPreviewMembership(state);
                    await refreshRecipePreviewMeals(state);
                    state.planSaving = false;
                    if (integratedRecipePreview !== state) return;
                    syncPreviewMembership(state);
                    if (trigger) {
                        if (document.activeElement === document.body) trigger.focus({preventScroll:true});
                        const path = '/meal-planner?meal_week=' + date;
                        if (window.workspaceHistory?.mealPlanned) {
                            window.workspaceHistory.mealPlanned('Added recipe to your meal plan',
                                window.withCanonicalViewerUserId?.(path) || path, result.marker);
                        } else recipePreviewStatus('Meal plan saved.');
                    } else {
                        const section = state.page.querySelector('.recipe-preview-meal-planning');
                        section.scrollIntoView({block:'start'});
                        section.querySelector('[data-preview-action="meal-plan"]').focus({preventScroll:true});
                    }
                }
                if (typeof refreshMealPlannerWorkspace === 'function') {
                    try { await refreshMealPlannerWorkspace({date}); }
                    catch {
                        if (integratedRecipePreview === state) recipePreviewStatus('Meal plan saved. Reload to see the updated schedule.', true);
                    }
                }
            },
        });
    }
    const panel = state.mealPanel;
    panel.options.title = state.model.title;
    // Reopening the same schedule should retain any additional meals or family allocations.
    const previous = state.mealSelection;
    if (selection && panel.form.hidden && !panel.ui.busy &&
        (!previous || Object.keys(selection).some(key => selection[key] !== previous[key]))) {
        state.mealSelection = selection;
        panel.options.servings = selection.servings;
        panel.clearEdit();
        MealPlanSchedule.setSingleDate(panel.draft, selection.date);
        MealPlanSchedule.setMeals(panel.draft, [selection.meal]);
        panel.render();
    }
    dialog.showModal();
    return panel.open();
}

// Membership belongs to the viewer and the saved recipe. Keep it out of the
// editable projection, scaled ingredient quantities and shared PDF renderer.
function previewMembershipRow(state) {
    return {...state.membership, preview:true, name:state.model.title,
        image:state.model.card_image_url || state.model.image_url,
        quantity:state.membership.cart?.quantity || 1, ingredients:state.model.ingredient_groups};
}

function syncPreviewMembership(state) {
    if (!state.membershipController || !state.model) return;
    let group = state.page.querySelector('.recipe-membership');
    if (!group) {
        group = document.getElementById('recipeMembershipTemplate').content.firstElementChild.cloneNode(true);
        state.page.querySelector('.recipe-preview-rating')?.after(group);
    }
    const notice = group.querySelector('.rl-membership-status');
    const retry = notice.querySelector('button');
    const plan = group.querySelector('.rl-scheduled');
    const cart = group.querySelector('.rl-cart');
    const ready = state.membership?.url === state.url && !state.accountChanged;
    if (!ready || state.membership.cart.direct || state.membership.cart.planned) {
        group.querySelector('[role="alert"]').hidden = true;
    }
    notice.hidden = ready;
    plan.hidden = cart.hidden = !ready;
    if (!ready) {
        const failed = state.membershipError === state.url;
        notice.querySelector('span').textContent = state.accountChanged ? 'Account changed. Reload this recipe.' :
            failed ? 'Couldn’t check meal plan and cart.' : 'Checking meal plan and cart…';
        retry.hidden = state.accountChanged || !failed;
        if (state.membership && !state.accountChanged) queuePreviewMembership(state);
        return;
    }
    window.RecipeMembership.bind(group, previewMembershipRow(state));
    if (state.shoppingBusy && !cart.classList.contains('in-cart')) cart.querySelector('span').textContent = 'Adding…';
    for (const [button, busy] of [[plan, state.planSaving], [cart, state.shoppingBusy]]) {
        button.disabled = !state.projectionReady || !!busy;
        button.setAttribute('aria-busy', String(!!busy));
    }
}

function queuePreviewMembership(state) {
    if (!state?.membershipController || integratedRecipePreview !== state || state.accountChanged) return;
    clearTimeout(state.membershipTimer);
    state.membershipTimer = setTimeout(() => refreshRecipePreviewMeals(state, true), 75);
}

async function refreshRecipePreviewMeals(state = integratedRecipePreview, background = false) {
    if (!state) return;
    clearTimeout(state.membershipTimer);
    state.mealsAbort?.abort();
    const abort = state.mealsAbort = new AbortController();
    const status = state.page.querySelector('[data-preview-plans-status]');
    const url = state.url;
    if (state.membershipError === url) {
        state.membershipError = null;
        syncPreviewMembership(state);
    }
    if (!background) status.textContent = 'Loading planned meals…';
    try {
        const params = new URLSearchParams({recipe_url:url});
        if (state.membershipController) {
            window.syncAppLocalCalendarDate?.();
            params.set('membership', '1');
        }
        const path = '/api/meal-plan?' + params;
        const response = await fetch(window.withCanonicalViewerUserId?.(path) || path,
            {signal: abort.signal, cache:'no-store'});
        const result = await response.json();
        if (integratedRecipePreview !== state || abort.signal.aborted || state.url !== url) return;
        if (!response.ok || !result.ok) throw new Error(result.error || 'Unable to load planned meals. Use Refresh to try again.');
        if (state.membershipController && (typeof result.cart?.direct !== 'boolean' ||
            typeof result.cart?.planned !== 'boolean' ||
            (result.meal_plan !== null && !result.meal_plan?.next_occurrence))) {
            throw new Error('Unable to verify recipe status. Try again.');
        }
        const html = recipePreviewMealPlansHtml(result);
        const membership = {url, cart:result.cart, meal_plan:result.meal_plan};
        if (background && !status.textContent && state.plannedHtml === html &&
            JSON.stringify(state.membership) === JSON.stringify(membership)) return;
        const restore = state.captureReading?.();
        if (!background || state.plannedHtml !== html) {
            state.page.querySelector('[data-preview-planned-meals]').innerHTML = html;
            state.plannedHtml = html;
        }
        state.membership = membership;
        syncPreviewMembership(state);
        status.textContent = '';
        restore?.();
    } catch (error) {
        if (integratedRecipePreview !== state || abort.signal.aborted || state.url !== url) return;
        state.membership = null;
        state.membershipError = url;
        syncPreviewMembership(state);
        status.textContent = error.message;
    }
}

function syncRecipePreviewTotalChecks(scope) {
    if (!scope) return;
    const groups = scope.matches('.recipe-preview-total') ? [scope] : scope.querySelectorAll('.recipe-preview-total');
    groups.forEach(group => {
        const checkbox = group.querySelector('[data-preview-choice-check]');
        const items = [...group.querySelectorAll('.recipe-task-check')];
        const checked = items.filter(item => item.checked).length;
        checkbox.checked = items.length > 0 && checked === items.length;
        checkbox.indeterminate = checked > 0 && checked < items.length;
        checkbox.disabled = items.length === 0;
        group.querySelector('.recipe-preview-choice-title').classList.toggle('checked-item-text', checkbox.checked);
    });
}

function syncRecipePreviewOptionControls(state) {
    // Combined overrides the printed result, never the user's Detailed preference.
    const combined = Boolean(state.options.combine_ingredients);
    state.page.querySelectorAll('[data-preview-option]').forEach(input => {
        const key = input.dataset.previewOption;
        const bundle = key === 'print_bundle_info';
        input.disabled = bundle && combined;
        input.checked = bundle ? recipePreviewPrintBundleInfo(state.options) : state.options[key];
        if (bundle) {
            const help = state.page.querySelector('#recipePreviewBundleHelp');
            help.hidden = !combined;
            if (combined) input.setAttribute('aria-describedby',help.id);
            else input.removeAttribute('aria-describedby');
        }
    });
}

function syncRecipePreviewOptions() {
    const state = integratedRecipePreview;
    if (!state) return;
    syncRecipePreviewIngredientView(state);
    syncPdfSettingsButton(state);
    syncRecipePreviewOptionControls(state);
    recipePreviewApplyPrintOptions(state.page, state.options, state.model);
    state.reading?.sync();
    state.page.querySelectorAll('[data-preview-scale]').forEach(button => button.setAttribute('aria-pressed', Number(button.dataset.previewScale) === state.options.scale ? 'true' : 'false'));
    state.page.querySelectorAll('[data-preview-size]').forEach(button => button.setAttribute('aria-pressed', button.dataset.previewSize === state.options.text_size ? 'true' : 'false'));
}

// Keep persistent Preview actions distinct from form snapshots. A failed request
// must leave both the displayed value and the undo cursor where they were.
async function postRecipePreviewAction(path, payload) {
    const response = await fetch(path, {
        method:'POST', headers:{'Content-Type':'application/json','X-Requested-With':'fetch'},
        body:JSON.stringify(payload),
    });
    const data = await response.json().catch(() => null);
    if (!response.ok || !data?.ok) throw new Error(data?.error || 'Could not update this item. Please try again.');
    return data;
}

function displayRecipePreviewRating(state, rating) {
    setRecipeRating(rating);
    state.draft.rating = currentRecipeRating();
    updateSharedRatingControl(state.page.querySelector('[data-shared-rating-control]'), state.draft.rating);
    state.page.querySelector('[data-preview-rating="0"]').hidden = !state.draft.rating;
    state.page.querySelector('.recipe-preview-print-rating').innerHTML = recipePreviewPrintRatingHtml(state.draft.rating);
    syncPdfSettingsButton(state);
}

function shoppingPreviewStatus(message, count, showStatus = true) {
    queuePreviewMembership(integratedRecipePreview);
    if (Number.isInteger(count)) {
        document.querySelectorAll('[data-shopping-list-count]').forEach(node => { node.textContent = count; });
        message += ' ' + count + (count === 1 ? ' item' : ' items') + ' on your list.';
    }
    if (!showStatus) return;
    const restore = integratedRecipePreview?.captureReading?.();
    recipePreviewStatus(message);
    restore?.();
}

async function applyRecipePreviewHistory(state, action, direction) {
    const undo = direction === 'undo';
    const expected = undo ? action.after : action.before;
    const value = undo ? action.before : action.after;
    const url = state.url;
    switch (action.kind) {
        case 'relationship':
            if (!state.reading) throw new Error('Open Recipe Preview to change this relationship.');
            return state.reading.restoreLink(action,value);
        case 'shopping': {
            const data = await postRecipePreviewAction('/api/recipe_preview/shopping-list/history',
                {operation_id:action.id, direction});
            shoppingPreviewStatus(undo ? 'Shopping list change undone.' : 'Shopping list change restored.',data.list_count);
            break;
        }
        case 'favorite': {
            const data = await postRecipePreviewAction('/api/recipe_favorite',{url,expected,favorite:value});
            const urls = [...new Set([url, data.url || url])];
            applyRecipeFavoriteSyncPayload({urls,favorite:data.favorite,scope:recipeFavoriteSyncScope(),updatedAt:Date.now()});
            publishRecipeFavoriteState(urls,data.favorite);
            invalidateRecipeEditorCache(url);
            syncPdfSettingsButton(state);
            break;
        }
        case 'rating':
            await postRecipePreviewAction('/api/recipe_preview/rating',{url,expected,rating:value});
            displayRecipePreviewRating(state,value);
            globalThis.recipeEditHistory.acceptRating();
            invalidateRecipeEditorCache(url);
            break;
        case 'checks':
            for (const key of action.keys) localStorage.setItem('recipe-task-checked:' + key,value ? '1' : '0');
            bindRecipeTaskChecks();
            syncRecipePreviewTotalChecks(state.page);
            break;
        case 'scale':
            state.options.scale = value;
            await refreshIntegratedRecipePreview();
            if (!state.projectionReady) {
                state.options.scale = expected;
                await refreshIntegratedRecipePreview();
                throw new Error('Could not change servings. Please try again.');
            }
            break;
    }
}

async function changeRecipePreviewValue(state, action) {
    if (state.historyBusy || globalThis.recipeEditHistory?.busy) return;
    const changed = action.before !== action.after;
    if (!changed && action.kind !== 'scale') return;
    state.historyBusy = true;
    globalThis.recipeEditHistory?.update();
    try {
        await applyRecipePreviewHistory(state,action,'redo');
        if (changed && integratedRecipePreview === state) globalThis.recipeEditHistory?.recordAction(action);
    } catch (error) {
        if (integratedRecipePreview === state) recipePreviewStatus(error.message,true);
    } finally {
        state.historyBusy = false;
        globalThis.recipeEditHistory?.update();
    }
}

function changeRecipePreviewScale(state, scale) {
    const base = recipeEditServingsParts(state.model?.base_servings).number;
    const servings = Number((base * scale).toFixed(2));
    const target = base ? servings + (servings === 1 ? ' serving' : ' servings') : scale + '×';
    return changeRecipePreviewValue(state,{kind:'scale',before:state.options.scale,after:scale,
        label:'Change to ' + target});
}

function recordRecipePreviewChecks(control, keys) {
    if (!keys.length) return;
    const name = (control.getAttribute('aria-label') || 'item').replace(/^Mark /,'').replace(/ as (prepared|ready)$/,'');
    globalThis.recipeEditHistory?.recordAction({kind:'checks',keys,before:!control.checked,after:control.checked,
        label:(control.checked ? 'Check ' : 'Uncheck ') + name});
}

async function selectRecipePreviewOption(state, control) {
    ensureRecipeEditorRows();
    const details = control.closest('details[data-preview-choice]');
    const requirementId = details.dataset.previewChoice;
    const optionId = control.value;
    const rows = recipeEditIngredientRows().filter(row => {
        const values = fieldValuesFromRow(row);
        return values.ingredient || values.original_text;
    });
    let row = rows.find(row => {
        const values = fieldValuesFromRow(row);
        return String(values.ingredient_requirement_id || values.recipe_ingredient_id || values.row_id || values.id || '') === requirementId;
    }) || rows[state.model.ingredient_groups.findIndex(group => group.requirement_id === requirementId)];
    if (state.quick && row) row = state.quick.editableIngredient(row);
    // Reuse the editor handler so parent/default/preferred flags and all
    // ingredient views agree, including legacy rows without explicit IDs.
    if (!applyRecipeIngredientOptionSelection(row, optionId)) {
        renderIntegratedRecipePreview(state);
        recipePreviewStatus('Unable to change this bundle. Please choose its default in the editor.', true);
        return;
    }
    state.draft.ingredients = collectRecipeIngredientRows();
    const swapping = !state.quick;
    const cleared = [];
    if (swapping) {
        for (const check of details.parentElement.querySelectorAll('.recipe-task-check:checked')) {
            cleared.push(check.dataset.taskKey);
            resetRecipeTaskCheckbox(check);
        }
        details.open = false;
    }
    if (state.historyController) globalThis.recipeEditHistory?.record(
        swapping ? 'Swap ingredient' : 'Change Default Bundle', undefined, undefined, cleared);
    state.selections = {...state.selections, [requirementId]: optionId};
    await refreshIntegratedRecipePreview();
    if (integratedRecipePreview === state && state.projectionReady) {
        if (swapping) state.page.querySelector(`details[data-preview-choice="${CSS.escape(requirementId)}"] > summary`)?.focus({preventScroll:true});
        recipePreviewStatus(state.quick ? 'Ingredient updated. Save Changes to keep it.'
            : 'Ingredient updated. Use Back to Editor, then Save Recipe to keep this change.');
    }
}

async function handleRecipePreviewChange(event) {
    const state = integratedRecipePreview;
    if (!state) return;
    if (event.target.matches('[data-preview-prep-check]')) return toggleRecipePreviewPrepStep(event.target);
    if (event.target.matches('[data-preview-choice-option]') && event.target.checked) {
        return selectRecipePreviewOption(state, event.target);
    }
    if (event.target.matches('[data-preview-choice-check]')) {
        const group = event.target.closest('.recipe-preview-total');
        const checked = event.target.checked;
        const keys = [];
        group.querySelectorAll('.recipe-task-check').forEach(item => {
            if (item.checked === checked) return;
            item.checked = checked;
            keys.push(item.dataset.taskKey);
            saveRecipeTaskCheckedState(item,item.closest('.recipe-task-row')?.querySelector('.recipe-task-text'),item.dataset.taskKey);
        });
        syncRecipePreviewTotalChecks(group);
        recordRecipePreviewChecks(event.target,keys);
        return;
    }
    if (event.target.matches('.recipe-task-check')) {
        syncRecipePreviewTotalChecks(event.target.closest('.recipe-preview-total'));
        recordRecipePreviewChecks(event.target,[event.target.dataset.taskKey]);
        return;
    }
    if (event.target.dataset.previewOption) {
        if (event.target.disabled) return;
        state.options[event.target.dataset.previewOption] = event.target.checked;
        if (state.pdfPreferences) state.pdfPreferences.change(event.target.dataset.previewOption);
        else if (!state.publication?.settings) saveRecipePreviewPreferences(state.options);
        syncRecipePreviewOptions();
    } else if (event.target.id === 'recipePreviewScale') {
        const scale = event.target.valueAsNumber;
        if (scale > 0 && scale <= 1000) return changeRecipePreviewScale(state, scale);
        event.target.value = state.options.scale;
        recipePreviewStatus('Enter a multiplier greater than zero and at most 1000.', true);
    } else if (event.target.id === 'recipePreviewServings') {
        if (state.quick && state.options.scale === 1) return state.quick.setBaseServings(event.target);
        const servings = Number(event.target.value), base = recipeEditServingsParts(state.model?.base_servings).number;
        if (servings > 0 && base > 0 && servings / base <= 1000) {
            return changeRecipePreviewScale(state,servings / base);
        } else {
            event.target.value = recipeEditServingsParts(state.model?.servings).number || '';
            recipePreviewStatus('Enter a positive serving count within 1000x the original recipe.', true);
        }
    }
}

async function handleRecipePreviewClick(event) {
    const state = integratedRecipePreview;
    // Allow clicking anywhere on an alternative, except its independent
    // warning, question and help controls.
    const option = event.target.closest('.recipe-swap-group .recipe-preview-choice-option');
    if (state && option && !event.target.closest('button:not([data-preview-swap]), a, input, [role="button"]')) {
        if (state.projectionReady) return selectRecipePreviewOption(state, option.querySelector('[data-preview-swap]'));
        return;
    }
    const button = event.target.closest('button');
    if (!state || !button) return;
    if (state.membershipController && button.closest('.recipe-membership')) {
        if (state.accountChanged || button.disabled || document.querySelector('dialog[open]')) return;
        if (button.hasAttribute('data-retry-membership')) {
            await refreshRecipePreviewMeals(state);
            if (integratedRecipePreview === state && document.activeElement === document.body) {
                state.page.querySelector('.recipe-membership button:not([hidden])')?.focus({preventScroll:true});
            }
            return;
        }
        if (!state.projectionReady || state.membership?.url !== state.url) return;
        const row = previewMembershipRow(state);
        if (button.matches('.rl-scheduled')) {
            if (row.meal_plan) return window.openRecipeSchedule(row, button);
            return openRecipePreviewMealPanel(state.reading.plan(), button);
        }
        if (!row.cart.direct && !row.cart.planned) return addRecipePreviewToShoppingList(state, button);
        return window.RecipeMembership.openCart(document.querySelector('#recipePreviewCart .rl-review'),
            [row], 'choose', {preview:true, opener:button, onSaved:() => queuePreviewMembership(state)});
    }
    if (button.dataset.ingredientView && state.projectionReady) {
        const combined = button.dataset.ingredientView === 'combined';
        if (combined === recipePreviewCombined(state)) return;
        if (state.quick) delete state.quick.detailedForChoice;
        state.foodReview?.resetView();
        const changed = combined !== state.options.combine_ingredients;
        state.options.combine_ingredients = combined;
        syncRecipePreviewOptions();
        if (!changed) return;
        if (state.pdfPreferences) state.pdfPreferences.change('combine_ingredients');
        else if (!state.publication?.settings) saveRecipePreviewPreferences(state.options);
        return;
    }
    if (button.hasAttribute('data-preview-scale')) {
        return changeRecipePreviewScale(state,Number(button.dataset.previewScale));
    }
    if (button.dataset.previewSize) {
        state.options.text_size = button.dataset.previewSize;
        return syncRecipePreviewOptions();
    }
    if (button.dataset.previewNutritionMode) {
        return refreshIntegratedRecipePreview({nutritionMode: button.dataset.previewNutritionMode});
    }
    if (button.hasAttribute('data-preview-rating')) {
        ensureRecipeEditorRows();
        const before = currentRecipeRating(), after = Number(button.dataset.previewRating);
        // A rating edited in an unsaved draft follows the draft's Save/Cancel boundary.
        if (state.historyController && !state.quick && globalThis.recipeEditHistory.savedRating() === before) {
            return changeRecipePreviewValue(state,{kind:'rating',before,after,
                label:after ? 'Rate ' + after + '/5' : 'Clear Rating'});
        }
        displayRecipePreviewRating(state,after);
        if (state.historyController) globalThis.recipeEditHistory?.record('Edit Rating');
        return;
    }
    switch (button.dataset.previewAction) {
        case 'update-pdf': return savePreviewPdfSettings(state);
        case 'back': return closeIntegratedRecipePreview();
        case 'edit':
        case 'quick-add':
        case 'cover-action': {
            const mode = button.dataset.coverMode;
            if ((state.quick && !mode) || state.notesBusy || !state.projectionReady || state.startingQuickEdit) return;
            if (mode && !state.page.querySelector('[data-preview-action="edit"]')) return;
            state.startingQuickEdit = true;
            try {
                if (mode === 'remove') {
                    const {confirmCoverRemoval} = await import('./recipe-preview-image.js');
                    if (integratedRecipePreview !== state || !await confirmCoverRemoval()) return;
                }
                const {startQuickEdit} = await import('./recipe-preview-edit.js');
                if (integratedRecipePreview !== state || !state.projectionReady) return;
                if (!state.quick) await startQuickEdit(state);
                if (integratedRecipePreview !== state || !state.quick) return;
                if (mode) {
                    state.page.querySelector('[data-cover-options]')?.focus({preventScroll:true});
                    await state.quick.editCover(mode);
                } else if (button.dataset.quickTarget) state.page.querySelector(button.dataset.quickTarget)?.click();
            } catch (error) {
                recipePreviewStatus(error.message || 'Could not open Quick Edit.', true);
            } finally {
                state.startingQuickEdit = false;
            }
            return;
        }
        case 'meal-plan': return openRecipePreviewMealPanel(state.reading.plan());
        case 'cooked': return window.PantryShopping.cook({recipe:state.url,selections:state.selections,
            servings:state.reading.plan()?.servings || recipeEditServingsParts(state.model.servings).number || 1});
        case 'remove-batch': return removeRecipePreviewBatch(button);
        case 'refresh-meals': return refreshRecipePreviewMeals();
        case 'add-note':
            state.page.querySelector('[data-preview-note-rows]').insertAdjacentHTML('beforeend', recipePreviewNoteEditorHtml({heading: '', items: []}));
            state.page.querySelector('[data-preview-note-rows]').lastElementChild.querySelector('input').focus();
            break;
        case 'remove-note':
            button.closest('[data-preview-note-row]').remove();
            syncRecipePreviewNotesDraft();
            break;
        case 'save-notes': if (!state.quick) return saveRecipePreviewNotes(); break;
        case 'favorite': {
            event.preventDefault();
            event.stopPropagation();
            const before = button.getAttribute('aria-pressed') === 'true';
            state.favoriteUpdate = changeRecipePreviewValue(state,{kind:'favorite',before,after:!before,
                label:before ? 'Remove from Favorites' : 'Add to Favorites'});
            return state.favoriteUpdate;
        }
        case 'less': case 'more': {
            const input = state.page.querySelector('#recipePreviewServings');
            input.value = Math.max(Number(input.min), Number(input.value) + (button.dataset.previewAction === 'more' ? 1 : -1));
            input.dispatchEvent(new Event('change', {bubbles: true}));
            break;
        }
        case 'print':
            if (event.detail > 1) return;
            return printRecipePreview(state);
        case 'print-pdf': showRecipePdfDialog(state); break;
        case 'dismiss-print':
            state.page.querySelector('.recipe-print-help').hidden = true;
            state.page.querySelector('[data-preview-action="print"]').focus({preventScroll:true});
            break;
        case 'copy-pdf-link': {
            if (!state.pdfLink || state.accountChanged || state.pdfBusy) return;
            let link, outdated;
            try {
                link = await window.recipePublication.lookup({url:state.url}, state.publication?.csrf, undefined,
                    data => { outdated = data.outdated; });
                if (state !== integratedRecipePreview || state.accountChanged) return;
                applyPreviewPdfLookup(state, link, outdated);
                if (!state.pdfLink) return recipePreviewStatus('No verified link is available. Check PDF actions.', true);
            } catch {
                return recipePreviewStatus('Could not check the saved link. Reload the recipe and try again.', true);
            }
            try {
                await navigator.clipboard.writeText(link);
                recipePreviewStatus(outdated || state.pdfStatus !== 'current'
                    ? 'Link copied to the last published PDF. New changes are excluded.' : 'Permanent PDF link copied.');
            } catch {
                window.prompt('Copy the permanent PDF link', link);
            }
            return;
        }
        case 'preview-pdf': return openRecipePreviewPdf(state);
        case 'download-pdf': return openRecipePreviewPdf(state, true);
        case 'open-shared-pdf': return openSavedRecipePdf(state);
        case 'pdf':
            if (['failed','outdated'].includes(state.pdfStatus) && state.publication?.settings_revision &&
                state.page.querySelector('[data-preview-action="edit"]')) return savePreviewPdfSettings(state);
            return state.pdfStatus === 'current' && state.pdfLink
                ? openSavedRecipePdf(state) : openRecipePreviewPdf(state);
        case 'shopping': return addRecipePreviewToShoppingList(state, button);
    }
}

function printRecipePreview(state) {
    if (!state.projectionReady || state.disposePrint) return;
    state.page.querySelector('[data-preview-action="options"][aria-expanded="true"]')?.click();
    // Some mobile web views expose print() but never show a system dialog.
    // Offer an alternative without guessing whether the user printed or canceled.
    const help = state.page.querySelector('.recipe-print-help');
    help.hidden = false;
    try {
        if (typeof window.print === 'function') {
            window.print(); // Keep the original tap's user activation.
            return;
        }
    } catch (error) {
        if (error.name === 'AbortError') {
            help.hidden = true;
            return;
        }
    }
    showRecipePdfDialog(state);
}

// The mobile Print handoff and Open PDF fallback both need a fresh user gesture
// for file sharing. Reuse a prepared PDF when the browser blocked the new tab.
function showRecipePdfDialog(state, fallback) {
    if (state.disposePrint || (!fallback && !state.projectionReady)) return;
    const {page} = state;
    page.querySelector('.recipe-print-help').hidden = true;
    const box = document.createElement('dialog');
    box.className = 'recipe-print-dialog';
    box.setAttribute('aria-labelledby', 'recipePrintTitle');
    box.innerHTML = `<h2 id="recipePrintTitle">${fallback ? 'Recipe PDF' : 'Print via PDF'}</h2>
        <p role="status" aria-live="polite"></p>
        <button type="button" data-share hidden>Share PDF</button>
        <a target="_blank" rel="noopener" hidden>${fallback ? 'Open PDF' : 'Open Printable PDF'}</a>
        ${fallback ? '<a data-download hidden>Download PDF</a>' : ''}
        <button type="button" data-retry hidden>${fallback ? 'Retry' : 'Try again'}</button>
        <button type="button" data-dismiss>Cancel</button>`;
    page.append(box);
    const status = box.querySelector('[role="status"]');
    const open = box.querySelector('a');
    const share = box.querySelector('[data-share]');
    const retry = box.querySelector('[data-retry]');
    const trigger = page.querySelector(fallback ? '[data-preview-action="pdf"]' : '[data-preview-action="print"]');
    const controller = new AbortController();
    const {signal} = controller;
    let file;

    function dispose() {
        if (signal.aborted) return;
        controller.abort();
        const url = open.href;
        if (url) {
            if (fallback) setTimeout(() => URL.revokeObjectURL(url), 60000);
            else URL.revokeObjectURL(url);
        }
        box.remove();
        delete state.disposePrint;
        trigger.focus({preventScroll:true});
    }
    state.disposePrint = dispose;
    box.addEventListener('close', dispose);
    box.querySelector('[data-dismiss]').onclick = dispose;
    box.addEventListener('keydown', event => {
        if (event.key === 'Escape') event.stopPropagation();
    });

    async function prepare() {
        if (fallback && !fallback.pdf) {
            status.textContent = fallback.message;
            retry.hidden = false;
            return;
        }
        if (status.hasAttribute('aria-busy')) return;
        retry.hidden = true;
        status.setAttribute('aria-busy', 'true');
        status.textContent = 'Preparing recipe for printing…';
        try {
            const pdf = fallback?.pdf || await requestRecipePreviewPdf(state, signal);
            if (signal.aborted || !pdf) return;
            open.href = URL.createObjectURL(pdf.blob);
            open.hidden = false;
            // File sharing may be unavailable even when text sharing works.
            if (typeof File === 'function' && typeof navigator.share === 'function' && typeof navigator.canShare === 'function') {
                try {
                    file = new File([pdf.blob], pdf.filename, {type:'application/pdf'});
                    share.hidden = !navigator.canShare({files:[file]});
                } catch (_) { /* Keep the PDF viewer link available. */ }
            }
            if (fallback) {
                const download = box.querySelector('[data-download]');
                download.href = open.href;
                download.download = pdf.filename;
                download.hidden = false;
                status.textContent = fallback.message;
            } else status.textContent = share.hidden
                ? 'Open the PDF and choose Print from the viewer’s menu.'
                : 'Tap Share PDF, then choose Print. On iPhone or iPad, select an AirPrint printer.';
        } catch (error) {
            if (signal.aborted) return;
            status.textContent = error instanceof TypeError
                ? 'Could not load the PDF. Check your connection and try again.'
                : error.message || 'Could not prepare the recipe. Try again.';
            retry.hidden = false;
        } finally {
            status.removeAttribute('aria-busy');
        }
    }
    // Sharing needs a fresh tap after the asynchronous PDF request.
    share.onclick = async () => {
        if (share.disabled) return;
        share.disabled = true;
        try {
            await navigator.share({files:[file]});
        } catch (error) {
            if (error.name !== 'AbortError') status.textContent = fallback
                ? 'Sharing is unavailable. Open or download the PDF instead.'
                : 'Sharing is unavailable. Open the PDF and choose Print instead.';
        } finally {
            share.disabled = false;
        }
    };
    // Retrying a temporary export must never switch to the primary button's shared PDF action.
    retry.onclick = fallback ? () => { dispose(); openRecipePreviewPdf(state, fallback.download); } : prepare;
    if (box.showModal) box.showModal();
    else box.setAttribute('open', '');
    prepare();
}

async function requestRecipePreviewPdf(state, signal, inline = false) {
    if (state.pdfPreferences) {
        await state.pdfPreferences.sync();
        if (integratedRecipePreview !== state || signal?.aborted) return;
        if (state.accountChanged) throw new Error('Account changed. Reload this recipe before opening a PDF.');
    }
    // The PDF service reads the saved favorite, even when exporting a draft.
    if (state.favoriteUpdate) {
        await state.favoriteUpdate;
        if (integratedRecipePreview !== state || signal?.aborted) return;
    }
    const payload = recipePreviewRequest(state);
    const response = await fetch('/api/recipe_preview/pdf', {
        method: 'POST', headers: {'Content-Type':'application/json', ...(inline && {'X-Recipe-PDF-Disposition':'inline'}),
            ...(document.body.dataset.viewerUserId && {'X-Viewer-User-Id':document.body.dataset.viewerUserId})},
        body: JSON.stringify(payload),
        cache: 'no-store', signal,
    });
    if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(data.error || 'Could not prepare the PDF. Please try again.');
    }
    const blob = await response.blob();
    if (blob.type.split(';')[0] !== 'application/pdf' || await blob.slice(0, 5).text() !== '%PDF-') {
        throw new Error('No printable PDF was returned. Reload the recipe and try again.');
    }
    const filename = `${state.model.title.replace(/[<>:"/\\|?*]/g, '') || 'Recipe'} - AI Pantry.pdf`;
    return {blob, filename, options: payload.options};
}

function showRecipePdfProgress(tab) {
    tab.document.title = 'Preparing PDF…';
    const body = tab.document.body;
    body.style.cssText = 'margin:0;display:grid;place-content:center;text-align:center;gap:12px;min-height:100vh;color-scheme:light dark;font:16px system-ui;accent-color:#32b67c';
    body.innerHTML = '<label for="progress">Preparing PDF…</label><progress id="progress"></progress>';
}

function reserveRecipePdfTab({quiet = false} = {}) {
    // Keep a handle for navigation and error cleanup. Sever the child's
    // access to the recipe before fetching anything or loading the PDF.
    let tab;
    try {
        tab = window.open('about:blank', '_blank');
        if (!tab || tab === window || tab.closed) return null;
        tab.opener = null;
        if (!quiet) showRecipePdfProgress(tab);
        return tab;
    } catch {
        tab?.close();
        return null;
    }
}

function isRecipePdfLoadingTab(tab) {
    // The user may have repurposed the tab while the PDF was rendering.
    try { return !tab.closed && tab.location.href === 'about:blank'; }
    catch { return false; }
}

async function navigateRecipePdfTab(tab, pdf) {
    const file = typeof File === 'function' ? new File([pdf.blob], pdf.filename, {type:'application/pdf'}) : pdf.blob;
    const url = URL.createObjectURL(file);
    try {
        tab.document.title = pdf.filename;
        tab.location.replace(url);
        // A web view can silently ignore navigation. Confirm the handoff
        // before reporting success or leaving the temporary tab behind.
        const deadline = Date.now() + 5000;
        while (isRecipePdfLoadingTab(tab) && Date.now() < deadline) {
            await new Promise(resolve => setTimeout(resolve, 100));
        }
        if (!tab.closed && tab.location.href === url) {
            // Keep Save and Print functional for as long as the viewer is open.
            const timer = setInterval(() => {
                if (!tab.closed) return;
                clearInterval(timer);
                URL.revokeObjectURL(url);
            }, 2000);
            return true;
        }
    } catch { /* Offer the prepared file if the browser refused navigation. */ }
    URL.revokeObjectURL(url);
    return false;
}

function setPreviewPdfLink(state, link) {
    const viewer = state.publication?.viewer_user_id;
    state.pdfLink = !state.accountChanged && (!viewer || viewer === document.body.dataset.viewerUserId)
        && usesSavedRecipePdf(state) && link?.startsWith('https://') ? link : '';
}

function applyPreviewPdfLookup(state, link, outdated) {
    setPreviewPdfLink(state, link);
    // A different tab may have edited the recipe or removed its PDF.
    if (state.publication?.status === 'current' || state.publication?.status === 'outdated') {
        if (!link) state.publication.status = 'missing';
        else if (outdated) state.publication.status = 'outdated';
    }
    syncPdfSettingsButton(state);
}

async function openSavedRecipePdf(state) {
    if (!state.projectionReady || state.pdfBusy || state.disposePrint) return;
    state.page.querySelector('[data-preview-action="options"][aria-expanded="true"]')?.click();
    const notice = state.page.querySelector('.recipe-pdf-status');
    clearTimeout(state.pdfNoticeTimer);
    notice.replaceChildren();
    const report = (message, failed = false) => {
        if (!failed) {
            notice.textContent = message;
            return;
        }
        const reason = document.createElement('span');
        reason.textContent = message;
        const retry = document.createElement('button');
        retry.type = 'button';
        retry.textContent = 'Retry';
        retry.onclick = () => openSavedRecipePdf(state);
        const dismiss = document.createElement('button');
        dismiss.type = 'button';
        dismiss.textContent = 'Dismiss';
        dismiss.onclick = () => {
            notice.textContent = '';
            const button = state.page.querySelector('[data-preview-action="pdf"]');
            const trigger = button.closest('[inert]') ? state.page.querySelector('[data-preview-action="options"]') : button;
            trigger.focus({preventScroll:true});
        };
        notice.replaceChildren(reason, retry, dismiss);
    };
    const {viewerUserId} = document.body.dataset;
    const account = state.publication?.viewer_user_id;
    if (state.accountChanged || (account && account !== viewerUserId)) {
        return report('Account changed. Reload this recipe before opening a PDF.', true);
    }
    if (typeof window.recipePublication?.open !== 'function') {
        return report('Reload this page to restore the shared link. Use Preview PDF for a temporary copy.', true);
    }
    state.pdfBusy = true;
    syncPdfSettingsButton(state);
    const controller = state.pdfAbort = new AbortController();
    try {
        // When metadata is missing, publication.open recovers a session only
        // after checking that the account still belongs to this page.
        const result = await window.recipePublication.open({url:state.url}, account ? state.publication.csrf : '', report,
            {signal:controller.signal});
        if (!controller.signal.aborted && result) {
            applyPreviewPdfLookup(state, result.public_url, result.outdated);
            if (result.public_url && state.pdfStatus !== 'current')
                report('Opened the last published PDF. Choose Update shared PDF to include your changes.');
        }
    } finally {
        if (!notice.childElementCount) state.pdfNoticeTimer = setTimeout(() => { notice.textContent = ''; }, 8000);
        delete state.pdfAbort;
        state.pdfBusy = false;
        syncPdfSettingsButton(state);
    }
}

async function openRecipePreviewPdf(state, download = false) {
    if (!state.projectionReady || state.pdfBusy || state.disposePrint) return;
    const notice = state.page.querySelector('.recipe-pdf-status');
    clearTimeout(state.pdfNoticeTimer);
    delete state.pdfNoticeTimer;
    notice.textContent = 'Preparing PDF…';
    state.pdfBusy = true;
    syncPdfSettingsButton(state);
    const controller = new AbortController();
    state.pdfAbort = controller;
    const {signal} = controller;
    // Reserve the tab during the actual click, before preference sync or PDF rendering.
    const supportsViewer = navigator.pdfViewerEnabled !== false;
    const tab = !download && supportsViewer ? reserveRecipePdfTab() : null;
    const closeLoading = () => { if (tab && isRecipePdfLoadingTab(tab)) tab.close(); };
    const cancel = () => controller.abort();
    window.addEventListener('pagehide', cancel, {once:true});
    signal.addEventListener('abort', closeLoading, {once:true});
    try {
        const pdf = await requestRecipePreviewPdf(state, signal, !download);
        if (signal.aborted || !pdf || integratedRecipePreview !== state || (tab && !isRecipePdfLoadingTab(tab))) return;
        if (download) {
            const link = document.createElement('a');
            link.href = URL.createObjectURL(pdf.blob);
            link.download = pdf.filename;
            try { link.click(); }
            finally { setTimeout(() => URL.revokeObjectURL(link.href), 60000); }
            notice.textContent = 'Downloading the current recipe PDF.';
            state.pdfNoticeTimer = setTimeout(() => { notice.textContent = ''; }, 4500);
        } else if (tab && await navigateRecipePdfTab(tab, pdf)) {
            const omitted = !pdf.options.combine_ingredients && !pdf.options.print_bundle_info
                && state.model.ingredient_groups?.some(group => group.items.length > 1);
            notice.textContent = omitted
                ? 'PDF opened in a new tab without bundle details. Select Print Bundle Info to include them.'
                : 'PDF opened in a new tab.';
            state.pdfNoticeTimer = setTimeout(() => { notice.textContent = ''; }, 4500);
        } else if (!signal.aborted && !tab?.closed) {
            showRecipePdfDialog(state, {pdf, message: supportsViewer
                ? 'Your browser blocked the PDF preview. Allow pop-ups or download the PDF instead.'
                : 'Open the PDF in a supported viewer or download it to your device.'});
        }
    } catch (error) {
        if (!signal.aborted && !tab?.closed && integratedRecipePreview === state) {
            showRecipePdfDialog(state, {download, message: error instanceof TypeError
                ? 'Could not load the PDF. Check your connection and try again.'
                : error.message || 'Could not prepare the PDF. Please try again.'});
        }
    } finally {
        window.removeEventListener('pagehide', cancel);
        closeLoading();
        if (!state.pdfNoticeTimer) notice.textContent = '';
        delete state.pdfAbort;
        state.pdfBusy = false;
        syncPdfSettingsButton(state);
    }
}

async function addRecipePreviewToShoppingList(state, button, payload) {
    if (!state?.model || state.historyBusy || globalThis.recipeEditHistory?.busy) return;
    const shortcut = button.closest('.recipe-membership');
    const errorNotice = shortcut?.querySelector('[role="alert"]');
    if (errorNotice) errorNotice.hidden = true;
    const refocus = button === document.activeElement;
    state.shoppingBusy = state.historyBusy = button.disabled = true;
    syncPreviewMembership(state);
    state.page.querySelector('[data-preview-action="shopping"]').disabled = true;
    globalThis.recipeEditHistory?.update();
    if (!shortcut) recipePreviewStatus('Adding ingredients to your shopping list…');
    try {
        const data = await postRecipePreviewAction('/api/recipe_preview/shopping-list',
            {...(payload || recipePreviewRequest(state)),with_history:Boolean(state.historyController)});
        if (integratedRecipePreview !== state) return;
        const message = data.message || 'Ingredients added to your shopping list.';
        // The header shortcut already shows progress and the history toast gives confirmation.
        shoppingPreviewStatus(message, data.list_count, !(shortcut && data.operation_id && window.workspaceHistory));
        // Keep both entry points locked until the server confirms the new membership.
        if (state.membershipController) await refreshRecipePreviewMeals(state, true);
        if (data.operation_id && !window.workspaceHistory) globalThis.recipeEditHistory?.recordAction({
            kind:'shopping',id:data.operation_id,label:'Add to Shopping List',message,
        });
        return true;
    } catch (error) {
        if (integratedRecipePreview !== state) return;
        if (errorNotice) {
            errorNotice.textContent = error.message;
            errorNotice.hidden = false;
        } else recipePreviewStatus(error.message, true);
    } finally {
        state.shoppingBusy = state.historyBusy = false;
        globalThis.recipeEditHistory?.update();
        if (integratedRecipePreview === state) {
            state.page.querySelector('[data-preview-action="shopping"]').disabled = !state.projectionReady;
            syncPreviewMembership(state);
            if (refocus && document.activeElement === document.body) button.focus({preventScroll:true});
        }
    }
}

window.addEventListener('popstate', () => {
    // A shopping jump can change recipes without replacing the document.
    // A browser history traversal must never pair another URL with this draft.
    const current = document.body.dataset.recipeEditUrl;
    const destination = new URL(location.href);
    if (current && destination.searchParams.has('url') && destination.searchParams.get('url') !== current) {
        const form = document.getElementById('recipeEditForm');
        if (form?.dataset.saving === 'true' || integratedRecipePreview?.page.inert ||
            recipeEditorHasUnsavedChanges() || integratedRecipePreview?.quick?.dirty()) {
            const preview = !!integratedRecipePreview;
            history.pushState({recipePreview:preview, recipeEntry:true}, '',
                recipeEditPageUrl(current) + (preview ? '#recipe-preview' : '#recipe-editor'));
            if (form?.dataset.saving !== 'true' && !integratedRecipePreview?.page.inert) {
                const go = () => location.assign(destination.href);
                globalThis.recipeEditGuard.confirmLeave(() => globalThis.recipeEditGuard.discardAndNavigate(go), go);
            }
        } else location.reload();
        return;
    }
    if (integratedRecipePreview && !window.history.state?.recipePreview) closeIntegratedRecipePreview({history: false});
    else if (!integratedRecipePreview && window.history.state?.recipePreview && document.getElementById('recipeEditForm')) openIntegratedRecipePreview({history: false});
});

// Restore the reader's bundle disclosures after printing.
window.addEventListener('beforeprint', () => {
    const state = integratedRecipePreview;
    if (!state || state.printChoices) return;
    if (state.model && (state.quick || state.options.combine_ingredients !== recipePreviewCombined(state))) {
        const list = state.page.querySelector('.recipe-preview-ingredients > ul');
        if (list) {
            const printList = list.cloneNode(false);
            printList.innerHTML = recipePreviewIngredientsHtml(state.model, state.url, new Set(), state.options.combine_ingredients);
            state.restoreEditList = () => printList.replaceWith(list);
            list.replaceWith(printList);
        }
    }
    state.printChoices = [...state.page.querySelectorAll('details[data-preview-choice]')]
        .filter(node => !node.querySelector('[data-preview-swap]'))
        .map(node => ({node, open: node.open}));
    state.printChoices.forEach(({node}) => {
        node.open = true;
        syncRecipePreviewBundle(node); // Print can start before the toggle event fires.
    });
});
window.addEventListener('afterprint', () => {
    const state = integratedRecipePreview;
    state?.printChoices?.forEach(({node, open}) => {
        node.open = open;
        if (node.hasAttribute('data-preview-choice')) syncRecipePreviewBundle(node);
    });
    if (state) {
        delete state.printChoices;
        state.restoreEditList?.();
        delete state.restoreEditList;
        if (!window.matchMedia?.('(any-pointer: coarse), (max-width: 768px), (display-mode: standalone)').matches) {
            state.page.querySelector('.recipe-print-help').hidden = true;
        }
    }
});
