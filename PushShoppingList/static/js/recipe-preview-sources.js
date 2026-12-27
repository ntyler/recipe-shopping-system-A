// Preview borrows the editor's live source controls. Hidden form fields, saved
// baselines, upload objects and the recipe's identity stay with the editor.
globalThis.recipePreviewSources = (() => {
    const editor = globalThis.recipeSourceEditor;
    const drawer = document.getElementById('recipePreviewSourceDrawer');
    if (!editor || !drawer) return;
    const body = drawer.querySelector('#recipePreviewSourceContent');
    const restaurant = document.querySelector('.recipe-edit-restaurant-card');
    const advanced = document.querySelector('.recipe-edit-source-documents-advanced');
    const list = document.querySelector('[data-recipe-edit-document-list]');
    const message = document.querySelector('.source-inline-message');
    const rows = [...list.querySelectorAll('[data-recipe-edit-document-row]')];
    const links = body.querySelector('[data-source-links]');
    const documents = body.querySelector('[data-source-files]');
    const additions = body.querySelector('[data-source-additions]');
    const edit = drawer.querySelector('[data-edit-sources]');
    const empty = body.querySelector('[data-source-empty]');
    const restaurantName = () => recipeEditInputValue('recipeEditRestaurantName');
    const assigned = () => restaurantName() || recipeEditInputValue('recipeEditRestaurantId');
    function available(row) {
        if (row.querySelector('.source-pending')) return true;
        // For older web imports the editor defaults Menu Item URL to the recipe ID.
        if (row.dataset.documentInputId === 'recipeEditMenuItemUrl' && !assigned()
            && !editor.read('source_menu_url') && editor.read('menu_item_url') === recipeEditorCurrentUrl()) return false;
        return row.classList.contains('is-available');
    }
    const canEdit = state => !!state.page.querySelector('[data-preview-action="edit"]');
    let session;

    // Source links can be edited, and a reference PDF can be replaced after import.
    const explanations = {
        recipeEditDocumentSourceUrl: {
            short: 'Source URL', purpose: 'the recipe source',
            text: 'The webpage saved as the source for this recipe. It can come from an import or be added by hand.',
        },
        recipeEditSourceMenuUrl: {
            short: 'Menu', purpose: 'the restaurant menu link',
            text: 'The menu or restaurant website associated with this recipe.',
        },
        recipeEditMenuItemUrl: {
            short: 'Menu Item', purpose: 'the link for this dish',
            text: 'The link saved for this dish. It may open the full menu.',
        },
        source: {text: 'A reference document for the recipe. It may be a saved webpage, a restaurant menu, or a PDF you uploaded.'},
        generated: {text: 'AI Pantry creates this printable PDF from your saved recipe and print settings. Update the PDF to include recent changes.'},
    };
    let activeHelp, hideTimer;

    function hideHelp() {
        clearTimeout(hideTimer);
        if (!activeHelp) return;
        const {button, tip} = activeHelp;
        activeHelp = null;
        button.setAttribute('aria-expanded', 'false');
        tip.hidePopover?.();
        tip.hidden = true;
    }

    function positionHelp() {
        if (!activeHelp) return;
        const {button, tip} = activeHelp;
        const bounds = body.getBoundingClientRect();
        const anchor = button.getBoundingClientRect();
        if (anchor.bottom <= bounds.top || anchor.top >= bounds.bottom) return hideHelp();
        positionRecipeEditMetadataTooltip(button, tip);
        tip.style.left = Math.max(bounds.left + 12, parseFloat(tip.style.left)) + 'px';
        // Use nearby empty space at the end of the list, or keep the URL and actions below the title readable.
        const afterList = list.getBoundingClientRect().bottom + 6;
        const above = anchor.top - tip.offsetHeight - 8;
        if (afterList - anchor.bottom < 64 && afterList + tip.offsetHeight <= bounds.bottom) {
            tip.style.top = Math.round(afterList) + 'px';
        } else if (above >= bounds.top + 8) {
            tip.style.top = Math.round(above) + 'px';
        }
    }

    function makeHelp(row) {
        const key = row.dataset.documentInputId || row.dataset.documentLogicalKind;
        const title = row.querySelector('.recipe-edit-document-identity strong').firstChild;
        const button = document.createElement('button');
        const tip = document.createElement('div');
        tip.id = 'recipe-source-help-' + key;
        tip.className = 'source-tooltip';
        tip.setAttribute('role', 'tooltip');
        tip.setAttribute('popover', 'manual');
        tip.hidden = true;
        drawer.append(tip);
        button.type = 'button';
        button.className = 'source-help';
        button.innerHTML = recipeEditSvgIcon('info');
        button.setAttribute('aria-describedby', tip.id);
        button.setAttribute('aria-controls', tip.id);
        button.setAttribute('aria-expanded', 'false');

        function show(pinned = false) {
            clearTimeout(hideTimer);
            if (activeHelp?.button !== button) {
                hideHelp();
                activeHelp = {button, tip, pinned};
                button.setAttribute('aria-expanded', 'true');
                tip.hidden = false;
                tip.showPopover?.();
            }
            if (pinned) activeHelp.pinned = true;
            positionHelp();
        }
        function leave() {
            if (activeHelp?.button === button && !activeHelp.pinned && document.activeElement !== button) {
                clearTimeout(hideTimer);
                hideTimer = setTimeout(hideHelp, 160);
            }
        }
        button.onpointerenter = event => {
            if (event.pointerType !== 'touch' && !activeHelp?.pinned) show();
        };
        button.onpointerleave = tip.onpointerleave = leave;
        tip.onpointerenter = () => clearTimeout(hideTimer);
        button.onfocus = () => show();
        button.onblur = event => {
            if (activeHelp?.button === button && (event.relatedTarget || !tip.matches(':hover'))) hideHelp();
        };
        button.onclick = () => activeHelp?.button === button && activeHelp.pinned ? hideHelp() : show(true);
        return {row, title, button, tip, label: title.nodeValue, info: explanations[key]};
    }

    const fields = rows.filter(row => explanations[row.dataset.documentInputId || row.dataset.documentLogicalKind]).map(makeHelp);
    function describe(field, caption = field.label, text = field.info.text) {
        const {row, title, button, tip} = field;
        button.setAttribute('aria-label', 'About ' + caption);
        tip.textContent = text;
        if (title.nodeValue === caption) return;
        // Change only the text node. The editor owns the pencil and its handlers.
        title.nodeValue = caption;
        const copy = row.querySelector('.source-copy');
        row.querySelector('[data-document-open]').setAttribute('aria-label', 'Open ' + caption);
        copy.title = 'Copy ' + caption;
        copy.setAttribute('aria-label', copy.title);
    }

    function combineLinks() {
        const groups = new Map();
        for (const field of fields) {
            const {row} = field;
            if (row.hidden || row.dataset.documentKind !== 'url') continue;
            // Compare the full validated links including query and fragment, never their display text.
            const url = row.dataset.documentValue;
            if (!url || row.querySelector('.source-pending')) continue;
            if (!groups.has(url)) groups.set(url, []);
            groups.get(url).push(field);
        }
        for (const group of groups.values()) {
            if (group.length < 2) continue;
            for (const duplicate of group.slice(1)) duplicate.row.hidden = true;
            const names = group.map(field => field.info.short);
            const last = names.pop();
            const roles = new Intl.ListFormat('en').format(group.map(field => field.info.purpose));
            describe(group[0], names.join(', ') + ' & ' + last, 'This page is saved as ' + roles + '.');
        }
    }

    drawer.addEventListener('pointerdown', event => {
        if (activeHelp && !activeHelp.button.contains(event.target) && !activeHelp.tip.contains(event.target)) hideHelp();
    }, true);
    drawer.addEventListener('keydown', event => {
        if (event.key !== 'Escape' || !activeHelp) return;
        event.preventDefault();
        event.stopPropagation();
        hideHelp();
    }, true);
    body.addEventListener('scroll', positionHelp);
    window.addEventListener('resize', positionHelp);

    // Reuse the trigger when the recipe summary is rebuilt, including Quick Edit.
    function createTrigger(state, signal) {
        const tip = document.createElement('div');
        tip.id = 'recipePreviewSourceHelp';
        tip.className = 'recipe-edit-metadata-tooltip';
        tip.setAttribute('role', 'tooltip');
        tip.hidden = true;
        state.page.append(tip);
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'preview-source-details';
        button.setAttribute('aria-haspopup', 'dialog');
        button.setAttribute('aria-controls', drawer.id);
        button.setAttribute('aria-describedby', tip.id);
        const {hide} = bindRecipePreviewActionHelp(button, tip, signal, () => !session && !drawer.open);
        return {button, tip, hide};
    }

    function decorate(state) {
        const {button, tip, hide} = state.sourceTrigger;
        hide();
        const card = state.page.querySelector('.recipe-preview-summary-text');
        const name = restaurantName();
        const hasData = assigned() || rows.some(available);
        if (!hasData && !canEdit(state)) return;
        let line = card.querySelector('.recipe-preview-source');
        if (!line) {
            line = document.createElement('p');
            line.className = 'recipe-preview-source recipe-preview-author-only';
            card.querySelector('.recipe-preview-assignment').after(line);
        }
        const link = line.querySelector('a');
        if (link) link.insertAdjacentHTML('beforeend', recipePreviewIcon('external'));
        if (name) {
            const label = document.createElement('span');
            label.className = 'preview-source-restaurant';
            label.innerHTML = recipePreviewIcon('restaurant');
            label.append(name);
            line.prepend(label);
        }
        tip.textContent = hasData
            ? 'View restaurant information, original source links, menu documents, and generated recipe PDFs.'
            : 'Add source links, restaurant information, or reference documents to this recipe.';
        button.innerHTML = recipeEditSvgIcon(hasData ? 'info' : 'plus');
        button.append(hasData ? 'Links & PDFs' : 'Add Source');
        button.onclick = () => open(state, !hasData);
        line.append(button);
    }

    function sync() {
        if (!session) return;
        for (const field of fields) describe(field);
        const editing = !!session.state.quick;
        body.classList.toggle('source-view-only', !editing);
        edit.hidden = editing || !canEdit(session.state);
        drawer.querySelector('footer span').hidden = !editing;

        // Offer missing fields as compact actions instead of empty document rows.
        const actions = additions.querySelector('div');
        actions.replaceChildren();
        function offer(label, target, control) {
            if (!editing || !control) return;
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'source-control';
            button.textContent = label;
            button.onclick = () => {
                if (!editor.beforeSave()) return;
                target.hidden = false;
                if (target === restaurant) restaurant.open = true;
                else if (target.dataset.documentKind === 'url') links.hidden = false;
                control.click();
                sync();
            };
            actions.append(button);
        }
        restaurant.hidden = !assigned() && !restaurant.querySelector('.source-picker, .source-restaurant-tools span');
        if (restaurant.hidden) offer('Assign restaurant', restaurant, restaurant.querySelector('.source-assign'));
        links.hidden = documents.hidden = true;
        for (const row of rows) {
            const isLink = row.dataset.documentKind === 'url';
            row.hidden = !available(row) && !row.querySelector('.source-inline-editor');
            if (row.hidden) {
                const control = row.querySelector('.source-edit, .source-file-actions button');
                offer(control?.getAttribute('aria-label'), row, control);
            } else {
                (isLink ? links : documents).hidden = false;
            }
        }
        if (!editing) combineLinks();
        additions.hidden = !actions.childElementCount;
        empty.hidden = !restaurant.hidden || !links.hidden || !documents.hidden;
        advanced.hidden = !editing || documents.hidden || !document.body.dataset.userId
            || !!list.querySelector('[data-document-logical-kind] .source-pending');
    }

    async function beginEditing() {
        const current = session;
        const {state} = current;
        if (state.quick || !canEdit(state) || !state.projectionReady || state.notesBusy) return;
        edit.disabled = true;
        try {
            const {startQuickEdit} = await import('./recipe-preview-edit.js');
            if (session !== current || current.closing) return;
            current.snapshot = recipeEditorCurrentSaveSnapshot();
            await startQuickEdit(state);
            if (session !== current || current.closing) return;
            sync();
            drawer.querySelector('[data-close-sources]').focus({preventScroll:true});
        } catch (error) {
            editor.notice(error.message || 'Could not open Quick Edit.');
        } finally {
            edit.disabled = false;
        }
    }

    function open(state, add) {
        if (session || !state.projectionReady || state.aiBusy) return;
        const homes = [message, restaurant, list, advanced].map(node => {
            const marker = document.createComment('Source Information');
            node.before(marker);
            return () => marker.replaceWith(node);
        });
        session = {state, homes, expanded: restaurant.open, snapshot: state.quick ? recipeEditorCurrentSaveSnapshot() : null};
        for (const {title, button} of fields) title.after(button);
        body.prepend(message, restaurant);
        additions.before(list, advanced);
        advanced.open = false;
        list.prepend(links);
        list.querySelector('[data-document-logical-kind]').before(documents);
        restaurant.open = true;
        syncRecipeEditDocumentRows();
        updateRecipeEditRestaurantCard();
        drawer.showModal();
        body.scrollTop = 0;
        if (add && !state.quick) beginEditing();
    }

    async function close() {
        if (!session || session.closing || !editor.beforeSave()) return;
        session.closing = true;
        hideHelp();
        drawer.classList.add('is-closing');
        await Promise.allSettled(drawer.getAnimations().map(animation => animation.finished));
        const {state, homes, expanded, snapshot} = session;
        for (const field of fields) {
            describe(field);
            field.button.remove();
        }
        session = null;
        drawer.close();
        drawer.classList.remove('is-closing');
        restaurant.open = expanded;
        restaurant.hidden = false;
        advanced.hidden = false;
        advanced.open = false;
        body.prepend(links, documents);
        homes.forEach(restore => restore());
        editor.notice();
        editor.render();
        if (state.quick && snapshot !== recipeEditorCurrentSaveSnapshot()) {
            await state.quick.refresh('Edit Source Information');
        }
        state.sourceTrigger.button.focus({preventScroll:true});
        state.sourceTrigger.hide();
    }

    function dismiss() {
        if (!session) return false;
        if (activeHelp) hideHelp();
        else if (drawer.querySelector('[data-restaurant-edit-modal]:not([hidden])')) closeRecipeRestaurantSourceModal();
        else close();
        return true;
    }

    edit.onclick = beginEditing;
    drawer.querySelectorAll('[data-close-sources]').forEach(button => button.onclick = close);
    drawer.oncancel = event => {
        event.preventDefault();
        dismiss();
    };
    drawer.onclick = event => {
        if (event.target === drawer && event.clientX < drawer.getBoundingClientRect().left) close();
    };
    return {createTrigger, decorate, sync, dismiss};
})();
