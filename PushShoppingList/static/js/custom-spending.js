import { bindPushHistory, renderPushMessage } from "./custom-push-history.js";

// An explicit save keeps custom drafts separate from the preset checkboxes' auto-save.
export function bindCustomSpending(panel, request, save) {
    const section = panel.querySelector("[data-custom-push]");
    if (!section) return null;
    const get = key => section.querySelector("[data-" + key + "]");
    const editor = get("custom-editor");
    const submit = get("custom-save");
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
    let summaries = JSON.parse(section.dataset.summaries);
    let zone, timer, pending, previewed;
    const textFor = (hour) => new Date(2026, 0, 1, hour).toLocaleTimeString([], {hour:"numeric", minute:"2-digit"});
    for (let i = 0; i < 24; i++) get("hour").add(new Option(textFor(i), String(i)));

    const list = get("custom-list"), add = get("custom-add"), name = get("custom-name");
    const alertsOn = () => panel.dataset.notificationsEnabled === "1";
    const current = item => summaries.find(row => row.id === item.id);
    const target = item => ({id:item.id, revision:item.revision});
    let editing, lastView, feedbackTimer, draftKey;

    const draftTest = get("draft-test"), draftStatus = get("draft-status");
    const canTest = () => alertsOn() && Boolean(panel.dataset.notificationTopic);
    const history = bindPushHistory(get, request, canTest);
    const stale = () => editing && current(editing)?.revision !== editing.revision;
    let draftVersion = 0, draftCanTest;

    function testResult(output, text, result = "") {
        output.dataset.result = result;
        output.textContent = text;
    }

    function draftHint() {
        draftVersion++;
        draftCanTest = canTest();
        const hint = !draftCanTest ? "Enable push and set up your phone above." :
            !name.value.trim() ? "Enter a name to test this draft." : "Sends to connected devices without saving.";
        testResult(draftStatus, hint);
    }

    async function sendTest(button, output, payload) {
        if (button.disabled || !canTest() || panel.getAttribute("aria-busy") === "true") return;
        const version = draftVersion;
        const relevant = () => output.isConnected && (button !== draftTest || draftVersion === version);
        button.disabled = true;
        button.setAttribute("aria-busy", "true");
        if (button === draftTest) {
            submit.disabled = true;
            if (!editing) {
                draftKey ??= Array.from(crypto.getRandomValues(new Uint8Array(16)),
                    n => n.toString(16).padStart(2, "0")).join("");
                payload.draft_key = draftKey;
            }
        }
        testResult(output, "Sending…");
        try {
            const result = await request("/custom-test", {
                method:"POST", body:JSON.stringify(payload), cache:"no-store"
            });
            const last = panel.querySelector("[data-push-last-test-label]");
            if (last && result.last_test_notification_label) last.textContent = result.last_test_notification_label;
            if (relevant()) testResult(output, "Test sent. Check your phone.", "sent");
        } catch (err) {
            if (relevant()) testResult(output, err.message || "Could not send the test. Try again.", "error");
        } finally {
            button.removeAttribute("aria-busy");
            if (button === draftTest) validateName();
            else button.disabled = !canTest();
        }
    }

    function periodLabel(value) {
        if (value.kind === "dates") return value.start + " – " + value.end;
        if (value.kind === "rolling") return "Last " + value.days + (value.days === 1 ? " full day" : " full days");
        return Array.from(ranges.compare.kind.options).find(option => option.value === value.kind).text;
    }

    const retryCount = get("retry-count"), retryMinutes = get("retry-minutes");
    const retryDefaults = {count:3, minutes:5};

    function drawRetry() {
        const count = Number(retryCount.value);
        retryMinutes.disabled = !count;
        get("retry-help").textContent = count
            ? "Up to " + (count + 1) + " attempts per scheduled notification, including the first send. Tests stay manual."
            : "Failed notifications can still be resent from history.";
    }

    function retryLabel({count, minutes}) {
        if (!count) return "Automatic retries off";
        const wait = minutes < 60 ? minutes + " min" : minutes / 60 + " hr";
        return count === 1 ? "1 retry after " + wait : count + " retries · " + wait + " apart";
    }

    function reportLabel(schedule) {
        const fields = schedule.include;
        if (fields.every(key => key === "budget" || key === "pace")) {
            return fields.length === 2 ? "Monthly balance and outlook" :
                fields.includes("pace") ? "Month-end outlook" : "Monthly balance";
        }
        const compare = fields.includes("change") ? " vs. " + periodLabel(schedule.compare).toLowerCase() : "";
        const count = fields.length === 1 ? details.find(box => box.value === fields[0]).parentElement.textContent.trim()
            : fields.length + " details";
        return periodLabel(schedule.period) + compare + " · " + count;
    }

    function timing({interval, unit, weekday, monthday, hour, timezone}, showZone) {
        const frequency = interval === 1 ? unit.slice(0, -1) : interval + " " + unit;
        const when = unit === "weeks" ? " on " + get("weekday").options[weekday].text :
            unit === "months" ? " on day " + monthday : "";
        return "Every " + frequency + when + " at " + textFor(hour) + (showZone ? " · " + timezone.replaceAll("_", " ") : "");
    }

    function listError(text) {
        get("list-error").textContent = text;
        get("list-error").hidden = !text;
    }

    function openHistory(item, attemptId) {
        get("heading").textContent = "Notification history";
        add.hidden = get("manager").hidden = true;
        get("custom-back").hidden = false;
        history.open(item, attemptId);
        section.scrollIntoView({block:"start"});
    }

    function rowFor(item, showZone) {
        const row = get("item-template").content.firstElementChild.cloneNode(true);
        const field = key => row.querySelector("[data-" + key + "]");
        const tools = row.querySelector(".custom-tools");
        const active = item.enabled && alertsOn();
        row.dataset.id = item.id;
        row.dataset.active = active ? "1" : "0";
        field("item-name").textContent = item.name;
        field("state").textContent = active ? "On" : item.enabled ? "Muted" : "Paused";
        field("schedule-label").textContent = timing(item.schedule, showZone);
        field("period-label").textContent = reportLabel(item.schedule);
        field("retry-label").textContent = retryLabel(item.retry || retryDefaults);
        tools.setAttribute("aria-label", item.name);
        field("custom-toggle").textContent = item.enabled ? "Pause" : "Resume";
        const test = field("custom-test");
        test.disabled = !canTest();
        test.title = "Send once to connected devices without changing this schedule.";
        test.setAttribute("aria-label", "Send test for " + item.name);
        test.onclick = () => sendTest(test, field("test-status"), target(item));
        const showHistory = field("custom-history");
        showHistory.setAttribute("aria-label", "Notification history for " + item.name);
        showHistory.onclick = () => openHistory(item);
        field("custom-edit").onclick = () => openEditor(item);
        field("custom-copy").onclick = () => openEditor(item, true);

        const change = async action => {
            if (panel.getAttribute("aria-busy") === "true") return;
            listError("");
            const result = await save(panel, null, {custom:{action, ...target(item)}, onError:listError});
            if (!result) return;
            confirmChange({pause:"Paused", resume:"Resumed", delete:"Deleted"}[action]);
            const updated = Array.from(list.children).find(child => child.dataset.id === item.id);
            (updated?.querySelector("[data-custom-toggle]") || add).focus({preventScroll:true});
        };
        field("custom-toggle").onclick = () => change(item.enabled ? "pause" : "resume");
        function confirmDelete(show) {
            field("confirm").hidden = !show;
            tools.hidden = row.querySelector(".custom-delivery").hidden = show;
            field(show ? "keep" : "custom-delete").focus({preventScroll:true});
        }
        field("custom-delete").onclick = () => confirmDelete(true);
        field("keep").onclick = () => confirmDelete(false);
        field("remove").onclick = () => change("delete");
        return row;
    }

    function renderList() {
        const view = JSON.stringify([alertsOn(), canTest(), summaries]);
        if (lastView === view) return;
        lastView = view;
        const on = summaries.filter(item => item.enabled).length;
        const paused = summaries.length - on;
        const zones = new Set(summaries.map(item => item.schedule.timezone));
        const sharedZone = zones.size === 1 ? summaries[0].schedule.timezone.replaceAll("_", " ") : "";
        get("custom-description").textContent = !summaries.length
            ? "Choose when to get a recap, which dates to compare and what to include."
            : canTest() ? on + " active · " + paused + " paused" + (sharedZone ? " · " + sharedZone : "")
                : "Enable push and connect your phone above to test or receive summaries.";
        list.replaceChildren(...summaries.map(item => rowFor(item, !sharedZone || !alertsOn())));
    }

    function confirmChange(message) {
        const feedback = get("custom-feedback");
        if (!feedback) return;
        clearTimeout(feedbackTimer);
        feedback.textContent = message;
        feedbackTimer = setTimeout(() => { feedback.textContent = ""; }, 4000);
    }

    function validateName() {
        const label = name.value.trim();
        const duplicate = summaries.some(row => row.id !== editing?.id && row.name.toLowerCase() === label.toLowerCase());
        const problem = duplicate ? "Choose a different name. This one is already in use." : "";
        get("name-problem").textContent = problem;
        get("name-problem").hidden = !problem;
        get("preview-name").textContent = label || "Notification preview";
        name.setAttribute("aria-invalid", String(duplicate));
        submit.disabled = !label || duplicate || !previewed || draftTest.hasAttribute("aria-busy");
        draftTest.disabled = submit.disabled || !canTest() || stale();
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
        submit.disabled = draftTest.disabled = true;
        draftHint();
        get("next").textContent = "";
        const invalid = validationMessage(draft);
        message.textContent = invalid || "Updating preview…";
        if (invalid) return;
        const controller = pending = new AbortController();
        timer = setTimeout(async () => {
            try {
                const result = await request("/custom-preview", {
                    method:"POST", body:JSON.stringify(draft), cache:"no-store", signal:controller.signal
                }, {summary_id: editing?.id || "new"});
                if (controller.signal.aborted) return;
                renderPushMessage(message, result.message);
                const next = new Date(result.next_on + "T00:00:00Z").toLocaleDateString(undefined,
                    {weekday:"short", month:"short", day:"numeric", year:"numeric", timeZone:"UTC"});
                const label = !editing || !alertsOn() ? "First delivery if enabled" :
                    editing.enabled ? "Next delivery" : "Next if resumed";
                get("next").textContent = label + " · " + next + " at " + textFor(draft.hour);
                previewed = JSON.stringify(draft);
                validateName();
            } catch (err) {
                if (!controller.signal.aborted) message.textContent = err.message || "Could not preview this summary.";
            }
        }, immediate ? 0 : 300);
    }

    function close() {
        cancelPreview();
        draftVersion++;
        editor.hidden = true;
        message.replaceChildren();
        add.hidden = get("manager").hidden = false;
        get("custom-back").hidden = true;
        get("heading").textContent = "Custom spending summaries";
        renderList();
        const source = history.id || editing?.id;
        const button = history.id ? "[data-custom-history]" : "[data-custom-edit]";
        const row = Array.from(list.children).find(child => child.dataset.id === source);
        history.close();
        (row?.querySelector(button) || add).focus({preventScroll:true});
        section.scrollIntoView({block:"nearest"});
        editing = null;
    }

    function openEditor(item, copy = false) {
        draftKey = null;
        editing = copy ? null : item;
        const config = item?.schedule || defaults;
        listError("");
        get("heading").textContent = editing ? "Edit spending summary" : copy ? "Duplicate summary" : "New spending summary";
        name.value = copy ? item.name.slice(0, 53) + " (copy)" : item?.name || "";
        submit.textContent = editing ? "Save changes" : alertsOn() ? "Save & enable" : "Save summary";
        add.hidden = get("manager").hidden = true;
        get("custom-back").hidden = false;
        const retry = item?.retry || retryDefaults;
        retryCount.value = retry.count;
        retryMinutes.value = retry.minutes;
        drawRetry();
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
        updatePreview(true);
        validateName();
        section.scrollIntoView({block:"start"});
        name.focus({preventScroll:true});
        if (copy) name.select();
    }

    add.onclick = () => openEditor(null);
    editor.addEventListener("input", event => {
        if (event.target === retryCount || event.target === retryMinutes) return drawRetry();
        if (event.target === name) {
            draftHint();
            validateName();
        } else updatePreview();
    });
    get("local").addEventListener("click", () => { zone = deviceZone; updatePreview(true); });
    get("custom-back").onclick = get("custom-cancel").onclick = close;
    draftTest.onclick = () => {
        if (stale()) return showError("This summary changed on another device. Reopen it before testing.");
        const schedule = selection();
        if (JSON.stringify(schedule) !== previewed) return updatePreview(true);
        sendTest(draftTest, draftStatus, {
            ...(editing ? target(editing) : {}), name:name.value.trim(), schedule
        });
    };
    submit.addEventListener("click", async () => {
        if (panel.getAttribute("aria-busy") === "true") return;
        if (stale()) {
            return showError("This summary changed on another device. Reopen it before saving.");
        }
        const draft = selection();
        if (JSON.stringify(draft) !== previewed) return updatePreview(true);
        const action = editing ? {action:"update", ...target(editing)} : {action:"create"};
        const retry = {count:Number(retryCount.value), minutes:Number(retryMinutes.value)};
        const custom = {...action, name:name.value.trim(), schedule:draft, retry};
        if (!editing && draftKey) custom.draft_key = draftKey;
        const result = await save(panel, null, {custom, onError:showError});
        if (result) {
            confirmChange(editing ? "Saved" : "Created");
            close();
        }
    });
    renderList();
    document.addEventListener("summary:open-history", event => {
        const item = summaries.find(row => row.id === event.detail.summaryId);
        if (!item || !editor.hidden || typeof window.openSettingsSection !== "function") return;
        event.preventDefault();
        window.openSettingsSection("notifications");
        openHistory(item, event.detail.attemptId);
    });

    const url = new URL(location.href);
    const targetId = url.searchParams.get("summary_history");
    const attemptId = Number(url.searchParams.get("summary_attempt"));
    if (targetId && Number.isSafeInteger(attemptId) && attemptId > 0) {
        const fromInbox = () => {
            panel.removeEventListener("notifications:show", fromInbox);
            const item = summaries.find(row => row.id === targetId);
            if (item) openHistory(item, attemptId);
            else listError("This spending summary is no longer available.");
        };
        if (panel.closest("[hidden]")) panel.addEventListener("notifications:show", fromInbox);
        else fromInbox();
    }
    return {
        apply(user) {
            summaries = user.custom_spending_summaries || [];
            if (history.id) {
                const item = current(history);
                if (!item) return close();
                history.update(item);
            }
            if (editor.hidden) renderList();
            else {
                if (draftCanTest !== canTest()) draftHint();
                validateName();
                if (stale() && panel.getAttribute("aria-busy") !== "true") {
                    showError("This summary changed on another device. Reopen it before saving.");
                }
            }
        }
    };
}
