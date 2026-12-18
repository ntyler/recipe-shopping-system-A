(() => {
    const data = JSON.parse(document.getElementById("libraryData").textContent);
    const page = document.querySelector(".hc-library");
    const find = selector => page.querySelector(selector);
    const dialog = find("dialog"), form = find("form");
    const input = name => form.elements.namedItem(name);
    const split = text => text.split(/[,\n]/).map(s=>s.trim()).filter(Boolean);
    const query = find("input[type=search]"), status = find("select");
    const list = find(".hc-records");
    let editing;

    function render() {
        const results = ConditionLibrary.search(data.records,query.value)
            .filter(row => !status.value || String(row.active)===status.value);
        list.replaceChildren();
        find("[role=status]").textContent = results.length+" of "+data.records.length+" conditions";
        for (const row of results) {
            const record = document.createElement("div");
            record.innerHTML = "<div><strong></strong><small></small></div><span></span><button type='button'>Edit</button>";
            record.querySelector("strong").textContent = row.name;
            record.querySelector("small").textContent = [row.kind,row.category,...row.abbreviations,...row.aliases].join(" · ");
            record.querySelector("span").textContent = row.active ? "Active" : "Inactive";
            const button = record.querySelector("button");
            button.setAttribute("aria-label","Edit "+row.name);
            button.onclick = () => edit(row);
            list.append(record);
        }
    }

    function edit(row) {
        editing = row;
        form.reset();
        find("h2").textContent = row ? "Edit Condition" : "New Condition";
        find("[role=alert]").textContent = "";
        find("[data-similar]").textContent = "";
        find("[data-timestamps]").textContent = row ?
            "Created "+row.created_at.slice(0,10)+" · Updated "+row.updated_at.slice(0,10) : "";
        if (row) {
            for (const [k,v] of Object.entries(row)) {
                const el = input(k);
                if (!el) continue;
                if (k==="active") el.checked = v;
                else el.value = Array.isArray(v) ? v.join(k==="references"?"\n":", ") : v ?? "";
            }
        }
        dialog.showModal();
        dialog.scrollTop = 0;
        input("name").focus();
    }

    form.oninput = () => {
        const fields = ["name","aliases","abbreviations"].flatMap(k=>split(input(k).value));
        const matches = new Set();
        for (const word of fields) {
            for (const row of ConditionLibrary.search(data.records,word)) {
                if (row!==editing) matches.add(row.name);
            }
        }
        find("[data-similar]").textContent = matches.size ?
            "Check for duplicates before saving — "+[...matches].slice(0,5).join(", ") : "";
    };
    form.onsubmit = async event => {
        event.preventDefault();
        const record = Object.fromEntries(new FormData(form));
        if (editing) record.id = editing.id;
        record.active = input("active").checked;
        record.aliases = split(record.aliases);
        record.abbreviations = split(record.abbreviations);
        record.references = record.references.split("\n").map(s=>s.trim()).filter(Boolean);
        const submit = find("button[type=submit]");
        submit.disabled = true;
        find("[data-close]").disabled = true;
        try {
            const res = await fetch("/api/master-data/health-conditions", {
                method:"POST",headers:{"Content-Type":"application/json"},
                body:JSON.stringify({record,revision:data.revision})
            });
            const payload = await res.json().catch(()=>{throw new Error("Unable to save. Check your access and try again.");});
            if (!res.ok) throw new Error(payload.error || "Could not save this record.");
            if (editing) Object.assign(editing,payload.record);
            else data.records.push(payload.record);
            data.revision = payload.revision;
            dialog.close();
            render();
            find("[role=status]").textContent += " · Saved "+payload.record.name;
        } catch (error) {
            find("[role=alert]").textContent = error.message;
        } finally {
            submit.disabled = false;
            find("[data-close]").disabled = false;
        }
    };
    dialog.oncancel = event => { if (find("[data-close]").disabled) event.preventDefault(); };
    query.oninput = status.onchange = render;
    find("[data-new]").onclick = () => edit(null);
    find("[data-close]").onclick = () => dialog.close();
    render();
    if (data.selected) edit(data.records.find(row=>row.id===data.selected));
})();
