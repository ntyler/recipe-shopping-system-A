// Server-rendered library links also work on direct visits and in new tabs.
(() => {
    const source = document.getElementById("masterDataShortcuts");
    const [workspace, ...libraries] = JSON.parse(source.textContent);
    const owner = source.dataset.owner;
    const preference = "aiPantry.masterData." + owner;
    let tabs = document.querySelector(".master-data-tabs[data-library]");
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
    if (!tabs) syncLinks();
    window.addEventListener("pageshow", syncLinks);
    window.addEventListener("storage", event => {
        if (!tabs && (event.key === null || event.key === preference)) syncLinks();
    });

    // The user can return to the Settings panel they left in this tab.
    // Never store a query string, an arbitrary URL or a selected record.
    const settingsEntry = document.querySelector(".master-settings-entry [data-master-entry]");
    const returnKey = preference + ".return";
    settingsEntry?.addEventListener("click", event => {
        if (tabs || !owner || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        const target = location.hash.slice(1);
        try {
            if (Object.hasOwn(SETTINGS_SECTION_TARGETS, target)) sessionStorage.setItem(returnKey, target);
            else sessionStorage.removeItem(returnKey);
        } catch { /* Use the Settings root. */ }
    });
    function syncReturnLink() {
        const back = document.querySelector("[data-master-return]");
        if (!owner || !back) return;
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
    function bindPopup(popup, signal) {
        if (!popup) return;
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
                window.addEventListener("scroll", position, {capture: true, signal});
                window.addEventListener("resize", position, {signal});
            } else {
                window.removeEventListener("scroll", position, true);
                window.removeEventListener("resize", position);
            }
        });
    }

    bindPopup(document.getElementById("masterDataHelp"));
    if (!tabs) return;

    const shell = document.querySelector("[data-master-workspace]");
    const panel = document.getElementById("settingsMasterDataPanel");
    const settingsNav = document.getElementById("masterSettingsNav");
    // A page served from the old template cache can still use ordinary links.
    const canSwap = !!(shell && settingsNav && panel?.querySelector("[data-master-expand]"));
    const guards = new Set();
    // Only pristine, unfiltered registries may be reused in this document.
    // Never retain live editors, selected records or health/profile libraries.
    const reusable = new Set(libraries
        .filter(item => ["ingredients", "equipment", "units", "types", "store_sections", "cuisine_categories"].includes(item.key))
        .map(item => new URL(item.url, location.href).href));
    const recent = new Map();
    const invalidate = () => recent.clear();
    const initializers = new Map();
    let scope = new AbortController();
    // A library owns its document handlers, popovers and polling for exactly
    // as long as its panel is mounted. Element listeners leave with the DOM.
    window.masterEditor = {
        get signal() { return scope.signal; },
        invalidate,
        // Retain the initializer, never its per-visit state or listeners.
        mount(initialize) {
            initializers.set(document.currentScript.src, initialize);
            initialize();
        },
        listen(target, type, handler, options = {}) {
            if (type === "beforeunload") guards.add(handler);
            if (typeof options === "boolean") options = {capture: options};
            target?.addEventListener(type, handler, {...options, signal: scope.signal});
        },
        onLeave(cleanup) { scope.signal.addEventListener("abort", cleanup, {once: true}); },
    };

    function hasUnsavedEdits() {
        const check = new Event("beforeunload", {cancelable: true});
        for (const guard of guards) guard(check);
        return check.defaultPrevented;
    }

    function updateExpandLabel() {
        const expanded = shell.classList.contains("is-expanded");
        panel.querySelector("[data-master-expand] span").textContent =
            expanded ? "Restore workspace" : "Expand workspace";
    }

    function bindTabs() {
        syncLinks();
        syncReturnLink();
        if (canSwap) updateExpandLabel();
        bindPopup(tabs.querySelector("#masterMore"), scope.signal);
        const links = tabs.querySelector(".master-library-links");
        const items = [...links.children];
        const more = tabs.querySelector(".master-library-more");
        const overflow = tabs.querySelector("#masterMore");
        const select = tabs.querySelector("select");
        select.addEventListener("change", () => {
            const url = select.value;
            // Leave the original selection in place if the user cancels navigation.
            select.selectedIndex = items.findIndex(link => link.hasAttribute("aria-current"));
            if (canSwap) visit(url);
            else location.assign(url);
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
        // ResizeObserver also runs before the first paint. Avoid forcing an
        // extra layout of the table while its editors are still mounting.
        const observer = new ResizeObserver(fitLibraries);
        observer.observe(tabs);
        window.masterEditor.onLeave(() => observer.disconnect());
    }

    const loaded = new Set();

    async function mountEditors(next) {
        const holder = document.querySelector("[data-master-scripts]");
        for (const script of holder.querySelectorAll("script[src]")) {
            loaded.add(new URL(script.src).pathname);
        }
        holder.replaceChildren(...next.querySelectorAll('script[type="application/json"]'));
        const pending = [];
        // Shared helper scripts declare globals once. Only editor entry points
        // need to run again when revisiting a library.
        for (const source of next.querySelectorAll("script[src]")) {
            const url = new URL(source.getAttribute("src"), location.href);
            if (url.origin !== location.origin) throw new Error("Invalid library script");
            if (loaded.has(url.pathname) && !source.hasAttribute("data-master-init")) continue;
            const initialize = initializers.get(url.href);
            if (initialize) {
                if (pending.length) await Promise.all(pending);
                initialize();
                continue;
            }
            const script = document.createElement("script");
            script.src = url.href;
            script.async = false;
            pending.push(new Promise((resolve, reject) => {
                script.onload = resolve;
                script.onerror = reject;
            }));
            holder.append(script);
        }
        await Promise.all(pending);
        if (panel.querySelector(".store-section-master-page")) initStoreSectionMasterPage();
    }

    function readView(doc) {
        const shortcuts = doc.getElementById("masterDataShortcuts");
        const content = doc.getElementById(panel.id);
        const scripts = doc.querySelector("[data-master-scripts]");
        // Rebuild the full shell if the account or allowed libraries changed.
        if (shortcuts?.dataset.owner !== owner || shortcuts.textContent !== source.textContent ||
            !content?.querySelector(".master-data-tabs") || !scripts) throw new Error("Workspace changed");
        return {
            content, scripts, title: doc.title, mainClass: doc.querySelector("main").className,
            dataset: {...doc.body.dataset}, styles: [...doc.querySelectorAll("link[data-master-style]")],
        };
    }

    function copyView(view) {
        return {
            ...view,
            content: view.content.cloneNode(true),
            scripts: view.scripts.cloneNode(true),
            styles: view.styles.map(link => link.cloneNode(true)),
        };
    }

    function remember(href, view) {
        if (!owner || !reusable.has(href) || document.hidden) return;
        recent.delete(href);
        if (recent.size >= 3) recent.delete(recent.keys().next().value);
        recent.set(href, {view: copyView(view), expires: performance.now() + 30000});
    }

    async function loadView(url) {
        const cached = recent.get(url.href);
        if (cached && performance.now() < cached.expires) {
            // Keep the three most recently used views without extending freshness.
            recent.delete(url.href);
            recent.set(url.href, cached);
            return copyView(cached.view);
        }
        const response = await fetch(url, {cache: "no-store", headers: {Accept: "text/html"}});
        if (!response.ok || response.redirected) throw new Error("Open the full page");
        const view = readView(new DOMParser().parseFromString(await response.text(), "text/html"));
        remember(url.href, view);
        return view;
    }

    // The initial registry scripts are deferred. Capture their original markup
    // after parsing and before they decorate fields and attach event handlers.
    if (canSwap && owner && reusable.has(location.href)) {
        document.addEventListener("readystatechange", () => {
            // A resize may already have moved some links into the More menu.
            if (document.querySelector("[data-master-scripts]") && !tabs.querySelector("#masterMore a")) {
                remember(location.href, readView(document));
            }
        }, {once: true});
    }
    bindTabs();
    if (!canSwap) return;
    window.addEventListener("pagehide", invalidate);
    window.addEventListener("blur", invalidate);
    window.addEventListener("storage", invalidate);
    document.addEventListener("visibilitychange", invalidate);
    // Edits in one registry can affect the options and counts in another.
    for (const type of ["input", "change", "submit", "drop", "click"]) {
        panel.addEventListener(type, event => {
            if (event.target.closest(".master-library-bar")) return;
            if (type !== "click" || event.target.closest("button")) invalidate();
        }, true);
    }
    const layout = new ResizeObserver(() => {
        const compact = !!panel.querySelector(".master-settings-menu")?.offsetWidth;
        if (compact) settingsNav.setAttribute("popover", "auto");
        else settingsNav.removeAttribute("popover");
    });
    layout.observe(shell);

    // Keep positions for this document only. Never persist record contents or filters.
    const scrollPositions = new Map();
    let index = history.state?.masterIndex ?? 0;
    history.replaceState({...history.state, masterIndex: index}, "");
    let loading = false;

    async function visit(href, historyIndex) {
        const restoring = historyIndex !== undefined;
        if (loading) {
            if (restoring) location.reload();
            return;
        }
        const url = new URL(href, location.href);
        if (!restoring && url.href === location.href) return;
        if (hasUnsavedEdits()) {
            // Use the editor's native browser prompt for an ordinary link.
            if (!restoring) return location.assign(url);
            if (!window.confirm("Leave this library and discard your unsaved changes?")) {
                history.go(index - historyIndex);
                return;
            }
        }
        loading = true;
        panel.inert = true;
        panel.setAttribute("aria-busy", "true");
        try {
            const {title, mainClass, dataset, content, scripts, styles} = await loadView(url);

            scrollPositions.set(index, panel.closest("main").scrollTop);
            if (restoring) index = historyIndex;
            else history.pushState({masterIndex: ++index}, "", url);
            scope.abort();
            guards.clear();
            scope = new AbortController();
            document.title = title;
            const main = panel.closest("main");
            main.className = mainClass;
            for (const name of ["userId", "viewerUserId"]) {
                if (name in dataset) document.body.dataset[name] = dataset[name];
                else delete document.body.dataset[name];
            }
            document.querySelectorAll("link[data-master-style]").forEach(link => link.remove());
            const ready = styles.map(link => new Promise((resolve, reject) => {
                link.onload = resolve;
                link.onerror = reject;
            }));
            // Route pages load the theme via the display bundle. Standalone
            // shells can still include the individual theme stylesheet.
            const theme = document.querySelector('link[href*="/recipe-display.bundle.css"], link[href*="/light-mode.css"]');
            if (theme) theme.before(...styles);
            else document.head.append(...styles);
            panel.replaceChildren(...content.childNodes);
            tabs = panel.querySelector(".master-data-tabs");
            bindTabs();
            await Promise.all([...ready, mountEditors(scripts)]);
            panel.inert = false;
            panel.removeAttribute("aria-busy");
            main.scrollTop = restoring ? scrollPositions.get(index) || 0 : 0;
            const heading = panel.querySelector("h1");
            if (heading) {
                heading.tabIndex = -1;
                heading.focus({preventScroll: true});
            }
        } catch {
            // Keep the canonical route usable for expired sessions and failed requests.
            if (url.href === location.href) location.reload();
            else location.assign(url);
        } finally {
            loading = false;
        }
    }

    panel.addEventListener("click", event => {
        if (event.target.closest("[data-master-expand]")) {
            shell.classList.toggle("is-expanded");
            updateExpandLabel();
            return;
        }
        const link = event.target.closest(".master-data-tabs a");
        if (!link || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey ||
            event.shiftKey || event.altKey || link.origin !== location.origin) return;
        event.preventDefault();
        visit(link.href);
    });
    window.addEventListener("popstate", event => {
        const target = event.state?.masterIndex;
        if (Number.isInteger(target) && target !== index) visit(location.href, target);
    });
})();
