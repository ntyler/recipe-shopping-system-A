import {action, dialog, fitDialog, input, setInput} from './recipe-preview-edit-controls.js';
import {bindViewer, imageUrl, showPhoto} from './recipe-preview-image.js';

const esc = recipePreviewEscapeHtml;
const attr = recipePreviewEscapeAttribute;
const registry = '/admin/master-data/equipment';
let nextId = 0;

function category(record) {
    return String(record.equipment_section || record.equipment_type || '').replaceAll('_', ' ')
        .toLowerCase().replace(/\b\w/g, c => c.toUpperCase());
}

function option(record, selected, id) {
    const url = imageUrl(record.image_url);
    const uses = Number(record.usage_count);
    return `<button type="button" role="option" tabindex="-1" id="${id}" aria-selected="${selected}"
        class="recipe-edit-ingredient-master-option${selected ? ' is-selected' : ''}">
        <span class="recipe-edit-ingredient-master-media" aria-hidden="true">
            ${url ? `<img src="${attr(url)}" alt="" referrerpolicy="no-referrer">` : recipeEditSvgIcon('image')}
        </span>
        <span class="recipe-edit-ingredient-master-copy"><strong>${esc(record.name)}</strong>
            <span>${esc(category(record))}</span></span>
        <span class="recipe-edit-ingredient-master-usage">${uses} use${uses === 1 ? '' : 's'}</span>
        <span class="recipe-edit-ingredient-master-check" aria-hidden="true">${recipeEditSvgIcon('check')}</span>
    </button>`;
}

function pickerHtml(name) {
    return '<div class="quick-ingredient-lookup">'
        + input('Equipment','value',name,'required autocomplete="off" role="combobox" aria-autocomplete="list" aria-expanded="false" data-recipe-edit-ingredient-master-trigger')
        + '</div><div class="recipe-edit-row-menu recipe-edit-ingredient-master-menu quick-equipment-menu" hidden>'
        + '<div class="recipe-edit-ingredient-master-heading"><strong>Equipment</strong><span></span></div>'
        + '<div class="recipe-edit-ingredient-master-list" role="listbox" aria-label="Equipment matches"></div>'
        + '<a class="recipe-edit-ingredient-master-manage" target="_blank" rel="noopener noreferrer">Manage Master Equipment</a></div>'
        + '<small class="quick-equipment-hint" role="status"></small><div class="quick-equipment-details" hidden></div>';
}

// The selection stays inside this editor until Done. Never derive a link from typed text.
function bindPicker(host, initial, local, signal, inline) {
    const find = selector => host.querySelector(selector);
    const field = find('input[name=value]');
    const menu = find('.quick-equipment-menu');
    const list = find('[role=listbox]');
    const hint = find('.quick-equipment-hint');
    const details = find('.quick-equipment-details');
    const manage = menu.querySelector('a');
    const heading = menu.querySelector('.recipe-edit-ingredient-master-heading span');
    const id = 'equipment-matches-' + ++nextId;
    list.id = id;
    hint.id = id + '-hint';
    field.setAttribute('aria-controls', id);
    field.setAttribute('aria-describedby', hint.id);
    field.recipeEquipmentPicker = true;
    manage.href = masterDataViewerUrl(registry);
    let selected = initial, search, timer, refreshId = 0, returning = false;
    const open = action('Open master equipment', () => {
        if (!selected) return;
        close();
        returning = true;
        window.open(masterDataViewerUrl(registry, {edit_equipment_id:selected.id}), '_blank', 'noopener,noreferrer');
    }, 'external', 'Open Master');
    open.classList.add('quick-open-master');
    field.closest('label').after(open);
    function preview(message = '') {
        open.disabled = !selected;
        open.title = selected ? 'Open master equipment' : 'Select a match to open its master record';
        hint.textContent = message || (selected ? '' : 'Select a match or keep a custom equipment name.');
        details.replaceChildren();
        details.hidden = !selected && !local;
        if (details.hidden) return;
        const media = document.createElement('div');
        const copy = document.createElement('div');
        const url = imageUrl(local || selected?.image_url);
        const label = local ? 'Recipe image' : 'Master equipment';
        if (url) showPhoto(media, url, field.value + ' · ' + label);
        else media.innerHTML = recipeEditSvgIcon('image');
        copy.innerHTML = `<strong>${esc(selected?.name || field.value)}</strong>
            <small>${esc([selected && category(selected), url ? label : 'No image available'].filter(Boolean).join(' · '))}</small>`;
        details.append(media, copy);
    }
    function close() {
        clearTimeout(timer);
        search?.abort();
        if (!menu.hidden) closeRecipeEditRowMenus();
        field.setAttribute('aria-expanded','false');
        field.removeAttribute('aria-activedescendant');
    }
    function choose(record) {
        close();
        selected = record;
        field.value = record.name;
        preview();
        field.focus({preventScroll:true});
        close();
    }
    function show(records, message = '') {
        list.innerHTML = message ? `<div role="status" class="recipe-edit-ingredient-master-state">${esc(message)}</div>`
            : records.map((r,i) => option(r, r.id === selected?.id, id + '-' + i)).join('');
        list.querySelectorAll('img').forEach(img => img.onerror = () => {
            img.parentElement.innerHTML = recipeEditSvgIcon('image');
        });
        recipeEditListboxOptions(menu).forEach((el,i) => el.onclick = () => choose(records[i]));
        clearRecipeEditListboxActiveOption(menu);
        positionRecipeEditPopupMenu(menu,field);
    }
    function lookup(delay = 0) {
        if (signal.aborted) return;
        clearTimeout(timer);
        search?.abort();
        if (menu.hidden) closeRecipeEditRowMenus();
        menu.hidden = false;
        menu.recipeEditAnchorButton = field;
        field.setAttribute('aria-expanded','true');
        const query = field.value.trim();
        const request = search = new AbortController();
        heading.textContent = query ? 'Matches for “' + query + '”' : 'Most used equipment';
        show([], 'Searching equipment…');
        timer = setTimeout(async () => {
            try {
                const response = await fetch(masterDataViewerUrl('/api/master-data/equipment/options', {search:query}),
                    {signal:request.signal});
                const data = await response.json();
                if (!response.ok || !data.ok) throw new Error();
                if (menu.hidden || request.signal.aborted) return;
                show(data.equipment, data.equipment.length ? '' : 'No matching equipment. You can keep this name.');
            } catch {
                if (!menu.hidden && !request.signal.aborted) show([], 'Search unavailable. You can still enter a name.');
            }
        }, delay);
    }
    async function refreshRecord() {
        if (!selected || signal.aborted) return;
        const before = selected;
        const version = ++refreshId;
        const current = () => !signal.aborted && version === refreshId && selected === before;
        try {
            const response = await fetch(masterDataViewerUrl('/api/master-data/equipment/' + before.id + '/editor'),
                {signal, cache:'no-store'});
            const data = await response.json();
            if (!current()) return;
            if (response.status === 404) {
                selected = null;
                preview('This record is no longer available. Select another match or keep the name.');
            } else {
                if (!response.ok || !data.ok || data.record?.id !== before.id) throw new Error();
                selected = data.record;
                if (before.name !== selected.name) field.value = selected.name;
                preview();
            }
            if (!menu.hidden) lookup();
        } catch {
            if (current()) hint.textContent = 'Could not refresh the record. Your edits are still here.';
        }
    }
    window.addEventListener('storage', event => {
        if (selected && event.key === 'equipment-master-data-version' && event.newValue?.startsWith(selected.id + ':')) {
            refreshRecord();
        }
    }, {signal});
    window.addEventListener('focus', () => {
        if (returning) { returning = false; refreshRecord(); }
    }, {signal});
    manage.onclick = () => { returning = true; close(); };
    list.onmousedown = event => event.preventDefault();
    // Opening an in-flow menu recenters the dialog. Let pointer clicks finish first.
    field.onfocus = () => { if (!field.matches(':active')) lookup(); };
    field.onclick = () => { if (menu.hidden) lookup(); };
    field.oninput = event => {
        field.setCustomValidity('');
        selected = null;
        preview();
        if (!event.isComposing) lookup(180);
    };
    field.onkeydown = event => {
        if (event.isComposing) return;
        const key = event.key;
        if (key === 'ArrowDown' || key === 'ArrowUp') {
            event.preventDefault();
            if (menu.hidden) return lookup();
            const current = Number(menu.dataset.activeIndex);
            const start = key === 'ArrowDown' ? 0 : recipeEditListboxOptions(menu).length - 1;
            setRecipeEditListboxActiveOption(menu, current < 0 ? start : current + (key === 'ArrowDown' ? 1 : -1));
            if (!inline) list.querySelector('.is-active')?.scrollIntoView({block:'nearest'});
        } else if (key === 'Escape' && (!menu.hidden || inline)) {
            event.preventDefault();
            event.stopPropagation();
            if (menu.hidden) inline.cancel(); else close();
        } else if (key === 'Enter') {
            const choice = !menu.hidden && list.querySelector('.is-active');
            if (choice || inline) {
                event.preventDefault();
                event.stopPropagation();
                if (choice) choice.click(); else inline.done();
            }
        } else if (key === 'Tab' && !menu.hidden) {
            if (!event.shiftKey && open.disabled) {
                event.preventDefault();
                manage.focus({preventScroll:true});
            } else close();
        }
    };
    manage.onblur = close;
    for (const type of ['resize','scroll']) {
        window.visualViewport?.addEventListener(type, handleRecipeEditRowMenuScrollOrResize, {signal});
    }
    signal.addEventListener('abort', () => { close(); menu.remove(); }, {once:true});
    preview();
    return () => ({equipment:field.value.trim(), equipment_master:selected});
}

export function addEquipment(name, apply) {
    let read;
    return dialog('Add equipment', pickerHtml(name), () => {
        const item = read();
        return item.equipment ? apply(item) : 'Enter equipment.';
    }, form => {
        const box = form.closest('dialog');
        const controller = new AbortController();
        box.classList.add('quick-equipment');
        fitDialog(box);
        bindViewer(box);
        box.addEventListener('close', () => controller.abort(), {once:true});
        read = bindPicker(form, null, '', controller.signal);
    });
}

export function editEquipment(copy, row, changed, signal) {
    const control = row.querySelector('[data-field=text]');
    const display = document.createElement('span');
    const pencil = action('Edit Equipment', edit, 'edit');
    pencil.classList.add('quick-pencil');
    function draw() {
        display.textContent = control.value;
        copy.replaceChildren(display,pencil);
        copy.classList.remove('quick-equipment');
        copy.classList.add('quick-text');
    }
    function edit(event) {
        event.stopPropagation();
        const controller = new AbortController();
        const previous = control.value;
        const initial = previous.trim() === row.recipeEquipmentLinkedText ? row.recipeEquipmentMaster : null;
        const image = row.querySelector('[data-field=equipment_image_url]').value;
        const panel = document.createElement('span');
        panel.className = 'quick-equipment-inline';
        panel.innerHTML = pickerHtml(previous) + '<span class="quick-equipment-actions"></span>';
        copy.classList.replace('quick-text','quick-equipment');
        copy.replaceChildren(panel);
        const field = panel.querySelector('input');
        field.classList.add('quick-inline');
        const buttons = panel.querySelector('.quick-equipment-actions');
        const cancel = () => finish(false);
        const done = () => finish(true);
        buttons.append(action('Cancel', cancel), action('Done', done));
        const read = bindPicker(panel, initial, image, controller.signal, {cancel,done});
        function finish(save, focus = true) {
            if (controller.signal.aborted) return;
            const item = read();
            if (save && !item.equipment && focus) {
                field.setCustomValidity('Enter equipment.');
                return field.reportValidity();
            }
            controller.abort();
            if (save && item.equipment) {
                row.recipeEquipmentMaster = item.equipment_master;
                row.recipeEquipmentLinkedText = item.equipment_master ? item.equipment : '';
                setInput(control,item.equipment);
                changed(previous,item.equipment);
            }
            draw();
            if (focus) pencil.focus({preventScroll:true});
        }
        signal.addEventListener('abort', cancel, {once:true,signal:controller.signal});
        document.addEventListener('pointerdown', event => {
            if (!panel.contains(event.target) && !event.target.closest('.quick-equipment-menu, #recipeImageLightbox')) {
                finish(true,false);
            }
        }, {signal:controller.signal});
        field.focus({preventScroll:true});
        field.select();
    }
    display.onclick = edit;
    draw();
}
