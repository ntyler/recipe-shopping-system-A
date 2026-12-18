// Only the grouping preference belongs in browser storage. Profiles live in the signed-in editor.
(() => {
    const key = "pantry.foodRuleView";
    function setView(view) {
        document.documentElement.dataset.foodRuleView = view;
        document.querySelectorAll("[data-profile-view]").forEach(button =>
            button.setAttribute("aria-pressed", String(button.dataset.profileView === view)));
    }
    let preferred = "profiles";
    try { if (localStorage.getItem(key) === "types") preferred = "types"; } catch {}
    setView(preferred);
    document.addEventListener("click", event => {
        const button = event.target.closest("[data-profile-view]");
        if (!button) return;
        preferred = button.dataset.profileView;
        setView(preferred);
        try { localStorage.setItem(key, preferred); } catch {}
    });
    document.addEventListener("rules-loaded", () => setView(preferred));
})();

function createDietaryProfiles(fields, data, categories, {record, message, sync, retry}) {
    const id = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2,"0")).join("");
    const title = key => categories[key][0];
    const healthKinds = ["Medical condition", "Food allergy", "Food intolerance"];
    const detectedHealth = name => healthKinds.find(k =>
        data.dietary_kinds[k] && new RegExp(data.dietary_kinds[k], "i").test(name));
    const health = (kind, name) => healthKinds.includes(kind) || Boolean(detectedHealth(name));
    const names = value => value.trim().replace(/\s+/g," ").toLowerCase();
    const find = selector => flow.querySelector(selector);
    const all = () => [...fields.querySelectorAll("[data-rules-food-row]")];
    const label = row => row.querySelector("[data-rules-food-label]").value;
    const group = row => row.parentElement.dataset.rulesFoodList;
    const info = row => row.profileInfo ||= {id:id(), independent:true, origin:"manual"};
    const links = rid => profiles.filter(p => p.rule_ids.includes(rid));
    const active = meta => meta.independent || links(meta.id).some(p => p.enabled);
    const choice = (attr, text, checked = false) =>
        `<label class="dp-check"><input type="checkbox" ${attr} ${checked ? "checked" : ""}>${escapeHtml(text)}</label>`;
    const button = (action, text, target = "") =>
        `<button type="button" data-profile-command="${action}" data-target="${target}">${text}</button>`;
    const options = (items, value) => items.map(([key, text]) =>
        `<option value="${escapeAttribute(key)}" ${key === value ? "selected" : ""}>${escapeHtml(text)}</option>`).join("");
    const privacy = "Remember this health condition and its associated rules";
    const privacyHelp = "Your settings will keep the profile name, type and rule links. Use a private name to leave the condition’s name out of the profile.";
    const privateName = "Personal dietary preference";
    let profiles = [], previousFocus, previousTop, commit;
    const consent = new Set();
    const panel = document.createElement("section");
    panel.className = "dp-panel";
    const flow = document.createElement("div");
    flow.className = "dp-flow";
    flow.hidden = true;
    fields.querySelector("[data-guide]").after(panel, flow);

    function snapshot() {
        const rows = {};
        for (const list of fields.querySelectorAll("[data-rules-food-list]"))
            rows[list.dataset.rulesFoodList] = Array.from(list.children, info);
        return {revision:data.dietary.revision, profiles, rows};
    }

    function restore(state) {
        profiles = state.profiles;
        for (const list of fields.querySelectorAll("[data-rules-food-list]")) {
            const rows = state.rows[list.dataset.rulesFoodList];
            [...list.children].forEach((row, i) => row.profileInfo = rows[i]);
        }
        draw();
    }

    function draw(expand = []) {
        const open = new Set([...expand, ...Array.from(panel.querySelectorAll("details[open]"), el => el.dataset.pid)]);
        panel.innerHTML = `<div class="dp-line"><h3>Health &amp; Dietary Profiles</h3>${button("new", "+ New Profile")}</div>
            ${profiles.length ? "" : "<p>Keep rules independent or group them by preference.</p>"}
            ${profiles.map(p => `<details class="dp-box" data-pid="${p.id}" ${open.has(p.id) ? "open" : ""}>
                <summary>${escapeHtml(p.name)} <span class="dp-state" data-enabled="${p.enabled}">${p.enabled ? "Active" : "Disabled"}</span></summary>
                <p>${escapeHtml(p.kind)} · ${p.rule_ids.length} linked rule${p.rule_ids.length === 1 ? "" : "s"}</p>
                <div class="dp-actions">${button("edit","Edit Profile",p.id)}
                    ${button("toggle",p.enabled ? "Disable" : "Enable",p.id)}${button("remove","Remove",p.id)}</div>
            </details>`).join("")}`;
        for (const row of all()) {
            const meta = info(row);
            const tags = links(meta.id).map(p => `<span class="dp-tag">${escapeHtml(p.name)}${p.enabled ? "" : " · Off"}</span>`);
            const footer = row.querySelector(".dp-row") || document.createElement("div");
            footer.className = "dp-row";
            footer.innerHTML = tags.join("") + (meta.independent && tags.length ? "<small>Independent</small>" : "") +
                (active(meta) ? "" : "<strong>Inactive</strong>") + button("assign","Assign to Profile",meta.id);
            row.append(footer);
        }
    }

    function close() {
        fields.classList.remove("dp-managing");
        flow.hidden = true;
        flow.replaceChildren();
        commit = null;
        message();
        sync();
        fields.scrollTop = previousTop;
        const back = previousFocus?.isConnected && fields.contains(previousFocus) ? previousFocus : panel.querySelector("button");
        back.focus({preventScroll:true});
    }

    function screen(heading, body, action, onApply) {
        previousFocus = document.activeElement;
        previousTop = fields.scrollTop;
        fields.classList.add("dp-managing");
        flow.hidden = false;
        commit = onApply;
        flow.innerHTML = `<h3 tabindex="-1">${escapeHtml(heading)}</h3>${body}
            <div class="dp-actions">${button("back","Back") }${button("commit", action)}</div>`;
        fields.scrollTop = 0;
        message();
        sync();
        find("h3").focus({preventScroll:true});
    }

    function done(text, expand = []) {
        draw(expand);
        close();
        record(text);
        message(text + " in your draft. Save Changes to keep it.");
    }

    function edit(p, rid) {
        const seed = rid && all().find(row=>info(row).id === rid);
        const current = p || {id:id(), name:"", enabled:true, kind:"Dietary preference", rule_ids:seed ? [rid] : []};
        const entries = seed ? [seed, ...all().filter(row=>row !== seed)] : all();
        screen(p ? "Edit Profile" : "New Profile", `
            <label>Display name<input type="text" autocomplete="off" data-pname maxlength="80" value="${escapeAttribute(current.name)}" placeholder="Personal dietary preference"></label>
            <label>Profile type<select data-pkind>${options(Object.keys(data.dietary_kinds).map(k => [k,k]), current.kind)}</select></label>
            <div data-private hidden>${choice("data-remember",privacy)}<p>${privacyHelp}</p>${button("alias","Use private name")}</div>
            <fieldset><legend>Associated rules</legend>
                <p>Removing a rule’s last link keeps it independent. Use Assign to Profile to change how a rule stays active.</p>
                ${entries.map(row => choice(`data-link="${info(row).id}"`, title(group(row))+" · "+label(row), current.rule_ids.includes(info(row).id)) +
                    (row === seed ? choice("data-keep-independent","Keep this rule active even when the profile is disabled",info(seed).independent) : "")).join("")}
            </fieldset>`, "Apply to draft", () => {
            const name = find("[data-pname]").value.trim().replace(/\s+/g," ");
            const kind = find("[data-pkind]").value;
            if (!name || profiles.some(other => other !== p && names(other.name) === names(name)))
                return message("Enter a distinct profile name.",true);
            if (health(kind, name)) {
                if (!find("[data-remember]").checked) return message("Confirm storage of this private profile.",true);
                consent.add(current.id);
            }
            const rule_ids = [...flow.querySelectorAll("[data-link]:checked")].map(el => el.dataset.link);
            Object.assign(current,{name, kind, rule_ids});
            if (!p) profiles.push(current);
            if (seed && rule_ids.includes(rid)) info(seed).independent = find("[data-keep-independent]").checked;
            for (const row of entries) if (!links(info(row).id).length) info(row).independent = true;
            done(p ? "Profile updated" : "Profile created",[current.id]);
        });
        const refresh = () => {
            find("[data-private]").hidden = !health(find("[data-pkind]").value,find("[data-pname]").value);
            find("[data-remember]").checked = false;
        };
        let autoKind = !p;
        find("[data-pname]").oninput = () => {
            if (autoKind) find("[data-pkind]").value = detectedHealth(find("[data-pname]").value) || current.kind;
            refresh();
        };
        find("[data-pkind]").oninput = () => { autoKind = false; refresh(); };
        if (seed) find(`[data-link="${rid}"]`).oninput = event => {
            find("[data-keep-independent]").disabled = !event.target.checked;
        };
        refresh();
    }

    function assign(row) {
        const meta = info(row);
        screen("Assign to Profile", `<strong>${escapeHtml(label(row))}</strong>
            <p>Enabled profiles and independent assignments keep a rule active. Only one matching rule is used.</p>
            ${choice("data-independent","Keep active independently",meta.independent)}
            ${profiles.map(p => choice(`data-owner="${p.id}"`,p.name + (p.enabled ? "" : " · Disabled"),p.rule_ids.includes(meta.id))).join("")}
            ${button("new","Create a new profile",meta.id)}
            <div data-private hidden>${choice("data-remember","Save the selected health profile associations in my private settings.")}</div>
            <p data-impact-text></p>`, "Apply to draft", () => {
            const independent = find("[data-independent]").checked;
            const owners = selected();
            if (!independent && !owners.length) return message("Select a profile or keep the rule independent.",true);
            if (!find("[data-private]").hidden && !find("[data-remember]").checked)
                return message("Confirm the health profile assignment.",true);
            meta.independent = independent;
            profiles.forEach(p => {
                if (owners.includes(p) && !p.rule_ids.includes(meta.id)) {
                    p.rule_ids.push(meta.id);
                    consent.add(p.id);
                } else if (!owners.includes(p)) p.rule_ids = p.rule_ids.filter(value => value !== meta.id);
            });
            done("Rule assignment updated",owners.map(p=>p.id));
        });
        const selected = () => profiles.filter(p => find(`[data-owner="${p.id}"]`).checked);
        const refresh = () => {
            find("[data-private]").hidden = !selected().some(p => health(p.kind,p.name) && !p.rule_ids.includes(meta.id));
            find("[data-remember]").checked = false;
            find("[data-impact-text]").textContent = find("[data-independent]").checked || selected().some(p=>p.enabled)
                ? "This rule will stay active." : "This rule would be inactive.";
        };
        flow.querySelectorAll("[data-independent],[data-owner]").forEach(input=>input.oninput=refresh);
        refresh();
    }

    function removeRow(row) {
        const rid = info(row).id;
        for (const p of profiles) p.rule_ids = p.rule_ids.filter(value => value !== rid);
        row.remove();
    }

    function confirmRemoval(row) {
        const owners = links(info(row).id);
        if (!owners.length) return false;
        screen("Remove this rule everywhere?", `<strong>${escapeHtml(label(row))}</strong>
            <p>This removes the rule from all linked profiles, including disabled ones. To remove only one link, choose Assign to Profile instead.</p>
            <ul>${owners.map(p=>`<li>${escapeHtml(p.name)}</li>`).join("")}</ul>`,
            "Remove rule from draft", () => {
                removeRow(row);
                done("Rule removed");
            });
        return true;
    }

    function changeProfile(p, remove) {
        const affected = all().filter(row=>p.rule_ids.includes(info(row).id));
        const others = row => links(info(row).id).filter(other => other !== p);
        const exclusive = row => !info(row).independent && !others(row).length;
        const verb = remove ? "Remove" : p.enabled ? "Disable" : "Enable";
        screen(verb+" "+p.name+"?", `
            ${remove ? `<label>What should happen to the rules?<select data-removal>
                <option value="retain">Keep exclusive rules as independent rules</option>
                <option value="exclusive">Delete exclusively associated rules</option></select></label>
                <p>Shared rules and independent rules are always retained.</p>` :
                "<p>Only active rules affect product selection. Saved links are preserved.</p>"}
            <ul data-effects></ul>
            <div data-confirm-box hidden>${choice("data-confirm-impact","I confirm these changes to active restrictions.")}</div>`,
            verb+" in draft", () => {
                if (!find("[data-confirm-box]").hidden && !find("[data-confirm-impact]").checked)
                    return message("Confirm the change to active restrictions.",true);
                if (remove) {
                    const retain = find("[data-removal]").value === "retain";
                    for (const row of affected) {
                        if (!exclusive(row)) continue;
                        if (retain) info(row).independent = true;
                        else removeRow(row);
                    }
                    profiles = profiles.filter(other=>other !== p);
                } else p.enabled = !p.enabled;
                done(remove ? "Profile removed" : "Profile status updated");
            });
        const impact = () => {
            let confirm = false;
            const retain = find("[data-removal]")?.value === "retain";
            find("[data-effects]").innerHTML = affected.map(row=>{
                const sources = others(row).filter(other=>other.enabled).map(other=>other.name);
                if (info(row).independent || (retain && exclusive(row))) sources.push("independent");
                const deleted = remove && !retain && exclusive(row);
                const enabled = sources.length > 0 || (!remove && !p.enabled);
                if ((deleted || enabled !== active(info(row))) && ["require","avoid"].includes(group(row))) confirm = true;
                const effect = deleted ? "Delete" : enabled ? "Active" : "Inactive";
                return `<li>${escapeHtml(label(row))} · <strong>${effect}</strong> ${escapeHtml(sources.join(", "))}</li>`;
            }).join("") || "<li>No associated rules.</li>";
            find("[data-confirm-box]").hidden = !confirm;
            find("[data-confirm-impact]").checked = false;
        };
        if (remove) find("[data-removal]").oninput = impact;
        impact();
    }

    // Preview before the first write. The server independently checks these IDs on save.
    function eligibilityState(rules, meta) {
        const protectedIds = new Set(meta.profiles.filter(p=>health(p.kind,p.name)).flatMap(p=>p.rule_ids));
        const enabled = new Set(meta.profiles.filter(p=>p.enabled).flatMap(p=>p.rule_ids));
        const active = new Map();
        for (const [category, rows] of Object.entries(meta.rows)) rows.forEach((row,i) => {
            if (row.independent || enabled.has(row.id)) {
                const {label,terms} = rules[category][i];
                active.set(row.id, {category,label,terms});
            }
        });
        return {protectedIds, active};
    }

    const initial = eligibilityState(data.food_rules, data.dietary);
    function previewChecks(rules, meta) {
        const next = eligibilityState(rules, meta);
        const checks = [];
        for (const id of new Set([...initial.protectedIds, ...next.protectedIds])) {
            const before = initial.active.get(id), after = next.active.get(id);
            if (JSON.stringify(before) === JSON.stringify(after) ||
                ![before, after].some(v=>["require","avoid"].includes(v?.category))) continue;
            checks.push({...after || before, id, action:!after ? "Deactivate" : before ? "Change" : "Activate"});
        }
        if (checks.length) confirmChecks(checks);
        return checks.length > 0;
    }

    function confirmChecks(checks) {
        screen("Confirm product eligibility changes", `<p>Review each change before saving. Required and Avoid rules affect which products qualify.</p>
            ${checks.map(check => choice("data-check-id", check.action+" · "+title(check.category)+" · "+check.label)).join("")}`,
            "Confirm and save", () => {
                if (find("[data-check-id]:not(:checked)")) return message("Confirm each change or go back.",true);
                close();
                retry(checks.map(c=>c.id));
            });
    }

    // Opt in per card. Do not prefill arbitrary intake text into a stored name.
    function picker(entry, context) {
        const kind = context.kind;
        const defaultName = /^hashimoto['’]?s?( disease| thyroiditis)?$/i.test(entry.text) ? "Hashimoto’s Disease" :
            /^gluten[- ]free$/i.test(entry.text) ? "Gluten-free" :
            /^diabetes$/i.test(entry.text) ? "Diabetes" : /^low sodium$/i.test(entry.text) ? "Low sodium" : privateName;
        return `<div class="dp-picker" data-new-id="${id()}">
            <label>Profile assignment<select data-destination-profile>
                <option value="">Independent rule</option>
                <option value="new">Create new profile</option>
                ${options(profiles.map(p=>[p.id,p.name+(p.enabled ? "" : " · Disabled")]))}
            </select></label>
            <div data-new-name hidden><label>Profile name<input type="text" data-profile-name maxlength="80"
                autocomplete="off" value="${escapeAttribute(defaultName)}"></label>
                <small>${escapeHtml(kind)}</small>
                <button type="button" data-use-alias>Use private name</button>
            </div>
            <div data-storage hidden>${choice("data-store-profile",privacy)}<small>${privacyHelp}</small></div>
            <small data-assignment-info></small>
        </div>`;
    }

    function destination(card, context) {
        const input = card.querySelector("[data-destination-profile]");
        const value = input.value;
        const name = card.querySelector("[data-profile-name]").value.trim().replace(/\s+/g," ");
        const target = value === "new" ? {id:card.querySelector(".dp-picker").dataset.newId, name, kind:context.kind, enabled:true}
            : profiles.find(p=>p.id===value);
        const sensitive = target && (context.medical || health(target.kind,target.name));
        card.querySelector("[data-new-name]").hidden = value !== "new";
        card.querySelector("[data-storage]").hidden = !sensitive;
        const error = value === "new" && (!name || profiles.some(p=>names(p.name)===names(name)))
            ? "Enter a distinct name or select an existing profile."
            : (sensitive && !card.querySelector("[data-store-profile]").checked)
                ? "Confirm private storage or choose Independent rule." : "";
        card.querySelector("[data-assignment-info]").textContent = error ||
            (target && !target.enabled ? "This profile is disabled. Only independently active or shared rules will apply." :
                value === "new" ? "" : target ? "This rule will be linked to the selected profile." :
                "No new profile information will be stored. Existing links are preserved.");
        return {target, error};
    }

    function prepare(rules) {
        const state = snapshot();
        for (const [key,rows] of Object.entries(rules)) rows.forEach((row,i)=>{
            const meta = state.rows[key][i];
            row.info = meta;
            row.owners = links(meta.id);
        });
    }

    function apply(rules) {
        const created = [], touched = new Set();
        const ids = new Set();
        for (const rule of Object.values(rules).flat()) {
            const origin = rule.fromAI ? "ai" : "guidance";
            const meta = rule.info ||= {id:id(), independent:rule.independent, origin};
            if (rule.operation && rule.operation !== "linked") meta.origin = origin;
            ids.add(meta.id);
            for (const owner of rule.owners) {
                let p = profiles.find(item=>item.id===owner.id || names(item.name)===names(owner.name));
                if (!p) {
                    p = {...owner,rule_ids:[]};
                    profiles.push(p);
                    created.push(p.id);
                }
                if (!p.rule_ids.includes(meta.id)) {
                    p.rule_ids.push(meta.id);
                    consent.add(p.id);
                    touched.add(p.id);
                }
                if (rule.operation) touched.add(p.id);
            }
        }
        for (const p of profiles) p.rule_ids = p.rule_ids.filter(rid => ids.has(rid));
        const updated = touched.size - created.length;
        const text = [[created.length,"created"], [updated,"updated"]].filter(([n])=>n)
            .map(([n,verb])=>`${n} profile${n===1?"":"s"} ${verb}. `).join("");
        return {text, expand:[...touched]};
    }

    function command(action, target) {
        const p = profiles.find(item=>item.id===target);
        switch (action) {
            case "new": return edit(null, target);
            case "edit": return edit(p);
            case "assign": return assign(all().find(row=>info(row).id === target));
            case "toggle":
            case "remove": return changeProfile(p, action === "remove");
            case "alias":
                find("[data-pkind]").oninput();
                find("[data-pname]").value = privateName;
                find("[data-pname]").oninput();
                break;
            case "commit": return commit();
            case "back": return close();
        }
    }

    restore(data.dietary);
    return {snapshot,restore,command,draw,close,active:()=>!flow.hidden,confirmRemoval,
        picker,destination,prepare,apply,confirmChecks,previewChecks,
        approvals:()=>[...consent].filter(pid=>profiles.some(p=>p.id===pid))};
}
