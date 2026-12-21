/* A single dialog keeps the assignment draft mounted while a phone picker is open. */
import {setInput} from './recipe-preview-edit-controls.js';

function sectionLabel(name) {
    // Preserve mixed-case names and acronyms. Formatting never changes the submitted value.
    if (name === name.toLowerCase()) return name.replace(/(^|[\s-])\p{L}/gu, s => s.toUpperCase());
    if (name !== name.toUpperCase()) return name;
    return name.replace(/\p{L}{4,}/gu, word => /^(USDA|FODMAP|KCAL|HACCP)$/.test(word)
        ? word : word[0] + word.slice(1).toLowerCase());
}

function countText(count) {
    return count == null ? '' : count + (Number(count) === 1 ? ' recipe' : ' recipes');
}

function button(label, onClick, className = '') {
    const node = document.createElement('button');
    node.type = 'button';
    node.textContent = label;
    node.className = className;
    node.onclick = onClick;
    return node;
}

export function bindMobileAssignment(form, books, choices, stageSection) {
    const box = form.closest('dialog');
    const {book, section, currency} = form.elements;
    const titleId = box.getAttribute('aria-labelledby');
    const key = recipeEditorMenuSectionKey;
    const selectedSections = new Map();
    let activeBook = book.value;
    let trigger;
    let creating = false;
    box.classList.add('mobile-assignment');
    form.querySelector('[data-new-book]').hidden = true;

    // Keep the original form controls as the only source of submitted values.
    function pickerField(control, title, value, open) {
        const label = control.closest('label');
        const wrapper = document.createElement('div');
        wrapper.className = 'assignment-field';
        const launch = button('', () => open(launch));
        launch.dataset.assignmentField = control.name;
        launch.innerHTML = '<span></span>' + recipeEditSvgIcon('chevron-down');
        function sync() {
            const text = value() || 'Choose a section';
            launch.firstElementChild.textContent = text;
            launch.setAttribute('aria-label', title + ', ' + text);
            launch.classList.toggle('has-placeholder', !control.value);
        }
        label.replaceWith(wrapper);
        control.hidden = true;
        wrapper.append(title, control, launch);
        control.addEventListener('change', sync);
        sync();
        return launch;
    }

    const panel = document.createElement('form');
    panel.className = 'assignment-picker';
    panel.hidden = true;
    box.append(panel);
    function show(title) {
        panel.innerHTML = '<header><h2 id="assignment-picker-title"></h2></header>'
            + '<div class="quick-fields"></div><footer></footer>';
        panel.querySelector('h2').textContent = title;
        box.setAttribute('aria-labelledby','assignment-picker-title');
        form.hidden = true;
        panel.hidden = false;
    }

    function dismiss() {
        panel.hidden = true;
        panel.replaceChildren();
        form.hidden = false;
        box.setAttribute('aria-labelledby', titleId);
        trigger.focus({preventScroll:true});
        creating = false;
        if (history.state?.assignmentPicker) history.back();
    }

    function showChoices(source, config) {
        if (panel.hidden) {
            trigger = source;
            if (history.state?.recipePreview) {
                history.pushState({...history.state, assignmentPicker:true}, '');
            }
        }
        creating = false;
        show(config.title);
        panel.onsubmit = event => event.preventDefault();
        const close = button('×', dismiss);
        close.setAttribute('aria-label', 'Close picker');
        panel.querySelector('header').append(close);
        const list = panel.querySelector('.quick-fields');
        const footer = panel.querySelector('footer');
        const options = config.items('');
        const empty = document.createElement('p');
        empty.setAttribute('role','status');
        function render(query) {
            const matches = query ? config.items(query) : options;
            const rows = matches.map(item => {
                const selected = item.value === config.control.value;
                const row = button('', () => {
                    setInput(config.control, item.value);
                    dismiss();
                }, 'assignment-option');
                row.setAttribute('aria-pressed', String(selected));
                row.innerHTML = '<span></span><small></small>' + recipeEditSvgIcon('check');
                row.firstElementChild.textContent = item.label;
                row.querySelector('small').textContent = item.detail;
                return row;
            });
            empty.textContent = query ? 'No matching ' + config.plural + '.' : 'No ' + config.plural + ' yet.';
            list.replaceChildren(...(rows.length ? rows : [empty]));
            list.scrollTop = 0;
        }
        if (options.length > 6) {
            const search = document.createElement('div');
            search.className = 'assignment-search';
            search.innerHTML = recipeEditSvgIcon('search')
                + '<input type="search" autocomplete="off" autocapitalize="none" spellcheck="false" enterkeyhint="search">';
            const input = search.querySelector('input');
            input.placeholder = 'Search ' + config.plural;
            input.setAttribute('aria-label',input.placeholder);
            const clear = button('×', () => {
                input.value = '';
                input.oninput();
                input.focus();
            });
            clear.hidden = true;
            clear.setAttribute('aria-label','Clear search');
            search.append(clear);
            input.oninput = () => {
                clear.hidden = !input.value;
                render(input.value.trim());
            };
            list.before(search);
        }
        render('');
        if (config.control === section) {
            if (section.value) footer.append(button('Clear section', () => {
                setInput(section, '');
                dismiss();
            }));
            footer.append(button('+ Create New Section', createSection, 'assignment-create'));
        } else if (config.control === book) {
            footer.append(button('+ New Cookbook', () => {
                dismiss();
                form.querySelector('[data-new-book]').click();
            }, 'assignment-create'));
        } else footer.hidden = true;

        const selected = list.querySelector('[aria-pressed=true]');
        (selected || close).focus({preventScroll:true});
        selected?.scrollIntoView({block:'nearest'});
    }

    function showSections(source) {
        showChoices(source, {
            control: section, title:'Choose Menu Section', plural:'sections',
            items: query => [...choices().values()].filter(item => key(item.name).includes(key(query)))
                .map(item => ({value:item.name, label:sectionLabel(item.name), detail:countText(item.count ?? 0)})),
        });
    }

    function createSection() {
        creating = true;
        show('New Menu Section');
        const back = () => showSections(trigger);
        panel.querySelector('header').prepend(button('‹ Back', back));
        const fields = panel.querySelector('.quick-fields');
        fields.innerHTML = '<label>Section name<input autocomplete="off" enterkeyhint="done"'
            + ' placeholder="Enter section name" aria-describedby="assignment-section-error"></label>'
            + '<p id="assignment-section-error" role="alert"></p>'
            + '<small>The section will be added when you save the recipe.</small>';
        const input = fields.querySelector('input');
        const message = fields.querySelector('[role=alert]');
        input.oninput = () => {
            input.removeAttribute('aria-invalid');
            message.textContent = '';
        };
        const create = document.createElement('button');
        create.className = 'is-primary';
        create.textContent = 'Create';
        panel.querySelector('footer').append(button('Cancel',back),create);
        panel.onsubmit = event => {
            event.preventDefault();
            const name = input.value.trim();
            if (!name || choices().has(key(name))) {
                message.textContent = name ? 'This section already exists.' : 'Enter a section name.';
                input.setAttribute('aria-invalid','true');
                input.focus();
                return;
            }
            stageSection(name);
            dismiss();
        };
        input.focus();
    }

    pickerField(book,'Cookbook', () => book.selectedOptions[0]?.text, source => showChoices(source, {
        control:book, title:'Choose Cookbook', plural:'cookbooks',
        items: query => [...book.options].filter(option => key(option.text).includes(key(query))).map(option => ({
            value:option.value, label:option.text,
            detail:countText(books.find(b => b.cookbookId === option.value)?.recipeCount),
        })),
    })).autofocus = true;
    pickerField(section,'Menu section', () => sectionLabel(section.value),showSections);
    pickerField(currency,'Currency', () => currency.value,source => showChoices(source, {
        control:currency, title:'Choose Currency', plural:'currencies',
        items: query => RECIPE_EDIT_CURRENCY_CATALOG.searchCurrencies(query)
            .map(item => ({value:item.code,label:item.code + ' · ' + item.name,detail:item.symbol})),
    }));

    book.addEventListener('change', () => {
        selectedSections.set(activeBook, section.value);
        activeBook = book.value;
        setInput(section, selectedSections.get(activeBook) ?? choices().get(key(section.value))?.name ?? '');
    });
    box.addEventListener('cancel', event => {
        if (panel.hidden) return;
        event.preventDefault();
        if (creating) showSections(trigger);
        else dismiss();
    });
    const onBack = () => {
        if (box.open && !panel.hidden && !history.state?.assignmentPicker) dismiss();
    };
    window.addEventListener('popstate', onBack);
    box.addEventListener('close', () => window.removeEventListener('popstate', onBack), {once:true});
}
