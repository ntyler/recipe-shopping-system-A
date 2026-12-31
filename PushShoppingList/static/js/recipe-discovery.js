// Shared, local-only index for the saved collection. Ignore generic request words
// only when another searchable term remains.
function recipeSearchText(value) {
    return String(value || "").normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase()
        .replace(/[^\p{L}\p{N}]+/gu, " ").trim();
}

function recipeSearchIndex(row) {
    return recipeSearchText([row.name, row.book, row.category, row.cuisine, row.profiles,
        row.search_terms].filter(Boolean).join(" "));
}

function recipeSearchMatches(index, query) {
    const tokens = recipeSearchText(query).split(" ");
    const meaningful = tokens.filter(word => !/^(a|the|with|and|of|for|food|recipes?|dishes?|cuisine|show|me|find|some|explore)$/.test(word));
    let words;
    return (meaningful.length ? meaningful : tokens).every(term => {
        if (index.includes(term)) return true;
        if (term.length < 5) return false;
        words ||= index.split(" ");
        return words.some(word => {
            if (Math.abs(word.length - term.length) > 1) return false;
            let i = 0;
            while (i < term.length && word[i] === term[i]) i++;
            if (word.length !== term.length)
                return word.slice(i + (word.length > term.length)) === term.slice(i + (term.length > word.length));
            return word.slice(i + 1) === term.slice(i + 1) ||
                (word[i] === term[i + 1] && word[i + 1] === term[i] && word.slice(i + 2) === term.slice(i + 2));
        });
    });
}

async function savedRecipeCards() {
    const response = await fetch("/sections/current-recipes?view=cards", {headers: {"X-Requested-With": "fetch"}});
    if (!response.ok || response.redirected) throw new Error("Couldn’t load saved recipes.");
    return (await response.json()).cards;
}

function openRecipeDiscovery(query = "") {
    document.getElementById("recipeDiscovery")?.dispatchEvent(new CustomEvent("discover", {detail: query}));
}

function initRecipeDiscovery(dialog) {
    if (!dialog) return;
    document.querySelectorAll("[data-global-search-form]").forEach(el => el.dataset.discoverRecipes = "1");
    const get = selector => dialog.querySelector(selector);
    const button = action => get('[data-rd="' + action + '"]');
    const scroller = get(".rd-scroll");
    const form = get("#rdForm");
    const fields = form.elements;
    const results = get("#rdResults");
    const preview = get("#rdPreview");
    // A running server may still have the two-source dialog cached when it
    // starts serving this bundle. Keep AI search usable until it reloads.
    const combinedSearch = !!button("both");
    const grid = get("[data-generated]") || results.querySelector(":scope > .rd-grid");
    const savedGrid = get("[data-saved]");
    const conflicts = get("[data-conflicts]");
    const flagged = get("[data-conflicts] .rd-grid");
    const status = get("[role=status]");
    const book = get("[data-book] select");
    const bookName = get("[data-book] input");
    const endpoint = "/api/recipe-discovery";
    let view = "form", settings = {books: []}, lastSearch, detail, currentRequest;
    let pages = [], scroll = 0, lastFocus, mode = "focus", localPage;
    let rulesChanged = false;
    const prompts = {
        peruvian: "Explore Peruvian food", healthy: "Healthy ideas", cuisines: "Explore cuisines",
        meal: "Plan a meal", surprise: "Surprise me",
    };
    const promptBox = get("[data-prompt] textarea");
    let savedLimit = 6;
    let showInferredBadges = false;
    let actions, loadingActions, intent, activeIdea, selection;
    const previews = new Map();

    // The shell also hosts discovery on pages without any other recipe cards.
    // Mount the shared controls on first use, leaving other pages untouched.
    async function ensureActions() {
        if (actions) return;
        if (!loadingActions) {
            const asset = (tag, url) => new Promise((resolve, reject) => {
                const el = document.createElement(tag);
                if (tag === "link") {
                    el.rel = "stylesheet";
                    el.href = url;
                } else el.src = url;
                el.onload = resolve;
                el.onerror = () => {
                    el.remove();
                    reject(new Error("Couldn’t load recipe actions. Please retry."));
                };
                document.head.append(el);
            });
            const loads = [];
            if (!window.RecipeCollectionActions)
                loads.push(asset("link", dialog.dataset.actionsCss), asset("script", dialog.dataset.actionsJs));
            if (!window.RecipeSelection) loads.push(asset("script", dialog.dataset.gestureJs));
            if (!window.RecipeDiscoverySelection) loads.push(asset("script", dialog.dataset.selectionJs));
            loadingActions = Promise.all(loads);
        }
        try { await loadingActions; }
        finally { loadingActions = null; }
        if (actions) return;
        const template = document.getElementById("discoveryControls");
        if (template) template.replaceWith(template.content);
        actions = window.RecipeCollectionActions(dialog, "discovery", expired => {
            if (expired) selection.expire();
            else selection.update();
        });
        selection = window.RecipeDiscoverySelection({
            dialog, results, scroller, actions, previews, api, cancelJob, generateJob, savedDetails, markSaved,
            books: () => settings.books, loadSettings, busy: () => !!currentRequest,
            notify(message) { status.textContent = message; controls(); }
        });
    }

    function disclosure(options) {
        const pantry = options.pantry || options.only || options.fewest;
        const extras = [pantry ? "pantry ingredient names" : options.soon && "use-soon ingredient names",
            options.favorites && "favorite titles"].filter(Boolean);
        return "OpenAI receives your prompt and filters" + (extras.length ? " plus " + extras.join(" and ") : "") +
            ". Rules stay local. AI searches and previews use your allowance.";
    }
    const esc = recipePreviewEscapeHtml;

    async function api(path = "", body) {
        if (body && !path) {
            const request = currentRequest;
            await ensureActions();
            if (request !== currentRequest) throw new Error("Discovery stopped.");
        }
        const response = await fetch(endpoint + path, {
            method: body ? "POST" : "GET",
            headers: {"Content-Type": "application/json", "X-Requested-With": "fetch", "X-Discovery-Owner": dialog.dataset.owner},
            body: body ? JSON.stringify(body) : undefined,
        });
        const data = await response.json().catch(() => null);
        if (data?.error) throw new Error(data.error);
        if (!response.ok || !data) throw new Error("Discovery unavailable. Please try again.");
        if (data.assessment_jobs?.length) window.ingredientAssessments?.follow(data.assessment_jobs);
        return data;
    }

    function controls() {
        const busy = !!currentRequest;
        scroller.inert = busy;
        button("cancel").hidden = !currentRequest?.ai;
        button("back").hidden = busy || view === "form";
        button("close").disabled = busy && !currentRequest.ai;
        for (const name of ["reset", "submit"]) button(name).hidden = busy || view !== "form";
        for (const name of ["plan", "cart", "save"]) {
            button(name).hidden = busy || view !== "preview" || (name !== "save" &&
                (!!detail?.ideas[0].saved_url || (!!intent && intent !== name)));
            button(name).classList.toggle("rd-primary", name === (intent || "save"));
        }
        get("footer").hidden = view === "results" && !busy && !status.textContent;
        selection?.update();
    }

    function show(next, y = 0) {
        view = next;
        form.hidden = next !== "form";
        results.hidden = next !== "results";
        preview.hidden = next !== "preview";
        status.textContent = "";
        button("retry").hidden = true;
        dialog.dataset.view = view;
        get("h2").textContent = {form: "Discover recipes", results: "Recipe ideas", preview: "Recipe preview"}[view];
        controls();
        scroller.scrollTop = y;
        get("h2").focus({preventScroll: true});
    }

    function cancelJob(id) {
        if (!id) return;
        fetch("/api/jobs/" + encodeURIComponent(id) + "/cancel", {
            method: "POST", headers: {"X-Requested-With": "fetch", "Content-Type": "application/json"}, body: "{}"
        }).catch(() => {});
    }

    function cancel() {
        if (!currentRequest?.ai) return;
        cancelJob(currentRequest.id);
        currentRequest = null;
        status.textContent = "Stopped. AI usage may still apply.";
        controls();
    }

    async function run(label, task, ai = false) {
        if (currentRequest) return;
        const request = currentRequest = {ai};
        status.textContent = label;
        button("retry").hidden = true;
        controls();
        try {
            await task(request);
            if (status.textContent === label) status.textContent = "";
        } catch (error) {
            if (request !== currentRequest) return;
            status.textContent = error.message || "Connection unavailable.";
            button("retry").hidden = false;
            button("retry").onclick = () => run(label, task, ai);
        } finally {
            if (currentRequest === request) {
                currentRequest = null;
                controls();
                if (rulesChanged) refreshFoodRules();
            }
        }
    }

    // Individual previews and approved bulk previews share the same private jobs,
    // foreground fallback, allowance checks and cancellation path.
    async function generateJob(payload, request, active) {
        let data = await api("", {...payload, consent:true});
        request.id = data.job;
        if (!active()) return cancelJob(data.job);
        if (data.local) data = await api("/" + data.job, {action:"run"});
        while (["queued", "running"].includes(data.status)) {
            await new Promise(resolve => setTimeout(resolve, 1100));
            if (!active()) return;
            data = await api("/" + data.job);
        }
        if (!active()) return;
        if (data.status !== "completed") throw new Error("Discovery stopped. Please retry.");
        return data;
    }

    function generate(payload, label, done) {
        return run(label, async request => {
            const data = await generateJob(payload, request, () => request === currentRequest);
            if (data && request === currentRequest) await done(data, request);
        }, true);
    }

    function updateForm() {
        updateScope();
        if (!combinedSearch) return;
        const locked = button("focus").dataset.planLocked;
        if (locked) mode = "local";
        for (const source of ["local", "focus", "both"]) {
            button(source).setAttribute("aria-pressed", String(mode === source));
        }
        fields.exclude_saved.disabled = mode === "local";
        button("submit").textContent = mode === "focus" ? "✦ Discover recipes" : "Search my recipes";
        promptBox.hidden = button("copy").hidden = true;
        get("[data-notice]").textContent = locked ? "Search saved recipes here. AI discovery requires Plus or Pro." :
            mode === "focus" ? disclosure(searchData()) :
            mode === "both" ? "Search saved recipes first. You can request AI ideas separately. Excluding saved recipes applies only to AI ideas." :
                "Search your collection by name, cuisine or ingredient. No AI usage.";
        for (const name of ["soon_only", "missing_only"]) {
            fields[name].parentElement.hidden = !fields[name].checked;
        }
        form.querySelectorAll("[data-idea]").forEach(chip => {
            const name = chip.dataset.idea;
            const pressed = name === "fast" ? fields.minutes.value === "30" :
                prompts[name] ? fields.query.value.includes(prompts[name]) : fields[name].checked;
            chip.setAttribute("aria-pressed", String(pressed));
        });
    }

    function searchData() {
        const data = {query: fields.query.value.trim(), mode};
        for (const el of fields) {
            if (!el.name) continue;
            if (el.type === "checkbox") data[el.name] = el.checked;
            else if (el.value.trim()) data[el.name] = el.type === "number" ? Number(el.value) : el.value.trim();
        }
        return data;
    }

    // Interpret common requests for local matching only. Never opt the user
    // into sending pantry or favorite data based on words in a prompt.
    function localFilters(payload) {
        const options = {...payload, action: "local"};
        let query = recipeSearchText(payload.query);
        query = query.replace(/\b(?:under|within|in less than) (\d+) min(?:ute)?s?\b/g, (_, minutes) => {
            options.minutes ||= Number(minutes);
            return "";
        });
        const patterns = {
            soon: /\b(?:use soon|expiring(?: soon)?|before (?:they|it|my ingredients) expire|about to expire)\b/g,
            fewest: /\b(?:fewest missing|fewest extra|minimal shopping)\b/g,
            pantry: /\b(?:my pantry|what i (?:already )?have|on hand)\b/g,
            favorites: /\b(?:like my favorites|my favorites)\b/g,
        };
        for (const [key, pattern] of Object.entries(patterns)) {
            query = query.replace(pattern, () => { options[key] = true; return ""; });
        }
        query = query.replace(/\b(?:what (?:can|should) i|can i|plan a meal|surprise me|explore cuisines|something|make|cook|use|using|items|ingredients|ideas|please|i want|to|my)\b/g, " ");
        if (!query.replace(/\b(?:with|and|for|a|the|from|in|recipes?|food)\b/g, "").trim()) query = "";
        return {...options, query: query.trim()};
    }

    async function savedMatches(payload, selectedUrl) {
        const options = localFilters(payload);
        const data = await api("", options);
        data.ideas = data.ideas.filter(row => {
            if (row.saved_url === selectedUrl || !options.query) return true;
            const search_terms = [row.search_terms, ...row.available, ...row.missing].join(" ");
            return recipeSearchMatches(recipeSearchIndex({...row, name: row.title, search_terms}), options.query);
        });
        if (payload.mode === "focus") {
            data.ideas = data.ideas.filter(row => row.saved_url === selectedUrl || !payload.exclude_saved).slice(0, 3);
        }
        if (payload.query.includes(prompts.surprise)) {
            // Vary equivalent local choices without moving conflicts ahead of matches.
            const first = data.ideas[0];
            if (first) {
                const choices = data.ideas.filter(row => row.percentage === first.percentage &&
                    row.soon.length === first.soon.length && row.conflicts.length === first.conflicts.length &&
                    row.missing.length === first.missing.length);
                const chosen = choices[Math.floor(Math.random() * choices.length)];
                data.ideas.splice(data.ideas.indexOf(chosen), 1);
                data.ideas.unshift(chosen);
            }
        }
        return data;
    }

    function renderResults(payload, local) {
        lastSearch = payload;
        localPage = local;
        pages = [];
        results.style.paddingBottom = "";
        grid.replaceChildren();
        savedGrid.replaceChildren();
        flagged.replaceChildren();
        conflicts.open = false;
        savedLimit = 6;
        if (local) for (const item of local.ideas) renderCard(item, local);
        updateResults();
    }

    function startResults(payload, local) {
        renderResults(payload, local);
        show("results");
    }

    function search(payload) {
        if (payload.mode !== "focus") {
            return run("Checking saved recipes…", async () => {
                const local = await savedMatches(payload);
                startResults(payload, local);
            });
        }
        searchAI(payload, "new");
    }

    function searchAI(payload, action) {
        const request = action === "more" ? {...payload, more: pages.at(-1).job} : {...payload};
        if (!request.query && action === "extend" && !request.pantry && !request.soon && !request.fewest)
            request.query = "Suggest a variety of recipes.";
        generate(request, "Finding recipe ideas…", async (data, pending) => {
            if (action === "new") {
                const local = !combinedSearch || payload.exclude_saved ? null : await savedMatches(payload).catch(() => null);
                if (pending !== currentRequest) return;
                startResults(payload, local);
                if (combinedSearch && !payload.exclude_saved && !local) status.textContent = "Couldn’t load your saved matches.";
            } else if (action === "refine") {
                startResults(payload, localPage);
            }
            addResults(data);
            if (action === "extend") get("#rdRefine").scrollIntoView({block: "start"});
        });
    }

    function savedDetails(urls) {
        return api("", {action:"local", only_urls:urls, household:lastSearch.household,
            rules:lastSearch.rules, substitutions:lastSearch.substitutions});
    }

    function badges(item) {
        // Earlier AI responses include matched and missing counts only.
        const {available = [], short = [], name_only = [], swaps = [], soon = []} = item;
        const warning = [
            item.conflicts.length && "Conflicts with “" + item.conflicts.join("”, “") + "”",
            item.review.length && "Check " + item.review.join(", ")
        ].filter(Boolean).join(". ");
        const state = item.conflicts.length ? "Potential conflict" : item.review.length ? "Needs review" :
            item.checked ? "No conflicts found" : "No active rules";
        const source = item.is_saved ? "Saved Recipe" : item.restaurant_inspired ? "Restaurant Inspired · AI Generated" : "AI Generated";
        const inferred = showInferredBadges && item.is_saved && item.ai_inferred ? "<span>AI-inferred</span>" : "";
        const coverage = item.total ? item.percentage + "% match · " + item.matched + " of " + item.total +
            " in pantry · " + item.missing.length + " missing" :
            item.total == null && item.matched != null ? item.matched + " in pantry · " + item.missing.length + " missing" : "Pantry match unavailable";
        const line = (label, rows) => rows.length ? "<p><strong>" + label + "</strong> " + esc(rows.join(", ")) + "</p>" : "";
        const breakdown = line("In pantry", available) + line("Missing", item.missing) +
            line("Not enough on hand", short) + line("Matched by name only", name_only) +
            line("Possible substitutions", swaps.map(swap => swap.use + " for " + swap.instead_of)) +
            (swaps.length ? "<p>Check amounts and labels. Suggestions do not change your recipe or list.</p>" : "");
        return '<div class="rd-tags"><span>' + source + '</span>' + inferred + '<span class="rd-match">' + coverage + '</span>' +
            '<span class="' + (warning ? 'rd-warning' : '') + '">' + state + '</span></div>' +
            (warning ? '<p class="rd-warning">' + esc(warning) + '</p>' : '') +
            line("Use soon", soon) +
            (name_only.length ? '<small>Check quantities for ingredients matched by name.</small>' : '') +
            (breakdown ? '<details><summary>Ingredient breakdown' + (swaps.length ? " &amp; swaps" : "") +
                '</summary>' + breakdown + '</details>' : '');
    }

    function attachMembership(article, item) {
        return actions.addActions(article, {
            url:item.saved_url, name:item.title, image:article.querySelector("img")?.getAttribute("src"),
            review:item.review.length + item.conflicts.length, conflicts:item.conflicts.length
        });
    }

    function previewIdea(event, item, data, requested = "") {
        if (currentRequest) return;
        lastFocus = event.currentTarget;
        scroll = scroller.scrollTop;
        activeIdea = data.job + "/" + item.index;
        intent = requested;
        const cached = previews.get(activeIdea);
        if (cached) {
            return run("Opening your preview…", async () => showDetail(await api("/" + cached)));
        }
        generate({action:"preview", job:data.job, index:item.index}, "Preparing your preview…", showDetail);
    }

    function renderCard(item, data) {
        const article = document.createElement("article");
        article.className = "rd-card";
        const metrics = [item.prep_minutes != null && item.prep_minutes + " min prep",
            item.cook_minutes != null && item.cook_minutes + " min cook",
            item.total_minutes != null && item.total_minutes + " min total", item.servings && "Serves " + item.servings,
            item.estimated_kcal && "≈ " + item.estimated_kcal + " kcal/serving"].filter(Boolean);
        article.innerHTML = '<div class="rd-card-heading"><span aria-hidden="true">' + recipePreviewIcon("cook") +
            '</span><div><small>' + esc([item.cuisine, item.category].filter(Boolean).join(" · ")) +
            '</small><h4>' + esc(item.title) + '</h4></div></div>' +
            (item.description ? '<p>' + esc(item.description) + '</p>' : '') +
            (metrics.length ? '<small>' + esc(metrics.join(" · ")) + '</small>' : '') + badges(item) +
            (item.reason ? '<p><strong>Why this fits</strong> ' + esc(item.reason) + '</p>' : '') +
            '<div class="rd-actions"></div>';
        const actions = article.querySelector(".rd-actions");
        const action = (name, handler, primary = false) => {
            const el = document.createElement("button");
            el.type = "button";
            el.textContent = name;
            el.onclick = handler;
            if (primary) el.className = "rd-primary";
            actions.append(el);
        };
        if (item.is_saved) {
            article.dataset.url = item.saved_url;
            if (item.image && /^\/[^/\\]/.test(item.image)) {
                const cover = new Image();
                cover.alt = "";
                cover.loading = "lazy";
                cover.src = item.image;
                article.querySelector(".rd-card-heading > span").replaceWith(cover);
            }
            action("View recipe", () => openSaved(item.saved_url), true);
            attachMembership(article, item);
            if (recipePreviewWebUrl(item.saved_url)) {
                const source = document.createElement("a");
                source.href = item.saved_url;
                source.target = "_blank";
                source.rel = "noopener noreferrer";
                source.textContent = "View source ↗";
                article.querySelector(".rd-card-heading div").append(source);
            }
        } else {
            article.dataset.idea = data.job + "/" + item.index;
            action("Preview recipe", event => previewIdea(event, item, data), true);
            action("Find similar", () => similar(item));
            const shortcuts = get("[data-save-actions]").content.firstElementChild.cloneNode(true);
            for (const el of shortcuts.querySelectorAll("button"))
                el.onclick = event => previewIdea(event, item, data, el.dataset.intent);
            article.append(shortcuts);
            const usage = document.createElement("small");
            usage.className = "rd-usage";
            usage.textContent = previews.has(article.dataset.idea) ? "Preview ready · Review before saving." :
                "Generating steps uses your AI allowance. You’ll review the recipe before saving.";
            article.append(usage);
        }
        const target = lastSearch.rules && item.conflicts.length ? flagged : item.is_saved ? savedGrid : grid;
        target.append(article);
        selection.register(article, item, data.job);
        return article;
    }

    function addResults(data) {
        pages.push(data);
        const existing = new Set([...results.querySelectorAll(".rd-card:not([data-url]) h4")].map(n => recipeSearchText(n.textContent)));
        for (const item of data.ideas) {
            if (item.saved_url) {
                if (![...results.querySelectorAll("[data-url]")].some(el => el.dataset.url === item.saved_url)) {
                    renderCard({...item, is_saved:true}, data);
                }
                continue;
            }
            const name = recipeSearchText(item.title);
            if (existing.has(name)) continue;
            existing.add(name);
            renderCard(item, data);
        }
        updateResults();
    }

    function updateResults() {
        const data = pages.at(-1) || localPage;
        if (!data) return;
        const ai = !!pages.length;
        const empty = !grid.childElementCount && !flagged.childElementCount && !savedGrid.childElementCount;
        const noSoon = lastSearch.soon && !data.soon_count;
        const noStock = !data.pantry_count && lastSearch.only;
        const title = lastSearch.soon ? "Use soon suggestions" : lastSearch.fewest ? "Fewest missing ingredients" :
            lastSearch.only ? "Pantry only" : lastSearch.pantry ? "From your pantry" : ai ? "Recipe ideas" : "My Recipes";
        get("[data-query]").textContent = [lastSearch.query || title, lastSearch.refinement].filter(Boolean).join(" · ");
        get("[data-guidance]").textContent = "Checked for " + data.scope + ". Review ingredients and labels. " +
            (data.pantry_count === 0 && lastSearch.pantry ? "No usable pantry items found. " : "") +
            (ai ? "Preview generates steps using AI." : "Saved recipes only. No AI used.");
        get("#rdRefine").hidden = !ai;
        conflicts.hidden = !flagged.childElementCount;
        conflicts.querySelector("summary").textContent = "Review potential conflicts (" + flagged.childElementCount + ")";
        button("more").hidden = !ai || !data.has_batch;
        if (!combinedSearch) {
            selection.update();
            if (empty) get("[data-guidance]").textContent += " No new matches. Try another search.";
            return;
        }
        for (const [index, el] of [...savedGrid.children].entries()) el.hidden = index >= savedLimit;
        selection.update();
        button("moreSaved").hidden = savedGrid.childElementCount <= savedLimit;
        if (!button("moreSaved").hidden)
            button("moreSaved").textContent = "Show more saved recipes (" + (savedGrid.childElementCount - savedLimit) + " left)";
        get("[data-ai-empty]").hidden = !ai || empty || !!results.querySelector(".rd-card:not([data-url])");
        get("[data-empty]").hidden = !empty;
        get("[data-empty] h4").textContent = noSoon ? "Nothing needs using soon" : noStock ? "No usable pantry items" :
            ai ? "No new matches" : lastSearch.soon_only ? "No saved recipes use these items" :
                !data.library_count ? "No saved recipes yet" : "No saved recipes match";
        const soonNames = data.soon_items.join(", ") + (data.soon_count > data.soon_items.length ?
            " and " + (data.soon_count - data.soon_items.length) + " more" : "");
        get("[data-empty] p").textContent = noSoon ? "Try recipes using the rest of your pantry." :
            noStock ? "Add ingredients to your pantry or turn off the pantry-only filter." :
            lastSearch.soon_only ? "Use soon · " + soonNames :
            "Edit your search to try another ingredient or relax a filter.";
        button("general").hidden = !lastSearch.soon && !lastSearch.missing_only && !lastSearch.only;
        button("useSoon").hidden = !lastSearch.soon || !data.soon_count;
        get("[data-extend]").hidden = ai || noSoon || noStock || (!empty && lastSearch.mode !== "both");
        get("[data-extend] p").textContent = disclosure(lastSearch);
        button("extend").textContent = lastSearch.soon ? "✦ Find AI recipes using these items" : "✦ Discover with AI";
    }

    function similar(item) {
        fields.query.value = "Recipes similar to " + item.title;
        show("form");
        fields.query.focus();
    }

    function showReview(data) {
        preview.querySelector("[data-review]").innerHTML = badges(data.ideas[0]) + '<p class="rd-notice">Checked for ' + esc(data.scope) +
            '. Review AI-generated quantities, steps and labels before cooking.</p>';
    }

    function showDetail(data) {
        detail = data;
        const item = detail.ideas[0];
        previews.set(activeIdea, data.job);
        const usage = lastFocus?.closest(".rd-card")?.querySelector(".rd-usage");
        if (usage) usage.textContent = "Preview ready · Review before saving.";
        if (item.saved_url) return finishSave(item.saved_url, intent);
        showReview(data);
        const card = get(".recipe-preview-card");
        card.innerHTML = recipePreviewCardHtml({...item.preview, combined_ingredients: null});
        card.querySelectorAll("[data-preview-image], .recipe-preview-rating, .recipe-preview-assignment, .recipe-preview-equipment, " +
            "[data-preview-nutrition], [data-preview-notes], [data-preview-action], [data-preview-print-notes]").forEach(el => el.remove());
        const missing = get("[data-missing]");
        missing.replaceChildren();
        if (item.missing.length) {
            const list = document.createElement("p");
            list.textContent = "Missing from pantry · " + item.missing.join(", ");
            missing.append(list);
        }
        if (book.dataset.idea !== activeIdea) {
            book.dataset.idea = activeIdea;
            book.replaceChildren(new Option("Unclassified", ""));
            for (const b of settings.books) book.add(new Option(b.name, b.id));
            book.add(new Option("+ Create new cookbook", "__new"));
            bookName.value = "";
            book.onchange();
        }
        show("preview");
    }

    function openSaved(url) {
        const state = {owner: dialog.dataset.owner, jobs: pages.map(p => p.job), search: lastSearch, selectedUrl: url,
            selection: selection.snapshot(), expanded:conflicts.open, showInferredBadges,
            savedLimit, scroll: view === "preview" ? scroll : scroller.scrollTop};
        history.replaceState({...history.state, discovery: state}, "");
        location.assign(recipeEditPageUrl(url) + "#recipe-preview");
    }

    function markSaved(idea, item, url, next) {
        item.saved_url = url;
        const article = [...results.querySelectorAll(".rd-card[data-idea]")].find(el => el.dataset.idea === idea);
        if (article && !article.dataset.url) {
            article.dataset.url = url;
            article.querySelector(".rd-tags span").textContent = "Saved Recipe";
            article.querySelector(".rd-save-actions").remove();
            article.querySelector(".rd-usage").remove();
            const viewButton = document.createElement("button");
            viewButton.className = "rd-primary";
            viewButton.textContent = "View recipe";
            viewButton.onclick = () => openSaved(url);
            article.querySelector(".rd-actions").replaceChildren(viewButton);
            const slot = attachMembership(article, item);
            if (next) slot.dataset.afterSave = next;
            return viewButton;
        }
    }

    function finishSave(url, next) {
        lastFocus = markSaved(activeIdea, detail.ideas[0], url, next) || lastFocus;
        selection.promote(activeIdea, url);
        show("results", scroll);
        if (!next) requestAnimationFrame(() => lastFocus?.focus({preventScroll:true}));
        window.dispatchEvent(new Event("recipe-cart-changed"));
    }

    function save(next) {
        if (currentRequest || view !== "preview") return;
        const creating = book.value === "__new";
        if (creating && !bookName.value.trim()) {
            status.textContent = "Enter a cookbook name.";
            bookName.focus();
            return;
        }
        run("Saving recipe…", async () => {
            const response = await api("/" + detail.job, {
                action: "save", book: creating ? "" : book.value, new_book: creating ? bookName.value.trim() : ""
            });
            window.recipeLibrary?.invalidate();
            finishSave(response.url, next);
            loadSettings();
        });
    }

    function updateScope() {
        get("[data-scope]").textContent = "Shopping for " + (fields.household.checked ? "Entire Household" : settings?.scope || "…");
    }

    async function loadSettings() {
        try {
            settings = await api();
        } catch (error) {
            settings = {books: [], scope: error.message};
        }
        updateScope();
    }

    // Re-project existing jobs, never start a new AI request or reset the save form.
    function refreshFoodRules() {
        rulesChanged = false;
        if (!dialog.open) return;
        if (currentRequest) {
            rulesChanged = true;
            return;
        }
        if (view === "form") return loadSettings();
        const y = scroller.scrollTop;
        const limit = savedLimit;
        const expanded = conflicts.open;
        // The original AI search can exclude saved recipes. Retain cards the
        // user just saved, with fresh checks from their actual library records.
        const saved = new Map([...results.querySelectorAll(".rd-card[data-idea][data-url]")]
            .map(card => [card.dataset.url, {card, index:[...card.parentElement.children].indexOf(card)}]));
        dialog.querySelectorAll(".rd-tags span:last-child").forEach(el => el.textContent = "Recheck needed");
        run("Checking food rules…", async () => {
            const [local, restored, current, refreshed] = await Promise.all([
                localPage ? savedMatches(lastSearch) : null,
                Promise.all(pages.map(page => api("/" + page.job))),
                view === "preview" ? api("/" + detail.job) : null,
                saved.size ? savedDetails([...saved.keys()]) : null,
                loadSettings(),
            ]);
            if (!dialog.open || rulesChanged) return;
            renderResults(lastSearch, local);
            savedLimit = limit;
            restored.forEach(addResults);
            for (const item of refreshed?.ideas || []) {
                const {card, index} = saved.get(item.saved_url);
                const row = [...results.querySelectorAll(".rd-card[data-url]")].find(el => el.dataset.url === item.saved_url)
                    || renderCard(item, refreshed);
                row.dataset.idea = card.dataset.idea;
                const pending = card.querySelector("[data-after-save]")?.dataset.afterSave;
                if (pending) row.querySelector("[data-discovery-membership]").dataset.afterSave = pending;
                if (row.parentElement !== flagged) {
                    row.hidden = false;
                    grid.insertBefore(row, grid.children[index] || null);
                }
            }
            updateResults();
            conflicts.open = expanded;
            if (current) {
                detail = current;
                showReview(current);
            }
            selection.update();
            scroller.scrollTop = y;
        });
    }
    if (window.BroadcastChannel) {
        const channel = new BroadcastChannel("pantry-food-rules");
        channel.onmessage = refreshFoodRules;
    }
    window.addEventListener("pantry-food-rules", refreshFoodRules);
    window.addEventListener("storage", event => {
        if (event.key === "ingredient-master-data-version") refreshFoodRules();
    });

    // On phones the keyboard can shrink the visual viewport without changing 100dvh.
    function fitViewport() {
        const viewport = window.visualViewport;
        if (!dialog.open || !viewport) return;
        dialog.style.setProperty("--rd-height", viewport.height + "px");
        dialog.style.setProperty("--rd-bottom", Math.max(0, innerHeight - viewport.height - viewport.offsetTop) + "px");
    }
    function resetForm() {
        form.reset();
        status.textContent = "";
        button("retry").hidden = true;
        get(".rd-more").open = false;
        updateForm();
    }

    dialog.addEventListener("discover", event => {
        if (dialog.open) return;
        const preset = event.detail?.preset;
        const accountOption = document.querySelector("#userAccountSection:not([hidden])")
            && document.querySelector("[data-account-recipe-badges]");
        showInferredBadges = event.detail?.showInferredBadges
            ?? (accountOption ? !accountOption.checked : window.storesWorkspace?.showInferredBadges?.() ?? false);
        mode = combinedSearch && preset && preset !== "feeling" ? "both" : "focus";
        resetForm();
        if (typeof event.detail === "string") fields.query.value = event.detail;
        if (preset) fields.pantry.checked = true;
        if (combinedSearch) {
            get("[data-prompt]").hidden = preset !== "feeling";
            get("[data-prompt]").open = false;
            if (preset === "suggestions") fields.soon.checked = fields.soon_only.checked = true;
            if (preset === "missing") fields.missing_only.checked = fields.fewest.checked = true;
        }
        updateForm();
        show("form");
        dialog.showModal();
        fitViewport();
        loadSettings();
        if (mode === "both") search(searchData());
        else fields.query.focus();
    });
    document.querySelectorAll("[data-discover]").forEach(trigger => {
        trigger.onclick = () => {
            const input = trigger.closest("dialog, #recipeBrowseFilters")?.querySelector("input[type=search]");
            trigger.closest("dialog")?.close();
            openRecipeDiscovery(input?.value || "");
        };
    });
    if (combinedSearch) form.oninput = event => {
        const el = event.target;
        if (el === fields.fewest && el.checked) fields.pantry.checked = true;
        if (el === fields.only && el.checked) {
            fields.pantry.checked = true;
            fields.missing_only.checked = false;
        }
        if (el === fields.pantry && !el.checked) fields.only.checked = fields.fewest.checked = false;
        if (el === fields.fewest && !el.checked) fields.missing_only.checked = false;
        if (el === fields.soon && !el.checked) fields.soon_only.checked = false;
        updateForm();
    };
    book.onchange = () => { bookName.parentElement.hidden = book.value !== "__new"; };
    form.onsubmit = event => { event.preventDefault(); search(searchData()); };
    form.addEventListener("invalid", event => {
        if (event.target.closest(".rd-more")) get(".rd-more").open = true;
    }, true);
    get("#rdRefine").onsubmit = event => {
        event.preventDefault();
        const refinement = event.target.elements.refinement;
        searchAI({...lastSearch, refinement: [lastSearch.refinement, refinement.value.trim()].filter(Boolean).join(". ").slice(-160)}, "refine");
        refinement.value = "";
    };
    form.querySelectorAll("[data-idea]").forEach(chip => {
        chip.onclick = () => {
            if (!combinedSearch) {
                fields.query.value = chip.dataset.idea;
                if (chip.dataset.idea === "What can I make with what I have?") fields.pantry.checked = true;
                if (chip.dataset.idea === "Easy weeknight dinners under 30 minutes") fields.minutes.value = 30;
                if (chip.dataset.idea === "Suggest recipes similar to my favorites") {
                    fields.favorites.checked = true;
                    get(".rd-more").open = true;
                }
                return;
            }
            const name = chip.dataset.idea;
            const on = chip.getAttribute("aria-pressed") !== "true";
            if (name === "fast") fields.minutes.value = on ? 30 : "";
            else if (prompts[name]) {
                const query = fields.query.value.trim();
                fields.query.value = on ? [query, prompts[name]].filter(Boolean).join(" · ") :
                    query.replace(prompts[name], "").replace(/(^\s*·\s*|\s*·\s*$)/g, "").replace(/·\s*·/g, "·").trim();
            } else {
                if (name === "soon") fields.soon_only.checked = on;
                fields[name].checked = on;
                fields[name].dispatchEvent(new Event("input", {bubbles: true}));
            }
            updateForm();
        };
    });
    button("edit").onclick = () => show("form");
    button("reset").onclick = resetForm;
    button("more").onclick = () => searchAI(lastSearch, "more");
    if (!combinedSearch) {
        button("local").onclick = () => {
            dialog.close();
            openAppPage("recipesPage");
        };
    } else {
        for (const source of ["local", "focus", "both"]) {
            button(source).onclick = () => { mode = source; updateForm(); };
        }
        button("moreSaved").onclick = () => {
            const next = savedGrid.children[savedLimit];
            savedLimit += 6;
            updateResults();
            next?.querySelector("button")?.focus();
        };
        button("build").onclick = () => run("Building prompt…", async () => {
            const data = searchData();
            const lines = [data.query || "Suggest three meal ideas."];
            for (const name of ["cuisine", "category", "minutes", "servings", "calories", "ingredients", "exclude"]) {
                if (data[name]) lines.push(fields[name].parentElement.textContent.trim() + " · " + data[name]);
            }
            if (data.pantry || data.fewest) {
                const pantry = window.pantryWorkspace.promptItems();
                if (pantry.length) lines.push("Available ingredients · " + pantry.join(", "));
            }
            if (data.only) lines.push("Use only available ingredients.");
            if (data.fewest) lines.push("Minimize missing ingredients.");
            if (data.soon) lines.push("Prioritize ingredients that expire soon.");
            if (data.favorites) {
                const names = (await savedRecipeCards()).filter(row => row.favorite).slice(0, 12).map(row => row.name);
                if (names.length) lines.push("Favorite recipes · " + names.join(", "));
            }
            lines.push("Explain which ingredients I have, what is missing and how to cook the best match.");
            promptBox.value = lines.join("\n");
            promptBox.hidden = button("copy").hidden = false;
            promptBox.scrollIntoView({block: "nearest"});
        });
        button("copy").onclick = async () => {
            try {
                await navigator.clipboard.writeText(promptBox.value);
                status.textContent = "Prompt copied.";
            } catch {
                promptBox.select();
                status.textContent = "Select Copy to copy the highlighted prompt.";
            }
        };
        button("extend").onclick = () => searchAI(lastSearch, "extend");
        button("useSoon").onclick = () => {
            dialog.close();
            openAiPantryPanel({targetId: "aiPantryUseSoon"});
        };
        button("general").onclick = () => {
            fields.soon.checked = fields.soon_only.checked = fields.missing_only.checked = fields.only.checked = false;
            fields.pantry.checked = true;
            mode = "both";
            updateForm();
            search(searchData());
        };
    }
    button("similar").onclick = () => similar(detail.ideas[0]);
    button("regenerate").onclick = () => generate({action: "regenerate", job: detail.job, index: 0}, "Writing new steps…", showDetail);
    button("save").onclick = () => save("");
    button("plan").onclick = () => save("plan");
    button("cart").onclick = () => save("cart");
    button("back").onclick = () => {
        if (view === "results") return show("form");
        show("results", scroll);
        lastFocus?.focus({preventScroll: true});
    };
    button("close").onclick = () => dialog.close();
    button("cancel").onclick = cancel;
    dialog.oncancel = event => {
        if (currentRequest || view === "preview") {
            event.preventDefault();
            if (currentRequest) cancel();
            else button("back").click();
        }
    };
    dialog.onclose = () => {
        selection?.reset();
        previews.clear();
        cancel();
        const notice = get(".eh-notice");
        if (notice) document.body.append(notice);
        if (view === "results") scroll = scroller.scrollTop;
    };
    window.visualViewport?.addEventListener("resize", fitViewport);
    window.visualViewport?.addEventListener("scroll", fitViewport);

    window.addEventListener("pageshow", event => {
        const {discovery: state, ...other} = history.state || {};
        if (!state || state.owner !== dialog.dataset.owner) return;
        history.replaceState(other, "");
        if (!event.persisted && performance.getEntriesByType("navigation")[0]?.type !== "back_forward") return;
        if (!dialog.open) dialog.showModal();
        fitViewport();
        lastSearch = state.search;
        showInferredBadges = state.showInferredBadges === true;
        mode = lastSearch.mode || "focus";
        for (const [name, value] of Object.entries(lastSearch)) {
            const el = fields.namedItem(name);
            if (el) el.type === "checkbox" ? el.checked = value : el.value = value;
        }
        show("results");
        run("Restoring your results…", async () => {
            await ensureActions();
            settings = await api();
            updateForm();
            const restored = await Promise.all(state.jobs.map(id => api("/" + id)));
            const local = combinedSearch && (mode !== "focus" || !lastSearch.exclude_saved) ? await savedMatches(lastSearch, state.selectedUrl) : null;
            startResults(lastSearch, local);
            if (!local?.ideas.some(item => item.saved_url === state.selectedUrl)) {
                const selected = await savedDetails([state.selectedUrl]);
                if (selected.ideas.length) renderCard(selected.ideas[0], selected);
            }
            savedLimit = state.savedLimit || 6;
            restored.forEach(addResults);
            updateResults();
            conflicts.open = state.expanded;
            await selection.restore(state.selection);
            show("results", state.scroll);
        });
    });
}
initRecipeDiscovery(document.getElementById("recipeDiscovery"));
