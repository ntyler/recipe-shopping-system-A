"""Join a named allergen to an explicit instruction for people allergic to that food."""
import re

from PushShoppingList.services import condition_dietary_evidence as dietary, condition_food_terms as terms
from PushShoppingList.services import condition_library as library, condition_restrictions as foods
from PushShoppingList.services import health_reference_evidence as evidence, health_reference_source as source


def trigger(row):
    if row["kind"].casefold() != "food allergy":
        return ""
    found = re.fullmatch(r"(.+?) (?:food )?allerg(?:y|ies)", source.normalize(row["name"]), re.I)
    if not found or found[1].casefold() == "food":
        return ""
    return found[1]


def names(row, name):
    """Only use named allergy synonyms accepted by the condition validator."""
    main = trigger(row)
    if not main:
        return [name]
    accepted = evidence._trigger(row)
    synonyms = [main]
    for alias in row.get("aliases", []):
        term = re.sub(r" (?:food )?allerg(?:y|ies)$", "", source.normalize(alias), flags=re.I)
        if term != alias and accepted.fullmatch(term):
            synonyms.append(term)
    if not any(terms.equivalent(n, name) for n in synonyms):
        return [name]
    return list(dict.fromkeys([name, *synonyms]))


def matches(row, name):
    main = trigger(row)
    return bool(main and (any(terms.equivalent(main, n) for n in names(row, name))
                          or any(terms.equivalent(n, name) for n in subgroups(row))))


def subgroups(row):
    """Keep the more specific food in a saved allergy alias, never widen the source claim."""
    main = trigger(row)
    if main:
        for alias in row.get("aliases", []):
            candidate = trigger(dict(row, name=alias))
            if candidate.casefold().endswith(" "+main.casefold()):
                yield candidate


def association(row, name, text, blocks=()):
    if not matches(row, name):
        return False
    for block in blocks:
        if block.get("kind") not in ("li", "tr"):
            continue
        intro = next((b["text"] for b in blocks if b["pid"] == block.get("introduced_by")), block.get("section", ""))
        if re.fullmatch(r"(?:(?:the )?(?:\d+|nine|eight) )?"+evidence.ALLERGEN+r"(?: include| are)?[ :]*",
                        source.normalize(intro), re.I) and any(
                terms.equivalent(term, block["text"].strip(". ")) for term in names(row, name)):
            return True
    return any(evidence._allergen_link(re.compile(terms.term(term), re.I), line.rstrip("."))
               for term in names(row, name) for line in re.split(r"(?<=[.!?])\s+", source.normalize(text))
               if not dietary.NEGATION.search(line) and not re.search(r"\?|myth|misconception|incorrect", line, re.I))


# Generic advice must explicitly tie avoidance to the reader's own allergy.
# "Avoid allergens", labelling laws and risk statements do not establish that link.
GUIDANCE = re.compile(
    r"^(?:(?:people|patients|individuals) with (?:a food allergy|food allergies) (?:must|should|need to) |"
    r"if you have (?:a food allergy|food allergies), (?:you (?:must|should|need to) )?|"
    r"you (?:must|should|need to) |the (?:only|best) way to prevent (?:a|an allergic) reaction is to )?"
    r"(?:read (?:food )?labels and )?avoid (?:eating )?(?:the |any |all )?foods? (?:that |to which )?"
    r"(?:(?:you|they)(?: are|'re) allergic(?: to)?|causes? (?:your|their) allergic reaction)[.!]?$", re.I)


def guidance(blocks):
    text = " ".join(b["text"] for b in blocks)
    sentences = re.split(r"(?<=[.!?])\s+", text)
    # Keep the full citation for review. A separate labelling requirement may
    # qualify the labelling law without qualifying the dietary instruction.
    context = " ".join(b.get("section", "") for b in blocks)+" "+" ".join(
        s for s in sentences if not re.match(r"^(?:the law (?:also )?requires|this requirement is met)\b", s, re.I))
    context = re.sub(r"if you have (?:a food allergy|food allergies),|the only way to prevent", "", context, flags=re.I)
    if dietary.NEGATION.search(context) or dietary.CONDITIONAL.search(context) or re.search(
            r"\b(?:myth|misconception|false|incorrect|mistaken|untrue|wrong|except)\b", context, re.I):
        return ""
    return next((s for s in sentences if GUIDANCE.fullmatch(source.normalize(s))), "")


def validate(item, values, row, definition):
    guide = item["guidance"]
    sentence = guidance(guide["citations"])
    if (not sentence or sentence != values["explanation"] or values["type"] != "Avoid"
            or values.get("target", item["target"]) != "Allergen" or values["name"] != item["name"]
            or item["definition"] != library.revision(definition)
            or not association(row, item["name"], " ".join(b["text"] for b in item["citations"]), item["citations"])):
        raise ValueError("Both a named allergen and an applicable avoidance instruction are required.")
    item.update(verdict=foods.WAITING, basis="Allergen and avoidance guidance",
                reason="Allergen association confirmed. Dietary instruction confirmed in the linked guidance.",
                qualification=sentence)


def combine(item, articles, row, food):
    if item["verdict"] != foods.MISSING or item["type"] != "Avoid" or not association(
            row, item["name"], item["passage"], item["citations"]):
        return
    item.update(target="Allergen", basis="Allergen association",
                reason="Allergen association confirmed. Additional guidance required to support avoidance.")
    for url, article in articles.items():
        blocks = list(article["blocks"].items())
        for pos, (pid, block) in enumerate(blocks):
            if block["kind"] in source.HEADINGS | {"title", "heading"} or block.get("introduced_by"):
                continue
            if pos and blocks[pos-1][1]["text"].endswith(":"):
                continue
            selected = [dict(pid=pid, text=block["text"], position=block["position"], section=block["section"],
                             introduced_by=block.get("introduced_by"))]
            if pos+1 < len(blocks) and re.match(r"(?:unless|except|but|only|however|if|this applies)\b",
                                               blocks[pos+1][1]["text"], re.I):
                continue
            sentence = guidance(selected)
            if not sentence:
                continue
            guide = dict(url=url, destination=article["destination"], source_hash=article["hash"],
                         origin=article["origin"], publisher=article["publisher"], title=article["title"],
                         topic=article["topic"], time=article["time"], pid=pid, passage=block["text"],
                         citations=selected)
            item.update(guidance=guide, explanation=sentence)
            validate(item, item, row, foods.by_name(food, item["name"]))
            return
