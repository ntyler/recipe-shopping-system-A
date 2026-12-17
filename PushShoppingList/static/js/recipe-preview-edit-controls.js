/* Shared controls for Recipe Preview Quick Edit. */
const esc = recipePreviewEscapeHtml;
const attr = recipePreviewEscapeAttribute;

function action(label, run, icon = '', caption = '') {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'quick-action';
    button.title = label;
    button.setAttribute('aria-label', label);
    if (icon) button.innerHTML = recipeEditSvgIcon(icon);
    if (!icon || caption) button.append(caption || label);
    button.addEventListener('click', run);
    return button;
}

function setInput(control, value) {
    if (control.value === value) return;
    control.value = value;
    control.dispatchEvent(new Event('input', {bubbles: true}));
    control.dispatchEvent(new Event('change', {bubbles: true}));
}

// On phones the on-screen keyboard can shrink only the visual viewport.
export function fitDialog(box) {
    const viewport = window.visualViewport;
    if (!viewport) return;
    const fit = () => {
        box.style.setProperty('--dialog-height', viewport.height + 'px');
        box.style.setProperty('--dialog-top', viewport.offsetTop + 'px');
    };
    fit();
    viewport.addEventListener('resize', fit);
    viewport.addEventListener('scroll', fit);
    box.addEventListener('close', () => {
        viewport.removeEventListener('resize', fit);
        viewport.removeEventListener('scroll', fit);
    }, {once:true});
}

function dialog(title, html, apply, setup) {
    const box = document.createElement('dialog');
    box.className = 'preview-edit-dialog';
    const titleId = 'quick-dialog-title-' + document.querySelectorAll('dialog.preview-edit-dialog').length;
    box.setAttribute('aria-labelledby', titleId);
    box.innerHTML = `<form><header><h2 id="${titleId}">${esc(title)}</h2>
        <button type="button" aria-label="Close" data-dismiss>×</button></header>
        <div class="quick-fields">${html}</div><p role="alert"></p>
        <footer><button type="button" data-dismiss>Cancel</button><button type="submit" class="is-primary">Done</button></footer></form>`;
    document.body.append(box);
    const form = box.querySelector('form');
    form.querySelectorAll('[data-dismiss]').forEach(button => button.onclick = () => box.close());
    box.addEventListener('close', () => box.remove(), {once: true});
    box.addEventListener('keydown', event => {
        if (event.key === 'Escape') event.stopPropagation();
    });
    form.onsubmit = event => {
        event.preventDefault();
        const error = apply(Object.fromEntries(new FormData(form)), form);
        if (error) box.querySelector('[role="alert"]').textContent = error;
        else box.close();
    };
    setup?.(form);
    box.showModal();
    const first = form.querySelector('[autofocus]') || form.querySelector('.quick-fields :is(input:not([type=hidden]),textarea,select)');
    first?.focus();
    return box;
}

const input = (label, name, value = '', attributes = '') =>
    `<label>${esc(label)}<input name="${name}" value="${attr(value)}" ${attributes}></label>`;
const area = (label, name, value = '') =>
    `<label>${esc(label)}<textarea name="${name}" required rows="3">${esc(value)}</textarea></label>`;
const select = (label, name, selected, options) =>
    `<label>${esc(label)}<select name="${name}">${options.map(([key, text]) =>
        `<option value="${attr(key)}" ${key === selected ? 'selected' : ''}>${esc(text)}</option>`).join('')}</select></label>`;
const suggestions = (id, options) =>
    `<datalist id="${id}">${options.map(item => `<option value="${attr(item)}"></option>`).join('')}</datalist>`;

export {action, setInput, dialog, input, area, select, suggestions};
