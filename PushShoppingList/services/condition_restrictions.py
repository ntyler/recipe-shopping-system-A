"""Shared food definitions and condition links. Only the public projection reaches personal settings."""
from collections import defaultdict
from datetime import datetime, timezone
import re
import time
from uuid import uuid4

from PushShoppingList.services import condition_library as library, condition_ingredients as ingredients
from PushShoppingList.services import health_reference_combined as combined, health_reference_ai as ai
from PushShoppingList.services import health_reference_monitor as monitor, health_reference_reviews as reviews
from PushShoppingList.services.file_lock_service import workspace_write_lock

TYPES = ("Avoid", "Limit", "Review")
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
    owner = by_name(food, name)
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
    if not definition or (definition["archived"] and not previous) or item.get("type") not in TYPES:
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
    return dict(values, approved=False, created_at=previous["created_at"] if previous else stamp,
                updated_at=stamp, last_reviewed=None)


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
    return link.get("dietary_source") or link.get("proof", {}).get("origin") == "discovered"


def approved_urls(row):
    return [url for url in row["references"] if row.get("reference_details", {}).get(url, {}).get("reviewed_at")]


def topic(row):
    return library.revision([row[k] for k in ("name", "kind", "aliases", "abbreviations")])


def ai_source(db, row, url, cutoff):
    last, _, report, _ = reviews.latest(db, row, url)
    if (combined._current(row, url, last, report) == "current" and report["time"] >= cutoff
            and report.get("validator_revision") == ai.VALIDATOR_REVISION and not report.get("truncated")
            and (report.get("overall") == "verified" or
                 (report.get("overall") == "enhanced" and report.get("content_status") == "supported"))
            and all(report["checks"].get(k, {}).get("status") == "supported" for k in ai.CHECKS)):
        return report["source_hash"]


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
                    latest[cid, url] = (last.get("source_hash") if last.get("time", 0) > check["time"]
                                        else check["hash"])
    return latest, verified, time.time() - days * 86400


def _current(row, proof, definition, sources):
    latest, verified, cutoff = sources
    if not row:
        return False
    trusted = (proof["url"] in approved_urls(row) or proof.get("origin") == "discovered"
               or (proof.get("origin") == "ai" and verified.get((row["id"], proof["url"])) == proof["source_hash"]))
    return (trusted and proof["time"] >= cutoff
            and proof["topic"] == topic(row) and proof["source_hash"] == latest.get((row["id"], proof["url"]))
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
        p["type"] for p in group if p["verdict"] == WAITING}) > 1


def _status(row, link, definition, sources, group):
    if _conflict(group):
        return CONFLICT
    proof = link.get("proof")
    if not proof:
        if any(p["verdict"] == WAITING and p["type"] == link["type"] and not p.get("closed") for p in group):
            return WAITING
        return MISSING if link["url"] or link["explanation"] or group else UNREVIEWED
    if not _current(row, proof, definition, sources):
        return STALE
    if any(p["type"] != link["type"] and p["verdict"] == WAITING for p in group):
        return CONFLICT
    return VERIFIED if link["approved"] else WAITING


def catalog(rows, food, actor=None):
    sources = _sources(rows, food)
    groups = _group(food, rows, sources)
    items, queue = {}, []
    for cid, row in rows.items():
        items[cid] = []
        for link in links(food, cid):
            d = definitions(food)[link["id"]]
            group = groups[cid, library.key(d["name"])]
            status = _status(row, link, d, sources, group)
            checked = food.get("checked", {}).get(library.revision([cid, link]))
            if checked and status == UNREVIEWED:
                status = MISSING
            items[cid].append(dict(link, status=status, last_reviewed=link["last_reviewed"] or checked))
    seen = set()
    for p in sorted(food.get("proposals", {}).values(), key=lambda x: not x.get("draft_by")):
        if p.get("closed") or (p.get("draft_by") and p["draft_by"] != actor):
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
        elif _conflict(group) or (current and current["type"] != p["type"] and current["approved"]):
            status = CONFLICT
        preserved = bool(current and current["status"] == VERIFIED and p.get("preserve") and status == WAITING)
        duplicate = bool((current and current["status"] == VERIFIED and status == WAITING
                          and current["type"] == p["type"] and current["explanation"] == p["explanation"]
                          and current["url"] == p["url"]) or (cid, name) in seen
                         or any(other.get("draft_by") and not other.get("closed") and other != p for other in group))
        if status == WAITING:
            seen.add((cid, name))
        queue.append(dict({k: v for k, v in p.items() if k != "draft_by"}, current=current, status=status,
                          draft=bool(p.get("draft_by")), duplicate=duplicate,
                          preserved=preserved, eligible=status == WAITING and not duplicate and not preserved))
    view = dict(revision=library.revision(food), definitions=definitions(food), links=items, queue=queue)
    if actor:
        index = ingredients.index(actor)
        view["ingredient_revision"] = library.revision(index)
        view["matches"] = ingredients.project(food, view, actor, index, rows)
        for p in queue:
            p["candidates"] = [dict(name=index[m["id"]]["name"], kind=m["kind"]) for m in
                               ingredients.suggest(p, index, p.get("derivatives", False))] if p.get("match") else []
    return view


def recommendations(rows, food):
    """Explicit allowlist. No review drafts, identifiers of administrators or private user records."""
    if not food.get("links"):
        return {}
    result = defaultdict(list)
    for cid, items in catalog(rows, food)["links"].items():
        for link in items:
            if rows[cid]["active"] and link["status"] == VERIFIED:
                d = definitions(food)[link["id"]]
                result[cid].append(dict(name=d["name"], terms=d["terms"], type=link["type"],
                                        explanation=link["explanation"], url=link["url"],
                                        qualification=link["proof"].get("qualification", "")))
    return result


def _publish(food, rows, approved, actor):
    # Resolve newly approved definitions once even if several conditions share one.
    index = ingredients.index(actor) if any(item.get("match") for item in approved) else {}
    for item in approved:
        cid = item["condition"]
        row = rows[cid]
        d = by_name(food, item["name"])
        if not d:
            d = _definition(food, dict(name=item["name"], terms=item["terms"]))
            # A second condition can propose this same new definition in a separate draft.
            # Keep it eligible only if the vocabulary has not changed under the reviewer.
            for other in food["proposals"].values():
                if (not other.get("closed") and other["definition"] == library.revision(None)
                        and library.key(other["name"]) == library.key(d["name"]) and other["terms"] == d["terms"]):
                    other["definition"] = library.revision(d)
        previous = next((l for l in links(food, cid) if l["id"] == d["id"]), None)
        # Discovered sources belong to the restriction, never silently edit condition references.
        record = dict(row, references=[*row["references"], item["url"]]) if item.get("origin") == "discovered" else row
        link = _link(dict(item, id=d["id"]), record, food, previous)
        proof = {k: item[k] for k in ("pid", "publisher", "source_hash", "url", "topic", "time")}
        proof.update({k:item[k] for k in ("citations", "origin", "qualification", "title") if k in item})
        proof.update(definition=library.revision(d))
        link = dict(link, approved=True, proof=proof, updated_at=now(), last_reviewed=now()[:10])
        food.setdefault("links", {})[cid] = [l for l in links(food, cid) if l["id"] != d["id"]] + [link]
        if item.get("match"):
            ingredients.scan(food, cid, link, actor, index, item.get("derivatives", False))
        for other in food["proposals"].values():
            if (not other.get("closed") and other["condition"] == cid
                    and library.key(other["name"]) == library.key(d["name"])):
                other.update(closed="saved" if item["id"] == other["id"] else "superseded", closed_at=now())


def _select(view, payload):
    action = payload["action"]
    if action in ("stage_all", "publish_all"):
        if payload.get("confirmed") is not True:
            raise ValueError("Confirm the bulk action first.")
        chosen = [p for p in view["queue"] if p["eligible"] and p["draft"] == (action == "publish_all")]
    else:
        chosen = [p for p in view["queue"] if p["id"] == payload.get("id")]
    if not chosen:
        raise ValueError("No eligible suggestions. Refresh and review the current evidence.")
    return chosen


def _decide(food, rows, payload, actor):
    from PushShoppingList.services.condition_dietary_evidence import validate_edit
    action = payload["action"]
    view = catalog(rows, food, actor)
    chosen = _select(view, payload)
    if action in ("publish", "publish_all"):
        chosen = [p for p in chosen if p["id"] not in payload["skipped_ids"]]
    for item in chosen:
        p = food["proposals"][item["id"]]
        if action == "dismiss":
            p.update(closed="dismissed", closed_at=now())
            continue
        if action == "edit":
            if p.get("draft_by") or item["status"] == STALE:
                raise ValueError("Discard the draft or recheck outdated evidence before editing.")
            p.setdefault("original", {k: p[k] for k in ("name", "type", "explanation", "verdict")})
            validate_edit(p, payload, food, rows[p["condition"]])
            continue
        if action == "unstage":
            p.pop("draft_by", None)
            continue
        if not item["eligible"] or item["draft"] != (action in ("publish", "publish_all")):
            raise ValueError("This suggestion needs a fresh review or is already in a draft.")
        if not item["draft"]:
            p.update(draft_by=actor, approved_at=now())
    if action in ("publish", "publish_all"):
        _publish(food, rows, chosen, actor)
        if any(len(links(food, item["condition"])) > 100 for item in chosen):
            raise ValueError("Review the condition's restriction limit before saving.")


def _check_pages(items):
    from PushShoppingList.services import health_reference_source as source
    fetched, skipped = {}, {}
    for item in items:
        url = item["url"]
        if url not in fetched:
            try:
                fetched[url] = source.fetch(url)["source_hash"]
            except source.ReviewError:
                fetched[url] = None
        if item["source_hash"] != fetched[url]:
            skipped[item["id"]] = item["name"] + (" · The source changed. Validate it again." if fetched[url]
                                                   else " · The source was unreachable. Retry later.")
    if len(skipped) == len(items):
        raise ValueError(next(iter(skipped.values())))
    return skipped


def handle(payload, actor):
    action = payload.get("action")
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
    if action in ("publish", "publish_all"):
        rows, _, _, _, food = library._read(with_food=True)
        if payload.get("revision") != library.revision(food):
            raise library.StaleLibrary
        chosen = _select(catalog(rows, food, actor), payload)
        if not all(p["eligible"] and p["draft"] for p in chosen):
            raise ValueError("Only current approved drafts can be saved.")
        skipped = _check_pages(chosen)  # Never hold the workspace lock during HTTPS.
        payload = dict(payload, checked_ids=[p["id"] for p in chosen], skipped_ids=skipped)
    with workspace_write_lock("health_condition_library", lock_root=library._path().parent / ".locks"):
        rows, overrides, categories, kinds, food = library._read(with_food=True)
        if payload.get("revision") != library.revision(food):
            raise library.StaleLibrary
        if action in ingredients.ACTIONS:
            ingredients.decide(food, rows, actor, payload, catalog(rows, food, actor))
        elif action == "definition":
            _definition(food, payload)
        elif action in ("dismiss", "stage", "stage_all", "publish", "publish_all", "unstage", "edit"):
            if action in ("publish", "publish_all") and payload["checked_ids"] != [
                    p["id"] for p in _select(catalog(rows, food, actor), payload)]:
                raise library.StaleLibrary
            _decide(food, rows, payload, actor)
        else:
            raise ValueError("Unknown restriction action.")
        library._write(overrides, categories, kinds, food)
        result = catalog(rows, food, actor)
        if action in ("publish", "publish_all"):
            result["skipped"] = list(payload["skipped_ids"].values())
        return result
