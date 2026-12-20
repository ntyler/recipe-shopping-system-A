"""Condition-level jobs. Only review history changes, never the saved library."""
import math

from PushShoppingList.services import condition_library as library, health_reference_ai as ai
from PushShoppingList.services import health_reference_combined as combined, health_reference_discovery as discovery
from PushShoppingList.services import health_reference_policy as policy, health_reference_reviews as reviews
from PushShoppingList.services import health_reference_source as source

OPTIONS = ("recheck", "preserve", "discover", "descriptions", "reuse")
SCOPES = {"additional", "unverified", "partial", "insufficient", "technical", "missing", "older", "selected", "all"}


def _options(payload, limits):
    values = {k: payload.get(k, True) for k in OPTIONS}
    values["evidence_only"] = payload.get("evidence_only", False)
    if any(type(v) is not bool for v in values.values()):
        raise ValueError("Invalid review options.")
    for key in ("attempts", "searches"):
        n = payload.get(key, limits[key])
        if type(n) is not int or not 1 <= n <= limits[key]:
            raise ValueError("Choose a limit within AI Model Management settings.")
        values[key] = n
    usd = payload.get("usd")
    if usd is not None and (type(usd) not in (int, float) or not 0 < usd <= 10000 or not math.isfinite(usd)):
        raise ValueError("Enter a positive budget up to $10,000 or leave it blank.")
    if values["evidence_only"]:
        values.update(preserve=True, recheck=True, discover=False, descriptions=False, attempts=0)
        usd = None
    return dict(values, usd=usd)


def _attached(assessment, model, options):
    needs_description = options["descriptions"] and any(g["field"] == "description" for g in assessment["unresolved"])
    for item in assessment["sources"]:
        if item["state"] == "duplicate":
            continue
        if options["evidence_only"] and not item.get("review_id"):
            continue
        if (not options["preserve"] or item["state"] != "current" or item["model"] != model
                or options["recheck"] and item.get("needs_recheck")
                or needs_description and not item.get("description_attempted")):
            yield item["url"]


def plan(payload, actor):
    scope = payload.get("scope", "unverified")
    selected = payload.get("selected", [])
    if (not isinstance(scope, str) or scope not in SCOPES or not isinstance(selected, list)
            or not all(isinstance(v, str) for v in selected)):
        raise ValueError("Choose the conditions to review.")
    model = ai.model()
    tasks = []
    additional = scope == "additional"
    details = []
    pending = full = 0
    active = verified = claims = attached = searches = 0
    with reviews.database() as db:
        limits = policy.active(db, model)
        options = _options(payload, limits)
        for row in library.records().values():
            if not row["active"]:
                continue
            active += 1
            a = combined.assess(db, row)
            status = a["overall"]
            verified += int(status == "verified")
            older = any(s.get("needs_recheck") for s in a["sources"])
            if not (scope == "all" or scope == status or scope == "unverified" and status != "verified"
                    or additional and status in ("partial", "insufficient") and a["unresolved"]
                    or scope == "missing" and not row["references"] or scope == "older" and older
                    or scope == "selected" and row["id"] in selected):
                continue
            context = discovery._context(db, row, actor, assessment=a)
            missing = a["unresolved"]
            urls = list(_attached(a, model, options)) if status != "conflict" else []
            # With no attached sources, use configured indexes and direct URLs.
            count = (min(options["searches"], 6-len(row["references"]))
                     if options["discover"] and status != "conflict" and (a["unresolved"] or urls) else 0)
            if additional:
                # Pending citations only count for this actor and exact record revision.
                # A recheck may invalidate them, so still budget for the full search then.
                if not urls:
                    available = list(discovery._pending(db, row, actor, context))
                    covered = _coverage(available)
                    missing = [g for g in missing if (g["field"], g["claim_id"]) not in covered]
                    if not missing or (available and len(available) >= count):
                        pending += 1
                        continue
                    if len(row["references"]) >= 6:
                        full += 1
                        continue
                    count -= len(available)
                details.append(dict(name=row["name"], status=status,
                                    fields=list(dict.fromkeys(g["field"] for g in missing))))
            claims += len(missing)
            attached += len(urls)
            searches += count
            tasks.append(dict(id=row["id"], snapshot=library.revision(row), mode="resolve",
                              scope=context["scope"], urls=urls, search_limit=count, options=options,
                              additional=additional, approved_policy=(model, limits)))
    pricing = policy.preview(dict(limits, attempts=options["attempts"]), model, attached+searches)
    unit = ai.estimate(model)
    if options["attempts"] <= 1:
        pricing["secondary"] = ""
    preview = dict(mode="resolve", model=model, active=active, verified=verified, total=len(tasks),
                   conditions=len(tasks), unresolved=claims, attached=attached, candidates=searches,
                   references=attached+searches, estimated_calls=attached+searches, options=options,
                   max_attempts=limits["attempts"], max_searches=limits["searches"],
                   cost=round((attached+searches)*unit, 5) if unit is not None else None, **pricing)
    if options["evidence_only"]:
        preview.update(max_calls=0, estimated_calls=0, cost=0, estimated_with_retry=0)
    if additional:
        preview.update(details=sorted(details, key=lambda d: d["name"].casefold()), pending=pending, full=full)
        if preview["cost"] is None and preview["max_calls"]:
            first = ai.standard_estimate(model)
            retry = ai.standard_estimate(preview["secondary"] or model)
            if first is not None:
                preview["illustration"] = dict(
                    **ai.PREVIEW_TOKENS, first=round(first * preview["references"], 5),
                    retries=round((first + retry) * preview["references"], 5)
                    if options["attempts"] > 1 and retry is not None else None)
    preview["token"] = library.revision([tasks, preview, actor])
    return preview, tasks


class Stopped(Exception):
    pass


class Budget:
    """Reserve before submission, including independent attempts and timeouts."""
    def __init__(self, data, options, checkpoint):
        self.data = data
        self.options = options
        self.checkpoint = checkpoint
        self.blocked = None
        self.gaps = []

    def review_policy(self, limits):
        return dict(limits, attempts=self.options["attempts"], preserve=self.options["preserve"], gaps=self.gaps,
                    descriptions=self.options["descriptions"] and any(g["field"] == "description" for g in self.gaps))

    def __call__(self, rid, model, inputs, outputs):
        try:
            self.checkpoint()
        except Stopped:
            self.blocked = "Review cancelled."
        cost = ai.estimate(model, inputs, outputs)
        cap = self.options["usd"]
        if self.data["calls"] >= self.data["max_calls"]:
            self.blocked = "AI call limit reached."
        elif cap is not None and (cost is None or self.data["reserved"] + cost > cap):
            self.blocked = "Missing pricing. Budget protected." if cost is None else "Review budget reached."
        if self.blocked:
            raise source.ReviewError(self.blocked)
        self.data["calls"] += 1
        self.data["reserved"] += cost or 0
        if cost is None:
            self.data["unpriced"] = True


def _coverage(items):
    return {(g["field"], g["claim_id"]) for p, _ in items for g in p["resolves"]}


def resolve(row, actor, task, data, checkpoint, index_links):
    options = task["options"]
    budget = Budget(data, options, checkpoint)
    model, limits = task["approved_policy"]

    def context():
        with reviews.database() as db:
            return discovery._context(db, row, actor)

    def ready():
        with reviews.database() as db:
            return list(discovery._pending(db, row, actor, ctx))

    ctx = context()
    if ctx["scope"] != task["scope"] or library.revision(row) != task["snapshot"]:
        raise ValueError("Condition or review changed. Preview again.")
    before = a = ctx["assessment"]
    failures, notes = [], []
    for url in task["urls"]:
        if a["overall"] == "conflict" or budget.blocked:
            break
        data["activity"] = "Checking saved evidence"
        checkpoint()
        budget.gaps = a["unresolved"]
        result = reviews.run(row, url, actor, mode="resolve", reserve=budget, approved_policy=(model, limits))
        if result.get("error"):
            failures.append(result["error"])
        elif result.get("notice") and result["status"] == "checked":
            notes.append(result["notice"])
        ctx = context()
        a = ctx["assessment"]
        if a["overall"] == "verified" and before["overall"] != "verified":
            break
    budget.gaps = a["unresolved"]
    available = ready()
    gaps = len(a["unresolved"])
    room = 6 - len(row["references"])
    if gaps and room and a["overall"] in ("partial", "insufficient", "none") and not budget.blocked:
        if options["reuse"]:
            data["activity"] = "Rechecking earlier suggestions"
            with reviews.database() as db:
                prior = list(discovery.history(db, row, actor, ctx))
            for p, _ in prior[:options["searches"]]:
                if len(available) >= room or len(_coverage(available)) >= gaps:
                    break
                if p["ready"]:
                    continue
                checkpoint()
                try:
                    discovery.refresh_candidate(row, actor, ctx, p["id"])
                    available = ready()
                except ValueError as exc:
                    notes.append(str(exc))
        remaining = min(task["search_limit"], room - len(available),
                        options["searches"] - len(available))
        if remaining > 0 and len(_coverage(available)) < gaps:
            data["activity"] = "Searching for supporting references"
            checkpoint()
            # Skip known proposals, including dismissed ones, before fetching new pages.
            ctx["exclude"] = {p["url"] for p, _ in available}
            with reviews.database() as db:
                ctx["exclude"].update(r["url"] for r in db.execute(
                    "SELECT url FROM reviews WHERE mode='discovery' AND actor=? AND condition_hash=? "
                    "AND json_extract(decision,'$.proposal')='dismissed'", (actor, reviews.condition_hash(row))))
            ctx["index_links"] = index_links
            ctx["additional"] = task.get("additional", False)
            covered = _coverage(available)
            search = ctx
            if ctx["additional"] and covered:
                budget.gaps = [g for g in a["unresolved"] if (g["field"], g["claim_id"]) not in covered]
                search = dict(ctx, assessment=dict(a, unresolved=budget.gaps))
            result = discovery._discover(row, actor, search, budget=budget, limit=remaining, covered=covered)
            available = ready()
            if result["conflict"]:
                notes.append("A candidate has conflicting evidence. Review it before changing this entry.")
            if not available and not result["failures"] and not result["conflict"] and not budget.blocked:
                notes.append("No new citations supported the missing details." if result["reviewed"] else
                             "No new readable article matched the missing details.")
            if result["failures"]:
                notes.append(f"{result['failures']} candidate lookups or reviews failed.")
                if not available:
                    failures.append(notes[-1])
    if budget.blocked:
        notes.append(budget.blocked)
    with reviews.database() as db:
        events = [reviews._actionable(db, row, url) for url in row["references"]]
    proposals = [s for event in events if event and not event.get("decision")
                 and event["snapshot"] == reviews.snapshot(row, event["source_url"])
                 for s in event.get("suggestions", [])]
    descriptions = sum(s["field"] == "description" for s in proposals)
    if a["overall"] == "conflict":
        notes.append("Review the conflicting passages.")
    elif gaps and not available and not notes:
        notes.append("Review a proposed edit or add a source specific to the remaining claims.")
    covered = _coverage(available)
    return dict(id=row["id"], name=row["name"], before=before["overall"], after=a["overall"],
                improved=a["claims_supported"] > before["claims_supported"],
                remaining=[g for g in a["unresolved"] if (g["field"], g["claim_id"]) not in covered],
                unresolved=a["unresolved"], candidates=len(available), descriptions=descriptions,
                proposals=len(available)+len(proposals), notes=notes, errors=failures, stopped=budget.blocked)
