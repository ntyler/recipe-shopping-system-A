// Only send a saved recipe URL or a server-issued document ID. Draft data belongs to Preview PDF.
(() => {
    const signedIn = document.currentScript.dataset.signedIn === "true";
    const viewer = document.currentScript.dataset.viewerUserId || document.body.dataset.viewerUserId;
    const pending = new Set();

    async function request(payload, csrf, signal) {
        if (!csrf) {
            const session = await fetch("/pdfs/publication/session", {cache:"no-store", redirect:"error", signal});
            if (!session.ok) throw new Error("Sign in again to open this saved recipe.");
            // A tab may predate sign-out or an account switch. Never acquire
            // the new account's token for a recipe displayed in the old tab.
            const account = await session.json();
            if (!viewer || account.viewer_user_id !== viewer || !account.csrf) {
                throw new Error("Account changed. Reload this recipe before opening a PDF.");
            }
            csrf = account.csrf;
        }
        const response = await fetch("/pdfs/publication", {
            method:"POST", signal, cache:"no-store", redirect:"error",
            headers:{"Content-Type":"application/json", "X-CSRF-Token":csrf},
            body:JSON.stringify(payload)
        });
        if (response.status === 401) throw new Error("Sign in again to open this saved recipe.");
        if (response.status === 403) throw new Error("Your session changed. Reload this recipe and try again.");
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Could not verify this PDF. Please retry.");
        return data;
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
        const key = payload.id || payload.url;
        if (pending.has(key)) return;
        pending.add(key);
        const tab = navigate ? reserveRecipePdfTab() : null;
        const active = () => !signal?.aborted && (!tab || isRecipePdfLoadingTab(tab));
        let navigated = false;
        try {
            report("Saving and verifying the Cloudflare PDF…");
            const data = await request(payload, csrf, signal);
            const url = new URL(data.public_url);
            if (!data.ok || url.protocol !== "https:") throw new Error("No verified public link was returned.");
            if (!signal?.aborted && payload.url && typeof recipeEditorCurrentUrl === "function"
                && recipeEditorCurrentUrl() === payload.url && typeof updateRecipeEditorPdfControls === "function") {
                updateRecipeEditorPdfControls({source_url:payload.url, generated_cloudflare_pdf_url:url.href,
                    generated_pdf_local_available:true}, {useCurrentForMissing:true});
            }
            if (active() && navigate) {
                if (tab) { tab.location.replace(url.href); navigated = true; }
                else fallback(url.href);
            }
            report(data.cached ? "Cloud PDF verified." : "PDF saved and verified on Cloudflare.");
            return data;
        } catch (err) {
            if (!signal?.aborted) report(err instanceof TypeError ? "Could not reach PDF storage. Please retry." :
                err instanceof SyntaxError ? "The server returned an unexpected response. Reload the recipe and try again." : err.message, true);
        } finally {
            if (!navigated && tab && isRecipePdfLoadingTab(tab)) tab.close();
            pending.delete(key);
            changed();
        }
    }

    window.recipePublication = {open, request, changed, signedIn};
    if (signedIn) document.addEventListener("click", event => {
        const card = event.target.closest("[data-publish-recipe]");
        if (!card || event.defaultPrevented) return;
        event.preventDefault();
        open({url:card.dataset.publishRecipe}, "", (message, failed) => { if (failed) alert(message); });
    });
})();
