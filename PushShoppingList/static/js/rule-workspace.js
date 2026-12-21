// The compact and multi-row editors use the same private draft and approval checks.
function createRuleWorkspace({root,list,draft,health,titles,filters,signal,render,refresh,model,tool,clear,people}) {
    const find=q=>root.querySelector(q), esc=escapeHtml, attr=escapeAttribute;
    const {library,choices,insights}=health;
    const tabs=find(".fr-tabs"), add=find("#frNew");
    const reasonDialog=find(".fr-reason-dialog");
    const input=find("[data-filter=search]");
    const storedKey="pantry.ruleLayout";
    const arrow='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg>';
    const plural=(n,label)=>n+" "+label+(n===1?"":"s");
    let compact=true, tab="all", editor, busy=false;
    try {compact=!!people?.combined || sessionStorage.getItem(storedKey)!=="table";} catch {}
    function layout(value) {
        close();
        compact=people?.combined || value;
        const participants=find("[data-person-bar]");
        if (participants) {
            if (compact) root.prepend(participants);
            else find(".dp-toolbar").after(participants);
        }
        root.classList.toggle("fr-compact",compact);
        find("[data-fr=compact]").hidden=compact;
        find("[data-filter=type]").options[0].textContent=compact?"All types":"All Rule Types";
        find("[data-filter=profile]").options[0].textContent="All Dietary Profiles";
        if (!compact) tabs.replaceChildren();
        input.placeholder=compact?"Search rules or foods":"Search restrictions";
        input.setAttribute("aria-label",input.placeholder);
        if (!people?.combined) try {sessionStorage.setItem(storedKey,compact?"compact":"table");} catch {}
    }
    layout(compact);
    const views={all:"All rules",possible:"Suggestions",linked:"Conditions",preference:"Preferences"};
    const suggestions=r=>[...new Map(insights.facts(r).possible.map(({row})=>[row.id,row])).values()]
        .filter(row=>!choices.existing(row)?.archived);
    const accepts=(r,key)=>key==="all" || (key==="possible"?suggestions(r).length>0:insights.facts(r)[key]);
    function filter(items) {
        return items.filter(r=>accepts(r,tab)).sort((a,b)=>(b.pin||0)-(a.pin||0) ||
            (!health.hidden?Number(!!suggestions(b).length)-Number(!!suggestions(a).length):0) ||
            a.label.localeCompare(b.label));
    }
    function reset() {tab="all";}
    function why(r) {
        if (people?.combined) return "View sources";
        const f=insights.facts(r), n=suggestions(r).length;
        const note=draft.state().notes[r.id];
        const preview=note?`<span class="fr-reason-text">${esc(note)}</span>`:"";
        if (f.linked) return `<span class="fr-linked">${esc(r.conditions.map(c=>c.name+(c.archived?" (archived)":"")).join(", "))}</span>
            ${preview}<small>${esc(insights.status(r))}</small>`;
        if (f.preference) return "Personal preference"+preview;
        if (note) return preview+(n?`<small class="fr-match">${plural(n,"suggestion")}</small>`:"");
        if (f.action) return "No reason";
        return n?`<span class="fr-match">${plural(n,"suggestion")}</span>`:"＋ Add reason";
    }
    const warning=r=>r.conflict.length?"Potential conflict":r.duplicate.length?"Possible duplicate":"";
    const needsIndependent=r=>!r.independent && !r.owners.some(p=>p.enabled);
    const pendingEvidence=(state,id)=>state.conditions.some(c=>c.links.some(l=>l.rule_id===id && l.ticket));
    const typeOptions=key=>Object.entries(titles).map(([id,name])=>option(id,name,id===key)).join("");
    function ruleFields(r) {
        const label=r.label || "New rule", name=attr(label), message=warning(r);
        const toggle=`type="button" class="fr-name" id="fr-name-${r.id}" data-fr="open" aria-expanded="false"`;
        if (people?.combined) {
            const terms=r.terms.join(", ");
            return `<button ${toggle}>${arrow}<span>${esc(label)}<small title="${attr(terms)}">${esc(terms)}</small>
                ${message?`<small class="fd-warn">${message}</small>`:""}</span></button>
                <div class="fr-type"><span class="fr-tag" data-category="${r.key}">${titles[r.key]}</span></div>
                <span class="fr-owner">${esc(people.owners(r.id))}</span>`;
        }
        const state=draft.state(), entry=state.entries[r.id];
        // Unsaved evidence must go through the detail form's revalidation step.
        const pending=pendingEvidence(state,r.id);
        const profiles=r.owners.map(p=>p.name+(p.enabled?"":" (disabled)")).join(", ");
        const text=(key,title)=>`<textarea rows="1" required autocomplete="off" data-inline="${key}"
            aria-label="${title} for ${name}" placeholder="${title}" ${pending?"readonly":""}
            aria-invalid="${key==="label"?!r.label.trim():!r.terms.length}"
            ${key==="terms"?'title="Separate matching terms with commas or line breaks."':""}>${esc(entry[key])}</textarea>`;
        return `<div class="fr-food">
                <button ${toggle} aria-label="Edit details for ${name}">${arrow}</button>
                <div>${text("label","Food restriction")}${text("terms","Matching terms")}
                    ${pending?'<small>Open details to edit and recheck evidence.</small>':""}
                    <small class="fd-warn" ${message?"":"hidden"}>${message}</small></div>
            </div>
            <select class="fr-type fr-tag" data-inline="key" data-category="${r.key}" aria-label="Rule type for ${name}"
                ${pending?"disabled":""}>${typeOptions(r.key)}</select>
            <button type="button" class="fr-owner" data-assign aria-expanded="false" aria-controls="fdProfileChoices"
                aria-label="Dietary profiles for ${name}" aria-describedby="fr-profiles-${r.id}">
                <span id="fr-profiles-${r.id}">${esc(profiles || "Unassigned")}</span></button>`;
    }
    function markup(r) {
        const hint=needsIndependent(r)?"Choosing Active will run this rule independently because its profiles are disabled.":
            "Inactive pauses this rule without removing its assignments.";
        return `<section class="fr-record" data-fr-id="${r.id}">
            <div class="fr-cols fr-row${model().changes.has(r.id)?" fr-changed":""}">
                ${ruleFields(r)}
                ${people?.cell(r.id) || ""}
                ${health.hidden?"":`<button type="button" data-fr="reason" class="fr-reason" aria-describedby="fr-name-${r.id}" aria-haspopup="dialog">${why(r)}</button>`}
                ${people?.combined?'<span class="fr-when">Active</span>':`<select class="fr-when" data-inline="activation"
                    aria-label="Activation for ${attr(r.label || "New rule")}" title="${hint}" aria-description="${hint}">
                    ${option("active","Active",r.active)}${option("inactive","Inactive",!r.active)}</select>`}
            </div>
        </section>`;
    }
    function draw(items) {
        close();
        const {rules,profiles}=model();
        if (health.hidden) tab="all";
        find(".fr-summary").textContent=[plural(rules.filter(r=>r.active).length,"active rule"),plural(profiles.length,"dietary profile"),
            plural(rules.filter(r=>!r.active).length,"inactive rule")].join("　·　");
        if (people?.combined) find(".fr-summary").textContent=plural(rules.length,"active rule");
        if (people?.sharedCount) find(".fr-summary").textContent=plural(rules.filter(r=>r.active).length,"active personal rule")+
            " · "+plural(people.sharedCount,"active shared rule")+" · "+plural(profiles.length,"dietary profile");
        tabs.innerHTML=Object.entries(views).filter(([key])=>key==="all" || !health.hidden && !people?.combined).map(([key,name])=>
            `<button type="button" data-fr="tab" data-view="${key}" aria-pressed="${tab===key}">${name}
            <span>${rules.filter(r=>accepts(r,key)).length}</span></button>`).join("");
        find("[data-fr=privacy]").textContent=health.hidden?"Show health details":"Hide health details";
        find("[data-fr=conditions]").hidden=health.hidden;
        find("[data-fr=review]").hidden=health.hidden;
        find("[data-fr=review]").disabled=!rules.length;
        find("[data-fr=profiles]").disabled=health.hidden && draft.state().profiles.some(health.sensitive);
        list.className="fd-list fr-list";
        const empty=filters.search || filters.type || filters.profile?"No matching rules. Clear filters to see more.":people?.combined?"No active rules. Switch to one person to add a rule.":
            {possible:"No suggestions to review.",linked:"No conditions linked. Choose Add reason on a rule to link one.",
            preference:"No personal preferences selected. Choose Add reason to set one.",all:"Choose Add rule to get started."}[tab];
        list.innerHTML=`<div class="fr-cols fr-head"><span>Food restriction</span><span>Rule type</span><span>${people?.combined?"Owner":"Dietary profile"}</span>
            ${people?"<span>Applies to</span>":""}${health.hidden?"":"<span>Reason</span>"}<span>Activation</span></div>`+
            (items.map(markup).join("") || `<div class="fd-empty">${empty}</div>`);
        find(".fr-range").textContent=items.length===rules.length
            ? plural(rules.length,"rule") : items.length+" of "+plural(rules.length,"rule");
    }
    function reveal(id,key) {
        const record=list.querySelector(`[data-fr-id="${id}"]`);
        const row=record?.querySelector(key==="profile"?"[data-assign]":`[data-inline="${key}"]`) || record?.querySelector(".fr-name");
        row?.focus({preventScroll:true});
        row?.scrollIntoView({block:"nearest"});
    }
    function lock(value) {
        for (const el of root.querySelectorAll(".fd-heading,.fr-line,.fd-filters,.fd-alerts,.fd-draft,.fr-row"))
            el.inert=value;
    }
    function close() {
        if (!editor) return;
        lock(false);
        if (editor.popup) reasonDialog.close();
        editor.form.remove();
        add.hidden=true;
        for (const b of root.querySelectorAll("[data-fr][aria-expanded=true]")) b.setAttribute("aria-expanded","false");
        editor=null;
    }
    reasonDialog.addEventListener("cancel",event=>{
        event.preventDefault();
        if (!busy) close();
    },{signal});
    const option=(id,text,on)=>`<option value="${attr(id)}" ${on?"selected":""}>${esc(text)}</option>`;
    const pill=(key,label)=>`<button type="button" data-reason-choice="${attr(key)}">${esc(label)}</button>`;
    function reasons(r) {
        const state=draft.state(), picks=r?suggestions(r):[];
        const saved=state.conditions.filter(c=>!c.archived || r?.conditions.some(linked=>linked.id===c.id));
        const master=library.search("").filter(row=>!choices.existing(row));
        const all=[...saved,...master];
        const ids=new Set(r?.conditions.map(c=>c.id) || []);
        const action=r?insights.facts(r).action:"";
        const idsFor=picks.map(row=>choices.existing(row) || row);
        const selected=new Set([...idsFor,...saved.filter(c=>ids.has(c.id))].map(c=>c.id));
        editor.targets=new Map(all.map(c=>[c.id,c]));
        editor.ids=ids;
        editor.action=action;
        return `<div class="fr-reasons"><strong>${picks.length?plural(picks.length,"possible link")+" for "+esc(r.terms.join(", ")):editor.popup?"Link a condition or choose a preference":"Reason for this rule"}</strong>
            ${picks.length?"<p>Choose only the conditions that apply to you.</p>":editor.popup?"":"<p>Optional. A reason explains this rule without changing which products match.</p>"}
            <div class="fr-pills">${[...selected].map(id=>pill(id,editor.targets.get(id).name)).join("")}
                ${pill("preference","Personal preference")}${pill("dismiss","No reason")}</div>
            <label>Health condition<select data-fr-select>
                <option value="">${all.length?"Choose a condition…":"No conditions available"}</option>
                ${all.map(c=>option(c.id,c.name+(c.archived?" (archived)":""),false)).join("")}</select></label>
            <div class="fr-note" role="status"></div></div>`;
    }
    function updateReasons() {
        const {form,action,ids}=editor;
        for (const el of form.querySelectorAll("[data-reason-choice]")) {
            const key=el.dataset.reasonChoice;
            el.setAttribute("aria-pressed",String(ids.has(key) || key===action));
        }
        form.querySelector(".fr-reasons .fr-note").textContent=action==="preference"?"No medical evidence needed.":
            action==="dismiss"?"No condition will be linked. Suggestions pause until the rule or evidence changes.":
            ids.size?plural(ids.size,"condition")+" selected. Select a name again to unlink.":"";
    }
    function choose(id) {
        const {form,ids,targets}=editor;
        if (!id) return;
        if (id==="preference" || id==="dismiss") {
            ids.clear();
            editor.action=editor.action===id?"":id;
        } else {
            editor.action="";
            if (ids.has(id)) ids.delete(id);
            else {
                ids.add(id);
                if (![...form.querySelectorAll("[data-reason-choice]")].some(b=>b.dataset.reasonChoice===id))
                    form.querySelector(".fr-pills").insertAdjacentHTML("afterbegin",pill(id,targets.get(id).name));
            }
        }
        updateReasons();
        dirty();
    }
    function fields(r) {
        const entry=r?draft.state().entries[r.id]:{label:"",terms:"",key:filters.type||"review",independent:true};
        const profileIds=r?r.owners.map(p=>p.id):[filters.profile];
        const profiles=model().profiles;
        return `<div class="fr-fields">
            <label>Food restriction<input name="label" value="${attr(entry.label)}" required></label>
            <label>Rule type<select name="key">${typeOptions(entry.key)}</select></label>
            <label>Profile behavior<select name="when">${option("always","Independent",entry.independent)}${option("profile","With profile",!entry.independent)}</select></label>
            <label class="fr-terms">Matching terms<textarea name="terms" rows="2" required>${esc(entry.terms)}</textarea></label>
            <fieldset><legend>Dietary profiles</legend>${profiles.map(p=>`<label><input name="profiles" type="checkbox" value="${p.id}"
                ${profileIds.includes(p.id)?"checked":""}>${esc(p.name)}${p.enabled?"":" (disabled)"}</label>`).join("") || "No profiles yet."}</fieldset>
            <div class="fr-note" data-fr-impact></div>
        </div>`;
    }
    function impact() {
        const {form}=editor;
        const selected=new FormData(form).getAll("profiles");
        form.querySelector("[data-fr-impact]").textContent=editor.r?.paused?
            "This rule is paused. Choose Active in the Activation column to resume it.":form.elements.when.value==="always"?
            "Active even if a profile is disabled.":!selected.length?"Select a profile for this rule.":
            model().profiles.some(p=>selected.includes(p.id) && p.enabled)?"Active while any selected profile is enabled.":
            "All selected profiles are disabled. This rule will be inactive.";
    }
    function dirty() {
        editor.dirty=true;
        lock(true);
        for (const el of editor.form.querySelectorAll("[data-hc],[data-fr=library],[data-fr=delete]")) el.disabled=true;
        editor.form.querySelector("[role=alert]").textContent="";
    }
    function evidence() {
        if (!editor?.r || health.hidden) return;
        const panel=editor.form.querySelector("[data-fr-proof]");
        if (panel) {
            panel.innerHTML=insights.content(editor.r);
            if (editor.dirty) for (const b of panel.querySelectorAll("button")) b.disabled=true;
        }
    }
    function open(r,trigger) {
        const previous=editor;
        close();
        if (previous?.trigger===trigger) return;
        const form=document.createElement("form");
        form.className="fr-edit";
        form.autocomplete="off";
        form.noValidate=true;
        const popup=trigger.dataset.fr==="reason";
        editor={r,trigger,form,state:draft.state(),dirty:false,popup};
        const adding=!r;
        const info=!adding && !health.hidden?insights.facts(r):null;
        const needsInput=r && (!r.label.trim() || !r.terms.length);
        form.innerHTML=`${popup?`<header class="fr-actions">
                <h3 id="frReasonTitle"><small>Rule reason</small>${esc(r.label || "New rule")}</h3>
                <button type="button" data-fr="close-reason" aria-label="Close reason editor">×</button>
            </header>
            <label class="fr-note-field">Private reason (optional)
                <textarea name="note" rows="2" maxlength="240" placeholder="Why do you use this rule?"
                    aria-describedby="frReasonHelp">${esc(editor.state.notes[r.id] || "")}</textarea>
            </label>
            <p id="frReasonHelp">This note stays private and doesn’t affect product matching.</p>`:""}
            ${adding?`<div class="fr-pills"><strong>Add a rule</strong>
            ${health.hidden?"":'<button type="button" data-fr="library" aria-haspopup="dialog">From a condition</button>'}</div>`:""}
            ${adding?fields(r):""}
            ${health.hidden?"":reasons(r)}
            ${info && (info.related.length || info.possible.length)?`<details><summary>${info.linked?"Supporting evidence":"Why these matches?"}</summary>
            <div data-fr-proof></div></details>`:""}
            ${adding||popup?"":`<details ${health.hidden||needsInput?"open":""} data-fr-fields>
                <summary>Edit rule &amp; matching terms</summary>${fields(r)}</details>`}
            <p role="alert"></p>
            <div class="fr-actions">
                ${adding||popup?"":'<button type="button" data-fr="delete">Remove rule</button>'}
                <button type="button" data-fr="cancel">Cancel</button>
                <button type="submit" class="fr-primary">${adding?"Add to draft":"Apply to draft"}</button>
            </div>`;
        if (popup) {
            reasonDialog.append(form);
            reasonDialog.showModal();
        } else {
            if (adding) {add.hidden=false;add.append(form);}
            else trigger.closest(".fr-record").append(form);
            trigger.setAttribute("aria-expanded","true");
        }
        if (!health.hidden) {updateReasons(); evidence(); if (info) insights.loadDetails();}
        if (!popup) impact();
        form.oninput=()=>{dirty();if (!popup) impact();};
        form.onchange=e=>{
            if (e.target.matches("[data-fr-select]")) {choose(e.target.value);e.target.value="";}
        };
        form.onsubmit=e=>{e.preventDefault();apply();};
        form.onkeydown=e=>{
            if (e.key==="Escape" && !busy) {e.preventDefault();close();trigger.focus();}
        };
        if (popup) return form.elements.note.focus({preventScroll:true});
        if (adding || health.hidden || needsInput) form.elements.label.focus();
        else form.querySelector("[data-reason-choice]")?.focus({preventScroll:true});
        form.scrollIntoView({block:"nearest"});
    }
    function changeLinks(row,scan,changed) {
        const {state,ids,targets}=editor;
        let next=state.conditions.map(c=>c.links.some(l=>l.rule_id===row.id) && !ids.has(c.id)?
            {...c,links:c.links.filter(l=>l.rule_id!==row.id)}:c);
        for (const id of ids) {
            const old=next.find(c=>c.id===id);
            const existing=old?.links.find(l=>l.rule_id===row.id);
            if (existing && !(changed && existing.ticket)) continue;
            const master=old?library.get(old.master_id):library.get(id);
            if ((!old && (!master || master!==targets.get(id) || choices.existing(master,next))) || old?.archived)
                throw new Error("This condition changed. Cancel and reopen the rule.");
            const c=old || {...choices.newCondition(master),library_version:master.library_version};
            // An explicit choice can cover multiple foods. Recheck every term
            // against the signed passages before attaching library evidence.
            const candidate=scan?.matches.find(m=>{
                if (m.cid!==master?.id || m.conflict || !m.ticket) return false;
                const parts=[{...m.evidence,library:m.library},...(m.evidence.related || [])];
                return m.complete || splitFoodRestrictionTerms(row.terms).every(t=>parts.some(p=>
                    p.method==="library" && (p.term===t || conditionRule(p.library).terms.includes(t))));
            });
            if (existing && !candidate) throw new Error("The edited rule no longer matches the draft evidence. Unlink it or save the current draft before editing.");
            const link=candidate?{...healthRuleLink(row.id,"library","Matched a published food recommendation."),
                library:candidate.library,match:candidate.evidence,ticket:candidate.ticket}:healthRuleLink(row.id);
            const updated={...c,links:existing?c.links.map(l=>l===existing?link:l):[...c.links,link]};
            if (old) next[next.indexOf(old)]=updated;
            else next.push(updated);
        }
        if (next.length>100) throw new Error("You can save up to 100 private conditions.");
        return next;
    }
    async function apply() {
        if (!editor || busy) return;
        const active=editor;
        const {form,r,state,action,popup}=active;
        const data=new FormData(form), selected=data.getAll("profiles");
        const before=r && state.entries[r.id];
        const row=popup?before:{...(before || {origin:"manual",id:insights.uid()}),label:data.get("label").trim(),
            key:data.get("key"),terms:data.get("terms").trim(),independent:data.get("when")==="always"};
        const terms=splitFoodRestrictionTerms(row.terms);
        const error=text=>form.querySelector("[role=alert]").textContent=text;
        const note=popup?data.get("note").trim().replace(/\s+/g," "):"";
        if (popup && /https?:\/\/|@|www\./i.test(note)) return error("Leave out contact details and links.");
        if (popup && (!row.label.trim() || !terms.length)) return error("Enter a restriction name and matching terms in the table first.");
        if (!popup && (!row.label || !terms.length || (!selected.length && !row.independent))) {
            if (r) form.querySelector("[data-fr-fields]").open=true;
            return error(!row.label || !terms.length?"Enter a food restriction and at least one matching term.":"Select a profile or choose Independent.");
        }
        if (!before && Object.values(state.entries).some(e=>e.key===row.key &&
            JSON.stringify(splitFoodRestrictionTerms(e.terms).sort())===JSON.stringify([...terms].sort())))
            return error("A rule already uses these terms. Open that rule to edit it.");
        const changed=!before || ["terms","label","key"].some(k=>row[k]!==before[k]);
        const pending=changed && pendingEvidence(state,row.id);
        if (pending && health.hidden) return error("Show health details before changing a rule with pending evidence.");
        const decisions={...state.decisions};
        if (changed) delete decisions[row.id];
        try {
            busy=true;
            form.inert=true;
            lock(true);
            let conditions=state.conditions;
            if (!health.hidden) {
                const newLink=[...active.ids].some(id=>!r?.conditions.some(c=>c.id===id));
                let scan;
                if (newLink || pending || (action && (changed || action!==decisions[row.id]?.action))) {
                    const response=await fetch("/api/food_rules/condition-links",{method:"POST",signal,
                        headers:{"Content-Type":"application/json"},
                        body:JSON.stringify({action:"scan",rules:[{id:row.id,key:row.key,label:row.label,terms}]})});
                    const result=await response.json();
                    if (!response.ok || result.results?.[0]?.id!==row.id)
                        throw new Error(result.error || "Couldn’t check the rule. Try again.");
                    scan=result.results[0];
                }
                if (active!==editor || signal.aborted) return;
                if (action && scan) decisions[row.id]={action,version:scan.version};
                if (!action) delete decisions[row.id];
                conditions=changeLinks(row,scan,changed);
            }
            if (draft.state()!==state) throw new Error("Your draft changed. Cancel and reopen the rule.");
            if (popup) {
                draft.applyReason(row.id,note,conditions,decisions);
                close();
                render();
                const target=list.querySelector(`[data-fr-id="${row.id}"] .fr-reason`) || tabs.querySelector("[aria-pressed=true]");
                target?.focus({preventScroll:true});
                return;
            }
            draft.applyRule(row,selected,conditions,decisions);
            close();
            if (!before) clear();
            render(row.id);
            reveal(row.id);
        } catch(e) {
            error(e.message || "Couldn’t apply the change. Try again.");
        } finally {
            busy=false;
            form.inert=false;
            if (editor===active) lock(active.dirty);
        }
    }
    let typing;
    list.addEventListener("focusin",event=>{
        if (event.target.matches("textarea[data-inline]")) typing={};
    },{signal});
    list.addEventListener("input",event=>{
        const field=event.target, key=field.dataset.inline;
        if (!compact || people?.combined || !key || busy || editor?.dirty) return;
        const record=field.closest("[data-fr-id]"), id=record.dataset.frId;
        close();
        if (key==="activation" || key==="key") {
            const r=model().byId.get(id);
            const patch=key==="key"?{key:field.value}:{paused:field.value==="inactive"};
            // Resume with the previous mode whenever an enabled profile can run the rule.
            if (patch.paused===false && needsIndependent(r)) patch.independent=true;
            draft.edit(id,patch);
            render();
            reveal(id,key);
            return;
        }
        draft.edit(id,{[key]:field.value},typing);
        // Refresh counts and validation without moving the focused row or caret.
        const {byId,changes}=refresh(), r=byId.get(id);
        record.querySelector(".fr-row").classList.toggle("fr-changed",changes.has(id));
        field.setAttribute("aria-invalid",String(key==="label"?!r.label.trim():!r.terms.length));
        if (key==="label") {
            const name=r.label || "New rule";
            const labelFor=(selector,title)=>record.querySelector(selector).setAttribute("aria-label",title+" for "+name);
            labelFor(".fr-name","Edit details");
            labelFor("[data-inline=label]","Food restriction");
            labelFor("[data-inline=terms]","Matching terms");
            labelFor(".fr-type","Rule type");
            labelFor(".fr-owner","Dietary profiles");
            labelFor(".fr-when","Activation");
        }
        const reason=record.querySelector(".fr-reason");
        if (reason) reason.innerHTML=why(r);
        for (const flag of list.querySelectorAll(".fr-food .fd-warn")) {
            const message=warning(byId.get(flag.closest("[data-fr-id]").dataset.frId));
            flag.hidden=!message;
            if (flag.textContent!==message) flag.textContent=message;
        }
        for (const button of tabs.querySelectorAll("[data-view]"))
            button.querySelector("span").textContent=model().rules.filter(item=>accepts(item,button.dataset.view)).length;
    },{signal});
    root.addEventListener("rule-catalog-ready",()=>{
        if (!compact || !model().rules) return;
        if (!editor && (find(".fd-assign:popover-open") || list.contains(document.activeElement) && document.activeElement.matches("[data-inline]"))) {
            for (const button of list.querySelectorAll(".fr-reason"))
                button.innerHTML=why(model().byId.get(button.closest("[data-fr-id]").dataset.frId));
        } else if (!editor) render();
        else if (!editor.dirty && !health.hidden) {
            const r=editor.r, trigger=editor.trigger;
            close();open(r,trigger);
        }
    },{signal});
    root.addEventListener("rule-evidence-ready",evidence,{signal});
    root.addEventListener("click",event=>{
        const b=event.target.closest("button");
        if (!b || busy) return;
        if (b.hasAttribute("data-reason-choice")) return choose(b.dataset.reasonChoice);
        const action=b.dataset.fr;
        const id=b.closest("[data-fr-id]")?.dataset.frId;
        const r=model().byId.get(id);
        if (!action) return;
        if (people?.combined && ["open","reason"].includes(action)) return people.inspect(id);
        if (action==="open" || action==="reason" || action==="new") return open(r,b);
        if (action==="cancel" || action==="close-reason") {const target=editor.trigger;close();return target.focus({preventScroll:true});}
        if (action==="library") {close();return health.choices.open();}
        if (action==="delete") return tool(b,"remove-rule",r.id);
        if (action==="review") return health.autoLink(null,null,"complete");
        if (action==="profiles") return tool(b,"profiles");
        if (action==="conditions") return health.manage();
        if (action==="privacy") return find("[data-hc=privacy]").click();
        if (action==="tab") tab=b.dataset.view;
        if (action==="compact" || action==="bulk") {
            reset();clear();layout(action==="compact");
        }
        render();
        if (action==="compact" || action==="bulk") find(compact?"[data-fr=bulk]":"[data-fr=compact]").focus({preventScroll:true});
        if (action==="tab") tabs.querySelector("[aria-pressed=true]").focus({preventScroll:true});
    },{signal});
    window.addEventListener("beforeunload",e=>{
        if (editor?.dirty) {e.preventDefault();e.returnValue=true;}
    },{signal});
    return {layout,reset,filter,draw,reveal,get compact(){return compact;}};
}
