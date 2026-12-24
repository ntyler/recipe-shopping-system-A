"""Per-recipe print options. Only an explicit, authenticated save grants sharing consent."""

import hashlib
import json

from PushShoppingList.services import recipe_edit_service as edit
from PushShoppingList.services.ingredient_option_service import ingredient_requirements
from PushShoppingList.services.recipe_preview_service import RecipePreviewError, preview_options


FIELD = "generated_pdf_settings"
PERSONAL = ("print_notes", "show_favorites_rating")


def _digest(*values):
    return hashlib.sha256(json.dumps(values, sort_keys=True, default=str).encode()).hexdigest()


def _scope(recipe):
    # A recipe copied to another workspace or URL must not inherit permission.
    return _digest(edit.active_user_id(), recipe.get("source_url"))


def revision(recipe):
    # Favorite, rating and note edits can commit independently while this tab is
    # open. The editor guards draft writes separately with recipe_edit_revision.
    return _digest(_scope(recipe), recipe.get("recipe_id"), recipe.get(FIELD))


def _options(raw):
    defaults = preview_options({})
    if (not isinstance(raw, dict) or raw.keys() != defaults.keys()
            or any(type(raw[key]) is not bool for key, value in defaults.items() if isinstance(value, bool))
            or type(raw["scale"]) not in (int, float) or not 0 < raw["scale"] <= 1000
            or not all(isinstance(raw[k], str) for k in ("text_size", "nutrition_mode"))):
        raise RecipePreviewError("Choose valid PDF options.")
    return preview_options(raw)


def _selections(recipe, selections, *, strict):
    if not isinstance(selections, dict):
        raise RecipePreviewError("Choose valid ingredient options.")
    choices = {row["id"]: {opt["id"] for opt in row["options"]}
               for row in ingredient_requirements(recipe) if len(row["options"]) > 1}
    valid = {key: value for key, value in selections.items()
             if isinstance(value, str) and value in choices.get(key, ())}
    if strict and valid != selections:
        raise RecipePreviewError("Ingredient choices changed. Review the recipe and try again.", 409)
    return valid


def saved_settings(recipe):
    profile = recipe.get(FIELD)
    if (not isinstance(profile, dict) or not edit.active_user_id() or profile.get("version") != 1
            or profile.get("scope") != _scope(recipe)):
        return None
    try:
        return {"options": _options(profile.get("options")),
                "ingredient_option_selections": _selections(
                    recipe, profile.get("ingredient_option_selections"), strict=False)}
    except RecipePreviewError:
        # Legacy, incomplete or invalid settings never opt in to personal fields.
        return None


def validate_save(previous, recipe, payload):
    if not isinstance(payload, dict) or set(payload) != {
            "revision", "options", "ingredient_option_selections", "approved"}:
        raise RecipePreviewError("Only PDF settings may be saved here.")
    if not edit.active_user_id() or payload["revision"] != revision(previous):
        raise RecipePreviewError("This recipe changed. Reload it before saving PDF settings.", 409)
    if recipe.get("generated_pdf_private") or recipe.get("generated_pdf_detached"):
        raise RecipePreviewError("Review the document's sharing preference in Recipe PDFs first.", 409)
    options = _options(payload["options"])
    prior = (saved_settings(previous) or {}).get("options", {})
    required = [key for key in PERSONAL if options[key] and not prior.get(key)]
    if payload["approved"] != required:
        raise RecipePreviewError("Confirm which personal details to include in the shared PDF.", 400)
    return {"version": 1, "scope": _scope(recipe), "options": options,
            "ingredient_option_selections": _selections(recipe, payload["ingredient_option_selections"], strict=True)}
