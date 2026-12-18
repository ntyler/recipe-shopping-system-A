(() => {
    "use strict";
    const data = JSON.parse(document.getElementById("libraryData").textContent);
    const page = document.querySelector(".hc-library");
    const find = selector => page.querySelector(selector);
    const dialog = find("dialog"), filters = find(".hc-filters"), body = find(".hc-records");
    const {key} = ConditionLibrary;
    const esc = escapeHtml, attr = escapeAttribute;
    const field = name => filters.elements.namedItem(name);
    const notify = text => { find("[role=status]").textContent = text; };
    const kinds = [...field("kind").options].map(o=>o.value).filter(Boolean);
    const today = new Date().toISOString().slice(0,10);
    const words = row => [row.name, ...row.aliases, ...row.abbreviations];
    const countRefs = n => n+" reference"+(n===1?"":"s");
    const compare = (a,b) => a.name.localeCompare(b.name, undefined, {sensitivity:"base"});
    const existing = id => data.records.find(row=>row.id===id);
    let current = 1, draft, original, busy = false, scan = "", categories, checks;
    const missing = value => !value?.trim();
    const trusted = url => /^https:\/\/(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)*(?:nih\.gov|medlineplus\.gov|cdc\.gov|fda\.gov)\/[\w./%~-]*$/i.test(url) &&
        URL.canParse(url);
    const needsReview = row => !row.reviewed_at || !row.references.length ||
        row.references.some(url=>!row.reference_details?.[url]?.reviewed_at);

    // The audit never writes. Similar names are candidates for human review only.
    function audit() {
        const seen = new Map(), close = new Map(), invalid = new Map(), ids = new Set();
        const add = (map,row,message) => map.set(row.id,[map.get(row.id),message].filter(Boolean).join(" · "));
        const similar = new Map();
        for (const row of data.records) {
            if (!row.id || ids.has(row.id)) add(invalid,row,"Invalid record ID");
            ids.add(row.id);
            if ([row.name,row.description,row.category].some(missing) || !kinds.includes(row.kind) ||
                typeof row.active!=="boolean") add(invalid,row,"Missing or invalid fields");
            if (!row.references.length || row.references.some(url=>!trusted(url)) ||
                new Set(row.references).size!==row.references.length) add(invalid,row,"Check references");
            for (const text of new Set(words(row).map(key))) {
                const other = seen.get(text);
                if (other && other!==row) {
                    add(invalid,row,"Name collision with "+other.name);
                    add(invalid,other,"Name collision with "+row.name);
                }
                seen.set(text,row);
                // Flag potential duplicates with a common long name or a generic suffix.
                const stem = text.replace(/(?:disease|syndrome|disorder)$/,"");
                const lookup = stem.length>=5 ? stem : text;
                if (!similar.has(lookup)) similar.set(lookup,new Set());
                similar.get(lookup).add(row);
            }
        }
        for (const group of similar.values()) if (group.size>1) {
            for (const row of group) add(close,row,"Compare with "+[...group].filter(r=>r!==row).map(r=>r.name).join(", "));
        }
        const issues = (test,reason) => new Map(data.records.filter(test).map(r=>[r.id,reason]));
        checks = {
            duplicates:["Review Potential Duplicates",close],
            references:["Review Missing References",issues(r=>!r.references.length,"Add a trusted reference")],
            description:["Review Missing Descriptions",issues(r=>missing(r.description),"Add an educational description")],
            category:["Review Uncategorized Conditions",issues(r=>missing(r.category) || key(r.category)==="uncategorized","Choose a category")],
            inactive:["Review Inactive Conditions",issues(r=>!r.active,"Hidden from new searches")],
            review:["Review Conditions Needing Verification",issues(needsReview,"Check review dates and references")],
            integrity:["Validate Library Integrity",invalid]
        };
        find(".hc-checks").innerHTML = Object.entries(checks).map(([code,[label,results]]) =>
            `<button type="button" data-scan="${code}">${label}<b>${results.size}</b></button>`).join("");
        const selected = field("category").value;
        const values = new Map([...data.categories,...data.records.map(r=>r.category)].filter(Boolean).map(v=>[key(v),v]));
        categories = [...values.values()].sort((a,b)=>a.localeCompare(b));
        field("category").replaceChildren(new Option("All Categories",""), ...categories.map(v=>new Option(v,key(v))));
        field("category").value = values.has(selected)?selected:"";
    }

    function results() {
        const q = key(field("query").value), sort = field("sort").value;
        const category = field("category").value, kind = field("kind").value, status = field("status").value;
        const matches = data.records.filter(r=>
            (!scan || checks[scan][1].has(r.id)) &&
            (!category || key(r.category)===category) && (!kind || r.kind===kind) &&
            (!status || (status==="active" ? r.active : status==="inactive" ? !r.active : checks[status][1].has(r.id))) &&
            (!q || [...words(r),r.category,r.kind].some(text=>key(text).includes(q))));
        return matches.sort((a,b)=>{
            if (sort==="reverse") return compare(b,a);
            if (sort==="category" || sort==="kind") return a[sort].localeCompare(b[sort]) || compare(a,b);
            if (sort.endsWith("_at")) return (Date.parse(b[sort])||0)-(Date.parse(a[sort])||0) || compare(a,b);
            return compare(a,b);
        });
    }
    const labels = [...page.querySelectorAll("thead th")].map(th=>th.textContent);
    const tagLabels = {aliases:"alias", abbreviations:"abbreviation"};
    const more = find("#hcMore"), choices = find("#hcCategories");
    let editing, tagSession, popupAnchor, initialText, dialogChanged = false;
    // Metadata keys can arrive in a different order after a reload.
    function editableValues(row) {
        return JSON.stringify([row.name,row.aliases,row.abbreviations,row.category,row.kind,row.active,
            row.description,row.reviewed_at,row.references.map(url=>{
                const info=row.reference_details?.[url];
                return [url,info?.title,info?.publisher,info?.notes,info?.reviewed_at];
            })]);
    }
    const dirty = () => !!draft && (!original || editableValues(original)!==editableValues(draft));
    const plus = (action, label) => `<span class="unit-master-alias-actions"><button type="button" data-${action}
        aria-label="${attr(label)}" title="${attr(label)}">+</button></span>`;

    function chips(name, values, expanded=false) {
        const label=tagLabels[name], limit=name==="aliases"?2:1;
        const shown=expanded?values:values.slice(0,limit);
        const items=shown.map((text,i)=>`<span class="hc-tag">
            <button type="button" data-tag-edit="${i}" aria-label="Edit ${label} ${attr(text)}">${esc(text)}</button>
            <button type="button" data-tag-remove="${i}" aria-label="Remove ${label} ${attr(text)}">×</button>
        </span>`).join("");
        const toggle=values.length>limit ? `<button type="button" class="hc-link" data-expand aria-expanded="${expanded}">${expanded?"Less":(values.length-limit)+" more"}</button>` : "";
        return (items || `<span class="unit-master-no-aliases">No ${name}</span>`)+toggle;
    }
    function tags(row,name) {
        const label=tagLabels[name];
        return `<div data-tags="${name}" role="group" aria-label="${name} for ${attr(row.name)}">
            <div class="unit-master-aliases">
                <span class="unit-master-alias-chip-list">${chips(name,row[name])}</span>
                ${plus("tag-add","Add "+label)}
            </div>
            <input hidden name="${name}" aria-label="${label}" placeholder="Add ${label}" autocomplete="off">
        </div>`;
    }
    function inlineText(row,name,label,placeholder) {
        const combo=name==="category";
        return `<label class="hc-inline ${combo?"hc-category":"hc-name"}">
            <span aria-hidden="true">${esc(row[name] || placeholder)}</span>
            <input name="${name}" value="${attr(row[name])}" placeholder="${placeholder}" autocomplete="off"
                aria-label="${label}" maxlength="${combo?60:80}" required
                ${combo?'role="combobox" aria-expanded="false" aria-autocomplete="list" aria-controls="hcCategories"':""}>
        </label>`;
    }
    function display(row) {
        const title=attr(row.name || "new condition");
        const issue=scan && checks[scan][1].get(row.id);
        const cells=[
            inlineText(row,"name","Health condition name","Condition name")+
                (issue?`<small class="hc-issue">${esc(issue)}</small>`:""),
            tags(row,"aliases"), tags(row,"abbreviations"),
            inlineText(row,"category","Condition category","Choose or type"),
            `<label class="hc-inline hc-kind"><span aria-hidden="true">${esc(row.kind)}</span>
                <select name="kind" aria-label="Condition type">${kinds.map(k=>`<option ${k===row.kind?"selected":""}>${esc(k)}</option>`).join("")}</select>
            </label>`,
            `<div class="unit-master-aliases hc-refs">
                <button type="button" class="hc-link" data-details="references" aria-label="${countRefs(row.references.length)} for ${title}">${countRefs(row.references.length)}</button>
                ${row.references.length<6?plus("new-ref","Add reference"):""}
            </div>`,
            `<label class="hc-switch"><input name="active" role="switch" type="checkbox" ${row.active?"checked":""} aria-label="Active for ${title}">
                <span>${row.active?"Active":"Inactive"}</span></label>`,
            `<div class="hc-actions">
                <span data-row-tools></span>
                <button type="button" data-more title="More actions" aria-expanded="false" aria-controls="hcMore" aria-label="More actions for ${title}">•••</button>
            </div>`
        ];
        return `<tr tabindex="-1" data-id="${attr(row.id)}" ${row.id?"":"data-pinned"}>
            ${cells.map((cell,i)=>`<td data-label="${labels[i]}">${cell}</td>`).join("")}</tr>`;
    }
    function render(reveal) {
        closePopup();
        tagSession=null;
        if (!dirty()) draft=original=null;
        const rows = results();
        const limit = Number(field("limit").value) || rows.length || 1;
        const pages = Math.max(1,Math.ceil(rows.length/limit));
        const index = rows.findIndex(r=>r.id===reveal);
        current = index>=0 ? Math.floor(index/limit)+1 : Math.min(pages,Math.max(1,current));
        const start = (current-1)*limit, visible = rows.slice(start,start+limit);
        const pinned = draft && !visible.some(r=>r.id===draft.id);
        if (pinned) visible.unshift(draft);
        body.innerHTML = visible.map(row=>display(row.id===draft?.id?draft:row)).join("");
        editing=draft && [...body.rows].find(row=>row.dataset.id===draft.id);
        if (pinned) editing.setAttribute("data-pinned","");
        if (editing) sync();
        find(".hc-empty").hidden = !!(rows.length || draft);
        find(".hc-empty").textContent = scan && !checks[scan][1].size ? "No records need attention for this check." :
            "No conditions match your filters. Clear filters to see all records.";
        find("[data-count]").textContent = `Showing ${rows.length?start+1:0}–${Math.min(rows.length,start+limit)} of ${rows.length} health conditions`;
        find("[data-page]").textContent = `Page ${current} of ${pages}`;
        find("[data-prev]").disabled = busy || current===1;
        find("[data-next]").disabled = busy || current===pages;
        find("[data-new]").disabled = busy || draft?.id==="";
        find(".hc-scan-filter").hidden = !scan;
        if (scan) find(".hc-scan-filter strong").textContent = checks[scan][0];
        page.querySelectorAll("[data-scan]").forEach(b=>b.setAttribute("aria-pressed",String(scan===b.dataset.scan)));
        return index>=0;
    }

    // Match Equipment's single pending row. Switching fields never replaces the row.
    function begin(row) {
        if (busy) return false;
        if (row && row===editing) return true;
        if (dirty()) {
            if (!window.confirm("Discard unsaved changes to this condition?")) return false;
            if (editing.hasAttribute("data-pinned")) editing.remove();
            else editing.outerHTML=display(original);
        }
        tagSession=null;
        editing=row;
        original=row && existing(row.dataset.id);
        draft=original ? structuredClone(original) : {
            id:"",name:"",category:"",kind:kinds[0],aliases:[],abbreviations:[],
            active:true,description:"",references:[],reviewed_at:null
        };
        find("[data-new]").disabled=!original;
        find("[data-error]").textContent="";
        notify("");
        if (!row) {
            render();
            editing.scrollIntoView({block:"center"});
            editing.querySelector("[name=name]").focus({preventScroll:true});
        }
        return true;
    }
    function cancel() {
        const id=draft.id;
        original=draft=null;
        find("[data-error]").textContent="";
        notify("Changes canceled.");
        render();
        (find(`tr[data-id="${id}"] [name=name]`) || find("[data-new]")).focus({preventScroll:true});
    }
    function showError(fieldName,message) {
        const target=editing.querySelector(`[name="${fieldName}"]`) || editing.querySelector("[data-details]");
        const error=document.createElement("small");
        error.id="hcInlineError";
        error.className="hc-issue";
        error.setAttribute("role","alert");
        error.textContent=message;
        target.closest("td").append(error);
        target.setAttribute("aria-invalid","true");
        target.setAttribute("aria-describedby",error.id);
    }
    function sync() {
        if (dialog.open) return refreshDetails();
        const changed=dirty();
        const failure=changed && validate();
        find("[data-error]").textContent="";
        editing.classList.toggle("hc-editing",changed);
        const actions=editing.querySelector("[data-row-tools]");
        if (!changed) actions.replaceChildren();
        else {
            if (!actions.childElementCount) actions.innerHTML=`<button type="button" data-save class="hc-primary">Save</button>
                <button type="button" data-cancel>Cancel</button>`;
            actions.querySelector("[data-save]").disabled=!!failure || busy;
        }
        editing.querySelector("#hcInlineError")?.remove();
        editing.querySelectorAll("[aria-invalid]").forEach(el=>{
            el.removeAttribute("aria-invalid");
            el.removeAttribute("aria-describedby");
        });
        if (failure && (original || draft[failure[0]] || ["description","references"].includes(failure[0]))) {
            showError(...failure);
        }
        notify(!changed?"":draft.id?"Unsaved changes":"New condition · Add a name, category, description and reference.");
    }

    function refreshChips(group, expanded=true) {
        const name=group.dataset.tags, row=group.closest("tr");
        const record=!row || row===editing?draft:existing(row.dataset.id);
        group.querySelector(".unit-master-alias-chip-list").innerHTML=chips(name,record[name],expanded);
    }
    function startTag(group,index) {
        const input=group.querySelector("input"), values=draft[input.name];
        tagSession={input,index,values};
        input.value=values[index] || "";
        input.hidden=false;
        input.focus();
        input.select();
    }
    function updateTag() {
        const {input,values,index}=tagSession;
        const parts=input.value.split(/[,\n]/).map(v=>v.trim()).filter(Boolean);
        const next=[...values];
        if (parts.length) next.splice(index??next.length,index==null?0:1,...parts);
        draft[input.name]=next;
        sync();
    }
    function inputTag(el) {
        updateTag();
        if (el.value.endsWith(",")) {
            const group=el.closest("[data-tags]");
            finishTag();
            startTag(group);
        }
    }
    function finishTag(revert=false) {
        if (!tagSession) return;
        const {input,values}=tagSession;
        const group=input.closest("[data-tags]");
        tagSession=null;
        if (revert) draft[input.name]=values;
        input.hidden=true;
        input.value="";
        refreshChips(group);
        sync();
    }

    // Both menus use the same viewport-aware placement as Equipment's alias editor.
    function positionPopup() {
        if (!popupAnchor) return;
        const menu=popupAnchor.name==="category"?choices:more;
        MasterDataAliasEditor.positionPopover(menu,popupAnchor);
    }
    function closePopup() {
        if (!popupAnchor) return;
        popupAnchor.setAttribute("aria-expanded","false");
        popupAnchor.removeAttribute("aria-activedescendant");
        popupAnchor=null;
        for (const menu of [more,choices]) if (menu.matches(":popover-open")) menu.hidePopover();
    }
    function showPopup(menu,anchor) {
        if (popupAnchor!==anchor) closePopup();
        popupAnchor=anchor;
        anchor.setAttribute("aria-expanded","true");
        if (!menu.matches(":popover-open")) menu.showPopover();
        positionPopup();
    }
    for (const menu of [more,choices]) menu.addEventListener("beforetoggle",e=>{
        if (e.newState==="closed" && popupAnchor) {
            popupAnchor.setAttribute("aria-expanded","false");
            popupAnchor.removeAttribute("aria-activedescendant");
            popupAnchor=null;
        }
    });
    window.addEventListener("resize",positionPopup);
    document.addEventListener("scroll",positionPopup,true);
    function suggestCategories(input, all=false) {
        const value=input.value.trim(), q=key(value);
        const matches=categories.filter(c=>all || key(c).includes(q));
        const create=q && validText(value,60) && !categories.some(c=>key(c)===q);
        if (create) matches.push(value);
        if (!matches.length) return closePopup();
        choices.innerHTML=matches.map((c,i)=>`<div id="hcOption${i}" role="option" data-value="${attr(c)}"
            aria-selected="false">${create && c===value?"Create “"+esc(c)+"”":esc(c)}</div>`).join("");
        input.removeAttribute("aria-activedescendant");
        showPopup(choices,input);
    }
    function chooseCategory(value) {
        const input=popupAnchor;
        closePopup();
        input.value=value;
        input.blur();
    }
    choices.onmousedown=e=>e.preventDefault();
    choices.onclick=e=>{
        const option=e.target.closest("[role=option]");
        if (option && popupAnchor) chooseCategory(option.dataset.value);
    };
    function categoryKeys(input,e) {
        if (!popupAnchor) suggestCategories(input,true);
        const options=[...choices.children], selected=choices.querySelector('[aria-selected="true"]');
        if (!options.length || popupAnchor!==input) return;
        if (e.key==="Enter") {
            chooseCategory(selected?.dataset.value ?? input.value);
            return;
        }
        const next=e.key==="ArrowDown"?options.indexOf(selected)+1:selected?options.indexOf(selected)-1:options.length-1;
        const option=options[(next+options.length)%options.length];
        if (selected) selected.setAttribute("aria-selected","false");
        option.setAttribute("aria-selected","true");
        input.setAttribute("aria-activedescendant",option.id);
        option.scrollIntoView({block:"nearest"});
    }
    more.onclick=e=>{
        const section=e.target.dataset.details;
        if (!section) return;
        const anchor=popupAnchor;
        closePopup();
        anchor.focus({preventScroll:true});
        openDetails(section);
    };
    more.onkeydown=e=>{
        if (e.key==="Escape") {
            e.preventDefault();
            popupAnchor.focus({preventScroll:true});
            closePopup();
        }
    };

    // Edit a working copy. The existing table draft stays intact until Apply.
    const inside=selector=>dialog.querySelector(selector);
    const detail=name=>inside(`[name="${name}"]`);
    const compact=window.matchMedia("(max-width: 860px)");
    const tabs=[...dialog.querySelectorAll("[data-tab]")];
    const refs=createConditionReferences(dialog,{trusted,validText,today,refresh:refreshDetails});
    let openingDraft, openingValues, activeTab, backdropDown;

    function selectTab(name) {
        activeTab=name;
        for (const tab of tabs) {
            const selected=tab.dataset.tab===name;
            tab.setAttribute("aria-selected",String(selected));
            tab.tabIndex=selected?0:-1;
            const panel=inside("#"+tab.getAttribute("aria-controls"));
            panel.hidden=compact.matches && !selected;
            if (compact.matches) panel.setAttribute("role","tabpanel");
            else panel.removeAttribute("role");
        }
        if (compact.matches && name==="info") inside("[data-record-info]").open=true;
        inside(".hc-details").scrollTop=0;
    }
    for (const [index,tab] of tabs.entries()) {
        tab.onclick=()=>selectTab(tab.dataset.tab);
        tab.onkeydown=e=>{
            const next={ArrowRight:index+1,ArrowLeft:index-1,Home:0,End:tabs.length-1}[e.key];
            if (next==null) return;
            e.preventDefault();
            const target=tabs[(next+tabs.length)%tabs.length];
            target.focus();
            target.click();
        };
    }
    compact.onchange=()=>{
        if (dialog.open) selectTab(document.activeElement.closest("[data-panel]")?.dataset.panel || activeTab);
    };
    function fitViewport() {
        if (!window.visualViewport || !dialog.open) return;
        const {height,offsetTop}=window.visualViewport;
        dialog.style.setProperty("--hc-height",height+"px");
        dialog.style.setProperty("--hc-top",offsetTop+"px");
    }
    window.visualViewport?.addEventListener("resize",fitViewport);
    window.visualViewport?.addEventListener("scroll",fitViewport);

    function refreshDetails() {
        for (const name of ["name","category","kind","description"]) draft[name]=detail(name).value.trim();
        draft.reviewed_at=detail("reviewed_at").value || null;
        draft.active=detail("active").checked;
        const {references,metadata,error}=refs.collect();
        draft.references=references;
        // Omitting this field tells the API to keep previous metadata, even after a clear.
        draft.reference_details=metadata;
        const status=draft.active?"Active":"Inactive";
        inside("#libraryEdit").textContent=draft.id ? draft.name || "Edit Health Condition" : "New Health Condition";
        inside("[data-status]").textContent=inside(".hc-switch span").textContent=status;
        inside("[data-status]").dataset.active=String(draft.active);
        inside("[data-counter]").textContent=detail("description").value.length+" / 240";
        const info=[
            ["Record ID",draft.id || "Assigned on save"],["Created",draft.created_at?.slice(0,10)],
            ["Last modified",draft.updated_at?.slice(0,10)],["Condition last reviewed",draft.reviewed_at || "Not reviewed"],
            ["References",String(references.length)],["Status",status]
        ];
        inside("[data-timestamps]").innerHTML=info.map(([label,value])=>
            `<div><dt>${label}</dt><dd>${esc(value || "—")}</dd></div>`).join("");

        const failure=validateCondition() ||
            (!validText(draft.description,240) && ["description","Enter a plain text educational description."]) ||
            (!detail("reviewed_at").validity.valid && ["reviewed_at","Choose a valid condition review date through today."]);
        inside("#panel-condition").querySelectorAll("[aria-invalid]").forEach(el=>{
            el.removeAttribute("aria-invalid");
            el.removeAttribute("aria-describedby");
        });
        if (failure) {
            const input=detail(failure[0]);
            const target=input.closest("[data-tags]") || input;
            target.setAttribute("aria-invalid","true");
            target.setAttribute("aria-describedby","hcConditionError");
        }
        inside("[data-condition-error]").textContent=failure?.[1] || "";
        inside("[data-tab=condition]").classList.toggle("hc-invalid",!!failure);
        inside("[data-tab=sources]").classList.toggle("hc-invalid",!!error);
        const message=inside("[role=alert]");
        const problem=failure?.[1] || error;
        if (message.textContent!==problem) message.textContent=problem;
        inside("[type=submit]").disabled=!!(failure || error);
        const values=editableValues(draft);
        openingValues ??= values;
        dialogChanged=openingValues!==values;
        inside("[data-unsaved]").hidden=!dialogChanged;
    }
    function openDetails(section) {
        finishTag();
        closePopup();
        openingDraft=draft;
        draft=structuredClone(openingDraft);
        openingValues=null;
        for (const name of ["name","category","kind","description","reviewed_at"]) detail(name).value=draft[name] || "";
        detail("active").checked=draft.active;
        detail("reviewed_at").max=today;
        for (const name of ["aliases","abbreviations"]) inside(`[data-field="${name}"]`).innerHTML=tags(draft,name);
        const url=refs.load(draft,section);
        const info=inside("[data-record-info]");
        info.open=section==="info";
        selectTab(info.open?"info":section==="description"?"condition":"sources");
        refreshDetails();
        // A native modal makes external popovers inert, so host the shared picker here.
        dialog.append(choices);
        dialog.showModal();
        fitViewport();
        inside(".hc-details").scrollTop=0;
        const focus=info.open?info.querySelector("summary"):activeTab==="sources"?url:detail("name");
        focus.focus({preventScroll:true});
        (info.open?info:focus).scrollIntoView({block:"nearest"});
    }
    function closeDetails(apply=false) {
        if (!apply) draft=openingDraft;
        openingDraft=null;
        dialogChanged=false;
        tagSession=null;
        closePopup();
        page.append(choices);
        dialog.close();
        if (apply) {
            const rowId=draft.id;
            render();
            if (editing) notify("Changes applied to draft. Save the row to update the library.");
            (editing?.querySelector("[data-save]:enabled") || find(`tr[data-id="${rowId}"] [data-more]`))?.focus();
        }
    }
    function dismiss() {
        if (!dialogChanged || window.confirm("Discard unsaved changes in this dialog?")) closeDetails();
    }
    function outside(e) {
        if (e.target!==dialog) return false;
        const rect=dialog.getBoundingClientRect();
        return e.clientX<rect.left || e.clientX>rect.right || e.clientY<rect.top || e.clientY>rect.bottom;
    }
    dialog.onpointerdown=e=>{backdropDown=outside(e);};
    dialog.oncancel=e=>{e.preventDefault();dismiss();};
    inside("[data-close]").onclick=dismiss;
    inside("[data-cancel-details]").onclick=()=>closeDetails();
    inside("form").onsubmit=e=>{
        e.preventDefault();
        finishTag();
        refreshDetails();
        if (!inside("[type=submit]").disabled) closeDetails(true);
    };
    dialog.oninput=e=>{
        if (e.isComposing) return;
        if (e.target===tagSession?.input) return inputTag(e.target);
        if (e.target.name==="category") suggestCategories(e.target);
        refreshDetails();
    };
    dialog.addEventListener("focusout",e=>{
        if (!dialog.open) return;
        const input=e.target;
        if (input===tagSession?.input) finishTag();
        if (input.name==="category") {
            closePopup();
            input.value=categories.find(c=>key(c)===key(input.value)) || input.value.trim();
            refreshDetails();
        }
    });
    dialog.onclick=e=>{
        if (backdropDown && outside(e)) return dismiss();
        if (e.target.name==="category") suggestCategories(e.target,true);
        const button=e.target.closest("[data-tags] button");
        if (button) {
            const group=button.closest("[data-tags]");
            finishTag();
            editTag(button,group);
        }
    };

    function validText(text,limit) {
        return key(text) && text.length<=limit && !/@|https?:|www\./i.test(text);
    }

    function validateCondition() {
        if (!validText(draft.name,80)) return ["name","Enter a valid health condition name."];
        if (!validText(draft.category,60)) return ["category","Choose or enter a valid category."];
        const seen=new Set();
        for (const fieldName of ["name","aliases","abbreviations"]) {
            const entries=fieldName==="name"?[draft.name]:draft[fieldName];
            if (entries.length>30) return [fieldName,"Enter up to 30 "+fieldName+"."];
            for (const text of entries) {
                const word=key(text);
                if (!validText(text,80)) return [fieldName,"Use a name or alias of up to 80 characters."];
                const owner=data.records.find(r=>r.id!==draft.id && words(r).some(x=>key(x)===word));
                if (owner) return [fieldName,`“${text}” already belongs to ${owner.name}. Review that entry first.`];
                const legacy=original && original[fieldName].includes(text) && word===key(original.name) &&
                    word===key(draft.name) && entries.filter(t=>t===text).length===1;
                if (seen.has(word) && !legacy) return [fieldName,`Remove the duplicate “${text}”.`];
                seen.add(word);
            }
        }
    }
    function validate() {
        const failure=validateCondition();
        if (failure) return failure;
        if (missing(draft.description)) return ["description","Use + to add a description and reference."];
        if (!draft.references.length || !draft.references.every(trusted)) return ["references","Add a valid public reference."];
    }

    async function save() {
        if (busy || !dirty() || validate()) return;
        const enabled=page.querySelectorAll("button:enabled,input:enabled,select:enabled");
        enabled.forEach(el=>el.disabled=true);
        busy=true;
        notify("Saving…");
        find("[data-error]").textContent="";
        let result;
        try {
            const response=await fetch("/api/master-data/health-conditions",{
                method:"POST",headers:{"Content-Type":"application/json"},
                body:JSON.stringify({record:draft,revision:data.revision})
            });
            result=await response.json();
            if (!response.ok || !result.record) result={error:result.error || "Unable to save. Check your access.",field:result.field};
        } catch {
            result={error:"Could not save. Check your connection and access, then try again."};
        } finally {
            busy=false;
            enabled.forEach(el=>el.disabled=false);
        }
        if (result.error) {
            notify("Changes remain in your draft.");
            if (result.field) showError(result.field,result.error);
            else {
                find("[data-error]").textContent=result.error;
                find("[data-error]").scrollIntoView({block:"nearest"});
            }
            return;
        }
        if (original) data.records[data.records.indexOf(original)]=result.record;
        else data.records.push(result.record);
        data.revision=result.revision;
        if (typeof BroadcastChannel!=="undefined") {
            const channel=new BroadcastChannel("pantry-condition-library");
            channel.postMessage("refresh");
            channel.close();
        }
        draft=original=null;
        audit();
        const visible=render(result.record.id);
        notify("Saved "+result.record.name+(visible?".":" · Hidden by current filters."));
        const edit=find(`tr[data-id="${result.record.id}"] [name=name]`);
        if (edit) {
            edit.closest("tr").focus({preventScroll:true});
            edit.scrollIntoView({block:"nearest"});
        } else find("[data-count]").scrollIntoView({block:"nearest"});
    }

    function filter() {
        current=1;
        render();
    }
    function reset(code="") {
        filters.reset();
        scan=code;
        filter();
    }
    filters.onsubmit=e=>{e.preventDefault();filter();};
    filters.onchange=e=>{if (e.target.tagName==="SELECT") filter();};
    field("query").oninput=filter;
    find("[data-reset]").onclick=()=>reset();
    find(".hc-scan-filter button").onclick=()=>reset();
    find(".hc-checks").onclick=e=>{
        const button=e.target.closest("[data-scan]");
        if (!button || busy) return;
        reset(button.dataset.scan);
        find(".hc-scan-filter").scrollIntoView({block:"start"});
        find(".hc-scan-filter button").focus({preventScroll:true});
    };
    find("[data-prev]").onclick=()=>{current--;render();};
    find("[data-next]").onclick=()=>{current++;render();};
    find("[data-new]").onclick=()=>begin(null);
    function update(input) {
        const row=input.closest("tr");
        if (!begin(row)) {
            const saved=existing(row.dataset.id);
            if (input.type==="checkbox") input.checked=saved.active;
            else input.value=saved[input.name];
            return;
        }
        const value=input.type==="checkbox"?input.checked:input.value;
        draft[input.name]=value;
        if (input.name==="active") row.querySelector(".hc-switch span").textContent=value?"Active":"Inactive";
        if (input.closest(".hc-inline")) input.previousElementSibling.textContent=value || input.placeholder;
        sync();
    }
    body.addEventListener("focusin",e=>{
        const input=e.target;
        if (!input.matches(".hc-inline input")) return;
        initialText=input.value;
        input.select();
    });
    body.oninput=e=>{
        const el=e.target;
        if (!el.name || e.isComposing) return;
        if (el===tagSession?.input) return inputTag(el);
        update(el);
        if (el.name==="category" && el.closest("tr")===editing) suggestCategories(el);
    };
    body.addEventListener("focusout",e=>{
        const el=e.target;
        if (el===tagSession?.input) finishTag();
        if (el===popupAnchor && el.name==="category") closePopup();
        if (el.matches(".hc-inline input")) {
            const canonical=el.name==="category" && categories.find(c=>key(c)===key(el.value));
            el.value=canonical || el.value.trim();
            if (el.value!==initialText || (el.closest("tr")===editing && el.value!==draft[el.name])) update(el);
        }
    });
    body.onkeydown=dialog.onkeydown=e=>{
        const el=e.target;
        if (e.isComposing || busy) return;
        if (el.name==="category" && ["ArrowDown","ArrowUp","Enter"].includes(e.key)) {
            e.preventDefault();
            return categoryKeys(el,e);
        }
        if (e.key==="Escape" && el===popupAnchor) {
            e.preventDefault();
            return closePopup();
        }
        if (!["Enter","Escape"].includes(e.key)) return;
        if (el===tagSession?.input) {
            e.preventDefault();
            const group=el.closest("[data-tags]");
            finishTag(e.key==="Escape");
            group.querySelector("[data-tag-add]").focus();
        } else if (el.matches(".hc-inline input")) {
            e.preventDefault();
            if (e.key==="Escape") el.value=initialText;
            el.blur();
        }
    };
    // A chip editor may collapse on blur. Keep the clicked button in place
    // until its action has been identified.
    body.onmousedown=dialog.onmousedown=e=>{
        if (tagSession && e.target.closest(dialog.open?"[data-tags] button":"button")) e.preventDefault();
    };
    body.onclick=e=>{
        if (busy) return;
        const button=e.target.closest("button"), row=e.target.closest("tr");
        if (!button) {
            if (e.target.name==="category") suggestCategories(e.target,true);
            return;
        }
        const group=button.closest("[data-tags]");
        if (button.hasAttribute("data-expand")) return editTag(button,group);
        finishTag();
        if (button.hasAttribute("data-cancel")) return cancel();
        if (button.hasAttribute("data-save")) return save();
        if (!begin(row)) return;
        if (button.hasAttribute("data-more")) {
            showPopup(more,button);
            more.querySelector("button").focus({preventScroll:true});
        } else if (button.dataset.details) openDetails(button.dataset.details);
        else if (button.hasAttribute("data-new-ref")) openDetails("new-ref");
        else if (group) editTag(button,group);
    };
    function editTag(button,group) {
        if (button.hasAttribute("data-expand")) {
            const expanded=button.getAttribute("aria-expanded")!=="true";
            refreshChips(group,expanded);
            group.querySelector("[data-expand]")?.focus({preventScroll:true});
            return;
        }
        if (button.hasAttribute("data-tag-remove")) {
            draft[group.dataset.tags].splice(Number(button.dataset.tagRemove),1);
            refreshChips(group);
            sync();
            group.querySelector("[data-tag-add]").focus({preventScroll:true});
        } else startTag(group,button.hasAttribute("data-tag-edit")?Number(button.dataset.tagEdit):undefined);
    }
    window.addEventListener("beforeunload",e=>{
        if (!dirty() && !dialogChanged) return;
        e.preventDefault();
        e.returnValue="";
    });
    try {
        audit();
        render(data.selected);
        if (data.selected) {
            const selected=find(`tr[data-id="${data.selected}"]`);
            begin(selected);
            selected.scrollIntoView({block:"center"});
            openDetails("description");
        }
    } catch (err) {
        find("[data-count]").textContent="Unable to display the library.";
        find("[data-error]").textContent="Reload the page to try again.";
        throw err;
    }
})();
