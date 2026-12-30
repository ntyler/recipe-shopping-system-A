"""Read-only, viewer-scoped recommendations for the recipe reader."""
from __future__ import annotations

from dataclasses import dataclass
import sqlite3
import re
import unicodedata

from . import cookbook_service as books, ingredient_option_service as choices
from . import menu_store_service, recipe_edit_service, recipe_master_data_service as master, recipe_source
from . import recipe_preview_service as preview, recipe_url_service as urls


# Each component earns only its own points. Missing fields never reduce the denominator.
WEIGHTS = {"ingredients": 30, "main": 20, "cuisine": 15, "course": 10,
           "method": 10, "tags": 5, "diet": 5, "time": 5}
MIN_SCORE = 50
FIELDS = {
    "main": ("main_ingredient",), "course": ("meal_type", "course"),
    "cuisine": ("cuisine", "cuisine_tags"), "method": ("cooking_method",),
    "tags": ("custom_categories", "custom_tags", "tags", "recipe_tags"),
    "diet": ("dietary_preference", "dietary_preferences"), "occasion": ("occasion",),
}
IGNORE = {"", "misc", "miscellaneous", "unknown", "other", "unclassified", "unassigned",
          "uncategorized", "none", "n a", "not specified", "not provided", "other fusion"}
COURSES = {
    "starter": "appetizer", "starters": "appetizer", "appetizers": "appetizer",
    "entree": "main", "entrees": "main", "main course": "main", "main dish": "main",
    "side dish": "side", "sides": "side", "side dishes": "side", "salads": "salad",
    "soups": "soup", "sopa": "soup", "sopas": "soup", "ensaladas": "salad",
    "desserts": "dessert", "drinks": "drink", "beverage": "drink",
    "beverages": "drink", "breads": "bread", "snacks": "snack",
}
COMPLEMENTS = {
    "main": ("side", "salad", "appetizer", "dessert", "drink"),
    "soup": ("bread", "salad", "appetizer", "side"),
    "appetizer": ("main", "soup", "salad", "drink"),
    "salad": ("main", "soup", "bread", "drink"),
    "side": ("main", "soup"), "bread": ("soup", "salad", "main"),
    "breakfast": ("drink", "bread", "side"), "snack": ("drink",),
    "drink": ("main", "appetizer", "dessert", "snack"), "dessert": ("drink", "main"),
}
STAPLES = {"salt", "sea salt", "kosher salt", "pepper", "black pepper", "ground black pepper",
           "salt and pepper", "water", "oil", "cooking oil", "vegetable oil", "olive oil",
           "extra virgin olive oil", "canola oil"}
SINGULAR = {"potatoes": "potato", "tomatoes": "tomato", "leaves": "leaf", "chillies": "chilli",
            "carrots": "carrot", "onions": "onion", "eggs": "egg", "peppers": "pepper",
            "thighs": "thigh", "breasts": "breast", "beans": "bean", "limes": "lime",
            "lemons": "lemon", "cloves": "clove", "mushrooms": "mushroom", "cubes": "cube"}


def text(value):
    return str(value).strip() if isinstance(value, (str, int, float)) else ""


def key(value):
    value = unicodedata.normalize("NFKD", text(value).casefold())
    value = "".join(c for c in value if not unicodedata.combining(c))
    return re.sub(r"[\W_]+", " ", value).strip()


def singular(name):
    prefix, _, word = name.rpartition(" ")
    return (prefix + " " + SINGULAR.get(word, word)).strip()


def labels(value, field):
    result = {}
    for part in value if isinstance(value, list) else [value]:
        for label in re.split("[,;|]", text(part)):
            label = re.sub(r"^[\W_]+|[\W_]+$", "", label)
            token = key(label)
            if token in IGNORE:
                continue
            if field == "main":
                token = singular(token)
            if field == "course":
                token = COURSES.get(token, token)
            if field == "method":
                token = {"onepot": "one pot", "stove top": "stovetop"}.get(token, token)
            result.setdefault(token, label)
    return result


def classifications(link, raw, stored):
    editor = books.recipe_category_metadata_for_editor(link, raw, stored_record=stored)
    nested = raw.get("recipe_categories") or raw.get("categories")
    nested = nested if isinstance(nested, dict) else {}
    result = {}
    for field, names in FIELDS.items():
        primary = names[0]
        values = labels(editor.get(primary), field)
        # A saved classification replaces stale imported values for that dimension.
        # Explicit recipe tags can supplement the custom categories.
        if not values or field == "tags":
            aliases = names[1:] if values else names
            for source in (raw, nested):
                for name in aliases:
                    for token, label in labels(source.get(name), field).items():
                        values.setdefault(token, label)
        result[field] = values
    return result


def selected(raw, selections=None):
    from .recipe_pdf_settings import saved_settings

    requirements = choices.ingredient_requirements(raw)
    saved = raw.get("ingredient_option_selections")
    if not selections and not saved and any(len(group["options"]) > 1 for group in requirements):
        saved = (saved_settings(raw) or {}).get("ingredient_option_selections")
    requested = preview._initial_preview_selections(raw, requirements, selections or saved)
    effective = {r["id"]: requested[r["id"]] for r in requirements
                 if any(o["id"] == requested.get(r["id"]) for o in r["options"])}
    return choices.resolve_prepared_requirements(requirements, effective)


def components(items, depth=0):
    """Expand nested choice containers, leaving ordinary ingredient names intact."""
    if depth >= 24:
        return
    for item in items:
        if item.get("is_choice_container") and item.get("ingredient_groups"):
            nested = choices.resolve_prepared_requirements(item["ingredient_groups"])
            yield from components(nested["items"], depth + 1)
        else:
            yield item


def ingredient_catalog(chosen, user_id):
    # Query just the distinct identities. Bound the SQL parameters, including the
    # duplicate name list used for aliases, even for very large collections.
    unique = {}
    for items in chosen.values():
        for item in items:
            name = text(item.get("ingredient") or item.get("name") or item.get("parsed_name"))
            uid = text(item.get("master_ingredient_id") or item.get("ingredient_id"))
            unique[uid, name] = {"ingredient": name, "ingredient_id": uid}
            token = singular(key(name))
            if token and token != name.casefold():
                unique["", token] = {"ingredient": token}
    rows = list(unique.values())
    catalog = {"by_id": {}, "by_normalized_name": {}}
    for offset in range(0, len(rows), 300):
        batch = master.ingredient_master_records_for_items(rows[offset:offset + 300], user_id=user_id)
        for field in catalog:
            catalog[field].update(batch[field])
    return catalog


def ingredient_set(items, catalog):
    """Only selected components count. Shopping names and requirement IDs aren't identities."""
    result = {}
    for item in items:
        name = text(item.get("ingredient") or item.get("name") or item.get("parsed_name"))
        token = singular(key(name))
        uid = text(item.get("master_ingredient_id") or item.get("ingredient_id"))
        record = catalog["by_id"].get(int(uid)) if uid.isdecimal() and len(uid) < 19 else None
        if not uid:
            record = catalog["by_normalized_name"].get(master.normalized_master_name(name))
            if not record:
                record = catalog["by_normalized_name"].get(token)
        if record:
            uid = str(record["id"])
            name = record["name"]
            token = singular(key(name))
        if token not in IGNORE:
            result.setdefault("id:" + uid if uid else "name:" + token, name)
    return result


def minutes(value):
    return books.duration_minutes(text(value))


def restaurant_index():
    store = menu_store_service.load_menu_store()
    sources = {text(row["id"]): row for row in store["restaurants"] if row.get("id")}
    menus = {text(row["id"]): text(row.get("restaurant_id")) for row in store["menus"]
             if isinstance(row, dict) and row.get("id") and not row.get("archived_at")}
    return sources, menus


def restaurant(raw, stored, restaurants):
    sources, menus = restaurants
    source = raw.get("source_metadata")
    source = source if isinstance(source, dict) else {}

    def get(*fields):
        return next((text(row.get(f)) for row in (raw, source, stored) for f in fields if text(row.get(f))), "")

    identity = get("master_restaurant_id", "restaurant_id", "restaurant_source_id")
    if not identity:
        linked = menus.get(get("menu_id", "source_menu_id"))
        identity = linked if linked in sources else ""
    record = sources.get(identity, {})
    if record.get("merged_into"):
        identity = text(record["merged_into"])
        record = sources.get(identity, {})
    if record and not recipe_source.master_id(record):
        return "", "", None
    name = text(record.get("restaurant_name")) or get("restaurant_name")
    address = text(record.get("full_address")) or get("restaurant_address")
    legacy = (key(name), key(address)) if key(name) not in IGNORE and key(address) not in IGNORE else None
    return identity, name, legacy


@dataclass
class Dish:
    card: dict
    fields: dict
    ingredients: dict
    prep: int | None
    total: int | None
    restaurant_id: str
    restaurant_name: str
    location: tuple | None

    @property
    def courses(self):
        # A specific course (e.g. soup) is more useful than a generic meal time.
        courses = self.fields["course"].keys()
        specific = courses & COMPLEMENTS.keys()
        if specific:
            return sorted(specific)
        section = key(self.card["section"])
        section = COURSES.get(section, section)
        if section in COMPLEMENTS:
            return [section]
        return ["main"] if courses & {"lunch", "dinner"} else []


def recipe_card(link, raw, stored, book, user_id):
    cover = raw.get("cover_image") or stored.get("cover_image")
    cover = cover if isinstance(cover, dict) else {}
    image = (urls.recipe_cover_image_url(link, variant="card", viewer_user_id=user_id)
             if cover.get("path") else text(cover.get("url") or cover.get("src")))

    def get(field):
        return text(raw.get(field)) or text(stored.get(field))

    amount, currency = get("menu_price_amount"), get("menu_price_currency")
    price = " ".join(filter(None, [amount, currency])) if amount and currency else get("menu_price") or amount
    total, prep = minutes(get("total_time")), minutes(get("prep_time"))
    if total is None:
        cook = minutes(get("cook_time"))
        if cook is not None and prep is not None:
            total = prep + cook + (minutes(get("inactive_time")) or 0)
    section = text(stored.get("menu_section")) or get("menu_section")
    card = dict(url=link, title=get("display_name") or get("recipe_title") or get("name"),
                time=(f"{total} min" if total else ""), favorite=bool(raw.get("favorite")),
                rating=recipe_edit_service.normalize_recipe_rating(get("rating")),
                image=image, cookbook=book or get("cookbook_name"), price=price,
                section=section if key(section) not in IGNORE else "Other")
    return card, prep, total


def dish(link, raw, stored, book, items, catalog, restaurants, user_id):
    card, prep, total = recipe_card(link, raw, stored, book, user_id)
    return Dish(card, classifications(link, raw, stored), ingredient_set(items, catalog),
                prep, total, *restaurant(raw, stored, restaurants))


def compare(left, right):
    shared = {}
    points = {}
    missing = []
    for field in WEIGHTS:
        if field == "time":
            a, b = left.prep, right.prep
            basis = "Prep"
            if a is None or b is None:
                a, b = left.total, right.total
                basis = "Total"
            if a is None or b is None:
                missing.append(field)
                points[field] = 0
            else:
                diff = abs(a - b)
                points[field] = 5 if diff <= 5 else 3 if diff <= 15 else 1 if diff <= 30 else 0
                shared[field] = [f"{basis} · {a} vs {b} min"]
            continue
        a, b = ((left.ingredients, right.ingredients) if field == "ingredients"
                else (left.fields[field], right.fields[field]))
        if not a or not b:
            missing.append(field)
        common = a.keys() & b.keys()
        union = {**b, **a}
        weights = {k: 1 if field == "ingredients" and key(v) in STAPLES else 10 for k, v in union.items()}
        fraction = sum(weights[k] for k in common) / (sum(weights.values()) or 1)
        if field == "ingredients" and not any(weights[k] == 10 for k in common):
            fraction = 0
        points[field] = round(WEIGHTS[field] * fraction)
        shared[field] = sorted((a[k] for k in common), key=str.casefold)
    score = sum(points.values())
    # Require a culinary connection beyond generic labels or pantry staples.
    # Reserve a narrow fallback for otherwise empty results. A shared main,
    # cuisine and actual ingredient are all necessary; never boost the score.
    fallback = score >= 45 and all(points[f] for f in ("main", "cuisine", "ingredients"))
    if (score < MIN_SCORE and not fallback) or not (points["main"] or points["ingredients"]):
        return None
    band = "Excellent" if score >= 85 else "Strong" if score >= 70 else "Good" if score >= MIN_SCORE else "Partial"
    return dict(score=score, band=band, points=points, shared=shared, missing=missing)


def pairing(left, right):
    for course in left.courses:
        options = COMPLEMENTS[course]
        for idx, other in enumerate(options):
            if other not in right.courses or other in left.courses:
                continue
            reasons = [f"{other.title()} with {course}"]
            priority = 10 - idx
            for field, bonus in (("cuisine", 6), ("occasion", 3), ("tags", 2), ("diet", 1)):
                common = left.fields[field].keys() & right.fields[field].keys()
                if common:
                    reasons.append(left.fields[field][sorted(common)[0]])
                    priority += bonus
            if left.total and right.total and right.total <= left.total:
                priority += 1
            return priority, reasons
    return None


def rank(current, others):
    similar, pairs, same = [], [], []
    ids = {dish.restaurant_id for dish in [current, *others]
           if dish.location == current.location and dish.restaurant_id}
    for other in others:
        match = compare(current, other)
        if match:
            similar.append(dict(other.card, **match))
        complement = pairing(current, other)
        if complement:
            priority, reasons = complement
            pairs.append(dict(other.card, priority=priority, reasons=reasons))
        if current.restaurant_id and other.restaurant_id:
            equal = current.restaurant_id == other.restaurant_id
        else:
            equal = current.location and current.location == other.location and len(ids) <= 1
        if equal:
            same.append(other.card)

    def order(row):
        return (-row["favorite"], -row["rating"], row["title"].casefold(), row["url"])
    similar = [row for row in similar if row["score"] >= MIN_SCORE] or similar
    similar.sort(key=lambda row: (-row["score"], -row["points"]["ingredients"], *order(row)))
    pairs.sort(key=lambda row: (-row["priority"], *order(row)))
    same.sort(key=lambda row: (row["section"].casefold(), *order(row)))
    available = bool(current.restaurant_id or current.location and len(ids) <= 1)
    return dict(related=similar, pairings=pairs, restaurant=dict(
        available=available, name=current.restaurant_name, recipes=same), weights=WEIGHTS)


def library_records(user_id, requested=None):
    if not user_id:
        return {}
    allowed = {}
    for link in urls.load_recipe_urls_for_owner(user_id=user_id):
        k = urls.normalize_recipe_url_key(link)
        if k and (requested is None or k in requested):
            allowed.setdefault(k, link)
    if not allowed:
        return {}
    index = recipe_edit_service.recipe_output_index()
    result = {}
    for k, link in allowed.items():
        raw = index.get(k)
        if (isinstance(raw, dict) and recipe_edit_service.recipe_output_identity_key(raw) == k
                and raw.get("owner_user_id") in (None, "", user_id)
                and not raw.get("deleted_at") and not raw.get("archived_at")):
            result[k] = link, raw
    return result


def cookbook_rows(keys):
    rows = {}
    for book in books.load_cookbooks_raw_payload().get("cookbooks", []):
        if not isinstance(book, dict) or not book.get("name"):
            continue
        for item in book.get("recipes", []):
            k = books.recipe_key(item.get("url") if isinstance(item, dict) else item)
            if k in keys and k not in rows:
                rows[k] = (books.clean_recipe_record(item) or {}, book["name"])
    return rows


def unique_keys(records, target):
    """Prefer the current record when multiple library entries identify the same recipe."""
    seen = set()
    for k in [target, *sorted(records.keys() - {target})]:
        raw = records[k][1]
        ids = {("id", text(raw[f])) for f in ("recipe_uuid", "recipe_id", "canonical_recipe_id", "id")
               if text(raw.get(f))}
        ids.add(("url", k))
        canonical = urls.normalize_recipe_url_key(text(raw.get("canonical_url")))
        if canonical:
            ids.add(("url", canonical))
        if not seen & ids:
            seen.update(ids)
            yield k


def recommendations(url, user_id, selections=None, *, include_links=False):
    records = library_records(user_id)
    target = urls.normalize_recipe_url_key(url)
    if target not in records:
        return dict(related=[], pairings=[], restaurant=dict(available=False, recipes=[]), weights=WEIGHTS)
    cookbook = cookbook_rows(records)
    restaurants = restaurant_index()
    chosen = {k: list(components(selected(raw, selections if k == target else None)["items"]))
              for k, (_, raw) in records.items()}
    catalog = ingredient_catalog(chosen, user_id)

    def build(k):
        return dish(*records[k], *cookbook.get(k, ({}, "")), chosen[k], catalog, restaurants, user_id)

    current = build(target)
    others = []
    for k in unique_keys(records, target):
        if k != target:
            row = build(k)
            if row.card["title"] and row.card["title"] != row.card["url"]:
                others.append(row)
    result = rank(current, others)
    if include_links:
        from .recipe_relationships import projection
        try:
            result["links"] = projection(user_id, target, records, cookbook)
        except (sqlite3.Error, OSError):
            # Keep the three recommendation tabs usable if private storage is offline.
            result["links"] = dict(unavailable=True, error="Could not load linked recipes.")
    return result


def card_membership(user_id, links, today):
    """Return live actions only for available recipes in this viewer's library."""
    from . import recipe_library_cart, recipe_library_plan
    from .recipe_nutrition_basis import serving_count
    from .recipe_quantity_service import recipe_base_servings

    records = library_records(user_id, {urls.normalize_recipe_url_key(link) for link in links})
    if not records:
        return {}
    carts = recipe_library_cart.status([{"url": link} for link, _ in records.values()])
    plans = recipe_library_plan.membership(carts, today)
    result = {}
    for link, raw in records.values():
        count = serving_count(recipe_base_servings(raw))
        result[link] = dict(cart=carts[link], meal_plan=plans.get(link),
                            base_serving_count=float(count) if count else None,
                            has_ingredients=bool(raw.get("ingredient_groups") or raw.get("ingredients")))
    return result


def review_cards(user_id, links):
    """Batch only the displayed cards. Never schedule assessments or return rule/profile details."""
    from . import food_answers, recipe_food_review, rule_analysis
    requested = {urls.normalize_recipe_url_key(link) for link in links}
    records = library_records(user_id, requested)
    if not records:
        return {}
    household, rules, _ = recipe_food_review.profile_context(by_record=True)
    if not any(rules.values()):
        return {link: "inactive" for link, _ in records.values()}
    cookbook = cookbook_rows(records)
    reviews = {}
    for k, (link, raw) in records.items():
        reviews[link] = "unavailable"
        try:
            resolution = selected(raw)
            if not resolution["items"]:
                continue
            groups = [{"options": [{"id": "selected", "items": resolution["items"]}]}]
            context = books.recipe_category_metadata_for_editor(link, raw, stored_record=cookbook.get(k, ({}, ""))[0])
            with food_answers.for_recipe(raw, url=link, culinary=context):
                result = rule_analysis.matrix(groups, rules, household, {}, recipe_id=food_answers.fingerprint(link))
            if result and result["summary"]["total"]:
                statuses = result["summary"]["statuses"].copy()
                if resolution["selection_needed"] or result["configuration_conflicts"]:
                    statuses["insufficient_information"] = 1
                reviews[link] = next((s for s in (
                    "confirmed_conflict", "possible_conflict", "insufficient_information",
                    "preference_not_met", "preference_unverified") if statuses.get(s)), "no_evident_conflict")
        except (ValueError, KeyError, TypeError, OSError, sqlite3.Error):
            continue
    return reviews
