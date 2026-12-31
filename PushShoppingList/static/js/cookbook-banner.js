function renderCookbookBanner(banner, data, categories, ui) {
    "use strict";
    const {sheet, options, modal, alertSheet, element, button, normalize, externalLink, recipeCount} = ui;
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
    find(".cb-banner-count").textContent = recipeCount(data.book.count) + " · " +
        categories + (categories === 1 ? " category" : " categories");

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
    const {restaurantUrl, restaurantId, linkedId} = settings;
    info.hidden = !(restaurantUrl || location || restaurant.phone || restaurant.hours || links.length || data.links.length);
    info.onclick = showInfo;
    function showInfo() {
        modal(name);
        if (restaurantUrl) {
            const actions = element("div", null, "cb-source-actions");
            if (restaurantId) {
                actions.append(button("Edit restaurant", () => openEditor(false), "cb-primary"));
            }
            actions.append(button(restaurantId ? "Change restaurant" : "Link restaurant", chooseRestaurant,
                restaurantId ? "" : "cb-primary"));
            const note = restaurantId
                ? (linkedId ? "Linked to this cookbook." : "Matched from this menu. Saving edits will link it to this cookbook.")
                    + " Edits apply everywhere this restaurant is used."
                : "Link a restaurant to show its details across this cookbook’s menu.";
            options.append(actions, element("p", note, "cb-source-note"));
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

    // Refresh only the banner. The menu, filters, open sections and Recipes tab keep their state.
    async function saveLink(id, edited = false) {
        modal("Restaurant info");
        const progress = element("div", "Updating cookbook…");
        progress.setAttribute("role", "status");
        options.append(progress);
        try {
            const response = await request(restaurantUrl, id ? "PUT" : "DELETE",
                JSON.stringify({restaurant_id: id, previous_id: linkedId}));
            const result = await response.json();
            if (info.onclick !== showInfo) return;
            data.restaurant = result.restaurant;
            settings.restaurantId = result.restaurantId;
            settings.linkedId = result.linkedId;
            renderCookbookBanner(banner, data, categories, ui);
            if (!banner.hidden) banner.closest(".cb-detail").querySelector(".cb-heading h2").textContent =
                data.restaurant.name || data.book.name;
            if (options.contains(progress)) sheet.close();
        } catch (error) {
            if (sheet.open && options.contains(progress)) {
                progress.remove();
                alertSheet((edited ? "Restaurant saved. Couldn’t update the cookbook. " : "") + error.message);
                options.append(button("Try again", () => saveLink(id, edited)));
            }
        }
    }

    async function loadSource(view, title, show) {
        modal(title);
        const loading = element("div", "Loading…");
        loading.setAttribute("role", "status");
        options.append(loading);
        const active = () => sheet.open && options.contains(loading) && info.onclick === showInfo;
        try {
            const url = new URL(restaurantUrl, document.baseURI);
            url.searchParams.set("view", view);
            if (restaurantId) url.searchParams.set("id", restaurantId);
            const result = await (await request(url, "GET")).json();
            if (!active()) return;
            if (result.linkedId !== linkedId) throw new Error("The cookbook link changed. Refresh and try again.");
            loading.remove();
            show(result);
        } catch (error) {
            if (active()) {
                loading.remove();
                alertSheet(error.message);
                options.append(button("Back", showInfo));
            }
        }
    }

    function chooseRestaurant() {
        loadSource("choices", "Link restaurant", ({choices}) => {
            const search = element("input");
            search.type = "search";
            search.placeholder = "Search by restaurant or location";
            search.setAttribute("aria-label", search.placeholder);
            const list = element("div", null, "cb-source-list");
            const save = button("Link to cookbook", () => saveLink(selected), "cb-primary");
            const actions = element("div", null, "cb-source-actions");
            actions.append(button("Back", showInfo), save);
            options.append(element("p", "Applies to the entire cookbook. Individual recipe sources stay unchanged.",
                "cb-source-note"), search, list, button("Add new restaurant", () => openEditor(true)), actions);
            let selected;
            const rows = [];
            function add(id, label, detail, checked) {
                const row = element("label");
                const radio = element("input");
                radio.type = "radio";
                radio.name = "cbRestaurant";
                radio.value = id;
                const text = element("span", label);
                if (detail) text.append(element("small", detail));
                row.append(radio, text);
                list.append(row);
                radio.onchange = () => {
                    selected = id;
                    save.disabled = id === linkedId;
                    save.textContent = id ? "Link to cookbook" : "Use menu source";
                };
                if (checked) {
                    radio.checked = true;
                    radio.onchange();
                }
                rows.push({row, key: normalize(label + " " + detail)});
            }
            save.disabled = true;
            if (linkedId) add("", "Use menu source", "Remove the saved link and match automatically.", false);
            for (const item of choices) {
                const current = item.id === restaurantId;
                const status = current ? (linkedId ? "Linked" : "Menu match") : "";
                add(item.id, item.name, [item.address || item.phone, status].filter(Boolean).join(" · "), current);
            }
            const empty = element("p", "", "cb-source-note");
            list.append(empty);
            function filter() {
                const query = normalize(search.value);
                for (const {row, key} of rows) row.hidden = !key.includes(query);
                empty.hidden = rows.some(({row}) => !row.hidden);
                empty.textContent = query ? "No matching restaurants." : "No saved restaurants yet.";
                save.disabled = !list.querySelector("label:not([hidden]) input:checked") || selected === linkedId;
            }
            search.oninput = filter;
            filter();
            search.focus();
        });
    }

    function openEditor(create) {
        loadSource(create ? "create" : "edit", create ? "Add restaurant" : "Edit restaurant", result => {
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
            sheet.close();
            function restore() {
                editor.remove();
                if (previous) placeholder.replaceWith(previous);
            }
            editor.addEventListener("restaurant-editor-closed", event => {
                restore();
                if (info.onclick !== showInfo || banner.hidden) return;
                const savedId = recipeRestaurantRecordId(event.detail.restaurant);
                if (savedId) saveLink(savedId, true);
                else if (event.detail.duplicates || create) chooseRestaurant();
                else showInfo();
            }, {once: true});
            try {
                const record = result.editor?.restaurant || {restaurant_name: restaurantId ? "" : name};
                editRecipeRestaurantSource(info, null, record);
                if (editor.hidden) throw new Error("Couldn’t open the restaurant editor.");
                if (create) form.querySelector("[data-restaurant-edit-save]").textContent = "Create and link";
            } catch (error) {
                restore();
                showInfo();
                alertSheet(error.message);
            }
        });
    }

    const art = find(".cb-banner-art");
    function showArt() {
        const sources = [settings.cover, restaurant.hero].filter(Boolean);
        function photo(src, onerror) {
            const img = element("img");
            img.alt = "";
            img.referrerPolicy = "no-referrer";
            img.onerror = () => { if (art.contains(img)) onerror(img); };
            img.src = src;
            return img;
        }
        function next() {
            if (sources.length) {
                art.replaceChildren(photo(sources.shift(), next));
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
            art.replaceChildren(...choices.splice(0, 3).map(src => photo(src, replace)));
        }
        next();
    }
    showArt();

    async function request(url, method, body) {
        const headers = {"X-Requested-With": "fetch"};
        if (typeof body === "string") headers["Content-Type"] = "application/json";
        const response = await fetch(url, {method, body, headers, cache:"no-store"});
        if (response.ok && !response.redirected) return response;
        const result = await response.json().catch(() => ({}));
        throw new Error(result.error || result.message || "Couldn’t update this restaurant. Please try again.");
    }

    const heart = find(".cb-favorite");
    const change = find(".cb-change-cover");
    heart.hidden = change.hidden = !settings.url;
    heart.setAttribute("aria-pressed", String(!!settings.favorite));
    heart.disabled = false;
    heart.onclick = async function favorite() {
        heart.disabled = true;
        try {
            const result = await request(settings.url, "PATCH", JSON.stringify({favorite: !settings.favorite}));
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
        const active = () => sheet.open && options.contains(preview) && change.onclick === editCover;
        const note = data.cards.length ? "AI uses dish names from this menu. Generation may count toward your AI allowance." : "";
        preview.style.aspectRatio = art.clientWidth + " / " + art.clientHeight;
        progress.textContent = note;
        generate.hidden = !data.cards.length;
        reset.hidden = !settings.cover;
        let candidate, url, confirming = false;
        function clear() {
            if (url) URL.revokeObjectURL(url);
            candidate = url = null;
            preview.hidden = save.hidden = true;
            preview.removeAttribute("src");
            input.value = "";
        }
        sheet.addEventListener("close", clear, {once:true});

        async function run(message, operation) {
            confirming = false;
            reset.textContent = "Restore default cover";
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
        generate.onclick = () => run("Generating a cover from your menu…", async () => {
            const response = await request(settings.generate, "POST", "{}");
            await show(await response.blob());
        });
        async function apply(file) {
            const body = new FormData();
            if (file) body.append("cover", file, file.name || "cover.webp");
            const response = await request(settings.url, file ? "POST" : "DELETE", file ? body : undefined);
            settings.cover = (await response.json()).cover;
            if (change.onclick === editCover) showArt();
            if (active()) sheet.close();
        }
        save.onclick = () => run("Saving cover…", () => apply(candidate));
        reset.onclick = () => {
            if (confirming) return run("Restoring default…", () => apply(null));
            confirming = true;
            reset.textContent = "Confirm restore default";
        };
    };
}
