(() => {
    "use strict";
    const panel = document.querySelector("[data-intake]");
    if (!panel) return;
    const catalog = panel.querySelector("[data-catalog]");
    const receipt = panel.querySelector("[data-confirmation]");
    const form = panel.querySelector("#feedbackForm");
    const type = form.querySelector("#feedbackTypeInput");
    const store = form.querySelector("[data-store]");
    const assessment = form.querySelector("[data-assessment]");
    const technical = form.querySelector("[data-technical]");
    const consent = form.elements.include_diagnostics;
    const diagnostics = form.querySelector("[data-diagnostics]");
    const requirements = Array.from(form.querySelectorAll("[data-required]"));
    const fields = Array.from(form.querySelectorAll(".intake-field :is(input,select,textarea)"));
    form.noValidate = true;

    function show(step) {
        for (const part of [catalog, form, receipt]) part.hidden = step !== part;
        if (!panel.hidden) {
            step.querySelector("h4").focus({preventScroll:true});
            panel.scrollIntoView({block:"start", behavior:"instant"});
        }
    }

    function problem(field) {
        if (field.required && !field.value.trim()) return "This field is required.";
        if (field.type === "url" && field.value) {
            try {
                const url = new URL(field.value);
                if (!["http:", "https:"].includes(url.protocol) || url.username || url.password)
                    return "Use an HTTP or HTTPS link without login details.";
            } catch {
                return "Enter a valid recipe link.";
            }
        }
        return field.validationMessage;
    }

    function validate(field) {
        const message = problem(field);
        let error = field.parentElement.querySelector(".intake-error");
        if (!message) {
            error?.remove();
            field.removeAttribute("aria-invalid");
            field.removeAttribute("aria-describedby");
            return true;
        }
        if (!error) {
            error = document.createElement("small");
            error.className = "intake-error";
            error.id = "intake-error-" + fields.indexOf(field);
            field.after(error);
        }
        error.textContent = message;
        field.setAttribute("aria-invalid", "true");
        field.setAttribute("aria-describedby", error.id);
        return false;
    }

    function progress() {
        let done = 0, total = 0;
        for (const item of requirements) {
            const field = form.elements.namedItem(item.dataset.required);
            item.hidden = field.matches(":disabled");
            if (item.hidden) continue;
            const complete = !problem(field);
            item.classList.toggle("complete", complete);
            item.setAttribute("aria-label", item.textContent.trim() + (complete ? " complete" : " incomplete"));
            total++;
            if (complete) done++;
        }
        const percent = total ? Math.round(done * 100 / total) : 0;
        const status = form.querySelector("[data-percent]");
        const text = percent + "% · " + done + " of " + total;
        if (status.textContent !== text) status.textContent = text;
        form.querySelector(".intake-summary progress").value = percent;
        form.querySelector("[data-report]").textContent =
            [form.elements.scope.value, form.elements.effect.value].filter(Boolean).join(" · ") || "Not selected";
    }

    // Only collect coarse browser/device families after consent. No raw URL or user agent is sent.
    function updateDiagnostics() {
        diagnostics.hidden = diagnostics.disabled = !consent.checked || consent.disabled;
        if (diagnostics.disabled) {
            for (const field of diagnostics.elements) field.value = "";
            return;
        }
        const ua = navigator.userAgent;
        const ipad = /iPad/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
        form.elements.browser.value = /Edg/.test(ua) ? "Edge" : /Firefox|FxiOS/.test(ua) ? "Firefox" :
            /Chrome|CriOS/.test(ua) ? "Chrome" : /Safari/.test(ua) ? "Safari" : "Other";
        form.elements.platform.value = ipad || /iPhone|iPod/.test(ua) ? "iOS" : /Android/.test(ua) ? "Android" :
            /Windows/.test(ua) ? "Windows" : /Macintosh/.test(ua) ? "macOS" : /Linux/.test(ua) ? "Linux" : "Other";
        form.elements.device.value = ipad || (/Android/.test(ua) && !/Mobile/.test(ua)) ? "Tablet" :
            /Mobile|iPhone/.test(ua) ? "Phone" : "Computer";
        form.elements.captured_at.value = new Date().toISOString();
    }

    function choose(kind) {
        if (form.hasAttribute("aria-busy")) return;
        type.value = kind;
        const option = type.selectedOptions[0];
        const card = option.dataset.card;
        const hasImpact = option.hasAttribute("data-impact");
        for (const element of form.querySelectorAll("[data-title]:not(option)")) element.textContent = option.dataset.title;
        for (const button of catalog.querySelectorAll("[data-category-card]"))
            button.setAttribute("aria-pressed", String(button.dataset.categoryCard === card));
        form.elements.description.placeholder = option.dataset.prompt;
        form.querySelector("[data-category-name]").textContent = card === "Store Issue" ? kind : option.dataset.title;
        store.hidden = card !== "Store Issue";
        if (!store.hidden) store.querySelector("select").value = kind;
        for (const group of form.querySelectorAll("[data-extras]"))
            group.disabled = group.hidden = group.dataset.extras !== card;
        assessment.disabled = assessment.hidden = !hasImpact;
        for (const row of form.querySelectorAll("[data-impact-row]")) row.hidden = !hasImpact;
        consent.disabled = technical.hidden = !hasImpact;
        if (!hasImpact) {
            technical.open = consent.checked = false;
            updateDiagnostics();
        }
        progress();
        if (form.hidden) show(form);
    }

    function reset() {
        for (const error of form.querySelectorAll(".intake-error")) error.remove();
        for (const field of fields) {
            field.removeAttribute("aria-invalid");
            field.removeAttribute("aria-describedby");
        }
        for (const button of catalog.querySelectorAll("[data-category-card]")) button.setAttribute("aria-pressed", "false");
        technical.open = false;
        updateDiagnostics();
    }

    panel.addEventListener("intake-open", () => show(form.hidden ? catalog : form));
    for (const button of catalog.querySelectorAll("[data-category-card]")) {
        button.onclick = () => choose(button.dataset.categoryCard === "Store Issue" ? store.querySelector("select").value : button.dataset.categoryCard);
    }
    for (const button of form.querySelectorAll("[data-change]")) button.onclick = () => show(catalog);
    store.querySelector("select").onchange = event => choose(event.target.value);
    type.onchange = () => choose(type.value); // Existing Request Store shortcut
    consent.onchange = updateDiagnostics;
    form.addEventListener("input", event => {
        if (event.target.hasAttribute("aria-invalid")) validate(event.target);
        progress();
    });
    form.addEventListener("focusout", event => {
        if (fields.includes(event.target) && event.target.value && !form.hasAttribute("aria-busy")) validate(event.target);
    });
    // Validate before the shared upload handler snapshots and disables the controls.
    form.addEventListener("submit", event => {
        if (form.hasAttribute("aria-busy") || form.hidden || panel.hidden) {
            event.preventDefault();
            event.stopImmediatePropagation();
            return;
        }
        const invalid = fields.filter(field => field.willValidate && !validate(field));
        if (invalid.length) {
            event.preventDefault();
            event.stopImmediatePropagation();
            invalid[0].focus();
        }
    }, true);
    form.querySelector("[data-cancel]").onclick = () => {
        const dirty = fields.some(field => field.matches("input:not([readonly]), textarea, [data-assessment] select") && field.value)
            || form.querySelector(".feedback-file") || consent.checked;
        if (dirty && !window.confirm("Discard this ticket draft and its attachments?")) return;
        form.reset();
        form.querySelector("[data-clear]").click();
        reset();
        show(catalog);
        catalog.querySelector("[data-return]").click();
    };
    form.addEventListener("ticket-saved", event => {
        const result = event.detail;
        receipt.querySelector("[data-saved-id]").textContent = result.display_id;
        receipt.querySelector("[data-saved-status]").textContent = result.status;
        const routing = receipt.querySelector("[data-saved-routing]");
        routing.textContent = result.ai_state === "active" ? "The AI assistant has replied. Open your ticket to see the answer."
            : result.ai_state === "escalated" ? "Your ticket has been sent to human support." : "";
        routing.hidden = !routing.textContent;
        receipt.querySelector("[data-saved-category]").textContent = form.querySelector("[data-category-name]").textContent;
        receipt.querySelector("[data-open-saved]").dataset.openSaved = result.feedback_id;
        reset();
        show(receipt);
    });
})();
