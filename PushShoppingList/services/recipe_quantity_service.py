import json
import os
import re
from collections import Counter
from fractions import Fraction

from openai import OpenAI

from PushShoppingList.services.ingredient_unit_service import display_unit
from PushShoppingList.services.ingredient_option_service import ingredient_requirements
from PushShoppingList.services.ingredient_option_service import resolve_ingredient_requirements
from PushShoppingList.services.recipe_ingredient_requirement_service import recipe_data_with_sql_requirements
from PushShoppingList.services.openai_throttle_service import throttled_chat_completion
from PushShoppingList.services.openai_usage_service import record_openai_usage
from PushShoppingList.services.recipe_extract_service import (
    OUTPUT_FOLDER,
    supports_custom_temperature,
)
from PushShoppingList.services.recipe_url_service import normalize_recipe_url_key
from PushShoppingList.services.recipe_url_service import normalize_recipe_quantity
from PushShoppingList.services.recipe_ingredient_service import load_recipe_ingredients
from PushShoppingList.services.recipe_ingredient_service import save_recipe_ingredients
from PushShoppingList.services.shopping_list_service import SHOPPING_LIST_LOCK, load_recipe_option_selections


MODEL = "gpt-4o-mini"
RECIPE_SCALING_MODEL = "base_recipe_v2"
client = None


def get_openai_client():
    global client

    if client is None:
        client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"), timeout=30)

    return client


def update_recipe_quantity(url, quantity, *, local_only=False):
    quantity = normalize_recipe_quantity(quantity)
    key = normalize_recipe_url_key(url)
    recipe_record = load_recipe_ingredients().get(key, {})
    preview_snapshot = recipe_record.get("shopping_preview_recipe")
    if isinstance(preview_snapshot, dict):
        scaled = calculate_scaled_values_locally(preview_snapshot, quantity)
    else:
        if local_only:
            # Use the same account-scoped output as the recipe library, including
            # durable storage. Import here to avoid the editor's dependency on us.
            from PushShoppingList.services.recipe_edit_service import load_recipe_output_metadata
            recipe_data = load_recipe_output_metadata(url) or {}
        else:
            recipe_data = load_saved_recipe_output(url)
        recipe_data = recipe_data_with_sql_requirements(url, recipe_data)
        selections = load_recipe_option_selections(url)
        # A linked cart must reflect the saved amounts exactly. Do not replace
        # the deterministic projection with a second AI scaling pass.
        linked = recipe_record.get("shopping_active") and recipe_record.get("shopping_source")
        calculate = calculate_scaled_values_locally if local_only or linked else calculate_scaled_recipe_values
        scaled = calculate(recipe_data, quantity, selections)
    # Other cards may have saved into this same index during calculation.
    with SHOPPING_LIST_LOCK:
        data = load_recipe_ingredients()
        recipe_record = data.setdefault(key, {"ingredients": []})
        recipe_record["url"] = url
        recipe_record["quantity"] = quantity
        recipe_record["scaled_servings"] = scaled.get("servings")
        recipe_record["scaled_ingredients"] = scaled.get("ingredients", {})
        recipe_record["scaling_model"] = RECIPE_SCALING_MODEL
        save_recipe_ingredients(data)

    return {
        "ok": True,
        "url": url,
        "quantity": quantity,
        "servings": recipe_record["scaled_servings"],
        "ingredients": recipe_record["scaled_ingredients"],
    }


def update_recipe_ingredient_quantity(url, ingredient_name, quantity, unit):
    from copy import deepcopy
    from . import recipe_edit_service as editor
    previous = editor.load_recipe_output(url)
    recipe_data = deepcopy(previous)
    ingredient_name = str(ingredient_name or "").strip()
    quantity = str(quantity or "").strip()
    unit = str(unit or "").strip()

    if not recipe_data or not ingredient_name:
        return {
            "ok": False,
            "error": "Recipe ingredient not found.",
        }

    target_key = ingredient_key(ingredient_name)
    updated_item = None

    for item in recipe_data.get("ingredients", []) or []:
        if not isinstance(item, dict):
            continue

        if ingredient_key(item.get("ingredient")) != target_key:
            continue

        item["quantity"] = quantity or None
        item["recipe_qty"] = quantity or None
        item["unit"] = unit or None
        item["base_quantity"] = quantity or None
        item["base_unit"] = unit or None
        updated_item = item
        break

    if not updated_item:
        return {
            "ok": False,
            "error": "Recipe ingredient not found.",
        }

    # Update the authoritative requirements too. Writing the compatibility
    # JSON alone left the cart reading the previous quantity from SQL.
    recipe_data = editor.save_recipe_output_with_requirements(url, recipe_data, previous_recipe_data=previous)
    recipe_meta = load_recipe_ingredients().get(normalize_recipe_url_key(url), {})
    recipe_quantity = normalize_recipe_quantity(recipe_meta.get("quantity", 1))
    editor.update_recipe_ingredient_record(url, recipe_quantity, recipe_data, sync_master=False)
    scaled = update_recipe_quantity(url, recipe_quantity, local_only=True)
    editor.sync_meal_recipe_ingredients(url, recipe_data)

    return {
        "ok": True,
        "url": url,
        "ingredient": updated_item.get("ingredient"),
        "quantity": updated_item.get("quantity"),
        "unit": updated_item.get("unit"),
        "recipe_quantity": recipe_quantity,
        "scaled": scaled,
    }


def calculate_scaled_recipe_values(recipe_data, quantity, selections=None):
    if not recipe_data:
        return {
            "servings": None,
            "ingredients": {},
        }

    local_scaled = calculate_scaled_values_locally(recipe_data, quantity, selections)

    # Choice components carry their own amounts. Deterministic scaling keeps
    # unspecified amounts empty and avoids a name-keyed AI response combining
    # a standard ingredient with another occurrence in a selected bundle.
    if any(
        len(requirement["options"]) > 1
        or any(len(option["items"]) > 1 for option in requirement["options"])
        for requirement in ingredient_requirements(recipe_data)
    ):
        return local_scaled

    if os.getenv("OPENAI_API_KEY"):
        try:
            api_scaled = calculate_scaled_values_with_openai(recipe_data, quantity)
            return repair_unscaled_api_values(recipe_data, quantity, api_scaled, local_scaled)
        except Exception as exc:
            print(f"Recipe quantity API scaling failed; using local fallback: {exc}")

    return local_scaled


def repair_unscaled_api_values(recipe_data, quantity, api_scaled, local_scaled):
    if quantity <= 1:
        return api_scaled

    api_ingredients = api_scaled.get("ingredients", {})
    local_ingredients = local_scaled.get("ingredients", {})

    for item in recipe_data.get("ingredients", []):
        if not isinstance(item, dict):
            continue

        name = str(item.get("ingredient", "") or "").strip()
        if not name:
            continue

        api_value = api_ingredients.get(name) or api_ingredients.get(ingredient_key(name))
        local_value = local_ingredients.get(name)

        if not isinstance(api_value, dict) or not isinstance(local_value, dict):
            continue

        original_display = format_quantity_display(
            recipe_base_ingredient_quantity(item, recipe_data),
            recipe_base_ingredient_unit(item, recipe_data),
        )
        api_display = str(api_value.get("display") or "").strip()

        if original_display and api_display == original_display:
            api_ingredients[name] = local_value

    api_scaled["ingredients"] = api_ingredients
    return api_scaled


def calculate_scaled_values_with_openai(recipe_data, quantity):
    ingredients = [
        {
            "ingredient": item.get("ingredient"),
            "quantity": recipe_base_ingredient_quantity(item, recipe_data),
            "unit": recipe_base_ingredient_unit(item, recipe_data),
        }
        for item in recipe_data.get("ingredients", [])
        if isinstance(item, dict) and item.get("ingredient")
    ]

    prompt = f"""
Scale this recipe from 1 batch to {quantity} batches.

Return ONLY valid JSON.

Rules:
- Use the original quantities and units as the source of truth.
- Multiply every ingredient quantity by {quantity}.
- Simplify fractions.
- Preserve ranges as ranges.
- Pluralize units naturally when needed.
- If a quantity is missing, return display as an empty string.
- Scale the servings text from the original servings field.
- Do not add ingredients.
- Do not remove ingredients.

Original servings:
{recipe_base_servings(recipe_data)}

Ingredients:
{json.dumps(ingredients, ensure_ascii=False)}

Output shape:
{{
  "servings": "scaled servings text or null",
  "ingredients": {{
    "ingredient name": {{
      "quantity": "scaled quantity or null",
      "unit": "unit or null",
      "display": "quantity and unit together, or empty string"
    }}
  }}
}}
"""

    request_payload = {
        "model": MODEL,
        "messages": [
            {
                "role": "system",
                "content": "You scale recipe ingredient quantities and return only valid JSON.",
            },
            {
                "role": "user",
                "content": prompt,
            },
        ],
        "response_format": {"type": "json_object"},
    }
    if supports_custom_temperature(MODEL):
        request_payload["temperature"] = 0
    response = throttled_chat_completion(
        get_openai_client(),
        request_payload,
        action_name="recipe-quantity-scaling",
        model=MODEL,
    )

    record_openai_usage(response, "recipe-quantity-scaling", model=MODEL)
    data = json.loads(clean_json_response(response.choices[0].message.content))
    return normalize_scaled_values(data)


def calculate_scaled_values_locally(recipe_data, quantity, selections=None):
    scaled_ingredients = {}
    ingredients = resolve_ingredient_requirements(recipe_data, selections)["items"]
    name_counts = Counter(
        ingredient_key(item.get("ingredient"))
        for item in ingredients
        if isinstance(item, dict)
    )

    for item in ingredients:
        if not isinstance(item, dict):
            continue

        name = str(item.get("ingredient", "") or "").strip()
        if not name:
            continue

        # This compatibility cache is keyed by name, not by ingredient row.
        # Ambiguous names must fall back to each row's own quantity rather
        # than overwriting one occurrence with another's amount.
        if name_counts[ingredient_key(name)] > 1:
            continue

        scaled_quantity = scale_quantity(
            recipe_base_ingredient_quantity(item, recipe_data),
            quantity,
        )
        unit = recipe_base_ingredient_unit(item, recipe_data)
        scaled_ingredients[name] = {
            "quantity": scaled_quantity,
            "unit": unit,
            "display": format_quantity_display(scaled_quantity, unit),
        }

    return {
        "servings": scale_servings(recipe_base_servings(recipe_data), quantity),
        "ingredients": scaled_ingredients,
    }


def recipe_selected_multiplier(recipe_data):
    recipe_data = recipe_data if isinstance(recipe_data, dict) else {}
    scaling = recipe_data.get("scaling")
    scaling = scaling if isinstance(scaling, dict) else {}
    selected = (
        scaling.get("selected_multiplier")
        if scaling.get("selected_multiplier") is not None
        else scaling.get("scaling_multiplier")
    )
    return normalize_recipe_quantity(selected or 1)


def effective_recipe_quantity(stored_quantity, recipe_data=None, recipe_meta=None):
    """Return one shopping multiplier without composing legacy scale fields."""
    stored = normalize_recipe_quantity(stored_quantity or 1)
    # A versioned projection records an explicit choice, including a reset to
    # 1x on an older recipe whose original output still has a selected scale.
    if stored != 1 or scaled_recipe_metadata_matches(recipe_meta, stored):
        return stored
    return recipe_selected_multiplier(recipe_data)


def recipe_base_servings(recipe_data):
    recipe_data = recipe_data if isinstance(recipe_data, dict) else {}
    scaling = recipe_data.get("scaling")
    scaling = scaling if isinstance(scaling, dict) else {}
    servings = recipe_data.get("servings")
    base_servings = scaling.get("base_servings")

    selected_multiplier = recipe_selected_multiplier(recipe_data)
    if not multipliers_match(selected_multiplier, 1):
        if base_servings not in (None, ""):
            return base_servings
        return scale_servings(servings, 1 / selected_multiplier)
    return servings if servings not in (None, "") else base_servings


def recipe_base_ingredient_quantity(ingredient, recipe_data=None):
    ingredient = ingredient if isinstance(ingredient, dict) else {}
    current = ingredient.get("quantity")
    base = ingredient.get("base_quantity")

    selected_multiplier = recipe_selected_multiplier(recipe_data)
    if not multipliers_match(selected_multiplier, 1):
        if base not in (None, ""):
            return base
        return scale_quantity(current, 1 / selected_multiplier)
    return current if current not in (None, "") else base


def recipe_base_ingredient_unit(ingredient, recipe_data=None):
    ingredient = ingredient if isinstance(ingredient, dict) else {}
    current = ingredient.get("unit")
    base = ingredient.get("base_unit")

    if base not in (None, "") and not multipliers_match(
        recipe_selected_multiplier(recipe_data),
        1,
    ):
        return base
    return current if current not in (None, "") else base


def scaled_recipe_metadata_matches(recipe_meta, quantity):
    recipe_meta = recipe_meta if isinstance(recipe_meta, dict) else {}
    return (
        recipe_meta.get("scaling_model") == RECIPE_SCALING_MODEL
        and multipliers_match(recipe_meta.get("quantity", 1), quantity)
    )


def multipliers_match(left, right):
    return abs(
        float(normalize_recipe_quantity(left)) - float(normalize_recipe_quantity(right))
    ) < 0.000001


def normalize_scaled_values(data):
    ingredients = data.get("ingredients", {})
    normalized_ingredients = {}

    if isinstance(ingredients, dict):
        for name, value in ingredients.items():
            if not isinstance(value, dict):
                continue

            ingredient_name = str(name or "").strip()
            if not ingredient_name:
                continue

            quantity = value.get("quantity")
            unit = value.get("unit")
            display = value.get("display") or format_quantity_display(quantity, unit)
            normalized_ingredients[ingredient_name] = {
                "quantity": quantity,
                "unit": unit,
                "display": str(display or "").strip(),
            }

    return {
        "servings": data.get("servings"),
        "ingredients": normalized_ingredients,
    }


def load_saved_recipe_output(recipe_url):
    _json_path, data = load_saved_recipe_output_with_path(recipe_url)
    return data


def load_saved_recipe_output_with_path(recipe_url):
    recipe_key = normalize_recipe_url_key(recipe_url)
    for key, json_path, data in _saved_recipe_outputs():
        if key == recipe_key:
            return json_path, data
    return None, {}


def load_saved_recipe_outputs(recipe_keys):
    """Read a batch of normalized source URLs in one account-local pass.

    Match the first file just like the single-recipe reader. Keep the result
    local to this calculation so later revision checks always read fresh data.
    """
    remaining = set(recipe_keys)
    outputs = {}
    if remaining:
        for key, _, data in _saved_recipe_outputs():
            if key in remaining:
                outputs[key] = data
                remaining.remove(key)
                if not remaining:
                    break
    return outputs


def _saved_recipe_outputs():
    for json_path in OUTPUT_FOLDER.glob("*.json"):
        if json_path.name == "sorted_ingredients.json":
            continue

        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
        except Exception:
            continue

        if isinstance(data, dict):
            # Menu imports may share a page URL while each dish has its own record.
            from .recipe_edit_service import recipe_output_identity_key
            yield recipe_output_identity_key(data), json_path, data


def ingredient_key(text):
    return " ".join(str(text or "").strip().lower().split())


def clean_json_response(text):
    text = str(text or "").strip()
    text = text.replace("```json", "").replace("```", "").strip()
    start = text.find("{")
    end = text.rfind("}")

    if start != -1 and end != -1 and end > start:
        text = text[start:end + 1]

    return text


def scale_servings(servings, multiplier):
    servings_text = str(servings or "").strip()

    if not servings_text or multiplier == 1:
        return servings

    match = re.search(r"\d+(?:\.\d+)?", servings_text)
    if not match:
        return servings

    scaled = format_number(float(match.group(0)) * multiplier)
    return servings_text[:match.start()] + scaled + servings_text[match.end():]


def scale_quantity(quantity, multiplier):
    quantity_text = str(quantity or "").strip()

    if not quantity_text or multiplier == 1:
        return quantity

    range_match = re.match(r"^(.+?)\s*(?:-|to)\s*(.+)$", quantity_text)
    if range_match:
        left = scale_quantity_part(range_match.group(1), multiplier)
        right = scale_quantity_part(range_match.group(2), multiplier)
        separator = " to " if " to " in quantity_text else "-"
        return f"{left}{separator}{right}"

    return scale_quantity_part(quantity_text, multiplier)


def scale_quantity_part(value, multiplier):
    parsed = parse_quantity_fraction(value)

    if parsed is None:
        return value

    # JSON scales arrive as floats. Multiplying a Fraction by a float loses
    # rational precision (2/3 * 2.0 becomes an enormous binary denominator).
    # Recover recurring serving ratios such as 1/12 before doing exact math.
    factor = Fraction(str(multiplier))
    recurring = factor.limit_denominator(1_000_000)
    if abs(recurring - factor) <= abs(factor) / 1_000_000_000_000:
        factor = recurring
    return format_fraction(parsed * factor)


def parse_quantity_fraction(value):
    text = str(value or "").strip()
    mixed_match = re.match(r"^(\d+)\s+(\d+)/(\d+)$", text)

    if mixed_match:
        whole, numerator, denominator = mixed_match.groups()
        return Fraction(int(whole), 1) + Fraction(int(numerator), int(denominator))

    fraction_match = re.match(r"^(\d+)/(\d+)$", text)
    if fraction_match:
        numerator, denominator = fraction_match.groups()
        return Fraction(int(numerator), int(denominator))

    decimal_match = re.match(r"^\d+(?:\.\d+)?$", text)
    if decimal_match:
        return Fraction(text)

    return None


def format_fraction(value):
    value = Fraction(value)

    if value.denominator == 1:
        return str(value.numerator)

    whole = value.numerator // value.denominator
    remainder = value - whole

    if whole:
        return f"{whole} {remainder.numerator}/{remainder.denominator}"

    return f"{remainder.numerator}/{remainder.denominator}"


def format_number(value):
    if float(value).is_integer():
        return str(int(value))

    return f"{value:g}"


def format_quantity_display(quantity, unit):
    quantity = str(quantity or "").strip()
    unit = display_unit(unit, quantity)

    if not quantity:
        return ""

    return f"{quantity} {unit}".strip()
