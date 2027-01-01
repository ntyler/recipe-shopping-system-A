"""Reviewed, scoped shopping requirements for saved meals and prep batches.

The contribution ledger keeps meal instances separate from recipe editing and
from other shopping entries. A batch is a single cooking event even when its
portions are scheduled in several weeks.
"""

import hashlib
import json
import math
import threading
import uuid
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal

from PushShoppingList.services import durable_document_runtime_service as durable_runtime
from PushShoppingList.services import meal_plan_service as plans
from PushShoppingList.services import shopping_list_service as shopping
from PushShoppingList.services import food_rules_service as food
from PushShoppingList.services.ingredient_option_service import (
    choice_amount_warning, ingredient_name, ingredient_requirements, resolve_ingredient_requirements,
)
from PushShoppingList.services.item_state_service import load_item_state
from PushShoppingList.services.pantry_service import load_pantry_inventory, pantry_item_lifecycle_status
from PushShoppingList.services.purchase_mapping_service import normalize_item_key, purchase_mapping_for_recipe_ingredient
from PushShoppingList.services.recipe_quantity_service import (
    format_quantity_display, load_saved_recipe_output, recipe_base_servings, scale_quantity,
)
from PushShoppingList.services.recipe_url_service import normalize_recipe_url_key
from PushShoppingList.services.storage_service import scoped_package_path


SHOPPING_PLAN_FILE = scoped_package_path("meal_plan_shopping.json")
SHOPPING_PLAN_LOCK = threading.RLock()


class ShoppingPlanError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def load_shopping_plans():
    def legacy_loader():
        if not SHOPPING_PLAN_FILE.exists():
            return {"lists": []}
        # Do not turn unreadable shopping data into an empty list on a write.
        return json.loads(SHOPPING_PLAN_FILE.read_text(encoding="utf-8-sig"))
    payload = durable_runtime.load_json_document(
        legacy_loader, domain="shopping", document_key="meal_plan_lists",
        source_key="meal_plan_shopping", source_ref="meal_plan_shopping.json",
    )
    if not isinstance(payload, dict) or not isinstance(payload.get("lists"), list):
        raise ShoppingPlanError("Saved shopping lists could not be read.", 500)
    return payload


def _save(payload):
    return durable_runtime.save_json_document(
        payload, lambda value: durable_runtime.atomic_write_json(SHOPPING_PLAN_FILE, value),
        domain="shopping", document_key="meal_plan_lists", source_key="meal_plan_shopping",
        source_ref="meal_plan_shopping.json",
    )


def _id_list(value, label):
    if not isinstance(value, list) or len(value) > 500 or any(not isinstance(item, str) or not item.strip() or len(item) > 100 for item in value):
        raise ShoppingPlanError(f"Provide valid {label} IDs.")
    return list(dict.fromkeys(item.strip() for item in value))


def _selection(selection, plan):
    if not isinstance(selection, dict) or not selection or set(selection) - {"week_start", "meal_ids", "batch_ids"}:
        raise ShoppingPlanError("Choose a week, meals, or preparation batches to shop.")
    meals = {meal["id"]: meal for meal in plan["meals"]}
    batches = {batch["id"]: batch for batch in plan["batches"]}
    week = None
    if "week_start" in selection:
        if set(selection) != {"week_start"} or not isinstance(selection["week_start"], str):
            raise ShoppingPlanError("Choose a week or explicit meals and batches.")
        selected_date = plans.parse_date(selection["week_start"])
        if not selected_date:
            raise ShoppingPlanError("Choose a valid week.")
        week = plans.week_start(selected_date.isoformat())
        meal_ids = [meal["id"] for meal in meals.values() if week.isoformat() <= meal["date"] <= (week + timedelta(days=6)).isoformat()]
        batch_ids = []
        normalized = {"week_start": week.isoformat()}
    else:
        meal_ids = _id_list(selection.get("meal_ids", []), "meal")
        batch_ids = _id_list(selection.get("batch_ids", []), "batch")
        if any(item not in meals for item in meal_ids) or any(item not in batches for item in batch_ids):
            raise ShoppingPlanError("A selected meal or prep batch is no longer available in this workspace.", 404)
        normalized = {"meal_ids": sorted(meal_ids), "batch_ids": sorted(batch_ids)}
    for meal_id in meal_ids:
        batch_id = meals[meal_id].get("batch_id")
        if batch_id:
            if batch_id not in batches:
                raise ShoppingPlanError("A selected meal has a missing prep batch. Review the meal plan first.")
            batch_ids.append(batch_id)
    selected = []
    for batch_id in sorted(set(batch_ids)):
        allocated = [meal for meal in meals.values() if meal.get("batch_id") == batch_id]
        if not allocated:
            raise ShoppingPlanError("This prep batch has no scheduled meals to shop.")
        selected.append(("batch", batches[batch_id], allocated))
    selected.extend(("meal", meals[meal_id], [meals[meal_id]]) for meal_id in sorted(set(meal_ids)) if not meals[meal_id].get("batch_id"))
    if not selected:
        raise ShoppingPlanError("There are no planned meals in this selection.")
    return normalized, selected, week


def _quantity_sum(values):
    # Keep incompatible units separate; never invent a volume/weight conversion.
    from PushShoppingList.services.product_selection_service import parse_display_quantity, sum_quantity_values
    values = [str(value).strip() for value in values if str(value or "").strip()]
    values = [part for value in values
              for part in (value.split(" + ") if all(parse_display_quantity(part) is not None for part in value.split(" + ")) else [value])]
    return (sum_quantity_values(values) or " + ".join(values)) if values else ""


def _aggregate(contributions):
    items = {}
    for contribution in contributions:
        for row in contribution.get("items", []):
            item = items.setdefault(row["id"], {"id": row["id"], "name": row["name"], "sources": []})
            if contribution.get("added_by_user") and row.get("section"):
                item["section"] = row["section"]
            elif row.get("section"):
                item.setdefault("section", row["section"])
            item["sources"].append({
                "id": contribution["id"], "recipe_name": contribution["recipe_name"],
                "recipe_url": contribution.get("recipe_url", ""), "servings": contribution.get("servings"),
                "quantity": row["quantity"], "amount_unspecified": row.get("amount_unspecified", False),
            })
    for item in items.values():
        quantities = [source["quantity"] for source in item["sources"] if source["quantity"]]
        item["amount_unspecified"] = any(source["amount_unspecified"] for source in item["sources"])
        item["quantity"] = _quantity_sum(quantities)
        if item["amount_unspecified"]:
            item["quantity"] = (item["quantity"] + " + unspecified amount") if item["quantity"] else "Amount not specified"
    return sorted(items.values(), key=lambda item: item["name"].casefold())


def _source_requirements(kind, record, meals, state, *, recipes=None):
    from .ingredient_relationships import EVIDENCE_FIELDS

    url = record["recipe_url"]
    if recipes is None:
        recipe = load_saved_recipe_output(url)
    elif all(m.get("ingredients") and m.get("ingredient_base_servings") for m in meals):
        recipe = {"servings": meals[0]["ingredient_base_servings"]}
    else:
        if url not in recipes:
            recipes[url] = load_saved_recipe_output(url)
        recipe = recipes[url]
    if not recipe:
        raise ShoppingPlanError(f"Save or restore {record['recipe_name']} before shopping for it.")
    live_yield = plans.planned_servings_from_yield(recipe_base_servings(recipe))
    groups = {}
    for meal in meals:
        if meal.get("ingredient_selection_needed") or meal.get("unresolved_ingredient_requirement_ids"):
            raise ShoppingPlanError(f"Choose ingredient bundles for {record['recipe_name']} before shopping.")
        ingredients = meal.get("ingredients")
        if ingredients is None:
            resolution = resolve_ingredient_requirements(
                recipe, meal.get("ingredient_option_selections"), require_all=True, for_shopping=True
            )
            ingredients = plans.meal_ingredient_snapshot(recipe, resolution["items"])["ingredients"]
        elif meal.get("ingredient_option_selections") and recipe.get("ingredients"):
            # Respect an independently measured meal snapshot. Only flag a
            # missing amount when the same selected recipe component is blank.
            missing = {ingredient_name(item) for item in ingredients
                       if not (item.get("quantity") or item.get("base_quantity"))}
            if missing:
                problem = choice_amount_warning(
                    ingredient_requirements(recipe), meal["ingredient_option_selections"],
                    include=lambda item: ingredient_name(item) in missing,
                )
                if problem:
                    raise ShoppingPlanError(problem)
        if not ingredients:
            raise ShoppingPlanError(f"Add ingredients to {record['recipe_name']} before shopping.")
        portions = plans.normalize_positive_servings(meal.get("planned_servings"), "Scheduled servings")
        yield_amount = meal.get("ingredient_base_servings") or live_yield
        if not yield_amount:
            raise ShoppingPlanError(f"Set a valid recipe yield for {record['recipe_name']} before shopping.")
        signature = _digest({"ingredients": ingredients, "yield": yield_amount})
        group = groups.setdefault(signature, {"ingredients": ingredients, "yield": yield_amount,
                                              "servings": Decimal(0), "people": set()})
        group["servings"] += Decimal(str(portions))
        group["people"].update(p["member_id"] for p in meal.get("member_portions") or [])
        if not meal.get("member_portions"):
            group["people"].add("")  # This portion follows Shopping for.
    allocated = sum((group["servings"] for group in groups.values()), Decimal(0))
    total = Decimal(str(record["batch_servings"])) if kind == "batch" else allocated
    if total < allocated:
        raise ShoppingPlanError("This prep batch has more scheduled portions than its yield. Review the plan first.")
    if total > allocated and len(groups) > 1:
        raise ShoppingPlanError("This batch has different ingredient bundles and unallocated portions. Allocate the remaining portions before shopping.")
    if len(groups) == 1:
        next(iter(groups.values()))["servings"] = total
    rows = {}
    for group in groups.values():
        multiplier = group["servings"] / Decimal(str(group["yield"]))
        for ingredient in group["ingredients"]:
            mapping = purchase_mapping_for_recipe_ingredient({**ingredient, "ingredient": ingredient_name(ingredient)}, item_state=state)
            name = mapping["purchase_group"]
            if not name:
                continue
            item_id = _digest(mapping["purchase_group_key"])[:24]
            row = rows.setdefault(item_id, {"id": item_id, "name": name, "quantities": [], "amount_unspecified": False})
            # Keep composition in the private contribution ledger, independent of the
            # purchase-group display name. Re-evaluate it with the destination's rules.
            evidence = {k: ingredient[k] for k in (
                "ingredient_id", "master_ingredient_id", "ingredient", "name", "original_text", "preparation",
                "ingredient_image_url", "image_url",
                "notes", "purchasable_item", "is_choice_container", "inferred", "optional",
                "store_section", "store_section_source", "store_section_user_confirmed", *EVIDENCE_FIELDS
            ) if ingredient.get(k) not in (None, "")}
            if evidence.get("store_section"):
                row.setdefault("section", evidence["store_section"])
            row.setdefault("components", []).append(evidence)
            row.setdefault("component_people", []).append(sorted(group["people"]))
            # Snapshots are normalized on capture. Older records can carry an
            # explicit base amount, but must never inherit a newer live scale.
            quantity = ingredient.get("base_quantity") if ingredient.get("base_quantity") not in (None, "") else ingredient.get("quantity")
            unit = ingredient.get("base_unit") if ingredient.get("base_unit") not in (None, "") else ingredient.get("unit")
            scaled = scale_quantity(quantity, multiplier)
            display = format_quantity_display(scaled, unit)
            # Keep the original scaled parts in the private ledger. The legacy
            # quantity is still used by review, inventory and product matching.
            row.setdefault("quantity_parts", []).append({
                "ingredient": mapping["recipe_ingredient"],
                "value": str(scaled if scaled is not None else ""),
                "unit": str(unit or ""),
                "quantity": f"{scaled if scaled is not None else ''} {unit or ''}".strip(),
                "size": str(ingredient.get("size") or ""),
                "package_size": str(ingredient.get("package_size") or ""),
                "preparation": str(ingredient.get("preparation") or ""),
                "purchasable_item": mapping["purchasable_item"],
                "choice": [ingredient.get(k) for k in (
                    "recipe_ingredient_id", "requirement_id", "option_id", "alternative_id")],
            })
            if display:
                row["quantities"].append(display)
            else:
                row["amount_unspecified"] = True
    return {
        "id": f"{kind}:{record['id']}", "kind": kind, "record_id": record["id"],
        "recipe_name": record["recipe_name"], "recipe_url": url,
        "servings": plans.servings_number(total), "meal_ids": sorted(meal["id"] for meal in meals),
        "people": sorted({p["member_id"] for meal in meals for p in meal.get("member_portions") or []}),
        "date_from": min(meal["date"] for meal in meals), "date_to": max(meal["date"] for meal in meals),
        "items": [{"id": row["id"], "name": row["name"], "quantity": _quantity_sum(row["quantities"]),
                   "amount_unspecified": row["amount_unspecified"], "components": row["components"],
                   "quantity_parts": row["quantity_parts"],
                   "component_people": row["component_people"]} for row in rows.values()],
    }


def _review_people(contributions):
    from PushShoppingList.services.personal_profiles import Household
    from PushShoppingList.services.food_profiles_service import read_document
    from PushShoppingList.services import food_answers
    document = read_document()
    household = Household(document)
    from .recipe_edit_service import load_recipe_output_metadata

    messages, rules_by_person, recipes = [], {}, {}
    default = household.expand(household.selection)
    for source in contributions:
        url = source.get("recipe_url")
        if url not in recipes:
            recipes[url] = load_recipe_output_metadata(url) if url else None
        with food_answers.for_recipe(recipes[url], url=url, scope=None if recipes[url] else ""):
            for item in source["items"]:
                # Legacy contributions only know the batch recipients. New snapshots
                # keep each bundle attached to its own portions until review.
                by_person = {}
                people = item.get("component_people", [])
                components = item.get("components") or [None]
                for index, component in enumerate(components):
                    ids = people[index] if index < len(people) else source.get("people")
                    targets = (ids if "_household" in document else None) or default
                    for target in targets:
                        for pid in ([target] if target else default):
                            pid = "me" if pid == household.planner_id else pid
                            by_person.setdefault(pid, []).append(component)
                for pid, selected in by_person.items():
                    if pid not in rules_by_person:
                        rules_by_person[pid] = household.effective([pid])
                    line = dict(item, components=selected) if item.get("components") else item
                    marker = food.shopping_item_food_rule_status(line, rules_by_person[pid])["marker"]
                    if marker:
                        messages.append(f"{source['recipe_name']} · {household.names([pid])} · {item['name']} · {marker}")
    return list(dict.fromkeys(messages))


def review_meal_plan_shopping(selection, *, draft=None):
    plan = plans.load_meal_plan() if draft is None else draft
    normalized, selected, week = _selection(selection, plan)
    state = load_item_state()
    contributions, blockers, blocked_sources = [], [], []
    for kind, record, meals in selected:
        try:
            contributions.append(_source_requirements(kind, record, meals, state))
        except ValueError as exc:
            blockers.append(str(exc))
            blocked_sources.append({
                "id": f"{kind}:{record['id']}", "kind": kind, "record_id": record["id"],
                "recipe_name": record["recipe_name"], "recipe_url": record["recipe_url"],
                "servings": record.get("batch_servings") if kind == "batch" else record.get("planned_servings"),
                "meal_ids": sorted(meal["id"] for meal in meals),
                "date_from": min(meal["date"] for meal in meals), "date_to": max(meal["date"] for meal in meals),
                "error": str(exc),
            })
    from . import pantry_balance, shopping_totals
    items = _aggregate(contributions)
    rows = shopping_totals.saved_groups(items, contributions)
    projected = pantry_balance.reconcile(rows, "plan-review", inventory=load_pantry_inventory(),
                                         sources=pantry_balance.plan_sources(plan, state))
    by_id = {uid: row["pantry"] for row in rows for uid in row["ids"]}
    for item in items:
        item["pantry"] = by_id[item["id"]]
        matches = (projected.items[uid] for uid in item["pantry"]["lots"])
        item["pantry_matches"] = [{"id": row["id"], "name": row.get("ingredient_name") or row.get("product_name"),
                                  "quantity": row.get("quantity"), "unit": row.get("unit", ""), "status": row.get("status", "available"),
                                  "expiration_date": row.get("expiration_date", ""),
                                  "condition": pantry_item_lifecycle_status(row)["label"]}
                                 for row in matches]
        item["included"] = True
    warnings = []
    if week and any(source["kind"] == "batch" and (source["date_from"] < week.isoformat() or source["date_to"] > (week + timedelta(days=6)).isoformat()) for source in contributions):
        warnings.append("Selected prep batches include their full cooking yield, including portions scheduled in other weeks.")
    if any(item["pantry_matches"] for item in items):
        warnings.append("Pantry matches are suggestions. Check amounts and exclude items you already have; pantry inventory is not changed.")
    if any(item["amount_unspecified"] for item in items):
        warnings.append("Some ingredients have no stated amount. Check these before shopping.")
    sources = [{key: value for key, value in source.items() if key != "items"} for source in contributions] + blocked_sources
    warnings.extend(_review_people(contributions))
    token = _digest({"selection": normalized, "contributions": contributions, "items": items,
                     "blockers": blockers, "warnings": warnings})
    return {"ok": True, "selection": normalized, "review_token": token, "sources": sources, "items": items,
            "warnings": warnings, "blockers": blockers, "can_add": not blockers and bool(items),
            "lists": list_shopping_plans(), "_contributions": contributions}


def _positive_stock(value):
    try:
        return not isinstance(value, bool) and math.isfinite(float(value)) and float(value) > 0
    except (TypeError, ValueError, OverflowError):
        return False


def project_checks(record, item):
    item["checked"] = record.get("checked", {}).get(item["id"]) is True
    if record.get("source_checks") and item.get("sources"):
        from .shopping_workspace import key
        flags = [record["source_checks"].get(key("contribution", src["id"], item["id"]), item["checked"])
                 for src in item["sources"]]
        item["checked"] = all(flags)
        if any(flags) and not all(flags):
            item["mixed"] = True


def _list_detail(record):
    items = _aggregate(record.get("contributions", []))
    from PushShoppingList.services.shopping_workspace import package_line
    for row in record.get("packages", {}).values():
        items.append(dict(id=row["id"], name=package_line(row), quantity=str(row["quantity"])+" pkg",
                          sources=[], amount_unspecified=False))
    rules = food.load_food_rules(list_id=record["id"])
    composition = {}
    for source in record.get("contributions", []):
        for row in source.get("items", []):
            composition.setdefault(row["id"], []).extend(row.get("components", []))
    for item in items:
        marker = food.shopping_item_food_rule_status(
            {"ingredient": item["name"], "components": composition.get(item["id"], [])}, rules)["marker"]
        if marker:
            item["rule_warning"] = marker
        project_checks(record, item)
        item["pantry_matches"] = []
    from .shopping_totals import groups, purchase_rows
    from .shopping_sections import decorate
    index = groups(items)
    for row in index:
        row["ids"] = [m["id"] for m in row.pop("members")]
    decorate(index, record)
    return {"id": record["id"], "name": record["name"], "items": items, "item_count": len(purchase_rows(index))}


def list_shopping_plans():
    from .shopping_totals import current_groups, purchase_rows
    from .shopping_sections import decorate
    records = load_shopping_plans()["lists"]
    state = load_item_state()
    rows = current_groups(shopping.load_items(), state)
    decorate(rows, next((r for r in records if r["id"] == "current"), {}))
    count = len(purchase_rows(rows, state=state))
    from .shopping_recipe_integrity import saved_checks
    checks = saved_checks(records)
    lists = [{"id": "current", "name": "Current shopping list", "item_count": count}]
    for record in records:
        if record["id"] == "current":
            continue
        summary = {k: v for k, v in _list_detail(record).items() if k != "items"}
        if record["id"] in checks:
            summary["recipe_check_count"] = len(checks[record["id"]])
        lists.append(summary)
    return lists


def shopping_plan_detail(list_id, *, include_groups=False):
    # The current list uses its existing full editor, including non-planner items.
    document = load_shopping_plans()
    record = next((row for row in document["lists"] if row["id"] == list_id), None)
    if record is None:
        raise ShoppingPlanError("That saved shopping list was not found.", 404)
    detail = _list_detail(record)
    if include_groups:
        from .shopping_recipe_integrity import saved_checks
        warnings = saved_checks([record]).get(list_id)
        if warnings:
            detail["recipe_checks"] = warnings
        from .shopping_totals import format_additions, saved_groups, purchase_rows
        inputs = {}
        detail["groups"] = saved_groups([item for item in detail["items"] if item["sources"]],
                                        record.get("contributions", []), inputs=inputs)
        from .shopping_estimates import project
        project(detail["groups"], list_id, document)
        format_additions(detail["groups"])
        from .shopping_sections import decorate
        decorate(detail["groups"], record)
        decorate(detail["items"], record)
        detail["groups"] = purchase_rows(detail["groups"], inputs)
        from .pantry_balance import reconcile
        packages = {uid: dict(p) for uid, p in record.get("packages", {}).items()}
        reconcile([*packages.values(), *detail["groups"]], list_id)
        for item in detail["items"]:
            if item["id"] in packages:
                item["pantry"] = packages[item["id"]]["pantry"]
        detail["item_count"] = len(detail["groups"]) + len(record.get("packages", {}))
    return detail


def stage_contributions(destination, review, excluded):
    """Replace only the reviewed sources on a private copy of the list."""
    old_quantities = {item["id"]: item["quantity"] for item in _aggregate(destination.get("contributions", []))}
    source_ids = {source["id"] for source in review["_contributions"]}
    # A refreshed plan replaces the previous shopping snapshot for that meal.
    for original in destination.get("recipe_originals", {}).values():
        for uid in source_ids:
            original.get("meals", {}).pop(uid, None)
    destination["contributions"] = [source for source in destination.get("contributions", []) if source["id"] not in source_ids]
    for source in review["_contributions"]:
        source = deepcopy(source)
        source["items"] = [row for row in source["items"] if row["id"] not in excluded]
        if source["items"]:
            destination["contributions"].append(source)
    for item in _aggregate(destination["contributions"]):
        if old_quantities.get(item["id"]) != item["quantity"]:
            destination.setdefault("checked", {})[item["id"]] = False


def append_named_list(document, name):
    """Stage an empty saved list in the caller's locked shopping document."""
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
        raise ShoppingPlanError("Enter a shopping-list name of 100 characters or fewer.")
    name = name.strip()
    if name.casefold() == "current shopping list" or any(
        row["name"].casefold() == name.casefold() for row in document["lists"]
    ):
        raise ShoppingPlanError("A shopping list with that name already exists. Choose another name.")
    record = {"id": uuid.uuid4().hex, "name": name, "contributions": [], "checked": {}}
    document["lists"].append(record)
    return record


def add_meal_plan_shopping(payload):
    if not isinstance(payload, dict) or set(payload) - {"selection", "review_token", "excluded_item_ids", "list_id", "new_list_name"}:
        raise ShoppingPlanError("Provide a reviewed meal-plan selection and shopping-list destination.")
    excluded = _id_list(payload.get("excluded_item_ids", []), "excluded ingredient")
    if ("list_id" in payload) == ("new_list_name" in payload):
        raise ShoppingPlanError("Choose an existing shopping list or name a new one.")
    name = payload.get("new_list_name")
    list_id = payload.get("list_id")
    if list_id is not None and (not isinstance(list_id, str) or not list_id.strip()):
        raise ShoppingPlanError("Choose a shopping list.")
    with shopping.SHOPPING_LIST_LOCK, SHOPPING_PLAN_LOCK:
        review = review_meal_plan_shopping(payload.get("selection"))
        if review["blockers"]:
            raise ShoppingPlanError("Resolve or deselect meals with ingredient or serving issues before adding them.")
        if payload.get("review_token") != review["review_token"]:
            raise ShoppingPlanError("The plan or pantry changed. Review the ingredients again before adding them.", 409)
        if set(excluded) - {row["id"] for row in review["items"]}:
            raise ShoppingPlanError("An excluded ingredient is not part of this review.")
        included = [row for row in review["items"] if row["id"] not in excluded]
        if not included:
            raise ShoppingPlanError("Select at least one ingredient to add.")
        stored = deepcopy(load_shopping_plans())
        if name is not None:
            destination = append_named_list(stored, name)
        else:
            destination = next((row for row in stored["lists"] if row["id"] == list_id), None)
            if destination is None and list_id == "current":
                destination = {"id": "current", "name": "Current shopping list", "contributions": [], "checked": {}}
                stored["lists"].append(destination)
            if destination is None:
                raise ShoppingPlanError("That shopping list was not found in this workspace.", 404)
        stage_contributions(destination, review, excluded)
        detail = _list_detail(destination)
        names = [item["name"] for item in included]
        previous_names = shopping.load_items() if destination["id"] == "current" else None
        added = names
        try:
            if previous_names is not None:
                from PushShoppingList.services.product_selection_service import load_item_quantity_context
                from PushShoppingList.services.purchase_mapping_service import purchase_mapping_for_item
                state = load_item_state()
                previous_context = load_item_quantity_context(previous_names)
                added = shopping.add_items(names)["added"]
                owned = set(destination.get("owned_item_keys", []))
                owned.update(purchase_mapping_for_item(name, state)["purchase_group_key"] for name in added)
                kept_keys = {_cart_key(item["name"], owned) for item in detail["items"]}
                removable = owned - kept_keys
                removable = {key for key in removable if not any(not source.get("meal_plan_source_id") for source in previous_context.get(key, {}).get("sources", []))}
                final_names = [name for name in shopping.load_items() if purchase_mapping_for_item(name, state)["purchase_group_key"] not in removable]
                shopping.save_items(final_names, preserve_plan_contributions=True)
                destination["owned_item_keys"] = sorted(owned - removable)
            _save(stored)
        except Exception:
            if previous_names is not None:
                shopping.save_items(previous_names, preserve_plan_contributions=True)
            raise
        return {"ok": True, "list": detail, "added": added, "excluded_count": len(excluded)}


def set_shopping_plan_item_checked(list_id, item_id, checked):
    if not isinstance(checked, bool):
        raise ShoppingPlanError("Checked must be true or false.")
    if list_id == "current":
        raise ShoppingPlanError("Use the current shopping list to update its items.")
    with SHOPPING_PLAN_LOCK:
        stored = load_shopping_plans()
        record = next((row for row in stored["lists"] if row["id"] == list_id), None)
        if record is None or item_id not in {item["id"] for item in _list_detail(record)["items"]}:
            raise ShoppingPlanError("That shopping-list item was not found.", 404)
        record.setdefault("checked", {})[item_id] = checked
        if record.get("source_checks"):
            from .shopping_workspace import key
            for source in record["contributions"]:
                record["source_checks"].pop(key("contribution", source["id"], item_id), None)
        _save(stored)
        return _list_detail(record)


def _cart_key(name, keys):
    # The current list normalizes e.g. "potatoes" to "potato" on insertion.
    key = normalize_item_key(name)
    if key not in keys:
        key = normalize_item_key(shopping.normalize_ingredient_for_shopping_list(name))
    return key


def current_shopping_quantity_sources(items, *, components_by_group=None, for_shopping=False, document=None):
    from PushShoppingList.services.purchase_mapping_service import purchase_mapping_for_item
    state = load_item_state()
    keys = {purchase_mapping_for_item(item, state)["purchase_group_key"] for item in items}
    if for_shopping:
        keys.update(normalize_item_key(item) for item in items)
    document = load_shopping_plans() if document is None else document
    record = next((row for row in document["lists"] if row["id"] == "current"), {})
    result = {}
    for contribution in record.get("contributions", []):
        for row in contribution.get("items", []):
            key = _cart_key(row["name"], keys)
            if key not in keys:
                continue
            # Private product scope stays separate from public quantity/source rows.
            if components_by_group is not None:
                components_by_group.setdefault(key, []).extend(row.get("components", []))
            quantity = row["quantity"]
            if row.get("amount_unspecified") and not for_shopping:
                quantity = (quantity + " + unspecified amount") if quantity else "Amount not specified"
            result.setdefault(key, []).append({
                "label": f"Meal plan: {contribution['recipe_name']}", "ingredient": row["name"],
                "recipe_ingredient": row["name"], "item_key": key, "purchasable_item": row["name"],
                "purchase_group": row["name"], "purchase_group_key": key, "quantity": quantity,
                "amount_unspecified": row.get("amount_unspecified", False),
                "url": contribution["recipe_url"], "meal_plan_source_id": contribution["id"],
            })
            if contribution.get("added_by_user"):
                result[key][-1].update(label="Added by you", addition=dict(row, source=contribution["id"]))
            elif contribution.get("recipe_extra"):
                result[key][-1].update(label=contribution["recipe_name"], recipe_extra=True)
            if for_shopping:
                if contribution.get("buy_full"):
                    result[key][-1]["buy_full"] = True
                result[key][-1]["parts"] = row.get("quantity_parts")
                if row.get("components"):
                    from .shopping_totals import component_master_ids, recipe_images
                    ids = component_master_ids(row["components"])
                    if ids:
                        result[key][-1]["master_ids"] = ids
                    images = recipe_images(row["components"])
                    if images:
                        result[key][-1]["recipe_images"] = images
    return result


def merge_plan_quantity_sources(quantity_sources, planner_sources, *, match_original=False, owned=False):
    """Replace only the same recipe's baseline, retaining unrelated/manual demand."""
    from .shopping_totals import identity
    result = quantity_sources if owned else deepcopy(quantity_sources)
    # Restoring a missing shopping line can regenerate its saved recipe amount.
    # The explicitly entered quantity replaces that amount for this recipe only.
    extras = {(normalize_recipe_url_key(s["url"]), identity(s["item_key"]))
              for rows in planner_sources.values() for s in rows if s.get("recipe_extra")}
    if extras:
        for key, sources in result.items():
            result[key] = [s for s in sources if s.get("manual") or not s.get("url") or
                           (normalize_recipe_url_key(s["url"]), identity(s.get("item_key") or key)) not in extras]
    for key, additions in planner_sources.items():
        urls = {normalize_recipe_url_key(source["url"]) for source in additions
                if source["url"] and not source.get("recipe_extra")}
        if not urls:
            # Only planned meals replace a baseline for an entire purchase group.
            result.setdefault(key, []).extend(additions)
            continue
        for existing_key, sources in result.items():
            result[existing_key] = [source for source in sources if source.get("manual") or source.get("direct") or not (
                (normalize_item_key(source.get("purchase_group_key") or existing_key) == key
                 or (match_original and normalize_item_key(source.get("item_key")) == key))
                and normalize_recipe_url_key(source.get("url")) in urls
            )]
        result.setdefault(key, []).extend(additions)
    return result


def prune_current_shopping_contributions(items):
    """A removed line must not regain its previous plan amount when re-added."""
    from PushShoppingList.services.purchase_mapping_service import purchase_mapping_for_item
    state = load_item_state()
    keys = {purchase_mapping_for_item(item, state)["purchase_group_key"] for item in items}
    with SHOPPING_PLAN_LOCK:
        stored = load_shopping_plans()
        record = next((row for row in stored["lists"] if row["id"] == "current"), None)
        if record is None:
            return
        edits = record.get("shopping_source_edits", {})
        if edits:
            retained = {normalize_item_key(name) for name in items}
            record["shopping_source_edits"] = {k: v for k, v in edits.items()
                                                if v["member"] in retained or (items and v.get("optional_requirement"))}
        if "packages" in record:
            from PushShoppingList.services.shopping_workspace import package_line
            record["packages"] = {k: v for k, v in record["packages"].items() if package_line(v) in items}
        for source in record.get("contributions", []):
            source["items"] = [row for row in source["items"] if _cart_key(row["name"], keys) in keys]
        record["contributions"] = [source for source in record.get("contributions", []) if source["items"]]
        if not items:
            record.pop("recipe_originals", None)
        record["owned_item_keys"] = [key for key in record.get("owned_item_keys", []) if key in keys]
        _save(stored)
