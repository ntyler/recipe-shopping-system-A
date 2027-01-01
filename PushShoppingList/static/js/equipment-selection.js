window.masterEditor.mount(() => window.bindMasterDataSelection({
    kind:"equipment", title:"Equipment", plural:"equipment", item:"item", items:"items",
    group:"type", groupTitle:"Type", groupName:"equipment type",
    endpoint:"/api/master-data/equipment/selection",
    prepare:() => window.EquipmentRegistry.prepareSelection(),
    labels:{low:"Needs review", duplicates:"Possible duplicates"},
    duplicates:"Up to 100 possible matches with selected equipment. Only whole names and aliases are compared.",
    reviewDetails:true,
    preservation:"Recipe links and aliases stay in place.",
    sections:() => [...document.querySelectorAll("template[data-equipment-type-template]")]
        .map(el => ({key:el.dataset.equipmentTypeTemplate, label:el.content.textContent.trim()}))
        .filter(section => section.key),
    template:key => document.querySelector(`[data-equipment-type-template="${CSS.escape(key)}"]`),
    opinionLabel:"Get AI second opinion for unresolved items",
    async opinion({control, body, labels, request, params, data}) {
        const result = await request("opinion", {...params, revision:data.revision});
        if (!control.isConnected) return;
        params.opinion = result.token;
        for (const opinion of result.opinions) {
            const card = body.querySelector(`[data-review-id="${opinion.id}"]`);
            const row = data.rows.find(r => r.id === opinion.id);
            const check = card.querySelector("input");
            // A previous check approved the local suggestion only.
            if (check.checked) {
                check.checked = false;
                check.dispatchEvent(new Event("change", {bubbles:true}));
            }
            check.disabled = false;
            card.querySelector(".ig-change").textContent = `${labels.get(row.current) || "Unassigned"} → ${labels.get(opinion.section)}`;
            card.querySelector("small").textContent = `AI suggestion · ${row.recipes.length} linked · Review`;
            const note = card.querySelector("p") || document.createElement("p");
            note.textContent = opinion.reason;
            card.append(note);
        }
        control.textContent = result.opinions.length ? "Review AI suggestions below" : "No additional suggestions";
    }
}));
