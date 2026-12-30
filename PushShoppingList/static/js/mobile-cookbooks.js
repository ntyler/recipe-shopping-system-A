(() => {
    "use strict";
    const root = document.getElementById("mobileCookbooks");
    if (!root) return;
    const page = root.closest("#cookbooksPage");
    const scroller = page.closest("[data-app-content]");
    const topButton = root.querySelector(".cb-top");
    const find = s => root.querySelector(s);
    const library = find(".cb-library");
    const detail = find(".cb-detail");
    const search = find(".cb-search input");
    const insights = find(".cb-insights");
    const sheet = find("#cbSheet");
    const options = find(".cb-options");
    const counter = find("[data-cb-count]");
    const membership = cookbookMembership(page);
    const scope = "cookbooks:" + recipeFavoriteSyncScope() + ":";
    const collator = new Intl.Collator(undefined, {numeric: true, sensitivity: "base"});
    const orders = {
        original: "Collection order", asc: "Name A–Z", desc: "Name Z–A",
        most: "Most recipes", least: "Fewest recipes",
    };
    let order = safeStorageGet(sessionStorage, scope + "sort") || "original";
    let list;
    let books, current, browser, data, libraryRequest;
    let revision = 0;
    let collection, manager = false, insightBooks, pendingCards;
    const grid = find(".cb-books");
    function setupCollection(managing) {
        if (collection && manager === managing) return;
        collection?.destroy();
        manager = managing;
        grid.replaceChildren();
        const key = scope + (manager ? "management" : "library");
        list = (safeStorageGet(localStorage, key + ":view") ||
            (manager ? "list" : safeStorageGet(localStorage, scope + "view"))) === "list";
        collection = cookbookCollection(grid, key, card, () => {
            renderLibrary();
            scroller.scrollTop = 0;
        });
        find(".cb-manager-tools").hidden = !manager;
        find("[data-cb-title]").textContent = manager ? "Manage cookbooks" : "Cookbooks";
        library.classList.toggle("cb-manager", manager);
        root.prepend(find(".cb-return"));
        find(".cb-return").hidden = !manager;
    }
    search.value = safeStorageGet(sessionStorage, scope + "query") || "";
    insights.open = safeStorageGet(localStorage, scope + "insights") === "open";
    insights.ontoggle = () => {
        safeStorageSet(localStorage, scope + "insights", insights.open ? "open" : "closed");
    };

    function element(tag, text, className) {
        const node = document.createElement(tag);
        if (text != null) node.textContent = text;
        if (className) node.className = className;
        return node;
    }

    function button(text, action, className) {
        const control = element("button", text, className);
        control.type = "button";
        control.onclick = action;
        return control;
    }

    function normalize(value) {
        return value.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().trim();
    }

    function recipeCount(count) {
        return count + (count === 1 ? " recipe" : " recipes");
    }

    function image(row) {
        return cookbookImage(row, list ? "80px" : "(max-width: 599px) 46vw, (max-width: 899px) 31vw, 23vw");
    }

    async function streamedBook(response) {
        const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
        let buffer = "";
        async function next() {
            while (!buffer.includes("\n")) {
                const {done, value} = await reader.read();
                if (done) throw new Error("Incomplete cookbook.");
                buffer += value;
            }
            const end = buffer.indexOf("\n");
            const part = JSON.parse(buffer.slice(0, end));
            buffer = buffer.slice(end + 1);
            return part;
        }
        const preview = await next();
        preview.complete = async () => {
            const rows = preview.cards.slice();
            while (rows.length < preview.book.count) rows.push(...await next());
            if (rows.length !== preview.book.count) throw new Error("Invalid cookbook size.");
            return rows;
        };
        return preview;
    }

    async function get(view, id = "", signal) {
        const url = new URL(root.dataset.url, location.origin);
        url.searchParams.set("view", view);
        if (id) url.searchParams.set("id", id);
        const initial = window.initialCookbooks;
        if (view !== "choices") delete window.initialCookbooks;
        const response = (initial?.url === url.href && await initial.response) ||
            await fetch(url, {signal, cache:"no-store", headers: {"X-Requested-With": "fetch",
                Accept:view === "cards" ? "application/x-ndjson" : "application/json"}});
        if (!response.ok || response.redirected) throw new Error("Couldn’t load cookbooks.");
        if (response.headers.get("Content-Type")?.includes("application/x-ndjson")) return streamedBook(response);
        return response.json();
    }

    function card(book) {
        const item = find("#cbBook").content.firstElementChild.cloneNode(true);
        const link = item.querySelector("a");
        link.href = "#cookbooksCard/" + encodeURIComponent(book.id);
        link.onclick = event => {
            if (event.metaKey || event.ctrlKey || event.shiftKey) return;
            event.preventDefault();
            go(book);
        };
        item.querySelector("h3").textContent = book.name;
        item.querySelector(".cb-caption span").textContent = recipeCount(book.count);
        const img = image(book);
        if (img) item.querySelector(".cb-cover").append(img);
        item.querySelector(".cb-menu-badge").hidden = !book.menu;
        const more = item.querySelector(".cb-more");
        more.setAttribute("aria-label", "Actions for " + book.name);
        more.onclick = () => actions(book);
        return item;
    }

    function renderLibrary(reset = false) {
        if (!books) return;
        const query = normalize(search.value);
        const shown = books.filter(book => !query || book.search.includes(query));
        if (order === "asc" || order === "desc") {
            shown.sort((a, b) => collator.compare(a.name, b.name) * (order === "asc" ? 1 : -1));
        } else if (order === "most" || order === "least") {
            shown.sort((a, b) => (a.count - b.count) * (order === "most" ? -1 : 1));
        }
        library.classList.toggle("cb-list", list);
        const toggle = find('[data-cb="view"]');
        toggle.title = list ? "Switch to grid view" : "Switch to list view";
        toggle.setAttribute("aria-label", toggle.title);
        const sort = find('[data-cb="sort"]');
        sort.classList.toggle("cb-selected", order !== "original");
        sort.title = "Sort cookbooks by " + orders[order];
        find(".cb-bar strong").textContent = query ? "Results" : "All Cookbooks";
        find(".cb-count").textContent = shown.length;
        collection.render(shown, reset);
        const empty = find(".cb-empty");
        empty.hidden = !!shown.length;
        empty.querySelector("h3").textContent = books.length ? "No matching cookbooks" : "Create your first cookbook";
        empty.querySelector("p").textContent = books.length ? "Try a different cookbook or recipe name." :
            "Group favorite recipes into collections or import a recipe to get started.";
        const action = empty.querySelector("button");
        action.textContent = books.length ? "Clear search" : "New Cookbook";
        action.onclick = books.length ? () => { search.value = ""; search.oninput(); search.focus(); } : () => edit();
        insights.hidden = manager || !books.length;
        if (!insights.hidden) renderInsights();
        find(".cb-library .cb-manage").hidden = manager || !books.length;
    }

    function renderInsights() {
        if (!books?.length || books === insightBooks) return;
        insightBooks = books;
        const largest = books.reduce((a, b) => b.count > a.count ? b : a);
        const stats = [
            ["Total cookbooks", books.length],
            ["Total recipes", books.reduce((n, book) => n + book.count, 0)],
            ["Largest cookbook", largest.name + " · " + largest.count],
            ["Unclassified recipes", books.find(b => b.system)?.count || 0],
            ["Restaurant menus", books.filter(b => b.menu).length],
        ];
        insights.querySelector("dl").replaceChildren(...stats.flatMap(([label, value]) =>
            [element("dt", label), element("dd", value)]));
    }

    function modal(title) {
        find("#cbSheetTitle").textContent = title;
        options.replaceChildren();
        sheet.querySelector("[role=alert]").hidden = true;
        if (!sheet.open) sheet.showModal();
    }

    function alertSheet(message) {
        const error = sheet.querySelector("[role=alert]");
        error.textContent = message;
        error.hidden = false;
    }

    function sortBooks() {
        modal("Sort cookbooks");
        for (const [key, label] of Object.entries(orders)) {
            const choice = button(label, () => {
                order = key;
                safeStorageSet(sessionStorage, scope + "sort", key);
                sheet.close();
                renderLibrary(true);
                scroller.scrollTop = 0;
            });
            choice.setAttribute("aria-pressed", String(key === order));
            options.append(choice);
        }
        collection?.display(options, () => sheet.close());
        options.querySelector('[aria-pressed="true"]')?.focus();
    }

    function importRecipes(book) {
        sheet.close();
        if (book) {
            ensureImportCookbookMenuOption(book);
            setImportCookbookDestination({cookbookId: book.id, cookbookName: book.name});
        }
        if (document.getElementById("importPage")) openAppPage("importPage");
        else location.assign("/#importPage");
    }

    async function submit(control, url, values, method, message) {
        if (control.disabled) return;
        control.disabled = true;
        try {
            await submitCookbookApi(url, values, method);
            sheet.close();
            const legacy = lazySectionElement("cookbooks");
            if (legacy) legacy.dataset.lazyLoaded = "";
            window.recipeLibrary?.invalidate();
            if (url === "/api/cookbooks") {
                search.value = "";
                safeStorageRemove(sessionStorage, scope + "query");
            }
            if (method === "DELETE" && current) appShellUpdateHash("cookbooksCard", true);
            await invalidate();
            if (!page.hidden) {
                showRecipeQuantityUpdatedMessage("", "", "", message);
            }
        } catch (error) {
            alertSheet(error.message);
        } finally {
            control.disabled = false;
        }
    }

    function edit(book) {
        modal(book ? "Rename cookbook" : "New Cookbook");
        const form = element("form");
        const label = element("label", "Cookbook name");
        const input = element("input");
        input.name = "name";
        input.required = true;
        input.value = book?.name || "";
        input.placeholder = "e.g. Weeknight dinners";
        label.append(input);
        const save = element("button", book ? "Save name" : "Create cookbook", "cb-primary");
        save.type = "submit";
        form.append(label, save);
        form.onsubmit = event => {
            event.preventDefault();
            const url = book ? "/api/cookbooks/" + encodeURIComponent(book.id) + "/rename" : "/api/cookbooks";
            submit(save, url, new FormData(form), "POST", book ? "Cookbook renamed." : "Cookbook created.");
        };
        options.append(form);
        input.focus();
        input.select();
    }

    function confirmDelete(book) {
        modal("Delete " + book.name + "?");
        const remove = button("Delete cookbook", () => submit(remove, "/api/cookbooks/" + encodeURIComponent(book.id),
            new FormData(), "DELETE", "Cookbook deleted."), "cb-danger");
        options.append(element("p", "This permanently deletes the cookbook. Its recipes move to Unclassified."),
            button("Cancel", () => sheet.close()), remove);
    }

    async function addRecipes(book) {
        modal("Add recipes to " + book.name);
        options.append(button("Import recipes", () => importRecipes(book), "cb-primary"));
        const loading = element("p", "Loading saved recipes…");
        options.append(loading);
        try {
            const {choices} = await get("choices", book.id);
            if (!loading.isConnected) return;
            loading.textContent = choices.length ? "Selected recipes will move here from their current cookbooks." :
                "No other recipes are available to move.";
            if (!choices.length) return;
            const form = element("form");
            const rows = element("div", null, "cb-choices");
            const filter = element("input");
            filter.type = "search";
            filter.placeholder = "Find a recipe";
            filter.setAttribute("aria-label", filter.placeholder);
            filter.oninput = () => {
                for (const row of rows.children) row.hidden = !normalize(row.textContent).includes(normalize(filter.value));
            };
            for (const choice of choices) {
                const label = element("label");
                const check = element("input");
                check.type = "checkbox";
                check.name = "recipe_urls";
                check.value = choice.url;
                const name = element("span", choice.name);
                if (choice.book) name.append(element("small", choice.book));
                label.append(check, name);
                rows.append(label);
            }
            const move = element("button", "Move selected recipes", "cb-primary");
            move.type = "submit";
            move.disabled = true;
            rows.onchange = () => {
                const count = rows.querySelectorAll(":checked").length;
                move.disabled = !count;
                move.textContent = count ? "Move " + recipeCount(count) : "Move selected recipes";
            };
            form.append(filter, rows, move);
            form.onsubmit = event => {
                event.preventDefault();
                const values = new FormData(form);
                values.set("cookbook_id", book.id);
                submit(move, "/api/cookbooks/move_recipes", values, "POST", "Recipes moved.");
            };
            options.append(form);
        } catch (error) {
            loading.textContent = error.message;
        }
    }

    function actions(book) {
        modal(book.name);
        if (!current) options.append(button("Open cookbook", () => go(book)));
        options.append(button("Add recipes", () => addRecipes(book)), button("Import recipes", () => importRecipes(book)));
        if (book.menu) options.append(button("Restaurant menu", () => go(book, "menu")));
        if (!book.system) options.append(button("Rename cookbook", () => edit(book)));
        options.append(button("Manage recipes and categories", () => go(book, "manage")));
        if (!book.system) options.append(button("Delete cookbook", () => confirmDelete(book), "cb-danger"));
    }

    function recipeActions(row) {
        modal(row.name);
        const editor = button("View or edit recipe", () => {
            browser?.remember();
            sheet.close();
            openRecipeEditPageFallback(editor, row.url);
        });
        editor.dataset.recipeUrl = row.url;
        options.append(editor);
        // Preserve the original picker for recipes that require a choice before shopping.
        if (membership.hasChoices(row.url)) {
            const shop = button("Choose ingredient options and add to list", async () => {
                sheet.close();
                await restoreSingleCookbookRecipe(shop);
            });
            shop.dataset.recipeUrl = row.url;
            options.append(shop);
        }
        options.append(button("Manage recipes and categories", () => go(current, "manage")));
        if (row.orderUrl) options.append(externalLink("Order online", row.orderUrl));
    }

    function externalLink(text, url) {
        const link = element("a", text);
        link.href = url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        return link;
    }

    function renderMenu() {
        const menu = find(".cb-menu");
        if (menu.childElementCount) return;
        const sectionKey = scope + "sections:" + current.id;
        let collapsed;
        try { collapsed = new Set(JSON.parse(safeStorageGet(sessionStorage, sectionKey) || "[]")); }
        catch { collapsed = new Set(); }
        for (const link of data.links) menu.append(externalLink(link.name, link.url));
        const sections = new Map(data.sections.map(name => [name, []]));
        for (const row of data.cards) {
            const name = row.section || row.category || "Menu";
            if (!sections.has(name)) sections.set(name, []);
            sections.get(name).push(row);
        }
        for (const [name, rows] of sections) {
            if (!rows.length) continue;
            const group = element("details");
            group.open = !collapsed.has(name);
            group.ontoggle = () => {
                if (group.open) collapsed.delete(name);
                else collapsed.add(name);
                safeStorageSet(sessionStorage, sectionKey, JSON.stringify([...collapsed]));
            };
            group.append(element("summary", name + " · " + rows.length));
            for (const row of rows) {
                const item = element("article");
                const photo = image(row);
                if (photo) {
                    photo.sizes = "110px";
                    photo.loading = "lazy";
                    if (row.srcset) photo.srcset = row.srcset;
                    photo.src = row.image;
                    photo.onerror = () => photo.remove();
                    item.append(photo);
                }
                const body = element("div");
                const title = element("a", row.name);
                title.href = recipeEditPageUrl(row.url);
                title.dataset.recipeUrl = row.url;
                title.onclick = event => {
                    if (event.metaKey || event.ctrlKey || event.shiftKey) return;
                    event.preventDefault();
                    openRecipeEditPageFallback(title, row.url);
                };
                body.append(title);
                if (row.inferred) body.append(element("small", "AI inferred"));
                if (row.description) body.append(element("p", row.description));
                if (row.orderUrl) body.append(externalLink("Order online ↗", row.orderUrl));
                const end = element("div");
                end.className = "cb-menu-tools";
                if (row.price) end.append(element("strong", row.price));
                const more = button("•••", () => recipeActions(row));
                more.setAttribute("aria-label", "Actions for " + row.name);
                end.append(more);
                item.append(body, end);
                membership.addActions(item, row);
                group.append(item);
            }
            menu.append(group);
        }
        if (!menu.childElementCount) menu.append(element("p", "No menu items yet."));
    }

    function go(book, mode = "") {
        sheet.close();
        if (!library.hidden) {
            safeStorageSet(sessionStorage, scope + (manager ? "managerScroll" : "scroll"), String(scroller.scrollTop));
        }
        if (current && !find(".cb-recipes").hidden) browser?.remember();
        const id = book ? encodeURIComponent(book.id) : "";
        const hash = "cookbooksCard/" + id + (mode ? "/" + mode : "");
        appShellUpdateHash(hash, !!current && mode !== "manage");
        open();
    }

    async function manage(id) {
        page.classList.add("cb-managing");
        root.prepend(find(".cb-return"));
        find(".cb-return").hidden = false;
        await openAppPage("cookbooksPage", {fullCookbooks: true, updateHash: false, scroll: false,
            targetId: "cookbooksCard", lazySection: "cookbooks"});
        if (!page.classList.contains("cb-managing") || page.hidden) return;
        const searchInput = document.getElementById("cookbookRecipeSearchInput");
        if (!searchInput) throw new Error("Couldn’t load management tools.");
        searchInput.value = "";
        setCookbookFilterValue(id);
        setCookbookViewModeValue("recipes");
        applyCookbookViewMode();
        const card = cookbookCardById(id);
        if (card) setCookbookCardCollapsed(card, false);
        const content = document.querySelector('[data-collapse-content="cookbooks"]');
        if (content) setCardCollapseContentCollapsed(content, false);
        scroller.scrollTop = 0;
    }

    function selectView(menu) {
        find(".cb-recipes").hidden = menu;
        find(".cb-menu").hidden = !menu;
        for (const tab of find(".cb-tabs").children) {
            tab.setAttribute("aria-pressed", String(tab.dataset.cb === (menu ? "menu" : "recipes")));
        }
        if (menu) {
            if (!data.complete) renderMenu();
            counter.textContent = recipeCount(current.count);
        } else {
            counter.textContent = recipeCount(Number(detail.dataset.total));
        }
    }

    function showDetail() {
        find(".cb-detail h2").textContent = current.name;
        find(".cb-tabs").hidden = !current.menu;
        const holder = find(".cb-recipes");
        browser?.destroy();
        find(".cb-menu").replaceChildren();
        holder.replaceChildren(find("#cbBrowser").content.cloneNode(true));
        browser = createMobileRecipeBrowser(holder.firstElementChild, {
            id: current.id, actions: recipeActions, add: () => addRecipes(current), addActions: membership.addActions,
            updateCount: count => {
                detail.dataset.total = count;
                if (!holder.hidden) counter.textContent = recipeCount(count);
            },
        });
        browser.setCards(data.cards, !!data.complete);
    }

    async function open() {
        window.workspaceHistory?.update();
        const ticket = ++revision;
        const [, rawId, mode] = location.hash.split("/");
        membership.enter(rawId, mode);
        const busy = find(".cb-skeleton");
        const error = find(".cb-error");
        page.classList.remove("cb-managing");
        find(".cb-return").hidden = true;
        sheet.close();
        find("#mobileBookSheet")?.close();
        busy.hidden = true;
        error.hidden = true;
        library.hidden = !!rawId || mode === "manage" || mode === "tools";
        detail.hidden = true;
        try {
            const id = decodeURIComponent(rawId || "");
            if ((mode === "manage" && id) || mode === "tools") {
                await manage(id);
                return;
            }
            if (!id) {
                pendingCards?.abort();
                pendingCards = null;
                library.hidden = false;
                current = data = null;
                browser?.destroy();
                browser = null;
                find(".cb-recipes").replaceChildren();
                find(".cb-menu").replaceChildren();
                const rebuild = !collection || manager !== (mode === "manage") || !books;
                setupCollection(mode === "manage");
                find(".cb-return").hidden = !manager;
                if (!books) {
                    busy.hidden = false;
                    grid.replaceChildren();
                    find(".cb-empty").hidden = insights.hidden = find(".cb-library .cb-manage").hidden = true;
                    libraryRequest ||= get("library");
                    const response = await libraryRequest;
                    if (ticket !== revision) return;
                    books = response.books;
                    for (const book of books) book.search = normalize([book.name, ...book.titles].join(" "));
                }
                if (rebuild) renderLibrary();
                if (!page.hidden) scroller.scrollTop = Number(safeStorageGet(sessionStorage,
                    scope + (manager ? "managerScroll" : "scroll"))) || 0;
                return;
            }
            if (id !== current?.id || !data) {
                busy.hidden = false;
                // A page can be activated by both hash restoration and shell startup.
                // Share that request, but discard late responses for a different book.
                if (pendingCards?.id !== id) {
                    pendingCards?.abort();
                    const controller = new AbortController();
                    pendingCards = {id, abort:() => controller.abort(), result:get("cards", id, controller.signal)};
                }
                const response = await pendingCards.result;
                if (ticket !== revision) return;
                data = response;
                current = books?.find(item => item.id === id) || response.book;
                current.menu ||= data.links.length > 0 || data.cards.some(row => row.section || row.price || row.orderUrl);
                detail.dataset.total = current.count;
                showDetail();
                scroller.scrollTop = 0;
            }
            busy.hidden = true;
            detail.hidden = false;
            selectView(mode === "menu" && current.menu);
            if (data.complete) {
                const snapshot = data;
                detail.setAttribute("aria-busy","true");
                counter.textContent = "Loading " + recipeCount(current.count) + "…";
                snapshot.remaining ||= snapshot.complete();
                const cards = await snapshot.remaining;
                if (ticket !== revision) return;
                snapshot.cards = cards;
                delete snapshot.complete;
                delete snapshot.remaining;
                current.menu ||= cards.some(row => row.section || row.price || row.orderUrl);
                find(".cb-tabs").hidden = !current.menu;
                browser.setCards(cards);
                selectView(mode === "menu" && current.menu);
            }
            if (!page.hidden) browser.open();
        } catch (err) {
            if (ticket !== revision) return;
            data = null;
            error.hidden = false;
            error.querySelector("p").textContent = "Couldn’t load this collection.";
            find(".cb-return").hidden = !rawId && mode !== "manage";
            console.warn("Cookbook library", err);
        } finally {
            if (ticket === revision) {
                detail.removeAttribute("aria-busy");
                busy.hidden = true;
                libraryRequest = pendingCards = null;
            }
        }
    }

    function invalidate() {
        pendingCards?.abort();
        membership.refresh();
        books = data = libraryRequest = insightBooks = pendingCards = null;
        revision++;
        if (!page.hidden && !page.classList.contains("cb-managing")) return open();
    }

    function back() {
        const manageBook = page.classList.contains("cb-managing") && location.hash.split("/")[1];
        const allTools = page.classList.contains("cb-managing") && !manageBook;
        appShellUpdateHash(manageBook ? "cookbooksCard/" + manageBook :
            allTools || (current && manager) ? "cookbooksCard//manage" : "cookbooksCard", true);
        open();
    }

    search.oninput = () => {
        safeStorageSet(sessionStorage, scope + "query", search.value);
        renderLibrary(true);
        scroller.scrollTop = 0;
        safeStorageRemove(sessionStorage, scope + (manager ? "managerScroll" : "scroll"));
    };
    const commands = {
        new: () => edit(), sort: sortBooks, import: () => importRecipes(), close: () => sheet.close(),
        view: () => {
            list = !list;
            safeStorageSet(localStorage, scope + (manager ? "management" : "library") + ":view", list ? "list" : "grid");
            library.classList.toggle("cb-list", list);
            const toggle = find('[data-cb="view"]');
            toggle.title = list ? "Switch to grid view" : "Switch to list view";
            toggle.setAttribute("aria-label", toggle.title);
        },
        recipes: () => go(current), menu: () => go(current, "menu"),
        add: () => addRecipes(current), actions: () => actions(current),
        tools: () => go(null, "tools"), manage: () => go(null, "manage"), advanced: () => go(current, "manage"), retry: open,
    };
    for (const control of root.querySelectorAll("[data-cb]")) control.onclick = commands[control.dataset.cb];
    for (const control of root.querySelectorAll(".cb-back")) control.onclick = back;

    topButton.onclick = () => {
        scroller.scrollTop = 0;
        (detail.hidden ? search : find(".cb-detail .cb-back")).focus({preventScroll:true});
    };
    scroller.addEventListener("scroll", () => {
        topButton.hidden = page.hidden || scroller.scrollTop < scroller.clientHeight * 1.5;
    }, {passive:true});
    window.addEventListener("pageshow", event => { if (event.persisted) invalidate(); });
    root.hidden = false;
    window.mobileCookbooks = {
        active: () => true, open, invalidate, create: () => edit(),
        syncFavorite: (url, favorite) => browser?.syncFavorite(url, favorite),
    };
})();

// The recipe grid, restaurant menu and lazy management section can all contain
// the same saved recipe. Observe their slots, including cards mounted on scroll.
function cookbookMembership(page) {
    "use strict";
    const ui = window.RecipeMembership;
    const template = document.getElementById("recipeMembershipTemplate");
    const dialog = document.querySelector("#cookbookCart .rl-review");
    const viewer = document.body.dataset.viewerUserId || "";
    const lifetime = new AbortController();
    const selector = "[data-cookbook-membership]";
    const slots = new Map(), nearby = new Set(), cache = new Map();
    let book, timer, request, expired = false;

    function addActions(card, row) {
        if (!row.url || !row.saved_recipe) return;
        const slot = document.createElement("div");
        slot.dataset.cookbookMembership = row.url;
        slot.dataset.recipeName = row.name;
        if (row.image) slot.dataset.image = row.image;
        card.append(slot);
    }

    function openAction(slot, button, value) {
        const row = {...value, name:slot.dataset.recipeName, image:slot.dataset.image, quantity:value.cart.quantity};
        ui.openCard(row, button, dialog, () => window.dispatchEvent(new Event("recipe-cart-changed")));
    }

    function display(slot) {
        const entry = cache.get(slot.dataset.cookbookMembership);
        const group = slot.firstElementChild;
        const choice = slot.closest("[data-cookbook-menu-recipe]")?.querySelector("[data-cookbook-choice-cart]");
        if (choice) choice.hidden = !entry?.value?.has_choices || !entry.ready || expired;
        slot.hidden = entry?.value === null;
        if (slot.hidden) return;
        if (!group) return;
        ui.display(group, !expired && entry?.value, {failed:entry?.failed, changed:expired,
            accountMessage:"Account changed. Reload Cookbooks."});
        const waiting = group.querySelector("button[aria-busy=true]");
        if (waiting && entry?.ready && !expired) {
            waiting.removeAttribute("aria-busy");
            if (waiting === document.activeElement && nearby.has(slot)) openAction(slot, waiting, entry.value);
        }
    }

    function cancel() {
        clearTimeout(timer);
        timer = null;
        request?.abort();
        request = null;
    }

    function accountChanged(denied = false) {
        if (expired) return true;
        if (!denied && viewer === (document.body.dataset.viewerUserId || "")) return false;
        cancel();
        cache.clear();
        expired = true;
        for (const group of slots.values()) for (const slot of group) display(slot);
        return true;
    }

    function queue() {
        if (timer || request || !nearby.size || page.hidden || document.hidden || expired) return;
        timer = setTimeout(load, 45);
    }

    async function load() {
        timer = null;
        if (accountChanged() || page.hidden || document.hidden) return;
        window.syncAppLocalCalendarDate?.();
        const urls = new Set();
        for (const slot of nearby) {
            const url = slot.dataset.cookbookMembership;
            const entry = cache.get(url);
            if (!entry?.ready && !entry?.failed) urls.add(url);
            if (urls.size === 24) break;
        }
        if (!urls.size) return;
        const controller = request = new AbortController();
        let states;
        try {
            const response = await fetch("/api/cookbooks/membership?viewer_user_id=" + encodeURIComponent(viewer), {
                method:"POST", headers:{"Content-Type":"application/json"}, cache:"no-store",
                signal:controller.signal, body:JSON.stringify({urls:[...urls]})
            });
            if (controller.signal.aborted) return;
            if ([401,403].includes(response.status)) return accountChanged(true);
            if (response.ok) states = (await response.json()).recipes;
        } catch { /* Keep verified labels and offer Retry. */ }
        if (controller.signal.aborted || accountChanged()) return;
        request = null;
        for (const url of urls) {
            const value = states?.[url];
            const ok = value === null || (value?.url && ui.valid(value.cart, value.meal_plan) &&
                Number.isFinite(value.cart.quantity) && value.cart.quantity > 0 && typeof value.has_ingredients === "boolean");
            cache.set(url, ok ? {value, ready:true} : {value:cache.get(url)?.value, failed:true});
            slots.get(url)?.forEach(display);
        }
        queue();
    }

    function refresh() {
        cancel();
        if (accountChanged()) return;
        for (const entry of cache.values()) entry.ready = entry.failed = false;
        queue();
    }

    function enter(id, mode) {
        const key = [id, mode === "manage" || mode === "tools"].join("/");
        if (book === key) return;
        book = key;
        cancel();
        cache.clear();
        queue();
    }

    const observer = new IntersectionObserver(entries => {
        for (const {target, isIntersecting} of entries) {
            if (!isIntersecting || !page.contains(target)) {
                nearby.delete(target);
                continue;
            }
            nearby.add(target);
            if (!target.firstElementChild) {
                const group = template.content.firstElementChild.cloneNode(true);
                group.dataset.bookActions = "";
                group.dataset.recipeName = target.dataset.recipeName;
                group.setAttribute("aria-label", "Shopping and meal plan · " + group.dataset.recipeName);
                target.append(group);
            }
            display(target);
        }
        queue();
    }, {root:page.closest("[data-app-content]"), rootMargin:"350px"});

    function track(slot) {
        const url = slot.dataset.cookbookMembership;
        if (!page.contains(slot)) {
            observer.unobserve(slot);
            nearby.delete(slot);
            const group = slots.get(url);
            group?.delete(slot);
            if (!group?.size) slots.delete(url);
            return;
        }
        if (!slots.has(url)) slots.set(url,new Set());
        if (slots.get(url).has(slot)) return;
        slots.get(url).add(slot);
        observer.observe(slot);
    }

    const changes = new MutationObserver(records => {
        for (const record of records) {
            if (record.target.closest(selector)) continue;
            for (const node of [...record.addedNodes,...record.removedNodes]) {
                if (node.nodeType !== 1) continue;
                if (node.matches(selector)) track(node);
                else node.querySelectorAll(selector).forEach(track);
            }
        }
    });
    changes.observe(page, {subtree:true, childList:true});
    page.querySelectorAll(selector).forEach(track);
    const visibility = new MutationObserver(refresh);
    visibility.observe(page, {attributeFilter:["hidden"]});
    visibility.observe(document.body, {attributeFilter:["data-viewer-user-id"]});
    ui.watch(refresh, () => !page.hidden && !document.hidden, lifetime.signal);
    window.addEventListener("pagehide", event => {
        cancel();
        if (event.persisted) return;
        lifetime.abort();
        changes.disconnect();
        visibility.disconnect();
        observer.disconnect();
    }, {signal:lifetime.signal});

    page.addEventListener("focusout", event => {
        if (event.target.matches("[data-cookbook-membership] button")) event.target.removeAttribute("aria-busy");
    }, {signal:lifetime.signal});
    page.addEventListener("click", event => {
        const button = event.target.closest("button");
        const slot = button?.closest(selector);
        if (!slot) return;
        event.stopPropagation();
        if (accountChanged()) return;
        if (button.hasAttribute("data-retry-membership")) return refresh();
        const entry = cache.get(slot.dataset.cookbookMembership);
        if (entry?.failed || !entry?.value) return;
        if (entry.ready) return openAction(slot, button, entry.value);
        // A tap just after saving or returning to this tab must use the refreshed state.
        button.focus({preventScroll:true});
        button.setAttribute("aria-busy", "true");
        queue();
    }, {signal:lifetime.signal});
    return {addActions, enter, refresh, hasChoices:url => cache.get(url)?.ready && cache.get(url).value?.has_choices};
}
