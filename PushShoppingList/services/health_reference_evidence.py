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


# Input values are split on independent clauses. Keep qualifications attached to
# their claim, so a second sentence cannot silently drop "may", "severe", etc.
DURATION = re.compile(r"^(lasting|persistent|long term|chronic|ongoing)\s+(.+)$", re.I)
DURATION_WORDS = re.compile(r"\b(?:lasting|persistent|long term|chronic|ongoing|persists?|lasts?|over time)\b", re.I)
TENTATIVE = re.compile(r"\b(?:can(?!'t| not)|may|might|could|possibly|sometimes|some|occasionally|potentially|in some cases)\b", re.I)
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
    "response": "reaction", "gastrointestinal": "digestive",
}


def targets(row, field):
    """Return the complete set of claim labels the provider may cite."""
    value = row["name" if field == "relevance" else field] or ""
    if not value:
        return []
    if field != "description":
        return [value]
    parts = re.split(r"[.;]\s+|\s+(?:and|or)\s+", value.rstrip(". "), flags=re.I)
    claims = []
    for part in parts:
        match = DURATION.fullmatch(_words(part))
        if match:
            claims.extend([match[1], match[2]])
        elif part.strip():
            claims.append(part.strip())
    # Bound request/response size for unusually fragmented values.
    return list(dict.fromkeys(claims)) if 0 < len(claims) <= 8 else [value]


def _tokens(text):
    words = re.findall(r"\w+", _words(text).lower())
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
    for pid, p in passages.items():
        group = {pid: p}
        if p["kind"] == "li":
            intro = [k for k, v in passages.items() if v["position"] < p["position"] and v["text"].endswith(":")]
            if intro:
                group[intro[-1]] = passages[intro[-1]]
        for sentence in _statements(group, page):
            if len(group) > 1 and sentence.endswith(":"):
                continue
            boundaries = (r",\s+(?:whereas|although|while)\s+|\s+(?=without\b)|"
                          r"\s+(?:and|or)\s+(?=(?:does not|doesn't|is not|has no|affects?|attacks?|involves?)\b)")
            for line in re.split(boundaries, sentence, flags=re.I):
                if line.strip():
                    yield pid, line.strip()


def _finding(status, basis, explanation, supported=None, gaps=None, action=""):
    return dict(status=status, evidence_type=basis, explanation=explanation,
                supported_claims=supported or [], unsupported_claims=gaps or [],
                recommended_action=action, requires_human_review=status not in ("supported", "not_applicable"))


def _identity(field, status, row, lines, trigger):
    for pid, line in lines:
        name = _named(line, row)
        if name and re.search(r"\b(?:not (?:called|named|about)|unrelated to|does not (?:cover|discuss))\b", line, re.I):
            if status == "conflict":
                return _finding("conflict", "contradiction", "The passage explicitly disputes this identification.",
                                gaps=[row["name"]], action="Compare the name with the source before changing it.")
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


def _match(claim, line, row, field, trigger):
    if field == "category":
        return _classification(claim, line, row, trigger)
    if TENTATIVE.search(line) and not TENTATIVE.search(claim):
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
    if not terms or not terms <= seen:
        return False
    # A reversed causal relationship is not a paraphrase, even with identical words.
    def causal_parts(value):
        return re.split(r"\b(?:causes?|leads? to|triggers?)\b", value, maxsplit=1, flags=re.I)
    original, cited = causal_parts(claim), causal_parts(line)
    if len(original) == len(cited) == 2 and any(
            not _tokens(a) <= _tokens(b) for a, b in zip(original, cited)):
        return False
    if UNIVERSAL.search(claim) and not UNIVERSAL.search(line):
        return False
    return True


def _check_claim(field, claim, row, passages, page, trigger):
    hits, conflict, context = [], [], False
    topic = any(_named(line, row) or _allergen_link(trigger, line)
                for _, line in _clauses(passages, page) if not INCIDENTAL.search(line) and not _denied(line))
    for pid, line in _clauses(passages, page):
        p = passages[pid]
        if p["kind"] in HEADINGS | {"title"} or INCIDENTAL.search(line):
            continue
        anchored = _named(line, row) or _allergen_link(trigger, line) or _topic(row, page, p)
        if not anchored and not (topic and trigger and trigger.search(line)):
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
        else:
            hits.append(pid)
    if conflict:
        return "conflict", list(dict.fromkeys(conflict))
    if hits:
        return "supported", list(dict.fromkeys(hits))
    return ("indirect" if context else "unknown"), []


def assess(field, status, row, passages, page, mapping=None):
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
        ids = (mapping or {}).get(row["name"], passages)
        selected = {pid: passages[pid] for pid in ids}
        return _identity(field, status, row, list(_clauses(selected, page)), trigger)

    supported, gaps, conflicts = [], [], []
    partial, locally_complete = False, True
    for claim in claims:
        selected = passages if mapping is None else {pid: passages[pid] for pid in mapping.get(claim, passages)}
        outcome, ids = _check_claim(field, claim, row, selected, page, trigger)
        if outcome != "supported":
            locally_complete = False
        if outcome == "conflict":
            conflicts.append(claim)
        elif outcome == "supported" and (mapping is None or claim in mapping):
            supported.append(dict(claim=claim, passage_ids=ids))
        else:
            partial |= outcome == "indirect"
            gaps.append(claim)
    if conflicts:
        disputed = ", ".join(conflicts)
        return _finding("conflict", "contradiction", f"The source disputes “{disputed}”.",
                        supported, conflicts + gaps, "Compare the conflicting passage before editing this field.")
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
                        "The cited wording supports each part of the description, including its qualifications.", supported)
    if locally_complete:
        # Independent server checks found a stronger case than the first assessment.
        result = _finding("indirect", "contextual_support", "The cited terms match, but their relationship needs confirmation.",
                          supported, gaps, action="Confirm the relationship in the cited passages.")
        result["_reassess"] = True
        return result
    missing = ", ".join(gaps)
    if supported or partial:
        duration = any(DURATION_WORDS.fullmatch(g) for g in gaps)
        why = ("The cited text does not establish duration beyond the condition name."
               if duration else f"The article does not fully establish “{missing}”.")
        action = "Check a reference that specifies duration." if duration else "Check the missing detail against a more specific passage."
        return _finding("indirect", "partial_support", why, supported, gaps, action)
    return _finding("unknown", "insufficient_evidence", f"The cited text does not establish “{missing}”.",
                    gaps=gaps, action="Look for a source describing this field directly.")
