"""Shared menu library cards and cookbook-specific library membership."""
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
import json
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import url_for

from PushShoppingList.services import cookbook_service as cookbooks
from PushShoppingList.services.menu_thumbnail_service import discard_preview, preview_version, renderer_stamp
from PushShoppingList.services.storage_service import active_user_id
from PushShoppingList.services.menu_export_service import retain_exports
from PushShoppingList.services.file_lock_service import workspace_write_lock
from PushShoppingList.services.cookbook_service import (
    cookbook_card_catalog, cookbook_menu_snapshot_ids, cookbook_recipe_index, is_unclassified_cookbook,
)
from PushShoppingList.services.image_variant_service import local_static_image_variants, remote_cover_card_path
from PushShoppingList.services.menu_store_service import (
    MENU_STORE_LOCK, clean_text_list, find_restaurant, get_menu, load_menu_store, restaurant_for, save_menu_store,
)
from PushShoppingList.services.recipe_edit_service import (
    EDITABLE_RESTAURANT_ORDERING_PROVIDER_LABELS, editable_restaurant_ordering_links_from_record,
    editable_restaurant_location, load_recipe_output_metadata, recipe_metadata_reader,
)
from PushShoppingList.services.restaurant_hours_service import WEEKDAYS, normalize_weekly_hours, weekly_hours_to_text
from PushShoppingList.services.recipe_url_service import canonicalize_private_recipe_url
from PushShoppingList.services.recipe_url_service import load_recipe_urls, normalize_recipe_url_key, recipe_cover_image_url


def cookbook_thumbnail(url, *sources):
    """Let the private image endpoint resolve and revalidate local WebP only on demand."""
    for source in sources:
        cover = (source or {}).get("cover_image")
        if not isinstance(cover, dict):
            continue
        src = str(cover.get("url") or "")
        if cover.get("path") or src.startswith("/recipe_cover_image?"):
            thumb = recipe_cover_image_url(url, variant="thumb")
            card = recipe_cover_image_url(url, variant="card")
            return {"card_url": card, "srcset": f"{thumb} 240w, {card} 640w"}
        if src.startswith("/static/"):
            return local_static_image_variants(src, variants=("thumb", "card"))
        if src.startswith("https://") and remote_cover_card_path(src).is_file():
            return {"card_url": recipe_cover_image_url(url, variant="card")}
    return {}


def cookbook_dishes(book):
    # Imported menus can live solely in the cookbook. A hand-entered category
    # (for example Miscellaneous on a regular recipe) is not a restaurant menu.
    return [row for row in book["recipes"] if row.get("menu_id") or row.get("menu_item_id")
            or row.get("menu_order_url") or row.get("source_type", "").startswith("menu_item")]


def _library_sources(store, books):
    """Stable identities for stored menus and the library's cookbook-only fallback cards."""
    sources = {}
    owners = set()
    for menu in store.get("menus", []):
        if menu.get("id"):
            bid = menu.get("cookbook_id")
            owners.add(bid)
            sources["menu:" + menu["id"]] = (menu, books.get(bid, {}), None)
    for bid, book in books.items():
        if bid not in owners:
            dishes = cookbook_dishes(book)
            if dishes and not any("menu:" + (row.get("menu_id") or "") in sources for row in dishes):
                sources["cookbook:" + bid] = ({}, book, dishes)
    return sources


def _associations(sources, books):
    """Keep ownership and the selected restaurant display intact, even after unlinking."""
    links = defaultdict(dict)
    for key, (_, owner, _) in sources.items():
        if owner and not is_unclassified_cookbook(owner):
            links[key][owner["id"]] = owner["name"]
    for book in books.values():
        if is_unclassified_cookbook(book):
            continue
        selected = book.get("menu_link")
        if selected in sources:
            links[selected][book["id"]] = book["name"]
        for key, linked in book.get("linked_menu_overrides", {}).items():
            if key in sources:
                if linked:
                    links[key][book["id"]] = book["name"]
                else:
                    links[key].pop(book["id"], None)
    return links


def linked_menu_count(book, store, catalog):
    # Only inspect fallback dishes for this book and any explicitly linked cookbook cards.
    overrides = book.get("linked_menu_overrides", {})
    books = {b["id"]: b for b in catalog["cookbooks"]
             if b["id"] == book["id"] or overrides.get("cookbook:" + b["id"])}
    links = _associations(_library_sources(store, books), books)
    return sum(book["id"] in members for members in links.values())


def _linkable_book(books, cookbook_id):
    book = books.get(cookbook_id)
    if not book:
        raise LookupError("Cookbook not found.")
    if is_unclassified_cookbook(book):
        raise ValueError("Unclassified cannot have linked menus.")
    return book


def set_menu_link(cookbook_id, key, linked):
    with workspace_write_lock("restaurant-sources"), MENU_STORE_LOCK, cookbooks.COOKBOOKS_LOCK:
        catalog = cookbooks.load_cookbooks()
        books = {b["id"]: b for b in catalog["cookbooks"]}
        book = _linkable_book(books, cookbook_id)
        sources = _library_sources(load_menu_store(), books)
        if key not in sources:
            raise ValueError("This menu is unavailable. Refresh and choose another menu.")
        if not linked:
            from .active_menu_service import guard
            guard(book, {key})
        overrides = book.setdefault("linked_menu_overrides", {})
        if overrides.get(key) is not linked:
            overrides[key] = linked
            cookbooks.save_cookbooks(catalog)


def _delete_revision(menu, logs):
    # Studio revisions do not change when a version is renamed or a PDF is added.
    identity = [menu.get(field) for field in ("id", "revision", "updated_at", "menu_title", "version_name")]
    identity.append(sorted(log.get("id") or "" for log in logs))
    return sha256(json.dumps(identity).encode()).hexdigest()[:24]


def delete_saved_menu(menu_id, revision):
    """Remove one stored menu and its references, never the recipes or exported files."""
    with workspace_write_lock("restaurant-sources"), MENU_STORE_LOCK, cookbooks.COOKBOOKS_LOCK:
        store = load_menu_store()
        menu = next((row for row in store["menus"] if row.get("id") == menu_id), None)
        if not menu:
            raise LookupError("This menu no longer exists. Refresh your menus.")
        logs = [log for log in store["pdf_logs"] if log.get("menu_id") == menu_id]
        if revision != _delete_revision(menu, logs):
            raise ValueError("This menu has changed. Refresh and review it before deleting.")

        key = "menu:" + menu_id
        selections = {key}
        selections.update("pdf:" + log["id"] for log in logs if log.get("id"))
        from .menu_version_service import remove_menu
        remove_menu(store, menu_id)
        retain_exports(store, logs)
        store["menus"].remove(menu)
        for field in ("sections", "items", "pdf_logs"):
            store[field] = [row for row in store[field] if row.get("menu_id") != menu_id]

        catalog = cookbooks.load_cookbooks()
        updated = []
        from .active_menu_service import guard
        for book in catalog["cookbooks"]:
            changes = dict(book)
            guard(book, selections)
            if book.get("menu_link") in selections:
                changes.pop("menu_link")
            links = dict(book.get("linked_menu_overrides", {}))
            links.pop(key, None)
            # Deleting the last saved design must not silently link a recipe-only card in its place.
            if book["id"] == menu.get("cookbook_id"):
                fallback = "cookbook:" + book["id"]
                if fallback in _library_sources(store, {book["id"]: book}):
                    links.setdefault(fallback, False)
            if links:
                changes["linked_menu_overrides"] = links
            else:
                changes.pop("linked_menu_overrides", None)
            updated.append(changes)

        changed = updated != catalog["cookbooks"]
        if changed:
            cookbooks.save_cookbooks(dict(catalog, cookbooks=updated))
        try:
            save_menu_store(store)
        except Exception:
            if changed:
                cookbooks.save_cookbooks(catalog)
            raise
    from . import menu_monitor_service as monitoring
    monitoring.discard(key)
    discard_preview(menu_id)


def library_projection(cookbook_id=None, *, available=False):
    store = load_menu_store()
    books = {book["id"]: book for book in cookbook_card_catalog()["cookbooks"]}
    if cookbook_id is not None:
        _linkable_book(books, cookbook_id)
    sources = _library_sources(store, books)
    associations = _associations(sources, books)
    from .active_menu_service import card_states
    states = {} if available else card_states(books.values(),store)
    restaurants = {r["id"]: r for r in store["restaurants"] if r.get("id")}
    logs = defaultdict(list)
    for log in store["pdf_logs"]:
        logs[log.get("menu_id")].append(log)
    viewer = active_user_id()
    items = defaultdict(list)
    from . import menu_monitor_service as monitoring
    monitors = monitoring.load() if viewer and not available else {}
    for item in store["items"]:
        items[item.get("menu_id")].append(item)
    from . import menu_service_hours as hours
    groups = defaultdict(list)
    grouped_items = defaultdict(list)
    for item in store["items"]:
        grouped_items[item.get("menu_section_id")].append(item)
    for section in store["sections"]:
        groups[section.get("menu_id")].append(dict(section, items=grouped_items[section.get("id")]))
    menu_ids = {m["id"] for m in store["menus"] if m.get("id")}
    cards = []
    covers = {}
    stamp = None
    # The association picker only needs labels and counts, never recipe image metadata.
    metadata = None if available else recipe_metadata_reader(len(sources))

    def cover_for(book, dishes):
        key = book.get("id")
        if key and key in covers:
            return covers[key]
        if viewer and book.get("cover_id"):
            return {"src": url_for("main_bp.cookbook_banner_route", cookbook_id=key,
                                   viewer_user_id=viewer, v=book["cover_id"])}
        cover = {}
        for row in book.get("recipes") or dishes:
            url = row.get("url") or row.get("recipe_url")
            if url:
                cover = cookbook_thumbnail(url, row) or cookbook_thumbnail(url, metadata(url))
            if cover:
                break
        if key:
            covers[key] = cover
        return cover

    for key, (menu, book, imported) in sources.items():
        members = associations[key]
        is_linked = cookbook_id in members
        if cookbook_id is not None and (is_linked if available else not is_linked):
            continue
        mid = menu.get("id")
        imported_book = imported is not None
        dishes = imported if imported_book else items[mid]
        restaurant = restaurants.get(menu.get("restaurant_id"), {})
        name = menu.get("menu_title") or restaurant.get("restaurant_name") or "Restaurant menu"
        if imported_book:
            if book.get("restaurant_id"):
                restaurant = cookbook_restaurant_source(book, store)
            name = book["name"].replace("-", " ").replace("_", " ").title()
            href = url_for("menu_bp.cookbook_dishes_route", cookbook_id=book["id"])
        else:
            href = url_for("menu_bp.menu_view_route", menu_id=mid)
        version_name = menu.get("version_name") or ""
        theme = (menu.get("studio") or {}).get("theme")
        design = {"forest": "Botanical", "parchment": "Classic", "midnight": "Midnight",
                  "wine": "Garnet", "source": "Original design"}.get(theme, "")
        if available:
            cards.append(dict(id=key, name=name, restaurant=restaurant.get("restaurant_name") or "",
                              book=book.get("name", ""), count=len(dishes), created=menu.get("created_at"),
                              versionName=version_name, design=design))
            continue
        history = sorted(logs[mid], key=lambda log: log.get("generated_at") or log.get("created_at") or "",
                         reverse=True) if mid else []
        if menu.get("studio") and stamp is None:
            stamp = renderer_stamp()
        version = preview_version(menu, history, stamp=stamp) if mid else ""
        cover = cover_for(book, dishes)
        if imported_book:
            edit = url_for("menu_bp.cookbook_menu_builder_route", cookbook_id=book["id"])
        elif menu.get("studio") and book:
            edit = url_for("menu_bp.cookbook_menu_builder_route", cookbook_id=book["id"], menu=mid)
        else:
            edit = url_for("menu_bp.menu_edit_route", menu_id=mid)
        candidate, sections = hours.cookbook_source(book, dishes) if imported_book else (menu, groups[mid])
        destinations = []
        if dishes and not (imported_book and candidate["id"] in menu_ids):
            for bid in members or [""]:
                owner = books.get(bid, {})
                assigned = restaurants.get(owner.get("restaurant_id"))
                pending = hours.proposals(candidate, sections, restaurant, owner, assigned)
                if pending:
                    destinations.append(dict(book=bid, count=len(pending),
                                             changed=any(p["previous"] is not None for p in pending)))
        cards.append({
            "id": key, "books": list(members.values()),
            "monitor": monitoring.summary(monitors.get(key)) if viewer else None,
            "monitorUrl": url_for("menu_bp.menu_monitor",viewer_user_id=viewer) if viewer else "",
            "suggestions": destinations, "scheduleMenu": "menu:" + candidate["id"],
            "activations": states.get(key, []),
            "restaurantId": menu.get("restaurant_id") or "",
            "cookbookId": menu.get("cookbook_id") or "",
            "versionName": version_name, "design": design,
            "rename": url_for("menu_bp.menu_version_name", menu_id=mid, viewer_user_id=viewer) if mid else "",
            "delete": url_for("menu_bp.delete_menu_route", menu_id=mid, viewer_user_id=viewer) if mid and viewer else "",
            "revision": _delete_revision(menu, history) if mid else "",
            "preview": url_for("menu_bp.menu_thumbnail", menu_id=mid, v=version) if version else "",
            "compare": url_for("menu_bp.menu_comparison", menu_id=mid) if version else "",
            "history": url_for("menu_bp.menu_versions", menu_id=mid, viewer_user_id=viewer) if mid else "",
            "href": href, "name": name, "restaurant": restaurant.get("restaurant_name") or "",
            "book": book.get("name") or menu.get("cookbook_name") or "",
            "source": "Cookbook" if imported_book else (menu.get("source_type") or "Menu").replace("_", " ").capitalize().replace("Ai ", "AI "),
            "count": len(dishes), "pdfs": len(history),
            "items": [row.get("item_name") or row.get("menu_item_name") or row.get("name") or "" for row in dishes],
            "created": menu.get("created_at"), "updated": menu.get("updated_at"),
            "image": cover.get("card_url") or cover.get("thumb_url") or cover.get("src"),
            "srcset": cover.get("srcset"),
            "edit": edit,
            "fromBook": imported_book,
        })

    return cards


def cookbook_menu_detail(cookbook_id):
    book = next((b for b in cookbook_card_catalog()["cookbooks"] if b["id"] == cookbook_id), None)
    rows = cookbook_dishes(book) if book else []
    if not rows:
        return None
    groups = {name: [] for name in book.get("menu_section_order", [])}
    for row in rows:
        groups.setdefault(row.get("menu_section") or "Menu", []).append({
            "id": row["url"], "recipe_url": row["url"], "item_name": row.get("menu_item_name") or row["name"],
            "menu_price": row.get("menu_price"), "menu_description": row.get("menu_description") or row.get("description"),
            "menu_order_url": row.get("menu_order_url") or row.get("deep_link_url"),
        })
    return {
        "menu": {"menu_title": book["name"].replace("-", " ").replace("_", " ").title(),
                 "cookbook_id": book["id"], "cookbook_name": book["name"]},
        "restaurant": cookbook_restaurant_source(book, load_menu_store()) if book.get("restaurant_id") else {},
        "pdf_logs": [],
        "sections": [{"id": str(i), "section_name": name, "items": items}
                     for i, (name, items) in enumerate(groups.items()) if items],
    }


def external_url(value):
    try:
        parts = urlsplit(value or "")
        return value if parts.scheme in ("http", "https") and parts.hostname else ""
    except ValueError:
        return ""


def restaurant_status(weekly, zone):
    """Report scheduled hours only when we can determine the restaurant's local day."""
    if not zone or not weekly:
        return ""
    try:
        now = datetime.now(ZoneInfo(str(zone)))
    except (ZoneInfoNotFoundError, ValueError):
        return ""
    time = now.strftime("%H:%M")
    today = weekly.get(WEEKDAYS[now.weekday()], {})
    yesterday = weekly.get(WEEKDAYS[now.weekday() - 1], {})
    for slot in yesterday.get("ranges", []):
        if slot["closes"] < slot["opens"] and time < slot["closes"]:
            return "Open now"
    for slot in today.get("ranges", []):
        if slot["opens"] <= time and (time < slot["closes"] or slot["closes"] < slot["opens"]):
            return "Open now"
    if all(day.get("closed") or day.get("ranges") for day in (today, yesterday)):
        return "Closed"
    return ""


def cookbook_restaurant_index(store, metadata):
    """Index the directory and menus once for the entire cookbook grid."""
    directory = {row["id"]: row for row in store.get("restaurants", []) if row.get("id")}
    by_book = defaultdict(set)
    for menu in store.get("menus", []):
        if menu.get("cookbook_id") and menu.get("restaurant_id"):
            by_book[menu["cookbook_id"]].add(menu["restaurant_id"])

    def lookup(book):
        return cookbook_restaurant_source(book, store, directory=directory,
                                          menu_ids=by_book.get(book["id"], set()), metadata=metadata)
    return lookup


def cookbook_restaurant_source(book, store, *, directory=None, menu_ids=None, metadata=None):
    """A deliberate cookbook assignment takes precedence over imported sources."""
    if is_unclassified_cookbook(book):
        return {}
    if book.get("restaurant_id"):
        ids = {book["restaurant_id"]}
    else:
        if menu_ids is None:
            menu_ids = {menu["restaurant_id"] for menu in store.get("menus", [])
                        if menu.get("cookbook_id") == book["id"] and menu.get("restaurant_id")}
        ids = menu_ids | {row["restaurant_id"] for row in book["recipes"] if row.get("restaurant_id")}
    if len(ids) == 1:
        rid = ids.pop()
        restaurant = directory.get(rid, {}) if directory is not None else restaurant_for(store, rid)
    elif not ids and len(cookbook_menu_snapshot_ids(book)) == 1:
        # URL imports can have a snapshot but no saved menu or restaurant ID.
        row = next(row for row in book["recipes"] if row.get("menu_mega_snapshot_id")
                   or row.get("parent_menu_snapshot_id") or row.get("menu_snapshot_id"))
        saved = (metadata or load_recipe_output_metadata)(row["url"]) or {}
        restaurant = find_restaurant(store, source_url=saved.get("source_menu_url")) or {
            "restaurant_name": saved.get("restaurant_name"),
            "restaurant_website_url": saved.get("restaurant_website_url"),
            "cuisine_tags": saved.get("restaurant_cuisine_tags"),
        }
    else:
        return {}

    return {} if restaurant.get("archived_at") or restaurant.get("merged_into") else restaurant


def restaurant_details(restaurant):
    if not restaurant:
        return {}
    links = []
    website = external_url(restaurant.get("restaurant_website_url"))
    if website:
        links.append({"name": "Website", "url": website})
    for link in editable_restaurant_ordering_links_from_record(restaurant):
        url = external_url(link["url"])
        if not link["is_active"] or not url or url == website:
            continue
        label = link.get("provider_name") or EDITABLE_RESTAURANT_ORDERING_PROVIDER_LABELS[link["provider"]]
        links.append({"name": "Order online" if label in ("Other", "Official Online Ordering") else label,
                      "url": url})
    weekly = normalize_weekly_hours(restaurant.get("weekly_hours"))
    phone = str(restaurant.get("phone") or "").strip()
    logo = str(restaurant.get("logo_url") or restaurant.get("logo") or "").strip()
    state = restaurant.get("state") or restaurant.get("state_or_region")
    info = {
        "location": ", ".join(filter(None, [restaurant.get("city"), state])),
        "address": editable_restaurant_location(restaurant),
        "phone": phone if sum(c.isdigit() for c in phone) >= 7 else "",
        "hours": restaurant.get("hours_text") or weekly_hours_to_text(weekly, restaurant.get("hours_notes")),
        "status": restaurant_status(weekly, restaurant.get("time_zone") or restaurant.get("timezone")),
        "logo": canonicalize_private_recipe_url(logo) if logo.startswith("/restaurant_source_logo?") else external_url(logo),
        "hero": external_url(restaurant.get("hero_image_url")),
    }
    return {
        "name": restaurant.get("restaurant_name") or "",
        "cuisines": clean_text_list(restaurant.get("cuisine_tags")),
        "links": links,
        **{key: value for key, value in info.items() if value},
    }


def _dish_identity(url, record):
    """Imports store both IDs on the cookbook entry or in the recipe's source URL."""
    mid, item_id = record.get("menu_id"), record.get("menu_item_id")
    if mid and item_id:
        return mid, item_id
    query = parse_qs(urlsplit(url).query)
    menus, dishes = query.get("menu_id", []), query.get("menu_item_id", [])
    if len(menus) == len(dishes) == 1 and mid in (None, "", menus[0]) and item_id in (None, "", dishes[0]):
        return menus[0], dishes[0]
    return None, None


def menu_recipe_links(detail):
    """Resolve staged imports by stable menu and item IDs, without scanning recipe files."""
    items = [item for section in detail["sections"] for item in section["items"]]
    menu_id = detail.get("menu", {}).get("id")
    links = {item["id"]: item["recipe_url"] for item in items if item.get("recipe_url")}
    if not items:
        return {}

    # A generated recipe can exist even when the original restaurant listing
    # has no recipe_url. Prefer explicit links, and never guess between matches.
    catalog = cookbook_recipe_index()["records_by_key"]
    registered = {normalize_recipe_url_key(url): url for url in load_recipe_urls()}
    for key, record in catalog.items():
        registered.setdefault(key, record["url"])
    for item_id, url in links.items():
        try:
            links[item_id] = registered.get(normalize_recipe_url_key(url), url)
        except ValueError:
            links[item_id] = ""
    missing = {item["id"] for item in items} - links.keys()
    if not menu_id or not missing:
        return links
    by_item = defaultdict(list)
    for key, link in registered.items():
        mid, item_id = _dish_identity(link, catalog.get(key, {}))
        if mid == menu_id and item_id in missing:
            by_item[item_id].append(link)
    links.update({item_id: matches[0] for item_id, matches in by_item.items() if len(matches) == 1})
    return links


def menu_selection_scope(menu_key):
    """Rebuild the authorized menu from its ID, including cookbook-backed menus."""
    kind, _, identifier = menu_key.partition(":")
    if not identifier or kind not in ("book", "menu"):
        return {}, set()
    detail = cookbook_menu_detail(identifier) if kind == "book" else get_menu(identifier)
    if not detail:
        return {}, set()
    links = menu_recipe_links(detail)
    return detail["menu"], {normalize_recipe_url_key(link) for link in links.values() if link}


def menu_move_sources(menu_key, viewer, links, catalog):
    """Revalidate at commit and only remove the copy belonging to this menu."""
    from .recipe_library_cart import collection_records

    menu, allowed = menu_selection_scope(menu_key)
    requested, records = collection_records(viewer, links, include_library=True, allowed_keys=allowed)
    if not menu or any(key not in records for key in requested.values()):
        raise ValueError("The menu changed. Refresh it and review your selection.")

    origins, snapshots = {}, {}
    for book in catalog["cookbooks"]:
        for row in book["recipes"]:
            key = normalize_recipe_url_key(row["url"])
            if key not in records:
                continue
            if book["id"] == menu.get("cookbook_id") or (
                not menu.get("cookbook_id") and row.get("menu_id") == menu.get("id")
            ):
                origins[key], snapshots[key] = book["id"], row
            elif is_unclassified_cookbook(book) and key not in origins:
                origins[key], snapshots[key] = book["id"], row
            else:
                snapshots.setdefault(key, row)
    for key, (url, saved) in records.items():
        snapshots.setdefault(key, dict(saved, url=url, name=saved.get("recipe_title") or url))
    return origins, snapshots


def item_projection(detail):
    """Project just the fields used in the dish browser, never full stored records."""
    links = menu_recipe_links(detail)
    result = []
    for section in detail["sections"]:
        rows = []
        for item in section["items"]:
            tags = list(item.get("dietary_tags") or [])
            if item.get("is_spicy") or item.get("spice_level") not in (None, "", "none"):
                tags.insert(0, "Spicy")
            if item.get("chef_recommended"):
                tags.append("Chef Recommended")
            if item.get("studio_origin") == "estimate":
                tags.append("Estimated price")
            rows.append({
                "id": item["id"], "name": item.get("item_name") or "Menu item",
                "description": item.get("menu_description") or "", "price": item.get("menu_price") or "",
                "tags": tags, "order": external_url(item.get("menu_order_url")),
                "recipe": links.get(item["id"], ""),
            })
        result.append({"id": section["id"], "name": section["section_name"],
                       "description": section.get("section_description") or "", "items": rows})
    return result
