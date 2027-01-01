"""Build a private review and a separate, minimized provider request."""
import re

from . import allergen_mapping, ingredient_assessments as knowledge, ingredient_relationships
from . import food_answers as answers, food_question_jobs as jobs, recipe_edit_service, recipe_food_review
from . import food_question_languages as languages
from .food_rules_service import DEFAULT_FOOD_RULES

RECIPIENTS = ("restaurant", "manufacturer", "store", "author", "home", "unknown")
# The rule editor normalizes terms to lowercase. Use only built-in group names
# for known synonym sets, never a person's label, in recipient-facing text.
FOOD_GROUPS = {frozenset(rule["terms"]): rule["label"].removeprefix("no ")
               for rule in DEFAULT_FOOD_RULES["avoid"]}
ACRONYMS = re.compile(r"\b(?:msg|bha|bht|hfcs|gmo|tbhq|edta)\b", re.I)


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


def concerns_for(key, row, allowed, *, preview=False):
    """Keep a compound rule together and never use a private label as provider input."""
    from .dietary_preferences import HEALTH, classify
    found = {}
    indexes = {}
    for index, issue in enumerate(row["issues"]):
        terms = {" ".join(term.split()).casefold(): " ".join(term.split())
                 for term in issue.get("terms", []) if term.strip()}
        category = issue["category"]
        identity = answers.fingerprint([key, category, sorted(terms) or [issue["label"].casefold()]])
        if preview:
            indexes.setdefault(identity, []).append(index)
        state = ("confirmed_conflict" if issue["outcome"] == "blocked" else issue.get("state", "unknown"))
        if state not in ("confirmed_conflict", "cross_contact", "potential_conflict"):
            state = "unknown"
        topics = []
        for term in terms.values():
            food = knowledge.normalize(term)
            known = allergen_mapping.topic(food)
            if food == "gluten" or food in allowed or known:
                topics.append(dict(food=food, rule=category, evidence=state, allergen=bool(known)))
        # A matching term can be free-form text or a health note. Don't put
        # that detail in a question someone could copy to a third party.
        safe = [t for t in terms.values() if knowledge.clean(t) and classify(t) not in HEALTH]
        wording = FOOD_GROUPS.get(frozenset(terms), " or ".join(safe))
        wording = ACRONYMS.sub(lambda m: m.group().upper(), wording)
        name = wording or " or ".join(terms.values())
        if not name:
            name = "Ingredient wording" if category == "choice" else "Rule conflict"
        detail = " → ".join(issue.get("chain", ())) or issue.get("source", "")
        concern = dict(id=identity, name=name[0].upper() + name[1:], state=state, category=category,
                       label=issue["label"], outcome=issue["outcome"], detail=detail, topics=topics,
                       shareable=bool(terms) and len(topics) == len(terms),
                       wording=wording)
        previous = found.get(identity)
        if not previous or ingredient_relationships.RANK[state] > ingredient_relationships.RANK[previous["state"]]:
            found[identity] = concern
    ordered = sorted(found.values(), key=lambda c: (
        -ingredient_relationships.RANK[c["state"]],
        not any(t["allergen"] or t["food"] == "gluten" for t in c["topics"])))
    if preview:
        # Only the display name and references to the original findings belong on the card.
        return [dict(name=c["name"], issues=indexes[c["id"]]) for c in ordered]
    return ordered


def selected_concerns(body, concerns):
    if "selected_concerns" not in body:
        return concerns[:3]
    ids = body["selected_concerns"]
    if (not isinstance(ids, list) or len(ids) > len(concerns) or any(not isinstance(i, str) for i in ids)
            or len(ids) != len(set(ids)) or not set(ids).issubset(c["id"] for c in concerns)):
        raise ValueError("Review the current ingredient checks and try again.")
    selected = set(ids)
    return [c for c in concerns if c["id"] in selected]


def question_wording(item, who):
    """Local wording for a single item. This describes how to ask, not its composition."""
    name = item["name"]
    subject = name if name.isupper() else name[:1].lower() + name[1:]
    packaged = re.search(r"\b(?:cubes?|packets?|canned|bottled|powder|packaged|boxed|jarred)\b", subject, re.I)
    prepared = knowledge.VARIABLE.search(subject.lower())
    if who == "manufacturer":
        primary = f"Could you share the current ingredient label and sub-ingredients for your {subject}?"
        targeted = f"Could you check the ingredients and sub-ingredients in your {subject} for {{checks}}?"
    elif who == "store":
        primary = f"Could you send a photo of the ingredient label for the {subject} you carry?"
        targeted = f"Could you check the {subject} label for {{checks}} or share a photo of it?"
    elif who == "author":
        primary = f"Which {subject} did you use in this recipe, and what are the ingredients?"
        targeted = f"Did the {subject} you used in this recipe include {{checks}}?"
    elif who == "home":
        primary = f"Could we check the label or recipe for the {subject} before cooking?"
        targeted = f"Could we check the {subject} for {{checks}} before cooking?"
    elif packaged:
        primary = f"Which brand of {subject} do you use? Could you share a photo of the ingredient label?"
        targeted = f"Which brand of {subject} do you use? Could you check the label for {{checks}}?"
    else:
        if prepared and who == "restaurant":
            primary = f"Is the {subject} made in-house? Could you share the ingredients or a photo of the label?"
        else:
            primary = f"How do you prepare the {subject}, and what do you add to it?"
        targeted = f"Could you check for {{checks}} in the {subject} or anything added during preparation?"
    reason = ("Ingredients can vary by brand or recipe. The full label or recipe can help clarify these checks."
              if packaged or prepared else
              "Preparation and added ingredients can affect these checks. Ask the source to confirm the details.")
    return dict(primary=primary, targeted=targeted, reason=reason)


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
    allowed = set(knowledge.terms_for(rules)) if custom else set()
    focused = not body.get("whole") and len(body["items"]) == 1
    if not focused and "selected_concerns" in body:
        raise ValueError("Select checks for one ingredient at a time.")
    rows, prompts, private = [], [], []
    concerns = []
    for key, (item, alt) in items.items():
        row = recipe_food_review.inspect_item(item, rules, household, structured=True, include_rule_terms=True)
        history = [dict(r, expired=answers.expired(r)) for r in answers.history(item)]
        if body.get("whole") and row["status"] == "clear" and not history:
            continue
        name = knowledge.identity(item)
        details = knowledge.describe(name, db, scope=knowledge.decision_scope(item))
        food = dict(key=key, name=row["name"], state=row["state"], alternative=alt,
                    labels=list(dict.fromkeys(i["label"] for i in row["issues"])), history=history)
        rows.append(food)
        private.append([key, alt, row, details, history])
        if body.get("whole") and row["status"] == "clear":
            continue
        checks = concerns_for(key, row, allowed)
        if focused:
            concerns = checks
            food["shopping"] = [c["label"] for c in row["checks"] if c.get("shopping")]
        topics = [topic for c in checks for topic in c["topics"]]
        suggested, _ = knowledge.evidence(item, "")
        by_id, catalog = ingredient_relationships.catalog()
        master = catalog.get(knowledge.normalize(row["name"])) or by_id.get(
            str(item.get("ingredient_id") or item.get("master_ingredient_id")))
        _, links = master or ("", ())
        related = [dict(kind=e["kind"], food=knowledge.clean(e["target"]), verified=bool(e.get("verified")))
                   for e in (*links, *suggested) if e.get("target") and knowledge.clean(e["target"])][:24]
        children = [knowledge.identity(child) for selected, _, child in ingredient_relationships.child_groups(item)
                    if selected and isinstance(child, (dict, str))]
        disclosures = [dict(kind=f["kind"], value=f["value"]) for r in history if not r["expired"] and not r.get("scan")
                       for f in r["facts"]][:32]
        prompts.append(dict(name=name, alternative=alt, state=row["state"], topics=topics,
                            components=related, listed_ingredients=list(dict.fromkeys(filter(None, children)))[:32],
                            reported=disclosures,
                            incomplete=any(not r["complete"] for r in history if not r["expired"])))
        if focused:
            # Nested ingredient evidence is already included in the parent's review.
            # Do not ask about every alternative inside it as a separate ingredient.
            bundle = body.get("bundle")
            if isinstance(bundle, list) and 1 < len(bundle) <= 24:
                names = [knowledge.clean(s) for s in bundle]
                if row["name"] in names and all(names):
                    prompts[0]["bundle"] = names
            break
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
                               body.get("whole"), db.get("enabled"), db.get("custom"), custom])
    if focused:
        chosen = selected_concerns(body, concerns)
        if concerns:
            # Only trust IDs that matched this ingredient and the current profile.
            # Avoid sending other checks through free-form evidence or overall status.
            active = prompts[0]
            active["topics"] = [topic for c in chosen for topic in c["topics"]]
            active["state"] = next((c["state"] for c in chosen if c["topics"]), "unknown")
            if len(concerns) > 1 or not chosen or not chosen[0]["shareable"]:
                for field in ("reported", "components", "incomplete", "listed_ingredients"):
                    active.pop(field)
            info.pop("processing")
            info.pop("cuisine")
    report = dict(recipient=who, title=title, business=recipe.get("restaurant_name") or recipe.get("brand") or "",
                  location=recipe.get("restaurant_address") or "", items=rows, profile=label,
                  custom=db.get("custom", False), enabled=db.get("enabled", False), context=key,
                  local=local_question(rows, who) if prompts else None, shared=data)
    if body.get("action") in ("inspect", "save", "delete"):
        report["languages"] = languages.settings(
            recipe, languages.restaurant_key(recipe, body.get("url"), who), title,
            body.get("cuisine") or recipe.get("cuisine"), " ".join(row["name"] for row in rows))
    if focused and rows:
        report.update(concerns=concerns, selected_concerns=[c["id"] for c in chosen],
                      wording=question_wording(rows[0], who),
                      selection_scope=answers.fingerprint([scope, household.selection, rules, rows[0]["key"],
                                                           rows[0]["alternative"], body.get("bundle"),
                                                           [(c["id"], c["state"]) for c in concerns]]))
    return report


def handle(body, uploads=None):
    action = body.get("action")
    if action == "pantry_label":
        from . import food_label_scanner
        from .storage_service import active_user_id
        if not active_user_id() or body.get("viewer") != active_user_id():
            raise ValueError("Refresh to verify your account.")
        binding = answers.fingerprint([action, active_user_id()])
        return food_label_scanner.submit(body, binding, uploads, action=action)
    if isinstance(action, str) and action.startswith("package_"):
        from . import package_reviews
        return package_reviews.handle(action, body, uploads)
    if action == "progress":
        return jobs.progress(answers.text(body.get("job"), 64, True))
    recipe, scope, who = context(body)
    items = components(body.get("items"), body.get("include_alternatives") is True)
    with answers.for_recipe(recipe, scope=scope, culinary=body.get("culinary")):
        report = describe(body, recipe, scope, who, items)
        if action == "inspect":
            return report
        if report["context"] != body.get("context"):
            raise ValueError("The profile or ingredient information changed. Reopen the question.")
        if action == "language" and "language" in body:
            languages.save(languages.restaurant_key(recipe, body.get("url"), who), body["language"])
            return dict(saved=body["language"])
        if action in ("analyze", "save", "delete", "label", "review_label"):
            target = body.get("target")
            if target not in items or not any(row["key"] == target for row in report["items"]):
                raise ValueError("Choose the ingredient this answer covers.")
            item = items[target][0]
            if action in ("label", "review_label"):
                from . import food_label_scanner
                return food_label_scanner.handle(action, body, item, scope, uploads)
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
        cache_only = action == "translate" and body.get("cache_only") is True
        if not cache_only and body.get("consent") is not True:
            raise ValueError("Confirm this use of your AI allowance.")
        binding = report["context"]
        if action == "generate":
            if not report["local"]:
                raise ValueError("No selected ingredients need questions.")
            data = report["shared"]
            binding = answers.fingerprint([binding, report.get("selected_concerns")])
        elif action == "translate":
            data = body.get("message")
            jobs.validate("translate", data, data)
            # Older clients sent Spanish requests without a language identifier.
            data = dict(data, language=languages.checked_code(body.get("language", "es"), translation=True))
            binding = answers.fingerprint([binding, report.get("selected_concerns")])
        elif action == "analyze":
            answer = answers.text(body.get("answer"), 4000, True)
            data = dict(ingredient=knowledge.identity(item), answer=answer)
            binding = answers.fingerprint([answer, scope, target])
        else:
            raise ValueError("Choose a question action.")
        return jobs.submit(action, data, binding, refresh=body.get("refresh") is True, cache_only=cache_only)
