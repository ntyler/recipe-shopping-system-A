// Count each active rule only once, even when it belongs to several profiles.
function dietaryDashboardModel(data) {
    const {profiles, rows} = data.dietary;
    const active = new Set(data.active_rules);
    const rules = Object.entries(rows).flatMap(([key, items]) => items.map((row, i) => ({
        ...row, ...data.food_rules[key][i], key, active:active.has(row.id),
        owners:[], conflict:[], duplicate:[]
    })));
    const byId = new Map(rules.map(r => [r.id, r]));
    for (const p of profiles) {
        for (const id of p.rule_ids) byId.get(id).owners.push(p);
    }

    // Index terms once per draft update. Only compare plausible overlaps,
    // including "free from" claims, using the same logic as the rules editor.
    const index = new Map(), exact = new Map();
    let conflicts = 0, duplicates = 0;
    for (const r of rules) {
        if (!r.terms.length) continue;
        const signature = JSON.stringify([r.key, [...r.terms].sort()]);
        const first = exact.get(signature);
        if (first) {
            first.duplicate.push(r);
            r.duplicate.push(first);
            duplicates++;
        } else exact.set(signature, r);
        if (!r.active) continue;
        const terms = r.terms.map(dietaryComparisonTerm);
        const keys = new Set([...terms, ...terms.map(dietaryFreeTerm).filter(Boolean)]);
        const candidates = new Set();
        for (const term of keys) {
            if (!index.has(term)) index.set(term, []);
            for (const other of index.get(term)) candidates.add(other);
            index.get(term).push(r);
        }
        for (const other of candidates) {
            if (dietaryConflict(r,other) !== "Contradiction") continue;
            other.conflict.push(r);
            r.conflict.push(other);
            conflicts++;
        }
    }
    return {profiles, rules, byId, conflicts, duplicates};
}

(() => {
    const titles = {require:"Required", avoid:"Avoid", review:"Review", prefer:"Prefer"};
    const effects = {
        require:"A product needs at least one matching term in every Required rule to qualify.",
        avoid:"A match excludes the product from automatic selection.",
        review:"A match flags the product for review without excluding it.",
        prefer:"A match improves the ranking of eligible products."
    };
    const originHelp = {
        legacy:"This rule was saved before dietary profiles were available.",
        manual:"This rule was entered by hand in the rule editor.",
        ai:"This rule came from an AI suggestion you chose to apply.",
        guidance:"This rule came from AI Pantry’s built-in dietary guidance."
    };
    const independentHelp = "Independent rules apply regardless of whether their dietary profiles are enabled. You can pause them in All rules.";
    const esc = escapeHtml, attr = escapeAttribute;
    const chevron = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m9 5 7 7-7 7"/></svg>';
    const dots = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v.1M12 12v.1M12 19v.1"/></svg>';
    const plural = (n, noun) => n+" "+noun+(n === 1 ? "" : "s");

    // Only the view preference is persisted. Filters and disclosure state survive
    // a lazy refresh in the same page, without storing dietary data on disk.
    let view = "table", tableDraft, revealSaved;
    const healthView = {hidden:false,filter:new Set()};
    try {
        healthView.hidden = localStorage.getItem("pantry.hideHealthDetails")==="true";
        const saved = localStorage.getItem("pantry.foodRuleView");
        if (["profiles","types"].includes(saved)) view = saved;
    } catch {}
    const filters = {search:"", profile:"", type:"", status:"", behavior:""};
    const expanded = new Set(), searchClosed = new Set();
    let listeners, showFilters = false;
    function mount() {
        listeners?.abort();
        const root = document.querySelector("#rulesCard .dp-private");
        if (!root) return;
        listeners = new AbortController();
        const {signal} = listeners;
        const find = selector => root.querySelector(selector);
        const data = JSON.parse(document.getElementById("rulesEditorData").textContent);
        const people=window.personalProfiles?.mount(root,data.personal);
        if (typeof createDietaryRuleTable!=="function" || typeof createDietaryDraft!=="function") return;
        if (tableDraft?.revision !== data.dietary.revision ||
            (!tableDraft.history.next("undo") && !tableDraft.history.next("redo"))) {
            const sort = tableDraft?.sort;
            tableDraft = createDietaryDraft(data);
            tableDraft.sort = sort;
        }
        const draft = tableDraft;
        const list = find(".fd-list"), menu = find(".fd-menu"), filterToggle = find("[data-show-filters]");
        const inputs = [...root.querySelectorAll("[data-filter]")];
        const categories = Object.keys(titles);
        let profiles, rules, byId, profileMap, changes, count, invalid, busy = false;
        const statuses = {
            active:r=>r.active, inactive:r=>!r.active, independent:r=>r.independent,
            assigned:r=>r.owners.length, unassigned:r=>!r.owners.length,
            conflict:r=>r.conflict.length, duplicate:r=>r.duplicate.length
        };
        const health = createHealthConditions({root,draft,data,signal,healthView,render,titles,pickConditions,
            ruleScope:()=>({filtered:filterRules().map(row=>row.id),byId,quality:workspace.quality}),
            askCondition(condition,master) {
                tool(find(".fd-tools [data-ask]"),"ask",null,{condition,master});
            },
            showRules(cid) {
                workspace.layout(false);
                view="conditions";
                Object.keys(filters).forEach(k=>filters[k]="");
                healthView.filter.clear();
                healthView.filter.add(cid);
                setOpen("hc-"+cid,true);
                render();
                const toggle=find(`[data-group="hc-${cid}"] .fd-disclose`);
                toggle?.focus({preventScroll:true});
                toggle?.scrollIntoView({block:"nearest"});
            },
            onPrivacy(){
                workspace.reset();
                if (view==="conditions") view="table";
                if (["condition","evidence"].includes(draft.sort?.field)) draft.sort=null;
                if (filters.status.startsWith("ci-")) filters.status="";
                filters.search="";
                searchClosed.clear();
                healthView.filter.clear();
                render(null,true);
            }});
        for (const [key,test] of Object.entries(health.insights.filters)) statuses["ci-"+key]=test;
        const table = createDietaryRuleTable({
            root,list,draft,titles,more,render,refresh,placePopover,signal,focusRule,requestDelete,health
        });
        const workspace=createRuleWorkspace({root,list,draft,health,titles,filters,signal,render,refresh,tool,people,placePopover,dots,
            refreshProfiles(fresh) {
                if (!draft.refreshProfiles(fresh)) return false;
                Object.assign(data,{dietary:fresh.dietary,personal:fresh.personal,profile_guidance:fresh.profile_guidance});
                if (people) Object.assign(people,window.personalProfiles.mount(root,fresh.personal));
                refresh();
                return true;
            },
            clear:()=>{healthView.filter.clear();Object.keys(filters).forEach(k=>filters[k]="");},
            model:()=>({rules,profiles,byId,changes,count})});
        const selection = people?.combined ? null : createRuleSelection({
            root,list,signal,draft,health,workspace,titles,effects,data,people,draftModel,
            model:()=>({rules,profiles,byId,busy}), render, onStart:()=>{profilePick?.clear();conditionPick?.clear();}
        });

        const profileStart = find("[data-profile-select]");
        function profileState() {
            const records = new Map((data.personal?.records || []).map(r=>[r.id,r]));
            return {token:draft.state(), profiles:draft.state().profiles, sensitive:health.sensitive,
                private:health.hidden, masked:p=>health.hidden && health.sensitive(p),
                rules:rules.map(r=>{
                    const recipients = records.get(r.id)?.recipients || [];
                    const lists = Object.values(data.personal?.lists || {}).filter(ids=>
                        ids.some(id=>id==="*" && recipients.length || recipients.includes(id))).length;
                    return {id:r.id,key:r.key,terms:r.terms,label:r.label,paused:r.paused,independent:r.independent,
                        conditions:r.conditions.map(c=>c.name),people:data.shared_with?.[r.id] || people?.appliesTo(r.id),lists};
                })};
        }
        function applyProfiles(result,op,label) {
            const {food_rules,dietary} = draft.snapshot(true);
            dietary.profiles = result.profiles;
            for (const row of Object.values(dietary.rows).flat()) {
                if (!result.retained.includes(row.id)) continue;
                row.independent = true;
                if (!result.before.active.has(row.id)) row.paused = true;
            }
            draft.apply(food_rules,dietary,result.consent,label);
            render(null,true);
        }
        function openProfileRule(id,trigger) {
            if (!busy && !people?.combined && byId.has(id)) workspace.editRule(byId.get(id),trigger);
        }
        const profilePick = people?.combined ? null : DietaryProfileSelection.attach({
            root,pane:list,start:profileStart,signal,state:profileState,apply:applyProfiles,
            enabled:()=>!busy && !workspace.compact && view==="profiles" && !find(".fd-heading").inert,
            onStart:()=>{selection.clear();conditionPick?.clear();},editRule:openProfileRule
        });
        const conditionStart = find("[data-condition-select]");
        const conditionPick = people?.combined ? null : pickConditions({root,pane:list,start:conditionStart,signal});
        function pickConditions(options) {
            const {host} = options;
            return createConditionSelection({...options,health,draft,plural,rules:()=>rules,
                person:()=>data.edit_person_name || data.personal?.people?.find(p=>p.id===data.personal.single)?.name || "My Profile",
                enabled:()=>!busy && !people?.combined && !health.hidden && tableDraft===draft &&
                    (host ? host.open : !workspace.compact && view==="conditions" && !find(".fd-heading").inert),
                onStart() {
                    selection?.clear();
                    profilePick?.clear();
                    if (host) conditionPick?.clear();
                    health.insights.loadDetails();
                },
                editRule:openProfileRule,
                apply(next,label) {
                    draft.setConditions(next,label);
                    render(null,true);
                    if (host) options.refresh();
                    else conditionStart.focus({preventScroll:true});
                }
            });
        }
        function attachProfilePicker(host,fields,finish,trigger) {
            if (people?.combined) return;
            profilePick.clear();
            selection.clear();
            const panel = fields.querySelector(".dp-panel");
            const lifetime = new AbortController();
            host.addEventListener("close",()=>lifetime.abort(),{once:true,signal:lifetime.signal});
            signal.addEventListener("abort",()=>lifetime.abort(),{once:true,signal:lifetime.signal});
            panel.querySelector(".dp-line").insertAdjacentHTML("afterend",`<div class="ps-tools">
                <input type="search" aria-label="Search profiles" placeholder="Search profiles">
                <select aria-label="Profile status"><option value="">All statuses</option>
                    <option value="active">Active</option><option value="inactive">Inactive</option></select>
                <button type="button" data-profile-select>Select</button></div>`);
            const start = panel.querySelector("[data-profile-select]");
            const picker = DietaryProfileSelection.attach({
                root:panel,pane:panel,start,host,scroller:fields,signal:lifetime.signal,state:profileState,
                enabled:()=>!busy && tableDraft===draft,
                apply(...args) {
                    finish();
                    profilePick.preserve(()=>applyProfiles(...args));
                },
                editRule(id) {finish();openProfileRule(id,trigger);}
            });
            const search = panel.querySelector("input[type=search]"), status = panel.querySelector("select");
            search.oninput = status.onchange = ()=>{
                const q = search.value.trim().toLowerCase();
                for (const box of panel.querySelectorAll(".dp-box[data-pid]")) {
                    const p = profileMap.get(box.dataset.pid);
                    box.querySelector("summary").dataset.profileRow = p.id;
                    box.hidden = !!status.value && p.enabled!==(status.value==="active") ||
                        ![p.name,p.kind,...p.rule_ids.map(id=>byId.get(id).label)].join(" ").toLowerCase().includes(q);
                }
                picker.sync();
            };
            panel.addEventListener("click",e=>{
                if (e.target.closest("[data-profile-command]")) picker.clear();
            },{signal:lifetime.signal});
            search.oninput();
        }
        const bar = find(".fd-draft"), message = bar.querySelector("[role=status]");
        const action = key=>bar.querySelector(`[data-table-action="${key}"]`);
        const observer = new ResizeObserver(()=>list.style.setProperty("--fd-draft-height",bar.offsetHeight+"px"));
        observer.observe(bar);
        signal.addEventListener("abort",()=>observer.disconnect());
        const metrics = [
            ["profiles","Active profiles","Enabled profiles, including profiles with no rules."],
            ["active","Active rules","Each active rule counts once, even when shared."],
            ...categories.map(k=>[k,titles[k],effects[k]]),
            ["independent","Independent",independentHelp],
            ["conflict","Conflicts","Pairs of active rules with potentially contradictory matching terms."]
        ];
        find(".fd-stats").innerHTML = metrics.map(([key,label,help])=>
            `<button type="button" data-metric="${key}" title="${attr(help)}" aria-description="${attr(help)}">
                <b data-category="${key}"></b>${label}</button>`).join("");
        const alerts = find(".fd-alerts");
        function sync(error="") {
            window.workspaceHistory?.update();
            const history = draft.history;
            bar.hidden = !count && !busy && !history.next("redo") && !error;
            action("undo").disabled = busy || !history.next("undo");
            action("redo").disabled = busy || !history.next("redo");
            action("discard").disabled = busy;
            action("save").disabled = !count || invalid || busy;
            root.inert = busy;
            if (busy) { selection?.clear(); profilePick?.clear(); conditionPick?.clear(); }
            const text = error || (busy ? "Saving changes…" : invalid ?
                "Add a restriction name and at least one matching term to save." :
                count ? plural(count,"pending change")+" · Totals include draft" : "No pending changes");
            if (message.textContent!==text) message.textContent=text;
            message.classList.toggle("fd-warn",Boolean(error));
            find("[data-profile-command=organize]").disabled = invalid || !rules.length;
            const help = find(".organize-trigger");
            help.setAttribute("aria-description",rules.length ? "Review profile suggestions before saving." : "Add a restriction before organizing.");
            help.querySelector("button").setAttribute("aria-description",help.getAttribute("aria-description"));
            find(".fd-empty-profiles").hidden = workspace.compact || !!profiles.length || !rules.length;
        }
        function draftModel(source) {
            const body = draft.snapshot(false,source);
            body.dietary.profiles = health.visibleProfiles(body.dietary.profiles);
            const activeIds = dietaryActiveIds(body.dietary.profiles,Object.values(body.dietary.rows).flat());
            return dietaryDashboardModel({...body,active_rules:activeIds});
        }
        function refresh(revealId) {
            ({changes,count,invalid}=draft.summary());
            const model = draftModel();
            ({profiles,rules,byId}=model);
            health.index(rules,byId,revealId);
            const {pinned} = draft.state();
            pinned.forEach((id,i)=>byId.get(id).pin=pinned.length-i);
            profileMap = new Map(profiles.map(p=>[p.id,p]));
            for (const r of rules) r.search = [r.label,titles[r.key],...r.terms,...r.owners.map(p=>p.name),
                ...r.conditions.map(c=>c.name),...health.insights.search(r)].join(" ").toLowerCase().replaceAll("’","'");
            const totals = [profiles.filter(p=>p.enabled).length,rules.filter(r=>r.active).length,...categories.map(k=>rules.filter(r=>r.active && r.key===k).length),
                rules.filter(statuses.independent).length,model.conflicts];
            find(".fd-stats").querySelectorAll("b").forEach((el,i)=>{
                if (el.textContent!==String(totals[i])) el.textContent=totals[i];
                el.classList.toggle("fd-warn",el.dataset.category==="conflict" && totals[i]>0);
            });
            alerts.hidden = !model.conflicts && !model.duplicates;
            const warnings = [[model.conflicts,"conflict","potential conflict"],[model.duplicates,"duplicate","possible duplicate"]]
                .filter(([n])=>n).map(([n,key,label])=>`<span>${plural(n,label)}
                <button type="button" data-review="${key}" aria-label="Review ${label}s">Review</button></span>`).join("");
            if (alerts.innerHTML!==warnings) alerts.innerHTML=warnings;
            sync();
            return {byId,changes,filtered:filterRules(revealId,selection?.refresh)};
        }

        function badge(kind,text,help) {
            return `<button type="button" class="dp-tag" data-dp-tip="${kind}" aria-description="${attr(help)}">${esc(text)}</button>`;
        }
        function guidance(p) {
            if (health.hidden) return "";
            const source = data.profile_guidance[p.id];
            if (!source?.note && !source?.url) return "";
            return `<div class="fd-guidance"><strong>${esc(p.name)}</strong>
                ${source.note ? `<p>${esc(source.note)}</p>` : ""}
                ${source.url ? `<a href="${attr(source.url)}" target="_blank" rel="noopener noreferrer">Read ${esc(source.publisher)} guidance ↗</a>
                <p>Background information only. Check the product label and discuss individual needs with your healthcare professional.</p>` : ""}</div>`;
        }
        function ruleDetails(r) {
            const owners = r.owners.map(p=>badge("profile",p.name+(p.enabled?"":" · Disabled"),
                p.enabled ? "This dietary profile keeps the rule active." : "This dietary profile is disabled.")).join(" ");
            return `<div class="fd-detail">
                <dl>
                    <dt>Dietary profiles</dt><dd>${owners || "Unassigned"}</dd>
                    <dt>Independent activation</dt><dd>${r.independent ? "Enabled" : "Off · Follows linked profiles"}</dd>
                    <dt>Origin</dt><dd>${badge(r.origin,data.rule_origins[r.origin],originHelp[r.origin])}</dd>
                    <dt>Shopping impact</dt><dd>${r.active ? effects[r.key] : "Inactive because all linked profiles are disabled."}</dd>
                </dl>
                ${["conflict","duplicate"].map(k=>r[k].length ? `<p class="fd-warn">${k==="conflict"?"Potential conflict":"Possible duplicate"} with ${esc(r[k].map(o=>o.label).join(", "))}</p>` : "").join("")}
                <details class="dp-why"><summary>Why this rule?</summary>
                    <p>${originHelp[r.origin]} ${r.independent ? independentHelp : ""}</p>
                    ${r.owners.map(guidance).join("")}
                    ${health.details(r)}
                </details></div>`;
        }
        function more(id, label) {
            return `<button type="button" id="more-${id}" class="fd-more" aria-label="Actions for ${attr(label)}"
                aria-expanded="false" aria-haspopup="menu">${dots}</button>`;
        }
        function breakdown(items) {
            return categories.map(k=>{
                const count = items.filter(r=>r.key===k).length;
                return count ? `<b data-category="${k}">${count} ${titles[k]}</b>` : "";
            }).filter(Boolean).join(" · ");
        }
        let groups;
        const searching = () => Boolean(filters.search.trim());
        const isOpen = key => searching() ? !searchClosed.has(key) : expanded.has(key);
        function setOpen(key, open) {
            const state = searching() ? searchClosed : expanded;
            if (searching() ? !open : open) state.add(key);
            else state.delete(key);
        }
        function members(g) {
            const info = g.condition ? health.description(g.condition) : g.p ? `<div class="fd-meta">${esc(g.p.kind)} · ${plural(g.total,"linked rule")}</div>` :
                g.key==="independent" ? `<div class="fd-meta">${independentHelp}</div>` : "";
            return info+(table.html(g.items.map(r=>byId.get(r.id)),g.key,changes) ||
                `<div class="fd-empty">${g.p || g.condition ? "No rules assigned." : "No "+esc(g.name.toLowerCase())+" rules."}</div>`);
        }
        function groupRow(g) {
            const open = isOpen(g.key);
            const running = g.items.filter(r=>r.active).length;
            const status = g.condition?.archived ? "Archived" : g.p ? (g.p.enabled ? "Active":"Disabled") :
                running+" active";
            const total = g.items.length===g.total ? g.total : g.items.length+" of "+g.total;
            const category = view==="types" ? g.key : "";
            const profileActions = g.p ? `
                <button type="button" data-profile-command="edit" data-target="${g.key}">Edit Profile</button>
                <button type="button" data-profile-command="toggle" data-target="${g.key}">${g.p.enabled?"Disable":"Enable"}</button>` : "";
            return `<div class="fd-group" data-group="${g.key}">
                <div class="fd-line" ${g.p && !people?.combined && g.p.kind!=="Private"?`data-profile-row="${g.p.id}"`:""}
                    ${g.condition && conditionPick && !health.hidden?`data-condition-row="${g.condition.id}"`:""}>
                    <button type="button" class="fd-disclose" aria-expanded="${open}" aria-controls="members-${g.key}">
                        <span class="fd-name">${chevron}<span data-category="${category}">${esc(g.name)} (${total})</span></span>
                        <span class="fd-state" data-on="${g.p?g.p.enabled:!g.condition?.archived && running>0}">${status}</span>
                        <span class="fd-breakdown">${view==="types" ? effects[g.key] : breakdown(g.items)}</span>
                    </button>
                    <div class="fd-group-tools">
                        ${g.condition?.archived ? "" : `<button type="button" data-add-rule="${category}">＋ Add ${category?g.name:"Rule"}</button>
                        <button type="button" data-ask="${category}" aria-haspopup="dialog">✧ Ask AI</button>`}
                        ${g.condition ? `<button type="button" data-hc="edit" data-cid="${g.condition.id}">Edit condition</button>` : ""}
                        ${profileActions}
                        ${view==="profiles" ? more(g.key,g.name) : ""}
                    </div>
                </div>
                <div id="members-${g.key}" ${open?"":"hidden"}>${open?members(g):""}</div>
            </div>`;
        }

        const matchProfile = p=>!filters.profile || (filters.profile==="enabled" ? p.enabled : filters.profile===p.id);
        const matchesProfile = r=>filters.profile==="unassigned" ? !r.owners.length :
            !filters.profile || r.owners.some(matchProfile);
        function filterRules(revealId,onFiltered) {
            // AI results still reveal normally. Manual drafts stay visible outside filters.
            const added = byId.get(revealId);
            if (added && (workspace.compact || !added.pin)) {
                if (!added.search.includes(filters.search.trim().toLowerCase().replaceAll("’","'"))) filters.search="";
                if (filters.type!==added.key) filters.type="";
                if (filters.behavior && added.independent!==(filters.behavior==="independent")) filters.behavior="";
                if (filters.status && !statuses[filters.status](added)) filters.status="";
                if (!matchesProfile(added)) filters.profile="";
            }
            if (filters.profile!=="enabled" && !(workspace.compact && filters.profile==="unassigned") &&
                !profileMap.has(filters.profile)) filters.profile="";
            const {profile,type,status} = filters;
            const query = filters.search.trim().toLowerCase().replaceAll("’","'");
            const matches = r=>health.matches(r) && (!type || type===r.key) && (!status || statuses[status](r))
                && (!filters.behavior || r.independent===(filters.behavior==="independent"))
                && (!query || r.search.includes(query)) && matchesProfile(r);
            const filtered = rules.filter(r=>(!workspace.compact && r.pin) || matches(r));
            const filtering = Boolean(profile || type || status || query || filters.behavior || healthView.filter.size);
            const outside = filtered.filter(r=>r.pin && !matches(r)).length;
            const text = !workspace.compact && filtering && filtered.length ?
                plural(filtered.length-outside,"matching rule")+" of "+rules.length+
                (outside ? " · "+plural(outside,"new rule")+" shown outside filters" : "") : "";
            const result = find(".fd-result");
            if (result.textContent!==text) result.textContent=text;
            const displayed = workspace.compact?workspace.filter(filtered):filtered;
            // Pinned drafts outside the filter are visible but aren't matches for Select filtered.
            onFiltered?.(outside ? displayed.filter(matches) : displayed);
            return displayed;
        }
        function render(revealId, expandDrafts=false) {
            closeMenu();
            if (workspace.compact && revealId) workspace.reset();
            const {filtered} = refresh(revealId);
            health.insights.toolbar(filtered,filters.status);
            const select = find("[data-filter=profile]");
            while (select.options.length>2) select.remove(2);
            for (const p of profiles) select.add(new Option(p.name,p.id));
            if (workspace.compact) select.add(new Option("Unassigned","unassigned"));
            const {profile,type,status} = filters;
            const query = filters.search.trim().toLowerCase();
            const filtering = Boolean(profile || type || status || query || filters.behavior || healthView.filter.size);
            const ids = new Set(filtered.map(r=>r.id));
            groups = new Map();
            function add(key,name,all,p,inScope=true,condition) {
                // If a draft leaves the selected profile, show it under its new
                // profile without also exposing unrelated saved rows there.
                const items = inScope ? all.filter(r=>ids.has(r.id)) :
                    all.filter(r=>r.pin && !r.owners.some(matchProfile));
                if (filtering && !items.length && !(inScope && (p || condition) && !status && !type &&
                    (!healthView.filter.size || condition) && name.toLowerCase().includes(query))) return;
                if (expandDrafts && items.some(r=>r.pin)) setOpen(key,true);
                groups.set(key,{key,name,p,condition,items,total:all.length});
            }
            if (view==="profiles") {
                for (const p of profiles) add(p.id,p.name,p.rule_ids.map(id=>byId.get(id)),p,matchProfile(p));
                if (profiles.length || rules.length)
                    add("independent","Independent Rules",rules.filter(statuses.independent),null,!profile);
            } else if (view==="types") {
                for (const key of categories) add(key,titles[key],rules.filter(r=>r.key===key));
            } else if (view==="conditions") {
                for (const c of draft.state().conditions) {
                    const rows = c.links.map(l=>byId.get(l.rule_id));
                    if (!healthView.filter.size || healthView.filter.has(c.id) || healthView.filter.has("linked") || rows.some(r=>r.pin))
                        add("hc-"+c.id,c.name,rows,null,true,c);
                }
                const unlinked = rules.filter(r=>!r.conditions.length);
                if (unlinked.length) add("unlinked","Unlinked Rules",unlinked);
            }
            for (const input of inputs) if (input.value!==filters[input.dataset.filter]) input.value=filters[input.dataset.filter];
            const applied = [profile,type,status,filters.behavior,healthView.filter.size].filter(Boolean).length;
            filterToggle.textContent = applied ? "Filters ("+applied+")" : "Filters";
            filterToggle.setAttribute("aria-expanded",String(showFilters));
            for (const button of root.querySelectorAll("[data-profile-view]"))
                button.setAttribute("aria-pressed",String(button.dataset.profileView===view));
            for (const button of root.querySelectorAll("[data-expand]")) button.disabled=!groups.size;
            find("[data-group-actions]").hidden = view==="table";
            profileStart.hidden = !profilePick || workspace.compact || view!=="profiles";
            if (profileStart.hidden && profilePick?.picking) profilePick.clear();
            conditionStart.hidden = !conditionPick || health.hidden || workspace.compact || view!=="conditions";
            if (conditionStart.hidden && conditionPick?.picking) conditionPick.clear();
            find("[data-hc=browse]").hidden = health.hidden;
            find(".fd-tools [data-hc=auto]").hidden = health.hidden;
            find("[data-clear]").disabled = !filtering;
            if (workspace.compact) {
                workspace.draw(filtered);
                selection?.sync();
                return;
            }
            list.className = "fd-list fd-table"+({profiles:" dp-by-profile",conditions:" dp-by-condition",types:" dp-by-type"}[view] || "");
            const html = view==="table" ? table.html(filtered,"table",changes) : [...groups.values()].map(groupRow).join("");
            list.innerHTML = html || `<div class="fd-empty">${filtering ? "No matching restrictions. Try another search or clear your filters." :
                "No food restriction rules yet. Choose Add Rule to create your first rule."}</div>`;
            table.resize();
            selection?.sync();
            if (!profileStart.hidden) profilePick.sync();
            if (!conditionStart.hidden) conditionPick.sync();
        }
        function disclose(button, open) {
            const key = button.closest("[data-group]").dataset.group;
            const panel = find("#members-"+key);
            button.setAttribute("aria-expanded", String(open));
            panel.hidden = !open;
            setOpen(key,open);
            if (open) {
                if (!panel.firstElementChild) panel.innerHTML = members(groups.get(key));
                table.resize([...panel.querySelectorAll("textarea")]);
            }
            selection?.sync();
            return panel;
        }
        function focusRule(id,key="label",group) {
            if (workspace.compact) return workspace.reveal(id,key);
            const r = byId.get(id);
            if (!r) return;
            const belongs = g=>g?.items.some(item=>item.id===id);
            const target = belongs(groups.get(group)) ? groups.get(group) : [...groups.values()].find(belongs);
            if (target && !isOpen(target.key)) disclose(find(`[data-group="${target.key}"] .fd-disclose`),true);
            const scope = target ? find(`[data-group="${target.key}"]`) : list;
            const row = scope.querySelector(`tr[data-rid="${id}"]`);
            const control = row?.querySelector(key==="profile" ? "[data-assign]" : `[data-cell="${key}"]`);
            if (!control) return find("[data-filter=search]").focus({preventScroll:true});
            control.focus({preventScroll:true});
            control.scrollIntoView({block:"nearest",behavior:"instant"});
        }
        function add(button) {
            const group = button.closest("[data-group]")?.dataset.group;
            const profile = group==="independent" ? null : profileMap.get(group) || profileMap.get(filters.profile);
            const key = button.dataset.addRule || filters.type || "review";
            const id = draft.add(key,profile?.id,groups.get(group)?.condition?.id);
            render();
            focusRule(id,"label",group);
        }
        function requestDelete(button) {
            const row = button.closest("tr");
            const id = row.dataset.rid;
            if (!draft.initial.entries[id] || !byId.get(id).owners.length) {
                const next = row.nextElementSibling?.dataset.rid || row.previousElementSibling?.dataset.rid;
                draft.remove(id);
                render();
                if (next) focusRule(next);
                else (bar.hidden?find("[data-add-rule]"):action("undo")).focus({preventScroll:true});
                return;
            }
            tool(button,"remove-rule",id);
        }
        function tool(button,command,target,request) {
            if (health.hidden && (draft.state().profiles.some(health.sensitive) || ["ask","organize"].includes(command)))
                return sync("Show health details to use this tool.");
            if (invalid && !["remove-rule","assign","independence"].includes(command)) {
                const first = rules.find(r=>!r.label.trim() || !r.terms.length);
                if (!list.querySelector(`tr[data-rid="${first.id}"]`)) quickFilter("");
                return focusRule(first.id,first.label.trim()?"terms":"label");
            }
            const group = button.closest("[data-group]")?.dataset.group;
            const snapshot = draft.snapshot(true);
            const options = {
                command,target,button,snapshot,saved:data.dietary,health,attachProfilePicker,master:request?.master,
                condition:request?.condition || groups.get(group)?.condition,
                category:button.dataset.ask || "",profile:profileMap.get(group)?.id,
                apply(food,meta,consent,label,affected) {
                    if (tableDraft!==draft) return;
                    draft.apply(food,meta,consent,label);
                    const reveal = affected || Object.keys(draft.state().entries).find(id=>!byId.has(id));
                    if (command==="new") setOpen(meta.profiles.at(-1).id,true);
                    render(reveal);
                    if (reveal) focusRule(reveal,"label",group);
                    else if (button.id) document.getElementById(button.id)?.focus({preventScroll:true});
                }
            };
            root.dispatchEvent(new CustomEvent("dietary-tool",{bubbles:true,detail:options}));
        }
        const confirm = find(".fd-confirm");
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
            if (busy || action("save").disabled) return;
            const body = draft.snapshot();
            if (data.edit_person) {
                body.edit_person=data.edit_person;
                body.viewer_user_id=data.viewer_user_id;
            }
            const {consent,pending,eligibility,conditions,decisions,notes} = draft.confirmations(body);
            if (health.hidden && (pending.length || conditions.length || decisions || notes)) return sync("Show health details to review changes before saving.");
            const describe = c=>`${c.action} product eligibility · ${titles[c.category]} · ${c.label}`;
            const approvals = pending.map(p=>"Save “"+p.name+"” and its rule assignments in my private settings.")
                .concat(conditions.map(c=>`Save “${c.name}” and ${plural(c.links.length,"rule link")} in my private settings.`),
                    eligibility.map(describe));
            for (const r of rules) {
                if (!r.active || !changes.has(r.id)) continue;
                const risk=workspace.quality.findings(r).find(n=>n.fix);
                if (risk) approvals.push(`Keep “${r.label}” as written. ${risk.text}`);
            }
            if (decisions) approvals.push("Save my private Auto-Link suggestion preferences.");
            if (notes) approvals.push("Save changes to my private rule reasons.");
            if (approvals.length && !await approve(approvals)) return;
            body.approvals = {consent,conditions:conditions.map(c=>c.id),eligibility:eligibility.map(c=>c.id)};
            if (decisions) body.approvals.link_decisions=true;
            if (notes) body.approvals.rule_notes=true;
            const section = "food_restrictions";
            busy = true;
            sync();
            try {
                for (;;) {
                    try {
                        await postRulesChange(section,body);
                        break;
                    } catch (error) {
                        const shared=error.checks?.shared, checks=shared || error.checks;
                        const key=shared?"shared":"eligibility";
                        if (!checks?.length || checks.every(c=>body.approvals[key]?.includes(c.id))) throw error;
                        if (!await approve(checks.map(shared?c=>`${c.label} also affects ${c.people}.`:describe))) {
                            busy = false;
                            return sync();
                        }
                        body.approvals[key]=[...(body.approvals[key]||[]),...checks.map(c=>c.id)];
                    }
                }
            } catch (error) {
                busy = false;
                sync(error.message);
                return;
            }
            const {pinned} = draft.state();
            draft.reset();
            count=0;
            // Notify open recipe tabs without broadcasting profile details.
            if (window.BroadcastChannel) {
                const channel = new BroadcastChannel("pantry-food-rules");
                channel.postMessage("changed");
                channel.close();
            } else notifyFoodRuleChange();
            if (data.edit_person) {
                if (window.frameElement) window.frameElement.dispatchEvent(new Event("profile-rules-saved"));
                else location.reload();
                return;
            }
            const region = appMainScrollRegion(), top = region?.scrollTop;
            revealSaved=workspace.compact?pinned[0]:null;
            let text = await refreshSavedRules(section,"Food Restriction Rules");
            revealSaved=null;
            if (region) region.scrollTop=top;
            if (root.isConnected) message.textContent="Rules saved. Reload to see your changes.";
            else if (pinned.length) {
                const saved = new Set(pinned);
                const idOf=row=>row.dataset.rid || row.dataset.frId;
                const rows = [...document.querySelectorAll("#rulesCard .fd-table tr[data-rid],#rulesCard [data-fr-id]")]
                    .filter(row=>saved.has(idOf(row)) && row.getClientRects().length);
                for (const row of rows) row.classList.add("fd-just-saved");
                setTimeout(()=>rows.forEach(row=>row.classList.remove("fd-just-saved")),3000);
                const latest = rows.find(r=>idOf(r)===pinned[0]) || rows[0];
                latest?.scrollIntoView({block:"nearest",behavior:"instant"});
                const hidden = pinned.length-new Set(rows.map(idOf)).size;
                if (hidden) text+=" "+plural(hidden,"new rule")+" hidden in this view.";
            }
            showRecipeQuantityUpdatedMessage("","","",text);
        }
        function redrawDraft() {
            if (conditionPick && !conditionStart.hidden) conditionPick.preserve(()=>render(null,true));
            else if (profilePick && !profileStart.hidden) profilePick.preserve(()=>render(null,true));
            else if (selection) selection.preserve(()=>render(null,true));
            else render(null,true);
        }
        // A disabled save button receives pointerdown but cannot submit a draft.
        window.workspaceHistory?.register('rules',()=>({
            active:root.isConnected && !!root.getClientRects().length, exclusive:true, busy,
            title:'Food Rules · Draft', undo:draft.history.entries('undo'), redo:draft.history.entries('redo'),
            move(key) {
                if (busy || !draft.history.move(key)) return false;
                redrawDraft();
                return true;
            },
        }),signal);
        action("save").addEventListener("pointerdown",()=>{
            if (!busy && invalid) table.showMissing(rules);
        },{signal});
        bar.addEventListener("click",event=>{
            const key = event.target.closest("button")?.dataset.tableAction;
            if (!key || busy) return;
            if (key==="save") return save();
            if (key==="discard") draft.reset();
            else draft.history.move(key);
            redrawDraft();
            if (bar.hidden) find(workspace.compact?".fr-tabs [aria-pressed=true]":"[aria-pressed=true]")?.focus({preventScroll:true});
            else if (action(key).disabled) bar.querySelector("button:enabled")?.focus({preventScroll:true});
        },{signal});
        window.addEventListener("beforeunload",event=>{
            if (count) {
                event.preventDefault();
                event.returnValue=true;
            }
        },{signal});
        // Back from Master Data may restore a cached copy of the old profile picker.
        window.addEventListener("pageshow",event=>{
            if (event.persisted && !count && !busy && !document.querySelector("dialog[open]")) {
                if (data.edit_person) location.reload();
                else refreshLazySection("rules",{cacheBust:true});
            }
        },{signal});

        function quickFilter(key) {
            workspace.reset();
            if (key) workspace.layout(false);
            healthView.filter.clear();
            Object.keys(filters).forEach(k=>filters[k]="");
            if (key==="profiles") {
                view = "profiles";
                filters.profile = "enabled";
            } else if (categories.includes(key)) {
                filters.type=key;
                filters.status="active";
            } else filters.status=key;
            searchClosed.clear();
            render(null,true);
        }

        // The popover remains a descendant of the rules card for editor command delegation.
        function closeMenu(restore = false) {
            if (menu.hidden) return;
            menu.hidePopover?.();
            menu.hidden = true;
            menu.opener.setAttribute("aria-expanded","false");
            if (restore) menu.opener.focus({preventScroll:true});
        }
        function showMenu(button, last = false) {
            if (!menu.hidden && menu.opener===button) return closeMenu(true);
            closeMenu();
            const group = groups.get(button.closest("[data-group]")?.dataset.group);
            const rid = button.closest("[data-rid]")?.dataset.rid;
            const compactRow=button.closest("[data-fr-id]");
            const options = compactRow ? workspace.menuOptions(compactRow) : rid ? [
                ["details","View Details"],["edit-rule","Edit Rule"],["why","Why This Rule?"],
                ["assign","Manage Dietary Profile Assignments"],...(health.hidden?[]:[["condition","Link Health Conditions"]]),
                ["independence","Manage Independent Activation"],
                ["remove-rule","Remove Rule"]
            ] : group.p ? [
                ["details","View Details"],["edit","Edit Dietary Profile"],["manage","Manage Assigned Rules"],
                ["toggle",group.p.enabled?"Disable Profile":"Enable Profile"],["remove","Remove Dietary Profile"]
            ] : [["details","View Details"],["filter","Show Independent Rules"],["editor","Add Rule"]];
            menu.opener=button;
            menu.setAttribute("aria-label",button.getAttribute("aria-label"));
            button.setAttribute("aria-expanded","true");
            menu.innerHTML = options.map(([key,text])=>{
                const command = compactRow ? `data-row-command="${key}"` :
                    ["details","why","filter","editor","condition"].includes(key) ? `data-local="${key}"` :
                    `data-profile-command="${key}" data-target="${rid||group.key}" aria-haspopup="dialog"`;
                return `<button type="button" role="menuitem" tabindex="-1" ${command}>${text}</button>`;
            }).join("");
            menu.hidden=false;
            menu.showPopover?.();
            placePopover(menu,button);
            const optionsEnabled = menu.querySelectorAll("button:enabled");
            optionsEnabled[last ? optionsEnabled.length-1 : 0].focus({preventScroll:true});
        }
        function placePopover(panel,button) {
            const box=button.getBoundingClientRect();
            const above=box.top-12, below=innerHeight-box.bottom-12;
            panel.style.maxHeight=Math.max(above,below)+"px";
            const {width,height}=panel.getBoundingClientRect();
            const x = panel===menu || panel.matches(".fr-column-picker") ? box.right-width : box.left;
            // The stable scrollbar gutter takes up space even when the page itself doesn't scroll.
            const right=document.documentElement.getBoundingClientRect().right;
            panel.style.left=Math.max(8,Math.min(x,right-width-8))+"px";
            panel.style.top=(below>=above || height<=below ? box.bottom+4 : box.top-height-4)+"px";
        }
        function positionPicker(event) {
            const picker=find(":is(.fd-assign,.fr-term-editor,.fr-column-picker):popover-open");
            if (!picker || (event.type==="scroll" && picker.contains(event.target))) return;
            const anchor=picker.opener, rect=anchor.getBoundingClientRect();
            if (!anchor.isConnected || rect.bottom<0 || rect.top>=innerHeight) picker.hidePopover();
            else placePopover(picker,anchor);
        }
        window.addEventListener("resize",positionPicker,{signal});
        document.addEventListener("scroll",positionPicker,{capture:true,signal});
        document.addEventListener("pointerdown", e=>{
            if (!menu.hidden && !menu.contains(e.target) && !menu.opener.contains(e.target)) closeMenu();
        },{signal});
        document.addEventListener("focusin", e=>{
            if (!menu.hidden && !menu.contains(e.target) && e.target!==menu.opener) closeMenu();
        },{signal});
        document.addEventListener("scroll", e=>{
            if (menu.hidden || menu.contains(e.target)) return;
            const rect = menu.opener.getBoundingClientRect();
            if (rect.bottom<0 || rect.top>=innerHeight) closeMenu(true);
            else placePopover(menu,menu.opener);
        },{capture:true,signal});
        window.addEventListener("resize",()=>closeMenu(true),{signal});
        root.addEventListener("keydown",event=>{
            const {key,target} = event;
            if (target.matches(".fd-more") && ["ArrowDown","ArrowUp"].includes(key)) {
                event.preventDefault();
                return showMenu(target,key==="ArrowUp");
            }
            if (menu.hidden || !menu.contains(target)) return;
            if (key==="Tab") return closeMenu(true);
            if (key==="Escape") {
                event.stopPropagation();
                event.preventDefault();
                return closeMenu(true);
            }
            const items = [...menu.querySelectorAll("button:enabled")], i=items.indexOf(target);
            const next = {Home:0,End:items.length-1,ArrowDown:(i+1)%items.length,ArrowUp:(i+items.length-1)%items.length};
            if (Object.hasOwn(next,key)) {
                event.preventDefault();
                items[next[key]].focus();
            }
        },{signal});
        root.addEventListener("click",event=>{
            const b=event.target.closest("button");
            if (!b) return;
            const d=b.dataset;
            if (b.matches(".fd-more")) return showMenu(b);
            if (menu.contains(b)) {
                closeMenu(true);
                const opener = menu.opener;
                if (d.rowCommand) return workspace.rowCommand(opener,d.rowCommand);
                const row = opener.closest("[data-rid]");
                if (d.local==="editor") return add(opener);
                if (d.local==="filter") return quickFilter("independent");
                if (d.local==="condition") return health.assign(row.dataset.rid);
                if (d.profileCommand==="edit-rule") return row.querySelector('[data-cell="label"]').focus();
                if (d.profileCommand==="remove-rule") return requestDelete(opener);
                if (d.profileCommand) return tool(opener,d.profileCommand,d.target);
                if (row) return table.showDetails(row,ruleDetails(byId.get(row.dataset.rid)),d.local==="why");
                const toggle=opener.closest(".fd-line").querySelector(".fd-disclose");
                disclose(toggle,true);
                return toggle.focus({preventScroll:true});
            }
            if (b.hasAttribute("data-add-rule")) return add(b);
            if (b.hasAttribute("data-ask")) return tool(b,"ask");
            if (b.hasAttribute("data-profiles")) return tool(b,"profiles");
            if (d.profileCommand) return tool(b,d.profileCommand,d.target);
            if (b.matches(".fd-disclose")) return disclose(b,b.getAttribute("aria-expanded")!=="true");
            if (b===filterToggle) {
                showFilters = !showFilters;
                filterToggle.setAttribute("aria-expanded", String(showFilters));
            } else if (d.profileView) {
                view=d.profileView;
                if (view!=="conditions") try { localStorage.setItem("pantry.foodRuleView",view); } catch {}
                render(null,true);
            } else if (d.expand) {
                for (const toggle of list.querySelectorAll(".fd-group > .fd-line > .fd-disclose"))
                    disclose(toggle,d.expand==="all");
            } else if (d.ciFilter) {
                quickFilter(filters.status===d.ciFilter?"":d.ciFilter);
            } else if (d.metric || d.review || b.matches("[data-clear]")) {
                if (b.matches("[data-clear]")) workspace.clearSort();
                quickFilter(d.metric || d.review || "");
            }
        },{signal});
        for (const input of inputs) input.addEventListener(input.type==="search"?"input":"change",()=>{
            filters[input.dataset.filter]=input.value;
            searchClosed.clear();
            render(null,true);
        },{signal});
        render(revealSaved,true);
        find(".fd-tools [data-rules-edit]")?.remove();
        for (const el of root.querySelectorAll(".fd-tools button[hidden]:not([data-hc],[data-profile-select],[data-condition-select])")) el.hidden=false;
        root.dataset.workspace="ready";
        const url = new URL(location.href);
        const requested = url.searchParams.get("edit_food_rule");
        if (requested && !people?.combined && byId.has(requested)) {
            url.searchParams.delete("edit_food_rule");
            window.history.replaceState(window.history.state,"",url);
            openProfileRule(requested,find("[data-filter=search]"));
        }
    }
    document.addEventListener("rules-loaded",mount);
    mount();
})();
