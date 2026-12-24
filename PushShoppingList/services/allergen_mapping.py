"""Ingredient vocabulary for label screening. A name match never verifies a medical record."""
import re
from typing import NamedTuple


# Public reading links only. The article reader's trusted-host list stays separate.
FARE = "https://www.foodallergy.org/living-food-allergies/food-allergy-essentials/common-allergens/"
PMC = "https://pmc.ncbi.nlm.nih.gov/articles/PMC{}/"
GROUPS = {
    "tree nut": ("almond", "brazil nut", "cashew", "hazelnut", "macadamia nut", "pecan",
                 "pine nut", "pistachio", "walnut"),
    "fish": ("cod", "salmon", "tuna", "anchovy", "tilapia", "trout", "haddock", "sea bass",
             "snapper", "perch", "halibut", "pollock", "sardine", "herring", "mackerel", "flounder"),
    "crustacean": ("shrimp", "crab", "lobster", "crayfish"),
    "mollusk": ("clam", "mussel", "oyster", "scallop", "squid", "octopus", "abalone"),
    "shellfish": ("crustacean", "mollusk"),
}
# The first name is the topic. Aliases are directional only where noted below.
ALIASES = {
    "milk": ("cow's milk", "cow milk"), "egg": ("eggs",), "soy": ("soya", "soybean", "soybeans"),
    "sesame": ("sesame seed", "sesame seeds"), "peanut": ("peanuts", "groundnut", "groundnuts"),
    "tree nut": ("tree nuts",), "fish": ("finfish", "finned fish"),
    "crustacean": ("crustaceans", "crustacean shellfish"),
    "mollusk": ("mollusks", "mollusc", "molluscs"),
    "hazelnut": ("filbert", "filberts"), "pine nut": ("pignoli", "pinon nut", "piñon nut"),
    "macadamia nut": ("macadamia", "macadamias"), "cashew": ("cashew nut", "cashew nuts"),
    "lupin": ("lupine", "lupini", "lupini bean"), "kiwi": ("kiwifruit", "kiwis"),
    "mustard": ("mustard seed",), "celery": ("celeriac",),
    "squid": ("calamari",), "shrimp": ("prawn", "prawns"), "crayfish": ("crawfish", "crawdad"),
    "anchovy": ("anchovies",),
}
# Avoid reverse inference (a rule for whey does not mean all milk products).
DERIVATIVES = {
    # Corn origin is directional. A rule for HFCS is not a restriction on all corn.
    "corn": ("cornstarch", "hfcs"),
    "milk": ("butter", "buttermilk", "cheese", "cheddar", "mozzarella", "parmesan", "ricotta",
             "yogurt", "yoghurt", "ghee", "casein", "caseinate", "caseinates", "whey",
             "heavy cream", "sour cream", "whipping cream", "half and half", "kefir"),
    # Named food sources in Health Canada's priority allergen booklets.
    # See tests/food_accuracy/sources.md. Avoid ambiguous shorthand such as "til".
    "egg": ("ovalbumin", "ovomucoid", "ovoglobulin", "ovomucin", "ovovitellin", "ovotransferrin"),
    "soy": ("tofu", "edamame", "bean curd", "dofu", "kinako", "okara", "soja", "soyabean", "soyabeans", "yuba"),
    "wheat": ("semolina", "durum", "spelt", "farro", "bulgur", "bulghur", "einkorn", "seitan"),
    "sesame": ("tahini", "tahina", "tehina", "benne", "til seed", "gingelly", "benniseed",
               "sesamum indicum", "sim sim"),
    "peanut": ("arachis", "goober nuts", "goober peas"), "almond": ("marzipan",),
}
# Product formulations vary. A possible source requests a label check only.
POSSIBLE = {
    "milk": ("cream", "caramel sauce", "dark chocolate", "pesto", "crema"),
    "egg": ("mayonnaise", "mayo", "aioli", "meringue", "albumin", "fettuccine", "surimi"),
    "peanut": ("ground nuts",),
    "sesame": ("hummus", "halva", "halvah", "baba ghanoush"),
    "wheat": ("flour", "pasta", "noodles", "couscous", "soy sauce", "bread", "breadcrumbs"),
    "tree nut": ("pesto", "praline"), "fish": ("worcestershire sauce", "surimi", "caesar dressing"),
    "soy": ("miso", "tempeh", "tamari"), "shellfish": ("seafood",),
}
ADDITIONAL = {
    "11364600": ("pea", "chickpea", "lentil", "bean"),
    "10670478": ("banana", "avocado", "mango", "peach", "strawberry", "pineapple"),
    "11250203": ("sunflower seed", "poppy seed", "pumpkin seed", "flaxseed", "chia seed"),
    "11250445": ("corn", "rice", "oat", "barley", "rye", "buckwheat"),
    "12644062": ("garlic", "onion", "cinnamon"), "6815241": ("cocoa",), "5664015": ("coconut",),
}
ALIASES.update({"corn": ("maize", "cornmeal"), "flaxseed": ("flax seed", "linseed"),
                "chickpea": ("garbanzo bean", "garbanzo beans"), "strawberry": ("strawberries",),
                "peach": ("peaches",), "mango": ("mangoes",), "cocoa": ("cacao",)})
for _key in ("sunflower", "flax", "chia", "poppy", "pumpkin"):
    POSSIBLE[_key + ("seed" if _key == "flax" else " seed")] = (_key + " oil",)
for _key in (*GROUPS["tree nut"], "shrimp", "clam", "scallop", "oyster", "mussel", "crab", "lobster",
             "sardine", "bean", "chickpea", "pea", "lentil", "oat", "banana",
             "avocado", "pineapple", "onion", "coconut", "sunflower seed", "poppy seed", "pumpkin seed",
             "chia seed", "flaxseed"):
    ALIASES[_key] = (*ALIASES.get(_key, ()), _key + "s")

SOURCES = {key: FARE + key.replace(" ", "-") for key in
           ("milk", "egg", "peanut", "tree nut", "soy", "sesame", "wheat", "fish", "shellfish")}
for _group, _members in GROUPS.items():
    for _child in _members:
        SOURCES[_child] = SOURCES.get(_group, FARE + "shellfish")
SOURCES.update({key: PMC.format(article) for article, keys in ADDITIONAL.items() for key in keys})
SOURCES.update({key: PMC.format("6181092") for key in ("anchovy", "mackerel", "sardine")})
SOURCES.update({"lupin": PMC.format("11364600"), "kiwi": PMC.format("10670478"),
                "sea bass": "https://pubmed.ncbi.nlm.nih.gov/39531349/",
                "celery": PMC.format("4412522"), "mustard": PMC.format("4412522")})


def normalize(value):
    return re.sub(r"[\s‐‑–-]+", " ", value.casefold().replace("’", "'")).strip()


def _vocabulary(key):
    yield key
    yield from ALIASES.get(key, ())
    yield from DERIVATIVES.get(key, ())
    for child in GROUPS.get(key, ()):
        yield from _vocabulary(child)


KEYS = {term: key for key in SOURCES for term in (key, *ALIASES.get(key, ()))}
PATTERNS = {}
for _key in SOURCES:
    _terms = set(_vocabulary(_key)) | set(POSSIBLE.get(_key, ()))
    PATTERNS[_key] = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, sorted(_terms, key=len, reverse=True))) + r")(?!\w)")

NEGATION = re.compile(r"\b(?:non|no|not|without|free of|free from|does not contain|contains no|no added)\s+$")
PLANT = re.compile(r"\b(?:oat|almond|cashew|coconut|rice|soy|soya|hemp|potato|pea|flax|hazelnut|macadamia|"
                   r"vegan|plant based|non dairy|dairy free)\s+$")
SPREAD = re.compile(r"\b(?:peanut|nut|seed|apple|cocoa|cacao|shea|sunflower|pumpkin|cookie|peanuts|fruit|"
                    r"walnut|hazelnut|pecan|pistachio|macadamia|almond|cashew)\s+$")
CAUTION = re.compile(r"\b(?:may (?:also )?(?:contain|include)|may be present|possible traces of|shared equipment with|"
                     r"processed in a facility (?:that|which) also (?:handles|processes))\b[^.;\n]*$")


class Hit(NamedTuple):
    term: str
    possible: bool


def topic(term):
    return KEYS.get(normalize(term))


def match(text, key):
    """Find the strongest positive phrase. Never infer a child allergy from its parent."""
    value = normalize(text)
    possible = None
    for found in PATTERNS[key].finditer(value):
        term = found[0]
        before, after = value[:found.start()], value[found.end():]
        if NEGATION.search(before) or re.match(r"^ free\b", after):
            continue
        if key == "milk":
            if term == "milk" and re.match(r"^ (?:alternative|substitute)s?\b", after):
                continue
            if term in ("milk", "butter", "yogurt", "yoghurt", "cheese", "cream", "kefir") and PLANT.search(before):
                continue
            if term == "butter" and (SPREAD.search(before) or re.match(r"^ (?:beans?|lettuce|squash)\b", after)):
                continue
            if term == "cream" and (re.match(r"^ (?:of tartar|style)\b", after) or before.endswith("shaving ")):
                continue
        if term in ("bean", "beans") and re.search(r"\b(?:coffee|cocoa|vanilla|cacao)\s+$", before):
            continue
        if term == "flour" and re.search(r"\b(?:rice|corn|chickpea|coconut|almond|oat|buckwheat|soy|"
                                          r"potato|cassava|tapioca|gluten free)\s+$", before):
            continue
        if term in ("oyster", "oysters") and re.match(r"^ mushrooms?\b", after):
            continue
        if term in ("egg", "eggs") and re.match(r"^ (?:replacer|substitute)\b", after):
            possible = Hit(term, True)
            continue
        # A precautionary statement explicitly naming this allergen still
        # triggers an Avoid rule. A formulation guess alone only requests review.
        if term in POSSIBLE.get(key, ()):
            possible = Hit(term, True)
            continue
        return Hit(term, False)
    return possible

