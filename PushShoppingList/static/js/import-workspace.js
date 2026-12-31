// Loaded on the first visit to Import. Selection stays local until the user submits.
(() => {
    const home = document.getElementById("importPage");
    const history = home.querySelector("[data-import-history]");
    const sheet = document.getElementById("importSourceSheet");
    const images = ".jpg,.jpeg,.png,.webp,.gif,.heic,.heif,.bmp,.tiff,.tif,.avif,.mpo";
    const documents = ".pdf,.doc,.docx,.txt,.md";
    let activePage;
    let selected;
    let previewUrl;
    let busy = false;
    let recent = [];
    let loading = false;

    const start = page => page.querySelector("[data-import-start]");
    const mode = page => page.dataset.importMode;

    function message(page, text, error = false) {
        const status = page.querySelector("[data-import-message]");
        status.classList.toggle("error", error);
        status.textContent = text;
    }

    function checkLinks(page) {
        const field = page.querySelector("[data-import-urls]");
        const urls = new Map();
        const invalid = [];
        let duplicates = 0;
        field.value.split(/\r?\n/).forEach((line, index) => {
            const value = line.trim();
            if (!value) return;
            try {
                const parsed = new URL(value);
                if (!/^https?:\/\//i.test(value) || /[\s<>"\\]/.test(value) || parsed.username || parsed.password) {
                    throw new Error();
                }
                if (urls.has(parsed.href)) duplicates++;
                else urls.set(parsed.href, value);
            } catch {
                invalid.push(index + 1);
            }
        });
        field.setAttribute("aria-invalid", String(Boolean(invalid.length)));
        const count = urls.size;
        const summary = count ? count + (count === 1 ? " link" : " links") : "";
        message(page, invalid.length
            ? "Enter a full http or https URL on " + (invalid.length === 1 ? "line " : "lines ") + invalid.join(", ") + "."
            : summary + (duplicates ? " · " + duplicates + (duplicates === 1 ? " duplicate skipped" : " duplicates skipped") : ""),
            Boolean(invalid.length));
        start(page).disabled = busy || !count || Boolean(invalid.length);
        return invalid.length ? [] : [...urls.values()];
    }

    async function paste(page) {
        const field = page.querySelector("[data-import-urls]");
        try {
            const text = (await navigator.clipboard.readText()).trim();
            if (page.hidden) return;
            if (!text) return message(page, "Your clipboard is empty.");
            field.value = [field.value.trimEnd(), text].filter(Boolean).join("\n");
            checkLinks(page);
        } catch {
            if (page.hidden) return;
            field.focus();
            message(page, "Paste the links directly into the field.", true);
        }
    }

    function formats(page) {
        if (mode(page) === "menu") return documents + "," + images;
        return mode(page) === "document" ? documents : images;
    }

    function releaseFile(page) {
        if (previewUrl) URL.revokeObjectURL(previewUrl);
        previewUrl = selected = null;
        const preview = page.querySelector("[data-import-preview]");
        preview.querySelector("img").removeAttribute("src");
        preview.querySelector("img").hidden = true;
        preview.hidden = true;
        page.querySelector("[data-import-choose]").hidden = false;
        const input = document.getElementById(mode(page) === "menu" ? "menuMediaPreviewInput" : "recipeMediaUploadInput");
        input.value = "";
    }

    function showFile(page, file) {
        if (page.hidden || busy) return;
        const ext = file?.name.match(/\.[^.]+$/)?.[0].toLowerCase();
        if (file && (!file.size || !formats(page).split(",").includes(ext))) {
            message(page, file.size ? "Choose a supported file type." : "That file is empty. Choose another file.", true);
            return;
        }
        const panel = page.querySelector("[data-import-preview]");
        const img = panel.querySelector("img");
        releaseFile(page);
        selected = file;
        panel.hidden = !file;
        page.querySelector("[data-import-choose]").hidden = Boolean(file);
        start(page).disabled = !file;
        message(page, "");
        setRecipeMediaUploadStatus("");
        if (!file) return;
        page.querySelector("[data-import-replace]").focus({preventScroll: true});
        panel.querySelector("[data-file-name]").textContent = file.name;
        panel.querySelector("[data-file-info]").textContent = file.size >= 1048576
            ? (file.size / 1048576).toFixed(1) + " MB" : Math.ceil(file.size / 1024) + " KB";
        if (images.split(",").includes(ext)) {
            previewUrl = URL.createObjectURL(file);
            img.onerror = () => {
                if (img.src !== previewUrl) return;
                img.hidden = true;
                message(page, "This browser cannot preview the image. Check the file before importing.");
            };
            img.src = previewUrl;
            img.hidden = false;
        }
    }

    function pick(page, source) {
        // A fresh input allows replacing with the same file and preserves a selection on cancel.
        const input = document.createElement("input");
        input.type = "file";
        input.accept = source === "files" ? formats(page) : "image/*";
        if (source === "camera") input.setAttribute("capture", "environment");
        input.onchange = () => {
            if (input.files.length && page === activePage) showFile(page, input.files[0]);
        };
        input.click();
    }

    sheet.addEventListener("click", event => {
        const choice = event.target.closest("[data-file-source]");
        if (!choice && event.target !== sheet) return;
        sheet.close();
        if (choice && choice.dataset.fileSource !== "cancel" && activePage) pick(activePage, choice.dataset.fileSource);
    });

    function choose(page) {
        if (mode(page) !== "document" && matchMedia("(max-width: 1099px), (pointer: coarse)").matches) {
            sheet.showModal();
        } else pick(page, "files");
    }

    async function submit(page) {
        if (busy || start(page).disabled) return;
        if (navigator.onLine === false) return message(page, "Reconnect to start your import.", true);
        const field = page.querySelector("[data-import-urls]");
        const urls = field ? checkLinks(page) : null;
        if (field ? !urls.length : !selected) return;
        const reviewCart = page.querySelector("[data-import-cart]")?.checked;
        busy = true;
        start(page).disabled = true;
        const controls = page.querySelectorAll("[data-import-replace], [data-import-remove], [data-import-paste], [data-import-urls], .recipe-import-cookbook-select");
        controls.forEach(control => control.disabled = true);
        page.setAttribute("aria-busy", "true");
        try {
            if (field) {
                await startRecipeExtractionUrls(urls, {
                    reviewCart,
                    extractionMode: mode(page) === "menu-url" ? "menu_extract" : "recipe",
                    button: start(page),
                });
            } else {
                const menu = mode(page) === "menu";
                const input = document.getElementById(menu ? "menuMediaPreviewInput" : "recipeMediaUploadInput");
                input.dataset.reviewCart = reviewCart ? "1" : "0";
                // Keep the original file in the existing form for retry and manual description.
                const transfer = new DataTransfer();
                transfer.items.add(selected);
                input.files = transfer.files;
                message(page, "");
                await submitRecipeMediaUpload(input, "", mode(page) === "generate" ? "vision" : "read_text",
                    menu ? "menu_extract" : "recipe");
            }
        } catch (error) {
            message(page, error.message || "Unable to start import. Try again.", true);
        } finally {
            busy = false;
            controls.forEach(control => control.disabled = false);
            page.removeAttribute("aria-busy");
            if (activePage) updateButton(activePage);
        }
    }

    function updateButton(page) {
        if (!start(page)) return;
        if (page.querySelector("[data-import-urls]")) checkLinks(page);
        else start(page).disabled = busy || !selected;
    }

    function bind(page) {
        const field = page.querySelector("[data-import-urls]");
        if (field) {
            field.addEventListener("input", () => checkLinks(page));
            const button = page.querySelector("[data-import-paste]");
            button.hidden = !navigator.clipboard?.readText;
            button.addEventListener("click", () => paste(page));
        } else {
            page.querySelector("[data-import-choose]").addEventListener("click", () => choose(page));
            page.querySelector("[data-import-replace]").addEventListener("click", () => choose(page));
            page.querySelector("[data-import-remove]").addEventListener("click", () => {
                showFile(page, null);
                page.querySelector("[data-import-choose]").focus();
            });
            page.addEventListener("dragover", event => event.preventDefault());
            page.addEventListener("drop", event => {
                event.preventDefault();
                const files = event.dataTransfer.files;
                if (files.length === 1) showFile(page, files[0]);
                else message(page, "Choose one file at a time.", true);
            });
        }
        start(page).addEventListener("click", () => submit(page));
    }

    const states = {
        completed: "Completed", failed: "Failed", cancelled: "Cancelled",
        completed_with_warnings: "Partial", completed_recipe_deleted: "Deleted",
        queued: "Queued", running: "In progress", cancel_requested: "Cancelling", needs_review: "Check photo",
    };

    function historyRow(row) {
        const item = document.createElement("div");
        item.className = "im-item";
        const button = document.createElement("button");
        button.type = "button";
        button.className = "im-result";
        const label = document.createElement("strong");
        label.textContent = row.title;
        if (row.ai_inferred) {
            const badge = document.createElement("small");
            badge.className = "im-inferred";
            badge.textContent = "AI-inferred";
            label.append(badge);
        }
        const meta = document.createElement("span");
        meta.textContent = [row.result_note || row.count_text, row.time_label].filter(Boolean).join(" · ");
        label.append(meta);
        const state = document.createElement("span");
        state.dataset.status = row.status;
        state.textContent = states[row.status] || row.status;
        button.append(label, state);
        button.addEventListener("click", () => {
            if (row.recipe_url) openRecipeEditPageFallback(button, row.recipe_url);
            else openHomeRecentImport(row.job_id);
        });
        item.append(button);
        if (row.error_message || row.can_retry) {
            const error = document.createElement("p");
            error.textContent = row.error_message || "This import couldn’t finish.";
            item.append(error);
        }
        if (row.can_retry) {
            const retry = document.createElement("button");
            retry.className = "im-link";
            retry.type = "button";
            retry.textContent = "Retry";
            retry.addEventListener("click", async () => {
                if (!confirm("Retry this import? This may use your AI allowance.")) return;
                retry.disabled = true;
                await retryJobActivityJob(row.job_id, retry);
                retry.disabled = false;
                refresh();
            });
            item.append(retry);
        }
        return item;
    }

    async function refresh() {
        if (loading || home.hidden) return;
        loading = true;
        try {
            const response = await fetch("/api/imports/recent", {cache: "no-store"});
            if (!response.ok) throw new Error();
            const {imports} = await response.json();
            if (!imports.length) history.textContent = "No imports yet. Your latest imports will appear here.";
            else if (JSON.stringify(imports) !== JSON.stringify(recent) || !history.firstElementChild) {
                history.replaceChildren(...imports.map(historyRow));
            }
            recent = imports;
        } catch {
            const retry = document.createElement("button");
            retry.className = "im-link";
            retry.type = "button";
            retry.textContent = "Try again";
            retry.onclick = refresh;
            history.replaceChildren("Couldn’t load recent imports. ", retry);
            recent = [];
        } finally {
            loading = false;
        }
    }

    document.querySelectorAll("[data-import-mode]").forEach(page => {
        if (start(page)) bind(page);
    });
    window.importWorkspace = {
        open(page) {
            if (page === home) return refresh();
            activePage = page;
            page.querySelector("[data-import-destination]")?.append(importCookbookSelector());
            updateButton(page);
        },
        leave(page) {
            if (sheet.open) sheet.close();
            if (selected) releaseFile(page);
            const status = page.querySelector("[data-recipe-media-upload-status-mirror]");
            if (status) {
                status.textContent = "";
                message(page, "");
            }
            activePage = null;
        },
        activityChanged(jobs) {
            // Follow active rows using Job Activity's existing timer, never its admin-wide data.
            if (home.hidden) return;
            if (recent.some(row => jobs.some(job => job.id === row.job_id && job.updated_at !== row.updated_at))) refresh();
        },
    };
})();
