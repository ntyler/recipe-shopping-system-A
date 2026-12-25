"""Narrow wording rules for ingredient declarations. No account state or product records."""
import re

# Reviewed single identities in the UK Food Standards Agency's additive index
# https://www.gov.uk/government/publications/approved-additives-and-e-numbers/approved-additives-and-e-numbers
# Exclude groups such as E331. Never expand to a functional class, source,
# synonym of a different compound, or a claim of regulatory approval.
ADDITIVES = {
    "100": "curcumin", "102": "tartrazine", "104": "quinoline yellow",
    "110": "sunset yellow fcf", "122": "azorubine", "124": "ponceau 4r",
    "127": "erythrosine", "129": "allura red ac", "131": "patent blue v",
    "132": "indigotine", "133": "brilliant blue fcf",
    "200": "sorbic acid", "202": "potassium sorbate", "210": "benzoic acid",
    "211": "sodium benzoate", "212": "potassium benzoate", "213": "calcium benzoate",
    "220": "sulphur dioxide", "221": "sodium sulphite", "222": "sodium hydrogen sulphite",
    "223": "sodium metabisulphite", "224": "potassium metabisulphite",
    "226": "calcium sulphite", "227": "calcium hydrogen sulphite",
    "228": "potassium hydrogen sulphite", "242": "dimethyl dicarbonate",
    "249": "potassium nitrite", "250": "sodium nitrite", "251": "sodium nitrate",
    "252": "potassium nitrate", "300": "ascorbic acid", "301": "sodium ascorbate",
    "302": "calcium ascorbate", "320": "butylated hydroxyanisole", "321": "butylated hydroxytoluene",
    "325": "sodium lactate", "326": "potassium lactate", "327": "calcium lactate",
    "330": "citric acid", "338": "phosphoric acid", "620": "glutamic acid",
    "621": "monosodium glutamate", "622": "monopotassium glutamate",
    "623": "calcium diglutamate", "624": "monoammonium glutamate", "625": "magnesium diglutamate",
    "950": "acesulfame k", "951": "aspartame", "955": "sucralose",
    "957": "thaumatin", "959": "neohesperidine dc",
}
CODES = {name: code for code, name in ADDITIVES.items()}
CODES.update({name.replace("ph", "f"): code for name, code in CODES.items() if "sulph" in name})
CODE = re.compile(r"\be ?(\d{3})\b")
# Equivalence of label names only (FDA HFCS and MSG Q&A). Never promote
# a common precursor or another glutamate salt to an exact custom restriction.
SHORT_NAMES = {"hfcs": "high fructose corn syrup", "msg": "monosodium glutamate",
               "bha": "butylated hydroxyanisole", "bht": "butylated hydroxytoluene"}
SHORT_NAMES.update({v: k for k, v in SHORT_NAMES.items()})

# Whole label phrases only. A possible formulation is never a declaration.
TRANSLATIONS = {
    "wheat flour": ("harina de trigo", "farine de blé"),
    "sesame": ("sésamo", "ajonjolí", "sesamo"),
    "monosodium glutamate": ("glutamato monosódico", "glutamato monosodico"),
    "citric acid": ("ácido cítrico", "acido citrico"),
    "corn syrup": ("jarabe de maíz", "jarabe de maiz"),
}
FORMULATIONS = (
    (r"\b(?:bouillon|stock cubes?|caldo en cubos?)\b", (
        ("monosodium glutamate", "a flavor enhancer"),
        ("hydrogenated oil", "a processed fat binder"),
        ("gluten", "wheat-based starch or seasoning"))),
    (r"\b(?:crema(?! de\b)|sour cream|pepper paste|pasta de aj[ií])\b", (
        ("citric acid", "an added acidity regulator"),)),
    (r"\bhuanca[ií]na\b", (("gluten", "wheat-based crackers used for thickening"),)),
)


def formulation(name, terms, literal):
    for pattern, entries in FORMULATIONS:
        if not re.search(pattern, name):
            continue
        for substance, detail in entries:
            equivalents = {substance, SHORT_NAMES.get(substance)}
            if substance == "hydrogenated oil":
                equivalents.add("hydrogenated oils")
            if (equivalents.intersection(terms) and not re.search(
                    r"\b(?:free from|no(?: added)?|without|non) (?:" +
                    "|".join(re.escape(v) for v in equivalents if v) + r")\b", name
            ) and not any(literal(name, v) or v + " free" in name for v in equivalents if v)
                    and not ("gluten" == substance and "sin gluten" in name)):
                yield substance, detail


def additive(text, term, literal):
    number = CODES.get(term)
    if number and number in text:
        for found in CODE.finditer(text):
            if found[1] == number and literal(text, found[0]):
                return "E" + number, term
    if term.startswith("e") and (found := CODE.fullmatch(term)):
        name = ADDITIVES.get(found[1])
        if name and literal(text, name):
            return "E" + found[1], name


# Restrict coordination to bounded lists with an explicit conjunction.
# Do not extend a single negation across comma-separated ingredient lists.
_MEMBER = r"[a-z0-9]+(?: [a-z0-9]+){0,2}"
_LIST = re.compile(r"\b(?:free from|free of|contains no|no|without) (" + _MEMBER +
                   r"(?:, *" + _MEMBER + r"){0,5},? (?:and|or) " + _MEMBER + r")$")
_SUFFIX = re.compile(r"^" + _MEMBER + r" (?:and|or) " + _MEMBER + r" free$")
_POSITIVE = re.compile(r"\b(?:contains?|with|includes?|made|added|plus|except|but|may|using|also)\b")
_PAST = re.compile(r"^(?:(?:previously|formerly|originally|once) (?:contained|made with|included)|"
                   r"no longer (?:contains|includes|made with))\b")


def contextualize(clause):
    if _PAST.search(clause):
        # A positive declaration after a transition still takes precedence.
        parts = re.split(r",|\b(?:now|currently|but|however|today)\b", clause, maxsplit=1)
        if len(parts) > 1:
            return parts[1].strip()
        if not re.search(r"\b(?:contains?|includes?|with|may)\b", _PAST.sub("", clause)):
            return ""
    if " and " in clause or " or " in clause:
        if _SUFFIX.fullmatch(clause) and not _POSITIVE.search(clause):
            return ""
        found = _LIST.search(clause)
        if found and not _POSITIVE.search(found[1]):
            return clause[:found.start()].strip()
    return clause


# A missing origin is a question, never a positive ingredient link. Only exact
# generic names lacking an explicit source qualify. No inference from acid names.
_SOURCE = {
    "modified starch": ("corn", "wheat", "gluten"), "modified food starch": ("corn", "wheat", "gluten"),
    "maltodextrin": ("corn", "wheat"), "dextrose": ("corn", "wheat"),
    "lecithin": ("soy", "egg"), "hydrolyzed vegetable protein": ("soy", "wheat"),
    "gelatin": ("pork", "porcine", "beef", "fish"), "gelatine": ("pork", "porcine", "beef", "fish"),
    "glycerin": ("pork", "animal derived ingredients"), "glycerol": ("pork", "animal derived ingredients"),
    "mono and diglycerides": ("pork", "animal derived ingredients"),
    "vegetable oil": ("seed oils",), "color added": ("artificial colors",),
    "colour added": ("artificial colours",), "fruit concentrate": ("added sugar",),
    "vanilla extract": ("alcohol based ingredients",),
}
_FLAVOUR = re.compile(r"(?:natural|artificial) flavou?r(?:ing)?s?")
_FORM = re.compile(r"(gelatin[e]?|lecithin) (?:granules|powder|flakes)")
_PROTEIN = re.compile(r"(?:plant based |vegetable |plant )?protein (?:powder|concentrate|isolate|drink|shake)")
_ALTERNATIVE = re.compile(r"(?:plant based (?:drink|milk|beverage)|(?:milk|dairy) (?:alternative|substitute))")
_UNSPECIFIED = re.compile(r"(?:cultured|fermented|modified) (?:extract|concentrate|preparation)")
_ALLERGENS = frozenset({"peanut", "soy", "milk", "egg", "wheat", "sesame", "tree nut", "fish", "shellfish"})
_ROLES = frozenset({"preservatives", "stabilizers", "emulsifiers", "flavor enhancers"})


def missing_detail(name, target):
    if target in _ROLES and _UNSPECIFIED.fullmatch(name):
        return "Function unspecified"
    if name == "vegetable lecithin" and target == "soy":
        return "Plant source unspecified"
    if target in {"pork", "porcine", "beef", "fish", "soy", "egg"} and (form := _FORM.fullmatch(name)):
        name = form[1]
    if target in _SOURCE.get(name, ()):
        return "Source unspecified"
    if target in _ALLERGENS and (_FLAVOUR.fullmatch(name) or _PROTEIN.fullmatch(name)
                                  or _ALTERNATIVE.fullmatch(name)):
        return "Full formulation unspecified"
    return ""
