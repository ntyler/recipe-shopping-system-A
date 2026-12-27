"""Deterministic label evidence for shopping candidates. No provider calls."""
import math
import operator
import re

from PushShoppingList.services import ingredient_assessments, ingredient_relationships as relationships

CATEGORIES = ("require", "avoid", "review", "prefer")
MASS_MG = {"g": 1000, "mg": 1, "mcg": .001, "µg": .001, "μg": .001}
COMPARISONS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}
LIMIT = re.compile(r"([a-z][a-z ]*?)\s*(<=|>=|<|>)\s*(\d+(?:\.\d+)?)\s*(mcg|[μµ]g|mg|g)\s*(?:/|per\s+)serving")
SOURCES = {
    "ingredients": "Ingredients", "ingredients_text": "Ingredients",
    "ingredient_statement": "Ingredient statement", "allergens": "Allergens",
    "allergen_statement": "Allergen statement", "certifications": "Certifications",
    "verified_attributes": "Product attributes", "product_name": "Product name",
    "name": "Product name", "title": "Title", "description": "Description", "brand": "Brand",
}


def _strings(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if item is True:
                yield str(key).replace("_", " ")
            elif item:
                yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, str) and value.strip():
        yield value.strip()


def _words(value):
    return re.sub(r"[\s‐‑–-]+", " ", value.lower()).strip()


def term_matches(text, term):
    text, term = _words(text), _words(str(term or ""))
    if not term:
        return False
    pattern = re.escape(term)
    if term in {"peanut", "almond", "walnut", "cashew", "egg", "hazelnut", "pecan", "pistachio"}:
        pattern += "s?"
    for match in re.finditer(r"(?<!\w)" + pattern + r"(?!\w)", text):
        before, after = text[:match.start()], text[match.end():]
        if re.search(r"\b(?:non|no|not|without|free of|free from|does not contain|contains no|no added)\s+$", before):
            continue
        if re.match(r"^ free\b", after):
            continue
        return True
    return False


def food_match(text, term):
    """Expand food exclusions and review rules only. Keep other filters literal."""
    hit = relationships.assess(text, term, term_matches)
    if hit and hit.state not in ("verified_compatible", "no_identified_conflict"):
        return hit


def _source_values(product):
    for key, source in SOURCES.items():
        value = product.get(key)
        if key == "ingredients" and isinstance(value, list):
            for item in value:
                if isinstance(item, dict) and any(k in item for k in (
                        "ingredient", "name", "ingredient_id", "master_ingredient_id", "options",
                        *relationships.COMPOSITION_FIELDS)):
                    yield source, item
                else:
                    for text in _strings(item):
                        yield source, text
        else:
            for text in _strings(value):
                yield source, text


def _sources(product):
    """Retain the product scope when splitting a shopping label into sources."""
    scope = ingredient_assessments.product_fields(product)
    if product.get("brand"):
        scope["brand"] = product["brand"]
    if any(product.get(k) for k in ("name", "product_name", "title")):
        label = product.get("ingredients") or product.get("ingredients_text") or product.get("ingredient_statement")
        if label:
            scope.setdefault("formulation", label)
    for source, value in _source_values(product):
        if scope:
            value = {**scope, **(value if isinstance(value, dict) else {"ingredient": value})}
        yield source, value


def _label(value):
    if isinstance(value, str):
        return value
    return " ".join(str(value[k]) for k in ("ingredient", "name", "original_text",
                                             "purchasable_item") if value.get(k))


def _number(value):
    try:
        number = float(value)
        if math.isfinite(number) and number >= 0 and not isinstance(value, bool):
            return number
    except (ValueError, TypeError, OverflowError):
        pass
    return None


def _nutrient(product, limit):
    """Compare mass only when the source explicitly identifies the serving basis."""
    nutrient, comparison, threshold, unit = limit.groups()
    facts = product.get("nutrition_facts") or product.get("nutrition")
    if not isinstance(facts, dict):
        return None, ""
    per_serving = facts.get("per_serving")
    values = per_serving if isinstance(per_serving, dict) else facts
    basis = values.get("basis", facts.get("basis", ""))
    serving = facts.get("serving_size") or facts.get("servingSize")
    if basis and basis not in ("serving", "per_serving", "per serving") and values is facts:
        return None, ""
    if not (serving or basis or isinstance(per_serving, dict)):
        return None, ""
    key = re.sub("[^a-z]", "", nutrient)
    for field, raw in values.items():
        name = re.sub("[^a-z]", "", str(field).lower()).removesuffix("content")
        if name != key:
            continue
        if isinstance(raw, dict):
            if raw.get("basis", "serving") not in ("serving", "per_serving", "per serving"):
                continue
            amount, source_unit = _number(raw.get("amount", raw.get("value"))), str(raw.get("unit")).lower()
        else:
            matched = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(mcg|[μµ]g|mg|g)", str(raw).strip().lower())
            if not matched:
                continue
            amount, source_unit = _number(matched[1]), matched[2]
        if amount is None or source_unit not in MASS_MG:
            continue
        met = COMPARISONS[comparison](amount * MASS_MG[source_unit], float(threshold) * MASS_MG[unit])
        evidence = f"Nutrition facts · {amount:g} {source_unit} per serving"
        return met, evidence + (f" ({serving})" if serving else "")
    return None, ""


def contradictions(rules):
    # Required terms are alternatives. Only flag a hard contradiction when
    # every way to satisfy the requirement is explicitly avoided.
    avoid = [(r, {_words(t) for t in r["terms"]}) for r in rules.get("avoid", [])]
    excluded = set().union(*(terms for _, terms in avoid))
    for required in rules.get("require", []):
        terms = {_words(t) for t in required["terms"]}
        if terms and terms <= excluded:
            yield required, [r for r, blocked in avoid if terms & blocked]


def conflicting_terms(rules):
    return [rule["label"] for rule, _ in contradictions(rules)]


def configuration_conflicts(rules, household=None):
    def describe(rule):
        if not household or not rule.get("sources"):
            return rule["label"]
        return ", ".join(f'{s["label"]} ({household.names(s["people"])}, owner {household.names([s["owner"]])})'
                         for s in rule["sources"])

    return [f'Required · {describe(required)} / Avoid · {", ".join(map(describe, avoided))}'
            for required, avoided in contradictions(rules)]


def evaluate_product(product, rules):
    product = product if isinstance(product, dict) else {"name": str(product or "")}
    from . import rule_analysis
    sources = list(_sources(product))
    # Reuse the parsed source, never its verdict. Every term and rule still
    # gets its own traversal, evidence, coverage and exception checks.
    prepared = {}
    component_names = None
    ingredients = [value for source, value in sources if source.startswith("Ingredient")]
    verified = {_words(s) for s in _strings(product.get("verified_attributes"))}
    if product.get("is_organic") is True:
        sources.append(("Organic attribute", "organic"))
    has_ingredients = any(
        source.startswith("Ingredient") and _words(_label(text)) not in
        ("n/a", "none", "unknown", "not available", "unavailable", "see package", "see label")
        for source, text in sources
    )
    result = {"missing_required": [], "blocked_by": [], "review": [], "preferred": [],
              "insufficient": [], "checks": []}
    matches = {"require": "required", "avoid": "blocked", "review": "review", "prefer": "preferred"}
    for category in CATEGORIES:
        for rule in rules.get(category, []):
            label = rule["label"]
            unknown = False
            source = term = ""
            evidence = None
            evidence_source = ""
            for candidate in rule["terms"]:
                limit = LIMIT.fullmatch(candidate.lower())
                if limit:
                    met, nutrient_source = _nutrient(product, limit)
                    unknown |= met is None
                    if met is None:
                        continue
                    source = nutrient_source
                    if met:
                        term = candidate
                        break
                elif re.search(r"[<>]|\b\d+(?:\.\d+)?\s*(?:mg|mcg|g|µg)\b", candidate):
                    unknown = True
                else:
                    for name, value in sources:
                        if category in ("avoid", "review"):
                            hit = relationships.assess(value, candidate, term_matches, sources=prepared,
                                                       coverage=name.startswith("Ingredient"),
                                                       ingredient=name.startswith("Ingredient"))
                            if hit and relationships.strongest((evidence, hit)) is hit:
                                evidence, evidence_source = hit, name
                            if hit and not hit.possible:
                                term, source = hit.term, name
                                break
                        elif relationships.qualification(value) and term_matches(_label(value), candidate):
                            unknown = True
                        elif term_matches(_label(value), candidate):
                            term, source = candidate, name
                            break
                    if term:
                        break
                    unknown |= not has_ingredients
            if category in ("avoid", "review") and len(rule["terms"]) == 1:
                target = _words(rule["terms"][0])
                if target + " free" in verified:
                    exception = relationships.Evidence(target, "verified_compatible",
                                                       ("Verified free from " + target.title(),), "Product attributes")
                    evidence = relationships.reconcile_exception(evidence, exception)
                    unknown = False
            if term:
                outcome = matches[category]
                if category != "require":
                    result[{"avoid": "blocked_by", "review": "review", "prefer": "preferred"}[category]].append(label)
            elif evidence and evidence.state in ("potential_conflict", "cross_contact"):
                term, source = evidence.term, evidence_source
                outcome = "review"
                if category == "avoid" and evidence.exclude:
                    result["blocked_by"].append(label)
                    source += " · Excluded by precaution, check label"
                else:
                    source += " · Possible match, check label"
                    result["review"].append(label)
            else:
                if category == "require":
                    result["missing_required"].append(label)
                if unknown or (evidence and evidence.state == "unknown"):
                    result["insufficient"].append(label)
                    outcome = "unknown"
                    source = evidence_source if evidence and evidence.provenance == "Ingredient source" else (
                        "Incomplete label or per-serving information")
                else:
                    outcome = "missing" if category == "require" else "no_match"
                    source = source or "No match in available product information"
            check = {"category": category, "label": label, "outcome": outcome,
                     "term": term, "source": source}
            if evidence:
                check.update(state=evidence.state, chain=evidence.chain, provenance=evidence.provenance)
                if evidence.exclude and category == "avoid":
                    check["excluded_by_precaution"] = True
                if evidence.state == "confirmed_conflict":
                    check["presence"] = "confirmed"
                    if category == "review":
                        check["state"] = "review"
                if evidence.state == "unknown" and evidence.provenance == "Ingredient assessment":
                    check["generic"] = True
            if (ingredients and category in ("avoid", "review") and outcome != "blocked"
                    and not (evidence and evidence.warning)):
                if component_names is None:
                    component_names = [(item, ingredient_assessments.identity(item))
                                       for item in rule_analysis.selected_components(ingredients)]
                rule_analysis.reconcile(check, rule, ingredients, components=component_names)
                if check["outcome"] != outcome:
                    if outcome == "unknown":
                        result["insufficient"].remove(label)
                    if check["outcome"] == "review":
                        result["review"].append(label)
                    elif check["outcome"] == "unknown":
                        result["insufficient"].append(label)
            result["checks"].append(check)
    for label in conflicting_terms(rules):
        result["blocked_by"].append("Rule conflict · " + label)
    result["ok"] = not (result["missing_required"] or result["blocked_by"])
    result["needs_review"] = bool(not result["ok"] or result["review"] or result["insufficient"])
    return result
