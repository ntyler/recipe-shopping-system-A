// Intake and suggestions live only in this editor instance, outside draft history.
function createDietaryGuide(root, kinds, {dietarySections, primary, profiles, collect, apply, sync, message, previewSuggestions, category="", profile="",health,condition}) {
    const find = selector => root.querySelector(selector);
    const button = (action, text, extra = "") =>
        `<button type="button" data-guide-action="${action}" ${extra}>${text}</button>`;
    const checkbox = (key, label, extra = "") =>
        `<label class="diet-check"><input type="checkbox" data-${key} ${extra}>${label}</label>`;
    const prompts = {
        "Medical condition": "Has your healthcare professional recommended specific foods or nutrients to monitor?",
        "Food allergy": "Which allergens or label terms should be flagged?",
        "Food intolerance": "Which ingredients would you like to check?",
        "Religious or ethical preference": "Are there specific certifications or claims you look for?",
        "Nutritional goal": "Do you have a specific per-serving target?",
        "General ingredient restriction": "Which ingredients or variants should be included?",
        "Dietary preference": "Which product qualities matter most?",
        "Other": "What should we look for on the label?",
    };
    const medical = kind => ["Medical condition", "Food allergy", "Food intolerance"].includes(kind);
    // JSON keys may be sorted by the template engine. Keep the more specific checks first.
    const detect = text => Object.keys(prompts).find(kind => kinds[kind] && new RegExp(kinds[kind], "i").test(text)) || "Other";
    let entries = [], preview, mode = "start", busy = false;
    // Keep explicit assignments local to this intake. Never carry approvals across reviews.
    const overrides = new Map();
    const conditionOverrides = new Map();
    const assignmentKey = item => JSON.stringify([entries[item.index],item.category,item.label,[...item.terms].sort()]);
    const options = (labels, selected) => Object.entries(labels).map(([value, name]) =>
        `<option value="${escapeAttribute(value)}" ${value === selected ? "selected" : ""}>${escapeHtml(name)}</option>`).join("");
    const notice = `<p class="diet-notice">AI-generated suggestions are for information only. Review dietary changes with a qualified healthcare professional. Product information may be incomplete.</p>`;

    function screen(next, html) {
        mode = next;
        root.closest("dialog").classList.toggle("diet-active", active());
        primary.hidden = !active();
        primary.disabled = true;
        primary.dataset.guideAction = next === "questions" ? "generate" : "apply";
        primary.textContent = next === "questions" ? "Review Suggestions" : "Apply Selected Suggestions";
        root.innerHTML = html;
        root.parentElement.scrollTop = 0;
        message();
        sync();
        find("h3")?.focus({preventScroll:true});
    }

    function start() {
        entries = [];
        overrides.clear();
        conditionOverrides.clear();
        preview = null;
        screen("start", `<div class="diet-start">
            <h3 tabindex="-1">Health &amp; Dietary Preferences</h3>
            <p>Describe a health concern, food preference or nutrition goal. Review suggestions before saving.</p>
            <div class="rules-editor-food-ai">
                <input type="text" autocomplete="off" maxlength="240" data-intake
                    aria-label="Health or dietary preference" placeholder="Condition or food goal…">
                ${button("begin", "✧ Ask AI", 'class="diet-main"')}
            </div>
            <div class="diet-examples">${["Hashimoto’s", "Diabetes", "Low sodium", "Gluten-free"].map(text =>
                button("example", text)).join("")}</div>
            <details><summary>ⓘ Privacy and label checks</summary>
                <p>Keep diagnoses out of shopping rules. Saving private dietary profile information is optional. Product checks cannot verify allergen safety or cross-contact.</p>
                <p>For a per-serving comparison use one term such as <code>sodium &gt; 140 mg/serving</code>. Use g, mg or mcg. Missing nutrition data is flagged.</p>
                ${notice}
            </details></div>`);
    }

    function begin(text, target = category, kind = detect(text)) {
        text = text.trim();
        if (!text) {
            message("Enter a preference first.", true);
            find("[data-intake]")?.focus();
            return;
        }
        if (entries.some(entry => entry.text.toLowerCase() === text.toLowerCase())) {
            return message("That preference is already listed.", true);
        }
        if (entries.length >= 8) return message("Review up to eight preferences at a time.", true);
        entries.push({text, target, kind, answer:""});
        questions();
        [...root.querySelectorAll("[data-answer]")].at(-1)?.focus();
    }

    function questions() {
        screen("questions", `<h3 tabindex="-1">Your dietary preferences</h3>
            <p>Check each type and add any label instructions. Leave an answer blank to skip it.</p>
            ${entries.map(({text, kind, answer}, i) => `<div class="diet-entry" data-entry="${i}">
                <div class="diet-line"><strong>${escapeHtml(text)}</strong>
                    ${button("remove", "Remove", 'aria-label="Remove preference '+escapeAttribute(text)+'"')}</div>
                <label>Type<select data-kind>${options(Object.fromEntries(Object.keys(prompts).map(k=>[k,k])),kind)}</select></label>
                <label>${prompts[kind]}<textarea maxlength="400" rows="2" data-answer autocomplete="off"
                    placeholder="Optional food instructions">${escapeHtml(answer)}</textarea></label>
                ${medical(kind) ? "<small>Health requests start with Review only. A diagnosis alone may yield no rules.</small>" : ""}
            </div>`).join("")}
            <div class="rules-editor-food-ai">
                <input type="text" maxlength="240" data-intake autocomplete="off" aria-label="Another preference" placeholder="Add another preference…">
                ${button("begin", "+ Add preference")}
            </div>
            ${notice}
            ${checkbox("consent", "I agree to share these entries with AI Pantry for this review. OpenAI may receive my food preferences, allergen names and answers. Leave personal details and diagnoses out of answers.")}
            <p>No diagnosis is needed. This consent covers the review only. AI requests may use your allowance.</p>
            `);
    }

    async function generate() {
        if (busy || (mode === "questions" && !find("[data-consent]").checked)) return;
        if (find("[data-intake]")?.value.trim()) return begin(find("[data-intake]").value);
        busy = true;
        primary.disabled = true;
        sync();
        message("Checking your preferences…");
        try {
            const data = await previewSuggestions(entries, true);
            if (!data.entries || !Array.isArray(data.suggestions)) throw new Error("Couldn’t read suggestions. Please retry.");
            preview = data;
            review();
        } catch (e) {
            message(e.data?.error || "Couldn’t load suggestions. Check your connection and retry.", true);
            if (mode === "questions") {
                primary.disabled = false;
                primary.textContent = "Retry";
                if (!find("[data-guide-action=manual]"))
                    root.insertAdjacentHTML("beforeend",button("manual","Enter rules manually"));
            } else checkSelection();
        } finally {
            busy = false;
            sync();
            if (mode === "questions") primary.focus();
            else find("h3")?.focus({preventScroll:true});
        }
    }

    function manualReview() {
        preview = {
            manual:true,
            entries:entries.map(({text,kind,answer})=>({kind,medical:medical(kind)||medical(detect(text))||medical(detect(answer))})),
            suggestions:entries.map((_,index)=>({index,category:"review",label:"",terms:[],
                limits:"Enter a food label and matching terms. Leave personal or medical information out."}))
        };
        review();
    }

    function review() {
        const draft = collect();
        profiles?.prepare(draft);
        const categories = Object.fromEntries(Object.entries(dietarySections).map(([k,v])=>[k,v[0]]));
        screen("review", `<h3 tabindex="-1">Review Dietary Suggestions</h3>
            ${preview.warning ? `<p role="alert">${escapeHtml(preview.warning)} Showing available guidance only.</p>` : ""}
            <p>${preview.manual ? "Manual entry · No additional AI request." : preview.warning ? "" : preview.used_ai ? "Apply checked suggestions to your draft." : "Guidance only · No AI request was needed."}
                Choose <strong>Save Changes</strong> to activate them.</p>
            ${entries.map(({text, answer},i) => {
                const {note, source, kind} = preview.entries[i];
                return `<div class="diet-context"><strong>${escapeHtml(text)}</strong> · ${escapeHtml(kind)}
                    ${answer ? `<p>${escapeHtml(answer)}</p>` : ""}
                    ${note ? `<p>${escapeHtml(note)}</p>` : ""}
                    ${source ? `<a rel="noopener noreferrer" target="_blank" href="${escapeAttribute(source)}">Read ${source.includes("niddk.nih.gov") ? "NIDDK" : "FDA"} guidance ↗</a>` : ""}
                </div>`;
            }).join("")}
            <div class="diet-summary">
                <div class="diet-actions">${button("all","Select All")}${button("none","Clear All")}
                    <strong data-count aria-live="polite" aria-atomic="true"></strong>
                </div>
                <div class="diet-totals" data-totals aria-live="polite" aria-atomic="true"></div>
                <details><summary>How this affects your shopping</summary><div data-shopping></div></details>
            </div>
            ${preview.entries.some(entry=>entry.medical) ? "<p>Health suggestions must be selected individually. Confirm each Required or Avoid rule separately.</p>" : ""}
            <div data-cards>${preview.suggestions.map((item, i) => {
                return `<article class="diet-entry" data-card="${i}">
                    <div class="diet-line">${checkbox("selected",escapeHtml(entries[item.index].text), `aria-describedby="dietImpact${i}"`)}
                        ${button("delete","Remove", 'aria-label="Remove suggestion '+ (i+1) +'"')}</div>
                    <div class="diet-pair"><label>Category<select data-category>${options(categories,preview.entries[item.index].medical ? "review" : category || item.category)}</select></label>
                        <label>Label<input type="text" data-label maxlength="120" value="${escapeAttribute(item.label)}"></label></div>
                    <label>Matching terms · Separate with commas<textarea data-terms rows="2">${escapeHtml(item.terms.join(", "))}</textarea></label>
                    <div class="diet-impact" data-impact id="dietImpact${i}">
                        <strong data-destination></strong>
                        <p data-purpose></p>
                    </div>
                    <small>${escapeHtml(item.limits)}</small>
                    ${profiles?.picker(entries[item.index],preview.entries[item.index],item,profile,draft,overrides.get(assignmentKey(item))) || ""}
                    ${health?.picker(entries[item.index],preview.entries[item.index],condition,conditionOverrides.get(assignmentKey(item))) || ""}
                    <div data-conflict></div>
                    <div data-transfer-box hidden>${checkbox("transfer","Keep the listed dietary profile links on the replacement rule.")}</div>
                    <div data-confirmation hidden>${checkbox("confirm","I confirm this restriction should affect product eligibility.")}</div>
                </article>`;
            }).join("")}</div>
            <p data-empty hidden>No actionable suggestions. Add more specific label instructions or enter a manual rule.</p>
            <div class="diet-actions">${button("back","Edit answers")}${preview.used_ai ? button("generate","Regenerate Suggestions") : ""}
            </div>
            ${notice}`);
        health?.attachPickers(root);
        checkSelection();
    }

    function describeImpact(card, key, label, terms, action, conflicts) {
        const [title, icon] = dietarySections[key];
        const destination = {
            keep: "Keep existing rules · Skip this suggestion",
            replace: `Replace ${conflicts} rule${conflicts === 1 ? "" : "s"} with one in ${title}`,
            merge: `Merge terms into ${title}`,
            link: `Reuse the existing ${title} rule and update its assignments`,
            unchanged: `Already in ${title}`,
        }[action] || (conflicts ? `Resolve conflicts for ${title}` : `Will be added to ${title}`);
        const impact = card.querySelector("[data-impact]");
        impact.dataset.tone = key;
        impact.querySelector("[data-destination]").textContent = `${icon}  ${destination}`;
        const match = terms.map(term => `“${term}”`).join(" or ");
        const effect = {
            require: `Only products whose information matches ${match} can be selected automatically.`,
            avoid: `Products matching ${match} are excluded from automatic selection.`,
            review: `Products matching ${match} are flagged for review and can still qualify.`,
            prefer: `Eligible products matching ${match} rank higher.`,
        }[key];
        impact.querySelector("[data-purpose]").textContent = action === "keep" || action === "unchanged"
            ? "This suggestion won’t change your draft."
            : label && terms.length ? `${label} · ${effect}` : "Enter a label and matching terms to preview the effect.";
    }

    function showSummary(rules, selected, total, skipped, invalid) {
        const text = `${selected} of ${total} suggestion${total === 1 ? "" : "s"} selected`;
        find("[data-count]").textContent = text + (skipped ? ` · ${skipped} skipped` : "");
        const explanations = {
            require: "Products must match every Required rule. Adding requirements can narrow your choices.",
            avoid: "A match with any Avoid rule excludes a product.",
            review: "Matches are flagged for review without excluding products.",
            prefer: "Matches rank higher among eligible products.",
        };
        const totals = [], groups = [];
        for (const [key, allRows] of Object.entries(rules)) {
            const rows = allRows.filter(row => !(row.info?.paused || row.paused) &&
                (!row.owners?.length || row.info?.independent || row.independent || row.owners.some(p => p.enabled)));
            if (!rows.length) continue;
            const [title, icon] = dietarySections[key];
            const counts = ["added", "merged", "replaced", "linked"].map(op => {
                const count = rows.filter(row => row.operation === op).length;
                if (!count) return "";
                if (op === "added") return `+${count}`;
                if (op === "linked") return `${count} linked`;
                return `${count} ${op === "merged" ? "merge" : "replacement"}${count === 1 ? "" : "s"}`;
            }).filter(Boolean);
            if (counts.length) totals.push(`<span class="diet-chip" data-tone="${key}">${icon} ${title} · ${counts.join(", ")}</span>`);
            const labels = rows.map(row => {
                const change = {added:"New", merged:"Merged", replaced:"Replacement", linked:"Linked"}[row.operation];
                return `<li>${escapeHtml(row.label)}${change ? ` <strong>(${change})</strong>` : ""}</li>`;
            });
            groups.push(`<div data-tone="${key}"><strong>${icon} ${title}</strong>
                <p>${explanations[key]}</p><ul>${labels.join("")}</ul></div>`);
        }
        find("[data-totals]").innerHTML = totals.join("") +
            (invalid ? "<span>Resolve checked suggestions below. Only ready changes are shown.</span>" : "");
        find("[data-shopping]").innerHTML = groups.join("") || "<p>No rules in your draft yet.</p>";
    }

    // Rebuild the proposed batch against the unchanged draft on every edit.
    // A conflicting row must be resolved before it can modify the working copy.
    function checkSelection() {
        const rules = collect();
        profiles?.prepare(rules);
        const proposedNames = new Map();
        // Indices refer to the unmodified editor rows, even after a replacement.
        for (const rows of Object.values(rules)) rows.forEach((row, index) => row.sourceIndex = index);
        let selectedCount = 0, skipped = 0, invalid = false;
        const cards = root.querySelectorAll("[data-card]");
        find("[data-empty]").hidden = !!cards.length;
        for (const card of cards) {
            const field = name => card.querySelector(`[data-${name}]`);
            const {index, reason} = preview.suggestions[card.dataset.card];
            // A review can mix built-in guidance and generated suggestions.
            const fromAI = preview.used_ai && !(reason && reason === preview.entries[index].note);
            const key = field("category").value;
            const label = field("label").value.trim();
            const terms = splitFoodRestrictionTerms(field("terms").value);
            const selected = field("selected").checked;
            const conflict = field("conflict");
            const matches = [];
            for (const [category, rows] of Object.entries(rules)) {
                for (const row of rows) {
                    const type = dietaryConflict({key, label, terms}, {...row,key:category});
                    if (type) matches.push({type,category,row});
                }
            }
            const assignment = profiles?.destination(card, preview.entries[index],matches) ||
                {added:[],independent:true,active:true};
            const {target,added:owners,independent} = assignment;
            const existing = matches[0]?.row;
            const equivalent = matches.length===1 && matches[0].category===key &&
                matches[0].type==="Similar rule" && sameDietaryTerms(terms,existing.terms);
            const healthLink=health?.readPicker(card,preview.entries[index],fromAI);
            const canLink = equivalent && (owners.length || assignment.changed || healthLink);
            const signature = JSON.stringify([key,label,terms,matches,owners.map(p=>p.id),independent,healthLink]);
            const complete = label && terms.length && !medical(detect(label)) && terms.every(t=>!medical(detect(t)));
            if (conflict.signature !== signature) {
                const prior = field("resolution");
                conflict.signature = signature;
                field("confirm").checked = false;
                field("transfer").checked = false;
                conflict.replaceChildren();
                if (!complete) conflict.textContent = "Enter a food label and matching terms without medical details.";
                else if (matches.length) {
                    const choices = {"":"Choose how to resolve", keep:"Keep existing · ignore suggestion", replace:"Replace listed rules"};
                    if (canLink) choices.link = "Recommended · Link existing rule without duplicating it";
                    if (matches.length === 1 && matches[0].category === key && matches[0].type === "Similar rule"
                        && terms.some(t => !existing.terms.includes(t)) && !equivalent)
                        choices.merge = "Merge terms into existing rule";
                    const unchanged = equivalent && !canLink && existing.label===label;
                    if (unchanged) choices.unchanged = "Already in your rules · No change";
                    const resolution = prior?.dataset.manual && prior.value==="keep" ? "keep" :
                        canLink ? "link" : unchanged ? "unchanged" : "";
                    conflict.innerHTML = `<label>${matches.map(({type,category,row}) =>
                        escapeHtml(type+" with "+dietarySections[category][0]+" — "+row.label+
                            (row.owners?.length ? " · Affects "+row.owners.map(p=>p.name).join(", ") : ""))).join("<br>")}
                        <select data-resolution>${options(choices,resolution)}</select></label>`;
                    if (resolution==="keep") field("resolution").dataset.manual="true";
                }
            }
            let action = field("resolution")?.value;
            if (action === "replace" && equivalent && existing.label===label)
                action = canLink ? "link" : "unchanged";
            const transfer = action === "replace" && matches.some(({row})=>row.owners?.length);
            field("transfer-box").hidden = !transfer;
            const hardType = k=>k==="require" || k==="avoid";
            const hard = (hardType(key) && (healthLink || assignment.sensitive || preview.entries[index].medical ||
                action==="merge" || action==="replace" || action==="link" || assignment.changed)) ||
                (action==="replace" && matches.some(m=>hardType(m.category)));
            field("confirmation").hidden = !hard || action==="keep" || action==="unchanged";
            const merging = action === "merge";
            const combined = merging ? [...new Set([...existing.terms, ...terms])] : terms;
            describeImpact(card, key, merging || action==="link" ? existing.label : label, complete ? combined : [], action, matches.length);
            if (!assignment.active && action!=="keep") field("purpose").textContent =
                "This rule will be inactive. You can change Activation in All rules.";
            if (!selected) continue;
            selectedCount++;
            if (action === "keep" || action === "unchanged") {
                skipped++;
                continue;
            }
            if (target) {
                const name = target.name.trim().toLowerCase();
                if (proposedNames.has(name) && proposedNames.get(name) !== target.kind) {
                    card.querySelector("[data-assignment-info]").textContent = "Choose different names for different dietary profile types.";
                    invalid = true;
                    continue;
                }
                proposedNames.set(name, target.kind);
            }
            if (!complete || assignment.error || healthLink?.invalid || (matches.length && !action) ||
                (transfer && !field("transfer").checked) || (hard && !field("confirm").checked)) {
                invalid = true;
                continue;
            }
            if (merging || action === "link") {
                if (merging) existing.terms = combined;
                existing.operation ||= merging ? "merged" : "linked";
                existing.fromAI ||= fromAI;
                existing.owners.push(...owners);
                if (healthLink) (existing.conditionLinks ||= []).push(healthLink);
                if (existing.info) existing.info.independent=independent;
                else existing.independent=independent;
            } else {
                let replaced = 0;
                const replacedIds=[],conditionLinks=healthLink?[healthLink]:[];
                let info;
                if (action === "replace") {
                    for (const {category,row} of matches) {
                        owners.push(...(row.owners || []));
                        if (row.info) replacedIds.push(row.info.id);
                        replacedIds.push(...(row.replacedIds || []));
                        conditionLinks.push(...(row.conditionLinks || []));
                        info ||= row.info;
                        replaced += row.replaced || (row.sourceIndex === undefined ? 0 : 1);
                        rules[category].splice(rules[category].indexOf(row),1);
                    }
                }
                // Retain the original rule identity, including when it moves between categories.
                if (info) info = {...info, independent};
                rules[key].push({label, terms, info, owners, independent, fromAI, manual:preview.manual, replaced, replacedIds, conditionLinks, operation: replaced ? "replaced" : "added"});
            }
        }
        showSummary(rules, selectedCount, cards.length, skipped, invalid);
        const count = invalid ? 0 : selectedCount - skipped;
        primary.textContent = count ? `Apply ${count} Suggestion${count === 1 ? "" : "s"}` : "Apply Selected Suggestions";
        primary.disabled = invalid || count === 0;
        find("[data-guide-action=all]").disabled = ![...cards].some(card=>!preview.entries[preview.suggestions[card.dataset.card].index].medical);
        return !invalid && count ? rules : null;
    }

    root.addEventListener("input", event => {
        const el = event.target;
        const index = el.closest("[data-entry]")?.dataset.entry;
        if (el.matches("[data-answer]")) entries[index].answer = el.value;
        if (el.matches("[data-kind]")) {
            entries[index].kind = el.value;
            questions();
            find(`[data-entry="${index}"] select`).focus();
            return;
        }
        if (mode === "questions") {
            if (!el.matches("[data-consent]")) find("[data-consent]").checked = false;
            primary.disabled = !find("[data-consent]").checked;
        }
        if (mode === "review") {
            const card = el.closest("[data-card]");
            if (!card) return;
            if (el.matches("[data-health-choice],[data-health-name]")) {
                card.querySelector("[data-health-confirm]").checked=false;
                conditionOverrides.set(assignmentKey(preview.suggestions[card.dataset.card]),{
                    id:card.querySelector("[data-health-choice]").value,name:card.querySelector("[data-health-name]").value,
                    master_id:card.querySelector("[data-health-name]").dataset.master
                });
            }
            // An explicit condition link makes a second new health profile redundant.
            // Preserve any profile choice the user has already made.
            if (el.matches("[data-health-confirm]") && el.checked && !profile &&
                !overrides.has(assignmentKey(preview.suggestions[card.dataset.card]))) {
                const profileField=card.querySelector("[data-destination-profile]");
                if (profileField?.value==="new" && medical(card.querySelector(".dp-picker").dataset.kindName)) {
                    profileField.value="";
                    card.querySelector("[data-basis]").textContent="Keep existing profiles";
                    card.querySelector("[data-reason]").hidden=true;
                }
            }
            if (el.matches("[data-destination-profile], [data-profile-name], [data-also], [data-rule-independent]")) {
                const independent = card.querySelector("[data-rule-independent]");
                card.querySelector("[data-store-profile]").checked = false;
                card.querySelector("[data-basis]").textContent = "Manually selected";
                card.querySelector("[data-reason]").hidden = true;
                if (el.matches("[data-destination-profile]")) {
                    if (independent.dataset.manual==="independent") delete independent.dataset.manual;
                    if (!el.value) {
                        independent.checked=true;
                        independent.dataset.manual="independent";
                        for (const box of card.querySelectorAll("[data-also]")) box.checked=false;
                    }
                }
                if (el===independent) independent.dataset.manual="true";
                const picker = card.querySelector(".dp-picker");
                overrides.set(assignmentKey(preview.suggestions[card.dataset.card]),{
                    id:card.querySelector("[data-destination-profile]").value,
                    name:card.querySelector("[data-profile-name]").value,
                    kind:picker.dataset.kindName,
                    additional:[...card.querySelectorAll("[data-also]:checked")].map(box=>box.dataset.also),
                    independent:independent.checked, manual:independent.dataset.manual
                });
            }
            if (el.matches("[data-resolution]")) {
                el.dataset.manual="true";
                card.querySelector("[data-transfer]").checked = false;
            }
            if (!el.matches("[data-confirm], [data-transfer], [data-store-profile]")) card.querySelector("[data-confirm]").checked = false;
            checkSelection();
        }
    });
    root.addEventListener("keydown", event => {
        if (event.key === "Enter" && !event.isComposing && event.target.matches("input[type=text]")) {
            event.preventDefault();
            if (event.target.matches("[data-intake]")) begin(event.target.value);
        }
    });
    root.addEventListener("click", event => {
        if (event.target.closest("[data-use-alias]")) {
            const name = event.target.closest("[data-card]").querySelector("[data-profile-name]");
            name.value = "Personal dietary preference";
            name.dispatchEvent(new Event("input", {bubbles:true}));
            name.focus();
            return;
        }
        const el = event.target.closest("[data-guide-action]");
        if (!el || busy) return;
        const action = el.dataset.guideAction;
        switch (action) {
            case "example": begin(el.textContent); break;
            case "begin": begin(find("[data-intake]").value); break;
            case "remove":
                entries.splice(el.closest("[data-entry]").dataset.entry,1);
                if (entries.length) questions(); else start();
                break;
            case "generate": generate(); break;
            case "manual": manualReview(); break;
            case "back": questions(); break;
            case "delete":
                el.closest("[data-card]").remove();
                checkSelection();
                find("[data-guide-action=back]").focus({preventScroll:true});
                break;
            case "none":
            case "all":
                for (const card of root.querySelectorAll("[data-card]")) {
                    const entry = preview.entries[preview.suggestions[card.dataset.card].index];
                    if (action === "all" && (entry.medical || card.querySelector("[data-health-confirm]:checked"))) continue;
                    card.querySelector("[data-selected]").checked = action === "all";
                    card.querySelector("[data-confirm]").checked = false;
                }
                checkSelection();
                break;
        }
    });
    function active() { return mode !== "start"; }
    start();
    function submit() {
        if (primary.disabled || busy || !active()) return;
        if (mode === "questions") return generate();
        const rules = checkSelection();
        if (rules) {
            start();
            apply(rules);
        }
    }
    return {begin, active, cancel:start, busy:()=>busy, submit};
}
