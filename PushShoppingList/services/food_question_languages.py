"""Local language suggestions and restaurant preferences for food questions."""
import re
import unicodedata
from urllib.parse import parse_qs, urlsplit

from . import food_answers, ingredient_assessments


# Translation code, display name, native label, preferred speech locale.
LANGUAGES = {
    code: dict(code=code, name=name, label=label, tag=tag, direction="rtl" if code == "ar" else "ltr")
    for code, name, label, tag in (
        ("en", "English", "English", "en-US"),
        ("es", "Spanish", "Español", "es-ES"),
        ("fr", "French", "Français", "fr-FR"),
        ("it", "Italian", "Italiano", "it-IT"),
        ("pt", "Portuguese", "Português", "pt-BR"),
        ("de", "German", "Deutsch", "de-DE"),
        ("zh", "Chinese (Simplified)", "简体中文", "zh-CN"),
        ("ja", "Japanese", "日本語", "ja-JP"),
        ("ko", "Korean", "한국어", "ko-KR"),
        ("vi", "Vietnamese", "Tiếng Việt", "vi-VN"),
        ("th", "Thai", "ไทย", "th-TH"),
        ("ar", "Arabic", "العربية", "ar-SA"),
        ("hi", "Hindi", "हिन्दी", "hi-IN"),
    )
}


def checked_code(code, *, translation=False):
    if not isinstance(code, str) or code not in LANGUAGES or (translation and code == "en"):
        raise ValueError("Choose a supported language.")
    return code


def _normalize(value):
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())


def restaurant_key(recipe, url, recipient):
    """Derive identity from the stored source. Never trust a client-supplied restaurant key."""
    if recipient != "restaurant" or not url:
        return ""
    identifier = str(recipe.get("restaurant_id") or "").strip()
    name = _normalize(recipe.get("restaurant_name"))
    address = _normalize(recipe.get("restaurant_address"))
    if identifier:
        identity = ["id", identifier, address]
    elif name:
        # Without a branch identifier, keep ambiguous names specific to this source.
        identity = ["name", name, address or recipe.get("source_menu_url") or url]
    else:
        return ""
    return food_answers.fingerprint(identity)


def save(key, code):
    if not key:
        raise ValueError("Choose a restaurant source to save a language.")
    with ingredient_assessments.write() as db:
        if code is None:
            db.execute("DELETE FROM question_languages WHERE restaurant=?", (key,))
        else:
            db.execute("INSERT OR REPLACE INTO question_languages VALUES (?,?)", (key, checked_code(code)))


def _code(value):
    name = _normalize(value)
    for code, language in LANGUAGES.items():
        if (name == code or name in (language["name"].casefold(), language["label"].casefold())
                or re.fullmatch(code + r"(?:[-_][a-z]{2,4}){1,2}", name)):
            return code
    if name in ("chinese", "mandarin", "cmn"):
        return "zh"


def _url_language(url):
    try:
        parts = urlsplit(str(url or "")[:4096])
        params = parse_qs(parts.query)
        for key in ("language", "lang", "locale"):
            if params.get(key):
                return _code(params[key][0])
        segment = parts.path.strip("/").split("/")[0]
        return _code(re.sub(r"\.html?$", "", segment, flags=re.I))
    except ValueError:
        return None


CUISINES = {
    "es": ("peruvian", "mexican", "spanish", "argentinian", "colombian", "cuban", "chilean"),
    "pt": ("brazilian", "portuguese"), "fr": ("french",), "de": ("german", "austrian"),
    "it": ("italian",), "zh": ("chinese", "sichuan"), "ja": ("japanese",),
    "ko": ("korean",), "th": ("thai",), "vi": ("vietnamese",), "ar": ("arabic", "egyptian"),
}
COUNTRIES = {
    "es": ("peru", "perú", "mexico", "méxico", "spain", "argentina", "colombia", "pe", "mx", "es"),
    "fr": ("france", "fr"), "pt": ("brazil", "brasil", "portugal", "br", "pt"),
    "it": ("italy", "italia", "it"), "de": ("germany", "austria", "de", "at"),
    "ja": ("japan", "jp"), "ko": ("south korea", "kr"), "vi": ("vietnam", "vn"),
    "th": ("thailand", "th"), "zh": ("china", "cn"), "ar": ("egypt", "saudi arabia", "eg", "sa"),
}
DISH_WORDS = {
    "es": r"\b(?:papas|huanca[ií]na|pollo|arroz|ají|queso|cebolla|enchiladas|tacos)\b",
    "fr": r"\b(?:coq au vin|bourguignon|ratatouille|poulet|fromage|beurre)\b",
    "it": r"\b(?:spaghetti|carbonara|risotto|gnocchi|pomodoro|parmigiano)\b",
    "pt": r"\b(?:feijoada|pão|frango|queijo|feijão|moqueca)\b",
    "de": r"\b(?:bratwurst|schnitzel|kartoffeln|sauerbraten)\b",
    "ja": r"\b(?:ramen|sushi|miso|udon|teriyaki)\b|[ぁ-ヿ]",
    "zh": r"\b(?:mapo tofu|kung pao|xiaolongbao)\b|[一-鿿]",
    "ko": r"\b(?:kimchi|bibimbap|bulgogi)\b|[가-힣]",
    "vi": r"\b(?:phở|bánh mì|bún chả|nước mắm)\b",
    "th": r"\b(?:pad thai|tom yum|tom kha)\b|[ก-๛]",
    "ar": r"[ء-ي]", "hi": r"[ऀ-ॿ]",
}


def recommend(recipe, title, cuisine, ingredients):
    """Use recorded language evidence first. Cuisine by itself is a weak clue."""
    for field, evidence in (
        ("menu_language", "the menu language"), ("source_menu_language", "the menu language"),
        ("restaurant_language", "the restaurant language"), ("website_language", "the website language"),
        ("restaurant_website_language", "the website language"), ("original_language", "the original recipe language"),
        ("recipe_language", "the recipe language"), ("source_language", "the source language"),
        ("inLanguage", "the recipe language"), ("language", "the recipe language"),
    ):
        code = _code(recipe.get(field))
        if code:
            return code, evidence

    # A locale in a menu URL is useful evidence, but a website's landing page
    # may just be an English version of a multilingual site.
    menu = _url_language(recipe.get("source_menu_url"))
    if menu and menu != "en":
        return menu, "the menu URL language"
    country = _normalize(recipe.get("restaurant_country") or
                         str(recipe.get("restaurant_address") or "").split(",")[-1])
    for code, countries in COUNTRIES.items():
        if country in countries:
            return code, "the restaurant location"
    inferred = _code(recipe.get("inferred_menu_language"))
    if inferred:
        return inferred, "the AI assessment of the original menu text"
    cuisine = [cuisine, recipe.get("restaurant_cuisine_tags")]
    clues = {}
    for field in ("restaurant_website_url", "source_url"):
        code = _url_language(recipe.get(field))
        if code and code != "en":
            clues.setdefault(code, []).append("the " + ("website URL" if field == "restaurant_website_url" else "source URL"))
    for code, names in CUISINES.items():
        for name in names:
            if re.search(r"\b" + name + r"\b", _normalize(cuisine)):
                clues.setdefault(code, []).append(name.title() + " cuisine")
                break
    for text, evidence in ((title, "the dish name"), (ingredients, "ingredient names")):
        sample = _normalize(text)[:2000]
        for code, pattern in DISH_WORDS.items():
            if re.search(pattern, sample):
                clues.setdefault(code, []).append(evidence)
    matches = [code for code, reasons in clues.items() if len(reasons) >= 2]
    if len(matches) == 1:
        code = matches[0]
        return code, " and ".join(clues[code][:2])
    return None, ""


def settings(recipe, key, title, cuisine, ingredients):
    saved = ingredient_assessments.snapshot().get("question_languages", {}).get(key)
    if saved not in LANGUAGES:
        saved = None
    code, evidence = recommend(recipe, title, cuisine, ingredients)
    return dict(options=list(LANGUAGES.values()), remember=bool(key), saved=saved,
                recommended=code, reason=f'{LANGUAGES[code]["name"]} suggested based on {evidence}.' if code else "")
