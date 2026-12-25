"""Product spot checks. Evidence is private, decisions are recalculated for each projection."""
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import date
import json
import time

from . import food_answers as answers, food_label_scanner as scanner, ingredient_assessments as knowledge
from . import package_evidence as evidence, package_photos as photos, recipe_food_review as review
from .food_answers import fingerprint

SESSION_SECONDS = 12 * 3600


def session_key(url, session, source):
    return fingerprint(["package-session", url, source, photos.token(session)])


def _delete(db, key):
    db.execute("DELETE FROM package_reviews WHERE id=?", (key,))
    db.execute("DELETE FROM package_uses WHERE review=?", (key,))
    scanner.update_links(db, "package-" + key, [])


def purge(db):
    db.execute("DELETE FROM package_uses WHERE touched<?", (time.time()-SESSION_SECONDS,))
    for key, in db.execute("SELECT id FROM package_reviews WHERE created<? AND id NOT IN "
                           "(SELECT review FROM package_uses) AND json_extract(document,'$.mode')='once'",
                           (time.time()-SESSION_SECONDS,)).fetchall():
        _delete(db, key)


def _stored(db):
    return {key: json.loads(doc) for key, doc in db.execute("SELECT id,document FROM package_reviews")}


def _scope(data, items, url, session, context):
    matrix = data["assessment"]["matrix"]
    targets = {}
    # Matrix traversal is parent first. Bind nested components to both identities.
    parent = None
    for row in matrix["rows"]:
        item = items[row["id"]]
        if row.get("position"):
            parent = row
        else:
            row["package_parent"] = parent["id"]
            row["parent_position"] = parent["position"]
        key = fingerprint([url, fingerprint(context[0].selection), row["id"], answers.identity(item), item.get("brand"),
                           item.get("selected_product"), row["alternative"],
                           targets[parent["id"]][0] if row.get("nested") else None])
        targets[row["id"]] = (key, item, row)
    version = fingerprint([session, data["profile_key"], context[1], matrix["context"],
                           [(key, [c["status"] for c in row["checks"]]) for key, _, row in targets.values()]])
    matrix["product_version"] = version
    return targets


def _matches(doc, item):
    selected = item.get("selected_product") or item
    if not isinstance(selected, dict):
        return False
    return evidence.exact(doc["label"], selected)


def project(data, items, url, product_session, context):
    """Decorate the interactive projection only. Saved recipes and shared PDFs remain unchanged."""
    session = session_key(url, product_session, answers._scope.get())
    targets = _scope(data, items, url, session, context)
    matrix = data["assessment"]["matrix"]
    path = knowledge._path()
    if not path or not path.exists():
        return
    with knowledge.read() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='package_reviews'").fetchone():
            return
        uses = defaultdict(set)
        touched = {}
        for key, uid, stamp in db.execute("SELECT target,review,touched FROM package_uses WHERE session=? AND touched>?",
                                   (session, time.time()-SESSION_SECONDS)):
            uses[key].add(uid)
            touched[uid] = stamp
        # A new recipe or session requires confirmation of the actual package, even for a known UPC.
        if not uses:
            return
        docs = {uid: json.loads(doc) for uid, doc in db.execute(
            "SELECT id,document FROM package_reviews WHERE id IN (SELECT review FROM package_uses WHERE session=?)",
            (session,))}
    if not docs:
        return
    from PushShoppingList.services import shopping_workspace, product_selection_service
    exact_candidates = {}
    shopping_workspace.catalog(product_selection_service.load_product_choices(), exact_candidates=exact_candidates)
    per_row = defaultdict(list)
    for key, _, row in targets.values():
        for uid in sorted(uses[key]):
            doc = docs.get(uid)
            if not doc or answers.expired(doc):
                continue
            per_row[row["id"]].append(doc)
            label = doc["label"]
            # Only point at evidence already applied to this recipe in this live session.
            matches = [oid for oid, candidate in exact_candidates.items()
                       if candidate["size"] and label["size"] and evidence.exact(label, candidate)]
            unclear = [i for i, photo in enumerate(doc.get("originals", []), 1)
                       if photo and photo.get("quality") in ("partial", "unreadable", "mixed", "conflicting")]
            row.setdefault("scan_links", []).append(dict(
                id=uid, title=title(doc), offers=matches, quality=label["quality"], unclear=unclear,
                stamp=touched[uid], expires=touched[uid]+SESSION_SECONDS))
    components = defaultdict(list)
    for child in matrix["rows"]:
        if child.get("nested") and not child["alternative"]:
            components[child["package_parent"]].extend(per_row[child["id"]])
    for rid, (_, _, row) in targets.items():
        active = per_row[rid]
        children = components[rid]
        if not active and not children:
            continue
        row["products"] = [title(p) for p in active+children]
        findings = [evidence.checks(p, context) for p in active]
        child_checks = [evidence.checks(p, context) for p in children]
        evidence.apply(row, findings, child_checks)
        changed = sum(c["status"] != c["original_status"] for c in row["checks"])
        unresolved = sum(c["status"] in ("possible_conflict", "insufficient_information", "preference_unverified")
                         for c in row["checks"])
        row["product_summary"] = f"{changed} changed · {unresolved} unresolved"
        if row.get("nested"):
            continue
        index, option, component = row["position"]
        inline = data["groups"][index][option][component]
        inline["has_answers"] = True
        for cell in row["checks"]:
            if cell["original_status"] == cell["status"]:
                continue
            for field in ("checks", "issues"):
                inline[field] = [v for v in inline[field] if not (
                    v["category"] == cell["category"] and v["label"] == cell["label"])]
            if cell["status"] in ("possible_conflict", "confirmed_conflict", "insufficient_information"):
                blocked = cell["status"] == "confirmed_conflict"
                inline["issues"].append(dict(cell, outcome="blocked" if blocked else "review",
                                             state="confirmed_conflict" if blocked else "potential_conflict"))
        inline["status"] = ("conflict" if any(v["outcome"] == "blocked" for v in inline["issues"])
                            else "review" if inline["issues"] else "clear")
        inline["state"] = ("confirmed_conflict" if inline["status"] == "conflict" else
                           "potential_conflict" if inline["issues"] else "no_identified_conflict")
    rows = [row for row in matrix["rows"] if not row.get("nested") and not row["alternative"]]
    matrix["summary"].update(
        statuses=dict(Counter(c["status"] for row in rows for c in row["checks"])),
        states=dict(Counter(c["processing"] for row in rows for c in row["checks"])),
        affected=sum(any(c["status"] in ("possible_conflict", "confirmed_conflict")
                         for c in row["checks"]) for row in rows))


def title(doc):
    return " ".join(doc["label"][k] for k in ("brand", "name", "variant") if doc["label"][k])


def _save(db, session, target, uid, doc):
    if doc:
        db.execute("INSERT INTO package_reviews VALUES (?,?,?)", (uid, time.time(), json.dumps(doc)))
        scanner.update_links(db, "package-" + uid, [doc])
    db.execute("INSERT OR REPLACE INTO package_uses VALUES (?,?,?,?)", (session, target, uid, time.time()))


def _catalog(session, targets, context):
    with knowledge.write() as db:
        purge(db)
        docs = _stored(db)
        uses = defaultdict(list)
        keys = {k: rid for rid, (k, _, _) in targets.items()}
        for key, uid in db.execute("SELECT target,review FROM package_uses WHERE session=?", (session,)):
            if key in keys:
                uses[uid].append(keys[key])
    result = []
    for uid, doc in docs.items():
        if doc["mode"] == "once" and uid not in uses:
            continue
        result.append(dict(doc, id=uid, title=title(doc), applied=uses[uid], expired=answers.expired(doc),
                           findings=evidence.checks(doc, context), revision=fingerprint(doc)))
    return dict(records=result, vision_chunk_size=photos.VISION_CHUNK_SIZE)


def _existing(action, body, session, targets, context):
    uid = answers.text(body["id"], 64, True)
    with knowledge.write() as db:
        purge(db)
        doc = _stored(db).get(uid)
        if not doc or body.get("revision") != fingerprint(doc) or (
                doc["mode"] == "once" and doc["session"] != session):
            raise ValueError("This product changed. Reopen the scanner.")
        if doc["mode"] == "once" and action in ("package_unprefer", "package_reuse"):
            raise ValueError("This check applies only to the original assessment.")
        if action == "package_unprefer" and doc["mode"] != "preferred":
            raise ValueError("This product has no saved preference.")
        if action == "package_delete":
            _delete(db, uid)
        elif action == "package_unprefer":
            doc.update(mode="remember", preferred_for=None)
            db.execute("UPDATE package_reviews SET document=? WHERE id=?", (json.dumps(doc), uid))
        elif action == "package_detach":
            db.execute("DELETE FROM package_uses WHERE session=? AND review=?", (session, uid))
            if doc["mode"] == "once":
                _delete(db, uid)
        elif action == "package_reuse":
            key, item, row = targets[body["target"]]
            if (answers.expired(doc) or doc["mode"] == "once" or body.get("confirm") is not True or
                    (item.get("selected_product") or evidence.barcode(item)) and not _matches(doc, item)):
                raise ValueError("Confirm the exact product or rescan its current package.")
            _save(db, session, key, uid, None)
        else:
            raise ValueError("Unknown product action.")
    return dict(saved=True)


def _batch(body, session, targets, context, version, save):
    scope = photos.binding(session, body)
    drafts = body.get("products")
    if not isinstance(drafts, list) or not drafts:
        raise ValueError("Choose at least one matched product.")
    keys = [page["id"] for p in drafts for page in p["pages"]]
    with knowledge.write() as db:
        photos.verify(db, scope, keys)
    result, staged, readings = [], [], {}
    for draft in drafts:
        target = draft["target"]
        if target not in targets or not draft["pages"]:
            raise ValueError("Select an ingredient for each included package.")
        key, item, row = targets[target]
        doc = evidence.assemble(draft, scope, readings)
        label = doc["label"]
        mode = draft.get("mode")
        if mode not in ("once", "remember", "preferred"):
            raise ValueError("Choose how to use this product.")
        if mode != "once" and not (evidence.barcode(label) and label["brand"]):
            raise ValueError("Remembering a product requires its brand and valid GTIN or UPC. Otherwise use once.")
        if mode != "once" and any(
                original and original[field] and knowledge.normalize(original[field]) != knowledge.normalize(label[field])
                for original in doc["originals"] for field in ("brand", "variant", "size")):
            raise ValueError("Package identity changed. Use once or rescan the exact product.")
        selected = item.get("selected_product") or item
        if selected is not item and not isinstance(selected, dict):
            raise ValueError("Verify the selected product before applying.")
        if (selected is not item or evidence.barcode(item)) and not _matches(doc, item):
            raise ValueError("The selected product differs from this label. Check the recipe selection.")
        doc.update(mode=mode, source=row["ingredient"], date=date.today().isoformat(), session=session,
                   preferred_for=fingerprint(context[0].selection) if mode == "preferred" else None)
        outcomes = evidence.checks(doc, context)
        for finding, cell in zip(outcomes, row["checks"]):
            finding.update(before=cell["status"], prior=cell["explanation"])
        result.append(dict(title=title(doc), ingredient=row["ingredient"], findings=outcomes,
                           quality=label["quality"], mode=mode, alternative=row["alternative"]))
        uid = fingerprint([scope, target, doc["photos"]])
        staged.append((key, uid, doc, draft.get("replace")))
    # Preview the joint effect, keeping each product's own citations independent.
    with knowledge.read() as db:
        attached = db.execute("SELECT target,review,document FROM package_uses JOIN package_reviews "
                              "ON id=review WHERE session=? AND touched>?", (session,time.time()-SESSION_SECONDS)).fetchall()
    removed = {r["id"] for _, _, _, r in staged if r}
    new_ids = {uid for _, uid, _, _ in staged}
    per_target = defaultdict(list)
    for key, uid, document in attached:
        previous = json.loads(document)
        if uid not in removed | new_ids and not answers.expired(previous):
            per_target[key].append(evidence.checks(previous, context))
    for (key, _, _, _), report in zip(staged, result):
        per_target[key].append(report["findings"])
    # As in project(), a selected component can raise a concern on its parent.
    components = defaultdict(list)
    for key, _, row in targets.values():
        if row.get("nested") and not row["alternative"]:
            components[row["package_parent"]].extend(per_target[key])
    for key, _, row in targets.values():
        if not per_target[key]:
            continue
        proposed = deepcopy(row)
        evidence.apply(proposed, per_target[key], components[row["id"]])
        for findings in per_target[key]:
            for finding, cell in zip(findings, proposed["checks"]):
                finding.update(after=cell["status"], processing=cell["processing"])
    signature = fingerprint([version, staged, result])
    if not save:
        return dict(products=result, signature=signature)
    if body.get("confirm") is not True or body.get("signature") != signature:
        raise ValueError("Review the current findings and confirm before applying.")
    with knowledge.write() as db:
        photos.verify(db, scope, keys)
        purge(db)
        docs = _stored(db)
        assigned = {photo for prior in docs.values() for photo in prior["photos"]}
        saved_codes = {evidence.barcode(d["label"]) for d in docs.values() if d["mode"] != "once"}
        for key, uid, doc, replace in staged:
            if uid in docs:
                if docs[uid] != doc:
                    raise ValueError("This package was already saved. Reopen its review.")
                continue
            if replace:
                prior = docs.get(replace["id"])
                if not prior or fingerprint(prior) != replace["revision"] or (
                        prior["mode"] == "once" and prior["session"] != session):
                    raise ValueError("The original scan changed. Review it again.")
                _delete(db, replace["id"])
                del docs[replace["id"]]
                if prior["mode"] != "once":
                    saved_codes.discard(evidence.barcode(prior["label"]))
            if assigned.intersection(doc["photos"]):
                raise ValueError("A photo is already attached. Review the existing scan.")
            assigned.update(doc["photos"])
            if doc["mode"] != "once":
                code = evidence.barcode(doc["label"])
                if code in saved_codes:
                    raise ValueError("Barcode already saved. Use Rescan & replace on the saved product.")
                saved_codes.add(code)
            _save(db, session, key, uid, doc)
            docs[uid] = doc
    return dict(saved=True)


def handle(action, body, uploads):
    from . import recipe_preview_service as previews, recipe_edit_service as editor
    url = answers.text(body.get("url"), 4096, True)
    saved = editor.load_recipe_output_metadata(url)
    session = session_key(url, body["session"], answers.source_key(saved, url))
    if not saved:
        raise ValueError("Open an available recipe before scanning.")
    if action in ("package_stage", "package_remove", "package_extract"):
        return photos.intake(action, session, body, uploads)
    payload = body["preview"]
    if payload.get("url") != url or payload.get("original_url", url) != url:
        raise ValueError("Check the recipe for this scan.")
    recipe = previews.build_recipe_preview(payload)["recipe"]
    groups = recipe["ingredient_groups"]
    with answers.for_recipe(saved, url=url, culinary=recipe) as culinary:
        context = review.profile_context(by_record=True)
        items = {}
        data = review.preview(groups, culinary, url=url, profiles=context, package_items=items)
        targets = _scope(data, items, url, session, context)
        version = data["assessment"]["matrix"]["product_version"]
        if version != body.get("version"):
            raise ValueError("Profile or recipe changed. Recheck the assessment before applying.")
        if action == "package_list":
            return _catalog(session, targets, context)
        if action == "package_match":
            rows = [row for _, _, row in targets.values() if not row["alternative"]]
            return dict(matches=[photos.suggest(label, rows) for label in body["labels"]])
        if action in ("package_review", "package_apply"):
            return _batch(body, session, targets, context, version, action == "package_apply")
        return _existing(action, body, session, targets, context)


def preferences():
    """A ranking hint for exact viable store candidates. No product or rule data is sent to AI."""
    from flask import has_request_context
    if not has_request_context():
        return []
    path = knowledge._path()
    if not path or not path.is_file():
        return []
    with knowledge.read() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='package_reviews'").fetchone():
            return []
        docs = [json.loads(doc) for doc, in db.execute(
            "SELECT document FROM package_reviews WHERE json_extract(document,'$.mode')='preferred'")]
    if not docs:
        return []
    context = review.profile_context(by_record=True)
    return [d for d in docs if not answers.expired(d) and d["label"]["quality"] == "complete"
            and d["preferred_for"] == fingerprint(context[0].selection) and
            not any(c["status"] in ("confirmed_conflict", "possible_conflict", "insufficient_information")
                    for c in evidence.checks(d, context))]
