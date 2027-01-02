const sentTime = new Intl.DateTimeFormat(undefined, {
    year:"numeric", month:"short", day:"numeric", hour:"numeric", minute:"2-digit",
    second:"2-digit", timeZoneName:"short"
});
const outcomes = {accepted:"Accepted", failed:"Failed", unknown:"Unconfirmed"};

export function bindSummaryEmailHistory(panel, request) {
    bindAlertHistory(panel, request, "[data-mail-toggle]", "/summary-failure-email/history");
    bindAlertHistory(panel, request, "[data-mail-push-toggle]", "/summary-failure-email/push-history", {push:true});
    bindAlertHistory(panel, request, "[data-phone-failure-mail-toggle]", "/summary-phone-failure-email/history",
        {phoneFailure:true});
}

function bindAlertHistory(panel, request, selector, url, {push = false, phoneFailure = false} = {}) {
    const channel = push ? "push" : "email";
    const toggle = panel.querySelector(selector);
    const history = toggle && panel.querySelector("#" + toggle.getAttribute("aria-controls"));
    if (!history) return;

    const get = key => history.querySelector("[data-mail-" + key + "]");
    const list = get("list"), notice = get("notice"), older = get("older"), refresh = get("refresh");
    const source = get("source"), status = get("status"), group = source.querySelector("optgroup");
    const feedback = get("feedback");
    const resendButton = push ? "[data-push-resend]" : "[data-mail-resend]";
    let pending, before, sending = false, linkedAttempt = null;

    async function resend(item, button) {
        if (sending) return;
        sending = true;
        feedback.textContent = "";
        for (const action of list.querySelectorAll(resendButton)) action.disabled = true;
        button.querySelector("span").textContent = "Sending…";
        try {
            const path = push ? "/summary-failure-email/push-history/resend"
                : phoneFailure ? "/summary-phone-failure-email/resend" : "/summary-failure-email/resend";
            const payload = push ? {attempt_id:item.id} : {email_id:item.id};
            const result = await request(path, {
                method:"POST", body:JSON.stringify(payload), cache:"no-store",
                headers:{Accept:"application/json"}, signal:AbortSignal.timeout(push ? 15000 : 45000)
            });
            if (!result.success) throw new TypeError();
            feedback.classList.remove("error");
            feedback.textContent = push
                ? "Push service accepted the resend for “" + item.summary_name + "”. Check your phone."
                : "Mail server accepted the resend to " + item.recipient + ".";
        } catch (error) {
            feedback.classList.add("error");
            feedback.textContent = error instanceof TypeError || error.name === "TimeoutError"
                ? "Couldn’t confirm the resend. Check your " + (push ? "phone" : "inbox") + " and refresh history."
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
            field("kind").textContent = item.summary_id ? "Manual resend" : "Test " + channel + " resend";
        } else if (push) {
            field("kind").textContent = !item.summary_id ? "Test push" :
                item.retry_number ? "Push retry " + item.retry_number : "Automatic push";
        } else {
            field("kind").textContent = !item.summary_id ? "Test email" :
                item.retry_number ? "Email retry " + item.retry_number : "Automatic alert";
        }
        const time = row.querySelector("time");
        if (item.attempted_at) {
            time.dateTime = item.status === "accepted" ? item.completed_at : item.attempted_at;
            time.textContent = sentTime.format(new Date(time.dateTime));
            time.title = (item.status === "accepted" ? "Accepted " : "Attempted ") + time.textContent;
        } else {
            time.replaceWith("Time unavailable");
        }
        if (item.attempted_at && item.status !== "accepted") {
            field("reason").hidden = false;
            field("reason").textContent = item.reason || "No result recorded yet. Refresh to check again.";
        }
        if (item.next_retry_at) {
            field("next").hidden = false;
            field("next").textContent = "Next " + channel + " retry due " + sentTime.format(new Date(item.next_retry_at)) + ".";
        }
        const button = row.querySelector(resendButton);
        if (item.status === "failed") {
            if (item.resend_status) {
                field("followup").textContent = " · Resend " + outcomes[item.resend_status].toLowerCase();
            } else if (item.retried) {
                field("followup").textContent = " · Newer retry available";
            } else if (item.superseded) {
                field("followup").textContent = phoneFailure ? " · Phone alert is out of date" : " · Newer attempt available";
            } else if (item.email_outdated) {
                field("followup").textContent = " · Email alert is out of date";
            } else if (item.recipient_changed) {
                field("followup").textContent = " · Account email has changed";
            } else if (push && (panel.dataset.notificationsEnabled !== "1" || !panel.dataset.notificationTopic)) {
                field("followup").textContent = " · Enable push to resend";
            } else if (!push && (!item.subject || !item.body)) {
                field("followup").textContent = " · No saved copy";
            } else {
                button.hidden = false;
                button.disabled = sending;
                button.addEventListener("click", () => resend(item, button));
            }
        }
        if (button.hidden) button.remove();
        if (!push) field("to").textContent = item.recipient;
        field("subject").textContent = push ? item.title : item.subject;
        field("body").textContent = push ? item.message : item.body || "No message body was recorded.";
        if (phoneFailure && !item.attempted_at) {
            field("subject").hidden = true;
            field("body").textContent = "Only the outcome was saved for this earlier alert. The send time and email copy are unavailable.";
        }
        row.addEventListener("toggle", () => {
            if (row.open) row.scrollIntoView({block:"nearest"});
        });
        return row;
    }

    async function load(append = false, target = null) {
        if (history.hidden) return;
        if (!target && !append) linkedAttempt = null;
        pending?.abort();
        const controller = pending = new AbortController();
        const query = {source:source.value, status:status.value};
        if (target) {
            // Open the requested snapshot even when newer attempts fill multiple pages.
            query.source = target.summaryId;
            query.status = "all";
            query.before = target.attemptId + 1;
        }
        if (append) query.before = before;
        else {
            older.hidden = true;
            list.replaceChildren();
        }
        notice.textContent = "Loading " + channel + " history…";
        notice.classList.remove("error");
        refresh.disabled = older.disabled = true;
        try {
            const data = await request(url, {
                cache:"no-store", signal:controller.signal, headers:{Accept:"application/json"}
            }, query);
            if (controller.signal.aborted) return;
            if (!data.success) throw new Error("Reload Settings to view " + channel + " history.");
            group.replaceChildren(...Object.entries(data.summaries).map(([id, name]) => new Option(name, id)));
            group.hidden = !group.childElementCount;
            source.value = query.source;
            status.value = query.status;
            if (target && data.items[0]?.id !== target.attemptId) {
                throw new Error(push ? "This push is no longer available. Refresh to see the latest pushes."
                    : "This email is no longer available. Refresh to see the latest emails.");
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
            notice.textContent = "";
            if (!list.childElementCount) {
                const filtered = source.value !== "all" || status.value !== "all";
                if (push) notice.textContent = filtered ? "No pushes match these filters."
                    : "No pushes recorded yet. New email failure alerts and test pushes will appear here.";
                else notice.textContent = filtered ? "No emails match these filters."
                    : "No emails recorded yet. New failure alerts and test emails will appear here.";
            }
        } catch (error) {
            if (controller.signal.aborted) return;
            list.replaceChildren();
            older.hidden = true;
            notice.classList.add("error");
            notice.textContent = error instanceof TypeError ? "Couldn’t load " + channel + " history. Try Refresh." : error.message;
        } finally {
            if (!controller.signal.aborted) refresh.disabled = older.disabled = false;
        }
    }

    toggle.addEventListener("click", () => {
        history.hidden = !history.hidden;
        toggle.setAttribute("aria-expanded", String(!history.hidden));
        feedback.textContent = "";
        linkedAttempt = null;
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
    panel.addEventListener("notifications:saved", () => load());
    if (phoneFailure) {
        // Follow-up emails are independent of the original email and push resend links.
        panel.addEventListener("phone-failure-email:tested", () => load());
        panel.addEventListener("notifications:show", () => load());
        return;
    }
    document.addEventListener("summary-email:resent", () => load());
    if (push) {
        document.addEventListener("summary-email-push:resent", () => load());
        panel.addEventListener("summary-email:push-test-failed", () => load());
    } else {
        panel.addEventListener("summary-email:tested", () => load());
    }

    const params = new URL(location.href).searchParams;
    const summaryId = params.get("summary_history");
    const attemptId = Number(params.get(push ? "summary_email_push" : "summary_email"));
    // Settings can activate again during startup. Retain the requested attempt
    // until an explicit refresh, filter change, close or resend replaces it.
    linkedAttempt = summaryId && Number.isSafeInteger(attemptId) && attemptId > 0 ? {summaryId, attemptId} : null;
    function showHistory() {
        if (!linkedAttempt) return load();
        history.hidden = false;
        toggle.setAttribute("aria-expanded", "true");
        feedback.textContent = "";
        load(false, linkedAttempt);
        requestAnimationFrame(() => history.scrollIntoView({block:"start"}));
    }
    panel.addEventListener("notifications:show", showHistory);
    const openEvent = push ? "summary-email-push:open-history" : "summary-email:open-history";
    document.addEventListener(push ? "summary-email:open-history" : "summary-email-push:open-history", () => {
        linkedAttempt = null;
    });
    document.addEventListener(openEvent, event => {
        if (typeof window.openSettingsSection !== "function") return;
        event.preventDefault();
        linkedAttempt = event.detail;
        window.openSettingsSection("notifications");
    });
    if (linkedAttempt && !panel.closest("[hidden]")) showHistory();
}
