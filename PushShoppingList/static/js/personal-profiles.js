// Personal profiles select whose rules apply. Dietary profiles still group rules.
(()=>{
    const api="/api/personal-profiles";
    const viewer=document.querySelector(".pp-trigger").dataset.profileViewer;
    const esc=value=>String(value??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
    const dialog=document.createElement("dialog");
    dialog.className="pp-dialog";
    dialog.setAttribute("aria-labelledby","ppTitle");
    document.body.append(dialog);
    const find=q=>dialog.querySelector(q);
    const button=(action,text,id="",primary=false)=>`<button type="button" data-person="${action}" data-id="${esc(id)}" class="${primary?"pp-primary":""}">${esc(text)}</button>`;
    let data, header, pending=false, back, revision, editing;
    const person=id=>data.people.find(p=>p.id===id);
    const name=id=>person(id)?.name || "Unavailable member";
    const names=ids=>ids.map(name).join(", ");
    const active=()=>data.people.filter(p=>!p.archived);
    const summary=ids=>ids.includes("*")?"Entire Household":names(ids);
    const recipients=r=>r.everyone&&!r.excluded.length?"Entire Household":names(r.recipients);
    const checked=key=>[...dialog.querySelectorAll(`[name="${key}"]:checked`)].map(e=>e.value);
    const selected=()=>find("[name=all]")?.checked?["*"]:checked("people");
    const hasDraft=()=>document.querySelector("#rulesCard .fd-draft:not([hidden]), #rulesCard .fr-edit, #rulesCard dialog[open]");
    function heading(d) {
        header=d;
        const label=d.selected.includes("*")?"Entire Household":d.selected.map(id=>d.people.find(p=>p.id===id)?.name||"Unavailable").join(", ");
        const trigger=document.querySelector(".pp-trigger");
        if (!trigger) return;
        trigger.querySelector("b").textContent=label;
        trigger.title="Shopping for "+label;
        trigger.setAttribute("aria-label",trigger.title);
        const avatar=document.querySelector("[data-profile-menu-trigger]");
        const alternate=d.selected.length!==1 || d.selected[0]!=="me";
        avatar?.toggleAttribute("data-shopping-for-others",alternate);
        if (alternate) avatar?.setAttribute("aria-description",trigger.title);
        else avatar?.removeAttribute("aria-description");
        const pin=d.lists.current;
        const list=document.querySelector("[data-list-people]");
        if (list) list.textContent=pin?"List pinned to "+(pin.includes("*")?"Entire Household":pin.map(id=>d.people.find(p=>p.id===id)?.name||"Unavailable").join(", ")):"Shopping for "+label;
    }
    async function request(body,query="") {
        const url=new URL(api+query,location.origin);
        url.searchParams.set("viewer_user_id",viewer);
        const response=await fetch(url,{cache:"no-store",...body&&{
            method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({revision:data.revision,...body})
        }});
        const json=await response.json().catch(()=>{
            throw Error("Couldn’t verify the profile request. Check your connection and reopen profiles before retrying.");
        });
        if (!response.ok || !json.ok) throw Object.assign(Error(json.error || "Couldn’t load personal profiles."),{status:response.status});
        if (json.saved && response.headers.get("X-Edit-History")==="unavailable") json.historyUnavailable=true;
        return json;
    }
    function page(title,body,action,submit) {
        dialog.innerHTML=`<form><header><h2 id="ppTitle">${esc(title)}</h2>${button("close","Close")}</header>
            <div class="pp-body">${body}</div><div role="alert"></div>
            <footer>${button(back?"back":"close",back && !editing?"Back":"Cancel")}
            ${submit?`<button class="pp-primary" type="submit">${esc(action)}</button>`:""}</footer></form>`;
        dialog.querySelector("form").onsubmit=e=>{
            e.preventDefault();
            if (submit) run(submit);
        };
        if (!dialog.open) dialog.showModal();
        else find("header button").focus({preventScroll:true});
    }
    async function run(fn) {
        if (pending) return;
        pending=true;
        const form=find("form");
        if (form) form.inert=true;
        try {
            if (find("[role=alert]")) find("[role=alert]").textContent="";
            await fn();
        } catch (error) {
            if (!dialog.open) page("Personal profiles","");
            find("[role=alert]").textContent=error.message;
        } finally {
            if (form) form.inert=false;
            pending=false;
        }
    }
    function announceChange() {
        if (window.BroadcastChannel) {
            const channel = new BroadcastChannel("pantry-food-rules");
            channel.postMessage("changed");
            channel.close();
        } else if (typeof notifyFoodRuleChange==="function") notifyFoodRuleChange();
        else window.dispatchEvent(new Event("pantry-food-rules"));
    }
    async function save(payload) {
        if (hasDraft()) throw Error("Finish or discard your rule edits before switching profiles.");
        await request(payload);
        announceChange();
        if (editing && payload.action==="edit") return refreshPicker();
        dialog.close();
        // A full reload would discard unsaved recipe and Quick Edit changes.
        if (document.getElementById("recipePreviewPage") || document.body.dataset.recipeEditPage === "true") {
            heading(await request(null,"?header=1"));
            return;
        }
        location.reload();
    }
    async function preview(payload) {
        const {preview}=await request(payload);
        const previous=find("form"), oldBack=back;
        back=()=>{dialog.replaceChildren(previous);back=oldBack;find("input,button[type=submit]")?.focus();};
        page("Review changes",`<p>${esc(preview.message)}</p>
            ${preview.affected?`<p><strong>Applies to</strong> · ${esc(preview.affected)}</p>`:""}
            ${preview.previous?`<p>Previously · ${esc(preview.previous)}</p>`:""}
            ${preview.labels?`<ul>${preview.labels.map(x=>`<li>${esc(x)}</li>`).join("")}</ul>`:""}`,
            "Confirm changes",()=>save({...payload,confirm:preview}));
        if (editing) find("[data-person=back]").textContent="Back";
    }
    function profileActions(p) {
        const shortcut=(action,icon,label)=>`<button type="button" class="pp-shortcut" data-person="${action}" data-id="${esc(p.id)}"
            aria-label="${esc(label)}" title="${esc(label)}">${document.getElementById(icon).innerHTML}</button>`;
        return shortcut("quick-edit","ppEditIcon",p.name==="My Profile"?"Edit My Profile":"Edit "+p.name+"’s profile")+
            shortcut("quick-rules","ppRulesIcon","Manage food rules and health for "+p.name)+
            button("use","Only",p.id);
    }
    function picker(ids,owner="",entire=true,quick=false) {
        const all=ids.includes("*");
        return `<fieldset><legend>Applies to</legend>
            ${entire?`<label class="pp-person"><input type="checkbox" name="all" ${all?"checked":""}>Entire Household<small>Includes future members</small></label>`:""}
            ${active().map(p=>`<div class="pp-choice"><label class="pp-person"><input type="checkbox" name="people" value="${esc(p.id)}"
                ${ids.includes(p.id)||owner===p.id?"checked":""} ${all||p.id===owner?"disabled":""} data-fixed="${p.id===owner}">
                <span class="pp-icon" aria-hidden="true">${esc(p.avatar || Array.from(p.name)[0])}</span><span class="pp-name">${esc(p.name)}</span>
                <small>${esc([p.id===owner?"Owner":p.relationship,p.id==="me"?"You":""].filter(Boolean).join(" · "))}</small></label>
                ${quick?profileActions(p):""}</div>`).join("")}</fieldset>`;
    }
    dialog.addEventListener("change",e=>{
        if (e.target.name==="all") for (const el of dialog.querySelectorAll('[name="people"]'))
            el.disabled=e.target.checked||el.dataset.fixed==="true";
    });
    function choose(ids=data.selected) {
        directory?.abort();
        back=null;
        page("Shopping for",`<p>Choose one or more people. Use the pencil to edit a profile or the heart to manage food rules and health.</p>
            ${picker(ids,"",true,true)}
            <div class="pp-actions">${button("manage","Manage profiles")}${button("create","Add person")}${button("lists","Shopping lists")}${button("barcode","Check label")}</div>
            ${data.lists.current?`<p class="pp-warning">Current list pinned to ${esc(summary(data.lists.current))}. Change this in Shopping lists.</p>`:""}`,
            "Use selection",()=>save({action:"select",people:selected()}));
        find("form").classList.add("pp-picker");
        find("legend").classList.add("sr-only");
        const icons=document.getElementById("shopIcons").content;
        const icon=key=>icons.querySelector(`[data-icon="${key}"] svg`).cloneNode(true);
        find("#ppTitle").prepend(icon("users"));
        const close=find("header button");
        close.setAttribute("aria-label","Close");
        close.replaceChildren(icon("x"));
        for (const [action,key] of Object.entries({manage:"settings",create:"user-plus",lists:"shopping-cart",barcode:"barcode"}))
            find(`[data-person="${action}"]`).prepend(icon(key));
        for (const el of dialog.querySelectorAll('[data-person=use]')) {
            el.setAttribute("aria-label","Shop only for "+name(el.dataset.id));
            el.title=el.getAttribute("aria-label");
        }
    }
    function startEditing(id,origin) {
        if (!active().some(p=>p.id===id)) return;
        editing={id,origin,ids:checked("people"),all:find("[name=all]").checked,top:find(".pp-body").scrollTop};
        if (origin==="quick-rules") return openRules(id);
        details(id,false);
        find("[name=name]").focus({preventScroll:true});
    }
    function returnToPicker() {
        const {id,origin,ids,all,top}=editing;
        editing=null;
        dialog.classList.remove("pp-rules");
        choose(ids);
        const household=find("[name=all]");
        household.checked=all;
        household.dispatchEvent(new Event("change",{bubbles:true}));
        find(".pp-body").scrollTop=top;
        const shortcut=[...dialog.querySelectorAll(".pp-shortcut")].find(el=>el.dataset.id===id && el.dataset.person===origin);
        (shortcut || household).focus({preventScroll:true});
    }
    async function refreshPicker() {
        const rulesChanged=dialog.classList.contains("pp-rules");
        try {
            data=await request();
            heading(data);
            if (rulesChanged && document.getElementById("rulesCard")) {
                await refreshStoreMarkup({cacheBust:true});
            } else if (document.querySelector("#rulesCard .pp-ready")) {
                await refreshLazySection("rules",{cacheBust:true});
            }
        } catch {
            returnToPicker();
            find("[role=alert]").textContent="Changes saved. Reload to see the latest profile.";
            return;
        }
        returnToPicker();
    }
    function openRules(id) {
        if (editing?.id!==id) return;
        if ([...dialog.querySelectorAll("input[type=text]")].some(el=>el.value!==el.defaultValue))
            throw Error("Save your profile changes before editing food rules.");
        const url=new URL("/sections/rules",location.origin);
        url.searchParams.set("edit_person",id);
        url.searchParams.set("viewer_user_id",viewer);
        const frame=document.createElement("iframe");
        frame.title="Food rules and health for "+name(id);
        frame.addEventListener("profile-rules-saved",()=>{
            if (frame.isConnected && editing?.id===id) run(refreshPicker);
        });
        frame.onload=()=>{
            if (!frame.isConnected) return;
            find("[role=status]")?.remove();
            const doc=frame.contentDocument;
            if (!doc?.querySelector('[data-workspace="ready"]')) {
                frame.remove();
                dialog.classList.remove("pp-rules");
                if (editing.origin==="quick-rules") returnToPicker();
                else details(id,false);
                find("[role=alert]").textContent="Couldn’t load this person’s rules. Try again.";
                return;
            }
            // Keyboard events in the frame don't bubble to the Shopping for dialog.
            doc.addEventListener("keydown",event=>{
                if (event.key!=="Escape" || event.defaultPrevented || event.isComposing || pending) return;
                if (doc.querySelector("dialog[open], :popover-open") || (event.target.type==="search" && event.target.value)) return;
                event.preventDefault();
                cancelEditing();
            });
        };
        frame.src=url.href;
        dialog.classList.add("pp-rules");
        back=returnToPicker;
        page(name(id)+" · Food Rules & Health",'<span role="status">Loading food rules…</span>');
        const title=find("#ppTitle"), heading=document.createElement("div");
        title.replaceWith(heading);
        heading.append(title);
        heading.insertAdjacentHTML("beforeend","<p>Manage personal food restrictions, dietary preferences, and health conditions.</p>");
        find(".pp-body").append(frame);
    }
    function cancelEditing() {
        const frame=find("iframe");
        if (frame?.contentDocument?.querySelector(".fd-draft:not([hidden]), .fr-edit, dialog[open]") &&
            !window.confirm("Discard unsaved changes to food rules and health?")) return;
        returnToPicker();
    }
    let directory;
    dialog.addEventListener("close",()=>directory?.abort());
    function subpage(...args) {
        const form=find("form"), previous=back, top=find(".pp-body").scrollTop;
        const focus=document.activeElement;
        back=()=>{
            dialog.replaceChildren(form);
            back=previous;
            find(".pp-body").scrollTop=top;
            (form.contains(focus)?focus:find("header button")).focus({preventScroll:true});
        };
        page(...args);
    }
    async function refreshDirectory(state,notice,operation) {
        try {
            if (operation) announceChange();
            if (["archive","restore"].includes(operation)) {
                await window.familyMembersSettings?.historyChanged();
            }
            data=await request();
            heading(data);
            if (document.querySelector("#rulesCard .pp-ready")) {
                await refreshLazySection("rules",{cacheBust:true});
            }
        } catch (error) {
            if (!operation) throw error;
            directory.abort();
            back=null;
            page("Personal profiles",`<p>${esc(notice)} Reopen Personal profiles to refresh the view.</p>`);
            return;
        }
        manage({...state,notice});
    }
    function manage(state={}) {
        directory?.abort();
        directory=new AbortController();
        back=choose;
        const owner=person("me");
        const owned=new Map();
        for (const rule of data.records) owned.set(rule.owner,(owned.get(rule.owner)||0)+1);
        const ruleCount=id=>owned.get(id)===1?"1 owned rule":(owned.get(id)||0)+" owned rules";
        page("Personal profiles",`<div class="pp-actions pp-individual">${button("create","＋ Add person")}<a data-family-settings-link href="/settings/family-members">Family members & portions</a></div>
            ${owner.planner_id?`<p>My Profile in Meal Planner · ${esc(owner.planner_name)} ${button("link","Unlink")}</p>`:""}
            <div class="pp-filters"><input type="search" placeholder="Search profiles" aria-label="Search profiles">
            <select aria-label="Profile status"><option value="all">All profiles</option><option value="active">Active</option><option value="archived">Archived</option></select></div>
            <div class="pp-result" role="status">${esc(state.notice)}</div>
            <div class="pp-directory">${data.people.map(p=>`<div class="pp-record" data-profile-id="${esc(p.id)}">
                <button type="button" role="checkbox" data-pp-pick aria-label="Select ${esc(p.name)}" aria-checked="false" hidden></button>
                <strong>${esc(p.avatar||"")} ${esc(p.name)}</strong>
                <small>${[p.archived?"Archived":"",esc(p.relationship),ruleCount(p.id)].filter(Boolean).join(" · ")}</small>
                <div class="pp-actions pp-individual">${!p.archived?button("use","Switch to",p.id)+button("edit","Edit",p.id)+button("duplicate","Duplicate",p.id):""}
                ${!owner.planner_id&&!p.archived&&p.id!=="me"&&!data.records.some(r=>r.owner===p.id)&&!p.relationship&&!p.avatar?button("link","This is me",p.id):""}
                ${p.id==="me"?"":button(p.archived?"restore":"archive",p.archived?"Restore":"Archive",p.id)}</div></div>`).join("")}</div>
                <p data-pp-empty hidden>No matching profiles.</p>`);
        bindProfileSelection({dialog,data,state,signal:directory.signal,esc,request,subpage,run,hasDraft,
            available:()=>!pending && dialog.open,rulePicker,refresh:refreshDirectory});
    }
    function rulePicker(owner,ids) {
        return `<fieldset><legend>Rules</legend>${button("toggle","Select all")}
            ${data.records.filter(r=>r.owner===owner).map(r=>`<label class="pp-person">
            <input name="rules" type="checkbox" value="${esc(r.id)}" ${ids.includes(r.id)?"checked":""}>
            ${esc(r.label)} <small>${esc(r.category)} · ${r.active?esc(recipients(r)):"Inactive"}</small></label>`).join("")}</fieldset>`;
    }
    function details(id,duplicate) {
        back=editing?returnToPicker:manage;
        const p=person(id)||{};
        const fields=[["name","Display name",60],["relationship","Relationship (optional)",40],["avatar","Initials or emoji (optional)",6]];
        page(duplicate?"Duplicate personal profile":id?"Edit personal profile":"Add a person",
            fields.map(([key,text,n])=>`<label>${text}<input type="text" maxlength="${n}" name="${key}" value="${esc(duplicate?"":p[key])}" ${key==="name"?"required":""}></label>`).join("")+
            (editing?button("rules","Food rules & health",id):
            duplicate?`<p>Choose rules to copy as always active. Health links and dietary groups stay with the original person.</p>${rulePicker(id,[])}`:
            !id?"<p>This also adds a family member for meal planning. Only household rules apply initially.</p>":""),
            "Preview",()=>preview({action:duplicate||!id?"create":"edit",id:duplicate?"":id,
                ...Object.fromEntries(fields.map(([k])=>[k,find(`[name="${k}"]`).value.trim()])),
                ...duplicate&&{source:id,rules:checked("rules")}}));
    }
    function assign(rid) {
        const owner=data.single, row=data.records.find(r=>r.owner===owner && r.id===rid);
        if (rid && !row) throw Error("Save the rule before sharing it.");
        back=null;
        page("Assign or copy rules",`<p>Owned by ${esc(name(owner))}. Only the rule and its matching terms are shared.</p>
            <label>Action<select name="mode"><option value="assign">Share the same rules</option><option value="copy">Copy as independent rules</option></select></label>
            <div id="ppRecipients">${picker(row?.everyone&&!row.excluded.length?["*"]:row?.recipients||[owner],owner)}</div>
            ${rid?`<strong>${esc(row.label)}</strong>`:rulePicker(owner,[])}`,
            "Preview",()=>preview({action:find("[name=mode]").value,owner,rules:rid?[rid]:checked("rules"),people:selected()}));
        find("[name=mode]").onchange=e=>{
            find("#ppRecipients").innerHTML=e.target.value==="copy"?picker([],"",false):picker([owner],owner);
        };
    }
    function inspect(id) {
        back=null;
        const r=data.merged.find(row=>row.sources[0].id===id);
        page(r.label,`<p>${esc(r.category)} · ${esc(r.terms.join(", "))}</p>${r.sources.map(s=>`<div class="pp-record">
            <strong>${esc(s.label)} · ${esc(name(s.owner))}</strong><small>Applies to ${esc(names(s.people))}</small>
            ${!person(s.owner)?.archived?button("use","Switch to owner",s.owner):"Owner archived"}</div>`).join("")}`);
    }
    async function lists() {
        const {plans}=await request(null,"?lists=1");
        back=choose;
        page("Shopping lists",`<p>Pin a list to specific people, or follow the main selection.</p>
            <label>List<select name="list">${plans.map(p=>`<option value="${esc(p.id)}">${esc(p.name)}</option>`).join("")}</select></label>
            <div id="ppList"></div>`,"Preview pin",()=>preview({action:"list",list:find("[name=list]").value,people:selected()}));
        const select=find("[name=list]");
        select.onchange=()=>{
            const ids=data.lists[select.value];
            find("#ppList").innerHTML=`<p>${ids?"Pinned to "+esc(summary(ids)):"Follows Shopping for"}</p>${picker(ids||data.selected)}
                ${ids?button("unpin","Follow Shopping for",select.value):""}`;
        };
        select.onchange();
    }

    function spokenResult(product,result,partial) {
        const messages=[];
        const multiple=result.checks.length>1;
        for (const c of result.checks) {
            const issues=[];
            const list=(prefix,labels)=>{
                if (labels.length) issues.push(prefix+[...new Set(labels)].join(", ")+".");
            };
            // An unverified requirement can appear in both lists. Don't announce
            // it as a confirmed violation when the label lacks the information.
            list("Rule conflict. ",c.blocked_by);
            list("Missing requirement. ",c.missing_required.filter(rule=>!c.insufficient.includes(rule)));
            list("Review ",c.review);
            list("Couldn't verify ",c.insufficient);
            if (!c.checks.length) issues.push("No active food rules.");
            if (issues.length) messages.push((multiple ? "For "+name(c.person)+". " : "")+issues.join(" "));
        }
        if (partial || !result.has_label) messages.push("Incomplete label. Check the package.");
        if (!result.checks.length) messages.push("No active food rules.");
        if (!messages.length) messages.push("No conflicts found on this label.");
        const title=product || result.name;
        return (title && !/^\d+$/.test(title) ? title+". " : "")+messages.join(" ");
    }

    function barcode(scanPicker) {
        let scan;
        const rulesOnly=Boolean(scanPicker);
        back=()=>{
            if (scan.back()!==false) return;
            if (!scanPicker) return choose();
            dialog.close();
            scanPicker.showModal();
            scanPicker.querySelector('[data-person="scan-rules"]').focus({preventScroll:true});
        };
        scanPicker?.close();
        page("Check product label",`<p class="pp-shopping-for"><span>Shopping for <strong>${esc(summary(data.selected))}</strong></span>
            ${rulesOnly ? `<button type="button" class="pp-voice" aria-label="Spoken results and camera guidance" aria-describedby="ppVoiceNote">
                <svg aria-hidden="true" viewBox="0 0 24 24"><path d="M3 9h4l5-4v14l-5-4H3Z M16 8a6 6 0 0 1 0 8 M19 5a10 10 0 0 1 0 14"/></svg>
                <span>Voice on</span></button>` : ""}</p>
            ${rulesOnly ? '<small id="ppVoiceNote" aria-live="polite"></small>' : ""}
            ${window.pantryLabel.markup}`,"Check rules",()=>scan.submit());
        find("form").classList.add("pp-barcode");
        const icon=rulesOnly ? scanPicker.querySelector("h2 svg") : document.querySelector('template[data-global-search-icon-template="barcode"]')?.content;
        if (icon) find("#ppTitle").prepend(icon.cloneNode(true));
        const commands=scanPicker?.querySelector('[data-scan-commands]');
        scan=window.pantryLabel.mount({dialog,viewer,run,rulesOnly,commands,check:async (partial,signal)=>{
            const result=await request({action:"label",barcode:find("[name=barcode]").value.trim(),label:find("[name=label]").value.trim()});
            if (signal?.aborted) return;
            const results=find("[role=status]");
            const product=rulesOnly && find("[name=product_name]").value.trim();
            if (rulesOnly) result.announcement=spokenResult(product,result,partial);
            results.innerHTML=`${rulesOnly ? '<span class="pp-last-checked">Last checked</span> ' : ''}<strong>${esc(product || result.name || "Label check")}</strong>
                ${result.has_label?"":"<p class='pp-warning'>Unknown ingredients. Check the package before choosing this product.</p>"}
                ${result.checks.map(c=>`<div class="pp-record"><strong>${esc(name(c.person))}</strong>
                    ${[["Avoid",c.blocked_by,"avoid"],["Missing requirement",c.missing_required,"missing"],["Review",c.review,"review"],["Unknown",c.insufficient,"unknown"],["Preferred",c.preferred,"preferred"]]
                    .filter(([,list])=>list.length).map(([key,list,kind])=>`<div data-check="${kind}"><b>${key}</b> · ${esc(list.join(", "))}</div>`).join("")}
                    ${!c.checks.length?"No active food rules for this profile.":partial?"Partial label. Check the full package.":result.has_label&&!c.needs_review?"No restriction found in the supplied text.":""}</div>`).join("")}
                ${result.ingredient_name && window.shoppingWorkspace?.recipeLinksForIngredient
                    ? `<details class="pp-recipes"><summary>Recipes using ${esc(result.ingredient_name)}</summary><div></div></details>` : ""}`;
            results.scrollIntoView({block:"nearest"});
            const recipes=find(".pp-recipes");
            if (recipes) recipes.ontoggle=async()=>{
                const links=recipes.querySelector("div");
                if (!recipes.open || links.dataset.loaded) return;
                links.dataset.loaded="true";
                links.textContent="Loading recipes…";
                try {
                    links.innerHTML=await window.shoppingWorkspace.recipeLinksForIngredient(result.ingredient_name)
                        || "No matching saved recipes.";
                } catch {
                    delete links.dataset.loaded;
                    links.textContent="Couldn’t load saved recipes. Reopen this section to retry.";
                }
            };
            return result;
        }});
    }
    const commands={
        "active-rules":()=>{
            choose();
            if (data.single) startEditing(data.single,"quick-rules");
        },
        switch:()=>choose(), manage:()=>manage(), lists, barcode:()=>barcode(), assign, inspect,
        "quick-edit":id=>startEditing(id,"quick-edit"),
        "quick-rules":id=>startEditing(id,"quick-rules"),
        rules:openRules,
        link:id=>preview({action:"link",id}),
        edit:id=>details(id,false),create:()=>details("",false),duplicate:id=>details(id,true),
        archive:id=>preview({action:"archive",id}),restore:id=>preview({action:"restore",id}),
        use:id=>save({action:"select",people:[id]}),
        unpin:id=>preview({action:"list",list:id,people:[]}),
        toggle:()=>{
            const boxes=[...dialog.querySelectorAll("[name=rules]")];
            const value=boxes.some(el=>!el.checked);
            boxes.forEach(el=>el.checked=value);
        }
    };
    dialog.addEventListener("cancel",event=>{
        if (pending || editing) event.preventDefault();
        if (!pending && editing) cancelEditing();
    });
    document.addEventListener("click",event=>{
        const trigger=event.target.closest('[data-person],a[aria-label="Scan Barcode"]');
        if (!trigger) return;
        event.preventDefault();
        const {id,person:action="barcode",owner}=trigger.dataset;
        if (pending) return;
        if (action==="close") return editing?cancelEditing():dialog.close();
        if (action==="back") return back?.();
        run(async()=>{
            if (!dialog.open) {
                if (hasDraft()) throw Error("Finish or discard your rule edits first. Your draft is still here.");
                // Keep phone camera capture in the tap event. The label request still
                // validates this displayed profile's revision against the current rules.
                data=action==="scan-rules" && header ? header : await request();
                if (document.querySelector("#rulesCard .pp-ready") && data.revision!==revision)
                    throw Error("The selection or rules changed. Reload this page first.");
            }
            if (action==="scan-rules") {
                const picker=trigger.closest("dialog[open]");
                if (picker) barcode(picker);
                return;
            }
            if (["remove","override"].includes(action))
                return preview({action,owner,rules:[id],people:[data.single]});
            await commands[action](id||"");
        });
    },true);

    function mount(root,state) {
        if (!state) return;
        revision=state.revision;
        data=state;
        heading(state);
        const combined=!state.single;
        const incoming=state.records.filter(r=>r.owner!==state.single && r.recipients.includes(state.single));
        root.classList.add("pp-ready");
        root.classList.toggle("pp-combined",combined);
        const bar=root.querySelector("[data-person-bar]");
        bar.hidden=false;
        const label=summary(state.selected);
        bar.innerHTML=`<div class="pp-actions"><strong>Shopping for</strong>${button("switch",label+" ▾")}
            <a data-family-settings-link href="/settings/family-members">Manage people</a>${combined?"":button("assign","Assign or copy rules")}</div>
            ${combined?"<small>Combined active rules · Switch to one person to edit rules or health links.</small>":""}
            ${state.conflicts.length?`<div class="pp-warning">Required and avoided · ${esc(state.conflicts.join(", "))}. Automatic picks blocked.</div>`:""}
            ${incoming.length?`<details><summary>${incoming.length} shared with ${esc(label)}</summary>${incoming.map(r=>
                `<div class="pp-actions"><strong>${esc(r.label)}</strong>${esc(r.category)} · ${esc(name(r.owner))} ${r.active?"":"(inactive)"}
                ${(r.active?button("override","Make personal",r.id):"")+button("remove","Remove for me",r.id)}</div>`).join("")}</details>`:""}`;
        for (const el of bar.querySelectorAll("[data-person=override],[data-person=remove]"))
            el.dataset.owner=incoming.find(r=>r.id===el.dataset.id).owner;
        const group=id=>state.merged.find(r=>r.sources[0].id===id);
        const appliesTo=id=>{
            if (combined) return names(group(id).people);
            const row=state.records.find(r=>r.id===id && r.owner===state.single);
            return row?recipients(row):label;
        };
        return {combined,appliesTo,sharedCount:incoming.filter(row=>row.active).length,
            inspect:id=>run(()=>inspect(id)),owners:id=>names(group(id).sources.map(s=>s.owner)),cell:id=>{
            return `<button type="button" class="pp-share" data-person="${combined?"inspect":"assign"}" data-id="${esc(id)}">${esc(appliesTo(id))}</button>`;
        }};
    }
    window.personalProfiles={mount};
    let headerVersion=0;
    async function refreshHeading(initial=false) {
        const version=++headerVersion;
        try {
            const current=await request(null,"?header=1");
            if (version===headerVersion && (!initial || !revision)) heading(current);
        } catch {
            if (version!==headerVersion) return;
            const trigger=document.querySelector(".pp-trigger");
            if (trigger) {
                trigger.querySelector("b").textContent="Unavailable";
                trigger.title="Shopping for unavailable";
                trigger.setAttribute("aria-label",trigger.title);
            }
        }
    }
    let listVersion=0;
    async function refreshListWarnings() {
        const version=++listVersion;
        const rows=document.querySelectorAll("#sectionView .row[data-key], #storeView .row[data-key]");
        if (!rows.length) return;
        let markers;
        try {
            const response=await fetch("/sections/recipe-view?view=food-rules",{cache:"no-store"});
            if (response.ok) ({markers}=await response.json());
        } catch { /* Mark the stale rows below. */ }
        if (version!==listVersion) return;
        for (const row of rows) {
            const line=row.querySelector(".item-main-line");
            if (!row.isConnected || !line) continue;
            const marker=Object.hasOwn(markers||{},row.dataset.key) ? markers[row.dataset.key] :
                "Food Review unavailable. Refresh the list to recheck.";
            const current=line.querySelector(".food-rule-marker");
            if (!marker) { current?.remove(); continue; }
            const badge=current || document.createElement("span");
            badge.className="food-rule-marker";
            badge.textContent="Food Review";
            badge.title=marker;
            if (!current) line.append(badge);
        }
    }
    function rulesChanged() {
        // Re-read the current account. The event carries no profile data.
        refreshHeading();
        if (window.shoppingList?.ready()) window.shoppingList.refresh();
        else refreshListWarnings();
        window.pantryWorkspace?.recheckRules?.();
        window.PriceComparison?.reload();
    }
    window.addEventListener("pantry-food-rules",rulesChanged);
    if (window.BroadcastChannel) {
        const channel=new BroadcastChannel("pantry-food-rules");
        channel.onmessage=rulesChanged;
    }
    if (window.recipeHeaderReady) window.recipeHeaderReady.then(() => refreshHeading(true));
    else refreshHeading(true);
})();
