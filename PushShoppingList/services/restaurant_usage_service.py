"""Page through small, read-only restaurant summaries. Never cache editable recipes."""
from collections import OrderedDict
from hashlib import sha256
import json
import os
from pathlib import Path
from threading import Lock

from . import cookbook_service, durable_document_runtime_service as durable
from . import menu_store_service, recipe_edit_service as edit, recipe_ingredient_service
from . import restaurant_recipe_duplicate_service as duplicates, storage_service as storage
from .recipe_url_service import normalize_recipe_url_key


# Only the latest revision per restaurant. Locks coalesce concurrent loads without
# serializing all accounts behind a single slow workspace.
_catalogs = OrderedDict()
_cache_lock = Lock()
_build_locks = [Lock() for _ in range(32)]


def _stamp(path):
    try:
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_size
    except FileNotFoundError:
        return None


def _revision():
    if durable.durable_backend_mode() not in {"json", "shadow"}:
        return None
    files = [Path(edit.OUTPUT_FOLDER), Path(menu_store_service.MENU_STORE_FILE),
             Path(cookbook_service.COOKBOOKS_FILE), Path(duplicates.DUPLICATE_STATE_FILE),
             Path(recipe_ingredient_service.RECIPE_INGREDIENTS_FILE)]
    stamps = [(str(path), _stamp(path)) for path in files]
    # Include in-place edits as well as directory additions, removals and renames.
    root = storage.extractor_root()
    for directory, suffixes in (
        (files[0], (".json",)),
        (root / "data/uploads/recipe_covers", (".png", ".jpeg", ".jpg", ".webp")),
        (root / "uploads/recipe_covers/remote_previews", (".webp",)),
    ):
        try:
            with os.scandir(directory) as entries:
                stamps.append(sorted((item.name, _stamp(item)) for item in entries
                                     if item.name.lower().endswith(suffixes)
                                     and not item.name.endswith(("__thumb.webp", "__detail.webp"))))
        except FileNotFoundError:
            stamps.append(None)
    return sha256(repr(stamps).encode()).hexdigest()


def _build(restaurant_id):
    index = duplicates.restaurant_recipe_duplicate_index(restaurant_id)
    if not index.get("ok"):
        return index
    data = edit.editable_restaurant_usage(restaurant_id, duplicate_review_index=index["group_by_url"],
                                          project_all=True)
    if not data.get("ok"):
        return data
    data["duplicate_group_count"] = len(index["groups"])
    for row in data["recipes"]:
        group = index["group_by_url"].get(normalize_recipe_url_key(row["url"]))
        if group:
            row.update(duplicate_group_id=group["group_id"], duplicate_group_count=group["count"],
                       duplicate_badge=group["badge_label"])
    return data


def _catalog(restaurant_id):
    owner = (storage.active_user_id(), storage.active_guest_session_id(),
             str(storage.workspace_data_root()), restaurant_id)
    with _build_locks[hash(owner) % len(_build_locks)]:
        stamp = _revision()
        if stamp:
            with _cache_lock:
                cached = _catalogs.get(owner)
                if cached and cached[0] == stamp:
                    _catalogs.move_to_end(owner)
                    return cached
        data = _build(restaurant_id)
        if not data.get("ok"):
            return "", data
        if stamp and stamp == _revision():
            with _cache_lock:
                _catalogs[owner] = stamp, data
                _catalogs.move_to_end(owner)
                while len(_catalogs) > 16:
                    _catalogs.popitem(last=False)
        if not stamp:
            # File timestamps cannot establish freshness for DB-backed metadata.
            stamp = sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
        return stamp, data


def page(restaurant_id, *, page, per_page, query, review_only, current_recipe_url):
    restaurant_id = edit.clean_recipe_menu_text(restaurant_id)
    revision, catalog = _catalog(restaurant_id)
    if not catalog.get("ok"):
        return catalog
    number = max(1, int(page))
    size = max(1, min(100, int(per_page)))
    start = (number - 1) * size
    search = edit.clean_recipe_menu_text(query).casefold()
    current = normalize_recipe_url_key(current_recipe_url)
    rows = catalog["recipes"]
    matches = [row for row in rows if (not review_only or row["review_reason_codes"])
               and (not search or search in (row["title"] + " " + row["cookbook_name"]).casefold())]
    # Copies keep search-specific badges off the cached rows.
    groups = {r.get("duplicate_group_id") for r in matches[:start]}
    visible = []
    for row in matches[start:start + size]:
        item = row.copy()
        group = item.get("duplicate_group_id")
        if group in groups:
            item.pop("duplicate_badge", None)
        groups.add(group)
        visible.append(item)
    return dict(catalog, recipes=visible, page=number, per_page=size, review_only=review_only,
                revision=revision, filtered_recipe_count=len(matches), has_more=start + size < len(matches),
                included_current_recipe=bool(current) and any(
                    normalize_recipe_url_key(row["url"]) == current for row in rows))
