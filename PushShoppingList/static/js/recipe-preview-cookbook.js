import {dialog, input, select, setInput} from './recipe-preview-edit-controls.js';

const byId = id => document.getElementById(id);

export function assignment() {
    const control = byId('recipeEditCookbookField');
    return {cookbook_id: currentRecipeEditorCookbookId(), cookbook_name: control.dataset.currentCookbookName,
        cookbook_is_unclassified: control.querySelector('.recipe-edit-cookbook-value')?.classList.contains('is-unclassified')};
}

// Register the destination without refreshing the mounted editor or moving the recipe.
function registerCookbook(cookbook) {
    const field = byId('recipeEditCookbookField');
    for (const menu of recipeEditorCookbookMenus(field)) {
        const entries = menu.querySelectorAll('[data-recipe-edit-cookbook-option]');
        if ([...entries].some(button => button.dataset.cookbookId === cookbook.id)) continue;
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = cookbook.name;
        Object.assign(button.dataset, {
            recipeEditCookbookAction: '', recipeEditCookbookOption: '', recipeUrl: field.dataset.recipeUrl,
            cookbookId: cookbook.id, cookbookName: cookbook.name, cookbookUnclassified: '0',
        });
        button.onclick = () => moveRecipeLogCookbook(button);
        menu.insertBefore(button, menu.querySelector('[data-recipe-edit-cookbook-delete]'));
    }
    ensureImportCookbookMenuOption(cookbook);
}

function cookbookFields(book, options) {
    return '<div class="quick-cookbook">'
        + '<div class="quick-cookbook-row">' + select('Cookbook','book',book.cookbook_id,options)
        + '<button type="button" data-new-book aria-expanded="false" aria-controls="quick-new-book" aria-label="New Cookbook">'
        + recipeEditSvgIcon('plus') + '<span>New<span class="quick-cookbook-long"> Cookbook</span></span></button></div>'
        + '<div class="quick-cookbook-panel" id="quick-new-book" inert><div><div class="quick-cookbook-fields">'
        + input('New cookbook name','newBook','','autocomplete="off" enterkeyhint="done" aria-describedby="quick-book-message"')
        + '<div id="quick-book-message" role="status"></div>'
        + '<div class="quick-cookbook-actions"><button type="button" data-cancel-book>Cancel</button>'
        + '<button type="button" class="is-primary" data-create-book>Create</button></div>'
        + '</div></div></div><div class="quick-cookbook-success" role="status"></div></div>';
}

function setupCookbookCreation(form, books) {
    const box = form.closest('dialog');
    box.classList.add('quick-assignment');
    const fields = form.querySelector('.quick-fields');
    const {book, newBook} = form.elements;
    const toggle = form.querySelector('[data-new-book]');
    const panel = form.querySelector('.quick-cookbook-panel');
    const cancel = panel.querySelector('[data-cancel-book]');
    const create = panel.querySelector('[data-create-book]');
    const done = form.querySelector('button[type=submit]');
    const message = panel.querySelector('[role=status]');
    const success = form.querySelector('.quick-cookbook-success');
    let duplicate = null;
    let busy = false;

    function clearMessage() {
        message.textContent = '';
        duplicate = null;
        newBook.removeAttribute('aria-invalid');
        create.textContent = 'Create';
    }

    function setOpen(open, focus = toggle) {
        clearMessage();
        success.textContent = '';
        newBook.value = '';
        panel.inert = !open;
        toggle.setAttribute('aria-expanded', String(open));
        book.disabled = done.disabled = open;
        if (!open) fields.scrollTop = 0;
        (open ? newBook : focus).focus({preventScroll:true});
    }

    function selectBook(id, text) {
        book.value = id;
        book.dispatchEvent(new Event('change'));
        setOpen(false, book);
        success.textContent = text;
    }

    function offerExisting(name, id) {
        duplicate = {name, id};
        message.textContent = 'A cookbook named “' + name + '” already exists.';
        create.textContent = 'Select Existing Cookbook';
    }

    function invalid(text) {
        message.textContent = text;
        newBook.setAttribute('aria-invalid', 'true');
        newBook.focus();
    }

    async function submit() {
        if (busy || panel.inert) return;
        const name = newBook.value.trim();
        if (!name) return invalid('Enter a cookbook name.');
        if (Array.from(name).length > 120) return invalid('Use 120 characters or fewer.');
        if (/[\x00-\x1f\x7f]/.test(name)) return invalid('Remove control characters from the name.');

        if (duplicate?.id) return selectBook(duplicate.id, 'Selected “' + duplicate.name + '”.');
        const match = [...book.options].find(option => option.value
            && normalizeImportCookbookName(option.text) === normalizeImportCookbookName(name));
        if (match) return offerExisting(match.text, match.value);

        // A duplicate may have been created elsewhere since the editor loaded.
        const reuse = Boolean(duplicate);
        const data = new FormData();
        data.set('name', name);
        if (reuse) data.set('reuse_existing', '1');
        setBusy(true);
        message.textContent = '';
        create.textContent = reuse ? 'Selecting…' : 'Creating…';
        try {
            const {cookbook} = await submitCookbookApi('/api/cookbooks', data);
            if (!cookbook?.id || !cookbook.name) throw new Error();
            registerCookbook(cookbook);
            if (!box.open) return;
            books.push({cookbookId: cookbook.id, cookbookName: cookbook.name});
            book.add(new Option(cookbook.name, cookbook.id));
            selectBook(cookbook.id, reuse ? 'Selected “' + cookbook.name + '”.' : 'Cookbook “' + cookbook.name + '” created.');
        } catch (error) {
            if (error.status === 400 && /already exists/i.test(error.message)) offerExisting(name);
            else if ([401,403].includes(error.status)) message.textContent = 'Please sign in again to create a cookbook.';
            else message.textContent = 'Could not add the cookbook. Check your connection and try again.';
        } finally {
            setBusy(false);
            create.textContent = duplicate ? 'Select Existing Cookbook' : 'Create';
        }
    }

    function setBusy(value) {
        busy = value;
        newBook.readOnly = value;
        for (const button of [toggle, cancel, create]) button.disabled = value;
    }

    toggle.onclick = () => setOpen(panel.inert);
    cancel.onclick = () => setOpen(false);
    create.onclick = submit;
    newBook.oninput = clearMessage;
    book.addEventListener('change', () => { success.textContent = ''; });
    newBook.onkeydown = event => {
        if (event.key !== 'Enter' || event.isComposing) return;
        event.preventDefault();
        submit();
    };
    box.addEventListener('cancel', event => {
        if (panel.inert) return;
        event.preventDefault();
        if (!busy) setOpen(false);
    });

    // Keep the inline controls in view as the panel expands or the keyboard opens.
    // Only scroll the dialog, leaving the recipe underneath at its reading position.
    const observer = new ResizeObserver(() => {
        if (panel.inert || !panel.contains(document.activeElement)) return;
        const area = fields.getBoundingClientRect();
        const controls = panel.getBoundingClientRect();
        const overflow = controls.bottom - area.bottom + 6;
        if (overflow > 0 && controls.top > area.top) {
            fields.scrollTop += Math.min(overflow, controls.top - area.top);
        }
    });
    observer.observe(fields);
    observer.observe(panel);
    box.addEventListener('close', () => observer.disconnect(), {once:true});

    // On phones the on-screen keyboard can shrink only the visual viewport.
    const viewport = window.visualViewport;
    if (viewport) {
        const fit = () => {
            box.style.setProperty('--book-height', viewport.height + 'px');
            box.style.setProperty('--book-top', viewport.offsetTop + 'px');
        };
        fit();
        viewport.addEventListener('resize', fit);
        viewport.addEventListener('scroll', fit);
        box.addEventListener('close', () => {
            viewport.removeEventListener('resize', fit);
            viewport.removeEventListener('scroll', fit);
        }, {once:true});
    }
}

export function editAssignment(original, refresh) {
    const book = assignment();
    const books = recipeEditorCookbookMenuButtons(byId('recipeEditCookbookField'), '[data-recipe-edit-cookbook-option]')
        .filter(button => !button.disabled).map(button => button.dataset);
    const options = books.map(b => [b.cookbookId,b.cookbookName]);
    if (!options.some(([id]) => id === book.cookbook_id)) options.unshift([book.cookbook_id,book.cookbook_name || 'Unassigned']);
    const sections = recipeEditorMenuSectionMenus().flatMap(menu => [...menu.querySelectorAll('[data-recipe-edit-menu-section-row]')]);
    const currency = byId('recipeEditMenuPriceCurrency');
    const price = byId('recipeEditMenuPrice');
    dialog('Cookbook assignment', cookbookFields(book, options)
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
        setupCookbookCreation(form, books);
        const update = () => byId('quick-sections').replaceChildren(...sections
            .filter(row => row.dataset.cookbookId === form.elements.book.value)
            .map(row => new Option(row.dataset.menuSection)));
        form.elements.book.onchange = update;
        update();
    });
}
