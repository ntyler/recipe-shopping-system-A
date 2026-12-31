// The catalog, filtered results and rendered viewport are deliberately different sets.
window.StoreSelection = (() => {
    "use strict";
    const transferKey = "stores.compare.once";
    let queued;

    function takeComparison() {
        let value = queued;
        queued = null;
        if (!value) {
            try {
                const raw = sessionStorage.getItem(transferKey);
                sessionStorage.removeItem(transferKey);
                value = JSON.parse(raw);
            } catch { return; }
        }
        if (value?.viewer === document.body.dataset.userId && Date.now() - value.time < 60000 &&
            Array.isArray(value.keys) && value.keys.length) return value;
    }

    function attach({page, list, mounted, byKey, viewer, state, request, applyBulk, scrollRoot, remember}) {
        const select = page.querySelector("[data-store-select]");
        const selected = new Set();
        const bar = document.createElement("div");
        bar.className = "pick-bar pc-bar store-pick-bar";
        bar.setAttribute("role", "group");
        bar.setAttribute("aria-label", "Selected stores");
        const dialog = document.createElement("dialog");
        dialog.className = "pick-dialog pc-dialog store-pick-dialog";
        const button = (id, label, primary = false) =>
            `<button type="button" data-ss="${id}"${primary ? ' class="pick-primary"' : ''}>${label}</button>`;
        bar.innerHTML = `<div><strong role="status"></strong>${button("more","More") + button("cancel","Cancel")}</div>
            <div class="pick-actions">${button("compare","Compare prices",true) + button("manage","Manage stores")}</div>`;
        const manage = bar.querySelector("[data-ss=manage]");
        const compare = bar.querySelector("[data-ss=compare]");
        let picking = false, saving = false, anchor, restoreKeys, review, choices;

        function decorate(entry) {
            const key = entry.dataset.storeRow;
            let box = entry.querySelector("[data-store-pick]");
            if (picking && !box) {
                box = document.createElement("button");
                box.type = "button";
                box.dataset.storePick = "";
                box.setAttribute("role", "checkbox");
                box.setAttribute("aria-label", "Select " + byKey.get(key).label);
                entry.querySelector(".app-page-store-cell").prepend(box);
            }
            const checked = picking && selected.has(key);
            entry.classList.toggle("store-selected", checked);
            if (box) {
                box.hidden = !picking;
                box.setAttribute("aria-checked", String(checked));
            }
        }

        function sync() {
            const {catalog, rows, enabled} = state();
            if (!catalog) return;
            if (restoreKeys) {
                for (const k of restoreKeys) selected.add(k);
                restoreKeys = null;
                picking = true;
            }
            for (const key of selected) if (!byKey.has(key)) selected.delete(key);
            select.disabled = !byKey.size;
            select.setAttribute("aria-pressed", String(picking));
            // Keep space for the fixed bar until the user has scrolled away from
            // the bottom. Removing it at the last row would clamp the scroll offset.
            if (picking) list.parentElement.classList.add("store-pick-space");
            list.classList.toggle("store-picking", picking);
            for (const entry of mounted.values()) decorate(entry);
            if (!picking) return;
            if (!bar.isConnected) document.body.append(bar, dialog);
            const count = selected.size;
            const hidden = count - rows.filter(row => selected.has(row.key)).length;
            const on = [...selected].filter(k => enabled.has(k)).length;
            bar.querySelector("strong").textContent = count + " selected" + (hidden ? " · " + hidden + " hidden" : "");
            manage.textContent = !count || on && on !== count ? "Manage stores" : on ? "Disable stores" : "Enable stores";
            manage.disabled = compare.disabled = !count || saving;
        }

        function clear(focus = true) {
            if (!focus) list.parentElement.classList.remove("store-pick-space");
            if (!picking && !restoreKeys) return;
            const fallback = mounted.get(anchor || selected.values().next().value)?.querySelector("[role=switch]");
            const returnFocus = bar.contains(document.activeElement) || dialog.contains(document.activeElement)
                || document.activeElement.matches("[data-store-pick]");
            selected.clear();
            picking = false;
            anchor = restoreKeys = choices = review = null;
            dialog.close();
            dialog.remove();
            bar.remove();
            sync();
            if (focus && returnFocus) (fallback || select).focus({preventScroll:true});
        }

        function toggle(line, range = false) {
            const key = line.parentElement.dataset.storeRow;
            const {rows} = state();
            const first = range ? rows.findIndex(r => r.key === anchor) : -1;
            if (first >= 0) {
                const last = rows.findIndex(r => r.key === key);
                for (const row of rows.slice(Math.min(first,last), Math.max(first,last)+1)) selected.add(row.key);
            } else {
                if (selected.has(key)) selected.delete(key);
                else selected.add(key);
                anchor = key;
            }
            picking = true;
            sync();
        }

        function add(rows) {
            for (const row of rows) if (byKey.has(row.key)) selected.add(row.key);
            anchor = null;
            dialog.close();
            sync();
        }

        function bind() {
            const active = () => state().active && !page.hidden && picking && !dialog.open && !saving;
            window.RecipeSelection.bind(list, {
                cards:".store-line", links:"[data-store-pick]", active,
                enabled:() => state().active && !saving && !page.hidden,
                start:toggle, toggle, range:el => toggle(el,true), cancel:clear,
            });
            document.addEventListener("scroll", () => {
                if (picking || !list.parentElement.classList.contains("store-pick-space")) return;
                const root = scrollRoot();
                if (root.scrollHeight - root.scrollTop - root.clientHeight > 160)
                    list.parentElement.classList.remove("store-pick-space");
            }, {capture:true, passive:true});
            list.addEventListener("click", e => {
                if (picking || !(e.shiftKey || e.ctrlKey || e.metaKey) || e.target.closest("button,a")) return;
                const line = e.target.closest(".store-line");
                if (line) toggle(line);
            });
            document.addEventListener("keydown", e => {
                if (!active() || e.defaultPrevented || !(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== "a"
                    || e.target.closest("input,textarea,select,[contenteditable]") || window.RecipeSelection.overlayOpen()) return;
                e.preventDefault();
                add(state().rows);
            });
        }
        if (document.readyState === "loading") document.addEventListener("DOMContentLoaded",bind,{once:true});
        else bind();
        select.onclick = () => {
            if (picking) clear();
            else { picking = true; sync(); }
        };

        function panel(title, content, actions) {
            dialog.setAttribute("aria-label",title);
            dialog.innerHTML = `<header><h2>${title}</h2><button type="button" data-ss="close" aria-label="Close">×</button></header>
                <div class="pick-body">${content}</div><div role="alert"></div><footer>${actions}</footer>`;
            if (!dialog.open) dialog.showModal();
            else dialog.querySelector("header button").focus({preventScroll:true});
        }

        function viewport() {
            const root = scrollRoot();
            const top = Math.max(0, root === document.scrollingElement ? 0 : root.getBoundingClientRect().top);
            const bottom = Math.min(innerHeight, bar.getBoundingClientRect().top);
            return [...mounted.values()].filter(entry => {
                const rect = entry.firstElementChild.getBoundingClientRect();
                return rect.bottom >= top + 12 && rect.top <= bottom - 12;
            }).map(el => byKey.get(el.dataset.storeRow));
        }

        async function more() {
            const {rows, enabled, catalog} = state();
            const groups = choices = new Map();
            const shortcut = (id, label, scope, reason) => {
                groups.set(id, scope);
                return `<button type="button" data-group="${id}" ${scope.length ? "" : "disabled"}>
                    ${label}<span>${reason || scope.length}</span></button>`;
            };
            const count = selected.size;
            const on = [...selected].filter(k => enabled.has(k)).length;
            panel("Select stores", `<h3>Selection</h3><div class="store-shortcuts">
                ${shortcut("all","Select all stores",catalog.rows)}
                ${shortcut("filtered","Select filtered results",rows)}
                ${shortcut("visible","Select visible stores",viewport())}
                ${button("clear","Clear selection")}</div>
                <h3>Within filtered results</h3><div class="store-shortcuts">
                ${shortcut("on","Enabled stores",rows.filter(r=>enabled.has(r.key)))}
                ${shortcut("off","Disabled stores",rows.filter(r=>!enabled.has(r.key)))}
                <div data-smart role="status">Checking saved information…</div></div>
                <h3>Selected stores (${count})</h3><div class="pick-grid">
                ${button("enable","Enable stores") + button("disable","Disable stores")}
                ${button("compare","Compare prices") + button("refresh","Refresh prices")}</div>`,
                button("close","Done",true));
            const canRefresh = [...selected].some(key => byKey.get(key)?.url);
            for (const [action,n] of Object.entries({enable:count-on, disable:on, compare:count, refresh:canRefresh, clear:count}))
                dialog.querySelector(`[data-ss=${action}]`).disabled = !n;
            if (count && !canRefresh) {
                const note = document.createElement("small");
                note.textContent = "None of these stores have a search link for refreshing prices.";
                dialog.querySelector(".pick-body").append(note);
            }
            const smart = dialog.querySelector("[data-smart]");
            try {
                const {flags,radius} = await request("/api/stores/selection-info");
                if (!smart.isConnected) return;
                const group = (key, label, value = true) => {
                    const known = rows.filter(r => typeof flags[r.key]?.[key] === "boolean");
                    return shortcut(key + value,label,known.filter(r => flags[r.key][key] === value),
                        !known.length && rows.length ? "No saved data" : "");
                };
                smart.innerHTML = group("nearby","Within " + Number(radius) + " mi") +
                    group("pickup","Pickup available") + group("delivery","Delivery available") +
                    group("priced","Current prices") + group("priced","Missing or outdated prices",false);
            } catch { smart.textContent = "Couldn’t load saved locations and prices."; }
        }

        function showReview(action) {
            const keys = [...selected];
            if (!keys.length) return;
            const {enabled, rows} = state();
            const previous = keys.filter(key=>enabled.has(key));
            review = {keys, previously_enabled:previous};
            const on = previous.length, off = keys.length-on;
            const hidden = keys.length - rows.filter(row=>selected.has(row.key)).length;
            const mixed = on && off && action === "manage";
            const enable = action === "enable" || (action === "manage" && !on);
            const operation = enable ? "Enable" : "Disable";
            const title = mixed ? "Manage stores" : operation + " stores?";
            const summary = (verb,n) => `${verb} all · ${n} will change, ${keys.length-n} unchanged`;
            const options = mixed ? `<p>${summary("Enable",off)}<br>${summary("Disable",on)}</p>` :
                `<p>${summary(operation,enable ? off : on)}</p>`;
            panel(title, `<h3>${keys.length} selected · ${on} enabled · ${off} disabled</h3>
                ${hidden ? `<p class="pc-state">Includes ${hidden} hidden by filters.</p>` : ""}
                ${options}<p>This updates your saved stores for shopping and price comparisons.</p>
                <ul></ul>`,button("close","Cancel") +
                (mixed ? button("apply-off","Disable all") + button("apply-on","Enable all",true) :
                    button(enable ? "apply-on" : "apply-off", operation + " stores",true)));
            const names = dialog.querySelector("ul");
            for (const key of keys) {
                const item = document.createElement("li");
                item.textContent = byKey.get(key).label + (enabled.has(key) ? " · Enabled" : " · Disabled");
                names.append(item);
            }
        }

        async function apply(enabled) {
            if (!review || saving) return;
            const batch = review;
            const alert = dialog.querySelector("[role=alert]");
            saving = true;
            dialog.querySelectorAll("button").forEach(b=>b.disabled=true);
            alert.textContent = "Saving…";
            try {
                await applyBulk({...batch, enabled});
                if (review === batch) clear();
            } catch (err) {
                if (review === batch) {
                    alert.textContent = err.message;
                    dialog.querySelectorAll("[data-ss=close]").forEach(b=>b.disabled=false);
                }
            } finally {
                saving = false;
                if (picking) sync();
            }
        }

        function openComparison(refresh) {
            if (!selected.size) return;
            const scope = {viewer, keys:[...selected], refresh, saved:remember(), time:Date.now()};
            const link = page.querySelector('a[href$="#priceComparisonPage"]');
            if (document.getElementById("priceComparisonPage")) queued = scope;
            else {
                try { sessionStorage.setItem(transferKey, JSON.stringify(scope)); }
                catch {
                    panel("Compare prices", "Allow session storage to carry your selection to Compare Prices.", button("close","Close"));
                    return;
                }
            }
            dialog.close();
            link.click();
        }

        function handle(e) {
            const el = e.target.closest("button");
            if (!el || saving) return;
            if (el.dataset.group) { add(choices.get(el.dataset.group)); return; }
            const action = el.dataset.ss;
            switch (action) {
                case "cancel": clear(); break;
                case "close": dialog.close(); break;
                case "clear": selected.clear(); add([]); break;
                case "more": more(); break;
                case "manage": case "enable": case "disable": showReview(action); break;
                case "apply-on": case "apply-off": apply(action === "apply-on"); break;
                case "compare": case "refresh": openComparison(action === "refresh"); break;
            }
        }
        bar.addEventListener("click", handle);
        dialog.addEventListener("click", handle);
        dialog.addEventListener("cancel",e=>{if (saving) e.preventDefault();});
        return {decorate, sync, clear, choose(keys) { restoreKeys = keys; }};
    }
    return {attach, takeComparison};
})();
