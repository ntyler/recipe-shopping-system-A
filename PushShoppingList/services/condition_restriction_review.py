"""Review public dietary articles independently of the condition's own verification."""
import json
import re
import time
from uuid import uuid4

from PushShoppingList.services import condition_library as library, condition_restrictions as foods
from PushShoppingList.services import health_reference_ai as ai, health_reference_gaps as gaps
from PushShoppingList.services import health_reference_policy as policy, health_reference_reviews as reviews
from PushShoppingList.services import health_reference_source as source
from PushShoppingList.services.file_lock_service import workspace_write_lock

from PushShoppingList.services import condition_ingredients as ingredients, health_reference_monitor as monitor
from PushShoppingList.services import condition_restriction_resolution as resolution, condition_dietary_evidence as dietary
from PushShoppingList.services import health_reference_discovery as discovery
from PushShoppingList.services import condition_general_ai as general_ai
from PushShoppingList.services import condition_classifications as classifications
from PushShoppingList.services import condition_food_verification as completion
from PushShoppingList.services import condition_food_allergens as allergens
from PushShoppingList.services import condition_food_terms as terms
from PushShoppingList.services.condition_dietary_evidence import INSTRUCTIONS, SCHEMA, evidence, extract

SCOPES = {"all", "selected", "food_missing", "food_validate", "food_stale", "food_discover", "food_ai_check",
          "food_matches", "food_insufficient", "food_retry"}
DEFAULTS = dict(admin_sources=True, verified_sources=True, discover=False, match=True,
                derivatives=False, preserve=True, skip_verified=True)


def _settings(payload, scope, limits):
    flags = {k:payload.get(k, v) for k, v in DEFAULTS.items()}
    if not all(type(v) is bool for v in flags.values()):
        raise ValueError("Invalid food review settings.")
    if scope == "food_discover":
        flags["discover"] = True
    if scope == "food_matches":
        flags.update(match=True, discover=False)
    if not flags["match"]:
        flags["derivatives"] = False
    budget = gaps._options({"usd":payload.get("usd") if scope != "food_matches" else None, "attempts":1}, limits)
    return dict(flags, usd=budget["usd"], searches=min(limits["searches"], discovery.MAX_CANDIDATES))


def _retry(db, actor, job):
    if not isinstance(job, str):
        return set()
    saved = db.execute("SELECT data FROM batches WHERE id=? AND actor=?", (job, actor)).fetchone()
    data = json.loads(saved["data"]) if saved else {}
    if data.get("mode") != "restrictions" or data.get("general") or data.get("classify"):
        return set()
    return {(item["id"], item["url"]):item.get("resolve_ids", []) for item in data.get("errors", [])}


def plan(payload, actor):
    scope = payload.get("scope")
    general = payload.get("general", False)
    classify = payload.get("classify", False)
    complete = payload.get("complete_food", False)
    if type(complete) is not bool or (complete and (general or classify or "proposal_ids" in payload)):
        raise ValueError("Choose a single food review mode.")
    if type(classify) is not bool or (general and classify):
        raise ValueError("Choose one AI review mode.")
    if (scope == "food_ai_check") != ("idea_ids" in payload) or (scope == "food_ai_check" and not general):
        raise ValueError("Use the general AI check for selected suggestions.")
    auto_approve = payload.get("auto_approve_ai", False)
    if type(auto_approve) is not bool or (auto_approve and scope != "food_ai_check"):
        raise ValueError("AI approval is available only when checking general AI suggestions.")
    if type(general) is not bool or (general and scope not in ("all", "food_missing", "selected", "food_ai_check")):
        raise ValueError("Choose missing, selected or all active conditions for general AI.")
    if not isinstance(scope, str) or scope not in (classifications.SCOPES if classify else completion.SCOPES if complete else SCOPES):
        raise ValueError("Choose a food restriction review scope.")
    selected = library._list(payload.get("selected", []), 5000)
    focus = payload.get("restriction_id")
    if "evidence_idea_id" in payload or "evidence_food" in payload:
        if (not complete or focus is not None or scope != "selected" or len(selected) != 1
                or not isinstance(payload.get("evidence_idea_id"), str) or not payload["evidence_idea_id"]
                or not isinstance(payload.get("evidence_food"), str)):
            raise ValueError("Choose one open AI suggestion and a single food for this search.")
    if focus is not None and not classify and (general or scope != "selected" or len(selected) != 1
                                                or not isinstance(focus, str) or not focus):
        raise ValueError("Select one condition to find supporting evidence.")
    rows, _, _, _, food = library._read(with_food=True)
    view = foods.catalog(rows, food, actor)
    targets_by_condition = {}
    if "proposal_ids" in payload and scope != "food_insufficient":
        raise ValueError("Select the insufficient evidence scope to resolve suggestions.")
    model = ai.model()
    tasks, skipped, reasons = [], {}, {}
    selected_count = verified_count = 0
    with reviews.database() as db:
        options = _settings(payload, scope, policy.active(db, model))
        if complete:
            return completion.plan(db, payload, actor, selected, rows, food, view, options, model, _preview)
        if scope == "food_ai_check":
            options = dict(general=True, checking=True, usd=options["usd"], auto_approve_ai=auto_approve)
            tasks = general_ai.check_tasks(payload["idea_ids"], rows, food, view, model, options)
            options["corrections"] = sum(bool(food["general_suggestions"][pid].get("ai_check"))
                                         for pid in payload["idea_ids"])
            return _preview(tasks, actor, scope, model, options, {}, 0, len({t["id"] for t in tasks}), {}, 0)
        if classify:
            options = dict(classify=True, usd=options["usd"])
            tasks, reasons = classifications.tasks_for(payload, actor, rows, food, view, options, model)
            return _preview(tasks, actor, scope, model, options, reasons, sum(reasons.values()),
                            len({t["id"] for t in tasks}), {}, 0)
        if focus is not None:
            options.update(discover=True, skip_verified=False)
        if general:
            options.update(general=True, admin_sources=False, verified_sources=False, discover=False,
                           preserve=True, skip_verified=True)
        retry = _retry(db, actor, payload.get("job")) if scope == "food_retry" else {}
        ids = payload.get("proposal_ids")
        if retry:
            ids = list(dict.fromkeys(i for group in retry.values() for i in group)) or None
        if "proposal_ids" in payload and not ids:
            raise ValueError("Choose suggestions to resolve.")
        if ids:
            for p in foods.scoped(view["queue"], ids):
                if p["can_resolve"]:
                    targets_by_condition.setdefault(p["condition"], {})[p["id"]] = dietary.clean_name(p["name"])
            options["discover"] = True
        cutoff = time.time() - monitor._read(db)["review_days"]*86400
        for cid, row in rows.items():
            if (not row["active"] or (scope == "selected" and cid not in selected)
                    or (scope == "food_retry" and not any(k == cid for k, _ in retry))):
                continue
            if ids and cid not in targets_by_condition:
                continue
            links = [l for l in view["links"][cid] if not view["definitions"][l["id"]]["archived"]]
            if scope == "food_missing" and links:
                continue
            if general and scope == "food_missing" and general_ai.pending(food, actor, row):
                continue
            target_status = {"food_stale":{foods.STALE},
                             "food_insufficient":{foods.UNREVIEWED, foods.MISSING, general_ai.LABEL}}
            targets = []
            if focus is not None:
                targets = [view["definitions"][l["id"]]["name"] for l in links if l["id"] == focus]
                if not targets:
                    continue
            elif ids:
                targets = list(dict.fromkeys(targets_by_condition[cid].values()))
            elif scope in ("food_validate", "food_stale", "food_insufficient", "food_matches"):
                targets = [view["definitions"][l["id"]]["name"] for l in links
                           if (scope not in target_status or l["status"] in target_status[scope])
                           and (scope != "food_matches" or not any(m["condition"] == cid and
                               m["restriction"] == l["id"] and m["status"] == ingredients.VERIFIED for m in view["matches"]))]
                if scope == "food_insufficient":
                    targets.extend(p["name"] for p in view["queue"] if p["condition"] == cid and p["status"] == foods.MISSING)
                if not targets:
                    continue
            selected_count += 1
            exclude = [view["definitions"][l["id"]]["name"] for l in links if l["status"] == foods.VERIFIED
                       and options["skip_verified"] and scope != "food_matches"]
            verified_count += len(exclude)
            if targets and exclude:
                targets = [t for t in targets if t not in exclude]
                if not targets:
                    continue
            common = dict(id=cid, mode="restrictions", targets=targets, model=model, options=options,
                          exclude=exclude, baseline=library.revision([foods.definitions(food), foods.links(food, cid)]))
            if general:
                tasks.append(dict(common, url="", origin="general", calls=1, snapshot=library.revision(row)))
                continue
            if ids:
                common["resolve_ids"] = {i:library.revision(food["proposals"][i]) for i, name in
                                         targets_by_condition[cid].items() if name in targets}
            if scope == "food_matches":
                tasks.append(dict(common, url="", origin="local", calls=0, snapshot=library.revision(row)))
                continue
            admin = set(foods.approved_urls(row))
            extra = {l["url"] for l in links if foods.is_dietary_source(l)}
            for url in dict.fromkeys([*row["references"], *sorted(extra)]):
                if scope == "food_retry" and (cid, url) not in retry:
                    continue
                source_hash = None
                if options["admin_sources"] and url in admin | extra:
                    origin = "discovered" if url in extra else "admin"
                elif options["verified_sources"] and (source_hash := foods.ai_source(db, row, url, cutoff)):
                    origin = "ai"
                else:
                    skipped[cid] = skipped.get(cid, 0)+1
                    why = ("Source option disabled" if url in admin | extra else
                           "No eligible administrator review or current AI verification")
                    reasons[why] = reasons.get(why, 0)+1
                    continue
                tasks.append(dict(common, url=url, snapshot=reviews.snapshot(row, url), origin=origin,
                                  source_hash=source_hash, calls=1))
            if (options["discover"] and scope != "food_retry") or (cid, "") in retry:
                tasks.append(dict(common, url="", snapshot=library.revision(row), origin="search",
                                  calls=options["searches"], indexes=discovery._configured("HEALTH_REFERENCE_DISCOVERY_INDEXES", 2),
                                  urls=discovery._configured("HEALTH_REFERENCE_DISCOVERY_URLS", 100), existing=sorted(extra)))
    return _preview(tasks, actor, scope, model, options, reasons, verified_count,
                    selected_count, skipped, sum(map(len, targets_by_condition.values())))


def _preview(tasks, actor, scope, model, options, reasons, verified_count, selected_count, skipped, targeted):
    unit = ai.estimate(model, outputs=ai.MAX_OUTPUT)
    calls = sum(task["calls"] for task in tasks)
    cost = 0 if not calls else round(unit*calls, 5) if unit is not None else None
    return dict(mode="restrictions", model=model, conditions=len({t["id"] for t in tasks}), total=len(tasks),
                associations=sum(len(t.get("items", [])) for t in tasks),
                selected_count=selected_count, attached=sum(bool(t["url"]) for t in tasks),
                discovery=sum(t["calls"] for t in tasks if t["origin"] == "search"), preserved=verified_count,
                max_calls=calls, cost=cost, skipped=sum(skipped.values()), reasons=reasons, unreviewed=skipped,
                targeted=targeted, options=options,
                token=library.revision([actor, tasks, scope, unit, options])), tasks


def _scan(task, row, actor):
    with workspace_write_lock("health_condition_library", lock_root=library._path().parent / ".locks"):
        rows, overrides, categories, kinds, food = library._read(with_food=True)
        cid = row["id"]
        if rows.get(cid) != row or library.revision([foods.definitions(food), foods.links(food, cid)]) != task["baseline"]:
            raise ValueError("Restrictions changed. Refresh the ingredient scan.")
        items = ingredients.index(actor)
        count = sum(ingredients.scan(food, cid, link, actor, items, task["options"]["derivatives"])
                    for link in foods.links(food, cid) if food["definitions"][link["id"]]["name"] in task["targets"])
        library._write(overrides, categories, kinds, food)
    return dict(matches=count, status="checked", suggestions=[], rejected=[])


def _remaining(task, actor):
    """Recheck scope after each article and before spending any more of the review budget."""
    rows, _, _, _, food = library._read(with_food=True)
    return [p for p in foods.catalog(rows, food, actor)["queue"] if p["can_resolve"]
            and task["resolve_ids"].get(p["id"]) == library.revision(food["proposals"][p["id"]])]


def _article(task, row, page, data, actor, checkpoint):
    model = task["model"]
    if task.get("source_hash") and task["source_hash"] != page["source_hash"]:
        raise ValueError("The AI-verified source changed. Verify the new article before extracting restrictions.")
    if page.get("navigation_only") or not page["passages"]:
        raise ValueError("This page has no readable article. Choose a direct dietary reference.")
    if task.get("resolve_ids"):
        remaining = _remaining(task, actor)
        if not remaining:
            return dict(suggestions=[], rejected=[], matches=0)
        task = dict(task, targets=list(dict.fromkeys(dietary.clean_name(p["name"]) for p in remaining)))
        # Exact instructions can be checked from the article directly, without a paid call.
        probe = resolution.snapshot(page, task["origin"], time.time(), row)
        _, _, _, _, food = library._read(with_food=True)
        for p in remaining:
            resolution.recheck(p, row, food, {task["url"]:probe}, actor, initial=True)
        if all(p["verdict"] != foods.MISSING for p in remaining):
            checkpoint()
            return store_results(task, row, page, {"restrictions":[]}, None, actor)
    prompt = _request(task, row, page)
    if not prompt["passages"]:
        return dict(suggestions=[], rejected=[], matches=0)
    output = _ask(task, prompt, data, actor, checkpoint)
    return store_results(task, row, page, output, model, actor, sent=prompt["passages"])


def _passage_window(page, row, targets):
    """Rank intact neighborhoods locally. Preserve original IDs and structural context."""
    blocks = page["passages"]
    if len(blocks) <= source.MAX_PASSAGES and len(page["text"]) <= source.TEXT_LIMIT:
        return blocks
    names = {alias for name in targets for alias in allergens.names(row, name)}
    patterns = [re.compile(terms.term(n), re.I) for n in names]
    keywords = re.compile(r"\b(?:allerg\w*|avoid\w*|limit\w*|triggers?|restrict\w*|intoleran\w*|diet\w*|nutrition)\b", re.I)
    ranked, keys, heading = [], list(blocks), None
    for pos, pid in enumerate(keys):
        b = blocks[pid]
        if b["kind"] in source.HEADINGS | {"heading","title"}:
            heading = pid
            continue
        text = source.normalize(b["text"])
        if re.search(r"references|bibliography|further reading", b["section"], re.I):
            continue
        score = 12 * any(p.search(text) for p in patterns) + 4 * bool(keywords.search(text))
        score += 2 * bool(keywords.search(b["section"])) + 3 * (row["name"].casefold() in text.casefold())
        if not score:
            continue
        group = set(keys[max(0,pos-1):pos+2])
        if heading:
            group.add(heading)
        group.update(blocks[k]["introduced_by"] for k in list(group) if blocks[k].get("introduced_by") in blocks)
        ranked.append((score, group))
    chosen, used = set(), 0
    for _, group in sorted(ranked, key=lambda item:-item[0]):
        size = sum(len(blocks[k]["text"])+1 for k in group-chosen)
        if used+size <= source.TEXT_LIMIT and len(chosen | group) <= source.MAX_PASSAGES:
            chosen.update(group)
            used += size
    return {k:blocks[k] for k in keys if k in chosen}


def _request(task, row, page):
    blocks = _passage_window(page, row, task["targets"])
    return dict(condition=row["name"], aliases=row["aliases"], abbreviations=row["abbreviations"],
                   title=page["title"], targets=task["targets"], exclude=task["exclude"],
                   headings=[pid for pid,p in blocks.items() if p["kind"] in source.HEADINGS | {"title","heading"}],
                   list_introductions={pid:p["introduced_by"] for pid,p in blocks.items() if p.get("introduced_by")},
                   passages={pid:p["text"] for pid,p in blocks.items()})


def _ask(task, request, data, actor, checkpoint):
    model = task["model"]
    schema, instructions, name = SCHEMA, INSTRUCTIONS, "food_restrictions"
    if task["origin"] == "general":
        schema, instructions, name = general_ai.SCHEMA, general_ai.INSTRUCTIONS, "general_food_ideas"
    elif task["origin"] == "general_check":
        schema, instructions, name = general_ai.CHECK_SCHEMA, general_ai.CHECK_INSTRUCTIONS, "general_food_check"
    elif task["origin"] == "classify":
        schema, instructions, name = classifications.SCHEMA, classifications.INSTRUCTIONS, "food_classifications"
    elif task["origin"] == "complete":
        schema, instructions = dietary.ASSOCIATION_SCHEMA, dietary.ASSOCIATION_INSTRUCTIONS
    budget = gaps.Budget(data, task["options"], checkpoint)

    def reserve(payload):
        budget(None, model, len(json.dumps(payload, ensure_ascii=False).encode()) + 1024, ai.MAX_OUTPUT)

    def usage(record):
        data["tokens"] += record.get("totalTokens", 0)
        if record.get("estimatedCostUsd") is not None:
            data["usage_cost"] = (data.get("usage_cost") or 0) + record["estimatedCostUsd"]

    try:
        output = ai._request(request, schema, model, actor, reserve,
                             instructions=instructions, name=name, on_usage=usage)
    except source.ReviewError as exc:
        if budget.blocked:
            data["notice"] = budget.blocked
        raise ValueError(str(exc)) from None
    checkpoint()
    return output


def run(task, row, data, actor, checkpoint, cache):
    origin = task["origin"]
    report = dict(name=row["name"], id=row["id"], url=task["url"], origin=origin,
                  issues=[], suggestions=[], rejected=[], matches=0, examined=0, discovered=0)
    data["results"].append(report)
    if origin == "local":
        checkpoint()
        result = _scan(task, row, actor)
        report["matches"] = result["matches"]
        return result
    if ai.model() != task["model"]:
        raise ValueError("The selected model changed. Preview this review again.")
    if origin == "complete":
        return completion.run(task, row, data, actor, checkpoint, cache, report, _request, _ask)
    if origin == "classify":
        output = _ask(task, classifications.request(task, row), data, actor, checkpoint)
        return classifications.store(task, row, output, actor, report)
    if origin == "general_check":
        output = _ask(task, general_ai.check_request(task, row, actor), data, actor, checkpoint)
        return general_ai.store_checks(task, row, output, actor, report)
    if origin == "general":
        output = _ask(task, {"condition":row["name"], "type":row["kind"]}, data, actor, checkpoint)
        return general_ai.store(task, row, output, actor, report)
    if task.get("resolve_ids") and not _remaining(task, actor):
        report["resolved"] = True
        return dict(suggestions=[], status="checked")
    if origin == "search":
        context = dict(assessment=dict(sources=[], unresolved=[]), dietary=True, index_links=cache,
                       indexes=task["indexes"], urls=task["urls"], linked=[], refresh=row["references"],
                       exclude=task["existing"], dietary_targets=task["targets"], extended_dietary=True)
        pages, failures = discovery._search(row, context, checkpoint)
        pages = pages[:task["calls"]]
        report["discovered"] = len(pages)
        if failures:
            report["issues"].append("Some linked articles could not be read. Check their availability.")
    else:
        try:
            pages = [source.dietary_view(source.fetch(task["url"]))]
        except source.ReviewError as exc:
            report.update(outcome="Source unavailable", skipped_sources=1)
            report["issues"].append(str(exc))
            return dict(suggestions=[], status="partial", retry=True)
    valid = []
    for page in pages:
        checkpoint()
        try:
            source_task = dict(task, url=page["url"], origin="discovered") if origin == "search" else task
            if source_task.get("source_hash") and source_task["source_hash"] != page["source_hash"]:
                report.update(outcome="Source changed", skipped_sources=1)
                report["issues"].append("Verify the new article before extracting restrictions.")
                return dict(suggestions=[], status="partial", retry=True)
            if page.get("truncated") or page.get("navigation_only") or not page.get("passages"):
                report.update(outcome="Source unavailable", skipped_sources=report.get("skipped_sources",0)+1)
                report["issues"].append("Choose a complete, readable article.")
                continue
            result = _article(source_task, row, page, data, actor, checkpoint)
            report["examined"] += 1
            report["matches"] += result["matches"]
            report["rejected"].extend(result["rejected"])
            report["suggestions"].extend(dict(name=p["name"], status=p["verdict"], reason=p["reason"],
                                              url=source_task["url"], pid=p["pid"], evidence=p["explanation"])
                                         for p in result["suggestions"])
            valid.extend(result["suggestions"])
        except ValueError as exc:
            report["outcome"] = "Technical failure"
            report["issues"].append(str(exc))
            if data.get("notice"):
                break
    if not valid and report.get("outcome") == "Technical failure":
        return dict(error=report["issues"][-1])
    partial = report["issues"] or report["rejected"] or any(p["verdict"] != foods.WAITING for p in valid)
    return dict(suggestions=valid, status="partial" if partial else "checked",
                retry=bool(report["issues"] or report["rejected"]))


def check_saved(payload, actor):
    """Match a manually supplied sentence against a fresh article without sending it to AI."""
    rows, _, _, _, food = library._read(with_food=True)
    if payload.get("revision") != library.revision(food):
        raise library.StaleLibrary
    cid, rid = payload.get("condition"), payload.get("id")
    if not isinstance(cid, str) or not isinstance(rid, str) or cid not in rows or not rows[cid]["active"]:
        raise ValueError("Choose a saved active condition.")
    row = rows[cid]
    link = next((l for l in foods.links(food, cid) if l["id"] == rid), None)
    if (link and not link["passage"] and not link["approved"] and link.get("target") == "Allergen"
            and allergens.trigger(row)):
        # A list entry and the corresponding advice may be separate passages.
        # Reuse the local-only batch path, including the source and approval gates.
        _, tasks = plan(dict(scope="selected", selected=[cid], restriction_id=rid, complete_food=True,
                             local_only=True, discover=False, unchanged=False, match=False), actor)
        if not tasks:
            raise ValueError("Choose a saved reference for this allergen first.")
        task, = tasks
        if task["baseline"] != library.revision([foods.definitions(food), foods.links(food, cid)]):
            raise library.StaleLibrary
        data = dict(results=[])
        run(task, row, data, actor, lambda: None, {})
        return foods.handle({"action": "list"}, actor)
    if not link or (link["url"] not in foods.approved_urls(row) and not foods.is_dietary_source(link)):
        raise ValueError("Choose a reference with a saved administrator review date.")
    d = foods.definitions(food)[rid]
    if d["archived"]:
        raise ValueError("Restore this food restriction before checking it.")
    url = link["url"]
    try:
        page = source.dietary_view(source.fetch(url))
    except source.ReviewError as exc:
        raise ValueError(str(exc)) from None
    sentence = link["passage"] or link["explanation"]
    pid = next((pid for pid, p in page["passages"].items() if sentence and sentence in p["text"]), None)
    if not pid:
        raise ValueError("Copy a complete sentence from the reference into Supporting passage, then save the row.")
    finding = dict(name=d["name"], type=link["type"], explanation=sentence, pid=pid, verdict="supported")
    task = dict(url=url, origin="discovered" if foods.is_dietary_source(link) else "admin",
                baseline=library.revision([foods.definitions(food), foods.links(food, cid)]),
                targets=[d["name"]], revision=payload["revision"])
    result = store_results(task, row, page, {"restrictions": [dict(finding, target=link.get("target", "Ingredient"))]}, None, actor)
    if result["rejected"]:
        raise ValueError(result["rejected"][0]["reason"])
    return foods.handle({"action": "list"}, actor)


def _disagrees(proposal, finding):
    if finding["verdict"] == foods.CONFLICT:
        return True
    if finding["verdict"] != foods.WAITING or finding["type"] == proposal["type"]:
        return False
    # A supported Review option from the same passage is not a second,
    # contradictory instruction. Continue looking for the original rule.
    if (proposal["review_option"] and finding["type"] == "Review" and finding["url"] == proposal["url"]
            and finding["source_hash"] == proposal["source_hash"]):
        original = {b["pid"] for b in proposal.get("citations", [])} or {proposal["pid"]}
        return original.isdisjoint(b["pid"] for b in finding["citations"])
    return True


def store_results(task, row, page, output, model, actor, *, sent=None):
    url = task["url"]
    with workspace_write_lock("health_condition_library", lock_root=library._path().parent / ".locks"):
        rows, overrides, categories, kinds, food = library._read(with_food=True)
        cid = row["id"]
        if (rows.get(cid) != row or ("revision" in task and task["revision"] != library.revision(food)) or
                library.revision([foods.definitions(food), foods.links(food, cid)]) != task["baseline"]):
            raise ValueError("Condition or restrictions changed during review. Recheck this article.")
        stamp = time.time()
        targets = {library.key(n) for n in task["targets"]}
        rejected = []
        article = resolution.snapshot(page, task.get("origin", "admin"), stamp, row)
        window = page if sent is None else dict(page, passages={k:page["passages"][k] for k in sent})
        items = extract(output, window, row, url, food, targets, stamp, rejected, task.get("origin", "admin"))
        options = task.get("options", {})
        excluded = {library.key(n) for n in task.get("exclude", [])}
        items = [p for p in items if library.key(p["name"]) not in excluded or p["verdict"] == foods.CONFLICT]
        if task.get("resolve_ids"):
            # Update only the exact pending records previewed by the administrator.
            updated = []
            view = foods.catalog(rows, food, actor)
            for p in view["queue"]:
                if not p["can_resolve"]:
                    continue
                original = food["proposals"][p["id"]]
                if task["resolve_ids"].get(p["id"]) != library.revision(original):
                    continue
                key = library.key(dietary.clean_name(p["name"]))
                related = [i for i in items if library.key(i["name"]) == key]
                candidate = dict(original)
                conflict = next((i for i in related if _disagrees(p, i)), None)
                if conflict:
                    candidate.update(verdict=foods.CONFLICT, reason="Sources disagree. Review both instructions.",
                                     conflict_evidence=dict(url=url, passage=conflict["passage"], pid=conflict["pid"],
                                                            verdict=conflict["verdict"], type=conflict["type"]))
                else:
                    if any(i["model_verdict"] != "supported" for i in related):
                        continue
                    # A validated group can supply the audience or list introduction that a
                    # single passage lacks. Keep it intact when comparing alternatives.
                    contexts = [i["citations"] for i in related if len(i["citations"]) > 1]
                    resolution.recheck(candidate, row, food, {url:article}, actor, contexts=contexts)
                    if candidate["verdict"] == foods.MISSING:
                        continue
                original.update(candidate)
                updated.append(candidate)
            if updated:
                library._write(overrides, categories, kinds, food)
            return dict(suggestions=updated, rejected=rejected, matches=0)
        if rejected and not items:
            return dict(suggestions=[], rejected=rejected, matches=0)
        if model and items:
            articles = resolution.stored(food, row)
            articles[url] = article
            for item in items:
                resolution.recheck(item, row, food, articles, actor, initial=True)
        food.setdefault("sources", {}).setdefault(cid, {})[url] = article
        match = options.get("match", True)
        derivatives = options.get("derivatives", False)
        index = ingredients.index(actor) if match else {}
        matches = 0
        proposals = food.setdefault("proposals", {})
        decided = [p for p in proposals.values() if p["condition"] == cid and p["topic"] == foods.topic(row)
                   and p.get("closed") in ("dismissed", "saved")]
        declined = {(p["url"], p["source_hash"], library.key(p["name"]), p["type"]) for p in decided
                    if p["closed"] == "dismissed" and not p.get("ai_resolution")}
        items = [p for p in items if (p["url"], p["source_hash"], library.key(p["name"]), p["type"]) not in declined
                 and not any(foods.already_reviewed(old, p) for old in decided)]
        for old in proposals.values():
            if (old["condition"] == cid and old["url"] == url and not old.get("closed")
                    and (model or not old.get("model")) and library.key(old["name"]) not in excluded
                    and (not rejected or any(library.key(i["name"]) == library.key(old["name"]) for i in items))
                    and not old.get("draft_by") and (not targets or library.key(old["name"]) in targets)):
                old.update(closed="superseded", closed_at=foods.now())
        for item in items:
            item.update(id=uuid4().hex, match=match, derivatives=derivatives, preserve=options.get("preserve", True))
            proposals[item["id"]] = dict(item, model=model)
            if item["verdict"] == foods.WAITING:
                matches += len(ingredients.suggest(item, index, derivatives))
        for link in foods.links(food, cid):
            name = foods.definitions(food)[link["id"]]["name"]
            if library.key(name) in targets:
                food.setdefault("checked", {})[library.revision([cid, link])] = foods.now()[:10]
        library._write(overrides, categories, kinds, food)
    return dict(suggestions=items, rejected=rejected, matches=matches, status="partial" if any(p["verdict"] != foods.WAITING for p in items) else "checked")
