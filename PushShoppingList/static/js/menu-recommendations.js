// Shortcuts to the existing menu cards. Only the full cards own cart, plan and selection state.
function menuRecommendations(data, groups, ui) {
    "use strict";
    const {feed, nav, find, element, button, modal, options, sheet, alertSheet, externalLink,
        recipeActions, jumpTo, trackMenu, scroller, menuTop} = ui;
    const settings = data.banner;
    const dishes = new Map();
    for (const {group, dishes:items} of groups) {
        for (const {row, item} of items) {
            if (row.url) dishes.set(row.url, {row, item, group, favorite:row.favorite});
        }
    }
    const orders = new Map(Object.entries(settings.orders));
    const dateLabel = new Intl.DateTimeFormat(undefined, {month:"short", day:"numeric", year:"numeric"});
    let filtered = false, destroyed = false, pending, refreshTimer;
    const clone = id => find(id).content.firstElementChild.cloneNode(true);

    function why() {
        modal("How menu picks work");
        options.append(
            element("div", "Favorites, dishes you rated 4 or 5 stars, and sections you’ve ordered from guide these picks. With little history, you’ll see a mix from across the menu."),
            element("div", "We skip known food rule conflicts. Menu information can be incomplete. Check dietary needs with the restaurant."),
            element("strong", "Order again"),
            element("div", "Open a dish’s ••• menu and choose “I ordered this” to save its last order date. Opening an ordering link doesn’t record a purchase.")
        );
    }

    function tile({url, reason}, repeat) {
        const {row, group, item} = dishes.get(url);
        const card = clone("#cbSuggestion");
        const show = card.querySelector(".cb-show-dish");
        show.setAttribute("aria-label", "Show " + row.name + " in menu");
        show.onclick = () => {
            group.open = true;
            jumpTo(item, item.querySelector(".cb-dish-title"));
        };
        const image = card.querySelector(".cb-suggestion-image");
        const placeholder = () => image.replaceChildren(clone("#cbNoPhoto"));
        if (row.image) {
            const photo = cookbookImage(row, repeat ? "160px" : "218px");
            photo.loading = "lazy";
            photo.onerror = placeholder;
            if (row.srcset) photo.srcset = row.srcset;
            photo.src = row.image;
            image.append(photo);
            if (row.aiImage) image.append(element("span", "AI image", "ia-ai-image"));
        } else placeholder();
        show.querySelector("strong").textContent = row.name;
        const actions = card.querySelector(".cb-quick-actions");
        actions.setAttribute("aria-label", "Quick actions for " + row.name);
        actions.onclick = () => recipeActions(row);
        card.querySelector("small").textContent = reason;
        const price = card.querySelector(".cb-suggestion-price");
        if (row.price) price.append(element("span", row.price));
        if (repeat && row.orderUrl) {
            const link = externalLink("Order ↗", row.orderUrl);
            link.setAttribute("aria-label", "Order " + row.name + " online");
            price.append(link);
        }
        return card;
    }

    const observer = new ResizeObserver(entries => {
        for (const entry of entries) updateArrows(entry.target);
    });
    function updateArrows(list) {
        const arrows = list.previousElementSibling.querySelector(".cb-slide");
        const remaining = list.scrollWidth - list.clientWidth;
        arrows.hidden = remaining <= 1;
        arrows.firstElementChild.disabled = list.scrollLeft < 1;
        arrows.lastElementChild.disabled = list.scrollLeft >= remaining - 1;
    }

    function createRow(id, title, repeat) {
        const section = clone("#cbSuggestions");
        section.id = id;
        section.classList.toggle("cb-repeat", repeat);
        const heading = section.querySelector("h3");
        heading.id = id + "-title";
        heading.querySelector("span").textContent = title;
        heading.querySelectorAll("svg")[repeat ? 1 : 0].remove();
        section.setAttribute("aria-labelledby", heading.id);
        const help = section.querySelector(".cb-why");
        help.hidden = repeat;
        help.onclick = why;
        const jump = () => jumpTo(section, heading);
        const shortcut = button(title, jump, "cb-suggestion-jump");
        shortcut.setAttribute("aria-controls", section.id);
        shortcut.hidden = true;
        const list = section.querySelector("ul");
        list.onscroll = () => updateArrows(list);
        for (const [index, arrow] of section.querySelectorAll(".cb-slide button").entries()) {
            arrow.onclick = () => list.scrollBy({left:(index ? 1 : -1) * list.clientWidth, behavior:"auto"});
        }
        observer.observe(list);
        function display() {
            section.hidden = shortcut.hidden = filtered || !list.childElementCount;
            trackMenu();
        }
        function render(rows) {
            const top = groups[0].group.getBoundingClientRect().top;
            const keepPlace = feed.offsetWidth && top <= menuTop() + 1;
            list.replaceChildren(...rows.map(row => tile(row, repeat)));
            display();
            if (keepPlace) scroller.scrollTop += groups[0].group.getBoundingClientRect().top - top;
            updateArrows(list);
        }
        return {section, shortcut, render, display, jump};
    }

    const again = createRow("cb-again", "Order again", true);
    const picks = createRow("cb-picks", "Picked for you", false);
    feed.prepend(again.section, picks.section);
    nav.prepend(again.shortcut, picks.shortcut);
    function renderOrders() {
        const rows = [...orders].reverse().filter(([url]) => dishes.has(url))
            .sort((a,b) => b[1].localeCompare(a[1]))
            .map(([url, date]) => ({url, reason:"Last ordered " + dateLabel.format(new Date(date + "T12:00:00"))}));
        again.render(rows);
    }

    // Never block the menu or show stale results while navigating between cookbooks.
    let suggestions = [];
    function renderPicks() {
        picks.render(suggestions.filter(({url}) => dishes.has(url) && !orders.has(url)));
    }
    async function refresh() {
        if (destroyed || dishes.size < 2) return;
        pending?.abort();
        const request = pending = new AbortController();
        try {
            const response = await fetch(settings.picksUrl, {cache:"no-store", signal:request.signal});
            if (!response.ok || response.redirected) throw new Error();
            const result = await response.json();
            if (request.signal.aborted) return;
            suggestions = result.picks;
            renderPicks();
        } catch {
            if (!request.signal.aborted) picks.render([]);
        }
    }
    renderOrders();
    refresh();

    function editOrder(row) {
        modal(row.name);
        const today = new Date();
        const local = new Date(today.getTime() - today.getTimezoneOffset()*60000).toISOString().slice(0,10);
        const label = element("label", "Last ordered");
        const date = element("input");
        date.type = "date";
        date.required = true;
        date.max = local;
        date.value = orders.get(row.url) || local;
        label.append(date);
        const note = element("small", "This saves the date in Order again. It won’t place an order.");
        const save = button("Save order date", () => update(false), "cb-primary");
        const remove = button("Remove from Order again", () => update(true), "cb-danger");
        options.append(label, note, save);
        if (orders.has(row.url)) options.append(remove);
        date.focus();
        async function update(clear) {
            if (!clear && !date.reportValidity()) return;
            save.disabled = remove.disabled = true;
            try {
                const response = await fetch(settings.ordersUrl, {
                    method:clear ? "DELETE" : "PUT",
                    headers:{"Content-Type":"application/json", "X-Requested-With":"fetch"},
                    body:JSON.stringify({url:row.url, date:date.value}),
                });
                const result = await response.json().catch(() => ({}));
                if (!response.ok || !result.orders) {
                    throw new Error(result.error || "Couldn’t save the order date. Please try again.");
                }
                if (destroyed) return;
                const active = sheet.open && options.contains(save);
                if (active) sheet.close();
                orders.clear();
                for (const [url, day] of Object.entries(result.orders)) orders.set(url, day);
                renderOrders();
                renderPicks();
                refresh();
                if (active && !clear && !filtered) again.jump();
            } catch (error) {
                if (sheet.open && options.contains(save)) alertSheet(error.message);
            } finally {
                save.disabled = remove.disabled = false;
            }
        }
    }

    return {
        addOrderAction(row) {
            options.append(button(orders.has(row.url) ? "Edit order date" : "I ordered this", () => editOrder(row)));
        },
        filter(active) {
            filtered = active;
            again.display();
            picks.display();
        },
        favoriteChanged(url, favorite) {
            const dish = dishes.get(url);
            if (!dish || dish.favorite === favorite) return;
            dish.favorite = favorite;
            clearTimeout(refreshTimer);
            refreshTimer = setTimeout(refresh, 200);
        },
        destroy() {
            destroyed = true;
            pending?.abort();
            clearTimeout(refreshTimer);
            observer.disconnect();
        },
    };
}
