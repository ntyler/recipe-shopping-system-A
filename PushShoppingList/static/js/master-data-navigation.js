// Navigation is separate from the editors. Links use normal browser history
// and the same beforeunload checks as a direct visit or a refresh.
(() => {
    const source = document.getElementById("masterDataShortcuts");
    const [workspace, ...libraries] = JSON.parse(source.textContent);
    const owner = source.dataset.owner;
    const preference = "aiPantry.masterData." + owner;
    const tabs = document.querySelector(".master-data-tabs[data-library]");
    const back = document.querySelector("[data-master-return]");
    const entryLinks = document.querySelectorAll("[data-master-entry]");

    function syncLinks() {
        let preferred;
        try {
            if (owner && tabs) localStorage.setItem(preference, tabs.dataset.library);
            if (owner) preferred = localStorage.getItem(preference);
        } catch { /* The default link works when browser storage is disabled. */ }
        // Only a key can be remembered. URLs always come from the current server list.
        workspace.url = (libraries.find(item => item.key === preferred) || libraries[0]).url;
        entryLinks.forEach(link => { link.href = workspace.url; });
    }
    syncLinks();
    window.addEventListener("pageshow", syncLinks);
    window.addEventListener("storage", event => {
        if (!tabs && (event.key === null || event.key === preference)) syncLinks();
    });

    // The user can return to the Settings panel they left in this tab.
    // Never store a query string, an arbitrary URL or a selected record.
    const settingsEntry = document.querySelector(".master-settings-entry [data-master-entry]");
    const returnKey = preference + ".return";
    settingsEntry?.addEventListener("click", event => {
        if (!owner || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        const target = location.hash.slice(1);
        try {
            if (Object.hasOwn(SETTINGS_SECTION_TARGETS, target)) sessionStorage.setItem(returnKey, target);
            else sessionStorage.removeItem(returnKey);
        } catch { /* Use the Settings root. */ }
    });
    if (owner && back) {
        try {
            const target = sessionStorage.getItem(returnKey);
            if (Object.hasOwn(SETTINGS_SECTION_TARGETS, target) &&
                (target !== "chatGptModelsSection" || document.querySelector("[data-model-owner]"))) {
                back.hash = target;
            }
        } catch { /* Use the Settings root. */ }
    }

    window.masterDataPageResults = query => {
        if (query.length < 2) return [];
        return [workspace, ...libraries]
            .filter(item => normalizeAppShellSearchText(item.title + " " + item.keywords).includes(query))
            .map(item => ({
                title: item.title, type: "Page", secondary: "Settings", url: item.url,
                group: "pages", icon: "pages", masterShortcut: true,
            }));
    };

    // Both popovers use the browser's top layer so scrollable tables and the
    // Settings panel can't clip them. Native popovers handle Escape and dismissal.
    for (const popup of document.querySelectorAll(".master-navigation-popup")) {
        const trigger = document.querySelector('[popovertarget="' + popup.id + '"]');
        function position() {
            const anchor = trigger.getBoundingClientRect();
            const gap = 8;
            const left = popup.id === "masterMore" ? anchor.right - popup.offsetWidth : anchor.left;
            const top = anchor.bottom + gap + popup.offsetHeight <= innerHeight
                ? anchor.bottom + gap : anchor.top - popup.offsetHeight - gap;
            popup.style.left = Math.max(gap, Math.min(left, innerWidth - popup.offsetWidth - gap)) + "px";
            popup.style.top = Math.max(gap, top) + "px";
        }
        popup.addEventListener("toggle", () => {
            const open = popup.matches(":popover-open");
            trigger.setAttribute("aria-expanded", String(open));
            if (open) {
                position();
                popup.querySelector("a")?.focus({preventScroll: true});
                window.addEventListener("scroll", position, true);
                window.addEventListener("resize", position);
            } else {
                window.removeEventListener("scroll", position, true);
                window.removeEventListener("resize", position);
            }
        });
    }

    if (!tabs) return;
    const links = tabs.querySelector(".master-library-links");
    const items = [...links.children];
    const more = tabs.querySelector(".master-library-more");
    const overflow = tabs.querySelector("#masterMore");
    const select = tabs.querySelector("select");
    select.addEventListener("change", () => {
        const url = select.value;
        // Leave the original selection in place if the user cancels navigation.
        select.selectedIndex = items.findIndex(link => link.hasAttribute("aria-current"));
        location.assign(url);
    });

    function fitLibraries() {
        if (overflow.matches(":popover-open")) overflow.hidePopover();
        if (overflow.childElementCount) links.replaceChildren(...items);
        more.hidden = true;
        if (!links.offsetWidth || links.offsetWidth <= tabs.clientWidth) return;

        more.hidden = false;
        const gap = parseFloat(getComputedStyle(tabs).columnGap);
        let remaining = tabs.clientWidth - more.getBoundingClientRect().width;
        const widths = items.map(link => link.getBoundingClientRect().width + gap);
        const active = items.findIndex(link => link.hasAttribute("aria-current"));
        remaining -= widths[active];
        // Reserve the current library even when it is last in the registry.
        items.forEach((link, index) => {
            if (index === active) return;
            if (widths[index] <= remaining) remaining -= widths[index];
            else overflow.append(link);
        });
    }
    fitLibraries();
    new ResizeObserver(fitLibraries).observe(tabs);
    document.fonts.ready.then(fitLibraries);
})();
