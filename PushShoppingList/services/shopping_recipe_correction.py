"""Resolve a shopping contribution against the saved, unscaled recipe."""
from . import recipe_edit_service as editor
from .ingredient_option_service import ingredient_requirements, grouped_substitution_rows
from .ingredient_unit_service import normalize_fraction_text
from .recipe_quantity_service import recipe_base_ingredient_quantity, recipe_base_ingredient_unit
from .shopping_totals import _invalid_measure
from .shopping_workspace import Changed


def _locations(recipe, source):
    target = source.get("editor")
    for index, requirement in enumerate(ingredient_requirements(recipe)):
        for option_index, option in enumerate(requirement["options"]):
            for component, item in enumerate(option["items"]):
                ref = dict(requirement=requirement["id"], option=option["id"], component=component)
                if target and target != ref:
                    continue
                # Legacy snapshots can only offer candidates for explicit selection.
                name = str(item.get("ingredient") or "").strip()
                if not name or name.casefold() != source["ingredient"].strip().casefold():
                    continue
                yield dict(ref=ref, index=index, parent=requirement["sort_order"], option=option_index,
                           ingredient_id=item.get("ingredient_id") or item.get("master_ingredient_id"),
                           name=name, label=option.get("label"), component=component,
                           amount=str(recipe_base_ingredient_quantity(item, recipe) or ""),
                           unit=str(recipe_base_ingredient_unit(item, recipe) or ""),
                           preparation=str(item.get("preparation") or ""))


def _change(parent, target, fields):
    amount = normalize_fraction_text(str(fields.get("amount") or "").strip())
    unit = str(fields.get("unit") or "").strip()
    prep = str(fields.get("preparation") or "").strip()
    if not amount or len(amount) > 60 or not editor.recipe_amount_is_valid(amount):
        raise ValueError("Enter a valid recipe amount.")
    if not unit or len(unit) > 60 or len(prep) > 500:
        raise ValueError("Check the recipe unit and preparation.")
    if _invalid_measure(amount, unit) == "Conflicting units":
        raise ValueError("Choose one unit for the ingredient.")
    change = dict(quantity=amount, base_quantity=amount, recipe_qty=amount, quantity_text="",
                  unit=unit, base_unit=unit, unit_raw=unit, unit_id="", preparation=prep)
    groups = grouped_substitution_rows(parent, target["parent"])
    selected = [g for g in groups if g["id"] == target["ref"]["option"]]
    if not selected:
        return change
    # A grouped original is also a substitution in storage. Never write the
    # component's amount into the heading or change the chosen option.
    selected[0]["rows"][target["component"]].update(change)
    return {"substitutions": [row for group in groups for row in group["rows"]]}


def handle_source(rows, body):
    row = rows.get(str(body.get("id")))
    index = body.get("source")
    if (not row or row.get("quantity_version") != body.get("version")
            or type(index) is not int or not 0 <= index < len(row["sources"])):
        raise Changed("Shopping quantities changed. Refresh the review.")
    source = row["sources"][index]
    url = source.get("url")
    if not url or url != body.get("url") or source.get("kind") == "manual":
        raise ValueError("This source has no editable recipe.")
    if source.get("editor") != body.get("origin", source.get("editor")):
        raise Changed("The ingredient order changed. Refresh the review.")
    recipe = editor.load_recipe_output(url)
    if not recipe:
        raise ValueError("This recipe is unavailable. The shopping total can still be set.")
    revision = editor.recipe_edit_revision(recipe)
    options = list(_locations(recipe, source))
    if not options:
        raise Changed("The original ingredient could not be matched. Check the recipe before editing.")
    snapshot = bool(source.get("snapshot") or source.get("kind") == "meal_plan")
    if body["action"] == "locate":
        return dict(options=options, revision=revision, confirm=snapshot or not source.get("editor") or len(options) != 1)
    matches = [option for option in options if option["ref"] == body.get("ref")]
    if len(matches) != 1 or revision != body.get("revision"):
        raise Changed("The recipe changed. Reload it before editing this ingredient.")
    target = matches[0]
    parent = recipe["ingredients"][target["parent"]]
    if not isinstance(body.get("fields"), dict) or not isinstance(parent, dict):
        raise ValueError("Check this ingredient in the recipe editor.")
    result = editor.save_editable_recipe_ingredient(
        url, _change(parent, target, body["fields"]),
        ingredient_ref={"index": target["parent"], "ingredient": editor.editable_recipe_ingredient_reference_name(parent)},
        recipe_id=recipe.get("recipe_id"), expected_revision=revision,
    )
    if not result.get("ok"):
        if result.get("status_code") == 409:
            raise Changed(result["message"])
        raise ValueError(result.get("message") or "Ingredient could not be saved.")
    return dict(saved=True, snapshot=snapshot, meal_plan=source.get("kind") == "meal_plan",
                warnings=result.get("warnings", []))
