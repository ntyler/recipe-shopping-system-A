// An explicit save keeps custom drafts separate from the preset checkboxes' auto-save.
export function bindCustomSpending(panel, request, save) {
    const section = panel.querySelector("[data-custom-push]");
    if (!section) return null;
    const get = key => section.querySelector("[data-" + key + "]");
    const editor = get("custom-editor");
    const edit = get("custom-edit"), toggle = get("custom-toggle"), submit = get("custom-save");
    const message = get("custom-message"), error = get("error");
    const details = Array.from(section.querySelectorAll("[data-detail]"));
    const deviceZone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
    const defaults = {
        interval:1, unit:"weeks", weekday:0, monthday:1, hour:9, timezone:deviceZone,
        period:{kind:"rolling", days:7}, compare:{kind:"previous"},
        include:["total", "change", "stores", "categories", "budget", "pace"]
    };
    const limits = {days:365, weeks:52, months:12};
    const ranges = Object.fromEntries(["period", "compare"].map(name => {
        const group = section.querySelector('[data-range="' + name + '"]');
        const field = key => group.querySelector("[data-" + key + "]");
        return [name, {group, kind:field("kind"), days:field("days"), start:field("start"), end:field("end")}];
    }));
    let saved = JSON.parse(section.dataset.schedule), enabled = section.dataset.enabled === "1";
    let zone, timer, pending, draftKey, previewed;
    const textFor = (hour) => new Date(2026, 0, 1, hour).toLocaleTimeString([], {hour:"numeric", minute:"2-digit"});
    for (let i = 0; i < 24; i++) get("hour").add(new Option(textFor(i), String(i)));

    function describe() {
        const active = enabled && panel.dataset.notificationsEnabled === "1";
        get("state").textContent = active ? "On" : enabled ? "Muted" : saved ? "Paused" : "Off";
        section.dataset.active = active ? "1" : "0";
        toggle.hidden = !saved || !editor.hidden;
        toggle.textContent = enabled ? "Pause" : "Resume";
        edit.textContent = !editor.hidden ? "Close" : saved ? "Edit" : "Customize";
        edit.setAttribute("aria-expanded", String(!editor.hidden));
        submit.textContent = enabled || panel.dataset.notificationsEnabled !== "1" ? "Save changes" : "Save & enable";
        if (!saved) return;
        const {interval, unit, weekday, monthday, hour, timezone} = saved;
        const frequency = interval === 1 ? unit.slice(0, -1) : interval + " " + unit;
        const when = unit === "weeks" ? " on " + get("weekday").options[weekday].text :
            unit === "months" ? " on day " + monthday : "";
        get("custom-description").textContent = "Every " + frequency + when + " at " + textFor(hour) +
            " · " + timezone.replaceAll("_", " ") + " · " + saved.include.length +
            (saved.include.length === 1 ? " detail" : " details");
    }

    function readRange(range) {
        const kind = range.kind.value;
        if (kind === "rolling") return {kind, days:Number(range.days.value)};
        if (kind === "dates") return {kind, start:range.start.value, end:range.end.value};
        return {kind};
    }

    function selection() {
        const include = details.filter(box => box.checked).map(box => box.value);
        return {
            interval:Number(get("interval").value), unit:get("unit").value,
            weekday:Number(get("weekday").value), monthday:get("unit").value === "months" ? Number(get("monthday").value) : 1,
            hour:Number(get("hour").value), timezone:zone, include,
            period:include.some(key => key !== "budget" && key !== "pace") ? readRange(ranges.period) : {kind:"today"},
            compare:include.includes("change") ? readRange(ranges.compare) : {kind:"previous"}
        };
    }

    function draw(draft) {
        const has = name => draft.include.includes(name);
        const report = ["total","change","stores","categories","history"].some(has);
        editor.dataset.frequency = draft.unit;
        get("weekday-field").hidden = draft.unit !== "weeks";
        get("monthday-field").hidden = draft.unit !== "months";
        get("interval").max = limits[draft.unit];
        get("short-month").hidden = draft.unit !== "months" || draft.monthday <= 28;
        get("zone").textContent = zone.replaceAll("_", " ");
        get("local").hidden = zone === deviceZone;
        ranges.period.group.hidden = !report;
        ranges.compare.group.hidden = !has("change");
        for (const range of Object.values(ranges)) {
            range.days.parentElement.hidden = range.kind.value !== "rolling";
            range.group.querySelector(".custom-dates").hidden = range.kind.value !== "dates";
        }
        const kinds = [draft.period.kind, draft.compare.kind];
        const notes = [];
        if (kinds.includes("rolling")) notes.push("Full days end yesterday.");
        if (kinds.includes("dates")) notes.push("Fixed dates stay the same on every delivery.");
        if (kinds.includes("week_to_date") || kinds.includes("last_week")) notes.push("Weeks start on Monday.");
        get("range-note").textContent = notes.join(" ");
        get("range-note").parentElement.hidden = !report;
        const budgetNotes = [];
        if (has("budget") || has("pace")) budgetNotes.push("Balance and outlook use the current month.");
        if (has("history")) budgetNotes.push("Only full months with an overall budget and enough data count.");
        get("budget-note").textContent = budgetNotes.join(" ");
    }

    function showError(text) {
        error.textContent = text;
        error.hidden = !text;
    }

    function cancelPreview() {
        clearTimeout(timer);
        pending?.abort();
        previewed = null;
    }

    function validationMessage(draft) {
        if (!draft.include.length) return "Choose at least one detail.";
        if (!Number.isInteger(draft.interval) || draft.interval < 1 || draft.interval > limits[draft.unit]) {
            return "Enter an interval from 1 to " + limits[draft.unit] + " " + draft.unit + ".";
        }
        if (!Number.isInteger(draft.monthday) || draft.monthday < 1 || draft.monthday > 31) {
            return "Choose a day of the month from 1 to 31.";
        }
        for (const range of [draft.period, draft.compare]) {
            if (range.kind === "rolling" && (!Number.isInteger(range.days) || range.days < 1 || range.days > 365)) {
                return "Choose between 1 and 365 full days.";
            }
            if (range.kind === "dates") {
                if (!range.start || !range.end) return "Choose valid start and end dates.";
                if (range.start > range.end) return "Choose a start date on or before the end date.";
            }
        }
        return "";
    }

    function updatePreview(immediate = false) {
        cancelPreview();
        const draft = selection();
        draw(draft);
        showError("");
        submit.disabled = true;
        get("next").textContent = "";
        const invalid = validationMessage(draft);
        message.textContent = invalid || "Updating preview…";
        if (invalid) return;
        const controller = pending = new AbortController();
        timer = setTimeout(async () => {
            try {
                const result = await request("/custom-preview", {
                    method:"POST", body:JSON.stringify(draft), cache:"no-store", signal:controller.signal
                });
                if (controller.signal.aborted) return;
                message.replaceChildren();
                for (const [index, line] of result.message.split("\n").entries()) {
                    if (index) message.append("\n");
                    if (line === "Top stores" || line === "Top categories") {
                        const heading = document.createElement("b");
                        heading.textContent = line;
                        message.append(heading);
                    } else message.append(line);
                }
                const next = new Date(result.next_on + "T00:00:00Z").toLocaleDateString(undefined,
                    {weekday:"short", month:"short", day:"numeric", year:"numeric", timeZone:"UTC"});
                get("next").textContent = "Next delivery · " + next + " at " + textFor(draft.hour);
                previewed = JSON.stringify(draft);
                submit.disabled = false;
            } catch (err) {
                if (!controller.signal.aborted) message.textContent = err.message || "Could not preview this summary.";
            }
        }, immediate ? 0 : 300);
    }

    function close() {
        cancelPreview();
        editor.hidden = true;
        message.replaceChildren();
        describe();
        edit.focus({preventScroll:true});
    }

    function savedKey() {
        const values = saved || defaults;
        return JSON.stringify([enabled, ...Object.keys(defaults).map(k => values[k])]);
    }

    edit.addEventListener("click", () => {
        if (!editor.hidden) return close();
        const config = saved || defaults;
        draftKey = savedKey();
        zone = config.timezone;
        for (const key of ["interval", "unit", "weekday", "monthday", "hour"]) get(key).value = config[key];
        for (const [key, range] of Object.entries(ranges)) {
            range.kind.value = config[key].kind;
            range.days.value = config[key].days || 7;
            range.start.value = config[key].start || "";
            range.end.value = config[key].end || "";
        }
        for (const box of details) box.checked = config.include.includes(box.value);
        editor.hidden = false;
        describe();
        updatePreview(true);
    });
    editor.addEventListener("input", () => updatePreview());
    get("local").addEventListener("click", () => { zone = deviceZone; updatePreview(true); });
    get("custom-cancel").addEventListener("click", close);
    submit.addEventListener("click", async () => {
        if (panel.getAttribute("aria-busy") === "true") return;
        if (draftKey !== savedKey()) return showError("This summary changed on another device. Reopen it before saving.");
        const draft = selection();
        if (JSON.stringify(draft) !== previewed) return updatePreview(true);
        const result = await save(panel, null, {custom:{enabled:true, schedule:draft}});
        if (result) close();
        else showError("Could not save the summary. Check your connection and try again.");
    });
    toggle.addEventListener("click", () => {
        if (panel.getAttribute("aria-busy") !== "true") save(panel, null, {custom:{enabled:!enabled}});
    });
    describe();
    return {
        apply(user) {
            saved = user.custom_spending_schedule;
            enabled = Boolean(user.notification_preferences?.custom_spending);
            describe();
        }
    };
}
