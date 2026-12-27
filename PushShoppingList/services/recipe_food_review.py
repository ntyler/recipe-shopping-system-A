"""Ingredient-level review. Keep profile information out of recipe data and exports."""
import re

from . import food_profiles_service, ingredient_option_service, ingredient_relationships, product_food_checks
from .personal_profiles import Household, EVERYONE
from . import ingredient_assessments, food_answers, rule_analysis


def profile_context(*, by_record=False):
    household = Household(food_profiles_service.read_document(), include_counts=False)
    rules = {key: [] for key in product_food_checks.CATEGORIES}
    for rule in household.merged(by_record=by_record):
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


def inspect_item(item, rules, household=None, *, structured=False, include_rule_terms=False, evaluation=None):
    # Preserve the existing review of ambiguous ingredient text, including OR choices.
    from PushShoppingList.routes.main_routes import recipe_view_ingredient_food_review
    name = ingredient_option_service.ingredient_name(item)
    result = evaluation or product_food_checks.evaluate_product({"ingredients": [item]}, rules)
    issues, checks = [], []
    ordered = (rule for key in product_food_checks.CATEGORIES for rule in rules.get(key, []))
    for check, rule in zip(result["checks"], ordered):
        hit = check.copy()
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
            if include_rule_terms:
                # The question dialog needs the exact rule, even when labels coincide.
                hit["terms"] = rule["terms"]
            issues.append(hit)
    # An incompatible set of rules prevents product eligibility, but says
    # nothing about the contents of this particular ingredient.
    conflicts = product_food_checks.configuration_conflicts(rules, household)
    review = recipe_view_ingredient_food_review(item)
    if structured and review.get("kind") == "ingredient_choice":
        review = {}
    if review.get("needs_review"):
        issues.append(dict(category="choice", outcome="review",
                           label=review.get("reason") or "Check ingredient wording."))
    issues.sort(key=lambda hit: (hit.get("outcome") != "blocked", bool(hit.get("generic")),
                                -ingredient_relationships.RANK.get(hit.get("state"), 0),
                                hit["label"].casefold()))
    status = "conflict" if any(i["outcome"] == "blocked" for i in issues) else "review" if issues else "clear"
    state = "no_identified_conflict"
    if status == "conflict":
        state = "confirmed_conflict"
    elif issues:
        state = next((s for s in ("cross_contact", "potential_conflict")
                      if any(issue.get("state") == s for issue in issues)), "unknown")
    elif result["checks"] and all(c.get("state") == "verified_compatible" for c in result["checks"]):
        state = "verified_compatible"
    row = dict(name=name, status=status, state=state, issues=issues, checks=checks, configuration_conflicts=conflicts,
               options=[opt["ingredient"] for opt in review.get("options", []) if opt.get("ingredient")])
    if food_answers.history(item):
        row["has_answers"] = True
    if review.get("kind") == "ingredient_choice" and review.get("options"):
        row["choice"] = review
    return row


def _component_review(item, rules, household, structured, evaluation=None):
    # Only the interactive preview supplies a household. Library summaries
    # and saved recipes do not need the question dialog's presentation data.
    row = inspect_item(item, rules, household, structured=structured, include_rule_terms=household is not None,
                       evaluation=evaluation)
    if household is not None and row["issues"]:
        from .food_questions import concerns_for
        row["concerns"] = concerns_for(food_answers.identity(item), row, set(), preview=True)
        for issue in row["issues"]:
            issue.pop("terms", None)
    return row


def _nested_alternatives(item, rules, household, path, depth=0):
    if depth >= 24:
        return
    for selected, label, child in ingredient_relationships.child_groups(item):
        if isinstance(child, str):
            child = {"ingredient": child}
        if not isinstance(child, dict):
            continue
        child_path = [*path, label, ingredient_option_service.ingredient_name(child)]
        if not selected:
            row = _component_review(child, rules, household, structured=True)
            if row["status"] != "clear":
                yield dict(row, location=" → ".join(filter(None, child_path)),
                           question_item={k: v for k, v in child.items() if k in (
                               "ingredient", "name", "ingredient_id", "master_ingredient_id", "original_text",
                               "preparation", "purchasable_item", *ingredient_relationships.EVIDENCE_FIELDS)})
        yield from _nested_alternatives(child, rules, household, child_path, depth + 1)


def _component(item, group, option, rules, household=None, *, alternatives=True, evaluation=None):
    choice = len(group["options"]) > 1
    row = _component_review(item, rules, household, structured=choice, evaluation=evaluation)
    path = [group.get("requirement_label") or group.get("source_text"), option.get("label")] if choice else []
    path.append(row["name"])
    row["location"] = " → ".join(filter(None, path))
    if alternatives:
        row["nested_alternatives"] = list(_nested_alternatives(item, rules, household, path))
    return row


def summary(recipe, rules, *, include_alternatives=False):
    with food_answers.for_recipe(recipe):
        return _summary(recipe, rules, include_alternatives=include_alternatives)


def _summary(recipe, rules, *, include_alternatives):
    flagged = []
    alternative_conflicts = 0
    data = recipe if isinstance(recipe, dict) else {}
    selections = ingredient_option_service.normalize_selection_map(data.get("ingredient_option_selections"))
    groups = ingredient_option_service.ingredient_requirements(recipe)
    if "ingredients" not in data and data.get("ingredient_groups"):
        groups = data["ingredient_groups"]
    for group in groups:
        selected = ingredient_option_service.selected_option(group, selections.get(group.get("id")))
        for option in group["options"] if include_alternatives else [selected]:
            for item in option["items"]:
                row = _component(item, group, option, rules, alternatives=include_alternatives)
                for nested in row.get("nested_alternatives", ()):
                    flagged.append(nested)
                    alternative_conflicts += nested["status"] == "conflict"
                if row["status"] != "clear":
                    flagged.append(row)
                    if option is not selected and row["status"] == "conflict":
                        alternative_conflicts += 1
    labels = [row["name"] + ": " + "; ".join(dict.fromkeys(
        "Verify composition" if issue.get("generic") else issue["label"] for issue in row["issues"])) for row in flagged]
    conflicts = product_food_checks.configuration_conflicts(rules)
    labels.extend("Rule conflict · " + conflict for conflict in conflicts)
    return dict(needs_review=bool(flagged or conflicts), count=len(flagged), configuration_conflicts=conflicts,
                conflicts=sum(row["status"] == "conflict" for row in flagged) - alternative_conflicts,
                alternative_conflicts=alternative_conflicts,
                marker="Food rule review: " + "; ".join(labels) if labels else "")


def preview(groups, context="", *, url="", product_session=None, profiles=None, package_items=None):
    with rule_analysis.using(context):
        profiles = profiles or profile_context(by_record=True)
        if product_session:
            package_items = {}
        result = _preview(groups, url, profiles, package_items)
        if product_session and result.get("assessment"):
            from . import package_reviews
            package_reviews.project(result, package_items, url, product_session, profiles)
        return result


def _preview(groups, url="", profiles=None, package_items=None):
    household, rules, label = profiles or profile_context(by_record=True)
    assessment = ingredient_assessments.report(groups, rules)
    # The report and the inline decorations describe the same projection. Reuse each
    # comparison only within this request, including source-specific user answers.
    evaluations = {}
    if assessment:
        assessment["matrix"] = dict(rule_analysis.matrix(
            groups, rules, household, evaluations, recipe_id=food_answers.fingerprint(url),
            package_items=package_items), scope=label)
    return dict(scope=label, profile_key=food_answers.fingerprint(household.selection),
                configuration_conflicts=product_food_checks.configuration_conflicts(rules, household),
                has_active_rules=any(rules.values()), assessment=assessment, groups=[
        {option["id"]: [_component(item, group, option, rules, household, evaluation=evaluations.get(id(item)))
                        for item in option["items"]]
         for option in group["options"]} for group in groups])


def ai_names(name):
    from . import recipe_discovery as discovery
    discovery.check_allowance()
    from .food_review_alternative_service import suggest_food_review_alternatives
    if not rule_analysis.permitted(name):
        raise discovery.DiscoveryError("Use a short food name without private information.")
    response = suggest_food_review_alternatives({"ingredient": name}, ingredient_only=True)
    if not response.get("ok"):
        raise discovery.DiscoveryError("AI suggestions are unavailable. Try again or edit manually.")
    return response["alternatives"]


def check_components(items):
    household, rules, scope = profile_context()
    return dict(scope=scope, assessment=ingredient_assessments.report(items, rules),
                configuration_conflicts=product_food_checks.configuration_conflicts(rules, household),
                rows=[inspect_item(item, rules, household, structured=True) for item in items])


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
            with rule_analysis.swap_details(item):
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
                                 "purchasable_item": detail.get("purchasable_item"),
                                 **discovery.suggested_composition(detail)}, rules, household)
        if proposed["status"] == "conflict":
            continue
        verify = proposed["issues"] + [c for c in proposed["checks"] if c["outcome"] != "preferred"]
        options.append(dict(name=candidate, source=source, verify=list(dict.fromkeys(
                                "Check composition" if c.get("generic") else c["label"] for c in verify)),
                            reason=detail.get("reason", ""), adjustment=detail.get("adjustment", "")))
    if ai and not message and not any(opt["source"] == "AI suggestion" for opt in options):
        message = "AI found no additional alternatives that passed the rule checks. Edit manually or try again."
    options.sort(key=lambda opt: (bool(opt["verify"]), len(opt["verify"])))
    return dict(scope=scope, row=row, alternatives=options, message=message)
