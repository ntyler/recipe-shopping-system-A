// Coordinates are fractions of each printed page. Merging always stages edits separately.
window.createMenuComparison = function createMenuComparison(panel, panes, covers, go, refresh) {
    "use strict";
    const find = selector => panel.querySelector(selector);
    const settings = find(".mv-diff-settings"), toolbar = find(".mv-diff");
    const highlight = find("[data-highlight]"), mode = find("[data-mode]");
    const counts = find(".mv-counts"), status = find(".mv-diff-status");
    const retry = find("[data-retry]"), position = find("[data-position]");
    const previous = find("[data-previous-change]"), next = find("[data-next-change]");
    const sidebar = find(".mv-changes"), toggle = find("[data-show-list]"), list = find(".mv-change-list");
    const types = {
        increase:["↑","Price increase","red"], decrease:["↓","Price decrease","green"],
        added:["+","Added","green"], removed:["−","Removed","red"],
        description:["✎","Description","yellow"], renamed:["Aa","Renamed","blue"],
        category:["↔","Category","purple"], price:["$","Price edit","yellow"],
        code:["#","Item code","blue"], spicy:["!","Spicy label","yellow"],
        estimate:["≈","Estimated price","yellow"], details:["i","Menu details","blue"],
        review:["?","Needs review","yellow"], design:["◇","Design","purple"],
    };
    let request, result, changes = [], selected = -1, filter = "";
    const active = () => changes[selected];
    const side = pane => pane === panes[0] ? "left" : "right";
    const description = change => {
        const values = (change.before || "—") + " → " + (change.after || "—");
        return values + (change.percent ? " (" + change.percent + ")" : "");
    };
    const label = change => types[change.kind][1] + " · " + change.name + " · " + description(change);
    const element = (tag, text) => {
        const el = document.createElement(tag);
        el.textContent = text;
        return el;
    };

    function showList(show) {
        sidebar.hidden = !show;
        toggle.setAttribute("aria-expanded", String(show));
        if (show) reveal();
    }
    const merge = createMenuMerge(panel, panes, covers, {
        result:() => result, changes:() => changes, label, showList,
        render:() => { filter = ""; render(); },
    });
    toggle.onclick = () => showList(sidebar.hidden);
    sidebar.querySelector("button").onclick = () => { showList(false); toggle.focus(); };

    function reveal() {
        list.querySelector("[aria-current]")?.removeAttribute("aria-current");
        const item = list.children[selected];
        const row = item?.matches("button") ? item : item?.querySelector("button");
        if (!row) return;
        row.setAttribute("aria-current","true");
        if (sidebar.hidden) return;
        const box = row.getBoundingClientRect(), bounds = list.getBoundingClientRect();
        if (box.top < bounds.top || box.bottom > bounds.bottom) list.scrollTop += box.top - bounds.top;
    }
    function message(text, failed = false) {
        status.hidden = !text;
        status.querySelector("span").textContent = text;
        status.querySelector("span").title = text;
        retry.hidden = !failed;
    }
    function selection() {
        previous.disabled = next.disabled = changes.length === 0;
        position.textContent = changes.length ? (selected < 0 ? "–" : selected + 1) + " / " + changes.length : "";
        reveal();
        if (active()) {
            message(label(active()) + (active().left || active().right ? "" : " · Page unknown"));
        } else if (result) {
            const missing = mode.value === "design" && !result.designAvailable;
            const empty = mode.value === "content" ? "No content changes" :
                mode.value === "design" ? "No design changes" : "No changes";
            message(missing ? "Design comparison requires two saved Studio designs." :
                (changes.length ? "" : empty + ".") + (result.pdfFallback ? " Comparing saved dish data. PDF positions may be unavailable." : ""));
        }
    }
    function pageBadges() {
        const totals = new Map();
        if (highlight.checked) for (const {left, right} of changes) {
            for (const n of new Set([left?.page,right?.page])) {
                if (n) totals.set(n, (totals.get(n) || 0) + 1);
            }
        }
        for (const button of panel.querySelectorAll(".mv-strip [data-page]")) {
            const count = totals.get(+button.dataset.page);
            if (count) {
                button.dataset.changes = count;
                button.title = count + (count === 1 ? " change" : " changes");
                button.setAttribute("aria-description", button.title);
            } else {
                delete button.dataset.changes;
                button.removeAttribute("aria-description");
                button.removeAttribute("title");
            }
        }
    }
    function draw(pane) {
        const layer = pane.sheet.querySelector(".mv-marks");
        layer.replaceChildren();
        if (!highlight.checked || toolbar.hidden) return;
        const groups = new Map();
        changes.forEach((change,i) => {
            const anchor = change[side(pane)];
            if (!anchor || anchor.page !== pane.number) return;
            const key = anchor.box.join(",");
            if (!groups.has(key)) groups.set(key, []);
            groups.get(key).push(i);
        });
        for (const entries of groups.values()) {
            const focused = entries.includes(selected);
            const i = focused ? selected : entries[0], change = changes[i];
            const [x,y,w,h] = change[side(pane)].box;
            const [symbol, ,color] = types[change.kind];
            const mark = element("div","");
            mark.className = "mv-mark";
            mark.dataset.tone = color;
            mark.dataset.kind = change.kind;
            mark.classList.toggle("is-active", focused);
            Object.assign(mark.style, {left:x*100+"%", top:y*100+"%", width:w*100+"%", height:h*100+"%"});
            const badge = element("button", entries.length > 1 ? entries.length : symbol);
            badge.title = entries.map(k => label(changes[k])).join("\n");
            badge.setAttribute("aria-label",badge.title);
            const activate = () => {
                const index = entries[(entries.indexOf(selected)+1) % entries.length];
                select(index);
                if (merge.enabled()) merge.toggle(changes[index]);
            };
            badge.onclick = activate;
            if (merge.enabled()) {
                mark.classList.toggle("mm-selected", entries.some(k => merge.checked(changes[k])));
                badge.setAttribute("aria-pressed", String(merge.checked(change)));
                if (change.kind !== "design" && change.kind !== "details") {
                    mark.classList.add("mm-clickable");
                    mark.onclick = e => { if (e.target === mark) activate(); };
                }
            }
            if (x < .065) mark.classList.add("inset-label");
            mark.append(badge);
            layer.append(mark);
        }
    }
    function redraw() {
        pageBadges();
        panes.forEach(draw);
    }
    highlight.onchange = redraw;
    function select(index) {
        if (!changes.length) return;
        selected = (index + changes.length) % changes.length;
        const {left, right} = active();
        selection();
        if (left || right) go(left?.page || right.page, right?.page || left.page, true);
        else redraw();
    }
    previous.onclick = () => select(selected < 0 ? -1 : selected - 1);
    next.onclick = () => select(selected + 1);

    function render() {
        const visible = result.changes.map(merge.orient).filter(c => mode.value === "all" ||
            (mode.value === "design") === (c.kind === "design"));
        changes = visible.filter(c => !filter || c.kind === filter);
        selected = -1;
        counts.replaceChildren();
        const count = (kind, n) => {
            if (!n && kind) return;
            const [icon, title, color] = types[kind] || ["","All","neutral"];
            const plural = {increase:"Price increases",decrease:"Price decreases",description:"Descriptions",
                category:"Categories",price:"Price edits",code:"Item codes",spicy:"Spicy labels",estimate:"Estimated prices"};
            const button = element("button", kind ? [icon, n, n === 1 ? title : plural[kind] || title].join(" ") :
                "All (" + n + ")");
            button.dataset.kind = kind;
            button.dataset.tone = color;
            button.setAttribute("aria-pressed", String(filter === kind));
            button.onclick = () => {
                filter = filter === kind ? "" : kind;
                render();
                counts.querySelector("[aria-pressed=true]").focus({preventScroll:true});
                if (filter) select(0);
            };
            counts.append(button);
        };
        count("", visible.length);
        for (const kind of Object.keys(types)) count(kind,visible.filter(c => c.kind === kind).length);
        sidebar.querySelector("strong").textContent = changes.length + (changes.length === 1 ? " change" : " changes");
        list.replaceChildren(...changes.map((change,i) => {
            const [symbol,title,color] = types[change.kind];
            const button = element("button","");
            button.dataset.tone = color;
            button.dataset.kind = change.kind;
            const locations = [...new Set([change.left?.page, change.right?.page].filter(Boolean))];
            const location = locations.length ? "p. " + locations.join(" → ") : "Page unknown";
            button.append(element("small",symbol+" "+title+" · "+location),
                element("strong",change.name),element("span",description(change)));
            button.onclick = () => select(i);
            return merge.wrap(button, change);
        }));
        list.scrollTop = 0;
        toggle.disabled = !changes.length || merge.enabled();
        if (!changes.length && !merge.enabled()) showList(false);
        merge.sync(redraw);
        selection();
        redraw();
    }
    mode.onchange = () => { filter = ""; if (result) render(); };

    function reset() {
        merge.reset();
        request?.abort();
        result = null;
        changes = [];
        selected = -1;
        filter = "";
        counts.replaceChildren();
        list.replaceChildren();
        toggle.disabled = true;
        selection();
        redraw();
    }
    async function load() {
        if (!panes.every(p => covers.has(p.row))) return;
        reset();
        const controller = request = new AbortController();
        const {signal} = controller;
        settings.hidden = toolbar.hidden = false;
        message("Comparing versions…");
        const [left,right] = panes.map(p => p.row);
        const a = covers.get(left), b = covers.get(right);
        const url = new URL(left.compare, location.origin);
        url.searchParams.set("other", right.id.slice("menu:".length));
        url.searchParams.set("v", a.version);
        url.searchParams.set("other_v", b.version);
        if (a.document) url.searchParams.set("document",a.document);
        if (b.document) url.searchParams.set("other_document",b.document);
        try {
            const response = await fetch(url, {signal, cache:"no-store", headers:{Accept:"application/json"}});
            if (response.status === 409 && !signal.aborted) {
                await Promise.allSettled([refresh(left, a, signal),refresh(right,b,signal)]);
            }
            if (!response.ok || response.redirected) throw new Error();
            const data = await response.json();
            if (signal.aborted) return;
            result = data;
            merge.ready();
            render();
        } catch {
            if (!signal.aborted) {
                showList(false);
                message("Couldn’t compare these versions.", true);
            }
        }
    }
    retry.onclick = load;
    function close() {
        settings.hidden = toolbar.hidden = true;
        mode.value = "content";
        highlight.checked = true;
        showList(false);
        reset();
    }
    return {load, close, draw, reset,
        target:pane => active()?.[side(pane)]?.box,
        unselect() { selected = -1; selection(); }
    };
};
