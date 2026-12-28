"""Read-only recipe inputs shared by preview, publication and PDF freshness checks."""
from contextlib import contextmanager
from contextvars import ContextVar
import re

from . import cookbook_service as books
from . import recipe_source
from . import storage_service as storage


_catalog = ContextVar("recipe_print_catalog", default=None)
role_cache = ContextVar("recipe_print_roles", default=None)


@contextmanager
def indexed_cookbooks():
    """One workspace snapshot per library scan. Never retain it across jobs or writes."""
    owner = storage.active_user_id()
    records = {}
    if owner:
        for book in books.load_cookbooks_raw_payload().get("cookbooks", []):
            if not isinstance(book, dict) or not books.clean_text(book.get("name")):
                continue
            for row in book.get("recipes") or []:
                url = row.get("url") if isinstance(row, dict) else row
                key = books.recipe_key(url)
                if key:
                    records.setdefault(key, row)
    token = _catalog.set((owner, records))
    roles = role_cache.set({})
    restaurants = recipe_source.scan_names.set({})
    try:
        yield
    finally:
        recipe_source.scan_names.reset(restaurants)
        role_cache.reset(roles)
        _catalog.reset(token)


def _record(url, recipe):
    owner = storage.active_user_id()
    if not url or not owner or recipe.get("owner_user_id") not in (None, "", owner):
        return {}
    cache = _catalog.get()
    if cache and cache[0] == owner:
        return books.clean_recipe_record(cache[1].get(books.recipe_key(url))) or {}
    # The editor's request cache can outlive a render. Re-read for a single
    # publication so a concurrent cookbook edit invalidates the worker's guard.
    return books.find_cookbook_recipe_context(url)["record"]


def _values(value):
    rows = value if isinstance(value, (list, tuple)) else [value]
    return [item for item in rows if item and str(item).strip().casefold() not in
            {"", "unknown", "not specified", "n/a"}]


def resolve(recipe):
    """Use saved editor categories, including intentional clears, on a private copy.

    Never read drafts, generate suggestions or inherit personal fields from a
    cookbook. Legacy recipes without an assignment keep their own metadata.
    """
    from . import recipe_edit_service as edit

    result = dict(recipe)
    record = _record(recipe.get("source_url"), recipe)
    categories = books.stored_category_metadata(record)
    nested = recipe.get("recipe_categories") or recipe.get("categories") or {}
    nested = nested if isinstance(nested, dict) else {}
    sources = recipe.get("category_metadata_sources") or {}
    for field in books.COOKBOOK_CATEGORY_ALL_FIELDS:
        saved = recipe.get(field, nested.get(field))
        primary = categories.get(field)
        explicit = isinstance(sources, dict) and sources.get(field) == books.CATEGORY_SOURCE_USER_SELECTED
        # A saved empty selection in the editor must not resurrect old import data.
        if explicit and field in recipe and not saved:
            primary = saved
        elif not _values(primary) and (not record or not record.get("category_metadata_user_set") or primary):
            primary = saved
        values = _values(primary)
        result[field] = values if field == "custom_categories" else (values[0] if values else "")

    for multi, single in (("cuisine_tags", "cuisine"), ("dietary_preferences", "dietary_preference")):
        labels = _values(recipe.get(multi, nested.get(multi)))
        label = result[single]
        if label and label not in labels:
            labels.append(label)
        result[multi] = labels
    if record:
        result["course"] = result["meal_type"]
    for key in ("prep_time", "cook_time", "inactive_time", "total_time"):
        result[key] = edit.recipe_info_value(recipe, key) or books.clean_text(record.get(key))
    if "servings" not in recipe and record.get("servings"):
        result["servings"] = record["servings"]
    if "description" not in recipe and not recipe.get("menu_description") and record.get("description"):
        result["description"] = record["description"]
    return result


def metric(key, value):
    """Format legacy unitless durations and yields only for display."""
    label = str(value if value is not None else "").strip()
    if key == "inactive_time" and re.fullmatch(r"0+(?:\.0+)?\s*(?:min(?:ute)?s?|h(?:ou)?rs?)?", label, re.I):
        return ""
    if re.fullmatch(r"\d+(?:\.\d+)?", label):
        unit = "min" if key != "servings" else ("serving" if float(label) == 1 else "servings")
        return f"{label} {unit}"
    return label


def cover_file(cover):
    """Only workspace files, including the existing URL-keyed offline card."""
    from .recipe_extract_service import recipe_cover_image_file_path
    from .image_variant_service import remote_cover_card_path
    if cover.get("path"):
        return recipe_cover_image_file_path(cover)
    url = cover.get("url") or cover.get("src")
    if isinstance(url, str) and url.startswith("https://") and storage.active_user_id():
        return recipe_cover_image_file_path({"path": str(remote_cover_card_path(url))})
    return None
