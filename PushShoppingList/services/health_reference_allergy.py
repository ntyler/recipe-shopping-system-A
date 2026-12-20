"""Local evidence for the library's short, standardized food allergy records.

Keep the food-specific observation and the general mechanism separately citable.
Neither a restriction nor a model verdict is evidence for either premise.
"""
import re
from urllib.parse import urlsplit

from PushShoppingList.services import health_reference_evidence as evidence, health_reference_source as source


_DEFINITION = re.compile(
    r"food allergies occur when the (?:body's )?immune system reacts to (?:certain )?proteins in food", re.I)
_EXCLUDE = re.compile(
    r"\b(?:references|bibliography|myths?|misconceptions?|incorrect|suspected|unconfirmed|"
    r"negative|unlikely|ruled out|without|except|excluding|hypothetical|unrelated|nonfood|non-food)\b|\?", re.I)
_FOOD = re.compile(r"\b(?:food|tree nut|fruit|seafood|fish|shellfish|ingestion|ingesting|eating|edible)\b", re.I)
_SYNONYMS = {"soy": "soybean", "kiwi": "kiwifruit", "lupin": "lupine",
             "hazelnut": "filbert", "squid": "calamari", "pine nut": "pignoli"}


def _trigger(row):
    if row.get("kind") != "Food allergy" or row.get("category") != "Food allergens":
        return None
    # A user-added alias cannot license a different food or a broader group.
    synonym = _SYNONYMS.get(row["name"].casefold().removesuffix(" allergy"))
    aliases = [a for a in row.get("aliases", ()) if synonym and a.casefold() == synonym + " allergy"]
    return evidence._trigger(dict(row, aliases=aliases))


def _relationship(trigger, line, context):
    """A specific diagnosis, an explicit cause list, or an observed allergen in a food study."""
    if (not trigger.search(line) or evidence._denied(line) or _EXCLUDE.search(line)
            or re.search(r"\b(?:might|possible|possibly|could|may|hypothesis|uncertain|whether|risk of)\b", line, re.I)):
        return None
    named = trigger.sub("@", line.lower())
    if _FOOD.search(context):
        if (re.search(r"\b(?:prevalence of|examined|diagnosis of|confirmed|confirming) @ allerg(?:y|ies)\b", named)
                or re.search(r"^(?:allergy to @(?: fruit)?(?: \(\w+ \w+\))?|@ allergy) "
                             r"(?:was confirmed|(?:is|remains) (?:one of the (?:most )?|an? )?"
                             r"(?:common |significant cause of )?food(?:-induced)? allerg)", named)
                or re.search(r"\bconfirmed allergy to both (?:@ and [\w -]+|[\w -]+ and @),", named)
                or re.search(r"^(?:\w+ and )?@ allergies (?:represent|tend to be) ", named)):
            return "named"
    # Only use whole members of explicit food lists. A subtype cannot stand
    # for its parent (e.g. crustacean shellfish does not cover all shellfish).
    if (re.search(r"\bfood allergens?\b", line, re.I)
            and not re.search(r"allerg(?:ic|y|ies) to @", named)
            and evidence._allergen_link(trigger, line)):
        return "listed"
    if re.search(r"\btree nut\b", context, re.I):
        group = re.fullmatch(r"\w+ nuts account for most (?:TN|tree nut) allergies: (.+)", line, re.I)
        if group and any(trigger.fullmatch(x.strip()) for x in re.split(r",|\band\b", group[1])):
            return "listed"
    return None


def _facts(row, title, url, blocks):
    trigger = _trigger(row)
    if not trigger:
        return {}
    facts = {}
    for pid, block in blocks.items():
        section = block.get("section", "")
        if (block.get("kind") not in ("p", "li", "tr") or _EXCLUDE.search(section.rstrip("?"))
                or re.search(r"\b(?:myths?|misconceptions?|incorrect|bibliography)\b", title, re.I)):
            continue
        text = source.normalize(block["text"])
        intro = block.get("introduced_by")
        if (intro in blocks and block["kind"] in ("li", "tr") and blocks[intro]["position"] < block["position"]
                and "food" in blocks[intro]["text"].lower()
                and evidence.allergen_member(trigger, blocks[intro]["text"], text)):
            facts.setdefault("listed", [intro, pid])
        # An observed food in a study establishes identity only. No population,
        # frequency, severity, or dietary advice is inferred from the observation.
        if (re.search(r"\bseafood allergy\b", title, re.I) and trigger.search(text)
                and re.match(r"^(?:In|Of) patients (?:reporting|who reported) one or more (?:specific )?"
                             r"(?:shellfish|fish) allerg(?:y|ies) \(n = \d+\)", text)):
            from PushShoppingList.services.condition_food_allergens import _named_allergen
            if _named_allergen(trigger, text):
                facts.setdefault("listed", [pid])
        for sentence in re.split(r"(?<!\d)\.|\.(?!\d)", text):
            line = sentence.strip()
            if _DEFINITION.fullmatch(line) and not evidence.SCOPE.search(title + " " + section):
                facts.setdefault("definition", [pid])
            kind = _relationship(trigger, line, title + " " + section + " " + text)
            if kind:
                facts.setdefault(kind, [pid])
            if (trigger.fullmatch("shellfish") and urlsplit(url).hostname == "www.fda.gov" and not evidence._denied(line)
                    and not _EXCLUDE.search(line) and re.search(r"\bmajor food allergens:", line, re.I)
                    and evidence._allergen_link(re.compile(r"\bcrustacean shellfish\b", re.I), line)):
                facts.setdefault("crustaceans", [pid])
    return facts


def collect(row, page):
    """Retain a bounded set of original blocks, including any list introduction."""
    if not _trigger(row) or page.get("navigation_only"):
        return {}
    complete = source.dietary_view(page)
    if complete.get("truncated"):
        return {}
    blocks = complete["passages"]
    facts = _facts(row, page["title"], page["url"], blocks)
    return {pid: blocks[pid] for ids in facts.values() for pid in ids}


def _proofs(row, sources, reports):
    found = {}
    for src in sources:
        if src["state"] != "current":
            continue
        report = reports[src["review_id"]]
        if any(c.get("status") == "conflict" for c in report.get("checks", {}).values()):
            continue
        # Only collect() sees the complete index of a long article.
        blocks = dict(report.get("citations", {}) if not src["truncated"] else {})
        blocks.update(report.get("allergy_citations", {}))
        valid = {pid: b for pid, b in blocks.items() if b.get("url") == src["destination"]
                 and b.get("source_hash") == src["source_hash"] and isinstance(b.get("position"), int)
                 and b["position"] > 0 and pid == f"P{b['position']:03d}"}
        for key, ids in _facts(row, src["title"], src["destination"], valid).items():
            found.setdefault(key, (src, {pid: valid[pid] for pid in ids}))
    return found


def combine(row, fields, sources, reports):
    trigger = _trigger(row)
    if not trigger or any(c["conflicts"] for claims in fields.values() for c in claims):
        return
    proofs = _proofs(row, sources, reports)
    food = "named" if "named" in proofs else "listed"
    if food not in proofs:
        return

    def support(claim, *keys):
        if claim["support"] or not all(k in proofs for k in keys):
            return
        for key in keys:
            src, blocks = proofs[key]
            src["passages"].update(blocks)
            claim["support"].append(dict(reference_id=src["reference_id"], review_id=src["review_id"],
                                         passage_ids=list(blocks), verified_by="allergy_" + key,
                                         paired=len(keys) > 1, duration_evidence=[]))

    for field in ("relevance", "category"):
        support(fields[field][0], food)
    # A list alone is not the condition's name. Derive the standard label
    # only when the food allergy definition is independently established.
    if food == "named":
        support(fields["name"][0], food)
    else:
        support(fields["name"][0], food, "definition")
    for claim in fields["description"]:
        text = claim["claim"].casefold()
        match = re.fullmatch(r"immune reaction to (?:proteins in (.+)|(.+?) proteins|(.+))", text)
        if match and trigger.fullmatch(next(g for g in match.groups() if g)):
            support(claim, food, "definition")
        elif text.startswith("allergy to ") and trigger.fullmatch(text.removeprefix("allergy to ")):
            support(claim, food)
        elif text == "the fda major allergen list specifies crustacean shellfish" and trigger.fullmatch("shellfish"):
            support(claim, "crustaceans")
