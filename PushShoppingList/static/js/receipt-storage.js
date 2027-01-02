(() => {
    "use strict";
    const panel = document.getElementById("settingsReceiptStoragePanel");
    if (!panel) return;
    const find = s => panel.querySelector(s);
    const container = find("[data-storage]");
    const form = find("[data-preferences]");
    const dialog = find("dialog");
    const list = find("[data-originals]");
    const bulk = find("[data-bulk]");
    const notice = find("[data-notice]");
    const labels = {local:"Local server", cloud:"Private cloud", history:"Purchase history only"};
    let state, busy = false;
    const make = (tag, text) => {
        const element = document.createElement(tag);
        element.textContent = text;
        return element;
    };
    function button(title, handler, danger = false) {
        const el = make("button", title);
        el.type = "button";
        el.onclick = handler;
        if (danger) el.className = "rs-danger";
        return el;
    }
    const bytes = n => n < 1024 ? n + " B" :
        n < 1048576 ? (n/1024).toFixed(1) + " KB" : (n/1048576).toFixed(1) + " MB";
    const count = n => n + (n === 1 ? " receipt" : " receipts");
    function ask(title, text, action, danger) {
        find("#rs-title").textContent = title;
        find("[data-question]").textContent = text;
        find("[data-confirm]").textContent = action;
        find("[data-confirm]").classList.toggle("rs-danger", !!danger);
        dialog.returnValue = "";
        dialog.showModal();
        return new Promise(resolve => {
            dialog.onclose = () => resolve(dialog.returnValue === "yes");
        });
    }
    function message(text, error = false) {
        notice.textContent = text;
        notice.classList.toggle("rs-error", error);
    }
    async function request(data) {
        const response = await fetch(panel.dataset.url, {
            method: data ? "POST" : "GET", cache: "no-store",
            headers: data ? {"X-CSRF-Token":state.csrf,"Content-Type":"application/json"} : {},
            body: data ? JSON.stringify({...data,revision:state.revision}) : undefined
        });
        if (response.redirected || !response.headers.get("content-type")?.includes("application/json"))
            throw Error("Refresh this page and sign in to manage your receipts.");
        const result = await response.json();
        if (!response.ok) throw Error(result.error || "Could not update receipt storage.");
        state = result;
    }
    async function run(actions, success) {
        if (busy) return;
        busy = true;
        container.inert = true;
        find("[data-refresh]").disabled = true;
        let completed = 0;
        try {
            for (const action of actions) {
                message(!action ? "Checking storage…" : actions.length > 1 ?
                    "Processing receipt " + (completed+1) + " of " + actions.length + "…" : "Updating storage…");
                await request(action);
                completed++;
            }
            render();
            message(success || "");
        } catch (error) {
            if (actions[0]) {
                try { await request(); render(); } catch { container.hidden = true; }
            } else container.hidden = true;
            message((completed ? completed + " completed. " : "") + error.message, true);
        } finally {
            busy = false;
            container.inert = false;
            find("[data-refresh]").disabled = false;
            if (notice.textContent) notice.scrollIntoView({block:"nearest"});
        }
    }
    async function change(rows, target, description) {
        const n = count(rows.length);
        const title = target ? "Move originals to " + labels[target].toLowerCase() + "?" :
            "Delete " + (description || "originals for " + n) + "?";
        const detail = target ? "Each copy is verified before its source is removed. Your default for new uploads stays the same." :
            "These receipts will lose their originals. Purchase history, Pantry items and duplicate checks will stay.";
        const shared = rows.some(row => row.shared) ? " Files used by other receipts stay available to those receipts." : "";
        const chosen = rows.length === 1 ? rows[0].store + " · " + (rows[0].date || rows[0].created.slice(0,10)) :
            n + " selected";
        const action = target ? "move" : "delete";
        if (await ask(title, chosen + ". " + detail + shared, target ? "Move originals" : "Delete originals", !target)) {
            await run(rows.map(row => ({action,confirm:action,id:row.id,target})),
                (target ? "Moved originals for " : "Deleted originals for ") + n + ".");
        }
    }
    function dirty() {
        find("[data-save]").disabled = form.elements.mode.value === state.settings.mode &&
            Number(form.elements.pending_hours.value) === state.settings.pending_hours &&
            Number(form.elements.days.value) === state.settings.days;
    }
    function render() {
        const {settings,records,cloud_ready:cloudReady} = state;
        const originals = records.filter(r => r.location);
        const pending = records.filter(r => r.cleanup);
        const canceled = originals.filter(r => ["cancelled","failed"].includes(r.status));
        container.hidden = false;
        const localCount = originals.filter(r => r.location === "local").length;
        find("[data-count]").textContent = localCount + (state.cloud_originals ?? originals.length - localCount);
        find("[data-retry]").hidden = !pending.length;
        find("[data-pending]").hidden = !pending.length;
        find("[data-pending]").textContent = pending.some(r => r.pdf_pending)
            ? "Receipt PDF creation is pending. Your source files are safe. The app will retry automatically."
            : "Cleanup pending for " + count(pending.length) + ". Check storage access and retry.";
        form.elements.mode.value = settings.mode;
        form.elements.days.value = settings.days;
        form.elements.pending_hours.value = settings.pending_hours;
        find('[value="cloud"]').disabled = !cloudReady;
        find("[data-cloud-note]").textContent = cloudReady ?
            "Receipt files are encrypted before upload to Cloudflare R2. Approved photos and screenshots become one PDF per receipt. Uncertain overlaps stay on separate pages." :
            "Unavailable until the server administrator connects a private R2 bucket.";
        dirty();
        bulk.replaceChildren();
        list.replaceChildren();
        for (const where of ["local","cloud"]) {
            const rows = originals.filter(r => r.location === where);
            const total = where === "cloud" && state.cloud_bytes != null ? state.cloud_bytes : rows.reduce((s,r) => s + r.bytes, 0);
            find("[data-" + where + "]").textContent = bytes(total);
            const target = where === "local" ? "cloud" : "local";
            if (cloudReady && rows.length) bulk.append(button("Move all to " + labels[target].toLowerCase(),
                () => change(rows, target)));
        }
        if (canceled.length) bulk.append(button("Clear canceled & failed (" + canceled.length + ")",
            () => change(canceled, null, "canceled and failed originals"), true));
        if (originals.length) bulk.append(button("Delete all originals",
            () => change(originals, null, "all saved originals"), true));
        else list.append(make("li", "No originals saved."));
        for (const row of originals) {
            const item = document.createElement("li");
            const label = document.createElement("div");
            const actions = document.createElement("div");
            actions.className = "rs-actions";
            const date = row.date || row.created.slice(0,10);
            const status = row.pdf_pending ? "PDF pending" : row.pdf_pages
                ? (row.pdf_pages === 1 ? "Receipt PDF" : row.pdf_pages + "-page PDF")
                : ({cancelled:"Canceled",failed:"Failed",pending:"Pending review"})[row.status];
            label.append(make("strong", [row.store,date].filter(Boolean).join(" · ")),
                make("span", [labels[row.location],row.photos ? row.photos+" photos" : "",bytes(row.bytes),
                    row.shared ? "File used by multiple entries" : "", status,
                    row.date && row.created ? "Uploaded "+row.created.slice(0,10) : ""].filter(Boolean).join(" · ")));
            if (row.review_expires_at) {
                const timer = make("receipt-review-countdown", "");
                timer.setAttribute("datetime", row.review_expires_at);
                timer.addEventListener("expired", () => actions.replaceChildren());
                label.append(timer);
            }
            const url = "/pantry/receipts/"+encodeURIComponent(row.id)+"/file";
            const view = make("a","View"), download = make("a",row.photos ? "Download ZIP" : row.pdf_pages ? "Download PDF" : "Download");
            view.href = url;
            view.target = "_blank";
            view.rel = "noopener noreferrer";
            download.href = url+"?download=1";
            download.download = "";
            actions.append(view,download);
            const target = row.location === "cloud" ? "local" : "cloud";
            if (cloudReady) actions.append(button("Move to "+labels[target].toLowerCase(),()=>change([row],target)));
            actions.append(button("Delete",()=>change([row],null), true));
            item.append(label,actions);
            list.append(item);
        }
    }
    form.onchange = dirty;
    form.onsubmit = async event => {
        event.preventDefault();
        const mode = form.elements.mode.value, days = Number(form.elements.days.value);
        const pending_hours = Number(form.elements.pending_hours.value);
        const reviews = state.records.filter(r => r.review_expires_at);
        if (pending_hours < state.settings.pending_hours && reviews.length) {
            const due = reviews.filter(r => Date.parse(r.created) + pending_hours * 3600000 <= Date.now());
            const warning = due.length ? count(due.length) + " will expire immediately." : "Time is measured from upload.";
            if (!await ask("Shorten the review period?", warning +
                " Unfinished reviews and their files will be removed at the deadline. Completed purchases stay intact.",
                "Apply shorter limit", true)) return;
        }
        if (days && days !== state.settings.days) {
            const due = state.records.filter(r => r.location && r.status !== "pending" && Date.parse(r.created) <= Date.now() - days * 86400000);
            if (!await ask("Delete originals after " + days + " days?",
                "This applies to completed receipts. " + count(due.length) +
                (due.length === 1 ? " already meets" : " already meet") + " the cutoff. Deletion is permanent. Pantry and purchase history are preserved.",
                "Apply retention", true)) return;
        }
        run([{action:"settings",mode,days,pending_hours,confirm:"retention"}], "Preferences saved.");
    };
    find("[data-retry]").onclick = () => run([{action:"retry"}],"Cleanup check complete.");
    const refresh = () => run([null]);
    find("[data-refresh]").onclick = refresh;
    panel.addEventListener("receipts:show", refresh);
    if (!panel.hidden) refresh();
})();
