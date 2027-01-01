// The model owns every entry. Paging and progressive rendering only affect its presentation.
(() => {
    "use strict";
    const root = document.querySelector("[data-shopping-stream]");
    if (!root) return;
    // A direct visit can paint real checkboxes before the heavier recipe
    // and shopping tools finish loading. Only dependent actions wait.
    const toolsReady = document.readyState==="loading"
        ? new Promise(resolve=>document.addEventListener("DOMContentLoaded",resolve,{once:true}))
        : Promise.resolve();
    const page = root.closest("#shoppingListsPage");
    const scroll = page.closest("[data-app-content]") || document.scrollingElement;
    const scope = "shopping:" + recipeFavoriteSyncScope() + ":current:";
    const saved = key => safeStorageGet(sessionStorage, scope + key);
    const remember = (key, value) => safeStorageSet(sessionStorage, scope + key, value);
    const find = sel => root.querySelector(sel);
    const node = (tag, cls, label) => {
        const el = document.createElement(tag);
        if (cls) el.className = cls;
        if (label != null) el.textContent = label;
        return el;
    };
    const checked = key => safeStorageGet(localStorage, "item-checked:" + key) === "1";
    const list = name => views.get(name);
    const views = new Map();
    const activeKey = scope + "active";
    let active = safeStorageGet(localStorage, activeKey) || "section";
    let data, pending, recipeLoad, editData, prices, markers, controller, epoch = 0;
    let selection;
    let amountRequest = 0, initialAmounts;
    // The drawer and this page share the current-list projection on first paint.
    // Only hand off one in-flight or just-completed read, never a previous list.
    function takeInitialAmounts() {
        const pending = initialAmounts;
        initialAmounts = null;
        if (!pending || page.hidden || performance.now()-pending.start>2500) return null;
        return pending.read.then(result=>pending.version===epoch && pending.serial===amountRequest
            ? result.groups : null, ()=>null);
    }
    let search, sort, fold, display, notices, count, restoreToken = 0;

    function notice(key, text, retry) {
        const box = find('[data-sl-notice="' + key + '"]') || node("div");
        box.dataset.slNotice = key;
        if (!text) return box.remove();
        box.textContent = text + " ";
        if (retry) {
            const button = node("button", "", "Retry");
            button.onclick = () => { box.remove(); retry(); };
            box.append(button);
        }
        notices.append(box);
    }

    async function request(view, signal) {
        const url = new URL(root.dataset.lazyUrl, location.href);
        url.searchParams.set("view", view);
        const inline = view==="index" && document.getElementById("initialShoppingIndex");
        if (inline) {
            inline.remove();
            return JSON.parse(inline.textContent);
        }
        const initial = view === "index" && window.initialShopping;
        if (initial) delete window.initialShopping;
        const response = await initial || await fetch(url, {cache:"no-store", signal});
        if (!response.ok || response.redirected) throw Error("Shopping data unavailable");
        if (view==="review-lines") {
            const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
            let buffer = "";
            try {
                for (;;) {
                    const {value,done} = await reader.read();
                    if (signal.aborted) return;
                    if (done) throw Error("Food checks interrupted");
                    const lines = (buffer+value).split("\n");
                    buffer = lines.pop();
                    for (const line of lines) {
                        const batch = JSON.parse(line);
                        if (batch===null) return;
                        Object.assign(markers,batch);
                        for (const key of Object.keys(batch)) for (const el of data.elements.get(key)||[]) {
                            food(el,key);
                            window.ShoppingTotals?.status(el.closest(".st-group"));
                        }
                    }
                }
            } finally { reader.cancel().catch(()=>{}); }
        }
        return response.json();
    }

    function init() {
        root.replaceChildren(document.getElementById("shoppingListTemplate").content.cloneNode(true));
        root.classList.remove("lazy-section-placeholder");
        root.hidden = false;
        const pantry = find(".move-bought-pantry-btn");
        if (pantry) page.querySelector(".sl-tools .view-control-row").append(pantry);
        root.dataset.lazyLoaded = "1";
        toolsReady.then(()=>{
            find(".sl-meta span").insertAdjacentHTML("afterend",window.ShoppingSelection.startButton);
            selection=window.ShoppingSelection.attach(root,{
                cards:".sl-block, .recipe-ingredient-row[data-key]",list:()=>"current",scroller:scroll,
                matches:()=>active==="recipe"?null:list(active).matches,
                mount:bar=>root.append(bar)
            });
        });
        search = find("input[type=search]");
        sort = find(".sl-filter select");
        count = find(".sl-meta span");
        fold = find("[data-fold]");
        notices = find(".sl-notices");
        display = find(".sl-display");
        for (const name of ["section","store","recipe"]) {
            const el = find(name === "recipe" ? "[data-sl-recipes]" : "#" + name + "View");
            const view = {name, el, query:saved(name+"-query") || "", order:saved(name+"-sort") || "",
                closed:new Set(JSON.parse(saved(name+"-closed") || "[]")), rows:[]};
            views.set(name, view);
            const box = name==="recipe" ? el : el.querySelector(".sl-results");
            view.results = box;
            view.collection = cookbookCollection(box, scope + name, build, () => render(view, false, true));
            view.collection.display(display, () => {});
            view.control = display.lastElementChild;
            if (name==="recipe") {
                view.pager = el.nextElementSibling;
                view.pager.hidden = true;
            }
            view.control.querySelector("option").textContent = name==="recipe" ? "All recipes" : "All items";
            view.control.querySelector("select").setAttribute("aria-label", "Display " + name + " items");
        }
        search.oninput = () => {
            const view = list(active);
            view.query = search.value;
            remember(active+"-query", search.value);
            render(view, true);
        };
        sort.onchange = () => {
            const view = list(active);
            view.order = sort.value;
            remember(active+"-sort", sort.value);
            render(view, true);
        };
        fold.onclick = () => {
            const view = list(active);
            const close = fold.dataset.all !== "closed";
            for (const button of view.results.querySelectorAll("[data-dept]")) collapse(view, button, close);
            storeClosed(view);
        };
        root.addEventListener("click", event => {
            const btn = event.target.closest("[data-dept]");
            if (!btn) return;
            const view = list(active);
            collapse(view, btn, btn.getAttribute("aria-expanded")==="true");
            storeClosed(view);
        });
        root.addEventListener("change", event => {
            if (event.target.matches(".item-check")) syncChecks(event.target);
        });
        root.addEventListener("click", event => {
            const text = event.target.closest(".sl-block .item-text");
            if (text) text.closest(".row").querySelector(".item-check").click();
            const action = event.target.closest("[data-sl-action]");
            if (action) openActions(action,event);
        });
        // Rows retained across pages may be detached when the cart switches
        // modes or accepts an estimate. Refresh their summaries on reuse.
        function invalidateDetached() {
            if (!data) return;
            for (const row of data.groups) if (row.node && !row.node.isConnected) row.stale = true;
        }
        document.addEventListener("click", event=>{
            if (event.target.closest("[data-st-mode]")) invalidateDetached();
        });
        window.addEventListener("shopping-quantities-applied",event=>{
            invalidateDetached();
            if (data && event.detail==="current") void layer("amounts");
        });
        root.addEventListener("keydown", event => {
            if (event.target.matches(".sl-block .item-text") && [" ","Enter"].includes(event.key)) {
                event.preventDefault();
                event.target.click();
            }
        });
        restoreViewBehaviorSettings();
    }

    function syncChecks(input) {
        const row=input.closest(".row");
        window.ShoppingSelection.single(row.dataset.key,row.dataset.itemName||row.dataset.key,input.checked);
    }
    function updateFinishAction() {
        const section=list("section").el;
        const ready=section.shoppingRows?.some(row=>row.pantry && !row.pantry.purchased &&
            row.members.every(name=>checked(data.members[name].key)));
        section.toggleAttribute("data-ready-to-finish",!!ready);
    }
    function syncPurchased() {
        if (!data) return;
        updateFinishAction();
        const sync=(el,key)=>{
            const box=el.querySelector(".item-check");
            if (!box) return;
            box.checked=checked(key);
            box.indeterminate=window.ShoppingSelection.mixed(key);
            syncItemCheckedState(el,box,el.querySelector(".item-text"));
            window.ShoppingTotals?.status(el.closest(".st-group"));
        };
        for (const [key,elements] of data.elements) for(const el of elements) sync(el,key);
        for (const row of root.querySelectorAll(".recipe-ingredient-row")) sync(row,row.dataset.key);
    }

    function openActions(button,event) {
        const item = button.closest(".row");
        const name = item.dataset.itemName;
        const meta = data.members[name];
        const wrap = button.parentElement;
        if (!wrap.querySelector(".item-row-menu")) {
            const menu = document.getElementById("shoppingActionTemplate").content.cloneNode(true).querySelector(".item-row-menu");
            for (const control of menu.querySelectorAll("[data-row-key]")) {
                Object.assign(control.dataset, {rowKey:meta.key,itemName:meta.group});
                if (control.matches("button")) {
                    control.dataset.itemKey = meta.purchase;
                    control.classList.toggle("active", control.dataset.store === meta.store);
                } else control.setAttribute("aria-label","Open store search for "+meta.group);
            }
            if (active === "store") menu.querySelector("form")?.remove();
            else menu.querySelector("input[name=item]").value = meta.group;
            const edit = menu.querySelector(".edit-qty-btn");
            Object.assign(edit.dataset, {itemKey:meta.key,itemName:name,buyAs:meta.buy,purchaseGroup:meta.group,
                purchaseGroupKey:meta.purchase,manualQty:meta.manual});
            edit.onclick = async () => {
                const version = epoch;
                edit.disabled = true;
                edit.textContent = "Loading…";
                try {
                    editData ||= request("edit",controller.signal);
                    const result = await editData;
                    if (version !== epoch || !edit.isConnected || menu.hidden) return;
                    const entry = result.items[meta.key];
                    edit.dataset.recipeQtySources = JSON.stringify(entry.sources);
                    edit.dataset.currentQty = entry.quantity;
                    openItemQtyEditor(edit);
                    closeRecipeEditRowMenus();
                } catch {
                    if (version === epoch) {
                        editData = null;
                        notice("edit","Couldn’t load this quantity. Open Edit again.");
                    }
                } finally { edit.disabled = false; edit.textContent = "Edit"; }
            };
            wrap.append(menu);
            bindStoreButtons(wrap);
            bindStoreLinks(wrap);
        }
        toggleRecipeEditRowMenu(button,event);
    }

    function priceTools(el, meta) {
        const grid = el.querySelector(".sl-prices");
        const products = el.querySelector(".sl-products");
        const info = prices && Object.hasOwn(prices,meta.purchase) ? prices[meta.purchase] : null;
        if (info) {
            grid.innerHTML = info.grid;
            products.replaceChildren();
            if (info.product.trim()) {
                const detail = node("details","sl-offers");
                detail.append(node("summary","","Product details"));
                detail.insertAdjacentHTML("beforeend",info.product);
                products.append(detail);
            }
        } else if (data.stores.length && !grid.childElementCount) {
            const panel = node("div", "item-store-price-panel");
            const cells = node("div", "item-store-price-grid");
            cells.style.setProperty("--store-price-count", data.stores.length);
            for (const header of [true,false]) for (const store of data.stores) {
                const btn = node("button", header?"item-store-price-header":"item-store-price-cell");
                Object.assign(btn.dataset,{itemKey:meta.purchase,storeKey:store.key,storeLabel:store.label});
                btn.setAttribute("aria-label",(header?"Select ":"Show alternatives at ")+store.label+" for "+el.dataset.itemName);
                if (header) {
                    const mark = node("store-logo");
                    mark.setAttribute("brand", store.key);
                    btn.title = "Select " + store.label;
                    btn.append(mark, node("span", "", store.label));
                }
                else btn.append(node("span","item-store-price-value item-store-price-empty",prices?"--":"…"));
                btn.onclick = () => header ? selectItemStoreFromPriceHeader(btn) : openProductAlternatives(btn);
                cells.append(btn);
            }
            panel.append(cells);
            grid.append(panel);
        } else if (prices) {
            grid.querySelectorAll(".item-store-price-empty").forEach(span=>span.textContent="--");
        }
        if (meta.store) grid.querySelectorAll(".item-store-price-cell").forEach(cell=>
            cell.classList.toggle("selected",cell.dataset.storeKey===meta.store));
    }

    function food(el,key) {
        const marker = markers?.[key];
        if (!marker || el.querySelector(".food-rule-marker,.pp-warning")) return;
        const label = node("span","food-rule-marker","Food Review");
        label.title=marker;
        el.querySelector(".item-main-line").append(label);
    }

    function markManual(node,item) {
        if(!item.manual_added) return;
        const paint=()=>node.insertAdjacentHTML("beforeend",window.ShoppingSections.marker(item));
        // The standalone index may paint before the deferred shopping bundle loads.
        if(window.ShoppingSections) paint();
        else document.addEventListener("DOMContentLoaded",paint,{once:true});
    }
    function member(name) {
        const meta = data.members[name];
        const row = node("div","row");
        Object.assign(row.dataset,{key:meta.key,itemName:name});
        const item = node("div","item");
        const line = node("div","item-main-line");
        const box = node("input","item-check");
        box.type = "checkbox";
        box.checked = checked(meta.key);
        box.indeterminate=!!window.ShoppingSelection?.mixed(meta.key);
        box.dataset.itemCheckStateBound = "1";
        box.setAttribute("aria-label","Check "+(meta.display_name || name));
        const label = node("span","item-text",meta.display_name || name);
        label.tabIndex=0;
        label.setAttribute("role","button");
        label.dataset.itemTextToggleBound = "1";
        syncItemCheckedState(row,box,label);
        line.append(box,label);
        markManual(line,meta);
        item.append(line);
        if (meta.buy && normalizeFoodKey(meta.buy)!==normalizeFoodKey(meta.display_name || name)) item.append(node("div","source-line item-buy-as-line","Buy as: "+meta.buy));
        item.append(node("div","sl-products"));
        const tools = node("div","item-row-tools");
        const wrap = node("div","item-row-menu-wrap recipe-edit-row-menu-wrap");
        const button = node("button","item-row-menu-btn recipe-edit-row-menu-btn");
        button.dataset.slAction="";
        button.setAttribute("aria-label","Actions for "+(meta.display_name || name));
        button.setAttribute("aria-haspopup","true");
        button.setAttribute("aria-expanded","false");
        button.append(node("span","","Actions"));
        wrap.append(button);
        tools.append(node("div","sl-prices"),wrap);
        row.append(item,tools);
        priceTools(row,meta);
        food(row,meta.key);
        if (!data.elements.has(meta.key)) data.elements.set(meta.key,[]);
        data.elements.get(meta.key).push(row);
        return row;
    }

    function quantity(entry) {
        const el = entry.node;
        const amount = el.querySelector("[data-st-amount]");
        if (!amount) return;
        if (!entry.amount) {amount.textContent="…"; return;}
        const result = ShoppingTotals.breakdown(entry.amount,"current",true);
        if (entry.manual_added) {
            const marker=el.querySelector(".st-summary .sl-manual, :scope > .row .sl-manual");
            if(marker) marker.outerHTML=ShoppingSections.marker(entry.amount);
        }
        amount.innerHTML = result.amount;
        el.querySelector("[data-st-details]").innerHTML = result.details;
        const toggle = amount.querySelector("[data-st-id]");
        const members = el.querySelector(".st-members");
        if (members) members.hidden = toggle?.getAttribute("aria-expanded")==="false";
        ShoppingTotals.status(el);
    }

    function build(entry) {
        const el = entry.node = node("div","sl-block");
        if (entry.storeRow) {el.append(member(entry.name));return el;}
        el.classList.add("st-group");
        const amount = node("div"), details = node("div");
        amount.dataset.stAmount = "";
        details.dataset.stDetails = "";
        if (entry.members.length>1) {
            const title = node("div","st-summary");
            const status = node("small");
            status.dataset.stStatus="";
            const titleName=node("strong","",entry.display_name || entry.name);
            if(entry.positions && window.IngredientLinks) titleName.innerHTML=window.IngredientLinks.markup(entry.name,entry);
            markManual(titleName,entry);
            title.append(titleName,status,amount);
            const members = node("div","st-members");
            members.append(...entry.members.map(member));
            members.hidden = true;
            el.append(title,details,members);
        } else {
            const row = member(entry.members[0]);
            row.querySelector(".item-main-line").append(amount);
            el.append(row,details);
        }
        quantity(entry);
        return el;
    }

    function collapse(view, button, close) {
        const id = button.dataset.dept;
        close ? view.closed.add(id) : view.closed.delete(id);
        button.setAttribute("aria-expanded",String(!close));
        button.parentElement.nextElementSibling.hidden = close;
    }
    function storeClosed(view) {
        remember(view.name+"-closed",JSON.stringify([...view.closed]));
        const all = !view.results.querySelector('[data-dept][aria-expanded=true]');
        fold.dataset.all = all ? "closed" : "open";
        fold.textContent = all ? "Expand all" : "Collapse all";
    }
    function groupPage(view,rows,nodes) {
        const fragment = document.createDocumentFragment();
        let section, prev, store;
        rows.forEach((entry,i)=>{
            const id = JSON.stringify([entry.store,entry.section]);
            if (entry.store && entry.store!==store) {
                store = entry.store;
                const heading = node("div","store-header-row", entry.storeLabel);
                if (store !== "none") {
                    const mark = node("store-logo", "store-inline");
                    mark.setAttribute("brand", store);
                    heading.prepend(mark);
                }
                fragment.append(heading);
            }
            if (id!==prev) {
                prev = id;
                section = node("div","sl-section");
                const button = node("button",entry.storeRow?"store-section-header":"section-header-row");
                button.dataset.dept = id;
                const label=entry.section || "Other";
                const symbol=/^produce/i.test(label)?"leaf":/^dairy/i.test(label)?"milk":"pantry";
                const icon=document.getElementById("shopIcons")?.content.querySelector(`[data-icon="${symbol}"] svg`);
                if (icon) button.append(icon.cloneNode(true));
                const heading = node("span","header-title",label===label.toUpperCase()?label.toLowerCase():label);
                heading.append(node("span","header-count sl-count","("+view.counts.get(id)+")"));
                button.append(heading);
                const pick=node("div","pick-dept");
                pick.dataset.pickDept=id;
                pick.append(button);
                fragment.append(pick,section);
                collapse(view,button,view.closed.has(id));
            }
            if (entry.stale) {
                quantity(entry);
                entry.stale = false;
            }
            section.append(nodes[i]);
        });
        return fragment;
    }
    function render(view,reset=false,top=false) {
        if (!data || active!==view.name) return;
        const term = view.query.toLowerCase().trim();
        if (view.name==="recipe") {
            const cards = [...view.el.querySelectorAll("[data-recipe-view-card]")];
            const loading = !!view.el.querySelector("[data-recipe-view-load-more]");
            const matches = term ? cards.filter(card=>card.textContent.toLowerCase().includes(term)) : cards;
            const visible = new Set(view.collection.range(matches,reset,loading).rows);
            for (const card of cards) card.hidden = !visible.has(card);
            count.textContent = matches.length+(matches.length===1?" recipe":" recipes")+(loading?" · Loading…":"");
            if (top) find(".sl-filter").scrollIntoView({block:"nearest"});
            return;
        }
        const groups = new Map();
        view.counts = new Map();
        for (const row of view.rows) {
            if (view.name==="section" && window.PantryShopping?.visible(row.amount?.pantry,"current")===false) continue;
            if (term && !row.text.includes(term)) continue;
            const id = JSON.stringify([row.store,row.section]);
            if (!groups.has(id)) groups.set(id,[]);
            groups.get(id).push(row);
        }
        for (const [id,group] of groups) {
            view.counts.set(id,group.length);
            if (view.order) group.sort((a,b)=>(view.order==="desc"?-1:1)*a.name.localeCompare(b.name));
        }
        const rows = view.matches = [...groups.values()].flat();
        selection?.render();
        const filtering=term || rows.length!==view.rows.length;
        count.textContent = !rows.length ? (filtering?"No matching items":"Your list is empty") :
            (filtering?rows.length+" of ":"")+view.rows.length+(view.rows.length===1?" item":" items");
        view.mounted = data;
        view.summary = count.textContent;
        view.collection.render(rows,reset,false,null,(subset,nodes)=>groupPage(view,subset,nodes));
        fold.hidden = !rows.length;
        storeClosed(view);
        if (top) find(".sl-filter").scrollIntoView({block:"nearest"});
    }
    function storeRows() {
        const view = list("store");
        const previous = new Map(view.rows.map(row=>[row.name,row]));
        const stores = new Map([...data.stores,{key:"",label:"Unselected"}].map(store=>[store.key,{...store,rows:[]}]));
        for (const group of data.groups) for (const name of group.members) {
            const store = stores.get(data.members[name].store) || stores.get("");
            const row = previous.get(name) || {name,storeRow:true};
            Object.assign(row,{section:group.section,store:store.key || "none",storeLabel:store.label,
                text:[name,store.label,group.section,data.members[name].buy].join(" ").toLowerCase()});
            store.rows.push(row);
        }
        view.rows = [...stores.values()].flatMap(s=>s.rows);
    }
    function rememberPosition() {
        const view = list(active);
        if (!view || page.hidden || !data) return;
        const y = scroll.getBoundingClientRect().top;
        const entries = view.results?.querySelectorAll(".sl-block") || [];
        let anchor;
        if (scroll.scrollTop>0) for (const el of entries) {
            const rect = el.getBoundingClientRect();
            if (rect.height && rect.bottom>y) {
                anchor = {key:el.querySelector(".row")?.dataset.key,offset:rect.top-y};
                break;
            }
        }
        remember(active+"-scroll", JSON.stringify({top:scroll.scrollTop,anchor}));
    }
    function restorePosition() {
        const version = ++restoreToken;
        const pos = JSON.parse(saved(active+"-scroll") || "null");
        if (!pos?.top || page.hidden) return;
        const view = list(active);
        const run = () => {
            if (version!==restoreToken || page.hidden) return;
            const row = pos.anchor && view.results?.querySelector('.row[data-key="'+CSS.escape(pos.anchor.key)+'"]')?.closest(".sl-block");
            scroll.scrollTop = row ? scroll.scrollTop+row.getBoundingClientRect().top-scroll.getBoundingClientRect().top-pos.anchor.offset : pos.top;
            if (view.results?.getAttribute("aria-busy")==="true") requestAnimationFrame(run);
        };
        requestAnimationFrame(run);
    }

    function activate(name) {
        if (!views.has(name)) name = "section";
        if (name!==active) {selection?.cancel();rememberPosition();}
        active = name;
        safeStorageSet(localStorage,activeKey,name);
        const view = list(active);
        for (const [id,v] of views) {
            const on = id===name;
            v.el.hidden = !on;
            v.control.hidden = !on;
            if (v.pager && !on) v.pager.hidden = true;
            const btn = document.getElementById(id+"ViewBtn");
            btn?.classList.toggle("active",on);
            btn?.setAttribute("aria-pressed",String(on));
        }
        page.querySelector("#viewSwitcherSticky").dataset.activeView = name;
        search.value = view.query;
        sort.value = view.order;
        sort.hidden = fold.hidden = name==="recipe";
        if (name==="recipe") return recipes();
        if (name==="store" && !view.rows.length && data) storeRows();
        if (view.mounted!==data) render(view);
        else if (data) {
            count.textContent=view.summary;
            fold.hidden=!view.counts.size;
            storeClosed(view);
        }
        restorePosition();
    }

    async function recipes() {
        await toolsReady;
        if (active!=="recipe") return;
        if (recipeLoad) return recipeLoad;
        const view = list("recipe");
        const version = epoch;
        const task = async () => {
            try {
                if (!view.el.firstElementChild) {
                    count.textContent = "Loading recipes…";
                    const res = await fetch(root.dataset.lazyUrl+"?batch=1", {cache:"no-store",signal:controller.signal});
                    if (version!==epoch) return;
                    const el = new DOMParser().parseFromString(await res.text(),"text/html").getElementById("recipeView");
                    if (!res.ok || !el) throw Error();
                    el.style.display = "";
                    view.el.append(el);
                    afterDynamicMarkupLoaded({root:el,itemStateRoots:[el]});
                }
                render(view);
                while (version===epoch && active==="recipe" && !page.hidden) {
                    const next = view.el.querySelector("[data-recipe-view-load-more]");
                    if (!next) break;
                    if (!(await loadMoreRecipeViewPage(next)).length) throw Error();
                    render(view);
                    await new Promise(requestAnimationFrame);
                }
                if (active==="recipe") restorePosition();
            } catch {
                if (version===epoch) notice("recipes","Couldn’t load all recipes.",recipes);
            }
        };
        recipeLoad = Promise.resolve().then(task).finally(()=>{if(version===epoch)recipeLoad=null;});
        return recipeLoad;
    }

    // Late layers patch existing controls. They never replace the active form or checkbox.
    function chunks(rows, apply, version=epoch) {
        let index=0;
        function run() {
            if (version!==epoch) return;
            const stop = performance.now()+4;
            while (index<rows.length && performance.now()<stop) apply(rows[index++]);
            if (index<rows.length) requestAnimationFrame(run);
        }
        run();
    }
    function sectionEntries(groups) {
        for (const row of groups) {
            for(const n of row.members) {
                if(row.display_name && !row.manual_added && row.members.length===1) {
                    const meta=data.members[n];
                    meta.display_name=row.display_name;
                    if(meta.buy===n) meta.buy=row.display_name;
                }
                if(row.manual_added && (!row.manual_members || row.manual_members.includes(n))) {
                    const label=row.member_labels?.[n] || row.display_name;
                    const meta=data.members[n];
                    Object.assign(meta,{manual_added:true,display_name:label,extra_number:row.extra_number,
                        has_linked:row.has_linked && !row.positions});
                    if(label && meta.buy===n) meta.buy=label;
                }
            }
            row.text = [row.name,row.display_name,row.section,...row.members,...row.members.map(n=>data.members[n].buy)].join(" ").toLowerCase();
        }
        for (const el of document.querySelectorAll("[data-shopping-count]")) el.textContent=groups.length;
        list("section").rows=data.groups=groups;
    }
    function showAmounts(groups) {
        groups = ShoppingTotals.withRecipeReferences(groups);
        const byMembers = new Map(groups.map(row=>[JSON.stringify(row.members),row]));
        if (data.groups.length!==groups.length || data.groups.some(row=>!byMembers.has(JSON.stringify(row.members)))) {
            // The lightweight index doesn't know about incompatible units or approvals.
            // Only regroup if the underlying list is still exactly the same.
            const names=rows=>JSON.stringify(rows.flatMap(row=>row.members).sort());
            if(names(groups)!==names(data.groups)) {
                notice("amounts","List changed. Refresh to see current quantities.",refresh);
                return;
            }
            const previous=new Map(data.groups.map(row=>[JSON.stringify(row.members),row]));
            sectionEntries(groups.map(row=>previous.get(JSON.stringify(row.members)) || {...row}));
            list("section").mounted=null;
            render(list("section"));
        }
        const changed = [];
        for (const entry of data.groups) {
            const next = byMembers.get(JSON.stringify(entry.members));
            if (entry.node && JSON.stringify(entry.amount)!==JSON.stringify(next)) changed.push(entry);
            entry.amount = next;
        }
        const section = list("section").el;
        section.shoppingRows = groups;
        updateFinishAction();
        section.querySelector("[data-st-switch]").innerHTML=ShoppingTotals.switcher("current",groups);
        chunks(changed,quantity);
        const filter=section.querySelector("[data-pb-filter]");
        if (filter && filter.value!=='all') render(list("section"),true);
    }
    window.addEventListener("pantry-filter",e=>{
        if(data && e.detail==="current" && active==="section") render(list("section"),true);
    });
    async function layer(view) {
        const version = epoch;
        const serial = view==="amounts" ? ++amountRequest : null;
        try {
            const incremental = view==="food-rules" && window.TextDecoderStream;
            const read = request(incremental?"review-lines":view,controller.signal);
            if (serial===1) initialAmounts={read,version,serial,start:performance.now()};
            const result = await read;
            await toolsReady;
            if (version!==epoch || (serial && serial!==amountRequest)) return;
            if (incremental) return notice(view);
            if (view==="amounts") showAmounts(result.groups);
            else {
                if (view==="prices") prices=result.prices;
                else markers=result.markers;
                const rows = [...data.elements.values()].flat();
                chunks(rows,el=>{
                    if (view==="prices") priceTools(el,data.members[el.dataset.itemName]);
                    else {
                        food(el,el.dataset.key);
                        window.ShoppingTotals?.status(el.closest(".st-group"));
                    }
                });
            }
            notice(view);
        } catch {
            if (version!==epoch || (serial && serial!==amountRequest)) return;
            const label = {amounts:"Quantities",prices:"Prices","food-rules":"Food checks"}[view];
            notice(view,label+" unavailable.",()=>layer(view));
        }
    }

    function open(force=false) {
        if (pending && !force) return pending;
        if (data && !force) return Promise.resolve(root);
        if (!search) init();
        if (force) {selection?.cancel();rememberPosition();}
        controller?.abort();
        controller = new AbortController();
        const version = ++epoch;
        editData = recipeLoad = null;
        root.setAttribute("aria-busy","true");
        if (!data) count.textContent="Loading items…";
        pending = request("index",controller.signal).then(result=>{
            if (version!==epoch) return;
            data = result;
            data.elements = new Map();
            prices = null;
            markers = Object.create(null);
            list("section").el.shoppingRows = [];
            sectionEntries(result.groups);
            list("store").rows = [];
            if (force) {
                list("recipe").el.replaceChildren();
                for (const name of ["store","section"]) {
                    const view=list(name);
                    view.results.replaceChildren();
                    view.collection.cancel();
                }
            }
            notice("index");
            find("[data-st-switch]").textContent="Loading quantities…";
            notice("food-rules","Checking food rules…");
            activate(active);
            layer("amounts").then(()=>{
                if (epoch!==version) return;
                layer("prices");
                layer("food-rules");
            });
            return root;
        }).catch(error=>{
            if (version===epoch) {
                count.textContent = "Shopping list unavailable";
                notice("index","Couldn’t load your list.",refresh);
                console.error(error);
            }
        }).finally(()=>{
            if (version===epoch) {
                root.setAttribute("aria-busy","false");
                pending = null;
            }
        });
        return pending;
    }
    function refresh() {return open(true);}
    function checkedItems() {
        return data && [...new Map(data.groups.flatMap(g=>g.members).map(name=>
            [data.members[name].key,name])).entries()].filter(([key])=>checked(key)).map(([,name])=>({name,quantity:1}));
    }
    async function updated(key,override) {
        if (!data) return;
        const affected = Object.entries(data.members).filter(([,m])=>m.key===key || m.purchase===key);
        if (override.store!=null) {
            for (const [,m] of affected) {
                m.store = override.store;
                for (const el of data.elements.get(m.key)||[]) {
                    el.querySelectorAll(".store-btn").forEach(b=>b.classList.toggle("active",b.dataset.store===m.store));
                    el.querySelectorAll(".item-store-price-cell").forEach(b=>b.classList.toggle("selected",b.dataset.storeKey===m.store));
                }
            }
            storeRows();
            list("store").mounted = null;
            if (active==="store") render(list(active));
            if (affected.some(([,m])=>m.display_name) || data.groups.some(g=>g.positions)) await layer("amounts");
        } else {
            const meta = affected.find(([,m])=>m.key===key)?.[1];
            if (!meta || meta.buy!==override.buy) return refresh();
            meta.manual = override.manual;
            for (const el of data.elements.get(key)||[]) {
                const edit = el.querySelector(".edit-qty-btn");
                if (edit) edit.dataset.manualQty=meta.manual;
            }
            editData = null;
            await layer("amounts");
        }
    }
    function show(name) {
        if (!search) {active=name; return open();}
        if (name===active && data) return name==="recipe"?recipes():undefined;
        return activate(name);
    }
    for (const type of ["wheel","touchstart","pointerdown","keydown"]) scroll.addEventListener(type,()=>restoreToken++,{passive:true});
    window.addEventListener("pagehide",rememberPosition);
    window.addEventListener("pageshow",e=>{if(e.persisted && data) refresh();});
    function clearChecked() {
        if (!data) return;
        for (const meta of Object.values(data.members)) {
            localStorage.removeItem("item-checked:"+meta.key);
            window.ShoppingSelection.clear(meta.key);
        }
        for (const elements of data.elements.values()) for (const el of elements) {
            resetItemCheckboxRow(el);
            window.ShoppingTotals?.status(el.closest(".st-group"));
        }
        window.dispatchEvent(new Event("shopping-check-changed"));
    }
    function reveal(target) {
        if (active!=="recipe" || !target.hidden || !data) return;
        const view = list("recipe");
        view.query = search.value = "";
        remember("recipe-query","");
        view.collection.reveal([...view.el.querySelectorAll("[data-recipe-view-card]")].indexOf(target));
        render(view);
    }
    window.shoppingList = {open,refresh,syncPurchased,takeInitialAmounts,show,reveal,checkedItems,clearChecked,updated,ready:()=>!!data,
        recipes:async()=>{await open();return show("recipe");}};
    if (document.body.hasAttribute("data-shopping-document")) open();
})();
