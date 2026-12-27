"""Read-only reconciliation of per-rule inferences with the shared label evaluator."""
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
import json
import re
import time

from . import allergen_mapping, ingredient_assessments as knowledge

VERSION = 2
CONTEXT = ContextVar("food_context", default="")
SWAP = ContextVar("food_swap", default=None)
# Never copy free-form recipe notes, menu text or profile details into a job.
CULINARY = re.compile(
    r"\b(?:peruvian|mexican|italian|chinese|japanese|thai|indian|korean|american|french|"
    r"greek|mediterranean|vietnamese|spanish|german|cajun|caribbean|brazilian|middle eastern|"
    r"fried|baked|boiled|grilled|steamed|smoked|roasted|raw|braised|stewed|simmered|"
    r"restaurant|homemade|packaged)\b", re.I)
PRIVATE = re.compile(r"\b(?:patient|doctor|diagnos\w*|medication|prescription|treatment|"
                     r"health|name|phone|address|email|allerg\w*|intoleran\w*|disease|"
                     r"my|our|for|call|ask|contact|personal|private|profile|account)\b", re.I)


def culinary_context(recipe):
    recipe = recipe or {}
    categories = recipe.get("recipe_categories") or recipe.get("categories") or {}
    parts = [str(source.get(k, "")) for source in (recipe, categories) if isinstance(source, dict)
             for k in ("cuisine_tags", "cuisine", "cooking_method", "source_type", "context")]
    if recipe.get("restaurant_id") or recipe.get("restaurant_name") or recipe.get("menu_section"):
        parts.append("restaurant")
    return ", ".join(sorted(set(CULINARY.findall(" ".join(parts).lower().replace("_", " "))))[:8])


@contextmanager
def using(context):
    token = CONTEXT.set(context)
    try:
        yield
    finally:
        CONTEXT.reset(token)


@contextmanager
def swap_details(item):
    quantity = str(item.get("quantity") or "").strip()
    unit = str(item.get("unit") or "").casefold().strip()
    token = SWAP.set(dict(quantity=quantity if re.fullmatch(r"[0-9./ ¼½¾-]{1,12}", quantity) else "",
                          unit=unit if re.fullmatch(r"(?:g|kg|mg|oz|lb|ml|l|cups?|tsp|tbsp|teaspoons?|tablespoons?)", unit) else "",
                          processing=knowledge.PROCESS.findall(str(item.get("preparation") or ""))[:4]))
    try:
        yield
    finally:
        SWAP.reset(token)


def permitted(text):
    from .dietary_preferences import HEALTH, classify
    return bool(knowledge.clean(text) and not PRIVATE.search(text)
                and classify(text) not in HEALTH and not re.search(r"https?:|www\.|\d{5}", text, re.I))


def custom_term(text):
    return bool(permitted(text) and len(text.split()) <= 5 and re.fullmatch(r"[\w '&#]{2,60}", text)
                and not re.search(r"\b\d+\s*(?:mg|mcg|g|[µμ]g|kcal|calories)\b", text, re.I))


def key(category, rule):
    terms = sorted({knowledge.normalize(t) for t in rule["terms"]})
    return sha256(json.dumps([category, terms], ensure_ascii=False).encode()).hexdigest()


def specifications(rules, custom, *, batched=True):
    """Only complete, authorized sets of alternatives can count toward AI coverage."""
    from .product_food_checks import CATEGORIES
    specs = {}
    for category in CATEGORIES:
        for rule in rules.get(category, ()):
            terms = sorted({knowledge.normalize(t) for t in rule["terms"]})
            if not terms or (not batched and len(terms) > 25):
                continue
            if all(t == "gluten" or allergen_mapping.topic(t) or (custom and custom_term(t)) for t in terms):
                specs[key(category, rule)] = dict(category=category, terms=terms)
    return specs


def current(row, data):
    return bool(row and row["model"] == data["model"] and row["version"] == VERSION
                and 0 <= time.time() - row["checked"] < knowledge.TTL)


def missing(name, context, keys, data):
    return tuple(k for k in sorted(keys) if not current(data["pairs"].get((name, context, k)), data))


def pair_info(name, context, rid, data, eligible, *, allowed=None):
    saved = data.get("pairs", {}).get((name, context, rid))
    if not name or not eligible or not (permitted(name) if allowed is None else allowed):
        return {"coverage": "local_only"}
    if data.get("unavailable"):
        return {"coverage": "unavailable"}
    claim = data.get("pair_jobs", {}).get((name, context, rid))
    if claim:
        return {"coverage": claim[0]}
    if current(saved, data):
        return dict(saved, coverage="assessed")
    return {"coverage": "stale" if saved else "missing" if data.get("enabled") else "off"}


def selected_components(values, depth=0):
    from .ingredient_relationships import child_groups
    if depth >= 24:
        return
    for item in values:
        if isinstance(item, (str, dict)):
            yield item
        if isinstance(item, dict):
            yield from selected_components((child for chosen, _, child in child_groups(item) if chosen), depth+1)


def reconcile(check, rule, values, *, components=None):
    """An inference can only add a review. It cannot certify, block or remove a finding."""
    from . import food_answers
    data = knowledge.snapshot()
    if not data.get("pairs") or check.get("state") in ("verified_compatible", "confirmed_conflict", "review"):
        return
    category = check["category"]
    rid = key(category, rule)
    rank = {"cross_contact": 3, "potential_conflict": 2, "verify": 1, "unknown": 1}
    if components is None:
        components = ((item, knowledge.identity(item)) for item in selected_components(values))
    for item, name in components:
        row = data["pairs"].get((name, CONTEXT.get(), rid))
        if not current(row, data) or category not in ("avoid", "review"):
            continue
        decisions = knowledge.decisions_for(item, data)
        # One rejected alternative cannot resolve an OR-rule's other terms.
        if all(knowledge.normalize(t) in decisions or
               food_answers.evidence(item, knowledge.normalize(t))[1] for t in rule["terms"]):
            continue
        finding = row["finding"]
        if finding not in rank or (not check.get("generic") and
                                   rank[finding] <= rank.get(check.get("state"), 0)):
            continue
        state = "unknown" if finding in ("verify", "unknown") else finding
        check.update(outcome="unknown" if state == "unknown" else "review", state=state,
                     source="Unverified AI rule analysis", provenance="ai · " + row["reason"],
                     chain=(name, row["reason"], row["verify"]), generic=finding == "unknown")


def matrix(items, rules, household, evaluations, *, recipe_id=None, package_items=None):
    """Local comparison and AI coverage are independent, including for unflagged items."""
    from .product_food_checks import evaluate_product, CATEGORIES, configuration_conflicts
    from .ingredient_relationships import child_groups, qualification
    data = knowledge.snapshot()
    if not data:
        return None
    specs = specifications(rules, data["custom"])
    ordered = [(key(c, r), r, household.names(r["people"])) for c in CATEGORIES for r in rules.get(c, ())]
    rows = []
    counts = {}
    failures = set()
    identities = set()
    compared = {}
    local_decisive = unresolved = 0
    now = int(time.time())

    if recipe_id is not None:
        from .assessment_matrix import Projection
        projection = Projection(recipe_id, rules, household, data)

    def visit(item, alternative, path, depth=0, position=None):
        nonlocal local_decisive, unresolved
        if depth >= 24:
            return
        if isinstance(item, str):
            item = {"ingredient": item}
        if not isinstance(item, dict):
            return
        name = knowledge.identity(item)
        display = knowledge.options.ingredient_name(item) or "Unknown ingredient"
        if not item.get("options"):
            # This cache lives for one projection, source and active household.
            # Match the entire input including notes, label evidence and selected children.
            signature = json.dumps(item, sort_keys=True, ensure_ascii=False)
            if signature not in compared:
                compared[signature] = (projection.evaluate(item) if recipe_id is not None else
                                       evaluate_product({"ingredients": [item]}, rules))
            result = compared[signature]
            if len(result["checks"]) != len(ordered):
                raise ValueError("Unexpected local rule coverage")
            if not depth:
                evaluations[id(item)] = result
            cells = []
            decisions = knowledge.decisions_for(item, data)
            if name:
                identities.add((name, knowledge.decision_scope(item)))
            allowed = permitted(name)
            for (rid, rule, profiles), check in zip(ordered, result["checks"]):
                info = pair_info(name, CONTEXT.get(), rid, data, rid in specs, allowed=allowed)
                coverage = info["coverage"]
                counts[coverage] = counts.get(coverage, 0) + 1
                if coverage == "failed":
                    # Only the current pair's claim can supply a diagnostic. Never
                    # forward arbitrary stored errors or claims from another context.
                    from .rule_analysis_jobs import FAILURE_MESSAGES
                    _, job = data["pair_jobs"][name, CONTEXT.get(), rid]
                    claim = data["requests"].get(knowledge.rule_claim(job, name))
                    if claim and claim[0] == job and claim[2] in FAILURE_MESSAGES.values():
                        failures.add(claim[2])
                if decisions and all(knowledge.normalize(t) in decisions for t in rule["terms"]):
                    info = dict(coverage=coverage, decision="User decision takes precedence")
                decisive = (check.get("presence") == "confirmed" or check.get("state") == "verified_compatible"
                            or check["outcome"] in ("blocked", "required", "preferred"))
                local_decisive += int(decisive)
                unresolved += int(not decisive and check["outcome"] in ("review", "unknown", "missing"))
                cells.append(dict(check, profiles=profiles, ai=info))
            row = dict(ingredient=display, alternative=alternative, path=path, checks=cells)
            if recipe_id is not None:
                projection.decorate(row, item, position, name)
                if package_items is not None:
                    package_items[row["id"]] = item
            rows.append(row)
        for selected, label, child in child_groups(item):
            qualifier = qualification(item)
            if qualifier and isinstance(child, (dict, str)):
                child = dict(child) if isinstance(child, dict) else {"ingredient": child}
                child["inferred" if qualifier == "Inferred ingredient" else "optional"] = True
            visit(child, alternative or not selected, " → ".join(filter(None, (path, display, label))), depth+1)

    for index, group in enumerate(items):
        selected = group.get("selected_option_id", group["options"][0]["id"])
        if recipe_id is not None and sum(option["id"] == selected for option in group["options"]) != 1:
            raise ValueError("Invalid assessment selection")
        for option in group["options"]:
            for component, item in enumerate(option["items"]):
                before = len(rows)
                visit(item, option["id"] != selected,
                      option.get("label", "") if len(group["options"]) > 1 else "",
                      position=(index, group.get("requirement_id", index), option["id"], component))
                if recipe_id is not None and (len(rows) == before or
                        rows[before].get("position") != [index, option["id"], component]):
                    raise ValueError("Missing assessment row")
    total = sum(counts.values())
    eligible = total - counts.get("local_only", 0)
    return dict(rows=rows, counts=counts, failures=sorted(failures), checked=now, rules=len(ordered),
                **(projection.finish(rows) if recipe_id is not None else {}),
                occurrences=len(rows), unique_ingredients=len(identities), eligible_pairs=eligible,
                local_decisive=local_decisive, unresolved=unresolved,
                ai_remaining=eligible - counts.get("assessed", 0),
                configuration_conflicts=configuration_conflicts(rules, household),
                total=total, context=CONTEXT.get())
