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


NEGATIVE = re.compile(r"\b(?:not|no|never|neither|without|except|excluding|excluded|unrelated|unlike|non)\b|n't\b", re.I)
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
        if NEGATIVE.search(line) or not (_named(line, row) or _named(page.get("title", ""), row)):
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


STOP_WORDS = {"a", "an", "and", "are", "as", "by", "for", "in", "is", "of", "or", "the", "to", "that", "with", "which"}


def _tokens(text):
    words = set(re.findall(r"\w+", _words(text).lower())) - STOP_WORDS
    return {w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "is", "us")) else w
            for w in words}


def _matches_claim(value, sentence):
    claim = _tokens(value)
    return bool(claim) and claim <= _tokens(sentence)


def _finding(status, basis, explanation):
    return dict(status=status, evidence_type=basis, explanation=explanation,
                requires_human_review=status not in ("supported", "not_applicable"))


def _identity(field, status, row, named, relationship, positive, trigger):
    if named and status == "supported":
        why = ("The cited text uses the condition name." if named == "direct_name" else
               "The cited text uses a recorded alias or abbreviation.")
        return _finding("supported", named, why)
    if named:
        return _finding("indirect", "context", "The term appears in the source, but its meaning in context needs confirmation.")
    if relationship:
        if field == "relevance" and status == "supported":
            return _finding("supported", "explicit_relationship",
                            "The article identifies the food as an allergen or explicitly discusses an allergy to it.")
        return _finding("indirect", "context",
                        "The source links the food to an allergy, but does not directly confirm the condition name."
                        if field == "name" else "The cited relationship needs confirmation from a condition-specific reference.")
    if not trigger and any(_matches_claim(row["name"], line) for line in positive):
        return _finding("indirect", "context", "Related terms appear together. Check a source that names the condition.")
    return _finding("unknown", "insufficient", "The citations do not establish this condition or a specific link to it.")


def assess(field, status, row, passages, page):
    """A valid citation can still be inconclusive. Never upgrade an uncertain verdict."""
    value = row.get(field, "")
    if field in ("description", "category") and not value:
        return _finding("not_applicable", "blank", "There is no current value to compare. Review any proposed addition separately.")
    if status == "unknown":
        return _finding("unknown", "insufficient", "The supplied passages do not establish this finding. Check a more specific source.")

    trigger = _trigger(row)
    lines = [line for line in _statements(passages, page) if line]
    positive = [line for line in lines if not NEGATIVE.search(line)]
    named = next((match for line in positive if (match := _named(line, row))), "")
    relationship = any(_allergen_link(trigger, line) for line in positive)
    subject = named or relationship
    # A topic heading can supply context for a body claim, never the claim itself.
    title = page.get("title") or ""
    on_topic = bool(_named(title, row)) and not NEGATIVE.search(title)
    on_topic = on_topic or any(_named(p["section"], row) and not NEGATIVE.search(p["section"])
                               for p in passages.values() if p.get("section"))
    related = subject or on_topic
    if status == "conflict":
        for line in lines:
            if not NEGATIVE.search(line):
                continue
            if field in ("name", "relevance"):
                contrary = _named(line, row) and re.search(r"\b(?:not (?:called|named|about)|unrelated to)\b", line, re.I)
            else:
                contrary = (related or _named(line, row)) and _matches_claim(value, line)
            if contrary:
                return _finding("conflict", "contradiction", "The cited wording appears to contradict the current value. Compare the passage before editing.")
        return _finding("unknown", "insufficient", "The citations do not establish a direct contradiction. Keep the current value pending review.")

    if field in ("name", "relevance"):
        return _identity(field, status, row, named, relationship, positive, trigger)

    body = {key: p for key, p in passages.items() if p["kind"] not in HEADINGS | {"title"}}
    claims = [line for line in _statements(body, page) if not NEGATIVE.search(line)]
    if status == "supported" and related:
        for line in claims:
            if _matches_claim(value, line) and (on_topic or _named(line, row) or _allergen_link(trigger, line)
                                                or trigger and trigger.search(line)):
                return _finding("supported", "statement", "The cited article text supports the current " + field + ".")
    if related and any(_tokens(value) & _tokens(line) for line in claims):
        return _finding("indirect", "context", "The source supports part of this field. Check the full wording against a more specific reference.")
    return _finding("unknown", "insufficient", "The cited text does not establish the current " + field + ". Review a condition-specific reference.")
