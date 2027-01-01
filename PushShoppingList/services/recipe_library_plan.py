"""Show scheduled meals in Recipes and review and commit schedule and cart changes."""
from collections import Counter
from contextlib import nullcontext
from copy import deepcopy
from datetime import date
import re

from flask import g, jsonify

from . import history_workspaces as history
from . import meal_plan_service as planner
from . import meal_plan_shopping_service as lists
from . import pantry_service as pantry
from . import pantry_balance, shopping_totals, shopping_workspace
from . import shopping_list_service as shopping
from .meal_plan_shopping_service import ShoppingPlanError, _digest
from .purchase_mapping_service import purchase_mapping_for_item
from .recipe_url_service import normalize_recipe_url_key as recipe_key


def _reference(meal):
    # Cooking a batch completes all of its allocations in the pantry ledger.
    return "batch:" + meal["batch_id"] if meal.get("batch_id") else "meal:" + meal["id"]


def _active(meals, today):
    start = today.isoformat()
    upcoming = [meal for meal in meals if meal["date"] >= start]
    if not upcoming:
        return []
    completed = pantry.load_pantry_inventory().get("reconciliation", {}).get("completed", {})
    return [meal for meal in upcoming if _reference(meal) not in completed]


def _order(meal):
    return meal["date"], planner.MEAL_TYPES.index(meal["meal_type"]), meal["id"]


def membership(urls, today, *, plan=None):
    """One workspace read per document. Keep personal details out of the card index."""
    if not urls:
        return {}
    if plan is None:
        plan = planner.load_meal_plan()
    meals = _active(plan["meals"], today)
    if not meals:
        return {}
    monday = planner.week_start(today.isoformat())
    by_key = {}
    for meal in sorted(meals, key=_order):
        key = recipe_key(meal["recipe_url"])
        if not key:
            continue
        if key not in by_key:
            by_key[key] = dict(occurrence_count=0, this_week=False, next_week=False,
                               next_occurrence={k: meal[k] for k in ("date", "meal_type")})
        entry = by_key[key]
        offset = (date.fromisoformat(meal["date"]) - monday).days
        entry["occurrence_count"] += 1
        entry["this_week"] |= offset < 7
        entry["next_week"] |= 7 <= offset < 14
    return {url: by_key[key] for url in urls if (key := recipe_key(url)) in by_key}


def remove_scheduled_meal(meal_id, revision, today):
    with history.lock("shopping"), planner.MEAL_PLAN_LOCK:
        meals = _active(planner.load_meal_plan()["meals"], today)
        meal = next((m for m in meals if m["id"] == meal_id), None)
        if not meal or not revision.contains(_digest(meal)):
            return False
        return planner.delete_meal(meal_id)


def attach_schedules(rows, *, today=None):
    plan = planner.load_meal_plan()
    meals = plan["meals"]
    wanted = {recipe_key(row["url"]) for row in rows}
    if today:
        counts = Counter(m.get("batch_id") for m in meals)
        batches = {b["id"]: b for b in plan["batches"]}
        current = _current(lists.load_shopping_plans()) or {}
        sources = {s["id"]: s for s in current.get("contributions", [])
                   if s.get("id") and s.get("items") and not s.get("added_by_user")}
        meals = _active(meals, today)
    fields = ("id", "date", "meal_type", "planned_servings", "member_portions", "portion_mode",
              "batch_id", "recipe_name", "recipe_url", "prep_notes")
    by_url = {}
    for meal in sorted(meals, key=_order):
        key = recipe_key(meal["recipe_url"])
        if key not in wanted:
            continue
        detail = dict({k: meal.get(k) for k in fields}, revision=_digest(meal))
        if today:
            source = sources.get(_reference(meal))
            detail.update(in_cart=bool(source), buy_full=bool(source and source.get("buy_full")))
            batch = batches.get(meal.get("batch_id"))
            if batch:
                detail.update(batch_servings=batch["batch_servings"], batch_count=counts[batch["id"]],
                              batch_notes=batch.get("prep_notes", ""))
        by_url.setdefault(key, []).append(detail)
    for row in rows:
        row["scheduled"] = by_url.get(recipe_key(row["url"]), [])


def _stage_meals(draft, rows, prepare, available):
    additions, meal_ids, seen = [], [], set()
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict) or not isinstance(row.get("recipe_url"), str):
            raise ValueError(f"Recipe {index}: Choose a recipe.")
        url = row["recipe_url"]
        if url not in available:
            raise ValueError(f"Recipe {index} is no longer available. Remove it or reload Recipes.")
        name = available[url]["name"]
        key = recipe_key(url)
        if key in seen:
            raise ValueError(f"{name} is selected twice. Use one schedule for its dates.")
        seen.add(key)
        if not row.get("adjust_id"):
            additions.append(row)
            continue
        meal = next((m for m in draft["meals"] if m["id"] == row["adjust_id"]), None)
        if not meal or recipe_key(meal["recipe_url"]) != key or row.get("revision") != _digest(meal):
            raise ShoppingPlanError(f"{name} changed. Reopen meal planning to review its schedule.", 409)
        slots = row.get("allocations")
        if not isinstance(slots, list) or len(slots) != 1 or not isinstance(slots[0], dict):
            raise ValueError(f"Choose one meal to adjust for {name}.")
        patch = dict(slots[0])
        patch.pop("id", None)
        try:
            planner.update_meal(meal["id"], patch, draft=draft)
        except ValueError as error:
            raise ValueError(f"{name} · {error}") from error
        meal_ids.append(meal["id"])
    entries = prepare(additions, available=available) if additions else []
    if entries:
        try:
            _, meals = planner.add_meal_prep_batches(entries, draft=draft)
        except ValueError as error:
            match = re.match(r"Recipe (\d+): (.*)", str(error))
            if not match:
                raise
            name = entries[int(match[1])-1]["batch"]["recipe_name"]
            raise ValueError(f"{name} · {match[2]}") from error
        meal_ids.extend(m["id"] for m in meals)
    return meal_ids, entries


def _current(document):
    return next((row for row in document["lists"] if row["id"] == "current"), None)


def _rows(cart, plan):
    document = history._unproject(cart["plans"])
    rows = shopping_totals.current_groups(cart["items"], cart["state"])
    inputs = {}
    shopping_workspace.include_current_amounts(rows, document=document, inputs=inputs)
    rows = shopping_totals.purchase_rows(rows, inputs, cart["state"])
    pantry_balance.reconcile(rows, "current", sources=pantry_balance.plan_sources(plan, cart["state"]))
    return rows


def _stage_cart(cart, draft, meal_ids, pantry):
    # One batch can span many dates. Shopping counts its cooking yield once.
    selected = set(meal_ids)
    batches, singles = set(), []
    for meal in draft["meals"]:
        if meal["id"] in selected:
            if meal.get("batch_id"):
                batches.add(meal["batch_id"])
            else:
                singles.append(meal["id"])
    review = lists.review_meal_plan_shopping({"batch_ids": sorted(batches), "meal_ids": singles}, draft=draft)
    if review["blockers"] or not review["items"]:
        raise ValueError(" ".join(review["blockers"]) or "No ingredients to add. Turn off Add to cart to plan only.")
    after = deepcopy(cart)
    document = history._unproject(after["plans"])
    destination = _current(document)
    if destination is None:
        destination = {"id": "current", "name": "Current shopping list", "contributions": [], "checked": {}}
        document["lists"].append(destination)
    if not pantry:
        for source in review["_contributions"]:
            source["buy_full"] = True
    lists.stage_contributions(destination, review, [])
    staged = shopping.stage_items(after["items"], [item["name"] for item in review["items"]])
    if staged["selection_needed"]:
        raise ValueError("Resolve the ingredient choices before shopping or turn off the cart option.")
    owned = set(destination.get("owned_item_keys", []))
    owned.update(purchase_mapping_for_item(name, cart["state"])["purchase_group_key"] for name in staged["added"])
    destination["owned_item_keys"] = sorted(owned)
    after["plans"] = history._project(document)
    refs = {source["id"] for source in review["_contributions"]}
    lines, found = [], set()
    for row in _rows(after, draft):
        included = refs.intersection(s.get("plan_ref") for s in row.get("sources", []))
        if not included:
            continue
        found.update(included)
        p = row["pantry"]
        sources = sorted((s.get("plan_ref") not in refs, s["label"], s["quantity"] or "Check amount")
                         for s in row["sources"])
        lines.append(dict(name=row["name"], need=p["need"], have=p["have"], buy=p["buy"],
                          covered="enough" in p["filters"], reason=p["reason"],
                          sources=[dict(existing=old, label=label, quantity=qty) for old, label, qty in sources]))
    if refs != found:
        raise ValueError("Some meal quantities could not be matched to the cart. Review the ingredient choices or plan without shopping.")
    # Other dishes may have the same ingredient. Bind confirmation to the entire
    # resulting row, but never send private shopping or pantry records to the browser.
    warnings = [w for w in review["warnings"] if not w.startswith("Pantry matches are suggestions")]
    return after, sorted(lines, key=lambda r: r["name"]), sorted(warnings)


def _commit(before, draft, cart, after, receipt=None):
    """Both locks are held. Roll back the plan if the cart writer rolls back."""
    planner.save_meal_plan(draft)
    if cart is not None:
        try:
            history._save_shopping(cart, after)
        except Exception:
            planner.save_meal_plan(before)
            raise
        if receipt is not None:
            # A lost response or interruption between stores must never schedule
            # these meals twice. A pending receipt can finish only this cart.
            del receipt["pending"]
            planner.save_meal_plan(draft)


def _resume(before, request_id, pantry):
    pending = before["library_receipts"][request_id]["pending"]
    cart = history.read("shopping")
    if _digest(cart) != pending["after"]:
        # The current list is stored separately from its ingredient sources.
        # Recover a write between the two only if every other value matches.
        original = cart
        if _digest(cart) != pending["before"]:
            added = set(pending["added"])
            original = dict(cart, items=[item for item in cart["items"] if item not in added])
        if _digest(original) != pending["before"]:
            raise ShoppingPlanError("Meals were saved, but the cart changed. Review ingredients in Meal Planner.", 409)
        after, _, _ = _stage_cart(original, before, pending["meals"], pantry)
        if _digest(after) != pending["after"] or (original is not cart and cart["items"] != after["items"]):
            raise ShoppingPlanError("Meals were saved. Review the updated ingredients in Meal Planner.", 409)
        history._save_shopping(cart, after)
    del before["library_receipts"][request_id]["pending"]
    planner.save_meal_plan(before)


def restore_combined(payload, undo):
    with history.lock("shopping"), planner.MEAL_PLAN_LOCK:
        before, cart = planner.load_meal_plan(), history.read("shopping")
        draft = history._unproject(history._apply(history._project(before), payload["changes"], undo))
        after = history._apply(cart, payload["cart"], undo)
        _commit(before, draft, cart, after)
        return {"cart": True, "list_count": shopping_workspace.current_item_count(after["items"], after["state"])}


def submit(body, prepare, library, today):
    action = body["library_action"]
    request_id = body.get("request_id")
    if action not in ("review", "save") or not isinstance(request_id, str) or not re.fullmatch("[a-f0-9]{32}", request_id):
        raise ValueError("Reopen meal planning and review your selection.")
    if not all(isinstance(body.get(k), bool) for k in ("cart", "pantry")):
        raise ValueError("Choose whether to shop and use pantry inventory.")
    rows = body["batches"]
    fingerprint = _digest([rows, body["cart"], body["pantry"]])
    with history.lock("shopping") if body["cart"] else nullcontext(), planner.MEAL_PLAN_LOCK:
        before = planner.load_meal_plan()
        receipt = before.get("library_receipts", {}).get(request_id)
        if receipt:
            if receipt["fingerprint"] != fingerprint:
                raise ShoppingPlanError("That plan was already saved. Reopen meal planning.", 409)
            if "pending" in receipt and action == "save":
                _resume(before, request_id, body["pantry"])
                g.recovered_library_cart = True
            return jsonify(ok=True, saved=True, repeated=True, count=len(rows))
        if body.get("active_only"):
            active_ids = {m["id"] for m in _active(before["meals"], today)}
            if any(not isinstance(r, dict) or not isinstance(r.get("adjust_id"), str)
                   or r["adjust_id"] not in active_ids for r in rows):
                raise ShoppingPlanError("This meal is no longer upcoming. Reopen its schedule.", 409)
        draft = deepcopy(before)
        meal_ids, entries = _stage_meals(draft, rows, prepare, library())
        cart = after = None
        lines, warnings = [], []
        if body["cart"]:
            cart = history.read("shopping")
            after, lines, warnings = _stage_cart(cart, draft, meal_ids, body["pantry"])
        token = _digest([request_id, fingerprint, before, entries, cart, lines, warnings])
        if action == "review":
            return jsonify(ok=True, lines=lines, warnings=warnings, review_token=token)
        if body.get("review_token") != token:
            raise ShoppingPlanError("Your plan, recipes or cart changed. Review the updated amounts before saving.", 409)
        receipts = draft.setdefault("library_receipts", {})
        if len(receipts) >= 100:
            oldest = next((key for key, value in receipts.items() if "pending" not in value), None)
            if oldest:
                del receipts[oldest]
        receipt = receipts[request_id] = {"fingerprint": fingerprint}
        if cart is not None:
            receipt["pending"] = dict(meals=meal_ids, before=_digest(cart), after=_digest(after),
                                      added=after["items"][len(cart["items"]):])
            g.library_cart_changes = list(history._changes(cart, after))
        _commit(before, draft, cart, after, receipt)
        return jsonify(ok=True, saved=True, count=len(rows),
                       list_count=shopping_workspace.current_item_count(after["items"], after["state"]) if after else None), 201

