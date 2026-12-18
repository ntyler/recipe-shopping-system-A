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
    let detailsStartedEdit = false;
    const missing = value => !value?.trim();
    const trusted = url => /^https:\/\/(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)*(?:nih\.gov|medlineplus\.gov|cdc\.gov|fda\.gov)\/[\w./%~-]*$/i.test(url);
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
        find("#hcCategories").replaceChildren(...categories.map(v=>new Option(v,v)));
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
    function rowMarkup(row, cells, editing=false) {
        return `<tr data-id="${attr(row.id)}" ${editing?'class="hc-editing"':""} ${row.id?"":"data-pinned"}>
            ${cells.map((cell,i)=>`<td data-label="${labels[i]}">${cell}</td>`).join("")}</tr>`;
    }
    function display(row) {
        const tags = [...row.aliases,...row.abbreviations], issue = scan && checks[scan][1].get(row.id);
        const aliases = tags.map(t=>`<span class="hc-tag">${esc(t)}</span>`);
        return rowMarkup(row, [
            `<strong>${esc(row.name)}</strong>${issue?`<small class="hc-issue">${esc(issue)}</small>`:""}`,
            `<div class="hc-tags">${aliases.slice(0,2).join("") || "—"}</div>` +
                (tags.length>2?`<details><summary>${tags.length-2} more</summary><div class="hc-tags">${aliases.slice(2).join("")}</div></details>`:""),
            esc(row.category || "Uncategorized"), esc(row.kind),
            `<button type="button" class="hc-link" data-details="references" aria-label="${countRefs(row.references.length)} for ${attr(row.name)}">${countRefs(row.references.length)}</button>`,
            `<span class="hc-badge" data-active="${row.active}">${row.active?"Active":"Inactive"}</span>`,
            `<div class="hc-actions"><button type="button" data-edit aria-label="Edit ${attr(row.name)}">Edit</button>
                <button type="button" data-details="description" title="Details and references" aria-label="More about ${attr(row.name)}">•••</button></div>`,
        ]);
    }

    function tagsEditor(fieldName,label) {
        return `<div data-tags="${fieldName}">
            <div class="hc-tags"></div>
            <input name="${fieldName}" aria-label="${label}" placeholder="${label}" maxlength="${80*30}" autocomplete="off">
        </div>`;
    }
    function editor() {
        return rowMarkup(draft,[
            `<input name="name" maxlength="80" required aria-label="Health condition name" autocomplete="off" placeholder="Condition name" value="${attr(draft.name)}">
             <small data-similar></small>`,
            tagsEditor("aliases","Aliases")+tagsEditor("abbreviations","Abbreviations"),
            `<input name="category" list="hcCategories" aria-label="Condition category" placeholder="Choose or type" maxlength="60" required value="${attr(draft.category)}">`,
            `<select name="kind" aria-label="Condition type">${kinds.map(k=>`<option ${k===draft.kind?"selected":""}>${esc(k)}</option>`).join("")}</select>`,
            `<button type="button" class="hc-link" data-details="references">${countRefs(draft.references.length)}</button>
             <button type="button" data-details="description">Details</button>`,
            `<label class="hc-switch"><input name="active" type="checkbox" ${draft.active?"checked":""}> <span>${draft.active?"Active":"Inactive"}</span></label>`,
            `<div class="hc-actions"><button type="button" data-save class="hc-primary">Save</button><button type="button" data-cancel>Cancel</button></div>`
        ],true);
    }

    function render(reveal) {
        const rows = results();
        const limit = Number(field("limit").value) || rows.length || 1;
        const pages = Math.max(1,Math.ceil(rows.length/limit));
        const index = rows.findIndex(r=>r.id===reveal);
        current = index>=0 ? Math.floor(index/limit)+1 : Math.min(pages,Math.max(1,current));
        const start = (current-1)*limit, visible = rows.slice(start,start+limit);
        const pinned = draft && !visible.some(r=>r.id===draft.id);
        body.innerHTML = (pinned?editor():"") + visible.map(row=>row.id===draft?.id ? editor() : display(row)).join("");
        find(".hc-empty").hidden = !!(rows.length || draft);
        find(".hc-empty").textContent = scan && !checks[scan][1].size ? "No records need attention for this check." :
            "No conditions match your filters. Clear filters to see all records.";
        find("[data-count]").textContent = `Showing ${rows.length?start+1:0}–${start+visible.length} of ${rows.length} health conditions`;
        find("[data-page]").textContent = `Page ${current} of ${pages}`;
        find("[data-prev]").disabled = busy || current===1;
        find("[data-next]").disabled = busy || current===pages;
        find("[data-new]").disabled = busy || draft?.id==="";
        find(".hc-scan-filter").hidden = !scan;
        if (scan) find(".hc-scan-filter strong").textContent = checks[scan][0];
        page.querySelectorAll("[data-scan]").forEach(b=>b.setAttribute("aria-pressed",String(scan===b.dataset.scan)));
        if (draft) {
            showTags("aliases");
            showTags("abbreviations");
            similar();
        }
        return index>=0;
    }

    const split = text => text.split(/[,\n]/).map(s=>s.trim()).filter(Boolean);
    function showTags(name) {
        const container = find(`[data-tags="${name}"] .hc-tags`);
        container.innerHTML = draft[name].map((text,i)=>`<span class="hc-tag">
            <button type="button" data-tag-edit="${i}" aria-label="Edit ${attr(text)}">${esc(text)}</button>
            <button type="button" data-tag-remove="${i}" aria-label="Remove ${attr(text)}">×</button></span>`).join("");
    }
    function commitTags(input) {
        if (!input.value.trim()) return;
        draft[input.name].push(...split(input.value));
        input.value="";
        showTags(input.name);
        similar();
    }
    function similar() {
        const name = key(draft.name);
        const same = data.records.find(r=>r.id!==draft.id && words(r).some(t=>
            name && (name===key(t) || (name.length>=4 && (key(t).includes(name) || name.includes(key(t)))))));
        find("[data-similar]").textContent = same ? "Check against "+same.name : "";
    }
    function begin(record) {
        if (!canLeave()) return false;
        original = record;
        draft = record ? structuredClone(record) : {
            id:"",name:"",category:"",kind:kinds[0],aliases:[],abbreviations:[],
            active:true,description:"",references:[],reviewed_at:null
        };
        notify(record?"Editing "+record.name:"New condition · Add a description and reference in Details.");
        find("[data-error]").textContent="";
        render(record?.id);
        focusEditor();
        return true;
    }
    function focusEditor() {
        const input=find(".hc-editing [name=name]");
        input.scrollIntoView({block:"nearest"});
        input.focus({preventScroll:true});
    }
    function canLeave() {
        if (!draft) return true;
        const dirty = !original || JSON.stringify(draft)!==JSON.stringify(original);
        return !busy && (!dirty || window.confirm("Discard unsaved changes to this condition?"));
    }
    function cancel() {
        const id=draft.id;
        original=draft=null;
        find("[data-error]").textContent="";
        notify("Changes canceled.");
        render();
        (find(`tr[data-id="${id}"] [data-edit]`) || find("[data-new]")).focus({preventScroll:true});
    }
    function error(fieldName,message) {
        const alert = find("[data-error]");
        alert.textContent=message;
        const input = find(`.hc-editing [name="${fieldName}"]`);
        if (input) {
            input.setAttribute("aria-invalid","true");
            input.setAttribute("aria-describedby","hcRecordError");
            input.focus();
        } else if (["description","references","reviewed_at"].includes(fieldName)) {
            openDetails(fieldName);
            dialog.querySelector("[role=alert]").textContent=message;
        } else alert.scrollIntoView({block:"nearest"});
    }

    function addReference(url="", info={}) {
        const container = find("[data-references]");
        const fieldset=document.createElement("fieldset");
        fieldset.innerHTML=`<legend>Reference</legend>
            <label>URL<input type="url" name="url" maxlength="500" required placeholder="https://" value="${attr(url)}"></label>
            <label>Title<input name="title" maxlength="160" value="${attr(info.title||"")}"></label>
            <label>Publisher or organization<input name="publisher" maxlength="100" value="${attr(info.publisher||"")}"></label>
            <label>Reference last reviewed<input type="date" max="${today}" name="ref-date" value="${attr(info.reviewed_at||"")}"></label>
            <label>Administrative notes<textarea name="notes" rows="2" maxlength="400">${esc(info.notes||"")}</textarea></label>
            <div class="hc-actions">
                <a target="_blank" rel="noopener noreferrer">Open reference ↗</a>
                <button type="button">Remove reference</button>
            </div>`;
        const input=fieldset.querySelector("input"), link=fieldset.querySelector("a");
        input.oninput=()=>{
            const value=input.value.trim();
            link.hidden=!trusted(value);
            if (link.hidden) link.removeAttribute("href"); else link.href=value;
        };
        input.oninput();
        fieldset.querySelector("button").onclick=()=>{
            fieldset.remove();
            find("[data-add-ref]").disabled=false;
            find("[data-add-ref]").focus();
        };
        container.append(fieldset);
        find("[data-add-ref]").disabled=container.children.length>=6;
        return input;
    }

    function openDetails(section, started=false) {
        detailsStartedEdit=started;
        find("#libraryEdit").textContent=draft.name.trim() || "New Health Condition";
        find("dialog [name=description]").value=draft.description || "";
        const date=find("dialog [name=reviewed_at]");
        date.value=draft.reviewed_at || "";
        date.max=today;
        find("[data-timestamps]").textContent=draft.id ?
            `Created ${draft.created_at.slice(0,10)} · Updated ${draft.updated_at.slice(0,10)}`:"";
        find("[data-references]").replaceChildren();
        for (const url of draft.references) addReference(url,draft.reference_details?.[url]);
        if (!draft.references.length) addReference();
        find("dialog [role=alert]").textContent="";
        dialog.showModal();
        find(".hc-details").scrollTop=0;
        find(section==="references"?"dialog [name=url]":`dialog [name="${section}"]`).focus();
    }
    function closeDetails() {
        dialog.close();
        if (detailsStartedEdit) cancel();
    }
    dialog.oncancel=e=>{e.preventDefault();closeDetails();};
    find("[data-close]").onclick=find("[data-cancel-details]").onclick=closeDetails;
    find("[data-add-ref]").onclick=()=>addReference().focus();
    find("dialog form").onsubmit=e=>{
        e.preventDefault();
        const alert=find("dialog [role=alert]");
        function fail(input,message) {
            alert.textContent=message;
            input.setAttribute("aria-invalid","true");
            input.focus();
        }
        const description=find("dialog [name=description]"), date=find("dialog [name=reviewed_at]");
        if (!key(description.value)) return fail(description,"Enter an educational description.");
        if (!date.validity.valid) return fail(date,"Choose a valid date through today.");
        const details={}, urls=[];
        for (const group of dialog.querySelectorAll("fieldset")) {
            const input=name=>group.querySelector(`[name="${name}"]`);
            const url=input("url").value.trim();
            if (!trusted(url)) return fail(input("url"),"Use a direct HTTPS page from NIH, MedlinePlus, CDC or FDA.");
            if (urls.includes(url)) return fail(input("url"),"Remove the duplicate URL.");
            if (!input("ref-date").validity.valid) return fail(input("ref-date"),"Choose a valid reference review date through today.");
            urls.push(url);
            const info={title:input("title").value.trim(),publisher:input("publisher").value.trim(),
                notes:input("notes").value.trim(),reviewed_at:input("ref-date").value || null};
            if (Object.values(info).some(Boolean)) details[url]=info;
        }
        if (!urls.length) return fail(find("[data-add-ref]"),"Add at least one public reference.");
        Object.assign(draft,{description:description.value.trim(),reviewed_at:date.value||null,references:urls,reference_details:details});
        dialog.close();
        find("[data-error]").textContent="";
        notify("Details applied to this row. Select Save to update the library.");
        render();
        find("[data-save]").focus();
    };
    dialog.oninput=e=>e.target.removeAttribute("aria-invalid");

    function validate() {
        if (!key(draft.name)) return ["name","Enter a health condition name."];
        if (!key(draft.category)) return ["category","Choose or enter a category."];
        const seen=new Set();
        for (const fieldName of ["name","aliases","abbreviations"]) {
            const entries=fieldName==="name"?[draft.name]:draft[fieldName];
            if (entries.length>30) return [fieldName,"Enter up to 30 "+fieldName+"."];
            for (const text of entries) {
                const word=key(text);
                if (!word || text.length>80) return [fieldName,"Use a name or alias of up to 80 characters."];
                const owner=data.records.find(r=>r.id!==draft.id && words(r).some(x=>key(x)===word));
                if (owner) return [fieldName,`“${text}” already belongs to ${owner.name}. Review that entry first.`];
                const legacy=original && original[fieldName].includes(text) && word===key(original.name) &&
                    word===key(draft.name) && entries.filter(t=>t===text).length===1;
                if (seen.has(word) && !legacy) return [fieldName,`Remove the duplicate “${text}”.`];
                seen.add(word);
            }
        }
        if (missing(draft.description)) return ["description","Add a description and verify the references before saving."];
        if (!draft.references.length) return ["references","Add at least one public reference."];
    }

    async function save() {
        if (busy) return;
        body.querySelectorAll("[data-tags] input").forEach(commitTags);
        const failure=validate();
        if (failure) return error(...failure);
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
            return error(result.field || "",result.error);
        }
        if (original) Object.assign(original,result.record);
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
        const edit=find(`tr[data-id="${result.record.id}"] [data-edit]`);
        if (edit) {
            edit.focus({preventScroll:true});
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
    body.oninput=e=>{
        const el=e.target;
        if (!draft || !el.name) return;
        el.removeAttribute("aria-invalid");
        if (el.closest("[data-tags]")) {
            if (el.value.endsWith(",")) commitTags(el);
            return;
        }
        draft[el.name]=el.type==="checkbox"?el.checked:el.value;
        if (el.name==="active") find(".hc-switch span").textContent=el.checked?"Active":"Inactive";
        if (el.name==="name") similar();
    };
    body.addEventListener("focusout",e=>{
        if (draft && e.target.matches("[data-tags] input")) commitTags(e.target);
    });
    body.onkeydown=e=>{
        if (e.isComposing || !draft || busy) return;
        if (e.key==="Enter" && e.target.matches("[data-tags] input")) {
            e.preventDefault();
            commitTags(e.target);
        }
        if (e.key==="Escape" && e.target.closest(".hc-editing") && canLeave()) cancel();
    };
    body.onclick=e=>{
        const button=e.target.closest("button");
        if (!button || busy) return;
        const row=button.closest("tr"), record=existing(row.dataset.id);
        if (button.hasAttribute("data-edit")) return begin(record);
        if (button.hasAttribute("data-cancel")) return cancel();
        if (button.hasAttribute("data-save")) return save();
        if (button.dataset.details) {
            const started=!row.classList.contains("hc-editing");
            if (started && !begin(record)) return;
            return openDetails(button.dataset.details,started);
        }
        const group=button.closest("[data-tags]");
        if (group) {
            const input=group.querySelector("input");
            const i=button.dataset.tagEdit ?? button.dataset.tagRemove;
            const [text]=draft[input.name].splice(Number(i),1);
            showTags(input.name);
            if (button.hasAttribute("data-tag-edit")) input.value=text;
            input.focus();
        }
    };
    window.addEventListener("beforeunload",e=>{
        if (!draft) return;
        e.preventDefault();
        e.returnValue="";
    });
    try {
        audit();
        render();
        if (data.selected && begin(existing(data.selected))) openDetails("description",true);
    } catch (err) {
        find("[data-count]").textContent="Unable to display the library.";
        find("[data-error]").textContent="Reload the page to try again.";
        throw err;
    }
})();
