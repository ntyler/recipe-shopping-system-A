"""Administrator-initiated discovery and revalidation. Candidates never edit a library row."""
import json
import os
import re
import time
from urllib.parse import urlsplit

from PushShoppingList.services import condition_library as library
from PushShoppingList.services import health_reference_ai as ai, health_reference_reviews as reviews
from PushShoppingList.services import health_reference_combined as combined, health_reference_source as source
from PushShoppingList.services import health_reference_reconciliation as reconciliation
from PushShoppingList.services import health_reference_policy as policy

MAX_CANDIDATES = 2
LIFETIME = 1800


def _configured(key, limit):
    values = re.split(r"[,\s]+", os.environ.get(key, "").strip())
    accepted = []
    for value in values:
        try:
            accepted.append(library._url(value))
        except ValueError:
            continue
    return list(dict.fromkeys(accepted))[:limit]


def _context(db, row, actor):
    assessment = combined.assess(db, row)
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


def _search(row, context):
    assessment = context["assessment"]
    excluded = set(row["references"]) | {s.get("destination") for s in assessment["sources"]}
    pool = dict.fromkeys(context["urls"] + context["linked"], "")
    failures = 0
    for url in context["refresh"]:
        try:
            pool.update(dict.fromkeys(source.fetch(url).get("related_links", []), ""))
        except source.ReviewError:
            failures += 1
    for index in context["indexes"]:
        try:
            pool.update(source.fetch(index, include_links=True)["links"])
        except source.ReviewError:
            failures += 1
    terms = " ".join([row["name"], *row["aliases"], *row["abbreviations"]])
    # Publisher slugs typically collapse possessives ("Crohn’s" -> "crohns").
    keywords = set(re.findall(r"\w+", re.sub(r"['’]", "", terms.lower())))
    keywords -= {"and", "of", "the", "disease", "disorder", "syndrome"}
    missing = {w.lower() for c in assessment["unresolved"] for w in re.findall(r"\w+", c["claim"])
               if len(w) > 3}
    fields = {gap["field"] for gap in assessment["unresolved"]}
    if "category" in fields:
        for hint in ai.evidence.CATEGORY_TERMS.get(row["category"].casefold(), ()):
            missing.update(hint.split())
    if any(g["field"] == "description" and ai.evidence.is_duration(g["claim"]) for g in assessment["unresolved"]):
        missing.update(("diagnosis", "criteria", "evaluation", "duration"))

    def score(url):
        words = set(re.findall(r"\w+", (urlsplit(url).path + " " + pool[url]).lower()))
        if not keywords & words and url not in context["urls"]:
            return 0
        priority = 5 if words & {"definition", "facts", "overview"} else 2 if words & {"diagnosis", "causes"} else 0
        return len(keywords & words) * 3 + len(missing & words) + int(url in context["urls"]) + priority

    eligible = [url for url in pool if url not in excluded and score(url)]
    pages = []
    for url in sorted(eligible, key=score, reverse=True)[:5]:
        try:
            page = source.fetch(url)
        except source.ReviewError:
            failures += 1
            continue
        if page["url"] in excluded or not page["title"] or page["truncated"]:
            continue
        excluded.add(page["url"])
        # Search results, anchors and snippets never count as evidence. Rank actual pages.
        if not ai.evidence._named(page["text"], row):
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
        rank = score(url) + 20 * fills_duration + 10 * matched
        pages.append((rank, page))
    return [page for _, page in sorted(pages, key=lambda item: -item[0])], failures


def _candidate(row, context, report):
    if (not report.get("article_title") or report.get("error") or report.get("problems")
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


def _discover(row, actor, context):
    pages, failures = _search(row, context)
    attempts = reviewed = 0
    inconclusive = conflict = False
    failed_checks = set()
    limit = _preview(context, "discover")["max_sources"]
    for page in pages:
        if reviewed >= limit:
            break
        url = page["url"]
        proposed = dict(row, id="candidate-" + context["scope"], references=[url], reference_details={})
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
        result = reviews.run(proposed, url, actor, mode="discovery", fetched_page=page,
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
        if proposal and len(proposal["resolves"]) == len(context["assessment"]["unresolved"]):
            break
    return dict(failures=failures, attempts=attempts, failed_checks=sorted(failed_checks),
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
