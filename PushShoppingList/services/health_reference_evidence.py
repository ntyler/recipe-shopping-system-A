"""Conservative checks on resolved source passages. The model cannot certify its own citations."""
import re

from PushShoppingList.services.health_reference_source import HEADINGS, normalize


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


def _trigger(row):
    # Match a named trigger, not arbitrary tokens in the condition description.
    match = re.fullmatch(r"(.+?) (?:food )?allerg(?:y|ies)", _words(row["name"]), re.I)
    if not match or match[1].lower() == "food":
        return None
    noun = re.escape(match[1].lower())
    return re.compile(r"(?<!\w)" + noun + ("" if noun.endswith("s") else "s?") + r"(?!\w)", re.I)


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
        elif intro and all(page["passages"][f"P{i:03d}"]["kind"] == "li"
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
QUALIFIED = re.compile(r"\b(?:may|might|could|can|sometimes|always|never|often|occasionally|"
                       r"possibly|potentially|usually|rarely|only|not|no|without)\b", re.I)
NOMINAL = re.compile(r"\b(?:disorder|condition|disease|reaction|response|syndrome|"
                     r"allergy|inflammation|infection|illness|intolerance|deficiency)\b", re.I)
DURATION = re.compile(r"^(lasting|persistent|long term|chronic|ongoing)\s+(.+)$", re.I)
DURATION_WORDS = re.compile(r"\b(?:lasting|persistent|long term|chronic|ongoing|persists?|lasts?|over time)\b", re.I)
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


def _classification(value, line, row, trigger):
    """Require a diagnostic or anatomical relationship outside the condition's name."""
    if _allergen_link(trigger, line) and _tokens(value) <= _tokens(line):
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
        if not subject <= _tokens(before) or not obj <= _object_terms(after):
            return False
    return True


def _match(claim, line, row, field, trigger):
    if field == "category":
        return _classification(claim, line, row, trigger)
    if TENTATIVE.search(line) and not TENTATIVE.search(claim):
        return False
    if UNIVERSAL.search(claim) and not UNIVERSAL.search(line):
        return False
    if DURATION_WORDS.fullmatch(claim):
        # A disease label can contain a duration word even if no duration is
        # defined in the passage. Require an assertion outside that label.
        prose = re.sub(re.escape(_words(row["name"])), "", line, flags=re.I)
        anchor = _tokens(row["description"]) - _tokens(claim)
        return bool(DURATION_WORDS.search(prose) and
                    (anchor & _tokens(prose) or re.search(r"\b(?:it|condition|disease|disorder)\b", prose, re.I)
                     or _named(line, row) and not re.search(r"\b(?:treatment|medication|therapy)\b", line, re.I)))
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


def _check_claim(field, claim, row, lines, trigger, allowed):
    hits, conflict, context = [], [], False
    other_citation = False
    for pid, line, anchored in lines:
        if not anchored:
            # Vocabulary in an ambiguous subject context can never prove a relationship.
            context |= bool(_tokens(claim) & _tokens(line))
            continue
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
        return _identity(field, status, row, list(_clauses(selected, page)), trigger)

    supported, gaps, conflicts = [], [], []
    lines = list(_scoped_clauses(row, passages, page, trigger))
    partial, locally_complete = False, True
    for claim in claims:
        allowed = (mapping or {}).get(claim, passages)
        outcome, ids = _check_claim(field, claim, row, lines, trigger, allowed)
        if outcome not in ("supported", "recheck"):
            locally_complete = False
        if outcome == "conflict":
            conflicts.append(dict(claim=claim, passage_ids=ids))
        elif outcome == "supported" and (mapping is None or claim in mapping):
            supported.append(dict(claim=claim, passage_ids=ids))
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
                            f"The article directly connects {row['name']} with the “{row['category']}” category.", supported)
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
        duration = any(DURATION_WORDS.fullmatch(g) for g in gaps)
        why = ("The cited text does not establish duration beyond the condition name."
               if duration else "The cited text leaves the marked details unconfirmed.")
        action = "Check a reference that specifies duration." if duration else "Check the missing detail against a more specific passage."
        return _finding("indirect", "partial_support", why, supported, gaps, action)
    return _finding("unknown", "insufficient_evidence", f"The cited text does not establish “{missing}”.",
                    gaps=gaps, action="Look for a source describing this field directly.")
