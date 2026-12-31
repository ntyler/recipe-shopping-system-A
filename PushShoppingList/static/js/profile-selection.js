// Profile selection is local to one editor and one person. Draft operations contain IDs only.
window.DietaryProfileSelection = (() => {
    "use strict";
    const esc = escapeHtml;
    const kinds = {require:"Required", avoid:"Avoid", review:"Review", prefer:"Prefer"};
    const actions = {activate:"Activate profiles", deactivate:"Deactivate profiles", manage:"Manage profiles",
        assign:"Assign food rules", compare:"Compare profiles", remove:"Remove selected profiles"};
    const button = (cmd,label=actions[cmd],disabled=false,style="") =>
        `<button type="button" data-ps="${cmd}" class="${style}" ${disabled?"disabled":""}>${label}</button>`;
    const names = items=>items.map(p=>esc(p.name)).join(", ");
    const status = p=>p.enabled ? "Active" : "Inactive";
    const byId = items=>new Map(items.map(item=>[item.id,item]));
    const ids = items=>items.map(item=>item.id);
    const ruleName = r=>`<b>${esc(r.label || "New rule")}</b> · ${kinds[r.key]}`;

    function analyze(data) {
        const {profiles,rules} = data;
        const active = data.active ?? dietaryActiveIds(profiles,rules);
        const mapped = new Map(rules.map(r=>[r.id,{...r,active:active.has(r.id),owners:[],issues:[]}]));
        for (const p of profiles) for (const id of p.rule_ids) mapped.get(id)?.owners.push(p);
        // Compare distinct IDs only. Sharing an existing rule is never a duplicate.
        const pairs = new Map(), index = new Map();
        for (const r of mapped.values()) {
            const terms = r.terms.map(dietaryComparisonTerm);
            const keys = new Set([...terms,...terms.map(dietaryFreeTerm).filter(Boolean),dietaryComparisonTerm(r.label)]);
            const candidates = new Set();
            for (const term of keys) {
                if (!term) continue;
                if (!index.has(term)) index.set(term,[]);
                for (const other of index.get(term)) candidates.add(other);
                index.get(term).push(r);
            }
            for (const other of candidates) {
                const reason = dietaryConflict(other,r);
                if (!reason) continue;
                const pair = {reason,a:other,b:r,active:other.active && r.active};
                pairs.set(other.id+"/"+r.id,pair);
                r.issues.push(pair);
                other.issues.push(pair);
            }
        }
        return {profiles, rules:mapped, active, pairs};
    }

    function plan(data, op) {
        const before = analyze(data), selected = new Set(op.ids);
        const changed = [], consent = [], unchanged = [], retained = [];
        const profiles = [];
        for (const p of data.profiles) {
            if (!selected.has(p.id)) {
                profiles.push(p);
                continue;
            }
            if (op.action==="remove") {
                changed.push(p);
                continue;
            }
            let next = p;
            if (op.action==="assign") {
                const chosen = new Set(op.rule_ids);
                const remaining = p.rule_ids.filter(id=>op.mode==="add" ||
                    (op.mode==="remove" ? !chosen.has(id) : chosen.has(id) || op.preserve.includes(id)));
                const extra = op.mode==="remove" ? [] : op.rule_ids.filter(id=>!p.rule_ids.includes(id));
                if (extra.length && data.sensitive(p)) consent.push(p.id);
                if (extra.length || remaining.length!==p.rule_ids.length)
                    next = {...p,rule_ids:[...remaining,...extra]};
            } else if (p.enabled!==(op.action==="activate")) next = {...p,enabled:!p.enabled};
            profiles.push(next);
            (next===p ? unchanged : changed).push(p);
        }
        const linked = new Set(profiles.flatMap(p=>p.rule_ids));
        const rules = data.rules.map(r=>{
            if (r.independent || linked.has(r.id) || !before.rules.get(r.id).owners.length) return r;
            retained.push(r.id);
            return {...r,independent:true,paused:!before.active.has(r.id)};
        });
        const after = analyze({profiles,rules});
        return {before,after,changed,unchanged,consent,retained,profiles,rules};
    }

    function attach({root, pane, start, signal, host, scroller, state, apply, editRule, enabled=()=>true, onStart, conditionActions}) {
        const selected = new Set();
        // Share gestures, selection, dialogs and assignment UI. Each domain owns its mutations.
        const labels = conditionActions ? {...actions,manage:"Manage conditions",compare:"Compare conditions",
            activate:"Restore conditions",deactivate:"Archive conditions",remove:"Remove selected conditions"} : actions;
        const key = el=>conditionActions ? el.dataset.conditionRow : el.dataset.profileRow;
        const cards = conditionActions ? "[data-condition-row]" : "[data-profile-row]";
        const filteredRows = ()=>[...pane.querySelectorAll(cards)].filter(el=>!el.closest("[hidden]"));
        const rows = ()=>filteredRows().filter(el=>el.getClientRects().length);
        const available = ()=>enabled() && !signal.aborted && root.getClientRects().length && !root.closest("[hidden],[inert]");
        const bar = document.createElement("div");
        bar.className = "ps-bar";
        bar.hidden = true;
        bar.setAttribute("role","group");
        bar.setAttribute("aria-label",conditionActions ? "Selected health conditions" : "Selected dietary profiles");
        bar.innerHTML = `<div><strong role="status"></strong>${button("more","⋯ More")}${button("cancel","Cancel")}</div>
            <div>${button("manage",labels.manage,true,"fr-primary")}${button("compare",labels.compare)}</div>`;
        const primary = bar.querySelector(".fr-primary");
        const dialog = document.createElement("dialog");
        dialog.className = "ps-dialog";
        (host || document.body).append(bar);
        document.body.append(dialog);
        if (!scroller) {
            for (let el=root.parentElement; el; el=el.parentElement) {
                if (["auto","scroll"].includes(getComputedStyle(el).overflowY)) { scroller=el; break; }
            }
            scroller ||= document.scrollingElement;
        }
        // At the bottom of a short list the browser clamps scrollTop as soon as
        // the toolbar gap disappears. Retain only the space needed by the anchor.
        const gapTarget = conditionActions && host ? scroller : root;
        function releaseGap() {
            const gap = parseFloat(gapTarget.style.getPropertyValue("--ps-end-gap"));
            if (gap && scroller.scrollHeight-scroller.clientHeight-scroller.scrollTop>=gap)
                gapTarget.style.removeProperty("--ps-end-gap");
        }
        scroller.addEventListener("scroll",releaseGap,{signal,passive:true});
        let picking = false, anchor, options = [], filtered = [], eligible = [], transaction;
        const chosen = ()=>eligible.filter(p=>selected.has(p.id));
        const active = ()=>picking && available();
        function sync() {
            const data = state();
            eligible = data.profiles.filter(p=>!data.masked(p));
            const index = byId(eligible);
            for (const id of selected) if (!index.has(id)) selected.delete(id);
            start.disabled = !eligible.length;
            if (!eligible.length || !enabled()) picking = false;
            if (!picking) {
                anchor = null;
                selected.clear();
                dialog.close();
                if (conditionActions) dialog.replaceChildren();
            }
            root.classList.toggle("ps-picking",picking);
            start.setAttribute("aria-pressed",String(picking));
            for (const row of pane.querySelectorAll(cards)) {
                const p = index.get(key(row));
                row.classList.toggle("ps-selected",!!p && selected.has(p.id));
                let box = row.querySelector("[data-profile-pick]");
                if (!picking || !p) { box?.remove(); continue; }
                if (!box) {
                    box = document.createElement("button");
                    box.type = "button";
                    box.dataset.profilePick = "";
                    if (conditionActions) box.dataset.conditionPick = "";
                    box.setAttribute("role","checkbox");
                    (row.cells?.[0] || row).prepend(box);
                }
                box.setAttribute("aria-label","Select "+p.name);
                box.setAttribute("aria-checked",String(selected.has(p.id)));
            }
            bar.classList.toggle("fr-pick-bar",picking);
            bar.hidden = !picking;
            if (!picking) return;
            filtered = filteredRows().map(key).filter(id=>index.has(id));
            const n = selected.size, count = chosen().filter(p=>p.enabled).length;
            const hidden = n - rows().filter(row=>selected.has(key(row))).length;
            bar.querySelector("strong").textContent = n+" selected"+(hidden?" · "+hidden+" hidden":"");
            primary.dataset.ps = !n || count && count<n ? "manage" : count ? "deactivate" : "activate";
            primary.textContent = labels[primary.dataset.ps];
            primary.disabled = !n;
            bar.querySelector("[data-ps=compare]").disabled = n<2;
        }
        function visible() {
            const rect = scroller.getBoundingClientRect();
            const top = Math.max(0,rect.top,...[...root.querySelectorAll(".fd-draft,thead")].map(el=>el.getBoundingClientRect().bottom));
            const bottom = Math.min(innerHeight,rect.bottom,bar.hidden ? innerHeight : bar.getBoundingClientRect().top);
            return rows().filter(row=>{
                const box = row.getBoundingClientRect();
                return box.top<bottom && box.bottom>top;
            });
        }
        function preserve(change) {
            const old = rows(), first = visible()[0], i = old.indexOf(first);
            const order = i<0 ? [] : old.slice(i).concat(old.slice(0,i).reverse()).map(key);
            const y = first?.getBoundingClientRect().top, top = scroller.scrollTop;
            change();
            if (!root.isConnected) return;
            const now = new Map(rows().map(row=>[key(row),row]));
            const target = order.map(id=>now.get(id)).find(Boolean);
            if (target) {
                const desired = scroller.scrollTop + target.getBoundingClientRect().top-y;
                const missing = desired - (scroller.scrollHeight-scroller.clientHeight);
                if (missing>0 && (!host || conditionActions) && !picking) {
                    const currentGap = parseFloat(gapTarget.style.getPropertyValue("--ps-end-gap")) || 0;
                    gapTarget.style.setProperty("--ps-end-gap",Math.ceil(missing+currentGap)+"px");
                }
                scroller.scrollTo({top:desired,behavior:"instant"});
            } else scroller.scrollTop = top;
        }
        function clear() {
            picking = false;
            sync();
        }
        function cancel() {
            const focus = visible().find(el=>key(el)===anchor) || visible()[0];
            preserve(clear);
            (focus?.querySelector("button:enabled") || (focus?.matches("summary") ? focus : start)).focus({preventScroll:true});
        }
        function begin() {
            onStart?.();
            gapTarget.style.removeProperty("--ps-end-gap");
            picking = true;
        }
        function add(items) {
            for (const id of items) selected.add(id);
            sync();
        }
        function toggle(row, range=false) {
            if (!picking) begin();
            const id = key(row), i = filtered.indexOf(anchor), j = filtered.indexOf(id);
            if (range && i>=0 && j>=0) add(filtered.slice(Math.min(i,j),Math.max(i,j)+1));
            else {
                if (selected.has(id)) selected.delete(id);
                else selected.add(id);
                sync();
            }
            anchor = id;
        }
        start.addEventListener("click",()=>{
            if (picking) return cancel();
            if (available()) preserve(()=>{begin();sync();});
        },{signal});
        RecipeSelection.bind(pane,{cards,links:"summary[data-profile-row],.fd-disclose,[data-profile-pick]",
            enabled:row=>available() && eligible.some(p=>p.id===key(row)),active,
            start:toggle,toggle,range:el=>toggle(el,true),cancel,signal,scroller,host});
        document.addEventListener("keydown",e=>{
            if (!active() || e.defaultPrevented || e.isComposing || dialog.open ||
                [...document.querySelectorAll("dialog[open],:popover-open")].some(el=>el!==host)) return;
            if (e.key==="Escape") { e.preventDefault(); cancel(); return; }
            if (!(e.ctrlKey || e.metaKey) || e.altKey || e.key.toLowerCase()!=="a" ||
                e.target.closest("input,textarea,select,[contenteditable]")) return;
            e.preventDefault();
            add(filtered);
        },{capture:true,signal});
        const pager = new MutationObserver(()=>{if (picking) sync();});
        pager.observe(pane,{subtree:true,attributes:true,attributeFilter:["data-off-page"]});
        const nav = !host && document.querySelector(".app-mobile-bottom-nav");
        const resize = new ResizeObserver(()=>{
            if (picking && !available()) clear();
            if (nav) bar.style.setProperty("--ps-nav",nav.getClientRects().length ?
                Math.max(0,innerHeight-nav.getBoundingClientRect().top)+"px" : "0px");
        });
        resize.observe(root);
        if (nav) resize.observe(nav);
        window.addEventListener("pagehide",clear,{signal});
        signal.addEventListener("abort",()=>{
            gapTarget.style.removeProperty("--ps-end-gap");
            root.classList.remove("ps-picking");
            pager.disconnect();
            resize.disconnect();
            bar.remove();
            dialog.remove();
        },{once:true});

        function show(title,body,footer="") {
            dialog.classList.add("fr-pick-dialog");
            dialog.setAttribute("aria-label",title);
            dialog.innerHTML = `<header><h2 tabindex="-1">${esc(title)}</h2>${button("close","×")}</header>
                <div class="fr-pick-body">${body}</div>${footer?`<footer>${footer}</footer>`:""}`;
            dialog.querySelector("header button").setAttribute("aria-label","Close");
            if (!dialog.open) dialog.showModal();
            dialog.querySelector("h2").focus({preventScroll:true});
        }
        function menu(smart) {
            const data = state(), model = analyze(data);
            const byProfile = byId(eligible);
            const candidates = filtered.map(id=>byProfile.get(id));
            options = [];
            function choice(label,items) {
                const cmd = "pick-"+options.push(items);
                return button(cmd,`${esc(label)} <span>${items.length}</span>`,!items.length);
            }
            function match(label,test) {
                return choice(label,ids(candidates.filter(p=>test(p,p.rule_ids.map(id=>model.rules.get(id))))));
            }
            if (custom) return custom.menu({smart,model,match,choice,all:ids(eligible),filtered,
                visible:visible().map(key).filter(id=>filtered.includes(id))});
            if (smart) {
                show("Smart selection",`<p>Add matching profiles from the filtered results to your selection.</p>
                    <div class="fr-choices">
                    ${match("Active",p=>p.enabled)}${match("Inactive",p=>!p.enabled)}
                    ${[...new Set(eligible.map(p=>p.kind))].map(kind=>match(kind,p=>p.kind===kind)).join("")}
                    ${match("No rules",(_,rs)=>!rs.length)}
                    ${match("Active rules",(_,rs)=>rs.some(r=>r.active))}
                    ${match("Inactive rules",(_,rs)=>rs.some(r=>!r.active))}
                    ${match("Shared rules",(_,rs)=>rs.some(r=>r.owners.length>1))}
                    ${match("Potential conflicts",(_,rs)=>rs.some(r=>r.issues.some(i=>i.reason==="Contradiction")))}
                    ${match("Needs attention",(_,rs)=>!rs.length || rs.some(r=>r.issues.length || !r.active))}
                    ${data.private ? "" : match("Linked to conditions",(_,rs)=>rs.some(r=>r.conditions.length))+
                        match("No condition links",(_,rs)=>!rs.some(r=>r.conditions.length))}
                    </div>`,button("more","Back"));
                return;
            }
            const none = !selected.size;
            show("Profile actions",`<div class="fr-choices">
                ${button("activate",actions.activate,none)}${button("deactivate",actions.deactivate,none)}
                ${button("assign",actions.assign,none)}${button("compare",actions.compare,selected.size<2)}</div>
                <p>Health conditions are linked through food rules. Manage those links in Food Rules.</p>
                <h3>Selection</h3><div class="fr-choices">
                ${choice("Select all",ids(eligible))}${choice("Select visible",visible().map(key).filter(id=>filtered.includes(id)))}
                ${choice("Select filtered",filtered)}${button("smart","Smart selection")}
                ${button("clear","Clear selection",none)}</div><hr>
                ${button("remove",actions.remove,none,"fr-danger")}`);
        }

        function compare(tab="overview") {
            const data = state(), model = analyze(data);
            const owners = r=>r.owners.filter(p=>selected.has(p.id));
            const linked = [...model.rules.values()].filter(r=>owners(r).length);
            const issues = [...model.pairs.values()].filter(({a,b})=>owners(a).length && owners(b).length);
            const tabs = {overview:"Overview",shared:"Shared rules",unique:"Unique rules",issues:"Potential conflicts"};
            function describe(r) {
                return `${ruleName(r)} · ${r.paused?"Paused":r.active?"Active":"Inactive"}${r.independent?" · Independent":""}
                    <div>${names(owners(r))}</div>`;
            }
            const entry = r=>`<li>${describe(r)}${editRule ? button("rule-"+r.id,"Open rule") : ""}</li>`;
            const summary = chosen().map(p=>{
                const rules = p.rule_ids.map(id=>model.rules.get(id)), n = rules.filter(r=>r.active).length;
                return `<li><b>${esc(p.name)}</b> · ${status(p)}<div>${esc(p.kind)}</div>
                    <div>${rules.length} total · ${n} active · ${rules.length-n} inactive · ${rules.filter(r=>r.independent).length} independent</div></li>`;
            }).join("");
            const content = tab==="overview" ? summary : tab==="issues" ?
                issues.map(({a,b,reason,active})=>`<li><strong class="fr-warn">${reason} · ${active?"Both active":"Not both active"}</strong>
                    <div>${describe(a)}</div><div>${describe(b)}</div></li>`).join("") :
                linked.filter(r=>(owners(r).length>1)===(tab==="shared")).map(entry).join("");
            show(actions.compare,`<p>${selected.size} profiles · ${linked.length} distinct rules · ${linked.filter(r=>r.active).length} active</p>
                <div class="fr-choices ps-tabs">${Object.entries(tabs).map(([k,v])=>button("tab-"+k,v,false,k===tab?"fr-primary":"")).join("")}</div>
                ${tab==="issues"?"<p>Similar wording and conflicting terms are flagged for review. No rules are merged.</p>":""}
                <ul>${content || "<li>No matches across these profiles.</li>"}</ul>`,button("close","Done"));
        }

        function assign(mode="add") {
            const data = state(), model = analyze(data);
            const n = selected.size;
            const descriptions = {add:"Choose rules to add wherever missing.",
                remove:conditionActions ? "Choose rules to unlink from these conditions." : "Choose rules to unlink from these profiles.",
                replace:"Checked rules apply to everyone selected. Mixed rules keep their current links until you change them. Unchecked rules will be unlinked."};
            const choices = [...model.rules.values()].map(r=>{
                const count = r.owners.filter(p=>selected.has(p.id)).length;
                const fixed = mode==="add" && count===n || mode==="remove" && count===0;
                return `<label class="fr-choice"><input type="checkbox" value="${r.id}" ${fixed?"disabled":""}
                    ${count===n && mode!=="remove"?"checked":""} data-mixed="${!!count && count<n}">
                    <span>${ruleName(r)}<br>${r.paused?"Paused":r.active?"Active":"Inactive"}${r.independent?" · Independent":""}</span>
                    <small>${count} of ${n}</small></label>`;
            }).join("");
            show(labels.assign,`<label>Assignment<select>${["add","remove","replace"].map(m=>
                `<option value="${m}" ${mode===m?"selected":""}>${m[0].toUpperCase()+m.slice(1)}</option>`).join("")}</select></label>
                <p>${descriptions[mode]}${conditionActions && mode!=="remove" && chosen().some(c=>c.archived)?" Archived conditions will be skipped.":""}</p>
                <input type="text" placeholder="Search food rules" aria-label="Search food rules">
                <p data-empty hidden>No matching food rules.</p>${choices}`,
                button("close","Cancel")+button("review","Review changes",false,"fr-primary"));
            dialog.querySelector("select").onchange = e=>assign(e.target.value);
            const boxes = [...dialog.querySelectorAll("input[type=checkbox]")];
            const reviewButton = dialog.querySelector("[data-ps=review]");
            const update = ()=>reviewButton.disabled = !boxes.length || mode!=="replace" &&
                !boxes.some(el=>!el.disabled && el.checked);
            for (const box of boxes) {
                box.indeterminate = box.dataset.mixed==="true";
                box.onchange = update;
            }
            update();
            dialog.querySelector("[data-empty]").hidden = !!boxes.length;
            dialog.querySelector("input[type=text]").oninput = e=>{
                const q = e.target.value.toLowerCase().trim();
                for (const el of boxes) {
                    const r = model.rules.get(el.value);
                    el.parentElement.hidden = ![r.label,kinds[r.key],...r.terms].join(" ").toLowerCase().includes(q);
                }
                dialog.querySelector("[data-empty]").hidden = boxes.some(el=>!el.parentElement.hidden);
            };
            reviewButton.onclick = ()=>review({action:"assign",mode,
                rule_ids:boxes.filter(el=>el.checked && !el.disabled).map(el=>el.value),
                preserve:mode==="replace" ? boxes.filter(el=>el.indeterminate).map(el=>el.value) : []});
        }

        function review(op) {
            if (custom) return custom.review(op);
            const data = state();
            op.ids = ids(chosen());
            const result = plan(data,op);
            const {before,after,changed,unchanged,retained,consent} = result;
            const removing = op.action==="remove";
            const changedIds = new Set(ids(changed));
            const next = byId(result.profiles);
            const affected = [...before.rules.values()].filter(r=>
                [...r.owners,...after.rules.get(r.id).owners].some(p=>changedIds.has(p.id)));
            const added = affected.filter(r=>!r.active && after.active.has(r.id));
            const lost = affected.filter(r=>r.active && !after.active.has(r.id));
            const hard = [...added,...lost].some(r=>["avoid","require"].includes(r.key));
            const activeIssues = (a,b)=>[...a.pairs].filter(([id,i])=>i.active && i.reason==="Contradiction" && !b.pairs.get(id)?.active)
                .map(([,i])=>esc(i.a.label)+" / "+esc(i.b.label));
            const introduced = activeIssues(after,before), resolved = activeIssues(before,after);
            const details = affected.map(r=>{
                const now = after.rules.get(r.id);
                const reasons = [];
                if (now.paused) reasons.push("Paused");
                if (now.independent) reasons.push("Independent");
                const others = now.owners.filter(p=>p.enabled && !changedIds.has(p.id));
                if (now.active && others.length) reasons.push("Also active through "+
                    others.map(p=>data.masked(p)?"a private profile":esc(p.name)).join(", "));
                if (retained.includes(r.id)) reasons.push("Last profile removed · kept independently"+(now.paused?" and paused":""));
                const links = rule=>names(rule.owners.filter(p=>changedIds.has(p.id))) || "None";
                return `<li>${ruleName(r)} · ${r.active?"Active":"Inactive"} → ${now.active?"Active":"Inactive"}
                    <div>${r.owners.length>1?"Shared":r.owners.length?"Exclusive":"Unassigned"} · ${links(r)}${links(r)!==links(now)?" → "+links(now):""}</div>
                    <div>${reasons.join(" · ")}</div>
                    ${!data.private && r.conditions.length?`<div>Conditions · ${r.conditions.map(esc).join(", ")}</div>`:""}
                    ${r.people?`<div>Applies to · ${esc(r.people)}${r.lists?" · "+r.lists+" assigned shopping lists":""}</div>`:""}</li>`;
            }).join("");
            const hidden = op.ids.filter(id=>!filtered.includes(id)).length;
            const checkbox = label=>`<label class="fr-choice"><input type="checkbox" required><span>${label}</span></label>`;
            const title = actions[op.action]+(op.mode?" · "+op.mode:"");
            show(title,`<strong>${changed.length} changed · ${unchanged.length} unchanged · 0 skipped</strong>
                ${hidden?`<p class="fr-warn">${hidden} selected outside filters</p>`:""}
                <ul>${changed.map(p=>`<li><b>${esc(p.name)}</b> · ${status(p)} → ${removing?"Removed":status(next.get(p.id))}
                    ${op.mode?`<div>${p.rule_ids.length} → ${next.get(p.id).rule_ids.length} linked rules</div>`:""}</li>`).join("")}</ul>
                ${unchanged.length?`<p>Already in the requested state · ${names(unchanged)}</p>`:""}
                <h3>Rule impact</h3><strong>${before.active.size} → ${after.active.size} active · ${added.length} activated · ${lost.length} deactivated</strong>
                ${hard?'<p class="fr-warn">Changing Required or Avoid rules can affect which products qualify.</p>':""}
                ${added.length || lost.length?"<p>Changes can affect other people and their shopping lists. Review who uses these rules.</p>":""}
                ${introduced.length?`<p class="fr-warn">New potential conflicts · ${introduced.join(", ")}</p>`:""}
                ${resolved.length?`<p>Resolved potential conflicts · ${resolved.join(", ")}</p>`:""}
                <ul>${details}</ul>
                ${consent.length?checkbox("I agree to save these private health profile assignments."):""}
                ${retained.length?checkbox("Keep rules that lose their last profile independent. Keep inactive rules paused."):""}
                ${removing?checkbox("Remove these profiles and their assignments. Keep all food rules and health condition links."):""}
                ${op.mode==="replace"?checkbox("Replace the selected profiles’ rule assignments as shown."):""}
                <p>Use Save Changes to keep this draft.</p><p role="alert"></p>`,
                button("close","Cancel")+button("apply",removing?"Remove from draft":"Apply to draft",true,removing?"fr-danger":"fr-primary"));
            const submit = dialog.querySelector("[data-ps=apply]");
            const update = ()=>submit.disabled = !changed.length || !!dialog.querySelector("input:required:not(:checked)");
            for (const box of dialog.querySelectorAll("input")) box.onchange = update;
            update();
            submit.onclick = ()=>{
                if (submit.disabled || !active()) return;
                if (transaction!==state().token || data.private!==state().private) {
                    dialog.querySelector("[role=alert]").textContent = "The draft changed. Close and review your selection again.";
                    submit.disabled = true;
                    return;
                }
                submit.disabled = true;
                dialog.close();
                preserve(()=>{
                    clear();
                    apply(result,{...op,confirmed_orphans:retained,confirm_remove:removing},title+" ("+changed.length+")");
                });
            };
        }

        const custom = conditionActions?.({button,dialog,show,chosen,selected,assign,labels,ruleName,
            model:()=>analyze(state()), current:()=>active() && transaction===state().token,
            apply:(...args)=>preserve(()=>{ clear(); apply(...args); })});
        function action(event) {
            const cmd = event.target.closest("[data-ps]")?.dataset.ps;
            if (!cmd || !active()) return;
            if (event.currentTarget===bar) transaction = state().token;
            if (cmd==="close") return dialog.close();
            if (cmd==="cancel") return cancel();
            if (cmd==="more" || cmd==="smart") return menu(cmd==="smart");
            if (cmd==="clear" || cmd.startsWith("pick-")) {
                dialog.close();
                if (cmd==="clear") {selected.clear();anchor=null;sync();}
                else add(options[Number(cmd.slice(5))-1]);
                return;
            }
            if (cmd.startsWith("rule-")) {
                dialog.close();
                editRule(cmd.slice(5),start);
                return;
            }
            if (custom) return custom.action(cmd);
            if (cmd==="compare") return compare();
            if (cmd.startsWith("tab-")) return compare(cmd.slice(4));
            if (cmd==="assign") return assign();
            if (cmd==="manage") {
                const n = chosen().filter(p=>p.enabled).length;
                return show(actions.manage,`<p>${n} active · ${selected.size-n} inactive</p>
                    <div class="fr-choices">${button("activate")}${button("deactivate")}</div>`);
            }
            if (["activate","deactivate","remove"].includes(cmd)) review({action:cmd});
        }
        for (const el of [dialog,bar]) el.addEventListener("click",action,{signal});
        return {sync,clear,preserve,get picking(){return picking;},
            selectedIds:()=>[...selected],restore(ids){begin();add(ids);}};
    }
    return {attach};
})();
