// Both restaurant editors share the draft controls and the existing save/duplicate flow.
window.restaurantAutofill = (() => {
    const sessions = new WeakMap();
    const field = (form, name) => form.querySelector('[data-restaurant-edit-field="' + name + '"]');
    const element = (tag, text) => {
        const node = document.createElement(tag);
        node.textContent = text;
        return node;
    };

    function parseLink(text) {
        let value = String(text || "").trim();
        if (/^[\w.-]+\.[a-z]{2,}(?:[/?#]|$)/i.test(value)) value = "https://" + value;
        if (/[\s\\]/.test(value)) return "";
        try {
            const url = new URL(value);
            return /^https?:$/.test(url.protocol) && url.hostname.includes(".") && !url.username && !url.password
                ? url.href : "";
        } catch { return ""; }
    }

    async function request(action, body, signal) {
        const file = body instanceof FormData;
        const response = await fetch("/api/recipe/restaurants/" + action, {
            method: "POST", signal, headers: file ? {} : {"Content-Type": "application/json"},
            body: file ? body : JSON.stringify(body),
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok || !data.ok) throw new Error(data.error || "Couldn’t read this source. Try a screenshot or a different link.");
        return data;
    }

    function display(key, value) {
        if (key === "ordering_provider_urls") return value.map(item => item.url || item).join("\n");
        return recipeRestaurantFetchDisplayValue(key, value);
    }

    function branchLabel(draft, index) {
        return ["restaurant_name", "street_address", "city", "state_or_region", "postal_code", "phone"]
            .map(key => draft[key]?.value).filter(Boolean).join(" · ") || "Location " + (index + 1);
    }

    // Protect the live form, including changes made while scanning and incomplete time pairs.
    function occupied(form, key, values) {
        const name = recipeRestaurantFetchFieldDefinitions[key].field;
        if (["weekly_hours", "raw_hours_text", "hours_notes"].includes(key)) {
            return Boolean(values.restaurant_hours_text || values.restaurant_raw_hours_data ||
                Array.from(form.querySelectorAll("[data-restaurant-hours-day] input")).some(input => input.value));
        }
        if (key === "image_url" && (form.dataset.storedLogo || values.restaurant_logo_action !== "keep")) return true;
        if (key === "current_status" && values[name] === "unknown") return false;
        if (["ordering_provider_urls", "social_urls"].includes(key)) return recipeRestaurantStructuredArray(values[name]).length > 0;
        return Boolean(values[name]);
    }

    function bind(form, signal) {
        const find = name => form.querySelector("[data-r-" + name + "]");
        const source = find("source"), result = find("result"), review = find("review");
        const choices = find("branches"), findings = find("findings"), duplicate = find("duplicate");
        const refresh = form.querySelector("[data-restaurant-fetch-button]");
        const website = field(form, "restaurant_website_url"), menu = field(form, "source_menu_url");
        const options = {signal};
        const identityFields = ["restaurant_name", "restaurant_phone", "restaurant_website_url", "source_menu_url",
            "restaurant_street_address", "restaurant_city", "restaurant_state"];
        let scan, version = 0, duplicateTimer;
        const touched = new Set();
        source.value = "";
        delete form.dataset.scanning;
        find("stop").hidden = true;
        find("scan").disabled = false;
        function status(message, error = false) {
            result.textContent = message;
            result.toggleAttribute("data-error", error);
        }
        function clear() {
            status("");
            review.open = false;
            choices.hidden = review.hidden = duplicate.hidden = true;
            choices.replaceChildren();
            findings.replaceChildren();
        }
        clear();
        function show() {
            restaurantEditor.select(form, "overview");
            form.querySelector(".recipe-edit-restaurant-modal-body").scrollTop = 0;
        }
        function busy(running) {
            if (running) form.dataset.scanning = "1";
            else delete form.dataset.scanning;
            find("stop").hidden = !running;
            find("scan").disabled = running;
            refresh.disabled = running;
            updateRecipeRestaurantEditState(form);
        }
        function stop() {
            scan?.abort();
            clearTimeout(duplicateTimer);
            version++;
            busy(false);
            clear();
        }
        signal.addEventListener("abort", () => {
            scan?.abort();
            clearTimeout(duplicateTimer);
            version++;
            sessions.delete(form);
        }, {once: true});

        function edited(event) {
            const target = event.target;
            const name = target.dataset.restaurantEditField;
            if (name === "restaurant_name" && target.value.trim() && !review.hidden && result.hasAttribute("data-error")) {
                status("Review the details before saving.");
            }
            if (name) touched.add(name);
            if (target.closest('[data-r-panel="hours"]') || name === "restaurant_raw_hours_data") {
                touched.add("restaurant_weekly_hours");
                touched.add("restaurant_hours_notes");
                touched.add("restaurant_raw_hours_data");
            }
            if (target.closest("[data-restaurant-ordering-links-editor]")) touched.add("restaurant_ordering_links");
            if (target.closest("[data-restaurant-social-links-editor]")) touched.add("restaurant_social_links");
            if (event.type === "input" && identityFields.includes(name) && !review.hidden) {
                duplicate.hidden = true;
                version++;
                clearTimeout(duplicateTimer);
                duplicateTimer = setTimeout(checkDuplicates, 400);
            }
        }
        form.addEventListener("input", edited, options);
        form.addEventListener("change", edited, options);

        async function checkDuplicates() {
            if (!recipeRestaurantEditCreateMode) return;
            const current = ++version;
            const values = recipeRestaurantEditValues(form);
            const identity = {};
            for (const key of identityFields) identity[key] = values[key];
            try {
                const {matches} = await request("check-duplicates", identity, signal);
                if (current !== version) return;
                duplicate.hidden = !matches.length;
                if (!matches.length) return;
                duplicate.textContent = "Possible duplicate · " + matches.join(", ") + ". Review before creating.";
            } catch { /* Saving performs the authoritative duplicate check. */ }
        }

        function fill(draft, note = "") {
            choices.hidden = true;
            const values = recipeRestaurantEditValues(form);
            const locked = new Set(recipeRestaurantEditSelection?.restaurant_information_locked_fields || []);
            const updates = {};
            let skipped = 0, count = 0;
            const summary = () => {
                review.querySelector("summary").textContent = skipped ? "Review scan · " + skipped + " skipped" : "Review details and confidence";
                const name = field(form, "restaurant_name");
                if (!name.value.trim()) {
                    const suggestion = draft.restaurant_name ? "Review the suggested name below." : "Try a screenshot or enter the restaurant name.";
                    status("Restaurant name missing. " + suggestion + note, true);
                    if (draft.restaurant_name) review.open = true;
                } else {
                    if (name.getAttribute("aria-invalid") === "true") restaurantEditor.clearValidation(form);
                    status("Filled " + count + (count === 1 ? " field." : " fields.") + " Nothing saved yet." + note);
                }
            };
            for (const [key, entry] of Object.entries(draft)) {
                const definition = recipeRestaurantFetchFieldDefinitions[key];
                if (!definition?.field) continue;
                const isLocked = locked.has(key) || (key === "ordering_provider_urls" && locked.has("ordering_providers"));
                const keep = touched.has(definition.field) || occupied(form, key, values);
                const uncertain = entry.confidence === "Low" || entry.value === "permanently_closed";
                const apply = !isLocked && !keep && !uncertain;
                if (apply) updates[key] = entry.value;
                else skipped++;
                const row = element("div", "");
                row.className = "rs-finding";
                const name = element("strong", definition.label);
                const confidence = element("small", entry.confidence + " confidence");
                confidence.toggleAttribute("data-low", uncertain);
                name.append(confidence);
                const info = element("small", "");
                const outcome = element("b", isLocked ? "Locked" : keep ? "Kept yours" : apply ? "Filled" : "Check first");
                info.append(outcome, element("small", entry.source));
                row.append(name, element("span", display(key, entry.value)), info);
                if (!apply && !isLocked) {
                    const use = element("button", keep ? "Use instead" : "Use value");
                    use.type = "button";
                    use.onclick = () => {
                        applyRecipeRestaurantScanValuesToForm(form, {[key]:entry.value});
                        outcome.textContent = "Applied";
                        use.remove();
                        skipped--;
                        count++;
                        summary();
                        checkDuplicates();
                    };
                    row.append(use);
                }
                findings.append(row);
            }
            count = applyRecipeRestaurantScanValuesToForm(form, updates).length;
            review.hidden = false;
            summary();
            checkDuplicates();
        }

        function choose(locations, action) {
            if (locations.length === 1) return action(locations[0]);
            status("Choose the restaurant location to use.");
            choices.replaceChildren();
            choices.hidden = false;
            locations.forEach((location, index) => {
                const button = element("button", branchLabel(location, index));
                button.type = "button";
                button.onclick = () => {
                    choices.hidden = true;
                    action(location);
                };
                choices.append(button);
            });
        }

        async function run(file, link, isMenu = false) {
            if (signal.aborted || form.dataset.saving) return;
            show();
            stop();
            if (!file && !link) {
                source.focus();
                status("Paste a website, menu link or screenshot to begin.");
                return;
            }
            if (file && file.size > 12 * 1024 * 1024) {
                status("Choose an image or PDF smaller than 12 MB.", true);
                return;
            }
            const controller = new AbortController();
            scan = controller;
            const active = () => !controller.signal.aborted;
            busy(true);
            const enrich = file && find("enrich").checked;
            let body;
            if (file) {
                body = new FormData();
                body.append("file", file, file.name || "screenshot.png");
                source.value = "";
            } else {
                source.value = link;
                body = {url: link, menu: isMenu};
            }
            status(file ? "Reading restaurant details…" : "Scanning website…");
            async function apply(draft) {
                if (!active()) return;
                const site = draft.website_url;
                if (!enrich || !site || site.confidence === "Low") return fill(draft);
                busy(true);
                status("Checking the restaurant website…");
                let more;
                try {
                    more = await request("autofill", {url:site.value}, controller.signal);
                } catch {
                    if (active()) fill(draft, " Website unavailable. Used the upload only.");
                    return;
                } finally {
                    if (active()) busy(false);
                }
                if (!active()) return;
                const matches = more.locations.filter(other => !["postal_code", "city", "street_address", "phone", "state_or_region"]
                    .some(key => draft[key] && other[key] && String(draft[key].value).toLowerCase() !== String(other[key].value).toLowerCase()));
                if (!matches.length) return fill(draft, " Website location differed. Used the upload only.");
                choose(matches, other => fill({...other, ...draft}));
            }
            try {
                const data = await request("autofill", body, controller.signal);
                if (!active()) return;
                busy(false);
                await choose(data.locations, apply);
            } catch (error) {
                if (!active()) return;
                busy(false);
                status(error.message, true);
            }
        }

        function start() {
            const input = source.value.trim() || website.value.trim() || menu.value.trim();
            const link = parseLink(input);
            if (input && !link) {
                show();
                status("Enter a public website or menu address.", true);
                source.focus();
            } else run(null, link, Boolean(input && input === menu.value.trim()));
            return false;
        }
        sessions.set(form, {start});
        find("scan").addEventListener("click", start, options);
        find("stop").addEventListener("click", stop, options);
        source.addEventListener("keydown", event => {
            if (event.key !== "Enter") return;
            event.preventDefault();
            start();
        }, options);
        for (const kind of ["camera", "upload"]) {
            const input = find(kind + "-file");
            find(kind).addEventListener("click", () => input.click(), options);
            input.addEventListener("change", () => {
                const file = input.files[0];
                input.value = "";
                if (file) run(file);
            }, options);
        }
        document.addEventListener("paste", event => {
            if (event.defaultPrevented || form.closest("[data-restaurant-edit-modal]")?.hidden ||
                (!form.contains(event.target) && event.target !== document.body)) return;
            const data = event.clipboardData;
            const image = Array.from(data?.files || []).find(f => f.type.startsWith("image/") || f.type === "application/pdf");
            const link = parseLink(data?.getData("text/plain"));
            const target = event.target;
            const urlTarget = target === website || target === menu;
            if (!image && (!link || (target.matches("input,textarea") && !urlTarget && target !== source
                && target !== field(form, "restaurant_name")))) return;
            event.preventDefault();
            event.stopPropagation();
            if (image) return run(image);
            if (urlTarget && !target.value && !target.readOnly) {
                target.value = link;
                target.dispatchEvent(new Event("input", {bubbles:true}));
            }
            run(null, link, target === menu);
        }, {...options, capture:true});
        find("paste").addEventListener("click", async () => {
            const current = version;
            try {
                const items = await navigator.clipboard.read();
                for (const item of items) {
                    const type = item.types.find(t => t.startsWith("image/"));
                    if (type) {
                        const image = await item.getType(type);
                        if (current === version) run(image);
                        return;
                    }
                }
                for (const item of items) {
                    if (!item.types.includes("text/plain")) continue;
                    const text = await (await item.getType("text/plain")).text();
                    if (current === version) run(null, parseLink(text));
                    return;
                }
            } catch { /* Keyboard paste still works when clipboard reads are unavailable. */ }
            if (current === version) {
                source.focus();
                status("Paste a screenshot or URL here with Ctrl+V, ⌘V or your device’s Paste command.");
            }
        }, options);
    }
    return {bind, start: form => sessions.get(form)?.start()};
})();
