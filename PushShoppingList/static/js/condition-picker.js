// A public catalog is fetched once per dashboard. All matching happens in memory.
const ConditionLibrary = (() => {
    let serial = 0;
    const key = text => text.normalize("NFKD").toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
    const words = row => [row.name, ...row.abbreviations, ...row.aliases];
    function search(rows, text) {
        const q = key(text);
        const score = value => {
            const normalized = key(value);
            return !q || normalized === q ? 0 : normalized.startsWith(q) ? 1 : normalized.includes(q) ? 2 : 3;
        };
        return rows.map(row => ({row, rank:Math.min(...words(row).map(score))}))
            .filter(item => item.rank < 3)
            .sort((a,b) => a.rank - b.rank || a.row.name.localeCompare(b.row.name))
            .map(item => item.row);
    }

    function catalog(signal) {
        let rows = [], pending;
        const known = new Map(), ids = new Map();
        const events = new EventTarget();
        if (signal && typeof BroadcastChannel!=="undefined") {
            const channel = new BroadcastChannel("pantry-condition-library");
            signal.addEventListener("abort",()=>channel.close(),{once:true});
            channel.onmessage = async () => {
                await pending;
                pending = null;
                if (await load()) events.dispatchEvent(new Event("refresh"));
            };
        }
        function load() {
            if (!pending) pending = fetch("/api/master-data/health-conditions", {cache:"no-store"})
                .then(response => {
                    if (!response.ok) throw new Error("Unavailable");
                    return response.json();
                })
                .then(data => {
                    rows = data.records;
                    ids.clear();
                    known.clear();
                    for (const row of rows) {
                        ids.set(row.id, row);
                        for (const text of words(row)) known.set(key(text), row);
                    }
                    return true;
                }).catch(() => { pending = null; return false; });
            return pending;
        }
        const exact = name => known.get(key(name));
        function duplicate(conditions, name, master, except) {
            const id = master || exact(name)?.id;
            return conditions.find(c => c.id !== except && (
                (name && (key(c.name) || c.name) === (key(name) || name)) ||
                (id && (c.master_id || exact(c.name)?.id) === id)
            ));
        }
        return {load, events, exact, duplicate, get:id => ids.get(id), search:q => search(rows,q)};
    }

    function highlight(text, query) {
        const q = key(query), start = key(text).indexOf(q);
        if (!q || start < 0) return escapeHtml(text);
        let pos = 0;
        return Array.from(text).map(ch => {
            const hit = pos >= start && pos < start + q.length;
            pos += key(ch).length;
            return hit ? `<mark>${escapeHtml(ch)}</mark>` : escapeHtml(ch);
        }).join("").replaceAll("</mark><mark>", "");
    }

    function field({value="", master="", guide=false, admin=false}={}) {
        const id = "conditionList" + ++serial;
        return `<div class="hc-combo">
            <div class="hc-caption">
                <label for="${id}Input">${guide?"Condition or private nickname":"Name or private nickname"}</label>
                ${admin?'<button type="button" data-open-master disabled>Open Master ↗</button>':""}
            </div>
            <div class="hc-input">
                <input id="${id}Input" type="text" ${guide?"data-health-name":"data-hc-name required"}
                    value="${escapeAttribute(value)}" data-master="${escapeAttribute(master)}" maxlength="80"
                    placeholder="Search conditions or enter a nickname" autocomplete="off" spellcheck="false"
                    role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="${id}">
                <button type="button" data-picker-clear aria-label="Clear condition name" hidden>×</button>
                <button type="button" data-picker-toggle aria-label="Show health conditions" aria-controls="${id}" aria-expanded="false">
                    <svg aria-hidden="true" width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M3 6l5 5 5-5"/></svg>
                </button>
            </div>
            <div class="hc-results" id="${id}" role="listbox" aria-label="Health conditions" popover="manual" hidden></div>
            <span class="hc-announcement" role="status"></span>
            <div class="hc-selection" hidden></div>
        </div>`;
    }

    function openMaster(id) {
        const form = document.createElement("form");
        form.method = "post";
        form.action = "/admin/master-data/health-conditions";
        form.target = "_blank";
        form.rel = "noopener";
        const field = document.createElement("input");
        field.type = "hidden";
        field.name = "record";
        field.value = id;
        form.append(field);
        document.body.append(form);
        form.submit();
        form.remove();
    }

    function attach(box, library, {existing, onChange}) {
        const input = box.querySelector("input");
        const menu = box.querySelector(".hc-results");
        const feedback = box.querySelector(".hc-announcement");
        const clear = box.querySelector("[data-picker-clear]");
        const toggle = box.querySelector("[data-picker-toggle]");
        const master = box.querySelector("[data-open-master]");
        const selection = box.querySelector(".hc-selection");
        const modal = box.closest("dialog");
        menu.recipeEditAnchorButton = input;
        let controller, ready = false, dispatching = false;
        function expanded(open) {
            for (const control of [input,toggle]) control.setAttribute("aria-expanded", String(open));
        }
        function close() {
            controller?.abort();
            if (menu.matches(":popover-open")) menu.hidePopover();
            menu.hidden = true;
            expanded(false);
            feedback.textContent = "";
            clearRecipeEditListboxActiveOption(menu);
        }
        function position() {
            const rect = input.getBoundingClientRect(), bounds = modal.getBoundingClientRect();
            const viewport = window.visualViewport;
            const top = Math.max(bounds.top, viewport?.offsetTop || 0) + 6;
            const bottom = Math.min(bounds.bottom, (viewport?.offsetTop || 0) + (viewport?.height || innerHeight)) - 6;
            const up = rect.top - top - 4, down = bottom - rect.bottom - 4;
            if (rect.bottom < top || rect.top > bottom) return close();
            const above = down < 200 && up > down;
            Object.assign(menu.style, {width:rect.width+"px", left:rect.left+"px",
                maxHeight:Math.max(0, Math.min(306, above ? up : down))+"px",
                top:above?"auto":rect.bottom+4+"px", bottom:above?innerHeight-rect.top+4+"px":"auto"});
        }
        function draw() {
            clearRecipeEditListboxActiveOption(menu);
            const q = input.dataset.master ? "" : input.value.trim();
            const matches = library.search(q);
            const status = !ready ? "Loading conditions…" : !matches.length ?
                "No matches. You can keep your own name." : matches.length+" results";
            feedback.textContent = status;
            menu.innerHTML = matches.map((row, i) => {
                const alternate = [...row.abbreviations, ...row.aliases].sort((a,b) =>
                    Number(key(b).includes(key(q))) - Number(key(a).includes(key(q))));
                const note = [row.kind, ...alternate.slice(0,1)].map(t=>highlight(t,q)).join(" · ");
                return `<div role="option" id="${menu.id}-${i}" data-record="${row.id}" aria-selected="${row.id===input.dataset.master}">
                    <div><strong>${highlight(row.name,q)}</strong>${existing(row)?'<span>Already added</span>':""}</div>
                    <small>${note}</small></div>`;
            }).join("") || `<div class="hc-empty" role="presentation">${status}</div>`;
            menu.scrollTop = 0;
            position();
        }
        function show() {
            if (!menu.hidden) return draw();
            controller = new AbortController();
            const {signal} = controller;
            menu.hidden = false;
            menu.showPopover();
            expanded(true);
            draw();
            library.events.addEventListener("refresh",draw,{signal});
            document.addEventListener("pointerdown", e=>{if (!box.contains(e.target)) close();}, {signal,capture:true});
            modal.addEventListener("close", close, {signal});
            // The browser can scroll the focused field into view after input.
            // Follow the anchor until it leaves the visible portion of the dialog.
            modal.addEventListener("scroll", e=>{if (e.target!==menu) position();}, {capture:true,signal});
            window.addEventListener("resize", position, {signal});
            window.visualViewport?.addEventListener("resize", position, {signal});
        }
        function sync(initial=false) {
            const row = library.get(input.dataset.master);
            clear.hidden = !input.value;
            if (master) master.disabled = !row;
            selection.hidden = !input.dataset.master;
            selection.innerHTML = row ? `<details><summary>${escapeHtml(row.category)} · Library details</summary>
                ${words(row).length>1?`<p>Also known as ${escapeHtml(words(row).slice(1).join(", "))}</p>`:""}
                <p>${escapeHtml(row.description)}</p>
                ${row.references.map(url=>`<a href="${escapeAttribute(url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(new URL(url).hostname)} ↗</a>`).join(" · ")}
                </details>` : "Library entry unavailable. Your saved details are preserved.";
            onChange?.(row,initial);
        }
        function choose(row) {
            close();
            input.value = row?.name || "";
            input.dataset.master = row?.id || "";
            sync();
            dispatching = true;
            input.dispatchEvent(new Event("input",{bubbles:true}));
            dispatching = false;
            input.focus({preventScroll:true});
            feedback.textContent = row ? row.name+" selected" : "Condition cleared";
        }
        menu.onpointerdown = e=>{if (e.target.closest("[role=option]")) e.preventDefault();};
        menu.onclick = e=>{
            const option = e.target.closest("[role=option]");
            if (option) choose(library.get(option.dataset.record));
        };
        input.addEventListener("input", () => {
            if (dispatching) return;
            input.dataset.master = "";
            sync();
            show();
        });
        input.onclick = show;
        input.onblur = close;
        toggle.onpointerdown = e=>e.preventDefault();
        toggle.onclick = () => {
            input.focus({preventScroll:true});
            if (menu.hidden) show(); else close();
        };
        clear.onclick = () => choose(null);
        if (master) master.onclick = () => openMaster(input.dataset.master);
        input.addEventListener("keydown", e=>{
            if (e.isComposing) return;
            if (e.key==="Tab") return close();
            if (["ArrowDown","ArrowUp"].includes(e.key)) {
                if (menu.hidden) show();
                const i = Number(menu.dataset.activeIndex);
                const next = e.key==="ArrowDown" ? i+1 : i<0 ? recipeEditListboxOptions(menu).length-1 : i-1;
                setRecipeEditListboxActiveOption(menu,next);
                menu.querySelector(".is-active")?.scrollIntoView({block:"nearest"});
            } else if (!menu.hidden && e.key==="Escape") close();
            else if (!menu.hidden && e.key==="Enter") {
                const option = menu.querySelector(".is-active");
                if (option) choose(library.get(option.dataset.record));
                else close();
            } else return;
            e.preventDefault();
            e.stopPropagation();
        });
        clear.hidden = !input.value;
        library.load().then(ok=>{
            if (!box.isConnected) return;
            ready = true;
            sync(true);
            if (!menu.hidden) draw();
            if (!ok) {
                selection.hidden = false;
                selection.textContent = "Library unavailable. You can still enter a custom name.";
            }
        });
    }
    return {catalog, field, attach, search, key};
})();
