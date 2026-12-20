"""Conservative checks on resolved source passages. The model cannot certify its own citations."""
import re

from PushShoppingList.services.health_reference_source import HEADINGS, normalize


# Narrower populations and stages cannot establish unqualified statements about everyone.
SCOPE = re.compile(r"\b(?:child(?:ren)?|pa?ediatrics?|adolescents?|infants?|newborns?|adults?|pregnan\w*|"
                   r"elderly|men|women|stage [0-9iv]+|end[- ]stage|type [12]|animal[s]?|mice|rats)\b", re.I)


def scope_matches(row, field, title, passages):
    context = [title]
    for p in passages:
        context.extend([p["section"], p["text"]])
    scope = {s.lower() for s in SCOPE.findall(" ".join(context))}
    return scope.issubset(s.lower() for s in SCOPE.findall(row["name"] + " " + row[field]))


def _words(text):
    return re.sub(r"[-\s]+", " ", normalize(text).replace("'s ", "s ")).strip()


def mentions(text, term, abbreviation=False):
    term = _words(term)
    # Short abbreviations like ON must not match ordinary words.
    flags = 0 if abbreviation and len(term) <= 4 else re.I
    return bool(term and re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", _words(text), flags))


def _named(text, row):
    if mentions(text, row["name"]):
        return "direct_name"
    if (any(mentions(text, term) for term in row["aliases"])
            or any(mentions(text, term, True) for term in row["abbreviations"])):
        return "known_name"
    return ""


ALLERGEN = r"(?:major |common )?(?:food )?allergens?"
LIST = re.compile(r"\b" + ALLERGEN + r"\b(?:\s+(?:includes?|are|such as|including|listed here are)\b\s*:?|\s*:)\s*(.+)$", re.I)
ALLERGY_INTRO = re.compile(
    r"(?:(?:(?:the )?(?:\d+|nine|eight) )?"+ALLERGEN+r"(?: include| are)?|"
    r"(?:most |common )?food allergies are caused by)[ :]*", re.I)


def allergen_member(trigger, intro, text):
    """Match a whole item or a named example under an explicit allergy list introduction."""
    if not trigger or not ALLERGY_INTRO.fullmatch(normalize(intro)):
        return False
    label = normalize(text).rstrip(".")
    if _denied(label) or re.search(r"[?!;:]|\b(?:except|excluding|without|but|unless|only|if|myth|incorrect)\b", label, re.I):
        return False
    examples = re.fullmatch(r"([\w '-]+?)(?:,\s*(?:such as|including) ([^()]+)| \((?:including|such as) ([^()]+)\))",
                            label, re.I)
    if not examples:
        return bool(trigger.fullmatch(label))
    members = re.split(r",\s*(?:(?:and|or) )?| (?:and|or) ", examples[2] or examples[3], flags=re.I)
    return any(trigger.fullmatch(member.strip()) for member in [examples[1], *members])


def _trigger(row):
    # Match a named trigger, not arbitrary tokens in the condition description.
    match = re.fullmatch(r"(.+?) (?:food )?allerg(?:y|ies)", _words(row["name"]), re.I)
    if not match or match[1].lower() == "food":
        return None
    nouns = [match[1]]
    for alias in row.get("aliases", []):
        candidate = re.fullmatch(r"(.+?) (?:food )?allerg(?:y|ies)", _words(alias), re.I)
        # A more specific alias (e.g. one subgroup of shellfish) cannot
        # establish a broader trigger from a list.
        if candidate and " " not in candidate[1] and candidate[1].casefold() != "food":
            nouns.append(candidate[1])
    pattern = "|".join(re.escape(noun) + ("" if noun.endswith("s") else "s?") for noun in nouns)
    return re.compile(r"(?<!\w)(?:" + pattern + r")(?!\w)", re.I)


def alternate_name(row, field, value, passages, page):
    """A mention alone (for example, a food in a list) is not a new name."""
    trigger = _trigger(row)
    if trigger and trigger.fullmatch(_words(value)):
        return False
    term = re.escape(_words(value)) + r"(?!\w)"
    marker = r"\b(?:also (?:called|known as|termed)|abbreviated(?: as)?|another name (?:is|for))\s+"
    if field == "abbreviations":
        marker = r"(?:" + marker + r"|\(\s*)"
    for line in _statements(passages, page):
        if _denied(line) or not (_named(line, row) or _named(page.get("title", ""), row)):
            continue
        if re.search(marker + term, line, re.I):
            return True
    return False


def _allergen_link(trigger, sentence):
    """Require an explicit relationship in one statement or an enumerated list."""
    if not trigger or not trigger.search(sentence):
        return False
    subject = trigger.sub("@", sentence.lower())
    if re.search(r"\ballerg(?:ic|y|ies) to @|@ (?:is|are) (?:an? )?" + ALLERGEN + r"\b", subject):
        return True
    if re.search(r"\b(?:declaring|designating|identifying) @ as (?:the )?(?:\d+(?:st|nd|rd|th) )?"
                 + ALLERGEN + r"\b", subject):
        return True
    match = LIST.search(subject)
    if not match:
        return False
    # Whole list members only. "Milk. A recipe uses eggs." is not a relationship.
    return any(member.strip() == "@" for member in re.split(r",|\band\b|\bor\b", match[1]))


def _statements(passages, page):
    # A list introduction and a later bullet can be separate citations. Only join
    # them when every intervening block in the original source is also a bullet.
    intro = None
    for p in sorted(passages.values(), key=lambda item: item["position"]):
        text = _words(p["text"])
        if p["kind"] != "li":
            intro = (p["position"], text) if text.endswith(":") else None
        elif intro and all(page["passages"].get(f"P{i:03d}", {}).get("kind") == "li"
                           for i in range(intro[0] + 1, p["position"])):
            text = intro[1] + " " + text
        elif re.fullmatch(ALLERGEN, _words(p["section"]), re.I):
            text = p["section"] + ": " + text
        yield from re.split(r"[.!?;]\s*|\s+(?:but|however)\s+", text)


# Only split when the remaining phrase can be read with the original subject.
# An unrecognized construction stays intact for conservative review.
PREDICATE = (r"(?:damag(?:es?|ing)|affect(?:s|ing)?|attack(?:s|ing)?|impair(?:s|ing)?|"
             r"involv(?:es?|ing)|cause[sd]?|causing|trigger(?:s|ed|ing)?|lead(?:s|ing)? to|"
             r"result(?:s|ing)? (?:in|from)|associated with|characterized by|linked to)")
RELATIVE = re.compile(
    rf",?\s+(?:(?:that|which)\s+(?=(?:(?:can|may|might|could|sometimes|always|does not|is)\s+)*{PREDICATE}\b)"
    r"|(?=(?:triggered by|caused by|associated with|characterized by|linked to|"
    r"damaging|affecting|impairing|involving|causing|leading to|resulting (?:in|from))\b))", re.I)
QUALIFIED = re.compile(r"\b(?:may|might|could|can|cannot|can't|doesn't|don't|unable to|sometimes|always|never|often|occasionally|"
                       r"possibly|potentially|usually|rarely|only|not|no|without)\b", re.I)
NOMINAL = re.compile(r"\b(?:disorder|condition|disease|reaction|response|syndrome|"
                     r"allergy|inflammation|infection|illness|intolerance|deficiency)\b", re.I)
DURATION = re.compile(r"^(lasting|persistent|long term|chronic|ongoing)\s+(.+)$", re.I)
DURATION_WORDS = re.compile(r"\b(?:lasting|persistent|long term|chronic|ongoing|persists?|lasts?|over time)\b", re.I)
DIAGNOSTIC = re.compile(r"\b(?:diagnos\w*|criteria|defined|definition|evidence of|requires?)\b", re.I)
UPPER_BOUND = re.compile(r"\b(?:less than|under|at most|fewer than|shorter than|up to|a maximum of|or less)\b|[<≤]", re.I)
NUMBERS = {word: n for n, word in enumerate(
    "one two three four five six seven eight nine ten eleven twelve".split(), 1)}
PERIOD = re.compile(
    r"(?<![\w.])(?P<op>more than|over|at least|no less than|>=|≥|>|less than|up to|<=|≤|<)?\s*"
    r"(?P<number>\d{1,4}|" + "|".join(NUMBERS) + r")[-\s]+(?P<unit>days?|weeks?|months?|years?)"
    r"(?:\s+(?P<suffix>or more|or longer|or less))?\b", re.I)
UNRELATED_PERIOD = re.compile(
    r"\b(?:medication|medicine|treat\w*|therapy|dose|surgery|trial|study|follow up|visit|"
    r"monitor\w*|screen\w*|appointments?|retest\w*|repeat\w*|checkups?|aged?|old|after|within|"
    r"before|every|temporary|transient|acute|short term|waiting|recovery|enroll\w*|"
    r"duration of care|observation|research|participants?|survey|drug\w*|prescri\w*|testing|"
    r"under|at most|fewer than|shorter than|approximately|about|up to|a maximum of)\b", re.I)
TENTATIVE = re.compile(r"\b(?:can(?!'t| not)|may|might|could|possibly|sometimes|some|occasionally|"
                       r"potentially|often|rarely|usually|in some cases)\b", re.I)
UNIVERSAL = re.compile(r"\b(?:all|every|always|everyone|invariably)\b", re.I)
INCIDENTAL = re.compile(
    r"\b(?:risk factors?|risk of|complications?|family history|also see|see also|related (?:conditions|topics)|"
    r"further reading|unrelated|comorbid\w*|differential diagnosis|compared (?:with|to))\b", re.I)
DENIAL = re.compile(r"\b(?:does|did|do|is|are|has|have|was|were) (?:not|never|no)\b|"
                    r"\b(?:no|neither|without|unrelated|not|never|except|excluding|excluded)\b|"
                    r"\b(?:doesn't|don't|isn't|aren't|didn't)\b", re.I)
IMPAIRMENT = re.compile(
    r"\b(?:cannot|can't|can not|unable to|not able to|fails? to)\b.{1,90}?"
    r"\b(?:properly|effectively|normally|well|adequately|efficiently|as (?:it|they) should|the way .{1,12} should)\b", re.I)
STOP_WORDS = {"a", "an", "and", "are", "as", "by", "for", "in", "is", "of", "or", "the", "to", "that", "with", "which"}
# Vocabulary equivalents describe language, never a condition-to-category lookup.
EQUIVALENTS = {
    "damaged": "damage", "damaging": "damage", "injury": "damage",
    "impaired": "reduced", "decreased": "reduced", "diminished": "reduced",
    "impairment": "reduced", "reduction": "reduced", "functioning": "function",
    "elevated": "high", "affecting": "affect", "disorder": "condition",
    "response": "reaction", "gastrointestinal": "digestive", "causing": "cause",
    "attacking": "attack", "impairing": "impair", "triggered": "trigger", "caused": "cause",
}


def _description_parts(value):
    for sentence in re.split(r"[.;]\s+", value.rstrip(". ")):
        # Never detach a shared negation or modifier from the predicate it limits.
        # Keep compound causes and objects together ("caused by X or Y").
        parts = [sentence]
        if not QUALIFIED.search(sentence):
            if not re.search(rf"\b(?!damage\b){PREDICATE}\b", sentence, re.I):
                parts = re.split(r"\s+(?:and|or)\s+", sentence, flags=re.I)
            else:
                parts = re.split(rf",?\s+(?:and|or)\s+(?={PREDICATE}\b)", sentence, flags=re.I)
        for part in parts:
            period = PERIOD.search(part)
            if period and period.end() == len(part):
                head = re.sub(r"\s+(?:(?:lasting|persisting|present) )?for$", "", part[:period.start()].strip(), flags=re.I)
                if head and not QUALIFIED.search(head):
                    yield head
                    yield period[0].strip()
                    continue
            start = 0
            for boundary in RELATIVE.finditer(part):
                head = part[start:boundary.start()].strip()
                # Avoid splitting passive verbs away from their subject, or
                # treating a relative clause about another noun as the condition.
                if (not head or re.search(r"\b(?:is|are|was|were|be|been|being|not|may|can|also|that|which)$", head, re.I)
                        or not (NOMINAL.search(part[:boundary.start()])
                                or head.lower().startswith(("triggered by ", "caused by ")))):
                    continue
                yield head
                start = boundary.end()
            yield part[start:].strip()


def targets(row, field):
    """Return the complete set of claim labels the provider may cite."""
    value = row["name" if field == "relevance" else field] or ""
    if not value:
        return []
    if field != "description":
        return [value]
    claims = []
    for part in _description_parts(value):
        part = re.sub(r"^(?:a|an) (?=\w)", "", part, flags=re.I)
        match = DURATION.fullmatch(_words(part))
        if match:
            claims.extend([match[1], match[2]])
        elif part:
            claims.append(part)
    # Bound request/response size for unusually fragmented values.
    return list(dict.fromkeys(claims)) if 0 < len(claims) <= 8 else [value]


def claim_targets(row, field):
    """IDs are stable within the field and review snapshot, including retries."""
    return [dict(claim_id=f"C{i:02d}", claim=claim)
            for i, claim in enumerate(targets(row, field), 1)]


def _tokens(text):
    normalized = re.sub(r"\bhypertension\b", "high blood pressure", _words(text).lower())
    words = re.findall(r"\w+", normalized)
    stems = [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "is", "us")) else w
             for w in words if w not in STOP_WORDS]
    return {EQUIVALENTS.get(w, w) for w in stems}


def _denied(line):
    # A loss of ability is affirmative evidence of impairment.
    return bool(DENIAL.search(re.sub(r"\b(?:not only|not able to|can not)\b", "", line, flags=re.I)))


def _topic(row, page, passage):
    for title in (page.get("title"), passage.get("section")):
        if title and _named(title, row) and not _denied(title) and not INCIDENTAL.search(title):
            return True
    return False


def _clauses(passages, page):
    """Keep negation scoped to a clause. Keep the real passage intact for display."""
    for pid, p in sorted(passages.items(), key=lambda pair: pair[1]["position"]):
        group = {pid: p}
        if p["kind"] == "li":
            intro = [k for k, v in passages.items() if v["position"] < p["position"] and v["text"].endswith(":")]
            if intro:
                group[intro[-1]] = passages[intro[-1]]
        for sentence in _statements(group, page):
            if len(group) > 1 and sentence.endswith(":"):
                continue
            boundaries = (r",\s+(?:whereas|although|while)\s+|\s+(?=without\b)|"
                          r"\s+(?:and|or)\s+(?=(?:does not|doesn't|is not|has no|affects?|attacks?|involves?)\b)"
                          r"|\s+(?=(?:that|which) (?:does not|doesn't|is not|never)\b)")
            for line in re.split(boundaries, sentence, flags=re.I):
                if line.strip():
                    yield pid, line.strip()


REFERENCE = re.compile(r"^(?:it|(?:the|this|that) (?:disease|condition|disorder|syndrome)|"
                       r"(?:people|patients) with (?:it|this (?:disease|condition|disorder)))\b", re.I)
OTHER_SUBJECT = re.compile(
    r"^(?:(?i:another|other|a different|a separate|an unrelated|"
    r"(?:the|an?|this|that|its) (?:treatment|drug|medication|therapy|procedure|complication))\b|"
    r"(?!This |That |The |An? |Patients with |People with )"
    r"(?:(?:[\w']+ ){1,5}(?i:disease|disorder|syndrome|condition|allergy|intolerance) "
    r"(?:is|can|may|causes?|damages?|affects?|triggers?|involves?)\b|"
    r"(?:[A-Z][\w']+\s+){1,4}(?:is|causes|affects|damages|triggers)\b))")


def _scoped_clauses(row, passages, page, trigger):
    """Use context to resolve subjects, never to pool words across sentences."""
    previous = None
    focus = False
    for pid, line in _clauses(passages, page):
        passage = passages[pid]
        if previous is None or (passage["position"] != previous["position"] and
                                (passage["position"] != previous["position"] + 1
                                 or passage["section"] != previous["section"])):
            focus = _topic(row, page, passage)
            # An omitted paragraph may have switched subjects. Never use its
            # contents as proof or resolve a pronoun across the gap.
            prior = page["passages"].get(f"P{passage['position']-1:03d}")
            if prior and prior["kind"] not in HEADINGS | {"title"} and REFERENCE.match(line):
                focus = False
            # A page-wide title cannot confer its subject on a different condition's section.
            section = passage.get("section", "")
            if not _named(section, row) and re.search(
                    r"\b(?:disease|syndrome|disorder|allergy|intolerance)$", section, re.I):
                focus = False
        previous = passage
        if passage["kind"] in HEADINGS | {"title"}:
            focus = bool(_named(line, row) and not _denied(line) and not INCIDENTAL.search(line))
            continue
        if INCIDENTAL.search(line) or INCIDENTAL.search(passage["section"]):
            if OTHER_SUBJECT.search(line) or re.search(r"\bunrelated\b", line, re.I):
                focus = False
            continue
        # A discourse marker is not a change of subject ("However, the disease ...").
        line = re.sub(r"^(?:however|also|in addition),\s+", "", line, flags=re.I)
        if _named(line, row) or _allergen_link(trigger, line):
            focus = True
        elif (not REFERENCE.search(line) and OTHER_SUBJECT.search(line)
              and not re.search(r"\b(?:triggers?|causes?) (?:this|the) (?:condition|disease|disorder)\b", line, re.I)):
            focus = False
        if focus and (not trigger or _topic(row, page, passage) or _named(line, row)
                      or trigger.search(line) or REFERENCE.search(line)):
            yield pid, line, True
        elif _topic(row, page, passage):
            yield pid, line, False


def _finding(status, basis, explanation, supported=None, gaps=None, action="", conflicts=None):
    return dict(status=status, evidence_type=basis, explanation=explanation,
                supported_claims=supported or [], unsupported_claims=gaps or [],
                conflicting_claims=conflicts or [],
                recommended_action=action, requires_human_review=status not in ("supported", "not_applicable"))


def _identity(field, status, row, lines, trigger):
    for pid, line in lines:
        name = _named(line, row)
        if name and re.search(r"\b(?:not (?:called|named|about)|unrelated to|does not (?:cover|discuss))\b", line, re.I):
            if status == "conflict":
                return _finding("conflict", "contradiction", "The passage explicitly disputes this identification.",
                                conflicts=[dict(claim=row["name"], passage_ids=[pid])],
                                action="Compare the name with the source before changing it.")
            continue
        if (status == "conflict" or INCIDENTAL.search(line)
                or re.search(r"\b(?:is not|isn't|no evidence of|mistaken for|ruled out)\b", line, re.I)):
            continue
        if name and status == "supported":
            basis = "exact_match" if name == "direct_name" else "known_alias"
            if name != "direct_name" and any(mentions(line, v, True) for v in row["abbreviations"]):
                basis = "abbreviation"
            return _finding("supported", basis, "The article uses the condition name." if name == "direct_name"
                            else "The article uses a recorded alias or abbreviation.",
                            [dict(claim=row["name"], passage_ids=[pid])])
    linked = [pid for pid, line in lines if not _denied(line) and not INCIDENTAL.search(line)
              and _allergen_link(trigger, line)]
    if linked and field == "relevance" and status == "supported":
        return _finding("supported", "explicit_relationship",
                        "The article identifies the food as an allergen or explicitly discusses an allergy to it.",
                        [dict(claim=row["name"], passage_ids=list(dict.fromkeys(linked)))])
    if linked or status == "indirect" and any(_named(line, row) and not _denied(line) for _, line in lines):
        return _finding("indirect", "contextual_support",
                        "The source links the food to an allergy, but does not directly confirm the condition name."
                        if linked and field == "name" else "The cited relationship needs confirmation.",
                        gaps=[row["name"]], action="Check a reference that explicitly names the condition.")
    return _finding("unknown", "insufficient_evidence", "The citations do not establish this condition or a specific link to it.",
                    gaps=[row["name"]], action="Check a reference specific to this condition.")


# Category vocabulary is shared by article ranking, model hints and direct
# predicate matching. A term in isolation is never a classification.
CATEGORY_TERMS = {
    "cardiovascular": ("heart", "arteries", "arterial walls", "blood vessels", "cardiovascular system"),
    "digestive": ("digestive tract", "digestive system", "gastrointestinal tract", "intestines",
                  "large intestine", "small intestine", "stomach", "colon"),
    "kidney": ("kidneys", "kidney function", "renal function", "renal filtration"),
    "thyroid": ("thyroid gland", "thyroid hormones", "thyroid function"),
    "metabolic": ("metabolism", "glucose regulation", "blood sugar regulation", "insulin production",
                  "insulin sensitivity", "glucose metabolism"),
    "food allergens": ("food allergen", "food allergens", "food allergy", "food allergies"),
    "joint health": ("joints", "joint function", "joint inflammation", "arthritis"),
    "nutritional": ("nutrient absorption", "nutrition", "nutrient deficiency", "vitamin deficiency",
                    "mineral deficiency"),
}


def _subject_pattern(row):
    names = (row["name"], *row["aliases"], *row["abbreviations"])
    return "(?:" + "|".join(re.escape(_words(term)) for term in names if term) + ")"


def _direct_category(value, line, row):
    """Require a named subject or resolved reference and a direct relationship."""
    category = value.casefold()
    terms = CATEGORY_TERMS.get(category)
    if (not terms or INCIDENTAL.search(line) or RESTRICTED_EFFECT.search(line)
            or re.search(r"\b(?:another|other condition|family member|also has|associated with)\b", line, re.I)):
        return False
    subject = _subject_pattern(row)
    actor = rf"(?:{subject}|this (?:condition|disorder|disease)|the disease|it)"
    site = "(?:" + "|".join(map(re.escape, terms)) + ")"
    if re.fullmatch(rf"{actor} (?:affects|involves|damages|attacks|impairs|targets) (?:the |your )?{site}", line, re.I):
        return True
    if category == "joint health" and re.fullmatch(
            rf"{actor} is (?:a |an )?(?:common )?(?:(?:type|form) of )?(?:inflammatory )?arthritis", line, re.I):
        return True
    if category == "digestive" and re.match(
            rf"(?:if you have {subject}, you have|{actor} causes|{subject} is a condition in which you have) "
            r"digestive symptoms\b", line, re.I):
        return True
    if category == "nutritional" and re.fullmatch(
            rf"{actor} is (?:a |an )?(?:type of )?(?:vitamin|nutrient|mineral) deficiency(?: disorder)?", line, re.I):
        return True
    if category == "metabolic":
        # Only a defining disruption of production, use or regulation qualifies.
        if re.fullmatch(rf"{subject} develops when (?:your|the bodys) immune system destroys "
                        r"(?:the )?(?:cells in the pancreas that (?:make|produce) insulin|"
                        r"insulin producing cells in (?:your|the) pancreas)", line, re.I):
            return True
        return bool(re.match(
            rf"(?:in {subject}, |{subject}(?:, (?:the )?(?:most )?common type of \w+,)? "
            r"is (?:a )?(?:disease|condition|disorder) (?:that occurs when|in which) )"
            r"(?:(?:your|the) body (?:makes little or no insulin|produces too little insulin|"
            r"doesn't (?:make enough insulin|use insulin (?:well|effectively)))|"
            r"(?:your )?blood (?:glucose|sugar)(?:, also called blood sugar,)? is too high)(?:$| or )", line, re.I))
    return False


def _vascular_mechanism(row, text):
    """Keep an explicit concentration, plaque formation and its location together."""
    topic = _subject_pattern(row)
    # Accept a plain-language restatement of a high blood concentration.
    high = re.fullmatch(r"high (?:blood )?(\w+)", _words(row["name"]), re.I)
    if high:
        topic = rf"(?:{topic}|too much {re.escape(high[1])} in (?:your|the) blood)"
    return bool(re.search(
        rf"(?:^|[.!?]\s+)(?:if you have {topic}, it|{topic}) (?:can |may )?"
        r"(?:combine with other substances in (?:the|your) blood to form|forms?|causes? a buildup of) plaque"
        r"(?: (?:in|on)|\. (?:this )?plaque (?:sticks to|builds up in)) "
        r"(?:(?:the )?walls of )?(?:the |your )?(?:arteries|blood vessels)(?:[.!?]|$)", text, re.I))


def _mechanism_evidence(row, passages, allowed, page):
    if row["category"].casefold() != "cardiovascular":
        return []
    elevated = [re.escape(_words(term)[5:]) for term in (row["name"], *row["aliases"])
                if _words(term).casefold().startswith("high ")]
    for pid in allowed:
        p = passages[pid]
        if (p["kind"] in HEADINGS | {"title"} or INCIDENTAL.search(p["section"])
                or not scope_matches(row, "category", page.get("title", ""), [p])):
            continue
        text = _words(p["text"])
        if _vascular_mechanism(row, text) or (elevated and re.search(
                rf"(?:^|[.!?]\s+)when (?:your|the) (?:{'|'.join(elevated)}) stays (?:high|elevated) over time, "
                r"it (?:causes the heart to pump harder|damages (?:your|the) (?:arteries|blood vessels))\b", text, re.I)):
            return [pid]
    return []


def category_candidates(row, page):
    """Point a reviewer at direct relationships without assigning a verdict."""
    if not row["category"] or page.get("truncated"):
        return []
    passages = page["passages"]
    found = _mechanism_evidence(row, passages, passages, page)
    if not found:
        found = _definition_evidence(row, "category", row["category"], passages, passages, page)
    trigger = _trigger(row)
    for pid, line, anchored in _scoped_clauses(row, passages, page, trigger):
        if (anchored and pid not in found and not _denied(line)
                and scope_matches(row, "category", page.get("title", ""), [passages[pid]])
                and (_direct_category(row["category"], line, row)
                     or (row["category"].casefold() == "food allergens" and _allergen_link(trigger, line)))):
            found.append(pid)
        if len(found) >= 3:
            break
    return found


def _classification(value, line, row, trigger):
    """Require a diagnostic or anatomical relationship outside the condition's name."""
    if _allergen_link(trigger, line) and _tokens(value) <= _tokens(line):
        return True
    if RESTRICTED_EFFECT.search(line):
        return False
    if _direct_category(value, line, row):
        return True
    # Avoid classifying a condition solely from an occurrence of its name.
    body = re.sub(r"(?<!\w)" + re.escape(_words(row["name"])) + r"(?!\w)", "the condition", line, flags=re.I)
    # An anatomical system can be described in everyday language.
    body = re.sub(r"\bheart and (?:the |your )?blood vessels\b", "cardiovascular system", body, flags=re.I)
    if TENTATIVE.search(body) or not _tokens(value) or not _tokens(value) <= _tokens(body):
        return False
    return bool(re.search(
        r"\b(?:affects?|involves?|damages?|attacks?|targets?|impairs?|affecting|involving|damaged|"
        r"dysfunction|inflammation|injury|disorder|condition of|disease of|problem with|classified as|"
        r"category|function|gland|organ|system|tract)\b", body, re.I))


def _object_terms(text):
    # A second predicate or independent clause starts a different relationship.
    boundary = (rf"[,;]|\b(?:which|that|but|whereas)\b|"
                rf"\b(?:and|or)\s+(?=(?:\w+\s+){{0,3}}(?:is|are|does|can|may|{PREDICATE}|\w+es)\b)")
    return _tokens(re.split(boundary, text, maxsplit=1, flags=re.I)[0])


def _relationship(claim, line, row):
    """Compare causal direction and require the right object of shared predicates."""
    # Normalize a passive trigger to its active form only when the correct
    # condition is the object. A mention of a food elsewhere is not a trigger.
    passive = re.search(r"\b(trigger|caus)ed by (.+)$", claim, re.I)
    if passive:
        stem = passive[1].lower()
        source = re.search(rf"\b{stem}ed by (.+)$", line, re.I)
        if source:
            who = line[:source.start()].strip()
            if who and not (_named(who, row) or REFERENCE.match(who) or
                            re.search(r"\b(?:disorder|condition|disease|syndrome|reaction)$", who, re.I)):
                return False
            return _tokens(passive[2]) <= _object_terms(source[1])
        verb = "cause" if stem == "caus" else "trigger"
        active = re.split(rf"\b{verb}s?\b", line, maxsplit=1, flags=re.I)
        return (len(active) == 2 and _tokens(passive[2]) <= _tokens(active[0])
                and (_named(active[1], row) or REFERENCE.match(active[1].strip()))
                and not _tokens(claim[:passive.start()]))
    # Both the subject and the object must be on the correct side of the verb.
    relation = re.search(r"\b(damage|affect|attack|impair|cause|trigger|lead)s?\b", claim, re.I)
    if relation and _tokens(claim[relation.end():]):
        subject, obj = _tokens(claim[:relation.start()]), _tokens(claim[relation.end():])
        if relation[1].lower() == "damage" and not subject:
            # "damages the kidneys" can be expressed as "kidney damage" or
            # "the kidneys are damaged". Keep the organ next to the damage.
            damage = re.search(r"\b(?:damage|injury|damaged)\b", line, re.I)
            if damage:
                actor = re.match(r"\s+by (.+)", line[damage.end():], re.I)
                if actor and not (_named(actor[1], row) or REFERENCE.match(actor[1])):
                    return False
                before = re.sub(r"\b(?:is|are|was|were|become|becomes)(?: not)?$",
                                "", line[:damage.start()].strip(), flags=re.I)
                if obj == _tokens(" ".join(before.split()[-len(obj):])):
                    return True
        cited = re.search(rf"\b{relation[1]}s?\b", line, re.I)
        if not cited:
            return False
        before, after = line[:cited.start()], line[cited.end():]
        # An explicitly restated object ("X, or Y") belongs to the same predicate.
        alternative = TENTATIVE.search(claim) and re.match(r"^[^,;]+,\s+or\s+([^,;]+)$", after, re.I)
        if not subject <= _tokens(before):
            return False
        if not obj <= _object_terms(after) and not (alternative and obj == _tokens(alternative[1])):
            return False
    return True


def _period(match):
    value = match["number"].lower()
    op = (match["op"] or match["suffix"] or "").lower()
    comparison = {">": ">", "more than": ">", "over": ">", "": "=",
                  "at least": ">=", "≥": ">=", ">=": ">=", "no less than": ">=",
                  "or more": ">=", "or longer": ">="}.get(op)
    return dict(operator=comparison, number=int(value) if value.isdigit() else NUMBERS[value],
                unit=match["unit"].lower().rstrip("s"))


def is_duration(claim):
    return bool(DURATION_WORDS.fullmatch(claim) or PERIOD.fullmatch(claim))


def _duration_findings(claim, row):
    # The modifier in "persistent pain and fatigue" must not be verified by
    # the duration of fatigue. Keep explicit diagnostic alternatives together.
    claims = targets(row, "description")
    index = claims.index(claim)
    if PERIOD.fullmatch(claim):
        return claims[index - 1:index] if index else []
    findings = claims[index + 1:index + 2]
    if findings and index + 2 < len(claims):
        alternative = claims[index + 2]
        if mentions(row["description"], findings[0] + " or " + alternative):
            findings.append(alternative)
    return [c for c in findings if not is_duration(c)]


def duration_candidates(row, passages, page):
    """Bind a quantitative statement to its finding before considering any provider claim."""
    claims = targets(row, "description")
    findings = {f for c in claims if is_duration(c) for f in _duration_findings(c, row)}
    if not findings:
        return []
    candidates = []
    for pid, line, anchored in _scoped_clauses(row, passages, page, _trigger(row)):
        if not anchored or not PERIOD.search(line):
            continue
        # Preserve the original spelling and comparison sign in the audit entry.
        original = passages[pid]["text"]
        matches = list(PERIOD.finditer(original))
        if (len(matches) != 1 or UNRELATED_PERIOD.search(line) or TENTATIVE.search(line)
                or UNRELATED_PERIOD.search(_words(passages[pid]["section"]))
                or re.search(r"\d\s*(?:[-–—]|to)\s*\d", original)):
            continue
        period = _period(matches[0])
        if not period["operator"] or not period["number"] or _denied(re.sub("no less than", "", line, flags=re.I)):
            continue
        linked = [(pid, line)]
        if re.search(r"(?:\bof|\bfollowing|:)\s*$", line, re.I):
            linked = [(key, re.split(r"\s*\(", p["text"], 1)[0]) for key, p in passages.items()
                      if p.get("introduced_by") == pid and p["kind"] in ("li", "tr")
                      and p["position"] > passages[pid]["position"] and p["section"] == passages[pid]["section"]]
            # A short, adjacent paragraph can complete an explicit introduction.
            # Never jump over an intervening heading, paragraph or list.
            next_id = f"P{passages[pid]['position'] + 1:03d}"
            following = passages.get(next_id)
            if (not linked and following and following["kind"] == "p" and DIAGNOSTIC.search(line)
                    and following["section"] == passages[pid]["section"]
                    and not OTHER_SUBJECT.search(following["text"])):
                linked = [(next_id, following["text"].rstrip(". "))]
        diagnostic = DIAGNOSTIC.search(line)
        if not diagnostic and not re.search(
                r"\b(?:persist\w*|last(?:s|ing|ed)?|present|continues?|remains?|for)\b", line, re.I):
            continue
        if re.search(r"\b(?:and|but|while|whereas)\b", line, re.I):
            continue
        for key, body in linked:
            if (key != pid and OTHER_SUBJECT.search(body) or
                    _denied(re.sub("no less than", "", body, flags=re.I)) or INCIDENTAL.search(body)
                    or UNRELATED_PERIOD.search(body) or TENTATIVE.search(body)
                    or not scope_matches(row, "description", page.get("title", ""), [passages[pid], passages[key]])):
                continue
            for finding in sorted(findings):
                if key != pid and passages[key]["kind"] == "p" and _tokens(finding) != _tokens(body):
                    continue
                if not _match(finding, body, row, "description", None):
                    continue
                candidates.append(dict(**period, original=matches[0][0].strip(), subject=row["name"], finding=finding,
                                       passage_ids=list(dict.fromkeys([pid, key]))))
    return candidates


def _duration_matches(claim, item, passages):
    exact = PERIOD.fullmatch(claim)
    if exact:
        return all(item.get(k) == v for k, v in _period(exact).items())
    if not DURATION_WORDS.fullmatch(claim) or item["unit"] not in ("month", "year"):
        return False
    # An isolated time interval says nothing about persistence. Look for
    # explicit persistence or a lower bound in a diagnostic criterion.
    text = _words(passages[item["passage_ids"][0]]["text"])
    sentence = next((s for s in re.split(r"[.!?;]\s+", text) if PERIOD.search(s)), "")
    return bool(re.search(r"\b(?:persists?|persisting|lasts?|lasting|continues?|remains?)\b", sentence, re.I)
                or DIAGNOSTIC.search(sentence) and item["operator"] in (">", ">="))


def independent_durations(row, page, claim, candidates):
    """Find direct duration evidence, independent of the model's choice of claim IDs."""
    if not is_duration(claim):
        return []
    findings = _duration_findings(claim, row)
    passages = page["passages"]
    proofs = []
    for item in candidates:
        if item["finding"] not in findings or not _duration_matches(claim, item, passages):
            continue
        blocks = [passages[pid] for pid in item["passage_ids"]]
        # A sparse cached excerpt must identify its subject without relying on omitted prose.
        if not (_topic(row, page, blocks[0]) or _named(blocks[0]["text"], row)):
            continue
        if len(blocks) > 1 and not DIAGNOSTIC.search(blocks[0]["text"]):
            continue
        proofs.append(item)

    for pid, line, anchored in _scoped_clauses(row, passages, page, _trigger(row)):
        if not anchored or not scope_matches(row, "description", page.get("title", ""), [passages[pid]]):
            continue
        prose = line
        for term in [row["name"], *row["aliases"]]:
            prose = re.sub(re.escape(_words(term)), "", prose, flags=re.I)
        for finding in findings:
            if not mentions(prose, finding):
                continue
            # An opposing statement about the same finding blocks automatic recovery.
            assertion = re.sub("no less than", "", prose, flags=re.I)
            if (_denied(assertion) or PERIOD.search(prose) and UPPER_BOUND.search(assertion)
                    or re.search(r"\b(?:temporary|transient|short term|resolves?|only lasts?|never persists?)\b", prose, re.I)):
                return []
            if (PERIOD.fullmatch(claim) or PERIOD.search(prose) or TENTATIVE.search(prose)
                    or UNRELATED_PERIOD.search(prose) or UNRELATED_PERIOD.search(_words(passages[pid]["section"]))
                    or not (_topic(row, page, passages[pid]) or _named(line, row))):
                continue
            # Require the modifier immediately beside the actual finding.
            term = re.escape(_words(finding))
            match = re.search(rf"\b(?:((?:long )?lasting|long term|chronic|ongoing|persistent) {term}|"
                              rf"{term} (?:is |are )?(persists?(?: over time)?|persistent|long term|"
                              rf"ongoing|chronic|long lasting))\b", prose, re.I)
            if match:
                proofs.append(dict(subject=row["name"], finding=finding, passage_ids=[pid],
                                   original=match[1] or match[2]))
    return proofs


POSSIBLE_EFFECT = re.compile(
    r"\b(?:can|may) (?=(?:affect|damage|cause|involve|trigger|impair|lead to|result in)\b)", re.I)
EFFECT_RANGE = re.compile(r"\baffect (any part|different parts|various parts) of (?:the |your )?", re.I)
RESTRICTED_EFFECT = re.compile(
    r"\b(?:only|except|unless|excluding|limited to|restricted to|following treatment|after surgery|"
    r"risk of|complication of|prevent\w*|treat\w*|drug|medication|therapy)\b", re.I)


def _effect_subject(actor, row):
    subject = re.sub(r"\s+\([^)]+\)$", "", actor.strip())
    if re.fullmatch(r"it|(?:the|this|that) (?:condition|disorder|disease|syndrome)", subject, re.I):
        return True
    return any(_words(term).casefold() == _words(subject).casefold() for term in
               (row["name"], *row["aliases"], *row["abbreviations"]) if term)


def _effect_pair(claim, line, row):
    """Normalize a modal only in its own predicate. Range implication is one-way."""
    wanted, cited = POSSIBLE_EFFECT.search(claim), POSSIBLE_EFFECT.search(line)
    if not wanted or not cited:
        return claim, line
    subject = re.sub(r" is an? (?:\w+ ){0,3}(?:condition|disorder|disease) that$",
                     "", line[:cited.start()].strip(), flags=re.I)
    if subject.lower() == "this" and " that " in line.lower():
        subject = "this condition"
    if (not _effect_subject(subject, row)
            or RESTRICTED_EFFECT.search(line) or len(POSSIBLE_EFFECT.findall(line)) != 1
            or re.search(r"\b(?:when|if|especially|particularly|sometimes|rarely)\b", line, re.I)):
        return claim, ""
    claim = POSSIBLE_EFFECT.sub("may ", claim)
    line = POSSIBLE_EFFECT.sub("may ", line)
    wanted_range, source_range = EFFECT_RANGE.search(claim), EFFECT_RANGE.search(line)
    if wanted_range:
        if not source_range or (wanted_range[1].lower() == "any part" and source_range[1].lower() != "any part"):
            return claim, ""
        # Keep the anatomy attached to the range, even if other sites occur later.
        site = claim[wanted_range.end():].rstrip(" .")
        if not re.match(re.escape(site) + r"(?=$|[,.])", line[source_range.end():], re.I):
            return claim, ""
        if wanted_range[1].lower() != "any part":
            claim = EFFECT_RANGE.sub("affect different parts of ", claim)
            line = EFFECT_RANGE.sub("affect different parts of ", line)
    return claim, line


def _effect_site(claim, line, row):
    """Specific damage to a site entails an effect on it, never the reverse."""
    target = re.fullmatch(r"affect(?:s|ing)? (?:the )?([\w ]+)", claim, re.I)
    if (not target or RESTRICTED_EFFECT.search(line)
            or not (_named(line, row) or REFERENCE.match(line))
            or re.search(r"\b(?:another|other|unrelated|in addition to|also have|associated with)\b", line, re.I)):
        return False
    site = re.escape(target[1]).replace(r"\ the\ ", r" (?:your |the )?")
    effect = re.search(
        r"\b(?:attacks?|damages?|causes? (?:inflammation|damage|injury)(?: and \w+)? (?:in|on|to)) "
        r"(?:(?:the|your) )?(?:inner )?" + site + r"(?=$|[,.])", line, re.I)
    if not effect:
        return False
    actor = line[:effect.start()].strip()
    # A condition mentioned as background cannot take credit for a different subject's effect.
    actor = re.sub(r" is an? (?:\w+ ){0,5}(?:disease|disorder|condition)(?: \([^)]+\))?"
                   r" in which (?:abnormal )?reactions of the immune system$", "", actor, flags=re.I)
    return _effect_subject(actor, row)


def _blood_sugar(text):
    text = re.sub(r"\bblood glucose\b", "blood sugar", text, flags=re.I)
    return re.sub(r"\bhigher than normal\b", "elevated", text, flags=re.I)


def _clinical_phrases(text):
    """Normalize whole phrases only, keeping modifiers, polarity and the object."""
    text = re.sub(r"\bpain in (?:your |the )?abdomen\b", "abdominal pain", text, flags=re.I)
    text = re.sub(r"\bchanges? in (?:your |the )?bowel movements?\b", "changes in bowel habits", text, flags=re.I)
    text = re.sub(r"\b(?:immunological|allergic immune) (?:response|reaction)\b", "immune reaction", text, flags=re.I)
    return re.sub(r"\brepeated symptoms\b", "recurring symptoms", text, flags=re.I)


def _symptom_pair(claim, line, row):
    # "including" attaches the pair to the subject only in a direct definition.
    if not re.fullmatch(r"involving abdominal pain and changes in bowel habits", claim, re.I):
        return False
    return bool(re.fullmatch(
        rf"(?:{_subject_pattern(row)}(?: \(\w+\))?|this (?:condition|disorder)|it) "
        r"(?:is a group of symptoms that occur together, including|involves|causes) "
        r"(?:repeated |recurring )?abdominal pain and changes in bowel habits(?:, which may be .+)?", line, re.I))


def _match(claim, line, row, field, trigger):
    if not scope_matches(row, field, "", [dict(text=line, section="")]):
        return False
    if field == "category":
        return _classification(claim, line, row, trigger)
    claim, line = _clinical_phrases(claim), _clinical_phrases(line)
    if _symptom_pair(claim, line, row):
        return True
    # Preserve comparisons and the object of the quantity. Do not treat any
    # occurrence of glucose or insulin elsewhere in the paragraph as evidence.
    if re.search(r"\bblood (?:glucose|sugar)\b", claim, re.I):
        claim, line = _blood_sugar(claim), _blood_sugar(line)
    if POSSIBLE_EFFECT.search(claim):
        if RESTRICTED_EFFECT.search(line):
            return False
        claim, line = _effect_pair(claim, line, row)
    # A downstream possible consequence does not qualify the preceding assertion.
    if not _denied(line):
        line = re.split(r", (?:possibly|potentially) (?:leading|resulting|causing)\b", line, flags=re.I)[0]
    # Require an actual classification, not a mention of the other disease.
    family = re.fullmatch(r"form of (.+\b(?:disease|disorder|condition))", claim, re.I)
    if family:
        if not re.search(r"\b(?:is|are) (?:an? )?(?:(?:form|type) of )?(?:chronic )?"
                         + re.escape(family[1]) + r"\b", line, re.I):
            return False
        claim = family[1]
    # "X is a disorder that can cause Y" asserts the classification directly.
    # The modal still applies when checking Y or the causal relationship.
    if NOMINAL.search(claim) and not TENTATIVE.search(claim) and not re.search(rf"\b{PREDICATE}\b", claim, re.I):
        line = re.split(r"\s+(?:that|which) (?:can|may|might|could) ", line, maxsplit=1, flags=re.I)[0]
    if TENTATIVE.search(line) and not TENTATIVE.search(claim):
        return False
    if UNIVERSAL.search(claim) and not UNIVERSAL.search(line):
        return False
    if claim.lower().startswith(("affect ", "affects ", "affecting ")) and _effect_site(claim, line, row):
        return True
    if DURATION_WORDS.fullmatch(claim):
        # A disease label can contain a duration word even if no duration is
        # defined in the passage. Require an assertion outside that label.
        prose = line
        for term in [row["name"], *row["aliases"]]:
            prose = re.sub(re.escape(_words(term)), "", prose, flags=re.I)
        if UNRELATED_PERIOD.search(line) or PERIOD.search(line):
            return False
        anchors = _duration_findings(claim, row)
        return bool(DURATION_WORDS.search(prose) and
                    (any(_tokens(c) and _tokens(c) <= _tokens(prose) for c in anchors)
                     or re.search(r"\b(?:it|condition|disease|disorder)\b", prose, re.I)
                     or _named(line, row) and re.search(r"\b(?:is|persists?|lasts?)\b", prose, re.I)))
    if PERIOD.fullmatch(claim):
        return False  # Numeric claims require a comparison with the original operator and unit.
    terms = _tokens(claim)
    seen = _tokens(line)
    # Require a subject performing the impaired function, outside the condition
    # label. A patient's inability to do something unrelated is not organ failure.
    impaired = IMPAIRMENT.search(line)
    if impaired and {"reduced", "function"} <= terms:
        subject = re.sub(re.escape(_words(row["name"])), "", line[:impaired.start()], flags=re.I)
        organ = terms - {"reduced", "function"}
        if (organ and organ <= _tokens(subject)
                and not re.search(r"\b(?:people|patients?|persons?|someone|individuals?|you|I)\b", subject, re.I)):
            seen.update(("reduced", "function"))
    if re.search(r"\bpoor\s+\w*\s*function\b", line, re.I):
        seen.add("reduced")
    return bool(terms and terms <= seen and _relationship(claim, line, row))


def _production_quantity(line):
    """Scope the negation in 'doesn't make enough' to the quantity produced."""
    line = re.sub(r"\b(?:your|the) body (?:makes|produces) little or no\b",
                  "the body produces little or no", line, flags=re.I)
    line = re.sub(r"\b(?:does not|doesn't|do not|don't) (?:make|produce) enough\b",
                  "produces too little", line, flags=re.I)
    return re.sub(r"\b(?:makes?|produces?) more ((?:\w+ ){1,4})than (?:your|the) body needs\b",
                  r"produces too much \1", line, flags=re.I)


def _check_claim(field, claim, row, lines, trigger, allowed):
    definition = None
    if field == "description":
        claim = _production_quantity(_words(claim))
        if claim.casefold() in {"disease", "disorder", "condition", "illness", "syndrome"}:
            # Splitting "a chronic disease that ..." leaves "disease" on its
            # own. Its occurrence in the subject's name is not a definition.
            definition = re.compile(
                rf"^(?:{_subject_pattern(row)}(?: \(\w+\))?|it|(?:the|this|that) (?:condition|disease|disorder|syndrome)) "
                r"(?:is(?: not| never)?|isn't) (?:(?:classified|defined|described) as )?"
                r"(?:(?:an?|no) (?:(?!(?:of|for|with|in|from|by|to|and|or|that|which) )\w+ ){0,3}?)?"
                rf"{re.escape(claim)}\b", re.I)
    hits, conflict, context = [], [], False
    other_citation = False
    for pid, line, anchored in lines:
        if not anchored:
            # Vocabulary in an ambiguous subject context can never prove a relationship.
            context |= bool(_tokens(claim) & _tokens(line))
            continue
        if definition:
            statement = definition.match(line)
            if not statement:
                continue
            # Negation in a later relative clause belongs to that predicate.
            line = statement[0]
        if claim.casefold() == "insufficient insulin production":
            line = re.sub(r"\b(?:your|the) body (?:doesn't|does not) (?:make|produce) enough insulin\b",
                          "insufficient insulin production", line, flags=re.I)
        if field == "category" or re.search(r"\bproduces (?:too (?:little|much)|little or no)\b", claim, re.I):
            line = _production_quantity(line)
        if field == "description" and not _denied(claim) and _denied(line):
            # "does not affect function" explicitly opposes "reduced function".
            if ({"function", "reduced"} <= _tokens(claim)
                    and _tokens(claim) - {"reduced"} <= _tokens(line)
                    and re.search(r"\b(?:not|doesn't) (?:affect|impair|reduce)\b", line, re.I)):
                conflict.append(pid)
                continue
        if not _match(claim, line, row, field, trigger):
            context |= bool(_tokens(claim) & _tokens(line))
            continue
        if _denied(line) != _denied(claim):
            conflict.append(pid)
        elif pid in allowed:
            hits.append(pid)
        else:
            other_citation = True
    if conflict:
        return "conflict", list(dict.fromkeys(conflict))
    if hits:
        return "supported", list(dict.fromkeys(hits))
    if other_citation:
        # Do not silently replace the model's claim citations with field citations.
        return "recheck", []
    return ("indirect" if context else "unknown"), []


def _linked_effect(row, claim, passages, allowed):
    """An explicit 'in people with X' introduction can govern an adjacent list."""
    site = re.fullmatch(r"affect(?:s|ing)? (?:the )?([\w ]+)", claim, re.I)
    if not site:
        return []
    for pid in allowed:
        item = passages[pid]
        if item["kind"] != "li" or not re.fullmatch(
                r"(?:the )?(?:immune system|body) (?:makes |produces )?antibodies that attack "
                r"(?:(?:the|your) )?" + re.escape(site[1]) + r"\.?",
                _words(item["text"]), re.I):
            continue
        prior = f"P{item['position'] - 1:03d}"
        if prior not in allowed or passages[prior]["section"] != item["section"]:
            continue
        intro = _words(passages[prior]["text"]).rstrip(":").split(". ")[-1]
        if intro.casefold() != "in people with " + _words(row["name"]).casefold():
            continue
        if not _denied(item["text"]):
            return [prior, pid]
    return []


def _definition_evidence(row, field, claim, passages, allowed, page):
    """Resolve compound definitions from complete, subject-bound statements.

    Unlike individual clause matching, preserve comparative bounds, causal
    direction and alternatives across sentences. Only use this claim's IDs.
    """
    if page.get("truncated") or page.get("navigation_only") or not allowed:
        return []
    blocks = {pid: p for pid, p in passages.items() if pid in allowed and p["kind"] in ("p", "li")
              and not INCIDENTAL.search(p["section"]) and scope_matches(row, field, page.get("title", ""), [p])}
    if not blocks:
        return []
    subject = _subject_pattern(row)
    text = {pid: _words(p["text"]) for pid, p in blocks.items() if p["kind"] == "p"}

    def find(pattern):
        # A dependent statement may immediately follow the defining sentence.
        sentence = re.compile(r"(?:^|[.!?] )" + pattern + r"(?=[.!?]|$)", re.I)
        return next((pid for pid, value in text.items() if sentence.search(value)), None)

    def together(*ids):
        return list(dict.fromkeys(ids)) if all(ids) else []

    value = _clinical_phrases(_words(claim).casefold())
    category = value if field == "category" else None
    if category == "metabolic" or (not category and re.fullmatch(
            r"blood (?:sugar|glucose) is elevated but below the (?:range|threshold) for diabetes", value)):
        # Preserve both thresholds. A risk of high glucose alone is insufficient.
        pid = find(r"When (?:your )?blood (?:glucose|sugar) levels (?:get|are) higher than normal "
                   rf"but not high enough to be diagnosed as diabetes, you have {subject}")
        return together(pid)
    if category == "digestive" or (not category and re.fullmatch(
            r"(?:acid )?reflux that causes recurring symptoms or complications", value)):
        # GER is the mechanism. It is not itself the diagnosis.
        reflux = find(r"Gastroesophageal reflux \(GER\) happens when your stomach contents "
                      r"come back up into your esophagus")
        disease = find(rf"{subject}(?: \(GERD\))? is a (?:more severe and long lasting )?condition "
                       r"in which GER causes (?:repeated|recurring) symptoms(?: that are bothersome)? "
                       r"or leads to complications(?: over time)?")
        return together(reflux, disease)
    if category == "nutritional" or (not category and re.fullmatch(
            r"anemia caused by (?:insufficient|too little) iron to (?:make|produce) hemoglobin", value)):
        deficient = find(rf"{subject} (?:occurs|develops) when (?:your|the) body does not have enough iron")
        if category:
            return together(deficient, find(r"(?:Your|The) body normally gets iron through (?:your|the) diet"))
        anemia = find(rf"{subject} is (?:the most common |a )?(?:form|type) of anemia")
        mechanism = find(r"Without iron to make hemoglobin, your blood cannot carry oxygen effectively")
        return together(deficient, anemia, mechanism)
    hormonal = (rf"{subject}(?:, also known as {subject}(?: \({subject}\))?,)? "
                r"is a set of symptoms related to a hormonal imbalance")
    if category == "hormonal" or (not category and value == "hormonal condition"):
        return together(find(hormonal))
    if category:
        return []
    if re.fullmatch(r"blood (?:sugar|glucose) rises when the body cannot use insulin "
                    r"(?:effectively|well) or (?:make|produce) enough(?: insulin)?", value):
        pid = find(rf"In {subject}, (?:your|the) body (?:doesn't|does not) make enough insulin "
                   r"or (?:doesn't|does not) use insulin (?:well|effectively)\. "
                   r"Too much glucose then stays in your blood(?:, and not enough reaches your cells)?")
        return together(pid)
    if re.fullmatch(r"(?:form|type) of arthritis caused by (?:urate|uric acid) crystals in (?:the )?joints", value):
        arthritis = find(rf"{subject} is a (?:common )?(?:type|form) of (?:inflammatory )?arthritis")
        crystals = find(r"(?:But in some people, )?uric acid forms (?:needle like )?crystals\. "
                        rf"They can form in your joints, which causes {subject}")
        return together(arthritis, crystals)
    if re.fullmatch(r"digestive symptoms after consuming lactose, a sugar (?:found )?in milk", value):
        pid = find(rf"{subject} is a condition in which you have digestive symptoms"
                   r"(?: such as (?:bloating|diarrhea|gas|pain)(?:, (?:and )?(?:bloating|diarrhea|gas|pain))*)?"
                   r" after you consume foods or drinks "
                   r"that contain lactose\. Lactose is a sugar (?:that is )?(?:naturally )?found in milk"
                   r"(?: and milk products(?:, like [\w ]{1,50})?)?")
        return together(pid)
    if re.fullmatch(r"(?:can|may) affect ovulation and metabolism", value):
        metabolism = find(hormonal + r"\. These symptoms (?:can|may) include changes in metabolism"
                          r"(?:, (?:menstrual|reproductive|heart|blood)\b[^.!?]{0,180})?")
        for pid, p in blocks.items():
            # The section identifies the subject. Reject a list belonging to
            # a different condition, even inside a relevant section.
            intro = page["passages"].get(p.get("introduced_by"), {})
            if (p["kind"] == "li" and re.fullmatch(rf"What is {subject}\?", p["section"], re.I)
                    and intro.get("section") == p["section"]
                    and re.search(rf"(?:^|[.!?] )(?:(?:People|Women) with {subject} (?:usually )?have"
                                  rf"|{subject} has) (?:at least two of )?the following (?:three )?features:\d*$",
                                  _words(intro["text"]), re.I)
                    and re.fullmatch(r"Absence of ovulation(?: \(when the ovary releases [^()]{1,100}\))?"
                                     r"(?:, leading to irregular menstrual periods(?: or no periods at all)?)?",
                                     _words(p["text"]), re.I)):
                return together(metabolism, pid)
    return []


def definition_candidates(row, page):
    """Offer review hints without assigning a verdict or replacing claim citations."""
    if page.get("truncated") or page.get("navigation_only"):
        return {}
    passages = page["passages"]
    candidates = {}
    for target in claim_targets(row, "description"):
        claim = target["claim"]
        ids = (_linked_effect(row, claim, passages, passages)
               or _definition_evidence(row, "description", claim, passages, passages, page))
        if ids and scope_matches(row, "description", page.get("title", ""), [passages[i] for i in ids]):
            candidates[target["claim_id"]] = ids
    return candidates


def assess(field, status, row, passages, page, mapping=None, disputed=None):
    """Generate explanations and actions only from server-owned values and verified passages."""
    claims = targets(row, field)
    if not claims:
        return _finding("not_applicable", "not_applicable", "There is no current value to compare.")
    if status == "unknown":
        return _finding("unknown", "insufficient_evidence", "The article does not establish this " +
                        ("condition" if field == "relevance" else field) + ".", gaps=claims,
                        action="Look for a more specific source.")
    trigger = _trigger(row)
    if field in ("name", "relevance"):
        ids = (mapping or disputed or {}).get(row["name"], passages)
        selected = {pid: passages[pid] for pid in ids}
        result = _identity(field, status, row, list(_clauses(selected, page)), trigger)
        if trigger and status in ("supported", "indirect") and result["status"] == "unknown":
            for pid, bullet in selected.items():
                intro = bullet.get("introduced_by")
                if (bullet["kind"] == "li" and intro in selected and
                        allergen_member(trigger, selected[intro]["text"], bullet["text"])):
                    if field == "relevance" and status == "supported":
                        return _finding("supported", "explicit_relationship",
                                        "The article lists the food as a cause of food allergies.",
                                        [dict(claim=row["name"], passage_ids=[intro, pid])])
                    return _finding("indirect", "contextual_support",
                                    "The source lists the food as an allergen without naming the condition.",
                                    gaps=[row["name"]], action="Check a reference that explicitly names the condition.")
        return result

    supported, gaps, conflicts = [], [], []
    lines = list(_scoped_clauses(row, passages, page, trigger))
    durations = duration_candidates(row, passages, page) if field == "description" else []
    partial, locally_complete = False, True
    for claim in claims:
        allowed = (mapping or {}).get(claim, passages)
        outcome, ids = _check_claim(field, claim, row, lines, trigger, allowed)
        if field == "category" and outcome in ("unknown", "indirect"):
            mechanism = _mechanism_evidence(row, passages, allowed, page)
            if mechanism:
                outcome, ids = "supported", mechanism
        if field == "description" and outcome in ("indirect", "unknown"):
            ids = _linked_effect(row, claim, passages, allowed)
            if ids:
                outcome = "supported"
        if status == "supported" and outcome in ("indirect", "unknown"):
            ids = _definition_evidence(row, field, claim, passages, allowed, page)
            if ids:
                outcome = "supported"
        duration = []
        if outcome != "conflict" and durations:
            anchors = _duration_findings(claim, row) if is_duration(claim) else []
            for item in durations:
                if not set(item["passage_ids"]).issubset(allowed):
                    continue
                if item["finding"] == claim:
                    outcome, ids = "supported", item["passage_ids"]
                if item["finding"] not in anchors:
                    continue
                if _duration_matches(claim, item, passages):
                    duration.append(item)
            if duration:
                outcome, ids = "supported", list(dict.fromkeys(pid for d in duration for pid in d["passage_ids"]))
        if outcome not in ("supported", "recheck"):
            locally_complete = False
        if outcome == "conflict":
            conflicts.append(dict(claim=claim, passage_ids=ids))
        elif outcome == "supported" and (mapping is None or claim in mapping):
            supported.append(dict(claim=claim, passage_ids=ids))
            if duration:
                supported[-1]["duration_evidence"] = duration
        else:
            partial |= outcome == "indirect"
            gaps.append(claim)
    if conflicts:
        return _finding("conflict", "contradiction", "The cited text contradicts the marked wording.",
                        supported, gaps, "Compare the conflicting passage before editing this field.", conflicts)
    if status == "conflict":
        return _finding("unknown", "insufficient_evidence", "The citations do not establish a direct contradiction.",
                        gaps=claims, action="Keep the current value pending review.")
    if not gaps and status == "supported":
        if field == "category":
            return _finding("supported", "classification_relationship",
                            f"The cited evidence supports grouping {row['name']} under “{row['category']}”.", supported)
        quoted = any(mentions(p["text"], row[field].rstrip(".")) for p in passages.values())
        return _finding("supported", "exact_match" if quoted else "semantic_equivalence",
                        "The article directly states the current description." if quoted else
                        "The cited passages support the description in equivalent wording.", supported)
    if locally_complete:
        # Independent server checks found a stronger case than the first assessment.
        result = _finding("indirect", "contextual_support", "The wording needs confirmation against the cited passages.",
                          supported, gaps, action="Confirm the relationship in the cited passages.")
        result["_reassess"] = True
        return result
    missing = ", ".join(gaps)
    if supported or partial:
        duration = any(is_duration(g) for g in gaps)
        why = ("The cited text does not establish duration beyond the condition name."
               if duration else "The cited text leaves the marked details unconfirmed.")
        action = "Check a reference that specifies duration." if duration else "Check the missing detail against a more specific passage."
        return _finding("indirect", "partial_support", why, supported, gaps, action)
    return _finding("unknown", "insufficient_evidence", f"The cited text does not establish “{missing}”.",
                    gaps=gaps, action="Look for a source describing this field directly.")
