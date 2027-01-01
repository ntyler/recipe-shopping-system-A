"""Project saved recipes onto the current shopping list without editing recipe files."""
from copy import deepcopy
from fractions import Fraction
import hashlib
import json
from time import time
import uuid

from . import cookbook_service as books
from . import meal_plan_shopping_service as plans
from . import pantry_balance
from . import recipe_edit_service as editor
from . import recipe_ingredient_service as ingredients
from .recipe_nutrition_basis import serving_count
from . import recipe_preview_history_service as history
from . import recipe_quantity_service as quantities
from . import recipe_url_service as urls
from . import shopping_list_service as shopping
from . import shopping_estimates, shopping_totals, shopping_workspace
from .ingredient_option_service import (
    choice_amount_warning, ingredient_requirements, resolve_prepared_requirements, shopping_item_name,
)
from .recipe_preview_service import RecipePreviewError

key_for = urls.normalize_recipe_url_key


def library_rows(rows):
    # Older "clear current recipes" actions left the saved recipes in their
    # cookbooks. Include those without resurrecting purged, unreferenced files.
    indexed = {key_for(row["url"]): row for row in rows}
    for key, record in books.cookbook_recipe_index()["records_by_key"].items():
        if key not in indexed and editor.load_recipe_output_metadata(record["url"]):
            indexed[key] = dict(url=record["url"], name=record["name"],
                                type=urls.recipe_url_type(record["url"]), quantity=1)
    return list(indexed.values())


def _current(document):
    return next((r for r in document["lists"] if r["id"] == "current"), None)


def _membership(document):
    current = _current(document) or {}
    planned, extras = set(), set()
    for source in current.get("contributions", []):
        if not source.get("recipe_url") or not source.get("items") or source.get("added_by_user"):
            continue
        key = key_for(source["recipe_url"])
        if source.get("recipe_extra"):
            original = current.get("recipe_originals", {}).get(key, {})
            if original.get("meals") and not original.get("direct"):
                planned.add(key)
            else:
                extras.add(key)
        else:
            planned.add(key)
    return planned, {key for key in extras if key not in planned or
                     current.get("recipe_originals", {}).get(key, {}).get("direct")}


def _direct(record, items):
    if not record.get("shopping_active", True):
        return False
    return bool(items.intersection(history._item_keys(record.get("ingredients", []))))


def _stored_keys(items):
    # Stored names are already normalized. Parsing them as recipe text again
    # would strip "(extra)" from separately tracked manual purchases.
    return {ingredients.ingredient_key(item) for item in items if not ingredients.is_section_header(item)}


def status(rows=None, *, items=None):
    records = urls.load_recipe_url_meta()
    items = _stored_keys(shopping.load_items() if items is None else items)
    planned, extras = _membership(plans.load_shopping_plans())
    result = {}
    for row in rows if rows is not None else library_rows(urls.recipe_url_rows()):
        key = key_for(row["url"])
        record = records.get(key, {})
        result[row["url"]] = dict(direct=key in extras or _direct(record, items), planned=key in planned,
                                  uses=record.get("shopping_uses", 0),
                                  quantity=row["quantity"] if "quantity" in row else urls.recipe_url_quantity(row["url"], records))
    return result


def card_membership(records, today):
    """Build the same compact card state for all authorized saved recipes in a batch."""
    from . import recipe_library_plan

    if not records:
        return {}
    carts = status([{"url": link} for link, _ in records.values()])
    plans = recipe_library_plan.membership(carts, today)
    result = {}
    for link, raw in records.values():
        count = serving_count(quantities.recipe_base_servings(raw))
        result[link] = dict(cart=carts[link], meal_plan=plans.get(link),
                            base_serving_count=float(count) if count else None,
                            has_ingredients=bool(raw.get("ingredient_groups") or raw.get("ingredients")))
    return result


def collection_records(user_id, links, *, include_library=False, cookbook_id=None, allowed_keys=None):
    """Resolve canonical, available recipes inside the current workspace and optional collection."""
    requested = {}
    for link in links:
        try:
            requested[link] = key_for(link)
        except ValueError:
            requested[link] = None
    index = books.cookbook_recipe_index()
    catalog = index["records_by_key"]
    if cookbook_id:
        source = books.find_cookbook(index, cookbook_id)
        catalog = {key_for(row["url"]): row for row in source["recipes"]} if source else {}
    current = {key_for(url): url for url in urls.load_recipe_urls()}
    records = {}
    for key in set(requested.values()):
        if not key or (allowed_keys is not None and key not in allowed_keys):
            continue
        record = catalog.get(key)
        if not record and not (include_library and key in current):
            continue
        url = current.get(key) or record["url"]
        raw = editor.load_recipe_output_metadata(url)
        if (not raw or editor.recipe_output_identity_key(raw, fallback_url=url) != key
                or raw.get("owner_user_id") not in (None, "", user_id)
                or raw.get("archived_at") or raw.get("deleted_at")
                or raw.get("needs_ai_recipe") or raw.get("source_type") == "menu_item_stub"
                or raw.get("recipe_status") in ("stub", "pending", "generating", "failed")):
            continue
        records[key] = url, raw
    return requested, records


def verified_collection_records(viewer, links):
    if not links or not all(isinstance(link, str) and link.strip() for link in links):
        raise ValueError("Review the selected recipes again.")
    _, records = collection_records(viewer, links, include_library=True)
    if len(records) != len(links):
        raise ValueError("A selected recipe changed or is unavailable. Review the selection and try again.")
    return records


def collection_membership(user_id, links, today, *, include_library=False, cookbook_id=None, allowed_keys=None,
                          include_inferred=False):
    """Search and Menus can also reference saved library recipes without a cookbook."""
    from .ingredient_option_service import substitution_rows

    if not links:
        return {}
    requested, records = collection_records(user_id, links, include_library=include_library,
                                            cookbook_id=cookbook_id, allowed_keys=allowed_keys)
    states = card_membership(records, today)
    for url, raw in records.values():
        if include_inferred:
            states[url]["ai_inferred"] = bool(raw.get("ai_inferred") or raw.get("source_type") == "menu_item_inferred")
        states[url].update(url=url, has_choices=any(
            substitution_rows(item) for item in raw.get("ingredients") or [] if isinstance(item, dict)))
    # Explicit null distinguishes an unavailable menu item from a failed or partial response.
    return {link: states[records[key][0]] if key in records else None for link, key in requested.items()}


def _reset_options(state, key, rows, inputs, scales):
    """Join changed recipe sources and list overrides at the projected serving count."""
    from .shopping_recipe_reset import change_index

    document = state["document"]
    changes = change_index(rows, inputs, _current(document) or {}, scales,
                           records=state["records"], recipe_key=key).get(key, [])
    options = {c["member"]: dict(c, source=True) for c in changes}
    decisions = document.get("quantity_decisions", {}).get("current", {})
    for row in rows:
        sources = [s for s in inputs.get(id(row), []) if s.get("url") and not s.get("manual")
                   and key_for(s["url"]) == key]
        if not sources:
            continue
        item = row["quantity_id"]
        saved = decisions.get(item, {}).get("primary", {})
        # A whole-list override can go dormant as soon as servings change.
        # A reset must also stop it coming back at the old serving count.
        override = (saved.get("cart_recipe") == key or
                    (not saved.get("cart_recipe") and row.get("calculated") is not None))
        for source in sources:
            member = shopping_totals.identity(source.get("item_key") or row["name"])
            if override and member not in options:
                options[member] = dict(id=shopping_workspace.key("recipe-change", key, member),
                                       member=member, name=row["name"], status="changed",
                                       original=" + ".join(str(s.get("quantity") or "") for s in sources))
            if member in options:
                options[member].update(quantity_id=item, override=override)
    for option in options.values():
        option["original"] = " + ".join(_review_quantity(part, option["name"])
                                        for part in option["original"].split(" + "))
    return list(options.values())


def _purchase_rows(state, *, inputs=None, scales=None):
    # Use the shopping editor's rows in every section. Display-only purchase
    # sums would absorb separate manual extras and lose the editable row ID.
    rows = shopping_totals.current_groups(state["items"], history.load_item_state())
    collect = len(state.get("selected", ())) == 1 and "ingredient_resets" not in state
    if collect and inputs is None:
        inputs, scales = {}, {}
    shopping_workspace.include_current_amounts(rows, projection=state, editing=True, document=state.get("document"),
                                               inputs=inputs, recipe_scales=scales)
    if collect:
        state["ingredient_resets"] = _reset_options(state, next(iter(state["selected"])), rows, inputs, scales)
    shopping_totals.format_additions(rows)
    pantry_balance.reconcile(rows, "current")
    return rows


def _review_quantity(value, name):
    """Use the list's unit abbreviations, keeping counts and free-form amounts intact."""
    text = str(value or "")
    parsed = shopping_totals._parse(text, name)
    if parsed and parsed[1] not in ("", "each"):
        amount, unit = parsed
        text = shopping_totals._format(unit, amount, [unit])
    return shopping_totals._compact(text)


def _review_line(row, selected):
    """Keep the selected recipe's quantities separate from the combined list balance."""
    balance = row["pantry"]
    line = {field: _review_quantity(balance[field], row["name"]) for field in ("need", "have", "buy")}
    line.update(name=row["name"], covered="enough" in balance["filters"], reason=balance["reason"])
    primary = row.get("primary", {})
    if row.get("quantity_version"):
        # Only prefill a known list total, or the sole source. One recipe's
        # contribution must never silently replace a shared shopping total.
        sources = row.get("sources", [])
        suggestion = primary.get("entry") or (primary["display"] if balance["required"] else "")
        if not suggestion and len(sources) == 1:
            source = _review_quantity(sources[0].get("quantity"), row["name"])
            if shopping_totals._parse(source, row["name"]):
                suggestion = source
        line["edit"] = dict(id=row["quantity_id"], version=row["quantity_version"],
                            value=suggestion, shared=len(sources) > 1,
                            confirmed=bool(primary.get("cart_confirmed")))
        if not balance["required"]:
            line["reason"] = primary.get("explanation") or "Enter the total needed for this list."
    else:
        # Read-only rows still have a disclosure in the recipe dialog.
        line["row_id"] = shopping_estimates.quantity_key(row, "current")
    if len(selected) == 1:
        line["sources"] = [
            dict(planned=bool(source.get("plan_ref") or source.get("kind") == "meal_plan"),
                 quantity=_review_quantity(source.get("quantity"), row["name"]))
            for source in row.get("sources", [])
            if source.get("kind") != "manual" and key_for(source.get("url") or "") in selected
        ]
        if any(source.get("kind") == "recipe_extra" and key_for(source["url"]) in selected
               for source in row.get("sources", [])):
            line["cart_only"] = True
    return line


def recipe_details(url):
    """Show this recipe's sources alongside the whole list's reconciled totals."""
    key = key_for(url)
    snapshot = history.load_shopping_state()
    snapshot.update(selected={key}, document=plans.load_shopping_plans())
    # Use the same recipe snapshot as _project, even if Quick Edit changed the draft yield.
    record = snapshot["records"].get(key, {})
    recipe = record.get("shopping_preview_recipe") or quantities.load_saved_recipe_output(url) or {}
    count = serving_count(quantities.recipe_base_servings(recipe))
    lines = [line for row in _purchase_rows(snapshot)
             if (line := _review_line(row, {key}))["sources"]]
    return dict(base_serving_count=float(count) if count else None, lines=lines,
                ingredient_resets=snapshot["ingredient_resets"])


def cart_revision():
    """Check the inputs to the whole-list totals without rebuilding any rows."""
    from . import application_data_service as app_data
    from . import durable_document_runtime_service as durable
    from . import item_state_service, pantry_service, storage_service

    workspace = durable.active_workspace_identity()[0]
    versions = []
    # A second recipe can change the amount to buy for a shared ingredient.
    for path in (shopping.SHOPPING_LIST_FILE, shopping.SHOPPING_LIST_SELECTIONS_FILE,
                 urls.RECIPE_INGREDIENTS_FILE, plans.SHOPPING_PLAN_FILE, item_state_service.ITEM_STATE_FILE,
                 pantry_service.PANTRY_INVENTORY_FILE, storage_service.workspace_data_root() / "shopping_preview_history.json"):
        try:
            info = path.stat()
            versions.append((info.st_mtime_ns, info.st_size, info.st_ino))
        except FileNotFoundError:
            versions.append(None)
    if durable.durable_backend_mode() not in ("json", "shadow"):
        with app_data.existing_application_read_connection() as db:
            if db is not None and db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='durable_documents'").fetchone():
                versions.extend(tuple(row) for row in db.execute("""
                    SELECT domain, document_key, source_sha256 FROM durable_documents
                    WHERE workspace_id = ? AND (
                        (domain = 'shopping' AND document_key IN ('recipe_selections','meal_plan_lists','item_state'))
                        OR (domain = 'recipes' AND document_key = 'ingredients_index')
                        OR (domain = 'pantry' AND document_key = 'inventory'))
                    ORDER BY domain, document_key
                """, (workspace,)))
    return shopping_workspace.key(workspace, versions)


def dialog_snapshot(url, *, live=False):
    # Match review's lock order. Never label old lines with a newer revision.
    with shopping.SHOPPING_LIST_LOCK, urls.url_file_lock, plans.SHOPPING_PLAN_LOCK:
        result = {"cart_revision": cart_revision()} if live else {}
        cart = status([{"url": url}])[url]
        result.update(cart=cart, lines=[])
        if cart["direct"] or cart["planned"]:
            result.update(recipe_details(url))
        if live:
            result["cart_basis"] = shopping_workspace.key(cart, result["lines"], result.get("ingredient_resets"),
                                                         result.get("base_serving_count"))
        return result


def _review_rows(state):
    return [row for row in state.get("purchases", [])
            if state["touched"].intersection(history._item_keys(row.get("members") or [row["name"]]))
            or any(key_for(s.get("url") or "") in state["selected"] for s in row.get("sources", []))]


def _decisions(ids):
    saved = plans.load_shopping_plans().get("quantity_decisions", {}).get("current", {})
    return {item: saved.get(item) for item in ids}


def _confirm_quantities(before, after, rows, edits):
    """Stage normal shopping-list decisions against the reviewed, possibly scaled, recipes."""
    editable = {r["quantity_id"]: r for r in rows if r.get("quantity_version")}
    changes = {}
    for edit in edits:
        item = edit.get("id") if isinstance(edit, dict) else None
        row = editable.get(item) if isinstance(item, str) else None
        if not row or item in changes or row["quantity_version"] != edit.get("version"):
            raise RecipePreviewError("These quantities changed. Reopen the recipe to review them.", 409)
        try:
            primary = shopping_estimates._manual(row, edit.get("entry"))
        except ValueError as exc:
            raise RecipePreviewError(f'{row["name"]} — {exc}') from exc
        primary["cart_confirmed"] = True
        if len(after["selected"]) == 1:
            primary["cart_recipe"] = next(iter(after["selected"]))
        row["primary"] = primary
        changes[item] = dict(basis=row["_basis"], primary=primary)
    before.setdefault("quantity_decisions", {}).update(_decisions(changes))
    after.setdefault("quantity_decisions", {}).update(changes)
    pantry_balance.reconcile(after["purchases"], "current")


def _sync_recipe_edits(plan, key, prior, record, action, old, added, standalone):
    """Keep shopping-only ingredients with their direct batch across cart changes."""
    from .shopping_recipe_servings import _scale_meal

    for source in list(plan.get("contributions", [])):
        if not source.get("recipe_extra") or key_for(source["recipe_url"]) != key:
            continue
        names = [item["name"] for item in source["items"]]
        if action == "remove":
            old.update(_stored_keys(names))
            plan["contributions"].remove(source)
            owned = set(plan.get("owned_item_keys", []))
            standalone.update(_stored_keys(names) - owned)
        else:
            factor = Fraction(str(record["quantity"])) / Fraction(str(prior.get("quantity") or 1))
            if factor != 1:
                _scale_meal(source, factor, not source.get("servings"))
            added.extend(names)
    if action == "remove":
        edits = plan.get("shopping_source_edits", {})
        for uid, edit in list(edits.items()):
            if edit.get("recipe") == key:
                del edits[uid]
        plan.get("recipe_originals", {}).pop(key, None)


def _project(before, selections, *, subset=None, offer_selection=False):
    amount_warning = ""
    library = {key_for(row["url"]): row["url"] for row in library_rows(urls.recipe_url_rows())}
    registered = {key_for(url) for url in before["urls"]}
    after = deepcopy(before)
    after["selected"] = set()
    current = _stored_keys(before["items"])
    planned, extras = _membership(after["document"])
    plan = _current(after["document"]) or {}
    # A pre-existing plain-text line can be a manual item even without a
    # quantity record. Keep that ownership across overlapping recipe additions.
    standalone = current - history._dependencies(before["records"], None, before["items"])
    for record in before["records"].values():
        if record.get("shopping_active"):
            standalone.update(current.intersection(record.get("shopping_keep", [])))
    old, added, changes = set(), [], []
    for selection in selections:
        if not isinstance(selection, dict) or not isinstance(selection.get("url"), str):
            raise RecipePreviewError("Invalid recipe selection.")
        key = key_for(selection["url"])
        url = library.get(key)
        if not url:
            raise RecipePreviewError("A selected recipe is no longer in this library.", 404)
        if key in after["selected"]:
            raise RecipePreviewError("Select each recipe only once.")
        after["selected"].add(key)
        prior = before["records"].get(key, {})
        direct = key in extras or _direct(prior, current)
        action = selection.get("action")
        if action not in ("add", "adjust", "remove", "another"):
            raise RecipePreviewError("Choose a shopping action.")
        if (action == "add") == direct:
            raise RecipePreviewError("Cart membership changed. Reopen the recipe selection.", 409)
        if direct:
            old.update(history._item_keys(prior.get("ingredients", [])))
        scale = urls.normalize_recipe_quantity(selection.get("quantity", 1), default=None)
        if action == "another":
            scale = urls.normalize_recipe_quantity(prior.get("quantity", 1)) + 1
        if scale is None or scale > 1000:
            raise RecipePreviewError("Choose a recipe scale above zero and at most 1000.")
        if action == "remove":
            record = dict(prior, shopping_active=False)
            record.pop("shopping_preview_recipe", None)
            record.pop("shopping_keep", None)
        else:
            snapshot = prior.get("shopping_preview_recipe") if direct else None
            recipe = snapshot or editor.load_recipe_output(url)
            if not recipe:
                raise RecipePreviewError("The saved recipe is unavailable.", 404)
            choices = editor.saved_recipe_shopping_selections(recipe) if not snapshot else {}
            groups = ingredient_requirements(recipe)
            resolved = resolve_prepared_requirements(groups, choices)
            if resolved["selection_needed"]:
                raise RecipePreviewError("Choose ingredient alternatives in Recipe Preview first.")
            amount_warning = choice_amount_warning(
                groups, resolved["selected_options"],
                include=lambda item: subset is None or history._item_keys([shopping_item_name(item)]) & subset,
            )
            if amount_warning and not offer_selection:
                raise RecipePreviewError(amount_warning, 422)
            if subset is not None:
                # Freeze only these resolved components for this shopping instance.
                # Keep the original amounts so pantry reconciliation subtracts stock once.
                items = [item for item in resolved["items"]
                         if history._item_keys([shopping_item_name(item)]) & subset]
                recipe = dict(recipe, ingredients=items, shopping_subset=True)
                choices = {}
                resolved = {"items": items}
            names = ingredients.unique_ingredients([shopping_item_name(i) for i in resolved["items"]])
            if not names:
                raise RecipePreviewError("Add ingredients to this recipe in the editor first.")
            record = (dict(prior) if direct else
                      ingredients.recipe_ingredients_record(url, names, recipe, existing=prior))
            from .shopping_provenance import capture
            record["shopping_source"] = capture(recipe, resolved["items"])
            record["shopping_keep"] = sorted(standalone.intersection(_stored_keys(names)))
            scaled = quantities.calculate_scaled_values_locally(recipe, scale, choices)
            record.update(url=url, shopping_active=True, ingredients=names, quantity=scale,
                          shopping_uses=prior.get("shopping_uses", 0) + int(action in ("add", "another")),
                          scaled_servings=scaled["servings"], scaled_ingredients=scaled["ingredients"],
                          scaling_model=quantities.RECIPE_SCALING_MODEL)
            if subset is not None:
                record["shopping_preview_recipe"] = {
                    field: recipe[field] for field in ("source_url", "recipe_title", "scaling", "servings",
                                                       "ingredients", "shopping_subset") if field in recipe
                }
            elif not snapshot:
                record.pop("shopping_preview_recipe", None)
            if key not in registered:
                after["urls"].append(url)
            excluded = {shopping_totals.identity(e["member"]) for e in plan.get("shopping_source_edits", {}).values()
                        if e.get("recipe") == key and e.get("removed")}
            added.extend(n for n in names if not excluded or shopping_totals.identity(n) not in excluded)
        if direct:
            _sync_recipe_edits(plan, key, prior, record, action, old, added, standalone)
        ingredients.normalize_recipe_fraction_fields(record)
        after["records"][key] = record
        changes.append(dict(url=url, action=action, planned=key in planned, quantity=record.get("quantity"),
                            servings=record.get("scaled_servings"), ingredients=len(record["ingredients"])))
    # After an external cart clear, a shared item must not bring a previously
    # emptied recipe back into the next batch's quantity calculation.
    incoming = _stored_keys(added)
    for key, record in after["records"].items():
        if key in after["selected"] or not record.get("shopping_active", True):
            continue
        prior_keys = _stored_keys(record.get("ingredients", []))
        if prior_keys & incoming and not prior_keys & current:
            record["shopping_active"] = False
            record.pop("shopping_keep", None)
            record.pop("shopping_preview_recipe", None)
    protected = history._dependencies(after["records"], None, before["items"], document=after["document"]) if old else set()
    obsolete = old - protected - standalone
    after["items"] = [name for name in before["items"] if ingredients.is_section_header(name)
                      or ingredients.ingredient_key(name) not in obsolete]
    after["items"].extend(name for name in ingredients.unique_ingredients(added)
                          if ingredients.ingredient_key(name) not in current)
    if obsolete:
        after["items"] = ingredients.remove_empty_sections(after["items"])
    rows = _purchase_rows(after) if added else []
    after.update(purchases=rows, touched=old | incoming)
    summary = dict(changes=changes, added=len(incoming - current),
                   removed=len(obsolete & current), list_count=history._count(after["items"]))
    if offer_selection:
        # Use the combined cart projection, including other recipes, reservations,
        # aliases and manual extras. A missing or overridden source needs review.
        lookup = {member: row for row in rows for member in _stored_keys(row.get("members") or [row["name"]])}
        options = []
        for name in added:
            item_key = ingredients.ingredient_key(name)
            row = lookup.get(item_key, {})
            balance = row.get("pantry", {})
            sourced = any(s.get("url") and key_for(s["url"]) in after["selected"]
                          and not s.get("plan_ref") for s in row.get("sources", []))
            check = not sourced or "check" in balance.get("filters", [])
            options.append(dict(name=name, key=item_key, check=check,
                                enough=not check and "enough" in balance["filters"]))
        summary["options"] = options
        # A subset can exclude the incomplete ingredient. Check it again
        # once the user's selection is known.
        if amount_warning:
            summary["choice_amount_warning"] = amount_warning
    return after, summary


def _ingredient_review(before, selection):
    mode = selection["ingredient_mode"]
    if selection.get("action") != "add" or mode not in ("auto", "missing", "all", "selected"):
        raise RecipePreviewError("Choose ingredients for one new cart addition.")
    after, summary = _project(before, [selection], offer_selection=True)
    options = summary["options"]
    available = {item["key"] for item in options}
    uncertain = any(item["check"] for item in options)
    if mode == "auto":
        mode = "all" if uncertain else "missing"
    if mode == "selected":
        keys = selection.get("selected_items")
        if not isinstance(keys, list) or not all(isinstance(k, str) and k in available for k in keys):
            raise RecipePreviewError("Ingredient choices changed. Reopen the cart to review.", 409)
        selected = set(keys)
    elif mode == "missing":
        # Uncertain quantities must never be silently dropped.
        selected = {item["key"] for item in options if not item["enough"]}
    else:
        selected = available
    if not selected:
        summary = dict(changes=[], lines=[], added=0, removed=0, list_count=history._count(before["items"]))
        after = dict(before, selected=set())
    elif selected != available:
        after, summary = _project(before, [selection], subset=selected)
    elif summary.get("choice_amount_warning"):
        raise RecipePreviewError(summary["choice_amount_warning"], 422)
    summary.update(options=options, ingredient_mode=mode, selected_items=sorted(selected))
    return after, summary


def _reset_ingredients(after, key, requests, rows, inputs, record):
    from .shopping_selection import stage_cart_reset

    options = after["ingredient_resets"]
    full = any(edit["operation"] == "reset" for edit in requests)
    selected = options if full else [option for option in options if any(
        option["id"] == edit.get("change") for edit in requests)]
    if (full and len(requests) != 1) or (not full and len(selected) != len(requests)):
        raise shopping_workspace.Changed("These ingredients changed. Reopen the recipe to review them.")
    decisions = after["document"].get("quantity_decisions", {}).get("current", {})
    for option in selected:
        if option.get("override"):
            decisions.pop(option["quantity_id"], None)
    sources = {c["member"]: c for c in selected if c.get("source")}
    if sources:
        stage_cart_reset(key, rows, inputs, record, after, None if full else sources,
                         [c for c in options if c.get("source")])


def _stage_ingredients(before, after, changes, summary):
    from .shopping_selection import stage_cart_ingredients

    document = after["document"]
    record = _current(document)
    inputs, scales = {}, {}
    rows = _purchase_rows(after, inputs=inputs, scales=scales)
    after["state"] = history.load_item_state()
    key = next(iter(after["selected"]))
    resets = [c for c in changes if isinstance(c, dict) and c.get("operation") in ("reset", "reset_ingredient")]
    names = []
    try:
        if resets:
            _reset_ingredients(after, key, resets, rows, inputs, record)
            changes = [c for c in changes if c not in resets]
            if changes:
                inputs, scales = {}, {}
                rows = _purchase_rows(after, inputs=inputs, scales=scales)
        if changes:
            if record is None:
                record = dict(id="current", name="Current shopping list", contributions=[], checked={})
                document["lists"].append(record)
            names = stage_cart_ingredients(changes, key, rows, inputs, scales, record, document, after)
    except shopping_workspace.Changed as exc:
        raise RecipePreviewError(str(exc), 409) from exc
    except ValueError as exc:
        raise RecipePreviewError(str(exc)) from exc
    # Drop approvals for deleted lines, with the same undo boundary as the cart edit.
    saved = before["document"].get("quantity_decisions", {}).get("current", {})
    removed = saved.keys() - document.get("quantity_decisions", {}).get("current", {}).keys()
    if removed:
        before["quantity_decisions"] = {item: saved[item] for item in removed}
        after["quantity_decisions"] = dict.fromkeys(removed)
    after.update(purchases=_purchase_rows(after), touched=set())
    extra_ids = {shopping_totals.identity(row["name"]): row["quantity_id"] for row in _review_rows(after)
                 if any(s.get("kind") == "recipe_extra" for s in row.get("sources", []))}
    added_ids = [extra_ids.get(shopping_totals.identity(name)) for name in names]
    if not all(added_ids):
        raise RecipePreviewError("Could not link this ingredient to the recipe. Check its name and try again.")
    # Re-adding a previously excluded ingredient replaces its original amount.
    # Link the draft to that exclusion so the dialog can reset both together.
    for option in after.get("ingredient_resets", []):
        if option["status"] == "removed" and option["member"] in extra_ids:
            option["quantity_id"] = extra_ids[option["member"]]
    original, updated = _stored_keys(before["items"]), _stored_keys(after["items"])
    summary.update(added_ingredients=added_ids, list_count=history._count(after["items"]),
                   added=len(updated - original), removed=len(original - updated))


def _snapshot(state, keys):
    snapshot = dict(recipes={key: history._slice(state, key) for key in keys}, items=state["items"])
    if "quantity_decisions" in state:
        snapshot["quantity_decisions"] = state["quantity_decisions"]
    if "cart_plan" in state:
        snapshot["cart_plan"] = state["cart_plan"]
    return snapshot


def review(body, *, commit=False):
    selections = body.get("recipes") if isinstance(body, dict) else None
    if not isinstance(selections, list) or not selections:
        raise RecipePreviewError("Select at least one recipe.")
    edits = body.get("quantity_changes", [])
    ingredient_changes = body.get("ingredient_changes", [])
    if not isinstance(ingredient_changes, list) or (ingredient_changes and
            (len(selections) != 1 or not isinstance(selections[0], dict) or selections[0].get("action") == "remove")):
        raise RecipePreviewError("Edit ingredients for one recipe at a time.")
    if not isinstance(edits, list):
        raise RecipePreviewError("Review the shopping quantities again.")
    with shopping.SHOPPING_LIST_LOCK, urls.url_file_lock, plans.SHOPPING_PLAN_LOCK:
        path, journal = history._journal()
        before = history.load_shopping_state()
        before["document"] = plans.load_shopping_plans()
        if len(selections) == 1 and isinstance(selections[0], dict) and selections[0].get("action") == "quantities":
            url = selections[0].get("url")
            if not (edits or ingredient_changes) or not isinstance(url, str) or not url.strip():
                raise RecipePreviewError("Choose a recipe and confirm a shopping quantity.")
            # A quantity-only edit must not re-add a recipe, rescale it, or
            # create a direct contribution for a meal-plan-only recipe.
            key = key_for(url)
            planned, extras = _membership(before["document"])
            if not key or not (key in planned or key in extras or
                               _direct(before["records"].get(key, {}), _stored_keys(before["items"]))):
                raise RecipePreviewError("This recipe is no longer in the cart.", 409)
            after = deepcopy(before) if ingredient_changes else dict(before)
            after.update(selected={key}, touched=set())
            if not ingredient_changes:
                after["purchases"] = _purchase_rows(after)
            summary = dict(changes=[], added=0, removed=0, list_count=history._count(before["items"]))
        elif any(isinstance(row, dict) and "ingredient_mode" in row for row in selections):
            if len(selections) != 1:
                raise RecipePreviewError("Review ingredient choices for one recipe at a time.")
            after, summary = _ingredient_review(before, selections[0])
            if commit and not summary["selected_items"]:
                raise RecipePreviewError("No ingredients selected. Review your cart again.", 409)
        else:
            after, summary = _project(before, selections)
        if ingredient_changes:
            if not after["selected"]:
                raise RecipePreviewError("Choose ingredients for this recipe first.")
            _stage_ingredients(before, after, ingredient_changes, summary)
        if _current(before["document"]) != _current(after["document"]):
            before["cart_plan"] = _current(before["document"])
            after["cart_plan"] = _current(after["document"])
        rows = _review_rows(after)
        if ingredient_changes and not rows and selections[0]["action"] == "add":
            raise RecipePreviewError("Keep at least one ingredient to add this recipe.")
        if edits:
            _confirm_quantities(before, after, rows, edits)
        selected = after.pop("selected")
        summary["lines"] = [_review_line(row, selected) for row in rows]
        if len(selected) == 1:
            summary["ingredient_resets"] = after.get("ingredient_resets", [])
        keys = sorted(selected | {key for key, record in after["records"].items()
                                  if record != before["records"].get(key)})
        source, target = _snapshot(before, keys), _snapshot(after, keys)
        token = hashlib.sha256(json.dumps([source, target, summary], sort_keys=True).encode()).hexdigest()
        if not commit:
            return dict(ok=True, token=token, **summary)
        if body.get("token") != token:
            raise RecipePreviewError("The list or recipe changed. Review quantities again.", 409)
        if source == target:
            return dict(ok=True, **summary)
        operation = uuid.uuid4().hex
        journal[operation] = dict(batch=keys, expires=time() + history.RECEIPT_LIFETIME, applied=True,
                                  before=source, after=target)
        history._save(before, after, path, dict(list(journal.items())[-history.RECEIPT_LIMIT:]))
        return dict(ok=True, operation_id=operation, **summary)


def reverse_batch(path, journal, entry, undo):
    before = history.load_shopping_state()
    source, target = (entry["after"], entry["before"]) if undo else (entry["before"], entry["after"])
    if "quantity_decisions" in source:
        before["quantity_decisions"] = _decisions(source["quantity_decisions"])
    if "cart_plan" in source:
        before["cart_plan"] = _current(plans.load_shopping_plans())
    current = _snapshot(before, entry["batch"])
    if entry["applied"] != undo and current == target:
        return dict(ok=True, list_count=history._count(before["items"]))
    if current != source or entry["applied"] != undo:
        raise RecipePreviewError("Shopping items changed. Refresh before retrying.", 409)
    after = deepcopy(before)
    if "quantity_decisions" in target:
        after["quantity_decisions"] = target["quantity_decisions"]
    if "cart_plan" in target:
        after["cart_plan"] = target["cart_plan"]
    for key, part in target["recipes"].items():
        if part["record"] is None:
            after["records"].pop(key, None)
        else:
            after["records"][key] = part["record"]
        if part["url"] != source["recipes"][key]["url"]:
            if part["url"]:
                after["urls"].append(part["url"])
            else:
                after["urls"].remove(source["recipes"][key]["url"])
    document = dict(lists=[after["cart_plan"]] if after.get("cart_plan") else []) if "cart_plan" in after else None
    needed = history._dependencies(after["records"], None, before["items"], document=document)
    if (_stored_keys(before["items"]) - _stored_keys(target["items"])) & needed:
        raise RecipePreviewError("Another source now needs these items. Refresh and review the cart.", 409)
    after["items"] = target["items"]
    entry["applied"] = not undo
    history._save(before, after, path, journal)
    return dict(ok=True, list_count=history._count(after["items"]))

