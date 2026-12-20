"""Recheck dietary evidence locally, without fetching a page or making a model request."""
import re
import time

from PushShoppingList.services import condition_dietary_evidence as evidence
from PushShoppingList.services import condition_library as library, condition_restrictions as foods
from PushShoppingList.services import health_reference_monitor as monitor, health_reference_reviews as reviews
from PushShoppingList.services import health_reference_evidence as context
from PushShoppingList.services import health_reference_source as source


def snapshot(page, origin, stamp, row):
    # source.extract already bounds the size and number of passages. Keep no HTML or user notes.
    blocks = {pid: {k: block[k] for k in ("kind", "position", "text", "section", "introduced_by") if k in block}
              for pid, block in page["passages"].items() if not page.get("navigation_only")
              and block.get("url") == page["url"] and block.get("source_hash") == page["source_hash"]}
    return dict(hash=page["source_hash"], time=stamp, origin=origin, topic=foods.topic(row), destination=page["url"],
                title=page["title"], publisher=page["publisher"], blocks=blocks)


def stored(food, row):
    """Collect only current, trusted public excerpts for this condition, keeping article boundaries."""
    cid = row["id"]
    articles = {}
    saved = food.get("sources", {}).get(cid, {})
    topic = foods.topic(row)
    with reviews.database() as db:
        cutoff = time.time() - monitor._read(db)["review_days"] * 86400
        admin_urls = set(foods.approved_urls(row))
        for url in dict.fromkeys([*saved, *row["references"]]):
            entry = saved.get(url, {})
            last, _, report, _ = reviews.latest(db, row, url)
            report = report or {}
            if url in admin_urls:
                origin = "admin"
            elif entry.get("origin") == "discovered":
                origin = "discovered"
            elif entry.get("origin") == "candidate" and foods.candidate_allowed(db, row, url):
                origin = "candidate"
            else:
                if url not in row["references"] or not foods.ai_source(db, row, url, cutoff):
                    continue
                origin = "ai"
            if last and last["time"] > entry.get("time", 0):
                if last.get("source_hash") != entry.get("hash"):
                    entry = {}
            if (entry.get("time", 0) >= cutoff and entry.get("topic", topic) == topic
                    and (origin != "ai" or entry["hash"] == report.get("source_hash"))):
                articles[url] = dict(entry, origin=origin)
            # Condition reviews retain only the citations they used. Never borrow a newer
            # timestamp to refresh an old extract, or join IDs across article versions.
            if (report.get("time", 0) >= cutoff and report.get("source_hash") and report.get("citations")
                    and report["source_hash"] == last.get("source_hash") and url in row["references"]
                    and report.get("source_hash") == entry.get("hash", report["source_hash"])
                    and foods.combined._current(row, url, last, report) == "current"
                    and not articles.get(url, {}).get("blocks")):
                page = dict(url=report["destination"], source_hash=report["source_hash"], passages=report["citations"],
                            title=report.get("article_title", ""), publisher=report.get("publisher", ""))
                articles[url] = snapshot(page, origin, report["time"], row)
    # Legacy reviews saved only the cited passages. Preserve their original grouping.
    legacy = [p for p in food.get("proposals", {}).values() if p["condition"] == cid
              and not p.get("draft_by") and p.get("closed") not in ("dismissed", "superseded")
              and p.get("model_verdict") == "supported"]
    legacy.extend(l["proof"] for l in foods.links(food, cid) if l.get("proof", {}).get("citations"))
    for p in legacy:
        article = articles.get(p["url"])
        if (not article or p["topic"] != topic or p["time"] < cutoff
                or p["source_hash"] != article["hash"]):
            continue
        blocks = p.get("citations") or [dict(pid=p["pid"], text=p["passage"])]
        if all(b["pid"] in article.get("blocks", {}) for b in blocks):
            continue
        article.setdefault("legacy", []).append((blocks, p))
    return articles


def _contexts(article, name, contexts, row=None):
    """Keep list introductions and adjacent qualifications with the quoted instruction."""
    for group in contexts:
        yield group, article
    for group, proposal in article.get("legacy", []):
        yield group, proposal
    blocks = article.get("blocks", {})
    positions = {b["position"]: pid for pid, b in blocks.items()}
    for pid, b in blocks.items():
        if (b["kind"] in source.HEADINGS | {"title", "heading"}
                or not re.search(evidence._term(name), source.normalize(b["text"]), re.I)):
            continue
        ids = [pid]
        before, after = positions.get(b["position"] - 1), positions.get(b["position"] + 1)
        intro = b.get("introduced_by")
        if intro:
            if intro not in blocks:
                continue
            ids.insert(0, intro)
        elif before and blocks[before]["kind"] not in source.HEADINGS | {"title", "heading"} and (
                         blocks[before]["text"].endswith(":") or
                         (row and blocks[before]["section"] == b["section"] and
                          context._named(blocks[before]["text"], row) and
                          re.match(r"^(?:for |people with |patients with |this (?:guidance|advice) )",
                                   blocks[before]["text"], re.I)) or
                         re.match(r"^(?:if |only |during |unless |for (?:people|patients) )", blocks[before]["text"], re.I)):
            ids.insert(0, before)
        if after and re.match(r"^(?:unless|except|however|but|only|this (?:applies|advice)|do not|if )\b",
                              blocks[after]["text"], re.I):
            ids.append(after)
        if any(blocks[key]["kind"] in source.HEADINGS | {"title", "heading"} for key in ids):
            continue
        yield [dict(blocks[key], pid=key) for key in ids], article


def recheck(item, row, food, articles, actor, *, initial=False, contexts=()):
    """Validate the original before considering replacement. Never manufacture a new approval."""
    candidate = dict(item)
    candidate.setdefault("model_verdict", "insufficient")
    evidence.validate_edit(candidate, item, food, row, extracting=True)
    if candidate["type"] == foods.PENDING:
        # A recheck of an association cannot promote it to a classified instruction.
        item.update(candidate, recheck_version=evidence.EVIDENCE_VERSION)
        return False
    if candidate["verdict"] == foods.CONFLICT or item["verdict"] == foods.CONFLICT:
        candidate.update(verdict=foods.CONFLICT, reason="Conflicting guidance. Compare the sources before editing.")
    elif not item.get("guidance"):
        best = None
        for url, article in articles.items():
            for blocks, meta in _contexts(article, candidate["name"], contexts, row):
                passage = "\n".join(b["text"] for b in blocks)
                if len(passage) > 8010 or not any(evidence._instruction(s, candidate["name"]) or
                        (candidate["type"] == "Review" and evidence._discussion(
                            row, s, passage.replace("\n", " "), candidate["name"]))
                        for s in evidence._sentences(blocks, candidate["name"])):
                    continue
                prior_ids = {b["pid"] for b in item.get("citations", [])} or {item["pid"]}
                same = url == item["url"] and article["hash"] == item["source_hash"]
                overlap = same and prior_ids.intersection(b["pid"] for b in blocks)
                # A subset of the original citation must never strip an exception or an AI objection.
                if overlap and (candidate["model_verdict"] != "supported" or
                                not prior_ids.issubset(b["pid"] for b in blocks)):
                    continue
                alternative = dict(candidate, url=url, title=meta["title"], publisher=meta["publisher"],
                                   source_hash=article["hash"], origin=article["origin"], time=meta["time"],
                                   pid=blocks[0]["pid"], passage=passage, citations=blocks, model_verdict="supported")
                try:
                    evidence.validate_edit(alternative, candidate, food, row, extracting=True)
                except ValueError:
                    continue
                instruction = evidence._instruction(alternative["explanation"], candidate["name"])
                opposite = (instruction in ("Limit", "Avoid") and candidate["type"] in ("Limit", "Avoid")
                            and instruction != candidate["type"] and not overlap and
                            evidence.evidence(row, candidate["name"], instruction, alternative["explanation"],
                                              passage, meta["title"]) == foods.WAITING)
                if alternative["verdict"] == foods.CONFLICT or opposite:
                    candidate.update(verdict=foods.CONFLICT, reason="The instructions disagree. Compare the cited guidance.",
                                     conflict_evidence=dict(url=url, passage=passage, pid=blocks[0]["pid"]))
                    break
                if overlap and len(blocks) > len(prior_ids) and alternative["verdict"] == foods.MISSING:
                    candidate = alternative
                if alternative["verdict"] != foods.WAITING:
                    continue
                rank = (same, len(blocks) == 1, -len(passage))
                if not best or rank > best[0]:
                    best = rank, alternative
            if candidate["verdict"] == foods.CONFLICT:
                break
        if best and candidate["verdict"] == foods.MISSING:
            candidate = best[1]
    changed = any(item.get(k) != candidate.get(k) for k in
                  ("name", "type", "target", "url", "source_hash", "passage", "explanation", "verdict"))
    if changed:
        prior = {k: item[k] for k in ("name", "type", "explanation", "verdict", "pid", "url", "source_hash", "model_verdict") if k in item}
        candidate.setdefault("original", prior)
        candidate["evidence_history"] = [*item.get("evidence_history", []), dict(prior, at=foods.now(), by=actor)]
        if candidate.get("draft_by"):
            candidate["held"] = True
            candidate.pop("approved_at", None)
    if not initial:
        candidate.update(rechecked_at=foods.now(), rechecked_by=actor, recheck_version=evidence.EVIDENCE_VERSION)
    if candidate["url"] in articles:
        article = articles[candidate["url"]]
        if article.get("blocks") and candidate["source_hash"] == article["hash"]:
            food.setdefault("sources", {}).setdefault(row["id"], {})[candidate["url"]] = {
                k: v for k, v in article.items() if k != "legacy"}
    item.update(candidate)
    return changed
