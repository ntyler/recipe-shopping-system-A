window.masterEditor.mount(() => {
    "use strict";
    const tools = document.querySelector("[data-ingredient-selection]");
    const account = document.querySelector("[data-edit-history]")?.dataset;
    if (!tools || !account?.viewer || account.viewer !== tools.dataset.owner || !window.RecipeSelection) return;
    const {signal} = window.masterEditor;
    const {esc} = window.ShoppingTotals;
    const pane = tools.closest(".ingredient-master-registry");
    const scroller = pane.closest("[data-app-content]");
    const rowSelector = "[data-ingredient-master-row]";
    const rowId = row => Number(row.dataset.masterRecordId);
    const amount = (count, label) => `${count} ${label}${count === 1 ? "" : "s"}`;
    const rows = () => [...pane.querySelectorAll(rowSelector)];
    const select = tools.querySelector("[data-ig=select]");
    const chosen = new Set();
    const nav = document.querySelector(".app-mobile-bottom-nav");
    const action = (cmd, text) => `<button type="button" data-ig="${cmd}">${text}</button>`;
    const bar = document.createElement("div");
    bar.className = "ig-bar";
    bar.hidden = true;
    bar.setAttribute("role", "region");
    bar.setAttribute("aria-label", "Ingredient actions");
    bar.innerHTML = `<div class="ig-top"><strong role="status"></strong>
        <button type="button" data-ig="more" aria-controls="ig-more" aria-expanded="false">••• More</button>
        ${action("cancel","Cancel")}</div>
        <div class="ig-primary">${action("manual","Change section")}${action("automatic","Auto-classify")}</div>
        <div id="ig-more" hidden>
          ${action("usage","View recipe usage")}${action("duplicates","Review duplicates")}
          ${action("visible","Select visible")}${action("filtered","Select filtered")}
          ${action("all","Select all ingredients")}${action("smart","Smart selection")}${action("clear","Clear selection")}
        </div>`;
    document.body.append(bar);
    const more = bar.querySelector("#ig-more");
    const button = cmd => bar.querySelector(`[data-ig="${cmd}"]`);
    const status = tools.querySelector("[role=status]");
    let active = false, anchor, dialog, busy = false;
    const fit = () => {
        const offset = nav?.getClientRects().length ? Math.max(0, innerHeight-nav.getBoundingClientRect().top) : 0;
        bar.style.setProperty("--ig-nav", offset+"px");
    };
    function menu(open) {
        more.hidden = !open;
        button("more").setAttribute("aria-expanded", String(open));
        if (open) more.querySelector("button:enabled")?.focus({preventScroll:true});
    }
    function refresh() {
        pane.classList.toggle("ig-selecting", active);
        select.setAttribute("aria-pressed", String(active));
        bar.hidden = !active;
        if (active) fit();
        let hidden = chosen.size;
        for (const row of pane.querySelectorAll(`${rowSelector},[data-master-slot]`)) {
            if (row.hasAttribute("data-master-slot")) {
                if (active) for (const id of (row.dataset.masterPack || row.dataset.masterSlot).split(",")) {
                    if (chosen.has(Number(id))) hidden--;
                }
                continue;
            }
            const checked = chosen.has(rowId(row));
            if (checked) hidden--;
            row.classList.toggle("ig-selected", checked);
            const pick = row.querySelector("[data-ig-pick]");
            pick.hidden = !active;
            pick.setAttribute("aria-checked", String(checked));
            pick.setAttribute("aria-label", `Select ${row.dataset.recordName}`);
        }
        bar.querySelector("strong").textContent = `${chosen.size} selected` + (hidden > 0 ? ` · ${hidden} off page` : "");
        for (const cmd of ["automatic","manual","usage","duplicates","clear"]) button(cmd).disabled = !chosen.size;
    }
    function available() {
        return !busy && !signal.aborted && !pane.querySelector(".is-dirty,.is-confirming-delete,.is-saving,.is-deleting")
            && !document.querySelector("#ingredientAliasManager[aria-busy=true]");
    }
    function ready() {
        if (available() && window.prepareIngredientSelection()) return true;
        status.textContent = "Finish editing this ingredient first.";
        return false;
    }
    function visible() {
        const top = scroller?.getBoundingClientRect().top || 0;
        const bottom = active ? bar.getBoundingClientRect().top : innerHeight;
        return rows().filter(el => {
            const rect = el.getBoundingClientRect();
            return rect.height && rect.bottom > top && rect.top < bottom;
        });
    }
    function exit() {
        if (!more.hidden) {
            menu(false);
            button("more").focus({preventScroll:true});
            return;
        }
        const first = visible()[0];
        const focused = bar.contains(document.activeElement) || document.activeElement.matches("[data-ig-pick]");
        chosen.clear();
        anchor = null;
        active = false;
        refresh();
        if (focused) (first || select).focus({preventScroll:true});
    }
    function add(ids, replace = false) {
        if (!ready()) return;
        status.textContent = "";
        if (replace) chosen.clear();
        for (const id of ids) chosen.add(id);
        active = true;
        // Keep the clearance below maintenance when cancelling at the bottom.
        // Removing it immediately would clamp the scroll position.
        pane.classList.add("ig-clearance");
        menu(false);
        refresh();
    }
    function toggle(row, range = false) {
        if (!available()) return;
        const id = rowId(row);
        const order = range ? [...pane.querySelectorAll(`${rowSelector},[data-master-slot]`)].flatMap(el =>
            el.dataset.masterSlot ? (el.dataset.masterPack || el.dataset.masterSlot).split(",").map(Number) : [rowId(el)]) : [];
        const from = order.indexOf(anchor), to = order.indexOf(id);
        if (from >= 0 && to >= 0) add(order.slice(Math.min(from,to), Math.max(from,to)+1));
        else if (chosen.delete(id)) refresh();
        else add([id]);
        anchor = id;
    }
    let imagePress = false;
    window.addEventListener("pointerdown", e => {
        imagePress = !!e.target.closest("img,[data-master-image-empty]");
        if (!bar.contains(e.target)) menu(false);
    }, {capture:true, signal});
    window.RecipeSelection.bind(pane, {
        cards:rowSelector, links:"[data-ig-pick],[data-ingredient-mobile-toggle]",
        enabled:row => !imagePress && available() && row.dataset.userId === account.viewer,
        active:() => active, start:toggle, toggle, range:row => toggle(row,true), cancel:exit, signal, scroller
    });
    window.addEventListener("resize", fit, {signal});
    document.addEventListener("keydown", e => {
        if (!active || window.RecipeSelection.overlayOpen() || e.defaultPrevented || e.isComposing ||
            e.target.closest("input,textarea,select,[contenteditable]")) return;
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "a") {
            e.preventDefault();
            if (!e.repeat) open("filtered", select);
        }
    }, {signal});

    // Carry a selection only across the registry's own full-page filter and page requests.
    const cache = "ingredient-selection:" + account.viewer;
    function remember(url) {
        if (!active) return;
        const target = new URL(url,location.href);
        try { sessionStorage.setItem(cache, JSON.stringify({time:Date.now(), ids:[...chosen],
            url:target.pathname+target.search})); } catch {}
    }
    pane.querySelector(".master-data-filter-form").addEventListener("master-filter-submit", e => {
        if ((e.target.elements.scope?.value || "mine") === "mine") remember(e.detail);
    });
    pane.addEventListener("click", e => {
        const page = e.target.closest("[data-master-pagination] a");
        if (page && !e.ctrlKey && !e.metaKey && !e.shiftKey) remember(page.href);
    });
    try {
        const prior = JSON.parse(sessionStorage.getItem(cache));
        sessionStorage.removeItem(cache);
        if (prior?.url === location.pathname+location.search && Date.now()-prior.time < 30000 &&
            Array.isArray(prior.ids)) add(prior.ids.filter(Number.isSafeInteger));
    } catch {}
    const observer = new MutationObserver(records => {
        if (active && records.some(record => [...record.addedNodes,...record.removedNodes].some(el =>
            el.nodeType === 1 && (el.matches(`${rowSelector},[data-master-slot]`) || el.querySelector(rowSelector))))) refresh();
    });
    observer.observe(pane, {childList:true, subtree:true});
    window.masterEditor.onLeave(() => {
        observer.disconnect();
        dialog?.remove();
        bar.remove();
    });

    async function request(operation, values = {}) {
        const response = await fetch("/api/master-data/ingredients/classifications", {
            method:"POST", signal, headers:{"Content-Type":"application/json","X-Viewer-User-Id":account.viewer,
                "X-CSRF-Token":account.token}, body:JSON.stringify({action:"selection",scope:"mine",
                    owner:account.viewer, operation, ...values})
        });
        const data = await response.json();
        if (!response.ok || !data.ok) throw new Error(data.error || "Unable to load your ingredients.");
        data.undoable = response.headers.get("X-Edit-History") !== "unavailable";
        return data;
    }
    function choices() {
        return request("choices", {search:tools.dataset.search, section:tools.dataset.section,
            record:new URLSearchParams(location.search).get("edit_ingredient_id")});
    }
    function handle(e) {
        const trigger = e.target.closest("[data-ig]");
        if (!trigger || busy) return;
        const cmd = trigger.dataset.ig;
        if (cmd === "more") return menu(more.hidden);
        menu(false);
        if (cmd === "cancel" || (cmd === "select" && active)) return exit();
        if (cmd === "clear") return add([],true);
        if (cmd === "select") return add([]);
        if (cmd === "visible") return add(visible().map(rowId));
        open(cmd, trigger);
    }
    bar.addEventListener("click", handle);
    tools.addEventListener("click", handle);

    async function open(cmd, trigger) {
        if (dialog?.open || !ready()) return;
        const titles = {usage:"Recipe usage", duplicates:"Review duplicates", manual:"Change store section",
            automatic:"Auto-classify ingredients", smart:"Smart selection", filtered:"Select filtered", all:"Select all ingredients"};
        const ids = [...chosen];
        const modal = dialog = document.createElement("dialog");
        modal.className = "ig-dialog";
        modal.setAttribute("aria-labelledby","ig-title");
        modal.innerHTML = `<header><h2 id="ig-title">${titles[cmd]}</h2>
            <button type="button" data-close aria-label="Close">×</button></header>
            <div class="ig-body">Loading ingredients…</div><div role="alert"></div>
            <footer><button type="button" data-close>Cancel</button><button type="button" data-apply hidden></button></footer>`;
        document.body.append(modal);
        const body = modal.querySelector(".ig-body");
        const apply = modal.querySelector("[data-apply]");
        const error = modal.querySelector("[role=alert]");
        const cancel = modal.querySelector("footer [data-close]");
        modal.oncancel = e => { if (busy) e.preventDefault(); };
        modal.onclose = () => {
            modal.remove();
            if (!signal.aborted && dialog === modal) {
                const back = trigger.getClientRects().length ? trigger : active ? button("more") : select;
                back.focus({preventScroll:true});
            }
        };
        modal.querySelectorAll("[data-close]").forEach(el => el.onclick = () => { if (!busy) modal.close(); });
        modal.showModal();
        function fail(e) {
            if (modal.open) error.textContent = e.message;
        }
        function submit(text, fn) {
            apply.hidden = false;
            apply.textContent = text;
            apply.onclick = fn;
        }
        function showChoices(data) {
            if (cmd !== "smart") {
                const matches = data[cmd];
                body.textContent = cmd === "all" ? `Select all ${matches.length} ingredients across your library, including filtered-out items?`
                    : `Select all ${matches.length} matching ingredients across all pages?`;
                submit(`Select ${matches.length}`, () => { add(matches); modal.close(); });
                apply.disabled = !matches.length;
                return;
            }
            const labels = {misc:"Misc or unassigned", low:"Low confidence", unconfirmed:"Unconfirmed",
                suspicious:"Possible name fragments", missing:"Missing image", aliases:"No aliases",
                unused:"Unused in recipes", used:"Used in recipes", duplicates:"Pending duplicate review"};
            const scope = new Set(data.filtered);
            body.innerHTML = `<label>Look in<select data-scope>
                    <option value="filtered">Filtered results (${scope.size})</option>
                    <option value="all">All ingredients (${data.all.length})</option></select></label>
                <label>Match<select data-match></select></label>
                <label>Selection<select data-mode><option value="add">Add to selection</option>
                    <option value="replace">Replace selection</option></select></label>
                <p role="status"></p>`;
            const match = body.querySelector("[data-match]");
            const mode = body.querySelector("[data-mode]");
            const options = [...Object.entries(labels).map(([key,label]) => [label,data.groups[key]]),
                ...data.sections.map(s => ["Section · "+s.label,data.bySection[s.key]])];
            let matches;
            function update() {
                const filtered = body.querySelector("[data-scope]").value === "filtered";
                const lists = options.map(([,items]) => filtered ? items.filter(i => scope.has(i)) : items);
                const index = Math.max(match.selectedIndex, 0);
                match.replaceChildren(...options.map(([label],i) => new Option(`${label} (${lists[i].length})`,i)));
                match.selectedIndex = index;
                matches = lists[index];
                const count = mode.value === "add" ? new Set([...chosen,...matches]).size : matches.length;
                body.querySelector("[role=status]").textContent = `${matches.length} matching · ${count} selected after applying`;
                apply.disabled = !matches.length;
            }
            submit("Apply selection", () => { add(matches,mode.value === "replace"); modal.close(); });
            body.onchange = update;
            update();
        }
        function showUsage(data) {
            cancel.textContent = "Done";
            body.innerHTML = `<p>${ids.length} selected · ${amount(data.usage.length,"distinct recipe")}</p>` +
                data.usage.map(r => `<article><a href="${esc(r.href)}" target="_blank" rel="noopener">${esc(r.name)} ↗</a>
                    <p>${r.items.map(i => `${esc(i.name)} (${esc(i.roles.join(", "))})`).join(" · ")}</p></article>`).join("") +
                (data.unused.length ? `<article><strong>Unused</strong><p>${esc(data.unused.join(", "))}</p></article>` : "");
        }
        function showDuplicates(data) {
            cancel.textContent = "Done";
            body.innerHTML = `<p>${data.local ? `Pending reviews and up to ${data.top} local matches within the selection.`
                : `Showing pending reviews only. Select up to ${data.limit} ingredients to check for new matches.`}
                Review each pair before merging.</p>` +
                (data.pairs.map(pair => `<article><strong>${esc(pair.left)} · ${esc(pair.right)}</strong>
                    <p>${esc(pair.reason)}</p></article>`).join("") || "<p>No potential duplicates found.</p>");
            body.querySelectorAll("article").forEach((article, i) => {
                const pair = data.pairs[i];
                // Only offer the existing single-merge flow for an eligible selected source.
                for (const [source, target] of [["left","right"],["right","left"]]) {
                    const id = pair[source+"_id"];
                    const merge = pane.querySelector(`[data-master-merge-open][data-source-id="${id}"]:enabled`);
                    if (!chosen.has(id) || !merge) continue;
                    const launch = document.createElement("button");
                    launch.type = "button";
                    launch.textContent = "Review merge into "+pair[target];
                    launch.onclick = () => {
                        modal.onclose = () => modal.remove();
                        modal.close();
                        window.MasterDataMerge.open(merge, {targetName:pair[target],targetId:pair[target+"_id"]});
                    };
                    article.append(launch);
                }
            });
            submit("Open duplicate tools", () => {
                modal.close();
                const maintenance = document.querySelector("[data-master-maintenance]");
                maintenance.open = true;
                const panel = maintenance.querySelector("[data-master-duplicate-scan]");
                panel.scrollIntoView({block:"center"});
                modal.onclose = () => { modal.remove(); panel.focus({preventScroll:true}); };
            });
        }
        async function secondOpinion(control, eligible, labels) {
            control.disabled = true;
            control.textContent = "Checking Misc ingredients…";
            try {
                const endpoint = document.querySelector("[data-master-misc-reclassification]").dataset;
                const res = await fetch(endpoint.aiSecondOpinionUrl, {
                    method:"POST", signal, headers:{"Content-Type":"application/json","X-Viewer-User-Id":account.viewer,
                        "X-CSRF-Token":account.token}, body:JSON.stringify({scope:"all",ingredient_ids:eligible})
                });
                const result = await res.json();
                if (!res.ok || !result.ok) throw new Error(result.error || "AI second opinions are unavailable.");
                for (const opinion of result.opinions) {
                    const card = body.querySelector(`[data-review-id="${Number(opinion.ingredient_id)}"]`);
                    if (!card) continue;
                    const note = document.createElement("p");
                    note.textContent = `AI suggests ${labels.get(opinion.store_section) || opinion.store_section} · ${opinion.reason}`;
                    card.append(note);
                }
                control.textContent = `${result.opinions.length} AI opinions · suggestions only`;
            } catch (e) {
                control.textContent = "Retry AI second opinion";
                control.disabled = false;
                fail(e);
            }
        }
        async function preview(section) {
            const params = {ids, mode:cmd, section};
            const data = await request("review", params);
            if (!modal.open) return;
            const labels = new Map(data.sections.map(s => [s.key,s.label]));
            const label = value => esc(labels.get(value) || value || "Unassigned");
            const automatic = cmd === "automatic";
            const eligible = data.rows.filter(r => !r.locked && r.current === "MISC").map(r => r.id);
            const ai = automatic && eligible.length > 0 && eligible.length <= 100;
            const selected = new Set(data.rows.filter(r => r.checked).map(r => r.id));
            modal.querySelector("h2").textContent = automatic ? "Review classifications" : "Review section changes";
            body.innerHTML = `<p>${automatic ? "Only high-confidence matches for unassigned items are preselected. Confirmed sections stay in place."
                : "Checked ingredients will use your chosen section. Previously confirmed items start unchecked."}
                Recipe and list overrides stay in place.</p>
                ${ai ? action("ai","Get AI second opinion for Misc") : ""}
                <div class="ig-rows">${data.rows.map(r => `<article data-review-id="${r.id}">
                    <label><input type="checkbox" value="${r.id}" ${r.checked?"checked":""} ${r.eligible?"":"disabled"}>
                        <span><strong>${esc(r.name)}</strong>${r.locked?" · Confirmed":""}
                        <span class="ig-change">${label(r.current)} ${r.eligible?`→ ${label(r.section)}`:"· No change"}</span></span></label>
                    ${r.reason ? `<p>${automatic && r.confidence ? `${Math.round(100*r.confidence)}% · `:""}${esc(r.reason)}</p>` : ""}
                    ${r.protected?`<small>${amount(r.protected,"protected reference")}</small>`:""}</article>`).join("")}</div>`;
            body.scrollTop = 0;
            if (ai) {
                const control = body.querySelector("[data-ig=ai]");
                control.onclick = () => secondOpinion(control, eligible, labels);
            }
            const summary = document.createElement("div");
            summary.className = "ig-impact";
            summary.innerHTML = `<span role="status"></span><label hidden><input type="checkbox">Replace checked confirmed sections</label>`;
            body.after(summary);
            const consent = summary.querySelector("input");
            function update() {
                const included = data.rows.filter(r => selected.has(r.id));
                const replaces = included.some(r => r.locked);
                const recipes = new Set(included.flatMap(r => r.recipes));
                const lists = new Set(included.flatMap(r => r.lists));
                summary.querySelector("span").textContent = `${amount(included.length,"change")} · ${ids.length-included.length} skipped · ${amount(recipes.size,"recipe")} · ${amount(lists.size,"list")}`;
                consent.parentElement.hidden = !replaces;
                apply.disabled = !included.length || (replaces && !consent.checked);
                apply.textContent = "Apply "+amount(included.length,"change");
            }
            consent.onchange = update;
            body.onchange = e => {
                const id = Number(e.target.value);
                if (e.target.checked) selected.add(id);
                else selected.delete(id);
                consent.checked = false;
                update();
            };
            submit("Apply", async () => {
                if (busy || !ready()) return;
                busy = true;
                apply.disabled = body.inert = summary.inert = true;
                error.textContent = "";
                let result;
                try {
                    result = await request("apply", {...params, revision:data.revision, approved:[...selected],
                        replaceConfirmed:consent.checked});
                } catch (e) {
                    fail(e);
                    busy = body.inert = summary.inert = false;
                    update();
                    return;
                }
                busy = false;
                if (signal.aborted) return;
                modal.close();
                exit();
                window.dispatchEvent(new Event("pantry-updated"));
                status.textContent = `${result.count} updated · ${result.skipped} skipped. ` +
                    (result.undoable ? "Undo in History." : "History unavailable.");
                try { await window.MasterDataRegistryRefresh(); }
                catch { status.textContent = "Saved. Reload the page to see the new sections."; }
            });
            update();
        }
        function pickSection(data) {
            body.innerHTML = `<p>Choose a section for ${amount(ids.length,"ingredient")}. You can review individual changes next.</p>
                <input type="search" aria-label="Search store sections" placeholder="Search store sections">
                <div class="ig-options"></div><p hidden>No matching sections.</p>`;
            const list = body.querySelector(".ig-options");
            for (const section of data.sections) {
                const option = document.createElement("button");
                option.type = "button";
                option.textContent = section.label;
                option.onclick = async () => {
                    error.textContent = "";
                    list.inert = true;
                    try { await preview(section.key); }
                    catch (e) { fail(e); list.inert = false; }
                };
                list.append(option);
            }
            body.querySelector("input").oninput = e => {
                const term = e.target.value.trim().toLocaleLowerCase();
                for (const el of list.children) el.hidden = !el.textContent.toLocaleLowerCase().includes(term);
                list.nextElementSibling.hidden = !!list.querySelector("button:not([hidden])");
            };
        }
        try {
            if (cmd === "automatic") return await preview();
            const data = ["usage","duplicates"].includes(cmd) ? await request(cmd,{ids}) : await choices();
            if (!modal.open) return;
            if (cmd === "usage") showUsage(data);
            else if (cmd === "duplicates") showDuplicates(data);
            else if (cmd === "manual") pickSection(data);
            else showChoices(data);
        } catch (e) {
            body.textContent = "";
            fail(e);
        }
    }
});
