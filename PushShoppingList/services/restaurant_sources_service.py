"""Workspace restaurant directory. The menu store owns the shared records."""
from collections import defaultdict, OrderedDict
from hashlib import sha256
import json
from pathlib import Path
from threading import Lock

from . import cookbook_service as books, durable_document_runtime_service as durable
from . import menu_store_service as menus, recipe_edit_service as edit
from . import restaurant_usage_service as usage, storage_service as storage
from .file_lock_service import workspace_write_lock
from .recipe_url_service import normalize_recipe_url_key

_cache = OrderedDict()
_lock = Lock()
_build = [Lock() for _ in range(16)]
clean = edit.clean_recipe_menu_text


class SourceError(ValueError):
    pass


def _keys(row):
    normalize = edit.editable_restaurant_match_text
    phone = edit.editable_restaurant_phone_key(row.get("phone"))
    domain = edit.editable_restaurant_url_domain(row.get("restaurant_website_url") or row.get("website_url"))
    return {
        "name": normalize(row.get("restaurant_name")),
        "phone": phone if len(phone) >= 7 else "",
        "address": normalize(row.get("address_line") or row.get("full_address")),
        "domain": domain,
        "location": normalize(" ".join((clean(row.get("city")), clean(row.get("state") or row.get("state_or_region"))))),
        "menu": menus.menu_source_identity_key(row.get("menu_url") or row.get("source_menu_url")),
    }


def _index(store, records):
    sources = {r["id"]: r for r in store["restaurants"] if r.get("id")}
    by_menu = defaultdict(list)
    for menu in store["menus"]:
        by_menu[menu.get("restaurant_id")].append(menu)
    by_key = defaultdict(set)
    peers = defaultdict(set)
    for rid, source in sources.items():
        if source.get("archived_at"):
            continue
        keys = _keys(source)
        for key, value in keys.items():
            if value:
                by_key[key, value].add(rid)
        for menu in by_menu[rid]:
            value = menus.menu_source_identity_key(menu.get("source_url"))
            if value:
                by_key["menu", value].add(rid)
        # A common chain domain on its own is insufficient evidence.
        if keys["domain"] and keys["location"]:
            by_key["local_domain", (keys["domain"], keys["location"])].add(rid)
    for (key, value), ids in by_key.items():
        if key in ("domain", "location") or len(ids) < 2:
            continue
        for rid in ids:
            peers[rid].update(ids - {rid})

    titles = defaultdict(set)
    cookbook_names = {}
    cookbook_ids = defaultdict(set)
    for book in books.normalize_cookbooks_payload(books.load_cookbooks_raw_payload(), choices_only=True)["cookbooks"]:
        if not book.get("id"):
            continue
        cookbook_names[book["id"]] = book.get("name")
        if book.get("restaurant_id"):
            titles[book["restaurant_id"]].add(book["id"])
        for item in book.get("recipes", []):
            if item.get("restaurant_id"):
                titles[item["restaurant_id"]].add(book["id"])
            url = normalize_recipe_url_key(item.get("url"))
            if url:
                cookbook_ids[url].add(book["id"])

    linked = defaultdict(set)
    ambiguous = defaultdict(set)
    legacy = defaultdict(set)
    for record in records:
        data = record["data"]
        rid = edit.recipe_menu_relation_value(data, "restaurant_id")
        matches = {rid} if rid else set()
        if not rid:
            # Prefilter legacy candidates, then use the recipe editor's confidence rules.
            candidate = edit.editable_restaurant_usage_reference_values(data)
            possible = set()
            for key, value in _keys(candidate).items():
                if value and key != "location":
                    possible.update(by_key[key, value])
            for url in edit.recipe_menu_source_url_candidates(data):
                possible.update(by_key["menu", menus.menu_source_identity_key(url)])
            clear = set()
            for key in possible:
                kind, _ = edit.editable_restaurant_usage_match(
                    data, sources[key], menu=edit.editable_restaurant_menu_for(store, key)
                )
                if kind == "legacy_clear":
                    clear.add(key)
                elif kind == "legacy_ambiguous":
                    ambiguous[key].add(record["identity"])
            for key in clear:
                if peers[key] & clear:
                    ambiguous[key].add(record["identity"])
                else:
                    matches.add(key)
                    legacy[key].add(record["identity"])
        for key in matches:
            linked[key].add(record["identity"])
            titles[key].update(cookbook_ids[normalize_recipe_url_key(record["url"])])

    referenced = {item.get("restaurant_id") for group in ("sections", "items", "pdf_logs")
                  for item in store[group]}
    rows = []
    for rid, source in sources.items():
        linked_menus = by_menu[rid]
        for menu in linked_menus:
            if menu.get("cookbook_id") in cookbook_names:
                titles[rid].add(menu["cookbook_id"])
        skipped = source.get("source_decisions") or {}
        duplicates = sorted(peer for peer in peers[rid] if peer not in skipped
                            and rid not in (sources[peer].get("source_decisions") or {}))
        website = clean(source.get("restaurant_website_url") or source.get("website_url"))
        address = edit.editable_restaurant_location(source)
        name = clean(source.get("restaurant_name"))
        missing = [label for label, value in (("Name", name), ("Website", website), ("Address", address)) if not value]
        review = missing or duplicates or ambiguous[rid] or legacy[rid]
        status = "Archived" if source.get("archived_at") else ("Needs review" if review else "Active")
        rows.append(dict(
            id=rid, name=name, city=clean(source.get("city")), state=clean(source.get("state") or source.get("state_or_region")),
            address=address, phone=clean(source.get("phone")), website=website,
            logo=edit.canonicalize_private_recipe_url(clean(source.get("logo_url") or source.get("logo"))),
            rating=clean(source.get("rating")), status=status, missing=missing, duplicates=duplicates,
            updated=source.get("updated_at") or source.get("imported_at") or source.get("created_at"),
            menu=clean(source.get("menu_url") or source.get("source_menu_url")
                       or next((m.get("source_url") for m in linked_menus if m.get("source_url")), "")),
            menus=[dict(id=m.get("id"), name=m.get("menu_title") or "Menu", url=m.get("source_url")) for m in linked_menus],
            recipes=len(linked[rid]), ambiguous=len(ambiguous[rid]), legacy=len(legacy[rid]),
            cookbooks=[dict(id=key, name=cookbook_names[key]) for key in sorted(titles[rid])],
            revision=_version(source), merged_into=source.get("merged_into"),
            in_use=bool(linked[rid] or linked_menus or titles[rid] or ambiguous[rid] or rid in referenced),
        ))
    return dict(ok=True, sources=sorted(rows, key=lambda item: (item["name"].casefold(), item["id"])))


def catalog():
    owner = (storage.active_user_id(), storage.active_guest_session_id(), str(storage.workspace_data_root()))
    with _build[hash(owner) % len(_build)]:
        stamp = usage._revision()
        with _lock:
            cached = _cache.get(owner)
            if stamp and cached and stamp == cached[0]:
                _cache.move_to_end(owner)
                return cached[1]
        result = _index(menus.load_menu_store(), edit.editable_restaurant_usage_recipe_records(links_only=True))
        if stamp and stamp == usage._revision():
            with _lock:
                _cache[owner] = (stamp, result)
                while len(_cache) > 16:
                    _cache.popitem(last=False)
        return result


# Related values move together. Keep identifiers, file provenance and audits out of field choices.
_FIELD_GROUPS = {
    "name": ("restaurant_name",),
    "website": ("restaurant_website_url", "website_url"),
    "menu": ("source_menu_url", "menu_url"),
    "location": ("address_line", "full_address", "city", "state", "state_or_region",
                 "postal_code", "country", "latitude", "longitude"),
    "logo": ("logo_url", "logo", "logo_path"),
    "hours": ("weekly_hours", "hours_text", "hours_notes", "raw_hours_data"),
    "phone": ("phone",),
    "rating": ("rating", "rating_count"),
    "notes": ("restaurant_note", "restaurant_notes"),
    "operating status": ("current_status",),
    "social links": ("social_links", "social_urls"),
    "ordering links": ("ordering_links", "ordering_provider_urls", "ordering_providers"),
    "rewards": ("rewards_text",),
    "promotions": ("promotions",),
    "cuisine": ("cuisine_tags",),
    "allergy information": ("allergy_information_note",),
    "online payment": ("online_payment_available", "online_payment"),
    "online ordering": ("online_ordering_available", "online_ordering"),
    "delivery": ("delivery_available", "delivery"),
    "pickup": ("pickup_available",),
    "reservations": ("reservation_available",),
}

def _values(record, fields):
    return {key: record[key] for key in fields if record.get(key) not in (None, "", [], {})}


def _version(value):
    return sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def _audit(source, action, **details):
    now = menus.utc_now_iso()
    source["updated_at"] = now
    source.setdefault("source_history", []).append(dict(
        action=action, at=now, user=storage.active_user_id(), **details,
    ))


def _check(target, data):
    if data.get("confirmed") is not True or data.get("revision") != _version(target):
        raise SourceError("The source has changed. Reopen it and confirm again.")


def _merge(store, primary, other, data):
    if durable.durable_backend_mode() != "json":
        raise SourceError("Merging is only available with transactional file backups in JSON mode.")
    first, second = primary["id"], other["id"]
    conflicts, automatic = {}, []
    for group, fields in _FIELD_GROUPS.items():
        left, right = _values(primary, fields), _values(other, fields)
        if right and not left:
            automatic.append(group)
        elif right and left != right:
            # Never send local upload paths to the browser.
            conflicts[group] = [
                {k: v for k, v in row.items() if k != "logo_path"} for row in (left, right)
            ]

    records = _checked_records()
    affected = [r for r in records if any(row.get("restaurant_id") == second
                for row in (r["data"], edit.recipe_menu_source_metadata(r["data"])))]
    moved = {key: [r for r in store[key] if r.get("restaurant_id") == second]
             for key in ("menus", "sections", "items", "pdf_logs")}
    impact = {key: len(rows) for key, rows in moved.items()}
    impact["recipes"] = len({r["identity"] for r in affected})
    keys = {normalize_recipe_url_key(r["url"]) for r in affected if r.get("url")}
    linked_books = {menu.get("cookbook_id") for menu in moved["menus"] if menu.get("cookbook_id")}
    impact["cookbooks"] = sum(
        1 for book in books.cookbook_recipe_index()["cookbooks"]
        if book.get("restaurant_id") == second or book.get("id") in linked_books or any(
            item.get("restaurant_id") == second or normalize_recipe_url_key(item.get("url")) in keys
            for item in book.get("recipes", [])
        )
    )
    revision = _version([first, second, store, usage._revision()])
    if data["action"] == "preview":
        return dict(ok=True, conflicts=conflicts, automatic=automatic, impact=impact, revision=revision)
    if data.get("confirmed") is not True or revision != data.get("revision"):
        raise SourceError("The sources or their links changed. Preview the merge again.")
    choices = data.get("choices")
    if (not isinstance(choices, dict) or set(choices) != set(conflicts)
            or any(value not in (first, second) for value in choices.values())):
        raise SourceError("Choose which value to keep for every conflict.")
    before = {}
    for group in automatic + [key for key, rid in choices.items() if rid == second]:
        fields = _FIELD_GROUPS[group]
        before[group] = _values(primary, fields)
        for field in fields:
            primary.pop(field, None)
        primary.update(_values(other, fields))
    for collection in moved.values():
        for item in collection:
            item["restaurant_id"] = first
    for prior in store["restaurants"]:
        if prior.get("merged_into") == second:
            prior["merged_into"] = first
    other.update(archived_at=menus.utc_now_iso(), merged_into=first)
    _audit(other, "merged", target=first)
    _audit(primary, "merge", previous=before, merged_id=second, impact=impact, choices=choices)

    # Preserve raw recipe fields, including menu-item URLs, fractions and original provenance.
    changes = {}
    cookbook_path = Path(books.COOKBOOKS_FILE)
    if cookbook_path.is_file():
        original = cookbook_path.read_bytes()
        try:
            cookbook_store = json.loads(original.decode("utf-8-sig"))
        except ValueError as exc:
            raise SourceError("Cannot verify cookbook links.") from exc
        if cookbook_path.is_symlink() or not isinstance(cookbook_store, dict):
            raise SourceError("Cannot verify cookbook links.")
        for book in cookbook_store.get("cookbooks", []):
            if book.get("restaurant_id") == second:
                book["restaurant_id"] = first
                changes[cookbook_path] = (original, cookbook_store)
            for entry in book.get("recipes", []):
                if isinstance(entry, dict) and entry.get("restaurant_id") == second:
                    entry["restaurant_id"] = first
                    changes[cookbook_path] = (original, cookbook_store)
    for record in affected:
        path = record["path"]
        original = path.read_bytes()
        document = json.loads(original.decode("utf-8-sig"))
        if path.is_symlink() or document != record["data"]:
            raise SourceError("A recipe changed. Preview the merge again.")
        for obj in (document, edit.recipe_menu_source_metadata(document)):
            if obj.get("restaurant_id") == second:
                obj["restaurant_id"] = first
        changes[path] = (original, document)

    written = {}
    try:
        for path, (original, document) in changes.items():
            if path.read_bytes() != original:
                raise SourceError("A recipe changed. Preview the merge again.")
            durable.atomic_write_json(path, document)
            written[path] = original
        menus.save_menu_store(store)
    except Exception:
        for path, original in written.items():
            path.write_bytes(original)
        raise
    books.clear_cookbook_request_cache()
    return dict(ok=True, id=first, impact=impact)


def _checked_records():
    records = edit.editable_restaurant_usage_recipe_records(distinct=False, links_only=True)
    folder = Path(edit.OUTPUT_FOLDER)
    if {path for path in folder.glob("*.json") if path.name != "sorted_ingredients.json"} != {
        record["path"] for record in records
    }:
        raise SourceError("Some recipe records could not be checked. Repair them and try again.")
    return records


def action(data):
    if not isinstance(data, dict):
        raise SourceError("A restaurant action is required.")
    kind = data.get("action")
    with workspace_write_lock("restaurant-sources"), menus.MENU_STORE_LOCK:
        store = menus.load_menu_store()
        source = menus.restaurant_for(store, clean(data.get("id")))
        if not source or not source.get("id"):
            raise SourceError("Restaurant source was not found.")
        rid = source["id"]
        if kind == "detail":
            return dict(ok=True, restaurant=edit.editable_menu_source_option_from_records(source, {}),
                        revision=_version(source))
        if source.get("merged_into") or (source.get("archived_at") and kind != "restore"):
            raise SourceError("Archived sources cannot be changed.")
        if kind == "edit":
            if data.get("revision") != _version(source):
                raise SourceError("This restaurant changed. Reopen it before saving.")
            return edit.update_editable_restaurant(rid, data.get("values"), shared_only=True)
        if kind in ("archive", "restore"):
            _check(source, data)
            if kind == "archive":
                index = _index(store, _checked_records())
                if next(row for row in index["sources"] if row["id"] == rid)["in_use"]:
                    raise SourceError("This source is still referenced. Review its links before archiving.")
                source["archived_at"] = menus.utc_now_iso()
            else:
                source.pop("archived_at", None)
            _audit(source, kind)
        elif kind in ("preview", "merge", "keep", "ignore"):
            other = menus.restaurant_for(store, clean(data.get("other")))
            if not other or other == source or other.get("archived_at"):
                raise SourceError("Choose a different active restaurant.")
            if kind in ("preview", "merge"):
                with books.COOKBOOKS_LOCK, edit._RECIPE_OUTPUT_WRITE_LOCK:
                    return _merge(store, source, other, data)
            if data.get("confirmed") is not True:
                raise SourceError("Confirm the duplicate decision.")
            source.setdefault("source_decisions", {})[other["id"]] = kind
            _audit(source, kind, other=other["id"])
        else:
            raise SourceError("Unknown restaurant source action.")
        menus.save_menu_store(store)
        return dict(ok=True, id=rid)
