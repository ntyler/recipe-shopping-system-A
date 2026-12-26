"""Read-only presentation settings for recipe views and generated PDFs."""
from .ingredient_unit_service import RECIPE_DISPLAY_DEFAULTS, _unit_key, unit_registry_payload


def _measures(value):
    if isinstance(value, list):
        for part in value:
            yield from _measures(part)
    elif isinstance(value, dict):
        for key, part in value.items():
            if key in ("unit", "base_unit") and isinstance(part, str) and part.strip():
                yield part.strip().lower()
            elif isinstance(part, (list, dict)):
                yield from _measures(part)


def display_settings(recipe, *, overrides_only=False):
    """Resolve actual labels (including aliases) without modifying ingredient records.

    Only deviations from the original display defaults affect PDF reuse.
    A change to a unit that this recipe doesn't use leaves its PDF current.
    """
    registry = unit_registry_payload()
    units = {u["name"]: u for u in registry["units"]}
    keys = set(_measures(recipe.get("ingredients")))
    if overrides_only:
        if not any(u.get("recipe_display_mode", "always") != RECIPE_DISPLAY_DEFAULTS.get(u["id"], "always")
                   for u in units.values()):
            return {}
        # Combined measurements can promote smaller units to a larger unit.
        profile = recipe.get("generated_pdf_settings") or {}
        options = profile.get("options", {}) if isinstance(profile, dict) else {}
        if isinstance(options, dict) and options.get("combine_ingredients"):
            from .recipe_preview_service import resolve_preview_recipe
            from .recipe_ingredient_totals import combined_ingredients
            try:
                resolved, _ = resolve_preview_recipe(recipe, options.get("scale", 1),
                                                     profile.get("ingredient_option_selections"), {})
                keys.update(_measures(combined_ingredients(resolved["ingredients"])))
            except (ValueError, TypeError, KeyError, AttributeError):
                # Older drafts can be missing required option selections.
                pass
    else:
        keys.update(_measures(recipe.get("combined_ingredients")))
        keys.update(_measures(recipe.get("ingredient_groups")))
    settings = {}
    for key in keys:
        unit = units.get(registry["aliases"].get(_unit_key(key)))
        if unit:
            default = RECIPE_DISPLAY_DEFAULTS.get(unit["id"], "always")
            mode = unit.get("recipe_display_mode", default)
            if not overrides_only or mode != default:
                settings[key] = {"mode": mode, "id": unit["id"]}
    return settings
