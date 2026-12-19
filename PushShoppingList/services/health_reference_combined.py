"""Build condition evidence from the current, attached article reviews only. No network I/O."""
import re

from PushShoppingList.services import condition_library as library
from PushShoppingList.services import health_reference_ai as ai, health_reference_reviews as reviews
from PushShoppingList.services import health_reference_evidence as evidence

# Narrower populations and stages cannot establish unqualified statements about everyone.
SCOPE = re.compile(r"\b(?:children|pediatric|paediatric|adolescents?|infants?|newborns?|adults?|pregnan\w*|"
                   r"elderly|men|women|stage [0-9iv]+|end[- ]stage|type [12]|animal[s]?|mice|rats)\b", re.I)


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
    if field in ("category", "description"):
        context = [report.get("article_title", "")]
        for p in selected.values():
            context.extend([p["section"], p["text"]])
        scope = {s.lower() for s in SCOPE.findall(" ".join(context))}
        if scope - {s.lower() for s in SCOPE.findall(row["name"] + " " + row[field])}:
            return None
    durations = item.get("duration_evidence", [])
    for d in durations:
        if (d.get("subject") != row["name"] or d.get("reference_id") != report["reference_id"]
                or d.get("source_hash") != report["source_hash"] or not d.get("passage_ids")
                or not set(d["passage_ids"]).issubset(selected)):
            return None
    return dict(reference_id=report["reference_id"], review_id=report["id"], passage_ids=ids,
                duration_evidence=durations)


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
    if not report.get("checks"):
        return "insufficient"
    return "current"


def include(row, report, fields, source):
    checks = report["checks"]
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


def assess(db, row):
    fields = targets(row)
    sources, destinations = [], set()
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
        if status == "incomplete":
            src["failed_checks"] = {key: reason for key, reason in report.get("problems", {}).items()
                                    if key in ai.CHECKS}
        src.update(reference_id=report["reference_id"], review_id=report["id"], destination=report["destination"],
                   model=report.get("model"),
                   needs_recheck=(report.get("validator_revision") != ai.VALIDATOR_REVISION
                                  and report.get("content_status") != "supported"),
                   title=report.get("article_title") or report["destination"], publisher=report.get("publisher"),
                   source_hash=report["source_hash"], truncated=report.get("truncated", False))
        include(row, report, fields, src)

    all_claims, checks = [], {}
    for field, claims in fields.items():
        for claim in claims:
            claim["status"] = "conflict" if claim["conflicts"] else "supported" if claim["support"] else "unknown"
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
    return dict(overall=overall, version=ai.VERSION, checks=checks, sources=sources, supported=supported,
                total=len(checks), claims_supported=sum(c["status"] == "supported" for c in all_claims),
                claims_total=len(all_claims), contributing=sum(bool(s["passages"]) for s in sources),
                unresolved=[dict(field=k, claim_id=c["claim_id"], claim=c["claim"]) for k, check in checks.items()
                            for c in check["claims"] if c["status"] == "unknown"])


def summaries(rows):
    with reviews.database() as db:
        return {r["id"]: assess(db, r)["overall"] for r in rows.values() if r["references"]}
