/* Reader-only controls. Relationship notes never enter the recipe draft or printable model. */
function recipeRelationshipDialog({state, make, button, links, search, save, signal, trigger, row, mode}) {
    const editing = !!row?.relationship;
    const removing = mode === 'remove';
    const original = row?.relationship;
    const source = {title:state.model.title, image:state.page.querySelector('[data-preview-image] > img')?.src};
    let selected = row, pending = false, timer, lookup;
    const dialog = make('dialog','recipe-relationship');
    dialog.setAttribute('aria-labelledby','relationship-title');
    const header = make('header');
    const title = make('h2','',removing ? 'Remove relationship?' : editing ? 'Edit relationship' : 'Link Recipe');
    title.id = 'relationship-title';
    const close = button('×','relationship-close');
    close.setAttribute('aria-label','Close');
    header.append(title,close);
    const body = make('div','relationship-fields');
    const error = make('div','relationship-error');
    error.setAttribute('role','alert');
    const footer = make('footer');
    const cancel = button('Cancel');
    const submit = button(removing ? 'Remove Relationship' : editing ? 'Save Changes' : 'Link Recipe',
        removing ? 'relationship-remove' : 'relationship-save');
    footer.append(error,cancel,submit);
    dialog.append(header,body,footer);

    function describe(node, recipe, caption) {
        const photo = make('span','relationship-thumb');
        photo.innerHTML = recipePreviewIcon('image');
        if (recipe.image && (/^\/(?!\/)/.test(recipe.image) || recipePreviewWebUrl(recipe.image)
                || (recipe === source && /^(blob:|data:image\/)/.test(recipe.image)))) {
            const image = make('img');
            image.alt = '';
            image.loading = 'lazy';
            image.onerror = () => image.remove();
            image.src = recipe.image;
            photo.append(image);
        }
        const text = make('span');
        text.append(make('strong','',recipe.title));
        if (caption) text.append(make('small','',caption));
        node.append(photo,text);
    }
    const current = make('div','relationship-row');
    describe(current,source,'Current recipe');
    const choice = make('div','relationship-row relationship-selected');
    const find = make('div','relationship-picker');
    const query = make('input');
    query.type = 'search';
    query.maxLength = 200;
    query.autocomplete = 'off';
    query.placeholder = 'Search by recipe or cookbook';
    query.id = 'relationship-search';
    const label = make('label','','Choose a recipe');
    label.htmlFor = query.id;
    const results = make('div','relationship-results');
    results.id = 'relationship-results';
    query.setAttribute('aria-controls',results.id);
    const hint = make('small');
    hint.setAttribute('role','status');
    find.append(label,query,hint,results);

    const type = make('select');
    type.id = 'relationship-type';
    const categories = new Map(links.types.map(item => [item.value,item]));
    for (const item of links.types) type.add(new Option(item.label,item.value));
    type.value = original?.type || 'related';
    const typeLabel = make('label','','Relationship');
    typeLabel.htmlFor = type.id;
    const explanation = make('small');
    explanation.id = 'relationship-description';
    type.setAttribute('aria-describedby',explanation.id);
    const preview = make('div','relationship-example');
    preview.setAttribute('aria-live','polite');
    const note = make('textarea');
    note.id = 'relationship-note';
    note.value = original?.note || '';
    note.rows = 2;
    note.maxLength = links.limit;
    note.placeholder = 'Why do these recipes go together?';
    const noteLabel = make('label','','Note (optional)');
    noteLabel.htmlFor = note.id;
    const counter = make('small');
    noteLabel.append(counter);
    if (removing) {
        body.append(make('p','','Remove the relationship between ' + source.title + ' and ' + row.title + '?'),
            make('p','','Both recipes will remain in your library.'));
    } else {
        const relation = make('div');
        relation.append(typeLabel,type,explanation);
        const notes = make('div');
        notes.append(noteLabel,note,make('small','','This note appears on both recipes.'));
        body.append(current,find,choice,relation,preview,notes);
    }

    const changed = () => !removing && (type.value !== (original?.type || 'related')
        || note.value.trim() !== (original?.note || '') || selected !== row);
    function sync() {
        const item = categories.get(type.value);
        explanation.textContent = item.description;
        counter.textContent = note.value.length + ' / ' + links.limit;
        submit.disabled = pending || !selected || (editing && !removing && !changed());
        preview.hidden = !selected;
        if (!selected) return;
        const line = (left, relation, right) => {
            const verb = {uses:'uses',used_in:'is used in',variation:'is a variation of',
                has_variation:'has a variation called',related:'is related to',alternative:'is an alternative to',
                meal:'is part of a meal with'}[relation.value] || relation.label.toLowerCase();
            const text = make('div');
            text.append(left + ' ',make('strong','',verb),' ' + right);
            return text;
        };
        preview.replaceChildren(line(source.title,item,selected.title),
            line(selected.title,categories.get(item.inverse),source.title));
    }
    type.onchange = note.oninput = sync;
    function select(recipe) {
        selected = recipe;
        choice.hidden = !recipe;
        find.hidden = !!recipe;
        choice.replaceChildren();
        error.textContent = '';
        if (recipe) {
            describe(choice,recipe,recipe.cookbook || 'Selected recipe');
            if (!editing) {
                const change = button('Change');
                change.onclick = () => {
                    select(null);
                    query.focus();
                    query.select();
                    schedule();
                };
                choice.append(change);
            }
        }
        sync();
    }

    async function populate(offset = 0) {
        lookup?.abort();
        lookup = new AbortController();
        const abort = lookup.signal;
        hint.textContent = 'Searching…';
        try {
            const page = await search(query.value.trim(),offset,abort);
            if (abort.aborted) return;
            hint.textContent = !offset && !page.recipes.length ? 'No matching recipes. Try another name.' : '';
            results.querySelector('.relationship-more')?.remove();
            for (const recipe of page.recipes) {
                const option = button('','relationship-row');
                describe(option,recipe,[recipe.cookbook,recipe.classification].filter(Boolean).join(' · '));
                if (recipe.linked) {
                    option.disabled = true;
                    option.append(make('small','','Already linked'));
                } else {
                    option.onclick = () => {
                        select(recipe);
                        type.focus();
                    };
                }
                results.append(option);
            }
            if (page.more) {
                const more = button('Show more','relationship-more');
                more.onclick = () => populate(offset + page.recipes.length);
                results.append(more);
            }
            if (offset) results.children[offset]?.focus();
        } catch {
            if (abort.aborted) return;
            hint.textContent = 'Could not search your library.';
            results.querySelector('.relationship-more')?.remove();
            const retry = button('Retry','relationship-more');
            retry.onclick = () => populate(offset);
            results.append(retry);
        }
    }
    function schedule() {
        clearTimeout(timer);
        lookup?.abort();
        results.replaceChildren();
        hint.textContent = 'Searching…';
        timer = setTimeout(populate,220);
    }
    query.oninput = schedule;
    find.onkeydown = event => {
        const options = [query,...results.querySelectorAll('button:enabled')];
        const index = options.indexOf(event.target);
        if (event.key === 'Enter' && !index) {
            event.preventDefault();
            options[1]?.click();
        } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            event.preventDefault();
            options.at((index + (event.key === 'ArrowDown' ? 1 : -1)) % options.length)?.focus();
        }
    };

    function dispose() {
        clearTimeout(timer);
        lookup?.abort();
        signal.removeEventListener('abort',dispose);
        dialog.close();
        dialog.remove();
        if (!signal.aborted) (trigger.isConnected ? trigger :
            state.page.querySelector('.related-tabs [aria-selected=true]'))?.focus({preventScroll:true});
    }
    function dismiss() {
        if (!pending && (!changed() || window.confirm('Discard your relationship changes?'))) dispose();
    }
    close.onclick = cancel.onclick = dismiss;
    dialog.oncancel = event => {
        event.preventDefault();
        dismiss();
    };
    dialog.onkeydown = event => {
        if (event.key === 'Escape') {
            event.preventDefault();
            event.stopPropagation();
            dismiss();
        }
    };
    submit.onclick = async () => {
        if (pending || submit.disabled) return;
        error.textContent = '';
        pending = true;
        body.inert = close.disabled = cancel.disabled = submit.disabled = true;
        try {
            await save(selected,removing ? null : {type:type.value,note:note.value.trim()});
            if (!signal.aborted) dispose();
        } catch (ex) {
            if (signal.aborted) return;
            pending = body.inert = close.disabled = cancel.disabled = false;
            error.textContent = ex.message;
            sync();
            submit.focus();
        }
    };
    select(row);
    document.body.append(dialog);
    signal.addEventListener('abort',dispose,{once:true});
    dialog.showModal();
    (removing ? cancel : mode === 'note' ? note : selected ? type : query).focus();
    if (!selected) void populate();
}
