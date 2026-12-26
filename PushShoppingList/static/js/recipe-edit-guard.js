// The loaded revision stays outside the recipe draft, snapshots, undo and PDF data.
globalThis.recipeEditGuard = (() => {
    const form = () => document.getElementById('recipeEditForm');
    const quick = () => typeof integratedRecipePreview === 'undefined' ? null : integratedRecipePreview?.quick;
    const channel = window.BroadcastChannel && new BroadcastChannel('pantry-recipe-saves');
    const labels = {
        saved: '✓ All changes saved', dirty: '● Unsaved changes', saving: 'Saving…',
        failed: 'Save failed', stale: 'Newer version available',
    };
    let leaving = false, opening = false;

    function render(editor = form()) {
        if (!editor) return;
        const data = editor.dataset;
        const dirty = data.recipeEditDirty === 'true' || data.pendingCookbookId || quick()?.images.size;
        const status = data.saving === 'true' ? 'saving' : data.staleRecipe ? 'stale'
            : data.saveFailed && dirty ? 'failed' : dirty ? 'dirty' : 'saved';
        document.querySelectorAll('[data-recipe-save-state]').forEach(area => {
            if (area.dataset.state === status) return;
            area.dataset.state = status;
            area.textContent = labels[status];
            if (status === 'failed' || status === 'stale') {
                const action = document.createElement('button');
                action.type = 'button';
                action.textContent = status === 'failed' ? 'Retry' : 'Review changes';
                action.onclick = () => status === 'failed' ? save() : conflict();
                area.append(action);
            }
        });
    }

    function loaded(editor, recipe) {
        if (!editor) return;
        const data = editor.dataset;
        if (recipe.edit_revision !== data.editRevision) delete data.staleRecipe;
        data.editRevision = recipe.edit_revision || '';
        delete data.saveFailed;
        render(editor);
    }

    function accepted(editor, recipe) {
        const previous = editor.dataset.editRevision;
        loaded(editor, recipe);
        // An opaque, workspace-specific revision is enough to identify affected
        // tabs. Never send a recipe, URL, account or profile on this channel.
        if (previous && previous !== recipe.edit_revision) channel?.postMessage(previous);
    }

    function changed(editor, show = false) {
        editor.dataset.staleRecipe = 'true';
        render(editor);
        if (show) conflict();
    }
    if (channel) channel.onmessage = ({data}) => {
        const editor = form();
        if (!data || !editor || editor.dataset.editRevision !== data) return;
        invalidateRecipeEditorCache();
        changed(editor, editor.dataset.recipeEditDirty === 'true' && !document.querySelector('dialog[open]'));
    };

    async function promptUser(title, message, actions) {
        if (opening || document.querySelector('.recipe-guard-dialog[open]')) return;
        opening = true;
        try {
            const {dialog} = await import('./recipe-preview-edit-controls.js');
            dialog(title, '', () => {}, fields => {
                const box = fields.closest('dialog');
                box.classList.add('recipe-guard-dialog');
                fields.querySelector('.quick-fields').textContent = message;
                const footer = fields.querySelector('footer');
                footer.replaceChildren();
                for (const [name,run,style] of actions) {
                    const button = document.createElement('button');
                    button.type = 'button';
                    button.textContent = name;
                    if (style) button.className = style;
                    button.onclick = () => {
                        box.close();
                        if (run) run();
                    };
                    footer.append(button);
                }
            });
        } finally {
            opening = false;
        }
    }

    function discardAndNavigate(go) {
        leaving = true;
        window.setTimeout(() => { leaving = false; }, 1000);
        go();
    }

    function conflict() {
        const url = recipeEditPageUrl(document.getElementById('recipeEditOriginalUrl').value) + '#recipe-preview';
        return promptUser('Newer recipe available',
            'This recipe was updated in another tab. Your current edits have been preserved. Review the saved recipe in a separate tab before deciding what to keep.', [
                ['Keep Editing'],
                ['Reload Saved Version', () => {
                    if (window.confirm('Discard your current edits and load the latest saved recipe?')) {
                        discardAndNavigate(() => recipeEditorStandalonePageIsActive() ? location.reload() : location.assign(url));
                    }
                }],
                ['Review Latest Version', () => window.open(url, '_blank', 'noopener'), 'is-primary'],
            ]);
    }

    async function save() {
        if (form()?.dataset.staleRecipe) { conflict(); return false; }
        const result = await (quick() ? quick().commit() : saveRecipeEditor());
        return !!result && !recipeEditorHasUnsavedChanges();
    }

    function confirmLeave(discard, saved = discard) {
        if (form()?.dataset.saving === 'true') return;
        return promptUser('Unsaved recipe changes',
            'Save your changes before leaving? Discarding changes removes your edits from this draft.', [
                ['Continue Editing'],
                ['Discard Changes', discard, 'is-destructive'],
                ['Save Changes', async () => { if (await save()) saved(); }, 'is-primary'],
            ]);
    }

    document.addEventListener('click', event => {
        if (event.defaultPrevented || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        const link = event.target.closest('a[href]');
        if (!link || link.matches('#shoppingReview [data-source]') || link.hasAttribute('download') || (link.target && link.target !== '_self')) return;
        const url = new URL(link.href, location.href);
        if (!['http:', 'https:'].includes(url.protocol) ||
            (url.pathname === location.pathname && url.origin === location.origin && url.search === location.search)) return;
        const editor = form();
        if (!editor || !document.querySelector('#recipePreviewPage, #recipeEditModal.open')) return;
        if (!recipeEditorHasUnsavedChanges(editor) && !quick()?.dirty()) return;
        event.preventDefault();
        event.stopImmediatePropagation();
        confirmLeave(() => discardAndNavigate(() => location.assign(url)));
    }, true);

    return {render, loaded, accepted, confirmLeave, discardAndNavigate, get leaving() { return leaving; },
        rejected(editor, data) {
            if (data.error !== 'stale_recipe') return false;
            hideRecipeSaveProgressOverlay();
            changed(editor, true);
            return true;
        },
        attach(editor, payload) {
            if (editor.dataset.editRevision) payload.expected_revision = editor.dataset.editRevision;
        },
    };
})();
