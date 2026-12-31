(() => {
    "use strict";
    const scope = "menus:" + recipeFavoriteSyncScope() + ":";
    const normalize = text => text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().trim();
    const count = n => n + (n === 1 ? " item" : " items");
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
    async function request(root, initial) {
        const response = await initial || await fetch(root.dataset.source, {
            cache:"no-store", headers:{Accept:"application/json"}
        });
        if (!response.ok || response.redirected) throw new Error("Menu request failed");
        return response.json();
    }

    function controls(root, key) {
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
        scroller.addEventListener("scroll", updateTop, {passive:true});
        window.addEventListener("resize", updateTop);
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
        });
        function restore() {
            if (root.closest("[hidden]")) return;
            const card = state.anchor && find('[data-row="' + CSS.escape(state.anchor.id) + '"]');
            if (card?.getClientRects().length) {
                scroller.scrollTop += card.getBoundingClientRect().top - state.anchor.top;
            } else if (state.y) scroller.scrollTop = state.y;
        }
        return {find, state, save, reset, restore, search, dialog, scroller};
    }

    function library(root) {
        const key = scope + "library";
        const {find, state, save, reset, restore, search, dialog} = controls(root, key);
        const grid = find(".ml-books");
        const template = find(".ml-template");
        const filters = find("[data-dialog=filter] form");
        const layout = find("[data-layout]");
        const message = find(".ml-message");
        const sort = dialog("sort");
        const collator = new Intl.Collator(undefined, {numeric:true, sensitivity:"base"});
        const orders = {
            original:["Collection order", null],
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

        function card(row) {
            const item = template.content.firstElementChild.cloneNode(true);
            const get = s => item.querySelector(s);
            item.dataset.row = row.href;
            get("a").href = row.href;
            get("h3").textContent = row.name;
            get(".ml-restaurant").textContent = row.restaurant === row.name ? "" : row.restaurant;
            get(".ml-book").textContent = row.book ? "Cookbook · " + row.book : "No cookbook";
            get(".ml-items").textContent = count(row.count);
            get(".ml-source").textContent = row.source;
            get(".ml-pdfs").textContent = row.pdfs + (row.pdfs === 1 ? " PDF" : " PDFs");
            const photo = cookbookImage(row, "(max-width:599px) 46vw, (max-width:900px) 31vw, 270px");
            if (photo) get(".ml-cover").append(photo);
            const more = get(".ml-more");
            more.setAttribute("aria-label", "Actions for " + row.name);
            more.onclick = () => {
                const panel = dialog("actions");
                panel.querySelector("h3").textContent = row.name;
                const links = panel.querySelector(".ml-links");
                links.replaceChildren(link("Open menu", row.href), link(row.fromBook ? "Build menu from cookbook" : "Edit menu", row.edit));
                if (!row.fromBook) links.append(link("Menu PDF Log", row.href + "#pdf-history"));
                panel.showModal();
            };
            return item;
        }

        function options() {
            for (const field of ["book","restaurant","source"]) {
                const select = filters.elements[field];
                const values = [...new Set(rows.map(row => row[field]).filter(Boolean))].sort(collator.compare);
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
            const shown = rows.filter(row => (!text || row.index.includes(text)) &&
                (!state.pdfs || (row.pdfs > 0) === (state.pdfs === "yes")) &&
                ["restaurant","book","source"].every(k => !state[k] || state[k] === row[k]));
            const order = state.order || "original";
            if (orders[order]?.[1]) shown.sort(orders[order][1]);
            for (const btn of sort.querySelectorAll("[data-sort]")) {
                btn.setAttribute("aria-pressed", String(btn.dataset.sort === order));
            }
            const filtered = !!(state.pdfs || state.book || state.source || state.restaurant);
            find("[data-open=filter]").classList.toggle("ml-active", filtered);
            find("[data-clear]").hidden = !filtered && !text;
            find(".ml-count").textContent = rows.length;
            find(".ml-count").hidden = false;
            find(".ml-sub strong").textContent = filtered || text ? shown.length + " of " + rows.length + " menus" : "All menus";
            message.hidden = !!shown.length;
            find(".ml-message button").hidden = true;
            find(".ml-message p").textContent = rows.length ? "No matching menus." : "No menus yet. Import a menu or build one from a cookbook.";
            collection.render(shown, restart, false, returning ? restore : null);
            save();
        }
        search.oninput = () => {state.query = search.value; render(true);};
        filters.onsubmit = event => {
            event.preventDefault();
            Object.assign(state, Object.fromEntries(new FormData(filters)));
            dialog("filter").close();
            render(true);
        };
        find("[data-clear]").onclick = () => {
            for (const field of ["book","restaurant","source","pdfs","query"]) delete state[field];
            search.value = "";
            render(true);
            search.focus();
        };
        async function load(returning) {
            if (loaded && returning) restore();
            const initial = window.initialMenus;
            delete window.initialMenus;
            try {
                const {menus} = await request(root, initial);
                const next = JSON.stringify(menus);
                if (next === snapshot) { message.hidden = !!grid.childElementCount; return; }
                const prior = new Map(rows.map(row => [row.href, row]));
                rows = menus.map(row => {
                    row.index = normalize([row.name,row.book,row.restaurant,...row.items].join(" "));
                    delete row.items;
                    for (const field of ["created","updated"]) row[field] = Date.parse(row[field]) || 0;
                    const previous = prior.get(row.href);
                    if (previous && previous.signature === JSON.stringify(row)) return previous;
                    row.signature = JSON.stringify(row);
                    return row;
                });
                const first = !loaded;
                loaded = true;
                options();
                render(false,first);
                snapshot = next;
            } catch {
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
        window.addEventListener("pageshow", e => { if (e.persisted && !root.closest("[hidden]")) open(); });
        document.addEventListener("visibilitychange", () => {
            if (!document.hidden && !root.closest("[hidden]")) open(false);
        });
        window.menuLibrary = {open};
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
        const hideBadges = find("[data-menus-ai-inferred-toggle]");
        const badgeKey = scope + "hide-ai-inferred-badge";
        hideBadges.checked = safeStorageGet(localStorage, badgeKey) !== "0";
        hideBadges.onchange = () => safeStorageSet(localStorage, badgeKey, hideBadges.checked ? "1" : "0");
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
    if (index) library(index);
    const menu = document.querySelector("[data-dishes]");
    if (menu) dishes(menu);
    const logs = document.querySelector(".ml[data-history]");
    if (logs) history(logs);
})();
