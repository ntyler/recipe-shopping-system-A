"""Ingredient-level review. Keep profile information out of recipe data and exports."""
import re

from . import food_profiles_service, ingredient_option_service, product_food_checks
from .personal_profiles import Household, EVERYONE


def profile_context():
    household = Household(food_profiles_service.read_document())
    rules = {key: [] for key in product_food_checks.CATEGORIES}
    for rule in household.merged():
        rules[rule["category"]].append(rule)
    label = ("Entire Household" if household.selection == [EVERYONE]
             else household.names(household.selection))
    return household, rules, label


# Legacy profiles store a category and product search terms, with no separate
# purchase scope. Only recognize unambiguous sourcing and certification terms.
# A mixed rule, allergen, free-from claim or nutrient limit stays actionable.
_PURCHASE_ATTRIBUTE = re.compile(
    r"(?:(?:certified |usda )?(?:organic|fair[ -]trade|non[ -]gmo|rainforest alliance)"
    r"|local(?:ly (?:grown|sourced|produced))?|sustainably (?:sourced|grown|caught)"
    r"|free[ -]range|pasture[ -]raised|grass[ -]fed|cage[ -]free|(?:msc|asc) certified)",
    re.IGNORECASE,
)


def _shopping_check(rule, hit):
    if hit["category"] not in ("require", "prefer") or hit["outcome"] not in ("missing", "unknown"):
        return False
    terms = rule.get("terms") or []
    return bool(terms) and all(_PURCHASE_ATTRIBUTE.fullmatch(str(term).strip()) for term in terms)


def inspect_item(item, rules, household=None, *, structured=False):
    # Preserve the existing review of ambiguous ingredient text, including OR choices.
    from PushShoppingList.routes.main_routes import recipe_view_ingredient_food_review
    name = ingredient_option_service.ingredient_name(item)
    text = " ".join(dict.fromkeys(str(value).strip() for value in (
        name, item.get("purchasable_item"), item.get("original_text"), item.get("preparation"),
        item.get("notes")) if value))
    result = product_food_checks.evaluate_product({"ingredients": [text]}, rules)
    issues, checks = [], []
    ordered = (rule for key in product_food_checks.CATEGORIES for rule in rules.get(key, []))
    for hit, rule in zip(result["checks"], ordered):
        outcome = hit["outcome"]
        if outcome in ("no_match", "required"):
            continue
        if household:
            hit["profiles"] = household.names(rule["people"])
            hit["owners"] = {s["owner"]: household.names([s["owner"]]) for s in rule["sources"]}
        if _shopping_check(rule, hit):
            checks.append({**hit, "shopping": True})
        elif outcome == "preferred":
            checks.append(hit)
        else:
            issues.append(hit)
    for label in result["blocked_by"]:
        if not any(issue["label"] == label for issue in issues):
            issues.append(dict(category="avoid", outcome="blocked", label=label))
    review = recipe_view_ingredient_food_review(item)
    if structured and review.get("kind") == "ingredient_choice":
        review = {}
    if review.get("needs_review"):
        issues.append(dict(category="choice", outcome="review",
                           label=review.get("reason") or "Check ingredient wording."))
    status = "conflict" if result["blocked_by"] else "review" if issues else "clear"
    row = dict(name=name, status=status, issues=issues, checks=checks,
               options=[opt["ingredient"] for opt in review.get("options", []) if opt.get("ingredient")])
    if review.get("kind") == "ingredient_choice" and review.get("options"):
        row["choice"] = review
    return row


def summary(recipe, rules, *, include_alternatives=False):
    flagged = []
    alternative_conflicts = 0
    for group in ingredient_option_service.ingredient_requirements(recipe):
        selected = next((o for o in group["options"] if o["is_default"]), group["options"][0])
        for option in group["options"] if include_alternatives else [selected]:
            for item in option["items"]:
                row = inspect_item(item, rules, structured=len(group["options"]) > 1)
                if row["status"] != "clear":
                    flagged.append(row)
                    if option is not selected and row["status"] == "conflict":
                        alternative_conflicts += 1
    labels = [row["name"] + ": " + "; ".join(issue["label"] for issue in row["issues"]) for row in flagged]
    return dict(needs_review=bool(flagged), count=len(flagged),
                conflicts=sum(row["status"] == "conflict" for row in flagged) - alternative_conflicts,
                alternative_conflicts=alternative_conflicts,
                marker="Food rule review: " + "; ".join(labels) if labels else "")


def preview(groups):
    household, rules, label = profile_context()
    return dict(scope=label, has_active_rules=any(rules.values()), groups=[
        {option["id"]: [inspect_item(item, rules, household, structured=group["is_choice"])
                        for item in option["items"]]
         for option in group["options"]} for group in groups])


def ai_names(name):
    from . import recipe_discovery as discovery
    discovery.check_allowance()
    from .food_review_alternative_service import suggest_food_review_alternatives
    response = suggest_food_review_alternatives({"ingredient": name}, ingredient_only=True)
    if not response.get("ok"):
        raise discovery.DiscoveryError("AI suggestions are unavailable. Try again or edit manually.")
    return response["alternatives"]


def check_components(items):
    household, rules, scope = profile_context()
    return dict(scope=scope, rows=[inspect_item(item, rules, household, structured=True) for item in items])


def review_choices(choice, item, rules, household):
    """Resolve each candidate by its own name, never by the combined row's master ID."""
    from . import recipe_edit_service as editor
    options = choice["options"]
    lookup = editor.recipe_edit_ingredient_master_lookup(options)
    for option in options:
        option["preparation"] = option["preparation"] or item.get("preparation", "")
        option["notes"] = item.get("notes", "")
        assessment = inspect_item(option, rules, household, structured=True)
        master = editor.recipe_edit_master_record_for_ingredient(option, lookup)
        if master and not master.get("multiple_matches"):
            option["ingredient_id"] = master.get("ingredient_id") or master.get("id")
            option["ingredient_image_url"] = master.get("image_url") or ""
            option["store_section"] = master.get("store_section") or ""
        option["assessment"] = assessment


def suggestions(item, *, ai=False, choices=(), structured=False):
    from . import recipe_discovery as discovery
    from .discovery_matches import SWAPS
    household, rules, scope = profile_context()
    row = inspect_item(item, rules, household, structured=structured)
    name = row["name"]
    if not name or len(name) > 180:
        raise ValueError("Enter a short ingredient name.")
    if row.get("choice"):
        review_choices(row["choice"], item, rules, household)
    candidates = [] if row.get("choice") else [
        (option, "Recipe choice") for option in (*row["options"], *choices)]
    # A purchasing reminder alone is no reason to replace the ingredient.
    shopping_only = row["status"] == "clear" and any(c.get("shopping") for c in row["checks"])
    if not shopping_only:
        candidates.extend((option, "Suggested swap") for option in SWAPS.get(name.casefold(), ()))
    message = ""
    if ai:
        try:
            names = ai_names(name)
            if isinstance(names, list):
                candidates.extend((n, "AI suggestion") for n in names[:5] if isinstance(n, (str, dict)))
        except discovery.DiscoveryError as exc:
            message = str(exc)
        except Exception:
            message = "AI suggestions are unavailable. You can still edit the ingredient manually."
    seen = {name.casefold()}
    if row.get("choice"):
        seen.update(n.casefold() for n in row["options"])
    options = []
    for candidate, source in candidates:
        detail = candidate if isinstance(candidate, dict) else {}
        candidate = " ".join(str(detail.get("ingredient", "") if detail else candidate).split())
        if (not candidate or len(candidate) > 100 or candidate.casefold() in seen
                or any(token in candidate.casefold() for token in ("<", ">", "://", "guaranteed", "allergy safe"))):
            continue
        seen.add(candidate.casefold())
        proposed = inspect_item({"ingredient": candidate, "preparation": item.get("preparation"),
                                 "notes": item.get("notes")}, rules, household)
        if proposed["status"] == "conflict":
            continue
        verify = proposed["issues"] + [c for c in proposed["checks"] if c["outcome"] != "preferred"]
        options.append(dict(name=candidate, source=source, verify=[c["label"] for c in verify],
                            reason=detail.get("reason", ""), adjustment=detail.get("adjustment", "")))
    if ai and not message and not any(opt["source"] == "AI suggestion" for opt in options):
        message = "AI found no additional alternatives that passed the rule checks. Edit manually or try again."
    options.sort(key=lambda opt: bool(opt["verify"]))
    return dict(scope=scope, row=row, alternatives=options, message=message)
