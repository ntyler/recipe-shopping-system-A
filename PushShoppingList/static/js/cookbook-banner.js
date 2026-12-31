function renderCookbookBanner(banner, data, categories, ui) {
    "use strict";
    const {sheet, options, modal, alertSheet, element, button, externalLink, recipeCount} = ui;
    const find = selector => banner.querySelector(selector);
    const restaurant = data.restaurant || {};
    const settings = data.banner || {};
    const name = restaurant.name || data.book.name;
    const links = restaurant.links || [];
    const site = links.find(link => link.name === "Website");
    const orders = links.filter(link => link !== site);
    const location = restaurant.location || restaurant.address;
    const maps = "https://www.google.com/maps/search/?api=1&query=" +
        encodeURIComponent(restaurant.address || location || "");

    find("h2").textContent = name;
    const logo = find(".cb-logo");
    logo.hidden = !restaurant.logo;
    logo.onerror = () => { logo.hidden = true; };
    if (restaurant.logo) logo.src = restaurant.logo;
    find(".cb-cuisine").textContent = (restaurant.cuisines || []).join(", ");
    find(".cb-status").textContent = restaurant.status || "";
    const pin = find(".cb-location a");
    pin.hidden = !location;
    pin.href = maps;
    pin.querySelector("span").textContent = location || "";
    pin.title = "View on map";
    find(".cb-banner-count").textContent = recipeCount(data.book.count) +
        (categories ? " · " + categories + (categories === 1 ? " category" : " categories") : "");

    const siteLink = find(".cb-site");
    siteLink.hidden = !site;
    if (site) siteLink.href = site.url;
    const orderLink = find("a.cb-order");
    orderLink.hidden = orders.length !== 1;
    if (orders.length === 1) {
        orderLink.href = orders[0].url;
        orderLink.title = orders[0].name;
    }
    const providers = find("button.cb-order");
    providers.hidden = orders.length < 2;
    providers.onclick = () => {
        modal("Order online");
        for (const link of orders) options.append(externalLink(link.name + " ↗", link.url));
    };
    const info = find(".cb-info");
    bindCookbookRestaurantInfo(info, data, ui, result => {
        data.restaurant = result.restaurant;
        settings.restaurantId = result.restaurantId;
        settings.linkedId = result.linkedId;
        settings.autoAssignRestaurant = result.autoAssignRestaurant;
        ui.restaurantChanged(result);
    });

    const art = find(".cb-banner-art");
    const cuisine = ui.normalize([...(restaurant.cuisines || []), name].join(" "));
    art.dataset.style = /\b(asian|japanese|chinese|korean|thai|vietnamese|ramen|pho|noodles?|sushi)\b/.test(cuisine)
        ? "bowl" : /\b(italian|pizza|pizzeria)\b/.test(cuisine) ? "pizza" : "plate";
    function showArt(target = art, collage = settings.coverMode === "collage") {
        const sources = collage ? [] : [settings.cover, restaurant.hero].filter(Boolean);
        function photo(src, onerror) {
            const img = element("img");
            img.alt = "";
            img.referrerPolicy = "no-referrer";
            img.onerror = () => { if (target.contains(img)) onerror(img); };
            img.src = src;
            return img;
        }
        function next() {
            if (sources.length) {
                target.replaceChildren(photo(sources.shift(), next));
                return;
            }
            // Prefer different sections so one appetizer doesn't dominate the cover.
            const sections = new Map();
            const images = [];
            for (const row of data.cards) {
                if (!row.image) continue;
                if (!sections.has(row.section)) sections.set(row.section, row.image);
                images.push(row.image);
            }
            const choices = [...new Set([...sections.values(), ...images])].slice(0, 6);
            function replace(img) {
                if (choices.length) img.replaceWith(photo(choices.shift(), replace));
                else img.remove();
            }
            target.replaceChildren(...choices.splice(0, 3).map(src => photo(src, replace)));
        }
        next();
    }
    showArt();

    const heart = find(".cb-favorite");
    const change = find(".cb-change-cover");
    heart.hidden = change.hidden = !settings.url;
    heart.setAttribute("aria-pressed", String(!!settings.favorite));
    heart.disabled = false;
    heart.onclick = async function favorite() {
        heart.disabled = true;
        try {
            const result = await cookbookRequest(settings.url, "PATCH", JSON.stringify({favorite: !settings.favorite}));
            settings.favorite = (await result.json()).favorite;
            if (heart.onclick === favorite) heart.setAttribute("aria-pressed", String(settings.favorite));
        } catch (error) {
            if (heart.onclick === favorite && !sheet.open && banner.offsetWidth) {
                modal("Favorite restaurant");
                alertSheet(error.message);
            }
        } finally {
            if (heart.onclick === favorite) heart.disabled = false;
        }
    };

    change.onclick = function editCover() {
        modal("Change cover");
        options.append(document.querySelector("#cbCoverEditor").content.cloneNode(true));
        const preview = options.querySelector("img");
        const input = options.querySelector("input");
        const progress = options.querySelector("[role=status]");
        const save = options.querySelector("[data-cover=save]");
        const reset = options.querySelector("[data-cover=reset]");
        const generate = options.querySelector("[data-cover=generate]");
        const upload = options.querySelector("[data-cover=upload]");
        const website = button("Use website image");
        const collage = button("Use recipe collage");
        const sample = element("div", null, "cb-cover-collage");
        sample.hidden = true;
        sample.dataset.style = art.dataset.style;
        preview.after(sample);
        generate.after(website, collage);
        const active = () => sheet.open && options.contains(preview) && change.onclick === editCover;
        const hasDishes = data.cards.length || data.menuRows?.length;
        const canGenerate = hasDishes || (settings.coverMode && restaurant.name);
        const note = canGenerate ? "AI uses the restaurant name, cuisine and available dishes. Generation may count toward your AI allowance." : "";
        preview.style.aspectRatio = sample.style.aspectRatio = art.clientWidth + " / " + art.clientHeight;
        progress.textContent = note;
        generate.hidden = !canGenerate;
        website.hidden = !settings.website || !(site || restaurant.hero);
        collage.hidden = !settings.coverMode;
        reset.hidden = !settings.cover && settings.coverMode !== "collage";
        let candidate, url, confirming = false, start = 0;
        function clear() {
            if (url) URL.revokeObjectURL(url);
            candidate = url = null;
            sample.hidden = preview.hidden = save.hidden = true;
            sample.replaceChildren();
            preview.removeAttribute("src");
            input.value = "";
        }
        sheet.addEventListener("close", clear, {once:true});

        async function run(message, operation) {
            confirming = false;
            reset.textContent = "Restore automatic cover";
            for (const button of options.querySelectorAll("button")) button.disabled = true;
            sheet.querySelector("[role=alert]").hidden = true;
            progress.textContent = message;
            try {
                await operation();
            } catch (error) {
                if (active()) alertSheet(error.message);
            } finally {
                if (active()) {
                    for (const button of options.querySelectorAll("button")) button.disabled = false;
                    progress.textContent = note;
                }
            }
        }
        async function show(file) {
            if (!active()) return;
            clear();
            if (file.size > 10 * 1024 * 1024) throw new Error("Choose an image up to 10 MB.");
            if (!["image/png", "image/jpeg", "image/webp"].includes(file.type)) {
                throw new Error("Choose a JPEG, PNG or WebP image.");
            }
            url = URL.createObjectURL(file);
            preview.src = url;
            try {
                await preview.decode();
            } catch {
                clear();
                throw new Error("Couldn’t open the image. Try another photo.");
            }
            if (!active()) return;
            candidate = file;
            save.hidden = preview.hidden = false;
        }
        upload.onclick = () => input.click();
        input.onchange = () => {
            const file = input.files[0];
            if (file) run("Opening photo…", () => show(file));
        };
        generate.onclick = () => run("Generating a cover…", async () => {
            const response = await cookbookRequest(settings.generate, "POST", "{}");
            await show(await response.blob());
        });
        website.onclick = () => run("Looking for a website photo…", async () => {
            const response = await cookbookRequest(settings.website, "POST", JSON.stringify({start}));
            await show(await response.blob());
            start = Number(response.headers.get("X-Next-Image"));
            website.textContent = start ? "Next website image" : "Use website image";
        });
        collage.onclick = () => {
            clear();
            confirming = false;
            reset.textContent = "Restore automatic cover";
            sheet.querySelector("[role=alert]").hidden = true;
            showArt(sample, true);
            sample.hidden = save.hidden = false;
            progress.textContent = "This cover updates as recipe photos arrive. " + note;
        };
        async function apply(mode) {
            let response;
            if (mode === "photo") {
                const body = new FormData();
                body.append("cover", candidate, candidate.name || "cover.webp");
                response = await cookbookRequest(settings.url, "POST", body);
            } else if (mode === "collage") {
                response = await cookbookRequest(settings.url, "PATCH", JSON.stringify({coverMode:"collage"}));
            } else {
                response = await cookbookRequest(settings.url, "DELETE");
            }
            const result = await response.json();
            settings.cover = result.cover;
            settings.coverMode = result.coverMode;
            if (change.onclick === editCover) showArt();
            if (active()) sheet.close();
        }
        save.onclick = () => run("Saving cover…", () => apply(sample.hidden ? "photo" : "collage"));
        reset.textContent = "Restore automatic cover";
        reset.onclick = () => {
            if (confirming) return run("Restoring automatic cover…", () => apply("auto"));
            confirming = true;
            reset.textContent = "Confirm restore automatic cover";
        };
    };
}

// Cards and the full menu use the same details, source picker and editor.
function bindCookbookRestaurantInfo(info, data, ui, onChange) {
    "use strict";
    const {sheet, options, modal, alertSheet, element, button, externalLink, recipeCount} = ui;
    const restaurant = data.restaurant || {};
    const settings = data.banner || {};
    const name = restaurant.name || data.book.name;
    const links = restaurant.links || [];
    const location = restaurant.location || restaurant.address;
    const maps = "https://www.google.com/maps/search/?api=1&query=" +
        encodeURIComponent(restaurant.address || location || "");
    const {restaurantUrl, restaurantId, linkedId, applyRestaurantUrl} = settings;
    let pendingAssignment = null;
    if (info.classList.contains("cb-info")) {
        info.hidden = !(restaurantUrl || location || restaurant.phone || restaurant.hours || links.length || data.links.length);
    }
    info.onclick = showInfo;
    return {showInfo, chooseRestaurant};

    function showInfo({applied = 0} = {}) {
        modal(name);
        if (restaurantUrl) {
            const actions = element("div", null, "cb-source-actions");
            if (restaurantId) {
                actions.append(button("Edit restaurant", () => openEditor(false), "cb-primary"));
            }
            actions.append(button(linkedId ? "Change restaurant" : "Link restaurant", chooseRestaurant,
                restaurantId ? "" : "cb-primary"));
            const note = restaurantId
                ? (linkedId ? "" : "Matched from this menu. Link a restaurant to set up automatic assignment. ")
                    + "Edits apply everywhere this restaurant is used."
                : "Link a restaurant to show its details and set up automatic assignment for this cookbook.";
            options.append(actions, element("p", note, "cb-source-note"));
            if (linkedId && linkedId === restaurantId && !data.book.system) {
                const label = "Auto-assign restaurant";
                const toggle = button(null, toggleAssignment, "cb-auto-assign");
                toggle.setAttribute("role", "switch");
                toggle.setAttribute("aria-label", label);
                const copy = element("span");
                const hint = element("small");
                hint.id = "cbAutoAssignNote";
                toggle.setAttribute("aria-describedby", hint.id);
                copy.append(element("strong", label), hint);
                toggle.append(copy, element("span", null, "cb-switch-track"));
                options.append(toggle);
            }
            if (restaurantId && applyRestaurantUrl) showRecipeLinks(applied);
            syncAssignment();
        }
        if (location) {
            options.append(element("strong", restaurant.address || location), externalLink("Get directions ↗", maps));
        }
        if (restaurant.phone) {
            const phone = element("a", restaurant.phone);
            phone.href = "tel:" + restaurant.phone.replace(/[^+0-9]/g, "");
            options.append(phone);
        }
        if (restaurant.hours) {
            options.append(element("strong", "Hours"), element("div", restaurant.hours, "cb-hours"));
        }
        for (const link of [...links, ...data.links]) options.append(externalLink(link.name + " ↗", link.url));
    }

    function syncAssignment() {
        const toggle = options.querySelector(".cb-auto-assign");
        if (!toggle || info.onclick !== showInfo) return;
        const saving = pendingAssignment !== null;
        const enabled = pendingAssignment ?? (settings.autoAssignRestaurant !== false);
        toggle.setAttribute("aria-checked", String(enabled));
        toggle.setAttribute("aria-disabled", String(saving));
        toggle.querySelector("small").textContent = saving ? "Saving…" : enabled
            ? "New recipes in this cookbook use this restaurant."
            : "New recipes keep their own source.";
        for (const action of options.querySelectorAll("button:not(.cb-auto-assign, .cb-link-details button)")) {
            action.disabled = saving;
        }
    }

    async function toggleAssignment() {
        if (pendingAssignment !== null) return;
        sheet.querySelector("[role=alert]").hidden = true;
        pendingAssignment = settings.autoAssignRestaurant === false;
        syncAssignment();
        try {
            const response = await cookbookRequest(restaurantUrl, "PATCH",
                JSON.stringify({previous_id: linkedId, auto_assign: pendingAssignment}));
            settings.autoAssignRestaurant = (await response.json()).autoAssignRestaurant;
            data.book.autoAssignRestaurant = settings.autoAssignRestaurant;
            ui.assignmentChanged(data.book.id, settings.autoAssignRestaurant);
        } catch (error) {
            if (sheet.open && info.onclick === showInfo && options.querySelector(".cb-auto-assign")) {
                alertSheet(error.message);
            }
        } finally {
            pendingAssignment = null;
            syncAssignment();
        }
    }

    async function saveLink(id, edited = false) {
        modal("Restaurant info");
        const progress = element("div", "Updating cookbook…");
        progress.setAttribute("role", "status");
        options.append(progress);
        try {
            // Editing a matched restaurant's details doesn't confirm a cookbook link.
            const response = edited && id === restaurantId
                ? await cookbookRequest(restaurantUrl, "GET")
                : await cookbookRequest(restaurantUrl, id ? "PUT" : "DELETE",
                    JSON.stringify({restaurant_id: id, previous_id: linkedId}));
            const result = await response.json();
            if (info.onclick !== showInfo) return;
            onChange(result);
            if (options.contains(progress)) sheet.close();
        } catch (error) {
            if (sheet.open && options.contains(progress)) {
                progress.remove();
                alertSheet((edited ? "Restaurant saved. Couldn’t update the cookbook. " : "") + error.message);
                options.append(button("Try again", () => saveLink(id, edited)));
            }
        }
    }

    function readSource(view, endpoint = restaurantUrl) {
        return readCookbookRestaurantSource(endpoint, restaurantId, linkedId, view);
    }

    async function loadSource(source, title, show) {
        modal(title);
        const loading = element("div", "Loading…");
        loading.setAttribute("role", "status");
        options.append(loading);
        const active = () => sheet.open && options.contains(loading) && info.onclick === showInfo;
        try {
            const {result, url} = await source;
            if (!active()) return;
            show(result, url);
            loading.remove();
        } catch (error) {
            if (active()) {
                loading.remove();
                alertSheet(error.message);
                options.append(button("Back", showInfo));
            }
        }
    }

    async function showRecipeLinks(applied) {
        if (applied) {
            const success = element("p", "Linked " + recipeCount(applied) + " to " + name + ".", "cb-source-note");
            success.setAttribute("role", "status");
            options.append(success);
        }
        const status = element("div", "Checking recipe links…", "cb-recipe-links");
        status.setAttribute("role", "status");
        options.append(status);
        // Share one read-only preview per opening. Confirmation still rechecks its revision.
        let preview = readSource("", applyRestaurantUrl);
        const applyAll = () => previewCookbookAssignment(ui, data.book, settings, {
            preview, back:showInfo, onChange:result => {
                if (info.onclick === showInfo) onChange(result);
            },
        });
        const apply = button("Apply to all recipes", applyAll);
        apply.hidden = !data.book.count;
        options.append(apply);
        try {
            const source = await preview;
            if (!sheet.open || !options.contains(status) || info.onclick !== showInfo) return;
            const {unchanged, total} = source.result.summary;
            apply.hidden = !total;
            const label = unchanged + " of " + recipeCount(total) + " linked";
            const details = element("div", null, "cb-link-details");
            details.id = "cbRecipeLinkDetails";
            details.hidden = true;
            const count = button(label, () => {
                if (!details.hasChildNodes()) renderCookbookRecipeChoices(ui, source, {
                    details, apply, applyAll, name, onRetry:showInfo,
                    onApplied:result => {
                        if (info.onclick === showInfo) showInfo(result);
                    },
                });
                details.hidden = !details.hidden;
                count.setAttribute("aria-expanded", String(!details.hidden));
            }, "cb-link-count");
            count.setAttribute("aria-controls", details.id);
            count.setAttribute("aria-expanded", "false");
            count.title = "Review recipe links";
            if (total) {
                const bar = element("progress");
                bar.setAttribute("aria-hidden", "true");
                bar.max = total;
                bar.value = unchanged;
                count.append(bar);
            }
            status.removeAttribute("role");
            status.replaceChildren(count, details);
            if (applied) {
                count.click();
                count.focus();
            }
        } catch {
            preview = undefined;
            status.textContent = "Recipe link count unavailable.";
        }
    }

    function chooseRestaurant() {
        loadSource(readSource("choices"), linkedId ? "Change restaurant" : "Link restaurant", ({choices, autoAssignRestaurant}) => {
            const save = button("Link to cookbook", () => saveLink(selected), "cb-primary");
            const actions = element("div", null, "cb-source-actions");
            actions.append(button("Back", showInfo), save);
            const note = autoAssignRestaurant === false || data.book.system
                ? "Linking a restaurant leaves recipe sources unchanged."
                : "New recipes will use the linked restaurant. Existing recipes keep their sources until you apply the link to all recipes.";
            options.append(element("p", note, "cb-source-note"));
            let selected;
            cookbookRestaurantChoices(options, ui, {choices, restaurantId, linkedId}, {
                create: query => openEditor(true, query),
                select: item => {
                    selected = item?.id;
                    save.disabled = !item || selected === linkedId;
                    save.textContent = item && !selected ? "Use menu source" : "Link to cookbook";
                },
            });
            options.append(actions);
        });
    }

    function openEditor(create, query = "") {
        loadSource(readSource(create ? "create" : "edit"), create ? "Add restaurant" : "Edit restaurant", result => {
            const suggestion = query || (restaurantId ? "" : restaurant.name || "");
            openCookbookRestaurantEditor(sheet, info, result, suggestion, "Create and link", detail => {
                if (info.onclick !== showInfo || !info.isConnected) return;
                const savedId = recipeRestaurantRecordId(detail.restaurant);
                if (savedId) saveLink(savedId, true);
                else if (detail.duplicates || create) chooseRestaurant();
                else showInfo();
            }, error => {
                showInfo();
                alertSheet(error.message);
            });
        });
    }
}

// The count opens the whole cookbook. The assignment prompt only offers recipes needing a link.
async function manageCookbookRecipeLinks(ui, book, endpoint) {
    const {element, button, sheet, options, modal, alertSheet} = ui;
    const again = () => manageCookbookRecipeLinks(ui, book, endpoint);
    modal("Manage recipe links");
    const loading = element("div", "Checking recipe links…", "cb-source-actions");
    loading.setAttribute("role", "status");
    options.append(loading);
    let source;
    try {
        source = await readCookbookRestaurantSource(endpoint, book.restaurantId, book.linkedId, "manage");
        if (!Array.isArray(source.result.linked)) throw new Error("Refresh the app to manage recipe links.");
    } catch (error) {
        if (sheet.open && options.contains(loading)) {
            loading.remove();
            alertSheet(error.message);
            options.append(button("Refresh cookbooks", () => { sheet.close(); ui.recipeLinksChanged(); }));
        }
        return;
    }
    if (!sheet.open || !options.contains(loading)) return;
    const name = source.result.restaurant.name || book.restaurantName;
    const details = element("div", null, "cb-link-details cb-recipe-picker");
    const footer = element("div", null, "cb-source-actions");
    const review = button("Review changes", null, "cb-primary");
    review.disabled = true;
    footer.append(button("Cancel", () => sheet.close()), review);
    const context = element("div", null, "cb-apply-question");
    context.append(element("strong", book.name + " · " + name),
        element("p", "Check recipes to link them. Uncheck recipes to remove this restaurant.", "cb-source-note"));
    options.replaceChildren(context, details, footer);
    renderCookbookRecipeChoices(ui, source, {
        details, apply:review, name, manage:true, onRetry:again,
        onApplied:({applied, removed}) => {
            sheet.close();
            const message = [applied && applied + " linked", removed && removed + " unlinked"].filter(Boolean).join(" · ");
            showRecipeQuantityUpdatedMessage("", "", "", name + " · " + message);
        },
    });
}

function renderCookbookRecipeChoices(ui, source, {details, apply, applyAll, name, onApplied, onRetry, manage = false}) {
    const {element, button, sheet, options, modal, alertSheet, recipeCount, normalize} = ui;
    const {url, result} = source;
    const fromCard = !applyAll;
    renderRecipeLinks();

    function changeSelection(selected) {
        if (fromCard) {
            apply.disabled = !selected.length;
            const label = manage ? "Review changes" : "Review selection";
            apply.textContent = label + (selected.length ? " (" + selected.length + ")" : "");
        } else {
            apply.textContent = selected.length ? "Apply to selected (" + selected.length + ")" : "Apply to all recipes";
            apply.classList.toggle("cb-primary", selected.length > 0);
        }
        apply.onclick = selected.length ? () => previewSelected(selected) : applyAll || null;
    }

    function menuCategory(dish) {
        const section = dish.section?.trim() || "Misc";
        return section === section.toUpperCase()
            ? section.toLowerCase().replace(/(^|\s)\p{L}/gu, c => c.toUpperCase()) : section;
    }

    function dishLabel(dish, reviewing = false) {
        const reason = dish.reason === "linked" ? "Linked to " + name : dish.reason === "replace"
            ? "Linked to " + (dish.restaurant || "another restaurant")
            : dish.reason === "sync" ? "Link needs syncing" : "No restaurant linked";
        const text = element("span", dish.name);
        const action = reviewing && manage ? (dish.reason === "linked" ? "Unlink" : "Link") + " · " : "";
        text.append(element("small", action + menuCategory(dish) + " · " + reason));
        return text;
    }

    function renderRecipeLinks() {
        const {summary, unlinked} = result;
        if (!summary.total || (!manage && summary.unchanged === summary.total)) {
            details.textContent = summary.total ? "All recipes are linked to " + name + "."
                : "This cookbook has no recipes yet.";
            return;
        }
        if (!unlinked || unlinked.length !== summary.total - summary.unchanged ||
                (manage && result.linked.length !== summary.unchanged)) {
            details.append(element("p", "Recipe details unavailable."), button("Try again", onRetry));
            return;
        }
        const toolbar = element("div", null, "cb-link-summary");
        const heading = element("strong");
        heading.setAttribute("aria-live", "polite");
        heading.setAttribute("aria-atomic", "true");
        let view = "filtered";
        let filteredScroll = 0;
        const showHidden = button(null, () => {
            filteredScroll = list.scrollTop;
            view = "hidden";
            syncSelection();
            list.scrollTop = 0;
            backToFilters.focus();
        });
        showHidden.title = "Show selected recipes hidden by the current filters";
        const backToFilters = button("Back to filters", () => {
            view = "filtered";
            syncSelection();
            list.scrollTop = filteredScroll;
            showHidden.focus();
        }, "cb-back-to-filters");
        const showSelected = button(manage ? "Show changes only" : "Show selected only", () => {
            view = view === "selected" ? "filtered" : "selected";
            syncSelection();
            list.scrollTop = 0;
        }, "cb-selected-only");
        showSelected.setAttribute("role", "switch");
        showSelected.title = manage ? "Review all changes, including those hidden by filters" :
            "Review all checked recipes, including those hidden by filters";
        showSelected.append(element("span", null, "cb-switch-track"));
        const clearFilters = button("Clear all filters", () => {
            view = "filtered";
            search.value = "";
            statuses.reset();
            categories.reset();
            filterRows();
            list.scrollTop = 0;
        });
        clearFilters.title = "Reset search, statuses and categories while keeping selected recipes";
        toolbar.append(heading, clearFilters);
        details.append(toolbar, showSelected);
        const list = element("ul");
        list.setAttribute("aria-label", manage ? "Recipe links" : "Recipes to review");
        const dishes = manage ? [...unlinked, ...result.linked] : unlinked;
        const rows = dishes.map((dish, index) => {
            const item = element("li");
            const label = element("label");
            const check = element("input");
            check.type = "checkbox";
            check.defaultChecked = dish.reason === "linked";
            check.onchange = () => {
                const usingKeyboard = view !== "filtered" && check.matches(":focus-visible");
                syncSelection();
                if (usingKeyboard && item.hidden) {
                    const next = rows.find((row, i) => i > index && !row.item.hidden)
                        || rows.findLast(row => !row.item.hidden);
                    (next?.check || clearFilters).focus();
                }
            };
            label.append(check, dishLabel(dish));
            item.append(label);
            list.append(item);
            const status = manage && !check.defaultChecked ? "unlinked" : dish.reason;
            return {dish, item, check, status, category:menuCategory(dish), text:normalize(label.textContent)};
        });
        const actions = element("div", null, "cb-source-actions");
        const selectAll = button("Select all recipes", () => {
            const usingKeyboard = selectAll.matches(":focus-visible");
            for (const {check} of rows) check.checked = true;
            syncSelection();
            if (view !== "filtered") list.scrollTop = 0;
            if (usingKeyboard) (view === "hidden" ? backToFilters : showSelected).focus();
        });
        const selectVisible = button(manage ? "Link shown" : "Select all visible recipes", () => {
            for (const {item, check} of rows) if (!item.hidden) check.checked = true;
            syncSelection();
        });
        const selectHidden = button("Select all hidden recipes", () => {
            const usingKeyboard = selectHidden.matches(":focus-visible");
            for (const row of rows) if (!row.matchesFilters) row.check.checked = true;
            syncSelection();
            if (view === "hidden") list.scrollTop = 0;
            if (usingKeyboard) (view === "hidden" ? backToFilters : showHidden).focus();
        });
        function resetSelection(items) {
            for (const {check} of items) check.checked = check.defaultChecked;
            syncSelection();
        }
        const clear = button(manage ? "Reset changes" : "Clear selection", () => resetSelection(rows));
        function invertSelection(matchesFilters) {
            const reviewingHidden = view === "hidden";
            for (const row of rows) {
                if (row.matchesFilters === matchesFilters) row.check.checked = !row.check.checked;
            }
            syncSelection();
            if (reviewingHidden) list.scrollTop = view === "hidden" ? 0 : filteredScroll;
        }
        const invertVisible = button("Invert visible selections", () => invertSelection(true), "cb-invert-visible");
        const invertHidden = button("Invert hidden selections", () => invertSelection(false), "cb-invert-hidden");
        const clearVisible = button("Clear visible selections", () => {
            resetSelection(rows.filter(row => row.matchesFilters && row.check.checked));
            selectVisible.focus({preventScroll:true});
        }, "cb-clear-visible");
        const clearHidden = button("Clear hidden selections", null);
        selectAll.title = "Select every recipe in this list, including those hidden by the current filters";
        selectVisible.title = "Select all recipes matching the search, link statuses and menu categories";
        selectHidden.title = "Check every recipe excluded by the current filters and keep visible selections unchanged";
        clear.title = manage ? "Undo all unsaved changes" : "Clear all selections, including hidden recipes";
        invertVisible.title = "Swap checked and unchecked recipes matching your current filters";
        invertHidden.title = "Swap checked and unchecked recipes excluded by your current filters";
        clearVisible.title = "Deselect only checked recipes matching your current filters";
        clearHidden.title = "Deselect only checked recipes excluded by your current filters";
        if (manage) actions.append(selectVisible, clear);
        else actions.append(backToFilters, selectAll, clear, selectVisible, selectHidden,
            invertVisible, invertHidden, clearVisible, clearHidden);
        const empty = element("span", "No matching recipes.");
        function syncSelection() {
            const changed = row => row.check.checked !== row.check.defaultChecked;
            const selected = rows.filter(changed);
            // Membership in the hidden subset depends on the saved filters, not the current view.
            const hidden = selected.filter(row => !row.matchesFilters);
            if (!selected.length || (view === "hidden" && !hidden.length)) view = "filtered";
            const selectedOnly = view === "selected";
            const hiddenOnly = view === "hidden";
            showSelected.hidden = clear.hidden = hiddenOnly;
            selectVisible.hidden = hiddenOnly || (!manage && selectedOnly);
            backToFilters.hidden = !hiddenOnly;
            invertVisible.hidden = manage || view !== "filtered";
            selectHidden.hidden = invertHidden.hidden = manage || selectedOnly;
            clearHidden.hidden = manage || selectedOnly || !hidden.length;
            clearVisible.hidden = hiddenOnly || clearHidden.hidden;
            clearVisible.disabled = selected.length === hidden.length;
            clearHidden.onclick = () => {
                resetSelection(hidden);
                if (hiddenOnly) list.scrollTop = filteredScroll;
                (showSelected.disabled ? clearFilters : showSelected).focus();
            };
            showSelected.disabled = !selected.length;
            showSelected.setAttribute("aria-checked", String(selectedOnly));
            const hasFilters = search.value || statuses.isActive || categories.isActive;
            filters.hidden = view !== "filtered";
            clearFilters.disabled = !filters.hidden && !hasFilters;
            const visible = hiddenOnly ? hidden : selectedOnly ? selected : rows.filter(row => row.matchesFilters);
            const visibleRows = new Set(visible);
            for (const row of rows) row.item.hidden = !visibleRows.has(row);
            selectAll.disabled = selected.length === rows.length;
            selectVisible.disabled = visible.every(row => row.check.checked);
            selectHidden.disabled = rows.every(row => row.matchesFilters || row.check.checked);
            invertVisible.disabled = !visible.length;
            invertHidden.disabled = rows.every(row => row.matchesFilters);
            clear.disabled = !selected.length;
            empty.hidden = visible.length > 0;
            const shown = visible.length === rows.length ? recipeCount(rows.length) + " to review"
                : visible.length + " of " + rows.length + " shown";
            if (manage) {
                const count = rows.filter(row => row.check.checked).length;
                heading.textContent = count + " of " + recipeCount(rows.length) + " linked";
            } else if (hiddenOnly) {
                heading.replaceChildren(hidden.length + " hidden · ", element("span", selected.length + " selected in total"));
            } else if (selectedOnly) {
                heading.textContent = recipeCount(selected.length) + " selected" + (hasFilters ? " · Filters paused" : "");
            } else {
                heading.textContent = shown;
                if (selected.length) heading.append(" · ", element("span", selected.length + " selected"));
                if (hidden.length) {
                    showHidden.textContent = hidden.length + " hidden";
                    heading.append(" · ", showHidden);
                }
            }
            changeSelection(selected.map(row => row.dish));
        }
        const filters = element("div", null, "cb-review-filters");
        const search = element("input");
        if (dishes.length > 6) {
            search.type = "search";
            search.placeholder = "Find a recipe to review";
            search.setAttribute("aria-label", search.placeholder);
            search.oninput = filterRows;
            filters.append(search);
        }
        function addFilter(label, className, choices, values) {
            const group = element("div", null, "cb-link-filters " + className);
            if (fromCard && values.size < 2) group.hidden = true;
            group.setAttribute("role", "group");
            group.setAttribute("aria-label", label);
            const active = new Set();
            const buttons = choices.map(([value, text]) => {
                const toggle = button(null, () => {
                    if (!value) active.clear();
                    else if (active.has(value)) active.delete(value);
                    else active.add(value);
                    filterRows();
                });
                group.append(toggle);
                return {value, text, toggle};
            });
            filters.append(group);
            return {
                matches: value => !active.size || active.has(value),
                get isActive() { return active.size > 0; },
                reset() {
                    active.clear();
                    group.scrollTop = 0;
                },
                update(counts) {
                    for (const {value, text, toggle} of buttons) {
                        toggle.textContent = text + " (" + (counts.get(value) || 0) + ")";
                        toggle.setAttribute("aria-pressed", String(value ? active.has(value) : !active.size));
                    }
                },
            };
        }
        const statuses = addFilter("Restaurant link statuses", "cb-link-statuses", manage ? [
            ["", "All"], ["linked", "Linked"], ["unlinked", "Not linked"],
        ] : [
            ["", "All statuses"], ["assign", "No restaurant"],
            ["replace", "Different restaurant"], ["sync", "Needs syncing"],
        ], new Set(rows.map(row => row.status)));
        const sections = new Set(rows.map(row => row.category));
        const categories = addFilter("Menu categories", "cb-link-categories", [
            ["", "All categories"], ...Array.from(sections, name => [name, name]),
        ], sections);
        if (filters.querySelector("input[type=search], .cb-link-filters:not([hidden])")) details.append(filters);
        else clearFilters.hidden = true;
        details.append(actions, empty, list);
        function count(counts, value) {
            counts.set("", (counts.get("") || 0) + 1);
            counts.set(value, (counts.get(value) || 0) + 1);
        }
        function filterRows() {
            const query = normalize(search.value);
            const statusCounts = new Map();
            const categoryCounts = new Map();
            for (const row of rows) {
                const matches = row.text.includes(query);
                const inStatus = statuses.matches(row.status);
                const inCategory = categories.matches(row.category);
                // Each group counts matches under the search and the other group's filters.
                if (matches && inCategory) count(statusCounts, row.status);
                if (matches && inStatus) count(categoryCounts, row.category);
                row.matchesFilters = matches && inStatus && inCategory;
            }
            statuses.update(statusCounts);
            categories.update(categoryCounts);
            syncSelection();
        }
        filterRows();
    }

    function previewSelected(selected) {
        // Keep the filter, scroll position and checks when the user goes back.
        const previous = [...options.children];
        const scrollTop = details.scrollTop;
        const cancel = () => {
            modal(manage ? "Manage recipe links" : fromCard ? "Choose recipes" : name);
            options.replaceChildren(...previous);
            details.scrollTop = scrollTop;
            apply.focus();
        };
        const additions = selected.filter(dish => dish.reason !== "linked");
        const removals = selected.filter(dish => dish.reason === "linked");
        modal(manage ? "Review recipe links" : "Apply to selected recipes");
        if (manage) {
            options.append(element("strong", name + " · " + [
                additions.length && "Link " + additions.length, removals.length && "Unlink " + removals.length,
            ].filter(Boolean).join(" · ")));
        } else options.append(element("strong", "Link " + recipeCount(selected.length) + " to " + name + "?"));
        const panel = element("div", null, "cb-link-details");
        const list = element("ul");
        list.setAttribute("aria-label", "Selected recipes");
        for (const dish of selected) {
            const item = element("li");
            item.append(dishLabel(dish, true));
            list.append(item);
        }
        panel.append(list);
        options.append(panel);
        const shared = selected.filter(dish => dish.shared).length;
        const entries = selected.filter(dish => dish.entryOnly).length;
        if (shared) options.append(element("p", recipeCount(shared) + (shared === 1 ? " is" : " are") +
            " shared with other cookbooks. The recipe source will change there too.", "cb-source-note"));
        if (entries) options.append(element("p", "Menu entries without a saved recipe will update in this cookbook only (" +
            entries + ").", "cb-source-note"));
        const actions = element("div", null, "cb-source-actions");
        const back = button("Cancel", cancel);
        const confirm = button(manage ? "Save changes" : "Apply to " + recipeCount(selected.length), async () => {
            back.disabled = confirm.disabled = true;
            confirm.textContent = "Applying…";
            try {
                const response = await cookbookRequest(url, "PATCH", JSON.stringify({
                    confirmed:true, revision:result.revision, selected:additions.map(dish => dish.id),
                    unlink:manage ? removals.map(dish => dish.id) : undefined,
                }));
                const saved = await response.json();
                globalThis.invalidateRecipeEditorCache?.();
                if (sheet.open && options.contains(actions)) onApplied(saved);
                ui.recipeLinksChanged();
            } catch (error) {
                if (!sheet.open || !options.contains(actions)) return;
                alertSheet(error.message);
                actions.replaceChildren(button("Review again", onRetry));
            }
        }, "cb-primary");
        actions.append(back, confirm);
        options.append(actions);
        back.focus();
    }
}

async function readCookbookRestaurantSource(endpoint, restaurantId, linkedId, view) {
    const url = new URL(endpoint, document.baseURI);
    if (view) url.searchParams.set("view", view);
    if (restaurantId) url.searchParams.set("id", restaurantId);
    const result = await (await cookbookRequest(url, "GET")).json();
    if (result.linkedId !== linkedId) throw new Error("The cookbook link changed. Refresh and try again.");
    return {result, url};
}

// The card has already saved the cookbook link. Only explicit confirmation can update recipes.
async function previewCookbookAssignment(ui, book, settings, {preview, back, onChange} = {}) {
    const {sheet, options, modal, alertSheet, element, button, recipeCount} = ui;
    const {restaurantId, linkedId, applyRestaurantUrl} = settings;
    const fromCard = !back;
    const title = fromCard ? "Restaurant linked" : "Apply to all recipes";
    const cancel = () => button(fromCard ? "Keep recipes as is" : "Cancel", back || (() => sheet.close()));
    const active = node => sheet.open && options.contains(node);
    const reviewAgain = () => previewCookbookAssignment(ui, book, settings, {back, onChange});
    function retry(error) {
        modal(title);
        alertSheet(error.message);
        options.append(cancel(), button("Review again", reviewAgain));
    }
    modal(title);
    const loading = element("div", "Checking recipe links…", "cb-source-actions");
    loading.setAttribute("role", "status");
    options.append(loading);
    let source;
    try {
        source = await (preview || readCookbookRestaurantSource(applyRestaurantUrl, restaurantId, linkedId));
    } catch (error) {
        if (active(loading)) retry(error);
        return;
    }
    if (!active(loading)) return;
    loading.remove();
    const {restaurant, summary, revision} = source.result;
    const {total, assign, replace, sync, unchanged, shared, entriesOnly} = summary;
    const target = restaurant.name || book.name;
    const note = text => options.append(element("p", text, "cb-source-note"));
    if (fromCard && total === unchanged) {
        sheet.close();
        showRecipeQuantityUpdatedMessage("", "", "", total ? "All recipes already use " + target + "." : "Restaurant linked.");
        return;
    }
    if (fromCard) {
        const scope = total === 1 ? "the recipe" : total === 2 ? "both recipes" : "all " + recipeCount(total);
        const question = element("strong", "Apply " + target + " to " + scope + " in " + book.name + "?", "cb-apply-question");
        question.setAttribute("role", "status");
        options.append(question);
    } else {
        options.append(element("strong", [target, restaurant.address || restaurant.location].filter(Boolean).join(" · ")));
        if (total === unchanged && linkedId) {
            note("All recipes in this cookbook already use this restaurant.");
            options.append(button("Done", () => sheet.close(), "cb-primary"));
            return;
        }
        note(linkedId ? "Review the recipe links in " + book.name + "." :
            "This will also save the restaurant link for the " + book.name + " cookbook.");
    }
    const counts = element("dl", null, "cb-source-counts");
    for (const [label, number] of [
        ["New restaurant links", assign], ["Recipes switching restaurants", replace],
        ["Matching links to sync", sync], ["Already linked", unchanged],
    ]) {
        if (number) counts.append(element("dt", label), element("dd", number));
    }
    options.append(counts);
    if (shared) note(recipeCount(shared) + (shared === 1 ? " is" : " are") +
        " shared with other cookbooks. The recipe source will change there too.");
    if (entriesOnly) note("Menu entries without a saved recipe will update in this cookbook only (" + entriesOnly + ").");
    note("Dish prices, ordering links and recipe instructions will stay the same.");
    const actions = element("div", null, "cb-source-actions");
    const confirm = button("Apply to " + recipeCount(total), async () => {
        modal("Applying restaurant…");
        const progress = element("p", "Updating " + recipeCount(total) + "…", "cb-source-note");
        progress.setAttribute("role", "status");
        options.append(progress);
        try {
            const response = await cookbookRequest(source.url, "POST", JSON.stringify({confirmed:true, revision}));
            const result = await response.json();
            globalThis.invalidateRecipeEditorCache?.();
            onChange?.(result);
            if (!active(progress)) {
                if (fromCard) ui.recipeLinksChanged();
                return;
            }
            const message = target + " is linked to " + recipeCount(total) + ".";
            if (fromCard) {
                sheet.close();
                ui.recipeLinksChanged();
                showRecipeQuantityUpdatedMessage("", "", "", message);
                return;
            }
            modal("Restaurant applied");
            options.append(element("strong", message), button("Done", () => sheet.close(), "cb-primary"));
        } catch (error) {
            if (active(progress)) retry(error);
        }
    }, "cb-primary");
    actions.append(cancel());
    if (fromCard) actions.append(button("Choose recipes", chooseRecipes));
    actions.append(confirm);
    options.append(actions);

    function chooseRecipes(event) {
        const prompt = [...options.children];
        const trigger = event.currentTarget;
        modal("Choose recipes");
        const details = element("div", null, "cb-link-details cb-recipe-picker");
        const footer = element("div", null, "cb-source-actions");
        const previous = button("Back", () => {
            modal(title);
            options.replaceChildren(...prompt);
            trigger.focus();
        });
        const review = button("Review selection", null, "cb-primary");
        review.disabled = true;
        footer.append(previous, review);
        const context = element("strong", book.name + " · " + target, "cb-apply-question");
        context.tabIndex = -1;
        options.append(context, details, footer);
        renderCookbookRecipeChoices(ui, source, {
            details, apply:review, name:target, onRetry:reviewAgain,
            onApplied:({applied}) => {
                sheet.close();
                showRecipeQuantityUpdatedMessage("", "", "", "Linked " + recipeCount(applied) + " to " + target + ".");
            },
        });
        context.focus({preventScroll:true});
    }
}

function openCookbookRestaurantEditor(sheet, trigger, result, suggestion, createLabel, done, fail) {
    // The shared editor looks up a single live form. Temporarily park any lazy recipe editor.
    const template = document.createElement("template");
    template.innerHTML = result.html;
    const editor = template.content.querySelector("[data-restaurant-edit-modal]");
    const form = editor.querySelector("[data-restaurant-master]");
    const previous = recipeRestaurantEditModal();
    const placeholder = document.createComment("restaurant editor");
    previous?.replaceWith(placeholder);
    document.body.append(editor);
    form.dataset.revision = result.editor?.revision || "";
    sheet?.close();
    function restore() {
        editor.remove();
        if (previous) placeholder.replaceWith(previous);
    }
    editor.addEventListener("restaurant-editor-closed", event => {
        restore();
        done(event.detail);
    }, {once: true});
    try {
        const record = result.editor?.restaurant || {restaurant_name: suggestion};
        editRecipeRestaurantSource(trigger, null, record);
        if (editor.hidden) throw new Error("Couldn’t open the restaurant editor.");
        if (!result.editor) form.querySelector("[data-restaurant-edit-save]").textContent = createLabel;
    } catch (error) {
        restore();
        fail(error);
    }
}

async function cookbookRequest(url, method, body) {
    const headers = {"X-Requested-With": "fetch"};
    if (typeof body === "string") headers["Content-Type"] = "application/json";
    const response = await fetch(url, {method, body, headers, cache:"no-store"});
    if (response.ok && !response.redirected) return response;
    const result = await response.json().catch(() => ({}));
    throw new Error(result.error || result.message || "Couldn’t update this restaurant. Please try again.");
}


// Use the same searchable choices in the cookbook form and the restaurant info sheet.
// Typing filters the list. Only choosing a result changes the linked ID.
function cookbookRestaurantChoices(host, ui, source, actions) {
    const {element, button, normalize} = ui;
    const {choices, restaurantId, linkedId} = source;
    const immediate = actions.inline || actions.quick;
    const search = element("input");
    search.type = "search";
    search.placeholder = actions.menu ? "Search menus or restaurants" : "Search by restaurant or location";
    search.setAttribute("aria-label", search.placeholder);
    search.autocomplete = "off";
    const list = element("div", null, "cb-source-list");
    const rows = [];
    const add = (item, detail, checked) => {
        const text = element("span", item.name);
        if (detail) text.append(element("small", detail));
        const key = normalize(item.name + " " + detail);
        if (actions.quick) {
            // Card choices save immediately. Arrow keys only move focus.
            const row = button(null, () => actions.select(item));
            row.setAttribute("aria-pressed", String(checked));
            row.append(text);
            list.append(row);
            rows.push({row, item, key});
            return;
        }
        const row = element("label");
        const radio = element("input");
        radio.type = "radio";
        radio.name = "cbRestaurant";
        radio.value = item.id;
        radio.checked = checked;
        row.append(radio, text);
        list.append(row);
        radio.onchange = () => actions.select(item);
        rows.push({row, radio, item, key});
    };
    if (linkedId && !actions.quick) add({id:"", name:actions.inline ? "Remove restaurant" : "Use menu source"},
        "Remove the saved link and match automatically.", false);
    for (const item of choices) {
        if (actions.menu) {
            add(item, item.detail, item.id === source.menuId);
            continue;
        }
        const current = item.id === restaurantId;
        const status = current ? (linkedId ? (immediate ? "Selected" : "Linked") : "Menu match") : "";
        add(item, [item.address || item.phone, status].filter(Boolean).join(" · "),
            immediate ? item.id === linkedId : current);
    }
    const empty = element("p", "", "cb-source-note");
    list.append(empty);
    host.append(search, list);
    if (!actions.menu) host.append(button("Add new restaurant", () => actions.create(search.value.trim())));
    function filter() {
        const query = normalize(search.value);
        for (const {row, key} of rows) row.hidden = !key.includes(query);
        empty.hidden = rows.some(({row}) => !row.hidden);
        empty.textContent = actions.menu
            ? (query ? "No matching menus." : "No saved menus yet. Import a menu to link it here.")
            : (query ? "No matching restaurants." : "No saved restaurants yet.");
        if (!immediate) actions.select(rows.find(({row, radio}) => !row.hidden && radio.checked)?.item);
    }
    search.oninput = filter;
    if (actions.quick) {
        search.onkeydown = list.onkeydown = event => {
            if (!["ArrowDown", "ArrowUp", "Enter"].includes(event.key)) return;
            const visible = rows.filter(({row}) => !row.hidden);
            if (event.key === "Enter" && event.target === search && visible.length === 1) {
                event.preventDefault();
                return visible[0].row.click();
            }
            if (event.key === "Enter") return;
            event.preventDefault();
            const index = visible.findIndex(({row}) => row === event.target);
            const next = index + (event.key === "ArrowDown" ? 1 : -1);
            (visible[next]?.row || search).focus();
        };
    }
    filter();
    if (!actions.quick || !matchMedia("(pointer: coarse)").matches) search.focus({preventScroll:true});
}
