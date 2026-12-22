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

    // Compare contents only when sizes match. Two screenshots can have the same name.
    async function duplicate(files, file) {
        const matches = files.filter(other => other.size === file.size);
        if (!matches.length) return false;
        const bytes = new Uint8Array(await file.arrayBuffer());
        for (const other of matches) {
            const existing = new Uint8Array(await other.arrayBuffer());
            if (bytes.every((value, i) => value === existing[i])) return true;
        }
        return false;
    }

    function setup(box) {
        const form = box.closest("form");
        const input = box.querySelector("input[name]");
        const allowed = input.accept.split(",");
        const drop = box.querySelector(".feedback-drop");
        const list = box.querySelector("[data-files]");
        const clear = box.querySelector("[data-clear]");
        const browse = box.querySelector("[data-browse]");
        const error = box.querySelector(".feedback-file-error");
        const progress = box.querySelector(".feedback-progress");
        const submit = form.querySelector('[type="submit"]');
        const files = [];
        let pending = Promise.resolve();
        let busy = false;
        const total = () => files.reduce((sum, file) => sum + file.size, 0);
        input.hidden = true;
        drop.hidden = false;

        function sync() {
            const count = box.querySelector("[data-count]");
            count.textContent = files.length + " of 10 · " + formatSize(total());
            clear.hidden = !files.length;
            box.querySelector("[data-choose]").textContent = files.length ? "Add more files" : "Browse files";
        }
        function remove(card) {
            const position = Array.from(list.children).indexOf(card);
            const url = card.querySelector("img").getAttribute("src");
            if (url) URL.revokeObjectURL(url);
            card.remove();
            files.splice(position, 1);
            sync();
            error.textContent = "";
        }
        function clearAll() {
            Array.from(list.children).forEach(remove);
            browse.focus({preventScroll: true});
        }
        function append(file) {
            const card = template.content.firstElementChild.cloneNode(true);
            const ext = extension(file);
            const thumbnail = card.querySelector(".feedback-thumbnail");
            const icon = card.querySelector(".feedback-file-icon");
            const name = card.querySelector("b");
            icon.querySelector("span").textContent = ext.toUpperCase();
            name.textContent = name.title = file.name;
            card.querySelector("small").textContent = formatSize(file.size);
            if (imageType.test(ext)) {
                const image = thumbnail.querySelector("img");
                thumbnail.setAttribute("aria-label", "Enlarge " + file.name);
                image.src = URL.createObjectURL(file);
                thumbnail.hidden = false;
                icon.hidden = true;
            }
            const button = card.querySelector("[data-remove]");
            button.setAttribute("aria-label", "Remove " + file.name);
            button.title = "Remove " + file.name;
            button.onclick = () => {
                const next = card.nextElementSibling || card.previousElementSibling;
                remove(card);
                (next?.querySelector("[data-remove]") || browse).focus({preventScroll: true});
            };
            list.append(card);
            files.push(file);
            sync();
        }
        async function add(batch) {
            const errors = [];
            for (const file of batch) {
                let reason;
                try {
                    const ext = extension(file);
                    if (!file.size) reason = "Empty file.";
                    else if (!file.name.includes(".") || !allowed.includes("." + ext)) reason = "Unsupported format.";
                    else if (file.type && file.type !== "application/octet-stream" && formats[ext] && !formats[ext].includes(file.type)) {
                        reason = "File type does not match its extension.";
                    }
                    else if (file.size > 10 * MB) reason = "Exceeds 10 MB.";
                    else if (files.length >= 10) reason = "You can attach up to 10 files.";
                    else if (total() + file.size > 50 * MB) reason = "Exceeds the 50 MB total.";
                    else if (await duplicate(files, file)) reason = "Already attached.";
                    else append(file);
                } catch {
                    reason = "Could not read this file.";
                }
                if (reason) errors.push(file.name + " — " + reason);
            }
            error.textContent = errors.join("\n");
        }
        function enqueue(batch) {
            if (busy || !batch.length) return;
            const incoming = Array.from(batch);
            pending = pending.then(() => add(incoming));
        }
        pickers.set(form, enqueue);
        clear.onclick = clearAll;
        browse.onclick = () => input.click();
        box.querySelectorAll("[data-pick]").forEach(button => {
            button.onclick = () => box.querySelector("[data-" + button.dataset.pick + "]").click();
        });
        box.querySelectorAll("input").forEach(field => {
            field.onchange = () => {
                enqueue(field.files);
                field.value = "";
            };
        });
        for (const type of ["dragover", "dragleave", "drop"]) {
            box.addEventListener(type, event => {
                event.preventDefault();
                drop.classList.toggle("dragging", type === "dragover");
                if (type === "drop") enqueue(event.dataTransfer.files);
            });
        }

        // Keep the live form and its File objects until the server confirms the save.
        form.addEventListener("submit", async event => {
            event.preventDefault();
            if (busy) return;
            busy = true;
            form.setAttribute("aria-busy", "true");
            submit.disabled = true;
            await pending;
            const data = new FormData(form);
            data.delete(input.name);
            files.forEach(file => data.append(input.name, file));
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
            request.open("POST", form.action);
            request.setRequestHeader("X-Requested-With", "XMLHttpRequest");
            request.responseType = "json";
            request.upload.onprogress = event => {
                if (!event.lengthComputable || !files.length) return;
                meter.value = Math.round(event.loaded * 100 / event.total);
                status.textContent = meter.value < 100 ? "Uploading " + meter.value + "%" : "Saving…";
            };
            request.onloadend = () => {
                const response = request.response;
                if (request.status === 200 && response?.ok && response.redirect) {
                    form.reset();
                    clearAll();
                    history.replaceState(null, "", response.redirect);
                    location.reload();
                    return;
                }
                busy = false;
                controls.forEach(control => { control.disabled = false; });
                submit.disabled = false;
                form.removeAttribute("aria-busy");
                progress.hidden = true;
                error.textContent = response?.errors?.join("\n") || (request.status === 413
                    ? "Attachments exceed 50 MB combined." : "Could not save. Check your connection and try again.");
                error.scrollIntoView({block: "nearest"});
            };
            request.send(data);
        });
    }
    support.querySelectorAll("[data-file-picker]").forEach(setup);
    document.addEventListener("paste", event => {
        if (event.defaultPrevented || viewer.open || !support.getClientRects().length) return;
        const form = event.target.closest?.("form")
            || event.target.closest?.("[data-feedback-ticket]")?.querySelector("form:has([data-file-picker])")
            || (event.target === document.body || support.contains(event.target) ? support.querySelector("#feedbackForm") : null);
        const enqueue = pickers.get(form);
        const images = Array.from(event.clipboardData?.files || []).filter(file => file.type.startsWith("image/"));
        if (!enqueue || !images.length) return;
        event.preventDefault();
        enqueue(images);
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
