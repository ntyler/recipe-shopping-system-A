"""Actor-scoped draft queue. Only an explicit, confirmed save publishes drafts."""
from copy import deepcopy
import json
import time

from PushShoppingList.services import condition_library as library, health_reference_ai as ai
from PushShoppingList.services import health_reference_discovery as discovery
from PushShoppingList.services import health_reference_reviews as reviews, health_reference_source as source
from PushShoppingList.services import health_reference_reconciliation as reconciliation


def _changes(db, row, actor):
    draft = db.execute("SELECT * FROM review_drafts WHERE actor=? AND condition_id=?",
                       (actor, row["id"])).fetchone()
    if draft and draft["baseline"] == library.revision(row):
        return json.loads(draft["changes"])


def _entries(db, row, actor, context):
    a = context["assessment"]
    for p, report in discovery.history(db, row, actor, context):
        full = len(p["resolves"]) == len(a["unresolved"]) and a["overall"] in ("partial", "insufficient", "none")
        yield dict(p, kind="reference", projected="Verified" if full else "Additional support"), report
    for url in row["references"]:
        report = reviews._actionable(db, row, url)
        if (not report or not report.get("suggestions")
                or not report.get("accessible") or report.get("version") != ai.VERSION
                or reviews._outdated(report, next(reviews.events(db, row, url, 1)), row, url)):
            continue
        # Accepted metadata may already have been saved. _outdated only allows
        # that exact change. Other edits to the record require a fresh review.
        prior = report.get("decision")
        if prior and (prior.get("actor") != actor or not prior.get("deferred")):
            continue
        proposals = []
        for i, item in enumerate(report["suggestions"]):
            if prior and i not in prior["deferred"]:
                continue
            field = item["field"]
            if field not in (*source.FIELDS, "category", "description", "aliases", "abbreviations"):
                continue
            current = reconciliation.current(row, url, field)
            details = dict(index=i, field=field, current=current, value=item["value"],
                           reason=item.get("reason", ""), evidence=item.get("evidence", ""),
                           passages={k: report["citations"][k] for k in item.get("passage_ids", [])})
            if field == "description":
                proposed = ai.evidence.targets(dict(row, description=item["value"]), field)
                old = ai.evidence.targets(row, field)
                other_gaps = any(g["field"] != field for g in a["unresolved"])
                projection = ("Could complete verification after revalidation" if not other_gaps and a["overall"] == "partial"
                              else "Revalidate the edited draft and review the remaining checks")
                details.update(supported=proposed, changed=[c for c in old if c not in proposed],
                               projected=projection)
            proposals.append(details)
        if proposals:
            yield dict(kind="edit", id=report["id"], url=url, title=report.get("article_title") or url,
                       discovered=report["at"], fields=proposals), report


def listing(rows, actor):
    items = []
    with reviews.database() as db:
        for row in rows.values():
            if not row["active"]:
                continue
            context = discovery._context(db, row, actor)
            a = context["assessment"]
            changes = _changes(db, row, actor)
            proposals = [p for p, _ in _entries(db, row, actor, context)]
            conflicts = [c["claim"] for group in a["checks"].values() for c in group["claims"] if c["conflicts"]]
            if proposals or changes or conflicts:
                items.append(dict(id=row["id"], name=row["name"], status=a["overall"], conflicts=conflicts,
                                  changes=changes, proposals=proposals))
    drafts = {item["id"]: item["changes"] for item in items if item["changes"]}
    return dict(items=items, revision=library.revision(rows), draft_revision=library.revision(drafts))


def _save_drafts(rows, actor, payload):
    if payload.get("confirmed") is not True:
        raise ValueError("Confirm saving the approved drafts to the library.")
    if (payload.get("revision") != library.revision(rows)
            or not payload.get("category_revision") or not payload.get("kind_revision")):
        raise library.StaleLibrary
    with reviews.database() as db:
        db.execute("BEGIN IMMEDIATE")
        # Reread this administrator's drafts, including collapsed rows. A draft
        # added, replaced or discarded since confirmation requires a new preview.
        drafts = {rid: changes for rid, row in rows.items()
                  if row["active"] and (changes := _changes(db, row, actor))}
        if not drafts or payload.get("draft_revision") != library.revision(drafts):
            raise library.StaleLibrary
        records = [dict(rows[rid], **changes) for rid, changes in drafts.items()]
        # Deletions roll back if any row is invalid or the library write fails.
        db.executemany("DELETE FROM review_drafts WHERE actor=? AND condition_id=?",
                       [(actor, rid) for rid in drafts])
        return library.save_records(records, payload["revision"], payload["category_revision"], payload["kind_revision"])


def _load(db, row, actor, ids):
    context = discovery._context(db, row, actor)
    found = {p["id"]: (p, r) for p, r in _entries(db, row, actor, context) if p["id"] in ids}
    if ids != set(found) or _changes(db, row, actor):
        raise library.StaleLibrary
    return found


def _validate_page(row, proposal, report, page, selected):
    """Return conflicts by field index. Invalid selections or stale evidence fail the entire request."""
    if (page["url"] != report.get("destination") or page["source_hash"] != report.get("source_hash")
            or any(page["passages"].get(k) != v for k, v in report.get("citations", {}).items())):
        raise ValueError("Article changed. Revalidate before accepting this proposal.")
    if proposal["kind"] == "reference":
        if not proposal["ready"] or report.get("rechecked_fields"):
            raise ValueError("Revalidate this suggestion first.")
        return {}
    fields = {s["index"]: s for s in proposal["fields"]}
    if (not selected or any(type(i) is not int or i not in fields for i in selected)
            or len(set(selected)) != len(selected)):
        raise ValueError("Select eligible suggestions.")
    conflicts = {}
    for index in selected:
        item = report["suggestions"][index]
        field = item["field"]
        if field in source.FIELDS:
            if (page["detected"].get(field, {}).get("value") != item["value"]
                    and not (field == "title" and item["value"] in page["title_candidates"])):
                raise ValueError("Metadata no longer matches the article.")
        else:
            ai._suggestion(item, field, page, row)
            if field in ("category", "description"):
                proposed = dict(row, **{field: item["value"]})
                finding = ai.evidence.assess(field, "supported", proposed, page["passages"], page)
                if finding["status"] == "conflict":
                    details = ", ".join(f"“{c['claim']}” ({', '.join(c['passage_ids'])})"
                                        for c in finding["conflicting_claims"])
                    conflicts[index] = f"The suggested {field} conflicts with the article about {details}."
    return conflicts


def _checked_entries(row, found, selected, bulk):
    approved, skipped = {}, []
    for rid, (proposal, report) in found.items():
        try:
            page = source.fetch(proposal["url"])
        except source.ReviewError as exc:
            raise ValueError(str(exc)) from None
        entry = selected[rid]
        conflicts = _validate_page(row, proposal, report, page, entry.get("indices", []))
        if not conflicts:
            approved[rid] = entry
            continue
        if not bulk:
            raise ValueError(" ".join(conflicts.values()) + " Review the wording.")
        skipped.extend(conflicts.values())
        remaining = [i for i in entry["indices"] if i not in conflicts]
        if remaining:
            approved[rid] = dict(entry, indices=remaining, defer_others=True)
            if any(report["suggestions"][i]["field"] == "description" for i in conflicts):
                approved[rid].pop("description", None)
    return approved, skipped


def _stage(db, row, actor, found, selected, dismiss):
    draft = deepcopy(row)
    assigned = set()
    now = time.time()
    for rid, (proposal, report) in found.items():
        url = proposal["url"]
        if db.execute("SELECT 1 FROM reviews WHERE condition_id=? AND url=? AND finished IS NULL",
                      (row["id"], url)).fetchone():
            raise library.StaleLibrary
        if proposal["kind"] == "reference":
            if dismiss or not proposal["ready"]:
                raise library.StaleLibrary
            if db.execute("SELECT 1 FROM reviews WHERE condition_id=? AND url=? AND id>?",
                          (row["id"], url, rid)).fetchone():
                raise library.StaleLibrary
            draft["references"].append(url)
            decision = dict(proposal="added_to_draft")
            db.execute("""INSERT INTO reviews
                (condition_id,url,condition_hash,snapshot,actor,mode,started,finished,outcome,job)
                SELECT ?,url,condition_hash,snapshot,actor,'approved',started,finished,outcome,?
                FROM reviews WHERE id=?""", (row["id"], str(rid), rid))
        else:
            item = selected[rid]
            choices = {}
            if not dismiss and "description" in item:
                indices = [i for i in item["indices"] if report["suggestions"][i]["field"] == "description"]
                if len(indices) != 1:
                    raise ValueError("Select the edited description.")
                choices[str(indices[0])] = dict(action="manual", value=item["description"])
            decision = reconciliation.decision(row, url, report, [] if dismiss else item["indices"], choices)
            # A filtered approval covers only the requested fields. Leave other
            # proposals undecided, and never reapply an earlier draft choice.
            prior = report.get("decision") or {}
            pending = set(prior.get("deferred", range(len(report["suggestions"]))))
            if item.get("defer_others") is True:
                deferred = {s["index"] for s in proposal["fields"]} - set(decision["accepted"])
                decision["deferred"] = sorted(deferred)
                pending = set(decision["accepted"])
            decision["rejected"] = [i for i in decision["rejected"] if i in pending]
            decision["changes"] = [c for i, c in enumerate(decision["changes"]) if i in pending]
            for c in decision["changes"]:
                field = c["field"]
                if c["action"] == "keep":
                    continue
                if field in reconciliation.NAMES:
                    draft[field].append(c["proposed"])
                elif field in ai.PUBLIC:
                    if field in assigned:
                        raise ValueError("Select only one suggestion for each condition field.")
                    assigned.add(field)
                    draft[field] = c["final"]
                else:
                    draft.setdefault("reference_details", {}).setdefault(url, {})[field] = c["final"]
            if prior:
                for key in ("accepted", "rejected", "changes"):
                    decision[key] = prior[key] + decision[key]
                decision["previous_decision_at"] = prior["at"]
        decision.update(actor=actor, at=reviews.timestamp(now))
        if not db.execute("""UPDATE reviews SET decision=? WHERE id=?
                          AND (decision IS NULL OR json_array_length(decision, '$.deferred') > 0)""",
                          (json.dumps(decision), rid)).rowcount:
            raise library.StaleLibrary
    if dismiss:
        return
    library.validate(draft, library.records())
    changes = {k: v for k, v in draft.items() if row.get(k) != v}
    db.execute("INSERT OR REPLACE INTO review_drafts VALUES(?,?,?,?,?)",
               (actor, row["id"], library.revision(row), json.dumps(changes), now))


def handle(action, payload, actor):
    rows = library.records()
    if action == "queue":
        return listing(rows, actor)
    if action == "save_drafts":
        return _save_drafts(rows, actor, payload)
    key = payload.get("condition")
    if not isinstance(key, str) or key not in rows or payload.get("revision") != library.revision(rows):
        raise library.StaleLibrary
    row = rows[key]
    if action == "discard_stage":
        with reviews.database() as db:
            db.execute("DELETE FROM review_drafts WHERE actor=? AND condition_id=?", (actor, key))
        return {}
    if action == "refresh_candidate" or action == "dismiss_proposal" and payload.get("reference"):
        with reviews.database() as db:
            ctx = discovery._context(db, row, actor)
        discovery.refresh_candidate(row, actor, ctx, payload.get("id"), dismiss=action == "dismiss_proposal")
        return {}
    dismiss = action == "dismiss_proposal"
    entries = [dict(id=payload.get("id"))] if dismiss else payload.get("entries")
    if (not isinstance(entries, list) or not 1 <= len(entries) <= 6 or
            any(not isinstance(e, dict) or type(e.get("id")) is not int or
                not isinstance(e.get("indices", []), list) for e in entries)):
        raise ValueError("Choose eligible proposals.")
    selected = {e["id"]: e for e in entries}
    if len(entries) != len(selected):
        raise ValueError("Duplicate selection.")
    with reviews.database() as db:
        found = _load(db, row, actor, set(selected))
    approved, skipped = selected, []
    if not dismiss:
        approved, skipped = _checked_entries(row, found, selected, payload.get("bulk") is True)
    if not approved:
        return dict(staged=False, skipped=skipped)
    with reviews.database() as db:
        db.execute("BEGIN IMMEDIATE")
        if payload["revision"] != library.revision(library.records()) or _load(db, row, actor, set(selected)) != found:
            raise library.StaleLibrary
        _stage(db, row, actor, {rid: item for rid, item in found.items() if rid in approved}, approved, dismiss)
    return dict(staged=not dismiss, skipped=skipped)
