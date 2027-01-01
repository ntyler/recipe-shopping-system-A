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
    let catalog, loading;

    customElements.define("store-logo", class extends HTMLElement {
        static observedAttributes = ["brand"];

        static hasBuiltin(key) {
            return images.has(key);
        }

        static setCatalog(sources) {
            if (!sources) return;
            const previous = catalog;
            catalog = new Map(Object.entries(sources));
            document.querySelectorAll("store-logo").forEach(mark => {
                if (previous?.get(mark.key) !== catalog.get(mark.key)) mark.render();
            });
            document.querySelectorAll("store-logo-picker:not([hidden])").forEach(picker => picker.updateButtons());
        }

        get key() {
            return (this.getAttribute("brand") || "").trim().toLowerCase();
        }

        connectedCallback() {
            this.setAttribute("aria-hidden", "true");
            if (!this.firstElementChild || this.ref !== catalog?.get(this.key)) this.render();
        }

        attributeChangedCallback() {
            if (this.isConnected || this.firstElementChild) this.render();
        }

        render() {
            const key = this.key;
            const builtin = images.get(key);
            this.ref = catalog?.get(key);
            if (builtin) {
                const image = builtin.cloneNode();
                image.addEventListener("error", () => image.replaceWith(storefront.cloneNode(true)), {once: true});
                this.replaceChildren(image);
            } else this.replaceChildren(storefront.cloneNode(true));
            if (!key || this.hasAttribute("default-only")) return;
            // Direct links to Shopping Lists and other workspaces may not load the store directory.
            if (!catalog && !loading) {
                loading = fetch(endpoint + query, {cache: "no-store"})
                    .then(response => response.ok && response.json())
                    .then(data => { if (!catalog) this.constructor.setCatalog(data?.logos); })
                    .catch(() => { /* Keep the storefront when offline. */ })
                    .finally(() => { loading = null; });
            }
            const ref = this.ref;
            if (!ref) return;
            const image = new Image();
            image.alt = "";
            image.dataset.brand = "custom";
            image.onload = () => {
                if (this.key !== key || catalog?.get(key) !== ref) return;
                image.onload = null;
                fitSavedLogo(image, ref);
                this.replaceChildren(image);
            };
            image.src = endpoint + "/" + encodeURIComponent(ref) + query;
        }
    });

    // Older servers and cached thumbnails can still supply untrimmed artwork.
    // Check each logo once per page and preserve the crop editor's exact frame.
    function fitSavedLogo(image, ref) {
        if (ref.startsWith("upload-") && image.naturalWidth === 256 && image.naturalHeight === 150) return;
        if (!fittedLogos.has(ref)) {
            const trimmed = trimMargins(image);
            if (fittedLogos.size >= 64) fittedLogos.delete(fittedLogos.keys().next().value);
            fittedLogos.set(ref, trimmed?.toDataURL() || null);
        }
        const fitted = fittedLogos.get(ref);
        if (fitted) image.srcset = fitted;
    }

    // Mirror the server's edge detection locally. Keep the full source for manual
    // cropping and don't transmit anything just to preview a file.
    function trimMargins(image) {
        const canvas = document.createElement("canvas");
        const scale = Math.min(1, 768 / Math.max(image.naturalWidth, image.naturalHeight));
        const w = canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
        const h = canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
        const ctx = canvas.getContext("2d", {willReadFrequently: true});
        ctx.drawImage(image, 0, 0, w, h);
        const pixels = ctx.getImageData(0, 0, w, h).data;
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
        if (box.width < 1 || box.height < 1) return;
        const visible = ctx.getImageData(box.left, box.top, box.width, box.height);
        if (!visible.data.some((value, i) => i % 4 === 3 && value < 248)) {
            const ink = bounds(true);
            if (ink.width >= 2 && ink.height >= 2) box = ink;
        }
        if (box.width === w && box.height === h) return;
        const cropped = ctx.getImageData(box.left, box.top, box.width, box.height);
        canvas.width = box.width;
        canvas.height = box.height;
        ctx.putImageData(cropped, 0, 0);
        return canvas;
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
        const {width, height} = canvas;
        const fit = Math.min(width / image.naturalWidth, height / image.naturalHeight);
        let {zoom, x, y} = source;
        let drag;
        ctx.imageSmoothingQuality = "high";

        function draw() {
            find("[role=alert]").textContent = "";
            const w = image.naturalWidth * fit * zoom / 100;
            const h = image.naturalHeight * fit * zoom / 100;
            const limitX = Math.abs(width - w) / 2;
            const limitY = Math.abs(height - h) / 2;
            x = Math.max(-limitX, Math.min(limitX, x));
            y = Math.max(-limitY, Math.min(limitY, y));
            ctx.clearRect(0, 0, width, height);
            if (source.background) {
                ctx.fillStyle = source.background;
                ctx.fillRect(0, 0, width, height);
            }
            ctx.drawImage(image, (width - w) / 2 + x, (height - h) / 2 + y, w, h);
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
            canvas.toBlob(blob => {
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
            this.choose = this.querySelector("[data-choose-logo]");
            this.undo = this.querySelector("[data-reset-logo]");
            this.preview = this.querySelector(".store-logo-preview");
            this.hint = this.querySelector("small");
            this.querySelector("[data-paste-shortcut]").textContent = pasteShortcut;
            this.choose.onclick = () => this.file.click();
            this.querySelector("[data-paste-logo]").onclick = () => this.pasteLogo();
            this.querySelector("[data-crop-logo]").onclick = () => this.cropLogo();
            this.file.onchange = () => this.show();
            this.undo.onclick = () => {
                if (this.cropDraft?.file) return this.selectFiles([this.cropDraft.file]);
                const restoreDefault = !this.reset.value && !this.file.files.length;
                this.file.value = "";
                this.show(restoreDefault);
            };
            this.hidden = false;
            this.bindTransfers();
            this.show();
        }

        bindTransfers() {
            const editor = this.closest("dialog, [role=dialog]");
            this.listeners = new AbortController();
            const options = {signal: this.listeners.signal};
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

        cropLogo() {
            const image = this.preview.querySelector("img");
            if (!image?.naturalWidth) return this.notice("Wait for the logo to finish loading.");
            this.pendingPaste = null;
            // Keep the original while editing, so reopening the crop can recover the trimmed edges.
            const source = this.cropDraft || {
                image, file: this.file.files[0], zoom: 100, x: 0, y: 0,
                background: image.dataset.brand === "walmart" ? getComputedStyle(image).backgroundColor : null,
            };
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
            const pending = this.file.files.length || this.reset.value;
            this.choose.textContent = (this.file.files.length || (uploaded && !pending)) ? "Replace logo" : "Upload logo";
            this.undo.hidden = !uploaded && !pending;
            this.undo.textContent = pending ? "Undo" : images.has(this.key) ? "Restore default" : "Use automatic";
        }

        show(reset = false, draft = null) {
            this.cropDraft = draft;
            const cropped = this.querySelector("[name=logo_cropped]");
            if (cropped) cropped.value = draft ? "1" : "";
            this.querySelector("[data-crop-logo]").hidden = reset;
            this.pendingPaste = null;
            this.releasePreview();
            this.reset.value = reset ? "1" : "";
            const alert = this.closest("form")?.querySelector("[data-store-form-error]");
            if (alert) alert.textContent = "";
            const file = this.file.files[0];
            this.hint.textContent = reset
                ? "Save to remove your upload."
                : "PNG, JPG or WebP up to 5 MB";
            this.hint.removeAttribute("role");
            if (file) {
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
                    } else if (!draft) {
                        const trimmed = trimMargins(image);
                        if (trimmed) {
                            trimmed.setAttribute("aria-label", "Logo with blank margins trimmed");
                            image.after(trimmed);
                        }
                    }
                };
                image.onerror = () => {
                    if (this.preview?.contains(image) && this.isConnected) this.invalid("Choose a readable image.");
                };
                this.previewUrl = URL.createObjectURL(file);
                image.src = this.previewUrl;
                this.preview.replaceChildren(image);
                this.hint.textContent = "Save to use this logo across the app.";
            } else {
                const mark = document.createElement("store-logo");
                mark.setAttribute("brand", this.key);
                mark.toggleAttribute("default-only", reset);
                this.preview.replaceChildren(mark);
            }
            this.updateButtons();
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
            this.cropDialog = this.cropDraft = null;
            this.listeners?.abort();
            this.pendingPaste = null;
            this.removeAttribute("data-dragging");
            this.releasePreview();
            this.replaceChildren();
            this.file = this.preview = this.reset = this.choose = this.undo = this.hint = null;
        }

        disconnectedCallback() {
            this.close();
        }
    });
})();
