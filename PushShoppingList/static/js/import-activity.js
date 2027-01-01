// The server owns the jobs. A window only decides whether to watch one.
(() => {
    "use strict";
    let active = [], dialog, viewing, timer;
    const trigger = document.getElementById("pantryActivity");
    const notify = () => document.dispatchEvent(new Event("notifications:changed"));
    function node(tag, text, cls) {
        const el = document.createElement(tag);
        if (text) el.textContent = text;
        if (cls) el.className = cls;
        return el;
    }
    function button(text, fn, primary = false) {
        const el = node("button", text, primary ? "ia-primary" : "");
        el.type = "button";
        el.onclick = () => fn(el);
        return el;
    }
    function panel(title, label = "Close") {
        if (dialog?.open) dialog.close();
        const box = node("dialog", null, "ia-panel");
        const head = node("header");
        head.append(node("h2", title), button(label, () => box.close()));
        box.setAttribute("aria-label", title);
        box.append(head);
        document.body.append(box);
        dialog = box;
        box.onclose = () => {
            if (dialog === box) {
                clearTimeout(timer);
                viewing = null;
            }
            box.remove();
        };
        box.showModal();
        return box;
    }
    function setup(page) {
        const select = page.querySelector("[data-import-progress]");
        if (!select) return;
        const labels = {background:"Run in background",watch:"Show progress window",ask:"Ask me each time"};
        select.options[0].textContent = "Default · " + labels[window.defaultImportMode?.() || "background"];
        const extra = page.querySelector(".im-extras");
        if (!extra || extra.dataset.ready) return;
        extra.dataset.ready = "1";
        const recipe = page.querySelector("[data-dish-recipes]");
        const nutrition = page.querySelector("[data-dish-nutrition]");
        const pdfs = page.querySelector("[data-dish-pdfs]");
        function estimate(event) {
            if (recipe && [nutrition, pdfs].includes(event?.target) && event.target.checked) recipe.checked = true;
            if (recipe && !recipe.checked) nutrition.checked = pdfs.checked = false;
            const estimates = [];
            if (page.querySelector("[data-dish-images]").checked) estimates.push("one image per missing photo");
            if (!recipe || recipe.checked) estimates.push("one recipe per new dish");
            if (nutrition.checked) estimates.push("one nutrition estimate per generated recipe");
            extra.querySelector("small").textContent = estimates.length
                ? "Estimated AI use · " + estimates.join(", ") + ". Existing images will be kept."
                : "Existing images will be kept. Restaurant photos use no AI.";
        }
        extra.onchange = estimate;
        estimate();
    }
    function ask() {
        return new Promise(resolve => {
            const box = panel("How would you like to follow this import?");
            box.append(node("p","You can always reopen progress from the notification bell."));
            const choose = mode => { resolve(mode); box.close(); };
            box.append(button("Run in background", () => choose("background"), true),
                button("Show progress window", () => choose("watch")));
            box.addEventListener("close", () => resolve(null));
        });
    }
    async function options(page, reviewCart) {
        const select = page.querySelector("[data-import-progress]");
        const extra = page.querySelector(".im-extras");
        let progressMode = select ? select.value || window.defaultImportMode?.() || "background" : "watch";
        // A scan can pause to ask for a description before anything is saved.
        if (reviewCart || page.dataset.importMode === "scan") progressMode = "watch";
        if (progressMode === "ask") progressMode = await ask();
        if (!progressMode) return null;
        const menuOptions = {};
        if (extra) {
            menuOptions.import_dish_photos = !!extra.querySelector("[data-dish-photos]")?.checked;
            menuOptions.generate_dish_images = extra.querySelector("[data-dish-images]").checked;
            menuOptions.auto_generate_recipes = extra.querySelector("[data-dish-recipes]")?.checked ?? true;
            menuOptions.estimate_nutrition = extra.querySelector("[data-dish-nutrition]").checked;
            menuOptions.generate_recipe_pdfs = extra.querySelector("[data-dish-pdfs]").checked;
            if ((menuOptions.auto_generate_recipes || menuOptions.generate_dish_images) &&
                !confirm(extra.querySelector("small").textContent +
                    (menuOptions.generate_recipe_pdfs ? "\nRecipe PDFs will be accessible to anyone with the link." : "") +
                    "\nThe size of this menu is unknown. This applies to every new dish and may use your AI allowance. Continue?")) return null;
        }
        if (select) select.value = "";
        return {progressMode, menuOptions};
    }
    function started(run, id, mode) {
        notify();
        if (mode !== "background" || !window.importResults.watching(run)) return;
        window.importResults.leave();
        const hint = node("div", null, "ia-hint");
        hint.setAttribute("role", "status");
        hint.append(node("span","Import started in the background."), button("View progress", () => {
            hint.remove();
            open(id);
        }));
        run.hint = hint;
        run.page?.querySelector("[data-import-start]")?.after(hint);
        setTimeout(() => hint.remove(), 7000);
    }
    function bar(job) {
        const progress = node("progress");
        progress.max = 100;
        progress.value = Number(job.progress_percent || 0);
        progress.setAttribute("aria-label", "Progress");
        return progress;
    }
    function details(job) {
        const value = job.status === "queued" ? "Queued" : job.status === "cancel_requested" ?
            "Cancelling" : job.current_step || "Running";
        return value + " · " + Math.round(job.progress_percent || 0) + "%";
    }
    function cancelButton(job) {
        const control = button("Cancel", async el => {
            if (!confirm("Cancel this task? Anything already saved will be kept.")) return;
            el.disabled = true;
            try {
                await cancelJobActivityRequest(job.id);
                el.textContent = "Cancelling";
                notify();
            } catch (err) { el.disabled = false; alert(err.message); }
        });
        control.disabled = job.status === "cancel_requested";
        return control;
    }
    function task(job) {
        const item = node("article", null, "ia-task");
        item.dataset.activeJob = job.id;
        const name = job.book ? " · " + job.book.replaceAll("-", " ") : "";
        item.append(node("strong",job.label + name), node("small",details(job)), bar(job),
            button("View progress", () => open(job.id), true), cancelButton(job));
        return item;
    }
    function refreshList(list, jobs) {
        const signature = JSON.stringify(jobs);
        if (list.dataset.jobs === signature) return;
        list.dataset.jobs = signature;
        const prior = document.activeElement;
        const id = prior.closest("[data-active-job]")?.dataset.activeJob;
        list.replaceChildren(...jobs.map(task));
        if (id) [...list.querySelectorAll("button")].find(el =>
            el.parentElement.dataset.activeJob === id && el.textContent === prior.textContent)?.focus({preventScroll:true});
    }
    function update(jobs) {
        const finished = active.filter(a => !jobs.some(b => b.id === a.id));
        active = jobs;
        if (trigger) {
            trigger.hidden = !active.length;
            trigger.title = "Background activity · " + active.length + " running";
        }
        const box = document.querySelector("#notificationPopover [data-notice-list]");
        if (box) {
            let list = box.querySelector(".ia-live");
            if (!list) { list = node("div", null, "ia-live"); box.prepend(list); }
            const visible = jobs.filter(job => !job.muted);
            refreshList(list, visible);
            const empty = box.querySelector(".notice-empty");
            if (empty) empty.hidden = visible.length > 0;
        }
        if (dialog?.open && dialog.list) {
            refreshList(dialog.list, jobs);
            if (!jobs.length) dialog.list.textContent = "All background tasks have finished.";
        }
        if (finished.some(job => ["dish-images","menu-import","doc-photo-import"].includes(job.job_type))) {
            window.mobileCookbooks?.invalidate();
            window.recipeLibrary?.invalidate();
        }
    }
    if (trigger) trigger.onclick = () => {
        const box = panel("Background activity");
        box.list = node("div");
        box.append(box.list);
        refreshList(box.list, active);
        notify();
    };
    async function open(id) {
        window.shoppingWorkspace?.close();
        const job = active.find(j => j.id === id);
        if (dialog?.open) dialog.close();
        if (document.getElementById("extractProgressModalBackdrop") &&
            ["recipe-import","menu-import","menu-generate-recipes"].includes(job?.job_type)) {
            await reopenImportProgressFromJob(id);
            return;
        }
        const box = panel(job?.label || "Background activity", "Hide");
        if (job?.book) box.append(node("strong", job.book.replaceAll("-", " ")));
        viewing = id;
        const message = node("p","Loading progress…"), body = node("div");
        box.append(message, body);
        async function poll() {
            if (!box.open || viewing !== id) return;
            try {
                const current = await fetchJobStatus(id);
                if (!box.open || viewing !== id) return;
                message.textContent = current.error_message || details(current);
                const total = current.total_items;
                const completed = current.completed_items;
                const count = total ? completed + " of " + total + " complete" : "";
                body.replaceChildren(bar(current), node("p",count));
                if (!jobIsActive(current)) {
                    notify();
                    if (current.import_summary) window.importResults.render(body, current);
                    return;
                }
                body.append(cancelButton(current));
                timer = setTimeout(poll, 1800);
            } catch (err) {
                message.textContent = err.message;
                body.replaceChildren(button("Refresh", poll));
            }
        }
        poll();
    }
    async function recipes(id, el) {
        window.shoppingWorkspace?.close();
        try {
            const job = await fetchJobStatus(id);
            const urls = menuEnrichmentRecipeUrls(job);
            if (!jobCanStartMenuEnrichment(job)) return alert("No dishes are ready for generation.");
            if (urls.length <= 25 && !confirm("Generate " + urls.length + " recipes using your AI allowance?")) return;
            await startMenuRecipeGeneration(urls, el, {waitForCompletion:false, sourceJobId:id, enrichmentMode:"fast"});
            notify();
        } catch (err) { alert(err.message); }
    }
    async function images(book, subset) {
        window.shoppingWorkspace?.close();
        const box = panel("Generate missing images");
        const summary = node("p","Checking saved images…");
        box.append(summary);
        try {
            const endpoint = "/api/jobs/dish-images";
            const response = await fetch(endpoint + "?cookbook_id=" + encodeURIComponent(book), {cache:"no-store"});
            const data = await response.json();
            if (!response.ok) throw new Error(data.error || "Unable to load dishes.");
            const allowed = subset && new Set(subset);
            const rows = data.items.filter(row => !allowed || allowed.has(row.url));
            if (!rows.length) { summary.textContent = "All dishes already have images."; return; }
            summary.textContent = data.name + " · " + rows.length + " missing images. Existing images will be kept.";
            const list = node("div", null, "ia-choices"), usage = node("p");
            usage.setAttribute("role", "status");
            const search = node("input");
            search.type = "search";
            search.placeholder = "Find a dish";
            search.setAttribute("aria-label", search.placeholder);
            const selected = new Set();
            const submit = button("Generate selected", async el => {
                if (!confirm(usage.textContent + " This may use your AI allowance. Continue?")) return;
                el.disabled = true;
                try {
                    const result = await startBackgroundJob(endpoint, {payload:{cookbook_id:book,recipe_urls:[...selected]}});
                    if (box.open) box.close();
                    notify();
                    if (result.job_id) open(result.job_id);
                } catch (err) { usage.textContent = err.message; el.disabled = false; }
            }, true);
            function sync() {
                usage.textContent = "Estimated AI use · " + selected.size + (selected.size === 1 ? " image." : " images.");
                submit.disabled = selected.size === 0;
            }
            const inputs = rows.map(row => {
                const label = node("label"), input = node("input");
                input.type = "checkbox";
                input.onchange = () => {
                    if (input.checked) selected.add(row.url); else selected.delete(row.url);
                    sync();
                };
                label.append(input, row.name);
                list.append(label);
                return input;
            });
            search.oninput = () => inputs.forEach(input => {
                const label = input.parentElement;
                label.hidden = !label.textContent.toLowerCase().includes(search.value.trim().toLowerCase());
            });
            const choose = checked => inputs.forEach(input => {
                if (!input.parentElement.hidden || !checked) { input.checked = checked; input.onchange(); }
            });
            box.append(search, button("Select all", () => choose(true)), button("Clear", () => choose(false)), list, usage, submit);
            sync();
        } catch (err) { summary.textContent = err.message || "Unable to check images."; }
    }
    window.importActivity = {options, started, setup, update, images, recipes, open};
})();
