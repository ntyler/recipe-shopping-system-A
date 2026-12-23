"""Account-local ingredient composition. Never treat a recipe's claims as verified facts."""
from dataclasses import dataclass, replace
import json
import re

from flask import g, has_request_context

from . import allergen_mapping as allergens, ingredient_option_service as options, ingredient_assessments as ai
from . import food_answers

normalize = allergens.normalize
CHILD_FIELDS = ("sub_ingredients", "subingredients", "ingredients", "components", "ingredient_groups")
COMPOSITION_FIELDS = (*CHILD_FIELDS, "composition_status")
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

    @property
    def possible(self):
        return self.state != "confirmed_conflict"


def strongest(hits):
    return max((hit for hit in hits if hit), key=lambda hit: RANK[hit.state], default=None)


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
VARIABLE = (*allergens.POSSIBLE["wheat"], "bread crumbs", "all purpose flour", "saltine cracker",
            "saltine crackers", "breaded", "battered")
GLUTEN_TERMS = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, sorted(
    ("gluten", *GRAINS, *WHEAT_PRODUCTS, *PROCESSED, *OATS, *VARIABLE), key=len, reverse=True))) + r")(?!\w)")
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


def assess(item, term, literal, *, parents=(), depth=0, visited=None, coverage=True):
    """Follow only documented composition. Weaken uncertain links along the entire path."""
    if depth >= 24:
        return Evidence(term, "unknown", ("Composition depth limit reached",))
    if visited is None:
        visited = {}
    if isinstance(item, str):
        if (item, coverage) in visited:
            return visited[item, coverage]
        item = {"ingredient": item}
    if not isinstance(item, dict):
        return None
    if item.get("options") or any(item.get(k) for k in options.SUBSTITUTION_FIELDS):
        # Some callers receive an entire requirement (including a heading that
        # lists mutually exclusive options), rather than an individual component.
        item = {"ingredient_groups": [item], "is_choice_container": True,
                "ingredient": item.get("requirement_label") or item.get("label") or "Ingredient choice"}
    name = options.ingredient_name(item)
    key, target = normalize(name), normalize(term)
    by_id, names = catalog()
    record = names.get(key) or by_id.get(str(item.get("ingredient_id") or item.get("master_ingredient_id")))
    canonical, edges = record or (name, ())
    identity = normalize(canonical)
    if identity and identity in parents:
        return Evidence(term, "unknown", (name, "Circular ingredient relationship"))
    texts = dict.fromkeys(normalize(str(v)) for v in (
        name, canonical, item.get("purchasable_item"), item.get("original_text"),
        item.get("preparation"), item.get("notes")) if v)
    if item.get("is_choice_container") and item.get("ingredient_groups"):
        texts, edges = {}, ()
    hits = []
    topic = allergens.topic(target)
    for text in texts:
        if target == "gluten":
            hits.extend(gluten_evidence(text))
        elif topic:
            hit = allergens.match(text, topic)
            if hit:
                hits.append(Evidence(hit.term, "potential_conflict" if hit.possible else "confirmed_conflict",
                                     (hit.term.title(), ("May contain " if hit.possible else "Matches ") + target.title())))
        elif literal(text, target):
            hits.append(Evidence(term, "confirmed_conflict", (f"Matched “{term}”",)))
    if (UNKNOWN.search(key) or item.get("composition_status") in ("unknown", "unverified")
            or (not texts and not any(item.get(field) for field in CHILD_FIELDS))):
        hits.append(Evidence(term, "unknown", (name, "Composition unverified")))
    if target == "gluten" and key in ("rice", "corn", "maize", "buckwheat"):
        hits.append(Evidence(term, "no_identified_conflict", (name, "Naturally free from Gluten")))

    def inherit(child, relation, uncertain=False, provenance="", cross_contact=False, *, catalog_link=False):
        # A purchase group and its own inline ingredient may legitimately share
        # a name. Only following a catalog link can revisit a graph vertex.
        ancestors = parents + (identity,) if catalog_link else parents
        check = coverage and not catalog_link
        hit = assess(child, term, literal, parents=ancestors, depth=depth + 1, visited=visited, coverage=check)
        if isinstance(child, str):
            visited[child, check] = hit
        if not hit or RANK[hit.state] < RANK["unknown"]:
            return
        chain = (name, relation, *hit.chain)
        state = "potential_conflict" if uncertain and hit.state == "confirmed_conflict" else hit.state
        hits.append(replace(hit, chain=chain, provenance=provenance or hit.provenance,
                            state="cross_contact" if cross_contact else state))

    for selected, path, child in child_groups(item):
        if selected:
            inherit(child, path or "Contains")
    if texts:
        suggestions, unresolved = ai.evidence(item, target, require_coverage=coverage)
        if coverage:
            disclosed, excluded, uncertain = food_answers.evidence(item, target)
            if excluded and unresolved.startswith(("Formulation varies.", "Composition uncertain.")):
                unresolved = ""
            if uncertain:
                hits.append(Evidence(term, "unknown", (name, uncertain), "Recorded answer"))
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
        if direct:
            state = "cross_contact" if kind == "cross_contact" else "potential_conflict" if uncertain else "confirmed_conflict"
            hits.append(Evidence(other, state, (name, relation + " " + other), source))
        else:
            inherit(other, relation, uncertain, source, cross_contact=kind == "cross_contact", catalog_link=True)
    result = strongest(hits)
    if free and (not result or result.possible):
        return free
    return result
