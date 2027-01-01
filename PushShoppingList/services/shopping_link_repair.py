"""Review unresolved current-list lines using the same snapshot as selection edits."""
from collections import defaultdict
from uuid import uuid4

from flask import g

from . import history_workspaces as history, recipe_ingredient_service as ingredients
from . import shopping_totals as totals, shopping_workspace as shop
from .recipe_url_service import normalize_recipe_url_key


def _match_keys(name):
    # Only rank suggestions. A purchase mapping is never proof of origin.
    return totals.identity(name), totals.identity(totals.purchase_mapping_for_item(name)["purchase_group"])


def _review(snapshot, targets):
    recipes, linked, missing, recovered = {}, defaultdict(list), [], []
    for group in snapshot["groups"]:
        for part in group["parts"]:
            if part.get("missing"):
                missing.append((group, part))
            if not part["manual"] and part.get("url"):
                label = part["label"].removeprefix("Meal plan: ")
                recipes[part["url"]] = label
                linked[part["member"]].append(dict(url=part["url"], label=label,
                                                    name=group["name"], quantity=part["quantity"]))
                if part.get("recovered"):
                    recovered.append(dict(name=group["name"], recipe=label, quantity=part["quantity"]))

    removed = defaultdict(list)
    if missing:
        for recipe in ingredients.load_recipe_ingredients().values():
            # A library-only recipe is not evidence that it was ever in the cart.
            if recipe.get("shopping_active") is False and recipe.get("shopping_uses"):
                for name in recipe.get("ingredients", []):
                    removed[totals.identity(name)].append(recipe.get("name") or "Removed recipe")

    candidates = [(*_match_keys(other), entries) for other, entries in linked.items()]
    rows = []
    for group, part in missing:
        row = targets[part["id"]]
        name = next((n for n in row.get("members", []) if totals.key(n) == part["member"]), row["name"])
        product, purchase = _match_keys(name)
        related = [entry for other, group_key, entries in candidates
                   if group_key == purchase or product == other or product.endswith(" " + other)
                   or other.endswith(" " + product) for entry in entries]
        rows.append(dict(id=part["id"], group=group["key"], name=name, section=group["section"],
                         related=related, removed=removed[product],
                         approved=row["primary"]["display"] if row.get("calculated") else ""))
    return dict(rows_to_review=rows, recovered=recovered, checked_count=len(snapshot["groups"]),
                recipes=[dict(url=url, label=label) for url, label in sorted(recipes.items(), key=lambda x: x[1].lower())])


def _keep(record, entry):
    # Use an independent contribution so a future recipe removal cannot remove it.
    uid = uuid4().hex
    item = dict(id=uid, name=entry["name"], section=entry["section"] or "MISC", notes="",
                amount="", unit="", quantity="", standalone=True)
    record["contributions"].append(dict(id=uid, added_by_user=True, recipe_name="Standalone item",
                                        recipe_url="", servings=1, items=[item]))


def execute(body, snapshot, targets, offers, record, doc, before, after):
    from .shopping_selection import _add_ingredient, _apply
    review = _review(snapshot, targets)
    version = shop.key(snapshot["version"], snapshot["recipe_servings"], review)
    if body["action"] == "repair_index":
        return dict(review, version=version)
    if version != body.get("version"):
        raise shop.Changed("Your list changed. Reopen the review to check the latest recipe links.")
    choices = body.get("choices")
    entries = {entry["id"]: entry for entry in review["rows_to_review"]}
    if not isinstance(choices, dict) or not choices or not choices.keys() <= entries.keys():
        raise ValueError("Choose items that still need review.")
    if record not in doc["lists"]:
        doc["lists"].append(record)
    parts = [p for group in snapshot["groups"] for p in group["parts"]]
    remove, preserve, changed, linked = [], set(), set(), set()
    for uid, choice in choices.items():
        entry = entries[uid]
        action = choice.get("action") if isinstance(choice, dict) else None
        if action == "keep":
            _keep(record, entry)
            if entry["approved"]:
                preserve.add(targets[uid]["quantity_id"])
        elif action == "remove":
            remove.append(uid)
            changed.add(targets[uid]["quantity_id"])
        elif action == "link":
            url = choice.get("url")
            if not isinstance(url, str) or url not in snapshot["recipe_servings"]:
                raise ValueError("Choose a recipe on this shopping list.")
            matched = [p for p in parts if p.get("url") == url and not p["manual"]]
            if not matched:
                raise shop.Changed("This recipe is no longer in your cart.")
            key = normalize_recipe_url_key(url)
            target = (key, totals.identity(entry["name"]))
            if target in linked:
                raise ValueError("Link only one spelling of the same ingredient to each recipe.")
            linked.add(target)
            changed.add(targets[uid]["quantity_id"])
            _add_ingredient(dict(name=entry["name"], value=choice.get("quantity")),
                            key, snapshot["recipe_servings"][url], matched, targets, record, after,
                            repair_member=entry["name"])
        else:
            raise ValueError("Choose how to handle each selected item.")
    if remove:
        _apply(dict(ids=remove, operation="remove"), snapshot, targets, offers, record, doc, after)
        after["items"] = ingredients.remove_empty_sections(after["items"])
    # Keeping an item changes its origin only. Keep an approved total on the
    # group, never copy the entire total into each of its component rows.
    if preserve - changed:
        rows = list(shop.current_rows(after["items"], list(record.get("packages", {}).values()), after["state"]))
        shop.include_current_amounts(rows, document=doc, editing=True)
        for row in rows:
            qid = row.get("quantity_id")
            if qid in preserve - changed:
                doc["quantity_decisions"]["current"][qid]["basis"] = row["_basis"]
    after["plans"] = history._project(doc)
    history._save_shopping(before, after)
    g.shopping_selection_label = f"Review recipe links · {len(choices)} item{'s' if len(choices) != 1 else ''}"
    return dict(message=g.shopping_selection_label)
