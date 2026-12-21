(() => {
    // Rules are lazy-loaded and the editor rebuilds its rows on undo. Delegate
    // the same hover, focus and click-to-pin behavior to both surfaces.
    const trigger = el => el.closest?.("[data-dp-tip]");
    let owner, tip, pinned, timer, anchor;
    function dismiss() {
        clearTimeout(timer);
        if (!owner) return;
        if (tip.isConnected) tip.hidePopover?.();
        tip.hidden = true;
        if (owner.dataset.dpTip === "help") owner.setAttribute("aria-expanded","false");
        else tip.remove();
        owner = tip = anchor = null;
        pinned = false;
    }
    function explain(button) {
        clearTimeout(timer);
        if (button === owner) return;
        dismiss();
        owner = button;
        if (button.dataset.dpTip === "help") {
            tip = document.getElementById(button.getAttribute("aria-controls"));
            button.setAttribute("aria-expanded","true");
        } else {
            tip = document.createElement("div");
            tip.className = "dp-popover dp-badge-tip";
            tip.popover = "manual";
            tip.setAttribute("role","tooltip");
            tip.textContent = button.getAttribute("aria-description");
            button.after(tip);
        }
        tip.hidden = false;
        tip.showPopover?.();
        const rect = button.getBoundingClientRect();
        anchor = rect;
        const center = rect.left + (rect.width - tip.offsetWidth) / 2;
        const below = rect.bottom + 8;
        const above = rect.top - 8;
        const spaceBelow = innerHeight - below - 12;
        const spaceAbove = above - 12;
        tip.style.maxHeight = "";
        // Choose the side before constraining the panel. Fractional viewport
        // coordinates can otherwise round a fitted panel onto the smaller side.
        const openBelow = spaceBelow >= spaceAbove || tip.getBoundingClientRect().height <= spaceBelow;
        tip.style.maxHeight = Math.floor(openBelow ? spaceBelow : spaceAbove) + "px";
        tip.style.left = Math.max(12, Math.min(center, innerWidth - tip.offsetWidth - 12)) + "px";
        tip.style.top = (openBelow ? below : above - tip.offsetHeight) + "px";
    }
    document.addEventListener("pointerover", event => {
        if (event.pointerType !== "mouse" || pinned) return;
        const button = trigger(event.target);
        if (button) explain(button);
        else if (tip?.contains(event.target)) clearTimeout(timer);
    });
    document.addEventListener("pointerout", event => {
        if (!pinned && (trigger(event.target) || tip?.contains(event.target))) {
            clearTimeout(timer);
            timer = setTimeout(dismiss, 150);
        }
    });
    document.addEventListener("focusin", event => {
        const button = trigger(event.target);
        if (owner && owner !== button && !tip.contains(event.target)) dismiss();
        if (button?.matches(":focus-visible")) explain(button);
    });
    document.addEventListener("click", event => {
        const button = trigger(event.target);
        // Tool actions open another dialog and can forward the click to a hidden control.
        if (!button || button.dataset.dpTip === "action" || !button.getClientRects().length) {
            if (!tip?.contains(event.target)) dismiss();
        } else if (button === owner && pinned) dismiss();
        else {
            explain(button);
            pinned = true;
        }
    });
    document.addEventListener("keydown", event => {
        if (owner && event.key === "Escape") {
            event.preventDefault();
            event.stopPropagation();
            dismiss();
        }
    }, true);
    document.addEventListener("scroll", event => {
        if (!owner || tip.contains(event.target) || !event.target.contains?.(owner)) return;
        // A scroll into view may finish before pointerover, with its scroll event
        // delivered afterward. The tooltip is already at the correct coordinates.
        const rect = owner.getBoundingClientRect();
        if (rect.top !== anchor.top || rect.left !== anchor.left) dismiss();
    }, true);
    window.addEventListener("resize", dismiss);
})();

function createDietaryChecks(data) {
    const healthKinds = ["Medical condition", "Food allergy", "Food intolerance"];
    const detectedHealth = name => healthKinds.find(k =>
        data.dietary_kinds[k] && new RegExp(data.dietary_kinds[k], "i").test(name));
    const health = (kind, name) => healthKinds.includes(kind) || Boolean(detectedHealth(name));

    // Preview before the first write. The server independently checks these IDs on save.
    function eligibilityState(rules, meta) {
        const protectedIds = new Set(meta.profiles.filter(p=>health(p.kind,p.name)).flatMap(p=>p.rule_ids));
        for (const c of meta.conditions || []) for (const link of c.links) protectedIds.add(link.rule_id);
        const enabled = new Set(meta.profiles.filter(p=>p.enabled).flatMap(p=>p.rule_ids));
        const active = new Map();
        for (const [category, rows] of Object.entries(meta.rows)) rows.forEach((row,i) => {
            if (!row.paused && (row.independent || enabled.has(row.id))) {
                const {label,terms} = rules[category][i];
                active.set(row.id, {category,label,terms});
            }
        });
        return {protectedIds, active};
    }

    const initial = eligibilityState(data.food_rules, data.dietary);
    function eligibilityChecks(rules, meta) {
        const next = eligibilityState(rules, meta);
        const checks = [];
        for (const id of new Set([...initial.protectedIds, ...next.protectedIds])) {
            const before = initial.active.get(id), after = next.active.get(id);
            if (JSON.stringify(before) === JSON.stringify(after) ||
                ![before, after].some(v=>["require","avoid"].includes(v?.category))) continue;
            checks.push({...after || before, id, action:!after ? "Deactivate" : before ? "Change" : "Activate"});
        }
        return checks;
    }
    return {health, detectedHealth, eligibilityChecks};
}

function createDietaryProfiles(fields, data, categories, {record, message, sync, retry, organize, applyTool}) {
    const id = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2,"0")).join("");
    const title = key => categories[key][0];
    const {health, detectedHealth, eligibilityChecks} = createDietaryChecks(data);
    const names = value => value.trim().replace(/\s+/g," ").toLowerCase();
    const find = selector => flow.querySelector(selector);
    // Focused tools work on a disposable snapshot. Only an explicit Apply returns a change.
    const records = applyTool && Object.entries(data.dietary.rows).flatMap(([key,rows])=>
        rows.map((profileInfo,i)=>({key,profileInfo,rule:data.food_rules[key][i]})));
    const all = () => records || [...fields.querySelectorAll("[data-rules-food-row]")];
    const label = row => records ? row.rule.label : row.querySelector("[data-rules-food-label]").value;
    const group = row => records ? row.key : row.parentElement.dataset.rulesFoodList;
    const info = row => row.profileInfo ||= {id:id(), independent:true, origin:"manual"};
    const links = rid => profiles.filter(p => p.rule_ids.includes(rid));
    const activation = (meta, owners = links(meta.id)) => {
        const enabled = owners.filter(p => p.enabled);
        return {active:!meta.paused && (meta.independent || enabled.length > 0), enabled};
    };
    const choice = (attr, text, checked = false) =>
        `<label class="dp-check"><input type="checkbox" ${attr} ${checked ? "checked" : ""}>${escapeHtml(text)}</label>`;
    const button = (action, text, target = "") =>
        `<button type="button" data-profile-command="${action}" data-target="${target}">${text}</button>`;
    const options = (items, value) => items.map(([key, text]) =>
        `<option value="${escapeAttribute(key)}" ${key === value ? "selected" : ""}>${escapeHtml(text)}</option>`).join("");
    const privacy = "Remember this health condition and its associated rules";
    const privacyHelp = "Your settings will keep the dietary profile name, type and rule links. Use a private name to leave the condition’s name out.";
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
        if (records) {
            const rows = Object.fromEntries(Object.keys(data.dietary.rows).map(key=>[key,[]]));
            for (const row of records) rows[row.key].push(info(row));
            return {revision:data.dietary.revision,profiles,rows};
        }
        const rows = {};
        for (const list of fields.querySelectorAll("[data-rules-food-list]"))
            rows[list.dataset.rulesFoodList] = Array.from(list.children, info);
        return {revision:data.dietary.revision, profiles, rows};
    }

    function restore(state, accepted = []) {
        accepted.forEach(pid => consent.add(pid));
        profiles = state.profiles;
        for (const list of fields.querySelectorAll("[data-rules-food-list]")) {
            const rows = state.rows[list.dataset.rulesFoodList];
            [...list.children].forEach((row, i) => row.profileInfo = rows[i]);
        }
        draw();
    }

    function draw(expand = []) {
        const open = new Set([...expand, ...Array.from(panel.querySelectorAll("details[open]"), el => el.dataset.pid)]);
        panel.innerHTML = `<div class="dp-line"><h3>Dietary Profiles</h3>${button("new", "+ New Dietary Profile")}
            ${organize && all().length ? button("organize","✧ Organize Rules with AI") : ""}</div>
            ${profiles.length ? "" : "<p>Group related rules by dietary goal, health concern or personal preference.</p>"}
            ${profiles.map(p => `<details class="dp-box" data-pid="${p.id}" ${open.has(p.id) ? "open" : ""}>
                <summary>${escapeHtml(p.name)} <span class="dp-state" data-enabled="${p.enabled}">${p.enabled ? "Active" : "Disabled"}</span></summary>
                <p>${escapeHtml(p.kind)} · ${p.rule_ids.length} linked rule${p.rule_ids.length === 1 ? "" : "s"}</p>
                <div class="dp-actions">${button("edit","Edit Dietary Profile",p.id)}
                    ${button("toggle",p.enabled ? "Disable" : "Enable",p.id)}${button("remove","Remove Dietary Profile",p.id)}</div>
            </details>`).join("")}`;
        if (records) return;
        for (const row of all()) {
            const meta = info(row);
            const tags = links(meta.id).map(p => `<button type="button" class="dp-tag" data-dp-tip="profile"
                aria-description="${p.enabled ? "This dietary profile keeps the rule active." : "This dietary profile is disabled. Other enabled profiles or an independent assignment can keep this rule active."}">${escapeHtml(p.name)}${p.enabled ? "" : " · Disabled"}</button>`);
            const footer = row.querySelector(".dp-row") || document.createElement("div");
            footer.className = "dp-row";
            footer.innerHTML = tags.join("") + (meta.independent ? `<button type="button" class="dp-tag" data-dp-tip="independent"
                aria-description="This rule stays active even if you disable all its dietary profiles.">Independent</button>` : "") +
                (activation(meta).active ? "" : "<strong>Inactive</strong>") + button("assign","Assign to Dietary Profile",meta.id);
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
        if (applyTool) {
            const food = Object.fromEntries(Object.keys(data.food_rules).map(key=>[key,[]]));
            for (const row of records) food[row.key].push(row.rule);
            return applyTool(food,snapshot(),[...consent],text);
        }
        draw(expand);
        close();
        record(text);
        message(text + " in your draft. Save Changes to keep it.");
    }

    function edit(p, rid) {
        const seed = rid && all().find(row=>info(row).id === rid);
        const current = p || {id:id(), name:"", enabled:true, kind:"Dietary preference", rule_ids:seed ? [rid] : []};
        const entries = seed ? [seed, ...all().filter(row=>row !== seed)] : all();
        screen(p ? "Edit Dietary Profile" : "New Dietary Profile", `
            ${p ? "" : "<p>Give related rules a name so you can manage them together. Only the rules you select will be linked.</p>"}
            <label>Dietary Profile Name<input type="text" autocomplete="off" data-pname maxlength="80"
                value="${escapeAttribute(current.name)}" placeholder="e.g. Organic Lifestyle" aria-describedby="dpNameExamples"></label>
            <p id="dpNameExamples">Examples include Organic Lifestyle, Gluten-Free, Low Sodium and Personal Dietary Preference.</p>
            <label>Dietary Profile Type<select data-pkind>${options(Object.keys(data.dietary_kinds).map(k => [k,k]), current.kind)}</select></label>
            <div data-private hidden>${choice("data-remember",privacy)}<p>${privacyHelp}</p>${button("alias","Use private name")}</div>
            <fieldset><legend>Associated rules</legend>
                <p>Independent rules stay active even if you disable this dietary profile. Use Assign to Dietary Profile to change that. Removing the last link keeps a rule independent.</p>
                ${entries.map(row => choice(`data-link="${info(row).id}"`, title(group(row))+" · "+label(row), current.rule_ids.includes(info(row).id)) +
                    (row === seed ? choice("data-keep-independent","Keep this rule active even when the dietary profile is disabled",info(seed).independent) : "")).join("")}
            </fieldset>`, "Apply to draft", () => {
            const name = find("[data-pname]").value.trim().replace(/\s+/g," ");
            const kind = find("[data-pkind]").value;
            if (!name || profiles.some(other => other !== p && names(other.name) === names(name)))
                return message("Enter a distinct dietary profile name.",true);
            if (health(kind, name)) {
                if (!find("[data-remember]").checked) return message("Confirm storage of this private dietary profile.",true);
                consent.add(current.id);
            }
            const rule_ids = [...flow.querySelectorAll("[data-link]:checked")].map(el => el.dataset.link);
            Object.assign(current,{name, kind, rule_ids});
            if (!p) profiles.push(current);
            if (seed && rule_ids.includes(rid)) info(seed).independent = find("[data-keep-independent]").checked;
            for (const row of entries) if (!links(info(row).id).length) info(row).independent = true;
            done(p ? "Dietary profile updated" : "Dietary profile created",[current.id]);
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
        screen("Assign to Dietary Profile", `<strong class="dp-rule-name">${escapeHtml(label(row))}</strong>
            <div class="dp-independence">
                ${choice('data-independent aria-describedby="dpIndependentHelp"',"Keep active independently",meta.independent)}
                <p id="dpIndependentHelp">When enabled, this rule will continue to apply even if all its associated dietary profiles are disabled.</p>
            </div>
            <div>
                ${profiles.map(p => choice(`data-owner="${p.id}"`,p.name + (p.enabled ? "" : " · Disabled"),p.rule_ids.includes(meta.id))).join("")}
                ${button("new","Create a New Dietary Profile",meta.id)}
            </div>
            <div data-private hidden>${choice("data-remember","Save the selected dietary profile associations in my private settings.")}</div>
            <p data-impact-text role="status" aria-live="polite" aria-atomic="true"></p>`, "Apply to draft", () => {
            const independent = find("[data-independent]").checked;
            const owners = selected();
            if (!independent && !owners.length) return message("Select a dietary profile or keep the rule independent.",true);
            if (!find("[data-private]").hidden && !find("[data-remember]").checked)
                return message("Confirm the dietary profile assignment.",true);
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
            const owners = selected();
            const independent = find("[data-independent]").checked;
            const {active, enabled} = activation({...meta,independent}, owners);
            find("[data-private]").hidden = !owners.some(p => health(p.kind,p.name) && !p.rule_ids.includes(meta.id));
            find("[data-remember]").checked = false;
            const status = find("[data-impact-text]");
            status.dataset.active = String(active);
            find("[data-profile-command=commit]").disabled = !independent && !owners.length;
            if (meta.paused) status.textContent = "This rule is paused. Use Activation in All rules to resume it.";
            else if (independent) status.textContent = "✓ This rule will remain active independently.";
            else if (!owners.length) status.textContent = "Select a dietary profile or keep this rule active independently.";
            else if (!active) status.textContent = "○ This rule will be inactive because all selected dietary profiles are disabled.";
            else if (enabled.length === 1) status.textContent = `✓ This rule will be active through ${enabled[0].name}.`;
            else status.textContent = `✓ This rule will be active through ${enabled.length} dietary profiles. It will apply only once.`;
        };
        flow.querySelectorAll("[data-independent],[data-owner]").forEach(input=>input.oninput=refresh);
        refresh();
    }

    function removeRow(row) {
        const rid = info(row).id;
        for (const p of profiles) p.rule_ids = p.rule_ids.filter(value => value !== rid);
        if (records) records.splice(records.indexOf(row),1);
        else row.remove();
    }

    function confirmRemoval(row, fromDashboard = false) {
        const owners = links(info(row).id);
        if (!owners.length && !fromDashboard) return false;
        screen(owners.length ? "Remove this rule everywhere?" : "Remove this rule?", `<strong>${escapeHtml(label(row))}</strong>
            ${owners.length ? `
            <p>This removes the rule from all linked dietary profiles, including disabled ones. To remove a single link, choose Assign to Dietary Profile.</p>
            <ul>${owners.map(p=>`<li>${escapeHtml(p.name)}</li>`).join("")}</ul>` :
            "<p>This removes the independent rule from your draft. You can undo it before saving.</p>"}`,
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
        screen(verb+" Dietary Profile “"+p.name+"”?", `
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
                done(remove ? "Dietary profile removed" : "Dietary profile status updated");
            });
        const impact = () => {
            let confirm = false;
            const retain = find("[data-removal]")?.value === "retain";
            find("[data-effects]").innerHTML = affected.map(row=>{
                const sources = others(row).filter(other=>other.enabled).map(other=>other.name);
                if (info(row).independent || (retain && exclusive(row))) sources.push("independent");
                const deleted = remove && !retain && exclusive(row);
                const enabled = !info(row).paused && (sources.length > 0 || (!remove && !p.enabled));
                if ((deleted || enabled !== activation(info(row)).active) && ["require","avoid"].includes(group(row))) confirm = true;
                const effect = deleted ? "Delete" : enabled ? "Active" : "Inactive";
                return `<li>${escapeHtml(label(row))} · <strong>${effect}</strong> ${escapeHtml(sources.join(", "))}</li>`;
            }).join("") || "<li>No associated rules.</li>";
            find("[data-confirm-box]").hidden = !confirm;
            find("[data-confirm-impact]").checked = false;
        };
        if (remove) find("[data-removal]").oninput = impact;
        impact();
    }

    function previewChecks(rules, meta) {
        const checks = eligibilityChecks(rules, meta);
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

    // Match once per review. Subsequent edits belong to the user.
    function picker(entry, context, item, profile, rules, override) {
        const rec = recommendDietaryProfile({entry,context,item,profile,rules,profiles,health});
        const proposed = override?.id ?? rec.id ?? (rec.type==="new" ? "new" : "");
        const kind = override?.kind ?? rec.kind;
        const source = override ? "Manually selected" : {context:"Selected profile",existing:"Existing profile match",new:"Suggested new profile",
            ai:"AI recommended",independent:"Independent rule"}[rec.source];
        const ordered = [...profiles].sort((a,b)=>Number(b.id===rec.id)-Number(a.id===rec.id));
        const names = ordered.map(p=>[p.id,p.name+(p.enabled ? "" : " · Disabled")]);
        const newLabel = rec.type==="new" ? "New · "+rec.name : "Create a New Dietary Profile";
        const other = [...ordered].sort((a,b)=>Number(rec.additional.includes(b.id))-Number(rec.additional.includes(a.id)));
        return `<div class="dp-picker" data-new-id="${id()}" data-kind-name="${escapeAttribute(kind)}">
            <label><span class="dp-assignment-heading">Dietary Profile Assignment
                <span class="dp-basis" data-basis>${source}</span></span>
                <select data-destination-profile>
                    ${options([...names,["new",newLabel],["","Independent rule"]],proposed)}
                </select>
            </label>
            <small data-reason ${override ? "hidden" : ""}>${rec.source==="ai" ?
                (rec.confidence==="high" ? "High" : "Medium")+" grouping confidence · " : ""}${escapeHtml(rec.reason)}</small>
            <div data-new-name hidden>
                <label>Dietary Profile Name<input type="text" data-profile-name maxlength="80"
                    autocomplete="off" value="${escapeAttribute(override?.name ?? (rec.type==="new" ? rec.name : privateName))}"></label>
                <div class="dp-line"><small>${escapeHtml(kind)}</small>
                    <button type="button" data-use-alias>Use private name</button>
                </div>
            </div>
            <small data-associations hidden></small>
            <details data-additional hidden><summary>Additional profiles</summary>
                ${other.map(p=>choice(`data-also="${p.id}"`,p.name+(p.enabled?"":" · Disabled")+
                    (rec.additional.includes(p.id)?" · Suggested":""),override?.additional.includes(p.id))).join("")}
            </details>
            <div data-activation>${choice("data-rule-independent"+(override?.manual ? ` data-manual="${override.manual}"` : ""),
                "Keep active independently",override?.independent)}</div>
            <small data-assignment-info role="status"></small>
            <div data-storage hidden>${choice("data-store-profile",privacy)}<small>${privacyHelp}</small></div>
        </div>`;
    }

    function destination(card, context, matches) {
        const field = key=>card.querySelector("[data-"+key+"]");
        const select = field("destination-profile");
        const value = select.value;
        const name = field("profile-name").value.trim().replace(/\s+/g," ");
        const picker = card.querySelector(".dp-picker");
        if (value==="new") select.querySelector('[value="new"]').textContent=name ? "New · "+name : "Create a New Dietary Profile";
        const target = value === "new" ? {id:picker.dataset.newId,name,kind:picker.dataset.kindName,enabled:true}
            : profiles.find(p=>p.id===value);
        const existing = new Map(matches.flatMap(({row})=>row.owners.map(p=>[p.id,p])));
        const owners = new Map(existing);
        if (target) owners.set(target.id,target);
        const linked = field("associations");
        linked.hidden = !existing.size;
        linked.textContent = "Existing links · "+[...existing.values()].map(p=>p.name).join(", ");
        const more = field("additional");
        let available = 0, selected = 0;
        for (const input of more.querySelectorAll("[data-also]")) {
            const pid = input.dataset.also;
            const label = input.closest("label");
            label.hidden = pid===value || existing.has(pid);
            if (label.hidden) continue;
            available++;
            if (input.checked) {
                const p = profiles.find(p=>p.id===pid);
                if (p) owners.set(pid,p);
                selected++;
            }
        }
        more.hidden = !available;
        more.querySelector("summary").textContent = "Additional profiles"+(selected ? " ("+selected+")" : "");
        const added = [...owners.values()].filter(p=>!existing.has(p.id));
        const independent = field("rule-independent");
        const wasIndependent = matches.some(({row})=>row.info?.independent ?? row.independent);
        if (!independent.dataset.manual) independent.checked = matches.length ? wasIndependent : !value;
        if (!owners.size) independent.checked = true;
        field("activation").hidden = !owners.size;
        const paused = matches.some(({row})=>row.info?.paused || row.paused);
        const active = !paused && (independent.checked || [...owners.values()].some(p=>p.enabled));
        const sensitive = [...owners.values()].some(p=>health(p.kind,p.name)) || (context.medical && !!owners.size);
        const storage = added.some(p=>health(p.kind,p.name) || context.medical) ||
            (matches.length>1 && [...existing.values()].some(p=>health(p.kind,p.name)));
        field("new-name").hidden = value!=="new";
        field("storage").hidden = !storage;
        const consent = field("store-profile");
        const scope = JSON.stringify([name,value,[...owners.keys()],matches.map(m=>m.row.info?.id)]);
        if (consent.scope!==scope) consent.checked=false;
        consent.scope=scope;
        const error = value==="new" && (!name || profiles.some(p=>names(p.name)===names(name)))
            ? "Enter a distinct name or select an existing dietary profile."
            : storage && !consent.checked ? "Confirm private storage to apply this assignment." : "";
        const info = field("assignment-info");
        info.dataset.warning = String(!active || Boolean(error));
        info.textContent = [paused ? "This rule is paused. Use Activation in All rules to resume it." :
            !active ? "All linked profiles are disabled. This rule will be inactive." :
            independent.checked ? "This rule stays active even if all linked profiles are disabled." :
            "This rule applies while any linked profile is active.",error].filter(Boolean).join(" ");
        return {target,added,independent:independent.checked,changed:matches.length && wasIndependent!==independent.checked,
            sensitive,active,error};
    }

    function prepare(rules) {
        const state = snapshot();
        for (const [key,rows] of Object.entries(rules)) rows.forEach((row,i)=>{
            const meta = state.rows[key][i];
            row.info = {...meta};
            row.owners = links(meta.id);
        });
    }

    function apply(rules) {
        const created = [], touched = new Set();
        const ids = new Set();
        for (const rule of Object.values(rules).flat()) {
            const origin = rule.manual ? "manual" : rule.fromAI ? "ai" : "guidance";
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
            .map(([n,verb])=>`${n} dietary profile${n===1?"":"s"} ${verb}. `).join("");
        return {text, expand:[...touched]};
    }

    function command(action, target) {
        const p = profiles.find(item=>item.id===target);
        const row = () => all().find(item=>info(item).id === target);
        switch (action) {
            case "organize": return organize();
            case "new": return edit(null, target);
            case "edit": return edit(p);
            case "manage":
                edit(p);
                return find("[data-link]")?.focus();
            case "assign": return assign(row());
            case "independence":
                assign(row());
                return find("[data-independent]").focus();
            case "edit-rule":
                return row().querySelector("[data-rules-food-label]").focus();
            case "remove-rule": return confirmRemoval(row(), true);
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
