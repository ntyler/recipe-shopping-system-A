// The compact and multi-row editors use the same private draft and approval checks.
function createRuleWorkspace({root,list,draft,health,titles,filters,signal,render,refresh,refreshProfiles,model,tool,clear,people,placePopover,dots}) {
    const find=q=>root.querySelector(q), esc=escapeHtml, attr=escapeAttribute;
    const {library,choices,insights}=health;
    const tabs=find(".fr-tabs"), add=find("#frNew");
    const ruleDialog=find(".fr-reason-dialog");
    const input=find("[data-filter=search]");
    const storedKey="pantry.ruleLayout";
    const personal=root.classList.contains("fr-library");
    const ruleIcon=people?.combined?'<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-9v.5"/>':
        '<path d="m15 5 4 4M4 20l4.5-1 12-12a2.8 2.8 0 0 0-4-4l-12 12L4 20Z"/>';
    const plural=(n,label)=>n+" "+label+(n===1?"":"s");
    let compact=true, tab="all", editor, sourceView, busy=false;
    try {compact=personal || !!people?.combined || sessionStorage.getItem(storedKey)!=="table";} catch {}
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
        find("[data-filter=profile]").options[0].textContent=personal?"All profiles":"All Dietary Profiles";
        if (!compact) tabs.replaceChildren();
        input.placeholder=personal?"Rule or food":compact?"Search rules or foods":"Search restrictions";
        input.setAttribute("aria-label",input.placeholder);
        if (!personal && !people?.combined) try {sessionStorage.setItem(storedKey,compact?"compact":"table");} catch {}
    }
    layout(compact);
    const quality=ruleQuality.create({model,edit(rule,state) {
        if (signal.aborted || draft.state()!==state) return;
        if (!compact) {
            layout(true);
            render();
        }
        open(model().byId.get(rule.id),find("[data-fr=review]"),false);
    }});
    const views={all:"All rules",attention:"Needs attention",possible:"Suggestions",linked:"Conditions",preference:"Preferences"};
    const suggestions=r=>[...new Map(insights.facts(r).possible.map(({row})=>[row.id,row])).values()]
        .filter(row=>!choices.existing(row)?.archived);
    function accepts(r,key) {
        if (key==="attention") return quality.findings(r).length>0;
        return key==="all" || (key==="possible"?suggestions(r).length>0:insights.facts(r)[key]);
    }
    function filter(items) {
        return items.filter(r=>accepts(r,tab)).sort((a,b)=>(b.pin||0)-(a.pin||0) ||
            (!health.hidden?Number(!!suggestions(b).length)-Number(!!suggestions(a).length):0) ||
            a.label.localeCompare(b.label));
    }
    function reset() {tab="all";}
    // Sort only the displayed rows. Keep the default suggestion order and draft
    // order available to the review tools and the separate table editor.
    const collator=new Intl.Collator(undefined,{numeric:true,sensitivity:"base"});
    const behaviorText=independent=>independent?"Independent":"With profile";
    const profileText=r=>r.owners.map(p=>p.name+(p.enabled?"":" (disabled)")).join(", ") || "Unassigned";
    function reasonText(r) {
        if (people?.combined || health.hidden) return "";
        const f=insights.facts(r);
        if (f.linked) return r.conditions.map(c=>c.name).join(", ");
        if (f.preference) return "Personal preference";
        const note=draft.state().notes[r.id];
        if (note) return note;
        const n=suggestions(r).length;
        return n?plural(n,"suggestion"):"";
    }
    const columns={
        label:["Food restriction",r=>r.label],
        terms:["Matching terms",r=>r.terms.join(", ")],
        key:["Rule type",r=>titles[r.key]],
        independent:["Profile behavior",r=>behaviorText(r.independent)],
        profile:[people?.combined?"Owner":"Dietary profile",people?.combined?r=>people.owners(r.id):profileText],
        people:["Applies to",r=>people.appliesTo(r.id)],
        reason:["Reason",reasonText],
        activation:["Activation",r=>r.active?"Active":"Inactive"]
    };
    let sortField="", ascending=true;
    const columnPicker=find("#frColumnPicker"), columnButton=find("[data-fr=columns]");
    const columnChoices=find("[data-column-choices]");
    const hideBadges=find("[data-food-rules-inferred-toggle]");
    const badgeKey="food-rules.hide-ai-inferred-badge."+(document.body.dataset.userId || "guest");
    try {hideBadges.checked=localStorage.getItem(badgeKey)!=="0";} catch {}
    hideBadges.addEventListener("change",()=>{
        try {localStorage.setItem(badgeKey,hideBadges.checked?"1":"0");} catch {}
    },{signal});
    const columnKey=people?.combined?"pantry.hiddenCombinedRuleColumns":"pantry.hiddenRuleColumns";
    const hiddenColumns=new Set();
    try {
        const saved=JSON.parse(localStorage.getItem(columnKey));
        if (Array.isArray(saved)) for (const key of saved) if (Object.hasOwn(columns,key)) hiddenColumns.add(key);
    } catch {}
    const availableColumns=()=>Object.keys(columns).filter(k=>(k!=="people" || people) && (k!=="reason" || !health.hidden)
        && (k!=="independent" || !people?.combined));
    function visibleColumns() {
        const available=availableColumns();
        // Privacy may remove the only column the user left visible.
        if (available.every(k=>hiddenColumns.has(k))) hiddenColumns.delete("label");
        const fields=available.filter(k=>!hiddenColumns.has(k));
        if (!fields.includes(sortField)) sortField="";
        const allVisible=fields.length===available.length, badge=columnButton.querySelector("span");
        badge.hidden=allVisible;
        badge.textContent=allVisible?"":fields.length+"/"+available.length;
        if (columnPicker.matches(":popover-open")) {
            for (const box of columnChoices.querySelectorAll("input")) {
                box.checked=fields.includes(box.value);
                box.disabled=box.checked && fields.length===1;
            }
            find("[data-fr=show-all]").disabled=allVisible;
        }
        list.style.setProperty("--fr-columns",fields.map(k=>`var(--fr-col-${k})`).join(" "));
        return fields;
    }
    function saveColumns() {
        try {localStorage.setItem(columnKey,JSON.stringify([...hiddenColumns]));} catch {}
        render();
        if (columnPicker.matches(":popover-open")) placePopover(columnPicker,columnButton);
    }
    columnPicker.opener=columnButton;
    columnPicker.addEventListener("toggle",()=>{
        if (!columnPicker.matches(":popover-open")) return;
        find("[data-fr=restore-health]").hidden=!health.hidden;
        columnChoices.innerHTML=availableColumns().map(k=>
            `<label><input type="checkbox" value="${k}">${columns[k][0]}</label>`).join("");
        visibleColumns();
        placePopover(columnPicker,columnButton);
        columnChoices.querySelector("input:enabled")?.focus({preventScroll:true});
    },{signal});
    columnChoices.addEventListener("change",event=>{
        const box=event.target;
        if (box.checked) hiddenColumns.delete(box.value);
        else hiddenColumns.add(box.value);
        saveColumns();
    },{signal});
    columnButton.disabled=false;
    function ordered(items) {
        if (!sortField) return items;
        const value=columns[sortField][1];
        const values=new Map(items.map(r=>[r,value(r)]));
        return [...items].sort((a,b)=>{
            const x=values.get(a), y=values.get(b);
            if (Boolean(x)!==Boolean(y)) return x?-1:1;
            return (ascending?1:-1)*(collator.compare(x,y) || collator.compare(a.label,b.label));
        });
    }
    function sortHeader(fields) {
        const buttons=fields.map(k=>{
            const active=k===sortField, up=!active || !ascending;
            const hint=(active?"Sorted "+(ascending?"ascending":"descending")+". ":"")+"Sort "+(up?"ascending":"descending");
            return `<button type="button" data-fr="sort" data-field="${k}" aria-pressed="${active}"
                aria-description="${hint}" title="${hint}">${columns[k][0]}
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="${active && !ascending?"M12 4v16m-6-6 6 6 6-6":"M12 20V4m-6 6 6-6 6 6"}"/></svg></button>`;
        }).join("");
        const options=fields.map(k=>option(k,columns[k][0]+" ↑",sortField===k && ascending)+
            option("-"+k,columns[k][0]+" ↓",sortField===k && !ascending)).join("");
        if (personal) {
            find(".fr-sort-menu").innerHTML='<option value="">Default order</option>'+options;
            return `<div class="fr-cols fr-head" role="group" aria-label="Sort rules by">${buttons}<span>Actions</span></div>`;
        }
        return `<div class="fr-cols fr-head" role="group" aria-label="Sort rules by">${buttons}</div>
            <select class="fr-sort-menu" aria-label="Sort rules by"><option value="">Sort by · Default order</option>${options}</select>`;
    }
    function sortBy(field,asc,control) {
        if (editor?.dirty || busy) return;
        sortField=field;
        ascending=asc;
        render();
        find(control)?.focus({preventScroll:true});
    }
    root.addEventListener("change",event=>{
        if (!event.target.matches(".fr-sort-menu")) return;
        const value=event.target.value;
        sortBy(value.replace(/^-/,""),!value.startsWith("-"),".fr-sort-menu");
    },{signal});
    const bookIcon=`<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 6C9 4 5 4 2 5v14c3-1 7-1 10 1 3-2 7-2 10-1V5c-3-1-7-1-10 1Zm0 0v14"/></svg>`;
    const bookLabel=(c,info)=>"Show supporting evidence for "+c.name+" · "+info.label;
    const bookTitle=(c,info)=>info.tooltip===info.label?bookLabel(c,info):info.tooltip;
    function book(c,info,inline) {
        const label=attr(bookLabel(c,info));
        return `<button type="button" class="fr-book" data-fr="source" data-condition="${attr(c.id)}"
            data-source-state="${info.state}" title="${attr(bookTitle(c,info))}" aria-label="${label}"
            ${inline?'aria-expanded="false"':'aria-haspopup="dialog"'}>${bookIcon}</button>`;
    }
    function why(r) {
        const edit=content=>`<button type="button" data-fr="reason" class="fr-reason"
            aria-describedby="fr-name-${r.id}" aria-haspopup="dialog">${content}</button>`;
        if (people?.combined) return edit("View sources");
        const f=insights.facts(r), n=suggestions(r).length;
        const note=draft.state().notes[r.id];
        const preview=note?`<span class="fr-reason-text">${esc(note)}</span>`:"";
        if (f.linked) return r.conditions.map(c=>{
            const info=insights.sources(r,c);
            const name=`<span class="fr-linked" title="${attr(info.tooltip)}">${esc(c.name)}${c.archived?" (archived)":""}</span>`;
            return `<div class="fr-source-pair">${edit(name+(r.conditions.length===1?preview:""))}${book(c,info,false)}
                <small data-source-label>${esc(info.label)}</small></div>`;
        }).join("")+(note && r.conditions.length>1?edit(preview):"")+
            (r.conflict.length || f.updates || f.attachable?`<small>${esc(insights.status(r))}</small>`:"");
        if (f.preference) return edit("Personal preference"+preview);
        if (note) return edit(preview+(n?`<small class="fr-match">${plural(n,"suggestion")}</small>`:""));
        if (f.action) return edit("No reason");
        return edit(n?`<span class="fr-match">${plural(n,"suggestion")}</span>`:"＋ Add reason");
    }
    const warning=r=>r.conflict.length?"Potential conflict":r.duplicate.length?"Possible duplicate":"";
    const needsIndependent=r=>!r.independent && !r.owners.some(p=>p.enabled);
    const pendingEvidence=(state,id)=>state.conditions.some(c=>c.links.some(l=>l.rule_id===id && l.ticket));
    const typeOptions=key=>Object.entries(titles).map(([id,name])=>option(id,name,id===key)).join("");
    const behaviorOptions=(independent,hasProfile=true)=>option("always",behaviorText(true),independent)+
        option("profile",behaviorText(false),!independent,!hasProfile);
    function termTags(r,readonly) {
        const tags=r.terms.map((term,i)=>{
            const text=esc(term), name=attr(term);
            return `<span class="fr-term" title="${titles[r.key]} · ${name}">
                ${readonly?`<span class="fr-term-name">${text}</span>`:`
                    <button type="button" class="fr-term-name" data-fr="term-edit" data-index="${i}"
                        aria-label="Edit matching term ${name}" aria-haspopup="dialog">${text}</button>
                    <button type="button" data-fr="term-remove" data-index="${i}" aria-label="Remove matching term ${name}"
                        title="Remove matching term">×</button>`}</span>`;
        }).join("");
        const addTerm=readonly?"":`<button type="button" data-fr="term-add" aria-label="Add matching term" title="Add matching term"
            aria-haspopup="dialog">+${tags?"":" Add term"}</button>`;
        return `<div class="fr-term-list" data-type="${r.key}">${tags}${addTerm}</div>`;
    }
    const hiddenField=key=>hiddenColumns.has(key)?"hidden":"";
    function ruleFields(r) {
        const label=r.label || "New rule", name=attr(label), message=warning(r);
        // Unsaved evidence must go through the detail form's revalidation step.
        const pending=people?.combined || pendingEvidence(draft.state(),r.id);
        const terms=`<div class="fr-match-terms" ${hiddenField("terms")} id="fr-terms-${r.id}" role="group" aria-label="Matching terms for ${name}">
            ${termTags(r,pending)}</div>`;
        if (people?.combined) {
            return `<button type="button" class="fr-food" data-fr="inspect" ${hiddenField("label")} aria-haspopup="dialog">
                ${esc(label)}${message?`<small class="fd-warn">${message}</small>`:""}</button>
                ${terms}
                <div class="fr-type" ${hiddenField("key")}><span class="fr-tag" data-category="${r.key}">${titles[r.key]}</span></div>
                <span class="fr-owner" ${hiddenField("profile")}>${esc(people.owners(r.id))}</span>`;
        }
        const entry=draft.state().entries[r.id];
        const owners=personal && r.owners.length>1 ?
            `${esc(profileText({owners:r.owners.slice(0,1)}))} <strong>+${r.owners.length-1} more</strong>` : esc(profileText(r));
        const behaviorHint=!r.owners.length?"Assign a dietary profile first to use With profile.":
            "Independent ignores dietary profile status. With profile requires at least one enabled dietary profile.";
        return `<div class="fr-food" ${hiddenField("label")}>
                <textarea rows="1" required autocomplete="off" data-inline="label"
                    aria-label="Food restriction for ${name}" placeholder="Food restriction" ${pending?"readonly":""}
                    aria-invalid="${!r.label.trim()}">${esc(entry.label)}</textarea>
                <span class="rq-slot">${quality.indicator(r)}</span>
            </div>
            ${terms}
            <select class="fr-type fr-tag" ${hiddenField("key")} data-inline="key" data-category="${r.key}" aria-label="Rule type for ${name}"
                ${pending?"disabled":""}>${typeOptions(r.key)}</select>
            <div class="fr-behavior" ${hiddenField("independent")}>
                <select data-inline="independent" aria-label="Profile behavior for ${name}" title="${behaviorHint}"
                    aria-description="${behaviorHint}">${behaviorOptions(r.independent,r.owners.length>0)}</select>
            </div>
            <button type="button" class="fr-owner" ${hiddenField("profile")} data-assign aria-expanded="false" aria-controls="fdProfileChoices"
                aria-label="Dietary profiles for ${name}" aria-describedby="fr-profiles-${r.id}">
                <span id="fr-profiles-${r.id}" title="${attr(profileText(r))}">${owners}</span></button>`;
    }
    function markup(r) {
        const action=people?.combined?"View rule":"Edit rule";
        const hint=needsIndependent(r)?"Choosing Active will run this rule independently because its profiles are disabled.":
            "Inactive pauses this rule without removing its assignments.";
        return `<section class="fr-record" data-fr-id="${r.id}">
            <div class="fr-cols fr-row${model().changes.has(r.id)?" fr-changed":""}">
                ${ruleFields(r)}
                ${hiddenColumns.has("people")?"":people?.cell(r.id) || ""}
                ${health.hidden || hiddenColumns.has("reason")?"":`<div class="fr-reason-cell">${why(r)}</div>`}
                ${hiddenColumns.has("activation")?"":people?.combined?'<span class="fr-when">Active</span>':`<select class="fr-when" data-inline="activation"
                    aria-label="Activation for ${attr(r.label || "New rule")}" title="${hint}" aria-description="${hint}">
                    ${option("active","Active",r.active)}${option("inactive","Inactive",!r.active)}</select>`}
                ${personal?`<button type="button" class="fd-more" id="fr-name-${r.id}" aria-haspopup="menu"
                    aria-expanded="false" aria-label="Actions for ${attr(r.label || "New rule")}">${dots}</button>`:`
                <button type="button" data-fr="edit-rule" id="fr-name-${r.id}" aria-haspopup="dialog"
                    aria-label="${action} ${attr(r.label || "New rule")}" title="${action}">
                    <svg viewBox="0 0 24 24" aria-hidden="true">${ruleIcon}</svg>
                </button>`}
            </div>
        </section>`;
    }
    function draw(items) {
        closeSources();
        close();
        const {rules,profiles}=model();
        if (health.hidden && tab!=="attention") tab="all";
        const active=rules.filter(r=>r.active).length, profileCount=plural(profiles.length,"dietary profile");
        const summary=people?.sharedCount
            ? [plural(active,"active personal rule"),plural(people.sharedCount,"active shared rule"),profileCount]
            : people?.combined ? [plural(rules.length,"active rule")]
            : [plural(active,"active rule"),profileCount,plural(rules.length-active,"inactive rule")];
        if (personal) {
            const totals=[["active","Active",active],["inactive","Inactive",rules.length-active],
                ...Object.entries(titles).map(([k,label])=>[k,label,rules.filter(r=>r.key===k).length])];
            find(".fr-summary").innerHTML=totals.map(([key,label,n])=>
                `<button type="button" data-fr="count" data-kind="${key}" aria-pressed="${filters.status===key || filters.type===key}"><b>${n}</b> ${esc(label)}</button>`).join("")+
                `<span>${esc(profileCount)}</span>`;
            if (tab!=="all" || sortField) find("[data-clear]").disabled=false;
        } else find(".fr-summary").innerHTML=summary.map(text=>`<span>${esc(text)}</span>`).join(" ");
        tabs.innerHTML=Object.entries(views).filter(([key])=>key==="all" || (key==="attention" || !health.hidden) && !people?.combined).map(([key,name])=>
            `<button type="button" data-fr="tab" data-view="${key}" aria-pressed="${tab===key}">${name}
            <span>${rules.filter(r=>accepts(r,key)).length}</span></button>`).join("");
        find("[data-fr=conditions]").hidden=health.hidden;
        find("[data-fr=review]").hidden=health.hidden;
        find("[data-fr=review]").disabled=!rules.length;
        const manageProfiles=find("[data-fr=profiles]");
        const editDraft=!find(".fd-assign").dataset.profileLibrary || model().count;
        manageProfiles.disabled=editDraft && health.hidden && draft.state().profiles.some(health.sensitive);
        manageProfiles.textContent=editDraft?"Edit profiles in draft":"Manage dietary profiles";
        if (editDraft) manageProfiles.setAttribute("aria-haspopup","dialog");
        else manageProfiles.removeAttribute("aria-haspopup");
        list.className="fd-list fr-list";
        const empty=Object.values(filters).some(Boolean) || find("[data-hc=filter]").classList.contains("hc-selected")?"No matching rules. Clear filters to see more.":people?.combined?"No active rules. Switch to one person to add a rule.":
            {attention:"No rules need attention.",possible:"No suggestions to review.",linked:"No conditions linked. Choose Add reason on a rule to link one.",
            preference:"No personal preferences selected. Choose Add reason to set one.",all:"Choose Add rule to get started."}[tab];
        const fields=visibleColumns();
        list.innerHTML=sortHeader(fields)+(ordered(items).map(markup).join("") || `<div class="fd-empty">${empty}</div>`);
        if (list.querySelector(".fr-book")) insights.loadDetails();
        find(".fr-range").textContent=personal ? `Showing ${items.length} of ${plural(rules.length,"rule")}` : items.length===rules.length
            ? plural(rules.length,"rule") : items.length+" of "+plural(rules.length,"rule");
    }
    function reveal(id,key) {
        const record=list.querySelector(`[data-fr-id="${id}"]`);
        const row=(!hiddenColumns.has(key) && record?.querySelector(key==="profile"?"[data-assign]":`[data-inline="${key}"]`)) || record?.querySelector("[data-fr=edit-rule],.fd-more");
        row?.focus({preventScroll:true});
        row?.scrollIntoView({block:"nearest"});
    }
    function lock(value) {
        for (const el of root.querySelectorAll(".fd-heading,.fr-line,.fd-filters,.fd-alerts,.fd-draft,.fr-head,.fr-sort-menu,.fr-row"))
            el.inert=value;
    }
    function close() {
        if (!editor) return;
        lock(false);
        ruleDialog.querySelector(".fr-term-editor:popover-open")?.hidePopover();
        if (ruleDialog.open) ruleDialog.close();
        editor.check?.stop();
        editor.form.remove();
        add.hidden=true;
        for (const b of root.querySelectorAll("[data-fr][aria-expanded=true]")) b.setAttribute("aria-expanded","false");
        editor=null;
    }
    function cancelEdit() {
        const {r,trigger,profilesChanged}=editor;
        close();
        if (profilesChanged) {
            render();
            reveal(r.id);
        } else trigger.focus({preventScroll:true});
    }
    ruleDialog.addEventListener("cancel",event=>{
        event.preventDefault();
        if (!busy && editor) cancelEdit();
    },{signal});
    const option=(id,text,on,disabled=false)=>`<option value="${attr(id)}"${on?" selected":""}${disabled?" disabled":""}>${esc(text)}</option>`;
    const pill=(key,label,tip)=>`<button type="button" data-reason-choice="${attr(key)}"${tip?` title="${attr(tip)}"`:""}>${esc(label)}</button>`;
    function conditionPill(id) {
        const c=editor.targets.get(id);
        if (!editor.r || people?.combined) return pill(id,c.name);
        const info=insights.sources(editor.r,c);
        return `<span class="fr-source-pair">${pill(id,c.name,editor.reasonOnly && info.tooltip)}${book(c,info,true)}</span>`;
    }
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
        return `<div class="fr-reasons"><strong>${picks.length?plural(picks.length,"possible link")+" for "+esc(r.terms.join(", ")):editor.reasonOnly?"Link a condition or choose a preference":"Reason for this rule"}</strong>
            ${picks.length?"<p>Choose only the conditions that apply to you.</p>":editor.reasonOnly?"":"<p>Optional. A reason explains this rule without changing which products match.</p>"}
            <div class="fr-pills">${[...selected].map(conditionPill).join("")}
                ${pill("preference","Personal preference")}${pill("dismiss","No reason")}</div>
            <label for="frReasonCondition">Health condition</label>
            <div class="fr-condition-controls">
                <select id="frReasonCondition" data-fr-select>
                    <option value="">${all.length?"Choose a condition…":"No conditions available"}</option>
                    ${all.map(c=>option(c.id,c.name+(c.archived?" (archived)":""),false)).join("")}</select>
                ${r && health.canManageConditions ? `<a class="fr-manage-link" href="/admin/master-data/health-conditions"
                    target="_blank" rel="noopener noreferrer" title="Open the Health Conditions Master Library in a new tab">
                    Manage conditions <span aria-hidden="true">↗</span></a>` : ""}
            </div>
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
        const {form,ids}=editor;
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
                    form.querySelector(".fr-reasons .fr-pills").insertAdjacentHTML("afterbegin",conditionPill(id));
            }
        }
        updateReasons();
        dirty();
    }
    function profileChoices(selected) {
        return model().profiles.map(p=>`<label><input name="profiles" type="checkbox" value="${attr(p.id)}"
            ${selected.has(p.id)?"checked":""}>${esc(p.name)}${p.enabled?"":" (disabled)"}</label>`).join("") || "No profiles yet.";
    }
    async function reloadProfiles() {
        const active=editor;
        if (!active?.profileUrl || active.refreshing || document.hidden || busy) return;
        const {form,r}=active;
        const status=form.querySelector("[data-fr-profile-status]");
        const submit=form.querySelector("[type=submit]");
        active.refreshing=true;
        submit.disabled=true;
        status.textContent="Checking dietary profiles…";
        try {
            const response=await fetch(active.profileUrl,{headers:{Accept:"application/json"},cache:"no-store",signal});
            if (!response.ok) throw new Error();
            const fresh=await response.json();
            if (editor!==active || signal.aborted || draft.state()!==active.state) return;
            if (fresh.owner!==document.body.dataset.userId) throw new Error();
            status.textContent="";
            try {
                if (!refreshProfiles(fresh)) return;
            } catch (error) {
                status.textContent=error.message;
                return;
            }
            active.profilesChanged=true;
            active.state=draft.state();
            active.r=model().byId.get(r.id);
            // Preserve checkbox changes made here while picking up assignments
            // made in the library. Leave the rest of the open form intact.
            const before=new Set(r.owners.map(p=>p.id));
            const checked=new Set(new FormData(form).getAll("profiles"));
            const selected=new Set(active.r.owners.map(p=>p.id));
            for (const id of before) if (!checked.has(id)) selected.delete(id);
            for (const id of checked) if (!before.has(id)) selected.add(id);
            form.querySelector(".fr-profile-choices").innerHTML=profileChoices(selected);
            if ((form.elements.when.value==="always")===r.independent)
                form.elements.when.value=active.r.independent?"always":"profile";
            impact();
            editor.check?.update();
            status.textContent="Dietary profiles updated.";
        } catch {
            if (editor===active && !signal.aborted)
                status.textContent="Couldn’t refresh profiles. Reopen the library to try again.";
        } finally {
            active.refreshing=false;
            submit.disabled=false;
        }
    }
    window.addEventListener("focus",reloadProfiles,{signal});
    document.addEventListener("visibilitychange",reloadProfiles,{signal});
    function fields(r) {
        const entry=r?draft.state().entries[r.id]:{label:"",terms:"",key:filters.type||"review",independent:true};
        const profileIds=new Set(r?r.owners.map(p=>p.id):[filters.profile]);
        const libraryUrl=r && find(".fd-assign").dataset.profileLibrary;
        return `<div class="fr-fields">
            <label>Food restriction<input name="label" value="${attr(entry.label)}" required></label>
            <label>Rule type<select name="key">${typeOptions(entry.key)}</select></label>
            <label>Profile behavior<select name="when">${behaviorOptions(entry.independent)}</select></label>
            ${r?`<div class="fr-terms" role="group" aria-labelledby="frMatchingTerms">
                <span id="frMatchingTerms">Matching terms</span>
                <input type="hidden" name="terms" value="${attr(entry.terms)}">
                <div class="fr-match-terms">${termTags(r,false)}</div>
            </div>`:`<label class="fr-terms">Matching terms<textarea name="terms" rows="2" required></textarea></label>`}
            ${ruleQuality.fields}
            <fieldset><legend>Dietary profiles</legend>
                <div class="fr-profile-choices">${profileChoices(profileIds)}</div>
                ${libraryUrl?`<a class="fr-manage-link" data-fr-profile-library href="${attr(libraryUrl)}"
                    target="_blank" rel="noopener noreferrer" title="Open Dietary Profiles in a new tab">
                    Manage dietary profiles <span aria-hidden="true">↗</span></a>
                    <div class="fr-note" role="status" data-fr-profile-status></div>`:""}
            </fieldset>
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
        lockSearch();
        editor.form.querySelector("[role=alert]").textContent="";
    }
    function lockSearch() {
        const search=editor.form.querySelector("[data-fr=find-source]");
        if (search) {
            search.disabled=true;
            search.title="Apply your changes to the draft before searching for more evidence.";
        }
    }
    function closeSources() {
        if (!sourceView) return;
        const {dialog,trigger}=sourceView;
        sourceView=null;
        dialog.close();
        dialog.remove();
        if (trigger.isConnected) trigger.focus({preventScroll:true});
    }
    signal.addEventListener("abort",()=>{
        editor?.check?.stop();
        closeSources();
    },{once:true});
    function showSources(trigger,r) {
        if (health.hidden || people?.combined) return;
        const id=trigger.dataset.condition;
        if (editor?.form.contains(trigger)) {
            const panel=editor.form.querySelector("[data-fr-proof]");
            editor.book=trigger;
            evidence();
            panel.parentElement.open=true;
            panel.querySelector("[data-fr=close-inline]").focus({preventScroll:true});
            panel.parentElement.scrollIntoView({block:"nearest"});
            return;
        }
        const c=r?.conditions.find(c=>c.id===id);
        if (!c) return;
        const dialog=document.createElement("dialog");
        dialog.className="fr-source-dialog";
        dialog.setAttribute("aria-labelledby","frSourceTitle");
        dialog.innerHTML=`<header><div><h3 id="frSourceTitle">Supporting evidence</h3>
            <p>${esc(r.label)}</p></div>
            <button type="button" data-fr="close-source" aria-label="Close supporting evidence">×</button></header>
            <div class="fr-source-body"></div>
            <footer><button type="button" data-fr="close-source">Close</button></footer>`;
        dialog.addEventListener("cancel",e=>{e.preventDefault();closeSources();});
        sourceView={dialog,trigger,r,c};
        root.append(dialog);
        evidence();
        dialog.showModal();
        insights.loadDetails();
    }
    function closeInline(focus=true) {
        const trigger=editor.book;
        editor.book=null;
        trigger.setAttribute("aria-expanded","false");
        editor.form.querySelector("[data-fr-proof]").parentElement.open=false;
        evidence();
        if (focus) trigger.focus();
    }
    function evidence() {
        if (sourceView && !health.hidden) {
            const {dialog,r,c}=sourceView;
            dialog.querySelector(".fr-source-body").innerHTML=insights.sourceContent(c,insights.sources(r,c));
        }
        if (!editor?.r || health.hidden) return;
        const panel=editor.form.querySelector("[data-fr-proof]");
        if (!panel) return;
        const {r,form,book:trigger,targets}=editor;
        const summary=panel.parentElement.querySelector("summary");
        const current=insights.facts(r);
        for (const b of form.querySelectorAll(".fr-book")) b.setAttribute("aria-expanded",String(b===trigger));
        panel.parentElement.hidden=!trigger && !current.related.length && !current.possible.length;
        summary.textContent=trigger || current.linked?"Supporting evidence":"Why these matches?";
        if (trigger) {
            const c=targets.get(trigger.dataset.condition);
            if (!panel.querySelector(".fr-source-body")) {
                panel.innerHTML=`<button type="button" data-fr="close-inline" aria-label="Close supporting evidence">×</button>
                    <div class="fr-source-body"></div>`;
            }
            panel.querySelector(".fr-source-body").innerHTML=insights.sourceContent(c,insights.sources(r,c));
        } else panel.innerHTML=panel.parentElement.hidden?"":insights.content(r);
        if (editor.dirty) {
            for (const b of panel.querySelectorAll("[data-hc]")) b.disabled=true;
            lockSearch();
        }
    }
    function refreshSources() {
        if (health.hidden || !compact || people?.combined) return;
        for (const b of root.querySelectorAll(".fr-book")) {
            const inline=editor?.form.contains(b);
            const r=inline?editor.r:model().byId.get(b.closest("[data-fr-id]").dataset.frId);
            const c=inline?editor.targets.get(b.dataset.condition):r?.conditions.find(item=>item.id===b.dataset.condition);
            if (!c) continue;
            const info=insights.sources(r,c);
            b.dataset.sourceState=info.state;
            b.title=bookTitle(c,info);
            b.setAttribute("aria-label",bookLabel(c,info));
            const name=b.parentElement.querySelector(".fr-linked,[data-reason-choice][title]");
            if (name) name.title=info.tooltip;
            const label=b.parentElement.querySelector("[data-source-label]");
            if (label) label.textContent=info.label;
        }
        evidence();
    }
    function open(r,trigger,reasonOnly=trigger.dataset.fr==="reason") {
        const previous=editor;
        close();
        if (previous?.trigger===trigger) return;
        const form=document.createElement("form");
        form.className="fr-edit";
        form.autocomplete="off";
        form.noValidate=true;
        editor={r,trigger,form,state:draft.state(),dirty:false,reasonOnly};
        const adding=!r;
        const info=!adding && !health.hidden?insights.facts(r):null;
        form.innerHTML=`${adding?`<div class="fr-pills"><strong>Add a rule</strong>
                ${health.hidden?"":'<button type="button" data-fr="library" aria-haspopup="dialog">From a condition</button>'}</div>`:
            `<header class="fr-actions">
                <h3 id="frReasonTitle">${reasonOnly?`<small>Rule reason</small>${esc(r.label || "New rule")}`:"Edit rule"}</h3>
                <button type="button" data-fr="close-reason" aria-label="Close ${reasonOnly?"reason":"rule"} editor">×</button>
            </header>`}
            ${reasonOnly?`<label class="fr-note-field">Private reason (optional)
                <textarea name="note" rows="2" maxlength="240" placeholder="Why do you use this rule?"
                    aria-describedby="frReasonHelp">${esc(editor.state.notes[r.id] || "")}</textarea>
            </label>
            <p id="frReasonHelp">This note stays private and doesn’t affect product matching.</p>`:fields(r)}
            ${health.hidden?"":reasons(r)}
            ${info?`<details><summary>Supporting evidence</summary>
            <div data-fr-proof></div></details>
            <p class="fr-recheck-note" role="status">Apply the edits to your draft to recheck sources.</p>`:""}
            <p role="alert"></p>
            <div class="fr-actions">
                ${adding||reasonOnly?"":'<button type="button" data-fr="delete">Remove rule</button>'}
                <button type="button" data-fr="cancel">Cancel</button>
                <button type="submit" class="fr-primary">${adding?"Add to draft":"Apply to draft"}</button>
            </div>`;
        if (adding) {
            add.hidden=false;
            add.append(form);
            trigger.setAttribute("aria-expanded","true");
        } else {
            ruleDialog.append(form);
            ruleDialog.showModal();
        }
        if (!health.hidden) {updateReasons(); evidence(); if (info) insights.loadDetails();}
        const proof=form.querySelector("[data-fr-proof]")?.parentElement;
        if (proof) proof.ontoggle=()=>{
            if (!proof.open && editor?.form===form && editor.book) closeInline(false);
        };
        if (!reasonOnly) {
            impact();
            const readRule=()=>{
                const selected=new FormData(form).getAll("profiles");
                const independent=form.elements.when.value==="always";
                const active=!r?.paused && (independent || model().profiles.some(p=>selected.includes(p.id) && p.enabled));
                return {...formTerms(form),id:r?.id || "new",paused:r?.paused,active,independent};
            };
            editor.check=quality.bind(form,r,readRule,terms=>{
                form.elements.terms.value=terms.join(", ");
                form.elements.terms.dispatchEvent(new Event("input",{bubbles:true}));
                if (r) form.querySelector(".fr-match-terms").innerHTML=termTags(formTerms(form),false);
            },()=>{
                if (editor.dirty) return editor.check.update();
                close();
                render();
                reveal(r.id);
            });
        }
        const library=form.querySelector("[data-fr-profile-library]");
        if (library) library.onclick=library.onauxclick=()=>{editor.profileUrl=library.href;};
        form.oninput=event=>{
            dirty();
            if (reasonOnly) return;
            if (r && event.target===form.elements.key) {
                form.querySelector(".fr-match-terms").innerHTML=termTags(formTerms(form),false);
            }
            impact();
            editor.check.update();
            // The full editor can change the rule while an old passage is visible.
            if (proof) {
                const before=editor.state.entries[r.id];
                const changed=["label","terms","key"].some(k=>form.elements[k].value.trim()!==before[k]);
                if (changed && editor.book) closeInline(false);
                form.classList.toggle("fr-recheck",changed);
            }
        };
        form.onchange=e=>{
            if (e.target.matches("[data-fr-select]")) {choose(e.target.value);e.target.value="";}
        };
        form.onsubmit=e=>{e.preventDefault();apply();};
        form.onkeydown=e=>{
            if (e.key==="Escape" && !busy) {
                e.preventDefault();
                if (editor.book) return closeInline();
                cancelEdit();
            }
        };
        (reasonOnly?form.elements.note:form.elements.label).focus({preventScroll:true});
        if (adding) form.scrollIntoView({block:"nearest"});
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
        if (!editor || busy || editor.refreshing) return;
        const active=editor;
        const {form,r,state,action,reasonOnly}=active;
        const data=new FormData(form), selected=data.getAll("profiles");
        const before=r && state.entries[r.id];
        const row=reasonOnly?before:{...(before || {origin:"manual",id:insights.uid()}),label:data.get("label").trim(),
            key:data.get("key"),terms:data.get("terms").trim(),independent:data.get("when")==="always"};
        const terms=splitFoodRestrictionTerms(row.terms);
        const error=text=>form.querySelector("[role=alert]").textContent=text;
        const note=reasonOnly?data.get("note").trim().replace(/\s+/g," "):"";
        if (reasonOnly && /https?:\/\/|@|www\./i.test(note)) return error("Leave out contact details and links.");
        if (reasonOnly && (!row.label.trim() || !terms.length)) return error("Enter a restriction name and matching terms in the table first.");
        if (!reasonOnly && (!row.label || !terms.length || (!selected.length && !row.independent))) {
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
            if (reasonOnly) {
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
    function formTerms(form) {
        const {label,key,terms}=form.elements;
        return {label:label.value,key:key.value,terms:splitFoodRestrictionTerms(terms.value)};
    }
    function changeTerm(button,r) {
        const editForm=button.closest(".fr-edit");
        if (editForm) r=formTerms(editForm);
        else {
            if (editor?.dirty || people?.combined || pendingEvidence(draft.state(),r.id)) return;
            close();
        }
        const cell=button.closest(".fr-match-terms"), action=button.dataset.fr;
        const adding=action==="term-add", index=adding?r.terms.length:Number(button.dataset.index);
        function commit(terms) {
            const value=terms.join(", ");
            if (editForm) {
                // Stay within the dialog until Apply to draft, including evidence checks.
                const input=editForm.elements.terms;
                input.value=value;
                input.dispatchEvent(new Event("input",{bubbles:true}));
                cell.innerHTML=termTags(formTerms(editForm),false);
            } else {
                draft.edit(r.id,{terms:value});
                cell.innerHTML=termTags(refreshInline(cell.closest("[data-fr-id]")),false);
            }
            const next=cell.querySelector(`[data-fr="term-edit"][data-index="${index}"]`);
            (next || cell.querySelector("[data-fr=term-add]")).focus({preventScroll:true});
        }
        const rest=r.terms.filter((_,i)=>i!==index);
        if (action==="term-remove") return commit(rest);
        const form=document.createElement("form");
        form.className="fr-term-editor";
        form.popover="auto";
        form.setAttribute("role","dialog");
        form.setAttribute("aria-label",(adding?"Add matching terms for ":"Edit matching term for ")+r.label);
        form.innerHTML=`<label>${adding?"Add matching terms":"Edit matching term"}
                <textarea rows="2" required autocomplete="off" aria-describedby="frTermHelp"></textarea></label>
            <p id="frTermHelp" role="status"></p>
            <div class="fr-actions"><button type="button">Cancel</button>
                <button type="submit" class="fr-primary">${adding?"Add":"Apply"}</button></div>`;
        const field=form.querySelector("textarea"), submit=form.querySelector("[type=submit]");
        field.value=adding?"":r.terms[index];
        const values=()=>splitFoodRestrictionTerms(field.value).filter(term=>!rest.includes(term));
        form.oninput=()=>{
            submit.disabled=!values().length;
            form.querySelector("p").textContent=field.value.trim() && submit.disabled?
                "Enter a new matching term.":"Use commas or line breaks.";
        };
        form.oninput();
        form.onsubmit=event=>{
            event.preventDefault();
            if (submit.disabled || !button.isConnected) return;
            const terms=[...rest];
            terms.splice(index,0,...values());
            form.hidePopover();
            commit(terms);
        };
        field.onkeydown=event=>{
            if (event.key==="Enter" && !event.shiftKey && !event.isComposing) {
                event.preventDefault();
                if (!submit.disabled) form.requestSubmit();
            }
        };
        form.querySelector("[type=button]").onclick=()=>{form.hidePopover();button.focus({preventScroll:true});};
        form.opener=button;
        form.ontoggle=event=>{if (event.newState==="closed") form.remove();};
        // Keep the popover inside the active modal, alongside its form.
        (editForm?ruleDialog:list).append(form);
        form.showPopover({source:button});
        placePopover(form,button);
        field.focus({preventScroll:true});
        field.select();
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
        if (key==="activation" || key==="key" || key==="independent") {
            const r=model().byId.get(id);
            const patch=key==="key"?{key:field.value}:
                key==="independent"?{independent:field.value==="always"}:activationPatch(r,field.value==="inactive");
            draft.edit(id,patch);
            render();
            reveal(id,key);
            return;
        }
        draft.edit(id,{[key]:field.value},typing);
        const r=refreshInline(record);
        field.setAttribute("aria-invalid",String(!r.label.trim()));
        if (key==="label") {
            const name=r.label || "New rule";
            const labelFor=(selector,title)=>record.querySelector(selector)?.setAttribute("aria-label",title+" for "+name);
            labelFor("[data-fr=edit-rule]","Edit rule");
            labelFor(".fd-more","Actions");
            labelFor("[data-inline=label]","Food restriction");
            labelFor(".fr-match-terms","Matching terms");
            labelFor(".fr-type","Rule type");
            labelFor("[data-inline=independent]","Profile behavior");
            labelFor(".fr-owner","Dietary profiles");
            labelFor(".fr-when","Activation");
        }
    },{signal});
    // Refresh counts and validation without moving the focused row or caret.
    function refreshInline(record) {
        const id=record.dataset.frId, {byId,changes}=refresh(), r=byId.get(id);
        record.querySelector(".fr-row").classList.toggle("fr-changed",changes.has(id));
        const reason=record.querySelector(".fr-reason-cell");
        if (reason) reason.innerHTML=why(r);
        for (const slot of list.querySelectorAll(".rq-slot"))
            slot.innerHTML=quality.indicator(byId.get(slot.closest("[data-fr-id]").dataset.frId));
        for (const button of tabs.querySelectorAll("[data-view]"))
            button.querySelector("span").textContent=model().rules.filter(item=>accepts(item,button.dataset.view)).length;
        return r;
    }
    root.addEventListener("rule-catalog-ready",()=>{
        if (!compact || !model().rules) return;
        if (sourceView || editor?.book || editor?.dirty || editor?.form.querySelector(".rq-test[open]") || editor?.profileUrl || ruleDialog.querySelector(".fr-term-editor:popover-open")) {
            refreshSources();
            insights.loadDetails();
            return;
        }
        if (!editor && (find(":is(.fd-assign,.fr-term-editor):popover-open") || list.contains(document.activeElement) && document.activeElement.matches("[data-inline]"))) {
            for (const button of list.querySelectorAll(".fr-reason-cell"))
                button.innerHTML=why(model().byId.get(button.closest("[data-fr-id]").dataset.frId));
            if (list.querySelector(".fr-book")) insights.loadDetails();
        } else if (!editor) render();
        else if (!editor.dirty && !health.hidden) {
            const r=editor.r, trigger=editor.trigger;
            const {reasonOnly}=editor;
            close();open(r,trigger,reasonOnly);
        }
    },{signal});
    function activationPatch(rule,paused) {
        // Resume in the previous mode whenever an enabled profile can run this rule.
        return !paused && needsIndependent(rule)?{paused,independent:true}:{paused};
    }
    function menuOptions(row) {
        const rule=model().byId.get(row.dataset.frId);
        const options=[["edit","Edit rule"]];
        if (row.querySelector(".fr-match-terms:not([hidden]) [data-fr=term-add]")) options.push(["term","Add matching term"]);
        options.push(["assign","Assign dietary profiles"]);
        if (!health.hidden) options.push(["reason","Manage reason"],["condition","Link health conditions"]);
        options.push(["activate",rule.active?"Deactivate rule":"Activate rule"],["remove-rule","Remove rule"]);
        return options;
    }
    function rowCommand(button,command) {
        const row=button.closest("[data-fr-id]"), r=model().byId.get(row.dataset.frId);
        if (!r || busy || editor?.dirty) return;
        if (command==="edit") return open(r,button);
        if (command==="term") return row.querySelector("[data-fr=term-add]").click();
        if (command==="reason") return open(r,button,true);
        if (command==="condition") return health.assign(r.id);
        if (command==="activate") {
            draft.edit(r.id,activationPatch(r,r.active));
            render();
            return reveal(r.id);
        }
        if (command==="assign" && !row.querySelector("[data-assign]").hidden) return row.querySelector("[data-assign]").click();
        return tool(button,command,r.id);
    }
    root.addEventListener("rule-evidence-ready",refreshSources,{signal});
    root.addEventListener("click",event=>{
        const b=event.target.closest("button");
        if (!b || busy) return;
        if (b.hasAttribute("data-reason-choice")) return choose(b.dataset.reasonChoice);
        const action=b.dataset.fr;
        const id=b.closest("[data-fr-id]")?.dataset.frId;
        const r=model().byId.get(id);
        if (!action) return;
        if (action==="count") {
            const kind=b.dataset.kind, key=Object.hasOwn(titles,kind)?"type":"status";
            filters[key]=filters[key]===kind?"":kind;
            render();
            find(`[data-fr=count][data-kind="${kind}"]`).focus({preventScroll:true});
            return;
        }
        if (action==="columns") return; // Native popover trigger.
        if (action==="restore-health") {
            columnPicker.hidePopover();
            if (health.hidden) find("[data-hc=privacy]").click();
            return;
        }
        if (action==="show-all") {
            for (const key of availableColumns()) hiddenColumns.delete(key);
            columnPicker.hidePopover();
            return saveColumns();
        }
        if (action.startsWith("term-")) return changeTerm(b,r);
        if (action==="sort") {
            const field=b.dataset.field;
            return sortBy(field,field!==sortField || !ascending,`.fr-head [data-field="${field}"]`);
        }
        if (action==="source") return showSources(b,r);
        if (action==="close-source") return closeSources();
        if (action==="close-inline") return closeInline();
        if (action==="find-source" && !health.hidden && !people?.combined) {
            const target=sourceView?.r || editor?.r;
            if (!target || editor?.dirty) return;
            closeSources();
            close();
            return health.autoLink(target.id,null,"find-evidence");
        }
        if (people?.combined && ["inspect","edit-rule","reason"].includes(action)) return people.inspect(id);
        if (action==="edit-rule" || action==="quality" || action==="reason" || action==="new") return open(r,b);
        if (action==="cancel" || action==="close-reason") return cancelEdit();
        if (action==="library") {close();return health.choices.open();}
        if (action==="delete") {
            const {trigger,r}=editor;
            close();
            return tool(trigger,"remove-rule",r.id);
        }
        if (action==="review") return health.autoLink(null,null,"complete");
        if (action==="profiles") {
            const url=find(".fd-assign").dataset.profileLibrary;
            if (!url || model().count) return tool(b,"profiles");
            return location.assign(url);
        }
        if (action==="conditions") return health.manage();
        if (action==="tab") tab=b.dataset.view;
        if (action==="compact") {
            reset();clear();layout(true);
        }
        render();
        if (action==="compact") columnButton.focus({preventScroll:true});
        if (action==="tab") tabs.querySelector("[aria-pressed=true]").focus({preventScroll:true});
    },{signal});
    window.addEventListener("beforeunload",e=>{
        if (editor?.dirty) {e.preventDefault();e.returnValue=true;}
    },{signal});
    return {quality,layout,reset,filter,draw,reveal,menuOptions,rowCommand,clearSort(){if(personal) sortField="";},get compact(){return compact;}};
}
