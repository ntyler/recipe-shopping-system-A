(() => {
    "use strict";
    const data = JSON.parse(document.getElementById("libraryData").textContent);
    const page = document.querySelector(".hc-library");
    const find = selector => page.querySelector(selector);
    const dialog = find(".hc-editor"), filters = find(".hc-filters"), body = find(".hc-records");
    const {key} = ConditionLibrary;
    const esc = escapeHtml, attr = escapeAttribute;
    const field = name => filters.elements.namedItem(name);
    const displayKey = "aiPantry.masterData.display." +
        document.getElementById("masterDataShortcuts").dataset.owner + ".health_conditions";
    const size = field("limit");
    try {
        const stored = localStorage.getItem(displayKey);
        const option = [...size.options].find(option => option.value === stored);
        if (option) option.defaultSelected = option.selected = true;
    } catch {}
    size.addEventListener("change", () => {
        try { localStorage.setItem(displayKey, size.value); } catch {}
    });
    const notify = text => { find("[role=status]").textContent = text; };
    const kinds = () => data.kinds.map(item=>item.name);
    const today = new Date().toISOString().slice(0,10);
    const words = row => [row.name, ...row.aliases, ...row.abbreviations];
    const countRefs = n => n+" reference"+(n===1?"":"s");
    const compare = (a,b) => a.name.localeCompare(b.name, undefined, {sensitivity:"base"});
    const existing = id => data.records.find(row=>row.id===id);
    const reviewEntries=row=>Object.values(data.reviews[row.id] || {});
    const matchesReview=(row,code)=>Object.hasOwn(combinedLabels,code) ? (data.combined?.[row.id] || "none")===code :
        reviewEntries(row).some(entry=>entry.flags.includes(code));
    function reviewLabel(row) {
        if (row===draft && dirty()) return '<button type="button" class="hc-review-label" data-open-combined>Draft · View assessment</button>';
        const state=data.combined?.[row.id];
        if (state && state!=="none") return '<button type="button" class="hc-review-label" data-open-combined data-state="'+
            attr(state)+'" aria-label="Combined assessment for '+attr(row.name)+' · '+attr(combinedLabels[state])+'">'+
            esc(combinedLabels[state])+'</button>';
        const names={broken:"Broken link",partial:"Partially reviewed",attention:"Needs review",overdue:"Review overdue",none:"Not reviewed",
            metadata_ready:"Metadata ready",ai:"Reviewed by AI",admin:"Admin reviewed"};
        const entries=reviewEntries(row);
        const critical=entries.find(e=>e.overall==="conflict");
        if (critical) return '<span class="hc-review-label" data-state="conflict">Conflicting information</span>';
        const status=Object.keys(names).find(code=>entries.some(e=>e.status===code));
        const overall=["source_unavailable","ai_unavailable","insufficient","partial","update","attention","enhanced","verified"]
            .find(value=>entries.some(e=>e.status===status && e.overall===value));
        if (healthReviewLabels[overall] && !["overdue","admin","metadata_ready"].includes(status))
            return `<span class="hc-review-label" data-state="${attr(overall)}">${healthReviewLabels[overall]}</span>`;
        if (status==="none" && entries.every(e=>e.flags.includes("metadata_complete"))) return '<span class="hc-review-label">Metadata complete</span>';
        return status?`<span class="hc-review-label" data-state="${status}">${names[status]}</span>`:"";
    }
    async function refreshReviews(refreshQueue=true) {
        try {
            const {statuses,combined}=await healthReviewRequest("statuses");
            if (!statuses) throw new Error("Review status unavailable.");
            data.reviews=statuses;
            data.combined=combined;
            if (refreshQueue) gaps.refresh();
            if (field("review").value && !find('dialog[open]') && !busy && !dirty() && !popupAnchor &&
                !body.contains(document.activeElement) && !namesPanel.matches(":popover-open")) render();
            else for (const row of body.rows) {
                const entry=row===editing && draft?draft:existing(row.dataset.id);
                if (entry) row.querySelector("[data-table-review]").innerHTML=reviewLabel(entry);
            }
        } catch { notify("Reload the library to see updated review statuses."); }
    }
    const foodBatch=createReviewBatch(page,data,async()=>{
        await food.refresh();
        refreshReviews();
    },id=>openReviewRow(id,undefined,"unreviewed"),(id,saved,all)=>food.openQueue(id,all?"all":saved?"aiSaved":"ai"),
    ()=>food.openQueue("","found"));
    const gaps=createGapQueue(page,data,code=>{
        filters.reset();
        scan="";
        field("review").value=code;
        filter();
    },openReviewRow,saveApprovedDrafts);
    function openReviewRow(id,changes,section="combined") {
        if (busy || dirty()) throw new Error("Save or cancel your current row before opening another draft.");
        filters.reset();
        scan="";
        render(id);
        const row=[...body.rows].find(el=>el.dataset.id===id);
        if (!row || !begin(row)) throw new Error("Reload the library before opening this entry.");
        find(".hc-queue").close();
        find(".hc-batch").close();
        openDetails(section,changes);
    }
    let current = 1, draft, original, busy = false, scan = "", checks;
    const missing = value => !value?.trim();
    const trusted = url => /^https:\/\/(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)*(?:nih\.gov|medlineplus\.gov|cdc\.gov|fda\.gov)\/[\w./%~-]*$/i.test(url) &&
        URL.canParse(url);
    const needsReview = row => !row.reviewed_at || !row.references.length ||
        row.references.some(url=>!row.reference_details?.[url]?.reviewed_at);

    // The audit never writes. Similar names are candidates for human review only.
    function audit() {
        const seen = new Map(), close = new Map(), invalid = new Map(), ids = new Set();
        const typeNames = new Set(kinds());
        const add = (map,row,message) => map.set(row.id,[map.get(row.id),message].filter(Boolean).join(" · "));
        const similar = new Map();
        for (const row of data.records) {
            if (!row.id || ids.has(row.id)) add(invalid,row,"Invalid record ID");
            ids.add(row.id);
            if ([row.name,row.description,row.category].some(missing) || !typeNames.has(row.kind) ||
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
            inactive:["Review Archived Conditions",issues(r=>!r.active,"Hidden from new searches")],
            review:["Review Conditions Needing Verification",issues(needsReview,"Check review dates and references")],
            integrity:["Validate Library Integrity",invalid]
        };
        find(".hc-checks").innerHTML = Object.entries(checks).map(([code,[label,results]]) =>
            `<button type="button" data-scan="${code}">${label}<b>${results.size}</b></button>`).join("");
        const selected = field("category").value;
        field("category").replaceChildren(new Option("All Categories",""), ...data.categories.map(c=>new Option(c.name,key(c.name))));
        field("category").value = data.categories.some(c=>key(c.name)===selected)?selected:"";
        const kind = field("kind").value;
        field("kind").replaceChildren(new Option("All Condition Types",""), ...Array.from(typeNames,name=>new Option(name,name)));
        field("kind").value = typeNames.has(kind)?kind:"";
    }

    function results() {
        const q = key(field("query").value), sort = field("sort").value;
        const category = field("category").value, kind = field("kind").value, status = field("status").value;
        const matches = data.records.filter(r=>
            food.matches(r,field("food").value) &&
            (!scan || checks[scan][1].has(r.id)) &&
            (!category || key(r.category)===category) && (!kind || r.kind===kind) &&
            (!status || (status==="active")===r.active) &&
            (!field("review").value || matchesReview(r,field("review").value)) &&
            (!q || [...words(r),r.category,r.kind,...food.terms(r)].some(text=>key(text).includes(q))));
        return matches.sort((a,b)=>{
            if (sort==="food_count" || sort==="food_few") return (food.links(b).length-food.links(a).length)*(sort==="food_count"?1:-1) || compare(a,b);
            if (sort==="reverse") return compare(b,a);
            if (sort==="category" || sort==="kind") return a[sort].localeCompare(b[sort]) || compare(a,b);
            if (sort.endsWith("_at")) return (Date.parse(b[sort])||0)-(Date.parse(a[sort])||0) || compare(a,b);
            return compare(a,b);
        });
    }
    const labels = [...page.querySelectorAll(".hc-table thead th")].map(th=>th.textContent);
    const tagLabels = {aliases:"alias", abbreviations:"abbreviation"};
    const tagLimits = {aliases:2, abbreviations:1};
    const expandAll = document.createElement("button");
    expandAll.type="button";
    expandAll.dataset.expandAll="";
    body.id="hcRecords";
    expandAll.setAttribute("aria-controls",body.id);
    find("[data-count]").parentElement.append(expandAll);
    const expandedLists = new Set();
    const isExpanded = (row,name) => expandedLists.has(row.id+":"+name);
    const more = find("#hcMore");
    const namesPanel=find("#hcNames"), namesEditor=MasterDataAliasEditor.create(namesPanel);
    let editing, popupAnchor, initialText, dialogChanged = false;
    // Metadata keys can arrive in a different order after a reload.
    function editableValues(row) {
        return JSON.stringify([row.name,row.aliases,row.abbreviations,row.category,row.kind,row.active,
            row.description,row.reviewed_at,row.references.map(url=>{
                const info=row.reference_details?.[url];
                return [url,info?.title,info?.publisher,info?.notes,info?.reviewed_at,info?.source_date || "",info?.dietary || ""];
            }),food.values(row)]);
    }
    const dirty = () => !!draft && (!original || editableValues(original)!==editableValues(draft));
    const plus = (action, label) => `<span class="unit-master-alias-actions"><button type="button" data-${action}
        ${action==="tag-add"?'aria-controls="hcNames" aria-expanded="false" aria-haspopup="dialog"':""}
        aria-label="${attr(label)}" title="${attr(label)}">+</button></span>`;

    function chips(name, values, expanded=false) {
        const label=tagLabels[name], limit=tagLimits[name];
        const shown=expanded?values:values.slice(0,limit);
        const items=shown.map((text,i)=>`<span class="hc-tag">
            <button type="button" data-tag-edit="${i}" aria-label="Edit ${label} ${attr(text)}">${esc(text)}</button>
            <button type="button" data-tag-remove="${i}" aria-label="Remove ${label} ${attr(text)}">×</button>
        </span>`).join("");
        const toggle=values.length>limit ? `<button type="button" class="hc-link" data-expand aria-expanded="${expanded}">${expanded?"Less":"+"+(values.length-limit)+" more"}</button>` : "";
        return (items || `<span class="unit-master-no-aliases">No ${name}</span>`)+toggle;
    }
    function tags(row,name,expanded=false) {
        const label=tagLabels[name];
        return `<div data-tags="${name}" role="group" aria-label="${name} for ${attr(row.name)}">
            <div class="unit-master-aliases">
                <span class="unit-master-alias-chip-list">${chips(name,row[name],expanded)}</span>
                ${plus("tag-add","Add "+label)}
            </div>
        </div>`;
    }

    const dropdown = createMasterDataDropdown({root:page, id:"hcLibraryMenu"});
    const food=createConditionRestrictions({page,data,dropdown,foodBatch,begin,sync,render,openDetails,announceLibraryChange,
        draft:()=>draft,locked:()=>busy || dirty() || dialog.open,queueChanged:()=>gaps.refresh(),isExpanded});

    // Inline edits can temporarily reveal more chips. Use the rendered controls on
    // this page and the saved view state for the remaining filtered pages.
    const listButtons="[data-expand],[data-food-expand]";
    const listKey=button=>button.closest("tr").dataset.id+":"+(button.closest("[data-tags]")?.dataset.tags || "food");
    let otherPages=[];
    function offPageKeys(rows,visible) {
        const shown=new Set(visible.map(row=>row.id));
        return rows.filter(row=>!shown.has(row.id)).flatMap(row=>{
            const names=Object.keys(tagLimits).filter(name=>row[name].length>tagLimits[name]);
            if (food.hasMore(row)) names.push("food");
            return names.map(name=>row.id+":"+name);
        });
    }
    function updateExpansion() {
        const buttons=[...body.querySelectorAll(listButtons)];
        expandAll.hidden=!buttons.length && !otherPages.length;
        const all=!expandAll.hidden && buttons.every(b=>b.getAttribute("aria-expanded")==="true")
            && otherPages.every(key=>expandedLists.has(key));
        expandAll.setAttribute("aria-expanded",String(all));
        expandAll.textContent=all?"Collapse all":"Expand all";
        expandAll.title=expandAll.textContent+" food restrictions, aliases and abbreviations in the filtered results";
    }
    expandAll.onclick=()=>{
        if (busy) return;
        const collapse=expandAll.getAttribute("aria-expanded")==="true";
        const visible=[...body.querySelectorAll(listButtons)].map(listKey);
        for (const key of [...visible,...otherPages]) {
            if (collapse) expandedLists.delete(key);
            else expandedLists.add(key);
        }
        render();
    };
    const filterButtons = new Map();
    function syncFilters() {
        for (const [select, button] of filterButtons) {
            button.value = select.value;
            button.textContent = select === size && select.value === "all" ? "All" : select.selectedOptions[0]?.textContent || "";
            button.title = button.textContent;
            button.setAttribute("aria-label", button.dataset.label + ", " + button.textContent);
        }
    }
    // Keep native values and form reset semantics. Only the menu buttons are interactive.
    for (const select of filters.querySelectorAll("select")) {
        const button = document.createElement("button");
        const label = select.closest("label");
        button.dataset.label = label.firstChild.textContent.trim();
        button.id = "hcFilter-" + select.name;
        button.className = "hc-select";
        label.htmlFor = button.id;
        select.hidden = true;
        select.after(button);
        filterButtons.set(select, button);
        dropdown.bind(button, {
            label:button.dataset.label,
            options:()=>[...select.options].map(option=>({key:option.value, label:option.textContent})),
            select:value=>{
                select.value = value;
                select.dispatchEvent(new Event("change", {bubbles:true}));
            }
        });
    }
    const choiceManager = createConditionChoices({
        page, data, dropdown,
        usesDraft:(name,label)=>[draft,openingDraft].some(row=>row && key(row[name])===key(label)),
        apply:applyChoiceChange,
        select:(control, value)=>{
            // Never discard a different row's pending draft to select a new value.
            if (dialog.open || !dirty() || control.closest("tr")===editing) choose(control,value);
        },
        restore:(control, changed)=>{
            if (!changed || dialog.open) return control.focus({preventScroll:true});
            const id=control.closest("tr").dataset.id;
            render();
            (find(`tr[data-id="${id}"] [name=${control.name}]`) || filterButtons.get(field(control.name))).focus({preventScroll:true});
        }
    });
    function showChoice(control) {
        const label = control.name==="kind" ? "Condition type" : "Category";
        control.textContent = control.value || "Choose " + label.toLowerCase();
        control.title = control.textContent;
        control.setAttribute("aria-label", label + ", " + control.textContent);
    }
    function choose(control, value) {
        control.value=value;
        if (dialog.contains(control)) refreshDetails();
        else update(control);
        showChoice(control);
    }
    function bindChoices(container) {
        for (const control of container.querySelectorAll(".hc-select")) {
            const category = control.name==="category";
            showChoice(control);
            dropdown.bind(control,{
                label:category?"Category":"Condition type",
                onOpen:()=>{ closePopup(); namesEditor.close(); },
                options:()=>{
                    const labels = category ? data.categories.map(c=>c.name) : kinds();
                    // A proposed category can be temporarily present only in an AI draft.
                    if (category && control.value && !labels.includes(control.value)) labels.push(control.value);
                    return labels.map(label=>({key:label,label}));
                },
                select:value=>choose(control,value),
                pinActions:true, actions:choiceManager.actions(control)
            });
        }
    }
    function setRegistry(result) {
        data.revision=result.revision;
        data.categories=result.categories;
        data.category_revision=result.category_revision;
        data.kinds=result.kinds;
        data.kind_revision=result.kind_revision;
    }
    function announceLibraryChange() {
        if (typeof BroadcastChannel!=="undefined") {
            const channel=new BroadcastChannel("pantry-condition-library");
            channel.postMessage("refresh");
            channel.close();
        }
    }
    function applyChoiceChange(result, property) {
        const {previous,name,changed} = result;
        const activeFilter = field(property).value;
        setRegistry(result);
        for (const row of changed) Object.assign(existing(row.id),row);
        // Keep pending edits separate from saved rows, including the dialog's Cancel baseline.
        if (previous) {
            for (const row of [draft,openingDraft,openingSnapshot]) {
                if (!row) continue;
                if (key(row[property])===key(previous)) row[property]=name || "";
                if (row.id) row.updated_at=existing(row.id).updated_at;
            }
        }
        audit();
        if (previous && key(activeFilter)===key(previous)) {
            field(property).value = property==="category" ? key(name || "") : name || "";
        }
        syncFilters();
        if (dialog.open) {
            registryChanged = true;
            detail(property).value=draft[property];
            refreshDetails();
        }
        announceLibraryChange();
        if (changed.length) refreshReviews();
    }

    function choice(row,name) {
        return `<button type="button" name="${name}" class="hc-select" value="${attr(row[name])}"></button>`;
    }
    function display(row) {
        const title=attr(row.name || "new condition");
        const issue=scan && checks[scan][1].get(row.id);
        const cells=[
            `<label class="hc-inline hc-name"><span aria-hidden="true">${esc(row.name || "Condition name")}</span>
                    <input name="name" value="${attr(row.name)}" placeholder="Condition name" autocomplete="off"
                        aria-label="Health condition name" maxlength="80" required></label>`+
                (row.active?"":'<span class="hc-archived">Archived</span>')+
                (issue?`<small class="hc-issue">${esc(issue)}</small>`:""),
            tags(row,"aliases",isExpanded(row,"aliases")), tags(row,"abbreviations",isExpanded(row,"abbreviations")),
            choice(row,"category"), choice(row,"kind"),
            food.chips(row,isExpanded(row,"food")),
            `<div class="unit-master-aliases hc-refs">
                <button type="button" class="hc-link" data-details="references" aria-label="${countRefs(row.references.length)} for ${title}">${countRefs(row.references.length)}</button>
                ${row.references.length<6?plus("new-ref","Add reference"):""}
            </div><div data-table-review>${reviewLabel(row)}</div>`,
            `<div class="hc-actions">
                <span data-row-tools></span>
                <button type="button" data-more title="More actions" aria-expanded="false" aria-controls="hcMore" aria-label="More actions for ${title}">•••</button>
            </div>`
        ];
        return `<tr tabindex="-1" data-id="${attr(row.id)}" ${row.id?"":"data-pinned"}>
            ${cells.map((cell,i)=>`<td data-label="${labels[i]}">${cell}</td>`).join("")}</tr>`;
    }
    let renderVersion = 0;
    function render(reveal) {
        const version = ++renderVersion;
        dropdown.close(false);
        syncFilters();
        food.dashboard(field("food").value);
        closePopup();
        namesEditor.close();
        if (!dirty()) draft=original=null;
        const rows = results();
        const limit = Number(field("limit").value) || rows.length || 1;
        const pages = Math.max(1,Math.ceil(rows.length/limit));
        const index = rows.findIndex(r=>r.id===reveal);
        current = index>=0 ? Math.floor(index/limit)+1 : Math.min(pages,Math.max(1,current));
        const start = (current-1)*limit, visible = rows.slice(start,start+limit);
        const pinned = draft && !visible.some(r=>r.id===draft.id);
        if (pinned) visible.unshift(draft);
        // Keep the entire model searchable. Only build the remaining controls
        // after the first paint. Never replace a draft or a newer filter result.
        const incremental = !draft && !reveal && size.value === "all" && visible.length > 40;
        const first = incremental ? visible.slice(0, 28) : visible;
        otherPages=offPageKeys(rows,first);
        body.innerHTML = first.map(row=>display(row.id===draft?.id?draft:row)).join("");
        updateExpansion();
        bindChoices(body);
        food.bind(body);
        editing=draft && [...body.rows].find(row=>row.dataset.id===draft.id);
        if (pinned) editing.setAttribute("data-pinned","");
        if (editing) sync(false);
        find(".hc-empty").hidden = !!(rows.length || draft);
        find(".hc-empty").textContent = scan && !checks[scan][1].size ? "No records need attention for this check." :
            "No conditions match your filters. Clear filters to see all records.";
        find("[data-count]").textContent = rows.length===1 ? "Showing 1 health condition" :
            `Showing ${rows.length?start+1:0}–${Math.min(rows.length,start+limit)} of ${rows.length} health conditions`;
        const count = find("[data-count]");
        count.dataset.state = incremental ? "loading" : "done";
        if (incremental) {
            const summary = count.textContent;
            let offset = first.length;
            function more() {
                if (!page.isConnected || version !== renderVersion) return;
                const chunk = visible.slice(offset, offset + 28);
                const template = document.createElement("template");
                template.innerHTML = chunk.map(display).join("");
                body.append(template.content);
                for (const row of Array.from(body.rows).slice(offset)) {
                    bindChoices(row);
                    food.bind(row);
                }
                offset += chunk.length;
                otherPages = offPageKeys(rows, visible.slice(0, offset));
                updateExpansion();
                if (offset < visible.length) schedule();
                else {
                    count.textContent = summary;
                    count.dataset.state = "done";
                    page.dispatchEvent(new Event("library-loaded", {bubbles:true}));
                }
            }
            function schedule() {
                count.textContent = "Loading " + offset + " of " + rows.length + " health conditions";
                requestAnimationFrame(() => setTimeout(more, 0));
            }
            schedule();
        }
        find(".master-data-pagination").hidden=pages===1;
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
            else {
                editing.outerHTML=display(original);
                bindChoices(find(`tr[data-id="${original.id}"]`));
                food.bind(find(`tr[data-id="${original.id}"]`));
            }
            updateExpansion();
        }
        namesEditor.close();
        editing=row;
        original=row && existing(row.dataset.id);
        draft=original ? structuredClone(original) : {
            id:"",draftKey:Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,"0")).join(""),
            name:"",category:"",kind:kinds()[0],aliases:[],abbreviations:[],
            active:true,description:"",references:[],reviewed_at:null
        };
        find("[data-new]").disabled=!original;
        find("[data-error]").textContent="";
        notify("");
        if (!row) {
            render();
            editing.scrollIntoView({block:"nearest"});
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
        const target=editing.querySelector(`[name="${fieldName}"],[data-tags="${fieldName}"] [data-tag-add]`) || editing.querySelector("[data-details]");
        const error=document.createElement("small");
        error.id="hcInlineError";
        error.className="hc-issue";
        error.setAttribute("role","alert");
        error.textContent=message;
        target.closest("td").append(error);
        target.setAttribute("aria-invalid","true");
        target.setAttribute("aria-describedby",error.id);
    }
    function sync(listsChanged=true) {
        if (dialog.open) return refreshDetails();
        if (listsChanged) updateExpansion();
        const changed=dirty();
        const failure=changed && validate();
        find("[data-error]").textContent="";
        editing.classList.toggle("hc-editing",changed);
        const status=editing.querySelector("[data-table-review]");
        if (status.dataset.draft!==String(changed)) {
            status.dataset.draft=String(changed);
            status.innerHTML=reviewLabel(draft);
        }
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
        const collection=group.dataset.tags, label=tagLabels[collection];
        const name=draft.name.trim(), title=name || "New Health Condition";
        const record=draft;
        const values=()=>record[collection];
        let changed=false;
        function change(at,count,...texts) {
            values().splice(at,count,...texts);
            changed=true;
        }
        namesEditor.open({
            anchor:group.querySelector("[data-tag-add]"), index, collection, label, values,
            title:`${collection==="aliases"?"Aliases":"Abbreviations"} for ${title}`,
            placeholder:collection==="aliases"?"Enter another alias":"Enter abbreviation",
            help:dialog.open?"Apply Changes to update the row, then save it in the library.":
                `Use the row’s Save or Cancel for all ${label} changes.`,
            preview:items=>name && items.length ?
                `${items.slice(0,2).map(v=>"“"+v+"”").join(" and ")} will resolve to “${name}”.`:"",
            validate(text,at) {
                if (at==null && values().length>=30) return "Enter up to 30 "+collection+".";
                if (!validText(text,80)) return "Enter plain text up to 80 characters.";
                const other=otherOwner(text);
                if (other) return `“${text}” already belongs to ${other.name}.`;
                const duplicate=key(draft.name)===key(text) || Object.keys(tagLabels).some(fieldName=>
                    draft[fieldName].some((v,i)=>(fieldName!==collection || i!==at) && key(v)===key(text)));
                return duplicate ? "This name, alias or abbreviation is already in use." : "";
            },
            commit:(text,at)=>change(at ?? values().length,at==null?0:1,text),
            remove:at=>change(at,1),
            // Accept directly into the draft, but keep the anchor stationary during a batch.
            onClose() {
                if (!changed || draft!==record || !group.isConnected) return;
                refreshChips(group,!!group.querySelector('[data-expand][aria-expanded=true]'));
                sync();
            }
        });
    }

    function positionPopup() {
        if (popupAnchor) MasterDataAliasEditor.positionPopover(more,popupAnchor);
    }
    function closePopup() {
        popupAnchor?.setAttribute("aria-expanded","false");
        popupAnchor=null;
        if (more.matches(":popover-open")) more.hidePopover();
    }
    function showPopup(menu,anchor) {
        closePopup();
        popupAnchor=anchor;
        anchor.setAttribute("aria-expanded","true");
        menu.showPopover();
        positionPopup();
    }
    more.addEventListener("beforetoggle",e=>{
        if (e.newState==="closed") {
            popupAnchor?.setAttribute("aria-expanded","false");
            popupAnchor=null;
        }
    });
    window.masterEditor.listen(window, "resize",positionPopup);
    window.masterEditor.listen(document, "scroll",positionPopup,true);
    const availability=find("#hcAvailability");
    const availabilityItem=more.querySelector("[data-availability]");
    const confirmAvailability=availability.querySelector("[data-confirm-availability]");
    function askAvailability() {
        if (!original || busy || dirty()) return;
        find("#hcAvailabilityTitle").textContent=(draft.active?"Archive ":"Restore ")+draft.name+"?";
        find("#hcAvailabilityHelp").textContent=draft.active?
            "This condition will no longer appear in new health condition searches. Existing user associations and food restriction links will be preserved.":
            "This condition will appear in new health condition searches again.";
        confirmAvailability.textContent=availabilityItem.textContent;
        availability.showModal();
    }
    availability.querySelector("[data-cancel-availability]").onclick=()=>availability.close();
    confirmAvailability.onclick=()=>{
        availability.close();
        if (busy || dirty() || !original) return;
        draft.active=!original.active;
        save(true);
    };
    more.onclick=e=>{
        const section=e.target.dataset.details;
        if (!section && e.target!==availabilityItem) return;
        const anchor=popupAnchor;
        closePopup();
        anchor.focus({preventScroll:true});
        if (section) openDetails(section);
        else askAvailability();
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
    const reviews=createConditionReviews(dialog,{refs,data,current:()=>draft,refresh:refreshDetails,dirty,
        redrawTags:name=>inside(`[data-field="${name}"]`).innerHTML=tags(draft,name)});
    let openingDraft, openingSnapshot, activeTab, backdropDown, registryChanged;
    bindChoices(dialog);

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
    window.masterEditor.listen(window.visualViewport, "resize",fitViewport);
    window.masterEditor.listen(window.visualViewport, "scroll",fitViewport);

    function refreshDetails() {
        showChoice(detail("category"));
        showChoice(detail("kind"));
        for (const name of ["name","category","kind","description"]) draft[name]=detail(name).value.trim();
        draft.reviewed_at=detail("reviewed_at").value || null;
        const {references,metadata,error}=refs.collect();
        draft.references=references;
        // Omitting this field tells the API to keep previous metadata, even after a clear.
        draft.reference_details=metadata;
        const status=draft.active?"Active":"Archived";
        inside("#libraryEdit").textContent=draft.id ? draft.name || "Edit Health Condition" : "New Health Condition";
        inside("[data-status]").textContent=status;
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
            const target=inside(`[data-tags="${failure[0]}"]`) || detail(failure[0]);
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
        openingSnapshot ??= structuredClone(draft);
        dialogChanged=editableValues(openingSnapshot)!==values;
        inside("[data-unsaved]").hidden=!dialogChanged;
        reviews.refresh();
    }
    function openDetails(section,changes) {
        namesEditor.close();
        closePopup();
        openingDraft=draft;
        draft=structuredClone(openingDraft);
        openingSnapshot=changes?structuredClone(openingDraft):null;
        if (changes) Object.assign(draft,structuredClone(changes));
        registryChanged=false;
        for (const name of ["name","category","kind","description","reviewed_at"]) detail(name).value=draft[name] || "";
        detail("reviewed_at").max=today;
        for (const name of ["aliases","abbreviations"]) inside(`[data-field="${name}"]`).innerHTML=tags(draft,name);
        const url=refs.load(draft,section);
        const info=inside("[data-record-info]");
        info.open=section==="info";
        selectTab(info.open?"info":["description","food"].includes(section)?"condition":"sources");
        refreshDetails();
        food.details();
        // A native modal makes external popovers inert, so host the shared picker here.
        dialog.append(namesPanel);
        dialog.showModal();
        reviews.load();
        fitViewport();
        inside(".hc-details").scrollTop=0;
        const focus=section==="food"?inside("[data-food-panel]"):section==="combined"?inside("[data-combined]"):info.open?info.querySelector("summary"):activeTab==="sources"?url:detail("name");
        focus.focus({preventScroll:true});
        (info.open?info:focus).scrollIntoView({block:"nearest"});
    }
    function closeDetails(apply=false) {
        namesEditor.close();
        if (!apply) draft=openingDraft;
        openingDraft=openingSnapshot=null;
        dialogChanged=false;
        closePopup();
        page.append(namesPanel);
        dropdown.close(false);
        dialog.close();
        if (!apply && registryChanged) render();
        refreshReviews();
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
        namesEditor.close();
        refreshDetails();
        if (!inside("[type=submit]").disabled) closeDetails(true);
    };
    dialog.oninput=e=>{ if (!e.isComposing) refreshDetails(); };
    dialog.onclick=e=>{
        if (backdropDown && outside(e)) return dismiss();
        if (e.target.closest("[data-review-gaps]")) {
            if (busy || dialogChanged || dirty()) {
                inside("[data-combined] [role=status]").textContent="Save or cancel your changes before reviewing all conditions.";
                return;
            }
            closeDetails();
            find("[data-resolve]").click();
            return;
        }
        const button=e.target.closest("[data-tags] button");
        if (button) {
            const group=button.closest("[data-tags]");
            namesEditor.close();
            editTag(button,group);
        }
    };

    function validText(text,limit) {
        return key(text) && text.length<=limit && !/@|https?:|www\./i.test(text);
    }

    function otherOwner(text) {
        const term=key(text);
        return data.records.find(r=>r.id!==draft.id && words(r).some(x=>key(x)===term));
    }
    function validateCondition() {
        if (!validText(draft.name,80)) return ["name","Enter a valid health condition name."];
        if (!validText(draft.category,60)) return ["category","Choose a valid category."];
        if (!kinds().includes(draft.kind)) return ["kind","Choose a valid condition type."];
        const seen=new Set();
        for (const fieldName of ["name","aliases","abbreviations"]) {
            const entries=fieldName==="name"?[draft.name]:draft[fieldName];
            if (entries.length>30) return [fieldName,"Enter up to 30 "+fieldName+"."];
            for (const text of entries) {
                const word=key(text);
                if (!validText(text,80)) return [fieldName,"Use a name or alias of up to 80 characters."];
                const owner=otherOwner(text);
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

    async function saveApprovedDrafts(draftRevision) {
        if (busy || dirty()) throw new Error("Save or cancel your current row before saving all drafts.");
        busy=true;
        let result;
        try {
            result=await healthReviewRequest("save_drafts",{
                revision:data.revision, category_revision:data.category_revision, kind_revision:data.kind_revision,
                draft_revision:draftRevision, confirmed:true
            });
        } finally {
            busy=false;
        }
        for (const record of result.records) data.records[data.records.indexOf(existing(record.id))]=record;
        setRegistry(result);
        await food.refresh(false);
        announceLibraryChange();
        audit();
        await refreshReviews(false);
        render();
        const text=`Saved ${result.records.length} approved draft${result.records.length===1?"":"s"} to the library.`;
        notify(text);
        return text;
    }

    async function save(availabilityOnly=false) {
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
                body:JSON.stringify({record:draft,revision:data.revision,category_revision:data.category_revision,
                    kind_revision:data.kind_revision,draft_key:draft.draftKey,food_edit:food.edit(draft,original)})
            });
            result=await response.json();
            if (!response.ok || !result.record) result={error:result.error || "Unable to save. Check your access.",field:result.field};
            else if (draft.foodLinks || food.links(draft).length || data.food.queue.length) await food.refresh(false);
        } catch {
            result={error:"Could not save. Check your connection and access, then try again."};
        } finally {
            busy=false;
            enabled.forEach(el=>el.disabled=false);
        }
        if (result.error) {
            if (availabilityOnly) {
                draft.active=original.active;
                find("[data-error]").textContent=result.error;
                notify("Availability unchanged.");
                editing.querySelector("[data-more]").focus();
                return;
            }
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
        setRegistry(result);
        draft=original=null;
        refreshReviews();
        announceLibraryChange();
        audit();
        const visible=render(result.record.id);
        const action=availabilityOnly?(result.record.active?"Restored ":"Archived "):"Saved ";
        notify(action+result.record.name+(visible?".":" · Hidden by current filters."));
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
        if (code) field("status").value=code==="inactive"?"inactive":"";
        scan=code;
        filter();
    }
    filters.onsubmit=e=>{e.preventDefault();filter();};
    find("[data-class-summary]").onclick=e=>{
        const control=e.target.closest("[data-class-filter]");
        if (!control || busy) return;
        const next=control.dataset.classFilter;
        const clear=field("food").value===next;
        filters.reset();
        scan="";
        field("food").value=clear?"":next;
        filter();
    };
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
    const research=find("[data-research-inbox]");
    async function loadResearch(id) {
        const list=research.querySelector("div");
        list.textContent="Loading research…";
        try {
            const response=await fetch("/api/master-data/health-conditions/research",id?{method:"POST",
                headers:{"Content-Type":"application/json"},body:JSON.stringify({action:"dismiss",id})}:{cache:"no-store"});
            if (!response.ok) throw new Error();
            const {items}=await response.json();
            list.innerHTML=items.map(({name,ref},i)=>`<section>
                <strong>${escapeHtml(name)} · AI suggestion · Unverified</strong>
                <p><a href="${escapeAttribute(ref.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(ref.title || ref.url)}</a></p>
                <blockquote>${escapeHtml(ref.passage)} · ${escapeHtml(ref.text)}</blockquote>
                <button type="button" data-start-research="${i}">Review as new condition</button>
                <button type="button" data-close-research="${i}">Close proposal</button></section>`).join("") || "No open research proposals.";
            list.onclick=e=>{
                const b=e.target.closest("button");
                if (!b) return;
                if (b.hasAttribute("data-close-research")) return loadResearch(items[b.dataset.closeResearch].id);
                const item=items[b.dataset.startResearch];
                if (!item || !begin(null)) return;
                find(".hc-queue").close();
                draft.name=item.name;
                draft.references=[item.ref.url];
                render();
                openDetails();
            };
        } catch {list.textContent="Unable to load research proposals. Close and reopen to retry.";}
    }
    research.ontoggle=()=>{if (research.open) loadResearch();};
    function update(input) {
        const row=input.closest("tr");
        if (!begin(row)) {
            const saved=existing(row.dataset.id);
            input.value=saved[input.name];
            return;
        }
        const value=input.value;
        draft[input.name]=value;
        if (input.closest(".hc-inline")) input.previousElementSibling.textContent=value || input.placeholder;
        sync(false);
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
        update(el);
    };
    body.addEventListener("focusout",e=>{
        const el=e.target;
        if (el.matches(".hc-inline input")) {
            el.value=el.value.trim();
            if (el.value!==initialText || (el.closest("tr")===editing && el.value!==draft[el.name])) update(el);
        }
    });
    body.onkeydown=dialog.onkeydown=e=>{
        const el=e.target;
        if (e.isComposing || busy) return;
        if (!["Enter","Escape"].includes(e.key)) return;
        if (el.matches(".hc-inline input")) {
            e.preventDefault();
            if (e.key==="Escape") el.value=initialText;
            el.blur();
        }
    };
    body.onclick=e=>{
        if (busy) return;
        const button=e.target.closest("button"), row=e.target.closest("tr");
        if (!button || button.matches(".hc-select,[data-food-add]")) return;
        const group=button.closest("[data-tags]");
        if (button.matches(listButtons)) {
            const key=listKey(button);
            if (button.getAttribute("aria-expanded")==="true") expandedLists.delete(key);
            else expandedLists.add(key);
            if (group) editTag(button,group);
            else food.click(button,row===editing?draft:existing(row.dataset.id));
            updateExpansion();
            return;
        }
        namesEditor.close();
        if (button.hasAttribute("data-cancel")) return cancel();
        if (button.hasAttribute("data-save")) return save();
        if (button.hasAttribute("data-food-pending")) return food.click(button);
        if (!begin(row)) return;
        if (button.closest("[data-food-chips]")) return food.click(button);
        if (button.hasAttribute("data-more")) {
            availabilityItem.hidden=!original;
            availabilityItem.disabled=dirty();
            availabilityItem.textContent=draft.active?"Archive Health Condition":"Restore Health Condition";
            more.querySelector("[data-availability-help]").hidden=!original || !dirty();
            showPopup(more,button);
            more.querySelector("button").focus({preventScroll:true});
        } else if (button.hasAttribute("data-open-combined")) openDetails("combined");
        else if (button.dataset.details) openDetails(button.dataset.details);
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
    window.masterEditor.listen(window, "beforeunload",e=>{
        if (!dirty() && !dialogChanged) return;
        e.preventDefault();
        e.returnValue="";
    });
    try {
        audit();
        if (data.selected && !existing(data.selected)?.active) field("status").value="inactive";
        render(data.selected);
        gaps.refresh();
        if (data.selected) {
            const selected=find(`tr[data-id="${data.selected}"]`);
            begin(selected);
            selected.scrollIntoView({block:"center"});
            openDetails(data.ingredient_entry?"food":"description");
        }
    } catch (err) {
        find("[data-count]").textContent="Unable to display the library.";
        find("[data-error]").textContent="Reload the page to try again.";
        throw err;
    }
})();
