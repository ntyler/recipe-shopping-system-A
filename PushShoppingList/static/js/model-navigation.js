// The dashboard owns health classification. Other pages in the same admin tab
// may reuse its expiring counts, without loading the catalog or any model IDs.
(() => {
    const owner = document.querySelector("[data-model-owner]")?.dataset.modelOwner;
    const badges = [...document.querySelectorAll("[data-model-badge]")];
    if (!owner || !badges.length) return;

    const key = "aiPantry.modelHealth." + owner;
    const tip = document.createElement("div");
    tip.id = "modelNavigationHealth";
    tip.className = "model-nav-tooltip";
    tip.setAttribute("role", "tooltip");
    tip.hidden = true;
    document.body.append(tip);
    let anchor, timer;

    function close() {
        tip.hidden = true;
        anchor = null;
    }

    function show(badge) {
        if (badge.hidden) return;
        anchor = badge;
        tip.hidden = false;
        const rect = badge.getBoundingClientRect();
        const gap = 10;
        const left = Math.min(innerWidth - tip.offsetWidth - gap, rect.right - tip.offsetWidth);
        const top = rect.bottom + gap + tip.offsetHeight <= innerHeight
            ? rect.bottom + gap : rect.top - gap - tip.offsetHeight;
        tip.style.left = Math.max(gap, left) + "px";
        tip.style.top = Math.max(gap, top) + "px";
    }

    function update(counts, validUntil) {
        clearTimeout(timer);
        close();
        const remaining = Date.parse(validUntil) - Date.now();
        if (!(remaining > 0) || !Number.isInteger(counts?.Issues)) counts = null;
        if (counts) timer = setTimeout(() => update(null), remaining);
        try {
            if (counts) sessionStorage.setItem(key, JSON.stringify({counts, validUntil}));
            else sessionStorage.removeItem(key);
        } catch { /* Storage is optional. */ }

        const count = counts?.Issues;
        const critical = counts && (counts.Retired || counts.Unavailable || counts.Incompatible);
        const detail = ["Deprecated", "Retired", "Unavailable", "Incompatible", "Unverified"]
            .filter(status => counts?.[status]).map(status => counts[status] + " " + status.toLowerCase());
        const summary = !counts ? "Check model health to verify saved mappings."
            : count === 1 ? "1 saved mapping needs attention." : count + " saved mappings need attention.";
        const title = document.createElement("strong");
        title.textContent = "Model health";
        tip.replaceChildren(title, summary);
        if (detail.length) {
            const breakdown = document.createElement("span");
            breakdown.textContent = detail.join(" · ");
            tip.append(breakdown);
        }
        for (const badge of badges) {
            const link = badge.closest("[data-model-nav]");
            badge.hidden = count === 0;
            badge.textContent = counts ? String(count) : "?";
            badge.dataset.severity = !counts ? "unknown" : critical ? "critical" : "warning";
            if (badge.hidden) link.removeAttribute("aria-describedby");
            else link.setAttribute("aria-describedby", tip.id);
        }
    }

    for (const badge of badges) {
        const link = badge.closest("[data-model-nav]");
        link.addEventListener("focus", () => {
            if (link.matches(":focus-visible")) show(badge);
        });
        link.addEventListener("blur", close);
        link.addEventListener("pointerleave", close);
        badge.addEventListener("pointerenter", event => {
            if (event.pointerType === "mouse") show(badge);
        });
        // Tapping the count previews details. The link label always navigates.
        badge.addEventListener("click", event => {
            event.preventDefault();
            event.stopPropagation();
            if (anchor === badge) close();
            else show(badge);
        });
        link.addEventListener("click", close);
    }
    document.addEventListener("keydown", event => {
        if (event.key === "Escape" && anchor) {
            event.preventDefault();
            event.stopPropagation();
            close();
        }
    }, true);
    document.addEventListener("pointerdown", event => {
        if (event.target !== anchor) close();
    });
    window.addEventListener("resize", close);
    document.addEventListener("scroll", close, true);
    window.modelNavigation = {update};
    let cached;
    try { cached = JSON.parse(sessionStorage.getItem(key)); } catch { /* No cache. */ }
    update(cached?.counts, cached?.validUntil);
})();
