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

    function decorate(state) {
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
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'preview-source-details';
        button.setAttribute('aria-haspopup', 'dialog');
        button.setAttribute('aria-controls', drawer.id);
        button.innerHTML = recipeEditSvgIcon(hasData ? 'info' : 'plus');
        button.append(hasData ? 'Source Details' : 'Add Source');
        button.onclick = () => open(state, !hasData);
        line.append(button);
    }

    function sync() {
        if (!session) return;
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
        session = {state, homes, expanded: restaurant.open, snapshot: recipeEditorCurrentSaveSnapshot()};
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
        drawer.classList.add('is-closing');
        await Promise.allSettled(drawer.getAnimations().map(animation => animation.finished));
        const {state, homes, expanded, snapshot} = session;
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
        state.page.querySelector('.preview-source-details')?.focus({preventScroll:true});
    }

    function dismiss() {
        if (!session) return false;
        if (drawer.querySelector('[data-restaurant-edit-modal]:not([hidden])')) closeRecipeRestaurantSourceModal();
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
    return {decorate, sync, dismiss};
})();
