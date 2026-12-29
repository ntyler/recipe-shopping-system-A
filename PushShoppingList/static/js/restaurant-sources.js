/* Restaurant Sources shares the recipe editor and its progressive usage drawer. */
window.masterEditor.mount(function restaurantSources() {
    const root = document.querySelector(".rs-directory");
    if (!root) return;
    const {signal, listen, onLeave} = window.masterEditor;
    const find = selector => root.querySelector(selector);
    const rows = find("#sourceRows");
    const search = find("[type=search]");
    const filter = find("#sourceFilter");
    const sort = find("#sourceSort");
    const progress = find("#sourceProgress");
    const alert = find("#sourceError");
    const popover = find(".rs-menu");
    const dialog = find("dialog");
    const body = find(".rs-body");
    const editor = find("[data-restaurant-edit-modal]");
    const form = editor.querySelector("[data-restaurant-master]");
    const api = "/api/master-data/restaurant-sources";
    const editId = new URLSearchParams(location.search).get("edit_restaurant_id");
    let data = new Map(), version = 0, request = 0, frame = 0, pending = 0, changed = false;

    const esc = value => String(value ?? "").replace(/[&<>"']/g, c =>
        ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"})[c]);
    const safe = (value, local = false) => {
        try {
            if (!value) return "";
            const url = new URL(value, local ? location.origin : undefined);
            if (local && url.origin !== location.origin) return "";
            return ["http:", "https:"].includes(url.protocol) ? esc(url.href) : "";
        } catch { return ""; }
    };
    const anchor = (href, label) => href
        ? `<a href="${href}" target="_blank" rel="noopener noreferrer">${esc(label)} ↗</a>` : "";
    const map = row => row.address && "https://www.google.com/maps/search/?api=1&query=" + encodeURIComponent(row.address);
    const button = (action, label, css = "", title = "") =>
        `<button type="button" data-rs="${action}" class="${css}" ${title ? 'aria-label="' + esc(title) + '"' : ""}>${esc(label)}</button>`;
    const name = row => row.name || "Unnamed restaurant";
    const archived = row => row.status === "Archived";
    const label = row => [name(row), row.address || row.phone].filter(Boolean).join(" · ");
    const findRow = id => data.get(id);

    async function call(payload) {
        const response = await fetch(api, {signal, ...(payload ? {
            method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload)
        } : {})});
        const result = await response.json().catch(() => {
            throw new Error("Could not read restaurant sources. Please reload and try again.");
        });
        if (!response.ok || !result.ok) throw new Error(result.error || "Unable to load restaurants.");
        return result;
    }

    function showError(error) {
        if (signal.aborted) return;
        const target = dialog.open ? dialog.querySelector("[role=alert]") : alert;
        target.textContent = error.message || "Unable to load restaurants.";
        if (!dialog.open) target.insertAdjacentHTML("beforeend", button("retry", "Reload"));
        target.hidden = false;
    }

    function rowMarkup(row) {
        const initials = name(row).split(/\s+/).slice(0, 2).map(word => word[0]).join("").toUpperCase();
        const logo = safe(row.logo, true);
        const links = [anchor(safe(row.website), "Website"), anchor(safe(row.menu), "Menu")].filter(Boolean);
        const score = Math.min(5, Math.max(0, Number(row.rating) || 0));
        const place = [row.city, row.state].filter(Boolean).join(", ") || row.address;
        const issues = row.missing.map(item => "Missing " + item.toLowerCase());
        if (row.duplicates.length) issues.push("Possible duplicate");
        if (row.ambiguous) issues.push(row.ambiguous + " uncertain links");
        if (row.legacy) issues.push(row.legacy + " legacy links");
        return `<tr data-id="${esc(row.id)}">
            <td><div class="rs-identity">
                <span class="rs-logo"><span aria-hidden="true">${esc(initials)}</span>${logo ? '<img width="40" height="40" alt="' + esc(name(row)) + ' logo" decoding="async" data-src="' + logo + '">' : ""}</span>
                <div><strong>${esc(name(row))}</strong><div class="rs-links">${links.join("")}</div></div>
            </div></td>
            <td>${place ? anchor(safe(map(row)), place) : "—"}</td>
            <td data-label="Rating">${score ? `<span class="rs-stars" aria-label="${score} out of 5" title="${score} out of 5">
                <span aria-hidden="true">${"★".repeat(Math.round(score))}${"☆".repeat(5 - Math.round(score))}</span></span>` : "—"}</td>
            <td data-label="Recipes">${row.recipes || row.ambiguous ? button("recipes", row.recipes, "rs-link", "View recipes for " + name(row)) : 0}</td>
            <td data-label="Cookbooks">${row.cookbooks.length ? button("cookbooks", row.cookbooks.length, "rs-link", "View cookbooks for " + name(row)) : 0}</td>
            <td><span class="rs-state" data-state="${esc(row.status)}" title="${esc(issues.join(" · "))}">${esc(row.status)}</span>
                ${!archived(row) && row.duplicates.length ? button("review", "Possible duplicate", "rs-link") : ""}</td>
            <td><div class="rs-actions">
                ${row.merged_into ? button("survivor", "Merged") : archived(row) ? button("restore", "Restore") : button("edit", "Edit", "", "Edit " + name(row))}
                ${button("more", "•••", "", "More actions for " + name(row))}
            </div></td></tr>`;
    }

    const filters = {
        "Possible duplicates": row => row.duplicates.length,
        "Missing website": row => !row.website,
        "Missing address": row => !row.address,
        "Unused": row => !row.in_use && !archived(row)
    };
    const byName = (a,b) => name(a).localeCompare(name(b));
    const sorts = {
        name: byName, reverse: (a,b) => byName(b,a), city: (a,b) => a.city.localeCompare(b.city),
        recipes: (a,b) => b.recipes - a.recipes, cookbooks: (a,b) => b.cookbooks.length - a.cookbooks.length,
        updated: (a,b) => String(b.updated || "").localeCompare(String(a.updated || "")),
        rating: (a,b) => Number(b.rating) - Number(a.rating)
    };

    function render(restorePosition = false) {
        cancelAnimationFrame(frame);
        const query = search.value.toLowerCase().trim();
        const match = filters[filter.value] || (row => !filter.value || row.status === filter.value);
        const list = [...data.values()].filter(row => match(row) && (!query ||
            [row.name, row.phone, row.address, row.website, row.menu].join(" ").toLowerCase().includes(query)));
        list.sort((a,b) => sorts[sort.value](a,b) || byName(a,b));
        const empty = find("#sourceEmpty");
        empty.textContent = data.size ? "No matching restaurants. Try a different search or filter." :
            "No restaurant sources yet. Add your first restaurant above.";
        empty.hidden = !!list.length;
        rows.closest("table").hidden = !list.length;
        const count = [...data.values()].filter(filters["Possible duplicates"]).length;
        const duplicates = find('[data-rs="duplicates"]');
        duplicates.hidden = !count;
        duplicates.textContent = "Review possible duplicates (" + count + ")";
        find("#sourceCount").textContent = "(" + data.size + ")";
        const scroll = root.closest("main");
        const top = scroll?.scrollTop || 0;
        let restore = restorePosition === true && top > 0;
        rows.replaceChildren();
        let loaded = 0;
        function chunk() {
            if (signal.aborted) return;
            const batch = list.slice(loaded, loaded + (loaded ? 120 : 16));
            rows.insertAdjacentHTML("beforeend", batch.map(rowMarkup).join(""));
            loaded += batch.length;
            progress.textContent = loaded === list.length ?
                list.length + (list.length === 1 ? " restaurant" : " restaurants") :
                "Loading " + loaded + " of " + list.length + " restaurants…";
            if (loaded < list.length) frame = requestAnimationFrame(chunk);
            if (restore && scroll) {
                scroll.scrollTop = top;
                restore = scroll.scrollTop + 1 < top;
            }
            for (let i = loaded - batch.length; i < loaded; i++) {
                const img = rows.children[i].querySelector("img");
                if (!img) continue;
                img.onerror = () => img.remove();
                img.fetchPriority = i < 8 ? "high" : "low";
                img.src = img.dataset.src;
            }
        }
        chunk();
    }

    async function load(initial = false) {
        const current = ++version;
        alert.hidden = true;
        try {
            const result = await call();
            if (signal.aborted || current !== version) return;
            data = new Map(result.sources.map(row => [row.id, row]));
            render(!initial);
            if (initial && editId) {
                const row = findRow(editId);
                if (!row || archived(row)) throw new Error("This source is archived or no longer available.");
                await openEditor(row, "edit", find('[data-rs="add"]'));
            }
        } catch (error) {
            if (!data.size) progress.textContent = "Restaurants unavailable";
            showError(error);
        }
    }

    async function openEditor(row, action, trigger) {
        const token = ++request;
        const detail = row ? await call({action: "detail", id: row.id}) : {};
        if (token !== request || signal.aborted || !editor.hidden) return;
        form.dataset.revision = detail.revision || "";
        editRecipeRestaurantSource(trigger, null, detail.restaurant || {});
        if (action === "recipes") openRecipeRestaurantUsagePanel(trigger);
        if (action === "refresh") fetchRecipeRestaurantDetails(form.querySelector("[data-restaurant-fetch-button]"));
    }

    function more(row, trigger) {
        popover.dataset.id = row.id;
        popover.innerHTML = [
            row.recipes || row.ambiguous ? button("recipes", "View recipes") : "",
            row.cookbooks.length ? button("cookbooks", "View cookbooks") : "",
            row.menus.length ? button("menus", "View menus (" + row.menus.length + ")") : "",
            anchor(safe(row.website), "Website"), anchor(safe(row.menu), "Menu"), anchor(safe(map(row)), "Open in Maps"),
            !archived(row) ? button("refresh", "Refresh restaurant information") : "",
            !archived(row) ? button("review", "Review duplicates") : "",
            !archived(row) && !row.in_use ? button("archive", "Archive") : ""
        ].join("") || "<span>No available actions</span>";
        popover.showPopover();
        const rect = trigger.getBoundingClientRect();
        popover.style.left = Math.max(8, rect.right - popover.offsetWidth) + "px";
        popover.style.top = Math.max(8, Math.min(rect.bottom + 4, innerHeight - popover.offsetHeight - 8)) + "px";
        popover.querySelector("button,a")?.focus();
    }

    function panel(row, title, content) {
        dialog.dataset.id = row.id;
        delete dialog.dataset.other;
        find("#sourceDialogTitle").textContent = title;
        dialog.querySelector("[role=alert]").hidden = true;
        body.innerHTML = content;
        if (!dialog.open) dialog.showModal();
        body.scrollTop = 0;
    }

    function related(row, type) {
        const cookbook = type === "cookbooks";
        const links = row[type].map(item => {
            const key = encodeURIComponent(item.id);
            const href = cookbook ? root.dataset.cookbook + key : root.dataset.menu.replace("SOURCE_ID", key);
            return `<li>${anchor(esc(href), item.name || "Untitled")}</li>`;
        });
        panel(row, (cookbook ? "Cookbooks" : "Menus") + " using " + name(row), "<ul>" + links.join("") + "</ul>");
    }

    function review(row, ids = row.duplicates) {
        const peers = ids.map(findRow).filter(Boolean);
        const options = peers.map(peer => `<section data-other="${esc(peer.id)}">
            <strong>${esc(label(peer))}</strong>
            <p>${peer.recipes} recipes · ${peer.menus.length} menus · ${esc(peer.phone || peer.website)}</p>
            <div class="rs-actions">${button("preview", "Compare")}${button("keep", "Keep both")}${button("ignore", "Ignore")}</div>
        </section>`);
        const candidates = [...data.values()].filter(item => !archived(item) && item.id !== row.id && !ids.includes(item.id));
        const compare = candidates.length ? `<section>
            <label for="otherSource">Compare another restaurant</label>
            <select id="otherSource">
                <option value="">Choose a source</option>
                ${candidates.map(item => `<option value="${esc(item.id)}">${esc(label(item))}</option>`).join("")}
            </select>
            ${button("compare", "Compare")}
        </section>` : "";
        panel(row, "Review duplicates", `<strong>${esc(label(row))}</strong>
            <p>Compare locations before merging. Keep both marks separate locations. Ignore hides a suggestion.</p>
            ${options.join("") || "<p>No possible duplicates found.</p>"}${compare}`);
    }

    async function preview(primary, other) {
        const token = ++request;
        const result = await call({action: "preview", id: primary.id, other: other.id});
        if (!dialog.open || token !== request) return;
        const {impact, conflicts, automatic} = result;
        const fields = Object.entries(conflicts).map(([key, values]) => {
            const choice = values.map((obj, i) => {
                const value = Object.values(obj).map(v => typeof v === "object" ? JSON.stringify(v) : v).join(" · ");
                return `<label><input type="radio" name="${esc(key)}" value="${esc(i ? other.id : primary.id)}" ${i ? "" : "checked"}>
                    <span>${i ? "Other" : "Primary"} · ${esc(value || "Uploaded logo")}</span></label>`;
            }).join("");
            return `<fieldset><legend>${esc(key)}</legend>${choice}</fieldset>`;
        });
        panel(primary, "Preview merge", `<strong>Keep · ${esc(label(primary))}</strong>
            <p>Archive · ${esc(label(other))}</p>
            ${button("swap", "Switch primary restaurant")}
            <p>Move direct links for ${impact.recipes} recipes and ${impact.menus} menus.
                ${impact.cookbooks} linked cookbooks keep their recipes. Menu item links stay unchanged.</p>
            ${automatic.length ? "<p>Fill missing details · " + esc(automatic.join(", ")) + "</p>" : ""}
            ${fields.length ? "<h3>Choose details to keep</h3>" : ""}${fields.join("")}
            <label><input type="checkbox" id="mergeConfirm"> I understand this merge cannot be undone here.</label>
            <div class="rs-actions">${button("close", "Cancel")}${button("merge", "Merge restaurants", "rs-primary")}</div>`);
        dialog.dataset.other = other.id;
        dialog.dataset.revision = result.revision;
        const merge = body.querySelector('[data-rs="merge"]');
        merge.disabled = true;
        body.querySelector("#mergeConfirm").onchange = event => { merge.disabled = !event.target.checked; };
    }

    async function handle(trigger) {
        const action = trigger.dataset.rs;
        const row = findRow(trigger.closest("[data-id]")?.dataset.id);
        const other = findRow(trigger.closest("[data-other]")?.dataset.other);
        if (popover.matches(":popover-open")) popover.hidePopover();
        alert.hidden = true;
        switch (action) {
            case "close": return dialog.close();
            case "retry": return load();
            case "existing":
                dialog.close();
                return openEditor(row, "edit", find('[data-rs="add"]'));
            case "duplicates":
                filter.value = "Possible duplicates";
                search.value = "";
                return render();
            case "more": return more(row, trigger);
            case "menus": case "cookbooks": return related(row, action);
            case "review": return review(row);
            case "compare": {
                const selected = findRow(find("#otherSource").value);
                if (!selected) throw new Error("Choose another restaurant to compare.");
                return preview(row, selected);
            }
            case "swap": return preview(other, row);
            case "preview": return preview(row, other);
            case "survivor": {
                const survivor = findRow(row.merged_into);
                if (!survivor || archived(survivor)) throw new Error("This restaurant is no longer active.");
                return openEditor(survivor, "edit", trigger);
            }
            case "add": case "edit": case "recipes": case "refresh":
                return openEditor(row, action,
                    popover.contains(trigger) ? rows.querySelector(`[data-id="${CSS.escape(row.id)}"] [data-rs="more"]`) : trigger);
        }
        const payload = {id: row.id, action, confirmed: true};
        if (action === "archive" || action === "restore") {
            if (!confirm((action === "archive" ? "Archive " : "Restore ") + label(row) + "?")) return;
            payload.revision = row.revision;
        } else if (action === "merge") {
            if (!body.querySelector("#mergeConfirm")?.checked) return;
            payload.other = other.id;
            payload.revision = dialog.dataset.revision;
            payload.choices = Object.fromEntries([...body.querySelectorAll("input[type=radio]:checked")].map(el => [el.name, el.value]));
        } else if (action === "keep" || action === "ignore") {
            payload.other = other.id;
        } else return;
        await call(payload);
        dialog.close();
        try { localStorage.setItem("restaurant-source-change", String(Date.now())); } catch {}
        await load();
    }

    root.addEventListener("click", async event => {
        const trigger = event.target.closest("[data-rs]");
        if (!trigger || trigger.disabled) return;
        if (trigger.hasAttribute("aria-busy")) return;
        try {
            trigger.setAttribute("aria-busy", "true");
            await handle(trigger);
        } catch (error) { showError(error); }
        finally { trigger.removeAttribute("aria-busy"); }
    });
    search.oninput = () => {
        clearTimeout(pending);
        pending = setTimeout(render, 100);
    };
    filter.onchange = sort.onchange = render;
    listen(window, "restaurant-source-saved", () => load());
    listen(window, "restaurant-usage-changed", () => load());
    listen(window, "restaurant-source-select", event => {
        const choices = event.detail.map(item => findRow(item.restaurant_id)).filter(Boolean);
        if (choices.length === 1) openEditor(choices[0], "edit", find('[data-rs="add"]')).catch(showError);
        else if (choices.length) panel(choices[0], "Choose an existing restaurant", choices.map(item =>
            `<section data-id="${esc(item.id)}">${button("existing", label(item))}</section>`).join(""));
    });
    listen(window, "storage", event => {
        if (event.key === "restaurant-source-change") {
            if (document.hidden) changed = true;
            else load();
        }
    });
    listen(document, "visibilitychange", () => {
        if (!document.hidden && changed) { changed = false; load(); }
    });
    listen(window, "beforeunload", event => {
        if (!editor.hidden && (form.dataset.saving || recipeRestaurantEditHasChanges(form))) event.preventDefault();
    });

    onLeave(() => {
        clearTimeout(pending);
        cancelAnimationFrame(frame);
        if (!editor.hidden) closeRecipeRestaurantSourceModal({force: true});
        editor.remove();
    });
    load(true);
});
