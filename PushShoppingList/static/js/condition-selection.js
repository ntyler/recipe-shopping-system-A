// Personal health conditions are context for existing rules. Never change rule activation here.
function planConditionEdits(conditions,selected,op) {
    const changes=[], skipped=[], unchanged=[];
    const wanted=new Set(op.rule_ids), preserve=new Set(op.preserve);
    const next=conditions.flatMap(c=>{
        if (!selected.has(c.id)) return [c];
        let after=c, added=[], removed=[];
        if (op.action==="remove") {
            after=null;
            removed=c.links;
        } else if (op.action==="assign") {
            if (c.archived && op.mode!=="remove") {
                skipped.push(c);
                return [c];
            }
            const linked=new Set(c.links.map(l=>l.rule_id));
            const keep=id=>op.mode==="add" || (op.mode==="remove" ? !wanted.has(id) : wanted.has(id) || preserve.has(id));
            removed=c.links.filter(l=>!keep(l.rule_id));
            if (op.mode!=="remove") added=[...wanted].filter(id=>!linked.has(id)).map(id=>healthRuleLink(id));
            // Keep full saved link objects, including signed matches and their supporting passages.
            if (added.length || removed.length) after={...c,links:[...c.links.filter(l=>keep(l.rule_id)),...added]};
        } else if (c.archived!==(op.action==="deactivate")) after={...c,archived:!c.archived};
        if (after===c) unchanged.push(c);
        else changes.push({c,after,added,removed});
        return after?[after]:[];
    });
    return {next,changes,skipped,unchanged};
}

function createConditionSelection({health,draft,rules,person,plural,...options}) {
    const esc=escapeHtml;
    const {insights,choices}=health;
    const names=items=>items.map(c=>esc(c.name)).join(", ");
    const status=c=>c.archived?"Archived":"Active";
    const updates=c=>choices.master(c) && choices.update(c);
    const state=()=>{
        const token=draft.state(), rows=rules();
        return {token,profiles:health.hidden?[]:token.conditions.map(c=>({...c,
            enabled:!c.archived,rule_ids:c.links.map(l=>l.rule_id)})),
            masked:()=>health.hidden,rules:rows,active:new Set(rows.filter(r=>r.active).map(r=>r.id))};
    };

    function conditionActions({button,dialog,show,chosen,selected,assign,labels,ruleName,model,current,apply}) {
        const linked=(c,r)=>insights.facts(r).related.find(item=>item.c.id===c.id);
        const unverified=(c,r)=>!linked(c,r)?.verified;
        const missing=(c,r)=>{
            const item=linked(c,r);
            if (item?.verified || item?.l.reference || item?.l.match?.citations?.length) return false;
            const source=insights.sources(r,c);
            return source.state==="none" && !source.references.length;
        };
        const owners=r=>r.owners.filter(c=>selected.has(c.id));
        const edit=r=>button("rule-"+r.id,"Open rule");
        const describe=r=>`${ruleName(r)} · ${r.paused?"Paused":r.active?"Active":"Inactive"}
            <div>${names(owners(r))}</div>`;
        function suggestions(rules) {
            const index=new Map();
            for (const r of rules.values()) for (const {row,rec} of insights.facts(r).possible) {
                if (!index.has(row.id)) index.set(row.id,new Map());
                index.get(row.id).set(r.id,{r,rec});
            }
            return c=>!c.archived && index.get(choices.master(c)?.id);
        }
        function menu({smart,model,match,choice,all,filtered,visible}) {
            if (smart) {
                const pending=suggestions(model.rules);
                show("Smart selection",`<p>Add matching conditions from the filtered results.</p>
                    <div class="fr-choices">
                    ${match("Active",c=>!c.archived)}${match("Archived",c=>c.archived)}
                    ${[...new Set(model.profiles.map(c=>c.kind))].map(kind=>match(kind,c=>c.kind===kind)).join("")}
                    ${match("Custom conditions",c=>!c.master_id)}${match("Linked to library",c=>!!c.master_id)}
                    ${match("No rules",(_,rs)=>!rs.length)}${match("Linked rules",(_,rs)=>rs.length)}
                    ${match("Shared rules",(_,rs)=>rs.some(r=>r.owners.length>1))}
                    ${match("Missing evidence",(c,rs)=>rs.some(r=>missing(c,r)))}
                    ${match("Unverified links",(c,rs)=>rs.some(r=>unverified(c,r)))}
                    ${match("Pending suggestions",c=>pending(c)?.size)}
                    ${match("Library updates",updates)}
                    ${match("Potential conflicts",(_,rs)=>rs.some(r=>r.issues.length))}
                    </div>`,button("more","Back"));
                return;
            }
            const none=!selected.size;
            show("Condition actions",`<div class="fr-choices">
                ${button("assign",labels.assign,none)}${button("unlink","Remove food rule links",none)}
                ${button("compare",labels.compare,selected.size<2)}${button("suggestions","Review suggested links",none)}
                ${button("missing","Review missing evidence",none)}${button("updates","Review available library updates",none)}
                ${button("deactivate",labels.deactivate,none)}${button("activate",labels.activate,none)}</div>
                <hr><div class="fr-choices">${choice("Select all",all)}${choice("Select visible",visible)}
                ${choice("Select filtered",filtered)}${button("smart","Smart selection")}
                ${button("clear","Clear selection",none)}</div><hr>
                ${button("remove",labels.remove,none,"fr-danger")}`);
        }

        function compare(tab="overview") {
            const {rules,pairs}=model(), rows=[...rules.values()].filter(r=>owners(r).length);
            const tabs={overview:"Overview",shared:"Shared rules",unique:"Unique rules",issues:"Potential conflicts"};
            const summary=chosen().map(c=>{
                const rs=c.rule_ids.map(id=>rules.get(id)), active=rs.filter(r=>r.active).length;
                const unknown=rs.filter(r=>unverified(c,r)).length;
                return `<li><b>${esc(c.name)}</b> · ${esc(c.kind)} · ${status(c)}
                    <div>${rs.length} total · ${active} active · ${rs.length-active} inactive</div>
                    <div>${rs.length-unknown} verified · ${unknown} unverified · ${rs.filter(r=>missing(c,r)).length} missing evidence</div>
                    ${updates(c)?"Library update available":""}</li>`;
            });
            let content;
            if (tab==="overview") content=summary;
            else if (tab==="issues") {
                content=[...pairs.values()].filter(({a,b})=>owners(a).length && owners(b).length)
                    .map(({reason,a,b,active})=>`<li><strong>${esc(reason)} · ${active?"Both active":"Not both active"}</strong>
                        <div>${describe(a)}${edit(a)}</div><div>${describe(b)}${edit(b)}</div></li>`);
                for (const r of rows) {
                    const check=owners(r).filter(c=>unverified(c,r));
                    if (check.length) content.push(`<li>${ruleName(r)}<div>Unverified links · ${names(check)}</div>
                        ${check.some(c=>missing(c,r))?"Missing evidence · ":""}${edit(r)}</li>`);
                }
            } else content=rows.filter(r=>(owners(r).length>1)===(tab==="shared"))
                .map(r=>`<li>${describe(r)}${edit(r)}</li>`);
            show(labels.compare,`<p>${selected.size} conditions · ${rows.length} distinct rules</p>
                <div class="fr-choices ps-tabs">${Object.entries(tabs).map(([k,v])=>
                    button("tab-"+k,v,false,k===tab?"fr-primary":"")).join("")}</div>
                ${tab==="issues"?"<p>Review similar wording, contradictory rules and evidence gaps. These flags are for review only.</p>":""}
                <ul>${content.join("") || "<li>No matches across these conditions.</li>"}</ul>`,button("close","Done"));
        }

        function inspect(cmd) {
            const {rules}=model();
            const pending=cmd==="suggestions" && suggestions(rules);
            const title={suggestions:"Suggested links",missing:"Missing evidence",updates:"Available library updates"}[cmd];
            const sections=chosen().map(c=>{
                let items=[];
                if (cmd==="suggestions" && pending(c)) {
                    items=[...pending(c).values()].map(({r,rec})=>`<li>${ruleName(r)} · Possible match for ${esc(rec.name)}
                        <p>${esc(rec.explanation || "")}</p>${edit(r)}</li>`);
                } else if (cmd==="missing") {
                    items=c.rule_ids.map(id=>rules.get(id)).filter(r=>unverified(c,r)).map(r=>
                        `<li>${ruleName(r)}${insights.sourceContent(c,insights.sources(r,c))}${edit(r)}</li>`);
                } else if (cmd==="updates" && updates(c)) {
                    const row=choices.master(c);
                    items=[`<li>Saved version · ${esc(c.library_version || "Unversioned")}<br>Published version · ${esc(row.library_version)}</li>`,
                        ...(row.restrictions || []).map(rec=>`<li>${esc(rec.type)} · ${esc(rec.name)}
                            <p>${esc(rec.explanation || "")}</p></li>`)];
                }
                return items.length?`<h3>${esc(c.name)}</h3><ul>${items.join("")}</ul>`:"";
            }).join("");
            show(title,`<p>${cmd==="updates"?"Use Review library recommendations on each condition to choose updates.":
                cmd==="suggestions"?"Review existing suggestions. Use Open rule to confirm a link individually.":
                "Check unverified links and missing references."} No changes are applied automatically.</p>
                ${sections || "<p>No matching records for the selected conditions.</p>"}`,button("more","Back")+button("close","Done"));
        }

        function review(op) {
            const {rules}=model();
            const {next,changes,skipped,unchanged}=planConditionEdits(draft.state().conditions,selected,op);
            const deleting=op.action==="remove", adding=changes.some(x=>x.added.length);
            const removing=changes.some(x=>x.removed.length);
            const title=op.mode==="remove"?"Remove food rule links":labels[op.action];
            const remaining=new Map();
            for (const c of next) for (const {rule_id} of c.links) {
                if (!remaining.has(rule_id)) remaining.set(rule_id,[]);
                remaining.get(rule_id).push(c);
            }
            const impact=(c,list,add)=>list.map(link=>{
                const r=rules.get(link.rule_id), after=remaining.get(r.id) || [];
                const others=(add?after:r.owners).filter(o=>o.id!==c.id);
                const evidence=[link.source,link.reason,link.reference,link.library?.name,
                    link.match?.citations?.length?"Saved citations":"",unverified(c,r)?"Unverified":"Verified"].filter(Boolean);
                return `<li>${add?"Add":"Unlink"} · ${ruleName(r)}
                    <div>${others.length?"Shared with "+names(others):"Exclusive to this condition"}</div>
                    <div>Condition links · ${r.owners.length} → ${after.length}</div>
                    ${add?"Manual link":`<div>Link details removed · ${evidence.map(esc).join(" · ")}</div>`}</li>`;
            }).join("");
            const hidden=chosen().filter(c=>!options.pane.querySelector(`[data-condition-row="${c.id}"]:not([hidden])`)).length;
            show("Review changes",`<p><b>${title}</b> · ${esc(person())}</p>
                <p>${changes.length} changed · ${unchanged.length} unchanged · ${skipped.length} skipped${hidden?" · "+hidden+" hidden":""}</p>
                ${changes.map(({c,after,added,removed})=>`<h3>${esc(c.name)}</h3>
                    <div>${status(c)} · ${plural(c.links.length,"link")} → ${after?status(after)+" · "+plural(after.links.length,"link"):"Removed"}</div>
                    ${added.length || removed.length?`<ul>${impact(c,added,true)}${impact(c,removed,false)}</ul>`:
                        c.links.length?"Links and evidence retained.":"No linked rules."}`).join("")}
                ${unchanged.length?`<p>Already matches · ${names(unchanged)}</p>`:""}
                ${skipped.length?`<p>Restore archived conditions before adding or replacing links · ${names(skipped)}</p>`:""}
                <p>Only private condition records change. Food rules, dietary profiles, product eligibility and other people’s settings stay the same.</p>
                ${adding?'<label class="fr-choice"><input type="checkbox" required> I confirm the new manual links.</label>':""}
                ${removing || deleting?`<label class="fr-choice"><input type="checkbox" required>
                    I confirm removal of ${deleting?"these conditions and their":"the listed"} links and associated evidence.</label>`:""}
                <p>Use Save Changes to keep this draft.</p><p role="alert"></p>`,
                button("close","Cancel")+button("apply",deleting?"Remove from draft":"Apply to draft",true,deleting?"fr-danger":"fr-primary"));
            const submit=dialog.querySelector("[data-ps=apply]");
            const update=()=>submit.disabled=!changes.length || !!dialog.querySelector("input:required:not(:checked)");
            for (const box of dialog.querySelectorAll("input")) box.onchange=update;
            update();
            submit.onclick=()=>{
                if (submit.disabled) return;
                submit.disabled=true;
                if (!current()) {
                    dialog.querySelector("[role=alert]").textContent="The draft changed. Close and review your selection again.";
                    return;
                }
                apply(next,title+" ("+changes.length+")");
            };
        }
        function action(cmd) {
            if (cmd==="compare") return compare();
            if (cmd.startsWith("tab-")) return compare(cmd.slice(4));
            if (cmd==="assign" || cmd==="unlink") return assign(cmd==="unlink"?"remove":"add");
            if (["suggestions","missing","updates"].includes(cmd)) return inspect(cmd);
            if (cmd==="manage") {
                const n=chosen().filter(c=>c.archived).length;
                return show(labels.manage,`<p>${selected.size-n} active · ${n} archived</p>
                    <div class="fr-choices">${button("deactivate",labels.deactivate)}${button("activate",labels.activate)}</div>`);
            }
            if (["activate","deactivate","remove"].includes(cmd)) review({action:cmd});
        }
        return {menu,action,review};
    }

    return DietaryProfileSelection.attach({...options,state,conditionActions});
}
