(() => {
    "use strict";
    const root = document.getElementById("recipePdfs");
    if (!root) return;
    const page = root.closest("#recipesPage");
    const scroller = page.closest("[data-app-content]");
    const find = selector => root.querySelector(selector);
    const results = find(".rp-results");
    const description = find(".rp-heading p"), libraryDescription = description.textContent;
    const search = find("[type=search]");
    const order = find(".rp-order select");
    const from = find("[data-from]"), to = find("[data-to]");
    const site = find("[data-site]"), storage = find("[data-storage]"), kind = find("[data-kind]");
    const condition = find("[data-health-filter]"), docType = find("[data-doc-type]"), checked = find("[data-checked]");
    const match = find("[data-match]"), mode = find("[data-mode]"), detect = find("[data-duplicates]");
    const cloudFilter = find("[data-cloud-state]");
    const cloudLabels = Object.fromEntries([...cloudFilter.options].map(o => [o.value,o.text]));
    const filterFields = [from, to, site, storage, kind, condition, docType, checked, match, cloudFilter];
    const generated = row => row.kind === "generated_recipe" && row.recipe && row.storage !== "legacy";
    let recycle = [], groups = [], reviewedIds = new Set(), selecting = false, duplicateData = {};
    const groupNames = {exact:"Exact duplicate", possible:"Possible duplicate"};
    const collapsedRecipes = new Set();
    const keepLabel = group => group.protected ? "Kept by you" : "Recommended to keep";
    const matches = row => groups.filter(group => group.ids.includes(row.id));
    const picked = () => candidates.filter(row => selection.has(row.id));
    const inventory = () => state === "trash" ? recycle : rows;
    const progress = find(".rp-progress"), stop = find("[data-stop]"), scan = find("[data-scan]");
    const tools = find(".rp-library-tools"), toolsButton = find("[data-tools]"), toolList = find("#rpToolList");
    const tooltip = find(".rp-tooltip");
    const bulk = find("[data-bulk]"), selectAll = find("[data-select-all]");
    const trashUnlinked = find("[data-trash-unlinked]");
    const labels = Object.fromEntries([...condition.options].map(opt => [opt.value, opt.text]));
    labels.checking = "Checking…";
    const problems = new Set(["invalid","corrupted","missing","denied","broken"]);
    const places = {local:"Local PDF", cloud:"Cloudflare PDF", public:"Public URL", app:"AI Pantry link"};
    const repairNames = {restore:"Restore Local PDF", regenerate:"Regenerate PDF", recapture:"Recapture Original",
        upload:"Repair Cloudflare Copy", relink:"Repair Public Link"};
    const selection = new Set();
    let running = false, checking = "", csrf = "", lastScan = "", candidates = [], jobId = "";
    const health = row => row.health?.status || "unchecked";
    const attention = row => problems.has(health(row));
    const missingRecipeLink = row => !row.recipe;
    const blocked = (row, dest) => problems.has(row.health?.checks?.[dest]?.status);
    const canRepair = row => Boolean(row.health?.steps?.length);
    const canPick = row => selecting || (state === "attention" && canRepair(row));
    const docLabel = row => row.kind === "generated_recipe" ? "Generated recipe" : "Original";
    const dialog = find("dialog"), body = find(".rp-body"), error = find(".rp-error");
    const notice = find("[data-notice]");
    const collator = new Intl.Collator(undefined, {numeric:true, sensitivity:"base"});
    const headers = {"X-Requested-With":"fetch"};
    const text = value => String(value || "").toLowerCase().normalize("NFD").replace(/\p{M}/gu,"").trim();
    let rows = [], state = "all", busy = false, requestId = 0, timer, expiryTimer;
    let lastScroll = 0, pdfScroll = 0, focusRow, dialogTrigger, tooltipTimer;
    let refreshPending = false, lastPublication = "";

    function node(tag, value, cls) {
        const el = document.createElement(tag);
        if (value != null) el.textContent = value;
        if (cls) el.className = cls;
        return el;
    }

    function icon(key) {
        return find('[data-icon="' + key + '"]').content.cloneNode(true);
    }

    function button(title, click, glyph, cls) {
        const control = node("button", title, cls);
        control.type = "button";
        if (glyph) control.prepend(icon(glyph));
        control.onclick = click;
        return control;
    }

    function link(title, url, glyph) {
        const anchor = node("a", title);
        anchor.href = url;
        anchor.rel = "noopener noreferrer";
        anchor.target = "_blank";
        anchor.prepend(icon(glyph));
        return anchor;
    }

    function recipeLink(row) {
        return link("View Recipe",recipeEditPageUrl(row.recipe),"recipes");
    }

    function openLink(row, title, url) {
        const permanent = generated(row) && row.cloud_state === "synced" && row.public_url;
        const anchor = link(title,permanent || url,"external-link");
        if (generated(row) && row.cloud_state !== "private") {
            anchor.onclick = event => {
                event.preventDefault();
                if (running || busy) return;
                if (!window.recipePublication) return notify("Reload the page to open the saved PDF.");
                if (dialog.open) dialog.close();
                window.recipePublication.open({id:row.id, url:row.recipe}, csrf, notify);
            };
        }
        return anchor;
    }

    function iconButton(label, click, glyph, cls) {
        return iconControl(button("",click,glyph),label,cls);
    }

    function iconControl(control, label, cls) {
        control.classList.add("rp-icon",cls);
        control.setAttribute("aria-label",label);
        const reveal = () => {
            if (control.disabled || dialog.open || !control.isConnected) return;
            tooltip.textContent = cls === "rp-more" ? "More actions" : label;
            tooltip.hidden = false;
            const rect = control.getBoundingClientRect();
            const left = rect.left + (rect.width - tooltip.offsetWidth) / 2;
            tooltip.style.left = Math.max(8,Math.min(left,document.documentElement.clientWidth - tooltip.offsetWidth - 8)) + "px";
            const above = rect.top - tooltip.offsetHeight - 5;
            tooltip.style.top = (above >= scroller.getBoundingClientRect().top ? above : rect.bottom + 5) + "px";
        };
        control.onmouseenter = () => { tooltipTimer = setTimeout(reveal,350); };
        control.onfocus = () => { if (control.matches(":focus-visible")) reveal(); };
        control.onmouseleave = control.onblur = control.onpointerdown = hideTooltip;
        return control;
    }

    function hideTooltip() {
        clearTimeout(tooltipTimer);
        tooltip.hidden = true;
    }

    scroller.addEventListener("scroll",hideTooltip,{passive:true});
    window.addEventListener("resize",hideTooltip);
    results.addEventListener("keydown",event => {
        if (event.key === "Escape") hideTooltip();
    });

    function localDate(value) {
        if (!value) return null;
        const date = new Date(value);
        return Number.isFinite(+date) ? date : null;
    }

    function dayKey(date) {
        return date && [date.getFullYear(), String(date.getMonth()+1).padStart(2,"0"),
            String(date.getDate()).padStart(2,"0")].join("-");
    }

    function stamp(value) {
        const date = localDate(value);
        const fmt = window.interfaceFormats;
        if (!date) return "";
        return fmt ? fmt.date(date) + " at " + fmt.time(date) : date.toLocaleString();
    }

    function size(bytes) {
        if (!bytes) return "";
        const unit = Math.min(3,Math.floor(Math.log(bytes) / Math.log(1024)));
        const amount = (bytes / 1024 ** unit).toLocaleString(window.interfaceFormats?.numberLocale,
            {maximumFractionDigits:1});
        return amount + " " + ["B","KB","MB","GB"][unit];
    }

    function prepare(row) {
        row.recipe = (row.recipe || "").trim();
        let host = "";
        try {
            const url = new URL(row.recipe);
            if (["http:","https:"].includes(url.protocol)) host = url.hostname.replace(/^www\./,"");
        } catch { /* Local recipes can have no source website. */ }
        row.site = host;
        row.search = text([row.title,row.recipe_title,row.filename,host,row.recipe].join(" "));
        row.date = localDate(row.modified);
        return row;
    }

    function active(row) {
        return row.link && Date.parse(row.link.expires_at) > Date.now() ? row.link : null;
    }

    function status(row) {
        if (row.public_url || active(row)) return "Shared";
        if (!row.view) return "Unavailable";
        return row.expired || row.link ? "Expired" : "Private";
    }

    function badge(row) {
        const label = status(row);
        const mark = node("span", label, "rp-badge");
        mark.dataset.status = label;
        if (label === "Shared") mark.title = "A sharing link exists. Check PDF health to verify access.";
        mark.prepend(icon(label === "Shared" ? "link" : label === "Expired" ? "clock" : "lock"));
        return mark;
    }

    function storageLabel(row) {
        if (row.storage === "cloud") return "Cloudflare R2";
        const folder = row.storage === "legacy" ? "Legacy PDF folder" : "Workspace";
        return row.cloud ? folder + " and Cloudflare R2" : folder;
    }

    function notify(message) {
        clearTimeout(timer);
        notice.textContent = message;
        timer = setTimeout(() => { notice.textContent = ""; }, 3500);
    }

    function compare(a,b) {
        const mode = order.value;
        if (mode === "az" || mode === "za") return (mode === "az" ? 1 : -1) * collator.compare(a.title,b.title);
        const bySize = ["large","small"].includes(mode);
        const left = bySize ? a.size : a.date, right = bySize ? b.size : b.date;
        if (left == null || right == null) return Number(left == null) - Number(right == null);
        return (["new","large"].includes(mode) ? -1 : 1) * (left - right) || collator.compare(a.title,b.title);
    }

    function card(row) {
        const item = node("article", "", "rp-card");
        const graphic = node(canPick(row) ? "label" : "div","","rp-file");
        graphic.setAttribute("aria-hidden","true");
        graphic.append(icon("document"),node("span","PDF"));
        const main = node("div","","rp-text");
        const showType = state === "recipes" && row.recipe_group && row.title === row.recipe_title;
        const dateSize = [stamp(row.modified),size(row.size)].filter(Boolean).join(" · ");
        const cloudLabel = row.cloud_state === "unchecked" ? "" : cloudLabels[row.cloud_state];
        const metadata = [!showType && docLabel(row),row.site,dateSize,cloudLabel].filter(Boolean);
        const meta = node("p","","rp-meta");
        for (const field of metadata) meta.append(node("span",field));
        if (generated(row) && row.cloud_state === "synced" && row.uploaded && stamp(row.uploaded) !== stamp(row.modified)) {
            meta.append(node("span","Uploaded " + stamp(row.uploaded)));
        }
        main.append(node("h3",showType ? docLabel(row) : row.title),meta);
        if (state === "unlinked") main.append(node("p",storageLabel(row) + " · " + row.filename));
        const unlinked = !row.removed && missingRecipeLink(row);
        if (unlinked) {
            item.classList.add("rp-unlinked");
            main.append(node("p","This PDF has no link to a saved recipe.","rp-link-warning"));
        }
        if (attention(row)) {
            item.classList.add("rp-problem");
            const checks = row.health.checks || {};
            const reason = !generated(row) && checks.cloud?.code === "ERR_FILE_NOT_FOUND"
                ? "The Cloudflare copy of the original page contains a browser error. The generated recipe PDF is separate."
                : row.health.message;
            main.append(node("p",reason,"rp-reason"));
        }
        const group = matches(row).find(g => !g.review);
        if (group && state !== "duplicates") {
            const tag = button(group.keep === row.id ? keepLabel(group) : groupNames[group.type],
                () => compareGroup(group), null, "rp-tag");
            tag.dataset.matchKind = group.keep === row.id ? "keep" : group.type;
            main.append(tag);
        }
        if (canPick(row)) {
            const box = node("input");
            box.type = "checkbox";
            box.setAttribute("aria-label","Select " + row.title + " (" + docLabel(row) + ")");
            box.dataset.pickId = row.id;
            box.checked = selection.has(row.id);
            box.disabled = running;
            box.onchange = () => {
                if (box.checked) selection.add(row.id);
                else selection.delete(row.id);
                for (const other of results.querySelectorAll("[data-pick-id]")) {
                    if (other.dataset.pickId === row.id) other.checked = box.checked;
                }
                selectionBar();
            };
            graphic.replaceChildren(box);
            graphic.removeAttribute("aria-hidden");
            graphic.classList.add("rp-select");
        }
        const actions = node("div","","rp-actions");
        if (row.removed) {
            if (row.recipe) actions.append(recipeLink(row));
            main.replaceChildren(node("h3",row.title),node("p",[docLabel(row),row.site,size(row.size),
                row.local && "Local",row.cloud && "Cloudflare",row.cloud_deleted && "Cloud copy deleted",
                row.sharing && "Shared at removal"].filter(Boolean).join(" · ")),
                node("p","Removed " + stamp(row.removed) + " · Expires " + stamp(row.expires)));
            const restore = button("Restore",() => confirmFiles("restore",[row]),null,"rp-accent");
            actions.append(restore,button("Delete Permanently",() => confirmFiles("delete",[row]),"trash","rp-danger"));
            item.append(graphic, main, node("strong",row.days ? row.days + (row.days === 1 ? " day left" : " days left") :
                "Review overdue","rp-reason"),actions);
            row.trigger = restore;
            return item;
        }
        actions.classList.add("rp-document-actions");
        const secondary = node("div","","rp-secondary");
        const url = accessible(row);
        const openLabel = url === row.view ? "Open PDF" : "Open Cloud PDF";
        if (attention(row)) {
            const repairable = canRepair(row);
            const repair = button(repairable ? "Repair PDF" : "Review",
                () => repairable ? preview([row]) : healthDetails(row),repairable ? "wrench" : "eye","rp-repair");
            repair.disabled = running && repairable;
            actions.append(repair);
            // A failed check can affect only one copy. Keep the usable one in the vacant share slot.
            if (url) secondary.append(iconControl(link("",url,"external-link"),openLabel,"rp-open"));
        } else {
            if (url) actions.append(openLink(row,openLabel,url));
            if (row.view) secondary.append(status(row) === "Shared"
                ? iconButton("Copy Link", () => copy(row), "link","rp-share")
                : iconButton("Create Share Link", () => manage(row), "link-plus","rp-share"));
        }
        if (row.recipe || state === "unlinked") {
            const context = row.recipe ? recipeLink(row) : button("PDF Details",() => details(row),"document");
            context.classList.add("rp-context");
            actions.append(context);
        }
        const states = node("div","","rp-states");
        const statusKey = checking === row.id ? "checking" : health(row);
        const linkWarning = unlinked && (statusKey === "healthy" || statusKey === "unchecked");
        const healthIcon = statusKey === "healthy" ? "shield-check" : statusKey === "unchecked" ? "clock" : null;
        const indicator = button(linkWarning ? "Broken link" : labels[statusKey],() => healthDetails(row),
            linkWarning ? null : healthIcon,"rp-condition");
        if (linkWarning) indicator.classList.add("rp-link-warning");
        indicator.dataset.health = statusKey;
        indicator.title = "View validation details for " + row.title + " · " + labels[statusKey];
        states.append(indicator,badge(row));
        const operation = row.cloud ? "trash_cloud" : "trash";
        const remove = iconButton(fileNames[operation],() => confirmFiles(operation,[row]),
            row.cloud ? "cloud-delete" : "trash","rp-trash-action");
        remove.disabled = running;
        const more = iconButton("Actions for " + row.title,() => options(row),"more","rp-more");
        more.setAttribute("aria-haspopup","dialog");
        secondary.append(remove,more);
        actions.append(secondary);
        item.append(graphic,main,states,actions);
        row.trigger = more;
        row.indicator = indicator;
        return item;
    }

    function empty(message, action, callback) {
        const box = node("div","","rp-empty");
        box.append(icon("document"),node("h3",message));
        if (!rows.length && action === "Browse Recipes") {
            box.append(node("p","Generate a PDF from one of your saved recipes to access it here."));
        }
        if (action) box.append(button(action,callback));
        results.replaceChildren(box);
    }

    function updateCandidates(visible) {
        candidates = visible.filter(row => canPick(row) &&
            (state !== "recipes" || !collapsedRecipes.has(row.recipe_group)));
        const ids = new Set(candidates.map(row => row.id));
        for (const id of selection) if (!ids.has(id)) selection.delete(id);
        selectionBar();
    }

    function render() {
        hideTooltip();
        description.textContent = state === "recipes" ? "Browse the original and generated PDFs for each saved recipe." :
            state === "unlinked" ? "These PDFs have no link to a saved recipe. A healthy PDF can still open without a recipe link." :
            state === "duplicates" ? "Originals and generated PDFs are checked separately. Possible matches use the saved recipe, or the filename for unlinked PDFs. Exact matches have identical file contents." :
            libraryDescription;
        const query = text(search.value);
        const selected = filterFields.filter(field => field.value).length;
        const count = find("[data-filters] span");
        count.hidden = !selected;
        count.textContent = selected;
        find("[data-clear]").hidden = !selected && !query && state === "all";
        find("[data-total]").textContent = rows.length;
        const matching = rows.filter(row => {
            if (query && !row.search.includes(query)) return false;
            if (site.value && site.value !== row.site) return false;
            const location = row.local && row.cloud ? "both" : row.local ? "local" : row.cloud ? "cloud" : "missing";
            if (storage.value && location !== storage.value && !(storage.value === "missing" && health(row) === "missing")) return false;
            if (match.value && !hasMatch(row,match.value)) return false;
            if (cloudFilter.value && row.cloud_state !== cloudFilter.value) return false;
            if (kind.value === "link" && !active(row) || kind.value === "public" && !row.public_url ||
                    kind.value === "expired" && status(row) !== "Expired") return false;
            if (condition.value && condition.value !== health(row)) return false;
            if (docType.value && docType.value !== row.kind) return false;
            if (checked.value && dayKey(localDate(row.health?.checked)) !== checked.value) return false;
            const day = dayKey(row.date);
            return (!from.value || day && day >= from.value) && (!to.value || day && day <= to.value);
        });
        const trashMode = state === "trash";
        const inState = (row,key) => {
            if (key === "unlinked") return missingRecipeLink(row);
            if (key === "attention") return attention(row);
            if (key === "duplicates") return matches(row).some(groupVisible);
            return key === "all" || key === "recipes" || status(row).toLowerCase() === key;
        };
        const removed = recycle.filter(r => !query || r.search.includes(query));
        for (const tab of root.querySelectorAll("[data-state]")) {
            tab.setAttribute("aria-pressed", String(tab.dataset.state === state));
            if (tab.dataset.state === "recipes") {
                const count = new Set(matching.map(row => row.recipe_group).filter(Boolean)).size;
                tab.querySelector("span").textContent = count;
                tab.title = "Group PDFs by recipe · " + count + (count === 1 ? " recipe" : " recipes");
                continue;
            }
            const count = tab.dataset.state === "trash" ? removed.length :
                matching.filter(row => inState(row,tab.dataset.state)).length;
            tab.querySelector("span").textContent = count;
            if (tab.dataset.state === "unlinked") tab.classList.toggle("rp-has-broken-links",count > 0);
        }
        const visible = (trashMode ? removed : matching.filter(row => inState(row,state))).sort(compare);
        // Default to bulk tools only in views with multiple items to manage.
        selecting ??= (trashMode || state === "duplicates") && visible.length > 1;
        updateCandidates(visible);
        summary();
        toolsButton.disabled = scan.disabled = detect.disabled = running || !rows.length;
        tools.hidden = find("[data-filters]").hidden = trashMode;
        if (tools.hidden || toolsButton.disabled) closeTools();
        find(".rp-trash-info").hidden = !trashMode;
        find("[data-empty-trash]").disabled = !recycle.length || !!query || running;
        trashUnlinked.hidden = state !== "unlinked" || selecting;
        trashUnlinked.disabled = running || !visible.length;
        trashUnlinked.querySelector("span").textContent = visible.length;
        trashUnlinked.onclick = trashUnlinked.hidden ? null :
            () => confirmFiles("trash",visible,"Move matching PDFs in Broken Links to Trash?");
        if (state === "duplicates") renderGroups(visible);
        else if (state === "recipes") renderRecipes(visible);
        else results.replaceChildren(...visible.map(card));
        if (trashMode && !recycle.length) empty("Your Trash is empty. Removed PDFs will appear here for 30 days.");
        else if (state === "duplicates" && !visible.length && !query && !selected) {
            empty(duplicateData.last ? "No duplicate groups need review." : "Scan your PDFs to find exact and possible duplicates.",
                "Scan PDFs",() => detect.click());
        } else if (!inventory().length) empty("No recipe PDFs yet","Browse Recipes",() => back("all"));
        else if (state === "unlinked" && !visible.length && !query && !selected) {
            empty("All PDFs are linked to saved recipes.","View All PDFs",clear);
        } else if (!visible.length) empty(from.value && to.value && from.value > to.value ?
            "Choose an end date on or after the start date." : "No matching PDFs found.","Clear Filters",clear);
        clearTimeout(expiryTimer);
        const next = Math.min(...rows.filter(active).map(row => Date.parse(row.link.expires_at)));
        if (Number.isFinite(next)) expiryTimer = setTimeout(render, Math.min(2147483647,next-Date.now()+100));
    }

    function clear() {
        for (const field of [search,...filterFields]) field.value = "";
        selection.clear();
        if (state !== "all") selecting = false;
        state = "all";
        render();
        search.focus();
    }

    function show(title,row) {
        hideTooltip();
        if (!dialog.open) dialogTrigger = document.activeElement;
        focusRow = row;
        dialog.classList.remove("rp-wide");
        find("#rpDialogTitle").textContent = title;
        error.hidden = true;
        body.replaceChildren(node("h4",row.title));
        if (!dialog.open) dialog.showModal();
        dialog.scrollTop = 0;
        find("[data-close]").focus({preventScroll:true});
    }

    function facts(fields) {
        const dl = node("dl");
        for (const [key,value] of Object.entries(fields)) {
            if (value) dl.append(node("dt",key),node("dd",value));
        }
        return dl;
    }

    function footer(...actions) {
        const bar = node("footer");
        bar.append(button(actions.length ? "Cancel" : "Done", () => dialog.close()), ...actions);
        body.append(bar);
    }

    function options(row) {
        show("PDF actions", row);
        const actions = node("div","","rp-menu");
        actions.append(node("strong","Document"));
        if (accessible(row)) actions.append(openLink(row,"Open PDF",accessible(row)),
            button("Preview PDF", () => compareFiles([row]), "eye"));
        if (generated(row) && row.local && !blocked(row,"local") && row.cloud_state !== "private")
            actions.append(link("Open Local PDF",row.view,"external-link"));
        const verify = button("Check PDF Health", () => run({action:"scan",ids:[row.id]}),"shield-check");
        verify.disabled = running;
        if (row.storage !== "cloud" && row.view && !blocked(row,"local")) {
            const download = link("Download PDF",row.view + "&download=1","download");
            download.download = row.filename;
            actions.append(download);
        }
        if (row.recipe) actions.append(recipeLink(row));
        if (row.site) actions.append(link("View Original Source",row.recipe,"external-link"));
        actions.append(button("PDF Details", () => details(row),"document"),
            button("Rename PDF", () => rename(row),"document"),node("strong","Health & maintenance"),
            verify,button("View Validation Details", () => healthDetails(row),"shield-check"));
        if (canRepair(row)) actions.append(button("Repair PDF",() => preview([row]),"check"));
        const group = matches(row)[0];
        if (group) actions.append(button("Compare Duplicates",() => compareGroup(group),"image-copy"));
        actions.append(node("strong","Sharing"),button("Manage Sharing", () => manage(row),"link"));
        if (!row.public_url && row.can_publish && row.cloud_state !== "private" && !blocked(row,"local")) {
            actions.append(button("Create Public Link", () => publish(row),"cloud-upload"));
        }
        if (active(row)) actions.append(button("Revoke Share Link", () => revoke(row),"lock","rp-danger"));
        actions.append(node("strong","File management"));
        if (row.local && row.cloud) actions.append(
            button("Remove Local Copy",() => confirmFiles("remove_local",[row]),"document"),
            button("Remove Cloudflare Copy",() => confirmFiles("remove_cloud",[row]),"cloud-upload"));
        if (row.cloud) {
            const remove = button(fileNames.trash_cloud,() => confirmFiles("trash_cloud",[row]),"cloud-delete","rp-danger");
            remove.disabled = running;
            actions.append(remove);
        }
        actions.append(button("Move to Trash",() => confirmFiles("trash",[row]),"trash","rp-danger"));
        body.append(actions);
    }

    function details(row) {
        show("PDF Details",row);
        body.append(badge(row), facts({
            "Original filename":row.filename, "Size":size(row.size),
            "Last modified":row.storage !== "cloud" && stamp(row.modified), "Uploaded":stamp(row.uploaded),
            "Recipe":missingRecipeLink(row) && "No linked recipe",
            "Source":row.site, "Storage":storageLabel(row), "Cloud status":cloudLabels[row.cloud_state],
            "Permanent link":row.public_url && "Cloudflare · No expiration",
            "Link created":stamp(row.link?.created_at), "Link expires":stamp(row.link?.expires_at)
        }));
        footer();
    }

    async function copy(row, url = row.public_url || active(row)?.share_url) {
        if (!url || blocked(row, url === row.public_url ? "public" : "app") ||
            (url === row.public_url && ["pending","failed","outdated","missing"].includes(row.cloud_state))) return manage(row);
        if (generated(row) && url === row.public_url) {
            try {
                url = await window.recipePublication.lookup({id:row.id, url:row.recipe}, csrf);
                if (!url) return notify("Open PDF to check the saved document before copying.");
            } catch {
                return notify("Could not check the saved link. Reload the library and try again.");
            }
        }
        try {
            await navigator.clipboard.writeText(url);
            if (dialog.open) dialog.close();
            notify("PDF link copied.");
        } catch {
            show("Copy link",row);
            const input = node("input");
            input.readOnly = true;
            input.value = url;
            input.setAttribute("aria-label","Share link");
            body.append(node("p","Select and copy the link below."),input);
            footer();
            input.select();
        }
    }

    function linkField(row, label, url) {
        const dest = url === row.public_url ? "public" : "app";
        if (blocked(row,dest) || (dest === "public" && ["pending","failed","outdated","missing"].includes(row.cloud_state))) {
            body.append(node("strong",label),node("p","Copy disabled. " + (row.health?.checks?.[dest]?.message ||
                "Check or update this PDF before sharing it."),"rp-reason"));
            return;
        }
        const group = node("div","","rp-link");
        const input = node("input");
        input.readOnly = true;
        input.value = url;
        input.setAttribute("aria-label",label);
        group.append(input,button("Copy", () => copy(row,url)));
        body.append(node("strong",label),group);
    }

    function manage(row) {
        show("Manage Sharing", row);
        const token = active(row);
        body.append(badge(row));
        body.append(node("h4","Permanent Cloudflare link"));
        if (row.public_url) {
            linkField(row,"Public Cloudflare link",row.public_url);
            body.append(node("p","Anyone with this URL can open the PDF. It has no expiration. Removing the cloud copy stops access at this URL."));
            if (generated(row) && row.cloud_state !== "synced") {
                body.append(button("Verify and update PDF", () => {
                    dialog.close();
                    window.recipePublication.open({id:row.id},csrf,notify,{navigate:false});
                },"cloud-upload","rp-accent"));
            }
        } else if (row.cloud_state === "private") {
            body.append(node("p","This PDF is excluded from automatic publishing."));
        } else if (row.can_publish && !blocked(row,"local")) {
            body.append(node("p","Publish a public copy with no expiration. Anyone with the URL can view it."),
                button("Create Public Link", () => publish(row),"cloud-upload","rp-accent"));
        } else {
            body.append(node("p","Permanent sharing requires a valid PDF linked to a saved recipe."));
        }
        if (generated(row) && !row.cloud && row.local) {
            const excluded = row.cloud_state === "private";
            body.append(button(excluded ? "Allow publishing" : "Keep out of cloud sync", () => guard(async () => {
                await window.recipePublication.request({id:row.id, preference:excluded ? "manual" : "private"},csrf);
                window.recipePublication.changed();
                await load();
                const current = rows.find(item => item.id === row.id);
                if (current) manage(current);
                else dialog.close();
            }),"lock"));
        }
        body.append(node("h4","Temporary AI Pantry link"));
        if (row.public_url) body.append(node("p","Expiration and revocation apply only to the AI Pantry link."));
        if (token) {
            linkField(row,"AI Pantry link",token.share_url);
            body.append(facts({"Created":stamp(token.created_at),"Expires":stamp(token.expires_at),
                "Download option":token.allow_download ? "Enabled" : "Disabled"}));
        }
        if (token || !row.local || blocked(row,"local") || !row.view) {
            if (!token) body.append(node("p","A readable local copy is needed to create an AI Pantry link."));
            if (token) body.append(button("Revoke Share Link", () => revoke(row),"lock","rp-danger"));
            footer();
            return;
        }
        const days = node("select");
        for (const n of [1,7,30]) days.add(new Option(n + (n === 1 ? " day" : " days"),n));
        days.value = "30";
        const expiration = node("label","Link expiration");
        expiration.append(days);
        const allow = node("input");
        allow.type = "checkbox";
        allow.checked = true;
        const downloads = node("label","","rp-check");
        downloads.append(allow,"Enable download link");
        body.append(node("p","Anyone with this link can view the PDF until it expires or you revoke it."),
            expiration,downloads,node("p","People who can view a PDF may still save a copy from their browser."));
        footer(button("Create Share Link", () => post(row,"share",{expires_days:Number(days.value),
            allow_download:allow.checked},"Creating link…"),"link","rp-primary"));
    }

    function publish(row) {
        if (generated(row)) {
            return guard(async () => {
                const data = await window.recipePublication.request({id:row.id, action:"review"}, csrf);
                if (!data.confirmation) throw new Error("This link changed. Refresh the library.");
                show("Create public link?",row);
                body.append(node("p",data.confirmation.existing_export
                    ? "The saved menu entry is incomplete. Publish the existing PDF exactly as it is? Anyone with the permanent link can see everything in this file."
                    : "Publish the saved recipe on Cloudflare? Anyone with the link can view it without signing in. The link has no expiration. Future updates use the same URL. Recipe notes and unsaved changes stay private."));
                footer(button("Upload and publish", () => guard(async () => {
                    const message = node("p","Publishing and verifying PDF…");
                    message.setAttribute("role","status");
                    body.append(message);
                    const result = await window.recipePublication.request({id:row.id,approval:data.confirmation.approval}, csrf);
                    if (!result.ok) throw new Error("The document changed. Please try again.");
                    window.recipePublication.changed();
                    await load();
                    const refreshed = rows.find(item => item.id === row.id);
                    if (refreshed) manage(refreshed);
                    else dialog.close();
                }),"cloud-upload","rp-primary"));
            });
        }
        show("Create public link?",row);
        body.append(node("p","This uploads the PDF to Cloudflare R2. Anyone with the public URL can open it. The public URL has no automatic expiration and cannot be revoked here."));
        footer(button("Upload and publish", () => post(row,"cloudflare_upload",{},"Uploading PDF…"),"cloud-upload","rp-primary"));
    }

    function revoke(row) {
        show("Revoke share link?",row);
        body.append(node("p","The AI Pantry link will stop working for everyone who received it."));
        if (row.public_url) body.append(node("strong","The public Cloudflare URL will remain accessible."));
        footer(button("Revoke Share Link", () => post(row,"share/revoke",{token:row.link.token},"Revoking link…"),"lock","rp-danger"));
    }

    async function post(row, action, fields, progress) {
        if (busy) return;
        if (running) {
            error.hidden = false;
            error.textContent = "Wait for the current PDF check or repair to finish.";
            return;
        }
        busy = true;
        body.inert = true;
        find("[data-close]").disabled = true;
        error.hidden = true;
        const pending = node("p",progress);
        pending.setAttribute("role","status");
        body.after(pending);
        try {
            const response = await fetch("/pdfs/" + action, {
                method:"POST", headers:{...headers,"Content-Type":"application/json"},
                body:JSON.stringify({pdf_filename:row.filename,storage:row.storage,...fields}),
            });
            const data = await response.json();
            if (!response.ok || !data.ok) throw new Error(data.error || "Could not update sharing.");
            if (action === "share" || action === "cloudflare_upload") row.health = {};
            else if (row.health?.checks) {
                delete row.health.checks.app;
                row.health.steps = [];
                if (row.health.status === "broken") row.health = {};
            }
            if (action === "share") {
                row.link = data;
                row.expired = false;
                manage(row);
            } else if (action === "cloudflare_upload") {
                row.public_url = data.pdf_public_url;
                row.uploaded = data.uploaded_at;
                manage(row);
            } else {
                row.link = null;
                row.expired = false;
                dialog.close();
                notify(row.public_url ? "App link revoked. The public URL is unchanged." : "Share link revoked.");
            }
            render();
        } catch (err) {
            error.hidden = false;
            error.textContent = err instanceof SyntaxError ? "Check your connection and reopen Recipe PDFs to verify the change." : err.message;
        } finally {
            pending.remove();
            body.inert = false;
            busy = false;
            find("[data-close]").disabled = false;
            if (dialog.open) find("[data-close]").focus();
            flushPublication();
        }
    }

    const fileNames = {trash:"Move to Trash", restore:"Restore", delete:"Delete Permanently",
        trash_cloud:"Delete Cloud Copy & Move to Trash",
        remove_local:"Remove Local Copy",remove_cloud:"Remove Cloudflare Copy"};
    const messages = {
        trash:"You can restore these PDFs for 30 days. The files stay in place and existing links can still work.",
        trash_cloud:"Delete the Cloudflare copy and move the PDF to Trash for 30 days. The public Cloudflare URL will stop working. Restore brings the PDF back locally without republishing it.",
        restore:"Restore the library entries and any missing local files from verified recovery copies. Expired or revoked links stay disabled.",
        delete:"This cannot be undone. The selected files and their Trash backups will be deleted. Active app links will be revoked and deleted Cloudflare URLs will stop working.",
        remove_local:"The local file will be removed. The verified Cloudflare copy and its public URL will remain available.",
        remove_cloud:"The public Cloudflare URL will stop working. The local copy and its AI Pantry links will remain available.",
    };
    function summary() {
        const shared = rows.filter(row => status(row) === "Shared").length;
        const pending = rows.filter(row => !attention(row) && health(row) !== "healthy").length;
        const groupCount = groups.filter(g => !g.review).length;
        find("[data-stats]").textContent = [rows.length + " PDFs",rows.length - pending - rows.filter(attention).length + " healthy",
            rows.filter(attention).length + " need attention",pending + " unverified or unchecked",
            rows.filter(missingRecipeLink).length + " without a recipe link",
            shared + " shared",rows.filter(row => status(row) === "Private").length + " private",
            groupCount + (groupCount === 1 ? " duplicate group" : " duplicate groups"),(size(duplicateData.savings) || "0 B") +
            " potentially recoverable",recycle.length + " in Trash"].join(" · ");
        find("[data-scan-date]").textContent = duplicateData.last ? "Last duplicate scan · " + stamp(duplicateData.last) +
            (duplicateData.unchecked ? " · " + duplicateData.unchecked + " pending" : "") : "No duplicate scan yet.";
    }

    function hasMatch(row,value) {
        const all = matches(row);
        if (value === "unchecked") return !reviewedIds.has(row.id);
        if (value === "unique") return reviewedIds.has(row.id) && !all.length && health(row) === "healthy";
        if (value === "reviewed") return all.some(g => g.review);
        return all.some(g => !g.review && g.type === value);
    }

    function groupVisible(g) {
        return match.value === "reviewed" ? !!g.review : !g.review && (!match.value || match.value === g.type);
    }

    const checkRows = items => run({action:"scan",ids:items.map(r => r.id)});
    const members = g => rows.filter(r => g.ids.includes(r.id));
    const compareGroup = g => compareFiles(members(g),g);
    const accessible = row => row.view && !blocked(row,row.local ? "local" : "public") ?
        row.view : row.health?.checks?.public?.status === "healthy" ? row.public_url : "";

    function renderRecipes(visible) {
        const recipes = new Map();
        const unlinked = [];
        for (const row of visible) {
            if (!row.recipe_group) {
                unlinked.push(row);
                continue;
            }
            if (!recipes.has(row.recipe_group)) recipes.set(row.recipe_group, []);
            recipes.get(row.recipe_group).push(row);
        }
        // Keep unmatched files accessible without inferring a recipe from the filename.
        if (unlinked.length) recipes.set(null,unlinked);
        results.replaceChildren();
        for (const [key,items] of recipes) {
            const first = items[0];
            const panel = node("details","","rp-group rp-recipe");
            panel.open = !collapsedRecipes.has(key);
            panel.ontoggle = () => {
                if (!panel.isConnected || panel.open === !collapsedRecipes.has(key)) return;
                if (panel.open) collapsedRecipes.delete(key);
                else {
                    collapsedRecipes.add(key);
                    for (const box of panel.querySelectorAll("[data-pick-id]")) box.checked = false;
                }
                updateCandidates(visible);
            };
            const title = key ? first.recipe_title : "Unlinked PDFs";
            const heading = node("summary",title + " · " + items.length + (items.length === 1 ? " PDF" : " PDFs"));
            if (key && new Set(items.map(row => row.kind)).size > 1) {
                heading.append(node("span","Related documents","rp-tag"));
            }
            const tools = node("div","","rp-group-tools");
            const sites = [...new Set(items.map(row => row.site).filter(Boolean))];
            tools.append(node("p",key ? sites.join(" · ") : "These PDFs have no saved recipe link."));
            if (key && items.length > 1) {
                tools.append(button("Compare PDFs",() => compareFiles(items),"image-copy","rp-accent"));
            }
            tools.append(button(items.length === 1 ? "Check PDF Health" : "Check group health",
                () => checkRows(items),"shield-check"));
            panel.append(heading,tools,...items.map(card));
            results.append(panel);
        }
    }

    function renderGroups(visible) {
        results.replaceChildren();
        const seen = new Set();
        for (const row of visible) {
            for (const group of matches(row).filter(groupVisible)) {
                if (seen.has(group.id)) continue;
                seen.add(group.id);
                const members = visible.filter(r => group.ids.includes(r.id));
                const panel = node("details","","rp-group");
                panel.open = true;
                const count = members.length === group.ids.length ? members.length : members.length + " of " + group.ids.length;
                const heading = node("summary",row.title + " · " + count + " documents");
                const tag = node("span",group.review ? "Reviewed" : groupNames[group.type],"rp-tag");
                tag.dataset.matchKind = group.type;
                heading.append(tag);
                const tools = node("div","","rp-group-tools");
                tools.append(node("p",group.why.join(" · ")),button("Compare PDFs",() => compareGroup(group),"image-copy","rp-accent"),
                    button("Check group health",() => checkRows(members),"shield-check"));
                panel.append(heading,tools);
                for (const item of members) {
                    const documentCard = card(item);
                    if (group.keep === item.id) documentCard.querySelector(".rp-text").append(node("strong",keepLabel(group),"rp-keep"));
                    panel.append(documentCard);
                }
                results.append(panel);
            }
        }
    }

    function compareFiles(items,group) {
        show(items.length === 1 ? "Preview PDF" : "Compare Recipe PDFs",items[0]);
        dialog.classList.add("rp-wide");
        body.replaceChildren();
        if (group) body.append(node("p",group.why.join(" · ")));
        if (group && !group.keep) body.append(node("strong","Manual review recommended","rp-reason"));
        const grid = node("div","","rp-comparison");
        for (const row of items) {
            const col = node("section","","rp-result");
            const heading = node("div"), view = node("div","","rp-compare-tools");
            const actions = node("div","","rp-compare-tools");
            heading.append(node("h4",row.title),node("p",docLabel(row)));
            if (group?.keep === row.id) {
                const recommendation = node("p");
                recommendation.append(node("strong",keepLabel(group),"rp-keep")," · " + group.reasons.join(" · "));
                heading.append(recommendation);
            }
            col.append(heading,view);
            const url = accessible(row);
            if (url) {
                const previewButton = button("Preview PDF",() => {
                    const frame = node("iframe");
                    frame.title = row.title + " preview";
                    frame.loading = "lazy";
                    frame.referrerPolicy = "no-referrer";
                    frame.src = url;
                    previewButton.replaceWith(frame);
                },"eye");
                view.append(previewButton,link("Open PDF",url,"external-link"));
                if (items.length === 1) previewButton.click();
            } else view.append(node("p",row.health?.message || "Preview unavailable.","rp-reason"));
            const checks = row.health?.checks || {};
            const condition = (dest,fallback) => labels[checks[dest]?.status] || fallback;
            col.append(facts({
                "Filename":row.filename,"Website":row.site,"Created":stamp(row.created),
                "Modified":stamp(row.modified),"Uploaded":stamp(row.uploaded),
                "Size":size(row.size),"Pages":checks.local?.pages || checks.cloud?.pages,
                "Health":labels[health(row)],"Checked":stamp(row.health?.checked),
                "Storage":row.local && row.cloud ? "Local and Cloudflare" : row.local ? "Local" : row.cloud ? "Cloudflare" : "Missing",
                "Local":condition("local",row.local ? "Available" : "Missing"),
                "Cloudflare":condition("cloud",row.cloud ? "Not checked" : "None"),
                "Public URL":condition("public",row.public_url ? "Not checked" : "None"),
                "AI Pantry link":active(row) ? condition("app","Active") : row.expired ? "Expired" : "None",
                "Match":group && groupNames[group.type],
            }));
            if (row.site) actions.append(link(row.recipe,row.recipe,"external-link"));
            if (row.recipe) actions.append(recipeLink(row));
            if (url) actions.append(button("Download",() => download([row]),"download"));
            actions.append(button("Check PDF Health",() => checkRows([row]),"shield-check"));
            if (canRepair(row)) actions.append(button("Repair PDF",() => preview([row]),"check"));
            if (active(row) || row.public_url) actions.append(button("Manage Sharing",() => manage(row),"link"));
            const kept = group?.protected && group.keep === row.id;
            if (group) actions.append(button(kept ? "Undo keep" : "Keep This PDF",() => change({
                action:"review",group:group.id,choice:kept ? "unprotect" : "protect",id:row.id
            },kept ? "Keep choice removed." : "Keep choice saved. No files were removed."),"check"));
            if (!kept) actions.append(button("Move to Trash",() => confirmFiles("trash",[row]),"trash","rp-danger"));
            col.append(actions);
            grid.append(col);
        }
        body.append(grid);
        if (group) {
            const review = choice => change({action:"review",group:group.id,choice},"Review saved.");
            const tools = node("div","","rp-compare-tools");
            if (group.review) tools.append(button("Undo review",() => review("undo")));
            else tools.append(button("Mark as reviewed",() => review("reviewed")),
                button(items.length === 2 ? "Keep both" : "Keep all",() => review("keep")),
                button("Dismiss match",() => review("dismiss")));
            tools.append(button("Done",() => dialog.close(),null,"rp-primary"));
            body.append(tools);
        } else footer();
    }

    async function requestFiles(payload) {
        const response = await fetch("/pdfs/management", {method:"POST",cache:"no-store",
            headers:{...headers,"Content-Type":"application/json","X-CSRF-Token":csrf},body:JSON.stringify(payload)});
        if (!response.ok || response.redirected) {
            const failure = await response.json().catch(() => ({}));
            throw new Error(failure.error || "Refresh Recipe PDFs and try again.");
        }
        return response;
    }

    async function guard(action) {
        if (busy || running) return;
        busy = true;
        body.inert = true;
        find("[data-close]").disabled = true;
        error.hidden = true;
        try { await action(); }
        catch (err) {
            if (dialog.open) {
                error.textContent = err.message;
                error.hidden = false;
            } else notify(err.message);
        } finally {
            busy = body.inert = find("[data-close]").disabled = false;
            if (dialog.open) find("[data-close]").focus({preventScroll:true});
            flushPublication();
        }
    }

    async function change(payload,message) {
        await guard(async () => {
            await requestFiles(payload);
            dialog.close();
            selection.clear();
            await load();
            notify(message);
        });
    }

    function rename(row) {
        show("Rename PDF",row);
        const label = node("label","Display title"), input = node("input");
        input.value = row.title;
        input.maxLength = 150;
        label.append(input);
        body.append(node("p",row.filename),label,node("p","The recipe title, filename and sharing links will stay the same."));
        const save = () => change({action:"rename",ids:[row.id],title:input.value},"PDF renamed.");
        input.onkeydown = event => { if (event.key === "Enter") save(); };
        footer(button("Save Changes",save,"check","rp-primary"));
        input.select();
    }

    async function download(items) {
        await guard(async () => {
            const response = await requestFiles({action:"download",ids:items.map(r => r.id)});
            const href = URL.createObjectURL(await response.blob());
            const anchor = node("a");
            anchor.href = href;
            anchor.download = "recipe-pdfs.zip";
            anchor.click();
            setTimeout(() => URL.revokeObjectURL(href),60000);
        });
    }

    function showFailures(results) {
        for (const item of results) if (item.message) {
            body.append(node("p",item.title + " — " + item.message,"rp-reason"));
        }
    }

    async function confirmFiles(operation,items,heading = fileNames[operation]) {
        if (busy || running || !items.length) return;
        show(heading,items[0]);
        body.replaceChildren(node("p","Checking files, links and dependencies…"));
        await guard(async () => {
            const response = await requestFiles({action:"preview",operation,ids:items.map(r => r.id)});
            const {plans,results:skips} = await response.json();
            body.replaceChildren();
            showFailures(skips);
            if (!plans.length) {footer();return;}
            const total = plans.reduce((n,p) => n + p.size,0);
            body.append(node("strong",plans.length + (plans.length === 1 ? " PDF" : " PDFs") + " · " + (size(total) || "Size unknown")),
                node("p",messages[operation], ["delete","trash_cloud"].includes(operation) ? "rp-reason" : ""));
            body.append(facts({"Local copies":String(plans.filter(p => p.local).length),
                "Cloud copies":String(plans.filter(p => p.cloud).length),
                "Public URLs":String(plans.filter(p => p.public).length),
                "Active app links":String(plans.reduce((n,p) => n + p.links,0))}));
            for (const plan of plans) {
                const box = node("div","","rp-result");
                box.append(node("strong",plan.title),node("p",[docLabel(plan),size(plan.size),
                    plan.local && "Local",plan.cloud && "Cloudflare",plan.public && "Public URL",
                    plan.links && "App link",plan.unknown && "Cloud copy unverified"].filter(Boolean).join(" · ")));
                if (plan.restore_cloud) box.append(node("p",
                    "This will restore the missing Cloudflare PDF and make its public URL available again.","rp-reason"));
                if (plan.resume_cloud_trash) box.append(node("p",
                    "The cloud copy is already gone. Finish moving the verified backup to Trash."));
                if (operation === "trash_cloud" && plan.links) box.append(node("p",
                    "Existing AI Pantry links are separate and may still work. Revoke them in Manage Sharing to stop access.","rp-reason"));
                if (operation === "restore" && plan.cloud_deleted) box.append(node("p",
                    "This PDF will be restored locally. The Cloudflare copy will stay deleted."));
                body.append(box);
            }
            body.append(node("p","Your saved recipes will be kept."));
            footer(button(fileNames[operation],() => guard(async () => {
                const title = node("strong","Applying changes…");
                title.setAttribute("role","status");
                const meter = node("progress");
                meter.max = plans.length;
                body.replaceChildren(title,meter);
                const outcomes = [...skips];
                for (let start=0; start<plans.length; start+=10) {
                    const batch = plans.slice(start,start+10);
                    const request = await requestFiles({action:"apply",operation,confirm:true,ids:batch.map(p => p.id),
                        approvals:Object.fromEntries(batch.map(p => [p.id,p.approval]))});
                    outcomes.push(...(await request.json()).results);
                    meter.value = outcomes.length - skips.length;
                    title.textContent = meter.value + " of " + plans.length + " processed";
                }
                const counts = ["completed","skipped","failed"].map(key =>
                    outcomes.filter(o => o.status === key).length + " " + key).join(" · ");
                selection.clear();
                selecting = false;
                progress.hidden = true;
                await load();
                find("#rpDialogTitle").textContent = "Operation summary";
                body.replaceChildren(node("strong",items.length + " selected"),node("p",counts));
                showFailures(outcomes);
                if (operation === "trash_cloud" && outcomes.every(o => o.status === "completed")) {
                    body.append(node("p","Cloud copy deleted. You can restore the PDF from Trash for 30 days."));
                }
                if (operation === "restore") body.append(node("p","Recreate expired or revoked links in Manage Sharing."));
                footer();
            }),operation === "restore" ? "check" : "trash",operation === "restore" ? "rp-primary" : "rp-danger"));
        });
    }

    function selectionBar() {
        mode.setAttribute("aria-pressed",String(selecting));
        mode.textContent = selecting ? "Done selecting" : "Select";
        mode.disabled = running;
        const trashMode = state === "trash";
        const chosen = picked(), repairable = chosen.filter(canRepair);
        find(".rp-selection").hidden = !selecting && !chosen.length && !(state === "attention" && candidates.length);
        find("[data-select-label]").textContent = selecting ? "Select visible PDFs" : "Select repairable PDFs";
        selectAll.disabled = running || !candidates.length;
        selectAll.checked = selection.size > 0 && selection.size === candidates.length;
        selectAll.indeterminate = selection.size > 0 && !selectAll.checked;
        bulk.hidden = trashMode || (selecting && !repairable.length);
        bulk.disabled = running || !repairable.length;
        bulk.textContent = "Repair Selected" + (repairable.length ? " (" + repairable.length + ")" : "");
        find("[data-pick]").hidden = !selecting || trashMode;
        const commands = find("[data-commands]");
        commands.replaceChildren();
        commands.hidden = !chosen.length;
        find("[data-selected]").textContent = chosen.length ? chosen.length + " selected · " +
            (size(chosen.reduce((n,row) => n + (row.size || 0),0)) || "Size unknown") : "";
        if (!chosen.length) return;
        if (!trashMode) {
            commands.append(button("Check Health",() => checkRows(chosen),"shield-check"),
                button("Download ZIP",() => download(chosen),"download"));
            if (chosen.length > 1) commands.append(button("Compare",() => compareFiles(chosen),"image-copy"));
        } else commands.append(button("Restore Selected",() => confirmFiles("restore",chosen),"check"));
        const op = trashMode ? "delete" : "trash";
        commands.append(button(fileNames[op],() => confirmFiles(op,chosen),"trash","rp-danger"),
            button("Clear Selection",() => {selection.clear();render();}));
    }

    function healthDetails(row) {
        show("PDF Health Details",row);
        const report = row.health || {};
        const checks = report.checks || {};
        body.append(facts({
            "Recipe link":missingRecipeLink(row) && "No linked recipe",
            "Document":docLabel(row), "Health":labels[health(row)], "File size":size(row.size),
            "Last checked":stamp(report.checked) || "Not checked", "Last healthy":stamp(report.last_success),
            "Last repair":report.repair && stamp(report.repair.at) + " · " + report.repair.outcome,
        }));
        if (report.repair?.message) body.append(node("p",report.repair.message));
        const technical = {};
        for (const [key,check] of Object.entries(checks)) {
            const box = node("div","","rp-result");
            box.dataset.health = check.status;
            const stateName = labels[check.status] || (check.status === "expired" ? "Expired" : "Revoked");
            box.append(node("strong",places[key] + " · " + stateName),node("p",check.message));
            const info = [size(check.size),check.pages && check.pages + (check.pages === 1 ? " page" : " pages")].filter(Boolean);
            if (info.length) box.append(node("p",info.join(" · ")));
            if (check.http) technical["Public response"] = "HTTP " + check.http;
            if (check.code) technical[places[key]] = check.code;
            body.append(box);
        }
        if (!report.checked) body.append(node("p","Check the available copies and links without changing any files."));
        if (attention(row)) {
            const advice = canRepair(row) ? repairNames[report.steps[0]] + ". Review the changes before confirming." :
                "Automatic repair is unavailable. Review the source document, storage permissions or link settings.";
            body.append(node("strong","Recommended action"),node("p",advice));
            if (row.recipe) body.append(recipeLink(row));
        }
        if (row.public_url || active(row)) body.append(button("Manage Sharing",() => manage(row),"link"));
        if (report.checked || report.history?.length) {
            const detail = node("details");
            detail.append(node("summary","Technical details and history"),
                facts({...technical,Validator:report.validation_version}));
            for (const entry of report.history || []) {
                detail.append(node("p",[stamp(entry.checked),labels[entry.status],entry.repair].filter(Boolean).join(" · ")));
            }
            body.append(detail);
        }
        const verify = button(report.checked ? "Check Again" : "Check PDF Health",
            () => run({action:"scan",ids:[row.id]}));
        verify.disabled = running;
        const repair = button("Repair PDF",() => preview([row]),null,"rp-primary");
        repair.disabled = running;
        footer(verify,...(canRepair(row) ? [repair] : []));
    }

    async function requestHealth(payload) {
        const response = await fetch("/pdfs/health", {
            method:"POST", cache:"no-store",
            headers:{...headers,"Content-Type":"application/json","X-CSRF-Token":csrf},
            body:JSON.stringify(payload),
        });
        if (!response.ok || response.redirected) {
            const message = await response.json().catch(() => ({}));
            throw new Error(message.error || "Reopen Recipe PDFs and try again.");
        }
        return response;
    }

    async function preview(selectedRows) {
        if (running || busy || !selectedRows.length) return;
        const row = selectedRows[0];
        show("Review repairs", row);
        body.replaceChildren(node("p","Checking repair options…"));
        busy = true;
        find("[data-close]").disabled = true;
        try {
            const res = await requestHealth({action:"preview",ids:selectedRows.map(r => r.id)});
            const {plans,skipped} = await res.json();
            body.replaceChildren();
            if (skipped) body.append(node("p",skipped + " skipped. These documents have changed or cannot be safely replaced."));
            if (!plans.length) {
                footer();
                return;
            }
            find("#rpDialogTitle").textContent = "Repair " + plans.length + (plans.length === 1 ? " PDF?" : " PDFs?");
            for (const plan of plans) {
                const box = node("div","","rp-result");
                box.append(node("strong",plan.title + " · " + docLabel(plan)),node("p",plan.issue));
                const list = node("ul");
                for (const step of plan.steps) list.append(node("li",step));
                box.append(list);
                if (plan.app_link) box.append(node("p","Existing AI Pantry links will serve the replacement."));
                if (plan.public) box.append(node("p","Anyone with the public URL may access the repaired copy."));
                body.append(box);
            }
            body.append(node("p","AI Pantry validates replacements and backs up existing files before replacing them. No AI calls are needed." +
                (plans.some(plan => plan.public || plan.cloud) ? " Cloudflare requests and storage may incur fees." : "")));
            footer(button("Confirm Repairs", () => run({action:"repair", confirm:true,
                ids:plans.map(p => p.id), approvals:Object.fromEntries(plans.map(p => [p.id,p.approval]))}, skipped),
                "check","rp-primary"));
        } catch (err) {
            body.replaceChildren(node("p",err.message));
            footer();
        } finally {
            busy = false;
            find("[data-close]").disabled = false;
            find("[data-close]").focus();
        }
    }

    async function run(payload, skipped=0) {
        if (running || busy) return;
        if (dialog.open) dialog.close();
        running = true;
        jobId = "";
        const repairing = payload.action === "repair", finding = payload.action === "duplicates";
        const title = find("[data-progress-title]"), info = find("[data-progress-info]");
        const meter = find("progress"), dismiss = find("[data-dismiss]");
        progress.hidden = false;
        stop.hidden = repairing;
        stop.disabled = true;
        dismiss.hidden = true;
        meter.hidden = false;
        meter.value = 0;
        selection.clear();
        title.textContent = repairing ? "Preparing repairs…" : "Starting PDF checks…";
        info.textContent = "";
        const completed = [];
        render();
        progress.scrollIntoView({block:"nearest"});
        try {
            const response = await requestHealth(payload);
            const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
            let buffer = "", finished = false;
            for (;;) {
                const {value,done} = await reader.read();
                if (done) break;
                const lines = (buffer + value).split("\n");
                buffer = lines.pop();
                for (const line of lines) {
                    if (!line) continue;
                    const update = JSON.parse(line);
                    const row = rows.find(r => r.id === update.id);
                    if (update.event === "start") {
                        jobId = update.job;
                        stop.disabled = false;
                        meter.max = update.total || 1;
                    } else if (update.event === "checking") {
                        checking = update.id;
                        title.textContent = (repairing ? "Repairing PDFs" : finding ? "Finding duplicates" : "Checking PDFs") +
                            " · " + (completed.length + 1) + " of " + meter.max;
                        info.textContent = row?.title || "";
                        if (row?.indicator) {
                            row.indicator.dataset.health = "checking";
                            row.indicator.textContent = labels.checking;
                        }
                    } else if (update.event === "result") {
                        checking = "";
                        completed.push(update.health);
                        if (row) {
                            row.health = update.health;
                            row.cloud_state = update.cloud_state;
                        }
                        meter.value = update.done;
                        render();
                    } else if (update.event === "finish") {
                        finished = true;
                        lastScan = update.last_scan;
                        const healthy = completed.filter(h => h.status === "healthy").length;
                        const failed = completed.filter(h => problems.has(h.status)).length;
                        const other = completed.length - healthy - failed;
                        title.textContent = update.cancelled ? "Check cancelled" :
                            repairing ? "Repairs complete" : "PDF health check complete";
                        if (finding && !update.cancelled) {
                            title.textContent = "Duplicate scan complete";
                            info.textContent = completed.length + " PDFs scanned";
                            state = "duplicates";
                            selecting = null;
                            for (const field of [search,...filterFields]) field.value = "";
                        } else if (repairing) {
                            const success = completed.filter(h => h.repair?.outcome === "successful").length;
                            const partial = completed.filter(h => h.repair?.outcome === "partial").length;
                            info.textContent = success + " successful · " + partial + " partial · " +
                                (completed.length - success - partial) + " failed · " + skipped + " skipped";
                            if (completed.length === 1 && completed[0].repair?.message) info.textContent += " · " + completed[0].repair.message;
                        } else {
                            info.textContent = healthy + " healthy · " + failed + (failed === 1 ? " needs attention" : " need attention") +
                                (other ? " · " + other + " inconclusive" : "");
                        }
                    }
                }
            }
            if (!finished) throw new Error("Check the library again to verify the latest result.");
        } catch (err) {
            title.textContent = repairing ? "Repair interrupted" : "Check interrupted";
            info.textContent = err.message;
        } finally {
            checking = "";
            running = false;
            dismiss.hidden = false;
            stop.hidden = true;
            meter.hidden = true;
            if ((repairing || finding || groups.length || refreshPending) && !root.hidden) {
                pdfScroll = scroller.scrollTop;
                await load();
                if (finding && title.textContent === "Duplicate scan complete" && duplicateData.counts) {
                    const c = duplicateData.counts;
                    info.textContent += " · " + c.exact + (c.exact === 1 ? " exact group · " : " exact groups · ") + c.possible +
                        " possible · " + new Set(groups.filter(g => !g.review).flatMap(g => g.ids)).size +
                        " documents to review · " + (size(duplicateData.savings) || "0 B") + " potentially recoverable";
                }
            } else render();
        }
    }

    function closeTools() {
        toolList.hidden = true;
        toolsButton.setAttribute("aria-expanded","false");
    }

    function openTools(first = scan) {
        if (toolsButton.disabled) return;
        toolList.hidden = false;
        toolsButton.setAttribute("aria-expanded","true");
        first.focus({preventScroll:true});
    }

    toolsButton.onclick = () => toolList.hidden ? openTools() : closeTools();
    tools.onkeydown = event => {
        if (event.key === "Escape" && !toolList.hidden) {
            closeTools();
            toolsButton.focus();
        } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            const buttons = [...toolList.querySelectorAll("button:enabled")];
            const step = event.key === "ArrowDown" ? 1 : -1;
            const index = event.target === toolsButton ? (step === 1 ? -1 : 0) : buttons.indexOf(event.target);
            openTools(buttons[(index + step + buttons.length) % buttons.length]);
        } else return;
        event.preventDefault();
        event.stopPropagation();
    };
    function closeOutsideTools(event) {
        if (!toolList.hidden && !tools.contains(event.target)) closeTools();
    }
    document.addEventListener("pointerdown",closeOutsideTools);
    document.addEventListener("focusin",closeOutsideTools);
    function startLibraryCheck(action) {
        closeTools();
        run({action});
        progress.focus({preventScroll:true});
    }
    scan.onclick = () => startLibraryCheck("scan");
    detect.onclick = () => startLibraryCheck("duplicates");
    find("[data-diagnostics]").onclick = () => {
        closeTools();
        toolsButton.focus();
        guard(async () => {
            show("Generated PDF Report", {title:"Checking saved recipes and local files…"});
            const response = await fetch("/pdfs/diagnostics", {headers,cache:"no-store"});
            if (!response.ok || response.redirected) throw new Error("Couldn’t load the report. Refresh and try again.");
            const report = await response.json();
            if (root.hidden || !dialog.open) return;
            body.replaceChildren(node("h4",report.scanned + " checked · " + report.items.length + " to review"),
                node("p","Cloud results use the last recorded checks. Use Check Cloud Storage to refresh them. No files were changed."));
            if (report.items.length) {
                const filter = node("select");
                filter.setAttribute("aria-label","Filter PDF findings");
                filter.add(new Option("All findings (" + report.items.length + ")", ""));
                const labels = {invalid:"Invalid content", missing:"Missing PDF", outdated:"Outdated",
                    failed:"Sync failed", metadata:"Metadata issues", review:"Needs review"};
                for (const [key,label] of Object.entries(labels)) {
                    filter.add(new Option(label + " (" + report.counts[key] + ")", key));
                }
                const list = node("ul","","rp-diagnostics");
                list.tabIndex = 0;
                list.setAttribute("aria-label","Generated PDF findings");
                filter.onchange = () => {
                    list.replaceChildren();
                    for (const item of report.items) {
                        if (filter.value && !item.issues.includes(filter.value)) continue;
                        const li = node("li");
                        li.append(node("strong",item.title),node("p",item.site),node("p",item.reasons.join(" ")));
                        const row = rows.find(row => row.id === item.id);
                        if (row?.recipe) li.append(recipeLink(row));
                        list.append(li);
                    }
                    if (!list.children.length) list.append(node("li","No matching findings."));
                    list.scrollTop = 0;
                };
                filter.onchange();
                body.append(filter,list);
            }
            footer();
        });
    };
    find("[data-cloud-check]").onclick = () => {
        closeTools();
        const ids = rows.filter(row => row.cloud).map(row => row.id);
        if (!ids.length) return notify("There are no cloud copies to check.");
        run({action:"scan", ids});
        progress.focus({preventScroll:true});
    };
    let syncing = false, cancelled = false;
    function reviewOutdated(plan, retry) {
        const c = plan.counts;
        show("Shared PDF scan", {title:c.checked + " published PDFs checked"});
        body.append(facts({"Up to date":String(c.current), "Outdated":String(c.outdated),
            "Needs review":String(c.review), "Private":String(c.private), "Unpublished":String(c.unpublished)}));
        body.append(node("p","This scan uses saved records. It leaves originals, private PDFs and unpublished recipes alone."));
        if (plan.review?.length) {
            const review = node("details"), list = node("ul","","rp-sync-list");
            for (const row of plan.review) list.append(node("li",row.title + " · " + row.reason));
            review.append(node("summary","Needs manual review (" + plan.review.length + ")"), list);
            body.append(review);
        }
        if (!plan.items.length) return footer();
        const list = node("ul","","rp-sync-list rp-review-list");
        const selected = new Set();
        const all = node("input"), label = node("label");
        all.type = "checkbox";
        label.append(all, "Select all outdated PDFs");
        const apply = button("", () => sync(plan.items.filter(item => selected.has(item.id)), true),
            null, "rp-primary");
        function update() {
            all.checked = selected.size === plan.items.length;
            all.indeterminate = Boolean(selected.size && !all.checked);
            apply.disabled = !selected.size;
            apply.textContent = "Regenerate selected (" + selected.size + ")";
        }
        for (const item of plan.items) {
            const li = node("li"), row = node("label"), check = node("input");
            check.type = "checkbox";
            check.checked = Boolean(retry?.has(item.id));
            if (check.checked) selected.add(item.id);
            check.onchange = () => {
                if (check.checked) selected.add(item.id);
                else selected.delete(item.id);
                update();
            };
            row.append(check, node("span",item.title + " · " + item.reason));
            li.append(row);
            list.append(li);
        }
        all.onchange = () => {
            selected.clear();
            for (const check of list.querySelectorAll("input")) check.checked = all.checked;
            if (all.checked) for (const item of plan.items) selected.add(item.id);
            update();
        };
        update();
        body.append(label,list,node("p","Regenerating replaces the selected public PDFs at their existing links using saved print and privacy settings. Keep this tab open to queue the entire selection."));
        footer(apply);
    }
    for (const tool of toolList.querySelectorAll("[data-sync]")) tool.onclick = () => {
        closeTools();
        toolsButton.focus();
        guard(async () => {
            const plan = await window.recipePublication.request({plan:tool.dataset.sync}, csrf);
            if (root.hidden) return;
            if (tool.dataset.sync === "outdated") return reviewOutdated(plan);
            const c = plan.counts;
            show(tool.textContent.trim(), {title:plan.items.length + " eligible generated PDF" + (plan.items.length === 1 ? "" : "s")});
            body.append(facts({"Missing":String(c.missing), "Outdated":String(c.outdated),
                "Invalid":String(c.invalid), "Needs review":String(c.review), "Kept private":String(c.private),
                "New public links":String(c.new_public)}));
            body.append(node("p","This checks the whole library. Originals, Trash and intentionally private copies are excluded."));
            if (!plan.items.length) {
                body.append(node("p","Check Cloud Storage for updated results."));
                return footer();
            }
            const list = node("ul","","rp-sync-list");
            for (const item of plan.items) list.append(node("li",item.title + (item.new_public ? " · New public link" : " · Update existing link")));
            body.append(list, node("p","Anyone with a permanent link can view the saved recipe. Links do not expire. Updates replace the PDF at the same URL."));
            footer(button("Publish " + plan.items.length + (plan.items.length === 1 ? " PDF" : " PDFs"),
                () => sync(plan.items),"cloud-upload","rp-primary"));
        });
    };

    async function sync(items, regenerate = false) {
        if (busy || running || !items.length) return;
        dialog.close();
        running = syncing = true;
        cancelled = false;
        const meter = find("progress"), title = find("[data-progress-title]"), info = find("[data-progress-info]");
        progress.hidden = stop.hidden = meter.hidden = stop.disabled = false;
        find("[data-dismiss]").hidden = true;
        meter.max = items.length;
        meter.value = 0;
        const failures = [];
        const retry = new Set();
        render();
        progress.focus();
        try {
            for (const item of items) {
                if (cancelled) break;
                title.textContent = (regenerate ? "Regenerating " : "Publishing ") + (meter.value + 1) + " of " + items.length;
                info.textContent = item.title + " · " + (meter.value - failures.length) + " complete · " +
                    failures.length + " failed · " + (items.length - meter.value) + " remaining";
                try {
                    const result = regenerate ? await window.recipePublication.regenerate(item, csrf) :
                        await window.recipePublication.request({id:item.id, approval:item.approval}, csrf);
                    if (!result.ok) throw new Error("Review the document and retry.");
                } catch (err) {
                    failures.push(item.title + " — " + err.message);
                    retry.add(item.id);
                }
                meter.value++;
            }
            title.textContent = cancelled ? "Sync stopped" : "Cloud sync complete";
            info.textContent = (meter.value - failures.length) + " synced · " + failures.length + " failed · " +
                (items.length - meter.value) + " skipped";
            if (failures.length) info.append(node("p",failures.join(" · ")));
            if (regenerate && retry.size) info.append(button("Retry failed updates", () => guard(async () =>
                reviewOutdated(await window.recipePublication.request({plan:"outdated"}, csrf), retry))));
        } finally {
            meter.hidden = stop.hidden = true;
            find("[data-dismiss]").hidden = false;
            running = syncing = false;
            window.recipePublication.changed();
        }
    }
    selectAll.onchange = () => {
        selection.clear();
        if (selectAll.checked) for (const row of candidates) selection.add(row.id);
        render();
    };
    bulk.onclick = () => preview(picked().filter(canRepair));
    mode.onclick = () => { selecting = !selecting; selection.clear(); render(); };
    find("[data-empty-trash]").onclick = () => confirmFiles("delete",recycle);
    find("[data-pick]").onchange = event => {
        const which = event.target.value;
        const eligible = new Set(groups.filter(g => !g.review).flatMap(g => g.eligible));
        selection.clear();
        for (const row of candidates) {
            if (which === "exact" && eligible.has(row.id) || which === "invalid" && ["corrupted","invalid"].includes(health(row))
                || which === "repair" && canRepair(row)) selection.add(row.id);
        }
        event.target.value = "";
        render();
    };
    find("[data-dismiss]").onclick = () => { progress.hidden = true; };
    stop.onclick = async () => {
        stop.disabled = true;
        if (syncing) {
            cancelled = true;
            find("[data-progress-info]").textContent = "Stopping after the current PDF…";
            return;
        }
        try {
            await requestHealth({action:"cancel",job:jobId});
            if (running) find("[data-progress-info]").textContent = "Stopping after the current document…";
        } catch {
            stop.disabled = false;
            notify("Could not cancel the check. Try again.");
        }
    };

    async function load() {
        refreshPending = false;
        lastPublication = publicationMarker();
        const current = ++requestId;
        results.setAttribute("aria-busy","true");
        results.replaceChildren(node("p","Loading recipe PDFs…","rp-empty"));
        for (const group of root.querySelectorAll(".rp-tools,#rpFilters,.rp-choices")) group.inert = true;
        try {
            const response = await fetch(root.dataset.url, {headers,cache:"no-store"});
            if (!response.ok || response.redirected) throw new Error();
            const data = await response.json();
            if (current !== requestId) return;
            csrf = data.csrf || "";
            lastScan = data.last_scan || "";
            rows = data.pdfs.map(prepare);
            recycle = (data.trash || []).map(r => prepare({...r,modified:r.removed}));
            duplicateData = data.duplicates || {};
            groups = duplicateData.groups || [];
            reviewedIds = new Set(duplicateData.checked || []);
            const selected = site.value;
            site.options.length = 1;
            for (const name of [...new Set(rows.map(row => row.site).filter(Boolean))].sort(collator.compare)) {
                site.add(new Option(name,name));
            }
            site.value = selected;
            if (site.selectedIndex < 0) site.selectedIndex = 0;
            render();
            for (const group of root.querySelectorAll(".rp-tools,#rpFilters,.rp-choices")) group.inert = false;
            if (!page.hidden) scroller.scrollTop = pdfScroll;
        } catch {
            if (current === requestId) empty("Couldn’t load recipe PDFs.","Try again",load);
        } finally {
            if (current === requestId) results.removeAttribute("aria-busy");
        }
    }

    function publicationMarker() {
        try { return localStorage.getItem("recipe-pdf-change") || ""; }
        catch { return ""; }
    }

    // Keep the current dialog and scan intact. Re-read the library once they finish.
    function flushPublication() {
        if (!refreshPending || root.hidden || running || busy || dialog.open) return;
        pdfScroll = scroller.scrollTop;
        load();
    }
    function refreshPublication() {
        refreshPending = true;
        flushPublication();
    }
    window.addEventListener("recipe-pdf-change",refreshPublication);
    window.addEventListener("storage", event => {
        if (event.key === "recipe-pdf-change" && publicationMarker() !== lastPublication) refreshPublication();
    });
    function checkPublication() {
        if (!root.hidden && !document.hidden && publicationMarker() !== lastPublication) refreshPublication();
    }
    document.addEventListener("visibilitychange",checkPublication);
    window.addEventListener("pageshow",checkPublication);

    async function open() {
        if (page.classList.contains("rp-mode") && !root.hidden && (running || results.getAttribute("aria-busy"))) return;
        if (root.hidden) lastScroll = scroller.scrollTop;
        page.classList.add("rp-mode");
        root.hidden = false;
        find("#rpTitle").focus({preventScroll:true});
        clearTimeout(expiryTimer);
        await load();
    }

    async function leave() {
        if (syncing) cancelled = true;
        closeTools();
        hideTooltip();
        ++requestId;
        clearTimeout(expiryTimer);
        pdfScroll = scroller.scrollTop;
        root.hidden = true;
        page.classList.remove("rp-mode");
        if (dialog.open) dialog.close();
        if (!page.hidden) await loadLazySection("current-recipes");
        if (!page.hidden && root.hidden) {
            scroller.scrollTop = lastScroll;
            const trigger = [...page.querySelectorAll("[data-open-pdfs]")].find(el => el.getClientRects().length);
            trigger?.focus({preventScroll:true});
        }
    }

    async function back(key) {
        appShellUpdateHash("recipesPage");
        await leave();
        const tab = page.querySelector('[data-recipe-tab="' + key + '"]');
        if (tab && tab.getAttribute("aria-pressed") !== "true") {
            tab.click();
            scroller.scrollTop = 0;
        }
        tab?.focus({preventScroll:true});
    }

    for (const field of [search,order,...filterFields]) field.oninput = render;
    for (const tab of root.querySelectorAll("[data-state]")) {
        tab.onclick = () => {
            if (state === "trash" || tab.dataset.state === "trash") {
                for (const field of [search,...filterFields]) field.value = "";
                find("#rpFilters").hidden = true;
                find("[data-filters]").setAttribute("aria-expanded","false");
            }
            selection.clear();
            state = tab.dataset.state;
            selecting = null;
            render();
        };
    }
    for (const tab of root.querySelectorAll("[data-back]")) tab.onclick = () => back(tab.dataset.back);
    find("[data-current]").onclick = () => search.focus();
    find("[data-clear]").onclick = clear;
    find("[data-filters]").onclick = event => {
        const group = find("#rpFilters");
        group.hidden = !group.hidden;
        event.currentTarget.setAttribute("aria-expanded",String(!group.hidden));
    };
    find("[data-close]").onclick = () => dialog.close();
    dialog.oncancel = event => { if (busy) event.preventDefault(); };
    dialog.onclose = () => {
        for (const frame of body.querySelectorAll("iframe")) frame.remove();
        if (!root.hidden && !page.hidden) {
            const trigger = root.contains(dialogTrigger) ? dialogTrigger : focusRow?.trigger;
            (trigger?.isConnected ? trigger : search).focus({preventScroll:true});
        }
        dialogTrigger = null;
        flushPublication();
    };
    window.recipePdfs = {open,leave};
})();
