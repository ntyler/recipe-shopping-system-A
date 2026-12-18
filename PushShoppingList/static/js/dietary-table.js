// A shared rule has one editable row, regardless of how many profiles use it.
// Only keep a draft in memory, scoped to the revision rendered by the server.
function createDietaryRuleTable({root,list,data,rules,titles,more,render,placePopover,signal,draft}) {
    const esc = escapeHtml, attr = escapeAttribute;
    const bar = root.querySelector(".fd-draft");
    const message = bar.querySelector("[role=status]");
    const picker = root.querySelector(".fd-assign");
    const confirm = root.querySelector(".fd-confirm");
    const profiles = data.dietary.profiles;
    const byProfile = new Map(profiles.map(p=>[p.id,p]));
    const columns = {profile:"Dietary Profile",label:"Food Restriction",terms:"Matching Terms",key:"Rule Type"};
    const actions = Object.fromEntries([...bar.querySelectorAll("button")].map(b=>[b.dataset.tableAction,b]));
    const editors = [...root.querySelectorAll(".fd-heading [data-profile-command]:enabled,[data-rules-edit],[data-profile-view]")];
    const checks = createDietaryChecks(data);
    const barSize = new ResizeObserver(()=>{
        list.style.setProperty("--fd-draft-height",bar.offsetHeight+"px");
    });
    barSize.observe(bar);
    signal.addEventListener("abort",()=>barSize.disconnect());
    const collator = new Intl.Collator(undefined,{numeric:true,sensitivity:"base"});
    let busy = false, typing;
    draft.sort ||= {field:"profile",asc:true};
    draft.initial ||= Object.fromEntries(rules.map(r=>[r.id,{
        label:r.label, terms:r.terms.join(", "), key:r.key,
        profiles:r.owners.map(p=>p.id), independent:r.independent
    }]));
    draft.history ||= createEditHistory(draft.initial);
    const current = id=>draft.history.current[id];
    const dirty = ()=>draft.history.current !== draft.initial &&
        rules.some(r=>current(r.id)!==draft.initial[r.id]);
    const invalid = entry=>!entry.label.trim() || !splitFoodRestrictionTerms(entry.terms).length;
    const profileText = entry=>entry.profiles.map(id=>byProfile.get(id).name).join(", ") || "Independent";
    const active = entry=>entry.independent || entry.profiles.some(id=>byProfile.get(id).enabled);

    // Filters use pending values. A field stays in place until the next explicit sort or filter.
    function rows() {
        return rules.map(r=>{
            const entry = current(r.id);
            if (entry===draft.initial[r.id]) return r;
            const owners = entry.profiles.map(id=>byProfile.get(id));
            const terms = splitFoodRestrictionTerms(entry.terms);
            const search = [entry.label,titles[entry.key],...terms,...owners.map(p=>p.name)].join(" ").toLowerCase();
            return {...r,...entry,owners,terms,search,active:active(entry)};
        });
    }
    function sync(error="") {
        const changed = rules.filter(r=>current(r.id)!==draft.initial[r.id]);
        const bad = changed.some(r=>invalid(current(r.id)));
        const count = changed.length;
        const pending = !!count || busy;
        for (const el of editors) el.disabled = pending;
        bar.hidden = !pending && !draft.history.next("redo");
        actions.undo.disabled = busy || !draft.history.next("undo");
        actions.redo.disabled = busy || !draft.history.next("redo");
        actions.discard.disabled = busy;
        actions.save.disabled = !count || bad || busy;
        list.inert = busy;
        message.classList.toggle("fd-warn",Boolean(error || bad));
        const text = error || (busy ? "Saving changes…" : bad ? "Enter a name and at least one term for each rule." :
            count ? count+" unsaved rule"+(count===1?"":"s")+" · Totals reflect saved rules" : "No pending changes");
        if (message.textContent!==text) message.textContent = text;
    }
    function edit(row, change, group) {
        const id = row.dataset.rid;
        const next = {...current(id),...change};
        const original = draft.initial[id];
        if (JSON.stringify(current(id))===JSON.stringify(next)) return;
        const value = JSON.stringify(original)===JSON.stringify(next) ? original : next;
        draft.history.record({...draft.history.current,[id]:value},"Edit food restriction",group);
        row.classList.toggle("fd-changed",value!==original);
        if (row.nextElementSibling?.classList.contains("fd-extra")) row.nextElementSibling.remove();
        sync();
    }

    function markup(r) {
        const entry = current(r.id);
        const label = attr(entry.label);
        const changed = entry!==draft.initial[r.id];
        const cell = (field,content)=>`<td data-column="${field}" data-caption="${columns[field]}">${content}</td>`;
        const input = (field,bad)=>cell(field,`<textarea rows="1" autocomplete="off" required data-cell="${field}"
            ${field==="terms"?'title="Separate matching terms with commas or line breaks."':""}
            aria-label="${columns[field]} for ${label}" aria-invalid="${bad}" placeholder="${columns[field]}">${esc(entry[field])}</textarea>`);
        return `<tr data-rid="${r.id}" class="${changed?"fd-changed":""}">
            ${cell("profile",`<button type="button" data-assign aria-expanded="false" aria-controls="fdProfileChoices"
                aria-label="Dietary profiles for ${label}" aria-describedby="fd-owners-${r.id}"><span id="fd-owners-${r.id}">${esc(profileText(entry))}</span>
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m5 9 7 7 7-7"/></svg></button>
                <small data-inactive ${active(entry)?"hidden":""}>Inactive</small>`)}
            ${input("label",!entry.label.trim())}
            ${input("terms",!splitFoodRestrictionTerms(entry.terms).length)}
            ${cell("key",`<select data-cell="key" data-category="${entry.key}" aria-label="Rule type for ${label}">
                ${Object.entries(titles).map(([key,title])=>`<option value="${key}" ${entry.key===key?"selected":""}>${title}</option>`).join("")}
                </select>${r.conflict.length?'<small class="fd-warn">Conflict</small>':""}
                ${r.duplicate.length?'<small class="fd-warn">Possible duplicate</small>':""}`)}
            <td data-column="actions">${more("table-"+r.id,entry.label)}</td>
        </tr>`;
    }
    function draw(items,filtering) {
        list.className = "fd-list fd-table";
        sync();
        if (!items.length) {
            list.innerHTML = `<div class="fd-empty">${filtering?"No matching restrictions. Try another search or clear your filters.":
                "No food restriction rules yet. Choose Edit Rules to add your first rule."}</div>`;
            return;
        }
        const {field,asc} = draft.sort;
        const value = ({id})=>field==="profile" ? profileText(current(id)) : field==="key" ? titles[current(id).key] : current(id)[field];
        items.sort((a,b)=>collator.compare(value(a),value(b))*(asc?1:-1));
        list.innerHTML = `<table aria-label="Editable food restrictions">
            <thead><tr>${Object.entries(columns).map(([key,name])=>
                `<th scope="col" data-column="${key}" aria-sort="${field===key?(asc?"ascending":"descending"):"none"}">
                    <button type="button" data-sort="${key}">${name}
                        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v16m-6-6 6 6 6-6"/></svg>
                    </button></th>`).join("")}
                <th scope="col" data-column="actions">Actions</th></tr></thead>
            <tbody>${items.map(markup).join("")}</tbody></table>`;
        resize();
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
    list.addEventListener("focusin",()=>{typing={};},{signal});
    function labelControls(row, label) {
        row.querySelector("[data-assign]").setAttribute("aria-label","Dietary profiles for "+label);
        row.querySelector("[data-cell=terms]").setAttribute("aria-label","Matching Terms for "+label);
        row.querySelector("[data-cell=key]").setAttribute("aria-label","Rule type for "+label);
        row.querySelector(".fd-more").setAttribute("aria-label","Actions for "+label);
    }
    list.addEventListener("input",event=>{
        const field = event.target, key = field.dataset.cell;
        if (!key || busy) return;
        const row = field.closest("tr");
        if (key==="key") field.dataset.category=field.value;
        else {
            if (key==="label") labelControls(row,field.value.trim() || "unnamed rule");
            field.setAttribute("aria-invalid",String(key==="label" ? !field.value.trim() : !splitFoodRestrictionTerms(field.value).length));
            resize([field]);
        }
        edit(row,{[key]:field.value},key==="key"?null:typing);
    },{signal});
    list.addEventListener("click",event=>{
        const button = event.target.closest("button");
        if (!button || busy) return;
        const field = button.dataset.sort;
        if (field) {
            draft.sort={field,asc:field!==draft.sort.field || !draft.sort.asc};
            render();
            list.querySelector(`[data-sort="${field}"]`).focus({preventScroll:true});
        } else if (button.hasAttribute("data-assign")) assign(button);
        else if (button.hasAttribute("data-close-detail")) {
            const detail = button.closest("tr");
            detail.previousElementSibling.querySelector(".fd-more").focus();
            detail.remove();
        }
    },{signal});

    function showDetails(row,html,why) {
        let detail = row.nextElementSibling;
        if (!detail?.classList.contains("fd-extra")) {
            row.insertAdjacentHTML("afterend",`<tr class="fd-extra"><td colspan="5">
                <button type="button" data-close-detail>Close details</button>${html}</td></tr>`);
            detail = row.nextElementSibling;
        }
        const explanation = detail.querySelector(".dp-why");
        if (why) explanation.open = true;
        detail.querySelector(why?".dp-why summary":"[data-close-detail]").focus();
        detail.scrollIntoView({block:"nearest"});
    }

    function assign(button) {
        const row = button.closest("tr"), entry = current(row.dataset.rid);
        const choice = (id,name,checked)=>`<label><input type="checkbox" value="${id}" ${checked?"checked":""}>${esc(name)}</label>`;
        picker.innerHTML = `<strong>Dietary profiles</strong>
            ${profiles.map(p=>choice(p.id,p.name+(p.enabled?"":" · Disabled"),entry.profiles.includes(p.id))).join("") ||
                "<p>Choose New Dietary Profile to create your first profile.</p>"}
            ${choice("independent","Keep active independently",entry.independent)}
            <p role="status"></p><div class="fd-actions">
                <button type="button" data-back>Cancel</button><button type="button" data-apply>Apply</button></div>`;
        const apply = picker.querySelector("[data-apply]");
        function selection() {
            const ids = Array.from(picker.querySelectorAll("input:checked"),el=>el.value);
            return {independent:ids.includes("independent"),profiles:ids.filter(id=>id!=="independent")};
        }
        picker.oninput = ()=>{
            const value = selection();
            apply.disabled = !value.independent && !value.profiles.length;
            picker.querySelector("p[role=status]").textContent = apply.disabled ? "Choose a profile or keep the rule independent." :
                value.independent ? "This rule stays active even when its profiles are disabled." :
                active(value) ? "This rule applies while any selected profile is active." : "All selected profiles are disabled. This rule will be inactive.";
        };
        picker.oninput();
        picker.querySelector("[data-back]").onclick=()=>picker.hidePopover();
        apply.onclick = ()=>{
            const value = selection();
            edit(row,value);
            button.querySelector("span").textContent = profileText(value);
            row.querySelector("[data-inactive]").hidden = active(value);
            picker.hidePopover();
            button.focus({preventScroll:true});
        };
        picker.onbeforetoggle = event=>button.setAttribute("aria-expanded",String(event.newState==="open"));
        picker.showPopover({source:button});
        placePopover(picker,button);
        picker.querySelector("input").focus({preventScroll:true});
    }
    function hidePicker(event) {
        if ((event.type==="resize" || !picker.contains(event.target)) && picker.matches(":popover-open")) picker.hidePopover();
    }
    window.addEventListener("resize",hidePicker,{signal});
    document.addEventListener("scroll",hidePicker,{capture:true,signal});

    // Rebuild all categories together, keeping row metadata aligned even when a rule moves.
    // Never infer the payload from the sorted, filtered subset in the DOM.
    function payload() {
        const empty = ()=>Object.fromEntries(Object.keys(titles).map(key=>[key,[]]));
        const food_rules = empty(), rows = empty();
        const links = profiles.map(p=>({...p,rule_ids:p.rule_ids.filter(id=>current(id).profiles.includes(p.id))}));
        for (const r of rules) {
            const {key,label,terms,independent,profiles:ids} = current(r.id);
            const values = terms===draft.initial[r.id].terms ? r.terms : splitFoodRestrictionTerms(terms);
            food_rules[key].push({label:label.trim(),terms:values});
            rows[key].push({id:r.id,origin:r.origin,independent});
            for (const p of links) if (ids.includes(p.id) && !p.rule_ids.includes(r.id)) p.rule_ids.push(r.id);
        }
        return {food_rules,dietary:{revision:draft.revision,profiles:links,rows}};
    }
    function approve(entries) {
        confirm.querySelector("[data-checks]").innerHTML = entries.map(text=>
            `<label><input type="checkbox" required>${esc(text)}</label>`).join("");
        confirm.returnValue = "cancel";
        return new Promise(resolve=>{
            confirm.addEventListener("close",()=>resolve(confirm.returnValue==="confirm"),{once:true});
            confirm.showModal();
        });
    }
    async function save() {
        if (busy || actions.save.disabled) return;
        const body = payload();
        const sensitive = body.dietary.profiles.filter((p,i)=>checks.health(p.kind,p.name) &&
            p.rule_ids.some(id=>!profiles[i].rule_ids.includes(id)));
        const eligibility = checks.eligibilityChecks(body.food_rules,body.dietary);
        const describe = c=>`${c.action} product eligibility · ${titles[c.category]} · ${c.label}`;
        const approvals = sensitive.map(p=>"Save new rule assignments for “"+p.name+"” in my private settings.")
            .concat(eligibility.map(describe));
        if (approvals.length && !await approve(approvals)) return;
        body.approvals = {consent:sensitive.map(p=>p.id),eligibility:eligibility.map(c=>c.id)};
        const section = "food_restrictions";
        busy = true;
        sync();
        try {
            try {
                await postRulesChange(section,body);
            } catch (error) {
                if (!error.checks?.length) throw error;
                if (!await approve(error.checks.map(describe))) {
                    busy = false;
                    return sync();
                }
                body.approvals.eligibility.push(...error.checks.map(c=>c.id));
                await postRulesChange(section,body);
            }
        } catch (error) {
            busy = false;
            sync(error.message);
            return;
        }
        draft.history = createEditHistory(draft.initial);
        const region = appMainScrollRegion(), top = region?.scrollTop;
        const text = await refreshSavedRules(section,"Food Restriction Rules");
        if (region) region.scrollTop=top;
        if (root.isConnected) message.textContent="Rules saved. Reload to see your changes.";
        showRecipeQuantityUpdatedMessage("","","",text);
    }
    bar.addEventListener("click",event=>{
        const action = event.target.closest("button")?.dataset.tableAction;
        if (!action || busy) return;
        if (action==="save") return save();
        if (action==="discard") draft.history=createEditHistory(draft.initial);
        else draft.history.move(action);
        render();
        if (bar.hidden) root.querySelector("[data-profile-view=table]").focus({preventScroll:true});
        else if (actions[action].disabled) bar.querySelector("button:enabled")?.focus({preventScroll:true});
    },{signal});
    window.addEventListener("beforeunload",event=>{
        if (dirty()) {
            event.preventDefault();
            event.returnValue=true;
        }
    },{signal});
    return {draw,rows,dirty,showDetails};
}
