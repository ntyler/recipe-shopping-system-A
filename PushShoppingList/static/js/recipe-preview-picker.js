import {setInput} from './recipe-preview-edit-controls.js';

let nextId = 0;

export function pickerManagementLink(path, text) {
    if (!path || !document.body.hasAttribute('data-can-manage-units')) return null;
    const link = document.createElement('a');
    link.href = masterDataViewerUrl(path);
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.textContent = text;
    link.onclick = () => closeRecipeEditRowMenus();
    return link;
}

export function pickerCheck() {
    return '<span class="recipe-edit-ingredient-master-check" aria-hidden="true">' + recipeEditSvgIcon('check') + '</span>';
}

// Keep the popup inside the native dialog and outside its scrolling form.
// A single list can serve all of a dialog's inputs of the same kind.
export function createPreviewPicker(box, {kind,title,options,optionHtml,empty,footer,onClose,onSelect,
    chevron = true, openOnFocus = true, floating = false}) {
    const menu = document.createElement('div');
    menu.className = 'recipe-edit-row-menu recipe-edit-ingredient-master-menu quick-picker-menu quick-' + kind + '-menu';
    menu.hidden = true;
    const unit = kind === 'unit';
    if (unit || floating) menu.popover = 'manual';
    menu.innerHTML = '<div class="recipe-edit-ingredient-master-heading"><strong></strong><span role="status"></span></div>'
        + '<div class="recipe-edit-ingredient-master-list" role="listbox"></div>';
    menu.querySelector('strong').textContent = title;
    const list = menu.querySelector('[role=listbox]');
    list.id = 'quick-' + kind + '-options-' + ++nextId;
    list.setAttribute('aria-label',title);
    const status = menu.querySelector('[role=status]');
    if (footer) {
        footer.classList.add('recipe-edit-ingredient-master-manage');
        menu.append(footer);
    }
    box.append(menu);
    let matches, filtering, initial, cancelled;
    menu.onPickerClose = field => {
        if (unit || floating) menu.hidePopover?.();
        onClose?.(field,cancelled,initial);
    };
    function show(field, filter = false) {
        if (field.disabled || field.readOnly || !field.isConnected) return;
        if (menu.hidden || menu.recipeEditAnchorButton !== field) {
            closeRecipeEditRowMenus();
            // A shopping jump can focus the input before its first search.
            // Escape should restore the value from before that keystroke.
            initial = field.pickerInitial ?? field.value;
            delete field.pickerInitial;
            cancelled = false;
        }
        filtering = filter;
        const result = options(field.value,filter,field);
        if (!result) {
            if (!menu.hidden) closeRecipeEditRowMenus();
            return;
        }
        matches = result.matches;
        status.textContent = result.status;
        list.innerHTML = matches.map((item, i) => optionHtml(item, list.id + '-' + i)).join('')
            || '<div class="recipe-edit-ingredient-master-state" role="status">' + recipePreviewEscapeHtml(empty) + '</div>';
        menu.hidden = false;
        field.setAttribute('aria-expanded', 'true');
        positionRecipeEditPopupMenu(menu, field);
        list.scrollTop = 0;
        clearRecipeEditListboxActiveOption(menu);
        if (!menu.hidden && filter && matches.length && result.highlightFirst !== false) {
            setRecipeEditListboxActiveOption(menu, 0);
        }
    }
    menu.onmousedown = event => event.preventDefault();
    list.onclick = event => {
        const option = event.target.closest('[role=option]');
        if (!option) return;
        const field = menu.recipeEditAnchorButton;
        const match = matches[Array.from(list.children).indexOf(option)];
        field.focus({preventScroll:true});
        closeRecipeEditRowMenus();
        if (onSelect) onSelect(field,match);
        else setInput(field, match.name);
    };
    box.addEventListener('focusin', event => {
        if (!menu.hidden && event.target !== menu.recipeEditAnchorButton && !menu.contains(event.target)) closeRecipeEditRowMenus();
    });
    (unit ? window : box).addEventListener('keydown', event => {
        if (event.isComposing || menu.hidden) return;
        const field = menu.recipeEditAnchorButton;
        if (event.target !== field && !menu.contains(event.target)) return;
        if (event.key === 'Escape') {
            event.preventDefault();
            event.stopPropagation();
            field.focus({preventScroll:true});
            cancelled = true;
            closeRecipeEditRowMenus();
        } else if (event.key === 'Tab') {
            closeRecipeEditRowMenus();
        } else if (event.key === 'ArrowUp' && event.target === footer) {
            event.preventDefault();
            field.focus({preventScroll:true});
        } else if (event.key === 'Enter' && event.target === field) {
            event.preventDefault();
            if (unit || floating) event.stopPropagation();
            const active = list.querySelector('.is-active');
            if (active) active.click();
            else closeRecipeEditRowMenus();
        }
    }, true);

    const controller = new AbortController();
    const {signal} = controller;
    const reposition = () => {
        if (!menu.hidden && menu.recipeEditAnchorButton?.isConnected) positionRecipeEditPopupMenu(menu, menu.recipeEditAnchorButton);
    };
    window.visualViewport?.addEventListener('resize', reposition, {signal});
    window.visualViewport?.addEventListener('scroll', reposition, {signal});
    if (unit) {
        box.addEventListener('close', event => {
            if (!menu.hidden && event.target.contains(menu)) closeRecipeEditRowMenus();
        }, true);
    } else box.addEventListener('close', () => {
        if (!menu.hidden) closeRecipeEditRowMenus();
        controller.abort();
    }, {once:true});

    function bind(field) {
        field.dataset.quickPicker = kind;
        if (chevron && (!unit || field.closest('.quick-unit-lookup'))) {
            field.closest('label').insertAdjacentHTML('beforeend', recipeEditSvgIcon('chevron-down'));
        }
        field.setAttribute('aria-haspopup','listbox');
        field.autocomplete = 'off';
        field.setAttribute('role', 'combobox');
        field.setAttribute('aria-autocomplete', 'list');
        field.setAttribute('aria-expanded', 'false');
        field.setAttribute('aria-controls', list.id);
        field.addEventListener('focus', () => {
            if (menu.recipeEditAnchorButton === field && !menu.hidden) return;
            if (field.focusWithoutPicker) {
                field.pickerInitial = field.value;
                return;
            }
            if (field.hasAttribute('data-unit-amount')) return;
            if (openOnFocus) show(field);
            field.select();
        });
        field.addEventListener('click', () => {
            if (menu.hidden) {
                show(field);
                if (field.hasAttribute('data-unit-amount')) return;
                // Let the browser finish placing the caret on a second click.
                const current = field.value;
                setTimeout(() => {
                    if (document.activeElement === field && field.value === current && !menu.hidden) field.select();
                }, 0);
            }
        });
        field.addEventListener('input', event => {
            if (event.isTrusted && !event.isComposing) show(field, true);
        });
        field.addEventListener('keydown', event => {
            if (event.isComposing || !['ArrowUp','ArrowDown'].includes(event.key)) return;
            event.preventDefault();
            if (menu.hidden) show(field);
            if (menu.hidden) return;
            const down = event.key === 'ArrowDown';
            const current = Number(menu.dataset.activeIndex);
            const last = recipeEditListboxOptions(menu).length - 1;
            if (down && current === last && footer && !footer.hidden) return footer.focus({preventScroll:true});
            const start = down ? 0 : last;
            setRecipeEditListboxActiveOption(menu, current < 0 ? start : current + (down ? 1 : -1));
        });
    }
    function refresh() {
        if (!menu.hidden && menu.recipeEditAnchorButton?.isConnected) show(menu.recipeEditAnchorButton, filtering);
    }
    return {bind,refresh,show,signal};
}
