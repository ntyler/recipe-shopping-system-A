"""Condition-level dietary review. Assemble evidence before writing one proposal per food."""
import re
import time
from uuid import uuid4

from PushShoppingList.services import condition_dietary_evidence as dietary, condition_food_allergens as allergens
from PushShoppingList.services import condition_food_terms as terms, condition_general_ai as general
from PushShoppingList.services import condition_library as library, condition_restrictions as foods
from PushShoppingList.services import condition_restriction_resolution as resolution
from PushShoppingList.services import health_reference_discovery as discovery, health_reference_monitor as monitor
from PushShoppingList.services import health_reference_source as source
from PushShoppingList.services.file_lock_service import workspace_write_lock

EVIDENCE_SCOPES = {"food_questions", "food_passages", "food_unsuccessful"}
SCOPES = {"all", "selected", "food_missing", "food_unverified", "food_endorsed", "food_partial", "food_insufficient"} | EVIDENCE_SCOPES
DEFAULTS = dict(existing=True, partial=True, passages=True, reclassify=True, fallback=False,
                unchanged=True, local_only=False, supporting=False)


def _targets(row, view, scope, focus, options):
    cid = row["id"]
    links = [l for l in view["links"][cid] if not view["definitions"][l["id"]]["archived"]]
    if scope == "food_missing" and links:
        return None
    exclude, targets = [], []
    for link in links:
        name = view["definitions"][link["id"]]["name"]
        state = link["status"]
        if state == foods.VERIFIED and options["preserve"]:
            exclude.append(name)
            continue
        if focus and link["id"] != focus:
            continue
        if scope == "food_questions" and link.get("evidence_state") != "missing":
            continue
        if scope == "food_passages" and (link.get("passage","").strip() or link.get("association_verified") or
                                         link.get("evidence_state") == "found"):
            continue
        if scope == "food_endorsed" and (not link["ai_approved"] or state == foods.VERIFIED):
            continue
        if scope == "food_insufficient" and state not in (foods.MISSING, foods.STALE, foods.UNREVIEWED, general.LABEL):
            continue
        if scope == "food_partial" and state not in (foods.MISSING, foods.WAITING):
            continue
        if scope == "food_unverified" and state == foods.VERIFIED:
            continue
        targets.append(dict(name=name, type=link["type"], target=link.get("target", "Ingredient"), saved=True))
    if options["supporting"]:
        return (targets, exclude) if targets else None
    if not focus and scope not in ("food_endorsed", "food_missing"):
        for p in view["queue"]:
            if (p["condition"] == cid and not p.get("general") and p["status"] == foods.MISSING
                    and not any(terms.equivalent(p["name"], t["name"]) for t in targets)
                    and not any(terms.equivalent(p["name"], x) for x in exclude)):
                targets.append(dict(name=p["name"], type=p["type"], target=p.get("target", "Ingredient"), saved=False))
    if not targets and (focus or (links and allergens.trigger(row)) or scope not in ("all", "selected", "food_missing")):
        return None
    if (trigger := allergens.trigger(row)) and not focus and not any(
            terms.equivalent(trigger, n) for n in exclude+[t["name"] for t in targets]):
        targets.append(dict(name=trigger, type="Avoid", target="Allergen", saved=False))
    return targets, exclude


def _related_allergy_sources(row, rows):
    """Use public titles on related allergy records to find articles, never as proof."""
    def topics(title):
        words = set(re.findall(r"[a-z]+", title.lower()))
        families = ({"fish", "shellfish", "seafood"}, {"nuts", "nut", "seeds"})
        return {i for i, family in enumerate(families) if words & family}

    hints = topics(" ".join(d.get("title","") for d in row.get("reference_details", {}).values()))
    if not hints:
        return {}
    return {url:d["title"] for other in rows.values() if other["active"] and allergens.trigger(other)
            for url,d in other.get("reference_details", {}).items()
            if url in other["references"] and url not in row["references"] and hints & topics(d.get("title",""))}


def plan(db, payload, actor, selected, rows, food, view, options, model, preview):
    options.update({k:payload.get(k, v) for k, v in DEFAULTS.items()})
    options.update(complete_food=True, discover=payload.get("discover", True))
    if any(type(options[k]) is not bool for k in DEFAULTS):
        raise ValueError("Invalid completion settings.")
    scope = payload["scope"]
    if scope in EVIDENCE_SCOPES:
        options["supporting"] = True
    if options["supporting"]:
        if scope not in EVIDENCE_SCOPES | {"selected","all","food_unverified","food_endorsed"} or payload.get("evidence_idea_id"):
            raise ValueError("Choose a supporting evidence scope.")
        options.update(fallback=False, preserve=True)
    if options["local_only"]:
        options.update(passages=True, fallback=False, usd=None)
    cutoff = time.time()-monitor._read(db)["review_days"]*86400
    idea_id = payload.get("evidence_idea_id")
    if idea_id:
        idea = next((p for p in view["queue"] if p["id"] == idea_id and p.get("general")
                     and p["condition"] == selected[0] and p.get("search_name")), None)
        if not idea:
            raise ValueError("This suggestion is no longer available for a reference search. Refresh the queue.")
        name = general._validate(dict(general._candidate(idea), name=payload["evidence_food"]))["name"]
        definition = terms.definition(food, name)
        if definition and (definition["archived"] or any(l["id"] == definition["id"] for l in view["links"][idea["condition"]])):
            raise ValueError("That food is already linked or archived. Review the existing food first.")
        options.update(fallback=False, preserve=True, unchanged=False, passages=True, reclassify=True)
    tasks, skipped, reasons = [], {}, {}
    count = protected = 0
    for cid, row in rows.items():
        if not row["active"] or (scope == "selected" and cid not in selected):
            continue
        if scope == "food_unsuccessful":
            last = food.get("completion", {}).get(cid, {})
            if not (last.get("errors") or last.get("remaining", last.get("issues"))):
                continue
        if idea_id:
            candidate = general._candidate(idea)
            chosen = ([dict(name=name, type=candidate["type"], target=candidate["target"], saved=False)], [])
        else:
            chosen = _targets(row, view, scope, payload.get("restriction_id"), options)
        if chosen is None:
            continue
        items, exclude = chosen
        count += 1
        protected += len(exclude)
        articles = {}
        if options["existing"]:
            extra = {l["url"] for l in foods.links(food, cid) if foods.is_dietary_source(l)}
            for url in dict.fromkeys([*row["references"], *sorted(extra)]):
                if url in foods.approved_urls(row) or url in extra:
                    articles[url] = dict(origin="discovered" if url in extra else "admin")
                elif digest := foods.ai_source(db, row, url, cutoff, partial=options["partial"]):
                    articles[url] = dict(origin="ai", source_hash=digest)
                elif ((options["supporting"] or (options["discover"] and any(t.get("saved") for t in items)))
                      and foods.candidate_allowed(db, row, url)):
                    # Permission to evaluate public text does not verify any condition fields.
                    articles[url] = dict(origin="candidate")
                else:
                    skipped[cid] = skipped.get(cid, 0)+1
                    reason = "No current eligible review for this source"
                    reasons[reason] = reasons.get(reason, 0)+1
        # A free passage check can also show unreviewed article context without proposing it.
        previews = {}
        if options["existing"] and options["passages"] and allergens.trigger(row):
            for link in view["links"][cid]:
                name = view["definitions"][link["id"]]["name"]
                if (link["url"] in row["references"] and not link["passage"] and not link["approved"]
                        and any(t["name"] == name for t in items) and allergens.matches(row, name)):
                    previews[link["id"]] = dict(url=link["url"], name=name)
        context_urls = [url for url in row["references"] if previews and url not in articles]
        searches = options["searches"] if options["discover"] else 0
        fallback = (options["fallback"] and not foods.links(food, cid) and not general.pending(food, actor, row))
        if not articles and not previews and not searches and not fallback and not options["supporting"]:
            continue
        tasks.append(dict(id=cid, mode="restrictions", url="", origin="complete", options=options,
                          expand=not options["supporting"] and not idea_id and not payload.get("restriction_id") and scope in ("selected","all","food_missing"),
                          snapshot=library.revision(row), items=items, targets=[t["name"] for t in items],
                          exclude=exclude, articles=articles, previews=previews, context_urls=context_urls,
                          searches=searches, fallback=fallback, skipped_sources=skipped.get(cid,0),
                          calls=0 if options["local_only"] else len(articles)+searches+int(fallback), model=model,
                          indexes=discovery._configured("HEALTH_REFERENCE_DISCOVERY_INDEXES", 2),
                          urls=discovery._configured("HEALTH_REFERENCE_DISCOVERY_URLS", 100),
                          baseline=library.revision([foods.definitions(food), foods.links(food, cid)])))
        if idea_id:
            tasks[-1].update(idea_id=idea_id, idea_revision=library.revision(food["general_suggestions"][idea_id]))
        elif searches and items and allergens.trigger(row) and any(t.get("saved") for t in items):
            tasks[-1]["related"] = _related_allergy_sources(row, rows)
    result, tasks = preview(tasks, actor, scope, model, options, reasons, protected, count, skipped, 0)
    result.update(attached=sum(len(t["articles"]) for t in tasks), discovery=sum(t["searches"] for t in tasks))
    result["context_only"] = sum(len(t["context_urls"]) for t in tasks)
    result["candidate_sources"] = sum(a["origin"] == "candidate" for t in tasks for a in t["articles"].values())
    if scope == "food_questions":
        states = [link.get("evidence_state") for group in view["links"].values() for link in group]
        result["found"] = states.count("found")
        result["manual"] = states.count("manual")
    return result, tasks


def _candidates(task, row, food, articles):
    """Expand a condition scan without broadening an individual food or an allergy."""
    yield from task["items"]
    if not task["expand"]:
        return
    seen = task["targets"] + task["exclude"]
    if allergens.trigger(row):
        for name in allergens.subgroups(row):
            if not any(terms.equivalent(name, n) for n in seen):
                yield dict(name=name, type=foods.PENDING, target="Allergen")
        return
    # A definition supplies vocabulary only. The article still has to establish the link.
    text = source.normalize(" ".join(b["text"] for a in articles.values() for b in a["blocks"].values()))
    for d in foods.definitions(food).values():
        name = d["name"]
        if (d["archived"] or any(terms.equivalent(name, n) for n in seen)
                or not re.search(terms.term(name), text, re.I)):
            continue
        kinds = {l.get("target", "Ingredient") for links in food.get("links", {}).values()
                 for l in links if l["id"] == d["id"]}
        if len(kinds) == 1:
            yield dict(name=name, type=foods.PENDING, target=kinds.pop())


def _local(task, row, food, articles, report):
    """Use actual linked list/table introductions and the entire paragraph for qualifications."""
    found = []
    for target in _candidates(task, row, food, articles):
        name = target["name"]
        if dietary.MEDICINE.search(name) or (allergens.trigger(row) and not allergens.matches(row, name)):
            continue
        for url, article in articles.items():
            for matched, blocks in _contexts(article, row, name):
                passage = "\n".join(b["text"] for b in blocks)
                instructions = [dietary._instruction(s, matched) for s in dietary._sentences(blocks, matched)]
                instruction = next(filter(None, instructions), None)
                association = dietary.association_basis(row, name, blocks, article["title"])
                if not instruction and not association:
                    continue
                kind = target["type"]
                if task["options"]["reclassify"]:
                    if instruction:
                        kind = instruction
                    elif association == "Allergen association" and not any(
                            terms.equivalent(name, sub) for sub in allergens.subgroups(row)):
                        # Only combine() can validate this type, using a second instruction.
                        kind = "Avoid"
                item = dict(condition=row["id"], topic=article["topic"], url=url, destination=article["destination"],
                            title=article["title"], publisher=article["publisher"], source_hash=article["hash"],
                            time=article["time"], origin=article["origin"], model_verdict="supported",
                            pid=blocks[0]["pid"], citations=blocks, passage=passage)
                values = dict(name=name, type=kind, target="Allergen" if task["options"]["reclassify"] and allergens.matches(row, name)
                              else target["target"], explanation=passage)
                try:
                    dietary.validate_edit(item, values, food, row, extracting=True)
                    if item["verdict"] == foods.MISSING and instruction and task["options"]["reclassify"]:
                        if dietary.review_option(item, food, row):
                            dietary.validate_edit(item, dict(values, type="Review"), food, row, extracting=True)
                    if association == "Allergen association" and not instruction and item["target"] == "Allergen":
                        allergens.combine(item, articles, row, food)
                    if association and item["verdict"] == foods.MISSING and not instruction:
                        dietary.validate_edit(item, dict(values, type=foods.PENDING), food, row, extracting=True)
                except ValueError as exc:
                    report["issues"].append(str(exc))
                    continue
                found.append(item)
    return found


def _contexts(article, row, name):
    seen = set()
    for term in allergens.names(row, name):
        for blocks, _ in resolution._contexts(article, term, (), row):
            key = tuple(b["pid"] for b in blocks)
            if key not in seen:
                seen.add(key)
                yield term, blocks


def _remaining(task, findings):
    covered = [p["name"] for p in findings if p["verdict"] in (foods.CONFLICT, foods.WAITING)]
    return [name for name in task["targets"] if not any(terms.equivalent(name, t) for t in covered)]


def _merge(found):
    groups = {}
    for item in found:
        name = next((n for n in groups if terms.equivalent(n, item["name"])), item["name"])
        groups.setdefault(name, []).append(item)
    for group in groups.values():
        best = min(group, key=lambda i: (i["verdict"] != foods.WAITING, i["type"] == foods.PENDING, bool(i.get("guidance")),
                                         i["basis"] == "Mention only", len(i["citations"])))
        conflict = next((i for i in group if i["verdict"] == foods.CONFLICT or (
            i["verdict"] == foods.WAITING and i["type"] in foods.TYPES and i["type"] != best["type"])), None)
        if conflict:
            best.update(verdict=foods.CONFLICT, reason="Conflicting dietary instructions. Compare both excerpts.",
                        conflict_evidence={k:conflict[k] for k in ("url", "pid", "passage", "type", "verdict")})
        yield best


def _check(task, row, rows, food):
    if task.get("idea_id") and task["idea_revision"] != library.revision(
            food.get("general_suggestions", {}).get(task["idea_id"])):
        raise ValueError("The AI suggestion changed during review. Refresh the queue.")
    if rows.get(row["id"]) != row or task["baseline"] != library.revision(
            [foods.definitions(food), foods.links(food, row["id"])]):
        raise ValueError("The condition or restrictions changed during review. Refresh and try again.")


def _awaiting(task, queue):
    return sum(1 for p in queue if p["condition"] == task["id"] and not p.get("general")
               and p.get("eligible") and any(terms.equivalent(p["name"], t) for t in task["targets"]))


def _save(task, row, actor, articles, found, fingerprint, report, previews):
    cid = row["id"]
    options = task["options"]
    with workspace_write_lock("health_condition_library", lock_root=library._path().parent / ".locks"):
        rows, overrides, categories, kinds, food = library._read(with_food=True)
        _check(task, row, rows, food)
        food.setdefault("sources", {}).setdefault(cid, {}).update(articles)
        proposals = food.setdefault("proposals", {})
        sources = foods._sources(rows, food)
        index = foods.ingredients.index(actor) if options["match"] else {}
        for item in _merge(found):
            definition = terms.definition(food, item["name"])
            if definition and definition["archived"]:
                continue
            current = next((l for l in foods.links(food, cid) if definition and l["id"] == definition["id"]), None)
            if current:
                previous = current.get("association_proof" if item["type"] == foods.PENDING else "proof", {})
                if (previous and previous["source_hash"] == item["source_hash"] and
                        previous["topic"] == item["topic"] and previous["definition"] == item["definition"]
                        and (item["type"] == foods.PENDING or current["type"] == item["type"])
                        and foods._current(row, previous, definition, sources)):
                    continue
            prior = [p for p in proposals.values() if p["condition"] == cid and terms.equivalent(p["name"], item["name"])]
            if any(foods.already_reviewed(p, item) for p in prior):
                continue
            if any(p.get("closed") == "dismissed" and not p.get("ai_resolution")
                   and p["type"] == item["type"] and p["topic"] == item["topic"]
                   and p["passage"] == item["passage"] and p.get("guidance", {}).get("passage") ==
                   item.get("guidance", {}).get("passage") for p in prior):
                continue
            pending = [p for p in prior if not p.get("closed")]
            if any(all(p.get(k) == item.get(k) for k in (
                        "type", "target", "url", "source_hash", "topic", "baseline", "definition",
                        "passage", "verdict", "origin", "explanation"))
                   and all(p.get("guidance", {}).get(k) == item.get("guidance", {}).get(k)
                           for k in ("url","source_hash","pid","passage","origin"))
                   and foods._current(row,p,definition,sources) for p in pending):
                report["kept"] = report.get("kept",0) + 1
                continue
            if any((p.get("draft_by") and (options["supporting"] or p["draft_by"] != actor or p.get("approved_at")
                                         or (p["verdict"] != foods.MISSING and p["type"] != foods.PENDING)
                                         or item["verdict"] != foods.WAITING))
                   or p["verdict"] == foods.CONFLICT or
                   (p["verdict"] == foods.WAITING and (item["verdict"] == foods.MISSING or
                    (p["type"] in foods.TYPES and item["type"] == foods.PENDING))) for p in pending):
                report["issues"].append(item["name"]+" · Resolve the existing draft or evidence proposal first.")
                if item["verdict"] == foods.WAITING:
                    report["remaining"] += 1
                continue
            for p in pending:
                if p.get("draft_by") == actor:
                    item.update(draft_by=actor, held=True, original={k:p[k] for k in
                                ("name", "type", "explanation", "verdict", "pid", "url", "source_hash")})
                if p["verdict"] == foods.WAITING and p["type"] in foods.TYPES and p["type"] != item["type"]:
                    item.update(verdict=foods.CONFLICT, reason="The open proposal has a different instruction.",
                                conflict_evidence={k:p[k] for k in ("url", "pid", "passage", "type", "verdict")})
                p.update(closed="superseded", closed_at=foods.now())
            item.update(id=uuid4().hex, match=options["match"], derivatives=False, preserve=options["preserve"])
            if task.get("idea_id"):
                idea = food["general_suggestions"][task["idea_id"]]
                if any(terms.equivalent(item["name"], n) for n in (idea["name"], general._search_name(idea))):
                    item["source_idea"] = dict(id=idea["id"], revision=task["idea_revision"], name=item["name"])
            proposals[item["id"]] = item
            if index:
                report["matches"] += len(foods.ingredients.suggest(item, index, False))
            report["suggestions"].append(dict(name=item["name"], status=item["verdict"], reason=item["reason"],
                                               url=item["url"], pid=item["pid"], evidence=item["passage"], id=item["id"]))
        queue = {p["id"]:p for p in foods.catalog(rows, food, actor)["queue"]}
        if options["supporting"]:
            report["awaiting"] = _awaiting(task, queue.values())
        for suggestion in report["suggestions"]:
            item = queue[suggestion["id"]]
            suggestion.update(status=item["status"], reason=item["blocked_reason"] or item["reason"])
            if item["eligible"]:
                report["improved" if item["baseline"] != library.revision(None) else "new"] += 1
            elif item["status"] != foods.MISSING:
                report["issues"].append(item["name"]+" · "+suggestion["reason"])
                report["remaining"] += 1
        # A focused recheck should not clear previews for other foods in the same row.
        prior_previews = food.get("completion", {}).get(cid, {}).get("previews", {})
        for rid, preview in prior_previews.items():
            if rid not in task.get("previews", {}) and preview["time"] >= sources[2]:
                previews[rid] = preview
        food.setdefault("completion", {})[cid] = dict(fingerprint=fingerprint, time=time.time(),
                                                       remaining=report["remaining"], warnings=report["warnings"],
                                                       issues=report["issues"], errors=report["errors"],
                                                       previews=previews)
        library._write(overrides, categories, kinds, food)


def run(task, row, data, actor, checkpoint, cache, report, request, ask):
    options, cid = task["options"], row["id"]
    rows, _, _, _, food = library._read(with_food=True)
    _check(task, row, rows, food)
    report.update(new=0, improved=0, errors=[], warnings=[], remaining=0, skipped_sources=task.get("skipped_sources",0),
                  passages_found=0, context_found=0)
    if task.get("idea_id"):
        report["searched_food"] = task["targets"][0]
    pages, articles = {}, {}

    def add(url, page, info):
        if info.get("source_hash") and info["source_hash"] != page["source_hash"]:
            raise ValueError("Source changed since its condition review. Refresh that reference first.")
        if page.get("navigation_only") or not page.get("passages") or page.get("truncated"):
            raise ValueError("Incomplete article. Choose a readable, complete dietary reference.")
        pages[url] = page
        articles[url] = resolution.snapshot(page, info["origin"], time.time(), row)
        report["examined"] += 1

    def read(url):
        checkpoint()
        shared = cache.setdefault("dietary_pages", {})
        if url not in shared:
            if len(shared) >= 48:
                shared.pop(next(iter(shared)))
            shared[url] = source.dietary_view(source.fetch(url))
        return shared[url]

    context_pages = {}
    for url, info in task["articles"].items():
        try:
            context_pages[url] = read(url)
            add(url, context_pages[url], info)
        except (source.ReviewError, ValueError) as exc:
            report["skipped_sources"] += 1
            state = "Source changed" if isinstance(exc, ValueError) and info.get("source_hash") and (
                url in context_pages and context_pages[url]["source_hash"] != info["source_hash"]) else "Source unavailable"
            report["warnings"].append(state+" · "+url+" · "+str(exc))
            if state == "Source changed":
                report["changed_source"] = True
    for url in task.get("context_urls", []):
        try:
            context_pages[url] = read(url)
        except source.ReviewError as exc:
            report["warnings"].append("Source unavailable · "+url+" · "+str(exc))
    previews = {}
    if task.get("previews"):
        contexts = {url:resolution.snapshot(page, "context", time.time(), row) for url, page in context_pages.items()
                    if not page.get("navigation_only") and not page.get("truncated")}
        guide = allergens.find_guidance(contexts)
        for rid, target in task["previews"].items():
            page = context_pages.get(target["url"])
            if page and (match := allergens.preview(row, target["name"], page)):
                previews[rid] = dict(match, reference=target["url"], name=target["name"], topic=foods.topic(row),
                                     time=time.time())
                if guide:
                    previews[rid]["guidance"] = {k:guide[0][k] for k in ("url","pid","publisher","passage","source_hash")}
    report["context_found"] = sum(len(v["citations"]) for v in previews.values())
    last = food.get("completion", {}).get(cid, {})
    key = library.revision([actor, dietary.EVIDENCE_VERSION, task, {u:p["source_hash"] for u,p in context_pages.items()}])
    if (options["unchanged"] and not report["warnings"] and last.get("fingerprint") == key
            and not last["errors"] and last["time"] > time.time()-86400):
        report.update(unchanged=True, remaining=last.get("remaining",0), outcome="Unchanged")
        if options["supporting"]:
            report["awaiting"] = _awaiting(task, foods.catalog(rows,food,actor)["queue"])
        return dict(status="checked", suggestions=[])

    found = _local(task, row, food, articles, report) if options["passages"] else []

    def needs_more():
        if any(p["type"] == foods.PENDING for p in found):
            return True
        if task["targets"]:
            return bool(_remaining(task, found))
        return not any(p["verdict"] == foods.WAITING for p in found)

    def analyze(url):
        expand = task["expand"] and not allergens.trigger(row)
        if options["local_only"] or data.get("notice") or (not expand and not _remaining(task, found)):
            return
        page = pages[url]
        try:
            targets = [] if expand else _remaining(task, found)
            if targets and not any(re.search(terms.term(n), source.normalize(page["text"]), re.I)
                                   for t in targets for n in allergens.names(row,t)):
                return
            if options["passages"] and not re.search(r"\b(?:"+"|".join(dietary.VERBS.values())+
                    r"|avoided|limited|restricted|reduced|free|without|triggers?|triggered|worsen\w*|aggravat\w*|"
                    r"exacerbat\w*|intoleran\w*|allerg\w*|symptoms?|sensitiv\w*|dietary)\b", page["text"], re.I):
                return
            prompt = request(dict(task, targets=targets), row, page)
            if not prompt["passages"]:
                return
            output = ask(task, prompt, data, actor, checkpoint)
            # The model may cite only the original IDs actually sent in this bounded window.
            window = dict(page, passages={k:page["passages"][k] for k in prompt["passages"]})
            items = dietary.extract(output, window, row, url, food, set(), articles[url]["time"],
                                     report["rejected"], articles[url]["origin"], only=targets if task.get("idea_id") else (),
                                     article=articles[url] if allergens.trigger(row) else None)
            for p in items:
                existing = next((t for t in task["items"] if terms.equivalent(t["name"], p["name"])), None)
                if (not expand and not existing) or any(terms.equivalent(n, p["name"]) for n in task["exclude"]):
                    continue
                if existing and not options["reclassify"] and p["type"] != foods.PENDING and (
                        p["type"], p["target"]) != (existing["type"], existing["target"]):
                    continue
                if allergens.trigger(row) and not allergens.matches(row, p["name"]):
                    continue
                if options["reclassify"] and allergens.matches(row, p["name"]):
                    p["target"] = "Allergen"
                p.update(model=task["model"], destination=page["url"])
                resolution.recheck(p, row, food, articles, actor, initial=True)
                if p["verdict"] == foods.MISSING and p["basis"] == "Mention only":
                    continue
                found.append(p)
        except ValueError as exc:
            report["errors"].append(str(exc))

    for url in sorted(pages, key=lambda u:-sum(bool(re.search(terms.term(t), source.normalize(pages[u]["text"]), re.I))
                                               for t in task["targets"])):
        analyze(url)
    if task["searches"] and needs_more() and not data.get("notice"):
        targets = _remaining(task, found) or task["targets"]
        context = dict(assessment=dict(sources=[], unresolved=[]), dietary=True, index_links=cache,
                       extended_dietary=True, warnings=[], related=task.get("related", {}),
                       indexes=task["indexes"], urls=task["urls"], refresh=[], exclude=list(pages),
                       linked=[link for p in pages.values() for link in p.get("related_links", [])],
                       dietary_targets=targets,
                       require_target=bool(task.get("idea_id") or (targets and (options["supporting"] or allergens.trigger(row)))),
                       allergen_guidance=bool(allergens.trigger(row)))
        if context["allergen_guidance"]:
            context["linked"].append("https://medlineplus.gov/foodallergy.html")
        candidates, failed = discovery._search(row, context, checkpoint)
        report["skipped_sources"] += context.get("skipped",0) + max(0,len(candidates)-task["searches"])
        if failed:
            report["skipped_sources"] += failed
            report["warnings"].extend(context["warnings"] or ["Some linked articles could not be read."])
        extra = []
        for page in candidates[:task["searches"]]:
            if page["url"] in pages:
                continue
            try:
                add(page["url"], page, dict(origin="discovered"))
            except ValueError as exc:
                report["warnings"].append("Source unavailable · "+str(exc))
                report["skipped_sources"] += 1
                continue
            extra.append(page["url"])
        report["discovered"] = len(extra)
        if extra and options["passages"]:
            found = [i for i in found if i.get("model")] + _local(task, row, food, articles, report)
        for url in extra:
            analyze(url)

    report["remaining"] = len(_remaining(task, found)) if task["targets"] else int(needs_more())
    report["passages_found"] = len({(ref["url"], block["pid"]) for p in found if p["verdict"] == foods.WAITING
                                    for ref in (p, p.get("guidance", {})) for block in ref.get("citations", [])})
    if task.get("idea_id") and not found and not (data.get("notice") or report["errors"] or report["rejected"] or report["warnings"]):
        report["no_evidence"] = True
        return dict(status="checked", suggestions=[])
    if report["remaining"] and previews:
        report["issues"].append("Source context found. Open the food to review the passage and its reference.")
    elif report["remaining"] and articles:
        report["issues"].append("Additional dietary guidance required. Check the food, audience and proposed action.")
    report["issues"].extend(report["warnings"] + report["errors"])
    checkpoint()
    _save(task, row, actor, articles, found, key if not report["rejected"] and not report["warnings"] and not data.get("notice") and not (
        task["fallback"] and not found) else None, report, previews)
    if task["fallback"] and not found and not data.get("notice"):
        fallback = dict(task, origin="general")
        output = ask(fallback, {"condition":row["name"], "type":row["kind"]}, data, actor, checkpoint)
        general.store(fallback, row, output, actor, report)
    if report["errors"] and not report["suggestions"] and not report["passages_found"]:
        report["outcome"] = "Technical failure"
        return dict(error=report["errors"][0])
    report["outcome"] = ("Awaiting administrator approval" if report.get("awaiting") or report["improved"] or report["new"] else
                         "Source changed" if report.get("changed_source") else
                         "Source unavailable" if not articles and report["warnings"] else
                         "Supporting evidence found" if report["passages_found"] else
                         "Additional evidence needed" if report["suggestions"] or previews or report["rejected"] else
                         "No relevant dietary guidance found")
    return dict(suggestions=report["suggestions"], retry=bool(report["errors"]),
                status="partial" if report["warnings"] or report["errors"] or report["rejected"] or (
                    report["suggestions"] and report["remaining"]) else "checked")
