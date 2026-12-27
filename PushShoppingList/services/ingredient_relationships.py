"""Account-local ingredient composition. Never treat a recipe's claims as verified facts."""
from dataclasses import dataclass, replace
import json
import re
from typing import Optional

from flask import g, has_request_context

from . import allergen_mapping as allergens, ingredient_option_service as options, ingredient_assessments as ai
from . import food_answers, ingredient_terms

normalize = allergens.normalize
CHILD_FIELDS = ("sub_ingredients", "subingredients", "ingredients", "components", "ingredient_groups")
COMPOSITION_FIELDS = (*CHILD_FIELDS, "composition_status")
DECLARATIONS = ("ingredients_text", "ingredient_statement", "allergen_statement", "allergens",
                "may_contain", "certifications", "is_organic", "linked_recipe_url", "subrecipe_url",
                "selected_product")
EVIDENCE_FIELDS = (*COMPOSITION_FIELDS, "brand", *ai.PRODUCT_FIELDS, *DECLARATIONS)
KINDS = {"contains", "derived_from", "may_contain", "cross_contact", "naturally_free_from",
         "verified_free_from", "unknown"}
# Highest confidence of presence wins across paths, ingredients and sources.
RANK = {"no_identified_conflict": 0, "verified_compatible": 1, "unknown": 2,
        "potential_conflict": 3, "cross_contact": 4, "confirmed_conflict": 5}


@dataclass(frozen=True)
class Evidence:
    term: str
    state: str
    chain: tuple
    provenance: str = ""
    # An explicit precaution or a disputed disclosure cannot be resolved by
    # a general free-from attribute. Keep it distinct from a formulation guess.
    warning: bool = False
    # Product eligibility is independent of certainty about presence.
    exclude: bool = False

    @property
    def possible(self):
        return self.state != "confirmed_conflict"


def strongest(hits):
    # A generic formulation risk must never displace an explicit warning
    # that would survive a verified product exception.
    return max((hit for hit in hits if hit),
               key=lambda hit: (not hit.possible, hit.exclude, hit.warning and hit.state != "unknown",
                                RANK[hit.state], hit.warning), default=None)


def reconcile_exception(hit, exception):
    if not hit or hit.possible and not hit.warning:
        return exception
    return replace(hit, chain=(*hit.chain, *exception.chain, "Check conflicting product evidence"))


def validate_relationships(rows, *, admin=False):
    """Only an explicit master edit can confirm composition or a product exception."""
    if not isinstance(rows, list) or len(rows) > 100:
        raise ValueError("Provide up to 100 food relationships.")
    result = []
    for row in rows:
        if not isinstance(row, dict) or str(row.get("kind")) not in KINDS:
            raise ValueError("Choose a food relationship.")
        target, evidence = row.get("target"), row.get("evidence", "")
        if not isinstance(target, str) or not target.strip() or len(target) > 160:
            raise ValueError("Enter an ingredient or restriction for each relationship.")
        if not isinstance(evidence, str) or len(evidence) > 300:
            raise ValueError("Use up to 300 characters for the source.")
        source = "ai" if row.get("source") == "ai" else "admin" if admin else "user"
        verified = source != "ai" and row.get("verified") is True and row["kind"] != "unknown"
        if verified and not evidence.strip():
            raise ValueError("Include the source you checked for each verified relationship.")
        result.append(dict(kind=row["kind"], target=target.strip(), source=source, verified=verified,
                           evidence=evidence.strip(), retains=row.get("retains") is True))
    return result


def read_relationships(value):
    try:
        rows = json.loads(value)
        if isinstance(rows, list) and all(isinstance(r, dict) and str(r.get("kind")) in KINDS
                                         and isinstance(r.get("target"), str) for r in rows):
            return rows
    except (TypeError, ValueError):
        pass
    return [dict(kind="unknown", target="*", source="unreadable", verified=False)]


def catalog():
    """One read-only snapshot per request, shared by the whole library, never across accounts."""
    if not has_request_context():
        return {}, {}
    from . import recipe_master_data_service as master
    actor = master.scoped_recipe_user_id()
    if actor == master.LOCAL_USER_ID:
        return {}, {}
    snapshots = g.setdefault("food_ingredient_catalogs", {})
    if actor not in snapshots:
        by_id, names = {}, {}
        with master.existing_recipe_master_read_connection() as db:
            if db is not None:
                columns = master.recipe_master_column_names(db, "ingredients")
                field = "food_relationships_json" if "food_relationships_json" in columns else "'[]'"
                for row in db.execute(f"""SELECT id, name, normalized_name, {field} AS edges
                        FROM ingredients WHERE user_id=?""", (actor,)):
                    record = (row["name"], read_relationships(row["edges"]) if row["edges"] != "[]" else ())
                    by_id[str(row["id"])] = record
                    for name in (row["name"], row["normalized_name"]):
                        names[normalize(name)] = record
                for row in db.execute("SELECT ingredient_id, alias_name FROM ingredient_aliases WHERE user_id=?", (actor,)):
                    record = by_id.get(str(row["ingredient_id"]))
                    if record:
                        names.setdefault(normalize(row["alias_name"]), record)
                for _, edges in by_id.values():
                    for edge in edges:
                        target = by_id.get(str(edge.get("target_id")))
                        if target:
                            edge["target"] = target[0]
        snapshots[actor] = by_id, names
    return snapshots[actor]


# Source grain, process and formulation are distinct from aliases.
# https://www.fda.gov/food/nutrition-food-labeling-and-critical-foods/questions-and-answers-gluten-free-food-labeling-final-rule
# https://celiac.org/what-is-gluten/sources-of-gluten/
GRAINS = ("wheat", "barley", "rye", "triticale")
WHEAT_PRODUCTS = (*allergens.DERIVATIVES["wheat"], "wheat flour", "all purpose wheat flour")
PROCESSED = ("wheat starch", "wheat grass", "barley grass", "wheat germ oil")
OATS = ("oat", "oats", "oatmeal")
MALT = ("malt", "malt extract", "malt syrup", "malt vinegar", "malt flavoring", "malt flavouring")
VARIABLE = (*allergens.POSSIBLE["wheat"], "bread crumbs", "all purpose flour", "saltine cracker",
            "saltine crackers", "breaded", "battered")
GLUTEN_TERMS = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, sorted(
    ("gluten", *GRAINS, *WHEAT_PRODUCTS, *PROCESSED, *OATS, *VARIABLE, *MALT), key=len, reverse=True))) + r")(?!\w)")
OTHER_FLOUR = re.compile(r"\b(?:rice|corn|maize|chickpea|coconut|almond|oat|buckwheat|soy|"
                          r"potato|cassava|tapioca|quinoa|sorghum|millet|gluten free)\s+$")
UNKNOWN = re.compile(r"\b(?:unknown|unverified|unspecified|unidentified|mystery|undisclosed|see label|see package)\b")


def gluten_evidence(text):
    for match in GLUTEN_TERMS.finditer(text):
        word = match[0]
        before, after = text[:match.start()], text[match.end():]
        if allergens.NEGATION.search(before) or re.match(r"^ free\b", after):
            continue
        clause = re.split(r"[,.;\n]", before)[-1]
        if word in VARIABLE + OATS + PROCESSED and re.search(r"\bgluten free\b", clause):
            continue
        if word == "flour" and OTHER_FLOUR.search(before):
            continue
        state = "confirmed_conflict"
        chain = (word.title(), "Contains Gluten")
        if word in WHEAT_PRODUCTS:
            chain = (word.title(), "Derived from Wheat", "Contains Gluten")
        elif word in PROCESSED:
            state, chain = "unknown", (word.title(), "Gluten content depends on processing")
        elif word in MALT:
            state = "potential_conflict"
            chain = (word.title(), "May come from barley", "Check the source grain for gluten")
        elif word in OATS:
            state, chain = "cross_contact", (word.title(), "Gluten cross-contact risk")
        elif word in VARIABLE:
            state, chain = "potential_conflict", (word.title(), "May contain Wheat", "Contains Gluten")
        elif word == "gluten":
            chain = ("Contains Gluten",)
        if allergens.CAUTION.search(before):
            state = "cross_contact" if re.search(r"equipment|facility", before) else "potential_conflict"
            chain = (("Cross-contact with " if state == "cross_contact" else "May contain ") + word.title(),)
        yield Evidence(word, state, chain, "Ingredient label and gluten reference")


def qualification(item):
    if isinstance(item, dict):
        if item.get("inferred") and options.truthy(item["inferred"]):
            return "Inferred ingredient"
        if item.get("optional") and options.truthy(item["optional"]):
            return "Optional ingredient"
    return ""


def child_groups(item):
    """Yield selected children and alternatives separately, including nested legacy choices."""
    for key in CHILD_FIELDS:
        children = item.get(key)
        if isinstance(children, str):
            children = [children]
        if not isinstance(children, list):
            continue
        for child in children:
            if not isinstance(child, dict):
                yield True, "", child
                continue
            if not child.get("options") and not any(child.get(k) for k in options.SUBSTITUTION_FIELDS):
                yield True, "", child
                continue
            group = child if child.get("options") else options.ingredient_requirement(child)
            bundles = group.get("options")
            if not isinstance(bundles, list) or not bundles or not all(isinstance(b, dict) for b in bundles):
                raise ValueError("Invalid nested ingredient choices.")
            selected = options.selected_option(group, child.get("selected_option_id"))
            for bundle in bundles:
                label = group.get("requirement_label") or group.get("label") or options.ingredient_name(child)
                path = [label, bundle.get("label")] if len(bundles) > 1 else []
                components = bundle.get("items") or bundle.get("components") or bundle.get("ingredients") or []
                if not isinstance(components, list):
                    raise ValueError("Invalid ingredient bundle.")
                for component in components or ["Unknown ingredient"]:
                    yield bundle is selected, " → ".join(str(p) for p in path if p), component


FACILITY = re.compile(r"\b(?:shared equipment|same equipment as|equipment shared with|shared (?:production )?line|(?:facility|equipment|line) "
                      r"(?:with|(?:that |which )?(?:also )?(?:handles|processes|uses))|cross contact)\b")
CONDITIONAL = re.compile(r"\b(?:optional(?:ly)?|if desired|if using|may (?:also )?(?:contain|include)|may be present|possible traces of|"
                         r"serve(?:d)? with|substitute|instead of|alternatively|or use)\b")
POSITIVE = re.compile(r"^(?:ingredients?\s*:|(?:contains?|includes?|made with|prepared with|coated in|fried in)\b)")
CLAUSE_BREAK = re.compile(
    r"[;\n]|\.(?!\d)|(?:,\s*|\s+(?:but|and)\s+)(?=contains?\b|includes?\b|may (?:also )?(?:contain|include)\b|"
    r"traces of\b|optional(?:ly)?\b|serve(?:d)? with\b|substitute\b|(?:made|manufactured|processed|packed) (?:in|on)\b|"
    r"shared (?:equipment|line)\b)")


_ALTERNATIVE = re.compile(r"\band\s*/\s*or\b")


def _clauses(value):
    for clause in CLAUSE_BREAK.split(value):
        if ("/" not in clause or not _ALTERNATIVE.search(clause)
                or FACILITY.search(clause) or CONDITIONAL.search(clause)):
            yield clause
            continue
        # Bound the conditional to the affected part of a declaration. Keep
        # both sides of the list eligible for independent positive evidence.
        # A parenthesized list can have more than two candidate sources.
        # Outside it, preserve independent comma-separated ingredients.
        for group in re.split(r"(\([^()]*\))", clause):
            parts = [group[1:-1]] if group.startswith("(") and group.endswith(")") else group.split(",")
            for part in parts:
                if not _ALTERNATIVE.search(part):
                    yield part
                    continue
                # Resolve an explicit coordinated negation before marking
                # positive choices as optional.
                text = ingredient_terms.contextualize(_ALTERNATIVE.sub("or", part.strip()))
                if text:
                    yield "optional " + text


def _prepared_clauses(value):
    for clause in _clauses(value):
        clause = ingredient_terms.contextualize(clause.strip())
        if not clause:
            continue
        clause = re.sub(r"\bwith or without\b", "optional", clause)
        clause = re.split(r"\b(?:separately from|instead of|in place of)\b", clause)[0]
        if re.search(r"\bsubstitute\b", clause):
            clause = re.split(r"\bfor\b", clause, maxsplit=1)[0]
        for english, names in ingredient_terms.TRANSLATIONS.items():
            for phrase in names:
                if phrase in clause:
                    clause = re.sub(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", english, clause)
        yield re.sub(r"\b(?:sin|sans) ", "without ", clause)


def text_evidence(value, target, topic, literal, *, prose=False, ingredient=True):
    """Classify local clauses before applying the same vocabulary to each."""
    yield from _clause_evidence(_prepared_clauses(value), target, topic, literal, prose=prose, ingredient=ingredient)


def _clause_evidence(clauses, target, topic, literal, *, prose=False, ingredient=True):
    for clause in clauses:
        if target == "gluten":
            hit = strongest(gluten_evidence(clause))
        elif topic:
            match = allergens.match(clause, topic)
            hit = match and Evidence(match.term, "potential_conflict" if match.possible else "confirmed_conflict",
                                     (match.term.title(), ("May contain " if match.possible else "Matches ") + target.title()))
        else:
            hit = literal(clause, target) and Evidence(target, "confirmed_conflict", (f"Matched “{target}”",))
            if not hit and target in ("hydrogenated oil", "hydrogenated oils"):
                oil = re.search(r"\bhydrogenated (?:(?:vegetable|palm|soybean|cottonseed|canola) )?oils?\b", clause)
                if oil and literal(clause, oil[0]) and not re.search(r"\bnon (?:partially )?$", clause[:oil.start()]):
                    hit = Evidence(target, "confirmed_conflict", (oil[0],))
            if not hit and ingredient and not prose:
                alias = ingredient_terms.additive(clause, target, literal)
                if alias:
                    hit = Evidence(target, "confirmed_conflict", alias, "Food Standards Agency additive index")
                elif (other := ingredient_terms.SHORT_NAMES.get(target)) and literal(clause, other):
                    hit = Evidence(target, "confirmed_conflict", (other, target), "FDA ingredient terminology")
        if not hit:
            continue
        if FACILITY.search(clause):
            yield Evidence(hit.term, "cross_contact", ("Shared equipment or facility", hit.term), "Precaution", True)
        elif ((prose and not POSITIVE.search(clause)) or CONDITIONAL.search(clause)
              or re.search(r"\b(?:try (?:it )?with|pairs? (?:well )?with|serving suggestion)\b", clause)):
            precaution = bool(not prose and topic and allergens.CAUTION.search(clause) and not hit.possible)
            yield Evidence(hit.term, "potential_conflict", ("Check possible presence", hit.term),
                           "Preparation or serving note" if prose else "Precaution", True, precaution)
        else:
            yield hit


@dataclass(frozen=True)
class _Source:
    item: dict
    name: str
    key: str
    identity: str
    edges: tuple
    clauses: tuple
    prose: tuple
    assessment: Optional[tuple]


def prepare_source(item):
    """Prepare one source for a single product evaluation, never across users or edits."""
    if isinstance(item, str):
        item = {"ingredient": item}
    if not isinstance(item, dict):
        return None
    if item.get("options") or any(item.get(k) for k in options.SUBSTITUTION_FIELDS):
        # Some callers receive an entire requirement (including a heading that
        # lists mutually exclusive options), rather than an individual component.
        item = {"ingredient_groups": [item], "is_choice_container": True,
                "ingredient": item.get("requirement_label") or item.get("label") or "Ingredient choice"}
    name = options.ingredient_name(item)
    key = normalize(name)
    by_id, names = catalog()
    record = names.get(key) or by_id.get(str(item.get("ingredient_id") or item.get("master_ingredient_id")))
    canonical, edges = record or (name, ())
    identity = normalize(canonical)
    texts = dict.fromkeys(normalize(str(v)) for v in (
        name, canonical, item.get("purchasable_item"), item.get("original_text")) if v)
    if item.get("is_choice_container") and item.get("ingredient_groups"):
        texts, edges = {}, ()
    prose = () if item.get("is_choice_container") else tuple(
        clause for key_name in ("preparation", "notes") if item.get(key_name)
        for clause in _prepared_clauses(normalize(str(item[key_name])))
    )
    return _Source(item, name, key, identity, tuple(edges),
                   tuple(tuple(_prepared_clauses(text)) for text in texts), prose,
                   (ai.snapshot(), ai.identity(item)) if texts else None)


def _source_for(item, sources):
    if sources is None:
        return prepare_source(item)
    # One product can have many terms following the same composition links.
    # Equal strings are interchangeable. Keep dicts (even temporary choices)
    # alive and separate: identical names may have different label evidence.
    key = item if isinstance(item, str) else id(item)
    if key not in sources:
        sources[key] = (item, prepare_source(item))
    return sources[key][1]


def assess(item, term, literal, *, parents=(), depth=0, visited=None, coverage=True, ingredient=True,
           sources=None):
    """Follow only documented composition. Weaken uncertain links along the entire path."""
    if depth >= 24:
        return Evidence(term, "unknown", ("Composition depth limit reached",))
    if visited is None:
        visited = {}
    if isinstance(item, str) and (item, coverage) in visited:
        return visited[item, coverage]
    prepared = _source_for(item, sources)
    if prepared is None:
        return None
    item, name, key = prepared.item, prepared.name, prepared.key
    identity, edges = prepared.identity, prepared.edges
    if identity and identity in parents:
        return Evidence(term, "unknown", (name, "Circular ingredient relationship"))
    target = normalize(term)
    hits = []
    topic = allergens.topic(target)
    for clauses in prepared.clauses:
        hits.extend(_clause_evidence(clauses, target, topic, literal, ingredient=ingredient))
    for field in ("ingredients_text", "ingredient_statement", "allergen_statement", "allergens", "may_contain"):
        values = item.get(field)
        for value in values if isinstance(values, list) else [values]:
            if not isinstance(value, str) or not value:
                continue
            for hit in text_evidence(normalize(value), target, topic, literal):
                caution = field == "may_contain"
                hits.append(replace(hit, provenance="Product label · " + field.replace("_", " "),
                                    state="potential_conflict" if caution else hit.state,
                                    warning=hit.warning or caution, chain=(name, field.replace("_", " "), *hit.chain)))
    missing = ingredient and ingredient_terms.missing_detail(key, topic or target)
    if missing and not any(item.get(k) for k in CHILD_FIELDS):
        hits.append(Evidence(term, "unknown", (name, missing, "Check the full label or ask the maker"),
                             "Ingredient source"))
    if prepared.prose:
        hits.extend(_clause_evidence(prepared.prose, target, topic, literal, prose=True))
    if (UNKNOWN.search(key) or item.get("composition_status") in ("unknown", "unverified")
            or (not prepared.clauses and not any(item.get(field) for field in CHILD_FIELDS))):
        hits.append(Evidence(term, "unknown", (name, "Composition unverified")))
    if target == "gluten" and key in ("rice", "corn", "maize", "buckwheat"):
        hits.append(Evidence(term, "no_identified_conflict", (name, "Naturally free from Gluten")))

    def inherit(child, relation, uncertain=False, provenance="", cross_contact=False, *, catalog_link=False,
                warning=False):
        # A purchase group and its own inline ingredient may legitimately share
        # a name. Only following a catalog link can revisit a graph vertex.
        ancestors = parents + (identity,) if catalog_link else parents
        check = coverage and not catalog_link
        hit = assess(child, term, literal, parents=ancestors, depth=depth + 1, visited=visited,
                     coverage=check, sources=sources)
        if isinstance(child, str):
            visited[child, check] = hit
        if not hit or RANK[hit.state] < RANK["unknown"]:
            return
        chain = (name, relation, *hit.chain)
        state = "potential_conflict" if uncertain and hit.state == "confirmed_conflict" else hit.state
        origin = " · ".join(dict.fromkeys(filter(None, (provenance, hit.provenance))))
        hits.append(replace(hit, chain=chain, provenance=origin, warning=warning or hit.warning,
                            exclude=hit.exclude and not (uncertain or cross_contact),
                            state="cross_contact" if cross_contact else state))

    for selected, path, child in child_groups(item):
        if selected:
            inherit(child, path or "Contains")
    if prepared.clauses:
        suggestions, unresolved = ai.evidence(item, target, require_coverage=coverage, prepared=prepared.assessment)
        if coverage:
            disclosed, excluded, uncertain = food_answers.evidence(item, target)
            if excluded and unresolved.startswith(("Formulation varies.", "Composition uncertain.")):
                unresolved = ""
            if uncertain:
                hits.append(Evidence(term, "unknown", (name, uncertain), "Recorded answer", True))
            edges = (*edges, *disclosed)
        if unresolved:
            hits.append(Evidence(term, "unknown", (name, unresolved), "Ingredient assessment"))
        edges = (*edges, *suggestions)
    free = None
    for edge in edges:
        kind, other = edge["kind"], edge["target"]
        direct = normalize(other) == target or (topic and allergens.topic(other) == topic)
        verified = edge.get("verified") and edge.get("source") != "ai"
        source = " · ".join(filter(None, (edge.get("source"), edge.get("evidence"))))
        if kind in ("verified_free_from", "naturally_free_from", "unknown"):
            if direct or other == "*":
                if verified and kind != "unknown":
                    state = "verified_compatible" if kind == "verified_free_from" else "no_identified_conflict"
                    free = Evidence(term, state, (name, kind.replace("_", " ").capitalize() + " " + other), source)
                else:
                    hits.append(Evidence(term, "unknown", (name, "Unverified composition"), source))
            continue
        relation = ai.KINDS.get(kind, kind.replace("_", " ").capitalize())
        if not verified and kind not in ai.KINDS:
            relation = "Unverified " + relation.lower()
        uncertain = not verified or kind == "may_contain" or (kind == "derived_from" and not edge.get("retains"))
        warning = (edge.get("disputed", False) or
                   (kind in ("cross_contact", "may_contain", "possible") and edge.get("source") != "ai"))
        if direct:
            state = "cross_contact" if kind == "cross_contact" else "potential_conflict" if uncertain else "confirmed_conflict"
            hits.append(Evidence(other, state, (name, relation + " " + other), source, warning))
        else:
            inherit(other, relation, uncertain, source, cross_contact=kind == "cross_contact",
                    catalog_link=True, warning=warning)
    result = strongest(hits)
    # A documented constituent does not establish use of its parent in a dish.
    # Keep independently supplied declarations in their own source evaluations.
    qualifier = qualification(item)
    if qualifier and result and result.state == "confirmed_conflict":
        result = replace(result, state="potential_conflict", warning=True,
                         chain=(qualifier, *result.chain, "Check the actual preparation"))
    return reconcile_exception(result, free) if free else result
