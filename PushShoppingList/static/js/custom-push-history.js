// Use the stored push body as text. Old sends never depend on today's receipts or settings.
export function renderPushMessage(output, text) {
    output.replaceChildren();
    for (const [index, line] of text.split("\n").entries()) {
        if (index) output.append("\n");
        if (line === "Top stores" || line === "Top categories") {
            const heading = document.createElement("b");
            heading.textContent = line;
            output.append(heading);
        } else output.append(line);
    }
}

const date = new Intl.DateTimeFormat(undefined, {month:"short", day:"numeric", year:"numeric"});
const time = new Intl.DateTimeFormat(undefined, {
    hour:"numeric", minute:"2-digit", second:"2-digit", timeZoneName:"short"
});

export function bindPushHistory(get, request, canSend) {
    const panel = get("history-panel"), list = get("history-list"), notice = get("history-notice");
    const filter = get("history-kind"), refresh = get("history-refresh"), older = get("history-older");
    const feedback = get("resend-feedback");
    let selected, pending, before, sending;

    function emptyMessage() {
        if (filter.value === "test") return "No tests recorded yet.";
        const day = selected.schedule.last_sent;
        if (day) {
            // Older versions kept only the scheduled calendar date, without a timestamp or body.
            const label = new Date(day + "T00:00:00Z").toLocaleDateString(undefined,
                {month:"short", day:"numeric", year:"numeric", timeZone:"UTC"});
            return "Last scheduled send on " + label + ". Message details are unavailable for that send.";
        }
        return filter.value === "scheduled" ? "No scheduled sends recorded yet." :
            "No notifications recorded yet. Your next scheduled send or test will appear here.";
    }

    function updateActions() {
        for (const button of list.querySelectorAll("[data-history-resend]:not([hidden])")) {
            const busy = sending === Number(button.dataset.id);
            button.disabled = Boolean(sending) || !canSend();
            button.setAttribute("aria-busy", String(busy));
            button.querySelector("[data-history-action]").textContent = busy ? "Resending…" : "Resend";
            button.parentElement.querySelector("[data-history-followup]").textContent = canSend()
                ? "Sends the original message to your connected devices."
                : "Enable push and connect your phone to resend.";
        }
    }

    async function resend(item) {
        if (sending || !canSend()) return;
        const summary = selected.id;
        sending = item.id;
        feedback.textContent = "";
        updateActions();
        let error;
        try {
            // Never send financial data, a destination or a replacement message from the client.
            await request("/custom-history/resend", {
                method:"POST", cache:"no-store",
                body:JSON.stringify({summary_id:summary, attempt_id:item.id})
            });
        } catch (err) {
            error = err.message || "Could not confirm the resend. Check history before trying again.";
        } finally {
            sending = null;
        }
        if (selected?.id !== summary) return updateActions();
        // Reload on failure too. Even a lost response may have created a new attempt.
        feedback.dataset.result = error ? "error" : "sent";
        feedback.textContent = error || "Resend accepted by ntfy.";
        feedback.focus({preventScroll:true});
        panel.scrollIntoView({block:"start"});
        await load();
    }

    function entry(item) {
        const row = get("history-template").content.firstElementChild.cloneNode(true);
        const field = key => row.querySelector("[data-history-" + key + "]");
        const when = new Date(item.attempted_at);
        row.querySelector("time").dateTime = item.attempted_at;
        field("date").textContent = date.format(when);
        field("time").textContent = time.format(when);
        field("source").textContent = item.kind === "scheduled" ? "Scheduled" : "Test";
        row.dataset.status = item.status;
        field("result").textContent = {accepted:"Accepted by ntfy", failed:"Failed", unknown:"Unconfirmed"}[item.status];
        field("resent").hidden = !item.resend_of;
        if (item.status !== "accepted") {
            field("delivery").hidden = false;
            field("reason").textContent = item.status === "unknown" ? "No response recorded. This push may have arrived." :
                item.http_code ? "ntfy rejected this push (HTTP " + item.http_code + ")." : "This push could not be sent.";
            if (item.status === "failed") {
                const followup = field("followup");
                if (item.recovered || item.resend_status === "accepted") {
                    followup.textContent = "ntfy accepted a later attempt.";
                } else if (item.resend_status) {
                    followup.textContent = item.resend_status === "unknown" ? "Resend unconfirmed. Check your phone." :
                        "The resend also failed. Open the newer attempt to try again.";
                } else {
                    const button = field("resend");
                    button.hidden = false;
                    button.dataset.id = item.id;
                    button.setAttribute("aria-label", "Resend " + item.title + " from " + date.format(when) + " " + time.format(when));
                    button.onclick = () => resend(item);
                }
            }
        }
        field("title").textContent = item.title;
        renderPushMessage(field("message"), item.message);
        return row;
    }

    async function load(append = false) {
        pending?.abort();
        const controller = pending = new AbortController();
        const query = {summary_id:selected.id, kind:filter.value};
        if (append) query.before = before;
        else {
            list.replaceChildren();
            older.hidden = true;
        }
        refresh.disabled = older.disabled = true;
        notice.classList.remove("custom-problem");
        notice.textContent = "Loading history…";
        try {
            const data = await request("/custom-history", {cache:"no-store", signal:controller.signal}, query);
            if (controller.signal.aborted) return;
            const rows = data.items.map(entry);
            if (rows.length && !append) rows[0].open = true;
            list.append(...rows);
            updateActions();
            if (append) rows[0]?.querySelector("summary").focus({preventScroll:true});
            before = data.next_before;
            older.hidden = !before;
            notice.textContent = list.childElementCount ? "" : emptyMessage();
        } catch (err) {
            if (controller.signal.aborted) return;
            notice.classList.add("custom-problem");
            notice.textContent = err.message || "Could not load history. Select Refresh to try again.";
        } finally {
            if (!controller.signal.aborted) refresh.disabled = older.disabled = false;
        }
    }

    filter.onchange = refresh.onclick = () => {
        feedback.textContent = "";
        load();
    };
    older.onclick = () => load(true);

    return {
        get id() { return selected?.id; },
        update(item) {
            selected = item;
            get("history-name").textContent = item.name;
            updateActions();
        },
        open(item) {
            this.update(item);
            panel.hidden = false;
            filter.value = "all";
            get("history-name").focus({preventScroll:true});
            load();
        },
        close() {
            pending?.abort();
            selected = null;
            feedback.textContent = "";
            panel.hidden = true;
            list.replaceChildren();
        }
    };
}
