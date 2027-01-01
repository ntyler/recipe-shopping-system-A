// A saved upload overrides both built-in artwork and automatic website discovery.
(() => {
    const template = document.querySelector("template[data-store-logos]").content;
    const images = new Map(Array.from(template.querySelectorAll("img"), img => [img.dataset.brand, img]));
    const storefront = template.querySelector("svg");
    const viewer = document.body.dataset.userId;
    const endpoint = "/api/stores/logos";
    const query = viewer ? "?viewer_user_id=" + encodeURIComponent(viewer) : "";
    const pasteShortcut = /Mac|iPhone|iPad|iPod/.test(navigator.platform) ? "⌘V" : "Ctrl+V";
    const fittedLogos = new Map();
    let savedCrops = new Map();
    let historyCounts = new Map();
    let backgroundRemoval = new Map();
    let catalog, loading;

    const historyUrl = key => "/api/stores/" + encodeURIComponent(key) + "/logo-history";

    function versionMark(key, version, remove = version.remove) {
        const mark = document.createElement("store-logo");
        mark.version = version;
        mark.previewRemoval = remove;
        mark.setAttribute("brand", key);
        return mark;
    }

    customElements.define("store-logo", class extends HTMLElement {
        static observedAttributes = ["brand"];

        static hasBuiltin(key) {
            return images.has(key);
        }

        static setCatalog(data) {
            if (!data?.logos) return;
            catalog = new Map(Object.entries(data.logos));
            savedCrops = new Map(Object.entries(data.logo_crops || {}));
            historyCounts = new Map(Object.entries(data.logo_history_counts || {}));
            backgroundRemoval = new Map(Object.entries(data.logo_background_removal || {}));
            document.querySelectorAll("store-logo").forEach(mark => {
                if (mark.ref !== catalog.get(mark.key) || mark.removal !== mark.removeBackground) mark.render();
            });
            document.querySelectorAll("store-logo-picker:not([hidden])").forEach(picker => picker.syncSettings());
        }

        get key() {
            return (this.getAttribute("brand") || "").trim().toLowerCase();
        }

        get removeBackground() {
            return this.previewRemoval ?? (backgroundRemoval.get(this.key) !== false);
        }

        connectedCallback() {
            this.setAttribute("aria-hidden", "true");
            if (!this.firstElementChild || this.ref !== catalog?.get(this.key) || this.removal !== this.removeBackground) this.render();
        }

        attributeChangedCallback() {
            if (this.isConnected || this.firstElementChild) this.render();
        }

        render() {
            const key = this.key;
            const builtin = images.get(key);
            this.ref = catalog?.get(key);
            const remove = this.removal = this.removeBackground;
            this.toggleAttribute("keep-background", !remove);
            if (builtin) {
                const image = builtin.cloneNode();
                image.addEventListener("error", () => image.replaceWith(storefront.cloneNode(true)), {once: true});
                this.replaceChildren(image);
            } else this.replaceChildren(storefront.cloneNode(true));
            if (!key || this.hasAttribute("default-only")) return;
            if (this.version) {
                const {kind, cropped, id} = this.version;
                if (kind === "builtin" && !cropped) return;
                const image = new Image();
                image.alt = "";
                image.dataset.brand = "custom";
                image.onload = () => this.replaceChildren(fitSavedLogo(image, (cropped ? "upload-" : "") + id, remove));
                image.onerror = () => this.dispatchEvent(new Event("unavailable"));
                image.src = historyUrl(key) + "/" + encodeURIComponent(id) + query;
                this.replaceChildren(storefront.cloneNode(true));
                return;
            }
            // Direct links to Shopping Lists and other workspaces may not load the store directory.
            if (!catalog && !loading) {
                loading = fetch(endpoint + query, {cache: "no-store"})
                    .then(response => response.ok && response.json())
                    .then(data => { if (!catalog) this.constructor.setCatalog(data); })
                    .catch(() => { /* Keep the storefront when offline. */ })
                    .finally(() => { loading = null; });
            }
            const ref = this.ref;
            if (!ref) return;
            const image = new Image();
            image.alt = "";
            image.dataset.brand = "custom";
            image.onload = () => {
                if (this.key !== key || catalog?.get(key) !== ref || this.removeBackground !== remove) return;
                image.onload = null;
                this.replaceChildren(fitSavedLogo(image, ref, remove));
            };
            image.src = endpoint + "/" + encodeURIComponent(ref) + query;
        }
    });

    // Keep saved files unchanged. Cache only the display version and retain manual framing.
    function fitSavedLogo(image, ref, remove) {
        const cacheKey = ref + ":" + remove;
        if (!fittedLogos.has(cacheKey)) {
            const manual = ref.startsWith("upload-") && image.naturalWidth === 256 && image.naturalHeight === 150;
            const {canvas, tone} = prepareLogo(image, manual, remove);
            if (fittedLogos.size >= 64) fittedLogos.delete(fittedLogos.keys().next().value);
            fittedLogos.set(cacheKey, {url: canvas?.toDataURL(), tone});
        }
        const {url, tone} = fittedLogos.get(cacheKey);
        const display = url ? image.cloneNode() : image;
        if (url) display.srcset = url;
        if (tone) display.dataset.logoTone = tone;
        return display;
    }

    // Flood only near-white paper reachable from an outer edge. Enclosed white
    // details stay opaque. A sparse edge is more likely lettering than a backdrop.
    function clearWhitePaper(pixels, stride, {left, top, width, height}) {
        const right = left + width - 1, bottom = top + height - 1;
        const queue = new Uint32Array(width * height);
        let count = 0;
        function visit(index) {
            const i = index * 4;
            if (!pixels[i + 3] || Math.min(pixels[i], pixels[i + 1], pixels[i + 2]) < 245) return;
            pixels[i + 3] = 0;
            queue[count++] = index;
        }
        for (let x = left; x <= right; x++) {
            visit(top * stride + x);
            visit(bottom * stride + x);
        }
        for (let y = top + 1; y < bottom; y++) {
            visit(y * stride + left);
            visit(y * stride + right);
        }
        // A tightly trimmed badge may have only four small patches left at the corners.
        const corners = [top * stride + left, top * stride + right, bottom * stride + left, bottom * stride + right];
        if (count < (width + height - 2) * 0.4 && corners.filter(i => !pixels[i * 4 + 3]).length < 2) return false;
        for (let n = 0; n < count; n++) {
            const index = queue[n], x = index % stride;
            if (x > left) visit(index - 1);
            if (x < right) visit(index + 1);
            if (index >= (top + 1) * stride) visit(index - stride);
            if (index < bottom * stride) visit(index + stride);
        }
        if (count >= width * height) return false;

        // Undo the white matte on antialiased boundary pixels only when the
        // color matches a blend of the adjacent artwork and white.
        function soften(index, step) {
            const i = index * 4, inner = (index + step) * 4;
            if (pixels[i + 3] !== 255 || pixels[inner + 3] !== 255) return;
            const strength = 255 - Math.min(pixels[i], pixels[i + 1], pixels[i + 2]);
            const solid = 255 - Math.min(pixels[inner], pixels[inner + 1], pixels[inner + 2]);
            if (solid < 70 || solid - strength < 10 || !strength) return;
            const coverage = strength / solid;
            for (let c = 0; c < 3; c++) {
                const expected = 255 - (255 - pixels[inner + c]) * coverage;
                if (Math.abs(expected - pixels[i + c]) > 12) return;
            }
            for (let c = 0; c < 3; c++) pixels[i + c] = pixels[inner + c];
            pixels[i + 3] = Math.round(255 * coverage);
        }
        for (let y = top; y <= bottom; y++) {
            for (let x = left; x <= right; x++) {
                const index = y * stride + x;
                if (!pixels[index * 4 + 3]) continue;
                if (x < right && (x === left || !pixels[(index - 1) * 4 + 3])) soften(index, 1);
                if (x > left && (x === right || !pixels[(index + 1) * 4 + 3])) soften(index, -1);
                if (y < bottom && (y === top || !pixels[(index - stride) * 4 + 3])) soften(index, stride);
                if (y > top && (y === bottom || !pixels[(index + stride) * 4 + 3])) soften(index, -stride);
            }
        }
        return true;
    }

    // Work on a bounded copy, including for pasted images that have not been saved.
    function prepareLogo(image, keepFrame, remove, limit = 768) {
        const canvas = document.createElement("canvas");
        const scale = Math.min(1, limit / Math.max(image.naturalWidth, image.naturalHeight));
        const w = canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
        const h = canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
        const ctx = canvas.getContext("2d", {willReadFrequently: true});
        ctx.drawImage(image, 0, 0, w, h);
        const data = ctx.getImageData(0, 0, w, h);
        const pixels = data.data;
        function bounds(whitePaper) {
            let left = w, top = h, right = 0, bottom = 0;
            for (let y = 0; y < h; y++) {
                for (let x = 0; x < w; x++) {
                    const i = 4 * (y * w + x);
                    if (pixels[i + 3] <= 8) continue;
                    if (whitePaper && Math.min(pixels[i], pixels[i + 1], pixels[i + 2]) >= 248) continue;
                    left = Math.min(left, x);
                    top = Math.min(top, y);
                    right = Math.max(right, x + 1);
                    bottom = Math.max(bottom, y + 1);
                }
            }
            return {left, top, width: right - left, height: bottom - top};
        }
        let box = bounds(false);
        if (box.width < 1 || box.height < 1) return {};
        const visible = ctx.getImageData(box.left, box.top, box.width, box.height);
        let cleared = false;
        // Respect existing transparency, including white marks drawn on clear pixels.
        if (!visible.data.some((value, i) => i % 4 === 3 && value < 248)) {
            const ink = bounds(true);
            if (ink.width >= 2 && ink.height >= 2) {
                cleared = remove && clearWhitePaper(pixels, w, box);
                if (cleared) ctx.putImageData(data, 0, 0);
                box = ink;
            }
        }
        if (!keepFrame && (box.width !== w || box.height !== h)) {
            const cropped = ctx.getImageData(box.left, box.top, box.width, box.height);
            canvas.width = box.width;
            canvas.height = box.height;
            ctx.putImageData(cropped, 0, 0);
        } else if (!cleared) {
            return {tone: logoTone(visible.data)};
        }
        return {canvas, tone: logoTone(ctx.getImageData(0, 0, canvas.width, canvas.height).data)};
    }

    // Contrast adjustments are for monochrome marks only and never change saved colors.
    function logoTone(pixels) {
        let ink = 0, dark = 0, light = 0, clear = false;
        for (let i = 0; i < pixels.length; i += 4) {
            if (pixels[i + 3] < 128) { clear = true; continue; }
            const high = Math.max(pixels[i], pixels[i + 1], pixels[i + 2]);
            const low = Math.min(pixels[i], pixels[i + 1], pixels[i + 2]);
            ink++;
            if (high - low > 25) return;
            if (high < 120) dark++;
            if (low > 220) light++;
        }
        if (clear && dark > ink * .65) return "dark";
        if (clear && light > ink * .8) return "light";
    }

    // The 88 × 58 card has roughly 78 × 48 pixels inside its border and logo padding.
    // Draw in output pixels so the viewport, card preview and exported PNG use the same crop.
    function editCrop(source, onApply) {
        const dialog = document.querySelector("template[data-logo-crop-editor]").content.firstElementChild.cloneNode(true);
        const find = selector => dialog.querySelector(selector);
        const canvas = find(".logo-crop-frame canvas");
        const result = find(".logo-crop-result canvas").getContext("2d");
        const ctx = canvas.getContext("2d");
        const slider = find("input");
        const apply = find("[data-crop-apply]");
        const {image} = source;
        const artwork = source.artwork || image;
        if (source.tone) dialog.dataset.logoTone = source.tone;
        const {width, height} = canvas;
        const fit = Math.min(width / image.naturalWidth, height / image.naturalHeight);
        let {zoom, x, y} = source;
        let drag;
        ctx.imageSmoothingQuality = "high";

        function paint(context, picture) {
            const w = image.naturalWidth * fit * zoom / 100;
            const h = image.naturalHeight * fit * zoom / 100;
            const limitX = Math.abs(width - w) / 2;
            const limitY = Math.abs(height - h) / 2;
            x = Math.max(-limitX, Math.min(limitX, x));
            y = Math.max(-limitY, Math.min(limitY, y));
            context.clearRect(0, 0, width, height);
            if (source.background) {
                context.fillStyle = source.background;
                context.fillRect(0, 0, width, height);
            }
            // Fractional edges give opaque paper a translucent border, which
            // would make it look like intentional transparency after saving.
            const left = Math.round((width - w) / 2 + x);
            const top = Math.round((height - h) / 2 + y);
            context.drawImage(picture, left, top, Math.max(1, Math.round(w)), Math.max(1, Math.round(h)));
        }

        function draw() {
            find("[role=alert]").textContent = "";
            paint(ctx, artwork);
            result.clearRect(0, 0, width, height);
            result.drawImage(canvas, 0, 0);
        }

        function setZoom(value) {
            slider.value = value;
            const next = slider.valueAsNumber;
            x *= next / zoom;
            y *= next / zoom;
            zoom = next;
            find("output").value = zoom + "%";
            slider.setAttribute("aria-valuetext", zoom + "%");
            find("[data-zoom-out]").disabled = zoom === Number(slider.min);
            find("[data-zoom-in]").disabled = zoom === Number(slider.max);
            draw();
        }
        slider.oninput = () => setZoom(slider.valueAsNumber);
        find("[data-zoom-out]").onclick = () => setZoom(zoom - 10);
        find("[data-zoom-in]").onclick = () => setZoom(zoom + 10);
        find("[data-crop-reset]").onclick = () => {
            x = y = 0;
            setZoom(100);
        };
        canvas.onpointerdown = event => {
            if (!event.isPrimary || event.button !== 0) return;
            canvas.setPointerCapture(event.pointerId);
            drag = {id: event.pointerId, left: event.clientX, top: event.clientY, x, y};
        };
        canvas.onpointermove = event => {
            if (drag?.id !== event.pointerId) return;
            const rect = canvas.getBoundingClientRect();
            x = drag.x + (event.clientX - drag.left) * width / rect.width;
            y = drag.y + (event.clientY - drag.top) * height / rect.height;
            draw();
        };
        canvas.onlostpointercapture = () => { drag = null; };
        canvas.onkeydown = event => {
            const step = event.shiftKey ? 10 : 1;
            switch (event.key) {
                case "ArrowLeft": x -= step; break;
                case "ArrowRight": x += step; break;
                case "ArrowUp": y -= step; break;
                case "ArrowDown": y += step; break;
                default: return;
            }
            event.preventDefault();
            event.stopPropagation();
            draw();
        };

        dialog.onkeydown = event => {
            if (event.key === "Escape") event.stopPropagation();
        };
        find("[data-crop-cancel]").onclick = () => dialog.close();
        dialog.onclose = () => dialog.remove();
        apply.onclick = () => {
            const pixels = ctx.getImageData(0, 0, width, height).data;
            if (!pixels.some((value, i) => i % 4 === 3 && value)) {
                find("[role=alert]").textContent = "This crop is empty. Move the logo or zoom out.";
                return;
            }
            const draft = {...source, x, y, zoom};
            apply.disabled = true;
            // Export the original pixels in the chosen frame. Background removal
            // is a display preference and must still be reversible after saving.
            const output = canvas.cloneNode();
            const outputContext = output.getContext("2d");
            outputContext.imageSmoothingQuality = "high";
            paint(outputContext, image);
            output.toBlob(blob => {
                if (!dialog.open) return;
                if (!blob) {
                    find("[role=alert]").textContent = "Couldn’t create this crop. Try again.";
                    apply.disabled = false;
                    return;
                }
                dialog.close();
                onApply(new File([blob], "store-logo.png", {type: "image/png"}), draft);
            }, "image/png");
        };
        setZoom(zoom);
        document.body.append(dialog);
        dialog.showModal();
        canvas.focus({preventScroll:true});
        return dialog;
    }

    customElements.define("store-logo-picker", class extends HTMLElement {
        open(key = this.getAttribute("brand")) {
            this.close();
            this.key = key || "";
            this.append(document.querySelector("template[data-store-logo-picker]").content.cloneNode(true));
            this.file = this.querySelector("[name=store_logo]");
            this.reset = this.querySelector("[name=reset_logo]");
            this.removalField = this.querySelector("[name=remove_logo_background]");
            this.removalSwitch = this.querySelector("[data-remove-logo-background]");
            this.removalField.value = backgroundRemoval.get(this.key) === false ? "0" : "1";
            this.removalSwitch.onclick = () => {
                if (this.version) {
                    this.show(false, null, null, {...this.version, remove: !this.version.remove});
                    return;
                }
                this.removalField.disabled = false;
                this.removalField.value = this.removalField.value === "1" ? "0" : "1";
                this.show(Boolean(this.reset.value), this.cropDraft, this.restoring);
            };
            this.choose = this.querySelector("[data-choose-logo]");
            this.undo = this.querySelector("[data-reset-logo]");
            this.preview = this.querySelector(".store-logo-preview");
            this.hint = this.querySelector("small");
            this.querySelector("[data-paste-shortcut]").textContent = pasteShortcut;
            this.choose.onclick = () => this.file.click();
            this.querySelector("[data-paste-logo]").onclick = () => this.pasteLogo();
            this.crop = this.querySelector("[data-crop-logo]");
            this.restore = this.querySelector("[data-restore-logo]");
            this.historyButton = this.querySelector("[data-logo-history]");
            this.historyButton.onclick = () => this.openHistory();
            this.crop.onclick = () => this.cropLogo();
            this.restore.onclick = () => this.cropLogo(true);
            this.file.onchange = () => this.show();
            this.undo.onclick = () => {
                if (this.cropDraft?.file) return this.selectFiles([this.cropDraft.file]);
                const restoreDefault = !this.reset.value && !this.file.files.length && !this.restoring && !this.version;
                this.file.value = "";
                this.show(restoreDefault);
            };
            this.hidden = false;
            this.bindTransfers();
            this.show();
        }

        syncSettings() {
            const value = backgroundRemoval.get(this.key) === false ? "0" : "1";
            if (this.removalField.disabled && this.removalField.value !== value) {
                this.removalField.value = value;
                this.show(Boolean(this.reset.value), this.cropDraft, this.restoring, this.version);
            } else this.updateButtons();
        }

        async openHistory() {
            const dialog = document.querySelector("template[data-logo-history-dialog]").content.firstElementChild.cloneNode(true);
            const find = selector => dialog.querySelector(selector);
            const title = find("h3");
            const help = find("#logoHistoryHelp");
            const intro = help.textContent;
            const status = find("[role=status]");
            const list = find(".logo-versions");
            const footer = find(".logo-history-footer");
            const clear = find("[data-history-clear]");
            const close = find("[data-history-close]");
            const confirmation = find(".logo-history-confirm");
            const cancel = find("[data-history-cancel]");
            const confirm = find("[data-history-confirm]");
            const sample = find("[data-history-sample]");
            const key = this.key;
            const name = this.closest("form").elements.store_label.value.trim() || key;
            const base = catalog.get(key) || "builtin";
            const signal = this.listeners.signal;
            let versions = [], csrf, target, trigger, pending = false;
            this.historyDialog = dialog;
            this.pendingPaste = this.sourceRequest = null;
            close.onclick = () => dialog.close();
            dialog.onkeydown = event => {
                if (event.key === "Escape") event.stopPropagation();
            };
            dialog.oncancel = event => {
                if (pending || !confirmation.hidden) event.preventDefault();
                if (!pending && !confirmation.hidden) cancel.click();
            };
            dialog.onclose = () => {
                if (this.historyDialog === dialog) {
                    this.historyDialog = null;
                    if (this.historyButton.hidden) this.choose.focus();
                }
                dialog.remove();
            };

            const ask = (button, version = null) => {
                trigger = button;
                target = version;
                const count = versions.length;
                title.textContent = version ? "Delete this logo?" : "Clear logo history?";
                help.textContent = version ? "This will remove the selected logo from the history for " + name + "."
                    : "This will remove " + (count === 1 ? "the previous logo" : "all " + count + " previous logos") + " for " + name + ".";
                confirm.textContent = version ? "Delete logo" : "Clear history";
                if (version) sample.replaceChildren(versionMark(key, version));
                status.textContent = "";
                list.hidden = footer.hidden = true;
                confirmation.hidden = false;
                cancel.focus();
            };
            clear.onclick = () => ask(clear);
            const browse = () => {
                title.textContent = "Logo history";
                help.textContent = intro;
                status.textContent = "";
                sample.replaceChildren();
                confirmation.hidden = true;
                list.hidden = false;
                footer.hidden = !versions.length;
            };
            cancel.onclick = () => {
                browse();
                trigger.focus();
            };

            const render = (entries, message = "") => {
                versions = entries;
                historyCounts.set(key, versions.length);
                // The parent editor may be previewing the version just deleted.
                if (this.version && !versions.some(v => v.id === this.version.id)) this.show();
                else this.updateButtons();
                browse();
                list.replaceChildren();
                if (!versions.length) help.textContent = "No previous logos for this store.";
                // A running server can still serve the read-only history API after a client update.
                if (!csrf && versions.length) {
                    footer.hidden = true;
                    status.textContent = "Restart AI Pantry to enable deleting logos from history.";
                } else status.textContent = message;
                const names = {upload: "Uploaded logo", website: "Website logo", builtin: "Default logo"};
                const dates = new Intl.DateTimeFormat(undefined, {dateStyle: "medium", timeStyle: "short"});
                for (const version of versions) {
                    const row = find("template").content.firstElementChild.cloneNode(true);
                    const button = row.querySelector(".logo-version");
                    const remove = row.querySelector("[data-history-delete]");
                    remove.hidden = !csrf;
                    const mark = versionMark(key, version);
                    const date = new Date(version.replaced_at * 1000);
                    const time = button.querySelector("time");
                    time.dateTime = date.toISOString();
                    time.textContent = dates.format(date);
                    button.querySelector("strong").textContent = names[version.kind] + (version.cropped ? " · Cropped" : "");
                    remove.setAttribute("aria-label", "Delete logo from history, " + names[version.kind].toLowerCase() + ", " + time.textContent);
                    remove.onclick = () => ask(remove, version);
                    mark.addEventListener("unavailable", () => {
                        button.disabled = true;
                        button.querySelector(".logo-version-action").textContent = "Unavailable";
                    });
                    button.prepend(mark);
                    button.onclick = () => {
                        dialog.close();
                        this.show(false, null, null, {...version, base});
                        this.undo.focus();
                    };
                    list.append(row);
                }
            };
            const load = async (message = "") => {
                try {
                    const response = await fetch(historyUrl(key) + query, {cache: "no-store", signal});
                    if (!response.ok) throw new Error();
                    const data = await response.json();
                    if (!dialog.open) return;
                    csrf = data.csrf;
                    render(data.versions, message);
                } catch {
                    if (dialog.open) status.textContent = "Couldn’t load logo history. Close and try again.";
                }
            };
            confirm.onclick = async () => {
                if (pending) return;
                pending = close.disabled = cancel.disabled = confirm.disabled = true;
                status.textContent = "Deleting…";
                const url = historyUrl(key) + (target ? "/" + encodeURIComponent(target.id) : "") + query;
                try {
                    const response = await fetch(url, {
                        method: "DELETE", signal,
                        headers: {"X-CSRF-Token": csrf, "Content-Type": "application/json"},
                        body: target ? undefined : JSON.stringify({version_ids: versions.map(v => v.id)}),
                    });
                    if (!dialog.open) return;
                    if (response.status === 409 || response.status === 404) {
                        browse();
                        await load("History changed. Review the updated list.");
                    } else {
                        if (!response.ok) throw new Error();
                        const data = await response.json();
                        if (dialog.open) render(data.versions, target ? "Logo deleted." : "History cleared.");
                    }
                } catch {
                    if (dialog.open) status.textContent = "Couldn’t delete from history. Close and try again.";
                } finally {
                    pending = close.disabled = cancel.disabled = confirm.disabled = false;
                    if (dialog.open) (confirmation.hidden ? close : cancel).focus();
                }
            };
            document.body.append(dialog);
            dialog.showModal();
            await load();
        }

        bindTransfers() {
            const editor = this.closest("dialog, [role=dialog]");
            this.listeners = new AbortController();
            const options = {signal: this.listeners.signal};
            // Both store editors construct FormData at save time. Send the full
            // source only on the first crop of a newly selected image.
            this.closest("form").addEventListener("formdata", ({formData}) => {
                if (this.version) {
                    formData.set("logo_history_id", this.version.id);
                    formData.set("logo_base", this.version.base);
                    formData.set("remove_logo_background", this.version.remove ? "1" : "0");
                } else if (this.restoring) {
                    formData.set("restore_logo", "1");
                    formData.set("logo_base", this.restoring.base);
                } else if (this.cropDraft) {
                    const {x, y, zoom, file, base} = this.cropDraft;
                    formData.set("logo_position", JSON.stringify({x, y, zoom}));
                    if (file) formData.set("store_logo_original", file);
                    else formData.set("logo_base", base);
                }
            }, options);
            document.addEventListener("paste", event => {
                if (event.defaultPrevented || (event.target !== document.body && !editor.contains(event.target))) return;
                const files = Array.from(event.clipboardData?.files || []).filter(file => file.type.startsWith("image/"));
                if (!files.length) return; // Leave text and URLs to the focused field.
                event.preventDefault();
                this.selectFiles(files);
            }, options);

            // Some browsers send only a link when dragging from a website. Keep the editor open.
            const isLogoDrag = event => event.dataTransfer?.types.includes("Files") ||
                (this.contains(event.target) && event.dataTransfer?.types.includes("text/uri-list"));
            editor.addEventListener("dragover", event => {
                if (!isLogoDrag(event)) return;
                event.preventDefault();
                event.dataTransfer.dropEffect = this.choose.disabled ? "none" : "copy";
                this.toggleAttribute("data-dragging", !this.choose.disabled);
            }, options);
            editor.addEventListener("dragleave", event => {
                if (!editor.contains(event.relatedTarget)) this.removeAttribute("data-dragging");
            }, options);
            editor.addEventListener("drop", event => {
                this.removeAttribute("data-dragging");
                if (!isLogoDrag(event)) return;
                event.preventDefault();
                if (!event.dataTransfer.files.length) {
                    this.notice("That’s a link. Use Copy Image on the website, then paste here.");
                    return;
                }
                this.selectFiles(event.dataTransfer.files);
            }, options);
        }

        async pasteLogo() {
            // Ignore a delayed permission response if the shopper changed the logo or closed the editor.
            const request = this.pendingPaste = {};
            try {
                const items = await navigator.clipboard.read();
                if (this.pendingPaste !== request) return;
                const accepted = this.file.accept.split(",");
                const images = items.filter(item => item.types.some(type => accepted.includes(type)));
                if (images.length !== 1) return this.notice("Copy one PNG, JPG or WebP image and paste again.");
                const type = images[0].types.find(type => accepted.includes(type));
                const blob = await images[0].getType(type);
                if (this.pendingPaste === request) {
                    this.selectFiles([new File([blob], "logo." + type.split("/")[1], {type})]);
                }
            } catch {
                if (this.pendingPaste === request) this.notice("Use " + pasteShortcut + " or your device’s Paste command.");
            }
        }

        async cropLogo(restore = false) {
            this.pendingPaste = null;
            let source = this.cropDraft || this.restoring;
            if (!source) {
                const file = this.file.files[0];
                const base = catalog?.get(this.key);
                const saved = savedCrops.get(this.key);
                let image = this.preview.querySelector("img");
                if (!file && base) {
                    // The card only has a reduced preview. Fetch full pixels on demand.
                    const request = this.sourceRequest = {};
                    image = new Image();
                    image.alt = "Original logo";
                    if (saved?.builtin) {
                        image.dataset.brand = this.key;
                        image.src = images.get(this.key).getAttribute("src");
                    } else image.src = endpoint + "/" + encodeURIComponent(base) + "/original" + query;
                    try {
                        await image.decode();
                    } catch {
                        if (request === this.sourceRequest) this.notice("Couldn’t load the original logo. Reopen the store and try again.");
                        return;
                    }
                    if (request !== this.sourceRequest || base !== catalog.get(this.key)) return;
                }
                if (!image?.naturalWidth) return this.notice("Wait for the logo to finish loading.");
                const position = !file && !restore && saved;
                source = {
                    image, file, base: base || "builtin", zoom: position?.zoom ?? 100,
                    x: position?.x ?? 0, y: position?.y ?? 0,
                    background: image.dataset.brand === "walmart" ? "#0053e2" : null,
                };
            }
            if (restore) return this.show(false, null, source);
            if (!source.image.dataset.brand) {
                const prepared = prepareLogo(source.image, true, this.removalField.value === "1", 1536);
                source.artwork = prepared.canvas;
                source.tone = prepared.tone;
            }
            this.cropDialog = editCrop(source, (file, draft) => this.selectFiles([file], draft));
            this.cropDialog.addEventListener("close", event => {
                if (this.cropDialog === event.target) this.cropDialog = null;
            }, {once: true});
        }

        selectFiles(files, draft = null) {
            if (this.choose.disabled) return;
            if (files.length !== 1) return this.notice("Choose one logo at a time.");
            // Keep the existing multipart form, validation, preview and undo path for every source.
            const transfer = new DataTransfer();
            transfer.items.add(files[0]);
            this.file.files = transfer.files;
            this.show(false, draft);
        }

        notice(message) {
            this.hint.setAttribute("role", "alert");
            this.hint.textContent = message;
        }

        updateButtons() {
            const uploaded = catalog?.get(this.key)?.startsWith("upload-");
            const pending = this.file.files.length || this.reset.value || this.restoring || this.version;
            const count = historyCounts.get(this.key);
            this.historyButton.hidden = !count || Boolean(pending && !this.version);
            this.historyButton.textContent = count ? "Logo history (" + count + ")" : "Logo history";
            const saved = !pending && savedCrops.get(this.key);
            this.restore.hidden = !saved;
            this.crop.textContent = saved ? "Recrop" : "Crop";
            this.crop.title = saved ? "Recrop from original logo" : "Crop and zoom logo";
            this.crop.setAttribute("aria-label", this.crop.title);
            this.choose.textContent = (this.file.files.length || (uploaded && !this.reset.value)) ? "Replace logo" : "Upload logo";
            this.undo.hidden = (!uploaded && !pending) || Boolean(saved?.builtin);
            this.undo.textContent = pending ? "Undo" : images.has(this.key) ? "Restore default" : "Use automatic";
        }

        show(reset = false, draft = null, restoring = null, version = null) {
            this.sourceRequest = null;
            this.cropDraft = draft;
            this.restoring = restoring;
            this.version = version;
            const cropped = this.querySelector("[name=logo_cropped]");
            if (cropped) cropped.value = draft ? "1" : "";
            this.crop.hidden = reset || Boolean(version);
            this.pendingPaste = null;
            this.releasePreview();
            this.reset.value = reset ? "1" : "";
            const remove = version ? version.remove : this.removalField.value === "1";
            this.removalSwitch.setAttribute("aria-checked", String(remove));
            const alert = this.closest("form")?.querySelector("[data-store-form-error]");
            if (alert) alert.textContent = "";
            const file = this.file.files[0];
            this.hint.textContent = reset
                ? "Save to move this upload to logo history."
                : "PNG, JPG or WebP up to 5 MB";
            this.hint.removeAttribute("role");
            if (version) {
                const mark = versionMark(this.key, version);
                mark.addEventListener("unavailable", () => {
                    if (this.preview?.contains(mark)) this.notice("This logo is unavailable. Choose another version.");
                });
                this.preview.replaceChildren(mark);
                this.hint.textContent = "Save to restore this logo. The current one will stay in history.";
            } else if (restoring) {
                if (restoring.image.dataset.brand) {
                    const mark = document.createElement("store-logo");
                    mark.setAttribute("brand", this.key);
                    mark.previewRemoval = remove;
                    mark.setAttribute("default-only", "");
                    this.preview.replaceChildren(mark);
                } else {
                    this.preview.replaceChildren(restoring.image);
                    this.fitPreview(restoring.image, false, remove);
                }
                this.hint.textContent = "Save to restore the original logo.";
            } else if (file) {
                if (file.size > 5 * 1024 * 1024 || (file.type && !this.file.accept.split(",").includes(file.type))) {
                    this.invalid("Choose a PNG, JPG or WebP file up to 5 MB.");
                    return;
                }
                const image = new Image();
                image.alt = "Selected logo";
                image.onload = () => {
                    if (!this.preview?.contains(image) || !this.isConnected) return;
                    if (Math.min(image.naturalWidth, image.naturalHeight) < 12 ||
                            image.naturalWidth * image.naturalHeight > 6000000) {
                        this.invalid("Use an image at least 12 pixels on each side and up to 6 megapixels.");
                    } else {
                        this.fitPreview(image, Boolean(draft), remove);
                    }
                };
                image.onerror = () => {
                    if (this.preview?.contains(image) && this.isConnected) this.invalid("Choose a readable image.");
                };
                this.previewUrl = URL.createObjectURL(file);
                image.src = this.previewUrl;
                this.preview.replaceChildren(image);
                this.hint.textContent = draft ? "Save to apply this crop and keep the original." : "Save to use this logo across the app.";
            } else {
                const mark = document.createElement("store-logo");
                mark.setAttribute("brand", this.key);
                mark.previewRemoval = remove;
                mark.toggleAttribute("default-only", reset);
                this.preview.replaceChildren(mark);
            }
            this.updateButtons();
        }

        fitPreview(image, keepFrame, remove) {
            const {canvas, tone} = prepareLogo(image, keepFrame, remove);
            if (tone) (canvas || image).dataset.logoTone = tone;
            if (canvas) {
                canvas.setAttribute("aria-label", "Store logo preview");
                image.after(canvas);
            }
        }

        invalid(message) {
            if (this.hidden) return;
            this.file.value = "";
            this.show();
            this.notice(message);
        }

        releasePreview() {
            if (this.previewUrl) URL.revokeObjectURL(this.previewUrl);
            this.previewUrl = null;
        }

        close() {
            this.hidden = true;
            this.cropDialog?.close();
            this.historyDialog?.close();
            this.historyDialog = this.version = this.historyButton = null;
            this.cropDialog = this.cropDraft = this.restoring = this.sourceRequest = null;
            this.listeners?.abort();
            this.pendingPaste = null;
            this.removeAttribute("data-dragging");
            this.releasePreview();
            this.replaceChildren();
            this.removalSwitch = this.removalField = null;
            this.crop = this.restore = null;
            this.file = this.preview = this.reset = this.choose = this.undo = this.hint = null;
        }

        disconnectedCallback() {
            this.close();
        }
    });
})();
