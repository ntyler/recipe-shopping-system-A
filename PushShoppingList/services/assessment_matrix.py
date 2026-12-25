"""Presentation and evidence for the recipe projection of rule_analysis.matrix.

Keep every occurrence, including identical names. Only the chosen top-level
components count towards the recipe; their descendants are supporting evidence.
"""
from collections import Counter, OrderedDict
from threading import Lock
import re

from . import food_answers, ingredient_assessments as ai, ingredient_relationships as links
from . import ingredient_terms, product_food_checks as products, rule_analysis as analysis

ENGINE = 1
STATUSES = {"confirmed_conflict", "possible_conflict", "no_evident_conflict",
            "insufficient_information", "preference_met", "preference_not_met",
            "preference_unverified", "not_applicable"}
ATTENTION = {"confirmed_conflict", "possible_conflict"}
_CACHE = OrderedDict()
_LOCK = Lock()


def _load_saved(url):
    # Same actor-scoped, local-only reader as recipe preview. Never fetch a
    # submitted URL, follow a filename, or switch to a different recipe owner.
    from .recipe_edit_service import load_recipe_output
    return load_recipe_output(url)


def _expand(item, read, path=(), depth=0, budget=None):
    if not isinstance(item, dict):
        return item
    if budget is None:
        budget = [2048]
    budget[0] -= 1
    if depth >= 22 or budget[0] < 0:
        return {"ingredient": "Unknown component", "composition_status": "unknown"}
    item = dict(item)
    item.pop("link_problem", None)
    product = item.get("selected_product")
    if isinstance(product, dict):
        # Only explicit, already attached label fields. Never fetch a guessed
        # product, or accept a nested record as a verified exception.
        for key in ("ingredients_text", "ingredient_statement", "allergen_statement", "allergens",
                    "may_contain", "certifications", "ingredients"):
            field = "ingredient_statement" if key == "ingredients" else key
            if key in product:
                values = [item.get(field), product[key]]
                item[field] = [s for v in values for s in (v if isinstance(v, list) else [v]) if isinstance(s, str)]
        for field in ("is_organic", "product_name"):
            if field in product and field not in item:
                item[field] = product[field]
    for key in (*links.CHILD_FIELDS, "options", "items"):
        if isinstance(item.get(key), list):
            item[key] = [_expand(child, read, path, depth + 1, budget) for child in item[key]]
    url = item.get("linked_recipe_url") or item.get("subrecipe_url")
    if not url:
        return item
    if not isinstance(url, str) or len(url) > 2048 or url in path:
        saved = None
    else:
        saved = read(url)
    if not saved or not isinstance(saved.get("ingredients"), list) or not saved["ingredients"]:
        item["composition_status"] = "unknown"
        item["link_problem"] = "Circular recipe reference" if url in path else "Linked ingredient list unavailable"
        return item
    # Never change the draft or return an entire linked recipe in the response.
    from .ingredient_option_service import ingredient_requirements
    nested = [_expand(group, read, (*path, url), depth + 1, budget) for group in ingredient_requirements(saved)]
    if not nested:
        item.update(composition_status="unknown", link_problem="Linked ingredient list unavailable")
        return item
    existing = item.get("ingredient_groups") or []
    item["ingredient_groups"] = [*existing, *nested]
    return item


def _attribute(item, terms, check):
    # OR semantics. Missing and explicitly negated are different states.
    values = [item.get(k) for k in ("ingredient", "name", "original_text", "purchasable_item", "product_name")]
    certs = item.get("certifications")
    values.extend(certs if isinstance(certs, list) else [certs])
    values = [ai.normalize(s) for s in values if isinstance(s, str)]
    if type(item.get("is_organic")) is bool:
        values.append("organic" if item["is_organic"] else "non organic")
    positive, negative = set(), set()
    for term in terms:
        for text in values:
            if products.term_matches(text, term) and not re.search(r"\b(?:possibly|maybe|if available|optional)\b", text):
                positive.add(term)
            if re.search(r"\b(?:non|not|no|without) " + re.escape(term) + r"\b", text):
                negative.add(term)
    if positive - negative and not links.qualification(item):
        return True, sorted(positive - negative)[0]
    if terms and negative == terms and not positive:
        return False, ", ".join(sorted(terms))
    if check["outcome"] in ("preferred", "required") and products.LIMIT.fullmatch(check["term"].lower()):
        return True, check["term"]
    return None, " or ".join(sorted(terms))


def _verdict(item, rule, cell, display):
    terms = {ai.normalize(t) for t in rule["terms"]}
    target = " or ".join(sorted(terms))
    category = cell["category"]
    chain = list(filter(None, cell.get("chain", ())))
    provenance = cell.get("provenance") or cell["source"]
    term = cell["term"] or target
    if category in ("prefer", "require"):
        met, attribute = _attribute(item, terms, cell)
        if met is None:
            return ("preference_unverified" if category == "prefer" else "insufficient_information",
                    f"{attribute.capitalize()} status was not provided." if len(terms) == 1 else
                    f"No conclusive declaration for {attribute}.", "Missing declaration",
                    [f"Verify {attribute} on the product or with its supplier."], [])
        return (("preference_met" if met else "preference_not_met") if category == "prefer" else
                ("no_evident_conflict" if met else "confirmed_conflict"),
                f"The declaration for {display} {'lists' if met else 'excludes'} {attribute}.",
                "Declared attribute", [], [attribute])
    if cell.get("presence") == "confirmed" or cell["outcome"] == "blocked":
        return ("confirmed_conflict" if category == "avoid" else "possible_conflict",
                f"{display} matches {term}. " + " → ".join(chain), provenance,
                [] if category == "avoid" else [f"Review the declared {term}."], [term])
    if cell.get("state") in ("cross_contact", "potential_conflict"):
        basis = " → ".join(chain)
        step = cell["ai"].get("verify")
        if not step or step.lower().rstrip(".") in ("check the label", "check label", "check the ingredient list"):
            step = f"Check the declaration and preparation for {term}."
        return ("possible_conflict", basis or f"{display} may involve {term}.", provenance, [step], [term])
    if cell.get("state") != "verified_compatible":
        if not any(item.get(k) for k in (*links.CHILD_FIELDS, "ingredient_statement", "ingredients_text")):
            blocked = ai.decisions_for(item, ai.snapshot())
            for substance, detail in ingredient_terms.formulation(ai.normalize(display), terms, products.term_matches):
                if any(t in blocked or food_answers.evidence(item, t)[1] for t in terms):
                    continue
                return ("possible_conflict", f"Some formulations of {display} use {detail} ({substance}).",
                        "Common formulation", [f"Check the ingredient list or recipe for {substance}."], [substance])
        if item.get("link_problem") or (cell["outcome"] == "unknown" and not cell.get("generic")):
            return ("insufficient_information", item.get("link_problem") or " → ".join(chain)
                    or f"The source of {display} is incomplete.", provenance,
                    [f"Obtain the full composition of {display} to check for {target}."], [])
        if cell["ai"].get("finding") in ("unknown", "verify") and not cell["ai"].get("decision"):
            return ("insufficient_information", cell["ai"]["reason"], "Unverified AI analysis",
                    [cell["ai"]["verify"] or f"Verify {target} in {display}."], [])
        if cell.get("generic") and cell["ai"].get("finding") != "no_indication" and (
                ai.VARIABLE.search(ai.normalize(display)) or not ai.identity(item)) and not any(
                    item.get(k) for k in (*links.CHILD_FIELDS, "ingredient_statement", "ingredients_text")):
            return ("insufficient_information", f"The full formulation of {display} is unavailable.",
                    "Missing composition", [f"Obtain the ingredient list to check for {target}."], [])
    return ("no_evident_conflict", f"No indication of {target} in the available evidence for {display}.",
            "Available ingredient information", [], [])


def _group(household, rule):
    from .food_profiles_service import is_health
    names = set()
    for source in rule.get("sources", ()):
        if source["owner"] not in household.expand(household.selection):
            continue
        doc = household.docs.get(source["owner"], {})
        for profile in doc.get("_dietary", {}).get("profiles", ()):
            if profile["enabled"] and source["id"] in profile["rule_ids"] and not is_health(profile):
                names.add(profile["name"])
    return ", ".join(sorted(names)) or "General"


class Projection:
    def __init__(self, recipe_id, rules, household, data):
        self.recipe_id, self.rules, self.data = recipe_id, rules, data
        self.saved = {}
        self.expanded = {}
        self.ids = set()
        self.plan = {}
        self.columns = []
        self.ordered = []
        for category in products.CATEGORIES:
            for rule in rules.get(category, ()):
                self.ordered.append((category, rule))
                sources = sorted((s["owner"], s["id"]) for s in rule.get("sources", ()))
                rid = analysis.key(category, rule)
                self.columns.append(dict(id=food_answers.fingerprint(sources or [rid, len(self.columns)]),
                                         key=rid, label=rule["label"], category=category,
                                         group=_group(household, rule)))
        # Do not memoize mutable answer/AI history across requests. The SQLite
        # pair cache already provides versioned reuse for that evidence.
        self.namespace = None
        if data.get("user") and not any(data.get(k) for k in (
                "answers", "decisions", "pairs", "rows", "requests", "unavailable")):
            self.namespace = food_answers.fingerprint([
                ENGINE, analysis.VERSION, ai.VERSION, data["user"], household.selection,
                data["model"], data["enabled"], data["custom"], analysis.CONTEXT.get(), links.catalog()])

    def read(self, url):
        if url not in self.saved and len(self.saved) < 64:
            self.saved[url] = _load_saved(url)
        return self.saved.get(url)

    def evaluate(self, item):
        enriched = _expand(item, self.read)
        self.expanded[food_answers.fingerprint(item)] = enriched
        product = {"ingredients": [enriched]}
        for field in ("is_organic", "certifications", "product_name", "nutrition"):
            if field in enriched:
                product[field] = enriched[field]
        if not self.namespace:
            return products.evaluate_product(product, self.rules)
        # Only the checks are consumed by recipe_food_review.inspect_item.
        checks = []
        signature = food_answers.fingerprint([self.namespace, product])
        for category, rule in self.ordered:
            key = food_answers.fingerprint([signature, category, rule])
            with _LOCK:
                check = _CACHE.get(key)
            if check is None:
                check = products.evaluate_product(product, {category: [rule]})["checks"][0]
                with _LOCK:
                    _CACHE[key] = check
                    if len(_CACHE) > 8192:
                        _CACHE.popitem(last=False)
            checks.append(check.copy())
        return {"checks": checks}

    def decorate(self, row, item, position, name):
        if position is None:
            row["nested"] = True
        else:
            index, requirement, option, component = position
            row["position"] = [index, option, component]
        identity = [self.recipe_id, position[1:] if position else [row["path"], len(self.ids)]]
        iid = food_answers.fingerprint(identity)
        if iid in self.ids:
            raise ValueError("Duplicate ingredient identifier")
        self.ids.add(iid)
        # Join the existing composition report by name AND formulation. Two
        # products can share a display name but have different user decisions.
        row.update(id=iid, normalized=name, decision_scope=ai.decision_scope(item),
                   quantity=item.get("quantity"), unit=item.get("unit"))
        if name in self.data.get("requests", {}):
            row["composition_state"] = ai.status(name, self.data)[0]
        if len(row["checks"]) != len(self.columns):
            raise ValueError("Incomplete local comparison")
        enriched = self.expanded[food_answers.fingerprint(item)]
        for col, (_, rule), cell in zip(self.columns, self.ordered, row["checks"]):
            if (cell["label"], cell["category"]) != (col["label"], col["category"]):
                raise ValueError("Unexpected rule identifier")
            status, reason, evidence, verify, terms = _verdict(enriched, rule, cell, row["ingredient"])
            coverage = cell["ai"]["coverage"]
            state = {"pending": "processing", "failed": "retry_required", "unavailable": "failed",
                     "stale": "retry_required"}.get(coverage, "completed")
            if coverage == "missing" and status in ("possible_conflict", "insufficient_information"):
                state = "pending"
            if status not in STATUSES or not reason.strip():
                raise ValueError("Invalid local comparison")
            cell.update(rule_id=col["id"], status=status, explanation=reason, evidence=evidence,
                        verification=verify, matched_terms=terms if status != "possible_conflict" else [],
                        potential=terms if status == "possible_conflict" else [], processing=state,
                        method="Local and AI" if coverage == "assessed" else "Local")
            if coverage != "local_only" and (state != "completed" or status in (
                    "possible_conflict", "insufficient_information")):
                self.plan.setdefault(name, set()).add(col["key"])

    def finish(self, rows):
        selected = [r for r in rows if not r.get("nested") and not r["alternative"]]
        expected = {c["id"] for c in self.columns}
        if len(expected) != len(self.columns) or any(
                {c["rule_id"] for c in row["checks"]} != expected for row in rows):
            raise ValueError("Incomplete matrix")
        statuses, states = Counter(), Counter()
        affected = 0
        for row in selected:
            statuses.update(c["status"] for c in row["checks"])
            states.update(c["processing"] for c in row["checks"])
            affected += any(c["status"] in ATTENTION for c in row["checks"])
        return dict(recipe_id=self.recipe_id, columns=self.columns,
                    plan={name: sorted(keys) for name, keys in self.plan.items()},
                    summary=dict(ingredients=len(selected), total=len(selected)*len(expected),
                                 affected=affected, statuses=dict(statuses), states=dict(states),
                                 composition_failed=sum(r.get("composition_state") == "failed" for r in selected)))
