// A job belongs to the account. Only the tab watching its progress may navigate.
(() => {
    const query = new URL(location.href);
    let requested = query.searchParams.get("import_job");
    const progressKey = "watchedImport";
    let watching;
    let resultRequest;

    function clearWatch() {
        watching = null;
        try { sessionStorage.removeItem(progressKey); } catch {}
    }

    function track(run, jobId) {
        if (watching !== run) return;
        try {
            sessionStorage.setItem(progressKey, JSON.stringify({
                jobId, url:run.url, user:document.body.dataset.viewerUserId,
            }));
        } catch {}
    }

    function resumeId() {
        try {
            if (watching || performance.getEntriesByType("navigation")[0]?.type !== "reload") return;
            const saved = JSON.parse(sessionStorage.getItem(progressKey));
            if (saved?.url === location.href && saved.user === document.body.dataset.viewerUserId) return saved.jobId;
        } catch {}
    }

    function begin(overlay) {
        clearWatch();
        const run = {overlay, page:document.querySelector(".im-flow:not([hidden])"), url:location.href};
        watching = run;
        const old = overlay.querySelector("[data-import-result]");
        if (old) old.hidden = true;
        return run;
    }

    function leave() {
        if (!watching) return;
        const overlay = watching.overlay;
        clearWatch();
        if (overlay.id === "recipeFileLoadingOverlay") hideRecipeFileLoadingOverlay();
        else hideExtractProgressModal();
    }

    function destination(job, menu = false) {
        const id = encodeURIComponent(job.import_summary.cookbook_id);
        const search = "?import_job=" + encodeURIComponent(job.id);
        return menu ? "/menus/from-cookbook/" + id + search : "/cookbooks" + search + "#cookbooksCard/" + id;
    }

    function render(host, job, filter) {
        const data = job.result_payload || {};
        const result = job.import_summary;
        const warning = ["partial", "failed", "cancelled"].includes(result.outcome);
        host.dataset.outcome = result.outcome;
        const status = document.createElement("div");
        status.setAttribute("role", "status");
        const title = document.createElement("strong");
        title.textContent = result.title;
        const detail = document.createElement("div");
        detail.textContent = result.description;
        status.append(title, detail);
        const note = document.createElement("p");
        if (warning) note.textContent = job.error_message || job.warning_messages?.[0] || "";
        const actions = document.createElement("div");
        actions.className = "import-result-actions";
        function action(label, fn) {
            const button = document.createElement("button");
            button.type = "button";
            button.textContent = label;
            button.onclick = () => fn(button);
            actions.append(button);
            return button;
        }
        function link(label, href) {
            const a = document.createElement("a");
            a.href = href;
            a.textContent = label;
            actions.append(a);
        }
        const saved = result.saved > 0;
        const urls = new Set(menuEnrichmentRecipeUrls(job));
        if (saved && !result.menu && !urls.size && (data.recipe_url || data.source_url)) {
            urls.add(data.recipe_url || data.source_url);
        }
        let filtered = false;
        if (result.cookbook_id && (saved || result.duplicates)) {
            if (filter && saved && urls.size) {
                action("View imported items", button => {
                    filtered = !filtered;
                    filter(filtered ? urls : null);
                    button.textContent = filtered ? "Show all recipes" : "View imported items";
                    button.setAttribute("aria-pressed", String(filtered));
                });
            } else if (!filter) link("View cookbook", destination(job));
            if (saved && result.menu && !filter && !host.hasAttribute("data-menu-import-book")) {
                link("View menu", destination(job, true));
            }
        }
        if (saved && result.cookbook_id && data.missing_images && !data.generate_dish_images) {
            action("Generate images", () => window.importActivity.images(result.cookbook_id, urls));
        }
        if (saved && jobCanStartMenuEnrichment(job) && !data.auto_enrich) {
            action("Generate recipes", async button => {
                button.disabled = true;
                try {
                    if (!await startMenuRecipeGeneration([...urls], button, {
                        waitForCompletion:false, sourceJobId:job.id, enrichmentMode:"fast",
                    })) return;
                    note.textContent = "Recipe generation queued. Follow progress in Job Activity.";
                    button.hidden = true;
                } catch (err) { note.textContent = err.message; }
                finally { button.disabled = false; }
            });
        }
        if (job.job_type === "dish-images" && ["failed","partial"].includes(result.outcome)) {
            action("Choose missing images", () => window.importActivity.images(result.cookbook_id));
        } else if (["failed", "partial"].includes(result.outcome)) {
            action("Retry failed import", async button => {
                if (!confirm("Retry this import? This may use your AI allowance.")) return;
                button.disabled = true;
                note.textContent = "Starting retry…";
                const next = await retryJobActivityJob(job.id, button);
                button.disabled = false;
                if (!next) {
                    note.textContent = "Couldn’t start the retry. Check Job Activity for details.";
                    return;
                }
                note.textContent = "Retry started. Follow progress in Recent Imports.";
                button.hidden = true;
                if (document.getElementById("extractProgressModalBackdrop") && jobCanOpenImportProgress(next)) {
                    reopenImportProgressFromJob(next.id);
                }
            });
        }
        action("Dismiss", () => {
            if (filtered) filter(null);
            if (requested === job.id) {
                requested = null;
                const url = new URL(location.href);
                url.searchParams.delete("import_job");
                window.history.replaceState(window.history.state, "", url);
            }
            host.hidden = true;
            if (host.closest("#extractProgressModalBackdrop")) hideExtractProgressModal();
            if (host.closest("#recipeFileLoadingOverlay")) hideRecipeFileLoadingOverlay();
            host.closest("dialog.ia-panel")?.close();
        });
        host.replaceChildren(status, note, actions);
        host.hidden = false;
    }

    function finish(run, job, reviewCart) {
        run.hint?.remove();
        const result = job.import_summary;
        if (!result) return false;
        document.dispatchEvent(new Event("notifications:changed"));
        const legacy = document.getElementById("cookbooksCard");
        if (legacy) legacy.dataset.lazyLoaded = "";
        window.recipeLibrary?.invalidate();
        window.mobileCookbooks?.invalidate({defer:true});
        if (watching !== run) return true;
        clearWatch();
        if (!run.overlay.classList.contains("open") || run.page?.hidden || location.href !== run.url) return true;
        if (!document.hidden && result.saved && reviewCart && window.recipeLibrary?.queueImport(job.result_payload)) return true;
        if (!document.hidden && result.saved && ["success", "partial"].includes(result.outcome) && result.cookbook_id) {
            if (result.origin === "cookbook" || (result.origin === "menus" && result.menu)) {
                location.assign(destination(job, result.origin === "menus"));
                return true;
            }
        }
        const host = run.overlay.querySelector("[data-import-result]");
        if (host) {
            render(host, job);
            const retry = run.overlay.querySelector("#redoMissingExtractBtn");
            if (retry) retry.style.display = "none";
        }
        return true;
    }

    async function display(host, bookId, filter) {
        if (!requested || !host) return;
        const ticket = Symbol();
        host.importTicket = ticket;
        try {
            resultRequest ||= fetchJobStatus(requested);
            const job = await resultRequest;
            if (host.importTicket !== ticket || !job.import_summary ||
                (bookId && job.import_summary.cookbook_id !== bookId) ||
                (job.user_id && job.user_id !== document.body.dataset.viewerUserId)) return;
            render(host, job, filter);
        } catch {
            host.textContent = "This import summary is no longer available.";
            host.hidden = false;
        }
    }
    window.importResults = {begin, track, resumeId, leave, finish, display, render, watching:run => watching === run,
        hide(overlay) { if (watching?.overlay === overlay) clearWatch(); }};
    const menu = document.querySelector("[data-menu-import-book]");
    if (menu) display(menu, menu.dataset.menuImportBook);
})();
