"""Read models for the signed-in shopper. Only opaque offer keys cross the write boundary."""
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import re
from urllib.parse import urlsplit

from PushShoppingList.services import meal_plan_shopping_service as plans
from PushShoppingList.services import product_selection_service as products
from PushShoppingList.services import shopping_list_service as shopping
from PushShoppingList.services import shopping_totals, shopping_sections
from PushShoppingList.services import home_address_service as addresses
from PushShoppingList.services.home_store_location_service import load_nearest_store_results
from PushShoppingList.services.store_settings_service import load_store_settings


def key(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:32]


def clean(value):
    return " ".join(str(value or "").split())[:400]


def money(value):
    raw = str(value).strip()
    if re.fullmatch(r"\$?\s*(?:\d{1,3}(?:,\d{3})+|\d{1,8})(?:\.\d{1,2})?", raw):
        return int(Decimal(raw.replace("$", "").replace(",", "").strip()) * 100)


def pictures(row):
    found = {}
    for label, field in (("Front", "image_url"), ("Ingredients", "ingredients_image_url"),
                         ("Nutrition", "nutrition_image_url"), ("Back", "back_image_url")):
        images = row.get("images")
        src = row.get(field) or (images.get(label.lower()) if isinstance(images, dict) else "")
        if isinstance(src, str) and (src.startswith("/static/") or src.startswith("https://")):
            try:
                if urlsplit(src).username is None:
                    found[label] = src
            except ValueError:
                pass
    return found


def candidates(choice):
    # Keep the selected product first for the drawer, using its refreshed
    # price when the same store and product were returned by the lookup.
    selected = choice.get("selected_product")
    quotes = choice.get("comparison_offers") or []
    if quotes and isinstance(selected, dict) and selected.get("id"):
        selected = next((q for q in quotes if q.get("id") == selected["id"]
                         and q.get("store_key") == selected.get("store_key")), selected)
    yield selected
    yield from quotes
    stores = products.store_results_by_key(choice)
    for source in [choice, *stores.values()]:
        yield source.get("best_product")
        for field in ("candidates", "alternative_products", "valid_products", "alternatives", "valid_alternatives"):
            yield from source.get(field) or []


def catalog(data, *, exact_candidates=None):
    offers = {}
    seen = set()
    for ingredient, choice in data.get("items", {}).items():
        if not isinstance(choice, dict):
            continue
        for row in candidates(choice):
            if not isinstance(row, dict):
                continue
            store = clean(row.get("store_key"))
            name = clean(row.get("product_name"))
            if not (store and name):
                continue
            # Compact references intentionally omit fields. A full candidate wins.
            candidate = clean(row.get("id"))
            if candidate and (ingredient,store,candidate) in seen:
                continue
            seen.add((ingredient,store,candidate))
            address = clean(row.get("store_location_address") or row.get("store_address"))
            brand = clean(row.get("brand"))
            variant = clean(row.get("variant"))
            size = clean(row.get("package_size") or row.get("size"))
            count = clean(row.get("package_count"))
            code = clean(row.get("barcode") or row.get("upc") or row.get("gtin"))
            sku = clean(row.get("product_id") or row.get("sku") or code)
            anchor = row.get("product_url")
            stable = sku or (anchor if anchor != row.get("search_url") else "")
            currency = clean(row.get("currency") or row.get("currency_code") or
                             ("USD" if str(row.get("price")).startswith("$") else "")).upper()
            base = re.sub(r"\s*[-,(]?\s*" + re.escape(size.lower()) + r"\)?$", "", name.lower()) if size else name.lower()
            family = key(brand.lower() or store, base)
            package = key(family, variant.lower(), size.lower(), count, code, currency,
                          "" if size and (brand or code) else (store, stable or row.get("id")))
            uid = key(package, store, address.lower(), stable or row.get("id") or name)
            if uid in offers:
                if ingredient not in offers[uid]["ingredients"]:
                    offers[uid]["ingredients"].append(ingredient)
                continue
            available = row.get("available", row.get("in_stock"))
            if (row.get("rejected") or row.get("viable") is False or row.get("ranking_status") == "rejected"
                    or str(row.get("availability", "")).lower() in ("out of stock", "unavailable", "sold out")):
                available = False
            offers[uid] = dict(
                id=uid, family=family, package=package, name=name, brand=brand, size=size, count=count,
                variant=variant, code=code, sku=sku, candidate=clean(row.get("id")), store=store,
                label=clean(row.get("store_name")) or store, address=address, currency=currency,
                cents=money(row.get("price")) if re.fullmatch("[A-Z]{3}", currency) else None,
                unit=clean(row.get("unit_price")), photos=pictures(row), ingredients=[ingredient],
                updated=clean(row.get("updated_at") or choice.get("updated_at") or data.get("updated_at")),
                available=available, pickup=row.get("pickup_available"), delivery=row.get("delivery_available"),
                home=key(clean(row.get("home_address"))) if row.get("home_address") else None,
                comparable=bool(stable and size and address and currency))
            if exact_candidates is not None:
                exact_candidates[uid] = {**row, "size": size}
    return offers


def update_drops(previous, data):
    old = catalog(previous)
    drops = {}
    for uid, offer in catalog(data).items():
        before = old.get(uid, {}).get("cents")
        now = offer["cents"]
        if not offer["comparable"] or before is None or now is None or offer["available"] is False:
            continue
        if offer["home"] != old[uid]["home"]:
            continue
        if now < before:
            drops[uid] = dict(before=before, now=now, created_at=datetime.now(timezone.utc).isoformat())
        elif now == before and uid in previous.get("price_drops", {}):
            drops[uid] = previous["price_drops"][uid]
    data.pop("price_drops", None)
    if drops:
        data["price_drops"] = drops


def locations(home):
    settings = load_store_settings()
    nearest = load_nearest_store_results()
    saved = nearest["store_locations"] if not nearest.get("home_address") or nearest["home_address"] == home else {}
    result = {}
    for store in settings["enabled_stores"]:
        entry = saved.get(store, {})
        label = settings["stores"].get(store, {}).get("label") or store
        for location in [entry, *(entry.get("nearby_locations") or [])]:
            address = clean(location.get("address"))
            if not address and location is not entry:
                continue
            uid = key(home, store, address.lower())
            result[uid] = dict(id=uid, store=store, label=label, address=address,
                               pickup=location.get("pickup_enabled"))
    return result


def recipes():
    from PushShoppingList.services.recipe_ingredient_service import load_recipe_ingredients
    from PushShoppingList.services.recipe_edit_service import recipe_is_ai_inferred, recipe_output_index
    from PushShoppingList.services.recipe_url_service import load_recipe_urls_for_owner, normalize_recipe_url_key
    from PushShoppingList.services.storage_service import active_user_id
    index = recipe_output_index()
    saved = load_recipe_ingredients()
    result = []
    for url in load_recipe_urls_for_owner(user_id=active_user_id()):
        uid = normalize_recipe_url_key(url)
        recipe = index.get(uid)
        if not recipe or normalize_recipe_url_key(recipe.get("source_url")) != uid:
            continue
        record = saved.get(uid, {})
        names = list(record.get("ingredients", []))
        exact = []
        for item in recipe.get("ingredients") or []:
            if isinstance(item, dict):
                names.append(item.get("ingredient"))
                selected = item.get("selected_product")
                if isinstance(selected, dict) and selected.get("id"):
                    exact.append(clean(selected["id"]))
            else:
                names.append(item)
        result.append(dict(url=url, name=recipe.get("display_name") or recipe.get("recipe_title") or record.get("name") or url,
                           ai_inferred=recipe_is_ai_inferred(recipe) or recipe_is_ai_inferred(record),
                           exact=exact, ingredients=sorted({products.normalize_item_key(n) for n in names if isinstance(n,str)})))
    return result


def history(inventory=None, *, include_recipes=True):
    from PushShoppingList.services import pantry_service as pantry
    from PushShoppingList.services.recipe_edit_service import recipe_is_ai_inferred
    from PushShoppingList.services.recipe_ingredient_service import load_recipe_ingredients
    from PushShoppingList.services.recipe_quantity_service import load_saved_recipe_outputs
    from PushShoppingList.services.recipe_url_service import normalize_recipe_url_key
    from PushShoppingList.services.shopping_trip_service import load_shopping_trips
    records = []
    trips = [trip for trip in load_shopping_trips()["trips"] if trip["status"] == "completed"]
    # Keep the recipes and titles recorded on the trip even if its list has changed.
    keys = {normalize_recipe_url_key(s.get("recipe_url")) for trip in trips for s in trip.get("sources", [])} - {""}
    outputs = load_saved_recipe_outputs(keys) if include_recipes else {}
    metadata = load_recipe_ingredients() if include_recipes and keys else {}
    for trip in trips:
        recipes = {}
        for source in trip.get("sources", []) if include_recipes else ():
            name = source.get("recipe_name")
            if not name:
                continue
            uid = normalize_recipe_url_key(source.get("recipe_url"))
            inferred = recipe_is_ai_inferred(outputs.get(uid, {})) or recipe_is_ai_inferred(metadata.get(uid, {}))
            recipes[uid or name] = dict(name=name, ai_inferred=inferred)
        records.append(dict(group=key("trip",trip["id"]),kind="trip",date=trip["date"], name=trip["list_name"], store=trip.get("store_label"),
                            transaction_id=trip.get("transaction_id"), recorded_at=trip.get("updated_at") or trip.get("created_at"),
                            lines=trip.get("purchases", []), recipes=list(recipes.values())))
    from . import purchase_receipts
    from .purchase_history import receipt_lines, identify
    document = pantry.load_pantry_inventory() if inventory is None else inventory
    for operation,event in document.get("reconciliation", {}).get("events", {}).items():
        if event["kind"] == "purchase":
            records.append(dict(group=key("purchase", operation),kind="purchase",date=event["timestamp"][:10],
                                name=event["title"],store=event.get("store",""), lines=event["lines"],
                                transaction_id=event.get("transaction_id"), recorded_at=event["timestamp"]))
    receipts = receipt_lines(document)
    for receipt in pantry.load_receipt_history()["receipts"]:
        if receipt.get("status") not in ("added", "completed", "committed", "saved") and not receipt.get("added_count"):
            continue
        info = pantry.receipt_summary(receipt)
        rid = info["receipt_id"]
        # Legacy receipts may have a historical snapshot independent of current stock.
        saved = {row["id"]: row for row in receipt.get("purchase_lines", [])}
        for uid, line in receipts.get(rid, {}).items():
            saved.setdefault(uid, line)
        lines = [dict(line) for line in saved.values()]
        records.append(dict(group=key("receipt",rid), kind="receipt", purchase_date=info.get("purchase_date") or "",
                            date=info.get("purchase_date") or str(info.get("created_at") or "")[:10],
                            name=info.get("store_name") or "Receipt", store=info.get("store_name") or "", lines=lines,
                            incomplete=len(lines)<int(info.get("added_count") or 0),
                            receipt=rid if info["has_file"] else None, photo_count=info.get("photo_count", 0),
                            file_type=info["filename"].rpartition(".")[-1].lower() if info["has_file"] else "",
                            linked_to=receipt.get("linked_purchase_group", ""),
                            text=receipt.get("pasted_text","") if info["has_text"] else "",
                            recorded_at=info.get("created_at"), total=info.get("receipt_total"), currency=info.get("currency_code")))
        purchase_receipts.prepare(records[-1], receipt)
    # A pantry event may mirror an already recorded receipt. Keep any unrelated lines.
    sources = {line["source_receipt_id"] for group in records if group["kind"] == "receipt"
               for line in group["lines"] if line.get("source_receipt_id")}
    for record in records:
        if record["kind"] == "purchase":
            record["lines"] = [dict(row) for row in record["lines"] if row.get("source_receipt_id") not in sources]
    records = [r for r in records if r["kind"] != "purchase" or r["lines"]]
    for record in records:
        identify(record)
    purchase_receipts.resolve(records)
    return sorted(records, key=lambda row: row["date"], reverse=True)


class Changed(ValueError):
    pass


def package_line(row):
    return " · ".join(filter(None, (row["name"], row["variant"], row["size"], row["label"],
                                     f'{row["quantity"]} pkg', row["sku"] or row["id"][:8])))


def update_package(record, items, offers, body):
    uid = body.get("offer")
    n = body.get("quantity")
    if type(n) is not int or not 0 <= n <= 9999 or not isinstance(uid, str):
        raise ValueError("Choose a whole number of packages from 0 to 9999.")
    lines = record.setdefault("packages", {})
    old = lines.get(uid)
    offer = offers.get(uid)
    if not old and (not offer or not n):
        raise ValueError("That package isn’t available.")
    if n > (old or {}).get("quantity", 0) and (not offer or offer["disabled"]):
        raise ValueError("Choose an available store for this shopping method.")
    new = dict(old or {k: offer[k] for k in ("id", "name", "variant", "size", "sku", "label", "store", "address", "code")},
               quantity=n)
    if record["id"] == "current":
        old_line = package_line(old) if old else None
        if old and items.count(old_line) != 1 or n and package_line(new) in items and package_line(new) != old_line:
            raise Changed("Check the matching line in your full shopping list.")
        if old:
            i = items.index(old_line)
            items[i:i+1] = [package_line(new)] if n else []
        elif n:
            items.append(package_line(new))
    record.setdefault("checked", {}).pop(uid, None)
    if n:
        lines[uid] = new
    else:
        del lines[uid]


def current_rows(items, packages, item_state=None):
    """Keep packages first. Their appended lines don't belong to the final legacy section."""
    owned = {package_line(row) for row in packages}
    yield from packages
    if item_state is None:
        item_state = products.load_item_state()
    for row in shopping_totals.current_groups([name for name in items if name not in owned], item_state):
        if len(row["members"]) == 1:
            del row["members"]
        yield row


def include_current_amounts(rows, *, document=None, editing=False, only=None, inputs=None, projection=None,
                            recipe_servings=None, recipe_scales=None, recipe_audit=None):
    """Assign each raw contribution once, even when distinct forms share a buy-as label."""
    from .shopping_estimates import project, quantity_key
    from .shopping_projection_cache import summaries
    from .shopping_weights import GRAMS_PER_CUP
    from .ingredient_unit_service import unit_registry_payload
    from .shopping_yields import YIELDS
    names = [name for row in rows if not row.get("id") for name in row.get("members", [row["name"]])]
    if not names:
        return
    exact, aliases = {}, {}
    for index, row in enumerate(rows):
        if row.get("id"):
            continue
        for name in row.get("members", [row["name"]]):
            exact[products.normalize_item_key(name)] = index
            aliases.setdefault(shopping_totals.identity(name), set()).add(index)
    # Resolve ambiguity against the complete list even for one correction.
    targets = {i for i, row in enumerate(rows) if not row.get("id") and
               (only is None or quantity_key(row, "current") == only)}
    if not targets:
        return
    quantities = {}
    options = {"projection": projection} if projection is not None else {}
    if recipe_audit is not None:
        options["recipe_audit"] = recipe_audit
    if recipe_servings is not None or recipe_scales is not None:
        options["recipe_scales"] = {} if recipe_scales is None else recipe_scales
    if document is None:
        document = plans.load_shopping_plans()
    record = next((r for r in document["lists"] if r["id"] == "current"), {})
    options["plan_document"] = document
    if recipe_servings is not None:
        from .recipe_url_service import normalize_recipe_url_key
        options["recipe_covers"] = {normalize_recipe_url_key(c["recipe_url"]): None
                                    for c in record.get("contributions", []) if c.get("recipe_url")}
    for group in products.load_item_quantity_context(names, for_shopping=True, **options).values():
        for source in group["sources"]:
            key = source["item_key"]
            index = exact.get(key)
            if index is None:
                matches = aliases.get(shopping_totals.identity(key), set())
                if len(matches) != 1:
                    continue
                index = next(iter(matches))
            if index in targets:
                quantities.setdefault(index, []).append(source)
    edits = record.get("shopping_source_edits")
    scope = summaries.scope(unit_registry_payload(), repr(YIELDS), repr(GRAMS_PER_CUP))
    for index, row in enumerate(rows):
        if index not in targets:
            continue
        sources = quantities.get(index, [])
        covered = {products.normalize_item_key(s["item_key"]) for s in sources}
        if len(row.get("members", [])) > 1 or not sources:
            for name in row.get("members", [row["name"]]):
                if products.normalize_item_key(name) not in covered:
                    sources.append(dict(ingredient=name, quantity="", missing=True))
        elif any(s.get("manual") for s in sources):
            sources = [s for s in sources if s.get("manual") or s.get("meal_plan_source_id")]
        if edits:
            from .shopping_selection import apply_source_edits
            sources = apply_source_edits(row, sources, edits)
        # Keep links and pictures out of quantity hashes and saved estimate versions.
        master_ids = {key for source in sources for key in source.get("master_ids", [])}
        if master_ids:
            row["master_ids"] = sorted(master_ids)
        images = list(dict.fromkeys(url for source in sources for url in source.get("recipe_images", [])))
        if images:
            row["recipe_images"] = images
        if master_ids or images:
            sources = [{k: v for k, v in source.items() if k not in ("master_ids", "recipe_images")}
                       for source in sources]
        if inputs is not None:
            inputs[id(row)] = sources
        row.update(summaries.compute(scope, [row["name"], sources],
                                     lambda: shopping_totals.summarize(row["name"], sources)))
    if recipe_servings is not None:
        from .recipe_edit_service import editable_restaurant_usage_thumbnail
        from .shopping_recipe_servings import serving_index
        from .shopping_recipe_reset import change_index
        scales = options["recipe_scales"]
        recipe_servings.update(serving_index(inputs, record, scales, change_index(rows, inputs, record, scales)))
        previews = {}
        for url, info in recipe_servings.items():
            cover = options["recipe_covers"].get(normalize_recipe_url_key(url))
            if cover:
                preview = editable_restaurant_usage_thumbnail(url, {"cover_image": cover}, previews=previews)
                if preview.get("src"):
                    info["thumbnail"] = preview["src"]
    project(rows, "current", document if document is not None else plans.load_shopping_plans(), editing=editing)
    if not editing:
        shopping_totals.format_additions(rows)
        from .shopping_origin_history import annotate
        annotate(rows, projection)


def full_list_groups(items, item_state, *, amounts=False):
    """The same projection in the full editor, with native lines retained for actions."""
    document = plans.load_shopping_plans()
    record = next((r for r in document["lists"] if r["id"] == "current"), {})
    packages = {package_line(p): p for p in record.get("packages", {}).values()}
    rows = shopping_totals.current_groups([item for item in items if item not in packages], item_state)
    shopping_sections.decorate(rows, record)
    inputs = {} if amounts else None
    if amounts:
        include_current_amounts(rows, document=document, inputs=inputs)
    rows = shopping_totals.purchase_rows(rows, inputs, item_state)
    # The native package label already carries its purchased quantity.
    native = [dict(name=name, members=[name]) for name in items if name in packages]
    if amounts:
        from .pantry_balance import reconcile
        projected = [dict(packages[row["name"]]) for row in native]
        reconcile(projected + rows, "current")
        for row, package in zip(native, projected):
            row["pantry"] = package["pantry"]
    return native + rows


def full_list_rows(items, item_state):
    return full_list_groups(items, item_state, amounts=True)


def current_item_count(items, item_state):
    # Avoid opening planner storage on ordinary shell requests.
    if any(" (extra" in item or shopping_totals.purchase_alias(item) for item in items):
        return len(full_list_groups(items, item_state))
    return len(shopping_totals.current_groups(items, item_state))


def mark_review_groups(rows, purchases):
    """Share cart identity for display without merging distinct quantity checks."""
    for purchase in purchases:
        group = [rows[p] for p in purchase["positions"]]
        if not all(r.get("quantity_id") for r in group):
            continue
        ids = [r["quantity_id"] for r in group]
        top_up = any(r.get("extra_number") for r in group)
        for row in group:
            row["shopping_item_id"] = ids[0]
            if top_up:
                row["quantity_group"] = ids


def hydrate_cart(data, inputs=None):
    """Keep native rows for By item and Freehand. Purchase totals are display-only."""
    if inputs is None:
        inputs = {}
    rows = data["rows"]
    data["recipe_servings"] = {}
    audit, scales = {}, {}
    include_current_amounts(rows, inputs=inputs, recipe_servings=data["recipe_servings"],
                            recipe_scales=scales, recipe_audit=audit)
    if audit.get("originals"):
        from .shopping_recipe_integrity import current_checks
        warnings = current_checks(inputs, audit["originals"], audit["selections"], scales)
        if warnings:
            data["recipe_checks"] = warnings
    if any(r.get("extra_number") or shopping_totals.purchase_alias(r["name"]) for r in rows):
        data["purchases"] = shopping_totals.purchase_groups(rows, inputs, products.load_item_state())
        mark_review_groups(rows, data["purchases"])


def workspace(body=None, *, include_amounts=False, review_list=None, selection_inputs=None, comparison=None):
    # Keep lock ordering identical to meal-plan additions and legacy edits.
    with shopping.SHOPPING_LIST_LOCK, plans.SHOPPING_PLAN_LOCK:
        doc = plans.load_shopping_plans()
        items = shopping.load_items()
        original = items.copy()
        opts = dict(doc.get("workspace", {}))
        lists = {r["id"]: r for r in doc["lists"]}
        lists.setdefault("current", dict(id="current", name="Current shopping list", contributions=[], checked={}))
        home = addresses.load_home_address()
        places = locations(home["full_address"])
        choices = products.load_product_choices()
        if comparison is not None:
            comparison.update(choices=choices, lists=lists, raw={})
        offers = catalog(choices, exact_candidates=comparison["raw"] if comparison is not None else None)
        def revision():
            return key(doc, items, [(k, v["cents"], v["available"], v["pickup"], v["delivery"]) for k,v in offers.items()], places, home)
        method = opts.get("method", "pickup")
        active = opts.get("list", "current")
        if review_list is not None:
            if review_list not in lists or body is not None:
                raise Changed("Reopen this shopping list.")
            active = review_list
        location = opts.get("location", "")
        if body is not None:
            if body.get("revision") != revision():
                raise Changed("Your shopping list or offers changed. Review the latest quantities and retry.")
            if body.get("action") == "create_list":
                created = plans.append_named_list(doc, body.get("name"))
                active = created["id"]
                lists[active] = created
            elif body.get("action") == "preferences":
                active = body.get("list", active)
                method = body.get("method", method)
                location = body.get("location", location)
                if (not all(isinstance(x, str) for x in (active, location, method)) or active not in lists
                        or method not in ("pickup", "delivery") or location and location not in places):
                    raise ValueError("Select an existing list, store and shopping method.")
            elif body.get("action") not in ("quantity", "edit", "review_sections") or body.get("list") != active or active not in lists:
                raise ValueError("Select a valid list.")
        if active not in lists:
            active = "current"
        place = places.get(location, {})
        for offer in offers.values():
            mismatch = (place.get("store") == offer["store"] and place.get("address")
                        and offer["address"].lower() != place["address"].lower())
            previous_home = offer.pop("home")
            wrong_home = previous_home and previous_home != key(clean(home["full_address"]))
            offer["disabled"] = bool(wrong_home or mismatch or offer["available"] is False or offer[method] is False
                                     or (method == "pickup" and place.get("store") == offer["store"] and place.get("pickup") is False))
        record = lists[active]
        if body and body["action"] == "review_sections":
            return shopping_sections.review(record, items)
        if body is not None:
            if body["action"] == "edit":
                from .shopping_editor import edit_list
                edit_list(doc, record, items, offers, body)
            if body["action"] == "quantity":
                update_package(record, items, offers, body)
            if body["action"] in ("edit", "quantity") and record not in doc["lists"]:
                doc["lists"].append(record)
            doc["workspace"] = dict(list=active, location=location, method=method)
            try:
                if items != original:
                    shopping.save_items(items, preserve_plan_contributions=True)
                plans._save(doc)
            except Exception:
                if items != original:
                    shopping.save_items(original, preserve_plan_contributions=True)
                raise
        packages = record.get("packages", {})
        rows = [dict(row, checked=record.get("checked", {}).get(uid, False)) for uid, row in packages.items()]
        inputs = selection_inputs if selection_inputs is not None else ({} if include_amounts else None)
        state = None
        if active == "current":
            state = products.load_item_state()
            for package in rows:
                package["package_member"] = package_line(package)
            rows = list(current_rows(items, rows, state))
        else:
            items_for_plan = plans._aggregate(record["contributions"])
            for item in items_for_plan:
                plans.project_checks(record, item)
            rows.extend(shopping_totals.saved_groups(items_for_plan, record["contributions"],
                                                     include_amounts=include_amounts, inputs=inputs))
            if include_amounts:
                from .shopping_estimates import project
                project(rows, active, doc)
                shopping_totals.format_additions(rows)
        shopping_sections.decorate(rows, record)
        purchases = [] if active == "current" and include_amounts else shopping_totals.purchase_groups(rows, inputs, state)
        if include_amounts and purchases:
            mark_review_groups(rows, purchases)
        for row in rows:
            if not row.get("id"):
                match = shopping_totals.identity(row["name"])
                if match != shopping_totals.key(row["name"]):
                    row["match"] = match
        return dict(revision=revision(), lists=[dict(id=r["id"], name=r["name"]) for r in lists.values()],
                    active=active, home=home.get("label") or "Home", places=list(places.values()), location=place.get("id", ""), method=method,
                    offers=list(offers.values()), rows=rows,
                    **({"purchases": purchases} if purchases else {}),
                    **({"sections": shopping_sections.catalog()} if include_amounts else {}))
