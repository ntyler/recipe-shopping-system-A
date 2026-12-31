(() => {
    const el = id => document.getElementById("diet" + id);
    const esc = escapeHtml;
    const patterns = JSON.parse(el("HealthPatterns").textContent);
    let library = JSON.parse(document.getElementById("dietaryLibraryData").textContent);
    const dialog = el("Dialog"), form = el("Form"), rules = el("Rules");
    const search = el("Search"), status = el("Status");
    const labels = {require:"Required", avoid:"Avoid", prefer:"Prefer", review:"Review"};
    const collator = new Intl.Collator(undefined, {numeric:true, sensitivity:"base"});
    let current, action, busy = false, hidden = false;
    try { hidden = localStorage.getItem("pantry.hideHealthDetails") === "true"; } catch {}
    const masked = p => hidden && p.sensitive;
    const linked = p => library.rules.filter(r => p.rule_ids.includes(r.id));


    const root = el("Rows").closest(".diet-library");
    const draftBar = el("Draft"), signal = window.masterEditor.signal;
    let saved, history;
    function reset(next) {
        saved = next;
        history = createEditHistory({...next,operations:[],consent:[]});
        library = history.current;
    }
    reset(library);
    const dirty = ()=>!!library.operations.length;
    const picker = DietaryProfileSelection.attach({
        root,pane:el("Rows"),start:root.querySelector("[data-profile-select]"),signal,
        enabled:()=>!busy,
        state:()=>({token:library,profiles:library.profiles,private:hidden,masked,sensitive:p=>p.sensitive,
            rules:library.rules.map(r=>({...r,key:r.category}))}),
        apply(result,op,label) {
            history.record({...library,profiles:result.profiles,rules:result.rules,
                operations:[...library.operations,op],consent:[...new Set([...library.consent,...result.consent])]},label);
            library = history.current;
            render();
            el("Message").textContent = label+" · Draft updated.";
        },
        editRule(id) {
            if (dirty()) {
                el("Message").textContent = "Save or discard the profile draft before opening Food Rules.";
                return;
            }
            const url = new URL(root.querySelector(".master-data-header a").href);
            url.searchParams.set("edit_food_rule",id);
            location.assign(url);
        }
    });

    function updateHistory() {
        draftBar.hidden = !dirty() && !history.next("redo");
        for (const b of draftBar.querySelectorAll("[data-move]")) {
            const entry = history.next(b.dataset.move);
            b.disabled = busy || !entry;
            b.title = entry?.label || "";
        }
        el("Commit").disabled = busy || !dirty();
        el("Discard").disabled = busy;
        window.workspaceHistory?.update();
    }
    function move(direction) {
        if (busy || dialog.open || !history.next(direction)) return false;
        picker.preserve(()=>{
            picker.clear();
            history.move(direction);
            library = history.current;
            render();
            el("Message").textContent = direction==="undo" ? "Change undone." : "Change redone.";
        });
        return true;
    }
    window.workspaceHistory?.register("dietaryProfiles",()=>({
        active:root.isConnected && !!root.getClientRects().length,exclusive:true,busy:busy || dialog.open,
        title:"Dietary Profiles · Draft",undo:history.entries("undo"),redo:history.entries("redo"),move
    }),signal);
    for (const b of draftBar.querySelectorAll("[data-move]")) b.onclick = ()=>move(b.dataset.move);
    el("Discard").onclick = ()=>{
        if (!busy && (!dirty() || confirm("Discard all unsaved profile changes?"))) picker.preserve(()=>{
            picker.clear();
            reset(saved);
            render();
            el("Message").textContent = "Draft discarded.";
        });
    };
    window.masterEditor.listen(window,"beforeunload",event=>{
        if (dirty() || busy) { event.preventDefault(); event.returnValue = ""; }
    });
    function notify() {
        if (window.BroadcastChannel) {
            const channel = new BroadcastChannel("pantry-food-rules");
            channel.postMessage("changed");
            channel.close();
        } else window.notifyFoodRuleChange?.();
    }
    el("Commit").onclick = async ()=>{
        if (busy || !dirty()) return;
        const before = dietaryActiveIds(saved.profiles,saved.rules);
        const after = dietaryActiveIds(library.profiles,library.rules);
        const confirmed = library.rules.filter(r=>before.has(r.id)!==after.has(r.id)).map(r=>r.id);
        busy = true;
        picker.clear();
        updateHistory();
        try {
            const response = await fetch(location.pathname,{method:"POST",
                headers:{"Content-Type":"application/json","X-Requested-With":"fetch"},
                body:JSON.stringify({revision:saved.revision,action:"batch",operations:library.operations,
                    consent:library.consent,confirmed})});
            const result = await response.json();
            if (signal.aborted) return;
            if (!result.ok) {
                el("Message").textContent = result.error || "Could not save. Your draft is still here.";
                return;
            }
            if (result.library.person!==saved.person) return location.reload();
            picker.preserve(()=>{reset(result.library);render();});
            el("Message").textContent = "Dietary profiles saved.";
            notify();
        } catch {
            el("Message").textContent = "Couldn't confirm the save. Reload to check your profiles.";
        } finally {
            busy = false;
            if (!signal.aborted) {picker.sync();updateHistory();}
        }
    };

    function render() {
        const query = search.value.trim().toLowerCase();
        const visible = library.profiles.filter(p => {
            if (status.value !== "all" && p.enabled !== (status.value === "active")) return false;
            if (masked(p)) return !query;
            return [p.name, p.kind, ...linked(p).map(r => r.label)].some(s => s.toLowerCase().includes(query));
        }).sort((a,b) => Number(masked(a)) - Number(masked(b)) ||
            (masked(a) ? 0 : collator.compare(a.name,b.name)));
        el("Privacy").hidden = !library.profiles.some(p => p.sensitive);
        el("Privacy").textContent = hidden ? "Show health details" : "Hide health details";
        el("Count").textContent = `${visible.length} of ${library.profiles.length} ${library.profiles.length===1?"profile":"profiles"}`;
        const open = new Set(Array.from(el("Rows").querySelectorAll("details[open]"),d=>d.closest("tr").dataset.id));
        el("Rows").innerHTML = visible.map(p => {
            const names = linked(p).map(r => esc(r.label));
            const usage = names.length > 1 ? `<details ${open.has(p.id)?"open":""}><summary>${names.length} rules</summary>
                <ul>${names.map(label => `<li>${label}</li>`).join("")}</ul></details>` : names[0] || "No rules";
            return `<tr data-id="${p.id}" ${masked(p)?"":`data-profile-row="${p.id}"`}>
                <th scope="row">${masked(p) ? "Private profile" : esc(p.name)}</th>
                <td data-label="Type">${masked(p) ? "Hidden" : esc(p.kind)}</td>
                <td data-label="Linked rules">${masked(p) ? "Hidden" : usage}</td>
                <td data-label="Status"><span class="diet-state ${p.enabled ? "is-active" : ""}">${p.enabled ? "Active" : "Inactive"}</span></td>
                <td><div class="diet-actions">${masked(p) ? "Details hidden" :
                    '<button type="button" data-action="update">Edit</button><button type="button" data-action="remove">Remove</button>'}</div></td>
            </tr>`;
        }).join("");
        el("Empty").hidden = !!visible.length;
        el("Empty").textContent = library.profiles.length ? "No matching profiles. Try another search or status." :
            "No dietary profiles yet. Create a profile to group food restriction rules.";
        picker.sync();
        updateHistory();
    }

    function updateForm() {
        el("Confirm").replaceChildren();
        el("Error").textContent = "";
        const chosen = Array.from(rules.querySelectorAll("input:checked"), input => input.value);
        el("RuleCount").textContent = `Linked rules (${chosen.length})`;
        const name = el("Name").value.trim().replace(/\s+/g," "), kind = el("Kind").value;
        const sensitive = Object.hasOwn(patterns, kind) ||
            Object.values(patterns).some(pattern => new RegExp(pattern,"i").test(name));
        const needsConsent = action !== "remove" && sensitive &&
            (name !== current?.name || kind !== current?.kind || chosen.some(id => !current.rule_ids.includes(id)));
        el("Consent").parentElement.hidden = !needsConsent;
        el("Consent").required = needsConsent;
        el("Consent").checked = false;
    }

    function openEditor(mode, profile) {
        if (busy) return;
        if (dirty()) {
            el("Message").textContent = "Save or discard the profile draft before editing an individual profile.";
            return;
        }
        picker.clear();
        current = profile;
        action = mode;
        const remove = mode === "remove";
        el("Title").textContent = {create:"New dietary profile", update:"Edit dietary profile", remove:"Remove dietary profile?"}[action];
        el("Fields").disabled = el("Fields").hidden = remove;
        el("Removal").hidden = !remove;
        el("Removal").textContent = remove ? `Remove “${profile.name}” from the profile list for ${library.person}? All food rules will be kept. Rules that lose their last profile will keep their current activation.` : "";
        el("Save").textContent = remove ? "Remove profile" : "Save profile";
        el("Save").classList.toggle("diet-danger", remove);
        el("Save").disabled = false;
        el("Reload").hidden = true;
        el("Name").value = profile?.name || "";
        el("Kind").value = profile?.kind || "Dietary preference";
        el("Enabled").value = profile?.enabled === false ? "inactive" : "active";
        rules.innerHTML = library.rules.map(r => `<label class="diet-check">
            <input type="checkbox" value="${r.id}" ${profile?.rule_ids.includes(r.id) ? "checked" : ""}>
            <span>${esc(r.label)}<small>${labels[r.category]}${r.paused ? " · Paused" : r.independent ? " · Independent" : ""}</small></span>
        </label>`).join("") || "<p>Add food restriction rules to link them here.</p>";
        updateForm();
        dialog.showModal();
        dialog.scrollTop = rules.scrollTop = 0;
        (remove ? form.querySelector("footer [data-close]") : el("Name")).focus();
    }

    form.onsubmit = async event => {
        event.preventDefault();
        if (busy) return;
        const payload = {revision:library.revision, action, id:current?.id,
            confirmed:Array.from(el("Confirm").querySelectorAll("input:checked"), input => input.value)};
        if (action === "remove") payload.confirm_remove = true;
        else Object.assign(payload, {name:el("Name").value, kind:el("Kind").value, enabled:el("Enabled").value === "active",
            rule_ids:Array.from(rules.querySelectorAll("input:checked"), input => input.value), consent:el("Consent").checked});
        busy = true;
        el("Save").disabled = el("Fields").disabled = true;
        try {
            const response = await fetch(location.pathname, {method:"POST",
                headers:{"Content-Type":"application/json", "X-Requested-With":"fetch"}, body:JSON.stringify(payload)});
            const result = await response.json();
            if (!result.ok) {
                el("Error").textContent = result.error;
                const checks = Array.isArray(result.checks) ? result.checks : [];
                el("Confirm").innerHTML = checks.map(c => `<label class="diet-check">
                    <input type="checkbox" required value="${c.id}">${esc(c.action)} “${esc(c.label)}” · ${esc(c.people)}
                </label>`).join("");
                el("Reload").hidden = response.status !== 409 || !!checks.length;
                el("Error").scrollIntoView({block:"center"});
                return;
            }
            if (!result.library.person || result.library.person !== library.person) return location.reload();
            reset(result.library);
            notify();
            dialog.close();
            if (action === "create") {
                search.value = "";
                status.value = "all";
            }
            render();
            el("Message").textContent = action === "remove" ? "Profile removed. Food rules kept." : "Dietary profile saved.";
        } catch {
            el("Error").textContent = "Couldn’t confirm the save. Reload to check your profiles.";
            el("Reload").hidden = false;
        } finally {
            busy = false;
            el("Fields").disabled = action === "remove";
            el("Save").disabled = !el("Reload").hidden;
        }
    };

    el("Fields").oninput = event => { if (event.target !== el("Consent")) updateForm(); };
    form.querySelectorAll("[data-close]").forEach(button => button.onclick = () => { if (!busy) dialog.close(); });
    dialog.oncancel = event => { if (busy) event.preventDefault(); };
    el("Rows").onclick = event => {
        const button = event.target.closest("[data-action]");
        if (button) openEditor(button.dataset.action, library.profiles.find(p => p.id === button.closest("tr").dataset.id));
    };
    el("Add").onclick = () => openEditor("create");
    el("Privacy").onclick = () => { hidden = !hidden; render(); };
    search.oninput = status.onchange = render;
    window.masterEditor.listen(window, "pageshow", event => { if (event.persisted) location.reload(); });
    render();
})();
