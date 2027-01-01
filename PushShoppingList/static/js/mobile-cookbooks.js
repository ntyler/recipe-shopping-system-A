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
    const viewer = document.body.dataset.viewerUserId;
    // One shared popover keeps the picker outside the clipped, virtualized cards.
    const picker = element("div", null, "cb-card-picker");
    picker.id = "cbCardRestaurantPicker";
    picker.setAttribute("role", "dialog");
    picker.setAttribute("popover", "manual");
    picker.hidden = true;
    root.append(picker);
    let closePicker;
    const restaurantUI = {sheet, options, modal, alertSheet, element, button, normalize, externalLink, recipeCount,
        restaurantChanged, recipeLinksChanged() {
            // A shared recipe's source can affect more than one cookbook's count.
            window.recipeLibrary?.invalidate();
            if (current || sheet.open) books = libraryRequest = insightBooks = null;
            else invalidate();
        }, assignmentChanged(id, enabled) {
            if (current?.id === id) current.autoAssignRestaurant = enabled;
        }};
    const membership = window.RecipeCollectionActions(page, "cookbook", changed => selection.status(changed));
    const selection = cookbookRecipeSelection(detail, membership,
        async signal => (await get("library", "", signal)).books, afterMove);

    function addActions(card, row) {
        membership.addActions(card, row);
        selection.add(card, row);
    }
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
    const createCard = button("Create Cookbook", () => edit(), "cb-create-card");
    createCard.setAttribute("aria-haspopup", "dialog");
    createCard.prepend(find('[data-cb="new"] svg').cloneNode(true));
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

    function restaurantChanged(result) {
        // A directory edit can affect several cards. Rebuild the index on return
        // without losing the open cookbook's filters, tabs or scroll position.
        books = libraryRequest = insightBooks = null;
        if (current) Object.assign(current, {
            restaurantName: result.restaurant.name || "", restaurantId: result.restaurantId, linkedId: result.linkedId,
        });
        if (current && data) renderDetailHeader();
    }

    function viewerUrl(path) {
        return path + "?viewer_user_id=" + encodeURIComponent(viewer);
    }

    function restaurantButton(control, book) {
        if (book.system) {
            control.hidden = true;
            control.onclick = null;
            return;
        }
        const onCard = !!control.closest(".cb-card") && !!viewer;
        const name = book.restaurantName;
        control.hidden = !name && !onCard;
        if (onCard) {
            const label = name || "Select restaurant";
            control.querySelector("span").textContent = label;
            control.classList.toggle("cb-unassigned", !name);
            control.title = (name && !book.linkedId ? "Menu match · " : "") + label;
            control.setAttribute("aria-label", "Restaurant for " + book.name + ", " + label);
            control.setAttribute("aria-controls", picker.id);
            control.setAttribute("aria-expanded", "false");
            control.onclick = () => control.getAttribute("aria-expanded") === "true"
                ? closePicker() : pickRestaurant(book, control);
            return;
        }
        if (!name) return;
        const key = text => normalize(text).replace(/[^\p{L}\p{N}]+/gu, "");
        control.querySelector("span").textContent = key(name) === key(book.name) ? "Restaurant info" : name;
        control.title = (book.linkedId ? "" : "Menu match · ") + name;
        control.setAttribute("aria-label", "Restaurant info for " + name);
        control.disabled = !viewer;
        control.onclick = () => openRestaurant(book, control);
    }

    function indexBook(book) {
        if (book.system) {
            book.menu = false;
            book.restaurantName = book.restaurantId = book.linkedId = "";
        }
        book.search = normalize([book.name, book.restaurantName, book.menuName, ...book.titles].join(" "));
    }

    function cardCount(item, book) {
        const count = item.querySelector(".cb-recipe-count");
        if (!viewer || !book.restaurantId || !book.count || !Number.isInteger(book.linkedRecipeCount)) {
            count.textContent = recipeCount(book.count);
            return;
        }
        const label = book.linkedRecipeCount + " of " + recipeCount(book.count) + " linked";
        const control = button(label, () => {
            const endpoint = viewerUrl("/api/cookbooks/" + encodeURIComponent(book.id) + "/restaurant/recipes");
            manageCookbookRecipeLinks(restaurantUI, book, endpoint);
        }, "cb-manage-links");
        control.title = "Manage recipe links for " + book.name;
        control.setAttribute("aria-haspopup", "dialog");
        const progress = element("progress");
        progress.max = book.count;
        progress.value = book.linkedRecipeCount;
        progress.setAttribute("aria-hidden", "true");
        control.append(progress);
        count.replaceChildren(control);
    }

    function cardPicker(control, label, loading, retry) {
        closePicker?.();
        const events = new AbortController();
        const {signal} = events;
        const status = element("div", loading, "cb-picker-status");
        status.setAttribute("role", "status");
        picker.replaceChildren(status);
        picker.setAttribute("aria-label", label);
        picker.hidden = false;
        picker.showPopover?.({source:control});
        control.setAttribute("aria-expanded", "true");

        function close(focus = false) {
            if (signal.aborted) return;
            events.abort();
            closePicker = null;
            picker.hidePopover?.();
            picker.hidden = true;
            control.setAttribute("aria-expanded", "false");
            if (focus) control.focus({preventScroll:true});
        }
        closePicker = close;
        function position(event) {
            let rect = control.getBoundingClientRect();
            const viewport = window.visualViewport;
            const top = (viewport?.offsetTop || 0) + 8;
            const bottom = top + (viewport?.height || innerHeight) - 16;
            if (!rect.width) return close();
            // On phones the keyboard can push the card outside the visible viewport.
            const keyboard = viewport?.height < innerHeight && picker.contains(document.activeElement);
            if (!keyboard && (rect.bottom < top || rect.top > bottom)) {
                if (event?.type !== "resize") return close();
                control.scrollIntoView({block:"center", behavior:"instant"});
                rect = control.getBoundingClientRect();
            }
            const left = Math.min(rect.left, innerWidth - picker.offsetWidth - 8);
            const below = bottom - rect.bottom - 6;
            const above = rect.top - top - 6;
            const flip = below < 320 && above > below;
            picker.style.maxHeight = Math.min(bottom - top, Math.max(150, flip ? above : below)) + "px";
            picker.style.left = Math.max(8, left) + "px";
            const y = flip ? rect.top - picker.offsetHeight - 6 : rect.bottom + 6;
            picker.style.top = Math.max(top, Math.min(y, bottom - picker.offsetHeight)) + "px";
        }
        const dismiss = event => {
            if (!picker.contains(event.target) && !control.contains(event.target)) close();
        };
        document.addEventListener("pointerdown", dismiss, {signal, capture:true});
        document.addEventListener("focusin", dismiss, {signal});
        scroller.addEventListener("scroll", position, {signal, passive:true});
        window.addEventListener("resize", position, {signal});
        window.visualViewport?.addEventListener("resize", position, {signal});
        window.visualViewport?.addEventListener("scroll", position, {signal});
        document.addEventListener("keydown", event => {
            if (event.key === "Escape") {
                event.preventDefault();
                close(true);
            }
        }, {signal});
        position();

        function error(message) {
            if (signal.aborted) return;
            status.textContent = message;
            status.setAttribute("role", "alert");
            picker.replaceChildren(status, button("Try again", retry));
            position();
        }
        const observer = new ResizeObserver(position);
        observer.observe(picker);
        signal.addEventListener("abort", () => observer.disconnect());
        return {close, signal, status, position, error};
    }

    function menuButton(item, book) {
        item.querySelector(".cb-menu-badge").hidden = !book.menu;
        const control = item.querySelector(".cb-menu-picker");
        if (!control || !viewer || book.system) return;
        const label = book.menuName || "Select menu";
        control.hidden = false;
        control.title = label;
        control.querySelector("span").textContent = label;
        control.classList.toggle("cb-unassigned", !book.menu);
        control.setAttribute("aria-label", "Restaurant menu for " + book.name + ", " + label);
        control.setAttribute("aria-controls", picker.id);
        control.setAttribute("aria-expanded", "false");
        control.onclick = () => control.getAttribute("aria-expanded") === "true"
            ? closePicker() : pickMenu(book, control);
    }

    async function pickMenu(book, control) {
        const url = viewerUrl("/api/cookbooks/" + encodeURIComponent(book.id) + "/restaurant-menu");
        const {close, signal, status, position, error} = cardPicker(control, "Restaurant menu for " + book.name,
            "Loading menus…", () => pickMenu(book, control));

        async function save(id) {
            if (signal.aborted || control.disabled) return;
            if (id === book.menuChoice || (id && id === book.menuId)) return close(true);
            control.disabled = true;
            control.setAttribute("aria-busy", "true");
            status.textContent = "Saving menu…";
            picker.replaceChildren(status);
            try {
                const response = await cookbookRequest(url, id === "" ? "DELETE" : "PUT",
                    JSON.stringify({previous_id:book.menuChoice, menu_id:id, restore:id === null}));
                Object.assign(book, await response.json());
                control.disabled = false;
                close(true);
                showRecipeQuantityUpdatedMessage("", "", "", book.menu ? "Menu linked." : "Menu link removed.");
                if (book === current || !book.titles) return invalidate();
                indexBook(book);
                if (book.node) menuButton(book.node, book);
                insightBooks = null;
                if (search.value && !library.hidden) renderLibrary();
                else renderInsights();
            } catch (err) {
                if (signal.aborted) showRecipeQuantityUpdatedMessage("", "", "", err.message);
                else error(err.message);
            } finally {
                control.disabled = false;
                control.removeAttribute("aria-busy");
            }
        }
        try {
            const source = await (await cookbookRequest(url, "GET")).json();
            if (signal.aborted) return;
            if (source.menuChoice !== book.menuChoice || source.menuId !== book.menuId) {
                status.textContent = "This menu changed. Refresh to see the latest choice.";
                picker.append(button("Refresh", () => invalidate()));
                return;
            }
            const dates = new Intl.DateTimeFormat(undefined, {dateStyle:"medium", timeStyle:"short"});
            for (const item of source.choices) {
                const date = new Date(item.date);
                const count = item.count == null ? "" : item.count + (item.count === 1 ? " dish" : " dishes");
                item.detail = [item.restaurant, count, Number.isNaN(date.valueOf()) ? "" : dates.format(date)]
                    .filter(Boolean).join(" · ");
            }
            const priority = item => item.id === source.menuId ? 0 :
                item.restaurant && item.restaurant === book.restaurantName ? 1 : 2;
            source.choices.sort((a, b) => priority(a) - priority(b) || collator.compare(a.name, b.name));
            picker.replaceChildren();
            cookbookRestaurantChoices(picker, restaurantUI, source, {
                quick:true, menu:true, select:item => save(item.id),
            });
            picker.append(button("AI Restaurant Menu Studio", () => {
                location.assign("/cookbooks/" + encodeURIComponent(book.id) + "/menu-builder");
            }));
            if (source.menu) picker.append(button("View linked menu", () => {
                close();
                go(book, "menu");
            }));
            if (source.originalId && source.menuChoice !== null)
                picker.append(button("Restore original menu", () => save(null)));
            if (source.menu || source.menuChoice)
                picker.append(button("Remove menu link", () => save(""), "cb-unlink"));
            position();
        } catch (err) { error(err.message); }
    }

    async function pickRestaurant(book, control) {
        const endpoint = "/api/cookbooks/" + encodeURIComponent(book.id) + "/restaurant";
        const url = viewerUrl(endpoint);
        const {close, signal, status, position, error} = cardPicker(control, "Restaurant for " + book.name,
            "Loading restaurants…", () => pickRestaurant(book, control));
        function offerRecipeUpdate() {
            if (!book.count || page.hidden || library.hidden || sheet.open || closePicker) return;
            previewCookbookAssignment(restaurantUI, book, {
                restaurantId:book.linkedId, linkedId:book.linkedId, applyRestaurantUrl:viewerUrl(endpoint + "/recipes"),
            });
        }
        async function save(id, created = false) {
            if (control.disabled) return;
            // Reselecting a restaurant lets someone apply it after previously skipping the prompt.
            if (id === book.linkedId) {
                close(true);
                if (id) offerRecipeUpdate();
                return;
            }
            control.disabled = true;
            control.setAttribute("aria-busy", "true");
            if (!signal.aborted) {
                status.textContent = "Saving restaurant…";
                picker.replaceChildren(status);
                position();
            }
            try {
                const response = await cookbookRequest(url, id ? "PUT" : "DELETE",
                    JSON.stringify({restaurant_id:id, previous_id:book.linkedId}));
                const result = await response.json();
                Object.assign(book, {restaurantName:result.restaurant.name || "", restaurantId:result.restaurantId,
                    linkedRecipeCount:result.linkedRecipeCount,
                    linkedId:result.linkedId, autoAssignRestaurant:result.autoAssignRestaurant});
                indexBook(book);
                control.disabled = false;
                const ask = id && book.count && (created || !signal.aborted);
                close(true);
                restaurantButton(control, book);
                cardCount(book.node, book);
                if (search.value && !library.hidden) renderLibrary();
                if (ask) return offerRecipeUpdate();
                const removed = book.restaurantName ? "Link removed. Showing menu match · " + book.restaurantName :
                    "Restaurant link removed.";
                showRecipeQuantityUpdatedMessage("", "", "", id ? "Restaurant linked." : removed);
            } catch (err) {
                if (signal.aborted) showRecipeQuantityUpdatedMessage("", "", "", err.message);
                else error(err.message);
            } finally {
                control.disabled = false;
                control.removeAttribute("aria-busy");
            }
        }
        async function create(query) {
            try {
                const result = await (await cookbookRequest(url + "&view=create", "GET")).json();
                if (signal.aborted) return;
                close(true);
                openCookbookRestaurantEditor(null, control, result, query, "Create and link", detail => {
                    if (!control.isConnected || library.hidden || page.hidden) return;
                    const id = recipeRestaurantRecordId(detail.restaurant);
                    if (id) save(id, true);
                    else pickRestaurant(book, control);
                }, err => { modal("Add restaurant"); alertSheet(err.message); });
            } catch (err) { error(err.message); }
        }
        try {
            const source = await (await cookbookRequest(url + "&view=choices", "GET")).json();
            if (signal.aborted) return;
            if (source.linkedId !== book.linkedId) {
                status.textContent = "This cookbook changed. Refresh to see the latest restaurant.";
                picker.append(button("Refresh", () => invalidate()));
                position();
                return;
            }
            picker.replaceChildren();
            cookbookRestaurantChoices(picker, restaurantUI, source, {
                quick:true, create, select:item => save(item.id),
            });
            if (source.restaurant.name) {
                const info = button("Restaurant info", () => {
                    close(true);
                    openRestaurant(book, info);
                });
                picker.append(info);
            }
            if (source.linkedId) picker.append(button("Remove restaurant link", () => save(""), "cb-unlink"));
            position();
        } catch (err) { error(err.message); }
    }

    async function openRestaurant(book, control, choose = false) {
        const url = viewerUrl("/api/cookbooks/" + encodeURIComponent(book.id) + "/restaurant");
        modal(book.restaurantName || "Restaurant");
        const loading = element("div", "Loading…");
        loading.setAttribute("role", "status");
        options.append(loading);
        try {
            const result = await (await cookbookRequest(url, "GET")).json();
            if (!sheet.open || !options.contains(loading)) return;
            const source = {book, restaurant:result.restaurant, links:[], banner:{...result, restaurantUrl:url}};
            const actions = bindCookbookRestaurantInfo(control, source, restaurantUI, () => invalidate());
            if (choose) actions.chooseRestaurant();
            else actions.showInfo();
        } catch (error) {
            if (!options.contains(loading)) return;
            loading.remove();
            alertSheet(error.message);
        }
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
        link.textContent = book.name;
        restaurantButton(item.querySelector(".cb-restaurant"), book);
        cardCount(item, book);
        const img = image(book);
        if (img) item.querySelector(".cb-cover").append(img);
        menuButton(item, book);
        const more = item.querySelector(".cb-more");
        more.setAttribute("aria-label", "Actions for " + book.name);
        more.onclick = () => actions(book);
        return item;
    }

    function renderLibrary(reset = false) {
        closePicker?.();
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
        // Append the action after pagination so it never counts as a cookbook.
        createCard.remove();
        const pageBooks = collection.render(shown, reset);
        if (!manager && !query && pageBooks.at(-1) === shown.at(-1)) grid.append(createCard);
        const empty = find(".cb-empty");
        empty.hidden = !!shown.length || (!list && createCard.isConnected);
        empty.querySelector("h3").textContent = books.length ? "No matching cookbooks" : "Create your first cookbook";
        empty.querySelector("p").textContent = books.length ? "Try another cookbook, restaurant or recipe name." :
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

    function importRecipes(book, target = "importPage") {
        sheet.close();
        if (book) {
            ensureImportCookbookMenuOption(book);
            setImportCookbookDestination({cookbookId: book.id, cookbookName: book.name});
        }
        const origin = book ? "cookbook" : "import";
        if (document.getElementById(target)) openAppPage(target, {importOrigin:origin});
        else {
            const link = new URL("/", location.origin);
            if (book) {
                link.searchParams.set("import_from", origin);
                link.searchParams.set("import_book", book.id);
                link.searchParams.set("import_name", book.name);
            }
            link.hash = target;
            location.assign(link);
        }
    }

    async function afterMove() {
        const legacy = lazySectionElement("cookbooks");
        if (legacy) legacy.dataset.lazyLoaded = "";
        window.recipeLibrary?.invalidate();
        const top = scroller.scrollTop;
        const id = current?.id;
        browser?.remember();
        await invalidate();
        if (page.hidden || id !== current?.id) return;
        scroller.scrollTop = top;
        showRecipeQuantityUpdatedMessage("", "", "", "Recipes moved.");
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
            if (url.split("?")[0] === "/api/cookbooks") {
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

    function restaurantField(form, book, onSelect, dialog = sheet) {
        const field = find("#cbRestaurantField").content.firstElementChild.cloneNode(true);
        const trigger = field.querySelector("button");
        const value = field.querySelector("#cbRestaurantValue");
        const panel = field.querySelector("#cbRestaurantOptions");
        if (!dialog) {
            field.querySelector("#cbRestaurantLabel").id = "imRestaurantLabel";
            value.id = "imRestaurantValue";
            panel.id = "imRestaurantOptions";
            trigger.setAttribute("aria-labelledby", "imRestaurantLabel imRestaurantValue");
            trigger.setAttribute("aria-controls", panel.id);
        }
        const hint = element("small", "", "cb-source-note");
        const previous = book?.linkedId || "";
        let selected = previous;
        let selectedName = previous ? book.restaurantName : "";
        const suggestion = !previous && book?.restaurantName;
        const url = viewerUrl("/api/cookbooks/restaurant-options");
        field.append(hint);
        form.append(field);

        function sync() {
            value.textContent = selected ? selectedName || "Unavailable restaurant" : "Select restaurant";
            hint.textContent = selected
                ? (book?.autoAssignRestaurant === false ? "Automatic assignment is off." :
                    "New recipes will use this restaurant. Existing recipes keep their sources.")
                : suggestion ? "Menu match · " + suggestion : previous ? "The cookbook will use its menu source." : "";
            hint.hidden = !hint.textContent;
            onSelect(selected, selected !== previous);
        }
        function close() {
            panel.hidden = true;
            panel.replaceChildren();
            trigger.setAttribute("aria-expanded", "false");
            trigger.focus({preventScroll:true});
        }
        function select(item) {
            selected = item.id;
            selectedName = item.name;
            sync();
            close();
        }
        async function load(view, show) {
            const loading = element("div", "Loading…", "cb-source-note");
            loading.setAttribute("role", "status");
            panel.replaceChildren(loading);
            const active = () => (!dialog || dialog.open) && loading.isConnected;
            try {
                const result = await (await cookbookRequest(url + "&view=" + view, "GET")).json();
                if (!active()) return;
                loading.remove();
                show(result);
            } catch (error) {
                if (active()) loading.textContent = error.message;
            }
        }
        function create(query) {
            load("create", result => {
                openCookbookRestaurantEditor(dialog, trigger, result, query || suggestion || "", "Create restaurant", detail => {
                    if (!field.isConnected || (dialog && page.hidden)) return;
                    dialog?.showModal();
                    const id = recipeRestaurantRecordId(detail.restaurant);
                    if (id) select({id, name:recipeRestaurantRecordName(detail.restaurant)});
                    else expand();
                }, error => {
                    dialog?.showModal();
                    close();
                    hint.hidden = false;
                    hint.textContent = error.message;
                });
            });
        }
        function expand() {
            trigger.setAttribute("aria-expanded", "true");
            panel.hidden = false;
            load("choices", ({choices}) => {
                cookbookRestaurantChoices(panel, restaurantUI, {
                    choices, restaurantId:selected || (suggestion && book.restaurantId), linkedId:selected,
                }, {inline:true, create, select});
            });
        }
        panel.onkeydown = event => {
            if (event.key === "Escape") {
                event.preventDefault();
                close();
            } else if (event.target.type === "search" && ["ArrowDown", "Enter"].includes(event.key)) {
                event.preventDefault();
                const rows = panel.querySelectorAll("label:not([hidden]) input");
                if (event.key === "Enter" && rows.length === 1) rows[0].click();
                else rows[0]?.focus();
            }
        };
        trigger.onclick = () => panel.hidden ? expand() : close();
        sync();
        return select;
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
        form.append(label);
        let change;
        if (viewer && !book?.system) restaurantField(form, book, (id, changed) => {
            change = changed ? {id} : null;
            if (book) save.textContent = changed ? "Save changes" : "Save name";
        });
        form.append(save);
        form.onsubmit = event => {
            event.preventDefault();
            const url = book ? "/api/cookbooks/" + encodeURIComponent(book.id) + "/rename" : "/api/cookbooks";
            const values = new FormData(form);
            if (change) {
                values.set("restaurant_id", change.id);
                values.set("previous_id", book?.linkedId || "");
            }
            submit(save, change ? viewerUrl(url) : url, values, "POST",
                !book ? "Cookbook created." : change ? "Cookbook updated." : "Cookbook renamed.");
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
        if (viewer && !book.system) options.append(button("Linked Menus", () => go(book, "linked")));
        if (viewer && book.count) options.append(button("Generate missing images", () => {
            sheet.close();
            window.importActivity.images(book.id);
        }));
        if (viewer && !book.system) {
            if (current && !banner.hidden) {
                options.append(button("Restaurant info", () => banner.querySelector(".cb-info").click()));
            } else {
                const control = (current ? detail : book.node).querySelector(".cb-restaurant");
                options.append(button(book.linkedId ? "Change restaurant" : "Link restaurant",
                    () => {
                        if (current) return openRestaurant(book, control, true);
                        sheet.close();
                        control.click();
                    }));
            }
        }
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
        if (!menu.hidden) recommendations?.addOrderAction(row);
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

    const menu = find(".cb-menu");
    const linked = find(".cb-linked");
    let linkedLibrary;
    let cancelSwitch, checkAfterDialog = false;
    function updateRestaurantMenu() {
        if (page.querySelector("dialog[open]") || document.querySelector(".ma-stack dialog[open]")) {
            checkAfterDialog = true;
            return;
        }
        checkAfterDialog = false;
        invalidate();
    }
    document.addEventListener("close",()=>{ if (checkAfterDialog) updateRestaurantMenu(); },true);
    let checkingMenu=false;
    function publicationKey(saved) {
        const {active,scheduled,previous}=saved;
        return JSON.stringify([active?.id,active?.key,active?.latest,active?.title,active?.mode,active?.sections,
            scheduled?.target?.key,scheduled?.at,previous?.id,previous?.key,saved.schedule]);
    }
    async function recheckMenu() {
        const saved=data?.book?.publication;
        if (!viewer || !saved || checkingMenu || document.hidden || page.hidden || detail.hidden ||
                (linked.hidden && menu.hidden)) return;
        checkingMenu=true;
        try {
            const fresh=await ActiveMenus.watch(saved.book);
            if (saved===data?.book?.publication && publicationKey(fresh)!==publicationKey(saved)) updateRestaurantMenu();
        } catch { /* Keep the current selection visible while offline. */ }
        finally { checkingMenu=false; }
    }
    document.addEventListener("visibilitychange",recheckMenu);
    window.setInterval(recheckMenu,60000);
    window.addEventListener("active-menu-change",({detail:event})=>{
        if (event.book && current && current.id!==event.book) {
            books=libraryRequest=insightBooks=null;
            return;
        }
        updateRestaurantMenu();
    });
    const banner = find(".cb-banner");
    let recommendations;

    function menuDish(row) {
        const item = find("#cbDish").content.firstElementChild.cloneNode(true);
        const title = item.querySelector(".cb-dish-title");
        title.textContent = row.name;
        if (row.url) {
            title.href = recipeEditPageUrl(row.url);
            title.dataset.recipeUrl = row.url;
            title.onclick = event => {
                if (event.metaKey || event.ctrlKey || event.shiftKey) return;
                event.preventDefault();
                openRecipeEditPageFallback(title, row.url);
            };
        }
        const price = item.querySelector(".cb-dish-price");
        if (row.inferred) price.before(element("small", "AI inferred", "cb-inferred"));
        if (row.aiImage) price.before(element("small", "AI image", "cb-inferred"));
        if (row.spicy) price.before(element("small","Spicy","cb-inferred"));
        for (const tag of row.dietary || []) price.before(element("small",tag,"cb-inferred"));
        if (row.description) price.before(element("p", row.description));
        if (row.price) price.append(element("strong", row.price));
        if (row.orderUrl) price.append(externalLink("Order online ↗", row.orderUrl));

        const placeholder = () => find("#cbNoPhoto").content.cloneNode(true);
        const photo = cookbookImage(row, "196px");
        if (photo) {
            photo.loading = "lazy";
            photo.onerror = () => photo.replaceWith(placeholder());
            if (row.srcset) photo.srcset = row.srcset;
            photo.src = row.image;
        }
        const tools = item.querySelector(".cb-dish-tools");
        tools.before(photo || placeholder());
        if (!row.url) {
            tools.remove();
            return item;
        }
        const more = tools.querySelector("button");
        more.setAttribute("aria-label", "Actions for " + row.name);
        more.onclick = () => recipeActions(row);
        membership.addActions(tools, row);
        tools.append(more);
        selection.add(item, row);
        return item;
    }

    // The app shell owns scrolling. Only the horizontal category bar covers the feed.
    function menuTop() {
        const side = menu.querySelector(".cb-menu-side");
        const stacked = side.offsetWidth === side.parentElement.clientWidth;
        return scroller.getBoundingClientRect().top + (stacked ? side.offsetHeight : 0);
    }

    function highlightCategory(group) {
        const nav = menu.querySelector("nav");
        const active = nav.querySelector("[aria-current]");
        const target = nav.querySelector('[aria-controls="' + group.id + '"]');
        if (active === target) return;
        active?.removeAttribute("aria-current");
        target.setAttribute("aria-current", "location");
        const bounds = nav.getBoundingClientRect();
        const rect = target.getBoundingClientRect();
        if (rect.top < bounds.top) nav.scrollTop += rect.top - bounds.top;
        else if (rect.bottom > bounds.bottom) nav.scrollTop += rect.bottom - bounds.bottom;
        if (rect.left < bounds.left) nav.scrollLeft += rect.left - bounds.left;
        else if (rect.right > bounds.right) nav.scrollLeft += rect.right - bounds.right;
    }

    let menuFrame;
    function trackMenu() {
        if (menuFrame || menu.hidden || detail.hidden || page.hidden) return;
        menuFrame = requestAnimationFrame(() => {
            menuFrame = null;
            if (menu.hidden || detail.hidden || page.hidden) return;
            const groups = menu.querySelectorAll(detail.classList.contains("is-selecting")
                ? "details:not([hidden])" : ".cb-suggestions:not([hidden]), details:not([hidden])");
            if (!groups.length) return;
            const top = menuTop() + 12;
            const atEnd = scroller.scrollTop > 0 && scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 1;
            let current = groups[0];
            for (const group of groups) {
                if (!atEnd && group.getBoundingClientRect().top > top) break;
                current = group;
                // A short category near the end may not have room to reach the top.
                if (atEnd && group.querySelector("summary,h3") === document.activeElement &&
                    group.getBoundingClientRect().top >= top - 12) break;
            }
            highlightCategory(current);
        });
    }
    new ResizeObserver(trackMenu).observe(menu);

    function jumpTo(node, focus) {
        scroller.scrollTop += node.getBoundingClientRect().top - menuTop();
        focus.focus({preventScroll:true});
        trackMenu();
    }

    function menuSection(row) {
        return row.section || row.category || "Menu";
    }

    function renderMenu() {
        if (menu.childElementCount) return;
        const sectionKey = scope + "sections:" + current.id + (data.book.menuChoice ? ":" + data.book.menuChoice : "");
        let collapsed;
        try { collapsed = new Set(JSON.parse(safeStorageGet(sessionStorage, sectionKey) || "[]")); }
        catch { collapsed = new Set(); }

        menu.append(find("#cbMenu").content.cloneNode(true));
        const links = menu.querySelector(".cb-menu-links");
        if (data.book.publication && viewer) links.before(ActiveMenus.bar(data.book.publication,data.book.menuName));
        if (data.menuRows && !data.links.length && !data.book.publication?.closed) links.append(element("strong", data.book.menuName));
        for (const link of data.links) links.append(externalLink(link.name, link.url));
        links.append(externalLink("AI Restaurant Menu Studio", "/cookbooks/" + encodeURIComponent(current.id) + "/menu-builder"));
        links.hidden = !links.childElementCount;

        const sections = new Map(data.sections.map(name => [name, []]));
        const recipes = data.menuRows ? new Map(data.cards.map(row => [row.url, row])) : null;
        for (const dish of data.menuRows || data.cards) {
            const row = recipes && dish.url ? {...recipes.get(dish.url), ...dish} : dish;
            const name = menuSection(row);
            if (!sections.has(name)) sections.set(name, []);
            sections.get(name).push(row);
        }
        const filter = menu.querySelector("input[type=search]");
        const nav = menu.querySelector("nav");
        const feed = menu.querySelector(".cb-menu-sections");
        const status = feed.querySelector(".cb-menu-status");
        const groups = [];
        for (const [name, rows] of sections) {
            if (!rows.length) continue;
            const group = find("#cbMenuSection").content.firstElementChild.cloneNode(true);
            const label = name === name.toUpperCase()
                ? name.toLowerCase().replace(/(^|\s)\p{L}/gu, c => c.toUpperCase()) : name;
            group.id = "cb-menu-section-" + groups.length;
            group.querySelector("summary span").textContent = label;
            const count = group.querySelector("summary small");
            count.textContent = rows.length;
            const section = {name, group, count, open:!collapsed.has(name)};
            group.open = section.open;
            group.ontoggle = () => {
                if (!group.isConnected || group.open === section.open) return;
                section.open = group.open;
                // Search temporarily expands matches without changing saved section preferences.
                if (!normalize(filter.value)) {
                    if (group.open) collapsed.delete(name);
                    else collapsed.add(name);
                    safeStorageSet(sessionStorage, sectionKey, JSON.stringify([...collapsed]));
                }
                if (!menu.hidden) selection.view();
                trackMenu();
            };
            section.jump = button(label, () => {
                group.open = true;
                jumpTo(group, group.querySelector("summary"));
                highlightCategory(group);
            });
            section.jump.setAttribute("aria-controls", group.id);
            nav.append(section.jump);
            const grid = group.querySelector(".cb-dishes");
            section.dishes = rows.map(row => {
                const item = menuDish(row);
                grid.append(item);
                return {row, item, text:normalize([name, row.name, row.description].join(" "))};
            });
            groups.push(section);
            feed.append(group);
        }
        if (!groups.length) {
            menu.querySelector(".cb-menu-side").hidden = true;
            status.hidden = false;
            status.textContent = data.book.publication?.closed ? "Closed now. No dishes are available for this service." :
                data.links.length ? "Open the linked menu above to view it." : "No menu items yet.";
            return;
        }
        if (data.banner?.ordersUrl && (!data.menuRows || data.menuRows.some(row => row.url))) {
            recommendations = menuRecommendations(data, groups, {
                feed, nav, find, element, button, modal, options, sheet, alertSheet, externalLink, recipeActions,
                jumpTo, trackMenu, scroller, menuTop,
            });
        }
        filter.oninput = () => {
            const query = normalize(filter.value);
            recommendations?.filter(!!query);
            let total = 0;
            for (const section of groups) {
                const {name, group, jump, count, dishes} = section;
                let matches = 0;
                for (const {item, text} of dishes) {
                    item.hidden = !text.includes(query);
                    if (!item.hidden) matches++;
                }
                group.hidden = jump.hidden = !matches;
                section.open = query ? !!matches : !collapsed.has(name);
                group.open = section.open;
                count.textContent = matches;
                total += matches;
            }
            status.hidden = !!total;
            status.textContent = total ? "" : "No matching dishes. Try another name, description or category.";
            scroller.scrollTop += Math.min(0, feed.getBoundingClientRect().top - menuTop());
            selection.view();
            trackMenu();
        };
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
        if (book === current && book && mode !== "manage" && data && !data.complete) {
            // Swap panes in place. Reopening the cookbook would restore an older Recipes scroll position.
            window.workspaceHistory?.update();
            if (scroller.scrollTop > 0) {
                // Reserve room for a shorter pane outside the detail grid, whose height selection manages.
                const below = scroller.scrollHeight - scroller.clientHeight - scroller.scrollTop;
                root.style.minHeight = Math.ceil(root.offsetHeight - below) + "px";
            }
            selectView(mode);
            return;
        }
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

    function closeLinkedLibrary() {
        linkedLibrary?.destroy();
        linkedLibrary = null;
        linked.replaceChildren();
        linked.hidden = true;
    }

    function showLinkedLibrary() {
        if (!linkedLibrary) {
            const book = current;
            const id = encodeURIComponent(book.id);
            const panel = find("#cbLinkedLibrary").content.firstElementChild.cloneNode(true);
            panel.dataset.source = viewerUrl("/api/cookbooks/" + id + "/linked-menus");
            linked.replaceChildren(panel);
            linkedLibrary = window.createMenuLibrary(panel, {
                id:book.id, name:book.name, builder:"/cookbooks/" + id + "/menu-builder?from=linked",
                invalidate,
                importMenu:target => importRecipes(book, target),
                updateCount(total) {
                    book.linkedMenuCount = total;
                    find("[data-linked-count]").textContent = "(" + total + ")";
                },
            });
        }
        linkedLibrary.open(false);
    }

    function selectView(mode) {
        const canLink = !!viewer && !current.system;
        const showLinked = mode === "linked" && canLink;
        const showMenu = mode === "menu" && current.menu;
        const view = showLinked ? "linked" : showMenu ? "menu" : "recipes";
        find(".cb-recipes").hidden = view !== "recipes";
        menu.hidden = !showMenu;
        linked.hidden = !showLinked;
        const managed = current.publication?.previous || current.publication?.scheduled;
        find(".cb-tabs").hidden = !current.menu && !showLinked && !(canLink && managed && current.linkedMenuCount);
        find('[data-cb="menu"]').hidden = !current.menu;
        find('[data-cb="linked"]').hidden = !canLink;
        find(".cb-select").hidden = showLinked;
        find("[data-linked-count]").textContent = "(" + current.linkedMenuCount + ")";
        for (const tab of find(".cb-tabs").children) {
            tab.setAttribute("aria-pressed", String(tab.dataset.cb === view));
        }
        if (showLinked) {
            selection.cancel(false);
            showLinkedLibrary();
        }
        if (showMenu) {
            if (!data.complete) renderMenu();
            trackMenu();
        }
        selection.view();
    }

    function renderDetailHeader() {
        // A linked restaurant can have a cover long before a menu or any recipes exist.
        const hasRestaurant = !!data.restaurant?.name;
        const showBanner = !current.system && (current.menu || hasRestaurant);
        const subtitle = detail.querySelector(".cb-restaurant");
        if (showBanner) subtitle.hidden = true;
        else restaurantButton(subtitle, current);
        banner.hidden = !showBanner || !!data.complete;
        if (!banner.hidden) {
            const categories = current.menu ? new Set((data.menuRows || data.cards).map(menuSection)).size : 0;
            renderCookbookBanner(banner, data, categories, restaurantUI);
        }
        const holder = find(".cb-recipes");
        holder.querySelector(".cb-get-started")?.remove();
        const empty = !banner.hidden && !data.book.count;
        holder.querySelector("#mobileBookRecipes").hidden = empty;
        if (!empty) return;
        const start = element("section", null, "cb-get-started");
        const actions = element("div");
        const name = data.restaurant.name || data.book.name;
        const canImport = viewer && root.dataset.menuImport !== "false";
        start.append(element("h3", "Let’s build your cookbook"),
            element("p", canImport ? "Add individual recipes or import a menu from " + name + "." :
                "Add your first recipe from " + name + "."), actions);
        actions.append(button("Add recipes", () => addRecipes(current), "cb-primary"));
        if (canImport) {
            const load = button("Import menu", () => importRecipes(current, "menuUrlPage"));
            load.dataset.planFeature = "menus";
            actions.append(load);
        }
        if (viewer && !current.menu) {
            const link = button("Link existing menu", () => pickMenu(current, link));
            link.setAttribute("aria-haspopup", "dialog");
            link.setAttribute("aria-expanded", "false");
            link.setAttribute("aria-controls", picker.id);
            actions.append(link);
        }
        holder.append(start);
    }

    function setDetailCards() {
        // The detail response owns menu availability, including after a picker change.
        Object.assign(current, data.book);
        current.menu = !current.system && data.book.menu === true;
        cancelSwitch?.();
        const publication = data.book.publication;
        cancelSwitch = ActiveMenus.timer(publication?.schedule?.until || publication?.scheduled?.at,updateRestaurantMenu,publication?.serverTime);
        renderDetailHeader();
        browser.setCards(data.cards, !!data.complete);
        if (!data.complete) {
            const snapshot = data;
            window.importResults?.display(find("[data-import-result]"), current.id, urls => {
                if (snapshot !== data) return;
                if (urls && find(".cb-recipes").hidden) selectView("recipes");
                browser.setCards(urls ? snapshot.cards.filter(row => urls.has(row.url)) : snapshot.cards);
            });
        }
    }

    function showDetail() {
        closeLinkedLibrary();
        find("[data-import-result]").hidden = true;
        recommendations?.destroy();
        recommendations = null;
        selection.enter(current);
        detail.querySelector(".cb-heading h2").textContent = current.name;
        const holder = find(".cb-recipes");
        browser?.destroy();
        find(".cb-menu").replaceChildren();
        holder.replaceChildren(find("#cbBrowser").content.cloneNode(true));
        browser = createMobileRecipeBrowser(holder.firstElementChild, {
            id: current.id, actions: recipeActions, add: () => addRecipes(current), addActions, results: selection.results,
            updateCount: count => { counter.textContent = recipeCount(count); },
        });
        setDetailCards();
    }

    let refreshOnOpen = false;
    async function open() {
        if (refreshOnOpen) {
            refreshOnOpen = false;
            return invalidate();
        }
        closePicker?.();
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
        root.style.minHeight = "";
        try {
            const id = decodeURIComponent(rawId || "");
            if (mode === "manage" || mode === "tools" || id !== current?.id) selection.leave();
            if ((mode === "manage" && id) || mode === "tools") {
                await manage(id);
                return;
            }
            if (!id) {
                pendingCards?.abort();
                pendingCards = null;
                library.hidden = false;
                selection.enter(null);
                closeLinkedLibrary();
                current = data = null;
                recommendations?.destroy();
                recommendations = null;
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
                    for (const book of books) indexBook(book);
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
                if (response.restaurant && !current.system) {
                    Object.assign(current, {restaurantName:response.restaurant.name,
                        restaurantId:response.banner?.restaurantId, linkedId:response.banner?.linkedId,
                        autoAssignRestaurant:response.banner?.autoAssignRestaurant});
                }
                showDetail();
                scroller.scrollTop = 0;
            }
            busy.hidden = true;
            detail.hidden = false;
            selectView(mode);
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
                setDetailCards();
                selectView(mode);
            }
            if (!page.hidden) browser.open();
        } catch (err) {
            if (ticket !== revision) return;
            selection.leave();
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

    function invalidate({defer = false} = {}) {
        if (defer && !page.hidden) {
            refreshOnOpen = true;
            return;
        }
        refreshOnOpen = false;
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
            renderLibrary();
        },
        recipes: () => go(current), menu: () => go(current, "menu"), linked: () => go(current, "linked"),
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
        if (!scroller.scrollTop) root.style.minHeight = "";
        trackMenu();
        topButton.hidden = page.hidden || scroller.scrollTop < scroller.clientHeight * 1.5;
    }, {passive:true});
    window.addEventListener("pageshow", event => { if (event.persisted) invalidate(); });
    root.hidden = false;
    window.mobileCookbooks = {
        active: () => true, open, invalidate, create: () => edit(), restaurantField,
        syncFavorite(url, favorite) {
            browser?.syncFavorite(url, favorite);
            recommendations?.favoriteChanged(url, favorite);
        },
    };
})();
