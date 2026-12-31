// Keep search, counts and pagination on the complete, account-scoped summary index.
// As on Recipes, schedule visible cards first and drain the background queue without scrolling.
function cookbookCollection(container, key, build, changePage, pageKey) {
    "use strict";
    pageKey ||= key;
    const scroller = container.closest("[data-app-content]");
    const sizes = ["all", "50", "100", "250", "500"];
    let limit = safeStorageGet(localStorage, key + ":display");
    if (!sizes.includes(limit)) limit = "all";
    let page = Math.max(0, parseInt(safeStorageGet(sessionStorage, pageKey + ":page"), 10) || 0);
    let stop = () => {};
    const controls = document.createElement("div");
    controls.className = "cb-pager";
    controls.innerHTML = '<button type="button">Previous</button><span role="status"></span><button type="button">Next</button>';
    const [prev, status, next] = controls.children;
    container.after(controls);
    const remember = () => safeStorageSet(sessionStorage, pageKey + ":page", String(page));
    function move(number) {
        page = number;
        remember();
        changePage();
        if (!controls.contains(document.activeElement)) return;
        container.querySelector("a")?.focus({preventScroll:true});
    }
    prev.onclick = () => move(page - 1);
    next.onclick = () => move(page + 1);

    function display(host, close) {
        const label = document.createElement("label");
        label.className = "cb-display";
        label.textContent = "Display";
        const select = document.createElement("select");
        for (const value of sizes) select.add(new Option(value === "all" ? "All — Continuous scroll" : value + " per page", value));
        select.value = limit;
        select.onchange = () => {
            limit = select.value;
            safeStorageSet(localStorage, key + ":display", limit);
            close();
            move(0);
        };
        label.append(select);
        host.append(label);
    }

    // Server-rendered recipe cards share the display controls but stay mounted
    // so that edits, anchors and recipe ordering keep their original identity.
    function range(all, reset = false, loading = false) {
        const size = Number(limit) || Math.max(all.length, 1);
        const current = reset ? 0 : Math.min(page, Math.max(0, Math.ceil(all.length / size) - 1));
        if (!loading || reset) {
            page = current;
            remember();
        }
        const start = current * size;
        const rows = all.slice(start, start + size);
        prev.disabled = !current;
        next.disabled = start + size >= all.length;
        prev.hidden = next.hidden = all.length <= size;
        const summary = prev.hidden ? "" : (start + 1) + "–" + (start + rows.length) + " of " + all.length;
        controls.hidden = !summary;
        status.textContent = summary;
        return {rows,summary};
    }

    function render(all, reset = false, partial = false, afterMount, groupPage, skipRow) {
        if (partial && page && !reset) return;
        stop();
        const {rows,summary} = range(all,reset);
        controls.hidden = !summary && rows.length <= 16;
        status.textContent = summary || (controls.hidden ? "" : "Loading " + rows.length + " items…");
        container.setAttribute("aria-busy","true");
        const pending = new Set();
        const covers = new Set();
        const near = new Set();
        const byNode = new Map();
        const large = rows.length > 500;
        const nodes = [];
        let active = true, frame = 0;
        // Many menus can share a cookbook cover. Limit distinct transfers, not
        // the number of cards reusing a URL the browser already has in flight.
        const inFlight = new Map();
        const schedule = () => { if (active && !frame) frame = requestAnimationFrame(progress); };
        const observer = new IntersectionObserver(entries => {
            for (const entry of entries) {
                const i = byNode.get(entry.target);
                if (i == null) continue;
                if (entry.isIntersecting) near.add(i);
                else near.delete(i);
            }
            schedule();
        }, {root:scroller, rootMargin:"350px"});
        stop = () => {
            active = false;
            cancelAnimationFrame(frame);
            observer.disconnect();
        };

        function create(i) {
            const node = rows[i].node ||= build(rows[i]);
            if (node.querySelector("img[data-cb-src]")) covers.add(i);
            pending.delete(i);
            return node;
        }
        function mount(i) {
            const old = nodes[i];
            const node = nodes[i] = create(i);
            byNode.delete(old);
            observer.unobserve(old);
            old.replaceWith(node);
            byNode.set(node, i);
            observer.observe(node);
        }
        function image(i, priority) {
            covers.delete(i);
            const img = nodes[i].querySelector("img[data-cb-src]");
            if (!img) return;
            const source = img.dataset.cbSrc;
            inFlight.set(source, (inFlight.get(source) || 0) + 1);
            img.fetchPriority = priority;
            img.onload = img.onerror = event => {
                img.onload = img.onerror = null;
                if (event.type === "error") img.remove();
                const remaining = inFlight.get(source) - 1;
                if (remaining) inFlight.set(source, remaining);
                else inFlight.delete(source);
                schedule();
            };
            if (img.dataset.cbSet) img.srcset = img.dataset.cbSet;
            img.src = img.dataset.cbSrc;
            delete img.dataset.cbSrc;
            delete img.dataset.cbSet;
        }

        function progress() {
            frame = 0;
            if (!active || !container.isConnected) return;
            const deadline = performance.now() + 5;
            for (const i of near) {
                if (pending.has(i)) mount(i);
                if (performance.now() >= deadline) break;
            }
            while (pending.size && performance.now() < deadline) mount(pending.values().next().value);
            if (!pending.size && afterMount) {
                afterMount();
                afterMount = null;
            }
            const cap = navigator.connection?.saveData ? 1 : innerWidth < 700 ? 2 : 4;
            for (const i of near) {
                if (inFlight.size >= cap + 2) break;
                if (covers.has(i)) image(i, "high");
            }
            let budget = 32;
            while (inFlight.size < cap && covers.size && budget-- > 0) image(covers.values().next().value, "low");
            if (pending.size || (covers.size && inFlight.size < cap)) schedule();
            else if (!covers.size && !inFlight.size) {
                observer.disconnect();
                container.setAttribute("aria-busy", "false");
                controls.hidden = !summary;
                status.textContent = summary;
            }
        }

        // Preserve the first batch in place as the remainder arrives.
        const append = !groupPage && container.children.length <= rows.length &&
            Array.from(container.children).every((node, i) => node === rows[i].node);
        const existing = append ? container.children.length : 0;
        const fragment = document.createDocumentFragment();
        for (let i = 0; i < rows.length; i++) {
            // Keep collapsed groups in page counts without building hidden cards.
            if (groupPage && skipRow?.(rows[i])) {
                nodes.push(null);
                continue;
            }
            let node;
            if (i < 16 || rows[i].node) {
                node = create(i);
            } else {
                node = document.createElement("div");
                node.className = "cb-slot";
                node.setAttribute("aria-hidden", "true");
                pending.add(i);
            }
            nodes.push(node);
            byNode.set(node, i);
            if (i >= existing) fragment.append(node);
        }
        container.classList.toggle("cb-large", large);
        if (groupPage) container.replaceChildren(groupPage(rows, nodes));
        else if (append) container.append(fragment);
        else container.replaceChildren(fragment);
        for (const node of nodes) if (node) observer.observe(node);
        for (let i = 0; i < Math.min(4, rows.length); i++) near.add(i);
        if (rows.length <= 16) progress();
        else schedule();
        return rows;
    }
    function reveal(index) {
        if (limit !== "all" && index >= 0 && page !== Math.floor(index / Number(limit))) {
            move(Math.floor(index / Number(limit)));
        }
    }
    return {render, display, range, reveal, cancel:() => stop(), destroy:() => { stop(); controls.remove(); }};
}

function cookbookImage(row, sizes) {
    if (!row.image) return null;
    const img = new Image();
    img.alt = "";
    img.decoding = "async";
    img.sizes = sizes;
    img.dataset.cbSrc = row.image;
    if (row.srcset) img.dataset.cbSet = row.srcset;
    return img;
}
