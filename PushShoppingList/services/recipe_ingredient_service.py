import json
from datetime import datetime, timezone
from pathlib import Path

from PushShoppingList.services.recipe_extract_service import (
    OUTPUT_FOLDER,
    extract_ingredients_from_result,
    normalize_ingredient_for_shopping_list,
    persist_recipe_output_document,
    recipe_output_json_path,
)
from PushShoppingList.services.purchase_mapping_service import apply_purchase_mapping_to_ingredient
from PushShoppingList.services.ingredient_unit_service import normalize_ingredient_unit_fields
from PushShoppingList.services.ingredient_unit_service import normalize_recipe_fraction_fields
from PushShoppingList.services.recipe_master_data_service import remove_recipe_master_records_for_recipe
from PushShoppingList.services.recipe_master_data_service import sync_recipe_master_records
from PushShoppingList.services.recipe_url_service import normalize_recipe_url_key
from PushShoppingList.services.shopping_list_service import load_items
from PushShoppingList.services.shopping_list_service import SHOPPING_LIST_LOCK
from PushShoppingList.services.shopping_list_service import save_items
from PushShoppingList.services.storage_service import scoped_extractor_data_path
from PushShoppingList.services.user_account_service import current_public_user
from PushShoppingList.services import durable_document_runtime_service as durable_runtime


BASE_DIR = Path(__file__).resolve().parent
RECIPE_INGREDIENTS_FILE = scoped_extractor_data_path("recipe_ingredients.json")

RECIPE_INGREDIENTS_FILE.parent.mkdir(parents=True, exist_ok=True)


def _read_recipe_ingredient_index():
    def legacy_loader():
        if not RECIPE_INGREDIENTS_FILE.exists():
            return {}
        try:
            return json.loads(RECIPE_INGREDIENTS_FILE.read_text(encoding="utf-8-sig"))
        except Exception:
            return {}

    data = durable_runtime.load_json_document(
        legacy_loader,
        domain="recipes",
        document_key="ingredients_index",
        source_key="recipe_metadata",
        source_ref="recipe-extractor/data/recipe_ingredients.json",
    )
    return data if isinstance(data, dict) else {}


def load_recipe_ingredient_metadata(url):
    """Normalize only the requested entry when opening one recipe."""
    entry = _read_recipe_ingredient_index().get(normalize_recipe_url_key(url))
    return normalize_recipe_fraction_fields(entry) if isinstance(entry, dict) else {}


def load_recipe_ingredients():
    data = _read_recipe_ingredient_index()
    for recipe_data in data.values():
        normalize_recipe_fraction_fields(recipe_data)
    return data


def save_recipe_ingredients(data):
    if isinstance(data, dict):
        for recipe_data in data.values():
            normalize_recipe_fraction_fields(recipe_data)
    return durable_runtime.save_json_document(
        data,
        lambda value: durable_runtime.atomic_write_json(
            RECIPE_INGREDIENTS_FILE, value, newline=False
        ),
        domain="recipes",
        document_key="ingredients_index",
        source_key="recipe_metadata",
        source_ref="recipe-extractor/data/recipe_ingredients.json",
    )


def shopping_fields(existing):
    # Pre-library records were created by adding a recipe to the active list.
    # A new saved recipe, including a draft saved in the editor, starts inactive.
    return {
        "shopping_active": existing.get("shopping_active", bool(existing.get("ingredients"))),
        **{k: existing[k] for k in ("shopping_uses", "library_imported_at", "shopping_keep")
           if k in existing},
    }


def shopping_recipes(rows, records=None):
    # Legacy URL-only shopping entries can have a saved output without an
    # ingredient index. Keep their previous projections until explicitly changed.
    records = load_recipe_ingredients() if records is None else records
    return [row for row in rows
            if records.get(normalize_recipe_url_key(row["url"]), {}).get("shopping_active", True)]


def recipe_ingredients_record(url, ingredients, recipe_metadata=None, existing=None, user=None):
    url = str(url or "").strip()
    recipe_metadata = recipe_metadata if isinstance(recipe_metadata, dict) else {}
    existing = existing if isinstance(existing, dict) else {}
    cover_image = recipe_metadata.get("cover_image") or existing.get("cover_image")
    record = {
        **shopping_fields(existing),
        "url": url,
        "quantity": existing.get("quantity", 1),
        "name": existing.get("name") or recipe_metadata.get("display_name") or recipe_metadata.get("recipe_title"),
        "servings": recipe_metadata.get("servings") or existing.get("servings"),
        "level": recipe_metadata.get("level") or existing.get("level"),
        "total_time": recipe_metadata.get("total_time") or existing.get("total_time"),
        "prep_time": recipe_metadata.get("prep_time") or existing.get("prep_time"),
        "inactive_time": recipe_metadata.get("inactive_time") or existing.get("inactive_time"),
        "cook_time": recipe_metadata.get("cook_time") or existing.get("cook_time"),
        "base_servings": recipe_metadata.get("servings") or existing.get("base_servings"),
        "scaled_servings": existing.get("scaled_servings"),
        "scaled_ingredients": existing.get("scaled_ingredients", {}),
        "ingredients": unique_ingredients(ingredients),
        "ingredient_details": ingredient_detail_records(ingredients, recipe_metadata),
    }

    if cover_image:
        record["cover_image"] = cover_image

    # This metadata makes imported ingredient records auditable inside user-scoped storage.
    if user:
        record["owner_user_id"] = user.get("user_id", "")
        record["owner_username"] = user.get("username", "")

    return record


def ingredient_detail_records(ingredients=None, recipe_metadata=None):
    recipe_metadata = recipe_metadata if isinstance(recipe_metadata, dict) else {}
    raw_metadata = recipe_metadata.get("raw") if isinstance(recipe_metadata.get("raw"), dict) else {}
    candidates = None

    if isinstance(raw_metadata.get("ingredients"), list):
        candidates = raw_metadata.get("ingredients")
    elif isinstance(recipe_metadata.get("ingredients"), list):
        candidates = recipe_metadata.get("ingredients")
    elif isinstance(ingredients, list):
        candidates = ingredients
    else:
        candidates = []

    rows = []
    for item in candidates:
        if not isinstance(item, dict):
            continue
        item = normalize_ingredient_unit_fields(dict(item))
        row = {
            **{field: item[field] for field in ("recipe_ingredient_id", "ingredient_id", "master_ingredient_id",
                                                 "requirement_id", "option_id", "alternative_id") if item.get(field)},
            "original_text": str(item.get("original_text") or "").strip(),
            "parsed_name": str(item.get("parsed_name") or "").strip(),
            "normalized_name": str(item.get("normalized_name") or item.get("ingredient") or "").strip(),
            "quantity": str(item.get("quantity") or "").strip(),
            "quantity_text": str(item.get("quantity_text") or "").strip(),
            "unit": str(item.get("unit") or "").strip(),
            "unit_id": str(item.get("unit_id") or "").strip(),
            "unit_raw": str(item.get("unit_raw") or "").strip(),
            "unit_review_required": truthy(item.get("unit_review_required")),
            "unit_review_value": str(item.get("unit_review_value") or "").strip(),
            "unit_custom": truthy(item.get("unit_custom")),
            "size": str(item.get("size") or "").strip(),
            "preparation": str(item.get("preparation") or "").strip(),
            "notes": str(item.get("notes") or "").strip(),
            "confidence": str(item.get("confidence") or "").strip(),
            "match_status": str(item.get("match_status") or "").strip(),
            "inferred": truthy(item.get("inferred")),
            "warning": str(item.get("warning") or "").strip(),
        }
        if isinstance(item.get("food_review"), dict) and item.get("food_review"):
            row["food_review"] = dict(item.get("food_review"))
        rows.append(row)
    return rows


def truthy(value):
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def save_ingredients_for_recipe(url, ingredients, recipe_metadata=None, *, add_to_cart=False):
    url = str(url or "").strip()

    if not url:
        return

    _save_import_records([(url, ingredients, recipe_metadata)], add_to_cart=add_to_cart)


def save_ingredients_for_recipes(records):
    records = records if isinstance(records, list) else []
    cleaned_records = []
    for record in records:
        record = record if isinstance(record, dict) else {}
        url = str(record.get("url") or record.get("recipe_url") or "").strip()
        if not url:
            continue
        ingredients = record.get("ingredients") if isinstance(record.get("ingredients"), list) else []
        recipe_metadata = record.get("recipe_metadata") if isinstance(record.get("recipe_metadata"), dict) else {}
        cleaned_records.append((url, ingredients, recipe_metadata))

    if not cleaned_records:
        return

    _save_import_records(cleaned_records)


def _save_import_records(cleaned_records, *, add_to_cart=False):
    from . import recipe_shopping_sync
    user = current_public_user()
    with SHOPPING_LIST_LOCK:
        data = load_recipe_ingredients()
        changes = {}
        for url, ingredients, recipe_metadata in cleaned_records:
            key = normalize_recipe_url_key(url)
            prior = data.get(key, {})
            record = recipe_ingredients_record(url, ingredients, recipe_metadata, existing=prior, user=user)
            if add_to_cart:
                record["shopping_active"] = True
                record["shopping_uses"] = record.get("shopping_uses", 0) + 1
                if isinstance(recipe_metadata, dict) and recipe_metadata.get("shopping_source"):
                    record["shopping_source"] = recipe_metadata["shopping_source"]
            else:
                record.setdefault("library_imported_at", datetime.now(timezone.utc).isoformat())
                recipe_shopping_sync.prepare_import(record, prior, recipe_metadata or {})
            changes[key] = record
        recipe_shopping_sync.publish(data, changes, save_recipe_ingredients)
    for url, ingredients, recipe_metadata in cleaned_records:
        # Menu extraction returns deduplicated shopping names at the top level.
        # SQL supplies the ingredients read by nutrition, the editor and PDFs.
        # Keep each measured row (including repeated ingredients) in that store.
        if isinstance(recipe_metadata, dict) and recipe_metadata.get("source_type") == "menu_item_inferred":
            raw = recipe_metadata.get("raw")
            rows = raw.get("ingredients") if isinstance(raw, dict) else None
            if isinstance(rows, list) and rows:
                recipe_metadata = {**recipe_metadata, "ingredients": rows}
        sync_recipe_master_records(url, ingredients=ingredients, recipe_data=recipe_metadata)


def remove_recipe_and_unused_ingredients(url):
    target_key = normalize_recipe_url_key(url)
    data = load_recipe_ingredients()

    removed_ingredients = (recipe_ingredients_for_key(target_key, data)
                           if data.get(target_key, {}).get("shopping_active", True) else [])

    if target_key in data:
        del data[target_key]
        save_recipe_ingredients(data)
        remove_recipe_master_records_for_recipe(url)

    if removed_ingredients:
        remove_unused_ingredients_from_shopping_list(removed_ingredients, data)


def recipe_ingredients_for_key(recipe_key, data):
    recipe_data = data.get(recipe_key)

    if recipe_data:
        return recipe_data.get("ingredients", [])

    return load_ingredients_from_saved_output(recipe_key)


def load_ingredients_from_saved_output(recipe_key):
    for json_path in OUTPUT_FOLDER.glob("*.json"):
        if json_path.name == "sorted_ingredients.json":
            continue

        try:
            json_data = json.loads(json_path.read_text(encoding="utf-8"))
        except Exception:
            continue

        source_url = json_data.get("source_url", "")

        if normalize_recipe_url_key(source_url) == recipe_key:
            return extract_ingredients_from_result(json_data)

    return []


def remove_unused_ingredients_from_shopping_list(removed_ingredients, remaining_recipe_data):
    def keys(names):
        return {ingredient_key(value) for name in names
                for value in (name, normalize_ingredient_for_shopping_list(name)) if value}

    removed_keys = keys(removed_ingredients)
    remaining_keys = keys(name for recipe in remaining_recipe_data.values()
                          if recipe.get("shopping_active", True)
                          for name in recipe.get("ingredients", []) + recipe.get("shopping_keep", []))
    keys_to_remove = removed_keys - remaining_keys

    if not keys_to_remove:
        return

    # Removing a recipe must not discard independent shopping additions.
    from .meal_plan_shopping_service import load_shopping_plans
    from .storage_service import active_user_id
    if active_user_id():
        from .item_state_service import load_item_state
        protected = keys(row["name"] for record in load_shopping_plans()["lists"]
                         if record["id"] == "current" for source in record["contributions"]
                         for row in source["items"])
        protected.update(keys(name for name, state in load_item_state().items()
                              if isinstance(state, dict) and state.get("manual_qty")))
        keys_to_remove -= protected
    filtered_items = []

    for item in load_items():
        if is_section_header(item):
            filtered_items.append(item)
            continue

        if ingredient_key(item) not in keys_to_remove:
            filtered_items.append(item)

    save_items(remove_empty_sections(filtered_items))


def unique_ingredients(ingredients):
    unique_items = []
    seen = set()

    for ingredient in ingredients:
        ingredient = normalize_ingredient_for_shopping_list(ingredient)
        key = ingredient_key(ingredient)

        if ingredient and key not in seen:
            unique_items.append(ingredient)
            seen.add(key)

    return unique_items


def update_saved_recipe_purchase_mapping(ingredient_name, purchasable_item):
    target_key = ingredient_key(ingredient_name)
    changed_paths = []

    if not target_key:
        return changed_paths

    mode = durable_runtime.durable_backend_mode()
    candidates = []
    if mode in {"db_preferred", "db_only"}:
        # Kept lazy because recipe_edit_service imports this module.
        from PushShoppingList.services.recipe_edit_service import (
            recipe_output_identity_url,
            recipe_output_index,
        )

        for json_data in recipe_output_index().values():
            if not isinstance(json_data, dict):
                continue
            recipe_url = recipe_output_identity_url(json_data)
            if not recipe_url:
                continue
            candidates.append(
                (
                    recipe_output_json_path(
                        recipe_url, output_folder=OUTPUT_FOLDER
                    ),
                    recipe_url,
                    json_data,
                )
            )
    else:
        for json_path in OUTPUT_FOLDER.glob("*.json"):
            if json_path.name == "sorted_ingredients.json":
                continue
            try:
                json_data = json.loads(json_path.read_text(encoding="utf-8"))
            except Exception:
                continue
            recipe_url = str(json_data.get("source_url") or "").strip()
            candidates.append((json_path, recipe_url, json_data))

    for json_path, recipe_url, json_data in candidates:

        changed = False
        for item in json_data.get("ingredients", []) or []:
            if not isinstance(item, dict):
                continue

            current_name = item.get("ingredient") or item.get("original_text") or ""
            if ingredient_key(current_name) != target_key:
                continue

            before = (
                item.get("purchasable_item"),
                item.get("purchase_group"),
                item.get("ingredient"),
                item.get("original_text"),
            )
            apply_purchase_mapping_to_ingredient(item, purchasable_item=purchasable_item)
            after = (
                item.get("purchasable_item"),
                item.get("purchase_group"),
                item.get("ingredient"),
                item.get("original_text"),
            )
            changed = changed or before != after

        if not changed:
            continue

        persist_recipe_output_document(
            recipe_url,
            json_data,
            json_path=json_path,
        )
        changed_paths.append(str(json_path))

    return changed_paths


def ingredient_key(text):
    return " ".join(str(text or "").strip().lower().split())


def is_section_header(text):
    text = str(text or "").strip()
    return text.startswith("===") and text.endswith("===")


def remove_empty_sections(items):
    cleaned_items = []
    pending_header = None

    for item in items:
        if is_section_header(item):
            pending_header = item
            continue

        if pending_header:
            cleaned_items.append(pending_header)
            pending_header = None

        cleaned_items.append(item)

    return cleaned_items
