"""Release one shopping contribution, either to keep separately or to move."""
from contextlib import nullcontext
from copy import deepcopy
from uuid import uuid4

from . import history_workspaces as history, recipe_edit_service as editor
from . import shopping_selection as selection, shopping_totals as totals, shopping_workspace as shop
from .file_lock_service import workspace_write_lock
from .ingredient_option_service import grouped_substitution_rows
from .recipe_url_service import normalize_recipe_url_key
from .shopping_recipe_correction import _locations


def _resolve(body, snapshot, bindings):
    matches = []
    for group in snapshot["groups"]:
        if group["key"] != body.get("ingredient"):
            continue
        for p in group["parts"]:
            if p["manual"] or not p.get("url") or p["url"] != body.get("url"):
                continue
            raw = bindings[p["id"]]
            if body.get("plan") and p.get("origin") != body["plan"]:
                continue
            kind = "recipe_extra" if p.get("recipe_extra") else "meal_plan" if p.get("origin") else ""
            if kind != body.get("kind", "") or raw.get("editor") != body.get("editor"):
                continue
            if totals.key(raw.get("ingredient") or p["member"]) != totals.key(body.get("member") or ""):
                continue
            matches.append(p)
    if len(matches) > 1:
        matches = [p for p in matches if p["quantity"] == body.get("quantity")]
    if len(matches) != 1:
        raise shop.Changed("The recipe contribution could not be identified. Reopen the shopping list.")
    return matches[0]


def _recipe_review(url, source, name):
    recipe = editor.load_recipe_output(url)
    if not recipe:
        return dict(reason="The saved recipe is unavailable.")
    rows = recipe.get("ingredients") or []
    if len(rows) < 2:
        return dict(reason="A saved recipe needs at least one ingredient.")
    options = []
    for item in _locations(recipe, dict(source, ingredient=source.get("ingredient") or name)):
        parent = rows[item["parent"]]
        # An option or a component is not permission to delete a whole group.
        if not isinstance(parent, dict) or grouped_substitution_rows(parent, item["parent"]):
            continue
        options.append(item)
    if not options:
        return dict(reason="No separate saved ingredient matches this shopping entry.")
    return dict(revision=editor.recipe_edit_revision(recipe), options=options)


def _release(record, part, name, snapshot, *, deleting):
    source, item = selection._source(record, part)
    if source:
        source["items"].remove(item)
        if not source["items"]:
            record["contributions"].remove(source)
    if record["id"] == "current":
        edits = record.setdefault("shopping_source_edits", {})
        key = normalize_recipe_url_key(part["url"])
        edits.pop(part["id"], None)
        # A removed meal or shopping-only override can uncover a direct
        # recipe amount. Keep that baseline from counting the item twice.
        other_direct = any(p["id"] != part["id"] and not p.get("origin") and p.get("url")
                           and normalize_recipe_url_key(p["url"]) == key
                           and totals.identity(p["member"]) == totals.identity(part["member"])
                           for g in snapshot["groups"] for p in g["parts"])
        if not other_direct:
            edits[selection._excluded_item(key, part["member"])] = dict(
                removed=True, recipe=key, member=part["member"], name=name)
        elif not source and not deleting:
            edits[part["id"]] = dict(removed=True, member=part["member"])
    return item


def _detach(record, part, name, row, item):
    uid = uuid4().hex
    quantity = part["quantity"]
    pair = totals._parse(quantity, name)
    independent = dict(id=part["item"] or uid, name=name, section=(item or {}).get("section") or row.get("section") or "MISC",
                       quantity=quantity, amount=totals.format_fraction(pair[0]) if pair else "",
                       unit=(pair[1] or "each") if pair else "", notes=(item or {}).get("notes", ""),
                       standalone=True, detached=True)
    if item and item.get("quantity_parts") and not pair:
        independent["quantity_parts"] = deepcopy(item["quantity_parts"])
    if not quantity or (item and item.get("amount_unspecified")):
        independent["amount_unspecified"] = True
    record["contributions"].append(dict(id=uid, recipe_name="Standalone item", recipe_url="", servings=1,
                                        added_by_user=True, items=[independent]))
    checks = record.get("source_checks", {})
    if part["id"] in checks:
        checks[shop.key("contribution", uid, independent["id"])] = checks.pop(part["id"])


def execute(body, user):
    list_id = body.get("list")
    if not isinstance(list_id, str):
        raise ValueError("Choose a shopping list.")
    moving = body.get("operation") == "move"
    if not moving and (body.get("operation") or body.get("destination") or body.get("update_recipes")):
        raise ValueError("Choose whether to unlink the item or move it to another recipe.")
    applying = body["action"] == "recipe_unlink"
    deleting = applying and body.get("update_recipes" if moving else "remove_recipe_ingredient") is True
    # Reuse the exact before/after snapshots for list history. A shopping
    # undo must never imply that it will restore a deleted recipe row.
    guard = nullcontext()
    if applying:
        guard = editor._RECIPE_OUTPUT_WRITE_LOCK if deleting else workspace_write_lock("edit-history", timeout_seconds=5)
    with guard, history.lock("shopping"):
        # A failed recipe write must restore the exact list document, even
        # if this older list has never had a quantity_decisions map.
        before = history.read_shopping()
        after = deepcopy(before)
        doc = history._unproject(after["plans"])
        record = next((r for r in doc["lists"] if r["id"] == list_id), None)
        if not record:
            if list_id != "current":
                raise shop.Changed("Reopen your shopping list.")
            record = dict(id="current", name="Current shopping list", contributions=[], checked={})
            doc["lists"].append(record)
        bindings = {}
        snapshot, targets, _ = selection._snapshot(list_id, record, before, user, bindings=bindings)
        part = _resolve(body, snapshot, bindings)
        raw, row = bindings[part["id"]], targets[part["id"]]
        name = next((n for n in row.get("members", []) if totals.key(n) == part["member"]), row["name"])
        if part["origin"]:
            name = selection._source(record, part)[1]["name"]
        url = part["url"]
        token = shop.key(snapshot["version"], part["id"], raw.get("editor"), raw.get("ingredient"))
        if moving:
            from . import shopping_move as move
            destinations = move.destinations(snapshot, part, name)
            token = shop.key(token, destinations)
        if not applying and not (moving and body.get("destination")):
            return dict(token=token, name=name, label=part["label"].removeprefix("Meal plan: "),
                        quantity=part["quantity"], recipe=_recipe_review(url, raw, name),
                        **({"destinations": destinations} if moving else {}))
        if body.get("token") != token:
            raise shop.Changed("The list changed. Reopen the item to review the current amount.")
        if moving:
            target = next((d for d in destinations if d["url"] == body.get("destination")), None)
            if not target or target["duplicate"]:
                raise ValueError("Choose another recipe on this list that does not already include this item.")
        if deleting or not applying:
            review = _recipe_review(url, raw, name)
            matches = [r for r in review.get("options", []) if r["ref"] == body.get("ref")]
            if len(matches) != 1 or review["revision"] != body.get("recipe_revision"):
                raise shop.Changed("The saved recipe changed. Reopen the item to review it.")
            if moving:
                change = move.prepare(part, name, target, matches[0], review["revision"])
                if not applying:
                    return change["preview"]
                if body.get("confirmation") != change["preview"]["confirmation"]:
                    raise shop.Changed("A recipe changed. Reopen the item to review both recipes.")
                move.protect_meals(record, snapshot, url, target["url"])
        item = _release(record, part, name, snapshot, deleting=deleting)
        if moving:
            move.attach(record, part, name, row, item, target)
        else:
            _detach(record, part, name, row, item)
        if row.get("calculated"):
            # Ownership changed, but the approved shopping total did not.
            # Keep that decision on its row, never on an individual source.
            from .shopping_estimates import _rows, decision
            qid = row["quantity_id"]
            updated = _rows(list_id, doc, only=qid).get(qid)
            if updated:
                decisions = doc["quantity_decisions"][list_id]
                decisions[qid] = decision(updated, decisions[qid]["primary"])
        after["plans"] = history._project(doc)
        history._save_shopping(before, after)
        warnings = []
        if deleting:
            try:
                if moving:
                    warnings = move.save_both(change)
                else:
                    warnings = editor.remove_editable_recipe_ingredient(
                        url, matches[0]["parent"], expected_revision=review["revision"])
            except Exception:
                history._save_shopping(after, before)
                raise
        else:
            action = "Move ingredient between recipes" if moving else "Unlink ingredient from recipe"
            history.capture("shopping", action, before, after, {})
        if moving:
            if deleting and list_id == "current" and not target["planned"]:
                try:
                    move.use_saved_amount(part, target, row, name)
                except Exception:
                    editor.LOGGER.exception("Kept the transferred shopping amount after updating both recipes")
                    warnings.append("The shopping list kept its own copy of the amount.")
            return dict(saved=True, warnings=warnings,
                        message=f"Moved {name} to {target['label']}." +
                        (" Both saved recipes updated." if deleting else " Only this list changed."))
        return dict(saved=True, warnings=warnings,
                    message="Item unlinked and removed from the saved recipe." if deleting else "Item unlinked. Kept on this list.")
