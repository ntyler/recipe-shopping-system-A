"""Compatibility helpers for recipe ingredient requirements and grouped options.

The persisted recipe format continues to use the existing ingredient row plus
its flat ``substitutions`` collection.  These helpers expose that data as
requirements/options without introducing a second ingredient store.
"""

from __future__ import annotations

import hashlib
import re
from copy import deepcopy


OPTION_TYPES = {"original", "recipe_choice", "substitution", "custom"}
SUBSTITUTION_FIELDS = ("substitutions", "substitution_options", "substitutionOptions",
                       "alternatives", "alternative_options", "alternativeOptions")
CANONICAL_INGREDIENT_OPTION_ALIASES = {
    "recipe_ingredient_id": ("recipeIngredientId", "ingredient_requirement_id", "ingredientRequirementId"),
    "row_id": ("rowId",),
    "source_text": ("sourceText",),
    "original_text": ("originalText",),
    "default_option_id": (
        "defaultOptionId",
        "selected_option_id",
        "selectedOptionId",
        "preferred_option_id",
        "preferredOptionId",
    ),
    "original_option_id": ("originalOptionId",),
    "original_option_label": ("originalOptionLabel",),
    "original_is_default": ("originalIsDefault",),
    "selection_required": ("selectionRequired", "required_selection", "requiredSelection"),
    "alternative_id": ("alternativeId", "group_id", "groupId", "substitution_group_id", "substitutionGroupId"),
    "substitution_id": ("substitutionId",),
    "option_id": ("optionId",),
    "alternative_order": ("alternativeOrder", "option_order", "optionOrder", "sort_order", "sortOrder"),
    "alternative_component_order": (
        "alternativeComponentOrder",
        "component_order",
        "componentOrder",
    ),
    "alternative_label": ("alternativeLabel", "option_label", "optionLabel"),
    "option_type": ("optionType",),
    "recipe_authored": ("recipeAuthored",),
    "is_default": ("isDefault",),
    "preferred": ("selected", "is_selected", "isSelected"),
    "purchasable_item": ("purchasableItem", "buy_as", "buyAs"),
    "store_section": ("storeSection",),
    "ingredient_image_url": ("ingredientImageUrl", "image_url", "imageUrl"),
    "section": ("ingredientType",),
}
GROUP_ONLY_ITEM_FIELDS = {
    "choice_label_mode",
    "substitutions",
    "substitution_options",
    "substitutionOptions",
    "alternatives",
    "alternative_options",
    "alternativeOptions",
    "ingredient_requirement_id",
    "ingredientRequirementId",
    "default_option_id",
    "defaultOptionId",
    "selected_option_id",
    "selectedOptionId",
    "preferred_option_id",
    "preferredOptionId",
    "original_option_id",
    "originalOptionId",
    "original_option_label",
    "originalOptionLabel",
    "original_is_default",
    "originalIsDefault",
    "selection_required",
    "selectionRequired",
    "required_selection",
    "requiredSelection",
    "alternative_id",
    "alternativeId",
    "group_id",
    "groupId",
    "substitution_group_id",
    "substitutionGroupId",
    "alternative_order",
    "alternativeOrder",
    "alternative_component_order",
    "alternativeComponentOrder",
    "alternative_label",
    "alternativeLabel",
    "option_type",
    "optionType",
    "recipe_authored",
    "recipeAuthored",
    "is_default",
    "isDefault",
    "preferred",
    "selected",
    "is_selected",
    "isSelected",
}


class IngredientOptionSelectionRequired(ValueError):
    def __init__(self, requirements):
        self.requirements = requirements
        count = len(requirements)
        super().__init__(
            f"Choose an ingredient option for {count} requirement"
            f"{'' if count == 1 else 's'} before adding this recipe to the shopping list."
        )


def clean_text(value):
    return re.sub(r"\s+", " ", str(value or "").strip())


def truthy(value):
    if isinstance(value, bool):
        return value
    return clean_text(value).lower() in {"1", "true", "yes", "y", "on"}


def canonical_ingredient_option_aliases(item):
    """Mirror supported legacy/camel fields without deleting their source keys."""
    if not isinstance(item, dict):
        return item
    normalized = deepcopy(item)
    for canonical, aliases in CANONICAL_INGREDIENT_OPTION_ALIASES.items():
        current = normalized.get(canonical)
        if current is not None and (not isinstance(current, str) or current.strip()):
            continue
        for alias in aliases:
            if alias not in normalized:
                continue
            value = normalized.get(alias)
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            normalized[canonical] = deepcopy(value)
            break
    return normalized


def usable_substitution_value(value):
    if isinstance(value, list):
        return any(usable_substitution_value(entry) for entry in value)
    if isinstance(value, dict):
        component_values = (
            value.get("ingredients"),
            value.get("components"),
            value.get("replacements"),
        )
        return any(usable_substitution_value(entry) for entry in component_values) or bool(
            ingredient_name(value)
        )
    return bool(clean_text(value))


def ingredient_name(item):
    if not isinstance(item, dict):
        return clean_text(item)
    # Reading the canonical name requires no deep copy of the entire recipe tree.
    if item.get("ingredient"):
        return clean_text(item["ingredient"])
    item = canonical_ingredient_option_aliases(item)
    return clean_text(
        item.get("ingredient")
        or item.get("name")
        or item.get("purchasable_item")
        or item.get("buy_as")
        or item.get("original_text")
    )


def shopping_item_name(item):
    if not isinstance(item, dict):
        return clean_text(item)
    item = canonical_ingredient_option_aliases(item)
    return clean_text(
        item.get("purchasable_item")
        or item.get("buy_as")
        or item.get("ingredient")
        or item.get("name")
        or item.get("original_text")
    )


def stable_identifier(prefix, *values):
    payload = "|".join(clean_text(value).lower() for value in values)
    digest = hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]
    return f"{prefix}-{digest}"


def requirement_id(item, index=0):
    item = canonical_ingredient_option_aliases(item) if isinstance(item, dict) else {}
    return _canonical_requirement_id(item, index)


def _canonical_requirement_id(item, index):
    return clean_text(
        item.get("ingredient_requirement_id")
        or item.get("recipe_ingredient_id")
        or item.get("row_id")
        or item.get("id")
    ) or stable_identifier(
        "requirement",
        index,
        item.get("original_text"),
        item.get("ingredient"),
        item.get("quantity"),
        item.get("unit"),
    )


def original_option_id(item, index=0):
    return f"original:{requirement_id(item, index)}"


def substitution_rows(item):
    item = canonical_ingredient_option_aliases(item) if isinstance(item, dict) else {}
    return _substitution_rows(item)


def _substitution_rows(item):
    value = next((
        candidate
        for candidate in (item.get(field) for field in SUBSTITUTION_FIELDS)
        if usable_substitution_value(candidate)
    ), [])
    if isinstance(value, str):
        value = [part for part in re.split(r"[\r\n;]+", value) if clean_text(part)]
    if not isinstance(value, list):
        value = [value] if value else []

    rows = []
    for alternative_index, option in enumerate(value):
        if not isinstance(option, dict):
            name = clean_text(option)
            if name:
                rows.append({
                    "ingredient": name,
                    "_legacy_index": alternative_index,
                    "_legacy_present_fields": ["ingredient"],
                    "_legacy_was_nested": False,
                })
            continue

        option = canonical_ingredient_option_aliases(option)
        components = next(
            (
                option.get(field)
                for field in ("ingredients", "components", "replacements")
                if isinstance(option.get(field), list)
                and usable_substitution_value(option.get(field))
            ),
            None,
        )
        if components is None:
            rows.append({
                **option,
                "_legacy_index": alternative_index,
                "_legacy_present_fields": sorted(str(key) for key in option),
                "_legacy_was_nested": False,
            })
            continue

        shared = {
            key: value
            for key, value in option.items()
            if key not in {"ingredients", "components", "replacements"}
        }
        group_id = clean_text(
            option.get("alternative_id")
            or option.get("group_id")
            or option.get("id")
            or option.get("substitution_id")
            or option.get("option_id")
        )
        for component_index, component in enumerate(components):
            component = component if isinstance(component, dict) else {"ingredient": component}
            component = canonical_ingredient_option_aliases(component)
            row = {
                **shared,
                **component,
                "_legacy_index": alternative_index,
                # Preserve the pre-migration generated ID for ordinary flat
                # and one-component alternatives.  Only a genuinely grouped
                # nested alternative needs an ID shared independently of each
                # component name.
                "_legacy_group_size": len(components),
                "_legacy_present_fields": sorted({
                    *(str(key) for key in shared),
                    *(str(key) for key in component),
                }),
                "_legacy_was_nested": True,
                "alternative_component_order": component.get(
                    "alternative_component_order",
                    component_index,
                ),
            }
            if group_id:
                row["alternative_id"] = clean_text(
                    component.get("alternative_id") or group_id
                )
            rows.append(row)
    return [row for row in rows if ingredient_name(row)]


def alternative_option_type(rows):
    explicit = clean_text(
        next(
            (
                row.get("option_type")
                for row in rows
                if clean_text(row.get("option_type")) in OPTION_TYPES
            ),
            "",
        )
    )
    if explicit:
        return explicit
    if any(truthy(row.get("recipe_authored")) for row in rows):
        return "recipe_choice"
    if rows and all(not truthy(row.get("inferred", True)) for row in rows):
        return "recipe_choice"
    group_id = clean_text(rows[0].get("alternative_id") if rows else "")
    if group_id.startswith("inline-form-"):
        return "recipe_choice"
    return "substitution"


def grouped_substitution_rows(item, index=0):
    item = canonical_ingredient_option_aliases(item) if isinstance(item, dict) else {}
    return _grouped_substitution_rows(item, _canonical_requirement_id(item, index))


def _grouped_substitution_rows(item, parent_id):
    groups = []
    by_id = {}

    for row_index, source_row in enumerate(_substitution_rows(item)):
        row = deepcopy(source_row)
        group_id = clean_text(
            row.get("alternative_id")
            or row.get("group_id")
            or row.get("substitution_group_id")
            or row.get("substitution_id")
            or row.get("option_id")
            or row.get("id")
        )
        if not group_id:
            identity_values = [
                parent_id,
                row.get("_legacy_index", row_index),
            ]
            legacy_group_size = row.get("_legacy_group_size")
            if not isinstance(legacy_group_size, (int, float)) or legacy_group_size <= 1:
                identity_values.append(ingredient_name(row))
            group_id = stable_identifier("alternative", *identity_values)
        group = by_id.get(group_id)
        if group is None:
            group = {
                "id": group_id,
                "rows": [],
                "first_index": row_index,
                "sort_order": row.get("alternative_order", row_index),
            }
            by_id[group_id] = group
            groups.append(group)
        row["alternative_id"] = group_id
        row.pop("_legacy_index", None)
        row.pop("_legacy_group_size", None)
        group["rows"].append(row)

    def numeric_order(value, fallback):
        try:
            return float(value)
        except (TypeError, ValueError):
            return fallback

    groups.sort(
        key=lambda group: (
            numeric_order(group.get("sort_order"), group["first_index"]),
            group["first_index"],
        )
    )
    for group_index, group in enumerate(groups):
        indexed_rows = list(enumerate(group["rows"]))
        indexed_rows.sort(
            key=lambda pair: numeric_order(
                pair[1].get("alternative_component_order"),
                pair[0],
            )
        )
        group["rows"] = [row for _, row in indexed_rows]
        group["option_type"] = alternative_option_type(group["rows"])
        group["is_default"] = bool(
            clean_text(item.get("default_option_id")) == group["id"]
            or any(
                truthy(row.get("is_default")) or truthy(row.get("preferred"))
                for row in group["rows"]
            )
        )
        group["label"] = clean_text(
            next(
                (
                    row.get("alternative_label")
                    for row in group["rows"]
                    if clean_text(row.get("alternative_label"))
                ),
                "",
            )
        ) or " + ".join(ingredient_name(row) for row in group["rows"])
    return groups


def selected_option(group, selection=None):
    """Honor an explicit selection, falling back to the authored default."""
    bundles = group["options"]
    for key in (selection, group.get("selected_option_id"), group.get("default_option_id")):
        if key:
            for bundle in bundles:
                if bundle.get("id") == key:
                    return bundle
    return next((bundle for bundle in bundles if bundle.get("is_default")), bundles[0])


def option_item(item, *, nested=False):
    result = {
        key: deepcopy(value)
        for key, value in (item if isinstance(item, dict) else {"ingredient": item}).items()
        if key not in {
            "_legacy_index",
            "_legacy_group_size",
            "_legacy_present_fields",
            "_legacy_was_nested",
        }
        and key not in GROUP_ONLY_ITEM_FIELDS
    }
    if nested and isinstance(item, dict) and any(item.get(k) for k in SUBSTITUTION_FIELDS):
        # A component can itself be a requirement. Keep its children when stripping
        # the outer bundle metadata, without treating the heading as label evidence.
        result["ingredient_groups"] = [ingredient_requirement(item)]
        result["is_choice_container"] = True
    return result


def ingredient_requirement(item, index=0):
    item = item if isinstance(item, dict) else {"ingredient": item}
    item = canonical_ingredient_option_aliases(item)
    # All three lookups read the same detached, alias-normalized row.
    req_id = _canonical_requirement_id(item, index)
    original_id = f"original:{req_id}"
    groups = _grouped_substitution_rows(item, req_id)
    explicit_original_group = next(
        (group for group in groups if group["option_type"] == "original"),
        None,
    )
    default_option_id = clean_text(item.get("default_option_id"))
    if not default_option_id:
        default_group = next((group for group in groups if group["is_default"]), None)
        default_option_id = default_group["id"] if default_group else ""
    if truthy(item.get("original_is_default")):
        default_option_id = (
            explicit_original_group["id"]
            if explicit_original_group
            else original_id
        )
    elif (
        explicit_original_group
        and (not default_option_id or default_option_id == original_id)
    ):
        default_option_id = explicit_original_group["id"]

    original_label = clean_text(item.get("original_option_label")) or "Original"
    options = []
    # A normal legacy ingredient row is itself the original option.  A grouped
    # requirement can instead persist an explicit ``option_type=original``
    # substitution group.  That shape supports default options made from two or
    # more ingredients while keeping the top-level row as a non-purchasable
    # summary/container.
    if not explicit_original_group:
        options.append({
            "id": original_id,
            "label": original_label,
            "option_type": "original",
            "is_default": default_option_id == original_id,
            "sort_order": 0,
            "items": [option_item(item)],
        })
    for group in groups:
        options.append({
            "id": group["id"],
            "label": group["label"],
            "option_type": group["option_type"],
            "is_default": default_option_id == group["id"],
            "sort_order": group["sort_order"],
            "items": [option_item(row, nested=True) for row in group["rows"]],
        })

    return {
        "id": req_id,
        "label": clean_text(item.get("requirement_label") or ingredient_name(item)),
        "requirement_label": clean_text(item.get("requirement_label")),
        "choice_label_mode": clean_text(item.get("choice_label_mode")),
        "source_text": clean_text(item.get("source_text") or item.get("original_text")),
        "default_option_id": default_option_id or None,
        "selection_required": (
            truthy(item.get("selection_required"))
            if "selection_required" in item
            else len(options) > 1
        ),
        "sort_order": index,
        "options": options,
    }


def ingredient_requirements(recipe_or_ingredients):
    if isinstance(recipe_or_ingredients, dict):
        ingredients = recipe_or_ingredients.get("ingredients", [])
    else:
        ingredients = recipe_or_ingredients
    if not isinstance(ingredients, list):
        return []
    return [
        ingredient_requirement(item, index)
        for index, item in enumerate(ingredients)
        if ingredient_name(item)
    ]


def public_requirement(requirement):
    return {
        "id": requirement["id"],
        "label": requirement["label"],
        "source_text": requirement["source_text"],
        "default_option_id": requirement["default_option_id"],
        "selection_required": requirement["selection_required"],
        "options": [
            {
                "id": option["id"],
                "label": option["label"],
                "option_type": option["option_type"],
                "is_default": option["is_default"],
                "items": [
                    {
                        "ingredient": ingredient_name(item),
                        "quantity": clean_text(item.get("quantity")),
                        "unit": clean_text(item.get("unit")),
                        "preparation": clean_text(item.get("preparation")),
                    }
                    for item in option["items"]
                ],
            }
            for option in requirement["options"]
        ],
    }


def normalize_selection_map(value):
    if not isinstance(value, dict):
        return {}
    return {
        clean_text(requirement_id): clean_text(option_id)
        for requirement_id, option_id in value.items()
        if clean_text(requirement_id) and clean_text(option_id)
    }


def optional_shopping_line(requirement, option):
    """Only a standalone original may be skipped. Legacy alternatives also carry optional flags."""
    if option["id"] != "original:" + requirement["id"] or len(option["items"]) != 1:
        return False
    item = option["items"][0]
    return truthy(item.get("optional")) or clean_text(item.get("section")).casefold() == "optional"


def _hidden_component_warning(option, items):
    """Catch a single-food label left behind when another food joined a bundle."""
    if len(items) < 2:
        return ""

    def key(value):
        return " ".join(clean_text(value).casefold().split())

    label = key(option.get("label"))
    if not label:
        return ""
    # Every component is purchased together, even if a substitute is marked
    # optional. Never infer that an ingredient should be discarded from that flag.
    for item in items:
        name = key(ingredient_name(item))
        preparation = key(item.get("preparation"))
        if not name or label not in {name, f"{preparation} {name}", f"{name}, {preparation}"}:
            continue
        extras = []
        for other in items:
            food = ingredient_name(other)
            if not food or key(food) == name:
                continue
            detail = ", ".join(filter(None, (amount_label(other), clean_text(other.get("preparation")))))
            extras.append(f"{food} ({detail})" if detail else food)
        if extras:
            return f'The "{option["label"]}" option also adds {" + ".join(extras)}.'
    return ""


def choice_amount_warning(requirements, selections=None, *, include=None):
    return choice_component_warning(requirements, selections, include=include, require_amounts=True)


def choice_component_warning(requirements, selections=None, *, include=None, require_amounts=False):
    """Check the foods and quantities a shopper gets from each chosen option.

    With no selection map, report all options for the editor. A background
    refresh can retain incomplete amounts for review, unlike a new purchase.
    """
    missing = []
    hidden = []
    for group in requirements:
        options = group["options"]
        if selections is not None:
            requested = selections.get(group["id"])
            selected = next((o["id"] for o in options if o["id"] == requested), group.get("default_option_id"))
            if not selected and not group.get("selection_required") and options:
                selected = options[0]["id"]
        for option in options:
            if selections is not None and option["id"] != selected:
                continue
            if len(options) == 1 and len(option["items"]) == 1 and option["option_type"] == "original":
                continue
            items = option["items"]
            if include is not None:
                items = [item for item in items if include(item)]
            warning = _hidden_component_warning(option, items)
            if warning and warning not in hidden:
                hidden.append(warning)
            if not require_amounts:
                continue
            for item in items:
                if clean_text(item.get("quantity")) or clean_text(item.get("base_quantity")):
                    continue
                # An explicit cooking instruction is different from a lost measure.
                if any(re.search(r"\b(?:to taste|as needed|as required)\b", clean_text(item.get(field)), re.I)
                       for field in ("unit", "preparation", "notes", "original_text")):
                    continue
                name = ingredient_name(item)
                if name and name not in missing:
                    missing.append(name)
    if missing:
        return ("Enter a quantity for " + ", ".join(missing) + " in Ingredient Choices "
                "or remove the ingredient from that option. Each ingredient needs its own amount.")
    if hidden:
        return (" ".join(hidden) + " In Ingredient Choices, remove unwanted ingredients or "
                "rename each bundle to show what it includes.")
    return ""


def resolve_ingredient_requirements(
    recipe_or_ingredients,
    selections=None,
    *,
    require_all=False,
    for_shopping=False,
):
    groups = ingredient_requirements(recipe_or_ingredients)
    result = resolve_prepared_requirements(groups, selections, require_all=require_all)
    if for_shopping:
        problem = choice_amount_warning(groups, result["selected_options"])
        if problem:
            raise ValueError(problem)
    return result


def resolve_prepared_requirements(requirements, selections=None, *, require_all=False):
    """Resolve choices when the caller also needs the grouped requirements."""
    selections = normalize_selection_map(selections)
    selected_items = []
    selected_options = {}
    unresolved = []

    for requirement in requirements:
        option_id = selections.get(requirement["id"]) or requirement["default_option_id"]
        if not requirement["selection_required"]:
            option_id = option_id or requirement["options"][0]["id"]
        option = next(
            (candidate for candidate in requirement["options"] if candidate["id"] == option_id),
            None,
        )
        if option is None:
            unresolved.append(public_requirement(requirement))
            continue
        selected_options[requirement["id"]] = option["id"]
        selected_items.extend(deepcopy(option["items"]))

    if require_all and unresolved:
        raise IngredientOptionSelectionRequired(unresolved)

    return {
        "items": selected_items,
        "selected_options": selected_options,
        "unresolved_requirements": unresolved,
        "selection_needed": bool(unresolved),
    }


def migrate_ingredient_requirement(item, index=0):
    """Add stable group metadata while keeping the existing flat row shape."""
    if not isinstance(item, dict):
        return item

    migrated = canonical_ingredient_option_aliases(item)
    req_id = _canonical_requirement_id(migrated, index)
    migrated["recipe_ingredient_id"] = clean_text(
        migrated.get("recipe_ingredient_id")
    ) or req_id
    migrated["source_text"] = clean_text(
        migrated.get("source_text") or migrated.get("original_text")
    )
    groups = _grouped_substitution_rows(migrated, req_id)
    flat_rows = []
    for group_index, group in enumerate(groups):
        for component_index, row in enumerate(group["rows"]):
            row = deepcopy(row)
            row.update({
                "alternative_id": group["id"],
                "alternative_order": group.get("sort_order", group_index),
                "alternative_component_order": component_index,
                "alternative_label": clean_text(
                    row.get("alternative_label") or group["label"]
                ),
                "option_type": clean_text(
                    row.get("option_type") or group["option_type"]
                ),
                "recipe_authored": (
                    truthy(row.get("recipe_authored"))
                    or group["option_type"] == "recipe_choice"
                ),
                "is_default": group["is_default"],
            })
            if group["is_default"]:
                row["preferred"] = True
            flat_rows.append(row)
    migrated["substitutions"] = flat_rows
    explicit_original_group = next(
        (group for group in groups if group["option_type"] == "original"),
        None,
    )
    migrated["selection_required"] = (
        truthy(migrated.get("selection_required"))
        if "selection_required" in migrated
        else len(groups) > 1
        if explicit_original_group
        else bool(flat_rows)
    )
    default_option_id = clean_text(migrated.get("default_option_id"))
    if truthy(migrated.get("original_is_default")):
        default_option_id = (
            explicit_original_group["id"]
            if explicit_original_group
            else original_option_id(migrated, index)
        )
    elif (
        explicit_original_group
        and (
            not default_option_id
            or default_option_id == original_option_id(migrated, index)
        )
    ):
        default_option_id = explicit_original_group["id"]
    elif not default_option_id:
        default_group = next((group for group in groups if group["is_default"]), None)
        default_option_id = (
            default_group["id"]
            if default_group
            else explicit_original_group["id"]
            if explicit_original_group
            else ""
        )
    migrated["default_option_id"] = default_option_id
    # The requirement's selected default is authoritative. Older editors can
    # leave preferred/is_default flags on a previously selected bundle; do not
    # persist several defaults when a user changes the selection.
    valid_option_ids = {group["id"] for group in groups}
    if not explicit_original_group:
        valid_option_ids.add(original_option_id(migrated, index))
    if default_option_id in valid_option_ids:
        for row in flat_rows:
            is_default = row.get("alternative_id") == default_option_id
            row["is_default"] = is_default
            row["preferred"] = is_default
    return migrated


def migrate_recipe_ingredient_options(recipe_data):
    if not isinstance(recipe_data, dict):
        return recipe_data
    migrated = deepcopy(recipe_data)
    ingredients = migrated.get("ingredients")
    if isinstance(ingredients, list):
        migrated["ingredients"] = [
            migrate_ingredient_requirement(item, index)
            for index, item in enumerate(ingredients)
        ]
    return migrated


def amount_label(item):
    item = item if isinstance(item, dict) else {}
    quantity = clean_text(item.get("quantity"))
    unit = clean_text(item.get("unit"))
    return " ".join(part for part in (quantity, unit) if part)


def option_item_label(item):
    amount = amount_label(item)
    name = ingredient_name(item)
    preparation = clean_text(item.get("preparation"))
    value = " ".join(part for part in (amount, name) if part)
    if preparation:
        value = f"{value}, {preparation}" if value else preparation
    return value


def pdf_requirement_rows(item, index=0):
    requirement = ingredient_requirement(item, index)
    options = requirement["options"]
    original = options[0]
    original_item = original["items"][0]
    alternatives = options[1:]
    if not alternatives:
        return [{
            "kind": "ingredient",
            "amount": amount_label(original_item),
            "ingredient": ingredient_name(original_item),
            "preparation": clean_text(original_item.get("preparation")),
        }]

    recipe_choices = all(option["option_type"] == "recipe_choice" for option in alternatives)
    same_ingredient = all(
        len(option["items"]) == 1
        and ingredient_name(option["items"][0]).lower() == ingredient_name(original_item).lower()
        for option in alternatives
    )
    if recipe_choices and same_ingredient:
        preparations = [
            clean_text(original_item.get("preparation")),
            *[
                clean_text(option["items"][0].get("preparation"))
                for option in alternatives
            ],
        ]
        preparations = [value for value in preparations if value]
        if preparations:
            return [{
                "kind": "ingredient",
                "amount": amount_label(original_item),
                "ingredient": ingredient_name(original_item),
                "preparation": " or ".join(preparations),
            }]

    rows = [{
        "kind": "ingredient",
        "amount": amount_label(original_item),
        "ingredient": ingredient_name(original_item),
        "preparation": clean_text(original_item.get("preparation")),
    }]
    for option_index, option in enumerate(alternatives):
        rows.append({
            "kind": "alternative",
            "amount": "",
            "ingredient": " + ".join(
                option_item_label(option_item)
                for option_item in option["items"]
                if option_item_label(option_item)
            ),
            "preparation": "",
            "label": "Alternative" if option_index == 0 else f"Alternative {option_index + 1}",
        })
    return rows
