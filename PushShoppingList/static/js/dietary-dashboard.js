// The server determines active IDs. Never count a shared rule once per profile.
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

    // Index terms once per saved revision. Only compare plausible overlaps,
    // including "free from" claims, using the same logic as the rules editor.
    const index = new Map(), exact = new Map();
    let conflicts = 0, duplicates = 0;
    for (const r of rules) {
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
    const independentHelp = "Independent rules remain active regardless of whether their associated dietary profiles are enabled or disabled.";
    const esc = escapeHtml, attr = escapeAttribute;
    const chevron = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m9 5 7 7-7 7"/></svg>';
    const dots = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v.1M12 12v.1M12 19v.1"/></svg>';
    const plural = (n, noun) => n+" "+noun+(n === 1 ? "" : "s");

    // Only the view preference is persisted. Filters and disclosure state survive
    // a lazy refresh in the same page, without storing dietary data on disk.
    let view = "table", tableDraft;
    try {
        const saved = localStorage.getItem("pantry.foodRuleView");
        if (["profiles","types"].includes(saved)) view = saved;
    } catch {}
    const filters = {search:"", profile:"", type:"", status:""};
    const expanded = new Set(), details = new Set(), searchClosed = new Set();
    let listeners, showFilters = false;
    function mount() {
        listeners?.abort();
        const root = document.querySelector("#rulesCard .dp-private");
        if (!root) return;
        listeners = new AbortController();
        const {signal} = listeners;
        const find = selector => root.querySelector(selector);
        const data = JSON.parse(document.getElementById("rulesEditorData").textContent);
        const {profiles,rules,byId,conflicts,duplicates} = dietaryDashboardModel(data);
        const list = find(".fd-list"), menu = find(".fd-menu"), filterToggle = find("[data-show-filters]");
        const inputs = [...root.querySelectorAll("[data-filter]")];
        const active = rules.filter(r=>r.active);
        const enabled = profiles.filter(p=>p.enabled);
        const profileMap = new Map(profiles.map(p=>[p.id,p]));
        if (tableDraft?.revision !== data.dietary.revision) tableDraft = {revision:data.dietary.revision};
        const table = createDietaryRuleTable({
            root, list, data, rules, titles, more, render, placePopover, signal, draft:tableDraft
        });
        const categories = Object.keys(titles);
        const statuses = {
            active:r=>r.active, inactive:r=>!r.active, independent:r=>r.independent,
            assigned:r=>r.owners.length, unassigned:r=>!r.owners.length,
            conflict:r=>r.conflict.length, duplicate:r=>r.duplicate.length
        };
        for (const r of rules) {
            r.search = [r.label,titles[r.key],...r.terms,...r.owners.map(p=>p.name)].join(" ").toLowerCase();
        }
        if (filters.profile !== "enabled" && !profileMap.has(filters.profile)) filters.profile = "";
        const metrics = [
            ["profiles",enabled.length,"Active profiles","Enabled profiles, including profiles with no rules."],
            ["active",active.length,"Active rules","Each active rule counts once, even when shared."],
            ...categories.map(k=>[k,active.filter(r=>r.key===k).length,titles[k],"Active rules only. "+effects[k]]),
            ["independent",rules.filter(statuses.independent).length,"Independent",independentHelp],
            ["conflict",conflicts,"Conflicts","Pairs of active rules with potentially contradictory matching terms."]
        ];
        find(".fd-stats").innerHTML = metrics.map(([key,total,label,help])=>
            `<button type="button" data-metric="${key}" title="${attr(help)}" aria-description="${attr(help)}">
                <b data-category="${key}" class="${key==="conflict" && total ? "fd-warn" : ""}">${total}</b>${label}</button>`).join("");
        const alerts = find(".fd-alerts");
        if (conflicts || duplicates) {
            alerts.hidden = false;
            alerts.innerHTML = [[conflicts,"conflict","potential conflict"],[duplicates,"duplicate","possible duplicate"]]
                .filter(([n])=>n).map(([n,key,label])=>`<span>${plural(n,label)}
                <button type="button" data-review="${key}" aria-label="Review ${label}s">Review</button></span>`).join("");
        }

        function badge(kind,text,help) {
            return `<button type="button" class="dp-tag" data-dp-tip="${kind}" aria-description="${attr(help)}">${esc(text)}</button>`;
        }
        function guidance(p) {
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
                </details></div>`;
        }
        function more(id, label) {
            return `<button type="button" id="more-${id}" class="fd-more" aria-label="Actions for ${attr(label)}"
                aria-expanded="false" aria-haspopup="menu">${dots}</button>`;
        }
        function ruleRow(r, group) {
            const id = group+"-"+r.id;
            const open = details.has(id);
            const terms = r.terms.join(", ") || "No matching terms configured";
            const status = !r.active ? "Inactive" : profileMap.get(group)?.enabled === false ? "Active" : "";
            return `<div class="fd-rule" data-rid="${r.id}">
                <div class="fd-line">
                    <button type="button" class="fd-disclose" aria-expanded="${open}" aria-controls="detail-${id}"
                            aria-labelledby="label-${id} category-${id}" aria-describedby="terms-${id}">
                        ${chevron}
                        <span class="fd-name" id="label-${id}">
                            <span>${esc(r.label)}</span>
                            ${status ? `<small>${status}</small>` : ""}
                            ${r.conflict.length ? '<b class="fd-warn">Conflict</b>' : ""}
                            ${r.duplicate.length ? '<b class="fd-warn">Possible duplicate</b>' : ""}</span>
                        <b id="category-${id}" data-category="${r.key}">${titles[r.key]}</b>
                        <small class="fd-terms" id="terms-${id}">${esc(terms)}</small>
                    </button>${more(id,r.label)}
                </div>
                <div id="detail-${id}" ${open?"":"hidden"}>${open?ruleDetails(r):""}</div>
            </div>`;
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
            const info = g.p ? `<div class="fd-meta">${esc(g.p.kind)} · ${plural(g.total,"linked rule")}</div>` :
                g.key==="independent" ? `<div class="fd-meta">${independentHelp}</div>` : "";
            return info+(g.items.map(r=>ruleRow(r,g.key)).join("") ||
                `<div class="fd-meta">${g.p ? "No rules assigned." : "No "+g.name.toLowerCase()+" rules."}</div>`);
        }
        function groupRow(g) {
            const open = isOpen(g.key);
            const running = g.items.filter(r=>r.active).length;
            const status = g.p ? (g.p.enabled ? "Active":"Disabled") :
                (g.key==="independent" ? "Always active" : running+" active");
            const hasConflict = g.items.some(r=>r.conflict.length);
            const count = g.items.length===g.total ? g.total : g.items.length+" of "+g.total;
            return `<div class="fd-group" data-group="${g.key}">
                <div class="fd-line">
                    <button type="button" class="fd-disclose" aria-expanded="${open}" aria-controls="members-${g.key}">
                        <span class="fd-name">${chevron}<span>${esc(g.name)}${hasConflict?' <small class="fd-warn">Conflict</small>':""}</span></span>
                        <span class="fd-state" data-on="${g.p?g.p.enabled:running>0}">${status}</span>
                        <span class="fd-number">${count}<span> ${g.total===1?"rule":"rules"}</span></span>
                        <span class="fd-breakdown">${view==="profiles" ? breakdown(g.items) : effects[g.key]}</span>
                    </button>
                    ${view==="profiles" ? more(g.key,g.name) : ""}
                </div>
                <div id="members-${g.key}" ${open?"":"hidden"}>${open?members(g):""}</div>
            </div>`;
        }

        function render() {
            closeMenu();
            const {profile,type,status} = filters;
            const query = filters.search.trim().toLowerCase();
            const matchProfile = p=>!profile || (profile==="enabled" ? p.enabled : profile===p.id);
            const matches = r=>(!type || type===r.key) && (!status || statuses[status](r))
                && (!query || r.search.includes(query)) && (!profile || r.owners.some(matchProfile));
            const filtered = (view==="table" ? table.rows() : rules).filter(matches);
            const ids = new Set(filtered.map(r=>r.id));
            const filtering = Boolean(profile || type || status || query);
            groups = new Map();
            function add(key,name,all,p) {
                const items = all.filter(r=>ids.has(r.id));
                if (filtering && !items.length && !(p && !status && !type && p.name.toLowerCase().includes(query))) return;
                groups.set(key,{key,name,p,items,total:all.length});
            }
            if (view==="profiles") {
                for (const p of profiles.filter(matchProfile)) add(p.id,p.name,p.rule_ids.map(id=>byId.get(id)),p);
                if (!profile && rules.some(statuses.independent))
                    add("independent","Independent Rules",rules.filter(statuses.independent));
            } else if (view==="types") {
                for (const key of categories) add(key,titles[key],rules.filter(r=>r.key===key));
            }
            for (const input of inputs) if (input.value!==filters[input.dataset.filter]) input.value=filters[input.dataset.filter];
            const applied = [profile,type,status].filter(Boolean).length;
            filterToggle.textContent = applied ? "Filters ("+applied+")" : "Filters";
            filterToggle.setAttribute("aria-expanded",String(showFilters));
            for (const button of root.querySelectorAll("[data-profile-view]"))
                button.setAttribute("aria-pressed",String(button.dataset.profileView===view));
            for (const button of root.querySelectorAll("[data-expand]")) button.disabled=!groups.size;
            find("[data-group-actions]").hidden = view==="table";
            find("[data-clear]").disabled = !filtering;
            find(".fd-result").textContent = filtering && filtered.length ? plural(filtered.length,"matching rule")+" of "+rules.length : "";
            if (view==="table") return table.draw(filtered,filtering);
            find(".fd-draft").hidden = true;
            list.className = "fd-list "+(view==="profiles"?"dp-by-profile":"dp-by-type");
            if (!groups.size) {
                list.innerHTML = `<div class="fd-empty">${filtering ? "No matching restrictions. Try another search or clear your filters." :
                    "No food restriction rules yet. Choose Edit Rules to add your first rule."}</div>`;
                return;
            }
            list.innerHTML = `<div class="fd-columns" aria-hidden="true">
                <span>${view==="profiles"?"Profile":"Rule type"}</span><span>Status</span><span>Rules</span>
                <span>${view==="profiles"?"Breakdown":"Shopping impact"}</span></div>`+
                [...groups.values()].map(groupRow).join("");
        }
        function disclose(button, open) {
            const group = button.closest("[data-group]").dataset.group;
            const panel = document.getElementById(button.getAttribute("aria-controls"));
            const id = button.closest("[data-rid]")?.dataset.rid;
            button.setAttribute("aria-expanded", String(open));
            panel.hidden = !open;
            if (id) {
                if (open) details.add(group+"-"+id);
                else details.delete(group+"-"+id);
            } else setOpen(group,open);
            if (open && !panel.firstElementChild) panel.innerHTML = id ? ruleDetails(byId.get(id)) : members(groups.get(group));
            return panel;
        }
        function quickFilter(key) {
            Object.keys(filters).forEach(k=>filters[k]="");
            if (key==="profiles") {
                if (!table.dirty()) view = "profiles";
                filters.profile = "enabled";
            } else if (categories.includes(key)) {
                filters.type=key;
                filters.status="active";
            } else filters.status=key;
            searchClosed.clear();
            render();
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
            const options = rid ? [
                ["details","View Details"],["edit-rule","Edit Rule"],["why","Why This Rule?"],
                ["assign","Manage Dietary Profile Assignments"],["independence","Manage Independent Activation"],
                ["remove-rule","Remove Rule"]
            ] : group.p ? [
                ["details","View Details"],["edit","Edit Dietary Profile"],["manage","Manage Assigned Rules"],
                ["toggle",group.p.enabled?"Disable Profile":"Enable Profile"],["remove","Remove Dietary Profile"]
            ] : [["details","View Details"],["filter","Show Independent Rules"],["editor","Edit Rules"]];
            menu.opener=button;
            menu.setAttribute("aria-label",button.getAttribute("aria-label"));
            button.setAttribute("aria-expanded","true");
            menu.innerHTML = options.map(([key,text])=>{
                const command = ["details","why","filter","editor"].includes(key) ? `data-local="${key}"` :
                    `data-profile-command="${key}" data-target="${rid||group.key}" aria-haspopup="dialog"`;
                const blocked = table.dirty() && !["details","why"].includes(key);
                return `<button type="button" role="menuitem" tabindex="-1" ${command} ${blocked?"disabled":""}>${text}</button>`;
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
            const x = panel===menu ? box.right-panel.offsetWidth : box.left;
            panel.style.left=Math.max(8,Math.min(x,innerWidth-panel.offsetWidth-8))+"px";
            panel.style.top=(panel.offsetHeight<=below ? box.bottom+4 : box.top-panel.offsetHeight-4)+"px";
        }
        document.addEventListener("pointerdown", e=>{
            if (!menu.hidden && !menu.contains(e.target) && !menu.opener.contains(e.target)) closeMenu();
        },{signal});
        document.addEventListener("focusin", e=>{
            if (!menu.hidden && !menu.contains(e.target) && e.target!==menu.opener) closeMenu();
        },{signal});
        document.addEventListener("scroll", e=>{
            if (!menu.hidden && !menu.contains(e.target)) closeMenu(true);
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
        });
        root.addEventListener("click",event=>{
            const b=event.target.closest("button");
            if (!b) return;
            const d=b.dataset;
            if (b.matches(".fd-more")) return showMenu(b);
            if (menu.contains(b)) {
                closeMenu(true);
                // The existing editor handles data-profile-command on the document.
                if (!d.local) return;
                if (d.local==="editor") return find("[data-rules-edit]").click();
                if (d.local==="filter") return quickFilter("independent");
                if (view==="table") {
                    const row = menu.opener.closest("[data-rid]");
                    const rule = table.rows().find(r=>r.id===row.dataset.rid);
                    return table.showDetails(row,ruleDetails(rule),d.local==="why");
                }
                const toggle=menu.opener.parentElement.querySelector(".fd-disclose");
                const panel=disclose(toggle,true);
                const why=panel.querySelector(".dp-why");
                if (d.local==="why") {
                    why.open=true;
                    why.querySelector("summary").focus();
                } else toggle.focus({preventScroll:true});
                panel.scrollIntoView({block:"nearest"});
                return;
            }
            if (b.matches(".fd-disclose")) return disclose(b,b.getAttribute("aria-expanded")!=="true");
            if (b===filterToggle) {
                showFilters = !showFilters;
                filterToggle.setAttribute("aria-expanded", String(showFilters));
            } else if (d.profileView) {
                view=d.profileView;
                try { localStorage.setItem("pantry.foodRuleView",view); } catch {}
                render();
            } else if (d.expand) {
                for (const toggle of list.querySelectorAll(".fd-group > .fd-line > .fd-disclose"))
                    disclose(toggle,d.expand==="all");
            } else if (d.metric || d.review || b.matches("[data-clear]")) {
                quickFilter(d.metric || d.review || "");
            }
        });
        for (const input of inputs) input.addEventListener(input.type==="search"?"input":"change",()=>{
            filters[input.dataset.filter]=input.value;
            searchClosed.clear();
            render();
        });
        render();
    }
    document.addEventListener("rules-loaded",mount);
    mount();
})();
