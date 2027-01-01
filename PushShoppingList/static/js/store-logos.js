// A saved upload overrides both built-in artwork and automatic website discovery.
(() => {
    const template = document.querySelector("template[data-store-logos]").content;
    const images = new Map(Array.from(template.querySelectorAll("img"), img => [img.dataset.brand, img]));
    const storefront = template.querySelector("svg");
    const viewer = document.body.dataset.userId;
    const endpoint = "/api/stores/logos";
    const query = viewer ? "?viewer_user_id=" + encodeURIComponent(viewer) : "";
    const pasteShortcut = /Mac|iPhone|iPad|iPod/.test(navigator.platform) ? "⌘V" : "Ctrl+V";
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
                if (this.key === key && catalog?.get(key) === ref) this.replaceChildren(image);
            };
            image.src = endpoint + "/" + encodeURIComponent(ref) + query;
        }
    });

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
            this.file.onchange = () => this.show();
            this.undo.onclick = () => {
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

        selectFiles(files) {
            if (this.choose.disabled) return;
            if (files.length !== 1) return this.notice("Choose one logo at a time.");
            // Keep the existing multipart form, validation, preview and undo path for every source.
            const transfer = new DataTransfer();
            transfer.items.add(files[0]);
            this.file.files = transfer.files;
            this.show();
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

        show(reset = false) {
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
