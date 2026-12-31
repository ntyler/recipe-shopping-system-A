// Shared by the recipe and Master Data dialogs. Keep the seven real day rows
// mounted so grouped editing, scans and saves all use the same controls.
window.restaurantEditor = (() => {
    const sessions = new WeakMap();
    const field = (form, name) => form.querySelector('[data-restaurant-edit-field="' + name + '"]');
    const days = form => Array.from(form.querySelectorAll("[data-restaurant-hours-day]"));
    const split = row => row.querySelector("[data-hours-split]");
    const clocks = row => Array.from(row.querySelectorAll('[type="time"]'));
    const status = row => row.querySelector("[data-hours-state]");
    const dayName = row => row.dataset.restaurantHoursDay;
    // Native time inputs cannot display 24:00. Round-trip the original end of day.
    const closingTime = input => input.value === "00:00" && input.dataset.midnight === "true" ? "24:00" : input.value;

    function select(form, key, focus = false) {
        const session = sessions.get(form);
        const body = form.querySelector(".recipe-edit-restaurant-modal-body");
        if (session.active) session.scroll[session.active] = body.scrollTop;
        session.active = key;
        const tab = form.querySelector('[data-r-tab="' + key + '"]');
        for (const item of form.querySelectorAll("[data-r-tab]")) {
            item.setAttribute("aria-selected", String(item === tab));
            item.tabIndex = item === tab ? 0 : -1;
        }
        for (const panel of form.querySelectorAll("[data-r-panel]")) panel.hidden = panel.dataset.rPanel !== key;
        body.scrollTop = session.scroll[key] || 0;
        if (focus) tab.focus({preventScroll: true});
        if (tab.offsetWidth) tab.scrollIntoView({block: "nearest", inline: "nearest"});
        if (key === "overview") {
            session.map?.invalidateSize();
            if (session.coords && !session.map) queueMap(form, session);
        }
    }

    function groupHours(form, grouped = true) {
        const session = sessions.get(form);
        const rows = days(form);
        const groups = new Map();
        let previous, first;
        for (const row of rows) {
            const signature = status(row).value === "open"
                ? [split(row).hidden, ...clocks(row).map(input => input.value)].join("|")
                : status(row).value;
            if (!grouped || signature !== previous) {
                first = row;
                groups.set(row, []);
            }
            previous = signature;
            row.hidden = first !== row;
            groups.get(first).push(row);
        }
        session.groups = groups;
        for (const [row, members] of groups) {
            const picker = row.querySelector("[data-r-days]");
            picker.hidden = !grouped;
            row.querySelector("strong").hidden = grouped;
            const label = members.length > 1 ? dayName(row) + " – " + dayName(members.at(-1)) : dayName(row);
            picker.replaceChildren(new Option(label, ""));
            for (const member of members) picker.add(new Option("Edit " + dayName(member) + " only", dayName(member)));
            for (const control of [status(row), ...clocks(row)]) {
                control.dataset.suffix ||= control.getAttribute("aria-label").slice(dayName(row).length);
                control.setAttribute("aria-label", label + control.dataset.suffix);
            }
        }
        form.querySelectorAll("[data-r-mode]").forEach(btn => {
            btn.setAttribute("aria-pressed", String((btn.dataset.rMode === "grouped") === grouped));
        });
        form.querySelector("[data-r-hours-help]").textContent = grouped
            ? "Switch to By day to adjust individual days."
            : "Switch to Grouped to combine consecutive days with matching hours.";
    }

    // Keep a group stable while typing, even when it temporarily matches its neighbour.
    function copyDay(row) {
        if (!row) return;
        const session = sessions.get(row.closest("[data-restaurant-edit-form]"));
        const source = clocks(row);
        for (const other of session.groups.get(row) || []) {
            if (other === row) continue;
            status(other).value = status(row).value;
            clocks(other).forEach((input, index) => {
                input.value = source[index].value;
                if (source[index].dataset.midnight) input.dataset.midnight = source[index].dataset.midnight;
            });
            split(other).hidden = split(row).hidden;
            other.querySelector("[data-hours-add-split]").textContent = row.querySelector("[data-hours-add-split]").textContent;
            syncRecipeRestaurantHoursRow(other);
        }
    }

    function hoursError(form) {
        const ranges = [];
        const rows = days(form);
        for (const [index, row] of rows.entries()) {
            const base = index * 1440;
            if (status(row).value === "closed") continue;
            if (status(row).value === "open_24_hours") {
                ranges.push({start: base, end: base + 1440, control: status(row)});
                continue;
            }
            const times = clocks(row);
            if (split(row).hidden && !times[0].value && !times[1].value) continue; // Unspecified
            for (let i = 0; i < (split(row).hidden ? 2 : 4); i += 2) {
                const start = times[i], end = times[i + 1];
                if (!start.value || !end.value) return [!start.value ? start : end, dayName(row) + " needs both opening and closing times."];
                const from = start.valueAsNumber / 60000, to = end.valueAsNumber / 60000;
                if (from === to) return [end, "Choose different times or select Open 24 hours for " + dayName(row) + "."];
                ranges.push({start: base + from, end: base + to + (to < from ? 1440 : 0), control: start});
            }
        }
        // Include overnight ranges crossing the Sunday/Monday boundary.
        ranges.sort((a, b) => a.start - b.start);
        for (const [index, range] of ranges.entries()) {
            const next = ranges[(index + 1) % ranges.length];
            if (range.end > next.start + (next === ranges[0] ? 7 * 1440 : 0)) {
                return [next.control, "Opening hours overlap on " + dayName(next.control.closest("[data-restaurant-hours-day]")) + "."];
            }
        }
    }

    function clearValidation(form) {
        const previous = form.querySelector("[data-r-panel] [aria-invalid=true]");
        if (previous) {
            previous.removeAttribute("aria-invalid");
            previous.removeAttribute("aria-describedby");
            form.querySelector("[data-restaurant-edit-error]").hidden = true;
        }
        form.querySelector("[data-r-tab].rs-error")?.classList.remove("rs-error");
    }

    function validate(form) {
        clearValidation(form);
        const name = field(form, "restaurant_name");
        const invalid = form.querySelector("[data-r-panel] :invalid");
        const badLink = Array.from(form.querySelectorAll('[data-r-panel] input[type=url]')).find(input => input.value && !webUrl(input));
        const error = !name.value.trim() ? [name, "Restaurant Name is required."]
            : invalid ? [invalid, invalid.validationMessage]
            : badLink ? [badLink, "Use a website address starting with https:// or http://."] : hoursError(form);
        if (!error) return true;
        const [input, message] = error;
        const key = input.closest("[data-r-panel]").dataset.rPanel;
        if (input.closest("[data-restaurant-hours-day]")?.hidden) groupHours(form, false);
        select(form, key);
        const details = input.closest("details");
        if (details) details.open = true;
        form.querySelector('[data-r-tab="' + key + '"]').classList.add("rs-error");
        const notice = form.querySelector("[data-restaurant-edit-error]");
        notice.id = "restaurant-field-error";
        notice.textContent = message;
        notice.hidden = false;
        input.setAttribute("aria-invalid", "true");
        input.setAttribute("aria-describedby", notice.id);
        input.focus();
        input.scrollIntoView({block: "nearest"});
        return false;
    }

    function webUrl(input) {
        try {
            const url = new URL(input.value);
            return ["https:", "http:"].includes(url.protocol) ? url.href : "";
        } catch { return ""; }
    }

    function updateLink(form, input) {
        let link = input.nextElementSibling;
        if (!input.parentElement.classList.contains("rs-url")) {
            const wrap = document.createElement("span");
            wrap.className = "rs-url";
            link = form.querySelector("[data-r-external]").content.firstElementChild.cloneNode(true);
            const name = input.getAttribute("aria-label") || input.closest("label")?.querySelector("span")?.textContent;
            link.setAttribute("aria-label", "Open " + name + " in a new tab");
            input.replaceWith(wrap);
            wrap.append(input, link);
        }
        const href = webUrl(input);
        link.hidden = !href;
        if (href && link.href !== href) link.href = href;
        if (!href) link.removeAttribute("href");
    }

    function clearMap(session) {
        clearTimeout(session.timer);
        session.map?.remove();
        session.map = null;
    }

    function queueMap(form, session) {
        clearTimeout(session.timer);
        const container = form.querySelector("[data-r-map]");
        session.timer = setTimeout(() => {
            if (session.active === "overview") showMap(session, container, session.coords);
        }, 300);
    }

    async function showMap(session, container, coords) {
        const current = () => !session.controller.signal.aborted && session.coords === coords;
        if (!current()) return;
        try {
            const L = await loadLeafletAssets();
            if (!current() || session.map || session.active !== "overview") return;
            const center = coords.split(",").map(Number);
            container.hidden = false;
            const map = L.map(container, {
                zoomControl: false, scrollWheelZoom: false, doubleClickZoom: false, dragging: false,
                touchZoom: false, boxZoom: false, keyboard: false
            }).setView(center, 15);
            session.map = map;
            const tiles = L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
                attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>'
            });
            tiles.once("tileerror", () => {
                if (!current()) return;
                container.hidden = true;
                clearMap(session);
            });
            tiles.addTo(map);
            L.marker(center, {keyboard: false, interactive: false, icon: L.divIcon({className: "rs-pin", iconSize: [24, 24]})}).addTo(map);
        } catch {
            if (current()) {
                container.hidden = true;
                clearMap(session);
            }
        }
    }

    function location(form, session) {
        const part = key => field(form, "restaurant_" + key).value.trim();
        const address = [part("street_address"), part("city"), [part("state"), part("postal_code")].filter(Boolean).join(" "), part("country")]
            .filter(Boolean).join(", ");
        const inputs = [field(form, "restaurant_latitude"), field(form, "restaurant_longitude")];
        const coords = inputs.every(input => input.value && input.validity.valid) ? inputs.map(input => input.value).join(",") : "";
        if (session.address === address && session.coords === coords) return;
        session.address = address;
        const maps = form.querySelector("[data-r-maps]");
        maps.hidden = !(coords || address);
        maps.href = "https://www.google.com/maps/search/?api=1&query=" + encodeURIComponent(coords || address);
        form.querySelector("[data-r-address]").textContent = address || coords || "Add the restaurant address below.";
        if (session.coords === coords) return;
        session.coords = coords;
        clearMap(session);
        const container = form.querySelector("[data-r-map]");
        container.hidden = true;
        if (coords && session.active === "overview") queueMap(form, session);
    }

    function sync(form) {
        const session = sessions.get(form);
        if (!session) return;
        const name = field(form, "restaurant_name").value.trim() || "New restaurant";
        const title = form.querySelector("[data-r-name]");
        if (title.textContent !== name) title.textContent = title.title = name;
        form.querySelectorAll('[data-r-panel] input[type=url]').forEach(input => updateLink(form, input));
        location(form, session);
    }

    function dispose(form) {
        const session = sessions.get(form);
        if (!session) return;
        session.controller.abort();
        clearMap(session);
        form.querySelector("[data-r-name]").textContent = "";
        sessions.delete(form);
    }

    // The server replaces legacy hours_text whenever it receives a schedule.
    // A change to the phone or address must not rewrite an unparsed schedule.
    function rememberLegacyHours(form, record) {
        if (Object.keys(record.restaurant_weekly_hours || record.weekly_hours || {}).length
            || !recipeRestaurantRecordValue(record, "restaurant_hours_text")) return;
        const values = recipeRestaurantEditValues(form);
        sessions.get(form).legacy = {text: values.restaurant_hours_text, raw: values.restaurant_raw_hours_data};
    }

    function keepUnchangedHours(form, values) {
        const legacy = sessions.get(form)?.legacy;
        if (!legacy || legacy.text !== values.restaurant_hours_text) return;
        delete values.restaurant_weekly_hours;
        delete values.restaurant_hours_notes;
        delete values.restaurant_hours_text;
        if (legacy.raw === values.restaurant_raw_hours_data) delete values.restaurant_raw_hours_data;
    }

    function reset(form) {
        dispose(form);
        const controller = new AbortController();
        const options = {signal: controller.signal};
        sessions.set(form, {controller, scroll: {}});
        restaurantAutofill.bind(form, controller.signal);
        const fetchButton = form.querySelector("[data-restaurant-fetch-button]");
        fetchButton.removeAttribute("aria-busy");
        fetchButton.removeAttribute("aria-label");
        form.querySelector("[data-restaurant-edit-error]").hidden = true;
        form.querySelector("[data-restaurant-logo-error]").hidden = true;
        form.querySelector("[data-restaurant-logo-file]").value = "";
        form.querySelector("[data-restaurant-advanced-location]").open = false;
        form.querySelector(".recipe-edit-restaurant-raw-hours").open = false;
        form.querySelector("[data-restaurant-advanced-media]").open = true;
        form.querySelector(".rs-tabs").scrollLeft = 0;
        const countries = form.querySelector("#rs-countries");
        if (!countries.children.length && Intl.DisplayNames) {
            const names = new Intl.DisplayNames(["en"], {type: "region"});
            for (const code of "US CA MX PE AR BR CL CO AU CN DE ES FR GB IN IT JP KR NZ PT".split(" ")) {
                countries.append(new Option(names.of(code), code));
            }
        }
        clearValidation(form);
        select(form, "overview");
        form.addEventListener("click", event => {
            const tab = event.target.closest("[data-r-tab]");
            if (tab) select(form, tab.dataset.rTab);
            const mode = event.target.closest("[data-r-mode]");
            if (mode) groupHours(form, mode.dataset.rMode === "grouped");
            if (!event.target.closest("[data-restaurant-logo-chooser], .rs-editor-logo, .rs-media")) {
                closeRecipeRestaurantLogoChooser(form.querySelector("[data-restaurant-logo-chooser]"));
            }
        }, options);
        form.addEventListener("keydown", event => {
            if (!event.target.matches("[data-r-tab]")) return;
            const tabs = Array.from(form.querySelectorAll("[data-r-tab]"));
            const index = tabs.indexOf(event.target);
            const target = {ArrowLeft: index - 1, ArrowRight: (index + 1) % tabs.length, Home: 0, End: -1}[event.key];
            if (target === undefined) return;
            event.preventDefault();
            select(form, tabs.at(target).dataset.rTab, true);
        }, options);
        form.addEventListener("change", event => {
            if (!event.target.matches("[data-r-days]")) return;
            const row = days(form).find(item => dayName(item) === event.target.value);
            if (!row) return;
            groupHours(form, false);
            status(row).focus();
        }, options);
        form.addEventListener("input", event => {
            if (!event.target.closest("[data-r-panel]")) return;
            clearValidation(form);
            if (event.target.matches("[type=time]")) updateRecipeRestaurantStructuredHours(event.target);
        }, options);
    }

    return {
        reset, sync, select, dispose, groupHours, copyDay, closingTime, validate, clearValidation,
        rememberLegacyHours, keepUnchangedHours, signal: form => sessions.get(form)?.controller.signal
    };
})();
