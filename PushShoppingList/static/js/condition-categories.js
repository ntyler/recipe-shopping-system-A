"use strict";
// Category changes commit independently of the condition currently being edited.
window.createConditionCategories = function ({page, data, dropdown, usesDraft, apply, select, restore}) {
    const {key} = ConditionLibrary;
    const manager = page.querySelector("#hcCategoryManager");
    const editor = page.querySelector("#hcCategoryEditor");
    const form = editor.querySelector("form");
    const name = form.elements.label, replacement = form.elements.replacement;
    const error = form.querySelector("[role=alert]"), submit = form.querySelector("[type=submit]");
    const status = manager.querySelector("[role=status]");
    let origin, action, selected, pending = false, changed = false, returnTo;
    const count = category => data.records.filter(row => key(row.category) === key(category.name)).length;
    const usage = n => n + (n === 1 ? " condition" : " conditions");
    const options = () => data.categories.filter(c => c.id !== selected?.id).map(c => ({key:c.id, label:c.name}));
    function showReplacement(id) {
        replacement.value = id;
        replacement.textContent = options().find(c => c.key === id)?.label || "Choose a category";
        replacement.setAttribute("aria-label", "Reassign to, " + replacement.textContent);
        error.textContent = "";
    }
    dropdown.bind(replacement, {label:"Reassign to", options, select:showReplacement});

    function draw() {
        const list = manager.querySelector("tbody");
        list.replaceChildren();
        for (const category of data.categories) {
            const row = list.insertRow();
            row.dataset.id = category.id;
            row.insertCell().textContent = category.name;
            row.insertCell().textContent = usage(count(category));
            const cell = row.insertCell();
            for (const command of ["Rename", "Delete"]) {
                const button = document.createElement("button");
                button.type = "button";
                button.textContent = command;
                button.dataset.command = command;
                button.setAttribute("aria-label", command + " " + category.name);
                button.onclick = () => edit(command.toLowerCase(), category, button);
                cell.append(button);
            }
        }
    }
    function edit(next, category, caller) {
        action = next;
        selected = category;
        returnTo = caller;
        const removing = action === "delete", adding = action === "add";
        const n = adding ? 0 : count(category);
        const needsTarget = removing && (n > 0 || usesDraft(category.name));
        const title = adding ? "Add category" : removing ? "Delete category" : "Rename category";
        editor.querySelector("h2").textContent = title;
        submit.textContent = needsTarget ? "Reassign and delete" : title;
        submit.classList.toggle("hc-danger", removing);
        const impact = form.querySelector("p");
        if (adding) {
            impact.textContent = "This category will be available immediately. Save the condition separately to assign it.";
        } else {
            const summary = `“${category.name}” is used by ${usage(n)}. `;
            impact.textContent = summary + (removing ?
                (needsTarget ? "Choose a replacement for all uses, including any open draft. Deletion is permanent."
                    : "Permanently delete this unused category?") :
                "Renaming updates every use immediately, including archived conditions.");
        }
        name.closest("label").hidden = removing;
        name.value = category?.name || "";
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
                error.textContent = "Enter a category name without links or email addresses.";
                return name.focus();
            }
            if (data.categories.some(c => c.id !== selected?.id && key(c.name) === key(label))) {
                error.textContent = "A category with this name already exists.";
                return name.focus();
            }
        } else if (!replacement.closest("label").hidden && !replacement.value) {
            error.textContent = "Choose a replacement category.";
            return replacement.focus();
        }
        pending = true;
        error.textContent = "";
        for (const control of form.elements) control.disabled = true;
        let result;
        try {
            const response = await fetch("/api/master-data/health-conditions/categories", {
                method:"POST", headers:{"Content-Type":"application/json"},
                body:JSON.stringify({action, id:selected?.id, name:label, replacement:replacement.value,
                    confirm:removing, revision:data.revision, category_revision:data.category_revision})
            });
            result = await response.json();
            if (!response.ok || result.error || !Array.isArray(result.categories) || !Array.isArray(result.changed)) {
                error.textContent = result.error || "Unable to update categories. Check your access.";
                return;
            }
        } catch {
            error.textContent = "Could not update categories. Check your connection and try again.";
            return;
        } finally {
            pending = false;
            for (const control of form.elements) control.disabled = false;
        }
        apply(result);
        changed = true;
        if (action === "add") select(origin, result.name);
        if (manager.open) {
            draw();
            status.textContent = action === "add" ? "Category added." :
                (removing ? "Category deleted. " : "Category renamed. ") + usage(result.changed.length) + " updated.";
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
        changed = false;
        if (!manage) return edit("add", null, control);
        draw();
        status.textContent = "";
        manager.showModal();
    }
    return {actions: control => [
        ["+ Add category", () => open(control, false)],
        ["Manage categories…", () => open(control, true)]
    ]};
};
