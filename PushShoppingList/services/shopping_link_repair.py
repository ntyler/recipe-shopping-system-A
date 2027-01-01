"""Review unresolved current-list lines using the same snapshot as selection edits."""
from collections import defaultdict
from fractions import Fraction
from uuid import uuid4

from flask import g

from . import history_workspaces as history, recipe_ingredient_service as ingredients
from . import shopping_totals as totals, shopping_workspace as shop
from .recipe_url_service import normalize_recipe_url_key


def _match_keys(name):
    # Only rank suggestions. A purchase mapping is never proof of origin.
    return totals.identity(name), totals.identity(totals.purchase_mapping_for_item(name)["purchase_group"])


def _review(snapshot, targets, relink=None):
    recipes, linked, missing, recovered = {}, defaultdict(list), [], []
    for group in snapshot["groups"]:
        for part in group["parts"]:
            if part.get("missing") or (relink and part.get("detached") and part["origin"] == relink):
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
        # Never assign a combined purchase total to one of its ingredients.
        approved = row["primary"] if row.get("calculated") else {}
        quantity = part["quantity"]
        if approved and len(group["parts"]) == 1:
            quantity = approved.get("entry") or quantity
        prior = next((s["previous_recipes"] for s in row.get("sources", [])
                      if s.get("previous_recipes") and totals.key(s["ingredient"]) == part["member"]), [])
        rows.append(dict(id=part["id"], group=group["key"], name=name, section=group["section"],
                         **({"relink": part["origin"]} if part.get("detached") else {}),
                         previous_recipes=prior,
                         related=related, removed=removed[product],
                         approved=approved.get("display", ""), quantity=quantity))
    planned = {p["url"] for group in snapshot["groups"] for p in group["parts"]
               if p.get("url") and p.get("origin") and not p.get("recipe_extra")}
    return dict(rows_to_review=rows, recovered=recovered, checked_count=len(snapshot["groups"]),
                ingredient_count=snapshot["ingredient_count"], package_count=snapshot["package_count"],
                recipes=[dict(url=url, label=label, planned=url in planned,
                              scale=snapshot["recipe_servings"][url]["scale"])
                         for url, label in sorted(recipes.items(), key=lambda x: x[1].lower())
                         if url in snapshot["recipe_servings"]])


def _check_duplicate(recipe, name):
    from .ingredient_option_service import ingredient_requirements, shopping_item_name

    key = totals.identity(name)
    for requirement in ingredient_requirements(recipe):
        for option in requirement["options"]:
            for item in option["items"]:
                ingredient = item.get("ingredient") or ""
                described = " ".join(filter(None, (item.get("size"), item.get("preparation"), ingredient)))
                names = (ingredient, described, shopping_item_name(item))
                if any(totals.identity(n) == key for n in names if n):
                    raise ValueError(f"The saved recipe already includes {name}. Check that ingredient before adding another.")


def _positive(value):
    from .ingredient_unit_service import normalize_fraction_text
    from .recipe_quantity_service import parse_quantity_fraction

    if isinstance(value, str) and len(value) <= 29:
        text = normalize_fraction_text(value).strip()
        try:
            number = parse_quantity_fraction("0" + text if text.startswith(".") else text)
        except (ValueError, ZeroDivisionError):
            number = None
        if number and 0 < number <= 1000000:
            return number
    raise ValueError("Enter a positive quantity up to 1,000,000.")


def _confirm_link(user, entry, url, quantity):
    """Use the regenerated recipe source when available. Never double its demand."""
    from .shopping_selection import execute as selection

    index = selection(dict(action="selection_index", list="current"), user)
    key = normalize_recipe_url_key(url)
    parts = [p for g in index["groups"] for p in g["parts"] if p.get("url") and not p["manual"]
             and normalize_recipe_url_key(p["url"]) == key
             and totals.identity(p["member"]) == totals.identity(entry["name"])]
    if not parts:
        # A selected subset or frozen meal may not pick up a new library row.
        fresh = selection(dict(action="repair_index", list="current", relink=entry.get("relink")), user)
        current = next((r for r in fresh["rows_to_review"] if r["id"] == entry["id"]), None)
        if not current or current["quantity"] != entry["quantity"]:
            raise shop.Changed("The shopping item changed. Check its link and quantity.")
        choice = dict(action="link", url=url, quantity=quantity)
        selection(dict(action="repair_apply", list="current", version=fresh["version"], relink=entry.get("relink"),
                       choices={entry["id"]: choice}), user)
        return
    if entry.get("relink"):
        # The new saved row already contributes to this cart. Retire only
        # the detached copy, without adding a second shopping requirement.
        change = dict(list="current", version=index["version"], operation="remove", ids=[entry["id"]])
        review = selection(dict(action="selection_review", **change), user)
        selection(dict(action="selection_apply", token=review["token"], **change), user)
        index = selection(dict(action="selection_index", list="current"), user)
    expected = totals._parse(quantity, entry["name"])
    amounts = [totals._parse(p["quantity"], entry["name"]) for p in parts]
    if all(a and a[1] == expected[1] for a in amounts) and sum(a[0] for a in amounts) == expected[0]:
        return
    if len(parts) != 1:
        raise shop.Changed("Check the individual amounts for the planned meals.")
    # A planned serving and the original recipe can have different quantities.
    uid = parts[0]["id"]
    change = dict(list="current", version=index["version"], operation="quantity", ids=[uid],
                  options=dict(mode="individual", values={uid:quantity}, display_units=True))
    review = selection(dict(action="selection_review", **change), user)
    selection(dict(action="selection_apply", token=review["token"], **change), user)


def recipe_link(body, user):
    """Resolve both targets again before appending through the recipe editor."""
    from . import recipe_edit_service as editor
    from .ingredient_unit_service import canonical_unit
    from .recipe_quantity_service import format_fraction
    from .shopping_selection import execute as selection

    if body.get("list") != "current":
        raise ValueError("Choose an item on the current shopping list.")
    review = selection(dict(action="repair_index", list="current", relink=body.get("relink")), user)
    entry = next((r for r in review["rows_to_review"] if r["id"] == body.get("id")), None)
    target = next((r for r in review["recipes"] if r["url"] == body.get("url")), None)
    if not entry or not target or review["version"] != body.get("version"):
        raise shop.Changed("The list changed. Reopen the item to check its recipe.")
    url, name = target["url"], entry["name"]
    recipe = editor.load_recipe_output(url)
    if not recipe:
        raise ValueError("The saved recipe is unavailable. You can still link the shopping item.")
    revision = editor.recipe_edit_revision(recipe)
    if body["action"] == "recipe_link_add" and body.get("revision") != revision:
        raise shop.Changed("The recipe changed. Reopen the item before adding it.")
    _check_duplicate(recipe, name)
    if body["action"] == "recipe_link_preview":
        return dict(revision=revision, name=name, planned=target["planned"], scale=target["scale"])

    requested = _positive(body.get("quantity"))
    unit = body.get("unit")
    record = canonical_unit(unit) if isinstance(unit, str) and 0 < len(unit) <= 30 else None
    if not record:
        raise ValueError("Choose a recognized recipe unit.")
    unit = record["name"]
    quantity = f"{format_fraction(requested)} {unit}"
    if not totals._parse(quantity, name):
        raise ValueError("Choose a measurable unit.")
    base = _positive(body.get("amount")) if target["planned"] else requested / Fraction(str(target["scale"]))
    amount = format_fraction(base)
    if base > 1000000 or len(amount) > 60:
        raise ValueError("Check the original recipe quantity.")
    item = dict(ingredient=name, quantity=amount, base_quantity=amount, recipe_qty=amount,
                unit=unit, base_unit=unit, unit_raw=unit)
    # Release the shopping locks before entering the editor's own write path.
    result = editor.save_editable_recipe_ingredient(url, item, ingredient_ref={"create":True},
        recipe_id=recipe.get("recipe_id"), expected_revision=revision)
    if not result.get("ok"):
        if result.get("status_code") == 409:
            raise shop.Changed(result["message"])
        raise ValueError(result.get("message") or "Could not save the ingredient.")
    response = dict(saved=True, warnings=result.get("warnings", []))
    try:
        _confirm_link(user, entry, url, quantity)
    except Exception:
        from flask import current_app
        current_app.logger.exception("Recipe saved but shopping link could not be confirmed")
        response["link_error"] = "Reopen the list to check the link and shopping quantity."
    return response


def _keep(record, entry, quantity):
    # Use an independent contribution so a future recipe removal cannot remove it.
    uid = uuid4().hex
    item = dict(id=uid, name=entry["name"], section=entry["section"] or "MISC", notes="",
                amount="", unit="", quantity=quantity, standalone=True)
    record["contributions"].append(dict(id=uid, added_by_user=True, recipe_name="Standalone item",
                                        recipe_url="", servings=1, items=[item]))


def execute(body, snapshot, targets, offers, record, doc, before, after):
    from .shopping_selection import _add_ingredient, _apply
    review = _review(snapshot, targets, body.get("relink"))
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
    amounts = {p["id"]: p["quantity"] for p in parts}
    remove, preserve, changed, linked = [], set(), set(), set()
    for uid, choice in choices.items():
        entry = entries[uid]
        action = choice.get("action") if isinstance(choice, dict) else None
        if entry.get("relink") and action != "link":
            raise ValueError("Choose a recipe to link this standalone item.")
        if action == "keep":
            _keep(record, entry, amounts[uid])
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
            quantity = choice.get("quantity", entry["quantity"])
            if quantity == "" and entry["quantity"]:
                raise ValueError("Keep the existing quantity or enter a replacement.")
            _add_ingredient(dict(name=entry["name"], value=quantity),
                            key, snapshot["recipe_servings"][url], matched, targets, record, after,
                            repair_member=entry["name"])
            if entry.get("relink"):
                record["contributions"] = [c for c in record["contributions"] if c["id"] != entry["relink"]]
        else:
            raise ValueError("Choose how to handle each selected item.")
        if action in ("keep", "link"):
            record.get("shopping_source_edits", {}).pop(uid, None)
    if remove:
        _apply(dict(ids=remove, operation="remove"), snapshot, targets, offers, record, doc, after)
        after["items"] = ingredients.remove_empty_sections(after["items"])
    # Keeping an item changes its origin only. Keep an approved total on the
    # group, never copy the entire total into each of its component rows.
    if preserve - changed:
        from .shopping_estimates import decision
        decisions = doc["quantity_decisions"]["current"]
        rows = list(shop.current_rows(after["items"], list(record.get("packages", {}).values()), after["state"]))
        shop.include_current_amounts(rows, document=doc, editing=True)
        for row in rows:
            qid = row.get("quantity_id")
            if qid in preserve - changed:
                decisions[qid] = decision(row, decisions[qid]["primary"])
    after["plans"] = history._project(doc)
    history._save_shopping(before, after)
    g.shopping_selection_label = f"Review recipe links · {len(choices)} item{'s' if len(choices) != 1 else ''}"
    return dict(message=g.shopping_selection_label)
