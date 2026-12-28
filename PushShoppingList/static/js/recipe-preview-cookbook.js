import {action, dialog, fitDialog, input, select, setInput} from './recipe-preview-edit-controls.js';
import {createPreviewPicker} from './recipe-preview-picker.js';
import {bindMobileAssignment, countText} from './recipe-preview-assignment.js';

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
            cookbookId: cookbook.id, cookbookName: cookbook.name, cookbookUnclassified: '0', recipeCount: '0',
        });
        button.onclick = () => moveRecipeLogCookbook(button);
        menu.insertBefore(button, menu.querySelector('[data-recipe-edit-cookbook-delete]'));
    }
    ensureImportCookbookMenuOption(cookbook);
}

function cookbookFields(book, options) {
    return '<div class="quick-cookbook">'
        + '<div class="quick-cookbook-row">' + select('Cookbook','book',book.cookbook_id,options) + '</div>'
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

    function setOpen(open, suggestion = '') {
        clearMessage();
        success.textContent = '';
        newBook.value = suggestion;
        panel.inert = !open;
        book.disabled = done.disabled = open;
        const search = form.elements.bookSearch;
        if (search) {
            search.disabled = open;
            form.querySelector('[data-clear-book]').disabled = open;
        }
        if (!open) fields.scrollTop = 0;
        const trigger = form.querySelector('[data-assignment-field="book"]');
        if (trigger) {
            form.classList.toggle('creating-book', open);
            form.querySelector('h2').textContent = open ? 'New Cookbook' : 'Cookbook assignment';
        }
        (open ? newBook : trigger || search).focus({preventScroll:true});
    }

    function selectBook(id, text) {
        book.value = id;
        book.dispatchEvent(new Event('change'));
        setOpen(false);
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
            books.set(cookbook.id, {cookbookName: cookbook.name, recipeCount: '0'});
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
        cancel.disabled = create.disabled = value;
    }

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

    // Scroll only the dialog as the keyboard shrinks the space above its footer.
    const observer = new ResizeObserver(() => {
        const active = document.activeElement;
        if (!fields.contains(active)) return;
        if (panel.inert && !box.classList.contains('mobile-assignment')) return;
        const target = panel.inert ? active.closest('label') || active : panel;
        const area = fields.getBoundingClientRect();
        const controls = target.getBoundingClientRect();
        const overflow = controls.bottom - area.bottom + 6;
        if (controls.top < area.top) {
            fields.scrollTop -= area.top - controls.top + 6;
        } else if (overflow > 0 && controls.top > area.top) {
            fields.scrollTop += Math.min(overflow, controls.top - area.top);
        }
    });
    observer.observe(fields);
    observer.observe(panel);
    box.addEventListener('close', () => observer.disconnect(), {once:true});

    fitDialog(box);
    return suggestion => setOpen(true, suggestion);
}

const esc = recipePreviewEscapeHtml;

function bindCookbookPicker(book, cookbookChoices, openBook) {
    // The select owns the draft ID. Search text can never reassign a recipe.
    const label = book.closest('label');
    label.hidden = true;
    label.insertAdjacentHTML('afterend',
        input('Cookbook','bookSearch','','autofocus placeholder="Search cookbooks" spellcheck="false"')
        + '<button type="button" data-clear-book data-quick-picker="cookbook" aria-label="Clear cookbook search">×</button>');
    const field = book.form.elements.bookSearch;
    const clear = book.form.querySelector('[data-clear-book]');
    const selectedName = () => book.selectedOptions[0]?.text || '';
    function sync() {
        field.value = selectedName();
        clear.hidden = !field.value;
    }
    const create = action('+ Create New Cookbook', () => {
        const query = field.value.trim();
        closeRecipeEditRowMenus();
        openBook(query === selectedName() ? '' : query);
    });
    create.tabIndex = -1;
    const picker = createPreviewPicker(book.closest('dialog'), {
        kind:'cookbook', title:'Cookbooks', footer:create, chevron:false, openOnFocus:false,
        empty:'No matching cookbooks.',
        options(value, filter) {
            clear.hidden = !value;
            const matches = cookbookChoices(filter ? value : '');
            return {matches,status:matches.length + (matches.length === 1 ? ' cookbook' : ' cookbooks')};
        },
        optionHtml({value, label, detail}, id) {
            return `<button type="button" id="${id}" role="option" tabindex="-1" aria-selected="${value === book.value}"
                class="recipe-edit-restaurant-selector-option"><strong>${esc(label)}</strong>${detail ? '<small>' + esc(detail) + '</small>' : ''}</button>`;
        },
        onClose:sync,
        onSelect:(_,option) => setInput(book, option.value),
    });
    picker.bind(field);
    clear.onmousedown = event => event.preventDefault();
    clear.onclick = () => {
        field.value = '';
        field.focus({preventScroll:true});
        picker.show(field);
    };
    book.addEventListener('change', sync);
    sync();
}

function assignmentOption(item, id) {
    const {name, selected, count, code, symbol} = item;
    const usage = countText(count);
    return `<button type="button" id="${id}" role="option" tabindex="-1" aria-selected="${selected}"
        class="recipe-edit-ingredient-master-option${selected ? ' is-selected' : ''}">
        ${code ? '<strong>' + esc(code) + '</strong>' : recipeEditSvgIcon('folder')}
        <span>${esc(name)}</span><span>${esc(code ? symbol : usage)}</span>
        <span class="recipe-edit-ingredient-master-check" aria-hidden="true">${recipeEditSvgIcon('check')}</span>
    </button>`;
}

function bindAssignmentPickers(form, books, openBook) {
    const box = form.closest('dialog');
    const {book, section, currency} = form.elements;
    function cookbookChoices(value) {
        const query = normalizeImportCookbookName(value);
        return [...book.options].filter(option => normalizeImportCookbookName(option.text).includes(query))
            .map(option => ({value:option.value, label:option.text, detail:countText(books.get(option.value)?.recipeCount)}));
    }

    // The editor renders these rows in two menus. Keep the cookbook's order and
    // use its original spelling even when the same name is typed differently.
    const sections = new Map();
    function choices() {
        if (!sections.has(book.value)) sections.set(book.value, new Map());
        return sections.get(book.value);
    }
    const key = recipeEditorMenuSectionKey;
    for (const menu of recipeEditorMenuSectionMenus()) {
        for (const row of menu.querySelectorAll('[data-recipe-edit-menu-section-row]')) {
            const {cookbookId,menuSection,recipeCount} = row.dataset;
            const name = menuSection?.trim();
            if (!name) continue;
            if (!sections.has(cookbookId)) sections.set(cookbookId, new Map());
            const entries = sections.get(cookbookId);
            if (!entries.has(key(name))) entries.set(key(name),{name,count:recipeCount === undefined ? null : Number(recipeCount)});
        }
    }
    const canonical = value => choices().get(key(value))?.name || value.trim();
    function stageSection(value) {
        const name = canonical(value);
        if (name && !choices().has(key(name))) choices().set(key(name),{name});
        setInput(section,name);
    }
    // Keep the same interaction model until dismissal, even if the keyboard resizes the viewport.
    if (matchMedia('(max-width: 1099px)').matches) {
        bindMobileAssignment(form, cookbookChoices, choices, stageSection, openBook);
        return;
    }
    bindCookbookPicker(book, cookbookChoices, openBook);
    for (const field of [section,currency]) field.closest('label').classList.add('quick-picker-lookup');
    const create = action('Create New Section', () => {
        const name = section.value.trim();
        closeRecipeEditRowMenus();
        if (name && !choices().has(key(name))) return stageSection(name);
        dialog('Create new section',input('Section name','name','','required autocomplete="off"')
            + '<small>The section will be added when you save the recipe.</small>', data => {
            if (!data.name.trim()) return 'Enter a section name.';
            stageSection(data.name);
        });
    },'plus','Create New Section');
    create.tabIndex = -1;
    const sectionPicker = createPreviewPicker(box, {
        kind:'section', title:'Cookbook Sections', footer:create, optionHtml:assignmentOption,
        empty:'No matching sections. Type a new section name or create one below.',
        options(value,filter) {
            const query = filter ? key(value) : '';
            const matches = [...choices()].filter(([id]) => id.includes(query))
                .map(([id,entry]) => ({...entry,selected:id === key(value)}));
            create.hidden = !!query && choices().has(query);
            return {matches,status:matches.length === 1 ? '1 section' : matches.length + ' sections'};
        },
        onClose(field,cancelled,initial) { field.value = cancelled ? initial : canonical(field.value); },
    });
    sectionPicker.bind(section);
    book.addEventListener('change', () => {
        closeRecipeEditRowMenus();
        section.value = canonical(section.value);
    });

    const currencies = RECIPE_EDIT_MENU_PRICE_CURRENCIES;
    const validCode = value => currencies.find(item => item.code === value.trim().toUpperCase())?.code;
    let selectedCode = currency.value;
    createPreviewPicker(box, {
        kind:'currency', title:'Currencies', optionHtml:assignmentOption,
        empty:'No matching currencies. Search by code, name or symbol.',
        options(value,filter) {
            const query = filter ? value.trim() : '';
            const rank = item => item.code === query.toUpperCase() ? 0 : item.code === selectedCode ? 1 : 2;
            const matches = RECIPE_EDIT_CURRENCY_CATALOG.searchCurrencies(query)
                .map(item => ({...item,selected:item.code === selectedCode}))
                .sort((a,b) => rank(a) - rank(b));
            return {matches,status:query ? matches.length + (matches.length === 1 ? ' match' : ' matches') : 'Code, name or symbol'};
        },
        onSelect(field,item) {
            selectedCode = item.code;
            setInput(field,selectedCode);
        },
        onClose(field,cancelled) {
            if (!cancelled) selectedCode = validCode(field.value) || selectedCode;
            currency.value = selectedCode;
        },
    }).bind(currency);
}

export function editAssignment(original, refresh) {
    const book = assignment();
    const buttons = recipeEditorCookbookMenuButtons(byId('recipeEditCookbookField'), '[data-recipe-edit-cookbook-option]');
    const books = new Map(buttons.filter(button => !button.disabled).map(button => [button.dataset.cookbookId,button.dataset]));
    const options = Array.from(books, ([id,b]) => [id,b.cookbookName]);
    if (!books.has(book.cookbook_id)) options.unshift([book.cookbook_id,book.cookbook_name || 'Unassigned']);
    const currency = byId('recipeEditMenuPriceCurrency');
    const price = byId('recipeEditMenuPrice');
    dialog('Cookbook assignment', cookbookFields(book, options)
        + input('Section','section',currentRecipeEditorMenuSectionValue(),'placeholder="Choose or type a section"')
        + '<div class="quick-grid">'
        + input('Menu price (optional)','price',price.value,'inputmode="decimal"')
        + input('Currency','currency',currency.value || DEFAULT_RECIPE_EDIT_MENU_PRICE_CURRENCY,
            'spellcheck="false" autocapitalize="characters"') + '</div>',
    data => {
        const target = books.get(data.book);
        if (data.currency !== currency.value && !RECIPE_EDIT_MENU_PRICE_CURRENCIES.some(c => c.code === data.currency)) {
            return 'Select a supported currency.';
        }
        if (data.price.trim() && !recipeMenuPriceAmountValue(data.price, data.currency)) return 'Enter a valid price.';
        const sectionChanged = currentRecipeEditorMenuSectionValue() !== data.section.trim();
        if (target && data.book !== book.cookbook_id) {
            // The editor registers its current section in the destination when switching.
            if (sectionChanged) recipeEditorMenuSectionInput().value = data.section.trim();
            setRecipeEditorCookbook({cookbook_id: data.book, cookbook_name: target.cookbookName,
                cookbook_is_unclassified: target.cookbookUnclassified === '1'}, recipeEditorCurrentUrl());
            if (data.book === original.cookbook_id) delete byId('recipeEditForm').dataset.pendingCookbookId;
            else byId('recipeEditForm').dataset.pendingCookbookId = data.book;
        }
        if (sectionChanged) setRecipeEditorMenuSectionValue(data.section, {userSelected: true});
        syncRecipeEditCurrencyControl(currency, data.currency);
        setInput(price, data.price.trim());
        refresh();
    }, form => {
        const openBook = setupCookbookCreation(form, books);
        bindAssignmentPickers(form, books, openBook);
    });
}
