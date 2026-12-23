"""Ingredient-level review. Keep profile information out of recipe data and exports."""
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


def inspect_item(item, rules, household=None):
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
        # Purchasing requirements (e.g. organic) need label evidence. Keep these
        # visible in the editor without treating every generic name as a conflict.
        if outcome in ("missing", "preferred") or (outcome == "unknown" and hit["category"] in ("prefer", "require")):
            checks.append(hit)
        else:
            issues.append(hit)
    for label in result["blocked_by"]:
        if not any(issue["label"] == label for issue in issues):
            issues.append(dict(category="avoid", outcome="blocked", label=label))
    review = recipe_view_ingredient_food_review(item)
    if review.get("needs_review"):
        issues.append(dict(category="choice", outcome="review",
                           label=review.get("reason") or "Check ingredient wording."))
    status = "conflict" if result["blocked_by"] else "review" if issues else "clear"
    return dict(name=name, status=status, issues=issues, checks=checks,
                options=[opt["ingredient"] for opt in review.get("options", []) if opt.get("ingredient")])


def summary(recipe, rules):
    flagged = []
    for group in ingredient_option_service.ingredient_requirements(recipe):
        option = next((o for o in group["options"] if o["is_default"]), group["options"][0])
        for item in option["items"]:
            row = inspect_item(item, rules)
            if row["status"] != "clear":
                flagged.append(row)
    labels = [row["name"] + ": " + "; ".join(issue["label"] for issue in row["issues"]) for row in flagged]
    return dict(needs_review=bool(flagged), count=len(flagged),
                conflicts=sum(row["status"] == "conflict" for row in flagged),
                marker="Food rule review: " + "; ".join(labels) if labels else "")


def preview(groups):
    household, rules, label = profile_context()
    return dict(scope=label, groups=[
        {option["id"]: [inspect_item(item, rules, household) for item in option["items"]]
         for option in group["options"]} for group in groups])


def ai_names(name):
    from . import recipe_discovery as discovery
    discovery.check_allowance()
    from .food_review_alternative_service import suggest_food_review_alternatives
    response = suggest_food_review_alternatives({"ingredient": name}, ingredient_only=True)
    if not response.get("ok"):
        raise discovery.DiscoveryError("AI suggestions are unavailable. Try again or edit manually.")
    return [option["ingredient"] for option in response["alternatives"]]


def suggestions(item, *, ai=False, choices=()):
    from . import recipe_discovery as discovery
    from .discovery_matches import SWAPS
    household, rules, scope = profile_context()
    row = inspect_item(item, rules, household)
    name = row["name"]
    if not name or len(name) > 180:
        raise ValueError("Enter a short ingredient name.")
    candidates = [(option, "Recipe choice") for option in (*row["options"], *choices)]
    candidates.extend((option, "Suggested swap") for option in SWAPS.get(name.casefold(), ()))
    message = ""
    if ai:
        try:
            names = ai_names(name)
            if isinstance(names, list):
                candidates.extend((n, "AI suggestion") for n in names[:5] if isinstance(n, str))
        except discovery.DiscoveryError as exc:
            message = str(exc)
        except Exception:
            message = "AI suggestions are unavailable. You can still edit the ingredient manually."
    seen = {name.casefold()}
    options = []
    for candidate, source in candidates:
        candidate = " ".join(candidate.split())
        if (not candidate or len(candidate) > 100 or candidate.casefold() in seen
                or any(token in candidate.casefold() for token in ("<", ">", "://", "guaranteed", "allergy safe"))):
            continue
        seen.add(candidate.casefold())
        proposed = inspect_item({"ingredient": candidate, "preparation": item.get("preparation"),
                                 "notes": item.get("notes")}, rules, household)
        if proposed["status"] == "conflict":
            continue
        verify = proposed["issues"] + [c for c in proposed["checks"] if c["outcome"] != "preferred"]
        options.append(dict(name=candidate, source=source, verify=[c["label"] for c in verify]))
    if ai and not message and not any(opt["source"] == "AI suggestion" for opt in options):
        message = "AI found no additional alternatives that passed the rule checks. Edit manually or try again."
    options.sort(key=lambda opt: bool(opt["verify"]))
    return dict(scope=scope, row=row, alternatives=options, message=message)
