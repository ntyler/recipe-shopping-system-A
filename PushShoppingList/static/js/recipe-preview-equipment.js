import {action, dialog, fitDialog, input} from './recipe-preview-edit-controls.js';
import {bindViewer, imageUrl, showPhoto, sourceName, imageFields, bindImageFields} from './recipe-preview-image.js';

const esc = recipePreviewEscapeHtml;
const attr = recipePreviewEscapeAttribute;
const registry = '/admin/master-data/equipment';
let nextId = 0;

export function openEquipmentMaster(id) {
    if (!id) return;
    window.open(masterDataViewerUrl(registry, {edit_equipment_id:id}), '_blank', 'noopener,noreferrer');
}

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
        + '<small class="quick-equipment-hint" role="status"></small>'
        + '<div class="quick-equipment-details" hidden><div data-current></div>'
        + '<div><strong></strong><small data-origin role="status"></small></div></div>';
}

// The selection stays inside this editor until Done. Never derive a link from typed text.
function bindPicker(host, initial, signal, onSelection) {
    const find = selector => host.querySelector(selector);
    const box = host.closest('dialog');
    const field = find('input[name=value]');
    const menu = find('.quick-equipment-menu');
    const list = find('[role=listbox]');
    const hint = find('.quick-equipment-hint');
    const manage = menu.querySelector('a');
    const heading = menu.querySelector('.recipe-edit-ingredient-master-heading span');
    const id = 'equipment-matches-' + ++nextId;
    list.id = id;
    hint.id = id + '-hint';
    field.setAttribute('aria-controls', id);
    field.setAttribute('aria-describedby', hint.id);
    manage.href = masterDataViewerUrl(registry);
    let selected = initial, search, timer, refreshId = 0, returning = false;
    const open = action('Open master equipment', () => {
        if (!selected) return;
        close();
        returning = true;
        openEquipmentMaster(selected.id);
    }, 'external', 'Open Master');
    open.classList.add('quick-open-master');
    field.closest('label').after(open);
    function preview(message = '', typing = false) {
        open.disabled = !selected;
        open.title = selected ? 'Open master equipment' : 'Select a match to open its master record';
        if (!typing) hint.textContent = message || (selected ? '' : 'Select a match or keep a custom equipment name.');
        onSelection(selected, typing);
    }
    function close() {
        clearTimeout(timer);
        search?.abort();
        menu.hidden = true;
        menu.inert = true;
        field.setAttribute('aria-expanded','false');
        field.removeAttribute('aria-activedescendant');
    }
    // Keep the popup in the dialog's top layer, outside the scrolling fields.
    menu.closeEquipmentPicker = close;
    function position() {
        if (!menu.hidden && box.open) positionRecipeEditPopupMenu(menu, field);
    }
    const observer = new ResizeObserver(position);
    observer.observe(box);
    observer.observe(field);
    window.visualViewport?.addEventListener('resize', position, {signal});
    window.visualViewport?.addEventListener('scroll', position, {signal});
    function choose(record) {
        field.focus({preventScroll:true});
        close();
        selected = record;
        field.value = record.name;
        preview();
    }
    function show(records, message = '') {
        list.innerHTML = message ? `<div role="status" class="recipe-edit-ingredient-master-state">${esc(message)}</div>`
            : records.map((r,i) => option(r, r.id === selected?.id, id + '-' + i)).join('');
        list.querySelectorAll('img').forEach(img => img.onerror = () => {
            img.parentElement.innerHTML = recipeEditSvgIcon('image');
        });
        recipeEditListboxOptions(menu).forEach((el,i) => el.onclick = () => choose(records[i]));
        clearRecipeEditListboxActiveOption(menu);
        position();
        list.scrollTop = 0;
    }
    function lookup(delay = 0) {
        if (signal.aborted) return;
        clearTimeout(timer);
        search?.abort();
        if (menu.hidden) closeRecipeEditRowMenus();
        menu.hidden = false;
        menu.inert = false;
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
    // Leave the initial programmatic focus alone. Keyboard and pointer users can open the list.
    queueMicrotask(() => {
        field.onfocus = () => { if (menu.hidden && field.matches(':focus-visible')) lookup(); };
    });
    field.onclick = () => { if (menu.hidden) lookup(); };
    field.oninput = event => {
        selected = null;
        preview('', true);
        if (event.isComposing) close();
        else lookup(180);
    };
    box.addEventListener('keydown', event => {
        if (event.isComposing || event.key !== 'Escape' || menu.hidden) return;
        event.preventDefault();
        event.stopPropagation();
        field.focus({preventScroll:true});
        close();
    }, true);
    field.onkeydown = event => {
        if (event.isComposing) return;
        const key = event.key;
        if (key === 'ArrowDown' || key === 'ArrowUp') {
            event.preventDefault();
            if (menu.hidden) return lookup();
            const current = Number(menu.dataset.activeIndex);
            const start = key === 'ArrowDown' ? 0 : recipeEditListboxOptions(menu).length - 1;
            setRecipeEditListboxActiveOption(menu, current < 0 ? start : current + (key === 'ArrowDown' ? 1 : -1));
        } else if (key === 'Enter') {
            const choice = !menu.hidden && list.querySelector('.is-active');
            if (choice) {
                event.preventDefault();
                event.stopPropagation();
                choice.click();
            }
        } else if (key === 'Tab' && !menu.hidden) {
            if (!event.shiftKey && open.disabled) {
                event.preventDefault();
                manage.focus({preventScroll:true});
            } else close();
        }
    };
    manage.onblur = close;
    signal.addEventListener('abort', () => {
        observer.disconnect();
        close();
        menu.remove();
    }, {once:true});
    preview();
    return () => ({equipment:field.value.trim(), equipment_master:selected});
}

function imageSection(local, pending, expanded) {
    const id = 'equipment-image-actions-' + nextId;
    return '<div class="quick-equipment-replacement" hidden>'
        + '<div data-replacement></div><strong>Pending upload</strong></div>'
        + '<label class="quick-check" data-confirm-image hidden><input type="checkbox"><span></span></label>'
        + '<section class="quick-equipment-images">'
        + '<button type="button" aria-expanded="' + expanded + '" aria-controls="' + id + '">'
        + '<span>Image management</span><small data-pending></small>' + recipeEditSvgIcon('chevron-down') + '</button>'
        + '<div class="quick-image-options" id="' + id + '"' + (expanded ? '' : ' inert') + '><div><div>'
        + '<details hidden><summary>View master image</summary><div data-master></div></details>'
        + imageFields(local,pending) + '</div></div></div></section>';
}

function bindEquipmentImages(form, {row, name, local, pending, initial, expanded}) {
    const find = selector => form.querySelector(selector);
    const toggle = find('.quick-equipment-images > button');
    const panel = find('.quick-image-options');
    const current = find('[data-current]');
    const details = find('.quick-equipment-details');
    const master = find('[data-master]');
    const confirm = find('[data-confirm-image]');
    const check = confirm.querySelector('input');
    const field = form.elements.value;
    const original = {name:name.trim(), id:initial?.id};
    let selected = initial, typingName = false;
    const identity = () => ({name:field.value.trim(), id:selected?.id});
    let uploadTarget = pending?.file ? original : null;
    form.elements.image.addEventListener('change', () => {
        uploadTarget = form.elements.image.files.length ? identity() : original;
    });
    function expand(open) {
        toggle.setAttribute('aria-expanded', String(open));
        panel.inert = !open;
    }
    toggle.onclick = () => expand(panel.inert);
    if (expanded) form.elements.mode.autofocus = true;
    function update(mode, accepted = false) {
        const captions = {upload:'Upload pending',generate:accepted ? 'Image selected' : '',remove:'Removal pending'};
        find('[data-pending]').textContent = captions[mode] || '';
        if (typingName) return;
        confirm.inert = false;
        // Never silently transfer a previous tool's local photo or pending file.
        const target = mode === 'upload' ? uploadTarget : mode === 'keep' && local ? original : null;
        const current = identity();
        confirm.hidden = !target?.name || (target.id && current.id
            ? target.id === current.id : target.name === current.name);
        if (!confirm.hidden) {
            confirm.querySelector('span').textContent = 'Keep the ' + (mode === 'upload' ? 'pending upload' : 'recipe image')
                + ' for ' + (field.value.trim() || 'this equipment') + '.';
        }
    }
    const actions = bindImageFields(form,{kind:'equipment',name,local,pending,onChange:update,
        target:() => ({name:identity().name,item:{equipment:identity().name,master_equipment_id:identity().id}}),
    });
    return {
        preview(record, typing) {
            selected = record;
            check.checked = false;
            // A query is not a selection. Invalidate the previous link immediately,
            // but keep the preview's footprint until the user picks a new record.
            if (typing) {
                if (typingName) {
                    actions.setMaster('');
                    return;
                }
                typingName = true;
                details.style.minHeight = details.getBoundingClientRect().height + 'px';
                if (!local) showPhoto(current, '');
                details.querySelector('strong').textContent = 'Custom equipment';
                find('[data-origin]').textContent = local ? sourceName(row.dataset.imageSource) : '';
                master.parentElement.inert = true;
                confirm.inert = true;
                actions.setMaster('');
                return;
            }
            typingName = false;
            details.style.minHeight = '';
            master.parentElement.inert = false;
            const inherited = imageUrl(record?.image_url);
            const url = local ? imageUrl(local) : inherited;
            const label = local ? sourceName(row.dataset.imageSource) : inherited ? 'Master equipment' : '';
            const title = record?.name || field.value.trim();
            details.hidden = !row && !record && !local;
            details.querySelector('strong').textContent = title || 'Equipment';
            find('[data-origin]').textContent = [record && category(record), label].filter(Boolean).join(' · ');
            showPhoto(current, url, [title,label].filter(Boolean).join(' · '), local ? 'Image unavailable' : 'No image available',
                () => ({title:field.value.trim() || title,context:'Equipment'}));
            master.parentElement.hidden = !(local && inherited && local !== inherited);
            if (!master.parentElement.hidden) showPhoto(master,inherited,'Master image for ' + title, undefined,
                () => ({title,context:'Master equipment'}));
            else master.replaceChildren();
            actions.setMaster(inherited);
        },
        read() {
            typingName = false;
            update(form.elements.mode.value);
            if (!confirm.hidden && !check.checked) {
                check.focus();
                return {error:'Confirm the image or choose a different image action.'};
            }
            const result = actions.read();
            if (result.error) expand(true);
            return result;
        },
    };
}

// Add, rename and the image shortcut all edit an isolated draft. The caller
// owns the recipe row (or pending step reference) and applies it only on Done.
export function equipmentDialog({row, name = '', pending, expanded = false, staged}, apply) {
    const title = !row && !staged ? 'Add equipment' : expanded ? 'Equipment image' : 'Edit equipment';
    const local = row?.querySelector('[data-field=equipment_image_url]').value || '';
    const initial = row?.recipeEquipmentLinkedText === name.trim() ? row.recipeEquipmentMaster : staged?.equipment_master || null;
    let read, images;
    return dialog(title, pickerHtml(name) + imageSection(local,pending,expanded), () => {
        const item = read();
        if (!item.equipment) return 'Enter equipment.';
        const {change,error} = images.read();
        if (error) return error;
        return apply({...item, imageChange:change});
    }, form => {
        const box = form.closest('dialog');
        const controller = new AbortController();
        box.classList.add('quick-equipment');
        fitDialog(box);
        bindViewer(box);
        box.addEventListener('close', () => controller.abort(), {once:true});
        form.oninput = () => { form.querySelector('[role=alert]').textContent = ''; };
        images = bindEquipmentImages(form,{row,name,local,pending,initial,expanded});
        read = bindPicker(form, initial, controller.signal, images.preview);
    });
}
