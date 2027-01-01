(() => {
    "use strict";

    function calendarDate(value) {
        if (!/^\d{4}-\d\d-\d\d$/.test(value)) return null;
        const day = new Date(value + "T12:00:00");
        return Number.isFinite(day.valueOf()) && dayKey(day) === value ? day : null;
    }

    function dayKey(day) {
        return [day.getFullYear(), String(day.getMonth() + 1).padStart(2, "0"),
            String(day.getDate()).padStart(2, "0")].join("-");
    }

    function normalize(record) {
        const upload = Date.parse(record.created_at);
        const purchased = calendarDate(record.purchase_date);
        const uploaded = Number.isFinite(upload) ? new Date(upload) : null;
        const amount = Number.parseFloat(record.receipt_total);
        return {...record, purchased, uploaded, sortDay: purchased || uploaded,
            total: Number.isFinite(amount) ? amount : null,
            store: record.store_name?.trim() || "Unknown Store"};
    }

    function money(record) {
        if (record.total === null) return "";
        const code = record.currency_code;
        const opts = /^[A-Z]{3}$/.test(code) ? {style:"currency", currency:code, currencyDisplay:"code"} :
            {minimumFractionDigits:2, maximumFractionDigits:2};
        return new Intl.NumberFormat(window.interfaceFormats?.numberLocale, opts).format(record.total);
    }

    function formatDate(day) {
        return window.interfaceFormats?.date(day) ?? day.toLocaleDateString();
    }

    function populate(select, names, collator) {
        for (const name of [...new Set(names)].sort(collator.compare)) select.add(new Option(name, name));
    }

    function bindUpload(ctx, review) {
        const {body, dialog, warning, markDirty, submit, error, processed} = ctx;
        const form = body.querySelector("#aiPantryUploadReceipt");
        const field = selector => form.querySelector(selector);
        const input = field("[name=receipt_file]");
        const camera = field("[data-camera]");
        const paste = field("textarea");
        const drop = field(".pr-drop");
        const thumb = field(".pr-thumbnail");
        const submitter = field("[type=submit]");
        const status = field("[data-upload-status]");
        let file, url;
        const types = input.accept.split(",");
        const controller = new AbortController();

        function sync() {
            const ready = Boolean(file || paste.value.trim());
            markDirty(ready);
            submitter.disabled = !ready;
            warning.hidden = true;
        }

        function pick(files) {
            const next = files?.[0];
            if (files?.length > 1) return error("Process one receipt at a time.");
            if (next) {
                if (!next.size) return error("This file is empty. Choose another file.");
                if (next.size > Number(form.dataset.limit)) return error("Choose a receipt up to 10 MB.");
                if (!types.some(ext => next.name.toLowerCase().endsWith(ext))) {
                    return error("Choose a supported receipt image, PDF, TXT or CSV file.");
                }
            }
            file = next;
            if (url) URL.revokeObjectURL(url);
            url = null;
            thumb.hidden = true;
            const icon = field(".pr-upload-icon");
            const isDocument = file && /\.(pdf|txt|csv)$/i.test(file.name);
            icon.hidden = Boolean(isDocument);
            field("[data-doc]").hidden = !isDocument;
            if (file && !isDocument) {
                url = URL.createObjectURL(file);
                thumb.onload = () => { thumb.hidden = false; icon.hidden = true; };
                thumb.onerror = () => { thumb.hidden = true; icon.hidden = false; };
                thumb.src = url;
            } else {
                thumb.removeAttribute("src");
            }
            field(".pr-file-name").textContent = file?.name || "Drag and drop your receipt here";
            field(".pr-file-info").textContent = file
                ? (file.size >= 1048576 ? (file.size / 1048576).toFixed(1) + " MB" : Math.ceil(file.size / 1024) + " KB")
                : "You can also paste a receipt image.";
            field("[data-remove]").hidden = !file;
            field("[data-browse] span").textContent = file ? "Replace file" : "Browse Files";
            status.textContent = file ? "File selected" : "";
            sync();
        }

        function choose(source) {
            source.value = "";
            source.click();
        }
        field("[data-browse]").onclick = () => choose(input);
        field("[data-capture]").onclick = () => choose(camera);
        field("[data-remove]").onclick = () => pick([]);
        for (const source of [input, camera]) {
            source.onchange = () => { if (source.files.length) pick(source.files); };
        }
        drop.onclick = event => { if (!event.target.closest("button")) choose(input); };
        drop.ondragover = event => { event.preventDefault(); drop.classList.add("dragging"); };
        drop.ondragleave = () => drop.classList.remove("dragging");
        drop.ondrop = event => {
            event.preventDefault();
            drop.classList.remove("dragging");
            pick(event.dataTransfer.files);
        };
        dialog.addEventListener("paste", event => {
            const files = event.clipboardData?.files;
            if (files?.length && form.getClientRects().length && !body.inert) {
                event.preventDefault();
                pick(files);
            }
        }, {signal:controller.signal});
        // Track the actual selection, including a cleared draft or a rejected file.
        form.oninput = event => {
            event.stopPropagation();
            if (event.target === paste) sync();
        };
        form.onsubmit = async event => {
            event.preventDefault();
            if (submitter.disabled || body.inert) return;
            const values = new FormData();
            if (file) values.set("receipt_file", file);
            values.set("receipt_text", paste.value.trim());
            submitter.disabled = true;
            status.textContent = "Reading receipt…";
            await submit(form.getAttribute("action"), values, processed);
            status.textContent = "";
            submitter.disabled = false;
        };
        form.hidden = Boolean(review);
        if (review) {
            form.after(review);
            bindPantryReceiptConfidenceToggle(review);
            bindPantryReceiptDateWarnings(review);
            const editor = review.querySelector("form");
            const purchased = editor.elements.purchase_date;
            let confirmation;
            function showDuplicate(match) {
                const {node, btn, link} = ctx;
                const receipt = normalize(match);
                const header = review.querySelector(".ai-pantry-section-header");
                confirmation = null;
                header.hidden = editor.hidden = true;
                review.querySelector(".pr-duplicate")?.remove();
                const panel = node("section", "", "pr-duplicate");
                panel.setAttribute("aria-labelledby", "pr-duplicate-title");
                const title = node("h3", "This receipt has already been imported.");
                title.id = "pr-duplicate-title";
                title.tabIndex = -1;
                const day = receipt.purchased?.toLocaleDateString(window.interfaceFormats?.numberLocale,
                    {month:"long", day:"numeric", year:"numeric"});
                const amount = receipt.currency_code === "USD" && receipt.total !== null ?
                    new Intl.NumberFormat(window.interfaceFormats?.numberLocale,
                        {style:"currency",currency:"USD"}).format(receipt.total) : money(receipt);
                const facts = node("strong", [receipt.store, day, amount].filter(Boolean).join(" · "));
                const count = match.added_count;
                const message = count ? count + (count === 1 ? " item was" : " items were") +
                    " previously added to your Pantry." : "This purchase is already in your history.";
                const view = link("View existing purchase", "/purchase-history?purchase=" + encodeURIComponent(match.purchase));
                const actions = node("div", "", "pr-buttons");
                const cancel = btn("Cancel", () => {
                    const values = new FormData();
                    values.set("receipt_id", editor.elements.receipt_id.value);
                    values.set("action", "cancel");
                    submit(editor.getAttribute("action"), values);
                }, "pw-primary");
                const proceed = btn("Import anyway", () => {
                    confirmation = match.confirmation;
                    panel.replaceChildren(node("strong", "You’re reviewing a duplicate. Adding items will increase Pantry quantities again."));
                    header.hidden = editor.hidden = false;
                    editor.querySelector('[value="all"][name="action"]').textContent = "Add all again";
                    editor.querySelector('[value="selected"][name="action"]').textContent = "Add selected again";
                    editor.elements.store_name.focus({preventScroll:true});
                });
                actions.append(view, cancel, proceed);
                panel.append(title, facts, node("p", message + " Nothing has been added again."), actions);
                review.prepend(panel);
                requestAnimationFrame(() => {
                    panel.closest('[role="tabpanel"]')?.scrollTo(0, 0);
                    title.focus({preventScroll:true});
                });
            }
            if (review.dataset.duplicate) showDuplicate(JSON.parse(review.dataset.duplicate));
            // Keep item-level corrections intact as the shared purchase date changes.
            let previous = purchased.value;
            const suggestions = new Map();
            for (const row of editor.querySelectorAll("[data-pantry-review-row]")) {
                const bought = row.querySelector('[name$="_purchased_date"]');
                for (const date of row.querySelectorAll('[name$="_expiration_date"],[name$="_freeze_by_date"]')) {
                    if (!bought.value || !date.value) continue;
                    suggestions.set(date, date.valueAsNumber - bought.valueAsNumber);
                    date.addEventListener("input", () => suggestions.delete(date));
                }
            }
            purchased.onchange = () => {
                for (const input of editor.querySelectorAll('[name$="_purchased_date"]')) {
                    if (input.value !== previous) continue;
                    input.value = purchased.value;
                    const row = input.closest("[data-pantry-review-row]");
                    for (const date of row.querySelectorAll('[name$="_expiration_date"],[name$="_freeze_by_date"]')) {
                        if (!suggestions.has(date)) continue;
                        date.valueAsNumber = purchased.valueAsNumber + suggestions.get(date);
                    }
                    input.dispatchEvent(new Event("change"));
                }
                previous = purchased.value;
            };
            editor.onsubmit = event => {
                event.preventDefault();
                const values = new FormData(editor, event.submitter);
                if (values.get("action") === "cancel" && !confirm("Cancel this review and discard any changes?")) return;
                if (values.get("action") === "selected" && !values.has("candidate_index")) {
                    return error("Select at least one receipt item.");
                }
                if (confirmation && values.get("action") !== "cancel") values.set("duplicate_confirmation", confirmation);
                submit(editor.getAttribute("action"), values,
                    () => document.dispatchEvent(new Event("notifications:changed")), showDuplicate);
            };
        }
        return () => {
            if (url) URL.revokeObjectURL(url);
            controller.abort();
        };
    }

    function bindHistory(ctx, records) {
        const {body, node, btn, link, resume, filter, items, text, collator} = ctx;
        const find = selector => body.querySelector("#pr-history " + selector);
        const search = find("[type=search]"), store = find("[data-store]"), status = find("[data-status]");
        const from = find("[data-from]"), to = find("[data-to]"), order = find("[data-order]");
        const clear = find("[data-clear]"), range = find("[data-dates]");
        const list = find(".pr-cards");
        const linked = new Set(items.map(item => item.source_receipt_id).filter(Boolean));
        const badges = {added:"Added", cancelled:"Cancelled", failed:"Failed", pending:"Pending"};
        populate(store, records.map(r => r.store), collator);
        const receiptItems = find("[data-receipt-items]");
        receiptItems.hidden = !items.some(item => item.source === "receipt");
        receiptItems.onclick = () => filter({source:"receipt"});

        function count(n, label) {
            return (window.interfaceFormats?.number(n) ?? n) + " " + label + (n === 1 ? "" : "s");
        }

        function card(record) {
            const row = node("article", "", "pr-card");
            const id = record.receipt_id;
            row.dataset.receiptId = id;
            const mark = node("store-logo", "", "store-logo");
            mark.setAttribute("brand", record.store_id || record.store);
            const heading = node("div", "", "pr-heading");
            const day = record.purchased ? formatDate(record.purchased) :
                record.uploaded ? "Uploaded " + formatDate(record.uploaded) : "Date unavailable";
            const title = node("h4", day + " · " + record.store);
            const stamp = node("time");
            if (record.uploaded) {
                stamp.dateTime = record.created_at;
                const fmt = window.interfaceFormats;
                const clock = fmt?.time(record.uploaded) ?? record.uploaded.toLocaleTimeString();
                stamp.textContent = record.purchased ? "Uploaded " + formatDate(record.uploaded) + " at " + clock : clock + " local time";
                stamp.title = "Upload time in " + Intl.DateTimeFormat().resolvedOptions().timeZone;
            } else stamp.textContent = "Upload time unavailable";
            heading.append(title, stamp);
            const badge = node("span", badges[record.status] || "Unknown", "pr-badge");
            badge.dataset.state = record.status;
            row.append(mark, heading, badge);
            const counts = [];
            if (record.candidate_count != null) counts.push(count(record.candidate_count, "product"));
            if (record.total_item_count != null) counts.push(count(record.total_item_count, "item"));
            if (record.added_count != null) counts.push((window.interfaceFormats?.number(record.added_count) ?? record.added_count) + " added");
            const facts = node("div", "", "pr-facts");
            facts.append(node("span", counts.join(" · ")));
            if (record.total !== null) facts.append(node("strong", "Total  " + money(record)));
            const actions = node("div", "", "pr-buttons");
            if (record.has_file || record.has_text) {
                actions.append(link("View Receipt", "/pantry/receipts/" + encodeURIComponent(id) + "/file"));
            }
            if (linked.has(id)) actions.append(btn("Show Items", () => filter({receipt:id})));
            if (record.can_resume) actions.append(btn("Resume Review", () => resume(id), "pw-primary"));
            const details = node("details");
            details.append(node("summary", "Details"), node("p", "Receipt ID  " + id),
                node("p", record.filename || (record.has_text ? "Pasted receipt" : "No file available")),
                node("p", record.purchased ? "Purchased " + formatDate(record.purchased) : "Purchase date unknown"));
            if (record.total === null) details.append(node("p", "Total unknown"));
            else if (!record.currency_code) details.append(node("p", "Currency unknown"));
            row.append(facts);
            if (actions.childElementCount) row.append(actions);
            row.append(details);
            return row;
        }

        function compare(a,b) {
            const key = order.value;
            if (key === "az" || key === "za") {
                if (!a.store_name || !b.store_name) return Number(!a.store_name) - Number(!b.store_name);
                return (key === "az" ? 1 : -1) * collator.compare(a.store,b.store);
            }
            if (key === "high" || key === "low") {
                if (a.total === null || b.total === null) return Number(a.total === null) - Number(b.total === null);
                return (key === "high" ? -1 : 1) * (a.total - b.total);
            }
            if (!a.sortDay || !b.sortDay) return Number(!a.sortDay) - Number(!b.sortDay);
            return (key === "old" ? 1 : -1) * (dayKey(a.sortDay).localeCompare(dayKey(b.sortDay)) ||
                (a.uploaded || 0) - (b.uploaded || 0));
        }

        function render() {
            const query = text(search.value);
            const matching = records.filter(record => {
                if (store.value && store.value !== record.store || status.value && status.value !== record.status) return false;
                if (from.value || to.value) {
                    if (!record.purchased || from.value && record.purchase_date < from.value ||
                        to.value && record.purchase_date > to.value) return false;
                }
                return text([record.receipt_id,record.store,record.filename].join(" ")).includes(query);
            }).sort(compare);
            clear.hidden = !(query || store.value || status.value || from.value || to.value);
            find("[data-count]").textContent = count(matching.length,"receipt");
            list.replaceChildren(...matching.map(card));
            if (!matching.length) list.append(node("p", !records.length ? "No receipts uploaded yet." :
                from.value && to.value && from.value > to.value ? "The end date must follow the start date." :
                    "No matching receipts. Try changing the filters.", "pr-empty"));
        }
        for (const control of [search,store,status,from,to,order]) control.oninput = render;
        range.onclick = () => {
            const fields = find("#pr-dates");
            fields.hidden = !fields.hidden;
            range.setAttribute("aria-expanded", String(!fields.hidden));
        };
        clear.onclick = () => {
            for (const control of [search,store,status,from,to]) control.value = "";
            render();
            search.focus();
        };
        render();
    }

    function bindImages(ctx, records) {
        const {body, node, btn, name, text, collator, filter, items, get, showImage} = ctx;
        const panel = body.querySelector("#pr-images");
        const controls = panel.querySelector(".pr-gallery-controls");
        const search = controls.querySelector("input");
        const stores = controls.querySelector("select");
        const gallery = panel.querySelector(".pr-gallery");
        const detail = panel.querySelector(".pr-image-detail");
        const receipts = new Map(records.map(record => [record.receipt_id, record]));
        const photos = items.filter(item => item.image_display_url).map(item => {
            const receipt = receipts.get(item.source_receipt_id);
            return {item, store: item.store || receipt?.store || "Unknown Store",
                purchased: calendarDate(item.purchased_date) || receipt?.purchased};
        });
        populate(stores, photos.map(photo => photo.store), collator);
        controls.querySelector("[data-inventory]").onclick = () => filter({extra:"images"});

        async function preview(item, trigger) {
            const back = btn("Back to images", () => {
                detail.hidden = true;
                detail.replaceChildren();
                controls.hidden = gallery.hidden = false;
                trigger.focus();
            });
            controls.hidden = gallery.hidden = true;
            detail.hidden = false;
            detail.replaceChildren(back, node("h3",name(item)), node("p","Loading image…"));
            back.focus();
            try {
                const full = (await get("item",item.id)).item;
                if (!back.isConnected) return;
                detail.lastChild.replaceWith(showImage({...item,...full}));
                detail.append(btn("View in Pantry", () => filter({item:item.id})));
            } catch (err) {
                if (back.isConnected) detail.lastChild.textContent = err.message;
            }
        }

        function render() {
            const query = text(search.value);
            gallery.replaceChildren();
            for (const {item,store,purchased} of photos) {
                if (!text(name(item)).includes(query) || (stores.value && stores.value !== store)) continue;
                const tile = btn("", () => preview(item, tile), "pr-photo");
                const image = node("img");
                image.loading = "lazy";
                image.alt = "";
                image.onerror = () => image.replaceWith(node("span", "Image unavailable"));
                if (item.image_srcset) {
                    image.sizes = "190px";
                    image.srcset = item.image_srcset;
                }
                image.src = item.image_display_url;
                tile.append(image, node("strong",name(item)),
                    node("small", purchased ? formatDate(purchased) + " · " + store : store));
                gallery.append(tile);
            }
            if (!gallery.childElementCount) gallery.append(node("p",
                photos.length ? "No matching images." : "No item images yet. Add a photo to a pantry item to see it here.", "pr-empty"));
        }
        search.oninput = stores.oninput = render;
        render();
    }

    window.mountPantryReceipts = ctx => {
        const {body, dialog, start, warning} = ctx;
        const records = JSON.parse(body.querySelector("[data-receipt-records]").textContent).map(normalize);
        const review = body.querySelector("#aiPantryReceiptReview");
        review?.remove();
        const active = start === "review" ? review : null;
        const reviewId = review?.querySelector("[name=receipt_id]").value;
        const pending = records.find(record => record.receipt_id === reviewId);
        if (pending) pending.can_resume = true;
        const dispose = bindUpload(ctx, active);
        const tabs = [...body.querySelectorAll("[role=tab]")];
        function select(tab) {
            warning.hidden = true;
            for (const button of tabs) {
                const selected = tab === button;
                button.setAttribute("aria-selected", String(selected));
                button.tabIndex = selected ? 0 : -1;
                body.querySelector("#" + button.getAttribute("aria-controls")).hidden = !selected;
            }
            tab.focus({preventScroll:true});
        }
        tabs.forEach((tab, i) => {
            tab.onclick = () => select(tab);
            tab.onkeydown = event => {
                const n = tabs.length;
                const target = {ArrowLeft:(i+n-1)%n, ArrowRight:(i+1)%n, Home:0, End:n-1}[event.key];
                if (target === undefined) return;
                event.preventDefault();
                select(tabs[target]);
            };
        });
        bindHistory({...ctx, resume: id => active && id === reviewId ? select(tabs[0]) : ctx.resume(id)}, records);
        bindImages(ctx, records);
        dialog.classList.add("pw-receipts");
        select(start === "history" ? tabs[1] : start === "images" ? tabs[2] : tabs[0]);
        if (start === "review" && !active) ctx.error("This review is no longer available. Check Receipt History.");
        return () => {
            dispose();
            dialog.classList.remove("pw-receipts");
        };
    };
})();
