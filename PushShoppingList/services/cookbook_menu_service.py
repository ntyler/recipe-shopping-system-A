"""Cookbook-specific menu choices. Source menus and recipes stay in their original workspaces."""
from collections import Counter
import re
from urllib.parse import urlsplit

from flask import url_for

from . import cookbook_service as books
from . import menu_mega_json_service as snapshots
from . import menu_store_service as menus
from .file_lock_service import workspace_write_lock


def menu_pdf_url(log):
    if log.get("local_pdf_path") and log.get("menu_id") and log.get("id"):
        return url_for("menu_bp.view_menu_pdf_route", menu_id=log["menu_id"], log_id=log["id"])
    url = log.get("cloudflare_pdf_url") or ""
    return url if re.match(r"^https?://", url, re.I) else ""


def _import_name(row):
    if row.get("menu_name"):
        return row["menu_name"]
    # Earlier index entries only recorded the cookbook name and source URL.
    name = row.get("restaurant_name") or row.get("cookbook_name")
    if name:
        return re.sub(r"[-_]+", " ", name).strip().title() + " Menu"
    try:
        return urlsplit(row.get("source_url") or "").hostname or "Imported menu"
    except ValueError:
        return "Imported menu"


class MenuCatalog:
    """Index the three kinds of saved menus once per request, keyed by source type and ID."""
    def __init__(self, store, snapshot_index):
        self.store = store
        self.choices = {}
        self.records = {}
        self.originals = {}
        restaurants = {r["id"]: r.get("restaurant_name", "") for r in store.get("restaurants", []) if r.get("id")}
        counts = Counter(item.get("menu_id") for item in store.get("items", []))

        def add(kind, row, name, count=None):
            source_id = row.get("id") or row.get("snapshot_id")
            if not isinstance(source_id, str) or not source_id.strip():
                return
            key = kind + ":" + source_id
            self.records[key] = row
            self.choices[key] = dict(id=key, name=name, count=count,
                                     restaurant=restaurants.get(row.get("restaurant_id")) or row.get("restaurant_name", ""),
                                     date=row.get("saved_at") or row.get("generated_at") or row.get("created_at") or "")
            if row.get("cookbook_id"):
                self.originals.setdefault(row["cookbook_id"], key)

        for row in store.get("menus", []):
            add("menu", row, row.get("menu_title") or "Restaurant menu", counts[row.get("id")])
        for row in snapshots.available_menu_snapshots(snapshot_index):
            add("snapshot", row, _import_name(row), snapshots.safe_int(row.get("item_count")))
        for row in store.get("pdf_logs", []):
            if menu_pdf_url(row):
                add("pdf", row, (row.get("pdf_title") or row.get("menu_title") or "Menu") + " (PDF)")

    def summary(self, book):
        system = books.is_unclassified_cookbook(book)
        original = "" if system else self.originals.get(book["id"], "")
        override = None if system else book.get("menu_link")
        if override == "" and book.get("menu_activation", {}).get("recurring"):
            return dict(menu=True, menuId="", menuName="Closed", menuChoice="")
        choice = self.choices.get(original if override is None else override, {})
        return dict(menu=bool(choice), menuId=choice.get("id", ""), menuName=choice.get("name", ""),
                    menuChoice=override)

    def selected_menu(self, book):
        """Resolve an explicit choice without attaching other cookbook dishes to it."""
        key = book["menu_link"]
        source = self.records[key]
        kind, source_id = key.split(":", 1)
        links = []
        if kind == "pdf":
            return [{"name": self.choices[key]["name"], "url": menu_pdf_url(source)}], []
        if kind == "menu":
            from .active_menu_service import selection, _entry
            from . import menu_version_service as history
            active = selection(book)
            entry = _entry(self.store, active)
            sections = entry["data"]["sections"]
            if active.get("sections"):
                sections = [s for s in sections if s["section_name"] in active["sections"]]
            elif active["mode"] != "fixed" or entry is history.capture(self.store,source_id):
                links.append({"name": self.choices[key]["name"],
                              "url": url_for("menu_bp.menu_view_route", menu_id=source_id)})
            for pdf in history._export_rows(self.store, {entry["key"]:entry}, {source_id:entry}):
                if not active.get("sections") and pdf["base"] == entry["key"] and pdf["href"]:
                    links.append(dict(name=pdf["title"]+" (PDF)", url=pdf["href"]))
        else:
            snapshot = snapshots.load_menu_mega_json_snapshot(source_id) or {}
            sections = (snapshot.get("menu_mega_json") or {}).get("menu", {}).get("sections", [])

        # Only expose existing recipe actions on dishes with an exact cookbook membership.
        members = {row["url"] for row in book["recipes"]}
        by_item = {row["menu_item_id"]: row["url"] for row in book["recipes"] if row.get("menu_item_id")}
        dishes = []
        for section in sections:
            if not isinstance(section, dict):
                continue
            for item in section.get("items") or []:
                if not isinstance(item, dict):
                    continue
                name = item.get("item_name") or item.get("name")
                if not name:
                    continue
                url = item.get("recipe_url") or item.get("url")
                if url not in members:
                    url = by_item.get(item.get("menu_item_id") or item.get("id"), "")
                order = menus.clean_text(item.get("menu_order_url") or item.get("deep_link_url"))
                photo = menus.clean_text(item.get("image_url"))
                extra = dict(spicy=bool(item.get("studio_spicy") or item.get("is_spicy")),
                             dietary=menus.clean_text_list(item.get("dietary_tags")))
                if re.match(r"^(?:https?://|/static/)", photo, re.I):
                    extra.update(image=photo,srcset="")
                dishes.append(dict(name=name, url=url, section=section.get("section_name") or section.get("name") or "Menu",
                                   description=item.get("menu_description") or item.get("description") or "",
                                   price=item.get("menu_price") or item.get("price_text") or item.get("price") or "",
                                   orderUrl=order if re.match(r"^https?://", order, re.I) else "", **extra))
        return links, dishes


def menu_selection(cookbook_id, *, change=None):
    """Validate each selection against the current user's saved sources before committing."""
    with workspace_write_lock("restaurant-sources"), menus.MENU_STORE_LOCK, books.COOKBOOKS_LOCK:
        payload = books.cookbook_card_catalog() if change is None else books.load_cookbooks()
        book = books.find_cookbook(payload, cookbook_id)
        if not book:
            raise LookupError("Cookbook not found.")
        if books.is_unclassified_cookbook(book):
            raise ValueError("Unclassified cannot be linked to a restaurant menu.")
        catalog = MenuCatalog(menus.load_menu_store(), snapshots.load_snapshot_index())
        if change is None:
            return dict(**catalog.summary(book), choices=list(catalog.choices.values()),
                        originalId=catalog.originals.get(cookbook_id, ""))
        if book.get("menu_link") != change["previous_id"]:
            raise ValueError("This menu link changed. Refresh the cookbook and try again.")
        key = change["menu_id"]
        if key and key not in catalog.choices:
            raise ValueError("This menu is unavailable. Choose another saved menu.")
        from .active_menu_service import picker_change
        if not picker_change(book,key,catalog.store):
            if key is None:
                book.pop("menu_link", None)
            else:
                book["menu_link"] = key
        books.save_cookbooks(payload)
        return catalog.summary(book)
