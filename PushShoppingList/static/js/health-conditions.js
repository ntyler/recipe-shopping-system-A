// Health context belongs to the private draft. No condition can activate a grocery rule.
function healthRuleLink(rule_id, source="manual", reason="", reference="") {
    return {rule_id,source,reason,reference,confirmed:true};
}

function createHealthConditions({root,draft,data,signal,healthView,render,onPrivacy,showRules,titles,askCondition,pickConditions,ruleScope}) {
    const esc=escapeHtml, attr=escapeAttribute;
    const dialog=root.querySelector(".hc-dialog");
    const find=selector=>dialog.querySelector(selector);
    const all=selector=>Array.from(dialog.querySelectorAll(selector));
    const conditions=()=>draft.state().conditions;
    const library=ConditionLibrary.catalog(signal);
    const admin=data.can_manage_conditions;
    const entries=()=>draft.state().entries;
    const checks=createDietaryChecks(data);
    const sensitive=p=>checks.health(p.kind,p.name);
    const refs={
        thyroid:{title:"NIDDK · Hashimoto’s Disease",url:"https://www.niddk.nih.gov/health-information/endocrine-diseases/hashimotos-disease"},
        diabetes:{title:"NIDDK · Healthy Living with Diabetes",url:"https://www.niddk.nih.gov/health-information/diabetes/overview/healthy-living-with-diabetes"},
        celiac:{title:"NIDDK · Eating, Diet, & Nutrition for Celiac Disease",url:"https://www.niddk.nih.gov/health-information/digestive-diseases/celiac-disease/eating-diet-nutrition"},
        allergy:{title:"FDA · Food Allergies",url:"https://www.fda.gov/food/food-labeling-nutrition/food-allergies"},
        sodium:{title:"FDA · Sodium in Your Diet",url:"https://www.fda.gov/food/nutrition-education-resources-materials/sodium-your-diet"}
    };
    const filter=healthView.filter;
    const source={manual:"Manually linked",ai:"AI suggestion",guidance:"Built-in guidance",library:"Library match"};
    const uid=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,"0")).join("");
    const normalize=s=>s.trim().replace(/\s+/g," ").replaceAll("’","'").toLowerCase();
    const nameOf=c=>c.name+(c.archived?" · Archived":"");
    const label=r=>r.label || "New rule";
    const help="Links explain why you chose a rule. They never change which products qualify.";
    const privacy="Use a nickname if you prefer. Your condition, description and rule links stay in your account settings.";
    const button=(key,text,id="")=>`<button type="button" data-hc="${key}" data-cid="${id}">${text}</button>`;
    const check=(value,text,on=false)=>`<label class="hc-check"><input type="checkbox" value="${value}" ${on?"checked":""}>${esc(text)}</label>`;
    const options=(items,selected)=>items.map(([v,name])=>`<option value="${attr(v)}" ${selected===v?"selected":""}>${esc(name)}</option>`).join("");
    const search=what=>`<input type="search" data-hc-search placeholder="Search ${what}" aria-label="Search ${what}">`;
    const reference=key=>refs[key] ? `<a href="${attr(refs[key].url)}" target="_blank" rel="noopener noreferrer">${esc(refs[key].title)} ↗</a>` : "";
    const refOptions=[["","No reference"],...Object.entries(refs).map(([k,v])=>[k,v.title])];
    const manager=root.querySelector('[data-hc="manage"]');
    const filterButton=root.querySelector('[data-hc="filter"]');
    const privacyButton=root.querySelector('[data-hc="privacy"]');
    const expandLinks=root.querySelector('[data-hc="expand-links"]');
    const expandedLinks=new Set();
    const choices=createConditionChoices({library,conditions,entries,uid,admin,dialog,find,page,commit,button,
        titles,signal,profiles:()=>draft.state().profiles,error});
    const insights=createConditionInsights({draft,library,choices,titles,signal,root,healthView,render,button,uid});
    const autoLinks=createConditionLinks({draft,library,choices,dialog,find,page,error,titles,signal,ruleScope,commit,render,insights,admin});
    let ready=false;
    function managerLabel() {
        const count=conditions().length;
        manager.textContent="Manage Health Conditions"+(count && !healthView.hidden?" ("+count+")":"")+
            (ready && !healthView.hidden && conditions().some(choices.update)?" · Updates available":"");
    }
    function loaded(ok) {
        if (signal.aborted) return;
        ready=ok;
        managerLabel();
        insights.loaded(ok);
    }
    library.load().then(loaded);
    library.events.addEventListener("refresh",()=>loaded(true),{signal});
    let pending;
    function visibleProfiles(profiles) {
        return healthView.hidden ? profiles.map((p,i)=>sensitive(p) ? {...p,name:"Private profile "+(i+1),kind:"Private"} : p) : profiles;
    }
    function index(rules,byId,revealId) {
        const hidden=healthView.hidden;
        root.classList.toggle("hc-hidden",hidden);
        for (const el of [manager,filterButton,root.querySelector("[data-profile-view=conditions]")]) el.hidden=hidden;
        privacyButton.textContent=hidden?"Show health details":"Hide health details";
        privacyButton.setAttribute("aria-pressed",String(hidden));
        for (const r of rules) r.conditions=[];
        expandLinks.hidden=true;
        managerLabel();
        insights.index(rules);
        if (hidden) {
            manager.removeAttribute("title");
            filterButton.textContent="All Conditions";
            filterButton.removeAttribute("title");
            return filter.clear();
        }
        for (const c of conditions()) for (const link of c.links) byId.get(link.rule_id).conditions.push(c);
        const reveal=byId.get(revealId);
        if (reveal && !reveal.pin && !matches(reveal)) filter.clear();
        const linked=rules.filter(r=>r.conditions.length).length;
        const multiple=rules.filter(r=>r.conditions.length>1);
        expandLinks.hidden=!multiple.length;
        expandLinks.textContent=multiple.every(r=>expandedLinks.has(r.id))?"Collapse all links":"Expand all links";
        manager.title=linked+" linked rules · "+(rules.length-linked)+" unlinked";
        const labels=new Map([["linked","With a condition"],["none","No condition"],...conditions().map(c=>[c.id,nameOf(c)])]);
        for (const key of filter) if (!labels.has(key)) filter.delete(key);
        filterButton.textContent=filter.size>1 ? filter.size+" conditions" : labels.get([...filter][0]) || "All Conditions";
        filterButton.title=[...filter].map(k=>labels.get(k)).join(", ") || "Filter by health condition";
        filterButton.classList.toggle("hc-selected",!!filter.size);
    }
    const matches=r=>!filter.size || filter.has(r.conditions.length?"linked":"none") || r.conditions.some(c=>filter.has(c.id));
    function cell(r) {
        const expanded=expandedLinks.has(r.id), extra=r.conditions.length-1;
        return `<div class="hc-chips">
            ${r.conditions.slice(0,expanded?undefined:1).map(c=>`<span>
                <button type="button" data-hc="edit" data-cid="${c.id}">${esc(nameOf(c))}</button>
                <button type="button" data-hc="unlink" data-cid="${c.id}" aria-label="Unlink ${attr(c.name)} from ${attr(label(r))}">×</button>
            </span>`).join("")}
            ${extra>0?`<button type="button" data-hc="more" aria-expanded="${expanded}">${expanded?"Show Less":"+"+extra+" more"}</button>`:""}
            <button type="button" data-hc="link" aria-haspopup="dialog" aria-label="Health conditions for ${attr(label(r))}"
                title="Link a health condition">＋ Link</button></div>
            ${r.conditions.length?"":`<div data-ci-possible>${insights.hint(r)}</div>`}`;
    }
    function details(r) {
        if (healthView.hidden) return "";
        return r.conditions.map(c=>{
            const link=c.links.find(l=>l.rule_id===r.id);
            return `<div class="fd-guidance"><strong>${esc(nameOf(c))}</strong> · ${source[link.source]} · Confirmed by you
                <p>${esc(link.reason || "No reason provided.")}</p>${reference(link.reference)}${choices.context(link)}
                <p>Personal context only. A link does not establish medical suitability.</p></div>`;
        }).join("");
    }
    function description(c) {
        return `<div class="fd-meta">${esc(c.kind)} · ${esc(c.description)}
            ${c.links.map(l=>choices.context(l)).join("")}</div>`;
    }
    let selectionScope;
    signal.addEventListener("abort",()=>selectionScope?.abort(),{once:true});
    function page(title,body,action,submit,back) {
        selectionScope?.abort();
        dialog.innerHTML=`<form autocomplete="off">
            <header><h2 tabindex="-1" id="hcTitle">${esc(title)}</h2>${button("close","×")}</header>
            <div class="hc-body">${body}</div>
            <footer><span role="alert"></span><div class="fd-actions">
                ${button(back?"back":"close",back?"Back":action?"Cancel":"Done")}
                ${action?`<button type="submit">${action}</button>`:""}</div></footer></form>`;
        find("header button").setAttribute("aria-label","Close health conditions");
        if (back) find("[data-hc=back]").onclick=back;
        find("form").onsubmit=e=>{e.preventDefault();submit?.();};
        if (!dialog.open) dialog.showModal();
        find("h2").focus();
        const field=find("[data-hc-search]");
        if (field) field.oninput=()=>{
            const query=normalize(field.value);
            for (const el of all("[data-hc-item]")) el.hidden=!normalize(el.textContent).includes(query);
        };
    }
    function error(text) {
        find("[role=alert]").textContent=text;
    }
    function commit(next,title,rid,additions,decisions,profiles) {
        draft.setConditions(next,title,additions,decisions,profiles);
        dialog.close();
        const compact=root.classList.contains("fr-compact");
        const target=compact && (additions?.[0]?.id || rid);
        render(target || null,!!additions?.length);
        const trigger=compact ? root.querySelector(`[data-fr-id="${target}"] :is([data-fr=edit-rule],.fd-more)`) :
            rid && root.querySelector(`tr[data-rid="${rid}"] [data-hc=link]`);
        (trigger || (compact?root.querySelector("[data-fr=conditions]"):manager)).focus({preventScroll:true});
        if (compact && additions?.length) trigger?.scrollIntoView({block:"nearest"});
    }
    function manage(tab,restoreIds) {
        if (healthView.hidden || data.personal?.combined) return;
        if (typeof tab!=="string" && !conditions().length) return choices.open();
        const custom=tab==="custom";
        const personal=conditions().filter(c=>!custom || !c.master_id);
        const linked=new Set(conditions().flatMap(c=>c.links.map(l=>l.rule_id)));
        page("Manage Health Conditions",`${choices.tabs(custom?"custom":"mine")}<p>${help}</p>
            ${admin?'<a href="/admin/master-data/health-conditions" target="_blank" rel="noopener noreferrer">Health Conditions Master Library ↗</a>':""}
            <strong>${custom?"Your custom conditions":conditions().length+" conditions · "+linked.size+" linked rules"}</strong>
            ${personal.length?`<div class="ps-tools">${search("conditions")}
                <select aria-label="Condition status"><option value="">All statuses</option>
                    <option value="active">Active</option><option value="archived">Archived</option></select>
                <button type="button" data-condition-select>Select</button></div>`:
                "<p>Browse the library or use New Health Condition to enter a private name.</p>"}
            ${personal.map(c=>`<section data-hc-item data-condition-row="${c.id}" data-status="${c.archived?"archived":"active"}">
                <div class="hc-line"><strong>${esc(nameOf(c))}</strong>${button("edit","Edit &amp; link rules",c.id)}</div>
                <p>${esc(c.kind)} · ${c.links.length} linked ${c.links.length===1?"rule":"rules"}</p>
                ${!c.archived && choices.master(c)?`<div class="hc-line">
                    ${choices.update(c)?"<strong class='hc-warn'>Updates available</strong>":""}
                    ${button("recommendations","Review library recommendations",c.id)}</div>`:
                    ready && !c.archived && c.master_id?"<p>Library entry unavailable. Your rules are unchanged.</p>":""}
                ${c.description?`<p>${esc(c.description)}</p>`:""}
                ${c.links.map(l=>`<div class="hc-link"><div><b>${esc(label(entries()[l.rule_id]))}</b> · ${titles[entries()[l.rule_id].key]}</div>
                    <p>${esc(entries()[l.rule_id].terms)}</p>
                    ${l.reason?`<p>${esc(l.reason)}</p>`:""}
                    <p>${source[l.source]} ${reference(l.reference)}</p>${choices.context(l)}</div>`).join("")}
                <div class="fd-actions">${c.links.length?button("show","View rules",c.id):""}${button("archive",c.archived?"Restore":"Archive",c.id)}${button("remove","Remove",c.id)}</div>
            </section>`).join("")}
            <p>${privacy} Archiving keeps existing links and excludes the condition from new suggestions.</p>`);
        const start=find("[data-condition-select]");
        if (!start) return;
        const field=find("[data-hc-search]"), status=find(".ps-tools select"), pane=find(".hc-body");
        function refresh(retainSelection=false) {
            const top=pane.scrollTop;
            manage(tab,retainSelection && picker.picking ? picker.selectedIds() : null);
            const replacement=find("[data-hc-search]");
            if (replacement) {
                replacement.value=field.value;
                find(".ps-tools select").value=status.value;
                replacement.oninput();
                find("[data-condition-select]").focus({preventScroll:true});
            }
            find(".hc-body").scrollTop=top;
        }
        selectionScope=new AbortController();
        const lifetime=selectionScope.signal;
        const picker=pickConditions({root:dialog,pane,start,host:dialog,scroller:pane,signal:lifetime,refresh});
        const searchText=field.oninput;
        field.oninput=status.onchange=()=>{
            searchText();
            if (status.value) for (const item of all("[data-hc-item]"))
                item.hidden ||= item.dataset.status!==status.value;
            picker.sync();
        };
        picker.sync();
        if (restoreIds) picker.restore(restoreIds);
        // A rule editor above this dialog may change a label or remove a link.
        const token=draft.state();
        root.querySelector(".fr-reason-dialog").addEventListener("close",()=>{
            if (dialog.open && token!==draft.state()) refresh(true);
        },{signal:lifetime});
        if (!ready) library.load().then(ok=>{
            if (ok && !lifetime.aborted && !picker.picking && dialog.open) refresh();
        });
    }
    function edit(c,rid) {
        const rows=Object.values(entries());
        const selected=new Map((c?.links || []).map(l=>[l.rule_id,l]));
        const types=new Set(data.condition_kinds);
        if (c?.kind) types.add(c.kind); // Preserve private selections after a library rename or deletion.
        let autoDescription="", previousKind=c?.kind || data.condition_kinds[0];
        let duplicate, ask=false;
        page(c?"Edit Health Condition":"New Health Condition",`<p>${privacy}</p>
            ${ConditionLibrary.field({value:c?.name,master:c?.master_id,admin})}
            <div data-nickname-box hidden>
                <label>Private nickname (optional)<input data-nickname maxlength="80" placeholder="Use this name in your rules"></label>
                <button type="button" data-unlink-master>Remove library link</button>
            </div>
            <section data-duplicate hidden>
                <strong></strong>
                <div class="fd-actions">
                    <button type="button" data-use-condition>Use Existing Condition</button>
                    <button type="button" data-edit-condition>Edit Existing Condition</button>
                    <button type="button" data-cancel-condition>Cancel</button>
                </div>
            </section>
            <label>Type<select data-hc-kind>${options([...types].map(k=>[k,k]),c?.kind)}</select></label>
            <label>Description (optional)<textarea rows="2" maxlength="240" data-hc-description>${esc(c?.description||"")}</textarea></label>
            <div data-ask-condition hidden>
                <button type="button">✧ Suggest Food Restrictions with AI</button>
                <p>Apply this condition to the draft and review the library name before sharing. Your nickname and notes stay private.</p>
            </div>
            <section data-library-food hidden></section>
            <strong>Linked food restrictions</strong><p>${help} Use the table’s Health Conditions column to edit individual reasons.</p>
            ${rows.length?search("rules"):"<p>Add a rule later to link it here.</p>"}
            ${rows.map(r=>{
                const link=selected.get(r.id);
                return `<div data-hc-item>${check(r.id,titles[r.key]+" · "+label(r),link || r.id===rid)}
                    ${link?reference(link.reference)+choices.context(link):""}</div>`;
            }).join("")}`,
            "Apply to Draft",()=>{
                const name=displayName();
                const description=find("[data-hc-description]").value.trim();
                if (!name) return error("Enter a name.");
                if (checkDuplicate()) return find("[data-duplicate]").scrollIntoView({block:"nearest"});
                const master=library.get(input.dataset.master);
                const match=library.exact(name);
                if (match && master && match.id!==master.id) return error("That nickname matches a different condition.");
                if (/https?:\/\/|@|www\./i.test(name+description)) return error("Leave out contact details and links.");
                const ids=new Set(all("[data-hc-item] input:checked").map(el=>el.value));
                const links=[...selected.values()].filter(l=>ids.has(l.rule_id));
                for (const id of ids) if (!selected.has(id)) links.push(healthRuleLink(id));
                const next={...(c || {id:uid(),archived:false}),name,kind:find("[data-hc-kind]").value,description,links};
                if (input.dataset.master || c?.master_id) next.master_id=input.dataset.master;
                if (next.master_id!==c?.master_id) {
                    delete next.library_version;
                    next.links=links.map(({library,match,ticket,reviewed_at,...l})=>match?healthRuleLink(l.rule_id):l);
                }
                const additions=[];
                for (const box of all("[data-recommend]:checked")) {
                    const rec=master?.restrictions?.[Number(box.dataset.recommend)];
                    if (!rec || box.value!==JSON.stringify(rec)) return error("The library changed. Select the condition again.");
                    const key=rec.type==="Avoid"?"avoid":"review";
                    const {exact,conflicts}=matchingConditionRules(conditionRule(rec),[...rows,...additions],conditions());
                    const existing=exact[0];
                    if (exact.length>1 || conflicts.length)
                        return error("Review your existing rule for "+rec.name+" before adding this recommendation.");
                    const id=existing?.id || uid();
                    if (!existing) additions.push({id,origin:"guidance",independent:true,label:rec.name,terms:rec.terms.join(", "),key});
                    const prior=next.links.find(l=>l.rule_id===id);
                    if (prior) next.links[next.links.indexOf(prior)]=choices.attach(prior,rec);
                    else next.links.push({...healthRuleLink(id,"guidance"),library:rec});
                }
                if (additions.length && !window.confirm("Add these rules to your private draft? After saving, Avoid excludes matches and Review flags them.\n"+
                    additions.map(r=>titles[r.key]+" · "+r.terms).join("\n"))) return;
                commit(c?conditions().map(p=>p===c?next:p):[...conditions(),next],"Edit health condition",rid,additions);
                if (ask && master) askCondition(next,master);
            },rid?()=>assign(rid):manage);
        const input=find("[data-hc-name]"), nickname=find("[data-nickname]");
        const kind=find("[data-hc-kind]"), description=find("[data-hc-description]");
        const displayName=()=>((input.dataset.master && nickname.value.trim()) || input.value).trim().replace(/\s+/g," ");
        function checkDuplicate() {
            const name=displayName();
            duplicate=library.duplicate(conditions(),name,input.dataset.master,c?.id);
            if (c && c.name===name && (c.master_id || "")===input.dataset.master) duplicate=null;
            find("[data-duplicate]").hidden=!duplicate;
            if (duplicate) find("[data-duplicate] strong").textContent=nameOf(duplicate)+" already exists.";
            return duplicate;
        }
        find("[data-use-condition]").onclick=()=>{
            if (rid && !duplicate.links.some(l=>l.rule_id===rid)) {
                const links=[...duplicate.links,healthRuleLink(rid)];
                commit(conditions().map(item=>item===duplicate?{...item,links}:item),"Link existing condition",rid);
            } else {
                manage();
                find(`[data-hc=edit][data-cid="${duplicate.id}"]`).focus();
            }
        };
        find("[data-edit-condition]").onclick=()=>edit(duplicate,rid);
        find("[data-cancel-condition]").onclick=()=>{
            find("[data-duplicate]").hidden=true;
            input.focus();
            input.select();
        };
        find("[data-unlink-master]").onclick=()=>{
            input.value=displayName();
            input.dispatchEvent(new Event("input",{bubbles:true}));
            input.focus();
        };
        find("[data-ask-condition] button").onclick=()=>{
            ask=true;
            find("form").requestSubmit();
            ask=false;
        };
        nickname.oninput=checkDuplicate;
        ConditionLibrary.attach(find(".hc-combo"),library,{
            existing:row=>library.duplicate(conditions(),row.name,row.id,c?.id),
            onChange(row,initial) {
                error("");
                const section=find("[data-library-food]");
                const recommendations=c?.archived?[]:row?.restrictions || [];
                section.hidden=!recommendations.length;
                section.innerHTML=`<strong>Optional library recommendations</strong>
                    <p>Choose which rules to add. Avoid excludes matches after saving. Limit and Individual consideration only flag matches for review.</p>
                    ${recommendations.map((r,i)=>`<div><label class="hc-check"><input type="checkbox" data-recommend="${i}"
                        value="${attr(JSON.stringify(r))}">${esc(r.type==="Review"?"Individual consideration":r.type)} · ${esc(r.name)}</label>
                        <p>${esc(r.explanation)} <a href="${attr(r.url)}" target="_blank" rel="noopener noreferrer">Source ↗</a></p>
                        ${r.qualification && r.qualification!==r.explanation?`<p>${esc(r.qualification)}</p>`:""}
                        <small>Matching terms · ${esc(r.terms.join(", "))}</small></div>`).join("")}`;
                if (initial && row && c?.master_id===row.id) {
                    if (input.value!==row.name) nickname.value=input.value;
                    input.value=row.name;
                    if (description.value===row.description) autoDescription=row.description;
                } else if (!initial) {
                    if (!description.value || description.value===autoDescription) {
                        description.value=autoDescription=row?.description || "";
                    }
                    if (row) {
                        if (c && !c.master_id && !library.exact(c.name) && !nickname.value) nickname.value=c.name;
                        if (!types.has(row.kind)) {
                            types.add(row.kind);
                            kind.add(new Option(row.kind,row.kind));
                        }
                        kind.value=row.kind;
                    } else {
                        nickname.value="";
                        if (find("[data-nickname-box]").hidden) previousKind=kind.value;
                        kind.value=previousKind;
                    }
                }
                find("[data-nickname-box]").hidden=!input.dataset.master;
                find("[data-ask-condition]").hidden=!row || !!c?.archived || (row.guide_kind || row.kind)==="Other";
                checkDuplicate();
            }
        });
        input.focus();
    }
    function assign(rid) {
        const links=new Map();
        for (const c of conditions()) {
            const link=c.links.find(l=>l.rule_id===rid);
            if (link) links.set(c.id,link);
        }
        const personal=conditions().filter(c=>!c.archived || links.has(c.id));
        page("Link Health Conditions",`<strong>${esc(label(entries()[rid]))}</strong><p>${help} Select any that apply or leave all unchecked.</p>
            <div class="hc-line">${button("auto","✧ Find Matching Health Conditions",rid)}${button("create-linked","＋ New Health Condition",rid)}${button("clear","No medical association · Clear all")}</div>
            ${search("conditions, aliases or foods")}
            <div data-ci-selected></div>
            ${personal.length?"<strong>My Health Conditions</strong>":""}
            ${personal.map(c=>{
                const link=links.get(c.id);
                return `<section data-hc-item data-personal="${c.id}">${check(c.id,nameOf(c),link)}
                    <div class="hc-reason">
                        <label>Why this rule? (optional)<input maxlength="240" data-reason value="${attr(link?.reason||"")}"></label>
                        <label>Background reading (optional)<select data-ref>${options(refOptions,link?.reference)}</select></label>
                        <p>${source[link?.source || "manual"]} · For personal reference only</p>
                        ${link?.match?choices.context(link):""}
                    </div></section>`;
            }).join("")}
            <strong>Browse Health Conditions</strong>
            <p>Link this rule on its own or review more rules for the selected conditions. Both options use your private draft.</p>
            <div data-link-library>Loading library…</div>`,"Link This Rule Only",()=>applyLinks(false));
        const form=find("form");
        const save=find("button[type=submit]");
        save.insertAdjacentHTML("beforebegin",'<button type="button" data-more-foods disabled>Review Additional Food Restrictions</button>');
        const more=find("[data-more-foods]");
        more.onclick=()=>applyLinks(true);
        const selectedMaster=box=>{
            const c=personal.find(c=>c.id===box.value);
            return c ? !c.archived && choices.master(c) : library.get(box.value);
        };
        function updateActions() {
            const checked=all("[data-hc-item] input:checked");
            find("[data-ci-selected]").innerHTML=checked.map(selectedMaster).filter(Boolean)
                .map(row=>insights.summary(row,entries()[rid])).join("");
            more.disabled=!checked.some(selectedMaster);
            save.textContent=checked.length?"Link This Rule Only":"Apply to Draft";
        }
        form.onchange=updateActions;
        function applyLinks(review) {
            const next=conditions().map(c=>{
                const el=find(`[data-personal="${c.id}"] input[type=checkbox]`);
                const old=links.get(c.id);
                if (!el?.checked) return old?{...c,links:c.links.filter(l=>l!==old)}:c;
                const panel=el.closest("section");
                const reason=panel.querySelector("[data-reason]").value.trim();
                const ref=panel.querySelector("[data-ref]").value;
                if (old && old.reason===reason && old.reference===ref) return c;
                const link=healthRuleLink(rid,"manual",reason,ref);
                return {...c,links:old?c.links.map(l=>l===old?{...old,reason,reference}:l):[...c.links,link]};
            });
            for (const box of all("[data-link-library] input:checked")) {
                const row=library.get(box.value);
                if (!row || choices.existing(row)) return error("The library changed. Reopen the link dialog.");
                next.push({...choices.newCondition(row),links:[healthRuleLink(rid)]});
            }
            if (next.some(c=>c.links.some(l=>/https?:\/\/|@|www\./i.test(l.reason)))) return error("Leave out contact details and links.");
            if (!review) return commit(next,"Link health conditions",rid);
            const linked=next.filter(c=>c.links.some(l=>l.rule_id===rid));
            if (!linked.some(c=>!c.archived && choices.master(c))) return error("Choose an active library condition.");
            // Keep the link edits outside the draft until the combined preview is applied.
            const scroll=find(".hc-body").scrollTop;
            choices.reviewLinks({rid,next,linked,back:()=>{
                dialog.replaceChildren(form);
                find(".hc-body").scrollTop=scroll;
                updateActions();
                more.focus({preventScroll:true});
            }});
        }
        const container=find("[data-link-library]"), field=find("[data-hc-search]");
        field.oninput=()=>{
            const q=field.value;
            for (const el of all("[data-hc-item]")) {
                const c=personal.find(c=>c.id===el.dataset.personal);
                const row=c?choices.master(c):library.get(el.querySelector("input").value);
                el.hidden=!normalize(el.textContent).includes(normalize(q)) && !(row && choices.searchable(row,q));
            }
        };
        library.load().then(ok=>{
            if (!container.isConnected) return;
            container.innerHTML=ok?library.search("").filter(row=>!choices.existing(row)).map(row=>
                `<div data-hc-item>${check(attr(row.id),row.name)}</div>`).join("") || "All conditions already added." :
                "Library unavailable. You can still link your saved conditions.";
            field.oninput();
            updateActions();
        });
    }
    function filterPage() {
        page("Filter by Health Condition",`<p>Show rules linked to any selected condition. Leave all unchecked to show every rule.</p>
            ${check("linked","With a condition",filter.has("linked"))}${check("none","No condition",filter.has("none"))}
            ${conditions().length?search("conditions"):""}
            ${conditions().map(c=>`<div data-hc-item>${check(c.id,nameOf(c),filter.has(c.id))}</div>`).join("")}
            ${button("clear","Clear all")}`,"Apply Filter",()=>{
                filter.clear();
                for (const el of all("input:checked")) filter.add(el.value);
                dialog.close();
                render(null,true);
            });
    }
    root.addEventListener("click",e=>{
        if (e.target.closest("[data-ci-manage]")) return manage();
        const tab=e.target.closest("[data-view-hc]")?.dataset.viewHc;
        if (tab) return tab==="browse"?choices.open():manage(tab);
        const b=e.target.closest("[data-hc]");
        if (!b) return;
        const c=conditions().find(c=>c.id===b.dataset.cid);
        switch(b.dataset.hc) {
            case "privacy":
                healthView.hidden=!healthView.hidden;
                try {localStorage.setItem("pantry.hideHealthDetails",String(healthView.hidden));} catch {}
                return onPrivacy();
            case "close": return dialog.close();
            case "manage": return manage();
            case "browse": return choices.open();
            case "expand-rules": return insights.toggle();
            case "possible":
            case "expand-rule": return insights.toggle(b.dataset.cid,b);
            case "row-link": return assign(b.dataset.cid);
            case "complete": case "find-evidence": case "keep": case "dismiss-link": case "restore-link":
                if (!healthView.hidden) return autoLinks.open(b.dataset.cid,null,b.dataset.hc);
                return;
            case "auto": {
                if (healthView.hidden) return;
                const form=dialog.contains(b) && b.closest("form");
                return autoLinks.open(b.dataset.cid,form && b.dataset.cid?()=>{
                    dialog.replaceChildren(form);
                    b.focus();
                }:null);
            }
            case "recommendations": return choices.open(c);
            case "more": {
                const id=b.closest("tr").dataset.rid;
                if (expandedLinks.has(id)) expandedLinks.delete(id); else expandedLinks.add(id);
                return render();
            }
            case "expand-links": {
                const expand=b.textContent.startsWith("Expand");
                expandedLinks.clear();
                if (expand) for (const id of Object.keys(entries())) expandedLinks.add(id);
                return render();
            }
            case "unlink": {
                const id=b.closest("tr").dataset.rid;
                return commit(conditions().map(p=>p===c?{...c,links:c.links.filter(l=>l.rule_id!==id)}:p),
                    "Unlink health condition",id);
            }
            case "show":
                dialog.close();
                return showRules(c.id);
            case "filter": return filterPage();
            case "clear":
                all("input:checked").forEach(el=>el.checked=false);
                return find("form").dispatchEvent(new Event("change"));
            case "new": return edit();
            case "create-linked": return edit(null,b.dataset.cid);
            case "edit": return edit(c);
            case "link": return assign(b.closest("tr").dataset.rid);
            case "archive": return commit(conditions().map(p=>p===c?{...c,archived:!c.archived}:p),"Change archive status");
            case "remove": return page("Remove health condition?",`<p>Remove ${esc(c.name)} and its ${c.links.length} links? Your food rules, profiles and product checks will stay the same.</p>
                ${c.links.map(l=>`<p>${esc(label(entries()[l.rule_id]))} · Keep rule${conditions().some(p=>p!==c && p.links.some(x=>x.rule_id===l.rule_id))?" and other links":""}</p>`).join("")}`,
                "Remove",()=>commit(conditions().filter(p=>p!==c),"Remove health condition"),manage);
        }
    },{signal});
    dialog.addEventListener("close",()=>{selectionScope?.abort();pending?.abort();dialog.replaceChildren();});
    signal.addEventListener("abort",()=>pending?.abort());

    // A suggestion can only refer to an explicit intake or a condition chosen by the user.
    // Never infer someone's condition from a product or a pre-existing restriction.
    const conditionKey=name=>normalize(name).replace(/^hashimoto(?:'s|s)?(?: disease| thyroiditis)?$/,"hashimoto");
    function picker(entry,context,condition,override) {
        const active=conditions().filter(c=>!c.archived);
        const matched=library.exact(entry.text);
        const match=condition || (context.medical && (library.duplicate(active,entry.text,matched?.id) ||
            active.find(c=>conditionKey(c.name)===conditionKey(entry.text))));
        const selected=override?.id ?? (match?.id || (context.medical?"new":""));
        // Never copy a free-form intake into a new condition name.
        const recognized=/^(hashimoto(?:'s|s)?(?: disease| thyroiditis)?|celiac disease|(?:type [12] )?diabetes|hypertension|high blood pressure)$/;
        const name=override?.name ?? (context.medical && (matched || recognized.test(normalize(entry.text))) ? entry.text : "");
        return `<details class="dp-box" data-health-picker ${selected?"open":""}>
            <summary>Health Condition Assignment (optional)</summary>
            <label>Health condition<select data-health-choice>${options([["","No additional condition"],
                ...active.map(c=>[c.id,c.name]),["new","New Health Condition"]],selected)}</select></label>
            <div data-health-new>${ConditionLibrary.field({guide:true,value:name,master:override?.master_id,admin})}
                <button type="button" data-health-use hidden>Use Existing Condition</button>
            </div>
            <label class="diet-check" data-health-storage><input type="checkbox" data-health-confirm>Link this rule to the selected condition in my private draft.</label>
            <small data-health-help>${help}</small></details>`;
    }
    function attachPickers(container) {
        for (const box of container.querySelectorAll("[data-health-new] .hc-combo")) {
            const card=box.closest("[data-card]");
            const use=card.querySelector("[data-health-use]");
            use.onclick=()=>{
                const select=card.querySelector("[data-health-choice]");
                select.value=use.dataset.healthUse;
                select.dispatchEvent(new Event("input",{bubbles:true}));
                select.focus();
            };
            ConditionLibrary.attach(box,library,{
                existing:row=>library.duplicate(conditions(),row.name,row.id),
                onChange(row) {
                    const duplicate=library.duplicate(conditions(),box.querySelector("input").value,row?.id);
                    use.hidden=!duplicate || duplicate.archived;
                    use.dataset.healthUse=duplicate?.id || "";
                }
            });
        }
    }
    function readPicker(card,context,fromAI) {
        const id=card.querySelector("[data-health-choice]").value;
        const name=card.querySelector("[data-health-name]").value.trim();
        const master=id==="new" && library.get(card.querySelector("[data-health-name]").dataset.master);
        const confirm=card.querySelector("[data-health-confirm]");
        card.querySelector("[data-health-new]").hidden=id!=="new";
        card.querySelector("[data-health-storage]").hidden=!id;
        const invalid=id==="new" && (!name || /https?:\/\/|@|www\./i.test(name) ||
            !!library.duplicate(conditions(),name,master?.id));
        card.querySelector("[data-health-help]").textContent=confirm.checked && invalid ?
            "Enter a unique name or choose an existing condition." : help+" Unchecked suggestions add no new condition links.";
        if (!id || !confirm.checked) return null;
        const chosen=conditions().find(c=>c.id===id);
        const chosenName=id==="new"?name:library.get(chosen?.master_id)?.name || chosen?.name || "";
        const reference=Object.keys(refs).find(k=>refs[k].url===context.source &&
            (k==="thyroid"?conditionKey(chosenName)==="hashimoto":normalize(chosenName).includes(k))) || "";
        const defaults=data.condition_kind_defaults;
        const kind=defaults[context.kind] || defaults.Other || data.condition_kinds[0];
        return {id,name,invalid,master,kind,reference,
            source:fromAI?"ai":context.source?"guidance":"manual"};
    }
    function remap(merged) {
        return conditions().map(c=>{
            const links=c.links.filter(l=>!merged.has(l.rule_id));
            for (const l of c.links) {
                const id=merged.get(l.rule_id);
                if (id && !links.some(link=>link.rule_id===id)) {
                    // A signed source match belongs only to the original rule.
                    links.push(l.match?healthRuleLink(id,"manual",l.reason,l.reference):{...l,rule_id:id});
                }
            }
            return {...c,links};
        });
    }
    function withSuggestions(rules) {
        const merged=new Map();
        for (const row of Object.values(rules).flat())
            for (const id of row.replacedIds || []) if (id!==row.info.id) merged.set(id,row.info.id);
        const current=remap(merged);
        for (const row of Object.values(rules).flat()) {
            for (const pending of row.conditionLinks || []) {
                let c=current.find(c=>pending.id==="new"?normalize(c.name)===normalize(pending.name):c.id===pending.id);
                if (!c) {
                    c={id:uid(),name:pending.name,kind:pending.kind,description:"",archived:false,links:[]};
                    if (pending.master) Object.assign(c,{master_id:pending.master.id,
                        kind:pending.master.kind,description:pending.master.description});
                    current.push(c);
                }
                if (!c.links.some(l=>l.rule_id===row.info.id))
                    c.links.push(healthRuleLink(row.info.id,pending.source,"",pending.reference));
            }
        }
        return current;
    }

    // Only grocery terms and categories reach the existing organizer. The local
    // comparison uses a small set of reviewed topics or the user's own linked rules.
    function propose(groups,selected) {
        const proposals=[];
        for (const c of selected) for (const group of groups) {
            const topic=normalize(group.name);
            const linked=group.members.find(m=>c.links.some(l=>l.rule_id===m.id));
            for (const m of group.members) {
                if (!entries()[m.id] || c.links.some(l=>l.rule_id===m.id)) continue;
                const name=conditionKey(library.get(c.master_id)?.name || c.name);
                const term=normalize(m.term);
                const reference=name==="hashimoto" && /\b(seaweed|iodine)\b/.test(topic) && /^(kelp|dulse|seaweed|iodine)$/.test(term) ? "thyroid" :
                    /^celiac( disease)?$/.test(name) && /\b(gluten|wheat)\b/.test(topic) && /\b(gluten|wheat|barley|rye)\b/.test(term) ? "celiac" :
                    /^(hypertension|high blood pressure)$/.test(name) && /\b(sodium|salt)\b/.test(topic) && /\b(sodium|salt)\b/.test(term) ? "sodium" :
                    /^(type [12] )?diabetes$/.test(name) && /\bsugars?\b/.test(topic) && /\bsugars?\b/.test(term) ? "diabetes" : "";
                if (!reference && !linked) continue;
                const reason=linked ? "Grouped with a rule you already linked under “"+group.name+"”." :
                    "The term “"+m.term+"” fits the grocery topic “"+group.name+"”. Review this connection.";
                proposals.push({c,link:healthRuleLink(m.id,"ai",reason,reference)});
            }
        }
        return proposals;
    }
    function suggest() {
        const active=conditions().filter(c=>!c.archived);
        const rows=Object.values(entries());
        if (!active.length) return page("Suggest Health Condition Associations",
            `<p>Add or restore a condition first. AI Pantry will only suggest links to conditions you choose.</p>${button("manage","Manage Health Conditions")}`);
        page("Suggest Health Condition Associations",`<p>Choose conditions to compare locally. AI groups your grocery terms. AI Pantry checks for related rules using existing links and a limited set of background topics.</p>
            ${active.map(c=>check(c.id,c.name)).join("")}
            <details><summary>Review ${rows.length} rules before sharing</summary>${rows.map(r=>`<p>${titles[r.key]} · ${esc(r.terms)}</p>`).join("")}</details>
            <p>Only matching terms and rule categories go to OpenAI. Remove private information from those fields first. Analysis may use your AI allowance.</p>
            ${check("share","I agree to share these terms and categories for this analysis.")}`,"Analyze Rules",async()=>{
            const selected=active.filter(c=>find(`[value="${c.id}"]`).checked);
            if (!selected.length || !find('[value="share"]').checked) return error("Choose a condition and confirm sharing.");
            pending=new AbortController();
            const controller=pending;
            page("Analyzing grocery terms","<p>Checking for possible links…</p>");
            try {
                const groups=await requestDietaryGroups(rows,new Set(Object.keys(draft.initial.entries)),draft.revision,false,controller.signal);
                if (controller.signal.aborted) return;
                const suggestions=propose(groups,selected);
                if (!suggestions.length) return page("No new links found","<p>You can still link rules manually. No conditions or rules have changed.</p>");
                page("Review Suggested Links",`<p>Choose each link individually. Suggestions are for organizing your rules only. Confirm medical questions with a healthcare professional.</p>
                    ${suggestions.map(({c,link},i)=>`<section>${check(i,c.name+" · "+label(entries()[link.rule_id]))}
                        <p>${esc(link.reason)}</p>${reference(link.reference)}</section>`).join("")}`,"Apply Selected Links",()=>{
                    const chosen=all("input:checked").map(input=>suggestions[input.value]);
                    if (!chosen.length) return error("Select at least one link.");
                    commit(conditions().map(c=>({...c,links:c.links.concat(chosen.filter(s=>s.c===c).map(s=>s.link))})),"Apply suggested health links");
                });
            } catch (e) {
                if (!controller.signal.aborted) page("Couldn’t suggest links",`<p>${esc(e.message)}</p><p>Your draft is unchanged. Try again or link rules manually.</p>`,null,null,suggest);
            } finally { if (pending===controller) pending=null; }
        });
    }
    return {index,cell,matches,details,description,assign,visibleProfiles,sensitive,manage,suggest,insights,library,choices,autoLink:autoLinks.open,
        picker,attachPickers,readPicker,withSuggestions,remap,canManageConditions:admin,get hidden(){return healthView.hidden;}};
}
