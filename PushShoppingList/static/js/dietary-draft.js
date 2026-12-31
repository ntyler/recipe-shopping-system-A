// One revision-scoped history for every view. Profile membership lives only in rule_ids.
// Keep exact text while typing. Materialize aligned category arrays only at a tool/API boundary.
function createDietaryDraft(data) {
    let {revision} = data.dietary;
    let checks = createDietaryChecks(data);
    const originalTerms = new Map();
    const signature = p=>JSON.stringify([p.name,p.kind,[...p.rule_ids].sort()]);
    function unpack(food, meta, approved = [], consent = {}, pinned = []) {
        const entries = {};
        for (const [key,rows] of Object.entries(meta.rows)) rows.forEach((row,i)=>{
            const {label,terms} = food[key][i];
            if (food===data.food_rules) originalTerms.set(row.id,terms);
            entries[row.id] = {id:row.id, independent:row.independent, origin:row.origin,
                key,label,terms:Array.isArray(terms)?terms.join(", "):terms,...(row.paused?{paused:true}:{})};
        });
        const profiles = meta.profiles;
        const permissions = {...consent};
        for (const p of profiles) if (approved.includes(p.id)) permissions[p.id] = signature(p);
        // Manual additions carry their order through history and tool previews only.
        // Tool results can remove rules or return them in category order.
        const conditions = (meta.conditions || []).map(c=>({...c,links:c.links.filter(l=>entries[l.rule_id])}));
        const decisions=Object.fromEntries(Object.entries(meta.link_decisions || {}).filter(([id])=>entries[id]));
        const notes=Object.fromEntries(Object.entries(meta.rule_notes || {}).filter(([id])=>entries[id]));
        return {entries,profiles,conditions,decisions,notes,consent:permissions,pinned:pinned.filter(id=>entries[id])};
    }
    let initial = unpack(data.food_rules,data.dietary);
    let history = createEditHistory(initial);
    const state = ()=>history.current;
    const indexProfiles = profiles=>new Map(profiles.map(p=>[p.id,p]));
    let original = indexProfiles(initial.profiles);
    const owners = (profiles,id)=>profiles.filter(p=>p.rule_ids.includes(id)).map(p=>p.id);
    const indexOwners = base=>new Map(Object.keys(base.entries).map(id=>[id,owners(base.profiles,id)]));
    let previous = indexOwners(initial);
    const equal = (a,b)=>a===b || JSON.stringify(a)===JSON.stringify(b);

    // The library and rules share a revision. Adopt only profile changes,
    // carrying local assignments and edits forward by stable ID.
    function refreshProfiles(fresh) {
        if (!fresh.personal.single || fresh.personal.single!==data.personal.single)
            throw new Error("Switch back to the same person to refresh dietary profiles.");
        if (fresh.dietary.revision===revision) return false;
        const latest=unpack(fresh.food_rules,fresh.dietary);
        function conflict() {
            throw new Error("Other rule edits conflict with this draft. Your edits are still here. Review them before reloading.");
        }
        if (!equal(data.food_rules,fresh.food_rules) ||
            ["conditions","decisions","notes"].some(key=>!equal(initial[key],latest[key]))) conflict();
        const saved=indexProfiles(latest.profiles);
        const changedRows=[];
        for (const [id,old] of Object.entries(initial.entries)) {
            const row=latest.entries[id];
            if (!row || row.origin!==old.origin || row.key!==old.key || row.label!==old.label || row.terms!==old.terms) conflict();
            // Removing a last profile can make a rule independent and pause it.
            if (!equal(row,old)) changedRows.push(row);
        }
        function mergeProfiles(profiles) {
            const local=indexProfiles(profiles);
            const merged=[];
            for (const p of latest.profiles) {
                const old=original.get(p.id), edit=local.get(p.id);
                if (!old || equal(edit,old)) { merged.push(p); continue; }
                if (!edit) {
                    if (!equal(old,p)) conflict();
                    continue;
                }
                const next={...p};
                for (const key of ["name","enabled","kind"]) if (edit[key]!==old[key]) {
                    if (p[key]!==old[key] && p[key]!==edit[key]) conflict();
                    next[key]=edit[key];
                }
                next.rule_ids=p.rule_ids.filter(id=>!old.rule_ids.includes(id) || edit.rule_ids.includes(id))
                    .concat(edit.rule_ids.filter(id=>!old.rule_ids.includes(id) && !p.rule_ids.includes(id)));
                merged.push(next);
            }
            for (const p of profiles) {
                if (!original.has(p.id)) merged.push(p);
                else if (!saved.has(p.id) && !equal(p,original.get(p.id))) conflict();
            }
            return merged;
        }
        history.remap(patch=>{
            const next={...patch};
            if (patch.profiles) next.profiles=mergeProfiles(patch.profiles);
            if (patch.entries && changedRows.length) {
                next.entries={...patch.entries};
                for (const row of changedRows) {
                    const old=initial.entries[row.id], local=patch.entries[row.id];
                    if (!local) continue;
                    if (old.independent!==local.independent || old.paused!==local.paused) conflict();
                    next.entries[row.id]={...local,independent:row.independent};
                    if (row.paused) next.entries[row.id].paused=true;
                    else delete next.entries[row.id].paused;
                }
            }
            return next;
        });
        initial=latest;
        original=saved;
        previous=indexOwners(initial);
        revision=fresh.dietary.revision;
        checks=createDietaryChecks({...data,dietary:fresh.dietary});
        return true;
    }

    function summary() {
        const {entries,profiles} = state();
        const changes = new Set();
        let invalid = false;
        for (const row of Object.values(entries)) {
            if (!equal(row,initial.entries[row.id]) || state().notes[row.id]!==initial.notes[row.id] ||
                (profiles!==initial.profiles && !equal(previous.get(row.id),owners(profiles,row.id)))) changes.add(row.id);
            if (!row.label.trim() || !splitFoodRestrictionTerms(row.terms).length) invalid = true;
        }
        for (const id of Object.keys(initial.entries)) if (!entries[id]) changes.add(id);
        const profileCount = profiles.filter(p=>{
            const old = original.get(p.id);
            return !old || old.name!==p.name || old.kind!==p.kind || old.enabled!==p.enabled;
        }).length + initial.profiles.filter(p=>!profiles.some(n=>n.id===p.id)).length;
        const conditionCount = state().conditions.filter(c=>!equal(c,initial.conditions.find(old=>old.id===c.id))).length
            + initial.conditions.filter(c=>!state().conditions.some(current=>current.id===c.id)).length;
        const decisionsChanged=!equal(state().decisions,initial.decisions);
        return {changes,count:changes.size+profileCount+conditionCount+Number(decisionsChanged),invalid};
    }
    function setConditions(conditions,label,additions=[],decisions=state().decisions,profiles=state().profiles) {
        if (!additions.length && equal(conditions,state().conditions) && equal(decisions,state().decisions) && equal(profiles,state().profiles)) return;
        const entries={...state().entries};
        for (const row of additions) entries[row.id]=row;
        const added=additions.filter(r=>!state().entries[r.id]);
        history.record({...state(),conditions,entries,decisions,profiles,pinned:[...added.map(r=>r.id),...state().pinned]},label);
    }
    function links(id, selection) {
        return state().profiles.map(p=>{
            if (selection.includes(p.id)===p.rule_ids.includes(id)) return p;
            const rule_ids = selection.includes(p.id) ? [...p.rule_ids,id] : p.rule_ids.filter(r=>r!==id);
            return {...p,rule_ids};
        });
    }
    function add(key, profile, condition) {
        const id = Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,"0")).join("");
        const row = {id,origin:"manual",label:"",terms:"",key,independent:!profile};
        history.record({...state(),entries:{...state().entries,[id]:row},pinned:[id,...state().pinned],
            conditions:state().conditions.map(c=>c.id===condition ? {...c,links:[...c.links,healthRuleLink(id)]} : c),
            profiles:profile ? links(id,[profile]) : state().profiles},"Add rule");
        return id;
    }
    function edit(id, patch, group, selection) {
        const {entries,profiles} = state();
        const row = {...entries[id],...patch};
        if (row.paused===false) delete row.paused;
        const next = selection ? links(id,selection) : profiles;
        if (!row.independent && !next.some(p=>p.rule_ids.includes(id))) return false;
        if (!equal(entries[id],row) || !equal(profiles,next)) {
            const decisions={...state().decisions};
            if (["terms","key","label"].some(key=>row[key]!==entries[id][key])) delete decisions[id];
            history.record({...state(),entries:{...entries,[id]:row},profiles:next,decisions},"Edit rule",group);
        }
        return true;
    }
    function remove(id) {
        const entries = {...state().entries};
        delete entries[id];
        const conditions = state().conditions.map(c=>({...c,links:c.links.filter(l=>l.rule_id!==id)}));
        const decisions={...state().decisions};
        delete decisions[id];
        const notes={...state().notes};
        delete notes[id];
        history.record({...state(),entries,conditions,decisions,notes,profiles:links(id,[]),pinned:state().pinned.filter(rid=>rid!==id)},"Delete rule");
    }
    function applyReason(id,text,conditions,decisions) {
        const previous=state(), notes={...previous.notes};
        if (text) notes[id]=text;
        else delete notes[id];
        if (previous.notes[id]===notes[id] && equal(previous.conditions,conditions) && equal(previous.decisions,decisions)) return;
        history.record({...previous,notes,conditions,decisions},"Edit reason");
    }
    function applyRule(row,selection,conditions,decisions) {
        if (!row.independent && !selection.length) throw new Error("Choose a profile or select Independent.");
        const original=state().entries[row.id];
        setConditions(conditions,original?"Edit rule":"Add rule",equal(original,row)?[]:[row],decisions,links(row.id,selection));
    }
    function snapshot(raw = false, source = state()) {
        const empty = ()=>Object.fromEntries(["require","avoid","review","prefer"].map(k=>[k,[]]));
        const food_rules = empty(), rows = empty();
        const {entries,profiles} = source;
        for (const {id,origin,label,terms,key,independent,paused} of Object.values(entries)) {
            food_rules[key].push(raw ? {label,terms} : {label:label.trim(),
                terms:initial.entries[id]?.terms===terms ? originalTerms.get(id) : splitFoodRestrictionTerms(terms)});
            const meta = {id,independent,origin};
            // Send an explicit false when resuming an already saved rule.
            if (paused || initial.entries[id]?.paused) meta.paused=!!paused;
            rows[key].push(meta);
        }
        const dietary = {revision,rows,profiles,conditions:source.conditions};
        if (!raw && (Object.keys(source.notes).length || Object.keys(initial.notes).length)) dietary.rule_notes=source.notes;
        if (Object.keys(source.decisions).length || Object.keys(initial.decisions).length) dietary.link_decisions=source.decisions;
        return {food_rules,dietary:raw ? structuredClone(dietary) : dietary};
    }
    function apply(food,meta,approved,label) {
        const next = unpack(food,{conditions:state().conditions,...meta,link_decisions:state().decisions,rule_notes:state().notes},approved,state().consent,state().pinned);
        if (!equal(state(),next)) history.record(next,label);
    }
    function confirmations(body) {
        const sensitive = body.dietary.profiles.filter(p=>{
            const old = original.get(p.id);
            return checks.health(p.kind,p.name) && (old?.name!==p.name || old.kind!==p.kind ||
                p.rule_ids.some(id=>!old.rule_ids.includes(id)));
        });
        return {
            consent:sensitive.map(p=>p.id),
            decisions:!equal(state().decisions,initial.decisions),
            notes:Object.keys(state().entries).some(id=>state().notes[id]!==initial.notes[id]),
            conditions:body.dietary.conditions.filter(c=>{
                const old = initial.conditions.find(item=>item.id===c.id);
                return !old || ["name","kind","description","master_id","library_version"].some(k=>old[k]!==c[k]) ||
                    c.links.some(link=>!old.links.some(item=>equal(link,item)));
            }),
            pending:sensitive.filter(p=>state().consent[p.id]!==signature(p)),
            eligibility:checks.eligibilityChecks(body.food_rules,body.dietary)
        };
    }
    return {get revision(){return revision;},get initial(){return initial;},refreshProfiles,
        state,summary,add,edit,remove,snapshot,apply,applyRule,applyReason,confirmations,setConditions,
        get history(){return history;}, reset(){history=createEditHistory(initial);}};
}

// Plan against one immutable revision. A rule can appear in multiple groups but only
// contributes one transition. No preview or cancelled operation writes to history.
function planFoodRuleBatch(draft, rules, command) {
    const before = draft.state(), revision = draft.revision;
    const {action,mode,targets = [],preserve = [],newProfile} = command;
    const next = {...before};
    const changed = [], unchanged = [], skipped = [], independent = [];
    const removed = new Set();
    const memberships = new Map();
    const profiles = newProfile ? [...before.profiles,newProfile] : before.profiles;
    const requested = new Set(targets);
    const include = (id,was) => mode==="replace" ? requested.has(id) || (preserve.includes(id) && was) :
        requested.has(id) ? mode==="add" : was;
    for (const r of rules) {
        const id = r.id, entry = before.entries[id];
        const row = {...entry};
        const skip = reason => skipped.push({r,reason});
        let owners = r.owners;
        if (action==="delete") {
            removed.add(id);
        } else if (!r.label.trim() || !r.terms.length) {
            skip("Finish the name and matching terms first.");
            continue;
        } else if (action==="activate") {
            if (!r.active) {
                delete row.paused;
                if (!r.independent && !owners.some(p=>p.enabled)) {
                    independent.push(r);
                    row.independent = true;
                }
            }
        } else if (action==="deactivate") {
            if (r.active) row.paused = true;
        } else if (action==="profiles") {
            owners = profiles.filter(p=>include(p.id,p.rule_ids.includes(id)));
            if (owners.length!==r.owners.length || owners.some(p=>!r.owners.some(old=>old.id===p.id)))
                memberships.set(id,new Set(owners.map(p=>p.id)));
        } else if (action==="behavior") {
            if (mode!=="keep") row.independent = mode==="independent";
        } else if (action==="type") {
            if (row.key!==mode && before.conditions.some(c=>c.links.some(l=>l.rule_id===id && l.ticket))) {
                skip("Review pending evidence in the rule editor first.");
                continue;
            }
            row.key = mode;
        } else if (action==="conditions") {
            const affected = before.conditions.filter(c=>!c.archived && requested.has(c.id) &&
                c.links.some(l=>l.rule_id===id)!==(mode==="add"));
            if (affected.length) memberships.set(id,new Set(affected.map(c=>c.id)));
        }
        if (!row.independent && !owners.length && !removed.has(id)) {
            memberships.delete(id);
            skip("Assign a profile or make this rule independent first.");
            continue;
        }
        if (!removed.has(id) && !memberships.has(id) && row.key===entry.key &&
            row.independent===entry.independent && row.paused===entry.paused) {
            unchanged.push(r);
            continue;
        }
        changed.push(r);
        if (action!=="profiles" && action!=="conditions") {
            if (next.entries===before.entries) next.entries = {...before.entries};
            if (removed.has(id)) delete next.entries[id];
            else next.entries[id] = row;
        }
    }
    const ids = new Set(changed.map(r=>r.id));
    if (ids.size && (action==="profiles" || removed.size)) {
        next.profiles = profiles.map(p=>{
            const rule_ids = new Set(p.rule_ids);
            for (const id of ids) {
                if (memberships.get(id)?.has(p.id)) rule_ids.add(id);
                else rule_ids.delete(id);
            }
            return {...p,rule_ids:[...rule_ids]};
        });
    }
    if (ids.size && (action==="conditions" || removed.size)) {
        next.conditions = before.conditions.map(c=>{
            const affected = new Set([...ids].filter(id=>removed.has(id) || memberships.get(id)?.has(c.id)));
            if (!affected.size) return c;
            const links = mode==="add" ? [...c.links,...Array.from(affected,id=>healthRuleLink(id))] :
                c.links.filter(l=>!affected.has(l.rule_id));
            return {...c,links};
        });
    }
    if (removed.size) {
        next.pinned = before.pinned.filter(id=>!removed.has(id));
        next.notes = {...before.notes};
        for (const id of removed) delete next.notes[id];
    }
    if (action==="type" || removed.size || (action==="conditions" && mode==="add")) {
        next.decisions = {...before.decisions};
        for (const id of ids) delete next.decisions[id];
    }
    function apply(label) {
        if (!ids.size || draft.state()!==before || revision!==draft.revision) return false;
        return !!draft.history.record(next,label);
    }
    return {changed,unchanged,skipped,independent,next,apply};
}
