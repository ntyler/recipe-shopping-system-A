// Shared by Menus and the cookbook's Linked Menus tab.
window.createMenuViewer = function createMenuViewer(panel, scope, lifetime, covers, linked) {
    "use strict";
    const find = selector => panel.querySelector(selector);
    const shell = find(".mv-shell"), strip = find(".mv-strip"), jump = find(".mv-nav input");
    const compare = find("[data-compare]"), full = find("[data-full]");
    const desktop = matchMedia("(min-width: 840px)");
    const panes = [...panel.querySelectorAll(".mv-pane")].map(element => ({
        element, select:element.querySelector("select"), edit:element.querySelector("a"),
        sheet:element.querySelector(".mv-sheet"), message:element.querySelector(".mv-message"),
    }));
    const [main, other] = panes;
    const date = new Intl.DateTimeFormat(undefined, {dateStyle:"medium", timeStyle:"short"});
    const stamp = row => (row.updated || row.created) ? date.format(row.updated || row.created) : "";
    const clamp = (n, min, max) => Math.max(min, Math.min(max, n));
    const positionKey = row => scope + "page:" + row.id;
    const pages = () => Math.max(covers.get(main.row).pages, covers.get(other.row)?.pages || 0);
    const cache = new Map(), warming = new Map(), refreshing = new Map();
    let versions, page, zoom, x, y, thumbs, session;
    const comparing = () => !other.element.hidden;
    const differences = createMenuComparison(panel, panes, covers, go, refresh);

    // Keep page and strip requests separate. Reuse in-flight prefetches when turning pages.
    async function json(url, signal = session.signal) {
        const response = await fetch(url, {signal, headers:{Accept:"application/json"}});
        if (!response.ok || response.redirected) {
            const error = new Error("Couldn’t load this page.");
            error.status = response.status;
            throw error;
        }
        return response.json();
    }
    // Edits or a new print layout can invalidate the open version. Refresh the cover
    // and strip together so we never mix pages from two different revisions.
    function refresh(row, cover, signal) {
        if (signal.aborted || covers.get(row) !== cover) return;
        if (!refreshing.has(row)) {
            const task = json(row.preview, signal).then(({preview}) => {
                if (signal.aborted || covers.get(row) !== cover) return;
                if (!preview || (preview.version === cover.version && preview.document === cover.document &&
                    preview.pages === cover.pages)) throw new Error("Couldn’t refresh this version.");
                covers.set(row, preview);
                if (comparing() && (main.row === row || other.row === row)) {
                    comparePair();
                } else if (main.row === row) {
                    buildStrip();
                    go(page);
                } else if (other.row === row) display(other);
            }).finally(() => { if (refreshing.get(row) === task) refreshing.delete(row); });
            refreshing.set(row, task);
        }
        return refreshing.get(row);
    }
    function images(row, number, miniature = false) {
        const cover = covers.get(row);
        if (!miniature && number === 1) return Promise.resolve([cover.image]);
        const url = new URL(row.preview, location.origin);
        url.searchParams.set("page", number);
        url.searchParams.set("v", cover.version);
        if (cover.document) url.searchParams.set("document", cover.document);
        if (miniature) url.searchParams.set("strip","1");
        const key = url.href;
        if (!cache.has(key)) {
            // The first request may need to paginate a cold design. Don't race it for the same file lock.
            const {signal} = session;
            const first = warming.get(row);
            const request = () => {
                if (covers.get(row) !== cover) throw new Error("Menu updated.");
                return json(url, signal);
            };
            const task = (first ? first.then(request, request) : request()).then(result => {
                if (result.pages !== cover.pages || !result.images?.length) throw new Error("Menu changed. Refresh the library.");
                return result.images;
            }).catch(async error => {
                if (cache.get(key) === task) cache.delete(key);
                if (error.status === 409) await refresh(row, cover, signal);
                throw error;
            });
            cache.set(key, task);
            if (!first) {
                warming.set(row, task);
                const done = () => { if (warming.get(row) === task) warming.delete(row); };
                task.then(done, done);
            }
            if (cache.size > 20) cache.delete(cache.keys().next().value);
        }
        return cache.get(key);
    }
    function notice(pane, text, retry) {
        pane.message.hidden = !text;
        pane.message.querySelector("span").textContent = text;
        const button = pane.message.querySelector("button");
        button.hidden = !retry;
        button.onclick = retry || null;
    }
    function clear(pane) {
        pane.ticket = null;
        pane.sheet.querySelector("img")?.remove();
        pane.sheet.querySelector(".mv-marks").replaceChildren();
        notice(pane, "");
    }
    async function display(pane, number = page) {
        clear(pane);
        pane.number = number;
        const row = pane.row, count = covers.get(row).pages;
        const pageLabel = pane.element.querySelector(".mv-page-number");
        pageLabel.hidden = !comparing();
        pageLabel.textContent = number > count ? "—" : "p. " + number + "/" + count;
        if (number > count) {
            notice(pane, "This version ends on page " + count + ".");
            return;
        }
        const ticket = pane.ticket = {};
        notice(pane, "Loading page " + number + "…");
        try {
            const [source] = await images(row, number);
            if (ticket !== pane.ticket) return;
            const image = new Image();
            image.draggable = false;
            image.alt = [row.name, row.versionName || row.design, "Page " + number + " of " + count].filter(Boolean).join(" · ");
            image.src = source;
            await image.decode();
            if (ticket !== pane.ticket) return;
            notice(pane, "");
            pane.sheet.append(image);
            differences.draw(pane);
            transform();
            for (const n of [number + 1, number - 1]) {
                if (n > 1 && n <= count) images(row, n).catch(() => {});
            }
        } catch (error) {
            if (ticket === pane.ticket) notice(pane, error.message, () => display(pane, number));
        }
    }

    // Numbered buttons work even while their miniature images are loading.
    function buildStrip() {
        thumbs?.disconnect();
        strip.replaceChildren();
        strip.hidden = pages() === 1;
        if (strip.hidden) return;
        const row = pages() > covers.get(main.row).pages ? other.row : main.row;
        const observer = thumbs = new IntersectionObserver(entries => {
            for (const entry of entries) {
                if (!entry.isIntersecting || observer !== thumbs) continue;
                const group = entry.target;
                observer.unobserve(group);
                images(row, Number(group.dataset.start), true).then(batch => {
                    if (observer !== thumbs) return;
                    batch.forEach((src, i) => {
                        const image = new Image();
                        image.alt = "";
                        image.src = src;
                        group.children[i].prepend(image);
                    });
                }).catch(() => { /* Page numbers remain available offline. */ });
            }
        }, {root:strip, rootMargin:"0px 90px"});
        for (let n = 1; n <= pages(); n += 8) {
            const group = document.createElement("div");
            group.dataset.start = n;
            for (let i = n; i < n + 8 && i <= pages(); i++) {
                const button = document.createElement("button");
                button.textContent = i;
                button.dataset.page = i;
                button.setAttribute("aria-label", "Go to page " + i);
                button.onclick = () => go(i);
                group.append(button);
            }
            strip.append(group);
            observer.observe(group);
        }
    }
    function go(n, rightPage = n, fromChange = false) {
        if (!fromChange) differences.unselect();
        page = clamp(Math.round(n) || page || 1, 1, pages());
        jump.max = pages();
        jump.value = page;
        jump.disabled = pages() === 1;
        jump.nextElementSibling.textContent = pages();
        for (const button of panel.querySelectorAll("[data-go]")) {
            button.disabled = ["first","prev"].includes(button.dataset.go) ? page === 1 : page === pages();
        }
        const row = main.row, cover = covers.get(row);
        if (typeof safeStorageSet === "function") safeStorageSet(sessionStorage, positionKey(row), String(Math.min(cover.pages,page)));
        find(".mv-heading h3").textContent = row.name;
        find(".mv-heading small").textContent = comparing() && fromChange && page !== rightPage ?
            "Left page " + page + " · Right page " + rightPage : ["Page " + page + " of " + pages(),
            cover.source === "pdf" && "PDF", stamp(row)].filter(Boolean).join(" · ");
        strip.querySelector("[aria-current]")?.removeAttribute("aria-current");
        const active = strip.querySelector('[data-page="' + page + '"]');
        if (active) {
            active.setAttribute("aria-current","page");
            const box = active.getBoundingClientRect(), bar = strip.getBoundingClientRect();
            if (strip.scrollHeight > strip.clientHeight + 1) {
                strip.scrollTop += box.top - bar.top + (box.height - bar.height) / 2;
            } else {
                strip.scrollLeft += box.left - bar.left + (box.width - bar.width) / 2;
            }
        }
        x = y = 0;
        display(main);
        if (comparing() && covers.has(other.row)) display(other, fromChange ? rightPage : page);
    }
    for (const button of panel.querySelectorAll("[data-go]")) {
        button.onclick = () => go({first:1, prev:page - 1, next:page + 1, last:pages()}[button.dataset.go]);
    }
    jump.onfocus = () => jump.select();
    jump.onchange = () => go(jump.valueAsNumber);
    jump.onkeydown = event => {
        if (event.key === "Enter") {
            event.preventDefault();
            jump.blur();
        }
    };

    function options() {
        find("[data-timeline]").hidden = !main.row.history;
        compare.hidden = versions.length < 2 || !desktop.matches;
        compare.setAttribute("aria-pressed", String(comparing()));
        const duplicates = new Map();
        const names = versions.map(row => {
            const name = [row.name !== main.row.name && row.name, row.versionName || row.design ||
                (row.name === main.row.name ? "Menu" : ""), versions.length > 1 && stamp(row)].filter(Boolean).join(" · ");
            duplicates.set(name, (duplicates.get(name) || 0) + 1);
            return name;
        });
        for (const pane of panes) {
            if (pane.element.hidden || !pane.row) continue;
            const edit = new URL(pane.row.download || pane.row.edit, location.origin);
            if (linked && edit.searchParams.has("menu")) edit.searchParams.set("from","linked");
            pane.edit.href = edit;
            pane.edit.hidden = !!pane.row.historical;
            const activate = pane.element.querySelector(".ma-pane");
            if (activate) {
                activate.hidden = !(pane.row.history || pane.row.mid || pane.row.historical);
                const book=panel.closest("[data-active-book]")?.dataset.activeBook;
                const active=pane.row.activations?.some(a=>a.kind==="active" && (!book || a.book===book) && (pane.row.key || !a.newer));
                activate.textContent=active?"Active":"Set active";
                activate.title=active?"Manage active menu":"Set as active menu";
                activate.setAttribute("aria-label",activate.title+" · "+(pane.row.versionName || pane.row.name));
                activate.classList.toggle("ml-active",!!active);
                activate.onclick = ()=>ActiveMenus.fromRow(panel,pane.row);
            }
            pane.edit.title = (pane.row.download ? "Download " : "Edit ") + pane.row.name;
            if (pane.row.download) pane.element.querySelector(".mv-open-pdf").href = pane.row.href;
            pane.select.disabled = versions.length === 1;
            pane.select.replaceChildren(...versions.map((row,i) => {
                const label = (duplicates.get(names[i]) > 1 ? "Version " + (i + 1) + " · " : "") + names[i];
                const option = new Option(label, row.id);
                option.disabled = pane === other && row.id === main.row.id;
                return option;
            }));
            pane.select.value = pane.row.id;
            pane.select.title = pane.select.selectedOptions[0].text;
        }
    }
    find("[data-timeline]").onclick = () => {
        const url = main.row.history;
        panel.close();
        panel.dispatchEvent(new CustomEvent("menu-timeline",{bubbles:true, detail:url}));
    };
    function comparePair() {
        options();
        buildStrip();
        differences.load();
        go(page);
    }
    async function choose(pane, row, chronological = false) {
        const request = pane.pending = {};
        const previous = main.row;
        if (comparing()) differences.reset();
        clear(pane);
        if (!covers.has(row)) {
            notice(pane, "Loading version…");
            try {
                const {preview} = await json(row.preview);
                if (pane.pending !== request) return;
                if (!preview) throw new Error();
                covers.set(row, preview);
            } catch {
                if (pane.pending !== request) return;
                notice(pane, "Couldn’t open this version.", () => choose(pane, row));
                return;
            }
        }
        pane.row = row;
        if (pane === main && comparing() && row === other.row) other.row = previous;
        if (comparing() && covers.has(other.row)) {
            if (chronological && (other.row.created || other.row.updated) < (main.row.created || main.row.updated)) {
                [main.row, other.row] = [other.row, main.row];
            }
            comparePair();
            return;
        }
        options();
        if (pane === main) {
            buildStrip();
            go(page);
        } else display(pane);
    }
    for (const pane of panes) {
        pane.select.onchange = () => choose(pane, versions.find(row => row.id === pane.select.value));
        pane.edit.onclick = () => { if (!pane.row.download) panel.close(); };
    }
    function stopCompare() {
        differences.close();
        other.pending = other.row = null;
        other.element.hidden = true;
        clear(other);
        if (panel.open) {
            options();
            buildStrip();
            go(page);
        }
    }
    find("[data-swap]").onclick = () => {
        [main.row, other.row] = [other.row, main.row];
        comparePair();
    };
    compare.onclick = () => {
        if (comparing()) stopCompare();
        else {
            other.element.hidden = false;
            other.row = versions.filter(row => row !== main.row)
                .sort((a,b) => (b.created || b.updated) - (a.created || a.updated))[0];
            options();
            choose(other, other.row, true);
        }
    };
    desktop.addEventListener("change", () => {
        if (panel.open) stopCompare();
    }, {signal:lifetime});

    // Pan is shared in comparison mode. Clamp each sheet to its own fitted page.
    function transform() {
        find("[data-fit]").textContent = Math.round(zoom * 100) + "%";
        find("[data-out]").disabled = zoom <= 1;
        find("[data-in]").disabled = zoom >= 5;
        for (const pane of panes) {
            const image = pane.sheet.querySelector("img");
            if (!image) continue;
            const w = pane.sheet.clientWidth, h = pane.sheet.clientHeight;
            const scale = Math.min(w / image.naturalWidth, h / image.naturalHeight) * zoom;
            const dx = Math.max(0, (image.naturalWidth * scale - w) / 2);
            const dy = Math.max(0, (image.naturalHeight * scale - h) / 2);
            const focus = differences.target(pane);
            const width = image.naturalWidth * scale, height = image.naturalHeight * scale;
            const fx = focus ? clamp((.5 - focus[0] - focus[2]/2)*width, -dx, dx) : 0;
            const fy = focus ? clamp((.5 - focus[1] - focus[3]/2)*height, -dy, dy) : 0;
            const left = clamp(x + fx, -dx, dx), top = clamp(y + fy, -dy, dy);
            if (pane === main) { x = left - fx; y = top - fy; }
            image.style.transform = "translate(" + left + "px," + top + "px) scale(" + zoom + ")";
            Object.assign(pane.sheet.querySelector(".mv-marks").style, {
                left: (left+(w-width)/2)+"px", top: (top+(h-height)/2)+"px",
                width: width+"px", height: height+"px",
            });
            pane.sheet.classList.toggle("mv-zoomed", zoom > 1);
        }
    }
    function magnify(value, ox = 0, oy = 0) {
        const next = clamp(value, 1, 5);
        x = next === 1 ? 0 : ox + (x - ox) * next / zoom;
        y = next === 1 ? 0 : oy + (y - oy) * next / zoom;
        zoom = next;
        transform();
    }
    find("[data-out]").onclick = () => magnify(zoom - .25);
    find("[data-in]").onclick = () => magnify(zoom + .25);
    find("[data-fit]").onclick = () => magnify(1);
    const resize = new ResizeObserver(() => { if (panel.open) transform(); });
    for (const {sheet} of panes) {
        const pointers = new Map();
        let start, gap;
        const distance = ([a,b]) => Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);
        sheet.onpointerdown = event => {
            if (event.button !== 0 || event.target.closest("button,.mm-clickable") || !sheet.querySelector("img")) return;
            sheet.setPointerCapture(event.pointerId);
            pointers.set(event.pointerId, event);
            start = pointers.size === 1 && zoom === 1 ? event : null;
            if (pointers.size === 2) gap = distance(pointers.values());
        };
        sheet.onpointermove = event => {
            const prior = pointers.get(event.pointerId);
            if (!prior) return;
            pointers.set(event.pointerId, event);
            if (pointers.size === 2) {
                const [a,b] = pointers.values();
                const next = distance([a,b]), rect = sheet.getBoundingClientRect();
                if (gap > 0) magnify(zoom * next / gap,
                    (a.clientX + b.clientX - rect.left - rect.right) / 2,
                    (a.clientY + b.clientY - rect.top - rect.bottom) / 2);
                gap = next;
            } else if (zoom > 1 && pointers.size === 1) {
                x += event.clientX - prior.clientX;
                y += event.clientY - prior.clientY;
                transform();
            }
        };
        sheet.onpointerup = event => {
            pointers.delete(event.pointerId);
            if (!start) return;
            const dx = event.clientX - start.clientX, dy = event.clientY - start.clientY;
            if (Math.abs(dx) > Math.max(35, Math.abs(dy) * 1.4)) go(page - Math.sign(dx));
            start = null;
        };
        sheet.onlostpointercapture = sheet.onpointercancel = event => {
            pointers.delete(event.pointerId);
            start = null;
        };
    }
    function expand(on) {
        panel.classList.toggle("mv-wide", on);
        full.title = on ? "Exit fullscreen" : "Fullscreen";
        full.setAttribute("aria-label", full.title);
        full.setAttribute("aria-pressed", String(on));
    }
    full.onclick = async () => {
        const on = !panel.classList.contains("mv-wide");
        expand(on);
        try {
            if (on) await shell.requestFullscreen?.();
            else if (document.fullscreenElement === shell) await document.exitFullscreen();
        } catch { /* Keep the edge-to-edge viewer on devices without native fullscreen. */ }
    };
    document.addEventListener("fullscreenchange", () => {
        if (panel.open) expand(document.fullscreenElement === shell);
    }, {signal:lifetime});
    panel.onkeydown = event => {
        if (shell.classList.contains("mm-previewing")) return;
        if (event.ctrlKey || event.metaKey || event.altKey || event.target.matches("input,select")) return;
        const shortcuts = {
            ArrowLeft:() => go(page - 1), ArrowRight:() => go(page + 1),
            Home:() => go(1), End:() => go(pages()), "0":() => magnify(1),
            "+":() => magnify(zoom + .25), "=":() => magnify(zoom + .25), "-":() => magnify(zoom - .25),
        };
        if (Object.hasOwn(shortcuts, event.key)) {
            event.preventDefault();
            shortcuts[event.key]();
        }
    };
    function close() {
        session?.abort();
        differences.close();
        if (document.fullscreenElement === shell) document.exitFullscreen().catch(() => {});
        expand(false);
        resize.disconnect();
        thumbs?.disconnect();
        thumbs = null;
        strip.replaceChildren();
        cache.clear();
        warming.clear();
        refreshing.clear();
        for (const pane of panes) {
            clear(pane);
            pane.pending = pane.row = null;
        }
        versions = null;
    }
    panel.onclose = () => { if (!panel.open) close(); };
    lifetime.addEventListener("abort", close, {once:true});
    return (row, choices, pair = null, selecting = false) => {
        session = new AbortController();
        main.row = row;
        versions = choices;
        other.row = pair;
        other.element.hidden = !pair;
        zoom = 1;
        options();
        panel.showModal();
        for (const pane of panes) resize.observe(pane.sheet);
        buildStrip();
        go(typeof safeStorageGet === "function" && Number(safeStorageGet(sessionStorage, positionKey(row))) || 1);
        if (pair) differences.load().then(() => {
            if (selecting && panel.open && main.row === row && other.row === pair) find("[data-merge-mode]").click();
        });
    };
};
