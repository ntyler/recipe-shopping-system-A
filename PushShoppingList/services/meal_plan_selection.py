"""Review and apply one selection of scheduled occurrences in the active workspace."""
from collections import defaultdict
from contextlib import nullcontext
from copy import deepcopy
from datetime import date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from uuid import uuid4

from flask import current_app
from itsdangerous import BadSignature, URLSafeTimedSerializer

from . import history_workspaces as history, workspace_history as journal
from . import meal_plan_service as meals, meal_plan_shopping_service as shopping
from . import pantry_service as pantry, pantry_balance as balance, pantry_transactions as transactions
from . import recipe_library_plan as library, shopping_workspace, storage_service
from .file_lock_service import workspace_write_lock
from .meal_plan_shopping_service import ShoppingPlanError, _digest
from .recipe_quantity_service import format_fraction

LABELS = {"move": "Reschedule", "copy": "Copy", "adjust": "Adjust servings for",
          "remove": "Remove", "cart": "Shop for", "cook": "Mark cooked"}
MAX_SERVINGS = 10000


def _number(value):
    n = meals.normalize_positive_servings(value)
    if n > MAX_SERVINGS:
        raise ValueError("Enter no more than 10,000 servings.")
    return Decimal(str(n))


def _row(meal):
    return dict(id=meal["id"], name=meal["recipe_name"], date=meal["date"], slot=meal["meal_type"],
                servings=meal.get("planned_servings"), batch=meal.get("batch_id"), plan=meal.get("plan_id"),
                people=[dict(name=p["name"], servings=p["servings"]) for p in meal.get("member_portions", [])])


def _resized(meal, raw, members):
    total = _number(raw)
    if not meal.get("member_portions"):
        return meals.edited_meal(meal, {"planned_servings": meals.servings_number(total)}, members)
    previous = meals.allocated_batch_servings([meal])
    portions = meal["member_portions"]
    if not previous or sum(Decimal(str(p["servings"])) for p in portions) != previous:
        raise ValueError("Check family allocations for " + meal["recipe_name"] + " first.")
    scaled, left = [], total
    for person in portions:
        share = left if person is portions[-1] else round(total * Decimal(str(person["servings"])) / previous, 4)
        if share <= 0:
            raise ValueError("These portions are too small. Adjust family servings individually.")
        left -= share
        scaled.append(dict(member_id=person["member_id"], servings=meals.servings_number(share)))
    return meals.edited_meal(meal, {"member_portions": scaled, "planned_servings": meals.servings_number(total)},
                             members, "family")


def _shift_steps(batch, offset, copying):
    for step in batch["prep_steps"]:
        if copying:
            step.update(id=uuid4().hex, completed=False)
        if not step["completed"]:
            step["date"] = (date.fromisoformat(step["date"]) + offset).isoformat()


def _edit(draft, selected, action, values, result):
    """Validate final slots together, including swaps. Keep unselected allocations intact."""
    members = {p["id"]: p for p in draft["members"]}
    chosen = {m["id"] for m in selected}
    changed = {}
    copying = action == "copy"
    now = datetime.utcnow().replace(microsecond=0).isoformat() + "Z"
    plan_ids = {}
    batches = defaultdict(list)
    for meal in selected:
        if meal.get("batch_id"):
            batches[meal["batch_id"]].append(meal)
        if action == "remove":
            continue
        uid = meal["id"]
        value = values.get(uid)
        if action == "adjust":
            row = _resized(meal, value, members)
        else:
            if not isinstance(value, dict) or set(value) != {"date", "meal_type"}:
                raise ValueError("Choose a date and meal period for each meal.")
            if copying and meal.get("member_portions"):
                meals.normalize_member_portions(meal["member_portions"], members)
            row = meals.edited_meal(meal, value, members, "family" if meal.get("member_portions") else None)
        result["changes"].append({"before": _row(meal), "after": _row(row)})
        if copying:
            row.update(id=uuid4().hex, created_at=now)
            if meal.get("plan_id"):
                row["plan_id"] = plan_ids.setdefault(meal["plan_id"], uuid4().hex)
        changed[uid] = row
    other = [m for m in draft["meals"] if m["id"] not in chosen]
    if action in ("move", "copy"):
        meals.validate_edited_slots(changed.values(), draft["meals"] if copying else other, () if copying else selected)
    if copying:
        # Legacy records can have a plan ID on the batch alone.
        for batch in draft["batches"]:
            if batch["id"] in batches and batch.get("plan_id"):
                plan_ids.setdefault(batch["plan_id"], uuid4().hex)
        draft["plans"].extend(dict(id=key, created_at=now) for key in plan_ids.values())
        draft["meals"].extend(changed.values())
    elif action == "remove":
        draft["meals"] = other
        affected = {m.get("plan_id") for m in selected}
        active = {m.get("plan_id") for m in other}
        draft["plans"] = [p for p in draft["plans"] if p["id"] not in affected - active]
    else:
        draft["meals"] = [changed.get(m["id"], m) for m in draft["meals"]]

    for uid, group in batches.items():
        batch = next(b for b in draft["batches"] if b["id"] == uid)
        remaining = [m for m in other if m.get("batch_id") == uid]
        old = Decimal(str(batch["batch_servings"]))
        status = result["warnings"]
        if action == "remove" and not remaining:
            draft["batches"].remove(batch)
            status.append(f"{batch['recipe_name']} · Remove the empty prep batch and its {len(batch['prep_steps'])} prep tasks.")
            continue
        if action in ("adjust", "remove"):
            if old < meals.allocated_batch_servings(group + remaining):
                raise ValueError("Fix the overallocated prep batch before changing its portions.")
            new_total = old - meals.allocated_batch_servings(group)
            if action == "adjust":
                new_total += meals.allocated_batch_servings(changed[m["id"]] for m in group)
            batch["batch_servings"] = meals.servings_number(_number(new_total))
            status.append(f"{batch['recipe_name']} · Prep yield {old} → {new_total}. Other portions stay unchanged.")
        if action not in ("move", "copy"):
            continue
        if copying:
            batch = deepcopy(batch)
            batch.update(id=uuid4().hex, created_at=now)
            if batch.get("plan_id"):
                batch["plan_id"] = plan_ids[batch["plan_id"]]
            if remaining:
                batch["batch_servings"] = meals.servings_number(_number(meals.allocated_batch_servings(group)))
                batch.pop("planned_yield", None)
                status.append(f"{batch['recipe_name']} · New batch for the selected portions only.")
            for m in group:
                changed[m["id"]]["batch_id"] = batch["id"]
            draft["batches"].append(batch)
        if not batch["prep_steps"]:
            continue
        if remaining and not copying:
            status.append(f"{batch['recipe_name']} · Shared prep tasks keep their dates.")
        else:
            offset = min(date.fromisoformat(changed[m["id"]]["date"]) for m in group) - min(
                date.fromisoformat(m["date"]) for m in group)
            _shift_steps(batch, offset, copying)
            status.append(f"{batch['recipe_name']} · {len(batch['prep_steps'])} prep tasks. "
                          f"{'New' if copying else 'Open'} tasks shift by {offset.days} days.")


def _cook(selected, plan, stock, options, result):
    """Simulate each cooking event once against a single private inventory."""
    state = shopping.load_item_state()
    sources = list(balance.plan_sources(plan, state, include_past=True))
    ledger = stock.setdefault("reconciliation", {})
    completed = ledger.setdefault("completed", {})
    refs = list(dict.fromkeys(library._reference(m) for m in selected))
    pending = [ref for ref in refs if ref not in completed]
    servings = options.get("servings", {})
    overrides = options.get("amounts", {})
    if not isinstance(servings, dict) or not isinstance(overrides, dict) or set(servings) - set(pending):
        raise ValueError("Review the cooking events again.")
    upcoming = {library._reference(m) for m in plan["meals"] if m["date"] >= pantry.today_iso()}
    relevant = [s for s in sources if s["id"] in pending or s["id"] in upcoming]
    result["cooking"] = []
    known = set()
    for ref in pending:
        context = dict(ref=ref)
        if ref in servings:
            context["servings"] = meals.servings_number(_number(servings[ref]))
        rows, source, actual = transactions._cook(context, sources, stock, state)
        projected = balance.reconcile(rows, ref, inventory=stock, sources=relevant, cooking=True)
        for uid, lot in projected.lots.items():
            held = sum(n for key, n in projected.reserved[uid].items() if key != ref)
            lot["held"] = str(held / Fraction(lot["factor"]))
        fields, deductions = [], []
        operation = uuid4().hex
        for row in rows:
            line = row["pantry"]
            key = line["key"]
            known.add(key)
            available = min(Fraction(line["free"]), Fraction(line["physical"]))
            amount = min(available, balance.number(line["required"])) if line["required"] and not line["reason"] else 0
            if key in overrides:
                amount = transactions._amount(dict(amount=overrides[key])) if overrides[key] != "" else 0
            after = line["have"]
            if amount:
                if line["reason"] or amount > available:
                    raise ValueError(f"Check the available amount of {line['name']} or skip this ingredient.")
                change = transactions._consume(stock, line, dict(amount=str(amount), unit=line["unit"]),
                                               dict(lots=projected.lots), operation)
                deductions.append(change)
                after = change["after"]
            fields.append(dict(key=key, name=line["name"], unit=line["unit"], need=line["need"],
                               have=line["have"], available=line["available"], remaining=after,
                               amount=format_fraction(amount) if amount else "", reason=line["reason"],
                               short=bool(line["required"] and available < balance.number(line["required"]))))
        result["cooking"].append(dict(ref=ref, title=source["recipe_name"], servings=actual, lines=fields))
        ledger.setdefault("events", {})[operation] = dict(kind="cook", ref=ref, servings=actual, lines=deductions,
            url=source["recipe_url"], title=source["recipe_name"], timestamp=pantry.now_iso(),
            user=storage_service.active_user_id(), request=_digest([ref, fields]))
        completed[ref] = operation
    if set(overrides) - known:
        raise ValueError("Refresh the ingredients before changing stock.")
    if pending and len(pending) != len(refs):
        result["warnings"].append("Previously cooked meals will be skipped. Their pantry use stays unchanged.")
    if not pending:
        result["blocked"] = "All selected meals have already been recorded."


def _affected_cart(cart, draft, selected, result, *, original_plan=None):
    """Keep existing ingredient exclusions and independent contributions on edits."""
    from .purchase_mapping_service import purchase_mapping_for_item
    from .product_selection_service import load_item_quantity_context

    refs = {library._reference(m) for m in selected}
    after = deepcopy(cart)
    document = history._unproject(after["plans"])
    current = library._current(document)
    linked = [c for c in (current or {}).get("contributions", []) if c["id"] in refs]
    if not linked:
        return cart
    by_ref = {library._reference(m): m["id"] for m in draft["meals"]}
    ids = [by_ref[c["id"]] for c in linked if c["id"] in by_ref]
    fresh = {}
    if ids:
        review = shopping.review_meal_plan_shopping({"meal_ids": ids}, draft=draft)
        if review["blockers"]:
            raise ValueError(" ".join(review["blockers"]))
        fresh = {c["id"]: c for c in review["_contributions"]}
    current["contributions"] = [c for c in current["contributions"] if c["id"] not in refs]
    touched = set()
    for source in linked:
        previous = {r["id"]: r for r in source["items"]}
        updated = fresh.get(source["id"])
        if updated:
            if original_plan is not None:
                # A switched ingredient option can introduce new items. Retain
                # only exclusions that were actually possible in the prior meal.
                old_ids = [m["id"] for m in original_plan["meals"] if library._reference(m) == source["id"]]
                _, old_selection, _ = shopping._selection({"meal_ids": old_ids}, original_plan)
                old = shopping._source_requirements(*old_selection[0], cart["state"], recipes={})
                excluded = {r["id"] for r in old["items"]} - previous.keys()
                updated["items"] = [r for r in updated["items"] if r["id"] not in excluded]
            else:
                updated["items"] = [r for r in updated["items"] if r["id"] in previous]
            if source.get("buy_full"):
                updated["buy_full"] = True
            if updated["items"]:
                current["contributions"].append(updated)
        amounts = {r["id"]: r["quantity"] for r in (updated or {}).get("items", [])}
        for key, old in previous.items():
            if amounts.get(key) != old["quantity"]:
                touched.add(key)
                result["cart_changes"].append(dict(name=old["name"], source=source["recipe_name"],
                    before=old["quantity"] or "Check amount", after=amounts.get(key, "Removed") or "Check amount"))
    for key in touched:
        current.setdefault("checked", {})[key] = False
    owned = set(current.get("owned_item_keys", []))
    if original_plan is not None:
        incoming = [r["name"] for c in fresh.values() for r in c["items"]]
        from .recipe_shopping_sync import reconcile
        after["items"] = reconcile(cart["items"], {}, {}, current, cart["state"], incoming=incoming)
        owned.update(purchase_mapping_for_item(n, cart["state"])["purchase_group_key"]
                     for n in after["items"] if n not in cart["items"])
        current["owned_item_keys"] = sorted(owned)
    removed = {shopping._cart_key(r["name"], owned) for source in linked for r in source["items"]}
    retained = {shopping._cart_key(r["name"], owned) for c in current["contributions"] for r in c["items"]}
    candidates = (owned & removed) - retained
    if candidates:
        context = load_item_quantity_context(cart["items"])
        removable = {k for k in candidates if not any(not s.get("meal_plan_source_id")
                     for s in context.get(k, {}).get("sources", []))}
        after["items"] = [n for n in after["items"] if
                          purchase_mapping_for_item(n, cart["state"])["purchase_group_key"] not in removable]
        current["owned_item_keys"] = sorted(owned - removable)
    after["plans"] = history._project(document)
    return after


def save_edited_plan(draft):
    """Use the same cart transaction and joint undo for single edits as for bulk edits."""
    from flask import g, has_request_context
    from .recipe_shopping_sync import notify
    if not (storage_service.active_user_id() or storage_service.active_guest_session_id()):
        return meals.save_meal_plan(draft)
    current = library._current(shopping.load_shopping_plans()) or {}
    linked = {c["id"] for c in current.get("contributions", [])
              if c.get("kind") in ("meal", "batch") and not c.get("added_by_user")}
    if not linked:
        return meals.save_meal_plan(draft)
    before = meals.load_meal_plan()

    def demand(plan):
        by_ref = defaultdict(list)
        for meal in plan["meals"]:
            ref = library._reference(meal)
            if ref in linked:
                by_ref[ref].append(tuple(meal.get(k) for k in (
                    "id", "recipe_url", "planned_servings", "member_portions", "date",
                    "ingredients", "ingredient_option_selections", "ingredient_base_servings")))
        for batch in plan["batches"]:
            ref = "batch:" + batch["id"]
            if ref in by_ref:
                by_ref[ref].append(batch["batch_servings"])
        return by_ref

    previous, upcoming = demand(before), demand(draft)
    changed = {ref for ref in previous if previous[ref] != upcoming.get(ref)}
    selected = [m for m in before["meals"] if library._reference(m) in changed]
    if not selected:
        return meals.save_meal_plan(draft)
    cart = history.read("shopping")
    after = _affected_cart(cart, draft, selected, {"cart_changes": []}, original_plan=before)
    library._commit(before, draft, cart, after)
    if has_request_context() and after != cart:
        g.library_cart_changes = list(history._changes(cart, after))
        notify()


def _quantities(draft, selected, result):
    review = shopping.review_meal_plan_shopping({"meal_ids": [m["id"] for m in selected]}, draft=draft)
    result["warnings"].extend(w for w in review["warnings"] if not w.startswith("Pantry matches are suggestions"))
    result["warnings"].extend(review["blockers"])
    result["ingredients"] = [dict(name=r["name"], quantity=r["quantity"]) for r in review["items"]]


def _prepare(before, selected, action, options, stock, cart):
    draft = deepcopy(before)
    after = cart
    completed = stock.get("reconciliation", {}).get("completed", {})
    refs = {library._reference(m) for m in selected}
    chosen = {m["id"] for m in selected}
    warnings = []
    result = dict(changes=[], warnings=warnings, cart_changes=[], lines=[], meals=[
        dict(_row(m), cooked=library._reference(m) in completed) for m in selected],
        recipes=len({meals.normalize_recipe_url_key(m["recipe_url"]) for m in selected}),
        servings=meals.servings_number(meals.allocated_batch_servings(selected)))
    _, groups, _ = shopping._selection({"meal_ids": sorted(chosen)}, before)
    result["batches"] = sum(kind == "batch" for kind, _, _ in groups)
    for kind, batch, portions in groups:
        if kind == "batch" and len(portions) > 1:
            extra = [m for m in portions if m["id"] not in chosen]
            scope = "The whole batch counts once." if action in ("cook", "cart") else ""
            if extra:
                dates = ", ".join(m["date"] + " " + m["meal_type"] for m in extra)
                scope += f" Also scheduled for {dates}."
            warnings.append(f"{batch['recipe_name']} · Shared batch of {batch['batch_servings']} servings across "
                            f"{len(portions)} meals. {scope.strip()}".rstrip())
    if action == "cook":
        _cook(selected, before, stock, options, result)
    elif action == "cart":
        if not isinstance(options.get("pantry"), bool):
            raise ValueError("Choose whether to use pantry inventory.")
        ids = [m["id"] for m in selected if library._reference(m) not in completed]
        if not ids:
            raise ValueError("These meals have already been cooked.")
        if len(ids) < len(selected):
            warnings.append("Already cooked meals will be skipped.")
        current = library._current(history._unproject(cart["plans"])) or {}
        if any(c["id"] in refs for c in current.get("contributions", [])):
            warnings.append("Existing quantities for these meals will be updated once. Direct and manual quantities stay separate.")
        after, result["lines"], reviews = library._stage_cart(cart, draft, ids, options["pantry"])
        warnings.extend(reviews)
        result["applied"] = ids
    else:
        values = options.get("values", {})
        if not isinstance(values, dict) or (action != "remove" and set(values) != chosen):
            raise ValueError("Review a value for each selected meal.")
        _edit(draft, selected, action, values, result)
        # A normalized legacy row can gain empty optional fields. That alone
        # should never rewrite the plan or refresh its linked cart quantities.
        if action in ("move", "adjust") and all(c["before"] == c["after"] for c in result["changes"]):
            result["blocked"] = "No changes needed."
            return result, before, cart
        if action == "adjust":
            _quantities(draft, selected, result)
        if action in ("move", "adjust", "remove"):
            after = _affected_cart(cart, draft, selected, result)
        if action == "remove":
            warnings.append("Saved recipes, historical pantry use, and separate saved shopping lists will be kept.")
        if action == "copy":
            warnings.append("Copies start uncooked with fresh prep tasks. No items will be added to the cart.")
    return result, draft, after


def _delta(previous, updated):
    return list(history._changes(history._project(previous), history._project(updated)))


def _commit(before, draft, cart, after, inventory, stock, action, count):
    change = {"changes": _delta(before, draft)}
    if action == "cook":
        pantry.save_pantry_inventory(stock)
        change["cooking"] = _delta(inventory, pantry.load_pantry_inventory())
    elif action == "cart":
        history._save_shopping(cart, after)
        change["planner_shopping"] = list(history._changes(cart, after))
    else:
        if after != cart:
            change["cart"] = list(history._changes(cart, after))
        library._commit(before, draft, cart if after != cart else None, after)
    journal.record("planner", "", "Meal Planner", f"{LABELS[action]} {count} meal{'s' if count != 1 else ''}",
                   change, bulk=count > 1)


def restore(payload, undo):
    """Cart-only and pantry-only operations still belong to planner history."""
    if "cooking" in payload:
        inventory = pantry.load_pantry_inventory()
        projected = history._apply(history._project(inventory), payload["cooking"], undo)
        pantry.save_pantry_inventory(history._unproject(projected, inventory))
        return {"pantry": True}
    with history.lock("shopping"):
        cart = history.read("shopping")
        after = history._apply(cart, payload["planner_shopping"], undo)
        history._save_shopping(cart, after)
        return {"cart": True, "list_count": shopping_workspace.current_item_count(after["items"], after["state"])}


def submit(body):
    if (not isinstance(body, dict) or not isinstance(body.get("action"), str)
            or body["action"] not in LABELS or not isinstance(body.get("options", {}), dict)):
        raise ValueError("Choose a meal action.")
    action = body["action"]
    options = body.get("options", {})
    ids = shopping._id_list(body.get("meal_ids"), "meal")
    if not ids or len(ids) != len(body["meal_ids"]):
        raise ValueError("Select distinct scheduled meals.")
    applying = body.get("stage") == "apply"
    if not applying and body.get("stage") != "review":
        raise ValueError("Review the selection before applying.")
    owner = storage_service.active_user_id() or storage_service.active_guest_session_id()
    if not owner:
        raise ShoppingPlanError("Reopen the planner in your workspace.", 403)
    signer = URLSafeTimedSerializer(current_app.secret_key, salt="meal-planner-selection")
    writing = workspace_write_lock("edit-history", timeout_seconds=5) if applying else nullcontext()
    with writing, history.lock("shopping"), meals.MEAL_PLAN_LOCK:
        before = meals.load_meal_plan()
        index = {m["id"]: m for m in before["meals"]}
        if not all(uid in index for uid in ids):
            raise ShoppingPlanError("A meal is no longer available. Refresh the planner.", 409)
        selected = [index[uid] for uid in ids]
        inventory = pantry.load_pantry_inventory()
        stock = deepcopy(inventory)
        cart = history.read("shopping") if action not in ("copy", "cook") else None
        result, draft, after = _prepare(before, selected, action, options, stock, cart)
        if draft == before and after == cart and inventory == stock:
            result.setdefault("blocked", "No changes needed.")
        fingerprint = _digest([owner, journal._owner(), ids, action, options, before, cart, inventory, result, after])
        if not applying:
            return dict(result, ok=True, review_token=signer.dumps(fingerprint))
        try:
            valid = signer.loads(str(body.get("review_token") or ""), max_age=1800) == fingerprint
        except BadSignature:
            valid = False
        if not valid or result.get("blocked"):
            raise ShoppingPlanError("Your selection, cart or inventory changed. Review it again.", 409)
        _commit(before, draft, cart, after, inventory, stock, action, len(ids))
        return dict(ok=True, applied=result.get("applied", ids),
                    list_count=shopping_workspace.current_item_count(after["items"], after["state"]) if after else None)
