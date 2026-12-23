"""Build a private review and a separate, minimized provider request."""
from . import allergen_mapping, ingredient_assessments as knowledge, ingredient_relationships
from . import food_answers as answers, food_question_jobs as jobs, recipe_edit_service, recipe_food_review

RECIPIENTS = ("restaurant", "manufacturer", "store", "author", "home", "unknown")


def recipient(recipe, url):
    recipe = {**recipe_edit_service.recipe_menu_source_metadata(recipe), **recipe}
    kind = str(recipe.get("source_type") or "").lower()
    if any(recipe.get(k) for k in ("restaurant_name", "restaurant_id", "menu_item_id", "menu_section",
                                    "menu_item_name", "source_menu_url")) or "menu" in kind or "restaurant" in kind:
        return "restaurant"
    if "store" in kind:
        return "store"
    if recipe.get("brand") or kind in ("product", "commercial", "barcode"):
        return "manufacturer"
    if kind in ("homemade", "manual", "personal"):
        return "home"
    return "author" if url.startswith(("http:", "https:")) else "unknown"


def context(body):
    url = answers.text(body.get("url", ""), 4096)
    if url:
        recipe = recipe_edit_service.load_recipe_output_metadata(url)
        if not recipe:
            raise ValueError("Recipe unavailable.")
        key = answers.source_key(recipe, url)
        recipe = {**recipe_edit_service.recipe_menu_source_metadata(recipe), **recipe}
    else:
        recipe = {}
        draft = answers.text(body.get("draft", ""), 100)
        key = answers.fingerprint(["draft", draft]) if draft else answers.fingerprint(["master"])
    who = body.get("recipient") or recipient(recipe, url)
    if who not in RECIPIENTS:
        raise ValueError("Choose a recipient.")
    return recipe, key, who


def components(entries, include_alternatives):
    if not isinstance(entries, list) or not 1 <= len(entries) <= 600:
        raise ValueError("Choose ingredients to ask about.")
    collected = {}

    def visit(item, alt, depth=0):
        if isinstance(item, str):
            item = {"ingredient": item}
        if not isinstance(item, dict) or depth >= 24 or len(collected) > 600:
            raise ValueError("Check the ingredient structure.")
        if alt and not include_alternatives:
            return
        if knowledge.identity(item):
            key = answers.identity(item)
            if key not in collected or not alt:
                collected[key] = (item, alt)
        for selected, _, child in ingredient_relationships.child_groups(item):
            visit(child, alt or not selected, depth + 1)

    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("Choose an ingredient.")
        visit(entry.get("item"), entry.get("alternative") is True)
    return collected


def topics(rules, row, custom):
    # Labels, profile names, notes and policy metadata stay local.
    allowed = set(knowledge.terms_for(rules)) if custom else set()
    result = {}
    for issue in row["issues"]:
        for rule in rules.get(issue["category"], []):
            if rule["label"] != issue["label"]:
                continue
            for term in rule["terms"]:
                normalized = knowledge.normalize(term)
                known = allergen_mapping.topic(normalized)
                if normalized == "gluten" or normalized in allowed or known:
                    result[normalized] = dict(food=normalized, rule=issue["category"],
                                              evidence=issue.get("state", "unknown"), allergen=bool(known))
    return sorted(result.values(), key=lambda v: (not v["allergen"], v["evidence"] == "unknown", v["food"]))


def local_question(items, who):
    names = [item["name"] for item in items]
    subject = ", ".join(names[:3]) if len(names) <= 3 else "the ingredients in this dish"
    if who in ("manufacturer", "store"):
        primary = f"Could you share the current ingredient label, including sub-ingredients, for {subject}?"
    elif who == "home":
        primary = f"What goes into {subject}, including the ingredients in any prepared products?"
    else:
        primary = f"Could you tell me what goes into {subject}, including any prepared mixes or sauces?"
    followups = []
    if any(item["state"] == "confirmed_conflict" for item in items):
        primary = f"Is there an alternative to {subject}, and could you check its full ingredient list?"
    if any(item["state"] == "cross_contact" for item in items):
        followups.append("Is any equipment or cooking oil shared with other foods?")
    return dict(primary=primary, followups=followups,
                reason="Ask the source for the exact formulation. A partial list can leave some rules unresolved.")


def describe(body, recipe, scope, who, items):
    household, rules, label = recipe_food_review.profile_context()
    db = knowledge.snapshot()
    custom = bool(db.get("custom")) and body.get("custom") is True
    rows, prompts, private = [], [], []
    for key, (item, alt) in items.items():
        row = recipe_food_review.inspect_item(item, rules, household, structured=True)
        history = [dict(r, expired=answers.expired(r)) for r in answers.history(item)]
        if body.get("whole") and row["status"] == "clear" and not history:
            continue
        name = knowledge.identity(item)
        details = knowledge.describe(name, db)
        food = dict(key=key, name=row["name"], state=row["state"], alternative=alt,
                    labels=list(dict.fromkeys(i["label"] for i in row["issues"])), history=history)
        rows.append(food)
        private.append([key, alt, row, details, history])
        if body.get("whole") and row["status"] == "clear":
            continue
        suggested, _ = knowledge.evidence(item, "")
        by_id, catalog = ingredient_relationships.catalog()
        master = catalog.get(knowledge.normalize(row["name"])) or by_id.get(
            str(item.get("ingredient_id") or item.get("master_ingredient_id")))
        _, links = master or ("", ())
        related = [dict(kind=e["kind"], food=knowledge.clean(e["target"]), verified=bool(e.get("verified")))
                   for e in (*links, *suggested) if e.get("target") and knowledge.clean(e["target"])][:24]
        children = [knowledge.identity(child) for selected, _, child in ingredient_relationships.child_groups(item)
                    if selected and isinstance(child, (dict, str))]
        disclosures = [dict(kind=f["kind"], value=f["value"]) for r in history if not r["expired"]
                       for f in r["facts"]][:32]
        prompts.append(dict(name=name, alternative=alt, state=row["state"], topics=topics(rules, row, custom),
                            components=related, listed_ingredients=list(dict.fromkeys(filter(None, children)))[:32],
                            reported=disclosures,
                            incomplete=any(not r["complete"] for r in history if not r["expired"])))
    title = body.get("title") or recipe.get("recipe_title") or recipe.get("menu_item_name") or ""
    info = dict(title=knowledge.clean(title, 160), cuisine=knowledge.clean(body.get("cuisine") or recipe.get("cuisine")),
                restaurant=knowledge.clean(recipe.get("restaurant_name")) if who == "restaurant" else "",
                inferred=bool(recipe.get("ai_inferred") or recipe.get("is_ai_inferred") or
                              "infer" in str(recipe.get("source_type", ""))))
    # Only cooking descriptors are extracted from free-form descriptions and instructions.
    text = str(body.get("method", ""))[:4000] + " " + str(recipe.get("description") or "")[:500]
    info["processing"] = sorted({v.lower() for v in knowledge.PROCESS.findall(text)})
    data = dict(recipient=who, recipe=info, ingredients=prompts)
    key = answers.fingerprint([scope, household.selection, rules, private, data, body.get("include_alternatives"),
                               body.get("whole"), db.get("enabled"), db.get("custom")])
    report = dict(recipient=who, title=title, business=recipe.get("restaurant_name") or recipe.get("brand") or "",
                  location=recipe.get("restaurant_address") or "", items=rows, profile=label,
                  custom=db.get("custom", False), enabled=db.get("enabled", False), context=key,
                  local=local_question(rows, who) if prompts else None, shared=data)
    return report


def handle(body):
    action = body.get("action")
    if action == "progress":
        return jobs.progress(answers.text(body.get("job"), 64, True))
    recipe, scope, who = context(body)
    items = components(body.get("items"), body.get("include_alternatives") is True)
    with answers.using(scope):
        report = describe(body, recipe, scope, who, items)
        if action == "inspect":
            return report
        if report["context"] != body.get("context"):
            raise ValueError("The profile or ingredient information changed. Reopen the question.")
        if action in ("analyze", "save", "delete"):
            target = body.get("target")
            if target not in items:
                raise ValueError("Choose the ingredient this answer covers.")
            item = items[target][0]
            if action != "analyze":
                answers.change(body, item, scope, delete=action == "delete")
                after = describe(body, recipe, scope, who, items)
                changed = []
                before = {row["key"]: row for row in report["items"]}
                current = {row["key"]: row for row in after["items"]}
                for key, old in before.items():
                    new = current.get(key, dict(state="no_identified_conflict", labels=[]))
                    if (old["state"], old["labels"]) != (new["state"], new["labels"]):
                        changed.append(dict(name=old["name"], before=old["state"], after=new["state"],
                                            resolved=[v for v in old["labels"] if v not in new["labels"]],
                                            remaining=new["labels"]))
                return dict(after, changed=changed)
        if body.get("consent") is not True:
            raise ValueError("Confirm this use of your AI allowance.")
        binding = report["context"]
        if action == "generate":
            if not report["local"]:
                raise ValueError("No selected ingredients need questions.")
            data = report["shared"]
        elif action == "translate":
            data = body.get("message")
            jobs.validate("translate", data, data)
        elif action == "analyze":
            answer = answers.text(body.get("answer"), 4000, True)
            data = dict(ingredient=knowledge.identity(item), answer=answer)
            binding = answers.fingerprint([answer, scope, target])
        else:
            raise ValueError("Choose a question action.")
        return jobs.submit(action, data, binding, refresh=body.get("refresh") is True)
