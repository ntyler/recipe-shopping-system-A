(() => {
    "use strict";
    const scope = "menus:" + recipeFavoriteSyncScope() + ":";
    const normalize = text => text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().trim();
    const count = n => n + (n === 1 ? " item" : " items");
    const dateTime = new Intl.DateTimeFormat(undefined, {dateStyle:"medium", timeStyle:"short"});
    const versionLabel = row => row.versionName || row.design || "";
    const menuLabel = row => [row.name, versionLabel(row)].filter(Boolean).join(" · ");
    const cardLabel = row => {
        const stamp = row.updated || row.created;
        return stamp && (row.preview || versionLabel(row)) ?
            menuLabel(row) + " · " + dateTime.format(stamp) : menuLabel(row);
    };
    const node = (name, text, cls) => {
        const el = document.createElement(name);
        if (text != null) el.textContent = text;
        if (cls) el.className = cls;
        return el;
    };
    const link = (text, href) => {
        const el = node("a", text);
        el.href = href;
        return el;
    };
    function read(key) {
        try { return JSON.parse(safeStorageGet(sessionStorage, key)) || {}; }
        catch { return {}; }
    }
    async function request(root, initial, signal) {
        const response = await initial || await fetch(root.dataset.source, {
            cache:"no-store", headers:{Accept:"application/json"}, signal
        });
        if (!response.ok || response.redirected) throw new Error("Menu request failed");
        return response.json();
    }

    function controls(root, key, signal) {
        const find = sel => root.querySelector(sel);
        const scroller = root.closest("[data-app-content]");
        const state = read(key);
        const save = () => safeStorageSet(sessionStorage, key, JSON.stringify(state));
        const search = find("input[type=search]");
        const top = find(".ml-top");
        const dialog = name => find('[data-dialog="' + name + '"]');
        for (const button of root.querySelectorAll("[data-open]")) {
            button.setAttribute("aria-haspopup", "dialog");
            button.onclick = () => dialog(button.dataset.open).showModal();
        }
        for (const close of root.querySelectorAll("[data-close]")) {
            close.onclick = () => close.closest("dialog").close();
        }
        search.value = state.query || "";
        const reset = () => {
            scroller.scrollTop = 0;
            state.y = 0;
            delete state.anchor;
            save();
        };
        top.onclick = () => { reset(); search.focus({preventScroll:true}); };
        const updateTop = () => {
            const pager = find(".cb-pager:not([hidden])");
            top.hidden = !!root.closest("[hidden]") || scroller.scrollTop < scroller.clientHeight * 1.5 ||
                !!(pager && pager.getBoundingClientRect().top < innerHeight);
        };
        scroller.addEventListener("scroll", updateTop, {passive:true, signal});
        window.addEventListener("resize", updateTop, {signal});
        function remember(anchor) {
            if (root.closest("[hidden]")) return;
            state.y = scroller.scrollTop;
            state.anchor = anchor ? {id:anchor.dataset.row, top:anchor.getBoundingClientRect().top} : null;
            save();
        }
        root.addEventListener("click", event => {
            if (event.target.closest("a")) remember(event.target.closest("[data-row]"));
        }, true);
        window.addEventListener("pagehide", () => {
            if (!state.anchor || Math.abs(state.y - scroller.scrollTop) > 5) remember();
        }, {signal});
        function restore() {
            if (root.closest("[hidden]")) return;
            const card = state.anchor && find('[data-row="' + CSS.escape(state.anchor.id) + '"]');
            if (card?.getClientRects().length) {
                scroller.scrollTop += card.getBoundingClientRect().top - state.anchor.top;
            } else if (state.y) scroller.scrollTop = state.y;
        }
        return {find, state, save, reset, restore, search, dialog, scroller};
    }

    // Load only the pages near the viewport. The same image feeds all three sizes.
    function menuPreviews(root, dialog, signal, rows) {
        const large = root.querySelector(".ml-hover-page");
        const owners = new WeakMap();
        const covers = new WeakMap();
        const viewer = createMenuViewer(dialog("page"), scope, signal, covers, root.hasAttribute("data-linked-library"));
        if (dialog("timeline")) createMenuTimeline(root, viewer, covers, signal);
        let timer, active = 0;
        const queue = new Set();
        function hide() {
            clearTimeout(timer);
            if (large.hidePopover && large.matches(":popover-open")) large.hidePopover();
        }
        root.closest("[data-app-content]").addEventListener("scroll", hide, {passive:true, signal});
        window.addEventListener("resize", hide, {signal});
        window.addEventListener("blur", hide, {signal});
        document.addEventListener("keydown", event => { if (event.key === "Escape") hide(); }, {signal});
        function enlarge(cover, image) {
            const rect = cover.getBoundingClientRect();
            const right = innerWidth - rect.right;
            const space = Math.max(rect.left, right) - 30;
            const scale = Math.min(space / image.naturalWidth, (innerHeight - 44) / image.naturalHeight,
                580 / image.naturalWidth, 1);
            const w = image.naturalWidth * scale, h = image.naturalHeight * scale;
            if (w < rect.width * 1.15 || !cover.matches(":hover")) return;
            large.src = image.src;
            large.style.width = w + "px";
            large.style.left = (right >= rect.left ? rect.right + 12 : rect.left - w - 12) + "px";
            large.style.top = Math.max(16, Math.min(innerHeight - h - 16, rect.top + (rect.height - h) / 2)) + "px";
            large.showPopover();
        }
        async function load(cover) {
            const item = cover.closest(".ml-card");
            const response = await fetch(cover.dataset.preview, {signal, headers:{Accept:"application/json"}});
            if (!response.ok || response.redirected) return;
            const {preview} = await response.json();
            if (!preview || signal.aborted) return;
            const image = new Image();
            image.alt = "";
            image.src = preview.image;
            await image.decode();
            if (signal.aborted) return;
            cover.classList.add("ml-paper");
            cover.replaceChildren(image);
            const badge = item.querySelector(".ml-pages");
            badge.textContent = preview.pages + (preview.pages === 1 ? " page" : " pages");
            badge.hidden = false;
            const open = item.querySelector(".ml-preview");
            const row = owners.get(cover);
            covers.set(row, preview);
            open.hidden = false;
            cover.onpointerenter = event => {
                if (!large.showPopover || event.pointerType !== "mouse" || !matchMedia("(hover:hover)").matches) return;
                hide();
                timer = setTimeout(() => enlarge(cover, image), 350);
            };
            cover.onpointerleave = hide;
            open.onclick = () => {
                hide();
                const versions = row.download ? [row] : rows().filter(other => {
                    if (!other.preview) return false;
                    if (other.id === row.id) return true;
                    if (row.restaurantId && other.restaurantId) return row.restaurantId === other.restaurantId;
                    if (row.restaurant && other.restaurant) return normalize(row.restaurant) === normalize(other.restaurant);
                    return row.cookbookId && row.cookbookId === other.cookbookId;
                });
                viewer(row, versions);
            };
        }
        function drain() {
            while (active < 2 && queue.size && !signal.aborted) {
                const cover = queue.values().next().value;
                queue.delete(cover);
                observer.unobserve(cover);
                active++;
                load(cover).catch(() => { /* Keep the restaurant cover or icon. */ })
                    .finally(() => {
                        cover.removeAttribute("aria-busy");
                        active--;
                        drain();
                    });
            }
        }
        const observer = new IntersectionObserver(entries => {
            for (const entry of entries) {
                if (entry.isIntersecting) queue.add(entry.target);
                else queue.delete(entry.target);
            }
            drain();
        }, {root:root.closest("[data-app-content]"), rootMargin:"240px"});
        signal.addEventListener("abort", () => { hide(); observer.disconnect(); queue.clear(); });
        return {watch(cover, row) {
            cover.setAttribute("aria-busy", "true");
            owners.set(cover, row);
            cover.dataset.preview = row.preview;
            observer.observe(cover);
        }, forget(cover) {
            if (cover) { observer.unobserve(cover); queue.delete(cover); }
        }};
    }

    function library(root, cookbook) {
        const lifetime = new AbortController();
        const {signal} = lifetime;
        if (cookbook) root.dataset.activeBook = cookbook.id;
        const states = row => (row.activations || []).filter(a=>!cookbook || a.book===cookbook.id);
        const suggestions = row => (row.suggestions || []).filter(s=>!cookbook || s.book===cookbook.id);
        const active = row => states(row).some(a=>a.kind==="active");
        const upcoming = row => states(row).filter(a=>a.at).map(a=>Date.parse(a.at)).sort((a,b)=>a-b)[0] ?? Infinity;
        function matchesStatus(row) {
            const list = states(row);
            switch (state.activity) {
                case "inactive": return !active(row);
                case "newer": return list.some(a=>a.kind==="active" && a.newer);
                case "scheduled": return list.some(a=>a.kind!=="active");
                case "unscheduled": return list.every(a=>a.kind==="active");
                case "next": return Number.isFinite(upcoming(row));
                case "temporary": return list.some(a=>a.temporary);
                case "suggested": return suggestions(row).length>0;
                default: return !state.activity || list.some(a=>a.kind===state.activity);
            }
        }
        let stopTimer;
        signal.addEventListener("abort",()=>stopTimer?.(),{once:true});
        const key = scope + (cookbook ? "linked:" + cookbook.id : "library");
        const {find, state, save, reset, restore, search, dialog} = controls(root, key, signal);
        const monitors=find("[data-monitors]");
        const monitor=(row,check=false)=>MenuMonitor.open(rows,row,cookbook?.id || "",check);
        if (monitors) monitors.onclick=()=>monitor();
        find("[data-schedule]").onclick = () => MenuSchedule.open(cookbook?.id || "",false,"",!!cookbook);
        find("[data-detect]")?.addEventListener("click",() => {
            const first=rows.find(row=>suggestions(row).some(s=>s.changed)) || rows.find(row=>suggestions(row).length);
            MenuSchedule.open(cookbook?.id || (first && suggestions(first)[0].book) || "",true,first?.scheduleMenu || "",!!cookbook);
        },{signal});
        if (!cookbook) {
            const url=new URL(location.href), focus=url.searchParams.get("detectMenu");
            if (focus) {
                MenuSchedule.open(url.searchParams.get("scheduleBook") || "",true,focus);
                url.searchParams.delete("detectMenu");
                url.searchParams.delete("scheduleBook");
                window.history.replaceState(window.history.state,"",url);
            }
        }
        const grid = find(".ml-books");
        const template = find(".ml-template");
        const create = find("[data-create]");
        if (cookbook) create.href = cookbook.builder;
        const createCard = node("a", "Create Menu", "ml-create-card");
        createCard.href = create.getAttribute("href");
        createCard.prepend(create.querySelector("svg").cloneNode(true));
        const filters = find("[data-dialog=filter] form");
        const layout = find("[data-layout]");
        const message = find(".ml-message");
        const sort = dialog("sort");
        const previews = menuPreviews(root, dialog, signal, () => rows);
        const collator = new Intl.Collator(undefined, {numeric:true, sensitivity:"base"});
        const orders = {
            original:["Collection order", null],
            active:["Active first",(a,b)=>Number(active(b))-Number(active(a))],
            next:["Up next first",(a,b)=>upcoming(a)-upcoming(b)],
            asc:["Name A–Z", (a,b) => collator.compare(a.name, b.name)],
            desc:["Name Z–A", (a,b) => collator.compare(b.name, a.name)],
            most:["Most menu items", (a,b) => b.count - a.count],
            least:["Fewest menu items", (a,b) => a.count - b.count],
            created:["Recently added", (a,b) => b.created - a.created],
            updated:["Recently updated", (a,b) => b.updated - a.updated],
        };
        let rows = [], pending, snapshot, loaded = false;
        const collection = cookbookCollection(grid, key, card, () => {reset(); render();});
        collection.display(sort, () => sort.close());
        function setLayout(list) {
            root.classList.toggle("ml-list", list);
            layout.title = list ? "Switch to grid view" : "Switch to list view";
            layout.setAttribute("aria-label", layout.title);
        }
        setLayout(safeStorageGet(localStorage, key + ":layout") === "list");
        layout.onclick = () => {
            const list = !root.classList.contains("ml-list");
            setLayout(list);
            safeStorageSet(localStorage, key + ":layout", list ? "list" : "grid");
        };

        function rename(row) {
            const panel = dialog("version");
            const form = panel.querySelector("form");
            const input = form.elements.version;
            const submit = form.querySelector("button");
            const error = form.querySelector("[role=alert]");
            form.querySelector("label span").textContent = cardLabel(row);
            input.value = row.versionName || "";
            error.hidden = true;
            form.onsubmit = async event => {
                event.preventDefault();
                submit.disabled = true;
                try {
                    const response = await fetch(row.rename, {method:"PATCH", signal,
                        headers:{"Content-Type":"application/json", Accept:"application/json"},
                        body:JSON.stringify({name:input.value.trim()})});
                    if (!response.ok || !(await response.json()).ok) throw new Error();
                    panel.close();
                    await pending;
                    if (!signal.aborted) await open(false);
                } catch {
                    error.textContent = "Couldn’t save the version name. Please try again.";
                    error.hidden = false;
                } finally { submit.disabled = false; }
            };
            panel.showModal();
            input.select();
        }

        function card(row) {
            const item = template.content.firstElementChild.cloneNode(true);
            const get = s => item.querySelector(s);
            item.dataset.row = row.href;
            const primary = get(".ml-link");
            if (row.monitorUrl && row.monitor?.frequency) {
                item.insertBefore(MenuMonitor.card(row,monitor),get(".ml-card-tools"));
            }
            const offers=suggestions(row);
            if (offers.length) {
                const proposal=offers.find(s=>s.changed) || offers[0];
                const badge=node("button",proposal.changed?"Hours changed":"Suggested · "+proposal.count,"smart-badge");
                badge.type="button";
                badge.title="Review suggested service hours";
                badge.setAttribute("aria-label",badge.title+" · "+cardLabel(row));
                badge.onclick=()=>MenuSchedule.open(proposal.book,true,row.scheduleMenu,!!cookbook);
                item.append(badge);
            }
            let edit = row.edit;
            if (cookbook && !row.fromBook) {
                const url = new URL(edit, location.origin);
                if (url.searchParams.has("menu")) {
                    url.searchParams.set("from", "linked");
                    edit = url.pathname + url.search;
                }
                primary.href = edit;
                primary.title = "Edit menu";
                primary.setAttribute("aria-label", "Edit menu · " + cardLabel(row));
            } else primary.href = row.href;
            get("h3").textContent = row.name;
            const set = get(".ma-set");
            set.hidden = !row.history;
            set.textContent = active(row) ? "Active" : "Set active";
            set.title = active(row) ? "Manage active menu" : "Set as active menu";
            set.setAttribute("aria-label",set.title+" · "+cardLabel(row));
            set.onclick = () => ActiveMenus.fromRow(root,row);
            const badges = get(".ma-badges");
            item.classList.toggle("ma-active",active(row));
            for (const a of states(row)) {
                const badge=node("small", ActiveMenus.badge(a)+
                    (cookbook ? "" : " · "+a.name), "ma-badge");
                badge.dataset.kind = a.kind;
                badge.title = a.title+" · "+(a.mode==="fixed"?"Fixed version":"Auto-sync")+
                    (a.at ? " · "+new Date(a.at).toLocaleString() : "");
                badges.append(badge);
                if(a.newer && a.kind==="active") badges.append(node("small","Newer version available","ma-update"));
            }
            if (!badges.childElementCount && row.history) badges.append(node("small","Unscheduled","ms-unscheduled"));
            badges.hidden=!badges.childElementCount;
            get(".ml-version").textContent = versionLabel(row);
            const stamp = row.updated || row.created;
            if (stamp) {
                const time = get("time");
                time.dateTime = new Date(stamp).toISOString();
                time.textContent = dateTime.format(stamp);
                time.title = (row.updated ? "Last modified " : "Created ") + new Date(stamp).toLocaleString();
                time.hidden = false;
            }
            get(".ml-restaurant").textContent = row.restaurant === row.name ? "" : row.restaurant;
            get(".ml-book").textContent = row.books.length ?
                (row.books.length === 1 ? "Cookbook · " : "Cookbooks · ") + row.books.join(", ") :
                row.book ? "Source · " + row.book : "No cookbook";
            get(".ml-items").textContent = count(row.count);
            get(".ml-source").textContent = row.source;
            get(".ml-pdfs").textContent = row.pdfs + (row.pdfs === 1 ? " PDF" : " PDFs");
            const photo = cookbookImage(row, "(max-width:599px) 46vw, (max-width:900px) 31vw, 270px");
            if (photo) get(".ml-cover").append(photo);
            if (row.preview) {
                get(".ml-preview").setAttribute("aria-label", "Preview " + cardLabel(row));
                previews.watch(get(".ml-cover"), row);
            }
            const history = get(".ml-timeline");
            history.hidden = !row.history;
            history.title = "Version history";
            history.setAttribute("aria-label","Version history for " + cardLabel(row));
            history.onclick = () => root.dispatchEvent(new CustomEvent("menu-timeline",{detail:row.history}));
            const more = get(".ml-more");
            more.setAttribute("aria-label", "Actions for " + cardLabel(row));
            more.onclick = () => {
                const panel = dialog("actions");
                panel.querySelector("[role=alert]")?.remove();
                panel.querySelector("h3").textContent = cardLabel(row);
                const links = panel.querySelector(".ml-links");
                links.replaceChildren(link("Open menu", row.href),
                    link(row.fromBook ? "Build menu from cookbook" : "Edit menu", edit));
                if (row.monitorUrl) {
                    const watch=node("button",row.monitor?.count?"Review website changes":row.monitor?.frequency?"Manage monitoring":"Monitor website");
                    watch.onclick=()=>{panel.close();monitor(row);};
                    links.append(watch);
                }
                if (row.history) {
                    const manage=node("button",set.title);
                    manage.onclick=()=>{ panel.close(); set.click(); };
                    links.append(manage);
                    if (matchMedia("(min-width:840px)").matches && rows.some(active)) {
                        const compare=node("button","Compare with active");
                        compare.onclick=()=>{panel.close(); ActiveMenus.fromRow(root,row,true);};
                        links.append(compare);
                    }
                }
                if (!row.fromBook) links.append(link("Menu PDF Log", row.href + "#pdf-history"));
                if (row.rename) {
                    const label = node("button", row.versionName ? "Edit version name" : "Name this version");
                    label.onclick = () => { panel.close(); rename(row); };
                    links.append(label);
                }
                function removal(action, label, question, confirmation) {
                    const danger = action === "delete";
                    const button = node("button", label, danger ? "ml-danger" : "");
                    button.onclick = () => {
                        const confirm = node("button", confirmation, danger ? "ml-danger" : "ml-main");
                        confirm.onclick = () => changeMenu(row, action, panel);
                        const cancel = node("button", "Cancel");
                        cancel.onclick = () => panel.close();
                        const warning = node("p", question);
                        warning.id = panel.getAttribute("aria-labelledby") + "Warning";
                        cancel.setAttribute("aria-describedby", warning.id);
                        confirm.setAttribute("aria-describedby", warning.id);
                        links.replaceChildren(warning, confirm, cancel);
                        cancel.focus();
                    };
                    links.append(button);
                }
                if (cookbook) {
                    removal("unlink", "Unlink from cookbook", "Remove this link from " + cookbook.name +
                        "? The menu will stay in Menus and in other cookbooks.", "Unlink menu");
                }
                if (row.delete) {
                    removal("delete", "Delete permanently",
                        "Delete this menu and all its saved revisions from Menus and every linked cookbook? " +
                        "PDFs stay in Menus → Exported PDFs. Recipes and separate menu copies stay. This can’t be undone.",
                        "Delete menu permanently");
                }
                panel.showModal();
            };
            return item;
        }

        function options() {
            for (const field of ["book","restaurant","source"]) {
                const select = filters.elements[field];
                const values = [...new Set(rows.flatMap(row => field === "book" ? row.books : row[field]).filter(Boolean))]
                    .sort(collator.compare);
                select.replaceChildren(new Option("All", ""), ...values.map(v => new Option(v, v)));
                select.parentElement.hidden = !values.length;
                if (!values.includes(state[field])) delete state[field];
            }
            find("[data-open=filter]").onclick = () => {
                for (const select of filters.querySelectorAll("select")) select.value = state[select.name] || "";
                dialog("filter").showModal();
            };
            const list = find(".ml-orders");
            list.replaceChildren();
            for (const [name,[title]] of Object.entries(orders)) {
                if (["created", "updated"].includes(name) && !rows.some(row => row[name])) {
                    if (state.order === name) state.order = "original";
                    continue;
                }
                const button = node("button",title);
                button.dataset.sort = name;
                button.onclick = () => { state.order = name; sort.close(); render(true); };
                list.append(button);
            }
        }
        function render(restart = false, returning = false) {
            if (!loaded) return;
            if (restart) reset();
            const text = normalize(search.value);
            const shown = rows.filter(row => matchesStatus(row) && (!state.monitoring || MenuMonitor.matches(row,state.monitoring)) && (!text || row.index.includes(text)) &&
                (!state.pdfs || (row.pdfs > 0) === (state.pdfs === "yes")) &&
                (!state.book || row.books.includes(state.book)) &&
                ["restaurant","source"].every(k => !state[k] || state[k] === row[k]));
            const order = state.order || "original";
            if (orders[order]?.[1]) shown.sort(orders[order][1]);
            for (const btn of sort.querySelectorAll("[data-sort]")) {
                btn.setAttribute("aria-pressed", String(btn.dataset.sort === order));
            }
            const filtered = !!(state.monitoring || state.activity || state.pdfs || state.book || state.source || state.restaurant);
            find("[data-open=filter]").classList.toggle("ml-active", filtered);
            find("[data-clear]").hidden = !filtered && !text;
            if (cookbook) cookbook.updateCount(rows.length);
            else {
                find(".ml-count").textContent = rows.length;
                find(".ml-count").hidden = false;
            }
            find(".ml-sub strong").textContent = filtered || text ? shown.length + " of " + rows.length + " menus" :
                cookbook ? "Linked menus" : "All menus";
            message.hidden = !!shown.length;
            find(".ml-message button").hidden = true;
            find(".ml-message p").textContent = rows.length ? "No matching menus." : cookbook ?
                "No menus linked yet. Create a menu or associate an existing one." :
                "No menus yet. Import a menu or build one from a cookbook.";
            // Keep the shortcut outside the menu count and paging calculations.
            createCard.remove();
            const pageRows = collection.render(shown, restart, false, returning ? restore : null);
            if (!text && !filtered && pageRows.at(-1) === shown.at(-1)) grid.append(createCard);
            save();
        }
        search.oninput = () => {state.query = search.value; render(true);};
        filters.onsubmit = event => {
            event.preventDefault();
            Object.assign(state, Object.fromEntries(new FormData(filters)));
            dialog("filter").close();
            render(true);
        };
        function clearFilters() {
            for (const field of ["book","restaurant","source","pdfs","query","activity","monitoring"]) delete state[field];
            search.value = "";
        }
        find("[data-clear]").onclick = () => {
            clearFilters();
            render(true);
            search.focus();
        };
        async function load(returning) {
            if (loaded && returning) restore();
            const initial = !cookbook && window.initialMenus;
            if (!cookbook) delete window.initialMenus;
            try {
                const {menus} = await request(root, initial);
                if (signal.aborted) return;
                const next = JSON.stringify(menus);
                if (next === snapshot) return;
                const prior = new Map(rows.map(row => [row.href, row]));
                rows = menus.map(row => {
                    row.books ??= row.book ? [row.book] : [];
                    row.index = normalize([row.name,row.versionName,row.design,...row.books,row.restaurant,...row.items].join(" "));
                    delete row.items;
                    for (const field of ["created","updated"]) row[field] = Date.parse(row[field]) || 0;
                    const previous = prior.get(row.href);
                    if (previous && previous.signature === JSON.stringify(row)) {
                        prior.delete(row.href);
                        return previous;
                    }
                    row.signature = JSON.stringify(row);
                    return row;
                });
                for (const row of prior.values()) previews.forget(row.node?.querySelector(".ml-cover"));
                stopTimer?.();
                const nextDate=rows.flatMap(states).map(a=>a.refresh || a.at).filter(Boolean).sort()[0];
                stopTimer=ActiveMenus.timer(nextDate,()=>open(false));
                const first = !loaded;
                loaded = true;
                options();
                render(false,first);
                snapshot = next;
                if (monitors) {
                    monitors.hidden=!rows.some(r=>r.monitorUrl);
                    const n=rows.filter(r=>r.monitor?.count || r.monitor?.issue).length;
                    monitors.querySelector("small")?.remove();
                    if (n) monitors.append(node("small",n,"ml-count"));
                    const url=new URL(location.href);
                    const focus=monitors.dataset.monitors || url.searchParams.get("monitor");
                    if (!cookbook && first && focus && !monitors.hidden) {
                        monitors.dataset.monitors="";
                        url.searchParams.delete("monitor");
                        window.history.replaceState(window.history.state,"",url);
                        monitor(rows.find(r=>r.id===focus));
                    }
                }
            } catch {
                snapshot = null;
                grid.setAttribute("aria-busy","false");
                message.hidden = false;
                find(".ml-message p").textContent = loaded ? "Couldn’t refresh the menus." : "Couldn’t load menus.";
                find(".ml-message button").hidden = false;
            }
        }
        function open(returning = true) {
            pending ||= load(returning).finally(() => {pending = null;});
            return pending;
        }
        find(".ml-message button").onclick = open;
        window.addEventListener(ActiveMenus.events, () => {
            if (!root.closest("[hidden]")) open(false);
        }, {signal});
        document.addEventListener("menu-monitor-change",()=>{
            if (!root.closest("[hidden]")) open(false);
        }, {signal});
        root.addEventListener("menu-merged", () => {
            if (pending) pending.then(() => open(false));
            else open(false);
        }, {signal});
        window.addEventListener("pageshow", e => { if (e.persisted && !root.closest("[hidden]")) open(); }, {signal});
        document.addEventListener("visibilitychange", () => {
            if (!document.hidden && !root.closest("[hidden]")) open(false);
        }, {signal});
        if (cookbook) {
            for (const item of dialog("import").querySelectorAll("a")) {
                if (!item.hash) item.href = cookbook.builder;
                else item.onclick = event => {
                    event.preventDefault();
                    dialog("import").close();
                    cookbook.importMenu(item.hash.slice(1));
                };
            }
            find("[data-associate]").onclick = associate;
        }
        return {open, destroy() {
            lifetime.abort();
            createCard.remove();
            collection.destroy();
            for (const panel of root.querySelectorAll("dialog[open]")) panel.close();
        }};

        async function changeMenu(row, action, panel) {
            if (panel.hasAttribute("aria-busy")) return;
            const deleting = action === "delete";
            const linked = action === "link";
            const submit = panel.querySelector(".ml-danger");
            const label = submit?.textContent;
            const failure = deleting ? "Couldn’t delete this menu. Try again." : "Couldn’t update this link. Try again.";
            panel.setAttribute("aria-busy", "true");
            panel.querySelector("[role=alert]")?.remove();
            if (deleting) {
                panel.oncancel = event => event.preventDefault();
                for (const button of panel.querySelectorAll("button")) button.disabled = true;
                submit.textContent = "Deleting…";
            }
            try {
                const response = await fetch(deleting ? row.delete : root.dataset.source, {
                    method:linked ? "PUT" : "DELETE", headers:{"Content-Type":"application/json", Accept:"application/json"},
                    body:JSON.stringify(deleting ? {confirmed:true, revision:row.revision} : {menu_id:row.id}),
                });
                const result = await response.json();
                if (!response.ok || !result.ok) throw new Error(result.error || failure);
                panel.close();
            } catch (error) {
                const notice = node("p", error instanceof SyntaxError || error instanceof TypeError ? failure : error.message);
                notice.setAttribute("role", "alert");
                panel.prepend(notice);
                return;
            } finally {
                if (deleting) {
                    panel.oncancel = null;
                    for (const button of panel.querySelectorAll("button")) button.disabled = false;
                    submit.textContent = label;
                    if (panel.open) submit.nextElementSibling.focus();
                }
                panel.removeAttribute("aria-busy");
            }
            if (deleting && cookbook) {
                showRecipeQuantityUpdatedMessage("", "", "", "Deleted " + menuLabel(row));
                return cookbook.invalidate();
            }
            await pending;
            if (signal.aborted) return;
            if (linked) clearFilters();
            snapshot = null;
            await open(false);
            const verb = {link:"Linked", unlink:"Unlinked", delete:"Deleted"}[action];
            if (snapshot) find(".ml-sub strong").textContent = verb + " " + menuLabel(row);
        }

        async function associate() {
            const panel = dialog("associate");
            const input = panel.querySelector("input");
            const status = panel.querySelector("[role=status]");
            const list = panel.querySelector(".ml-links");
            input.value = "";
            input.oninput = null;
            list.replaceChildren();
            status.textContent = "Loading saved menus…";
            panel.showModal();
            const controller = new AbortController();
            panel.addEventListener("close", () => controller.abort(), {once:true});
            try {
                const url = new URL(root.dataset.source, location.origin);
                url.searchParams.set("view", "available");
                const response = await fetch(url, {cache:"no-store", signal:controller.signal});
                if (!response.ok) throw new Error();
                const {menus} = await response.json();
                input.oninput = () => {
                    const text = normalize(input.value);
                    const matches = menus.filter(row => normalize([row.name,versionLabel(row),row.restaurant,row.book].join(" ")).includes(text));
                    status.textContent = !menus.length ? "No other saved menus to link." : !matches.length ?
                        "No matching menus." : "Choose a menu to link to " + cookbook.name + ".";
                    list.replaceChildren(...matches.map(row => {
                        const choice = node("button", menuLabel(row));
                        const date = Date.parse(row.created);
                        choice.append(node("small", [row.restaurant, row.book, count(row.count),
                            date && dateTime.format(date)].filter(Boolean).join(" · ")));
                        choice.onclick = () => changeMenu(row, "link", panel);
                        return choice;
                    }));
                };
                input.oninput();
            } catch {
                if (controller.signal.aborted) return;
                status.textContent = "Couldn’t load saved menus.";
                const retry = node("button", "Try again");
                retry.onclick = associate;
                list.replaceChildren(retry);
            }
        }
    }

    function dishes(root) {
        const key = scope + "dishes:" + root.dataset.key;
        const {find, state, save, reset, restore, search, dialog} = controls(root,key);
        const sections = JSON.parse(find("[data-sections]").textContent);
        const results = find(".ml-dishes");
        const form = find("#menuItemRecipeForm");
        const jump = find("[data-jump]");
        const closed = new Set(state.closed || []);
        const excluded = new Set(state.excluded || []);
        const selected = new Set();
        let shown = [], pageRows = [];
        let records = sections.flatMap(section => section.items.map(row => {
            if (!excluded.has(row.id)) selected.add(row.id);
            row.index = normalize([section.name, row.name, row.description, ...row.tags].join(" "));
            row.group = section;
            return row;
        }));
        const selection = menuRecipeSelection(root, moved => {
            records = records.filter(row => !moved.has(row.recipe));
            render();
        });
        function selectionView() {
            selection.results(shown, pageRows.filter(row => !closed.has(row.group.id)));
        }
        const collection = cookbookCollection(results, scope + "items", card, () => {reset(); render();}, key);
        const panel = dialog("display");
        collection.display(panel, () => panel.close());

        function updateSelected() {
            state.excluded = [...excluded];
            save();
            find("[data-selected]").textContent = selected.size + " of " + records.length + " selected";
            find("[type=submit]").disabled = !selected.size;
        }
        if (form) {
            // The selection is authoritative, including unmounted, collapsed and filtered items.
            // Submit the same repeated fields as the original HTML form, in menu order.
            form.addEventListener("formdata", event => {
                for (const row of records) if (selected.has(row.id)) event.formData.append("menu_item_ids", row.id);
            });
            form.onsubmit = e => {
                if (!selected.size || root.classList.contains("is-selecting")) e.preventDefault();
            };
            for (const button of form.querySelectorAll("[data-select]")) button.onclick = () => {
                const on = button.dataset.select === "all";
                selected.clear();
                excluded.clear();
                for (const row of records) {
                    (on ? selected : excluded).add(row.id);
                    if (row.box) row.box.checked = on;
                }
                updateSelected();
            };
            updateSelected();
        }

        function recipeActions(article, row) {
            const actions = article.querySelector(".ml-dish-actions");
            const badge = node("span", "AI-inferred", "ml-inferred");
            badge.hidden = true;
            const tags = article.querySelector(".ml-badges");
            if (tags) tags.append(badge);
            else actions.before(badge);
            const recipe = link("Open recipe", recipeEditPageUrl(row.recipe));
            recipe.dataset.recipeUrl = row.recipe;
            recipe.onclick = event => {
                if (!shouldLetRecipeEditorLinkNavigate(event)) rememberRecipeEditPageReturnState(recipe);
            };
            actions.insertBefore(recipe, actions.querySelector("a"));
            selection.add(article, row);
        }

        function card(row) {
            const article = node("article",null,"restaurant-menu-item");
            article.dataset.row = row.id;
            const title = node("div", null,"ml-line ml-dish-title");
            title.append(node("h3",row.name));
            if (row.price) title.append(node("strong",row.price));
            article.append(title);
            if (row.description) article.append(node("p",row.description));
            if (row.tags.length) {
                const tags = node("div",null,"ml-badges");
                for (const tag of row.tags) tags.append(node("span",tag));
                article.append(tags);
            }
            const actions = node("div",null,"ml-dish-actions");
            if (form) {
                const label = node("label");
                const box = row.box = node("input");
                box.type = "checkbox";
                box.value = row.id;
                box.checked = selected.has(row.id);
                box.setAttribute("data-menu-page-checkbox", "");
                box.setAttribute("aria-label", "Create recipe for " + row.name);
                box.onchange = () => {
                    if (box.checked) {selected.add(row.id); excluded.delete(row.id);}
                    else {selected.delete(row.id); excluded.add(row.id);}
                    updateSelected();
                };
                label.append(box,"Create recipe");
                actions.append(label);
            }
            if (row.order) {
                const order = link("Order ↗",row.order);
                order.target = "_blank";
                order.rel = "noopener noreferrer";
                actions.append(order);
            }
            article.append(actions);
            if (row.recipe) recipeActions(article, row);
            return article;
        }

        // Staged imports can finish while this page is in the back/forward cache
        // or in another tab. Attach newly linked recipes without rebuilding the grid.
        const unlinked = form ? records.filter(row => !row.recipe) : [];
        if (unlinked.length) {
            const viewer = document.body.dataset.viewerUserId || "";
            let pending;
            async function checkLinks() {
                if (document.hidden || !unlinked.length || pending) return;
                const url = new URL(location.pathname, location.origin);
                url.searchParams.set("view","recipe-links");
                url.searchParams.set("viewer_user_id",viewer);
                pending = new AbortController();
                try {
                    const response = await fetch(url, {cache:"no-store", signal:pending.signal});
                    if (!response.ok) return;
                    const {links} = await response.json();
                    if (!links || viewer !== (document.body.dataset.viewerUserId || "")) return;
                    const before = unlinked.length;
                    for (let i=unlinked.length-1; i>=0; i--) {
                        const row = unlinked[i];
                        if (!Object.hasOwn(links,row.id) || !links[row.id]) continue;
                        row.recipe = links[row.id];
                        if (row.node) recipeActions(row.node,row);
                        unlinked.splice(i,1);
                    }
                    if (unlinked.length !== before) selectionView();
                } catch { /* Keep the menu intact and try again on return. */ }
                finally { pending = null; }
            }
            window.addEventListener("pageshow", event => { if (event.persisted) checkLinks(); });
            window.addEventListener("focus", checkLinks);
            window.addEventListener("pagehide", () => pending?.abort());
        }

        function groupPage(rows, nodes) {
            const fragment = document.createDocumentFragment();
            let group, body, section;
            rows.forEach((row,i) => {
                if (section !== row.group) {
                    section = row.group;
                    group = node("details");
                    group.id = "section-" + section.id;
                    group.open = !closed.has(section.id);
                    const id = section.id;
                    const title = node("summary", section.name + " · " + section.matches);
                    group.append(title);
                    if (section.description) group.append(node("p",section.description));
                    body = node("div", null,"ml-item-grid");
                    group.append(body);
                    fragment.append(group);
                    group.ontoggle = event => {
                        if (!results.contains(event.target) || event.target.open === !closed.has(id)) return;
                        if (event.target.open) closed.delete(id);
                        else closed.add(id);
                        state.closed = [...closed];
                        save();
                        selectionView();
                    };
                }
                body.append(nodes[i]);
            });
            return fragment;
        }

        function goTo(id) {
            const index = shown.findIndex(row => String(row.group.id) === id);
            if (index < 0) return;
            collection.reveal(index);
            const target = document.getElementById("section-" + id);
            if (!target) return;
            target.open = true;
            target.querySelector("summary").focus({preventScroll:true});
            target.scrollIntoView({block:"start"});
        }
        function render(restart = false, returning = false) {
            if (restart) reset();
            const q = normalize(search.value);
            for (const section of sections) section.matches = 0;
            shown = records.filter(row => {
                if (q && !row.index.includes(q)) return false;
                row.group.matches++;
                return true;
            });
            jump.replaceChildren(new Option("Jump to section",""));
            for (const section of sections) {
                if (section.matches) jump.add(new Option(section.name + " (" + section.matches + ")", section.id));
            }
            jump.disabled = !shown.length;
            find(".ml-sub strong").textContent = shown.length ? count(shown.length) :
                (records.length ? "No matching items" : "No menu items yet");
            pageRows = collection.render(shown, restart, false, returning ? restore : null, groupPage);
            selectionView();
        }
        for (const button of root.querySelectorAll("[data-expand], [data-collapse]")) button.onclick = () => {
            const open = button.hasAttribute("data-expand");
            closed.clear();
            if (!open) for (const section of sections) closed.add(section.id);
            for (const group of results.children) group.open = open;
            selectionView();
            state.closed = [...closed];
            save();
        };
        search.oninput = () => { state.query = search.value; render(true); };
        jump.onchange = () => {
            if (jump.value) goTo(jump.value);
            jump.value = "";
        };
        render(false,true);
        const jumpHash = () => {
            if (location.hash.startsWith("#section-")) goTo(decodeURIComponent(location.hash.slice(9)));
        };
        window.addEventListener("hashchange",jumpHash);
        jumpHash();
    }

    function exportedPdfs(root) {
        const key = scope + "exports";
        const {signal} = new AbortController();
        const {find, search, dialog, reset, restore, state, save} = controls(root, key, signal);
        const grid = find(".ml-books"), message = find(".ml-message"), clear = find("[data-clear]");
        const status = find("[data-status]"), order = find("[data-order]");
        const removal = dialog("delete-pdf");
        const confirm = removal?.querySelector(".ml-danger"), cancel = removal?.querySelector("[data-cancel]");
        const failure = removal?.querySelector("[role=alert]");
        const progress = find("[data-delete-progress]");
        const selection = find(".ml-export-selection"), all = find("[data-select-exports]");
        const clearSelection = find("[data-clear-selection]"), deleteSelected = find("[data-delete-selected]");
        const downloadSelected = find("[data-download-selected]"), downloadStatus = find("[data-download-status]");
        const mergeSelected = find("[data-merge-selected]"), mergeDialog = dialog("merge-pdfs");
        const mergeList = find("[data-merge-order]"), mergeDownload = find("[data-merge-download]");
        const mergeStatus = find("[data-merge-status]");
        const mergeForm = find(".ml-merge-save"), mergeName = find("#mergedPdfName");
        const renameDialog = dialog("rename-pdf"), renameName = find("#renamePdfName");
        const renameError = renameDialog?.querySelector("[role=alert]");
        const renameSelected = find("[data-rename-selected]"), renameStart = find("[data-number-start]");
        const renameList = find("[data-rename-order]"), renameStatus = find("[data-rename-status]");
        const historyButtons = root.querySelectorAll("[data-rename-history]"), historyDialog = dialog("rename-history");
        const historyLog = find("[data-rename-log]"), timeline = find("[data-rename-timeline]");
        const batches = find("[data-rename-batches]"), review = find("[data-rename-review]");
        const historyTitle = find("#renameHistoryTitle"), historyNote = find("#renameHistoryNote");
        const historyBack = find("[data-rename-back]");
        const restoreNames = find("[data-restore-names]"), historyError = historyDialog?.querySelector("[role=alert]");
        let steps = {}, renameStep = null;
        const pdfTitle = input => input.value.trim().replace(/(?:\.pdf)+$/i, "").trim();
        const selected = new Set();
        let preparing = null, mergeRows = [];
        let matches = new Set();
        const pdfCount = n => n + (n === 1 ? " PDF" : " PDFs");
        function updateSelection() {
            if (!selection) return;
            const visible = [...selected].filter(row => matches.has(row)).length;
            const hidden = selected.size - visible;
            selection.hidden = !rows.some(row => row.download);
            all.disabled = matches.size === 0;
            all.checked = visible > 0 && visible === matches.size;
            all.indeterminate = visible > 0 && visible < matches.size;
            all.nextElementSibling.textContent = clear.hidden ? "Select all" : "Select all results";
            find("[data-selected-count]").textContent = selected.size ?
                selected.size + " selected" + (hidden ? " · " + hidden + " hidden by filters" : "") : "";
            clearSelection.hidden = !selected.size;
            deleteSelected.disabled = !!preparing || !selected.size || [...selected].some(row => !row.delete);
            downloadSelected.disabled = !!preparing || !selected.size;
            mergeSelected.disabled = !!preparing || selected.size < 2;
            if (renameSelected) renameSelected.disabled = !!preparing || selected.size < 2 ||
                [...selected].some(row => !row.rename);
            if (historyLog) historyLog.disabled = !!preparing;
            for (const button of historyButtons) {
                button.hidden = !steps[button.dataset.renameHistory];
                button.disabled = !!preparing;
            }
        }
        function selectRows(targets, checked) {
            if (!preparing) downloadStatus.textContent = "";
            for (const row of targets) {
                if (checked) selected.add(row);
                else selected.delete(row);
                const box = row.node?.querySelector(".ml-export-check input");
                if (box) box.checked = checked;
            }
            updateSelection();
        }
        if (selection) {
            all.onchange = () => selectRows(matches, all.checked);
            clearSelection.onclick = () => {
                selectRows([...selected], false);
                if (all.disabled) search.focus();
                else all.focus();
            };
            deleteSelected.onclick = () => confirmRemoval([...selected]);
            if (renameSelected) renameSelected.onclick = () => openRename([...selected]);
            if (historyLog) historyLog.onclick = () => openRenameLog();
            for (const button of historyButtons) {
                button.onclick = () => previewRenameStep(button.dataset.renameHistory);
            }
            if (historyDialog) {
                historyBack.onclick = () => renameStep.fromHistory ? openRenameLog() : historyDialog.close();
                restoreNames.onclick = applyRenameStep;
            }
            downloadSelected.onclick = () => downloadSelection([...selected].map(row => ({...row})));
            mergeSelected.onclick = () => {
                mergeRows = [...selected];
                mergeForm?.reset();
                const hidden = mergeRows.filter(row => !matches.has(row)).length;
                find("#mergePdfsTitle").textContent = "Merge " + pdfCount(mergeRows.length);
                mergeStatus.classList.remove("ml-download-error");
                mergeStatus.textContent = hidden ? "Includes " + pdfCount(hidden) + " hidden by filters." : "";
                renderPdfOrder(mergeList, mergeRows, mergeStatus);
                mergeDialog.showModal();
                mergeList.scrollTop = 0;
            };
            mergeDownload.onclick = () => downloadSelection(mergeRows, true);
            if (mergeForm) mergeForm.onsubmit = saveMerge;
            mergeDialog.onclose = () => {
                preparing?.abort();
                mergeRows = [];
                mergeList.replaceChildren();
            };
        }
        async function saveMerge(event) {
            event.preventDefault();
            if (preparing || mergeRows.length < 2) return;
            const name = pdfTitle(mergeName);
            if (!name || name.length > 100) {
                mergeStatus.classList.add("ml-download-error");
                mergeStatus.textContent = "Enter a PDF name of up to 100 characters.";
                mergeName.focus();
                return;
            }
            const sources = mergeRows.map(({id, revision}) => ({id, revision}));
            // The server may have committed the file even if the connection is
            // interrupted. Keep the dialog open until the save is acknowledged.
            preparing = new AbortController();
            const controls = mergeDialog.querySelectorAll("button:enabled, input:enabled");
            for (const control of controls) control.disabled = true;
            mergeDialog.oncancel = e => e.preventDefault();
            mergeStatus.classList.remove("ml-download-error");
            mergeStatus.textContent = "Saving merged PDF…";
            updateSelection();
            try {
                const response = await fetch(mergeForm.action, {
                    method:"POST", headers:{"Content-Type":"application/json", Accept:"application/json"},
                    body:JSON.stringify({name, sources})
                });
                const result = await response.json();
                if (!response.ok || !result.ok) {
                    mergeStatus.classList.add("ml-download-error");
                    mergeStatus.textContent = result.error || "Couldn’t save the PDF. Please try again.";
                    return;
                }
                const row = result.export;
                row.search = searchText(row);
                rows.unshift(row);
                selectRows([...selected], false);
                if (status.value === "linked") status.value = "";
                if (!row.search.includes(normalize(search.value))) search.value = "";
                render(true);
                const open = link("Open PDF", row.href);
                open.target = "_blank";
                open.rel = "noopener noreferrer";
                downloadStatus.classList.remove("ml-download-error");
                downloadStatus.replaceChildren("Saved “" + row.filename + "” · " + result.pages + " pages. ", open);
                mergeDialog.close();
                open.focus({preventScroll:true});
            } catch {
                mergeStatus.classList.add("ml-download-error");
                mergeStatus.textContent = "Couldn’t confirm the save. Refresh the library before trying again.";
            } finally {
                preparing = null;
                mergeDialog.oncancel = null;
                for (const control of controls) control.disabled = false;
                updateSelection();
                if (mergeDialog.open) mergeName.focus();
            }
        }
        function renderPdfOrder(list, targets, feedback) {
            const template = find("[data-order-row]").content.firstElementChild;
            list.replaceChildren(...targets.map((row, index) => {
                const item = template.cloneNode(true);
                const image = row.node?.querySelector(".ml-cover img");
                const pages = row.node?.querySelector(".ml-pages")?.textContent;
                if (image) item.prepend(image.cloneNode());
                const original = item.querySelector("small");
                if (list === renameList) {
                    original.textContent = cardLabel(row);
                    original.title = row.filename;
                } else {
                    item.querySelector("strong").textContent = menuLabel(row);
                    original.textContent = [pages, row.filename].filter(Boolean).join(" · ");
                }
                for (const button of item.querySelectorAll("[data-move]")) {
                    const next = index + Number(button.dataset.move);
                    button.disabled = next < 0 || next >= targets.length;
                    button.setAttribute("aria-label", button.title + " · " + menuLabel(row));
                    button.onclick = () => {
                        [targets[index], targets[next]] = [targets[next], row];
                        renderPdfOrder(list, targets, feedback);
                        const moved = list.children[next];
                        const same = moved.querySelector('[data-move="' + button.dataset.move + '"]');
                        (same.disabled ? moved.querySelector("button:enabled") : same).focus();
                        feedback.classList.remove("ml-download-error");
                        feedback.textContent = menuLabel(row) + " moved to position " + (next + 1) + ".";
                    };
                }
                return item;
            }));
            if (list === renameList) previewNames();
        }
        async function downloadSelection(targets, merging = false) {
            if (preparing || targets.length < (merging ? 2 : 1)) return;
            const controller = new AbortController();
            preparing = controller;
            const feedback = merging ? mergeStatus : downloadStatus;
            const controls = merging ? [mergeDownload, ...mergeDialog.querySelectorAll(
                "[data-move]:enabled, .ml-merge-save input, .ml-merge-save button")] : [];
            for (const button of controls) button.disabled = true;
            updateSelection();
            feedback.classList.remove("ml-download-error");
            feedback.textContent = "Checking the selected PDFs…";
            try {
                const [{downloadExports}, data] = await Promise.all([
                    import(downloadSelected.dataset.downloadSelected), request(root, null, controller.signal)
                ]);
                if (controller.signal.aborted) return;
                const current = new Map(data.exports.map(row => [row.id, row.revision]));
                if (targets.some(row => current.get(row.id) !== row.revision)) {
                    feedback.classList.add("ml-download-error");
                    feedback.textContent = "A selected PDF changed or is unavailable. Refresh the library and select again.";
                    return;
                }
                const pages = await downloadExports(targets, text => { feedback.textContent = text; },
                    controller.signal, merging ? mergeSelected.dataset.mergeSelected : null);
                if (merging) mergeDialog.close();
                downloadStatus.classList.remove("ml-download-error");
                downloadStatus.textContent = merging ?
                    "Merged PDF download started · " + pages + " pages." :
                    "ZIP download started for " + pdfCount(targets.length) + ".";
            } catch (error) {
                if (controller.signal.aborted) return;
                feedback.classList.add("ml-download-error");
                feedback.textContent = error.userMessage || "Couldn’t prepare the download. Check your connection and try again.";
            } finally {
                preparing = null;
                for (const button of controls) button.disabled = false;
                updateSelection();
                if (merging && !mergeDialog.open) mergeSelected.focus({preventScroll:true});
            }
        }
        if (cancel) cancel.onclick = () => removal.close();
        const previews = menuPreviews(root, dialog, signal, () => rows);
        const collection = cookbookCollection(grid, key, card, () => { reset(); render(); });
        const date = new Intl.DateTimeFormat(undefined, {dateStyle:"medium", timeStyle:"medium"});
        const collator = new Intl.Collator(undefined, {numeric:true, sensitivity:"base"});
        let rows;
        status.value = state.status || "";
        order.value = state.order || "recent";
        function labelCard(item, row) {
            const get = selector => item.querySelector(selector);
            const label = cardLabel(row);
            get("h3").textContent = row.name;
            get(".ml-restaurant").textContent = row.restaurant === row.name ? "" : row.restaurant;
            get(".ml-link").setAttribute("aria-label", "Open PDF in new tab · " + label);
            get(".ml-download").setAttribute("aria-label", "Download " + label);
            get(".ml-preview").setAttribute("aria-label", "Preview " + label);
            get(".ml-export-check input")?.setAttribute("aria-label", "Select " + label + " · " + row.filename);
            get(".ml-rename-pdf")?.setAttribute("aria-label", "Rename PDF · " + label);
            get(".ml-delete-pdf")?.setAttribute("aria-label", "Delete PDF · " + label);
        }
        function card(row) {
            const item = find(".ml-template").content.firstElementChild.cloneNode(true);
            const get = selector => item.querySelector(selector);
            item.dataset.row = row.id;
            labelCard(item, row);
            get(".ml-link").href = row.href;
            get(".ml-version").textContent = row.versionName;
            if (row.created) {
                const time = get("time");
                time.dateTime = new Date(row.created).toISOString();
                time.textContent = date.format(row.created);
                time.hidden = false;
            }
            get(".ml-unlinked").hidden = row.linked;
            if (row.size) get(".ml-size").textContent = row.size >= 1048576 ?
                (row.size / 1048576).toFixed(1) + " MB" : Math.ceil(row.size / 1024) + " KB";
            get(".ml-download").href = row.download;
            if (row.download) {
                const box = get(".ml-export-check input");
                if (box) {
                    box.parentElement.hidden = false;
                    box.checked = selected.has(row);
                    box.onchange = () => selectRows([row], box.checked);
                }
            }
            if (row.rename && renameDialog) {
                const rename = get(".ml-rename-pdf");
                rename.hidden = false;
                rename.onclick = () => openRename([row]);
            }
            if (row.delete && removal) {
                const remove = get(".ml-delete-pdf");
                remove.hidden = false;
                remove.onclick = () => confirmRemoval([row]);
            }
            previews.watch(get(".ml-cover"), row);
            return item;
        }
        function numberWidth(start, count) {
            return Math.max(2, String(start + count - 1).length);
        }
        function previewNames() {
            const base = pdfTitle(renameName).normalize() || "PDF name";
            const start = renameStart.valueAsNumber;
            const width = numberWidth(start, renameList.children.length);
            const valid = renameStart.validity.valid;
            renameList.querySelectorAll("strong").forEach((label, i) => {
                label.textContent = valid ? base + " " + String(start + i).padStart(width, "0") + ".pdf" : "—";
            });
        }
        function openRename(targets) {
            const bulk = targets.length > 1;
            const form = renameDialog.querySelector("form");
            renameDialog.classList.toggle("ml-numbered", bulk);
            find("#renamePdfTitle").textContent = bulk ? "Rename " + pdfCount(targets.length) : "Rename PDF";
            renameName.value = bulk ? "" : targets[0].name.replace(/\.pdf$/i, "");
            renameError.hidden = true;
            renameStart.value = "1";
            renameStart.disabled = renameStart.parentElement.hidden = !bulk;
            find(".ml-rename-preview").hidden = !bulk;
            form.querySelector("[type=submit]").textContent = bulk ? "Save names" : "Save name";
            find("#renamePdfNote").textContent = bulk ?
                "New names apply to the library and future downloads. Your menus stay the same." :
                "The new name will appear in your library and future downloads. Your menus stay the same.";
            if (bulk) {
                const hidden = targets.filter(row => !matches.has(row)).length;
                const note = find("[data-rename-hidden]");
                note.hidden = !hidden;
                note.textContent = "Includes " + pdfCount(hidden) + " hidden by filters.";
                renameStatus.textContent = "";
                renderPdfOrder(renameList, targets, renameStatus);
            }
            form.oninput = () => {
                renameError.hidden = true;
                if (bulk) previewNames();
            };
            form.onsubmit = event => saveRename(event, targets);
            renameDialog.onclose = () => {
                form.onsubmit = form.oninput = null;
                renameList.replaceChildren();
            };
            renameDialog.showModal();
            renameList.scrollTop = 0;
            renameName.select();
        }
        async function saveRename(event, targets) {
            event.preventDefault();
            if (renameName.disabled) return;
            const bulk = targets.length > 1;
            const first = targets[0], name = pdfTitle(renameName).normalize();
            const start = renameStart.valueAsNumber;
            function showError(text) {
                renameError.textContent = text;
                renameError.hidden = false;
            }
            const limit = bulk ? 99 - numberWidth(start, targets.length) : 100;
            if (!name || [...name].length > limit) {
                showError("Enter a PDF name of up to " + limit + " characters.");
                renameName.focus();
                return;
            }
            const url = bulk ? renameSelected.dataset.renameSelected : first.rename;
            const payload = bulk ? {name, start, sources:targets.map(({id, revision}) => ({id, revision}))} :
                {name, revision:first.revision};
            const controls = renameDialog.querySelectorAll("button:enabled, input:enabled");
            const submit = renameDialog.querySelector("[type=submit]");
            for (const control of controls) control.disabled = true;
            renameDialog.oncancel = e => e.preventDefault();
            renameError.hidden = true;
            submit.textContent = "Saving…";
            try {
                const response = await fetch(url, {
                    method:"PATCH", headers:{"Content-Type":"application/json", Accept:"application/json"},
                    body:JSON.stringify(payload)
                });
                if (response.status === 401 || response.status === 403 || response.redirected) {
                    showError("Refresh the library to check your account before continuing.");
                    return;
                }
                const result = await response.json();
                if (!response.ok || !result.ok) {
                    showError(result.error || "Couldn’t save the new names. Please try again.");
                    return;
                }
                setRenameSteps(result);
                applyNames(bulk ? result.exports : [result.export]);
                if (!preparing) {
                    downloadStatus.classList.remove("ml-download-error");
                    downloadStatus.textContent = bulk ? "Renamed " + pdfCount(targets.length) + "." :
                        "Renamed to “" + first.filename + "”.";
                }
                renameDialog.close();
                if (bulk) renameSelected.focus({preventScroll:true});
                else if (first.node.isConnected) first.node.querySelector(".ml-rename-pdf").focus();
                else search.focus({preventScroll:true});
            } catch {
                showError("Couldn’t confirm the new name. Refresh the library before trying again.");
            } finally {
                renameDialog.oncancel = null;
                submit.textContent = bulk ? "Save names" : "Save name";
                for (const control of controls) control.disabled = false;
                if (renameDialog.open) renameName.focus();
            }
        }
        function applyNames(updates) {
            // Selection and preview caches both use the row object as their key.
            const byId = new Map(updates.map(row => [row.id, row]));
            const query = normalize(search.value);
            for (const row of rows) {
                if (!byId.has(row.id)) continue;
                Object.assign(row, byId.get(row.id));
                row.search = searchText(row);
                if (row.node) labelCard(row.node, row);
                if (matches.has(row) && !row.search.includes(query)) search.value = "";
            }
            render();
        }
        function setRenameSteps({undo, redo}) {
            steps = {undo, redo};
        }
        async function openRenameLog(message = "") {
            if (preparing) return;
            const feedback = timeline.querySelector("[role=status]");
            timeline.hidden = false;
            review.hidden = true;
            find("[data-rename-changes]").replaceChildren();
            historyTitle.textContent = "Bulk rename history";
            historyNote.textContent = "Choose how many renames to undo or redo. You can review the names before saving.";
            feedback.textContent = "Loading history…";
            batches.replaceChildren();
            if (!historyDialog.open) historyDialog.showModal();
            else historyDialog.querySelector("[data-close]").focus();
            try {
                const response = await fetch(historyLog.dataset.renameLog, {cache:"no-store", headers:{Accept:"application/json"}});
                if (!response.ok || response.redirected) throw new Error();
                const data = await response.json();
                if (!historyDialog.open || timeline.hidden) return;
                for (const action of ["undo", "redo"]) {
                    if (data[action]?.id !== steps[action]?.id) {
                        feedback.textContent = "The library changed. Refresh it to see the latest renames.";
                        return;
                    }
                }
                feedback.textContent = data.unavailable ?
                    "Some steps are unavailable because a PDF changed or is missing." : message;
                if (!data.undo && !data.redo) {
                    historyNote.textContent = data.unavailable ? "" :
                        "No bulk renames yet. Select two or more PDFs and choose Rename selected.";
                    return;
                }
                for (const action of ["undo", "redo"]) {
                    if (!data[action]) continue;
                    const history = data[action].steps;
                    const section = node("section"), list = node("ol");
                    const verb = action === "undo" ? "Undo" : "Redo";
                    section.append(node("h4", (action === "undo" ? "Applied" : "Undone") + " · " + history.length), list);
                    for (const [index, batch] of history.entries()) {
                        const item = node("li"), text = node("div");
                        const stamp = batch.created ? dateTime.format(new Date(batch.created)) : "";
                        text.append(node("strong", batch.label),
                            node("small", [pdfCount(batch.items.length), stamp].filter(Boolean).join(" · ")));
                        const button = node("button", verb + (index ? " " + (index + 1) : ""));
                        button.type = "button";
                        button.setAttribute("aria-label", verb + " " + (index + 1) +
                            (index ? " renames through " : " rename for ") + batch.label);
                        button.onclick = () => previewRenameStep(action, history.slice(0, index + 1));
                        item.append(text, button);
                        list.append(item);
                    }
                    batches.append(section);
                }
                batches.scrollTop = 0;
            } catch {
                feedback.textContent = "Couldn’t load rename history. Close this window and try again.";
            }
        }
        function previewRenameStep(action, range = null) {
            const head = steps[action];
            if (!head || preparing) return;
            const redo = action === "redo", count = range?.length || 1;
            const verb = redo ? "Redo" : "Undo";
            const targets = new Map();
            // Overlapping batches can rename the same PDF several times. Preview
            // only the final name the server will save for each affected file.
            for (const batch of range || [head]) {
                for (const item of batch.items) targets.set(item.id, item);
            }
            const byId = new Map(rows.map(row => [row.id, row]));
            if ([...targets.keys()].some(id => !byId.has(id))) {
                downloadStatus.textContent = "The library changed. Refresh it to see the latest renames.";
                historyDialog.close();
                return;
            }
            const hidden = [...targets.keys()].filter(id => !matches.has(byId.get(id))).length;
            const payload = {id:head.id};
            if (count > 1) payload.through = range[count - 1].id;
            renameStep = {url:head.url, payload, redo, count, fromHistory:!!range};
            timeline.hidden = true;
            batches.replaceChildren();
            review.hidden = false;
            historyTitle.textContent = verb + (count > 1 ? " " + count + " bulk renames" : " last bulk rename");
            historyNote.textContent =
                (redo ? "Reapply the numbered names to " : "Restore the previous names for ") +
                pdfCount(targets.size) + " in your library and future downloads? " +
                (hidden ? "Includes " + pdfCount(hidden) + " hidden by filters. " : "") + "Your menus stay the same.";
            historyBack.textContent = range ? "Back" : "Cancel";
            restoreNames.textContent = count > 1 ? verb + " " + count + " renames" : redo ? "Redo rename" : "Restore names";
            const list = find("[data-rename-changes]");
            list.replaceChildren(...[...targets.values()].map(target => {
                const row = byId.get(target.id);
                const item = node("li"), text = node("div", null, "ml-order-file");
                const image = row.node?.querySelector(".ml-cover img");
                if (image) item.append(image.cloneNode());
                text.append(node("small", row.name), node("strong", target.name));
                item.append(text);
                return item;
            }));
            historyError.hidden = true;
            if (!historyDialog.open) historyDialog.showModal();
            else historyBack.focus();
            list.scrollTop = 0;
        }
        async function applyRenameStep() {
            if (restoreNames.disabled || !renameStep) return;
            const {redo, count, fromHistory, url, payload} = renameStep;
            const label = restoreNames.textContent;
            const controls = historyDialog.querySelectorAll("button:enabled");
            for (const button of controls) button.disabled = true;
            historyDialog.oncancel = event => event.preventDefault();
            historyError.hidden = true;
            restoreNames.textContent = redo ? "Renaming…" : "Restoring…";
            try {
                const response = await fetch(url, {
                    method:"POST", headers:{"Content-Type":"application/json", Accept:"application/json"},
                    body:JSON.stringify(payload)
                });
                const result = await response.json();
                if (!response.ok || !result.ok) {
                    historyError.textContent = result.error || "Couldn’t apply the names. Refresh the library.";
                    historyError.hidden = false;
                    return;
                }
                setRenameSteps(result);
                applyNames(result.exports);
                downloadStatus.classList.remove("ml-download-error");
                const summary = count > 1 ? (redo ? "Redid " : "Undid ") + count + " renames for " :
                    (redo ? "Reapplied numbered names to " : "Restored previous names for ");
                downloadStatus.textContent = summary + pdfCount(result.exports.length) + ".";
                if (fromHistory) openRenameLog(downloadStatus.textContent);
                else {
                    historyDialog.close();
                    const next = find(redo ? '[data-rename-history="undo"]' : '[data-rename-history="redo"]');
                    (next.hidden ? search : next).focus({preventScroll:true});
                }
            } catch {
                historyError.textContent = "Couldn’t confirm the names. Refresh the library before trying again.";
                historyError.hidden = false;
            } finally {
                historyDialog.oncancel = null;
                restoreNames.textContent = label;
                for (const button of controls) button.disabled = false;
            }
        }
        function confirmRemoval(targets, errors = new Map()) {
            if (!targets.length) return;
            const single = targets.length === 1;
            const name = single ? "this PDF" : pdfCount(targets.length);
            const list = find("#deletePdfTarget");
            find("#deletePdfTitle").textContent = "Permanently delete " + name + "?";
            list.replaceChildren(...targets.map(row => {
                const entry = node("li");
                entry.append(node("strong", menuLabel(row)));
                if (row.created) entry.append(node("span", date.format(row.created)));
                entry.append(node("small", row.filename));
                if (errors.has(row)) entry.append(node("span", errors.get(row), "ml-delete-error"));
                return entry;
            }));
            list.scrollTop = 0;
            list.tabIndex = single ? -1 : 0;
            const hidden = targets.filter(row => !matches.has(row)).length;
            find("#deletePdfWarning").textContent =
                (hidden ? hidden + (hidden === 1 ? " selection is" : " selections are") + " hidden by filters. " : "") +
                (single ? "This PDF and its history entries" : "These PDFs and their history entries") +
                " will be deleted. " + (targets.some(row => row.uploaded) ?
                    "Uploaded copies will also be deleted unless they’re shared. " : "") +
                "Your menus, other exports and downloaded copies will stay. This can’t be undone.";
            failure.hidden = !errors.size;
            progress.hidden = true;
            confirm.textContent = "Delete " + (single ? "PDF" : pdfCount(targets.length)) + " permanently";
            confirm.onclick = () => removePdfs(targets);
            if (!removal.open) removal.showModal();
        }
        async function removePdfs(targets) {
            if (confirm.disabled) return;
            const controls = removal.querySelectorAll("button");
            for (const button of controls) button.disabled = true;
            removal.oncancel = event => event.preventDefault();
            removal.setAttribute("aria-busy", "true");
            confirm.textContent = "Deleting…";
            failure.hidden = true;
            const deleted = new Set(), errors = new Map();
            let shared = false;
            try {
                // The server locks the workspace per deletion. Keep one request in flight
                // and submit only the exact revisions reviewed in this dialog.
                for (const [index, row] of targets.entries()) {
                    progress.hidden = targets.length === 1;
                    progress.textContent = "Deleting PDF " + (index + 1) + " of " + targets.length + "…";
                    try {
                        const response = await fetch(row.delete, {
                            method:"DELETE", headers:{"Content-Type":"application/json", Accept:"application/json"},
                            body:JSON.stringify({confirmed:true, revision:row.revision}),
                        });
                        if (response.status === 401 || response.status === 403 || response.redirected) {
                            errors.set(row, "Refresh the library to check your account before continuing.");
                            break;
                        }
                        const result = await response.json();
                        if (!response.ok || !result.ok) {
                            errors.set(row, result.error || "Couldn’t delete this PDF. Try again.");
                            continue;
                        }
                        deleted.add(row);
                        setRenameSteps(result);
                        shared ||= result.shared;
                    } catch {
                        errors.set(row, "Couldn’t verify deletion. Refresh the library and check this PDF.");
                        break;
                    }
                }
            } finally {
                removal.removeAttribute("aria-busy");
                removal.oncancel = null;
                for (const button of controls) button.disabled = false;
                progress.hidden = true;
            }
            for (const row of deleted) {
                previews.forget(row.node?.querySelector(".ml-cover"));
                selected.delete(row);
            }
            rows = rows.filter(row => !deleted.has(row));
            if (!preparing) downloadStatus.textContent = "";
            render();
            const summary = "Deleted " + (errors.size ? deleted.size + " of " + pdfCount(targets.length) :
                targets.length === 1 ? menuLabel(targets[0]) : pdfCount(deleted.size)) +
                (shared ? ". Shared uploads were kept." : "");
            find(".ml-sub strong").textContent = summary;
            if (errors.size) {
                failure.textContent = summary + ". Review the remaining files before trying again.";
                confirmRemoval(targets.filter(row => !deleted.has(row)), errors);
                cancel.focus();
                return;
            }
            removal.close();
            search.focus({preventScroll:true});
        }
        function render(restart = false) {
            if (!rows) return;
            if (restart) reset();
            const text = normalize(search.value);
            const shown = rows.filter(row => (!status.value || row.linked === (status.value === "linked"))
                && (!text || row.search.includes(text)));
            if (order.value === "oldest") shown.reverse();
            if (order.value === "name") shown.sort((a, b) => collator.compare(a.name, b.name));
            clear.hidden = !text && !status.value;
            matches = new Set(shown.filter(row => row.download));
            updateSelection();
            find(".ml-count").textContent = rows.length;
            find(".ml-count").hidden = false;
            find(".ml-sub strong").textContent = clear.hidden ? "All exports" : shown.length + " of " + rows.length + " PDFs";
            message.hidden = !!shown.length;
            message.querySelector("button").hidden = true;
            message.querySelector("p").textContent = rows.length ? "No matching PDFs." :
                "No exported PDFs yet. Open a menu and export it as a PDF to save it here.";
            collection.render(shown, restart, false, restart ? null : restore);
            Object.assign(state, {query:search.value, status:status.value, order:order.value});
            save();
        }
        function searchText(row) {
            return normalize([row.name, row.versionName, row.restaurant, row.book].join(" "));
        }
        async function load() {
            try {
                const data = await request(root);
                for (const row of rows || []) previews.forget(row.node?.querySelector(".ml-cover"));
                selected.clear();
                if (removal?.open) removal.close();
                if (renameDialog?.open) renameDialog.close();
                if (historyDialog?.open) historyDialog.close();
                if (mergeDialog?.open) mergeDialog.close();
                setRenameSteps(data);
                rows = data.exports;
                for (const row of rows) row.search = searchText(row);
                render();
            } catch {
                grid.setAttribute("aria-busy", "false");
                message.hidden = message.querySelector("button").hidden = false;
                message.querySelector("p").textContent = "Couldn’t load exported PDFs.";
            }
        }
        search.oninput = order.onchange = status.onchange = () => render(true);
        clear.onclick = () => { search.value = status.value = ""; render(true); search.focus(); };
        message.querySelector("button").onclick = load;
        window.addEventListener("pageshow", event => { if (event.persisted) load(); });
        load();
    }

    function history(root) {
        const details = root.querySelector("details");
        const grid = root.querySelector(".ml-logs");
        const message = root.querySelector(".ml-message");
        const retry = message.querySelector("button");
        const collection = cookbookCollection(grid, scope + "history", card, () => {
            collection.render(rows);
            details.scrollIntoView();
        }, scope + root.dataset.source);
        const host = root.querySelector(".ml-log-tools");
        collection.display(host, () => {});
        host.hidden = true;
        let rows, pending = false;
        function card(row) {
            const article = node("article");
            article.append(node("h3", row.pdf_title || "Menu PDF"));
            article.append(node("p",[row.restaurant_name,row.menu_title,row.source_type,row.generated_at,
                row.status || "generated",row.page_count && row.page_count + " pages",
                row.file_size_bytes && row.file_size_bytes + " bytes",row.generated_by_model].filter(Boolean).join(" · ")));
            for (const path of [row.local,row.cloudflare_pdf_path]) if (path) article.append(node("code",path));
            const actions = node("div",null,"ml-dish-actions");
            if (row.actions.view) actions.append(link("View PDF",row.actions.view));
            if (row.cloud) actions.append(link("Open Cloudflare PDF",row.cloud));
            for (const a of actions.children) {a.target = "_blank"; a.rel = "noopener noreferrer";}
            actions.append(link("Open Menu Page",row.menu));
            for (const [name,title] of [["reupload","Re-upload"],["regenerate","Regenerate PDF"],["delete","Delete Log Entry"]]) {
                const form = node("form");
                form.action = row.actions[name];
                form.method = "POST";
                form.append(node("button",title));
                if (name === "delete") form.onsubmit = () => confirm("Delete this PDF log entry?");
                actions.append(form);
            }
            article.append(actions);
            return article;
        }
        async function load() {
            if (!details.open || pending || rows) return;
            pending = true;
            try {
                rows = (await request(root)).logs;
                message.hidden = !!rows.length;
                host.hidden = !rows.length;
                retry.hidden = true;
                message.querySelector("p").textContent = "No menu PDFs logged yet.";
                collection.render(rows);
            } catch {
                message.querySelector("p").textContent = "Couldn’t load PDF history.";
                retry.hidden = false;
            } finally { pending = false; }
        }
        function reveal() {
            if (location.hash !== "#pdf-history") return;
            details.open = true;
            requestAnimationFrame(() => root.scrollIntoView());
        }
        window.addEventListener("hashchange",reveal);
        reveal();
        details.ontoggle = retry.onclick = load;
        window.addEventListener("pageshow", event => {
            if (event.persisted) { rows = null; load(); }
        });
        load();
    }
    const index = document.querySelector("[data-menus]");
    const exports = document.querySelector("[data-exports]");
    if (exports) exportedPdfs(exports);
    window.createMenuLibrary = library;
    if (index) window.menuLibrary = library(index);
    const menu = document.querySelector("[data-dishes]");
    if (menu) dishes(menu);
    const logs = document.querySelector(".ml[data-history]");
    if (logs) history(logs);
})();
