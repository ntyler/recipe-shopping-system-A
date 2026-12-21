// All views render these same controls. Group-specific DOM IDs keep shared rows accessible.
function createDietaryRuleTable({root,list,draft,titles,more,render,refresh,placePopover,signal,focusRule,requestDelete,health}) {
    const esc = escapeHtml, attr = escapeAttribute;
    const picker = root.querySelector(".fd-assign");
    const columns = {profile:"Dietary Profile",condition:"Health Conditions",label:"Food Restriction",terms:"Matching Terms",key:"Rule Type",evidence:"Evidence",independent:"Independent"};
    const independentHelp = "Checked rules can run when profiles are disabled. Unchecked rules need an enabled profile. Paused rules stay inactive.";
    const collator = new Intl.Collator(undefined,{numeric:true,sensitivity:"base"});
    let typing, interacted;
    const touched = new Set();
    const missing = (r,key)=>key==="label" ? !r.label.trim() : !r.terms.length;
    const invalid = (r,key)=>missing(r,key) && (!r.pin || touched.has(r.id+key));
    const profileText = r=>r.owners.map(p=>p.name).join(", ") || "Independent";
    const warning = r=>r.conflict.length ? "Conflict" : r.duplicate.length ? "Possible duplicate" : "";
    const trash = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7"/></svg>';
    const cancel = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M6 18 18 6"/></svg>';
    function markup(r,group,changes) {
        const entry = draft.state().entries[r.id];
        const name = attr(entry.label || "unnamed rule");
        const uid = group+"-"+r.id;
        const fresh = !draft.initial.entries[r.id];
        const cell = (field,content)=>`<td data-column="${field}" data-caption="${columns[field]}">${content}</td>`;
        const input = field=>cell(field,`<textarea rows="1" autocomplete="off" required data-cell="${field}"
            ${field==="terms"?'title="Separate matching terms with commas or line breaks."':""}
            ${r.pin && field==="label" ? 'aria-describedby="fd-new-'+uid+'"' : ""}
            aria-label="${columns[field]} for ${name}" aria-invalid="${invalid(r,field)}" placeholder="${columns[field]}">${esc(entry[field])}</textarea>`);
        const remove = fresh ? "Cancel new rule" : "Delete rule";
        return `<tr data-rid="${r.id}" class="fd-rule ${changes.has(r.id)?"fd-changed":""}" ${fresh?"data-new":""} ${r.pin?"data-pinned":""}>
            ${cell("profile",`<div class="fd-profile-field">
                ${r.pin ? '<span class="fd-new" id="fd-new-'+uid+'">NEW</span>' : ""}
                <button type="button" data-assign aria-expanded="false" aria-controls="fdProfileChoices"
                aria-label="Dietary profiles for ${name}" aria-describedby="fd-owners-${uid}"><span id="fd-owners-${uid}">${esc(profileText(r))}</span>
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m5 9 7 7 7-7"/></svg></button></div>
                <small data-inactive ${r.active?"hidden":""}>Inactive</small>`)}
            ${health.hidden ? "" : cell("condition",health.cell(r))}
            ${input("label")}
            ${input("terms")}
            ${cell("key",`<select data-cell="key" data-category="${r.key}" aria-label="Rule type for ${name}">
                ${Object.entries(titles).map(([key,title])=>`<option value="${key}" ${r.key===key?"selected":""}>${title}</option>`).join("")}
                </select><small class="fd-warn" ${warning(r)?"":"hidden"}>${warning(r)}</small>`)}
            ${health.hidden ? "" : cell("evidence",health.insights.badge(r))}
            ${cell("independent",`<label class="fd-independent" title="${independentHelp}"><input type="checkbox" data-cell="independent"
                aria-label="Independent activation for ${name}" aria-description="${independentHelp}" ${r.independent?"checked":""}><span>Independent</span></label>`)}
            <td data-column="actions"><div class="fd-row-tools">
                <button type="button" data-delete title="${remove}" aria-label="${remove} for ${name}">${fresh?cancel:trash}</button>
                ${more(uid,entry.label)}</div></td>
        </tr>${health.insights.detail(r)}`;
    }
    function html(items,group,changes) {
        if (!items.length) return "";
        const {field,asc} = draft.sort || (group==="table" ? {field:"profile",asc:true} : {});
        const value = r=>field==="evidence" ? health.insights.status(r) : field==="condition" ? r.conditions.map(c=>c.name).join(", ") :
            field==="profile" ? profileText(r) : field==="key" ? titles[r.key] : String(draft.state().entries[r.id][field]);
        if (field || draft.state().pinned.length) items.sort((a,b)=>
            (b.pin || 0)-(a.pin || 0) || (field ? collator.compare(value(a),value(b))*(asc?1:-1) : 0));
        return `<table aria-label="Editable food restrictions">
            <thead><tr>${Object.entries(columns).filter(([key])=>!["condition","evidence"].includes(key) || !health.hidden).map(([key,name])=>
                `<th scope="col" data-column="${key}" aria-sort="${field===key?(asc?"ascending":"descending"):"none"}">
                    <button type="button" data-sort="${key}" ${key==="independent"?`title="${independentHelp}"`:""}>${name}
                        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v16m-6-6 6 6 6-6"/></svg>
                    </button></th>`).join("")}
                <th scope="col" data-column="actions">Actions</th></tr></thead>
            <tbody>${items.map(r=>markup(r,group,changes)).join("")}</tbody></table>`;
    }

    // Older browsers lack field-sizing. Batch reads and writes for large rule sets.
    const autoSize = CSS.supports("field-sizing","content");
    function resize(inputs) {
        if (autoSize || !list.matches(".fd-table")) return;
        const areas = inputs || [...list.querySelectorAll("textarea")];
        for (const area of areas) area.style.height="auto";
        const heights = areas.map(area=>area.scrollHeight+2);
        areas.forEach((area,i)=>area.style.height=heights[i]+"px");
    }
    if (!autoSize) {
        let width;
        const observer = new ResizeObserver(([box])=>{
            if (box.contentRect.width===width) return;
            width=box.contentRect.width;
            resize();
        });
        observer.observe(list);
        signal.addEventListener("abort",()=>observer.disconnect());
    }
    function labelControls(row, label) {
        row.querySelector("[data-hc=link]")?.setAttribute("aria-label","Health conditions for "+label);
        row.querySelector("[data-assign]").setAttribute("aria-label","Dietary profiles for "+label);
        row.querySelector("[data-cell=label]").setAttribute("aria-label","Food Restriction for "+label);
        row.querySelector("[data-cell=terms]").setAttribute("aria-label","Matching Terms for "+label);
        row.querySelector("[data-cell=key]").setAttribute("aria-label","Rule type for "+label);
        row.querySelector("[data-cell=independent]").setAttribute("aria-label","Independent activation for "+label);
        const remove = row.querySelector("[data-delete]");
        remove.setAttribute("aria-label",remove.title+" for "+label);
        row.querySelector(".fd-more").setAttribute("aria-label","Actions for "+label);
    }
    list.addEventListener("focusin",()=>{typing={};},{signal});
    // Autofocus on Add Rule alone is not an attempt to fill out a field.
    for (const event of ["pointerdown","keydown"]) list.addEventListener(event,e=>{
        if (e.target.matches("textarea[data-cell]")) interacted=e.target;
    },{signal});
    list.addEventListener("focusout",event=>{
        const field=event.target;
        if (field!==interacted) return;
        interacted=null;
        const row=field.closest("tr[data-pinned]");
        if (!row) return;
        const id=row.dataset.rid, key=field.dataset.cell;
        touched.add(id+key);
        const bad=key==="label" ? !field.value.trim() : !splitFoodRestrictionTerms(field.value).length;
        for (const copy of list.querySelectorAll(`tr[data-rid="${id}"] [data-cell="${key}"]`))
            copy.setAttribute("aria-invalid",String(bad));
    },{signal});
    function showMissing(rules) {
        for (const r of rules) for (const key of ["label","terms"]) {
            if (missing(r,key)) touched.add(r.id+key);
        }
        render(null,true);
    }
    list.addEventListener("input",event=>{
        const field = event.target, key = field.dataset.cell;
        if (!key) return;
        const row = field.closest("tr"), id = row.dataset.rid;
        const group = row.closest("[data-group]")?.dataset.group;
        const text = field.tagName==="TEXTAREA";
        const value = key==="independent" ? field.checked : field.value;
        if (!draft.edit(id,{[key]:value},text?typing:null)) {
            field.checked = true;
            return assign(row.querySelector("[data-assign]"),true);
        }
        if (!text) {
            render();
            focusRule(id,key,group);
            return;
        }
        // Do not replace the input or move the caret while a user is typing.
        interacted=field;
        const {byId,changes} = refresh();
        const changed = byId.get(id);
        const areas = [];
        for (const copy of list.querySelectorAll(`tr[data-rid="${id}"]`)) {
            const area = copy.querySelector(`[data-cell="${key}"]`);
            if (field!==area) area.value=value;
            areas.push(area);
            area.setAttribute("aria-invalid",String(invalid(changed,key)));
            copy.classList.toggle("fd-changed",changes.has(id));
            if (key==="label") labelControls(copy,value.trim() || "unnamed rule");
        }
        for (const extra of list.querySelectorAll(".fd-extra")) extra.remove();
        health.insights.sync();
        for (const flag of list.querySelectorAll("td .fd-warn")) {
            const message = warning(byId.get(flag.closest("tr").dataset.rid));
            if (flag.textContent!==message) {
                flag.textContent=message;
                flag.hidden=!message;
            }
        }
        resize(areas);
    },{signal});
    list.addEventListener("click",event=>{
        const button = event.target.closest("button");
        if (!button) return;
        const field = button.dataset.sort;
        if (field) {
            const group = button.closest("[data-group]")?.dataset.group;
            draft.sort={field,asc:button.closest("th").getAttribute("aria-sort")!=="ascending"};
            render();
            const parent = group ? list.querySelector(`[data-group="${group}"]`) : list;
            (parent?.querySelector(`[data-sort="${field}"]`) || root.querySelector("[data-filter=search]")).focus({preventScroll:true});
        } else if (button.hasAttribute("data-assign")) assign(button);
        else if (button.hasAttribute("data-delete")) requestDelete(button);
        else if (button.hasAttribute("data-close-detail")) {
            const detail = button.closest("tr");
            detail.previousElementSibling.querySelector(".fd-more").focus();
            detail.remove();
        }
    },{signal});

    function showDetails(row,html,why) {
        let detail = row.nextElementSibling;
        if (!detail?.classList.contains("fd-extra")) {
            row.insertAdjacentHTML("afterend",`<tr class="fd-extra"><td colspan="${row.cells.length}">
                <button type="button" data-close-detail>Close details</button>${html}</td></tr>`);
            detail = row.nextElementSibling;
        }
        const explanation = detail.querySelector(".dp-why");
        if (why) explanation.open = true;
        detail.querySelector(why?".dp-why summary":"[data-close-detail]").focus();
        detail.scrollIntoView({block:"nearest"});
    }

    function assign(button, unlink = false) {
        const row = button.closest("tr, [data-fr-id]"), id = row.dataset.rid || row.dataset.frId;
        const {entries,profiles} = draft.state();
        const entry = entries[id];
        const choice = (id,name,checked)=>`<label><input type="checkbox" value="${id}" ${checked?"checked":""}>${esc(name)}</label>`;
        const editDraft = !picker.dataset.profileLibrary || draft.summary().count > 0;
        picker.innerHTML = `<strong>Dietary profiles</strong>
            ${editDraft ? '<button type="button" data-profiles>Edit profiles in draft</button>' :
                `<a class="fd-profile-library" href="${attr(picker.dataset.profileLibrary)}">Manage dietary profiles</a>`}
            ${profiles.length?'<input type="search" data-search-profiles placeholder="Search profiles" aria-label="Search dietary profiles">':""}
            ${health.visibleProfiles(profiles).map(p=>choice(p.id,p.name+(p.enabled?"":" · Disabled"),p.rule_ids.includes(id))).join("") ||
                "<p>Create a dietary profile to group your rules.</p>"}
            ${choice("independent","Keep active independently",entry.independent && !unlink)}
            <p role="status"></p><div class="fd-actions">
                <button type="button" data-back>Cancel</button><button type="button" data-apply>Apply</button></div>`;
        const apply = picker.querySelector("[data-apply]");
        function selection() {
            const ids = Array.from(picker.querySelectorAll("input:checked"),el=>el.value);
            return {independent:ids.includes("independent"),profiles:ids.filter(id=>id!=="independent")};
        }
        picker.oninput = ()=>{
            const query = picker.querySelector("[data-search-profiles]")?.value.trim().toLowerCase();
            for (const label of picker.querySelectorAll("label:not(:last-of-type)")) label.hidden = !!query && !label.textContent.toLowerCase().includes(query);
            const value = selection();
            apply.disabled = !value.independent && !value.profiles.length;
            picker.querySelector("p[role=status]").textContent = apply.disabled ? "Choose a profile or keep the rule independent." :
                entry.paused ? "This rule is paused. Use Activation in All rules to resume it." :
                value.independent ? "This rule stays active even when its profiles are disabled." :
                profiles.some(p=>p.enabled && value.profiles.includes(p.id)) ? "This rule applies while any selected profile is active." : "All selected profiles are disabled. This rule will be inactive.";
        };
        picker.oninput();
        if (editDraft) picker.querySelector("[data-profiles]").onclick = () => picker.hidePopover();
        picker.querySelector("[data-back]").onclick=()=>picker.hidePopover();
        apply.onclick = ()=>{
            const value = selection();
            const group = row.closest("[data-group]")?.dataset.group;
            picker.hidePopover();
            draft.edit(id,{independent:value.independent},null,value.profiles);
            render();
            focusRule(id,"profile",group);
        };
        picker.onbeforetoggle = event=>button.setAttribute("aria-expanded",String(event.newState==="open"));
        picker.opener=button;
        picker.showPopover({source:button});
        placePopover(picker,button);
        picker.querySelector("input").focus({preventScroll:true});
    }
    function positionPicker(event) {
        if (!picker.matches(":popover-open") || (event.type==="scroll" && picker.contains(event.target))) return;
        const anchor=picker.opener, rect=anchor.getBoundingClientRect();
        if (!anchor.isConnected || rect.bottom<0 || rect.top>=innerHeight) picker.hidePopover();
        else placePopover(picker,anchor);
    }
    window.addEventListener("resize",positionPicker,{signal});
    document.addEventListener("scroll",positionPicker,{capture:true,signal});

    return {html,resize,showDetails,assign,showMissing};
}
