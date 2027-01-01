const sentTime = new Intl.DateTimeFormat(undefined, {
    year:"numeric", month:"short", day:"numeric", hour:"numeric", minute:"2-digit",
    second:"2-digit", timeZoneName:"short"
});
const outcomes = {accepted:"Accepted", failed:"Failed", unknown:"Unconfirmed"};

export function bindSummaryEmailHistory(panel, request) {
    const toggle = panel.querySelector("[data-mail-toggle]");
    const history = panel.querySelector("#summaryEmailHistory");
    if (!toggle || !history) return;

    const get = key => history.querySelector("[data-mail-" + key + "]");
    const list = get("list"), notice = get("notice"), older = get("older"), refresh = get("refresh");
    const source = get("source"), status = get("status"), group = source.querySelector("optgroup");
    const feedback = get("feedback");
    let pending, before, sending = false;

    async function resend(item, button) {
        if (sending) return;
        sending = true;
        feedback.textContent = "";
        for (const action of list.querySelectorAll("[data-mail-resend]")) action.disabled = true;
        button.querySelector("span").textContent = "Sending…";
        try {
            const result = await request("/summary-failure-email/resend", {
                method:"POST", body:JSON.stringify({email_id:item.id}), cache:"no-store",
                headers:{Accept:"application/json"}, signal:AbortSignal.timeout(45000)
            });
            if (!result.success) throw new TypeError();
            feedback.classList.remove("error");
            feedback.textContent = "Mail server accepted the resend to " + item.recipient + ".";
        } catch (error) {
            feedback.classList.add("error");
            feedback.textContent = error instanceof TypeError || error.name === "TimeoutError"
                ? "Couldn’t confirm the resend. Check your inbox and refresh history before trying again."
                : error.message + (error.retryAfter ? " Try again in " + error.retryAfter + "s." : "");
        } finally {
            sending = false;
            document.dispatchEvent(new Event("notifications:changed"));
            if (!history.hidden) {
                load();
                feedback.focus({preventScroll:true});
                feedback.scrollIntoView({block:"nearest"});
            }
        }
    }

    function entry(item) {
        const row = get("template").content.firstElementChild.cloneNode(true);
        const field = key => row.querySelector("[data-mail-" + key + "]");
        row.dataset.status = item.status;
        field("name").textContent = item.summary_name;
        field("result").textContent = outcomes[item.status];
        if (item.resend_of) {
            field("kind").textContent = item.summary_id ? "Manual resend" : "Test email resend";
        } else {
            field("kind").textContent = !item.summary_id ? "Test email" :
                item.retry_number ? "Email retry " + item.retry_number : "Automatic alert";
        }
        const time = row.querySelector("time");
        time.dateTime = item.status === "accepted" ? item.completed_at : item.attempted_at;
        time.textContent = sentTime.format(new Date(time.dateTime));
        time.title = (item.status === "accepted" ? "Accepted " : "Attempted ") + time.textContent;
        if (item.status !== "accepted") {
            field("reason").hidden = false;
            field("reason").textContent = item.reason || "No result recorded yet. Refresh to check again.";
        }
        if (item.next_retry_at) {
            field("next").hidden = false;
            field("next").textContent = "Next email retry due " + sentTime.format(new Date(item.next_retry_at)) + ".";
        }
        if (item.status === "failed") {
            if (item.resend_status) {
                field("followup").textContent = " · Resend " + outcomes[item.resend_status].toLowerCase();
            } else if (item.superseded) {
                field("followup").textContent = " · Newer attempt available";
            } else if (item.recipient_changed) {
                field("followup").textContent = " · Account email has changed";
            } else if (item.body) {
                const button = field("resend");
                button.hidden = false;
                button.disabled = sending;
                button.addEventListener("click", () => resend(item, button));
            }
        }
        field("to").textContent = item.recipient;
        field("subject").textContent = item.subject;
        field("body").textContent = item.body || "No message body was recorded.";
        row.addEventListener("toggle", () => {
            if (row.open) row.scrollIntoView({block:"nearest"});
        });
        return row;
    }

    async function load(append = false, target = null) {
        if (history.hidden) return;
        if (!target && !append) linkedEmail = null;
        pending?.abort();
        const controller = pending = new AbortController();
        const query = {source:source.value, status:status.value};
        if (target) {
            // Start at the requested snapshot, even when newer emails fill multiple pages.
            query.source = target.summaryId;
            query.status = "all";
            query.before = target.attemptId + 1;
        }
        if (append) query.before = before;
        else {
            older.hidden = true;
            list.replaceChildren();
        }
        notice.textContent = "Loading email history…";
        notice.classList.remove("error");
        refresh.disabled = older.disabled = true;
        try {
            const data = await request("/summary-failure-email/history", {
                cache:"no-store", signal:controller.signal, headers:{Accept:"application/json"}
            }, query);
            if (controller.signal.aborted) return;
            if (!data.success) throw new Error("Reload Settings to view email history.");
            group.replaceChildren(...Object.entries(data.summaries).map(([id, name]) => new Option(name, id)));
            group.hidden = !group.childElementCount;
            source.value = query.source;
            status.value = query.status;
            if (target && data.items[0]?.id !== target.attemptId) {
                throw new Error("This email is no longer available. Refresh to see the latest emails.");
            }
            const rows = data.items.map(entry);
            list.append(...rows);
            if (target) {
                rows[0].open = true;
                rows[0].querySelector("summary").focus({preventScroll:true});
                rows[0].scrollIntoView({block:"nearest"});
            }
            if (append) rows[0]?.querySelector("summary").focus();
            before = data.next_before;
            older.hidden = !before;
            notice.textContent = list.childElementCount ? "" :
                source.value === "all" && status.value === "all"
                    ? "No emails recorded yet. New failure alerts and test emails will appear here."
                    : "No emails match these filters.";
        } catch (error) {
            if (controller.signal.aborted) return;
            list.replaceChildren();
            older.hidden = true;
            notice.classList.add("error");
            notice.textContent = error instanceof TypeError ? "Couldn’t load email history. Try Refresh." : error.message;
        } finally {
            if (!controller.signal.aborted) refresh.disabled = older.disabled = false;
        }
    }

    toggle.addEventListener("click", () => {
        history.hidden = !history.hidden;
        toggle.setAttribute("aria-expanded", String(!history.hidden));
        feedback.textContent = "";
        linkedEmail = null;
        if (history.hidden) {
            pending?.abort();
            list.replaceChildren();
            return;
        }
        load();
        history.scrollIntoView({block:"start"});
    });
    refresh.onclick = source.onchange = status.onchange = () => {
        feedback.textContent = "";
        load();
    };
    older.onclick = () => load(true);
    for (const event of ["summary-email:tested", "notifications:saved"]) {
        panel.addEventListener(event, () => load());
    }
    document.addEventListener("summary-email:resent", () => load());

    const params = new URL(location.href).searchParams;
    const summaryId = params.get("summary_history");
    const attemptId = Number(params.get("summary_email"));
    // Settings can activate again during startup. Retain the requested attempt
    // until an explicit refresh, filter change, close or resend replaces it.
    let linkedEmail = summaryId && Number.isSafeInteger(attemptId) && attemptId > 0 ? {summaryId, attemptId} : null;
    function showHistory() {
        if (!linkedEmail) return load();
        history.hidden = false;
        toggle.setAttribute("aria-expanded", "true");
        feedback.textContent = "";
        load(false, linkedEmail);
        requestAnimationFrame(() => history.scrollIntoView({block:"start"}));
    }
    panel.addEventListener("notifications:show", showHistory);
    document.addEventListener("summary-email:open-history", event => {
        if (typeof window.openSettingsSection !== "function") return;
        event.preventDefault();
        linkedEmail = event.detail;
        window.openSettingsSection("notifications");
    });
    if (linkedEmail && !panel.closest("[hidden]")) showHistory();
}
