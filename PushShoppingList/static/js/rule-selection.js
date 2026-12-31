// Selection belongs to the mounted, editable person and never to a rendered row index.
function createRuleSelection({root,list,signal,draft,health,workspace,titles,effects,data,people,draftModel,model,render,onStart}) {
    const cards = ".fr-record[data-fr-id],tr.fd-rule[data-rid]";
    const key = el=>el.dataset.frId || el.dataset.rid;
    const rows = ()=>[...list.querySelectorAll(cards)];
    const starts = [...root.querySelectorAll("[data-rule-select]")];
    const esc = escapeHtml, attr = escapeAttribute;
    const selected = new Set();
    const chosen = ()=>[...selected].map(id=>model().byId.get(id)).filter(Boolean);
    const name = r=>r.label || "New rule";
    let picking = false, anchor, filtered = [], hidden = 0;
    const labels = {activate:"Activate rules",deactivate:"Deactivate rules",manage:"Manage rules",
        profiles:"Assign profiles",behavior:"Manage independent activation",type:"Change type",
        conditions:"Link health conditions",delete:"Remove selected rules",smart:"Smart selection",more:"More actions"};
    const button = (action,label=labels[action],disabled=false,style="")=>
        `<button type="button" data-batch="${action}" class="${style}" ${disabled?"disabled":""}>${label}</button>`;
    const bar = document.createElement("div");
    bar.className = "fr-pick-bar";
    bar.id = "rulePickBar";
    bar.hidden = true;
    bar.setAttribute("role","group");
    bar.setAttribute("aria-label","Selected food rules");
    bar.innerHTML = `<div><strong role="status"></strong>${button("more","⋯ More")}${button("cancel","Cancel")}</div>
        <div>${button("manage",labels.manage,false,"fr-primary")}${button("profiles")}</div>`;
    const primary = bar.querySelector(".fr-primary");
    const dialog = document.createElement("dialog");
    dialog.className = "fr-pick-dialog";
    dialog.setAttribute("aria-labelledby","ruleBatchTitle");
    document.body.append(bar,dialog);

    function refresh(items) {
        filtered = items;
        for (const el of starts) {
            el.hidden = !model().rules.length && !picking;
            el.setAttribute("aria-expanded",String(picking));
        }
        bar.hidden = !picking;
        root.classList.toggle("fr-picking",picking);
        if (!picking) return;
        for (const id of selected) if (!model().byId.has(id)) selected.delete(id);
        const n = selected.size, active = chosen().filter(r=>r.active).length;
        hidden = n-filtered.filter(r=>selected.has(r.id)).length;
        bar.querySelector("strong").textContent = n+" selected"+(hidden?" · "+hidden+" hidden":"");
        primary.dataset.batch = !n || (active && active<n) ? "manage" : active ? "deactivate" : "activate";
        primary.textContent = labels[primary.dataset.batch];
        primary.disabled = bar.querySelector("[data-batch=profiles]").disabled = !n;
    }
    function sync(items=filtered) {
        refresh(items);
        if (!picking && !list.querySelector("[data-rule-pick]")) return;
        for (const row of rows()) {
            const id = key(row);
            let box = row.querySelector("[data-rule-pick]");
            row.classList.toggle("fr-selected",selected.has(id));
            if (!picking) {
                box?.remove();
                continue;
            }
            if (!box) {
                box = document.createElement("button");
                box.type = "button";
                box.dataset.rulePick = "";
                box.setAttribute("role","checkbox");
                (row.cells?.[0] || row).prepend(box);
            }
            box.setAttribute("aria-label","Select "+name(model().byId.get(id)));
            box.setAttribute("aria-checked",String(selected.has(id)));
        }
    }
    const scroller = root.closest("[data-app-content]") || document.scrollingElement;
    function viewport() {
        const top = Math.max(0,scroller.getBoundingClientRect().top,
            ...[...root.querySelectorAll(".fd-draft,.fr-head,thead")].filter(el=>el.getClientRects().length &&
                el.getBoundingClientRect().top<=Math.max(0,scroller.getBoundingClientRect().top)+110)
                .map(el=>el.getBoundingClientRect().bottom));
        return {top,bottom:Math.min(innerHeight,scroller.getBoundingClientRect().bottom,
            bar.hidden ? innerHeight : bar.getBoundingClientRect().top)};
    }
    function visible() {
        const {top,bottom} = viewport();
        return rows().filter(el=>{
            const rect = el.getBoundingClientRect();
            return rect.height && rect.top<bottom && rect.bottom>top;
        });
    }
    // Anchor the first visible surviving rule. If filtering removes it, use the next
    // surviving neighbour, then the preceding one, without focusing the top of the page.
    function preserve(change) {
        const old = rows().filter(el=>el.getClientRects().length);
        const first = visible()[0], index = old.indexOf(first);
        const y = first?.getBoundingClientRect().top, top = scroller.scrollTop;
        change();
        const current = rows().filter(el=>el.getClientRects().length);
        const identity = el=>(el.closest("[data-group]")?.dataset.group || "")+"/"+key(el);
        const map = new Map(current.map(el=>[identity(el),el]));
        const order = index<0 ? [] : old.slice(index).concat(old.slice(0,index).reverse());
        const target = order.map(el=>map.get(identity(el))).find(Boolean) || current[index];
        if (target) scroller.scrollBy({top:target.getBoundingClientRect().top-y,behavior:"instant"});
        else scroller.scrollTop = top;
    }
    function clear() {
        if (!picking) return;
        dialog.close();
        picking = false;
        selected.clear();
        anchor = null;
        sync();
    }
    function cancel() {
        const focus = visible().find(el=>key(el)===anchor) || visible()[0];
        preserve(clear);
        (focus?.querySelector("button:enabled") ||
            starts.find(b=>b.getClientRects().length))?.focus({preventScroll:true});
    }
    function add(ids) {
        for (const id of ids) selected.add(id);
        sync();
    }
    function toggle(row,range=false) {
        const id = key(row);
        const order = range ? rows().filter(el=>el.getClientRects().length) : [];
        const i = order.findIndex(el=>key(el)===anchor), j = order.indexOf(row);
        if (!picking) onStart?.();
        picking = true;
        if (i>=0 && j>=0) add(order.slice(Math.min(i,j),Math.max(i,j)+1).map(key));
        else {
            if (selected.has(id)) selected.delete(id);
            else selected.add(id);
            sync();
        }
        anchor = id;
    }
    for (const el of starts) el.addEventListener("click",()=>{
        if (picking) return cancel();
        onStart?.();
        picking = true;
        sync();
    },{signal});
    const available = ()=>!model().busy && !root.querySelector(".fd-heading[inert]") && root.getClientRects().length && !root.closest("[inert],[hidden]");
    const active = ()=>picking && available();
    window.RecipeSelection.bind(list,{cards,links:"[data-rule-pick]",enabled:available,active,
        start:toggle,toggle,range:el=>toggle(el,true),cancel,signal,scroller});
    document.addEventListener("keydown",e=>{
        if (!active() || e.defaultPrevented || e.isComposing || !(e.ctrlKey || e.metaKey) || e.altKey ||
            e.key.toLowerCase()!=="a" || e.target.closest("input,textarea,select,[contenteditable]") ||
            document.querySelector("dialog[open],:popover-open")) return;
        e.preventDefault();
        add(filtered.map(r=>r.id));
    },{signal});
    const observer = new ResizeObserver(()=>{
        if (picking && !available()) clear();
    });
    observer.observe(root);
    // Inline edits lock the workspace until the form is applied or cancelled.
    const lock = new MutationObserver(()=>{ if (picking && !available()) clear(); });
    lock.observe(root.querySelector(".fd-heading"),{attributes:true,attributeFilter:["inert"]});
    window.addEventListener("pagehide",clear,{signal});
    signal.addEventListener("abort",()=>{
        observer.disconnect();
        lock.disconnect();
        bar.remove();
        dialog.remove();
    },{once:true});

    function show(title,html,footer="") {
        dialog.innerHTML = `<header><h2 id="ruleBatchTitle">${esc(title)}</h2>
            <button type="button" data-batch="close" aria-label="Close">×</button></header>
            <div class="fr-pick-body">${html}</div>
            ${footer?`<footer>${footer}</footer>`:""}`;
        if (!dialog.open) dialog.showModal();
        dialog.querySelector("header button").focus({preventScroll:true});
    }
    const counts = ()=>`<p>${selected.size} selected · ${chosen().filter(r=>r.active).length} active ·
        ${chosen().filter(r=>!r.active).length} inactive${hidden?` · ${hidden} hidden by filters`:""}</p>`;
    let choices;
    dialog.addEventListener("close",()=>{
        if (!dialog.open) {
            dialog.replaceChildren();
            choices = null;
        }
    },{signal});
    function menu(smart) {
        const ids = filtered.map(r=>r.id);
        const option = (label,keys)=>{
            const index = choices.push(keys)-1;
            return button("pick-"+index,esc(label)+`<span>${keys.length}</span>`,!keys.length);
        };
        choices = [];
        if (smart) {
            const categories = [
                ["Active",r=>r.active],["Inactive",r=>!r.active],["Manually paused",r=>r.paused],
                ["Independent",r=>r.independent],["Without profiles",r=>!r.owners.length],
                ["Needs attention",r=>workspace.quality.findings(r).length],
                ...Object.entries(titles).map(([k,v])=>[v,r=>r.key===k]),
                ...health.hidden?[]:[["Linked to conditions",r=>r.conditions.length],["Without conditions",r=>!r.conditions.length]]
            ];
            const profiles = model().profiles.map(p=>option(p.name+(p.enabled?"":" (disabled)"),
                filtered.filter(r=>r.owners.includes(p)).map(r=>r.id)));
            show(labels.smart,`<p>Add matching rules from the current results. Existing selections stay selected.</p>
                <div class="fr-choices">${categories.map(([label,test])=>option(label,filtered.filter(test).map(r=>r.id))).join("")}</div>
                ${profiles.length?`<h3>Dietary profiles</h3><div class="fr-choices">${profiles.join("")}</div>`:""}`,button("more","Back"));
            return;
        }
        const all = model().rules.map(r=>r.id);
        const inView = [...new Set(visible().map(key))];
        show(labels.more,`${counts()}<div class="fr-choices">${option("Select all",all)}
            ${option("Select visible",inView)}${option("Select filtered",ids)}${button("smart")}
            ${button("clear","Clear selection",!selected.size)}</div>
            <h3>Manage rules</h3><div class="fr-choices">
            ${["activate","deactivate","profiles","type","behavior","conditions"].map(action=>
                button(action,labels[action],!selected.size || (action==="conditions" && health.hidden))).join("")}</div>
            ${health.hidden?"<p>Show health details to manage condition links.</p>":""}`,
            button("delete",labels.delete,!selected.size,"fr-danger"));
    }

    const confirmButton = (action,text,disabled=false)=>button(action,text,disabled,"fr-primary");
    function configure(action) {
        const rules = chosen();
        if (health.hidden && (action==="delete" || action==="profiles")) {
            const privateProfile = draft.state().profiles.some(health.sensitive);
            const linked = draft.state().conditions.some(c=>c.links.some(l=>selected.has(l.rule_id)));
            if (privateProfile || (action==="delete" && linked)) {
                show(labels[action],"<p>Show health details first so you can review the affected profiles and links.</p>",button("close","Close"));
                return;
            }
        }
        if (action==="manage") {
            show(labels.manage,counts()+`<div class="fr-choices">
                ${button("activate","Activate all")}${button("deactivate","Deactivate all")}</div>`);
            return;
        }
        if (action==="activate" || action==="deactivate" || action==="delete") return review({action});
        let body = "", options, hint = "";
        const profiles = action==="profiles";
        if (profiles || action==="conditions") {
            const targets = profiles ? model().profiles : draft.state().conditions.filter(c=>!c.archived);
            if (!profiles && health.hidden) return;
            options = [["add","Add"],["remove","Remove"]];
            if (profiles) options.push(["replace","Replace"]);
            hint = profiles ? "Add or remove only the profiles you check. Replace keeps partially assigned profiles until you change their checkbox. Profile status stays the same." :
                "Add or remove only the links you check. New links are private, manual context. They do not verify a rule or change how products qualify.";
            body = targets.map(p=>{
                const count = rules.filter(r=>profiles ? p.rule_ids.includes(r.id) : p.links.some(l=>l.rule_id===r.id)).length;
                return `<label class="fr-choice"><input type="checkbox" data-target="${attr(p.id)}" data-count="${count}">
                    <span>${esc(p.name)}${profiles? (p.enabled?" · Enabled":" · Disabled"):""}</span>
                    <small>${count} of ${rules.length}</small></label>`;
            }).join("");
            if (profiles) body+=`<label class="fr-create">New dietary preference (optional)
                <input type="text" maxlength="80" placeholder="Profile name" autocomplete="off"></label>`;
            else if (!targets.length) body = "<p>Add a health condition in Manage Health Conditions first.</p>";
        } else if (action==="type") {
            options = Object.entries(titles);
            body = options.map(([k,title])=>`<p><b>${title} (${rules.filter(r=>r.key===k).length})</b> · ${esc(effects[k])}</p>`).join("");
            options = [["","Choose a type"],...options];
        } else {
            options = [["keep","Leave unchanged"],["independent","Independent"],["follow","Follow profiles"]];
            hint = "Independent rules run even if every profile is disabled. Following profiles requires an enabled profile to run. Paused rules stay paused.";
        }
        show(labels[action],counts()+`<label>Action<select data-mode>${options.map(([k,v])=>
            `<option value="${k}">${v}</option>`).join("")}</select></label>
            ${hint?`<p>${hint}</p>`:""}${body}<p role="alert"></p>`,
            button("close","Cancel")+confirmButton("preview","Review changes"));
        const mode = dialog.querySelector("[data-mode]");
        function reset() {
            const create = dialog.querySelector(".fr-create");
            if (create) create.hidden = mode.value==="remove";
            for (const el of dialog.querySelectorAll("[data-target]")) {
                const n = Number(el.dataset.count);
                el.indeterminate = n>0 && n<rules.length;
                el.checked = mode.value==="replace" && n===rules.length;
            }
        }
        reset();
        mode.onchange = reset;
        dialog.querySelector("[data-batch=preview]").onclick = ()=>{
            const warn = message=>dialog.querySelector("[role=alert]").textContent = message;
            const targets = [], preserve = [];
            for (const el of dialog.querySelectorAll("[data-target]")) {
                if (el.indeterminate) preserve.push(el.dataset.target);
                else if (el.checked) targets.push(el.dataset.target);
            }
            const name = dialog.querySelector(".fr-create:not([hidden]) input")?.value.trim().replace(/\s+/g," ");
            let newProfile;
            if (name) {
                if (/https?:\/\/|@|www\./i.test(name) || draft.state().profiles.some(p=>p.name.toLowerCase()===name.toLowerCase()))
                    return warn("Use a distinct name without links or contact details.");
                const id = Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,"0")).join("");
                newProfile = {id,name,enabled:true,kind:"Dietary preference",rule_ids:[]};
                targets.push(id);
            }
            if (!mode.value || mode.value==="keep") return warn("Choose a change to review.");
            if (["add","remove"].includes(mode.value) && !targets.length) return warn("Select at least one option.");
            review({action,mode:mode.value,targets,preserve,newProfile});
        };
    }
    function review(command) {
        const {action,mode} = command;
        const deleting = action==="delete";
        const plan = planFoodRuleBatch(draft,chosen(),command);
        const {changed,unchanged,skipped,independent,next} = plan;
        const {byId} = draftModel(next);
        const status = r=>!r?"Removed":r.paused?"Paused":r.active?"Active":"Inactive";
        const behavior = r=>r.independent?"Independent":"With profile";
        const profiles = r=>r?.owners.map(p=>p.name+(p.enabled?"":" (disabled)")).join(", ") || "None";
        const conditions = (state,id)=>state.conditions.filter(c=>c.links.some(l=>l.rule_id===id)).map(c=>c.name).join(", ") || "None";
        let eligibility = false, activated = 0, deactivated = 0, shared = false;
        const details = changed.map(r=>{
            const after = byId.get(r.id);
            if (r.active && !after?.active) deactivated++;
            if (!r.active && after?.active) activated++;
            if ((action==="type" || r.active!==after?.active) &&
                [r.key,after?.key].some(k=>k==="require" || k==="avoid")) eligibility = true;
            const lines = [status(r)+" → "+status(after)];
            if (action==="type") lines.push(titles[r.key]+" → "+titles[after.key]);
            if (after && r.independent!==after.independent) lines.push(behavior(r)+" → "+behavior(after));
            if (r.owners.length || after?.owners.length)
                lines.push("Profiles · "+profiles(r)+(action==="profiles"?" → "+profiles(after):""));
            if (!health.hidden && (action==="conditions" || r.conditions.length))
                lines.push("Conditions · "+conditions(draft.state(),r.id)+(action==="conditions"?" → "+conditions(next,r.id):""));
            const recipients = data.shared_with?.[r.id] || people?.appliesTo(r.id);
            if (recipients) lines.push("Applies to · "+recipients);
            const record = data.personal?.records.find(rec=>rec.id===r.id);
            shared ||= !!data.shared_with?.[r.id] || !!record && (record.everyone || record.recipients.some(pid=>pid!==record.owner));
            const conflicts = (after?.conflict || []).map(name);
            const duplicates = (after?.duplicate || []).map(name);
            return `<li><b>${esc(name(r))}</b>${lines.map(l=>`<div>${esc(l)}</div>`).join("")}
                ${conflicts.length?`<div class="fr-warn">Potential conflict with ${esc(conflicts.join(", "))}</div>`:""}
                ${duplicates.length?`<div class="fr-warn">Possible duplicate of ${esc(duplicates.join(", "))}</div>`:""}</li>`;
        }).join("");
        const check = text=>`<label class="fr-choice"><input type="checkbox" required><span>${text}</span></label>`;
        const title = labels[action]+(mode==="replace"?" · Replace":mode==="remove"?" · Remove":"");
        show(title,`<strong>${changed.length} changed · ${unchanged.length} unchanged · ${skipped.length} skipped</strong>
            <p>${activated} becoming active · ${deactivated} leaving active use${hidden?" · "+hidden+" selected outside filters":""}</p>
            ${eligibility?'<p class="fr-warn">Required and Avoid rules can change which products qualify.</p>':""}
            ${shared?'<p class="fr-warn">Shared rules may affect other people and their shopping lists. Check recipients below.</p>':""}
            ${command.newProfile?`<p>Create enabled dietary preference “${esc(command.newProfile.name)}”.</p>`:""}
            ${deleting?`<p class="fr-warn">Removal deletes the rules, reasons, sharing, and links for everyone using them. Profiles and conditions remain. To unlink only, use Assign profiles or Link health conditions.</p>`:""}
            ${action==="conditions" && mode==="remove"?"<p>Removing a link also removes its attached evidence. Rules and conditions stay in place.</p>":""}
            ${details?`<ul>${details}</ul>`:""}
            ${skipped.map(({r,reason})=>`<p>${esc(name(r))} · ${reason}</p>`).join("")}
            ${unchanged.length?`<details><summary>Unchanged (${unchanged.length})</summary>${esc(unchanged.map(name).join(", "))}</details>`:""}
            ${independent.length?check(independent.length===1 ? "Run this rule independently, even when its profiles are disabled." : "Run "+independent.length+" rules independently, even when their profiles are disabled."):""}
            ${deleting?check("Remove these rules and all their links from the draft."):""}
            <p>Review the draft before choosing Save Changes.</p><p role="alert"></p>`,
            button("close","Cancel")+button("apply",deleting?"Remove from draft":"Apply to draft",!changed.length,
                deleting?"fr-danger":"fr-primary"));
        const apply = dialog.querySelector("[data-batch=apply]");
        const update = ()=>apply.disabled = !changed.length || !!dialog.querySelector("input:required:not(:checked)");
        for (const el of dialog.querySelectorAll("input")) el.onchange = update;
        update();
        apply.onclick = ()=>{
            if (apply.disabled || !active()) return;
            if (!plan.apply(labels[command.action]+" ("+plan.changed.length+")")) {
                dialog.querySelector("[role=alert]").textContent = "The draft changed. Close and review your selection again.";
                apply.disabled = true;
                return;
            }
            dialog.close();
            preserve(()=>{
                clear();
                render(null,true);
            });
            root.querySelector("[data-table-action=undo]")?.focus({preventScroll:true});
        };
    }
    function act(event) {
        const action = event.target.closest("[data-batch]")?.dataset.batch;
        if (!action || action==="apply" || !active()) return;
        if (action==="close") return dialog.close();
        if (action==="cancel") return cancel();
        if (action==="more" || action==="smart") return menu(action==="smart");
        if (action==="clear" || action.startsWith("pick-")) {
            dialog.close();
            if (action==="clear") {
                selected.clear();
                anchor = null;
                sync();
            } else add(choices[Number(action.slice(5))]);
            return;
        }
        if (labels[action]) configure(action);
    }
    for (const el of [dialog,bar]) el.addEventListener("click",act,{signal});
    return {sync,refresh,clear,preserve};
}
