"""Administrator-initiated discovery and revalidation. Candidates never edit a library row."""
import json
import os
import re
import time
from urllib.parse import urlsplit

from PushShoppingList.services import condition_library as library
from PushShoppingList.services import condition_food_terms
from PushShoppingList.services import health_reference_ai as ai, health_reference_reviews as reviews
from PushShoppingList.services import health_reference_combined as combined, health_reference_source as source
from PushShoppingList.services import health_reference_reconciliation as reconciliation
from PushShoppingList.services import health_reference_policy as policy

MAX_CANDIDATES = 3
LIFETIME = 1800

# Public article leads for the built-in allergies. PMC URLs are opaque numbers.
# These give the reader a place to look, never a passage or verification decision.
ALLERGY_ARTICLES = {
    "almond allergy": "9358727",
    "brazil nut allergy": "3827886",
    "cashew allergy": "13429350",
    "celery allergy": "10788074",
    "clam allergy": "4564582",
    "egg allergy": "2540766",
    "fish allergy": "11250208",
    "hazelnut allergy": "11724246",
    "lobster allergy": "11250208",
    "lupin allergy": "3943371",
    "macadamia nut allergy": "11192167",
    "milk allergy": "3218082",
    "peanut allergy": "2351952",
    "pecan allergy": "10516310",
    "pine nut allergy": "3723588",
    "pistachio allergy": "10516310",
    "sesame allergy": "7004863",
    "shellfish allergy": "11250208",
    "shrimp allergy": "12486353",
    "soy allergy": "3667338",
    "squid allergy": "11758901",
    "tree nut allergy": "9358727",
    "walnut allergy": "8142770",
    "wheat allergy": "13276968",
}


def _configured(key, limit):
    values = re.split(r"[,\s]+", os.environ.get(key, "").strip())
    accepted = []
    for value in values:
        try:
            accepted.append(library._url(value))
        except ValueError:
            continue
    return list(dict.fromkeys(accepted))[:limit]


def _context(db, row, actor, assessment=None):
    assessment = assessment or combined.assess(db, row)
    urls = _configured("HEALTH_REFERENCE_DISCOVERY_URLS", 100)
    indexes = _configured("HEALTH_REFERENCE_DISCOVERY_INDEXES", 2)
    model = ai.model()
    limits = policy.active(db, model)
    linked, refresh = [], []
    for src in assessment["sources"]:
        if src["state"] != "current":
            continue
        report = reviews.latest(db, row, src["url"])[2]
        # Older reviews did not retain link candidates. Only request them during search.
        if "related_links" not in report:
            refresh.append(src["url"])
        else:
            linked.extend(report["related_links"])
    scope = library.revision([actor, row["id"], reviews.condition_hash(row), ai.VERSION, ai.VALIDATOR_REVISION,
                              model, limits, urls, indexes,
                              [(s.get("review_id", s["event_id"]), reviews.snapshot(row, s["url"]))
                               for s in assessment["sources"]]])
    return dict(assessment=assessment, scope=scope, urls=urls, indexes=indexes, model=model,
                linked=linked, refresh=refresh[:2], limits=limits)


def _preview(context, action):
    assessment = context["assessment"]
    model = context["model"]
    # A current source is fetched again and incurs AI cost only if it changed.
    count = (min(context["limits"]["searches"], 6 - len(assessment["sources"]),
                 MAX_CANDIDATES if context["indexes"] or context["refresh"] else
                 len(set(context["urls"] + context["linked"]))) if action == "discover"
             else len(assessment["sources"]))
    estimate = ai.estimate(model)
    return dict(max_sources=count, **policy.preview(context["limits"], model, count), model=model,
                cost=round(estimate * count, 4) if estimate is not None else None,
                token=library.revision([context["scope"], action, count, estimate]))


def _search(row, context, checkpoint=None):
    assessment = context["assessment"]
    excluded = set(row["references"]) | {s.get("destination") for s in assessment["sources"]}
    excluded.update(context.get("exclude", ()))
    pool = dict.fromkeys(context["urls"] + context["linked"], "")
    additional = context.get("additional") and not context.get("dietary")
    allergy = additional and row["kind"] == "Food allergy"
    article = ALLERGY_ARTICLES.get(row["name"].casefold()) if allergy else None
    if article:
        pool[f"https://pmc.ncbi.nlm.nih.gov/articles/PMC{article}/"] = row["name"]
    if allergy:
        pool["https://medlineplus.gov/ency/article/000817.htm"] = "Food allergy"
        pool["https://www.fda.gov/food/food-labeling-nutrition/food-allergies"] = "Food allergies"
    related = context.get("related", {})
    pool.update(related)
    failures = 0
    for url in context["refresh"]:
        if checkpoint:
            checkpoint()
        try:
            pool.update(dict.fromkeys(source.fetch(url).get("related_links", []), ""))
        except source.ReviewError:
            failures += 1
    # One-hop links already passed the trusted publisher and topic filters.
    # Their paths may be article numbers, with no condition name in the URL.
    related_pages = set(pool)

    def add_index(index):
        nonlocal failures
        cache = context.get("index_links", {})
        if checkpoint:
            checkpoint()
        if index not in cache:
            try:
                cache[index] = source.fetch(index, include_links=True)["links"]
            except source.ReviewError:
                cache[index] = None
        if cache[index] is None:
            failures += 1
        else:
            pool.update(cache[index])
        excluded.add(index)

    for index in context["indexes"]:
        add_index(index)
    terms = " ".join([row["name"], *row["aliases"], *row["abbreviations"]])
    # Publisher slugs typically collapse possessives ("Crohn’s" -> "crohns").
    keywords = set(re.findall(r"\w+", re.sub(r"['’]", "", terms.lower())))
    keywords -= {"and", "of", "the", "disease", "disorder", "syndrome"}
    trigger = ai.evidence._trigger(row)
    missing = {w.lower() for c in assessment["unresolved"] for w in re.findall(r"\w+", c["claim"])
               if len(w) > 3}
    fields = {gap["field"] for gap in assessment["unresolved"]}
    if "category" in fields:
        for hint in ai.evidence.CATEGORY_TERMS.get(row["category"].casefold(), ()):
            missing.update(hint.split())
    if any(g["field"] == "description" and ai.evidence.is_duration(g["claim"]) for g in assessment["unresolved"]):
        missing.update(("diagnosis", "criteria", "evaluation", "duration"))

    def score(url):
        label = re.sub(r"['’]", "", (urlsplit(url).path + " " + pool[url]).lower().replace("-", " "))
        words = set(re.findall(r"\w+", label))
        if context.get("dietary"):
            dietary = words & {"eating", "diet", "nutrition", "foods", "treatment", "allergens",
                               "dietary", "avoid", "limit", "labeling", "triggers", "management", "dietaryguidelines"}
            if not words & keywords and url not in context["urls"] and url not in context["linked"] and url not in related:
                return 0
            exact = any(re.search(condition_food_terms.term(t), label, re.I)
                        for t in context.get("dietary_targets", []))
            guide = context.get("allergen_guidance") and re.search(r"food ?allerg(?:y|ies)", label)
            return (6 * len(dietary) + len(words & keywords) + int(url in context["urls"]) + 12 * exact
                    + 5 * bool(guide) + 10 * (url in related))
        if url not in context["urls"] and ((trigger and not trigger.search(label)) or not keywords & words):
            if additional and url in related_pages and not words & {"quiz", "videos", "lab"}:
                return 2 if re.search(r"food ?allerg(?:y|ies)", label) else 1
            return 0
        priority = 5 if words & {"definition", "facts", "overview"} else 2 if words & {"diagnosis", "causes"} else 0
        return (len(keywords & words) * 3 + len(missing & words) + int(url in context["urls"]) + priority
                + 8 * bool(trigger and trigger.search(label)))

    eligible = [url for url in pool if url not in excluded and score(url)]
    # A one-hop link without a matching topic should not displace the normal
    # health directory fallback. The allergy search already has topic pages.
    only_related = additional and not allergy and not any(score(url) >= 3 for url in eligible)
    if "index_links" in context and (not eligible or only_related):
        # Use the same public directory for everyone. No condition names or
        # private draft values are transmitted in search requests.
        fallback = "https://medlineplus.gov/" + ("foodallergy.html" if trigger else "all_healthtopics.html")
        if fallback not in context["indexes"]:
            add_index(fallback)
            eligible = [url for url in pool if url not in excluded and score(url)]
    pages = []
    selected = sorted(eligible, key=score, reverse=True)[:5]
    # Cache only public pages within this job. Assess the citations for every
    # condition independently, even when several conditions share a source.
    shared = context.get("index_links", {}).setdefault("condition_pages", {}) if additional else {}
    for url in selected:
        if checkpoint:
            checkpoint()
        try:
            cache = context.get("index_links", {}).setdefault("dietary_pages", {}) if context.get("extended_dietary") else {}
            if url in shared and shared[url] is None:
                failures += 1
                continue
            page = shared.get(url) or cache.get(url) or source.fetch(url)
            if additional and len(shared) < 32:
                shared[url] = page
        except source.ReviewError as exc:
            if additional and len(shared) < 32:
                shared[url] = None
            failures += 1
            if "warnings" in context:
                context["warnings"].append(f"{urlsplit(url).hostname} · {exc}")
            continue
        if context.get("extended_dietary"):
            page = source.dietary_view(page)
            if len(cache) < 48:
                cache[url] = page
            if page.get("truncated") or page.get("navigation_only") or not page.get("title"):
                if "warnings" in context:
                    context["warnings"].append("Source unavailable · "+url+" · Incomplete or unreadable article.")
                failures += 1
                continue
        if page["url"] in excluded or not page["title"] or page["truncated"] or page.get("navigation_only"):
            continue
        excluded.add(page["url"])
        # Search results, anchors and snippets never count as evidence. Rank actual pages.
        if additional:
            if ai.evidence.assess("relevance", "supported", row, page["passages"], page)["status"] != "supported":
                continue
        elif not ai.evidence._named(page["text"], row) and not (
                context.get("allergen_guidance") and re.search(r"\ballerg(?:ies|y|ens?|ic)\b", page["text"], re.I)):
            continue
        if context.get("dietary"):
            headings = " ".join(p["text"] for p in page["passages"].values() if p["kind"] in source.HEADINGS)
            diet = r"\b(?:diet\w*|food\w*|eating|nutrition\w*|labeling|triggers?|allergens?|treatment)\b"
            targets = [t for t in context.get("dietary_targets", [])
                       if re.search(condition_food_terms.term(t), source.normalize(page["text"]), re.I)]
            if context.get("require_target"):
                if targets:
                    pages.append((score(url) + 10 * bool(re.search(diet, headings, re.I)), page))
                elif context.get("allergen_guidance"):
                    from PushShoppingList.services import condition_food_allergens
                    if any(condition_food_allergens.guidance([p]) for p in page["passages"].values()):
                        pages.append((-1, page))
                continue
            if re.search(diet, page["text"], re.I) or (targets and re.search(
                    r"\b(?:avoid|remove|exclude|limit|reduce|restrict|eliminate)\b", page["text"], re.I)):
                pages.append((score(url) + 10 * bool(re.search(diet, headings, re.I)) + 12 * len(targets), page))
            continue
        candidates = ai.evidence.duration_candidates(row, page["passages"], page)
        fills_duration = any(g["field"] == "description" and
                             ai.evidence.independent_durations(row, page, g["claim"], candidates)
                             for g in assessment["unresolved"])
        # Rank actual matches for the open claims. These scores never verify a record.
        covered = set()
        for field in fields:
            local = ai.evidence.assess(field, "supported", row, page["passages"], page)
            if local["status"] != "conflict":
                covered.update((field, c["claim"]) for c in local["supported_claims"])
        matched = sum((g["field"], g["claim"]) in covered for g in assessment["unresolved"])
        if allergy and not matched:
            continue
        rank = score(url) + 20 * fills_duration + 10 * matched + 6 * bool(ai.evidence._named(page["title"], row))
        pages.append((rank, page))
    if context.get("extended_dietary"):
        context["skipped"] = max(0, len(selected) - len(pages) - failures)
    return [page for _, page in sorted(pages, key=lambda item: -item[0])], failures


def _candidate(row, context, report):
    if (not report.get("checks") or not report.get("article_title") or report.get("error") or report.get("problems")
            or not report.get("accessible") or not report.get("source_hash")
            or report.get("reference_id") != library.revision(report.get("destination"))
            or any(c.get("status") == "conflict" for c in report.get("checks", {}).values())
            or report.get("version") != ai.VERSION or report.get("model") != context["model"]
            or report.get("truncated") or report.get("overall") == "conflict"):
        return None
    # Apply the same compatibility and passage checks as an attached reference.
    src = dict(passages={})
    fields = combined.targets(row)
    combined.include(row, report, fields, src)
    gaps = context["assessment"]["unresolved"]
    resolved = [g for g in gaps if any(c["claim_id"] == g["claim_id"] and c["support"]
                                      for c in fields[g["field"]])]
    if not resolved or not fields["relevance"][0]["support"]:
        return None
    pids = {pid for g in resolved for c in fields[g["field"]] if c["claim_id"] == g["claim_id"]
            for link in c["support"] for pid in link["passage_ids"]}
    resolved_ids = {g["claim_id"] for g in resolved if g["field"] == "description"}
    durations = [d for c in fields["description"] if c["claim_id"] in resolved_ids
                 for link in c["support"] if link.get("verified_by") == "backend" for d in link["duration_evidence"]]
    return dict(id=report["id"], url=report["destination"], title=report["article_title"],
                duration_evidence=durations,
                publisher=report["publisher"], source_date=report["source_date"], resolves=resolved,
                passages={pid: src["passages"][pid] for pid in sorted(pids)})


def _recheck_overflow(row, report):
    """Recheck a pending v8 suggestion using only independently verified, retained evidence.

    The original diagnostics contain truncated ID lists, never usable as evidence.
    Leave the discovery event intact. Approval still refetches and compares every passage.
    """
    problems = report.get("problems", {})
    checks = report.get("checks", {})
    if (report.get("version") != "8" or "validator_revision" in report or not problems
            or report.get("overall") != "partial" or report.get("content_status") != "partial"
            or any(d.get("stage") != "validation" for d in report.get("diagnostics", []))
            or not problems.keys() <= {"relevance", "category"}
            or any(v != "Too many cited passages." for v in problems.values())
            or not report.get("accessible") or report.get("truncated")
            or report.get("reference_id") != library.revision(report.get("destination"))
            or set(checks) != set(ai.CHECKS) - problems.keys()
            or any(c["status"] != "supported" for c in checks.values())
            or checks["name"]["evidence_type"] != "exact_match"):
        return report
    page = dict(title=report["article_title"], url=report["destination"],
                source_hash=report["source_hash"], passages=report["citations"])
    repaired = dict(checks)
    diagnostics = list(report["diagnostics"])
    for field in problems:
        issues = [d for d in diagnostics if d["field"] == field]
        if not issues or any(d.get("verdict") != "supported" or d["reason"] != problems[field] for d in issues):
            return report
        witness = checks["name" if field == "relevance" else "description"]
        ids = list(dict.fromkeys(pid for c in witness["supported_claims"] for pid in c["passage_ids"]))
        if not ids or not set(ids).issubset(witness["passage_ids"]):
            return report
        try:
            passages = ai._resolve(dict(passage_ids=ids), page, limit=ai.FIELD_LIMIT)
        except ai.EvidenceError:
            return report
        if field == "relevance" and not any(p["text"] == page["title"] for p in passages.values()):
            return report
        result = ai.evidence.assess(field, "supported", row, passages, page)
        if result["status"] != "supported" or len(result["supported_claims"]) != 1:
            return report
        result["supported_claims"][0]["claim_id"] = ai.evidence.claim_targets(row, field)[0]["claim_id"]
        repaired[field] = dict(result, passage_ids=ids, unsupported_claim_ids=[])
        diagnostics.append(dict(stage="comparison", field=field, passage_ids=ids,
                                reason="Rechecked locally against verified citations from this article."))
    updated = dict(report, checks=repaired, problems={}, diagnostics=diagnostics, status="ai",
                   rechecked_fields=sorted(problems),
                   attention=False, content_status="supported", validator_revision=ai.VALIDATOR_REVISION)
    updated.pop("error", None)
    updated["overall"] = reconciliation.overall(updated)
    updated["summary"] = reconciliation.summary(updated, row["name"])
    return updated


def _pending(db, row, actor, context):
    # A separate condition ID isolates suggestions from saved and draft reviews until approval.
    key = "candidate-" + context["scope"]
    # Limit usable suggestions, not search history. A later search can check different URLs.
    # The newest decision or failure for a URL must still supersede all its older results.
    seen, count = set(), 0
    for entry in db.execute("""SELECT * FROM reviews WHERE condition_id=? AND actor=? AND mode='discovery'
                              AND finished>? ORDER BY id DESC""", (key, actor, time.time() - LIFETIME)):
        if entry["url"] in seen:
            continue
        seen.add(entry["url"])
        if entry["decision"] is not None or entry["condition_hash"] != reviews.condition_hash(row):
            continue
        report = _recheck_overflow(row, dict(json.loads(entry["outcome"]), id=entry["id"]))
        if report.get("validator_revision") == 2 and report.get("citations"):
            page = dict(url=report["destination"], title=report["article_title"], source_hash=report["source_hash"],
                        passages=report["citations"], truncated=report.get("truncated"))
            recovered = reviews.recheck_duration(row, report, page)
            if recovered:
                # No additional paid attempts. Preserve the original count and metadata proposals.
                report.update({k: v for k, v in recovered.items() if k not in ("attempts", "suggestions")})
                report["validator_revision"] = ai.VALIDATOR_REVISION
                report["status"] = "partial" if report["attention"] else "ai"
                report["overall"] = reconciliation.overall(report)
                report["summary"] = reconciliation.summary(report, row["name"])
        proposal = _candidate(row, context, report)
        if proposal:
            yield proposal, report
            count += 1
            if count >= context["limits"]["searches"]:
                break


def history(db, row, actor, context):
    """Keep proposals findable even when a later review changes the search key."""
    seen = set(row["references"]) | {s.get("destination") for s in context["assessment"]["sources"]}
    ready = {p["id"] for p, _ in _pending(db, row, actor, context)}
    for entry in db.execute("""SELECT * FROM reviews WHERE mode='discovery' AND actor=? AND finished IS NOT NULL
                             AND (condition_hash=? OR json_extract(outcome,'$.candidate_for')=?)
                             ORDER BY id DESC""", (actor, reviews.condition_hash(row), row["id"])):
        report = dict(json.loads(entry["outcome"]), id=entry["id"])
        if (entry["url"] in seen or report.get("candidate_for") not in (None, row["id"])):
            continue
        seen.add(entry["url"])
        if entry["decision"]:
            continue
        matches = entry["condition_hash"] == reviews.condition_hash(row)
        # Historical results are never evidence for the current combined status.
        proposal = _candidate(row, dict(context, model=report.get("model")), report) if matches and report.get("checks") else None
        if not proposal:
            continue
        proposal.update(ready=entry["id"] in ready, discovered=reviews.timestamp(entry["finished"]),
                        expired=entry["finished"] <= time.time() - LIFETIME)
        yield proposal, report


def refresh_candidate(row, actor, context, rid, dismiss=False):
    """Check the full source again and bind an unchanged proposal to the current assessment."""
    with reviews.database() as db:
        item = next(((p, r) for p, r in history(db, row, actor, context) if p["id"] == rid), None)
    if not item:
        raise library.StaleLibrary
    proposal, report = item
    url = proposal["url"]
    if not dismiss:
        try:
            page = source.fetch(url)
        except source.ReviewError as exc:
            raise ValueError(str(exc)) from None
        if (page["url"] != url or report["source_hash"] != page["source_hash"]
                or report["model"] != context["model"] or page["truncated"]
                or any(page["passages"].get(k) != p for k, p in report["citations"].items())):
            raise ValueError("The article or model changed. Run Resolve Verification Gaps again.")
        if report.get("validator_revision") != ai.VALIDATOR_REVISION or report.get("rechecked_fields"):
            checks = ai.replay_checks(row, page, report)
            if set(checks) != set(ai.CHECKS):
                raise ValueError("Earlier evidence needs a new review. Run Resolve Verification Gaps.")
            report.update(checks=checks, validator_revision=ai.VALIDATOR_REVISION, suggestions=[])
            report.pop("rechecked_fields", None)
            report.update(content_status="supported", attention=False, status="ai")
            report["overall"] = reconciliation.overall(report)
            report["summary"] = reconciliation.summary(report, row["name"])
        # Recheck supported claims against the full article for opposing passages.
        for gap in proposal["resolves"]:
            field = gap["field"]
            match = ai.evidence.assess(field, "supported", row, page["passages"], page)
            if match["status"] == "conflict":
                raise ValueError("Conflicting passages require administrator review.")
    with reviews.database() as db:
        db.execute("BEGIN IMMEDIATE")
        if (_context(db, row, actor)["scope"] != context["scope"]
                or not any(p["id"] == rid for p, _ in history(db, row, actor, context))):
            raise library.StaleLibrary
        now = time.time()
        decision = dict(at=reviews.timestamp(now), actor=actor, proposal="dismissed" if dismiss else "revalidated")
        db.execute("UPDATE reviews SET decision=? WHERE id=?", (json.dumps(decision), rid))
        if not dismiss:
            report.pop("id")
            report.update(candidate_for=row["id"], previous_review=rid, attempts=0, calls=[])
            db.execute("""INSERT INTO reviews
                (condition_id,url,condition_hash,snapshot,actor,mode,started,finished,outcome)
                VALUES(?,?,?,?,?,'discovery',?,?,?)""",
                ("candidate-" + context["scope"], url, reviews.condition_hash(row),
                 reviews.snapshot(row, url), actor, now, now, json.dumps(report)))


def _discover(row, actor, context, *, budget=None, limit=None, covered=()):
    pages, failures = _search(row, context, budget.checkpoint if budget else None)
    attempts = reviewed = 0
    inconclusive = conflict = False
    failed_checks = set()
    if limit is None:
        limit = _preview(context, "discover")["max_sources"]
    remaining = {(g["field"], g["claim_id"]) for g in context["assessment"]["unresolved"]} - set(covered)
    for page in pages:
        if reviewed >= limit or not remaining or (budget and (budget.blocked or conflict)):
            break
        if budget:
            budget.data["activity"] = "Evaluating supporting references"
            budget.checkpoint()
        url = page["url"]
        proposed = dict(row, id="candidate-" + context["scope"], candidate_for=row["id"],
                        references=[url], reference_details={})
        # Respect dismissals and avoid paying again for the same unhelpful article.
        with reviews.database() as db:
            previous = next(reviews.events(db, proposed, url, 1), None)
        if previous and previous["time"] > time.time() - LIFETIME:
            if previous.get("decision"):
                continue
            if (previous.get("source_hash") == page["source_hash"] and not previous.get("error")
                    and not previous.get("problems") and previous.get("validator_revision") == ai.VALIDATOR_REVISION):
                conflict |= previous.get("overall") == "conflict"
                inconclusive |= previous.get("checks", {}).get("relevance", {}).get("status") == "supported"
                continue
        result = reviews.run(proposed, url, actor, mode="discovery", fetched_page=page, reserve=budget,
                             approved_policy=(context["model"], context["limits"]))
        reviewed += 1
        attempts += result.get("attempts", 0)
        if result.get("error") or result.get("problems"):
            failures += 1
            failed_checks.update(k for k in result.get("problems", {}) if k in ai.CHECKS)
        # Stop as soon as one candidate supplies all outstanding claims.
        proposal = _candidate(row, context, result)
        conflict |= result.get("overall") == "conflict"
        inconclusive |= result.get("checks", {}).get("relevance", {}).get("status") == "supported"
        if proposal:
            remaining.difference_update((g["field"], g["claim_id"]) for g in proposal["resolves"])
    return dict(failures=failures, attempts=attempts, reviewed=reviewed, failed_checks=sorted(failed_checks),
                inconclusive=inconclusive, conflict=conflict)


def _choose(row, actor, context, payload, accept):
    if type(payload.get("id")) is not int:
        raise ValueError("Choose a current suggestion.")
    with reviews.database() as db:
        selected = next(((p, r) for p, r in _pending(db, row, actor, context)
                         if p["id"] == payload.get("id")), None)
    if not selected:
        raise library.StaleLibrary
    proposal, report = selected
    url = proposal["url"]
    if accept:
        if len(row["references"]) >= 6 or url in row["references"]:
            raise ValueError("Check the reference limit and remove duplicates.")
        try:
            page = source.fetch(url)
        except source.ReviewError as exc:
            raise ValueError("Unable to recheck this source. " + str(exc)) from None
        if (page["url"] != url or page["source_hash"] != report["source_hash"]
                or any(page["passages"].get(pid) != p for pid, p in report["citations"].items())):
            raise ValueError("The suggested article changed. Dismiss this suggestion and search again.")
        if "description" in report.get("rechecked_fields", []):
            # Recheck the full text, including any opposing passages absent from the cache.
            candidates = ai.evidence.duration_candidates(row, page["passages"], page)
            for claim in report["checks"]["description"]["supported_claims"]:
                if claim.get("verified_by") != "backend":
                    continue
                proofs = ai.evidence.independent_durations(row, page, claim["claim"], candidates)
                if not any(p["passage_ids"] == claim["passage_ids"] for p in proofs):
                    raise ValueError("The full article could not confirm the duration. Review the source directly.")
        if report.get("rechecked_fields"):
            # An incomplete relevance check previously skipped aliases and abbreviations.
            reconciliation.reconcile(row, url, page, report)
    with reviews.database() as db:
        db.execute("BEGIN IMMEDIATE")
        if (_context(db, row, actor)["scope"] != context["scope"]
                or library.revision(library.records()) != payload["revision"]):
            raise library.StaleLibrary
        decision = dict(actor=actor, at=reviews.timestamp(time.time()), proposal="added_to_draft" if accept else "dismissed")
        if not db.execute("""UPDATE reviews SET decision=? WHERE id=? AND actor=? AND decision IS NULL
                             AND finished>?""", (json.dumps(decision), proposal["id"], actor,
                                                 time.time() - LIFETIME)).rowcount:
            raise library.StaleLibrary
        if accept:
            if db.execute("SELECT 1 FROM reviews WHERE condition_id=? AND url=? AND (finished IS NULL OR id>?)",
                          (row["id"], url, proposal["id"])).fetchone():
                raise library.StaleLibrary
            # Copy the checked outcome with original timestamp and provenance. Keep metadata as proposals.
            db.execute("""INSERT INTO reviews
                (condition_id,url,condition_hash,snapshot,actor,mode,started,finished,outcome,job)
                SELECT ?,url,condition_hash,snapshot,actor,'approved',started,finished,?,?
                FROM reviews WHERE id=?""", (row["id"], json.dumps({k: v for k, v in report.items() if k != "id"}),
                                             str(proposal["id"]), proposal["id"]))
    return dict(url=url, added=accept)


def handle(action, payload, actor):
    row, _ = reviews.draft(payload, actor, require_url=False)
    with reviews.database() as db:
        context = _context(db, row, actor)
        pending = [p for p, _ in _pending(db, row, actor, context)]
    assessment = context["assessment"]
    if action == "combined":
        return dict(assessment=assessment, proposals=pending,
                    configured=bool(context["urls"] or context["indexes"] or context["refresh"] or context["linked"]),
                    automatic=context["limits"]["automatic"],
                    budget=dict(model=context["model"], attempts=context["limits"]["attempts"],
                                searches=context["limits"]["searches"],
                                **policy.preview(context["limits"], context["model"], 1)),
                    previews={mode: _preview(context, mode) for mode in ("discover", "revalidate")})
    if action in ("add_candidate", "dismiss_candidate"):
        return _choose(row, actor, context, payload, action == "add_candidate")
    if payload.get("token") != _preview(context, action)["token"]:
        raise ValueError("The condition or review changed. Refresh the assessment before continuing.")
    if action == "discover":
        if not any(context[k] for k in ("urls", "indexes", "linked", "refresh")):
            raise ValueError("Reference search is not configured. Add a trusted reference manually.")
        if (not assessment["unresolved"] or assessment["overall"] not in ("partial", "insufficient")
                or len(row["references"]) >= 6):
            raise ValueError("Search requires an unresolved claim and an available reference slot.")
        if pending:
            return dict(failures=0, attempts=0)
        return _discover(row, actor, context)
    if action != "revalidate":
        raise ValueError("Unknown action.")
    attempts = failures = reused = 0
    for src in assessment["sources"]:
        current = src["state"] == "current" and src["model"] == context["model"] and not src["needs_recheck"]
        result = reviews.run(row, src["url"], actor, mode="compare" if current else "revalidate",
                             previous_hash=src.get("source_hash"), retry_failed=True,
                             approved_policy=(context["model"], context["limits"]))
        attempts += result.get("attempts", 0)
        reused += int(result["status"] == "checked")
        failures += int(bool(result.get("error")))
    return dict(attempts=attempts, reused=reused, failures=failures)
