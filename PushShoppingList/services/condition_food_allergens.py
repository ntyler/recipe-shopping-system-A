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


def _named_allergen(trigger, text):
    """Require an explicit allergy relationship, not simply proximity to another food."""
    if re.search(r"[?]|\b(?:no|myths?|mistaken|incorrect|without|except|excluding|unlikely|unconfirmed|suspected|negative)\b",
                 text, re.I) or dietary.NEGATION.search(text):
        return False
    # Keep the end of the sentence even when the publisher appends numbered footnotes.
    for line in re.split(r"\.(?!\d+%)|[!;]", text):
        if re.search(r"\b(?:reports|complaints) of allergic reactions? to "+trigger.pattern+r"(?= in |,|$)", line, re.I):
            return True
        if re.search(r"\b(?:prevalence of|reported cases of|diagnos(?:ed|ing)|examined|confirmed) "
                     + trigger.pattern + r" allerg(?:y|ies)\b|\b(?:description|diagnosis|cases) of allerg(?:y|ies) to "
                     + trigger.pattern + r"(?=[, ]*(?:$|in |was |comes? |has |is |fruit\b))", line, re.I):
            return True
        match = re.search(r"\b(?:account(?:s)? for (?:most |many |common )?(?:[\w-]+ ){0,3}allergies|"
                          r"(?:major |common )?(?:food )?allergens)\s*:\s*(.+)$", line, re.I)
        if match and any(trigger.fullmatch(part.strip()) for part in re.split(r",|\band\b|\bor\b", match[1], flags=re.I)):
            return True
    # In a study, require the same named allergy group and an explicitly reported list.
    study = re.search(r"\bpatients (?:reporting|who reported) [^.!?]{0,50}?\b(\w+) allerg(?:y|ies)\b"
                      r"(?: \(n = \d+\))?, ([^.!?]{1,240}?) were the most frequent allergens\."
                      r"(?: Other reported \1 included ([^.]+)\.)?",
                      re.sub(r"\s*\(\d+(?:\.\d+)?%(?:; Table \d+)?\)", "", text), re.I)
    return bool(study and any(trigger.fullmatch(p.strip()) for group in study.groups()[1:] if group
                              for p in re.split(r",|\band\b", group, flags=re.I)))


def association(row, name, text, blocks=()):
    if not matches(row, name):
        return False
    triggers = [re.compile(terms.term(term), re.I) for term in names(row, name)]
    if (not re.search(r"\b(?:myths?|incorrect|references|bibliography|misconceptions?)\b",
                      " ".join(b.get("section","") for b in blocks), re.I)
            and any(_named_allergen(t, source.normalize(text)) for t in triggers)):
        return True
    for block in blocks:
        if block.get("kind") not in ("li", "tr"):
            continue
        intro = next((b["text"] for b in blocks if b["pid"] == block.get("introduced_by")), block.get("section", ""))
        if (not dietary.NEGATION.search(text) and not re.search(r"\b(?:myth|misconception|false|incorrect|except|unless)\b",
                                                               text+" "+block.get("section", ""), re.I)
                and any(evidence.allergen_member(trigger, intro, block["text"]) for trigger in triggers)):
            return True
    return any(evidence._allergen_link(trigger, line.rstrip("."))
               for trigger in triggers for line in re.split(r"(?<=[.!?])\s+", source.normalize(text))
               if not dietary.NEGATION.search(line) and not re.search(r"\?|myth|misconception|incorrect", line, re.I))


def preview(row, name, page):
    """Find context for an administrator. Never pass these excerpts to the proof checker."""
    if not matches(row, name) or page.get("navigation_only"):
        return None
    terms_re = [re.compile(terms.term(n), re.I) for n in names(row, name)]
    best = None
    for pid, block in page["passages"].items():
        if (block["kind"] not in ("li", "p", "tr") or
                re.search(r"references|bibliography|further reading", block["section"], re.I)):
            continue
        text = block["text"]
        if not any(t.search(text) for t in terms_re):
            continue
        intro = block.get("introduced_by")
        ids = [intro, pid] if intro in page["passages"] else [pid]
        citations = [dict(pid=i, text=page["passages"][i]["text"]) for i in ids]
        context = " ".join(b["text"] for b in citations)
        if not re.search(r"\ballerg\w*|\banaphyla\w*", context, re.I):
            continue
        # Prefer a named relationship to a paragraph that merely mentions both words.
        direct = any(re.search(t.pattern+r"\s+allerg(?:y|ies)\b|\ballerg(?:ic|y|ies) to "+t.pattern, text, re.I)
                     or (intro in page["passages"] and evidence.allergen_member(t, citations[0]["text"], text))
                     for t in terms_re)
        listed = re.search(r"\b(?:allergies|allergens):\s+([^.!?]+)", text, re.I)
        in_list = listed and any(t.search(listed[1]) for t in terms_re)
        rank = (any(_named_allergen(t, context) for t in terms_re), bool(in_list), direct, "?" not in text, -len(context))
        if not best or rank > best[0]:
            best = rank, citations
    if best:
        return dict(url=page["url"], publisher=page["publisher"], citations=best[1],
                    truncated=bool(page.get("truncated")), source_hash=page["source_hash"])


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


def find_guidance(articles):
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
            return guide, sentence


def split_citation(finding, row, url, article):
    """Only split an exact allergen list + instruction pair from the same checked article."""
    ids, name = finding.get("passage_ids"), finding.get("name")
    if (finding["type"] != "Avoid" or finding.get("target") != "Allergen" or finding["verdict"] != "supported"
            or not isinstance(name, str) or not matches(row, name)
            or not isinstance(ids, list) or len(ids) not in (2, 3)
            or not all(isinstance(i, str) and i in article["blocks"] for i in ids) or len(set(ids)) != len(ids)):
        return
    guide = find_guidance({url:article})
    if not guide or guide[0]["pid"] not in ids:
        return
    for pid in ids:
        block = article["blocks"][pid]
        intro = block.get("introduced_by")
        if block["kind"] != "li" or intro not in article["blocks"]:
            continue
        if set(ids) | {intro} != {intro, pid, guide[0]["pid"]}:
            continue
        pair = [dict(article["blocks"][key], pid=key) for key in (intro, pid)]
        if association(row, name, " ".join(b["text"] for b in pair), pair):
            return [intro, pid]


def combine(item, articles, row, food):
    if item["verdict"] != foods.MISSING or item["type"] != "Avoid" or not association(
            row, item["name"], item["passage"], item["citations"]):
        return
    item.update(target="Allergen", basis="Allergen association",
                reason="Allergen association confirmed. Additional guidance required to support avoidance.")
    found = find_guidance(articles)
    if found:
        guide, sentence = found
        item.update(guidance=guide, explanation=sentence)
        validate(item, item, row, foods.by_name(food, item["name"]))
