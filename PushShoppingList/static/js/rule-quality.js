// Advisory checks only. Product eligibility stays in product_food_checks.evaluate_product.
const ruleQuality = (() => {
    const severity = {conflict:3, warning:2, hint:1};
    const normalized = value => dietaryComparisonTerm(value.normalize("NFKC")
        .replace(/[‐‑‒–—−_]/g,"-").replace(/[“”"'’.,!?:()]/g," "));

    // Extract only simple claims. Never strip an arbitrary "non" prefix or
    // propose one-click replacements for negated quantities or compound claims.
    function claim(text) {
        const term = normalized(text);
        const base = dietaryFreeTerm(term) ||
            term.match(/^(?:without|no added|no|does not contain|contains no|non) (.+)$/)?.[1];
        if (!base || /^(?:free|no|without|non|added|of|from)$/.test(base)) return;
        return base;
    }
    function single(rule, add) {
        const {terms} = rule;
        if (!terms.length) add("warning","Missing matching terms","Add a term to check this rule.");
        else if (terms.some(term=>!/[\p{L}\p{N}]/u.test(term) || /^(?:free|non|natural|food|ingredients?|products?|added|no|without|low)$/i.test(term)))
            add("hint","Ambiguous matching term","A broad term can match unrelated products. Try a more specific phrase.");
        if (!rule.paused && !rule.active && !rule.independent)
            add("warning","Inactive profile assignment","No assigned profile is enabled. This rule will not run for this person.");

        checkClaims(rule,add);
    }

    function checkClaims({key,label:name,terms},add) {
        const label = normalized(name);
        for (const term of terms) {
            const base = claim(term);
            if (!base) continue;
            const negative = normalized(term);
            const simple = /^[\p{L}][\p{L} ]{1,63}$/u.test(base) &&
                !/\b(and|or|free|no|non|without|added|from|not|only|less)\b/.test(base);
            const intentional = /^(avoid|exclude|skip|do not buy|no) /.test(label) && label.endsWith(" " + negative);
            const sameBase = value => value && value.replace(/s$/,"")===base.replace(/s$/,"");
            if (key==="avoid" && !intentional) {
                const already = terms.some(t=>normalized(t)===base);
                const text = `Avoid targets “${term}”. It can exclude products carrying that claim${already?".":` while missing “${base}” on its own.`}`;
                const proposal = simple && !already && !negative.startsWith("no added ") &&
                    !negative.startsWith("non ") && (!label || label===negative || label===base ||
                        sameBase(claim(label)) || label==="avoid "+base);
                add("warning","Potentially reversed rule",text,proposal ? {term,base} : null);
            } else if (key==="require" && label.replace(/^(?:must be|require|only) /,"")===base && !claim(label)) {
                add("warning","Check the required claim",
                    `Required looks for “${term}”, while the name calls for “${base}”.`,
                    simple && !terms.some(t=>normalized(t)===base) ? {term,base} : null);
            }
        }
        if (key==="avoid" && /^(?:must (?:be|contain)|require|prefer) /.test(label) ||
            key==="require" && /^(?:no |avoid |exclude |without )/.test(label) &&
                !terms.some(t=>claim(t)) ||
            key==="require" && claim(label) && terms.some(t=>normalized(t)===claim(label)))
            add("warning","Check the name and rule type","The name suggests a different intent. The rule type and terms determine the match.");
    }

    // Count rules once. Matching any one Required term is sufficient, so a
    // partial overlap is a hint even when another rule excludes that term.
    function inspect(rules) {
        const findings = new Map(), index = new Map(), terms = new Map();
        const add = (rule, level, title, text, fix=null) => {
            const notes = findings.get(rule.id) || [];
            if (!notes.some(n=>n.text===text)) notes.push({level,title,text,fix});
            findings.set(rule.id, notes);
        };
        for (const rule of rules) {
            single(rule,(...args)=>add(rule,...args));
            const keys = new Set(rule.terms.map(normalized).filter(Boolean));
            terms.set(rule,keys);
            for (const key of keys) {
                const group=index.get(key) || [];
                group.push(rule);
                index.set(key,group);
            }
            if (keys.size<rule.terms.length) add(rule,"hint","Repeated terms","Some terms differ only in formatting.");
        }
        for (const rule of rules) {
            const keys = terms.get(rule);
            const overlaps = [...new Set([...keys].flatMap(t=>index.get(t)))].filter(r=>r!==rule);
            const blocked = rule.key==="require" && rule.active && keys.size &&
                [...keys].every(t=>index.get(t).some(r=>r.active && r.key==="avoid"));
            for (const other of overlaps) {
                const shared = [...terms.get(other)].filter(t=>keys.has(t)).length;
                const duplicate = rule.key===other.key && keys.size===shared && terms.get(other).size===shared;
                if (blocked && other.active && other.key==="avoid") {
                    for (const [a,b] of [[rule,other],[other,rule]])
                        add(a,"conflict","Contradictory rules",`All required terms are also excluded. Compare with “${b.label}”.`);
                } else if (duplicate) add(rule,"hint","Duplicate rule",`Same terms and rule type as “${other.label}”.`);
                else if (rule.active && other.active && rule.key===other.key &&
                    shared>=Math.min(keys.size,terms.get(other).size)*.7)
                    add(rule,"hint","Overlapping terms",`Check the terms shared with “${other.label}”.`);
            }
        }
        for (const rule of rules) {
            for (const other of rule.conflict || []) {
                if (!findings.get(rule.id)?.some(note=>note.level==="conflict"))
                    add(rule,"warning","Potential conflict",`Compare the matching terms with “${other.label}”.`);
            }
        }
        for (const notes of findings.values()) notes.sort((a,b)=>severity[b.level]-severity[a.level]);
        return findings;
    }

    const fields = `<section class="rq-tools">
        <div data-rq-advice aria-live="polite"></div>
        <details class="rq-test"><summary>Test this rule</summary>
            <label>Sample ingredient or label<input type="text" maxlength="2000" autocomplete="off" placeholder="Enter sample text"></label>
            <output aria-live="polite"></output>
            <small>Checks this rule alone, even if inactive. No sample is saved. A match cannot verify product safety.</small>
        </details>
    </section>`;
    const outcomes = {
        blocked:"Avoid match", no_match:"No direct match", review:"Needs review",
        preferred:"Preference matched", required:"Required term found",
        missing:"Required term missing", unknown:"Insufficient label information"
    };

    function tester(form,readRule) {
        const input=form.querySelector(".rq-test input"), result=form.querySelector(".rq-test output");
        let timer, controller;
        function test() {
            clearTimeout(timer);
            controller?.abort();
            const text=input.value.trim(), {key,terms}=readRule();
            delete result.dataset.outcome;
            result.textContent="";
            if (!text) return;
            if (!terms.length) {
                result.textContent="Add a matching term first.";
                return;
            }
            result.textContent="Checking…";
            controller=new AbortController();
            const {signal}=controller;
            timer=setTimeout(async ()=>{
                try {
                    const response=await fetch("/api/food_rules/test", {
                        method:"POST", signal, headers:{"Content-Type":"application/json"},
                        body:JSON.stringify({key,terms,text})
                    });
                    const data=await response.json();
                    if (signal.aborted) return;
                    if (!response.ok || !data.ok || !Object.hasOwn(outcomes,data.outcome)) throw new Error();
                    result.dataset.outcome=data.outcome;
                    result.textContent=outcomes[data.outcome]+(data.term?` · Matched “${data.term}”`:"");
                } catch {
                    if (!signal.aborted) result.textContent="Could not test this sample. Check the rule and try again.";
                }
            },180);
        }
        input.oninput=e=>{e.stopPropagation(); test();};
        input.onkeydown=e=>{if (e.key==="Enter") e.preventDefault();};
        return {test,stop(){clearTimeout(timer);controller?.abort();}};
    }

    function create({model,edit}) {
        const esc=escapeHtml, attr=escapeAttribute;
        // Acknowledgements last only for this view and this exact rule and finding.
        const kept=new Map();
        let source, report;
        const signature=(r,notes)=>JSON.stringify([r.label,r.terms,r.key,r.active,notes]);
        function findings(r) {
            const {rules}=model();
            if (source!==rules) {
                source=rules;
                report=inspect(rules);
            }
            const notes=report.get(r.id) || [];
            if (!kept.has(r.id)) return notes;
            if (kept.get(r.id)===signature(r,notes)) return [];
            kept.delete(r.id);
            return notes;
        }
        function indicator(r) {
            const [first]=findings(r);
            if (!first) return "";
            const title=attr(first.title+" · "+first.text);
            return `<button class="rq-icon" type="button" data-fr="quality" data-rq-level="${first.level}"
                aria-label="Review rule ${attr(r.label)} · ${title}" title="${title}" aria-haspopup="dialog">
                <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">
                ${first.level==="hint"?'<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-9v.3"/>':
                    '<path d="M10.3 4a2 2 0 0 1 3.4 0l8 14a2 2 0 0 1-1.7 3H4a2 2 0 0 1-1.7-3Z M12 9v4m0 4v.1"/>'}
                </svg></button>`;
        }
        function describe({level,title,text,fix}) {
            return `<div data-rq-level="${level}" class="rq-note"><strong>${esc(title)}</strong>
                <div>${esc(text)}</div>${fix?`<div>Suggested change · Replace “${esc(fix.term)}” with “${esc(fix.base)}”.</div>`:""}</div>`;
        }
        function review(panel,rows,dialog,state) {
            const flagged=rows.map(r=>model().byId.get(r.id)).filter(r=>r && findings(r).length);
            const sorted=flagged.sort((a,b)=>severity[findings(b)[0].level]-severity[findings(a)[0].level]);
            panel.innerHTML=`<strong>Rule check · ${flagged.length} ${flagged.length===1?"rule needs":"rules need"} attention</strong>
                <small>Checked locally. No AI allowance used.</small>`+
                sorted.map((r,i)=>`<details ${i===0?"open":""}><summary>${esc(r.label)} · ${esc({avoid:"Avoid",require:"Required",review:"Review",prefer:"Prefer"}[r.key])}</summary>
                    ${findings(r).map(describe).join("")}
                    <button type="button" data-rq-open="${i}">Review rule</button></details>`).join("");
            for (const button of panel.querySelectorAll("button")) button.onclick=()=>{
                const r=sorted[button.dataset.rqOpen];
                dialog.addEventListener("close",()=>edit(r,state),{once:true});
                dialog.close();
            };
        }

        function bind(form,original,readRule,replaceTerms,acknowledge) {
            const advice=form.querySelector("[data-rq-advice]"), sample=tester(form,readRule);
            let last;
            function update() {
                const row=readRule();
                const saved=original && model().byId.get(original.id);
                const current=saved && signature(row)===signature(saved);
                const notes=current ? findings(saved) :
                    inspect([...model().rules.filter(r=>r.id!==row.id),row]).get(row.id) || [];
                sample.test();
                const version=signature(row,notes);
                if (last===version) return;
                last=version;
                if (!notes.length) {
                    advice.replaceChildren();
                    return;
                }
                const fix=notes.find(n=>n.fix)?.fix;
                advice.innerHTML=notes.map(describe).join("")+`<div class="fr-actions rq-actions">
                    ${fix?'<button type="button" data-rq="fix">Apply suggested correction</button>':""}
                    <button type="button" data-rq="manual">Edit manually</button>
                    ${current && notes[0].level!=="conflict"?'<button type="button" data-rq="keep" title="Hide this suggestion until the rule changes or you reload">Keep existing rule</button>':""}
                    <button type="button" data-rq="dismiss">Dismiss suggestion</button>
                </div>`;
                advice.onclick=e=>{
                    const action=e.target.closest("[data-rq]")?.dataset.rq;
                    if (!action || version!==signature(readRule(),notes)) return;
                    if (action==="manual") {
                        const index=fix?row.terms.indexOf(fix.term):0;
                        const field=form.querySelector(`[data-fr="term-edit"][data-index="${index}"]`) ||
                            form.querySelector('[data-fr="term-add"], textarea[name="terms"]');
                        if (field.matches("button")) field.click();
                        else field.focus();
                    } else if (action==="fix") {
                        replaceTerms(row.terms.map(t=>t===fix.term?fix.base:t));
                        if (!advice.childElementCount)
                            advice.textContent="Correction previewed. Test this rule or apply it to your draft.";
                    } else if (action==="keep") {
                        kept.set(row.id,version);
                        acknowledge();
                    } else if (action==="dismiss") {
                        advice.textContent="Suggestion hidden for this edit.";
                    }
                };
            }
            update();
            return {update,stop:sample.stop};
        }
        return {findings,indicator,review,bind};
    }
    return {inspect,checkClaims,create,fields};
})();
