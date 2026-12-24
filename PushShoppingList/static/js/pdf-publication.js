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

    async function request(payload, csrf, signal, lookupOnly = false) {
        const token = await sessionToken(csrf, signal);
        const endpoint = lookupOnly ? "/pdfs/publication/link" :
            payload.settings ? "/pdfs/publication/settings" : "/pdfs/publication";
        const response = await fetch(endpoint, {
            method:"POST", signal, cache:"no-store", redirect:"error",
            headers:{Accept:"application/json", "Content-Type":"application/json", "X-CSRF-Token":token,
                "X-Viewer-User-Id":viewer || ""},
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

    window.recipePublication = {open, lookup, request, changed, signedIn, verifiedUrl};
    if (signedIn) document.addEventListener("click", event => {
        const card = event.target.closest("[data-publish-recipe]");
        if (!card || event.defaultPrevented) return;
        event.preventDefault();
        open({url:card.dataset.publishRecipe}, "", message => alert(message));
    });
})();
