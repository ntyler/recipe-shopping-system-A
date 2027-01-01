"""Small, read-only projections of the current workspace's restaurant menus."""
from collections import Counter, defaultdict
from datetime import datetime
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import url_for

from PushShoppingList.services.cookbook_service import (
    cookbook_card_catalog, cookbook_menu_snapshot_ids, cookbook_recipe_index, is_unclassified_cookbook,
)
from PushShoppingList.services.image_variant_service import local_static_image_variants, remote_cover_card_path
from PushShoppingList.services.menu_store_service import (
    clean_text_list, find_restaurant, get_menu, load_menu_store, restaurant_for,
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


def library_projection():
    store = load_menu_store()
    books = {book["id"]: book for book in cookbook_card_catalog()["cookbooks"]}
    restaurants = {r["id"]: r for r in store["restaurants"] if r.get("id")}
    logs = Counter(log.get("menu_id") for log in store["pdf_logs"])
    items = defaultdict(list)
    for item in store["items"]:
        items[item.get("menu_id")].append(item)
    linked = set()
    cards = []
    covers = {}
    menu_ids = {m.get("id") for m in store["menus"] if m.get("id")}
    metadata = recipe_metadata_reader(len(store["menus"]) + len(books))

    def cover_for(book, dishes):
        key = book.get("id")
        if key and key in covers:
            return covers[key]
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

    def add(menu, book, dishes, *, imported_book=False):
        mid = menu.get("id")
        restaurant = restaurants.get(menu.get("restaurant_id"), {})
        name = menu.get("menu_title") or restaurant.get("restaurant_name") or "Restaurant menu"
        if imported_book:
            if book.get("restaurant_id"):
                restaurant = cookbook_restaurant_source(book, store)
            name = book["name"].replace("-", " ").replace("_", " ").title()
            href = url_for("menu_bp.cookbook_dishes_route", cookbook_id=book["id"])
        else:
            href = url_for("menu_bp.menu_view_route", menu_id=mid)
        cover = cover_for(book, dishes)
        cards.append({
            "href": href, "name": name, "restaurant": restaurant.get("restaurant_name") or "",
            "book": book.get("name") or menu.get("cookbook_name") or "",
            "source": "Cookbook" if imported_book else (menu.get("source_type") or "Menu").replace("_", " ").capitalize().replace("Ai ", "AI "),
            "count": len(dishes), "pdfs": 0 if imported_book else logs[mid],
            "items": [row.get("item_name") or row.get("menu_item_name") or row.get("name") or "" for row in dishes],
            "created": menu.get("created_at"), "updated": menu.get("updated_at"),
            "image": cover.get("card_url") or cover.get("thumb_url") or cover.get("src"),
            "srcset": cover.get("srcset"),
            "edit": url_for("menu_bp.cookbook_menu_builder_route", cookbook_id=book["id"]) if imported_book
                    else url_for("menu_bp.menu_edit_route", menu_id=mid),
            "fromBook": imported_book,
        })

    for menu in store["menus"]:
        if not menu.get("id"):
            continue
        bid = menu.get("cookbook_id")
        linked.add(bid)
        add(menu, books.get(bid, {}), items[menu["id"]])
    for bid, book in books.items():
        if bid not in linked:
            dishes = cookbook_dishes(book)
            if dishes and not any(row.get("menu_id") in menu_ids for row in dishes):
                add({}, book, dishes, imported_book=True)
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
