"use strict";
// One menu per master library. The page owns the values, actions and persistence.
window.createMasterDataDropdown = function ({root, id}) {
    const menu = document.createElement("div");
    menu.id = id;
    menu.className = "unit-category-menu";
    menu.setAttribute("role", "menu");
    menu.setAttribute("popover", "manual");
    root.append(menu);
    const config = new WeakMap();
    let trigger, typeahead, typedAt;

    function close(restore = true) {
        if (!trigger) return;
        const previous = trigger;
        trigger = null;
        menu.hidePopover();
        previous.setAttribute("aria-expanded", "false");
        if (restore && previous.isConnected) previous.focus({preventScroll:true});
        if (menu.parentNode !== root) root.append(menu);
    }
    function position() {
        if (!trigger) return;
        if (!trigger.isConnected || !trigger.getClientRects().length) return close(false);
        const rect = trigger.getBoundingClientRect(), view = window.visualViewport;
        const left = (view?.offsetLeft || 0) + 12, top = (view?.offsetTop || 0) + 12;
        const right = left + (view?.width || innerWidth) - 24;
        const bottom = top + (view?.height || innerHeight) - 24;
        if (rect.bottom < top || rect.top > bottom) return close(false);
        const above = rect.top - top - 4, below = bottom - rect.bottom - 4;
        const list = menu.querySelector(".master-choice-list");
        const overflow = list ? list.scrollHeight - list.clientHeight : 0;
        const height = Math.min(400, menu.scrollHeight + overflow + 2);
        const flip = below < height && above > below;
        menu.style.maxHeight = Math.max(0, Math.min(400, flip ? above : below)) + "px";
        menu.style.maxWidth = Math.max(0, right - left) + "px";
        menu.style.minWidth = Math.min(right - left, Math.max(240, rect.width)) + "px";
        const bounds = menu.getBoundingClientRect();
        menu.style.left = Math.max(left, Math.min(rect.left, right - bounds.width)) + "px";
        menu.style.top = (flip ? rect.top - bounds.height - 4 : rect.bottom + 4) + "px";
    }
    function focusItem(item) {
        if (!item) return;
        item.focus({preventScroll:true});
        const list = item.parentElement;
        const top = list.getBoundingClientRect().top + list.clientTop, rect = item.getBoundingClientRect();
        if (rect.top < top) list.scrollTop -= top - rect.top;
        else if (rect.bottom > top + list.clientHeight) list.scrollTop += rect.bottom - top - list.clientHeight;
    }
    function addItem(label, action, role, parent = menu) {
        const item = document.createElement("button");
        item.type = "button";
        item.textContent = label;
        item.setAttribute("aria-label", label);
        item.tabIndex = -1;
        item.setAttribute("role", role);
        item.onclick = () => { close(); action(); };
        parent.append(item);
        return item;
    }
    function open(control) {
        if (trigger === control) return close();
        close(false);
        const spec = config.get(control);
        if (control.disabled || !spec || spec.disabled?.()) return;
        if (spec.onOpen?.(control)===false) return;
        trigger = control;
        typeahead = "";
        typedAt = 0;
        // A modal makes siblings inert. Keep the top-layer popover inside its owner.
        const host = control.closest("dialog[open]") || root;
        if (menu.parentNode !== host) host.append(menu);
        menu.replaceChildren();
        menu.setAttribute("aria-label", spec.label);
        const list = spec.pinActions && spec.actions?.length ? document.createElement("div") : menu;
        if (list !== menu) {
            list.className = "master-choice-list";
            menu.append(list);
        }
        const search=spec.search ? document.createElement("input") : null;
        if (search) {
            search.type="search";
            search.placeholder=spec.search;
            search.setAttribute("aria-label",spec.search);
            menu.prepend(search);
        }
        for (const option of spec.options()) {
            const item = addItem(option.label, () => spec.select(option.key), spec.checked?"menuitemcheckbox":"menuitemradio", list);
            const check=()=>item.setAttribute("aria-checked", String(spec.checked?spec.checked(option.key):option.key===control.value));
            check();
            if (spec.checked) item.onclick=()=>{ spec.select(option.key); check(); position(); };
            if (search) item.dataset.search=option.search || option.label;
            item.dataset[spec.valueKey || "value"] = option.key;
        }
        if (search) {
            const empty=document.createElement("span");
            empty.dataset.empty="";
            empty.textContent="No matching restrictions";
            list.append(empty);
            search.oninput=()=>{
                const term=search.value.trim().toLowerCase();
                for (const el of list.querySelectorAll("button")) el.hidden=!el.dataset.search.toLowerCase().includes(term);
                empty.hidden=!!list.querySelector("button:not([hidden])");
                position();
            };
            empty.hidden=!!list.querySelector("button");
        }
        if (spec.actions?.length && menu.childElementCount) {
            const separator = document.createElement("div");
            separator.setAttribute("role", "separator");
            menu.append(separator);
        }
        for (const [label, action] of spec.actions || []) {
            addItem(label, action, "menuitem").setAttribute("aria-haspopup", "dialog");
        }
        control.setAttribute("aria-expanded", "true");
        menu.showPopover();
        position();
        if (search) search.focus({preventScroll:true});
        else focusItem(menu.querySelector('[aria-checked="true"]') || menu.querySelector("button"));
    }
    function bind(control, spec) {
        config.set(control, spec);
        control.type = "button";
        control.setAttribute("aria-haspopup", "menu");
        control.setAttribute("aria-controls", id);
        control.setAttribute("aria-expanded", "false");
        control.addEventListener("click", () => open(control));
        control.addEventListener("keydown", event => {
            if (event.key === "ArrowDown" || event.key === "ArrowUp") {
                event.preventDefault();
                event.stopPropagation();
                open(control);
            }
        });
    }
    menu.addEventListener("keydown", event => {
        const items = [...menu.querySelectorAll("button:not([hidden])")], index = items.indexOf(document.activeElement);
        if (event.target.matches("input") && !["ArrowDown","ArrowUp","Escape","Tab"].includes(event.key)) {
            if (event.key==="Enter") { event.preventDefault(); items.find(el=>el.dataset.search)?.click(); }
            return;
        }
        if (event.key === "Tab") return close();
        if (event.key === "Escape") {
            event.preventDefault();
            event.stopPropagation();
            return close();
        }
        let next;
        if (event.key === "Home") next = 0;
        else if (event.key === "End") next = items.length - 1;
        else if (event.key === "ArrowDown") next = (index + 1) % items.length;
        else if (event.key === "ArrowUp") next = (index - 1 + items.length) % items.length;
        else if (event.key.length === 1 && event.key !== " " && !event.ctrlKey && !event.metaKey && !event.altKey) {
            typeahead = Date.now() - typedAt > 700 ? event.key : typeahead + event.key;
            typedAt = Date.now();
            next = items.findIndex(item => item.textContent.toLocaleLowerCase().startsWith(typeahead.toLocaleLowerCase()));
        }
        if (next !== undefined) {
            event.preventDefault();
            event.stopPropagation();
            if (next >= 0) focusItem(items[next]);
        }
    });
    const outside = event => {
        if (trigger && !menu.contains(event.target) && !trigger.contains(event.target)) close(false);
    };
    window.masterEditor.listen(document, "pointerdown", outside, true);
    window.masterEditor.listen(document, "focusin", outside, true);
    window.masterEditor.listen(document, "scroll", event => {
        if (trigger && !menu.contains(event.target)) position();
    }, true);
    window.masterEditor.listen(window, "resize", position);
    window.masterEditor.listen(window.visualViewport, "resize", position);
    return {bind, open, close};
};
