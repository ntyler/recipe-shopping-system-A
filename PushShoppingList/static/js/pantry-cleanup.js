"use strict";
// One review flow for card actions, multi-select and desktop drag and drop.
window.createPantryCleanup = function ({root, find, node, btn, select, panel, body, close, submit, error,
    text, name, amount, isExpired, selected, getData}) {
    const labels = {used:"Used Up", waste:"Thrown Away", correction:"Remove Entry"};
    const count = n => n + (n === 1 ? " item" : " items");
    const target = find(".pw-drop");
    const trash = find(".pw-trash");
    const notification = find(".pw-undo");
    const endpoint = "/pantry/cleanup";
    const floating = target.cloneNode(true);
    floating.classList.add("pw-floating");
    floating.hidden = true;
    root.append(floating);
    let dragging, timer;
    const checked = new Set();

    function cancelDrag() {
        if (!dragging) return;
        dragging = null;
        floating.hidden = true;
        root.classList.remove("pw-drag");
        root.querySelectorAll(".pw-dragging,.pw-over").forEach(el => el.classList.remove("pw-dragging","pw-over"));
    }
    function draggable(button, item) {
        button.draggable = true;
        button.onpointerdown = e => { button.draggable = e.pointerType !== "touch"; };
        button.ondragstart = e => {
            if (!button.draggable || !e.dataTransfer) return e.preventDefault();
            const ids = selected.has(item.id) ? [...selected] : [item.id];
            dragging = {ids, data:getData()};
            const preview = node("div", ids.length === 1 ? name(item) : count(ids.length), "pw-drag-preview");
            root.append(preview);
            e.dataTransfer.effectAllowed = "move";
            e.dataTransfer.setData("application/x-pantry-selection", "pantry");
            e.dataTransfer.setDragImage(preview, 12, 16);
            requestAnimationFrame(() => preview.remove());
            root.classList.add("pw-drag");
            button.classList.add("pw-dragging");
            const box = target.getBoundingClientRect();
            floating.hidden = box.height > 0 && box.top > 65 && box.bottom < window.innerHeight - 10;
        };
        button.ondragend = cancelDrag;
    }
    for (const bin of [target, floating]) {
        bin.ondragover = e => {
            if (!dragging) return;
            e.preventDefault();
            e.dataTransfer.dropEffect = "move";
            bin.classList.add("pw-over");
        };
        bin.ondragleave = e => {
            if (!bin.contains(e.relatedTarget)) bin.classList.remove("pw-over");
        };
        bin.ondrop = e => {
            if (!dragging) return;
            e.preventDefault();
            const {ids, data} = dragging;
            cancelDrag();
            if (data === getData()) review(ids, "waste");
        };
    }

    function notice(message, result, undo = false) {
        clearTimeout(timer);
        notification.hidden = false;
        if (result.shopping_changed) message += " Shopping list updated.";
        const warnings = result.warnings.length > 2 ? [result.warnings.length + " shopping changes skipped."] : result.warnings;
        notification.replaceChildren(node("span",[message, ...warnings].join(" ")));
        if (undo) {
            const button = btn("Undo", () => {
                submit(endpoint, {action:"undo", revision:getData().revision, operation:result.operation},
                    response => notice("Removal undone.", response));
            });
            notification.append(button);
        }
        timer = setTimeout(() => { notification.hidden = true; }, result.undo_seconds * 1000);
    }

    function checkbox(title, initial = false) {
        const label = node("label",null,"pw-check");
        const input = node("input");
        input.type = "checkbox";
        input.checked = initial;
        label.append(input, node("span", title));
        return label;
    }
    function quantity(label, item, limited) {
        const field = node("label", label + (item.unit ? " (" + item.unit + ")" : ""));
        const control = node("input");
        control.type = "number";
        const whole = /^(pcs?|pieces?|each|ea|count|ct)$/i.test(item.unit);
        control.step = whole ? "1" : "any";
        control.min = whole ? "1" : "0.000001";
        control.inputMode = whole ? "numeric" : "decimal";
        control.value = item.quantity;
        control.required = true;
        if (limited) control.max = item.quantity;
        field.append(control);
        return field;
    }
    function review(ids, kind) {
        const data = getData();
        const byId = new Map(data.items.map(i => [i.id,i]));
        const items = ids.map(id => byId.get(id));
        if (!ids.length || items.some(i => !i)) return error("The inventory changed. Refresh your selection.");
        const multiple = items.length > 1;
        panel("Review " + (multiple ? count(items.length) : name(items[0])), multiple);
        const choices = node("div",null,"pw-disposition");
        const help = node("p");
        const reason = select("Reason (optional)", []);
        const notes = node("label", "Notes (optional)");
        const memo = node("textarea");
        memo.maxLength = 500;
        memo.rows = 2;
        notes.append(memo);
        const footer = node("footer");
        const confirm = btn("", commit);
        footer.append(btn("Cancel",close), confirm);
        const list = node("div",null,"pw-review-list");
        const rows = items.map(item => {
            const row = node("div", null, "pw-review-item");
            const include = checkbox(name(item),true);
            const details = node("div");
            details.append(multiple ? include : node("strong",name(item)), node("p",
                [amount(item) + " available",item.storage_location_label,item.expiration_date &&
                    "Use by " + item.expiration_date].filter(Boolean).join(" · ")));
            if (item.restriction) details.append(node("span",item.restriction,"pw-warning"));
            const qty = quantity("Quantity",item,true);
            const shop = checkbox("Add to shopping list");
            const replacement = quantity("Replacement quantity",item,false);
            row.append(details,qty,shop,replacement);
            const sync = () => {
                const enabled = include.firstChild.checked;
                qty.lastChild.disabled = shop.firstChild.disabled = !enabled;
                replacement.hidden = !enabled || !shop.firstChild.checked;
                replacement.lastChild.disabled = replacement.hidden;
                row.classList.toggle("pw-skipped", !enabled);
            };
            qty.lastChild.oninput = () => {
                if (!replacement.lastChild.dataset.edited) replacement.lastChild.value = qty.lastChild.value;
            };
            replacement.lastChild.oninput = () => replacement.lastChild.dataset.edited = "true";
            include.onchange = () => { sync(); updateButton(); };
            shop.onchange = sync;
            sync();
            list.append(row);
            return {item,include,qty,shop,replacement};
        });
        function active() { return rows.filter(r => r.include.firstChild.checked); }
        function updateButton() {
            const n = active().length;
            confirm.disabled = !n;
            confirm.className = kind === "waste" ? "pw-danger" : "pw-primary";
            confirm.textContent = ({used:"Mark as Used Up",waste:"Throw Away",correction:"Remove Entry"})[kind] +
                (multiple ? " (" + n + ")" : "");
        }
        function choose(key) {
            kind = key;
            for (const button of choices.children) button.setAttribute("aria-pressed",String(button.dataset.kind === key));
            help.textContent = ({
                waste:"Counts as food waste. Restore from Trash within " + data.retention_days + " days.",
                correction:"Corrects inventory without recording waste. Restore from Trash within " + data.retention_days + " days.",
                used:"Records consumption and skips Trash. You can undo for " + data.undo_seconds + " seconds."
            })[key];
            reason.hidden = key === "used";
            const menu = reason.lastChild;
            menu.replaceChildren(new Option("No reason selected",""), ...data.reasons[key].map(r => new Option(r,r)));
            if (key === "waste" && items.every(isExpired)) menu.value = "Expired";
            updateButton();
        }
        function commit() {
            if (data !== getData()) return error("The inventory changed. Close this dialog and review your selection.");
            const chosen = active();
            for (const r of chosen) {
                if (!r.qty.lastChild.reportValidity() || !r.replacement.lastChild.reportValidity()) return;
            }
            const request = {action:"remove", revision:data.revision, kind, reason:reason.lastChild.value,
                notes:memo.value, items:chosen.map(r => ({
                    id:r.item.id, quantity:r.qty.lastChild.value, replace:r.shop.firstChild.checked,
                    replacement_quantity:r.replacement.lastChild.value,
                }))};
            const subject = chosen.length === 1 ? name(chosen[0].item) : count(chosen.length);
            submit(endpoint, request, result => notice(subject +
                (kind === "used" ? " marked as used." : " moved to Trash."), result, true));
        }
        for (const [key,label] of Object.entries(labels)) {
            const button = btn(label, () => choose(key));
            button.dataset.kind = key;
            choices.append(button);
        }
        choose(kind);
        const fields = node("div",null,"pw-review-fields");
        fields.append(reason,notes);
        body.append(choices,help,list,fields,node("p","Existing shopping items and foods flagged by your rules are skipped."),footer);
    }

    function confirmTrash(entries, action, empty = false) {
        const data = getData();
        const remove = action === "purge";
        const title = empty ? "Empty Trash" : remove ? "Delete permanently" : "Restore";
        panel(title + " · " + count(entries.length));
        body.append(node("p",remove ?
            "This permanently removes the selected items from Trash. You cannot undo this. Receipts and waste history are kept." :
            "Returns the original quantities and dates to inventory and reverses any waste recorded for these items."));
        const locations = {};
        const list = node("div",null,"pw-review-list");
        for (const entry of entries) {
            const row = node("div",null,"pw-recover");
            row.append(node("strong",name(entry)),node("p",[amount(entry),entry.storage_location_label,
                entry.expiration_date && "Use by " + entry.expiration_date].filter(Boolean).join(" · ")));
            if (entry.needs_location && !remove) {
                const newPlace = select("Original location is unavailable", [["","Choose a location"],
                    ...data.locations.map(l => [l.value,l.label])]);
                newPlace.lastChild.required = true;
                locations[entry.id] = newPlace.lastChild;
                row.append(newPlace);
            }
            list.append(row);
        }
        const footer = node("footer");
        footer.append(btn("Cancel",close),btn(title, () => {
            const replacements = {};
            for (const [id,field] of Object.entries(locations)) {
                if (!field.reportValidity()) return;
                replacements[id] = field.value;
            }
            submit(endpoint,{action, revision:data.revision, ids:entries.map(e => e.id),
                confirm:remove, locations:replacements}, result =>
                notice(count(result.count) + (remove ? " permanently deleted." : " restored."),result));
        }, remove ? "pw-danger" : "pw-primary"));
        body.append(list,footer);
    }

    const head = node("div",null,"pw-trash-head");
    const description = node("p");
    const empty = btn("Empty Trash", () => confirmTrash(getData().trash,"purge",true),"pw-danger");
    head.append(description,empty);
    const filters = node("div",null,"pw-trash-filters");
    const search = node("input");
    search.type = "search";
    search.placeholder = "Search Trash";
    search.setAttribute("aria-label","Search Trash");
    const filterButton = btn("Filters", () => {
        filterButton.setAttribute("aria-expanded",String(filterButton.getAttribute("aria-expanded") !== "true"));
    }, "pw-trash-toggle");
    filterButton.setAttribute("aria-expanded","false");
    const kind = select("Type",[["","All types"],["waste","Thrown away"],["correction","Removed entries"]]);
    const reason = select("Reason",[["","All reasons"]]);
    const location = select("Location",[["","All locations"]]);
    const sort = select("Sort",[["new","Newest first"],["old","Oldest first"],["name","Name A–Z"]],"new");
    filters.append(search,filterButton,kind,reason,location,sort);
    const controls = node("div",null,"pw-trash-controls");
    const all = checkbox("Select all");
    const totals = node("span");
    const actions = node("div",null,"pw-trash-ops");
    const picked = () => getData().trash.filter(e => checked.has(e.id));
    actions.append(btn("Restore selected", () => confirmTrash(picked(),"restore")),
        btn("Delete selected", () => confirmTrash(picked(),"purge"),"pw-danger"));
    controls.append(all,totals,actions);
    const rows = node("div",null,"pw-trash-rows");
    trash.append(head,filters,controls,rows);
    filters.oninput = draw;
    function draw() {
        const data = getData();
        const query = text(search.value);
        const applied = [kind,reason,location].filter(el => el.lastChild.value).length;
        filterButton.textContent = applied ? "Filters (" + applied + ")" : "Filters";
        const matches = data.trash.filter(e =>
            (!kind.lastChild.value || e.kind === kind.lastChild.value) &&
            (!reason.lastChild.value || e.reason === reason.lastChild.value) &&
            (!location.lastChild.value || e.storage_location_label === location.lastChild.value) &&
            text([name(e),e.product_name,e.notes,e.reason,e.storage_location_label].join(" ")).includes(query));
        matches.sort((a,b) => sort.lastChild.value === "name" ? name(a).localeCompare(name(b)) :
            (sort.lastChild.value === "new" ? -1 : 1) * a.removed_at.localeCompare(b.removed_at));
        const visible = new Set(matches.map(e => e.id));
        for (const id of checked) if (!visible.has(id)) checked.delete(id);
        rows.replaceChildren();
        controls.hidden = !matches.length;
        empty.disabled = !data.trash.length || matches.length !== data.trash.length;
        empty.title = empty.disabled && data.trash.length ? "Clear filters to empty all of Trash" : "";
        const update = () => {
            totals.textContent = checked.size ? checked.size + " selected" : count(matches.length);
            all.firstChild.checked = checked.size > 0 && checked.size === matches.length;
            all.firstChild.indeterminate = checked.size > 0 && checked.size < matches.length;
            actions.hidden = !checked.size;
        };
        all.onchange = () => {
            checked.clear();
            if (all.firstChild.checked) visible.forEach(id => checked.add(id));
            draw();
        };
        update();
        if (!matches.length) {
            const state = node("div",null,"pw-empty");
            state.append(node("h3",data.trash.length ? "No items match these filters." : "Trash is empty"),
                node("p",data.trash.length ? "Try a different name or reason." : "Discarded items and corrected entries will appear here."));
            if (data.trash.length) state.append(btn("Clear filters", () => {
                search.value = reason.lastChild.value = kind.lastChild.value = location.lastChild.value = "";
                draw();
            }));
            rows.append(state);
        }
        for (const e of matches) {
            const row = node("article",null,"pw-trash-row");
            const box = checkbox("Select " + name(e),checked.has(e.id));
            box.lastChild.className = "sr-only";
            box.onchange = () => {
                if (box.firstChild.checked) checked.add(e.id);
                else checked.delete(e.id);
                update();
            };
            const thumb = node("span",null,"pw-thumb");
            if (e.image_url) {
                const img = new Image();
                img.alt = "";
                img.loading = "lazy";
                img.onerror = () => img.remove();
                img.src = e.image_url;
                thumb.append(img);
            } else thumb.append(target.querySelector("svg").cloneNode(true));
            const info = node("div");
            info.append(node("strong",name(e)),node("p",[amount(e),e.storage_location_label,
                e.expiration_date && "Use by " + e.expiration_date].filter(Boolean).join(" · ")));
            if (e.notes) info.append(node("p",e.notes));
            const status = node("div");
            const days = Math.max(0,Math.ceil((Date.parse(e.recover_until)-Date.now())/86400000));
            status.append(node("strong",[e.kind === "waste" ? "Thrown away" : "Entry removed",e.reason].filter(Boolean).join(" · ")),
                node("p",new Date(e.removed_at).toLocaleDateString() + " · " + days + (days === 1 ? " day left" : " days left")));
            if (e.waste_value != null) status.append(node("p","Estimated waste " + e.waste_value.toFixed(2) +
                (e.currency ? " " + e.currency : " (currency unknown)")));
            const ops = node("div",null,"pw-trash-ops");
            ops.append(btn("Restore",() => confirmTrash([e],"restore")),
                btn("Delete",() => confirmTrash([e],"purge"),"pw-danger"));
            row.append(box,thumb,info,status,ops);
            rows.append(row);
        }
    }
    function render(tab) {
        const data = getData();
        find("[data-trash-count]").textContent = data.trash.length;
        trash.hidden = tab !== "trash";
        find(".pw-bin").hidden = !trash.hidden;
        checked.clear();
        cancelDrag();
        if (trash.hidden) return;
        description.textContent = "Items stay here for " + data.retention_days + " days. Only food thrown away counts as waste.";
        for (const [field,key,title] of [[reason,"reason","All reasons"],[location,"storage_location_label","All locations"]]) {
            const choices = [...new Set(data.trash.map(e => e[key]).filter(Boolean))].sort();
            const previous = field.lastChild.value;
            field.lastChild.replaceChildren(new Option(title,""),...choices.map(v => new Option(v,v)));
            if (choices.includes(previous)) field.lastChild.value = previous;
        }
        draw();
    }
    return {render, review, draggable, cancelDrag};
};
