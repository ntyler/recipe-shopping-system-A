"""Resolve cart lines against the selected recipe components, never a product search."""
from collections import defaultdict
from functools import lru_cache
import re

from .ingredient_option_service import requirement_id, shopping_item_name, truthy
from .purchase_mapping_service import normalize_item_key as key
from .recipe_extract_service import normalize_ingredient_for_shopping_list
from .shopping_totals import identity


# Some legacy rows have an explicit grocery count in the original line
# but no unit. Never treat a bare number on a bulk ingredient as a count.
_PIECES = re.compile(
    r"(?:(?:fresh|whole|ripe|large|medium|small|green|red|yellow|white|black|sweet) )*"
    r"(?:eggs?|onions?|tomato(?:es)?|carrots?|potato(?:es)?|limes?|lemons?|"
    r"olives?|saltine crackers?|lettuce (?:leaf|leaves)|corn on the cob|scallions?|"
    r"(?:bell|ají amarillo) peppers?|(?:hen|chicken) thighs?|bay (?:leaf|leaves)|"
    r"whole red snapper|red snapper|peruvian chorizo|plantains?|hot dogs?|cinnamon sticks?|tea bags?)"
)


def counted_line(item):
    """Require an explicit numeric count followed directly by the selected item."""
    if any(item.get(k) for k in ("unit", "base_unit", "unit_raw", "unit_id", "unit_custom",
                                 "unit_review_required", "unit_review_value", "package_size")):
        return False
    text = key(str(item.get("original_text") or "").partition(",")[0])
    amount, _, name = text.partition(" ")
    if not re.fullmatch(r"\d+(?:[./]\d+)?", amount) or not _PIECES.fullmatch(name):
        return False
    return (amount == str(item.get("quantity") or "").strip() and
            name in {key(item.get("ingredient")), key(shopping_item_name(item))})


def capture(recipe, components):
    """Keep a shopping-only fallback for the resolved option, including repeated rows."""
    fields = ("ingredient", "recipe_ingredient_id", "ingredient_id", "master_ingredient_id",
              "requirement_id", "option_id", "alternative_id", "quantity", "unit",
              "base_quantity", "base_unit", "size", "preparation", "package_size",
              "purchasable_item", "buy_as")
    # A substitute may carry a legacy optional flag even when the original
    # ingredient is required. Only retain optional status on the original row.
    optional = {(r.get("recipe_ingredient_id"), key(r.get("ingredient"))): requirement_id(r, i)
                for i, r in enumerate(recipe.get("ingredients") or []) if isinstance(r, dict)
                and (truthy(r.get("optional")) or key(r.get("section")) == "optional")}

    def snapshot(item):
        part = {k: item[k] for k in fields if k in item}
        original = optional.get((item.get("recipe_ingredient_id"), key(item.get("ingredient"))))
        if original and not item.get("alternative_id") and (truthy(item.get("optional")) or key(item.get("section")) == "optional"):
            part.update(optional=True, recipe_ingredient_id=original)
        return part

    return dict(recipe_id=recipe.get("recipe_id") or recipe.get("recipe_uuid"),
                recipe_title=recipe.get("recipe_title"), servings=recipe.get("servings"),
                scaling=recipe.get("scaling") or {},
                ingredients=[snapshot(item)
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


def resolver(meta, requested, cart_names=()):
    """Resolve a native list key and report whether it required recovery."""
    declared = {key(n) for n in meta.get("ingredients", []) if isinstance(n, str)}
    declared_ids = {identity(n) for n in declared}
    previous = defaultdict(list)
    for part in (meta.get("shopping_source") or {}).get("ingredients", []):
        if part.get("recipe_ingredient_id"):
            previous[_row_id(part)].append(part)

    def resolve(part):
        name = part["ingredient"]
        shopping = shopping_item_name(part)
        saved = previous.get(_row_id(part), ()) if part.get("recipe_ingredient_id") else ()
        # A synced cart persists the selected row and its explicit buy-as name.
        # Use that binding directly while both sides still agree. A standalone
        # exact-name line retains the same precedence as on legacy carts.
        if (len(saved) == 1 and identity(shopping) != identity(name)
                and key(shopping) in declared and identity(shopping) in requested
                and (identity(name) not in requested or identity(name) in cart_names)
                and _binding(saved[0]) == _binding(part)):
            return key(shopping), False
        restored = recover(name, shopping, part, saved)
        return (restored, True) if restored else (key(name), False)

    def recover(name, shopping, part, saved):
        if identity(name) in requested:
            # Milk and whole milk can both be required on one list. When
            # both are selected shopping names, send this amount only to
            # the form selected by this recipe. An orphan alone is not proof.
            if (identity(name) in cart_names and identity(shopping) != identity(name)
                    and identity(shopping) in declared_ids and identity(shopping) in requested):
                return shopping_key(shopping)
            return None
        # Re-run the same normalization used at insertion. Never use an
        # inferred buy-as mapping (e.g. juice -> lemons) as link evidence.
        candidates = [shopping, shopping_key(shopping)]
        for row in saved:
            old = shopping_item_name(row)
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


def _binding(part):
    master = part.get("ingredient_id") or part.get("master_ingredient_id")
    return str(master or ""), key(part.get("ingredient")), key(shopping_item_name(part))


def _row_id(part):
    return tuple(str(part.get(k) or "") for k in (
        "recipe_ingredient_id", "requirement_id", "option_id", "alternative_id"))
