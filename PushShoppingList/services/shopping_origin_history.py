"""Read a user's recovered cart origins without restoring outdated shopping demand."""
import json
from pathlib import Path

from . import storage_service as storage
from .purchase_mapping_service import normalize_item_key
from .recipe_url_service import normalize_recipe_url_key

ORIGINS = storage.scoped_extractor_data_path("shopping_recipe_origins.json")


def _read():
    try:
        doc = json.loads(Path(ORIGINS).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RuntimeError):
        return {}
    if not isinstance(doc, dict) or doc.get("version") != 1:
        return {}
    return doc["items"] if isinstance(doc.get("items"), dict) else {}


def _references(archived, records, registered):
    if not isinstance(archived, list):
        return []
    seen, result = set(), []
    for entry in archived:
        if not isinstance(entry, dict):
            continue
        key = entry.get("recipe")
        if not isinstance(key, str) or key in seen or key not in registered:
            continue
        record = records.get(key) or {}
        url = record.get("url")
        if not url or record.get("shopping_active") is False or normalize_recipe_url_key(url) != key:
            continue
        seen.add(key)
        # Resolve every link and title against the viewer's current library.
        ref = dict(url=url, label=record.get("name") or "Recipe")
        if entry.get("unit_error") is True:
            ref["unit_error"] = True
            words = entry.get("originals")
            if isinstance(words, list):
                ref["originals"] = [w for w in words if isinstance(w, str) and w.strip()]
        result.append(ref)
    return result


def annotate(rows, projection):
    """Decorate only unclaimed native lines, after all quantity and approval hashes."""
    pending = [(row, i, normalize_item_key(detail.get("ingredient") or row["name"]))
               for row in rows for i, detail in enumerate(row.get("sources", []))
               if detail.get("missing") and not (detail.get("url") or detail.get("addition"))]
    if not pending:
        return
    items = _read()
    if not items:
        return
    if projection is None:
        from .recipe_ingredient_service import load_recipe_ingredients
        from .recipe_url_service import load_recipe_urls
        records, urls = load_recipe_ingredients(), load_recipe_urls()
    else:
        records, urls = projection["records"], projection["urls"]
    registered = {normalize_recipe_url_key(url) for url in urls}
    for row, i, name in pending:
        refs = _references(items.get(name), records, registered)
        if refs:
            # Do not mutate shared cached summaries or the raw selection inputs.
            details = list(row["sources"])
            details[i] = dict(details[i], previous_recipes=refs)
            row["sources"] = details
