window.masterEditor.mount(() => window.bindMasterDataSelection({
    kind:"ingredient", title:"Ingredient", plural:"ingredients", item:"ingredient", items:"ingredients",
    group:"section", groupTitle:"Section", groupName:"store section",
    endpoint:"/api/master-data/ingredients/classifications",
    prepare:() => window.prepareIngredientSelection(),
    maintenance:true,
    preservation:"Recipe and list overrides stay in place.",
    afterSave:() => window.dispatchEvent(new Event("pantry-updated")),
    opinionLabel:"Get AI second opinion for Misc",
    async opinion({control, body, labels, eligible, signal, account}) {
        const endpoint = document.querySelector("[data-master-misc-reclassification]").dataset;
        const res = await fetch(endpoint.aiSecondOpinionUrl, {
            method:"POST", signal, headers:{"Content-Type":"application/json","X-Viewer-User-Id":account.viewer,
                "X-CSRF-Token":account.token}, body:JSON.stringify({scope:"all",ingredient_ids:eligible})
        });
        const result = await res.json();
        if (!res.ok || !result.ok) throw new Error(result.error || "AI second opinions are unavailable.");
        for (const opinion of result.opinions) {
            const card = body.querySelector(`[data-review-id="${Number(opinion.ingredient_id)}"]`);
            if (!card) continue;
            const note = document.createElement("p");
            note.textContent = `AI suggests ${labels.get(opinion.store_section) || opinion.store_section} · ${opinion.reason}`;
            card.append(note);
        }
        control.textContent = `${result.opinions.length} AI opinions · suggestions only`;
    }
}));
