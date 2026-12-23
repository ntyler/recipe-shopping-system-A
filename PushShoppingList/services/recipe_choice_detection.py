"""Local, read-only detection of alternatives in an unstructured ingredient."""
import re

_SEPARATOR = re.compile(r"\s+(?:and\s*/\s*)?or\s+", re.I)
_FORMS = re.compile(r"fresh|frozen|dried|canned|raw|cooked|ground|whole|red|green|yellow|white|black|brown", re.I)
_SHARED_NOUNS = {
    "broth": {"beef", "chicken", "fish", "vegetable", "mushroom"},
    "stock": {"beef", "chicken", "fish", "vegetable", "mushroom"},
    "oil": {"olive", "avocado", "canola", "vegetable", "sunflower", "sesame", "coconut"},
    "juice": {"lemon", "lime", "apple", "orange", "grapefruit"},
    "milk": {"oat", "soy", "almond", "coconut", "rice", "cashew"},
}
_PREP = re.compile(
    r"(?:finely |roughly |thinly |coarsely )?(?:chopped|diced|minced|sliced|grated|shredded|"
    r"crushed|peeled|cut|quartered|halved|more|less|to taste|as needed|as desired|optional)\b", re.I)
_AMOUNT = re.compile(r"^[0-9¼½¾⅓⅔⅛⅜⅝⅞]")


def wording_kept(item):
    review = item.get("food_review") or {}
    return (isinstance(review, dict) and review.get("kind") == "ingredient_choice"
            and review.get("status") == "reviewed"
            and review.get("original_ingredient") == str(item.get("ingredient") or "").strip())


def _option(text):
    quantity, unit = "", ""
    if _AMOUNT.match(text):
        from .recipe_extract_service import split_quantity_unit
        quantity, unit, text = split_quantity_unit(text)
    name, _, preparation = text.partition(",")
    qualifier = re.search(r"\s+(to taste|as needed|divided|optional)$", name, re.I)
    if qualifier:
        name = name[:qualifier.start()]
        preparation = ", ".join(filter(None, [qualifier[1], preparation.strip()]))
    return dict(ingredient=name.strip(), quantity=quantity or "", unit=unit or "",
                preparation=preparation.strip(), reason="")


def _expand_names(options):
    last = options[-1]["ingredient"]
    form, _, noun = last.partition(" ")
    modifiers = _SHARED_NOUNS.get(noun.casefold(), set())
    if noun and (_FORMS.fullmatch(form) or form.casefold() in modifiers):
        for option in options[:-1]:
            if _FORMS.fullmatch(option["ingredient"]) or option["ingredient"].casefold() in modifiers:
                option["ingredient"] += " " + noun
    # Keep the existing flour / corn tortilla normalization.
    if re.fullmatch(r"(corn|flour|flower) tortillas?", last, re.I):
        for option in options:
            name = option["ingredient"]
            if re.fullmatch(r"(corn|flour|flower)( tortillas?)?", name, re.I):
                option["ingredient"] = re.sub("flower", "flour", name.split()[0], flags=re.I) + " tortilla"
    if all(re.search(r"\b(broth|water|stock|milk|juice)\b", o["ingredient"], re.I) for o in options):
        return "Cooking liquid"
    if noun and all(o["ingredient"].endswith(" " + noun) for o in options):
        return noun.capitalize()
    return "Ingredient choice"


def _detect(text, source, item):
    if len(text) > 500 or not _SEPARATOR.search(text):
        return {}
    # Notes, examples, ranges and preparation methods are not shopping choices.
    if re.search(r"\b(?:such as|for example|either side|more or less)\b|\be\.g\.|[()]", text, re.I):
        return {}
    parts = _SEPARATOR.split(text)
    if re.search(r"\band\b", " ".join(parts), re.I):
        return {}
    # A comma list requires an explicit final OR. Keep trailing prep with its option.
    first = parts.pop(0).rstrip(",")
    parts = [*first.split(","), *parts]
    parts = [part.strip().rstrip(",") for part in parts]
    if not 2 <= len(parts) <= 6:
        return {}
    options = [_option(part) for part in parts]
    if any(not re.search(r"[^\W\d_]", o["ingredient"]) or _PREP.fullmatch(o["ingredient"])
           or re.match(r"^(?:more|less|until|as needed|to taste)\b", o["ingredient"], re.I) for o in options):
        return {}
    label = _expand_names(options)
    first = options[0]
    if not first["quantity"]:
        first["quantity"] = str(item.get("base_quantity") or item.get("quantity") or "")
        first["unit"] = str(item.get("base_unit") or item.get("unit") or "")
    shared = not any(opt["quantity"] for opt in options[1:])
    seen = set()
    for option in options:
        if shared:
            option.update(quantity=first["quantity"], unit=first["unit"])
        option["purchasable_item"] = option["ingredient"]
        key = (option["ingredient"].casefold(), option["quantity"], option["unit"], option["preparation"])
        if key in seen:
            return {}
        seen.add(key)
    flexible = bool(re.search(r"\band\s*/\s*or\b", text, re.I))
    names = ", ".join(opt["ingredient"] for opt in options)
    return dict(needs_review=True, kind="ingredient_choice", source=source, options=options,
                reason=("Use one or both: " if flexible else "Pick one option: ") + names + ".",
                prompt="Pick one option", allow_create_ingredient=flexible, flexible=flexible,
                label=label, check_amounts=any(not opt["quantity"] for opt in options))


def _restore_measures(review, original):
    # Some imports strip distinct measures from the editable name. Only
    # restore them if the names still match in order, respecting edits.
    source = _detect(original, "original_text", {})
    measured = source.get("options", [])
    current = review["options"]
    if len(measured) != len(current) or any(
        a["ingredient"].casefold() != b["ingredient"].casefold() for a, b in zip(current, measured)
    ):
        return
    if len({(o["quantity"], o["unit"]) for o in measured}) < 2:
        return
    for i, (target, option) in enumerate(zip(current, measured)):
        if i or not target["quantity"]:
            target.update(quantity=option["quantity"], unit=option["unit"])
    review["check_amounts"] = any(not o["quantity"] for o in current)


def choice_review(item):
    if not isinstance(item, dict) or item.get("substitutions") or wording_kept(item):
        return {}
    fields = ("ingredient", "purchasable_item")
    if not any(str(item.get(k) or "").strip() for k in fields):
        fields = ("original_text",)
    for field in fields:
        review = _detect(str(item.get(field) or "").strip(), field, item)
        if review:
            original = str(item.get("original_text") or "").strip()
            if field == "ingredient" and original and not any(
                    _AMOUNT.match(part.strip()) for part in _SEPARATOR.split(str(item[field]))[1:]):
                _restore_measures(review, original)
            return review
    return {}
