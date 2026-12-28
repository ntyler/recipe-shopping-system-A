"""Public source attribution shared by the recipe header and both PDF paths."""
from contextvars import ContextVar
from urllib.parse import urlsplit

from flask import g, has_request_context

from . import menu_store_service as menus, storage_service as storage


# Library PDF checks share one read of the workspace menu document. The recipe
# editor already has this document, so it can supply the same names for free.
scan_names = ContextVar("recipe_source_names", default=None)


def _scope():
    return storage.active_user_id(), str(menus.MENU_STORE_FILE)


def master_id(record):
    if record.get("archived_at") or record.get("merged_into"):
        return ""
    return str(record.get("id") or "").strip()


def remember_restaurants(store):
    names = {ident: row.get("restaurant_name", "") for row in store.get("restaurants", [])
             if (ident := master_id(row))}
    if has_request_context():
        g.recipe_restaurant_names = (_scope(), names)
    return names


def _restaurant_name(recipe, ident):
    if not ident:
        return ""
    owner = _scope()
    if not owner[0] or recipe.get("owner_user_id") not in (None, "", owner[0]):
        return ""
    cache = scan_names.get()
    if cache is not None:
        if owner not in cache:
            cache[owner] = remember_restaurants(menus.load_menu_store())
        return cache[owner].get(ident)
    if has_request_context():
        scope, names = getattr(g, "recipe_restaurant_names", (None, {}))
        if scope == owner:
            return names.get(ident)
    return remember_restaurants(menus.load_menu_store()).get(ident)


def _web(value):
    try:
        url = urlsplit(value)
        if (url.scheme in ("http", "https") and url.hostname and not url.username and not url.password
                and url.port != 0 and "\\" not in value and not any(char.isspace() for char in value)):
            return value
    except ValueError:
        pass
    return ""


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def describe(recipe, draft=None):
    """Return printable values only. Never construct a record link from an import."""
    metadata = recipe.get("source_metadata")
    metadata = metadata if isinstance(metadata, dict) else {}

    def field(*keys):
        for key in keys:
            value = _text(recipe.get(key)) or _text(metadata.get(key))
            if value:
                return value
        return ""

    source_type = field("source_type").lower()
    draft = draft or {}
    edits = draft.get("source_edits")
    association = edits.get("association") if isinstance(edits, dict) else None
    if isinstance(association, dict) and "restaurant_id" in association:
        restaurant = _text(_restaurant_name(recipe, _text(association["restaurant_id"])))
    else:
        restaurant = _text(_restaurant_name(recipe, field("restaurant_id"))) or field("restaurant_name")
    original = _text(recipe.get("source_url"))
    # A deliberately cleared source stays blank. Older imports often have a
    # non-web recipe ID and keep the original link in the menu item field.
    if "source_url" in draft and (draft["source_url"] != original or "document_source_url" in recipe):
        link = _web(_text(draft["source_url"]))
    elif "document_source_url" in recipe:
        link = _web(_text(recipe["document_source_url"]))
    else:
        link = _web(original) or _web(field("menu_item_url", "source_display_url"))

    kind, name = "", ""
    if restaurant:
        kind, name = "restaurant", restaurant
    elif field("source_store_name") or source_type in {"store", "grocery_store"}:
        kind, name = "store", field("source_store_name", "store_name", "source_name")
    elif field("source_cookbook_name") or source_type in {"cookbook", "cookbook_recipe", "cookbook_item_inferred"}:
        kind, name = "cookbook", field("source_cookbook_name", "source_name", "cookbook_name")
    elif source_type in {"personal", "manual", "user_created"} or original.startswith("manual://"):
        kind, name = "creator", field("created_by_name", "creator_name", "author_name", "author", "recipe_author")
        if not name and isinstance(recipe.get("author"), dict):
            name = _text(recipe["author"].get("name"))
    elif field("website_name", "site_name") or source_type in {"web", "website", "url"}:
        kind, name = "website", field("website_name", "site_name", "source_name")
    elif field("source_name"):
        kind, name = "source", field("source_name")
    if not name and link:
        kind = "website"
    return {"kind": kind if name or link else "", "name": name, "url": link}
