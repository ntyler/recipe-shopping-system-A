"""Shared food definitions and condition links. Only the public projection reaches personal settings."""
from collections import defaultdict
from datetime import datetime, timezone
import re
import time
from uuid import uuid4

from PushShoppingList.services import condition_library as library, condition_ingredients as ingredients
from PushShoppingList.services import condition_food_terms
from PushShoppingList.services import health_reference_combined as combined, health_reference_ai as ai
from PushShoppingList.services import health_reference_monitor as monitor, health_reference_reviews as reviews
from PushShoppingList.services.file_lock_service import workspace_write_lock

TYPES = ("Avoid", "Limit", "Review")
PENDING = "Pending"
ASSOCIATED = "Association verified"
VERIFIED = "Verified"
MISSING = "Additional evidence needed"
CONFLICT = "Conflicting evidence"
WAITING = "Awaiting administrator approval"
STALE = "Review out of date"
UNREVIEWED = "Not reviewed"


def now():
    return datetime.now(timezone.utc).isoformat()


def definitions(food):
    return food.get("definitions", {})


def links(food, cid):
    return food.get("links", {}).get(cid, [])


def by_name(food, name):
    return next((d for d in definitions(food).values() if library.key(d["name"]) == library.key(name)), None)


def _definition(food, item):
    rid = item.get("id")
    if rid is not None and not isinstance(rid, str):
        raise ValueError("Invalid restriction identifier.")
    old = definitions(food).get(rid) if isinstance(rid, str) else None
    if rid and not old:
        raise ValueError("Unknown food restriction.")
    name = library._text(item.get("name"), 80)
    owner = by_name(food, name) or condition_food_terms.definition(food, name)
    if owner and owner["id"] != rid:
        raise ValueError("This restriction already exists. Check archived definitions too.")
    terms = [library._text(t, 80) for t in library._list(item.get("terms", []), 30)] or [name]
    if len({library.key(t) for t in terms}) != len(terms) or any(re.search(r"[,;\n]", t) for t in terms):
        raise ValueError("Enter distinct matching terms, one per line.")
    archived = item.get("archived", False)
    if type(archived) is not bool:
        raise ValueError("Choose a valid archive status.")
    if old and (name, terms, archived) == (old["name"], old["terms"], old["archived"]):
        return old
    stamp = now()
    definition = dict(id=rid or uuid4().hex, name=name, terms=terms, archived=archived,
                      created_at=old["created_at"] if old else stamp, updated_at=stamp)
    food.setdefault("definitions", {})[definition["id"]] = definition
    return definition


def _link(item, row, food, previous=None):
    if not isinstance(item, dict) or not isinstance(item.get("id"), str):
        raise ValueError("Select a food restriction.")
    definition = definitions(food).get(item["id"])
    if not definition or (definition["archived"] and not previous) or item.get("type") not in (*TYPES, PENDING):
        raise ValueError("Choose an active restriction and a valid classification.")
    url = item.get("url", "")
    if not isinstance(url, str) or (url and url not in row["references"] and url != (previous or {}).get("url")):
        raise ValueError("Choose a reference attached to this condition.")
    from PushShoppingList.services.condition_dietary_evidence import TARGETS
    target = item.get("target", (previous or {}).get("target", TARGETS[0]))
    if target not in TARGETS:
        raise ValueError("Choose a restriction target type.")
    values = dict(id=item["id"], type=item["type"], url=url, target=target)
    for key, limit in (("explanation", 400), ("passage", 8010)):
        value = item.get(key, "")
        if not isinstance(value, str) or len(value) > limit:
            raise ValueError("Check the explanation and passage lengths.")
        values[key] = value.strip()
    if previous and all(previous.get(k, TARGETS[0] if k == "target" else None) == v for k, v in values.items()):
        return previous
    if previous and previous["url"] == url and is_dietary_source(previous):
        values["dietary_source"] = True
    stamp = now()
    link = dict(values, approved=False, created_at=previous["created_at"] if previous else stamp,
                updated_at=stamp, last_reviewed=None)
    # A manual citation is reading material, never a proof or an approved fetch URL.
    if (previous and previous.get("excerpt") and previous["url"] == url
            and previous["passage"] == values["passage"]):
        link["excerpt"] = previous["excerpt"]
    if previous and previous.get("association_proof"):
        link["association_proof"] = previous["association_proof"]
    return link


def save_links(food, edit, row):
    if not isinstance(edit, dict) or edit.get("revision") != library.revision(food):
        raise library.StaleLibrary
    cid = row["id"]
    existing = {item["id"]: item for item in links(food, cid)}
    clean = []
    for item in library._list(edit.get("links"), 100):
        prior = existing.get(item.get("id")) if isinstance(item, dict) and isinstance(item.get("id"), str) else None
        link = _link(item, row, food, prior)
        if any(other["id"] == link["id"] for other in clean):
            raise ValueError("This condition already has that food restriction.")
        clean.append(link)
    food.setdefault("links", {})[cid] = clean


def is_dietary_source(link):
    proof = link.get("association_proof", {})
    return (link.get("dietary_source") or link.get("proof", {}).get("origin") == "discovered"
            or (proof.get("origin") == "discovered" and proof["url"] == link["url"]))


def approved_urls(row):
    return [url for url in row["references"] if row.get("reference_details", {}).get(url, {}).get("reviewed_at")]


def topic(row):
    return library.revision([row[k] for k in ("name", "kind", "aliases", "abbreviations")])


def ai_source(db, row, url, cutoff, *, partial=True):
    last, _, report, _ = reviews.latest(db, row, url)
    if (combined._current(row, url, last, report) == "current" and report["time"] >= cutoff
            and report.get("validator_revision") == ai.VALIDATOR_REVISION and not report.get("truncated")
            and report.get("checks", {}).get("relevance", {}).get("status") == "supported"
            and report.get("overall") != "conflict"
            and not any(check.get("status") == "conflict" for check in report["checks"].values())):
        complete = (report.get("overall") == "verified" or
                    (report.get("overall") == "enhanced" and report.get("content_status") == "supported"))
        if (partial and report.get("overall") in ("partial", "enhanced", "verified")) or (
                complete and all(report["checks"].get(k, {}).get("status") == "supported" for k in ai.CHECKS)):
            return report["source_hash"]


def candidate_allowed(db, row, url):
    """A prior contradiction must never be retried as an unreviewed article."""
    if url not in row["references"]:
        return False
    _, _, report, success = reviews.latest(db, row, url)
    return all(r.get("overall") != "conflict" and
               not any(check.get("status") == "conflict" for check in r.get("checks", {}).values())
               for r in (report, success) if r)


def _sources(rows, food):
    """Compare saved evidence with newer reviews without touching the condition assessment."""
    latest, verified = {}, {}
    days = 90
    if food.get("sources"):
        with reviews.database() as db:
            days = monitor._read(db)["review_days"]
            for cid, items in food["sources"].items():
                for url, check in items.items():
                    if cid not in rows:
                        continue
                    last = next(reviews.events(db, rows[cid], url, 1), {})
                    if last and url in rows[cid]["references"]:
                        verified[cid, url] = ai_source(db, rows[cid], url, time.time()-days*86400)
                        if check.get("origin") == "candidate" and not candidate_allowed(db, rows[cid], url):
                            continue
                    latest[cid, url] = (last.get("source_hash") if last.get("time", 0) > check["time"]
                                        else check["hash"])
    return latest, verified, time.time() - days * 86400


def _current_source(row, proof, sources):
    latest, verified, cutoff = sources
    if not row:
        return False
    trusted = (proof["url"] in approved_urls(row) or proof.get("origin") == "discovered"
               or (proof.get("origin") in ("candidate","restriction_review") and proof["url"] in row["references"])
               or (proof.get("origin") == "ai" and verified.get((row["id"], proof["url"])) == proof["source_hash"]))
    return (trusted and proof["time"] >= cutoff and proof["topic"] == topic(row)
            and proof["source_hash"] == latest.get((row["id"], proof["url"])))


def _current(row, proof, definition, sources):
    return (_current_source(row, proof, sources)
            and (not proof.get("guidance") or _current_source(row, proof["guidance"], sources))
            and proof["definition"] == library.revision(definition)
            and not (definition or {}).get("archived"))


def _group(food, rows, sources):
    """Resolve conflicts across articles before choosing candidates for bulk operations."""
    groups = defaultdict(list)
    for p in food.get("proposals", {}).values():
        if p.get("closed") == "superseded":
            continue
        cid = p["condition"]
        definition = by_name(food, p["name"])
        if _current(rows.get(cid), p, definition, sources):
            groups[cid, library.key(p["name"])].append(p)
    return groups


def _conflict(group):
    return any(p["verdict"] == CONFLICT for p in group) or len({
        p["type"] for p in group if p["verdict"] == WAITING and p["type"] in TYPES}) > 1


def already_reviewed(previous, candidate):
    """An admin-only decision settles the same proposal, never stronger or changed evidence."""
    if not previous.get("ai_resolution") or previous.get("closed") not in ("dismissed", "saved"):
        return False
    if not condition_food_terms.equivalent(previous["name"], candidate["name"]):
        return False
    if any(previous.get(key) != candidate.get(key) for key in (
            "condition", "topic", "type", "target", "verdict", "url", "source_hash", "passage")):
        return False
    for field in ("guidance", "conflict_evidence"):
        before, after = previous.get(field) or {}, candidate.get(field) or {}
        if any(before.get(k) != after.get(k) for k in ("url", "source_hash", "passage")):
            return False
    return True


def _status(row, link, definition, sources, group):
    from PushShoppingList.services.condition_dietary_evidence import TARGETS
    if _conflict(group):
        return CONFLICT
    if link.get("type") == PENDING:
        proof = link.get("association_proof")
        return (ASSOCIATED if _current(row, proof, definition, sources) else STALE) if proof else UNREVIEWED
    if link.get("type") not in TYPES or link.get("target", TARGETS[0]) not in TARGETS:
        return MISSING
    proof = link.get("proof")
    if not proof:
        if any(p["verdict"] == WAITING and p["type"] == link["type"] and not p.get("closed") for p in group):
            return WAITING
        if link.get("origin") == "general":
            from PushShoppingList.services.condition_general_ai import LABEL
            return LABEL
        if link.get("origin") == "admin_correction":
            return "Admin correction · Unverified"
        return MISSING if link["url"] or link["explanation"] or group else UNREVIEWED
    if not _current(row, proof, definition, sources):
        return STALE
    if any(p["type"] in TYPES and p["type"] != link["type"] and p["verdict"] == WAITING for p in group):
        return CONFLICT
    return VERIFIED if link["approved"] else WAITING


def _explain(p, status, duplicate, preserved):
    if status == STALE:
        return "The condition, source or restriction changed or expired. Run a new food restriction review."
    if status == CONFLICT:
        return "The guidance conflicts with another finding or saved link. Compare the evidence and review the classification."
    if preserved:
        return "The current verified restriction is protected. Review the existing association before replacing it."
    if duplicate:
        return "Another proposal, draft or saved link covers this restriction. Review that entry first."
    if status == MISSING:
        return p.get("reason") or "This citation needs a direct dietary instruction. Revalidate saved passages or find stronger evidence."
    return ""


def _legacy_overlap(p):
    conflict = p.get("conflict_evidence")
    return (conflict and "verdict" not in conflict
            and conflict["url"] == p["url"] and conflict["pid"] == p["pid"])


def catalog(rows, food, actor=None, *, links_only=False):
    from PushShoppingList.services import condition_general_ai
    from PushShoppingList.services.condition_dietary_evidence import clean_name, review_option, EVIDENCE_VERSION
    sources = _sources(rows, food)
    groups = _group(food, rows, sources)
    items, queue, history = {}, [], []
    ai_approved = condition_general_ai.approved_links(rows, food)
    for cid, row in rows.items():
        items[cid] = []
        for link in links(food, cid):
            d = definitions(food)[link["id"]]
            group = groups[cid, library.key(d["name"])]
            status = _status(row, link, d, sources, group)
            checked = food.get("checked", {}).get(library.revision([cid, link]))
            if checked and status == UNREVIEWED:
                status = MISSING
            association = link.get("association_proof")
            associated = status == VERIFIED or bool(association and _current(row, association, d, sources))
            items[cid].append(dict(link, type=link.get("type") or "", status=status, association_verified=associated,
                                   ai_approved=(cid, link["id"]) in ai_approved,
                                   last_reviewed=link["last_reviewed"] or checked))
    if links_only:
        return dict(definitions=definitions(food), links=items)
    seen = set()
    for p in sorted(food.get("proposals", {}).values(), key=lambda x: (not x.get("draft_by"), x["verdict"] != WAITING)):
        if p.get("closed"):
            if actor and p["closed"] in ("saved", "dismissed") and (
                    p["closed"] == "saved" or p.get("closed_by", p.get("draft_by", actor)) == actor):
                history.append({k: p[k] for k in ("id", "condition", "name", "type", "target", "explanation",
                                "url", "title", "publisher", "passage", "pid", "citations", "guidance",
                                "closed", "closed_at", "ai_resolution") if k in p})
            continue
        if p.get("draft_by") and p["draft_by"] != actor:
            continue
        cid, name = p["condition"], library.key(p["name"])
        row = rows.get(cid)
        d = by_name(food, p["name"])
        current = next((l for l in items.get(cid, []) if d and l["id"] == d["id"]), None)
        group = groups[cid, name]
        status = p["verdict"]
        if not row or not row["active"] or p not in group or library.revision(
                next((l for l in links(food, cid) if d and l["id"] == d["id"]), None)) != p["baseline"]:
            status = STALE
        elif _conflict(group) or (current and p["type"] in TYPES and current["type"] != p["type"] and current["approved"]):
            status = CONFLICT
        preserved = bool(current and current["status"] == VERIFIED and p.get("preserve", True))
        duplicate = bool((current and current["status"] == VERIFIED and status == WAITING
                          and current["type"] == p["type"] and current["explanation"] == p["explanation"]
                          and current["url"] == p["url"]) or (cid, name) in seen
                         or any(other.get("draft_by") and other["draft_by"] != actor
                                and not other.get("closed") for other in group))
        reason = _explain(p, status, duplicate, preserved)
        # Older evidence searches sometimes flagged the original article as
        # contradicting itself. Keep the conflict blocked for individual comparison.
        if (status == CONFLICT and p["verdict"] == CONFLICT and not current and _legacy_overlap(p)
                and len(group) == 1 and review_option(p, food, row)):
            reason = ("Both excerpts start at the same passage. Compare them under View Supporting Evidence. "
                      "If they support a discussion flag, open Edit Suggestion, choose Individual consideration and check the change.")
        valid = True
        try:
            clean_name(p["name"])
        except ValueError as exc:
            valid = False
            if status in (MISSING, WAITING):
                reason = str(exc)
        eligible = status == WAITING and not reason
        draft = bool(p.get("draft_by"))
        if valid and status in (WAITING, MISSING) and not preserved:
            seen.add((cid, name))
        allowed = valid and status in (WAITING, MISSING) and not duplicate and not preserved
        alternative = review_option(p, food, row) if allowed and status == MISSING and not p.get("approved_at") and not (
            current and current["approved"] and current["type"] != "Review") else ""
        individual = any(ref.get("origin") == "candidate" for ref in (p, p.get("guidance", {})))
        # Bulk attachment may fill in evidence for a saved restriction. New foods,
        # changed classifications and manual corrections still need their own decision.
        can_attach = bool(eligible and current and p.get("citations") and p.get("passage")
                          and p["type"] in TYPES and p["type"] == current["type"]
                          and p.get("target", "Ingredient") == current.get("target", "Ingredient")
                          and not current["approved"] and not current.get("excerpt")
                          and current.get("origin") != "admin_correction"
                          and (not p.get("guidance") or p["guidance"].get("citations")))
        queue.append(dict({k: v for k, v in p.items() if k not in (
                              "draft_by", "approved_by", "rechecked_by", "evidence_history", "source_idea")}, current=current, status=status,
                          draft=draft, duplicate=duplicate, blocked_reason=reason, eligible=eligible, preserved=preserved,
                          can_attach=can_attach, review_sources=individual or bool(current and current.get("origin") == "admin_correction"),
                          approved_draft=eligible and draft and not p.get("held") and bool(p.get("approved_at")),
                          can_draft=allowed and not draft, can_resolve=allowed and status == MISSING,
                          review_option=alternative, rechecked=p.get("recheck_version") == EVIDENCE_VERSION,
                          can_recheck=valid and status in (WAITING, MISSING) and not preserved and not p.get("approved_at")))
    condition_general_ai.project(rows, food, actor, queue, history)
    view = dict(revision=library.revision(food), definitions=definitions(food), links=items, queue=queue, history=history)
    if actor:
        # The table and the bulk search share the same decision. A pending quote
        # can be shown to its reviewer without writing it to the saved restriction.
        ready = {(p["condition"], p["current"]["id"]) for p in queue
                 if not p.get("general") and p.get("current") and p["eligible"] and p.get("citations")}
        for cid, group in items.items():
            for link in group:
                if (not rows[cid]["active"] or definitions(food)[link["id"]]["archived"]
                        or link["association_verified"] or link["ai_approved"] or link.get("origin") == "general"):
                    continue
                if (cid, link["id"]) in ready:
                    link["evidence_state"] = "found"
                elif link.get("passage", "").strip() and link.get("excerpt", {}).get("url"):
                    link["evidence_state"] = "manual"
                else:
                    link["evidence_state"] = "missing"
        # Context belongs to the admin view only. It cannot grant verification or
        # become a saved passage when an unrelated field is edited.
        view["passage_previews"] = {}
        for cid, entry in food.get("completion", {}).items():
            if cid not in rows or not entry.get("previews"):
                continue
            for link in items[cid]:
                preview = entry["previews"].get(link["id"])
                if (preview and preview["time"] >= sources[2] and not link["passage"] and not link["approved"] and
                        preview["topic"] == topic(rows[cid]) and preview["reference"] == link["url"] and
                        preview["name"] == definitions(food)[link["id"]]["name"] and
                        preview["reference"] in rows[cid]["references"] and
                        ("guidance" not in preview or preview["guidance"]["url"] in rows[cid]["references"])):
                    view["passage_previews"].setdefault(cid, {})[link["id"]] = preview
        from PushShoppingList.services import condition_classifications
        view["verification_errors"] = {cid:entry.get("errors", []) + entry.get("warnings", [])
                                       for cid, entry in food.get("completion", {}).items()
                                       if entry.get("errors") or entry.get("warnings")}
        condition_classifications.project(rows, food, actor, view)
        index = ingredients.index(actor)
        view["ingredient_revision"] = library.revision(index)
        view["matches"] = ingredients.project(food, view, actor, index, rows)
        for p in queue:
            p["candidates"] = [dict(name=index[m["id"]]["name"], kind=m["kind"]) for m in
                               ingredients.suggest(p, index, p.get("derivatives", False))] if p.get("match") else []
    return view


def recommendations(rows, food, *, assessed=None):
    """Explicit allowlist. No review drafts, identifiers of administrators or private user records."""
    if not food.get("links"):
        return {}
    result = defaultdict(list)
    for cid, items in (assessed if assessed is not None else catalog(rows, food)["links"]).items():
        for link in items:
            if rows[cid]["active"] and link["status"] == VERIFIED:
                d = definitions(food)[link["id"]]
                result[cid].append(dict(food_id=d["id"], name=d["name"], terms=d["terms"], type=link["type"],
                                        explanation=link["explanation"], url=link["url"],
                                        qualification=link["proof"].get("qualification", "")))
    return result


def _publish(food, rows, approved, actor):
    # Resolve newly approved definitions once even if several conditions share one.
    index = ingredients.index(actor) if any(item.get("match") for item in approved) else {}
    for item in approved:
        cid = item["condition"]
        row = rows[cid]
        food["proposals"][item["id"]].update(approved_by=actor, approved_at=item.get("approved_at") or now())
        d = by_name(food, item["name"]) or condition_food_terms.definition(food, item["name"])
        if not d:
            d = _definition(food, dict(name=item["name"], terms=item["terms"]))
            # A second condition can propose this same new definition in a separate draft.
            # Keep it eligible only if the vocabulary has not changed under the reviewer.
            for other in food["proposals"].values():
                if (not other.get("closed") and other["definition"] == library.revision(None)
                        and condition_food_terms.equivalent(other["name"], d["name"])
                        and (other["terms"] == d["terms"] or
                             (other["terms"] == [other["name"]] and d["terms"] == [d["name"]]))):
                    other.update(name=d["name"], terms=d["terms"], definition=library.revision(d))
        previous = next((l for l in links(food, cid) if l["id"] == d["id"]), None)
        # Discovered sources belong to the restriction, never silently edit condition references.
        record = dict(row, references=[*row["references"], item["url"]]) if item.get("origin") == "discovered" else row
        association_only = item["type"] == PENDING
        link = previous if association_only and previous else _link(dict(item, id=d["id"]), record, food, previous)
        proof = {k: item[k] for k in ("pid", "publisher", "source_hash", "url", "topic", "time")}
        proof.update({k:item[k] for k in ("citations", "origin", "qualification", "title", "guidance", "destination") if k in item})
        proof.update(definition=library.revision(d))
        if proof.get("origin") == "candidate":
            proof["origin"] = "restriction_review"
        if proof.get("guidance", {}).get("origin") == "candidate":
            proof["guidance"] = dict(proof["guidance"], origin="restriction_review")
        if association_only:
            # Attach evidence without changing the existing classification, endorsement or personal rules.
            link = dict(link, association_proof=proof)
        else:
            link = dict(link, approved=True, proof=proof, updated_at=now(), last_reviewed=now()[:10])
            link.pop("excerpt", None)
            if item.get("guidance"):
                link["association_proof"] = {k:v for k,v in proof.items() if k != "guidance"}
            link.pop("classification_reason", None)
            link.pop("ai_check", None)
            link.pop("origin", None)
            if item.get("model"):
                link["model"] = item["model"]
            else:
                link.pop("model", None)
        food.setdefault("links", {})[cid] = [l for l in links(food, cid) if l["id"] != d["id"]] + [link]
        # Retire only the initiating administrator's unchanged idea after accepting the actual food.
        source_idea = food["proposals"][item["id"]].get("source_idea")
        if source_idea and condition_food_terms.equivalent(source_idea["name"], d["name"]):
            idea = food.get("general_suggestions", {}).get(source_idea["id"])
            if (idea and idea["owner"] == actor and idea["condition"] == cid and not idea.get("closed")
                    and library.revision(idea) == source_idea["revision"]):
                idea.update(closed="superseded", closed_at=now(), replacement=item["id"])
        if item.get("match"):
            ingredients.scan(food, cid, link, actor, index, item.get("derivatives", False))
        for other in food["proposals"].values():
            if (not other.get("closed") and other.get("draft_by", actor) == actor and other["condition"] == cid
                    and library.key(other["name"]) == library.key(d["name"])):
                other.update(closed="saved" if item["id"] == other["id"] else "superseded", closed_at=now(), closed_by=actor)


PUBLISH = {"publish", "publish_all", "accept", "accept_all", "attach_all"}
REVIEW_FLAGS = {"review_flag", "review_flag_all"}
AI_ACTIONS = {"save_ai", "save_ai_all", "approve_ai_all", "save_ai_revision", "keep_correction", "dismiss_ai"}
DECISIONS = PUBLISH | REVIEW_FLAGS | AI_ACTIONS | {"stage", "stage_all", "unstage", "dismiss", "edit", "save_draft", "save_all",
                       "revalidate", "revalidate_all"}


def scoped(queue, ids):
    if ids is None:
        return queue
    ids = library._list(ids, 5000)
    if not ids or not all(isinstance(i, str) for i in ids) or len(set(ids)) != len(ids):
        raise ValueError("Choose distinct suggestions from the current queue.")
    wanted = set(ids)
    chosen = [p for p in queue if p["id"] in wanted]
    if len(chosen) != len(ids):
        raise library.StaleLibrary
    return chosen


def _select(view, payload):
    action = payload["action"]
    bulk = action.endswith("_all")
    if (bulk or action in AI_ACTIONS or action in ("accept", "review_flag")) and payload.get("confirmed") is not True:
        raise ValueError("Confirm this action first.")
    chosen = scoped(view["queue"], payload.get("ids")) if bulk else [
        p for p in view["queue"] if p["id"] == payload.get("id")]
    if action == "attach_all":
        if payload.get("ids") is None or payload.get("reviewed_sources") is not True:
            raise ValueError("Select the restrictions and confirm you reviewed their supporting passages.")
        if not all(p.get("can_attach") for p in chosen):
            raise ValueError("Only ready evidence for existing, unchanged restrictions can be attached together.")
        return chosen
    if action in AI_ACTIONS:
        if bulk and payload.get("ids") is None:
            raise ValueError("Select the general AI suggestions to save.")
        flag = {"approve_ai_all":"can_approve_ai", "save_ai_revision":"can_revise_ai",
                "keep_correction":"can_keep_correction"}.get(action, "can_save_ai")
        chosen = [p for p in chosen if p.get("general") and (action == "dismiss_ai" or p[flag])]
    else:
        chosen = [p for p in chosen if not p.get("general")]
    if action in ("stage", "stage_all"):
        chosen = [p for p in chosen if p["eligible"] and not (p["draft"] if bulk else p["approved_draft"])]
    if action in ("publish", "publish_all"):
        chosen = [p for p in chosen if p["approved_draft"]]
    if action in ("accept", "accept_all"):
        chosen = [p for p in chosen if p["eligible"]]
    if action in PUBLISH:
        if bulk:
            chosen = [p for p in chosen if not p["review_sources"]]
        elif any(p["review_sources"] for p in chosen) and payload.get("reviewed_sources") is not True:
            raise ValueError("Review the cited passages and confirm this restriction individually.")
    if action in ("save_draft", "save_all"):
        seen = set()
        available = []
        for p in sorted(chosen, key=lambda p: not p["eligible"]):
            key = p["condition"], library.key(p["name"])
            if p["can_draft"] and key not in seen:
                available.append(p)
                seen.add(key)
        chosen = available
    if action in ("revalidate", "revalidate_all"):
        chosen = [p for p in chosen if p["can_recheck"]]
    if action in REVIEW_FLAGS:
        if bulk and payload.get("ids") is None:
            raise ValueError("Choose the suggestions to change to Individual consideration.")
        chosen = [p for p in chosen if p["review_option"]]
    if not chosen:
        raise ValueError("No eligible suggestions. Refresh and review the current evidence.")
    return chosen


def _decide(food, rows, payload, actor):
    from PushShoppingList.services import condition_restriction_resolution as resolution
    from PushShoppingList.services.condition_dietary_evidence import validate_edit
    action = payload["action"]
    view = catalog(rows, food, actor)
    chosen = _select(view, payload)
    if action in AI_ACTIONS:
        from PushShoppingList.services import condition_general_ai
        return condition_general_ai.decide(food, rows, chosen, action, actor)
    skipped = dict(payload["skipped_ids"]) if action in PUBLISH else {}
    pool, approved, additions = {}, [], defaultdict(int)
    changed = 0
    for item in chosen:
        p = food["proposals"][item["id"]]
        cid = p["condition"]
        if action in PUBLISH:
            if item["id"] in skipped:
                continue
            if not item["current"] and len(links(food, cid)) + additions[cid] >= 100:
                skipped[item["id"]] = p["name"] + " · This condition has reached its restriction limit."
                continue
            additions[cid] += int(not item["current"])
            approved.append(item)
        elif action == "dismiss":
            p.update(closed="dismissed", closed_at=now(), closed_by=actor)
        elif action == "edit" or action in REVIEW_FLAGS:
            if item["approved_draft"] or item["status"] == STALE:
                raise ValueError("Release the approved draft or refresh the outdated source before editing.")
            p.setdefault("original", {k: p[k] for k in ("name", "type", "explanation", "verdict")})
            values = dict(p, type="Review") if action in REVIEW_FLAGS else payload
            validate_edit(p, values, food, rows[cid])
            if cid not in pool:
                pool[cid] = resolution.stored(food, rows[cid])
            resolution.recheck(p, rows[cid], food, pool[cid], actor)
            if action in REVIEW_FLAGS:
                if p["verdict"] != WAITING:
                    raise ValueError(p["name"] + " · Check the conflicting evidence individually. No drafts were changed.")
                p.update(draft_by=actor, held=True)
                changed += 1
            elif p["verdict"] == WAITING and p["type"] == "Review" and item["type"] != "Review" and _legacy_overlap(p):
                p["original"]["conflict_evidence"] = p.pop("conflict_evidence")
        elif action == "unstage":
            for key in ("draft_by", "approved_at", "approved_by", "held"):
                p.pop(key, None)
        elif action in ("save_draft", "save_all"):
            p.update(draft_by=actor, held=True)
        elif action in ("stage", "stage_all"):
            p.update(draft_by=actor, held=False, approved_at=now(), approved_by=actor)
        elif action in ("revalidate", "revalidate_all"):
            if cid not in pool:
                pool[cid] = resolution.stored(food, rows[cid])
            try:
                changed += resolution.recheck(p, rows[cid], food, pool[cid], actor)
            except ValueError as exc:
                skipped[item["id"]] = p["name"] + " · " + str(exc)
                p["reason"] = str(exc)
    if approved:
        _publish(food, rows, approved, actor)
    return dict(processed=len(chosen)-len(skipped), changed=changed, saved=len(approved),
                skipped=list(skipped.values()))


def _check_pages(items, rows, food):
    from PushShoppingList.services import health_reference_source as source, condition_dietary_evidence as dietary
    fetched, skipped = {}, {}
    for item in items:
        url = item["url"]
        if url not in fetched:
            try:
                fetched[url] = source.dietary_view(source.fetch(url))
            except source.ReviewError:
                fetched[url] = None
        page = fetched[url]
        if not page or item["source_hash"] != page["source_hash"] or page.get("truncated"):
            skipped[item["id"]] = item["name"] + (" · The source changed. Validate it again." if fetched[url]
                                                   else " · The source was unreachable. Retry later.")
            continue
        # Reconstruct the reviewed quote from the publisher, including for pre-upgrade drafts.
        try:
            ids = [b["pid"] for b in item.get("citations", [])] or [item["pid"]]
            blocks = dietary.citations({"passage_ids":ids}, page)
            if item["type"] == PENDING or item.get("guidance"):
                for block in blocks:
                    block["kind"] = page["passages"][block["pid"]]["kind"]
            check = dict(item, citations=blocks, title=page["title"])
            if item.get("guidance"):
                guide = item["guidance"]
                if guide["url"] not in fetched:
                    try:
                        fetched[guide["url"]] = source.dietary_view(source.fetch(guide["url"]))
                    except source.ReviewError:
                        fetched[guide["url"]] = None
                other = fetched[guide["url"]]
                if not other or other.get("truncated") or other["source_hash"] != guide["source_hash"]:
                    raise ValueError("The dietary guidance changed or was unreachable. Review both references again.")
                cited = dietary.citations({"passage_ids":[b["pid"] for b in guide["citations"]]}, other)
                if cited != guide["citations"]:
                    raise ValueError("The supporting guidance changed. Review the cited passages again.")
                check["guidance"] = dict(guide, citations=cited)
            dietary.validate_edit(check, item, food, rows[item["condition"]])
            if (check["verdict"] != WAITING or any(check.get(k, "") != item.get(k, "")
                    for k in ("name", "explanation", "qualification")) or
                    "\n".join(b["text"] for b in blocks) != item["passage"]):
                raise ValueError("Revalidate the suggestion and review the current instruction.")
        except ValueError as exc:
            skipped[item["id"]] = item["name"] + " · " + str(exc)
    if len(skipped) == len(items):
        raise ValueError(next(iter(skipped.values())))
    return skipped


def handle(payload, actor):
    from PushShoppingList.services import condition_classifications
    action = payload.get("action")
    from PushShoppingList.services import condition_allergen_scan
    if action in condition_allergen_scan.ACTIONS:
        return condition_allergen_scan.handle(payload, actor)
    if action == "ingredient_search":
        query = library.key(library._text(payload.get("query"), 80))
        index = ingredients.index(actor)
        return dict(ingredient_revision=library.revision(index),
                    results=[dict(id=i["id"], name=i["name"]) for i in index.values()
                             if any(query in library.key(n) for n in [i["name"], *i["aliases"]])][:30])
    if action == "check_saved":
        from PushShoppingList.services.condition_restriction_review import check_saved
        return check_saved(payload, actor)
    if action == "list":
        rows, _, _, _, food = library._read(with_food=True)
        return catalog(rows, food, actor)
    if isinstance(action, str) and action in PUBLISH:
        rows, _, _, _, food = library._read(with_food=True)
        if payload.get("revision") != library.revision(food):
            raise library.StaleLibrary
        chosen = _select(catalog(rows, food, actor), payload)
        skipped = _check_pages(chosen, rows, food)  # Never hold the workspace lock during HTTPS.
        payload = dict(payload, checked_ids=[p["id"] for p in chosen], skipped_ids=skipped)
    with workspace_write_lock("health_condition_library", lock_root=library._path().parent / ".locks"):
        rows, overrides, categories, kinds, food = library._read(with_food=True)
        if payload.get("revision") != library.revision(food):
            raise library.StaleLibrary
        summary = None
        if isinstance(action, str) and action in condition_classifications.ACTIONS:
            summary = condition_classifications.decide(food, rows, payload, actor, catalog(rows, food, actor))
        elif action == "correct_ai":
            from PushShoppingList.services import condition_general_ai
            summary = condition_general_ai.correct(food, rows, payload, actor, catalog(rows, food, actor))
        elif action in ingredients.ACTIONS:
            ingredients.decide(food, rows, actor, payload, catalog(rows, food, actor))
        elif action == "definition":
            _definition(food, payload)
        elif isinstance(action, str) and action in DECISIONS:
            if action in PUBLISH and payload["checked_ids"] != [
                    p["id"] for p in _select(catalog(rows, food, actor), payload)]:
                raise library.StaleLibrary
            summary = _decide(food, rows, payload, actor)
        else:
            raise ValueError("Unknown restriction action.")
        library._write(overrides, categories, kinds, food)
        result = catalog(rows, food, actor)
        if summary:
            result.update(summary=summary, skipped=summary["skipped"])
        return result
