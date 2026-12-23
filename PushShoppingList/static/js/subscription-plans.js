(() => {
    "use strict";
    const panel = document.getElementById("subscriptionPlans");
    if (!panel) return;

    // Read the same ordered catalog as the comparison table. Selection stays local.
    const cards = [...panel.querySelectorAll("[data-plan]")];
    const needs = [...panel.querySelectorAll("[data-need]")];
    const amounts = [...panel.querySelectorAll("[data-amount]")];
    const title = panel.querySelector("[data-fit-name]");
    const reason = panel.querySelector("[data-fit-reason]");
    const list = new Intl.ListFormat("en", {type: "conjunction"});

    function missing(card) {
        const features = card.dataset.features.split(" ");
        const gaps = needs.filter(box => box.checked && !features.includes(box.dataset.need))
            .map(box => box.dataset.label);
        for (const input of amounts) {
            const key = input.dataset.amount;
            if (input.valueAsNumber > Number(card.dataset[key])) {
                gaps.push(input.valueAsNumber.toLocaleString() + (key === "imports" ? " imports" : " scans"));
            }
        }
        return gaps;
    }

    function recommend(example = false) {
        const valid = amounts.every(input => input.validity.valid && Number.isSafeInteger(input.valueAsNumber));
        const index = valid ? cards.findIndex(card => !missing(card).length) : -1;
        cards.forEach((card, i) => card.toggleAttribute("data-best-fit", !example && i === index));
        if (!valid) {
            title.textContent = "Check your monthly estimates.";
            reason.textContent = "Enter a whole number of zero or more in both fields.";
        } else if (index < 0) {
            const top = cards[cards.length - 1];
            title.textContent = "Above the " + top.dataset.name + " allowance.";
            reason.textContent = "Your estimate of " + list.format(missing(top)) + " exceeds the proposed monthly allowance.";
        } else {
            title.textContent = cards[index].dataset.name + (example ? " fits this example." : " is your best fit.");
            reason.textContent = index === 0 ? "Your activity fits within the included monthly allowances." :
                "It’s the lowest tier that covers " + list.format(missing(cards[index - 1])) + ".";
        }
    }

    for (const input of amounts) {
        const slider = panel.querySelector('[data-slider="' + input.dataset.amount + '"]');
        slider.addEventListener("input", () => {
            input.value = slider.value;
            recommend();
        });
        input.addEventListener("input", () => {
            slider.value = input.value || "0";
            recommend();
        });
    }
    needs.forEach(box => box.addEventListener("change", () => recommend()));
    recommend(true);

    for (const radio of panel.querySelectorAll('[name="planFrequency"]')) {
        radio.addEventListener("change", () => {
            for (const price of panel.querySelectorAll("[data-price]")) {
                price.hidden = price.dataset.price !== radio.value;
            }
        });
    }
    const comparison = panel.querySelector(".plan-comparison");
    for (const button of panel.querySelectorAll("[data-compare-plan]")) {
        button.addEventListener("click", () => {
            for (const cell of comparison.querySelectorAll("[data-column]")) {
                cell.classList.toggle("plan-selected", cell.dataset.column === button.dataset.comparePlan);
            }
            comparison.querySelector("thead .plan-selected").focus({preventScroll: true});
            comparison.scrollIntoView({block: "start"});
        });
    }
})();
