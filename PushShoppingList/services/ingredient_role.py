"""Recipe ingredient roles, independent of store aisles and shopping names."""
import re
import unicodedata

from . import ingredient_type_service as types
from .ingredient_count_service import occurrences
from .ingredient_option_service import SUBSTITUTION_FIELDS


FIELDS = ("section", "ingredient_type", "ingredientType", "type")


def is_optional(row):
    return str(row.get("optional", "")).strip().lower() in {"1", "true", "on", "yes"}


def explicit(row):
    for field in FIELDS:
        value = types.clean_type_name(row.get(field))
        if value:
            return value
    return ""


def definitions(registry):
    if "_role_lookup" in registry:
        return registry["_role_lookup"]
    by_id = {item["id"]: item for item in registry.get("types", [])}
    return {key: by_id[ident] for key, ident in types._type_lookup(registry).items()}


def presentation(row, lookup):
    value = explicit(row) or ("optional" if is_optional(row) else "main")
    key = types.type_key(value)
    definition = lookup.get(key, {})
    if definition.get("seeded"):
        key = types.type_key(definition.get("value") or definition["id"])
    label = definition.get("name") or value
    default = key not in {"main", "misc"}
    return key, label, definition.get("show_in_recipe", default), definition.get("show_in_pdf", default)


def _words(value):
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())


def _plural(word):
    if word in {"tomato", "potato"} or word.endswith(("ch", "sh", "x")):
        return word + "es"
    if re.search(r"[^aeiou]y$", word):
        return word[:-1] + "ies"
    return word + "s" if word.isalpha() and not word.endswith("s") else word


def buy_as_label(row):
    buy = str(row.get("purchasable_item") or "").strip() or str(row.get("buy_as") or "").strip()
    name = _words(row.get("ingredient"))
    if not name or not buy:
        return buy
    target = _words(buy).split()
    # Compare the whole phrase. Product forms and differing sizes matter.
    for candidate in {name, _words(row.get("size") or row.get("ingredient_size")) + " " + name}:
        words = candidate.split()
        if words[:-1] == target[:-1] and (words[-1] == target[-1] or
                _plural(words[-1]) == target[-1] or _plural(target[-1]) == words[-1]):
            return ""
    return buy


def pdf_display(recipe):
    """Only changes to printed labels on used roles affect the PDF fingerprint."""
    from .recipe_print_data import role_cache
    if not recipe.get("ingredients"):
        return {}
    user = types.master_data.scoped_recipe_user_id()
    cache = role_cache.get()
    if cache is None:
        cache = {}
    if user not in cache:
        cache[user] = definitions(types.ingredient_type_registry_payload())
    lookup = cache[user]
    changes = {}
    seeds = dict(types.INGREDIENT_TYPE_SEEDS)
    for _, _, row in occurrences(recipe):
        key, label, _, visible = presentation(row, lookup)
        # Previous layout hid Main and showed every other nonempty label.
        if visible != (key != "main") or (visible and label != explicit(row) and
                                          label != seeds.get(key)):
            changes[key] = label if visible else False
        buy = row.get("purchasable_item") or row.get("buy_as")
        if buy and _words(buy) != _words(row.get("ingredient")) and not buy_as_label(row):
            changes["__buy_as__"] = True
    return changes


def classify(row, lookup, alternative=False):
    """Never assume ambiguous or optional components are ordinary required items."""
    values = {types.type_key(row.get(k)) for k in FIELDS if types.clean_type_name(row.get(k))}
    ids = {lookup.get(k, {}).get("id", k) for k in values}
    role = next(iter(ids), "")
    if len(ids) > 1 or (is_optional(row) and role and role != "optional"):
        return "conflict", "Type fields or optional status disagree."
    if role and role != "misc":
        if any(k not in lookup for k in values):
            return "review", "Unregistered type. Check the original wording."
        return None, ""
    if (is_optional(row) or alternative or row.get("option_type") == "substitution" or
            any(row.get(k) for k in SUBSTITUTION_FIELDS)):
        return "review", "Check the role of this optional or alternative item."
    if not _words(row.get("ingredient") or row.get("name")):
        return "review", "Ingredient name is missing."
    evidence = " ".join(_words(row.get(k)) for k in
                        ("ingredient", "preparation", "notes", "original_text", "original_recipe_text"))
    if re.search(r"\b(optional|garnish(?:ing)?|topping|substitut\w*|alternative|for (?:the )?sauce|if desired)\b", evidence):
        return "review", "The wording suggests a special use."
    return "safe", "Required ingredient with a missing or miscellaneous type."


def normalize_import_types(recipe):
    """Run only on newly extracted recipes. Keep unfamiliar source roles for review."""
    for _, row, _ in occurrences(recipe):
        value = explicit(row)
        if not value:
            value = "optional" if is_optional(row) else "main"
        row["section"] = value
        if types.type_key(value) == "optional":
            row["optional"] = True
