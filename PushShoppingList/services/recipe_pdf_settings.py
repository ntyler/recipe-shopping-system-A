"""Per-recipe print options. Only an explicit, authenticated save grants sharing consent."""

import hashlib
import json

from PushShoppingList.services import recipe_edit_service as edit
from PushShoppingList.services.ingredient_option_service import ingredient_requirements
from PushShoppingList.services.recipe_unit_display import display_settings
from PushShoppingList.services.recipe_preview_service import RecipePreviewError, preview_options
from PushShoppingList.services.recipe_nutrition_basis import PORTION_WEIGHTS, RECIPE_WEIGHTS


FIELD = "generated_pdf_settings"
PERSONAL = ("print_notes", "show_favorites_rating")
DEFAULTS = {"scale": 1, "print_notes": False, "show_favorites_rating": False}


def _digest(*values):
    return hashlib.sha256(json.dumps(values, sort_keys=True, default=str).encode()).hexdigest()


def _scope(recipe):
    # A recipe copied to another workspace or URL must not inherit permission.
    return _digest(edit.active_user_id(), recipe.get("source_url"))


def revision(recipe):
    # Favorite, rating and note edits can commit independently while this tab is
    # open. The editor guards draft writes separately with recipe_edit_revision.
    return _digest(_scope(recipe), recipe.get("recipe_id"), recipe.get(FIELD))


def _options(raw, *, stored=False):
    defaults = preview_options({})
    # Older profiles predate this switch. Preserve their other options and
    # personal-field consent without implicitly opting in to substitutes.
    if stored and isinstance(raw, dict) and "print_substitutes" not in raw:
        raw = {**raw, "print_substitutes": False}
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
        return {"options": _options(profile.get("options"), stored=True),
                "ingredient_option_selections": _selections(
                    recipe, profile.get("ingredient_option_selections"), strict=False)}
    except RecipePreviewError:
        # Legacy, incomplete or invalid settings never opt in to personal fields.
        return None


def effective_settings(recipe):
    profile = saved_settings(recipe) or {"options": preview_options(DEFAULTS), "ingredient_option_selections": {}}
    selections = profile["ingredient_option_selections"]
    for row in ingredient_requirements(recipe):
        if len(row["options"]) > 1 and row["default_option_id"]:
            selections.setdefault(row["id"], row["default_option_id"])
    return profile


def print_fields(recipe):
    """Cheap hashes of groups of print inputs, independent of editor and storage metadata."""
    from . import recipe_print_data
    recipe = recipe_print_data.resolve(recipe)
    profile = recipe.get(FIELD)
    if not isinstance(profile, dict) or profile.get("version") != 1 or profile.get("scope") != _scope(recipe):
        profile = None
    try:
        options = _options(profile.get("options"), stored=True) if isinstance(profile, dict) else preview_options(DEFAULTS)
    except RecipePreviewError:
        options = preview_options(DEFAULTS)

    def fields(*keys):
        return _digest({key: recipe[key] for key in keys if key in recipe})

    groups = {
        "Recipe details": fields("recipe_title", "title", "name", "display_name", "description", "menu_description",
            "source_url", "document_source_url", "author", "author_name", "recipe_author"),
        "Times": _digest([recipe_print_data.metric(key, recipe[key])
                          for key in ("prep_time", "cook_time", "inactive_time", "total_time")]),
        "Recipe categories": fields("cuisine", "cuisine_tags", "dietary_preferences", "dietary_preference",
            "meal_type", "course", "main_ingredient", "cooking_method", "occasion", "custom_categories",
            "custom_tags", "tags", "prep_time_group"),
        "Servings": fields("servings", "scaling", "quantity"),
        "Ingredients": fields("ingredients"),
        "Equipment": fields("equipment"),
        "Instructions": fields("instructions"),
        "Print settings": fields(FIELD),
    }
    display = display_settings(recipe, overrides_only=True)
    from .recipe_source import describe
    source = describe(recipe)
    if source["kind"]:
        groups["Recipe source"] = _digest(source)
    from .ingredient_role import pdf_display
    roles = pdf_display(recipe)
    if roles:
        groups["Ingredient labels"] = _digest(roles)
    if display:
        groups["Recipe display"] = _digest(display)
    # Only Combined publications with bundle printing enabled could have
    # printed source columns. Leave Detailed and already clean copies current.
    if options["combine_ingredients"] and options["print_bundle_info"]:
        groups["Combined ingredient layout"] = _digest("combined-totals-only-v1")
    if options["show_image"]:
        cover = recipe.get("cover_image")
        if isinstance(cover, dict):
            image = recipe_print_data.cover_file(cover)
            try:
                stamp = image.stat().st_mtime_ns if image else None
            except OSError:
                stamp = None
            groups["Recipe image"] = _digest([cover.get(key) for key in ("path", "url", "src", "mime_type", "sha256")],
                                              recipe.get("cover_image_generated_at"), stamp)
    if options["show_nutrition"]:
        groups["Nutrition"] = fields("nutrition", "nutrition_serving_basis", *PORTION_WEIGHTS, *RECIPE_WEIGHTS)
    if options["print_notes"]:
        groups["Recipe notes"] = fields("recipe_notes", "recipe_note_sections", "source_notes")
    if options["show_favorites_rating"]:
        rating = edit.normalize_recipe_rating(recipe.get("rating"))
        favorite = bool(recipe.get("favorite"))
        groups["Rating"] = _digest(rating)
        groups["Favorite"] = _digest(favorite)
        # Only older PDFs that omitted an empty indicator need a layout refresh.
        if not rating or not favorite:
            groups["PDF layout"] = _digest("outlined-rating-and-heart-v1")
    return groups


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
