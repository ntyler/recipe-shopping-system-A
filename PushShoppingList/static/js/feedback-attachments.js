(() => {
    "use strict";
    const support = document.getElementById("feedbackSupportSection");
    const viewer = document.getElementById("feedbackImageViewer");
    const template = document.getElementById("feedbackFileCard");
    if (!support || !viewer || !template) return;

    const formats = JSON.parse(template.dataset.formats);
    const MB = 1024 * 1024;
    const imageType = /^(png|jpe?g|gif|webp|hei[cf])$/;
    const formatSize = bytes => bytes >= MB ? (bytes / MB).toFixed(1) + " MB"
        : bytes >= 1024 ? Math.ceil(bytes / 1024) + " KB" : bytes + " B";
    const extension = file => file.name.split(".").pop().toLowerCase();
    const pickers = new WeakMap();

    const readDelays = [0, 150, 450];
    const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
    const checking = item => ["reading", "validating"].includes(item.state);
    const blocked = item => ["unreadable", "empty", "invalid"].includes(item.state);

    function reportedSize(file) {
        try {
            return file.size;
        } catch {
            return null;
        }
    }

    function diagnose(item, stage, attempt, bytes, category) {
        if (!template.hasAttribute("data-debug")) return;
        // Never print a File, filename, path, contents or raw browser error.
        const type = item.source.type;
        console.debug("Feedback attachment", {
            method: item.method, stage, attempt, reportedBytes: item.reported,
            readBytes: bytes, mime: formats[item.ext]?.includes(type) ? type : "other",
            category
        });
    }

    // A stalled provider must not hold up the entire picker after removal.
    async function readOnce(item) {
        let timer;
        try {
            const stop = new Promise((resolve, reject) => {
                item.cancel = () => reject(new DOMException("", "AbortError"));
                timer = setTimeout(() => reject(new DOMException("", "TimeoutError")), 15000);
            });
            return await Promise.race([item.source.arrayBuffer(), stop]);
        } finally {
            clearTimeout(timer);
            item.cancel = null;
        }
    }

    async function readFile(item, active) {
        let onlyEmpty = true;
        for (const [index, delay] of readDelays.entries()) {
            if (delay) await wait(delay);
            if (!active()) return null;
            try {
                const data = await readOnce(item);
                if (!active()) return null;
                const size = data.byteLength;
                if (!item.reported) item.reported = reportedSize(item.source);
                diagnose(item, "read", index + 1, size, size ? "read" : "zero");
                // The initial size can be unavailable. Never accept a partial read.
                if (size && (!item.reported || size === item.reported)) return data;
                if (item.reported !== 0 || size) onlyEmpty = false;
            } catch (error) {
                if (!active()) return null;
                onlyEmpty = false;
                const category = ["NotReadableError", "NotFoundError", "AbortError", "TimeoutError",
                    "SecurityError", "NotAllowedError"].includes(error.name) ? error.name : "ReadError";
                diagnose(item, "read", index + 1, null, category);
                if (["SecurityError", "NotAllowedError"].includes(category)) break;
            }
        }
        return onlyEmpty ? "empty" : "unreadable";
    }

    // Compare against verified snapshots, never the original disk handles.
    async function duplicate(ready, data) {
        const bytes = new Uint8Array(data);
        for (const other of ready) {
            if (other.file.size !== bytes.length) continue;
            const existing = new Uint8Array(await other.file.arrayBuffer());
            let i = 0;
            while (i < bytes.length && bytes[i] === existing[i]) i++;
            if (i === bytes.length) return other;
        }
        return null;
    }

    function setup(box) {
        const form = box.closest("form");
        if (pickers.has(form)) return;
        const input = box.querySelector("input[name]");
        const compact = box.classList.contains("desk-compact");
        const editor = form.querySelector("textarea");
        const allowed = input.accept.split(",");
        const drop = box.querySelector(".feedback-drop");
        const list = box.querySelector("[data-files]");
        const clear = box.querySelector("[data-clear]");
        const browse = box.querySelector("[data-browse]");
        const error = box.querySelector(".feedback-file-error");
        const guide = box.querySelector(".feedback-file-guide");
        const progress = box.querySelector(".feedback-progress");
        const submit = form.querySelector('[type="submit"]');
        const items = new Set();
        const ready = () => Array.from(items).filter(item => item.file);
        const total = files => files.reduce((sum, item) => sum + item.file.size, 0);
        let pending = Promise.resolve();
        let busy = false;
        input.hidden = true;
        drop.hidden = false;

        function sync() {
            const files = ready();
            const count = box.querySelector("[data-count]");
            count.textContent = files.length + " of 10 · " + formatSize(total(files));
            const summary = form.querySelector("[data-attachment-summary]");
            if (summary) summary.textContent = files.length + (files.length === 1 ? " file" : " files") + " · " + formatSize(total(files));
            clear.hidden = !items.size;
            box.classList.toggle("has-files", Boolean(items.size));
            box.querySelector("[data-choose]").textContent = items.size ? "Add more files" :
                compact ? "Attach files" : "Browse files";
            const processing = Array.from(items).some(checking);
            const failed = Array.from(items).some(blocked);
            guide.textContent = processing ? "Checking attachments…" : failed
                ? "Resolve or remove the highlighted files before submitting." : "";
            guide.hidden = !guide.textContent;
            submit.disabled = busy || processing || failed || (compact && !files.length && !editor.value.trim());
        }

        function state(item, value, message, retryable = false) {
            item.state = item.card.dataset.state = value;
            item.card.querySelector("small").textContent = message;
            const actions = item.card.querySelector(".feedback-file-actions");
            actions.hidden = !blocked(item);
            actions.querySelector("[data-retry]").hidden = value === "invalid" && !retryable;
            const remove = item.card.querySelector("[data-remove]");
            const label = (value === "duplicate" ? "Dismiss " : "Remove ") + item.source.name;
            remove.setAttribute("aria-label", label);
            remove.title = label;
            sync();
        }

        function discard(item) {
            items.delete(item);
            item.cancel?.();
            if (item.url) URL.revokeObjectURL(item.url);
            item.card.remove();
            for (const other of items) {
                if (other.match === item) discard(other);
            }
        }

        function clearAll() {
            items.forEach(discard);
            box.querySelectorAll('input[type="file"]').forEach(field => { field.value = ""; });
            error.textContent = "";
            sync();
            browse.focus({preventScroll: true});
        }

        function accept(item, data) {
            const {name, type, lastModified} = item.source;
            // Preview and upload the exact bytes we checked, even if the input is
            // reused or a cloud-backed original becomes unavailable later.
            item.file = new File([data], name, {type, lastModified});
            item.source = item.file;
            if (imageType.test(item.ext)) {
                const thumbnail = item.card.querySelector(".feedback-thumbnail");
                thumbnail.setAttribute("aria-label", "Enlarge " + name);
                item.url = URL.createObjectURL(item.file);
                thumbnail.querySelector("img").src = item.url;
                thumbnail.hidden = false;
                item.card.querySelector(".feedback-file-icon").hidden = true;
            }
            state(item, "ready", formatSize(item.file.size) + " · Ready");
        }

        async function check(item) {
            if (!items.has(item)) return;
            const {source, ext} = item;
            const invalid = (message, retryable) => state(item, "invalid", message, retryable);
            if (!source.name.includes(".") || !allowed.includes("." + ext)) {
                return invalid("Unsupported file type. Choose a supported format.");
            }
            if (source.type && source.type !== "application/octet-stream" && formats[ext] && !formats[ext].includes(source.type)) {
                return invalid("File type does not match its extension.");
            }
            const tooLarge = "This file exceeds the 10 MB limit.";
            if (item.reported > 10 * MB) return invalid(tooLarge);
            const data = await readFile(item, () => items.has(item));
            if (!items.has(item)) return;
            if (data === "empty") {
                return state(item, "empty", "No data after three reads. Check the downloaded file or choose another.");
            }
            if (data === "unreadable") {
                return state(item, "unreadable", "Unable to read this file. Check that it’s downloaded and try again.");
            }
            if (data.byteLength > 10 * MB) return invalid(tooLarge);
            state(item, "validating", "Validating…");
            const match = await duplicate(ready(), data);
            if (!items.has(item)) return;
            if (items.has(match)) {
                item.match = match;
                return state(item, "duplicate", "Already attached as " + match.file.name);
            }
            const files = ready();
            if (files.length >= 10) return invalid("You can attach up to 10 files. Remove another file and retry.", true);
            if (total(files) + data.byteLength > 50 * MB) return invalid("This would exceed the 50 MB combined limit. Remove another file and retry.", true);
            accept(item, data);
        }

        function queue(item) {
            error.textContent = "";
            item.reported = reportedSize(item.source);
            state(item, "reading", "Reading…");
            // Serialize acceptance so rapid batches share limits and duplicate checks.
            pending = pending.then(() => check(item)).catch(() => {
                if (items.has(item)) state(item, "unreadable", "Unable to check this file. Try again or choose another.");
            });
        }

        function add(source, method) {
            const card = template.content.firstElementChild.cloneNode(true);
            const item = {source, method, card, ext: extension(source)};
            const name = card.querySelector("b");
            name.textContent = name.title = source.name;
            card.querySelector(".feedback-file-icon span").textContent = item.ext.slice(0, 4).toUpperCase();
            card.querySelector("[data-remove]").onclick = () => {
                const next = card.nextElementSibling || card.previousElementSibling;
                discard(item);
                error.textContent = "";
                sync();
                (next?.isConnected ? next.querySelector("[data-remove]") : browse).focus({preventScroll: true});
            };
            const retry = card.querySelector("[data-retry]");
            retry.setAttribute("aria-label", "Retry " + source.name);
            retry.onclick = () => {
                card.querySelector("[data-remove]").focus({preventScroll: true});
                queue(item);
            };
            const replace = card.querySelector("[data-reselect]");
            replace.setAttribute("aria-label", "Choose again for " + source.name);
            replace.onclick = () => {
                const picker = document.createElement("input");
                picker.type = "file";
                picker.accept = input.accept;
                picker.onchange = () => {
                    if (!picker.files.length || busy || !items.has(item)) return;
                    discard(item);
                    add(picker.files[0], "reselect");
                    browse.focus({preventScroll: true});
                };
                picker.click();
            };
            items.add(item);
            list.append(card);
            queue(item);
        }

        function enqueue(batch, method) {
            if (busy) return;
            // FileList and drop/clipboard data stores are tied to the event.
            for (const file of Array.from(batch)) add(file, method);
        }
        pickers.set(form, enqueue);
        if (compact) {
            editor.addEventListener("input", sync);
            sync();
        }
        clear.onclick = clearAll;
        browse.onclick = () => input.click();
        box.querySelectorAll("[data-pick]").forEach(button => {
            button.onclick = () => box.querySelector("[data-" + button.dataset.pick + "]").click();
        });
        box.querySelectorAll("input").forEach(field => {
            // Allow choosing the same file again without clearing a fresh selection.
            field.onclick = () => { field.value = ""; };
            field.onchange = () => enqueue(field.files, field.hasAttribute("data-camera") ? "camera" :
                field.hasAttribute("data-photos") ? "photos" : "browse");
        });
        // Keep the live form and its File objects until the server confirms the save.
        form.addEventListener("submit", event => {
            event.preventDefault();
            if (busy || submit.disabled || Array.from(items).some(item => checking(item) || blocked(item))) return;
            const files = ready();
            busy = true;
            const submitLabel = submit.textContent;
            if (!compact) submit.textContent = "Submitting…";
            form.setAttribute("aria-busy", "true");
            submit.disabled = true;
            const data = new FormData(form);
            data.delete(input.name);
            files.forEach(item => {
                state(item, "uploading", formatSize(item.file.size) + " · Uploading…");
                data.append(input.name, item.file);
            });
            const request = new XMLHttpRequest();
            const meter = progress.querySelector("progress");
            const status = progress.querySelector("span");
            const controls = Array.from(form.querySelectorAll("input, select, textarea, button"))
                .filter(control => !control.disabled);
            controls.forEach(control => { control.disabled = true; });
            error.textContent = "";
            progress.hidden = false;
            meter.removeAttribute("value");
            status.textContent = files.length ? "Uploading…" : "Submitting…";
            request.open("POST", form.getAttribute("action"));
            request.setRequestHeader("X-Requested-With", "XMLHttpRequest");
            request.setRequestHeader("X-Feedback-Workspace", "tickets");
            request.responseType = "json";
            request.upload.onprogress = event => {
                if (!event.lengthComputable || !files.length) return;
                meter.value = Math.round(event.loaded * 100 / event.total);
                status.textContent = meter.value < 100 ? "Uploading " + meter.value + "%" : "Saving…";
            };
            request.onloadend = () => {
                const response = request.response;
                busy = false;
                if (!compact) submit.textContent = submitLabel;
                controls.forEach(control => { control.disabled = false; });
                form.removeAttribute("aria-busy");
                progress.hidden = true;
                if (request.status === 200 && response?.ok) {
                    form.reset();
                    clearAll();
                    form.dispatchEvent(new CustomEvent("ticket-saved", {bubbles: true, detail: response}));
                    return;
                }
                const issues = response?.file_errors || {};
                const rejected = Object.keys(issues).length > 0;
                files.forEach((item, index) => {
                    if (issues[index]) {
                        item.file = null;
                        state(item, "invalid", issues[index]);
                    } else if (rejected) {
                        state(item, "ready", formatSize(item.file.size) + " · Ready");
                    } else {
                        state(item, "failed", formatSize(item.file.size) + " · Upload failed");
                    }
                });
                sync();
                if (!rejected) {
                    error.textContent = response?.errors?.join("\n") || (request.status === 413
                        ? "Attachments exceed 50 MB combined." : "Could not save. Check your connection and submit again.");
                }
                (rejected ? guide : error).scrollIntoView({block: "nearest"});
            };
            request.send(data);
        });
    }
    support.querySelectorAll("[data-file-picker]").forEach(setup);
    support.addEventListener("ticket-mounted", event => {
        event.target.querySelectorAll("[data-file-picker]").forEach(setup);
    });
    for (const type of ["dragover", "dragleave", "drop"]) {
        support.addEventListener(type, event => {
            const form = event.target.closest(".desk-ticket")?.querySelector("[data-compose]:not([hidden])")
                || event.target.closest("[data-file-picker]")?.closest("form");
            const enqueue = pickers.get(form);
            if (!enqueue) return;
            event.preventDefault();
            form.querySelector(".feedback-drop").classList.toggle("dragging", type === "dragover");
            if (type === "drop") enqueue(event.dataTransfer.files, "drop");
        });
    }
    document.addEventListener("paste", event => {
        if (event.defaultPrevented || viewer.open || !support.getClientRects().length) return;
        const form = event.target.closest?.("form")
            || (event.target === document.body || support.contains(event.target)
                ? support.querySelector('[data-compose]:not([hidden])') || support.querySelector("#feedbackForm:not([hidden])")
                : null);
        const enqueue = pickers.get(form);
        const images = Array.from(event.clipboardData?.files || []).filter(file => file.type.startsWith("image/"));
        if (!enqueue || !images.length || !form.getClientRects().length) return;
        event.preventDefault();
        enqueue(images, "paste");
    });

    // Some browsers can't decode HEIC locally. Keep the file and its download available.
    support.addEventListener("error", event => {
        const button = event.target.closest?.(".feedback-thumbnail");
        if (!button) return;
        button.hidden = true;
        button.nextElementSibling.hidden = false;
        button.closest(".feedback-file").querySelector("small").textContent += " · No preview";
    }, true);

    let gallery = [], index = 0, trigger, startX;
    const photo = viewer.querySelector("img");
    function show(step) {
        index = (index + step + gallery.length) % gallery.length;
        const button = gallery[index];
        const name = button.closest(".feedback-file").querySelector("b").textContent;
        viewer.querySelector("strong").textContent = photo.alt = name;
        photo.src = button.dataset.full || button.querySelector("img").src;
        viewer.querySelector("footer span").textContent = (index + 1) + " of " + gallery.length;
        viewer.querySelectorAll("[data-step]").forEach(button => { button.hidden = gallery.length < 2; });
    }
    support.addEventListener("click", event => {
        const button = event.target.closest(".feedback-thumbnail");
        if (!button) return;
        trigger = button;
        gallery = Array.from(button.closest(".feedback-file-list").querySelectorAll(".feedback-thumbnail:not([hidden])"));
        index = gallery.indexOf(button);
        show(0);
        viewer.showModal();
    });
    viewer.querySelector("[data-close]").onclick = () => viewer.close();
    viewer.querySelectorAll("[data-step]").forEach(button => {
        button.onclick = () => show(Number(button.dataset.step));
    });
    viewer.onkeydown = event => {
        if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
            event.preventDefault();
            show(event.key === "ArrowRight" ? 1 : -1);
        }
    };
    photo.addEventListener("touchstart", event => {
        startX = event.touches.length === 1 ? event.touches[0].clientX : null;
    }, {passive: true});
    photo.addEventListener("touchend", event => {
        if (startX === null) return;
        const delta = event.changedTouches[0].clientX - startX;
        if (Math.abs(delta) > 55) show(delta < 0 ? 1 : -1);
        startX = null;
    });
    viewer.onclose = () => {
        photo.removeAttribute("src");
        gallery = [];
        trigger?.focus({preventScroll: true});
    };
})();
