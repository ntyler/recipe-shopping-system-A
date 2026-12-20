"""Build condition evidence from the current, attached article reviews only. No network I/O."""
from PushShoppingList.services import condition_library as library
from PushShoppingList.services import health_reference_ai as ai, health_reference_reviews as reviews
from PushShoppingList.services import health_reference_evidence as evidence
from PushShoppingList.services import health_reference_allergy as allergy


def targets(row):
    return {k: _entry(row, k) for k in ai.CHECKS}


def _entry(row, field):
    return [dict(**target, support=[], conflicts=[]) for target in evidence.claim_targets(row, field)]


def _resolve(row, report, field, check, item):
    ids = item.get("passage_ids")
    if not ids or not set(ids).issubset(check.get("passage_ids", [])):
        return None
    selected = {}
    for pid in ids:
        p = report.get("citations", {}).get(pid)
        if (not p or p.get("url") != report["destination"] or p.get("source_hash") != report["source_hash"]
                or not isinstance(p.get("position"), int) or pid != f"P{p['position']:03d}"):
            return None
        selected[pid] = p
    if field in ("category", "description") and not evidence.scope_matches(
            row, field, report.get("article_title", ""), selected.values()):
        return None
    durations = item.get("duration_evidence", [])
    for d in durations:
        if (d.get("subject") != row["name"] or d.get("reference_id") != report["reference_id"]
                or d.get("source_hash") != report["source_hash"] or not d.get("passage_ids")
                or not set(d["passage_ids"]).issubset(selected)):
            return None
    return dict(reference_id=report["reference_id"], review_id=report["id"], passage_ids=ids,
                duration_evidence=durations, verified_by=item.get("verified_by"))


def _current(row, url, last, report):
    if not last:
        return "none"
    if not last.get("accessible") or last.get("source_status") == "duplicate":
        return "technical"
    if not report:
        return "none"
    if (reviews._outdated(report, last, row, url) or report.get("condition_hash") != reviews.condition_hash(row)
            or report.get("destination") != last.get("destination") or report.get("source_url") != url):
        return "stale"
    if (not report.get("source_hash") or not report.get("destination") or not report.get("accessible")
            or report.get("reference_id") != library.revision(report["destination"])):
        return "technical"
    if report.get("error") or report.get("problems"):
        return "incomplete" if report.get("checks") else "technical"
    if not report.get("checks") and not (report.get("local_assessment") and report.get("allergy_citations")):
        return "insufficient"
    return "current"


def include(row, report, fields, source):
    checks = report.get("checks", {})
    relevant = False
    for field, claims in fields.items():
        check = checks.get(field, {})
        if field in report.get("problems", {}):
            continue
        if field != "relevance" and not relevant and check.get("status") != "conflict":
            continue
        for key, bucket in (("supported_claims", "support"), ("conflicting_claims", "conflicts")):
            for item in check.get(key, []):
                if bucket == "support" and (check.get("status") not in ("supported", "indirect", "conflict")
                                            or check.get("status") == "indirect" and not check.get("unsupported_claims")
                                            or field != "relevance" and not relevant):
                    continue
                target = next((c for c in claims if c["claim_id"] == item.get("claim_id")
                               and c["claim"] == item.get("claim")), None)
                link = _resolve(row, report, field, check, item)
                if not target or not link:
                    source["excluded"] = True
                    continue
                if field == "relevance" and check.get("status") == "supported":
                    relevant = True
                target[bucket].append(link)
                for pid in link["passage_ids"]:
                    source["passages"][pid] = report["citations"][pid]


def _coverage(sources, checks, reports, overall):
    """Project validated claims onto the current draft without rewriting article reviews."""
    eligible = {}
    for number, src in enumerate(sources, 1):
        status = src["state"]
        if status == "current":
            report = reports[src["review_id"]]
            if any(c.get("status") == "conflict" for c in report.get("checks", {}).values()):
                status = "conflict"
            elif src.get("excluded") or src["truncated"]:
                status = "excluded"
            elif not src["passages"]:
                status = "insufficient"
            else:
                eligible[src["review_id"]] = number
        src["coverage"] = dict(status=status, fields={})

    # Passage numbers and claim IDs are local to an article and a field respectively.
    # Offer navigation only to positive, current citations for this precise claim.
    for rid, number in eligible.items():
        view = sources[number - 1]["coverage"]
        full = True
        for field, group in checks.items():
            check = reports[rid].get("checks", {}).get(field, {})
            gaps = dict(zip(check.get("unsupported_claim_ids", []), check.get("unsupported_claims", [])))
            elsewhere = {}
            for claim in group["claims"]:
                links = claim["support"]
                if any(link["review_id"] == rid and not link.get("paired") for link in links) or (
                        links and all(link["review_id"] == rid for link in links)):
                    continue
                full = False
                cid = claim["claim_id"]
                if (overall not in ("verified", "partial") or claim["status"] != "supported"
                        or gaps.get(cid) != claim["claim"] or check.get("status") not in ("unknown", "indirect")):
                    continue
                numbers = [eligible[link["review_id"]] for link in links
                           if link["review_id"] != rid and link["review_id"] in eligible]
                if numbers:
                    elsewhere[cid] = numbers
            if elsewhere:
                view["fields"][field] = dict(elsewhere=elsewhere,
                                             complete=group["status"] == "supported" and gaps.keys() == elsewhere.keys())
        view["status"] = ("full" if full and overall == "verified" else
                          "contributing" if overall == "verified" else "partial")
    # A scoped-out passage does not erase other, valid citations from the same article.
    # Count only the positive links actually shown in the combined assessment.
    return len({link["review_id"] for group in checks.values() for claim in group["claims"]
                for link in claim["support"] if claim["status"] == "supported"})


def assess(db, row):
    fields = targets(row)
    sources, destinations, reports = [], set(), {}
    for url in row["references"]:
        last, _, report, _ = reviews.latest(db, row, url)
        status = _current(row, url, last, report)
        src = dict(url=url, state=status, passages={}, event_id=(last or {}).get("id"))
        sources.append(src)
        if status not in ("current", "incomplete"):
            continue
        if report["destination"] in destinations:
            src["state"] = "duplicate"
            continue
        destinations.add(report["destination"])
        if (last.get("allergy_citations") and last["snapshot"] == reviews.snapshot(row, url)
                and last["source_hash"] == report["source_hash"]):
            report = dict(report, allergy_citations=last["allergy_citations"])
        reports[report["id"]] = report
        if status == "incomplete":
            src["failed_checks"] = {key: reason for key, reason in report.get("problems", {}).items()
                                    if key in ai.CHECKS}
        src.update(reference_id=report["reference_id"], review_id=report["id"], destination=report["destination"],
                   model=report.get("model"),
                   description_attempted=report.get("gap_descriptions", True),
                   needs_recheck=report.get("validator_revision") != ai.VALIDATOR_REVISION,
                   title=report.get("article_title") or report["destination"], publisher=report.get("publisher"),
                   source_hash=report["source_hash"], truncated=report.get("truncated", False))
        include(row, report, fields, src)

    allergy.combine(row, fields, sources, reports)
    all_claims, checks = [], {}
    for field, claims in fields.items():
        for claim in claims:
            claim["status"] = "conflict" if claim["conflicts"] else "supported" if claim["support"] else "unknown"
            if field == "description" and claim["status"] == "unknown" and evidence.is_duration(claim["claim"]):
                claim["needs_duration"] = True
        all_claims.extend(claims)
        states = {c["status"] for c in claims}
        status = ("conflict" if "conflict" in states else "supported" if states == {"supported"}
                  else "indirect" if "supported" in states else "unknown" if states else "not_applicable")
        checks[field] = dict(claims=claims, status=status)
    supported = sum(c["status"] == "supported" for c in checks.values())
    states = {s["state"] for s in sources}
    if any(c["status"] == "conflict" for c in all_claims):
        overall = "conflict"
    elif states & {"technical", "incomplete"}:
        overall = "technical"
    elif "stale" in states:
        overall = "stale"
    elif not states - {"none"}:
        overall = "none"
    elif supported == len(checks):
        overall = "verified"
    elif any(c["support"] for c in all_claims):
        overall = "partial"
    else:
        overall = "insufficient"
    contributing = _coverage(sources, checks, reports, overall)
    return dict(overall=overall, version=ai.VERSION, checks=checks, sources=sources, supported=supported,
                total=len(checks), claims_supported=sum(c["status"] == "supported" for c in all_claims),
                claims_total=len(all_claims), contributing=contributing,
                unresolved=[dict(field=k, claim_id=c["claim_id"], claim=c["claim"]) for k, check in checks.items()
                            for c in check["claims"] if c["status"] == "unknown"])


def summaries(rows):
    with reviews.database() as db:
        return {r["id"]: assess(db, r)["overall"] for r in rows.values() if r["references"]}
