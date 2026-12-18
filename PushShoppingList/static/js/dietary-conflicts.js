// Shared by the saved dashboard, draft organizer and optional dietary guide.
function dietaryComparisonTerm(value) {
    return value.toLowerCase().trim().replace(/[-\s]+/g, " ").replace(/\bproducts?$/, "").trim();
}

function dietaryFreeTerm(value) {
    return value.match(/^(.+) free$/)?.[1] || value.match(/^free (?:from|of) (.+)$/)?.[1];
}

function dietaryConflict(rule, other) {
    const a = rule.terms.map(dietaryComparisonTerm), b = other.terms.map(dietaryComparisonTerm);
    const same = dietaryComparisonTerm(rule.label) === dietaryComparisonTerm(other.label);
    const overlap = a.some(t => b.includes(t));
    const opposite = a.some(t => b.some(u => dietaryFreeTerm(t) === u || dietaryFreeTerm(u) === t));
    const excludes = key => key === "avoid";
    if ((opposite && excludes(rule.key) === excludes(other.key)) ||
        (overlap && excludes(rule.key) !== excludes(other.key))) return "Contradiction";
    if (same || overlap) return rule.key === other.key ? "Similar rule" : "Overlapping terms";
    return "";
}
