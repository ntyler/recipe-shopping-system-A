"use strict";
// Both lists save independently of the condition currently being edited.
window.createConditionChoices = function ({page, data, dropdown, usesDraft, apply, select, restore}) {
    const {key} = ConditionLibrary;
    const manager = page.querySelector("#hcCategoryManager");
    const editor = page.querySelector("#hcCategoryEditor");
    const form = editor.querySelector("form");
    const name = form.elements.label, replacement = form.elements.replacement;
    const error = form.querySelector("[role=alert]"), submit = form.querySelector("[type=submit]");
    const status = manager.querySelector("[role=status]");
    const fields = {
        category:{collection:"categories", path:"categories", label:"Category", noun:"category", plural:"categories"},
        kind:{collection:"kinds", path:"types", label:"Condition type", noun:"condition type", plural:"condition types"}
    };
    let spec, origin, action, selected, pending = false, changed = false, returnTo;
    const choices = () => data[spec.collection];
    const count = item => data.records.filter(row => key(row[origin.name]) === key(item.name)).length;
    const usage = n => n + (n === 1 ? " condition" : " conditions");
    const options = () => choices().filter(c => c.id !== selected?.id).map(c => ({key:c.id, label:c.name}));
    function showReplacement(id) {
        replacement.value = id;
        replacement.textContent = options().find(c => c.key === id)?.label || "Choose a " + spec.noun;
        replacement.setAttribute("aria-label", "Reassign to, " + replacement.textContent);
        error.textContent = "";
    }
    dropdown.bind(replacement, {label:"Reassign to", options, select:showReplacement});

    function draw() {
        const list = manager.querySelector("tbody");
        list.replaceChildren();
        for (const item of choices()) {
            const row = list.insertRow();
            row.dataset.id = item.id;
            row.insertCell().textContent = item.name;
            row.insertCell().textContent = usage(count(item));
            const cell = row.insertCell();
            for (const command of ["Rename", "Delete"]) {
                const button = document.createElement("button");
                button.type = "button";
                button.textContent = command;
                button.dataset.command = command;
                button.setAttribute("aria-label", command + " " + item.name);
                if (command === "Delete" && origin.name === "kind" && choices().length === 1) {
                    button.disabled = true;
                    button.title = "Add another condition type before removing the last one.";
                }
                button.onclick = () => edit(command.toLowerCase(), item, button);
                cell.append(button);
            }
        }
    }
    function edit(next, item, caller) {
        action = next;
        selected = item;
        returnTo = caller;
        const removing = action === "delete", adding = action === "add";
        const n = adding ? 0 : count(item);
        const needsTarget = removing && (n > 0 || usesDraft(origin.name, item.name));
        const title = (adding ? "Add " : removing ? "Delete " : "Rename ") + spec.noun;
        form.querySelector("[data-name-label]").textContent = spec.label + " name";
        editor.querySelector("h2").textContent = title;
        submit.textContent = needsTarget ? "Reassign and delete" : title;
        submit.classList.toggle("hc-danger", removing);
        const impact = form.querySelector("p");
        if (adding) {
            impact.textContent = `This ${spec.noun} will be available immediately. Save the condition separately to assign it.`;
        } else {
            const summary = `“${item.name}” is used by ${usage(n)}. `;
            impact.textContent = summary + (removing ?
                (needsTarget ? "Choose a replacement for all uses, including any open draft. Deletion is permanent."
                    : `Permanently delete this unused ${spec.noun}?`) :
                "Renaming updates every use immediately, including archived conditions.");
        }
        name.closest("label").hidden = removing;
        name.value = item?.name || "";
        replacement.closest("label").hidden = !needsTarget;
        showReplacement("");
        editor.showModal();
        const focus = removing ? (needsTarget ? replacement : form.querySelector("[data-cancel-category]")) : name;
        focus.focus({preventScroll:true});
        if (!removing) name.select();
    }
    form.onsubmit = async event => {
        event.preventDefault();
        if (pending) return;
        const label = name.value.trim().replace(/\s+/g, " ");
        const removing = action === "delete";
        if (!removing) {
            if (!key(label) || /@|https?:|www\./i.test(label)) {
                error.textContent = `Enter a ${spec.noun} name without links or email addresses.`;
                return name.focus();
            }
            if (choices().some(c => c.id !== selected?.id && key(c.name) === key(label))) {
                error.textContent = `A ${spec.noun} with this name already exists.`;
                return name.focus();
            }
        } else if (!replacement.closest("label").hidden && !replacement.value) {
            error.textContent = `Choose a replacement ${spec.noun}.`;
            return replacement.focus();
        }
        pending = true;
        error.textContent = "";
        for (const control of form.elements) control.disabled = true;
        let result;
        try {
            const response = await fetch("/api/master-data/health-conditions/" + spec.path, {
                method:"POST", headers:{"Content-Type":"application/json"},
                body:JSON.stringify({action, id:selected?.id, name:label, replacement:replacement.value,
                    confirm:removing, revision:data.revision, category_revision:data.category_revision, kind_revision:data.kind_revision})
            });
            result = await response.json();
            if (!response.ok || result.error || !Array.isArray(result.categories) ||
                    !Array.isArray(result.kinds) || !Array.isArray(result.changed)) {
                error.textContent = result.error || `Unable to update ${spec.plural}. Check your access.`;
                return;
            }
        } catch {
            error.textContent = `Could not update ${spec.plural}. Check your connection and try again.`;
            return;
        } finally {
            pending = false;
            for (const control of form.elements) control.disabled = false;
        }
        apply(result, origin.name);
        changed = true;
        if (action === "add") select(origin, result.name);
        if (manager.open) {
            draw();
            status.textContent = spec.label + (action === "add" ? " added." :
                (removing ? " deleted. " : " renamed. ") + usage(result.changed.length) + " updated.");
        }
        editor.close();
    };
    editor.oncancel = event => { if (pending) event.preventDefault(); };
    form.querySelector("[data-cancel-category]").onclick = () => editor.close();
    editor.onclose = () => {
        if (!manager.open) return restore(origin, changed);
        const target = returnTo?.isConnected ? returnTo :
            manager.querySelector(`tr[data-id="${selected?.id}"] [data-command=Rename]`);
        (target || manager.querySelector("[data-close-manager]")).focus({preventScroll:true});
    };
    manager.querySelector("[data-add-category]").onclick = e => edit("add", null, e.currentTarget);
    manager.querySelector("[data-close-manager]").onclick = () => manager.close();
    manager.onclose = () => restore(origin, changed);
    function open(control, manage) {
        origin = control;
        spec = fields[control.name];
        changed = false;
        if (!manage) return edit("add", null, control);
        manager.querySelector("h2").textContent = "Manage " + spec.plural;
        manager.querySelector("[data-add-category]").textContent = "+ Add " + spec.noun;
        manager.querySelector("table").setAttribute("aria-label", "Library " + spec.plural);
        manager.querySelector("th").textContent = spec.label;
        draw();
        status.textContent = "";
        manager.showModal();
    }
    return {actions: control => [
        ["+ Add " + fields[control.name].noun, () => open(control, false)],
        ["Manage " + fields[control.name].plural + "…", () => open(control, true)]
    ]};
};
