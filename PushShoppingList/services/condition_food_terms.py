"""Conservative grammatical equivalence for dietary evidence, never ingredient inheritance."""
from functools import lru_cache
import re

from PushShoppingList.services.health_reference_source import normalize


SPELLINGS = (("fiber", "fibre"), ("yogurt", "yoghurt"), ("chili", "chilli"))


# Inflect only the final word. Don't turn identities like 'beans' into matches for
# 'soybeans', or strip the last letter from 'citrus', 'molasses' or 'asparagus'.
@lru_cache(maxsize=2048)
def forms(name):
    value = re.sub(r"[-\s]+", " ", normalize(name).casefold()).strip()
    prefix, _, word = value.rpartition(" ")
    words = [word]
    if len(word) >= 3 and word.isalpha() and not word.endswith(("ss", "us", "is", "ous", "ness", "sses")):
        if word.endswith("ies") and len(word) > 4:
            words.append(word[:-3]+"y")
        elif word.endswith(("shes", "ches", "oes", "xes")):
            words.append(word[:-2])
        elif word.endswith("s") and len(word) > 3:
            words.append(word[:-1])
        elif word.endswith("y") and word[-2] not in "aeiou":
            words.append(word[:-1]+"ies")
        elif word.endswith(("sh", "ch", "x", "ato")):
            words.append(word+"es")
        else:
            words.append(word+"s")
    for pair in SPELLINGS:
        if any(w in pair for w in words):
            words.extend([*pair, *(w+"s" for w in pair)])
    return tuple(dict.fromkeys((prefix+" "+w).strip() for w in words))


def equivalent(a, b):
    return bool(set(forms(a)).intersection(forms(b)))


@lru_cache(maxsize=2048)
def term(name):
    choices = [re.escape(f).replace(r"\ ", r"[-\s]+") for f in forms(name)]
    return r"(?<!\w)(?:" + "|".join(choices) + r")(?!\w)"


def definition(food, name):
    """Matching terms can include derivatives, so never merge on those."""
    matches = [d for d in food.get("definitions", {}).values() if equivalent(name, d["name"])]
    if len(matches) > 1:
        raise ValueError("Multiple food definitions match this name. Resolve the ambiguity before approval.")
    return matches[0] if matches else None
