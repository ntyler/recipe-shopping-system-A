"""Resolve cart lines against the selected recipe components, never a product search."""
from collections import defaultdict
from functools import lru_cache

from .ingredient_option_service import shopping_item_name
from .purchase_mapping_service import normalize_item_key as key
from .recipe_extract_service import normalize_ingredient_for_shopping_list
from .shopping_totals import identity


def capture(recipe, components):
    """Keep a shopping-only fallback for the resolved option, including repeated rows."""
    fields = ("ingredient", "recipe_ingredient_id", "ingredient_id", "master_ingredient_id",
              "requirement_id", "option_id", "alternative_id", "quantity", "unit",
              "base_quantity", "base_unit", "size", "preparation", "package_size",
              "purchasable_item", "buy_as")
    return dict(recipe_id=recipe.get("recipe_id") or recipe.get("recipe_uuid"),
                recipe_title=recipe.get("recipe_title"), servings=recipe.get("servings"),
                scaling=recipe.get("scaling") or {},
                ingredients=[{k: item[k] for k in fields if k in item}
                             for item in components if isinstance(item, dict) and item.get("ingredient")])


@lru_cache(maxsize=4096)
def shopping_key(name):
    return key(normalize_ingredient_for_shopping_list(name))


def fallback(meta):
    """Only used for registered, active recipes with no retrievable output."""
    snapshot = meta.get("shopping_source")
    if snapshot and snapshot.get("ingredients"):
        return snapshot
    # Old indexes may include all alternatives. Require the actual cart name
    # and an unambiguous detail, not just a saved title or a purchase group.
    names = {key(n): n for n in meta.get("ingredients", []) if isinstance(n, str) and n.strip()}
    by_name = defaultdict(list)
    for detail in meta.get("ingredient_details", []):
        if not isinstance(detail, dict):
            continue
        name = str(detail.get("normalized_name") or "").strip()
        if not name:
            continue
        match = key(name) if key(name) in names else shopping_key(name)
        if match in names:
            by_name[match].append(dict(detail, ingredient=name))
    # An active legacy recipe can have a recorded shopping line but no
    # measurement. Restore its origin separately, without inventing an amount.
    rows = [by_name[k][0] if len(by_name[k]) == 1 else dict(ingredient=name)
            for k, name in names.items()]
    if rows:
        return dict(ingredients=rows, recipe_title=meta.get("name"), servings=meta.get("base_servings"))


def resolver(meta, requested):
    """Return a single native list key, preserving the measured ingredient on the source."""
    declared = {key(n) for n in meta.get("ingredients", []) if isinstance(n, str)}
    declared_ids = {identity(n) for n in declared}
    previous = defaultdict(set)
    for part in (meta.get("shopping_source") or {}).get("ingredients", []):
        if part.get("recipe_ingredient_id"):
            previous[_row_id(part)].add(shopping_item_name(part))

    def resolve(part):
        name = part["ingredient"]
        if identity(name) in requested:
            return None
        # Re-run the same normalization used at insertion. Never use an
        # inferred buy-as mapping (e.g. juice -> lemons) as link evidence.
        shopping = shopping_item_name(part)
        candidates = [shopping, shopping_key(shopping)]
        if part.get("recipe_ingredient_id"):
            for old in previous.get(_row_id(part), ()):
                candidates.extend((old, shopping_key(old)))
        matches = {key(n) for n in candidates if identity(n) in declared_ids and identity(n) in requested}
        if not matches and key(shopping) in declared and identity(shopping_key(shopping)) in requested:
            return shopping_key(shopping)
        if matches and len({identity(n) for n in matches}) == 1:
            return next((n for n in sorted(matches) if n in declared), sorted(matches)[0])
        if not matches:
            # Some old lists included a preparation/size in the original line.
            form = " ".join(str(part[k]).strip() for k in ("size", "preparation", "ingredient") if part.get(k))
            if identity(form) in requested and identity(name) in declared_ids:
                return key(form)
        return None

    return resolve


def _row_id(part):
    return tuple(str(part.get(k) or "") for k in (
        "recipe_ingredient_id", "requirement_id", "option_id", "alternative_id"))
