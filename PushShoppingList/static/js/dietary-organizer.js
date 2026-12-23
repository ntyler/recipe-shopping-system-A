// Only grocery categories and terms are sent for grouping. IDs are replaced on the server.
async function requestDietaryGroups(candidates,savedIds,revision,suggest_categories,signal,editPerson) {
    const rules=candidates.map(r=>({id:r.id,category:r.key,terms:splitFoodRestrictionTerms(r.terms)}));
    const response=await fetch("/api/food_rules/organize",{
        method:"POST",headers:{"Content-Type":"application/json","X-Requested-With":"fetch"},
        body:JSON.stringify({rules,consent:true,revision,suggest_categories,edit_person:editPerson,
            new_ids:rules.filter(r=>!savedIds.has(r.id)).map(r=>r.id)}),signal
    });
    const result=await response.json().catch(()=>null);
    if (!response.ok || !result?.ok || result.revision!==revision)
        throw new Error(result?.error || "The request failed. Check your connection and try again.");
    if (result.openai_usage_dashboard) window.syncOpenAiUsageDashboardFromResponse?.(result);
    return result.profiles;
}

// A private, disposable preview. The editor owns history and the only save operation.
function openDietaryOrganizer({draft, meta, saved, kinds, categories, apply, cancel, health, editPerson}) {
    const dialog = document.createElement("dialog");
    dialog.id = "dietaryOrganizer";
    dialog.className = "rules-editor-dialog";
    dialog.setAttribute("aria-labelledby", "orgTitle");
    document.body.append(dialog);
    const find = selector => dialog.querySelector(selector);
    const all = selector => [...dialog.querySelectorAll(selector)];
    const esc = escapeHtml, attr = escapeAttribute;
    const title = key => categories[key][0];
    const button = (key, text, extra = "") =>
        `<button type="button" data-action="${key}" ${extra}>${text}</button>`;
    const check = (attrs, label, value) =>
        `<label class="org-check"><input type="checkbox" ${attrs} ${value ? "checked" : ""}>${esc(label)}</label>`;
    const options = (entries, selected) => entries.map(([key,name]) =>
        `<option value="${attr(key)}" ${key === selected ? "selected" : ""}>${esc(name)}</option>`).join("");
    const clean = text => text.trim().replace(/\s+/g," ");
    const norm = text => clean(text).toLowerCase().replace(/[‐‑–-]+/g, " ");
    const sensitive = p => ["Medical condition","Food allergy","Food intolerance"].some(kind =>
        kind === p.kind || new RegExp(kinds[kind], "i").test(p.name));
    const rows = Object.entries(meta.rows).flatMap(([key,list]) =>
        list.map((row,i) => ({...row, ...draft[key][i], key})));
    const savedIds = new Set(Object.values(saved.rows).flat().map(r => r.id));
    const originals = new Map(meta.profiles.map(p=>[p.id,p]));
    const linked = (profiles, id) => profiles.filter(p=>p.rule_ids.includes(id));
    const names = owners => owners.map(p=>p.name).join(", ") || "None";
    const getRule = id => rows.find(r=>r.id === id);
    const action = (key,label) => button(key,label,'class="org-primary"');
    let pending, selected, settings, suggestions, groups, approved, reviewTop = 0;
    let scope = rows.some(r=>r.independent) ? "independent" : "all";
    const picks = new Set(), edits = new Map(), merged = new Map(), dismissed = new Set();
    const preferences = {create:true, reuse:true, duplicate:true, conflict:true, categories:false};
    const optionLabels = {
        create:"Suggest new dietary profiles", reuse:"Reuse existing dietary profiles",
        duplicate:"Identify duplicate rules", conflict:"Identify potential conflicts",
        categories:"Suggest alternative rule categories"
    };
    dialog.innerHTML = `<header><h2 id="orgTitle" tabindex="-1">Organize Dietary Profiles with AI</h2>
        ${button("cancel","×",'aria-label="Close organizer"')}</header>
        <div class="org-body"></div><div role="status" aria-live="polite"></div><footer></footer>`;
    const body = find(".org-body"), footer = find("footer"), status = find("[role=status]");
    function message(text = "") { status.textContent = text; }
    function page(html, controls) {
        body.innerHTML = html;
        footer.innerHTML = button("cancel","Cancel") + controls;
        message();
        body.scrollTop = 0;
        find("h2").focus({preventScroll:true});
    }
    function close() {
        pending?.abort();
        dialog.close();
        dialog.remove();
    }
    function stop() {
        close();
        cancel();
    }
    dialog.oncancel = event => { event.preventDefault(); stop(); };
    function inScope(row) {
        if (scope === "independent") return row.independent;
        if (scope === "assigned") return linked(meta.profiles,row.id).length > 0;
        if (scope === "selected") return picks.has(row.id);
        return true;
    }
    function setup() {
        page(`${health?`<label>Organize with AI<select data-organize-mode>
                <option value="profiles">Organize Dietary Profiles</option>
                <option value="auto">Auto-Link Health Conditions</option>
                <option value="suggest">Compare with my saved conditions</option>
                <option value="manage">Review Existing Associations</option>
            </select></label>`:""}<label>Rules to analyze<select data-scope>
            ${options([["independent","Independent rules only"],["all","All existing rules"],
                ["selected","Selected rules only"],["assigned","Review existing profile assignments"]],scope)}
            </select></label>
            <div data-choose>${rows.map(r=>check(`data-pick="${r.id}"`,title(r.key)+" · "+r.label,picks.has(r.id))).join("")}</div>
            <fieldset><legend>Organization options</legend><div class="org-grid">
            ${Object.entries(preferences).map(([key,on])=>check(`data-option="${key}"`,optionLabels[key],on)).join("")}
            </div></fieldset>
            <section class="org-box"><h3>Privacy and review</h3>
            <p>OpenAI receives the selected matching terms and rule categories. Profile names, rule labels and account details stay private. Remove sensitive details from matching terms first.</p>
            <details><summary data-count></summary><ul>${rows.map(r=>`<li data-preview="${r.id}">${title(r.key)} · ${esc(r.terms)}</li>`).join("")}</ul></details>
            <p>Analysis may use your AI allowance. Review suggestions before saving. Label matches cannot establish medical suitability.</p>
            ${check("data-share","I agree to share these terms and categories for this analysis.")}
            </section>`, (suggestions ? button("resume","Back to review") : "") + action("analyze","Analyze Rules"));
        if (health) find("[data-organize-mode]").onchange=e=>{
            if (e.target.value==="profiles") return;
            stop();
            if (e.target.value==="auto") health.autoLink();
            else if (e.target.value==="suggest") health.suggest();
            else health.manage();
        };
        updateScope();
    }
    function updateScope() {
        const count = rows.filter(inScope).length;
        find("[data-choose]").hidden = scope !== "selected";
        find("[data-count]").textContent = `Review data for ${count} selected rule${count === 1 ? "" : "s"}`;
        all("[data-preview]").forEach(el=>el.hidden = !inScope(getRule(el.dataset.preview)));
        const error = !count ? "Choose at least one rule." : count > 150 ? "Select up to 150 rules at a time." :
            !preferences.create && !preferences.reuse ? "Choose whether to suggest new profiles or reuse existing ones." :
            !preferences.create && !meta.profiles.length ? "You have no profiles to reuse. Enable new profile suggestions." : "";
        message(error);
        find("[data-action=analyze]").disabled = Boolean(error) || !find("[data-share]").checked;
    }
    async function analyze(request) {
        if (pending || !request) return;
        const {candidates, config} = request;
        const controller = pending = new AbortController();
        const back = suggestions ? button("resume","Back to review") : button("setup","Back");
        page(`<div class="org-loading"><progress aria-label="Analyzing rules"></progress>
            <h3>Analyzing ${candidates.length} rules…</h3><p>Cancel to discard the results. A request already sent may still count toward usage.</p></div>`, "");
        try {
            const proposed = await requestDietaryGroups(candidates,savedIds,meta.revision,config.categories,controller.signal,editPerson);
            if (controller.signal.aborted) return;
            approved = request;
            selected = candidates;
            suggestions = proposed;
            settings = config;
            buildProposal();
            review({reset:true});
        } catch (error) {
            if (!controller.signal.aborted) {
                page("<h3>Analysis unavailable</h3><p>Your draft is unchanged.</p>",
                    back + action("retry","Retry"));
                message(error.message);
            }
        } finally {
            pending = null;
        }
    }

    // Candidate links are separate from accepted links. Deselecting a profile
    // restores its original links, including links outside the analysis scope.
    function makeGroup(name,kind,original) {
        const group = {id:original?.id || Array.from(crypto.getRandomValues(new Uint8Array(16)),
            byte=>byte.toString(16).padStart(2,"0")).join(""), name, kind, enabled:original?.enabled ?? true,
            checked:true, members:new Set(original?.rule_ids || []), candidates:new Set(original?.rule_ids || [])};
        groups.push(group);
        return group;
    }
    function buildProposal() {
        groups = [];
        edits.clear();
        merged.clear();
        dismissed.clear();
        reviewTop = 0;
        meta.profiles.forEach(p=>makeGroup(p.name,p.kind,p));
        for (const idea of suggestions) {
            const explicit = groups.find(p=>norm(p.name) === norm(idea.name));
            if (explicit && (!settings.reuse || sensitive(explicit))) continue;
            // Reuse a privately named group if its existing members identify a single
            // clear match. Keep names and all sensitive associations local.
            const related = settings.reuse ? groups.filter(p=>originals.has(p.id) && !sensitive(p) &&
                p.members.size && [...p.members].every(id=>idea.members.some(m=>m.id===id))) : [];
            let group = explicit || (related.length === 1 ? related[0] : null);
            if (!group && settings.create) group = makeGroup(idea.name,idea.kind);
            if (!group) continue;
            group.reason = idea.reason;
            for (const member of idea.members) {
                group.candidates.add(member.id);
                const row = getRule(member.id);
                // Do not silently wake a rule owned only by disabled profiles.
                if (row.independent || !group.enabled || linked(meta.profiles,row.id).some(p=>p.enabled))
                    group.members.add(row.id);
            }
        }
        groups.sort((a,b)=>Number(originals.has(a.id))-Number(originals.has(b.id)));
    }
    function project() {
        const profiles = [], added = [], removed = [], created = [], updated = [], changes = new Set();
        const consent = [], warnings = [], effects = [];
        const allNames = new Set();
        for (const p of groups) {
            const old = originals.get(p.id);
            if (!p.checked && !old) continue;
            const next = p.checked ? {id:p.id,name:clean(p.name),kind:p.kind,enabled:p.enabled,rule_ids:[...p.members]}
                : {...old,rule_ids:[...old.rule_ids]};
            for (const [from,to] of merged) {
                if (!next.rule_ids.includes(from)) continue;
                next.rule_ids = next.rule_ids.filter(id=>id !== from);
                if (!next.rule_ids.includes(to)) next.rule_ids.push(to);
            }
            if (!old && !next.rule_ids.length) continue;
            if (!next.name || /https?:\/\/|@|www\./i.test(next.name)) warnings.push("Enter a short profile name without links or contact details.");
            if (allNames.has(norm(next.name))) warnings.push("Duplicate profile name. Rename it or use the existing profile.");
            allNames.add(norm(next.name));
            const plus = next.rule_ids.filter(id=>!old?.rule_ids.includes(id));
            const minus = (old?.rule_ids || []).filter(id=>!next.rule_ids.includes(id));
            const changed = !old || plus.length || minus.length || old.enabled !== next.enabled ||
                old.name !== next.name || old.kind !== next.kind;
            if (changed) {
                (old ? updated : created).push(next);
                if (sensitive(next) || old && sensitive(old)) consent.push(next);
                for (const id of [...plus,...minus]) changes.add(id);
                added.push(...plus);
                removed.push(...minus);
            }
            profiles.push(changed ? next : old);
        }
        const nextRows = rows.filter(r=>!merged.has(r.id)).map(r=>({...r,...edits.get(r.id)}));
        for (const [,to] of merged) changes.add(to);
        let on = 0, off = 0, eligibility = 0, ranking = 0;
        const active = (r, list) => !r.paused && (r.independent || linked(list,r.id).some(p=>p.enabled));
        for (const old of rows) {
            const r = nextRows.find(item=>item.id === old.id);
            if (r && !r.independent && !linked(profiles,r.id).length)
                warnings.push(`Keep “${r.label}” independent or link it to a profile.`);
            const before = active(old,meta.profiles), after = Boolean(r && active(r,profiles));
            const changed = !r || old.key !== r.key || old.terms !== r.terms || old.label !== r.label;
            if (changed || old.independent !== r.independent || before !== after) changes.add(old.id);
            if (!before && after) on++;
            if (before && !after) off++;
            if ((before !== after || changed) && (before || after)) {
                const keys = [before && old.key, after && r.key];
                if (keys.some(k=>k === "require" || k === "avoid")) eligibility++;
                if (keys.includes("prefer")) ranking++;
            }
            if (changed || before !== after || r.independent !== old.independent) {
                const reason = !r ? "Merge into "+getRule(merged.get(old.id)).label :
                    [before !== after && (after ? "Activate" : "Deactivate"),
                     old.key !== r.key && title(old.key)+" → "+title(r.key),
                     old.terms !== r.terms && "Matching terms changed", old.label !== r.label && "Rename to "+r.label,
                     old.independent !== r.independent && (r.independent ? "Keep independent" : "Follow profiles")].filter(Boolean).join(" · ");
                effects.push(old.label+" — "+reason);
            }
        }
        return {profiles, nextRows, changes, consent, warnings, created, updated, added, removed, effects,
            on, off, eligibility, ranking};
    }

    function issues(plan) {
        const notes = [];
        const add = (r, text, other, duplicate = false, conflict = false) => {
            const key = [r.id,other?.id,text].join("/");
            if (!dismissed.has(key)) notes.push({key,r,text,other,duplicate,conflict});
        };
        const records = plan.nextRows.map(r=>({...r,terms:splitFoodRestrictionTerms(r.terms)}));
        const ids = new Set(selected.map(r=>r.id));
        for (const r of records.filter(r=>ids.has(r.id))) {
            if (!r.terms.length || r.terms.every(t=>t.length < 2)) add(r,"Check for insufficient matching terms.");
            if (linked(plan.profiles,r.id).length > 1) add(r,"Shared across profiles. Any enabled profile can keep it active.");
            const idea = suggestions.flatMap(s=>s.members).find(item=>item.id===r.id);
            if (settings.categories && !edits.has(r.id) && idea?.category !== r.key &&
                    !linked(meta.profiles,r.id).some(sensitive))
                add(r,`Consider ${title(idea.category)}. ${categories[idea.category][2]}`);
            if (settings.conflict) ruleQuality.checkClaims(r,(_level,_title,text)=>add(r,text));
            if (settings.conflict && r.key === "review" && r.terms.some(t=>norm(t).endsWith(" free")))
                add(r,"Review flags products claiming to be free of this ingredient. Choose Required only if the claim must be present.");
            for (const other of records) {
                if (other.id === r.id || (ids.has(other.id) && r.id > other.id)) continue;
                const duplicate = r.key === other.key && r.terms.length === other.terms.length &&
                    r.terms.every(t=>other.terms.includes(t));
                const issue = dietaryConflict(r,other);
                const conflict = issue === "Contradiction";
                if (duplicate ? settings.duplicate : issue && settings.conflict) {
                    add(r,(duplicate ? "Duplicate of " : issue+" with ")+other.label, other,
                        duplicate && ids.has(other.id) && ![...merged.values()].includes(r.id),conflict);
                }
            }
        }
        return notes;
    }

    function rowView(row,p,plan) {
        const id = row.id;
        const now = plan.nextRows.find(item=>item.id === id);
        if (!now) return "";
        const current = linked(meta.profiles,id), future = linked(plan.profiles,id);
        const idea = suggestions.find(s=>s.members.some(m=>m.id===id));
        const evidence = idea?.members.find(m=>m.id===id);
        const before = current.some(item=>item.id===p?.id), after = future.some(item=>item.id===p?.id);
        const state = !p ? "Unassigned" : before ? (after ? "Existing link" : "− Remove link") : (after ? "+ Add link" : "Skipped");
        return `<div class="org-rule" data-rid="${id}">
            <div class="org-line">
            ${p ? check(`data-member="${id}" aria-label="Link ${attr(now.label)}" ${p.checked?"":"disabled"}`,now.label,p.checked ? p.members.has(id) : before) :
                `<b>${esc(now.label)}</b>`}
            <span class="org-tag" data-tone="${before===after?"":after?"new":"warn"}">${state}</span>
            ${button("rule","Edit Rule",`data-id="${id}"`)}</div>
            <p><strong>${title(row.key)}${row.key === now.key ? "" : " → "+title(now.key)}</strong> · ${esc(now.terms)}</p>
            ${evidence ? `<p>Suggested for ${esc(idea.name)} based on “${esc(evidence.term)}”.</p>` : ""}
            <small>Current · ${esc(names(current))} &nbsp; → &nbsp; Proposed · <span data-next>${esc(names(future))}</span></small>
            ${check(`data-ind="${id}"`,"Keep active independently",now.independent)}
        </div>`;
    }
    function groupView(p,plan,open) {
        const original = originals.get(p.id);
        const members = selected.filter(r=>p.candidates.has(r.id) && !merged.has(r.id));
        if (!members.length && original && !p.custom) return "";
        const count = plan.profiles.find(item=>item.id===p.id)?.rule_ids.length || 0;
        const changed = plan.updated.some(item=>item.id===p.id);
        return `<details class="org-box" data-pid="${p.id}" ${open?"open":""}>
            <summary><span>${esc(p.name) || "New profile"}</span> <span class="org-tag" data-tone="${original?"info":"new"}">${changed?"Updated":original?"Existing":"New"}</span>
            <small>${count} linked · ${p.checked ? (p.enabled?"Enabled":"Disabled"):"Skipped"}</small></summary>
            <div class="org-line">${check("data-include","Include profile changes",p.checked)}
            ${!original ? button("remove","Remove proposal") : ""}</div>
            <div class="org-grid">
            <label>Profile name<input data-name maxlength="80" autocomplete="off" value="${attr(p.name)}"></label>
            <label>Profile type<select data-kind>${options(Object.keys(kinds).map(k=>[k,k]),p.kind)}</select></label></div>
            ${check("data-enabled","Enable profile",p.enabled)}
            <p>${esc(p.reason || (p.custom ? "Choose rules to group under this profile." :
                "Existing assignments are preserved unless you remove a link."))}</p>
            ${members.map(r=>rowView(r,p,plan)).join("")}
            ${selected.some(r=>!p.members.has(r.id) && !merged.has(r.id)) ? `<div class="org-line"><label>Add another rule<select data-extra><option value="">Choose a rule</option>
            ${options(selected.filter(r=>!p.members.has(r.id) && !merged.has(r.id)).map(r=>[r.id,r.label]))}</select></label>
            ${button("link","Add link")}</div>` : ""}</details>`;
    }

    function impact(plan) {
        const metrics = [
            [plan.created.length,"New profiles"],[plan.updated.length,"Updated profiles"],
            [plan.added.length,"New links"],[plan.removed.length,"Removed links"],
            [plan.nextRows.filter(r=>r.independent).length,"Independent"],
            [plan.on,"Activated"],[plan.off,"Deactivated"],[plan.eligibility,"Eligibility changes"],[plan.ranking,"Ranking changes"]
        ];
        return `<section class="org-box org-impact"><h3>Impact on your draft</h3><div class="org-stats">
            ${metrics.map(([n,text])=>`<div><b>${n}</b> ${text}</div>`).join("")}</div>
            <p>Disabling a profile pauses only rules without an independent assignment or another enabled profile.</p>
            ${plan.effects.length ? `<ul>${plan.effects.map(line=>`<li>${esc(line)}</li>`).join("")}</ul>` : ""}
            ${plan.consent.map(p=>check(`data-approve="${p.id}"`,`I confirm the changes and consent to saving health profile “${p.name}” and its rule links.`)).join("")}
            ${plan.effects.length ? check("data-impact","I confirm the listed changes to my rules.") : ""}
            ${plan.warnings.length ? `<p class="org-warning">${esc(plan.warnings[0])}</p>` : ""}
            </section>`;
    }

    let notes, openGroups = new Set();
    function review({reset=false,focus,expand} = {}) {
        if (reset) {
            reviewTop = 0;
            openGroups = new Set(groups.filter(p=>p.candidates.size).slice(0,1).map(p=>p.id));
        } else if (find("[data-action=apply]")) {
            reviewTop = body.scrollTop;
            openGroups = new Set(all("details[data-pid][open]").map(el=>el.dataset.pid));
        }
        if (expand) openGroups.add(expand);
        const plan = project();
        notes = issues(plan);
        const unassigned = selected.filter(r=>!merged.has(r.id) && !linked(plan.profiles,r.id).length);
        const unlisted = unassigned.filter(r=>!groups.some(p=>p.candidates.has(r.id)));
        const stats = [[selected.length,"Analyzed"],[suggestions.length,"Suggested profiles"],[plan.added.length,"Proposed links"],
            [unassigned.length,"Unassigned"],[notes.filter(n=>n.conflict).length,"Conflicts"]];
        page(`<div class="org-stats">${stats.map(([n,l])=>`<div><b>${n}</b> ${l}</div>`).join("")}</div>
            <div class="org-line">${button("all","Select All")}${button("none","Clear All")}
            ${button("expand","Expand All")}${button("collapse","Collapse All")}
            ${button("new","+ Custom profile")}${button("impact","View impact")}</div>
            ${notes.length ? `<details class="org-box org-notes"><summary>Review ${notes.length} possible issues</summary>
            ${notes.map((note,i)=>`<div class="org-rule" data-note="${i}">
                <b class="${note.conflict?"org-danger":""}">${esc(note.r.label)}</b><p>${esc(note.text)}</p>
                <div class="org-line">${button("rule","Review Rule",`data-id="${note.r.id}"`)}
                ${note.duplicate ? button("merge","Merge Duplicate") : ""}
                ${button("keep","Keep Existing")}${button("dismiss","Dismiss Suggestion")}</div></div>`).join("")}</details>` : ""}
            <p>Checked links will appear in the draft. Uncheck an existing link to remove it. Choose Save Changes in Food Restriction Rules to keep your changes.</p>
            ${groups.map(p=>groupView(p,plan,openGroups.has(p.id))).join("")}
            ${unlisted.length ? `<details open class="org-box"><summary>Unassigned rules</summary>${unlisted.map(r=>rowView(r,null,plan)).join("")}</details>` : ""}
            ${impact(plan)}`, button("setup","Edit scope")+button("regenerate","Regenerate Suggestions")+action("apply","Apply Selected Changes"));
        body.scrollTop = reviewTop;
        if (focus) find(focus)?.focus({preventScroll:true});
        if (expand) find(`[data-pid="${expand}"] [data-name]`)?.focus();
        updateApply(plan);
    }
    function updateApply(plan) {
        const empty = !plan.created.length && !plan.updated.length && !plan.changes.size;
        const confirm = find("[data-approve]:not(:checked),[data-impact]:not(:checked)");
        find("[data-action=apply]").disabled = Boolean(empty || confirm || plan.warnings.length);
        message(plan.warnings[0] || (confirm ? "Review and confirm changes under Impact on your draft." :
            empty ? "No changes selected." : ""));
    }

    function editRule(id) {
        reviewTop = body.scrollTop;
        openGroups = new Set(all("details[data-pid][open]").map(el=>el.dataset.pid));
        const {profiles:projectedProfiles,nextRows} = project();
        const row = nextRows.find(r=>r.id===id);
        page(`<h3>Edit Rule</h3><label>Label<input data-label value="${attr(row.label)}"></label>
            <label>Matching terms<textarea data-terms rows="3">${esc(row.terms)}</textarea></label>
            <label>Category<select data-category>${options(Object.keys(categories).map(k=>[k,title(k)]),row.key)}</select></label>
            <p>Required and Avoid affect eligibility. Review flags matches. Prefer changes ranking.</p>
            <fieldset><legend>Proposed assignments</legend>
            ${check("data-independent","Keep active independently",row.independent)}
            ${groups.map(p=>check(`data-owner="${p.id}"`,p.name+(p.enabled?"":" · Disabled"),
                linked(projectedProfiles,id).some(g=>g.id===p.id))).join("")}
            </fieldset><p>Select several profiles to share this rule, or clear the previous link to move it.</p>`,
            button("resume","Back")+button("update","Update preview",`data-id="${id}" class="org-primary"`));
    }
    function updateRule(id) {
        const label = clean(find("[data-label]").value), terms = find("[data-terms]").value;
        const independent = find("[data-independent]").checked;
        if (!label || !splitFoodRestrictionTerms(terms).length) return message("Enter a label and matching terms.");
        if (!independent && !find("[data-owner]:checked")) return message("Choose a profile or keep the rule independent.");
        for (const input of all("[data-owner]")) {
            const p = groups.find(g=>g.id===input.dataset.owner);
            const before = p.checked ? p.members.has(id) : originals.get(p.id)?.rule_ids.includes(id);
            if (input.checked === Boolean(before)) continue;
            p.checked = true;
            p.candidates.add(id);
            if (input.checked) p.members.add(id);
            else p.members.delete(id);
        }
        edits.set(id,{label,terms,key:find("[data-category]").value,independent});
        review();
    }
    function submit() {
        const plan = project();
        updateApply(plan);
        if (find("[data-action=apply]").disabled) return;
        const next = {}, lists = {};
        for (const key of Object.keys(meta.rows)) {
            const records = plan.nextRows.filter(r=>r.key === key);
            next[key] = records.map(({label,terms})=>({label,terms}));
            lists[key] = records.map(({id,independent,origin,paused})=>({id,independent,origin,...(paused===undefined?{}:{paused})}));
        }
        close();
        const result={revision:meta.revision,profiles:plan.profiles,rows:lists};
        if (health) result.conditions=health.remap(merged);
        apply(next,result,plan.consent.map(p=>p.id),plan.changes);
    }
    const parent = el => groups?.find(p=>p.id===el.closest("[data-pid]")?.dataset.pid);
    dialog.oninput = event => {
        const el = event.target;
        if (!el.matches("[data-name]")) return;
        parent(el).name = el.value;
        el.closest("details").querySelector("summary span").textContent = clean(el.value) || "New profile";
        const plan = project();
        find(".org-impact").outerHTML = impact(plan);
        for (const row of all("[data-rid]"))
            row.querySelector("[data-next]").textContent = names(linked(plan.profiles,row.dataset.rid));
        updateApply(plan);
    };
    dialog.onchange = event => {
        const el = event.target, d = el.dataset, p = parent(el);
        if (el.matches("[data-scope],[data-pick],[data-option],[data-share]")) {
            if (el.matches("[data-scope]")) scope = el.value;
            if (d.pick) el.checked ? picks.add(d.pick) : picks.delete(d.pick);
            if (d.option) preferences[d.option] = el.checked;
            if (!el.matches("[data-share]")) find("[data-share]").checked = false;
            return updateScope();
        }
        if (el.matches("[data-impact],[data-approve]")) return updateApply(project());
        if (el.matches("[data-name],[data-extra]")) return;
        if (d.ind) {
            edits.set(d.ind,{...edits.get(d.ind),independent:el.checked});
        } else if (d.member) {
            if (el.checked) p.members.add(d.member);
            else p.members.delete(d.member);
            const row = getRule(d.member);
            if (!groups.some(g=>g.checked ? g.members.has(d.member) : originals.get(g.id)?.rule_ids.includes(d.member)))
                edits.set(row.id,{...edits.get(row.id),independent:true});
        } else if (el.matches("[data-kind]")) p.kind = el.value;
        else if (el.matches("[data-enabled]")) p.enabled = el.checked;
        else if (el.matches("[data-include]")) p.checked = el.checked;
        else return;
        const key = Object.keys(d)[0];
        review({focus:(p ? `[data-pid="${p.id}"] ` : "")+`[data-${key}="${d[key]}"]`});
    };
    let lastRequest;
    dialog.onclick = event => {
        const el = event.target.closest("[data-action]");
        if (!el) return;
        const {action:key,id} = el.dataset;
        const p = parent(el), note = notes?.[el.closest("[data-note]")?.dataset.note];
        switch (key) {
            case "cancel": return stop();
            case "setup": return setup();
            case "resume": return review();
            case "regenerate":
                lastRequest = approved;
                return page("<h3>Regenerate suggestions?</h3><p>A new analysis will replace this preview, including manual adjustments. Your editor draft stays unchanged. This may use your AI allowance.</p>",
                    button("resume","Back to review")+action("retry","Regenerate"));
            case "analyze":
                if (!find("[data-share]")?.checked) return;
                lastRequest = {candidates:rows.filter(inScope),config:{...preferences}};
                return analyze(lastRequest);
            case "retry": return analyze(lastRequest);
            case "apply": return submit();
            case "new": {
                const custom = makeGroup("","Dietary preference");
                custom.custom = true;
                return review({expand:custom.id});
            }
            case "remove":
                groups = groups.filter(g=>g!==p);
                return review();
            case "link": {
                const rid = el.closest("details").querySelector("[data-extra]").value;
                if (!rid) return message("Choose a rule to add.");
                p.checked = true;
                p.members.add(rid);
                p.candidates.add(rid);
                return review();
            }
            case "all":
            case "none":
                groups.forEach(g=>g.checked = key === "all");
                if (key === "none") { edits.clear(); merged.clear(); }
                return review({focus:`[data-action=${key}]`});
            case "expand":
            case "collapse":
                all("details").forEach(box=>box.open = key==="expand");
                return;
            case "impact":
                find(".org-impact").scrollIntoView({block:"start"});
                find(".org-impact h3").tabIndex = -1;
                return find(".org-impact h3").focus({preventScroll:true});
            case "rule": return editRule(id);
            case "update": return updateRule(id);
            case "merge":
                if (!note.duplicate) return;
                merged.set(note.r.id,note.other.id);
                if (note.r.independent) edits.set(note.other.id,{...edits.get(note.other.id),independent:true});
                return review();
            case "keep":
                edits.delete(note.r.id);
                groups.forEach(g=>{
                    if (originals.get(g.id)?.rule_ids.includes(note.r.id)) g.members.add(note.r.id);
                    else g.members.delete(note.r.id);
                });
                dismissed.add(note.key);
                return review();
            case "dismiss":
                dismissed.add(note.key);
                return review();
        }
    };
    dialog.showModal();
    setup();
}
