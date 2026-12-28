// Only send a saved recipe URL or a server-issued document ID. Draft data belongs to Preview PDF.
(() => {
    const signedIn = document.currentScript.dataset.signedIn === "true";
    const viewer = document.currentScript.dataset.viewerUserId || document.body.dataset.viewerUserId;
    const pending = new Set();

    async function sessionToken(csrf, signal) {
        if (!csrf) {
            const session = await fetch("/pdfs/publication/session", {
                headers:{Accept:"application/json"}, cache:"no-store", redirect:"error", signal
            });
            if (!session.ok) throw new Error("Sign in again to open this saved recipe.");
            // A tab may predate sign-out or an account switch. Never acquire
            // the new account's token for a recipe displayed in the old tab.
            const account = await session.json();
            if (!viewer || account.viewer_user_id !== viewer || !account.csrf) {
                throw new Error("Account changed. Reload this recipe before opening a PDF.");
            }
            csrf = account.csrf;
        }
        return csrf;
    }

    async function request(payload, csrf, signal, lookupOnly = false, background = null) {
        const token = await sessionToken(csrf, signal);
        const endpoint = lookupOnly ? "/pdfs/publication/link" :
            payload.settings ? "/pdfs/publication/settings" : "/pdfs/publication";
        const response = await fetch(endpoint, {
            method:"POST", signal, cache:"no-store", redirect:"error", keepalive:!!background,
            headers:{Accept:"application/json", "Content-Type":"application/json", "X-CSRF-Token":token,
                "X-Viewer-User-Id":viewer || "", ...background},
            body:JSON.stringify(payload)
        });
        if (response.status === 401) throw new Error("Sign in again to open this saved recipe.");
        if (response.status === 403) throw new Error("Your session changed. Reload this recipe and try again.");
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Could not verify this PDF. Please retry.");
        return data;
    }

    function verifiedUrl(data) {
        const url = new URL(data.public_url);
        if (!data.ok || url.protocol !== "https:" || url.username || url.password) {
            throw new Error("No verified public link was returned.");
        }
        return url.href;
    }

    async function lookup(payload, csrf, signal, onLookup) {
        // A tab's cached link can outlive a sign-out, a save or a trip to Trash.
        const data = await request(payload, csrf, signal, true);
        if (!data.ok || typeof data.reused !== "boolean") throw new Error("Reload this recipe to check its PDF.");
        const url = data.reused ? verifiedUrl(data) : "";
        onLookup?.(data);
        return url;
    }

    function changed() {
        try { localStorage.setItem("recipe-pdf-change", String(Date.now())); } catch {}
        window.dispatchEvent(new Event("recipe-pdf-change"));
    }

    function fallback(url) {
        const dialog = document.createElement("dialog");
        dialog.className = "rp-published-link";
        const link = document.createElement("a");
        link.href = url;
        link.rel = "noopener noreferrer";
        link.target = "_blank";
        link.textContent = "Open verified PDF ↗";
        const close = document.createElement("button");
        close.textContent = "Close";
        close.onclick = () => dialog.close();
        dialog.append("Your PDF is ready. ", link, " ", close);
        document.body.append(dialog);
        dialog.onclose = () => dialog.remove();
        dialog.showModal();
    }

    async function open(payload, csrf, report, {navigate = true, signal} = {}) {
        const key = payload.url || payload.id;
        if (pending.has(key)) return;
        pending.add(key);
        const tab = navigate ? reserveRecipePdfTab({quiet:true}) : null;
        const active = () => !signal?.aborted && (!tab || isRecipePdfLoadingTab(tab));
        let navigated = false, publishing = false;
        try {
            csrf = await sessionToken(csrf, signal);
            let outdated = false;
            let url = navigate && payload.url ? await lookup(payload, csrf, signal, data => { outdated = data.outdated; }) : "";
            let data;
            if (navigate && !url) {
                if (!signal?.aborted) report("No verified PDF is available. Check PDF actions in Recipe Preview.");
                return {missing:true};
            }
            if (!navigate) {
                if (!active()) return;
                publishing = true;
                report("Verifying PDF…");
                data = await request({...payload, action:"verify"}, csrf, signal);
                url = verifiedUrl(data);
                if (!signal?.aborted) report(data.cached ? "PDF ready." : "PDF saved and verified on Cloudflare.");
            }
            if (active() && navigate) {
                if (outdated) report("Opening the last published PDF. Your changes are not included.");
                if (tab) { tab.location.replace(url); navigated = true; }
                else fallback(url);
            }
            return data || {ok:true, cached:true, reused:true, public_url:url, outdated};
        } catch (err) {
            if (!signal?.aborted) report(err instanceof TypeError ? "Could not reach PDF storage. Please retry." :
                err instanceof SyntaxError ? "The server returned an unexpected response. Reload the recipe and try again." : err.message, true);
        } finally {
            if (!navigated && tab && isRecipePdfLoadingTab(tab)) tab.close();
            pending.delete(key);
            if (publishing) changed();
        }
    }

    // Store only opaque IDs across navigation. The server rechecks the signed-in
    // owner and supplies fresh status, print preferences and verified link data.
    const prefix = "pantry:publishing:" + viewer + ":";
    const watching = new Set();
    let timer, polling = false, failures = 0, token;
    const recipePage = url => "/recipe/edit?" + new URLSearchParams({viewer_user_id:viewer,url}) + "#recipe-preview";

    async function follow(url, ready) {
        if (!ready) {
            if (window.dispatchEvent(new CustomEvent("recipe-pdf-retry", {detail:url, cancelable:true})))
                window.open(recipePage(url), "_blank", "noopener");
            return;
        }
        const tab = window.open("about:blank", "_blank");
        if (tab) tab.opener = null;
        try {
            let outdated = false;
            const link = await lookup({url}, "", AbortSignal.timeout(15000), data => { outdated = data.outdated; });
            if (!link || outdated) throw Error();
            if (tab) {
                if (!tab.closed && tab.location.href === "about:blank") tab.location.replace(link);
            } else fallback(link);
        } catch {
            try { if (tab?.location.href === "about:blank") tab.close(); } catch {}
            toast({id:"link", title:"PDF link unavailable. Reopen the recipe to check it."}, "link");
        }
    }

    function toast(job, kind) {
        let region = document.querySelector(".pdf-job-toasts");
        if (!region) {
            region = document.createElement("div");
            region.className = "pdf-job-toasts";
            region.setAttribute("aria-live","polite");
            document.body.append(region);
        }
        document.getElementById("pdf-toast-" + job.id)?.remove();
        const item = document.createElement("div");
        item.id = "pdf-toast-" + job.id;
        item.dataset.state = kind;
        const text = document.createElement("span");
        const ready = kind === "completed";
        text.textContent = kind === "link" ? job.title : ready ? job.title + " PDF is ready."
            : kind === "pending" ? "Updating PDF for " + job.title + " in the background."
            : kind === "outdated" ? job.title + " changed. Check its PDF."
            : "PDF update failed for " + job.title + ".";
        item.append(text);
        const action = (label, run) => {
            const button = document.createElement("button");
            button.type = "button";
            button.textContent = label;
            button.onclick = () => { item.remove(); run?.(); };
            item.append(button);
            return button;
        };
        if (kind !== "pending" && kind !== "link") action(ready ? "Open PDF" : "Retry", () => follow(job.url, ready));
        action("×").setAttribute("aria-label","Dismiss PDF notification");
        region.append(item);
        if (region.childElementCount > 3) region.firstChild.remove();
        if (ready || kind === "pending") setTimeout(() => item.remove(), ready ? 6500 : 3500);
    }

    function schedule(delay = 350) {
        if (timer || polling || !watching.size || document.hidden) return;
        timer = setTimeout(poll, delay);
    }

    function watch(id) {
        if (!signedIn || !viewer || !id) return;
        watching.add(id);
        schedule();
    }

    function finished(job) {
        const key = prefix + job.id;
        function notify() {
            let first = true;
            try {
                first = !!localStorage.getItem(key);
                localStorage.removeItem(key);
            } catch {}
            if (!first) return;
            if (job.notify && job.status !== "cancelled") toast(job, job.status);
            if (!job.reused) changed();
            document.dispatchEvent(new Event("notifications:changed"));
        }
        if (navigator.locks) navigator.locks.request(key, notify).catch(notify);
        else notify();
    }

    async function jobStatuses(ids, csrf, signal) {
        const response = await fetch("/pdfs/publication/jobs", {
            method:"POST", signal, cache:"no-store", redirect:"error", body:JSON.stringify(ids),
            headers:{"Content-Type":"application/json","X-Viewer-User-Id":viewer,"X-CSRF-Token":csrf}
        });
        if (response.status === 403) token = "";
        if (!response.ok) throw Error("Could not check the PDF job. Refresh the library.");
        const data = await response.json();
        if (!data.ok || data.viewer !== viewer) throw Error("Account changed. Reload the library.");
        return data.jobs;
    }

    // The library advances one reviewed document at a time. The worker owns
    // each accepted job even if navigation interrupts the library's progress UI.
    async function regenerate(item, csrf) {
        const result = await request({id:item.id, approval:item.approval}, csrf,
            AbortSignal.timeout(30000), false, {Prefer:"respond-async"});
        if (result.viewer !== viewer || !result.job?.id) throw Error("Could not confirm the PDF job.");
        for (;;) {
            await new Promise(resolve => setTimeout(resolve, 1200));
            const [job] = await jobStatuses([result.job.id], csrf, AbortSignal.timeout(15000));
            if (!job || job.id !== result.job.id) throw Error("Check the PDF status in the library.");
            if (job.status === "completed") return result;
            if (!["queued","running","cancel_requested"].includes(job.status))
                throw Error(job.error || "Check the PDF before retrying.");
        }
    }

    async function poll() {
        timer = null;
        if (polling || !watching.size || document.hidden) return;
        polling = true;
        const ids = [...watching].slice(0,20);
        try {
            const signal = AbortSignal.timeout(12000);
            token ||= await sessionToken("", signal);
            const jobs = await jobStatuses(ids, token, signal);
            failures = 0;
            for (const id of ids) {
                const job = jobs.find(row => row.id === id);
                if (!job || !["queued","running","cancel_requested"].includes(job.status)) {
                    watching.delete(id);
                    if (job) finished(job);
                    else try { localStorage.removeItem(prefix + id); } catch {}
                }
                window.dispatchEvent(new CustomEvent("recipe-pdf-progress",{detail:job || {id,status:"expired"}}));
            }
        } catch {
            if (++failures >= 5) {
                failures = 0;
                for (const id of ids) {
                    watching.delete(id);
                    window.dispatchEvent(new CustomEvent("recipe-pdf-progress",{detail:{id,status:"unavailable"}}));
                }
            }
        } finally {
            polling = false;
            schedule(failures ? 1000 * 2 ** failures : 1200);
        }
    }

    async function submit(payload, publication, force) {
        const result = await request(payload, publication.csrf, AbortSignal.timeout(15000), false, {
            Prefer:"respond-async","X-Recipe-Revision":publication.edit_revision,
            "X-PDF-Settings-Revision":publication.settings_revision,
            ...(force && {"X-PDF-Regenerate":"1"})
        });
        const job = result.job;
        if (!result.ok || result.viewer !== viewer || !job?.id || job.url !== payload.url)
            throw Error("Could not confirm the PDF job. Reload the recipe to check it.");
        token = publication.csrf;
        let first = !watching.has(job.id);
        try {
            first = !localStorage.getItem(prefix + job.id);
            localStorage.setItem(prefix + job.id, String(Date.now()));
        } catch {}
        if (first && job.notify) toast(job,"pending");
        watch(job.id);
        return result;
    }

    if (signedIn && viewer) {
        window.addEventListener("storage", event => {
            if (event.key?.startsWith(prefix) && event.newValue) watch(event.key.slice(prefix.length));
        });
        document.addEventListener("visibilitychange", () => schedule(0));
        window.addEventListener("pageshow", () => schedule(0));
        try {
            for (const key of Object.keys(localStorage)) {
                if (key.startsWith(prefix)) watch(key.slice(prefix.length));
            }
        } catch {}
    }

    window.recipePublication = {open, lookup, request, changed, signedIn, verifiedUrl, submit, watch, follow, recipePage, regenerate};
    if (signedIn) document.addEventListener("click", event => {
        const card = event.target.closest("[data-publish-recipe]");
        if (!card || event.defaultPrevented) return;
        event.preventDefault();
        open({url:card.dataset.publishRecipe}, "", message => alert(message));
    });
})();
