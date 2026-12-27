(() => {
    "use strict";
    const root = document.getElementById("home-address-section");
    if (!root) return;
    const find = selector => root.querySelector(selector);
    const editor = find("#homeAddressEditor");
    const inputs = [...editor.querySelectorAll("input")];
    const save = editor.querySelector("button[type=submit]");
    const menu = find("#addressMenu");
    const overview = find(".address-overview");
    const status = find(".address-status");
    const list = find("[data-address-list]");
    const street = editor.elements.address_street;
    const scrollRegion = appMainScrollRegion();
    let current, saved, draft, opener;
    let saving = false;

    const isActive = entry => entry.full_address === current.full_address;
    const nameOf = entry => entry.label || (isActive(entry) ? "Home" : "Saved address");
    const fields = address => Object.fromEntries(inputs.map(input => [
        input.name, address[input.name.slice("address_".length)] || "",
    ]));
    const changed = () => draft && inputs.some(input => input.value.trim() !== draft.original[input.name]);
    const hasLocation = values => ["street", "city", "zip", "state", "county"].some(key =>
        values["address_" + key]?.trim());
    const text = (node, value) => { node.textContent = value; };

    function notify(message = "", error = false) {
        text(status, message);
        status.classList.toggle("is-error", error);
        if (error) status.scrollIntoView({block: "nearest"});
    }

    function update(data) {
        current = data.home_address || current;
        saved = data.home_address_history;
        const hasAddress = Boolean(current.full_address);
        const selected = saved.find(isActive);
        find(".address-current").hidden = !hasAddress;
        find(".address-empty").hidden = hasAddress;
        text(find("[data-current-label]"), selected?.label || current.label || "Home");
        const locality = [current.city, [current.state, current.zip].filter(Boolean).join(" ")].filter(Boolean).join(", ");
        text(find("#homeAddressSummary"), [
            [current.street, current.apartment].filter(Boolean).join(", "),
            locality, current.county, current.country,
        ].filter(Boolean).join("\n"));

        find(".address-saved").hidden = !hasAddress && !saved.length;
        find('.address-saved [data-address-action="add"]').hidden = !hasAddress;
        find("[data-address-empty]").hidden = !!saved.length;
        text(find(".address-count"), saved.length);
        list.hidden = !saved.length;
        const template = find("#savedAddressRow");
        list.replaceChildren(...saved.map(entry => {
            const row = template.content.firstElementChild.cloneNode(true);
            row.dataset.entryId = entry.id;
            const name = nameOf(entry);
            text(row.querySelector("strong"), name);
            const shortAddress = [entry.street, entry.apartment, entry.city, entry.state].filter(Boolean).join(", ");
            text(row.querySelector(".address-description span"), shortAddress || entry.full_address);
            const stamp = row.querySelector("small");
            const date = new Date(entry.saved_at);
            stamp.title = entry.saved_at_display;
            text(stamp, entry.saved_at ? "Saved " + (Number.isNaN(date.getTime()) ? entry.saved_at_display :
                window.interfaceFormats?.date(date) ?? date.toLocaleDateString(undefined, {month:"short", day:"numeric", year:"numeric"})) : "");
            row.querySelector(".address-active").hidden = !isActive(entry);
            row.querySelector('[data-address-action="use"]').hidden = isActive(entry);
            row.querySelector('[data-address-action="menu"]').setAttribute("aria-label", "Actions for " + name);
            return row;
        }));

        // Keep already-loaded settings and the Rules editor in sync without a page refresh.
        document.querySelectorAll("[data-saved-location-count]").forEach(el => text(el, saved.length));
        const location = document.querySelector("[data-rules-home-location]");
        if (location) text(location, current.full_address || "No Full Address saved.");
        const rules = document.getElementById("rulesEditorData");
        if (rules) text(rules, JSON.stringify({...JSON.parse(rules.textContent), home_address: current}));
    }

    function refresh(page) {
        const source = page.getElementById("homeAddressData");
        if (source && !saving) update(JSON.parse(source.textContent));
    }
    window.homeAddressWorkspace = {refresh, update, editing:()=>draft || saving};
    refresh(document);

    function resetError() {
        street.removeAttribute("aria-invalid");
        text(find("#addressFieldError"), "");
    }

    function syncSave() {
        save.disabled = saving || draft?.locating || !changed();
    }

    function edit(mode, entry = {}) {
        notify();
        resetError();
        const rename = mode === "rename";
        const add = mode === "add";
        const original = fields(entry);
        draft = {mode, original, entry};
        for (const input of inputs) {
            input.value = original[input.name];
            input.closest("label").hidden = rename && input.name !== "address_label";
        }
        text(find("#addressEditTitle"), rename ? "Rename Address" : add ? "Add Address" : "Edit Address");
        text(find("#addressEditHelp"), rename ? entry.full_address :
            add ? "Saving makes this your active shopping address." :
            isActive(entry) ? "Changes will update your active shopping address." :
                "Your active shopping address will stay the same.");
        const limit = Number(editor.dataset.historyLimit);
        if (limit && saved.length >= limit && (add || !entry.id)) {
            find("#addressEditHelp").append(" Your list is full. Saving a new address will replace the last saved entry.");
        }
        text(save, rename ? "Save Name" : "Save Address");
        overview.hidden = true;
        editor.hidden = false;
        syncSave();
        scrollRegion.scrollTop = 0;
        if (rename) {
            editor.elements.address_label.focus();
            editor.elements.address_label.select();
        }
        else find("#addressEditTitle").focus({preventScroll: true});
    }

    function closeEditor() {
        draft?.lookup?.abort();
        draft = null;
        editor.reset();
        editor.hidden = true;
        overview.hidden = false;
        inputs.forEach(input => { input.disabled = false; });
        notify();
        if (root.getClientRects().length) {
            scrollRegion.scrollTop = 0;
            find("h3").focus({preventScroll: true});
        }
    }

    editor.addEventListener("input", () => {
        resetError();
        syncSave();
    });
    window.addEventListener("beforeunload", event => {
        if (!changed()) return;
        event.preventDefault();
        event.returnValue = "";
    });

    async function locate() {
        edit("add");
        const pending = draft;
        pending.locating = true;
        pending.lookup = new AbortController();
        inputs.forEach(input => { input.disabled = true; });
        notify("Finding your location…");
        try {
            if (!locationOriginCanUseDeviceLocation() || !navigator.geolocation) {
                throw new Error("Location is unavailable in this browser.");
            }
            const position = await getCurrentDevicePosition();
            if (pending !== draft) return;
            notify("Looking up your address…");
            const timer = setTimeout(() => pending.lookup.abort(), 15000);
            let data;
            try {
                const response = await fetch("/api/reverse_geocode", {
                    method: "POST", signal: pending.lookup.signal,
                    headers: {"Content-Type": "application/json", "X-Requested-With": "fetch"},
                    body: JSON.stringify({latitude: position.coords.latitude, longitude: position.coords.longitude}),
                });
                if (response.ok) data = await response.json();
            } catch {
                // Keep provider details and coordinates out of user-facing errors.
            } finally {
                clearTimeout(timer);
            }
            if (pending !== draft) return;
            if (pending.lookup.signal.aborted) throw new Error("Address lookup timed out.");
            if (!data?.ok || !data.address || !hasLocation(fields(data.address))) {
                throw new Error("Couldn’t find an address here.");
            }
            const values = fields(data.address);
            inputs.forEach(input => { input.value = values[input.name]; });
            notify("Review the detected address before saving.");
        } catch (error) {
            if (pending === draft) notify(friendlyGeolocationError(error) + " You can enter your address manually.", true);
        } finally {
            if (pending === draft) {
                pending.locating = false;
                inputs.forEach(input => { input.disabled = false; });
                syncSave();
            }
        }
    }

    async function submit(url, body, message) {
        if (saving) return;
        saving = true;
        const label = save.textContent;
        const active = document.activeElement;
        const actionRow = active?.closest("li") || (menu.contains(active) ? opener?.closest("li") : null);
        const controls = [...root.querySelectorAll("button:enabled"), ...inputs];
        controls.forEach(el => { el.disabled = true; });
        if (draft) text(save, "Saving…");
        notify("Saving…");
        try {
            const response = await fetch(url, {method: "POST", headers: {"X-Requested-With": "fetch"}, body});
            const data = await response.json().catch(() => null);
            if (!response.ok || !data?.ok) {
                notify(data?.error || "Couldn’t save changes. Please try again.", true);
                return;
            }
            if (draft) closeEditor();
            update(data);
            window.storesWorkspace?.invalidate();
            window.shoppingWorkspace?.refresh();
            notify(message);
            if (root.getClientRects().length) {
                if (actionRow) {
                    const row = [...list.children].find(item => item.dataset.entryId === actionRow.dataset.entryId);
                    (row?.querySelector('[data-address-action="menu"]') || find("h3")).focus({preventScroll: true});
                }
                status.scrollIntoView({block:"nearest"});
            }
        } catch {
            notify("Couldn’t save changes. Check your connection and try again.", true);
        } finally {
            saving = false;
            controls.forEach(el => { el.disabled = false; });
            text(save, label);
            syncSave();
            if (draft && active?.isConnected) active.focus({preventScroll: true});
        }
    }

    const historyUrl = (entry, operation) =>
        "/api/home_address_history/" + encodeURIComponent(entry.id) + "/" + operation;

    editor.addEventListener("submit", event => {
        event.preventDefault();
        if (!draft || save.disabled) return;
        const {entry, mode} = draft;
        if (mode === "rename") {
            const body = new FormData();
            body.set("label", editor.elements.address_label.value.trim());
            return submit(historyUrl(entry, "label"), body, "Address renamed.");
        }
        const fullAddress = buildAddressSummaryFromForm(editor);
        const duplicate = saved.some(item => item.id !== entry.id && item.full_address === fullAddress);
        const body = new FormData(editor);
        if (duplicate || !hasLocation(Object.fromEntries(body))) {
            street.setAttribute("aria-invalid", "true");
            text(find("#addressFieldError"), duplicate ? "This address is already in Saved Addresses." :
                "Enter a street, city, region or postal code.");
            street.focus();
            return;
        }
        body.set("action", entry.id ? "edit" : "save");
        if (entry.id) body.set("entry_id", entry.id);
        submit(formActionUrl(editor), body, "Address saved.");
    });

    function use(entry) {
        const body = new FormData();
        body.set("action", "use");
        body.set("entry_id", entry.id);
        submit(formActionUrl(editor), body, "Active shopping address updated.");
    }

    function remove(entry) {
        const consequence = isActive(entry) ? " It will remain your active shopping address." : "";
        if (confirm("Remove “" + nameOf(entry) + "” from Saved Addresses?" + consequence)) {
            submit(historyUrl(entry, "delete"), null, "Removed from Saved Addresses.");
        }
    }

    // The native popover handles outside clicks and Escape. Place it above the mobile bar.
    function positionMenu() {
        const rect = opener.getBoundingClientRect();
        const bar = document.querySelector(".app-mobile-bottom-nav")?.getBoundingClientRect();
        const bottom = (bar?.height ? bar.top : innerHeight) - 8;
        const height = menu.offsetHeight;
        const top = rect.bottom + height < bottom ? rect.bottom : rect.top - height;
        menu.style.top = Math.max(8, Math.min(top, bottom - height)) + "px";
        menu.style.left = Math.max(8, Math.min(rect.right, innerWidth - 8) - menu.offsetWidth) + "px";
    }

    menu.addEventListener("toggle", event => {
        const open = event.newState === "open";
        opener?.setAttribute("aria-expanded", String(open));
        if (open) {
            positionMenu();
            menu.querySelector("button").focus({preventScroll: true});
        }
    });
    menu.addEventListener("keydown", event => {
        const items = [...menu.querySelectorAll("button:not([hidden])")];
        const index = items.indexOf(document.activeElement);
        const next = {ArrowDown: index + 1, ArrowUp: index - 1, Home: 0, End: items.length - 1}[event.key];
        if (next !== undefined) {
            event.preventDefault();
            items[(next + items.length) % items.length].focus();
        }
        if (event.key === "Tab") menu.hidePopover();
    });
    function dismissMenu() {
        if (menu.matches(":popover-open")) menu.hidePopover();
    }
    scrollRegion.addEventListener("scroll", dismissMenu, {passive: true});
    window.addEventListener("resize", dismissMenu);

    root.addEventListener("click", event => {
        const button = event.target.closest("[data-address-action]");
        if (!button || saving) return;
        const fromMenu = menu.contains(button);
        const row = (fromMenu ? opener : button).closest("li");
        const entry = saved.find(item => item.id === row?.dataset.entryId);
        if (fromMenu) menu.hidePopover();
        switch (button.dataset.addressAction) {
            case "menu":
                opener = button;
                menu.querySelector('[data-address-action="use"]').hidden = isActive(entry);
                break;
            case "map": {
                const address = (entry || current).full_address;
                openExternalMapUrl(shouldOpenAppleMaps() ? homeAddressAppleMapsUrl(address) : homeAddressGoogleMapsUrl(address));
                break;
            }
            case "edit-current": edit("edit", saved.find(isActive) || current); break;
            case "locate": locate(); break;
            case "add": edit("add"); break;
            case "rename": edit("rename", entry); break;
            case "edit": edit("edit", entry); break;
            case "cancel": closeEditor(); break;
            case "use": use(entry); break;
            case "remove": remove(entry); break;
        }
    });
})();
