"""Read-only projections and reviewed writes for the signed-in AI Pantry assistant."""
from copy import deepcopy
from datetime import date, timedelta
from hashlib import sha256
import json
import math
import re

from flask import g

from . import entitlement_service as entitlements, food_profiles_service, food_rules_service as food
from . import history_workspaces as history, meal_plan_service as planner, pantry_cleanup, pantry_service as pantry
from . import recipe_edit_service as editor, recipe_library_cart, recipe_library_plan as schedule
from . import shopping_list_service as shopping, workspace_history
from .file_lock_service import workspace_write_lock
from .ingredient_option_service import ingredient_name, resolve_ingredient_requirements
from .personal_profiles import Household
from .recipe_food_review import summary
from .recipe_quantity_service import recipe_base_servings
from .recipe_url_service import recipe_url_rows


def fingerprint(data):
    return sha256(json.dumps(data, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()


def profile():
    household = Household(food_profiles_service.read_document(), include_counts=False)
    names = [household.people[pid]["name"] for pid in household.expand(household.selection)]
    return ", ".join(names), fingerprint([household.selection, household.expand(household.selection)])


def pantry_rows(today, inventory=None):
    """Use the status on each Pantry card, without loading images or receipt details."""
    if inventory is None:
        inventory = pantry.load_pantry_inventory()
    return [dict(item, lifecycle_status=pantry.pantry_item_lifecycle_status(item, today))
            for item in inventory["items"]]


def pantry_groups(rows):
    expired = [row for row in rows if row["lifecycle_status"]["urgency"] == "expired"]
    expired.sort(key=lambda row: row["lifecycle_status"]["sort_key"])
    soon = pantry.pantry_use_soon_items_for_view(items=rows, limit=len(rows))
    return expired, soon


def _stock(today):
    rows = pantry_rows(today)
    usable = [item for item in rows if item["status"] != "used" and item["quantity"] > 0
              and item["lifecycle_status"]["urgency"] != "expired"]
    return rows, pantry.pantry_stock(usable)


def overview(today):
    label, revision = profile()
    expired, soon = pantry_groups(pantry_rows(today))
    suggestions = []
    if expired:
        suggestions.append("Which items in my pantry are expired?")
    if soon:
        suggestions.append("What is expiring soon?")
    if not any(m["date"] == today.isoformat() and m["meal_type"] == "dinner" for m in planner.load_meal_plan()["meals"]):
        suggestions.append("Plan dinner tonight from my saved recipes")
    return dict(profile=label, revision=revision, suggestions=suggestions,
                pantry_counts=dict(expired=len(expired), use_soon=len(soon)),
                expiring=[dict(name=row["ingredient_name"], date=row["lifecycle_status"].get("target_date", ""))
                          for row in soon[:3]])


def library():
    return {fingerprint(row["url"])[:12]: row for row in recipe_library_cart.library_rows(recipe_url_rows())}


def recipe_details(row, rules, stock):
    data = editor.load_recipe_output(row["url"])
    if not data:
        return None
    resolved = resolve_ingredient_requirements(data)
    ingredients = [dict(item, name=ingredient_name(item)) for item in resolved["items"] if ingredient_name(item)]
    match = pantry.match_recipe_to_pantry({"sections": {"all": ingredients}}, [], stock=stock)
    review = bool(not ingredients or resolved["selection_needed"] or summary(data, rules)["needs_review"])
    return dict(data=data, resolved=resolved, review=review, match=match, ingredients=ingredients)


def _prices(uid):
    from . import price_comparison
    prices = price_comparison.execute({"action": "price_index"}, uid)
    total = len(prices["items"])
    stores = []
    for store in prices["stores"]:
        costs = [min((o["total"] for o in row["offers"] if o["store"] == store["key"] and
                      o["total"] and not o["disabled"] and not o["warnings"] and o["currency"] == "USD"), default=0)
                 for row in prices["items"]]
        if sum(costs):
            stores.append(dict(store=store["label"], priced=sum(bool(c) for c in costs), usd=sum(costs)/100))
    return dict(list=prices["list_name"], items=total, stores=stores)


def context(uid, today, page, selected, query):
    """Never expose account records, family names, recipe URLs, notes, addresses or store credentials."""
    rows, stock = _stock(today)
    rules = food.load_food_rules()
    plan = planner.load_meal_plan()
    terms = set(re.findall(r"\w{3,}", query.casefold()))
    recipes = library()
    ranked = sorted(recipes, key=lambda key: (
        recipes[key]["url"] != selected,
        -len(terms.intersection(re.findall(r"\w{3,}", str(recipes[key]["name"]).casefold())))))
    choices = []
    for key in ranked[:45]:
        row = recipes[key]
        details = recipe_details(row, rules, stock)
        if not details:
            continue
        data, match = details["data"], details["match"]
        choices.append(dict(id=key, name=row["name"][:120], selected=row["url"] == selected,
                            favorite=bool(data.get("favorite")), requires_review=details["review"],
                            missing=[x["name"][:60] for x in match["missing_ingredients"][:18]],
                            missing_count=match["missing_count"], matched=match["matched_count"],
                            ingredients=[x["name"][:60] for x in details["ingredients"][:18]],
                            servings=planner.planned_servings_from_yield(recipe_base_servings(data))))
    expired, soon = pantry_groups(rows)
    rows.sort(key=lambda row: row["lifecycle_status"]["sort_key"])
    cart = shopping.load_items()
    facts = dict(today=today.isoformat(), page=page, recipes=choices, library_count=len(recipes),
                 pantry_count=len(rows), shopping_count=len(cart), current_shopping_list=cart[:100],
                 pantry_counts=dict(expired=len(expired), use_soon=len(soon)),
                 pantry=[dict(id=fingerprint(row["id"])[:12],
                              lifecycle_status={k: row["lifecycle_status"].get(k) for k in
                                                ("key", "urgency", "detail", "target_date", "target_label", "days_until")},
                              **{k: row.get(k) for k in ("ingredient_name", "quantity", "unit", "expiration_date",
                                                         "freeze_by_date", "status")})
                         for row in rows[:90]],
                 upcoming_meals=[{k: m.get(k) for k in ("date", "meal_type", "recipe_name", "planned_servings")}
                                 for m in sorted(plan["meals"], key=lambda m: m["date"])
                                 if m["date"] >= today.isoformat()][:45],
                 active_rule_count=sum(len(rules.get(k, [])) for k in ("avoid", "review", "require")))
    if page == "prices" or re.search(r"price|cheap|cost|compar|least expensive", query, re.I):
        try:
            facts["saved_prices"] = _prices(uid)
        except (ValueError, LookupError):
            facts["saved_prices"] = None
    return facts


def clean(value, maximum=90):
    if not isinstance(value, str) or not 0 < len(value.strip()) <= maximum or re.search(r"[\x00-\x1f<>]", value):
        raise ValueError("Use a short, single-line name.")
    return value.strip()


def _number(value, maximum=999):
    if type(value) not in (int, float) or not 0 < value <= maximum or not math.isfinite(value):
        raise ValueError("Choose a valid positive quantity.")
    return value


def _day(raw, today, max_days):
    try:
        result = date.fromisoformat(str(raw))
    except ValueError:
        raise ValueError("Choose a valid calendar date.") from None
    if not today <= result <= today + timedelta(days=max_days):
        raise ValueError("Choose an upcoming date.")
    return result.isoformat()


def _recipe(choices, key):
    row = choices.get(key) if isinstance(key, str) else None
    if not row:
        raise ValueError("I couldn't match that to a saved recipe. Choose a recipe from Recipes.")
    return row


def _shopping_names(names):
    if not isinstance(names, list) or not 1 <= len(names) <= 50:
        raise ValueError("Choose between 1 and 50 items.")
    names = [clean(n) for n in names]
    if any(shopping.is_section_header(n) for n in names):
        raise ValueError("Choose an ingredient, not a section heading.")
    rules = food.shopping_rules()
    active = food.load_food_rules()
    for name in names:
        if any(food.shopping_item_food_rule_status(name, ruleset)["needs_review"] for ruleset in (active, rules)):
            raise ValueError(f"Check {name} against your food rules in Shopping Lists before adding it.")
    items = shopping.load_items()
    staged = shopping.stage_items(items, names)
    if not staged["added"] or staged["selection_needed"]:
        raise ValueError("No new items to add. Check your list and ingredient choices.")
    return staged["added"]


def _plan(action, today, seed):
    raw = action.get("meals")
    if not isinstance(raw, list) or not 1 <= len(raw) <= 14 or type(action.get("shop", False)) is not bool:
        raise ValueError("Choose between 1 and 14 meals.")
    before = planner.load_meal_plan()
    draft = deepcopy(before)
    slots = {(m["date"], m["meal_type"]) for m in draft["meals"]}
    rules, choices = food.load_food_rules(), library()
    ids, lines = [], []
    for index, meal in enumerate(raw):
        if not isinstance(meal, dict):
            raise ValueError("Choose a valid meal.")
        row = _recipe(choices, meal.get("recipe"))
        day = _day(meal.get("date"), today, 365)
        slot = meal.get("slot")
        count = _number(meal.get("servings"), 50)
        if slot not in planner.MEAL_TYPES or (day, slot) in slots:
            raise ValueError(f"Choose an open breakfast, lunch, dinner or snack slot for {day}.")
        slots.add((day, slot))
        details = recipe_details(row, rules, {})
        if not details or details["review"]:
            raise ValueError(f"Review the ingredients and food rules for {row['name']} in Recipes first.")
        resolved = details["resolved"]
        entry = planner.normalize_meal(dict(
            id=fingerprint([seed, index])[:32], date=day, meal_type=slot, recipe_url=row["url"],
            recipe_name=row["name"], planned_servings=count, ingredient_option_selections=resolved["selected_options"],
            **planner.meal_ingredient_snapshot(details["data"], resolved["items"])))
        if not entry:
            raise ValueError("Choose a valid recipe and meal time.")
        draft["meals"].append(entry)
        ids.append(entry["id"])
        lines.append(f"{day} · {slot.title()} · {row['name']} ({count:g} servings)")
    cart = after = None
    if action.get("shop"):
        entitlements.check_endpoint("main_bp.meal_plan_shopping_add_route")
        cart = history.read("shopping")
        after, ingredients, warnings = schedule._stage_cart(cart, draft, ids, True)
        list_rules = food.shopping_rules()
        for item in ingredients:
            if food.shopping_item_food_rule_status(item["name"], list_rules)["needs_review"]:
                raise ValueError(f"Review {item['name']} against your shopping list rules first.")
            amount = "covered by pantry" if item["covered"] else item["buy"] or "check amount"
            lines.append(f"{item['name']} · {amount}")
        lines.extend(warnings)
    return before, draft, cart, after, lines


def _trash_title(count):
    return f"Move {count} expired item{'s' if count != 1 else ''} to Trash"


def trash_indexes(preview, selected):
    """Only accept positions in the saved preview, never client-supplied lots or quantities."""
    lines = preview["lines"]
    if (not isinstance(selected, list) or len(selected) > len(lines)
            or any(type(i) is not int or not 0 <= i < len(lines) for i in selected)
            or len(set(selected)) != len(selected)):
        raise ValueError("Choose items from this preview. Refresh if the list has changed.")
    return sorted(selected)


def selected_trash_preview(preview, selected):
    if not selected:
        raise ValueError("Select at least one item from this preview. Refresh if the list has changed.")
    return dict(preview, title=_trash_title(len(selected)), lines=[preview["lines"][i] for i in selected])


def change(action, today, seed, *, expected=None):
    """Recompute previews under the same locks used for saved changes. Never accept a client patch."""
    kind = action.get("type")
    if not isinstance(kind, str) or kind not in {
            "plan", "add_list", "ingredients", "pantry", "adjust_pantry", "remove_pantry", "trash_expired",
            "favorite", "ticket"}:
        raise ValueError("I can guide you through this change in the app.")
    if kind in {"add_list", "ingredients"}:
        entitlements.check_endpoint("main_bp.meal_plan_shopping_add_route")
    with workspace_write_lock("edit-history", timeout_seconds=5), history.lock("shopping"), planner.MEAL_PLAN_LOCK:
        return _change(kind, action, today, seed, expected)


def _change(kind, action, today, seed, expected):
    label, revision = profile()
    area, page = "", ""
    if kind == "plan":
        area, page = "planner", "planner"
        before, draft, cart, after, lines = _plan(action, today, seed)
        title = "Save meal plan" + (" and update current list" if cart is not None else "")
        source = [before, cart, [{k: v for k, v in m.items() if k != "created_at"}
                                 for m in draft["meals"][len(before["meals"]):]]]
    elif kind in {"add_list", "ingredients"}:
        area, page = "shopping", "shopping"
        before = history.read(area)
        names = action.get("items")
        if kind == "ingredients":
            row = _recipe(library(), action.get("recipe"))
            details = recipe_details(row, food.load_food_rules(), _stock(today)[1])
            if not details or details["review"]:
                raise ValueError("Review recipe choices and food rules in Recipes first.")
            names = [item["name"] for item in details["match"]["missing_ingredients"]]
            if not names:
                raise ValueError("Your pantry already covers the listed ingredients.")
        lines = _shopping_names(names)
        title = "Add to current shopping list"
        source = before
    elif kind == "pantry":
        area, page = "pantry", "pantry"
        before = history.read(area)
        source = before
        items = action.get("items")
        if not isinstance(items, list) or not 1 <= len(items) <= 30:
            raise ValueError("Choose up to 30 pantry items.")
        additions, lines = [], []
        for row in items:
            if not isinstance(row, dict):
                raise ValueError("Choose a pantry item and amount.")
            name = clean(row.get("name"))
            unit = clean(row["unit"], 24) if row.get("unit") else ""
            count = _number(row.get("quantity", 1))
            expires = _day(row["expiry"], today, 3650) if row.get("expiry") else ""
            additions.append(pantry.normalize_pantry_item(dict(
                ingredient_name=name, quantity=count, unit=unit, source="manual", expiration_date=expires)))
            lines.append(f"{name} · {count:g} {unit}".rstrip() + (f" · Expires {expires}" if expires else ""))
        title = "Add pantry items"
    elif kind == "trash_expired":
        area, page = "pantry", "pantry_trash"
        before = history.read(area)
        removal, _ = pantry_groups(pantry_rows(today, before))
        if not removal:
            raise ValueError("There are no expired items in your Pantry to move to Trash.")
        # Bind confirmation to this exact inventory, local day and set of lots.
        batch_ids = [row["id"] for row in removal]
        source = [before.revision, today.isoformat(), batch_ids]
        if expected is None:
            # Keep the ordered mapping on the server. The browser only selects row positions.
            action["batch_ids"] = batch_ids
        title = _trash_title(len(removal))
        lines = []
        for row in removal:
            name = row["ingredient_name"] or row.get("product_name") or "Unnamed item"
            amount = f"{row['quantity']} {row['unit']}".strip()
            location = pantry.storage_location_label(row["storage_location"])
            life = row["lifecycle_status"]
            lines.append(f"{name} · {amount} · {location} · {life['target_label']} {life['target_date']}")
    elif kind in {"adjust_pantry", "remove_pantry"}:
        area, page = "pantry", "pantry"
        before = history.read(area)
        source = before
        item = next((r for r in before["items"] if fingerprint(r["id"])[:12] == action.get("item")), None)
        if not item:
            raise ValueError("Choose an existing pantry item.")
        amount = f"{item['quantity']} {item['unit']}".strip()
        lines = [item["ingredient_name"] + " · " + amount]
        if item.get("expiration_date"):
            lines.append("Expires " + item["expiration_date"])
        if kind == "remove_pantry":
            title = "Move pantry item to Trash"
            removal = [item]
        else:
            title = "Update pantry quantity"
            count = _number(action.get("quantity"))
            lines.append(f"New amount · {count:g} {item['unit']}".strip())
    elif kind == "favorite":
        page = "recipes"
        row = _recipe(library(), action.get("recipe"))
        source = editor.load_recipe_output(row["url"])
        value = action.get("value", True)
        if not source or type(value) is not bool or bool(source.get("favorite")) == value:
            raise ValueError("Check the recipe's current favorite status in Recipes.")
        title = "Add to favorites" if value else "Remove from favorites"
        lines = [row["name"]]
    else:
        title, page = "Send to human support", "support"
        lines = [clean(action.get("subject"), 150), clean(action.get("description"), 1200)]
        source = None

    preview = dict(title=title, lines=lines, page=page, profile=label)
    if kind in {"remove_pantry", "trash_expired"}:
        preview["confirm"] = "Move to Trash"
    if kind == "trash_expired":
        days = pantry_cleanup.RETENTION_DAYS
        preview["notice"] = (f"Restore from Pantry Trash for {days} day{'s' if days != 1 else ''}. "
                             "This won’t count as food waste.")
    digest = fingerprint([preview, revision, source, food_profiles_service.read_document()])
    if expected is None:
        return preview, digest
    if expected != digest:
        raise ValueError("Your data or profile changed. Ask for an updated preview.")
    if kind == "trash_expired":
        # The digest above covers the entire ordered list, including unchecked lots.
        removal = [removal[i] for i in action["selected"]]
        count = len(removal)
        title = _trash_title(count)
    if kind == "ticket":
        from . import feedback_service
        from .user_account_service import current_public_user
        result = feedback_service.create_feedback(current_public_user(), dict(
            feedback_type="General Feedback", human="yes", subject=lines[0], description=lines[1]), None)
        if not result["ok"]:
            raise ValueError("The ticket could not be submitted. Open Feedback & Support.")
        return "Sent ticket " + feedback_service.display_feedback_id(result["feedback_id"]) + " to human support."
    if kind == "favorite":
        with editor._RECIPE_OUTPUT_WRITE_LOCK:
            current = editor.load_recipe_output(row["url"])
            if current != source:
                raise ValueError("The recipe has changed. Ask for a new preview.")
            current["favorite"] = value
            editor.save_recipe_output(current.get("source_url") or row["url"], current)
            workspace_history.record("favorites", "library", "Recipes · Favorites", title + " · " + row["name"],
                                     dict(url=row["url"], recipe_id=current.get("recipe_id"), favorite=value))
    else:
        if kind == "plan":
            schedule._commit(before, draft, cart, after)
            if cart is not None:
                g.library_cart_changes = list(history._changes(cart, after))
        elif kind == "pantry":
            updated = deepcopy(before)
            updated["items"].extend(additions)
            pantry.save_pantry_inventory(updated)
        elif kind == "adjust_pantry":
            result = pantry.update_pantry_item(item["id"], {"quantity": count}, expected_revision=before.revision)
            if not result["ok"]:
                raise ValueError(result["error"])
        elif kind in {"remove_pantry", "trash_expired"}:
            pantry_cleanup.apply(dict(action="remove", kind="correction", revision=before.revision,
                                      items=[dict(id=row["id"], quantity=row["quantity"]) for row in removal]))
        else:
            shopping.add_items(lines)
        history.capture(area, title, before, history.read(area), {})
    if kind == "plan":
        return "Meal plan saved." + (" Current shopping list updated." if cart is not None else "")
    if kind == "trash_expired":
        return f"Moved {count} expired item{'s' if count != 1 else ''} to Pantry Trash."
    return {"pantry": "Added to your pantry.", "favorite": "Favorites updated.",
            "adjust_pantry": "Pantry quantity updated.", "remove_pantry": "Moved to Pantry Trash."}.get(
                kind, "Added to your current shopping list.")
