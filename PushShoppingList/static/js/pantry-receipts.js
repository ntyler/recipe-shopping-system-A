(() => {
    "use strict";

    // The server enforces this deadline even if the tab sleeps or closes.
    if (!customElements.get("receipt-review-countdown")) {
        customElements.define("receipt-review-countdown", class extends HTMLElement {
            connectedCallback() {
                const until = Date.parse(this.getAttribute("datetime"));
                if (!Number.isFinite(until)) return;
                this.title = "Expires " + new Date(until).toLocaleString();
                const tick = () => {
                    const remaining = until - Date.now();
                    if (remaining <= 0) {
                        this.textContent = "Review expired";
                        this.dispatchEvent(new Event("expired"));
                        return;
                    }
                    const minutes = Math.ceil(remaining / 60000);
                    const hours = Math.floor(minutes / 60);
                    this.textContent = (hours ? hours + "h " : "") + (minutes % 60) + "m left to review";
                    this.timer = setTimeout(tick, Math.min(remaining, 30000));
                };
                tick();
            }
            disconnectedCallback() { clearTimeout(this.timer); }
        });
    }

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

    function duplicatePanel(ctx, match, cancel, proceed) {
        const {node, btn, link} = ctx;
        const panel = node("section", "", "pr-duplicate");
        panel.setAttribute("aria-labelledby", "pr-duplicate-title");
        const extension = match.extension;
        const title = node("h3", extension ? "Additional receipt items detected" : match.warning);
        title.id = "pr-duplicate-title";
        title.tabIndex = -1;
        const continuation = match.kind === "continuation";
        const count = match.added_count;
        const message = count ? count + (count === 1 ? " item was previously added" : " items were previously added")
            + " to your Pantry." : "This purchase is already in your history.";
        panel.append(title);
        if (extension) {
            panel.append(node("strong", extension.previous + " previously added · " + extension.skipped +
                " overlapping lines · " + extension.new_count + " new " + (extension.new_count === 1 ? "item" : "items")),
                node("p", "Continue this purchase to review only the new items. Your saved receipt stays unchanged until you confirm."));
            if (extension.check) panel.append(node("p", "Some details differ between photos. Check the overlap before continuing."));
        } else if (continuation) {
            const where = match.prepend ? "before" : "after";
            panel.append(node("p", match.matching_lines + " product lines overlap. This photo appears to come " +
                where + " your earlier photos. Combine them to review one receipt and check the repeated lines."),
                node("p", "Nothing has been added to Pantry. The original review deadline stays the same."));
        } else {
            panel.append(node("p", message + " Nothing has been added again."));
        }
        if (match.kind === "fragment" && !extension) {
            panel.append(node("p", match.matching_lines + " product lines match in order by price and name or barcode. " +
                "This photo may show only part of the same receipt."));
        } else if (match.kind === "photo") {
            panel.append(node("p", "At least one photo belongs to this earlier purchase."));
        } else if (match.kind === "possible") {
            panel.append(node("p", "The store, date and total match. " +
                match.matching_lines + " items also match by name and price."));
        } else if (match.kind === "checkout") {
            panel.append(node("p", "The transaction details or items match this purchase. Check both receipts."));
        }
        const comparison = node("div", "", "pr-comparison");
        function details(label, data) {
            const receipt = normalize(data);
            const card = node("section");
            const facts = [receipt.store, receipt.purchased && formatDate(receipt.purchased),
                receipt.total !== null && money(receipt)].filter(Boolean);
            card.append(node("strong", label), node("p", facts.join(" · ")));
            if (data.items.length) {
                const items = node("ul");
                for (const item of data.items) {
                    const line = node("li");
                    const label = node("span", (item.quantity ? item.quantity + " × " : "") + item.name);
                    if (item.overlap !== undefined) {
                        label.prepend(node("small", item.overlap ? "Skip" : "New", item.overlap ? "pr-skip" : "pr-new"));
                    }
                    line.append(label);
                    if (item.price != null) line.append(node("span", item.price));
                    else if (extension) line.append(node("span", "No price"));
                    items.append(line);
                }
                card.append(items);
                if (data.count > data.items.length) card.append(node("p", "Showing " +
                    data.items.length + " of " + data.count + " items."));
            }
            comparison.append(card);
        }
        details(continuation ? "Unfinished receipt" : "Saved receipt", match.saved);
        if (match.kind !== "exact") details("New upload", match.incoming);
        const actions = node("div", "", "pr-buttons");
        panel.append(comparison);
        if (continuation) {
            actions.append(btn("Cancel", cancel), btn("Keep separate", () => proceed("separate")),
                btn("Combine photos", () => proceed("combine"), "pw-primary"));
        } else {
            actions.append(link("View existing purchase", "/purchase-history?purchase=" + encodeURIComponent(match.purchase)));
            if (match.original_id) actions.append(link("View saved receipt", "/pantry/receipts/" +
                encodeURIComponent(match.original_id) + "/file"));
            if (extension) {
                actions.append(btn("Cancel", cancel), btn("Import anyway", proceed),
                    btn("Continue existing receipt", () => proceed("extend"), "pw-primary"));
                panel.append(node("p", "Choose Import anyway only for a separate purchase. It can add the same items again."));
            } else {
                actions.append(btn("Cancel", cancel, "pw-primary"), btn("Import anyway", proceed));
                panel.append(node("p", "You can review the items first. Confirming them will increase Pantry quantities again."));
            }
        }
        panel.append(actions);
        requestAnimationFrame(() => {
            panel.closest('[role="tabpanel"]')?.scrollTo(0, 0);
            title.focus({preventScroll:true});
        });
        return panel;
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
        const parts = field(".pr-parts");
        const queue = [];
        const types = input.accept.split(",");
        const controller = new AbortController();
        const documentFile = file => /\.(pdf|txt|csv)$/i.test(file.name);
        function sync() {
            const ready = Boolean(queue.length || paste.value.trim());
            markDirty(ready);
            submitter.disabled = !ready;
            warning.hidden = true;
        }

        function remove(index) {
            const [entry] = queue.splice(index,1);
            if (entry?.url) URL.revokeObjectURL(entry.url);
            draw();
        }

        function move(index, step) {
            const at = index + step;
            if (at < 0 || at >= queue.length) return;
            queue.splice(at,0,queue.splice(index,1)[0]);
            draw();
            parts.querySelectorAll("li")[at].focus();
        }

        function draw() {
            const {node,btn} = ctx;
            const first = queue[0];
            const multi = queue.length > 1;
            const isDocument = Boolean(first && !first.url);
            const icon = field(".pr-upload-icon");
            thumb.hidden = true;
            thumb.removeAttribute("src");
            icon.hidden = multi || isDocument;
            field("[data-doc]").hidden = !isDocument;
            if (first?.url && !multi) {
                thumb.onload = () => { thumb.hidden = false; icon.hidden = true; };
                thumb.onerror = () => { thumb.hidden = true; icon.hidden = false; };
                thumb.src = first.url;
            }
            const list = parts.querySelector("ol");
            list.replaceChildren();
            parts.hidden = !multi;
            if (multi) queue.forEach(({file,url},index) => {
                const row = node("li");
                row.tabIndex = -1;
                const image = node("img");
                image.alt = "Photo " + (index+1);
                image.src = url;
                const name = node("strong", file.name);
                const actions = node("div", "", "pr-part-actions");
                const up = btn("↑", () => move(index,-1));
                const down = btn("↓", () => move(index,1));
                const del = btn("Remove", () => remove(index));
                up.disabled = index === 0;
                down.disabled = index === queue.length-1;
                for (const [button,label] of [[up,"Move photo " + (index+1) + " up"],
                    [down,"Move photo " + (index+1) + " down"],[del,"Remove photo " + (index+1)]]) {
                    button.title = label;
                    button.setAttribute("aria-label",label);
                }
                actions.append(up,down,del);
                row.append(node("span", String(index+1)),image,name,actions);
                list.append(row);
            });
            field(".pr-file-name").textContent = multi ? queue.length + " photos · One receipt" :
                first?.file.name || "Drag and drop your receipt here";
            field(".pr-file-info").textContent = multi ? "Add another photo or check the order below." :
                first?.url ? "Long receipt? Add the next photo with 2–3 product lines overlapping." :
                first ? "One document selected" : "For a long receipt, take or select multiple photos.";
            field("[data-remove]").hidden = !first || multi;
            field("[data-browse] span").textContent = first?.url ? "Add photos" : first ? "Replace file" : "Browse Files";
            field("[data-capture]").hidden = isDocument;
            status.textContent = multi ? "Ready to combine" : first ? "File selected" : "";
            sync();
        }

        function pick(files) {
            const next = Array.from(files || []);
            if (!next.length) return;
            for (const file of next) {
                if (!file.size) return error("This file is empty. Choose another file.");
                if (file.size > Number(form.dataset.limit)) return error("Each receipt file can be up to 10 MB.");
                if (!types.some(ext => file.name.toLowerCase().endsWith(ext))) {
                    return error("Choose a supported receipt image, PDF, TXT or CSV file.");
                }
            }
            const replacing = queue.length === 1 && !queue[0].url;
            const count = (replacing ? 0 : queue.length) + next.length;
            if (count > 1 && next.some(documentFile)) return error("Combine photos only. Upload documents separately.");
            if (count > Number(form.dataset.photoLimit)) return error("Choose up to " + form.dataset.photoLimit + " photos.");
            const bytes = replacing ? 0 : queue.reduce((n,entry) => n+entry.file.size,0);
            if (next.reduce((n,f) => n+f.size,bytes) > Number(form.dataset.batchLimit))
                return error("Choose photos totaling up to 40 MB.");
            if (replacing) queue.pop();
            for (const file of next) queue.push({file,url:documentFile(file) ? null : URL.createObjectURL(file)});
            draw();
        }

        function choose(source) {
            source.value = "";
            source.click();
        }
        field("[data-browse]").onclick = () => choose(input);
        field("[data-capture]").onclick = () => choose(camera);
        field("[data-remove]").onclick = () => remove(0);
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
            if (queue.length > 1 && paste.value.trim()) return error("Remove the pasted text to combine photos.");
            for (const entry of queue) values.append("receipt_file",entry.file);
            values.set("receipt_text", paste.value.trim());
            submitter.disabled = true;
            status.textContent = queue.length > 1 ? "Combining " + queue.length + " photos…" : "Reading receipt…";
            // Keep the original selection in this tab only until the user elects
            // to review a repeat. Closing the tab requires no cancellation request.
            const compare = match => {
                form.hidden = true;
                markDirty(false);
                body.querySelector("#pr-upload .pr-duplicate")?.remove();
                form.after(duplicatePanel(ctx, match, ctx.close, choice => {
                    if (choice === "extend" && match.extension) {
                        values.set("photo_choice", "extend-" + match.extension.confirmation);
                        values.delete("review_confirmation");
                    } else if (match.kind === "continuation") {
                        values.set("photo_choice", choice + "-" + match.confirmation);
                        values.delete("review_confirmation");
                    } else {
                        if (values.get("photo_choice")?.startsWith("extend-")) values.delete("photo_choice");
                        values.set("review_confirmation", match.confirmation);
                    }
                    submit(form.getAttribute("action"), values, processed, compare);
                }));
            };
            await submit(form.getAttribute("action"), values, processed, compare);
            status.textContent = "";
            submitter.disabled = false;
        };
        form.hidden = Boolean(review);
        if (review) {
            form.after(review);
            bindPantryReceiptConfidenceToggle(review);
            bindPantryReceiptDateWarnings(review);
            const editor = review.querySelector("[data-receipt-items-editor]");
            const timer = review.querySelector("receipt-review-countdown");
            const expire = () => {
                const notice = document.createElement("p");
                notice.setAttribute("role", "status");
                notice.textContent = "This review expired. Upload the receipt again to start a new review.";
                review.replaceChildren(notice);
            };
            if (timer) {
                timer.addEventListener("expired", expire, {signal:controller.signal});
                if (Date.parse(timer.getAttribute("datetime")) <= Date.now()) queueMicrotask(expire);
            }
            const combined = review.querySelector(".pr-combined");
            const header = review.querySelector(".ai-pantry-section-header");
            const required = combined?.hasAttribute("data-check-required");
            if (combined) {
                const overlaps = combined.querySelector("[data-photo-form]");
                const details = combined.querySelector("details");
                if (details) details.ontoggle = () => {
                    if (!details.open && overlaps.querySelector("[name=omit_line]:checked:not([checked]),[name=omit_line][checked]:not(:checked)")) {
                        details.open = true;
                        return error("Confirm your changes to the skipped lines before continuing.");
                    }
                    editor.hidden = header.hidden = details.open;
                };
                overlaps.onchange = () => {
                    const n = overlaps.querySelectorAll("[name=omit_line]:checked").length;
                    overlaps.querySelector("[data-skip-count]").textContent = n + " marked to skip";
                };
                overlaps.onsubmit = event => {
                    event.preventDefault();
                    const values = new FormData(overlaps,event.submitter);
                    const cancel = values.get("action") === "cancel";
                    if (cancel && !confirm("Cancel this receipt review?")) return;
                    if (!cancel && !overlaps.querySelector("[name=omit_line]:not(:checked)"))
                        return error("Keep at least one receipt item.");
                    submit(overlaps.getAttribute("action"), values, cancel ? undefined : processed);
                };
            }
            const addNew = editor.querySelector("[data-add-new]");
            if (addNew) {
                const updateCount = () => {
                    const n = editor.querySelectorAll("[name=candidate_index]:checked").length;
                    addNew.textContent = "Add " + n + " new " + (n === 1 ? "item" : "items");
                    addNew.disabled = n === 0;
                };
                editor.addEventListener("change", updateCount);
                updateCount();
            }
            const purchased = editor.elements.purchase_date;
            let confirmation;
            function showDuplicate(match, approved = false) {
                if (combined) combined.hidden = true;
                confirmation = null;
                header.hidden = editor.hidden = true;
                review.querySelector(".pr-duplicate")?.remove();
                function cancel() {
                    const values = new FormData();
                    values.set("receipt_id", editor.elements.receipt_id.value);
                    values.set("action", "cancel");
                    submit(editor.getAttribute("action"), values);
                }
                function proceed() {
                    confirmation = match.confirmation;
                    panel.replaceChildren(ctx.node("strong", match.kind === "exact" ?
                        "This receipt was imported before. Confirming will increase Pantry quantities again." :
                        "This may be a duplicate. Check the items before adding them to Pantry."));
                    if (combined) combined.hidden = false;
                    header.hidden = editor.hidden = false;
                    editor.querySelector('[value="all"][name="action"]').textContent = "Add all again";
                    editor.querySelector('[value="selected"][name="action"]').textContent = "Add selected again";
                    editor.elements.store_name.focus({preventScroll:true});
                }
                const panel = approved ? ctx.node("section", "", "pr-duplicate") :
                    duplicatePanel(ctx, match, cancel, proceed);
                review.prepend(panel);
                if (approved) proceed();
            }
            if (!required && review.dataset.duplicate) {
                const match = JSON.parse(review.dataset.duplicate);
                showDuplicate(match, ctx.reviewedMatch === match.confirmation);
            }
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
                if (confirmation && values.get("action") !== "cancel") {
                    if (!confirm("Add these items again? This purchase is already recorded. Continuing will increase Pantry quantities again.")) return;
                    values.set("duplicate_confirmation", confirmation);
                    values.set("confirm_repeat", "yes");
                }
                submit(editor.getAttribute("action"), values,
                    () => document.dispatchEvent(new Event("notifications:changed")), showDuplicate);
            };
        }
        return () => {
            for (const entry of queue) if (entry.url) URL.revokeObjectURL(entry.url);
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
            const badge = node("span", record.review_expired ? "Expired" : badges[record.status] || "Unknown", "pr-badge");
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
                actions.append(link(record.photo_count > 1 ? "View " + record.photo_count + " photos" : "View Receipt", "/pantry/receipts/" + encodeURIComponent(id) + "/file"));
            }
            if (linked.has(id)) actions.append(btn("Show Items", () => filter({receipt:id})));
            if (record.can_resume) actions.append(btn("Resume Review", () => resume(id), "pw-primary"));
            if (record.continuation_review_id) {
                actions.append(btn("Review new items", () => resume(record.continuation_review_id), "pw-primary"));
            }
            if (record.review_expires_at) {
                const timer = document.createElement("receipt-review-countdown");
                timer.setAttribute("datetime", record.review_expires_at);
                heading.append(timer);
            }
            const details = node("details");
            details.append(node("summary", "Details"), node("p", "Receipt ID  " + id),
                node("p", record.filename || (record.has_text ? "Pasted receipt" : "No file available")),
                node("p", record.purchased ? "Purchased " + formatDate(record.purchased) : "Purchase date unknown"));
            for (const timestamp of record.other_uploads || []) {
                const date = new Date(timestamp);
                if (Number.isFinite(date.valueOf())) details.append(node("p", "Also uploaded " + formatDate(date)));
            }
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
            if (!matching.length) list.append(node("p", !records.length ? "No saved receipts or pending reviews." :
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
        // Track the earliest deadline even when filters hide that review's card.
        let expiryTimer;
        function refreshHistory() {
            const now = Date.now();
            let next = Infinity;
            records = records.filter(record => {
                const expires = Date.parse(record.review_expires_at);
                if (!Number.isFinite(expires)) return true;
                if (expires > now) {
                    next = Math.min(next, expires);
                    return true;
                }
                if (!(record.added_count > 0) && !linked.has(record.receipt_id)) return false;
                Object.assign(record, {status:"cancelled", review_expired:true, review_expires_at:null,
                    has_file:false, has_text:false, filename:"", can_resume:false});
                return true;
            });
            const selected = store.value;
            store.options.length = 1;
            populate(store, records.map(r => r.store), collator);
            store.value = records.some(r => r.store === selected) ? selected : "";
            render();
            if (Number.isFinite(next)) expiryTimer = setTimeout(refreshHistory, next - Date.now());
        }
        refreshHistory();
        return () => clearTimeout(expiryTimer);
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
        const disposeHistory = bindHistory({...ctx, resume: id => active && id === reviewId ? select(tabs[0]) : ctx.resume(id)}, records);
        bindImages(ctx, records);
        dialog.classList.add("pw-receipts");
        select(start === "history" ? tabs[1] : start === "images" ? tabs[2] : tabs[0]);
        if (start === "review" && !active) ctx.error("This review is no longer available. Check Receipt History.");
        return () => {
            dispose();
            disposeHistory();
            dialog.classList.remove("pw-receipts");
        };
    };
})();
